"""Live pipeline against the historical one on 3 rebuilt days of 2024, ≤ 1e-9 (protocol 11; task T10).

The live side is the emitter itself (``live.run_once``) over temporary paths, with :class:`ReplaySources` serving the
development METAR, crops and daily runs as they would have arrived; the historical side is that of
``scripts/phase8_open_test.py`` with the same frozen choices.  Nothing from 2025 on is read.
"""
from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

from awr.custody import PHASE7_AIRPORTS, TEST_START
from awr.nowcast import artefact, evaluate, live, opening, rehearsal, select_rung
from awr.nowcast.asof import DAILY_DELAY, LAT_METAR, LAT_SAT, AsofReader, SlotCalendar
from awr.nowcast.custody import REPO
from awr.nowcast.live_daily import series_run
from awr.nowcast.metar_text import Report
from awr.nowcast.sat_latency import SCAN, parse
from awr.nowcast.select_rung import Refused
from awr.nowcast.tramo import CUT_DELAY, utc

TOLERANCE = 1e-9
SERIES = ("N", "N_noL2", "C", "P", "D_B", "D_A0")
FIRST_DAY, LAST_DAY = pd.Timestamp("2024-01-02", tz="UTC"), pd.Timestamp("2024-12-29", tz="UTC")
METAR_BACK = pd.Timedelta(hours=24)
REPORT_KEY = "results/phase8/reproduction.json"
KEY = ["icao", "t0", "lead", "event"]
RULE = {
    "D1": "date of t0 with most V800 = 1 labels, without LEZL",
    "D2": "date of t0 with most wind = 1 labels",
    "D3": "date of t0 with most cases without the daily input, both hazards",
    "window": f"{FIRST_DAY:%Y-%m-%d}..{LAST_DAY:%Y-%m-%d}; ties: the earliest; a date already taken: the next one",
}


def open_test():
    """``scripts/phase8_open_test.py``: the historical side."""
    name = "phase8_open_test_replay"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, REPO / "scripts/phase8_open_test.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


# --------------------------------------------------------------------------- the days
def choose_days(paths: opening.Paths) -> dict[str, pd.Timestamp]:
    """D1, D2 and D3, from the labels and the daily indicator of the rung (a) units (no probability is looked at)."""
    cases = {}
    for hazard in evaluate.HAZARDS:
        unit = select_rung.ladder_dir(paths) / "ladder" / f"main_{hazard}_a"
        frame = select_rung.predictions(unit, select_rung.read_unit(unit), hazard, "a")
        day = frame["t0"].dt.normalize()
        cases[hazard] = frame.loc[(day >= FIRST_DAY) & (day <= LAST_DAY)].assign(day=day)
    fog = cases["fog"].loc[cases["fog"]["icao"] != evaluate.FOG_EXCLUDED]
    both = pd.concat(cases.values(), ignore_index=True)
    counts = {
        "D1": fog.groupby("day")["label"].sum(),
        "D2": cases["wind"].groupby("day")["label"].sum(),
        "D3": (~both["daily_present"].astype(bool)).groupby(both["day"]).sum(),
    }
    days: dict[str, pd.Timestamp] = {}
    for name, count in counts.items():
        ordered = count.sort_index().sort_values(ascending=False, kind="stable").index
        found = next((day for day in ordered if day not in days.values()), None)
        if found is None:
            raise Refused(f"no date left for {name}")
        days[name] = found
    return days


# --------------------------------------------------------------------------- the live side
class ReplaySources:
    """``live.Sources`` over development data, as they would have arrived."""

    def __init__(self, clock, reports: Mapping[str, list[Report]], satellite, daily: pd.DataFrame):
        self.clock, self.reports, self._satellite, self._daily = clock, reports, satellite, daily

    def metar(self) -> tuple[bytes, pd.Timestamp]:
        now = self.clock()
        rows = [
            {"icaoId": site, "obsTime": int(r.observed_at.timestamp()), "rawOb": r.raw,
             "receiptTime": (r.observed_at + LAT_METAR).isoformat()}
            for site, found in self.reports.items() for r in found
            if now - METAR_BACK <= r.observed_at and r.observed_at + LAT_METAR <= now
        ]
        return json.dumps(rows).encode(), now

    def taf(self):
        return None

    def satellite(self):
        return self._satellite

    def daily(self, risk: str, cutoff: pd.Timestamp):
        run = (utc(cutoff) - DAILY_DELAY).normalize()
        rows = self._daily.loc[self._daily["risk"].eq(risk) & self._daily["init_time"].eq(run)]
        if not len(rows):
            return None
        return replace(series_run(rows, risk, run), sealed_at=run + DAILY_DELAY)  # protocol 4.5


def available_records(records: Mapping[str, dict]) -> dict[str, dict]:
    """Development crops published and downloaded at the availability time of the archive."""
    out = {}
    for slot, record in records.items():
        at = (utc(parse(slot)) + SCAN + LAT_SAT).isoformat()
        out[slot] = {**record, "meta": {**record["meta"], "published_at": {"CLM": at, "CTH": at}, "downloaded_at": at}}
    return out


def emit_day(day: pd.Timestamp, inputs, artifact, folder: Path) -> tuple[pd.DataFrame, dict]:
    """The 48 emissions of ``day`` through the emitter: ``(probabilities of the manifests, METAR parity)``."""
    frozen = inputs.frozen
    calendar, satellite = None, None
    if frozen["satellite"]["branch"] != "none":
        calendar = SlotCalendar(utc(frozen["satellite"]["slot_anchor"]), live.STEP)
        satellite = open_test().resolve(frozen["satellite"]["factory"])(
            available_records(inputs.sat_dev), inputs.elevations)
    clock = {"now": None}
    sources = ReplaySources(lambda: clock["now"], inputs.development, satellite, inputs.daily)
    emitter = live.Emitter(
        paths=live.Paths(folder / "live", folder / "repo"),
        reader=AsofReader(live=True, lat_metar=LAT_METAR, lat_sat=LAT_SAT, slot_calendar=calendar),
        artifact=lambda: artifact, sources=lambda: sources, elevations=lambda: inputs.elevations,
        now=lambda: clock["now"], resources=lambda path: (np.inf, np.inf),
    )
    rows, slots = [], []
    for t0 in pd.date_range(day + pd.Timedelta(minutes=20), periods=48, freq=live.STEP):
        clock["now"] = t0 - CUT_DELAY + pd.Timedelta(minutes=1)
        result = live.run_once(emitter)
        if result.status != "emitted":
            raise Refused(f"replay of {live.slot_key(t0)}: {result.status}: {result.cause}")
        manifest = json.loads(result.records[-1].read_bytes())
        slots.append(live.slot_key(t0))
        rows += [{"icao": r["icao"], "t0": t0, "lead": r["lead"], "event": r["event"],
                  **{s: np.nan if r["p"][s] is None else r["p"][s] for s in SERIES}} for r in manifest["predictions"]]
    iem = {site: pd.DataFrame({"valid": pd.DatetimeIndex([r.observed_at for r in found], tz="UTC"),
                               "metar": [r.raw for r in found]}) for site, found in inputs.development.items()}
    parity = rehearsal.parity(emitter.paths.repo, slots, iem)
    return pd.DataFrame(rows, columns=[*KEY, *SERIES]), parity


# --------------------------------------------------------------------------- the historical side
class GapTolerant:
    """The predictor of the opening, but an emission without its 11 earlier half hours in the table has no N* of (d) or
    (e): NaN, never a fill, as in the live artefact (``live.lacking_history``).  The opening refuses a pinned model
    that lacks a case, so ``predict`` hands it a placeholder there and :meth:`blank` puts the NaN back in the cases."""

    PLACEHOLDER = 0.5

    def __init__(self, inner, frozen: dict):
        self.inner, self.frozen, self.gaps = inner, frozen, []

    def predict(self, site: str, table: pd.DataFrame) -> pd.DataFrame:
        out = self.inner.predict(site, table)
        ot = open_test()
        leads = {event: tuple(found) for _, event, _, found in ot.EVENTS}
        lacking = self.lacking(table)
        extra = []
        for hazard, by_model in ot.MODEL_OUTPUT.items():
            if self.frozen["n_star_rung"][hazard] not in ("d", "e"):
                continue
            for model, (event, series) in by_model.items():
                if model not in self.frozen["models"][hazard]:
                    continue
                full = pd.MultiIndex.from_product([[site], lacking, leads[event]], names=["icao", "t0", "lead"])
                mine = out.loc[(out["event"] == event) & (out["series"] == series)]
                have = pd.MultiIndex.from_frame(mine.assign(t0=pd.to_datetime(mine["t0"], utc=True).dt.as_unit("ns"))
                                                [["icao", "t0", "lead"]])
                gap = full.difference(have).to_frame(index=False).assign(event=event, series=series)
                self.gaps.append(gap)
                extra.append(gap.assign(p=self.PLACEHOLDER))
        return pd.concat([out, *extra], ignore_index=True)[["icao", "t0", "lead", "event", "series", "p"]]

    @staticmethod
    def lacking(table: pd.DataFrame) -> pd.DatetimeIndex:
        """The half hours of the airport, between the first and the last of ``table``, that lack their own row or any of
        the 11 before it: the only emissions allowed to be without N*.  Any other omission of the predictor is refused."""
        t0 = pd.DatetimeIndex(table["t0"]).as_unit("ns")
        if not len(t0):
            return t0[:0]
        grid = pd.date_range(t0.min(), t0.max(), freq=live.STEP).as_unit("ns")
        keep = np.ones(len(grid), bool)
        for step in range(artefact.STEPS_BEFORE + 1):
            keep &= (grid - step * live.STEP).isin(t0)
        return grid[~keep]

    def blank(self, cases: pd.DataFrame) -> pd.DataFrame:
        """``cases`` of the opening with NaN in the N* of every case the model could not reach."""
        if not self.gaps:
            return cases
        gaps = pd.concat(self.gaps, ignore_index=True)
        self.gaps = []
        keys = pd.MultiIndex.from_frame(cases[KEY].assign(t0=pd.to_datetime(cases["t0"], utc=True).dt.as_unit("ns")))
        out = cases.copy()
        for series, mine in gaps.groupby("series"):
            hit = keys.isin(pd.MultiIndex.from_frame(mine[KEY]))
            out.loc[hit, f"p_{series}"] = np.nan
        return out


def historical_day(day: pd.Timestamp, inputs) -> pd.DataFrame:
    """The same probabilities by the path of the opening."""
    ot = open_test()
    network = any(rung in ("d", "e") for rung in inputs.frozen["n_star_rung"].values())
    if network:
        inputs = replace(inputs, predictor=(tolerant := GapTolerant(inputs.predictor, inputs.frozen)))
    satellite = None
    if inputs.frozen["satellite"]["branch"] != "none":
        satellite = ot.resolve(inputs.frozen["satellite"]["factory"])(inputs.sat_dev, inputs.elevations)
    parts = []
    for site in PHASE7_AIRPORTS:
        reports = ot.site_reports(inputs, None, site)
        table = ot.site_table(inputs, site, reports, satellite)
        cases = ot.site_cases(inputs.period, site, reports, table)
        cases = cases.join(ot.reference_columns(inputs, site, cases))
        cases = cases.join(ot.model_columns(inputs, site, table, cases))
        if network:
            cases = tolerant.blank(cases)
        parts.append(cases.loc[(cases["t0"] >= day) & (cases["t0"] < day + pd.Timedelta(days=1))])
    out = pd.concat(parts, ignore_index=True)
    out = out.rename(columns={f"p_{s}": s for s in SERIES})[[*KEY, *SERIES]]
    if inputs.frozen["satellite"]["branch"] == "none":  # annex L9: live, N* without L2 is N*
        headline = out["event"].isin(list(evaluate.HEADLINE.values()))
        out.loc[headline, "N_noL2"] = out.loc[headline, "N"]
    return out


# --------------------------------------------------------------------------- comparison
def required_series(rungs: dict, models: dict, maps: dict,
                    daily: set[tuple[str, str]] | None = None) -> set[tuple[str, str]]:
    """``(event, series)`` that must be reproduced with at least one pair of numbers over the dates.  Every other one
    is NaN by declaration: D and N without L2 of V1500 and of 3 h, C and P of 3 h, D of a hazard without its map,
    and N of 3 h or of V1500 without its model.  ``daily``: the (risk, series) the daily input has a finite probability
    for in the runs of the dates; D of any other one is NaN by declaration (the IFS gap of 2024), and only that.
    ``None``: every D whose map exists."""
    out = set()
    for hazard, event in evaluate.HEADLINE.items():
        out |= {(event, name) for name in ("N", "N_noL2", "C", "P")}
        out |= {(event, f"D_{name}") for name in ("B", "A0") if maps.get(f"D_{name}_{hazard}") is not None
                and (daily is None or (hazard, name) in daily)}
    out |= {("v1500", "C"), ("v1500", "P")}
    if rungs["fog"] == "a" or "N_V1500" in models["fog"]:
        out.add(("v1500", "N"))
    if rungs["wind"] != "a" and "N_3h" in models["wind"]:
        out.add(("wind3h", "N"))
    return out


def compare(emitted: pd.DataFrame, historical: pd.DataFrame, required: set | None = None) -> dict:
    """Keys equal, no infinity, per series the same NaN pattern and |difference| ≤ 1e-9, and at least one pair of
    numbers in every ``required`` (event, series); by default, every series of every event."""
    frames = [f.assign(t0=pd.to_datetime(f["t0"], utc=True).dt.as_unit("ns"), lead=f["lead"].astype(int),
                       icao=f["icao"].astype(str), event=f["event"].astype(str)).set_index(KEY).sort_index()
              for f in (emitted, historical)]
    mine, theirs = frames
    if not mine.index.is_unique or not theirs.index.is_unique:
        raise Refused("a key twice on one side of the reproduction")
    common = mine.index.intersection(theirs.index)
    only = {"only_live": mine.index.difference(theirs.index), "only_historical": theirs.index.difference(mine.index)}
    events = common.get_level_values("event")
    if required is None:
        required = {(event, series) for event in events.unique() for series in SERIES}
    out = {"keys": {}, "max_abs_diff": {}, "nan_mismatches": {}, "infinite": {}, "coverage": {},
           "key_mismatches": {side: len(found) for side, found in only.items()},
           "key_examples": {side: [str(k) for k in found[:5]] for side, found in only.items() if len(found)}}
    for series in SERIES:
        a, b = mine.loc[common, series].to_numpy(float), theirs.loc[common, series].to_numpy(float)
        both = np.isfinite(a) & np.isfinite(b)
        out["keys"][series] = int(both.sum())
        out["nan_mismatches"][series] = int((np.isnan(a) != np.isnan(b)).sum())
        out["infinite"][series] = int((np.isinf(a) | np.isinf(b)).sum())
        for event in sorted(event for event, name in required if name == series):
            out["coverage"][f"{event}/{series}"] = int((both & (events == event)).sum())
        out["max_abs_diff"][series] = float(np.abs(a[both] - b[both]).max()) if both.any() else 0.0
    out["uncovered"] = sorted(name for name, pairs in out["coverage"].items() if not pairs)
    out["pass"] = bool(
        len(common) and not any(out["key_mismatches"].values()) and not any(out["nan_mismatches"].values())
        and not any(out["infinite"].values()) and not out["uncovered"]
        and all(value <= TOLERANCE for value in out["max_abs_diff"].values()))
    return out


def reproduce(paths: opening.Paths, hooks=None, artifact=None) -> dict:
    """Writes ``reproduction.json``.  ``hooks`` and ``artifact`` replace the sources and the live artefact only in a
    synthetic layout."""
    opening.check_paths(paths)
    ot = open_test()
    if paths == opening.REAL and (hooks is not None or artifact is not None):
        raise Refused("the real layout reproduces with the real sources and the frozen artefact only")
    hooks = hooks or ot.Hooks()
    frozen, raw = opening.check_frozen(paths)
    days = choose_days(paths)
    artifact = artifact or artefact.live_artifact(paths)
    found, parities, have = [], {}, set()
    for name, day in days.items():
        period = ot.Period("reproduction", day, day + pd.Timedelta(days=2), select_rung.ANCHOR)
        if period.stop > TEST_START:
            raise Refused(f"{name}: the reproduction does not reach 2025")
        inputs = ot.prepare(paths, frozen, period, hooks)
        if frozen["satellite"]["branch"] != "none":
            # ``prepare`` loads the crops of the months before that of ``stop``: right for a period that ends on the
            # first of a month, and none of these 2 days otherwise.  Ask for them up to the end of that month.
            whole = replace(period, stop=(period.stop + pd.offsets.MonthBegin(1)).normalize())
            inputs.sat_dev = ot._sat_dev(paths, whole, frozen)
        _refuse_test_inputs(inputs)
        with tempfile.TemporaryDirectory(prefix="awr-replay-") as folder:
            emitted, parity = emit_day(day, inputs, artifact, Path(folder))
        parities[name] = {key: parity[key] for key in ("cases", "differing", "share", "columns")}
        found.append((emitted, historical_day(day, inputs)))
        have |= _daily_with_data(inputs.daily, day)
    required = required_series(frozen["n_star_rung"], frozen["models"], inputs.references[2], have)
    absent = sorted(f"{hazard}/D_{name}" for hazard in evaluate.HEADLINE for name in ("B", "A0")
                    if inputs.references[2].get(f"D_{name}_{hazard}") is not None and (hazard, name) not in have)
    result = compare(*(pd.concat(side, ignore_index=True) for side in zip(*found)), required)
    result["pass"] = bool(result["pass"] and not any(p["differing"] for p in parities.values()))
    result |= {
        "label": select_rung.LABEL, "days": {name: f"{day:%Y-%m-%d}" for name, day in days.items()}, "rule": RULE,
        "tolerance": TOLERANCE, "declared_absent": absent, "metar_parity": parities, "frozen_sha256": opening.sha_bytes(raw),
        "environment": opening.environment(),
    }
    opening.write_json(paths.file(REPORT_KEY), result)
    return result


def _daily_with_data(daily: pd.DataFrame, day: pd.Timestamp) -> set[tuple[str, str]]:
    """(risk, series) with a finite probability in the daily runs a 2-day reproduction from ``day`` can read
    (those of the day before to the day after)."""
    init = pd.to_datetime(daily["init_time"], utc=True)
    mine = daily.loc[(init >= day - pd.Timedelta(days=1)) & (init < day + pd.Timedelta(days=3)) & daily["p"].notna()]
    return {(str(risk), str(series)) for risk, series in mine[["risk", "series"]].drop_duplicates().itertuples(index=False)}


def _refuse_test_inputs(inputs) -> None:
    if any(r.observed_at >= TEST_START for found in inputs.development.values() for r in found):
        raise Refused("the development METAR holds a report from 2025 on")
    if (pd.to_datetime(inputs.daily["init_time"], utc=True) >= TEST_START).any():
        raise Refused("the daily input holds a run from 2025 on")
    if any(utc(parse(slot)) >= TEST_START for slot in inputs.sat_dev):
        raise Refused("a satellite crop from 2025 on")

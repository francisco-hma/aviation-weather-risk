"""Reproduction of the historical pipeline by the live one (T10), on three synthetic days of 2024."""
import hashlib
import importlib.util
import json
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from awr.custody import PHASE7_AIRPORTS
from awr.nowcast import artefact, freeze, live, replay, sat_extract
from awr.nowcast import select_rung as sr
from awr.nowcast.custody import _metar_path
from awr.nowcast.sat_latency import iso

# 49 min (replay) and 14 min (rehearsal) of the 88 min of the offline suite: run locally, skipped in CI (-m "not slow")
pytestmark = pytest.mark.slow

ROOT = Path(__file__).resolve().parents[1]


def _load(name, path):
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, ROOT / path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


worlds = _load("t10_freeze_tests", "tests/test_nowcast_freeze.py")
units = worlds.units
ELEVATIONS = {site: 10.0 for site in PHASE7_AIRPORTS}
DAYS = [pd.Timestamp(f"2024-06-{d}", tz="UTC") for d in (10, 14, 18)]


def _cases():
    """Most events on the 10th, then the 14th; no daily input on the 18th."""
    rows = []
    for day, events, daily in zip(DAYS, (12, 6, 1), (True, True, False)):
        t0 = pd.date_range(day + pd.Timedelta(minutes=20), periods=20, freq="30min")
        for site in ("LEBL", "LEMD", "LEZL"):
            rows.append(pd.DataFrame({"icao": site, "t0": t0, "lead": 1, "block": 0,
                                      "label": (np.arange(20) < events).astype(np.int8), "daily_present": daily}))
    return pd.concat(rows).sort_values(["icao", "t0", "lead"]).reset_index(drop=True)


def _development(paths):
    allowed = {}
    for site in PHASE7_AIRPORTS:
        rel = _metar_path(site, "dev")
        (paths.data_dir / rel).parent.mkdir(parents=True, exist_ok=True)
        units.metar_frame(site, "2024-06-07", "2024-06-21").to_parquet(paths.data_dir / rel, index=False)
        allowed[rel] = {"icao": site, "kind": "metar_dev",
                        "sha256": hashlib.sha256((paths.data_dir / rel).read_bytes()).hexdigest()}
    paths.allowlist.write_text(json.dumps({"files": allowed}))


def _crops(paths):
    """Cloud products of every half hour of the days around the three dates."""
    rng = np.random.default_rng(9)
    records = []
    for slot in pd.date_range("2024-06-08", "2024-06-21", freq="30min", tz="UTC", inclusive="left"):
        records.append({"meta": {"slot": iso(slot.to_pydatetime()), "present": ["CLM", "CTH"]},
                        "clm": rng.integers(0, 4, (12, 15, 15)).astype(np.uint8),
                        "cth": rng.uniform(100, 5000, (12, 7, 7)), "pixel_rc": np.full((12, 2), 100.0)})
    folder = sat_extract.output_root(paths.data_dir, "dev") / "2024-06"
    row = sat_extract.write_part(folder, records, list(PHASE7_AIRPORTS), closed=False)
    manifest = sat_extract.manifest_root(paths.data_dir, "dev") / "2024-06.jsonl"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps(row) + "\n")


def _hooks():
    daily = units.daily_rows("2024-06-01", "2024-06-22")
    return replay.open_test().Hooks(daily=lambda paths, period: daily.loc[daily["init_time"] < period.stop],
                                    elevations=lambda: ELEVATIONS)


def _world(root, rungs, branch):
    world = worlds.World(root, rungs, branch, cases=_cases(), power=False)
    _development(world.paths)
    if branch != "none":
        _crops(world.paths)
    freeze.write(world.paths)
    return world


class Spy:
    """The frozen artefact, with what each batch holds noted and, optionally, altered."""

    def __init__(self, paths, change=None):
        self.inner = artefact.live_artifact(paths)
        self.sha256, self.change, self.batches = self.inner.sha256, change, []

    def predict(self, batch):
        self.batches.append(batch)
        if self.change:
            batch = self.change(batch)
        return self.inner.predict(batch)


@pytest.fixture(scope="module")
def mixed(tmp_path_factory):
    return _world(tmp_path_factory.mktemp("mixed"), ("c", "b"), "mixed")


# --------------------------------------------------------------------------- Q1
# One date per test: a day is 48 live emissions of 12 airports (about 100 s), and each test must run on its own.
def _only(monkeypatch, *days):
    monkeypatch.setattr(replay, "choose_days", lambda paths: {f"D{i + 1}": d for i, d in enumerate(days)})


@pytest.mark.parametrize("day", DAYS, ids=["D1", "D2", "D3"])
def test_q1_the_live_pipeline_reproduces_the_historical_one(mixed, monkeypatch, day):
    _only(monkeypatch, day)
    spy = Spy(mixed.paths)
    result = replay.reproduce(mixed.paths, _hooks(), spy)
    assert result["pass"], result
    assert len(spy.batches) == 48 and all((b.features["sat_missing"] == 0).all() for b in spy.batches)
    compared = replay.SERIES if day != DAYS[2] else ("N", "N_noL2", "C", "P")  # the 18th has no daily input
    assert all(result["keys"][s] > 0 and result["max_abs_diff"][s] <= 1e-9 for s in compared)
    assert result["key_mismatches"] == {"only_live": 0, "only_historical": 0}
    assert not any(result["nan_mismatches"].values())
    assert all(p["differing"] == 0 and p["cases"] == 48 * 12 for p in result["metar_parity"].values())
    stored = json.loads((mixed.paths.results / "reproduction.json").read_text())
    assert stored["frozen_sha256"] == spy.sha256 and stored["environment"] and stored["rule"]


def test_q1_without_satellite_and_with_persistence(tmp_path, monkeypatch):
    world = _world(tmp_path, ("a", "c"), "none")
    _only(monkeypatch, DAYS[0])
    result = replay.reproduce(world.paths, _hooks())
    assert result["pass"], result
    assert result["keys"]["N_noL2"] > 0 and result["keys"]["N"] > result["keys"]["N_noL2"]  # N also of V1500


def _full(day=None):
    """One airport with the NaN that are declared: of V1500 only N, C and P, of 3 h only N."""
    carried = {"wind": replay.SERIES, "v800": replay.SERIES, "v1500": ("N", "C", "P"), "wind3h": ("N",)}
    return pd.DataFrame([{"icao": "LEBL", "t0": day or DAYS[0], "lead": 3, "event": event,
                          **{s: 0.5 if s in mine else np.nan for s in replay.SERIES}}
                         for event, mine in carried.items()])


def _no_daily(frame):
    return frame.assign(D_B=np.nan, D_A0=np.nan)


@pytest.mark.parametrize("wrong", [None, 0, 1, 2, "daily gap", "no daily at all"],
                         ids=["none", "D1", "D2", "D3", "gap", "nodaily"])
def test_q1_the_three_days_make_one_verdict(mixed, monkeypatch, wrong):
    """The emissions and the historical side are stand-ins here: what is tested is that no date is left out, that the
    gap of one date is expected, and that series both sides lack on every date are not reproduced."""
    seen = []

    def side(day):
        gone = wrong == "no daily at all" or (wrong == "daily gap" and day == DAYS[2])
        return _no_daily(_full(day)) if gone else _full(day)

    def emitted(day, inputs, artifact, folder):
        seen.append(day)
        return side(day), {"cases": 1, "differing": 0, "share": 0.0, "columns": {}}

    def historical(day, inputs):
        out = side(day)
        if wrong == DAYS.index(day):
            out.loc[out["event"] == "wind", "C"] = 0.6
        return out

    monkeypatch.setattr(replay, "emit_day", emitted)
    monkeypatch.setattr(replay, "historical_day", historical)
    result = replay.reproduce(mixed.paths, _hooks())
    assert seen == DAYS and result["days"] == {"D1": "2024-06-10", "D2": "2024-06-14", "D3": "2024-06-18"}
    assert result["keys"]["C"] == 9 and result["pass"] is (wrong in (None, "daily gap")), result
    if wrong == "no daily at all":
        assert result["uncovered"] == ["v800/D_A0", "v800/D_B", "wind/D_A0", "wind/D_B"]


def test_q2_infinities_and_series_without_a_pair_are_not_reproduced():
    required = replay.required_series({"wind": "c", "fog": "b"}, {"wind": ["N", "N_3h"], "fog": ["N", "N_V1500"]},
                                      {f"D_{s}_{h}": {} for s in ("B", "A0") for h in ("wind", "fog")})
    assert replay.compare(_full(), _full(), required)["pass"]
    two_days = pd.concat([_full(), _full(DAYS[1])], ignore_index=True)  # the other date still covers every series
    for value in (np.inf, -np.inf):
        side = two_days.copy()
        side.loc[0, "C"] = value
        for other in (two_days, side):  # against a number and against the same infinity
            result = replay.compare(side, other, required)
            assert not result["pass"] and result["infinite"]["C"] == 1 and not result["uncovered"]
    lost = replay.compare(_no_daily(_full()), _no_daily(_full()), required)
    assert not lost["pass"] and "wind/D_B" in lost["uncovered"] and not any(lost["nan_mismatches"].values())
    fewer = replay.compare(_full().iloc[:2], _full().iloc[:2], required)  # no V1500 and no 3 h at all
    assert not fewer["pass"] and {"v1500/N", "wind3h/N"} <= set(fewer["uncovered"])
    persistence = replay.required_series({"wind": "a", "fog": "a"}, {"wind": ["N"], "fog": ["N"]},
                                         {"D_B_wind": {}})
    assert ("wind3h", "N") not in persistence and ("v1500", "N") in persistence
    assert ("wind", "D_B") in persistence and ("v800", "D_B") not in persistence


# --------------------------------------------------------------------------- Q2
def _other_wind(batch):
    features = batch.features.copy()
    features["s"] = features["s"].fillna(0) + 25
    return type(batch)(batch.t0, features, batch.metar, batch.daily, batch.taf)


def test_q2_an_altered_live_feature_fails_with_the_detail(mixed, monkeypatch):
    _only(monkeypatch, DAYS[0])
    result = replay.reproduce(mixed.paths, _hooks(), Spy(mixed.paths, _other_wind))
    assert not result["pass"] and result["max_abs_diff"]["N"] > 1e-9 and result["max_abs_diff"]["C"] <= 1e-9


def test_q2_another_live_model_fails_with_the_detail(mixed, monkeypatch):
    _only(monkeypatch, DAYS[0])
    other = Spy(mixed.paths)
    models = other.inner.models["fog"]
    models["N"], models["N_noL2"] = models["N_noL2"], models["N"]
    result = replay.reproduce(mixed.paths, _hooks(), other)
    assert not result["pass"] and result["max_abs_diff"]["N"] > 1e-9 and result["max_abs_diff"]["N_noL2"] > 1e-9


def _frame(**changes):
    row = {"icao": "LEBL", "t0": DAYS[0], "lead": 1, "event": "wind", **dict.fromkeys(replay.SERIES, 0.5)}
    return pd.DataFrame([row | changes, row | {"lead": 2}])


def test_q2_a_missing_value_or_key_is_never_ignored():
    assert replay.compare(_frame(), _frame())["pass"]
    assert replay.compare(_frame(), _frame(P=0.5 + 5e-10))["pass"]
    assert not replay.compare(_frame(), _frame(P=0.5 + 2e-9))["pass"]
    gone = replay.compare(_frame(D_B=np.nan), _frame())
    assert not gone["pass"] and gone["nan_mismatches"]["D_B"] == 1
    fewer = replay.compare(_frame(), _frame().iloc[1:])
    assert not fewer["pass"] and fewer["key_mismatches"] == {"only_live": 1, "only_historical": 0}
    assert not replay.compare(_frame().iloc[:0], _frame().iloc[:0])["pass"]


# --------------------------------------------------------------------------- Q3 and the days
@pytest.fixture(scope="module")
def gru_world(tmp_path_factory):
    """Wind with (d), fog with (e), no satellite."""
    return _world(tmp_path_factory.mktemp("gru"), ("d", "e"), "none")


def test_q3_with_the_network_the_reproduction_passes(gru_world, monkeypatch):
    _only(monkeypatch, DAYS[0])
    result = replay.reproduce(gru_world.paths, _hooks())
    assert result["pass"], result
    assert result["key_mismatches"] == {"only_live": 0, "only_historical": 0}
    assert not any(result["nan_mismatches"].values())
    assert result["keys"]["N"] > 0 and result["max_abs_diff"]["N"] <= replay.TOLERANCE


def _capture(monkeypatch):
    """Both sides of the next reproduction, as ``emit_day`` and ``historical_day`` hand them over."""
    seen, emit, historical = {}, replay.emit_day, replay.historical_day

    def emitted(*args, **kwargs):
        seen["live"] = (out := emit(*args, **kwargs))[0]
        return out

    def old(*args, **kwargs):
        seen["historical"] = (out := historical(*args, **kwargs))
        return out

    monkeypatch.setattr(replay, "emit_day", emitted)
    monkeypatch.setattr(replay, "historical_day", old)
    return seen


def test_q3_the_two_sides_leave_the_same_airport_without_network_when_a_row_is_missing(gru_world, monkeypatch):
    """One half hour of LEMD is missing: live, its step fails; historical, its row is not in the input table of the
    real predictor.  No N* of (d) or (e) for it and the 11 emissions after it, null on both sides and never a fill;
    everything else is reproduced."""
    gone = DAYS[0] + pd.Timedelta(hours=9, minutes=20)
    last = gone + 11 * live.STEP
    original, ot = live.history_rows, replay.open_test()
    columns = ot.model_columns

    def live_without_it(icao, t0, reader, **kwargs):
        rows = original(icao, t0, reader, **kwargs)
        broken = {gone} if t0 != gone else {gone - live.STEP}  # the row of ``gone`` has no complete history either
        return [(t, None, "RuntimeError: gone") if icao == "LEMD" and t in broken else (t, f, c) for t, f, c in rows]

    def historical_without_it(inputs, site, table, cases):
        if site == "LEMD":
            table = table.loc[table["t0"] != gone]
        return columns(inputs, site, table, cases)

    monkeypatch.setattr(live, "history_rows", live_without_it)
    monkeypatch.setattr(ot, "model_columns", historical_without_it)
    _only(monkeypatch, DAYS[0])
    seen = _capture(monkeypatch)
    result = replay.reproduce(gru_world.paths, _hooks())
    assert result["pass"], result
    assert result["key_mismatches"] == {"only_live": 0, "only_historical": 0}
    assert not any(result["nan_mismatches"].values()) and result["max_abs_diff"]["N"] <= replay.TOLERANCE
    for name in ("live", "historical"):
        frame = seen[name].loc[seen[name]["icao"] == "LEMD"]
        inside = (frame["t0"] >= gone) & (frame["t0"] <= last)
        assert inside.any() and frame.loc[inside, ["N", "N_noL2"]].isna().all().all(), name
        headline = inside & frame["event"].isin(["wind", "v800"])
        assert frame.loc[headline, "C"].notna().all(), name  # only the network is lost
        assert frame.loc[~inside, "N"].notna().any(), name
        other = seen[name].loc[seen[name]["icao"] != "LEMD"]
        assert other.loc[other["event"].isin(["wind", "v800"]), "N"].notna().any(), name


def _prepared(world, day, development=None):
    """``inputs`` of one reproduction day, as ``reproduce`` builds them, with other development reports if given."""
    ot = replay.open_test()
    frozen, _ = replay.opening.check_frozen(world.paths)
    period = ot.Period("reproduction", day, day + pd.Timedelta(days=2), sr.ANCHOR)
    inputs = ot.prepare(world.paths, frozen, period, _hooks())
    if frozen["satellite"]["branch"] != "none":
        whole = replace(period, stop=(period.stop + pd.offsets.MonthBegin(1)).normalize())
        inputs.sat_dev = ot._sat_dev(world.paths, whole, frozen)
    if development is not None:
        inputs.development = development
    return inputs


def test_q3_an_omission_of_the_predictor_with_full_history_is_refused(gru_world, monkeypatch):
    """Both predictors leave the same horizon of V1500 out where the history is complete, and other pairs are valid:
    the historical side must refuse it, never take it for a gap."""
    inputs = _prepared(gru_world, DAYS[0])
    inner = artefact.OpeningPredictor.predict

    def omitting(self, site, table):
        out = inner(self, site, table)
        gone = out["event"].eq("v1500") & out["series"].eq("N") & out["lead"].eq(out["lead"].min())
        return out.loc[~(gone & out["t0"].eq(out.loc[gone, "t0"].iloc[5]))] if gone.sum() > 5 else out

    monkeypatch.setattr(artefact.OpeningPredictor, "predict", omitting)
    with pytest.raises(replay.opening.OpeningRefused, match="lacks"):
        replay.historical_day(DAYS[0], inputs)


def test_q3_a_step_that_differs_between_live_and_historical_fails(gru_world, monkeypatch):
    original = live.history_rows

    def other_step(icao, t0, reader, **kwargs):
        rows = original(icao, t0, reader, **kwargs)
        if icao != "LEMD":
            return rows
        t, found, cause = rows[3]
        return [*rows[:3], (t, {n: v + 0.7 for n, v in found.items()}, cause), *rows[4:]]

    monkeypatch.setattr(live, "history_rows", other_step)
    _only(monkeypatch, DAYS[0])
    result = replay.reproduce(gru_world.paths, _hooks())
    assert not result["pass"] and result["max_abs_diff"]["N"] > replay.TOLERANCE
    assert result["max_abs_diff"]["C"] <= replay.TOLERANCE and not any(result["nan_mismatches"].values())


@pytest.fixture(scope="module")
def gru_mixed(tmp_path_factory):
    """The same, with the satellite branch ``mixed``."""
    return _world(tmp_path_factory.mktemp("grumixed"), ("d", "e"), "mixed")


@pytest.mark.parametrize("branch", ["none", "mixed"])
def test_q3_both_routes_see_nothing_after_the_cut_of_each_step(branch, gru_world, gru_mixed):
    """A report published after the cut of one step is not in it: on the live route and on the historical one, no
    emission before it changes; one that arrives after the cut of the last step and before that of t0 changes the
    row of t0 and not the steps before it; and the two routes still agree."""
    import re

    from awr.nowcast.tramo import CUT_DELAY

    world = gru_world if branch == "none" else gru_mixed
    day = DAYS[0]
    t0 = day + pd.Timedelta(hours=9, minutes=20)
    cut = t0 - CUT_DELAY
    base_inputs = _prepared(world, day)
    reports = base_inputs.development["LEMD"]
    mid = max(r.observed_at for r in reports if r.observed_at + replay.LAT_METAR <= cut)
    late = min(r.observed_at for r in reports if r.observed_at + replay.LAT_METAR > cut)
    assert mid + replay.LAT_METAR > cut - live.STEP  # after the cut of the last step, before that of t0

    def altered(when):
        found = [replace(r, raw=re.sub(r" \d{5}(G\d{2})?KT", " 36040G60KT", r.raw)) if r.observed_at == when else r
                 for r in reports]
        return base_inputs.development | {"LEMD": found}

    def sides(development=None):
        inputs = _prepared(world, day, development)
        with tempfile.TemporaryDirectory() as folder:
            emitted, parity = replay.emit_day(day, inputs, artefact.live_artifact(world.paths), Path(folder))
        old = replay.historical_day(day, inputs)
        same = replay.compare(emitted, old)  # the routes agree with the report altered too
        assert same["key_mismatches"] == {"only_live": 0, "only_historical": 0} and not any(same["nan_mismatches"].values())
        assert max(same["max_abs_diff"].values()) <= replay.TOLERANCE
        return emitted, old

    def lemd(frame):
        return frame.loc[frame["icao"] == "LEMD"].sort_values(replay.KEY).reset_index(drop=True)

    base = [lemd(f) for f in sides()]
    for when, first_change in ((mid, t0), (late, None)):
        for side, ref in zip(sides(altered(when)), base):
            frame = lemd(side)
            keep = frame["t0"] < t0 if first_change is not None else frame["t0"] <= t0
            pd.testing.assert_frame_equal(frame.loc[keep].reset_index(drop=True), ref.loc[keep].reset_index(drop=True))
            if first_change is not None:  # this test would notice: the row of t0 does change
                row = frame["t0"] == t0
                assert not frame.loc[row, list(replay.SERIES)].equals(ref.loc[row, list(replay.SERIES)])


def test_the_days_are_the_busiest_ones_the_earliest_in_a_tie_and_never_twice(tmp_path):
    paths = units.layout(tmp_path)

    def rows(site, day, events, daily=True):
        t0 = pd.date_range(pd.Timestamp(day, tz="UTC") + pd.Timedelta(minutes=20), periods=10, freq="30min")
        return pd.DataFrame({"icao": site, "t0": t0, "lead": 1, "block": 0, "daily_present": daily,
                             "label": (np.arange(10) < events).astype(np.int8)})

    common = [rows("LEBL", "2024-01-01", 10, False), rows("LEBL", "2024-12-30", 10, False)]  # outside the window
    fog = [rows("LEZL", "2024-03-01", 10), rows("LEBL", "2024-04-01", 4), rows("LEBL", "2024-02-01", 4)]
    wind = [rows("LEBL", "2024-02-01", 9), rows("LEBL", "2024-05-01", 3, False), rows("LEBL", "2024-07-01", 3)]
    for hazard, mine in (("fog", fog), ("wind", wind)):
        frame = pd.concat(common + mine).sort_values(["icao", "t0"]).reset_index(drop=True)
        units.write_units(paths, hazard, frame, {r: np.full(len(frame), 0.1) for r in sr.ORDER})
    found = replay.choose_days(paths)
    # D1: LEZL does not count, and of two tied dates the earliest.  D2: that date is taken, so the next one, the
    # earliest of the two with 3 events.  D3: the dates without the daily input, inside the window.
    assert {k: f"{v:%m-%d}" for k, v in found.items()} == {"D1": "02-01", "D2": "05-01", "D3": "03-01"}


def test_the_real_layout_takes_no_substitute():
    with pytest.raises(sr.Refused, match="real sources"):
        replay.reproduce(artefact.opening.REAL, _hooks())


def test_live_sources_give_a_report_only_once_it_has_arrived_and_a_run_once_sealed():
    from awr.nowcast.metar_text import Report

    observed = pd.Timestamp("2024-06-10 09:00", tz="UTC")
    clock = {"now": observed + pd.Timedelta(minutes=9)}
    sources = replay.ReplaySources(lambda: clock["now"], {"LEBL": [Report("LEBL", observed, "LEBL 100900Z 00000KT")]},
                                   None, units.daily_rows("2024-06-09", "2024-06-11", sites=("LEBL",)))
    assert json.loads(sources.metar()[0]) == []
    clock["now"] = observed + pd.Timedelta(minutes=10)
    assert json.loads(sources.metar()[0])[0]["receiptTime"] == "2024-06-10T09:10:00+00:00"
    run = sources.daily("wind", pd.Timestamp("2024-06-10 07:59", tz="UTC"))
    assert f"{run.run:%d}" == "09" and run.sealed_at == pd.Timestamp("2024-06-09 08:00", tz="UTC")
    assert sources.daily("fog", pd.Timestamp("2024-06-20 12:00", tz="UTC")) is None


def test_d_is_required_only_where_the_daily_input_has_numbers():
    maps = {f"D_{n}_{h}": object() for n in ("B", "A0") for h in ("wind", "fog")}
    rungs, models = {"wind": "c", "fog": "b"}, {"wind": ["N"], "fog": ["N"]}
    everything = replay.required_series(rungs, models, maps)
    assert ("wind", "D_B") in everything and ("v800", "D_A0") in everything
    gap = replay.required_series(rungs, models, maps, {("fog", "B"), ("fog", "A0")})  # wind daily empty (IFS gap)
    assert ("wind", "D_B") not in gap and ("wind", "D_A0") not in gap
    assert ("v800", "D_B") in gap and ("v800", "D_A0") in gap
    assert ("wind", "N") in gap and ("wind", "C") in gap  # nothing else is excused


def test_the_daily_with_numbers_is_read_from_the_runs_of_the_dates():
    day = pd.Timestamp("2024-10-29", tz="UTC")
    daily = pd.DataFrame({
        "init_time": [day, day, day - pd.Timedelta(days=1), day + pd.Timedelta(days=10)],
        "risk": ["wind", "fog", "fog", "wind"], "series": ["A0", "B", "A0", "B"], "p": [float("nan"), 0.1, 0.2, 0.3]})
    assert replay._daily_with_data(daily, day) == {("fog", "B"), ("fog", "A0")}

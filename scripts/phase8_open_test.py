#!/usr/bin/env python3
"""Single opening of the phase 8 closed test, and its rehearsal on validation 2024 (protocol 11 and 14.3).

``--check`` (default)  pins, locks and gates; reads no custody and writes nothing.
``--rehearsal``        the same pipeline on validation 2024 (development data only); writes ``rehearsal.json``
                       with time and memory.  Its figures are validation, not evidence.
``--final``            the opening.  Needs the G4 authorisation (see ``awr/nowcast/opening.py``).
``--final --resume R`` resumes an interrupted opening with the same choices; R is recorded.

Order of the opening: every pin and input, room and locks (its own and that of the satellite custody) ->
reservation (``test_opened.json``) -> test features from custody -> frozen predictions and which series exist,
sealed -> labels and exclusion reasons -> blind counter (never reads a probability) -> contrasts, families, what
is served and the descriptive verification.

Predictor interface: ``factory(frozen, resolve_file)`` returns an object whose ``predict(icao, table)`` gets the
features of one airport (``icao, t0, has_metar_wind, has_metar_fog`` and ``FEATURE_COLUMNS``; every half hour,
with the 11 emissions before the period for the sequences) and returns rows ``icao, t0, lead, event, series, p``
(events wind, wind3h, v800, v1500; series N, N_noL2, N_sens).  Satellite: ``factory(records, elevations)`` returns
an ``awr.nowcast.features.SatelliteSource`` over ``sat_extract`` records.
"""
from __future__ import annotations

import argparse
import fcntl
import importlib
import importlib.util
import json
import sys
import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from awr import crosswind_spain
from awr.custody import NEW_AIRPORTS, PHASE7_AIRPORTS, PROSPECTIVE_ONLY, TEST_END, TEST_START
from awr.nowcast import evaluate, opening, refs, sat_extract, verification
from awr.nowcast import features as ft
from awr.nowcast.asof import AsofReader, SlotCalendar
from awr.nowcast.custody import REPO, DailySources, DevelopmentMetar
from awr.nowcast.daily import PUBLISHED_REPO, fog_a0_dev, published_test, rolling_b, wind_a0
from awr.nowcast.labels import report_events, wind_event, window_labels
from awr.nowcast.metar_text import Report, from_iem
from awr.nowcast.opening import OpeningRefused, Paths
from awr.nowcast.solar import airport_point, solar_position
from awr.nowcast.tramo import CUT_DELAY, VALIDATION_START, utc


def _sibling(name: str):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


base = _sibling("phase8_features")  # the same builder of the base table as in development

STEP = pd.Timedelta(minutes=30)
WARMUP = 11  # emissions before the period: the sequence of rung (d) is 12 half hours
LAT_METAR = pd.Timedelta(minutes=opening.LAT_METAR_MIN)
LAT_SAT = pd.Timedelta(minutes=opening.LAT_SAT_MIN)
# (hazard, event of the case, label window in hours, leads)
EVENTS = (("wind", "wind", 1, ft.LEADS), ("wind", "wind3h", 3, (3, 4, 5, 6)), ("fog", "v800", 1, ft.LEADS),
          ("fog", "v1500", 1, ft.LEADS))
# model id -> (event of its predictions, series)
MODEL_OUTPUT = {
    "wind": {"N": ("wind", "N"), "N_noL2": ("wind", "N_noL2"), "N_3h": ("wind3h", "N"), "N_sens": ("wind", "N_sens")},
    "fog": {"N": ("v800", "N"), "N_noL2": ("v800", "N_noL2"), "N_V1500": ("v1500", "N"), "N_sens": ("v800", "N_sens")},
}
KEYS = ["hazard", "icao", "event", "t0", "lead"]
# Fixed categories and a fixed schema: one row group per airport, and the test fits in memory.
_CATEGORIES = {"hazard": list(evaluate.HAZARDS), "icao": list(PHASE7_AIRPORTS), "event": [e for _, e, _, _ in EVENTS]}
_TIME = pa.timestamp("ns", tz="UTC")
_TEXT = pa.dictionary(pa.int8(), pa.string())
KEY_SCHEMA = [("hazard", _TEXT), ("icao", _TEXT), ("event", _TEXT), ("t0", _TIME), ("lead", pa.int8())]
CASE_SCHEMA = [*KEY_SCHEMA, ("valid", _TIME), ("state", pa.float32()), ("night", pa.bool_()),
               *((f"has_{name}", pa.bool_()) for name in evaluate.SERIES)]
PREDICTION_SCHEMA = pa.schema([*CASE_SCHEMA, *((f"p_{name}", pa.float64()) for name in evaluate.SERIES)])
LABEL_SCHEMA = pa.schema([*KEY_SCHEMA, ("o", pa.float64()), ("reason", pa.string())])
# why a candidate key is not a case (protocol 2.1): "" for a case
NO_STATE, FEW_REPORTS = "sin_estado", "pocos_partes"
FEW_WITH = {"wind": "pocos_con_viento", "wind3h": "pocos_con_viento", "v800": "pocos_con_visibilidad",
            "v1500": "pocos_con_visibilidad"}
OUTPUTS = ("cells.csv", "coverage.csv", "exclusions.csv", "contrasts.csv", "served.csv", "metrics.csv",
           "reliability.csv", "scores.csv", "star.csv", "summary.json")


@dataclass(frozen=True)
class Period:
    name: str
    start: pd.Timestamp
    stop: pd.Timestamp  # exclusive
    anchor: pd.Timestamp  # of the seven-day blocks


TEST = Period("test", TEST_START, TEST_END, TEST_START)
VALIDATION = Period("validation", VALIDATION_START, TEST_START, VALIDATION_START)


def load_daily(paths: Paths, period: Period) -> pd.DataFrame:
    """A0 and B of every run the period may need (protocol 6.2).  2025+ only from the published files."""
    wind = [wind_a0(site) for site in PHASE7_AIRPORTS]  # LEMD and LEMG: the phase 1 A0, also over the test
    parts = [*wind, rolling_b("wind"), rolling_b("fog"), fog_a0_dev()]
    if period.stop > TEST_START:
        repo = REPO if (REPO / "results/phase7/test/test_predictions.parquet").is_file() else PUBLISHED_REPO
        sources = DailySources(repo=repo)
        for risk in ft.RISKS:
            test = published_test(risk, sources)
            parts.append(test.loc[test["icao"].isin(NEW_AIRPORTS)])
    daily = pd.concat(parts, ignore_index=True)
    legacy = daily["icao"].isin(PROSPECTIVE_ONLY) & daily["risk"].eq("wind") & daily["series"].eq("A0")
    published = daily["source"].eq("results/phase7/test/test_predictions.parquet")
    keep = (daily["init_time"] < TEST_START) | legacy | published
    return daily.loc[keep & (daily["init_time"] < period.stop)].reset_index(drop=True)


@dataclass(frozen=True)
class Hooks:
    """Replaceable only in a synthetic layout."""

    daily: Callable[[Paths, Period], pd.DataFrame] = load_daily
    elevations: Callable[[], dict] = ft.airport_elevations
    seal: Callable[[], str] | None = None
    test: Period = TEST
    validation: Period = VALIDATION
    n_boot: int = evaluate.sg.N_BOOT
    resources: Callable | None = None  # (path) -> (free disk, free RAM) in bytes


def check_hooks(paths: Paths, hooks: Hooks) -> None:
    if paths == opening.REAL and hooks != Hooks():
        raise OpeningRefused("the real layout runs with the real sources, periods and recipe only")


def resolve(entry: str) -> Callable:
    module, _, name = entry.partition(":")
    return getattr(importlib.import_module(module), name)


def load_references(paths: Paths, frozen: dict) -> tuple[pd.DataFrame, dict, dict]:
    """``(C, P counts by event and level, D maps)`` of the cut 2025-01-01, from the pinned files."""
    files = {name: paths.file(frozen["references"][name]) for name in opening.REFERENCES}
    long = pd.read_csv(files["persistence"], keep_default_na=False, na_values=[""])
    tables = {}
    for event in refs.EVENTS:
        tables[event] = {}
        for level, keys in refs.LEVEL_KEYS.items():
            part = long.loc[(long["event"] == event) & (long["level"] == level), [*keys, "k", "n"]]
            types = {key: "int64" for key in keys if key not in ("icao", "season")}
            tables[event][level] = part.astype(types).reset_index(drop=True)
    return pd.read_csv(files["climatology"]), tables, json.loads(files["maps"].read_text())


@dataclass
class Inputs:
    """Everything of a run that is not custody; loaded before the reservation."""

    paths: Paths
    frozen: dict
    period: Period
    daily: pd.DataFrame
    elevations: dict
    references: tuple
    predictor: object
    development: dict[str, list[Report]]
    sat_dev: dict


def t0_grid(period: Period) -> pd.DatetimeIndex:
    first = period.start + pd.Timedelta(minutes=20)
    return pd.date_range(first - WARMUP * STEP, period.stop, freq=STEP, inclusive="left")


def _sat_dev(paths: Paths, period: Period, frozen: dict) -> dict:
    """Development crops from the month before the period (never custody)."""
    first = f"{(period.start - pd.Timedelta(days=2)):%Y-%m}"
    entries = opening.sat_dev_entries(paths, frozen)
    # the parts that counted at the freeze, each still there as its pinned row says
    names = {n for n in frozen.get("sat_dev_parts", []) if first <= n.split("/")[0] < f"{period.stop:%Y-%m}"}
    if unknown := sorted(names - set(entries)):
        raise OpeningRefused(f"{unknown}: development crop without a row in the pinned manifests")
    out = sat_extract.output_root(paths.data_dir, "dev")

    def load(name, digest):
        data = (out / name).read_bytes() if (out / name).is_file() else None
        if data is None or opening.sha_bytes(data) != digest:
            raise OpeningRefused(f"{name}: development crop missing or not that of its pinned manifest")
        return data

    return opening.sat_records({n: entries[n] for n in names}, load)


def prepare(paths: Paths, frozen: dict, period: Period, hooks: Hooks) -> Inputs:
    """Resolve and read every input that is not closed, so that a missing one fails before the reservation."""
    opening.check_wind_events(paths, frozen)  # before any event is used
    reader = DevelopmentMetar(paths.data_dir, paths.allowlist)
    start = t0_grid(period)[0] - pd.Timedelta(days=1)
    development = {}
    for site in PHASE7_AIRPORTS:
        archive = base.MetarArchive(site, reader.read_bytes(reader.metar_path(site)))
        development[site] = archive.between(start, period.stop)
    satellite = frozen["satellite"]["branch"] != "none"
    if satellite:
        resolve(frozen["satellite"]["factory"])
    daily = on_grid(hooks.daily(paths, period))
    check_daily(daily)
    return Inputs(
        paths, frozen, period, daily, hooks.elevations(), load_references(paths, frozen),
        resolve(frozen["predictor"])(frozen, paths.file), development,
        _sat_dev(paths, period, frozen) if satellite else {},
    )


def on_grid(daily: pd.DataFrame) -> pd.DataFrame:
    """Wind runs carry only the hours of the daily field (9-72 h), as the per-emission reader builds them: the A0
    files of development also hold +3 and +6 h, which are never used."""
    offset = (daily["valid_time"] - daily["init_time"]) / pd.Timedelta(hours=1)
    return daily.loc[daily["risk"].ne("wind") | offset.isin(refs.GRID_H["wind"])].reset_index(drop=True)


def check_daily(daily: pd.DataFrame) -> None:
    """The refusals of the daily lookup (hours off the grid, two values for one hour), before the reservation."""
    for risk in ft.RISKS:
        for _, rows in daily.loc[daily["risk"] == risk].groupby("series"):
            refs._daily_points(rows, risk)


def site_reports(inputs: Inputs, custody: opening.Custody | None, site: str) -> list[Report]:
    """Development reports and, for the test only, the closed ones of the period."""
    reports = list(inputs.development[site])
    if inputs.period.stop > TEST_START:
        if custody is None:
            raise OpeningRefused("the test period needs the opening order")
        frame = pq.read_table(pa.BufferReader(custody.metar(site)), columns=["valid", "metar"]).to_pandas()
        inside = (frame["valid"] >= TEST_START) & (frame["valid"] < inputs.period.stop)
        reports += list(from_iem(site, frame.loc[inside]))
    return sorted(reports, key=lambda r: r.observed_at)  # stable: the file order of one observation is kept


def site_table(inputs: Inputs, site: str, reports: list[Report], satellite) -> pd.DataFrame:
    """The features of one airport through ``phase8_features.build_site``; no label column leaves it."""
    calendar = None if satellite is None else SlotCalendar(utc(inputs.frozen["satellite"]["slot_anchor"]), STEP)
    reader = AsofReader(live=False, lat_metar=LAT_METAR, lat_sat=LAT_SAT, slot_calendar=calendar)
    grid = t0_grid(inputs.period)
    months = grid.year * 12 + grid.month
    observed = pd.DatetimeIndex([r.observed_at for r in reports], tz="UTC").as_unit("ns")
    daily = inputs.daily.loc[inputs.daily["icao"] == site]
    parts = []
    for month in months.unique():
        t0s = grid[months == month]
        # Nothing observed after the last issue of the chunk reaches the builder.
        left = observed.searchsorted(t0s[0] - CUT_DELAY - ft.LOOKBACK, side="left")
        right = observed.searchsorted(t0s[-1], side="right")
        table = base.build_site(site, t0s, reports[left:right], daily, reader, inputs.elevations[site], satellite)
        parts.append(table[["icao", "t0", *base.USABLE, *ft.FEATURE_COLUMNS]])
    return pd.concat(parts, ignore_index=True)


def site_cases(period: Period, site: str, reports: list[Report], table: pd.DataFrame) -> pd.DataFrame:
    """Candidate cases of the period (protocol 2.1 and 3.1): usable METAR of the hazard, the local window in wind,
    and t_cut and t_k inside the period; with the state at emission and day or night at t_k."""
    t0 = pd.DatetimeIndex(table["t0"]).as_unit("ns")
    state = refs.metar_state(site, reports, t0 - CUT_DELAY, LAT_METAR)
    parts = []
    for hazard, event, _, leads in EVENTS:
        usable = table[f"has_metar_{hazard}"].to_numpy(bool)
        for lead in leads:
            valid = t0 + pd.Timedelta(hours=lead)
            keep = usable & (t0 - CUT_DELAY >= period.start) & (valid < period.stop)
            if hazard == "wind":
                keep &= crosswind_spain.in_local_window(valid.to_numpy(), wind_event(site))
            column = {"wind": "wind", "wind3h": "wind", "v800": "v800", "v1500": "v1500"}[event]
            parts.append(pd.DataFrame({"hazard": hazard, "icao": site, "event": event, "t0": t0[keep], "lead": lead,
                                       "valid": valid[keep], "state": state[column].to_numpy()[keep]}))
    cases = pd.concat(parts, ignore_index=True)
    cases["night"] = solar_position(*airport_point(site), cases["valid"])[1] < 0
    return cases


def reference_columns(inputs: Inputs, site: str, cases: pd.DataFrame) -> pd.DataFrame:
    """C, P, D_B, D_A0 and the raw daily values of the cases of one airport, from the frozen cut."""
    ctable, ptables, maps = inputs.references
    out = pd.DataFrame(np.nan, index=cases.index, columns=["p_C", "p_P", "p_D_B", "p_D_A0", "p_raw_B", "p_raw_A0"])
    short = cases["event"] != "wind3h"
    one_hour = cases.loc[short]
    out.loc[short, "p_C"] = refs.climatology_at(ctable, one_hour)
    out.loc[short, "p_P"] = refs.persistence_at(ptables, ctable, one_hour)["p"].to_numpy()
    daily = inputs.daily.loc[inputs.daily["icao"] == site]
    for hazard in ft.RISKS:
        mine = daily.loc[daily["risk"] == hazard]
        for series in ("B", "A0"):
            part = cases.loc[cases["hazard"] == hazard]
            if not len(part):
                continue
            x = refs.daily_at_cases(part, mine, hazard, series)
            fitted = maps.get(f"D_{series}_{hazard}")
            if fitted is not None:
                out.loc[part.index, f"p_D_{series}"] = refs.apply_map(fitted, part, x)
            if hazard == "wind":
                long = part["event"] == "wind3h"
                out.loc[part.index[long], f"p_raw_{series}"] = refs.raw_d(x.loc[long])
    return out


def model_columns(inputs: Inputs, site: str, table: pd.DataFrame, cases: pd.DataFrame) -> pd.DataFrame:
    """p_N, p_N_noL2 and p_N_sens of the pinned models.  A pinned model must cover every case of its event; one
    that is not pinned stays absent.  With rung (a), N* is P."""
    output = inputs.predictor.predict(site, table)[["icao", "t0", "lead", "event", "series", "p"]]
    keys = ["icao", "t0", "lead", "event"]
    known = {event for _, event, _, _ in EVENTS}
    if (not set(output["event"]) <= known or not set(output["series"]) <= {"N", "N_noL2", "N_sens"}
            or output.duplicated([*keys, "series"]).any() or not output["p"].dropna().between(0, 1).all()):
        raise OpeningRefused(f"{site}: the predictor returned unknown, repeated or impossible rows")
    wide = output.assign(t0=pd.to_datetime(output["t0"], utc=True).dt.as_unit("ns")).pivot(
        index=keys, columns="series", values="p")
    found = wide.reindex(pd.MultiIndex.from_frame(cases[keys]))
    out = pd.DataFrame(np.nan, index=cases.index, columns=["p_N", "p_N_noL2", "p_N_sens"])
    for hazard in ft.RISKS:
        persistence = inputs.frozen["n_star_rung"][hazard] == "a"
        for model, (event, series) in MODEL_OUTPUT[hazard].items():
            if model not in inputs.frozen["models"][hazard]:
                continue
            mine = (cases["event"] == event).to_numpy()
            if persistence:
                if series != "N_sens" and event != "wind3h":
                    out.loc[mine, f"p_{series}"] = cases.loc[mine, "p_P"]
                continue
            values = found[series].to_numpy(float)[mine] if series in found else np.full(mine.sum(), np.nan)
            if np.isnan(values).any():
                raise OpeningRefused(f"{site}: model {hazard} {model} lacks {int(np.isnan(values).sum())} cases")
            out.loc[mine, f"p_{series}"] = values
    return out


def _arrow(frame: pd.DataFrame, schema: pa.Schema) -> pa.Table:
    fixed = {name: pd.Categorical(frame[name].to_numpy(), categories=values) for name, values in _CATEGORIES.items()}
    return pa.Table.from_pandas(frame.assign(**fixed)[schema.names], schema=schema, preserve_index=False)


@contextmanager
def _writers(folder: Path, kind: str, schema: pa.Schema):
    """One parquet per hazard, published only when complete; yields ``write(hazard, frame)`` and fills ``done``."""
    folder.mkdir(parents=True, exist_ok=True)
    temps = {h: folder / f".{kind}_{h}.partial" for h in evaluate.HAZARDS}
    writers = {h: pq.ParquetWriter(path, schema, compression="zstd") for h, path in temps.items()}
    rows, done = dict.fromkeys(evaluate.HAZARDS, 0), {}

    def write(hazard, frame):
        writers[hazard].write_table(_arrow(frame, schema))
        rows[hazard] += len(frame)

    try:
        yield write, done
        for hazard, writer in writers.items():
            writer.close()
            path = folder / f"{kind}_{hazard}.parquet"
            temps[hazard].replace(path)
            done[hazard] = {"sha256": opening.sha(path), "n_rows": rows[hazard]}
    finally:
        for hazard, writer in writers.items():
            writer.close()
            temps[hazard].unlink(missing_ok=True)


def predictions(inputs: Inputs, custody: opening.Custody | None, folder: Path) -> dict:
    """Features, references and frozen models of every airport -> ``predictions_<hazard>.parquet``; no label."""
    satellite = None
    if inputs.frozen["satellite"]["branch"] != "none":
        records = dict(inputs.sat_dev)
        if inputs.period.stop > TEST_START:
            if custody is None:
                raise OpeningRefused("the test period needs the opening order")
            records |= custody.satellite()
        satellite = resolve(inputs.frozen["satellite"]["factory"])(records, inputs.elevations)
    with _writers(folder, "predictions", PREDICTION_SCHEMA) as (write, done):
        for site in PHASE7_AIRPORTS:
            reports = site_reports(inputs, custody, site)
            table = site_table(inputs, site, reports, satellite)
            cases = site_cases(inputs.period, site, reports, table)
            cases = cases.join(reference_columns(inputs, site, cases))
            cases = cases.join(model_columns(inputs, site, table, cases))
            for name in evaluate.SERIES:  # which series exist is fixed with the seal
                cases[f"has_{name}"] = cases[f"p_{name}"].notna()
            for hazard in evaluate.HAZARDS:
                write(hazard, cases.loc[cases["hazard"] == hazard])
            del reports, table, cases
    return done


def _site_labels(site: str, events: pd.DataFrame, keys: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """The label of each key of one airport (NaN: the case does not exist) and why it has none."""
    o = np.full(len(keys), np.nan)
    reason = np.full(len(keys), "", dtype=object)
    valid = pd.DatetimeIndex(keys["valid"]).as_unit("ns")
    event_of = keys["event"].astype(str).to_numpy()
    observed = pd.DatetimeIndex(events["valid"]).as_unit("ns")
    for hours in (1, 3):
        wanted = (event_of == "wind3h") == (hours == 3)
        if not wanted.any():
            continue
        ends = valid[wanted].unique().sort_values()
        table = window_labels(site, events, ends, hours=hours)
        reports = observed.searchsorted(ends, side="right") - observed.searchsorted(
            ends - pd.Timedelta(hours=hours), side="right")
        minimum = crosswind_spain.MIN_REPORTS if hours == 3 else 2
        for event in np.unique(event_of[wanted]):
            pick = event_of == event
            column = "wind" if event == "wind3h" else event
            at = table.index.get_indexer(valid[pick])
            o[pick] = table[column].to_numpy(float)[at]
            reason[pick] = np.where(np.isfinite(o[pick]), "",
                                    np.where(reports[at] < minimum, FEW_REPORTS, FEW_WITH[event]))
    return o, reason


def labels(inputs: Inputs, custody: opening.Custody | None, folder: Path) -> dict:
    """``labels_<hazard>.parquet``, row for row with the sealed predictions, from the last version of each
    report: the label and, for a key that is not a case, the reason."""
    sealed = {h: pq.ParquetFile(folder / f"predictions_{h}.parquet") for h in evaluate.HAZARDS}
    with _writers(folder, "labels", LABEL_SCHEMA) as (write, done):
        for group, site in enumerate(PHASE7_AIRPORTS):  # one row group per airport, in this order
            low = inputs.period.start - pd.Timedelta(hours=3)
            reports = [r for r in site_reports(inputs, custody, site) if low <= r.observed_at < inputs.period.stop]
            events = report_events(site, reports)
            for hazard, parquet in sealed.items():
                keys = parquet.read_row_group(group, columns=[*KEYS, "valid", "state"]).to_pandas()
                if len(keys) and set(keys["icao"]) != {site}:
                    raise OpeningRefused("the sealed predictions are not grouped by airport")
                o, reason = _site_labels(site, events, keys)
                reason[keys["state"].isna().to_numpy()] = NO_STATE
                write(hazard, keys.assign(o=o, reason=reason))
    return done


def check_memory(where: str) -> None:
    if base.peak_rss() > base.RSS_LIMIT:
        print(f"{where}: peak RSS {base.peak_rss() / 1e9:.2f} GB, above the {base.RSS_LIMIT / 1e9} GB of plan 9.1",
              file=sys.stderr, flush=True)


def _rows(folder: Path, hazard: str, columns: list[str]):
    """``columns`` of the sealed predictions beside the labels, one airport (row group) at a time."""
    cases = pq.ParquetFile(folder / f"predictions_{hazard}.parquet")
    observed = pq.ParquetFile(folder / f"labels_{hazard}.parquet")
    if cases.num_row_groups != observed.num_row_groups:
        raise OpeningRefused("labels and predictions are not row for row")
    for group in range(cases.num_row_groups):
        part = cases.read_row_group(group, columns=columns)
        found = observed.read_row_group(group, columns=["t0", "o", "reason"])
        if found.num_rows != part.num_rows or not found["t0"].equals(part["t0"]):
            raise OpeningRefused("labels and predictions are not row for row")
        yield part.append_column("o", found["o"]).append_column("reason", found["reason"]).to_pandas()
        check_memory(f"evaluation of {hazard}")


def blind_loader(folder: Path) -> Callable:
    """``load(hazard)`` of the blind counter: every candidate key; no probability column is ever read."""
    columns = [name for name, _ in CASE_SCHEMA]
    return lambda hazard: _rows(folder, hazard, columns)


def loader(folder: Path) -> Callable:
    """``load(hazard)``: the labelled cases with their probabilities (a candidate key with a reason is no case)."""
    def load(hazard: str):
        for frame in _rows(folder, hazard, PREDICTION_SCHEMA.names):
            frame = frame.loc[frame["reason"] == ""]
            if len(frame):
                yield frame.reset_index(drop=True)

    return load


def blind(folder: Path, frozen: dict, period: Period, out: Path) -> pd.DataFrame:
    """The blind counter: cells, paired coverage and exclusions, written before any probability meets a label."""
    counter = evaluate.BlindCounter(evaluate.contrasts(frozen["rival"]), period.anchor)
    load = blind_loader(folder)
    for hazard in evaluate.HAZARDS:
        for batch in load(hazard):
            counter.add(batch)
    counts = counter.cells()
    out.mkdir(parents=True, exist_ok=True)
    counts.to_csv(out / "cells.csv", index=False)
    counter.coverage().to_csv(out / "coverage.csv", index=False)
    counter.exclusions().to_csv(out / "exclusions.csv", index=False)
    return counts


def score(load: Callable, counts: pd.DataFrame, frozen: dict, period: Period, out: Path, extra: dict,
          n_boot: int) -> dict:
    inventory = evaluate.contrasts(frozen["rival"])
    na = evaluate.not_applicable(frozen["n_star_rung"], frozen["models"], frozen["satellite"]["branch"] != "none")
    described = verification.Verification(period.anchor)
    scorer = evaluate.score_cases(load, inventory, period.anchor, described)
    table = evaluate.evaluate(scorer, counts, inventory, na, period.anchor, n_boot)
    seals = counts.set_index("contrast_id")
    descriptives = described.descriptives()
    n_cases = {}
    for row in descriptives["coverage"]:
        key = f"{row['hazard']}.{row['event']}"
        n_cases[key] = n_cases.get(key, 0) + row["cases"]
    summary = {
        "period": period.name, **extra, "n_cases": n_cases,
        "principal": table.loc[table["family"] == "principal",
                               ["contrast_id", "estimate", "p", "p_adj", "ci_lo", "ci_hi", "verdict", "note"]
                               ].to_dict("records"),
        "success": evaluate.success(table, inventory),
        "reportable_airports": {h: int(sum(seals.loc[f"seal.{h}.{a}.P", "reportable"] for a in PHASE7_AIRPORTS
                                           if not (h == "fog" and a == evaluate.FOG_EXCLUDED)))
                                for h in evaluate.HAZARDS},
        "not_applicable": na, **descriptives, "crossing_lead_of_P_and_D_B": described.crossing(),
        "bootstrap": evaluate.sg.recipe(), "n_boot": n_boot, "exposure": evaluate.EXPOSURE_SENTENCE,
    }
    out.mkdir(parents=True, exist_ok=True)
    table.to_csv(out / "contrasts.csv", index=False)
    evaluate.served(table).to_csv(out / "served.csv", index=False)
    described.metrics().to_csv(out / "metrics.csv", index=False)
    described.reliability().to_csv(out / "reliability.csv", index=False)
    described.scores(n_boot).to_csv(out / "scores.csv", index=False)
    described.star().to_csv(out / "star.csv", index=False)
    opening.write_json(out / "summary.json", json.loads(json.dumps(summary, default=float).replace("NaN", "null")))
    return summary


def _hashes(folder: Path, kind: str) -> dict:
    return {h: opening.sha(path) if (path := folder / f"{kind}_{h}.parquet").is_file() else None
            for h in evaluate.HAZARDS}


def _finish(order: opening.Order, inputs: Inputs, n_boot: int, satellite: dict) -> dict:
    paths = order.paths
    record = opening.read_json(paths.opened, "opening record")
    custody = opening.Custody(order, satellite)
    started = time.monotonic()
    if "predictions" in record:  # resumed after the seal: no new prediction
        if _hashes(paths.sealed, "predictions") != {h: v["sha256"] for h, v in record["predictions"].items()}:
            raise OpeningRefused("the sealed predictions do not match their record")
    else:
        opening.record_step(order, status="predictions_sealed",
                            predictions=predictions(inputs, custody, paths.sealed))
    stored = labels(inputs, custody, paths.sealed)
    if "labels" in record and record["labels"] != stored:
        raise OpeningRefused("the labels differ from those of the interrupted opening")
    opening.record_step(order, status="labels_read", labels=stored)
    counts = blind(paths.sealed, inputs.frozen, inputs.period, paths.out)  # before any probability meets a label
    opening.record_step(order, cells_sha256=opening.sha(paths.out / "cells.csv"))
    extra = {"frozen_sha256": order.frozen_sha256, "predictions_sha256": _hashes(paths.sealed, "predictions"),
             "labels_sha256": _hashes(paths.sealed, "labels"), "satellite": inputs.frozen["satellite"]["branch"]}
    summary = score(loader(paths.sealed), counts, inputs.frozen, inputs.period, paths.out, extra, n_boot)
    opening.record_step(
        order, status="completed", completed_utc=opening.now(), seconds=round(time.monotonic() - started, 1),
        peak_rss_bytes=base.peak_rss(),
        outputs={name: opening.sha(paths.out / name) for name in OUTPUTS},
    )
    return summary


@contextmanager
def _one_process(paths: Paths):
    paths.results.mkdir(parents=True, exist_ok=True)
    with open(paths.results / ".test_opening.lock", "w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise OpeningRefused("another process is running the opening") from None
        yield


def run_final(paths: Paths = opening.REAL, hooks: Hooks | None = None, resume: str | None = None) -> dict:
    hooks = hooks or Hooks()
    check_hooks(paths, hooks)
    opening.check_paths(paths)
    with _one_process(paths), opening.custody_lock(paths):
        opening.relock(paths)  # first: close what an abrupt end left open, whatever follows
        frozen, raw = opening.check_frozen(paths)  # under the lock, so the satellite manifests cannot move
        if resume is None and paths.opened.exists():
            raise OpeningRefused(f"the test was already opened or reserved ({paths.opened}): no second opening")
        opening.check_resources(paths, hooks.resources)
        opening.check_gates(paths, opening.sha_bytes(raw), hooks.seal)  # before loading anything
        satellite = opening.satellite_entries(paths, frozen)
        opening.check_custody_closed(paths, frozen, hooks.test.start, hooks.test.stop, satellite)
        inputs = prepare(paths, frozen, hooks.test, hooks)
        order = (opening.reserve(paths, raw, hooks.seal) if resume is None
                 else opening.reopen(paths, raw, resume, hooks.seal))
        return _finish(order, inputs, hooks.n_boot, satellite)


def run_rehearsal(paths: Paths = opening.REAL, hooks: Hooks | None = None) -> dict:
    """The pipeline of the opening on validation: development data only, no order, no custody."""
    hooks = hooks or Hooks()
    check_hooks(paths, hooks)
    frozen, raw = opening.check_frozen(paths)
    period = hooks.validation
    if period.stop > TEST_START:
        raise OpeningRefused("the rehearsal never reaches the closed test")
    seconds, clock = {}, time.monotonic()

    def lap(stage):
        nonlocal clock
        seconds[stage], clock = round(time.monotonic() - clock, 2), time.monotonic()

    inputs = prepare(paths, frozen, period, hooks)
    lap("inputs")
    out = paths.data_dir / "phase8/rehearsal"
    predictions(inputs, None, out)
    lap("features_and_predictions")
    labels(inputs, None, out)
    lap("labels")
    counts = blind(out, frozen, period, out)
    lap("blind_counter")
    digest = opening.sha_bytes(raw)
    summary = score(loader(out), counts, frozen, period, out,
                    {"frozen_sha256": digest, "note": "validation, not evidence"}, hooks.n_boot)
    lap("contrasts")
    report = {
        "status": "completed", "frozen_sha256": digest, "period": period.name, "run_utc": opening.now(),
        "seconds": seconds, "total_seconds": round(sum(seconds.values()), 2), "peak_rss_bytes": base.peak_rss(),
        "cases": sum(summary["n_cases"].values()), "models": {h: sorted(frozen["models"][h]) for h in evaluate.HAZARDS},
        "satellite": frozen["satellite"]["branch"], "note": "validation, not evidence",
    }
    opening.write_json(paths.rehearsal, report)
    return report


def check(paths: Paths = opening.REAL) -> list[str]:
    """What stands between here and an opening.  Reads no custody and writes nothing."""
    try:
        frozen, _ = opening.check_frozen(paths)
    except OpeningRefused as error:
        return [str(error)]
    problems = [f"already opened: {paths.opened}"] if paths.opened.exists() else []
    for step in (lambda: opening.check_custody_closed(paths, frozen),
                 lambda: opening.check_gates(paths, opening.sha(paths.frozen))):
        try:
            step()
        except OpeningRefused as error:
            problems.append(str(error))
    return problems


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="default")
    mode.add_argument("--rehearsal", action="store_true")
    mode.add_argument("--final", action="store_true")
    parser.add_argument("--resume", metavar="REASON")
    args = parser.parse_args(argv)
    if args.resume is not None and not args.final:
        parser.error("--resume goes with --final")
    if Path(__file__).resolve().parents[1] != REPO.resolve():
        raise OpeningRefused(f"this script and the imported awr are different trees ({REPO})")
    if args.final:
        print(json.dumps(run_final(resume=args.resume)["success"], indent=2))
    elif args.rehearsal:
        print(json.dumps(run_rehearsal(), indent=2))
    else:
        problems = check()
        print("\n".join(problems) or "ready for --final")
        if problems:
            raise SystemExit(1)


if __name__ == "__main__":
    main(sys.argv[1:])

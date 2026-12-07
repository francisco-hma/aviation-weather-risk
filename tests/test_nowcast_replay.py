"""Reproduction of the historical pipeline by the live one (T10), on three synthetic days of 2024."""
import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from awr.custody import PHASE7_AIRPORTS
from awr.nowcast import artefact, freeze, replay, sat_extract
from awr.nowcast import select_rung as sr
from awr.nowcast.custody import _metar_path
from awr.nowcast.sat_latency import iso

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


@pytest.mark.parametrize("wrong", [None, 0, 1, 2], ids=["none", "D1", "D2", "D3"])
def test_q1_the_three_days_make_one_verdict(mixed, monkeypatch, wrong):
    """The emissions and the historical side are stand-ins here: what is tested is that no date is left out."""
    seen = []

    def emitted(day, inputs, artifact, folder):
        seen.append(day)
        return _frame().assign(t0=day), {"cases": 1, "differing": 0, "share": 0.0, "columns": {}}

    monkeypatch.setattr(replay, "emit_day", emitted)
    monkeypatch.setattr(replay, "historical_day",
                        lambda day, inputs: _frame(**({"C": 0.6} if wrong == DAYS.index(day) else {})).assign(t0=day))
    result = replay.reproduce(mixed.paths, _hooks())
    assert seen == DAYS and result["days"] == {"D1": "2024-06-10", "D2": "2024-06-14", "D3": "2024-06-18"}
    assert result["keys"]["C"] == 6 and result["pass"] is (wrong is None)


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
@pytest.mark.parametrize("rungs", [("e", "b"), ("c", "d")])
def test_q3_with_the_network_the_reproduction_is_refused(tmp_path, rungs):
    world = worlds.World(tmp_path, rungs, power=False)
    freeze.write(world.paths)
    with pytest.raises(sr.Refused, match="pendiente T10-GRU"):
        replay.reproduce(world.paths, _hooks())
    assert not (world.paths.results / "reproduction.json").exists()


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

"""The 11 earlier half hours that rung (d) reads, built by the live emitter (GRUHIST)."""
import importlib.util
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from awr.custody import PHASE7_AIRPORTS
from awr.nowcast import artefact, gru, live, live_sources
from awr.nowcast import features as ft
from awr.nowcast.asof import AsofReader
from awr.nowcast.live_sources import LiveSatellite
from awr.nowcast.metar_text import from_awc
from awr.nowcast.tramo import CUT_DELAY, Case, utc

ROOT = Path(__file__).resolve().parents[1]


def _load(name, path):
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, ROOT / path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


tf = _load("gruhist_features_tests", "tests/test_nowcast_features.py")
tl = _load("gruhist_live_tests", "tests/test_nowcast_live.py")
phase8_features = tf._script("phase8_features")
HALF, T0, at = tl.HALF, tl.T0, tl.at


def _reader():
    return AsofReader(live=True, slot_calendar=tl.CALENDAR, **tl.LAT)


def _versions(extra_rows=(), replace=None, station="LEMD"):
    now = at(T0)
    rows = tl.metar_rows(now, extra_rows)
    if replace is not None:
        rows = [replace(r) for r in rows]
    return [r for r in from_awc(rows, now) if r.station == station]


def _steps(t0=T0, versions=None, satellite=None, station="LEMD"):
    return live.history_rows(station, t0, _reader(), versions=versions or _versions(), elevation_m=10.0,
                             satellite=satellite or tl.Satellite())


# --------------------------------------------------------------------------- C1
@pytest.mark.parametrize("index", [11, 20])
def test_c1_the_live_history_is_the_base_table_row_for_row(index, tmp_path):
    times, body = tf._metar_day()
    history, realtime = tf._readers()
    table = phase8_features.build_site(tf.SITE, tf.ISSUES, tf._hist(times, body), tf._daily_rows(), history,
                                       tf.ELEVATION, tf.Satellite(tf._pairs(live=False)))
    versions, satellite = tf._live(times, body), tf.Satellite(tf._pairs(live=True))
    t0 = tf.ISSUES[index]
    got = live.history_rows(tf.SITE, t0, realtime, versions=versions, elevation_m=tf.ELEVATION, satellite=satellite)
    assert [g[0] for g in got] == list(tf.ISSUES[index - 11:index]) and all(g[2] is None for g in got)
    for (_, values, _), (_, row) in zip(got, table.iloc[index - 11:index].iterrows(), strict=True):
        np.testing.assert_array_equal(np.array([values[n] for n in live.HISTORY_COLUMNS], float),
                                      row[list(live.HISTORY_COLUMNS)].to_numpy(float))
    emission = ft.emission_features(tf.SITE, t0, realtime, versions=versions, daily=tf._live_runs(tmp_path)(t0 - pd.Timedelta(minutes=8)), elevation_m=tf.ELEVATION,
        satellite=satellite)
    tf._same({n: table.iloc[index][n] for n in ft.FEATURE_COLUMNS}, emission.features)
    # with the cut of t0 in every step the rows would be those of t0, not of their own half hour
    wrong = [ft.emission_features(tf.SITE, t0, realtime, versions=versions, daily={}, elevation_m=tf.ELEVATION,
                                  satellite=satellite).features[n] for n in live.HISTORY_COLUMNS]
    assert not np.array_equal(np.array(wrong, float), np.array([got[0][1][n] for n in live.HISTORY_COLUMNS], float))


# --------------------------------------------------------------------------- C2
@pytest.mark.parametrize("hazard", ["wind", "fog"])
@pytest.mark.parametrize("satellite", [True, False])
def test_c2_the_columns_the_network_reads_are_stored(hazard, satellite):
    assert set(gru.step_names(hazard, satellite)) <= set(live.HISTORY_COLUMNS)
    assert live.HISTORY_STEPS == gru.STEPS - 1 == artefact.STEPS_BEFORE


# --------------------------------------------------------------------------- C3 and C5
def _emit(tmp_path, artifact=None, sources=None):
    emit, _ = tl.emitter(tmp_path, artifact=artifact, sources=sources)
    assert live.run_once(emit).status == "emitted"
    return emit, tl.read(tmp_path / "repo/inputs/20270112/0920.json")


def test_c3_the_history_goes_through_inputs_and_back(tmp_path):
    _, inputs = _emit(tmp_path)
    assert inputs["schema"] == "awr-nowcast-inputs-v3" and inputs["history_columns"] == list(live.HISTORY_COLUMNS)
    for icao, airport in inputs["airports"].items():
        assert len(airport["history"]) == (11 if icao in tl.SITES else 0)
    batch = live.load_batch(inputs)
    versions = [r for r in from_awc(tl.metar_rows(at(T0)), at(T0))]
    for icao in tl.SITES:
        want = live.history_rows(icao, T0, _reader(), versions=[r for r in versions if r.station == icao],
                                 elevation_m=10.0, satellite=tl.Satellite())
        mine = batch.history.loc[batch.history["icao"] == icao]
        assert list(mine["t0"]) == [w[0] for w in want]
        np.testing.assert_array_equal(mine[list(live.HISTORY_COLUMNS)].to_numpy(float),
                                      np.array([[w[1][n] for n in live.HISTORY_COLUMNS] for w in want], float))
    assert live.lacking_history(batch) == frozenset()


def test_c5_the_audit_reproduces_p_from_inputs_and_sees_the_history(tmp_path):
    artifact = tl.Artifact()
    _, inputs = _emit(tmp_path, artifact)
    doc = tl.manifest(tmp_path, T0)

    def strip(rows):
        return [{**r, "p": {k: v for k, v in r["p"].items() if k != "TAF"}} for r in rows]

    def again(document):
        batch = live.load_batch(document)
        return strip(live.predictions(tl.Artifact(), batch, doc["keys"], document["daily"])[0])

    assert again(inputs) == strip(doc["predictions"])
    changed = json.loads(json.dumps(inputs))
    step = changed["airports"]["LEMD"]["history"][4]
    step[1][0] = (step[1][0] or 0.0) + 0.5
    mine = {(r["icao"], r["lead"], r["event"]): r["p"] for r in again(changed)}
    before = {(r["icao"], r["lead"], r["event"]): r["p"] for r in strip(doc["predictions"])}
    assert any(mine[k] != before[k] for k in mine if k[0] == "LEMD")
    assert all(mine[k] == before[k] for k in mine if k[0] != "LEMD")


# --------------------------------------------------------------------------- C4
class BrokenSatellite(tl.Satellite):
    """Fails for LEMD at the one earlier half hour k = 3 only."""

    def pairs(self, station, ends):
        if station == "LEMD" and ends[0] == _reader().slot_ends(Case(T0 - 3 * HALF, 1))[0]:
            raise RuntimeError("no crop")
        return super().pairs(station, ends)


class NoNetworkArtifact(tl.Artifact):
    def predict(self, batch):
        out = super().predict(batch)
        gone = out["icao"].isin(live.lacking_history(batch)) & out["series"].isin(["N", "N_noL2"])
        return out.assign(p=out["p"].where(~gone, np.nan))


def test_c4_one_missing_step_costs_only_that_airport_its_network(tmp_path):
    clock = tl.Clock(at(T0))
    sources = tl.Sources(clock, satellite=BrokenSatellite())
    emit, _ = tl.emitter(tmp_path, clock, sources=sources, artifact=NoNetworkArtifact())
    assert live.run_once(emit).status == "emitted"
    inputs = tl.read(tmp_path / "repo/inputs/20270112/0920.json")
    step = inputs["airports"]["LEMD"]["history"][8]  # k = 3
    assert step[0] == live._iso(T0 - 3 * HALF) and step[1] is None and step[2].startswith("RuntimeError")
    assert all(s[1] is not None for s in inputs["airports"]["LEBL"]["history"])
    rows = {(r["icao"], r["event"], r["lead"]): r["p"] for r in tl.manifest(tmp_path, T0)["predictions"]}
    mine = rows["LEMD", "v800", 1]
    assert mine["N"] is None and mine["N_noL2"] is None and mine["C"] is not None and mine["P"] is not None
    assert rows["LEBL", "v800", 1]["N"] is not None
    log = [json.loads(line) for line in (tmp_path / "live/history.jsonl").read_text().splitlines()]
    assert log[0]["slot"] == "20270112T0920" and log[0]["missing"] == {"LEMD": 1} and log[0]["seconds"] >= 0
    # the original fake gives N everywhere and still emits: ``lacking`` allows None, it does not demand it
    again = tmp_path / "again"
    emit, _ = tl.emitter(again, sources=tl.Sources(tl.Clock(at(T0)), satellite=BrokenSatellite()))
    assert live.run_once(emit).status == "emitted"


def test_c4_a_missing_network_in_an_airport_with_its_history_is_still_an_error():
    airports = {s: {"usable": {"wind": False, "fog": s == "LEMD"}} for s in PHASE7_AIRPORTS}
    keys = live.candidate_keys(T0, airports)
    rows = [("LEMD", lead, "fog", "v800", series, 0.5 if series in ("C", "P") else np.nan)
            for lead in range(1, 7) for series in ("N", "N_noL2", "C", "P", "D_B", "D_A0")]
    output = pd.DataFrame(rows, columns=["icao", "lead", "risk", "event", "series", "p"])
    assert len(live._predictions(output, keys, [], frozenset({"LEMD"}))) == 6
    with pytest.raises(live.LiveError, match="no N, N_noL2"):
        live._predictions(output, keys, [], frozenset())


# --------------------------------------------------------------------------- C6
def test_c6_metar_after_the_cut_of_a_step_never_enters_it():
    x = (T0 - pd.Timedelta(hours=2)).floor("30min")
    changed = _versions(replace=lambda r: dict(r, rawOb=f"METAR {r['icaoId']} {x:%d%H%M}Z 36035G50KT 0100 FG VV001 "
                                               "05/04 Q1000") if r["obsTime"] == int(x.timestamp()) else r)
    base = _steps()
    other = _steps(versions=changed)
    differing = []
    for k, (a, b) in zip(range(11, 0, -1), zip(base, other, strict=True), strict=True):
        same = np.array_equal(np.array(list(a[1].values()), float), np.array(list(b[1].values()), float),
                              equal_nan=True)
        if (T0 - k * HALF) - CUT_DELAY < x + pd.Timedelta(minutes=10):
            assert same, k
        else:
            differing.append(not same)
    assert any(differing)


def test_c6_a_satellite_slot_after_the_end_of_a_step_never_enters_it():
    reader = _reader()
    after = reader.slot_ends(Case(T0 - 6 * HALF, 1))[0]
    base, other = _steps(), _steps(satellite=tl.Satellite(extra=5.0, after=after))
    differing = []
    for k, a, b in zip(range(11, 0, -1), base, other, strict=True):
        ends = reader.slot_ends(Case(T0 - k * HALF, 1))
        same = np.array_equal(np.array(list(a[1].values()), float), np.array(list(b[1].values()), float),
                              equal_nan=True)
        if all(end <= after for end in ends):
            assert same, k
        else:
            differing.append(not same)
    assert any(differing)


def test_c6_a_crop_downloaded_in_this_emission_is_missing_in_every_earlier_step():
    class Fresh(tl.Satellite):
        def pairs(self, station, ends):
            return [pair.__class__(**{**pair.__dict__, "downloaded_at": at(T0)}) for pair in super().pairs(station, ends)]

    steps = _steps(satellite=Fresh())
    assert [s[1]["sat_missing"] for s in steps] == [1.0] * 11


# --------------------------------------------------------------------------- C7
def test_c7_the_metar_request_reaches_the_oldest_step():
    need = live.HISTORY_STEPS * live.STEP + CUT_DELAY + ft.LOOKBACK + pd.Timedelta(minutes=30)
    assert pd.Timedelta(hours=live_sources.METAR_HOURS) >= need
    seen = {}

    def get(url, params):
        seen.update(params)
        return b"[]"

    live_sources.LiveSources(get=get).metar()
    assert seen["hours"] == live_sources.METAR_HOURS == 13


def test_c7_the_cached_satellite_reads_the_disk_and_never_the_store(tmp_path):
    def forbidden():
        raise AssertionError("the earlier steps never touch the store")

    source = LiveSatellite(tmp_path, coords={}, elevations={"LEMD": 10.0}, store=forbidden,
                           read_crop=lambda *a, **k: forbidden())
    t0 = utc("2027-01-12 09:20")
    inside = ["2027-01-12T01:00:00Z", "2027-01-12T09:00:00Z"]
    outside = ["2027-01-12T00:30:00Z", "2027-01-12T09:30:00Z"]
    for slot in (*inside, *outside):
        np.savez_compressed(tmp_path / f"{pd.Timestamp(slot):%Y%m%dT%H%M}.npz", airports=np.array(["LEMD"]), meta=json.dumps({"slot": slot}),
                            clm=np.zeros((1, 1)), cth=np.zeros((1, 1)), pixel_rc=np.zeros((1, 2)))
    got = source.cached_only(t0)
    assert sorted(got.records) == sorted(inside)
    assert not (tmp_path / "errors.jsonl").exists()


# --------------------------------------------------------------------------- C8
def test_c8_twelve_airports_build_their_history_within_the_cap_and_inputs_stay_small(tmp_path):
    now = at(T0)
    rows = []
    for icao in PHASE7_AIRPORTS:
        for row in tl.metar_rows(now):
            rows.append({**row, "icaoId": icao, "rawOb": row["rawOb"].replace(row["icaoId"], icao)})
    versions = list(from_awc(rows, now))
    reader, satellite = _reader(), tl.Satellite()
    started = time.perf_counter()
    for icao in PHASE7_AIRPORTS:
        got = live.history_rows(icao, T0, reader, versions=[r for r in versions if r.station == icao],
                                elevation_m=10.0, satellite=satellite)
        assert len(got) == 11 and all(g[2] is None for g in got)
    seconds = time.perf_counter() - started
    print(f"history of 12 airports: {seconds:.2f} s")
    assert seconds < 15

    clock = tl.Clock(at(T0))

    class All(tl.Sources):
        def metar(self):
            return json.dumps(rows).encode(), clock()

    emit, _ = tl.emitter(tmp_path, clock, sources=All(clock, satellite=satellite))
    assert live.run_once(emit).status == "emitted"
    path = tmp_path / "repo/inputs/20270112/0920.json"
    document = json.loads(path.read_bytes())
    history = len(json.dumps({i: a["history"] for i, a in document["airports"].items()}, separators=(",", ":")))
    print(f"inputs: {path.stat().st_size} bytes, history {history}")
    assert all(len(a["history"]) == 11 for a in document["airports"].values())
    assert path.stat().st_size <= 600_000


# --------------------------------------------------------------------------- review fixes
def test_a_failing_history_log_does_not_stop_the_emission(tmp_path, monkeypatch):
    import builtins

    def opening(file, *args, **kwargs):
        if Path(file).name == "history.jsonl":
            raise PermissionError("denied")
        return builtins.open(file, *args, **kwargs)

    monkeypatch.setattr(live, "open", opening, raising=False)
    emit, _ = tl.emitter(tmp_path)
    with pytest.warns(RuntimeWarning, match="history.jsonl"):
        result = live.run_once(emit)
    assert result.status == "emitted"
    assert (tmp_path / "repo/inputs/20270112/0920.json").is_file()
    assert not list((tmp_path / "repo/.pending").glob("*.json"))
    assert result.handoff


def test_a_truncated_history_vector_is_refused_naming_airport_and_hour(tmp_path):
    _, inputs = _emit(tmp_path)
    changed = json.loads(json.dumps(inputs))
    step = changed["airports"]["LEMD"]["history"][4]
    when = step[0]
    del step[1][0]
    with pytest.raises(live.LiveError, match=f"LEMD {when}"):
        live.load_batch(changed)

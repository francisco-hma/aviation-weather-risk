"""The predictor of the opening and the live artefact (T10) against the functions that fitted the models."""
import importlib.util
import json
import sys
from dataclasses import replace
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import pytest

from awr.custody import PHASE7_AIRPORTS
from awr.nowcast import artefact, freeze, gru, ladder, live, opening, refs
from awr.nowcast import features as ft
from awr.nowcast.metar_text import Report

ROOT = Path(__file__).resolve().parents[1]


def _load(name, path):
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, ROOT / path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


worlds = _load("t10_freeze_tests", "tests/test_nowcast_freeze.py")
ot = _load("t10_artefact_open_test", "scripts/phase8_open_test.py")
LAT = pd.Timedelta(minutes=10)
T0 = pd.Timestamp("2024-06-10 09:20", tz="UTC")
SITES = ("LEBL", "LEMD", "LEZL")


@pytest.fixture(scope="module")
def frozen_worlds(tmp_path_factory):
    out = {}
    for rungs, branch in ((("c", "b"), "mixed"), (("e", "d"), "none"), (("a", "a"), "none")):
        world = worlds.World(tmp_path_factory.mktemp("world"), rungs, branch, power=False)
        world.frozen = freeze.write(world.paths)
        out[rungs] = world
    return out


def table(site, n=40, seed=1):
    """Features of ``n`` half hours of one airport, as the opening hands them to the predictor."""
    rng = np.random.default_rng(seed)
    frame = pd.DataFrame({name: rng.normal(size=n) for name in ft.FEATURE_COLUMNS})
    t0 = pd.date_range(T0, periods=n, freq="30min").as_unit("ns")
    return pd.concat([pd.DataFrame({"icao": site, "t0": t0, "has_metar_wind": True, "has_metar_fog": True}), frame],
                     axis=1)


def _models(world, name):
    return joblib.load(world.unit(name) / "models.joblib")  # written by this test


def _series(output, event, series):
    return output.loc[(output["event"] == event) & (output["series"] == series)].set_index(["t0", "lead"])["p"]


# --------------------------------------------------------------------------- A1: the predictor of the opening
def test_a1_regressions_and_boosting_are_the_ladder_predictions(frozen_worlds):
    world = frozen_worlds["c", "b"]
    predictor = artefact.opening_factory(world.frozen, world.paths.file)
    rows = table("LEMD")
    got = predictor.predict("LEMD", rows)
    assert list(got.columns) == ["icao", "t0", "lead", "event", "series", "p"]
    for name, event, series, leads in (
            ("main_wind_c", "wind", "N", range(1, 7)), ("without_l2_wind_c", "wind", "N_noL2", range(1, 7)),
            ("since_2020_10_wind_c", "wind", "N_sens", range(1, 7)), ("wind3h_wind_c", "wind3h", "N", range(3, 7)),
            ("main_fog_b", "v800", "N", range(1, 7)), ("v1500_fog_b", "v1500", "N", range(1, 7))):
        models = _models(world, name)
        mine = _series(got, event, series)
        assert sorted(mine.index.get_level_values("lead").unique()) == list(leads)
        for lead in leads:
            np.testing.assert_allclose(mine.xs(lead, level="lead"), ladder.predict_frame(models[lead], rows),
                                       rtol=0, atol=0)
    assert artefact.MODEL_OUTPUT == ot.MODEL_OUTPUT


def test_a1_the_network_and_the_mean_of_the_three(frozen_worlds):
    world = frozen_worlds["e", "d"]
    predictor = artefact.opening_factory(world.frozen, world.paths.file)
    rows = table("LEMD")
    got = predictor.predict("LEMD", rows)
    targets = rows.iloc[11:][["icao", "t0"]]  # the first 11 half hours have no whole history
    fog = gru.predict(_models(world, "main_fog_d"), rows, targets).set_index(["t0", "lead"])["p"]
    mine = _series(got, "v800", "N")
    assert len(mine) == 6 * len(targets) == len(fog)
    np.testing.assert_array_equal(mine.sort_index(), fog.sort_index())
    network = gru.predict(_models(world, "main_wind_d"), rows, targets).set_index(["t0", "lead"])["p"]
    expected = []
    for lead in range(1, 7):
        b, c = (ladder.predict_frame(_models(world, f"main_wind_{r}")[lead], rows.iloc[11:]) for r in ("b", "c"))
        expected.append(pd.Series((b + c + network.xs(lead, level="lead").to_numpy()) / 3,
                                  index=pd.MultiIndex.from_product([targets["t0"], [lead]])))
    expected = pd.concat(expected).sort_index()
    # the mean of three can differ in the last bit between platforms (1 ulp seen on Linux): 1e-12 is far below any use
    np.testing.assert_allclose(_series(got, "wind", "N").sort_index().to_numpy(), expected.to_numpy(), rtol=1e-12, atol=0)


# --------------------------------------------------------------------------- the live artefact
def batch(daily_sites=("LEBL",), sites=SITES, history=None):
    cutoff = T0 - pd.Timedelta(minutes=8)
    metar = {}
    for k, site in enumerate(sites):
        times = pd.date_range(cutoff.floor("30min") - pd.Timedelta(hours=3), cutoff - LAT, freq="30min")
        metar[site] = tuple(Report(site, t, f"{site} {t:%d%H%M}Z {'36028G40KT' if k else '09005KT'} "
                                   f"{'0300 FG VV001' if k else '9999'} 12/08 Q1015", received_at=t + LAT)
                            for t in times)
    features = pd.concat([table(s, 1, seed=k) for k, s in enumerate(sites)]).set_index("icao")[
        list(ft.FEATURE_COLUMNS)]
    daily = [[s, risk, lead, series, -1.0 if s in daily_sites else np.nan] for s in sites for risk in ft.RISKS
             for lead in range(1, 7) for series in ("A0", "B")]
    return live.Batch(T0, features, metar, pd.DataFrame(daily, columns=["icao", "risk", "lead", "series", "logit"]),
                      None, history)


def _checked(output, given):
    """Through the checks of the emitter."""
    airports = {s: {"usable": dict.fromkeys(ft.RISKS, s in given.features.index)} for s in PHASE7_AIRPORTS}
    daily = [[r.icao, r.risk, r.lead, r.series, None if np.isnan(r.logit) else r.logit]
             for r in given.daily.itertuples()]
    rows = live._predictions(output, live.candidate_keys(given.t0, airports), daily, live.lacking_history(given))
    return pd.DataFrame([{**{k: r[k] for k in ("icao", "lead", "event")},
                          **{s: np.nan if v is None else v for s, v in r["p"].items()}} for r in rows])


def test_a2_the_live_output_passes_the_emitter_and_d_only_has_its_daily_input(frozen_worlds):
    world = frozen_worlds["c", "b"]
    found = artefact.live_artifact(world.paths)
    assert found.sha256 == opening.sha(world.paths.frozen)
    given = batch()
    out = _checked(found.predict(given), given)
    head = out.loc[out["event"].isin(["wind", "v800"])]
    assert head[["N", "N_noL2", "C", "P"]].notna().all().all()
    has = head["icao"] == "LEBL"
    noon = (given.t0 + pd.to_timedelta(head["lead"], unit="h")).dt.hour < 12  # D of fog: 00-12 UTC only
    backed = has & ((head["event"] == "wind") | noon)
    for series in ("D_B", "D_A0"):
        assert head.loc[backed, series].notna().all() and head.loc[~backed, series].isna().all()
    long, low = out.loc[out["event"] == "wind3h"], out.loc[out["event"] == "v1500"]
    assert sorted(long["lead"].unique()) == [3, 4, 5, 6] and long["N"].notna().all()
    assert long[["N_noL2", "C", "P", "D_B", "D_A0"]].isna().all().all()
    assert low[["N", "C", "P"]].notna().all().all() and low[["N_noL2", "D_B", "D_A0"]].isna().all().all()
    raw = found.predict(given)  # no D row at all for the secondary events
    assert set(raw.loc[raw["event"] == "v1500", "series"]) == {"N", "C", "P"}
    assert set(raw.loc[raw["event"] == "wind3h", "series"]) == {"N"}
    frame = given.features.reset_index().assign(t0=given.t0)
    for column, name in (("N", "main_wind_c"), ("N_noL2", "without_l2_wind_c")):
        model = _models(world, name)
        for lead in (1, 4):
            mine = head.loc[(head["event"] == "wind") & (head["lead"] == lead)].set_index("icao")[column]
            np.testing.assert_array_equal(mine[list(frame["icao"])], ladder.predict_frame(model[lead], frame))
    # P and C are those of the references of the cut, with the state of the live reports
    ptables, climatology = ladder.load_refs(world.paths.results / "refs/cut_2025-01-01", LAT, opening.ARTEFACT_CUT)
    state = refs.metar_state("LEMD", given.metar["LEMD"], [given.t0 - pd.Timedelta(minutes=8)], LAT, live=True)
    cases = pd.DataFrame({"icao": "LEMD", "event": "v800", "t0": given.t0, "lead": range(1, 7),
                          "state": state["v800"].iloc[0]})
    mine = out.loc[(out["event"] == "v800") & (out["icao"] == "LEMD")].sort_values("lead")
    assert state["v800"].iloc[0] == 1
    np.testing.assert_array_equal(mine["P"], refs.persistence_at(ptables, climatology, cases)["p"])
    np.testing.assert_array_equal(mine["C"], refs.climatology_at(climatology, cases))


def test_a4_with_persistence_n_and_n_without_l2_are_p(frozen_worlds):
    world = frozen_worlds["a", "a"]
    given = batch()
    out = _checked(artefact.live_artifact(world.paths).predict(given), given)
    head = out.loc[out["event"].isin(["wind", "v800"])]
    np.testing.assert_array_equal(head["N"], head["P"])
    np.testing.assert_array_equal(head["N_noL2"], head["P"])
    low = out.loc[out["event"] == "v1500"]
    np.testing.assert_array_equal(low["N"], low["P"])
    assert out.loc[out["event"] == "wind3h", "N"].isna().all()
    assert artefact.opening_factory(world.frozen, world.paths.file).predict("LEMD", table("LEMD")).empty


def test_without_its_history_the_network_gives_nothing_and_the_rest_is_served(frozen_worlds):
    found = artefact.live_artifact(frozen_worlds["e", "d"].paths)
    given = batch()
    out = _checked(found.predict(given), given)
    head = out.loc[out["event"].isin(["wind", "v800"])]
    assert head[["N", "N_noL2"]].isna().all().all()
    assert out.loc[out["event"] == "wind3h", "N"].isna().all() and out.loc[out["event"] == "v1500", "N"].isna().all()
    assert np.isfinite(head[["C", "P"]].to_numpy(float)).all()


def test_c4b_the_live_network_is_the_opening_one_and_an_airport_with_10_steps_gives_nothing(frozen_worlds):
    world = frozen_worlds["e", "d"]
    found = artefact.live_artifact(world.paths)
    rows = table("LEMD", 12)
    short = table("LEBL", 11, seed=5)
    columns = ["icao", "t0", *live.HISTORY_COLUMNS]
    given = batch(sites=("LEBL", "LEMD"))
    t0 = rows["t0"].iloc[11]
    features = pd.concat([short.iloc[[10]], rows.iloc[[11]]]).set_index("icao")[list(ft.FEATURE_COLUMNS)]
    history = pd.concat([short.iloc[:10][columns], rows.iloc[:11][columns]], ignore_index=True)
    given = replace(given, t0=t0, features=features, history=history)
    assert live.lacking_history(given) == {"LEBL"}
    out = _checked(found.predict(given), given)
    expected = artefact.opening_factory(world.frozen, world.paths.file).predict("LEMD", rows)
    for event, series in (("v800", "N"), ("wind", "N")):
        mine = out.loc[(out["event"] == event) & (out["icao"] == "LEMD")].sort_values("lead")["N"]
        theirs = _series(expected, event, series).xs(t0, level="t0").sort_index()
        np.testing.assert_array_equal(mine.to_numpy(), theirs.to_numpy())
        assert out.loc[(out["event"] == event) & (out["icao"] == "LEBL"), "N"].isna().all()


# --------------------------------------------------------------------------- A3: nothing is unpickled unchecked
def test_a3_a_changed_model_is_refused_before_it_is_unpickled(tmp_path):
    world = worlds.World(tmp_path, power=False)
    frozen = freeze.write(world.paths)
    path = world.unit("main_wind_c") / "models.joblib"
    kept = path.read_bytes()
    path.write_bytes(b"cbuiltins\neval\n(V1/0\ntR.")
    with pytest.raises(ZeroDivisionError):
        joblib.load(path)  # what loading it would do
    for load in (lambda: artefact.opening_factory(frozen, world.paths.file),
                 lambda: artefact.live_artifact(world.paths)):
        with pytest.raises(artefact.ArtefactError, match="pinned"):
            load()
    path.write_bytes(kept)
    maps = world.paths.file(frozen["references"]["maps"])
    maps.write_text(json.dumps({}))
    with pytest.raises(artefact.ArtefactError, match="maps.json"):
        artefact.live_artifact(world.paths)


# --------------------------------------------------------------------------- the live path is the frozen one
def test_the_live_artefact_refuses_changed_code_or_static_inputs(tmp_path, monkeypatch):
    world = worlds.World(tmp_path, branch="mixed", power=False)
    frozen = freeze.write(world.paths)
    artefact.live_artifact(world.paths)
    changed = [world.paths.repo / name for name in ("awr/nowcast/ladder.py", "awr/nowcast/refs.py",
                                                    "awr/nowcast/artefact.py", "awr/nowcast/live_sources.py",
                                                    "scripts/phase8_emit.py")]
    changed += [world.paths.file(key) for key in (opening.E4_KEY, opening.AIP_KEY, opening.ETOPO_KEY,
                                                  opening.ANNEX_KEY, opening.REFERENCE_KEYS["persistence"])]
    for path in changed:
        kept = path.read_bytes()
        path.write_bytes(kept + b"\n# changed\n")
        with pytest.raises(artefact.ArtefactError, match=f"pinned.*{path.name}"):
            artefact.live_artifact(world.paths)
        path.write_bytes(kept)
    # neither the version of the environment nor the custody is of the live path
    monkeypatch.setattr(opening, "environment", lambda: {"python": "0"})
    world.paths.custody_manifest.write_text('{"metar": {"LEBL": {}}}')
    custody = world.paths.file(opening.sat_manifests(world.paths)[0])
    custody.write_text("changed\n")
    assert artefact.live_artifact(world.paths).sha256 == opening.sha(world.paths.frozen)
    assert opening.sat_manifests(world.paths)[0] in frozen["files"]

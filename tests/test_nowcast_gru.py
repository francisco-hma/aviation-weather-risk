"""Rung (d): sequences, preparation, training, the Kaggle session, the Mac import with parity, and (e)."""
import ast
import base64
import functools
import importlib.util
import io
import json
import shutil
import subprocess
import sys
import types
import zipfile
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import pytest

from awr.custody import PHASE7_AIRPORTS, sha256_file
from awr.nowcast import features as ft
from awr.nowcast import gru, gru_data, ladder, live

REPO = Path(__file__).parents[1]


def _script(path, name):
    spec = importlib.util.spec_from_file_location(name, REPO / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


world = _script("tests/test_nowcast_ladder.py", "ladder_world_for_gru")  # its synthetic base table
build = _script("kaggle/gru/build.py", "gru_build_for_gru")
mac = build.mac

WIND = ladder.main_variant("wind")
CONFIG = {"hidden": 32, "dropout": 0.2}


def _days(*first):
    days = [d for f in first for d in pd.date_range(f, periods=2, tz="UTC")]
    return pd.DatetimeIndex([d + pd.Timedelta(minutes=20 + 30 * i) for d in days for i in range(48)]).as_unit("ns")


def _write(folder, t0, sites=PHASE7_AIRPORTS):
    world.T0 = t0
    folder.mkdir(parents=True, exist_ok=True)
    out = {}
    for i, site in enumerate(sites):
        out[site] = folder / f"{site}.parquet"
        world._table(site, i).to_parquet(out[site], index=False)
    return out


SHORT = _days("2022-06-01", "2023-06-01", "2024-06-01")


@pytest.fixture(scope="module", autouse=True)
def short_calendar():
    """The synthetic tables hold six days, not the half hours of 2012-2024."""
    patch = pytest.MonkeyPatch()
    patch.setattr(gru_data, "calendar", lambda: SHORT)
    yield
    patch.undo()


@pytest.fixture(scope="module")
def tables(tmp_path_factory, short_calendar):
    return _write(tmp_path_factory.mktemp("gru_base"), SHORT)


@pytest.fixture(scope="module")
def two(tables):
    return {site: tables[site] for site in ("LEMD", "LEBL")}


# --------------------------------------------------------------------------- inputs of the network
def test_the_network_reads_109_features_a_step_and_31_static_ones():
    steps, static = gru.step_names("fog"), gru.static_names("fog")
    assert len(steps) == 109 and len(gru.step_names("fog", satellite=False)) == 90
    assert set(steps) == {*ft.METAR_COLUMNS, "solar_hour_sin", "solar_hour_cos", "doy_sin", "doy_cos",
                          "sun_elev_t0_deg", *ft.SATELLITE_COLUMNS}
    assert len(static) + ladder.N_SITES == 31
    assert {n for n in static if n.startswith("a0_")} == {
        f"a0_fog_{p}_k{k}" for p in ("logit", "missing") for k in ft.LEADS}


def _frame(t0, site="LEMD"):
    frame = pd.DataFrame({"icao": site, "t0": t0, **{n: np.arange(len(t0), dtype=float) for n in ft.FEATURE_COLUMNS}})
    for name in ft.DAILY_COLUMNS:
        if "_missing_" in name:
            frame[name] = 0.0
    return frame


def _data(frame, targets, variant=WIND):
    nothing = np.zeros((len(targets), len(variant.leads)), bool)
    return gru._assemble([("LEMD", frame, np.asarray(targets), nothing.astype(np.float32), nothing, nothing)], variant)


def test_a_sequence_is_the_12_half_hours_up_to_t0_and_what_the_table_lacks_is_absent():
    t0 = pd.date_range("2023-01-01 00:20Z", periods=20, freq="30min").as_unit("ns").delete(15)
    data = _data(_frame(t0), [3, 18])
    s = data.step_names.index("s")
    early, late = data.step[data.seq][:, :, s]
    np.testing.assert_array_equal(early, [np.nan] * 8 + [0, 1, 2, 3])
    # row 15 of the half-hour grid is not in the table: that step is absent, nothing slides into its place
    np.testing.assert_array_equal(late, [8, 9, 10, 11, 12, 13, 14, np.nan, 15, 16, 17, 18])
    assert data.static.shape == (2, 19) and data.static[1, data.static_names.index("elevation_m")] == 18


def test_a_daily_value_valid_in_2025_is_absent_only_for_an_emission_before_2025():
    t0 = pd.DatetimeIndex(["2024-12-31 20:20Z", "2025-01-01 00:20Z"]).as_unit("ns")
    data = _data(_frame(t0).assign(**{"a0_wind_logit_k3": 0.5, "a0_wind_logit_k4": 0.5}), [0, 1])
    logit = data.static[:, [data.static_names.index(f"a0_wind_logit_k{k}") for k in (3, 4)]]
    missing = data.static[:, [data.static_names.index(f"a0_wind_missing_k{k}") for k in (3, 4)]]
    np.testing.assert_array_equal(logit, [[0.5, np.nan], [0.5, 0.5]])  # +4 h of the first ends in 2025
    np.testing.assert_array_equal(missing, [[0, 1], [0, 0]])


def test_masking_goes_by_the_block_of_the_emission_for_its_12_steps_and_its_daily_value():
    daily, sat = ladder.mask_vectors()
    block = next(b for b in range(1, len(sat) - 1) if sat[b] and not sat[b - 1])
    start = pd.Timestamp("2012-01-01", tz="UTC") + pd.Timedelta(days=7 * block)
    t0 = pd.date_range(start - pd.Timedelta(hours=6) + pd.Timedelta(minutes=20), periods=40, freq="30min").as_unit("ns")
    data = _data(_frame(t0), [12, 11])  # the first of the masked block and the last before it
    plain = {"step": {"mean": np.zeros(109), "scale": np.ones(109), "absent": np.arange(109)},
             "static": {"mean": np.zeros(19), "scale": np.ones(19), "absent": np.arange(19)}}
    seq, static = gru.batch(data, np.array([0, 1]), plain, masked=True)
    clm, s = data.step_names.index("clm_px"), data.step_names.index("s")
    assert seq.dtype == np.float32 and seq.shape == (2, 12, 218) and static.shape == (2, 12 + 38)
    assert seq[0, :, 109 + clm].all()  # the 11 earlier steps belong to an unmasked block and are masked all the same
    assert not seq[1, :, 109 + clm].any()
    assert (seq[0, :, data.step_names.index("sat_missing")] == 1).all()
    np.testing.assert_array_equal(seq[0, :, s], np.arange(1, 13))
    logit = data.static_names.index("a0_wind_logit_k1")
    assert static[0, 12 + 19 + logit] == float(daily[block]) and static[1, 12 + 19 + logit] == float(daily[block - 1])
    unmasked, _ = gru.batch(data, np.array([0]), plain, masked=False)
    assert not unmasked[0, :, 109 + clm].any()


def test_the_statistics_are_those_of_the_masked_issue_rows_of_the_fit(two):
    data = gru.samples(two, WIND, "train")
    scaler = gru.fit_scaler(data)
    issue = data.seq[:, -1]
    _, sat = ladder.mask_flags(data.t0)
    for name in ("s", "clm_px", "d1h_s"):
        i = data.step_names.index(name)
        column = data.step[issue, i].astype(float)
        if name == "clm_px":
            column[sat] = np.nan
        assert scaler["step"]["mean"][i] == pytest.approx(np.nanmean(column), abs=1e-12)
        assert scaler["step"]["scale"][i] == pytest.approx(np.nanstd(column), abs=1e-12)
        assert (i in scaler["step"]["absent"]) == np.isnan(column).any()
    seq, static = gru.batch(data, np.arange(len(data)), scaler, masked=False)
    assert np.isfinite(seq).all() and np.isfinite(static).all()
    net = gru.new_net(scaler, CONFIG, 6)
    assert net.gru.input_size == 109 + len(scaler["step"]["absent"]) and net.gru.num_layers == 1
    assert net.head.in_features == 32 + 31 + len(scaler["static"]["absent"]) and net.head.out_features == 6
    assert net.drop.p == 0.2


def test_an_emission_enters_with_one_case_and_each_pair_follows_the_case_mask(two):
    data = gru.samples(two, WIND, "internal")
    frame = pd.concat([pd.read_parquet(p) for p in two.values()], ignore_index=True)
    frame = frame.sort_values("icao", key=lambda c: c.map(PHASE7_AIRPORTS.index), kind="stable").reset_index(drop=True)
    pairs = np.column_stack([ladder.case_mask(frame, WIND, k, "internal") for k in ft.LEADS])
    assert len(data) == pairs.any(axis=1).sum() < len(frame)
    np.testing.assert_array_equal(data.valid, pairs[pairs.any(axis=1)])
    assert not data.valid.all() and data.valid.any(axis=1).all()


# --------------------------------------------------------------------------- training
@pytest.fixture(scope="module")
def fit(two):
    data = gru.samples(two, WIND, "train")
    return data, gru.fit_scaler(data), gru.samples(two, WIND, "internal")


def _losses(monkeypatch, values):
    seen = []
    feed = iter(values)

    def fake(net, data, scaler):
        seen.append({n: v.clone() for n, v in net.state_dict().items()})
        return next(feed)

    monkeypatch.setattr(gru, "_bce", fake)
    return seen


def test_patience_5_stops_and_restores_the_best_epoch(fit, monkeypatch):
    data, scaler, internal = fit
    seen = _losses(monkeypatch, [1.0, 0.5, 0.5 - 5e-8, 0.6, 0.6, 0.6, 0.6, 0.1])
    result = gru.train(data, scaler, CONFIG, 20261201, internal=internal)
    assert (result["epochs"], result["ran"], result["hit_cap"]) == (2, 7, False)  # 5e-8 is not an improvement
    for name, value in seen[1].items():
        np.testing.assert_array_equal(result["weights"][name], value.numpy())


def test_a_training_the_cap_ends_goes_on_to_100_epochs_and_is_marked(fit, monkeypatch):
    assert (gru.MAX_EPOCHS, gru.RETRY_MAX_EPOCHS, gru.PATIENCE, gru.BATCH, gru.LR) == (50, 100, 5, 512, 1e-3)
    data, scaler, internal = fit
    monkeypatch.setattr(gru, "RETRY_MAX_EPOCHS", 3)
    _losses(monkeypatch, [1.0, 0.9, 0.8])
    result = gru.train(data, scaler, CONFIG, 20261201, internal=internal)
    assert (result["epochs"], result["ran"], result["hit_cap"]) == (3, 3, True)


def test_a_training_goes_on_from_its_checkpoint_bit_for_bit(fit, tmp_path):
    data, scaler, _ = fit
    whole = gru.train(data, scaler, CONFIG, 20261202, epochs=3)
    again = gru.train(data, scaler, CONFIG, 20261202, epochs=3)
    clock = {}
    first = gru.train(data, scaler, CONFIG, 20261202, epochs=3, checkpoint=tmp_path / "c.pt", key="k", clock=clock,
                      deadline=gru.time.monotonic() + 3600, log=lambda m: clock.update(slowest=7200.0))
    assert first is None and (tmp_path / "c.pt").is_file()  # the second epoch would not fit in the session
    with pytest.raises(ValueError, match="another training"):
        gru.train(data, scaler, CONFIG, 20261202, epochs=3, checkpoint=tmp_path / "c.pt", key="other")
    resumed = gru.train(data, scaler, CONFIG, 20261202, epochs=3, checkpoint=tmp_path / "c.pt", key="k")
    assert resumed["ran"] == resumed["epochs"] == 3
    for name, value in whole["weights"].items():
        np.testing.assert_array_equal(value, again["weights"][name])
        np.testing.assert_array_equal(value, resumed["weights"][name])
    other = gru.train(data, scaler, CONFIG, 20261203, epochs=3)
    assert any(not np.array_equal(v, other["weights"][n]) for n, v in whole["weights"].items())


def test_a_loss_that_is_not_finite_stops_the_training(fit, monkeypatch):
    data, scaler, internal = fit
    _losses(monkeypatch, [float("nan")])
    with pytest.raises(gru.NonFiniteLoss):
        gru.train(data, scaler, CONFIG, 20261201, internal=internal)
    broken = gru.Samples(**{**data.__dict__, "static": np.full_like(data.static, np.inf)})
    with pytest.raises(gru.NonFiniteLoss):
        gru.train(broken, scaler, CONFIG, 20261201, epochs=1)
    with pytest.raises(ValueError):
        gru.train(data, scaler, CONFIG, 20261201)


# --------------------------------------------------------------------------- jobs
def test_the_trainings_are_those_of_the_closed_inventory():
    configs = {"wind": CONFIG, "fog": CONFIG}
    nstar = {"wind": "d", "fog": "e"}
    for satellite, total in ((True, 66), (False, 54)):
        epochs = {(v.name, v.hazard): dict.fromkeys(ladder.GRU_SEEDS, 4)
                  for v in (*ladder.MAIN, *ladder.secondaries(satellite))}
        every = [j for stage in ("ladder", "secondary", "refit")
                 for j in gru.jobs(stage, satellite, nstar, configs, epochs)]
        assert len(every) == total == len({gru.job_id(j) for j in every})
    inventory = ladder.inventory()
    grid = inventory.loc[(inventory["item"] == "ladder") & (inventory["rung"] == "d")]
    assert {(r.hazard, r.config, int(s)) for r in grid.itertuples() for s in r.seeds.split()} == {
        (j["hazard"], json.dumps(j["config"], sort_keys=True), j["seed"]) for j in gru.jobs("ladder", True)}
    assert not gru.jobs("secondary", True, {"wind": "b", "fog": "c"}, {}, {})


# --------------------------------------------------------------------------- Kaggle session, Mac import, (e)
def _extra(tables):
    return {"protocol_sha256": "a" * 64, "lat_metar_min": 10.0, "satellite_branch": "mac",
            "base_table_sha256": {s: sha256_file(p) for s, p in tables.items()}, "code_sha256": gru.code_sha256(),
            "versions": {"torch": "2.15.0"}}


@pytest.fixture(scope="module")
def ladder_run(tables, tmp_path_factory):
    """One whole ladder stage: upload, Kaggle session (cut short once), import and (e)."""
    root = tmp_path_factory.mktemp("gru_run")
    extra = _extra(tables)
    gru_data.export(tables, root / "upload", {k: extra[k] for k in gru_data.RECORD_KEYS})
    extra |= gru_data.identity(root / "upload")
    todo = gru.jobs("ladder", True)
    run = functools.partial(gru.run_kernel, dataset_sha256=extra["dataset_sha256"])
    patch = pytest.MonkeyPatch()
    patch.setattr(gru, "RETRY_MAX_EPOCHS", 2)
    patch.setattr(gru, "RESERVE_S", 0)
    try:
        assert run(root / "upload", root / "session1", None, todo, session_s=0, log=lambda m: None) == 130
        assert not list((root / "session1").rglob("manifest.json"))
        assert run(root / "upload", root / "session2", None, todo[:1], log=lambda m: None) == 0
        shutil.copytree(root / "session2", root / "attached" / "earlier")
        log = []
        assert run(root / "upload", root / "session3", root / "attached", todo, log=log.append) == 0
    finally:
        patch.undo()
    assert any(m.startswith("resuming from") for m in log)
    first = gru.job_id(todo[0])
    assert not any(first in m for m in log if " epoch " in m)  # what was done is not trained again
    out = root / "units"
    for v in ladder.MAIN:
        for rung, configs in (("b", [{"C": 1.0}]), ("c", [world.SMALL_C[0]])):
            result = ladder.fit_rung(tables, v, rung, configs)
            ladder.publish(out / "ladder" / f"main_{v.hazard}_{rung}", extra, predictions=result["predictions"])
    mac.import_stage("ladder", todo, {}, [root / "session3"], tables, out, extra)
    mac.combine("ladder", out, True, None, extra)
    return root, out, todo, extra


def test_the_import_chooses_on_2023_with_the_mean_of_the_seeds_and_checks_parity(ladder_run, tables):
    root, out, todo, _ = ladder_run
    for hazard in ("wind", "fog"):
        unit = out / "ladder" / f"main_{hazard}_d"
        record = ladder.read_unit(unit)
        losses = []
        for config in ladder.GRU_GRID:
            jobs = [j for j in todo if j["hazard"] == hazard and j["config"] == config]
            frames = [pd.read_parquet(root / "session3/gru/jobs" / gru.job_id(j) / "internal.parquet")
                      .sort_values(["icao", "t0", "lead"]) for j in jobs]
            p = np.mean([f["p"].to_numpy() for f in frames], axis=0)
            losses.append(ladder.log_loss_sum(frames[0]["label"].to_numpy(), p) / len(p))
        assert record["config"] == ladder.GRU_GRID[int(np.argmin(losses))]
        np.testing.assert_allclose([s["log_loss"] for s in record["scores"]], losses, rtol=1e-12)
        assert set(record["parity_max_abs"]) == {str(s) for s in ladder.GRU_SEEDS}
        assert max(record["parity_max_abs"].values()) <= 1e-6
        got = pd.read_parquet(unit / "predictions.parquet")
        assert got["rung"].eq("d").all() and got["p"].dtype == np.float64
        np.testing.assert_allclose(got["p"], got[[f"p_s{s}" for s in ladder.GRU_SEEDS]].mean(axis=1), rtol=1e-12)
        combined = pd.read_parquet(out / "ladder" / f"main_{hazard}_e" / "predictions.parquet")
        assert len(combined) == len(got) and combined["rung"].eq("e").all()


def test_the_live_path_gives_the_predictions_of_the_unit_from_12_rows_per_emission(ladder_run, tables):
    _, out, _, _ = ladder_run
    unit = out / "ladder" / "main_wind_d"
    # a pickle this run published itself; Kaggle outputs are read as npz without unpickling
    model = joblib.load(unit / "models.joblib")
    stored = pd.read_parquet(unit / "predictions.parquet")
    whole = stored["t0"] - stored["t0"].dt.normalize() >= pd.Timedelta(hours=6)  # the synthetic days do not touch
    targets = stored.loc[whole & stored["icao"].isin(["LEMD", "GCXO"]), ["icao", "t0"]].drop_duplicates().iloc[::7]
    frame = pd.concat([pd.read_parquet(tables[s]) for s in ("LEMD", "GCXO")], ignore_index=True)
    keep = [(frame["icao"] == r.icao) & (frame["t0"] <= r.t0) & (frame["t0"] > r.t0 - pd.Timedelta(hours=6))
            for r in targets.itertuples()]
    got = gru.predict(model, frame.loc[np.logical_or.reduce(keep)], targets)
    both = stored.merge(got, on=["icao", "t0", "lead"], suffixes=("_unit", ""))
    assert len(got) == 6 * len(targets) and len(both) > 5 * len(targets)
    np.testing.assert_allclose(both["p"], both["p_unit"], atol=1e-9)
    # block by block gives the same probabilities as everything at once
    np.testing.assert_allclose(gru.predict(model, frame, targets, size=3).sort_values(["icao", "lead", "t0"])["p"],
                               got.sort_values(["icao", "lead", "t0"])["p"], rtol=0, atol=1e-12)
    last = targets.iloc[[-1]]
    gone = (frame["icao"] == last["icao"].iloc[0]) & (frame["t0"] == last["t0"].iloc[0] - pd.Timedelta(hours=5.5))
    with pytest.raises(gru.MissingHistory, match="1 of the 12"):
        gru.predict(model, frame.loc[~gone], targets)
    with pytest.raises(gru.MissingHistory):
        gru.predict(model, frame.loc[frame["icao"] == "LEMD"], targets)


def test_predict_batch_reads_no_history_so_rung_d_refuses_a_batch_without_it(ladder_run, tables):
    _, out, _, _ = ladder_run
    model = joblib.load(out / "ladder/main_wind_d/models.joblib")  # published by this run
    row = pd.read_parquet(tables["LEMD"]).iloc[100]
    document = {"schema": "awr-nowcast-inputs-v2", "t0": str(row["t0"]), "daily": [], "airports": {
        site: {"usable": {"wind": site == "LEMD", "fog": False}, "reports": [],
               "features": {name: float(row[name]) for name in ft.FEATURE_COLUMNS}} for site in PHASE7_AIRPORTS}}
    with pytest.raises(gru.MissingHistory, match="11 earlier"):
        gru.predict_batch(model, live.load_batch(document))


def test_blocks_hold_the_same_emissions_and_give_the_same_probabilities(ladder_run, tables):
    _, out, _, _ = ladder_run
    model = joblib.load(out / "ladder/main_wind_d/models.joblib")  # published by this run
    two = {site: tables[site] for site in ("LEMD", "LEBL")}
    whole = gru.samples(two, WIND, "validation")
    parts = list(gru.blocks(two, WIND, "validation", size=25))
    assert max(map(len, parts)) == 25 and sum(map(len, parts)) == len(whole)
    assert max(len(p.step) for p in parts) <= 25 + 11 + 11 + 1  # the block, 11 before it, gaps and the absent row
    seed = ladder.GRU_SEEDS[0]
    p = gru.infer(model["seeds"][seed], model["config"], model["scaler"], whole)
    q = np.concatenate([gru.infer(model["seeds"][seed], model["config"], model["scaler"], d) for d in parts])
    np.testing.assert_allclose(q, p, rtol=0, atol=1e-12)
    assert gru.INFER_BLOCK == 5_000


@pytest.mark.parametrize("damage", ["missing_job", "predictions", "cut_2023", "labels_2024", "code", "inputs",
                                    "dataset"])
def test_the_import_publishes_nothing_that_does_not_match(ladder_run, tables, tmp_path, damage):
    root, _, todo, extra = ladder_run
    shutil.copytree(root / "session3", tmp_path / "down")
    jobs = tmp_path / "down/gru/jobs"
    if damage == "missing_job":
        shutil.rmtree(jobs / gru.job_id(todo[-1]))
    elif damage == "predictions":  # another machine: every seed 1e-5 away, with a manifest that matches the file
        for job in todo:
            unit = jobs / gru.job_id(job)
            frame = pd.read_parquet(unit / "validation.parquet")
            frame.assign(p=frame["p"] * (1 - 1e-4) + 1e-5).to_parquet(unit / "validation.parquet", index=False)
            record = json.loads((unit / "manifest.json").read_text())
            record["files"]["validation.parquet"] = sha256_file(unit / "validation.parquet")
            (unit / "manifest.json").write_text(json.dumps(record))
    elif damage in ("cut_2023", "labels_2024"):
        # one configuration, the same fault in its three seeds, with manifests that match the files
        part = "internal" if damage == "cut_2023" else "validation"
        mine = [j for j in todo if damage == "labels_2024" or j["config"] == ladder.GRU_GRID[0]]
        for job in mine:
            unit = jobs / gru.job_id(job)
            frame = pd.read_parquet(unit / f"{part}.parquet")
            frame = frame.iloc[10:] if damage == "cut_2023" else frame.assign(label=1 - frame["label"])
            frame.to_parquet(unit / f"{part}.parquet", index=False)
            record = json.loads((unit / "manifest.json").read_text())
            record["files"][f"{part}.parquet"] = sha256_file(unit / f"{part}.parquet")
            (unit / "manifest.json").write_text(json.dumps(record))
    elif damage == "code":
        extra = extra | {"code_sha256": extra["code_sha256"] | {"ladder.py": "other"}}
    elif damage == "dataset":
        extra = extra | {"dataset_sha256": "0" * 64}
    else:
        extra = extra | {"lat_metar_min": 15.0}
    reason = {"predictions": "differ", "cut_2023": "internal cases", "labels_2024": "validation cases",
              "dataset": "another exported dataset", "inputs": "another lat_metar_min"}.get(damage)
    with pytest.raises((SystemExit, ValueError), match=reason):
        mac.import_stage("ladder", todo, {}, [tmp_path / "down"], tables, tmp_path / "units", extra)
    assert not (tmp_path / "units").exists()


def test_secondaries_and_refit_take_configuration_and_epochs_from_the_imported_units(ladder_run, tables, monkeypatch):
    root, out, _, extra = ladder_run
    monkeypatch.setattr(gru, "RETRY_MAX_EPOCHS", 2)
    monkeypatch.setattr(gru, "RESERVE_S", 0)
    nstar = {"wind": "a", "fog": "d"}
    chosen = ladder.read_unit(out / "ladder/main_fog_d")["config"]
    for stage, count in (("secondary", 9), ("refit", 12)):
        todo, sources = mac.plan(stage, out, extra, True, nstar)
        assert len(todo) == count and all(j["config"] == chosen and j["hazard"] == "fog" for j in todo)
        assert gru.run_kernel(root / "upload", root / stage, None, todo, dataset_sha256=extra["dataset_sha256"],
                              log=lambda m: None) == 0
        mac.import_stage(stage, todo, sources, [root / stage], tables, out, extra)
    # a unit of another exported dataset is not taken by the later stages
    for stage in ("secondary", "refit"):
        with pytest.raises(SystemExit, match="another dataset_sha256"):
            mac.plan(stage, out, extra | {"dataset_sha256": "0" * 64}, True, nstar)
    with pytest.raises(SystemExit, match="another dataset_sha256"):
        mac.combine("ladder", out, True, None, extra | {"dataset_sha256": "0" * 64})
    cut = ladder.read_unit(out / "secondary/v1500_fog_d")
    refit = ladder.read_unit(out / "refit/v1500_fog_d")
    assert refit["epochs"] == cut["epochs"] and "predictions.parquet" not in refit["files"]
    assert refit["cut_2024_manifest_sha256"] == sha256_file(out / "secondary/v1500_fog_d/manifest.json")
    assert len(joblib.load(out / "secondary/without_l2_fog_d/models.joblib")["scaler"]["step"]["mean"]) == 90
    assert not (out / "secondary/wind3h_wind_d").exists()


def test_the_session_refuses_an_upload_with_anything_of_2025(ladder_run, tmp_path):
    root, _, todo, extra = ladder_run
    shutil.copytree(root / "upload", tmp_path / "upload")
    path = tmp_path / "upload/LEMD.parquet"
    frame = pd.read_parquet(path)
    frame.loc[len(frame) - 1, "t0"] = pd.Timestamp("2025-01-01 00:20", tz="UTC")
    gru_data.write_parquet(frame, path)
    manifest = json.loads((tmp_path / "upload/manifest.json").read_text())
    manifest["files"]["LEMD.parquet"] = sha256_file(path)
    gru_data.write_manifest(tmp_path / "upload", manifest)
    with pytest.raises(ValueError, match="2025"):
        gru.run_kernel(tmp_path / "upload", tmp_path / "working", None, todo,
                       dataset_sha256=extra["dataset_sha256"], log=lambda m: None)
    assert not (tmp_path / "working").exists()


def test_the_wind3h_network_has_4_outputs(two):
    variant = next(v for v in ladder.SECONDARY if v.name == "wind3h")
    data = gru.samples(two, variant, "train")
    assert data.y.shape[1] == 4
    result = gru.train(data, gru.fit_scaler(data), CONFIG, 20261201, epochs=1)
    assert len(result["weights"]["head.bias"]) == 4


# --------------------------------------------------------------------------- kernels
def _config(script):
    text = script.read_text()
    return json.loads(text.split('CONFIG = json.loads(r"""', 1)[1].split('""")', 1)[0]), text


def test_the_kernels_are_private_three_at_most_and_carry_code_that_imports_alone(tmp_path):
    todo = gru.jobs("ladder", True)
    with pytest.raises(SystemExit):
        build.write_kernels(tmp_path / "k", "someone", "ladder", todo)
    folders = build.write_kernels(tmp_path / "k", "someone", "ladder", todo, resume=True, dataset_sha256="d" * 64)
    assert len(folders) == 3
    dealt = []
    for part, folder in enumerate(folders, 1):
        meta = json.loads((folder / "kernel-metadata.json").read_text())
        assert meta["is_private"] == "true" and meta["enable_gpu"] == "false"
        assert meta["dataset_sources"] == ["someone/awr-gru-dev"]
        assert meta["kernel_sources"] == [f"someone/awr-gru-ladder-{part}"]
        config, text = _config(folder / meta["code_file"])
        ast.parse(text)
        assert config["dataset_sha256"] == "d" * 64 and 'dataset_sha256=CONFIG["dataset_sha256"]' in text
        assert "torch==2.15.0" in text and "Secrets" not in text and "get_secret" not in text
        dealt += config["jobs"]
    assert sorted(map(gru.job_id, dealt)) == sorted(map(gru.job_id, todo))
    code = text.split('CODE = "', 1)[1].split('"', 1)[0]
    zipfile.ZipFile(io.BytesIO(base64.b64decode(code))).extractall(tmp_path / "code")
    out = subprocess.run(
        [sys.executable, "-I", "-c", "import sys; sys.path.insert(0, sys.argv[1])\n"
         "from awr.nowcast import gru\nprint(gru.__file__)\nprint(sorted(gru.code_sha256().items()))",
         str(tmp_path / "code")], cwd=tmp_path, check=True, capture_output=True, text=True).stdout.splitlines()
    assert out[0].startswith(str((tmp_path / "code").resolve())) or out[0].startswith(str(tmp_path / "code"))
    assert out[1] == str(sorted(gru.code_sha256().items()))
    speed = build.write_kernels(tmp_path / "s", "someone", "speed", [], speed=True)
    config, _ = _config(speed[0] / "awr-gru-speed.py")
    assert len(speed) == 1 and config["speed"] and not config["jobs"]
    assert json.loads((speed[0] / "kernel-metadata.json").read_text())["dataset_sources"] == []
    with pytest.raises(SystemExit):
        build.write_kernels(tmp_path / "n", "someone", "secondary", [])


def test_the_speed_measure_uses_random_tensors_only():
    result = gru.measure_speed(batches=1)
    assert [r["hidden"] for r in result] == [32, 64] and all(r["seconds_per_batch"] > 0 for r in result)


# --------------------------------------------------------------------------- identity of a resumed session
def _changed_dataset(root, tmp_path, tables):
    """The same declared provenance over other parquets: one feature of one airport changed."""
    shutil.copytree(root / "upload", tmp_path / "upload2")
    path = tmp_path / "upload2/LEMD.parquet"
    gru_data.write_parquet(pd.read_parquet(path).assign(s=0.0), path)
    manifest = json.loads((tmp_path / "upload2/manifest.json").read_text())
    manifest["files"]["LEMD.parquet"] = sha256_file(path)
    gru_data.write_manifest(tmp_path / "upload2", manifest)
    return tmp_path / "upload2", gru_data.identity(tmp_path / "upload2")["dataset_sha256"]


@pytest.mark.parametrize("left", ["finished", "checkpoint"])
def test_a_session_does_not_go_on_over_another_dataset_or_environment(ladder_run, tables, tmp_path, monkeypatch, left):
    root, _, todo, extra = ladder_run
    monkeypatch.setattr(gru, "RETRY_MAX_EPOCHS", 2)
    monkeypatch.setattr(gru, "RESERVE_S", 0)
    first, same = todo[:1], extra["dataset_sha256"]
    if left == "finished":
        shutil.copytree(root / "session2/gru", tmp_path / "attached/gru")
    else:
        monkeypatch.setattr(gru, "infer", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt))
        with pytest.raises(KeyboardInterrupt):
            gru.run_kernel(root / "upload", tmp_path / "attached", None, first, dataset_sha256=same, log=lambda m: None)
        monkeypatch.undo()
        monkeypatch.setattr(gru, "RETRY_MAX_EPOCHS", 2)
        monkeypatch.setattr(gru, "RESERVE_S", 0)
        assert list((tmp_path / "attached/gru/checkpoints").glob("*.pt"))
    other, fingerprint = _changed_dataset(root, tmp_path, tables)

    def go(data, sha, name):
        return gru.run_kernel(data, tmp_path / name, tmp_path / "attached", first, dataset_sha256=sha,
                              log=lambda m: None)

    with pytest.raises(ValueError, match="not the one this kernel was built for"):
        go(other, same, "a")
    with pytest.raises(ValueError, match="another training|already there"):
        go(other, fingerprint, "b")
    real = gru.environment()
    monkeypatch.setattr(gru, "environment", lambda: real | {"numpy": "0.0"})
    with pytest.raises(ValueError, match="another training|already there"):
        go(root / "upload", same, "c")
    monkeypatch.setattr(gru, "environment", lambda: real)
    assert go(root / "upload", same, "d") == 0
    record = json.loads(next((tmp_path / "d/gru/jobs").glob("*/manifest.json")).read_text())
    assert record["environment"] == real and set(record["inputs"]["dataset_files"]) == set(gru_data.FILES)


# --------------------------------------------------------------------------- the 9 h of a session (simulated clock)
class Clock:
    def __init__(self, monkeypatch, per_batch=0.0, per_prediction=0.0):
        self.now, self.per_batch = 0.0, per_batch
        monkeypatch.setattr(gru, "time", types.SimpleNamespace(monotonic=lambda: self.now,
                                                               perf_counter=lambda: self.now))
        real_batch, real_infer = gru.batch, gru.infer

        def batch(data, rows, scaler, masked):
            self.now += self.per_batch if masked else 0.0
            return real_batch(data, rows, scaler, masked)

        def infer(*args, **kwargs):
            self.now += per_prediction
            return real_infer(*args, **kwargs)

        monkeypatch.setattr(gru, "batch", batch)
        monkeypatch.setattr(gru, "infer", infer)


def test_an_epoch_that_reaches_the_deadline_is_dropped_and_run_again(fit, tmp_path, monkeypatch):
    data, scaler, _ = fit
    monkeypatch.setattr(gru, "BATCH", 32)
    batches = -(-len(data) // gru.BATCH)
    assert batches > 2
    whole = gru.train(data, scaler, CONFIG, 20261201, epochs=3)
    clock = Clock(monkeypatch, per_batch=100.0)
    saved, kept = {}, []

    def slower_after_the_first(message):  # epoch 2 starts with room by the estimate and then takes longer
        kept.append((tmp_path / "c.pt").read_bytes())
        clock.per_batch = 300.0

    deadline = 100.0 * batches * 2.5
    got = gru.train(data, scaler, CONFIG, 20261201, epochs=3, checkpoint=tmp_path / "c.pt", key="k",
                    deadline=deadline, clock=saved, log=slower_after_the_first)
    assert got is None and deadline <= clock.now < deadline + 300.0  # stopped inside epoch 2
    assert (tmp_path / "c.pt").read_bytes() == kept[0]  # the checkpoint is still that of epoch 1
    assert gru.torch.load(tmp_path / "c.pt", weights_only=True)["epoch"] == 1
    assert saved["slowest"] > 100.0 * batches  # what the cut epoch had already taken counts
    # the next session knows how long an epoch takes: its first one is tried, a second one that cannot fit is not
    clock.now, clock.per_batch = 0.0, 100.0
    fresh = {}
    got = gru.train(data, scaler, CONFIG, 20261201, epochs=3, checkpoint=tmp_path / "c.pt", key="k",
                    deadline=100.0 * batches * 1.5, clock=fresh, log=lambda m: None)
    assert got is None and clock.now == 100.0 * batches and fresh["slowest"] == 100.0 * batches
    assert gru.torch.load(tmp_path / "c.pt", weights_only=True)["epoch"] == 2
    resumed = gru.train(data, scaler, CONFIG, 20261201, epochs=3, checkpoint=tmp_path / "c.pt", key="k")
    for name, value in whole["weights"].items():
        np.testing.assert_array_equal(value, resumed["weights"][name])


def test_predictions_wait_for_the_next_session_when_only_the_reserve_is_left(ladder_run, tmp_path, monkeypatch):
    root, _, todo, extra = ladder_run
    assert (gru.SESSION_S, gru.RESERVE_S) == (9 * 3600, 1800)
    monkeypatch.setattr(gru, "RETRY_MAX_EPOCHS", 1)
    clock = Clock(monkeypatch, per_batch=1000.0, per_prediction=500.0)
    log = []

    def go(name, previous, session_s):
        clock.now = 0.0
        return gru.run_kernel(root / "upload", tmp_path / name, previous, todo[:1], session_s=session_s,
                              dataset_sha256=extra["dataset_sha256"], log=log.append)

    batches = -(-len(gru.samples({s: root / "upload" / f"{s}.parquet" for s in PHASE7_AIRPORTS}, WIND, "train"))
                // gru.BATCH)
    # room to train, but the last batch ends inside the reserve: nothing is predicted nor published
    assert go("s1", None, 1000.0 * batches - 1 + gru.RESERVE_S) == 130
    assert list((tmp_path / "s1/gru/checkpoints").glob("*.pt")) and not list((tmp_path / "s1").rglob("manifest.json"))
    assert json.loads((tmp_path / "s1/gru/clock.json").read_text())["slowest"] >= 1000.0 * batches
    shutil.copytree(tmp_path / "s1/gru", tmp_path / "attached/gru")
    log.clear()
    assert go("s2", tmp_path / "attached", gru.SESSION_S + 1000.0 * batches) == 0
    published = list((tmp_path / "s2/gru/jobs").glob("*/manifest.json"))
    assert len(published) == 1
    assert json.loads((tmp_path / "s2/gru/clock.json").read_text())["publish"] > 0
    # a publication that took longer than the reserve raises it
    record = {}
    assert not gru.run_job(todo[1], {}, tmp_path / "j", tmp_path / "c", record, end=clock.now + 3000,
                           clock={"publish": 2000.0}, log=log.append)


@pytest.mark.parametrize("foreign", ["another_kernel", "extra_file", "extra_folder", "other_script", "a_link", "a_file"])
def test_the_generator_replaces_only_its_own_kernels(tmp_path, monkeypatch, foreign):
    todo = gru.jobs("ladder", True)
    out = tmp_path / "ladder"

    def write():
        return build.write_kernels(out, "someone", "ladder", todo, dataset_sha256="d" * 64)

    write()
    write()  # its own earlier output is replaced
    if foreign == "another_kernel":
        meta = out / "part1/kernel-metadata.json"
        meta.write_text(json.dumps(json.loads(meta.read_text()) | {"title": "mine", "id": "someone/mine"}))
    elif foreign == "extra_file":
        (out / "part2/notes.txt").write_text("keep")
    elif foreign == "extra_folder":
        (out / "other").mkdir()
    elif foreign == "other_script":
        (out / "part3/awr-gru-ladder-3.py").write_text("print('mine')\n")
    elif foreign == "a_link":
        shutil.move(out, tmp_path / "elsewhere")
        out.symlink_to(tmp_path / "elsewhere")
    else:
        shutil.rmtree(out)
        out.write_text("keep")
    root = out if out.is_dir() else tmp_path
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    with pytest.raises(SystemExit, match="not replaced"):
        write()
    assert {p: p.read_bytes() for p in root.rglob("*") if p.is_file()} == before


def test_a_generation_that_fails_leaves_the_earlier_kernels(tmp_path, monkeypatch):
    out = tmp_path / "speed"
    first = build.write_kernels(out, "someone", "speed", [], speed=True)[0]
    before = (first / "awr-gru-speed.py").read_bytes()

    def dies(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(build.json, "dumps", dies)
    with pytest.raises(KeyboardInterrupt):
        build.write_kernels(out, "someone", "speed", [], speed=True)
    assert (first / "awr-gru-speed.py").read_bytes() == before and [p.name for p in tmp_path.iterdir()] == ["speed"]

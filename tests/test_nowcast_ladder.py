import importlib.util
import json
import shutil
from argparse import Namespace
from dataclasses import replace
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import pytest
from scipy.special import expit

from awr.custody import PHASE7_AIRPORTS, sha256_file
from awr.nowcast import features as ft
from awr.nowcast import ladder, refs
from awr.nowcast.metar_text import from_iem
from awr.nowcast.tramo import CUT_DELAY, Case, assign_tramo

LAT = pd.Timedelta(minutes=10)


def _script(name, folder="scripts"):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).parents[1] / folder / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cli = _script("phase8_ladder")
sealed_world = _script("test_nowcast_refs", "tests")  # its synthetic receipts repository and G0 annex


def _days(first, n):
    return list(pd.date_range(first, periods=n, tz="UTC"))


# Fit rows before and after 2020-10-15, both year boundaries, internal validation and validation.
DAYS = (_days("2019-03-01", 8) + _days("2021-05-01", 8) + _days("2022-12-31", 1) + _days("2023-06-01", 6)
        + _days("2024-06-01", 6) + _days("2024-12-31", 1))
T0 = pd.DatetimeIndex([d + pd.Timedelta(minutes=20 + 30 * i) for d in DAYS for i in range(48)]).as_unit("ns")


def _table(site, seed):
    rng = np.random.default_rng(seed)
    n = len(T0)
    columns = {name: rng.normal(size=n) for name in ft.FEATURE_COLUMNS}
    signal = rng.normal(size=n)
    columns["s"] = signal
    columns["d1h_s"] = np.where(rng.random(n) < 0.2, np.nan, rng.normal(size=n))
    columns["wind_event_last_two"] = (rng.random(n) < 0.2).astype(float)
    for name in ft.DAILY_COLUMNS:
        if "_missing_" in name:
            columns[name] = np.zeros(n)
    columns["sat_missing"] = np.zeros(n)
    frame = pd.DataFrame({"icao": site, "t0": T0, "has_metar_wind": rng.random(n) > 0.02,
                          "has_metar_fog": rng.random(n) > 0.02, **columns})
    extra = {}
    for event, leads in (("wind", ft.LEADS), ("v800", ft.LEADS), ("v1500", ft.LEADS), ("wind3h", range(3, 7))):
        for k in leads:
            y = (rng.random(n) < expit(2.5 * signal - 2)).astype(float)
            y[rng.random(n) < 0.03] = np.nan
            extra[f"y_{event}_k{k}"] = y
    for k in ft.LEADS:
        extra[f"tramo_k{k}"] = [assign_tramo(Case(t, k)) for t in T0]
        extra[f"tramo_refit_k{k}"] = [assign_tramo(Case(t, k), refit=True) for t in T0]
    return pd.concat([frame, pd.DataFrame(extra)], axis=1)


@pytest.fixture(scope="module")
def tables(tmp_path_factory):
    folder = tmp_path_factory.mktemp("base_table")
    out = {}
    for i, site in enumerate(PHASE7_AIRPORTS):
        out[site] = folder / f"{site}.parquet"
        _table(site, i).to_parquet(out[site], index=False)
    return out


def _frame(tables):
    return pd.concat([pd.read_parquet(p) for p in tables.values()], ignore_index=True)


WIND = ladder.Variant("main", "wind", "wind", leads=(1, 6))
SMALL_C = ({"learning_rate": 0.1, "max_leaf_nodes": 15, "min_samples_leaf": 200},
           {"learning_rate": 0.05, "max_leaf_nodes": 15, "min_samples_leaf": 50})


# --------------------------------------------------------------------------- masking
def test_mask_vectors_are_the_two_draws_of_the_protocol():
    daily, sat = ladder.mask_vectors()
    rng = np.random.default_rng(20261201)
    assert len(daily) == len(sat) == 679  # 7-day blocks from 2012-01-01 to 2024-12-31
    np.testing.assert_array_equal(daily, rng.random(679) < 0.15)
    np.testing.assert_array_equal(sat, rng.random(679) < 0.15)
    assert 0.10 < daily.mean() < 0.20 and 0.10 < sat.mean() < 0.20 and (daily != sat).any()


def test_masking_is_by_calendar_block_and_leaves_the_rest():
    daily, sat = ladder.mask_vectors()
    only_daily, only_sat = np.flatnonzero(daily & ~sat)[0], np.flatnonzero(sat & ~daily)[0]
    neither = np.flatnonzero(~daily & ~sat)[0]
    start = pd.Timestamp("2012-01-01 00:20Z")
    t0 = pd.DatetimeIndex([start + pd.Timedelta(days=int(7 * b + d)) for b in (only_daily, only_sat, neither)
                           for d in (0, 6)])
    names = ladder.feature_names("fog", 2)
    X = np.full((len(t0), len(names)), 5.0)
    ladder.apply_masking(X, names, t0)
    column = {n: X[:, i] for i, n in enumerate(names)}
    np.testing.assert_array_equal(column["a0_fog_logit_k2"], [np.nan, np.nan, 5, 5, 5, 5])
    np.testing.assert_array_equal(column["a0_fog_missing_k2"], [1, 1, 5, 5, 5, 5])
    np.testing.assert_array_equal(column["sat_missing"], [5, 5, 1, 1, 5, 5])
    np.testing.assert_array_equal(column["d60_cth_min_r1"], [5, 5, np.nan, np.nan, 5, 5])
    np.testing.assert_array_equal(column["s"], np.full(6, 5.0))
    with pytest.raises(ValueError):
        ladder.mask_flags(pd.DatetimeIndex(["2025-01-01 00:20Z"]))


# --------------------------------------------------------------------------- features and cases
@pytest.mark.parametrize("hazard", ["wind", "fog"])
def test_a_model_sees_both_metar_blocks_and_only_the_a0_of_its_hazard_at_its_lead(hazard):
    names = ladder.feature_names(hazard, 3)
    assert set(ft.METAR_COLUMNS) <= set(names)
    assert "sun_elev_k3_deg" in names and "sun_elev_t0_deg" in names and "sun_elev_k2_deg" not in names
    assert [n for n in names if n.startswith("a0_")] == [f"a0_{hazard}_logit_k3", f"a0_{hazard}_missing_k3"]
    assert set(names) <= set(ft.FEATURE_COLUMNS)
    without = ladder.feature_names(hazard, 3, satellite=False)
    assert set(names) - set(without) == set(ft.SATELLITE_COLUMNS)


def test_cases_follow_the_periods_and_training_alone_is_masked(tables):
    frame = _frame(tables)
    usable = frame["has_metar_wind"] & frame["y_wind_k6"].notna()
    year = frame["t0"].dt.year
    valid_year = (frame["t0"] + pd.Timedelta(hours=6)).dt.year
    whole = year == valid_year  # purged on both sides of a cut otherwise
    for period, years in (("train", (2019, 2021, 2022)), ("internal", (2023,)), ("validation", (2024,)),
                          ("refit", (2019, 2021, 2022, 2023, 2024))):
        block = ladder.load_block(tables, WIND, 6, period)
        expected = usable & year.isin(years)
        if period == "refit":
            expected &= (valid_year < 2025)
            purged = None
        else:
            expected &= whole
            purged = block.cases["t0"] + pd.Timedelta(hours=6)
            assert (purged.dt.year == block.cases["t0"].dt.year).all()
        assert len(block.y) == expected.sum()  # every case, never a sample
        daily = block.X[:, block.names.index("a0_wind_missing_k6")]
        flags = ladder.mask_flags(block.cases["t0"])[0] if period in ("train", "refit") else np.zeros(len(daily), bool)
        np.testing.assert_array_equal(daily == 1, flags)
    train = ladder.load_block(tables, WIND, 6, "train")
    assert ladder.mask_flags(train.cases["t0"])[0].any()  # the synthetic fit rows do hit a masked block
    assert train.cases["daily_present"].all()  # the flag of the predictions is that before masking
    late = ladder.load_block(tables, replace(WIND, start=pd.Timestamp("2020-10-15", tz="UTC")), 6, "train")
    assert late.cases["t0"].min().year == 2021 and len(late.y) < len(train.y)


def test_a_partial_base_table_is_refused(tables, tmp_path):
    ladder.check_tables(tables, T0)
    short = tmp_path / "LEMD.parquet"
    pd.read_parquet(tables["LEMD"]).iloc[1:].to_parquet(short, index=False)
    with pytest.raises(ValueError, match="every issue time"):
        ladder.check_tables(tables | {"LEMD": short}, T0)
    with pytest.raises(ValueError, match="12 airports"):
        ladder.check_tables({k: v for k, v in tables.items() if k != "LEMD"}, T0)


# --------------------------------------------------------------------------- (b)
def test_logistic_design_has_deviation_coding_indicators_and_scaling():
    values = np.array([[1.0, np.nan], [3.0, 4.0], [5.0, 8.0], [np.nan, 6.0]])
    X = np.column_stack([values, np.eye(12)[[0, 5, 11, 0]]])
    scaler = ladder.scaler_of(X)
    assert scaler["absent"] == [0, 1]
    design = ladder.logistic_design(X, scaler)
    assert design.shape == (4, 2 + 2 + 11)
    np.testing.assert_allclose(design[:3, 0], (np.array([1, 3, 5]) - 3) / np.std([1, 3, 5]))
    assert design[3, 0] == 0 and design[0, 1] == 0
    np.testing.assert_array_equal(design[:, 2:4], [[0, 1], [0, 0], [0, 0], [1, 0]])
    airport = design[:, 4:]
    np.testing.assert_array_equal(airport[0], np.eye(11)[0])
    np.testing.assert_array_equal(airport[1], np.eye(11)[5])
    np.testing.assert_array_equal(airport[2], -np.ones(11))


@pytest.mark.parametrize("period", ["train", "refit"])
def test_the_design_built_in_place_is_that_of_the_whole_matrix(tables, period):
    design, scaler, y, names = ladder.load_design(tables, WIND, 1, period)
    block = ladder.load_block(tables, WIND, 1, period, np.float32)
    expected = ladder.scaler_of(block.X)
    assert names == block.names and scaler["absent"] == expected["absent"] and scaler["absent"]
    np.testing.assert_array_equal(scaler["mean"], expected["mean"])
    np.testing.assert_array_equal(scaler["scale"], expected["scale"])
    assert design.dtype == np.float32
    np.testing.assert_array_equal(design, ladder.logistic_design(block.X, expected, np.float32))
    np.testing.assert_array_equal(y, block.y)


def test_rung_b_learns_chooses_on_2023_and_never_reads_2024_labels(tables, tmp_path):
    configs = ({"C": 1e-6}, {"C": 1.0})
    result = ladder.fit_rung(tables, WIND, "b", configs)
    assert result["config"] == {"C": 1.0}  # the over-penalised one loses on 2023
    predictions = result["predictions"]
    assert set(predictions["t0"].dt.year) == {2024} and set(predictions["lead"]) == {1, 6}
    assert len(predictions) == sum(result["rows"][k]["validation"] for k in (1, 6))
    brier = np.mean((predictions["p"] - predictions["label"]) ** 2)
    assert brier < 0.8 * np.var(predictions["label"])
    # the model predicts the same from rows of the table
    frame = _frame(tables).merge(predictions.loc[predictions["lead"].eq(6), ["icao", "t0", "p"]], on=["icao", "t0"])
    np.testing.assert_allclose(ladder.predict_frame(result["models"][6], frame), frame["p"], rtol=0, atol=1e-12)

    changed = {}
    for site, path in tables.items():
        data = pd.read_parquet(path)
        later = data["t0"] >= pd.Timestamp("2024-01-01", tz="UTC")
        for k in (1, 6):
            data.loc[later, f"y_wind_k{k}"] = 1 - data.loc[later, f"y_wind_k{k}"]
        changed[site] = tmp_path / f"{site}.parquet"
        data.to_parquet(changed[site], index=False)
    again = ladder.fit_rung(changed, WIND, "b", configs)
    np.testing.assert_array_equal(again["predictions"]["p"], predictions["p"])
    assert again["config"] == result["config"]


# --------------------------------------------------------------------------- (c)
def test_rung_c_stops_on_2023_and_the_refit_takes_those_iterations(tables):
    result = ladder.fit_rung(tables, WIND, "c", SMALL_C)
    scores = result["scores"]
    pooled = scores.groupby("config")["log_loss_sum"].sum() / scores.groupby("config")["n"].sum()
    assert result["config"] == SMALL_C[int(pooled.idxmin())]
    for lead, model in result["models"].items():
        internal = ladder.load_block(tables, WIND, lead, "internal")
        losses = [ladder.log_loss_sum(internal.y, p[:, 1])
                  for p in model["estimator"].staged_predict_proba(internal.X)]
        assert model["iterations"] == result["iterations"][lead] == int(np.argmin(losses)) + 1
        assert model["iterations"] < model["estimator"].n_iter_ < ladder.HGB_MAX_ITER
        assert model["estimator"].n_features_in_ == len(model["features"]) + 12
    refit = ladder.refit_rung(tables, WIND, "c", result["config"], result["iterations"])
    for lead, model in refit.items():
        assert model["estimator"].n_iter_ == result["iterations"][lead]
        assert model["rows"] > result["rows"][lead]["train"] + result["rows"][lead]["internal"]


def test_reaching_the_cap_fits_again_with_the_higher_one_before_predicting(tables, monkeypatch):
    one = replace(WIND, leads=(1,))
    whole = ladder.fit_rung(tables, one, "c", SMALL_C[:1])
    assert whole["scores"]["max_iter"].eq(600).all() and not whole["scores"]["hit_cap"].any()

    monkeypatch.setattr(ladder, "HGB_MAX_ITER", 2)
    monkeypatch.setattr(ladder, "HGB_RETRY_MAX_ITER", 600)
    again = ladder.fit_rung(tables, one, "c", SMALL_C[:1])
    assert again["scores"]["max_iter"].eq(600).all() and not again["scores"]["hit_cap"].any()
    np.testing.assert_array_equal(again["predictions"]["p"], whole["predictions"]["p"])

    monkeypatch.setattr(ladder, "HGB_RETRY_MAX_ITER", 4)
    capped = ladder.fit_rung(tables, one, "c", SMALL_C[:1])
    assert capped["scores"]["hit_cap"].all() and capped["scores"]["max_iter"].eq(4).all()
    assert capped["models"][1]["estimator"].n_iter_ == 4


# --------------------------------------------------------------------------- (a)
def _reports(site):
    times = pd.date_range("2022-01-01 00:00Z", "2024-06-30 23:30Z", freq="30min")
    rng = np.random.default_rng(3)
    wind = np.where(rng.random(len(times)) < 0.2, "34030G40KT", "27003KT")
    vis = np.where(rng.random(len(times)) < 0.2, "0200 FG", "9999")
    text = [f"{site} {t:%d%H%M}Z {w} {v} 10/07 Q1015" for t, w, v in zip(times, wind, vis)]
    return pd.DataFrame({"valid": times, "metar": text})


def test_persistence_reads_the_written_references_and_checks_the_state(tmp_path):
    site = "LEBB"
    metar = _reports(site)
    labels, cases, _ = refs.site_frames(site, from_iem(site, metar), pd.Timestamp("2022-01-01", tz="UTC"),
                                        pd.Timestamp("2024-01-01", tz="UTC"), LAT)
    cut = pd.Timestamp("2024-01-01", tz="UTC")
    built = refs.build_refs(labels, cases, None, cut, LAT)
    refs.write_refs(built, tmp_path)
    folder = tmp_path / "cut_2024-01-01"
    ptables, climatology = ladder.load_refs(folder, LAT, cut)
    with pytest.raises(ValueError, match="LAT_METAR"):
        ladder.load_refs(folder, pd.Timedelta(minutes=15), cut)
    # a whole, consistent set of another cut (it saw the labels of 2024) in the folder of the validation one
    refs.write_refs(refs.build_refs(labels, cases, None, pd.Timestamp("2025-01-01", tz="UTC"), LAT), tmp_path)
    wrong = tmp_path / "wrong" / "cut_2024-01-01"
    shutil.copytree(tmp_path / "cut_2025-01-01", wrong)
    with pytest.raises(ValueError, match="cut 2025-01-01"):
        ladder.load_refs(wrong, LAT, ladder.VALIDATION_CUT)

    t0 = pd.date_range("2024-06-01 00:20Z", periods=200, freq="30min").as_unit("ns")
    states = cli.archive_states(LAT, metar=lambda s: metar)
    state = states(site, t0 - CUT_DELAY)
    pd.testing.assert_frame_equal(state, refs.metar_state(site, from_iem(site, metar), t0 - CUT_DELAY, LAT),
                                  check_dtype=False)
    table = _table(site, 1).iloc[:len(t0)].assign(
        t0=t0, has_metar_wind=True, has_metar_fog=True, wind_event_last_two=state["wind"].to_numpy(),
        **{f"tramo_k{k}": "validacion" for k in ft.LEADS})
    path = tmp_path / f"{site}.parquet"
    table.to_parquet(path, index=False)
    variant = ladder.Variant("main", "wind", "wind", leads=(2,))
    got = ladder.persistence_predictions({site: path}, variant, ptables, climatology, states)
    keep = table["y_wind_k2"].notna().to_numpy()
    frame = pd.DataFrame({"icao": site, "event": "wind", "t0": t0[keep], "lead": 2,
                          "state": state["wind"].to_numpy()[keep]})
    expected = refs.persistence_at(built.ptables, built.climatology, frame)["p"]
    np.testing.assert_allclose(got["p"], expected, rtol=0, atol=1e-11)
    assert set(got["rung"]) == {"a"} and len(got) == keep.sum() and got["p"].nunique() > 1

    table.assign(wind_event_last_two=1 - table["wind_event_last_two"]).to_parquet(path, index=False)
    with pytest.raises(ValueError, match="differs from the base table"):
        ladder.persistence_predictions({site: path}, variant, ptables, climatology, states)
    with open(folder / "persistence.csv", "a") as handle:
        handle.write("\n")
    with pytest.raises(ValueError, match="SHA-256"):
        ladder.load_refs(folder, LAT, cut)


# --------------------------------------------------------------------------- inventory
def test_inventory_is_the_closed_list_of_the_protocol():
    table = ladder.inventory()
    grid = table.loc[table["item"].eq("ladder")]
    assert grid.groupby(["hazard", "rung"]).size().to_dict() == {
        (h, r): n for h in ("wind", "fog") for r, n in (("b", 4), ("c", 8), ("d", 4))}
    assert set(grid.loc[grid["rung"].eq("d"), "seeds"]) == {"20261201 20261202 20261203"}
    secondary = table.loc[table["item"].eq("secondary")]
    assert sorted(zip(secondary["variant"], secondary["hazard"])) == [
        ("since_2020_10", "fog"), ("since_2020_10", "wind"), ("v1500", "fog"), ("wind3h", "wind"),
        ("without_l2", "fog"), ("without_l2", "wind")]
    assert secondary.loc[secondary["variant"].eq("wind3h"), "leads"].item() == "3 4 5 6"
    assert table["item"].eq("final_refit").sum() == 8
    for kind in ("reference_C", "reference_P"):
        assert sorted(zip(table.loc[table["item"].eq(kind), "cut"], table.loc[table["item"].eq(kind), "event"])) == [
            (c, e) for c in ("2023-01-01", "2024-01-01", "2025-01-01") for e in ("v1500", "v800", "wind")]
    assert table["item"].str.startswith("mapping_D_").sum() == 12
    assert not table.duplicated().any()
    without = ladder.inventory(satellite=False)
    assert "without_l2" not in set(without["variant"]) and len(table) - len(without) == 4


# --------------------------------------------------------------------------- publication
def test_a_fit_is_published_whole_or_not_at_all(tmp_path, monkeypatch):
    unit = tmp_path / "ladder" / "main_wind_b"
    first = pd.DataFrame({"p": [0.1, 0.2]})

    def dies(*args, **kwargs):
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(ladder.joblib, "dump", dies)  # after the predictions, before the model and the manifest
        with pytest.raises(KeyboardInterrupt):
            ladder.publish(unit, {"run": 1}, models={1: "m"}, predictions=first)
    with pytest.raises(ValueError, match="missing"):
        ladder.read_unit(unit)

    ladder.publish(unit, {"run": 1}, models={1: "m"}, predictions=first)
    assert ladder.read_unit(unit)["run"] == 1
    with monkeypatch.context() as patch:
        patch.setattr(ladder.joblib, "dump", dies)
        with pytest.raises(KeyboardInterrupt):
            ladder.publish(unit, {"run": 2}, models={1: "n"}, predictions=first * 2)
    assert ladder.read_unit(unit)["run"] == 1  # the earlier unit, untouched
    pd.testing.assert_frame_equal(pd.read_parquet(unit / "predictions.parquet"), first)

    ladder.publish(unit, {"run": 3}, models={1: "n"}, predictions=first * 2)
    assert ladder.read_unit(unit)["run"] == 3
    (first * 3).to_parquet(unit / "predictions.parquet")
    with pytest.raises(ValueError, match="predictions.parquet"):
        ladder.read_unit(unit)


# --------------------------------------------------------------------------- command line
def _guarded(tmp_path, monkeypatch):
    """The real guard over a synthetic sealed world; ``go`` runs ``--fit`` and records what was reached."""
    protocol, config, repo, annex, sealed = sealed_world._receipts(tmp_path)
    verify, _ = sealed_world._verifier(sealed)
    seen = []
    monkeypatch.setattr(cli.base_table, "check_manifest", lambda folder, stated: seen.append("manifest"))
    monkeypatch.setattr(cli.ladder, "check_tables", lambda t, t0s: seen.append(len(t0s)))

    def go(*extra, stage=("--stage", "ladder"), **kw):
        cli.main(["--fit", *stage, "--protocol", str(protocol), "--receipts-config", str(config),
                  "--g0-annex", str(annex), "--out", str(tmp_path / "out"), *extra],
                 verify=verify, amendment=protocol.parent / "nowcast_protocol_amendment_01.md",
                 canonical=kw.get("canonical", (protocol, config)),
                 run_fit=lambda args, tables, lat, digest: seen.append((len(tables), lat, args.satellite_branch)))

    return go, repo, annex, seen


def test_the_fit_runs_with_both_digicert_seals_and_the_fixed_latencies(tmp_path, monkeypatch):
    go, repo, annex, seen = _guarded(tmp_path, monkeypatch)
    (repo / "stamps/freetsa/preregistration.tsr").unlink()  # DigiCert suffices (A1.2)
    go()
    # 2012-2024, 48 issues a day, is what a table must hold
    assert seen == ["manifest", 227_952, (12, LAT, "mac")]


@pytest.mark.parametrize("damage", ["no_prereg_stamp", "no_a1_stamp", "no_annex", "lat_metar_15", "lat_sat_25",
                                    "future_g0", "other_config"])
def test_the_fit_is_refused_before_any_table_is_read(tmp_path, monkeypatch, damage):
    go, repo, annex, seen = _guarded(tmp_path, monkeypatch)
    stated = sealed_world._annex() | {
        "lat_metar_15": {"LAT_METAR_min": 15}, "lat_sat_25": {"LAT_SAT_min": 25},
        "future_g0": {"closed_utc": "2999-01-01T00:00:00Z"}}.get(damage, {})
    annex.write_text(json.dumps(stated))
    if damage == "no_prereg_stamp":
        (repo / "stamps/digicert/preregistration.tsr").unlink()
    if damage == "no_a1_stamp":
        (repo / "stamps/digicert/amendment_A1.tsr").unlink()
    if damage == "no_annex":
        annex.unlink()
    kw = {"canonical": None} if damage == "other_config" else {}  # a copy instead of the files of the tree
    for stage in (("--stage", "ladder"), ("--stage", "refit", "--nstar", "wind=c,fog=b")):
        with pytest.raises(cli.seal.Refused):
            go(stage=stage, **kw)
    assert not seen and not (tmp_path / "out").exists()


def test_secondary_and_refit_need_the_rung_of_n_star(tmp_path, monkeypatch):
    go, _, _, seen = _guarded(tmp_path, monkeypatch)
    with pytest.raises(SystemExit):
        go(stage=("--stage", "secondary", "--nstar", "wind=c"))
    assert not seen


# --------------------------------------------------------------------------- the manifest of the base table
def _built(folder, **changes):
    """Twelve stand-in parquets pinned by the functions ``phase8_features --build`` uses."""
    annex = sealed_world._annex()
    settings = {"lat_metar_min": 10, "lat_sat_min": 20, "satellite_branch": "mac",
                "slot_grid": {"scan_end_anchor": "2024-01-01T00:12:30+00:00", "step_min": 30}} | changes
    manifest = cli.base_table.open_manifest(folder, settings, PHASE7_AIRPORTS)
    for site in PHASE7_AIRPORTS:
        (folder / f"{site}.parquet").write_bytes(site.encode())
        cli.base_table.pin_site(folder, manifest, site)
    return annex, settings


def test_a_table_is_taken_only_with_the_latencies_branch_and_grid_of_g0(tmp_path):
    check = cli.base_table.check_manifest
    annex, settings = _built(tmp_path / "ok")
    check(tmp_path / "ok", annex)
    for name, changes in {
        "metar": {"lat_metar_min": 5}, "sat": {"lat_sat_min": 15}, "branch": {"satellite_branch": "kaggle"},
        "grid": {"slot_grid": {"scan_end_anchor": "2024-01-01T00:27:30+00:00", "step_min": 30}},
    }.items():
        _built(tmp_path / name, **changes)
        with pytest.raises(SystemExit, match="base table built"):
            check(tmp_path / name, annex)
    (tmp_path / "ok/LEMD.parquet").write_bytes(b"another build")
    with pytest.raises(SystemExit, match="LEMD"):
        check(tmp_path / "ok", annex)
    # rebuilding one airport with other settings leaves the other eleven unpinned
    manifest = cli.base_table.open_manifest(tmp_path / "ok", settings | {"lat_sat_min": 15}, ["LEMD"])
    assert manifest["files"] == {}
    # and with the same ones, only that airport waits for its new pin
    _built(tmp_path / "again")
    assert set(cli.base_table.open_manifest(tmp_path / "again", settings, ["LEMD"])["files"]) == (
        set(PHASE7_AIRPORTS) - {"LEMD"})
    with pytest.raises(SystemExit, match="LEMD"):
        check(tmp_path / "again", annex)
    with pytest.raises(SystemExit, match="no manifest"):
        check(tmp_path, annex)


def test_a_whole_table_built_with_a_wrong_latency_stops_the_fit(tmp_path, monkeypatch):
    check = cli.base_table.check_manifest
    go, _, _, seen = _guarded(tmp_path, monkeypatch)
    monkeypatch.setattr(cli.base_table, "check_manifest", check)  # the real one
    _built(tmp_path / "table", lat_metar_min=5)
    with pytest.raises(SystemExit, match="lat_metar_min"):
        go("--table-dir", str(tmp_path / "table"))
    assert not seen


def test_the_build_pins_what_it_writes(tmp_path, monkeypatch):
    script = cli.base_table

    class Metar:
        def metar_path(self, site):
            return site

        def read_bytes(self, rel):
            return b""

    empty = pd.DataFrame({"icao": [], "init_time": pd.DatetimeIndex([], tz="UTC")})
    monkeypatch.setattr(script, "OUT", tmp_path)
    monkeypatch.setattr(script, "DevelopmentMetar", Metar)
    monkeypatch.setattr(script.ft, "airport_elevations", lambda: dict.fromkeys(PHASE7_AIRPORTS, 1.0))
    monkeypatch.setattr(script, "fog_a0_dev", lambda: empty)
    monkeypatch.setattr(script, "wind_a0", lambda site: empty)
    monkeypatch.setattr(script, "write_site", lambda path, *a: path.write_bytes(path.stem.encode()))
    script.main(["--build", "--no-satellite", "--lat-metar-min", "10", "--lat-sat-min", "20"])
    script.check_manifest(tmp_path, sealed_world._annex() | {"satellite_branch": "none"})
    manifest = json.loads((tmp_path / "manifest.json").read_text())
    assert manifest["files"]["LEIB"] == sha256_file(tmp_path / "LEIB.parquet") and manifest["slot_grid"] is None
    assert script.check_manifest(tmp_path, sealed_world._annex() | {"satellite_branch": "none"}) == manifest["files"]
    with pytest.raises(SystemExit):  # the branch of G0 is stated with a satellite source
        script.main(["--build", "--satellite", "a:b", "--sat-anchor", "2024-01-01T00:12:30Z",
                     "--lat-metar-min", "10", "--lat-sat-min", "20"])


def test_the_inventory_takes_the_branch_of_the_annex(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "INVENTORY", tmp_path / "fit_inventory.csv")
    annex = tmp_path / "annex.json"
    with pytest.raises(cli.seal.Refused):
        cli.main(["--write-inventory", "--g0-annex", str(annex)])
    for branch, rows in (("mac", True), ("none", False)):
        annex.write_text(json.dumps(sealed_world._annex() | {"satellite_branch": branch}))
        cli.main(["--write-inventory", "--g0-annex", str(annex)])
        assert ("without_l2" in set(pd.read_csv(cli.INVENTORY)["variant"])) is rows


# --------------------------------------------------------------------------- the three stages
def _small(monkeypatch):
    leads = {"wind3h": (3,)}
    monkeypatch.setattr(cli.ladder, "MAIN", tuple(replace(v, leads=(1,)) for v in ladder.MAIN))
    monkeypatch.setattr(cli.ladder, "SECONDARY",
                        tuple(replace(v, leads=leads.get(v.name, (1,))) for v in ladder.SECONDARY))
    monkeypatch.setattr(cli.ladder, "GRIDS", {"b": ({"C": 0.1}, {"C": 1.0}), "c": SMALL_C})


def _args(out, tables, stage, rung=None, nstar=None, branch="mac"):
    return Namespace(out=out, stage=stage, hazard=None, rung=rung, nstar=nstar, satellite_branch=branch,
                     base_table_sha256={site: sha256_file(path) for site, path in tables.items()})


def _units(folder):
    return {p.name for p in folder.iterdir()}


def test_stages_ladder_secondary_and_refit_chain(tables, tmp_path, monkeypatch):
    _small(monkeypatch)
    cli.run(_args(tmp_path, tables, "ladder", rung="b"), tables, LAT, "digest")
    cli.run(_args(tmp_path, tables, "ladder", rung="c"), tables, LAT, "digest")
    nstar = {"wind": "c", "fog": "b"}
    with pytest.raises(SystemExit, match="secondary"):
        cli.run(_args(tmp_path, tables, "refit", nstar=nstar), tables, LAT, "digest")  # no early stopping of its own yet
    assert not (tmp_path / "refit").exists()  # and nothing was refitted half way
    cli.run(_args(tmp_path, tables, "secondary", nstar=nstar), tables, LAT, "digest")
    cli.run(_args(tmp_path, tables, "refit", nstar=nstar), tables, LAT, "digest")

    names = {"main_wind_c", "main_fog_b", "without_l2_wind_c", "without_l2_fog_b", "v1500_fog_b", "wind3h_wind_c",
             "since_2020_10_wind_c", "since_2020_10_fog_b"}
    assert _units(tmp_path / "refit") == names
    for name in names:
        record = ladder.read_unit(tmp_path / "refit" / name)
        source = tmp_path / ("ladder" if name.startswith("main") else "secondary") / name
        first = ladder.read_unit(source)
        assert record["config"] == first["config"] and set(first["files"]) == {"models.joblib", "predictions.parquet"}
        assert record["cut_2024_manifest_sha256"] == sha256_file(source / "manifest.json")
        assert record["bin_sample_rows"] == 200_000
        models = joblib.load(tmp_path / "refit" / name / "models.joblib")  # written by this test: safe to unpickle
        if name.endswith("_c"):
            assert {str(k): m["estimator"].n_iter_ for k, m in models.items()} == first["iterations"]
        features = models[min(models)]["features"]
        assert ("sat_missing" in features) == (not name.startswith("without_l2"))
        assert {f.split("_")[1] for f in features if f.startswith("a0_")} == {name.rsplit("_", 2)[1]}
    main = ladder.read_unit(tmp_path / "ladder/main_fog_b")
    other = ladder.read_unit(tmp_path / "secondary/v1500_fog_b")
    assert len(other["scores"]) == 1 and other["config"] == main["config"] and len(main["scores"]) == 2
    measured = pd.read_csv(tmp_path / "measurements.csv")
    assert measured["ok"].all() and (measured["seconds"] >= 0).all() and (measured["peak_rss_bytes"] > 1e7).all()
    assert measured["step"].str.startswith("refit ").sum() == 8

    with pytest.raises(SystemExit, match="lat_metar_min"):
        cli.run(_args(tmp_path, tables, "refit", nstar=nstar), tables, pd.Timedelta(minutes=15), "digest")
    (tmp_path / "secondary/v1500_fog_b/predictions.parquet").write_bytes(b"of another run")
    with pytest.raises(SystemExit, match="predictions.parquet"):
        cli.run(_args(tmp_path, tables, "refit", nstar=nstar), tables, LAT, "digest")


def test_without_satellite_no_model_without_l2_is_fitted(tables, tmp_path, monkeypatch):
    _small(monkeypatch)
    cli.run(_args(tmp_path, tables, "ladder", rung="b", branch="none"), tables, LAT, "digest")
    for stage in ("secondary", "refit"):
        cli.run(_args(tmp_path, tables, stage, nstar={"wind": "b", "fog": "b"}, branch="none"), tables, LAT, "digest")
    expected = {"v1500_fog_b", "wind3h_wind_b", "since_2020_10_wind_b", "since_2020_10_fog_b"}
    assert _units(tmp_path / "secondary") == expected
    assert _units(tmp_path / "refit") == expected | {"main_wind_b", "main_fog_b"}


def test_measurements_record_a_failed_step_too(tmp_path):
    measure = cli.Measurements(tmp_path / "m.csv")
    with pytest.raises(MemoryError), measure("boom"):
        raise MemoryError
    with measure("fine"):
        pass
    assert pd.read_csv(tmp_path / "m.csv")[["step", "ok"]].to_dict("list") == {
        "step": ["boom", "fine"], "ok": [False, True]}


@pytest.mark.parametrize("stage", ["ladder", "secondary", "refit"])
def test_a_table_replaced_under_a_fit_is_never_published(tables, tmp_path, monkeypatch, stage):
    _small(monkeypatch)
    folder = tmp_path / "table"
    shutil.copytree(next(iter(tables.values())).parent, folder)
    copy = {site: folder / path.name for site, path in tables.items()}
    nstar = {"wind": "b", "fog": "b"}
    out = tmp_path / "out"
    for earlier in ("ladder", "secondary")[:("ladder", "secondary", "refit").index(stage)]:
        cli.run(_args(out, copy, earlier, rung="b" if earlier == "ladder" else None, nstar=nstar), copy, LAT, "digest")
    args = _args(out, copy, stage, rung="b" if stage == "ladder" else None, nstar=nstar)
    name = "refit_rung" if stage == "refit" else "fit_rung"
    real, fitted = getattr(cli.ladder, name), []

    def rebuilt_meanwhile(*a, **k):
        result = real(*a, **k)
        fitted.append(1)
        copy["LEMD"].write_bytes(tables["LEMG"].read_bytes())  # another build lands while the fit runs
        return result

    monkeypatch.setattr(cli.ladder, name, rebuilt_meanwhile)
    with pytest.raises(SystemExit, match="LEMD"):
        cli.run(args, copy, LAT, "digest")
    assert fitted and not (out / stage).exists()
    fitted.clear()
    with pytest.raises(SystemExit, match="LEMD"):  # and the next fit does not even load them
        cli.run(args, copy, LAT, "digest")
    assert not fitted


def test_persistence_checks_the_tables_too(tables, tmp_path):
    verified = {site: sha256_file(path) for site, path in tables.items()} | {"LEIB": "of another build"}
    args = _args(tmp_path, tables, "ladder", rung="a")
    args.base_table_sha256 = verified
    with pytest.raises(SystemExit, match="LEIB"):
        cli.run(args, tables, LAT, "digest")
    assert not (tmp_path / "ladder").exists()

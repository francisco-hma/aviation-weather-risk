import importlib.util
import json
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


def _script(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).parents[1] / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cli = _script("phase8_ladder")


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
    names = ladder.feature_names(2)
    X = np.full((len(t0), len(names)), 5.0)
    ladder.apply_masking(X, names, t0)
    column = {n: X[:, i] for i, n in enumerate(names)}
    for risk in ("wind", "fog"):
        np.testing.assert_array_equal(column[f"a0_{risk}_logit_k2"], [np.nan, np.nan, 5, 5, 5, 5])
        np.testing.assert_array_equal(column[f"a0_{risk}_missing_k2"], [1, 1, 5, 5, 5, 5])
    np.testing.assert_array_equal(column["sat_missing"], [5, 5, 1, 1, 5, 5])
    np.testing.assert_array_equal(column["d60_cth_min_r1"], [5, 5, np.nan, np.nan, 5, 5])
    np.testing.assert_array_equal(column["s"], np.full(6, 5.0))
    with pytest.raises(ValueError):
        ladder.mask_flags(pd.DatetimeIndex(["2025-01-01 00:20Z"]))


# --------------------------------------------------------------------------- features and cases
def test_a_model_sees_only_the_features_of_its_lead():
    names = ladder.feature_names(3)
    assert "sun_elev_k3_deg" in names and "sun_elev_t0_deg" in names and "sun_elev_k2_deg" not in names
    assert [n for n in names if n.startswith("a0_")] == [
        "a0_wind_logit_k3", "a0_wind_missing_k3", "a0_fog_logit_k3", "a0_fog_missing_k3"]
    assert set(names) <= set(ft.FEATURE_COLUMNS)
    without = ladder.feature_names(3, satellite=False)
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


def test_hitting_the_iteration_cap_is_recorded(tables, monkeypatch):
    monkeypatch.setattr(ladder, "HGB_MAX_ITER", 2)
    result = ladder.fit_rung(tables, replace(WIND, leads=(1,)), "c", SMALL_C[:1])
    assert result["scores"]["hit_cap"].all()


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
    ptables, climatology = ladder.load_refs(folder, LAT)
    with pytest.raises(ValueError, match="LAT_METAR"):
        ladder.load_refs(folder, pd.Timedelta(minutes=15))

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
        ladder.load_refs(folder, LAT)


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


# --------------------------------------------------------------------------- command line
def test_the_fit_refuses_without_the_seal_before_touching_anything(tmp_path):
    called = []
    for stage in (["--stage", "ladder"], ["--stage", "refit", "--nstar", "wind=c,fog=b"]):
        with pytest.raises(cli.seal.Refused):
            cli.main(["--fit", *stage, "--receipts-config", str(tmp_path / "none.json"),
                      "--table-dir", str(tmp_path / "none"), "--out", str(tmp_path / "out")],
                     run_fit=lambda *a: called.append(a))
    assert not called and not (tmp_path / "out").exists()


def test_the_fit_runs_only_after_seal_annex_and_a_full_table(tmp_path, monkeypatch):
    order = []
    monkeypatch.setattr(cli.seal, "check_seal", lambda *a: order.append("seal") or "digest")
    monkeypatch.setattr(cli.ladder, "check_tables", lambda t, t0s: order.append(len(t0s)))
    annex = tmp_path / "annex.json"
    argv = ["--fit", "--stage", "ladder", "--g0-annex", str(annex)]
    with pytest.raises(cli.seal.Refused, match="G0 annex"):
        cli.main(argv, run_fit=lambda *a: order.append("run"))
    annex.write_text(json.dumps({"LAT_METAR_min": 10}))
    cli.main(argv, run_fit=lambda args, tables, lat, digest: order.append((len(tables), lat, digest)))
    # 2012-2024, 48 issues a day, is what a table must hold
    assert order == ["seal", "seal", 227_952, (12, LAT, "digest")]
    with pytest.raises(SystemExit):
        cli.main(["--fit", "--stage", "secondary", "--nstar", "wind=c"], run_fit=lambda *a: order.append("run"))
    assert "run" not in order


def test_stages_ladder_secondary_and_refit_chain(tables, tmp_path, monkeypatch):
    small = {"main": (1,), "wind3h": (3,)}
    monkeypatch.setattr(cli.ladder, "MAIN", tuple(replace(v, leads=(1,)) for v in ladder.MAIN))
    monkeypatch.setattr(cli.ladder, "SECONDARY",
                        tuple(replace(v, leads=small.get(v.name, (1,))) for v in ladder.SECONDARY))
    monkeypatch.setattr(cli.ladder, "GRIDS", {"b": ({"C": 0.1}, {"C": 1.0}), "c": SMALL_C})
    args = Namespace(out=tmp_path, stage="ladder", hazard=None, rung="b", nstar=None)
    cli.run(args, tables, LAT, "digest")
    args.rung = "c"
    cli.run(args, tables, LAT, "digest")
    args = Namespace(out=tmp_path, stage="refit", hazard=None, rung=None, nstar={"wind": "c", "fog": "b"})
    with pytest.raises(SystemExit, match="secondary"):
        cli.run(args, tables, LAT, "digest")  # a secondary has no early stopping of its own yet
    assert not (tmp_path / "refit").exists()  # and nothing was refitted half way
    args.stage = "secondary"
    cli.run(args, tables, LAT, "digest")
    args.stage = "refit"
    cli.run(args, tables, LAT, "digest")

    names = {"main_wind_c", "main_fog_b", "without_l2_wind_c", "without_l2_fog_b", "v1500_fog_b", "wind3h_wind_c",
             "since_2020_10_wind_c", "since_2020_10_fog_b"}
    assert {p.stem for p in (tmp_path / "refit").glob("*.joblib")} == names
    for name in names:
        record = json.loads((tmp_path / "refit" / f"{name}.json").read_text())
        folder = "ladder" if name.startswith("main") else "secondary"
        first = json.loads((tmp_path / folder / f"{name}.json").read_text())
        assert record["config"] == first["config"] and (tmp_path / "predictions" / f"{name}.parquet").is_file()
        assert record["models_sha256"] == sha256_file(tmp_path / "refit" / f"{name}.joblib")
        models = joblib.load(tmp_path / "refit" / f"{name}.joblib")  # written by this test: safe to unpickle
        if name.endswith("_c"):
            assert {str(k): m["estimator"].n_iter_ for k, m in models.items()} == first["iterations"]
        assert ("sat_missing" in models[min(models)]["features"]) == (not name.startswith("without_l2"))
    main = json.loads((tmp_path / "ladder/main_fog_b.json").read_text())
    other = json.loads((tmp_path / "secondary/v1500_fog_b.json").read_text())
    assert len(other["scores"]) == 1 and other["config"] == main["config"] and len(main["scores"]) == 2
    measured = pd.read_csv(tmp_path / "measurements.csv")
    assert measured["ok"].all() and (measured["seconds"] >= 0).all() and (measured["peak_rss_bytes"] > 1e7).all()
    assert measured["step"].str.startswith("refit ").sum() == 8
    with pytest.raises(SystemExit, match="lat_metar_min"):
        cli.run(args, tables, pd.Timedelta(minutes=15), "digest")


def test_measurements_record_a_failed_step_too(tmp_path):
    measure = cli.Measurements(tmp_path / "m.csv")
    with pytest.raises(MemoryError), measure("boom"):
        raise MemoryError
    with measure("fine"):
        pass
    assert pd.read_csv(tmp_path / "m.csv")[["step", "ok"]].to_dict("list") == {
        "step": ["boom", "fine"], "ok": [False, True]}

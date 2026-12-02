"""Tests of ``awr.a0_surface`` (plan v4, 5.2-5.4): inference artifacts of the surface A0 arms."""
import json
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from awr import a0_surface as a0
from awr import crosswind_spain as cs
from awr import fog
from awr import fog_models as fm
from awr import fog_pipeline as fp
from awr import pipeline as P
from awr.config import DATA_DIR

REPO = Path(a0.REPO)


# --------------------------------------------------------------------------- hashes
def test_wind_artifacts_have_stable_distinct_hashes_and_the_mandatory_label():
    a, b = a0.wind_artifact("corrected"), a0.wind_artifact("corrected")
    raw = a0.wind_artifact("raw")
    assert a["inference_sha256"] == b["inference_sha256"] == a0.inference_hash(a)
    assert raw["inference_sha256"] != a["inference_sha256"]
    assert a["label"] == "procedimiento congelado con adaptación causal de 90 días"
    assert raw["procedure"]["speed_correction"] is False and a["procedure"]["speed_correction"] is True
    assert a["procedure"]["window_days"] == 90 and a["procedure"]["min_days"] == 20 and a["procedure"]["clip"] == [0.5, 2.0]
    # JSON round trip keeps the hash
    assert a0.inference_hash(json.loads(json.dumps(a))) == a["inference_sha256"]
    # the ten airports with their effective event from E4
    assert set(a["adapter"]["airports"]) == set(pd.read_csv(cs.E4_PATH)["icao"])
    assert a["adapter"]["airports"]["LEBL"]["effective"] == "aip_lebl_dia"


def test_hash_follows_the_event_assignment(tmp_path):
    e4 = pd.read_csv(cs.E4_PATH)
    e4.loc[e4.icao == "LEPA", ["evento_efectivo", "escalón"]] = ["comun_20_10", "20_10"]
    alt = tmp_path / "e4.csv"
    e4.to_csv(alt, index=False)
    assert a0.wind_artifact("corrected", assignment=alt)["inference_sha256"] != a0.wind_artifact("corrected")["inference_sha256"]


def test_frozen_code_check_detects_a_changed_module(tmp_path):
    rec = json.loads(a0.FROZEN3.read_text())
    assert a0.frozen_code_hashes(a0.WIND_MODULES)  # today they all match (plan 5.4)
    rec["code_sha256"]["awr/correction.py"] = "0" * 64
    fake = tmp_path / "frozen.json"
    fake.write_text(json.dumps(rec))
    with pytest.raises(a0.FrozenCodeError, match="correction"):
        a0.frozen_code_hashes(a0.WIND_MODULES, fake)
    assert a0.frozen_code_hashes(a0.WIND_MODULES, fake, check=False)["awr/correction.py"] == "0" * 64


def test_correction_constants_are_the_phase1_scripts():
    ph1 = a0.phase1_script()
    assert (ph1.WINDOW_DAYS, ph1.MIN_DAYS, tuple(ph1.CLIP)) == (a0.WINDOW_DAYS, a0.MIN_DAYS, a0.CLIP) == (90, 20, (0.5, 2.0))


# --------------------------------------------------------------------------- wind procedure on synthetic members
def synthetic_ens(model, days, seed, n_members=None):
    rng = np.random.default_rng(seed + (0 if model == "ifs" else 1))
    nm = n_members or (51 if model == "ifs" else 31)
    rows = []
    inits = pd.date_range("2022-01-01", periods=days, freq="D", tz="UTC")
    leads = np.arange(3, 73, 3)
    ii, ll, mm = np.meshgrid(np.arange(days), leads, np.arange(nm), indexing="ij")
    ii, ll, mm = ii.ravel(), ll.ravel(), mm.ravel()
    base_u, base_v = rng.normal(0, 4, (days, len(leads))), rng.normal(0, 4, (days, len(leads)))
    li = ll // 3 - 1
    u = base_u[ii, li] + rng.normal(0, 1.5, len(ii))
    v = base_v[ii, li] + rng.normal(0, 1.5, len(ii))
    g = np.hypot(u, v) * (1.3 + rng.random(len(ii)))
    df = pd.DataFrame({"init_time": inits[ii], "lead_h": ll, "member": mm, "u10": u, "v10": v, "gust": g})
    df["valid_time"] = df["init_time"] + pd.to_timedelta(df["lead_h"], unit="h")
    return df


def synthetic_metar(start, days, seed=0):
    rng = np.random.default_rng(seed)
    t = pd.date_range(start, periods=days * 48, freq="30min", tz="UTC")
    n = len(t)
    spd = rng.integers(0, 30, n).astype(float)
    return pd.DataFrame({"valid": t, "sknt": spd, "gust": np.where(rng.random(n) < 0.4, spd + rng.integers(0, 12, n), np.nan),
                         "drct": rng.integers(1, 37, n) * 10.0, "is_vrb": rng.random(n) < 0.04})


class FakeReader:
    """Serves synthetic files under the names the allow-list uses; nothing else is readable."""

    def __init__(self, icao, months, days_per_month=30, ens_root="ens"):
        self.icao, self.root = icao, ens_root
        self.tables = {}
        self.files = {}
        for model in ("ifs", "gefs"):
            for k, mo in enumerate(months):
                self.files[f"phase7/dev/{ens_root}/{model}/{icao}/{mo}.parquet"] = {}
        self._metar = synthetic_metar("2021-12-15", 2 * days_per_month + 30)
        self._days = days_per_month
        self.months = months

    def metar(self, icao, columns=None):
        assert icao == self.icao
        return self._metar

    def ens(self, model, icao, month, root="ens"):
        assert icao == self.icao and f"phase7/dev/{root}/{model}/{icao}/{month}.parquet" in self.files
        k = self.months.index(month)
        d = synthetic_ens(model, self._days, 10 + k)
        d["init_time"] = d["init_time"] + pd.Timedelta(days=self._days * k)
        d["valid_time"] = d["valid_time"] + pd.Timedelta(days=self._days * k)
        return d


def test_predict_wind_new_end_to_end_on_a_fake_reader():
    reader = FakeReader("LEZL", ["2022-01", "2022-02", "2022-03"], days_per_month=35)
    wide = a0.predict_wind_new("LEZL", reader, "all", log=lambda *_: None)
    ids = cs.event_ids("LEZL")
    assert {f"p_pool_{v}_{e}" for e in ids for v in ("raw", "cor")} <= set(wide.columns)
    assert (wide["icao"] == "LEZL").all() and wide["lead_h"].min() == 3
    p = wide["p_pool_cor_comun_20_10"].dropna()
    assert len(p) > 1000 and p.between(0, 1).all()
    # the first 20 days have no factor yet: corrected = raw there
    first = wide["init_time"] < wide["init_time"].min() + pd.Timedelta(days=20)
    np.testing.assert_array_equal(wide.loc[first, "p_pool_cor_comun_20_10"].to_numpy(float),
                                  wide.loc[first, "p_pool_raw_comun_20_10"].to_numpy(float))
    assert (wide.loc[first, "f_speed_ifs"] == 1.0).all()
    assert (wide.loc[~first, "f_speed_ifs"] != 1.0).any()
    # raw probability of one case, by hand: members of both models pooled with equal weight
    r = wide.dropna(subset=["p_pool_raw_comun_20_10"]).iloc[7]
    spec = cs.event_spec("LEZL", "comun_20_10")
    ks = n = 0
    for m in ("ifs", "gefs"):
        d = []
        for mo in reader.months:
            d.append(reader.ens(m, "LEZL", mo))
        d = pd.concat(d)
        d = d[(d.init_time == r.init_time) & (d.lead_h == r.lead_h)]
        ev = cs.member_indicator(spec, d["u10"].to_numpy(np.float32), d["v10"].to_numpy(np.float32), d["gust"].to_numpy(np.float32))
        ks, n = ks + np.nansum(ev), n + np.isfinite(ev).sum()
    assert r["p_pool_raw_comun_20_10"] == pytest.approx(ks / n, abs=1e-12)
    # the label columns of the observation side are there and follow the plan's rule (>= 4 reports)
    assert "label_comun_20_10" in wide and wide["label_comun_20_10"].notna().any()


def test_predict_wind_new_without_extraction_says_so():
    reader = FakeReader("LEZL", [])
    with pytest.raises(FileNotFoundError, match="no ifs ensemble month"):
        a0.predict_wind_new("LEZL", reader)


def test_pooled_probabilities_follow_the_phase1_formulas():
    keys = {"init_time": pd.to_datetime(["2022-01-01"] * 3, utc=True), "lead_h": [9, 12, 15],
            "valid_time": pd.to_datetime(["2022-01-01 09:00"] * 3, utc=True), "block": ["0-24"] * 3}
    mk = lambda k, n: pd.DataFrame({**keys, "k_raw_E3": k, "n_raw_E3": n, "k_cor_E3": k, "n_cor_E3": n})
    per = {"ifs": mk([10.0, 5.0, np.nan], [51.0, 51.0, 0.0]), "gefs": mk([5.0, np.nan, 5.0], [31.0, 0.0, 31.0])}
    w = a0.pooled_probabilities(per, ["E3"])
    assert w["p_pool_raw_E3"].iloc[0] == pytest.approx(15 / 82)
    assert np.isnan(w["p_pool_raw_E3"].iloc[1]) and np.isnan(w["p_pool_raw_E3"].iloc[2])
    assert w["p_ifs_raw_E3"].iloc[0] == pytest.approx(10 / 51)


@pytest.mark.skipif(not (DATA_DIR / "ens" / "ifs" / "LEMD" / "2020-11.parquet").is_file(), reason="needs local ensemble data")
def test_members_from_parts_equal_the_frozen_loader():
    end = pd.Timestamp("2020-12-15", tz="UTC")
    for model in ("ifs", "gefs"):
        ref = P.load_members(model, "LEMD", end)
        files = P.month_files(model, "LEMD", end)
        mine = a0.members_from_parts([pd.read_parquet(f) for f in files], model, end)
        np.testing.assert_array_equal(ref[0].to_numpy(), mine[0].to_numpy())
        for c in ref[1]:
            np.testing.assert_array_equal(ref[1][c], mine[1][c])


# --------------------------------------------------------------------------- fog: serialisation and adapter
def synthetic_cases(seed=0, nights=120, seasons=(2020, 2021, 2022, 2023)):
    rng = np.random.default_rng(seed)
    rows = []
    for si, site in enumerate(fog.SITES_IFS):
        for sea in seasons:
            run = pd.date_range(f"{sea}-10-01", periods=nights, freq="D")
            n = len(run)
            d = pd.DataFrame({"site": site, "run": run, "night": run + pd.Timedelta(days=1), "night_k": 1,
                              "issue": "morning", "season": sea})
            for c in fp.CAL + fp.CORE:
                model, _, base = c.partition("_")
                d[c] = rng.random(n) if (base in fog.FRACTION_FEATURES and model in fog.N_MEMBERS) else rng.normal(0, 1, n)
            z = -2.0 + 1.2 * d["ifs_rhmax"] + 0.8 * d["wspd"] - 0.3 * si + 1.5 * fm.frac_logit(d["ifs_l0"], 51)
            y1 = rng.random(n) < 1 / (1 + np.exp(-z))
            y2 = y1 & (rng.random(n) < 0.6)
            y3 = y2 & (rng.random(n) < 0.6)
            d["v1500"], d["v800"], d["v550"] = y1.astype(float), y2.astype(float), y3.astype(float)
            d["lvp"] = np.where(site in fog.TARGETS, y2.astype(float), np.nan)
            d["gefs_ceil300"] = rng.random(n)
            rows.append(d)
    return pd.concat(rows, ignore_index=True)


@pytest.fixture(scope="module")
def fitted_l1():
    cases = synthetic_cases()
    fold = fp.Fold("T2023", "final", (2020, 2021), (2022,), (2023,), fog.TARGETS + fog.TRAIN_IFS)
    return cases, fold, a0.fog_artifact(a0.fit_fog_l1(cases, fold))


def test_fog_artifact_round_trip_gives_identical_predictions(fitted_l1, tmp_path):
    cases, fold, art = fitted_l1
    assert art["inference_sha256"] == a0.inference_hash(art)
    path = tmp_path / "a.json"
    path.write_text(json.dumps(art, indent=1, sort_keys=True, allow_nan=False))
    back = json.loads(path.read_text())
    assert a0.inference_hash(back) == art["inference_sha256"]  # nothing lost in the file
    # the model that was fitted, directly with the frozen code (what run_fold does)
    lv = fp.LEVELS["L1"]
    d = cases[cases.site.isin(fog.SITES_IFS)]
    pre = fp.purge(d[d.season.isin(fold.train + fold.val)], fold.test)
    f, predict, _ = fp.fit_level(lv, pre, fold, list(fog.SITES_IFS))
    test = d[d.season.isin(fold.test)]
    ref = predict(test)
    mine = a0.FogL1(back).predict(test)
    np.testing.assert_allclose(mine.to_numpy(), ref.to_numpy(), rtol=0, atol=1e-15)
    assert back["chosen_params"] == f.params
    assert set(back["layers"]) == set(fog.TARGETS)


def test_fog_adapter_averages_the_eight_source_airports(fitted_l1):
    cases, fold, art = fitted_l1
    model = a0.FogL1(art)
    rows = cases[(cases.site == "LEMD") & (cases.season == 2023)].copy()
    new = rows.assign(site="LEBL")  # an airport that is not a source airport
    p = model.predict(new)
    manual = sum(model.nested.predict(model.design(rows.assign(site=s))) for s in model.sites) / 8
    np.testing.assert_allclose(p.to_numpy(), manual.to_numpy(), rtol=0, atol=1e-15)
    assert (p["v1500"] >= p["v800"]).all() and (p["v800"] >= p["v550"]).all()  # nested probabilities stay nested
    own = model.predict(rows)  # LEMD is the reference level: not the average
    assert not np.allclose(own.to_numpy(), p.to_numpy())
    # LEZL is a source airport: it keeps its own indicator
    lezl = model.predict(rows.assign(site="LEZL"))
    np.testing.assert_allclose(lezl.to_numpy(), model.nested.predict(model.design(rows.assign(site="LEZL"))).to_numpy(), atol=1e-15)


def test_fog_prediction_does_not_use_labels(fitted_l1):
    cases, fold, art = fitted_l1
    model = a0.FogL1(art)
    rows = cases[(cases.season == 2023) & cases.site.isin(["LEMD", "LEMG"])]
    a = model.predict(rows)
    b = model.predict(rows.assign(v1500=1.0, v800=1.0, v550=1.0, lvp=1.0))
    pd.testing.assert_frame_equal(a, b)


def test_aip_latitude_is_the_arp_of_the_page():
    assert a0.aip_latitude("LEBL") == pytest.approx(41 + 17 / 60 + 49 / 3600)
    assert 27 < a0.aip_latitude("GCLP") < 29


@pytest.mark.skipif(not (DATA_DIR / "ens_fog" / "ifs" / "LEMD" / "2021-01.parquet").is_file(), reason="needs local fog data")
def test_fog_features_from_month_tables_equal_the_phase3_case_table():
    """The way the adapter's inputs are built reproduces the development features of LEMD (open nights)."""
    parts = {m: [pd.read_parquet(DATA_DIR / "ens_fog" / m / "LEMD" / f"{mo}.parquet") for mo in ("2021-01", "2021-02")]
             for m in ("ifs", "gefs")}
    mine = a0.fog_features_from_parts(parts, "LEMD", fog.SITE_LAT["LEMD"])
    ens = {m: fog.build_ensemble_features(m, ["LEMD"]) for m in ("ifs", "gefs")}
    ref = ens["ifs"].merge(ens["gefs"], on=["site", "run", "night_k"])
    ref = ref[(ref.night_k == 1) & ref.run.isin(mine.run)].sort_values("run").reset_index(drop=True)
    m = mine[mine.run.isin(ref.run)].reset_index(drop=True)
    assert len(m) == len(ref) > 40
    for c in fp.CORE[:2] + ["ifs_inv850", "gefs_ceil300", "gefs_tcc_dusk"]:
        np.testing.assert_array_equal(m[c].to_numpy(float), ref[c].to_numpy(float), err_msg=c)
    np.testing.assert_allclose(m["night_len"], fog.calendar_columns(m["night"], fog.SITE_LAT["LEMD"])["night_len"])


def test_predict_commands_refuse_to_read_outside_the_allow_list():
    """The command reads through DevReader, which fails on anything outside the list (nothing from 2025+)."""
    from awr import custody as cu

    reader = cu.DevReader()
    with pytest.raises(cu.CustodyError):
        reader.ens("ifs", "LEBL", "2025-03")


def test_status_command_lists_every_airport(capsys):
    assert a0.main(["status", "--airports", "LEBL", "LEZL"]) == 0
    out = capsys.readouterr().out
    assert "LEBL: wind months" in out and "LEZL: wind months" in out


def test_artifacts_written_by_build_match_the_code(tmp_path, monkeypatch):
    monkeypatch.setattr(a0, "A0_DIR", tmp_path)
    assert a0.main(["build"]) == 0
    for name in ("wind_A0", "wind_A0_nocorr"):
        art = json.loads((tmp_path / f"{name}.json").read_text())
        assert art["inference_sha256"] == a0.inference_hash(art)
    shutil.rmtree(tmp_path)

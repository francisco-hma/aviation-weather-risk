"""Offline tests for phase 6 (awr.contrails, awr.sources.adsb, step-2/3 hooks)."""

import gzip
import io
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from awr import contrails as C
from awr.physics.thermo import e_sat_ice, e_sat_liquid
from awr.upper.derive import box_summary

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))


# ------------------------------------------------------------------------------------------ humidity
def test_sonde_humidity_dewpoint_over_water():
    # zero depression = liquid saturation; RHi = e_w(T)/e_i(T) > 1 below 0 C
    rhw, rhi = C.sonde_humidity(-50.0, 0.0)
    T = 223.15
    assert rhw == pytest.approx(1.0)
    assert rhi == pytest.approx(e_sat_liquid(T) / e_sat_ice(T))
    # ice saturation at -50 C needs a depression of about 4.0 C (tenths region of TEMP code 0777)
    _, rhi4 = C.sonde_humidity(-50.0, 4.0)
    assert rhi4 == pytest.approx(1.0, abs=0.01)
    # 5.0 C -> 6 C (whole degrees above 5 C) jumps over RHi ~ 0.78..0.89
    assert C.sonde_humidity(-50.0, 6.0)[1] < 0.80 < 0.88 < C.sonde_humidity(-50.0, 5.0)[1]


def _levels(rows):
    df = pd.DataFrame(rows, columns=["time", "p_hpa", "t_c", "dpdp_c"])
    df["station"] = C.MADRID
    df["time"] = pd.to_datetime(df["time"], utc=True)
    df["launch"] = df["time"] - pd.Timedelta(minutes=45)
    rhw, rhi = C.sonde_humidity(df["t_c"], df["dpdp_c"])
    df["rhw"], df["rhi"] = rhw, rhi
    return df


def test_sounding_events_window_and_missing():
    lev = _levels(
        [
            ("2021-01-01 00:00", 300.0, -45.0, 10.0),  # dry at the standard level
            ("2021-01-01 00:00", 280.0, -48.0, 2.0),  # supersaturated inside 300 +- 25
            ("2021-01-01 00:00", 250.0, -53.0, 12.0),
            ("2021-01-01 00:00", 200.0, -57.0, np.nan),  # no humidity in the 200 window
            ("2021-01-01 00:00", 320.0, np.nan, np.nan),  # wind-only level: ignored
        ]
    )
    ev = C.sounding_events(lev).set_index("level_hpa")
    assert ev.loc[300, "ISSR"] == 1.0 and ev.loc[300, "n_h"] == 2 and ev.loc[300, "n_t"] == 2
    assert ev.loc[300, "rhi_std"] < 1  # the standard level itself is dry
    assert ev.loc[250, "ISSR"] == 0.0 and ev.loc[250, "n_h"] == 1  # window 225..275 holds only 250
    assert np.isnan(ev.loc[200, "ISSR"]) and ev.loc[200, "n_t"] == 1 and ev.loc[200, "n_h"] == 0
    assert ev.loc[300, "ISSR090"] == 1.0 and ev.loc[300, "ISSR105"] in (0.0, 1.0)


def test_pc_needs_schmidt_appleman():
    # warm supersaturated level: ISSR but no contrail formation at 300 hPa and -30 C
    lev = _levels([("2021-01-01 00:00", 300.0, -30.0, 0.5)])
    ev = C.sounding_events(lev, levels=(300,)).iloc[0]
    assert ev["ISSR"] == 1.0 and ev["PC"] == 0.0
    lev = _levels([("2021-01-01 00:00", 250.0, -55.0, 2.0)])
    ev = C.sounding_events(lev, levels=(250,)).iloc[0]
    assert ev["ISSR"] == 1.0 and ev["PC"] == 1.0


def test_match_valid_nominal_hours():
    ev = pd.DataFrame(
        {
            "station": C.MADRID,
            "level_hpa": 250,
            "time": pd.to_datetime(["2021-01-01 00:00", "2021-01-01 11:00", "2021-01-01 06:00"], utc=True),
        }
    )
    m = C.match_valid(ev)
    assert list(m["valid_time"]) == list(pd.to_datetime(["2021-01-01 00:00", "2021-01-01 12:00"], utc=True))


def _levels_parquet() -> io.BytesIO:
    rows = []
    for t in ("2022-12-31 12:00", "2023-01-01 00:00"):
        rows.append(
            {
                "station": C.MADRID,
                "time": pd.Timestamp(t, tz="UTC"),
                "launch": pd.Timestamp(t, tz="UTC"),
                "p_hpa": np.float32(250),
                "t_c": np.float32(-50),
                "dpdp_c": np.float32(2.0),
            }
        )
    buf = io.BytesIO()
    pd.DataFrame(rows).to_parquet(buf)
    buf.seek(0)
    return buf


def _parts() -> dict:
    """The two partitions of a station's levels, as written by ``partition_levels`` (in memory)."""
    full = pd.read_parquet(_levels_parquet())
    out = {}
    for k, part in (("pre", full[full["time"] < C.TEST_START]), ("test", full[full["time"] >= C.TEST_START])):
        buf = io.BytesIO()
        part.to_parquet(buf)
        buf.seek(0)
        out[k] = buf
    return out


def test_development_never_reads_test_soundings(monkeypatch):
    opened = []
    real = pd.read_parquet

    def spy(src, **kw):
        opened.append((src, kw.get("filters")))
        return real(src, **kw)

    parts, parts2 = _parts(), _parts()
    monkeypatch.setattr(C.pd, "read_parquet", spy)
    lev = C.load_levels(C.MADRID, final=False, source=parts)
    assert [s for s, _ in opened] == [parts["pre"]]  # the test partition is never opened
    assert opened[0][1] == [("time", "<", C.TEST_START)]  # and the date filter still guards the reader
    assert list(lev["time"]) == [pd.Timestamp("2022-12-31 12:00", tz="UTC")]
    opened.clear()
    lev = C.load_levels(C.MADRID, final=True, source=parts2)
    assert [s for s, _ in opened] == [parts2["pre"], parts2["test"]] and lev["rhi"].notna().sum() == 2
    # the default paths are the partitions, not the original single-row-group file
    paths = C.sonde_part_paths(C.MADRID)
    assert paths["pre"].name == "08221_levels_pre_test.parquet" and "igra_parts" in str(paths["pre"])


def test_final_validates_freeze_before_any_label(monkeypatch):
    import phase6_contrails as S

    with pytest.raises(SystemExit):
        S.check_freeze(path=S.OUT / "no_such_freeze.json")
    calls = []

    def refuse(**_kw):
        raise SystemExit("no freeze")

    monkeypatch.setattr(S, "check_freeze", refuse)
    monkeypatch.setattr(S, "gefs_inputs", lambda: calls.append("gefs"))
    monkeypatch.setattr(S, "sonde_inputs", lambda *a, **k: calls.append("sonde"))
    with pytest.raises(SystemExit):
        S.main(["--final"])
    assert calls == []  # nothing was loaded, labels least of all


def test_refreeze_refuses_when_a_consumed_field_differs():
    import phase6_contrails as S

    old = {
        "frozen_at_utc": "2026-12-01T06:13:00+00:00",
        "levels": {"L1": {"features": "base", "pooling": "madrid"}},
        "grids": {"L1/DL l2": [0.01, 0.1]},
        "dev_hyperparameters": {
            "L1": {"l2": 0.01},
            "L2": {"max_depth": 2},
            "DL": {"l2": 0.01},
            "D": {"tau": 0.84},
            "L3": {"epochs": [161]},
        },
        "delivered_level": "L1",
        "block_days": 7,
        "l3_seed_brier_2022": [0.11],
    }
    # only development-only fields differ: re-freeze keeps the choices and records the differences
    rerun = {
        **old,
        "dev_hyperparameters": {**old["dev_hyperparameters"], "L3": {"epochs": [173]}},
        "l3_seed_brier_2022": [0.10],
    }
    new = S.refrozen(old, rerun, "test", "abc")
    assert new["levels"] == old["levels"] and new["dev_hyperparameters"] == old["dev_hyperparameters"]
    assert set(new["dev_only_differences"]) == {"dev_hyperparameters.L3", "l3_seed_brier_2022"}
    assert new["previous_freeze_sha256"] == "abc" and "refrozen_at_utc" in new
    # any consumed field that differs: refused
    for field, value in [
        ("delivered_level", "L4"),
        ("block_days", 10),
        ("levels", {"L1": {"features": "base", "pooling": "all5"}}),
        ("grids", {"L1/DL l2": [0.1]}),
        ("dev_hyperparameters", {**old["dev_hyperparameters"], "D": {"tau": 0.86}}),
        ("dev_hyperparameters", {**old["dev_hyperparameters"], "L2": {"max_depth": 3}}),
    ]:
        with pytest.raises(SystemExit):
            S.refrozen(old, {**rerun, field: value}, "test", "abc")


def test_refreeze_needs_rerun_evidence_from_the_same_code():
    import phase6_contrails as S

    code = {"scripts/phase6_contrails.py": "aaa", "awr/contrails.py": "bbb"}
    S.rerun_code_matches({"code_sha256": dict(code)}, code)  # same code: accepted
    for chk in ({}, {"code_sha256": {**code, "awr/contrails.py": "ccc"}}):
        with pytest.raises(SystemExit):
            S.rerun_code_matches(chk, code)


def test_test_grid_search_uses_the_frozen_grids():
    import phase6_contrails as S

    frozen = {
        "L1/DL l2": [0.5],
        "L2": {"max_depth": [7], "max_iter": [9]},
        "L3": {"hidden": [3], "wd": [0.2]},
    }
    fixed = {"features": "base", "pooling": "madrid"}
    assert [g["l2"] for g in S.grid_for("L1", fixed, frozen)] == [0.5]
    assert [(g["max_depth"], g["max_iter"]) for g in S.grid_for("L2", fixed, frozen)] == [(7, 9)]
    assert [(g["hidden"], g["wd"]) for g in S.grid_for("L3", fixed, frozen)] == [(3, 0.2)]
    assert [g["l2"] for g in S.grid_for("L1", fixed)] == S.L2_GRID["l2"]  # development: this code's grids


# --------------------------------------------------------------------------------------------- GEFS
def test_light_summary_equals_box_summary():
    rng = np.random.default_rng(0)
    t = rng.uniform(205, 245, (31, 4, 5))
    q = rng.uniform(5e-6, 2e-4, (31, 4, 5))
    t[3, 1, 2] = np.nan  # a missing member
    cells = np.array([[99, 713], [98, 714], [97, 4], [123, 687]])
    ref = box_summary(
        t, q, cells, 90 - 0.5 * np.arange(361), 0.5 * np.arange(720), pd.Timestamp("2021-01-01", tz="UTC"), 24
    )
    got = C.light_summary(t, q)
    for c, arr in got.items():
        np.testing.assert_allclose(
            np.asarray(arr, float).reshape(-1), ref[c].to_numpy(float), rtol=1e-6, atol=1e-6
        )


def _members(n_init=2):
    rng = np.random.default_rng(1)
    rows = []
    for i in range(n_init):
        for lead in (24, 36):
            for m in range(31):
                for lv in (350, 300, 250, 200, 150):
                    t = 220.0 + rng.normal()
                    q = 3e-5 * (lv / 250) ** 2 * rng.uniform(0.5, 1.5)
                    p = lv * 100.0
                    from awr.physics.thermo import rh_ice_from_q

                    rows.append(
                        {
                            "init_time": pd.Timestamp("2021-01-01", tz="UTC") + pd.Timedelta(days=3 * i),
                            "lead_h": lead,
                            "member": m,
                            "ilat": 99,
                            "ilon": 713,
                            "level_hpa": lv,
                            "t": t,
                            "q": q,
                            "rh": 50.0,
                            "rhi": float(rh_ice_from_q(t, q, p)),
                        }
                    )
    return pd.DataFrame(rows)


def test_summaries_and_model_frame():
    mem = _members()
    s = C.summaries_from_members(mem, sac_cells=pd.DataFrame({"ilat": [99], "ilon": [713]}))
    assert len(s) == 2 * 2 * 5 and s["f_pc_eta30"].notna().all()
    assert (s["n_members"] == 31).all()
    ctrl = mem[(mem["member"] == 0) & (mem["level_hpa"] == 250)]["rhi"].to_numpy()
    np.testing.assert_allclose(np.sort(s[s["level_hpa"] == 250]["ctrl_rhi"]), np.sort(ctrl), rtol=1e-6)
    mf = C.model_frame(s)
    assert set(mf["level_hpa"]) == {300, 250, 200}
    assert mf[C.FEATURE_SETS["base+neighbours"]].notna().all().all()
    r = mf[(mf["level_hpa"] == 250)].iloc[0]
    up = s[(s["level_hpa"] == 200) & (s["init_time"] == r["init_time"]) & (s["lead_h"] == r["lead_h"])][
        "rhi_q90"
    ].iloc[0]
    assert r["up_rhi_q90"] == pytest.approx(up)
    mm = C.member_matrix(mem, mf)
    assert mm.shape == (len(mf), 31) and np.isfinite(mm).all()


# ----------------------------------------------------------------------------------------- references
def _obs():
    days = pd.date_range("2020-01-01", "2022-12-31 12:00", freq="12h", tz="UTC")
    rng = np.random.default_rng(2)
    rows = []
    for L in (300, 250, 200):
        y = (rng.uniform(size=len(days)) < 0.2).astype(float)
        rows.append(pd.DataFrame({"valid_time": days, "level_hpa": L, "ISSR": y}))
    return pd.concat(rows, ignore_index=True)


def test_climatology_uses_only_years_before_the_issue_year():
    obs = _obs()
    cases = pd.DataFrame(
        {
            "init_time": pd.to_datetime(["2022-03-10"], utc=True),
            "valid_time": pd.to_datetime(["2022-03-11 00:00"], utc=True),
            "level_hpa": [250],
        }
    )
    p = C.climatology_wf(obs, cases, "ISSR")[0]
    o = obs[
        (obs["level_hpa"] == 250) & (obs["valid_time"].dt.month == 3) & (obs["valid_time"].dt.year < 2022)
    ]
    assert p == pytest.approx(o["ISSR"].mean())
    obs2 = obs.copy()
    obs2.loc[obs2["valid_time"].dt.year == 2022, "ISSR"] = 1.0  # the issue year itself must not matter
    assert C.climatology_wf(obs2, cases, "ISSR")[0] == pytest.approx(p)
    # a 31 December run verifying on 1 January: the year is the issue year, so 31 December 12 UTC is unseen
    edge = pd.DataFrame(
        {
            "init_time": pd.to_datetime(["2021-12-31"], utc=True),
            "valid_time": pd.to_datetime(["2022-01-01 00:00"], utc=True),
            "level_hpa": [250],
        }
    )
    q = C.climatology_wf(obs, edge, "ISSR")[0]
    obs3 = obs.copy()
    obs3.loc[obs3["valid_time"] >= pd.Timestamp("2021-01-01", tz="UTC"), "ISSR"] = 1.0
    assert C.climatology_wf(obs3, edge, "ISSR")[0] == pytest.approx(q)


def test_persistence_uses_latest_usable_sounding_and_ignores_future():
    obs = _obs()
    cases = pd.DataFrame(
        {
            "init_time": pd.to_datetime(["2022-03-10"], utc=True),
            "valid_time": pd.to_datetime(["2022-03-11 12:00"], utc=True),
            "level_hpa": [250],
            "lead_h": [36],
        }
    )
    p = C.persistence_wf(obs, cases, "ISSR")[0]
    obs2 = obs.copy()
    later = obs2["valid_time"] > pd.Timestamp("2022-03-10 00:00", tz="UTC")
    obs2.loc[later, "ISSR"] = 1 - obs2.loc[later, "ISSR"]
    assert C.persistence_wf(obs2, cases, "ISSR")[0] == pytest.approx(p)
    assert 0 <= p <= 1
    # state: the 00 UTC sounding of the init day; if missing, the previous 12 UTC one (age 18 h)
    o = C._obs_series(obs, "ISSR")
    s, age = C.latest_state(o, cases["init_time"], [250])
    assert age[0] == C.ISSUE_LAG_H
    # past days are every calendar day, not only days with a sounding: a day with no sounding at all still
    # has a state (the previous 12 UTC) and an outcome (the next day), so it is a history pair
    day = pd.Timestamp("2021-03-10", tz="UTC")
    gap = obs[obs["valid_time"].dt.normalize() != day]
    h = C.persistence_pairs(C._obs_series(gap, "ISSR"), [250], [24, 36])
    hd = h[h["day"] == day]
    assert len(hd) == 2  # both leads of the sounding-less day are kept
    prev12 = gap[(gap["valid_time"] == day - pd.Timedelta(hours=12)) & (gap["level_hpa"] == 250)]["ISSR"]
    assert (hd["s"] == prev12.iloc[0]).all()
    obs4 = obs[
        ~((obs["valid_time"] == pd.Timestamp("2022-03-10 00:00", tz="UTC")) & (obs["level_hpa"] == 250))
    ]
    s4, age4 = C.latest_state(C._obs_series(obs4, "ISSR"), cases["init_time"], [250])
    prev = obs[(obs["valid_time"] == pd.Timestamp("2022-03-09 12:00", tz="UTC")) & (obs["level_hpa"] == 250)]
    assert age4[0] == C.ISSUE_LAG_H + 12 and s4[0] == prev["ISSR"].iloc[0]


def test_d_threshold_and_quantile_map():
    x = np.array([0.5, 0.7, 0.8, 0.9, 0.95, 1.0])
    y = np.array([0, 0, 1, 1, 1, 1])
    assert 0.70 < C.d_threshold(x, y) <= 0.80  # any threshold in (0.7, 0.8] separates perfectly
    rng = np.random.default_rng(3)
    mod = rng.uniform(0, 1, 5000)
    obs = mod * 1.2  # model too dry by a factor 1.2
    q = C.QuantileMap().fit({250: mod}, {250: obs})
    assert q.transform(250, 0.5) == pytest.approx(0.6, abs=0.02)
    members = np.full((2, 31), 0.9)
    members[1] = 0.7
    np.testing.assert_allclose(q.prob(250, members), [1.0, 0.0])


def test_classifier_net_learns_a_monotone_signal():
    torch = pytest.importorskip("torch")
    torch.set_num_threads(1)
    rng = np.random.default_rng(4)
    X = rng.normal(size=(600, 2))
    g = rng.integers(0, 3, 600)
    y = (rng.uniform(size=600) < 1 / (1 + np.exp(-2 * X[:, 0]))).astype(float)
    net = C.ClassifierNet(hidden=4, n_seeds=2, max_epochs=150, patience=20).fit(
        X[:400], g[:400], y[:400], X[400:], g[400:], y[400:], n_groups=3
    )
    p = net.predict_proba(X[400:], g[400:])
    assert np.corrcoef(p, X[400:, 0])[0, 1] > 0.5
    assert len(net.epochs_) == 2 and net.predict_proba(X[:5], g[:5], per_seed=True).shape == (2, 5)


def test_against_pycontrails():
    pc = pytest.importorskip("pycontrails")  # test-only dependency, not installed on the build machine
    assert pc is not None


# ------------------------------------------------------------------------------------------- adsb + hooks
def test_adsb_trace_filter():
    from awr.sources import adsb

    tr = {
        "icao": "abc123",
        "timestamp": 1700000000.0,
        "trace": [
            [0.0, 40.0, -3.0, 35000, 450],
            [30.0, 40.1, -3.0, 35000, 450],  # thinned (< 60 s)
            [90.0, 40.2, -3.0, "ground", 0],  # ground
            [120.0, 40.3, -3.0, 20000, 300],  # too low
            [180.0, 50.0, -3.0, 35000, 450],  # outside the box
            [240.0, 40.4, -2.9, 36000, 450],
        ],
    }
    raw = gzip.compress(json.dumps(tr).encode())
    got = adsb.filter_trace(adsb.parse_trace(raw), (35, 44.5, -10, 4.5), 29000, 1700000000.0, 1700000300.0)
    assert [round(r[1] - 1700000000.0) for r in got] == [0, 240]
    assert adsb.parse_trace(b"not json") is None
    assert adsb.tag_for(pd.Timestamp("2025-12-30")) == "v2025.12.30-planes-readsb-prod-0"


def test_hooks_are_inert():
    from awr.sources import iagos

    for f in (C.iagos_hook, C.opensky_hook):  # the old scoring hooks stay closed (step 3 lives in awr.sources.opensky)
        with pytest.raises(NotImplementedError):
            f()
    # the IAGOS reader is no longer a hook (list_flights(root)); with no files it lists no flights
    empty = iagos.list_flights(Path("/nonexistent-awr-iagos-root"))
    assert list(empty.columns) == ["flight", "ts_path", "l4_path"] and empty.empty


@pytest.mark.data
def test_station_summaries_match_stored_box():
    from awr.config import DATA_DIR

    job = DATA_DIR / "upper" / "contrails"
    f = job / "contrail_points" / "2021-03.parquet"
    if not f.is_file():
        pytest.skip("no local extraction")
    mem = pd.read_parquet(f, filters=[("ilat", "=", 99)])
    mem = mem[mem["ilon"] == 713]
    s = C.summaries_from_members(mem, sac_cells=pd.DataFrame({"ilat": [99], "ilon": [713]}))
    b = pd.read_parquet(job / "contrail_box" / "2021-03.parquet")
    m = s.merge(b, on=["init_time", "lead_h", "ilat", "ilon", "level_hpa"], suffixes=("", "_b"))
    assert len(m) > 0
    for c in ("rhi_q90", "f_rhi_ge100", "f_pc_eta30", "t_mean"):
        np.testing.assert_allclose(m[c].astype(float), m[c + "_b"].astype(float), atol=1e-6)

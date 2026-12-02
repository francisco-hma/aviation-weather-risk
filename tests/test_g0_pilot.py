"""G0 pilot (E6): selection rule, projection and branch rules, and the three batches on synthetic grids
(no network: ``gefs.fetch_fields`` is replaced by a generator of plausible random fields)."""
from __future__ import annotations

import json
from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from awr import g0_pilot as g
from awr.upper import extract as ex
from awr.upper import gefs


def test_pilot_inits_rule():
    inits = g.pilot_inits()
    assert len(inits) == 12
    assert all(i.day == 15 and i.hour == 0 and i.month % 2 == 1 for i in inits)
    assert {i.year for i in inits} == {2023, 2024}


def test_projection_is_max_times_1p2():
    p = g.projection([100.0, 200.0, 150.0], 186)
    assert p["per_pass_s"] == pytest.approx(240.0)
    assert p["total_plate_h"] == pytest.approx(240.0 * 186 / 3600)


def _grid(per_pass_c_s=600.0, out_mb=10.0, startup_s=120.0, latency=6.0):
    return {"per_pass_s": per_pass_c_s, "startup_s": startup_s, "gefs_latency_h": latency, "output_mb": out_mb}


def test_decide_dense_threshold_is_43_minutes():
    ok = g.decide(g.projection([43 * 60 / 1.2], 186), g.projection([10.0], 110), _grid())
    assert ok["dense"]["branch"] == "densa"
    no = g.decide(g.projection([44 * 60 / 1.2], 186), g.projection([10.0], 110), _grid())
    assert no["dense"]["branch"] == "sin_densas"


def test_decide_b_adds_a_only_when_dense():
    a_dense = g.projection([42 * 60 / 1.2], 186)  # 130 plate-hours: fits alone
    b = g.projection([300.0 / 1.2], 110)  # 300 s x 110 = 9.2 h
    r = g.decide(a_dense, b, _grid())
    assert r["i3_u3"]["branch"] == "i3_u3_se_retiran"  # 130.2 + 9.2 > 135
    a_sparse = g.projection([60 * 60 / 1.2], 186)  # 186 h: not dense, so b is judged alone
    r = g.decide(a_sparse, b, _grid())
    assert r["dense"]["branch"] == "sin_densas" and r["i3_u3"]["branch"] == "i3_u3_siguen"


@pytest.mark.parametrize("kw,branch", [
    ({}, "malla_confirmatoria"),
    ({"per_pass_c_s": 61 * 60}, "sensibilidad"),
    ({"out_mb": 51.0}, "sensibilidad"),
    ({"latency": 19.5, "per_pass_c_s": 1800.0}, "sensibilidad"),
])
def test_decide_grid_three_conditions(kw, branch):
    r = g.decide(g.projection([10.0], 186), g.projection([10.0], 110), _grid(**kw))
    assert r["grid"]["branch"] == branch


# ------------------------------------------------------------------------------ synthetic archive
def _fake_fetch(init, member, lead_h, fields, max_gap=0, stats=None, part_of=None):
    rng = np.random.default_rng(1000 * member + lead_h)
    lat = gefs.LAT[:, None] * np.ones((1, 720))
    out = {}
    for f in fields:
        if f.var == "TMP":
            a = 288 - 0.045 * (1000 - f.level) * 0.3 - 0.4 * np.abs(lat) + rng.normal(0, 2, lat.shape)
        elif f.var == "RH":
            a = np.clip(rng.normal(55, 25, lat.shape), 0, 100)
        elif f.var == "SPFH":
            a = np.abs(rng.normal(2e-3, 1e-3, lat.shape)) * f.level / 1000
        elif f.var == "ICIP":
            a = np.clip(rng.normal(0.2, 0.2, lat.shape), 0, 1)
        elif f.var == "ICSEV":
            a = rng.choice([0.0, 1.0, 2.0, 4.0, 5.0], lat.shape)
        elif f.var in ("UGRD", "VGRD"):
            a = rng.normal(10, 15, lat.shape)
        elif f.var == "HGT" and f.level == 0:
            a = np.abs(rng.normal(300, 400, lat.shape))
        elif f.var == "HGT":
            a = 44330 * (1 - (f.level / 1013.25) ** 0.19) + rng.normal(0, 20, lat.shape)
        else:
            raise AssertionError(f)
        out[f] = a.astype("float32")
    if stats is not None:
        stats.add(1000 * len(fields), 0.0)
    return out


@pytest.fixture
def fake_archive(monkeypatch):
    monkeypatch.setattr(gefs, "fetch_fields", _fake_fetch)
    orig = ex.GEFS.fetch
    object.__setattr__(ex.GEFS, "fetch", _fake_fetch)
    yield
    object.__setattr__(ex.GEFS, "fetch", orig)


def _dyn(init):
    t = pd.Timestamp(init, tz="UTC") + pd.Timedelta(hours=24)
    return pd.DataFrame({"lat": [35.0, 40.2, 45.0], "lon": [-100.0, -90.1, -120.0], "time": [t, t, t]})


def test_batches_on_synthetic_grids(tmp_path, fake_archive):
    init = datetime(2023, 1, 15)
    S = g.Surrogates()
    members, leads = [0, 1, 2], (24, 30)
    a = g.batch_a(init, _dyn(init), tmp_path, workers=2, leads=leads, members=members)
    assert a["error"] is None, a
    assert a["coverage"]["member_leads_expected"] == 6 and a["coverage"]["member_leads_present"] == 6  # route cells exist at every lead
    assert a["stored_bytes"] > 0 and a["peak_disk_bytes"] > 0 and a["transit_bytes"] > 0
    job_cells = ex.plan_cells(g.JOBS["icing_cat"], init, fixed=g.pts.route_fixed_points(), dynamic=_dyn(init), tol_h=2.0, radius=1)
    b = g.batch_b(init, job_cells, tmp_path, workers=2, leads=leads, members=members)
    assert b["error"] is None, b
    assert b["coverage"]["fields_per_member_lead"] == 4 and b["rows"]["wind"] > 0
    c = g.batch_c(init, tmp_path, workers=2, S=S, leads=(24,), members=members)
    assert c["error"] is None, c
    assert c["cells"] == 53 * 119 and c["coverage"]["member_leads_present"] == 3
    assert 0 < c["stored_bytes"] < 50e6
    assert not any(tmp_path.iterdir())  # raw outputs removed after each pass


def test_grid_output_format(tmp_path, fake_archive):
    init = datetime(2023, 1, 15)
    S = g.Surrogates()
    # keep the parquet of one pass by writing through the batch with a patched cleanup
    import shutil

    real = shutil.rmtree
    kept = {}

    def keep(path, ignore_errors=False):
        if str(path).endswith("/c") and (path / "icing_2023011500.parquet").exists():
            kept["ice"] = pd.read_parquet(path / "icing_2023011500.parquet")
            kept["turb"] = pd.read_parquet(path / "turbulence_2023011500.parquet")
        real(path, ignore_errors=ignore_errors)

    g.shutil.rmtree = keep
    try:
        g.batch_c(init, tmp_path, workers=2, S=S, leads=(24,), members=[0, 1, 2])
    finally:
        g.shutil.rmtree = real
    for hz, arms in (("ice", {"A0p", "B", "B_west", "C"}), ("turb", {"A0p", "B", "C"})):
        df = kept[hz]
        assert list(df.columns) == ["init_time", "lead_h", "level_hpa", "lat", "lon", "arm", "p"]
        assert df["p"].dtype == np.float32 and set(df["arm"].astype(str)) == arms
        assert df["p"].between(0, 1).all()
    assert set(kept["ice"]["level_hpa"]) == set(g.ICE_GRID_LEVELS)
    assert set(kept["turb"]["level_hpa"]) == set(g.TURB_GRID_LEVELS)
    west = kept["ice"][kept["ice"]["arm"].astype(str) == "B_west"]
    assert (west["lon"] < -114).all()


def test_report_from_passes(tmp_path):
    def rec(b, t, **kw):
        base = {"batch": b, "init": "2023-01-15T00:00:00", "error": None, "wall_s": t, "peak_disk_bytes": 5e6,
                "transit_bytes": 2e8, "requests": 3000, "idx_requests": 300, "stored_bytes": 8e6, "rss_mb": 1000,
                "coverage": {"member_leads_expected": 155, "member_leads_present": 155, "fields_per_member_lead": 55,
                             "fields_expected": 8525, "fields_present": 8525, "leads_present": [24, 30, 36, 42, 48],
                             "members_complete": 31, "n_missing": 0, "missing_first": []}}
        return base | kw

    passes = tmp_path / "p.jsonl"
    passes.write_text("\n".join(json.dumps(rec(b, t)) for b, ts in (("a", (100, 120)), ("b", (30, 40)), ("c", (200, 300)))
                                for t in ts) + "\n")
    meta = tmp_path / "m.json"
    meta.write_text(json.dumps({"selection_rule": "r", "surrogate_sha": "x", "startup_s": 90.0}))
    rep = g.build_report(passes, meta)
    assert rep["batches"]["a_densificacion"]["time_s"] == {"min": 100.0, "median": 110.0, "max": 120.0}
    assert rep["batches"]["a_densificacion"]["projection"]["per_pass_s"] == pytest.approx(144.0)
    assert rep["branches"]["dense"]["branch"] == "densa" and rep["branches"]["grid"]["branch"] == "malla_confirmatoria"

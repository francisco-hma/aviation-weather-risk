"""Phase 7 panel, T7: the upper-air layers to paint (``awr.panel.upper_display``).

Synthetic GEFS grids go through the real ``awr.upper.derive`` functions; the expected values are rebuilt through the
*table path* of the closed phases (``long_frame`` -> ``member_profiles`` / ``cat_profiles`` -> the phase-4 and phase-5
functions), so the test fails if the panel's direct path drifts from the published products.  Only the ``data`` test
touches the network (one real lead, a few members).
"""
from __future__ import annotations

import ast
import json
import shutil
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from awr import contrails as C
from awr import icing as I  # noqa: E741
from awr import turbulence as T
from awr.panel import upper_display as ud
from awr.physics import thermo
from awr.upper import derive, gefs
from awr.upper.schema import CAT_LEVELS, ICING_LEVELS, Field

INIT = datetime(2026, 12, 1)
LAT2D = gefs.LAT[:, None]
LON2D = gefs.LON[None, :]


# ------------------------------------------------------------------------------------ synthetic GEFS
def _pattern(member: int, lead: int, k: float) -> np.ndarray:
    ph = 0.7 * member + 0.05 * lead + k
    return np.sin(np.deg2rad(2.0 * LON2D) + ph) * np.cos(np.deg2rad(2.0 * LAT2D)) + 0.5 * np.sin(np.deg2rad(5.0 * LAT2D) - ph)


def synthetic_grid(member: int, lead: int, f: Field) -> np.ndarray:
    """A smooth, member-dependent global field with plausible magnitudes (361 x 720, float32)."""
    p = float(f.level)
    pat = _pattern(member, lead, 0.3 * f.level / 100.0)
    t0 = max(216.65, 288.15 * (p / 1013.25) ** 0.19)
    if f.var == "TMP":
        g = t0 + 4.0 * np.cos(np.deg2rad(LAT2D)) + 2.5 * pat
    elif f.var == "SPFH":
        t = max(216.65, 288.15 * (p / 1013.25) ** 0.19) + 4.0 * np.cos(np.deg2rad(LAT2D))
        rhi0 = float(np.mean(thermo.rh_ice_from_q(np.array([t]), np.array([1e-5]), np.array([100.0 * p]))))
        target = 0.85 + 0.25 * (0.5 + 0.5 * pat)  # about half of the members cross RHi = 1 somewhere
        g = 1e-5 * target / rhi0 * np.ones_like(LAT2D * LON2D)
    elif f.var == "UGRD":
        jet = 10.0 + 35.0 * np.exp(-(((LAT2D - 38.0) / 12.0) ** 2)) * (1.0 - p / 1500.0)
        g = jet + 6.0 * pat + 90.0 * (p - 250.0) / 250.0 * _pattern(member, lead, 1.7) * np.sin(np.deg2rad(12.0 * LON2D))
    elif f.var == "VGRD":
        g = 9.0 * pat * np.exp(-(((LAT2D - 35.0) / 20.0) ** 2)) + 60.0 * (250.0 - p) / 250.0 * _pattern(member, lead, 2.9) * np.cos(np.deg2rad(14.0 * LAT2D))
    elif f.var == "HGT":
        g = 7600.0 * np.log(1013.25 / p) + 60.0 * pat
    else:  # RH, ICIP, ICSEV: not used by the panel
        g = np.full((361, 720), 50.0)
    return np.asarray(np.broadcast_to(g, (361, 720)), dtype="float32").copy()


def make_fetch(calls: list | None = None, fail_lead: int | None = None, fail_members: set | None = None):
    def fetch(init, member, lead_h, fields, max_gap=0, stats=None):
        if calls is not None:
            calls.append((lead_h, member))
        if fail_lead == lead_h:
            raise RuntimeError("network down")
        if fail_members and member in fail_members:
            raise FileNotFoundError("not on the server")
        if stats is not None:
            stats.add(1000, 0.0)
        return {f: synthetic_grid(member, lead_h, f) for f in fields}

    return fetch


@pytest.fixture(scope="module")
def frozen():
    return ud.load_frozen()


@pytest.fixture(scope="module")
def small_cells():
    return ud.display_cells()[::97]  # 20 cells spread over the whole display grid


# ---------------------------------------------------------------------------------------------- domain
def test_display_grid_is_the_planned_one():
    c = ud.display_cells()
    assert c.shape == (39 * 53, 2) == (2067, 2)
    assert (gefs.LAT[c[0, 0]], gefs.LON[c[0, 1]]) == (45.0, 340.0)  # 45 N, 20 W (as 340 E): row 0 is the north, column 0 the west
    assert (gefs.LAT[c[-1, 0]], gefs.LON[c[-1, 1]]) == (26.0, 6.0)
    assert ud.DOMAIN == {"lat_min": 26.0, "lat_max": 45.0, "lon_min": -20.0, "lon_max": 6.0, "step": 0.5, "nlat": 39, "nlon": 53}
    # Gran Canaria (GCLP) and the rest of the islands, with margin
    g = ud.layer_grid(np.arange(2067))
    assert g.shape == (39, 53) and g[0, 0] == 0 and g[38, 52] == 2066
    for lat, lon in ((27.93, -15.39), (28.95, -13.6), (27.7, -18.0), (40.5, -3.6), (39.9, 4.2)):
        assert 26.0 <= lat <= 45.0 and -20.0 <= lon <= 6.0
    r = round((45.0 - 27.93) / 0.5)
    k = round((-15.39 + 20.0) / 0.5)
    assert (gefs.LAT[c[r * 53 + k, 0]], (gefs.LON[c[r * 53 + k, 1]] + 180) % 360 - 180) == (28.0, -15.5)
    lat = gefs.LAT[c[:, 0]].reshape(39, 53)
    lon = ((gefs.LON[c[:, 1]] + 180) % 360 - 180).reshape(39, 53)
    assert (np.diff(lat, axis=0) == -0.5).all() and (np.diff(lon, axis=1) == 0.5).all()  # north->south, west->east
    assert ud.DOMAIN["nlat"] * ud.DOMAIN["nlon"] == len(c)
    assert len({tuple(x) for x in c}) == len(c)


def test_fields_are_the_ones_the_products_use():
    need, plan = ud.needed_fields(), ud.plan_fields()
    assert len(need) == 41 and len(plan) == 64 and len(set(plan)) == 64
    assert set(need) <= set(plan)
    dropped = set(plan) - set(need)
    assert {f.var for f in dropped} == {"RH", "ICIP", "ICSEV"}


# ------------------------------------------------------------------- icing: the phase-4 route product
def _table_path(init, lead, cells, members, fields):
    """What the extractor would store and phases 4/5 would read: long frames at the cells, per member."""
    it = pd.Timestamp(init, tz="UTC")
    ice, cat = [], []
    for m in members:
        g = {f: synthetic_grid(m, lead, f) for f in fields}
        ice.append(derive.long_frame(derive.icing_values(g, cells), cells, ICING_LEVELS, gefs.LAT, gefs.LON, it, lead, m))
        cat.append(derive.long_frame(derive.cat_values(g, cells, gefs.LAT, gefs.LON), cells, CAT_LEVELS, gefs.LAT, gefs.LON, it, lead, m))
    keys = pd.DataFrame({"init_time": it, "lead_h": lead, "ilat": cells[:, 0], "ilon": cells[:, 1]})
    return pd.concat(ice, ignore_index=True), pd.concat(cat, ignore_index=True), keys


@pytest.fixture(scope="module")
def lead24(frozen, small_cells):
    members = range(6)
    rows, info = ud.compute_lead(INIT, 24, small_cells, frozen, make_fetch(), members=members, workers=2, min_members=5)
    return {r["risk"] + str(r["level"]): r for r in rows}, info


def test_icing_fraction_equals_the_phase4_function_on_the_stored_tables(frozen, small_cells, lead24):
    rows, info = lead24
    assert info["members_ok"] == 6
    ice_pts, _, keys = _table_path(INIT, 24, small_cells, range(6), ud.needed_fields())
    prof = I.member_profiles(ice_pts, keys)
    u = frozen["u"]["icing"]
    assert u == 0.3  # results/phase4/frozen_choices.json route.u
    for fl in ud.ICING_FLS:
        p = float(thermo.flight_level_to_pressure(fl)) / 100.0
        exp = I.summarise(I.member_indices(prof, np.full(len(keys), p)))[I.pot_frac_col(u)]
        got = rows[f"icing{fl}"]["values"]
        np.testing.assert_array_equal(got, exp.astype("float32"))
    assert any(np.nanmax(rows[f"icing{fl}"]["values"]) > 0 for fl in ud.ICING_FLS)  # the test is not vacuous


def test_turbulence_fraction_equals_the_phase5_function_on_the_stored_tables(frozen, small_cells, lead24):
    rows, _ = lead24
    _, cat_pts, keys = _table_path(INIT, 24, small_cells, range(6), ud.needed_fields())
    prof = T.cat_profiles(cat_pts, keys)
    lat = gefs.LAT[small_cells[:, 0]].astype(float)
    u, edr = frozen["u"]["turbulence"], frozen["edr_params"]
    assert u == 0.07
    for fl in ud.TURB_FLS:
        p = float(thermo.flight_level_to_pressure(fl)) / 100.0
        ind = T.member_cat_indices(prof, np.full(len(keys), p), lat)
        cols = {f"m_{name}_{m:02d}": ind[name][:, m].astype("float32") for name in T.G_INDICES for m in range(T.N_MEMBERS)}
        gm = T.member_gtg(pd.DataFrame(cols), edr)  # exactly phase5_turbulence.route_init + _route_panels
        exp = T.frac_ge(gm, u)
        np.testing.assert_array_equal(rows[f"turbulence{fl}"]["values"], exp.astype("float32"))
    assert any(np.nanmax(rows[f"turbulence{fl}"]["values"]) > 0 for fl in ud.TURB_FLS)


def test_wind_is_the_ensemble_mean_interpolated_in_ln_p(lead24, small_cells):
    rows, _ = lead24
    _, cat_pts, keys = _table_path(INIT, 24, small_cells, range(6), ud.needed_fields())
    prof = T.cat_profiles(cat_pts, keys)  # (n, 31, 6, 10)
    iu = T.VARS.index("u")
    mu = np.nanmean(prof[..., iu].astype(float), axis=1)
    for fl in ud.TURB_FLS:
        exp = thermo.interp_log_pressure(mu, np.asarray(CAT_LEVELS) * 100.0, np.full(len(mu), float(thermo.flight_level_to_pressure(fl))))
        np.testing.assert_allclose(rows[f"wind_u{fl}"]["values"], exp, rtol=1e-6)
    assert np.isfinite(rows["wind_v300"]["values"]).all()


def test_levels_outside_the_stored_range_are_no_data_never_extrapolated(small_cells):
    n = len(small_cells)
    ice = np.random.default_rng(0).uniform(200, 300, (n, 31, 7, 5)).astype("float32")
    cat = np.random.default_rng(1).uniform(1, 30, (n, 31, 6, 10)).astype("float32")
    # FL400 is 187 hPa (above the icing table, 850-300); FL000 is 1013 hPa (below it)
    for fl in (0, 400):
        assert np.isnan(ud.icing_layers(ice, 0.3, fls=(fl,))[fl]).all()
    # FL100 is 697 hPa and FL550 is 91 hPa: outside the CAT table, 400-100
    for fl in (100, 550):
        assert np.isnan(ud.turbulence_layers(cat, np.full(n, 40.0), 0.07, ud.load_frozen()["edr_params"], fls=(fl,))[fl]).all()
        w = ud.wind_layers(cat, fls=(fl,))[fl]
        assert np.isnan(w[0]).all() and np.isnan(w[1]).all()


def test_no_member_data_gives_no_data_not_zero(frozen, small_cells):
    n = len(small_cells)
    ice = np.full((n, 31, 7, 5), np.nan, dtype="float32")
    assert np.isnan(ud.icing_layers(ice, 0.3)[140]).all()


# ------------------------------------------------------------------------------------------- contrails
def test_contrails_are_the_frozen_l1_model_applied_to_the_box_summaries(frozen, small_cells):
    con = frozen["contrails"]
    assert con is not None, "the frozen L1 artefact must exist (results/phase6/iagos/frozen_l1_models.json)"
    members = range(8)
    rows, _ = ud.compute_lead(INIT, 36, small_cells, frozen, make_fetch(), members=members, workers=2, min_members=5)
    got = {r["level"]: r for r in rows if r["risk"] == "contrails"}
    assert sorted(got) == [200, 250, 300] and all(r["unit"] == "hPa" and r["verified"] for r in got.values())
    # rebuild through the stored contrail_points path: members -> (31, n, 5) -> box summary -> model_frame -> model
    it = pd.Timestamp(INIT, tz="UTC")
    t = np.full((31, len(small_cells), 5), np.nan)
    q = np.full_like(t, np.nan)
    for m in members:
        kv = derive.contrail_values({f: synthetic_grid(m, 36, f) for f in ud.needed_fields()}, small_cells)
        t[m], q[m] = kv["t"], kv["q"]
    mf = C.model_frame(derive.box_summary(t, q, small_cells, gefs.LAT, gefs.LON, it, 36))
    p = con["model"].predict_proba(mf[con["model"].columns_])
    for lv in (300, 250, 200):
        sub = mf[mf["level_hpa"] == lv]
        exp = pd.Series(p[sub.index], index=pd.MultiIndex.from_frame(sub[["ilat", "ilon"]])).reindex(
            pd.MultiIndex.from_arrays([small_cells[:, 0], small_cells[:, 1]])).to_numpy("float32")
        np.testing.assert_allclose(got[lv]["values"], exp, rtol=1e-6, equal_nan=True)
        assert np.nanmin(got[lv]["values"]) >= 0 and np.nanmax(got[lv]["values"]) <= 1
    assert np.isfinite(got[250]["values"]).any()


def test_contrails_are_only_drawn_at_24_and_36(frozen, small_cells):
    members = range(5)
    for lead, expect in ((24, True), (30, False), (36, True), (42, False), (48, False)):
        rows, _ = ud.compute_lead(INIT, lead, small_cells[:3], frozen, make_fetch(), members=members, workers=2, min_members=5)
        assert any(r["risk"] == "contrails" for r in rows) == expect, lead
    with pytest.raises(ValueError):
        ud.contrail_layers(np.zeros((31, 3, 5)), np.zeros((31, 3, 5)), small_cells[:3], pd.Timestamp(INIT, tz="UTC"), 30, frozen["contrails"]["model"])


def test_contrail_model_hash_is_the_file_hash_and_missing_model_is_pending(tmp_path, small_cells):
    repo = ud.REPO
    f = ud.load_frozen()
    import hashlib

    assert f["contrails"]["sha256"] == hashlib.sha256((repo / ud.CONTRAIL_MODEL).read_bytes()).hexdigest()
    assert f["sources"][ud.CONTRAIL_MODEL] == f["contrails"]["sha256"]
    fake = tmp_path / "repo"
    for rel in ud.CHOICES.values():
        (fake / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(repo / rel, fake / rel)
    g = ud.load_frozen(fake)
    assert g["contrails"] is None  # plan D3: "pending the artefact"
    rows, _ = ud.compute_lead(INIT, 24, small_cells[:3], g, make_fetch(), members=range(5), workers=2, min_members=5)
    assert rows and not any(r["risk"] == "contrails" for r in rows)


# ------------------------------------------------------------------------------- verified-range flag
def test_verified_flag_follows_the_verified_range():
    assert [ud.verified("icing", h) for h in (6, 12, 18, 24, 36, 48, 54, 72)] == [False, False, False, True, True, True, False, False]
    assert [ud.verified("turbulence", h) for h in (24, 48, 60)] == [True, True, False]
    assert ud.verified("contrails", 24) and ud.verified("contrails", 36) and not ud.verified("contrails", 30)
    assert ud.verified("wind_u", 24) is None


# ------------------------------------------------------------------------------------- rule of leads
def test_rule_of_leads():
    assert ud.LEADS_L72 == (6, 12, 18, 24, 30, 36, 42, 48, 54, 60, 66, 72) and ud.LEADS_L48 == (24, 30, 36, 42, 48)
    assert ud.PROBE_LEAD in ud.LEADS_L48 and ud.PROBE_LEAD in ud.CONTRAIL_LEADS
    a = ud.choose_leads(100.0)  # 100 s x 12 x 1.2 = 24 min
    assert a["set"] == "L72" and a["projection_L72_min"] == 24.0 and a["leads"] == list(ud.LEADS_L72)
    assert ud.BUDGET_MIN == 150.0
    assert ud.choose_leads(800.0)["set"] == "L48"  # 192 min > 150
    assert ud.choose_leads(150 * 60 / 14.4)["set"] == "L72"  # exactly 150 min fits
    assert ud.choose_leads(150 * 60 / 14.4 + 1)["set"] == "L48"
    b = ud.choose_leads(10.0, p2_full=False)  # fast, but only the verified range was chosen
    assert b["set"] == "L48" and b["leads"] == list(ud.LEADS_L48)


def test_resources_guard():
    ok = ud.check_resources(Path("."), free_gb=5.0, ram_gb=3.0)
    assert ok == {"free_disk_gb": 5.0, "available_ram_gb": 3.0}
    with pytest.raises(ud.ResourceError, match="free"):
        ud.check_resources(Path("."), free_gb=1.99, ram_gb=8.0)
    with pytest.raises(ud.ResourceError, match="memory"):
        ud.check_resources(Path("."), free_gb=50.0, ram_gb=1.49)
    ud.check_resources(Path("."), free_gb=2.0, ram_gb=1.5)  # the limits themselves pass


# --------------------------------------------------------------------------- a whole day, resumption
@pytest.fixture
def short_day(monkeypatch):
    """A day of three leads and four members at 20 cells (the logic is the one of 12 leads, 31 members, 2 067 cells)."""
    monkeypatch.setattr(ud, "LEADS_L48", (24, 30, 36))
    monkeypatch.setattr(ud, "LEADS_L72", (24, 30, 36, 42, 48, 54))
    return dict(members=range(4), workers=2, min_members=3, cells=ud.display_cells()[::97],
                guard=lambda root: {"free_disk_gb": 99.0, "available_ram_gb": 9.0})


def _run(tmp_path, short, **kw):
    return ud.run_day(INIT, tmp_path, p2_full=False, **{**short, **kw})


def test_a_day_is_resumable_and_the_work_folder_is_removed(tmp_path, short_day):
    calls: list = []
    with pytest.raises(RuntimeError, match="not published"):
        _run(tmp_path, short_day, fetch=make_fetch(calls, fail_lead=36))
    work = tmp_path / "work" / "upper_20261201"
    assert (work / "lead_024.parquet").is_file() and (work / "lead_030.parquet").is_file()
    assert not (work / "lead_036.parquet").exists() and not (tmp_path / "upper").exists()
    assert {lead for lead, _ in calls} == {24, 30, 36}
    state = json.loads((work / "state.json").read_text())
    assert state["plan"]["set"] == "L48"  # decided once, after lead 24
    # second run: the finished leads are not fetched again
    calls2: list = []
    rep = _run(tmp_path, short_day, fetch=make_fetch(calls2))
    assert {lead for lead, _ in calls2} == {36}
    assert not work.exists()
    out = tmp_path / "upper" / "20261201"
    assert sorted(p.name for p in out.iterdir()) == ["measure.json", "products.parquet"]
    assert rep["leads"] == [24, 30, 36] and rep["plan"]["set"] == "L48"
    # an uninterrupted run gives the same products
    other = tmp_path / "other"
    _run(other, short_day, fetch=make_fetch())
    a, ma = ud.read_products(out / "products.parquet")
    b, mb = ud.read_products(other / "upper" / "20261201" / "products.parquet")
    assert ma == mb
    assert len(a) == len(b)
    for x, y in zip(a["values"], b["values"]):
        np.testing.assert_array_equal(x, y)
    # a day already written is returned as it is, nothing is fetched
    calls3: list = []
    again = _run(tmp_path, short_day, fetch=make_fetch(calls3))
    assert calls3 == [] and again["init"] == rep["init"]


def test_members_are_never_written_and_only_finished_products_are(tmp_path, short_day, monkeypatch):
    seen = []
    real_fetch = make_fetch()

    def spy(init, member, lead_h, fields, **kw):
        w = tmp_path / "work"
        for f in w.rglob("*") if w.exists() else []:
            if f.is_file():
                seen.append(f)
        return real_fetch(init, member, lead_h, fields, **kw)

    rep = _run(tmp_path, short_day, fetch=spy)
    import pyarrow.parquet as pq

    assert seen and all(f.name in ("state.json", "state.tmp") or f.name.startswith("lead_") for f in seen)
    assert {f.name for f in tmp_path.rglob("*") if f.is_file()} == {"products.parquet", "measure.json"}
    cols = set(pq.read_schema(tmp_path / "upper" / "20261201" / "products.parquet").names)
    assert cols == {"init_time", "valid_time", "lead_h", "risk", "unit", "level", "verified", "n_members", "values"}
    assert rep["work_mb_before_cleanup"] < 5.0
    assert rep["fields"] == 41 and rep["lead_stats"]["24"]["bytes"] > 0 and rep["total_seconds_all_leads"] >= 0


def test_products_content_and_metadata(tmp_path, short_day):
    _run(tmp_path, short_day, fetch=make_fetch())
    df, meta = ud.read_products(tmp_path / "upper" / "20261201" / "products.parquet")
    assert meta["lead_set"] == "L48" and meta["leads"] == [24, 30, 36] and meta["domain"] == ud.DOMAIN
    assert meta["thresholds"] == {"icing": 0.3, "turbulence": 0.07}
    assert meta["contrails_model"]["sha256"] == ud.load_frozen()["contrails"]["sha256"]
    assert meta["init_time"] == "2026-12-01T00:00:00Z"
    per_lead = df.groupby("lead_h")["risk"].value_counts().unstack(fill_value=0)
    assert (per_lead[["icing", "turbulence", "wind_u", "wind_v"]] == 5).all().all()
    assert per_lead["contrails"].to_dict() == {24: 3, 30: 0, 36: 3}
    assert (df["values"].map(len) == len(ud.display_cells()[::97])).all()
    assert set(df["risk"]) <= set(ud.RISKS)
    assert df.loc[df["risk"] == "contrails", "unit"].eq("hPa").all()
    assert df.loc[df["risk"].isin(["icing", "turbulence"]), "unit"].eq("FL").all()
    assert (pd.to_datetime(df["valid_time"]) - pd.to_datetime(df["init_time"]) == pd.to_timedelta(df["lead_h"], unit="h")).all()


def test_the_guard_stops_a_day_before_anything_is_fetched(tmp_path):
    calls: list = []

    def refuse(root):
        raise ud.ResourceError("0.5 GB free < 2.0 GB")

    with pytest.raises(ud.ResourceError):
        ud.run_day(INIT, tmp_path, fetch=make_fetch(calls), guard=refuse)
    assert calls == [] and not (tmp_path / "work").exists()


def test_a_lead_with_too_few_members_is_not_published(frozen, small_cells):
    rows, info = ud.compute_lead(INIT, 24, small_cells[:3], frozen, make_fetch(fail_members={1, 2}), members=range(5), workers=2, min_members=4)
    assert rows == [] and info["members_ok"] == 3 and info["members_missing"] == [1, 2]
    rows, info = ud.compute_lead(INIT, 24, small_cells[:3], frozen, make_fetch(fail_members={1}), members=range(5), workers=2, min_members=4)
    assert rows and {r["n_members"] for r in rows} == {4}


def test_a_run_needs_the_init_time_of_a_gefs_cycle(tmp_path):
    def no_network(*a, **kw):
        raise AssertionError("nothing may be fetched")

    with pytest.raises(ValueError, match="00, 06, 12 or 18"):
        ud.run_day(datetime(2026, 12, 1, 15), tmp_path, fetch=no_network)


def test_latest_init_takes_the_most_recent_complete_run():
    avail = {"gefs.20261201"}

    def read_idx(key):
        if key.split("/")[0] in avail:
            return []
        raise FileNotFoundError(key)

    assert ud.latest_init(datetime(2026, 12, 2, 9), read_idx=read_idx) == datetime(2026, 12, 1)
    avail.add("gefs.20261202")
    assert ud.latest_init(datetime(2026, 12, 2, 9), read_idx=read_idx) == datetime(2026, 12, 2)
    assert ud.latest_init(datetime(2026, 12, 9), read_idx=read_idx, max_back_days=2) is None


# ----------------------------------------------------------------------------------------- isolation
def test_the_module_opens_nothing_closed_and_reaches_only_gefs():
    src = Path(ud.__file__).read_text()
    imported = set()
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Import):
            imported |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module)
            imported |= {f"{node.module}.{a.name}" for a in node.names}
    closed = {"awr.prospective_eval", "awr.prospective_blind", "awr.m4_entry", "awr.custody", "awr.sources", "requests"}
    assert not imported & closed
    assert "http" not in src and "test_predictions" not in src
    # the only reads outside the module are the three frozen artefacts of closed phases
    assert set(ud.CHOICES.values()) == {"results/phase4/frozen_choices.json", "results/phase5/frozen_choices.json"}
    assert ud.CONTRAIL_MODEL == "results/phase6/iagos/frozen_l1_models.json"


# ------------------------------------------------------------------------------------- one real lead
@pytest.mark.data
def test_one_real_lead_from_gefs(frozen):
    """Extracts lead 24 of the latest GEFS run for 3 members at 12 cells (about 30 MB) and checks the products."""
    try:
        init = ud.latest_init()
    except Exception as exc:  # no network
        pytest.skip(f"GEFS not reachable: {type(exc).__name__}")
    if init is None:
        pytest.skip("no complete GEFS run on the server")
    cells = ud.display_cells()[:: 2067 // 12][:12]
    rows, info = ud.compute_lead(init, 24, cells, frozen, members=range(3), workers=3, min_members=3, stats=gefs.FetchStats())
    assert info["members_ok"] == 3
    by = {(r["risk"], r["level"]): r["values"] for r in rows}
    assert len(by) == 5 + 5 + 10 + 3
    for (risk, _), v in by.items():
        assert v.shape == (12,)
        if risk in ("icing", "turbulence", "contrails"):
            assert np.nanmin(v) >= 0 and np.nanmax(v) <= 1
    assert np.isfinite(by[("wind_u", 300)]).all() and 0 < np.abs(by[("wind_u", 300)]).max() < 150

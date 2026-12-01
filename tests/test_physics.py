"""Physics of the upper-air hazards: reference values and analytic cases (no network)."""
import numpy as np
import pytest

from awr.physics import cat, icing
from awr.physics import contrails as sac
from awr.physics import kinematics as kin
from awr.physics import thermo as th

A = kin.EARTH_RADIUS
LAT = np.arange(-89.5, 90.0, 0.5)[::-1]  # no poles, north -> south like GEFS
LON = np.arange(0.0, 360.0, 0.5)


# ------------------------------------------------------------------------------------- thermo
def test_triple_point():
    # IAPWS triple point of water: 273.16 K, 611.657 Pa; both MK05 branches must meet there.
    assert th.e_sat_ice(273.16) == pytest.approx(611.657, rel=1e-4)
    assert th.e_sat_liquid(273.16) == pytest.approx(611.657, rel=1e-4)


@pytest.mark.parametrize("T, p_sat", [(293.15, 2339.3), (298.15, 3169.9)])
def test_liquid_against_iapws95(T, p_sat):
    # IAPWS-95 saturation pressures at 20 and 25 degC (Wagner and Pruss 2002, J. Phys. Chem. Ref. Data 31).
    assert th.e_sat_liquid(T) == pytest.approx(p_sat, rel=5e-4)


def _sonntag_ice(T):
    # Sonntag (1994), as implemented in pycontrails.physics.thermo.e_sat_ice (read 2026-12-01).
    return 100.0 * np.exp(-6024.5282 / T + 24.7219 + 0.010613868 * T - 1.3198825e-5 * T**2 - 0.49382577 * np.log(T))


def _sonntag_liquid(T):
    return 100.0 * np.exp(-6096.9385 / T + 16.635794 - 0.02711193 * T + 1.673952e-5 * T**2 + 2.433502 * np.log(T))


def test_against_independent_formulation():
    # Independent formulation (Sonntag 1994): agreement within 0.3 % over ice, 0.1 % over liquid above
    # -20 degC.  Below about -40 degC the two liquid formulas diverge (MK05 section 4 discusses why).
    Ti = np.arange(180.0, 273.2, 1.0)
    assert np.max(np.abs(th.e_sat_ice(Ti) / _sonntag_ice(Ti) - 1)) < 3e-3
    Tw = np.arange(253.15, 313.2, 1.0)
    assert np.max(np.abs(th.e_sat_liquid(Tw) / _sonntag_liquid(Tw) - 1)) < 1e-3


def test_ice_below_liquid_when_supercooled():
    T = np.arange(200.0, 273.0, 1.0)
    assert np.all(th.e_sat_ice(T) < th.e_sat_liquid(T))


def test_analytic_derivatives():
    T = np.linspace(190.0, 300.0, 50)
    h = 1e-4
    num_w = (th.e_sat_liquid(T + h) - th.e_sat_liquid(T - h)) / (2 * h)
    num_i = (th.e_sat_ice(T + h) - th.e_sat_ice(T - h)) / (2 * h)
    np.testing.assert_allclose(th.de_sat_liquid_dT(T), num_w, rtol=1e-6)
    np.testing.assert_allclose(th.de_sat_ice_dT(T), num_i, rtol=1e-6)


def test_humidity_conversions():
    T, p = 220.0, 25_000.0
    e = 0.8 * th.e_sat_ice(T)
    q = th.q_from_vapour_pressure(e, p)
    assert th.vapour_pressure_from_q(q, p) == pytest.approx(e, rel=1e-12)
    assert th.rh_ice_from_q(T, q, p) == pytest.approx(0.8, rel=1e-12)
    rhw = th.rh_liquid_from_q(T, q, p)
    assert th.rh_ice_from_rh_liquid(T, rhw) == pytest.approx(0.8, rel=1e-12)
    assert th.rh_liquid_from_rh_ice(T, 0.8) == pytest.approx(rhw, rel=1e-12)
    assert th.EPSILON == pytest.approx(0.622, abs=5e-4)
    assert th.KAPPA == pytest.approx(2 / 7)


def test_potential_temperature():
    assert th.potential_temperature(280.0, 100_000.0) == pytest.approx(280.0)
    assert th.potential_temperature(220.0, 25_000.0) == pytest.approx(220.0 * 4 ** (2 / 7))


def test_isa():
    assert th.isa_pressure(0.0) == pytest.approx(101_325.0)
    assert th.ISA_P_TROP == pytest.approx(22_632.06, abs=0.1)  # ICAO Doc 7488 value at 11 km
    assert th.isa_temperature(11_000.0) == pytest.approx(216.65)
    h = np.array([0.0, 3048.0, 10_000.0, 11_000.0, 12_000.0, 19_000.0])
    np.testing.assert_allclose(th.isa_height(th.isa_pressure(h)), h, atol=1e-6)
    fl = np.array([50, 180, 240, 300, 340, 390, 450])
    np.testing.assert_allclose(th.pressure_to_flight_level(th.flight_level_to_pressure(fl)), fl, atol=1e-8)
    p = th.flight_level_to_pressure(fl)
    assert np.all(np.diff(p) < 0)
    assert np.isnan(th.isa_pressure(25_000.0))


def test_interp_log_pressure():
    lev = np.array([850.0, 700.0, 500.0, 400.0]) * 100
    vals = 3.0 + 2.0 * np.log(lev)  # linear in ln p -> interpolation is exact
    p = np.array([80_000.0, 45_000.0, 85_000.0, 30_000.0])
    out = th.interp_log_pressure(np.broadcast_to(vals, (4, 4)), lev, p)
    np.testing.assert_allclose(out[:3], 3.0 + 2.0 * np.log(p[:3]))
    assert np.isnan(out[3])  # outside, no extrapolation


# --------------------------------------------------------------------------------- kinematics
def _grid():
    lat2 = np.broadcast_to(LAT[:, None], (LAT.size, LON.size))
    lon2 = np.broadcast_to(LON[None, :], (LAT.size, LON.size))
    return np.deg2rad(lat2), np.deg2rad(lon2)


def test_solid_body_rotation():
    phi, _ = _grid()
    U = 40.0
    vg = kin.velocity_gradient(U * np.cos(phi), np.zeros_like(phi), LAT, LON)
    band = np.abs(LAT) <= 80
    scale = U / A
    assert np.max(np.abs(vg.divergence[band])) < 1e-6 * scale
    assert np.max(np.abs(vg.total_deformation[band])) < 1e-4 * scale
    np.testing.assert_allclose(vg.vorticity[band], 2 * U * np.sin(phi[band]) / A, atol=1e-4 * scale)


def test_uniform_zonal_and_meridional_flow():
    phi, _ = _grid()
    vg = kin.velocity_gradient(np.full_like(phi, 10.0), np.zeros_like(phi), LAT, LON)
    np.testing.assert_allclose(vg.vorticity, 10.0 * np.tan(phi) / A, rtol=1e-9)
    np.testing.assert_allclose(vg.shearing_deformation, 10.0 * np.tan(phi) / A, rtol=1e-9)
    assert np.max(np.abs(vg.divergence)) == 0 and np.max(np.abs(vg.stretching_deformation)) == 0
    vg = kin.velocity_gradient(np.zeros_like(phi), np.full_like(phi, 5.0), LAT, LON)
    np.testing.assert_allclose(vg.divergence, -5.0 * np.tan(phi) / A, rtol=1e-9)


def test_pure_deformation_at_equator():
    lat = np.arange(-2.0, 2.01, 0.5)[::-1]
    lon = np.arange(-2.0, 2.01, 0.5)
    phi = np.deg2rad(lat)[:, None] + 0 * lon
    lam = np.deg2rad(lon)[None, :] + 0 * lat[:, None]
    k = 1e-5
    vg = kin.velocity_gradient(k * A * lam, -k * A * phi, lat, lon)
    eq = np.flatnonzero(lat == 0)[0]
    np.testing.assert_allclose(vg.stretching_deformation[eq], 2 * k, rtol=1e-9)
    np.testing.assert_allclose(vg.shearing_deformation[eq], 0, atol=1e-15)
    np.testing.assert_allclose(vg.divergence[eq], 0, atol=1e-15)


def test_scalar_gradient_and_periodicity():
    phi, lam = _grid()
    gx, gy = kin.horizontal_gradient(np.cos(lam), LAT, LON)
    band = np.abs(LAT) <= 80
    expect = -np.sin(lam) / (A * np.cos(phi))
    np.testing.assert_allclose(gx[band], expect[band], atol=1e-4 * np.max(np.abs(expect[band])))
    assert np.max(np.abs(gy)) < 1e-18
    gx, gy = kin.horizontal_gradient(np.rad2deg(phi), LAT, LON)
    np.testing.assert_allclose(gy, np.rad2deg(1.0) / A, rtol=1e-9)


def test_poles_are_nan():
    lat = np.array([90.0, 89.5, 89.0])
    lon = np.arange(0.0, 360.0, 0.5)
    vg = kin.velocity_gradient(np.ones((3, lon.size)), np.zeros((3, lon.size)), lat, lon)
    assert np.isnan(vg.dudx[0]).all() and np.isfinite(vg.dudx[1]).all()


def test_against_metpy():
    # Independent implementation (MetPy >= 1.4, map-factor-aware kinematics on a latitude_longitude CRS).
    # Run on 2026-12-01 with MetPy 1.7.1: max differences 4e-10 (divergence) to 2e-9 s-1 (vorticity) for
    # fields of order 1e-5 s-1.  Skipped when MetPy is not installed (it is not a project dependency).
    mpcalc = pytest.importorskip("metpy.calc")
    import xarray as xr

    lat = np.arange(60.0, 20.0, -0.5)
    lon = np.arange(-30.0, 30.0, 0.5)
    phi = np.deg2rad(lat)[:, None]
    lam = np.deg2rad(lon)[None, :]
    u = 30 * np.cos(phi) * (1 + 0.3 * np.sin(3 * lam)) + 5 * np.sin(2 * phi)
    v = 10 * np.cos(2 * lam) * np.cos(phi)

    def da(x):
        d = xr.DataArray(x, dims=("latitude", "longitude"), coords={"latitude": lat, "longitude": lon},
                         attrs={"units": "m/s"})
        return d.metpy.assign_crs(grid_mapping_name="latitude_longitude", earth_radius=kin.EARTH_RADIUS)

    U, V = da(u), da(v)
    vg = kin.velocity_gradient(u, v, lat, lon)
    inner = (slice(2, -2), slice(2, -2))
    pairs = [
        (vg.divergence, mpcalc.divergence(U, V)),
        (vg.vorticity, mpcalc.vorticity(U, V)),
        (vg.stretching_deformation, mpcalc.stretching_deformation(U, V)),
        (vg.shearing_deformation, mpcalc.shearing_deformation(U, V)),
        (vg.total_deformation, mpcalc.total_deformation(U, V)),
    ]
    for mine, theirs in pairs:
        np.testing.assert_allclose(mine[inner], np.asarray(theirs.metpy.dequantify().values)[inner], atol=1e-8)


# ---------------------------------------------------------------------------------------- CAT
def test_vertical_shear_and_ellrod():
    vws = cat.vertical_wind_shear(30.0, 0.0, 11_000.0, 10.0, 0.0, 10_000.0)
    assert vws == pytest.approx(0.02)
    assert np.isnan(cat.vertical_wind_shear(30.0, 0.0, 10_000.0, 10.0, 0.0, 10_000.0))
    assert cat.ellrod_ti1(0.02, 1e-5) == pytest.approx(2e-7)
    # convergence (negative divergence) raises TI2 above TI1
    assert cat.ellrod_ti2(0.02, 1e-5, -1e-5) == pytest.approx(4e-7)
    assert cat.ellrod_ti2(0.02, 1e-5, 0.0) == pytest.approx(cat.ellrod_ti1(0.02, 1e-5))
    ti1, ti2 = cat.layer_ellrod(30, 0, 11_000, 3e-5, 4e-5, 0.0, 10, 0, 10_000, 0.0, 0.0, -2e-5)
    assert ti1 == pytest.approx(0.02 * 2.5e-5)  # mean of DEF 5e-5 and 0
    assert ti2 == pytest.approx(0.02 * (2.5e-5 + 1e-5))


def test_isothermal_brunt_vaisala():
    # Hydrostatic isothermal layer: theta2/theta1 = exp(g dz / (c_p T)) so N^2 -> g^2 / (c_p T).
    T, dz = 230.0, 100.0
    p1 = 30_000.0
    p2 = p1 * np.exp(-th.G0 * dz / (th.R_DRY * T))
    n2 = cat.brunt_vaisala_squared(T, p2, 9_000.0 + dz, T, p1, 9_000.0)
    assert n2 == pytest.approx(th.G0**2 / (th.CP_DRY * T), rel=1e-3)
    ri = cat.layer_richardson(T, p2, 9_000.0 + dz, 12.0, 0.0, T, p1, 9_000.0, 10.0, 0.0)
    assert ri == pytest.approx(n2 / (2.0 / dz) ** 2, rel=1e-9)
    assert np.isinf(cat.richardson_number(1e-4, 0.0))


# -------------------------------------------------------------------------------------- icing
def test_schultz_politovich_windows():
    t = np.array([-25.0, -20.0, -19.9, -10.0, -1.0, 0.0, -10.0, np.nan])
    rh = np.array([90.0, 90.0, 90.0, 60.0, 70.0, 90.0, 50.0, 90.0])
    np.testing.assert_array_equal(icing.schultz_politovich(t, rh, 1), [0, 0, 1, 1, 1, 0, 0, 0])
    np.testing.assert_array_equal(icing.schultz_politovich(t, rh, 2), [0, 0, 0, 0, 0, 0, 0, 0])
    assert icing.schultz_politovich(-10.0, 66.0, 2)
    rng = np.random.default_rng(1)
    tt, rr = rng.uniform(-30, 5, 5000), rng.uniform(0, 100, 5000)
    c1, c2 = icing.schultz_politovich(tt, rr, 1), icing.schultz_politovich(tt, rr, 2)
    assert np.all(c1[c2])  # class 2 is a subset of class 1
    assert icing.SP92_VERIFIED_AGAINST_PRIMARY is False  # must be confirmed in T2 (see module docstring)


def test_membership_and_potential():
    m = icing.membership([-30, -20, -15, -10, 0, 5, np.nan], [-20, -10, 0], [0, 1, 0])
    np.testing.assert_allclose(m[:6], [0, 0, 0.5, 1, 0, 0])
    assert np.isnan(m[6])
    p = icing.icing_potential_tr(-10, 90, ([-20, -10, 0], [0, 1, 0]), ([50, 100], [0, 1]))
    assert p == pytest.approx(0.8)
    with pytest.raises(ValueError):
        icing.membership(0, [0, 0], [0, 1])
    with pytest.raises(ValueError):
        icing.membership(0, [0, 1], [0, 2])


# ---------------------------------------------------------------------------------- contrails
def test_schumann_1996_table3():
    # Schumann (1996) Table 2 (B747: 220 hPa, U = 42 %, eta = 0.308, kerosene) -> Table 3:
    # G = 1.49 Pa/K, T_LC = -50.6 degC, T_IC = -45.7 degC (paper uses Sonntag 1994 saturation pressures).
    G = sac.mixing_line_slope(22_000.0, 0.308)
    assert G == pytest.approx(1.49, abs=0.005)
    assert sac.t_lc(G, 0.42) - 273.15 == pytest.approx(-50.6, abs=0.15)
    assert sac.t_ic(G, 0.42) - 273.15 == pytest.approx(-45.7, abs=0.15)


def test_tangency_and_limits():
    G = np.array([0.5, 1.0, 1.5, 3.0, 10.0])
    tm = sac.t_lm(G)
    np.testing.assert_allclose(th.de_sat_liquid_dT(tm), G, rtol=1e-9)
    np.testing.assert_allclose(sac.t_lc(G, 1.0), tm, atol=1e-6)
    np.testing.assert_allclose(sac.t_lc(G, 0.0), tm - th.e_sat_liquid(tm) / G, atol=1e-6)
    np.testing.assert_allclose(th.de_sat_ice_dT(sac.t_im(G)), G, rtol=1e-9)


def test_schumann_fits():
    # eq. (31)/(32) fits: max error 0.056 K / 0.036 K against Sonntag-based exact values.  With MK05 the
    # liquid branch differs at the cold end (G < 0.5, T_LM < -53 degC), so the check starts at G = 0.5.
    G = np.geomspace(0.5, 22.9, 200)
    assert np.max(np.abs(sac.t_lm_approx(G) - sac.t_lm(G))) < 0.1
    G = np.geomspace(0.15, 22.9, 200)
    assert np.max(np.abs(sac.t_im_approx(G) - sac.t_im(G))) < 0.06


def test_threshold_monotonic():
    U = np.linspace(0.0, 1.0, 11)
    G = sac.mixing_line_slope(25_000.0, 0.3)
    assert np.all(np.diff(sac.t_lc(G, U)) > 0)  # moister air -> warmer threshold
    p = np.array([20_000.0, 25_000.0, 30_000.0])
    assert np.all(np.diff(sac.sac_threshold(p, 0.5, 0.3)) > 0)  # higher pressure -> steeper G -> warmer
    assert sac.sac_threshold(25_000.0, 0.5, 0.4) > sac.sac_threshold(25_000.0, 0.5, 0.3)  # efficient engines


def test_sac_and_persistence_flags():
    p, eta = 25_000.0, 0.3
    tc = sac.sac_threshold(p, 0.5, eta)
    assert sac.sac_forms(tc - 1.0, p, 0.5, eta) and not sac.sac_forms(tc + 1.0, p, 0.5, eta)
    np.testing.assert_array_equal(sac.issr([0.99, 1.0, 1.2, np.nan]), [False, True, True, False])
    T = 215.0
    assert sac.persistent_contrail(T, p, 1.1, eta)
    assert not sac.persistent_contrail(T, p, 0.9, eta)  # forms but sublimates
    assert not sac.persistent_contrail(250.0, p, 1.1, eta)  # too warm to form


def test_icsev_and_bracket_max():
    np.testing.assert_array_equal(icing.icsev_rank([0, 4, 1, 2, 3, 5]), [0, 1, 2, 3, 4, 4])
    assert np.isnan(icing.icsev_rank([7, np.nan])).all()
    lev = np.array([800.0, 700.0, 600.0, 500.0, 400.0, 300.0]) * 100
    vals = np.array([0.0, 2.0, 1.0, 0.0, 0.0, 0.0])
    out = icing.bracket_max(np.broadcast_to(vals, (4, 6)), lev, np.array([75_000.0, 65_000.0, 82_000.0, 30_000.0]))
    np.testing.assert_array_equal(out[:2], [2.0, 2.0])
    assert np.isnan(out[2])  # below 800 hPa: no ICIP/ICSEV in GEFS, no extrapolation
    assert out[3] == 0.0

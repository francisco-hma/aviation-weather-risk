"""Moist thermodynamics and the ICAO standard atmosphere.

Units: temperature in K, pressure in Pa, specific humidity in kg/kg, relative humidity as a fraction
(1.0 = saturation), heights in geopotential metres.  All functions accept scalars or numpy arrays.

Sources
-------
* Saturation vapour pressure: Murphy, D. M. and Koop, T. (2005), "Review of the vapour pressures of ice
  and supercooled water for atmospheric applications", Q. J. R. Meteorol. Soc. 131, 1539-1565,
  doi:10.1256/qj.04.94 -- eq. (7) over ice (valid T > 110 K) and eq. (10) over liquid water
  (valid 123 K < T < 332 K).  Coefficients cross-checked on 2026-12-01 against the implementation in
  pycontrails (``pycontrails/physics/thermo.py``, ``mk05_e_sat_liquid``) and H. Voemel's compilation of
  saturation-vapour-pressure formulations (CIRES, ``cires1.colorado.edu/~voemel/vp.html``).
* Dry-air gas constant: R_d = R* / M_d with R* = 8.314462618 J mol-1 K-1 (CODATA 2018) and
  M_d = 28.96546 g mol-1 (Picard et al. 2008, Metrologia 45, 149); epsilon = M_w / M_d with
  M_w = 18.015268 g mol-1 (IAPWS).  c_pd = 7/2 R_d (ideal diatomic gas).
* ICAO standard atmosphere: ICAO Doc 7488/3 (1993), *Manual of the ICAO Standard Atmosphere*:
  p0 = 101 325 Pa, T0 = 288.15 K, lapse rate 6.5 K/km to 11 km geopotential, isothermal 216.65 K from
  11 to 20 km, R = 287.05287 J kg-1 K-1, g0 = 9.80665 m s-2.  Pressure altitude is the ISA geopotential
  height; one foot is 0.3048 m exactly, so FL350 = 35 000 ft = 10 668 m.
"""
from __future__ import annotations

import numpy as np

# ------------------------------------------------------------------------------------------- constants
G0 = 9.80665  # standard gravity, m s-2 (ICAO Doc 7488; CGPM 1901)
R_STAR = 8.314462618  # molar gas constant, J mol-1 K-1 (CODATA 2018)
M_DRY = 28.96546e-3  # molar mass of dry air, kg mol-1 (Picard et al. 2008)
M_WATER = 18.015268e-3  # molar mass of water, kg mol-1 (IAPWS)
R_DRY = R_STAR / M_DRY  # 287.047 J kg-1 K-1
CP_DRY = 3.5 * R_DRY  # 1004.67 J kg-1 K-1
KAPPA = R_DRY / CP_DRY  # 2/7
EPSILON = M_WATER / M_DRY  # 0.62196
P_REF = 100_000.0  # reference pressure of potential temperature, Pa

# ICAO standard atmosphere (Doc 7488/3)
ISA_P0 = 101_325.0
ISA_T0 = 288.15
ISA_LAPSE = 0.0065  # K per geopotential metre, 0-11 km
ISA_R = 287.05287
ISA_H_TROP = 11_000.0
ISA_T_TROP = ISA_T0 - ISA_LAPSE * ISA_H_TROP  # 216.65 K
ISA_P_TROP = ISA_P0 * (ISA_T_TROP / ISA_T0) ** (G0 / (ISA_R * ISA_LAPSE))  # 22 632.06 Pa
ISA_H_TOP = 20_000.0  # top of the isothermal layer handled here
FT = 0.3048  # metres per foot (exact)


# ------------------------------------------------------------------------- saturation vapour pressure
def e_sat_ice(T):
    """Saturation vapour pressure over a plane ice surface, Pa.

    Murphy and Koop (2005), eq. (7)::

        ln e_i = 9.550426 - 5723.265 / T + 3.53068 ln T - 0.00728332 T        (T > 110 K)
    """
    T = np.asarray(T, dtype="float64")
    return np.exp(9.550426 - 5723.265 / T + 3.53068 * np.log(T) - 0.00728332 * T)


def e_sat_liquid(T):
    """Saturation vapour pressure over plane liquid (also supercooled) water, Pa.

    Murphy and Koop (2005), eq. (10)::

        ln e_w = 54.842763 - 6763.22 / T - 4.210 ln T + 0.000367 T
                 + tanh(0.0415 (T - 218.8)) (53.878 - 1331.22 / T - 9.44523 ln T + 0.014025 T)

    valid for 123 K < T < 332 K.
    """
    T = np.asarray(T, dtype="float64")
    return np.exp(_ln_ew(T))


def _ln_ew(T):
    a = 54.842763 - 6763.22 / T - 4.210 * np.log(T) + 0.000367 * T
    b = 53.878 - 1331.22 / T - 9.44523 * np.log(T) + 0.014025 * T
    return a + np.tanh(0.0415 * (T - 218.8)) * b


def de_sat_liquid_dT(T):
    """Analytic temperature derivative of :func:`e_sat_liquid`, Pa K-1."""
    T = np.asarray(T, dtype="float64")
    th = np.tanh(0.0415 * (T - 218.8))
    da = 6763.22 / T**2 - 4.210 / T + 0.000367
    b = 53.878 - 1331.22 / T - 9.44523 * np.log(T) + 0.014025 * T
    db = 1331.22 / T**2 - 9.44523 / T + 0.014025
    dln = da + 0.0415 * (1.0 - th**2) * b + th * db
    return e_sat_liquid(T) * dln


def de_sat_ice_dT(T):
    """Analytic temperature derivative of :func:`e_sat_ice`, Pa K-1."""
    T = np.asarray(T, dtype="float64")
    return e_sat_ice(T) * (5723.265 / T**2 + 3.53068 / T - 0.00728332)


# ------------------------------------------------------------------------------- humidity conversions
def vapour_pressure_from_q(q, p):
    """Water-vapour partial pressure (Pa) from specific humidity q (kg/kg) and pressure p (Pa).

    e = q p / (epsilon + (1 - epsilon) q)   (definition of q for an ideal-gas mixture).
    """
    q = np.asarray(q, dtype="float64")
    return q * np.asarray(p, dtype="float64") / (EPSILON + (1.0 - EPSILON) * q)


def q_from_vapour_pressure(e, p):
    """Inverse of :func:`vapour_pressure_from_q`: q = epsilon e / (p - (1 - epsilon) e)."""
    e = np.asarray(e, dtype="float64")
    return EPSILON * e / (np.asarray(p, dtype="float64") - (1.0 - EPSILON) * e)


def rh_ice_from_q(T, q, p):
    """Relative humidity with respect to ice (fraction) from T (K), q (kg/kg), p (Pa): e / e_i(T)."""
    return vapour_pressure_from_q(q, p) / e_sat_ice(T)


def rh_liquid_from_q(T, q, p):
    """Relative humidity with respect to liquid water (fraction) from T, q, p: e / e_w(T)."""
    return vapour_pressure_from_q(q, p) / e_sat_liquid(T)


def rh_ice_from_rh_liquid(T, rh_liquid):
    """Convert RH over liquid water to RH over ice at the same vapour pressure: RHi = RHw e_w / e_i."""
    return np.asarray(rh_liquid, dtype="float64") * e_sat_liquid(T) / e_sat_ice(T)


def rh_liquid_from_rh_ice(T, rh_ice):
    """Inverse of :func:`rh_ice_from_rh_liquid`."""
    return np.asarray(rh_ice, dtype="float64") * e_sat_ice(T) / e_sat_liquid(T)


def potential_temperature(T, p):
    """theta = T (p_ref / p)^kappa with p_ref = 1000 hPa and kappa = R_d / c_pd (Poisson's equation)."""
    return np.asarray(T, dtype="float64") * (P_REF / np.asarray(p, dtype="float64")) ** KAPPA


# ----------------------------------------------------------------------------------- ICAO atmosphere
def isa_pressure(h):
    """ISA pressure (Pa) at geopotential height h (m), valid -1 km .. 20 km; NaN outside."""
    h = np.asarray(h, dtype="float64")
    tropo = ISA_P0 * (1.0 - ISA_LAPSE * h / ISA_T0) ** (G0 / (ISA_R * ISA_LAPSE))
    strato = ISA_P_TROP * np.exp(-G0 * (h - ISA_H_TROP) / (ISA_R * ISA_T_TROP))
    out = np.where(h <= ISA_H_TROP, tropo, strato)
    return np.where((h >= -1000.0) & (h <= ISA_H_TOP), out, np.nan)


def isa_height(p):
    """Inverse of :func:`isa_pressure`: ISA geopotential height (m) of pressure p (Pa)."""
    p = np.asarray(p, dtype="float64")
    tropo = ISA_T0 / ISA_LAPSE * (1.0 - (p / ISA_P0) ** (ISA_R * ISA_LAPSE / G0))
    strato = ISA_H_TROP - ISA_R * ISA_T_TROP / G0 * np.log(p / ISA_P_TROP)
    out = np.where(p >= ISA_P_TROP, tropo, strato)
    return np.where((out >= -1000.0) & (out <= ISA_H_TOP), out, np.nan)


def isa_temperature(h):
    """ISA temperature (K) at geopotential height h (m), -1 km .. 20 km."""
    h = np.asarray(h, dtype="float64")
    out = np.where(h <= ISA_H_TROP, ISA_T0 - ISA_LAPSE * h, ISA_T_TROP)
    return np.where((h >= -1000.0) & (h <= ISA_H_TOP), out, np.nan)


def flight_level_to_pressure(fl):
    """Pressure (Pa) of a flight level (hundreds of feet of pressure altitude), e.g. 350 -> FL350."""
    return isa_pressure(np.asarray(fl, dtype="float64") * 100.0 * FT)


def pressure_to_flight_level(p):
    """Flight level (hundreds of feet, not rounded) of pressure p (Pa)."""
    return isa_height(p) / FT / 100.0


# ------------------------------------------------------------------------------ vertical interpolation
def interp_log_pressure(values, levels_pa, p_target):
    """Linear interpolation in ln p of a profile given on pressure levels.

    ``values`` has the level axis **last** (shape ``(..., n_levels)``); ``levels_pa`` is 1-D (any order);
    ``p_target`` broadcasts against ``values[..., 0]``.  Targets outside the level range give NaN
    (no extrapolation).  NaN in a bracketing level gives NaN.
    """
    values = np.asarray(values, dtype="float64")
    lev = np.asarray(levels_pa, dtype="float64")
    order = np.argsort(lev)
    lev, values = lev[order], values[..., order]
    x = np.log(lev)
    xt = np.log(np.asarray(p_target, dtype="float64"))
    xt, values = np.broadcast_arrays(xt[..., None], values)
    xt = xt[..., 0]
    k = np.clip(np.searchsorted(x, xt, side="right") - 1, 0, len(x) - 2)
    x0, x1 = x[k], x[k + 1]
    v0 = np.take_along_axis(values, k[..., None], axis=-1)[..., 0]
    v1 = np.take_along_axis(values, (k + 1)[..., None], axis=-1)[..., 0]
    w = (xt - x0) / (x1 - x0)
    out = v0 + w * (v1 - v0)
    return np.where((xt >= x[0]) & (xt <= x[-1]), out, np.nan)

"""Schmidt-Appleman criterion for contrail formation and ice-supersaturation flags (phase 6).

Units: temperature K, pressure Pa, relative humidity as a fraction (1.0 = saturation).

Source: Schumann, U. (1996), "On conditions for contrail formation from aircraft exhausts",
*Meteorologische Zeitschrift* 5, 4-23, doi:10.1127/metz/5/1996/4 (open access; read 2026-12-01):

* eq. (8): slope of the isobaric mixing line in the (T, e) diagram
  ``G = EI_H2O c_p p / (epsilon Q (1 - eta))`` with eta the overall propulsion efficiency;
* eq. (10): T_LM is where the mixing line is tangent to liquid saturation, ``de_L/dT (T_LM) = G``;
* eq. (11): threshold temperature for ambient relative humidity U (over **liquid** water),
  ``T_LC = T_LM - [e_L(T_LM) - U e_L(T_LC)] / G``; contrails form when T_ambient < T_LC;
* eq. (12): ``T_IC = T_IM - [e_I(T_IM) - U e_L(T_IC)] / G`` (ice-saturation analogue);
* eq. (31) / (32): explicit fits of T_LM and T_IM (degC, G in Pa/K) with maximum errors of 0.056 K
  (0.24 <= G < 23 Pa/K) and 0.036 K (0.15 <= G < 23 Pa/K);
* Table 1 (kerosene): EI_H2O = 1.25 kg/kg, Q = 43 MJ/kg; text: c_p = 1004 J kg-1 K-1, epsilon = 0.622.

The paper uses Sonntag (1994) saturation pressures; this module uses Murphy and Koop (2005)
(:mod:`awr.physics.thermo`).  The test suite reproduces Schumann's Table 3 (G = 1.49 Pa/K,
T_LC = -50.6 degC, T_IC = -45.7 degC for the B747 case of his Table 2) within 0.15 K.

Persistence: a contrail can persist where the ambient air is supersaturated with respect to ice
(RHi >= 1, Schumann 1996 sect. 3).  ``ISSR_THRESHOLD = 1.0`` follows that definition; the phase-6
sensitivity thresholds (0.90/0.95/1.05) are design choices of the plan.
"""
from __future__ import annotations

import numpy as np

from awr.physics.thermo import de_sat_ice_dT, de_sat_liquid_dT, e_sat_ice, e_sat_liquid

# Schumann (1996), Table 1 and section 3.
EI_H2O_KEROSENE = 1.25  # kg water per kg fuel
Q_KEROSENE = 43.0e6  # J per kg fuel (lower heating value)
CP_SAC = 1004.0  # J kg-1 K-1
EPSILON_SAC = 0.622
ISSR_THRESHOLD = 1.0


def mixing_line_slope(p, eta, ei_h2o: float = EI_H2O_KEROSENE, q_fuel: float = Q_KEROSENE,
                      cp: float = CP_SAC, eps: float = EPSILON_SAC):
    """G (Pa K-1), Schumann (1996) eq. (8)."""
    eta = np.asarray(eta, dtype="float64")
    return ei_h2o * cp * np.asarray(p, dtype="float64") / (eps * q_fuel * (1.0 - eta))


def t_lm_approx(G):
    """Schumann (1996) eq. (31): T_LM (K) from G (Pa/K); fit valid for 0.24 <= G < 23."""
    x = np.log(np.asarray(G, dtype="float64") - 0.053)
    return 273.15 - 46.46 + 9.43 * x + 0.720 * x**2


def t_im_approx(G):
    """Schumann (1996) eq. (32): T_IM (K) from G (Pa/K); fit valid for 0.15 <= G < 23."""
    x = np.log(np.asarray(G, dtype="float64") - 0.02)
    return 273.15 - 43.36 + 9.08 * x + 0.49 * x**2


def _bisect(f, lo, hi, n: int = 60):
    """Vectorised bisection for an increasing f with f(lo) <= 0 <= f(hi); NaN where not bracketed."""
    lo, hi = np.broadcast_arrays(np.asarray(lo, dtype="float64"), np.asarray(hi, dtype="float64"))
    lo, hi = lo.copy(), hi.copy()
    ok = (f(lo) <= 0) & (f(hi) >= 0)
    for _ in range(n):
        mid = 0.5 * (lo + hi)
        neg = f(mid) <= 0
        lo = np.where(neg, mid, lo)
        hi = np.where(neg, hi, mid)
    return np.where(ok, 0.5 * (lo + hi), np.nan)


def t_lm(G):
    """Exact T_LM (K): solves de_L/dT (T) = G (eq. 10) by bisection on [150 K, 300 K]."""
    G = np.asarray(G, dtype="float64")
    return _bisect(lambda T: de_sat_liquid_dT(T) - G, np.full_like(G, 150.0), np.full_like(G, 300.0))


def t_im(G):
    """Exact T_IM (K): solves de_I/dT (T) = G by bisection on [150 K, 273.16 K]."""
    G = np.asarray(G, dtype="float64")
    return _bisect(lambda T: de_sat_ice_dT(T) - G, np.full_like(G, 150.0), np.full_like(G, 273.16))


def t_lc(G, rh_liquid):
    """Threshold temperature T_LC (K) for ambient relative humidity over liquid water U (fraction).

    Solves eq. (11).  U is clipped to [0, 1] (U = 1 gives T_LM).  For T < T_LM the residual
    T - T_LM + [e_L(T_LM) - U e_L(T)] / G is strictly increasing (since e_L'(T) < G there), and it is
    <= 0 at the explicit U = 0 solution and >= 0 at T_LM, so bisection on that bracket is exact.
    """
    G = np.asarray(G, dtype="float64")
    U = np.clip(np.asarray(rh_liquid, dtype="float64"), 0.0, 1.0)
    G, U = np.broadcast_arrays(G, U)
    tm = t_lm(G)
    em = e_sat_liquid(tm)
    lo = tm - em / G - 1e-9
    return _bisect(lambda T: T - tm + (em - U * e_sat_liquid(T)) / G, lo, tm)


def t_ic(G, rh_liquid):
    """Threshold temperature T_IC (K) for ice saturation in the plume (eq. 12); NaN if not bracketed."""
    G = np.asarray(G, dtype="float64")
    U = np.clip(np.asarray(rh_liquid, dtype="float64"), 0.0, 1.0)
    G, U = np.broadcast_arrays(G, U)
    tm = t_im(G)
    em = e_sat_ice(tm)
    lo = tm - em / G - 1e-9
    return _bisect(lambda T: T - tm + (em - U * e_sat_liquid(T)) / G, lo, tm)


def sac_threshold(p, rh_liquid, eta, **fuel):
    """T_LC (K) at pressure p (Pa), ambient RH over liquid water (fraction) and propulsion efficiency eta."""
    return t_lc(mixing_line_slope(p, eta, **fuel), rh_liquid)


def sac_forms(t, p, rh_liquid, eta, **fuel):
    """Schmidt-Appleman criterion: True where the ambient temperature t (K) is below T_LC."""
    tc = sac_threshold(p, rh_liquid, eta, **fuel)
    with np.errstate(invalid="ignore"):
        return np.asarray(t, dtype="float64") < tc


def issr(rh_ice, threshold: float = ISSR_THRESHOLD):
    """Ice-supersaturated region flag: RHi >= threshold (NaN -> False)."""
    with np.errstate(invalid="ignore"):
        return np.asarray(rh_ice, dtype="float64") >= threshold


def persistent_contrail(t, p, rh_ice, eta, threshold: float = ISSR_THRESHOLD, **fuel):
    """Persistent-contrail potential: SAC satisfied and RHi >= threshold at the same point.

    RHi is converted to RH over liquid water for the SAC (U in Schumann 1996 is over liquid water).
    """
    from awr.physics.thermo import rh_liquid_from_rh_ice

    rhw = rh_liquid_from_rh_ice(t, rh_ice)
    return sac_forms(t, p, rhw, eta, **fuel) & issr(rh_ice, threshold)

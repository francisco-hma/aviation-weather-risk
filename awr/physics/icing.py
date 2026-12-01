"""Temperature / relative-humidity icing algorithms (phase 4, reference level D).

Inputs: temperature in degC, relative humidity in percent (the GEFS ``RH`` convention), any array shape.

Sources
-------
* Schultz, P. and Politovich, M. K. (1992), "Toward the improvement of aircraft-icing forecasts for the
  continental United States", *Weather and Forecasting* 7, 491-500.  Two threat classes from model
  temperature and relative humidity, as summarised by Rodrigues (2022, see ``SP92_SOURCE``), p. 7::

      class 1 ("icing likely")   -20 degC < T < 0 degC   and RH > 50 %
      class 2 (more restrictive) -15 degC < T < -2 degC  and RH > 65 %

  **Secondary source.** The primary paper (AMS) could not be fetched on 2026-12-01 (HTTP 403); the
  thresholds come from the MSc thesis cited in ``SP92_SOURCE``, which quotes the paper.  Task T2 of the
  phase-4 plan must confirm them against the paper before the protocol is frozen
  (``SP92_VERIFIED_AGAINST_PRIMARY = False``).
* Fuzzy-logic icing potential in the style of FIP / CIP (McDonough et al. 2004; Bernstein et al. 2005,
  *J. Appl. Meteor.* 44, 969-986): a product of piecewise-linear membership functions of T and RH.  The
  membership knots are **not** given here: they must be read from the papers in T2 and passed explicitly
  (no defaults, so nothing unsourced can be used by accident).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

SP92_SOURCE = (
    "Rodrigues, L. A. G. (2022), 'Inferring aircraft icing from numerical weather prediction (NWP) model "
    "outputs', MSc thesis, Instituto Superior Tecnico, Lisbon (supervised by M. Belo-Pereira), sect. 2.1, p. 7, "
    "https://fenix.tecnico.ulisboa.pt/downloadFile/563345090421237/Dissertacao_86652.pdf (read 2026-12-01)"
)
SP92_VERIFIED_AGAINST_PRIMARY = False


@dataclass(frozen=True)
class TRWindow:
    """Icing when t_min < T < t_max (degC) and RH > rh_min (%), all strict as in the source."""

    t_min: float
    t_max: float
    rh_min: float
    source: str


SCHULTZ_POLITOVICH = {
    1: TRWindow(-20.0, 0.0, 50.0, SP92_SOURCE),
    2: TRWindow(-15.0, -2.0, 65.0, SP92_SOURCE),
}


def tr_window(t_c, rh_pct, window: TRWindow):
    """Boolean icing flag of a temperature / RH window; NaN inputs give False."""
    t = np.asarray(t_c, dtype="float64")
    rh = np.asarray(rh_pct, dtype="float64")
    with np.errstate(invalid="ignore"):
        return (t > window.t_min) & (t < window.t_max) & (rh > window.rh_min)


def schultz_politovich(t_c, rh_pct, threat_class: int = 1):
    """Schultz and Politovich (1992) icing flag, class 1 or 2 (see module docstring for the source)."""
    return tr_window(t_c, rh_pct, SCHULTZ_POLITOVICH[threat_class])


def membership(x, knots_x, knots_y):
    """Piecewise-linear membership function through (knots_x, knots_y), constant beyond the end knots.

    ``knots_x`` must be strictly increasing and ``knots_y`` in [0, 1].  NaN input gives NaN.
    """
    kx = np.asarray(knots_x, dtype="float64")
    ky = np.asarray(knots_y, dtype="float64")
    if kx.ndim != 1 or kx.shape != ky.shape or kx.size < 2:
        raise ValueError("knots_x and knots_y must be 1-D of equal length >= 2")
    if not np.all(np.diff(kx) > 0):
        raise ValueError("knots_x must be strictly increasing")
    if np.any((ky < 0) | (ky > 1)):
        raise ValueError("knots_y must lie in [0, 1]")
    x = np.asarray(x, dtype="float64")
    return np.where(np.isnan(x), np.nan, np.interp(x, kx, ky))


def icing_potential_tr(t_c, rh_pct, t_knots, rh_knots):
    """Simplified FIP-like potential in [0, 1]: M_T(T) x M_RH(RH).

    ``t_knots`` / ``rh_knots`` are ``(knots_x, knots_y)`` pairs taken from a cited paper (T2).
    """
    return membership(t_c, *t_knots) * membership(rh_pct, *rh_knots)


# --------------------------------------------------------------------------- GEFS native icing fields
# ICSEV values decoded from GEFS (2024-10-01, 500 and 800 hPa): {0, 1, 2, 4, 5}.  They match the code
# figures of NCEP GRIB2 Code Table 4.207 "Icing" (https://www.nco.ncep.noaa.gov/pmb/docs/grib2/grib2_doc/
# grib2_table4-207.shtml, read 2026-12-01); NCEP Table 4.2-0-19 lists ICSEV (parameter 234) as "non-dim"
# without naming its code table, so the mapping below is the evident one, not a documented one.
ICSEV_CODES = {0: "None", 1: "Light", 2: "Moderate", 3: "Severe", 4: "Trace", 5: "Heavy"}
# Ordinal rank used to compare codes (design choice of this project: Trace below Light; Severe and Heavy
# both above Moderate and tied).  Unknown codes -> NaN.
ICSEV_RANK = {0: 0, 4: 1, 1: 2, 2: 3, 3: 4, 5: 4}


def icsev_rank(codes):
    """Map ICSEV code figures to the ordinal :data:`ICSEV_RANK` (float, NaN for NaN/unknown codes)."""
    c = np.asarray(codes, dtype="float64")
    out = np.full(c.shape, np.nan)
    for code, rank in ICSEV_RANK.items():
        out[c == code] = rank
    return out


def bracket_max(values, levels_pa, p_target):
    """Categorical analogue of interpolation: max of the two levels that bracket ``p_target``.

    ``values`` has the level axis last; outside the level range -> NaN (no extrapolation), so ICSEV / ICIP
    are undefined below 800 hPa in GEFS (they exist only 800-300 hPa).  A target exactly on a level uses the
    bracketing pair that contains it (the max still includes that level).
    """
    values = np.asarray(values, dtype="float64")
    lev = np.asarray(levels_pa, dtype="float64")
    order = np.argsort(lev)
    lev, values = lev[order], values[..., order]
    pt = np.asarray(p_target, dtype="float64")
    pt, values = np.broadcast_arrays(pt[..., None], values)
    pt = pt[..., 0]
    k = np.clip(np.searchsorted(lev, pt, side="right") - 1, 0, len(lev) - 2)
    v0 = np.take_along_axis(values, k[..., None], axis=-1)[..., 0]
    v1 = np.take_along_axis(values, (k + 1)[..., None], axis=-1)[..., 0]
    out = np.fmax(v0, v1)
    out = np.where(np.isnan(v0) | np.isnan(v1), np.nan, out)
    return np.where((pt >= lev[0]) & (pt <= lev[-1]), out, np.nan)

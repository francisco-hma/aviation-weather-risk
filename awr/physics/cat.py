"""Clear-air-turbulence (CAT) diagnostics computed between two pressure levels.

Inputs are values at an upper and a lower level of a layer (any array shape, broadcast); heights are
geopotential heights in geopotential metres (``HGT`` of GEFS).  No thresholds are defined here: the
phase-5 protocol fixes them on development data.

Sources
-------
* Ellrod, G. P. and Knapp, D. I. (1992), "An objective clear-air turbulence forecasting technique:
  verification and operational use", *Weather and Forecasting* 7, 150-165::

      VWS = |V_upper - V_lower| / dz                    (vertical wind shear, s-1)
      DEF = sqrt(DST^2 + DSH^2)                         (total deformation, s-1)
      CVG = -(du/dx + dv/dy)                            (convergence, s-1)
      TI1 = VWS x DEF          TI2 = VWS x (DEF + CVG)  (s-2; usually quoted x 1e7)

  DEF and CVG of the layer are the mean of the two bounding levels (the layer-mean convention of
  operational implementations; it is a choice made here and is recorded in ``ELLROD_LAYER_MEAN``).
* Gradient Richardson number Ri = N^2 / S^2 with N^2 = (g / theta) d(theta)/dz and S = |dV/dz|
  (standard definition, e.g. Holton and Hakim 2013, *An Introduction to Dynamic Meteorology*, 5th ed.).
  Finite-difference (bulk) form over the layer: N^2 = g (theta_u - theta_l) / (theta_mean dz).

Using geopotential instead of geometric height: N^2 = (g^2 / g0) (1/theta) d theta / dZ, and at 12 km
g^2/g0 differs from g0 by under 1 %; the module uses g0 (documented approximation).
"""
from __future__ import annotations

import numpy as np

from awr.physics.kinematics import total_deformation
from awr.physics.thermo import G0, potential_temperature

ELLROD_LAYER_MEAN = True


def vertical_wind_shear(u_up, v_up, z_up, u_lo, v_lo, z_lo):
    """|V_up - V_lo| / (z_up - z_lo), s-1.  NaN when the layer has zero or negative thickness."""
    dz = np.asarray(z_up, dtype="float64") - np.asarray(z_lo, dtype="float64")
    dv = np.hypot(np.asarray(u_up, dtype="float64") - u_lo, np.asarray(v_up, dtype="float64") - v_lo)
    return np.where(dz > 0, dv / np.where(dz > 0, dz, np.nan), np.nan)


def brunt_vaisala_squared(t_up, p_up, z_up, t_lo, p_lo, z_lo):
    """Bulk N^2 of the layer (s-2) from temperature (K), pressure (Pa) and height (gpm) at its bounds."""
    th_u = potential_temperature(t_up, p_up)
    th_l = potential_temperature(t_lo, p_lo)
    dz = np.asarray(z_up, dtype="float64") - np.asarray(z_lo, dtype="float64")
    dz = np.where(dz > 0, dz, np.nan)
    return G0 * (th_u - th_l) / (0.5 * (th_u + th_l) * dz)


def richardson_number(n2, shear):
    """Ri = N^2 / S^2.  ``shear`` is the vertical wind shear magnitude (s-1); S = 0 gives +-inf/NaN."""
    s2 = np.asarray(shear, dtype="float64") ** 2
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.asarray(n2, dtype="float64") / s2


def layer_richardson(t_up, p_up, z_up, u_up, v_up, t_lo, p_lo, z_lo, u_lo, v_lo):
    """Bulk Richardson number of the layer between two pressure levels."""
    n2 = brunt_vaisala_squared(t_up, p_up, z_up, t_lo, p_lo, z_lo)
    return richardson_number(n2, vertical_wind_shear(u_up, v_up, z_up, u_lo, v_lo, z_lo))


def ellrod_ti1(vws, deformation):
    """Ellrod TI1 = VWS x DEF (s-2)."""
    return np.asarray(vws, dtype="float64") * np.asarray(deformation, dtype="float64")


def ellrod_ti2(vws, deformation, divergence):
    """Ellrod TI2 = VWS x (DEF + CVG), CVG = -divergence (s-2)."""
    return np.asarray(vws, dtype="float64") * (np.asarray(deformation, dtype="float64") - np.asarray(divergence))


def layer_ellrod(
    u_up, v_up, z_up, dst_up, dsh_up, div_up,
    u_lo, v_lo, z_lo, dst_lo, dsh_lo, div_lo,
):
    """(TI1, TI2) of a layer from the winds, heights and kinematics at its two bounding levels.

    DEF and divergence are averaged over the two levels (``ELLROD_LAYER_MEAN``).
    """
    vws = vertical_wind_shear(u_up, v_up, z_up, u_lo, v_lo, z_lo)
    deform = 0.5 * (total_deformation(dst_up, dsh_up) + total_deformation(dst_lo, dsh_lo))
    div = 0.5 * (np.asarray(div_up, dtype="float64") + div_lo)
    return ellrod_ti1(vws, deform), ellrod_ti2(vws, deform, div)

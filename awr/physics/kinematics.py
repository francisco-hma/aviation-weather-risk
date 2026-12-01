"""Horizontal derivatives on a regular latitude-longitude grid of the sphere.

Conventions: fields are 2-D arrays ``(..., n_lat, n_lon)`` on 1-D coordinate vectors ``lat`` and ``lon`` in
degrees (any monotonic order); ``x`` is eastward, ``y`` northward, distances in metres.  Centred finite
differences in the interior (``numpy.gradient``, second order on uniform spacing); one-sided at
non-periodic edges.  A longitude axis spanning the full circle is treated as periodic.  Rows at
|lat| = 90 deg are NaN (the metric factor 1/cos(lat) is undefined there).

The velocity-gradient tensor includes the spherical metric terms, so the four components combine
directly into the usual kinematic quantities (e.g. Holton and Hakim 2013, *An Introduction to Dynamic
Meteorology*, 5th ed., appendix C; Bluestein 1992, *Synoptic-Dynamic Meteorology in Midlatitudes*,
vol. I, sect. 1.3)::

    du/dx = 1/(a cos phi) du/dlambda - v tan(phi)/a        dv/dx = 1/(a cos phi) dv/dlambda + u tan(phi)/a
    du/dy = 1/a du/dphi                                      dv/dy = 1/a dv/dphi

    divergence     D   = du/dx + dv/dy   = 1/(a cos phi) [du/dlambda + d(v cos phi)/dphi]
    vorticity      zeta = dv/dx - du/dy  = 1/(a cos phi) [dv/dlambda - d(u cos phi)/dphi]
    stretching     DST = du/dx - dv/dy
    shearing       DSH = dv/dx + du/dy
    total deformation DEF = sqrt(DST^2 + DSH^2)

With these metric terms a solid-body rotation (u = U cos phi, v = 0) has zero divergence and zero
deformation and vorticity 2 U sin(phi) / a, which the tests check.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

# Mean radius of the Earth, R1 of the Geodetic Reference System 1980 (Moritz 2000, J. Geodesy 74, 128).
EARTH_RADIUS = 6_371_008.7714
# Angular velocity of the Earth, rad s-1 (GRS80, Moritz 2000).
OMEGA = 7.292115e-5


def _is_periodic(lon_deg: np.ndarray) -> bool:
    lon = np.asarray(lon_deg, dtype="float64")
    if lon.size < 3:
        return False
    step = abs(lon[1] - lon[0])
    return bool(np.isclose(abs(lon[-1] - lon[0]) + step, 360.0, atol=1e-6 * 360.0))


def partial_lambda(f, lon_deg):
    """d f / d lambda (per radian of longitude) along the last axis."""
    f = np.asarray(f, dtype="float64")
    lam = np.deg2rad(np.asarray(lon_deg, dtype="float64"))
    if _is_periodic(lon_deg):
        step = lam[1] - lam[0]
        return (np.roll(f, -1, axis=-1) - np.roll(f, 1, axis=-1)) / (2.0 * step)
    return np.gradient(f, lam, axis=-1)


def partial_phi(f, lat_deg):
    """d f / d phi (per radian of latitude) along the second-to-last axis."""
    f = np.asarray(f, dtype="float64")
    return np.gradient(f, np.deg2rad(np.asarray(lat_deg, dtype="float64")), axis=-2)


def _metric(lat_deg, radius):
    phi = np.deg2rad(np.asarray(lat_deg, dtype="float64"))[:, None]
    cos = np.cos(phi)
    polar = np.isclose(np.abs(phi), np.pi / 2)
    cos = np.where(polar, np.nan, cos)
    return cos, np.where(polar, np.nan, np.tan(phi)), radius


def horizontal_gradient(f, lat_deg, lon_deg, radius: float = EARTH_RADIUS):
    """(df/dx, df/dy) of a scalar field, units of f per metre."""
    cos, _, a = _metric(lat_deg, radius)
    return partial_lambda(f, lon_deg) / (a * cos), partial_phi(f, lat_deg) / a


@dataclass(frozen=True)
class VelocityGradient:
    """Covariant velocity-gradient tensor (s-1), metric terms included (see module docstring)."""

    dudx: np.ndarray
    dudy: np.ndarray
    dvdx: np.ndarray
    dvdy: np.ndarray

    @property
    def divergence(self):
        return self.dudx + self.dvdy

    @property
    def vorticity(self):
        """Relative vorticity zeta (s-1)."""
        return self.dvdx - self.dudy

    @property
    def stretching_deformation(self):
        return self.dudx - self.dvdy

    @property
    def shearing_deformation(self):
        return self.dvdx + self.dudy

    @property
    def total_deformation(self):
        return total_deformation(self.stretching_deformation, self.shearing_deformation)


def velocity_gradient(u, v, lat_deg, lon_deg, radius: float = EARTH_RADIUS) -> VelocityGradient:
    """Velocity-gradient tensor of the horizontal wind (u, v) in m/s on a lat-lon grid."""
    u = np.asarray(u, dtype="float64")
    v = np.asarray(v, dtype="float64")
    cos, tan, a = _metric(lat_deg, radius)
    du_l, dv_l = partial_lambda(u, lon_deg), partial_lambda(v, lon_deg)
    du_p, dv_p = partial_phi(u, lat_deg), partial_phi(v, lat_deg)
    return VelocityGradient(
        dudx=du_l / (a * cos) - v * tan / a,
        dudy=du_p / a,
        dvdx=dv_l / (a * cos) + u * tan / a,
        dvdy=dv_p / a,
    )


def divergence(dudx, dvdy):
    return np.asarray(dudx) + np.asarray(dvdy)


def vorticity(dvdx, dudy):
    return np.asarray(dvdx) - np.asarray(dudy)


def stretching_deformation(dudx, dvdy):
    return np.asarray(dudx) - np.asarray(dvdy)


def shearing_deformation(dvdx, dudy):
    return np.asarray(dvdx) + np.asarray(dudy)


def total_deformation(dst, dsh):
    """DEF = sqrt(DST^2 + DSH^2) (s-1)."""
    return np.hypot(np.asarray(dst, dtype="float64"), np.asarray(dsh, dtype="float64"))


def coriolis_parameter(lat_deg):
    """f = 2 Omega sin(phi), s-1."""
    return 2.0 * OMEGA * np.sin(np.deg2rad(np.asarray(lat_deg, dtype="float64")))

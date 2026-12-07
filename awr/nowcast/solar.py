"""The one solar elevation of phase 8 (protocol section 7, E8-3).

NOAA solar-position equations: fractional year, declination and equation of time (Spencer series), true solar time
from longitude, geometric elevation of the centre of the sun, without atmospheric refraction.  Night = elevation < 0°.
The same function serves level 2 of P (at t0), S4 (at t_k) and the calendar features (at t0 and t_k).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from awr.config import SITES


def airport_point(icao: str) -> tuple[float, float]:
    """Frozen (latitude, longitude) of the airport: ``awr.config.SITES`` for LEMD and LEMG, else the AIP ARP."""
    if icao in SITES:
        return SITES[icao]
    from awr.g0_audit import aip_arp

    return aip_arp(icao)


def noleap_doy(times) -> np.ndarray:
    """Day of year on a 365-day calendar: 29 February counts as 28 February."""
    t = pd.DatetimeIndex(times)
    doy = t.day_of_year.to_numpy()
    return doy - (t.is_leap_year & (doy >= 60)).astype(int)


def solar_position(lat: float, lon: float, times) -> tuple[np.ndarray, np.ndarray]:
    """``(apparent solar hour, geometric solar elevation in degrees)`` at the UTC instants ``times``."""
    times = pd.DatetimeIndex(pd.to_datetime(times, utc=True))
    utc_hour = np.asarray(times.hour + times.minute / 60 + times.second / 3600, float)
    days = np.where(times.is_leap_year, 366, 365)
    gamma = np.asarray(2 * np.pi / days * (times.day_of_year - 1 + (utc_hour - 12) / 24), float)
    equation = 229.18 * (0.000075 + 0.001868 * np.cos(gamma) - 0.032077 * np.sin(gamma)
                         - 0.014615 * np.cos(2 * gamma) - 0.040849 * np.sin(2 * gamma))  # minutes
    declination = (0.006918 - 0.399912 * np.cos(gamma) + 0.070257 * np.sin(gamma) - 0.006758 * np.cos(2 * gamma)
                   + 0.000907 * np.sin(2 * gamma) - 0.002697 * np.cos(3 * gamma) + 0.00148 * np.sin(3 * gamma))
    solar_hour = (utc_hour + lon / 15 + equation / 60) % 24
    phi, angle = np.radians(lat), np.radians(15 * (solar_hour - 12))
    sine = np.sin(phi) * np.sin(declination) + np.cos(phi) * np.cos(declination) * np.cos(angle)
    return solar_hour, np.degrees(np.arcsin(np.clip(sine, -1, 1)))


def solar_elevation(lat: float, lon: float, times) -> np.ndarray:
    """Geometric elevation (degrees) of the centre of the sun, without refraction."""
    return solar_position(lat, lon, times)[1]


def is_night(icao: str, times) -> np.ndarray:
    """True where the solar elevation at the airport is below 0°."""
    return solar_elevation(*airport_point(icao), times) < 0

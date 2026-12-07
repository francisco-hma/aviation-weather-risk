"""Per-issue features of the base table (plan 5.3), the same code in the archive and live.

Every input is selected by :class:`awr.nowcast.asof.AsofReader`; nothing here decides what was available.  One
emission (airport, t0) gives one row.  What depends on the lead (solar elevation at t_k, daily logit at t_k) is
one column per lead.

Conventions fixed here (†):
* local solar hour is the apparent solar time (longitude and equation of time) at t0; the day of year is the
  UTC date of t0 without leap day (as in the references);
* solar position by the NOAA / Spencer series, geometric elevation without refraction, at the airport
  reference point;
* METAR "changes over h hours": last report minus the last report at least h hours older, within 6 h;
* crosswind and tailwind columns follow the order of the bearings of the effective event; an airport with
  fewer than four leaves the rest absent;
* satellite trends exist for the five numeric features, not for the class ``clm_px``.

Satellite interface (computed by ``sat_features``, outside this module): a :class:`SatelliteSource`.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

import numpy as np
import pandas as pd

from awr.crosswind_spain import report_indicator
from awr.custody import PHASE7_AIRPORTS
from awr.nowcast.asof import AsofReader, DailyRun, Inputs, MetarVersion, SatellitePair
from awr.nowcast.daily import interpolate_logit
from awr.nowcast.labels import wind_event, wind_quantities
from awr.nowcast.metar_text import Report, decode
from awr.nowcast.refs import airport_point, noleap_doy
from awr.nowcast.tramo import Case, utc
from awr.runways import wind_components

LOOKBACK = pd.Timedelta(hours=6)
_RECENT = pd.Timedelta(hours=2)
LEADS = tuple(range(1, 7))
RISKS = ("wind", "fog")
MAX_ENDS = 4  # LEMD and GCLP / LEBB have four bearings

_ENDS = tuple(f"{part}_kt_{i}" for i in range(1, MAX_ENDS + 1) for part in ("crosswind", "tailwind"))
CONTINUOUS = ("s", "g", "gust", *_ENDS, "log_vis_m", "bkn_ovc_ft", "vv_ft", "temp_c", "dewp_c",
              "dewpoint_depression_c", "qnh_hpa")
FLAGS = ("gust_missing", "variable_wind", "rvr_present", "vv_present", "fg", "br", "dz", "ra")
METAR_COLUMNS = (
    *CONTINUOUS, *FLAGS, "last_wind_event", "wind_event_last_two", "wind_events_6h",
    *(f"d{hours}h_{name}" for hours in (1, 2, 3) for name in CONTINUOUS),
    "hours_since_wind_event", "hours_since_vis_below_1000",
)
CALENDAR_COLUMNS = ("solar_hour_sin", "solar_hour_cos", "doy_sin", "doy_cos", "sun_elev_t0_deg",
                    *(f"sun_elev_k{k}_deg" for k in LEADS))
DAILY_COLUMNS = tuple(f"a0_{risk}_{part}_k{k}" for risk in RISKS for k in LEADS for part in ("logit", "missing"))
SATELLITE_LEVELS = ("clm_px", "cloud_frac_r1", "cloud_frac_r3", "low_frac_r1", "low_frac_r3", "cth_min_r1")
SATELLITE_TRENDS = SATELLITE_LEVELS[1:]
SATELLITE_COLUMNS = (
    *SATELLITE_LEVELS, *(f"d{minutes}_{name}" for minutes in (30, 60) for name in SATELLITE_TRENDS), "sat_missing",
)
STATIC_COLUMNS = ("elevation_m",)  # the other static feature, the airport, is the key column ``icao``
FEATURE_COLUMNS = (*METAR_COLUMNS, *CALENDAR_COLUMNS, *DAILY_COLUMNS, *SATELLITE_COLUMNS, *STATIC_COLUMNS)

_VALUES = (*CONTINUOUS, *FLAGS, "wind_event", "vis_m")


class SatelliteSource(Protocol):
    """What the satellite block needs, per (airport, slot).

    ``pairs`` returns the :class:`SatellitePair` of the requested scan ends that exist (any extra or missing one
    is dealt with by the reader); the content of ``clm`` / ``cth`` is private to the source.  ``features`` gets
    only pairs the reader accepted and returns exactly :data:`SATELLITE_COLUMNS`, NaN where a value is absent.
    """

    def pairs(self, station: str, ends: Sequence[pd.Timestamp]) -> Iterable[SatellitePair]: ...

    def features(
        self, station: str, current: SatellitePair, minus30: SatellitePair | None, minus60: SatellitePair | None,
    ) -> Mapping[str, float]: ...


def _report_matrix(station: str, reports: Sequence[Report]) -> np.ndarray:
    """One row of :data:`_VALUES` per report.  Each row depends only on its own report."""
    if not reports:
        return np.empty((0, len(_VALUES)))
    data = wind_quantities(decode(reports))
    event = wind_event(station)
    data["wind_event"] = report_indicator(event, data)
    data["log_vis_m"] = np.log(data["vis_m"].clip(lower=1))
    data["dewpoint_depression_c"] = data["temp_c"] - data["dewp_c"]
    speed, variable = data["g"].to_numpy(float), data["vrb"].to_numpy(bool)
    for i in range(1, MAX_ENDS + 1):
        cross = tail = np.full(len(data), np.nan)
        if i <= len(event.bearings):
            head, cross = wind_components(speed, data["drct"].to_numpy(float), event.bearings[i - 1])
            # A variable wind counts in full on every end, as in the event.
            cross = np.where(variable & np.isfinite(speed), speed, cross)
            tail = np.where(variable & np.isfinite(speed), speed, np.maximum(-head, 0))
        data[f"crosswind_kt_{i}"], data[f"tailwind_kt_{i}"] = cross, tail
    data["gust_missing"] = data["gust"].isna()
    data["variable_wind"] = data["vrb"]
    data["rvr_present"] = data["rvr_n"] > 0
    return np.column_stack([data[name].to_numpy(dtype=float, na_value=np.nan) for name in _VALUES])


class ReportValues:
    """Per-report quantities decoded once, so a long archive is not decoded again at every emission."""

    def __init__(self, station: str, reports: Iterable[Report]):
        unique = list({report.key: report for report in reports if report.station == station}.values())
        self.matrix = _report_matrix(station, unique)
        self.rows = {report.key: i for i, report in enumerate(unique)}

    def take(self, reports: Sequence[MetarVersion]) -> np.ndarray:
        return self.matrix[[self.rows[report.key] for report in reports]]


def metar_features(
    station: str, case: Case, inputs: Inputs, *, values: ReportValues | None = None,
) -> dict[str, float] | None:
    """METAR block shared by the six leads, or None without a report in the 2 h before ``t_cut``."""
    reports = tuple(r for r in inputs.metar if case.cutoff - LOOKBACK <= r.observed_at <= case.cutoff)
    if not reports or reports[-1].observed_at < case.cutoff - _RECENT:
        return None
    matrix = _report_matrix(station, reports) if values is None else values.take(reports)
    column = {name: matrix[:, i] for i, name in enumerate(_VALUES)}
    times = np.array([r.observed_at.value for r in reports])
    hour = pd.Timedelta(hours=1).value

    result = {name: float(column[name][-1]) for name in (*CONTINUOUS, *FLAGS)}
    event = column["wind_event"]
    result["last_wind_event"] = float(event[-1])
    result["wind_event_last_two"] = float(np.fmax.reduce(event[-2:]))
    result["wind_events_6h"] = float(np.nansum(event)) if np.isfinite(event).any() else np.nan
    for hours in (1, 2, 3):
        at = times.searchsorted(times[-1] - hours * hour, side="right") - 1
        for name in CONTINUOUS:
            previous = column[name][at] if at >= 0 else np.nan
            result[f"d{hours}h_{name}"] = float(column[name][-1] - previous)
    for name, condition in (
        ("hours_since_wind_event", event == 1),
        ("hours_since_vis_below_1000", column["vis_m"] < 1000),
    ):
        result[name] = float((case.cutoff.value - times[condition][-1]) / hour) if condition.any() else np.nan
    return result


def solar_position(lat: float, lon: float, times: pd.DatetimeIndex) -> tuple[np.ndarray, np.ndarray]:
    """``(apparent solar hour, geometric solar elevation in degrees)`` at UTC ``times``."""
    utc_hour = np.asarray(times.hour + times.minute / 60 + times.second / 3600, float)
    gamma = 2 * np.pi / np.where(times.is_leap_year, 366, 365) * (times.day_of_year - 1 + (utc_hour - 12) / 24)
    gamma = np.asarray(gamma, float)
    equation = 229.18 * (0.000075 + 0.001868 * np.cos(gamma) - 0.032077 * np.sin(gamma)
                         - 0.014615 * np.cos(2 * gamma) - 0.040849 * np.sin(2 * gamma))  # minutes
    declination = (0.006918 - 0.399912 * np.cos(gamma) + 0.070257 * np.sin(gamma) - 0.006758 * np.cos(2 * gamma)
                   + 0.000907 * np.sin(2 * gamma) - 0.002697 * np.cos(3 * gamma) + 0.00148 * np.sin(3 * gamma))
    solar_hour = (utc_hour + lon / 15 + equation / 60) % 24
    phi, angle = np.radians(lat), np.radians(15 * (solar_hour - 12))
    sine = np.sin(phi) * np.sin(declination) + np.cos(phi) * np.cos(declination) * np.cos(angle)
    return solar_hour, np.degrees(np.arcsin(np.clip(sine, -1, 1)))


def calendar_features(station: str, t0: pd.Timestamp) -> dict[str, float]:
    t0 = utc(t0)
    times = pd.DatetimeIndex([t0, *(t0 + pd.Timedelta(hours=k) for k in LEADS)])
    solar_hour, elevation = solar_position(*airport_point(station), times)
    hour_angle = 2 * np.pi * solar_hour[0] / 24
    day_angle = 2 * np.pi * (noleap_doy(times[:1])[0] - 1) / 365
    values = (np.sin(hour_angle), np.cos(hour_angle), np.sin(day_angle), np.cos(day_angle), *elevation)
    return {name: float(value) for name, value in zip(CALENDAR_COLUMNS, values, strict=True)}


def airport_elevations() -> dict[str, float]:
    """The elevations the satellite features use too: AIP runway table, ETOPO at LEMD and LEMG."""
    from awr.panel import inputs, terrain

    found = terrain.airport_elevations(inputs.read_runways(None)["airports"], inputs.airport_coordinates())
    absent = [site for site in PHASE7_AIRPORTS if site not in found]
    if absent:
        raise ValueError(f"no elevation for {absent} (is the ETOPO file of the panel available?)")
    return {site: float(found[site]["m"]) for site in PHASE7_AIRPORTS}


def _satellite_block(station: str, inputs: Inputs, source: SatelliteSource | None) -> dict[str, float]:
    absent = {name: np.nan for name in SATELLITE_COLUMNS} | {"sat_missing": 1.0}
    if source is None or inputs.satellite is None:
        return absent
    row = source.features(station, inputs.satellite, *inputs.satellite_lags)
    if set(row) != set(SATELLITE_COLUMNS):
        raise ValueError(f"satellite columns differ from the interface: {sorted(set(row) ^ set(SATELLITE_COLUMNS))}")
    if row["sat_missing"]:
        return absent
    out = {name: float(row[name]) for name in SATELLITE_COLUMNS}
    for minutes, pair in zip((30, 60), inputs.satellite_lags, strict=True):
        if pair is None:  # a missing slot is never replaced by another one
            out.update({f"d{minutes}_{name}": np.nan for name in SATELLITE_TRENDS})
    return out


@dataclass(frozen=True)
class Emission:
    features: dict[str, float]  # exactly FEATURE_COLUMNS, in that order
    has_metar: bool  # False: the emission has no case (plan 3.1)
    certificate: dict[str, pd.Timestamp | None]  # causal certificate of plan 2.5


CERTIFICATE_COLUMNS = ("metar_obs_max", "metar_receipt_max", "sat_slot_end", "daily_run_wind", "daily_run_fog",
                       "daily_sealed_at_wind", "daily_sealed_at_fog", "avail_assumed")


def emission_features(
    station: str, t0: pd.Timestamp, reader: AsofReader, *, versions: Iterable[MetarVersion],
    daily: Mapping[str, DailyRun | None], elevation_m: float, satellite: SatelliteSource | None,
    values: ReportValues | None = None,
) -> Emission:
    """All the features of one emission.

    ``versions`` are METAR versions of any time (a caller may drop those older than :data:`LOOKBACK`);
    ``daily`` gives per risk the pass the caller has for this emission (the reader rejects any other one);
    ``satellite=None`` is the branch without satellite.
    """
    first = Case(t0, 1)
    pairs = () if satellite is None else tuple(satellite.pairs(station, reader.slot_ends(first)))
    event = {"wind": wind_event(station).event_id, "fog": "v800"}
    inputs = reader.select(first, station=station, risk="wind", event=event["wind"], versions=versions, pairs=pairs)
    metar = metar_features(station, first, inputs, values=values)

    certificate = dict.fromkeys(CERTIFICATE_COLUMNS)
    certificate.update(
        metar_obs_max=inputs.certificate.metar_obs_max, metar_receipt_max=inputs.certificate.metar_receipt_max,
        sat_slot_end=inputs.certificate.sat_slot_end,
    )
    available = [inputs.certificate.avail_assumed]
    daily_block = {}
    for risk in RISKS:
        for lead in LEADS:
            case = Case(t0, lead)
            got = reader.select(case, station=station, risk=risk, event=event[risk], daily_run=daily.get(risk))
            present = got.daily is not None
            daily_block[f"a0_{risk}_logit_k{lead}"] = interpolate_logit(got.daily, case.valid) if present else np.nan
            daily_block[f"a0_{risk}_missing_k{lead}"] = float(not present)
            if present:
                certificate[f"daily_run_{risk}"] = got.certificate.daily_run
                certificate[f"daily_sealed_at_{risk}"] = got.certificate.daily_sealed_at
                available.append(got.certificate.avail_assumed)
    certificate["avail_assumed"] = max((time for time in available if time is not None), default=None)

    block = (metar or dict.fromkeys(METAR_COLUMNS, np.nan)) | calendar_features(station, first.t0) | daily_block
    block |= _satellite_block(station, inputs, satellite) | {"elevation_m": float(elevation_m)}
    return Emission({name: block[name] for name in FEATURE_COLUMNS}, metar is not None, certificate)

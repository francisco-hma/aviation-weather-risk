"""Causal selection of inputs. All feature code uses the same cut in archive and live."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from math import isfinite
from typing import Protocol

import pandas as pd

from awr.nowcast.tramo import Case, utc

DAILY_DELAY = pd.Timedelta(hours=8)


class MetarVersion(Protocol):
    station: str
    observed_at: pd.Timestamp
    received_at: pd.Timestamp | None
    first_seen_at: pd.Timestamp | None
    is_correction: bool

    @property
    def observation(self) -> tuple: ...

    @property
    def key(self) -> tuple: ...


def _arrival(report: MetarVersion) -> tuple[pd.Timestamp, pd.Timestamp]:
    return report.received_at, report.first_seen_at or pd.Timestamp.max.tz_localize("UTC")


@dataclass(frozen=True)
class SlotCalendar:
    """Scheduled scan ends: ``anchor`` plus any whole number of ``step``."""

    anchor: pd.Timestamp
    step: pd.Timedelta

    def __post_init__(self):
        object.__setattr__(self, "anchor", utc(self.anchor))
        if pd.isna(self.step) or self.step <= pd.Timedelta(0):
            raise ValueError("the slot step must be a positive duration")

    def latest_end(self, limit: pd.Timestamp) -> pd.Timestamp:
        return self.anchor + (limit - self.anchor) // self.step * self.step


@dataclass(frozen=True)
class SatellitePair:
    scan_end: pd.Timestamp
    clm: object | None
    cth: object | None
    clm_published_at: pd.Timestamp | None = None
    cth_published_at: pd.Timestamp | None = None
    downloaded_at: pd.Timestamp | None = None


@dataclass(frozen=True)
class DailyRun:
    run: pd.Timestamp
    # Values from this run only, keyed by risk, airport, event, series and valid time.
    probabilities: dict[tuple[str, str, str, str, pd.Timestamp], float]
    sealed_at: pd.Timestamp | None = None


@dataclass(frozen=True)
class DailyBracket:
    left_time: pd.Timestamp
    right_time: pd.Timestamp
    left: float
    right: float


@dataclass(frozen=True)
class Certificate:
    metar_obs_max: pd.Timestamp | None
    metar_receipt_max: pd.Timestamp | None
    sat_slot_end: pd.Timestamp | None
    daily_run: pd.Timestamp | None
    daily_sealed_at: pd.Timestamp | None
    avail_assumed: pd.Timestamp | None


@dataclass(frozen=True)
class Inputs:
    metar: tuple[MetarVersion, ...]
    satellite: SatellitePair | None
    daily: DailyBracket | None
    certificate: Certificate


class AsofReader:
    def __init__(
        self, *, lat_metar: pd.Timedelta, lat_sat: pd.Timedelta, live: bool, daily_delay: pd.Timedelta = DAILY_DELAY,
        slot_calendar: SlotCalendar | None = None,
    ):
        if pd.isna(lat_metar) or pd.isna(lat_sat) or lat_metar < pd.Timedelta(minutes=10) or lat_sat < pd.Timedelta(minutes=20):
            raise ValueError("latency below the phase 8 floor")
        if daily_delay not in (DAILY_DELAY, pd.Timedelta(hours=12)):
            raise ValueError("daily delay must be 8 hours, or 12 for the sensitivity")
        self.lat_metar = lat_metar
        self.lat_sat = lat_sat
        self.live = live
        self.daily_delay = daily_delay
        self.slot_calendar = slot_calendar

    def metar_at(self, station: str, case: Case, versions: Iterable[MetarVersion]) -> tuple[MetarVersion, ...]:
        """One non-COR version per observation: the first received live, the first row in the archive."""
        available: dict[tuple, MetarVersion] = {}
        for report in versions:
            if report.station != station or report.is_correction or report.observed_at + self.lat_metar > case.cutoff:
                continue
            if self.live and (report.received_at is None or report.received_at > case.cutoff):
                continue
            previous = available.get(report.observation)
            if previous is None or (self.live and _arrival(report) < _arrival(previous)):
                available[report.observation] = report
        return tuple(sorted(available.values(), key=lambda report: report.key))

    def satellite_at(self, case: Case, pairs: Iterable[SatellitePair]) -> SatellitePair | None:
        pairs = tuple(pairs)
        if not pairs:
            return None
        if self.slot_calendar is None:
            raise ValueError("satellite pairs need the slot calendar of the reader")
        # The most recent slot allowed by the calendar; an older one never replaces an absent product.
        end = self.slot_calendar.latest_end(case.cutoff - self.lat_sat)
        if end + self.lat_sat > case.cutoff:
            return None
        pair = next((pair for pair in pairs if utc(pair.scan_end) == end), None)
        if pair is None or pair.clm is None or pair.cth is None:
            return None
        if self.live:
            publications = (pair.clm_published_at, pair.cth_published_at)
            if any(time is None or utc(time) > case.cutoff for time in publications):
                return None
            if pair.downloaded_at is None or utc(pair.downloaded_at) >= case.t0:
                return None
        return pair

    def select(
        self, case: Case, *, station: str, risk: str, event: str, series: str = "A0",
        versions: Iterable[MetarVersion] = (), pairs: Iterable[SatellitePair] = (),
        daily_run: DailyRun | None = None,
    ) -> Inputs:
        metar = self.metar_at(station, case, versions)
        pair = self.satellite_at(case, pairs)
        daily = None
        expected = (case.cutoff - self.daily_delay).normalize()
        if daily_run is not None and utc(daily_run.run) == expected:
            seal = daily_run.sealed_at
            if not self.live or (seal is not None and utc(seal) <= case.cutoff):
                base = (risk, station, event, series)
                times = sorted(key[-1] for key in daily_run.probabilities if key[:-1] == base)
                left = max((hour for hour in times if hour <= case.valid), default=None)
                right = min((hour for hour in times if hour >= case.valid), default=None)
                if left is not None and right is not None:
                    p_left = daily_run.probabilities[(*base, left)]
                    p_right = daily_run.probabilities[(*base, right)]
                    # The expected field retains its missing entries, so selecting a bracket
                    # can never bridge a missing value at a scheduled hour.
                    if all(p is not None and isfinite(p) and 0 <= p <= 1 for p in (p_left, p_right)):
                        daily = DailyBracket(left, right, p_left, p_right)
        obs = max((report.observed_at for report in metar), default=None)
        receipt = max((report.received_at for report in metar), default=None) if self.live else None
        scan = utc(pair.scan_end) if pair is not None else None
        run = expected if daily is not None else None
        seal = utc(daily_run.sealed_at) if self.live and daily is not None else None
        avail = [receipt, seal]
        if obs is not None:
            avail.append(obs + self.lat_metar)
        if pair is not None:
            avail.append(scan + self.lat_sat)
            if self.live:
                avail.extend((utc(pair.clm_published_at), utc(pair.cth_published_at)))
        if run is not None:
            avail.append(run + self.daily_delay)
        cert = Certificate(obs, receipt, scan, run, seal, max((t for t in avail if t is not None), default=None))
        return Inputs(metar, pair, daily, cert)

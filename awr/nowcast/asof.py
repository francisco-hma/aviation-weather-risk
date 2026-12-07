"""Causal selection of inputs. All feature code uses the same cut in archive and live."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from math import isfinite
from typing import Protocol

import pandas as pd

from awr.nowcast.tramo import Case, utc

DAILY_DELAY = pd.Timedelta(hours=8)
# The trends d30 / d60 compare the slot in use with the slots 30 and 60 min before it (plan 2.2, E8-3 hueco 12).
SAT_LAGS = (pd.Timedelta(minutes=30), pd.Timedelta(minutes=60))
SAT_START = pd.Timestamp("2020-10-15", tz="UTC")  # no satellite input before it (protocol 3.1)
_SEARCH_SLOTS = 48  # slots asked for at a time when looking back for a usable pair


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
    # Pairs of the slots SAT_LAGS before ``satellite``; None when that slot is missing or incomplete.
    satellite_lags: tuple[SatellitePair | None, SatellitePair | None] = (None, None)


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
        """One non-COR report per observation time: the last received live, the last row in the archive.

        The report type is ignored: the IEM text keeps no METAR / SPECI prefix, so a METAR and a SPECI of the same
        time could not be told apart in the archive.  Labels follow another rule (``metar_text.label_versions``).
        """
        available: dict[pd.Timestamp, MetarVersion] = {}
        for report in versions:
            if report.station != station or report.is_correction or report.observed_at + self.lat_metar > case.cutoff:
                continue
            if self.live and (report.received_at is None or report.received_at > case.cutoff):
                continue
            previous = available.get(report.observed_at)
            if previous is None or not self.live or _arrival(report) >= _arrival(previous):
                available[report.observed_at] = report
        return tuple(sorted(available.values(), key=lambda report: report.key))

    def _usable(self, case: Case, pair: SatellitePair) -> bool:
        """A complete pair of a calendar slot that was available at ``t_cut``."""
        if self.slot_calendar is None:
            raise ValueError("satellite pairs need the slot calendar of the reader")
        end = utc(pair.scan_end)
        if (end - self.slot_calendar.anchor) % self.slot_calendar.step != pd.Timedelta(0):
            return False
        if pair.clm is None or pair.cth is None or end + self.lat_sat > case.cutoff:
            return False
        if self.live:
            publications = (pair.clm_published_at, pair.cth_published_at)
            if any(time is None or utc(time) > case.cutoff for time in publications):
                return False
            if pair.downloaded_at is None or utc(pair.downloaded_at) >= case.t0:
                return False
        return True

    def _pair_at(self, case: Case, pairs: Iterable[SatellitePair], end: pd.Timestamp) -> SatellitePair | None:
        return next((pair for pair in pairs if utc(pair.scan_end) == end and self._usable(case, pair)), None)

    def satellite_at(self, case: Case, pairs: Iterable[SatellitePair]) -> SatellitePair | None:
        """The most recent complete CLM + CTH pair that meets the availability rule (protocol 4.4, E8-3)."""
        usable = (pair for pair in pairs if self._usable(case, pair))
        return max(usable, key=lambda pair: utc(pair.scan_end), default=None)

    def satellite_candidates(
        self, case: Case, fetch: Callable[[tuple[pd.Timestamp, ...]], Iterable[SatellitePair]],
    ) -> tuple[SatellitePair, ...]:
        """The pairs ``select`` needs, asked from ``fetch`` by scan end.

        Looks back slot by slot, newest first and with no age limit (back to SAT_START), until a usable pair
        appears, and adds those of its two trends.
        """
        if self.slot_calendar is None:
            raise ValueError("satellite pairs need the slot calendar of the reader")
        step = self.slot_calendar.step
        end = self.slot_calendar.latest_end(case.cutoff - self.lat_sat)
        while end >= SAT_START:
            ends = tuple(e for e in (end - i * step for i in range(_SEARCH_SLOTS)) if e >= SAT_START)
            found = tuple(fetch(ends))
            current = self.satellite_at(case, found)
            if current is not None:
                return (*found, *fetch(tuple(utc(current.scan_end) - lag for lag in SAT_LAGS)))
            end -= _SEARCH_SLOTS * step
        return ()

    def select(
        self, case: Case, *, station: str, risk: str, event: str, series: str = "A0",
        versions: Iterable[MetarVersion] = (), pairs: Iterable[SatellitePair] = (),
        daily_run: DailyRun | None = None,
    ) -> Inputs:
        metar = self.metar_at(station, case, versions)
        pairs = tuple(pairs)
        pair = self.satellite_at(case, pairs)
        lags = (None, None) if pair is None else tuple(
            self._pair_at(case, pairs, utc(pair.scan_end) - lag) for lag in SAT_LAGS
        )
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
                for used in (pair, *lags):
                    if used is not None:
                        avail.extend((utc(used.clm_published_at), utc(used.cth_published_at)))
        if run is not None:
            avail.append(run + self.daily_delay)
        cert = Certificate(obs, receipt, scan, run, seal, max((t for t in avail if t is not None), default=None))
        return Inputs(metar, pair, daily, cert, lags)

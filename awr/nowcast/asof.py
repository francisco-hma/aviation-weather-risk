"""Causal selection of inputs. All feature code uses the same cut in archive and live."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from math import isfinite
from typing import Protocol

import pandas as pd

from awr.nowcast.tramo import Case, utc

DAILY_DELAY = pd.Timedelta(hours=8)
# Fixed by amendment A1.1: no measurement changes them.  The descriptive stress (protocol 4.6) doubles both.
LAT_METAR = pd.Timedelta(minutes=10)
LAT_SAT = pd.Timedelta(minutes=20)
# The trends d30 / d60 compare the expected slot with the slots 30 and 60 min before it (protocol 4.4, E8-3).
SAT_LAGS = (pd.Timedelta(minutes=30), pd.Timedelta(minutes=60))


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


def _by_arrival(reports: Iterable[MetarVersion]) -> list[MetarVersion]:
    """The one order of METAR versions: receipt, then first capture (a missing capture time counts as the latest),
    then input order (a stable sort), so the archive keeps its row order."""
    first, last = pd.Timestamp.min.tz_localize("UTC"), pd.Timestamp.max.tz_localize("UTC")
    return sorted(reports, key=lambda r: (r.received_at or first, r.first_seen_at or last))


def predictor_versions(reports: Iterable[MetarVersion]) -> list[MetarVersion]:
    """The one predictor selection (protocol 2.5), for the as-of reader, the state of P and the features.

    COR are excluded; per (station, observation time), whatever the METAR/SPECI type, the last version by
    :func:`_by_arrival`: the last received live, the last row in the archive.  No deduplication: a late exact copy
    of an older version is the last one received, so it is the predictor.
    """
    chosen = {(r.station, r.observed_at): r for r in _by_arrival(r for r in reports if not r.is_correction)}
    return [chosen[time] for time in sorted(chosen)]


def latest_versions(reports: Iterable[MetarVersion]) -> list[MetarVersion]:
    """The label selection of METAR (protocol 2.5), on the same order as :func:`predictor_versions`.

    Per (station, observation time), whatever the METAR/SPECI type: the last *distinct* version, a COR taking
    precedence.  An exact copy (same ``key``) arriving later is not a new version: only its first appearance counts.
    """
    ordered = _by_arrival(reports)
    ordered = [r for r in ordered if not r.is_correction] + [r for r in ordered if r.is_correction]
    seen: set[tuple] = set()
    chosen: dict[tuple, MetarVersion] = {}
    for report in ordered:
        if report.key not in seen:
            seen.add(report.key)
            chosen[report.station, report.observed_at] = report
    return [chosen[time] for time in sorted(chosen)]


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
        slot_calendar: SlotCalendar | None = None, stress: bool = False,
    ):
        factor = 2 if stress else 1
        if (lat_metar, lat_sat) != (factor * LAT_METAR, factor * LAT_SAT):
            raise ValueError("phase 8 latencies are fixed at 10 and 20 min (A1.1), doubled only with stress=True")
        if stress and live:
            raise ValueError("the latency stress is a check on the archive, never live")
        if daily_delay not in (DAILY_DELAY, pd.Timedelta(hours=12)):
            raise ValueError("daily delay must be 8 hours, or 12 for the sensitivity")
        self.lat_metar = lat_metar
        self.lat_sat = lat_sat
        self.live = live
        self.daily_delay = daily_delay
        self.slot_calendar = slot_calendar

    def metar_at(self, station: str, case: Case, versions: Iterable[MetarVersion]) -> tuple[MetarVersion, ...]:
        """One non-COR report per observation time among those available at ``t_cut`` (:func:`predictor_versions`)."""
        available = (
            report for report in versions
            if report.station == station and not report.is_correction
            and report.observed_at + self.lat_metar <= case.cutoff
            and (not self.live or (report.received_at is not None and report.received_at <= case.cutoff))
        )
        return tuple(predictor_versions(available))

    def slot_ends(self, case: Case) -> tuple[pd.Timestamp, ...]:
        """Scan ends an emission may read: the expected slot and the two of its trends."""
        if self.slot_calendar is None:
            raise ValueError("satellite pairs need the slot calendar of the reader")
        end = self.slot_calendar.latest_end(case.cutoff - self.lat_sat)
        return (end, *(end - lag for lag in SAT_LAGS))

    def _pair_at(self, case: Case, pairs: Iterable[SatellitePair], end: pd.Timestamp) -> SatellitePair | None:
        """The complete pair of the slot ``end``, if it was available at ``t_cut``."""
        for pair in pairs:
            if utc(pair.scan_end) != end or pair.clm is None or pair.cth is None or end + self.lat_sat > case.cutoff:
                continue
            if self.live:
                publications = (pair.clm_published_at, pair.cth_published_at)
                if any(time is None or utc(time) > case.cutoff for time in publications):
                    continue
                if pair.downloaded_at is None or utc(pair.downloaded_at) >= case.t0:
                    continue
            return pair
        return None

    def satellite_at(self, case: Case, pairs: Iterable[SatellitePair]) -> SatellitePair | None:
        """The pair of the expected slot; an older one never replaces it (protocol 4.4, E8-3)."""
        pairs = tuple(pairs)
        if not pairs:
            return None
        return self._pair_at(case, pairs, self.slot_ends(case)[0])

    def select(
        self, case: Case, *, station: str, risk: str, event: str, series: str = "A0",
        versions: Iterable[MetarVersion] = (), pairs: Iterable[SatellitePair] = (),
        daily_run: DailyRun | None = None,
    ) -> Inputs:
        metar = self.metar_at(station, case, versions)
        pairs = tuple(pairs)
        pair = self.satellite_at(case, pairs)
        lags = (None, None) if pair is None else tuple(
            self._pair_at(case, pairs, end) for end in self.slot_ends(case)[1:]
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

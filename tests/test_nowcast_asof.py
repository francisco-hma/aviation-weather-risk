from dataclasses import dataclass, replace

import numpy as np
import pandas as pd
import pytest

from awr.nowcast.asof import (
    LAT_METAR,
    LAT_SAT,
    AsofReader,
    DailyBracket,
    DailyRun,
    SatellitePair,
    SlotCalendar,
)
from awr.nowcast.tramo import Case, assign_tramo, utc


@dataclass(frozen=True)
class Report:
    observed_at: pd.Timestamp
    received_at: pd.Timestamp | None
    station: str = "LEBL"
    is_correction: bool = False
    raw: str = "original"
    first_seen_at: pd.Timestamp | None = None
    report_type: str = "METAR"

    @property
    def observation(self):
        return self.station, self.observed_at, self.report_type

    @property
    def key(self):
        return (*self.observation, self.is_correction, self.raw)


@pytest.mark.parametrize(
    ("issue", "lead", "hours", "period"),
    [
        ("2011-12-31 23:50", 1, 1, "purged_2012-01-01"),
        ("2022-12-31 23:50", 1, 1, "purged_2023-01-01"),
        ("2023-12-31 22:20", 3, 3, "purged_2024-01-01"),
        ("2024-12-31 23:50", 1, 1, "purged_2025-01-01"),
        ("2025-01-01 00:20", 1, 1, "test"),
        ("2026-11-30 23:20", 1, 1, "purged_2026-12-01"),
        ("2026-12-01 00:20", 1, 1, "tierra_de_nadie"),
        ("2027-01-01 10:50", 3, 3, "purged_2027-01-01T11:50:00+00:00"),
        ("2027-01-01 12:20", 1, 1, "prospectivo"),
    ],
)
def test_tramos_and_purge(issue, lead, hours, period):
    case = Case(issue, lead, hours)
    assert case.cutoff == case.t0 - pd.Timedelta(minutes=8)
    assert assign_tramo(case, day0="2027-01-01 11:50") == period
    assert assign_tramo(Case("2023-12-31 23:20", 1), refit=True) == "entrenamiento"


def test_certificate_and_future_entry_invariance():
    case = Case("2024-01-03 08:20", 1)
    calendar = SlotCalendar(utc("2024-01-03 00:07"), pd.Timedelta(minutes=15))
    reader = AsofReader(
        lat_metar=pd.Timedelta(minutes=10), lat_sat=pd.Timedelta(minutes=20), live=True, slot_calendar=calendar
    )
    original = Report(utc("2024-01-03 08:02"), case.cutoff)
    late = replace(original, raw="late", received_at=utc("2024-01-03 08:13"))
    future = Report(utc("2024-01-03 08:13"), utc("2024-01-03 08:16"))
    pair = SatellitePair(utc("2024-01-03 07:52"), 1, 2, case.cutoff, case.cutoff, case.t0 - pd.Timedelta("1s"))
    later_pair = replace(pair, scan_end=utc("2024-01-03 08:07"), clm=99)
    base = ("wind", "LEBL", "aip_lebl_dia", "A0")
    daily = DailyRun(
        utc("2024-01-03"), {(*base, case.valid.floor("3h")): 0.1, (*base, case.valid.ceil("3h")): 0.2}, case.cutoff
    )
    args = {"station": "LEBL", "risk": "wind", "event": "aip_lebl_dia"}
    inputs = reader.select(case, versions=[original], pairs=[pair], daily_run=daily, **args)
    assert inputs == reader.select(
        case, versions=[original, replace(original, is_correction=True), late, future, original],
        pairs=[later_pair, pair], daily_run=daily, **args
    )
    assert inputs.metar == (original,)
    assert inputs.daily == DailyBracket(case.valid.floor("3h"), case.valid.ceil("3h"), 0.1, 0.2)
    assert inputs.certificate.avail_assumed == case.cutoff
    assert inputs.certificate.metar_receipt_max == case.cutoff
    assert inputs.certificate.sat_slot_end == pair.scan_end
    assert inputs.certificate.daily_sealed_at == case.cutoff
    assert reader.select(case, daily_run=replace(daily, sealed_at=case.t0), **args) == reader.select(case, **args)
    assert reader.select(case, daily_run=replace(daily, run=daily.run - pd.Timedelta(days=1)), **args).daily is None
    assert reader.select(case, pairs=[replace(pair, downloaded_at=case.t0)], **args).satellite is None
    assert reader.select(case, pairs=[replace(pair, cth=None)], **args).satellite is None
    assert reader.select(case, pairs=[later_pair], **args).satellite is None
    gap = replace(daily, probabilities={**daily.probabilities, (*base, case.valid.floor("h")): np.nan})
    assert reader.select(case, daily_run=gap, **args).daily is None


def test_satellite_slot_is_the_latest_the_calendar_allows():
    case = Case("2024-01-03 08:20", 1)  # t_cut 08:12; with 20 min of latency the last slot ends at 07:52
    settings = {"lat_metar": pd.Timedelta(minutes=10), "lat_sat": pd.Timedelta(minutes=20), "live": False}
    calendar = SlotCalendar(utc("2024-01-03 00:07"), pd.Timedelta(minutes=15))
    reader = AsofReader(slot_calendar=calendar, **settings)
    old, due = (SatellitePair(utc(f"2024-01-03 {end}"), 1, 2) for end in ("07:37", "07:52"))
    assert reader.satellite_at(case, [old, due]) == due
    assert reader.satellite_at(case, [old]) is None  # an older pair never replaces the expected one (E8-3)
    assert reader.satellite_at(case, [replace(due, scan_end=utc("2024-01-03 07:50"))]) is None  # not a slot
    assert reader.satellite_at(case, []) is None
    with pytest.raises(ValueError, match="slot calendar"):
        AsofReader(**settings).satellite_at(case, [due])


@pytest.mark.parametrize("live", [False, True])
def test_predictors_keep_one_version_per_observation(live):
    case = Case("2024-01-03 08:20", 1)
    reader = AsofReader(lat_metar=pd.Timedelta(minutes=10), lat_sat=pd.Timedelta(minutes=20), live=live)
    observed = utc("2024-01-03 08:00")
    # Row order in the archive; live, the last received wins whatever the input order and the report type.
    first = Report(observed, observed + pd.Timedelta("3min"), raw="zz first")
    second = replace(first, received_at=observed + pd.Timedelta("6min"), raw="aa second", report_type="SPECI")
    rows = [second, first] if live else [first, second]
    assert reader.metar_at("LEBL", case, rows) == (second,)


@pytest.mark.parametrize(
    ("anchor", "step"),
    [
        (utc("2024-01-03"), pd.Timedelta(minutes=-15)),
        (utc("2024-01-03"), pd.Timedelta(0)),
        (utc("2024-01-03"), pd.NaT),
        (pd.NaT, pd.Timedelta(minutes=15)),
        (None, pd.Timedelta(minutes=15)),
    ],
)
def test_slot_calendar_rejects_invalid_anchor_or_step(anchor, step):
    with pytest.raises(ValueError):
        SlotCalendar(anchor, step)


def test_a_cut_between_slots_never_returns_a_later_scan(monkeypatch):
    case = Case("2024-01-03 08:20", 1)  # t_cut 08:12, so scans may end at 07:52 at the latest
    calendar = SlotCalendar(utc("2024-01-03 00:00"), pd.Timedelta(minutes=15))
    reader = AsofReader(
        lat_metar=pd.Timedelta(minutes=10), lat_sat=pd.Timedelta(minutes=20), live=False, slot_calendar=calendar
    )
    due, later = (SatellitePair(utc(f"2024-01-03 {end}"), 1, 2) for end in ("07:45", "08:00"))
    inputs = reader.select(case, station="LEBL", risk="wind", event="aip_lebl_dia", pairs=[later, due])
    assert inputs.satellite == due
    assert inputs.certificate.avail_assumed <= case.cutoff
    assert reader.satellite_at(case, [later]) is None
    # The reader checks causality itself, whatever the calendar answers.
    monkeypatch.setattr(SlotCalendar, "latest_end", lambda self, limit: later.scan_end)
    assert reader.satellite_at(case, [later]) is None


def test_latencies_are_the_fixed_ones_and_doubled_only_in_the_archive_stress():
    """Amendment A1.1: 10 and 20 min; any other pair is refused, whatever a logger measured."""
    minutes = lambda value: pd.Timedelta(minutes=value)  # noqa: E731
    assert (LAT_METAR, LAT_SAT) == (minutes(10), minutes(20))
    for metar, sat in ((15, 20), (10, 25), (10, 15), (5, 20), (20, 40)):
        with pytest.raises(ValueError, match="fixed"):
            AsofReader(lat_metar=minutes(metar), lat_sat=minutes(sat), live=False)
    stress = AsofReader(lat_metar=minutes(20), lat_sat=minutes(40), live=False, stress=True)
    assert (stress.lat_metar, stress.lat_sat) == (minutes(20), minutes(40))
    with pytest.raises(ValueError, match="fixed"):
        AsofReader(lat_metar=minutes(10), lat_sat=minutes(20), live=False, stress=True)
    with pytest.raises(ValueError, match="stress"):
        AsofReader(lat_metar=minutes(20), lat_sat=minutes(40), live=True, stress=True)

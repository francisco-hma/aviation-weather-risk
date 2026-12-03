from dataclasses import dataclass, replace

import numpy as np
import pandas as pd
import pytest

from awr.nowcast.asof import AsofReader, DailyBracket, DailyRun, SatellitePair
from awr.nowcast.tramo import Case, assign_tramo, utc


@dataclass(frozen=True)
class Report:
    observed_at: pd.Timestamp
    received_at: pd.Timestamp | None
    station: str = "LEBL"
    is_correction: bool = False
    raw: str = "original"

    @property
    def key(self):
        return self.station, self.observed_at, self.is_correction, self.raw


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
    reader = AsofReader(lat_metar=pd.Timedelta(minutes=10), lat_sat=pd.Timedelta(minutes=20), live=True)
    original = Report(utc("2024-01-03 08:02"), case.cutoff)
    late = replace(original, raw="late", received_at=utc("2024-01-03 08:13"))
    future = Report(utc("2024-01-03 08:13"), utc("2024-01-03 08:16"))
    pair = SatellitePair(utc("2024-01-03 07:52"), 1, 2, case.cutoff, case.cutoff, case.t0 - pd.Timedelta("1s"))
    later_pair = replace(pair, scan_end=utc("2024-01-03 08:07"), clm=99)
    base = ("wind", "LEBL", "aip_lebl_dia", "A0")
    daily = DailyRun(
        utc("2024-01-03"), {(*base, case.valid.floor("3h")): 0.1, (*base, case.valid.ceil("3h")): 0.2}, case.cutoff
    )
    args = {"station": "LEBL", "risk": "wind", "event": "aip_lebl_dia", "expected_scan_end": pair.scan_end}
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

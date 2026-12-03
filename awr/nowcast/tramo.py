"""UTC issue calendar and period boundaries for nowcast cases."""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from awr.custody import TEST_END, TEST_START

TRAIN_START, INTERNAL_START, VALIDATION_START = (
    pd.Timestamp(value, tz="UTC") for value in ("2012-01-01", "2023-01-01", "2024-01-01")
)
CUT_DELAY = pd.Timedelta(minutes=8)


def utc(value: object) -> pd.Timestamp:
    t = pd.Timestamp(value)
    if pd.isna(t):
        raise ValueError("nowcast times cannot be missing")
    return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")


@dataclass(frozen=True)
class Case:
    t0: pd.Timestamp
    lead: int
    hours: int = 1

    def __post_init__(self):
        object.__setattr__(self, "t0", utc(self.t0))
        if self.t0.minute not in (20, 50) or self.t0 != self.t0.floor("min"):
            raise ValueError("t0 must be at HH:20 or HH:50 UTC")
        if not 1 <= self.lead <= 6 or self.hours not in (1, 3) or self.lead < self.hours:
            raise ValueError("invalid lead or observation window")

    @property
    def cutoff(self) -> pd.Timestamp:
        return self.t0 - CUT_DELAY

    @property
    def valid(self) -> pd.Timestamp:
        return self.t0 + pd.Timedelta(hours=self.lead)

    @property
    def start(self) -> pd.Timestamp:
        return self.valid - pd.Timedelta(hours=self.hours)


def assign_tramo(case: Case, day0=None, *, refit: bool = False) -> str:
    """Return the case's period or the first cut it straddles."""
    periods = [(TRAIN_START, "entrenamiento")]
    if not refit:
        periods += [(INTERNAL_START, "validacion_interna"), (VALIDATION_START, "validacion")]
    periods += [(TEST_START, "test"), (TEST_END, "tierra_de_nadie")]
    if day0 is not None:
        start = utc(day0)
        if start < TEST_END:
            raise ValueError("day 0 cannot precede the end of the test")
        periods.append((start, "prospectivo"))
    label = "fuera"
    for cut, following in periods:
        if case.cutoff < cut <= case.valid:
            return f"purged_{cut.date() if cut == cut.normalize() else cut.isoformat()}"
        if cut <= case.cutoff:
            label = following
    return label

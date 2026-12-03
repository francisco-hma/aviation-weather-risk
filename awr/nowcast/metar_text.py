"""A single raw-text decoder and version policy for IEM and AWC METAR."""
from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from awr.fog import parse_reports
from awr.nowcast.tramo import utc

_HEADER = re.compile(r"^(?:(?:METAR|SPECI|COR)\s+)*(?:[A-Z]{4}\s+)?(?:\d{6}Z\s+)?(?:(?:AUTO|COR)\s+)*")
_WIND = r"(?<!\S)(\d{3}|VRB|///)(\d{2,3}|//)(?:G(\d{2,3}|//))?(KT|MPS)\b"
_WEATHER_TOKEN = r"(?:[+-]|VC)?(?:MI|PR|BC|DR|BL|SH|TS|FZ)?(?:(?:DZ|RA|SN|SG|IC|PL|GR|GS|UP|FG|BR|HZ|FU|DU|SA|SQ|FC|SS|DS|PO|VA){1,3}|SH|TS)"


@dataclass(frozen=True)
class Report:
    station: str
    observed_at: pd.Timestamp
    raw: str
    report_type: str | None = None
    received_at: pd.Timestamp | None = None
    first_seen_at: pd.Timestamp | None = None
    is_correction: bool = field(init=False)
    sha256: str = field(init=False)

    def __post_init__(self):
        header = _HEADER.match(self.raw.strip().upper() + " ")[0].split()
        kind = next((token for token in header if token in ("METAR", "SPECI")), self.report_type or "METAR")
        if kind not in ("METAR", "SPECI"):
            raise ValueError(f"unknown METAR report type {kind!r}")
        object.__setattr__(self, "station", self.station.upper())
        object.__setattr__(self, "observed_at", utc(self.observed_at))
        object.__setattr__(self, "report_type", kind)
        object.__setattr__(self, "is_correction", "COR" in header)
        object.__setattr__(self, "sha256", hashlib.sha256(self.raw.encode()).hexdigest())
        if self.received_at is not None:
            object.__setattr__(self, "received_at", utc(self.received_at))
        if self.first_seen_at is not None:
            object.__setattr__(self, "first_seen_at", utc(self.first_seen_at))

    @property
    def key(self) -> tuple:
        return (*self.observation, self.is_correction, self.sha256)

    @property
    def observation(self) -> tuple:
        return self.station, self.observed_at, self.report_type


def from_iem(station: str, rows: pd.DataFrame) -> Iterable[Report]:
    """The archive has observation time and row order, but no receipt time."""
    for valid, raw in rows[["valid", "metar"]].itertuples(index=False, name=None):
        if pd.notna(valid) and isinstance(raw, str) and raw.strip():
            yield Report(station, valid, raw)


def from_awc(rows: Iterable[dict], captured_at: pd.Timestamp) -> Iterable[Report]:
    """Use only the source timestamps, station, type and raw text; ignore decoded API columns."""
    for row in rows:
        raw = row.get("rawOb")
        if raw and row.get("obsTime") is not None:
            yield Report(
                row["icaoId"], pd.Timestamp(row["obsTime"], unit="s", tz="UTC"), raw,
                row.get("metarType"), row.get("receiptTime"), captured_at,
            )


def label_versions(reports: Iterable[Report]) -> list[Report]:
    """Latest version for each observation, with corrections taking precedence.

    Order live versions by receipt, then capture. Preserve input order for ties
    and for the archive, which has no version timestamps.
    """
    exact: dict[tuple, Report] = {}
    for report in reports:
        if report.key not in exact:
            exact[report.key] = report

    earliest = pd.Timestamp.min.tz_localize("UTC")
    chosen: dict[tuple, Report] = {}
    ordered = sorted(
        exact.values(), key=lambda r: (r.is_correction, r.received_at or earliest, r.first_seen_at or earliest),
    )
    for report in ordered:
        chosen[report.observation] = report
    return sorted(chosen.values(), key=lambda r: r.observation)


def parse(texts: Iterable[str]) -> pd.DataFrame:
    """Parse Spain METAR/SPECI weather and wind in knots; exclude TREND and RMK."""
    raw = pd.Series(list(texts), dtype="string").fillna("").str.upper().str.strip().str.rstrip("=")
    body = raw.str.split(r"\s(?:RMK|NOSIG|TEMPO|BECMG)\b", n=1, regex=True).str[0]
    data = parse_reports(body)
    wind = body.str.extract(_WIND)
    factor = np.where(wind[3].eq("MPS").fillna(False), 1.943844, 1.0)
    data["drct"] = pd.to_numeric(wind[0], errors="coerce").astype(float)
    data["sknt"] = pd.to_numeric(wind[1], errors="coerce").astype(float) * factor
    data["gust"] = pd.to_numeric(wind[2], errors="coerce").astype(float) * factor
    data["is_vrb"] = wind[0].eq("VRB").fillna(False).to_numpy(dtype=bool)
    sector = body.str.extract(r"(?:KT|MPS)\s+(\d{3})V(\d{3})\b")
    data["wind_from_deg"] = pd.to_numeric(sector[0], errors="coerce").astype(float)
    data["wind_to_deg"] = pd.to_numeric(sector[1], errors="coerce").astype(float)
    layers = body.str.extractall(r"\b(FEW|SCT|BKN|OVC|VV)(\d{3}|///)(CB|TCU)?\b")
    bases = pd.to_numeric(layers[1], errors="coerce").astype(float) * 100
    ceiling = bases[layers[0].isin(("BKN", "OVC"))].groupby(level=0).min()
    data["bkn_ovc_ft"] = ceiling.reindex(data.index)
    data["vv_present"] = body.str.contains(r"\bVV(?:\d{3}|///)\b").to_numpy(dtype=bool)
    data["vv_ft"] = bases[layers[0].eq("VV")].groupby(level=0).min().reindex(data.index)
    data["cloud_layers"] = body.str.findall(r"\b(?:FEW|SCT|BKN|OVC|VV)(?:\d{3}|///)(?:CB|TCU)?\b").map(tuple)
    data["weather"] = body.str.findall(r"(?<!\S)" + _WEATHER_TOKEN + r"(?!\S)").map(tuple)
    for code in ("dz", "ra"):
        data[code] = data["weather"].map(lambda tokens: any(code.upper() in token for token in tokens)).astype(bool)
    data["qnh_hpa"] = pd.to_numeric(body.str.extract(r"\bQ(\d{4})\b")[0], errors="coerce").astype(float)
    return data


def decode(reports: Iterable[Report]) -> pd.DataFrame:
    batch = list(reports)
    data = parse(r.raw for r in batch)
    data.insert(0, "valid", pd.DatetimeIndex([r.observed_at for r in batch], tz="UTC"))
    return data

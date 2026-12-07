"""Satellite features of plan 2.2 with amendment E8-2, from the raw crops of ``sat_extract`` (phase 8, T6a).

``r1`` is the 3x3 window of CLM pixels round the airport pixel and ``r3`` the 7x7 one.  Fractions are over all the
pixels of the window.  CTH stays on its native segments of 3x3 pixels: a pixel is low when it is cloudy and its segment
has height - elevation < 1000 m; ``cth_min_r1`` is the lowest height of the segments that hold a cloudy CLM pixel of the
3x3 window, NaN without any.  A missing slot or half a pair gives NaN everywhere and ``sat_missing`` = 1.
A trend is the value minus that of the slot exactly 30 or 60 min earlier, NaN if that slot is missing.

:class:`CropSource` is the ``features.SatelliteSource`` over those crops, the same in the archive and live.  Which
slot an emission reads, and whether it was available, is decided only by ``asof.AsofReader``.

Not to be run on real data before G0.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from awr.config import DATA_DIR
from awr.nowcast import features, sat_extract
from awr.nowcast.asof import SatellitePair
from awr.nowcast.sat_latency import SCAN, iso, parse
from awr.nowcast.satellite import CLM_CLOUD
from awr.nowcast.tramo import utc

FEATURES = ("clm_px", "cloud_frac_r1", "cloud_frac_r3", "low_frac_r1", "low_frac_r3", "cth_min_r1")
TRENDS_MIN = (30, 60)
COLUMNS = (*FEATURES, *(f"d{m}_{name}" for m in TRENDS_MIN for name in FEATURES), "sat_missing")
LOW_M = 1000
_NO_CLASS = 255


def _site(clm: np.ndarray, cth: np.ndarray, pixel: np.ndarray, elevation: float) -> dict[str, float]:
    mid, segment_mid = clm.shape[0] // 2, cth.shape[0] // 2
    row, col = int(pixel[0]), int(pixel[1])
    # segment (index in the CTH crop) of every CLM pixel of the crop
    rows = (row - mid + np.arange(clm.shape[0])) // 3 - row // 3 + segment_mid
    cols = (col - mid + np.arange(clm.shape[1])) // 3 - col // 3 + segment_mid

    def square(radius):
        return slice(mid - radius, mid + radius + 1)

    out = {"clm_px": float("nan") if clm[mid, mid] == _NO_CLASS else float(clm[mid, mid])}
    for label, radius in (("r1", 1), ("r3", 3)):
        cloudy = clm[square(radius), square(radius)] == CLM_CLOUD
        heights = cth[np.ix_(rows[square(radius)], cols[square(radius)])]
        low = np.nan_to_num(heights - elevation, nan=np.inf) < LOW_M
        out[f"cloud_frac_{label}"] = float(np.mean(cloudy))
        out[f"low_frac_{label}"] = float(np.mean(cloudy & low))
    cloudy = clm[square(1), square(1)] == CLM_CLOUD
    near = cth[np.ix_(rows[square(1)], cols[square(1)])][cloudy]  # the segment of every cloudy pixel of the window
    out["cth_min_r1"] = float(np.min(near[np.isfinite(near)])) if np.isfinite(near).any() else float("nan")
    return out


def slot_features(record: dict | None, elevations: Mapping[str, float], airports: list[str]) -> dict[str, dict]:
    """The features of one slot, per airport; ``record`` is a crop of ``sat_extract.read_parts`` or None."""
    complete = record is not None and set(record["meta"]["present"]) >= {"CLM", "CTH"}
    out = {}
    for site in airports:
        if not complete:
            out[site] = {**dict.fromkeys(FEATURES, float("nan")), "sat_missing": 1}
            continue
        k = list(record["airports"]).index(site)
        out[site] = {**_site(record["clm"][k], record["cth"][k], record["pixel_rc"][k], elevations[site]),
                     "sat_missing": 0}
    return out


def features_at(records: Mapping[str, dict], slot: str, elevations: Mapping[str, float],
                airports: list[str]) -> dict[str, dict]:
    """Features and trends at ``slot`` (ISO key, as in ``records``), per airport."""
    now = slot_features(records.get(slot), elevations, airports)
    for minutes in TRENDS_MIN:
        then = slot_features(records.get(iso(parse(slot) - timedelta(minutes=minutes))), elevations, airports)
        for site, values in now.items():
            for name in FEATURES:
                values[f"d{minutes}_{name}"] = values[name] - then[site][name]
    return now


def _times(meta: dict) -> tuple[pd.Timestamp | None, ...]:
    """Publication of CLM and CTH and the download time, None where the record has no entry (the archive).  An entry
    that is there and is not a time raises."""
    def time(holder, key):
        if key not in holder:
            return None
        if not isinstance(holder[key], (str, datetime)):
            raise TypeError(f"{key} is not a time")
        return utc(holder[key])

    published = meta.get("published_at", {})
    if not isinstance(published, Mapping):
        raise TypeError("published_at is not a mapping")
    return time(published, "CLM"), time(published, "CTH"), time(meta, "downloaded_at")


class CropSource:
    """``features.SatelliteSource`` over crops ``{nominal slot: record}`` as ``sat_extract.read_parts`` gives them.

    A slot's scan ends ``sat_latency.SCAN`` after its nominal time, so the slot calendar of the reader has to be
    anchored there.  Live, each record's ``meta`` also holds ``published_at`` (``{"CLM": time, "CTH": time}``) and
    ``downloaded_at``; without them the live reader takes the pair as unavailable.  A pair with an entry that is not a
    time is left out altogether, so one bad record never loses the emission.
    """

    def __init__(self, records: Mapping[str, dict], elevations: Mapping[str, float]):
        self.records = records
        self.elevations = elevations

    def pairs(self, station: str, ends: Sequence[pd.Timestamp]) -> list[SatellitePair]:
        out = []
        for end in ends:
            nominal = pd.Timestamp(end) - SCAN
            if nominal != nominal.floor("30min"):
                raise ValueError(f"{end} is not a scan end of the HH:00 / HH:30 slot grid")
            record = self.records.get(iso(nominal.to_pydatetime()))
            if record is None:
                continue
            meta = record["meta"]
            try:
                times = _times(meta)
            except (TypeError, ValueError):  # unreadable: this pair is unavailable, the others are not touched
                continue
            out.append(SatellitePair(
                end, record if "CLM" in meta["present"] else None, record if "CTH" in meta["present"] else None, *times,
            ))
        return out

    def features(self, station: str, current: SatellitePair, minus30: SatellitePair | None,
                 minus60: SatellitePair | None) -> dict[str, float]:
        # Only the records of the pairs the reader accepted: a late lag gives no trend even if its crop is here.
        records = {pair.clm["meta"]["slot"]: pair.clm for pair in (current, minus30, minus60) if pair is not None}
        return features_at(records, current.clm["meta"]["slot"], self.elevations, [station])[station]


def dev_source() -> CropSource:
    """The development crops (to 2024), for ``phase8_features.py --satellite awr.nowcast.sat_features:dev_source``.
    Custody crops are never read."""
    records = sat_extract.read_parts(DATA_DIR, "dev")
    for record in records.values():  # the product metadata is not needed and weighs on 70 000 slots
        record["meta"] = {key: record["meta"][key] for key in ("slot", "present")}
    return CropSource(records, features.airport_elevations())

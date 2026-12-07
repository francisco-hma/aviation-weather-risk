"""The real :class:`awr.nowcast.live.Sources` of the emission (T12b): AWC METAR and TAF, MSG CLM/CTH from the EUMETSAT
Data Store, and the sealed daily pass of phase 7 (read only).

The satellite uses the crop and the features of the archive (``sat_extract.read_crop``, ``sat_features``).  Crops are
cached in ``$AWR_DATA_DIR/phase8/sat_live`` with the time each one was downloaded, so an emission downloads only the
slots it has not seen.  A slot that cannot be obtained is not returned (``sat_missing``): the satellite never loses an
emission.  Only ``sat_extract.describe`` of an error is logged (library messages can quote the access token).
"""
from __future__ import annotations

import io
import json
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import numpy as np
import pandas as pd
import requests

import awr  # noqa: F401  (sets SSL_CERT_FILE)
from awr import metar_latency, taf_capture
from awr.config import DATA_DIR
from awr.custody import PHASE7_AIRPORTS
from awr.nowcast import features as ft
from awr.nowcast import live, live_daily
from awr.nowcast import sat_extract as se
from awr.nowcast import sat_features as sf
from awr.nowcast.asof import SatellitePair
from awr.nowcast.sat_latency import SCAN, iso, parse
from awr.nowcast.tramo import utc

METAR_HOURS = 10  # the features need at least 8 h back
TIMEOUT_S = 30
SATELLITE_BUDGET_S = 240  # no further download is started after this: the manifest has to be out before t0
AGENT = "awr-nowcast-client/1.0"


def _get(url: str, params: dict) -> bytes:
    response = requests.get(url, params=params, headers={"User-Agent": AGENT}, timeout=TIMEOUT_S)
    response.raise_for_status()
    return response.content


def _store():
    from awr.nowcast.sat_store import Store

    return Store(timeout=20)


class LiveSatellite:
    def __init__(self, root: Path, *, coords: Mapping, elevations: Mapping[str, float], store: Callable = _store,
                 read_crop: Callable = se.read_crop, now: Callable[[], pd.Timestamp] = lambda: pd.Timestamp.now("UTC")):
        self.root, self.coords, self.elevations = Path(root), dict(coords), dict(elevations)
        self._store, self._read_crop, self.now = store, read_crop, now
        self._client = None
        self._records: dict[str, dict | None] = {}
        self._started: float | None = None

    def _cached(self, slot: str) -> dict | None:
        path = self.root / f"{parse(slot):%Y%m%dT%H%M}.npz"
        if not path.is_file():
            return None
        with np.load(path) as saved:
            return {"airports": saved["airports"].tolist(), "meta": json.loads(str(saved["meta"])),
                    **{key: saved[key] for key in ("clm", "cth", "pixel_rc")}}

    def _fetch(self, slot: str) -> dict | None:
        if self._client is None:
            self._client = self._store()
        nominal = parse(slot)
        items = {}
        for product in se.PRODUCTS:
            found = [i for i in self._client.search(product, nominal, nominal) if i.nominal == nominal]
            if not found or found[0].published is None:
                return None  # a pair with one product missing is absent
            items[product] = found[0]
        self.root.mkdir(parents=True, exist_ok=True)

        def fetch(product, product_id, dest):
            self._client.download(product, product_id, dest)
            return {}

        def decode(paths, at):
            return self._read_crop(paths, self.coords, self.root / "pixels", slot=at)

        out = se.process_slot(slot, {p: i.id for p, i in items.items()}, fetch=fetch, decode=decode,
                              workdir=self.root, attempts=2)
        if out["status"] != "ok":
            raise RuntimeError(out.get("cause", out["status"]))
        record = {**out["record"], "airports": list(self.coords)}
        record["meta"] = {**record["meta"], "published": {p: iso(i.published) for p, i in items.items()},
                          "downloaded_at": iso(self.now().to_pydatetime())}
        buffer = io.BytesIO()
        np.savez_compressed(buffer, airports=np.array(record["airports"]), meta=json.dumps(record["meta"]),
                            **{key: record[key] for key in ("clm", "cth", "pixel_rc")})
        live._write(self.root / f"{nominal:%Y%m%dT%H%M}.npz", buffer.getvalue())
        return record

    def _record(self, slot: str) -> dict | None:
        if slot in self._records:
            return self._records[slot]
        record = None
        try:
            record = self._cached(slot)
            if record is None and time.monotonic() - self._started < SATELLITE_BUDGET_S:
                record = self._fetch(slot)
        except Exception as error:  # noqa: BLE001 - the slot is missing; the emission goes on
            cause = str(error) if str(error).startswith("stage=") else se.describe("live", error)
            self.root.mkdir(parents=True, exist_ok=True)
            with open(self.root / "errors.jsonl", "a") as handle:
                handle.write(json.dumps({"slot": slot, "at": iso(self.now().to_pydatetime()), "cause": cause}) + "\n")
        self._records[slot] = record
        return record

    def pairs(self, station: str, ends: Sequence[pd.Timestamp]) -> list[SatellitePair]:
        if self._started is None:
            self._started = time.monotonic()
        out = []
        for end in ends:  # the expected slot first
            record = self._record(iso(utc(end).to_pydatetime() - SCAN))
            if record is None:
                continue
            meta = record["meta"]
            out.append(SatellitePair(utc(end), record, record, utc(meta["published"]["CLM"]),
                                     utc(meta["published"]["CTH"]), utc(meta["downloaded_at"])))
        return out

    def features(self, station: str, current: SatellitePair, minus30: SatellitePair | None,
                 minus60: SatellitePair | None) -> dict[str, float]:
        def of(pair):
            record = None if pair is None else pair.clm
            airports = [station]
            return sf.slot_features(record, self.elevations, airports)[station]

        now = of(current)
        row = {name: now[name] for name in sf.FEATURES} | {"sat_missing": float(now["sat_missing"])}
        for minutes, pair in ((30, minus30), (60, minus60)):
            then = of(pair)
            row.update({f"d{minutes}_{name}": now[name] - then[name] for name in ft.SATELLITE_TRENDS})
        return {name: row[name] for name in ft.SATELLITE_COLUMNS}


class LiveSources:
    def __init__(self, *, data_dir: Path = DATA_DIR, get: Callable[[str, dict], bytes] = _get,
                 satellite: Callable | None = None, now: Callable[[], pd.Timestamp] = lambda: pd.Timestamp.now("UTC")):
        self.data_dir, self.get, self.now = Path(data_dir), get, now
        self._satellite = satellite or self._real_satellite

    def _real_satellite(self) -> LiveSatellite:
        from awr.panel import inputs

        coords = inputs.airport_coordinates()
        return LiveSatellite(self.data_dir / "phase8/sat_live", elevations=ft.airport_elevations(),
                             coords={s: coords[s] for s in PHASE7_AIRPORTS}, now=self.now)

    def metar(self) -> tuple[bytes, pd.Timestamp]:
        params = {"ids": ",".join(PHASE7_AIRPORTS), "format": "json", "hours": METAR_HOURS}
        return self.get(metar_latency.API_URL, params), self.now()

    def taf(self) -> tuple[bytes, pd.Timestamp]:
        return self.get(taf_capture.API_URL, taf_capture.PARAMS), self.now()

    def satellite(self) -> LiveSatellite:
        return self._satellite()

    def daily(self, risk: str, cutoff: pd.Timestamp):
        return live_daily.current_run(risk, cutoff)


def factory() -> LiveSources:
    """``phase8_emit.py --sources awr.nowcast.live_sources:factory``."""
    return LiveSources()

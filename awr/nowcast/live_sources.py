"""The real :class:`awr.nowcast.live.Sources` of the emission (T12b): AWC METAR and TAF, MSG CLM/CTH from the EUMETSAT
Data Store, and the sealed daily pass of phase 7 (read only).

The satellite uses the crop and the source of the archive (``sat_extract.read_crop``, ``sat_features.CropSource``).
Crops are cached in ``$AWR_DATA_DIR/phase8/sat_live`` with the time each one was downloaded, so an emission downloads
only the slots it has not seen.  Catalogue and extraction run against one absolute limit, ``t0`` minus
:data:`RESERVE` (the time kept to publish and stamp): whatever is not there by then is not returned
(``sat_missing``).  The satellite never loses an emission.  Only ``sat_extract.describe`` of an error is logged (library messages can quote the access token).
"""
from __future__ import annotations

import io
import json
import shutil
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace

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
from awr.nowcast.tramo import CUT_DELAY, utc

METAR_HOURS = 13  # 11 earlier half hours + their 6 h look-back reach t0 - 11 h 38 min
HISTORY_SPAN = pd.Timedelta(hours=8)
TIMEOUT_S = 30
RESERVE = pd.Timedelta(minutes=3)  # before t0: manifest, and the burst of stamps (3 x 20 s)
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
        self._source: sf.CropSource | None = None
        self.seconds: float | None = None  # wall time of catalogue and extraction in this emission
        self.publication_min: float | None = None  # publication minus end of scan of the expected slot

    def _cached(self, slot: str) -> dict | None:
        path = self.root / f"{parse(slot):%Y%m%dT%H%M}.npz"
        if not path.is_file():
            return None
        with np.load(path) as saved:
            return {"airports": saved["airports"].tolist(), "meta": json.loads(str(saved["meta"])),
                    **{key: saved[key] for key in ("clm", "cth", "pixel_rc")}}

    def _fetch(self, slot: str, t_cut: pd.Timestamp) -> dict | None:
        if self._client is None:
            self._client = self._store()
        nominal = parse(slot)
        found = {product: {i.id: i for i in self._client.search(product, nominal, nominal)
                           if i.nominal == nominal and i.published is not None and i.published <= t_cut}
                 for product in se.PRODUCTS}
        # the pair is chosen as in the archive, over the candidates published by t_cut
        listing = SimpleNamespace(list_products=lambda product, start, end: dict.fromkeys(found[product]))
        chosen = se.list_slots(listing, [nominal]).get(slot, {})
        if len(chosen) < len(se.PRODUCTS):
            return None  # a pair with one product missing is absent
        items = {product: found[product][chosen[product]] for product in se.PRODUCTS}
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
        record["meta"] = {**record["meta"], "published_at": {p: iso(i.published) for p, i in items.items()},
                          "downloaded_at": iso(self.now().to_pydatetime())}
        buffer = io.BytesIO()
        np.savez_compressed(buffer, airports=np.array(record["airports"]), meta=json.dumps(record["meta"]),
                            **{key: record[key] for key in ("clm", "cth", "pixel_rc")})
        live._write(self.root / f"{nominal:%Y%m%dT%H%M}.npz", buffer.getvalue())
        return record

    def _log(self, slot: str, cause: str) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        with open(self.root / "errors.jsonl", "a") as handle:
            handle.write(json.dumps({"slot": slot, "at": iso(self.now().to_pydatetime()), "cause": cause}) + "\n")

    def _gather(self, slots: Sequence[str], t_cut: pd.Timestamp, found: dict, stop: threading.Event) -> None:
        for slot in slots:  # the expected slot first
            try:
                record = self._cached(slot)
                if record is None and not stop.is_set():
                    record = self._fetch(slot, t_cut)
            except Exception as error:  # noqa: BLE001 - the slot is missing; the emission goes on
                self._log(slot, str(error) if str(error).startswith("stage=") else se.describe("live", error))
                continue
            if record is not None and not stop.is_set():
                found[slot] = record

    def _records(self, slots: Sequence[str]) -> dict[str, dict]:
        """What there is of ``slots`` by ``t0 - RESERVE``.  The work runs in a thread that is abandoned at that limit,
        so that a catalogue or a download that hangs cannot take the emission past t0."""
        t0 = live.current_slot(self.now())
        limit = (t0 - RESERVE - self.now()).total_seconds()
        for stale in self.root.glob("tmp*"):  # left by a run that was abandoned
            if time.time() - stale.stat().st_mtime > 3600:
                shutil.rmtree(stale, ignore_errors=True)
        found: dict[str, dict] = {}
        stop = threading.Event()
        started = time.monotonic()
        thread = threading.Thread(target=self._gather, args=(slots, t0 - CUT_DELAY, found, stop), daemon=True)
        thread.start()
        thread.join(max(limit, 0.0))
        stop.set()
        self.seconds = round(time.monotonic() - started, 2)
        if thread.is_alive():
            self._log(slots[0], "deadline: not obtained by t0 minus the reserve")
        return dict(found)

    def pairs(self, station: str, ends: Sequence[pd.Timestamp]) -> list[SatellitePair]:
        if self._source is None:  # every airport asks for the same slots
            slots = [iso(utc(end).to_pydatetime() - SCAN) for end in ends]
            records = self._records(slots)
            self._source = sf.CropSource(records, self.elevations)
            if slots[0] in records:
                published = max(utc(t) for t in records[slots[0]]["meta"]["published_at"].values())
                self.publication_min = round((published - utc(ends[0])).total_seconds() / 60, 2)
        return self._source.pairs(station, ends)

    def cached_only(self, t0: pd.Timestamp) -> sf.CropSource:
        """The crops already on disk for the slots in ``[t0 - 8 h, t0)``: for the earlier half hours, never a download."""
        records = {}
        for nominal in pd.date_range((utc(t0) - HISTORY_SPAN).floor("30min"), utc(t0), freq="30min", inclusive="left"):
            slot = iso(nominal.to_pydatetime())
            try:
                record = self._cached(slot)
            except Exception as error:  # noqa: BLE001 - the slot is missing in the earlier steps
                self._log(slot, se.describe("live", error))
                continue
            if record is not None:
                records[slot] = record
        return sf.CropSource(records, self.elevations)

    def features(self, station: str, current: SatellitePair, minus30: SatellitePair | None,
                 minus60: SatellitePair | None) -> dict[str, float]:
        return self._source.features(station, current, minus30, minus60)


class LiveSources:
    def __init__(self, *, data_dir: Path = DATA_DIR, get: Callable[[str, dict], bytes] = _get,
                 satellite: Callable | None = None, now: Callable[[], pd.Timestamp] = lambda: pd.Timestamp.now("UTC")):
        self.data_dir, self.get, self.now = Path(data_dir), get, now
        self._satellite = satellite or self._real_satellite
        self.last_satellite: LiveSatellite | None = None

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
        self.last_satellite = self._satellite()
        return self.last_satellite

    def daily(self, risk: str, cutoff: pd.Timestamp):
        return live_daily.current_run(risk, cutoff)


def factory() -> LiveSources:
    """``phase8_emit.py --sources awr.nowcast.live_sources:factory``."""
    return LiveSources()

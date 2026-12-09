"""The live emission of every 30 min, without network, stamps or git (protocol sections 4 and 15; task T12a).

One run (:func:`run_once`), under the lock of the receipts repository (:func:`repo_lock`):

1. **Recovery and reconciliation.**  The chain is verified from the records already checked (all of it without a
   state) before anything is appended.  Every slot between the last closed one and the current one is recorded as
   missed (``no_run``, or the cause a previous run left) and never redone.  The current slot is the last one whose
   ``t_cut`` has passed.
2. If its t0 has not been reached it is written down as open, then emitted: inputs frozen at ``t_cut`` by the same
   :class:`AsofReader` and ``emission_features`` as the archive, inference through :class:`Artifact`, manifest.  A
   manifest that is not ready before t0 is never published: the slot is lost.  (t0 passing inside the link itself is
   not guarded: the time evidence of an emission is the ``genTime`` of its TSA stamp, plan 7.2 point 4.)

Slot keys are the t0 in UTC (``YYYYMMDDTHHMM``), whatever the local clock of launchd does.

Files, under ``live`` (``$AWR_DATA_DIR/phase8/live``): ``state.json`` (verified records and the open slot),
``missed.jsonl`` and ``seen.json`` (first capture of each report).  Under ``repo``
(``$AWR_DATA_DIR/phase8/receipts_repo``), all immutable:

* ``manifest/YYYYMMDD/HHMM.json``: **the one commit point of an emission**, published whole or not at all;
* ``inputs/YYYYMMDD/HHMM.json``: everything the artefact saw, and the raw responses.  It waits in ``.pending/`` and
  takes this name only once its manifest is published (a run that dies in between is finished by the next one);
* ``missed/YYYYMMDD/HHMM.json``: one lost slot.

``.pending/``, ``.lock``, ``.handoff.*`` and ``*.tmp`` are never part of the evidence.  Every manifest and missed entry holds the path
and SHA-256 of the previous one (:func:`walk_chain`).

What T12b plugs in: a :class:`Sources` with the real requests, and a step after :func:`run_once` returns (the lock is
already released) that stamps ``Result.handoff`` on their bytes as written, and builds the daily index and the push (taking its
inventory under :func:`repo_lock`).  ``handoff`` holds every record not yet
acknowledged (:func:`acknowledge`, called once that step has returned), so a run that dies or a step that fails gets
the same files again: the step must be safe to repeat.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import shutil
import time
import warnings
from collections.abc import Callable, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol

import numpy as np
import pandas as pd

from awr import crosswind_spain
from awr.config import DATA_DIR
from awr.custody import PHASE7_AIRPORTS
from awr.nowcast import features as ft
from awr.nowcast import taf as official_taf
from awr.nowcast.asof import AsofReader
from awr.nowcast.daily import interpolate_logit
from awr.nowcast.labels import wind_event
from awr.nowcast.metar_text import Report, from_awc
from awr.nowcast.tramo import CUT_DELAY, Case, utc

STEP = pd.Timedelta(minutes=30)
MIN_DISK_GB = 2.0  # free RAM is not checked (amendment A4.1)
TAF_MAX_AGE = pd.Timedelta(minutes=35)
SEEN_KEPT = pd.Timedelta(days=2)
MANIFEST_SCHEMA = "awr-nowcast-manifest-v1"
INPUTS_SCHEMA = "awr-nowcast-inputs-v3"  # v3: the 11 earlier half hours of rung (d)
READ_INPUTS_SCHEMAS = ("awr-nowcast-inputs-v2", INPUTS_SCHEMA)  # v2: per-hazard ``usable``, no history; no other is read
HISTORY_STEPS = 11
HISTORY_COLUMNS = tuple(n for n in ft.FEATURE_COLUMNS
                        if not n.startswith(("a0_", "sun_elev_k")) and n not in ft.STATIC_COLUMNS)
MISSED_SCHEMA = "awr-nowcast-missed-v1"
STATE_SCHEMA = "awr-nowcast-state-v1"
HEADLINE = {"wind": "wind", "fog": "v800"}
SECONDARY = {"wind": ("wind3h",), "fog": ("v1500",)}
REQUIRED_SERIES = ("N", "N_noL2", "C", "P")  # one row each per candidate key; P is NaN without a state
NEVER_ABSENT = ("N", "N_noL2", "C")
SERIES = (*REQUIRED_SERIES, "D_B", "D_A0")  # always in the manifest, null when absent
OPTIONAL_SERIES = ("TAF",)  # the official TAF, added by the emission to the headline events, never by the artefact
REPO_ROOT = Path(__file__).resolve().parents[2]


class LiveError(RuntimeError):
    """The records on disk, or what a source or the artefact returned, cannot be used."""


class _Expired(Exception):  # noqa: N818
    """t0 was reached before the manifest could be published."""


class Sources(Protocol):
    """Everything that comes from outside.  The real one (network) is T12b."""

    def metar(self) -> tuple[bytes, pd.Timestamp]:
        """The raw AWC JSON of the 12 airports and the time the response ended.  It must reach at least 13 h back (the 11 earlier half hours and their 6 h
        look-back)."""

    def taf(self) -> tuple[bytes, pd.Timestamp] | None:
        """The own TAF capture of this emission (it serves the next one); None without it."""

    def satellite(self) -> ft.SatelliteSource | None:
        """None is the branch without satellite.  A slot that could not be obtained is simply not returned."""

    def daily(self, risk: str, cutoff: pd.Timestamp):
        """``awr.nowcast.live_daily.current_run``: the sealed pass in force, or None."""


@dataclass(frozen=True)
class Batch:
    """What the artefact sees of one emission; rebuilt from ``inputs`` alone by :func:`load_batch`."""

    t0: pd.Timestamp
    features: pd.DataFrame  # index icao (airports with a candidate key), columns FEATURE_COLUMNS
    metar: Mapping[str, tuple[Report, ...]]  # the versions the reader accepted
    daily: pd.DataFrame  # icao, risk, lead, series (A0, B), logit (NaN: absent)
    taf: str | None  # body of the TAF capture in use
    history: pd.DataFrame | None = None  # icao, t0, HISTORY_COLUMNS: earlier half hours with values; None: inputs v2


class Artifact(Protocol):
    sha256: str

    def predict(self, batch: Batch) -> pd.DataFrame:
        """Rows ``icao, lead, risk, event, series, p``: events :data:`HEADLINE` and :data:`SECONDARY`, series
        :data:`SERIES`."""


@dataclass(frozen=True)
class Paths:
    live: Path
    repo: Path

    def __post_init__(self):
        for name in ("live", "repo"):
            path = Path(getattr(self, name)).expanduser()
            if "phase7" in path.resolve().parts:
                raise ValueError(f"phase 8 never writes under phase7: {path}")
            object.__setattr__(self, name, path)

    @classmethod
    def default(cls, data_dir: Path = DATA_DIR) -> Paths:
        return cls(Path(data_dir) / "phase8/live", Path(data_dir) / "phase8/receipts_repo")


def free_resources(path: Path) -> tuple[None, float]:
    """``(None, free disk in GB)``.  Free RAM is not read (amendment A4.1): its place stays so that injected
    ``resources`` keep their shape."""
    path = Path(path).resolve()
    while not path.exists():
        path = path.parent
    return None, shutil.disk_usage(path).free / 1e9


@dataclass(frozen=True)
class Emitter:
    paths: Paths
    reader: AsofReader  # live=True, with the latencies frozen at G0
    artifact: Callable[[], Artifact]  # loaded inside the emission, so a failure leaves its cause
    sources: Callable[[], Sources]
    elevations: Callable[[], Mapping[str, float]] | None = None
    now: Callable[[], pd.Timestamp] = lambda: pd.Timestamp.now("UTC")
    resources: Callable[[Path], tuple[float, float]] | None = None

    def __post_init__(self):
        if not self.reader.live:
            raise ValueError("the emission needs a live reader (receipt and publication times)")


@dataclass(frozen=True)
class Result:
    status: str  # emitted | missed | already_closed | locked | failed
    slot: str
    records: tuple[Path, ...] = ()  # manifests and missed entries closed by this run, in chain order
    cause: str | None = None
    handoff: tuple[Path, ...] = ()  # every record not yet acknowledged, in chain order


# --------------------------------------------------------------------------- slots
def slot_key(t0: pd.Timestamp) -> str:
    return f"{utc(t0):%Y%m%dT%H%M}"


def _t0_of(key: str) -> pd.Timestamp:
    return utc(pd.to_datetime(key, format="%Y%m%dT%H%M"))


def current_slot(now: pd.Timestamp) -> pd.Timestamp:
    """The latest t0 (HH:20 or HH:50 UTC) whose ``t_cut`` is not after ``now``."""
    offset = pd.Timedelta(minutes=20)
    return (utc(now) + CUT_DELAY - offset).floor("30min") + offset


def _relative(kind: str, key: str) -> str:
    return f"{kind}/{key[:8]}/{key[9:]}.json"


# --------------------------------------------------------------------------- files
def _iso(t) -> str | None:
    return None if t is None or pd.isna(t) else utc(t).isoformat().replace("+00:00", "Z")


def _number(x) -> float | None:
    return float(x) if np.isfinite(x) else None


def _bytes(doc) -> bytes:
    text = json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return (text + "\n").encode()


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write(path: Path, data: bytes, *, immutable: bool = False, before_publish: Callable[[], None] | None = None):
    """Whole or not at all: a temporary file, then a rename (or a hard link, which never replaces).

    ``before_publish`` runs once the bytes are on disk, right before they get their name; raising publishes nothing.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with open(temporary, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if before_publish:
            before_publish()
        if immutable:
            os.link(temporary, path)
        else:
            os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def repo_lock(repo: Path):
    """The one lock of a receipts repository, whatever ``live`` root the run uses.  Yields False if it is held."""
    repo.mkdir(parents=True, exist_ok=True)
    with open(repo / ".lock", "w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True  # closing the file releases the lock


def _inputs_of(manifest: Path) -> str:
    return json.loads(manifest.read_bytes())["hashes"]["inputs"]


def _promote(repo: Path) -> None:
    """Give their name to the pending inputs a published manifest refers to; drop those no manifest names.

    Never replaces.  If neither the published file nor the pending one is what the manifest names, both are kept.
    """
    for pending in sorted((repo / ".pending").glob("*.json")):
        manifest, target = (repo / _relative(kind, pending.stem) for kind in ("manifest", "inputs"))
        if manifest.is_file():
            source = target if target.exists() else pending
            if _sha(source.read_bytes()) != _inputs_of(manifest):
                raise LiveError(f"the inputs of {pending.stem} do not match their manifest: {source} is kept")
            if source == pending:
                target.parent.mkdir(parents=True, exist_ok=True)
                os.link(pending, target)
        pending.unlink()


def _check_last_inputs(repo: Path, chain: list[tuple[str, str]]) -> None:
    """The only emission a dead run can leave unfinished is the last one."""
    relative = next((r for r, _ in reversed(chain) if r.startswith("manifest/")), None)
    if relative is None:
        return
    inputs = repo / _relative("inputs", _key_of(relative))
    if not inputs.is_file() or _sha(inputs.read_bytes()) != _inputs_of(repo / relative):
        raise LiveError(f"the inputs of {_key_of(relative)} are missing or are not those of their manifest")


def _handed(repo: Path) -> str:
    path = repo / ".handoff.json"
    return json.loads(path.read_text())["last"] if path.is_file() else ""


def acknowledge(repo: Path, records: tuple[Path, ...]) -> None:
    """The step after the run has processed ``Result.handoff``: those records are not offered again.

    The mark only moves forward: read and publication happen under its own lock, not the repository one, which an
    emission must never find taken by an acknowledgement.
    """
    if not records:
        return
    repo = Path(repo)
    last = max(_key_of(Path(path).relative_to(repo).as_posix()) for path in records)
    with open(repo / ".handoff.lock", "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)  # held for one read and one write; closing the file releases it
        _write(repo / ".handoff.json", _bytes({"last": max(last, _handed(repo))}))


def code_sha256(root: Path = REPO_ROOT) -> str:
    """Every source file of the package and the entry script, by relative path and content."""
    digest = hashlib.sha256()
    for path in (*sorted((root / "awr").rglob("*.py")), root / "scripts/phase8_emit.py"):
        digest.update(f"{path.relative_to(root).as_posix()}\0{_sha(path.read_bytes())}\n".encode())
    return digest.hexdigest()


# --------------------------------------------------------------------------- chain and state
def _all_slots(repo: Path) -> list[str]:
    return sorted(f"{p.parent.name}T{p.stem}" for kind in ("manifest", "missed") for p in repo.glob(f"{kind}/*/*.json"))


def _key_of(relative: str) -> str:
    _, day, name = relative.split("/")
    return f"{day}T{name.removesuffix('.json')}"


def _extend(repo: Path, verified: list[tuple[str, str]]):
    """Check the chain on disk against the ``(path, SHA-256)`` already verified, then follow it.

    Every verified record must still be there with its bytes, in its place; each later one must be the next slot and
    name the one before.  Appends the new ones to ``verified`` and yields their documents.
    """
    slots = _all_slots(repo)
    if len(set(slots)) != len(slots):
        raise LiveError("a slot is both emitted and missed")
    if len(slots) < len(verified):
        raise LiveError("a record of the chain has been deleted")
    for key, (relative, digest) in zip(slots, verified):
        path = repo / relative
        if _key_of(relative) != key or not path.is_file() or _sha(path.read_bytes()) != digest:
            raise LiveError(f"{relative} was altered or deleted")
    for key in slots[len(verified):]:
        (relative,) = [r for r in (_relative(kind, key) for kind in ("manifest", "missed")) if (repo / r).is_file()]
        data = (repo / relative).read_bytes()
        doc = json.loads(data)
        previous = dict(zip(("path", "sha256"), verified[-1])) if verified else None
        follows = not verified or key == slot_key(_t0_of(_key_of(verified[-1][0])) + STEP)
        if doc["slot"] != key or doc["previous"] != previous or not follows:
            raise LiveError(f"the chain breaks at {key}")
        verified.append((relative, _sha(data)))
        yield doc


def walk_chain(repo: Path) -> list[dict]:
    """Every manifest and missed entry in slot order; raises if one is absent or does not match the next."""
    return list(_extend(Path(repo), []))


class _State:
    """The records already verified and the open slot.  The records are the truth: ``state.json`` may lag behind."""

    def __init__(self, paths: Paths, now: pd.Timestamp):
        self.paths, self.now = paths, now
        path = paths.live / "state.json"
        saved = json.loads(path.read_text()) if path.is_file() else {}
        self.chain = [(relative, digest) for relative, digest in saved.get("chain", [])]
        self.pending = saved.get("pending")
        known = len(self.chain)
        found = list(_extend(paths.repo, self.chain))
        anchor = saved.get("head")  # a state of 835f5c3 has no chain, only the record it closed last
        if "chain" not in saved and anchor and (anchor["path"], anchor["sha256"]) not in self.chain:
            raise LiveError(f"{anchor['path']} was altered or deleted")
        for doc in found:
            self._log(doc)
        if len(self.chain) != known:
            self._close()

    @property
    def last(self) -> str | None:
        return _key_of(self.chain[-1][0]) if self.chain else None

    @property
    def head(self) -> dict | None:
        return dict(zip(("path", "sha256"), self.chain[-1])) if self.chain else None

    def save(self) -> None:
        _write(self.paths.live / "state.json", _bytes(
            {"schema": STATE_SCHEMA, "last_closed": self.last, "chain": self.chain, "pending": self.pending}))

    def _log(self, doc: dict) -> None:
        if doc["kind"] != "missed":
            return
        log = self.paths.live / "missed.jsonl"
        old = log.read_bytes() if log.is_file() else b""
        if not any(json.loads(line)["slot"] == doc["slot"] for line in old.splitlines()):
            _write(log, old + _bytes(doc))

    def _close(self) -> None:
        if self.pending and self.pending["slot"] <= self.last:
            self.pending = None
        self.save()

    def adopt(self, path: Path) -> None:
        """A record this run has just published."""
        data = path.read_bytes()
        self._log(json.loads(data))
        self.chain.append((path.relative_to(self.paths.repo).as_posix(), _sha(data)))
        self._close()

    def cause(self, key: str) -> str:
        return self.pending["cause"] if self.pending and self.pending["slot"] == key else "no_run"

    def miss(self, t0: pd.Timestamp) -> Path:
        key = slot_key(t0)
        doc = {"schema": MISSED_SCHEMA, "kind": "missed", "slot": key, "t0": _iso(t0), "cause": self.cause(key),
               "recorded_at": _iso(self.now), "previous": self.head}
        path = self.paths.repo / _relative("missed", key)
        _write(path, _bytes(doc), immutable=True)
        self.adopt(path)
        return path

    def hold(self, key: str, cause: str) -> None:
        """The slot stays open: a run before its t0 may still emit it, a later one records this cause."""
        self.pending = {"slot": key, "cause": cause[:300]}
        self.save()


# --------------------------------------------------------------------------- inputs
def _first_seen(paths: Paths, reports: list[Report], captured: pd.Timestamp) -> list[Report]:
    """Time of our first capture of each report (protocol 4.2), kept between emissions."""
    path = paths.live / "seen.json"
    seen = json.loads(path.read_text()) if path.is_file() else {}
    out = []
    for report in reports:
        name = f"{report.station}|{_iso(report.observed_at)}|{report.sha256}"
        seen.setdefault(name, _iso(captured))
        out.append(replace(report, first_seen_at=seen[name]))
    kept = {name: at for name, at in seen.items() if utc(at) >= captured - SEEN_KEPT}
    _write(path, _bytes(kept))
    return out


def _capture(body: bytes, retrieved: pd.Timestamp) -> dict:
    return {"retrieved_at": _iso(retrieved), "sha256": _sha(body), "body": body.decode("utf-8")}


def _previous_taf(repo: Path, case: Case) -> tuple[dict | None, str | None]:
    """The capture of the previous emission, if retrieved within the 35 min up to ``t_cut`` (protocol 15.5).

    Without that emission, or with an inputs file that is not the one its manifest names, there is no TAF."""
    key = slot_key(case.t0 - STEP)
    manifest = repo / _relative("manifest", key)
    inputs = repo / _relative("inputs", key)
    if not (manifest.is_file() and inputs.is_file()):
        return None, None
    data = inputs.read_bytes()
    if _sha(data) != json.loads(manifest.read_bytes())["hashes"]["inputs"]:
        return None, None
    capture = json.loads(data)["taf_capture"]
    if not capture or "body" not in capture:
        return None, None
    retrieved = utc(capture["retrieved_at"])
    if not case.cutoff - TAF_MAX_AGE <= retrieved <= case.cutoff:
        return None, None
    return {"slot": key, "retrieved_at": capture["retrieved_at"], "sha256": capture["sha256"]}, capture["body"]


def history_rows(icao: str, t0: pd.Timestamp, reader, *, versions, elevation_m: float,
                 satellite) -> list[tuple[pd.Timestamp, dict | None, str | None]]:
    """The 11 half hours before ``t0``, oldest first, each with its own causal cut and the same function as the row
    of t0 and the base table: ``(t0_k, values over HISTORY_COLUMNS | None, cause | None)``."""
    out = []
    for k in range(HISTORY_STEPS, 0, -1):
        t0_k = utc(t0) - k * STEP
        try:
            features = ft.emission_features(icao, t0_k, reader, versions=versions, daily={},
                                            elevation_m=elevation_m, satellite=satellite).features
            out.append((t0_k, {n: features[n] for n in HISTORY_COLUMNS}, None))
        except Exception as error:  # noqa: BLE001 - this step is missing: (d) and (e) skip the airport
            out.append((t0_k, None, f"{type(error).__name__}: {error}"[:300]))
    return out


def _freeze(emitter: Emitter, t0: pd.Timestamp, sources: Sources) -> tuple[dict, dict, str | None, dict]:
    """``(inputs document, daily manifest hashes, TAF body in use, history report)``: everything as available at
    ``t_cut``.  The report is ``{"seconds", "missing": {icao: steps missing}}`` (log only, not evidence)."""
    first = Case(t0, 1)
    body, captured = sources.metar()
    rows = json.loads(body)
    if not isinstance(rows, list) or not rows:
        raise LiveError("the METAR response is not a non-empty list")
    reports = _first_seen(emitter.paths, list(from_awc(rows, utc(captured))), utc(captured))
    try:
        taf = sources.taf()
        taf_capture = None if taf is None else _capture(taf[0], taf[1])
    except Exception as error:  # noqa: BLE001 - the TAF is a rival, never a reason to lose the emission
        taf_capture = {"error": f"{type(error).__name__}: {error}"[:300]}
    taf_used, taf_body = _previous_taf(emitter.paths.repo, first)

    satellite = sources.satellite()
    runs = {risk: sources.daily(risk, first.cutoff) for risk in ft.RISKS}
    elevations = (emitter.elevations or ft.airport_elevations)()
    reader = emitter.reader
    past = satellite.cached_only(t0) if hasattr(satellite, "cached_only") else satellite  # earlier steps never download
    airports, daily, used = {}, [], set()
    spent, missing = 0.0, {}
    for icao in PHASE7_AIRPORTS:
        mine = [r for r in reports if r.station == icao]
        emission = ft.emission_features(icao, t0, reader, versions=mine, daily=runs, elevation_m=elevations[icao],
                                        satellite=satellite)
        certificate = dict(emission.certificate)
        events = {"wind": wind_event(icao).event_id, "fog": "v800"}
        for risk in ft.RISKS:
            for series in ("A0", "B"):
                for lead in ft.LEADS:
                    case = Case(t0, lead)
                    got = reader.select(case, station=icao, risk=risk, event=events[risk], series=series,
                                        daily_run=runs[risk])
                    value = None
                    if got.daily is not None:
                        value = _number(interpolate_logit(got.daily, case.valid))
                        used.add(risk)
                        certificate[f"daily_run_{risk}"] = got.certificate.daily_run
                        certificate[f"daily_sealed_at_{risk}"] = got.certificate.daily_sealed_at
                        certificate["avail_assumed"] = max(
                            t for t in (certificate["avail_assumed"], got.certificate.avail_assumed) if t is not None)
                    daily.append([icao, risk, lead, series, value])
        history = []
        if any(emission.usable.values()):
            started = time.monotonic()
            rows = history_rows(icao, t0, reader, versions=mine, elevation_m=elevations[icao], satellite=past)
            spent += time.monotonic() - started
            history = [[_iso(t), None if f is None else [_number(f[n]) for n in HISTORY_COLUMNS], cause]
                       for t, f, cause in rows]
            if any(f is None for _, f, _ in rows):
                missing[icao] = sum(f is None for _, f, _ in rows)
        airports[icao] = {
            "usable": dict(emission.usable),
            "history": history,
            "features": {name: _number(value) for name, value in emission.features.items()},
            "certificate": {name: _iso(value) for name, value in certificate.items()},
            "reports": [[_iso(r.observed_at), r.report_type, _iso(r.received_at), _iso(r.first_seen_at), r.raw]
                        for r in reader.metar_at(icao, first, mine)],
        }
    document = {
        "schema": INPUTS_SCHEMA, "slot": slot_key(t0), "t0": _iso(t0), "t_cut": _iso(first.cutoff),
        "latencies_s": {"metar": reader.lat_metar.total_seconds(), "sat": reader.lat_sat.total_seconds()},
        "metar": _capture(body, captured), "taf_capture": taf_capture, "taf_used": taf_used,
        "airports": airports, "daily": daily, "history_columns": list(HISTORY_COLUMNS),
    }
    hashes = {risk: getattr(runs[risk], "manifest_sha256", None) if risk in used else None for risk in ft.RISKS}
    return document, hashes, taf_body, {"seconds": round(spent, 3), "missing": missing}


def load_batch(document: dict, taf: str | None = None) -> Batch:
    """The batch of an emission from its ``inputs`` (``taf``: the body of the capture named in ``taf_used``)."""
    if document.get("schema") not in READ_INPUTS_SCHEMAS:
        raise LiveError(f"inputs schema {document.get('schema')!r}: only {' or '.join(map(repr, READ_INPUTS_SCHEMAS))} "
                        "is read")
    airports = document["airports"]
    sites = [icao for icao in PHASE7_AIRPORTS if any(airports[icao]["usable"].values())]
    table = np.array([[airports[icao]["features"][name] for name in ft.FEATURE_COLUMNS] for icao in sites], float)
    table = table.reshape(len(sites), len(ft.FEATURE_COLUMNS))
    metar = {
        icao: tuple(Report(icao, observed, raw, kind, received, seen)
                    for observed, kind, received, seen, raw in airports[icao]["reports"])
        for icao in sites
    }
    daily = pd.DataFrame([row for row in document["daily"] if row[0] in sites],
                         columns=["icao", "risk", "lead", "series", "logit"]).astype({"logit": float})
    t0 = utc(document["t0"])
    history = None
    if document["schema"] == INPUTS_SCHEMA:
        if document["history_columns"] != list(HISTORY_COLUMNS):
            raise LiveError("history columns are not those of this code")
        expected = [_iso(t0 - k * STEP) for k in range(HISTORY_STEPS, 0, -1)]
        rows = []
        for icao in sites:
            steps = airports[icao]["history"]
            if [step[0] for step in steps] != expected:
                raise LiveError(f"{icao}: the history is not the 11 half hours before t0")
            for when, values, _ in steps:
                if values is not None and len(values) != len(HISTORY_COLUMNS):
                    raise LiveError(f"{icao} {when}: the history step has {len(values)} values, "
                                    f"{len(HISTORY_COLUMNS)} expected")
            rows += [[icao, utc(when), *values] for when, values, _ in steps if values is not None]
        history = pd.DataFrame(rows, columns=["icao", "t0", *HISTORY_COLUMNS]).astype(
            {n: float for n in HISTORY_COLUMNS})
        history["t0"] = pd.to_datetime(history["t0"], utc=True).dt.as_unit("ns")
    return Batch(t0, pd.DataFrame(table, index=pd.Index(sites, name="icao"), columns=list(ft.FEATURE_COLUMNS)),
                 metar, daily, taf, history)


def lacking_history(batch: Batch) -> frozenset[str]:
    """The airports of ``batch`` without all 11 earlier half hours: they get no (d) or (e) in this emission."""
    if batch.history is None:
        return frozenset(batch.features.index)
    have = batch.history.groupby("icao").size()
    return frozenset(i for i in batch.features.index if have.get(i, 0) < HISTORY_STEPS)


# --------------------------------------------------------------------------- inference and manifest
def candidate_keys(t0: pd.Timestamp, airports: Mapping[str, dict]) -> dict[str, list[list]]:
    """Per hazard, every ``[airport, lead]`` sealed (protocol 2.1): a usable METAR of that hazard and, in wind, the
    local window."""
    valid = pd.DatetimeIndex([Case(t0, lead).valid for lead in ft.LEADS])
    keys = {risk: [] for risk in ft.RISKS}
    for icao in PHASE7_AIRPORTS:
        usable = airports[icao]["usable"]
        if usable["wind"]:
            inside = crosswind_spain.in_local_window(valid.to_numpy(), wind_event(icao))
            keys["wind"] += [[icao, lead] for lead, keep in zip(ft.LEADS, inside, strict=True) if keep]
        if usable["fog"]:
            keys["fog"] += [[icao, lead] for lead in ft.LEADS]
    return keys


def _predictions(output: pd.DataFrame, keys: Mapping[str, list], daily: list[list],
                 lacking: frozenset[str] = frozenset()) -> list[dict]:
    """``daily``: the frozen rows ``icao, risk, lead, series, logit``.  D_B and D_A0 exist only where B and A0 do, and
    only for the event those carry (:data:`HEADLINE`)."""
    frozen = {(icao, risk, lead, f"D_{series}") for icao, risk, lead, series, logit in daily if logit is not None}
    values: dict[tuple, dict] = {}
    for icao, lead, risk, event, series, p in output[["icao", "lead", "risk", "event", "series", "p"]].itertuples(
            index=False, name=None):
        known = risk in HEADLINE and event in (HEADLINE[risk], *SECONDARY[risk])
        if not known or series not in SERIES:
            raise LiveError(f"unknown output of the artefact: {risk} {event} {series}")
        if not (pd.isna(p) or 0 <= p <= 1):
            raise LiveError(f"{icao} +{lead} {event} {series}: {p} is not a probability")
        backed = event == HEADLINE[risk] and (icao, risk, lead, series) in frozen
        if series in ("D_B", "D_A0") and not pd.isna(p) and not backed:
            raise LiveError(f"{icao} +{lead} {event}: {series} without its daily input")
        row = values.setdefault((risk, event, icao, int(lead)), {})
        if series in row:
            raise LiveError(f"{icao} +{lead} {event} {series} is given twice")
        row[series] = None if pd.isna(p) else float(p)
    out = []
    for risk in ft.RISKS:
        for event in (HEADLINE[risk], *SECONDARY[risk]):
            for icao, lead in keys[risk]:
                row = values.get((risk, event, icao, lead))
                if row is None and event != HEADLINE[risk]:
                    continue
                if event == HEADLINE[risk]:
                    missing = [s for s in REQUIRED_SERIES if s not in (row or {})]
                    missing += [s for s in NEVER_ABSENT if s not in missing and row[s] is None
                                and not (icao in lacking and s in ("N", "N_noL2"))]
                    if missing:
                        raise LiveError(f"{icao} +{lead} {event}: no {', '.join(missing)}")
                p = dict.fromkeys(SERIES) | row
                out.append({"icao": icao, "lead": lead, "risk": risk, "event": event, "p": p})
    return out


def predictions(artifact: Artifact, batch: Batch, keys: Mapping[str, list], daily: list[list]) -> tuple[list, dict]:
    """The sealed rows of an emission (the artefact's, plus the TAF of the headline events) and, per airport, what was
    read of the TAF.  The reproduction audit calls exactly this."""
    rows = _predictions(artifact.predict(batch), keys, daily, lacking_history(batch)) if len(batch.features) else []
    values, reports = official_taf.probabilities(batch.taf, keys, batch.t0)
    for row in rows:
        if row["event"] == HEADLINE[row["risk"]]:
            row["p"]["TAF"] = values[row["risk"], row["icao"], row["lead"]]
    return rows, reports


def _emit(emitter: Emitter, t0: pd.Timestamp, head: dict | None) -> Path:
    key, repo = slot_key(t0), emitter.paths.repo
    artifact = emitter.artifact()
    document, daily_hashes, taf_body, history = _freeze(emitter, t0, emitter.sources())
    data = _bytes(document)
    # The artefact sees what was serialised and nothing else: the reproduction audit reruns exactly this.
    batch = load_batch(json.loads(data), taf_body)
    keys = candidate_keys(t0, document["airports"])
    sealed, taf_reports = predictions(artifact, batch, keys, document["daily"])
    # No manifest names this slot yet (the run would have found it closed), so nothing refers to these bytes.
    _write(repo / ".pending" / f"{key}.json", data)
    generated = utc(emitter.now())
    taf_used = document["taf_used"]
    manifest = {
        "schema": MANIFEST_SCHEMA, "kind": "manifest", "slot": key, "t0": document["t0"],
        "t_cut": document["t_cut"], "generated_at": _iso(generated), "previous": head,
        "hashes": {"artefact": artifact.sha256, "code": code_sha256(), "inputs": _sha(data), "daily": daily_hashes,
                   "taf": taf_used["sha256"] if taf_used else None},
        "taf_used": taf_used,
        "taf_reports": taf_reports,
        "keys": keys,
        "predictions": sealed,
        "certificate": {icao: a["certificate"] for icao, a in document["airports"].items()},
        "sat_missing": [icao for icao, a in document["airports"].items() if a["features"]["sat_missing"]],
    }

    def in_time():
        if utc(emitter.now()) >= t0:
            raise _Expired

    path = repo / _relative("manifest", key)
    _write(path, _bytes(manifest), immutable=True, before_publish=in_time)
    log = emitter.paths.live / "history.jsonl"  # a log, not evidence
    try:  # operational record only: the manifest is published, so a failing log must not stop the adoption
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "ab") as handle:
            handle.write(_bytes({"slot": key, **history}))
    except OSError as error:
        warnings.warn(f"history.jsonl not written for {key}: {error}", RuntimeWarning, stacklevel=2)
    return path


def run_once(emitter: Emitter) -> Result:
    """Recover, reconcile, then emit the current slot if its t0 has not been reached."""
    now = utc(emitter.now())
    t0 = current_slot(now)
    repo = emitter.paths.repo
    with repo_lock(repo) as got:
        if not got:
            return Result("locked", slot_key(t0))
        _promote(repo)
        state = _State(emitter.paths, now)
        _check_last_inputs(repo, state.chain)
        result = _close_slots(emitter, state, now, t0)
        offered = tuple(repo / r for r, _ in state.chain if _key_of(r) > _handed(repo))
        return replace(result, handoff=offered)


def _close_slots(emitter: Emitter, state: _State, now: pd.Timestamp, t0: pd.Timestamp) -> Result:
    key, repo = slot_key(t0), emitter.paths.repo
    if state.last is not None and key <= state.last:
        return Result("already_closed", key)
    if state.last is not None:
        open_from = _t0_of(state.last) + STEP
    else:  # nothing closed yet: from the slot an earlier run left open
        open_from = min(_t0_of(state.pending["slot"]), t0) if state.pending else t0
    records = [state.miss(t) for t in pd.date_range(open_from, t0 - STEP, freq=STEP)]
    if now >= t0:
        records.append(state.miss(t0))
        return Result("missed", key, tuple(records), json.loads(records[-1].read_bytes())["cause"])
    state.hold(key, "interrupted: the run did not finish")  # on disk before anything can kill it
    _, disk = (emitter.resources or free_resources)(repo)
    cause = None
    if disk < MIN_DISK_GB:
        cause = f"low_disk: {disk:.2f} GB < {MIN_DISK_GB} GB"
    else:
        try:
            path = _emit(emitter, t0, state.head)
        except _Expired:
            cause = "deadline: the manifest was not ready before t0"
            state.hold(key, cause)
            state.now = utc(emitter.now())
            records.append(state.miss(t0))
            _promote(repo)
            return Result("missed", key, tuple(records), cause)
        except Exception as error:  # noqa: BLE001 - kept as the cause of the slot
            cause = f"{type(error).__name__}: {error}"
    if cause:
        state.hold(key, cause)
        return Result("failed", key, tuple(records), cause)
    state.adopt(path)
    _promote(repo)
    return Result("emitted", key, (*records, path))

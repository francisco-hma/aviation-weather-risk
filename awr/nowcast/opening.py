"""Guard of the single opening of the phase 8 closed test (protocol 5.1, 11 and 14.3).

Custody is read only through :class:`Custody`, which takes an :class:`Order`.  An order exists only after
:func:`reserve` (or :func:`reopen`) wrote ``test_opened.json``, and those are called only once every pin of
``frozen_choices.json``, the G3 record, the G4 authorisation and the protocol seal have been checked.  The record
is never deleted: one opening.

Files of ``results/phase8`` this guard reads and never writes (the coordinator writes them):

* ``frozen_choices.json`` (see :func:`check_frozen` for its keys);
* ``g3.json``: ``{"gate": "G3", "passed": true, "frozen_sha256", "rehearsal_sha256"}``, the second one the
  SHA-256 of ``rehearsal.json`` (written by ``scripts/phase8_open_test.py --rehearsal``);
* ``g4_authorization.json``: ``{"gate": "G4", "authorized": true, "authorized_by", "date", "frozen_sha256"}``.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import platform
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

import numpy as np
import pandas as pd

from awr import significance as sg
from awr.config import DATA_DIR
from awr.custody import PHASE7_AIRPORTS, TEST_END, TEST_START
from awr.nowcast import evaluate, sat_extract
from awr.nowcast.custody import ALLOWLIST, REPO, RESULTS

SCHEMA = "awr-phase8-frozen-v1"
PROTOCOL = "docs/nowcast_protocol.md"
AMENDMENT = "docs/nowcast_protocol_amendment_01.md"
LAT_METAR_MIN, LAT_SAT_MIN = 10, 20  # amendment A1.1
MODEL_IDS = {"wind": ("N", "N_noL2", "N_3h", "N_sens"), "fog": ("N", "N_noL2", "N_V1500", "N_sens")}
REFERENCES = ("climatology", "persistence", "maps")
REQUIRED_CODE = (
    "awr/nowcast/opening.py", "awr/nowcast/evaluate.py", "awr/nowcast/asof.py", "awr/nowcast/features.py",
    "awr/nowcast/metar_text.py", "awr/nowcast/labels.py", "awr/nowcast/tramo.py", "awr/nowcast/refs.py",
    "awr/nowcast/solar.py", "awr/nowcast/daily.py", "awr/nowcast/live_daily.py", "awr/nowcast/custody.py",
    "awr/nowcast/satellite.py", "awr/nowcast/sat_features.py", "awr/nowcast/sat_extract.py",
    "awr/significance.py", "awr/contrasts.py", "awr/custody.py", "awr/crosswind.py", "awr/crosswind_spain.py",
    "awr/fog.py", "awr/runways.py", "awr/config.py", "awr/g0_audit.py", "scripts/phase8_features.py", "scripts/phase8_refs.py", "scripts/phase8_open_test.py",
    "requirements-lock.txt",
)
CUSTODY_METAR_ROOTS = ("phase7/custody/metar/", "phase7/custody/metar_ext/", "phase8/custody/metar/")  # ext: LEZL
OPEN_STATUSES = ("reserved", "predictions_sealed", "labels_read")


class OpeningRefused(SystemExit):
    pass


@dataclass(frozen=True)
class Paths:
    results: Path  # frozen_choices.json, the gate records, test_opened.json and test/
    repo: Path  # base of the relative pins
    data_dir: Path
    custody_manifest: Path
    allowlist: Path

    @property
    def frozen(self) -> Path:
        return self.results / "frozen_choices.json"

    @property
    def opened(self) -> Path:
        return self.results / "test_opened.json"

    @property
    def g3(self) -> Path:
        return self.results / "g3.json"

    @property
    def g4(self) -> Path:
        return self.results / "g4_authorization.json"

    @property
    def rehearsal(self) -> Path:
        return self.results / "rehearsal.json"

    @property
    def out(self) -> Path:
        return self.results / "test"

    @property
    def sealed(self) -> Path:
        return self.data_dir / "phase8/test_opening"

    def file(self, key: str) -> Path:
        """A pinned file: ``$AWR_DATA_DIR/...`` or relative to the repository."""
        if key.startswith("$AWR_DATA_DIR/"):
            return self.data_dir / key.removeprefix("$AWR_DATA_DIR/")
        return self.repo / key


REAL = Paths(RESULTS, REPO, DATA_DIR, RESULTS / "custody_manifest.json", ALLOWLIST)


def check_paths(paths: Paths) -> None:
    """Either the real layout or a wholly synthetic one: never a mixture that reaches real custody or records."""
    if paths == REAL:
        return
    for name in ("results", "data_dir", "custody_manifest"):
        if Path(getattr(paths, name)).resolve() == Path(getattr(REAL, name)).resolve():
            raise OpeningRefused(f"{name} is the real one in a layout that is not the real one")


def sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha(path: Path) -> str:
    return sha_bytes(Path(path).read_bytes())


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def write_json(path: Path, content: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    temp.write_text(json.dumps(content, indent=2, sort_keys=True, default=str) + "\n")
    temp.replace(path)


def read_json(path: Path, what: str) -> dict:
    if not Path(path).is_file():
        raise OpeningRefused(f"no {what} at {path}")
    try:
        content = json.loads(Path(path).read_text())
    except json.JSONDecodeError as error:
        raise OpeningRefused(f"{what} does not parse: {error}") from None
    if not isinstance(content, dict):
        raise OpeningRefused(f"{what} is not an object")
    return content


def environment() -> dict:
    out = {"python": platform.python_version()}
    for library in ("numpy", "pandas", "scipy", "scikit-learn", "torch", "pyarrow"):
        try:
            out[library] = version(library)
        except PackageNotFoundError:
            out[library] = None
    return out


def entry_file(entry: str) -> str:
    return Path(*entry.split(":", 1)[0].split(".")).with_suffix(".py").as_posix()


def sat_manifests(paths: Paths) -> list[str]:
    root = sat_extract.manifest_root(paths.data_dir, "custody")
    return [f"$AWR_DATA_DIR/{p.relative_to(paths.data_dir).as_posix()}" for p in sorted(root.glob("*.jsonl"))]


def pins(paths: Paths, entries: tuple[str, ...] = ()) -> dict:
    """The pins computed from what is on disk now; the freeze (T10) adds them to its choices."""
    code = (*REQUIRED_CODE, *(entry_file(e) for e in entries))
    return {
        "schema": SCHEMA, "protocol_sha256": sha(paths.repo / PROTOCOL),
        "amendment_sha256": sha(paths.repo / AMENDMENT),
        "code_sha256": {name: sha(paths.repo / name) for name in dict.fromkeys(code)},
        "custody_manifest_sha256": sha(paths.custody_manifest), "allowlist_sha256": sha(paths.allowlist),
        "contrast_inventory_sha256": evaluate.inventory_sha256(), "bootstrap": sg.recipe(),
        "environment": environment(), "LAT_METAR_min": LAT_METAR_MIN, "LAT_SAT_min": LAT_SAT_MIN,
    }


_KEYS = ("schema", "mode", "protocol_sha256", "amendment_sha256", "code_sha256", "files", "custody_manifest_sha256",
         "allowlist_sha256", "contrast_inventory_sha256", "bootstrap", "environment", "LAT_METAR_min",
         "LAT_SAT_min", "n_star_rung", "rival", "models", "references", "predictor", "satellite")


def check_frozen(paths: Paths) -> tuple[dict, bytes]:
    """Every pin of ``frozen_choices.json``; nothing of custody is opened.

    Keys beyond those of :func:`pins`: ``mode`` ("final" in the real layout, "synthetic" elsewhere); ``files``
    (key -> SHA-256); ``n_star_rung`` and ``rival`` per hazard; ``models`` {hazard: {model id: [file keys]}};
    ``references`` {climatology, persistence, maps: file key}; ``predictor`` "module:factory"; ``satellite``
    {"branch": "none"} or {"branch", "factory": "module:factory", "slot_anchor"}.
    """
    check_paths(paths)
    if not paths.frozen.is_file():
        raise OpeningRefused("no frozen_choices.json: the test is opened only after the freeze (G3)")
    raw = paths.frozen.read_bytes()
    frozen = read_json(paths.frozen, "frozen_choices.json")
    missing = [key for key in _KEYS if key not in frozen]
    if missing:
        raise OpeningRefused(f"frozen_choices.json lacks {missing}")
    bad = []
    try:
        mode = "final" if paths == REAL else "synthetic"
        if frozen["mode"] != mode:
            bad.append(f"mode {frozen['mode']!r} in a {mode} layout")
        satellite = frozen["satellite"]
        with_satellite = satellite["branch"] != "none"
        entries = [frozen["predictor"], *([satellite["factory"]] if with_satellite else [])]
        if with_satellite and not satellite.get("slot_anchor"):
            bad.append("satellite slot_anchor")
        current = pins(paths)
        for key in ("schema", "protocol_sha256", "amendment_sha256", "custody_manifest_sha256", "allowlist_sha256",
                    "contrast_inventory_sha256", "bootstrap", "environment", "LAT_METAR_min", "LAT_SAT_min"):
            if frozen[key] != current[key]:
                bad.append(key)
        code = frozen["code_sha256"]
        required = [*REQUIRED_CODE, *(entry_file(e) for e in entries)]
        bad += [f"code {name} not pinned" for name in required if name not in code]
        bad += [f"code {name}" for name, digest in code.items()
                if not (paths.repo / name).is_file() or sha(paths.repo / name) != digest]
        files = frozen["files"]
        bad += [f"file {key}" for key, digest in files.items()
                if not paths.file(key).is_file() or sha(paths.file(key)) != digest]
        used = []
        for hazard, ids in MODEL_IDS.items():
            models = frozen["models"].get(hazard, {})
            if frozen["n_star_rung"].get(hazard) not in tuple("abcde"):
                bad.append(f"n_star_rung {hazard}")
            if frozen["rival"].get(hazard) not in evaluate.RIVALS:
                bad.append(f"rival {hazard}")
            bad += [f"unknown model {hazard} {name}" for name in models if name not in ids]
            if "N" not in models:
                bad.append(f"N* of {hazard} is not pinned")
            for name, keys in models.items():
                if frozen["n_star_rung"].get(hazard) != "a" and not keys:
                    bad.append(f"model {hazard} {name} without a file")
                used += keys
        used += [frozen["references"][name] for name in REFERENCES]
        if with_satellite:
            used += sat_manifests(paths)
        bad += [f"file {key} not pinned" for key in sorted(set(used) - set(files))]
    except (KeyError, TypeError, AttributeError, OSError) as error:
        raise OpeningRefused(f"frozen_choices.json is malformed: {error!r}") from None
    if bad:
        raise OpeningRefused(f"opening refused; mismatches: {sorted(bad)}")
    return frozen, raw


def check_gates(paths: Paths, frozen_sha256: str, seal: Callable[[], str] | None = None) -> dict:
    """G3 (with the rehearsal of these very choices), the G4 authorisation and the protocol seal.

    ``seal`` replaces the real seal verification only outside the real layout.
    """
    g3 = read_json(paths.g3, "G3 record")
    if g3.get("gate") != "G3" or g3.get("passed") is not True or g3.get("frozen_sha256") != frozen_sha256:
        raise OpeningRefused("the G3 record does not pass these frozen choices")
    rehearsal = read_json(paths.rehearsal, "opening rehearsal")
    if (sha(paths.rehearsal) != g3.get("rehearsal_sha256") or rehearsal.get("frozen_sha256") != frozen_sha256
            or rehearsal.get("status") != "completed"):
        raise OpeningRefused("the rehearsal of G3 is not a completed one of these frozen choices")
    g4 = read_json(paths.g4, "G4 authorisation")
    if (g4.get("gate") != "G4" or g4.get("authorized") is not True or g4.get("frozen_sha256") != frozen_sha256
            or not str(g4.get("authorized_by") or "").strip() or not str(g4.get("date") or "").strip()):
        raise OpeningRefused("the G4 authorisation does not cover these frozen choices")
    if seal is not None and paths == REAL:
        raise OpeningRefused("the real opening verifies the real protocol seal")
    digest = (seal or _real_seal)()
    if digest != sha(paths.repo / PROTOCOL):
        raise OpeningRefused("the sealed protocol is not the one on disk")
    return {"g3_sha256": sha(paths.g3), "g4_sha256": sha(paths.g4), "rehearsal_sha256": sha(paths.rehearsal)}


def _real_seal() -> str:
    import importlib.util

    spec = importlib.util.spec_from_file_location("phase8_refs", REPO / "scripts/phase8_refs.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.check_seal()


def custody_files(paths: Paths) -> dict[str, dict]:
    """``{airport: {path, sha256}}`` of the custody manifest, with every path inside a METAR custody."""
    entries = read_json(paths.custody_manifest, "custody manifest").get("metar", {})
    if set(entries) != set(PHASE7_AIRPORTS):
        raise OpeningRefused("the custody manifest does not name the METAR of the 12 airports")
    for site, entry in entries.items():
        rel = entry["path"]
        if ".." in Path(rel).parts or not rel.startswith(CUSTODY_METAR_ROOTS):
            raise OpeningRefused(f"{site}: {rel} is not a METAR custody path")
    return entries


def _months(start: pd.Timestamp, stop: pd.Timestamp) -> list[str]:
    return [f"{m:%Y-%m}" for m in pd.date_range(start.tz_localize(None), stop.tz_localize(None), freq="MS",
                                               inclusive="left")]


def check_custody_closed(paths: Paths, frozen: dict, start=TEST_START, stop=TEST_END) -> None:
    """Every custody input of the test exists and is locked.  Only ``stat``: no byte is read."""
    problems = []
    for site, entry in custody_files(paths).items():
        path = paths.data_dir / entry["path"]
        if path.is_symlink() or not path.is_file():
            problems.append(f"{site}: custody METAR missing")
        elif path.stat().st_mode & 0o777:
            problems.append(f"{site}: custody METAR unlocked")
    if frozen["satellite"]["branch"] != "none":
        found = {Path(key).stem for key in sat_manifests(paths)}
        problems += [f"satellite month {m} not extracted" for m in _months(start, stop) if m not in found]
        entries = sat_extract.manifest_entries(paths.data_dir, "custody")
        valid = sat_extract.valid_parts(paths.data_dir, "custody")
        out = sat_extract.output_root(paths.data_dir, "custody")
        problems += [f"satellite part {n} missing or changed" for n, row in entries.items()
                     if row["size"] >= 0 and n not in valid]
        problems += [f"satellite part {n} unlocked" for n in valid if (out / n).stat().st_mode & 0o777]
    if problems:
        raise OpeningRefused(f"opening refused before the reservation: {problems[:20]}")


# --------------------------------------------------------------------------- the single opening
_KEY = object()


class Order:
    """Proof of the reservation.  Made only by :func:`reserve` and :func:`reopen`; re-checked on disk at every
    custody read."""

    def __init__(self, paths: Paths, record: dict, key: object = None):
        if key is not _KEY:
            raise OpeningRefused("an opening order is made only by reserve or reopen")
        self.paths = paths
        self.frozen_sha256, self.g4_sha256 = record["frozen_sha256"], record["g4_sha256"]


def require(order) -> Order:
    """THE guard of custody: called before any custody path is resolved or opened."""
    if type(order) is not Order:
        raise OpeningRefused("reading the custody needs the phase 8 opening order")
    paths = order.paths
    check_paths(paths)
    record = read_json(paths.opened, "opening record")
    if (record.get("status") not in OPEN_STATUSES or record.get("frozen_sha256") != order.frozen_sha256
            or not paths.frozen.is_file() or sha(paths.frozen) != order.frozen_sha256
            or not paths.g4.is_file() or sha(paths.g4) != order.g4_sha256):
        raise OpeningRefused("the opening order no longer holds")
    return order


def reserve(paths: Paths, raw: bytes, seal: Callable[[], str] | None = None) -> Order:
    """Check the gates and write ``test_opened.json`` exclusively, before any custody byte is read."""
    check_paths(paths)
    digest = hashlib.sha256(raw).hexdigest()
    if paths.opened.exists():
        raise OpeningRefused(f"the test was already opened or reserved ({paths.opened})")
    if sha(paths.frozen) != digest:
        raise OpeningRefused("frozen_choices.json changed after the check")
    record = {"opened_utc": now(), "status": "reserved", "frozen_sha256": digest, "pid": os.getpid(),
              **check_gates(paths, digest, seal)}
    paths.opened.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(paths.opened, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError:
        raise OpeningRefused("the test was already opened or reserved") from None
    with os.fdopen(fd, "w") as handle:
        json.dump(record, handle, indent=2)
        handle.flush()
        os.fsync(handle.fileno())
    return require(Order(paths, record, _KEY))


def reopen(paths: Paths, raw: bytes, reason: str, seal: Callable[[], str] | None = None) -> Order:
    """Resume an interrupted opening with the same choices and the same authorisation; the reason is recorded."""
    if not reason.strip():
        raise OpeningRefused("--resume needs a reason")
    record = read_json(paths.opened, "opening record to resume")
    if record.get("status") not in OPEN_STATUSES:
        raise OpeningRefused("the opening is completed: nothing to resume")
    digest = hashlib.sha256(raw).hexdigest()
    gates = check_gates(paths, digest, seal)
    if record.get("frozen_sha256") != digest or record.get("g4_sha256") != gates["g4_sha256"]:
        raise OpeningRefused("the frozen choices or the authorisation differ from those of the reservation")
    record["resumes"] = [*record.get("resumes", []), {"utc": now(), "reason": reason, "from": record["status"]}]
    write_json(paths.opened, record)
    return require(Order(paths, record, _KEY))


def record_step(order: Order, **fields) -> None:
    require(order)
    write_json(order.paths.opened, {**read_json(order.paths.opened, "opening record"), **fields})


# --------------------------------------------------------------------------- custody readers
def _read_locked(path: Path, digest: str) -> bytes:
    """Unlock, read, lock again (also on a signal), and only then compare with the manifest."""
    with sat_extract._terminable():
        try:
            os.chmod(path, 0o400)
            data = path.read_bytes()
        finally:
            os.chmod(path, 0)
    if hashlib.sha256(data).hexdigest() != digest:
        raise OpeningRefused(f"{path.name}: does not match its custody manifest")
    return data


class Custody:
    """The only reader of 2025+ labels and satellite crops."""

    def __init__(self, order: Order):
        self.order = require(order)

    def metar(self, site: str) -> bytes:
        """The parquet of the closed METAR of one airport."""
        paths = require(self.order).paths
        entry = custody_files(paths)[site]
        path = paths.data_dir / entry["path"]
        if path.is_symlink() or paths.data_dir.resolve() not in path.resolve().parents:
            raise OpeningRefused(f"{site}: custody path leaves the data directory")
        return _read_locked(path, entry["sha256"])

    def satellite(self) -> dict[str, dict]:
        """``{slot: record}`` of the closed crops."""
        paths = require(self.order).paths
        out = sat_extract.output_root(paths.data_dir, "custody")
        entries = sat_extract.manifest_entries(paths.data_dir, "custody")
        return sat_records(
            {name: entries[name] for name in sat_extract.valid_parts(paths.data_dir, "custody")},
            lambda name, digest: _read_locked(out / name, digest),
        )


def sat_records(entries: dict[str, dict], load: Callable[[str, str], bytes]) -> dict[str, dict]:
    """The records of some parts; of a repeated slot, the one written last (as ``sat_extract.read_parts``)."""
    records: dict[str, dict] = {}
    for name in sorted(entries, key=lambda n: int(n.rsplit("-", 1)[1].split(".")[0])):
        with np.load(io.BytesIO(load(name, entries[name]["sha256"])), allow_pickle=False) as part:
            airports = part["airports"].tolist()
            arrays = {key: part[key] for key in ("clm", "cth", "pixel_rc")}
            for i, meta in enumerate(json.loads(text) for text in part["meta"].tolist()):
                records[meta["slot"]] = {"airports": airports, "meta": meta,
                                         **{key: value[i] for key, value in arrays.items()}}
    return records

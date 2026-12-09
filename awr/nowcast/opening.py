"""Guard of the single opening of the phase 8 closed test (protocol 5.1, 11 and 14.3).

Custody is read only through :class:`Custody`, which takes an :class:`Order`.  An order exists only after
:func:`reserve` (or :func:`reopen`) wrote ``test_opened.json``, and those are called only once every pin of
``frozen_choices.json``, the G3 record, the G4 authorisation and the protocol seal have been checked.  The record
is never deleted: one opening.

Before any file named by the freeze is opened, its key is checked against a closed list of places
(:func:`check_keys`): no absolute or escaping path, no link and nothing under a custody.  The one custody file
that is open at a time is written in the record first: after an abrupt end the next ``--final``, under the locks,
closes that one before looking at anything else, whether or not it may go on to read.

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
import re
from collections.abc import Callable
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

import numpy as np
import pandas as pd

from awr import crosswind, crosswind_spain
from awr import significance as sg
from awr.config import DATA_DIR
from awr.custody import PHASE7_AIRPORTS, PROSPECTIVE_ONLY, TEST_END, TEST_START
from awr.nowcast import evaluate, sat_extract
from awr.nowcast.custody import ALLOWLIST, REPO, RESULTS
from awr.nowcast.labels import wind_event
from awr.nowcast.tramo import utc

SCHEMA = "awr-phase8-frozen-v1"
PROTOCOL = "docs/nowcast_protocol.md"
AMENDMENT = "docs/nowcast_protocol_amendment_01.md"
# documents and live code the freeze pins beyond A1 / REQUIRED_CODE; check_frozen demands all of them
AMENDMENTS = (AMENDMENT, "docs/nowcast_protocol_amendment_02.md", "docs/nowcast_protocol_amendment_03.md",
              "docs/nowcast_protocol_amendment_04.md", "docs/nowcast_protocol_annex_t10.md",
              "docs/nowcast_protocol_annex_g0.md")
FREEZE_CODE = ("awr/nowcast/taf.py",)  # run by live.py
LAT_METAR_MIN, LAT_SAT_MIN = 10, 20  # amendment A1.1
MODEL_IDS = {"wind": ("N", "N_noL2", "N_3h", "N_sens"), "fog": ("N", "N_noL2", "N_V1500", "N_sens")}
REFERENCES = ("climatology", "persistence", "maps")
REQUIRED_CODE = (
    "awr/nowcast/opening.py", "awr/nowcast/evaluate.py", "awr/nowcast/asof.py", "awr/nowcast/features.py",
    "awr/nowcast/metar_text.py", "awr/nowcast/labels.py", "awr/nowcast/tramo.py", "awr/nowcast/refs.py",
    "awr/nowcast/solar.py", "awr/nowcast/daily.py", "awr/nowcast/live_daily.py", "awr/nowcast/custody.py",
    "awr/nowcast/satellite.py", "awr/nowcast/sat_features.py", "awr/nowcast/sat_extract.py",
    "awr/significance.py", "awr/contrasts.py", "awr/custody.py", "awr/crosswind.py", "awr/crosswind_spain.py",
    "awr/fog.py", "awr/runways.py", "awr/config.py", "awr/g0_audit.py", "awr/receipts.py", "awr/descriptive_final.py",
    "awr/nowcast/verification.py", "awr/nowcast/sat_latency.py", "awr/nowcast/sat_pilot.py",
    "awr/nowcast/ladder.py", "awr/nowcast/gru.py", "awr/nowcast/gru_data.py", "awr/nowcast/ensemble.py",
    "awr/panel/inputs.py", "awr/panel/terrain.py",  # the elevations of the satellite features
    "awr/nowcast/fog_a0.py", "awr/nowcast/gentime.py",  # which A0 fog is read; imported with the daily runs
    "scripts/phase8_features.py", "scripts/phase8_refs.py", "scripts/phase8_open_test.py",
    "requirements-lock.txt",
)
CUSTODY_METAR_ROOTS = ("phase7/custody/metar/", "phase7/custody/metar_ext/", "phase8/custody/metar/")  # ext: LEZL
OPEN_STATUSES = ("reserved", "predictions_sealed", "labels_read")
MIN_RAM_BYTES, MIN_DISK_BYTES = 1.5e9, 2e9  # plan 9.1: a heavy job starts only with this much free
ARTEFACT_CUT = pd.Timestamp("2025-01-01", tz="UTC")  # protocol 3.1
ANNEX_KEY = "results/phase8/g0/annex.json"
INVENTORY_KEY = "results/phase8/fit_inventory.csv"
REFS_DIR = "results/phase8/refs/cut_2025-01-01"
REFS_MANIFEST_KEY = f"{REFS_DIR}/manifest.json"
ARTEFACTS_KEY = "results/phase8/artefacts.json"
ARTEFACTS_SCHEMA = "awr-phase8-artefacts-v1"
FOG_A0_KEY = "results/phase8/g0/fog_a0.json"  # the record that identifies the causal A0 fog of development
# Data behind the airport points of the solar calculation and the elevations of the satellite features
AIP_KEY = "awr/data/runways_spain.json"
ETOPO_KEY = "$AWR_DATA_DIR/static/etopo/etopo2022_60s_panel_domain.npz"
E4_KEY = "results/phase7/g0/event_assignment.csv"  # the wind event of each airport: features and labels
COMPONENTS = {"a": (), "b": ("b",), "c": ("c",), "d": ("d",), "e": ("b", "c", "d")}  # rungs fitted for N*
REFERENCE_KEYS = {name: f"{REFS_DIR}/{name}.{'json' if name == 'maps' else 'csv'}" for name in REFERENCES}
# model id -> variant of the fit inventory (protocol 8.4)
VARIANTS = {"N": "main", "N_noL2": "without_l2", "N_3h": "wind3h", "N_V1500": "v1500", "N_sens": "since_2020_10"}
_SEGMENT = r"(?!\.)[A-Za-z0-9_.=-]+"
_CODE_KEY = re.compile(rf"requirements-lock\.txt|(awr|scripts)(/{_SEGMENT})+\.py")
_MODEL_KEY = re.compile(rf"(results/phase8/models|\$AWR_DATA_DIR/phase8/(models|dev))(/{_SEGMENT})+")
_SAT_KEY = re.compile(r"\$AWR_DATA_DIR/phase8/sat_extract/manifest/custody/\d{4}-\d{2}\.jsonl")
_FIXED_KEYS = frozenset({ANNEX_KEY, INVENTORY_KEY, ARTEFACTS_KEY, REFS_MANIFEST_KEY, FOG_A0_KEY,
                         AIP_KEY, ETOPO_KEY, E4_KEY, *REFERENCE_KEYS.values()})
_SAT_DEV_KEY = re.compile(r"\$AWR_DATA_DIR/phase8/sat_extract/manifest/dev/\d{4}-\d{2}\.jsonl")
_ENTRY = re.compile(r"(awr|scripts)(\.[A-Za-z_]\w*)+:[A-Za-z_]\w*")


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
    """Atomic and durable."""
    sat_extract._write_atomic(Path(path), (json.dumps(content, indent=2, sort_keys=True, default=str) + "\n").encode())


def plain_file(base: Path, rel: str) -> Path:
    """``base / rel``, only if no part below ``base`` is a link and the file has one name.  Only ``stat``."""
    path = Path(base)
    for part in rel.split("/"):
        if part in ("", ".", ".."):
            raise OpeningRefused(f"{rel}: not a plain relative path")
        path /= part
        if path.is_symlink():
            raise OpeningRefused(f"{rel}: goes through a link")
    if path.is_file() and path.stat().st_nlink > 1:
        raise OpeningRefused(f"{rel}: the file has a second name (hard link)")
    return path


def _record(path: Path, what: str) -> tuple[dict, str]:
    """``(content, SHA-256)`` of one read: what is validated is what is hashed."""
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise OpeningRefused(f"no {what} at {path}")
    data = path.read_bytes()
    try:
        content = json.loads(data)
    except ValueError as error:
        raise OpeningRefused(f"{what} does not parse: {error}") from None
    if not isinstance(content, dict):
        raise OpeningRefused(f"{what} is not an object")
    return content, sha_bytes(data)


def read_json(path: Path, what: str) -> dict:
    return _record(path, what)[0]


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


def sat_dev_manifests(paths: Paths) -> list[str]:
    root = sat_extract.manifest_root(paths.data_dir, "dev")
    return [f"$AWR_DATA_DIR/{p.relative_to(paths.data_dir).as_posix()}" for p in sorted(root.glob("*.jsonl"))]


def pinned_bytes(paths: Paths, frozen: dict, key: str) -> bytes:
    """One read of a pinned file: what is checked is what the caller consumes."""
    path = paths.file(key)
    data = path.read_bytes() if path.is_file() else None
    if data is None or sha_bytes(data) != frozen["files"].get(key):
        raise OpeningRefused(f"{key}: not the file the freeze pins")
    return data


def sat_dev_entries(paths: Paths, frozen: dict) -> dict[str, dict]:
    """The rows of the pinned manifests of the development crops, from the bytes that match their pin."""
    out = {}
    for key in sorted(k for k in frozen["files"] if _SAT_DEV_KEY.fullmatch(k)):
        for line in pinned_bytes(paths, frozen, key).decode().splitlines():
            with suppress(ValueError):  # a line torn by a power cut, as ``sat_extract`` reads them
                row = json.loads(line)
                if isinstance(row, dict) and "part" in row:
                    out[row["part"]] = row
    return out


def check_wind_events(paths: Paths, frozen: dict) -> None:
    """The wind events the code resolves are those of the checked bytes of E4.  ``wind_event`` keeps each one for
    the rest of the process, so a later change of the file is not read."""
    data = pinned_bytes(paths, frozen, E4_KEY)
    for site in PHASE7_AIRPORTS:
        if site in crosswind.PREFERENTIAL:
            continue
        try:
            pinned = crosswind_spain.effective_event(site, io.BytesIO(data))
        except (KeyError, ValueError) as error:
            raise OpeningRefused(f"{E4_KEY}: no wind event for {site}: {error!r}") from None
        if pinned != wind_event(site):
            raise OpeningRefused(f"{site}: the wind event in use is not that of the pinned {E4_KEY}")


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
         "LAT_SAT_min", "n_star_rung", "rival", "models", "references", "predictor", "satellite", "amendments_sha256")


def allowed_key(key) -> bool:
    """A file the freeze may pin: G0 annex, fit inventory, references of the artefact cut, model artefacts and
    their manifest, or a manifest (never a part) of the satellite custody."""
    if not isinstance(key, str):
        return False
    if key in _FIXED_KEYS or _SAT_KEY.fullmatch(key) or _SAT_DEV_KEY.fullmatch(key):
        return True
    return bool(_MODEL_KEY.fullmatch(key)) and "custody" not in key.lower().split("/")


def check_keys(paths: Paths, frozen: dict) -> None:
    """Every path the freeze names, before any of them is opened."""
    bad = []
    satellite = frozen["satellite"]
    entries = [frozen["predictor"], *([satellite["factory"]] if satellite["branch"] != "none" else [])]
    bad += [f"entry {e!r} not allowed" for e in entries if not isinstance(e, str) or not _ENTRY.fullmatch(e)]
    code = list(frozen["code_sha256"])
    bad += [f"code path {name!r} not allowed" for name in code
            if not _CODE_KEY.fullmatch(name) or "custody" in name.lower().split("/")]
    bad += [f"file path {key!r} not allowed" for key in frozen["files"] if not allowed_key(key)]
    if bad:
        raise OpeningRefused(f"opening refused; {sorted(bad)}")
    for name in dict.fromkeys([*REQUIRED_CODE, PROTOCOL, *AMENDMENTS, *code]):
        plain_file(paths.repo, name)
    for key in frozen["files"]:
        if key.startswith("$AWR_DATA_DIR/"):
            plain_file(paths.data_dir, key.removeprefix("$AWR_DATA_DIR/"))
        else:
            plain_file(paths.repo, key)
    if paths.custody_manifest.is_symlink() or paths.allowlist.is_symlink():
        raise OpeningRefused("the custody manifest or the allow-list is a link")


def check_frozen(paths: Paths) -> tuple[dict, bytes]:
    """Every pin of ``frozen_choices.json``; nothing of custody is opened.

    Keys beyond those of :func:`pins`: ``mode`` ("final" in the real layout, "synthetic" elsewhere); ``files``
    (key -> SHA-256), which must hold the G0 annex, ``fit_inventory.csv``, ``artefacts.json`` (see
    :func:`_check_artefacts`), the manifest of the references, the record of the causal A0 fog and the AIP runway
    file and ETOPO subset (:data:`AIP_KEY`, :data:`ETOPO_KEY`), the wind event of each airport (:data:`E4_KEY`) and,
    with satellite, the manifests of the custody and of the development crops, with ``sat_dev_parts``, the development
    parts that counted at the freeze;
    ``n_star_rung`` and ``rival`` per hazard; ``models`` {hazard: {model id: [file keys]}}; ``references``
    {climatology, persistence, maps: file key}; ``predictor`` "module:factory"; ``satellite``
    {"branch": "none"} or {"branch", "factory": "module:factory", "slot_anchor"}.
    """
    check_paths(paths)
    if paths.frozen.is_symlink() or not paths.frozen.is_file():
        raise OpeningRefused("no frozen_choices.json: the test is opened only after the freeze (G3)")
    raw = paths.frozen.read_bytes()
    try:
        frozen = json.loads(raw)
        missing = [key for key in _KEYS if key not in frozen]
    except (ValueError, TypeError) as error:
        raise OpeningRefused(f"frozen_choices.json is malformed: {error!r}") from None
    if missing:
        raise OpeningRefused(f"frozen_choices.json lacks {missing}")
    bad = []
    try:
        check_keys(paths, frozen)
        mode = "final" if paths == REAL else "synthetic"
        if frozen["mode"] != mode:
            bad.append(f"mode {frozen['mode']!r} in a {mode} layout")
        satellite = frozen["satellite"]
        with_satellite = satellite["branch"] != "none"
        entries = [frozen["predictor"], *([satellite["factory"]] if with_satellite else [])]
        if with_satellite and not satellite.get("slot_anchor"):
            bad.append("satellite slot_anchor")
        if with_satellite and sat_dev_manifests(paths) and not isinstance(frozen.get("sat_dev_parts"), list):
            bad.append("sat_dev_parts: the development crops that count are not listed")
        current = pins(paths)
        for key in ("schema", "protocol_sha256", "amendment_sha256", "custody_manifest_sha256", "allowlist_sha256",
                    "contrast_inventory_sha256", "bootstrap", "environment", "LAT_METAR_min", "LAT_SAT_min"):
            if frozen[key] != current[key]:
                bad.append(key)
        code = frozen["code_sha256"]
        required = [*REQUIRED_CODE, *FREEZE_CODE, *(entry_file(e) for e in entries)]
        pinned = frozen["amendments_sha256"]
        if not isinstance(pinned, dict) or set(pinned) != set(AMENDMENTS):
            bad.append("amendments_sha256 is not the full set of amendments and annexes")
        else:
            bad += [f"amendment {name}" for name, digest in pinned.items()
                    if not (paths.repo / name).is_file() or sha(paths.repo / name) != digest]
        bad += [f"code {name} not pinned" for name in required if name not in code]
        bad += [f"code {name}" for name, digest in code.items()
                if not (paths.repo / name).is_file() or sha(paths.repo / name) != digest]
        files = frozen["files"]
        bad += [f"file {key}" for key, digest in files.items()
                if not paths.file(key).is_file() or sha(paths.file(key)) != digest]
        used = [ANNEX_KEY, INVENTORY_KEY, ARTEFACTS_KEY, REFS_MANIFEST_KEY, FOG_A0_KEY, AIP_KEY, ETOPO_KEY, E4_KEY]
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
        references = {name: frozen["references"][name] for name in REFERENCES}
        bad += [f"reference {name} is not the one of the cut 2025-01-01" for name, key in references.items()
                if key != REFERENCE_KEYS[name]]
        used += references.values()
        if with_satellite:
            used += sat_manifests(paths) + sat_dev_manifests(paths)
        bad += [f"file {key} not pinned" for key in sorted(set(used) - set(files))]
        if not bad:
            bad = [*_check_annex(paths, frozen), *_check_inventory(paths, frozen), *_check_artefacts(paths, frozen),
                   *_check_references(paths, frozen)]
    except (KeyError, TypeError, AttributeError, ValueError, OSError) as error:
        raise OpeningRefused(f"frozen_choices.json or one of its inputs is malformed: {error!r}") from None
    if bad:
        raise OpeningRefused(f"opening refused; mismatches: {sorted(bad)}")
    return frozen, raw


def _check_annex(paths: Paths, frozen: dict) -> list[str]:
    """The G0 annex is complete and fixes what was frozen.  Beyond the keys of ``scripts/phase8_refs.py`` it holds
    ``rival`` {hazard: "D_B" | "D_A0"} and ``rival_coverage`` {hazard: {airport: {archive, test, window: bool}}},
    the structural coverage of D_B (protocol 13.2)."""
    module = _refs_script()
    path = paths.file(ANNEX_KEY)
    try:
        module.lat_metar_from_annex(path)
    except module.Refused as error:
        raise OpeningRefused(str(error)) from None
    annex = json.loads(path.read_bytes())
    bad = []
    for hazard in evaluate.HAZARDS:
        rival = (annex.get("rival") or {}).get(hazard)
        coverage = (annex.get("rival_coverage") or {}).get(hazard)
        if rival != frozen["rival"][hazard]:
            bad.append(f"rival {hazard} differs from the G0 annex")
        if (not isinstance(coverage, dict) or set(coverage) != set(PHASE7_AIRPORTS)
                or any(set(row) != {"archive", "test", "window"} or any(type(v) is not bool for v in row.values())
                       for row in coverage.values())):
            bad.append(f"G0 annex: rival_coverage of {hazard}")
            continue
        covered = {site for site, row in coverage.items() if row["test"]}
        if rival == "D_A0" and covered:
            bad.append(f"rival {hazard}: D_A0 only if D_B exists at no airport")
        if rival == "D_B" and not covered:
            bad.append(f"rival {hazard}: D_B exists at no airport of the test")
        if covered & set(PROSPECTIVE_ONLY):
            bad.append(f"G0 annex: D_B of {hazard} declared in the test where it does not exist")
    branch = frozen["satellite"]["branch"]
    if annex["satellite_branch"] != branch:
        bad.append("satellite branch differs from the G0 annex")
    elif branch != "none" and utc(frozen["satellite"]["slot_anchor"]) != utc(annex["slot_grid"]["scan_end_anchor"]):
        bad.append("satellite slot_anchor differs from the G0 annex")
    return bad


def _check_inventory(paths: Paths, frozen: dict) -> list[str]:
    """Every pinned model and reference is a fit of the closed inventory at the cut, and no fit goes past it."""
    rows = pd.read_csv(paths.file(INVENTORY_KEY), dtype=str, keep_default_na=False)
    at_cut = rows.loc[rows["cut"] == f"{ARTEFACT_CUT:%Y-%m-%d}"]
    bad = [f"fit inventory: no {item} at the cut" for item in
           ("reference_C", "reference_P", "mapping_D_B", "mapping_D_A0") if item not in set(at_cut["item"])]
    fits = set(zip(at_cut["item"], at_cut["variant"], at_cut["hazard"]))
    for hazard in evaluate.HAZARDS:
        if frozen["n_star_rung"][hazard] != "a":
            bad += [f"fit inventory: no final refit of {hazard} {model}" for model in frozen["models"][hazard]
                    if ("final_refit", VARIANTS[model], hazard) not in fits]
    for period in set(rows["fit_period"]) - {""}:
        end = utc(period.split("..")[-1])
        if end >= ARTEFACT_CUT:
            bad.append(f"fit inventory: a fit reaches {period}, past the cut")
    return bad


def _check_artefacts(paths: Paths, frozen: dict) -> list[str]:
    """``artefacts.json``, written at the freeze, says what each weight file is:
    ``{"schema": "awr-phase8-artefacts-v1", "artefacts": [{"key", "sha256", "hazard", "variant", "rung", "config",
    "cut"}]}``.  Every file of every pinned model must be listed once as the fit of that hazard and variant at the
    cut, with the configuration of a ladder fit of the inventory, the same for all variants of a rung."""
    manifest = json.loads(paths.file(ARTEFACTS_KEY).read_bytes())
    rows = manifest.get("artefacts", [])
    listed = {row["key"]: row for row in rows}
    bad = []
    if manifest.get("schema") != ARTEFACTS_SCHEMA:
        bad.append("artefacts: unknown schema")
    if len(listed) != len(rows):
        bad.append("artefacts: a file is listed twice")
    inventory = pd.read_csv(paths.file(INVENTORY_KEY), dtype=str, keep_default_na=False)
    grid = inventory.loc[inventory["item"] == "ladder"]
    chosen: dict[tuple, str] = {}
    for hazard in evaluate.HAZARDS:
        needed = set(COMPONENTS[frozen["n_star_rung"][hazard]])
        if not needed:
            continue
        for model, keys in frozen["models"][hazard].items():
            found = set()
            for key in keys:
                row = listed.get(key)
                if row is None:
                    bad.append(f"artefacts: {key} is not listed")
                    continue
                rung = row["rung"]
                found.add(rung)
                if (row["hazard"], row["variant"], row["cut"]) != (hazard, VARIANTS[model], f"{ARTEFACT_CUT:%Y-%m-%d}"):
                    bad.append(f"artefacts: {key} is not the fit of {hazard} {model} at the cut")
                if row["sha256"] != frozen["files"][key]:
                    bad.append(f"artefacts: {key} is not the file listed")
                config = json.dumps(row["config"], sort_keys=True)
                if config not in set(grid.loc[(grid["hazard"] == hazard) & (grid["rung"] == rung), "config"]):
                    bad.append(f"artefacts: {key} has a configuration that is not in the fit inventory")
                if chosen.setdefault((hazard, rung), config) != config:
                    bad.append(f"artefacts: {key}: the variants of rung ({rung}) of {hazard} share one configuration")
            if found != needed:
                bad.append(f"artefacts: {hazard} {model} holds rungs {sorted(found)}, N* needs {sorted(needed)}")
    return bad


def _check_references(paths: Paths, frozen: dict) -> list[str]:
    """The manifest of the references: their cut, latency, protocol, code, files and the last date of every input."""
    manifest = json.loads(paths.file(REFS_MANIFEST_KEY).read_bytes())
    bad = []
    if utc(manifest["cut"]) != ARTEFACT_CUT:
        bad.append("references: not the cut 2025-01-01")
    if manifest["lat_metar_min"] != LAT_METAR_MIN:
        bad.append("references: LAT_METAR")
    if manifest.get("protocol_sha256") != frozen["protocol_sha256"]:
        bad.append("references: built under another protocol")
    bad += [f"references: {name} is not that of their manifest" for name, key in REFERENCE_KEYS.items()
            if manifest["files"].get(key.rsplit("/", 1)[1]) != frozen["files"][key]]
    code = manifest["code_sha256"]
    bad += [f"references: built with another {name}" for name in code if code[name] != frozen["code_sha256"].get(
        f"awr/nowcast/{name}")]
    if not code:
        bad.append("references: no code SHA-256")
    for part in ("climatology", "persistence", "maps"):
        for name, span in manifest[part].items():
            if span["last"] is not None and utc(span["last"]) >= ARTEFACT_CUT:
                bad.append(f"references: {part} {name} has inputs up to {span['last']}, past the cut")
    return bad


def _check_g4(g4: dict, frozen_sha256: str) -> None:
    if (g4.get("gate") != "G4" or g4.get("authorized") is not True or g4.get("frozen_sha256") != frozen_sha256
            or not str(g4.get("authorized_by") or "").strip() or not str(g4.get("date") or "").strip()):
        raise OpeningRefused("the G4 authorisation does not cover these frozen choices")


def check_gates(paths: Paths, frozen_sha256: str, seal: Callable[[], str] | None = None) -> dict:
    """G3 (with the rehearsal of these very choices), the G4 authorisation and the protocol seal.  Each record is
    read once; the SHA-256 returned is that of the bytes validated.

    ``seal`` replaces the real seal verification only outside the real layout.
    """
    g3, g3_sha = _record(paths.g3, "G3 record")
    if g3.get("gate") != "G3" or g3.get("passed") is not True or g3.get("frozen_sha256") != frozen_sha256:
        raise OpeningRefused("the G3 record does not pass these frozen choices")
    rehearsal, rehearsal_sha = _record(paths.rehearsal, "opening rehearsal")
    if (rehearsal_sha != g3.get("rehearsal_sha256") or rehearsal.get("frozen_sha256") != frozen_sha256
            or rehearsal.get("status") != "completed"):
        raise OpeningRefused("the rehearsal of G3 is not a completed one of these frozen choices")
    g4, g4_sha = _record(paths.g4, "G4 authorisation")
    _check_g4(g4, frozen_sha256)
    if seal is not None and paths == REAL:
        raise OpeningRefused("the real opening verifies the real protocol seal")
    digest = (seal or _real_seal)()
    if digest != sha(paths.repo / PROTOCOL):
        raise OpeningRefused("the sealed protocol is not the one on disk")
    if _record(paths.g4, "G4 authorisation")[1] != g4_sha:
        raise OpeningRefused("the G4 authorisation changed while it was being checked")
    return {"g3_sha256": g3_sha, "g4_sha256": g4_sha, "rehearsal_sha256": rehearsal_sha}


def _refs_script():
    import importlib.util

    spec = importlib.util.spec_from_file_location("phase8_refs", REPO / "scripts/phase8_refs.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _real_seal(**where) -> str:
    """The seals of amendment A1.2 as the official fit checks them: DigiCert over the pre-registration and over
    A1.  ``where`` is for tests."""
    module = _refs_script()
    try:
        return module.check_seal(**where)
    except module.Refused as error:
        raise OpeningRefused(str(error)) from None


def check_resources(paths: Paths, resources: Callable | None = None) -> None:
    disk, ram = (resources or sat_extract._resources)(paths.data_dir)
    if ram < MIN_RAM_BYTES or disk < MIN_DISK_BYTES:
        raise OpeningRefused(f"not enough room to open: free RAM {ram / 1e9:.2f} GB, free disk {disk / 1e9:.2f} GB")


@contextmanager
def custody_lock(paths: Paths):
    """The lock under which ``scripts/phase8_sat_extract.py`` extracts, verifies and closes the custody."""
    with sat_extract.exclusive(sat_extract.state_root(paths.data_dir)) as alone:
        if not alone:
            raise OpeningRefused("the satellite extraction or its verification holds the custody lock")
        yield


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


def satellite_entries(paths: Paths, frozen: dict) -> dict[str, dict]:
    """``{part: row}`` of the pinned satellite manifests, each read once and checked against the freeze.  The
    opening takes them with the custody lock held and uses these same rows to the end."""
    if frozen["satellite"]["branch"] == "none":
        return {}
    keys = sat_manifests(paths)
    if set(keys) != {key for key in frozen["files"] if _SAT_KEY.fullmatch(key)}:
        raise OpeningRefused("the satellite manifests are not those of the freeze")
    entries = {}
    for key in keys:
        data = plain_file(paths.data_dir, key.removeprefix("$AWR_DATA_DIR/")).read_bytes()
        if sha_bytes(data) != frozen["files"][key]:
            raise OpeningRefused(f"{key} is not that of the freeze")
        for line in data.decode().splitlines():
            with suppress(ValueError):  # a line torn by a power cut, as sat_extract reads them
                row = json.loads(line)
                if isinstance(row, dict) and "part" in row:
                    entries[row["part"]] = row
    return entries


def check_custody_closed(paths: Paths, frozen: dict, start=TEST_START, stop=TEST_END,
                         entries: dict | None = None) -> None:
    """Every custody input of the test exists and is locked.  Only ``stat``: no byte of it is read."""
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
        entries = satellite_entries(paths, frozen) if entries is None else entries
        out = sat_extract.output_root(paths.data_dir, "custody")
        for name, row in entries.items():
            if row["size"] < 0:  # excluded by the extraction
                continue
            part = out / name
            if not part.is_file() or part.stat().st_size != row["size"]:
                problems.append(f"satellite part {name} missing or changed")
            elif part.stat().st_mode & 0o777:
                problems.append(f"satellite part {name} unlocked")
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
    """THE guard of custody: called before any custody path is resolved or opened.  The authorisation on disk must
    still say what was authorised, and its SHA-256 must be that of the reservation."""
    if type(order) is not Order:
        raise OpeningRefused("reading the custody needs the phase 8 opening order")
    paths = order.paths
    check_paths(paths)
    try:
        record = read_json(paths.opened, "opening record")
        g4, g4_sha = _record(paths.g4, "G4 authorisation")
        _check_g4(g4, order.frozen_sha256)
        holds = (record.get("status") in OPEN_STATUSES and record.get("frozen_sha256") == order.frozen_sha256
                 and record.get("g4_sha256") == order.g4_sha256 == g4_sha
                 and sha(paths.frozen) == order.frozen_sha256)
    except (OpeningRefused, OSError):
        holds = False
    if not holds:
        raise OpeningRefused("the opening order no longer holds")
    return order


def _publish_new(path: Path, content: dict) -> None:
    """Atomic, exclusive and durable: ``path`` appears complete or not at all, and never over another."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.new")
    try:
        with open(temp, "wb") as handle:
            handle.write((json.dumps(content, indent=2, sort_keys=True) + "\n").encode())
            handle.flush()
            os.fsync(handle.fileno())
        os.link(temp, path)
    except FileExistsError:
        raise OpeningRefused("the test was already opened or reserved") from None
    finally:
        temp.unlink(missing_ok=True)
    sat_extract._fsync_dir(path.parent)


def reserve(paths: Paths, raw: bytes, seal: Callable[[], str] | None = None) -> Order:
    """Check the gates and publish ``test_opened.json``, before any custody byte is read."""
    check_paths(paths)
    digest = sha_bytes(raw)
    if paths.opened.exists():
        raise OpeningRefused(f"the test was already opened or reserved ({paths.opened})")
    if sha(paths.frozen) != digest:
        raise OpeningRefused("frozen_choices.json changed after the check")
    record = {"opened_utc": now(), "status": "reserved", "frozen_sha256": digest, "pid": os.getpid(),
              **check_gates(paths, digest, seal)}
    _publish_new(paths.opened, record)
    return require(Order(paths, record, _KEY))


def _to_resume(paths: Paths, raw: bytes, seal) -> dict:
    """The record of an interrupted opening, only with the same choices and a G4 that still holds."""
    check_paths(paths)
    record = read_json(paths.opened, "opening record to resume")
    if record.get("status") not in OPEN_STATUSES:
        raise OpeningRefused("the opening is completed: nothing to resume")
    digest = sha_bytes(raw)
    gates = check_gates(paths, digest, seal)
    if record.get("frozen_sha256") != digest or record.get("g4_sha256") != gates["g4_sha256"]:
        raise OpeningRefused("the frozen choices or the authorisation differ from those of the reservation")
    return record


def relock(paths: Paths) -> None:
    """Close (mode 000) the custody file that an abrupt end left open: the one the record names, no other.  It
    needs no authorisation because it opens and reads nothing; call it with the locks held."""
    check_paths(paths)
    if not paths.opened.is_file():
        return
    record = read_json(paths.opened, "opening record")
    rel = record.get("unlocked")
    if not rel:
        return
    parts = sat_extract.output_root(paths.data_dir, "custody").relative_to(paths.data_dir).as_posix()
    known = {entry["path"] for entry in custody_files(paths).values()}
    known |= {f"{parts}/{name}" for name in sat_extract.manifest_entries(paths.data_dir, "custody")}
    if rel not in known:
        raise OpeningRefused(f"the record names an open file that is not of the custody: {rel}")
    path = plain_file(paths.data_dir, rel)
    if path.is_file():
        os.chmod(path, 0)
    write_json(paths.opened, {**record, "unlocked": None,
                              "relocked": [*record.get("relocked", []), {"utc": now(), "path": rel}]})


def reopen(paths: Paths, raw: bytes, reason: str, seal: Callable[[], str] | None = None) -> Order:
    """Resume an interrupted opening with the same choices and the same authorisation; the reason is recorded."""
    if not reason.strip():
        raise OpeningRefused("--resume needs a reason")
    record = _to_resume(paths, raw, seal)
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
    if sha_bytes(data) != digest:
        raise OpeningRefused(f"{path.name}: does not match its custody manifest")
    return data


class Custody:
    """The only reader of 2025+ labels and satellite crops."""

    def __init__(self, order: Order, satellite: dict | None = None):
        """``satellite``: the rows of :func:`satellite_entries`."""
        self.order = require(order)
        self.entries = satellite

    def _read(self, rel: str, digest: str) -> bytes:
        """One closed file: authorisation checked, its name written down, read and closed again."""
        paths = require(self.order).paths
        path = plain_file(paths.data_dir, rel)
        record_step(self.order, unlocked=rel)  # on disk before the file is readable
        data = _read_locked(path, digest)
        record_step(self.order, unlocked=None)
        return data

    def metar(self, site: str) -> bytes:
        """The parquet of the closed METAR of one airport."""
        paths = require(self.order).paths
        entry = custody_files(paths)[site]
        return self._read(entry["path"], entry["sha256"])

    def satellite(self) -> dict[str, dict]:
        """``{slot: record}`` of the closed crops."""
        paths = require(self.order).paths
        if self.entries is None:
            raise OpeningRefused("the satellite custody is read only through the manifests captured for the opening")
        out = sat_extract.output_root(paths.data_dir, "custody").relative_to(paths.data_dir).as_posix()
        return sat_records(
            {name: row for name, row in self.entries.items() if row["size"] >= 0},
            lambda name, digest: self._read(f"{out}/{name}", digest),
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

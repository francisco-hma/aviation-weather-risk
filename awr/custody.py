"""Phase 7 (Spain network), block M1: custody of the closed 2025+ test, the development allow-list, the
as-of METAR reader and the four-time split rule (plan v4, sections 2.2 and 2.3).

Nothing here reads a weather value or an event.  The custody step decides on ONE time column per file
(``valid`` for METAR, ``init_time`` for the ensemble files) and copies the other columns as opaque record
batches; files that are entirely on one side of the cut are moved as bytes.  Only SHA-256 digests, file
sizes and the number of DEVELOPMENT rows are recorded; nothing about the content of the closed side.

* :func:`assign_tramo` -- the split rule: a case belongs to a period (tramo) only when its four times
  (initialisation, availability, valid time, end of the observation window) all fall in it; a case
  with a time on each side of a cut is ``purged_<cut>``.  No extra embargo band.
* :func:`run_custody` -- the physical partition at :data:`TEST_START` of the files of the ten new
  airports (``metar/``, ``metar_ext/``, the raw IEM CSVs and the monthly ``ens/`` and ``ens_fog/``
  files): the closed side goes to ``$AWR_DATA_DIR/phase7/custody/`` (folders 0700, files 000) with its
  SHA-256 in ``results/phase7/custody_manifest.json``.  A file pinned by the manifest of a closed phase
  (``metar/LEZL.parquet`` and the ``ens_fog/{ifs,gefs}/LEZL`` months, phase 3) is never moved or split;
  one with rows on or after the cut stays out of the allow-list.
  Idempotent: run it again whenever new files arrive.
* :class:`DevReader` -- development code opens ONLY the files of ``dev_inputs_allowlist.json`` (path
  and SHA-256; the bytes are hashed before they are parsed).  There is no deny-list: any other path fails.
* :class:`AsofReader` -- the METAR reports a case may use: ``valid + LAT_METAR <= t_cut``.  It reads the
  custody only with the opening order (``results/phase7/test_opened.json`` naming the SHA-256 of
  ``frozen_choices.json``), re-checked at every read.
"""
from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Iterable
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

import awr  # noqa: F401  (sets SSL_CERT_FILE)
from awr.config import DATA_DIR
from awr.fog import ISSUES
from awr.pipeline import LATENCY_H

# --------------------------------------------------------------------------- constants (plan v4, 2.2-2.3)
REPO_ROOT = Path(__file__).resolve().parent.parent
RESULTS = REPO_ROOT / "results" / "phase7"
MANIFEST_PATH = RESULTS / "custody_manifest.json"
ALLOWLIST_PATH = RESULTS / "dev_inputs_allowlist.json"
FROZEN_PATH = RESULTS / "frozen_choices.json"
OPENED_PATH = RESULTS / "test_opened.json"

PROSPECTIVE_ONLY = ("LEMD", "LEMG")  # every year already seen (phases 1-3): no custody, prospective only
NEW_AIRPORTS = ("LEBL", "LEPA", "LEAL", "GCLP", "GCTS", "GCXO", "LEVC", "LEZL", "LEBB", "LEIB")
PHASE7_AIRPORTS = (*PROSPECTIVE_ONLY, *NEW_AIRPORTS)

TEST_START = pd.Timestamp("2025-01-01", tz="UTC")  # the physical cut
TEST_END = pd.Timestamp("2026-12-01", tz="UTC")  # exclusive: observation window ends 2026-11-30 23:59 or before
CUTS = tuple(pd.Timestamp(c, tz="UTC") for c in ("2022-01-01", "2023-01-01", "2024-01-01", "2025-01-01"))
FINAL_REFIT_CUTS = (TEST_START,)  # the 2020-2024 refit recovers the 2022/2023/2024 crossings, never 2025's
LAT_METAR = pd.Timedelta(minutes=10)  # (†) assumed IEM report latency: the archive gives observation times only
WIND_AVAIL_H = max(LATENCY_H["ifs"], LATENCY_H["gefs"])  # D + 07:40: the IFS + GEFS pool waits for IFS
FOG_AVAIL_H = ISSUES["morning"]["issue_h"]  # R + 07:40
FOG_NIGHT_H = (0, 12)  # target night: 00-12 UTC of R + k

TRAMOS = ("aprendizaje", "test", "tierra_de_nadie", "prospectivo")
ENS_ROOTS = ("ens", "ens_fog")
TIME_COLUMN = {"metar": "valid", "ens": "init_time"}


class CustodyError(RuntimeError):
    """Development code would touch the closed test, or the custody record does not hold."""


# --------------------------------------------------------------------------- the four-time rule
def _utc(t) -> pd.DatetimeIndex:
    """Timestamps as a UTC DatetimeIndex; naive input is taken as UTC."""
    v = pd.to_datetime(t)
    d = pd.DatetimeIndex([v]) if v is pd.NaT or isinstance(v, pd.Timestamp) else pd.DatetimeIndex(v)
    d = d.tz_localize("UTC") if d.tz is None else d.tz_convert("UTC")
    return d.as_unit("ns")


def _cut_label(b: pd.Timestamp) -> str:
    return f"purged_{b.strftime('%Y-%m-%d') if b == b.normalize() else b.isoformat()}"


def assign_tramo(init, avail, valid, obs_end, cuts: Iterable = CUTS, freeze=None):
    """Period of each case by its four times, or ``purged_<cut>`` (plan v4, 2.2).

    A time ``t`` is on the far side of a boundary ``b`` when ``t >= b``.  A case whose earliest and latest
    times straddle a boundary is purged with respect to it (the earliest such boundary is named): it is
    neither trained nor scored on either side.  Boundaries: ``cuts`` (default the four cuts; the final
    2020-2024 refit passes :data:`FINAL_REFIT_CUTS`) plus the period limits, which always purge: the test
    start (2025-01-01), the test end (2026-12-01 00 UTC: the test takes every case whose observation
    window ends on 2026-11-30 at 23:59 or before) and, when given, the ``freeze``.  No extra embargo.

    Scalars give a ``str``; array-likes give an object ndarray.  Naive times are taken as UTC.
    """
    times = [_utc(x) for x in (init, avail, valid, obs_end)]
    n = max(len(t) for t in times)
    if any(len(t) not in (1, n) for t in times):
        raise ValueError("init, avail, valid and obs_end must have the same length")
    m = np.vstack([np.broadcast_to(t.asi8, (n,)) for t in times])
    if (m == pd.NaT.value).any():
        raise ValueError("a case without one of its four times cannot be assigned")
    lo, hi = m.min(axis=0), m.max(axis=0)
    freeze_ts = None if freeze is None else _utc(freeze)[0]
    if freeze_ts is not None and freeze_ts < TEST_END:
        raise ValueError("the freeze cannot precede the end of the test")
    bounds = {_utc(c)[0] for c in cuts} | {TEST_START, TEST_END}
    if freeze_ts is not None:
        bounds.add(freeze_ts)
    out = np.full(n, "", dtype=object)
    out[lo < TEST_START.value] = "aprendizaje"
    out[(lo >= TEST_START.value) & (lo < TEST_END.value)] = "test"
    late = lo >= TEST_END.value
    if freeze_ts is None:
        out[late] = "tierra_de_nadie"
    else:
        out[late & (lo < freeze_ts.value)] = "tierra_de_nadie"
        out[late & (lo >= freeze_ts.value)] = "prospectivo"
    for b in sorted(bounds, reverse=True):  # the earliest crossed boundary is written last, so it wins
        out[(lo < b.value) & (hi >= b.value)] = _cut_label(b)
    scalar = all(np.ndim(x) == 0 or isinstance(x, (str, pd.Timestamp)) for x in (init, avail, valid, obs_end))
    return out[0] if scalar and n == 1 else out


def wind_times(day, lead_h) -> tuple[pd.Timestamp, pd.Timestamp, pd.Timestamp, pd.Timestamp]:
    """(init, availability, valid, end of observation window) of a wind case: run day ``day`` 00 UTC,
    available at D + 07:40, valid at D + ``lead_h`` (9..72 h every 3 h); the observed window is
    (valid - 3 h, valid] (``awr.crosswind.observed_series``), so it ends at the valid time."""
    init = _utc(day)[0].normalize()
    valid = init + pd.Timedelta(hours=float(lead_h))
    return init, init + pd.Timedelta(hours=WIND_AVAIL_H), valid, valid


def fog_times(run_day, night: int) -> tuple[pd.Timestamp, pd.Timestamp, pd.Timestamp, pd.Timestamp]:
    """(init, availability, valid, end of observation window) of a fog case: run day R 00 UTC, morning
    issue at R + 07:40, target night 00-12 UTC of R + ``night`` (N1 = 1, N2 = 2); the window ends at 12 UTC."""
    if night not in (1, 2):
        raise ValueError("night must be 1 (N1) or 2 (N2)")
    init = _utc(run_day)[0].normalize()
    start = init + pd.Timedelta(days=night, hours=FOG_NIGHT_H[0])
    return init, init + pd.Timedelta(hours=FOG_AVAIL_H), start, init + pd.Timedelta(days=night, hours=FOG_NIGHT_H[1])


# --------------------------------------------------------------------------- paths and files
def custody_dir(data_dir: Path = DATA_DIR) -> Path:
    return Path(data_dir) / "phase7" / "custody"


def dev_dir(data_dir: Path = DATA_DIR) -> Path:
    return Path(data_dir) / "phase7" / "dev"


def custody_log_path(data_dir: Path = DATA_DIR) -> Path:
    return Path(data_dir) / "phase7" / "custody_log.jsonl"


def test_part_rel(rel: str) -> str:
    """Custody-relative path of the closed part of a split file."""
    p = Path(rel)
    return (p.parent / f"{p.stem}.from{TEST_START:%Y-%m-%d}{p.suffix}").as_posix()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _read_json(path: Path, default):
    path = Path(path)
    return json.loads(path.read_text()) if path.is_file() else default


def _write_json(path: Path, obj) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, sort_keys=True) + "\n")
    tmp.replace(path)


def _now() -> str:
    return pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds")


def _custody_mkdir(path: Path, data_dir: Path) -> None:
    """Create ``path`` (a folder inside the custody) and make every folder from the custody root down 0700."""
    root = custody_dir(data_dir)
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(root, 0o700)
    for parent in [path, *path.parents]:
        if parent == root or root not in parent.parents:
            break
        os.chmod(parent, 0o700)


def _lock(path: Path) -> None:
    os.chmod(path, 0o000)


PHASE3_COMBINED_ENS_FOG = "ens_fog (combined, sorted, per-file sha256)"


def closed_phase_inputs(results_root: Path = REPO_ROOT / "results", data_dir: Path = DATA_DIR) -> dict[str, dict]:
    """``{relative path: {"sha256": ..., "pinned_by": [...]}}`` of every input listed in the manifests of
    the other phases (``inputs`` dicts and ``files`` lists of ``results/phase*/*.json``).  These files are
    never moved or split by phase 7.

    Phase 3 pins its ensemble months by one combined digest over ``ens_fog/{ifs,gefs}/{site}/*.parquet``
    of the sites of its METAR inputs (``scripts/phase3_fog.py input_manifest``): every such file present
    is taken as pinned (no per-file digest: ``sha256`` is None)."""
    out: dict[str, dict] = {}
    for f in sorted(Path(results_root).glob("phase*/*.json")):
        if f.parent.name == "phase7":
            continue
        try:
            m = json.loads(f.read_text())
        except (json.JSONDecodeError, OSError):
            continue
        if not isinstance(m, dict):
            continue
        name = f.relative_to(Path(results_root).parent).as_posix()
        pins: list[tuple[str, str | None, str]] = []  # (relative path, sha256 or None, pinned by)
        ins = m.get("inputs")
        if isinstance(ins, dict):
            for k, v in ins.items():
                if k == PHASE3_COMBINED_ENS_FOG:
                    continue
                sha = v if isinstance(v, str) else v.get("sha256") if isinstance(v, dict) else None
                pins.append((k, sha, name))
        files = m.get("files")
        if isinstance(files, list):
            pins += [(x["path"], x.get("sha256"), name) for x in files if isinstance(x, dict) and "path" in x]
        if isinstance(ins, dict) and PHASE3_COMBINED_ENS_FOG in ins:
            sites = {
                k.split("/")[-1].removesuffix(".parquet").removesuffix("_open")
                for k, _, _ in pins
                if k.startswith(("metar/", "phase3/metar_split/")) and k.endswith(".parquet")
            }
            by = f"{name} ({PHASE3_COMBINED_ENS_FOG})"
            for site in sorted(sites):
                for model in ("ifs", "gefs"):
                    for q in sorted((Path(data_dir) / "ens_fog" / model / site).glob("*.parquet")):
                        pins.append((q.relative_to(data_dir).as_posix(), None, by))
        for rel, sha, by in pins:
            e = out.setdefault(rel, {"sha256": sha, "pinned_by": []})
            if by not in e["pinned_by"]:
                e["pinned_by"].append(by)
    return out


# --------------------------------------------------------------------------- the split of one file
def _side_masks(path: Path, column: str):
    """(before-cut mask, row count) from ONE time column; nulls go to the closed side."""
    col = pq.read_table(path, columns=[column])[column]
    cut = pa.scalar(TEST_START.to_pydatetime(), type=col.type)
    before = pc.fill_null(pc.less(col, cut), False)
    return before, len(col)


def _write_part(pf: pq.ParquetFile, mask, out: Path) -> int:
    """Copy the rows of ``pf`` selected by ``mask`` as opaque record batches; returns the row count."""
    tmp = out.with_name(out.name + ".tmp")
    w = pq.ParquetWriter(tmp, pf.schema_arrow, compression="zstd")
    rows = start = 0
    for batch in pf.iter_batches():
        m = mask.slice(start, batch.num_rows)
        start += batch.num_rows
        part = batch.filter(m)
        if part.num_rows:
            w.write_batch(part)
            rows += part.num_rows
    w.close()
    tmp.replace(out)
    return rows


def split_file(src: Path, column: str, dev_out: Path, test_out: Path) -> dict:
    """Split ``src`` at :data:`TEST_START` on ``column``: rows before the cut to ``dev_out``, the rest to
    ``test_out`` (locked 000 once hashed).  Only the development row count is returned."""
    before, n = _side_masks(src, column)
    pf = pq.ParquetFile(src)
    dev_out.parent.mkdir(parents=True, exist_ok=True)
    n_dev = _write_part(pf, before, dev_out)
    n_test = _write_part(pf, pc.invert(before), test_out)
    if n_dev + n_test != n:  # integrity only: the closed count is neither kept nor logged
        raise CustodyError(f"{src}: the two parts do not add up to the source")
    test_sha = sha256_file(test_out)
    _lock(test_out)
    return {
        "dev": {"path": None, "rows": n_dev, "bytes": dev_out.stat().st_size, "sha256": sha256_file(dev_out)},
        "test": {"bytes": test_out.stat().st_size, "sha256": test_sha},
    }


# --------------------------------------------------------------------------- custody run
def _kind(rel: str) -> str:
    return "ens" if rel.split("/", 1)[0] in ENS_ROOTS else "metar"


def _ens_month_ok(path: Path, label: str) -> bool:
    """True when every ``init_time`` of the file falls in the month of its name (checked on the
    initialisation column only)."""
    col = pq.read_table(path, columns=["init_time"])["init_time"]
    if len(col) == 0:
        return True
    mm = pc.min_max(col)
    lo, hi = mm["min"].as_py(), mm["max"].as_py()
    if lo is None or pc.any(pc.is_null(col)).as_py():
        return False
    m0 = pd.Timestamp(f"{label}-01", tz="UTC")
    m1 = m0 + pd.offsets.MonthBegin(1)
    return bool(pd.Timestamp(lo) >= m0 and pd.Timestamp(hi) < m1)


def custody_candidates(data_dir: Path = DATA_DIR) -> list[str]:
    """Relative paths of every file of the ten new airports that the custody rule examines."""
    d = Path(data_dir)
    rels: list[str] = []
    for icao in NEW_AIRPORTS:
        for rel in (f"metar/{icao}.parquet", f"metar_ext/{icao}.parquet", f"metar_ext/metar/{icao}.parquet"):
            if (d / rel).is_file():
                rels.append(rel)
        for raw in ("metar/raw", "metar_ext/metar/raw"):
            for p in sorted((d / raw).glob(f"{icao}_*.csv")):
                rels.append(p.relative_to(d).as_posix())
        for root in ENS_ROOTS:
            for p in sorted((d / root).glob(f"*/{icao}/*.parquet")):
                rels.append(p.relative_to(d).as_posix())
    return [r for r in rels if not (d / r).is_symlink()]  # links are neither moved nor followed


def _raw_year(rel: str) -> int:
    return int(Path(rel).stem.rsplit("_", 1)[1])


def _log(data_dir: Path, rec: dict) -> None:
    p = custody_log_path(data_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a") as fh:
        fh.write(json.dumps({"utc": _now(), **rec}, sort_keys=True) + "\n")


def _empty_manifest() -> dict:
    return {
        "plan": "awr-notes/mejoras-dirigidas-plan-v4.md, 2.2-2.3 (block M1)",
        "data_dir": "AWR_DATA_DIR",
        "custody_dir": "phase7/custody",
        "test_start": TEST_START.isoformat(),
        "rule": (
            "closed side = METAR with valid >= test_start, raw IEM CSVs of years >= 2025, ensemble rows with "
            "init_time >= test_start; decided on that one column; ten new airports; files pinned by a "
            "closed phase are left in place"
        ),
        "entries": {},
        "exceptions": {},
    }


def _totals(man: dict) -> dict:
    files = bytes_ = 0
    for e in man["entries"].values():
        for part in ("original", "test"):
            if part in e:
                files += 1
                bytes_ += e[part]["bytes"]
    return {"custody_files": files, "custody_bytes": bytes_}


def _resolve_entry(rel: str, e: dict, d: Path) -> str:
    """Re-run of a file already in the manifest: finish an interrupted move, drop an identical re-download,
    refuse a changed one."""
    src = d / rel
    orig = custody_dir(d) / e["original"]["path"]
    if not src.exists():
        if not orig.exists():
            raise CustodyError(f"{rel}: in the custody manifest but neither in custody nor at the source")
        return "in_custody"
    if sha256_file(src) != e["original"]["sha256"]:
        raise CustodyError(
            f"{rel}: a different file appeared at the source after custody; the coordinator decides (not moved)"
        )
    if orig.exists():
        src.unlink()  # identical bytes already in custody (e.g. a re-pull with rsync --ignore-existing)
        _log(d, {"path": rel, "op": "duplicate_removed", "sha256": e["original"]["sha256"]})
        return "duplicate_removed"
    _custody_mkdir(orig.parent, d)
    os.replace(src, orig)
    _lock(orig)
    _log(d, {"path": rel, "op": "move_completed", "sha256": e["original"]["sha256"]})
    return "move_completed"


def run_custody(
    data_dir: Path = DATA_DIR,
    manifest_path: Path = MANIFEST_PATH,
    results_root: Path = REPO_ROOT / "results",
) -> dict:
    """Idempotent custody pass over :func:`custody_candidates`.  Returns ``{relative path: action}``.

    * entirely before the cut: left in place (allow-listed by :func:`build_allowlist`);
    * entirely after (raw CSV of a year >= 2025, ensemble month with every init >= the cut): moved whole;
    * mixed: split -- development part to ``phase7/dev/<path>``, closed part to
      ``custody/<path>.from2025-01-01``, and the original moved whole to ``custody/<path>`` (so its digest
      still matches the download manifest);
    * pinned by a closed phase: left in place and recorded under ``exceptions``; allow-listed only when
      entirely before the cut.
    """
    d = Path(data_dir)
    man = _read_json(manifest_path, None) or _empty_manifest()
    closed = closed_phase_inputs(results_root, data_dir)
    actions: dict[str, str] = {}

    month_checked, month_mismatch = 0, []

    for rel in custody_candidates(d):
        if rel in closed:  # pinned by a closed phase: hashed (bytes only), never moved or split
            sha = sha256_file(d / rel)
            if closed[rel]["sha256"] and sha != closed[rel]["sha256"]:
                raise CustodyError(f"{rel}: its digest no longer matches the closed phase that pins it")
            pre = _entirely_before_cut(d / rel)
            man["exceptions"][rel] = {
                "sha256": sha, "bytes": (d / rel).stat().st_size, "pinned_by": closed[rel]["pinned_by"],
                "status": "left in place, not split (plan v4, 2.3); "
                + ("entirely before the cut: allow-listed by the rule" if pre
                   else "has rows on or after the cut: never in the allow-list"),
            }
            actions[rel] = "exception_closed_phase"
            continue
        if rel in man["entries"]:
            actions[rel] = _resolve_entry(rel, man["entries"][rel], d)
            _write_json(manifest_path, man)
            continue
        src = d / rel
        if src.suffix == ".csv":
            if _raw_year(rel) < TEST_START.year:
                actions[rel] = "development_in_place"
                continue
            side = "after"
        else:
            column = TIME_COLUMN[_kind(rel)]
            before, n = _side_masks(src, column)
            n_before = int(pc.sum(before).as_py() or 0)
            side = "before" if n_before == n else "after" if n_before == 0 else "mixed"
        entry: dict = {"kind": _kind(rel) if src.suffix != ".csv" else "metar_raw", "created_utc": _now()}
        if _kind(rel) == "ens" and src.suffix != ".csv":
            entry["init_month_matches_name"] = _ens_month_ok(src, Path(rel).stem)
            month_checked += 1
            if not entry["init_month_matches_name"]:
                month_mismatch.append(rel)
        if side == "before":
            actions[rel] = "development_in_place"
            continue
        sha, size = sha256_file(src), src.stat().st_size
        entry["original"] = {"path": rel, "sha256": sha, "bytes": size}
        if side == "mixed":
            dev_out = dev_dir(d) / rel
            test_out = custody_dir(d) / test_part_rel(rel)
            _custody_mkdir(test_out.parent, d)
            parts = split_file(src, TIME_COLUMN[_kind(rel)], dev_out, test_out)
            parts["dev"]["path"] = dev_out.relative_to(d).as_posix()
            entry["dev"] = parts["dev"]
            entry["test"] = {"path": test_part_rel(rel), **parts["test"]}
            entry["split_on"] = TIME_COLUMN[_kind(rel)]
        man["entries"][rel] = entry
        _write_json(manifest_path, man)  # recorded before the original moves: a crash is finished on re-run
        orig = custody_dir(d) / rel
        _custody_mkdir(orig.parent, d)
        os.replace(src, orig)
        _lock(orig)
        actions[rel] = "split" if side == "mixed" else "moved"
        _log(d, {"path": rel, "op": actions[rel], "sha256": sha, "bytes": size})

    man["ens_init_month_check"] = {
        "source": (
            "scripts/fetch_spain_airports.py run_ens: the month label comes from awr.sources.dynamical.month_windows "
            "and awr.sources.dynamical_fog.extract_fog_points keeps inits in [first, last + 1 day); checked again "
            "per file on the init_time column (files examined in this pass)"
        ),
        "files_checked_this_pass": month_checked,
        "mismatched_this_pass": month_mismatch,
        "mismatched_ever": sorted(set(man.get("ens_init_month_check", {}).get("mismatched_ever", [])) | set(month_mismatch)),
        "action_if_mismatched": "the file is split on init_time, never on its name",
    }
    man["totals"] = _totals(man)
    man["updated_utc"] = _now()
    _write_json(manifest_path, man)
    return actions


def verify_custody(data_dir: Path = DATA_DIR, manifest_path: Path = MANIFEST_PATH) -> dict:
    """Re-hash every custody file against the manifest (each is opened 0400 for the hash and locked again)
    and every development part.  Returns file and byte counts; raises on any mismatch."""
    d = Path(data_dir)
    man = _read_json(manifest_path, None)
    if man is None:
        raise CustodyError("no custody manifest")
    root = custody_dir(d)
    n = b = 0
    for rel, e in man["entries"].items():
        for part in ("original", "test"):
            if part not in e:
                continue
            p = root / e[part]["path"]
            os.chmod(p, 0o400)
            try:
                ok = sha256_file(p) == e[part]["sha256"]
            finally:
                _lock(p)
            if not ok:
                raise CustodyError(f"custody file {e[part]['path']} does not match the manifest")
            if (p.stat().st_mode & 0o777) != 0:
                raise CustodyError(f"custody file {e[part]['path']} is not locked")
            n += 1
            b += e[part]["bytes"]
        if "dev" in e and sha256_file(d / e["dev"]["path"]) != e["dev"]["sha256"]:
            raise CustodyError(f"development part of {rel} does not match the manifest")
        if (d / rel).exists():
            raise CustodyError(f"{rel}: back at the source; run the custody pass")
    for rel, e in man.get("exceptions", {}).items():
        if sha256_file(d / rel) != e["sha256"]:
            raise CustodyError(f"{rel}: the pinned file changed")
    for p in [root, *[q for q in root.rglob("*") if q.is_dir()]]:
        if (p.stat().st_mode & 0o777) != 0o700:
            raise CustodyError(f"custody folder {p} is not 0700")
    return {"custody_files": n, "custody_bytes": b}


# --------------------------------------------------------------------------- allow-list
def _allow_rule(d: Path, man: dict, closed: dict) -> dict[str, dict]:
    """The files the development code may open, by rule: the development parts of the split files and the
    ensemble months of the twelve airports whose inits are all before the cut."""
    out: dict[str, dict] = {}
    for rel, e in man["entries"].items():
        if "dev" in e:
            icao = next((a for a in PHASE7_AIRPORTS if a in Path(rel).name or f"/{a}/" in rel), None)
            out[e["dev"]["path"]] = {"kind": f"{e['kind']}_dev", "icao": icao, "source": rel}
    for icao in PHASE7_AIRPORTS:
        for root in ENS_ROOTS:
            for p in sorted((d / root).glob(f"*/{icao}/*.parquet")):
                rel = p.relative_to(d).as_posix()
                if p.is_symlink():
                    continue  # links are never followed into the list
                if rel in man["entries"] or Path(rel).stem >= f"{TEST_START:%Y-%m}":
                    continue
                before, n = _side_masks(p, "init_time")
                if int(pc.sum(before).as_py() or 0) != n:
                    continue  # an init at or after the cut: never allow-listed in place
                out[rel] = {"kind": root, "icao": icao, "model": p.parent.parent.name, "month": p.stem,
                            "init_month_matches_name": _ens_month_ok(p, p.stem)}
    return out


def _entirely_before_cut(path: Path) -> bool:
    """True for a parquet file whose time column (``valid`` or ``init_time``) is entirely before the cut."""
    if path.suffix != ".parquet" or not path.is_file() or path.is_symlink():
        return False
    rel_kind = "ens" if path.parent.parent.parent.name in ENS_ROOTS else "metar"
    before, n = _side_masks(path, TIME_COLUMN[rel_kind])
    return int(pc.sum(before).as_py() or 0) == n


def _refuse(rel: str, d: Path, man: dict, closed: dict) -> None:
    """A pinned file of a closed phase enters the list only when it is entirely before the cut (it is
    never moved or split, so one with closed-side rows stays out: today ``metar/LEZL.parquet``)."""
    p = (d / rel).resolve()
    root = custody_dir(d).resolve()
    if p == root or root in p.parents:
        raise CustodyError(f"{rel}: inside the custody")
    if rel in closed and not _entirely_before_cut(d / rel):
        raise CustodyError(f"{rel}: pinned by a closed phase ({', '.join(closed[rel]['pinned_by'])})")
    if rel in man["entries"]:
        raise CustodyError(f"{rel}: a custody source")
    if d.resolve() not in p.parents:
        raise CustodyError(f"{rel}: outside the data directory")


def build_allowlist(
    data_dir: Path = DATA_DIR,
    manifest_path: Path = MANIFEST_PATH,
    allowlist_path: Path = ALLOWLIST_PATH,
    results_root: Path = REPO_ROOT / "results",
    extra: dict[str, str] | None = None,
) -> dict:
    """(Re)write ``dev_inputs_allowlist.json`` from the rule plus the explicit additions (``extra``:
    ``{relative path: reason}``, kept across rebuilds).  Every file is hashed now.  Returns the list."""
    d = Path(data_dir)
    man = _read_json(manifest_path, None) or _empty_manifest()
    closed = closed_phase_inputs(results_root, data_dir)
    old = _read_json(allowlist_path, {})
    extras = {**old.get("extra", {}), **{k: {"reason": v, "added_utc": _now()} for k, v in (extra or {}).items()}}
    files = _allow_rule(d, man, closed)
    for rel, meta in extras.items():
        if len(str(meta.get("reason", "")).strip()) < 10:
            raise CustodyError(f"{rel}: an allow-list addition needs a reason of at least 10 characters")
        files[rel] = {"kind": "extra", "reason": meta["reason"]}
    for rel, meta in files.items():
        _refuse(rel, d, man, closed)
        p = d / rel
        meta["sha256"] = sha256_file(p)
        meta["bytes"] = p.stat().st_size
    files = dict(sorted(files.items()))
    if old.get("files") == files and old.get("extra", {}) == extras:
        return old
    out = {
        "plan": "awr-notes/mejoras-dirigidas-plan-v4.md, 2.3 (block M1)",
        "data_dir": "AWR_DATA_DIR",
        "rule": (
            "development parts of the split files of the ten new airports, plus the ensemble months of the "
            "twelve airports whose inits are all before 2025-01-01; nothing else opens (no deny-list)"
        ),
        "generated_utc": _now(),
        "n_files": len(files),
        "files": files,
        "extra": extras,
    }
    _write_json(allowlist_path, out)
    return out


# --------------------------------------------------------------------------- development reader
class DevReader:
    """Opens only the files of the allow-list.  Each file is read into memory, hashed, compared with the
    allow-list and only then parsed, so what is parsed is what was checked."""

    def __init__(self, allowlist: Path = ALLOWLIST_PATH, data_dir: Path = DATA_DIR):
        self.data_dir = Path(data_dir)
        al = _read_json(allowlist, None)
        if not al or "files" not in al:
            raise CustodyError(f"no development allow-list at {allowlist}; run scripts/phase7_custody.py run")
        self.files: dict[str, dict] = al["files"]

    def _rel(self, path) -> str:
        p = Path(path)
        p = (p if p.is_absolute() else self.data_dir / p).resolve()
        root = self.data_dir.resolve()
        if root not in p.parents:
            raise CustodyError(f"{path}: outside the data directory")
        rel = p.relative_to(root).as_posix()
        if rel not in self.files:
            raise CustodyError(f"{path}: not in the development allow-list")
        return rel

    def read_bytes(self, path) -> bytes:
        rel = self._rel(path)
        data = (self.data_dir / rel).read_bytes()
        if hashlib.sha256(data).hexdigest() != self.files[rel]["sha256"]:
            raise CustodyError(f"{rel}: does not match the SHA-256 of the allow-list")
        return data

    def read_parquet(self, path, columns=None) -> pd.DataFrame:
        return pq.read_table(pa.BufferReader(self.read_bytes(path)), columns=columns).to_pandas()

    def metar_path(self, icao: str) -> str:
        hits = [r for r, m in self.files.items() if m.get("kind") == "metar_dev" and m.get("icao") == icao]
        if len(hits) != 1:
            raise CustodyError(f"{icao}: {len(hits)} development METAR files in the allow-list (need 1)")
        return hits[0]

    def metar(self, icao: str, columns=None) -> pd.DataFrame:
        """Development METAR of a new airport: reports with ``valid`` before 2025-01-01."""
        return self.read_parquet(self.metar_path(icao), columns=columns)

    def ens(self, model: str, icao: str, month: str, root: str = "ens") -> pd.DataFrame:
        rel = f"{root}/{model}/{icao}/{month}.parquet"
        dev = f"phase7/dev/{rel}"
        return self.read_parquet(dev if dev in self.files else rel)


# --------------------------------------------------------------------------- opening order and as-of reader
class OpeningOrder:
    """Proof that the test was opened: ``test_opened.json`` naming the SHA-256 of ``frozen_choices.json``.
    Made only by :func:`authorize_opening`; re-checked on disk at every custody read."""

    __slots__ = ("frozen", "opened", "frozen_sha256")

    def __init__(self, frozen: Path, opened: Path, frozen_sha256: str, _key: object = None):
        if _key is not _ORDER_KEY:
            raise CustodyError("an opening order is made only by awr.custody.authorize_opening")
        self.frozen, self.opened, self.frozen_sha256 = Path(frozen), Path(opened), frozen_sha256


_ORDER_KEY = object()


def _order_digest(frozen: Path, opened: Path) -> str | None:
    frozen, opened = Path(frozen), Path(opened)
    if not (frozen.is_file() and opened.is_file()):
        return None
    try:
        rec = json.loads(opened.read_text())
    except (json.JSONDecodeError, OSError):
        return None
    digest = sha256_file(frozen)
    return digest if isinstance(rec, dict) and rec.get("frozen_sha256") == digest else None


def authorize_opening(frozen: Path = FROZEN_PATH, opened: Path = OPENED_PATH) -> OpeningOrder:
    digest = _order_digest(frozen, opened)
    if digest is None:
        raise CustodyError("no opening order: the custody is read only after the freeze, with test_opened.json")
    return OpeningOrder(frozen, opened, digest, _key=_ORDER_KEY)


def require_opening(order, what: str) -> None:
    """THE guard of the custody: called before any custody path is resolved or opened."""
    if not isinstance(order, OpeningOrder) or _order_digest(order.frozen, order.opened) != order.frozen_sha256:
        raise CustodyError(f"{what}: reading the custody needs the opening order")


class AsofReader:
    """METAR reports a case may consume: ``valid + LAT_METAR <= t_cut``.

    When ``t_cut - LAT_METAR`` is before the cut every eligible report is in the development part, read
    through :class:`DevReader`; otherwise the closed part is needed and is read only with the opening order
    (the evaluator's).  :meth:`provenance` gives the two columns kept per case and arm."""

    def __init__(
        self,
        order: OpeningOrder | None = None,
        manifest: Path = MANIFEST_PATH,
        allowlist: Path = ALLOWLIST_PATH,
        data_dir: Path = DATA_DIR,
        lat: pd.Timedelta = LAT_METAR,
    ):
        self.order, self.manifest, self.data_dir, self.lat = order, Path(manifest), Path(data_dir), lat
        self.dev = DevReader(allowlist, data_dir)
        self._cache: dict[str, pd.DataFrame] = {}

    def read_custody(self, rel: str) -> bytes:
        """Bytes of one custody file (path relative to the custody), checked against the manifest."""
        require_opening(self.order, rel)
        man = _read_json(self.manifest, None) or {}
        digest = next(
            (e[p]["sha256"] for e in man.get("entries", {}).values() for p in ("original", "test")
             if p in e and e[p]["path"] == rel),
            None,
        )
        if digest is None:
            raise CustodyError(f"{rel}: not in the custody manifest")
        p = custody_dir(self.data_dir) / rel
        os.chmod(p, 0o400)
        try:
            data = p.read_bytes()
        finally:
            _lock(p)
        if hashlib.sha256(data).hexdigest() != digest:
            raise CustodyError(f"{rel}: does not match the custody manifest")
        return data

    def _full(self, icao: str) -> pd.DataFrame:
        if icao not in self._cache:
            dev_rel = self.dev.metar_path(icao)
            source = self.dev.files[dev_rel]["source"]
            dev = self.dev.metar(icao)
            test = pq.read_table(pa.BufferReader(self.read_custody(test_part_rel(source)))).to_pandas()
            full = pd.concat([dev, test], ignore_index=True)
            self._cache[icao] = full.sort_values("valid", kind="stable", ignore_index=True)
        return self._cache[icao]

    def metar(self, icao: str, t_cut) -> pd.DataFrame:
        t_cut = _utc(t_cut)[0]
        limit = t_cut - self.lat
        if limit < TEST_START:
            df = self.dev.metar(icao)
        else:
            require_opening(self.order, f"METAR {icao} as of {t_cut}")
            df = self._full(icao)
        return df[df["valid"] <= limit].reset_index(drop=True)

    def provenance(self, reports: pd.DataFrame) -> tuple[pd.Timestamp, pd.Timestamp]:
        """``(obs_time_max, avail_assumed)``: the latest observation consumed and that time + LAT_METAR."""
        t = reports["valid"].max() if len(reports) else pd.NaT
        return t, (t + self.lat if pd.notna(t) else pd.NaT)

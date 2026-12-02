"""Phase 7, block M6: the prospective pipeline (plan v4, section 9): manifest of every pass, registry of lost
passes, the keys file for the blind counter, usable blocks and the measure of label delays.

A manifest ``manifest/{risk}/{YYYYMMDD}.json`` seals, for one pass:

* the case keys (airport or cell, level, pass, lead or night) and the time limit of each case (9.2);
* the probability of A0 (A0p aloft), B and C in every case, and of any other arm with a row in the inventory
  (an arm that is not sealed can only be descriptive);
* the inference hash of every arm, the hashes of the code and of the inputs, and the generation time.

Icing and turbulence (9.3) seal the grid instead of listing cases: the manifest then names the parquet of the
pass (``init_time, lead_h, level_hpa, lat, lon, arm, p``) by SHA-256; the parquet carries the probabilities.

THIS module reads probabilities.  The blind counter (``awr.prospective_blind``) must not import it.
"""
from __future__ import annotations

import json
import math
import os
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from awr.prospective_common import (
    KEY_COLUMNS,
    MATURATION_DAYS,
    OPTIONAL_ARMS,
    REQUIRED_ARMS,
    TRUTH_OF,
    WINDOW_DAYS,
    ProspectiveError,
    assert_keys_schema,
    block_of,
    block_table,  # noqa: F401  (re-exported: usable blocks live with the shared rules)
    blocks_reportable,  # noqa: F401
    cadence_schedule,
    case_deadline,
    check_risk,
    eligible_mask,
    inference_hash,
    is_sha256,
    iso,
    pass_date_str,
    read_json,
    sha256_bytes,
    sha256_file,
    usable_blocks,  # noqa: F401
    utc,
    write_json,
)

SCHEMA = 1
GRID_COLUMNS = ("init_time", "lead_h", "level_hpa", "lat", "lon", "arm", "p")
GRID_RISKS = ("icing", "turbulence")
MISSED_CAUSES = ("source_unavailable", "quota", "pipeline_error", "machine_off", "receipt_failed", "other")


# =========================================================================== arms
@dataclass(frozen=True)
class ArmRef:
    """One arm of a pass: its name and the inference hash it was served with."""

    name: str
    inference_sha256: str
    kind: str = "model"  # "model" | "reference" (C and P are frozen tables)

    def __post_init__(self):
        if not is_sha256(self.inference_sha256):
            raise ProspectiveError(f"arm {self.name}: not a SHA-256 hex digest")


def arm_from_artifact(path: Path | str, name: str | None = None) -> ArmRef:
    """An arm from an A0 artifact of ``results/phase7/a0/`` (the hash is checked against the content)."""
    art = json.loads(Path(path).read_text())
    h = art.get("inference_sha256")
    if h != inference_hash(art):
        raise ProspectiveError(f"{path}: its inference hash does not match its content")
    return ArmRef(name or art.get("arm", "A0"), h)


def arms_block(arms: Iterable[ArmRef]) -> dict:
    out = {}
    for a in arms:
        if a.name in out:
            raise ProspectiveError(f"arm {a.name} given twice")
        out[a.name] = {"inference_sha256": a.inference_sha256, "kind": a.kind}
    return out


# =========================================================================== manifest
def manifest_relpath(risk: str, pass_date) -> str:
    return f"manifest/{check_risk(risk)}/{pass_date_str(pass_date)}.json"


def _check_probs(risk: str, probs: dict, where: str) -> dict:
    need = REQUIRED_ARMS[risk]
    missing = [a for a in need if a not in probs]
    if missing:
        raise ProspectiveError(f"{where}: arms without probability: {missing}")
    extra = [a for a in probs if a not in need and a not in OPTIONAL_ARMS]
    if extra:
        raise ProspectiveError(f"{where}: arms not in the inventory: {extra}")
    out = {}
    for a, p in probs.items():
        p = float(p)
        if not math.isfinite(p) or not 0.0 <= p <= 1.0:
            raise ProspectiveError(f"{where}: probability of {a} is not in [0, 1]: {p}")
        out[a] = p
    return out


def _case_record(risk: str, init: pd.Timestamp, c: dict) -> dict:
    valid = utc(c["valid_time"])
    lead = c.get("lead_h")
    if risk != "fog":
        if lead is None or valid != init + pd.Timedelta(hours=float(lead)):
            raise ProspectiveError(f"case {c.get('site')}: valid time is not init + lead")
    elif valid < init:
        raise ProspectiveError(f"case {c.get('site')}: the night is before the pass")
    rec = {
        "site": str(c["site"]),
        "level": None if c.get("level") is None else int(c["level"]),
        "init_time": iso(init),
        "lead_h": None if lead is None else int(lead),
        "valid_time": iso(valid),
        "deadline": iso(case_deadline(risk, valid)),
        "p": _check_probs(risk, c["p"], f"case {c['site']} {iso(valid)}"),
    }
    for extra in ("event", "night"):
        if c.get(extra) is not None:
            rec[extra] = c[extra]
    return rec


def build_manifest(
    risk: str,
    init_time,
    cases: Iterable[dict],
    arms: Iterable[ArmRef],
    code_sha256: dict,
    input_sha256: dict,
    *,
    generated_at=None,
    day0=None,
    grid: dict | None = None,
) -> dict:
    """The manifest of one pass.  ``cases``: dicts with ``site, level, lead_h, valid_time, p={arm: prob}``
    (plus ``event`` / ``night`` when they apply).  Grid risks pass ``grid`` (see :func:`grid_reference`) and no cases."""
    check_risk(risk)
    init = utc(init_time)
    if init != init.normalize():
        raise ProspectiveError("a pass is initialised at 00 UTC")
    arms_d = arms_block(arms)
    missing = [a for a in REQUIRED_ARMS[risk] if a not in arms_d]
    if missing:
        raise ProspectiveError(f"the manifest does not seal the inference hash of: {missing}")
    for name, d in (("code_sha256", code_sha256), ("input_sha256", input_sha256)):
        if not d or not all(is_sha256(v) for v in d.values()):
            raise ProspectiveError(f"{name}: needs at least one entry and every value a SHA-256")
    gen = utc(generated_at if generated_at is not None else pd.Timestamp.now(tz="UTC"))
    recs = [_case_record(risk, init, c) for c in cases]
    keys = [(r["site"], r["level"], r["lead_h"], r.get("event"), r.get("night")) for r in recs]
    if len(set(keys)) != len(keys):
        raise ProspectiveError("duplicate case keys in the manifest")
    if grid is None and not recs:
        raise ProspectiveError("a manifest without cases and without a grid seals nothing")
    if grid is not None and risk not in GRID_RISKS:
        raise ProspectiveError("only icing and turbulence seal a grid (plan 9.3)")
    man = {
        "schema": SCHEMA,
        "risk": risk,
        "pass_date": pass_date_str(init),
        "init_time": iso(init),
        "generated_at": iso(gen),
        "truth": TRUTH_OF[risk],
        "arms": arms_d,
        "code_sha256": dict(sorted(code_sha256.items())),
        "input_sha256": dict(sorted(input_sha256.items())),
        "cases": recs,
    }
    if day0 is not None:
        man["day0"] = iso(day0)
        man["block"] = block_of(init, day0)
    if grid is not None:
        man["grid"] = grid
    return man


def grid_reference(path: Path | str, rel: str) -> dict:
    """The seal of a grid parquet (plan 9.3): its path, rows and SHA-256, after checking the schema."""
    import pyarrow.parquet as pq

    sch = pq.read_schema(path)
    if tuple(sch.names) != GRID_COLUMNS:
        raise ProspectiveError(f"grid columns must be exactly {GRID_COLUMNS}; got {tuple(sch.names)}")
    if str(sch.field("p").type) != "float":
        raise ProspectiveError("the grid keeps p as float32")
    return {"path": rel, "rows": pq.ParquetFile(path).metadata.num_rows, "sha256": sha256_file(path)}


def write_manifest(root: Path | str, man: dict) -> tuple[str, str]:
    """Write ``manifest/{risk}/{YYYYMMDD}.json`` under ``root`` (the receipts working copy).  A manifest is never
    overwritten: writing the same bytes again is a no-op, different bytes is an error.  Returns (relpath, sha256)."""
    rel = manifest_relpath(man["risk"], man["pass_date"])
    path = Path(root) / rel
    data = json.dumps(man, indent=1, sort_keys=True, allow_nan=False).encode() + b"\n"
    if path.exists():
        if path.read_bytes() != data:
            raise ProspectiveError(f"{rel} already exists with other content: a sealed manifest is never changed")
        return rel, sha256_bytes(data)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return rel, sha256_bytes(data)


def read_manifest(path: Path | str) -> dict:
    """Read a manifest and re-check what can be re-checked offline (schema, arms, deadlines)."""
    man = json.loads(Path(path).read_text())
    if man.get("schema") != SCHEMA:
        raise ProspectiveError(f"{path}: unknown manifest schema")
    risk = check_risk(man["risk"])
    missing = [a for a in REQUIRED_ARMS[risk] if a not in man["arms"]]
    if missing:
        raise ProspectiveError(f"{path}: arms without a sealed inference hash: {missing}")
    for r in man["cases"]:
        if r["deadline"] != iso(case_deadline(risk, r["valid_time"])):
            raise ProspectiveError(f"{path}: a case deadline does not follow the plan 9.2 rule")
        _check_probs(risk, r["p"], f"{path} {r['site']}")
    return man


def list_manifests(root: Path | str, risk: str) -> list[Path]:
    return sorted((Path(root) / "manifest" / check_risk(risk)).glob("*.json"))


# =========================================================================== lost passes
def expected_passes(
    risk: str, day0, until=None, schedule: list[tuple] | None = None
) -> list[pd.Timestamp]:
    """The pass dates expected from day 0 until ``until`` (default: the 322nd day), under a cadence schedule
    ``[(start, cadence_h), ...]`` (default: the risk's cadence).  Plan 9.1: a change to 72 h rules from the next block."""
    risk = check_risk(risk)
    d0 = utc(day0).normalize()
    end = utc(until).normalize() if until is not None else d0 + pd.Timedelta(days=WINDOW_DAYS - 1)
    sched = cadence_schedule(risk, d0, schedule)
    out, t = [], d0
    while t <= end:
        out.append(t)
        step = [c for s, c in sched if s <= t][-1]
        t = t + pd.Timedelta(hours=step)
    return out


def missed_path(root: Path | str, risk: str) -> Path:
    return Path(root) / "missed_passes" / f"{check_risk(risk)}.json"


def register_missed(root: Path | str, risk: str, pass_date, cause: str, detail: str, recorded_at=None) -> dict:
    """Append a lost pass, with its cause, to the registry kept in the receipts repository (plan 9.2)."""
    if cause not in MISSED_CAUSES:
        raise ProspectiveError(f"cause must be one of {MISSED_CAUSES}")
    if not detail.strip():
        raise ProspectiveError("a lost pass needs a written cause")
    pd_str = pass_date_str(pass_date)
    if (Path(root) / manifest_relpath(risk, pd_str)).exists():
        raise ProspectiveError(f"the pass {pd_str} has a manifest: it was not lost")
    path = missed_path(root, risk)
    rows = read_json(path, [])
    if any(r["pass_date"] == pd_str for r in rows):
        raise ProspectiveError(f"the pass {pd_str} is already in the registry")
    rec = {
        "risk": risk,
        "pass_date": pd_str,
        "cause": cause,
        "detail": detail.strip(),
        "recorded_at": iso(recorded_at if recorded_at is not None else pd.Timestamp.now(tz="UTC")),
    }
    rows.append(rec)
    rows.sort(key=lambda r: r["pass_date"])
    write_json(path, rows)
    return rec


def unaccounted_passes(root: Path | str, risk: str, day0, until, schedule=None) -> list[str]:
    """Expected passes (up to ``until``) with neither a manifest nor an entry in the lost-pass registry."""
    have = {p.stem for p in list_manifests(root, risk)}
    lost = {r["pass_date"] for r in read_json(missed_path(root, risk), [])}
    return [pass_date_str(t) for t in expected_passes(risk, day0, until, schedule)
            if pass_date_str(t) not in have and pass_date_str(t) not in lost]


# =========================================================================== keys without probabilities
def keys_from_manifest(man: dict, manifest_sha256: str, root: Path | str | None = None) -> pd.DataFrame:
    """The keys of the cases of a manifest: no arm and no probability, only :data:`KEY_COLUMNS`."""
    rows = []
    if man.get("grid"):
        import pyarrow.parquet as pq

        gp = Path(root or ".") / man["grid"]["path"]
        if sha256_file(gp) != man["grid"]["sha256"]:
            raise ProspectiveError(f"{gp}: does not match the grid seal of the manifest")
        g = pq.read_table(gp, columns=["init_time", "lead_h", "level_hpa", "lat", "lon"]).to_pandas()  # never p
        g = g.drop_duplicates()
        init = pd.to_datetime(g["init_time"], utc=True)
        valid = init + pd.to_timedelta(g["lead_h"].astype(float), unit="h")
        deadline = valid - pd.Timedelta(hours=1)  # PIREP: valid time - 1 h (grid risks verify on PIREP only)
        rows = pd.DataFrame({
            "site": [f"{a:.1f},{b:.1f}" for a, b in zip(g["lat"], g["lon"])],
            "level": g["level_hpa"].astype("Int64"),
            "init_time": init.map(iso), "lead_h": g["lead_h"].astype("Int64"),
            "valid_time": valid.map(iso), "deadline": deadline.map(iso),
        })
    else:
        rows = pd.DataFrame([{k: r.get(k) for k in ("site", "level", "init_time", "lead_h", "valid_time", "deadline", "event", "night")}
                             for r in man["cases"]])
        rows["level"] = rows["level"].astype("Int64")
        rows["lead_h"] = rows["lead_h"].astype("Int64")
        for c in ("event", "night"):
            if rows[c].isna().all():
                rows = rows.drop(columns=c)
    rows["pass_date"] = man["pass_date"]
    rows["manifest_sha256"] = manifest_sha256
    assert_keys_schema(rows.columns)
    return rows


def write_keys(root: Path | str, risk: str, out_dir: Path | str) -> tuple[Path, str]:
    """Rebuild ``keys/{risk}.parquet`` from every manifest of the risk (the pipeline writes it apart, plan 9.2).
    The file is made read-only (0444) and holds no probability.  Returns (path, sha256)."""
    frames = []
    for p in list_manifests(root, risk):
        frames.append(keys_from_manifest(read_manifest(p), sha256_file(p), root))
    if not frames:
        raise ProspectiveError(f"no manifests for {risk}")
    keys = pd.concat(frames, ignore_index=True)
    keys = keys[[c for c in KEY_COLUMNS if c in keys.columns]]
    assert_keys_schema(keys.columns)
    out = Path(out_dir) / f"{risk}.parquet"
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        os.chmod(out, 0o644)
    keys.to_parquet(out, index=False)
    os.chmod(out, 0o444)
    return out, sha256_file(out)


def coverage_by_lead(keys: pd.DataFrame, receipt_times: dict) -> pd.DataFrame:
    """Plan 9.2: the cases that lose K7 because their deadline precedes the receipt (the 9 h wind lead has its
    deadline at 06 UTC) are published by lead.  Columns: lead_h, n, confirmatory, share."""
    k = keys.copy()
    k["ok"] = eligible_mask(k, receipt_times)
    g = k.groupby("lead_h", dropna=False)["ok"].agg(["size", "sum"]).rename(columns={"size": "n", "sum": "confirmatory"})
    g["share"] = g["confirmatory"] / g["n"]
    return g.reset_index()


# =========================================================================== delay measure (plan 9.1 maturation)
FLOOR_COVERAGE = 0.99  # (†) share of the labels that must be available at the floor for the floor to hold


def measure_delays(frame: pd.DataFrame, kind: str, floor_coverage: float = FLOOR_COVERAGE) -> dict:
    """Delay between the time of an observation and the moment the source published it (``obs_time``,
    ``first_seen``), and the share available after 3, 7 and 30 days.

    ``kind`` is ``metar``, ``pirep`` or ``sounding``; each has a provisional maturation floor of 3, 7 and 30 days
    (plan 9.1, (†)).  Reads only the two time columns, never a value.  PIREP and soundings are closed after the
    freeze: their frames come from the labels of the development period or from the opening itself, never from a
    download made during the window."""
    if kind not in MATURATION_DAYS:
        raise ProspectiveError(f"kind must be one of {tuple(MATURATION_DAYS)}")
    if frame.empty:
        raise ProspectiveError("no observations to measure")
    delay_h = (pd.to_datetime(frame["first_seen"], utc=True) - pd.to_datetime(frame["obs_time"], utc=True)).dt.total_seconds() / 3600
    if (delay_h < 0).any():
        raise ProspectiveError("an observation was seen before it was made")
    cov = {d: float((delay_h <= 24 * d).mean()) for d in (3, 7, 30)}
    floor = MATURATION_DAYS[kind]
    suggested = next((d for d in (3, 7, 30) if cov[d] >= floor_coverage), None)
    return {
        "kind": kind,
        "n": int(len(delay_h)),
        "median_h": float(np.median(delay_h)),
        "p95_h": float(np.quantile(delay_h, 0.95)),
        "p99_h": float(np.quantile(delay_h, 0.99)),
        "max_h": float(delay_h.max()),
        "coverage": cov,
        "floor_days": floor,
        "floor_holds": cov[floor] >= floor_coverage,
        "suggested_days": suggested,
        "floor_coverage": floor_coverage,
    }

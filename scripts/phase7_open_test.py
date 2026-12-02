"""Phase 7, block M4: the SINGLE opening of the closed 2025+ surface test of the new airports (plan v4, 8.1-8.5;
gate G4).  Pattern of the phase-3 G4 (``scripts/phase3_fog.py --final``) with the exclusive reservation of
phase 4.1 (``O_CREAT | O_EXCL``), and the opening order of ``awr.custody``.

    ~/.venvs/awr/bin/python scripts/phase7_open_test.py --dry-run DIR   # synthetic rehearsal, outside the custody
    ~/.venvs/awr/bin/python scripts/phase7_open_test.py --final         # G4, ONCE, with Francisco's go-ahead
    ~/.venvs/awr/bin/python scripts/phase7_open_test.py --final --resume "why"   # after a technical failure

Order of ``--final`` (nothing is skipped, nothing is reordered):

1. :func:`guard` -- BEFORE any label or custody byte is read: ``test_opened.json`` must not exist;
   ``frozen_choices.json`` must parse and every pin must hold on the bytes on disk: code SHA-256 (the M4
   modules, the custody, ``awr/verify.py``, this script and the modules of the two entry points), every file of
   ``files`` (inference artifacts, C/P tables, ``experiments.csv`` ...), the contrast inventory, the custody
   manifest and the allow-list, the bootstrap recipe (10 000 resamples, seed 20261201, 7-day blocks anchored at
   2025-01-01, 14 days as sensitivity), the library versions, the G/L/S option of every airport, the margin.
   Any mismatch stops the run and nothing is reserved.
2. :func:`reserve` -- ``test_opened.json`` is created with ``O_CREAT | O_EXCL`` (two runs cannot both be the
   first) naming the SHA-256 of ``frozen_choices.json``; the opening order of ``awr.custody`` follows from it.
3. predict -- the frozen inference (entry point ``predictor``) writes ``test_predictions.parquet``: keys and
   probabilities, no label column.  Its SHA-256 is sealed in ``test_opened.json`` BEFORE any label is read.
4. labels -- the entry point ``labeler`` receives only the KEYS of the sealed cases.
5. :func:`score` -- reads ONLY the sealed predictions file (hash re-checked), applies the minimum sample per
   cell (4.5), computes every contrast of the inventory with 7-day blocks and the 14-day sensitivity, Holm per
   confirmatory family and BH for the secondary family, the verdicts and the model served per airport (8.5),
   and writes ``results/phase7/test/``.  ``test_opened.json`` ends with ``status = completed``.

A technical failure does not spend the opening.  Before the seal (no label read) the reservation is annulled
with a record in ``test_reservations_annulled.json`` and the run goes back to the gate.  After the seal,
``--resume REASON`` re-checks the frozen hashes and the seal of the parquet, logs the resumption (reason and
time) in ``test_opened.json`` and re-scores deterministically from the sealed predictions; it never predicts
again.  A second opening is refused.  If a protocol failure is found afterwards, the "segunda apertura" (8.1)
needs its own amendment and code; it is not a flag of this script.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import logging
import os
import platform
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from awr import contrasts as ct  # noqa: E402
from awr import custody as cu  # noqa: E402
from awr import selection as sel  # noqa: E402
from awr import significance as sg  # noqa: E402
from awr.config import DATA_DIR  # noqa: E402

log = logging.getLogger("awr.phase7.open_test")

REPO = Path(__file__).resolve().parent.parent
SCHEMA = "phase7-surface-frozen-v1"
REQUIRED_CODE = ("awr/significance.py", "awr/contrasts.py", "awr/selection.py", "awr/custody.py",
                 "awr/verify.py", "scripts/phase7_open_test.py")
KEYS = ["hazard", "icao", "event", "case_id"]
CASE_COLUMNS = ["init_time", "valid_time", "lead_h", "night"]
LABEL_COLUMNS = {"o", "label", "obs", "observed", "event_observed"}
ARM_PREFIX = "p_"
DRY = "dry-run:"
# minimum sample per cell (4.5)
MIN_UNITS, MIN_BLOCKS, MIN_WEEKS = 20, 30, 10


class OpeningRefused(SystemExit):
    """The opening stops before reserving (guard) or before scoring (seal)."""


@dataclass(frozen=True)
class Paths:
    results: Path  # frozen_choices.json, test_opened.json and the outputs
    files_root: Path  # base of the relative paths of ``files`` in frozen_choices.json
    manifest: Path
    allowlist: Path

    @property
    def frozen(self) -> Path:
        return self.results / "frozen_choices.json"

    @property
    def opened(self) -> Path:
        return self.results / "test_opened.json"

    @property
    def out(self) -> Path:
        return self.results / "test"

    @property
    def predictions(self) -> Path:
        return self.out / "test_predictions.parquet"


REAL = Paths(cu.RESULTS, REPO, cu.MANIFEST_PATH, cu.ALLOWLIST_PATH)


# --------------------------------------------------------------------------- pins
def sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def code_hashes(names=REQUIRED_CODE) -> dict[str, str]:
    return {n: sha(REPO / n) for n in names}


def environment() -> dict:
    from importlib.metadata import PackageNotFoundError, version

    out = {"python": platform.python_version()}
    for lib in ("numpy", "pandas", "scipy", "scikit-learn", "torch", "pyarrow"):
        try:
            out[lib] = version(lib)
        except PackageNotFoundError:
            out[lib] = None
    return out


def entry_module_file(entry: str) -> str | None:
    """Repo-relative file of the module of an entry point ``pkg.mod:function`` (None for dry-run hooks)."""
    if entry.startswith(DRY):
        return None
    mod = entry.split(":", 1)[0]
    return (Path(*mod.split(".")).with_suffix(".py")).as_posix()


def file_path(paths: Paths, key: str) -> Path:
    """A ``files`` key: ``$AWR_DATA_DIR/...`` (the data directory) or relative to ``paths.files_root``."""
    if key.startswith("$AWR_DATA_DIR/"):
        return DATA_DIR / key[len("$AWR_DATA_DIR/"):]
    return paths.files_root / key


def freeze_record(paths: Paths, files: list[str], site_options: dict, b_is: dict, entry_points: dict,
                  mode: str = "final", star: dict | None = None, note: str = "", extra_code: tuple = (),
                  extra: dict | None = None) -> dict:
    """A frozen_choices.json with every pin computed now (``--freeze`` before G3; the dry run uses it as is)."""
    entry_files = [f for f in (entry_module_file(e) for e in entry_points.values()) if f]
    return {
        "schema": SCHEMA, "mode": mode, "frozen_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "code_sha256": code_hashes(tuple(dict.fromkeys((*REQUIRED_CODE, *entry_files, *extra_code)))),
        "files": {k: sha(file_path(paths, k)) for k in files},
        "contrast_inventory_sha256": ct.inventory_sha256(),
        "custody_manifest_sha256": sha(paths.manifest), "allowlist_sha256": sha(paths.allowlist),
        "bootstrap": sg.recipe(), "environment": environment(), "site_options": site_options,
        "b_is": b_is, "star": star or {"wind": "V1", "fog": "N1"}, "a1_is": {"fog": "N1"},
        "serve_margin": sel.SERVE_MARGIN_BSS, "entry_points": entry_points, "note": note,
        **(extra or {}),
    }


def _referenced_files(obj) -> set[str]:
    """Every ``$AWR_DATA_DIR/...`` string inside ``obj`` (models, references): each must be pinned in ``files``."""
    if isinstance(obj, str):
        return {obj} if obj.startswith("$AWR_DATA_DIR/") else set()
    if isinstance(obj, dict):
        return set().union(*(_referenced_files(v) for v in obj.values())) if obj else set()
    if isinstance(obj, list):
        return set().union(*(_referenced_files(v) for v in obj)) if obj else set()
    return set()


def resolve(entry: str, mode: str) -> Callable:
    if entry.startswith(DRY):
        if mode != "dry_run":
            raise OpeningRefused(f"entry point {entry!r} is a dry-run hook: refused in a real opening")
        return DRY_HOOKS[entry[len(DRY):]]
    mod, _, fn = entry.partition(":")
    return getattr(importlib.import_module(mod), fn)


def guard(paths: Paths = REAL, resuming: bool = False) -> tuple[dict, bytes]:
    """Every pin, checked before any label is read and before the reservation (or, with ``resuming``, before a
    resumption of a sealed opening).  Returns the frozen choices and their exact bytes (the reservation names
    the SHA-256 of these bytes)."""
    if paths.opened.exists() and not resuming:
        raise OpeningRefused(f"the 2025+ test was already opened ({paths.opened}): refusing a second opening")
    if not paths.frozen.is_file():
        raise OpeningRefused("no frozen_choices.json: the test is opened only after the freeze (G3)")
    raw = paths.frozen.read_bytes()
    try:
        fr = json.loads(raw)
    except json.JSONDecodeError as e:
        raise OpeningRefused(f"frozen_choices.json does not parse: {e}") from None
    bad = []
    need = ("schema", "mode", "code_sha256", "files", "contrast_inventory_sha256", "custody_manifest_sha256",
            "allowlist_sha256", "bootstrap", "environment", "site_options", "b_is", "star", "a1_is",
            "serve_margin", "entry_points")
    missing = [k for k in need if k not in fr]
    if missing:
        raise OpeningRefused(f"frozen_choices.json lacks {missing}")
    if fr["schema"] != SCHEMA:
        bad.append("schema")
    if fr["mode"] not in ("final", "dry_run") or (fr["mode"] == "dry_run") == (paths == REAL):
        bad.append(f"mode {fr['mode']!r} for these paths")
    code = fr["code_sha256"]
    eps = fr["entry_points"]
    if not {"predictor", "labeler", "input_check"} <= set(eps) <= {"predictor", "labeler", "quarantine_check",
                                                                    "input_check"}:
        bad.append("entry points")
    required = set(REQUIRED_CODE) | {f for f in (entry_module_file(e) for e in eps.values()) if f}
    bad += [f"code {k} not pinned" for k in sorted(required - set(code))]
    for k, v in code.items():
        if not (REPO / k).is_file() or sha(REPO / k) != v:
            bad.append(f"code {k}")
    for k, v in fr["files"].items():
        p = file_path(paths, k)
        if not p.is_file() or sha(p) != v:
            bad.append(f"file {k}")
    unpinned = _referenced_files({k: fr.get(k) for k in ("models", "references", "e3_file", "e4_file")}) - set(fr["files"])
    bad += [f"file {k} not pinned" for k in sorted(unpinned)]
    if ct.inventory_sha256() != fr["contrast_inventory_sha256"]:
        bad.append("contrast inventory")
    for k, p in (("custody_manifest_sha256", paths.manifest), ("allowlist_sha256", paths.allowlist)):
        if not Path(p).is_file() or sha(p) != fr[k]:
            bad.append(k)
    if fr["bootstrap"] != sg.recipe():
        bad.append("bootstrap recipe")
    if fr["environment"] != environment():
        bad.append("library versions")
    for hz, airports in ct.HAZARD_AIRPORTS.items():
        opts = fr["site_options"].get(hz, {})
        if set(opts) != set(airports) or any(v not in ("G", "L", "S") for v in opts.values()):
            bad.append(f"site options {hz}")
        if hz not in fr["b_is"]:
            bad.append(f"b_is {hz}")
    if fr["serve_margin"] != sel.SERVE_MARGIN_BSS:
        bad.append("serve margin")
    if bad:
        raise OpeningRefused(f"opening refused before reading any label; mismatches: {sorted(bad)}")
    for e in eps.values():  # importable now, not after the reservation
        resolve(e, fr["mode"])
    # every input of the predictor resolves (names, manifests and stat only; no byte read): a missing month or
    # file fails HERE, before the reservation, not in the middle of the prediction (annulled attempt 2026-12-02)
    missing = resolve(eps["input_check"], fr["mode"])(fr, paths.manifest, paths.allowlist)
    if missing:
        raise OpeningRefused(f"opening refused before the reservation: {len(missing)} inputs of the test do not "
                             f"resolve: {missing[:20]}")
    return fr, raw


# --------------------------------------------------------------------------- reservation and seal
def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def reserve(paths: Paths, fr: dict, raw: bytes) -> cu.OpeningOrder:
    """Atomic, exclusive reservation of the single opening; then the custody opening order."""
    if sha(paths.frozen) != hashlib.sha256(raw).hexdigest():
        raise OpeningRefused("frozen_choices.json changed after the guard")
    token = {"opened_utc": _now(), "frozen_sha256": hashlib.sha256(raw).hexdigest(), "mode": fr["mode"],
             "status": "reserved", "pid": os.getpid(), "code_sha256": code_hashes(tuple(fr["code_sha256"])),
             "bootstrap": sg.recipe(), "contrast_inventory_sha256": ct.inventory_sha256()}
    paths.opened.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(paths.opened, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError:
        raise OpeningRefused("the 2025+ test was already opened or reserved") from None
    with os.fdopen(fd, "w") as fh:
        json.dump(token, fh, indent=1)
    return cu.authorize_opening(paths.frozen, paths.opened)


def _update(paths: Paths, **fields) -> dict:
    rec = json.loads(paths.opened.read_text())
    rec.update(fields)
    tmp = paths.opened.with_name(paths.opened.name + ".tmp")
    tmp.write_text(json.dumps(rec, indent=1, default=str))
    tmp.replace(paths.opened)
    return rec


def check_predictions(df: pd.DataFrame) -> None:
    missing = [c for c in [*KEYS, *CASE_COLUMNS] if c not in df]
    if missing:
        raise OpeningRefused(f"predictions lack {missing}")
    leaked = sorted(LABEL_COLUMNS & set(df.columns))
    if leaked:
        raise OpeningRefused(f"predictions carry label columns {leaked}: refused")
    if df.duplicated(KEYS).any():
        raise OpeningRefused("duplicated case keys in the predictions")
    if not any(c.startswith(ARM_PREFIX) for c in df):
        raise OpeningRefused("predictions without any arm column")
    avail = pd.DatetimeIndex(pd.to_datetime(df["init_time"], utc=True)) + pd.Timedelta(hours=cu.WIND_AVAIL_H)
    for c in [c for c in df.columns if c.startswith("avail_assumed_")]:  # plan 2.3 / 11, per case and arm
        a = pd.DatetimeIndex(pd.to_datetime(df[c], utc=True))
        if (a.notna() & (a > avail)).any():
            raise OpeningRefused(f"{c}: a case consumes a METAR after its availability")


def seal_predictions(paths: Paths, df: pd.DataFrame) -> dict:
    """Write the predictions and seal their SHA-256 in test_opened.json, before any label exists here."""
    check_predictions(df)
    paths.out.mkdir(parents=True, exist_ok=True)
    df = df.sort_values(KEYS, kind="stable", ignore_index=True)
    df.to_parquet(paths.predictions, index=False)
    rec = {"path": paths.predictions.name, "sha256": sha(paths.predictions), "n_rows": len(df),
           "sealed_utc": _now()}
    _update(paths, predictions=rec, status="predictions_sealed")
    return rec


def load_sealed(paths: Paths, which: str = "main") -> pd.DataFrame:
    """The ONLY way the scorer gets predictions: the sealed file, hash re-checked (``which``: ``main`` or the
    E-1 sensitivity ``kaggle_gefs``)."""
    opened = json.loads(paths.opened.read_text())
    rec = opened.get("predictions") if which == "main" else (opened.get("e1") or {}).get("sensitivity_predictions")
    if not rec:
        raise OpeningRefused(f"no sealed {which} predictions in test_opened.json")
    path = paths.out / rec["path"]
    if not path.is_file() or sha(path) != rec["sha256"]:
        raise OpeningRefused(f"{rec['path']} does not match its seal")
    return pd.read_parquet(path)


E1_TABLE = "e1_quarantine_gefs.csv"
E1_PREDICTIONS = "test_predictions_kaggle_gefs.parquet"


def quarantine_stage(paths: Paths, fr: dict, order) -> dict | None:
    """Amendment E-1, after the main seal and BEFORE any label: compare the Kaggle copies of GEFS with the
    custodied ones (published as a deviation); if a used variable differs by more than 1e-6, predict with the
    Kaggle copies substituted and seal that sensitivity too.  Done once; a resumption skips what is recorded."""
    entry = fr["entry_points"].get("quarantine_check")
    if entry is None:
        return None
    done = json.loads(paths.opened.read_text()).get("e1")
    if done and (not done["sensitivity_required"] or done.get("sensitivity_predictions")):
        return done
    res = resolve(entry, fr["mode"])(order, fr)
    paths.out.mkdir(parents=True, exist_ok=True)
    res["table"].to_csv(paths.out / E1_TABLE, index=False)
    rec = {"table": E1_TABLE, "table_sha256": sha(paths.out / E1_TABLE), "n_files": res["n_files"],
           "n_unmatched": res["n_unmatched"], "sensitivity_required": res["sensitivity_required"],
           "n_override": len(res["override"]), "compared_utc": _now()}
    _update(paths, e1=rec)
    if res["sensitivity_required"]:
        df = resolve(fr["entry_points"]["predictor"], fr["mode"])(order, fr, override=res["override"])
        check_predictions(df)
        df = df.sort_values(KEYS, kind="stable", ignore_index=True)
        df.to_parquet(paths.out / E1_PREDICTIONS, index=False)
        rec["sensitivity_predictions"] = {"path": E1_PREDICTIONS, "sha256": sha(paths.out / E1_PREDICTIONS),
                                          "n_rows": len(df), "sealed_utc": _now()}
        _update(paths, e1=rec)
    return rec


# --------------------------------------------------------------------------- scoring
def _subset(df: pd.DataFrame, sub: dict) -> np.ndarray:
    m = np.ones(len(df), bool)
    for k, v in sub.items():
        if k == "event":
            m &= (df["event"] == v).to_numpy()
        elif k == "night":
            m &= (df["night"] == v).to_numpy()
        elif k == "lead_h":
            lo, hi = v
            m &= ((df["lead_h"] > lo) & (df["lead_h"] <= hi)).to_numpy()
        elif k == "init_before":
            m &= (df["init_time"] < pd.Timestamp(v, tz="UTC")).to_numpy()
        elif k == "init_from":
            m &= (df["init_time"] >= pd.Timestamp(v, tz="UTC")).to_numpy()
        elif k == "months":
            m &= df["valid_time"].dt.month.isin(v).to_numpy()
        else:
            raise KeyError(f"subset key {k!r} not in the vocabulary")
    return m


def cell_minimum(cell: pd.DataFrame) -> dict:
    """Minimum sample of one cell (4.5): >= 20 distinct valid hours (nights) with event and >= 20 without;
    >= 30 7-day blocks; >= 10 weeks with event and >= 10 without."""
    o = cell["o"].to_numpy(float)
    vt = cell["valid_time"]
    pos, neg = vt[o == 1].nunique(), vt[o == 0].nunique()
    blocks = np.unique(sg.block_ids(cell["init_time"], sg.TEST_ANCHOR, sg.BLOCK_DAYS)).size
    wk = vt.dt.tz_convert("UTC").dt.tz_localize(None).dt.to_period("W-SUN")
    any_ev = pd.Series(o, index=cell.index).groupby(wk.to_numpy()).max()
    w_pos, w_neg = int((any_ev == 1).sum()), int((any_ev == 0).sum())
    ok = pos >= MIN_UNITS and neg >= MIN_UNITS and blocks >= MIN_BLOCKS and w_pos >= MIN_WEEKS and w_neg >= MIN_WEEKS
    return {"reportable": bool(ok), "units_with": int(pos), "units_without": int(neg), "blocks": int(blocks),
            "weeks_with": w_pos, "weeks_without": w_neg, "n_cases": len(cell)}


def _arm(c: str) -> str:
    return ARM_PREFIX + c


def not_defined_reason(c: dict, fr: dict) -> str:
    """Contrasts that do not exist by construction enter with p = 1 (8.3): those declared in the freeze
    (``not_applicable``) and the two rules of construction below."""
    declared = fr.get("not_applicable", {}).get(c["id"])
    if declared:
        return declared
    hz = c["hazard"]
    if c["id"] == "S2.fog.B-A1" and fr["b_is"].get("fog") == fr["a1_is"].get("fog"):
        return "B is A1 (N1)"
    if c["id"].startswith("S3.") and fr["b_is"].get(hz) == fr["star"].get(hz):
        return "B is the star"
    return ""


def evaluate(df: pd.DataFrame, fr: dict, block_days: int, inv: dict) -> tuple[dict, pd.DataFrame]:
    """Every non-filter contrast of the inventory with ``block_days`` blocks.  One bootstrap per hazard: the
    same weight matrix for every airport and every contrast of the hazard."""
    results, cells = {}, []
    for hz in ("wind", "fog"):
        d = df[df["hazard"] == hz].reset_index(drop=True)
        if d.empty:
            continue
        boot = sg.BlockBootstrap(d["init_time"], sg.TEST_ANCHOR, block_days, sg.N_BOOT, sg.SEED)
        o = d["o"].to_numpy(float)
        rep_cache: dict[tuple, dict] = {}

        def reportable(icao, sub, mask_sub):
            key = (icao, json.dumps(sub, sort_keys=True))
            if key not in rep_cache:
                m = mask_sub & (d["icao"] == icao).to_numpy()
                rep_cache[key] = cell_minimum(d.loc[m]) if m.any() else {"reportable": False, "n_cases": 0}
                cells.append({"hazard": hz, "icao": icao, "subset": key[1], **rep_cache[key]})
            return rep_cache[key]["reportable"]

        for c in inv["contrasts"]:
            if c["hazard"] != hz or c["family"].startswith("filter"):
                continue
            arms = [c["model"], c["comparator"]] + ([c["ref"]] if c["ref"] else [])
            why = not_defined_reason(c, fr)
            cols = [_arm(a) for a in arms]
            if not why and any(col not in d or d[col].isna().all() for col in cols):
                why = "arm missing"
            msub = _subset(d, c["subset"])
            if why:
                results[c["id"]] = sg.undefined(why, block_days)
                continue
            have = msub & d[cols].notna().all(axis=1).to_numpy()
            pm, pc = d[cols[0]].to_numpy(float), d[cols[1]].to_numpy(float)
            if c["scope"] == "airport":
                if not reportable(c["icao"], c["subset"], msub):
                    r = sg.undefined("n/r", block_days)
                else:
                    r = boot.brier_diff(pm, pc, o, have & (d["icao"] == c["icao"]).to_numpy())
            else:
                units = {a: have & (d["icao"] == a).to_numpy() for a in inv[f"{hz}_airports"]
                         if reportable(a, c["subset"], msub)}
                if not units:
                    r = sg.undefined("no reportable airport", block_days)
                elif c["statistic"] == "mean_bss":
                    r = boot.mean_bss(units, o, pm, pc)
                else:
                    r = boot.mean_dbss(units, o, pm, pc, d[_arm(c["ref"])].to_numpy(float))
            results[c["id"]] = r
    return results, pd.DataFrame(cells)


NR_REASONS = ("n/r", "no reportable airport", "an airport of the mean has no cases")


def reading(r: pd.Series, sign: str) -> str:
    """Verdict of one row: "n/r" below the minimum sample; "no aplica" for a contrast that does not exist by
    construction (arm missing, B is the star, B is A1); otherwise the 8.2 reading of the corrected test."""
    if r["reason"] in NR_REASONS:
        return "n/r"
    if not bool(r["defined"]):
        return "no aplica"
    return sg.verdict(bool(r["rejected"]), r["estimate"], sign)


def _corrected(results: dict, inv: dict) -> pd.DataFrame:
    fams = [*ct.CONFIRMATORY, *ct.SECONDARY]
    return ct.apply_corrections({k: r.p for k, r in results.items()}, families=fams, inventory=inv)


def score(paths: Paths, fr: dict, labels: pd.DataFrame, which: str = "main") -> dict:
    """Score from the sealed predictions only; write the tables; return the summary.  ``which = kaggle_gefs``
    scores the E-1 sensitivity into ``test/sensitivity_kaggle_gefs/``."""
    inv = ct.load_inventory()
    preds = load_sealed(paths, which)
    out = paths.out if which == "main" else paths.out / "sensitivity_kaggle_gefs"
    lab = labels[[*KEYS, "o"]]
    if lab.duplicated(KEYS).any():
        raise OpeningRefused("duplicated case keys in the labels")
    df = preds.merge(lab, on=KEYS, how="inner", validate="one_to_one")
    df = df[df["o"].notna()].reset_index(drop=True)  # no label: the case does not exist
    for col in ("init_time", "valid_time"):
        df[col] = pd.to_datetime(df[col], utc=True)
    by_block = {}
    cells = None
    for bd in (sg.BLOCK_DAYS, sg.BLOCK_DAYS_SENSITIVITY):
        res, cl = evaluate(df, fr, bd, inv)
        cells = cl if cells is None else cells
        corr = _corrected(res, inv)
        tab = sg.results_frame(res).drop(columns="p").merge(corr, on="contrast_id", how="right")
        by_block[bd] = tab
    spec = ct.contrasts_frame(inv).set_index("id")
    t7, t14 = by_block[sg.BLOCK_DAYS], by_block[sg.BLOCK_DAYS_SENSITIVITY].set_index("contrast_id")
    rows = []
    for _, r in t7.iterrows():
        c = spec.loc[r["contrast_id"]]
        r14 = t14.loc[r["contrast_id"]]
        v7, v14 = reading(r, c["sign"]), reading(r14, c["sign"])
        rows.append({**r.to_dict(), "hazard": c["hazard"], "icao": c["icao"], "model": c["model"],
                     "comparator": c["comparator"], "statistic": c["statistic"], "sign": c["sign"],
                     "verdict": v7, "verdict_14d": v14, "note": sg.block_sensitivity_note(v7, v14),
                     "p_14d": r14["p"], "p_adj_14d": r14["p_adj"],
                     "ci_label": "nominal, sin corregir"})
    table = pd.DataFrame(rows)
    served = serve_table(df, table, fr)
    out.mkdir(parents=True, exist_ok=True)
    table.to_csv(out / "contrasts.csv", index=False)
    served.to_csv(out / "served.csv", index=False)
    cells.to_csv(out / "cells.csv", index=False)
    main = cells[cells["subset"].isin([json.dumps(ct.DEFAULT_SUBSET[h], sort_keys=True) for h in ("wind", "fog")])]
    summary = {
        "frozen_sha256": json.loads(paths.opened.read_text())["frozen_sha256"],
        "which": which,
        "predictions_sha256": sha(paths.predictions if which == "main" else paths.out / E1_PREDICTIONS), "labels_sha256": _frame_sha(lab),
        "n_cases": {h: int((df["hazard"] == h).sum()) for h in ("wind", "fog")},
        "reportable": {h: f"{int(main[(main.hazard == h)].reportable.sum())} de {len(ct.HAZARD_AIRPORTS[h])}"
                       for h in ("wind", "fog")},
        "principal": {k: table.set_index("contrast_id").loc[k, "verdict"]
                      for k in table["contrast_id"] if k.startswith("principal.")},
        "served": served.groupby("hazard")["served"].value_counts().unstack(fill_value=0).to_dict("index"),
        "bootstrap": sg.recipe(),
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=1, default=str))
    return summary


def _frame_sha(df: pd.DataFrame) -> str:
    return hashlib.sha256(pd.util.hash_pandas_object(df, index=False).to_numpy().tobytes()).hexdigest()


def serve_table(df: pd.DataFrame, table: pd.DataFrame, fr: dict) -> pd.DataFrame:
    """Plan 8.5 per airport and hazard: B only with B - C and B - A0 "demostrado" and a BSS gap >= margin."""
    t = table.set_index("contrast_id")
    rows = []
    for hz, airports in ct.HAZARD_AIRPORTS.items():
        d = df[(df["hazard"] == hz)]
        d = d[_subset(d, ct.DEFAULT_SUBSET[hz])]
        for a in airports:
            x = d[d["icao"] == a].dropna(subset=[_arm("B"), _arm("A0"), _arm("C")]) if _arm("B") in d else d.iloc[:0]
            bs = {k: float(np.mean((x[_arm(k)] - x["o"]) ** 2)) if len(x) else np.nan for k in ("B", "A0", "C")}
            ok = len(x) and bs["C"] > 0
            sk_b = 1 - bs["B"] / bs["C"] if ok else np.nan
            sk_a0 = 1 - bs["A0"] / bs["C"] if ok else np.nan
            dec = sel.serve_decision(t.loc[f"seal.{hz}.{a}.B-C", "verdict"], t.loc[f"seal.{hz}.{a}.B-A0", "verdict"],
                                     sk_b, sk_a0, fr["serve_margin"])
            rows.append({"hazard": hz, "icao": a, "option": fr["site_options"][hz][a], "b_is": fr["b_is"][hz],
                         "bss_B": sk_b, "bss_A0": sk_a0, "verdict_A0_C": t.loc[f"seal.{hz}.{a}.A0-C", "verdict"],
                         **{k: v for k, v in dec.items() if k != "reasons"}, "reasons": "; ".join(dec["reasons"])})
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- the run
def annul(paths: Paths, reason: str) -> dict:
    """Annul a reservation whose predictions were NOT sealed (no label has been read): the record moves to
    ``test_reservations_annulled.json`` with its reason and time, an unsealed predictions file is kept aside
    under a new name, and the opening goes back to the gate."""
    rec = json.loads(paths.opened.read_text())
    if rec.get("predictions"):
        raise OpeningRefused("the predictions are sealed: the reservation cannot be annulled; use --resume")
    entry = {**rec, "annulled_utc": _now(), "annul_reason": reason}
    if paths.predictions.exists():
        aside = paths.predictions.with_name(f"unsealed_{datetime.now(UTC):%Y%m%dT%H%M%S}_{paths.predictions.name}")
        paths.predictions.replace(aside)
        entry["unsealed_predictions_moved_to"] = aside.name
    log_path = paths.results / "test_reservations_annulled.json"
    hist = json.loads(log_path.read_text()) if log_path.is_file() else []
    hist.append(entry)
    tmp = log_path.with_name(log_path.name + ".tmp")
    tmp.write_text(json.dumps(hist, indent=1, default=str))
    tmp.replace(log_path)
    paths.opened.unlink()
    log.warning("reservation annulled before the seal (%s): back to the gate", reason)
    return entry


def _finish(paths: Paths, fr: dict, order: cu.OpeningOrder) -> dict:
    """Stages E-1, 4 and 5, deterministic from the sealed parquet: the quarantine comparison (before any label),
    labels for its keys, scoring (and the E-1 sensitivity when it was sealed), completion."""
    e1 = quarantine_stage(paths, fr, order)
    labeler = resolve(fr["entry_points"]["labeler"], fr["mode"])
    keys = load_sealed(paths)[[*KEYS, *CASE_COLUMNS]]
    labels = labeler(order, keys, fr)  # 4. labels, keys only
    _update(paths, labels={"n_rows": len(labels), "sha256": _frame_sha(labels[[*KEYS, "o"]]), "read_utc": _now()},
            status="labels_read")
    summary = score(paths, fr, labels)  # 5. from the sealed file only
    if e1 and e1.get("sensitivity_predictions"):
        summary["e1_sensitivity"] = score(paths, fr, labels, which="kaggle_gefs")
    if e1:
        summary["e1"] = {k: e1[k] for k in ("n_files", "n_unmatched", "sensitivity_required", "table_sha256")}
        (paths.out / "summary.json").write_text(json.dumps(summary, indent=1, default=str))
    _update(paths, status="completed", completed_utc=_now(), summary_sha256=sha(paths.out / "summary.json"))
    return summary


def run(paths: Paths = REAL) -> dict:
    fr, raw = guard(paths)  # 1. every pin, nothing read
    order = reserve(paths, fr, raw)  # 2. O_EXCL
    try:
        predict = resolve(fr["entry_points"]["predictor"], fr["mode"])
        preds = predict(order, fr)  # 3. frozen inference, no label
        seal_predictions(paths, preds)
    except BaseException as e:  # before the seal no label was read: annul and go back to the gate
        if not json.loads(paths.opened.read_text()).get("predictions"):
            annul(paths, f"{type(e).__name__}: {e}")
        raise
    return _finish(paths, fr, order)


def resume(paths: Paths = REAL, reason: str = "") -> dict:
    """Resume an interrupted opening.  Sealed predictions: re-check that frozen_choices.json still hashes to
    the reserved digest and passes every pin, and that the parquet matches its seal; log the resumption (reason
    and time) in test_opened.json; then labels and scoring from the sealed parquet ONLY (no new prediction).
    Unsealed reservation (a crash before the seal): annul it with a record and go back to the gate."""
    if not reason.strip():
        raise OpeningRefused("--resume needs a reason")
    if not paths.opened.exists():
        raise OpeningRefused("nothing to resume: no reservation (test_opened.json)")
    rec = json.loads(paths.opened.read_text())
    if rec.get("status") == "completed":
        raise OpeningRefused("the opening is completed: nothing to resume")
    if not rec.get("predictions"):
        annul(paths, f"resume before the seal: {reason}")
        return run(paths)
    fr, raw = guard(paths, resuming=True)
    if hashlib.sha256(raw).hexdigest() != rec["frozen_sha256"]:
        raise OpeningRefused("frozen_choices.json differs from the one reserved: refusing to resume")
    if not paths.predictions.is_file() or sha(paths.predictions) != rec["predictions"]["sha256"]:
        raise OpeningRefused("test_predictions.parquet does not match its seal: refusing to resume")
    rec = _update(paths, resumes=[*rec.get("resumes", []), {"utc": _now(), "reason": reason,
                                                             "from_status": rec.get("status")}])
    order = cu.authorize_opening(paths.frozen, paths.opened)
    return _finish(paths, fr, order)


# --------------------------------------------------------------------------- the real freeze (before G3)
M3_RES = REPO / "results" / "phase7" / "m3"
A0_RES = REPO / "results" / "phase7" / "a0"
G0_RES = REPO / "results" / "phase7" / "g0"
FREEZE_CODE = (
    "awr/m4_entry.py", "awr/m4_freeze.py", "awr/a0_surface.py", "awr/crosswind_spain.py", "awr/frozen_refs.py",
    "awr/m3_fog.py", "awr/m3_models.py", "awr/m3_wind.py", "awr/m3_run.py", "awr/m3_select.py", "awr/m3_origin.py",
    "awr/deviation_design.py", "awr/fog.py", "awr/fog_models.py", "awr/fog_pipeline.py", "awr/crosswind.py",
    "awr/pipeline.py", "awr/correction.py", "awr/runways.py", "awr/postprocess/logistic.py", "awr/config.py",
    "scripts/phase1_crosswind.py", "awr/data/runways_spain.json", "awr/data/phase7_contrasts.json", "awr/__init__.py",
    *sorted(p.relative_to(REPO).as_posix() for p in (REPO / "awr" / "postprocess").glob("*.py")),
)
PROTOCOL = "docs/airports_protocol.md"
ENTRY_POINTS = {"predictor": "awr.m4_entry:predict", "labeler": "awr.m4_entry:labels",
                "quarantine_check": "awr.m4_entry:quarantine_check", "input_check": "awr.m4_entry:check_inputs"}
E1_USED = ("u10", "v10", "gust", "temperature_2m", "relative_humidity_2m", "total_cloud_cover_atmosphere",
           "geopotential_height_cloud_ceiling", "downward_long_wave_radiation_flux_surface",
           "precipitable_water_atmosphere", "pressure_reduced_to_mean_sea_level", "pressure_surface",
           "wind_u_10m", "wind_v_10m")


def _members(risk: str, g: str) -> list[str]:
    """The candidates whose final models make G: itself, or the two members of the combination (V8 / N7)."""
    exp = pd.read_csv(M3_RES / "experiments.csv")
    row = exp[(exp["risk"] == risk) & (exp["candidate"] == g) & (exp["kind"] == "combination")]
    return list(json.loads(row["config"].iloc[0])["members"]) if len(row) else [g]


def _annulled_summary(paths: Paths) -> list[dict]:
    """The reservations annulled before their seal (no label read), as recorded in test_reservations_annulled.json."""
    p = paths.results / "test_reservations_annulled.json"
    if not p.is_file():
        return []
    return [{k: e.get(k) for k in ("opened_utc", "annulled_utc", "frozen_sha256", "annul_reason", "status")}
            for e in json.loads(p.read_text())]


def freeze(paths: Paths = REAL, rebuild_refs: bool = False, log=print, reason: str = "") -> dict:
    """Write ``results/phase7/frozen_choices.json`` of the surface path from M2, M3 and M4 (refused once the test
    has been opened).  Reads nothing of the closed test: references from the development METAR, MDE from the
    2023-2024 validation predictions."""
    from awr import crosswind_spain as cs
    from awr import m4_freeze as mz

    if paths.opened.exists():
        raise OpeningRefused("the test was opened: the freeze is final")
    previous = None
    if paths.frozen.is_file():
        if not reason.strip():
            raise OpeningRefused("a freeze exists: a new one needs --reason")
        old = json.loads(paths.frozen.read_text())
        previous = {"sha256": sha(paths.frozen), "frozen_utc": old.get("frozen_utc"),
                    "history": old.get("freeze_history", [])}
    if not (REPO / PROTOCOL).is_file():
        raise OpeningRefused(f"{PROTOCOL} is missing (plan 8.1)")
    m3man = json.loads((M3_RES / "manifest.json").read_text())["files"]
    sel_ = {r: json.loads((M3_RES / f"selection_{r}.json").read_text()) for r in ("wind", "fog")}
    g = {r: sel_[r]["global"] for r in sel_}
    star = {"wind": "V1", "fog": "N1"}
    options = {r: dict(sel_[r]["options"]) for r in sel_}
    bad = {r: o for r in options for o in options[r].values() if o not in ("G", "L")}
    if bad:
        raise OpeningRefused(f"option S has no frozen artefact in this freeze: {bad}")
    l_fits = {r: {a: sel_[r]["l_fits"][a]["final"] for a, o in options[r].items() if o == "L"} for r in sel_}

    def final(risk, cid):
        name = f"final_{risk}_{cid}.pkl"
        key = f"$AWR_DATA_DIR/phase7/m3/{name}"
        if sha(file_path(paths, key)) != m3man[name]["sha256"]:
            raise OpeningRefused(f"{name} does not match results/phase7/m3/manifest.json")
        return key

    models = {
        "wind": {"B": [final("wind", c) for c in _members("wind", g["wind"])], "STAR": final("wind", star["wind"]),
                 "A0": "results/phase7/a0/wind_A0.json", "A0_nocorr": "results/phase7/a0/wind_A0_nocorr.json"},
        "fog": {"B": [final("fog", c) for c in _members("fog", g["fog"])], "STAR": final("fog", star["fog"]),
                "A1": final("fog", "N1"), "A0": "results/phase7/a0/fog_L1_S2024.json"},
    }
    refs_path = mz.RESULTS / "reference_tables.json"
    refs = mz.build_references(log) if (rebuild_refs or not refs_path.is_file()) else json.loads(refs_path.read_text())
    cut = str(cu.TEST_START.year)
    references = {
        "wind": {a: {"cut": cu.TEST_START.isoformat(), "files": {k: refs["wind"][a][cut][k]["file"] for k in ("C", "P")},
                     "table_sha256": {k: refs["wind"][a][cut][k]["table_sha256"] for k in ("C", "P")}}
                 for a in ct.WIND_AIRPORTS},
        "fog": {a: {"cut": cu.TEST_START.isoformat(), "files": {k: v["file"] for k, v in refs["fog"][a][cut].items()},
                    "table_sha256": {k: v["table_sha256"] for k, v in refs["fog"][a][cut].items()}}
                for a in ct.FOG_AIRPORTS},
    }
    mde = mz.build_mde(refs, g, log)
    e4 = pd.read_csv(G0_RES / "event_assignment.csv")
    a0_art = {n: json.loads((A0_RES / f"{n}.json").read_text())["inference_sha256"]
              for n in ("wind_A0", "wind_A0_nocorr", "fog_L1_S2024")}
    ref_files = sorted({f for hz in references.values() for a in hz.values() for f in a["files"].values()})
    files = sorted({*ref_files, *(k for r in models.values() for v in r.values() for k in (v if isinstance(v, list) else [v])),
                    "results/phase7/a0/reproduction_wind.json", "results/phase7/a0/reproduction_fog.json",
                    "results/phase7/g0/event_assignment.csv", "results/phase7/g0/site_descriptors.csv",
                    "results/phase7/m3/experiments.csv", "results/phase7/m3/selection_wind.json",
                    "results/phase7/m3/selection_fog.json", "results/phase7/m3/manifest.json",
                    "results/phase7/m4/reference_tables.json", "results/phase7/m4/mde.csv", PROTOCOL,
                    *mz.legacy_fog_inputs()})
    inv = ct.load_inventory()
    not_app = mz.not_applicable(inv, g, star, {"fog": "N1"})
    extra = {
        "choices": {"G": g, "candidates_of_G": {r: _members(r, g[r]) for r in g}, "site_options": options,
                    "effective_event_E4": e4.set_index("icao")["evento_efectivo"].to_dict(),
                    "rule": "plan 6.1 (one SE), 6.2 (BH 20 / 18, favourable delta-Brier); every airport stays in G"},
        "site_l_fits": l_fits,
        "models": models,
        "inference_sha256": {"A0": a0_art, "B": {k: sha(file_path(paths, k)) for k in models["wind"]["B"] + models["fog"]["B"]},
                             "STAR": {r: sha(file_path(paths, models[r]["STAR"])) for r in models},
                             "A1": {"fog": sha(file_path(paths, models["fog"]["A1"]))},
                             "C_P": {hz: {a: v["table_sha256"] for a, v in t.items()} for hz, t in references.items()}},
        "references": references,
        "e3_file": "results/phase7/g0/site_descriptors.csv",
        "e4_file": "results/phase7/g0/event_assignment.csv",
        "population": {
            "test": {"start": cu.TEST_START.isoformat(), "end_exclusive": cu.TEST_END.isoformat(),
                     "rule": "awr.custody.assign_tramo == 'test' (four times)", "n_blocks_7d": mz.test_blocks()},
            "wind": {"airports": list(ct.WIND_AIRPORTS), "leads_h": list(range(9, 73, 3)),
                     "events": {a: list(cs.event_ids(a)) for a in ct.WIND_AIRPORTS},
                     "headline_event": "E4 effective event ('main')"},
            "fog": {"airports": list(ct.FOG_AIRPORTS), "nights": [1], "events": ["V800 (headline)", "V1500"],
                    "descriptive": ["LEZL"]},
            "contrast_population": "per contrast, the cases with a label and every arm of the contrast; the airports "
                                   "of a mean are the reportable ones (plan 4.5), fixed before the bootstrap",
        },
        "mde": mde.to_dict("records"),
        "e1": {"quarantine_dir": "$AWR_DATA_DIR/phase7/quarantine_pull", "tolerance": 1e-6, "used_variables": list(E1_USED),
               "rule": "plan 20 E-1: compare before scoring; publish; > 1e-6 in a used variable -> sensitivity with the "
                       "Kaggle copies"},
        "notes": list(mz.NOTES),
        "not_applicable": not_app,
        "protocol": {"path": PROTOCOL, "sha256": sha(REPO / PROTOCOL)},
        "m3_legacy_fog_inputs": {"rule": "read by awr.m3_fog.LegacySource with the < 2025 filter (M3 (b)); pinned "
                                         "by SHA-256 here", "n_files": len(mz.legacy_fog_inputs())},
        "previous_freeze": None if previous is None else previous["sha256"],
        "refreeze_reason": reason or None,
        "annulled_reservations": _annulled_summary(paths),
        "freeze_history": [] if previous is None else [*previous["history"],
                                                         {"sha256": previous["sha256"], "frozen_utc": previous["frozen_utc"]}],
    }
    fr = freeze_record(paths, files, options, g, ENTRY_POINTS, mode="final", star=star,
                       note="surface freeze of phase 7 (M4), plan v4; reviewed at G3", extra_code=FREEZE_CODE, extra=extra)
    paths.frozen.write_text(json.dumps(fr, indent=1, sort_keys=True, default=str) + "\n")
    log(f"frozen_choices.json: {sha(paths.frozen)}")
    return fr


# --------------------------------------------------------------------------- dry run (synthetic, outside the custody)
def _synthetic_cases(seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    days = pd.date_range("2025-01-01", "2026-11-27", freq="D", tz="UTC")
    rows = []
    for hz, airports in ct.HAZARD_AIRPORTS.items():
        for k, a in enumerate(airports):
            if hz == "wind":
                grid = [(ev, lead, None) for ev in ("main", "common_20_10", "common_15_10") for lead in (12, 36, 60)]
                grid += [("night", 12, None)] if a == "LEBL" else []
                grid += [("nogust", 12, None)] if a == "LEIB" else []
            else:
                grid = [(ev, None, n) for ev in ("V800", "V1500") for n in (1, 2)]
            for ev, lead, night in grid:
                valid = days + (pd.Timedelta(hours=lead) if lead else pd.Timedelta(days=night, hours=6))
                rows.append(pd.DataFrame({"hazard": hz, "icao": a, "event": ev, "init_time": days,
                                          "valid_time": valid, "lead_h": lead if lead else np.nan,
                                          "night": night if night else np.nan}))
    df = pd.concat(rows, ignore_index=True)
    df["case_id"] = df["init_time"].dt.strftime("%Y%m%d") + "_" + df["lead_h"].fillna(0).astype(int).astype(str) \
        + "_" + df["night"].fillna(0).astype(int).astype(str)
    n = len(df)
    base = np.where(df["hazard"] == "wind", 0.03, 0.05)
    season = 0.5 * np.sin(2 * np.pi * df["init_time"].dt.day_of_year.to_numpy() / 365.25)
    z = np.log(base / (1 - base)) + season + rng.normal(0, 1.2, n)
    q = 1 / (1 + np.exp(-z))
    df["_o"] = (rng.random(n) < q).astype(float)

    def noisy(s):
        return 1 / (1 + np.exp(-(z + rng.normal(0, s, n))))

    df["p_C"] = base
    df["p_P"] = np.clip(base + 0.1 * (df["_o"].shift(1, fill_value=0) - base), 0.01, 0.99)
    df["p_A0"] = noisy(1.2)
    df["p_A0_nocorr"] = noisy(1.4)
    df["p_B"] = noisy(0.6)
    df["p_STAR"] = df["p_B"]
    df["p_A1"] = np.where(df["hazard"] == "fog", noisy(1.0), np.nan)
    df["p_XI4hgb"] = np.where(df["hazard"] == "fog", noisy(1.1), np.nan)
    return df


def _dry_predict(order, fr, override=None):
    cu.require_opening(order, "dry-run predictor")
    df = _synthetic_cases().drop(columns="_o")
    if override:  # the E-1 sensitivity: "Kaggle copies" move B a little
        df["p_B"] = np.clip(df["p_B"] + 1e-3, 0, 1)
    return df


def _dry_labels(order, keys, fr):
    cu.require_opening(order, "dry-run labeler")
    truth = _synthetic_cases()[[*KEYS, "_o"]].rename(columns={"_o": "o"})
    return keys[KEYS].merge(truth, on=KEYS, how="left")


def _dry_quarantine(order, fr):
    """Synthetic E-1 comparison: two copies, equal unless the rehearsal freeze asks for a difference."""
    cu.require_opening(order, "dry-run quarantine check")
    differs = bool(fr.get("dry_e1_differs", False))
    table = pd.DataFrame({"kaggle_copy": ["ens/gefs/LEBL/2026-06.parquet", "ens_fog/gefs/LEBL/2026-06.parquet"],
                          "custodied": ["ens/gefs/LEBL/2026-06.parquet", "ens_fog/gefs/LEBL/2026-06.parquet"],
                          "status": ["differs" if differs else "equal", "equal"],
                          "max_abs_diff_used": [1e-3 if differs else 0.0, 0.0]})
    over = {"ens/gefs/LEBL/2026-06.parquet": Path("synthetic")} if differs else {}
    return {"table": table, "sensitivity_required": differs, "override": over, "n_files": 2, "n_unmatched": 0}


def _dry_inputs(fr, manifest, allowlist):
    """Synthetic input check: nothing is missing unless the dry freeze names a missing input."""
    return list(fr.get("dry_missing_inputs", []))


# --------------------------------------------------------------------------- rehearsal of the real entry points
REHEARSAL_E1 = ("ens/gefs/LEBL/2024-06.parquet", "ens_fog/gefs/LEBL/2024-06.parquet")


def _rehearse_predict(order, fr, override=None):
    from awr import m4_entry as me

    cu.require_opening(order, "rehearsal predictor")
    return me.predict(order, fr, override, win=me.REHEARSAL, reader=me.RehearsalReader(override))


def _rehearse_labels(order, keys, fr):
    from awr import m4_entry as me

    cu.require_opening(order, "rehearsal labeler")
    return me.labels(order, keys, fr, reader=me.RehearsalReader())


def _rehearse_quarantine(order, fr):
    """E-1 on development copies: a "Kaggle" copy of ens/gefs/LEBL/2024-06 with u10 + 1e-3 (it must differ) and
    an identical copy of ens_fog/gefs/LEBL/2024-06 (it must not)."""
    from awr import m4_entry as me

    cu.require_opening(order, "rehearsal quarantine check")
    qdir = Path(fr["rehearsal_root"]) / "quarantine_pull"
    dev = me.RehearsalReader()
    for rel in REHEARSAL_E1:
        root, model, icao, month = rel.removesuffix(".parquet").split("/")
        df = dev.ens(model, icao, month, root)
        if root == "ens":
            df["u10"] = df["u10"] + 1e-3
        (qdir / rel).parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(qdir / rel, index=False)

    def mac(rel):
        r, m, i, mo = rel.removesuffix(".parquet").split("/")
        return dev.ens(m, i, mo, r)

    return me.quarantine_check(order, fr, qdir, mac_copy=mac)


def _rehearse_inputs(fr, manifest, allowlist):
    """The real input check on the rehearsal window (allow-list only: the rehearsal never uses the custody)."""
    from awr import m4_entry as me

    return me.missing_inputs(fr, me.REHEARSAL, manifest, allowlist)


DRY_HOOKS = {"predict": _dry_predict, "labels": _dry_labels, "quarantine": _dry_quarantine, "inputs": _dry_inputs,
             "rehearse_predict": _rehearse_predict, "rehearse_labels": _rehearse_labels,
             "rehearse_quarantine": _rehearse_quarantine, "rehearse_inputs": _rehearse_inputs}


def rehearse(root: Path) -> dict:
    """The whole opening with the REAL frozen choices and entry points on a learning window (2024, development
    files only, never the custody) in ``root``: guard, O_EXCL reservation, prediction, seal, E-1 (with a
    synthetic Kaggle difference), labels, scoring.  B is in-sample in 2024: the figures are a wiring check only."""
    import shutil

    paths = dry_paths(root)
    paths = Paths(paths.results, REPO, paths.manifest, paths.allowlist)
    paths.results.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(REAL.manifest, paths.manifest)
    shutil.copyfile(REAL.allowlist, paths.allowlist)
    fr = json.loads(REAL.frozen.read_text())
    fr.update(mode="dry_run", note="rehearsal on 2024 learning data; not the 2025+ test",
              entry_points={"predictor": DRY + "rehearse_predict", "labeler": DRY + "rehearse_labels",
                            "quarantine_check": DRY + "rehearse_quarantine", "input_check": DRY + "rehearse_inputs"},
              rehearsal_root=str(paths.results.parent))
    paths.frozen.write_text(json.dumps(fr, indent=1, sort_keys=True))
    return run(paths)


def dry_paths(root: Path) -> Paths:
    """The paths of a rehearsal in ``root``, which must be outside the repo results and the custody."""
    root = Path(root).resolve()
    forbidden = [cu.RESULTS.resolve(), cu.custody_dir().resolve()]
    if any(root == f or f in root.parents for f in forbidden):
        raise OpeningRefused(f"the dry run must stay outside {forbidden}")
    return Paths(root / "results", root, root / "custody_manifest.json", root / "dev_inputs_allowlist.json")


def dry_world(root: Path) -> Paths:
    """A synthetic freeze in ``root`` (outside the repo results and the custody): pins computed now, dry-run
    entry points, synthetic manifest, allow-list and one artifact."""
    paths = dry_paths(root)
    root = paths.files_root
    paths.results.mkdir(parents=True, exist_ok=True)
    for p, body in ((paths.manifest, {"entries": {}}), (paths.allowlist, {"files": {}})):
        p.write_text(json.dumps(body))
    (root / "artifacts").mkdir(exist_ok=True)
    (root / "artifacts" / "B_wind.json").write_text(json.dumps({"synthetic": True}))
    opts = {hz: {a: "G" for a in airports} for hz, airports in ct.HAZARD_AIRPORTS.items()}
    fr = freeze_record(paths, ["artifacts/B_wind.json"], opts, {"wind": "V3", "fog": "N1"},
                       {"predictor": DRY + "predict", "labeler": DRY + "labels", "quarantine_check": DRY + "quarantine",
                        "input_check": DRY + "inputs"},
                       mode="dry_run",
                       note="synthetic rehearsal; not the 2025+ test")
    paths.frozen.write_text(json.dumps(fr, indent=1))
    return paths


def dry_run(root: Path) -> dict:
    """The whole opening on synthetic data in ``root``; never the real freeze, the custody or the 2025+ labels."""
    return run(dry_world(root))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--final", action="store_true", help="G4: open the 2025+ test, once")
    g.add_argument("--dry-run", type=Path, metavar="DIR", help="synthetic rehearsal in DIR")
    g.add_argument("--check", action="store_true", help="run only the guard on the real freeze (reads no label)")
    g.add_argument("--freeze", action="store_true", help="write results/phase7/frozen_choices.json (before the opening)")
    g.add_argument("--rehearse", type=Path, metavar="DIR", help="the real entry points on 2024 learning data in DIR")
    ap.add_argument("--rebuild-refs", action="store_true", help="with --freeze: rebuild the C/P tables")
    ap.add_argument("--reason", default="", help="with --freeze: why the existing freeze is replaced")
    ap.add_argument("--resume", metavar="REASON", help="with --final or --dry-run: resume an interrupted opening "
                    "from the sealed predictions (or annul an unsealed reservation and go back to the gate)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if args.rehearse:
        s = rehearse(args.rehearse)
        log.info("%s", json.dumps(s, default=str)[:3000])
        return 0
    if args.freeze:
        freeze(REAL, args.rebuild_refs, reason=args.reason)
        log.info("frozen: %s", sha(REAL.frozen))
        return 0
    if args.resume is not None and args.check:
        ap.error("--resume goes with --final or --dry-run")
    if args.resume is not None:
        s = resume(dry_paths(args.dry_run) if args.dry_run else REAL, args.resume)
    elif args.dry_run:
        s = dry_run(args.dry_run)
    elif args.check:
        guard(REAL)
        s = {"guard": "ok"}
    else:
        s = run(REAL)
    log.info("%s", json.dumps(s, default=str)[:2000])
    return 0


if __name__ == "__main__":
    sys.exit(main())

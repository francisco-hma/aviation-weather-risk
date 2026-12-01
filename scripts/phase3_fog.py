"""Phase 3: low visibility / fog / approximate LVP at LEMD and LEMG.

Development mode (default) never reads LEMD/LEMG observations from 2022-07-01 on (the
closed test labels, plan decision 7): ``--partition`` first splits their METAR files at that
date, development code opens only the open partitions (``awr.fog.read_metar``), hashes only
those in its manifest, and checks every table with ``awr.fog.assert_closed``. It runs:

* devA - the walk-forward folds (test seasons 2022-23 ... 2026) scored at the six training
  airports (V1500/V800/V550), every level, plus canaries and declared variants;
* devB - LEMD/LEMG on the two open seasons (2020-21, 2021-22), cross-season (not
  walk-forward), for a first look at the approximate LVP;

and writes ``results/phase3/experiments.csv``, ``dev_*.csv``, ``dev_choices.json``.

Every development result is sealed when it is written (its SHA-256 goes into
``dev_seal.json``). ``--freeze`` copies ``dev_choices.json`` to ``frozen_choices.json`` with a
timestamp, the hashes of the protocol and the code and the sealed evidence hashes; it is
refused if the code or the protocol changed since the development run, if any evidence file
differs from its seal, if the choices do not follow from the evidence by their declared rules,
or once G4 has started (the G1-G3 reviewers freeze, not the builder). ``--final`` validates the
freeze, records the opening of the test in ``results/phase3/test_opened.json`` BEFORE its first
read (a second run is refused, except ``--recover`` with the same freeze), and only then
builds features and opens the test labels, with 1000 bootstrap draws (fixed).

Usage:
  ~/.venvs/awr/bin/python scripts/phase3_fog.py --partition  # once, before development
  ~/.venvs/awr/bin/python scripts/phase3_fog.py            # development
  ~/.venvs/awr/bin/python scripts/phase3_fog.py --freeze   # after G1-G3
  ~/.venvs/awr/bin/python scripts/phase3_fog.py --final    # G4, once
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from threadpoolctl import threadpool_limits  # noqa: E402

from awr import fog  # noqa: E402
from awr import fog_pipeline as fp  # noqa: E402
from awr.config import DATA_DIR  # noqa: E402

threadpool_limits(2)  # BLAS / OpenMP threads: keep the shared machine responsive

OUT = ROOT / "results" / "phase3"
PROTOCOL = ROOT / "docs" / "phase3_protocol.md"
FROZEN = OUT / "frozen_choices.json"
DEV_CHOICES = OUT / "dev_choices.json"
OPENED = OUT / "test_opened.json"  # written by --final before its first read of the closed period
T0 = time.time()

ALL_LEVELS = ["C+", "P+", "L1", "L1-local", "L1+obs", "L1c", "L2", "L3", "L4w", "L4m", "L1-ifs", "L1-gefs"]
N2_LEVELS = ["C+", "L1"]
CANDIDATES = ["L1", "L1c", "L2", "L3", "L4w", "L4m"]  # delivered level chosen among these on validation
SECONDARY_PAIRS = [
    ("L1", "L1-local"),
    ("L1+obs", "P+"),
    ("L2", "L1c"),
    ("L3", "L1c"),
    ("L4w", "L1c"),
    ("L4m", "L1c"),
    ("L1c", "L1"),
    ("L1-ifs", "L1-gefs"),
    ("L1", "C+"),
    ("L1", "L0_pool"),
]
POST48R1_FROM = 2023  # first season after IFS cycle 48r1 (ENS resolution upgrade, 2023-06-27)
N_JOBS = 2  # processes for the folds (the machine is shared: at most 2)
BLOCK_DAYS = 7  # bootstrap blocks (coordinator's amendment, consistent with phases 1-6)
SENS_BLOCK_DAYS = 28  # sensitivity
N_BOOT_FINAL = 1000  # bootstrap draws at G4 (fixed; not a command-line choice)
MIN_REASON = 10  # non-blank characters of a --refreeze / --repartition reason
PRIMARY = {  # the declared primary result (protocol, section 1)
    "event": "lvp",
    "site": "LEMD",
    "night": "N1",
    "issue": "morning",
    "months": list(fog.OCT_MAR),
    "level": "L1",
    "references": ["C", "P"],
    "bss_threshold": 0.05,
}


def log(msg: str) -> None:
    print(f"[{time.time() - T0:7.1f}s] {msg}", flush=True)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def protocol_hash() -> str:
    return sha256(PROTOCOL) if PROTOCOL.is_file() else "missing"


CODE_ROOTS = (
    "awr/fog.py",
    "awr/fog_models.py",
    "awr/fog_pipeline.py",
    "awr/verify.py",
    "awr/postprocess/evaluation.py",
    "awr/postprocess/logistic.py",
)


def code_files() -> list[str]:
    """Every file whose code can change a phase-3 number: this script and the static closure of
    the ``awr`` imports of the computing modules (parsed with ``ast``, so the list does not
    depend on what a process happened to import), package ``__init__`` files included."""
    import ast

    seen, todo = set(), list(CODE_ROOTS)
    while todo:
        rel = todo.pop()
        if rel in seen or not (ROOT / rel).is_file():
            continue
        seen.add(rel)
        parts = Path(rel).parts
        for n in range(1, len(parts)):  # enclosing package __init__ files
            init = str(Path(*parts[:n], "__init__.py"))
            if init not in seen:
                todo.append(init)
        for node in ast.walk(ast.parse((ROOT / rel).read_text())):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                names = [node.module] + [f"{node.module}.{a.name}" for a in node.names]
            for name in names:
                if name == "awr" or name.startswith("awr."):
                    base = Path(*name.split("."))
                    for cand in (base.with_suffix(".py"), base / "__init__.py"):
                        if (ROOT / cand).is_file():
                            todo.append(str(cand))
    return sorted(seen) + ["scripts/phase3_fog.py"]


def code_hashes() -> dict:
    """sha256 of every file of ``code_files()``: development evidence, the freeze and the final
    run are bound to these."""
    return {f: sha256(ROOT / f) for f in code_files()}


EVIDENCE = (
    "dev_choices.json",
    "dev_run_manifest.json",
    "dev_validation_losses.csv",
    "dev_paired.csv",
    "dev_metrics.csv",
    "dev_explore.csv",
    "experiments.csv",
    "dev_bh_family.csv",
    "dev_event_counts.csv",
    "dev_hyperparameters.csv",
    "dev_tables.md",
    "dev_predictions_devA.parquet",
    "dev_predictions_devB.parquet",
)  # development results, each sealed (SHA-256 into dev_seal.json) when it is written
SEAL = "dev_seal.json"
SEALED: dict = {}


def _seal(path: Path) -> None:
    """Record the SHA-256 of a development result at the moment it is written."""
    SEALED[path.name] = sha256(path)


def write_seal() -> None:
    (OUT / SEAL).write_text(
        json.dumps(
            {
                "files": dict(sorted(SEALED.items())),
                "code_sha256": code_hashes(),
                "protocol_sha256": protocol_hash(),
                "made_utc": datetime.now(UTC).isoformat(timespec="seconds"),
            },
            indent=1,
        )
    )


def check_seal() -> dict:
    """The seal of the development results and every sealed file unchanged since it was
    written; exits otherwise. Returns the evidence hashes (files and the seal itself)."""
    if not (OUT / SEAL).is_file():
        sys.exit(f"refusing: {SEAL} is missing (rerun the development mode)")
    seal = json.loads((OUT / SEAL).read_text())
    files = seal.get("files", {})
    bad = [f for f in EVIDENCE if f not in files or not (OUT / f).is_file() or sha256(OUT / f) != files[f]]
    if bad:
        sys.exit(f"refusing: development results missing or changed since they were written: {bad}")
    return {**{f: files[f] for f in EVIDENCE}, SEAL: sha256(OUT / SEAL)}


FROZEN_KEYS = (
    "candidates",
    "delivered_level",
    "l4_method",
    "block_days",
    "refit_variant",
    "primary",
    "protocol_sha256",
    "code_sha256",
    "frozen_utc",
    "evidence_sha256",
    "environment",
)


def environment() -> dict:
    import sklearn
    import torch

    return {
        "python": platform.python_version(),
        "numpy": np.__version__,
        "pandas": pd.__version__,
        "sklearn": sklearn.__version__,
        "torch": torch.__version__,
    }


def select_delivered(vl: pd.DataFrame, cand_all) -> tuple[str, pd.Series, list, str]:
    """Declared validation rule: lowest mean validation log-score over the devA folds where every
    candidate has a score (else the folds where every base candidate has one), among the
    candidates scored in all of them. Returns (delivered, means, folds, L4 method)."""
    cand_all = list(cand_all)
    have = vl.dropna(subset=["val_loss"]).groupby("fold")["level"].agg(set)
    common_folds = [f for f, lv in have.items() if set(cand_all) <= lv]
    if not common_folds:
        common_folds = [f for f, lv in have.items() if set(CANDIDATES) <= lv]
    common = vl[vl.fold.isin(common_folds) & vl.level.isin(cand_all)]
    complete = common.groupby("level").val_loss.count() == len(common_folds)
    mean_vl = (
        common[common.level.isin(complete[complete].index)].groupby("level").val_loss.mean().sort_values()
    )
    delivered = mean_vl.index[0] if len(mean_vl) else "L1"
    l4 = "L4w" if ("L4w" in mean_vl and "L4m" in mean_vl and mean_vl["L4w"] < mean_vl["L4m"]) else "L4m"
    return delivered, mean_vl, list(common_folds), l4


def refit_rule(exp: pd.DataFrame) -> str:
    """Declared refit rule: seasons after 48r1 only if L1post - L1 (V800) has its whole interval
    below 0 on devA, else every season."""
    if "experiment" not in exp:
        return "all-seasons"
    d = exp[
        (exp["experiment"] == "refit-after-48r1")
        & (exp["a"] == "L1post")
        & (exp["b"] == "L1")
        & exp["scope"].astype(str).str.contains("v800")
    ]
    return "post48r1" if (len(d) and d.iloc[0].dbs < 0 and d.iloc[0].dbs_hi < 0) else "all-seasons"


def check_choice_rules(ch: dict, out: Path | None = None) -> list[str]:
    """The choices must follow from the sealed evidence by their declared rules: the primary
    result as declared, 7-day blocks, the candidate set, the delivered system and the L4 method
    recomputed from ``dev_validation_losses.csv``, the refit variant from ``experiments.csv``.
    Returns the list of violations."""
    out = OUT if out is None else out
    bad = []
    if ch.get("primary") != PRIMARY:
        bad.append("primary")
    if ch.get("block_days") != BLOCK_DAYS:
        bad.append("block_days")
    cand = ch.get("candidates")
    if not isinstance(cand, list) or not set(CANDIDATES) <= set(cand) or not set(cand) <= deliverable():
        return bad + ["candidates"]
    try:
        vl = pd.read_csv(out / "dev_validation_losses.csv")
        exp = pd.read_csv(out / "experiments.csv", low_memory=False)
    except (OSError, pd.errors.ParserError, pd.errors.EmptyDataError):
        return bad + ["evidence unreadable"]
    if not {"fold", "level", "val_loss"} <= set(vl.columns):
        return bad + ["dev_validation_losses.csv"]
    delivered, means, folds, l4 = select_delivered(vl, cand)
    if ch.get("delivered_level") != delivered or ch.get("delivered_level") not in deliverable():
        bad.append("delivered_level")
    if ch.get("l4_method") != l4:
        bad.append("l4_method")
    if list(ch.get("validation_folds", [])) != folds:
        bad.append("validation_folds")
    if ch.get("refit_variant") != refit_rule(exp):
        bad.append("refit_variant")
    return bad


def validate_frozen(path: Path | None = None) -> dict:
    """Checks made inside ``final`` before anything else (no feature is built and no label is
    read before they pass): the frozen file exists and is complete; ``frozen_utc`` is an ISO
    time with a zero UTC offset, strictly in the past; the protocol, every code file
    (``code_files``) and every development result the choices rest on (``EVIDENCE``) are
    byte-identical to the ones the freeze recorded; the frozen choices equal those of
    ``dev_choices.json``; the numerical environment is the frozen one; the choices are in the
    declared range. Exits with a message otherwise."""
    path = FROZEN if path is None else path
    if not path.is_file():
        sys.exit(f"refusing to run --final: {path} does not exist (freeze the design first)")
    try:
        ch = json.loads(path.read_text())
    except json.JSONDecodeError as e:
        sys.exit(f"refusing to run --final: {path} is not valid JSON ({e})")
    missing = [k for k in FROZEN_KEYS if k not in ch]
    if missing:
        sys.exit(f"refusing to run --final: frozen choices lack {missing}")
    try:
        t = datetime.fromisoformat(str(ch["frozen_utc"]))
    except (TypeError, ValueError):
        sys.exit("refusing to run --final: frozen_utc is not an ISO timestamp")
    if t.utcoffset() is None or t.utcoffset().total_seconds() != 0 or not t < datetime.now(UTC):
        sys.exit(
            "refusing to run --final: frozen_utc must be a UTC time (offset +00:00) strictly in the past"
        )
    if ch["protocol_sha256"] != protocol_hash():
        sys.exit("refusing to run --final: docs/phase3_protocol.md changed after the freeze")
    now = code_hashes()
    frozen_code = ch["code_sha256"] if isinstance(ch["code_sha256"], dict) else {}
    changed = sorted(f for f in set(now) | set(frozen_code) if now.get(f) != frozen_code.get(f))
    if changed:
        sys.exit(f"refusing to run --final: code changed after the freeze: {changed}")
    ev = ch["evidence_sha256"] if isinstance(ch["evidence_sha256"], dict) else {}
    bad = [
        f
        for f in EVIDENCE + (SEAL,)
        if ev.get(f) is None or not (OUT / f).is_file() or sha256(OUT / f) != ev[f]
    ]
    if bad:
        sys.exit(f"refusing to run --final: development evidence missing or changed after the freeze: {bad}")
    seal = json.loads((OUT / SEAL).read_text()).get("files", {})
    if any(seal.get(f) != ev[f] for f in EVIDENCE):
        sys.exit("refusing to run --final: the frozen evidence hashes differ from the seal written with it")
    dev = json.loads((OUT / "dev_choices.json").read_text())
    diff = [
        k
        for k in ("candidates", "delivered_level", "l4_method", "block_days", "refit_variant", "primary")
        if dev.get(k) != ch[k]
    ]
    if diff:
        sys.exit(f"refusing to run --final: frozen choices differ from dev_choices.json: {diff}")
    if ch["environment"] != environment():
        sys.exit(
            f"refusing to run --final: environment {environment()} differs "
            f"from the frozen {ch['environment']}"
        )
    rules = check_choice_rules(ch)
    if rules:
        sys.exit(
            f"refusing to run --final: frozen choices do not follow from the evidence by their rules: {rules}"
        )
    return ch


def open_test(recover: bool = False) -> "fog.G4Authorization":
    """Record the start of G4 in ``test_opened.json`` BEFORE the first read of the closed period
    and return the authorization the common reader checks. A second run is refused; only
    ``--recover`` with the same frozen file (an interrupted run) is allowed, and it is logged."""
    frozen_sha = sha256(FROZEN)
    now = datetime.now(UTC).isoformat(timespec="seconds")
    if OPENED.exists():
        rec = json.loads(OPENED.read_text())
        if rec.get("frozen_sha256") != frozen_sha:
            sys.exit("refusing to run --final: G4 was opened with another freeze; it cannot be repeated")
        if not recover:
            sys.exit(
                f"refusing to run --final: G4 was already opened at {rec.get('opened_utc')}; "
                "only --recover of the same freeze is allowed"
            )
        rec.setdefault("recoveries", []).append(now)
        OPENED.write_text(json.dumps(rec, indent=1))
    else:
        with open(OPENED, "x") as fh:  # exclusive: two runs cannot both be the first
            fh.write(
                json.dumps(
                    {
                        "opened_utc": now,
                        "frozen_sha256": frozen_sha,
                        "n_boot": N_BOOT_FINAL,
                        "code_sha256": code_hashes(),
                        "recoveries": [],
                    },
                    indent=1,
                )
            )
    return fog.authorize_g4(FROZEN, OPENED)


def run_manifest(mode: str, extra: dict) -> dict:
    try:
        commit = subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True
        ).stdout.strip()
        dirty = bool(
            subprocess.run(
                ["git", "-C", str(ROOT), "status", "--porcelain"], capture_output=True, text=True
            ).stdout.strip()
        )
    except Exception:  # noqa: BLE001
        commit, dirty = "unknown", True
    import sklearn
    import torch

    return {
        "mode": mode,
        "utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "commit": commit,
        "dirty": dirty,
        "python": platform.python_version(),
        "numpy": np.__version__,
        "pandas": pd.__version__,
        "sklearn": sklearn.__version__,
        "torch": torch.__version__,
        "protocol_sha256": protocol_hash(),
        "code_sha256": code_hashes(),
        "seeds": {"bootstrap": 0, "network": list(range(5)), "hgb": 0},
        **extra,
    }


def input_manifest(sites, final: bool = False, auth=None) -> dict:
    """SHA-256 of the inputs, through the same guarded readers (development: open partitions of
    LEMD/LEMG and their ensemble months before CLOSED_FROM only)."""
    files = {}
    for s in sites:
        p = fog.metar_path(s, final, DATA_DIR, auth)
        files[str(p.relative_to(DATA_DIR))] = sha256(p)
    h = hashlib.sha256()
    n = 0
    for m in ("ifs", "gefs"):
        for s in sorted(sites):
            for p in fog.ensemble_files(m, s, final, DATA_DIR, auth):
                h.update(f"{m}/{s}/{p.name}:{sha256(p)}".encode())
                n += 1
    files["ens_fog (combined, sorted, per-file sha256)"] = {"n_files": n, "sha256": h.hexdigest()}
    return files


# --------------------------------------------------------------------------- helpers
CACHE = DATA_DIR / "phase3" / "fold_cache"
PROVENANCE: list[dict] = []  # provenance of every fold result used by this run (written to the manifest)


def _mode(f) -> str:
    return "final" if f.kind == "final" else "dev"


def _cache_paths(key: str, f) -> tuple[Path, Path]:
    d = CACHE / _mode(f)  # one directory per mode: a development result is never read by --final
    return d / f"{key}.pkl", d / f"{key}.json"


def fold_key(d, f, levels, k, issues, sites, lvp) -> str:
    """Content key of a fold run: the rows it can see, its definition, the mode and the code of
    the computing modules (so a cached fold is reused only when nothing it depends on changed)."""
    rows = d[d.season.isin(f.train + f.val + f.test) & d.site.isin(sites)]
    h = hashlib.sha256()
    h.update(pd.util.hash_pandas_object(rows, index=False).to_numpy().tobytes())
    grids = {k2: v for k2, v in __import__("awr.fog_models", fromlist=["GRIDS"]).GRIDS.items()}
    h.update(
        json.dumps(
            [
                _mode(f),
                f.name,
                f.train,
                f.val,
                f.test,
                f.score_sites,
                list(levels),
                k,
                list(issues),
                list(sites),
                lvp,
                grids,
            ],
            default=str,
        ).encode()
    )
    explored = [fp.LEVELS[x] for x in levels if x in VARIANTS]
    if explored:
        h.update(repr(explored).encode())
    for name, digest in sorted(code_hashes().items()):
        if name != "scripts/phase3_fog.py":
            h.update(f"{name}:{digest}".encode())
    return h.hexdigest()[:24]


def load_fold_cache(key, f):
    """A cached fold result, or None. Its provenance record (mode, key, fold, SHA-256 of the
    pickle) is checked before the pickle is opened; anything missing or different -> recompute."""
    import pickle

    if key is None:
        return None
    pkl, rec = _cache_paths(key, f)
    if not (pkl.is_file() and rec.is_file()):
        return None
    meta = json.loads(rec.read_text())
    if meta.get("mode") != _mode(f) or meta.get("key") != key or meta.get("fold") != f.name:
        return None
    if meta.get("sha256") != sha256(pkl):
        return None
    with open(pkl, "rb") as fh:
        res = pickle.load(fh)
    PROVENANCE.append({k: meta.get(k) for k in PROV_KEYS})
    return res


PROV_KEYS = ("fold", "key", "levels", "host", "environment", "created_utc", "sha256", "source_sha256")


def save_fold_cache(
    key, res, f, levels, host: str = "local", env: dict | None = None, source_sha256: str | None = None
) -> None:
    import pickle

    if key is None:
        return
    pkl, rec = _cache_paths(key, f)
    pkl.parent.mkdir(parents=True, exist_ok=True)
    with open(pkl.with_suffix(".tmp"), "wb") as fh:
        pickle.dump(res, fh)
    pkl.with_suffix(".tmp").replace(pkl)
    meta = {
        "mode": _mode(f),
        "key": key,
        "fold": f.name,
        "levels": list(levels),
        "host": host,
        "environment": env or environment(),
        "created_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "sha256": sha256(pkl),
        "source_sha256": source_sha256,
    }
    rec.write_text(json.dumps(meta, indent=1))
    PROVENANCE.append({k: meta[k] for k in PROV_KEYS})


IMPORT_KEYS = (
    "mode",
    "key",
    "fold",
    "train",
    "val",
    "test",
    "levels",
    "k",
    "issues",
    "sites",
    "lvp",
    "code_sha256",
    "host",
    "environment",
    "sha256",
)


def import_fold(pkl_path: Path, manifest_path: Path, d, f, levels, k, issues, sites, lvp) -> str:
    """Store a development fold result computed elsewhere (e.g. a Kaggle kernel run on the same
    code and case table). Its manifest (written by the remote run next to the pickle) must, BEFORE
    the pickle is opened: be in development mode, name this fold (name, train / validation / test
    seasons), its levels, night, issues, sites and LVP flag, carry the content key computed here
    from the local case table and the current code hashes, and give the SHA-256 of the pickle.
    After loading, the result must be a development result of this fold only (test seasons and
    airports of the fold, no closed LEMD/LEMG night). Host, environment and both digests are
    recorded in the cache and the run manifest."""
    import pickle

    if _mode(f) != "dev":
        raise ValueError("only development folds can be imported")
    pkl_path, manifest_path = Path(pkl_path), Path(manifest_path)
    man = json.loads(manifest_path.read_text())
    missing = [x for x in IMPORT_KEYS if x not in man]
    if missing:
        raise ValueError(f"import manifest lacks {missing}")
    key = fold_key(d, f, levels, k, issues, sites, lvp)
    code = {n: h for n, h in code_hashes().items() if n != "scripts/phase3_fog.py"}
    expect = {
        "mode": "dev",
        "key": key,
        "fold": f.name,
        "train": list(f.train),
        "val": list(f.val),
        "test": list(f.test),
        "levels": list(levels),
        "k": k,
        "issues": list(issues),
        "sites": list(sites),
        "lvp": lvp,
        "code_sha256": code,
    }
    diff = [x for x, v in expect.items() if man[x] != v]
    if diff:
        raise ValueError(f"import manifest does not match this fold, case table or code: {diff}")
    digest = sha256(pkl_path)
    if man["sha256"] != digest:
        raise ValueError("imported pickle does not match the SHA-256 of its manifest")
    with open(pkl_path, "rb") as fh:
        res = pickle.load(fh)
    if not (isinstance(res, tuple) and len(res) == 2 and isinstance(res[0], pd.DataFrame)):
        raise ValueError("imported result is not (predictions, info)")
    p = res[0]
    if len(p) and (
        not set(fog.season_of(p["night"])) <= set(f.test)
        or not set(p["site"]) <= set(f.score_sites)
        or not set(p["issue"]) <= set(issues)
    ):
        raise ValueError("imported predictions fall outside the fold's test seasons, airports or issues")
    fog.assert_closed(p, final=False)
    save_fold_cache(key, res, f, levels, host=man["host"], env=man["environment"], source_sha256=digest)
    return key


def _init_worker():
    threadpool_limits(2)


def _run_fold_job(args):
    cases, f, levels, k, issues, sites, lvp = args
    return fp.run_fold(
        cases, f, levels, k=k, issues=issues, sites=sites, log=lambda m: print(m, flush=True), lvp=lvp
    )


def run_set(cases, folds, levels, k, issues, sites, transform=None, lvp=True, n_jobs=N_JOBS):
    """Run ``folds`` (in up to ``n_jobs`` processes when no transform is given)."""
    d = cases[cases.night_k == k]
    keys = [None if transform is not None else fold_key(d, f, levels, k, issues, sites, lvp) for f in folds]
    res = [load_fold_cache(key, f) for key, f in zip(keys, folds)]
    todo = [i for i, r in enumerate(res) if r is None]
    if todo:
        log(f"  running {len(todo)} of {len(folds)} folds (k={k}, {list(levels)})")
    if n_jobs > 1 and transform is None and len(todo) > 1:
        import multiprocessing as mp
        from concurrent.futures import ProcessPoolExecutor

        jobs = [(d, folds[i], levels, k, issues, sites, lvp) for i in todo]
        with ProcessPoolExecutor(n_jobs, mp_context=mp.get_context("spawn"), initializer=_init_worker) as ex:
            for i, r in zip(todo, ex.map(_run_fold_job, jobs)):
                res[i] = r
                save_fold_cache(keys[i], r, folds[i], levels)
    else:
        for i in todo:
            res[i] = fp.run_fold(
                d, folds[i], levels, k=k, issues=issues, sites=sites, log=log, lvp=lvp, transform=transform
            )
            save_fold_cache(keys[i], res[i], folds[i], levels)
    preds, infos = [], []
    for f, (p, info) in zip(folds, res):
        p["fold"] = f.name
        preds.append(p)
        infos.append(info)
        log(f"  fold {f.name} k={k} {issues}: {len(p)} test rows")
    return pd.concat(preds, ignore_index=True), infos


BH_ID = ["set", "scope", "event", "truth", "night", "issue", "experiment", "a", "b"]  # identity of a contrast


def scope_rows(pred, scopes, systems, pairs, block_days, n_boot, tag):
    mets, prs = [], []
    for name, mask, event, truth in scopes:
        sub = pred[mask(pred)]
        m, p = fp.score_scope(
            sub, event, systems, name, block_days=block_days, n_boot=n_boot, pairs=pairs, truth=truth
        )
        for r in m + p:
            r.update(tag)
        mets += m
        prs += p
    return mets, prs


def octmar(df):
    return df.month.isin(fog.OCT_MAR)


def auc_diff(
    sub: pd.DataFrame, a: str, b: str, event: str, block_days: int, n_boot: int, seed: int = 0
) -> list:
    """ROC area of ``a`` minus that of ``b`` on the same cases, with a block-bootstrap 95 %
    interval (blocks of ``block_days`` days of the target night, as for the Brier score)."""
    from awr.verify import date_blocks, roc_auc

    df = sub.dropna(subset=[f"y_{event}", f"{a}_{event}", f"{b}_{event}"])
    o, pa_, pb_ = (df[c].to_numpy(float) for c in (f"y_{event}", f"{a}_{event}", f"{b}_{event}"))
    blocks = date_blocks(df["night"], block_days)
    ub = np.unique(blocks)
    idx = {u: np.flatnonzero(blocks == u) for u in ub}
    rng = np.random.default_rng(seed)
    draws = []
    for _ in range(n_boot):
        rows = np.concatenate([idx[u] for u in rng.choice(ub, len(ub))])
        if 0 < o[rows].sum() < len(rows):
            draws.append(roc_auc(pa_[rows], o[rows]) - roc_auc(pb_[rows], o[rows]))
    d = roc_auc(pa_, o) - roc_auc(pb_, o)
    lo, hi = np.percentile(draws, [2.5, 97.5]) if draws else (np.nan, np.nan)
    return [float(d), float(lo), float(hi)]


def vloss(P: pd.DataFrame, Y: pd.DataFrame) -> float:
    """Validation log-score on the cases that were predicted (the validation rows of a fit are
    purged against the test season, so they can be fewer than the season's rows)."""
    from awr import fog_models as fm

    return fm.val_loss(P, Y.loc[Y.index.intersection(P.index)])


def honest_val_losses(infos) -> pd.DataFrame:
    """Validation loss per fold and level; L4w uses the weights of the previous fold
    (nested), so its validation loss is not in-sample."""
    from awr import fog_models as fm

    rows = []
    prev_w = None
    for info in infos:
        for lv, v in info["val_loss"].items():
            if lv in CANDIDATES:
                rows.append({"fold": info["fold"], "level": lv, "val_loss": v})
        vp = info["val_pred"]
        if all(m in vp for m in fp.COMBO_MEMBERS):
            members = [vp[m] for m in fp.COMBO_MEMBERS]
            va_y = info.get("val_y")
            if va_y is not None:
                rows.append(
                    {
                        "fold": info["fold"],
                        "level": "L4m",
                        "val_loss": vloss(fm.pool(members, [1 / 3] * 3), va_y),
                    }
                )
                if prev_w is not None:
                    rows.append(
                        {
                            "fold": info["fold"],
                            "level": "L4w",
                            "val_loss": vloss(fm.pool(members, prev_w), va_y),
                        }
                    )
        prev_w = info["weights"].get("L4w")
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- exploration (development only)
# Francisco's instruction of 2026-12-01: try feature sets, training-airport subsets, model families,
# combinations, isotonic recalibration, IFS / GEFS / pooled and the issue times on the development
# and validation seasons only; log every variant; choose the delivered level by the same validation
# rule (lowest mean validation log-score). The primary result stays L1.
_XOVER = ["ifs_xover", "gefs_xover"]
_COOL = ["ifs_cool", "gefs_cool", "gefs_lwdef"]
_I3_IFS = [c for c in fp.I3 if c.startswith("ifs_")]
_I3_GEFS = [c for c in fp.I3 if c.startswith("gefs_")]
_OBS = list(fog.OBS_FEATURES)
VARIANTS = {  # name: (kind, columns, uses observations, description)
    "X-I2+xover": ("logit", fp.CAL + fp.CORE + _XOVER, False, "logistic, I2 + cross-over temperature"),
    "X-I2+cool": ("logit", fp.CAL + fp.CORE + _COOL, False, "logistic, I2 + radiative cooling (cool, lwdef)"),
    "X-I2+rad": ("logit", fp.CAL + fp.CORE + _XOVER + _COOL, False, "logistic, I2 + cross-over + cooling"),
    "X-I2+tdd": ("logit", fp.CAL + fp.CORE + ["ifs_tddmin", "gefs_tddmin"], False, "logistic, I2 + min T-Td"),
    "X-I2+pw": ("logit", fp.CAL + fp.CORE + ["gefs_pw", "gefs_mslp"], False, "logistic, I2 + PW + MSLP"),
    "X-I3-ifs": ("logit", fp.CAL + _I3_IFS, False, "logistic, every IFS predictor (IFS only)"),
    "X-I3-gefs": ("logit", fp.CAL + _I3_GEFS, False, "logistic, every GEFS predictor (GEFS only)"),
    "X-I4": ("logit", fp.CAL + fp.I3 + _OBS, True, "logistic, I3 + observations (I4)"),
    "X-I2-hgb": ("hgb", fp.CAL + fp.CORE, False, "boosting, I2"),
    "X-I2-mlp": ("mlp", fp.CAL + fp.CORE, False, "network, I2"),
    "X-I4-hgb": ("hgb", fp.CAL + fp.I3 + _OBS, True, "boosting, I4"),
    "X-I4-mlp": ("mlp", fp.CAL + fp.I3 + _OBS, True, "network, I4"),
}
HEAVY = ("X-I2-hgb", "X-I2-mlp", "X-I4-hgb", "X-I4-mlp")  # run for the morning issue only
for _n, (_k, _c, _o, _d) in VARIANTS.items():
    fp.LEVELS[_n] = fp.Level(_n, _k, tuple(dict.fromkeys(_c)), obs=_o)
SUBSETS = {f"drop-{a}": tuple(x for x in fog.TRAIN_IFS if x != a) for a in fog.TRAIN_IFS}
SUBSETS["north-inland"] = ("LEVD", "LEDA", "LEZG")
SUBSETS["south"] = ("LEJR", "LEZL", "LEGR")
MEANS = {
    "M(L1+L2)": ("L1", "L2"),
    "M(L1c+L2)": ("L1c", "L2"),
    "M(L2+L3)": ("L2", "L3"),
    "M(L1+L2+L3)": ("L1", "L2", "L3"),
    "M(L1c+L2+L3)": ("L1c", "L2", "L3"),
}
ISO_BASES = ["L1", "L1c", "L2", "L3"] + [v for v in VARIANTS if not VARIANTS[v][2] or v in HEAVY]


def subset_transform(subset, fold):
    """Training seasons from the airports of ``subset`` only; the validation season keeps every
    airport, so the validation loss is measured on the same cases as for every other level."""
    keep = set(subset)
    return lambda rows: rows[rows.site.isin(keep) | rows.season.isin(fold.val)]


def iso_fit(p_val: pd.DataFrame, y_val: pd.DataFrame):
    """Isotonic recalibration per V event, fitted on validation predictions."""
    from sklearn.isotonic import IsotonicRegression

    y = y_val.loc[p_val.index]
    return {
        e: IsotonicRegression(y_min=0.0, y_max=1.0, out_of_bounds="clip").fit(p_val[e], y[e])
        for e in fog.EVENTS_V
    }


def iso_apply(cal, p: pd.DataFrame) -> pd.DataFrame:
    from awr import fog_models as fm

    out = pd.DataFrame(
        {e: np.clip(cal[e].predict(p[e].to_numpy(float)), fm.P_CLIP, 1 - fm.P_CLIP) for e in fog.EVENTS_V},
        index=p.index,
    )
    out["v800"] = np.minimum(out["v800"], out["v1500"])  # keep the nesting
    out["v550"] = np.minimum(out["v550"], out["v800"])
    return out


def posthoc_columns(
    pred: pd.DataFrame, infos: list[dict], val_rows: dict, names
) -> tuple[pd.DataFrame, list]:
    """Test predictions and honest validation losses of the post-hoc systems: equal-weight means
    of levels (no fitting) and isotonic recalibration of a level (test: calibrator fitted on the
    fold's validation predictions; validation loss: calibrator of the previous fold)."""
    from awr import fog_models as fm

    pred = pred.copy()
    rows, prev_cal = [], {}
    for info in infos:
        f = info["fold"]
        sel = pred.fold == f
        vp, vy = info["val_pred"], val_rows[f]
        for name in names:
            if name in MEANS:
                mem = MEANS[name]
                if all(m in vp for m in mem):
                    for e in fog.EVENTS_V:
                        pred.loc[sel, f"{name}_{e}"] = sum(pred.loc[sel, f"{m}_{e}"] for m in mem) / len(mem)
                    rows.append(
                        {
                            "fold": f,
                            "level": name,
                            "val_loss": vloss(fm.pool([vp[m] for m in mem], [1 / len(mem)] * len(mem)), vy),
                        }
                    )
            elif name.endswith("+iso"):
                base = name[: -len("+iso")]
                if base not in vp or vp[base] is None or not len(vp[base]):
                    continue
                cal = iso_fit(vp[base], vy)
                pt = pred.loc[sel, [f"{base}_{e}" for e in fog.EVENTS_V]].set_axis(list(fog.EVENTS_V), axis=1)
                ok = pt.notna().all(axis=1)
                adj = iso_apply(cal, pt[ok])
                for e in fog.EVENTS_V:
                    pred.loc[adj.index, f"{name}_{e}"] = adj[e].to_numpy()
                if base in prev_cal:
                    rows.append(
                        {
                            "fold": f,
                            "level": name,
                            "val_loss": vloss(iso_apply(prev_cal[base], vp[base]), vy),
                        }
                    )
                prev_cal[base] = cal
    return pred, rows


def explore(use_ifs, foldsA, predA, infosA, block_days, nb, tagbase):
    """Development exploration (training airports, devA folds). Returns (prediction table with
    every explored system, validation-loss rows, experiment rows, variant table)."""
    sites = list(fog.SITES_IFS)
    light = [v for v in VARIANTS if v not in HEAVY]
    px, ix = run_set(use_ifs, foldsA, light, 1, ("morning", "evening"), sites, lvp=False)
    ph, ih = run_set(use_ifs, foldsA, list(HEAVY), 1, ("morning",), sites, lvp=False)
    key = ["site", "run", "issue"]
    pred = predA.copy()
    for p in (px, ph):
        cols = [c for c in p.columns if c.startswith("X-")]
        pred = pred.merge(p[key + cols], on=key, how="left")
    vl = []
    for info in infosA:  # protocol levels that are not in CANDIDATES but can be delivered
        for lv in ("L1-ifs", "L1-gefs", "L1+obs@morning"):
            if lv in info["val_loss"]:
                vl.append({"fold": info["fold"], "level": lv.split("@")[0], "val_loss": info["val_loss"][lv]})
    for infos in (ix, ih):
        for info in infos:
            for lv, v in info["val_loss"].items():
                name = lv.split("@")[0]
                if name in VARIANTS and (not VARIANTS[name][2] or lv.endswith("@morning")):
                    vl.append({"fold": info["fold"], "level": name, "val_loss": v})
    # training-airport subsets (L1), one fold at a time (the transform depends on the fold)
    for sname, sub in SUBSETS.items():
        name = f"L1[{sname}]"
        for f in foldsA:
            ps, isub = run_set(
                use_ifs, [f], ["L1"], 1, ("morning",), sites, transform=subset_transform(sub, f), lvp=False
            )
            ps = ps.rename(columns={f"L1_{e}": f"{name}_{e}" for e in fog.EVENTS_V})
            idx = pred.fold == f.name
            m = pred.loc[idx, key].merge(ps[key + [f"{name}_{e}" for e in fog.EVENTS_V]], on=key, how="left")
            for e in fog.EVENTS_V:
                pred.loc[idx, f"{name}_{e}"] = m[f"{name}_{e}"].to_numpy()
            vl.append({"fold": f.name, "level": name, "val_loss": isub[0]["val_loss"].get("L1", np.nan)})
    # post-hoc systems from the validation predictions of every fold
    merged = []
    for a, b, c in zip(infosA, ix, ih):
        vp = {**a["val_pred"], **b["val_pred"], **c["val_pred"]}
        merged.append({"fold": a["fold"], "val_pred": vp})
    val_rows = {i["fold"]: i["val_y"] for i in infosA}
    names = list(MEANS) + [f"{b}+iso" for b in ISO_BASES]
    pred, ph_rows = posthoc_columns(pred, merged, val_rows, names)
    vl += ph_rows
    systems = list(VARIANTS) + [f"L1[{s}]" for s in SUBSETS] + names
    rows = []
    for issue in ("morning", "evening"):
        pm = pred[pred.issue == issue]
        sys_i = systems if issue == "morning" else [v for v in VARIANTS if VARIANTS[v][2] and v not in HEAVY]
        for s in sys_i:
            m, p = scope_rows(
                pm,
                [("devA train-airports v800 Oct-Mar", octmar, "v800", "y")],
                ["C", "P", "L1", s],
                [(s, "L1")],
                block_days,
                nb,
                {**tagbase, "set": "devA-explore", "night": "N1", "issue": issue, "experiment": s},
            )
            rows += [r for r in m if r["system"] == s] + p
    return pred, pd.DataFrame(vl), rows, ["L1-ifs", "L1-gefs", "L1+obs"] + systems


def deliverable() -> set:
    """Every system the validation rule may choose (protocol candidates and explored systems)."""
    return (
        set(CANDIDATES)
        | {"L1-ifs", "L1-gefs", "L1+obs"}
        | set(VARIANTS)
        | {f"L1[{s}]" for s in SUBSETS}
        | set(MEANS)
        | {f"{b}+iso" for b in ISO_BASES}
    )


def delivered_columns(use, folds, pred, infos, name, sites, lvp=True):
    """Test predictions of the delivered system ``name`` in the final run (V events and LVP), with
    the same machinery as in development. Isotonic: calibrator fitted on the fold's validation
    predictions, LVP left as the base level's; means: LVP = mean of the members' LVP."""
    key = ["site", "run", "issue"]
    pred = pred.copy()
    evs = list(fog.EVENTS_V) + (["lvp"] if lvp else [])
    base = name[: -len("+iso")] if name.endswith("+iso") else name
    if base in VARIANTS and f"{base}_v800" not in pred:
        iss = ("morning", "evening") if VARIANTS[base][2] else ("morning",)
        px, ix = run_set(use, folds, [base], 1, iss, sites, lvp=lvp)
        cols = [f"{base}_{e}" for e in evs if f"{base}_{e}" in px]
        pred = pred.merge(px[key + cols], on=key, how="left")
        for a, b in zip(infos, ix):
            a["val_pred"].update(b["val_pred"])
    if base.startswith("L1[") and f"{base}_v800" not in pred:
        sub = tuple(SUBSETS[base[3:-1]]) + tuple(fog.TARGETS)  # final training includes the targets
        for f in folds:
            ps, _ = run_set(
                use, [f], ["L1"], 1, ("morning",), sites, transform=subset_transform(sub, f), lvp=lvp
            )
            ps = ps.rename(columns={f"L1_{e}": f"{base}_{e}" for e in evs})
            idx = pred.fold == f.name
            m = pred.loc[idx, key].merge(
                ps[key + [f"{base}_{e}" for e in evs if f"{base}_{e}" in ps]], on=key, how="left"
            )
            for e in evs:
                if f"{base}_{e}" in m:
                    pred.loc[idx, f"{base}_{e}"] = m[f"{base}_{e}"].to_numpy()
    if name in MEANS or name.endswith("+iso"):
        val_rows = {i["fold"]: i["val_y"] for i in infos}
        pred, _ = posthoc_columns(pred, infos, val_rows, [name])
        if lvp and name in MEANS:
            pred[f"{name}_lvp"] = sum(pred[f"{m}_lvp"] for m in MEANS[name]) / len(MEANS[name])
        elif lvp and f"{base}_lvp" in pred:
            pred[f"{name}_lvp"] = pred[f"{base}_lvp"]
    return pred


def variant_table(vl_all: pd.DataFrame, exp_rows: list, common_folds, eligible=()) -> pd.DataFrame:
    """One row per system tried: family, features, airports, issue times tried, eligibility for
    the delivered level, mean validation loss on the common folds, devA test score (V800,
    Oct-Mar, morning; nominal 95 % interval, not adjusted for the number of systems tried)."""
    ex = pd.DataFrame(exp_rows)
    out = []
    for lv, g in vl_all.groupby("level"):
        g = g[g.fold.isin(common_folds)]
        desc = (
            VARIANTS[lv][3]
            if lv in VARIANTS
            else f"L1 trained on {', '.join(SUBSETS[lv[3:-1]])}"
            if lv.startswith("L1[")
            else f"equal-weight mean of {' + '.join(MEANS[lv])}"
            if lv in MEANS
            else f"isotonic recalibration of {lv[:-4]} (validation of the previous fold)"
            if lv.endswith("+iso")
            else "protocol level"
        )
        r = {
            "system": lv,
            "description": desc,
            "issues_tried": "morning, evening"
            if (lv == "L1+obs" or (lv in VARIANTS and VARIANTS[lv][2] and lv not in HEAVY))
            else "morning",
            "eligible": lv in set(eligible),
            "n_folds": int(g.val_loss.notna().sum()),
            "mean_val_logscore": float(g.val_loss.mean()) if len(g) else np.nan,
            "interval": "nominal 95 %, not adjusted for selection",
        }
        if len(ex):
            e = ex[
                (ex["system"] == lv)
                & (ex["issue"] == "morning")
                & (ex["night"] == "N1")
                & (ex["scope"] == "devA train-airports v800 Oct-Mar")
            ]
            if len(e):
                e = e.iloc[0]
                r.update(
                    {
                        "devA_v800_bss_C": e.get("bss_C"),
                        "devA_v800_bss_C_lo": e.get("bss_C_lo"),
                        "devA_v800_bss_C_hi": e.get("bss_C_hi"),
                        "devA_v800_logs": e.get("logs"),
                    }
                )
        out.append(r)
    return pd.DataFrame(out).sort_values("mean_val_logscore").reset_index(drop=True)


# --------------------------------------------------------------------------- markdown tables
def _f(x, nd=3):
    return "-" if x is None or not np.isfinite(x) else f"{x:+.{nd}f}" if nd == 3 else f"{x:.{nd}f}"


def ladder_md(met: pd.DataFrame, scope: str, issue: str = "morning", night: str = "N1") -> str:
    m = met[(met.scope == scope) & (met.issue == issue) & (met.night == night)]
    if m.empty:
        return f"(no rows for {scope})\n"
    r0 = m.iloc[0]
    out = [
        f"**{scope}**, night {night}, issue {issue}: {int(r0.n)} cases, {int(r0.n_events)} event nights, "
        f"{int(r0.n_blocks)} blocks"
        f"{'' if r0.reportable else ' - n/r by the protocol (< 20 events or < 30 blocks)'}",
        "",
        "| system | Brier | BSS vs C [95 %] | BSS vs P [95 %] | log-score | AUC | PR area |",
        "|---|---|---|---|---|---|---|",
    ]
    for _, r in m.iterrows():
        out.append(
            f"| {r.system} | {r.bs:.4f} | {_f(r.bss_C)} [{_f(r.bss_C_lo)}, {_f(r.bss_C_hi)}] | "
            f"{_f(r.get('bss_P'))} [{_f(r.get('bss_P_lo'))}, {_f(r.get('bss_P_hi'))}] | "
            f"{r.logs:.4f} | {r.auc:.3f} | {r.pr_auc:.3f} |"
        )
    return "\n".join(out) + "\n"


def pairs_md(par: pd.DataFrame, scope: str, pairs, issue: str = "morning") -> str:
    p = par[(par.scope == scope) & (par.issue == issue)]
    out = [
        "| A - B | Brier difference [95 %] | share of draws A better | DM p | BH q |",
        "|---|---|---|---|---|",
    ]
    for a, b in pairs:
        r = p[(p.a == a) & (p.b == b)]
        if len(r):
            r = r.iloc[0]
            out.append(
                f"| {a} - {b} | {r.dbs:+.4f} [{r.dbs_lo:+.4f}, {r.dbs_hi:+.4f}] | {r.frac_a_better:.2f} | "
                f"{r.dm_p:.3f} | {'-' if not np.isfinite(r.q_bh) else f'{r.q_bh:.3f}'} |"
            )
    return "\n".join(out) + "\n"


# --------------------------------------------------------------------------- development
def development(args) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    SEALED.clear()
    (OUT / SEAL).unlink(missing_ok=True)  # a run in progress has no seal
    sites = list(fog.SITES_GEFS)
    cases, nights = fp.build_case_table(final=False, sites=sites, log=log)
    fog.assert_closed(cases, final=False)
    # visible event counts (usable nights), per site and season
    cnt = []
    for s, nt in nights.items():
        v = nt[nt.ok & (nt.index >= fog.FIRST_NIGHT)]
        for season, g in v.groupby(fog.season_of(v.index)):
            r = {"site": s, "season": int(season), "nights": len(g)}
            for e in fog.event_columns(s):
                r[e] = int(g[e].sum())
                r[f"{e}_octmar"] = int(g[e][g.index.month.isin(fog.OCT_MAR)].sum())
            cnt.append(r)
    pd.DataFrame(cnt).to_csv(OUT / "dev_event_counts.csv", index=False)
    _seal(OUT / "dev_event_counts.csv")
    use = fp.usable(cases)
    use_ifs = use[use.site.isin(fog.SITES_IFS)]
    log(f"usable IFS+GEFS cases: {len(use_ifs)}")

    nb = getattr(args, "n_boot", None) or 1000
    mets, prs, exps = [], [], []
    tagbase = {"mode": "dev"}

    # ---------------- devA: walk-forward, training airports
    foldsA = fp.make_folds("devA")
    if args.quick:  # smoke run: first fold, small grids (outputs are overwritten by the full run)
        from awr import fog_models as fm

        foldsA = foldsA[:1]
        fm.GRIDS["logit"], fm.GRIDS["hgb"], fm.GRIDS["mlp"] = (
            fm.GRIDS["logit"][2:7:2],
            fm.GRIDS["hgb"][:2],
            fm.GRIDS["mlp"][:2],
        )
    for f in foldsA:
        fp.check_fold(f)
    levelsA = ALL_LEVELS if not args.quick else ["C+", "L1", "L1c", "L2", "L3", "L4w", "L4m"]
    predA, infosA = run_set(
        use_ifs, foldsA, levelsA, 1, ("morning", "evening"), list(fog.SITES_IFS), lvp=False
    )
    for info, f in zip(infosA, foldsA):
        va = use_ifs[(use_ifs.night_k == 1) & (use_ifs.issue == "morning") & use_ifs.season.isin(f.val)]
        info["val_y"] = va
    fog.assert_closed(predA, final=False)
    predA.to_parquet(OUT / "dev_predictions_devA.parquet", index=False)
    _seal(OUT / "dev_predictions_devA.parquet")
    # block length check (plan, section 7), before any devA score
    pm = predA[predA.issue == "morning"]
    ac = fp.daily_loss_autocorr(pm, "L1", "C", "v800", 14)
    block_days = BLOCK_DAYS  # fixed by the amendment of 2026-12-01; the autocorrelation is reported only
    log(
        f"autocorrelation at 14 d of the daily L1-C Brier difference (v800, devA): {ac:.3f}; "
        f"blocks {block_days} d (sensitivity {SENS_BLOCK_DAYS} d)"
    )
    systems = ["C", "P", "L0_pool", "L0_gefs"] + levelsA
    for issue in ("morning", "evening"):
        pm = predA[predA.issue == issue]
        sys_i = systems if issue == "morning" else ["C", "P", "P+", "L1", "L1+obs"]
        scopes = []
        for e in fog.EVENTS_V:
            scopes.append((f"devA train-airports {e} Oct-Mar", octmar, e, "y"))
            scopes.append((f"devA train-airports {e} all-year", lambda d: d.month > 0, e, "y"))
        if issue == "morning":
            scopes.append(("devA train-airports v800 Oct-Mar two-reports", octmar, "v800", "y2"))
            scopes.append(
                (
                    "devA train-airports v800 Oct-Mar onset",
                    lambda d: octmar(d) & (d.prev_v800 == 0),
                    "v800",
                    "y",
                )
            )
        m, p = scope_rows(
            pm,
            scopes,
            sys_i,
            SECONDARY_PAIRS,
            block_days,
            nb,
            {**tagbase, "set": "devA", "night": "N1", "issue": issue},
        )
        mets += m
        prs += p
    # N2
    predA2, _ = run_set(use_ifs, foldsA, N2_LEVELS, 2, ("morning",), list(fog.SITES_IFS), lvp=False)
    m, p = scope_rows(
        predA2,
        [
            ("devA train-airports v800 Oct-Mar", octmar, "v800", "y"),
            ("devA train-airports v1500 Oct-Mar", octmar, "v1500", "y"),
        ],
        ["C", "P", "C+", "L1", "L0_pool"],
        [("L1", "C+")],
        block_days,
        nb,
        {**tagbase, "set": "devA", "night": "N2", "issue": "morning"},
    )
    mets += m
    prs += p

    # ---------------- canaries and variants (devA, N1 morning, L1)
    pm = predA[predA.issue == "morning"]

    canaries = {}
    rng = np.random.default_rng(0)

    def shuffle(rows):
        r = rows.copy()
        perm = rng.permutation(len(r))
        r[list(fog.EVENTS_V)] = r[list(fog.EVENTS_V)].to_numpy()[perm]
        return r

    def year_before(rows):
        r = rows.copy()
        lab = use_ifs[["site", "night_k", "issue", "night"] + list(fog.EVENTS_V)].copy()
        lab["night"] = lab["night"] + pd.Timedelta(days=365)
        r = r.drop(columns=list(fog.EVENTS_V)).merge(
            lab, on=["site", "night_k", "issue", "night"], how="left"
        )
        return r.dropna(subset=list(fog.EVENTS_V)).set_axis(
            range(len(r.dropna(subset=list(fog.EVENTS_V)))), axis=0
        )

    for cname, tf in (("shuffle-train-labels", shuffle), ("labels-one-year-earlier", year_before)):
        pc, _ = run_set(
            use_ifs, foldsA, ["C+", "L1"], 1, ("morning",), list(fog.SITES_IFS), transform=tf, lvp=False
        )
        canaries[cname] = pc
    # target shifted by one day (training and test): N1 features against the night after
    sh = use_ifs.copy()
    nxt = use_ifs[["site", "night_k", "issue", "night"] + list(fog.EVENTS_V)].copy()
    nxt["night"] = nxt["night"] - pd.Timedelta(days=1)
    sh = sh.drop(columns=list(fog.EVENTS_V)).merge(nxt, on=["site", "night_k", "issue", "night"], how="inner")
    pc, _ = run_set(sh, foldsA, ["C+", "L1"], 1, ("morning",), list(fog.SITES_IFS), lvp=False)
    canaries["target-shifted-one-day"] = pc
    for cname, pc in canaries.items():
        m, _ = scope_rows(
            pc,
            [
                ("devA train-airports v800 Oct-Mar", octmar, "v800", "y"),
                ("devA train-airports v1500 Oct-Mar", octmar, "v1500", "y"),
            ],
            ["C", "P", "C+", "L1"],
            [],
            block_days,
            nb,
            {**tagbase, "set": "devA-canary", "night": "N1", "issue": "morning", "experiment": cname},
        )
        exps += m
    # variant: train only after IFS 48r1 (folds whose training span allows it)
    vfolds = [f for f in foldsA if min(f.test) >= POST48R1_FROM + 2]
    if vfolds:
        post = [
            fp.Fold(
                f.name + "post48r1",
                "devA",
                tuple(s for s in f.train if s >= POST48R1_FROM),
                f.val,
                f.test,
                f.score_sites,
            )
            for f in vfolds
        ]
        pv, _ = run_set(use_ifs, post, ["L1"], 1, ("morning",), list(fog.SITES_IFS), lvp=False)
        pv = pv.rename(columns={f"L1_{e}": f"L1post_{e}" for e in fog.EVENTS_V})
        base = pm[pm.fold.isin([f.name for f in vfolds])]
        mrg = base.merge(
            pv[["site", "run", "issue"] + [f"L1post_{e}" for e in fog.EVENTS_V]], on=["site", "run", "issue"]
        )
        m, p = scope_rows(
            mrg,
            [
                ("devA train-airports v800 all-year (folds 2025-26)", lambda d: d.month > 0, "v800", "y"),
                ("devA train-airports v1500 all-year (folds 2025-26)", lambda d: d.month > 0, "v1500", "y"),
            ],
            ["C", "P", "L1", "L1post"],
            [("L1post", "L1")],
            block_days,
            nb,
            {
                **tagbase,
                "set": "devA-variant",
                "night": "N1",
                "issue": "morning",
                "experiment": "refit-after-48r1",
            },
        )
        exps += m + p  # the refit rule (refit_rule) is applied to experiments.csv once it is written
    # variant: GEFS-only configuration with LEVT and LEPP (scored on the same cases)
    use_g = cases[cases.ok & cases[fp.CORE_GEFS].notna().all(axis=1)]
    pg, _ = run_set(use_g, foldsA, ["L1-gefs"], 1, ("morning",), list(fog.SITES_GEFS), lvp=False)
    pg = pg.rename(columns={f"L1-gefs_{e}": f"L1-gefs10_{e}" for e in fog.EVENTS_V})
    mrg = pm.merge(
        pg[["site", "run", "issue"] + [f"L1-gefs10_{e}" for e in fog.EVENTS_V]], on=["site", "run", "issue"]
    )
    m, p = scope_rows(
        mrg,
        [("devA train-airports v800 Oct-Mar", octmar, "v800", "y")],
        ["C", "P", "L1-gefs", "L1-gefs10"],
        [("L1-gefs10", "L1-gefs")],
        block_days,
        nb,
        {
            **tagbase,
            "set": "devA-variant",
            "night": "N1",
            "issue": "morning",
            "experiment": "gefs-only-10-airports",
        },
    )
    exps += m + p

    # ---------------- devB: LEMD / LEMG on the open seasons
    foldsB = fp.make_folds("devB")
    predB, infosB = run_set(
        use_ifs, foldsB, levelsA, 1, ("morning", "evening"), list(fog.SITES_IFS), lvp=True
    )
    fog.assert_closed(predB, final=False)
    predB.to_parquet(OUT / "dev_predictions_devB.parquet", index=False)
    _seal(OUT / "dev_predictions_devB.parquet")
    for issue in ("morning", "evening"):
        pb = predB[predB.issue == issue]
        sys_i = (
            (["C", "P", "L0_pool", "L0_gefs"] + levelsA)
            if issue == "morning"
            else ["C", "P", "P+", "L1", "L1+obs"]
        )
        scopes = [
            ("devB LEMD lvp Oct-Mar", lambda d: (d.site == "LEMD") & octmar(d), "lvp", "y"),
            ("devB LEMD v1500 Oct-Mar", lambda d: (d.site == "LEMD") & octmar(d), "v1500", "y"),
            ("devB LEMG lvp all-year", lambda d: d.site == "LEMG", "lvp", "y"),
            ("devB LEMG v1500 all-year", lambda d: d.site == "LEMG", "v1500", "y"),
        ]
        m, p = scope_rows(
            pb,
            scopes,
            sys_i,
            SECONDARY_PAIRS,
            block_days,
            nb,
            {**tagbase, "set": "devB", "night": "N1", "issue": issue},
        )
        mets += m
        prs += p

    # ---------------- sensitivity: 28-day blocks for the headline scopes (reported, never used to choose)
    pmA, pmB = predA[predA.issue == "morning"], predB[predB.issue == "morning"]
    for pred_s, sc, sysx in (
        (pmA, ("devA train-airports v800 Oct-Mar", octmar, "v800", "y"), ["C", "P", "L1"]),
        (
            pmB,
            ("devB LEMD lvp Oct-Mar", lambda d: (d.site == "LEMD") & octmar(d), "lvp", "y"),
            ["C", "P", "L1"],
        ),
    ):
        m, p = scope_rows(
            pred_s,
            [sc],
            sysx,
            [],
            SENS_BLOCK_DAYS,
            nb,
            {
                **tagbase,
                "set": "sensitivity",
                "night": "N1",
                "issue": "morning",
                "experiment": f"sensitivity-{SENS_BLOCK_DAYS}d",
            },
        )
        exps += m + p

    # ---------------- exploration (training airports, devA; Francisco's instruction of 2026-12-01)
    predX, vl_x, exp_x, explored = explore(use_ifs, foldsA, predA, infosA, block_days, nb, tagbase)
    exps += exp_x
    fog.assert_closed(predX, final=False)
    predX.to_parquet(OUT / "dev_predictions_devA.parquet", index=False)
    _seal(OUT / "dev_predictions_devA.parquet")

    # ---------------- outputs
    met = pd.DataFrame(mets)
    par = pd.DataFrame(prs)
    from awr.postprocess.evaluation import bh_qvalues

    if len(par):
        par["q_bh"] = np.nan
        sec = par["reportable"] & ~(par["b"].isin(["C", "P"]) & (par["a"] == "L1"))
        par.loc[sec, "q_bh"] = bh_qvalues(par.loc[sec, "dm_p"].to_numpy())
        # the effective Benjamini-Hochberg family (declared pairs and the automatic pairs against C and P)
        par.loc[sec].reindex(columns=BH_ID + ["dm_p", "q_bh"]).to_csv(OUT / "dev_bh_family.csv", index=False)
    _seal(OUT / "dev_bh_family.csv")
    met.to_csv(OUT / "dev_metrics.csv", index=False)
    par.to_csv(OUT / "dev_paired.csv", index=False)
    _seal(OUT / "dev_metrics.csv")
    _seal(OUT / "dev_paired.csv")
    vl = honest_val_losses(infosA)
    vl = pd.concat([vl, vl_x], ignore_index=True)
    vl.to_csv(OUT / "dev_validation_losses.csv", index=False)
    _seal(OUT / "dev_validation_losses.csv")
    cand_all = list(dict.fromkeys(CANDIDATES + explored))
    delivered, mean_vl, common_folds, l4_method = select_delivered(
        pd.read_csv(OUT / "dev_validation_losses.csv"), cand_all
    )  # from the written file: --freeze recomputes it the same way
    v800 = [
        r for r in mets if r.get("scope") == "devA train-airports v800 Oct-Mar" and r.get("night") == "N1"
    ]
    vtab = variant_table(vl, [r for r in exp_x if "system" in r] + v800, common_folds, eligible=mean_vl.index)
    vtab.to_csv(OUT / "dev_explore.csv", index=False)
    _seal(OUT / "dev_explore.csv")
    n_tried = int(vtab.system.nunique() + len(set(ALL_LEVELS) - set(vtab.system)))
    params = [
        {
            "set": "devA",
            "fold": i["fold"],
            **{f"params_{k}": json.dumps(v, default=str) for k, v in i["params"].items()},
            "weights_L4w": json.dumps(i["weights"].get("L4w")),
        }
        for i in infosA
    ]
    pd.DataFrame(params).to_csv(OUT / "dev_hyperparameters.csv", index=False)
    _seal(OUT / "dev_hyperparameters.csv")
    # experiments.csv: every variant and its development score
    ex = pd.DataFrame(exps)
    if len(ex) and "a" in ex:
        pair = ex["system"].isna() & ex["a"].notna()
        ex.loc[pair, "system"] = ex.loc[pair, "a"] + " - " + ex.loc[pair, "b"]
        ex["row"] = np.where(pair, "paired difference", "score")
    allexp = pd.concat([met.assign(experiment="protocol", row="score"), ex], ignore_index=True)
    allexp.to_csv(OUT / "experiments.csv", index=False)
    _seal(OUT / "experiments.csv")
    refit_variant = refit_rule(pd.read_csv(OUT / "experiments.csv", low_memory=False))
    choices = {
        "protocol": "phase3-protocol-v1",
        "protocol_sha256": protocol_hash(),
        "code_sha256": code_hashes(),
        "made_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "delivered_level": delivered,
        "delivered_rule": (
            "lowest mean validation log-score (V1500+V800+V550) over the devA folds where every "
            "candidate has a validation score; L4w scored with the previous fold's weights"
        ),
        "candidates": cand_all,
        "validation_means": {k: float(v) for k, v in mean_vl.items()},
        "validation_folds": list(common_folds),
        "n_candidates": int(len(mean_vl)),
        "n_systems_tried": n_tried,
        "l4_method": l4_method,
        "block_days": block_days,
        "block_autocorr_lag14": ac,
        "refit_variant": refit_variant,
        "primary": PRIMARY,
    }
    DEV_CHOICES.write_text(json.dumps(choices, indent=1, default=float))
    _seal(DEV_CHOICES)
    md = [
        "# Phase 3 development tables (generated by scripts/phase3_fog.py; DEVELOPMENT ONLY)",
        "",
        "devA = walk-forward folds 2022-26 scored at the six training airports; devB = LEMD/LEMG on the open",
        "seasons 2020-22, cross-season (not walk-forward). The test labels of LEMD/LEMG are closed.",
        "",
    ]
    for sc in (
        "devA train-airports v800 Oct-Mar",
        "devA train-airports v1500 Oct-Mar",
        "devA train-airports v550 Oct-Mar",
        "devB LEMD lvp Oct-Mar",
        "devB LEMG lvp all-year",
        "devB LEMD v1500 Oct-Mar",
    ):
        md += [ladder_md(met, sc), ""]
    md += [
        ladder_md(met, "devA train-airports v800 Oct-Mar", issue="evening"),
        "",
        ladder_md(met, "devA train-airports v800 Oct-Mar", night="N2"),
        "",
        "Secondary pairs, devA V800 Oct-Mar, morning:",
        "",
        pairs_md(
            par,
            "devA train-airports v800 Oct-Mar",
            [
                ("L1", "C"),
                ("L1", "P"),
                ("L1", "L1-local"),
                ("L2", "L1c"),
                ("L3", "L1c"),
                ("L4w", "L1c"),
                ("L4m", "L1c"),
                ("L1c", "L1"),
                ("L1-ifs", "L1-gefs"),
                ("L1", "L0_pool"),
            ],
        ),
        "",
        "Q3, devA V800 Oct-Mar, evening issue:",
        "",
        pairs_md(par, "devA train-airports v800 Oct-Mar", [("L1+obs", "P+"), ("P+", "P")], "evening"),
        "",
        "devB LEMD approximate LVP, Oct-Mar, morning:",
        "",
        pairs_md(
            par,
            "devB LEMD lvp Oct-Mar",
            [("L1", "C"), ("L1", "P"), ("L1", "L1-local"), ("L2", "L1c"), ("L3", "L1c"), ("L1c", "L1")],
        ),
        "",
        f"Validation choice: delivered level **{delivered}** among {len(mean_vl)} candidates "
        f"({n_tried} systems tried in development; mean validation log-score over the folds "
        f"{', '.join(common_folds)}, best five: "
        + ", ".join(f"{k} {v:.4f}" for k, v in list(mean_vl.items())[:5])
        + f"); L4 method {l4_method}; bootstrap blocks {block_days} d "
        f"(lag-14 autocorrelation {ac:.3f}); refit variant {refit_variant}.",
        "",
    ]
    if len(ex):
        md += [
            "Canaries and variants (devA, N1 morning):",
            "",
            "| experiment | scope | system | BSS vs C [95 %] |",
            "|---|---|---|---|",
        ]
        for _, r in ex[(ex["row"] == "score") & (ex.get("set") != "devA-explore")].iterrows():
            md.append(
                f"| {r.experiment} | {r.scope} | {r.system} | "
                f"{_f(r.bss_C)} [{_f(r.bss_C_lo)}, {_f(r.bss_C_hi)}] |"
            )
    md += [
        "",
        f"Exploration (devA, training airports; {n_tried} systems tried, sorted by mean validation "
        "log-score; devA test score V800 Oct-Mar, morning, BSS vs C [95 %]):",
        "",
        "| system | description | folds | mean val. log-score | devA BSS vs C |",
        "|---|---|---|---|---|",
    ]
    for _, r in vtab.iterrows():
        md.append(
            f"| {r.system} | {r.description} | {r.n_folds} | {r.mean_val_logscore:.4f} | "
            f"{_f(r.get('devA_v800_bss_C'))} [{_f(r.get('devA_v800_bss_C_lo'))}, "
            f"{_f(r.get('devA_v800_bss_C_hi'))}] |"
        )
    (OUT / "dev_tables.md").write_text("\n".join(md) + "\n")
    _seal(OUT / "dev_tables.md")
    (OUT / "dev_run_manifest.json").write_text(
        json.dumps(run_manifest("dev", {"inputs": input_manifest(sites), "folds": PROVENANCE}), indent=1)
    )
    _seal(OUT / "dev_run_manifest.json")
    write_seal()
    log(
        f"delivered level (validation): {delivered}; L4 method {l4_method}; "
        f"blocks {block_days} d; refit {refit_variant}"
    )
    log("done")


# --------------------------------------------------------------------------- final
def final(args) -> None:
    if getattr(args, "n_boot", None) not in (None, N_BOOT_FINAL):
        sys.exit(f"refusing to run --final: the bootstrap is fixed at {N_BOOT_FINAL} draws at G4")
    ch = validate_frozen()  # inside final: it cannot be skipped by calling final directly
    OUT.mkdir(parents=True, exist_ok=True)
    auth = open_test(recover=bool(getattr(args, "recover", False)))  # recorded before the first read
    sites = list(fog.SITES_IFS)
    cases, nights = fp.build_case_table(final=True, sites=sites, log=log, auth=auth)
    use = fp.usable(cases)
    block_days, nb = int(ch["block_days"]), N_BOOT_FINAL
    folds = fp.make_folds("final")
    fallback = []  # folds without any training season after IFS 48r1 keep every season (declared)
    if ch.get("refit_variant") == "post48r1":
        fallback = [f.name for f in folds if not any(s >= POST48R1_FROM for s in f.train)]
        folds = [
            fp.Fold(
                f.name,
                f.kind,
                tuple(s for s in f.train if s >= POST48R1_FROM) or f.train,
                f.val,
                f.test,
                f.score_sites,
            )
            for f in folds
        ]
    pred, infos = run_set(use, folds, ALL_LEVELS, 1, ("morning", "evening"), sites, lvp=True)
    for info, f in zip(infos, folds):
        info["val_y"] = use[(use.night_k == 1) & (use.issue == "morning") & use.season.isin(f.val)]
    dl = ch["delivered_level"]
    pred = delivered_columns(use, folds, pred, infos, dl, sites, lvp=True)
    pred2, _ = run_set(use, folds, N2_LEVELS, 2, ("morning",), sites, lvp=True)
    pred.to_parquet(OUT / "predictions.parquet", index=False)
    pred2.to_parquet(OUT / "predictions_N2.parquet", index=False)
    systems = ["C", "P", "L0_pool", "L0_gefs"] + ALL_LEVELS
    pm, pe = pred[pred.issue == "morning"], pred[pred.issue == "evening"]
    md = lambda d: (d.site == "LEMD") & octmar(d)  # noqa: E731
    mg = lambda d: d.site == "LEMG"  # noqa: E731
    tr = lambda d: d.site.isin(fog.TRAIN_IFS)  # noqa: E731
    primary_scope = ("PRIMARY LEMD lvp N1 morning Oct-Mar", md, "lvp", "y")
    scopes = [
        primary_scope,
        ("LEMD lvp Oct-Mar two-reports", md, "lvp", "y2"),
        ("LEMD lvp Oct-Mar onset", lambda d: md(d) & (d.prev_lvp == 0), "lvp", "y"),
        ("LEMG lvp all-year", mg, "lvp", "y"),
    ]
    for e in fog.EVENTS_V:
        scopes += [
            (f"LEMD {e} Oct-Mar", md, e, "y"),
            (f"LEMG {e} all-year", mg, e, "y"),
            (f"train-airports {e} Oct-Mar (labels seen in development)", lambda d: tr(d) & octmar(d), e, "y"),
        ]
    mets, prs = scope_rows(
        pm,
        scopes,
        systems,
        SECONDARY_PAIRS,
        block_days,
        nb,
        {"mode": "final", "night": "N1", "issue": "morning"},
    )
    if dl not in systems:  # the delivered system, scored on its own (it never changes the primary's cases)
        m, p = scope_rows(
            pm,
            [primary_scope, ("LEMG lvp all-year", mg, "lvp", "y")]
            + [
                (
                    f"train-airports {e} Oct-Mar (labels seen in development)",
                    lambda d: tr(d) & octmar(d),
                    e,
                    "y",
                )
                for e in fog.EVENTS_V
            ],
            ["C", "P", dl],
            [(dl, "C"), (dl, "P")],
            block_days,
            nb,
            {"mode": "final", "night": "N1", "issue": "morning", "experiment": "delivered"},
        )
        mets += m
        prs += p
    m, p = scope_rows(
        pe,
        [("LEMD lvp Oct-Mar", md, "lvp", "y"), ("LEMG lvp all-year", mg, "lvp", "y")],
        ["C", "P", "P+", "L1", "L1+obs"],
        [("L1+obs", "P+")],
        block_days,
        nb,
        {"mode": "final", "night": "N1", "issue": "evening"},
    )
    mets += m
    prs += p
    m, p = scope_rows(
        pred2,
        [("LEMD lvp Oct-Mar", md, "lvp", "y"), ("LEMG lvp all-year", mg, "lvp", "y")],
        ["C", "P", "C+", "L1", "L0_pool"],
        [],
        block_days,
        nb,
        {"mode": "final", "night": "N2", "issue": "morning"},
    )
    mets += m
    prs += p
    met, par = pd.DataFrame(mets), pd.DataFrame(prs)
    from awr.postprocess.evaluation import bh_qvalues, corp_reliability
    from awr.verify import economic_value

    # the primary cases: exactly the rows the primary Brier scores use (every system, C, P and the
    # truth finite); the AUC difference, the 28-day sensitivity and the curves use the same rows
    prim_rows = fp.scored_rows(pm[md(pm)], "lvp", systems, "y")
    m, p = scope_rows(
        prim_rows,
        [(primary_scope[0], lambda d: pd.Series(True, index=d.index), "lvp", "y")],
        ["C", "P", "L1"],
        [],
        SENS_BLOCK_DAYS,
        nb,
        {"mode": "final", "night": "N1", "issue": "morning", "experiment": f"sensitivity-{SENS_BLOCK_DAYS}d"},
    )
    met = pd.concat([met, pd.DataFrame(m)], ignore_index=True)
    par = pd.concat([par, pd.DataFrame(p)], ignore_index=True)
    for col in BH_ID + ["reportable", "dm_p", "dbs", "dbs_lo", "dbs_hi", "system", "n"]:
        for frame in (met, par):
            if col not in frame:
                frame[col] = np.nan
    pmain, main = par["experiment"].isna(), met["experiment"].isna()
    prim = (par.scope == primary_scope[0]) & (par.a == "L1") & par.b.isin(["C", "P"]) & pmain
    par["q_bh"] = np.nan
    sec = (
        par.reportable.fillna(False).astype(bool)
        & ~prim
        & ~par["experiment"].astype(str).str.startswith("sensitivity")
    )
    if sec.any():
        par.loc[sec, "q_bh"] = bh_qvalues(par.loc[sec, "dm_p"].to_numpy())
    par.loc[sec].reindex(columns=BH_ID + ["dm_p", "q_bh"]).to_csv(OUT / "bh_family.csv", index=False)
    met.to_csv(OUT / "metrics.csv", index=False)
    par.to_csv(OUT / "paired_differences.csv", index=False)
    # primary verdict: n/r first (no case, < 20 event nights or < 30 blocks), then the others
    pr = met[(met.scope == primary_scope[0]) & main].set_index("system")
    dC, dP = par[prim & (par.b == "C")], par[prim & (par.b == "P")]
    complete = len(prim_rows) > 0 and {"C", "P", "L1"} <= set(pr.index) and len(dC) and len(dP)
    aucC = aucP = [np.nan, np.nan, np.nan]
    best_ref, bss_best = None, np.nan
    if not complete:
        verdict = f"not reportable (n/r): {len(prim_rows)} primary cases"
    else:
        dC, dP = dC.iloc[0], dP.iloc[0]
        best_ref = "C" if pr.loc["C", "bs"] <= pr.loc["P", "bs"] else "P"
        bss_best = 1 - pr.loc["L1", "bs"] / pr.loc[best_ref, "bs"]
        aucC = auc_diff(prim_rows, "L1", "C", "lvp", block_days, nb)
        aucP = auc_diff(prim_rows, "L1", "P", "lvp", block_days, nb)
        brier_both = bool(dC.dbs_hi < 0 and dP.dbs_hi < 0)
        success = bool(brier_both and bss_best >= ch["primary"]["bss_threshold"])
        partial_a = bool(dC.dbs_hi < 0 and not dP.dbs_hi < 0)
        partial_b = bool(aucC[1] > 0 and aucP[1] > 0 and not brier_both)
        if not bool(pr.loc["L1", "reportable"]):
            verdict = (
                f"not reportable (n/r): {int(pr.loc['L1', 'n_events'])} event nights, "
                f"{int(pr.loc['L1', 'n_blocks'])} blocks of {block_days} d"
            )
        elif success:
            verdict = "success"
        elif partial_a:
            verdict = "partial (a): beats C, not P"
        elif partial_b:
            verdict = "partial (b): higher ROC area than C and P, no Brier improvement over both"
        else:
            verdict = "not better than the references"
    # reliability, ROC/PR, economic value, by season: the primary cases
    sub = prim_rows
    rel, rp, ev, bys = [], [], [], []
    for s in dict.fromkeys(["C", "P", "L0_pool", "C+", "P+", "L1", "L1c", "L2", "L3", ch["delivered_level"]]):
        c = f"{s}_lvp"
        if sub.empty or c not in sub or sub[c].isna().any():
            continue
        p, o = sub[c].to_numpy(float), sub["y_lvp"].to_numpy(float)
        rel.append(corp_reliability(p, o).assign(system=s))
        rp.append(fog.roc_curve(p, o).assign(system=s, curve="roc"))
        rp.append(fog.pr_curve(p, o).assign(system=s, curve="pr"))
        ev.append(economic_value(p, o, np.round(np.linspace(0.01, 0.5, 50), 3)).assign(system=s))
        for season, g in sub.groupby("season"):
            oo = g["y_lvp"].to_numpy(float)
            bys.append(
                {
                    "system": s,
                    "season": int(season),
                    "n": len(g),
                    "n_events": int(oo.sum()),
                    "bs": float(np.mean((g[c] - oo) ** 2)),
                }
            )
    for frames, name in ((rel, "reliability.csv"), (rp, "roc_pr.csv"), (ev, "economic_value.csv")):
        (pd.concat(frames) if frames else pd.DataFrame()).to_csv(OUT / name, index=False)
    bys = pd.DataFrame(bys, columns=["system", "season", "n", "n_events", "bs"])
    bys.to_csv(OUT / "by_season.csv", index=False)
    met[met.scope.astype(str).str.contains("onset")].to_csv(OUT / "onset.csv", index=False)
    wins = bys.pivot(index="season", columns="system", values="bs")

    def _pr(sysname, col, cast=float):
        return cast(pr.loc[sysname, col]) if sysname in pr.index else None

    summary = {
        "protocol_sha256": protocol_hash(),
        "code_sha256": code_hashes(),
        "frozen_choices": ch,
        "n_boot": nb,
        "verdict": verdict,
        "primary": {
            "n": len(prim_rows),
            "n_events": int(prim_rows["y_lvp"].sum()) if len(prim_rows) else 0,
            "bs_L1": _pr("L1", "bs"),
            "bs_C": _pr("C", "bs"),
            "bs_P": _pr("P", "bs"),
            "dbs_L1_C": [dC.dbs, dC.dbs_lo, dC.dbs_hi] if complete else None,
            "dbs_L1_P": [dP.dbs, dP.dbs_lo, dP.dbs_hi] if complete else None,
            "bss_vs_best_ref": bss_best,
            "best_ref": best_ref,
            "seasons_L1_beats_C": int((wins["L1"] < wins["C"]).sum()) if {"L1", "C"} <= set(wins) else None,
            "seasons_L1_beats_P": int((wins["L1"] < wins["P"]).sum()) if {"L1", "P"} <= set(wins) else None,
            "seasons": int(len(wins)),
            "reportable": bool(_pr("L1", "reportable", bool)) if complete else False,
            "n_blocks": _pr("L1", "n_blocks", int),
            "block_days": block_days,
            "auc_L1_minus_C": aucC,
            "auc_L1_minus_P": aucP,
        },
        "refit_fallback_folds": fallback,
    }
    sens = par[
        (par.scope == primary_scope[0])
        & (par.experiment == f"sensitivity-{SENS_BLOCK_DAYS}d")
        & (par.a == "L1")
        & par.b.isin(["C", "P"])
    ]
    summary["sensitivity_28d_blocks"] = {f"L1-{r.b}": [r.dbs, r.dbs_lo, r.dbs_hi] for r in sens.itertuples()}
    dsel = met[
        (met.scope == primary_scope[0])
        & (met.system == dl)
        & (met.experiment.eq("delivered") | met.experiment.isna())
    ]
    if len(dsel):
        r = dsel.iloc[-1]
        summary["delivered"] = {
            "system": dl,
            "n": int(r.n),
            "n_events": int(r.n_events),
            "bs": float(r.bs),
            "bss_C": [r.bss_C, r.bss_C_lo, r.bss_C_hi],
            "bss_P": [r.get("bss_P"), r.get("bss_P_lo"), r.get("bss_P_hi")],
        }
    (OUT / "summary.json").write_text(json.dumps(summary, indent=1, default=float))
    (OUT / "run_manifest.json").write_text(
        json.dumps(
            run_manifest(
                "final", {"inputs": input_manifest(sites, final=True, auth=auth), "folds": PROVENANCE}
            ),
            indent=1,
        )
    )
    lines = [
        "# Phase 3 tables (generated by scripts/phase3_fog.py --final)",
        "",
        f"Verdict on the primary result: **{verdict}**",
        "",
        "| system | n | events | BS | BSS vs C [95 %] | BSS vs P [95 %] | AUC | PR area |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for s, r in pr.iterrows():
        lines.append(
            f"| {s} | {r.n} | {r.n_events} | {r.bs:.4f} | "
            f"{r.bss_C:.3f} [{r.bss_C_lo:.3f}, {r.bss_C_hi:.3f}] | "
            f"{r.get('bss_P', np.nan):.3f} "
            f"[{r.get('bss_P_lo', np.nan):.3f}, {r.get('bss_P_hi', np.nan):.3f}] | "
            f"{r.auc:.3f} | {r.pr_auc:.3f} |"
        )
    (OUT / "readme_tables.md").write_text("\n".join(lines) + "\n")
    log(f"final verdict: {verdict}")


def freeze(reason: str | None = None) -> None:
    """Freeze the development choices (after G1-G3). Refused once G4 has started
    (``test_opened.json`` exists); unless every development result is unchanged since it was
    written (its seal); unless the evidence was produced by the current code and protocol; and
    unless the choices follow from the evidence by their declared rules. Never overwrites
    silently: a second freeze needs ``--refreeze REASON`` (at least 10 non-blank characters);
    every freeze is appended to ``OUT/freeze_log.jsonl``."""
    if OPENED.exists():
        sys.exit("refusing to freeze: G4 has started (test_opened.json exists); the freeze is final")
    reason = None if reason is None else str(reason).strip()
    if FROZEN.exists() and (not reason or len(reason) < MIN_REASON):
        sys.exit(
            f"refusing to freeze: {FROZEN} exists; a refreeze needs --refreeze REASON "
            f"(at least {MIN_REASON} non-blank characters; it is logged)"
        )
    evidence = check_seal()
    ch = json.loads(DEV_CHOICES.read_text())
    seal = json.loads((OUT / SEAL).read_text())
    if (
        ch.get("code_sha256") != code_hashes()
        or ch.get("protocol_sha256") != protocol_hash()
        or seal.get("code_sha256") != code_hashes()
        or seal.get("protocol_sha256") != protocol_hash()
    ):
        sys.exit("refusing to freeze: code or protocol changed since the development run; rerun it first")
    man = json.loads((OUT / "dev_run_manifest.json").read_text())
    if man.get("code_sha256") != ch["code_sha256"]:
        sys.exit("refusing to freeze: dev_run_manifest.json and dev_choices.json come from different code")
    rules = check_choice_rules(ch)
    if rules:
        sys.exit(f"refusing to freeze: the choices do not follow from the evidence by their rules: {rules}")
    ch["evidence_sha256"] = evidence
    ch["environment"] = environment()
    ch["frozen_utc"] = datetime.now(UTC).isoformat(timespec="seconds")
    previous = sha256(FROZEN) if FROZEN.exists() else None
    FROZEN.write_text(json.dumps(ch, indent=1))
    with open(OUT / "freeze_log.jsonl", "a") as fh:
        fh.write(
            json.dumps(
                {
                    "frozen_utc": ch["frozen_utc"],
                    "sha256": sha256(FROZEN),
                    "replaces": previous,
                    "reason": reason or "first freeze",
                }
            )
            + "\n"
        )
    print(f"frozen -> {FROZEN} (protocol sha256 {ch['protocol_sha256'][:12]})")


def partition(custody: str | None = None) -> None:
    """Split the LEMD/LEMG METAR files into open and closed partitions (before development); a
    repeat needs ``--repartition REASON`` (custody log)."""
    for s in fog.TARGETS:
        r = fog.partition_metar(s, DATA_DIR, custody=custody)
        print(f"{s}: open {r['open']['rows']} rows, closed {r['closed']['rows']} rows")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group()
    g.add_argument(
        "--final", action="store_true", help="G4: open the test labels (needs frozen_choices.json)"
    )
    g.add_argument("--freeze", action="store_true", help="copy dev_choices.json to frozen_choices.json")
    g.add_argument(
        "--refreeze", metavar="REASON", help="freeze again, replacing frozen_choices.json (logged)"
    )
    g.add_argument("--partition", action="store_true", help="split the LEMD/LEMG METAR files at 2022-07-01")
    g.add_argument("--repartition", metavar="REASON", help="repeat the split (custody reason, logged)")
    ap.add_argument("--n-boot", type=int, default=None, help="development only (G4 uses 1000)")
    ap.add_argument(
        "--recover", action="store_true", help="--final: resume an interrupted G4 of the same freeze"
    )
    ap.add_argument(
        "--quick", action="store_true", help="development smoke run (first fold, small grids, fewer levels)"
    )
    args = ap.parse_args(argv)
    if args.final:
        final(args)  # validates the freeze first: nothing is built or read before the checks pass
    elif args.freeze or args.refreeze:
        freeze(args.refreeze)
    elif args.partition or args.repartition:
        partition(args.repartition)
    else:
        development(args)


if __name__ == "__main__":
    main()

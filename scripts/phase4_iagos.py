"""Phase 4.1: European proxy verification of the frozen icing models with IAGOS profiles (``v0.4.1``).

One stage per invocation (the options are mutually exclusive):

    ~/.venvs/awr/bin/python scripts/phase4_iagos.py --build            # L2 files -> geometry (no T, no humidity)
    ~/.venvs/awr/bin/python scripts/phase4_iagos.py --inventory-files  # downloads x year x arrival (metadata only)
    ~/.venvs/awr/bin/python scripts/phase4_iagos.py --features         # GEFS features of the cases (no truth)
    ~/.venvs/awr/bin/python scripts/phase4_iagos.py --reproduce        # frozen L1 / L2 refit on US PIREPs, checked
    ~/.venvs/awr/bin/python scripts/phase4_iagos.py --custody-reserved # reserved L2 files -> custody (+ manifest)
    ~/.venvs/awr/bin/python scripts/phase4_iagos.py --build-dev-truth  # humidity of the development flights only
    ~/.venvs/awr/bin/python scripts/phase4_iagos.py --freeze           # T4: frozen_iagos_protocol.json (+ pins)
    ~/.venvs/awr/bin/python scripts/phase4_iagos.py --develop-prepare  # development frame (dev flights only)
    ~/.venvs/awr/bin/python scripts/phase4_iagos.py --develop-run DIR  # selection + learning curve (Kaggle)
    ~/.venvs/awr/bin/python scripts/phase4_iagos.py --pin-development  # hashes of the development outputs
    ~/.venvs/awr/bin/python scripts/phase4_iagos.py --dry-run          # the --final path on synthetic data only
    ~/.venvs/awr/bin/python scripts/phase4_iagos.py --era5-snapshot    # pin the ERA5 reference A before --final
    ~/.venvs/awr/bin/python scripts/phase4_iagos.py --final            # verify every pin, reserve, open once

**Physical separation.** A flight is a *development flight* when the whole, unfiltered time vector of its file
ends before 2024-08-29 (the test boundary 2024-09-01 minus the 3-day embargo); ambiguous or undated flights
are reserved.  ``--custody-reserved`` moves every L2 file of the reserved flights out of the raw tree into a
custody folder (0700, files 000) and hashes them there.  ``--build-dev-truth`` reads the humidity of the
development flights into ``truth_dev.parquet``; no other stage before ``--final`` reads any humidity, and
``awr.icing_iagos.read_l2(truth=True)`` refuses without an access object.  ``--final`` first checks the code
and library pins with the standard library only, then reads every artifact it consumes once into memory,
hashes those bytes (including every reserved L2 file, against the custody manifest), and stops on any
mismatch; only then :func:`reserve` creates ``test_opened.json`` atomically (``O_CREAT | O_EXCL``) and grants
the access to the reserved bytes, which are deserialized from memory, never reopened.
Figures: ``scripts/phase4_iagos_figures.py`` (outside the hashed code).
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import io
import json
import logging
import os
import platform
import resource
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
    os.environ.setdefault(_v, "1")

REPO = Path(__file__).resolve().parent.parent


def _static_gate(frozen: Path, repo: Path = REPO) -> None:
    """Before anything heavy is imported (standard library only): the code files and the installed library
    versions must be the ones pinned by the freeze.  Runs first in ``--final``."""
    import importlib.metadata as md

    if not frozen.is_file():
        raise SystemExit("no frozen protocol: --final refused")
    pins = json.loads(frozen.read_bytes()).get("pins") or {}
    if not pins:
        raise SystemExit("the frozen protocol has no pins: --final refused")
    bad = [rel for rel, h in pins["code"].items()
           if not (repo / rel).is_file() or hashlib.sha256((repo / rel).read_bytes()).hexdigest() != h]
    for k, v in pins["environment"]["libraries"].items():
        if k == "python":
            if platform.python_version() != v:
                bad.append("python")
            continue
        try:
            now = md.version(k)
        except md.PackageNotFoundError:
            now = None
        if now != v:
            bad.append(f"library {k}")
    if bad:
        raise SystemExit(f"--final refused before importing the analysis code: {sorted(bad)}")


if __name__ == "__main__" and "--final" in sys.argv[1:]:
    _static_gate(REPO / "results" / "phase4" / "iagos" / "frozen_iagos_protocol.json")

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

sys.path.insert(0, str(REPO))

import awr.icing as I  # noqa: E402
import awr.icing_iagos as E  # noqa: E402
from awr.config import DATA_DIR  # noqa: E402

RES = REPO / "results" / "phase4" / "iagos"
IMG = REPO / "docs" / "img"
WORK = DATA_DIR / "phase4_iagos"
RAW = DATA_DIR / "iagos_raw"
GEFS_DIR = DATA_DIR / "upper" / "icing_iagos"
ERA5_DIR = DATA_DIR / "era5_iagos"
DEV_DIR = WORK / "dev"
FROZEN = RES / "frozen_iagos_protocol.json"
FROZEN_V1 = RES / "frozen_iagos_protocol_v1.json"
OPENED = RES / "test_opened.json"
ERA5_SNAPSHOT = RES / "era5_snapshot.json"
DEV_PINS = RES / "development_pins.json"
RESERVED_DIR = DATA_DIR / "iagos_reserved_custody"  # L2 files of the reserved flights (folder 0700, files 000)
_VAULT: dict = {}  # --final: every consumed artifact, read once and hash-checked ({Path: bytes})
_RESERVED_PATHS: list = []  # --final: custody paths of the reserved L2 files whose bytes are in _VAULT
CODE_FILES = [REPO / "awr" / "icing_iagos.py", Path(__file__).resolve()]
ERA5_CODE = REPO / "awr" / "sources" / "era5_points.py"
# phase-4 code that must be byte-identical to v0.4.0 for the reproduction (reconcile_v040); the pins of the
# freeze cover the whole import closure (dep_files), shared files included
PHASE4_FILES = [REPO / p for p in ("awr/icing.py", "awr/physics/icing.py", "awr/physics/thermo.py",
                                    "awr/postprocess/logistic.py", "awr/postprocess/drn.py", "awr/verify.py",
                                    "awr/upper/points.py", "awr/upper/gefs.py", "awr/config.py",
                                    "scripts/phase4_icing.py")]
PINNED_WORK = ("flights.parquet", "all_files.parquet", "geometry_samples.parquet", "layers.parquet",
               "features.parquet", "c_us.parquet", "frozen_models.pkl", "pirep_history.parquet",
               "us_test_X.parquet", "truth_dev.parquet", "reserved_flights.json", "dev_truth_manifest.json",
               "reserved_manifest.json")
PINNED_RES = ("reproduction.json", "reconciliation_v040.json", "input_manifest.json", "inventory.csv",
              "inventory_files.csv")
P4_RES = REPO / "results" / "phase4"
FROZEN_P4 = P4_RES / "frozen_choices_recheck.json"

log = logging.getLogger("phase4_iagos")


def setup_logging():
    (DATA_DIR / "logs").mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    log.setLevel(logging.INFO)
    for h in (logging.FileHandler(DATA_DIR / "logs" / "phase4_iagos.log"), logging.StreamHandler(sys.stdout)):
        h.setFormatter(fmt)
        log.addHandler(h)


def rss_gb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e9


def sha(path: Path, n: int = 16) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:n]


def dep_files() -> list[Path]:
    """Every repository module the analysis imports (awr/ and scripts/phase4_icing.py), found by importing
    them: the transitive dependencies hashed at the freeze and checked by --final."""
    import importlib

    sys.path.insert(0, str(REPO / "scripts"))
    for m in ("awr.sources.era5_points", "awr.postprocess.drn", "awr.verify", "phase4_icing"):
        importlib.import_module(m)
    own = {p.resolve() for p in [*CODE_FILES, ERA5_CODE]}
    out = set()
    for m in list(sys.modules.values()):
        f = getattr(m, "__file__", None)
        if not f:
            continue
        f = Path(f).resolve()
        if f in own:
            continue
        if f.is_relative_to(REPO / "awr") or f == (REPO / "scripts" / "phase4_icing.py").resolve():
            out.add(f)
    return sorted(out)


def libs() -> dict:
    """Versions from the installed distributions (no import): the environment pinned at the freeze."""
    import importlib.metadata as md

    out = {"python": platform.python_version()}
    for k in ("numpy", "pandas", "scikit-learn", "scipy", "torch", "h5py", "pyarrow"):
        try:
            out[k] = md.version(k)
        except md.PackageNotFoundError:
            out[k] = None
    return out


# ======================================================================== protocol constants (T4, frozen)
TOL_PRIMARY_H = 1.0  # T0: the minimum sample is met with +-1 h, so the tolerance stays at +-1 h (plan 7)
REFIT_MODE = "single"  # T0: 178 fit-eligible SAT yes before the first origin (< 200): single partition (plan 6.2)
N_BOOT = 2000
N_BOOT_STRATA = 1000
L2_GRID = (1e-4, 1e-3, 1e-2, 1e-1, 1.0)  # phase-4 grids (scripts/phase4_icing.py), fixed before any cross
GBM_GRID = [{"max_depth": d, "min_samples_leaf": m} for d in (2, 3) for m in (20, 50)]
NET_GRID = [(16,), (32, 16)]
GBM_BACKEND = "sklearn_hgb"  # the phase-4 backend (LightGBM did not import then); fixed for comparability
COMPLEXITY_MARGIN = 0.005
MIN_EVENT_TIMES, MIN_BLOCKS = 20, 30
MAIN_SYSTEMS = ["C_EU", "H", "W", "P", "L1", "L2"]
PRIMARY_PAIRS = [("L2", "C_EU"), ("L2", "P")]
CONTROL_PAIRS = [("L2", "H"), ("L2", "W")]
L1_PAIRS = [("L1", "C_EU"), ("L1", "P"), ("L1", "H"), ("L1", "W")]
TEST_BOUNDARY = E.SINGLE_SPLIT["test"][0]  # 2024-09-01
VAL_BOUNDARY = E.SINGLE_SPLIT["val"][0]  # 2024-05-01
DEV_CUT = TEST_BOUNDARY - E.EMBARGO  # 2024-08-29: a development flight has every profile sample before it
RETRO = "retrospective"  # label of C_EU and of the refit in every table
ANALYSIS_ROLE = "analysis reference (no verdict)"
DESCRIPTIVE = "descriptive (minimum sample not met)"


def frozen_settings() -> dict:
    return {
        "tolerance_h": TOL_PRIMARY_H,
        "refit_mode": REFIT_MODE,
        "truth": {"sat_hi": E.SAT_HI, "dry_lo": E.DRY_LO, "t_window_c": list(E.T_WIN), "min_valid": E.MIN_VALID,
                  "min_sat": E.MIN_SAT, "temperature": "air_temp_AC", "layer_hpa": 50},
        "boxes": E.BOXES,
        "primary": "AUC of SAT (supercooled-saturation proxy), layers 850-400 hPa in the boxes, 00 UTC GEFS, leads "
                   "24-48 h (one per layer), valid 2023-02-01..2024-12-31, +-1 h; L2 frozen (v0.4.0) vs C_EU and P; "
                   "controls L2 - H and L2 - W in SAT and SAT_dura",
        "verdict_language": "interval > 0: advantage demonstrated; crosses 0: advantage not demonstrated; < 0: worse; "
                            "only on row sets that meet the minimum sample, else descriptive; never for ERA5",
        "minimum_sample": E.MIN_RULE,
        "n_boot": N_BOOT,
        "blocks": "ISO week of the earliest issue time of each indivisible group (flight, UTC day, run)",
        "embargo_days": 3,
        "issue_delay_h": 6,
        "development_cut": str(DEV_CUT),
        "single_split": {k: [str(a), str(b)] for k, (a, b) in E.SINGLE_SPLIT.items()},
        "rolling_origins": [str(o) for o in E.ORIGINS],
        "grids": {"l2": list(L2_GRID), "gbm": GBM_GRID, "net": [list(h) for h in NET_GRID], "gbm_backend": GBM_BACKEND,
                  "combination": "phase-4 rule (nested halves by alternating init, else simple mean)",
                  "delivered": f"simplest unless a later level is >= {COMPLEXITY_MARGIN} higher in validation AUC"},
        "learning_curve": {"sizes": list(E.LC_SIZES), "reps": E.LC_REPS, "seeds": [E.LC_SEED0 + k for k in range(E.LC_REPS)],
                           "margin": E.LC_MARGIN, "decides": "network", "unit": "indivisible group",
                           "c_eu_history": "layers of the subsampled training groups only"},
        "era5": "pinned snapshot (era5_snapshot.json) with status complete / partial / n/d and coverage; no verdict",
        "fdr_q": 0.05,
    }


# =========================================================================================== build
def _blob(path) -> bytes:
    """Bytes of a file: from the verified in-memory copy when --final has loaded it (never reopened), else
    from disk."""
    p = Path(path)
    return _VAULT[p] if p in _VAULT else p.read_bytes()


def rd_parquet(path, **kw) -> pd.DataFrame:
    return pd.read_parquet(io.BytesIO(_blob(path)), **kw)


def rd_json(path):
    return json.loads(_blob(path))


def verified(path, expected: str, what: str) -> bytes:
    """Read a file once, hash those bytes, compare, return them (to deserialize from)."""
    b = Path(path).read_bytes()
    if hashlib.sha256(b).hexdigest() != expected:
        raise SystemExit(f"{what} differs from its pinned SHA-256: nothing read")
    return b


def split_flights(meta: pd.DataFrame) -> tuple[list[str], list[str]]:
    """(development, reserved) flights from the **whole, unfiltered** time vector of each flight's file:
    development only if its last sample is before :data:`DEV_CUT`; a flight without a usable time, with
    first > last, or whose name date is more than 2 days from its first sample is ambiguous -> reserved."""
    tf = pd.to_datetime(meta["time_first"], utc=True, errors="coerce")
    tl = pd.to_datetime(meta["time_last"], utc=True, errors="coerce")
    name_day = pd.to_datetime(meta["flight"].astype(str).str[:8], format="%Y%m%d", utc=True, errors="coerce")
    ok = tf.notna() & tl.notna() & (tf <= tl) & name_day.notna() & ((tf - name_day).abs() <= pd.Timedelta(days=2))
    dev = ok & (tl < DEV_CUT)
    return sorted(meta.loc[dev, "flight"]), sorted(meta.loc[~dev, "flight"])


def custody_reserved():
    """Move every L2 file of the reserved flights out of the raw tree into :data:`RESERVED_DIR` (folder 0700,
    files 000) and write the manifest (SHA-256 computed there, after the move) to
    ``WORK/reserved_manifest.json``.  The humidity is not deserialized."""
    if OPENED.exists():
        raise SystemExit("the test was opened")
    _, reserved = flight_split()
    files = rd_parquet(WORK / "all_files.parquet")
    chosen = rd_parquet(WORK / "flights.parquet", columns=["flight", "path"]).set_index("flight")["path"]
    RESERVED_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(RESERVED_DIR, 0o700)
    man = {"development_cut": str(DEV_CUT), "flights": {}}
    for f in reserved:
        entry = {"files": {}}
        for src in files.loc[files["flight"] == f, "path"]:
            src = Path(src)
            dst = RESERVED_DIR / src.relative_to(RAW)
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.chmod(dst.parent, 0o700)
            if src.exists():
                os.replace(src, dst)
            os.chmod(dst, 0o400)
            entry["files"][str(dst.relative_to(RESERVED_DIR))] = hashlib.sha256(dst.read_bytes()).hexdigest()
            os.chmod(dst, 0o000)
            if str(src) == str(chosen.get(f, "")):
                entry["chosen"] = str(dst.relative_to(RESERVED_DIR))
        man["flights"][f] = entry
    (WORK / "reserved_manifest.json").write_text(json.dumps(man, indent=1))
    left = [p for p in files["path"] if Path(p).exists() and files.set_index("path").loc[p, "flight"] in set(reserved)]
    log.info("custody: %d reserved flights, %d files moved; %d left in the raw tree", len(reserved),
             sum(len(v["files"]) for v in man["flights"].values()), len(left))


def build():
    """Pick one L2 file per flight and read position, time and pressure only (no T, no humidity, no hash of
    the file bytes); the metadata keep the extremes of each flight's whole time vector."""
    if (WORK / "reserved_manifest.json").exists():
        raise SystemExit("the reserved L2 files are in custody: --build would drop them")
    WORK.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    files = E.flight_files(RAW)
    files.to_parquet(WORK / "all_files.parquet", index=False)
    chosen = E.pick_files(files)
    geo, metas = [], []
    for p in chosen["path"]:
        s, m = E.read_l2(p, truth=False)
        geo.append(s)
        metas.append(m)
    meta = E.meta_frame(metas).merge(chosen[["flight", "dup_count"]], on="flight", how="left")
    meta.to_parquet(WORK / "flights.parquet", index=False)
    g = pd.concat(geo, ignore_index=True)
    g.to_parquet(WORK / "geometry_samples.parquet", index=False)
    layers = E.layer_geometry(g, meta)
    layers.to_parquet(WORK / "layers.parquet", index=False)
    log.info("build: %d flights, %d profile samples, %d layers (%.0f s)", len(meta), len(g), len(layers),
             time.time() - t0)


def flight_split() -> tuple[list[str], list[str]]:
    return split_flights(rd_parquet(WORK / "flights.parquet", columns=["flight", "time_first", "time_last"]))


def read_truth(blobs: dict, access) -> pd.DataFrame:
    """Humidity / temperature samples from L2 bytes already read and hash-checked by the caller
    (``{path: bytes}``); ``access`` must be granted for each path."""
    out = []
    for p, b in blobs.items():
        s, _ = E.read_l2(p, truth=True, access=access, data=b)
        out.append(s.drop(columns=["lat", "lon"]))
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame()


def build_dev_truth():
    """Humidity of the development flights only (``truth_dev.parquet``): each file read once, hashed (the
    hashes go to ``dev_truth_manifest.json``) and deserialized from those bytes.  The reserved flights are
    in custody and are not read."""
    dev, reserved = flight_split()
    meta = rd_parquet(WORK / "flights.parquet", columns=["flight", "path"]).set_index("flight")["path"]
    blobs, hashes = {}, {}
    for f in dev:
        p = meta[f]
        b = Path(p).read_bytes()
        blobs[p], hashes[f] = b, hashlib.sha256(b).hexdigest()
    s = read_truth(blobs, E._grant_truth("development", blobs))
    assert s["time"].max() < DEV_CUT
    s.to_parquet(WORK / "truth_dev.parquet", index=False)
    (WORK / "dev_truth_manifest.json").write_text(json.dumps({"development_cut": str(DEV_CUT), "files": hashes},
                                                             indent=1))
    (WORK / "reserved_flights.json").write_text(json.dumps({"development_cut": str(DEV_CUT), "reserved": reserved,
                                                             "n_development": len(dev)}, indent=1))
    log.info("development truth: %d flights, %d samples; %d reserved flights not read", len(dev), len(s),
             len(reserved))


def load_samples(stage: str, token=None) -> pd.DataFrame:
    """Truth samples: ``"dev"`` -> development flights (read once, hash-checked against the freeze when one
    exists); ``"final"`` -> plus the reserved flights, only with the access object returned by
    :func:`reserve` and from the bytes verified before the reservation."""
    f = WORK / "truth_dev.parquet"
    if stage == "dev":
        pin = rd_json(FROZEN).get("pins", {}).get("work", {}).get("truth_dev.parquet") if FROZEN.is_file() else None
        b = verified(f, pin, "truth_dev.parquet") if pin else _blob(f)
        dev = pd.read_parquet(io.BytesIO(b))
        assert dev["time"].max() < DEV_CUT
        return dev
    if stage != "final" or not isinstance(token, E._TruthAccess) or token.scope != "reserved":
        raise SystemExit("reserved truth is read only inside --final, after the reservation")
    dev = pd.read_parquet(io.BytesIO(_blob(f)))
    blobs = {p: _VAULT[Path(p)] for p in _RESERVED_PATHS}
    return pd.concat([dev, read_truth(blobs, token)], ignore_index=True)


def load_layers() -> pd.DataFrame:
    """Layer geometry inside the boxes (position, time, pressure only)."""
    g = rd_parquet(WORK / "layers.parquet")
    return g.loc[g["box"] != ""].reset_index(drop=True)


def cases_with_groups(layers: pd.DataFrame, tol_h: float) -> pd.DataFrame:
    c = E.make_cases(layers, tol_h)
    c["group"] = E.indivisible_groups(c)
    c["block"] = E.group_blocks(c, c["group"].to_numpy())
    return c


def primary_scope(c: pd.DataFrame, start=E.PRIMARY_START) -> pd.DataFrame:
    return c.loc[(c["valid_time"] >= start) & (c["valid_time"] < E.PRIMARY_END)]


# ===================================================================================== T0 inventory
def inventory_files() -> pd.DataFrame:
    """Downloads x year x arrival airport, and flights present in both downloads (file metadata only)."""
    files = pd.read_parquet(WORK / "all_files.parquet")
    meta = pd.read_parquet(WORK / "flights.parquet")
    files["download"] = files["path"].str.split("/").str[-2].str[:8]
    files["year"] = files["flight"].str[:4]
    files = files.merge(meta[["flight", "arrival_airport", "departure_airport"]], on="flight", how="left")
    files["arrival"] = files["arrival_airport"].map(E.airport_code)
    rows = [{"table": "files by download x year x arrival", "download": d, "year": y, "arrival": a, "n": int(n)}
            for (d, y, a), n in files.groupby(["download", "year", "arrival"]).size().items()]
    both = files.groupby("flight")["download"].nunique()
    for (d, y), g in files.loc[files["flight"].isin(both.index[both > 1])].groupby(["download", "year"]):
        rows.append({"table": "flights present in both downloads", "download": d, "year": y, "arrival": "",
                     "n": int(g["flight"].nunique())})
    out = pd.DataFrame(rows)
    out.to_csv(RES / "inventory_files.csv", index=False)
    return out


# ======================================================================= T1 GEFS features
POINT_COLS = ["init_time", "lead_h", "valid_time", "member", "ilat", "ilon", "level_hpa", "t", "rh", "q", "icip",
              "icsev"]


def features():
    """GEFS features of every +-2 h case (a superset of the +-1 h primary); no truth is read."""
    c = E.make_cases(load_layers(), 2.0)
    blind = c[["layer_id", "init_time", "lead_h", "lat", "lon", "p_case"]]
    out = []
    t0 = time.time()
    for f in sorted((GEFS_DIR / "icing_points").glob("????-??.parquet")):
        pts = pd.read_parquet(f, columns=POINT_COLS)
        sfc = pd.read_parquet(GEFS_DIR / "surface_points" / f.name)
        inits = pts["init_time"].unique()
        sub = blind.loc[blind["init_time"].isin(inits)]
        out.append(E.colocate(pts, sfc, sub))
        log.info("features %s: %d cases (%.0f s, RSS %.2f GB)", f.stem, len(sub), time.time() - t0, rss_gb())
        del pts
        gc.collect()
    feat = pd.concat([x for x in out if len(x)], ignore_index=True)
    feat.to_parquet(WORK / "features.parquet", index=False)
    log.info("features: %d of %d cases have a run in the extraction", len(feat), len(c))


V040_COMMIT = "7308ec0"  # v0.4.0 (phase 4 closed)


def reconcile_v040() -> dict:
    """Hashes of the phase-4 code and its dependencies now and in the v0.4.0 commit (read-only ``git show``)."""
    import subprocess

    rows = {}
    for p in dep_files():
        rel = str(p.relative_to(REPO))
        try:
            old = subprocess.run(["git", "-C", str(REPO), "show", f"{V040_COMMIT}:{rel}"], capture_output=True,
                                 check=True).stdout
            h_old = hashlib.sha256(old).hexdigest()[:16]
        except subprocess.CalledProcessError:
            h_old = None
        rows[rel] = {"v0.4.0": h_old, "now": sha(p), "same": h_old == sha(p),
                     "phase4_file": p in PHASE4_FILES}
        if h_old is None:
            rows[rel]["note"] = "new after v0.4.0"
        elif h_old != rows[rel]["now"]:
            rows[rel]["note"] = "shared file changed after v0.4.0 by another phase (reproduction checked numerically)"
    return rows


def reproduce():
    """Refit the frozen phase-4 L1 and L2 (``frozen_choices_recheck.json``, the v0.4.0 delivery) on the
    2023-2024 PIREPs and check them against the saved US test predictions (plan 6.1): |dp| <= 1e-9 report by
    report and AUC equal to 6 decimals to ``results/phase4/summary.json``.  Stops if not.  Saves the fitted
    models, the US test design matrix with the saved predictions (so that --final can re-check the pickle
    against them) and the PIREP label history (band-level logit_C); writes ``reconciliation_v040.json``."""
    import pickle

    sys.path.insert(0, str(REPO / "scripts"))
    import phase4_icing as P

    rec = reconcile_v040()
    if not all(v["same"] for v in rec.values() if v["phase4_file"]):
        raise SystemExit(f"phase-4 code differs from v0.4.0: {rec}")
    P.setup_logging = lambda: None
    ch = json.loads(FROZEN_P4.read_text())
    feat, _route = P.build_features(False)
    cases, info = P.assemble(feat, final=True)
    df = P.frame(cases, "mog")
    dev = df.loc[df["split"].isin(["train", "embargo_train", "val"])].reset_index(drop=True)
    te = df.loc[df["split"] == "test"].reset_index(drop=True)
    c = {k: ch["mog"][k] for k in ("DL", "L1", "L2")}
    models = P.fit_ladder(dev, c)
    pr = P.predict_ladder(models, te, c)
    saved = pd.read_parquet(P.WORK / "test_predictions.parquet")
    m = te[["rid", *I.L1_COLS, "y"]].assign(L1=pr["L1"].to_numpy(), L2=pr["L2"].to_numpy()).merge(
        saved[["rid", "pred_L1", "pred_L2"]], on="rid", how="inner")
    summ = json.loads((P4_RES / "summary.json").read_text())
    rep = {
        "n_test_reports": int(len(te)),
        "n_matched": int(len(m)),
        "max_abs_dp_L1": float(np.abs(m["L1"] - m["pred_L1"]).max()),
        "max_abs_dp_L2": float(np.abs(m["L2"] - m["pred_L2"]).max()),
        "auc_L1": round(I.weighted_auc(pr["L1"], te["y"]), 6),
        "auc_L2": round(I.weighted_auc(pr["L2"], te["y"]), 6),
        "auc_L1_summary": round(summ["auc"]["L1"], 6),
        "auc_L2_summary": round(summ["auc"]["L2"], 6),
        "frozen_choices_sha256": sha(FROZEN_P4, 64),
        "frozen_code_sha_at_phase4_freeze": ch["code_sha"],
        "code_used": {k: v["now"] for k, v in rec.items()},
        "code_equals_v0.4.0": "every phase-4 file is byte-identical to v0.4.0; other imported files are listed in "
                              "reconciliation_v040.json",
        "saved_test_predictions_sha256": sha(P.WORK / "test_predictions.parquet", 64),
        "libraries": libs(),
        "n_dev_rows": int(len(dev)),
        "logit_C_train_mean": float(dev["logit_C"].mean()),
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    rep["passed"] = bool(len(m) == len(te) == len(saved) and rep["max_abs_dp_L1"] <= 1e-9 and rep["max_abs_dp_L2"] <= 1e-9
                         and rep["auc_L1"] == rep["auc_L1_summary"] and rep["auc_L2"] == rep["auc_L2_summary"])
    if not rep["passed"]:
        (RES / "reproduction.json").write_text(json.dumps(rep, indent=1))
        raise SystemExit("frozen models NOT reproduced within the tolerance of plan 6.1: stop")
    with open(WORK / "frozen_models.pkl", "wb") as fh:
        pickle.dump({"L1": models["L1"], "L2": models["L2"], "DL": models["DL"], "choices": c}, fh)
    m[["rid", *I.L1_COLS, "pred_L1", "pred_L2"]].to_parquet(WORK / "us_test_X.parquet", index=False)
    rep["frozen_models_sha256"] = sha(WORK / "frozen_models.pkl", 64)
    rep["us_test_X_sha256"] = sha(WORK / "us_test_X.parquet", 64)
    positions, labels = I.scope_reports(P.PIREP_DIR)
    lab = labels.merge(positions[["rid", "valid", "lat", "lon", "p_hpa"]], on="rid")
    lab[["valid", "lat", "lon", "p_hpa", "mog"]].to_parquet(WORK / "pirep_history.parquet", index=False)
    rep["pirep_history_sha256"] = sha(WORK / "pirep_history.parquet", 64)
    rep["pirep_files_sha16"] = {p.name: sha(p) for p in sorted(P.PIREP_DIR.glob("????-??.parquet"))}
    (RES / "reproduction.json").write_text(json.dumps(rep, indent=1))
    (RES / "reconciliation_v040.json").write_text(json.dumps({
        "commit": V040_COMMIT,
        "files": rec,
        "note": "the phase-4 files (phase4_file = true) used by the reproduction are byte-identical to the "
                "v0.4.0 commit; other imported files are listed with their state (new, or a shared file changed "
                "by another phase). The hashes d5ccbd619aa3eae8 / b33e62f9c0598461 "
                "in results/phase4/frozen_choices_recheck.json were taken at the phase-4 freeze, before the files "
                "were formatted and committed; no copy of those versions exists, so the link is functional: the "
                "v0.4.0 code refits L1 and L2 to the saved v0.4.0 test predictions within |dp| <= 1e-9 on all "
                "3 979 reports (reproduction.json).",
    }, indent=1))
    log.info("reproduction: %s", json.dumps({k: rep[k] for k in ("max_abs_dp_L1", "max_abs_dp_L2", "auc_L1", "auc_L2")}))


def check_model_link(fr: dict) -> list[str]:
    """The pickle applied in Europe predicts the saved v0.4.0 US test predictions (|dp| <= 1e-9)."""
    import pickle

    fm = pickle.loads(_blob(WORK / "frozen_models.pkl"))  # our own pickle, hash-checked first in --final
    x = rd_parquet(WORK / "us_test_X.parquet")
    bad = []
    for k in ("L1", "L2"):
        d = float(np.abs(fm[k].predict_proba(x[I.L1_COLS]) - x[f"pred_{k}"]).max())
        if not d <= 1e-9:
            bad.append(f"frozen {k} does not reproduce the v0.4.0 US test predictions (max |dp| {d:g})")
    return bad


SUPERSEDED_ERA5 = {"2022-05_north": "superseded by 2022-05_north0 / north1 (the request was split to stay under "
                                    "6 000 fields); its rows are dropped"}


def era5():
    """E3 / X1 (serial): ERA5 at the layers that are cases with +-2 h; position, time, pressure only.
    ``scripts/phase4_iagos_era5.py`` runs the same requests several at a time."""
    from awr.sources import era5_points as A

    c = E.make_cases(load_layers(), 2.0)
    lay = c[A.INPUT_COLUMNS].drop_duplicates("layer_id")
    A.run(lay, ERA5_DIR, log=log.info)


def era5_snapshot() -> dict:
    """Pin the ERA5 reference A before --final (refused once the opening is reserved).  No truth is read."""
    from awr.sources import era5_points as A

    if OPENED.exists():
        raise SystemExit("the test was opened or reserved: the ERA5 snapshot is fixed")
    c = E.make_cases(load_layers(), 2.0)
    lay = c[A.INPUT_COLUMNS].drop_duplicates("layer_id")
    planned = {r["key"] for r in A.plan_requests(lay)}
    mf = ERA5_DIR / "era5_manifest.json"
    man = json.loads(mf.read_bytes()) if mf.is_file() else {"requests": {}}
    lf = ERA5_DIR / "era5_layers.parquet"
    rows = pd.read_parquet(io.BytesIO(lf.read_bytes())) if lf.is_file() else pd.DataFrame(
        columns=["layer_id", "era5_found", "request"])
    p1 = primary_scope(E.make_cases(load_layers(), TOL_PRIMARY_H))["layer_id"].drop_duplicates()
    out, keep = era5_status(planned, man["requests"], rows, p1)
    snap = WORK / "era5_snapshot.parquet"
    keep.to_parquet(snap, index=False)
    out.update({"at": datetime.now(UTC).isoformat(timespec="seconds"), "snapshot_sha256": sha(snap, 64),
                "manifest_sha256": sha(mf, 64) if mf.is_file() else None,
                "doi_pressure_levels": A.DOI, "doi_single_levels": A.DOI_SL})
    ERA5_SNAPSHOT.write_text(json.dumps(out, indent=1))
    log.info("ERA5 snapshot: %s", json.dumps({k: out[k] for k in ("status", "coverage_primary_case_layers")}))
    return out


# ===================================================================================== assembly
def c_us_table() -> pd.DataFrame:
    """Band-level walk-forward PIREP climatology (logit_C of the frozen models) for every +-2 h case; cached.
    Blind to the IAGOS truth."""
    f = WORK / "c_us.parquet"
    if f.is_file() or f in _VAULT:
        return rd_parquet(f)
    c = E.make_cases(load_layers(), 2.0)
    hist = pd.read_parquet(WORK / "pirep_history.parquet")
    c["C_US"] = E.pirep_band_climatology(hist, c, "mog")
    out = c[["layer_id", "init_time", "lead_h", "C_US"]]
    out.to_parquet(f, index=False)
    return out


def truth_hist(truth: pd.DataFrame, layers_all: pd.DataFrame) -> pd.DataFrame:
    """Labelled layers in the boxes for C_EU: time, band, airport group, flight and the three events."""
    return layers_all[["layer_id", "flight", "time", "band", "airport_group"]].merge(
        truth[["layer_id", *E.EVENTS]], on="layer_id")


def assemble(samples: pd.DataFrame, tol: float, truth_kw: dict | None = None, dev_only: bool = True,
             frozen: bool = False, logit_c_fixed: float | None = None) -> pd.DataFrame:
    """Cases (+ groups, blocks), GEFS features, C_US, truth from ``samples``, C_EU and, with ``frozen``, the
    frozen L1 / L2 predictions.

    ``dev_only``: ``samples`` must hold development flights only (asserted); cases are kept when their
    flight is a development flight and their three times end more than 3 days before 2024-09-01.  Groups,
    blocks and the boundary purge are computed on every case first (they use times only)."""
    import pickle

    lay = load_layers()
    c = cases_with_groups(lay, tol)
    c["purged_single"] = E.purge_groups(c, c["group"].to_numpy(), [VAL_BOUNDARY, TEST_BOUNDARY], tol)
    dev_flights = set(flight_split()[0])
    c["dev_flight"] = c["flight"].isin(dev_flights)
    if dev_only:
        assert set(samples["flight"]) <= dev_flights and samples["time"].max() < DEV_CUT
        c = c.loc[c["dev_flight"] & E.fit_ok(c, TEST_BOUNDARY, tol)].reset_index(drop=True)
        lay = lay.loc[lay["flight"].isin(dev_flights)]
    feat = rd_parquet(WORK / "features.parquet")
    c = c.merge(feat.drop(columns=["ilat", "ilon"]), on=["layer_id", "init_time", "lead_h"], how="left")
    c = c.merge(c_us_table(), on=["layer_id", "init_time", "lead_h"], how="left")
    truth = E.classify_layers(samples, **(truth_kw or {}))
    hist = truth_hist(truth, lay)
    c = c.merge(truth[["layer_id", "rule", "cls", "n_valid", "t_med", *E.EVENTS]], on="layer_id", how="left")
    for ev in E.EVENTS:
        c[f"C_EU_{ev}"] = E.climatology_eu(hist, c, ev)
    c["p_hpa"] = c["p_case"]
    m = E.model_columns(c, "C_US")
    if logit_c_fixed is not None:
        m["logit_C"] = logit_c_fixed
    if frozen:
        # our own pickle, written by --reproduce and pinned by SHA-256 (checked by final_guard before this)
        fm = pickle.loads(_blob(WORK / "frozen_models.pkl"))
        ok = np.isfinite(m[I.L1_COLS].to_numpy(float)).all(axis=1)
        for k in ("L1", "L2"):
            p = np.full(len(m), np.nan)
            if ok.any():
                p[ok] = fm[k].predict_proba(m.loc[ok, I.L1_COLS])
            c[k] = p
    for col in ("logit_C", "icip_missing", "ens_icip_mean0"):
        c[col] = m[col].to_numpy()
    add_reference_columns(c)
    return c


def add_reference_columns(c: pd.DataFrame) -> None:
    c["H"] = c["ens_rhw_mean"]
    c["P"] = c["ens_pot_mean"]
    c["D"] = c["ctrl_sp"]
    c["E0"] = c["ens_f_sp1"] + c["ens_f_sp2"]
    c["N_mean"] = c["ens_icip_mean"]
    c["N_ctrl"] = c["ctrl_icip"]
    c["season"] = c["valid_time"].dt.month.map(I.SEASONS)
    c["year"] = c["valid_time"].dt.year
    c["group_code"] = pd.Categorical(c["airport_group"], categories=[*E.AIRPORT_GROUPS, "other"]).codes.astype(int)


def attach_era5(c: pd.DataFrame) -> pd.DataFrame:
    """Reference A from the pinned snapshot only (status and coverage in era5_snapshot.json)."""
    snap = WORK / "era5_snapshot.parquet"
    if snap not in _VAULT and (not ERA5_SNAPSHOT.is_file() or not snap.is_file()):
        return c
    a = rd_parquet(snap)
    if a.empty:
        return c
    return c.merge(a[["layer_id", "era5_found", "era5_lag_min", "A_H", "A_W", "A_P", "A_CLW"]], on="layer_id",
                   how="left")


def event_frame(c: pd.DataFrame, ev: str, start=E.PRIMARY_START, systems=MAIN_SYSTEMS) -> pd.DataFrame:
    """Rows of one event in the primary scope where every system of the main table exists (same rows)."""
    d = c.loc[c[ev].notna() & (c["valid_time"] >= start) & (c["valid_time"] < E.PRIMARY_END)].copy()
    d["C_EU"] = d[f"C_EU_{ev}"]
    d["y"] = d[ev].astype(float)
    full = (d["n_members"] == 31) & (d["n_rhw"] == 31)
    ok = full & np.isfinite(d[systems].to_numpy(float)).all(axis=1)
    return d.loc[ok].reset_index(drop=True)


# ================================================================================= verification
def auc_table(df, levels, pairs, n_boot, subset="all", event="sat", seed=0, roles=None):
    """AUC with block-bootstrap intervals and paired differences on the same rows.  Every row set gets the
    pre-registered minimum-sample check; a difference carries a verdict only when the minimum holds and it is
    not an analysis reference (ERA5)."""
    from awr.verify import bootstrap_pvalue

    y = df["y"].to_numpy()
    b = I.bootstrap_auc({k: df[k].to_numpy(float) for k in levels}, y, pd.factorize(df["block"])[0], pairs=pairs,
                        n_boot=n_boot, seed=seed)
    et, nb = I.event_times(df["valid_time"], y), b["n_blocks"]
    nr = et < MIN_EVENT_TIMES or nb < MIN_BLOCKS
    ms = E.minimum_sample(df)
    base = {"event": event, "subset": subset, "n": len(df), "n_yes": int(y.sum()), "n_no": int((1 - y).sum()),
            "event_times": et, "n_weeks": nb, "nr": nr, "minimum_sample_met": ms["met"]}
    met = pd.DataFrame([{**base, "level": k, **v} for k, v in b["ci"].items()])
    dif = pd.DataFrame([{**base, "pair": k, **v, "p_boot": float(bootstrap_pvalue(v["frac_a_better"], n_boot)),
                         "role": (roles or {}).get(k, "secondary")} for k, v in b["diff"].items()])
    met["label"] = np.where(met["level"].astype(str).str.contains("C_EU"), RETRO, "")
    if len(dif):
        dif["label"] = np.where(dif["pair"].astype(str).str.contains("C_EU"), RETRO, "")
        dif["verdict"] = [verdict_of(r, ms["met"]) for _, r in dif.iterrows()]
    return met, dif, b


def verdict_of(r, met: bool) -> str:
    if str(r["role"]).startswith("analysis reference"):
        return "no verdict (analysis reference)"
    if not met:
        return DESCRIPTIVE
    return E.verdict_word(r["lo"], r["hi"], str(r["pair"]).split("-", 1)[1])


# ============================================================================== refit ladder
def _logistic(tr, va, cols, exps, name):
    best = None
    for l2 in L2_GRID:
        p = I.fit_logistic(tr[cols], tr["y"], l2).predict_proba(va[cols])
        rec = {"level": name, "setting": f"l2={l2:g}", "val_logloss": I.log_loss(p, va["y"]),
               "val_auc": I.weighted_auc(p, va["y"])}
        exps.append(rec)
        if best is None or rec["val_logloss"] < best[0]:
            best = (rec["val_logloss"], l2)
    return {"l2": best[1]}


def refit_frame(c: pd.DataFrame, ev: str = "sat") -> pd.DataFrame:
    """Rows for the refit: event defined, 31 members, logit_C = logit(C_EU) (retrospective)."""
    d = c.loc[c[ev].notna() & (c["n_members"] == 31) & (c["n_rhw"] == 31)].copy()
    d["y"] = d[ev].astype(float)
    d["C_EU"] = d[f"C_EU_{ev}"]
    d["logit_C"] = E.logit_clip(d["C_EU"])
    ok = np.isfinite(d[I.L1_COLS].to_numpy(float)).all(axis=1)
    return d.loc[ok].reset_index(drop=True)


def split_single(d: pd.DataFrame, tol: float) -> dict:
    """train / val / test of the single partition with the embargo and the group purge at both boundaries;
    train and validation hold development flights only."""
    purge = d["purged_single"].to_numpy(bool)  # computed on all cases (blind) before any restriction
    iss = d["issue_time"]
    a0 = E.SINGLE_SPLIT["train"][0]
    dev = d["dev_flight"].to_numpy(bool)  # train / validation: development flights only (physical separation)
    tr = d.loc[~purge & dev & (iss >= a0) & E.fit_ok(d, VAL_BOUNDARY, tol)]
    va = d.loc[~purge & dev & (iss >= VAL_BOUNDARY) & E.fit_ok(d, TEST_BOUNDARY, tol)]
    te = d.loc[~purge & (iss >= TEST_BOUNDARY) & (iss < E.SINGLE_SPLIT["test"][1])]
    return {"train": tr.reset_index(drop=True), "val": va.reset_index(drop=True), "test": te.reset_index(drop=True),
            "n_purged": int(purge.sum())}


def choose_combination(pv: pd.DataFrame, va: pd.DataFrame, exps: list) -> dict:
    """Phase-4 L4 rule: weights fitted on one half of the validation runs (alternating inits) and scored on
    the other; kept only if they beat the simple mean in AUC on both halves, else the simple mean."""
    grid = I.simplex_grid(3, 0.1)
    P = pv[["L1", "L2", "L3"]].to_numpy()
    y = va["y"].to_numpy()
    inits = np.sort(va["init_time"].unique())
    half = va["init_time"].isin(inits[::2]).to_numpy()
    wins = []
    for fit_mask in (half, ~half):
        w = grid[int(np.argmin([I.log_loss(P[fit_mask] @ w, y[fit_mask]) for w in grid]))]
        ev = ~fit_mask
        a_w, a_m = I.weighted_auc(P[ev] @ w, y[ev]), I.weighted_auc(P[ev].mean(axis=1), y[ev])
        wins.append(bool(a_w > a_m))
        exps.append({"level": "R4", "setting": f"nested weights {w.tolist()} vs mean", "val_auc": a_w,
                     "val_auc_mean": a_m})
    if all(wins):
        w = grid[int(np.argmin([I.log_loss(P @ w, y) for w in grid]))]
        return {"rule": "weights", "weights": w.tolist(), "nested_wins": wins}
    return {"rule": "simple mean", "weights": [1 / 3, 1 / 3, 1 / 3], "nested_wins": wins}


def select_refit(tr: pd.DataFrame, va: pd.DataFrame) -> tuple[dict, list]:
    """Phase-4 ladder chosen on validation only: R1 logistic, R2 boosting, R3 network (embedding = airport
    group, 5 seeds), R4 combination; delivered = simplest unless another is >= 0.005 higher in val AUC."""
    exps = []
    ch = {"R1": _logistic(tr, va, I.L1_COLS, exps, "R1")}
    best = None
    for g in GBM_GRID:
        gb = I.GBM(backend=GBM_BACKEND, **g).fit(tr[I.L1_COLS], tr["y"], va[I.L1_COLS], va["y"])
        p = gb.predict_proba(va[I.L1_COLS])
        rec = {"level": "R2", "setting": f"{g} n_iter={gb.best_iter}", "val_logloss": I.log_loss(p, va["y"]),
               "val_auc": I.weighted_auc(p, va["y"])}
        exps.append(rec)
        if best is None or rec["val_logloss"] < best[0]:
            best = (rec["val_logloss"], {**g, "n_iter": gb.best_iter})
    ch["R2"] = best[1]
    best = None
    for h in NET_GRID:
        net = I.NetClassifier(hidden=h).fit(tr[I.L1_COLS], tr["group_code"], tr["y"], va[I.L1_COLS], va["group_code"],
                                           va["y"])
        p = net.predict_proba(va[I.L1_COLS], va["group_code"])
        rec = {"level": "R3", "setting": f"hidden={h} best_epochs={net.best_epochs}",
               "val_logloss": I.log_loss(p, va["y"]), "val_auc": I.weighted_auc(p, va["y"])}
        exps.append(rec)
        if best is None or rec["val_logloss"] < best[0]:
            best = (rec["val_logloss"], {"hidden": list(h), "epochs": int(np.median(net.best_epochs)),
                                         "best_epochs_val": net.best_epochs})
    ch["R3"] = best[1]
    m = fit_refit(tr, ch)
    pv = predict_refit(m, va, ch, combo=False)
    ch["R4"] = choose_combination(pv.rename(columns={"R1": "L1", "R2": "L2", "R3": "L3"}), va, exps)
    pv = predict_refit(m, va, ch)
    auc = {k: I.weighted_auc(pv[k], va["y"]) for k in ("R1", "R2", "R3", "R4")}
    deliv = "R1"
    for k in ("R2", "R3", "R4"):
        if auc[k] >= auc[deliv] + COMPLEXITY_MARGIN:
            deliv = k
    ch["delivered"] = {"level": deliv, "val_auc": auc,
                       "rule": f"simplest level unless a later one is >= {COMPLEXITY_MARGIN} higher"}
    return ch, exps


def fit_refit(tr: pd.DataFrame, ch: dict, levels=("R1", "R2", "R3")) -> dict:
    m = {}
    if "R1" in levels:
        m["R1"] = I.fit_logistic(tr[I.L1_COLS], tr["y"], ch["R1"]["l2"])
    if "R2" in levels:
        g = ch["R2"]
        m["R2"] = I.GBM(backend=GBM_BACKEND, max_depth=g["max_depth"], min_samples_leaf=g["min_samples_leaf"]).fit(
            tr[I.L1_COLS], tr["y"], n_iter=g["n_iter"])
    if "R3" in levels:
        m["R3"] = I.NetClassifier(hidden=tuple(ch["R3"]["hidden"])).fit(tr[I.L1_COLS], tr["group_code"], tr["y"],
                                                                        epochs=ch["R3"]["epochs"])
    return m


def predict_refit(m: dict, df: pd.DataFrame, ch: dict, combo: bool = True) -> pd.DataFrame:
    out = pd.DataFrame(index=range(len(df)))
    if "R1" in m:
        out["R1"] = m["R1"].predict_proba(df[I.L1_COLS])
    if "R2" in m:
        out["R2"] = m["R2"].predict_proba(df[I.L1_COLS])
    if "R3" in m:
        out["R3"] = m["R3"].predict_proba(df[I.L1_COLS], df["group_code"])
    if combo and "R4" in ch and all(k in out for k in ("R1", "R2", "R3")):
        w = np.asarray(ch["R4"]["weights"], float)
        out["R4"] = w[0] * out["R1"] + w[1] * out["R2"] + w[2] * out["R3"]
    return out


# ============================================================================== learning curve
def learning_curve(tr_all: pd.DataFrame, va_all: pd.DataFrame, ch: dict, hist: pd.DataFrame, ev: str = "sat") -> pd.DataFrame:
    """Plan 6.4 on the training and validation of the single partition: 25/50/75/100 % of the training
    groups (nested, seeded), 10 repetitions; settings fixed at their 100 % choice.  C_EU (and logit_C) of
    the training and validation rows is recomputed walk-forward from the labelled layers **of the subsampled
    training rows only** (never a validation layer), so the size changes the climatology too.  Returns
    per-repetition validation AUCs and the block-bootstrap summary."""
    assert va_all["issue_time"].max() < TEST_BOUNDARY and tr_all["issue_time"].max() < VAL_BOUNDARY
    W, inv, nb = I.boot_weights(va_all["block"].to_numpy(), N_BOOT, seed=1)
    rows, draws = [], {}
    va_layers = set(va_all["layer_id"])
    for rep in range(E.LC_REPS):
        seed = E.LC_SEED0 + rep
        subsets = E.nested_group_subsets(tr_all["group"].to_numpy(), seed)
        for s, groups in subsets.items():
            tr = tr_all.loc[tr_all["group"].isin(groups)].copy()
            h = hist.loc[hist["layer_id"].isin(set(tr["layer_id"]))]
            assert not set(h["layer_id"]) & va_layers
            va = va_all.copy()
            for d in (tr, va):
                d["C_EU"] = E.climatology_eu(h, d, ev)
                d["logit_C"] = E.logit_clip(d["C_EU"])
            m = fit_refit(tr, ch)
            pv = predict_refit(m, va, ch)
            y = va["y"].to_numpy()
            for k in ("R1", "R2", "R3", "R4"):
                a = I.weighted_auc(pv[k], y)
                rows.append({"rep": rep, "seed": seed, "size": s, "level": k, "val_auc": a, "n_train": len(tr),
                             "n_train_yes": int(tr["y"].sum()), "n_groups": len(groups), "n_hist_layers": len(h)})
                draws[(rep, s, k)] = I.auc_draws(pv[k].to_numpy(), y, W, inv, nb)
            log.info("learning curve rep %d size %.2f: n_train %d, R3 %.4f", rep, s, len(tr), rows[-2]["val_auc"])
    per = pd.DataFrame(rows)
    summ = []
    for k in ("R1", "R2", "R3", "R4"):
        for s in E.LC_SIZES:
            D = np.mean([draws[(r, s, k)] for r in range(E.LC_REPS)], axis=0)
            a = per.loc[(per["level"] == k) & (per["size"] == s), "val_auc"]
            summ.append({"level": k, "size": s, "auc_mean": a.mean(), "lo": float(np.nanquantile(D, 0.025)),
                         "hi": float(np.nanquantile(D, 0.975)), "rep_sd": a.std(ddof=1), "rep_min": a.min(),
                         "rep_max": a.max()})
        G = np.mean([draws[(r, 1.0, k)] - draws[(r, 0.75, k)] for r in range(E.LC_REPS)], axis=0)
        a100 = per.loc[(per["level"] == k) & (per["size"] == 1.0)].set_index("rep")["val_auc"]
        a75 = per.loc[(per["level"] == k) & (per["size"] == 0.75)].set_index("rep")["val_auc"]
        gain = float((a100 - a75).mean())
        lo, hi = float(np.nanquantile(G, 0.025)), float(np.nanquantile(G, 0.975))
        summ.append({"level": k, "size": "gain 75->100", "auc_mean": gain, "lo": lo, "hi": hi,
                     "rep_sd": float((a100 - a75).std(ddof=1)),
                     "not_flattened": bool(gain > E.LC_MARGIN or lo > 0)})
    out = pd.concat([pd.DataFrame(summ).assign(kind="summary"), per.assign(kind="repetition")], ignore_index=True)
    out["n_val"] = len(va_all)
    out["n_val_yes"] = int(va_all["y"].sum())
    out["c_eu_history"] = "labelled layers of the subsampled training rows only"
    out["label"] = RETRO
    return out


# ============================================================================== development (after T4)
DEV_FILES = ("dev_frame.parquet", "dev_hist.parquet", "dev_info.json")
DEV_KEEP = [*I.L1_COLS, "y", "C_EU", "group", "group_code", "block", "issue_time", "valid_time", "init_time", "time",
            "layer_id", "profile", "flight", "airport_group", "band", "purged_single", "dev_flight", "sat", "sat_dura",
            "sat_todo"]


def file_sha_list(folder: Path, names) -> dict:
    return {n: sha(folder / n, 64) for n in names}


def verify_files(folder: Path, expected: dict) -> None:
    """Every listed file exists and has its SHA-256; raises before anything is read."""
    bad = [n for n, h in expected.items() if not (folder / n).is_file() or sha(folder / n, 64) != h]
    if bad:
        raise SystemExit(f"hash mismatch or missing file, nothing read: {bad}")


def code_pins() -> dict:
    return {str(p.relative_to(REPO)): sha(p, 64) for p in [*CODE_FILES, ERA5_CODE, *dep_files()]}


def develop_prepare(out: Path = DEV_DIR) -> None:
    """Development frame on the Mac from the development flights only (``truth_dev.parquet``): train +
    validation of the single partition and their label history; no reserved flight, no test row, no
    frozen-model prediction.  ``dev_manifest.json`` lists exactly :data:`DEV_FILES` with their SHA-256 and
    the hash of the frozen protocol, whose copy goes along (the only files that go to Kaggle)."""
    if not FROZEN.is_file():
        raise SystemExit("freeze the protocol first (the development stage runs on frozen code)")
    out.mkdir(parents=True, exist_ok=True)
    samples = load_samples("dev")
    c = assemble(samples, TOL_PRIMARY_H, dev_only=True)
    d = refit_frame(c)
    sp = split_single(d, TOL_PRIMARY_H)
    assert sp["test"].empty
    tv = pd.concat([sp["train"].assign(part="train"), sp["val"].assign(part="val")], ignore_index=True)
    tv[[*dict.fromkeys(DEV_KEEP), "part"]].to_parquet(out / "dev_frame.parquet", index=False)
    dev_lay = load_layers()
    dev_lay = dev_lay.loc[dev_lay["flight"].isin(set(samples["flight"]))]
    hist = truth_hist(E.classify_layers(samples), dev_lay)
    assert hist["time"].max() < DEV_CUT
    hist.to_parquet(out / "dev_hist.parquet", index=False)
    info = {"n_train": len(sp["train"]), "n_train_yes": int(sp["train"]["y"].sum()), "n_val": len(sp["val"]),
            "n_val_yes": int(sp["val"]["y"].sum()), "n_purged_all_rows": sp["n_purged"],
            "max_issue": str(tv["issue_time"].max()), "max_obs": str(tv["time"].max()),
            "max_hist_time": str(hist["time"].max()), "development_cut": str(DEV_CUT)}
    (out / "dev_info.json").write_text(json.dumps(info, indent=1))
    (out / FROZEN.name).write_bytes(FROZEN.read_bytes())
    man = {"files": file_sha_list(out, DEV_FILES), "frozen_protocol_sha256": sha(FROZEN, 64), "code": code_pins(),
           "at": datetime.now(UTC).isoformat(timespec="seconds")}
    (out / "dev_manifest.json").write_text(json.dumps(man, indent=1))
    log.info("development frame: %s", info)


def develop_run(src: Path, out: Path, reps: int | None = None) -> dict:
    """Selection of the refit ladder on validation, a label-shuffle canary and the learning curve, from the
    files listed in ``src/dev_manifest.json`` (runs on Kaggle or the Mac).  Every file is read once, hashed,
    checked, and deserialized from those bytes; then every time in the frame must lie before the cut."""
    out.mkdir(parents=True, exist_ok=True)
    blobs = check_dev_manifest(src)
    tv = pd.read_parquet(io.BytesIO(blobs["dev_frame.parquet"]))
    hist = pd.read_parquet(io.BytesIO(blobs["dev_hist.parquet"]))
    lim = pd.Timestamp(DEV_CUT)
    if not (tv["issue_time"].max() < lim and tv["time"].max() < lim and hist["time"].max() < lim
            and tv["dev_flight"].all()):
        raise SystemExit("development frame reaches the reserved period: stop")
    tr = tv.loc[tv["part"] == "train"].reset_index(drop=True)
    va = tv.loc[tv["part"] == "val"].reset_index(drop=True)
    t0 = time.time()
    ch, exps = select_refit(tr, va)
    log.info("selection: %s (%.0f s)", json.dumps(ch["delivered"]), time.time() - t0)
    rng = np.random.default_rng(42)
    trs = tr.assign(y=rng.permutation(tr["y"].to_numpy()))
    can = {"canary": "training labels shuffled globally (R1, validation AUC; expect about 0.5)",
           "auc": I.weighted_auc(I.fit_logistic(trs[I.L1_COLS], trs["y"], ch["R1"]["l2"]).predict_proba(va[I.L1_COLS]),
                                 va["y"]), "label": RETRO}
    pd.DataFrame([can]).to_csv(out / "development_canaries.csv", index=False)
    pd.DataFrame(exps).assign(stage="development (single partition)", label=RETRO).to_csv(
        out / "development_experiments.csv", index=False)
    ch["counts"] = {"n_train": len(tr), "n_train_yes": int(tr["y"].sum()), "n_val": len(va),
                    "n_val_yes": int(va["y"].sum()), "train_groups": int(tr["group"].nunique()),
                    "val_weeks": int(va["block"].nunique())}
    ch["computed_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    ch["code"] = code_pins()
    ch["dev_manifest_sha256"] = sha(src / "dev_manifest.json", 64)
    ch["libraries"] = libs()
    (out / "development_choices.json").write_text(json.dumps(ch, indent=1, default=float))
    if reps != 0:
        if reps:
            E.LC_REPS = reps
        lc = learning_curve(tr, va, ch, hist)
        lc.to_csv(out / "learning_curve.csv", index=False)
        log.info("learning curve done (%.0f s)", time.time() - t0)
    return ch


DEV_RESULT_FILES = ("development_choices.json", "development_experiments.csv", "development_canaries.csv",
                    "learning_curve.csv")


def pin_development() -> dict:
    """Pin the development outputs before G4: they were computed by the frozen code from the pinned
    development frame; ``development_pins.json`` holds their SHA-256 (checked by --final)."""
    if OPENED.exists():
        raise SystemExit("the test was opened")
    fr = json.loads(FROZEN.read_text())
    dv = RES / "development"
    ch = json.loads((dv / "development_choices.json").read_text())
    bad = [k for k, v in fr["pins"]["code"].items() if ch["code"].get(k) != v]
    if bad:
        raise SystemExit(f"development ran on code that is not the frozen code: {bad}")
    man = DEV_DIR / "dev_manifest.json"
    if ch["dev_manifest_sha256"] != sha(man, 64):
        raise SystemExit("development ran on another development frame")
    mj = json.loads(man.read_text())
    verify_files(DEV_DIR, mj["files"])
    if mj["frozen_protocol_sha256"] != sha(FROZEN, 64):
        raise SystemExit("development frame was prepared under another protocol freeze")
    pins = {"at": datetime.now(UTC).isoformat(timespec="seconds"), "frozen_protocol_sha256": sha(FROZEN, 64),
            "dev_manifest_sha256": sha(man, 64), "dev_files": mj["files"],
            "results": file_sha_list(dv, [n for n in DEV_RESULT_FILES if (dv / n).is_file()])}
    DEV_PINS.write_text(json.dumps(pins, indent=1))
    log.info("development pinned: %s", json.dumps(pins["results"]))
    return pins


# ================================================================================== evaluation (--final)
STRATA = ("airport_group", "band", "phase", "box", "season", "year", "lead_h")
PODN_FIXED = (0.7, 0.8, 0.9)


def headline(diffs: dict, met: bool) -> str:
    """Pre-registered headline (plan section 3) from the paired differences of SAT."""
    if not met:
        return "descriptive only: the minimum sample of the plan is not met on the final rows"
    prim = {k: diffs[k] for k in ("L2-C_EU", "L2-P")}
    ctrl = {k: diffs[k] for k in ("L2-H", "L2-W")}
    if all(v["lo"] > 0 for v in prim.values()):
        if all(v["lo"] > 0 for v in ctrl.values()):
            return "L2 ranks the proxy better than the climatology, the raw index and the forecast humidity"
        return ("advantage over the forecast humidity not demonstrated: the result is compatible with reflecting only "
                "GEFS humidity")
    name = {"L2-C_EU": "the IAGOS climatology C_EU", "L2-P": "the raw GEFS index P"}
    return "; ".join(E.verdict_word(v["lo"], v["hi"], name[k]) for k, v in prim.items())


def sens_variants() -> list[tuple[str, dict, dict]]:
    """(name, truth settings, other settings) of the declared sensitivities (plan sections 2, 3)."""
    return [
        ("RHL threshold 0.90", {"hi": 0.90}, {}),
        ("RHL threshold 1.00", {"hi": 1.00}, {}),
        ("window -25..0 degC", {"t_win": (-25.0, 0.0)}, {}),
        ("window -15..-2 degC", {"t_win": (-15.0, -2.0)}, {}),
        ("window -20..-5 degC", {"t_win": (-20.0, -5.0)}, {}),
        ("air_temp_P1 instead of air_temp_AC", {"t_col": "t_p1"}, {}),
        ("yes with >= 1 saturated sample", {"min_sat": 1}, {}),
        ("yes with >= 5 saturated samples", {"min_sat": 5}, {}),
        ("yes with 3 consecutive saturated samples", {"min_sat": 3, "consecutive": True}, {}),
        ("tolerance +-2 h", {}, {"tol": 2.0}),
        ("start 2023-01-01", {}, {"start": pd.Timestamp("2023-01-01", tz="UTC")}),
        ("logit_C fixed at its training mean", {}, {"logit_c_fixed": True}),
    ]


def evaluate(c: pd.DataFrame, fr: dict, outdir: Path, assemble_fn, ch: dict | None, trva: pd.DataFrame | None,
             n_layers: dict, preds_path: Path | None, era5_info: dict, sens: bool = True) -> dict:
    """All tables of the final stage from the assembled cases ``c``.  ``assemble_fn(tol, truth_kw,
    logit_c_fixed)`` rebuilds the cases for a sensitivity; ``ch`` / ``trva``: development choices and rows of
    the refit (None: no refit)."""
    outdir.mkdir(parents=True, exist_ok=True)
    mets, difs = [], []
    roles = {f"{a}-{b}": "primary" for a, b in PRIMARY_PAIRS} | {f"{a}-{b}": "control" for a, b in CONTROL_PAIRS}
    pairs = PRIMARY_PAIRS + CONTROL_PAIRS + L1_PAIRS
    df = event_frame(c, "sat")
    ms = E.minimum_sample(df)
    m, d, _ = auc_table(df, MAIN_SYSTEMS + ["D", "E0"], pairs + [("E0", "D")], N_BOOT, event="sat", roles=roles)
    mets.append(m)
    difs.append(d)
    for ev in ("sat_dura", "sat_todo"):
        de = event_frame(c, ev)
        rl = {f"{a}-{b}": "control" for a, b in CONTROL_PAIRS} if ev == "sat_dura" else {}
        m2, d2, _ = auc_table(de, MAIN_SYSTEMS, pairs, N_BOOT, event=ev, roles=rl)
        mets.append(m2)
        difs.append(d2)
    dn = df.loc[(df["p_case"] <= I.ICIP_P_MAX_HPA) & np.isfinite(df["N_mean"]) & np.isfinite(df["N_ctrl"])].reset_index(drop=True)
    if dn["y"].nunique() == 2:
        m3, d3, _ = auc_table(dn, ["N_ctrl", "N_mean", "L2"], [("L2", "N_mean")], N_BOOT, subset="p<=800 hPa (ICIP)")
        mets.append(m3)
        difs.append(d3)
    # analysis reference A (ERA5): own table from the pinned snapshot, coverage stated, never a verdict
    if "A_H" in df:
        da = df.loc[df[["A_H", "A_W", "A_P", "A_CLW"]].notna().all(axis=1)].reset_index(drop=True)
        if len(da) and da["y"].nunique() == 2:
            sub = f"ERA5 analysis reference (not a forecast; snapshot {era5_info.get('status', 'n/d')})"
            ar = {"L2-A_H": ANALYSIS_ROLE, "L2-A_W": ANALYSIS_ROLE}
            m4, d4, _ = auc_table(da, ["A_H", "A_W", "A_P", "A_CLW", "H", "W", "P", "L2"], [("L2", "A_H"), ("L2", "A_W")],
                                  N_BOOT, subset=sub, roles=ar)
            for t in (m4, d4):
                t["era5_status"] = era5_info.get("status", "n/d")
                t["era5_coverage_main_rows"] = len(da) / len(df)
            mets.append(m4)
            difs.append(d4)
    for var in STRATA:
        for val, idx in df.groupby(var).groups.items():
            s = df.loc[idx].reset_index(drop=True)
            if s["y"].nunique() < 2:
                continue
            ms_, ds_, _ = auc_table(s, MAIN_SYSTEMS, PRIMARY_PAIRS + CONTROL_PAIRS, N_BOOT_STRATA, subset=f"{var}={val}")
            ms_["stratum_var"], ds_["stratum_var"] = var, var
            ms_["stratum"], ds_["stratum"] = str(val), str(val)
            mets.append(ms_)
            difs.append(ds_)
    met = pd.concat(mets, ignore_index=True)
    dif = pd.concat(difs, ignore_index=True)
    from awr.verify import benjamini_hochberg, brier, reliability_table

    sec = (dif["role"] == "secondary") & dif["minimum_sample_met"].astype(bool)
    dif["bh_reject_q05"] = False
    if sec.any():
        dif.loc[sec, "bh_reject_q05"] = benjamini_hochberg(dif.loc[sec, "p_boot"].to_numpy(), 0.05)
    met.to_csv(outdir / "metrics.csv", index=False)
    dif.to_csv(outdir / "paired_differences.csv", index=False)
    met.loc[met["subset"].str.contains("=")].to_csv(outdir / "by_stratum.csv", index=False)
    ap = met.loc[met["subset"].str.startswith("airport_group=") & met["minimum_sample_met"].astype(bool)]
    ap.groupby("level")["auc"].mean().rename("mean_of_airport_aucs").reset_index().to_csv(
        outdir / "mean_of_strata.csv", index=False)
    pd.concat([I.roc_points(df[k], df["y"]).assign(level=k) for k in MAIN_SYSTEMS], ignore_index=True).to_csv(
        outdir / "roc.csv", index=False)
    pd.DataFrame([{"level": k, "podn": t, "pody": I.pody_at_podn(df[k], df["y"], t)} for k in MAIN_SYSTEMS
                  for t in PODN_FIXED]).to_csv(outdir / "pody_at_podn.csv", index=False)
    rel, bri = [], []
    for k in ("C_EU", "L1", "L2"):
        rel.append(reliability_table(df[k].to_numpy(), df["y"].to_numpy()).assign(level=k))
        bri.append({"level": k, "brier_inside_iagos_sample": brier(df[k].to_numpy(), df["y"].to_numpy()),
                    "mean_forecast": float(df[k].mean()), "yes_fraction_in_sample": float(df["y"].mean())})
    pd.concat(rel).assign(note="inside the IAGOS sample only").to_csv(outdir / "reliability_in_sample.csv", index=False)
    pd.DataFrame(bri).to_csv(outdir / "brier_in_sample.csv", index=False)
    cc = c.loc[(c["valid_time"] >= E.PRIMARY_START) & (c["valid_time"] < E.PRIMARY_END)]
    cc.groupby(["year", "airport_group", "phase", "cls"]).size().rename("layers").reset_index().to_csv(
        outdir / "counts.csv", index=False)
    canaries(df, outdir, seed=7)
    manifest(c, df, outdir, n_layers)
    prim = dif.loc[(dif["event"] == "sat") & (dif["subset"] == "all")].set_index("pair")
    diffs = {k: {kk: float(prim.loc[k, kk]) for kk in ("d", "lo", "hi", "frac_a_better")} | {"verdict": prim.loc[k, "verdict"]}
             for k in ["L2-C_EU", "L2-P", "L2-H", "L2-W", "L1-C_EU", "L1-P", "L1-H", "L1-W"]}
    dura = dif.loc[(dif["event"] == "sat_dura") & (dif["subset"] == "all")].set_index("pair")
    aucs = met.loc[(met["event"] == "sat") & (met["subset"] == "all")].set_index("level")
    summary = {
        "stage": "final (proxy verification)",
        "truth": E.PROXY_NAME,
        "n_cases": len(df), "n_yes": int(df["y"].sum()), "n_no": int((1 - df["y"]).sum()),
        "n_profiles": int(df["profile"].nunique()), "n_weeks": int(df["block"].nunique()),
        "first_valid": str(df["valid_time"].min()), "last_valid": str(df["valid_time"].max()),
        "airports": sorted(df["airport"].value_counts().head(8).index.tolist()),
        "minimum_sample": ms,
        "auc": {k: {"auc": float(aucs.loc[k, "auc"]), "lo": float(aucs.loc[k, "lo"]), "hi": float(aucs.loc[k, "hi"])}
                for k in aucs.index},
        "differences_sat": diffs,
        "controls_sat_dura": {k: {kk: float(dura.loc[k, kk]) for kk in ("d", "lo", "hi")} | {"verdict": dura.loc[k, "verdict"]}
                              for k in ("L2-H", "L2-W")},
        "headline": headline(diffs, ms["met"]),
        "verdict_allowed": bool(ms["met"]),
        "label_C_EU": RETRO,
        "era5": era5_info,
    }
    if ch is not None and trva is not None:
        summary["refit"] = refit_eval(c, ch, trva, outdir)
    if sens:
        sensitivities(fr, outdir, assemble_fn)
    (outdir / "summary.json").write_text(json.dumps(summary, indent=1, default=float))
    if preds_path is not None:
        keep = ["layer_id", "profile", "airport", "airport_group", "phase", "band", "box", "lat", "lon", "valid_time",
                "issue_time", "block", "group", "y", *MAIN_SYSTEMS, "D", "E0"]
        df[keep].to_parquet(preds_path, index=False)
    return summary


def canaries(df: pd.DataFrame, outdir: Path, seed: int) -> None:
    """(a) truth shuffled within the C_EU stratum (band x airport group x month): L2 should fall towards C_EU;
    (b) each case scored with the L2 forecast of another day, same airport group and layer: the AUC should fall."""
    rng = np.random.default_rng(seed)
    rows = [{"canary": "reference: L2 and C_EU on the primary rows", "auc_L2": I.weighted_auc(df["L2"], df["y"]),
             "auc_C_EU": I.weighted_auc(df["C_EU"], df["y"])}]
    key = df["band"].astype(str) + "|" + df["airport_group"].astype(str) + "|" + df["valid_time"].dt.month.astype(str)
    ys = df.groupby(key)["y"].transform(lambda s: rng.permutation(s.to_numpy()))
    rows.append({"canary": "truth shuffled within the C_EU stratum", "auc_L2": I.weighted_auc(df["L2"], ys),
                 "auc_C_EU": I.weighted_auc(df["C_EU"], ys), "expect": "L2 falls towards C_EU"})
    day = df["valid_time"].dt.floor("D")
    other = np.full(len(df), np.nan)
    for _, idx in df.groupby([df["airport_group"], df["p_case"] if "p_case" in df else df["band"]]).groups.items():
        idx = np.asarray(list(idx))
        for i in idx:
            cand = idx[day.iloc[idx].to_numpy() != day.iloc[i]]
            if len(cand):
                other[i] = df["L2"].iloc[rng.choice(cand)]
    ok = np.isfinite(other)
    rows.append({"canary": "L2 forecast of another day, same airport group and layer",
                 "auc_L2": I.weighted_auc(other[ok], df["y"].to_numpy()[ok]),
                 "auc_L2_same_rows_true": I.weighted_auc(df["L2"].to_numpy()[ok], df["y"].to_numpy()[ok]), "expect": "falls",
                 "n": int(ok.sum())})
    pd.DataFrame(rows).to_csv(outdir / "canaries.csv", index=False)


def manifest(c: pd.DataFrame, df: pd.DataFrame, outdir: Path, n_layers: dict) -> None:
    """Funnel layers -> eligible -> cases -> paired -> same rows, and losses by cause (GEFS, ICIP, ERA5)."""
    p = c.loc[(c["valid_time"] >= E.PRIMARY_START) & (c["valid_time"] < E.PRIMARY_END)]
    sat = p.loc[p["sat"].notna()]
    rows = [
        ("funnel", "layers 400-850 hPa read (all dates, all boxes)", n_layers["all"]),
        ("funnel", "layers whose centre is in a box", n_layers["box"]),
        ("funnel", "cases within +-1 h of a valid time, valid 2023-02-01..2024-12-31", len(p)),
        ("funnel", "of which SAT yes or no (rules 2 / 4)", len(sat)),
        ("funnel", "SAT cases with all 31 members at both levels (GEFS)", int(((sat["n_members"] == 31) & (sat["n_rhw"] == 31)).sum())),
        ("funnel", "same rows of the main table", len(df)),
        ("GEFS", "requested (SAT cases)", len(sat)),
        ("GEFS", "lost: run or cell missing (404)", int((sat["cell_found"] != 1).sum())),
        ("GEFS", "lost: fewer than 31 members (level absent or below terrain)", int(((sat["cell_found"] == 1) & (sat["n_members"] < 31)).sum())),
        ("GEFS", "below the control's surface pressure at 850 hPa (825 hPa layer)", int(((sat["p_case"] == 825) & (sat["psfc_hpa"] < 850)).sum())),
        ("ICIP", "missing flag set (p > 800 hPa or terrain; part of the frozen models)", int((df["N_mean"].isna()).sum())),
        ("surface", "surface pressure missing", int(sat["psfc_hpa"].isna().sum())),
        ("time", "max |layer time - valid time| (min)", float(p["dt_min"].abs().max())),
        ("purge", "cases purged at the single-partition boundaries (all events)", int(c["purged_single"].sum())),
    ]
    if "era5_found" in df:
        f = df["era5_found"].astype("boolean").fillna(False).astype(bool)
        rows += [("ERA5", "main-table rows with an ERA5 point", int(f.sum())),
                 ("ERA5", "lost: not in the snapshot or no grid point", int((~f).sum())),
                 ("ERA5", "max |layer time - ERA5 hour| (min)", float(df["era5_lag_min"].abs().max()))]
    pd.DataFrame(rows, columns=["system", "item", "value"]).to_csv(outdir / "extraction_manifest.csv", index=False)


def refit_eval(c: pd.DataFrame, ch: dict, trva: pd.DataFrame, outdir: Path) -> dict:
    """Secondary, retrospective, descriptive (single partition): the development choices refit on exactly the
    pinned development rows (train + validation) and scored on 2024-09..12 against the frozen L2 on the same
    rows."""
    d = refit_frame(c)
    te = split_single(d, TOL_PRIMARY_H)["test"]
    m = fit_refit(trva, ch)
    pr = predict_refit(m, te, ch)
    te = te.assign(**{k: pr[k].to_numpy() for k in pr})
    te = te.loc[np.isfinite(te["L2"])].reset_index(drop=True)
    deliv = ch["delivered"]["level"]
    lev = ["L2", "C_EU", "R1", "R2", "R3", "R4"]
    met, dif, _ = auc_table(te, lev, [(deliv, "L2"), ("R1", "L2")], N_BOOT, subset="refit test 2024-09..12",
                            event="sat")
    for t in (met, dif):
        t["label"] = RETRO
        t["note"] = "secondary, descriptive (single partition: no verdict)"
    dif["verdict"] = "descriptive (single partition)"
    met.to_csv(outdir / "refit_metrics.csv", index=False)
    dif.to_csv(outdir / "refit_differences.csv", index=False)
    rows = [{"origin": "single partition", "train": "2022-04..2024-04", "validation": "2024-05..2024-08",
             "test": "2024-09..2024-12", "setting": k, "value": json.dumps(v, default=float), "label": RETRO}
            for k, v in ch.items() if k.startswith("R") or k == "delivered"]
    pd.DataFrame(rows).to_csv(outdir / "rolling_choices.csv", index=False)
    r = dif.set_index("pair")
    return {"n_test": len(te), "n_test_yes": int(te["y"].sum()), "n_trainval": len(trva), "delivered": deliv,
            "auc": met.set_index("level")["auc"].to_dict(),
            "diff_delivered_minus_L2": {kk: float(r.loc[f"{deliv}-L2", kk]) for kk in ("d", "lo", "hi")},
            "minimum_sample": E.minimum_sample(te), "label": RETRO}


def sensitivities(fr: dict, outdir: Path, assemble_fn) -> None:
    rows = []
    for name, tkw, okw in sens_variants():
        tol = okw.get("tol", TOL_PRIMARY_H)
        fixed = fr["logit_C_train_mean"] if okw.get("logit_c_fixed") else None
        c = assemble_fn(tol, tkw, fixed)
        d = event_frame(c, "sat", start=okw.get("start", E.PRIMARY_START))
        if d["y"].nunique() < 2:
            continue
        m, dd, _ = auc_table(d, MAIN_SYSTEMS, PRIMARY_PAIRS + CONTROL_PAIRS, N_BOOT, subset=name)
        for _, r in m.iterrows():
            rows.append({"sensitivity": name, "kind": "AUC", "name": r["level"], "value": r["auc"], "lo": r["lo"],
                         "hi": r["hi"], "n": r["n"], "n_yes": r["n_yes"],
                         "minimum_sample_met": r["minimum_sample_met"], "verdict": ""})
        for _, r in dd.iterrows():
            rows.append({"sensitivity": name, "kind": "difference", "name": r["pair"], "value": r["d"], "lo": r["lo"],
                         "hi": r["hi"], "n": r["n"], "n_yes": r["n_yes"],
                         "minimum_sample_met": r["minimum_sample_met"], "verdict": r["verdict"]})
        log.info("sensitivity %s done", name)
    c = assemble_fn(TOL_PRIMARY_H, None, None)
    d = event_frame(c, "sat")
    for k in ("ens_pot_mean", "W", "ens_rhw_mean"):
        rows.append({"sensitivity": "nearest cell", "kind": "AUC (raw score)", "name": k,
                     "value": I.weighted_auc(d[k], d["y"]), "n": len(d)})
        rows.append({"sensitivity": "maximum over 3 x 3 cells", "kind": "AUC (raw score)", "name": k,
                     "value": I.weighted_auc(d[f"nb_max_{k}"], d["y"]), "n": len(d)})
    pd.DataFrame(rows).to_csv(outdir / "sensitivities.csv", index=False)
    pd.DataFrame(rows).assign(stage="final").to_csv(outdir / "experiments.csv", index=False)


# ============================================================================== synthetic dry run
def synthetic_cases(seed: int = 99, n_groups: int = 900, tol: float = TOL_PRIMARY_H, truth_kw=None,
                    logit_c_fixed=None) -> pd.DataFrame:
    """A fully synthetic assembled-cases frame with the columns of :func:`assemble` (+ ERA5): random
    geometry, random scores, random labels.  Reads no file."""
    rng = np.random.default_rng(seed + int(10 * tol) + (7 if truth_kw else 0))
    days = pd.date_range("2022-04-02", "2024-12-28", freq="D", tz="UTC")
    rows = []
    for g in range(n_groups):
        day = days[rng.integers(len(days))]
        k = int(rng.integers(3, 12))
        lead = int(rng.choice([24, 30, 36, 42, 48]))
        valid = day + pd.Timedelta(hours=int(rng.choice([0, 6, 12, 18])))
        for j in range(k):
            rows.append({"group": g, "flight": f"F{g:05d}", "profile": f"F{g:05d}_{j % 2}", "valid_time": valid,
                         "lead_h": lead, "p_case": float(rng.choice(np.arange(425, 850, 50))),
                         "phase": "AD"[j % 2], "airport": rng.choice(["MAD", "BCN", "LIS", "CDG", "FRA", "ORY"]),
                         "box": rng.choice(["iberia", "france"])})
    c = pd.DataFrame(rows)
    n = len(c)
    c["layer_id"] = np.arange(n)
    c["init_time"] = c["valid_time"].dt.floor("D") - pd.to_timedelta(np.where(c["lead_h"] >= 48, 48, 24), unit="h")
    c["issue_time"] = c["valid_time"] - pd.Timedelta(hours=18)
    c["dt_min"] = rng.uniform(-60 * tol, 60 * tol, n)
    c["time"] = c["valid_time"] + pd.to_timedelta(c["dt_min"], unit="m")
    c["airport_group"] = c["airport"].where(c["airport"].isin(E.AIRPORT_GROUPS), "other")
    c["band"] = np.where(c["p_case"] >= 700, "low", np.where(c["p_case"] >= 550, "mid", "high"))
    c["lat"], c["lon"] = rng.uniform(36, 51, n), rng.uniform(-9, 9, n)
    c["block"] = c["valid_time"].dt.strftime("%G-%V")
    c["purged_single"] = False
    c["dev_flight"] = c["time"] < DEV_CUT
    c["cls"] = "synthetic"
    c["rule"] = 0
    p = 0.06 + 0.04 * (truth_kw is not None)
    for ev in E.EVENTS:
        y = (rng.random(n) < p).astype(float)
        y[rng.random(n) < 0.1] = np.nan
        c[ev] = y
        c[f"C_EU_{ev}"] = rng.uniform(0.01, 0.2, n)
    c["n_members"], c["n_rhw"], c["cell_found"] = 31, 31, 1
    c["psfc_hpa"] = rng.uniform(900, 1030, n)
    for col in ("ens_pot_mean", "ens_pot_sd", "ens_f_sp1", "ens_f_sp2", "ens_rhw_mean", "W", "ens_icip_mean",
                "ctrl_icip", "ctrl_sp"):
        c[col] = rng.random(n)
    for col in ("ens_pot_mean", "W", "ens_rhw_mean"):
        c[f"nb_max_{col}"] = c[col] + 0.1 * rng.random(n)
    c["icip_missing"] = (c["p_case"] > I.ICIP_P_MAX_HPA).astype(float)
    c["ens_icip_mean0"] = c["ens_icip_mean"].where(c["icip_missing"] == 0, 0.0)
    c["p_hpa"] = c["p_case"]
    c["logit_C"] = logit_c_fixed if logit_c_fixed is not None else rng.normal(-2, 0.3, n)
    c["L1"], c["L2"] = rng.random(n), rng.random(n)
    add_reference_columns(c)
    c["era5_found"] = True
    c["era5_lag_min"] = rng.uniform(-30, 30, n)
    for col in ("A_H", "A_W", "A_P", "A_CLW"):
        c[col] = rng.random(n)
    return c


SYNTH_CHOICES = {"R1": {"l2": 0.01}, "R2": {"max_depth": 2, "min_samples_leaf": 20, "n_iter": 20},
                 "R3": {"hidden": [16], "epochs": 3}, "R4": {"rule": "simple mean", "weights": [1 / 3, 1 / 3, 1 / 3]},
                 "delivered": {"level": "R1"}}


def dry_run(out: Path | None = None) -> dict:
    """The whole evaluation path of --final (tables, refit, sensitivities, canaries) on a fully synthetic
    frame (:func:`synthetic_cases`): no data file is read, nothing real can be revealed."""
    out = out or (DATA_DIR / "phase4_iagos_dryrun_synthetic")
    c = synthetic_cases()
    d = refit_frame(c)
    sp = split_single(d, TOL_PRIMARY_H)
    trva = pd.concat([sp["train"], sp["val"]], ignore_index=True)

    def again(tol, tkw, fixed):
        return synthetic_cases(tol=tol, truth_kw=tkw, logit_c_fixed=fixed)

    return evaluate(c, {"logit_C_train_mean": -2.0}, out, again, SYNTH_CHOICES, trva, {"all": len(c), "box": len(c)},
                    None, {"status": "synthetic"})


# ============================================================================== freeze (T4) and the gate
def env_pins() -> dict:
    return {"libraries": libs(), "platform": platform.platform(), "machine": platform.machine(),
            "executable": sys.executable}


def _norm(x):
    return json.loads(json.dumps(x, default=str))


def freeze(reason: str) -> dict:
    """T4: the protocol and every pin (code and its dependencies, settings, environment, inputs and caches,
    models and their link to the US reproduction).  A previous freeze is kept as
    ``frozen_iagos_protocol_v<N>.json`` and referenced by hash; a re-freeze needs a written ``reason``."""
    if OPENED.exists():
        raise SystemExit("the test was opened: the protocol is never re-frozen")
    rep = json.loads((RES / "reproduction.json").read_text())
    if not rep.get("passed") or "frozen_models_sha256" not in rep:
        raise SystemExit("frozen models not reproduced (run --reproduce)")
    bad = check_model_link({})
    if bad:
        raise SystemExit("; ".join(bad))
    prev = None
    if FROZEN.is_file():
        if not reason:
            raise SystemExit("a protocol freeze exists: a re-freeze needs --reason")
        old = json.loads(FROZEN.read_text())
        v = int(old.get("version", 1))
        keep = RES / f"frozen_iagos_protocol_v{v}.json"
        if not keep.exists():
            keep.write_bytes(FROZEN.read_bytes())
        prev = {"file": keep.name, "sha256": sha(keep, 64), "version": v}
    version = (prev["version"] + 1) if prev else 1
    fr = {
        "version": version,
        "frozen_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "supersedes": prev,
        "reason": reason,
        "settings": frozen_settings(),
        "iberian_box_value": list(E.IBERIAN_BOX),
        "decisions": {
            "T0 tolerance": "+-1 h kept: the minimum sample is met with +-1 h on all valid times 2023-02..2024-12 "
                            "(counts by window were removed from inventory.csv; see the exposure register)",
            "T0 refit": "single partition (descriptive): 178 fit-eligible SAT yes before 2024-03-01 < 200",
            "T2 thresholds": "0.95 / 0.80 are a design decision, not an instrument property: no uncertainty of the "
                             "IAGOS hygrometer was found for these warm sensor temperatures (Neis et al. 2015: 5 % RHL "
                             "for sensor temperatures -40..0 degC; Helten et al. 1998, abstract: +-4 % RH, middle "
                             "troposphere); variants 0.90 and 1.00 are published next to the primary",
            "T2 time constant": "layers stay 50 hPa. tau = exp(30 - 0.1033 Tsensor) (Neis et al. 2015) was fitted "
                                "for 233-273 K; at the 5th / 1st percentile of the in-window stagnation temperature "
                                "(-1.8 / -5.4 degC, inside the range) it gives 7.2 / 10.4 s, against a layer traverse "
                                "time of 40 / 28 s (5th / 1st percentile, median 80 s). The median (7.0 degC, 2.9 s) "
                                "is an extrapolation above 273 K and is not used as evidence",
            "physical separation": f"development flights = every profile sample before {DEV_CUT}; only their "
                                   "humidity is read before --final (truth_dev.parquet)",
            "E3 ERA5": "final data only (expver 0001, missing rejected); requests <= 6000 fields; reference A is "
                       "read from a pinned snapshot with status complete / partial / n/d, never a verdict",
        },
        "logit_C_train_mean": rep["logit_C_train_mean"],
        "reproduction_sha256": sha(RES / "reproduction.json", 64),
        "pins": {
            "code": code_pins(),
            "work": {n: sha(WORK / n, 64) for n in PINNED_WORK},
            "results": {n: sha(RES / n, 64) for n in PINNED_RES},
            "phase4_frozen_choices": sha(FROZEN_P4, 64),
            "protocol_doc": sha(REPO / "docs" / "phase4_iagos_protocol.md", 64),
            "environment": env_pins(),
        },
    }
    FROZEN.write_text(json.dumps(fr, indent=1, default=str))
    log.info("protocol frozen (version %d) -> %s", version, FROZEN)
    return fr


def final_guard() -> dict:
    """Every pin is checked on the bytes that will be consumed, before any label is deserialized and before
    the reservation; returns the frozen protocol or stops."""
    if OPENED.exists():
        raise SystemExit("the IAGOS test was already opened (results/phase4/iagos/test_opened.json)")
    if not FROZEN.is_file():
        raise SystemExit("no frozen_iagos_protocol.json: freeze the protocol (T4) first")
    _VAULT.clear()
    _VAULT[FROZEN] = FROZEN.read_bytes()
    fr = json.loads(_VAULT[FROZEN])
    pins, bad = fr.get("pins") or {}, []
    if not pins:
        raise SystemExit("the frozen protocol has no pins (version 1): re-freeze")
    now = code_pins()
    bad += [f"code {k}" for k in set(now) | set(pins["code"]) if now.get(k) != pins["code"].get(k)]
    if _norm(frozen_settings()) != _norm(fr["settings"]):
        bad.append("protocol settings")
    if list(E.IBERIAN_BOX) != fr["iberian_box_value"]:
        bad.append("IBERIAN_BOX")
    if _norm(env_pins()["libraries"]) != _norm(pins["environment"]["libraries"]):
        bad.append("library versions")
    bad += _load_vault(fr)
    if bad:
        _VAULT.clear()
        raise SystemExit(f"--final refused before reading any label; mismatches: {sorted(bad)}")
    bad = check_model_link(fr)  # from the verified bytes
    if bad:
        raise SystemExit("; ".join(bad))
    return fr


def reserve(fr: dict):
    """Atomic, exclusive reservation of the single opening (``test_opened.json`` with ``O_CREAT | O_EXCL``),
    after :func:`final_guard`; only then the access object for the reserved L2 bytes is granted."""
    token = {"reserved_at": datetime.now(UTC).isoformat(timespec="seconds"), "pid": os.getpid(),
             "frozen_protocol_sha256": hashlib.sha256(_VAULT[FROZEN]).hexdigest(), "frozen_version": fr.get("version"),
             "development_pins_sha256": hashlib.sha256(_VAULT[DEV_PINS]).hexdigest(),
             "era5_snapshot_sha256": hashlib.sha256(_VAULT[ERA5_SNAPSHOT]).hexdigest(),
             "n_reserved_files": len(_RESERVED_PATHS), "code": code_pins(), "status": "reserved",
             "note": "first formal scoring against real labels of the reserved period (not a strictly blind opening)"}
    try:
        fd = os.open(OPENED, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError:
        raise SystemExit("the IAGOS test was already opened or reserved") from None
    with os.fdopen(fd, "w") as fh:
        json.dump(token, fh, indent=1)
    return E._grant_truth("reserved", _RESERVED_PATHS), token


def final_stage() -> dict:
    fr = final_guard()
    access, token = reserve(fr)
    samples = load_samples("final", access)
    lay_all = rd_parquet(WORK / "layers.parquet", columns=["box"])
    n_layers = {"all": len(lay_all), "box": int((lay_all["box"] != "").sum())}
    era5_info = rd_json(ERA5_SNAPSHOT)

    def again(tol, tkw, fixed):
        return attach_era5(assemble(samples, tol, tkw, dev_only=False, frozen=True, logit_c_fixed=fixed))

    c = again(TOL_PRIMARY_H, None, None)
    ch = rd_json(RES / "development" / "development_choices.json")
    tv = rd_parquet(DEV_DIR / "dev_frame.parquet")
    s = evaluate(c, fr, RES, again, ch, tv, n_layers, WORK / "final_predictions.parquet", era5_info)
    token.update(status="completed", completed_at=datetime.now(UTC).isoformat(timespec="seconds"),
                 summary_sha256=sha(RES / "summary.json", 64))
    OPENED.write_text(json.dumps(token, indent=1))
    log.info("final: %s", json.dumps({k: s[k] for k in ("n_cases", "n_yes", "headline")}))
    return s


def era5_status(planned: set, requests: dict, rows: pd.DataFrame, primary_layers: pd.Series) -> tuple[dict, pd.DataFrame]:
    """Snapshot of reference A: a request counts only if its expver was checked on both datasets and its rows
    hash to the manifest; anything else is declared (excluded, unverified or missing).  Coverage is always
    published, also with no rows."""
    from awr.sources import era5_points as A

    used, excluded, unverified = [], {}, []
    for k, e in requests.items():
        if k in SUPERSEDED_ERA5 or k not in planned:
            excluded[k] = SUPERSEDED_ERA5.get(k, "not in the current request plan")
            continue
        if not A.entry_complete(e):
            unverified.append(k)
            continue
        A.check_final(e["expver_pl"])
        A.check_final(e["expver_sl"])
        r = rows.loc[rows["request"] == k].drop(columns=[c for c in ("_r",) if c in rows])
        if len(r) != e["n_rows"] or A.rows_sha256(r) != e["rows_sha256"]:
            unverified.append(k)
            continue
        used.append(k)
    keep = rows.loc[rows["request"].isin(used)] if len(rows) else rows
    found = set(keep.loc[keep["era5_found"].astype(bool), "layer_id"]) if len(keep) else set()
    cov = float(primary_layers.isin(found).mean()) if len(primary_layers) else 0.0
    missing = sorted(planned - set(used))
    status = "n/d" if not found else ("complete" if not missing and cov == 1.0 else "partial")
    return ({"status": status, "coverage_primary_case_layers": cov, "n_primary_case_layers": int(len(primary_layers)),
             "n_layers_with_era5": len(found), "requests_planned": len(planned), "requests_used": len(used),
             "requests_missing_or_unverified": missing, "requests_unverified": sorted(unverified),
             "requests_excluded": excluded, "expver": "0001 only, checked on pressure levels and surface separately"},
            keep)


def check_dev_manifest(src: Path) -> dict:
    """The development folder holds exactly the manifest, the frozen protocol and :data:`DEV_FILES`; the
    manifest names exactly those files and the frozen protocol it was made under; that protocol pins the
    code running now.  Returns the verified bytes ({name: bytes}); nothing is deserialized before."""
    man = json.loads((src / "dev_manifest.json").read_bytes())
    if set(man["files"]) != set(DEV_FILES):
        raise SystemExit(f"development manifest must list exactly {sorted(DEV_FILES)}: nothing read")
    extra = {p.name for p in src.iterdir()} - {*DEV_FILES, "dev_manifest.json", FROZEN.name}
    if extra:
        raise SystemExit(f"unexpected files in the development folder: {sorted(extra)}")
    fb = verified(src / FROZEN.name, man["frozen_protocol_sha256"], "frozen protocol copy")
    fr = json.loads(fb)
    now = code_pins()
    bad = [k for k, v in fr["pins"]["code"].items() if now.get(k) != v]
    if bad:
        raise SystemExit(f"code differs from the frozen protocol: {bad}")
    return {n: verified(src / n, h, n) for n, h in man["files"].items()}


def _load_vault(fr: dict) -> list[str]:
    """Read every artifact --final consumes once into memory, hash those bytes and compare them with the
    freeze, the development pins, the ERA5 snapshot and the custody manifest of the reserved L2 files (no
    humidity is deserialized).  Returns the mismatches; the bytes stay in :data:`_VAULT`."""
    bad = []

    def put(path: Path, expected: str | None, what: str) -> bytes | None:
        try:
            b = path.read_bytes()
        except OSError:
            bad.append(f"{what} missing")
            return None
        if expected is not None and hashlib.sha256(b).hexdigest() != expected:
            bad.append(what)
        _VAULT[path] = b
        return b

    pins = fr["pins"]
    for n, h in pins["work"].items():
        put(WORK / n, h, f"work {n}")
    for n, h in pins["results"].items():
        put(RES / n, h, f"results {n}")
    put(FROZEN_P4, pins["phase4_frozen_choices"], "phase-4 frozen choices")
    put(REPO / "docs" / "phase4_iagos_protocol.md", pins["protocol_doc"], "protocol document")
    dpb = put(DEV_PINS, None, "development pins")
    if dpb is not None:
        dp = json.loads(dpb)
        if dp["frozen_protocol_sha256"] != hashlib.sha256(_VAULT[FROZEN]).hexdigest():
            bad.append("development pinned under another freeze")
        for n, h in dp["results"].items():
            put(RES / "development" / n, h, f"development {n}")
        for n, h in dp["dev_files"].items():
            put(DEV_DIR / n, h, f"development frame {n}")
    esb = put(ERA5_SNAPSHOT, None, "ERA5 snapshot")
    if esb is not None:
        put(WORK / "era5_snapshot.parquet", json.loads(esb)["snapshot_sha256"], "ERA5 snapshot parquet (changed)")
    if WORK / "reserved_manifest.json" in _VAULT:
        man = json.loads(_VAULT[WORK / "reserved_manifest.json"])
        _RESERVED_PATHS.clear()
        for f, e in man["flights"].items():
            if "chosen" not in e:
                continue
            p = RESERVED_DIR / e["chosen"]
            try:
                os.chmod(p, 0o400)
                put(p, e["files"][e["chosen"]], f"reserved L2 of flight {f}")
            except OSError:
                bad.append(f"reserved L2 of flight {f} missing")
            finally:
                if p.exists():
                    os.chmod(p, 0o000)
            _RESERVED_PATHS.append(str(p))
    return bad


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--build", action="store_true")
    g.add_argument("--inventory-files", action="store_true")
    g.add_argument("--features", action="store_true")
    g.add_argument("--reproduce", action="store_true")
    g.add_argument("--custody-reserved", action="store_true", help="move the reserved L2 files into custody")
    g.add_argument("--build-dev-truth", action="store_true")
    g.add_argument("--freeze", action="store_true", help="T4 (re-freeze needs --reason)")
    g.add_argument("--develop-prepare", action="store_true")
    g.add_argument("--develop-run", type=Path, metavar="DIR")
    g.add_argument("--pin-development", action="store_true")
    g.add_argument("--dry-run", action="store_true", help="the evaluation path on synthetic data only")
    g.add_argument("--era5", action="store_true", help="E3: ERA5 at the case layers (serial, resumable)")
    g.add_argument("--era5-snapshot", action="store_true")
    g.add_argument("--final", action="store_true", help="verify every pin, reserve, open the test once")
    ap.add_argument("--reason", default="", help="written reason of a re-freeze")
    ap.add_argument("--out", type=Path, default=RES / "development")
    ap.add_argument("--reps", type=int, default=None, help="learning-curve repetitions (0: none; default: plan)")
    a = ap.parse_args(argv)
    setup_logging()
    try:
        os.nice(10)
    except OSError:
        pass
    RES.mkdir(parents=True, exist_ok=True)
    if a.build:
        build()
    elif a.inventory_files:
        inventory_files()
    elif a.features:
        features()
    elif a.reproduce:
        reproduce()
    elif a.custody_reserved:
        custody_reserved()
    elif a.build_dev_truth:
        build_dev_truth()
    elif a.freeze:
        freeze(a.reason)
    elif a.develop_prepare:
        develop_prepare()
    elif a.develop_run:
        develop_run(a.develop_run, a.out, a.reps)
    elif a.pin_development:
        pin_development()
    elif a.dry_run:
        dry_run()
    elif a.era5:
        era5()
    elif a.era5_snapshot:
        era5_snapshot()
    elif a.final:
        final_stage()


if __name__ == "__main__":
    main()

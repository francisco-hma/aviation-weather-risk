"""Phase 7, block M3: command line of the rolling-origin runs (plan v4, sections 6 and 7).

``python -m awr.m3_run`` with:

* ``build wind|fog``      -- the case frame of the risk (``$AWR_DATA_DIR/phase7/m3/frame_<risk>.parquet``);
* ``run wind|fog ID ...`` -- the three grids and the final refit of candidates (``V1`` ... ``V6``, ``N1`` ... ``N6``);
  one output file per candidate, so a run can be repeated, resumed and split between processes (at most two
  heavy ones, with >= 1.5 GB of free RAM and >= 2 GB of free disk checked before each candidate);
* ``combine wind|fog``    -- V8 / N7 (equal mean of the two candidates of smallest paired loss among V1..V6 / N1..N6);
* ``collect``             -- ``results/phase7/m3/experiments.csv`` and the check against the E7 inventory;
* ``status``              -- what is done.

Nothing here freezes anything: ``frozen_choices.json`` is closed by M4 and reviewed by the coordinator (G3).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pickle
import shutil
import subprocess
import time
from pathlib import Path

import pandas as pd

from awr import contrasts as ct
from awr import custody as cu
from awr import m3_models as mm
from awr.config import DATA_DIR
from awr.m3_origin import Candidate, candidate_grid, default_index, run_candidate

REPO = Path(__file__).resolve().parent.parent
RESULTS = REPO / "results" / "phase7" / "m3"
M3_DIR = DATA_DIR / "phase7" / "m3"
WIND_IDS = ("V1", "V2", "V3", "V4", "V5", "V6")
FOG_IDS = ("N1", "N2", "N3", "N4", "N5", "N6")
COMBINED = {"wind": "V8", "fog": "N7"}
LEARNER_OF = {"V1": "logit", "V2": "logit", "V3": "logit", "V4": "logit", "V5": "hgb", "V6": "mlp",
              "N1": "logit", "N2": "logit", "N3": "logit", "N4": "logit", "N5": "hgb", "N6": "mlp"}
MIN_RAM_GB, MIN_DISK_GB = 1.5, 2.0


# =========================================================================== resources
def free_ram_gb() -> float:
    """Free + inactive + speculative + purgeable memory of macOS (``vm_stat``), in GB."""
    out = subprocess.run(["vm_stat"], capture_output=True, text=True, check=True).stdout
    page = int(out.split("page size of")[1].split("bytes")[0])
    pages = 0
    for line in out.splitlines():
        for key in ("Pages free", "Pages inactive", "Pages speculative", "Pages purgeable"):
            if line.startswith(key):
                pages += int(line.split(":")[1].strip().rstrip("."))
    return pages * page / 1e9


def free_disk_gb(path: Path = DATA_DIR) -> float:
    return shutil.disk_usage(path).free / 1e9


def check_resources(wait_s: int = 900, log=print) -> None:
    """Wait (up to ``wait_s``) until >= 1.5 GB of RAM and >= 2 GB of disk are free; raise otherwise."""
    t0 = time.time()
    while True:
        ram, disk = free_ram_gb(), free_disk_gb()
        if ram >= MIN_RAM_GB and disk >= MIN_DISK_GB:
            return
        if time.time() - t0 > wait_s:
            raise RuntimeError(f"not enough resources: {ram:.2f} GB RAM, {disk:.2f} GB disk")
        log(f"waiting for resources: {ram:.2f} GB RAM, {disk:.2f} GB disk")
        time.sleep(30)


# =========================================================================== registry
def candidates(risk: str) -> dict[str, Candidate]:
    """The closed table of candidates (plan 7.1 and 7.2) with their grids (``awr.fog_models.GRIDS``)."""
    out = {}
    if risk == "wind":
        airports = tuple(ct.WIND_AIRPORTS)
        for cid in WIND_IDS:
            ln = LEARNER_OF[cid]
            if cid in ("V1", "V2", "V3", "V4"):
                fac = lambda cfg, cid=cid: mm.WindLogit(mm.WIND_COLUMNS[cid], cfg)
            elif cid == "V5":
                fac = lambda cfg: mm.WindHGB(mm.WIND_COLUMNS["V4"], cfg, airports)
            else:
                fac = lambda cfg: mm.WindNet(mm.WIND_COLUMNS["V4"], cfg)
            out[cid] = Candidate(cid, "wind", ln, candidate_grid(ln), mm.DEFAULTS[ln], fac, "o", airports)
    else:
        from awr import m3_fog as mf

        airports = tuple(mf.FAMILY_SITES)
        for cid in FOG_IDS:
            ln = LEARNER_OF[cid]
            if cid == "N1":
                fac = lambda cfg: mm.FogLogit("N1", cfg, sites=list(mf.SITES17))
            elif cid in ("N2", "N3", "N4"):
                fac = lambda cfg, cid=cid: mm.FogLogit(cid, cfg)
            elif cid == "N5":
                fac = lambda cfg: mm.FogHGB(cfg)
            else:
                fac = lambda cfg: mm.FogNetModel(cfg)
            out[cid] = Candidate(cid, "fog", ln, candidate_grid(ln), mm.DEFAULTS[ln], fac, "v800", airports)
    for c in out.values():
        default_index(c.grid, c.default)  # the 2022 default must be a grid configuration
    return out


# =========================================================================== files
def frame_path(risk: str) -> Path:
    return M3_DIR / f"frame_{risk}.parquet"


def cand_path(risk: str, cid: str, what: str = "pred") -> Path:
    ext = {"pred": "parquet", "exp": "csv", "final": "pkl"}[what]
    return M3_DIR / f"{what}_{risk}_{cid}.{ext}"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_frame(risk: str) -> pd.DataFrame:
    return pd.read_parquet(frame_path(risk))


# =========================================================================== build
def cmd_build(args) -> int:
    M3_DIR.mkdir(parents=True, exist_ok=True)
    reader = cu.DevReader()
    if args.risk == "wind":
        from awr import m3_wind as mw

        frames = [mw.build_airport_frame(a, reader) for a in cu.NEW_AIRPORTS]
    else:
        from awr import m3_fog as mf

        desc = mf.site_descriptors()
        new, legacy = mf.NewSource(reader), None
        frames = []
        for a in mf.SITES17:
            if a in cu.NEW_AIRPORTS:
                src = new
            else:
                legacy = legacy or mf.LegacySource()
                src = legacy
            frames.append(mf.build_airport_frame(a, src, desc))
    df = pd.concat(frames, ignore_index=True)
    df.to_parquet(frame_path(args.risk), index=False)
    print(f"{args.risk}: {len(df)} cases -> {frame_path(args.risk)} (sha256 {sha256_file(frame_path(args.risk))[:16]})")
    return 0


# =========================================================================== final fit
def exportable(model):
    """The fitted final model in a form that pickles: the networks go as arrays (their torch classes are local
    to ``awr.fog_models``), everything else as it is."""
    if getattr(model, "kind", "") != "net":
        return model
    net = model.net
    state = [{k: v.detach().cpu().numpy() for k, v in n.state_dict().items()} for n in net.nets_]
    return {"kind": "net", "learner": type(model).__name__, "config": model.config, "epochs": model.epochs,
            "design": model.design, "hidden": net.hidden, "weight_decay": net.wd, "mean": net.mean_, "scale": net.scale_,
            "site_index": net.site_index_, "state_dicts": state}


def save_final(risk: str, cid: str, chosen: dict, model) -> Path:
    """The refit of 2020-2024 with the configuration chosen by the 2024 grid, plus its SHA-256 (the file is our
    own artefact: nothing is read back from it except by this code)."""
    path = cand_path(risk, cid, "final")
    with open(path, "wb") as fh:
        pickle.dump({"candidate": cid, "risk": risk, "chosen": chosen, "model": exportable(model)}, fh)
    path.with_suffix(".sha256").write_text(sha256_file(path) + "\n")
    return path


# =========================================================================== run
def cmd_run(args) -> int:
    reg = candidates(args.risk)
    frame = load_frame(args.risk)
    for cid in args.ids:
        if cid not in reg:
            raise SystemExit(f"unknown candidate {cid}")
        if cand_path(args.risk, cid).is_file() and not args.force:
            print(f"{args.risk} {cid}: done (use --force to repeat)")
            continue
        check_resources()
        t0 = time.time()
        res = run_candidate(frame, reg[cid], log=print)
        res["experiments"]["started_utc"] = pd.Timestamp.now("UTC").isoformat()
        res["predictions"].rename_axis("rid").reset_index().to_parquet(cand_path(args.risk, cid), index=False)
        res["experiments"].to_csv(cand_path(args.risk, cid, "exp"), index=False)
        save_final(args.risk, cid, res["chosen"], res["final_model"])
        print(f"{args.risk} {cid}: done in {(time.time() - t0) / 60:.1f} min; chosen {res['chosen']}")
    return 0


# =========================================================================== combine, collect, select
def cmd_combine(args) -> int:
    from awr import m3_select as ms

    rec = ms.combine(args.risk)
    print(json.dumps({k: v for k, v in rec.items() if k != "paired_loss_2023_2024"}, indent=1))
    return 0


E7_PATH = REPO / "results" / "phase7" / "g0" / "fit_inventory.csv"


def collect_experiments() -> pd.DataFrame:
    """Every candidate's experiments (``exp_*.csv``) in one table, wind then fog."""
    parts = []
    for risk, ids in (("wind", (*WIND_IDS, COMBINED["wind"])), ("fog", (*FOG_IDS, COMBINED["fog"]))):
        for cid in ids:
            p = cand_path(risk, cid, "exp")
            if p.is_file():
                parts.append(pd.read_csv(p))
    return pd.concat(parts, ignore_index=True)


def check_inventory(exp: pd.DataFrame, e7: pd.DataFrame | None = None) -> pd.DataFrame:
    """Compare the real evaluations and trainings per candidate with E7 (``fit_inventory.csv``).  The rows
    ``<id>[ajuste_final]`` of E7 are the final refits.  Returns a table with a ``match`` column."""
    e7 = pd.read_csv(E7_PATH) if e7 is None else e7
    rows = []
    for r in e7.itertuples():
        cid = str(r.candidato)
        final = cid.endswith("[ajuste_final]")
        base = cid.replace("[ajuste_final]", "")
        if base[0] not in "VN":
            continue  # altitude candidates belong to M5
        sub = exp[(exp["candidate"] == base) & (exp["kind"] == ("final_fit" if final else "grid_eval"))]
        if base in COMBINED.values():
            sub = exp[(exp["candidate"] == base) & (exp["kind"] == "combination")]
        ev, tr = int(sub["evaluaciones"].sum()), int(sub["entrenamientos"].sum())
        rows.append({"candidato": cid, "evaluaciones_E7": int(r.evaluaciones), "evaluaciones_real": ev,
                     "entrenamientos_E7": int(r.entrenamientos), "entrenamientos_real": tr,
                     "match": ev == int(r.evaluaciones) and tr == int(r.entrenamientos)})
    return pd.DataFrame(rows)


def write_manifest(path: Path | None = None) -> dict:
    """SHA-256 and size of every output file of M3 (frames, predictions, experiments, final models)."""
    files = {}
    for p in sorted(M3_DIR.glob("*")):
        if p.is_file() and p.suffix in (".parquet", ".csv", ".pkl"):
            files[p.name] = {"sha256": sha256_file(p), "bytes": p.stat().st_size}
    rec = {"dir": "$AWR_DATA_DIR/phase7/m3", "generated_utc": pd.Timestamp.now("UTC").isoformat(), "files": files}
    path = path or RESULTS / "manifest.json"
    path.write_text(json.dumps(rec, indent=1, sort_keys=True) + "\n")
    return rec


def cmd_collect(args) -> int:
    RESULTS.mkdir(parents=True, exist_ok=True)
    write_manifest()
    exp = collect_experiments()
    exp.to_csv(RESULTS / "experiments.csv", index=False)
    inv = check_inventory(exp)
    inv.to_csv(RESULTS / "inventory_check.csv", index=False)
    print(inv.to_string(index=False))
    tot = {risk: (int(exp[(exp.risk == risk) & (exp.kind == "grid_eval")]["evaluaciones"].sum()),
                  int(exp[(exp.risk == risk) & (exp.kind == "grid_eval")]["entrenamientos"].sum())) for risk in ("wind", "fog")}
    print("grid totals (evaluaciones, entrenamientos):", tot)
    ok = bool(inv["match"].all()) and len(inv) > 0
    print("INVENTORY MATCHES E7" if ok else "INVENTORY DOES NOT MATCH E7: stop and tell the coordinator")
    return 0 if ok else 1


def cmd_select(args) -> int:
    from awr import m3_select as ms

    rec = ms.choose(args.risk)
    comb = ms.a0_comparison(args.risk, rec["global"])
    rec["a0_validation"] = comb
    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / f"selection_{args.risk}.json"
    out.write_text(json.dumps(rec, indent=1, sort_keys=True, default=str) + "\n")
    print(f"{args.risk}: G = {rec['global']}; options: {rec['options']}\nwritten {out}")
    return 0


def cmd_status(args) -> int:
    for risk, ids in (("wind", (*WIND_IDS, COMBINED["wind"])), ("fog", (*FOG_IDS, COMBINED["fog"]))):
        print(risk, {cid: cand_path(risk, cid).is_file() for cid in ids})
    print(f"free RAM {free_ram_gb():.2f} GB, free disk {free_disk_gb():.1f} GB")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("risk", choices=["wind", "fog"])
    r = sub.add_parser("run")
    r.add_argument("risk", choices=["wind", "fog"])
    r.add_argument("ids", nargs="+")
    r.add_argument("--force", action="store_true")
    c = sub.add_parser("combine")
    c.add_argument("risk", choices=["wind", "fog"])
    sub.add_parser("collect")
    se = sub.add_parser("select")
    se.add_argument("risk", choices=["wind", "fog"])
    sub.add_parser("status")
    args = ap.parse_args(argv)
    return {"build": cmd_build, "run": cmd_run, "combine": cmd_combine, "collect": cmd_collect, "select": cmd_select,
            "status": cmd_status}[args.cmd](args)


if __name__ == "__main__":
    os.environ.setdefault("OMP_NUM_THREADS", "2")
    raise SystemExit(main())

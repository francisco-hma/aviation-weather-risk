#!/usr/bin/env python3
"""Rungs (a), (b) and (c) of the phase 8 ladder (protocol 8): fits, validation predictions and fit inventory.

``--check`` (default) reads only parquet footers.  ``--write-inventory`` writes
``results/phase8/fit_inventory.csv`` (``--no-satellite`` for that branch).  ``--fit --stage ...`` is the real run,
only after G0: it refuses, before reading or writing anything, unless the seal check of the references fit passes
and the G0 annex gives ``LAT_METAR``.

* ``ladder``: per hazard and rung, fit 2012-2022, choose on 2023, write the 2024 predictions;
* ``secondary --nstar wind=c,fog=b``: N* without L2, of V1500, of the 3 h window and since 2020-10, with the rung
  and configuration of N* (protocol 8.4);
* ``refit --nstar ...``: final refit on 2012-2024 of N* and of every secondary.

Outputs go to ``$AWR_DATA_DIR/phase8/dev/ladder/``; every step appends its time and peak RSS to
``measurements.csv``.  One heavy job at a time (protocol 16).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import sklearn

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

import phase8_features as base_table  # noqa: E402
import phase8_refs as seal  # noqa: E402

from awr.config import DATA_DIR  # noqa: E402
from awr.custody import PHASE7_AIRPORTS, TEST_START, sha256_file  # noqa: E402
from awr.nowcast import ladder, refs  # noqa: E402
from awr.nowcast.custody import RESULTS, DevelopmentMetar  # noqa: E402
from awr.nowcast.metar_text import from_iem  # noqa: E402
from awr.nowcast.tramo import CUT_DELAY, VALIDATION_START  # noqa: E402

OUT = DATA_DIR / "phase8/dev/ladder"
INVENTORY = RESULTS / "fit_inventory.csv"
REFS_VALIDATION = seal.OUT / "cut_2024-01-01"
HAZARDS = ("wind", "fog")
# Components fitted here for each possible rung of N*: (d) is fitted in Kaggle (T9), (e) averages (b), (c) and (d).
COMPONENTS = {"a": ("a",), "b": ("b",), "c": ("c",), "d": (), "e": ("b", "c")}


class Measurements:
    """Time and peak RSS of each step, appended to a CSV as soon as the step ends (also when it fails).

    The peak is that of the process so far, so it only grows within a run.
    """

    def __init__(self, path: Path):
        self.path = Path(path)

    @contextmanager
    def __call__(self, step: str):
        started, clock = pd.Timestamp.now(tz="UTC"), time.perf_counter()
        ok = False
        try:
            yield
            ok = True
        finally:
            row = pd.DataFrame([{
                "started_utc": started.isoformat(), "step": step, "seconds": round(time.perf_counter() - clock, 3),
                "peak_rss_bytes": base_table.peak_rss(), "ok": ok,
            }])
            self.path.parent.mkdir(parents=True, exist_ok=True)
            row.to_csv(self.path, mode="a", header=not self.path.exists(), index=False, lineterminator="\n")


def write_parquet(frame: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".partial")
    frame.to_parquet(partial, index=False, compression="zstd")
    partial.replace(path)


def write_fit(folder: Path, name: str, models: Mapping[int, dict] | None, record: dict) -> None:
    """The models (joblib) and the record of one fit; the record pins the models and what they were fitted on.

    A joblib file is a pickle: load only the ones written here, after checking ``models_sha256``.
    """
    folder.mkdir(parents=True, exist_ok=True)
    if models is not None:
        path = folder / f"{name}.joblib"
        joblib.dump(dict(models), path)
        record = record | {"models_sha256": sha256_file(path)}
    (folder / f"{name}.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")


def provenance(tables: Mapping[str, Path], protocol_sha256: str, lat_metar: pd.Timedelta) -> dict:
    code = REPO / "awr/nowcast"
    return {
        "protocol_sha256": protocol_sha256, "lat_metar_min": lat_metar / pd.Timedelta(minutes=1),
        "base_table_sha256": {site: sha256_file(path) for site, path in tables.items()},
        "code_sha256": {n: sha256_file(code / n) for n in ("ladder.py", "features.py", "refs.py")},
        "versions": {"numpy": np.__version__, "pandas": pd.__version__, "scikit-learn": sklearn.__version__},
        "seed": ladder.SEED,
    }


def archive_states(lat_metar: pd.Timedelta, metar: Callable | None = None) -> Callable:
    """``states(site, cutoffs)`` for the 2024 cases: ``refs.metar_state`` over the development METAR."""
    cache = {}

    def states(site: str, cutoffs: pd.DatetimeIndex) -> pd.DataFrame:
        if site not in cache:
            read = metar or (lambda s: DevelopmentMetar().metar(s, columns=["valid", "metar"]))
            frame = read(site)
            near = (frame["valid"] >= VALIDATION_START - pd.Timedelta(days=1)) & (frame["valid"] < TEST_START)
            every = pd.date_range(VALIDATION_START + pd.Timedelta("20min"), TEST_START, freq="30min",
                                  inclusive="left") - CUT_DELAY
            cache[site] = refs.metar_state(site, from_iem(site, frame.loc[near]), every, lat_metar).set_index("cutoff")
        return cache[site].loc[pd.DatetimeIndex(cutoffs).as_unit("ns")].reset_index()

    return states


def fit_and_write(tables, variant: ladder.Variant, rung: str, configs, out: Path, folder: str, extra: dict,
                  measure) -> None:
    result = ladder.fit_rung(tables, variant, rung, configs, measure)
    name = f"{variant.name}_{variant.hazard}_{rung}"
    write_parquet(result["predictions"], out / "predictions" / f"{name}.parquet")
    scores = result["scores"]
    write_fit(out / folder, name, result["models"], extra | {
        "config": result["config"], "rows": result["rows"], "iterations": result["iterations"],
        "hit_cap": bool(scores["hit_cap"].any()), "scores": scores.to_dict("records")})
    if any(result["scores"]["hit_cap"]):
        print(f"WARNING {name}: boosting reached {ladder.HGB_MAX_ITER} iterations without stopping", flush=True)


def persist(tables, variant, out: Path, extra: dict, lat_metar, measure, refs_dir: Path, states) -> None:
    name = f"{variant.name}_{variant.hazard}_a"
    with measure(name):
        ptables, climatology = ladder.load_refs(refs_dir, lat_metar)
        predictions = ladder.persistence_predictions(
            tables, variant, ptables, climatology, states or archive_states(lat_metar))
    write_parquet(predictions, out / "predictions" / f"{name}.parquet")
    write_fit(out / ("ladder" if variant.name == "main" else "secondary"), name, None,
              extra | {"refs_manifest_sha256": sha256_file(refs_dir / "manifest.json")})


def read_record(out: Path, folder: str, name: str, extra: dict) -> dict:
    """The record of an earlier stage, only if it was fitted on the same base table, protocol and latency."""
    path = out / folder / f"{name}.json"
    if not path.is_file():
        raise SystemExit(f"missing {path}: run the stage {folder!r} first")
    record = json.loads(path.read_text())
    for key in ("protocol_sha256", "lat_metar_min", "base_table_sha256"):
        if record[key] != extra[key]:
            raise SystemExit(f"{path.name} was fitted with another {key}")
    return record


def run(args, tables: Mapping[str, Path], lat_metar: pd.Timedelta, protocol_sha256: str, *,
        refs_dir: Path = REFS_VALIDATION, states: Callable | None = None) -> None:
    out = Path(args.out)
    measure = Measurements(out / "measurements.csv")
    extra = provenance(tables, protocol_sha256, lat_metar)
    hazards = (args.hazard,) if args.hazard else HAZARDS
    if args.stage == "ladder":
        for hazard in hazards:
            variant = ladder.main_variant(hazard)
            for rung in (args.rung,) if args.rung else ("a", "b", "c"):
                if rung == "a":
                    persist(tables, variant, out, extra, lat_metar, measure, refs_dir, states)
                else:
                    fit_and_write(tables, variant, rung, ladder.GRIDS[rung], out, "ladder", extra, measure)
                print(f"{hazard} ({rung}): done, peak RSS {base_table.peak_rss() / 1e9:.2f} GB", flush=True)
        return
    # Every earlier record is read before the first fit, so a missing stage stops the run with nothing half done.
    todo = []
    for variant in (*ladder.MAIN, *ladder.SECONDARY) if args.stage == "refit" else ladder.SECONDARY:
        if variant.hazard not in hazards:
            continue
        if not COMPONENTS[args.nstar[variant.hazard]]:
            print(f"{variant.name} {variant.hazard}: rung (d) is fitted in Kaggle (T9), nothing to fit here")
        for rung in COMPONENTS[args.nstar[variant.hazard]]:
            if rung == "a":
                # N* = P: only N*V1500 = P of V1500 has predictions to make; nothing is refitted (protocol 8.4)
                if args.stage == "secondary" and variant.name == "v1500":
                    todo.append((variant, rung, None, None))
                continue
            chosen = read_record(out, "ladder", f"main_{variant.hazard}_{rung}", extra)["config"]
            iterations = None
            if args.stage == "refit":
                folder = "ladder" if variant.name == "main" else "secondary"
                name = f"{variant.name}_{variant.hazard}_{rung}"
                cut_2024 = read_record(out, folder, name, extra)  # its own early stopping (protocol 8.3, 8.4)
                if cut_2024["config"] != chosen:
                    raise SystemExit(f"{name}: fitted with another configuration than N*")
                iterations = {int(k): v for k, v in cut_2024["iterations"].items()}
            todo.append((variant, rung, chosen, iterations))
    for variant, rung, chosen, iterations in todo:
        name = f"{variant.name}_{variant.hazard}_{rung}"
        if rung == "a":
            persist(tables, variant, out, extra, lat_metar, measure, refs_dir, states)
        elif args.stage == "secondary":
            fit_and_write(tables, variant, rung, [chosen], out, "secondary", extra, measure)
        else:
            models = ladder.refit_rung(tables, variant, rung, chosen, iterations, measure)
            write_fit(out / "refit", name, models, extra | {
                "config": chosen, "rows": {k: m["rows"] for k, m in models.items()},
                "iterations": iterations if rung == "c" else None})
        print(f"{args.stage} {name}: done, peak RSS {base_table.peak_rss() / 1e9:.2f} GB", flush=True)


def parse_nstar(text: str) -> dict[str, str]:
    chosen = dict(part.split("=", 1) for part in text.split(",") if "=" in part)
    if not chosen or set(chosen) - set(HAZARDS) or set(chosen.values()) - set(COMPONENTS):
        raise argparse.ArgumentTypeError("expected wind=<a..e>,fog=<a..e>")
    return chosen


def check_inputs(table_dir: Path) -> list[str]:
    """Footers only: every airport of the base table with the columns, and the references of the validation cut."""
    problems = []
    for site in PHASE7_AIRPORTS:
        path = table_dir / f"{site}.parquet"
        if not path.is_file():
            problems.append(f"base table {site}: missing")
        elif set(base_table.TABLE_COLUMNS) - set(pq.read_schema(path).names):
            problems.append(f"base table {site}: columns missing")
    if not (REFS_VALIDATION / "manifest.json").is_file():
        problems.append("references of the cut 2024-01-01: not built (rung (a))")
    return problems


def main(argv: Sequence[str] | None = None, verify: Callable | None = None, run_fit: Callable = run) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="schemas only (default)")
    mode.add_argument("--fit", action="store_true", help="the real run (only after G0)")
    mode.add_argument("--write-inventory", action="store_true")
    parser.add_argument("--no-satellite", action="store_true", help="inventory of the branch without satellite")
    parser.add_argument("--stage", choices=("ladder", "secondary", "refit"))
    parser.add_argument("--hazard", choices=HAZARDS)
    parser.add_argument("--rung", choices=("a", "b", "c"), help="ladder stage: only this rung")
    parser.add_argument("--nstar", type=parse_nstar, help="rung of N* per hazard, e.g. wind=c,fog=b")
    parser.add_argument("--table-dir", type=Path, default=base_table.OUT)
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--receipts-config", type=Path, default=seal.RECEIPTS_CONFIG)
    parser.add_argument("--receipts-repo", type=Path, default=None, help="default: local_path of the configuration")
    parser.add_argument("--protocol", type=Path, default=seal.PROTOCOL)
    parser.add_argument("--g0-annex", type=Path, default=seal.G0_ANNEX)
    args = parser.parse_args(argv)
    if args.write_inventory:
        INVENTORY.parent.mkdir(parents=True, exist_ok=True)
        ladder.inventory(not args.no_satellite).to_csv(INVENTORY, index=False, lineterminator="\n")
        return
    if not args.fit:
        problems = check_inputs(args.table_dir)
        print("\n".join(problems) or "inputs ready")
        if problems:
            raise SystemExit(1)
        return
    if args.stage is None:
        parser.error("--fit needs --stage")
    if args.stage != "ladder":
        needed = (args.hazard,) if args.hazard else HAZARDS
        if args.nstar is None or set(needed) - set(args.nstar):
            parser.error(f"--stage {args.stage} needs --nstar for {', '.join(needed)}")
    digest = seal.check_seal(args.protocol, args.receipts_config, args.receipts_repo, verify)  # before anything else
    lat = seal.lat_metar_from_annex(args.g0_annex)
    tables = {site: args.table_dir / f"{site}.parquet" for site in PHASE7_AIRPORTS}
    months = base_table.month_chunks()
    ladder.check_tables(tables, months[0].append(months[1:]))
    run_fit(args, tables, lat, digest)


if __name__ == "__main__":
    main()

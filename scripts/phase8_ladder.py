#!/usr/bin/env python3
"""Rungs (a), (b) and (c) of the phase 8 ladder (protocol 8): fits, validation predictions and fit inventory.

``--check`` (default) reads only parquet footers.  ``--write-inventory`` writes
``results/phase8/fit_inventory.csv`` for the satellite branch of the G0 annex.  ``--fit --stage ...`` is the real
run, only after G0: it refuses, before reading or writing anything, unless the guard of every official fit
(``phase8_refs.check_fit``: both seals and the complete annex) passes and the manifest of the base table matches
that annex.

* ``ladder``: per hazard and rung, fit 2012-2022, choose on 2023, write the 2024 predictions;
* ``secondary --nstar wind=c,fog=b``: N* without L2, of V1500, of the 3 h window and since 2020-10, with the rung
  and configuration of N* (protocol 8.4);
* ``refit --nstar ...``: final refit on 2012-2024 of N* and of every secondary.

Outputs go to ``$AWR_DATA_DIR/phase8/dev/ladder/<stage>/<variant>_<hazard>_<rung>/`` (``ladder.publish``); every
step appends its time and peak RSS to ``measurements.csv``.  One heavy job at a time (protocol 16).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path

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


def check_unchanged(tables: Mapping[str, Path], verified: Mapping[str, str]) -> None:
    """The parquets are still the verified ones (a rebuild may replace them under a run that lasts hours).  Called
    before each fit loads them and again before it is published: a fit over changed tables is never published."""
    changed = [site for site, path in tables.items() if not path.is_file() or sha256_file(path) != verified[site]]
    if changed:
        raise SystemExit(f"base table changed since it was verified: {', '.join(changed)}; nothing published")


def provenance(verified: Mapping[str, str], protocol_sha256: str, lat_metar: pd.Timedelta, branch: str) -> dict:
    code = REPO / "awr/nowcast"
    return {
        "satellite_branch": branch, "bin_sample_rows": ladder.HGB_BIN_SAMPLE,
        "protocol_sha256": protocol_sha256, "lat_metar_min": lat_metar / pd.Timedelta(minutes=1),
        "base_table_sha256": dict(verified),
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


def fit_and_write(tables, variant: ladder.Variant, rung: str, configs, unit: Path, extra: dict, measure) -> None:
    check_unchanged(tables, extra["base_table_sha256"])
    result = ladder.fit_rung(tables, variant, rung, configs, measure)
    scores = result["scores"]
    check_unchanged(tables, extra["base_table_sha256"])
    ladder.publish(unit, extra | {
        "config": result["config"], "rows": result["rows"], "iterations": result["iterations"],
        "hit_cap": bool(scores["hit_cap"].any()), "scores": scores.to_dict("records"),
    }, models=result["models"], predictions=result["predictions"])
    if scores["hit_cap"].any():
        print(f"WARNING {unit.name}: boosting reached {ladder.HGB_RETRY_MAX_ITER} iterations without stopping",
              flush=True)


def persist(tables, variant, unit: Path, extra: dict, lat_metar, measure, refs_dir: Path, states) -> None:
    check_unchanged(tables, extra["base_table_sha256"])
    with measure(unit.name):
        ptables, climatology = ladder.load_refs(refs_dir, lat_metar, ladder.VALIDATION_CUT)
        predictions = ladder.persistence_predictions(
            tables, variant, ptables, climatology, states or archive_states(lat_metar))
    check_unchanged(tables, extra["base_table_sha256"])
    ladder.publish(unit, extra | {"refs_manifest_sha256": sha256_file(refs_dir / "manifest.json")},
                   predictions=predictions)


def read_record(unit: Path, extra: dict) -> dict:
    """The manifest of an earlier stage: whole, unchanged and fitted on the same inputs and code."""
    try:
        record = ladder.read_unit(unit)
    except ValueError as error:
        raise SystemExit(f"{error} (stage {unit.parent.name!r})") from error
    for key in ("protocol_sha256", "lat_metar_min", "satellite_branch", "base_table_sha256", "code_sha256"):
        if record[key] != extra[key]:
            raise SystemExit(f"{unit.parent.name}/{unit.name} was fitted with another {key}")
    return record


def run(args, tables: Mapping[str, Path], lat_metar: pd.Timedelta, protocol_sha256: str, *,
        refs_dir: Path = REFS_VALIDATION, states: Callable | None = None) -> None:
    out = Path(args.out)
    measure = Measurements(out / "measurements.csv")
    extra = provenance(args.base_table_sha256, protocol_sha256, lat_metar, args.satellite_branch)
    satellite = args.satellite_branch != "none"
    hazards = (args.hazard,) if args.hazard else HAZARDS
    if args.stage == "ladder":
        for hazard in hazards:
            variant = ladder.main_variant(hazard)
            for rung in (args.rung,) if args.rung else ("a", "b", "c"):
                unit = out / "ladder" / f"{variant.name}_{hazard}_{rung}"
                if rung == "a":
                    persist(tables, variant, unit, extra, lat_metar, measure, refs_dir, states)
                else:
                    fit_and_write(tables, variant, rung, ladder.GRIDS[rung], unit, extra, measure)
                print(f"{hazard} ({rung}): done, peak RSS {base_table.peak_rss() / 1e9:.2f} GB", flush=True)
        return
    # Every earlier record is read before the first fit, so a missing stage stops the run with nothing half done.
    variants = ladder.secondaries(satellite)
    todo = []
    for variant in (*ladder.MAIN, *variants) if args.stage == "refit" else variants:
        if variant.hazard not in hazards:
            continue
        if not COMPONENTS[args.nstar[variant.hazard]]:
            print(f"{variant.name} {variant.hazard}: rung (d) is fitted in Kaggle (T9), nothing to fit here")
        for rung in COMPONENTS[args.nstar[variant.hazard]]:
            if rung == "a":
                # N* = P: only N*V1500 = P of V1500 has predictions to make; nothing is refitted (protocol 8.4)
                if args.stage == "secondary" and variant.name == "v1500":
                    todo.append((variant, rung, None, None, None))
                continue
            chosen = read_record(out / "ladder" / f"main_{variant.hazard}_{rung}", extra)["config"]
            iterations = source = None
            if args.stage == "refit":
                folder = "ladder" if variant.name == "main" else "secondary"
                unit = out / folder / f"{variant.name}_{variant.hazard}_{rung}"
                cut_2024 = read_record(unit, extra)  # its own early stopping (protocol 8.3, 8.4)
                if cut_2024["config"] != chosen:
                    raise SystemExit(f"{unit.name}: fitted with another configuration than N*")
                iterations = {int(k): v for k, v in cut_2024["iterations"].items()}
                source = sha256_file(unit / ladder.MANIFEST)
            todo.append((variant, rung, chosen, iterations, source))
    for variant, rung, chosen, iterations, source in todo:
        name = f"{variant.name}_{variant.hazard}_{rung}"
        unit = out / args.stage / name
        if rung == "a":
            persist(tables, variant, unit, extra, lat_metar, measure, refs_dir, states)
        elif args.stage == "secondary":
            fit_and_write(tables, variant, rung, [chosen], unit, extra, measure)
        else:
            check_unchanged(tables, extra["base_table_sha256"])
            models = ladder.refit_rung(tables, variant, rung, chosen, iterations, measure)
            check_unchanged(tables, extra["base_table_sha256"])
            ladder.publish(unit, extra | {
                "config": chosen, "rows": {k: m["rows"] for k, m in models.items()},
                "iterations": iterations if rung == "c" else None, "cut_2024_manifest_sha256": source,
            }, models=models)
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


def main(argv: Sequence[str] | None = None, verify: Callable | None = None, run_fit: Callable = run,
         amendment: Path | None = None, canonical: tuple[Path, Path] | None = None) -> None:
    """``amendment`` and ``canonical`` are for tests only (see ``phase8_refs.check_fit``)."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="schemas only (default)")
    mode.add_argument("--fit", action="store_true", help="the real run (only after G0)")
    mode.add_argument("--write-inventory", action="store_true")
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
        seal.lat_metar_from_annex(args.g0_annex)  # only from a complete annex: the branch is the one of G0
        satellite = json.loads(args.g0_annex.read_text())["satellite_branch"] != "none"
        INVENTORY.parent.mkdir(parents=True, exist_ok=True)
        ladder.inventory(satellite).to_csv(INVENTORY, index=False, lineterminator="\n")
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
    lat, digest, annex = seal.check_fit(args.protocol, args.receipts_config, args.receipts_repo, args.g0_annex,
                                        verify, amendment, canonical)  # before anything is read or written
    # the 12 parquets are those built with the values of G0; every fit checks they still are these
    args.base_table_sha256 = base_table.check_manifest(args.table_dir, annex)
    tables = {site: args.table_dir / f"{site}.parquet" for site in PHASE7_AIRPORTS}
    months = base_table.month_chunks()
    ladder.check_tables(tables, months[0].append(months[1:]))
    args.satellite_branch = annex["satellite_branch"]
    run_fit(args, tables, lat, digest)


if __name__ == "__main__":
    main()

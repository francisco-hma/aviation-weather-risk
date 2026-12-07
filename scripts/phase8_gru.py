#!/usr/bin/env python3
"""The Mac side of rungs (d) and (e) (protocol 8, 11).

``--import FOLDER... --stage S`` takes the outputs downloaded from the Kaggle kernels, recomputes the 2024
predictions from the same weights (Mac <-> Kaggle <= 1e-6, per seed), chooses the configuration on 2023 and
publishes ``<out>/<stage>/<variant>_<hazard>_d``.  ``--combine --stage ladder|secondary`` publishes (e) from the
units of (b), (c) and (d).  ``secondary`` and ``refit`` need ``--nstar``.  Both pass the guard of every official
fit (``phase8_refs.check_fit``) and of the base table before anything is read or written.
"""
from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

import phase8_features as base_table  # noqa: E402
import phase8_ladder as ladder_cli  # noqa: E402
import phase8_refs as seal  # noqa: E402

from awr.custody import PHASE7_AIRPORTS, sha256_file  # noqa: E402
from awr.nowcast import ensemble, gru, ladder  # noqa: E402


def guard(args, verify=None, amendment=None, canonical=None) -> tuple[dict, dict, bool]:
    """``(tables, provenance, satellite)``: nothing is read before the seals and the G0 annex pass."""
    lat, digest, annex = seal.check_fit(args.protocol, args.receipts_config, args.receipts_repo, args.g0_annex,
                                        verify, amendment, canonical)
    verified = base_table.check_manifest(args.table_dir, annex)
    tables = {site: args.table_dir / f"{site}.parquet" for site in PHASE7_AIRPORTS}
    months = base_table.month_chunks()
    ladder.check_tables(tables, months[0].append(months[1:]))
    extra = ladder_cli.provenance(verified, digest, lat, annex["satellite_branch"])
    extra["code_sha256"] = gru.code_sha256()
    extra["versions"]["torch"] = gru.torch.__version__.split("+")[0]
    return tables, extra, annex["satellite_branch"] != "none"


def _read_unit(unit: Path, extra: Mapping) -> dict:
    """An earlier unit of (d): whole, and fitted on the same inputs and code."""
    try:
        record = ladder.read_unit(unit)
    except ValueError as error:
        raise SystemExit(str(error)) from error
    for key in (*ensemble.INPUTS, "code_sha256"):
        if record[key] != extra[key]:
            raise SystemExit(f"{unit.parent.name}/{unit.name} was fitted with another {key}")
    return record


def plan(stage: str, out: Path, extra: Mapping | None, satellite: bool,
         nstar: Mapping[str, str] | None = None) -> tuple[list[dict], dict]:
    """``(jobs of the stage, {(variant, hazard): SHA-256 of the cut-2024 manifest a refit takes its epochs from})``.

    Configuration and epochs come from the units already imported, never from the command line.
    """
    if stage == "ladder":
        return gru.jobs(stage, satellite), {}
    needed = [h for h in ladder_cli.HAZARDS if nstar[h] in ("d", "e")]
    configs = {h: _read_unit(out / "ladder" / f"main_{h}_d", extra)["config"] for h in needed}
    epochs, sources = {}, {}
    if stage == "refit":
        for v in (*ladder.MAIN, *ladder.secondaries(satellite)):
            if v.hazard not in needed:
                continue
            unit = out / ("ladder" if v.name == "main" else "secondary") / f"{v.name}_{v.hazard}_d"
            record = _read_unit(unit, extra)  # its own early stopping (protocol 8.3, 8.4)
            if record["config"] != configs[v.hazard]:
                raise SystemExit(f"{unit.name}: fitted with another configuration than N*")
            epochs[v.name, v.hazard] = {int(seed): n for seed, n in record["epochs"].items()}
            sources[v.name, v.hazard] = sha256_file(unit / ladder.MANIFEST)
    return gru.jobs(stage, satellite, nstar, configs, epochs), sources


def find_jobs(folders: Sequence[Path]) -> dict[str, Path]:
    found = {}
    for folder in folders:
        for manifest in sorted(Path(folder).rglob("jobs/*/manifest.json")):
            name = manifest.parent.name
            if name.startswith("."):
                continue
            if name in found:
                raise SystemExit(f"{name} is in two of the folders")
            found[name] = manifest.parent
    return found


def _job_record(unit: Path, job: Mapping, extra: Mapping) -> dict:
    record = ladder.read_unit(unit)
    if record["job"] != job:
        raise SystemExit(f"{unit.name}: another training than the one of the inventory")
    if record["code_sha256"] != extra["code_sha256"]:
        raise SystemExit(f"{unit.name}: trained with other code")
    if record["torch"] != extra["versions"]["torch"]:
        raise SystemExit(f"{unit.name}: torch {record['torch']} in Kaggle, {extra['versions']['torch']} here")
    for key in ensemble.INPUTS:
        if record["inputs"][key] != extra[key]:
            raise SystemExit(f"{unit.name}: trained on another {key}")
    return record


def _mean_of_seeds(units: Mapping[int, Path], part: str) -> tuple[pd.DataFrame, dict]:
    """``(cases with the mean probability and one column per seed, {seed: its frame})``."""
    frames = {seed: pd.read_parquet(unit / f"{part}.parquet").set_index(ensemble.CASE).sort_index()
              for seed, unit in units.items()}
    first = frames[ladder.GRU_SEEDS[0]]
    for seed, frame in frames.items():
        if not frame.index.equals(first.index) or not frame[ensemble.SAME].equals(first[ensemble.SAME]):
            raise SystemExit(f"{units[seed].name}: other cases than the other seeds")
    out = first.assign(**{f"p_s{seed}": frames[seed]["p"] for seed in ladder.GRU_SEEDS})
    out["p"] = sum(frames[seed]["p"] for seed in ladder.GRU_SEEDS) / len(ladder.GRU_SEEDS)
    return out, frames


def _model(variant: ladder.Variant, config: Mapping, units: Mapping[int, Path]) -> dict:
    seeds, scaler = {}, None
    for seed, unit in units.items():
        seeds[seed], mine = gru.read_weights(unit / "weights.npz")
        if scaler is not None and any(not np.array_equal(mine[p][k], scaler[p][k]) for p in mine for k in mine[p]):
            raise SystemExit(f"{unit.name}: another scaling than the other seeds")
        scaler = mine
    return {"rung": "d", "variant": variant.name, "hazard": variant.hazard, "leads": list(variant.leads),
            "config": dict(config), "seeds": seeds, "scaler": scaler}


def _parity(model: Mapping, tables: Mapping[str, Path], variant: ladder.Variant, kaggle: Mapping) -> dict[str, float]:
    """Largest Mac - Kaggle difference of every seed on the 2024 cases (protocol 11); raises above 1e-6."""
    data = gru.samples(tables, variant, "validation")
    worst = {}
    for seed in ladder.GRU_SEEDS:
        p = gru.infer(model["seeds"][seed], model["config"], model["scaler"], data)
        mac = gru.prediction_frame(data, p, variant)
        worst[str(seed)] = ensemble.check_parity(mac, kaggle[seed].reset_index())
    return worst


def import_stage(stage: str, todo: Sequence[Mapping], sources: Mapping, folders: Sequence[Path],
                 tables: Mapping[str, Path], out: Path, extra: Mapping) -> None:
    """Every training of the stage must be there and match; then one unit per variant and hazard."""
    found = find_jobs(folders)
    missing = [gru.job_id(job) for job in todo if gru.job_id(job) not in found]
    if missing:
        raise SystemExit(f"{len(missing)} trainings of the stage are not there: {missing[:3]}")
    records = {gru.job_id(job): _job_record(found[gru.job_id(job)], job, extra) for job in todo}
    ladder_cli.check_unchanged(tables, extra["base_table_sha256"])
    groups: dict = {}
    for job in todo:
        groups.setdefault((job["variant"], job["hazard"]), []).append(job)
    for key, group in groups.items():
        variant = gru.variant_of(group[0])
        by_config: dict = {}
        for job in group:
            by_config.setdefault(tuple(sorted(job["config"].items())), {})[job["seed"]] = job
        units = {c: {seed: found[gru.job_id(job)] for seed, job in seeds.items()} for c, seeds in by_config.items()}
        scores = []
        if stage != "refit":
            for config, seeds in units.items():
                mean, _ = _mean_of_seeds(seeds, "internal")
                loss = ladder.log_loss_sum(mean["label"].to_numpy(), mean["p"].to_numpy()) / len(mean)
                scores.append({**dict(config), "n": len(mean), "log_loss": loss})
        best = min((s["log_loss"] for s in scores), default=0)
        chosen = next((i for i, s in enumerate(scores) if s["log_loss"] - best < gru.TIE), 0)
        config = list(units)[chosen]
        seeds = units[config]
        mine = {seed: records[gru.job_id(job)] for seed, job in by_config[config].items()}
        model = _model(variant, dict(config), seeds)
        record = {**extra, "config": dict(config), "epochs": {str(s): r["epochs"] for s, r in mine.items()},
                  "hit_cap": any(records[gru.job_id(j)]["hit_cap"] for j in group), "scores": scores,
                  "job_manifest_sha256": {gru.job_id(j): sha256_file(found[gru.job_id(j)] / ladder.MANIFEST)
                                          for j in group}}
        predictions = None
        if stage == "refit":
            record["cut_2024_manifest_sha256"] = sources[key]
        else:
            mean, frames = _mean_of_seeds(seeds, "validation")
            record["parity_max_abs"] = _parity(model, tables, variant, frames)
            predictions = mean.reset_index()
        ladder_cli.check_unchanged(tables, extra["base_table_sha256"])
        unit = out / stage / f"{variant.name}_{variant.hazard}_d"
        ladder.publish(unit, record, models=model, predictions=predictions)
        print(f"{stage} {unit.name}: published, config {dict(config)}", flush=True)
        if record["hit_cap"]:
            print(f"WARNING {unit.name}: a training reached {gru.RETRY_MAX_EPOCHS} epochs without stopping")


def combine(stage: str, out: Path, satellite: bool, nstar: Mapping[str, str] | None, extra: Mapping) -> None:
    """(e): in the ladder stage a candidate of both hazards; in the secondary one where N* is (e)."""
    variants = ladder.MAIN if stage == "ladder" else [v for v in ladder.secondaries(satellite) if nstar[v.hazard] == "e"]
    for v in variants:
        units = {r: out / stage / f"{v.name}_{v.hazard}_{r}" for r in ensemble.COMPONENTS}
        for unit in units.values():
            record = ladder.read_unit(unit)
            for key in ensemble.INPUTS:
                if record[key] != extra[key]:
                    raise SystemExit(f"{unit.name} was fitted with another {key}")
        ensemble.publish_e(units, out / stage / f"{v.name}_{v.hazard}_e")
        print(f"{stage} {v.name}_{v.hazard}_e: published", flush=True)


def add_guard_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--table-dir", type=Path, default=base_table.OUT)
    parser.add_argument("--out", type=Path, default=ladder_cli.OUT, help="units of the ladder")
    parser.add_argument("--receipts-config", type=Path, default=seal.RECEIPTS_CONFIG)
    parser.add_argument("--receipts-repo", type=Path, default=None)
    parser.add_argument("--protocol", type=Path, default=seal.PROTOCOL)
    parser.add_argument("--g0-annex", type=Path, default=seal.G0_ANNEX)


def main(argv: Sequence[str] | None = None, verify: Callable | None = None, amendment: Path | None = None,
         canonical: tuple[Path, Path] | None = None) -> None:
    """``verify``, ``amendment`` and ``canonical`` are for tests only (see ``phase8_refs.check_fit``)."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--import", dest="folders", type=Path, nargs="+", help="downloaded kernel outputs")
    mode.add_argument("--combine", action="store_true")
    parser.add_argument("--stage", required=True, choices=("ladder", "secondary", "refit"))
    parser.add_argument("--nstar", type=ladder_cli.parse_nstar)
    add_guard_arguments(parser)
    args = parser.parse_args(argv)
    if args.stage != "ladder" and (args.nstar is None or set(ladder_cli.HAZARDS) - set(args.nstar)):
        parser.error(f"--stage {args.stage} needs --nstar for both hazards")
    if args.combine and args.stage == "refit":
        parser.error("(e) has no refit of its own: it is the mean of the refits of (b), (c) and (d)")
    tables, extra, satellite = guard(args, verify, amendment, canonical)
    if args.combine:
        combine(args.stage, args.out, satellite, args.nstar, extra)
        return
    todo, sources = plan(args.stage, args.out, extra, satellite, args.nstar)
    import_stage(args.stage, todo, sources, args.folders, tables, args.out, extra)


if __name__ == "__main__":
    main()

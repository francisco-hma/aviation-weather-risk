"""The freeze (protocol 11; task T10): one artefact per hazard, ``artefacts.json`` and ``frozen_choices.json``.

A generation is prepared and passed through ``opening.check_frozen`` aside; then one writer publishes it, with
``frozen_choices.json`` last, as the single commit point.  A freeze is never overwritten.  Nothing is fitted or
chosen: N* is that of ``selection.json`` and the models are the refit units, read with ``ladder.read_unit``.
"""
from __future__ import annotations

import fcntl
import json
import os
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from awr.nowcast import artefact, ensemble, evaluate, ladder, opening, sat_extract
from awr.nowcast.select_rung import (
    POWER_INPUTS_KEY,
    POWER_KEY,
    SELECTION_KEY,
    Refused,
    check_power,
    ladder_dir,
    read_selection,
    read_unit,
)

ARTEFACT_SCHEMA = "awr-phase8-artefact-v1"
AMENDMENTS = (opening.AMENDMENT, "docs/nowcast_protocol_amendment_02.md")
SATELLITE_FACTORY = "awr.nowcast.sat_features:CropSource"
# pinned beside ``opening.REQUIRED_CODE``
EXTRA_CODE = (
    "awr/nowcast/ladder.py", "awr/nowcast/gru.py", "awr/nowcast/gru_data.py", "awr/nowcast/ensemble.py",
    "awr/nowcast/live.py", "awr/nowcast/live_daily.py", "awr/nowcast/select_rung.py", "awr/nowcast/artefact.py",
    "awr/nowcast/freeze.py", "awr/nowcast/replay.py", "scripts/phase8_select.py", "scripts/phase8_freeze.py",
    "scripts/phase8_emit.py", "awr/nowcast/live_sources.py",
)
ARTEFACT_CODE = ("metar_text.py", "asof.py", "features.py", "satellite.py")
CUT = f"{opening.ARTEFACT_CUT:%Y-%m-%d}"
REFIT_PREFIX = "$AWR_DATA_DIR/phase8/dev/ladder/refit"
# data behind the freeze that the opening requires in ``files``
FOG_A0_KEY, AIP_KEY, ETOPO_KEY = opening.FOG_A0_KEY, opening.AIP_KEY, opening.ETOPO_KEY
DATA_KEYS = {"fog_a0": FOG_A0_KEY, "aip_runways": AIP_KEY, "etopo": ETOPO_KEY, "event_assignment": opening.E4_KEY}
LOCK_NAME = ".freeze.lock"  # one writer at a time
FROZEN = "frozen_choices.json"


@dataclass(frozen=True, eq=False)
class _Staged(opening.Paths):
    """The layout ``final`` with the files of a new generation read from ``staged``, so that the check of the opening
    runs on the whole generation before any of it is in place."""

    final: opening.Paths = None
    staged: dict = None

    @property
    def frozen(self) -> Path:
        return self.staged[FROZEN]

    def file(self, key: str) -> Path:
        return self.staged.get(key) or self.final.file(key)

    def __eq__(self, other) -> bool:  # ``check_paths`` and the mode see the layout itself
        return self.final == other


@contextmanager
def _writer_lock(paths: opening.Paths):
    paths.results.mkdir(parents=True, exist_ok=True)
    with open(paths.results / LOCK_NAME, "w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Refused("another process is writing the freeze") from None
        yield


def _refuse_if_closed(paths: opening.Paths) -> None:
    if paths.g3.exists():
        raise Refused("g3.json exists: the choices that passed G3 are not frozen again")
    if paths.frozen.exists() or paths.frozen.is_symlink():
        raise Refused(f"{paths.frozen} already exists and is never overwritten; to freeze again (before G3 only), "
                      "the author removes it by hand")


def _publish(paths: opening.Paths, staged: dict) -> None:
    """The artefacts first, which mean nothing without ``frozen_choices.json``; that one last, all at once and never
    over another: the single commit point."""
    _refuse_if_closed(paths)  # again: G3 may have been recorded while the generation was prepared
    for key, source in staged.items():
        if key == FROZEN:
            continue
        target = paths.file(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(source, target)
        sat_extract._fsync_dir(target.parent)
    try:
        os.link(staged[FROZEN], paths.frozen)
    except FileExistsError:
        raise Refused(f"{paths.frozen} already exists and is never overwritten") from None
    sat_extract._fsync_dir(paths.results)


def artefact_key(hazard: str) -> str:
    return f"results/phase8/models/artefact_{hazard}.json"


def _pinned(paths: opening.Paths, key: str) -> dict:
    path = paths.file(key)
    if not path.is_file():
        raise Refused(f"missing input of the freeze: {key}")
    return {"path": key, "sha256": opening.sha(path)}


def _check_refit_units(paths: opening.Paths, rungs: dict, inventory: pd.DataFrame) -> None:
    """The refit units present are those of the N* of the selection, and every one is in the closed inventory."""
    at_cut = inventory.loc[(inventory["item"] == "final_refit") & (inventory["cut"] == CUT)]
    fits = set(zip(at_cut["variant"], at_cut["hazard"]))
    folder = ladder_dir(paths) / "refit"
    for unit in sorted(p for p in folder.glob("*") if p.is_dir() and not p.name.endswith(".staging")):
        variant, hazard, rung = unit.name.rsplit("_", 2)
        if (variant, hazard) not in fits:
            raise Refused(f"refit/{unit.name} is not a fit of the closed inventory")
        if rung not in opening.COMPONENTS[rungs[hazard]]:
            raise Refused(f"refit/{unit.name}: the selection says N* of {hazard} is ({rungs[hazard]})")


def _model_ids(hazard: str, rung: str, inventory: pd.DataFrame, satellite: bool) -> list[str]:
    if rung == "a":  # no file: N* is P (protocol 8.4)
        return ["N", *(["N_noL2"] if satellite else []), *(["N_V1500"] if hazard == "fog" else [])]
    refit = inventory.loc[(inventory["item"] == "final_refit") & (inventory["hazard"] == hazard)]
    return [name for name in opening.MODEL_IDS[hazard] if opening.VARIANTS[name] in set(refit["variant"])]


def _features(unit: Path, record: dict, hazard: str, variant: str, rung: str) -> tuple[dict, dict]:
    """``(features, iterations or epochs)`` of one refit unit."""
    if rung == "d":
        from awr.nowcast import gru

        with_satellite = next(v for v in (*ladder.MAIN, *ladder.SECONDARY)
                              if (v.name, v.hazard) == (variant, hazard)).satellite
        return ({"step": gru.step_names(hazard, with_satellite), "static": gru.static_names(hazard)},
                {"epochs": record["epochs"]})
    models = artefact.load_joblib((unit / "models.joblib").read_bytes(), record["files"]["models.joblib"], unit.name)
    return ({str(lead): list(model["features"]) for lead, model in models.items()},
            {"iterations": {str(lead): model.get("iterations", model.get("solver_iterations"))
                            for lead, model in models.items()}})


def _model_entries(paths: opening.Paths, hazard: str, rung: str, ids: list[str], inventory: pd.DataFrame) -> dict:
    """``{model id: [entry per component of N*]}``, with the configuration checked against the ladder."""
    grid = inventory.loc[(inventory["item"] == "ladder") & (inventory["hazard"] == hazard)]
    inputs = read_unit(ladder_dir(paths) / "ladder" / f"main_{hazard}_a")
    out = {}
    for name in ids:
        variant = opening.VARIANTS[name]
        out[name] = []
        for component in opening.COMPONENTS[rung]:
            unit = ladder_dir(paths) / "refit" / f"{variant}_{hazard}_{component}"
            record = read_unit(unit)
            for key in ensemble.INPUTS:
                if record[key] != inputs[key]:
                    raise Refused(f"refit/{unit.name} was fitted with another {key} than the ladder")
            if "models.joblib" not in record["files"]:
                raise Refused(f"refit/{unit.name}: no models")
            config = record["config"]
            chosen = read_unit(ladder_dir(paths) / "ladder" / f"main_{hazard}_{component}")["config"]
            if config != chosen:
                raise Refused(f"refit/{unit.name}: configuration {config}, the ladder chose {chosen}")
            if json.dumps(config, sort_keys=True) not in set(grid.loc[grid["rung"] == component, "config"]):
                raise Refused(f"refit/{unit.name}: configuration {config} is not a ladder fit of the inventory")
            features, rounds = _features(unit, record, hazard, variant, component)
            out[name].append({"key": f"{REFIT_PREFIX}/{unit.name}/models.joblib",
                              "sha256": record["files"]["models.joblib"], "variant": variant, "rung": component,
                              "config": config, "features": features, **rounds})
    return out


def _input_manifests(paths: opening.Paths, rungs: dict) -> dict:
    out = {
        "base_table": _pinned(paths, "$AWR_DATA_DIR/phase8/dev/base_table/manifest.json"),
        "references": {f"{cut:%Y-%m-%d}": _pinned(paths, f"results/phase8/refs/cut_{cut:%Y-%m-%d}/manifest.json")
                       for cut in ladder.refs.CUTS},
        "g0_annex": _pinned(paths, opening.ANNEX_KEY),
        "daily_series": _pinned(paths, "results/phase8/g0/daily_series.csv"),
        "fit_inventory": _pinned(paths, opening.INVENTORY_KEY),
        **{name: _pinned(paths, key) for name, key in DATA_KEYS.items()},
    }
    dataset = "$AWR_DATA_DIR/phase8/dev/ladder/gru_dataset.json"  # (d) is a candidate of the selection
    if paths.file(dataset).is_file() or any(r in ("d", "e") for r in rungs.values()):
        out["gru_dataset"] = _pinned(paths, dataset)
    return out


def _check_dev_parts(paths: opening.Paths, frozen: dict) -> None:
    """Every development crop listed as counting is, byte for byte, that of its row in the pinned manifests."""
    entries = opening.sat_dev_entries(paths, frozen)
    root = sat_extract.output_root(paths.data_dir, "dev")
    for name in frozen["sat_dev_parts"]:
        if opening.sha(root / name) != entries[name]["sha256"]:
            raise Refused(f"{name}: development crop that is not that of its manifest")


def write(paths: opening.Paths) -> dict:
    """Writes the freeze and returns ``frozen_choices.json``.  The whole generation is prepared and checked aside;
    a failure leaves any freeze there was untouched."""
    opening.check_paths(paths)
    with _writer_lock(paths):
        _refuse_if_closed(paths)
        with tempfile.TemporaryDirectory(dir=paths.results, prefix=".freeze-") as folder:
            names = (*(artefact_key(h) for h in evaluate.HAZARDS), opening.ARTEFACTS_KEY, FROZEN)
            staged = {key: Path(folder) / key.rsplit("/", 1)[-1] for key in names}
            frozen = _prepare(paths, staged)
            _publish(paths, staged)
    return frozen


def _prepare(paths: opening.Paths, staged: dict) -> dict:
    """Writes the generation in ``staged`` and passes it through the check of the opening."""
    view = _Staged(paths.results, paths.repo, paths.data_dir, paths.custody_manifest, paths.allowlist, paths, staged)
    annex = opening.read_json(paths.file(opening.ANNEX_KEY), "G0 annex")
    rival, branch = annex["rival"], annex["satellite_branch"]
    satellite = branch != "none"
    selected = read_selection(paths)
    rungs = {hazard: selected["hazards"][hazard]["n_star"] for hazard in evaluate.HAZARDS}
    inventory = pd.read_csv(paths.file(opening.INVENTORY_KEY), dtype=str, keep_default_na=False)
    _check_refit_units(paths, rungs, inventory)
    entries = {h: _model_entries(paths, h, rungs[h], _model_ids(h, rungs[h], inventory, satellite), inventory)
               for h in evaluate.HAZARDS}
    models = {h: {name: [e["key"] for e in found] for name, found in entries[h].items()} for h in evaluate.HAZARDS}

    references = {name: _pinned(paths, key) for name, key in opening.REFERENCE_KEYS.items()}
    common = {
        "references": {name: {"key": ref["path"], "sha256": ref["sha256"]} for name, ref in references.items()},
        "code_sha256": {name: opening.sha(paths.repo / "awr/nowcast" / name) for name in ARTEFACT_CODE},
        "LAT_METAR_min": opening.LAT_METAR_MIN, "LAT_SAT_min": opening.LAT_SAT_MIN,
        "calendar": {"t0_minutes": [20, 50], "t_cut": "t0 - 8 min", "step_min": 30},
        "requirements_lock_sha256": opening.sha(paths.repo / "requirements-lock.txt"),
        "environment": opening.environment(),
    }
    artefacts = {h: {"schema": ARTEFACT_SCHEMA, "hazard": h, "rung": rungs[h], "models": entries[h], **common}
                 for h in evaluate.HAZARDS}
    manifest = {"schema": opening.ARTEFACTS_SCHEMA, "artefacts": [
        {"key": e["key"], "sha256": e["sha256"], "hazard": h, "variant": e["variant"], "rung": e["rung"],
         "config": e["config"], "cut": CUT}
        for h in evaluate.HAZARDS for found in entries[h].values() for e in found]}
    input_manifests = _input_manifests(paths, rungs)
    check_power(paths)
    chosen = {"selection": _pinned(paths, SELECTION_KEY), "power": _pinned(paths, POWER_KEY),
              "power_inputs": _pinned(paths, POWER_INPUTS_KEY)}
    _pinned(paths, opening.REFS_MANIFEST_KEY)

    for hazard, content in artefacts.items():
        opening.write_json(view.file(artefact_key(hazard)), content)
    opening.write_json(view.file(opening.ARTEFACTS_KEY), manifest)

    live_entries = (artefact.PREDICTOR, artefact.LIVE, *([SATELLITE_FACTORY] if satellite else []))
    pins = opening.pins(paths, live_entries)
    pins["code_sha256"] |= {name: opening.sha(paths.repo / name) for name in EXTRA_CODE}
    keys = [opening.ANNEX_KEY, opening.INVENTORY_KEY, opening.ARTEFACTS_KEY, opening.REFS_MANIFEST_KEY,
            *opening.REFERENCE_KEYS.values(), *(k for h in models.values() for ks in h.values() for k in ks),
            *(artefact_key(h) for h in evaluate.HAZARDS), *DATA_KEYS.values(),
            *([*opening.sat_manifests(paths), *opening.sat_dev_manifests(paths)] if satellite else [])]
    frozen = {
        **pins, "mode": "final" if paths == opening.REAL else "synthetic", "n_star_rung": rungs, "rival": rival,
        "satellite": {"branch": branch, "factory": SATELLITE_FACTORY,
                      "slot_anchor": annex["slot_grid"]["scan_end_anchor"]} if satellite else {"branch": "none"},
        "predictor": artefact.PREDICTOR, "references": dict(opening.REFERENCE_KEYS), "models": models,
        "files": {key: opening.sha(view.file(key)) for key in keys},
        "sat_dev_parts": sorted(sat_extract.valid_parts(paths.data_dir, "dev")) if satellite else [],
        "amendments_sha256": {name: opening.sha(paths.repo / name) for name in AMENDMENTS}, **chosen,
        "contrast_inventory": evaluate.contrasts(rival),
        "not_applicable": evaluate.not_applicable(rungs, models, satellite),
        "seeds": {"fit": ladder.SEED, "gru": list(ladder.GRU_SEEDS), "bootstrap": evaluate.sg.SEED},
        "input_manifests": input_manifests,
        "artefacts": {h: opening.sha(view.file(artefact_key(h))) for h in evaluate.HAZARDS},
        "live_artifact": artefact.LIVE,
        "gru_live_history": "pending" if any(r in ("d", "e") for r in rungs.values()) else "not_needed",
    }
    _check_dev_parts(view, frozen)
    opening.write_json(view.frozen, frozen)
    opening.check_frozen(view)
    return frozen

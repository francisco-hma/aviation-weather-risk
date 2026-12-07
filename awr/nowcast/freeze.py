"""The freeze (protocol 11; task T10): one artefact per hazard, ``artefacts.json`` and ``frozen_choices.json``.

Everything is checked before anything is written; ``frozen_choices.json`` keeps its name only if
``opening.check_frozen`` passes it.  Nothing is fitted or chosen: N* is that of ``selection.json`` and the models are
the refit units, read with ``ladder.read_unit``.
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from awr.nowcast import artefact, ensemble, evaluate, ladder, opening
from awr.nowcast.select_rung import POWER_KEY, SELECTION_KEY, Refused, ladder_dir, read_selection, read_unit

ARTEFACT_SCHEMA = "awr-phase8-artefact-v1"
AMENDMENTS = (opening.AMENDMENT, "docs/nowcast_protocol_amendment_02.md")
SATELLITE_FACTORY = "awr.nowcast.sat_features:CropSource"
# pinned beside ``opening.REQUIRED_CODE``
EXTRA_CODE = (
    "awr/nowcast/ladder.py", "awr/nowcast/gru.py", "awr/nowcast/gru_data.py", "awr/nowcast/ensemble.py",
    "awr/nowcast/live.py", "awr/nowcast/live_daily.py", "awr/nowcast/select_rung.py", "awr/nowcast/artefact.py",
    "awr/nowcast/freeze.py", "awr/nowcast/replay.py", "scripts/phase8_select.py", "scripts/phase8_freeze.py",
)
ARTEFACT_CODE = ("metar_text.py", "asof.py", "features.py", "satellite.py")
CUT = f"{opening.ARTEFACT_CUT:%Y-%m-%d}"
REFIT_PREFIX = "$AWR_DATA_DIR/phase8/dev/ladder/refit"
# Data behind the freeze (the record of the causal A0 fog of development, the AIP runway points and the ETOPO
# elevations): always required and recorded; in ``files`` for the opening that admits them, which requires them.
FOG_A0_KEY = "results/phase8/g0/fog_a0.json"
AIP_KEY = "awr/data/runways_spain.json"
ETOPO_KEY = "$AWR_DATA_DIR/static/etopo/etopo2022_60s_panel_domain.npz"
DATA_KEYS = {"fog_a0": FOG_A0_KEY, "aip_runways": AIP_KEY, "etopo": ETOPO_KEY}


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


def write(paths: opening.Paths) -> dict:
    """Writes the freeze and returns ``frozen_choices.json``."""
    opening.check_paths(paths)
    if paths.g3.exists():
        raise Refused("g3.json exists: the choices that passed G3 are not frozen again")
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
    chosen = {"selection": _pinned(paths, SELECTION_KEY), "power": _pinned(paths, POWER_KEY)}
    _pinned(paths, opening.REFS_MANIFEST_KEY)

    # nothing was written up to here
    for hazard, content in artefacts.items():
        opening.write_json(paths.file(artefact_key(hazard)), content)
    opening.write_json(paths.file(opening.ARTEFACTS_KEY), manifest)

    live_entries = (artefact.PREDICTOR, artefact.LIVE, *([SATELLITE_FACTORY] if satellite else []))
    pins = opening.pins(paths, live_entries)
    pins["code_sha256"] |= {name: opening.sha(paths.repo / name) for name in EXTRA_CODE}
    keys = [opening.ANNEX_KEY, opening.INVENTORY_KEY, opening.ARTEFACTS_KEY, opening.REFS_MANIFEST_KEY,
            *opening.REFERENCE_KEYS.values(), *(k for h in models.values() for ks in h.values() for k in ks),
            *(artefact_key(h) for h in evaluate.HAZARDS), *(opening.sat_manifests(paths) if satellite else []),
            *(key for key in DATA_KEYS.values() if opening.allowed_key(key))]
    frozen = {
        **pins, "mode": "final" if paths == opening.REAL else "synthetic", "n_star_rung": rungs, "rival": rival,
        "satellite": {"branch": branch, "factory": SATELLITE_FACTORY,
                      "slot_anchor": annex["slot_grid"]["scan_end_anchor"]} if satellite else {"branch": "none"},
        "predictor": artefact.PREDICTOR, "references": dict(opening.REFERENCE_KEYS), "models": models,
        "files": {key: opening.sha(paths.file(key)) for key in keys},
        "amendments_sha256": {name: opening.sha(paths.repo / name) for name in AMENDMENTS}, **chosen,
        "contrast_inventory": evaluate.contrasts(rival),
        "not_applicable": evaluate.not_applicable(rungs, models, satellite),
        "seeds": {"fit": ladder.SEED, "gru": list(ladder.GRU_SEEDS), "bootstrap": evaluate.sg.SEED},
        "input_manifests": input_manifests,
        "artefacts": {h: opening.sha(paths.file(artefact_key(h))) for h in evaluate.HAZARDS},
        "live_artifact": artefact.LIVE,
        "gru_live_history": "pending" if any(r in ("d", "e") for r in rungs.values()) else "not_needed",
    }
    opening.write_json(paths.frozen, frozen)
    try:
        opening.check_frozen(paths)
    except BaseException:
        paths.frozen.unlink(missing_ok=True)
        raise
    return frozen

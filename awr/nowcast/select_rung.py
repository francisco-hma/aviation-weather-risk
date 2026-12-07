"""Choice of N* on validation 2024 and power of H1-H6 (protocol 10 and 14.1; task T10; annex
``docs/nowcast_protocol_annex_t10.md``).

Everything reads the published units of the ladder (``ladder.read_unit`` first) and nothing with t0 or t_k in 2025.
Nothing is fitted: the hyper-parameters chosen on 2023 are only checked.  What is written here is validation, not
evidence.
"""
from __future__ import annotations

import io
import json
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pandas as pd

from awr import selection
from awr import significance as sg
from awr.custody import TEST_END, TEST_START, sha256_file
from awr.nowcast import ensemble, evaluate, ladder, opening, refs, sat_extract

ORDER = ("a", "b", "c", "d", "e")  # of simplicity (protocol 10.3)
ANCHOR = pd.Timestamp("2024-01-01", tz="UTC")
N_BOOT, N_BOOT_POWER = sg.N_BOOT_SE, sg.N_BOOT  # 2 000 for the rule, 10 000 for the power
SEED, BLOCK_DAYS, TIE = sg.SEED, sg.BLOCK_DAYS, 1e-12
WINDOW_BLOCKS, FAMILY_SIZE = sg.PROSPECTIVE_BLOCKS, 6
LABEL = "validation, not evidence"
SCHEMA = "awr-phase8-selection-v1"
KEY = ["icao", "t0", "lead"]
SELECTION_KEY = "results/phase8/selection/selection.json"
POWER_KEY = "results/phase8/selection/power.csv"
POWER_INPUTS_KEY = "results/phase8/selection/power_inputs.json"  # what power.csv was computed from
POWER_COLUMNS = ("contrast_id", "hazard", "comparator", "n_cases", "n_blocks_validation", "gain_validation",
                 "se_validation", "family_size", "n_blocks", "mde", "label", "mde_test_blocks")
NOTE_IFS, NOTE_WEIGHTING = "selection sensitive to the IFS gap", "sensitive to the weighting"


class Refused(SystemExit):
    pass


def ladder_dir(paths: opening.Paths) -> Path:
    return paths.data_dir / "phase8/dev/ladder"


def refuse_outside_validation(frame: pd.DataFrame, what: str) -> None:
    """Every case has a lead of 1 to 6 whole hours, and its t0 and t_k are both inside the validation of 2024."""
    if not frame["lead"].isin(range(1, 7)).all():
        raise Refused(f"{what}: a lead that is not a whole number of hours from 1 to 6 (validation of 2024)")
    t0 = pd.to_datetime(frame["t0"], utc=True)
    valid = t0 + pd.to_timedelta(frame["lead"], unit="h")
    if any(when.isna().any() or (when < ANCHOR).any() or (when >= TEST_START).any() for when in (t0, valid)):
        raise Refused(f"{what}: holds a case without a date, or with t0 or t_k outside the validation of 2024 "
                      "(before it, or from 2025 on)")


def read_unit(unit: Path) -> dict:
    try:
        return ladder.read_unit(unit)
    except ValueError as error:
        raise Refused(str(error)) from None


def predictions(unit: Path, record: dict, hazard: str, rung: str) -> pd.DataFrame:
    """The 2024 predictions of a unit that :func:`read_unit` has checked, one row per case, sorted by case."""
    name = f"{unit.name}/predictions.parquet"
    if "predictions.parquet" not in record["files"]:
        raise Refused(f"{name}: not in the manifest of the unit")
    data = (unit / "predictions.parquet").read_bytes()
    if opening.sha_bytes(data) != record["files"]["predictions.parquet"]:
        raise Refused(f"{name}: differs from the SHA-256 of its manifest")
    # the dates of these same bytes first: no label is materialised for a file that holds another period
    refuse_outside_validation(pd.read_parquet(io.BytesIO(data), columns=["t0", "lead"]), name)
    columns = [*KEY, "hazard", "variant", "event", "rung", "label", "p", "daily_present"]
    frame = pd.read_parquet(io.BytesIO(data), columns=columns)
    expected = {"hazard": hazard, "variant": "main", "event": evaluate.HEADLINE[hazard], "rung": rung}
    if not len(frame) or any(not frame[column].eq(value).all() for column, value in expected.items()):
        raise Refused(f"{name}: not the predictions of {unit.name}")
    frame = frame.assign(t0=pd.to_datetime(frame["t0"], utc=True), lead=frame["lead"].astype(int),
                         icao=frame["icao"].astype(str))
    if frame.duplicated(KEY).any() or not (np.isfinite(frame["p"]) & frame["p"].between(0, 1)).all():
        raise Refused(f"{name}: a case twice or without a probability")
    return frame.sort_values(KEY, kind="stable").reset_index(drop=True)


def check_hyperparameters(rung: str, record: dict) -> dict:
    """The configuration of a unit is the one its own 2023 scores choose (protocol 10.1); nothing is chosen again."""
    table = pd.DataFrame(record["scores"])
    if rung == "d":
        from awr.nowcast import gru

        grid = list(ladder.GRU_GRID)
        table["order"] = [grid.index({"hidden": int(h), "dropout": float(p)})
                          for h, p in zip(table["hidden"], table["dropout"])]
        table = table.sort_values("order")
        first = table.loc[table["log_loss"] - table["log_loss"].min() < gru.TIE].iloc[0]
        expected = {"hidden": int(first["hidden"]), "dropout": float(first["dropout"])}
    else:
        pooled = table.groupby("config")[["log_loss_sum", "n"]].sum()
        best = (pooled["log_loss_sum"] / pooled["n"]).idxmin()  # the first one in a tie
        row = table.loc[table["config"] == best].iloc[0]
        expected = {name: row[name].item() if hasattr(row[name], "item") else row[name]
                    for name in ladder.GRIDS[rung][0]}
    if record["config"] != expected:
        raise Refused(f"rung ({rung}): configuration {record['config']} is not the one of lowest 2023 loss {expected}")
    return {"config": record["config"], "lowest_2023_loss": True}


def read_candidates(paths: opening.Paths, hazard: str) -> tuple[pd.DataFrame, dict[str, dict], dict[str, str]]:
    """``(cases with one probability column per rung, record per rung, manifest SHA-256 per rung)``, all 12 airports.
    The five units must be there, on the same inputs and cases (annex L2): nothing is dropped or intersected."""
    folders = {rung: ladder_dir(paths) / "ladder" / f"main_{hazard}_{rung}" for rung in ORDER}
    records = {rung: read_unit(folder) for rung, folder in folders.items()}
    for rung in ORDER:
        for key in ensemble.INPUTS:
            if records[rung][key] != records["a"][key]:
                raise Refused(f"{hazard}: ({rung}) was fitted with another {key} than (a)")
    frames = {rung: predictions(folders[rung], records[rung], hazard, rung) for rung in ORDER}
    cases = frames["a"][[*KEY, "label", "daily_present"]].copy()
    for rung in ORDER:
        frame = frames[rung]
        if len(frame) != len(cases) or not frame[KEY].equals(cases[KEY]):
            raise Refused(f"{hazard}: ({rung}) does not hold the cases of (a)")
        for column in ("label", "daily_present"):
            if not np.array_equal(frame[column].to_numpy(), cases[column].to_numpy()):
                raise Refused(f"{hazard}: ({rung}) has another {column} than (a) for the same case")
        cases[rung] = frame["p"].to_numpy(float)
    manifests = {rung: sha256_file(folder / ladder.MANIFEST) for rung, folder in folders.items()}
    if records["e"].get("component_manifest_sha256") != {r: manifests[r] for r in ensemble.COMPONENTS}:
        raise Refused(f"{hazard}: (e) is not the mean of the (b), (c) and (d) of this selection; publish it again")
    mean = sum(cases[r].to_numpy(float) for r in ensemble.COMPONENTS) / len(ensemble.COMPONENTS)
    if not np.allclose(cases["e"].to_numpy(float), mean, rtol=0, atol=TIE):
        raise Refused(f"{hazard}: (e) is not the mean of the probabilities of (b), (c) and (d)")
    return cases, records, manifests


def one_se_rule(cases: pd.DataFrame) -> dict:
    """The rule of protocol 10.2-10.3 on pooled cases: ``{table, best, chosen}``."""
    o = cases["label"].to_numpy(float)
    squared = {rung: (cases[rung].to_numpy(np.float64) - o) ** 2 for rung in ORDER}
    loss = {rung: float(squared[rung].mean()) for rung in ORDER}
    best = next(rung for rung in ORDER if loss[rung] <= min(loss.values()) + TIE)
    boot = sg.BlockBootstrap(cases["t0"], anchor=ANCHOR, block_days=BLOCK_DAYS, n_boot=N_BOOT, seed=SEED)
    table, chosen = [], None
    for rung in ORDER:
        result = boot.mean_diff(squared[rung], squared[best])
        difference, se = float(result.estimate), float(result.se)
        within = bool(difference <= TIE or difference <= se)
        if chosen is None and within:
            chosen = rung
        table.append({"candidate": rung, "loss": loss[rung], "diff_vs_best": difference, "se": se,
                      "within_1se": within, "n_cases": len(cases), "n_blocks": int(boot.nb)})
    return {"table": table, "best": best, "chosen": chosen}


def _sensitivity(result: dict, n_star: str, note: str) -> dict:
    return {**result, "note": note if result["chosen"] not in (None, n_star) else None}


def _equal_weight(cases: pd.DataFrame) -> dict:
    found = selection.choose_global(cases, list(ORDER), o="label", init="t0", anchor=ANCHOR, n_boot=N_BOOT, seed=SEED)
    return {"table": found["table"].to_dict("records"), "best": found["best"], "chosen": found["chosen"]}


def select_hazard(paths: opening.Paths, hazard: str) -> dict:
    everything, records, manifests = read_candidates(paths, hazard)
    hyper = {rung: check_hyperparameters(rung, records[rung]) for rung in ("b", "c", "d")}
    cases = everything
    if hazard == "fog":  # annex L1: what is chosen is what H2 scores
        cases = everything.loc[everything["icao"] != evaluate.FOG_EXCLUDED].reset_index(drop=True)
    main = one_se_rule(cases)
    n_star = main["chosen"]
    daily = cases.loc[cases["daily_present"].to_numpy(bool)].reset_index(drop=True)
    with_daily = one_se_rule(daily) if len(daily) else {"table": [], "best": None, "chosen": None}
    return {
        "candidates": main["table"], "best": main["best"], "n_star": n_star,
        "with_daily": _sensitivity(with_daily, n_star, NOTE_IFS),
        "equal_airport_weight": _sensitivity(_equal_weight(cases), n_star, NOTE_WEIGHTING),
        "lezl_alternative": one_se_rule(everything)["chosen"] if hazard == "fog" else None,
        "hyperparameters": hyper,
        "hit_cap": {rung: bool(records[rung].get("hit_cap", False)) for rung in ORDER},  # annex L12
        "unit_manifest_sha256": manifests,
    }


def select(paths: opening.Paths) -> dict:
    hazards = {hazard: select_hazard(paths, hazard) for hazard in evaluate.HAZARDS}
    return {
        "schema": SCHEMA, "label": LABEL, "anchor": ANCHOR.isoformat(), "block_days": BLOCK_DAYS, "n_boot": N_BOOT,
        "seed": SEED, "tie": TIE, "hazards": hazards,
        "order": "--nstar " + ",".join(f"{h}={hazards[h]['n_star']}" for h in evaluate.HAZARDS),
    }


def _write_csv(path: Path, frame: pd.DataFrame) -> None:
    sat_extract._write_atomic(Path(path), frame.to_csv(index=False, lineterminator="\n").encode())


def write_selection(paths: opening.Paths) -> dict:
    opening.check_paths(paths)
    result = select(paths)
    opening.write_json(paths.file(SELECTION_KEY), result)
    rows = [{"hazard": hazard, **row, "label": LABEL}
            for hazard, found in result["hazards"].items() for row in found["candidates"]]
    _write_csv(paths.file(SELECTION_KEY).with_suffix(".csv"), pd.DataFrame(rows))
    return result


def read_selection(paths: opening.Paths) -> dict:
    """``selection.json``, only if the ladder units are still the ones it was computed from."""
    result = opening.read_json(paths.file(SELECTION_KEY), "selection.json")
    for hazard in evaluate.HAZARDS:
        for rung, digest in result["hazards"][hazard]["unit_manifest_sha256"].items():
            unit = ladder_dir(paths) / "ladder" / f"main_{hazard}_{rung}"
            read_unit(unit)
            if sha256_file(unit / ladder.MANIFEST) != digest:
                raise Refused(f"{unit.name} is not the unit the selection was computed from")
    return result


# --------------------------------------------------------------------------- power (protocol 14.1)
def _references(paths: opening.Paths) -> tuple[dict, pd.DataFrame, dict]:
    """``(P tables, C, D maps)`` of the cut 2024-01-01, checked against their manifest."""
    folder = paths.results / "refs" / f"cut_{ladder.VALIDATION_CUT:%Y-%m-%d}"
    ptables, climatology = ladder.load_refs(folder, pd.Timedelta(minutes=opening.LAT_METAR_MIN), ladder.VALIDATION_CUT)
    data = (folder / "maps.json").read_bytes()
    if opening.sha_bytes(data) != json.loads((folder / "manifest.json").read_bytes())["files"]["maps.json"]:
        raise Refused("cut_2024-01-01/maps.json: differs from the SHA-256 of its manifest")
    return ptables, climatology, json.loads(data)


def validation_frame(paths: opening.Paths, hazard: str, n_star: str, daily: pd.DataFrame) -> pd.DataFrame:
    """The 2024 cases of one hazard with ``o, p_N, p_P, p_C, p_D_B, p_D_A0``."""
    _, climatology, maps = _references(paths)
    folders = {name: ladder_dir(paths) / "ladder" / f"main_{hazard}_{rung}" for name, rung in
               (("p_N", n_star), ("p_P", "a"))}
    found = {name: predictions(folder, read_unit(folder), hazard, folder.name[-1]) for name, folder in folders.items()}
    if not found["p_N"][KEY].equals(found["p_P"][KEY]) or not np.array_equal(
            found["p_N"]["label"].to_numpy(), found["p_P"]["label"].to_numpy()):
        raise Refused(f"{hazard}: ({n_star}) and (a) do not hold the same cases and labels")
    frame = found["p_N"][KEY].assign(hazard=hazard, event=evaluate.HEADLINE[hazard],
                                     o=found["p_N"]["label"].to_numpy(float), p_N=found["p_N"]["p"],
                                     p_P=found["p_P"]["p"])
    frame["p_C"] = refs.climatology_at(climatology, frame)
    mine = daily.loc[daily["risk"] == hazard]
    for series in ("B", "A0"):
        fitted = maps.get(f"D_{series}_{hazard}")
        frame[f"p_D_{series}"] = np.nan if fitted is None else refs.apply_map(
            fitted, frame, refs.daily_at_cases(frame, mine, hazard, series))
    return frame


def test_blocks() -> int:
    """7-day blocks by t0 of the calendar of the closed test; no datum is read."""
    t0 = pd.date_range(TEST_START + pd.Timedelta(minutes=20), TEST_END, freq="30min", inclusive="left")
    return len(np.unique(sg.block_ids(t0, TEST_START, BLOCK_DAYS)))


def power(paths: opening.Paths, daily: pd.DataFrame) -> pd.DataFrame:
    """Minimum detectable effect of H1-H6, after the choice of N* and before the freeze."""
    if (pd.to_datetime(daily["init_time"], utc=True) >= TEST_START).any():
        raise Refused("the daily input holds a run from 2025 on")
    chosen = read_selection(paths)["hazards"]
    annex = opening.read_json(paths.file(opening.ANNEX_KEY), "G0 annex")
    frames = {h: validation_frame(paths, h, chosen[h]["n_star"], daily) for h in evaluate.HAZARDS}
    rows = []
    for contrast in evaluate.contrasts(annex["rival"]):
        if contrast["family"] != "principal":
            continue
        hazard, comparator = contrast["hazard"], contrast["comparator"]
        frame = frames[hazard]
        mask = (evaluate.eligible(frame, contrast) & np.isfinite(frame["p_N"]).to_numpy()
                & np.isfinite(frame[f"p_{comparator}"]).to_numpy())
        cases = frame.loc[mask]
        boot = sg.BlockBootstrap(cases["t0"], anchor=ANCHOR, block_days=BLOCK_DAYS, n_boot=N_BOOT_POWER, seed=SEED)
        result = boot.brier_diff(cases["p_N"], cases[f"p_{comparator}"], cases["o"])
        mde = sg.mde_for_contrast(boot, result, result.estimate, "negative", n_blocks=WINDOW_BLOCKS,
                                  family_size=FAMILY_SIZE)
        label = mde["label"]
        if comparator == "P" and chosen[hazard]["n_star"] == "a":
            label = evaluate.NA
        rows.append({
            "contrast_id": contrast["id"], "hazard": hazard, "comparator": comparator, "n_cases": int(mask.sum()),
            "n_blocks_validation": int(boot.nb), "gain_validation": result.estimate, "se_validation": result.se,
            "family_size": FAMILY_SIZE, "n_blocks": WINDOW_BLOCKS, "mde": mde["mde"], "label": label,
            "mde_test_blocks": sg.minimum_detectable_effect(result.se, boot.nb, test_blocks(), FAMILY_SIZE)["mde"],
        })
    return pd.DataFrame(rows, columns=list(POWER_COLUMNS))


def power_inputs(paths: opening.Paths) -> dict:
    """SHA-256 of the selection, the G0 annex and the references of the validation cut."""
    folder = paths.results / "refs" / f"cut_{ladder.VALIDATION_CUT:%Y-%m-%d}"
    names = ["manifest.json", *(key.rsplit("/", 1)[1] for key in opening.REFERENCE_KEYS.values())]
    return {
        "selection_sha256": sha256_file(paths.file(SELECTION_KEY)),
        "g0_annex_sha256": sha256_file(paths.file(opening.ANNEX_KEY)),
        "references_sha256": {name: sha256_file(folder / name) for name in names},
    }


def record_power(paths: opening.Paths, inputs: dict) -> None:
    opening.write_json(paths.file(POWER_INPUTS_KEY), {**inputs, "power_sha256": sha256_file(paths.file(POWER_KEY))})


def write_power(paths: opening.Paths, load_daily: Callable[[], pd.DataFrame]) -> pd.DataFrame:
    opening.check_paths(paths)
    inputs = power_inputs(paths)  # before they are read
    table = power(paths, load_daily())
    _write_csv(paths.file(POWER_KEY), table)
    record_power(paths, inputs)
    return table


def check_power(paths: opening.Paths) -> None:
    """``power.csv`` is that of this selection, annex and references, with the six principal contrasts."""
    for key in (POWER_KEY, POWER_INPUTS_KEY):
        if not paths.file(key).is_file():
            raise Refused(f"missing input of the freeze: {key}; run --power")
    found = opening.read_json(paths.file(POWER_INPUTS_KEY), "power_inputs.json")
    if found != {**power_inputs(paths), "power_sha256": sha256_file(paths.file(POWER_KEY))}:
        raise Refused("power: computed from another selection, G0 annex or references, or changed since; "
                      "run --power again")
    table = pd.read_csv(paths.file(POWER_KEY))
    rival = opening.read_json(paths.file(opening.ANNEX_KEY), "G0 annex")["rival"]
    principal = [(c["id"], c["hazard"], c["comparator"]) for c in evaluate.contrasts(rival)
                 if c["family"] == "principal"]
    if (tuple(table.columns) != POWER_COLUMNS
            or list(zip(table["contrast_id"], table["hazard"], table["comparator"])) != principal):
        raise Refused("power: not the six rows of the principal inventory")

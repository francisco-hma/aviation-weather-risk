"""Phase 7, block M3: the rolling origin of plan v4, section 6.1, for one candidate.

Three grids per candidate, each trained with the cases whose FOUR times are before its cut and scored on the
following calendar year:

====  ===========================  ==============================  ============================
year  grid trained with            configuration of the prediction  also used to choose
====  ===========================  ==============================  ============================
2022  2020-10 -> 2021-12           the default                      the configuration of 2023
2023  2020-10 -> 2022-12           the best of the 2022 grid        the configuration of 2024
2024  2020-10 -> 2023-12           the best of the 2023 grid        the configuration of the test
test  2020-10 -> 2024-12 (refit)   the best of the 2024 grid        --
====  ===========================  ==============================  ============================

"Best" is the smallest paired Brier (mean over the hazard's airports of each airport's mean Brier) of the year
the grid predicted; ties (difference < 1e-12) go to the largest ``l2`` in the logistic grid and to the first
configuration of ``GRIDS`` otherwise.  No configuration is ever chosen with the year it predicts.

A case is TRAINED at the origin of year Y when its latest time (``hi``) is before Y-01-01 -- the cases that
cross an EARLIER cut come back, as in the final refit of plan 2.2 -- and SCORED in year Y when all its times
are inside the year (``lo >= Y-01-01`` and ``hi < (Y+1)-01-01``); a case that crosses a cut is in neither.
The early-stopping year of boosting and nets is the last calendar year of the training window.

The experiments log (``experiments.csv``) has one row per evaluation (candidate x grid x configuration) and one
per final refit, with the trainings each of them used (the E7 inventory of the plan).
"""
from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from awr import fog_models as fm

ORIGINS = (2022, 2023, 2024)
FINAL_ORIGIN = 2025  # the refit with everything before 2025-01-01 (the test is not touched)
TIE = 1e-12


def year_start(y: int) -> pd.Timestamp:
    return pd.Timestamp(f"{y}-01-01", tz="UTC").as_unit("ns")


def train_mask(frame: pd.DataFrame, y: int) -> np.ndarray:
    """Cases with all four times before ``y``-01-01."""
    return (frame["hi"] < year_start(y)).to_numpy()


def score_mask(frame: pd.DataFrame, y: int) -> np.ndarray:
    """Cases with all four times inside calendar year ``y``."""
    return ((frame["lo"] >= year_start(y)) & (frame["hi"] < year_start(y + 1))).to_numpy()


def split_rows(train: pd.DataFrame, y: int):
    """``(sub_train, validation)`` of the early-stopping search of origin ``y``: validation = the training
    cases of the last calendar year (``lo >= (y-1)-01-01``), sub-train = the cases that end before it."""
    start = year_start(y - 1)
    return train[train["hi"] < start], train[train["lo"] >= start]


def paired_brier(df: pd.DataFrame, p, target: str, airports, icao: str = "icao") -> float:
    """Mean over ``airports`` of each airport's mean Brier score (every airport weighs the same)."""
    sq = (np.asarray(p, float) - df[target].to_numpy(float)) ** 2
    s = pd.Series(sq, index=df[icao].to_numpy()).groupby(level=0).mean()
    s = s.reindex(list(airports)).dropna()
    return float(s.mean()) if len(s) else float("nan")


def choose_config(losses: list[float], grid: list[dict], learner: str) -> int:
    """Index of the best configuration (plan 6.1); ties: the largest ``l2`` (logistic) or the first (otherwise)."""
    arr = np.asarray(losses, float)
    arr = np.where(np.isfinite(arr), arr, np.inf)
    best = arr.min()
    tied = [i for i, v in enumerate(arr) if v <= best + TIE]
    if learner == "logit":
        return max(tied, key=lambda i: (grid[i]["l2"], -i))
    return tied[0]


def default_index(grid: list[dict], default: dict) -> int:
    for i, g in enumerate(grid):
        if all(g.get(k) == v for k, v in default.items()):
            return i
    raise ValueError(f"the default configuration {default} is not in the grid")


@dataclass
class Candidate:
    id: str
    risk: str
    learner: str  # logit | hgb | mlp
    grid: list[dict]
    default: dict
    factory: Callable[[dict], object]  # configuration -> a model with fit(train, split) / predict(df)
    target: str  # label column of the objective
    airports: tuple[str, ...]  # the airports of the paired loss
    icao: str = "icao"
    notes: str = ""
    meta: dict = field(default_factory=dict)


def _row(cand, kind, origin, ci, cfg, ntr, nev, model, loss, secs) -> dict:
    return {
        "risk": cand.risk, "candidate": cand.id, "kind": kind, "origin": origin, "config_index": ci,
        "config": json.dumps(cfg, sort_keys=True), "train_rows": ntr, "eval_rows": nev,
        "evaluaciones": 1 if kind == "grid_eval" else 0, "entrenamientos": model.trainings,
        "aux_fits": model.aux_fits, "loss": loss, "seconds": round(secs, 1),
        "chosen_for_next": False, "used_in_predictions": False,
    }


def run_candidate(frame: pd.DataFrame, cand: Candidate, log=print, keep_final: bool = True) -> dict:
    """Run the three grids and the final refit of ``cand`` on ``frame`` (columns ``lo``, ``hi``, the label and
    the features).  Returns ``{"predictions", "experiments", "final_model", "chosen"}`` where ``predictions``
    has one row per scored case of 2022-2024 (index = frame index, ``year``, ``p``)."""
    rows, preds, chosen = [], [], {}
    losses_by_year: dict[int, list[float]] = {}
    pending = None  # configuration index to use for the next origin
    for y in ORIGINS:
        tr = frame[train_mask(frame, y)]
        ev = frame[score_mask(frame, y)]
        split = split_rows(tr, y)
        use = default_index(cand.grid, cand.default) if pending is None else pending
        chosen[y] = use
        losses, P = [], {}
        for ci, cfg in enumerate(cand.grid):
            t0 = time.time()
            model = cand.factory(cfg).fit(tr, split)
            p = np.asarray(model.predict(ev), float)
            loss = paired_brier(ev, p, cand.target, cand.airports, cand.icao)
            losses.append(loss)
            P[ci] = p
            r = _row(cand, "grid_eval", y, ci, cfg, len(tr), len(ev), model, loss, time.time() - t0)
            r["used_in_predictions"] = ci == use
            rows.append(r)
            log(f"{cand.risk} {cand.id} origin {y} cfg {ci + 1}/{len(cand.grid)} loss {loss:.5f} ({r['seconds']}s)")
        losses_by_year[y] = losses
        out = pd.DataFrame({"year": y, "p": P[use]}, index=ev.index)
        preds.append(out)
        pending = choose_config(losses, cand.grid, cand.learner)
        for r in rows[-len(cand.grid):]:
            r["chosen_for_next"] = r["config_index"] == pending
    # the final refit, chosen with the 2024 grid
    t0 = time.time()
    tr = frame[train_mask(frame, FINAL_ORIGIN)]
    cfg = cand.grid[pending]
    model = cand.factory(cfg).fit(tr, split_rows(tr, FINAL_ORIGIN))
    rows.append(_row(cand, "final_fit", FINAL_ORIGIN, pending, cfg, len(tr), 0, model, float("nan"), time.time() - t0))
    chosen[FINAL_ORIGIN] = pending
    return {"predictions": pd.concat(preds), "experiments": pd.DataFrame(rows), "chosen": chosen,
            "final_model": model if keep_final else None}


def candidate_grid(learner: str) -> list[dict]:
    return [dict(g) for g in fm.GRIDS[learner]]

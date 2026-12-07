"""Phase 8 ladder, rungs (a), (b) and (c): training and prediction (protocol 3.1, 8, 9, 10; plan T8).

(a) is P of ``refs`` (nothing is fitted here); (b) a logistic regression with L2 penalty per lead; (c) a
``HistGradientBoostingClassifier`` per lead.  Everything reads the base table of ``scripts/phase8_features.py``.
Nothing is ever subsampled (protocol 16): a case that belongs to a fit enters it.

Periods, by the ``tramo`` columns of the base table: fit 2012-2022, hyper-parameters and early stopping on 2023,
validation predictions on 2024; final refit on 2012-2024 with the configuration and iterations of the former.

Conventions fixed here (†), none of them written in the protocol:

* every model gets both METAR blocks whatever its hazard, but only the A0 of its own hazard (logit and
  indicator); what the protocol puts "at t_k" (solar elevation, A0) is that of the model's own lead;
* one configuration per hazard and rung, the one of lowest log-loss on the 2023 cases of its six leads together;
* (b): numeric features standardised on the fit rows, absent values at the fit mean plus one indicator per
  feature absent anywhere in the fit rows; the satellite class ``clm_px`` stays numeric; single precision;
* (c): the airport is 12 indicator columns (the library's native categorical copies the whole matrix twice, which
  does not fit the Mac); at most ``HGB_MAX_ITER`` iterations, and a (hazard, configuration, lead) that reaches
  them is fitted again with ``HGB_RETRY_MAX_ITER`` before 2024 is predicted (reaching that one too is recorded as
  ``hit_cap``); the early-stopping value is the iteration of lowest 2023 loss, with patience 10 and tolerance 1e-7;
* (c): the library estimates the bin thresholds of each feature on ``HGB_BIN_SAMPLE`` rows drawn with the seed
  (the trees are then built on every row);
* the sensitivity "2020-10 -> 2024" starts at 2020-10-15, where the daily model and the satellite start.
"""
from __future__ import annotations

import itertools
import json
import shutil
import warnings
from collections.abc import Callable, Mapping, Sequence
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import pyarrow.parquet as pq
from scipy.special import expit

from awr.custody import PHASE7_AIRPORTS, TEST_START, sha256_file
from awr.nowcast import features as ft
from awr.nowcast import refs
from awr.nowcast.daily import DAILY_START
from awr.nowcast.tramo import CUT_DELAY, TRAIN_START

SEED = 20261201
MASK_SHARE = 0.15
MASK_END = TEST_START - pd.Timedelta(days=1)
C_GRID = (0.01, 0.1, 1.0, 10.0)
HGB_GRID = tuple(
    {"learning_rate": rate, "max_leaf_nodes": leaves, "min_samples_leaf": leaf}
    for rate, leaves, leaf in itertools.product((0.05, 0.1), (15, 31), (50, 200))
)
GRU_GRID = tuple({"hidden": h, "dropout": d} for h, d in itertools.product((32, 64), (0.0, 0.2)))  # rung (d): T9
GRU_SEEDS = (20261201, 20261202, 20261203)
HGB_MAX_ITER = 600
HGB_RETRY_MAX_ITER = 1200
HGB_BIN_SAMPLE = 200_000  # fixed inside scikit-learn (_BinMapper subsample), not a parameter of the estimator
HGB_PATIENCE = 10
HGB_TOL = 1e-7
LOGIT_MAX_ITER = 2000
LOGIT_TOL = 1e-4
GRIDS = {"b": tuple({"C": c} for c in C_GRID), "c": HGB_GRID}
LEADS = ft.LEADS
N_SITES = len(PHASE7_AIRPORTS)  # the last N_SITES columns of every matrix: one indicator per airport


@dataclass(frozen=True)
class Variant:
    """One model of the closed inventory (protocol 8.4): its hazard, label, leads, features and fit start."""

    name: str
    hazard: str  # "wind" or "fog"
    event: str  # label columns y_<event>_k<lead>
    leads: tuple[int, ...] = LEADS
    satellite: bool = True
    start: pd.Timestamp | None = None


MAIN = (Variant("main", "wind", "wind"), Variant("main", "fog", "v800"))
SECONDARY = (
    Variant("without_l2", "wind", "wind", satellite=False),
    Variant("without_l2", "fog", "v800", satellite=False),
    Variant("v1500", "fog", "v1500"),
    Variant("wind3h", "wind", "wind3h", leads=(3, 4, 5, 6)),
    Variant("since_2020_10", "wind", "wind", start=DAILY_START),
    Variant("since_2020_10", "fog", "v800", start=DAILY_START),
)


def main_variant(hazard: str) -> Variant:
    return next(v for v in MAIN if v.hazard == hazard)


def secondaries(satellite: bool) -> tuple[Variant, ...]:
    """The secondaries of the branch: without satellite, N* without L2 and S2 do not exist (protocol 17)."""
    return tuple(v for v in SECONDARY if satellite or v.name != "without_l2")


def feature_names(hazard: str, lead: int, satellite: bool = True) -> list[str]:
    """Features of the model of one lead, without the airport (the last columns of every matrix)."""
    calendar = [n for n in ft.CALENDAR_COLUMNS if not n.startswith("sun_elev_k")] + [f"sun_elev_k{lead}_deg"]
    daily = [f"a0_{hazard}_{part}_k{lead}" for part in ("logit", "missing")]
    return [*ft.METAR_COLUMNS, *calendar, *daily, *(ft.SATELLITE_COLUMNS if satellite else ()), *ft.STATIC_COLUMNS]


# --------------------------------------------------------------------------- masking (protocol 8.2)
def mask_vectors() -> tuple[np.ndarray, np.ndarray]:
    """Per 7-day block from 2012-01-01 to 2024-12-31: ``(daily absent, satellite absent)``; the same two vectors
    for every cut and model."""
    n = (MASK_END - TRAIN_START).days // 7 + 1
    rng = np.random.default_rng(SEED)
    daily = rng.random(n) < MASK_SHARE
    return daily, rng.random(n) < MASK_SHARE


def mask_flags(t0) -> tuple[np.ndarray, np.ndarray]:
    t0 = pd.DatetimeIndex(t0)
    days = np.asarray((t0.normalize() - TRAIN_START) // pd.Timedelta(days=1), dtype=np.int64)
    daily, sat = mask_vectors()
    if len(days) and (days.min() < 0 or days.max() > (MASK_END - TRAIN_START).days):
        raise ValueError("masking is defined for training rows of 2012-2024 only")
    return daily[days // 7], sat[days // 7]


def apply_masking(X: np.ndarray, names: Sequence[str], t0) -> None:
    """Set the daily and the satellite features of the masked blocks to absent, in place."""
    daily, sat = mask_flags(t0)
    for i, name in enumerate(names):
        if name.startswith("a0_"):
            X[daily, i] = 1.0 if "_missing_" in name else np.nan
        elif name in ft.SATELLITE_COLUMNS:
            X[sat, i] = 1.0 if name == "sat_missing" else np.nan


# --------------------------------------------------------------------------- cases of the base table
PERIODS = {"train": ("tramo", "entrenamiento"), "internal": ("tramo", "validacion_interna"),
           "validation": ("tramo", "validacion"), "refit": ("tramo_refit", "entrenamiento")}


def check_tables(tables: Mapping[str, Path], t0s: pd.DatetimeIndex) -> None:
    """The 12 airports, each with exactly the issue times ``t0s``: a partial table would subsample silently."""
    if set(tables) != set(PHASE7_AIRPORTS):
        raise ValueError(f"the base table needs the 12 airports; got {sorted(tables)}")
    expected = pd.DatetimeIndex(t0s).as_unit("ns").asi8
    for site, path in tables.items():
        got = pq.read_table(path, columns=["icao", "t0"]).to_pandas()
        if not got["icao"].eq(site).all() or not np.array_equal(
                np.sort(pd.DatetimeIndex(got["t0"]).as_unit("ns").asi8), expected):
            raise ValueError(f"{site}: the base table does not hold every issue time of 2012-2024")


def case_mask(frame: pd.DataFrame, variant: Variant, lead: int, period: str) -> np.ndarray:
    """Cases of one fit or prediction: usable METAR of the hazard, a label, and membership of the period."""
    column, value = PERIODS[period]
    keep = (frame[f"has_metar_{variant.hazard}"].to_numpy(bool)
            & frame[f"y_{variant.event}_k{lead}"].notna().to_numpy()
            & (frame[f"{column}_k{lead}"] == value).to_numpy())
    if variant.start is not None and period in ("train", "refit"):
        keep &= (frame["t0"] >= variant.start).to_numpy()
    return keep


def _case_columns(variant: Variant, lead: int, period: str) -> list[str]:
    return ["icao", "t0", f"has_metar_{variant.hazard}", f"y_{variant.event}_k{lead}", f"{PERIODS[period][0]}_k{lead}"]


@dataclass
class Block:
    X: np.ndarray  # feature_names(lead, satellite), then the N_SITES airport indicators
    y: np.ndarray
    cases: pd.DataFrame  # icao, t0, daily_present (before any masking)
    names: list[str]


def _case_masks(tables: Mapping[str, Path], variant: Variant, lead: int, period: str) -> dict[str, np.ndarray]:
    keys = _case_columns(variant, lead, period)
    masks = {s: case_mask(pq.read_table(tables[s], columns=keys).to_pandas(), variant, lead, period)
             for s in PHASE7_AIRPORTS if s in tables}
    if not sum(int(m.sum()) for m in masks.values()):
        raise ValueError(f"{variant.name} {variant.hazard} lead {lead}: no case in {period}")
    return masks


def _airport_blocks(tables, variant: Variant, lead: int, period: str, masks, dtype: type):
    """``(first row, features, airport, y, cases)`` of one airport at a time; training periods come masked."""
    names = feature_names(variant.hazard, lead, variant.satellite)
    daily = f"a0_{variant.hazard}_missing_k{lead}"
    columns = list(dict.fromkeys([*_case_columns(variant, lead, period), *names, daily]))
    at = 0
    for site, keep in masks.items():
        frame = pq.read_table(tables[site], columns=columns).to_pandas().loc[keep]
        X = np.empty((len(frame), len(names)), dtype=dtype)
        for i, name in enumerate(names):
            X[:, i] = frame[name].to_numpy(dtype=dtype)
        cases = pd.DataFrame({"icao": site, "t0": pd.to_datetime(frame["t0"], utc=True).array,
                              "daily_present": frame[daily].to_numpy() == 0})
        if period in ("train", "refit"):
            apply_masking(X, names, cases["t0"])
        yield at, X, PHASE7_AIRPORTS.index(site), frame[f"y_{variant.event}_k{lead}"].to_numpy(), cases
        at += len(frame)


def load_block(tables: Mapping[str, Path], variant: Variant, lead: int, period: str,
               dtype: type = np.float64) -> Block:
    """One matrix, airport by airport into a preallocated array."""
    names = feature_names(variant.hazard, lead, variant.satellite)
    masks = _case_masks(tables, variant, lead, period)
    total = int(sum(m.sum() for m in masks.values()))
    X = np.zeros((total, len(names) + N_SITES), dtype=dtype)
    y = np.empty(total, dtype=np.int8)
    cases = []
    for at, values, airport, labels, rows in _airport_blocks(tables, variant, lead, period, masks, dtype):
        end = at + len(values)
        X[at:end, :len(names)] = values
        X[at:end, len(names) + airport] = 1
        y[at:end] = labels
        cases.append(rows)
    return Block(X, y, pd.concat(cases, ignore_index=True), names)


def load_design(tables: Mapping[str, Path], variant: Variant, lead: int,
                period: str) -> tuple[np.ndarray, dict, np.ndarray, list[str]]:
    """``(design, scaler, y, names)`` of a fit of (b): ``logistic_design(X, scaler_of(X))`` of the single-precision
    block, bit for bit, built in place so the raw matrix and the design are never held together."""
    names = feature_names(variant.hazard, lead, variant.satellite)
    p = len(names)
    masks = _case_masks(tables, variant, lead, period)
    total = int(sum(m.sum() for m in masks.values()))
    missing = np.zeros(p, bool)
    for _, values, *_ in _airport_blocks(tables, variant, lead, period, masks, np.float32):
        missing |= np.isnan(values).any(axis=0)
    absent = [int(i) for i in np.flatnonzero(missing)]
    design = np.zeros((total, p + len(absent) + N_SITES - 1), dtype=np.float32)
    y = np.empty(total, dtype=np.int8)
    first = p + len(absent)
    for at, values, airport, labels, _ in _airport_blocks(tables, variant, lead, period, masks, np.float32):
        end = at + len(values)
        design[at:end, :p] = values
        design[at:end, p:first] = np.isnan(values[:, absent])
        if airport == N_SITES - 1:  # deviation coding: the last airport is -1 in every column
            design[at:end, first:] = -1
        else:
            design[at:end, first + airport] = 1
        y[at:end] = labels
    mean, scale = np.zeros(p), np.ones(p)
    for i in range(p):
        mean[i], scale[i] = _moments(design[:, i])
        design[:, i] = _standardised(design[:, i], mean[i], scale[i])
    return design, {"mean": mean, "scale": scale, "absent": absent}, y, names


# --------------------------------------------------------------------------- (b) logistic regression
def _moments(values: np.ndarray) -> tuple[float, float]:
    present = values[~np.isnan(values)].astype(np.float64)
    if not len(present):
        return 0.0, 1.0
    sd = present.std()
    return present.mean(), sd if sd > 1e-12 else 1.0


def _standardised(values: np.ndarray, mean: float, scale: float) -> np.ndarray:
    z = (values.astype(np.float64) - mean) / scale
    return np.where(np.isnan(z), 0.0, z)


def scaler_of(X: np.ndarray) -> dict:
    """Mean, SD and absent columns of the features of the fit rows (the airport indicators are left out)."""
    p = X.shape[1] - N_SITES
    mean, scale, absent = np.zeros(p), np.ones(p), []
    for i in range(p):
        if np.isnan(X[:, i]).any():
            absent.append(i)
        mean[i], scale[i] = _moments(X[:, i])
    return {"mean": mean, "scale": scale, "absent": absent}


def logistic_design(X: np.ndarray, scaler: dict, dtype: type = np.float64) -> np.ndarray:
    """Standardised features, absent-value indicators and the deviation coding of the 12 airports."""
    p, absent = X.shape[1] - N_SITES, scaler["absent"]
    out = np.zeros((len(X), p + len(absent) + N_SITES - 1), dtype=dtype)
    for i in range(p):
        out[:, i] = _standardised(X[:, i], scaler["mean"][i], scaler["scale"][i])
    for j, i in enumerate(absent):
        out[:, p + j] = np.isnan(X[:, i])
    first = p + len(absent)
    for site in range(N_SITES - 1):  # deviation coding: the last airport is -1 in every column
        out[:, first + site] = X[:, p + site] - X[:, -1]
    return out


def fit_logistic(design: np.ndarray, y: np.ndarray, C: float) -> dict:
    """L2 logistic regression; a fit that does not converge raises instead of being used."""
    from sklearn.exceptions import ConvergenceWarning
    from sklearn.linear_model import LogisticRegression

    model = LogisticRegression(C=C, max_iter=LOGIT_MAX_ITER, tol=LOGIT_TOL)
    with warnings.catch_warnings():
        warnings.simplefilter("error", ConvergenceWarning)
        model.fit(design, y)
    return {"coef": model.coef_[0].astype(np.float64), "intercept": float(model.intercept_[0]),
            "solver_iterations": int(model.n_iter_[0])}


# --------------------------------------------------------------------------- (c) boosting
def fit_boosting(X: np.ndarray, y: np.ndarray, config: Mapping, *, X_val=None, y_val=None,
                 iterations: int | None = None) -> dict:
    """With ``X_val`` / ``y_val``: early stopping on them and the best iteration.  With ``iterations``: exactly that
    many, no stopping set (final refit, protocol 8.3)."""
    from sklearn.ensemble import HistGradientBoostingClassifier

    stopping = iterations is None
    if stopping == (X_val is None):
        raise ValueError("either a stopping set or a fixed number of iterations")
    for cap in (HGB_MAX_ITER, HGB_RETRY_MAX_ITER) if stopping else (int(iterations),):
        estimator = HistGradientBoostingClassifier(
            **config, max_iter=cap, early_stopping=stopping, scoring="loss", n_iter_no_change=HGB_PATIENCE,
            tol=HGB_TOL, categorical_features=None, random_state=SEED,
        )
        if stopping:
            estimator.fit(X, y, X_val=X_val, y_val=y_val)
        else:
            estimator.fit(X, y)
        hit = stopping and estimator.n_iter_ == cap  # the cap, not the patience, ended it
        if not hit:
            break
    # entry 0 of the scores is the model without trees
    best = int(np.argmax(estimator.validation_score_[1:])) + 1 if stopping else int(iterations)
    return {"estimator": estimator, "iterations": best, "max_iter": cap, "hit_cap": bool(hit)}


# --------------------------------------------------------------------------- prediction
def predict(model: Mapping, X: np.ndarray) -> np.ndarray:
    """Probability of a fitted (b) or (c) model on a matrix laid out as ``model['features']`` plus the airports."""
    if X.shape[1] != len(model["features"]) + N_SITES:
        raise ValueError("the matrix does not have the columns of the model")
    if model["rung"] == "b":
        # single precision first: the fit saw the features that way, archive and live must too
        design = logistic_design(X.astype(np.float32), model["scaler"])
        return expit(design @ model["coef"] + model["intercept"])
    for i, proba in enumerate(model["estimator"].staged_predict_proba(np.asarray(X, np.float64)), start=1):
        if i == model["iterations"]:
            return proba[:, 1]
    raise ValueError("the model has fewer iterations than it records")


def predict_frame(model: Mapping, frame: pd.DataFrame) -> np.ndarray:
    """Probability from base-table or live rows (``icao`` column or index, and the feature columns)."""
    icao = frame["icao"] if "icao" in frame else frame.index
    airports = np.eye(N_SITES)[[PHASE7_AIRPORTS.index(str(s)) for s in icao]]
    X = np.column_stack([frame[model["features"]].to_numpy(float), airports])
    return predict(model, X)


def log_loss_sum(y: np.ndarray, p: np.ndarray) -> float:
    p = np.clip(p, 1e-15, 1 - 1e-15)
    return float(-np.sum(np.where(y == 1, np.log(p), np.log1p(-p))))


def prediction_frame(block_cases: pd.DataFrame, y: np.ndarray, p: np.ndarray, variant: Variant, rung: str,
                     lead: int) -> pd.DataFrame:
    return pd.DataFrame({
        "icao": block_cases["icao"].to_numpy(), "t0": block_cases["t0"].array, "lead": np.int8(lead),
        "hazard": variant.hazard, "variant": variant.name, "event": variant.event, "rung": rung,
        "label": y.astype(np.int8), "p": p, "daily_present": block_cases["daily_present"].to_numpy(bool),
    })


# --------------------------------------------------------------------------- one rung of one variant
Measure = Callable[[str], object]


def _no_measure(step: str):
    return nullcontext()


def fit_rung(tables: Mapping[str, Path], variant: Variant, rung: str, configs: Sequence[Mapping],
             measure: Measure = _no_measure) -> dict:
    """The cut 2024 of one variant: fit on 2012-2022, score every configuration on 2023, predict 2024.

    Returns ``config`` (the one of lowest pooled 2023 log-loss, the first one in a tie), ``scores`` (one row per
    configuration and lead), and the ``models``, ``iterations`` and validation ``predictions`` of that one.
    """
    scores, models, predictions, targets, rows = [], {}, {}, {}, {}
    for lead in variant.leads:
        if rung == "b":
            design, scaler, y, names = load_design(tables, variant, lead, "train")
        else:
            train = load_block(tables, variant, lead, "train")
            y, names = train.y, train.names
        internal = load_block(tables, variant, lead, "internal")
        rows[lead] = {"train": len(y), "internal": len(internal.y)}
        for i, config in enumerate(configs):
            with measure(f"{variant.name} {variant.hazard} {rung} k{lead} {json.dumps(config)}"):
                if rung == "b":
                    model = fit_logistic(design, y, config["C"]) | {"scaler": scaler}
                else:
                    model = fit_boosting(train.X, y, config, X_val=internal.X, y_val=internal.y)
            model |= {"rung": rung, "features": names, "lead": lead, "config": dict(config)}
            loss = log_loss_sum(internal.y, predict(model, internal.X))
            scores.append({"lead": lead, "config": i, **config, "n": len(internal.y), "log_loss_sum": loss,
                           "iterations": model.get("iterations", model.get("solver_iterations")),
                           "max_iter": model.get("max_iter", LOGIT_MAX_ITER), "hit_cap": model.get("hit_cap", False)})
            models[i, lead] = model
        train = design = internal = None  # the fit matrices go before the validation one comes
        validation = load_block(tables, variant, lead, "validation")
        rows[lead]["validation"] = len(validation.y)
        for i in range(len(configs)):
            predictions[i, lead] = predict(models[i, lead], validation.X)
        targets[lead] = validation.cases, validation.y
        validation = None
    table = pd.DataFrame(scores)
    pooled = table.groupby("config")[["log_loss_sum", "n"]].sum()
    chosen = int((pooled["log_loss_sum"] / pooled["n"]).idxmin())
    return {
        "config": dict(configs[chosen]), "scores": table, "rows": rows,
        # boosting: the early-stopping value the final refit takes (protocol 8.3); none for the regression
        "iterations": {lead: models[chosen, lead].get("iterations") for lead in variant.leads},
        "models": {lead: models[chosen, lead] for lead in variant.leads},
        "predictions": pd.concat(
            [prediction_frame(*targets[lead], predictions[chosen, lead], variant, rung, lead) for lead in variant.leads],
            ignore_index=True),
    }


def refit_rung(tables: Mapping[str, Path], variant: Variant, rung: str, config: Mapping,
               iterations: Mapping[int, int] | None, measure: Measure = _no_measure) -> dict:
    """Final refit on 2012-2024 (cut 2025-01-01), no internal validation: ``{lead: model}``."""
    models = {}
    for lead in variant.leads:
        if rung == "b":
            design, scaler, y, names = load_design(tables, variant, lead, "refit")
        else:
            train = load_block(tables, variant, lead, "refit")
            y, names = train.y, train.names
        with measure(f"refit {variant.name} {variant.hazard} {rung} k{lead}"):
            if rung == "b":
                model = fit_logistic(design, y, config["C"]) | {"scaler": scaler}
            else:
                model = fit_boosting(train.X, y, config, iterations=iterations[lead])
        models[lead] = model | {"rung": rung, "features": names, "lead": lead, "config": dict(config), "rows": len(y)}
        train = design = None
    return models


# --------------------------------------------------------------------------- publication of one fit
MANIFEST = "manifest.json"


def publish(unit: Path, record: Mapping, *, models: Mapping | None = None,
            predictions: pd.DataFrame | None = None) -> None:
    """One fit as one folder: models, predictions and a manifest that pins both, built aside and renamed in one step.

    A run that dies half way leaves the previous unit whole, or none.  A joblib file is a pickle: load it only
    after :func:`read_unit` has checked it.
    """
    unit = Path(unit)
    staging = unit.with_name(unit.name + ".staging")
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    if predictions is not None:
        predictions.to_parquet(staging / "predictions.parquet", index=False, compression="zstd")
    if models is not None:
        joblib.dump(dict(models), staging / "models.joblib")
    files = {path.name: sha256_file(path) for path in sorted(staging.iterdir())}
    (staging / MANIFEST).write_text(json.dumps({**record, "files": files}, indent=2, sort_keys=True) + "\n")
    shutil.rmtree(unit, ignore_errors=True)
    staging.replace(unit)


def read_unit(unit: Path) -> dict:
    """The manifest of a published fit, only if every file it pins is there and unchanged.  Whoever reads
    predictions or models (rung selection, refit, freeze) goes through here."""
    unit = Path(unit)
    if not (unit / MANIFEST).is_file():
        raise ValueError(f"missing {unit}: no published fit")
    record = json.loads((unit / MANIFEST).read_text())
    for name, digest in record["files"].items():
        if not (unit / name).is_file() or sha256_file(unit / name) != digest:
            raise ValueError(f"{unit.name}/{name}: differs from the SHA-256 of its manifest")
    return record


# --------------------------------------------------------------------------- (a) persistence
STATE_OF = {"wind": "wind", "v800": "v800", "v1500": "v1500"}  # label event -> event of the state and of P


VALIDATION_CUT = refs.CUTS[1]  # 2024-01-01: the references that predict 2024


def load_refs(folder: Path, lat_metar: pd.Timedelta, cut: pd.Timestamp) -> tuple[dict, pd.DataFrame]:
    """``(ptables, climatology)`` of one cut as ``refs.write_refs`` wrote them, checked against their manifest."""
    folder = Path(folder)
    manifest = json.loads((folder / "manifest.json").read_text())
    if manifest["cut"] != refs.check_cut(cut).isoformat():
        raise ValueError(f"{folder.name}: references of the cut {manifest['cut']}, expected {cut.isoformat()}")
    for name in ("climatology.csv", "persistence.csv"):
        if sha256_file(folder / name) != manifest["files"][name]:
            raise ValueError(f"{folder.name}/{name}: differs from the SHA-256 of its manifest")
    if manifest["lat_metar_min"] != lat_metar / pd.Timedelta(minutes=1):
        raise ValueError("the references were built with another LAT_METAR")
    long = pd.read_csv(folder / "persistence.csv")
    ptables = {}
    for event in refs.EVENTS:
        ptables[event] = {}
        for level, keys in refs.LEVEL_KEYS.items():
            table = long.loc[long["event"].eq(event) & long["level"].eq(level), [*keys, "k", "n"]]
            ptables[event][level] = table.astype({k: "int64" for k in keys if k not in ("icao", "season")})
    return ptables, pd.read_csv(folder / "climatology.csv")


def persistence_predictions(tables: Mapping[str, Path], variant: Variant, ptables: dict, climatology: pd.DataFrame,
                            states: Callable[[str, pd.DatetimeIndex], pd.DataFrame],
                            period: str = "validation") -> pd.DataFrame:
    """Rung (a): P at the cases of the base table.  ``states(site, cutoffs)`` is ``refs.metar_state`` over the
    archive; it must reproduce the wind state and the usability the base table was built with."""
    if variant.event not in STATE_OF:
        raise ValueError(f"P is not defined for the event {variant.event}")
    event = STATE_OF[variant.event]
    out = []
    for lead in variant.leads:
        daily = f"a0_{variant.hazard}_missing_k{lead}"
        columns = [*_case_columns(variant, lead, period), daily, "wind_event_last_two", "has_metar_wind",
                   "has_metar_fog"]
        for site in (s for s in PHASE7_AIRPORTS if s in tables):
            frame = pq.read_table(tables[site], columns=list(dict.fromkeys(columns))).to_pandas()
            frame = frame.loc[case_mask(frame, variant, lead, period)].reset_index(drop=True)
            if not len(frame):
                continue
            state = states(site, pd.DatetimeIndex(frame["t0"]) - CUT_DELAY)
            usable = state["wind_usable" if variant.hazard == "wind" else "v800_usable"].to_numpy(bool)
            wind = np.where(state["wind_usable"].to_numpy(bool), state["wind"].to_numpy(float), np.nan)
            built = np.where(frame["has_metar_wind"], frame["wind_event_last_two"], np.nan)
            if not usable.all() or not np.array_equal(wind, built, equal_nan=True):
                raise ValueError(f"{site}: the METAR state differs from the base table (another LAT_METAR or file?)")
            cases = pd.DataFrame({"icao": site, "event": event, "t0": frame["t0"], "lead": lead,
                                  "state": state[event].to_numpy(float)})
            p = refs.persistence_at(ptables, climatology, cases)["p"].to_numpy(float)
            if np.isnan(p).any():
                raise ValueError(f"{site} lead {lead}: a case without P")
            cases["daily_present"] = frame[daily].to_numpy() == 0
            y = frame[f"y_{variant.event}_k{lead}"].to_numpy()
            out.append(prediction_frame(cases, y, p, variant, "a", lead))
    return pd.concat(out, ignore_index=True)


# --------------------------------------------------------------------------- closed fit inventory (protocol 8.4)
INVENTORY_COLUMNS = ("item", "variant", "hazard", "rung", "event", "leads", "config", "seeds", "features",
                     "fit_period", "stopping_period", "cut")


def inventory(satellite: bool = True) -> pd.DataFrame:
    """Every fit of the phase, and nothing else, for the satellite branch or the one without."""
    rows = []

    def add(item, variant="", hazard="", rung="", event="", leads=(), config=None, seeds=(), features="",
            fit="", stop="", cut=""):
        rows.append(dict(zip(INVENTORY_COLUMNS, (
            item, variant, hazard, rung, event, " ".join(map(str, leads)),
            json.dumps(config, sort_keys=True) if isinstance(config, dict) else (config or ""),
            " ".join(map(str, seeds)), features, fit, stop, cut))))

    every = "section 9, A0 of the hazard only" + ("" if satellite else " (satellite absent)")
    for v in MAIN:
        for rung, grid in (("b", GRIDS["b"]), ("c", GRIDS["c"]), ("d", GRU_GRID)):
            for config in grid:
                seeds = GRU_SEEDS if rung == "d" else ((SEED,) if rung == "c" else ())
                add("ladder", v.name, v.hazard, rung, v.event, v.leads, config, seeds, every,
                    "2012-01-01..2022-12-31", "2023", "2024-01-01")
        add("final_refit", v.name, v.hazard, "N*", v.event, v.leads, "chosen on 2023", features=every,
            fit="2012-01-01..2024-12-31", cut="2025-01-01")
    for v in secondaries(satellite):
        first = "2012-01-01" if v.start is None else f"{v.start:%Y-%m-%d}"
        used = every if v.satellite else "without satellite features and sat_missing"
        add("secondary", v.name, v.hazard, "N*", v.event, v.leads, "chosen on 2023", features=used,
            fit=f"{first}..2022-12-31", stop="2023", cut="2024-01-01")
        add("final_refit", v.name, v.hazard, "N*", v.event, v.leads, "chosen on 2023", features=used,
            fit=f"{first}..2024-12-31", cut="2025-01-01")
    for cut in (f"{c:%Y-%m-%d}" for c in refs.CUTS):
        for table in ("C", "P"):
            add(f"reference_{table}", hazard="wind", event="wind", cut=cut)
            for event in ("v800", "v1500"):
                add(f"reference_{table}", hazard="fog", event=event, cut=cut)
        for series, hazard in itertools.product(("B", "A0"), ("wind", "fog")):
            add(f"mapping_D_{series}", hazard=hazard, event=refs.MAP_EVENT[hazard], cut=cut)
    return pd.DataFrame(rows, columns=list(INVENTORY_COLUMNS))

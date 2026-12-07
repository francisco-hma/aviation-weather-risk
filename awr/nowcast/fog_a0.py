"""Causal A0 fog of 2022-07 to 2024-12: phase 3 L1 refitted per season, never with a later label.

The emissions of a run of season S (1 July to 30 June) use the fold ``S{S}``: hyper-parameter chosen on season
S-1, refit on every earlier season (``awr.a0_surface.fit_fog_l1``, frozen code).  The adapter of the airports
outside the eight source ones has no fit of its own: it averages the same model over the source airports.
Before 2022-07 there is no fold and the series is absent.  LEZL is a source airport (its own indicator) and is
descriptive only: it is never sealed live.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from awr import a0_surface as a0
from awr import fog
from awr import fog_pipeline as fp
from awr.config import DATA_DIR
from awr.custody import TEST_START
from awr.nowcast.custody import ALLOWLIST, TRAINING_ONLY, DevelopmentMetar, TrainingMetar
from awr.nowcast.tramo import utc

SEASONS = (2022, 2023, 2024)
OUTPUT = "phase8/daily/a0_fog.parquet"


def source_metar(site: str, data_dir: Path = DATA_DIR, allowlist: Path = ALLOWLIST) -> tuple[str, pd.DataFrame]:
    """``(path, valid and text)`` of a source airport, only from its pinned development copy."""
    reader = (TrainingMetar if site in TRAINING_ONLY else DevelopmentMetar)(data_dir, allowlist)
    return reader.metar_path(site), reader.metar(site, columns=["valid", "metar"])


def season_cut(season: int) -> pd.Timestamp:
    return utc(f"{season}-07-01")


def truncate_reports(reports: dict[str, pd.DataFrame], season: int) -> dict[str, pd.DataFrame]:
    return {site: rep[rep["valid"] < season_cut(season)] for site, rep in reports.items()}


def run_seasons(runs) -> np.ndarray:
    """Fold of each run (0: no causal fold).  An emission never precedes its run, so the season of the run is safe."""
    season = fog.season_of(runs)
    return np.where(np.isin(season, SEASONS), season, 0)


def fit_season(cases: pd.DataFrame, season: int) -> tuple[a0.FogL1, dict]:
    """Fit the fold of ``season`` on usable cases; nights from the start of the season are dropped first."""
    cut = season_cut(season).tz_localize(None)
    fold = a0.fog_fold(f"S{season}")
    before = cases[pd.to_datetime(cases["night"]) < cut]
    payload = a0.fit_fog_l1(before, fold)
    used = before[(before["night_k"] == 1) & (before["issue"] == "morning") & before["site"].isin(payload["sites"])]
    used = fp.purge(used[used["season"].isin(fold.train + fold.val)], fold.test)
    record = {
        "season": season, "fit_cut": season_cut(season).isoformat(), "train": list(fold.train), "val": list(fold.val),
        "last_fit_night": str(pd.to_datetime(used["night"]).max().date()), "n_fit_rows": payload["n_fit_rows"],
        "chosen_params": payload["chosen_params"],
        "model_sha256": hashlib.sha256(json.dumps(payload["model"], sort_keys=True).encode()).hexdigest(),
    }
    return a0.FogL1(payload), record


def season_predictions(model, icao: str, features: pd.DataFrame, season: int) -> pd.DataFrame:
    """V800 of night N1 for the runs of ``season`` whose night is before the test; absent without ensembles."""
    night = pd.to_datetime(features["night"])
    rows = features[(run_seasons(features["run"]) == season) & (night < TEST_START.tz_localize(None))]
    p = model.predict(rows)["v800"].to_numpy(float) if len(rows) else np.array([], float)
    return pd.DataFrame({
        "icao": icao,
        "init_time": pd.to_datetime(rows["run"]).dt.tz_localize("UTC"),
        "valid_time": pd.to_datetime(rows["night"]).dt.tz_localize("UTC"),
        "p": np.where(rows["has_ens"], p, np.nan),
        "fit_cut": season_cut(season),
        "descriptive": icao == "LEZL",
    }).reset_index(drop=True)

"""Causal daily probability series already available on disk for phase 8."""
from __future__ import annotations

import hashlib
from pathlib import Path

import pandas as pd
import pyarrow as pa
from scipy.special import logit

from awr.config import DATA_DIR
from awr.custody import NEW_AIRPORTS, PHASE7_AIRPORTS, PROSPECTIVE_ONLY, TEST_END, TEST_START, sha256_file
from awr.nowcast.asof import DailyBracket
from awr.nowcast.custody import ALLOWLIST, TEST_PREDICTIONS, DailySources
from awr.nowcast.labels import wind_event
from awr.nowcast.tramo import utc

DAILY_START = pd.Timestamp("2020-10-15", tz="UTC")
PROB_FLOOR = 1 / 164
FRAME_COLUMNS = {"wind": ["icao", "init_time", "valid_time", "lead_h"], "fog": ["icao", "run", "night"]}
PRED_COLUMNS = ["rid", "year", "p"]


def interpolate_logit(bracket: DailyBracket, valid: pd.Timestamp) -> float:
    """Clip the two probabilities and interpolate at the actual hours of the run."""
    valid = utc(valid)
    if not bracket.left_time <= valid <= bracket.right_time:
        raise ValueError("the daily bracket does not cover the valid time")
    left, right = logit([max(PROB_FLOOR, min(1 - PROB_FLOOR, p)) for p in (bracket.left, bracket.right)])
    if bracket.left_time == bracket.right_time:
        return float(left)
    weight = (valid - bracket.left_time) / (bracket.right_time - bracket.left_time)
    return float(left + weight * (right - left))


def _event_name(risk: str, station: str) -> str:
    return wind_event(station).event_id if risk == "wind" else "v800"


def _projection_sha256(frame: pd.DataFrame) -> str:
    table = pa.Table.from_pandas(frame, preserve_index=False).replace_schema_metadata()
    sink = pa.BufferOutputStream()
    with pa.ipc.new_stream(sink, table.schema) as writer:
        writer.write_table(table)
    return hashlib.sha256(sink.getvalue()).hexdigest()


def _with_provenance(
    data: pd.DataFrame, path: Path, root: Path, risk: str, series: str, cut, *, projection: bool = False,
) -> pd.DataFrame:
    return data.assign(
        event=data["icao"].map(lambda site: _event_name(risk, site)), risk=risk, series=series,
        source=path.relative_to(root).as_posix(), fit_cut=cut,
        source_sha256=_projection_sha256(data) if projection else sha256_file(path),
        hash_scope="columnas_probabilidades_y_claves" if projection else "fichero",
    )


def wind_a0(site: str, data_dir: Path = DATA_DIR, allowlist: Path = ALLOWLIST) -> pd.DataFrame:
    """Wind A0 probabilities and case keys only, even when the file contains verification columns."""
    spec = wind_event(site)
    legacy = site in PROSPECTIVE_ONLY
    rel = f"phase1/verif_{site}.parquet" if legacy else f"phase7/a0/predictions_wind_{site}.parquet"
    path = data_dir / rel
    probability = f"p_pool_cor_{spec.event_id}"
    cols = ["init_time", "valid_time", "lead_h", probability]
    data = DailySources(data_dir, allowlist).read(rel, cols)
    data = data.rename(columns={probability: "p"}).assign(icao=site)
    upper = TEST_END if legacy else TEST_START
    data = data.loc[(data["init_time"] >= DAILY_START) & (data["init_time"] < upper)]
    return _with_provenance(data, path, data_dir, "wind", "A0", data["init_time"], projection=True)


def rolling_b(risk: str, data_dir: Path = DATA_DIR, allowlist: Path = ALLOWLIST) -> pd.DataFrame:
    """Join the phase 7 rolling-origin predictions to their original case identities."""
    if risk not in ("wind", "fog"):
        raise ValueError(f"unknown risk {risk!r}")
    candidate = "V5" if risk == "wind" else "N7"
    sources = DailySources(data_dir, allowlist)
    rel = f"phase7/m3/pred_{risk}_{candidate}.parquet"
    path = data_dir / rel
    labels = {"run": "init_time", "night": "valid_time"}
    keys = sources.read(f"phase7/m3/frame_{risk}.parquet", FRAME_COLUMNS[risk]).rename(columns=labels)
    pred = sources.read(rel, PRED_COLUMNS)
    joined = pred.join(keys, on="rid", validate="one_to_one")
    if joined["init_time"].isna().any() or not joined["init_time"].dt.year.eq(joined["year"]).all():
        raise ValueError(f"{candidate}: rolling origin does not match the case keys")
    keep = joined["icao"].isin(NEW_AIRPORTS) & joined["init_time"].lt(TEST_START)
    if risk == "fog":
        keep &= joined["icao"].ne("LEZL")  # descriptive only, never sealed live
    before = joined.loc[keep]
    cut = pd.to_datetime(before["year"].astype(str), format="%Y", utc=True)
    return _with_provenance(before, path, data_dir, risk, "B", cut).assign(keys_sha256=_projection_sha256(keys))


def published_test(risk: str, sources: DailySources | None = None) -> pd.DataFrame:
    """Read the already published phase 7 probability columns. No closed observation source is used."""
    if risk not in ("wind", "fog"):
        raise ValueError(f"unknown risk {risk!r}")
    names = ["hazard", "icao", "event", "init_time", "valid_time", "lead_h", "night", "p_A0", "p_B"]
    sources = sources or DailySources()
    data = sources.read(TEST_PREDICTIONS, names)
    path = sources.path(TEST_PREDICTIONS)
    event = "main" if risk == "wind" else "V800"
    keep = data["hazard"].eq(risk) & data["event"].eq(event) & data["icao"].isin(PHASE7_AIRPORTS)
    if risk == "fog":
        keep &= data["night"].eq(1) & data["icao"].ne("LEZL")
    data = data.loc[keep & data["init_time"].ge(TEST_START) & data["init_time"].lt(TEST_END)]
    inputs = []
    for series in ("A0", "B"):
        fields = ["icao", "init_time", "valid_time", "lead_h", f"p_{series}"]
        series_data = data[fields].rename(columns={f"p_{series}": "p"})
        cut = pd.Timestamp("2024-07-01", tz="UTC") if risk == "fog" and series == "A0" else TEST_START
        if risk == "wind" and series == "A0":
            cut = series_data["init_time"]
        inputs.append(_with_provenance(series_data, path, sources.repo, risk, series, cut))
    return pd.concat(inputs, ignore_index=True)

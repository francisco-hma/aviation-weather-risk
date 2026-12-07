"""Causal daily probability series already available on disk for phase 8."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pandas as pd
import pyarrow as pa
from scipy.special import logit

from awr import crosswind_spain
from awr.config import DATA_DIR
from awr.custody import (
    NEW_AIRPORTS,
    PHASE7_AIRPORTS,
    PROSPECTIVE_ONLY,
    TEST_END,
    TEST_START,
    CustodyError,
    sha256_file,
)
from awr.nowcast.asof import DAILY_DELAY, DailyBracket
from awr.nowcast.custody import ALLOWLIST, RESULTS, TEST_PREDICTIONS, DailySources
from awr.nowcast.fog_a0 import OUTPUT as FOG_A0_OUTPUT
from awr.nowcast.labels import wind_event
from awr.nowcast.live_daily import WIND_LEADS
from awr.nowcast.tramo import utc

DAILY_START = pd.Timestamp("2020-10-15", tz="UTC")
PROB_FLOOR = 1 / 164
# Published files that git ignores (test_predictions.parquet) exist only in the main tree.
PUBLISHED_REPO = Path.home() / "portfolio/aviation-weather-risk"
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


def fog_a0_dev(data_dir: Path = DATA_DIR, record: Path = RESULTS / "g0/fog_a0.json") -> pd.DataFrame:
    """The causal A0 fog of ``scripts/phase8_fog_a0.py``, checked against the digest it recorded."""
    path = data_dir / FOG_A0_OUTPUT
    if sha256_file(path) != json.loads(record.read_text())["output_sha256"]:
        raise CustodyError(f"{FOG_A0_OUTPUT}: does not match the SHA-256 recorded when it was built")
    data = pd.read_parquet(path, columns=["icao", "init_time", "valid_time", "p", "fit_cut", "descriptive"])
    if (data["fit_cut"] > data["init_time"] + DAILY_DELAY).any():
        raise ValueError("a fog A0 fit uses labels after its emission")
    return _with_provenance(data, path, data_dir, "fog", "A0", data["fit_cut"])


def _absence_reason(site: str, risk: str, series: str, year: int) -> str:
    """Why a cell of the table is empty or incomplete by construction ('' when nothing is expected to lack)."""
    if risk == "fog" and site == "LEZL":
        if series == "B":
            return "LEZL niebla: B descriptivo, no se lee en T4"
        if year < 2022:
            return "descriptivo (LEZL); no hay pliegue causal antes de 2022-07"
        if year >= 2025:
            return "descriptivo (LEZL); no esta en test_predictions"
        return "descriptivo (LEZL): aeropuerto fuente, no se sella en vivo" + (
            "; ausente hasta 2022-06" if year == 2022 else ""
        )
    if series == "B" and year < 2022:
        return "sin predicciones de origen rodante antes de 2022"
    if series == "B" and site in PROSPECTIVE_ONLY:
        if year >= 2025:
            return "E-6 dejo solo agregados: no hay predicciones por caso de B"
        if risk == "fog":
            return "N7 vio sus etiquetas (el marco de ajuste incluye LEMD y LEMG)"
        return "V5 no se ajusto con LEMD ni LEMG: no hay predicciones de origen rodante suyas"
    if series == "A0" and risk == "fog":
        if year < 2022:
            return "no hay pliegue causal antes de 2022-07"
        if year == 2022:
            return "ausente hasta 2022-06: no hay pliegue causal"
        if year >= 2025 and site in PROSPECTIVE_ONLY:
            return "no estan en test_predictions y las fases 1 y 2 no publican niebla"
    if risk == "wind" and year == 2024:
        return "falta la racha de IFS del 2024-04-01 al 2024-11-12"
    return ""


def scheduled_cases(site: str, risk: str, year: int) -> pd.DataFrame:
    """The denominator of the table: every run of the year (and, in wind, lead 9-72 h inside the local window)."""
    first = max(pd.Timestamp(f"{year}-01-01", tz="UTC"), DAILY_START)
    last = min(pd.Timestamp(f"{year}-12-31", tz="UTC"), TEST_END - pd.Timedelta(days=1))
    runs = pd.date_range(first, last, freq="D")
    if risk == "fog":
        return pd.DataFrame({"init_time": runs})
    cases = pd.MultiIndex.from_product([runs, list(WIND_LEADS)], names=["init_time", "lead_h"]).to_frame(index=False)
    valid = cases["init_time"] + pd.to_timedelta(cases["lead_h"], unit="h")
    return cases[crosswind_spain.in_local_window(valid.to_numpy(), wind_event(site))]


def _span(values: pd.Series) -> str:
    low, high = (f"{pd.Timestamp(t):%Y-%m-%d}" for t in (values.min(), values.max()))
    return low if low == high else f"{low}..{high}"


def coverage_table(data: pd.DataFrame) -> pd.DataFrame:
    """Every airport, risk, series and year: present probabilities over the cases a daily pass schedules."""
    cells = {key: group for key, group in data.groupby(["icao", "risk", "series", data["init_time"].dt.year])}
    rows = []
    for site in PHASE7_AIRPORTS:
        for risk in ("wind", "fog"):
            for series in ("A0", "B"):
                for year in range(DAILY_START.year, TEST_END.year + 1):
                    cases = scheduled_cases(site, risk, year)
                    group = cells.get((site, risk, series, year))
                    present, source, digest, cut = 0, "ausente", "", ""
                    if group is not None:
                        keys = list(cases.columns)
                        found = cases.merge(group[[*keys, "p"]], on=keys, how="left", validate="one_to_one")
                        present = int(found["p"].count())
                    if present:
                        source, digest = (";".join(sorted(group[c].unique())) for c in ("source", "source_sha256"))
                        cut = _span(group["fit_cut"])
                    reason = _absence_reason(site, risk, series, year)
                    rows.append({
                        "aeropuerto": site, "riesgo": risk, "evento": _event_name(risk, site), "serie": series,
                        "periodo": str(year), "fuente": source, "corte_ajuste": cut, "hash": digest,
                        "casos": len(cases), "presentes": present, "cobertura": round(present / len(cases), 4),
                        "motivo": reason,
                    })
    return pd.DataFrame(rows)

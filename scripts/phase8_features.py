#!/usr/bin/env python3
"""Plan 3.1 base table: one row per (airport, t0), the features and the labels of the six leads.

``--check`` (default) reads only schemas and writes nothing.  ``--build`` writes the development table (t0 from
2012 to 2024) under ``$AWR_DATA_DIR/phase8/dev/base_table/``; it is run only after G0, with the latencies of
amendment A1.1 (any other value is refused).  ``--write-matrix`` writes ``results/phase8/g0/feature_matrix.csv``.

Satellite: ``--satellite module:factory`` (a zero-argument factory of ``awr.nowcast.features.SatelliteSource``)
with ``--sat-anchor``, the scan end of one slot, and ``--satellite-branch``, that of G0; or ``--no-satellite``.

``--build`` also writes ``manifest.json`` beside the table: latencies, satellite branch and slot grid, and the
SHA-256 of every airport.  A fit takes the table only if ``check_manifest`` matches it with the G0 annex.  The development source is
``awr.nowcast.sat_features:dev_source``, whose slots end 12 min 30 s after HH:00 and HH:30.
"""
from __future__ import annotations

import argparse
import importlib
import json
import resource
import sys
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from awr.config import DATA_DIR
from awr.custody import PHASE7_AIRPORTS, TEST_START, sha256_file
from awr.nowcast import features as ft
from awr.nowcast.asof import AsofReader, SlotCalendar
from awr.nowcast.custody import (
    ALLOWLIST,
    RESULTS,
    TEST_PREDICTIONS,
    DailySources,
    DevelopmentMetar,
    daily_columns,
)
from awr.nowcast.daily import fog_a0_dev, wind_a0
from awr.nowcast.fog_a0 import OUTPUT as FOG_A0_OUTPUT
from awr.nowcast.labels import report_events, window_labels
from awr.nowcast.live_daily import series_run
from awr.nowcast.metar_text import Report, from_iem
from awr.nowcast.refs import metar_state
from awr.nowcast.tramo import CUT_DELAY, TRAIN_START, Case, assign_tramo, utc

OUT = DATA_DIR / "phase8/dev/base_table"
MATRIX = RESULTS / "g0/feature_matrix.csv"
RSS_LIMIT = 1_500_000_000  # bytes

LABELS = (*(f"y_{event}_k{k}" for event in ("wind", "v800", "v1500") for k in ft.LEADS),
          *(f"y_wind3h_k{k}" for k in range(3, 7)))
TRAMOS = tuple(f"{name}_k{k}" for name in ("tramo", "tramo_refit") for k in ft.LEADS)
PROVENANCE = tuple(f"daily_{risk}_{part}" for risk in ft.RISKS for part in ("source", "sha256", "fit_cut"))
CERTIFICATE = tuple(f"cert_{name}" for name in ft.CERTIFICATE_COLUMNS)
USABLE = tuple(f"has_metar_{risk}" for risk in ft.RISKS)
TABLE_COLUMNS = ("icao", "t0", *USABLE, *ft.FEATURE_COLUMNS, *LABELS, *TRAMOS, *PROVENANCE, *CERTIFICATE)


def _type(name: str) -> pa.DataType:
    if name in USABLE:
        return pa.bool_()
    if name == "icao" or name.startswith("tramo") or name.endswith(("_source", "_sha256")):
        return pa.string()
    if name == "t0" or name.startswith("cert_") or name.endswith("_fit_cut"):
        return pa.timestamp("ns", tz="UTC")
    return pa.float64()


SCHEMA = pa.schema([(name, _type(name)) for name in TABLE_COLUMNS])


def _labels(station: str, reports: Sequence[Report], t0s: pd.DatetimeIndex) -> dict[str, np.ndarray]:
    """Labels from the last version of each report; none for a window that ends in the closed test."""
    near = [r for r in reports
            if t0s[0] - pd.Timedelta(hours=2) < r.observed_at <= t0s[-1] + pd.Timedelta(hours=6)
            and r.observed_at < TEST_START]
    events = report_events(station, near)
    out = {}
    for lead in ft.LEADS:
        valid = t0s + pd.Timedelta(hours=lead)
        closed = valid >= TEST_START
        windows = [("", window_labels(station, events, valid), ("wind", "v800", "v1500"))]
        if lead >= 3:
            windows.append(("3h", window_labels(station, events, valid, hours=3), ("wind",)))
        for suffix, table, names in windows:
            for name in names:
                out[f"y_{name}{suffix}_k{lead}"] = np.where(closed, np.nan, table[name].to_numpy(float))
    return out


def build_site(
    station: str, t0s: pd.DatetimeIndex, reports: Sequence[Report], daily: pd.DataFrame, reader: AsofReader,
    elevation_m: float, satellite: ft.SatelliteSource | None,
) -> pd.DataFrame:
    """Rows of one airport for the issue times ``t0s`` (sorted), through the same function as live.

    ``daily``: historical A0 rows (risk, icao, event, series, init_time, valid_time, p and provenance).
    """
    t0s = pd.DatetimeIndex(t0s)
    # Stable sort: the archive rule "first row of each observation" keeps the file order.
    reports = sorted((r for r in reports if r.station == station), key=lambda r: r.observed_at)
    observed = pd.DatetimeIndex([r.observed_at for r in reports], tz="UTC").as_unit("ns")
    cuts = (t0s - CUT_DELAY).as_unit("ns")
    left = observed.searchsorted(cuts - ft.LOOKBACK, side="left")
    right = observed.searchsorted(cuts, side="right")
    values = ft.ReportValues(station, reports[left[0]:right[-1]])
    daily = daily.loc[daily["icao"].eq(station) & daily["series"].eq("A0")]
    by_run = dict(iter(daily.groupby(["risk", "init_time"])))
    runs: dict = {}
    states = metar_state(station, reports, cuts, reader.lat_metar, live=reader.live).to_dict("records")

    rows = []
    for i, t0 in enumerate(t0s):
        run = (cuts[i] - reader.daily_delay).normalize()
        for risk in ft.RISKS:
            if (risk, run) not in runs:
                group = by_run.get((risk, run))
                runs[risk, run] = (None, None) if group is None else (series_run(group, risk, run), group.iloc[0])
        emission = ft.emission_features(
            station, t0, reader, versions=reports[left[i]:right[i]],
            daily={risk: runs[risk, run][0] for risk in ft.RISKS}, elevation_m=elevation_m, satellite=satellite,
            values=values, state=states[i],
        )
        row = {"icao": station, "t0": t0} | {f"has_metar_{risk}": emission.usable[risk] for risk in ft.RISKS}
        row |= emission.features
        for lead in ft.LEADS:
            case = Case(t0, lead)
            row[f"tramo_k{lead}"] = assign_tramo(case)
            row[f"tramo_refit_k{lead}"] = assign_tramo(case, refit=True)
        for risk in ft.RISKS:
            first = runs[risk, run][1]
            used = first is not None and emission.certificate[f"daily_run_{risk}"] is not None
            row[f"daily_{risk}_source"] = first["source"] if used else None
            row[f"daily_{risk}_sha256"] = first["source_sha256"] if used else None
            row[f"daily_{risk}_fit_cut"] = first["fit_cut"] if used else None
        row |= {f"cert_{name}": value for name, value in emission.certificate.items()}
        rows.append(row)
    table = pd.DataFrame(rows)
    table = table.assign(**_labels(station, reports, t0s))
    for name in TABLE_COLUMNS:
        if pa.types.is_timestamp(SCHEMA.field(name).type):
            table[name] = pd.to_datetime(table[name], utc=True).dt.as_unit("ns")
    return table[list(TABLE_COLUMNS)]


def peak_rss() -> int:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak if sys.platform == "darwin" else peak * 1024


class MetarArchive:
    """The development METAR of one airport, parsed one time window at a time.

    It holds only the verified bytes of the parquet; rows and reports exist for the window of a chunk.
    """

    def __init__(self, station: str, data: bytes):
        self.station, self.data = station, data

    def between(self, start: pd.Timestamp, end: pd.Timestamp) -> list[Report]:
        """Reports observed in [start, end] and before the closed test, in file order."""
        window = [("valid", ">=", start.to_pydatetime()), ("valid", "<=", end.to_pydatetime()),
                  ("valid", "<", TEST_START.to_pydatetime())]
        table = pq.read_table(pa.BufferReader(self.data), columns=["valid", "metar"], filters=window)
        return list(from_iem(self.station, table.to_pandas()))


def write_site(
    path: Path, chunks: Iterable[pd.DatetimeIndex], station: str,
    load: Callable[[pd.Timestamp, pd.Timestamp], Sequence[Report]], daily, reader, elevation_m, satellite,
) -> None:
    """One parquet per airport, a row group per chunk; published only when complete.

    ``load(start, end)`` gives the reports of one chunk with its overlap: the look-back of the features before the
    first cut and the label window of the last lead after the last issue.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".partial")
    try:
        with pq.ParquetWriter(partial, SCHEMA, compression="zstd") as writer:
            for t0s in chunks:
                reports = load(t0s[0] - CUT_DELAY - ft.LOOKBACK, t0s[-1] + pd.Timedelta(hours=max(ft.LEADS)))
                table = build_site(station, t0s, reports, daily, reader, elevation_m, satellite)
                writer.write_table(pa.Table.from_pandas(table, schema=SCHEMA, preserve_index=False))
                if peak_rss() > RSS_LIMIT:
                    raise MemoryError(f"{station}: peak RSS above {RSS_LIMIT / 1e9} GB")
        partial.replace(path)
    finally:
        partial.unlink(missing_ok=True)


def month_chunks() -> list[pd.DatetimeIndex]:
    t0 = pd.date_range(TRAIN_START + pd.Timedelta("20min"), TEST_START, freq="30min", inclusive="left")
    months = t0.year * 12 + t0.month
    return [t0[months == month] for month in months.unique()]


MANIFEST = "manifest.json"


def _write_manifest(folder: Path, manifest: dict) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    partial = folder / (MANIFEST + ".partial")
    partial.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    partial.replace(folder / MANIFEST)


def open_manifest(folder: Path, settings: dict, sites: Sequence[str]) -> dict:
    """The manifest before ``sites`` are rebuilt: without their pins, and without any pin if ``settings`` changed."""
    path = Path(folder) / MANIFEST
    old = json.loads(path.read_text()) if path.is_file() else {}
    files = old.get("files", {}) if {k: v for k, v in old.items() if k != "files"} == settings else {}
    manifest = settings | {"files": {s: h for s, h in files.items() if s not in sites}}
    _write_manifest(Path(folder), manifest)
    return manifest


def pin_site(folder: Path, manifest: dict, site: str) -> None:
    manifest["files"][site] = sha256_file(Path(folder) / f"{site}.parquet")
    _write_manifest(Path(folder), manifest)


def check_manifest(folder: Path, annex: dict) -> dict[str, str]:
    """Refuse a base table that was not built with the latencies, satellite branch and slot grid of the G0 annex,
    or whose 12 parquets are not the ones that build wrote.  Returns the verified SHA-256 of each airport."""
    folder = Path(folder)
    if not (folder / MANIFEST).is_file():
        raise SystemExit(f"no manifest of the base table in {folder}")
    manifest = json.loads((folder / MANIFEST).read_text())
    for built, stated in (("lat_metar_min", "LAT_METAR_min"), ("lat_sat_min", "LAT_SAT_min"),
                          ("satellite_branch", "satellite_branch")):
        if manifest.get(built) != annex[stated]:
            raise SystemExit(f"base table built with {built} = {manifest.get(built)!r}; G0 states {annex[stated]!r}")
    if annex["satellite_branch"] != "none":
        grid, stated = manifest.get("slot_grid") or {}, annex["slot_grid"]
        step = pd.Timedelta(minutes=stated["step_min"])
        if grid.get("step_min") != stated["step_min"] or (
                utc(grid["scan_end_anchor"]) - utc(stated["scan_end_anchor"])) % step:
            raise SystemExit("base table built on another satellite slot grid than that of G0")
    for site in PHASE7_AIRPORTS:
        path = folder / f"{site}.parquet"
        if not path.is_file() or manifest["files"].get(site) != sha256_file(path):
            raise SystemExit(f"base table {site}: not the file its manifest pins")
    return {site: manifest["files"][site] for site in PHASE7_AIRPORTS}


def build(lat_metar: pd.Timedelta, lat_sat: pd.Timedelta, calendar: SlotCalendar | None, satellite,
          sites: Sequence[str], branch: str = "none") -> None:
    if (branch == "none") != (calendar is None):
        raise ValueError("the satellite branch and the slot calendar disagree")
    reader = AsofReader(live=False, lat_metar=lat_metar, lat_sat=lat_sat, slot_calendar=calendar)
    metar, elevations = DevelopmentMetar(), ft.airport_elevations()
    fog = fog_a0_dev()
    grid = None if calendar is None else {"scan_end_anchor": calendar.anchor.isoformat(),
                                          "step_min": calendar.step // pd.Timedelta(minutes=1)}
    manifest = open_manifest(OUT, {
        "lat_metar_min": lat_metar // pd.Timedelta(minutes=1), "lat_sat_min": lat_sat // pd.Timedelta(minutes=1),
        "satellite_branch": branch, "slot_grid": grid}, sites)
    for site in sites:
        archive = MetarArchive(site, metar.read_bytes(metar.metar_path(site)))
        daily = pd.concat([wind_a0(site), fog.loc[fog["icao"].eq(site)]], ignore_index=True)
        daily = daily.loc[daily["init_time"] < TEST_START]
        write_site(OUT / f"{site}.parquet", month_chunks(), site, archive.between, daily, reader, elevations[site], satellite)
        pin_site(OUT, manifest, site)
        print(f"{site}: written, peak RSS {peak_rss() / 1e9:.2f} GB", flush=True)


def load_satellite(spec: str) -> ft.SatelliteSource:
    module, _, name = spec.partition(":")
    return getattr(importlib.import_module(module), name)()


def check_inputs(satellite: str | None) -> list[str]:
    """Problems found in what a build would read: schemas (parquet footers), pins, elevations, matrix, source."""
    allowed = json.loads(ALLOWLIST.read_text())
    pinned = {**allowed.get("files", {}), **allowed.get("daily", {})}
    metar, sources = DevelopmentMetar(), DailySources()
    needed = {metar.metar_path(site): ["valid", "metar"] for site in PHASE7_AIRPORTS}
    for rel, columns in daily_columns().items():
        if rel != TEST_PREDICTIONS and rel.startswith(("phase1/", "phase7/a0/")):
            needed[rel] = sorted(columns)
    needed[FOG_A0_OUTPUT] = ["icao", "init_time", "valid_time", "p", "fit_cut", "descriptive"]
    problems = []
    for rel, columns in needed.items():
        path = DATA_DIR / rel
        if not path.is_file():
            problems.append(f"{rel}: missing")
            continue
        if rel not in pinned and rel != FOG_A0_OUTPUT:
            problems.append(f"{rel}: not pinned")
        absent = set(columns) - set(pq.read_schema(sources.path(rel)).names)
        if absent:
            problems.append(f"{rel}: without {sorted(absent)}")
    try:
        ft.airport_elevations()
    except (OSError, ValueError) as error:
        problems.append(f"elevations: {error}")
    if not MATRIX.is_file() or not pd.read_csv(MATRIX, dtype=str, keep_default_na=False).equals(feature_matrix()):
        problems.append(f"{MATRIX.name}: does not match the code")
    if satellite:
        try:
            load_satellite(satellite)
        except (ImportError, AttributeError) as error:
            problems.append(f"satellite source {satellite}: {error}")
    return problems


# --------------------------------------------------------------------------- feature matrix
_FIELDS = {
    "s": ("viento, dddff", "velocidad media (kt)"),
    "g": ("viento, ff y Gfm", "máximo de media y racha (kt)"),
    "gust": ("viento, Gfm", "racha (kt); ausente sin grupo G"),
    "log_vis_m": ("visibilidad reinante / CAVOK", "log de metros (mínimo 1 m)"),
    "bkn_ovc_ft": ("capas BKN / OVC", "base más baja (ft)"),
    "vv_ft": ("VV", "visibilidad vertical (ft)"),
    "temp_c": ("TT/TdTd", "temperatura (°C)"),
    "dewp_c": ("TT/TdTd", "punto de rocío (°C)"),
    "dewpoint_depression_c": ("TT/TdTd", "T - Td (°C)"),
    "qnh_hpa": ("Qpppp", "QNH (hPa)"),
    "gust_missing": ("viento, Gfm", "1 si no hay racha"),
    "variable_wind": ("viento, VRB o sin dirección", "1 si es variable"),
    "rvr_present": ("grupo R../....", "1 si hay RVR"),
    "vv_present": ("VV", "1 si hay VV, también VV///"),
    "fg": ("tiempo presente", "1 si FG"),
    "br": ("tiempo presente", "1 si BR"),
    "dz": ("tiempo presente", "1 si DZ"),
    "ra": ("tiempo presente", "1 si RA"),
    "last_wind_event": ("viento", "indicador del evento efectivo en el último informe"),
    "wind_event_last_two": ("viento", "estado de P (refs.metar_state): evento en alguno de los dos últimos informes"),
    "wind_events_6h": ("viento", "informes con evento"),
    "hours_since_wind_event": ("viento", "horas desde el último informe con evento hasta t_cut"),
    "hours_since_vis_below_1000": ("visibilidad reinante", "horas desde visibilidad < 1 000 m hasta t_cut"),
}
_LOCAL = ("Franja local: en LEBL y LEMD (E3) el viento solo tiene casos con t_k en [07:00, 23:00) Europe/Madrid; "
          "el rasgo se calcula a todas horas.")
_METAR_CHECK = "Decodificador probado en test_nowcast_metar y test_nowcast_features; cobertura real sin medir aquí."
_SAT_CHECK = ("Productos y campos vistos en el piloto T3; cálculo en sat_features (CropSource), probado con recortes "
              "sintéticos.")


def _matrix_row(name: str) -> tuple[str, str, str, str, str, str, str]:
    """(fuente, campo, transformación, ventana, desde, huecos, nota) of one feature."""
    if name == "icao":
        return "estático", "indicativo OACI", "categórico (columna clave)", "-", "-", "ninguno", "12 aeropuertos."
    if name == "elevation_m":
        return ("AIP AD 2.12 (runways_spain.json); ETOPO", "umbral o zona de toma", "máximo (m)", "-", "-", "ninguno",
                "LEMD y LEMG: ETOPO en el punto de referencia. La misma que usan los rasgos de satélite.")
    if name in ft.METAR_COLUMNS:
        base, change = name, ""
        if name[:1] == "d" and name[2:4] == "h_":
            base, change = name[4:], f"cambio en {name[1]} h de: "
        if base.startswith(("crosswind_kt_", "tailwind_kt_")):
            kind = "cruzado" if base.startswith("cross") else "de cola"
            field, transform = "viento y rumbos del evento", f"viento {kind} (kt) de la cabecera {base[-1]}"
        else:
            field, transform = _FIELDS[base]
        wind = "wind" in base or base in ("s", "g", "gust", "gust_missing")
        part = "viento utilizable (dirección o VRB y velocidad)" if wind else "visibilidad reinante decodificable"
        gaps = f"sin informe con {part} en las 2 h previas a t_cut; grupo no informado"
        note = _METAR_CHECK
        if base.startswith(("crosswind", "tailwind")):
            gaps += "; aeropuerto con menos cabeceras en su evento"
        if wind:
            note = f"{_LOCAL} {note}"
        window = "últimas 6 h hasta t_cut - LAT_METAR"
        if base == "wind_event_last_two":
            window = "[t_cut - 2 h, t_cut], con observación + LAT_METAR <= t_cut"
        return "METAR y SPECI sin COR (IEM; AWC en vivo)", field, change + transform, window, "2012-01-01", gaps, note
    if name in ft.CALENDAR_COLUMNS:
        if name.startswith("solar_hour"):
            transform, window = f"{name[-3:]} de la hora solar verdadera", "t0"
        elif name.startswith("doy"):
            transform, window = f"{name[-3:]} del día del año (sin 29 de febrero)", "t0"
        else:
            transform = "elevación solar geométrica (grados), serie NOAA / Spencer"
            window = "t0" if "_t0_" in name else f"t0 + {name.split('_k')[1][0]} h"
        return "calendario", "hora UTC y punto de referencia", transform, window, "-", "ninguno", "Probado con casos."
    if name in ft.DAILY_COLUMNS:
        risk, lead = name.split("_")[1], name[-1]
        transform = ("logit de A0 recortado a [1/164, 1 - 1/164], interpolado en t_k" if "_logit_" in name
                     else "1 si el diario está ausente")
        window = f"pasada R con R + 8 h <= t_cut; t_k = t0 + {lead} h"
        if risk == "wind":
            gaps = "antes de 2020-10-15; racha de IFS del 2024-04-01 al 2024-11-12; plazo diario fuera de 9-72 h"
            return ("A0 viento (fases 7 y 1; manifiesto en vivo)", "p del evento efectivo", transform, window,
                    "2020-10-15", gaps, f"{_LOCAL} Cobertura en g0/daily_series.csv.")
        gaps = ("antes de 2022-07; t_k fuera de 00-12 UTC de la noche; desde t_cut 08:00 no cubre la noche en curso; "
                "LEZL en vivo")
        return ("A0 niebla (g0/fog_a0.json; manifiesto en vivo)", "p de V800 de la noche", transform, window,
                "2022-07-01", gaps,
                "LEZL: presente en el histórico (descriptivo) y ausente en vivo. Cobertura en g0/daily_series.csv.")
    window = "slot esperado: el más reciente de la rejilla con fin de barrido + LAT_SAT <= t_cut"
    gaps = "par del slot esperado ausente, incompleto o tardío (no se usa otro más antiguo)"
    if name == "sat_missing":
        field, transform = "presencia del par CLM + CTH", "1 si falta"
        gaps = "ninguno"
    else:
        base, change = name, ""
        if name.startswith(("d30_", "d60_")):
            base, change = name[4:], f"cambio frente al slot de -{name[1:3]} min de: "
            gaps += f"; slot de -{name[1:3]} min ausente (no se sustituye)"
        field, transform = {
            "clm_px": ("clase CLM", "clase del píxel del aeropuerto"),
            "cloud_frac_r1": ("clase CLM", "fracción con nube en 3 x 3"),
            "cloud_frac_r3": ("clase CLM", "fracción con nube en 7 x 7"),
            "low_frac_r1": ("CLM y altura CTH", "fracción con nube y segmento a < 1 000 m sobre el aeropuerto, 3 x 3"),
            "low_frac_r3": ("CLM y altura CTH", "fracción con nube y segmento a < 1 000 m sobre el aeropuerto, 7 x 7"),
            "cth_min_r1": ("altura CTH", "mínima de los segmentos con nube que tocan 3 x 3 (m)"),
        }[base]
        transform = change + transform
        if base == "cth_min_r1":
            gaps += "; sin nube en la ventana"
    return "MSG L2 CLM + CTH (EUMETSAT)", field, transform, window, "2020-10-15", gaps, _SAT_CHECK


def feature_matrix() -> pd.DataFrame:
    """``results/phase8/g0/feature_matrix.csv``: one row per feature (plan 5.3)."""
    rows = []
    for name in ("icao", *ft.FEATURE_COLUMNS):
        source, field, transform, window, start, gaps, note = _matrix_row(name)
        rows.append({
            "rasgo": name, "fuente": source, "campo": field, "transformación": transform, "ventana": window,
            "desde": start, "hasta": "-" if start == "-" else "2024-12-31 (tabla base); después, mismo código",
            "huecos": gaps, "comprobado": "sí", "nota": note,
        })
    return pd.DataFrame(rows)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="schemas only, writes nothing (default)")
    mode.add_argument("--build", action="store_true", help="write the development table (only after G0)")
    mode.add_argument("--write-matrix", action="store_true")
    parser.add_argument("--lat-metar-min", type=int)
    parser.add_argument("--lat-sat-min", type=int)
    parser.add_argument("--satellite", metavar="MODULE:FACTORY")
    parser.add_argument("--no-satellite", action="store_true")
    parser.add_argument("--sat-anchor", help="scan end (UTC) of one slot of the 30 min grid")
    parser.add_argument("--satellite-branch", choices=("mac", "mixed", "kaggle"), help="with --satellite (G0)")
    parser.add_argument("--site", choices=PHASE7_AIRPORTS)
    args = parser.parse_args(argv)
    if args.write_matrix:
        MATRIX.parent.mkdir(parents=True, exist_ok=True)
        feature_matrix().to_csv(MATRIX, index=False, lineterminator="\n")
        return
    if not args.build:
        problems = check_inputs(args.satellite)
        print("\n".join(problems) or "inputs ready")
        if problems:
            raise SystemExit(1)
        return
    if args.lat_metar_min is None or args.lat_sat_min is None:
        parser.error("--build needs --lat-metar-min and --lat-sat-min, the latencies of amendment A1.1")
    if bool(args.satellite) == args.no_satellite:
        parser.error("--build needs exactly one of --satellite or --no-satellite")
    if args.satellite and not (args.sat_anchor and args.satellite_branch):
        parser.error("--satellite needs --sat-anchor and --satellite-branch")
    calendar = SlotCalendar(utc(args.sat_anchor), pd.Timedelta(minutes=30)) if args.satellite else None
    build(pd.Timedelta(minutes=args.lat_metar_min), pd.Timedelta(minutes=args.lat_sat_min), calendar,
          load_satellite(args.satellite) if args.satellite else None, (args.site,) if args.site else PHASE7_AIRPORTS,
          args.satellite_branch if args.satellite else "none")


if __name__ == "__main__":
    main()

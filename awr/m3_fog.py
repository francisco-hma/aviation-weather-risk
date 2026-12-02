"""Phase 7, block M3 (fog): the case frame of the 17 airports for the candidates N1 to N6 (plan v4, 7.2).

One row per usable N1 night (run R at 00 UTC, issue 07:40, night 00-12 UTC of R + 1) of the learning period of
every airport of the 17: the eight source airports of phase 3 (LEMD, LEMG, LEDA, LEVD, LEJR, LEZG, LEZL, LEGR)
and the nine new ones.  Columns exactly as ``results/phase7/g0/feature_matrix.csv`` (E2):

* ``CAL + CORE`` of ``awr.fog_pipeline`` (the L1 predictors of phase 3, via ``awr.a0_surface.fog_features_from_parts``);
* ``onshore`` = max(0, s cos(d - theta)) with s and d the speed and the from-direction of the mean 10-m wind
  (mean of the IFS and GEFS ``u`` and ``v`` features) and theta the bearing towards the sea of E3; 0 for basin
  airports; ``ifs_tddmin``, ``gefs_tddmin``, ``onshore_x_tddmin`` (onshore x the mean of the two);
* ``rain24`` (1 if any METAR or SPECI observed in [R-1d 07:00, R 07:00) UTC has RA or DZ in the present weather
  of its text cut at the first TEMPO, BECMG, NOSIG or RMK; 0 if none; missing with fewer than 20 reports),
  ``rain24_x_cloud`` = rain24 x (1 - gefs_tcc_dusk / 100) and ``rain_missing``;
* the labels ``v1500, v800, v550`` of the night (``awr.fog.night_table``), ``ok`` (>= 10 of the 12 UTC hours).

Reading.  The ten new airports ONLY through ``awr.custody.DevReader``.  The seven old source airports
(phase 3, not in custody) through the files of ``$AWR_DATA_DIR/ens_fog`` and the METAR source of phase 3 with
the G4 authorisation that ``results/phase3/test_opened.json`` already records, cutting every file at
2025-01-01 BEFORE parsing (nothing from 2025 on is read into a table).
"""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pandas as pd

from awr import a0_surface as a0
from awr import custody as cu
from awr import fog
from awr import fog_pipeline as fp
from awr.config import DATA_DIR
from awr.crosswind import uv_to_speed_dir

REPO = Path(__file__).resolve().parent.parent
E3_PATH = REPO / "results" / "phase7" / "g0" / "site_descriptors.csv"
END = pd.Timestamp("2025-01-01", tz="UTC")
LAST_NIGHT = pd.Timestamp("2024-12-31")
FIRST_REPORT = pd.Timestamp("2020-09-01", tz="UTC")  # nothing before is needed: labels start 2020-10-16, rain 24 h earlier
NEW_FOG = tuple(a for a in cu.NEW_AIRPORTS if a not in fog.SITES_IFS)  # the nine airports of the fog family + LEZL below
SOURCE_OLD = tuple(a for a in fog.SITES_IFS if a != "LEZL")  # phase-3 airports read through the legacy path
SITES17 = (*fog.SITES_IFS, *NEW_FOG)  # LEMD first: the reference level of fm.Design (N1)
FAMILY_SITES = tuple(a for a in cu.NEW_AIRPORTS if a != "LEZL")  # the nine airports scored in fog (LEZL aparte)
SCORED_SITES = (*FAMILY_SITES, "LEZL")  # predictions are stored for these ten
MIN_RAIN_REPORTS = 20
TYPES = ("cuenca", "costa", "isla_relieve")

_CUT = re.compile(r"\b(?:TEMPO|BECMG|NOSIG|RMK)\b")
_WX = re.compile(r"^[-+]?(?:VC)?(?:MI|PR|BC|DR|BL|SH|TS|FZ)*(?:DZ|RA|SN|SG|PL|GR|GS|IC|UP|FG|BR|FU|VA|DU|SA|HZ|PY|PO|SQ|FC|SS|DS)+$")

FRAME_BASE = (
    "site", "icao", "tipo", "run", "night", "lo", "hi", "v1500", "v800", "v550", *fp.CAL, *fp.CORE, "ifs_u", "ifs_v",
    "gefs_u", "gefs_v", "ifs_tddmin", "gefs_tddmin", "gefs_tcc_dusk", "l0_pool", "onshore", "onshore_x_tddmin", "rain24",
    "rain24_x_cloud", "rain_missing", "obs_time_max", "avail_assumed", "tipo_costa", "tipo_isla_relieve",
)


# =========================================================================== present weather
def has_rain(text) -> bool:
    """RA or DZ in the present-weather groups of a METAR text cut at the first TEMPO, BECMG, NOSIG or RMK."""
    body = _CUT.split(str(text), maxsplit=1)[0]
    return any(("RA" in t or "DZ" in t) and _WX.match(t) is not None for t in body.split())


def rain_window(times: pd.Series, rain: np.ndarray, runs, hours=(-17, 7), min_reports: int = MIN_RAIN_REPORTS):
    """``(rain24, n_reports, obs_time_max)`` per run day R: the reports with observation time in
    [R + ``hours[0]`` h, R + ``hours[1]`` h) (default [R-1d 07:00, R 07:00)): 1 if any has rain, 0 if none,
    NaN with fewer than ``min_reports`` reports.  ``times`` sorted."""
    t = pd.DatetimeIndex(times).as_unit("ns").asi8
    runs = pd.DatetimeIndex(runs)
    lo = np.searchsorted(t, (runs + pd.Timedelta(hours=hours[0])).as_unit("ns").asi8, side="left")
    hi = np.searchsorted(t, (runs + pd.Timedelta(hours=hours[1])).as_unit("ns").asi8, side="left")
    cs = np.concatenate([[0], np.cumsum(np.asarray(rain, int))])
    n = hi - lo
    anyrain = (cs[hi] - cs[lo]) > 0
    out = np.where(n >= min_reports, anyrain.astype(float), np.nan)
    last = np.where(n > 0, t[np.clip(hi - 1, 0, len(t) - 1)], np.iinfo("int64").min)
    omax = pd.to_datetime(last, utc=True, unit="ns").where(n > 0)
    return out, n, omax


# =========================================================================== sources
def clean_metar(df: pd.DataFrame) -> pd.DataFrame:
    """The cleaning of ``awr.fog.read_metar``: no reconstructed ISD reports, one row per (time, text), sorted."""
    df = df[~df["metar"].fillna("").str.contains("IEM_DS3505", regex=False)]
    return df.drop_duplicates(["valid", "metar"]).sort_values("valid").reset_index(drop=True)


def site_descriptors(path: Path = E3_PATH) -> pd.DataFrame:
    return pd.read_csv(path).set_index("icao")


class NewSource:
    """The ten new airports: only the development allow-list."""

    def __init__(self, reader):
        self.reader = reader

    def metar(self, icao: str) -> pd.DataFrame:
        df = self.reader.metar(icao, columns=["valid", "metar"])
        df = df[(df["valid"] >= FIRST_REPORT) & (df["valid"] < END)]
        return clean_metar(df)

    def ens_parts(self, icao: str) -> dict[str, list[pd.DataFrame]]:
        out = {}
        for m in ("ifs", "gefs"):
            months = a0.available_months(self.reader, m, icao, root="ens_fog")
            if not months:
                raise FileNotFoundError(f"{icao}: no {m} ens_fog month in the development allow-list")
            out[m] = [self.reader.ens(m, icao, mo, root="ens_fog") for mo in months]
        return out


class LegacySource:
    """The seven old phase-3 source airports (not in custody): month files before 2025-01 and the METAR source
    cut at 2025-01-01 while reading (parquet filter)."""

    def __init__(self, auth=None, data_dir: Path = DATA_DIR):
        self.auth = auth if auth is not None else fog.authorize_g4(a0.FROZEN3, a0.OPENED3)
        self.data_dir = Path(data_dir)

    def metar(self, icao: str) -> pd.DataFrame:
        path = fog.metar_path(icao, True, self.data_dir, self.auth)
        df = pd.read_parquet(path, columns=["valid", "metar"], filters=[("valid", ">=", FIRST_REPORT), ("valid", "<", END)])
        return clean_metar(df)

    def ens_parts(self, icao: str) -> dict[str, list[pd.DataFrame]]:
        out = {}
        for m in ("ifs", "gefs"):
            files = [p for p in fog.ensemble_files(m, icao, True, self.data_dir, self.auth) if p.stem < "2025-01"]
            out[m] = [pd.read_parquet(p) for p in files]
        return out


# =========================================================================== the frame of one airport
def build_airport_frame(icao: str, source, desc: pd.DataFrame, runways: dict | None = None, log=print) -> pd.DataFrame:
    """Usable N1 nights of ``icao`` with every column of ``FRAME_BASE``."""
    lat = fog.SITE_LAT[icao] if icao in fog.SITE_LAT else a0.aip_latitude(icao, runways)
    mt = source.metar(icao)
    par = fog.parse_reports(mt["metar"].to_numpy())
    rep = pd.concat([mt[["valid"]].reset_index(drop=True), par.reset_index(drop=True)], axis=1)
    rep = pd.concat([rep, fog.report_events(rep, icao)], axis=1)
    nt = fog.night_table(rep, icao, FIRST_REPORT.tz_localize(None).normalize(), LAST_NIGHT)
    cases = a0.fog_features_from_parts(source.ens_parts(icao), icao, lat)
    cases = cases[cases["night"] <= LAST_NIGHT]
    lab = nt.reindex(pd.DatetimeIndex(cases["night"]))
    for e in fog.EVENTS_V:
        cases[e] = lab[e].to_numpy(float)
    cases["ok"] = lab["ok"].fillna(False).to_numpy(bool)
    rain = np.fromiter((has_rain(t) for t in mt["metar"].to_numpy()), bool, count=len(mt))
    r24, _, omax = rain_window(mt["valid"], rain, pd.DatetimeIndex(cases["run"]))
    cases["rain24"] = r24
    cases["rain_missing"] = np.isnan(r24).astype(float)
    cases["obs_time_max"] = omax.to_numpy() if hasattr(omax, "to_numpy") else omax
    cases["avail_assumed"] = pd.DatetimeIndex(cases["obs_time_max"]) + cu.LAT_METAR
    cases["rain24_x_cloud"] = cases["rain24"] * (1.0 - cases["gefs_tcc_dusk"] / 100.0)
    tipo = desc.loc[icao, "tipo"]
    theta = desc.loc[icao, "rumbo_mar_deg"]
    u, v = cases[["ifs_u", "gefs_u"]].mean(axis=1, skipna=False), cases[["ifs_v", "gefs_v"]].mean(axis=1, skipna=False)
    if tipo == "cuenca" or not np.isfinite(float(theta)):
        cases["onshore"] = 0.0
    else:
        _, d = uv_to_speed_dir(u.to_numpy(float), v.to_numpy(float))
        s = np.hypot(u.to_numpy(float), v.to_numpy(float))
        cases["onshore"] = np.where(np.isfinite(d), np.maximum(0.0, s * np.cos(np.deg2rad(d - float(theta)))), np.nan)
    cases["onshore_x_tddmin"] = cases["onshore"] * cases[["ifs_tddmin", "gefs_tddmin"]].mean(axis=1, skipna=False)
    cases["icao"] = icao
    cases["tipo"] = tipo
    cases["tipo_costa"] = float(tipo == "costa")
    cases["tipo_isla_relieve"] = float(tipo == "isla_relieve")
    cases["run"] = pd.DatetimeIndex(cases["run"]).tz_localize("UTC").as_unit("ns")
    cases["night"] = pd.DatetimeIndex(cases["night"]).tz_localize("UTC").as_unit("ns")
    cases["lo"] = cases["run"]
    cases["hi"] = cases["night"] + pd.Timedelta(hours=fog.WINDOW_H)
    keep = cases["ok"] & cases["has_ens"] & cases["v800"].notna() & cases["v1500"].notna() & cases["v550"].notna()
    out = cases.loc[keep, list(FRAME_BASE)].reset_index(drop=True)
    log(f"{icao}: {len(out)} usable N1 nights ({keep.size} runs)")
    return out

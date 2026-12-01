"""Download NOAA IGRA v2.2 radiosonde data for the Spanish stations and keep the upper levels.

Source: ``https://www.ncei.noaa.gov/pub/data/igra/data/data-por/{ID}-data.txt.zip`` (period of record,
updated daily; format ``igra2-data-format.txt``). Raw zips are cached under ``DATA_DIR/igra/raw``; per
station two tables are written to ``DATA_DIR/igra`` (parquet, zstd):

* ``{WMO}_soundings.parquet``: one row per sounding from ``start`` on (all of them, also those with no
  level in the kept range): ``station, time, launch, numlev, p_src, n_kept``.
* ``{WMO}_levels.parquet``: one row per pressure level with ``PMIN_HPA <= p <= PMAX_HPA``.

Conventions (IGRA2 format document):
    * ``time`` is the nominal hour in UTC (``HOUR``); ``launch`` the release time (``RELTIME``) as a UTC
      timestamp, moved to the adjacent day when the release is on the other side of midnight (a 00 UTC
      sounding released at 23:15 belongs to the day before). Null when missing; ``time`` falls back to the
      launch rounded to the hour when ``HOUR`` is 99.
    * ``p_hpa`` pressure in hPa; ``lvl_type`` 1 = standard pressure level, 2 = other pressure level;
      ``tropopause`` marks ``LVLTYP2 == 2``; ``etime_s`` seconds since launch.
    * ``gph_m`` geopotential height in metres (often missing at non-standard levels), ``t_c`` in degrees C,
      ``dpdp_c`` dewpoint depression in degrees C, ``wdir_deg`` degrees from north, ``wspd_ms`` in m/s.
    * ``-9999`` (missing) and ``-8888`` (removed by IGRA quality assurance) both become NaN.
    * ``rh_rep`` is the RH column of the raw file. **It is empty for all five stations in 2020+ (checked
      2026-12-01, 0 values in more than 250 000 levels each); the humidity in the raw file is the dewpoint
      depression.** ``rh_w_calc`` is computed here from ``t_c`` and ``dpdp_c`` as ``e_w(T - DPDP) / e_w(T)``
      (Murphy and Koop 2005), in percent over **liquid water**. IGRA2 does not say whether the dewpoint is
      over water or over ice below 0 C: relative humidity over ice (``rhi_from_dpdp``) rests on that
      assumption and is not stored. DPDP is missing for most levels above about 300 hPa (see the log).
"""
from __future__ import annotations

import argparse
import logging
import sys
import time
import zipfile
from collections.abc import Iterable, Iterator
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import requests

import awr  # noqa: F401  (sets SSL_CERT_FILE)
from awr.config import DATA_DIR

BASE = "https://www.ncei.noaa.gov/pub/data/igra"
STATION_LIST_URL = f"{BASE}/igra2-station-list.txt"
USER_AGENT = "awr-research-client/1.0 (academic weather research; polite batch download)"
SLEEP_S = 5.0
PMIN_HPA, PMAX_HPA = 100.0, 500.0  # plan needs 400-150 hPa with +-25 hPa margins; 500 and 100 as context

# IGRA2 id -> (name as in the IGRA2 station list, expected substring). Verified against the list on
# 2026-12-01 (see verify_stations); the phase 6 plan names Madrid, Barcelona, Huelva and Tenerife.
STATIONS: dict[str, str] = {
    "SPM00008221": "MADRID/BARAJAS",
    "SPM00008190": "BARCELONA SERVEI",
    "SPM00008383": "HUELVA",
    "SPM00008430": "MURCIA",
    "SPM00060018": "TENERIFE-GUIMAR",
}

log = logging.getLogger("awr.igra")


# ---------------------------------------------------------------------------- station list
def parse_station_list(text: str) -> dict[str, dict]:
    """Fixed-width IGRA2 station list -> {id: {lat, lon, elev, name, first, last, nobs}}."""
    out = {}
    for ln in text.splitlines():
        if len(ln) < 82 or not ln[:2].isalpha():
            continue
        try:
            out[ln[:11]] = {"lat": float(ln[12:20]), "lon": float(ln[21:30]), "elev": float(ln[31:37]),
                            "name": ln[41:71].strip(), "first": int(ln[72:76]), "last": int(ln[77:81]),
                            "nobs": int(ln[82:88])}
        except ValueError:
            continue
    return out


def verify_stations(listing: dict[str, dict], stations: dict[str, str] = STATIONS) -> None:
    """Raise if a wanted id is missing from the IGRA2 list or its name differs from the expected one."""
    for sid, name in stations.items():
        info = listing.get(sid)
        if info is None:
            raise ValueError(f"{sid} not in the IGRA2 station list")
        if name not in info["name"]:
            raise ValueError(f"{sid}: expected {name!r}, list says {info['name']!r}")


# ---------------------------------------------------------------------------- humidity helpers
def esat_liquid(t_k):
    """Saturation vapour pressure over liquid water in Pa (Murphy and Koop 2005, valid 123-332 K)."""
    t = np.asarray(t_k, dtype="float64")
    return np.exp(54.842763 - 6763.22 / t - 4.210 * np.log(t) + 0.000367 * t
                  + np.tanh(0.0415 * (t - 218.8)) * (53.878 - 1331.22 / t - 9.44523 * np.log(t) + 0.014025 * t))


def esat_ice(t_k):
    """Saturation vapour pressure over ice in Pa (Murphy and Koop 2005, valid above 110 K)."""
    t = np.asarray(t_k, dtype="float64")
    return np.exp(9.550426 - 5723.265 / t + 3.53068 * np.log(t) - 0.00728332 * t)


def rh_w_from_dpdp(t_c, dpdp_c):
    """RH over liquid water in percent from temperature and dewpoint depression (both degrees C)."""
    t = np.asarray(t_c, dtype="float64") + 273.15
    td = t - np.asarray(dpdp_c, dtype="float64")
    return 100.0 * esat_liquid(td) / esat_liquid(t)


def rhi_from_dpdp(t_c, dpdp_c):
    """RH over ice in percent, **assuming the reported dewpoint is over liquid water** at every T."""
    t = np.asarray(t_c, dtype="float64") + 273.15
    return rh_w_from_dpdp(t_c, dpdp_c) * esat_liquid(t) / esat_ice(t)


# ---------------------------------------------------------------------------- sounding parsing
_MISSING = (-9999, -8888)


def _num(s: str, scale: float = 1.0) -> float:
    s = s.strip()
    if not s:
        return np.nan
    v = int(s)
    return np.nan if v in _MISSING else v / scale


def parse_header(ln: str) -> dict:
    """Header record -> dict with nominal ``time``, ``launch`` (UTC, may be NaT) and metadata."""
    y, mo, d, hh = int(ln[13:17]), int(ln[18:20]), int(ln[21:23]), int(ln[24:26])
    rel = int(ln[27:31])
    launch = pd.NaT
    if rel != 9999 and rel // 100 <= 23:
        rh_, rm = divmod(rel, 100)
        rm = 0 if rm > 59 else rm  # 99 = only the release hour is known
        launch = pd.Timestamp(year=y, month=mo, day=d, hour=rh_, minute=rm, tz="UTC")
    if hh <= 23:
        time_ = pd.Timestamp(year=y, month=mo, day=d, hour=hh, tz="UTC")
        if launch is not pd.NaT:  # release on the other side of midnight
            if launch - time_ > pd.Timedelta(hours=12):
                launch -= pd.Timedelta(days=1)
            elif time_ - launch > pd.Timedelta(hours=12):
                launch += pd.Timedelta(days=1)
    else:
        time_ = launch.round("h") if launch is not pd.NaT else pd.NaT
    return {"time": time_, "launch": launch, "numlev": int(ln[32:36]), "p_src": ln[37:45].strip()}


def parse_level(ln: str) -> dict | None:
    """Data record -> level dict, or None for non-pressure levels / missing pressure."""
    ln = ln.rstrip("\n").ljust(51)
    if ln[0] not in "12":
        return None
    press = int(ln[9:15])
    if press in _MISSING:
        return None
    et = int(ln[3:8]) if ln[3:8].strip() else -9999
    etime = np.nan if et in _MISSING else (et // 100) * 60 + et % 100
    return {
        "p_hpa": press / 100.0, "lvl_type": int(ln[0]), "tropopause": ln[1] == "2", "etime_s": etime,
        "gph_m": _num(ln[16:21]), "t_c": _num(ln[22:27], 10), "rh_rep": _num(ln[28:33], 10),
        "dpdp_c": _num(ln[34:39], 10), "wdir_deg": _num(ln[40:45]), "wspd_ms": _num(ln[46:51], 10),
    }


def parse_soundings(lines: Iterable[str], station: str, start_year: int = 2020, pmin: float = PMIN_HPA,
                    pmax: float = PMAX_HPA) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Parse IGRA2 data lines -> (soundings, levels). Soundings before ``start_year`` are skipped unread."""
    snd, lev = [], []
    cur = None
    keep = False
    for ln in lines:
        if ln.startswith("#"):
            if cur is not None:
                cur["n_kept"] = n_kept
                snd.append(cur)
            keep = int(ln[13:17]) >= start_year
            cur = parse_header(ln) if keep else None
            if cur is not None:
                cur["station"] = station
            n_kept, sid = 0, len(snd)
            continue
        if not keep or not ln.strip():
            continue
        lv = parse_level(ln)
        if lv is None or not (pmin <= lv["p_hpa"] <= pmax):
            continue
        lv["snd"] = sid
        lev.append(lv)
        n_kept += 1
    if cur is not None:
        cur["n_kept"] = n_kept
        snd.append(cur)
    sdf = pd.DataFrame(snd, columns=["station", "time", "launch", "numlev", "p_src", "n_kept"])
    ldf = pd.DataFrame(lev)
    if ldf.empty:
        ldf = pd.DataFrame(columns=["snd", "p_hpa", "lvl_type", "tropopause", "etime_s", "gph_m", "t_c",
                                    "rh_rep", "dpdp_c", "wdir_deg", "wspd_ms"])
    sdf["time"] = pd.to_datetime(sdf["time"], utc=True)
    sdf["launch"] = pd.to_datetime(sdf["launch"], utc=True)
    ldf["station"] = station
    ldf["time"] = ldf["snd"].map(sdf["time"]) if len(ldf) else pd.Series(dtype="datetime64[ns, UTC]")
    ldf["launch"] = ldf["snd"].map(sdf["launch"]) if len(ldf) else pd.Series(dtype="datetime64[ns, UTC]")
    ldf["rh_w_calc"] = rh_w_from_dpdp(ldf["t_c"], ldf["dpdp_c"]) if len(ldf) else pd.Series(dtype="float64")
    ldf = ldf.drop(columns="snd")
    for c in ("p_hpa", "etime_s", "gph_m", "t_c", "rh_rep", "dpdp_c", "wdir_deg", "wspd_ms", "rh_w_calc"):
        ldf[c] = ldf[c].astype("float32")
    ldf["lvl_type"] = ldf["lvl_type"].astype("int8")
    ldf["tropopause"] = ldf["tropopause"].astype(bool)
    cols = ["station", "time", "launch", "p_hpa", "lvl_type", "tropopause", "etime_s", "gph_m", "t_c", "dpdp_c",
            "rh_w_calc", "rh_rep", "wdir_deg", "wspd_ms"]
    sdf = sdf.drop_duplicates(["time", "launch"]).sort_values("time").reset_index(drop=True)
    ldf = ldf[cols].sort_values(["time", "p_hpa"], ascending=[True, False]).reset_index(drop=True)
    return sdf, ldf


def zip_lines(path: Path) -> Iterator[str]:
    with zipfile.ZipFile(path) as z:
        name = z.namelist()[0]
        with z.open(name) as f:
            for raw in f:
                yield raw.decode("latin-1")


# ---------------------------------------------------------------------------- download
def raw_path(station: str, data_dir: Path = DATA_DIR) -> Path:
    return data_dir / "igra" / "raw" / f"{station}-data.txt.zip"


def fetch(url: str, dest: Path, tries: int = 6, sleep=time.sleep) -> None:
    """Stream ``url`` to ``dest`` (via ``.part``) with exponential backoff; the result must be a zip."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    for k in range(tries):
        try:
            with requests.get(url, stream=True, timeout=300, headers={"User-Agent": USER_AGENT}) as r:
                if r.status_code == 200:
                    with part.open("wb") as f:
                        for chunk in r.iter_content(1 << 20):
                            f.write(chunk)
                    if zipfile.is_zipfile(part):
                        part.replace(dest)
                        return
                    msg = "not a zip"
                else:
                    msg = f"HTTP {r.status_code}"
        except requests.RequestException as exc:
            msg = repr(exc)
        wait = min(30 * 2 ** k, 600)
        log.warning("IGRA %s: %s; retry in %ds", url, msg, wait)
        sleep(wait)
    raise RuntimeError(f"IGRA download failed: {url}")


def needs_refresh(path: Path, max_age_days: float = 1.0) -> bool:
    return not path.is_file() or (time.time() - path.stat().st_mtime) > max_age_days * 86400


def build(station: str, start: date, data_dir: Path = DATA_DIR) -> tuple[pd.DataFrame, pd.DataFrame]:
    sdf, ldf = parse_soundings(zip_lines(raw_path(station, data_dir)), station, start.year)
    sdf = sdf[sdf["time"] >= pd.Timestamp(start, tz="UTC")].reset_index(drop=True)
    ldf = ldf[ldf["time"] >= pd.Timestamp(start, tz="UTC")].reset_index(drop=True)
    wmo = station[-5:]
    out = data_dir / "igra"
    sdf.to_parquet(out / f"{wmo}_soundings.parquet", compression="zstd", index=False)
    ldf.to_parquet(out / f"{wmo}_levels.parquet", compression="zstd", index=False)
    return sdf, ldf


def summarize(sdf: pd.DataFrame, ldf: pd.DataFrame) -> pd.DataFrame:
    """Per year: soundings, kept levels, and levels at 150-300 hPa with a dewpoint depression."""
    y = ldf["time"].dt.year
    upper = ldf[(ldf["p_hpa"] >= 150) & (ldf["p_hpa"] <= 300)]
    return pd.DataFrame({
        "soundings": sdf.groupby(sdf["time"].dt.year).size(),
        "levels": ldf.groupby(y).size(),
        "levels_150_300": upper.groupby(upper["time"].dt.year).size(),
        "dpdp_150_300": upper[upper["dpdp_c"].notna()].groupby(upper["time"].dt.year).size(),
    }).fillna(0).astype(int)


def download(start: date, stations: Iterable[str] | None = None, data_dir: Path = DATA_DIR, refresh: bool = False,
             sleep=time.sleep) -> dict[str, pd.DataFrame]:
    stations = list(stations or STATIONS)
    (data_dir / "igra").mkdir(parents=True, exist_ok=True)
    listing = parse_station_list(requests.get(STATION_LIST_URL, timeout=120, headers={"User-Agent": USER_AGENT}).text)
    verify_stations(listing, {s: STATIONS[s] for s in stations if s in STATIONS})
    for s in stations:
        if s not in listing:
            raise ValueError(f"{s} not in the IGRA2 station list")
    out = {}
    for i, sid in enumerate(stations):
        path = raw_path(sid, data_dir)
        if refresh or needs_refresh(path):
            if i:
                sleep(SLEEP_S)
            fetch(f"{BASE}/data/data-por/{sid}-data.txt.zip", path, sleep=sleep)
        sdf, ldf = build(sid, start, data_dir)
        out[sid] = sdf
        info = listing[sid]
        log.info("%s %s (list: %d-%d, %d obs): %d soundings %s .. %s, %d levels kept (%g-%g hPa)", sid, info["name"],
                 info["first"], info["last"], info["nobs"], len(sdf), sdf["time"].min(), sdf["time"].max(), len(ldf),
                 PMIN_HPA, PMAX_HPA)
        log.info("%s per year:\n%s", sid, summarize(sdf, ldf).to_string())
        if ldf["rh_rep"].notna().any():
            log.info("%s: rh_rep present in %d levels", sid, int(ldf["rh_rep"].notna().sum()))
    return out


def load(station: str, data_dir: Path = DATA_DIR) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(soundings, levels) for a WMO id (``08221``) or IGRA2 id."""
    wmo = station[-5:]
    p = data_dir / "igra"
    return pd.read_parquet(p / f"{wmo}_soundings.parquet"), pd.read_parquet(p / f"{wmo}_levels.parquet")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m awr.sources.igra")
    p.add_argument("--start", type=date.fromisoformat, default=date(2020, 1, 1))
    p.add_argument("--stations", nargs="*", default=None, help="IGRA2 ids (default: the five Spanish stations)")
    p.add_argument("--refresh", action="store_true", help="download the zips again")
    args = p.parse_args(argv)
    (DATA_DIR / "logs").mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    root = logging.getLogger("awr")
    root.setLevel(logging.INFO)
    for h in (logging.FileHandler(DATA_DIR / "logs" / "igra.log"), logging.StreamHandler(sys.stdout)):
        h.setFormatter(fmt)
        root.addHandler(h)
    download(args.start, args.stations, refresh=args.refresh)


if __name__ == "__main__":
    main()

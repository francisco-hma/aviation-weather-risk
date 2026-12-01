"""Download the Iowa Environmental Mesonet ASOS/METAR archive for the airports.

Units: wind speed and gust in knots, direction in degrees true, visibility in statute
miles (as served by IEM; 9999 m = 6.21 sm). Variable wind (``VRBddKT``) has no direction:
``drct`` is NaN and ``is_vrb`` True. Raw CSV per station-year is cached under
``DATA_DIR/metar/raw`` and the cleaned table is ``DATA_DIR/metar/{station}.parquet``.
"""
from __future__ import annotations

import argparse
import logging
import re
import sys
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import requests

import awr  # noqa: F401  (sets SSL_CERT_FILE)
from awr.config import DATA_DIR, SITES

URL = "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py"
SLEEP_S = 6.0
COLUMNS = ["station", "valid", "drct", "sknt", "gust", "vsby", "metar"]
_VRB = re.compile(r"\bVRB\d{2,3}(?:G\d{2,3})?KT\b")

log = logging.getLogger("awr.metar")


def build_params(station: str, d0: date, d1: date) -> dict:
    """IEM request parameters for [d0, d1] (end date inclusive, UTC).

    IEM treats the end date as exclusive (it stops at 00:00 of day2), so ask for d1 + 1 day.
    """
    d1 = d1 + timedelta(days=1)
    return {
        "station": station,
        "data": ["drct", "sknt", "gust", "vsby", "metar"],
        "year1": d0.year, "month1": d0.month, "day1": d0.day,
        "year2": d1.year, "month2": d1.month, "day2": d1.day,
        "tz": "Etc/UTC", "format": "onlycomma", "latlon": "no",
        "missing": "M", "trace": "T",
        "report_type": [3, 4],  # 3 = routine, 4 = special
    }


def is_vrb(metar: str) -> bool:
    """True if the METAR reports variable wind direction (VRBddKT)."""
    return bool(_VRB.search(metar or ""))


def parse_csv(text: str) -> pd.DataFrame:
    """Parse an IEM 'onlycomma' response into the cleaned schema.

    The METAR text is the last field; split with maxsplit so stray commas are kept.
    """
    lines = [ln for ln in text.splitlines() if ln.strip()]
    rows = [ln.split(",", len(COLUMNS) - 1) for ln in lines if not ln.startswith("station,")]
    rows = [r for r in rows if len(r) == len(COLUMNS)]
    df = pd.DataFrame(rows, columns=COLUMNS)
    if df.empty:
        return pd.DataFrame(columns=["valid", "drct", "sknt", "gust", "vsby", "is_vrb", "metar"])
    for c in ("drct", "sknt", "gust", "vsby"):
        df[c] = pd.to_numeric(df[c].replace({"M": np.nan, "": np.nan}), errors="coerce").astype("float32")
    df["valid"] = pd.to_datetime(df["valid"], utc=True)
    df["is_vrb"] = df["metar"].map(is_vrb)
    df.loc[df["is_vrb"], "drct"] = np.float32("nan")
    return df[["valid", "drct", "sknt", "gust", "vsby", "is_vrb", "metar"]]


def year_ranges(start: date, end: date) -> list[tuple[int, date, date]]:
    out = []
    for y in range(start.year, end.year + 1):
        out.append((y, max(start, date(y, 1, 1)), min(end, date(y, 12, 31))))
    return out


def raw_path(station: str, year: int, data_dir: Path = DATA_DIR) -> Path:
    return data_dir / "metar" / "raw" / f"{station}_{year}.csv"


def fetch(station: str, d0: date, d1: date, tries: int = 8) -> str:
    for k in range(tries):
        try:
            r = requests.get(URL, params=build_params(station, d0, d1), timeout=300)
            if r.status_code == 200 and not r.text.lstrip().lower().startswith(("too many", "error")):
                return r.text
            msg = f"HTTP {r.status_code} {r.text[:80]!r}"
        except requests.RequestException as exc:
            msg = repr(exc)
        wait = 30 * (k + 1)
        log.warning("IEM %s %s..%s: %s; retry in %ds", station, d0, d1, msg, wait)
        time.sleep(wait)
    raise RuntimeError(f"IEM download failed for {station} {d0}..{d1}")


def download(start: date, end: date, stations=None, data_dir: Path = DATA_DIR) -> None:
    today = datetime.now(UTC).date()
    for station in stations or SITES:
        for year, d0, d1 in year_ranges(start, end):
            path = raw_path(station, year, data_dir)
            if path.is_file() and year < today.year and d1 >= date(year, 12, 31):
                continue  # closed years are cached for good
            time.sleep(SLEEP_S)
            text = fetch(station, d0, d1)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
            log.info("%s %d: %d lines", station, year, text.count("\n"))
        build(station, data_dir)


def build(station: str, data_dir: Path = DATA_DIR) -> pd.DataFrame:
    parts = [parse_csv(p.read_text()) for p in sorted((data_dir / "metar" / "raw").glob(f"{station}_*.csv"))]
    df = pd.concat([p for p in parts if not p.empty], ignore_index=True)
    df = df.drop_duplicates(["valid", "metar"]).sort_values("valid").reset_index(drop=True)
    out = data_dir / "metar" / f"{station}.parquet"
    df.to_parquet(out, compression="zstd", index=False)
    log.info("%s: %d rows, %s .. %s -> %s", station, len(df), df["valid"].min(), df["valid"].max(), out)
    return df


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m awr.sources.metar")
    p.add_argument("--start", type=date.fromisoformat, default=date(2005, 1, 1))
    p.add_argument("--end", type=date.fromisoformat, default=datetime.now(UTC).date())
    args = p.parse_args(argv)
    (DATA_DIR / "logs").mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    root = logging.getLogger("awr")
    root.setLevel(logging.INFO)
    for h in (logging.FileHandler(DATA_DIR / "logs" / "metar.log"), logging.StreamHandler(sys.stdout)):
        h.setFormatter(fmt)
        root.addHandler(h)
    download(args.start, args.end)


if __name__ == "__main__":
    main()

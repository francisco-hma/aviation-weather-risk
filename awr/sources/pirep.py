"""Download the Iowa Environmental Mesonet PIREP archive (US) and parse icing / turbulence.

Source: ``https://mesonet.agron.iastate.edu/cgi-bin/request/gis/pireps.py`` (CSV, ``sts`` inclusive,
``ets`` exclusive, UTC). The archive is US-only in practice (see ``docs/sources_upper_air.md``). The
parsed ``ICING`` / ``TURBULENCE`` columns exist from 2023-01; earlier months would need ``REPORT`` parsing.

One tidy parquet (zstd) per month: ``DATA_DIR/pirep/YYYY-MM.parquet``. Months that ended more than
``SETTLE_DAYS`` ago are final and never fetched again (resume); younger ones are refetched.

Units and conventions
    * ``fl_ft``: flight level in **feet** (FL270 -> 27000), one value per report. When IEM leaves ``FL``
      empty it is recovered from ``/FL123`` in the raw report (``fl_from_text`` True).
    * ``ice_int`` / ``turb_int``: highest intensity mentioned in the field, one of NEG, SMOOTH, TRACE, LGT,
      MOD, SEV, EXTRM, UNK (field filled but no intensity word) or null (field empty). ``LGT-MOD`` -> MOD.
      ``*_rank``: NEG/SMOOTH 0, TRACE 1, LGT 2, MOD 3, SEV 4, EXTRM 5, null for UNK/empty.
    * ``ice_type``: RIME, CLR or MX; ``turb_type``: CAT, CHOP or OTHER (``MTN WAVE``, ``WINDSHEAR``...),
      null when the text names none. ``CHOP`` is not CAT. ``turb_freq``: ISOL, OCNL, INT or CONS.
    * ``*_base_ft`` / ``*_top_ft``: layer from three-digit hundreds-of-feet numbers in the field
      (``140-160``); a lone number is read as a single level; ``BLO``/``ABV`` give no layer. Unreliable:
      free text, reversed ranges are sorted, not validated against ``fl_ft``.
    * ``lat`` / ``lon``: IEM's decoder is crude (no magnetic variation, navaid errors; a Florida navaid
      error was fixed in 2025-02 per the IEM page). Reports with no position have null coordinates.
    * ``dup``: True when an earlier row of the same month has the same time, aircraft, level, position
      and ICING / TURBULENCE strings (IEM stores some reports twice with different raw text). Not dropped.

Rows with neither an ICING nor a TURBULENCE value (wind / temperature / sky only) are dropped unless
``keep_all``; the log gives the count of each.
"""
from __future__ import annotations

import argparse
import csv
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
from awr.config import DATA_DIR

URL = "https://mesonet.agron.iastate.edu/cgi-bin/request/gis/pireps.py"
USER_AGENT = "awr-research-client/1.0 (academic weather research; polite batch download)"
SLEEP_S = 6.0
SETTLE_DAYS = 3
CSV_COLUMNS = ["VALID", "URGENT", "AIRCRAFT", "REPORT", "ICING", "TURBULENCE", "ATRCC", "PRODUCT_ID",
               "FL", "LAT", "LON"]
RANK = {"NEG": 0, "SMOOTH": 0, "TRACE": 1, "LGT": 2, "MOD": 3, "SEV": 4, "EXTRM": 5}

log = logging.getLogger("awr.pirep")

# ---------------------------------------------------------------------------- field parsing
_POSITIVE = [  # (intensity, regex), highest first
    ("EXTRM", re.compile(r"\b(EXTRM|EXTREME|EXTRME)\b")),
    ("SEV", re.compile(r"\b(SEV|SEVERE|HVY|HEAVY)\b")),
    ("MOD", re.compile(r"\b(MOD|MODERATE)\b")),
    ("LGT", re.compile(r"\b(LGT|LT|LIGHT)\b")),
    ("TRACE", re.compile(r"\b(TRACE|TRC|TR)\b")),
]
_NEG = re.compile(r"\b(NEG|NEGATIVE|NIL|NONE|N)\b")
_SMOOTH = re.compile(r"\bSMOOTH\b")
_RANGE = re.compile(r"(?<![\d-])(\d{3})\s*-\s*(\d{3})(?![\d-])")
_SINGLE = re.compile(r"(?<![\d-])(?<!BLO )(?<!ABV )(?<!BELOW )(?<!ABOVE )(\d{3})(?![\d-])")
_ICE_TYPE = [("RIME", re.compile(r"\b(RIME|RM)\b")), ("CLR", re.compile(r"\b(CLR|CLEAR)\b")),
             ("MX", re.compile(r"\b(MX|MXD|MIX|MIXED)\b"))]
_FREQ = [("CONS", re.compile(r"\b(CONS|CONT|CONTINUOUS)\b")), ("INT", re.compile(r"\b(INT|INTMT)\b")),
         ("OCNL", re.compile(r"\b(OCNL|OCCASIONAL)\b")), ("ISOL", re.compile(r"\bISOL\b"))]
_FL_TEXT = re.compile(r"/FL\s*(\d{3})\b")


def _blank(s) -> bool:
    return s is None or (isinstance(s, float) and np.isnan(s)) or str(s).strip() in ("", "None", "none")


def parse_intensity(text) -> str | None:
    """Highest intensity named in an ICING / TURBULENCE string; ``None`` if the field is empty."""
    if _blank(text):
        return None
    t = str(text).upper()
    for name, rx in _POSITIVE:
        if rx.search(t):
            return name
    if _SMOOTH.search(t):
        return "SMOOTH"
    if _NEG.search(t):
        return "NEG"
    return "UNK"


def parse_layer(text) -> tuple[float, float]:
    """(base_ft, top_ft) from hundreds-of-feet numbers in the field; NaN, NaN if none."""
    if _blank(text):
        return np.nan, np.nan
    t = str(text).upper()
    m = _RANGE.search(t)
    if m:
        a, b = sorted((int(m.group(1)) * 100, int(m.group(2)) * 100))
        return float(a), float(b)
    t_clean = re.sub(r"\b(BLO|ABV|BELOW|ABOVE)\s+\d{3}\b", " ", t)
    m = _SINGLE.search(t_clean)
    if m:
        v = float(int(m.group(1)) * 100)
        return v, v
    return np.nan, np.nan


def parse_ice_type(text) -> str | None:
    if _blank(text):
        return None
    t = str(text).upper()
    for name, rx in _ICE_TYPE:
        if rx.search(t):
            return name
    return None


def parse_turb_type(text) -> str | None:
    """CAT, CHOP, OTHER (a type is named but is neither) or None."""
    if _blank(text):
        return None
    t = str(text).upper()
    if re.search(r"\bCAT\b", t):
        return "CAT"
    if re.search(r"\bCHOP\b", t):
        return "CHOP"
    if re.search(r"\b(MTN|MOUNTAIN|MWAVE|WINDSHEAR|WNDSHR|LLWS|WAKE|CONVECTIVE|TSTM)\b|\bMTN WAVE\b", t):
        return "OTHER"
    return None


def parse_turb_freq(text) -> str | None:
    if _blank(text):
        return None
    t = str(text).upper()
    for name, rx in _FREQ:
        if rx.search(t):
            return name
    return None


def fl_from_report(report) -> float:
    """Flight level in feet from ``/FL123`` in the raw report; NaN if absent."""
    m = _FL_TEXT.search(str(report or "").upper())
    return float(int(m.group(1)) * 100) if m else np.nan


# ---------------------------------------------------------------------------- CSV parsing
def split_line(line: str) -> list[str] | None:
    """Split one IEM CSV line into the 11 fields; REPORT may hold unquoted commas or a stray quote.

    Quoted lines go through ``csv``; if that does not give 11 fields (a lone ``"`` inside the text opens a
    quote that swallows the rest of the line) the plain comma split is used, stray quotes kept.
    """
    cand = []
    if '"' in line:
        cand.append(next(csv.reader([line])))
    cand.append(line.split(","))
    for f in cand:
        if len(f) > 11:  # unquoted commas inside REPORT: the last 7 and the first 3 fields are commaless
            f = f[:3] + [",".join(f[3:len(f) - 7])] + f[-7:]
        if len(f) == 11:
            return f
    return None


def parse_csv(text: str, keep_all: bool = False) -> tuple[pd.DataFrame, dict]:
    """Parse an IEM PIREP CSV response; returns (tidy frame, counts of rows seen / kept / malformed)."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines or not lines[0].startswith("VALID,"):
        raise ValueError(f"unexpected IEM response: {text[:80]!r}")
    rows, bad = [], 0
    for ln in lines[1:]:
        f = split_line(ln)
        if f is None:
            bad += 1
        else:
            rows.append(f)
    raw = pd.DataFrame(rows, columns=CSV_COLUMNS)
    counts = {"seen": len(raw), "malformed": bad}
    if raw.empty:
        counts["kept"] = 0
        return _empty(), counts
    for c in ("ICING", "TURBULENCE", "FL", "LAT", "LON", "AIRCRAFT", "ATRCC", "PRODUCT_ID"):
        raw[c] = raw[c].where(~raw[c].str.strip().isin(["", "None"]), None)
    has_field = raw["ICING"].notna() | raw["TURBULENCE"].notna()
    if not keep_all:
        raw = raw[has_field].reset_index(drop=True)
    counts["kept"] = len(raw)

    out = pd.DataFrame(index=raw.index)
    out["valid"] = pd.to_datetime(raw["VALID"], format="%Y%m%d%H%M", utc=True, errors="coerce")
    out["urgent"] = raw["URGENT"].eq("T")
    out["aircraft"] = raw["AIRCRAFT"].str.strip().str.upper().replace({"UNKN": None, "UNK": None, "": None})
    out["artcc"] = raw["ATRCC"]
    out["lat"] = pd.to_numeric(raw["LAT"], errors="coerce").astype("float32")
    out["lon"] = pd.to_numeric(raw["LON"], errors="coerce").astype("float32")
    fl = pd.to_numeric(raw["FL"], errors="coerce")
    fl_text = raw["REPORT"].map(fl_from_report)
    out["fl_from_text"] = fl.isna() & fl_text.notna()
    out["fl_ft"] = fl.fillna(fl_text).astype("float32")
    for key, col, kind in (("ice", "ICING", "ice"), ("turb", "TURBULENCE", "turb")):
        s = raw[col]
        out[f"{key}_raw"] = s
        out[f"{key}_int"] = s.map(parse_intensity)
        out[f"{key}_rank"] = out[f"{key}_int"].map(RANK).astype("float32")
        layers = s.map(parse_layer)
        out[f"{key}_base_ft"] = layers.map(lambda x: x[0]).astype("float32")
        out[f"{key}_top_ft"] = layers.map(lambda x: x[1]).astype("float32")
        if kind == "ice":
            out["ice_type"] = s.map(parse_ice_type)
        else:
            out["turb_type"] = s.map(parse_turb_type)
            out["turb_freq"] = s.map(parse_turb_freq)
    out["report"] = raw["REPORT"]
    key = pd.Series("", index=out.index)
    for c in ("valid", "aircraft", "fl_ft", "lat", "lon", "ice_raw", "turb_raw"):
        key = key + out[c].astype(object).where(out[c].notna(), "").astype(str) + "|"
    out["dup"] = key.duplicated(keep="first").to_numpy()
    out = out.sort_values("valid", kind="stable").reset_index(drop=True)
    for c in ("aircraft", "artcc", "ice_int", "ice_type", "turb_int", "turb_type", "turb_freq"):
        out[c] = out[c].astype("category")
    return out, counts


def _empty() -> pd.DataFrame:
    cols = ["valid", "urgent", "aircraft", "artcc", "lat", "lon", "fl_ft", "fl_from_text",
            "ice_raw", "ice_int", "ice_rank", "ice_base_ft", "ice_top_ft", "ice_type",
            "turb_raw", "turb_int", "turb_rank", "turb_base_ft", "turb_top_ft", "turb_type", "turb_freq",
            "report", "dup"]
    return pd.DataFrame({c: [] for c in cols})


# ---------------------------------------------------------------------------- download
def month_windows(start: date, end: date) -> list[tuple[str, datetime, datetime]]:
    """Calendar months from the month of ``start`` to the month of ``end``: (label, sts, ets) in UTC,
    ``ets`` = first instant of the next month (exclusive, as IEM treats it)."""
    out, y, m = [], start.year, start.month
    while (y, m) <= (end.year, end.month):
        ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
        out.append((f"{y:04d}-{m:02d}", datetime(y, m, 1, tzinfo=UTC), datetime(ny, nm, 1, tzinfo=UTC)))
        y, m = ny, nm
    return out


def build_params(sts: datetime, ets: datetime) -> dict:
    return {"sts": sts.strftime("%Y-%m-%dT%H:%M:%SZ"), "ets": ets.strftime("%Y-%m-%dT%H:%M:%SZ"), "fmt": "csv"}


def month_path(label: str, data_dir: Path = DATA_DIR) -> Path:
    return data_dir / "pirep" / f"{label}.parquet"


def is_final(ets: datetime, now: datetime | None = None) -> bool:
    """A month is final once IEM has had ``SETTLE_DAYS`` days after its end to ingest late reports."""
    now = now or datetime.now(UTC)
    return now >= ets + timedelta(days=SETTLE_DAYS)


def fetch(sts: datetime, ets: datetime, tries: int = 6, sleep=time.sleep) -> str:
    """GET one window with exponential backoff; the body must be a CSV with the IEM header."""
    for k in range(tries):
        try:
            r = requests.get(URL, params=build_params(sts, ets), timeout=600, headers={"User-Agent": USER_AGENT})
            if r.status_code == 200 and r.text.startswith("VALID,"):
                return r.text
            msg = f"HTTP {r.status_code} {r.text[:80]!r}"
        except requests.RequestException as exc:
            msg = repr(exc)
        wait = min(30 * 2 ** k, 600)
        log.warning("IEM PIREP %s..%s: %s; retry in %ds", sts.date(), ets.date(), msg, wait)
        sleep(wait)
    raise RuntimeError(f"IEM PIREP download failed for {sts}..{ets}")


def download(start: date, end: date, data_dir: Path = DATA_DIR, keep_all: bool = False, sleep=time.sleep) -> list[dict]:
    """Fetch every month of [start, end] not yet final on disk; returns one summary dict per month."""
    (data_dir / "pirep").mkdir(parents=True, exist_ok=True)
    summary, first = [], True
    for label, sts, ets in month_windows(start, end):
        path = month_path(label, data_dir)
        if path.is_file() and is_final(ets):
            n = len(pd.read_parquet(path, columns=["valid"]))
            log.info("%s: cached (%d rows)", label, n)
            summary.append({"month": label, "rows": n, "cached": True})
            continue
        if not first:
            sleep(SLEEP_S)
        first = False
        text = fetch(sts, min(ets, datetime.now(UTC)), sleep=sleep)
        df, counts = parse_csv(text, keep_all=keep_all)
        if counts["seen"] == 0:
            log.warning("%s: IEM returned 0 reports", label)
        tmp = path.with_suffix(".parquet.part")
        df.to_parquet(tmp, compression="zstd", index=False)
        tmp.replace(path)
        log.info("%s: seen %d, kept %d, malformed %d, dup %d, icing %d, turb %d -> %s", label, counts["seen"],
                 counts["kept"], counts["malformed"], int(df["dup"].sum()), int(df["ice_int"].notna().sum()),
                 int(df["turb_int"].notna().sum()), path)
        summary.append({"month": label, "rows": len(df), "cached": False, **counts})
    return summary


def load(data_dir: Path = DATA_DIR, start: str | None = None, end: str | None = None) -> pd.DataFrame:
    """Concatenate the monthly parquet files (labels ``YYYY-MM``, inclusive bounds)."""
    paths = sorted((data_dir / "pirep").glob("????-??.parquet"))
    paths = [p for p in paths if (start is None or p.stem >= start) and (end is None or p.stem <= end)]
    if not paths:
        return _empty()
    return pd.concat([pd.read_parquet(p) for p in paths], ignore_index=True)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m awr.sources.pirep")
    p.add_argument("--start", type=date.fromisoformat, default=date(2023, 1, 1))
    p.add_argument("--end", type=date.fromisoformat, default=datetime.now(UTC).date() - timedelta(days=1))
    p.add_argument("--keep-all", action="store_true", help="also keep reports without ICING / TURBULENCE")
    args = p.parse_args(argv)
    (DATA_DIR / "logs").mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    root = logging.getLogger("awr")
    root.setLevel(logging.INFO)
    for h in (logging.FileHandler(DATA_DIR / "logs" / "pirep.log"), logging.StreamHandler(sys.stdout)):
        h.setFormatter(fmt)
        root.addHandler(h)
    download(args.start, args.end, keep_all=args.keep_all)


if __name__ == "__main__":
    main()

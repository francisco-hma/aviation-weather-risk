"""Phase-7 data: the 12 busiest Spanish airports (METAR + ensemble point series + manifest + completeness).

DATA ONLY.  Nothing here compares a forecast with an observation and no event frequency is computed;
the completeness report only counts reports per year, gaps and members.  The frozen phase-1
(crosswind) and phase-3 (fog) models are verified on these airports later, with a protocol that is
frozen before looking (see docs/sources_phase7_airports.md).

Sub-commands (all resumable; data goes to ``$AWR_DATA_DIR``, outside the repository):

    metar     IEM METAR 2005-01-01..today, same reader/format as ``awr.sources.metar`` -> metar/{ICAO}.parquet.
              LEZL already has ``metar/LEZL.parquet`` from 2011-12-01 (phase-3 training, custody-stamped, left
              untouched); its 2005..2011-11 part goes to ``metar_ext/LEZL.parquet`` (full series).
    ens       Ensemble point series for the new airports, same layout as ``ens/`` (wind: u10, v10, gust) and
              ``ens_fog/`` (phase-3 predictors).  One chunk-aware pass per model; the wind columns are the same
              archive variables as ``awr.sources.dynamical`` (equivalence checked by ``check-equiv``).
              ``--model ifs|gefs|aifs``, ``--start/--end`` (default: the phase-1/3 periods of LEMD/LEMG).
    check-equiv  Re-extract one month of LEMD with the chunk-aware path and compare it with ens/ and ens_fog/.
    manifest  SHA-256 of every file of the 10 new airports (+ LEMD/LEMG/LEZL files checked) ->
              spain_airports_manifest.json.
    report    Completeness report (reports per year, % gaps, members per model and year) ->
              phase7/completeness_spain_airports.{json,md}.

Kaggle: ``scripts/kaggle_spain_kernel.py`` runs the same ``ens`` sub-command in a private script kernel
(see ``scripts/kaggle_spain.sh``).  No secrets are read or written by this file.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sys
import time
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

import awr  # noqa: F401  (sets SSL_CERT_FILE)
from awr.config import DATA_DIR, SITES
from awr.sources import dynamical as dyn
from awr.sources import dynamical_fog as dfog
from awr.sources import metar as metar_src

log = logging.getLogger("awr.spain")

# --------------------------------------------------------------------------- airports
# Reference points: LEMD/LEMG exactly as in awr.config.SITES; LEZL as in dynamical_fog.FOG_SITES (so its
# nearest grid points are those of ens_fog/); the rest from OurAirports ``airports.csv``
# (https://davidmegginson.github.io/ourairports-data/airports.csv, downloaded 2026-12-01, latitude_deg /
# longitude_deg of each ICAO ident).
TOP12 = ["LEMD", "LEMG", "LEBL", "LEPA", "LEAL", "GCLP", "GCTS", "GCXO", "LEVC", "LEZL", "LEBB", "LEIB"]
NEW_SITES: dict[str, tuple[float, float]] = {
    "LEBL": (41.2971, 2.07846),  # Barcelona-El Prat
    "LEPA": (39.551701, 2.73881),  # Palma de Mallorca
    "LEAL": (38.2822, -0.558156),  # Alicante-Elche
    "GCLP": (27.9319, -15.3866),  # Gran Canaria
    "GCTS": (28.0445, -16.5725),  # Tenerife Sur
    "GCXO": (28.482752, -16.341707),  # Tenerife Norte
    "LEVC": (39.489162, -0.480961),  # Valencia
    "LEZL": dfog.FOG_SITES["LEZL"],  # Sevilla (phase-3 TRAINING airport for fog)
    "LEBB": (43.301102, -2.91061),  # Bilbao
    "LEIB": (38.872898, 1.37312),  # Ibiza
}
assert set(TOP12) == set(NEW_SITES) | set(SITES)
METAR_NEW = [s for s in NEW_SITES if s != "LEZL"]

# --------------------------------------------------------------------------- periods / variables
# Same starts as the existing extractions (ens/: 2020-10-01 requested, first IFS init 2020-10-15;
# ens_fog/ J1/J2/J7/J8/J9 starts) and the same end rule (today, UTC).
START = {"ifs": date(2020, 10, 15), "gefs": date(2020, 10, 1), "aifs": date(2025, 7, 2)}
# phase-3 predictor sets of the jobs that were actually run for LEMD/LEMG (J1+J5+J8 GEFS, J2+J4+J9 IFS, J7 AIFS)
FOG_VARS = {
    "gefs": (*dfog._GEFS_FOG, *dfog._GEFS_RAD, "wind_u_10m", "wind_v_10m"),
    "ifs": ("temperature_2m", "dew_point_temperature_2m", "total_cloud_cover_atmosphere",
            "temperature_850hpa", "wind_u_10m", "wind_v_10m"),
    "aifs": ("temperature_2m", "dew_point_temperature_2m", "total_cloud_cover_atmosphere", "temperature_850hpa"),
}
# phase-1 wind columns -> archive variable (u10/v10 are the same archive variables as wind_u/v_10m in ens_fog)
WIND_VARS = dyn.MODELS


def setup_logging(name: str) -> None:
    (DATA_DIR / "logs").mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    root = logging.getLogger("awr")
    root.setLevel(logging.INFO)
    for h in (logging.FileHandler(DATA_DIR / "logs" / f"spain_{name}.log"), logging.StreamHandler(sys.stdout)):
        h.setFormatter(fmt)
        root.addHandler(h)


# --------------------------------------------------------------------------- METAR
def cmd_metar(args) -> None:
    setup_logging("metar")
    today = datetime.now(UTC).date()
    stations = args.stations or METAR_NEW
    ext = [s for s in stations if s == "LEZL"]
    plain = [s for s in stations if s != "LEZL"]
    if plain:
        metar_src.download(date(2005, 1, 1), today, plain)
    if ext:
        # LEZL: closed years 2005..2011 into a separate tree (metar/LEZL.parquet stays untouched), then
        # concatenate with the existing 2011-12.. series.
        extdir = DATA_DIR / "metar_ext"
        metar_src.download(date(2005, 1, 1), date(2011, 12, 31), ["LEZL"], data_dir=extdir)
        old = pd.read_parquet(extdir / "metar" / "LEZL.parquet")
        cur = pd.read_parquet(DATA_DIR / "metar" / "LEZL.parquet")
        both = pd.concat([old[old["valid"] < cur["valid"].min()], cur], ignore_index=True)
        both = both.drop_duplicates(["valid", "metar"]).sort_values("valid").reset_index(drop=True)
        overlap = old[old["valid"] >= cur["valid"].min()]
        same = overlap.merge(cur, on=["valid", "metar"], how="inner")
        log.info("LEZL overlap 2011-12..: ext %d rows, matching current %d", len(overlap), len(same))
        out = extdir / "LEZL.parquet"
        both.to_parquet(out, compression="zstd", index=False)
        log.info("LEZL full: %d rows %s .. %s -> %s", len(both), both["valid"].min(), both["valid"].max(), out)


# --------------------------------------------------------------------------- ensembles
def _wind_frame(df: pd.DataFrame, model: str) -> pd.DataFrame:
    """Rename the archive columns to the phase-1 layout of ``ens/``."""
    spec = dyn.MODELS[model].variables  # u10 -> wind_u_10m, ...
    out = df[dfog.KEY_COLS].copy()
    for col, var in spec.items():
        out[col] = df[var].astype("float32")
    return out.dropna(subset=list(spec), how="all").reset_index(drop=True)


def _all_vars(model: str) -> list[str]:
    return list(dict.fromkeys([*dyn.MODELS[model].variables.values(), *FOG_VARS[model]]))


def _month_done(model: str, site: str, label: str, first: date, last: date, data_dir: Path) -> bool:
    return dyn.is_month_complete(dyn.month_path(model, site, label, data_dir), first, last) and dfog.is_fog_month_complete(
        dfog.fog_month_path(model, site, label, data_dir), FOG_VARS[model], first, last
    )


def run_ens(model: str, sites: dict, start: date, end: date, workers: int, data_dir: Path = DATA_DIR,
            months: list[str] | None = None) -> None:
    """One chunk-aware pass per calendar month (a month is never split).  ``months`` (YYYY-MM, in the order given)
    restricts the run to those months, e.g. to cross a Kaggle run from the other end."""
    allv = _all_vars(model)
    windows = dyn.month_windows(start, end)
    if months:
        by = {w[0]: w for w in windows}
        windows = [by[m] for m in months if m in by]
    for label, first, last in windows:
        todo = {s: c for s, c in sites.items() if not _month_done(model, s, label, first, last, data_dir)}
        if not todo:
            log.info("%s %s: complete, skipped", model, label)
            continue
        t0 = time.time()
        stats: dict = {}
        ds = dyn.open_archive(model)
        df = dfog.extract_fog_points(model, allv, todo, first, last, ds=ds, workers=workers, stats=stats)
        if df.empty:
            log.info("%s %s: no data in archive for this window", model, label)
            continue
        for site, sub in df.groupby("site"):
            sub = sub.reset_index(drop=True)
            dyn.write_month(_wind_frame(sub, model), dyn.month_path(model, site, label, data_dir), first, last)
            fv = list(FOG_VARS[model])
            fsub = sub[[*dfog.KEY_COLS, *fv]].dropna(subset=fv, how="all").reset_index(drop=True)
            dfog.write_fog_month(fsub, dfog.fog_month_path(model, site, label, data_dir), fv, first, last)
        log.info("%s %s: %d sites, %d rows/site, %d inits, reads %d, %.0f s", model, label, len(todo),
                 len(df) // len(todo), df["init_time"].nunique(), stats["reads"], time.time() - t0)


def cmd_ens(args) -> None:
    setup_logging(f"ens_{args.model}")
    sites = {s: NEW_SITES[s] for s in (args.sites or NEW_SITES)}
    start = args.start or START[args.model]
    end = args.end or datetime.now(UTC).date()
    log.info("start model=%s sites=%s %s..%s workers=%d", args.model, list(sites), start, end, args.workers)
    run_ens(args.model, sites, start, end, args.workers, months=args.months)
    log.info("done model=%s", args.model)


def cmd_check_equiv(args) -> None:
    """Chunk-aware path vs the stored LEMD files of the phase-1/3 extractions (one month, one model)."""
    setup_logging("check_equiv")
    model, label = args.model, args.month
    y, m = map(int, label.split("-"))
    first, last = date(y, m, 1), date(y, m, 28)
    sites = {"LEMD": SITES["LEMD"], "LEMG": SITES["LEMG"]}
    df = dfog.extract_fog_points(model, _all_vars(model), sites, first, last, workers=args.workers)
    ok = True
    for s in sites:
        sub = df[df["site"] == s].reset_index(drop=True)
        new_w = _wind_frame(sub, model)
        old_w = pd.read_parquet(dyn.month_path(model, s, label))
        old_w = old_w[old_w["init_time"].dt.date <= last].reset_index(drop=True)
        fv = list(FOG_VARS[model])
        new_f = sub[[*dfog.KEY_COLS, *fv]].dropna(subset=fv, how="all").reset_index(drop=True)
        old_f = pd.read_parquet(dfog.fog_month_path(model, s, label))
        old_f = old_f[old_f["init_time"].dt.date <= last].reset_index(drop=True)
        for name, a, b in (("ens", new_w, old_w), ("ens_fog", new_f, old_f)):
            cols = [c for c in a.columns if c in b.columns]
            a2 = a[cols].sort_values(dfog.KEY_COLS).reset_index(drop=True)
            b2 = b[cols].sort_values(dfog.KEY_COLS).reset_index(drop=True)
            same = a2.shape == b2.shape and all(
                np.array_equal(a2[c].to_numpy(), b2[c].to_numpy(), equal_nan=a2[c].dtype.kind == "f") for c in cols
            )
            log.info("equiv %s %s %s %s: rows new=%d old=%d cols=%d identical=%s", model, label, s, name, len(a2), len(b2),
                     len(cols), same)
            ok &= same
    raise SystemExit(0 if ok else 1)


# --------------------------------------------------------------------------- manifest
def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for blk in iter(lambda: f.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


CUSTODY_MANIFEST = Path(__file__).resolve().parent.parent / "results" / "phase7" / "custody_manifest.json"
DEV = DATA_DIR / "phase7" / "dev"
TEST_START = pd.Timestamp("2025-01-01", tz="UTC")  # closed test (custody, plan v4 M1): never read here


def _describe_open(p: Path) -> dict:
    """Rows and time range of a file of the OPEN area only (never called on custody files)."""
    pf = pq.ParquetFile(p)
    rec: dict = {"rows": pf.metadata.num_rows}
    for col in ("valid", "init_time"):
        if col in pf.schema_arrow.names:
            t = pq.read_table(p, columns=[col]).column(0).to_pandas()
            rec[f"{col}_min"], rec[f"{col}_max"] = str(t.min()), str(t.max())
    return rec


def cmd_manifest(args) -> None:
    """SHA-256 (bytes only) of the phase-7 files.  The ten new airports' METAR and their closed 2025+ parts are taken
    from ``results/phase7/custody_manifest.json`` (``original`` / ``dev`` / ``test`` sha256), never regenerated from
    ``metar/``; open ensemble months are hashed here; custody ensemble files are listed from the custody manifest."""
    setup_logging("manifest")
    recs: list[dict] = []
    cm = json.loads(CUSTODY_MANIFEST.read_text()) if CUSTODY_MANIFEST.is_file() else {"entries": {}}
    for key, e in sorted(cm["entries"].items()):
        site = Path(key).name.split(".")[0]
        if site not in NEW_SITES and not key.startswith(("ens/", "ens_fog/")):
            continue
        for part in ("original", "dev", "test"):
            if part in e:
                recs.append({"path": e[part]["path"], "sha256": e[part]["sha256"], "bytes": e[part]["bytes"],
                             "part": part, "source": "results/phase7/custody_manifest.json", "key": key})
    seen = {r["path"] for r in recs}
    # LEMD/LEMG/LEZL pre-existing METAR files (not part of the closed test) and every open ensemble file
    open_files = [DATA_DIR / "metar" / f"{s}.parquet" for s in ("LEMD", "LEMG", "LEZL")]
    for root in ("ens", "ens_fog"):
        for s in TOP12:
            open_files += sorted((DATA_DIR / root).glob(f"*/{s}/*.parquet"))
    for p in open_files:
        rel = p.relative_to(DATA_DIR).as_posix()
        if p.is_file() and rel not in seen:
            recs.append({"path": rel, "sha256": sha256(p), "bytes": p.stat().st_size, "part": "open"})
    for r in recs:
        if r["part"] == "open" and r["path"].startswith(("ens/", "ens_fog/")):
            r.update(_describe_open(DATA_DIR / r["path"]))
    out = {"generated": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "data_dir": "AWR_DATA_DIR",
           "airports": TOP12, "n_files": len(recs),
           "note": "metar/{ICAO}.parquet of the nine new airports and the closed 2025+ parts are in custody "
                   "(phase7/custody, phase7/dev); hashes come from results/phase7/custody_manifest.json.",
           "files": recs}
    path = DATA_DIR / "spain_airports_manifest.json"
    path.write_text(json.dumps(out, indent=1))
    log.info("manifest: %d files -> %s", len(recs), path)


# --------------------------------------------------------------------------- completeness report
def metar_year_counts(station: str, path: Path, until: pd.Timestamp) -> dict:
    """Reports per year and the time spent in gaps > 3 h: pure counts of timestamps (column ``valid`` only), and
    only for years before the closed test (2025-01-01); later reports are never read."""
    t = pd.read_parquet(path, columns=["valid"], filters=[("valid", "<", TEST_START)])["valid"]
    t = t.sort_values().reset_index(drop=True)
    until = min(until, TEST_START)
    per_year = t.dt.year.value_counts().sort_index()
    d = t.diff().dt.total_seconds() / 3600
    gap_h = d.where(d > 3, 0).fillna(0)
    by_year = {}
    for y, n in per_year.items():
        y0 = max(t.iloc[0], pd.Timestamp(f"{y}-01-01", tz="UTC"))
        y1 = min(until, pd.Timestamp(f"{y + 1}-01-01", tz="UTC"))
        span_h = (y1 - y0).total_seconds() / 3600
        gaps = float(gap_h[t.dt.year == y].sum())
        by_year[int(y)] = {"reports": int(n), "span_h": round(span_h, 1), "gap_h_over3h": round(gaps, 1),
                           "gap_pct": round(100 * gaps / span_h, 2) if span_h else None,
                           "expected_hourly": int(span_h), "coverage_vs_hourly_pct": round(100 * n / span_h, 1)}
    return {"station": station, "first": str(t.iloc[0]), "last": str(t.iloc[-1]), "rows": int(len(t)), "by_year": by_year,
            "note": "years >= 2025 are in custody and not counted"}


def ens_counts(model: str, root: str, site: str, open_only: bool) -> dict:
    """Per year: inits present, expected 00 UTC inits (within the model's window) and members.  Only the open tree
    is read for the ten new airports (``open_only``); custody months are listed separately in the report."""
    d = DATA_DIR / root / model / site
    out: dict[int, dict] = {}
    for f in sorted(d.glob("*.parquet")):
        t = pq.read_table(f, columns=["init_time", "member", "lead_h"]).to_pandas()
        for y, g in t.groupby(t["init_time"].dt.year):
            o = out.setdefault(int(y), {"inits": set(), "members": set(), "rows": 0, "max_lead_h": 0})
            o["inits"] |= set(g["init_time"].dt.date.unique())
            o["members"] |= set(g["member"].unique().tolist())
            o["rows"] += len(g)
            o["max_lead_h"] = max(o["max_lead_h"], int(g["lead_h"].max()))
    start = START[model]
    today = datetime.now(UTC).date()
    res = {}
    for y, o in sorted(out.items()):
        y0, y1 = max(date(y, 1, 1), start), min(date(y, 12, 31), date(2026, 11, 30), today)
        expected = (y1 - y0).days + 1
        res[y] = {"inits": len(o["inits"]), "expected_inits": expected, "missing_inits": expected - len(o["inits"]),
                  "members": sorted(o["members"]), "n_members": len(o["members"]), "rows": o["rows"],
                  "max_lead_h": o["max_lead_h"]}
    return res


def custody_ens_files() -> dict:
    """{root/model/site: [custody file names]} from the custody manifest (names and byte counts only)."""
    cm = json.loads(CUSTODY_MANIFEST.read_text()) if CUSTODY_MANIFEST.is_file() else {"entries": {}}
    out: dict[str, list] = {}
    for key, e in cm["entries"].items():
        if key.startswith(("ens/", "ens_fog/")) and Path(key).stem >= "2025-01" and "exception" not in e:
            out.setdefault("/".join(key.split("/")[:3]), []).append(Path(key).name)
    return {k: sorted(v) for k, v in out.items()}


def cmd_report(args) -> None:
    setup_logging("report")
    until = pd.Timestamp(datetime.now(UTC)).floor("D")
    rep: dict = {"generated": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "metar": {}, "ens": {}, "ens_fog": {},
                 "custody_ens_files": custody_ens_files()}
    for s in TOP12:
        p = DEV / "metar" / f"{s}.parquet" if s in NEW_SITES and s != "LEZL" else DATA_DIR / "metar" / f"{s}.parquet"
        if p.is_file():
            rep["metar"][s] = metar_year_counts(s, p, until)
        pe = DEV / "metar_ext" / "LEZL.parquet"
        if s == "LEZL" and pe.is_file():
            rep["metar"]["LEZL_full_2005"] = metar_year_counts("LEZL", pe, until)
    for root in ("ens", "ens_fog"):
        for model in ("ifs", "gefs", "aifs"):
            for s in TOP12:
                if (DATA_DIR / root / model / s).is_dir():
                    rep[root][f"{model}/{s}"] = ens_counts(model, root, s, s in NEW_SITES)
    out = DATA_DIR / "phase7"
    out.mkdir(parents=True, exist_ok=True)
    (out / "completeness_spain_airports.json").write_text(json.dumps(rep, indent=1, default=str))
    lines = ["# Completeness of the phase-7 airport data (counts only)", "", f"Generated {rep['generated']}.", "",
             "Only data before the closed test (2025-01-01) is counted for METAR and for the ten new airports' "
             "ensembles; their 2025+ parts are in `phase7/custody` and were neither read nor counted (months listed "
             "at the end). LEMD/LEMG ensembles are counted in full (not part of the closed test).", ""]
    lines += ["## METAR/SPECI reports per year (before 2025)", ""]
    years = sorted({int(y) for v in rep["metar"].values() for y in v["by_year"]})
    keys = list(rep["metar"])
    lines += ["| year | " + " | ".join(keys) + " |", "|---|" + "---|" * len(keys)]
    for y in years:
        row = [str(rep["metar"][k]["by_year"].get(y, {}).get("reports", "")) for k in keys]
        lines.append(f"| {y} | " + " | ".join(row) + " |")
    lines += ["", "## METAR gaps (% of the year spent in gaps > 3 h between consecutive reports)", "",
              "A gap is not necessarily missing data: airports that are not open 24 h (e.g. night closure) "
              "issue no routine reports while closed. `LEZL` = `metar/LEZL.parquet` (from 2011-12-01); "
              "`LEZL_full_2005` = full series (`metar_ext`).", ""]
    lines += ["| year | " + " | ".join(keys) + " |", "|---|" + "---|" * len(keys)]
    for y in years:
        row = [str(rep["metar"][k]["by_year"].get(y, {}).get("gap_pct", "")) for k in keys]
        lines.append(f"| {y} | " + " | ".join(row) + " |")
    for root in ("ens", "ens_fog"):
        lines += ["", f"## {root}: inits present / expected (00 UTC) and members, per model and year", ""]
        ks = list(rep[root])
        yrs = sorted({y for v in rep[root].values() for y in v})
        lines += ["| model/site | " + " | ".join(str(y) for y in yrs) + " |", "|---|" + "---|" * len(yrs)]
        for k in ks:
            cells = []
            for y in yrs:
                v = rep[root][k].get(y)
                cells.append("" if v is None else f"{v['inits']}/{v['expected_inits']} m={v['n_members']}")
            lines.append(f"| {k} | " + " | ".join(cells) + " |")
    lines += ["", "## Ensemble months in custody (2025+): file names only, contents not read", "",
              "Months present in the custody / months expected up to 2026-11 (model window), per root, model, site.", ""]
    exp = {m: [lbl for lbl, _, _ in dyn.month_windows(START[m], date(2026, 11, 30)) if lbl >= "2025-01"] for m in START}
    rep["custody_month_check"] = {}
    for root in ("ens", "ens_fog"):
        for model in ("ifs", "gefs", "aifs"):
            for site in NEW_SITES:
                got = {f.replace(".parquet", "") for f in rep["custody_ens_files"].get(f"{root}/{model}/{site}", [])}
                got |= {f.stem for f in (DATA_DIR / root / model / site).glob("*.parquet") if f.stem >= "2025-01"}
                miss = sorted(set(exp[model]) - got)
                rep["custody_month_check"][f"{root}/{model}/{site}"] = {"present": len(got), "expected": len(exp[model]),
                                                                       "missing": miss}
                if miss or (site == "LEBL"):
                    lines.append(f"- `{root}/{model}/{site}`: {len(got)}/{len(exp[model])}" + (f", MISSING {miss}" if miss else ""))
    lines.append("- (all other sites: complete)" if not any(v["missing"] for v in rep["custody_month_check"].values()) else "")
    (out / "completeness_spain_airports.json").write_text(json.dumps(rep, indent=1, default=str))
    (out / "completeness_spain_airports.md").write_text("\n".join(lines) + "\n")
    log.info("report -> %s", out)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python scripts/fetch_spain_airports.py")
    sub = p.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("metar")
    m.add_argument("--stations", nargs="*", choices=METAR_NEW + ["LEZL"])
    m.set_defaults(fn=cmd_metar)
    e = sub.add_parser("ens")
    e.add_argument("--model", required=True, choices=sorted(START))
    e.add_argument("--sites", nargs="*", choices=sorted(NEW_SITES))
    e.add_argument("--start", type=date.fromisoformat)
    e.add_argument("--end", type=date.fromisoformat)
    e.add_argument("--workers", type=int, default=8)
    e.add_argument("--months", nargs="*", help="only these months (YYYY-MM), in this order")
    e.set_defaults(fn=cmd_ens)
    c = sub.add_parser("check-equiv")
    c.add_argument("--model", required=True, choices=sorted(START))
    c.add_argument("--month", default="2025-10")
    c.add_argument("--workers", type=int, default=8)
    c.set_defaults(fn=cmd_check_equiv)
    sub.add_parser("manifest").set_defaults(fn=cmd_manifest)
    sub.add_parser("report").set_defaults(fn=cmd_report)
    args = p.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()

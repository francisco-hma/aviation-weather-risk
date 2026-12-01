"""Phase 3 data audit (low visibility / fog, LVP CAT II/III).

Parts (run one at a time; all are light, no bulk download):

  metar    METAR visibility / RVR / ceiling / fog statistics per station, year, month, hour,
           event days and episodes (LEMD/LEMG: the open partition up to 2022-06-30; with
           --include-closed, only after the validated freeze of G4; the first version of this
           part read the whole files on 2026-11-30, see docs/phase3_protocol.md, section 6)
  dyn      list of predictor variables in the dynamical.org archives (metadata only)
  timing   time ONE point read per model/variable/init (IFS ENS, GEFS, AIFS ENS)
  virtual  variables of the virtual IFS ENS dataset (+ one point read, needs `gribberish`)

T0 add-on (phase-3 plan, section 4; uses the night definitions of ``awr.fog``):

  nights      nightly event counts with the exact plan definitions, per airport and season,
              onset / continuation and P(event | event the night before). LEMD/LEMG are
              counted only before 2022-07-01 (closed test labels) unless --include-closed (G4).
  candidates  candidate training airports (IEM METAR 2020-10-16 .. 2026-11-30): V1500 / V550
              nights, hourly coverage of the 00-11 UTC window, AUTO share, nights in common
              with LEMD (open seasons only). Missing training candidates are fetched with ONE IEM
              request each into a temporary directory outside the repository, deleted
              afterwards; LEMD/LEMG are never requested (their verified open partition is read)
              and every station is cut to its period before any report is parsed.
  ceiling     semantics of GEFS ``geopotential_height_cloud_ceiling`` (height above sea level
              or above ground; value without ceiling), from the extracted archive (LEMD/LEMG:
              month files before 2022-07 only, through ``awr.fog.ensemble_files``).
  taf         is there a free archive of historical TAFs for LEMD/LEMG (one probe per source)?

Usage:  ~/.venvs/awr/bin/python scripts/audit_phase3.py metar|dyn|timing|virtual|nights|candidates|ceiling|taf
Output is printed as Markdown fragments; docs/sources_phase3.md quotes them; the T0 parts
also write results/phase3/audit_*.csv.
"""

from __future__ import annotations

import re
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import awr  # noqa: E402,F401
from awr.config import DATA_DIR, SITES  # noqa: E402

STATUTE_MILE_M = 1609.344
FORECAST_START = pd.Timestamp("2020-10-01", tz="UTC")  # start of the IFS ENS / GEFS archives

# ---------------------------------------------------------------------------- METAR parsing
_TREND = re.compile(r"\s(?:NOSIG|TEMPO|BECMG)\b.*$")
_RMK = re.compile(r"\sRMK\b.*$")
_WIND = re.compile(r"\b(?:VRB|\d{3})\d{2}(?:G\d{2,3})?(?:KT|MPS)\b(?:\s+\d{3}V\d{3})?")
_VIS_M = re.compile(r"^(\d{4})(?:[NSEW]{1,2}(?:DV)?)?$")
_RVR = re.compile(r"\bR(\d\d[LRC]?)/([PM])?(\d{4})(?:V([PM])?(\d{4}))?(?:FT)?([UDN])?(?=\s|$)")
_CLOUD = re.compile(r"\b(FEW|SCT|BKN|OVC|VV)(\d{3}|///)(CB|TCU)?\b")
_WX_FOG = re.compile(r"(?:^|\s)(?:\+|-|VC)?(?:MI|BC|PR|FZ)?FG(?=\s|$)")
_WX_BR = re.compile(r"(?:^|\s)(?:\+|-|VC)?BR(?=\s|$)")
_WX_FZFG = re.compile(r"(?:^|\s)(?:\+|-|VC)?FZFG(?=\s|$)")


def parse_report(text: str, isd: bool) -> dict:
    """Parse one METAR text. ``isd`` = reconstructed NOAA ISD report (US style, SM, no weather)."""
    body = _RMK.sub("", text or "")
    body = _TREND.sub("", body)
    out = dict(
        vis_m=np.nan, ceil_ft=np.nan, has_cloud=False, rvr_n=0, rvr_min=np.nan, fg=False, br=False, fzfg=False
    )
    if isd:
        # "<id> ddhhmmZ AUTO dddffKT 4SM ..." : visibility in statute miles
        # ("1/4SM", "1 1/2SM", "M1/4SM", "P6SM")
        m = re.search(r"KT\s+(?:\d{3}V\d{3}\s+)?(?:[MP])?(?:(\d+)\s)?(?:(\d+)/(\d+)|(\d+))SM", body)
        if m:
            whole = float(m.group(1) or m.group(4) or 0)
            frac = float(m.group(2)) / float(m.group(3)) if m.group(2) else 0.0
            out["vis_m"] = (whole + frac) * STATUTE_MILE_M
        return out
    if re.search(r"\bCAVOK\b", body):
        out["vis_m"], out["has_cloud"] = 9999.0, True
    else:
        w = _WIND.search(body)
        rest = body[w.end() :] if w else body
        for tok in rest.split():
            mm = _VIS_M.match(tok)
            if mm:
                out["vis_m"] = float(mm.group(1))
                break
            if tok in ("FEW", "SCT", "BKN", "OVC") or re.match(r"^(FEW|SCT|BKN|OVC|VV)\d{3}", tok):
                break
    rv = [int(m.group(3)) for m in _RVR.finditer(body)]
    rv += [int(m.group(5)) for m in _RVR.finditer(body) if m.group(5)]
    out["rvr_n"] = len(list(_RVR.finditer(body)))
    if rv:
        out["rvr_min"] = float(min(rv))
    cl = _CLOUD.findall(body)
    if cl or re.search(r"\b(NSC|NCD|SKC|CLR|CAVOK)\b", body):
        out["has_cloud"] = True
    hs = [int(h) * 100 for kind, h, _ in cl if kind in ("BKN", "OVC", "VV") and h != "///"]
    if hs:
        out["ceil_ft"] = float(min(hs))
    out["fg"] = bool(_WX_FOG.search(body))
    out["br"] = bool(_WX_BR.search(body))
    out["fzfg"] = bool(_WX_FZFG.search(body))
    return out


def require_g4():
    """Any read of the closed period needs gate G4: the freeze validates (``phase3_fog.
    validate_frozen`` exits otherwise) and ``--final`` has recorded the opening of the test in
    ``results/phase3/test_opened.json``. Returns the authorization the common reader checks."""
    import importlib.util

    from awr import fog

    spec = importlib.util.spec_from_file_location("phase3_fog", Path(__file__).with_name("phase3_fog.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.validate_frozen()
    return fog.authorize_g4(mod.FROZEN, mod.OPENED)


def metar_file(station: str, include_closed: bool = False) -> Path:
    """METAR file an audit reads, through the common reader ``awr.fog.metar_path``: for LEMD/LEMG
    the verified open partition unless the closed seasons are asked for, which needs G4."""
    from awr import fog

    auth = require_g4() if include_closed else None
    return fog.metar_path(station, final=include_closed, data_dir=DATA_DIR, auth=auth)


def load_station(station: str, include_closed: bool = False) -> pd.DataFrame:
    from awr import fog

    cut = station in fog.TARGETS and not include_closed
    df = pd.read_parquet(
        metar_file(station, include_closed),
        columns=["valid", "metar"],
        filters=[("valid", "<", fog.CLOSED_FROM)] if cut else None,
    )
    if cut and len(df) and df["valid"].max() >= fog.CLOSED_FROM:
        raise fog.ClosedLabelError(f"{station}: closed reports reached the audit")
    df["isd"] = df["metar"].str.contains("IEM_DS3505", regex=False)
    rows = [parse_report(t, i) for t, i in zip(df["metar"].values, df["isd"].values)]
    df = pd.concat([df, pd.DataFrame(rows)], axis=1)
    loc = df["valid"].dt.tz_convert("Europe/Madrid")
    df["ldate"], df["lhour"], df["lmonth"], df["year"] = (
        loc.dt.date,
        loc.dt.hour,
        loc.dt.month,
        df["valid"].dt.year,
    )
    return df


def define_events(df: pd.DataFrame, station: str) -> dict[str, pd.Series]:
    ev = {
        "vis<1500": df.vis_m < 1500,
        "vis<800": df.vis_m < 800,
        "vis<550": df.vis_m < 550,
        "vis<300": df.vis_m < 300,
        "ceil<200ft": df.ceil_ft < 200,
        "ceil<100ft": df.ceil_ft < 100,  # 100-ft steps: <200 == <=100
        "ceil<=200ft": df.ceil_ft <= 200,
        "FG": df.fg,
        "FZFG": df.fzfg,
        "RVR<=550": df.rvr_min <= 550,
    }
    if station == "LEMD":  # AIP LEMD: RVR<=700, vis<800 (no RVR), ceiling<300 ft
        no_rvr = df.rvr_n == 0  # vis<1500 m without RVR groups ~ transmissometers out of service
        ev["LVP-proxy (AIP)"] = (df.rvr_min <= 700) | (no_rvr & (df.vis_m < 800)) | (df.ceil_ft < 300)
        ev["RVR<=700"] = df.rvr_min <= 700
    else:  # AIP LEMG: RVR<=550, or vis<=800 when no RVR
        ev["LVP-proxy (AIP)"] = (df.rvr_min <= 550) | ((df.rvr_n == 0) & (df.vis_m <= 800))
    return ev


def episodes(times: pd.Series, gap_h: float = 6.0) -> int:
    """Episodes = runs of event reports separated by less than ``gap_h`` hours."""
    t = np.sort(times.values.astype("datetime64[s]"))
    if len(t) == 0:
        return 0
    return 1 + int((np.diff(t).astype("timedelta64[s]").astype(float) > gap_h * 3600).sum())


def part_metar(include_closed: bool = False) -> None:
    for st in SITES:
        df = load_station(st, include_closed)
        last_isd = df[df.isd].valid.max()
        real = df[df.valid > last_isd]  # pure METAR era (a few real METARs exist inside the ISD years)
        first_real = real.valid.min()
        print(
            f"\n## {st}: {len(df)} reports {df.valid.min():%Y-%m-%d}..{df.valid.max():%Y-%m-%d}; "
            f"ISD-reconstructed {df.isd.sum()} (until {df[df.isd].valid.max():%Y-%m-%d %H:%M}); "
            f"pure METAR era from {first_real:%Y-%m-%d} "
            f"(isolated real METARs before: {(~df.isd & (df.valid <= last_isd)).sum()})"
        )
        # ---- reporting drift by year
        g = df.groupby("year")
        drift = pd.DataFrame(
            {
                "n": g.size(),
                "isd_share": g.isd.mean().round(2),
                "vis_ok": g.vis_m.apply(lambda s: s.notna().mean()).round(3),
                "cloud_grp": g.has_cloud.mean().round(3),
                "rvr_share_all": g.rvr_n.apply(lambda s: (s > 0).mean()).round(4),
                "rvr_share_vis<1500": g.apply(lambda x: (x.rvr_n[x.vis_m < 1500] > 0).mean()).round(2),
                "vis<1500": g.apply(lambda x: (x.vis_m < 1500).sum()),
                "n_vis<1500_rvr": g.apply(lambda x: ((x.vis_m < 1500) & (x.rvr_n > 0)).sum()),
                "FG/BR share": g.apply(lambda x: (x.fg | x.br).mean()).round(4),
                "ceil<300": g.apply(lambda x: (x.ceil_ft < 300).sum()),
            }
        )
        print("\n### by year (drift)\n" + drift.to_string())
        # ---- ISD vis quantisation
        isd_vals = np.sort(df[df.isd].vis_m.dropna().round(0).unique())
        print("ISD distinct vis < 3000 m:", [int(v) for v in isd_vals[isd_vals < 3000]])
        # ---- event table: real-METAR era (2011+ ceiling/RVR) and forecast window (>=2020-10)
        ev = define_events(df, st)
        for label, sub_mask in (
            ("all years", df.valid.notna()),
            ("pure METAR era", df.valid > last_isd),
            ("forecast window >=2020-10", df.valid >= FORECAST_START),
        ):
            rows = []
            for name, m in ev.items():
                mm = (m & sub_mask).fillna(False)
                x = df[mm]
                rows.append(
                    dict(
                        event=name,
                        reports=len(x),
                        days=x.ldate.nunique(),
                        episodes=episodes(x.valid),
                        hours=x.valid.dt.floor("h").nunique(),
                        share_pct=round(100 * len(x) / max(1, sub_mask.sum()), 3),
                    )
                )
            print(
                f"\n### events, {label}, {st} (days = local days)\n"
                + pd.DataFrame(rows).to_string(index=False)
            )
        # ---- by year for the main events, real era
        yr = {}
        for name in ("vis<1500", "vis<800", "vis<550", "LVP-proxy (AIP)", "FG"):
            m = ev[name].fillna(False)
            yr[name] = df[m].groupby("year").ldate.nunique()
        print("\n### event days by year\n" + pd.DataFrame(yr).fillna(0).astype(int).to_string())
        # ---- seasonal / diurnal (event days by month; reports by local hour), real era forecast window
        w = df[df.valid >= FORECAST_START]
        for name in ("vis<1500", "vis<550", "LVP-proxy (AIP)"):
            m = ev[name].loc[w.index].fillna(False)
            x = w[m]
            bym = x.groupby("lmonth").ldate.nunique().reindex(range(1, 13), fill_value=0)
            byh = x.groupby("lhour").size().reindex(range(24), fill_value=0)
            print(f"\n{name} forecast-window event days by month:", bym.tolist())
            print(f"{name} forecast-window reports by local hour:", byh.tolist())
        # ---- RVR groups: variants
        rv = real[real.rvr_n > 0]
        print(
            f"\nreal-era reports with RVR groups: {len(rv)} ({100 * len(rv) / len(real):.2f}%); "
            f"median min-RVR {rv.rvr_min.median():.0f} m; reports with RVR<=550: {(rv.rvr_min <= 550).sum()}"
        )


# ---------------------------------------------------------------------------- dynamical.org
def open_collection(cid: str, group: str | None = None, virtual: bool = False):
    """Open a dynamical.org Icechunk collection. ``virtual`` authorises the anonymous S3/GCS
    containers of the virtual (GRIB-backed) datasets and registers the `gribberish` codec
    (``uv pip install gribberish``)."""
    import icechunk
    import pystac
    import xarray as xr

    cat = pystac.Catalog.from_file("https://stac.dynamical.org/catalog.json")
    href = cat.get_child(cid).assets["icechunk-https"].href
    storage = icechunk.http_storage(href)
    kw = {}
    if virtual:
        import gribberish.zarr  # noqa: F401  (registers the codec)

        kw = dict(
            config=icechunk.Repository.fetch_config(storage),
            authorize_virtual_chunk_access=icechunk.containers_credentials(
                {
                    "s3://ecmwf-forecasts/": icechunk.s3_anonymous_credentials(),
                    "gs://ecmwf-open-data/": icechunk.gcs_credentials(anonymous=True),
                }
            ),
        )
    repo = icechunk.Repository.open(storage, **kw)
    return xr.open_zarr(repo.readonly_session("main").store, chunks=None, group=group)


COLLECTIONS = {
    "ifs": "ecmwf-ifs-ens-forecast-15-day-0-25-degree",
    "gefs": "noaa-gefs-forecast-35-day",
    "aifs": "ecmwf-aifs-ens-forecast",
    "ifs_virtual": "ecmwf-ifs-ens-forecast-15-day-0-25-degree-virtual",
}


def describe(ds, name: str) -> None:
    print(f"\n### {name}: dims {dict(ds.sizes)}")
    it = pd.DatetimeIndex(ds["init_time"].values)
    print(f"init_time {it.min()} .. {it.max()} ({len(it)}); step {pd.Series(it).diff().mode().iloc[0]}")
    for v in ds.data_vars:
        a = ds[v]
        print(
            f"  {v:45s} {str(a.dims):70s} chunks={dict(zip(a.dims, a.encoding.get('chunks', ())))}  "
            f"{a.attrs.get('long_name', '')} [{a.attrs.get('units', '')}]"
        )


def part_dyn() -> None:
    for k in ("ifs", "gefs", "aifs"):
        describe(open_collection(COLLECTIONS[k]), k)


def point(ds, var: str, site: str, init_idx: int, nlead: int | None = None):
    lat, lon = SITES[site]
    ilat = int(np.abs(ds.latitude.values - lat).argmin())
    ilon = int(np.abs(ds.longitude.values - lon).argmin())
    da = ds[var].isel(latitude=ilat, longitude=ilon, init_time=init_idx)
    if nlead and "lead_time" in da.dims:
        da = da.isel(lead_time=slice(0, nlead))
    return da


def part_timing() -> None:
    plan = {
        "ifs": [
            "temperature_2m",
            "dew_point_temperature_2m",
            "total_cloud_cover_atmosphere",
            "temperature_925hpa",
            "pressure_reduced_to_mean_sea_level",
        ],
        "gefs": [
            "relative_humidity_2m",
            "temperature_2m",
            "total_cloud_cover_atmosphere",
            "geopotential_height_cloud_ceiling",
        ],
        "aifs": ["temperature_2m", "dew_point_temperature_2m", "total_cloud_cover_atmosphere"],
    }
    for k, vars_ in plan.items():
        ds = open_collection(COLLECTIONS[k])
        it = pd.DatetimeIndex(ds["init_time"].values)
        idx = int(np.flatnonzero((it >= "2025-09-01") & (it.hour == 0))[0])
        for v in vars_:
            if v not in ds.data_vars:
                print(f"{k} {v}: MISSING")
                continue
            t0 = time.time()
            arr = point(ds, v, "LEMD", idx, 79).values
            print(f"{k} {v}: {time.time() - t0:.2f} s, shape {arr.shape}, init {it[idx]}")


def part_virtual() -> None:
    """Variables of the virtual IFS ENS dataset and a few single-message point reads
    (each read downloads one whole global GRIB message)."""
    cid = COLLECTIONS["ifs_virtual"]
    ds = open_collection(cid, virtual=True)
    describe(ds, "ifs_virtual (surface group)")
    names = list(ds.data_vars)
    print(
        "visibility/cloud-base-like variables:",
        [v for v in names if any(k in v for k in ("vis", "base", "ceil"))],
    )
    dp = open_collection(cid, group="pressure_level", virtual=True)
    print("pressure_level group:", dict(dp.sizes), list(dp.data_vars))
    it = pd.DatetimeIndex(ds["init_time"].values)
    for day in ("2024-06-01", "2025-09-01", "2026-10-01"):
        j = int(np.flatnonzero(it >= day)[0])
        for v in ("low_cloud_cover", "total_cloud_cover_atmosphere", "dew_point_temperature_2m"):
            t0 = time.time()
            try:
                arr = point(ds, v, "LEMD", j).isel(lead_time=2, ensemble_member=0).values
                print(f"init {it[j]:%Y-%m-%d}  {v}: {time.time() - t0:.1f} s, value {float(arr):.2f}")
            except Exception as exc:  # noqa: BLE001
                print(f"init {it[j]:%Y-%m-%d}  {v} FAILED {type(exc).__name__}: {str(exc)[:200]}")


# ---------------------------------------------------------------------------- T0 add-on
OUT3 = Path(__file__).resolve().parent.parent / "results" / "phase3"
CANDIDATES = [
    "LEMD",
    "LEMG",
    "LEDA",
    "LEVD",
    "LEJR",
    "LEZG",
    "LEZL",
    "LEGR",
    "LEVT",
    "LEPP",
    "LESA",
    "LEAB",
    "LEBG",
    "LELN",
    "LETO",
    "LEAM",
]


def part_nights(include_closed: bool = False) -> None:
    from awr import fog

    auth = require_g4() if include_closed else None  # before any report is read

    rows, summ = [], []
    for st in fog.SITES_GEFS + ("LETO",):
        rep = fog.load_reports(st, final=include_closed, auth=auth)
        last = (
            fog.LAST_NIGHT
            if (include_closed or st not in fog.TARGETS)
            else fog.CLOSED_FROM.tz_localize(None) - pd.Timedelta(days=1)
        )
        nt = fog.night_table(rep, st, fog.FIRST_NIGHT, last)
        prev = nt.shift(1)
        for e in fog.event_columns(st):
            y = nt[e].where(nt.ok)
            pv = prev[e].where(prev.ok)
            seas = fog.season_of(nt.index)
            om = nt.index.month.isin(fog.OCT_MAR)
            for s in np.unique(seas):
                m = seas == s
                rows.append(
                    dict(
                        site=st,
                        event=e,
                        season=int(s),
                        nights_ok=int(nt.ok[m].sum()),
                        event_nights=int(y[m].sum()),
                        event_nights_octmar=int(y[m & om].sum()),
                        two_report_nights=int(nt[f"{e}_2"].where(nt.ok)[m].sum()),
                    )
                )
            both = y.notna() & pv.notna()
            summ.append(
                dict(
                    site=st,
                    event=e,
                    first=str(nt.index[0].date()),
                    last=str(last.date()),
                    nights=len(nt),
                    nights_ok=int(nt.ok.sum()),
                    event_nights=int(y.sum()),
                    octmar=int(y[om].sum()),
                    onset=int((y.eq(1) & pv.eq(0)).sum()),
                    continuation=int((y.eq(1) & pv.eq(1)).sum()),
                    p_after_event=round(float(y[both & pv.eq(1)].mean()), 3)
                    if (both & pv.eq(1)).any()
                    else np.nan,
                    p_after_none=round(float(y[both & pv.eq(0)].mean()), 4),
                )
            )
    tag = "all" if include_closed else "open"
    OUT3.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(OUT3 / f"audit_night_counts_{tag}.csv", index=False)
    sm = pd.DataFrame(summ)
    sm.to_csv(OUT3 / f"audit_night_summary_{tag}.csv", index=False)
    print(
        f"### Nightly events ({tag}; LEMD/LEMG "
        f"{'all seasons' if include_closed else 'until 2022-06-30 only'})"
    )
    print(sm.to_string(index=False))


def iem_params(st: str) -> dict:
    """IEM request of a candidate airport; the target airports are never requested (their open
    partition is read instead) and, as a second guard, would be asked only up to CLOSED_FROM."""
    from awr import fog

    end = fog.CLOSED_FROM if st in fog.TARGETS else pd.Timestamp("2026-12-01", tz="UTC")
    return {
        "station": st,
        "data": ["metar"],
        "year1": 2020,
        "month1": 10,
        "day1": 1,
        "year2": end.year,
        "month2": end.month,
        "day2": end.day,
        "tz": "Etc/UTC",
        "format": "onlycomma",
        "latlon": "no",
        "missing": "M",
        "report_type": [3, 4],
    }


def _iem_one_request(st: str, tmp: Path) -> Path:
    import requests

    p = tmp / f"{st}.csv"
    params = iem_params(st)
    for k in range(4):
        r = requests.get(
            "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py", params=params, timeout=600
        )
        if r.status_code == 200 and not r.text.lstrip().lower().startswith(("too many", "error")):
            p.write_text(r.text)
            return p
        time.sleep(30 * (k + 1))
    raise RuntimeError(f"IEM failed for {st}")


def part_candidates() -> None:
    import shutil
    import tempfile

    from awr import fog

    t0, t1 = pd.Timestamp("2020-10-16", tz="UTC"), pd.Timestamp("2026-12-01", tz="UTC")
    tmp = Path(tempfile.mkdtemp(prefix="awr_cand_"))
    rows, sets = [], {}
    try:
        for st in CANDIDATES:
            src = DATA_DIR / "metar" / f"{st}.parquet"
            end = fog.CLOSED_FROM if st in fog.TARGETS else t1  # limit BEFORE any parsing
            if st in fog.TARGETS or src.is_file():
                df = fog.read_metar(st, final=False, start=t0)  # targets: verified open partition only
            else:
                time.sleep(6)
                raw = _iem_one_request(st, tmp)
                lines = [ln.split(",", 2) for ln in raw.read_text().splitlines()[1:] if ln.count(",") >= 2]
                df = pd.DataFrame(lines, columns=["station", "valid", "metar"])
                df["valid"] = pd.to_datetime(df["valid"], utc=True)
                df = (
                    df[(df.valid >= t0)]
                    .drop_duplicates(["valid", "metar"])
                    .sort_values("valid")
                    .reset_index(drop=True)
                )
            df = df[df.valid < end].reset_index(drop=True)
            if st in fog.TARGETS and len(df) and df.valid.max() >= fog.CLOSED_FROM:
                raise fog.ClosedLabelError(f"{st}: closed reports reached the candidate audit")
            par = fog.parse_reports(df["metar"].to_numpy())
            rep = pd.concat([df[["valid"]], par], axis=1)
            rep = pd.concat([rep, fog.report_events(rep, st)], axis=1)
            last = (
                (fog.CLOSED_FROM - pd.Timedelta(days=1)).tz_localize(None)
                if st in fog.TARGETS
                else fog.LAST_NIGHT
            )
            nt = fog.night_table(rep, st, fog.FIRST_NIGHT, last)
            w = rep[rep.valid.dt.hour < 12]
            slots = (
                w[w.vis_m.notna()]
                .assign(d=w.valid.dt.floor("D"), h=w.valid.dt.hour)[["d", "h"]]
                .drop_duplicates()
            )
            ndays = (last - fog.FIRST_NIGHT).days + 1
            sets[st] = set(nt.index[(nt.v1500 == 1)])
            rows.append(
                dict(
                    station=st,
                    period_end=str(last.date()),
                    v1500_nights=int(nt.v1500.sum()),
                    v550_nights=int(nt.v550.sum()),
                    hours_0_11_with_report=round(len(slots) / (ndays * 12), 3),
                    auto_share_0_11=round(float(w.auto.mean()), 2),
                    usable_nights=int(nt.ok.sum()),
                )
            )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    lemd = {d for d in sets["LEMD"]}
    for r in rows:
        r["common_v1500_with_LEMD_open"] = len(sets[r["station"]] & lemd) if r["station"] != "LEMD" else None
    out = pd.DataFrame(rows)
    OUT3.mkdir(parents=True, exist_ok=True)
    out.to_csv(OUT3 / "candidates.csv", index=False)
    print("### Candidate airports (LEMD/LEMG until 2022-06-30; others 2020-10-16 .. 2026-11-30)")
    print(out.to_string(index=False))


def part_ceiling() -> None:
    from awr import fog

    rows = []
    for st in fog.SITES_GEFS:
        fs = fog.ensemble_files("gefs", st, False, DATA_DIR)  # LEMD/LEMG: open months only (A2)
        d = pd.concat(
            [
                pd.read_parquet(
                    f,
                    columns=[
                        "geopotential_height_cloud_ceiling",
                        "pressure_surface",
                        "pressure_reduced_to_mean_sea_level",
                        "temperature_2m",
                    ],
                )
                for f in fs[::6]
            ]
        )
        c = d.geopotential_height_cloud_ceiling.to_numpy(float)
        z = fog.model_surface_height(
            d.pressure_surface, d.pressure_reduced_to_mean_sea_level, d.temperature_2m
        )
        top = pd.Series(c).round(-1).value_counts().head(2)
        rows.append(
            dict(
                site=st,
                n=len(c),
                nan_share=round(float(np.isnan(c).mean()), 4),
                min_ceiling=float(np.nanmin(c)),
                model_ground_median=round(float(np.nanmedian(z)), 0),
                min_ceiling_minus_ground=round(float(np.nanmin(c - z)), 0),
                share_ge_19000=round(float(np.nanmean(c >= 19000)), 3),
                share_agl_lt_300ft=round(float(np.nanmean((c - z) < fog.CEIL_LOW_M)), 4),
                most_common=", ".join(f"{int(k)} m" for k in top.index),
            )
        )
    out = pd.DataFrame(rows)
    OUT3.mkdir(parents=True, exist_ok=True)
    out.to_csv(OUT3 / "audit_gefs_ceiling.csv", index=False)
    print("### GEFS geopotential_height_cloud_ceiling (every 6th month file)")
    print(out.to_string(index=False))


def part_taf() -> None:
    import requests

    probes = {
        "IEM taf.py (LEMD, 2021-01-08)": "https://mesonet.agron.iastate.edu/cgi-bin/request/taf.py?station=LEMD&sts=2021-01-08T00:00Z&ets=2021-01-09T00:00Z&fmt=csv",
        "IEM taf.py (LEMD, 2025-01-08)": "https://mesonet.agron.iastate.edu/cgi-bin/request/taf.py?station=LEMD&sts=2025-01-08T00:00Z&ets=2025-01-09T00:00Z&fmt=csv",
        "Ogimet display_metars2 tipo=FT (LEMD, 2021-01-08)": "https://www.ogimet.com/display_metars2.php?lang=en&lugar=LEMD&tipo=FT&ord=REV&nil=SI&fmt=txt&ano=2021&mes=01&dia=08&hora=00&anof=2021&mesf=01&diaf=08&horaf=23&minf=59&send=send",
        "Ogimet cgi-bin/gettaf (LEMD)": "https://www.ogimet.com/cgi-bin/gettaf?icao=LEMD&begin=202101071200&end=202101080600",
    }
    for name, url in probes.items():
        try:
            r = requests.get(url, timeout=60, headers={"User-Agent": "python-requests (research script)"})
            body = r.text
            n_taf = body.count("TAF ")
            n_rows = (
                max(0, len([ln for ln in body.splitlines() if ln.strip()]) - 1) if "fmt=csv" in url else None
            )
            print(
                f"- {name}: HTTP {r.status_code}, {len(body)} bytes, 'TAF ' occurrences {n_taf}"
                + (f", data rows {n_rows}" if n_rows is not None else "")
            )
        except Exception as exc:  # noqa: BLE001
            print(f"- {name}: {type(exc).__name__}")
        time.sleep(3)


if __name__ == "__main__":
    part = sys.argv[1] if len(sys.argv) > 1 else "metar"
    if part == "nights":
        part_nights(include_closed="--include-closed" in sys.argv)
    elif part == "metar":
        part_metar(include_closed="--include-closed" in sys.argv)
    else:
        {
            "metar": part_metar,
            "dyn": part_dyn,
            "timing": part_timing,
            "virtual": part_virtual,
            "candidates": part_candidates,
            "ceiling": part_ceiling,
            "taf": part_taf,
        }[part]()

#!/usr/bin/env python
"""Reproducible audit of the data sources available for an aviation-weather ensemble project.

Probes live services and writes docs/data_sources.json and docs/data_sources.md.
Nothing in the outputs is hand-typed: every number comes from the probes below.
Run: ~/.venvs/awr/bin/python scripts/audit_data_sources.py
"""
import csv
import io
import json
import math
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import certifi
import pandas as pd

os.environ.setdefault("SSL_CERT_FILE", certifi.where())
os.environ.setdefault("REQUESTS_CA_BUNDLE", certifi.where())
import requests  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
LEMD = (40.4719, -3.5626)
OM_PAUSE, IEM_PAUSE = 20, 5

ENS_URL = "https://ensemble-api.open-meteo.com/v1/ensemble"
PREV_URL = "https://previous-runs-api.open-meteo.com/v1/forecast"
ENS_MODELS = ["ecmwf_ifs025", "ecmwf_aifs025", "gfs025", "icon_global_eps", "icon_eu_eps",
              "gem_global", "ukmo_global_ensemble_20km"]
SURFACE = ["wind_speed_10m", "wind_direction_10m", "wind_gusts_10m", "visibility", "temperature_2m",
           "dew_point_2m", "relative_humidity_2m", "cloud_cover", "cloud_cover_low", "cape"]
PRESSURE = ["temperature_250hPa", "relative_humidity_250hPa", "wind_speed_250hPa",
            "geopotential_height_250hPa", "temperature_700hPa"]
PREV_MODELS = ["ecmwf_ifs025_ensemble_mean", "ncep_gefs025_ensemble_mean", "ecmwf_aifs025_ensemble_mean"]
PREV_VARS = ["wind_speed_10m_previous_day1", "wind_speed_10m_spread_previous_day1",
             "wind_gusts_10m_previous_day1", "visibility_previous_day1"]
DYN_CIDS = ["ecmwf-ifs-ens-forecast-15-day-0-25-degree", "noaa-gefs-forecast-35-day", "ecmwf-aifs-ens-forecast"]
DYN_VIRTUAL = ["ecmwf-ifs-ens-forecast-15-day-0-25-degree-virtual", "noaa-gefs-forecast-10-day-0-25-degree-virtual"]

_last_call = {}


def log(msg):
    print(msg, flush=True)


def paced_get(url, params, pause, kind):
    """GET with per-service pacing; on HTTP 429 sleep 70 s and retry (max 3). Returns the Response."""
    for attempt in range(4):
        wait = pause - (time.time() - _last_call.get(kind, 0))
        if wait > 0:
            time.sleep(wait)
        r = requests.get(url, params=params, timeout=120, verify=certifi.where())
        _last_call[kind] = time.time()
        if r.status_code != 429 or attempt == 3:
            return r
        log(f"  429 from {kind}, sleeping 70 s (retry {attempt + 1}/3)")
        time.sleep(70)


def om_get(url, params):
    return paced_get(url, params, OM_PAUSE, "openmeteo")


def has_data(hourly, var, model=None):
    """Columns for `var`: the plain control column plus <var>_memberNN (optionally suffixed by model)."""
    pat = re.compile(rf"^{re.escape(var)}(_member\d+)?(_{re.escape(model)})?$") if model else \
        re.compile(rf"^{re.escape(var)}(_member\d+)?$")
    cols = [k for k in hourly if pat.match(k)]
    ok = [k for k in cols if any(v is not None for v in hourly[k])]
    members = [k for k in ok if "_member" in k]
    return bool(ok), len(members), any("_member" not in k for k in ok)


def probe_openmeteo_ensemble():
    out = {}
    for model in ENS_MODELS:
        rec = {"variables": {}, "errors": []}
        members = 0
        control = False
        for group in (SURFACE, PRESSURE):
            try:
                r = om_get(ENS_URL, {"latitude": LEMD[0], "longitude": LEMD[1], "models": model,
                                     "hourly": ",".join(group), "forecast_days": 1})
                if r.status_code != 200:
                    rec["errors"].append(f"HTTP {r.status_code}: {r.text[:200]}")
                    for v in group:
                        rec["variables"][v] = False
                    continue
                hourly = r.json().get("hourly", {})
                for v in group:
                    ok, n, ctl = has_data(hourly, v)
                    rec["variables"][v] = ok
                    members, control = max(members, n), control or ctl
            except Exception as e:  # noqa: BLE001
                rec["errors"].append(f"{type(e).__name__}: {e}")
        rec["members"] = members
        rec["has_control"] = control
        rec["n_variables_with_data"] = sum(rec["variables"].values())
        out[model] = rec
        log(f"  ensemble {model}: members={members}, vars={rec['n_variables_with_data']}/{len(rec['variables'])}")
    return out


def probe_previous_runs():
    date = (datetime.now(timezone.utc) - timedelta(days=10)).strftime("%Y-%m-%d")
    base = {"latitude": LEMD[0], "longitude": LEMD[1], "start_date": date, "end_date": date}
    out = {"date": date, "models": {}}
    for model in PREV_MODELS:
        rec = {"variables": {}}
        try:
            r = om_get(PREV_URL, {**base, "models": model, "hourly": ",".join(PREV_VARS)})
            if r.status_code == 200:
                h = r.json().get("hourly", {})
                for v in PREV_VARS:
                    keys = [k for k in (v, f"{v}_{model}") if k in h]
                    rec["variables"][v] = any(any(x is not None for x in h[k]) for k in keys)
            else:
                rec["error"] = f"HTTP {r.status_code}: {r.text[:200]}"
        except Exception as e:  # noqa: BLE001
            rec["error"] = f"{type(e).__name__}: {e}"
        out["models"][model] = rec
        log(f"  previous-runs {model}: {rec}")
    try:
        r = om_get(PREV_URL, {**base, "models": PREV_MODELS[0], "hourly": "temperature_250hPa_previous_day1"})
        out["pressure_level_probe"] = {"variable": "temperature_250hPa_previous_day1", "http_status": r.status_code,
                                       "response": r.text[:200] if r.status_code != 200 else "ok"}
    except Exception as e:  # noqa: BLE001
        out["pressure_level_probe"] = {"error": f"{type(e).__name__}: {e}"}
    return out


def dyn_summary(ds):
    rec = {"data_vars": sorted(ds.data_vars), "dims": {k: int(v) for k, v in ds.sizes.items()}}
    if "ensemble_member" in ds.dims:
        rec["ensemble_member"] = int(ds.sizes["ensemble_member"])
    if "init_time" in ds.coords:
        it = ds["init_time"].values
        rec.update(first_init_time=str(it[0]), last_init_time=str(it[-1]), n_init_times=int(len(it)))
    if "lead_time" in ds.coords:
        lt = ds["lead_time"].values
        rec["lead_time_max_hours"] = (pd.Timedelta(lt.max()).total_seconds() / 3600 if lt.dtype.kind == "m"
                                      else float(lt.max()))
    if "pressure_level" in ds.coords:
        rec["pressure_level"] = [float(x) for x in ds["pressure_level"].values]
    return rec


def register_metadata_only_gribberish_codec():
    """Virtual datasets reference GRIB files via the `gribberish` codec, which is not installed here.
    Register a stub so zarr can parse array metadata; data chunks are never read, so decode is never called."""
    from dataclasses import dataclass
    from zarr.abc.codec import ArrayBytesCodec
    from zarr.registry import register_codec

    @dataclass(frozen=True)
    class GribberishStub(ArrayBytesCodec):
        is_fixed_size = False

        @classmethod
        def from_dict(cls, data):
            return cls()

        def to_dict(self):
            return {"name": "gribberish", "configuration": {}}

        def evolve_from_array_spec(self, array_spec):
            return self

        def compute_encoded_size(self, n, spec):
            raise NotImplementedError("metadata-only stub")

        async def _decode_single(self, b, spec):
            raise NotImplementedError("metadata-only stub")

        async def _encode_single(self, a, spec):
            raise NotImplementedError("metadata-only stub")

    register_codec("gribberish", GribberishStub)


def probe_dynamical():
    import icechunk
    import pystac
    import xarray as xr
    register_metadata_only_gribberish_codec()
    cat = pystac.Catalog.from_file("https://stac.dynamical.org/catalog.json")
    children = [c.id for c in cat.get_children()]
    out = {"catalog_children": children, "datasets": {}}

    def open_ds(cid, group=None):
        href = cat.get_child(cid).assets["icechunk-https"].href
        repo = icechunk.Repository.open(icechunk.http_storage(href))
        return xr.open_zarr(repo.readonly_session("main").store, chunks=None, group=group)

    targets = list(DYN_CIDS)
    for cid in DYN_VIRTUAL:
        if cid not in children and "gefs" in cid:
            cands = [c for c in children if "gefs" in c and "virtual" in c and "0-25" in c]
            cid = cands[0] if cands else cid
        targets.append(cid)
    for cid in targets:
        rec = {}
        try:
            rec["main"] = dyn_summary(open_ds(cid))
        except Exception as e:  # noqa: BLE001
            rec["main"] = {"error": f"{type(e).__name__}: {e}"[:300]}
        if cid.endswith("-virtual"):
            try:
                rec["pressure_level_group"] = dyn_summary(open_ds(cid, group="pressure_level"))
            except Exception as e:  # noqa: BLE001
                rec["pressure_level_group"] = {"error": f"{type(e).__name__}: {e}"[:300]}
        out["datasets"][cid] = rec
        log(f"  dynamical {cid}: ok" if "error" not in rec["main"] else f"  dynamical {cid}: {rec['main']['error']}")
    return out


def iem_metar_count(station, y1, m1, d1, y2, m2, d2):
    r = paced_get("https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py",
                  {"station": station, "data": "metar", "year1": y1, "month1": m1, "day1": d1,
                   "year2": y2, "month2": m2, "day2": d2, "tz": "Etc/UTC", "format": "onlycomma",
                   "latlon": "no", "missing": "M", "trace": "T", "direct": "no"}, IEM_PAUSE, "iem")
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}")
    lines = [ln for ln in r.text.splitlines() if ln.strip() and not ln.startswith("#")]
    return max(len(lines) - 1, 0)  # minus header


def probe_iem_metar():
    out = {}
    for st in ("LEMD", "LEMG"):
        rec = {"probes": {}, "first_year_with_data": None}
        try:
            for y in (1995, 2000, 2005, 2010):
                n = iem_metar_count(st, y, 1, 10, y, 1, 11)
                rec["probes"][str(y)] = n
                if n > 0:
                    rec["first_year_with_data"] = y
                    break
            rec["reports_2025_01_10"] = iem_metar_count(st, 2025, 1, 10, 2025, 1, 11)
        except Exception as e:  # noqa: BLE001
            rec["error"] = f"{type(e).__name__}: {e}"
        out[st] = rec
        log(f"  METAR {st}: {rec}")
    return out


def probe_iem_pireps():
    r = paced_get("https://mesonet.agron.iastate.edu/cgi-bin/request/gis/pireps.py",
                  {"sts": "2025-01-10T00:00Z", "ets": "2025-01-11T00:00Z", "fmt": "csv"}, IEM_PAUSE, "iem")
    if r.status_code != 200:
        return {"error": f"HTTP {r.status_code}: {r.text[:200]}"}
    rows = list(csv.DictReader(io.StringIO(r.text)))
    cols = list(rows[0].keys()) if rows else []
    col = {c.upper(): c for c in cols}

    def filled(row, name):
        v = (row.get(col.get(name, ""), "") or "").strip()
        return v not in ("", "None", "none", "null", "NULL")

    def in_europe(row):
        try:
            lat, lon = float(row[col["LAT"]]), float(row[col["LON"]])
        except (KeyError, ValueError, TypeError):
            return False
        return 35 <= lat <= 60 and -15 <= lon <= 30

    return {"window": "2025-01-10T00:00Z/2025-01-11T00:00Z", "columns": cols, "rows": len(rows),
            "with_turbulence": sum(filled(x, "TURBULENCE") for x in rows),
            "with_icing": sum(filled(x, "ICING") for x in rows),
            "in_europe_bbox_35_60N_15W_30E": sum(in_europe(x) for x in rows)}


def safe(name, fn):
    log(f"[{name}]")
    try:
        return fn()
    except Exception as e:  # noqa: BLE001
        log(f"  FAILED: {e}")
        return {"error": f"{type(e).__name__}: {e}"[:400]}


def table(headers, rows):
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    lines += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(lines)


def err(d):
    return isinstance(d, dict) and "error" in d


def render_md(res):
    md = [f"# Data source audit\n\nGenerated by `scripts/audit_data_sources.py`; audited at {res['audited_at']} (UTC). "
          f"All values come from live probes.\n"]
    ens = res["openmeteo_ensemble"]
    md.append(f"## Open-Meteo Ensemble API (point LEMD {LEMD[0]}, {LEMD[1]}, forecast_days=1)\n")
    if err(ens):
        md.append(f"Probe failed: {ens['error']}\n")
    else:
        allv = SURFACE + PRESSURE
        md.append(table(["model", "members", "control"] + allv,
                        [[m, r["members"], "yes" if r["has_control"] else "no"] +
                         ["Y" if r["variables"].get(v) else "-" for v in allv] for m, r in ens.items()]))
        errs = [f"- {m}: {e}" for m, r in ens.items() for e in r["errors"]]
        md.append("\nY = non-null data returned, - = null or request failed.\n" + ("\nErrors:\n" + "\n".join(errs) if errs else ""))
    pr = res["openmeteo_previous_runs"]
    md.append("\n## Open-Meteo Previous Runs API (archived ensemble mean/spread)\n")
    if err(pr):
        md.append(f"Probe failed: {pr['error']}\n")
    else:
        md.append(f"Date probed: {pr['date']}\n")
        md.append(table(["model"] + PREV_VARS + ["error"],
                        [[m] + ["Y" if r.get("variables", {}).get(v) else "-" for v in PREV_VARS] + [r.get("error", "")]
                         for m, r in pr["models"].items()]))
        p = pr.get("pressure_level_probe", {})
        md.append(f"\n`{p.get('variable', 'temperature_250hPa_previous_day1')}`: HTTP {p.get('http_status', 'n/a')} "
                  f"{p.get('response', p.get('error', ''))}\n")
    dy = res["dynamical_zarr"]
    md.append("\n## dynamical.org Zarr archives (real ensemble members)\n")
    if err(dy):
        md.append(f"Probe failed: {dy['error']}\n")
    else:
        rows = []
        for cid, rec in dy["datasets"].items():
            m = rec["main"]
            if "error" in m:
                rows.append([cid, "", "", "", "", "", m["error"]])
                continue
            rows.append([cid, m.get("ensemble_member", ""), m.get("first_init_time", ""), m.get("last_init_time", ""),
                         m.get("n_init_times", ""), m.get("lead_time_max_hours", ""), ", ".join(m["data_vars"])])
        md.append(table(["dataset", "members", "first init", "last init", "n init", "max lead (h)", "data_vars / error"], rows))
        md.append("\n### Pressure-level groups (virtual datasets)\n")
        prow = []
        for cid, rec in dy["datasets"].items():
            if "pressure_level_group" in rec:
                g = rec["pressure_level_group"]
                prow.append([cid, g.get("error", ""), g.get("pressure_level", ""), ", ".join(g.get("data_vars", []))])
        md.append(table(["dataset", "error", "pressure_level (hPa)", "data_vars"], prow))
    md.append("\n## Iowa Environmental Mesonet\n\n### METAR\n")
    mt = res["iem_metar"]
    if err(mt):
        md.append(f"Probe failed: {mt['error']}\n")
    else:
        md.append(table(["station", "year probes (Jan 10-11, reports)", "first year with data", "reports 2025-01-10", "error"],
                        [[s, r.get("probes", ""), r.get("first_year_with_data"), r.get("reports_2025_01_10", ""), r.get("error", "")]
                         for s, r in mt.items()]))
    pi = res["iem_pireps"]
    md.append("\n\n### PIREPs (2025-01-10 UTC day)\n")
    if err(pi):
        md.append(f"Probe failed: {pi['error']}\n")
    else:
        md.append(table(["metric", "value"], [["rows", pi["rows"]], ["with turbulence", pi["with_turbulence"]],
                                              ["with icing", pi["with_icing"]],
                                              ["in Europe bbox (35-60N, 15W-30E)", pi["in_europe_bbox_35_60N_15W_30E"]],
                                              ["columns", ", ".join(pi["columns"])]]))
    return "\n".join(md) + "\n"


def main():
    res = {"audited_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "openmeteo_ensemble": safe("Open-Meteo ensemble", probe_openmeteo_ensemble),
           "openmeteo_previous_runs": safe("Open-Meteo previous runs", probe_previous_runs),
           "dynamical_zarr": safe("dynamical.org", probe_dynamical),
           "iem_metar": safe("IEM METAR", probe_iem_metar),
           "iem_pireps": safe("IEM PIREPs", probe_iem_pireps)}
    (ROOT / "docs").mkdir(exist_ok=True)
    (ROOT / "docs" / "data_sources.json").write_text(json.dumps(res, indent=2, default=str))
    (ROOT / "docs" / "data_sources.md").write_text(render_md(res))
    log(f"Wrote {ROOT / 'docs' / 'data_sources.json'} and data_sources.md")


if __name__ == "__main__":
    main()

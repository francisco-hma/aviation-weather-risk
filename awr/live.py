"""Live crosswind / preferential-configuration forecast table from the Open-Meteo ensembles.

    python -m awr.live LEMD [--hours 72] [--csv out.csv]

Fetches the current members of several global ensembles (one API call per model),
computes the phase-1 quantities with the SAME functions as the verification study
(``awr.crosswind``) and prints the pooled multi-model probabilities every 3 h.

The probabilities are RAW: every member counts the same, no post-processing and no
bias correction. See the header of the output and docs/crosswind.md
for what the verification found.
"""
from __future__ import annotations

import argparse
import re
import sys
import time
from datetime import UTC, datetime

import numpy as np
import pandas as pd
import requests

import awr  # noqa: F401  (sets SSL_CERT_FILE)
from awr.config import SITES
from awr.crosswind import (
    PREFERENTIAL,
    events_from_quantities,
    exceed_fraction,
    in_config_window,
    member_quantities,
    pooled_probability,
)
from awr.runways import best_runway_crosswind

API_URL = "https://ensemble-api.open-meteo.com/v1/ensemble"
MODELS = (
    "ecmwf_ifs025",
    "ecmwf_aifs025",
    "gfs025",
    "icon_global_eps",
    "icon_eu_eps",
    "gem_global",
    "ukmo_global_ensemble_20km",
)
HOURLY_VARS = ("wind_speed_10m", "wind_direction_10m", "wind_gusts_10m")
PAUSE_S = 15  # between calls (the quota is weighted by members)
RETRY_429_S = 70
MAX_RETRIES = 3
KT_TO_MS = 1852.0 / 3600.0
LOCAL_TZ = "Europe/Madrid"


def header(site: str) -> str:
    cfg = PREFERENTIAL[site]
    config = (f"{cfg.name} configuration, arrivals {'/'.join(cfg.arrivals)}, departures "
              f"{'/'.join(cfg.departures)}")
    return f"""\
RAW MULTI-MODEL ENSEMBLE PROBABILITIES -- NOT CALIBRATED. No post-processing, no bias correction:
every member of every model counts the same. Do not read them as reliable probabilities.
Verification of the phase-1 study (docs/crosswind.md): dynamical.org 00 UTC archive, data to
2026-11-29, nominal leads 9-72 h, raw BSS against a walk-forward climatology [95 % interval]:
  - LEMG, E3 (configuration criterion): GEFS alone +0.29 [+0.25, +0.33] (2020-26); pooled
    IFS ENS + GEFS +0.52 [+0.48, +0.55]. Gust crosswind >= 20/25 kt is rare (0.5 % / 0.2 %).
  - LEMD, E3: GEFS alone -0.03 [-0.11, +0.03], no skill shown (miscalibrated although it
    discriminates, AUC 0.78); pooled IFS ENS + GEFS +0.21 [+0.17, +0.27]. Gust crosswind
    E2_20, pooled IFS ENS + GEFS: +0.20 [+0.15, +0.25].
  - The verified pool is IFS ENS + GEFS (AIFS only for sustained wind). This live Open-Meteo
    pool also includes ICON, ICON-EU-EPS, GEM and UKMO members, which have
    NO verification history, and uses Open-Meteo's own feeds: it needs its own verification
    before any of these skill numbers can be claimed for it.
Events: E3 = AIP wind criterion for the preferential configuration exceeded ({config}; gusts
included); E3b = change may be considered (tailwind >= {cfg.tailwind_consider_kt:g} kt or E3). E3/E3b
at LEMD only 07-23 local (n/a otherwise).
Crosswind columns (gust speed with mean direction, kt):
  axis = best-axis crosswind (geometric minimum over ALL runway ends, any role, no tailwind
         limit; a lower bound of the crosswind actually met), with P(>=20), P(>=25), median
         [p10-p90] and most likely best end.
  ARR / DEP = minimum crosswind over the ends the AIP allows for arrivals / departures with
         tailwind <= {cfg.tailwind_kt:g} kt (ends above are excluded): P(>=20), P(>=25), median and most
         likely end. Night restrictions are not modelled. flag = share of members with NO
         eligible end for that role (A/D), excluded from that role's statistics.
Models without gust (e.g. AIFS) and members with missing speed or direction are excluded from
every gust-based column and denominator, as in the study."""


# --------------------------------------------------------------------------- fetching
def build_params(site: str, model: str) -> dict:
    lat, lon = SITES[site]
    return {
        "latitude": lat,
        "longitude": lon,
        "hourly": ",".join(HOURLY_VARS),
        "models": model,
        "wind_speed_unit": "kn",
        "forecast_days": 4,
        "timezone": "GMT",
        "cell_selection": "nearest",
    }


def fetch_model(site: str, model: str, session=None, sleep=time.sleep) -> dict:
    """GET one model; retry on HTTP 429 after ``RETRY_429_S`` s. Raises on failure."""
    get = (session or requests).get
    for attempt in range(MAX_RETRIES + 1):
        r = get(API_URL, params=build_params(site, model), timeout=90)
        if r.status_code == 429 and attempt < MAX_RETRIES:
            print(f"  {model}: HTTP 429, waiting {RETRY_429_S} s (retry {attempt + 1}/{MAX_RETRIES})",
                  file=sys.stderr)
            sleep(RETRY_429_S)
            continue
        r.raise_for_status()
        return r.json()
    raise RuntimeError("unreachable")


# --------------------------------------------------------------------------- parsing
_MEMBER_RE = re.compile(r"^(?P<var>wind_speed_10m|wind_direction_10m|wind_gusts_10m)(?:_member(?P<n>\d+))?$")


def parse_payload(payload: dict) -> dict:
    """Open-Meteo ensemble JSON -> arrays shaped (member, time).

    Returns ``{"time": DatetimeIndex (UTC), "speed", "dir", "gust"}`` (kt, deg from) where
    ``gust`` is None when the model delivers no gust at all. Control = member 0. Columns
    that are missing or entirely null for a member give NaN.
    """
    h = payload["hourly"]
    times = pd.DatetimeIndex(pd.to_datetime(h["time"], utc=True))
    cols: dict[str, dict[int, np.ndarray]] = {v: {} for v in HOURLY_VARS}
    for key, values in h.items():
        m = _MEMBER_RE.match(key)
        if not m:
            continue
        n = int(m.group("n")) if m.group("n") is not None else 0
        cols[m.group("var")][n] = np.array([np.nan if x is None else x for x in values], dtype=float)
    members = sorted(set(cols["wind_speed_10m"]) & set(cols["wind_direction_10m"]))
    if not members:
        raise ValueError("no wind members in payload")

    def stack(var):
        return np.vstack([cols[var][n] if n in cols[var] else np.full(len(times), np.nan) for n in members])

    gust = stack("wind_gusts_10m")
    return {
        "time": times,
        "speed": stack("wind_speed_10m"),
        "dir": stack("wind_direction_10m"),
        "gust": gust if np.isfinite(gust).any() else None,
    }


def speed_dir_to_uv(speed_kt, dir_from_deg):
    """Speed (kt) and direction-from (deg) -> u, v in m/s (inverse of ``uv_to_speed_dir``)."""
    s = np.asarray(speed_kt, float) * KT_TO_MS
    d = np.radians(np.asarray(dir_from_deg, float))
    return -s * np.sin(d), -s * np.cos(d)


# --------------------------------------------------------------------------- events
ROLES = ("A", "D")


def model_events(parsed: dict, site: str) -> dict:
    """Per-member quantities, events and best runways for one parsed model (shape member x time).

    Reuses ``member_quantities`` / ``events_from_quantities`` (the study's definitions).
    ``gust`` None -> only E1; gust events are absent (the model is excluded from them).
    A member-hour with a missing speed or direction has its gust set to NaN, so it drops out
    of every gust-based statistic and denominator (a finite gust alone is not enough).

    Besides the study's best-axis crosswind (``xw_g``, minimum over all ends, any role), the
    result has ``xw_role[role]`` / ``rwy_role[role]`` for arrivals ("A") and departures ("D"):
    minimum gust crosswind over the ends the AIP allows for that role with tailwind <= the
    AIP tailwind limit. NaN where no end is eligible; ``noelig[role]`` is True there.
    """
    u, v = speed_dir_to_uv(parsed["speed"], parsed["dir"])
    gust = None
    if parsed["gust"] is not None:
        ok = np.isfinite(parsed["speed"]) & np.isfinite(parsed["dir"])
        gust = np.where(ok, np.asarray(parsed["gust"], float), np.nan) * KT_TO_MS
    q = member_quantities(u, v, gust, site)
    mask = in_config_window(parsed["time"].to_numpy(), site)  # (time,), broadcasts over members
    ev = events_from_quantities(q, site, cfg_mask=mask)
    out = {"q": q, "events": ev}
    if "xw_g" in q:
        _, desig = best_runway_crosswind(q["gspd"], q["dir"], site)
        out["best_rwy"] = np.asarray(desig, dtype=object)
        valid = np.isfinite(q["xw_g"])
        out["xw_role"], out["rwy_role"], out["noelig"] = {}, {}, {}
        for role in ROLES:
            xw, rwy = best_runway_crosswind(q["gspd"], q["dir"], site,
                                            max_tailwind=PREFERENTIAL[site].tailwind_kt, role=role)
            xw = np.where(valid, np.asarray(xw, float), np.nan)
            out["xw_role"][role] = xw
            out["rwy_role"][role] = np.asarray(rwy, dtype=object)
            out["noelig"][role] = valid & ~np.isfinite(xw)
    return out


def _mode(labels: np.ndarray) -> str:
    labels = [x for x in labels if x]
    if not labels:
        return ""
    vals, counts = np.unique(labels, return_counts=True)
    return str(vals[np.argmax(counts)])


def _xw_stats(xw_parts: list, rwy_parts: list, prefix: str) -> dict:
    """P(>=20), P(>=25), median, p10, p90 and modal end of pooled crosswind members."""
    xw = np.concatenate(xw_parts) if xw_parts else np.array([])
    ok = np.isfinite(xw)
    if not ok.any():
        return {f"{prefix}_P20": np.nan, f"{prefix}_P25": np.nan, f"{prefix}_p50": np.nan,
                f"{prefix}_p10": np.nan, f"{prefix}_p90": np.nan, f"{prefix}_rwy": "", f"{prefix}_n": 0}
    x = xw[ok]
    rwy = np.concatenate(rwy_parts)[ok]
    return {f"{prefix}_P20": float(np.mean(x >= 20)), f"{prefix}_P25": float(np.mean(x >= 25)),
            f"{prefix}_p50": float(np.median(x)), f"{prefix}_p10": float(np.percentile(x, 10)),
            f"{prefix}_p90": float(np.percentile(x, 90)), f"{prefix}_rwy": _mode(rwy), f"{prefix}_n": int(ok.sum())}


def build_table(models: dict[str, dict], site: str, now=None, hours: int = 72) -> pd.DataFrame:
    """Pooled table at 3-hourly UTC steps from ``now`` (rounded up) to ``now + hours``.

    ``models`` maps model name -> ``parse_payload`` output; each is looked up at the
    requested valid times (absent times give no members).
    """
    now = pd.Timestamp(datetime.now(UTC) if now is None else now)
    now = now.tz_localize("UTC") if now.tzinfo is None else now.tz_convert("UTC")
    start = now.floor("h")
    steps = pd.date_range(start.ceil("3h"), start + pd.Timedelta(hours=hours), freq="3h")

    per_model = {}
    for name, parsed in models.items():
        res = model_events(parsed, site)
        res["idx"] = parsed["time"].get_indexer(steps)  # -1 where the valid time is not provided
        per_model[name] = res

    rows = []
    for j, t in enumerate(steps):
        counts = {e: [] for e in ("E3", "E3b")}
        ns = {e: [] for e in counts}
        axis_xw, axis_rwy = [], []
        role_xw = {r: [] for r in ROLES}
        role_rwy = {r: [] for r in ROLES}
        noelig = {r: 0 for r in ROLES}
        n_models = n_members = 0
        for res in per_model.values():
            i = res["idx"][j]
            if i < 0 or "best_rwy" not in res:
                continue
            xw_g = res["q"]["xw_g"][:, i]
            valid = np.isfinite(xw_g)
            if not valid.any():
                continue
            n_models += 1
            n_members += int(valid.sum())
            axis_xw.append(xw_g[valid])
            axis_rwy.append(res["best_rwy"][:, i][valid])
            for r in ROLES:
                role_xw[r].append(res["xw_role"][r][:, i][valid])
                role_rwy[r].append(res["rwy_role"][r][:, i][valid])
                noelig[r] += int(res["noelig"][r][:, i].sum())
            for e in counts:
                _, n = exceed_fraction(res["events"][e][:, i], axis=0)
                counts[e].append(np.nansum(res["events"][e][:, i]))
                ns[e].append(n)
        row = {"valid_utc": t, "valid_local": t.tz_convert(LOCAL_TZ)}
        nan = float("nan")
        row.update({"P_E3": float(pooled_probability(counts["E3"], ns["E3"])) if n_members else nan,
                    "P_E3b": float(pooled_probability(counts["E3b"], ns["E3b"])) if n_members else nan})
        row.update(_xw_stats(axis_xw, axis_rwy, "axis"))
        for r, name in zip(ROLES, ("arr", "dep")):
            row.update(_xw_stats(role_xw[r], role_rwy[r], name))
            row[f"{name}_noelig"] = noelig[r] / n_members if n_members else nan
        row.update({"n_models": n_models, "n_members": n_members})
        rows.append(row)
    table = pd.DataFrame(rows)
    table.attrs["config_window"] = PREFERENTIAL[site].local_window
    return table


# --------------------------------------------------------------------------- output
def _p(x):
    if not np.isfinite(x):
        return "  n/a"
    return "  <1%" if 0 < x < 0.005 else f"{100 * x:4.0f}%"


def _role_cols(r, prefix: str) -> str:
    g = lambda k: getattr(r, f"{prefix}_{k}")  # noqa: E731
    if not np.isfinite(g("p50")):
        return f"{'no eligible end':<27}"
    return f"{_p(g('P20')):>5} {_p(g('P25')):>5} {g('p50'):4.1f} {g('rwy'):>4}"


def format_table(table: pd.DataFrame, site: str) -> str:
    lines = [
        f"{'UTC':<11} {'local':<11} {'P(E3)':>6} {'P(E3b)':>7} | "
        f"{'AXIS P20':>9} {'P25':>5} {'p50 [p10-p90]':<17} {'end':>4} | "
        f"{'ARR P20':>8} {'P25':>5} {'p50':>4} {'end':>4} | {'DEP P20':>8} {'P25':>5} {'p50':>4} {'end':>4} | "
        f"{'flag':<9} {'mod/mem':>8}"
    ]
    for r in table.itertuples():
        head = f"{r.valid_utc:%d %H:%MZ}  {r.valid_local:%d %H:%M %Z}  "
        if r.n_members == 0:
            lines.append(head + "no gust members")
            continue
        rng = f"{r.axis_p50:4.1f} [{r.axis_p10:4.1f}-{r.axis_p90:4.1f}]"
        flags = " ".join(f"{k}{100 * v:.0f}%" for k, v in (("A", r.arr_noelig), ("D", r.dep_noelig)) if v > 0) or "-"
        lines.append(
            head + f"{_p(r.P_E3):>6} {_p(r.P_E3b):>7} | {_p(r.axis_P20):>9} {_p(r.axis_P25):>5} {rng:<17} "
            f"{r.axis_rwy:>4} | {_role_cols(r, 'arr'):>26} | {_role_cols(r, 'dep'):>26} | "
            f"{flags:<9} {r.n_models:>3}/{r.n_members:<4}"
        )
    return "\n".join(lines)


def run(site: str, hours: int, csv_path: str | None, session=None, sleep=time.sleep, now=None) -> int:
    if site not in SITES:
        print(f"unknown airport {site!r}; known: {', '.join(SITES)}", file=sys.stderr)
        return 2
    parsed, skipped = {}, []
    for k, model in enumerate(MODELS):
        if k:
            sleep(PAUSE_S)
        try:
            parsed[model] = parse_payload(fetch_model(site, model, session=session, sleep=sleep))
        except Exception as exc:  # network, HTTP, schema: skip the model and say so
            skipped.append(f"{model} ({type(exc).__name__}: {exc})"[:160])
            print(f"  {model}: skipped, {type(exc).__name__}", file=sys.stderr)
    if not parsed:
        print("no model could be fetched", file=sys.stderr)
        return 1
    table = build_table(parsed, site, now=now, hours=hours)

    now_s = pd.Timestamp(datetime.now(UTC) if now is None else now).strftime("%Y-%m-%d %H:%MZ")
    no_gust = [m for m, p in parsed.items() if p["gust"] is None]
    print(f"Live ensemble forecast {site} (ARP {SITES[site][0]:.4f}, {SITES[site][1]:.4f}), fetched {now_s}, "
          f"next {hours} h every 3 h")
    print(header(site))
    print("Models used: " + ", ".join(f"{m} ({p['speed'].shape[0]})" for m, p in parsed.items()))
    if no_gust:
        print("Without gust (excluded from gust-based columns): " + ", ".join(no_gust))
    if skipped:
        print("SKIPPED (failed): " + "; ".join(skipped))
    print()
    print(format_table(table, site))
    if csv_path:
        table.to_csv(csv_path, index=False)
        print(f"\nCSV written to {csv_path}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m awr.live", description=__doc__.splitlines()[0])
    ap.add_argument("airport", help="ICAO code: " + ", ".join(SITES))
    ap.add_argument("--hours", type=int, default=72, help="horizon in hours (default 72, max ~96)")
    ap.add_argument("--csv", default=None, help="also write the table to this CSV file")
    args = ap.parse_args(argv)
    return run(args.airport.upper(), args.hours, args.csv)


if __name__ == "__main__":
    raise SystemExit(main())

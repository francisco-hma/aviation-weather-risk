"""The daily pass as the nowcast sees it: phase 7 manifests (read only) and the scheduled hours of a run.

The rule of plan 2.5 itself (run R + 8 h <= t_cut, seal <= t_cut, both hours around t_k) is
:meth:`awr.nowcast.asof.AsofReader.select`; here every scheduled hour is listed, missing ones as NaN, so a
bracket never bridges a hole.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from awr import crosswind_spain
from awr import receipts as rc
from awr.config import DATA_DIR
from awr.custody import PHASE7_AIRPORTS, PROSPECTIVE_ONLY
from awr.nowcast.asof import DAILY_DELAY, LAT_METAR, LAT_SAT, AsofReader, DailyRun
from awr.nowcast.gentime import timestamp_time
from awr.nowcast.labels import wind_event
from awr.nowcast.tramo import CUT_DELAY, Case, utc

RECEIPTS_REPO = DATA_DIR / "phase7/prospective/receipts_repo"
WIND_LEADS = range(9, 73, 3)
FOG_HOURS = range(13)  # the night probability stands for 00-12 UTC of night N1
# Inference hashes of A0 and of the candidate B (V5 / N7) of the phase 7 freeze.  The wind B that the manifests
# seal for LEMD and LEMG is another model (the phase 2 delivered ones), so there the candidate is absent.
CANDIDATE = {
    "wind": {"A0": "645cc437a9b2a70d919c42ab7b084dd32616a4a2996f1c1b2920f42cc235f9d8",
             "B": "7df3c6f094a81786c3123f79a200406f1d407048ad65aabdff615d25d65185f2"},
    "fog": {"A0": "ea01890f093074dbf0fde54da2a9b4d4089599c9a1685fce6371986725b04a4a",
            "B": "23f20a072960dd16be98ae9f5bbb5eae5ab1c9e7e95f41dfcf92216249420d39"},
}


@dataclass(frozen=True)
class LiveRun(DailyRun):
    """A pass read from disk, with the SHA-256 of the very bytes whose seal was verified."""

    manifest_sha256: str = ""


def _scheduled(risk: str, run: pd.Timestamp, valid_time: pd.Timestamp | None = None) -> list[pd.Timestamp]:
    if risk == "wind":
        return [run + pd.Timedelta(hours=h) for h in WIND_LEADS]
    night = run + pd.Timedelta(days=1) if valid_time is None else valid_time
    return [night + pd.Timedelta(hours=h) for h in FOG_HOURS]


def _daily_run(risk: str, run: pd.Timestamp, values: dict, sealed_at=None) -> DailyRun:
    """``values``: ``{(airport, event, series): {valid_time of the source: p}}``."""
    out = {}
    for (site, event, series), points in values.items():
        if risk == "fog":
            points = {hour: p for night, p in points.items() for hour in _scheduled(risk, run, night)}
        for hour in _scheduled(risk, run):
            out[(risk, site, event, series, hour)] = points.get(hour, np.nan)
    return DailyRun(run, out, sealed_at)


def series_run(rows: pd.DataFrame, risk: str, run) -> DailyRun:
    """One historical run from rows ``risk, icao, event, series, init_time, valid_time, p``."""
    run = utc(run)
    rows = rows[rows["risk"].eq(risk) & rows["init_time"].eq(run)]
    values = {
        key: dict(zip(group["valid_time"], group["p"], strict=True))
        for key, group in rows.groupby(["icao", "event", "series"])
    }
    return _daily_run(risk, run, values)


def sealed_time(repo: Path, manifest_rel: str, digest: str | None = None) -> pd.Timestamp | None:
    """Time of the phase 7 RFC 3161 stamp, only if it verifies against the manifest as read."""
    repo = Path(repo)
    tsr = repo / "timestamps" / Path(manifest_rel).relative_to("manifest").with_suffix(".tsr")
    ca, crt = repo / "tsa/cacert.pem", repo / "tsa/tsa.crt"
    if not (tsr.is_file() and ca.is_file()):
        return None
    digest = digest or hashlib.sha256((repo / manifest_rel).read_bytes()).hexdigest()
    response = tsr.read_bytes()
    if not rc.verify_timestamp(response, digest, ca, crt if crt.is_file() else None):
        return None
    return timestamp_time(response)


def _manifest_values(manifest: dict, risk: str) -> dict:
    groups = manifest["coverage"]["arm_hashes_by_group"]
    values: dict[tuple[str, str, str], dict] = {}
    for case in manifest["cases"]:
        site = case["site"]
        if site not in PHASE7_AIRPORTS:
            continue
        legacy = site in PROSPECTIVE_ONLY
        if risk == "wind":
            if case["event"] != ("E3" if legacy else "main"):
                continue
            event = wind_event(site).event_id
        elif case["event"] == "V800":
            event = "v800"
        else:
            continue
        sealed_models = groups["LEMD_LEMG" if legacy else "new_airports"]
        for series, model in CANDIDATE[risk].items():
            if sealed_models[series] == model:
                values.setdefault((site, event, series), {})[utc(case["valid_time"])] = float(case["p"][series])
    return values


def live_run(risk: str, run, repo: Path = RECEIPTS_REPO, stamp=sealed_time) -> LiveRun | None:
    """The pass of ``run``, or None when its manifest is missing, unreadable, malformed or has no verified seal.

    The seal is checked on the bytes read, before they are interpreted.
    """
    run = utc(run)
    rel = f"manifest/{risk}/{run:%Y%m%d}.json"
    try:
        data = (Path(repo) / rel).read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        sealed_at = stamp(Path(repo), rel, digest)
        if sealed_at is None:
            return None
        manifest = json.loads(data)
        if manifest["risk"] != risk or utc(manifest["init_time"]) != run:
            return None
        values = _manifest_values(manifest, risk)
    except (OSError, ValueError, KeyError, TypeError, rc.ProspectiveError):
        return None
    found = _daily_run(risk, run, values, sealed_at)
    return LiveRun(found.run, found.probabilities, found.sealed_at, digest)


def current_run(
    risk: str, cutoff, repo: Path = RECEIPTS_REPO, stamp=sealed_time, delay: pd.Timedelta = DAILY_DELAY,
) -> LiveRun | None:
    """The only pass an emission may use: the latest R with R + delay <= t_cut.  Never an older one."""
    return live_run(risk, (utc(cutoff) - delay).normalize(), repo, stamp)


def emissions(start, end) -> list[Case]:
    """Every scheduled emission (HH:20 and HH:50, leads 1 to 6 h) with ``start <= t_cut <= end``."""
    start, end = utc(start), utc(end)
    first = start.floor("h") - pd.Timedelta(minutes=10)
    times = pd.date_range(first, end + CUT_DELAY, freq="30min")
    return [Case(t0, lead) for t0 in times if start <= t0 - CUT_DELAY <= end for lead in range(1, 7)]


def _scored(cases: list[Case], risk: str, site: str) -> list[Case]:
    """The emissions whose valid time has a daily event: the local window (wind) or the 00-12 UTC night (fog)."""
    if risk == "fog":
        return [case for case in cases if case.valid.hour < 12]
    valid = pd.DatetimeIndex([case.valid for case in cases])
    inside = crosswind_spain.in_local_window(valid.to_numpy(), wind_event(site))
    return [case for case, keep in zip(cases, inside, strict=True) if keep]


def live_coverage(start, end, repo: Path = RECEIPTS_REPO, stamp=sealed_time) -> pd.DataFrame:
    """Share of the scheduled cases that had a daily value at their cut, by airport, risk and series."""
    # The METAR and satellite latencies play no part in the daily input: the phase 8 floors are enough.
    reader = AsofReader(live=True, lat_metar=LAT_METAR, lat_sat=LAT_SAT)
    cases, rows = emissions(start, end), []
    for risk in ("wind", "fog"):
        runs: dict[pd.Timestamp, LiveRun | None] = {}
        for case in cases:
            expected = (case.cutoff - DAILY_DELAY).normalize()
            if expected not in runs:
                runs[expected] = current_run(risk, case.cutoff, repo, stamp)
        # Never reread: the digest is of the versions that were verified and used.
        used = "".join(found.manifest_sha256 for _, found in sorted(runs.items()) if found)
        digest = hashlib.sha256(used.encode())
        for site in PHASE7_AIRPORTS:
            event = wind_event(site).event_id if risk == "wind" else "v800"
            scored = _scored(cases, risk, site)
            for series in ("A0", "B"):
                present, lost = 0, {"sin pasada legible y sellada": 0, "sello posterior al corte": 0,
                                    "sin las dos horas": 0}
                for case in scored:
                    daily = runs[(case.cutoff - DAILY_DELAY).normalize()]
                    got = reader.select(case, station=site, risk=risk, event=event, series=series, daily_run=daily)
                    if got.daily is not None:
                        present += 1
                    elif daily is None:
                        lost["sin pasada legible y sellada"] += 1
                    elif daily.sealed_at > case.cutoff:
                        lost["sello posterior al corte"] += 1
                    else:
                        lost["sin las dos horas"] += 1
                notes = [f"{why}: {n}" for why, n in lost.items() if n]
                if risk == "fog" and site == "LEZL":
                    notes.insert(0, "LEZL niebla no se sella")
                if risk == "wind" and series == "B" and site in PROSPECTIVE_ONLY:
                    notes.insert(0, "el B sellado son los modelos de la fase 2, no el candidato")
                rows.append({
                    "aeropuerto": site, "riesgo": risk, "evento": event, "serie": series,
                    "periodo": f"vivo {utc(start):%Y%m%dT%H%M}..{utc(end):%Y%m%dT%H%M}",
                    "fuente": f"phase7/prospective/receipts_repo/manifest/{risk}" if present else "ausente",
                    "corte_ajuste": "2024-07-01" if (risk, series) == ("fog", "A0") else "2025-01-01",
                    "hash": digest.hexdigest() if present else "", "casos": len(scored), "presentes": present,
                    "cobertura": round(present / len(scored), 4) if scored else np.nan, "motivo": "; ".join(notes),
                })
    return pd.DataFrame(rows)

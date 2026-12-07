"""The daily pass as the nowcast sees it: phase 7 manifests (read only) and the scheduled hours of a run.

The rule of plan 2.5 itself (run R + 8 h <= t_cut, seal <= t_cut, both hours around t_k) is
:meth:`awr.nowcast.asof.AsofReader.select`; here every scheduled hour is listed, missing ones as NaN, so a
bracket never bridges a hole.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from awr import receipts as rc
from awr.config import DATA_DIR
from awr.custody import PHASE7_AIRPORTS, PROSPECTIVE_ONLY
from awr.nowcast.asof import DAILY_DELAY, DailyRun
from awr.nowcast.labels import wind_event
from awr.nowcast.tramo import utc

RECEIPTS_REPO = DATA_DIR / "phase7/prospective/receipts_repo"
WIND_LEADS = range(9, 73, 3)
FOG_HOURS = range(13)  # the night probability stands for 00-12 UTC of night N1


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
    return rc.timestamp_time(response)


def live_run(risk: str, run, repo: Path = RECEIPTS_REPO, stamp=sealed_time) -> DailyRun | None:
    """The sealed manifest of ``run``, or None when there is none."""
    run = utc(run)
    rel = f"manifest/{risk}/{run:%Y%m%d}.json"
    path = Path(repo) / rel
    if not path.is_file():
        return None
    data = path.read_bytes()
    manifest = json.loads(data)
    if manifest["risk"] != risk or utc(manifest["init_time"]) != run:
        raise ValueError(f"{rel}: the manifest is not the {risk} pass of {run:%Y-%m-%d}")
    values: dict[tuple[str, str, str], dict] = {}
    for case in manifest["cases"]:
        site = case["site"]
        if site not in PHASE7_AIRPORTS:
            continue
        if risk == "wind":
            if case["event"] != ("E3" if site in PROSPECTIVE_ONLY else "main"):
                continue
            event = wind_event(site).event_id
        elif case["event"] == "V800":
            event = "v800"
        else:
            continue
        for series in ("A0", "B"):
            values.setdefault((site, event, series), {})[utc(case["valid_time"])] = case["p"][series]
    return _daily_run(risk, run, values, stamp(Path(repo), rel, hashlib.sha256(data).hexdigest()))


def current_run(
    risk: str, cutoff, repo: Path = RECEIPTS_REPO, stamp=sealed_time, delay: pd.Timedelta = DAILY_DELAY,
) -> DailyRun | None:
    """The only pass an emission may use: the latest R with R + delay <= t_cut.  Never an older one."""
    return live_run(risk, (utc(cutoff) - delay).normalize(), repo, stamp)

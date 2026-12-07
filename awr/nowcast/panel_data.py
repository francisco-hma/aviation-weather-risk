"""The 0-6 h data of the panel (plan 8.1-8.3; contract in ``docs/nowcast_panel_data.md``).

:func:`publish` is what the step after an emission calls.  It reads the receipts repository, never writes to it, and
writes under the panel root:

* ``site/data/nowcast/latest.js``: the last emission, plus the line of the daily model and the satellite images;
* ``site/data/nowcast/YYYYMMDD/HHMM.js``: one per emission, written once, kept :data:`KEEP_ARCHIVE`;
* ``site/data/nowcast/sat/<zone>-<source>-<YYYYMMDDTHHMM>.png``: view-only images, kept :data:`KEEP_IMAGES`.

Everything is written first to ``<root>/nowcast_pending/`` and renamed into the site while the panel lock is free.  If
the panel job holds it, the files wait there for the next run: the emission and its stamps never wait.  The lock of
this step is ``<root>/nowcast.lock``.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import shutil
from collections.abc import Iterable, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from awr import crosswind_spain
from awr.custody import PHASE7_AIRPORTS
from awr.nowcast import features as ft
from awr.nowcast import live_daily
from awr.nowcast.asof import DailyBracket, DailyRun
from awr.nowcast.custody import RESULTS
from awr.nowcast.daily import interpolate_logit
from awr.nowcast.evaluate import ABSENT, NA, NR
from awr.nowcast.labels import wind_event
from awr.nowcast.live import HEADLINE
from awr.nowcast.metar_text import Report
from awr.nowcast.refs import apply_map
from awr.nowcast.tramo import utc
from awr.panel import schema

KEEP_ARCHIVE = pd.Timedelta(days=30)
KEEP_IMAGES = pd.Timedelta(hours=12)
SHOWN_IMAGES = pd.Timedelta(hours=6)  # latest.js names none older than this before its t0: the zip carries them all
STRIP = pd.Timedelta(hours=6)  # METAR strip, back from t_cut
ATTRIBUTION = "EUMETSAT, CC BY 4.0"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
SERVED_FILE = "test/served.csv"  # under results/phase8, written by the opening (T11)
MAPS_FILE = "refs/cut_2025-01-01/maps.json"  # the artefact cut, for the test and for the window (protocol 3.1)
_VERDICTS = {"demostrado": "demonstrated", "no demostrado": "not_demonstrated", NR: "nr", "peor": "worse",
             NA: "not_applicable"}
IMAGE_NAME = re.compile(
    rf"({'|'.join(schema.ZONES)})-({'|'.join(schema.IMAGE_SOURCES)})-(\d{{8}}T\d{{4}})\.png")


class PanelDataError(RuntimeError):
    """What was given, or what is on disk, cannot be published."""


@dataclass(frozen=True)
class Image:
    zone: str  # schema.ZONES
    slot_end: pd.Timestamp  # end of the scan shown
    png: bytes
    source: str  # schema.IMAGE_SOURCES


@dataclass(frozen=True)
class Published:
    status: str  # published | staged (the panel job holds the site) | empty (no emission yet)
    slot: str | None


def _z(t) -> str | None:
    return None if t is None else f"{utc(t):%Y-%m-%dT%H:%M:%SZ}"


def _round(x, digits: int) -> float | None:
    return round(float(x), digits) if x is not None and np.isfinite(x) else None


# --------------------------------------------------------------------------- one emission
def _cell(valid: str, p: Mapping, seal: Mapping | None) -> dict:
    served = "P" if seal and seal["vs_p"] == "worse" else "N"  # protocol 14.2
    value, climate = p[served], p["C"]
    x_clim = None if value is None or not climate else round(value / climate, 2)
    return {"valid": valid, "p": value, "served": served, "x_clim": x_clim}


def _strip(icao: str, rows: list, cutoff: pd.Timestamp) -> list[dict]:
    """``rows``: ``[observed, type, received, first seen, raw]`` as the inputs keep them."""
    recent = sorted((row for row in rows if utc(row[0]) > cutoff - STRIP), key=lambda row: utc(row[0]))
    reports = [Report(icao, observed, raw, kind) for observed, kind, _, _, raw in recent]
    values = ft._report_matrix(icao, reports)  # the numbers of the model, report by report
    column = {name: i for i, name in enumerate(ft._VALUES)}
    out = []
    for (observed, kind, received, _, raw), row in zip(recent, values, strict=True):
        wind = [{"runway_true_deg": float(bearing),
                 "crosswind_kt": _round(row[column[f"crosswind_kt_{i}"]], 1),
                 "tailwind_kt": _round(row[column[f"tailwind_kt_{i}"]], 1)}
                for i, bearing in enumerate(wind_event(icao).bearings, start=1)]
        out.append({"observed_at": _z(observed), "received_at": _z(received), "type": kind, "raw": raw, "wind": wind,
                    "visibility_m": _round(row[column["vis_m"]], 0),
                    "ceiling_ft": _round(row[column["bkn_ovc_ft"]], 0)})
    return out


def _emission(repo: Path, path: Path, seals: Mapping | None) -> dict:
    """The payload of one manifest, without the line and the images."""
    data = path.read_bytes()
    manifest = json.loads(data)
    inputs_path = repo / "inputs" / path.relative_to(repo / "manifest")
    frozen = inputs_path.read_bytes()
    if hashlib.sha256(frozen).hexdigest() != manifest["hashes"]["inputs"]:
        raise PanelDataError(f"the inputs of {manifest['slot']} are not those of their manifest")
    inputs = json.loads(frozen)
    t0, cutoff = utc(manifest["t0"]), utc(manifest["t_cut"])
    headline = {(r["risk"], r["icao"], r["lead"]): r["p"] for r in manifest["predictions"]
                if r["event"] == HEADLINE[r["risk"]]}
    airports = {}
    for icao in schema.AIRPORTS:
        mine = inputs["airports"][icao]
        seal = {risk: None if seals is None or (risk, icao) == schema.NOWCAST_ABSENT else dict(seals[risk][icao])
                for risk in ft.RISKS}
        cells = {
            risk: [_cell(_z(t0 + pd.Timedelta(hours=lead)), headline[risk, icao, lead], seal[risk])
                   if (risk, icao, lead) in headline and (risk, icao) != schema.NOWCAST_ABSENT else None
                   for lead in ft.LEADS]
            for risk in ft.RISKS
        }
        airports[icao] = cells | {
            "seal": seal,
            "metar": _strip(icao, mine["reports"], cutoff),
            "satellite": {
                "missing": bool(mine["features"]["sat_missing"]),
                "slot_end": _z(mine["certificate"]["sat_slot_end"]),
                "features": {name: mine["features"][name] for name in ft.SATELLITE_COLUMNS if name != "sat_missing"},
            },
        }
    missing = all(a["satellite"]["missing"] for a in airports.values())
    return {
        "schema": schema.SCHEMA_VERSION, "kind": "nowcast", "slot": manifest["slot"], "t0": _z(t0),
        "t_cut": _z(cutoff), "generated_at": _z(manifest["generated_at"]),
        "manifest_sha256": hashlib.sha256(data).hexdigest(),
        "satellite": "unavailable" if missing else "msg_l2",
        "evidence": "test_pending" if seals is None else "test_opened",
        "airports": airports, "line": None, "images": [],
    }


# --------------------------------------------------------------------------- the line of the daily model (plan 8.1)
def _bracketed(points: Mapping[pd.Timestamp, float], hour: pd.Timestamp) -> float:
    """B at ``hour``, in logit, from the two scheduled hours of the run around it; a missing one is never bridged."""
    left = max((t for t in points if t <= hour), default=None)
    right = min((t for t in points if t >= hour), default=None)
    if left is None or right is None or not (np.isfinite(points[left]) and np.isfinite(points[right])):
        return np.nan
    return interpolate_logit(DailyBracket(left, right, points[left], points[right]), hour)


def daily_line(t0: pd.Timestamp, daily: Mapping[str, DailyRun | None], maps: Mapping[str, Mapping]) -> dict | None:
    """B through its frozen map D_B at every whole hour from that of ``t0`` to the end of the runs in force."""
    for risk, fitted in maps.items():
        if fitted["series"] != "B" or fitted["risk"] != risk:
            raise PanelDataError(f"the line is drawn with the D_B map of {risk}, not {fitted['series']}")
    points: dict[tuple[str, str], dict] = {}
    for risk in ft.RISKS:
        run = daily.get(risk)
        if run is None or risk not in maps:
            continue
        for (kind, icao, event, series, valid), p in run.probabilities.items():
            wanted = wind_event(icao).event_id if risk == "wind" else HEADLINE[risk]
            if (kind, event, series) == (risk, wanted, "B"):
                points.setdefault((risk, icao), {})[utc(valid)] = p
    ends = [max(values) for values in points.values()]
    start = utc(t0).floor("h")
    if not ends or max(ends) < start:
        return None
    hours = pd.date_range(start, max(ends), freq="h")
    series = {icao: {} for icao in schema.AIRPORTS}
    for icao in schema.AIRPORTS:
        for risk in ft.RISKS:
            mine = points.get((risk, icao))
            if mine is None or (risk, icao) == schema.NOWCAST_ABSENT:
                series[icao][risk] = [None] * len(hours)
                continue
            cases = pd.DataFrame({"icao": icao, "event": HEADLINE[risk], "valid": hours})
            x = pd.DataFrame({"x": [_bracketed(mine, hour) for hour in hours]})
            p = apply_map(dict(maps[risk]), cases, x)
            if risk == "wind":  # the event only exists in the local window
                p = np.where(crosswind_spain.in_local_window(hours.to_numpy(), wind_event(icao)), p, np.nan)
            series[icao][risk] = [_round(value, 4) for value in p]
    runs = {risk: _z(daily[risk].run) if any(r == risk for r, _ in points) else None for risk in ft.RISKS}
    return {"runs": runs, "hours": [_z(hour) for hour in hours], "series": series}


# --------------------------------------------------------------------------- files
def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_bytes(data)
    os.replace(temporary, path)


def _js(key: str, payload: dict) -> bytes:
    schema.validate("nowcast", payload, key)
    return schema.to_js(key, payload).encode()


@contextmanager
def _lock(path: Path, *, wait: bool):
    """Yields False if ``wait`` is off and somebody else holds it."""
    with open(path, "w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


def _image_time(name: str) -> pd.Timestamp:
    return utc(pd.to_datetime(IMAGE_NAME.fullmatch(name)[3], format="%Y%m%dT%H%M"))


def _shown_images(folders: Iterable[Path], t0: pd.Timestamp, now: pd.Timestamp) -> list[dict]:
    """The newest image of each zone among those on disk, recent enough for ``t0``."""
    oldest = max(t0 - SHOWN_IMAGES, now - KEEP_IMAGES)
    names = sorted({p.name for folder in folders for p in folder.glob("*.png") if IMAGE_NAME.fullmatch(p.name)},
                   key=lambda name: (_image_time(name), name))
    newest = {IMAGE_NAME.fullmatch(name)[1]: name for name in names if _image_time(name) >= oldest}
    return [{"zone": zone, "slot_end": _z(_image_time(name)), "source": IMAGE_NAME.fullmatch(name)[2],
             "attribution": ATTRIBUTION, "file": f"data/nowcast/sat/{name}"} for zone, name in sorted(newest.items())]


def _prune(folder: Path, now: pd.Timestamp) -> None:
    for path in folder.glob("[0-9]*/*.js"):
        if utc(pd.to_datetime(path.parent.name + path.stem, format="%Y%m%d%H%M")) < now - KEEP_ARCHIVE:
            path.unlink()
    for day in folder.glob("[0-9]*"):
        if not any(day.iterdir()):
            shutil.rmtree(day)
    for path in (folder / "sat").glob("*.png"):
        if IMAGE_NAME.fullmatch(path.name) and _image_time(path.name) < now - KEEP_IMAGES:
            path.unlink()


def _promote(pending: Path, target: Path) -> None:
    """Rename every waiting file into the site; ``latest.js`` last, once all it names is there."""
    waiting = sorted((p for p in pending.rglob("*") if p.is_file() and not p.name.startswith(".")),
                     key=lambda p: (p.name == "latest.js", p.as_posix()))
    for path in waiting:
        destination = target / path.relative_to(pending)
        destination.parent.mkdir(parents=True, exist_ok=True)
        os.replace(path, destination)


def _check_seals(seals: Mapping | None) -> None:
    if seals is None:
        return
    absent = [f"{risk}/{icao}" for risk in ft.RISKS for icao in schema.AIRPORTS
              if (risk, icao) != schema.NOWCAST_ABSENT and not seals.get(risk, {}).get(icao)]
    if absent:
        raise PanelDataError(f"after the opening every cell has its seal; none for {', '.join(absent)}")


def read_served(path: Path) -> dict | None:
    """The ``seals`` of :func:`publish` from the ``served.csv`` of the opening (``evaluate.served``); None while
    there is none.  A table that is not whole, or whose ``served`` is not what its seals say, is refused."""
    path = Path(path)
    if not path.is_file():
        return None
    table = pd.read_csv(path, keep_default_na=False)
    expected = {(risk, icao) for risk in ft.RISKS for icao in PHASE7_AIRPORTS}
    if len(table) != len(expected) or set(zip(table["hazard"], table["icao"], strict=True)) != expected:
        raise PanelDataError(f"{path.name} does not hold its {len(expected)} cells, once each")
    seals: dict = {risk: {} for risk in ft.RISKS}
    for row in table.itertuples():
        cell, seal = (row.hazard, row.icao), None
        want = ABSENT
        if cell != schema.NOWCAST_ABSENT:
            seal = {"vs_p": _VERDICTS.get(row.seal_vs_P), "vs_db": _VERDICTS.get(row.seal_vs_D_B)}
            if seal["vs_p"] not in schema.SEAL_VS_P or seal["vs_db"] not in schema.SEAL_VS_DB:
                raise PanelDataError(f"{path.name}: unknown verdict at {row.hazard}/{row.icao}")
            want = "P" if seal["vs_p"] == "worse" else "N*"
        if row.served != want:
            raise PanelDataError(f"{path.name}: {row.hazard}/{row.icao} serves {row.served!r}, which contradicts it")
        seals[row.hazard][row.icao] = seal
    return seals


def _manifests(repo: Path) -> list[Path]:
    """The manifests that can be published, oldest first.  One whose inputs have not taken their name yet is left
    for the next run (``live._promote``)."""
    return [p for p in sorted(repo.glob("manifest/*/*.json"))
            if (repo / "inputs" / p.relative_to(repo / "manifest")).is_file()]


def publish_after(
    repo: Path, root: Path, *, now: pd.Timestamp, results: Path | None = None, daily=live_daily.current_run,
) -> Published:
    """:func:`publish` as the step after an emission calls it: the seals of ``served.csv``, and the line of the daily
    pass in force at the last ``t_cut`` through the frozen D_B maps, both from ``results`` (``results/phase8``)."""
    repo, results = Path(repo), Path(results or RESULTS)
    fitted = results / MAPS_FILE
    maps = {}
    if fitted.is_file():
        maps = {m["risk"]: m for name, m in json.loads(fitted.read_text()).items() if name.startswith("D_B_")}
    runs, manifests = None, _manifests(repo)
    if maps and manifests:
        cutoff = utc(json.loads(manifests[-1].read_bytes())["t_cut"])
        runs = {risk: daily(risk, cutoff) for risk in ft.RISKS}
    return publish(repo, root, now=now, seals=read_served(results / SERVED_FILE), daily=runs, maps=maps or None)


def publish(
    repo: Path, root: Path, *, now: pd.Timestamp, seals: Mapping | None = None,
    daily: Mapping[str, DailyRun | None] | None = None, maps: Mapping[str, Mapping] | None = None,
    images: Iterable[Image] = (),
) -> Published:
    """Bring the nowcast files of the panel under ``root`` up to date with the receipts repository ``repo``.

    Safe to repeat.  ``seals``: ``{risk: {icao: {"vs_p", "vs_db"}}}`` once the test is opened, None before.
    ``daily``: the pass in force per risk, and ``maps`` the frozen D_B maps (``refs.fit_map``); without them
    ``latest.js`` has no line.
    """
    repo, root, now = Path(repo), Path(root).expanduser(), utc(now)
    if "phase7" in root.resolve().parts:
        raise ValueError(f"phase 8 never writes under phase7: {root}")
    _check_seals(seals)
    images = list(images)
    for image in images:
        if not image.png.startswith(PNG_SIGNATURE):
            raise PanelDataError(f"the image of {image.zone} is not a PNG")
        if image.zone not in schema.ZONES or image.source not in schema.IMAGE_SOURCES:
            raise PanelDataError(f"unknown image zone or source: {image.zone}, {image.source}")
    root.mkdir(parents=True, exist_ok=True)
    pending, target = root / "nowcast_pending", root / "site/data/nowcast"
    with _lock(root / "nowcast.lock", wait=True):
        manifests = _manifests(repo)
        last, slot, files = (manifests[-1] if manifests else None), None, {}
        if last is not None:
            for path in manifests:
                name = f"{path.parent.name}/{path.stem}"
                t0 = utc(pd.to_datetime(name, format="%Y%m%d/%H%M"))
                if t0 < now - KEEP_ARCHIVE or any((f / f"{name}.js").is_file() for f in (target, pending)):
                    continue
                files[f"{name}.js"] = _js(f"nowcast/{name}", _emission(repo, path, seals))
        for image in images:
            files[f"sat/{image.zone}-{image.source}-{utc(image.slot_end):%Y%m%dT%H%M}.png"] = image.png
        payload = None if last is None else _emission(repo, last, seals)
        if payload is not None and daily is not None and maps is not None:
            payload["line"] = daily_line(utc(payload["t0"]), daily, maps)
        # Everything above can refuse; from here on files are only written, ``latest.js`` after what it names.
        for name, data in files.items():
            _write(pending / name, data)
        if payload is not None:
            slot = payload["slot"]
            payload["images"] = _shown_images((target / "sat", pending / "sat"), utc(payload["t0"]), now)
            _write(pending / "latest.js", _js("nowcast/latest", payload))
        if not any(p.is_file() for p in pending.rglob("*")):
            return Published("empty", slot)
        with _lock(root / "panel.lock", wait=False) as free:  # the lock of scripts/phase7_panel.py
            if not free:
                return Published("staged", slot)
            _promote(pending, target)
            _prune(target, now)
    return Published("published" if slot else "empty", slot)

"""Phase 7 panel: read-only readers of everything the panel takes in (plan, section 5.1).

Nothing here writes.  Nothing here opens a label, the closed custody or a closed test: result files are read through an
ALLOW-LIST (:data:`RESULT_FILES`), so a file that is not listed is refused, whatever its name.

Where the daily capture leaves things (read from ``awr/prospective_pass.py``, which another agent is finishing; if it
moves them, only :class:`PanelPaths` changes):

* sealed manifests: ``<receipts working copy>/manifest/{wind,fog}/YYYYMMDD.json`` (``awr.prospective``), the lost-pass
  registry ``<receipts>/missed_passes/{risk}.json``;
* members of the airports: ``<live>/ens/{ifs,gefs}/ICAO/YYYY-MM.parquet`` (wind) and ``<live>/ens_fog/...`` (fog);
* METAR: ``<live>/metar/ICAO.parquet`` (columns ``valid, drct, sknt, gust, vsby, is_vrb, metar``);
* "capture finished": the capture writes ``<live>/done/YYYYMMDD/done.json`` when a pass ends (:func:`read_done`); if it
  is not there (an older capture), the substitute of contract C0 is used: the manifest of the day, or a line of the
  lost-pass registry, and ``pass.lock`` free (:func:`capture_status`);
* rehearsal passes (before day 0) live under ``<receipts>/rehearsal/manifest/...``; they are read, marked, and never
  counted (:func:`list_pass_dates` lists only the real ones).

The manifest checks of ``awr.prospective.read_manifest`` (schema, arms, deadlines, probabilities) are reused as they
are: a manifest with an arm missing or an unknown schema is refused, not repaired.
"""
from __future__ import annotations

import fcntl
import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from awr import panel_cells as pcell
from awr import prospective as pr
from awr.config import DATA_DIR, SITES
from awr.panel.schema import AIRPORTS, WIND_LEADS
from awr.prospective_common import (
    REPO,
    RESULTS,
    ProspectiveError,
    day0_of,
    is_sha256,
    read_json,
    sha256_file,
    utc,
)

MANIFEST_RISKS = ("wind", "fog")  # contrails are not captured yet (no date; plan v4 9.1)
MODELS = ("ifs", "gefs")
MIN_FREE_GB = 2.0  # the generator refuses to start with less (plan 5.3)
METAR_COLUMNS = ("valid", "drct", "sknt", "gust", "vsby", "is_vrb", "metar")
MEMBER_COLUMNS = ("site", "init_time", "lead_h", "valid_time", "member", "u10", "v10", "gust")
FOG_MEMBER_KEYS = ("site", "init_time", "lead_h", "valid_time", "member")

# The only result files the panel reads (plan 5.1 and 3.7), relative to ``results/``.  An allow-list on purpose:
# the closed test predictions and the labels sit next to them and must stay unreachable from here.
RESULT_FILES = (
    r"phase7/test/(served|contrasts|cells|e1_quarantine_gefs)\.csv",
    r"phase7/test/summary\.json",
    r"phase7/g0/event_assignment\.csv",
    r"phase7/(test_opened|test_reservations_annulled|frozen_choices|prospective_windows|receipts_config)\.json",
    r"phase8/receipts_config\.json",  # only for the privacy scan: the owner must not appear in the site
    r"phase7/panel/(served|evidence|cells)\.json",
    r"phase[1-6]/summary\.json",
    r"phase[1-6]/frozen_choices\.json",
)
_RESULT_RX = tuple(re.compile(f"^{p}$") for p in RESULT_FILES)
_DMS = re.compile(r"^(\d{2})(\d{2})(\d{2})([NS])\s+(\d{3})(\d{2})(\d{2})([EW])")


class PanelInputError(RuntimeError):
    """An input of the panel is missing, malformed or not allowed."""


# =========================================================================== where things are
@dataclass(frozen=True)
class PanelPaths:
    """Every root the panel reads from.  ``default()`` is the real layout; tests pass temporary folders."""

    repo: Path = REPO
    results: Path = RESULTS.parent
    live: Path = DATA_DIR / "phase7" / "prospective"
    receipts: Path = DATA_DIR / "phase7" / "prospective" / "receipts_repo"

    @classmethod
    def default(cls) -> PanelPaths:
        return cls()

    @property
    def panel_cells_dir(self) -> Path:
        return self.results / "phase7" / "panel"


# =========================================================================== manifests
@dataclass(frozen=True)
class SealedManifest:
    """A sealed manifest as read: its content, the SHA-256 of its file and whether it is a rehearsal pass."""

    data: dict
    sha256: str
    path: Path

    @property
    def risk(self) -> str:
        return self.data["risk"]

    @property
    def pass_date(self) -> str:
        return self.data["pass_date"]

    @property
    def rehearsal(self) -> bool:
        """A rehearsal pass (before day 0): flagged in the manifest or stored under ``rehearsal/``; it is never counted."""
        return bool(self.data.get("rehearsal", False)) or self.path.parents[2].name == "rehearsal"

    def sites(self) -> list[str]:
        return sorted({c["site"] for c in self.data["cases"]})

    def arms_of(self, site: str) -> list[str]:
        """The arms with a probability in at least one case of ``site`` (empty: the site is not in the manifest)."""
        return sorted({a for c in self.data["cases"] if c["site"] == site for a in c["p"]})

    def series(self, site: str, arm: str, leads=WIND_LEADS) -> list[float | None]:
        """The probability of ``arm`` at ``site`` for each lead, ``None`` where the manifest has no case or no such arm.
        Nothing is filled in: an arm that is not in the manifest is 'no data' (plan 5.3)."""
        by_lead = {c["lead_h"]: c["p"].get(arm) for c in self.data["cases"] if c["site"] == site}
        return [by_lead.get(lead) for lead in leads]

    def night(self, site: str, arm: str) -> float | None:
        """Fog: the probability of ``arm`` for the night the pass forecasts at ``site`` (``None`` if absent)."""
        for c in self.data["cases"]:
            if c["site"] == site:
                return c["p"].get(arm)
        return None


def manifest_path(paths: PanelPaths, risk: str, pass_date, rehearsal: bool | None = None) -> Path:
    """Where the manifest of a pass is.  ``rehearsal`` None: the real one if it exists, else the rehearsal one if that
    exists, else the (missing) real path; True / False force one."""
    if risk not in MANIFEST_RISKS:
        raise PanelInputError(f"no manifest of risk {risk!r} is read here; known: {MANIFEST_RISKS}")
    rel = pr.manifest_relpath(risk, pass_date)
    real, reh = Path(paths.receipts) / rel, Path(paths.receipts) / "rehearsal" / rel
    if rehearsal is True:
        return reh
    if rehearsal is False:
        return real
    return reh if (not real.is_file() and reh.is_file()) else real


def list_pass_dates(paths: PanelPaths, risk: str, rehearsal: bool = False) -> list[str]:
    """Pass dates (``YYYYMMDD``) that have a manifest of ``risk``, ascending: the real ones, or with ``rehearsal`` the
    rehearsal ones (which never count)."""
    if risk not in MANIFEST_RISKS:
        raise PanelInputError(f"no manifest of risk {risk!r} is read here; known: {MANIFEST_RISKS}")
    root = Path(paths.receipts) / "rehearsal" if rehearsal else Path(paths.receipts)
    return [p.stem for p in pr.list_manifests(root, risk)]


def latest_pass_date(paths: PanelPaths, risk: str = "wind") -> str | None:
    d = list_pass_dates(paths, risk)
    return d[-1] if d else None


# =========================================================================== "capture finished"
def done_path(paths: PanelPaths, pass_date) -> Path:
    return Path(paths.live) / "done" / utc(pass_date).strftime("%Y%m%d") / "done.json"


def read_done(paths: PanelPaths, pass_date) -> dict | None:
    """The witness the capture leaves at the end of a pass (``done/YYYYMMDD/done.json``), or ``None`` if there is none."""
    p = done_path(paths, pass_date)
    if not p.is_file():
        return None
    try:
        d = json.loads(p.read_text())
    except json.JSONDecodeError as e:
        raise PanelInputError(f"{p.name}: not valid JSON ({e})") from e
    if not isinstance(d, dict) or not isinstance(d.get("risks"), dict) or "complete" not in d:
        raise PanelInputError(f"{p.name}: not a done file of the capture")
    return d


def capture_running(paths: PanelPaths) -> bool:
    """Whether the capture holds ``pass.lock`` (a shared, non-blocking, read-only probe: it never takes the lock from it)."""
    p = Path(paths.live) / "pass.lock"
    if not p.is_file():
        return False
    with open(p, "rb") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(fh, fcntl.LOCK_UN)
    return False


def _fog_expected(paths: PanelPaths, pass_date) -> bool:
    """The fog window is open for this day (from its day 0 on; rehearsals before day 0 need only the wind manifest)."""
    d0 = day0_of_risk(paths, "fog")
    return d0 is not None and utc(pass_date).normalize() >= d0.normalize()


def capture_status(paths: PanelPaths, pass_date) -> dict:
    """What the capture did for ``pass_date``: ``{"state", "witness", "rehearsal"}`` where ``state`` is

    * ``done``: the wind pass is sealed (a manifest exists);
    * ``lost``: the capture finished and the wind pass is registered as lost (``cause`` in the result);
    * ``running``: the capture holds ``pass.lock``;
    * ``pending``: nothing yet.

    ``witness`` is ``done.json`` when the capture wrote it, else ``manifest`` (the substitute of contract C0: the manifest
    or the lost-pass registry for every risk expected, and ``pass.lock`` free)."""
    day = utc(pass_date).strftime("%Y%m%d")
    done = read_done(paths, day)
    wind_path = manifest_path(paths, "wind", day)
    if done is not None:
        w = done["risks"].get("wind", {})
        if not done["complete"]:
            return {"state": "pending", "witness": "done.json", "rehearsal": bool(done.get("rehearsal"))}
        if w.get("status") == "sealed" and wind_path.is_file():
            return {"state": "done", "witness": "done.json", "rehearsal": bool(done.get("rehearsal"))}
        if w.get("status") == "lost":
            return {"state": "lost", "witness": "done.json", "rehearsal": bool(done.get("rehearsal")), "cause": w.get("cause")}
        return {"state": "pending", "witness": "done.json", "rehearsal": bool(done.get("rehearsal"))}
    lost = {risk: [r for r in read_lost_passes(paths, risk) if r.get("pass_date") == day] for risk in MANIFEST_RISKS}
    need = ["wind"] + (["fog"] if _fog_expected(paths, day) else [])
    have = {r: manifest_path(paths, r, day).is_file() or bool(lost[r]) for r in need}
    if capture_running(paths) or not all(have.values()):
        return {"state": "running" if capture_running(paths) else "pending", "witness": None, "rehearsal": False}
    reh = wind_path.is_file() and SealedManifest({}, "", wind_path).rehearsal
    if wind_path.is_file():
        return {"state": "done", "witness": "manifest", "rehearsal": bool(reh)}
    return {"state": "lost", "witness": "manifest", "rehearsal": False, "cause": lost["wind"][0].get("cause")}


def capture_done(paths: PanelPaths, pass_date) -> bool:
    """The capture of this day has finished and left a wind manifest to build from (``capture_status``: ``done``)."""
    return capture_status(paths, pass_date)["state"] == "done"


def read_manifest(paths: PanelPaths, risk: str, pass_date) -> SealedManifest:
    """The sealed manifest of a pass, checked: the schema and arms of ``awr.prospective.read_manifest`` plus the
    panel's own (risk and date agree with the file, a 00 UTC pass, known airports, leads of the panel's slider)."""
    path = manifest_path(paths, risk, pass_date)
    if not path.is_file():
        raise PanelInputError(f"no {risk} manifest for the pass {pass_date}")
    try:
        man = pr.read_manifest(path)
    except (ProspectiveError, json.JSONDecodeError, KeyError, TypeError) as e:
        raise PanelInputError(f"{path.name}: {e}") from e
    if man["risk"] != risk or man["pass_date"] != path.stem:
        raise PanelInputError(f"{path.name}: the manifest says {man['risk']} {man['pass_date']}, not the file it sits in")
    init = utc(man["init_time"])
    if init != init.normalize() or init.strftime("%Y%m%d") != man["pass_date"]:
        raise PanelInputError(f"{path.name}: the pass is not initialised at 00 UTC of its date")
    for c in man["cases"]:
        if c["site"] not in AIRPORTS:
            raise PanelInputError(f"{path.name}: {c['site']} is not one of the 12 airports of the panel")
        if risk == "wind" and c["lead_h"] not in WIND_LEADS:
            raise PanelInputError(f"{path.name}: lead +{c['lead_h']} h is not a lead of the wind slider")
        if risk == "fog" and c.get("night") not in (None, 1):
            raise PanelInputError(f"{path.name}: only night N1 is forecast (got night {c.get('night')})")
    return SealedManifest(man, sha256_file(path), path)


def read_lost_passes(paths: PanelPaths, risk: str) -> list[dict]:
    """The lost-pass registry of the receipts copy (empty if there is none yet)."""
    if risk not in MANIFEST_RISKS:
        raise PanelInputError(f"no registry of risk {risk!r}")
    rows = read_json(pr.missed_path(paths.receipts, risk), [])
    if not isinstance(rows, list):
        raise PanelInputError(f"missed_passes/{risk}.json is not a list")
    return rows


# =========================================================================== members and METAR (the capture's store)
def _month(day) -> str:
    return utc(day).strftime("%Y-%m")


def read_members(paths: PanelPaths, model: str, icao: str, pass_date, *, fog: bool = False) -> pd.DataFrame:
    """The members of the run of ``pass_date`` at ``icao`` from the capture's live store (``ens`` or, with ``fog``,
    ``ens_fog``), one row per lead and member.  Empty frame if the month file or the run is missing."""
    if model not in MODELS:
        raise PanelInputError(f"model must be one of {MODELS}")
    if icao not in AIRPORTS:
        raise PanelInputError(f"{icao} is not one of the 12 airports of the panel")
    root = "ens_fog" if fog else "ens"
    path = Path(paths.live) / root / model / icao / f"{_month(pass_date)}.parquet"
    if not path.is_file():
        return pd.DataFrame(columns=list(FOG_MEMBER_KEYS if fog else MEMBER_COLUMNS))
    df = pd.read_parquet(path)
    need = FOG_MEMBER_KEYS if fog else MEMBER_COLUMNS
    missing = [c for c in need if c not in df.columns]
    if missing:
        raise PanelInputError(f"{path.name}: members without columns {missing}")
    day = utc(pass_date).normalize()
    keep = pd.DatetimeIndex(df["init_time"]).tz_convert("UTC").normalize() == day
    return df.loc[keep].reset_index(drop=True)


def read_metar(paths: PanelPaths, icao: str) -> pd.DataFrame:
    """The METAR the capture keeps for ``icao`` (as parsed by the capture), sorted by time.  Empty if none yet."""
    if icao not in AIRPORTS:
        raise PanelInputError(f"{icao} is not one of the 12 airports of the panel")
    path = Path(paths.live) / "metar" / f"{icao}.parquet"
    if not path.is_file():
        return pd.DataFrame(columns=list(METAR_COLUMNS))
    df = pd.read_parquet(path)
    missing = [c for c in METAR_COLUMNS if c not in df.columns]
    if missing:
        raise PanelInputError(f"{path.name}: METAR without columns {missing}")
    df = df.copy()
    df["valid"] = pd.to_datetime(df["valid"], utc=True)
    return df.sort_values("valid", ignore_index=True)


# =========================================================================== results (allow-listed)
def _result_path(paths: PanelPaths, rel: str) -> Path:
    rel = rel.replace("\\", "/")
    if rel.startswith("/") or ".." in rel.split("/") or not any(rx.match(rel) for rx in _RESULT_RX):
        raise PanelInputError(f"results/{rel}: not a file the panel may read (allow-list)")
    p = Path(paths.results) / rel
    if not p.is_file():
        raise PanelInputError(f"results/{rel}: missing")
    return p


def read_result_table(paths: PanelPaths, rel: str) -> pd.DataFrame:
    """A CSV of ``results/`` from the allow-list."""
    p = _result_path(paths, rel)
    if p.suffix != ".csv":
        raise PanelInputError(f"results/{rel}: not a table")
    return pd.read_csv(p)


def read_result_json(paths: PanelPaths, rel: str) -> dict:
    """A JSON of ``results/`` from the allow-list."""
    p = _result_path(paths, rel)
    if p.suffix != ".json":
        raise PanelInputError(f"results/{rel}: not a JSON file")
    return json.loads(p.read_text())


def read_windows(paths: PanelPaths) -> dict | None:
    """``results/phase7/prospective_windows.json`` (day 0 per risk) or ``None`` if there is no file yet (D4)."""
    try:
        return read_result_json(paths, "phase7/prospective_windows.json")
    except PanelInputError:
        return None


def day0_of_risk(paths: PanelPaths, risk: str) -> pd.Timestamp | None:
    """Day 0 of the window of ``risk``, or ``None`` while there is no window ('window not started yet')."""
    w = read_windows(paths)
    if not w or risk not in w:
        return None
    return day0_of(risk, w)


def read_cells(paths: PanelPaths) -> dict:
    """``results/phase7/panel/cells.json`` with its structure checked.  Whether it is CURRENT is :func:`cells_check`."""
    cells = read_result_json(paths, "phase7/panel/cells.json")
    if cells.get("schema") != 1 or not isinstance(cells.get("cells"), list):
        raise PanelInputError("cells.json: unknown schema")
    for c in cells["cells"]:
        for k in ("cell", "zone", "risk", "served_arm", "served_inference_sha256", "field1", "field2", "measured", "evidence", "candidate"):
            if k not in c:
                raise PanelInputError(f"cells.json: cell {c.get('cell')!r} lacks {k!r}")
        if c["field1"] not in pcell.FIELD1 or c["field2"] not in pcell.FIELD2:
            raise PanelInputError(f"cells.json: cell {c['cell']} has a seal that is not in the vocabulary of panel_cells")
        if not is_sha256(c["served_inference_sha256"]):
            raise PanelInputError(f"cells.json: cell {c['cell']} has no served hash")
    return cells


def cells_check(paths: PanelPaths) -> None:
    """The generator's door (plan 5.3): ``cells.json`` must equal what ``panel_cells`` regenerates from ``results/``;
    otherwise nothing is written."""
    d = paths.panel_cells_dir
    try:
        pcell.check_cells(d / "cells.json", d / "served.json", d / "evidence.json", paths.repo)
    except (ProspectiveError, FileNotFoundError, KeyError, json.JSONDecodeError) as e:
        raise PanelInputError(f"cells.json is not current: {e}") from e


# =========================================================================== runways, airports, events
def read_runways(paths: PanelPaths | None = None) -> dict:
    """The AIP runway file (``awr/data/runways_spain.json``): 10 airports.  LEMD and LEMG have theirs in ``awr.runways``."""
    p = Path((paths or PanelPaths.default()).repo) / "awr" / "data" / "runways_spain.json"
    if not p.is_file():
        raise PanelInputError("awr/data/runways_spain.json is missing")
    return json.loads(p.read_text())


def parse_arp(text: str) -> tuple[float, float]:
    """``'411749N 0020442E. See ...'`` -> (latitude, longitude) in degrees, east positive."""
    m = _DMS.match(text.strip())
    if not m:
        raise PanelInputError(f"not an AIP reference point: {text[:30]!r}")
    la = int(m[1]) + int(m[2]) / 60 + int(m[3]) / 3600
    lo = int(m[5]) + int(m[6]) / 60 + int(m[7]) / 3600
    return (-la if m[4] == "S" else la, -lo if m[8] == "W" else lo)


def airport_coordinates(paths: PanelPaths | None = None) -> dict[str, tuple[float, float]]:
    """The 12 airports with their reference point: the AIP ARP for the ten of phase 7, ``awr.config.SITES`` for LEMD and
    LEMG.  ``awr/config.py`` and the runway file are frozen: read, never edited."""
    rw = read_runways(paths)["airports"]
    out: dict[str, tuple[float, float]] = {}
    for icao in AIRPORTS:
        if icao in SITES:
            out[icao] = (float(SITES[icao][0]), float(SITES[icao][1]))
        elif icao in rw:
            out[icao] = parse_arp(rw[icao]["arp_aip"])
        else:
            raise PanelInputError(f"{icao}: no reference point in awr.config nor in the AIP file")
    return out


def read_event_assignment(paths: PanelPaths) -> dict[str, str]:
    """``{icao: effective wind event id}`` from the E4 deliverable (``nr`` = no event)."""
    e4 = read_result_table(paths, "phase7/g0/event_assignment.csv")
    return {str(r.icao): str(r.evento_efectivo) for r in e4.itertuples(index=False)}


# =========================================================================== frozen code (the isolation tests of 5.4)
def frozen_code_sha256(paths: PanelPaths) -> dict[str, str]:
    """``code_sha256`` of ``results/phase7/frozen_choices.json``: every frozen file and the hash it was frozen with."""
    code = read_result_json(paths, "phase7/frozen_choices.json").get("code_sha256")
    if not isinstance(code, dict) or not code or not all(is_sha256(v) for v in code.values()):
        raise PanelInputError("frozen_choices.json: no code_sha256")
    return code


def current_code_sha256(paths: PanelPaths) -> dict[str, str]:
    """The SHA-256 of every frozen file as it is on disk now (``MISSING`` if gone)."""
    return {rel: (sha256_file(Path(paths.repo) / rel) if (Path(paths.repo) / rel).is_file() else "MISSING")
            for rel in frozen_code_sha256(paths)}


def frozen_code_mismatches(paths: PanelPaths) -> list[str]:
    """Frozen files whose hash on disk is not the frozen one (an empty list is what plan 5.4, test 1 asks for)."""
    cur = current_code_sha256(paths)
    return sorted(rel for rel, h in frozen_code_sha256(paths).items() if cur[rel] != h)


# =========================================================================== disk
def free_gb(path: Path | str) -> float:
    p = Path(path)
    while not p.exists() and p != p.parent:
        p = p.parent
    return shutil.disk_usage(p).free / 1e9


def check_free_space(path: Path | str, min_gb: float = MIN_FREE_GB) -> float:
    """Refuse to start with less than ``min_gb`` free (plan 5.3).  Returns the free space in GB."""
    f = free_gb(path)
    if f < min_gb:
        raise PanelInputError(f"{f:.1f} GB free under {path}: the panel needs at least {min_gb} GB")
    return f

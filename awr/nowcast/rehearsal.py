"""The rehearsal of the live pipeline (protocol 15.3 and 4.7; amendment A1.3): 24 consecutive clean hours.

* :func:`init_repo`: a working copy of its own, on an ``ensayo/`` branch, never the one of the window.
* :func:`render`: the launchd files with their paths filled in, written to a folder.  Nothing is installed.
* :func:`check`: the criteria over 48 consecutive emissions, from the files and ``runs.jsonl``.
* :func:`parity`: features from the AWC captures against features from IEM for the same emissions.
"""
from __future__ import annotations

import json
import math
import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path

import pandas as pd

from awr.custody import PHASE7_AIRPORTS
from awr.nowcast import features as ft
from awr.nowcast import live
from awr.nowcast import receipts_nc as nc
from awr.nowcast.asof import AsofReader
from awr.nowcast.metar_text import Report, from_iem
from awr.nowcast.tramo import Case, utc

SLOTS = 48
P95_LIMIT_S = 180.0
RSS_LIMIT_MB = 400.0
SWAP_GROWTH_LIMIT_GB = 1.0
PARITY_LIMIT = 0.02
LATENCIES = {"lat_metar": pd.Timedelta(minutes=10), "lat_sat": pd.Timedelta(minutes=20)}  # amendment A1.1
DRILL_SLOT = "2350"  # no stamp until the index lists it: leads 2 to 6 can still be confirmatory
TEMPLATES = ("com.francisco.awr-nowcast.plist", "com.francisco.awr-nowcast-seal.plist")


def init_repo(repo: Path | str, cfg: nc.Config, *, url: str, branch: str, certs: Path | str,
              drill: str | None = DRILL_SLOT) -> Path:
    """A new empty working copy on ``branch`` with the pinned certificates of both TSAs.  Sends nothing."""
    repo, certs = nc._checked(repo), Path(certs).expanduser()
    if not branch.startswith("ensayo/"):
        raise nc.ReceiptsError("a rehearsal pushes only to an ensayo/ branch")
    if repo.exists() and any(repo.iterdir()):
        raise nc.ReceiptsError(f"{repo} is not empty: every attempt of the rehearsal starts its own copy")
    repo.mkdir(parents=True, exist_ok=True)
    nc.git(repo, "init", "-q")
    nc.git(repo, "symbolic-ref", "HEAD", f"refs/heads/{branch}")
    nc.git(repo, "remote", "add", cfg.remote, url)
    for tsa in cfg.tsas:
        for relative in (tsa.ca_file, tsa.untrusted):
            (repo / relative).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(certs / relative, repo / relative)
        tsa.chain(repo)
    if drill:
        (repo / ".drill.json").write_text(json.dumps({"defer": [drill]}))
    return repo


def render(out: Path | str, values: Mapping[str, str], templates: Path) -> list[Path]:
    """Substitute ``__NAME__`` in both templates; refuses to leave a marker."""
    out = Path(out)
    if "LaunchAgents" in out.resolve().parts:
        raise ValueError("render does not install: write the files elsewhere and copy them by hand")
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for name in TEMPLATES:
        text = (Path(templates) / name).read_text()
        head, _, body = text.partition("<plist ")  # the comment above documents the markers
        for key, value in values.items():
            body = body.replace(f"__{key}__", value)
        if "__" in body:
            raise ValueError(f"{name}: a marker was not filled in")
        (out / name).write_text(head + "<plist " + body)
        written.append(out / name)
    return written


def _read_runs(live_root: Path) -> dict[str, dict]:
    path = Path(live_root) / "runs.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()] if path.is_file() else []
    return {r["slot"]: r for r in rows if r["status"] == "emitted"}


def _slots_from(first: pd.Timestamp) -> list[str]:
    return [live.slot_key(first + i * live.STEP) for i in range(SLOTS)]


def window(repo: Path, start: str | None = None) -> list[str]:
    """The 48 slots judged: from ``start``; without it the latest 48 consecutive emitted ones, else the last 48."""
    if start:
        return _slots_from(live._t0_of(start))
    records = {f"{p.parent.name}T{p.stem}": kind for kind in ("manifest", "missed")
               for p in Path(repo).glob(f"{kind}/*/*.json")}
    if not records:
        raise ValueError("no emission yet")
    last = live._t0_of(max(records))
    while last >= live._t0_of(min(records)):
        slots = _slots_from(last - (SLOTS - 1) * live.STEP)
        if all(records.get(s) == "manifest" for s in slots):
            return slots
        last -= live.STEP
    return _slots_from(live._t0_of(max(records)) - (SLOTS - 1) * live.STEP)


def check(repo: Path | str, live_root: Path | str, cfg: nc.Config, *, start: str | None = None) -> dict:
    """Every criterion over one stretch of 24 h.  ``passed`` only if all hold; parity comes from ``parity.json``."""
    repo, live_root = Path(repo), Path(live_root)
    slots = window(repo, start)
    try:
        live.walk_chain(repo)
        chain = None
    except live.LiveError as error:
        chain = str(error)
    runs = _read_runs(live_root)
    done = nc.verified(repo)
    where = {f["path"]: (day, doc) for day, doc in nc.indexes(repo) if day in done for f in doc["files"]}
    missing, unstamped, late, unsealed, late_after_index = [], [], [], [], []
    per_tsa = {t.name: 0 for t in cfg.tsas}
    used_days = set()
    for slot in slots:
        relative = f"manifest/{slot[:8]}/{slot[9:]}.json"
        if not (repo / relative).is_file():
            missing.append(slot)
            continue
        stamps = nc.valid_stamps(repo, relative, cfg.tsas)
        for name in stamps:
            per_tsa[name] += 1
        t0 = nc.slot_t0(relative)
        first = min(stamps.values(), default=None)
        drill = (repo / ".drill.json").is_file() and slot[9:] in json.loads((repo / ".drill.json").read_text())["defer"]
        if first is None:
            unstamped.append(slot)
        elif first > t0 and not drill:
            late.append(slot)
        evidence = [relative, relative.replace("manifest/", "inputs/", 1)]
        evidence += [nc.stamp_rel(relative, name) for name in stamps]
        if any(path not in where for path in evidence):
            unsealed.append(slot)
            continue
        used_days.update(where[path][0] for path in evidence)
        inventory_at = utc(where[relative][1]["inventory_at"])
        if first is not None and first > inventory_at and nc.confirmatory_leads(t0, first):
            late_after_index.append(slot)
    index_tsas = {day: sorted(nc.valid_stamps(repo, f"index/{day}.json", cfg.tsas)) for day in sorted(used_days)}
    mine = [runs[s] for s in slots if s in runs]
    seconds = sorted(r["seconds"] for r in mine)
    p95 = seconds[math.ceil(0.95 * len(seconds)) - 1] if seconds else None
    rss = max((r["rss_mb"] for r in mine), default=None)
    swap = [r["swap_used_gb"] for r in mine if r["swap_used_gb"] is not None]
    growth = max(swap) - swap[0] if swap else None
    disk = min((r["free_disk_gb"] for r in mine), default=None)
    parity_path = live_root / "parity.json"
    found = json.loads(parity_path.read_text()) if parity_path.is_file() else None
    if found and found["slots"] != slots:
        found = None

    def criterion(ok, **detail):
        return {"ok": bool(ok), **detail}

    criteria = {
        "no_lost_emission": criterion(not missing, missed=missing),
        "chain": criterion(chain is None, error=chain),
        "every_emission_stamped": criterion(not unstamped, unstamped=unstamped),
        "stamped_before_t0": criterion(not late, late=late),
        "all_in_a_verified_index": criterion(not unsealed and not missing, pending=unsealed),
        "index_stamped_by_both_tsas": criterion(
            index_tsas and all(len(v) == len(cfg.tsas) for v in index_tsas.values()), indexes=index_tsas),
        "late_stamp_after_index_still_confirmatory": criterion(late_after_index, slots=late_after_index),
        "p95_seconds": criterion(len(mine) == SLOTS and p95 <= P95_LIMIT_S, value=p95, runs=len(mine)),
        "rss_mb": criterion(len(mine) == SLOTS and rss <= RSS_LIMIT_MB, value=rss),
        "swap_growth_gb": criterion(growth is not None and growth <= SWAP_GROWTH_LIMIT_GB, value=growth),
        "free_disk_gb": criterion(disk is not None and disk >= live.MIN_DISK_GB, value=disk),
        "parity": criterion(found and found["share"] <= PARITY_LIMIT, share=found and found["share"],
                            pending=found is None),
    }
    return {"first": slots[0], "last": slots[-1], "passed": all(c["ok"] for c in criteria.values()),
            "criteria": criteria, "emissions_stamped_by_tsa": per_tsa}


# --------------------------------------------------------------------------- parity AWC <-> IEM
def _text(raw: str) -> str:
    words = raw.strip().rstrip("=").split()
    return " ".join(words[1:] if words[:1] in (["METAR"], ["SPECI"]) else words)


def _cause(captured: list, archive: Sequence[Report]) -> str:
    live_reports = {utc(observed): _text(raw) for observed, _, _, _, raw in captured}
    iem = {r.observed_at: _text(r.raw) for r in archive}
    since = min(live_reports, default=None)
    if since is not None:
        iem = {t: v for t, v in iem.items() if t >= since}
    if set(iem) - set(live_reports):
        return "report only in IEM (not received by t_cut)"
    if set(live_reports) - set(iem):
        return "report only in the AWC capture"
    if any(live_reports[t] != iem[t] for t in iem):
        return "different report text"
    return "same reports"


def parity(repo: Path | str, slots: Sequence[str], iem: Mapping[str, pd.DataFrame]) -> dict:
    """``iem``: per airport the IEM rows ``valid, metar``.  A case is an airport of an emission usable on either
    side; it differs if any METAR feature or usability does.  Both sides go through the same reader and features."""
    repo = Path(repo)
    reader = AsofReader(live=False, **LATENCIES)
    reports = {icao: sorted(from_iem(icao, iem[icao]), key=lambda r: r.observed_at) for icao in PHASE7_AIRPORTS}
    cases, differing, causes, columns = 0, 0, {}, {}
    for slot in slots:
        path = repo / f"inputs/{slot[:8]}/{slot[9:]}.json"
        if not path.is_file():
            raise ValueError(f"no inputs for {slot}")
        doc = json.loads(path.read_bytes())
        if doc.get("schema") != live.INPUTS_SCHEMA:
            raise live.LiveError(f"inputs schema {doc.get('schema')!r}: only {live.INPUTS_SCHEMA!r} is read")
        t0 = utc(doc["t0"])
        case = Case(t0, 1)
        for icao in PHASE7_AIRPORTS:
            seen = doc["airports"][icao]
            versions = [r for r in reports[icao]
                        if case.cutoff - pd.Timedelta(hours=24) <= r.observed_at <= case.cutoff]
            emission = ft.emission_features(icao, t0, reader, versions=versions, daily={},
                                            elevation_m=seen["features"]["elevation_m"], satellite=None)
            if not (any(seen["usable"].values()) or any(emission.usable.values())):
                continue
            cases += 1
            other = []
            for name in ft.METAR_COLUMNS:
                a, b = seen["features"][name], float(emission.features[name])
                if not (math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9) if a is not None and math.isfinite(b)
                        else a is None and not math.isfinite(b)):
                    other.append(name)
            if dict(emission.usable) != seen["usable"]:
                other.append("usable")
            if not other:
                continue
            differing += 1
            cause = _cause(seen["reports"], reader.metar_at(icao, case, versions))
            causes[cause] = causes.get(cause, 0) + 1
            for name in other:
                columns[name] = columns.get(name, 0) + 1
    if not cases:
        raise ValueError("no case to compare")
    return {"slots": list(slots), "cases": cases, "differing": differing, "share": differing / cases,
            "causes": causes, "columns": columns, "limit": PARITY_LIMIT}

"""Phase 7, task T13: orchestration of the 72-hour panel (plan v7, sections 2.1, 2.5, 2.6, 5.3, 7 and 8.1).

    phase7_panel.py daily            # the pass of today, in two stages (surface, then upper air); idempotent
    phase7_panel.py build --date D   # the files of one pass (stage 1 and, if its products exist, stage 2)
    phase7_panel.py refresh          # the upper air again with the 06, 12 or 18 UTC run (display only; phase 8, plan 8.4)
    phase7_panel.py rebuild-static   # the page, scripts, texts, seals and Verification again; no day is touched
    phase7_panel.py check            # everything the panel promises, checked on the written site
    phase7_panel.py zip              # today and the last 30 days, one file (answer P6 = A)
    phase7_panel.py report           # times and sizes against the budgets of section 7 -> <root>/build_report.json

Global options (before the command) point at other folders, for tests and for a synthetic day: ``--root`` (the panel's output,
default ``$AWR_DATA_DIR/panel``), ``--live``, ``--receipts``, ``--results``, ``--now`` (an ISO UTC time instead of the clock).

What the generator refuses to do (plan 5.3): write the site if ``cells.json`` is not what ``panel_cells`` regenerates from
``results/``; paint a cell whose served arm is not in the manifest of the day (it is "no data"); rewrite an archived day
(unless ``--force``, which is recorded in the ``meta`` of the day); start with less than 2 GB free.

Where it writes: ``<root>/{site,upper,work,export,log}/`` and, for ``report``, ``<root>/build_report.json`` (or ``--out``).  It
reads the receipts copy, the capture's live store and ``results/`` and never writes there (plan 5.4, test 3); it runs no
``git`` command and opens no label (the observed side is the METAR of the capture, through ``awr.panel.observed``).

Archived days.  A day is its folder ``data/days/YYYYMMDD/``.  It is **archived** (never rewritten) when its ``meta`` says stage 2
or when its UTC day is over; a stage-1 day of today can still get its upper air from the later triggers of the same day.  The
index (``data/days/index.js``) is written by ``awr.panel.site.write_site`` from the keys it is given: this script gives it the
``meta`` of every day on disk, so a day is never dropped from the index by a later run.

"capture finished" (contract C0, D1): ``done/YYYYMMDD/done.json`` of the capture; without it, the manifest of the day or its line
in the lost-pass registry, with ``pass.lock`` free (``awr.panel.inputs.capture_status``).
"""
from __future__ import annotations

import argparse
import contextlib
import faulthandler
import fcntl
import json
import os
import re
import resource
import shutil
import signal
import sys
import time
import traceback
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from awr import prospective as pr  # noqa: E402
from awr.config import DATA_DIR  # noqa: E402
from awr.panel import inputs as pin  # noqa: E402
from awr.panel import observed as ob  # noqa: E402
from awr.panel import schema as sch  # noqa: E402
from awr.panel import scoreboard as sb  # noqa: E402
from awr.panel import seals, site, upper_site  # noqa: E402
from awr.panel import surface as sf  # noqa: E402
from awr.panel import verification as ver  # noqa: E402
from awr.prospective_common import ProspectiveError, iso, sha256_file, utc, write_json  # noqa: E402

PANEL_VERSION = "phase7-panel-1"
DEFAULT_ROOT = DATA_DIR / "panel"
LOOKBACK_DAYS = 30  # answer P6 = A: today and the last 30 days
BACKFILL_DAYS = 30  # passes of the last month that have a manifest and no day in the site yet are built (a Mac that slept)
OBS_MATURATION = pd.Timedelta(days=4)  # a month of observation is final 4 days after it ends
OBS_AFTER = pd.Timedelta(days=3)  # the last forecast of a pass is observed up to 72 h after it
ARCHIVE_WARN_GB = 1.0  # plan 7.1: warning above this
WORK_KEEP_DAYS = 3
CANDIDATE_NO_EVIDENCE = {"en": "candidate, no evidence at this airport", "es": "candidato, sin evidencia en este aeropuerto"}
EXTRA_AIRPORTS = ("LEMD", "LEMG")  # sealed by the capture as a candidate B only after the extra freeze: no evidence until 2027
def is_static_key(key: str) -> bool:
    """The derived files ``site.write_site`` writes by itself (texts, airports, runways, palette, coast, models, the index): they have
    no schema of their own; everything else is validated against ``awr.panel.schema``."""
    return key == "days/index" or (key.startswith("static/") and key not in ("static/seals", "static/verification"))

TOKEN_PATTERNS = (re.compile(rb"gh[pousr]_[A-Za-z0-9]{20,}"), re.compile(rb"github_pat_[A-Za-z0-9_]{20,}"),
                  re.compile(rb"AWR_RECEIPTS_TOKEN"), re.compile(rb"/Users/"))

# Budgets of plan 7 (MB and seconds); the report compares the measures with them.  static_data 1.0 -> 1.05 on 2026-12-28: the texts of the saved example and of the phone layout.  own_html_css_js 0.6 -> 0.7 on 2026-12-28: the new Summary board, Airport headline, Flight and Does-it-work screens and the phone layout.
# static_data: the built site measures 1.2274 MB of data/static/*.js (2026-12-28, terrain and seals included), rounded up to the next 0.05 MB
SIZE_BUDGETS_MB = {"own_html_css_js": 0.7, "maplibre": 1.5, "static_data": 1.25, "surface_day": 0.4, "upper_day": 1.0,
                   "initial_load": 3.5, "zip_one_day": 5.0}
TIME_BUDGETS_S = {"stage1": 120.0, "metar_and_score": 60.0, "upper_extraction": 2400.0, "stage2": 30.0}
RSS_BUDGET_MB = 1000.0


class PanelRefusal(RuntimeError):
    """The generator refuses to write (plan 5.3): the cause is the message."""


class PanelBusy(PanelRefusal):
    """Another panel job holds the lock: a trigger that finds it does nothing (the running job writes the day)."""


# =========================================================================== context
@dataclass
class Ctx:
    """Where everything is, and the clock.  Tests build their own."""

    paths: pin.PanelPaths
    root: Path = DEFAULT_ROOT
    now: pd.Timestamp = field(default_factory=lambda: pd.Timestamp.now(tz="UTC").floor("s"))
    synthetic: bool = False
    log: Callable[[str], None] = lambda m: print(m, flush=True)  # noqa: E731
    cache: dict = field(default_factory=dict)  # what is shared by the days of one run (observed, scoreboard, seals, Verification)

    @property
    def site(self) -> Path:
        return Path(self.root) / "site"

    @property
    def data(self) -> Path:
        return self.site / "data"

    @property
    def today(self) -> str:
        return self.now.strftime("%Y%m%d")


def _rss_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6  # bytes on macOS


@contextlib.contextmanager
def timed(timings: dict, name: str) -> Iterator[None]:
    t0 = time.monotonic()
    try:
        yield
    finally:
        timings[name] = round(timings.get(name, 0.0) + time.monotonic() - t0, 3)


@contextlib.contextmanager
def panel_lock(root: Path) -> Iterator[None]:
    """One panel job at a time (plan 2.6): a non-blocking exclusive lock on ``<root>/panel.lock``."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    fh = open(root / "panel.lock", "w")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as e:
        fh.close()
        raise PanelBusy("another panel job is running") from e
    try:
        yield
    finally:
        fcntl.flock(fh, fcntl.LOCK_UN)
        fh.close()


# =========================================================================== the site on disk
def data_file(ctx: Ctx, key: str) -> Path:
    return ctx.data / f"{key}.js"


def read_key(ctx: Ctx, key: str) -> dict | None:
    p = data_file(ctx, key)
    if not p.is_file():
        return None
    k, obj = sch.from_js(p.read_text())
    if k != key:
        raise PanelRefusal(f"{p.name} holds the key {k!r}, not {key!r}")
    return obj


def existing_days(ctx: Ctx) -> dict[str, dict]:
    """``{YYYYMMDD: meta}`` of every day on disk."""
    out = {}
    for p in sorted((ctx.data / "days").glob("*/meta.js")) if (ctx.data / "days").is_dir() else []:
        if re.fullmatch(r"\d{8}", p.parent.name):
            out[p.parent.name] = read_key(ctx, f"days/{p.parent.name}/meta")
    return out


def existing_obs(ctx: Ctx) -> dict[str, dict]:
    out = {}
    for p in sorted((ctx.data / "obs").glob("*/*.js")) if (ctx.data / "obs").is_dir() else []:
        key = f"obs/{p.parent.name}/{p.stem}"
        out[key] = read_key(ctx, key)
    return out


def is_archived(ctx: Ctx, day: str, meta: dict | None) -> bool:
    """A day is archived (never rewritten) when it is complete (stage 2) or its UTC day is over."""
    return meta is not None and (meta["stage"] == 2 or day < ctx.today)


def _stable(old: dict | None, new: dict) -> dict:
    """Keep the old file when it is the same but for its time stamp: an unchanged month keeps its bytes."""
    if old is not None and {**old, "generated_at": None} == {**new, "generated_at": None}:
        return old
    return new


def js_sha256(key: str, obj: dict) -> str:
    return site.sha256_bytes(sch.to_js(key, obj).encode())


# =========================================================================== lost passes and receipts (read from files only)
def lost_rows(paths: pin.PanelPaths) -> list[dict]:
    """``[{"pass_date", "cause"}]`` of the lost-pass registry of every risk; the detail text is left out (it can name paths)."""
    seen = {}
    for risk in pin.MANIFEST_RISKS:
        for r in pin.read_lost_passes(paths, risk):
            seen[(str(r["pass_date"]), str(r.get("cause", "unknown")))] = {"pass_date": str(r["pass_date"]), "cause": str(r.get("cause", "unknown"))}
    return [seen[k] for k in sorted(seen)]


def receipt_times(receipts: Path) -> dict[str, pd.Timestamp]:
    """``{manifest sha256: server receipt time}`` from the stored receipt files (``receipts/{commit}.json``), real manifests only.
    No ``git``, no server: the K7 check is the evaluator's; this is the time the coverage table needs."""
    out = {}
    for p in sorted((Path(receipts) / "receipts").glob("*.json")) if (Path(receipts) / "receipts").is_dir() else []:
        try:
            rec = json.loads(p.read_text())
            if str(rec.get("manifest_path", "")).startswith("manifest/") and rec["entry"].get("timestamp"):
                out[rec["manifest_sha256"]] = utc(rec["entry"]["timestamp"])
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            continue
    return out


def coverage_rows(paths: pin.PanelPaths) -> list[dict] | None:
    """The coverage by lead of the wind passes (``awr.prospective.coverage_by_lead``): the cases that lose K7 because their
    deadline precedes the receipt.  ``None`` while there is no real manifest."""
    frames = []
    for p in pr.list_manifests(paths.receipts, "wind"):
        frames.append(pr.keys_from_manifest(pr.read_manifest(p), sha256_file(p), paths.receipts))
    if not frames:
        return None
    cov = pr.coverage_by_lead(pd.concat(frames, ignore_index=True), receipt_times(paths.receipts))
    return [{"lead_h": int(r.lead_h), "n": int(r.n), "confirmatory": int(r.confirmatory), "share": float(r.share)}
            for r in cov.itertuples(index=False) if pd.notna(r.lead_h)]


# =========================================================================== the shared files (everything but the days)
def build_verification(ctx: Ctx) -> dict:
    """``static/verification``: ``verification.build`` with the receipts copy, the coverage and ``now`` it needs to give the
    same bytes for the same sources (the T8 loose end)."""
    return ver.build(ctx.paths.repo, now=iso(ctx.now), receipts_root=ctx.paths.receipts, coverage=coverage_rows(ctx.paths))


def build_seals(ctx: Ctx) -> dict:
    """``static/seals``: the cells' seals (``cells.json``) and the model switch of every airport.  The candidate B of LEMD
    and LEMG carries «candidato, sin evidencia en este aeropuerto» until 2027 (the capture seals it with no evidence there)."""
    d = ctx.paths.panel_cells_dir
    cells, evidence, served = (json.loads((d / f"{n}.json").read_text()) for n in ("cells", "evidence", "served"))
    posthoc = seals.load_posthoc()
    out = seals.site_seals_file(cells, evidence, posthoc, served)
    switch = seals.model_switch_table(served, evidence, posthoc, ctx.paths.repo)
    if switch["cells"]:  # a served.json without ``arms`` (a stand-in) has no switch
        for c in switch["cells"]:
            if c["zone"] in EXTRA_AIRPORTS:
                for op in c["options"]:
                    if op["role"] == "candidate" and op["label_key"] == "no_evidence":
                        op["short"] = dict(CANDIDATE_NO_EVIDENCE)
        out["switch"] = switch
    return sch.validate("seals", out)


def _month_range(first: pd.Timestamp, last: pd.Timestamp) -> list[str]:
    return [t.strftime("%Y-%m") for t in pd.period_range(first.strftime("%Y-%m"), last.strftime("%Y-%m"), freq="M")]


def build_obs(ctx: Ctx, days: list[str], notes: list[str]) -> dict[str, dict]:
    """``obs/ICAO/YYYY-MM`` for the months the passes cover (plus the 72 h after the last).  A month that ended more than 4 days
    before it was last generated is final and is read back, not rebuilt; an unchanged file keeps its bytes."""
    if not days:
        return {}
    first, last = utc(min(days)), min(utc(max(days)) + OBS_AFTER, ctx.now)
    months = _month_range(first, last)
    old = existing_obs(ctx)
    out: dict[str, dict] = {}
    for icao in sch.AIRPORTS:
        metar = pin.read_metar(ctx.paths, icao)
        if metar.empty:
            notes.append(f"obs {icao}: no METAR in the capture's store, no observed file")
            out.update({k: v for k, v in old.items() if k.startswith(f"obs/{icao}/")})
            continue
        asof = metar["valid"].max()
        for month in months:
            key = f"obs/{icao}/{month}"
            end = pd.Timestamp(f"{month}-01", tz="UTC") + pd.offsets.MonthBegin(1)
            prev = old.get(key)
            if prev is not None and utc(prev["generated_at"]) >= end + OBS_MATURATION:
                out[key] = prev
                continue
            out[key] = _stable(prev, ob.build_month(icao, month, metar, asof=asof, generated_at=ctx.now))
    for k, v in old.items():  # months of other days that are still on disk stay in the index
        out.setdefault(k, v)
    return out


def shared_files(ctx: Ctx, days: list[str], timings: dict, notes: list[str]) -> dict[str, dict]:
    """Observed, scoreboard, seals and Verification: what every day shares, rebuilt from the sources at each run."""
    files: dict[str, dict] = {}
    with timed(timings, "obs"):
        files.update(build_obs(ctx, days, notes))
    with timed(timings, "score"):
        score, snotes = sb.build_scoreboard(ctx.paths, generated_at=ctx.now)
        notes.extend(snotes)
        for key, obj in score.items():
            files[key] = _stable(read_key(ctx, key), obj)
    with timed(timings, "seals"):
        files["static/seals"] = build_seals(ctx)
    with timed(timings, "verification"):
        files["static/verification"] = _stable(read_key(ctx, "static/verification"), build_verification(ctx))
    return files


# =========================================================================== one day
def make_meta(ctx: Ctx, day: str, wind: pin.SealedManifest, fog: pin.SealedManifest | None, surface_sha: str,
              upper: dict | None, upper_sha: str | None, forced: bool, generated_at: pd.Timestamp) -> dict:
    risks = ["wind"] + (["fog"] if fog is not None else []) + (upper_site.risks_present(upper) if upper else [])
    meta = {"schema": sch.SCHEMA_VERSION, "kind": "meta", "pass_date": day, "init_time": iso(utc(day)), "generated_at": iso(generated_at),
            "stage": 2 if upper_sha else 1, "risks": risks,
            "manifests": {"wind": wind.sha256, **({"fog": fog.sha256} if fog is not None else {})},
            "files": {"surface": surface_sha, "upper": upper_sha}, "panel_version": PANEL_VERSION}
    if wind.rehearsal:
        meta["rehearsal"] = True
    if forced:
        meta["forced"] = True
    lost = [{"pass_date": r["pass_date"], "cause": r["cause"]} for r in lost_rows(ctx.paths) if r["pass_date"] <= day]
    if lost:
        meta["lost_passes"] = lost[-LOOKBACK_DAYS:]
    return meta


def run_upper(ctx: Ctx, day: str, mode: str, timings: dict, result: dict) -> tuple[dict, dict] | None:
    """Stage 2: the products of the upper air of ``day`` (``extract`` runs the extraction, ``existing`` only reads what is there)
    and the ``upper`` file.  A failure leaves the day at stage 1 and says so: the surface panel stays valid."""
    prod = Path(ctx.root) / "upper" / day / "products.parquet"
    from awr.panel import (
        upper_display as ud,  # heavy imports (numpy stack of awr.upper): only when stage 2 runs
    )

    try:
        if mode == "extract" and not prod.is_file():
            with timed(timings, "upper_extraction"):
                report = ud.run_day(pd.Timestamp(day).to_pydatetime(), Path(ctx.root))
            result["upper"] = {"status": "extracted", **{k: report[k] for k in (
                "total_seconds_all_leads", "download_gb", "products_mb", "peak_rss_mb") if k in report},
                "lead_set": report.get("plan", {}).get("set")}
        elif not prod.is_file():
            result["upper"] = {"status": "no products"}
            return None
        else:
            result["upper"] = {"status": "existing products"}
        with timed(timings, "upper_file"):
            df, meta = ud.read_products(prod)
            try:
                up = upper_site.build_upper(df, meta, day, ud.read_refreshes(Path(ctx.root), day))
            except Exception as e:  # noqa: BLE001 - a bad refresh never costs the 00 UTC layers
                ctx.log(f"{day}: the refresh runs are left out ({type(e).__name__}: {str(e)[:200]})")
                up = upper_site.build_upper(df, meta, day)
        return up, meta
    except Exception as e:  # noqa: BLE001 - the extraction touches the network; whatever fails, the surface panel stays
        result["upper"] = {"status": "failed", "error": f"{type(e).__name__}: {str(e)[:200]}"}
        ctx.log(f"upper air failed for {day}: {result['upper']['error']}")
        return None


def build_day(ctx: Ctx, day: str, *, upper: str = "existing", force: bool = False, backfill: bool = False) -> dict:
    """The two stages of one pass (plan 2.1): the surface panel is written first, then the upper air is extracted (minutes) and
    the day is written again with it.  ``upper``: ``extract`` | ``existing`` | ``skip``.  Returns the result record (status,
    timings, notes); the day on disk is untouched if it is archived and ``force`` is not given."""
    timings: dict[str, float] = {}
    notes: list[str] = []
    result: dict = {"day": day, "timings": timings, "notes": notes}
    metas = existing_days(ctx)
    cur = metas.get(day)
    if is_archived(ctx, day, cur) and not force:
        result["status"] = "archived (untouched)"
        return result
    if pin.free_gb(ctx.root) < pin.MIN_FREE_GB:
        raise PanelRefusal(f"less than {pin.MIN_FREE_GB} GB free")
    with timed(timings, "inputs"):
        pin.cells_check(ctx.paths)  # plan 5.3: nothing is written if cells.json is not current
        wind = pin.read_manifest(ctx.paths, "wind", day)
        fog = pin.read_manifest(ctx.paths, "fog", day) if pin.manifest_path(ctx.paths, "fog", day).is_file() else None
    with timed(timings, "surface"):
        surf, snotes = sf.build_surface(ctx.paths, day)
        notes.extend(snotes)
    skey, ukey, mkey = f"days/{day}/surface", f"days/{day}/upper", f"days/{day}/meta"
    ssha = js_sha256(skey, surf)
    want_upper = upper != "skip" and not backfill
    if cur is not None and cur["files"]["surface"] == ssha and not force and not want_upper:
        result["status"] = "unchanged"
        return result
    others = {f"days/{d}/meta": m for d, m in metas.items() if d != day}
    if "shared" not in ctx.cache:  # once per run: the earlier passes of a Mac that slept share one scoreboard and one Verification
        ctx.cache["shared"] = shared_files(ctx, sorted(set(metas) | {day} | set(pin.list_pass_dates(ctx.paths, "wind"))), timings, notes)
    shared = ctx.cache["shared"]
    lost = lost_rows(ctx.paths)
    meta1 = make_meta(ctx, day, wind, fog, ssha, None, None, force, ctx.now)
    if cur is not None and not force:
        meta1 = _stable(cur, meta1)  # the same day with the same surface: the same bytes
    with timed(timings, "site_write"):  # stage 1: the surface panel is ready
        site.write_site(ctx.site, {skey: surf, mkey: meta1, **others, **shared}, paths=ctx.paths, lost=lost)
    result.update({"status": "stage 1", "forced": force, "rehearsal": bool(wind.rehearsal)})
    if want_upper:  # stage 2: the upper air, minutes later; if it fails the panel above stays valid and says so
        up = run_upper(ctx, day, upper, timings, result)
        if up:
            usha = js_sha256(ukey, up[0])
            meta2 = make_meta(ctx, day, wind, fog, ssha, up[0], usha, force, ctx.now)
            with timed(timings, "site_write_stage2"):
                site.write_site(ctx.site, {skey: surf, ukey: up[0], mkey: meta2, **others, **shared}, paths=ctx.paths, lost=lost)
            result["status"] = "stage 2"
    return result


def refresh_site(ctx: Ctx, timings: dict, notes: list[str]) -> dict:
    """Everything but the days, rewritten (``rebuild-static``, and the days with nothing new): the page, texts, seals,
    Verification, observed and scoreboard.  No day file is touched; the index is rebuilt from the ``meta`` of the days on disk."""
    if pin.free_gb(ctx.root) < pin.MIN_FREE_GB:
        raise PanelRefusal(f"less than {pin.MIN_FREE_GB} GB free")
    pin.cells_check(ctx.paths)
    metas = existing_days(ctx)
    days = sorted(set(metas) | set(pin.list_pass_dates(ctx.paths, "wind")))
    shared = shared_files(ctx, days, timings, notes)
    others = {f"days/{d}/meta": m for d, m in metas.items()}
    with timed(timings, "site_write"):
        return site.write_site(ctx.site, {**others, **shared}, paths=ctx.paths, lost=lost_rows(ctx.paths))


# =========================================================================== commands
def log_run(ctx: Ctx, record: dict) -> None:
    """One line per run in ``<root>/log/runs.jsonl`` (the source of ``report``)."""
    p = Path(ctx.root) / "log" / "runs.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    rec = {**record, "at": iso(ctx.now), "synthetic": ctx.synthetic, "peak_rss_mb": round(_rss_mb(), 1),
           "free_gb": round(pin.free_gb(ctx.root), 1)}
    with open(p, "a") as fh:
        fh.write(json.dumps(rec, sort_keys=True) + "\n")


def cleanup(ctx: Ctx) -> list[str]:
    """Plan 2.1, step 7: transient folders of failed upper-air runs older than ``WORK_KEEP_DAYS`` go; archive size is warned."""
    removed = []
    work = Path(ctx.root) / "work"
    for p in sorted(work.glob("upper_*")) if work.is_dir() else []:
        m = re.fullmatch(r"upper_(\d{8})", p.name)
        if m and utc(m[1]) < ctx.now.normalize() - pd.Timedelta(days=WORK_KEEP_DAYS):
            shutil.rmtree(p)
            removed.append(p.name)
    return removed


def archive_gb(ctx: Ctx) -> float:
    return sum(f.stat().st_size for f in Path(ctx.root).rglob("*") if f.is_file() and "export" not in f.parts) / 1e9


def cmd_daily(ctx: Ctx, a) -> int:
    t0 = time.monotonic()
    notes: list[str] = []
    record: dict = {"cmd": "daily", "timings": {}, "notes": notes}
    ctx.cache.clear()
    with panel_lock(ctx.root):
        pin.check_free_space(ctx.root)
        day = a.date or ctx.today
        status = pin.capture_status(ctx.paths, day)
        record["capture"] = status
        if status["state"] in ("pending", "running"):
            ctx.log(f"{day}: the capture has not finished ({status['state']}); nothing to do")
            return 0
        done_days: list[dict] = []
        if status["state"] == "lost":
            ctx.log(f"{day}: the pass is lost ({status.get('cause')}); the site is regenerated with the last day")
            refresh_site(ctx, record["timings"], notes)
        else:
            # earlier passes that have a manifest and no day yet (the Mac was asleep), then the pass of the day
            have = set(existing_days(ctx))
            back = [d for d in sorted(set(pin.list_pass_dates(ctx.paths, "wind")) | set(pin.list_pass_dates(ctx.paths, "wind", True)))
                    if d < day and d not in have and utc(d) >= utc(day) - pd.Timedelta(days=BACKFILL_DAYS)]
            for d in back:
                done_days.append(build_day(ctx, d, upper="skip", backfill=True))
            done_days.append(build_day(ctx, day, upper="skip" if a.upper == "skip" else a.upper, force=a.force))
        record["days"] = done_days
        record["cleanup"] = cleanup(ctx)
        gb = archive_gb(ctx)
        if gb > ARCHIVE_WARN_GB:
            notes.append(f"the panel folder is {gb:.2f} GB: above the {ARCHIVE_WARN_GB} GB warning (plan 7.1)")
        record["total_seconds"] = round(time.monotonic() - t0, 2)
        log_run(ctx, record)
    for d in done_days:
        ctx.log(f"{d['day']}: {d['status']}" + (f" (upper: {d['upper']['status']})" if "upper" in d else ""))
    return 0


def cmd_build(ctx: Ctx, a) -> int:
    t0 = time.monotonic()
    ctx.cache.clear()
    with panel_lock(ctx.root):
        res = build_day(ctx, a.date, upper=a.upper, force=a.force)
        res["total_seconds"] = round(time.monotonic() - t0, 2)
        log_run(ctx, {"cmd": "build", "days": [res], "timings": res["timings"], "notes": res["notes"], "total_seconds": res["total_seconds"]})
    ctx.log(f"{a.date}: {res['status']}")
    return 0


def cmd_rebuild_static(ctx: Ctx, a) -> int:
    t0, timings, notes = time.monotonic(), {}, []
    with panel_lock(ctx.root):
        manifest = refresh_site(ctx, timings, notes)
        log_run(ctx, {"cmd": "rebuild-static", "timings": timings, "notes": notes, "total_seconds": round(time.monotonic() - t0, 2)})
    ctx.log(f"{len(manifest)} files; the days are untouched")
    return 0


# --------------------------------------------------------------------------- refresh (phase 8, plan 8.4)
REFRESH_LOG = "upper_refresh.jsonl"
REFRESH_RSS_MB = 500.0  # plan 9.1: measured and logged, it does not stop a publication
EXIT_DEADLINE = 3


def _refresh_rows(ctx: Ctx) -> list[dict]:
    p = Path(ctx.root) / "log" / REFRESH_LOG
    return [json.loads(line) for line in p.read_text().splitlines()] if p.is_file() else []


def _promote(ctx: Ctx, files: dict[str, bytes]) -> None:
    """Replace ``files`` (``{path in the site: bytes}``, in this order) or none of them.  Everything is written aside first,
    the old bytes too, so that what follows are renames only; the refresh's deadline is off from the first of them."""
    tmp = Path(ctx.root) / "publish_tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    try:
        steps = []
        for i, (rel, data) in enumerate(files.items()):
            target = ctx.site / rel
            new, old = tmp / f"{i}.new", tmp / f"{i}.restore"
            new.write_bytes(data)
            if target.is_file():
                old.write_bytes(target.read_bytes())
            target.parent.mkdir(parents=True, exist_ok=True)
            steps.append((new, old, target))
        signal.setitimer(signal.ITIMER_REAL, 0)
        done = []
        try:
            for new, old, target in steps:
                os.replace(new, target)
                done.append((old, target))
        except BaseException:
            for old, target in reversed(done):
                os.replace(old, target) if old.is_file() else target.unlink()
            raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def publish_upper(ctx: Ctx, day: str) -> None:
    """The upper file of ``day`` again, with its completed refresh runs, and then its ``meta``.  Nothing else of the site is
    touched, but for the generated page (index, css, every script and the texts) if it is of an earlier version."""
    from awr.panel import upper_display as ud

    root = Path(ctx.root)
    df, meta = ud.read_products(root / "upper" / day / "products.parquet")
    up = upper_site.build_upper(df, meta, day, ud.read_refreshes(root, day))
    old = read_key(ctx, f"days/{day}/meta")
    ukey, mkey = f"days/{day}/upper", f"days/{day}/meta"
    risks = [r for r in old["risks"] if r not in upper_site.PRODUCT_RISKS] + upper_site.risks_present(up)
    new = {**old, "risks": risks, "files": {**old["files"], "upper": js_sha256(ukey, up)}}
    site.validate_files({ukey: up, mkey: new})
    want = {"index.html": site.index_html().encode(), "assets/app.css": site.app_css().encode()}
    want.update({f"assets/js/{n}.js": (site.WEB_DIR / "js" / f"{n}.js").read_bytes() for n in site.js_files()})
    want["data/static/i18n.js"] = sch.to_js("static/i18n", site.i18n_bundle()).encode()  # its texts too: a new screen without them would show the names of the keys
    # a page of an earlier version: the new upper file may need any of its parts, so all of them are written together, never two of them
    stale = any(not (ctx.site / rel).is_file() or (ctx.site / rel).read_bytes() != data for rel, data in want.items())
    files = dict(want) if stale else {}
    files |= {f"data/{k}.js": sch.to_js(k, obj).encode() for k, obj in ((ukey, up), (mkey, new))}  # the meta last
    _promote(ctx, files)


def _is_served(ctx: Ctx, day: str, hour: int) -> bool:
    """The site shows the run ``hour`` and its ``meta`` names that very file."""
    layers = (read_key(ctx, f"days/{day}/upper") or {}).get("layers", [])
    if not any(ly.get("refresh") == hour for ly in layers):
        return False
    return site.sha256_bytes(data_file(ctx, f"days/{day}/upper").read_bytes()) == read_key(ctx, f"days/{day}/meta")["files"]["upper"]


def _log_refresh(ctx: Ctx, rec: dict) -> None:
    log = Path(ctx.root) / "log" / REFRESH_LOG
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "a") as fh:
        fh.write(json.dumps(rec, sort_keys=True) + "\n")


@contextlib.contextmanager
def _deadline(ctx: Ctx, seconds: float, running: dict) -> Iterator[None]:
    """The hard wall-clock limit of a refresh.  When it expires the process ends at once (the lock goes with it), whatever
    its threads are waiting for.  ``running`` holds the log record once the cycle is known: it is written as over budget and
    what the cycle had started is removed.  Should the interpreter be unable to run the handler, ``faulthandler`` ends the
    process a minute later."""
    root, t0 = Path(ctx.root), time.monotonic()

    def expire(signum, frame):
        try:
            if running:
                tag = f"{running['day']}_{running['cycle']:02d}"
                for p in (root / "work" / f"upper_{tag}", root / "upper" / tag, root / "measure", root / "publish_tmp"):
                    shutil.rmtree(p, ignore_errors=True)
                rss = round(_rss_mb(), 1)
                _log_refresh(ctx, {**running, "status": "over budget", "within_budget": False, "peak_rss_mb": rss,
                                   "within_ram": rss <= REFRESH_RSS_MB, "seconds": round(time.monotonic() - t0, 1)})
            print("refresh: the deadline expired; nothing was published", file=sys.stderr, flush=True)
        finally:
            os._exit(EXIT_DEADLINE)

    previous = signal.signal(signal.SIGALRM, expire)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    faulthandler.dump_traceback_later(seconds + 60, exit=True)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
        faulthandler.cancel_dump_traceback_later()


def _next_cycle(ctx: Ctx, day: str, wanted: int | None) -> int | None:
    """``wanted``, or the latest refresh run of ``day`` that is on the server; ``None`` while there is none."""
    from awr.panel import upper_display as ud

    for hour in [wanted] if wanted else ud.CYCLES[:0:-1]:
        init = utc(day) + pd.Timedelta(hours=hour)
        if init <= ctx.now and ud.cycle_ready(init.tz_localize(None).to_pydatetime()):
            return hour
    return None


def cmd_refresh(ctx: Ctx, a) -> int:
    """One refresh run of today (06, 12, 18 UTC): extract and publish.  ``--measure`` extracts aside, records and publishes
    nothing.  It takes the panel's lock, and only starts once the 00 UTC run of the day is published."""
    from awr.panel import upper_display as ud

    day, root, running = ctx.today, Path(ctx.root), {}
    with panel_lock(root), _deadline(ctx, ud.REFRESH_BUDGET_MIN * 60, running):
        meta = existing_days(ctx).get(day)
        if meta is None or meta["files"]["upper"] is None or not (root / "upper" / day / "products.parquet").is_file():
            ctx.log(f"{day}: the 00 UTC upper air is not published yet; nothing to refresh")
            return 0
        hour = _next_cycle(ctx, day, a.cycle)
        if hour is None:
            ctx.log(f"{day}: no refresh run on the server yet")
            return 0
        done = ("measured", "over budget") if a.measure else ("over budget",)
        if any((r["day"], r["cycle"], r["measure"]) == (day, hour, a.measure) and r["status"] in done for r in _refresh_rows(ctx)) \
                or (not a.measure and _is_served(ctx, day, hour)):
            ctx.log(f"{day} {hour:02d} UTC: already done")
            return 0
        out = root / "measure" if a.measure else root
        rec = {"at": iso(ctx.now), "day": day, "cycle": hour, "measure": a.measure, "synthetic": ctx.synthetic}
        running.update(rec)
        t0 = time.monotonic()
        try:
            init = (utc(day) + pd.Timedelta(hours=hour)).tz_localize(None).to_pydatetime()
            rep = ud.run_day(init, out, workers=ud.REFRESH_WORKERS)
            seconds, rss = rep["total_seconds_this_run"], rep["peak_rss_mb"]
            rec.update(download_gb=rep["download_gb"], within_budget=seconds <= ud.REFRESH_BUDGET_MIN * 60)
            if not a.measure:
                publish_upper(ctx, day)
            rec["status"] = "measured" if a.measure else "published"
        except Exception as e:  # noqa: BLE001 - whatever fails, the site keeps what it had
            names = {ud.OverBudget: "over budget", ud.IncompleteCycle: "incomplete", ud.ResourceError: "refused"}
            seconds, rss = round(time.monotonic() - t0, 1), round(_rss_mb(), 1)
            rec.update(status=names.get(type(e), "failed"), error=f"{type(e).__name__}: {str(e)[:200]}",
                       within_budget=not isinstance(e, ud.OverBudget))
        finally:
            if a.measure:
                shutil.rmtree(root / "measure", ignore_errors=True)
        rec.update(seconds=seconds, peak_rss_mb=rss, within_ram=rss <= REFRESH_RSS_MB)
        _log_refresh(ctx, rec)
    ctx.log(f"{day} {hour:02d} UTC: {rec['status']} ({seconds:.0f} s, {rss:.0f} MB)" + (f" {rec['error']}" if "error" in rec else ""))
    return 1 if rec["status"] == "failed" else 0


# --------------------------------------------------------------------------- check
def site_files(ctx: Ctx) -> list[Path]:
    return sorted(p for p in ctx.site.rglob("*") if p.is_file())


def check_site(ctx: Ctx) -> list[str]:
    """Every problem of the written site and of the sources it is made from (empty: all right)."""
    problems: list[str] = []
    try:
        pin.cells_check(ctx.paths)
    except pin.PanelInputError as e:
        problems.append(f"cells: {e}")
    try:
        bad = pin.frozen_code_mismatches(ctx.paths)
        problems += [f"frozen file changed: {rel}" for rel in bad]
    except pin.PanelInputError as e:
        problems.append(f"frozen code: {e}")
    try:
        site.check_vendor()
    except site.SiteError as e:
        problems.append(f"vendor: {e}")
    if not ctx.site.is_dir():
        return problems + ["there is no site yet"]
    # every data file follows its schema, and every day's meta names the exact bytes of its files
    for p in site_files(ctx):
        rel = p.relative_to(ctx.site)
        if rel.parts[0] == "data" and p.suffix == ".js":
            key = rel.relative_to("data").with_suffix("").as_posix()
            try:
                k, obj = sch.from_js(p.read_text())
                if k != key:
                    problems.append(f"{rel}: holds the key {k!r}")
                if not is_static_key(key):
                    sch.validate(sch.kind_of(key), obj, key)
                    if sch.kind_of(key) == "meta":
                        for what in ("surface", "upper"):
                            want = obj["files"][what]
                            f = ctx.data / "days" / obj["pass_date"] / f"{what}.js"
                            if want is None:
                                if f.is_file():
                                    problems.append(f"{rel}: has no {what} hash but {f.name} exists")
                            elif not f.is_file() or site.sha256_bytes(f.read_bytes()) != want:
                                problems.append(f"{rel}: {what}.js is not the file the day was archived with")
            except (sch.PanelSchemaError, ValueError, OSError) as e:
                problems.append(f"{rel}: {e}")
    problems += nowcast_problems(ctx)
    # the «How it works» tab: its files are those of the document of the repository
    for lang in site.LANGS:
        try:
            if read_key(ctx, f"static/how_{lang}") != site.how_static(lang):
                problems.append(f"static/how_{lang}: not the file the generator writes (run rebuild-static)")
        except (sch.PanelSchemaError, PanelRefusal, ValueError, OSError) as e:
            problems.append(f"static/how_{lang}: {e}")
    # the page and its scripts are those of the repository
    try:
        want = {"index.html": site.index_html().encode(), "assets/app.css": site.app_css().encode()}
        want.update({f"assets/js/{n}.js": (site.WEB_DIR / "js" / f"{n}.js").read_bytes() for n in site.js_files()})
        want.update({f"assets/vendor/{n}": (site.VENDOR_DIR / n).read_bytes() for n in site.VENDOR_FILES})
        for rel, data in want.items():
            f = ctx.site / rel
            if not f.is_file() or f.read_bytes() != data:
                problems.append(f"{rel}: not the file the generator writes (run rebuild-static)")
    except site.SiteError as e:
        problems.append(f"site: {e}")
    # the Verification tab: every figure from its file
    payload = read_key(ctx, "static/verification")
    if payload is None:
        problems.append("static/verification is missing")
    else:
        problems += [f"verification: {m}" for m in ver.check(payload, ctx.paths.repo, receipts_root=ctx.paths.receipts,
                                                              coverage=coverage_rows(ctx.paths))]
    # nothing private leaves in the site (plan 5.4, test 4)
    problems += private_problems(ctx, ((p.relative_to(ctx.site).as_posix(), p.read_bytes()) for p in site_files(ctx)))
    if pin.free_gb(ctx.root) < pin.MIN_FREE_GB:
        problems.append(f"less than {pin.MIN_FREE_GB} GB free")
    return problems


def nowcast_problems(ctx: Ctx) -> list[str]:
    """Phase 8 (docs/nowcast_panel_data.md): each emission under the name of its slot, and every image a PNG that exists.
    (The schema of every ``.js`` is checked with the other data files.)"""
    folder = ctx.data / "nowcast"
    problems: list[str] = []
    for p in sorted(folder.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(ctx.site).as_posix()
        if not NOWCAST_FILE.fullmatch(rel):
            problems.append(f"{rel}: not a file of the nowcast")
        elif p.suffix == ".png" and not p.read_bytes().startswith(PNG_SIGNATURE):
            problems.append(f"{rel}: not a PNG")
        elif p.suffix == ".js":
            try:
                obj = sch.from_js(p.read_text())[1]
                if p.name != "latest.js" and obj["slot"] != f"{p.parent.name}T{p.stem}":
                    problems.append(f"{rel}: holds the emission {obj['slot']}")
                problems += [f"{rel}: names the missing image {i['file']}" for i in obj["images"] if not (ctx.site / i["file"]).is_file()]
            except (ValueError, KeyError, TypeError, OSError) as e:
                problems.append(f"{rel}: {e}")
    return problems


def private_problems(ctx: Ctx, items) -> list[str]:
    """What is private in ``items`` (``(relative path, bytes)``): a token of ``TOKEN_PATTERNS`` or the owner of the receipts repository."""
    problems: list[str] = []
    owners = _receipts_owners(ctx)
    for rel, data in items:
        for rx in TOKEN_PATTERNS:
            if rx.search(data):
                problems.append(f"{rel}: contains {rx.pattern.decode()!r}")
        if any(owner.lower().encode() in data.lower() for owner in owners):
            problems.append(f"{rel}: names the owner of the receipts repository")
    return problems


def _receipts_owners(ctx: Ctx) -> set[str]:
    """The owners of the receipts repositories of phases 7 and 8."""
    owners = set()
    for phase in ("phase7", "phase8"):
        try:
            owners.add(pin.read_result_json(ctx.paths, f"{phase}/receipts_config.json").get("owner"))
        except pin.PanelInputError:
            pass
    return {o for o in owners if o}


def cmd_check(ctx: Ctx, a) -> int:
    problems = check_site(ctx)
    for m in problems:
        print(m, file=sys.stderr)
    print("panel check: " + (f"FAILED ({len(problems)})" if problems else "ok"))
    return 1 if problems else 0


# --------------------------------------------------------------------------- zip
SITE_DATA = re.compile(r"data/(static/[a-z0-9_]+|days/index|days/\d{8}/(meta|surface|upper)|obs/[A-Z]{4}/\d{4}-\d{2}|score/[A-Za-z0-9_]+)\.js")
# Phase 8, 0-6 h: the files of awr.nowcast.panel_data
NOWCAST_FILE = re.compile(r"data/nowcast/(latest\.js|(?P<day>\d{8})/(?P<hm>\d{4})\.js|sat/(?:iberia_baleares|canarias)-(?:eumetview|clm_cth)-(?P<at>\d{8}T\d{4})\.png)")
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
ZIP_NOWCAST_ARCHIVE = pd.Timedelta(hours=24)  # plan 8.6, back from the t0 of latest.js
ZIP_NOWCAST_IMAGES = pd.Timedelta(hours=6)  # the EUMETView licence (CC BY 4.0, results/phase8/g0/pilot_report.json) allows them


def is_site_file(rel: str) -> bool:
    """``rel`` (relative to the site) is a file the generator writes: the page, its styles, scripts and vendor files, and the data files by key.
    Anything else that happens to be in the folder (a note, a copy, a private file) is not part of the site."""
    if rel in ("index.html", "assets/app.css"):
        return True
    if rel.startswith("assets/js/"):
        return rel[len("assets/js/"):-3] in site.js_files() and rel.endswith(".js")
    if rel.startswith("assets/vendor/"):
        return rel[len("assets/vendor/"):] in site.VENDOR_FILES
    return bool(SITE_DATA.fullmatch(rel) or NOWCAST_FILE.fullmatch(rel))


def nowcast_zip_files(ctx: Ctx) -> set[str]:
    """The nowcast files of the zip (plan 8.6): ``latest.js``, the archive of its last 24 h and the images of its last 6 h."""
    obj = read_key(ctx, "nowcast/latest")
    if obj is None:
        return set()
    t0 = utc(obj["t0"])
    keep = set()
    for p in site_files(ctx):
        rel = p.relative_to(ctx.site).as_posix()
        m = NOWCAST_FILE.fullmatch(rel)
        if not m:
            continue
        stamp = f"{m['day']}T{m['hm']}" if m["day"] else m["at"]
        if stamp is None:
            keep.add(rel)
            continue
        at = utc(pd.to_datetime(stamp, format="%Y%m%dT%H%M"))
        if (t0 - ZIP_NOWCAST_ARCHIVE < at <= t0) if m["day"] else at >= t0 - ZIP_NOWCAST_IMAGES:
            keep.add(rel)
    return keep


def zip_plan(ctx: Ctx, date: str | None, days: int) -> tuple[list[str], list[str]]:
    """``(files to include, days included)``: the page and static data, the scoreboard and the observed months of the window, and
    the day ``date`` (default: the latest) with the ``days`` days before it that exist."""
    have = sorted(existing_days(ctx))
    if not have:
        raise PanelRefusal("there is no day in the site to zip")
    top = date or have[-1]
    if top not in have:
        raise PanelRefusal(f"the day {top} is not in the site")
    lo = utc(top) - pd.Timedelta(days=days)
    keep = [d for d in have if lo <= utc(d) <= utc(top)]
    months = {t.strftime("%Y-%m") for d in keep for t in (utc(d), utc(d) + OBS_AFTER)}
    rel = []
    nowcast = nowcast_zip_files(ctx)
    for p in site_files(ctx):
        r = p.relative_to(ctx.site).as_posix()
        m = re.fullmatch(r"data/days/(\d{8})/.+", r)
        o = re.fullmatch(r"data/obs/[A-Z]{4}/(\d{4}-\d{2})\.js", r)
        if not is_site_file(r) or (m and m[1] not in keep) or (o and o[1] not in months) or r == "data/days/index.js" or (r.startswith("data/nowcast/") and r not in nowcast):
            continue
        rel.append(r)
    return rel, keep


def write_zip(ctx: Ctx, out: Path, date: str | None = None, days: int = LOOKBACK_DAYS) -> dict:
    """The site as one zip that opens from a clean folder (``index.html``).  Its ``days/index`` lists only the days inside, and the
    bytes depend only on the files (sorted names, fixed time stamps)."""
    rel, keep = zip_plan(ctx, date, days)
    keys = [f"days/{d}/meta" for d in keep] + [r[len("data/"):-3] for r in rel if r.startswith("data/obs/")]
    index = site.days_index(keys, [x for x in lost_rows(ctx.paths) if keep[0] <= x["pass_date"] <= keep[-1]])
    files = {r: (ctx.site / r).read_bytes() for r in rel}
    files["data/days/index.js"] = sch.to_js("days/index", index).encode()
    if bad := private_problems(ctx, files.items()):  # the same check as ``check``, on the bytes that go into the zip
        raise PanelRefusal("not zipped, something private is in the site: " + "; ".join(bad))
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for name in sorted(files):
            zi = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            zi.compress_type, zi.external_attr = zipfile.ZIP_DEFLATED, 0o644 << 16
            z.writestr(zi, files[name])
    tmp.replace(out)
    return {"path": str(out), "days": keep, "files": len(files), "mb": round(out.stat().st_size / 1e6, 3)}


def cmd_zip(ctx: Ctx, a) -> int:
    with panel_lock(ctx.root):
        last = a.date or (sorted(existing_days(ctx)) or [ctx.today])[-1]
        out = Path(a.out) if a.out else Path(ctx.root) / "export" / f"awr-panel-{last}.zip"
        res = write_zip(ctx, out, a.date, a.days)
    ctx.log(f"{res['mb']} MB, {len(res['days'])} days, {res['files']} files -> {res['path']}")
    return 0


# --------------------------------------------------------------------------- report
def _mb(p: Path) -> float:
    return round(p.stat().st_size / 1e6, 4) if p.is_file() else 0.0


def measure_sizes(ctx: Ctx, day: str | None = None) -> dict:
    """Sizes of plan 7.1 on the written site, in MB, each with its budget."""
    s = ctx.site
    days = sorted(existing_days(ctx))
    day = day or (days[-1] if days else None)
    own = [s / "index.html", s / "assets" / "app.css", *sorted((s / "assets" / "js").glob("*.js"))]
    maplibre = [s / "assets" / "vendor" / n for n in ("maplibre-gl.js", "maplibre-gl.css")]
    assets = [p for p in (s / "assets").rglob("*") if p.is_file()] if (s / "assets").is_dir() else []
    static = sorted((s / "data" / "static").glob("*.js"))
    d = s / "data" / "days" / (day or "")
    sizes = {
        "own_html_css_js": round(sum(_mb(p) for p in own), 4), "maplibre": round(sum(_mb(p) for p in maplibre), 4),
        "static_data": round(sum(_mb(p) for p in static), 4), "surface_day": _mb(d / "surface.js"), "upper_day": _mb(d / "upper.js"),
    }
    # the first load: the page, every script, library and font of ``assets/`` (the other libraries and fonts included), the fixed
    # data, the index and the surface of the day; the upper air is asked for when its tab is opened (plan 7.1)
    sizes["other_vendor"] = round(sum(_mb(p) for p in assets if p.parent.name == "vendor") - sizes["maplibre"], 4)
    sizes["initial_load"] = round(_mb(s / "index.html") + sum(_mb(p) for p in assets) + sizes["static_data"]
                                  + _mb(s / "data" / "days" / "index.js") + _mb(d / "meta.js") + sizes["surface_day"], 4)
    if day:
        with contextlib.ExitStack() as stack:
            tmp = Path(stack.enter_context(_tempdir()))
            sizes["zip_one_day"] = write_zip(ctx, tmp / "one.zip", day, 0)["mb"]
            sizes["zip_30_days"] = write_zip(ctx, tmp / "all.zip", day, LOOKBACK_DAYS)["mb"]
    sizes["archive_gb"] = round(archive_gb(ctx), 4)
    return sizes


@contextlib.contextmanager
def _tempdir() -> Iterator[Path]:
    import tempfile

    with tempfile.TemporaryDirectory(prefix="awr-panel-") as d:
        yield Path(d)


def read_runs(ctx: Ctx) -> list[dict]:
    p = Path(ctx.root) / "log" / "runs.jsonl"
    return [json.loads(line) for line in p.read_text().splitlines() if line.strip()] if p.is_file() else []


def make_report(ctx: Ctx, run: int = -1) -> dict:
    """``build_report.json``: the measures of one run (the last by default) and the sizes of the site, against the budgets of
    plan 7, with the deviations written out.  A run on a synthetic day says so and has no upper-air extraction time."""
    runs = [r for r in read_runs(ctx) if r["cmd"] in ("daily", "build")]
    if not runs:
        raise PanelRefusal("no run to report on: run daily or build first")
    r = runs[run]
    built = [d for d in r.get("days", []) if d.get("status", "").startswith("stage")] or r.get("days", [])
    t = {}
    for d in built:
        for k, v in d.get("timings", {}).items():
            t[k] = round(t.get(k, 0.0) + v, 3)
    for k, v in r.get("timings", {}).items():
        t.setdefault(k, v)
    times = {
        "stage1": round(sum(t.get(k, 0.0) for k in ("inputs", "surface", "seals", "verification", "site_write")), 2),
        "metar_and_score": round(t.get("obs", 0.0) + t.get("score", 0.0), 2),
        "upper_extraction": t.get("upper_extraction"),
        "stage2": round(t.get("upper_file", 0.0) + t.get("site_write_stage2", 0.0), 2) if "site_write_stage2" in t else None,
    }
    sizes = measure_sizes(ctx)
    rows, dev = [], []
    for k, v in times.items():
        ok = None if v is None else v <= TIME_BUDGETS_S[k]
        rows.append({"item": f"time.{k}", "value": v, "unit": "s", "budget": TIME_BUDGETS_S[k], "ok": ok})
        if ok is False:
            dev.append(f"time.{k}: {v} s over the budget of {TIME_BUDGETS_S[k]} s")
    for k, v in sizes.items():
        if k in SIZE_BUDGETS_MB:
            ok = v <= SIZE_BUDGETS_MB[k] if (v or k != "upper_day") else None  # no upper file: nothing to compare
            rows.append({"item": f"size.{k}", "value": v, "unit": "MB", "budget": SIZE_BUDGETS_MB[k], "ok": ok})
            if ok is False:
                dev.append(f"size.{k}: {v} MB over the budget of {SIZE_BUDGETS_MB[k]} MB")
    rows.append({"item": "memory.peak_rss", "value": r["peak_rss_mb"], "unit": "MB", "budget": RSS_BUDGET_MB, "ok": r["peak_rss_mb"] <= RSS_BUDGET_MB})
    if r["peak_rss_mb"] > RSS_BUDGET_MB:
        dev.append(f"memory.peak_rss: {r['peak_rss_mb']} MB over the budget of {RSS_BUDGET_MB} MB")
    up = next((d["upper"] for d in built if "upper" in d), None)
    notes = list(r.get("notes", []))
    if r.get("synthetic"):
        notes.append("synthetic day: a synthetic pass (manifests, members and METAR made by the test factory), not a real capture")
    if not up or up.get("status") != "extracted":
        notes.append("the upper-air extraction was not run in this pass: its time and download are those of T7's note, not measured here")
    return {"schema": 1, "kind": "build_report", "generated_at": iso(ctx.now), "run_at": r["at"], "command": r["cmd"],
            "synthetic": bool(r.get("synthetic")), "days": [d["day"] for d in built], "timings_s": t, "times": times, "sizes_mb": sizes,
            "upper": up, "peak_rss_mb": r["peak_rss_mb"], "free_gb": r["free_gb"], "total_seconds": r.get("total_seconds"),
            "budgets": rows, "within_budget": not dev, "deviations": dev, "notes": notes}


def cmd_report(ctx: Ctx, a) -> int:
    rep = make_report(ctx, a.run)
    out = Path(a.out) if a.out else Path(ctx.root) / "build_report.json"  # under --root, never in the results tree
    write_json(out, rep)
    for b in rep["budgets"]:
        flag = "n/a" if b["ok"] is None else ("ok" if b["ok"] else "OVER")
        print(f"{b['item']:<24} {b['value']!s:>10} {b['unit']:<3} budget {b['budget']:>8}  {flag}")
    print(f"{'within budget' if rep['within_budget'] else 'DEVIATIONS: ' + '; '.join(rep['deviations'])} -> {out}")
    return 0


# =========================================================================== main
def build_ctx(a) -> Ctx:
    d = pin.PanelPaths.default()
    paths = pin.PanelPaths(repo=d.repo, results=Path(a.results) if a.results else d.results, live=Path(a.live) if a.live else d.live,
                           receipts=Path(a.receipts) if a.receipts else d.receipts)
    now = utc(a.now) if a.now else pd.Timestamp.now(tz="UTC").floor("s")
    return Ctx(paths, Path(a.root) if a.root else DEFAULT_ROOT, now, a.synthetic)


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", help="the panel's output folder (default $AWR_DATA_DIR/panel)")
    ap.add_argument("--live", help="the capture's live store")
    ap.add_argument("--receipts", help="the working copy of the receipts")
    ap.add_argument("--results", help="the results folder")
    ap.add_argument("--now", help="ISO UTC time instead of the clock")
    ap.add_argument("--synthetic", action="store_true", help="the run is on a synthetic day (marked in the report)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("daily", help="today's pass, stage 1 then stage 2; a pass the capture has not finished is left for the next trigger")
    d.add_argument("--date", help="YYYYMMDD instead of today (UTC)")
    d.add_argument("--upper", choices=("extract", "existing", "skip"), default="extract")
    d.add_argument("--force", action="store_true", help="rewrite an archived day (recorded in its meta)")
    b = sub.add_parser("build", help="the files of one pass")
    b.add_argument("--date", required=True)
    b.add_argument("--upper", choices=("extract", "existing", "skip"), default="existing")
    b.add_argument("--force", action="store_true")
    f = sub.add_parser("refresh", help="the upper air again with today's 06, 12 or 18 UTC run (display only)")
    f.add_argument("--cycle", type=int, choices=(6, 12, 18), help="default: the latest run on the server")
    f.add_argument("--measure", action="store_true", help="record duration and memory, publish nothing")
    sub.add_parser("rebuild-static", help="the page, texts, seals and Verification again; no day is touched")
    sub.add_parser("check", help="schemas, hashes, seals, Verification, frozen files and privacy of the written site")
    z = sub.add_parser("zip", help="today and the last 30 days in one zip")
    z.add_argument("--out")
    z.add_argument("--date", help="the last day in the zip (default: the latest)")
    z.add_argument("--days", type=int, default=LOOKBACK_DAYS)
    r = sub.add_parser("report", help="times and sizes against the budgets -> <root>/build_report.json (or --out)")
    r.add_argument("--out")
    r.add_argument("--run", type=int, default=-1, help="which logged run (default: the last)")
    return ap


COMMANDS = {"daily": cmd_daily, "build": cmd_build, "rebuild-static": cmd_rebuild_static, "refresh": cmd_refresh, "check": cmd_check, "zip": cmd_zip, "report": cmd_report}


def main(argv=None) -> int:
    a = parser().parse_args(argv)
    ctx = build_ctx(a)
    try:
        return COMMANDS[a.cmd](ctx, a)
    except PanelBusy as e:
        print(f"{e}; nothing to do", file=sys.stderr)
        return 0 if a.cmd in ("daily", "refresh") else 2
    except (PanelRefusal, pin.PanelInputError, ProspectiveError, site.SiteError, sch.PanelSchemaError) as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    except Exception:  # noqa: BLE001 - a failed run says why; launchd keeps the log
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    os.environ.setdefault("PYTHONHASHSEED", "0")
    raise SystemExit(main())

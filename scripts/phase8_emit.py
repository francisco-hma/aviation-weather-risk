#!/usr/bin/env python3
"""One run of the phase 8 live emission (see awr/nowcast/live.py): reconcile lost slots, emit the current one.

    phase8_emit.py --artifact module:factory --sources module:factory --lat-metar-min N --lat-sat-min N

``--artifact`` and ``--sources`` name zero-argument factories of ``awr.nowcast.live.Artifact`` (T10) and
``awr.nowcast.live.Sources`` (T12b).  ``--after module:function`` is called with the ``Result`` once the lock is
released (T12b: stamps, daily index, push).  It processes ``Result.handoff``; only if it returns are those records
acknowledged, otherwise the next run offers them again.  With ``--after`` and ``--panel-root``, the panel data are
published next (``awr.nowcast.panel_data.publish_after``), also when the step failed: stamps always go first, and a
failure of the publication, or one that takes more than ``PANEL_LIMIT_S``, is recorded and never raised.  An
emission of an ``ensayo/`` branch publishes under ``<live>/panel_ensayo``; only a working copy verified on the
production branch of the receipts configuration writes under ``--panel-root``, and anything else (a detached HEAD, an
error of git, another branch) publishes nothing and is recorded.  A run line that cannot be written never changes the
outcome of the run.  The latencies are those of amendment A1.1 (any other value is
refused); ``--sat-anchor`` is the scan end of one satellite slot (without it there is no satellite).

Every run adds one line to ``<live>/runs.jsonl`` (seconds from start to the end of ``--after`` and of the
publication, its ``panel`` status or ``panel_error``, peak RSS, swap and free disk): the budgets of protocol 15.1, measured in the rehearsal.

Last of all, once that line is written and only if the panel data were published, the view-only satellite images are
added to them by a child process (``awr.nowcast.sat_image``).  The watchdog of the emission is called off first and the
child has its own hard limit, ``IMAGES_LIMIT_S``, after which it is killed: whatever happens there is recorded in
``<live>/images.jsonl`` and the exit code stays that of the emission.

Exit code: 0 emitted, already closed or another run holds the lock; 1 the slot was lost or could not be emitted.
"""
from __future__ import annotations

import argparse
import contextlib
import importlib
import json
import resource
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path

import pandas as pd

CODE_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CODE_ROOT))

from awr.nowcast import live  # noqa: E402
from awr.nowcast import receipts_nc as nc  # noqa: E402
from awr.nowcast.asof import AsofReader, SlotCalendar  # noqa: E402
from awr.nowcast.tramo import utc  # noqa: E402

WATCHDOG_S = 900  # launchd starts no other run while one hangs; the next one records the slot
PANEL_LIMIT_S = 60  # the publication is abandoned past this: it must not hold back the next run and its stamps
IMAGES_LIMIT_S = 45  # the child that adds the satellite images is killed past this


def swap_used_gb() -> float | None:
    try:
        out = subprocess.run(["/usr/sbin/sysctl", "-n", "vm.swapusage"], capture_output=True, text=True, timeout=10)
        return float(out.stdout.split("used =")[1].split("M")[0]) / 1024
    except (OSError, subprocess.TimeoutExpired, IndexError, ValueError):
        return None


def log_run(live_root: Path, result: live.Result, seconds: float, after_ok: bool, extra: dict) -> None:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    row = {"at": pd.Timestamp.now("UTC").isoformat(), "slot": result.slot, "status": result.status,
           "cause": result.cause, "after_ok": after_ok, "seconds": round(seconds, 2),
           "rss_mb": round(peak / (1024**2 if sys.platform == "darwin" else 1024), 1),
           "swap_used_gb": swap_used_gb(), "free_disk_gb": round(shutil.disk_usage(live_root).free / 1e9, 2), **extra}
    with open(live_root / "runs.jsonl", "a") as handle:
        handle.write(json.dumps(row) + "\n")


def load(spec: str) -> Callable:
    module, _, name = spec.partition(":")
    return getattr(importlib.import_module(module), name)


def say(message: str, stream) -> None:
    """A line of output is telemetry: it never changes the outcome of the run (no space left, a broken pipe)."""
    try:
        print(message, file=stream, flush=True)
    except Exception:  # noqa: BLE001
        with contextlib.suppress(Exception):
            stream.close()  # or the interpreter fails to flush it on its way out and changes the exit code


def warn(message: str) -> None:
    say(message, sys.stderr)


def bounded(work: Callable[[], tuple[str, str | None]], limit_s: float) -> tuple[str | None, str | None]:
    """``(status, error)`` of ``work()``, abandoned after ``limit_s``; never raises."""
    done: list = []

    def guarded():
        try:
            done.append(work())
        except Exception as error:  # noqa: BLE001 - recorded in runs.jsonl
            done.append((None, f"{type(error).__name__}: {error}"))

    try:
        worker = threading.Thread(target=guarded, daemon=True)  # every file is renamed whole: it can be left behind
        worker.start()
        worker.join(limit_s)
        return done[0] if done else (None, f"TimeoutError: not finished in {limit_s} s")
    except Exception as failure:  # noqa: BLE001 - a thread that cannot start
        return None, f"{type(failure).__name__}: {failure}"


def publish_panel(repo: Path, live_root: Path, panel_root: Path, config: Path | None,
                  now: Callable[[], pd.Timestamp]) -> tuple[str | None, str | None, Path | None]:
    """``(status, error, root written)`` of the publication of the panel data; never raises."""
    written: list = []

    def work():
        from awr.nowcast import panel_data  # here, so that not even its import can cost a stamp

        if not (repo / ".git").exists():  # git would answer for whatever working copy holds the folder
            raise nc.ReceiptsError(f"{repo} is not a working copy: nothing is published")
        branch = nc.branch_of(repo)  # raises on a detached HEAD
        production = nc.Config.load(config or nc.CONFIG_PATH).branch
        if branch.startswith("ensayo/"):
            root = live_root / "panel_ensayo"
        elif branch == production:
            root = panel_root
        else:
            raise nc.ReceiptsError(f"branch {branch!r} is neither {production!r} nor ensayo/: nothing is published")
        written.append(root)
        return panel_data.publish_after(repo, root, now=now()).status, None

    status, error = bounded(work, PANEL_LIMIT_S)
    if error:
        warn(f"panel publication failed: {error}")
    return status, error, written[0] if written else None


def images_command(repo: Path, root: Path, now: pd.Timestamp) -> list[str]:
    return [sys.executable, "-m", "awr.nowcast.sat_image", "--repo", str(repo.resolve()), "--root",
            str(root.expanduser().resolve()), "--now", now.isoformat()]


def add_images(paths: live.Paths, slot: str | None, root: Path, now: Callable[[], pd.Timestamp]) -> None:
    """The last step of a run, once its outcome is recorded and its locks released; never raises."""
    try:
        signal.alarm(0)  # the watchdog is for the emission: it is over, and a child past its limit is killed
        done = subprocess.run(images_command(paths.repo, root, now()), cwd=CODE_ROOT, capture_output=True, text=True,
                              timeout=IMAGES_LIMIT_S)
        if done.returncode:
            status, error = None, f"ChildError: exit {done.returncode}: {done.stderr.strip()[-300:]}"
        else:
            answer = json.loads(done.stdout.strip().splitlines()[-1])
            status, error = answer["status"], answer["error"]
    except subprocess.TimeoutExpired:
        status, error = None, f"TimeoutError: not finished in {IMAGES_LIMIT_S} s"
    except Exception as failure:  # noqa: BLE001 - recorded below
        status, error = None, f"{type(failure).__name__}: {failure}"
    if error:
        warn(f"satellite images failed: {error}")
    try:
        with open(paths.live / "images.jsonl", "a") as handle:
            handle.write(json.dumps({"at": pd.Timestamp.now("UTC").isoformat(), "slot": slot, "images": status,
                                     "images_error": error}) + "\n")
    except Exception as failure:  # noqa: BLE001
        warn(f"images line not written: {type(failure).__name__}: {failure}")


def main(argv: Sequence[str] | None = None, now: Callable[[], pd.Timestamp] | None = None) -> int:
    started = time.monotonic()
    default = live.Paths.default()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--artifact", required=True, metavar="MODULE:FACTORY")
    parser.add_argument("--sources", required=True, metavar="MODULE:FACTORY")
    parser.add_argument("--after", metavar="MODULE:FUNCTION")
    parser.add_argument("--config", type=Path, help="receipts configuration, passed to --after as cfg")
    parser.add_argument("--panel-root", type=Path, help="publish the panel data there after --after")
    parser.add_argument("--lat-metar-min", type=int, required=True)
    parser.add_argument("--lat-sat-min", type=int, required=True)
    parser.add_argument("--sat-anchor", help="scan end (UTC) of one slot of the 30 min grid")
    parser.add_argument("--live-root", type=Path, default=default.live)
    parser.add_argument("--repo-root", type=Path, default=default.repo)
    args = parser.parse_args(argv)
    calendar = SlotCalendar(utc(args.sat_anchor), live.STEP) if args.sat_anchor else None
    reader = AsofReader(live=True, lat_metar=pd.Timedelta(minutes=args.lat_metar_min),
                        lat_sat=pd.Timedelta(minutes=args.lat_sat_min), slot_calendar=calendar)
    used: list = []

    def make_sources():
        used.append(load(args.sources)())
        return used[-1]

    emitter = live.Emitter(
        paths=live.Paths(args.live_root, args.repo_root), reader=reader,
        artifact=lambda: load(args.artifact)(), sources=make_sources,
        **({"now": now} if now else {}),
    )
    after = load(args.after) if args.after else None
    result = live.run_once(emitter)
    after_ok = False
    try:
        if after:
            after(result, **({"cfg": nc.Config.load(args.config)} if args.config else {}))
            live.acknowledge(emitter.paths.repo, result.handoff)
        after_ok = True
    finally:  # nothing is written out before the step and its acknowledgement
        say(json.dumps({"status": result.status, "slot": result.slot, "cause": result.cause,
                        "records": [str(path) for path in result.records], "unacknowledged": len(result.handoff)}),
            sys.stdout)
        panel, clock = (None, None, None), now or (lambda: pd.Timestamp.now("UTC"))
        if after and args.panel_root:
            panel = publish_panel(emitter.paths.repo, emitter.paths.live, args.panel_root, args.config, clock)
        try:
            emitter.paths.live.mkdir(parents=True, exist_ok=True)
            satellite = getattr(used[-1], "last_satellite", None) if used else None
            log_run(emitter.paths.live, result, time.monotonic() - started, after_ok, {
                "code": live.code_sha256(), "config_sha256": nc.file_sha256(args.config or nc.CONFIG_PATH),
                "sources": args.sources, "sat_anchor": args.sat_anchor, "panel": panel[0], "panel_error": panel[1],
                "satellite_s": getattr(satellite, "seconds", None),
                "sat_publication_min": getattr(satellite, "publication_min", None)})
        except Exception as error:  # noqa: BLE001 - e.g. no space left: the result and any error of --after stand
            warn(f"run line not written: {type(error).__name__}: {error}")
        if panel[0] in ("published", "staged"):
            add_images(emitter.paths, result.slot, panel[2], clock)
    return 1 if result.status in ("missed", "failed") else 0


if __name__ == "__main__":
    signal.alarm(WATCHDOG_S)
    sys.exit(main())

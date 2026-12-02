"""Phase 7, block M6: the daily pass of the prospective capture of the surface (plan v4, section 9), command line.

    phase7_prospective_pass.py run                 # the pass of today's UTC run (what launchd calls every day)
    phase7_prospective_pass.py backfill            # members of the 100 previous days and METAR into the live store
    phase7_prospective_pass.py status              # sealed, lost and unaccounted passes per risk
    phase7_prospective_pass.py verify --risk wind --day 2026-12-03 [--rehearsal]   # receipt + stamp, end to end
    phase7_prospective_pass.py pin-extra           # pin LEMD/LEMG artefacts (once, before day 0)
    phase7_prospective_pass.py tsa                 # keep the time-stamping authority's chain in the receipts repo

Credentials: ``run``, ``verify`` and ``tsa`` fill the environment variable named in ``receipts_config.json`` IN MEMORY
with ``gh auth token`` (the account already logged in); the token is never printed or written.  The commit identity is
set through the environment (author and committer: Francisco Heras Martinez-Amo), without any ``Co-Authored-By``.

Nothing here runs ``--final``, the blind counter or the evaluator, and nothing reads the closed custody.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from awr import prospective_pass as pp  # noqa: E402
from awr import receipts as rc  # noqa: E402
from awr.prospective_common import ProspectiveError, load_windows  # noqa: E402

IDENTITY = ("Francisco Heras Martínez-Amo", "franciscoherasma@gmail.com")
TSA_FILES = {"cacert.pem": "https://freetsa.org/files/cacert.pem", "tsa.crt": "https://freetsa.org/files/tsa.crt"}


def prepare_env(cfg: rc.ReceiptsConfig) -> None:
    """The API token in memory (never to disk or to a log) and the commit identity."""
    res = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True)
    token = res.stdout.strip()
    if res.returncode != 0 or not token:
        raise ProspectiveError("gh auth token gave no token: log in with gh first")
    os.environ[cfg.token_env] = token
    os.environ.update(GIT_AUTHOR_NAME=IDENTITY[0], GIT_AUTHOR_EMAIL=IDENTITY[1],
                      GIT_COMMITTER_NAME=IDENTITY[0], GIT_COMMITTER_EMAIL=IDENTITY[1])


def log(msg: str) -> None:
    print(f"{pd.Timestamp.now(tz='UTC'):%Y-%m-%dT%H:%M:%SZ} {msg}", flush=True)


def cmd_run(a) -> int:
    cfg, windows = pp.load_config(), load_windows()
    prepare_env(cfg)
    day = pd.Timestamp(a.day, tz="UTC") if a.day else pd.Timestamp.now(tz="UTC").normalize()
    hooks = pp.Hooks(log=log)
    with pp.single_run():
        summary = pp.run_pass(day, cfg=cfg, windows=windows, frozen_sha256=pp.frozen_sha_of(windows), hooks=hooks,
                              wait=not a.no_wait, workers=a.workers)
    print(json.dumps(summary, indent=1, sort_keys=True, default=str))
    return 1 if summary.get("status") == "error" else 0


def cmd_backfill(a) -> int:
    windows = load_windows()
    frozen = pp.load_frozen(pp.frozen_sha_of(windows))
    sites = pp.live_sites(frozen)
    day = pd.Timestamp.now(tz="UTC").normalize()
    with pp.single_run():
        n = pp.ensure_warmup(pp.LIVE_DIR, day, sites, workers=a.workers, log=log)
        log(f"warm-up days fetched: {n}")
        if not a.members_only:
            pp.update_metar(pp.LIVE_DIR, list(sites), day, log=log)
    return 0


def cmd_status(a) -> int:
    cfg, windows = pp.load_config(), load_windows()
    repo = pp.ensure_workcopy(cfg)
    print(json.dumps(pp.status(repo, windows, pd.Timestamp.now(tz="UTC")), indent=1, sort_keys=True))
    return 0


def cmd_verify(a) -> int:
    cfg = pp.load_config()
    prepare_env(cfg)
    repo = pp.ensure_workcopy(cfg)
    res = pp.verify_pass(repo, cfg, a.risk, pd.Timestamp(a.day, tz="UTC"), rehearsal=a.rehearsal)
    print(json.dumps(res, indent=1, sort_keys=True))
    return 0 if res["ok"] and res["stamp_ok"] else 1


def cmd_pin_extra(a) -> int:
    """Pin, once and before day 0, the artefacts of LEMD and LEMG that the surface freeze does not cover."""
    from awr import prospective_sites as ps

    windows = load_windows()
    sha = pp.frozen_sha_of(windows)
    rec = ps.pin_extra(sha, windows["wind"]["freeze"])
    print(json.dumps({k: rec[k] for k in ("sha256", "cut", "frozen_choices_sha256")}, indent=1))
    print("tables:", {k: v["table_sha256"][:12] for k, v in {**rec["wind"]["C"], **rec["fog"]["C"]}.items()})
    print("phase-2 files:", len(rec["wind"]["B"]["files"]), "B hash", rec["wind"]["B"]["inference_sha256"])
    return 0


def cmd_tsa(a) -> int:
    cfg = pp.load_config()
    prepare_env(cfg)
    repo = pp.ensure_workcopy(cfg)
    import requests

    for name, url in TSA_FILES.items():
        r = requests.get(url, timeout=60)
        r.raise_for_status()
        (repo / "tsa").mkdir(exist_ok=True)
        (repo / "tsa" / name).write_bytes(r.content)
        print(name, rc.sha256_file(repo / "tsa" / name))
    sha = pp.push_housekeeping(repo, cfg, "time-stamping authority chain")
    print("commit", sha)
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--day", help="YYYY-MM-DD; must be today (UTC): a pass is never rebuilt afterwards")
    r.add_argument("--no-wait", action="store_true", help="do not wait for the archive: a missing run is a lost pass")
    r.add_argument("--workers", type=int, default=8)
    b = sub.add_parser("backfill")
    b.add_argument("--workers", type=int, default=8)
    b.add_argument("--members-only", action="store_true")
    sub.add_parser("status")
    v = sub.add_parser("verify")
    v.add_argument("--risk", choices=pp.SURFACE_RISKS, required=True)
    v.add_argument("--day", required=True)
    v.add_argument("--rehearsal", action="store_true")
    sub.add_parser("tsa")
    sub.add_parser("pin-extra")
    a = p.parse_args(argv)
    t0 = time.time()
    try:
        return {"run": cmd_run, "backfill": cmd_backfill, "status": cmd_status, "verify": cmd_verify, "tsa": cmd_tsa,
                "pin-extra": cmd_pin_extra}[a.cmd](a)
    except ProspectiveError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    finally:
        log(f"{a.cmd} finished in {time.time() - t0:.0f} s")


if __name__ == "__main__":
    raise SystemExit(main())

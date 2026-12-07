#!/usr/bin/env python3
"""The satellite branch of protocol 17 from what was measured; writes ``results/phase8/g0/sat_branch.json``.

    ~/.venvs/awr/bin/python scripts/phase8_sat_branch.py --rehearsal-check <json printed by phase8_rehearsal.py check> \\
        --kaggle-log 1 <log> --kaggle-log 2 <log> --kaggle-log 3 <log>
    # logs that cannot be read: --kaggle-hours <slowest part> --kaggle-source "<where it comes from>"
    # a Mac log that cannot be read: --mac-hours <h> --mac-source "<where it comes from>"

Measured, not projected, where a measurement exists: the Kaggle hours are the sessions of the slowest part added up;
the Mac 2025+ hours are the wall clock in the log of the custody
extraction (its text only, no crop is opened); the live p95 is
that of the clean stretch of the rehearsal; parity is ``sat_parity.json``; the development import is verified here
(every slot resolved and every part passing its SHA-256).  Two figures have no measurement and are projections: the
whole extraction on the Mac (pilot report, which decides Mac against mixed) and all of it in Kaggle (the development
hours scaled by the number of slots).  Missing evidence refuses; a failed criterion gives the branch of §17.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from awr.config import DATA_DIR  # noqa: E402
from awr.nowcast import rehearsal as rh  # noqa: E402
from awr.nowcast import sat_extract as sx  # noqa: E402
from awr.nowcast import sat_latency as sl  # noqa: E402
from awr.nowcast import sat_pilot as sp  # noqa: E402

G0 = REPO / "results" / "phase8" / "g0"
KAGGLE_LIMIT_H = 27
MAC_LIMIT_H = sp.MAC_LIMIT_H
P95_LIMIT_S = rh.SATELLITE_P95_LIMIT_S
_LOG_LINE = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ) custody(: start$| pass )")
_RECONCILED = "custody: every part passes its SHA-256: reconciled"


class Refused(SystemExit):
    pass


def decide(*, live_p95_s: float, mac_projection_h: float, parity: bool | None = None, kaggle_h: float | None = None,
           mac_custody_h: float | None = None, kaggle_all_h: float | None = None) -> str:
    """The table of §17.  Live p95 binds every branch; parity binds the two with Kaggle."""
    if live_p95_s > P95_LIMIT_S:
        return "none"
    if mac_projection_h <= MAC_LIMIT_H:
        return "mac"
    if None in (parity, kaggle_h, mac_custody_h, kaggle_all_h):
        raise Refused("the Mac exceeds 72 h: parity, Kaggle hours and Mac 2025+ hours are needed")
    if not parity:
        return "none"
    if kaggle_h <= KAGGLE_LIMIT_H and mac_custody_h <= MAC_LIMIT_H:
        return "mixed"
    return "kaggle" if kaggle_all_h <= KAGGLE_LIMIT_H else "none"


def kaggle_log_hours(path: Path) -> float:
    """Duration of one Kaggle session: the last ``time`` (seconds since its start) of its log."""
    text = Path(path).read_text()
    try:
        rows = json.loads(text)
    except ValueError:
        rows = []
        for line in text.splitlines():
            try:
                rows.append(json.loads(line.strip().strip(",").removeprefix("[").removesuffix("]")))
            except ValueError:
                continue
    times = [float(r["time"]) for r in rows if isinstance(r, dict) and "time" in r] if isinstance(rows, list) else []
    if not times:
        raise Refused(f"{path}: no session time in this log; give --kaggle-hours and --kaggle-source")
    return max(times) / 3600


def custody_log_hours(path: Path) -> float:
    """Wall clock of the custody extraction: from its first start to the last time it logged, restarts and pauses
    included.  Only a log that ends reconciled is a measurement."""
    text = Path(path).read_text(errors="replace")
    if _RECONCILED not in text:
        raise Refused(f"{path}: the custody extraction is not reconciled there; no measured Mac hours yet")
    found = [m for m in map(_LOG_LINE.match, text.splitlines()) if m]
    starts = [sl.parse(m[1]) for m in found if m[2] == ": start"]
    if not starts or sl.parse(found[-1][1]) <= starts[0]:
        raise Refused(f"{path}: no timed custody run there")
    return (sl.parse(found[-1][1]) - starts[0]).total_seconds() / 3600


def live_p95(path: Path) -> float:
    """``satellite_p95_s`` of a ``phase8_rehearsal.py check`` over its 48 emissions."""
    found = json.loads(Path(path).read_text())["criteria"]["latencies"]
    if found.get("emissions_with_satellite_time") != rh.SLOTS or found.get("satellite_p95_s") is None:
        raise Refused(f"{path}: not a stretch of {rh.SLOTS} emissions with a satellite time")
    return float(found["satellite_p95_s"])


def verify_dev(data_dir: Path) -> None:
    """The imported development extraction: every slot resolved and every part passing its SHA-256.  Reads the
    development side only and writes nothing, so the custody extraction may keep running."""
    found = sx.coverage(data_dir, "dev", sx.slots(*sx.window("dev")))
    if found.get("pending") or found.get("exhausted"):
        raise Refused(f"development import incomplete: {len(found.get('pending', []))} slots pending, "
                      f"{len(found.get('exhausted', []))} exhausted")
    entries, folder = sx.manifest_entries(data_dir, "dev"), sx.output_root(data_dir, "dev")
    bad = [name for name in sx.valid_parts(data_dir, "dev")
           if hashlib.sha256((folder / name).read_bytes()).hexdigest() != entries[name]["sha256"]]
    if bad:
        raise Refused(f"development import: {len(bad)} parts fail their SHA-256")


def kaggle_scale() -> float:
    """All the slots against those of development: the projection of an extraction wholly in Kaggle."""
    dev, custody = (len(sx.slots(*sx.window(name))) for name in ("dev", "custody"))
    return (dev + custody) / dev


def measure(args: argparse.Namespace) -> dict:
    sources, inputs = {}, {}

    def read(name: str, path: Path) -> Path:
        if not Path(path).is_file():
            raise Refused(f"missing evidence ({name}): {path}")
        inputs[name] = hashlib.sha256(Path(path).read_bytes()).hexdigest()
        sources[name] = str(path)
        return Path(path)

    values: dict = {"live_p95_s": live_p95(read("rehearsal_check", args.rehearsal_check))}
    pilot = json.loads(read("pilot_report", args.g0 / "pilot_report.json").read_text())
    values["mac_projection_h"] = float(pilot["projection"]["hours_worst"])
    if values["live_p95_s"] <= P95_LIMIT_S and values["mac_projection_h"] > MAC_LIMIT_H:
        values["parity"] = json.loads(read("sat_parity", args.g0 / "sat_parity.json").read_text())["pass"] is True
        if args.kaggle_hours is not None:
            if not args.kaggle_source:
                raise Refused("--kaggle-hours needs --kaggle-source")
            values["kaggle_h"], sources["kaggle_h"] = args.kaggle_hours, args.kaggle_source
        else:
            if sorted({part for part, _ in args.kaggle_log}) != ["1", "2", "3"]:
                raise Refused("the logs of the three parts are needed (--kaggle-log PART FILE, one per session)")
            parts: dict[str, float] = {}
            for i, (part, path) in enumerate(args.kaggle_log):
                parts[part] = parts.get(part, 0.0) + kaggle_log_hours(read(f"kaggle_log_{part}_{i}", path))
            values["kaggle_h"] = max(parts.values())
        values["kaggle_all_h"] = values["kaggle_h"] * kaggle_scale()
        if args.mac_hours is not None:
            if not args.mac_source:
                raise Refused("--mac-hours needs --mac-source")
            values["mac_custody_h"], sources["mac_custody_h"] = args.mac_hours, args.mac_source
        else:
            values["mac_custody_h"] = custody_log_hours(read("custody_log", args.custody_log))
        args.verify(args.data_dir)
        sources["dev_import"] = "verified: every slot resolved, every part passes its SHA-256"
    return {"values": values, "sources": sources, "inputs_sha256": inputs}


def main(argv: list[str] | None = None, *, verify=verify_dev) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--rehearsal-check", type=Path, required=True)
    p.add_argument("--kaggle-log", nargs=2, action="append", default=[], metavar=("PART", "FILE"))
    p.add_argument("--kaggle-hours", type=float)
    p.add_argument("--kaggle-source")
    p.add_argument("--custody-log", type=Path)
    p.add_argument("--mac-hours", type=float)
    p.add_argument("--mac-source")
    p.add_argument("--data-dir", type=Path, default=DATA_DIR)
    p.add_argument("--g0", type=Path, default=G0)
    args = p.parse_args(argv)
    args.verify = verify
    args.custody_log = args.custody_log or args.data_dir / "phase8" / "sat_extract.log"
    if (args.g0 / "annex.json").exists():
        raise Refused("the G0 annex is written: the branch is fixed")
    found = measure(args)
    branch = decide(**found["values"])
    result = {"date": datetime.now(UTC).strftime("%Y-%m-%d"), "branch": branch,
              "limits": {"kaggle_h": KAGGLE_LIMIT_H, "mac_h": MAC_LIMIT_H, "live_p95_s": P95_LIMIT_S}, **found}
    args.g0.mkdir(parents=True, exist_ok=True)
    (args.g0 / "sat_branch.json").write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())

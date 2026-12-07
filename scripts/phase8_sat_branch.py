#!/usr/bin/env python3
"""The satellite branch of protocol 17 from what was measured; writes ``results/phase8/g0/sat_branch.json``.

    ~/.venvs/awr/bin/python scripts/phase8_sat_branch.py --rehearsal-check <json printed by phase8_rehearsal.py check> \\
        --kaggle-log 1 <log> --kaggle-log 2 <log> --kaggle-log 3 <log>
    # logs that cannot be read: --kaggle-hours <slowest part> --kaggle-source "<where it comes from>"
    # a Mac log without the instant of the reconciliation: --mac-hours <h> --mac-source "<where it comes from>"
    # a complete extraction measured in Kaggle, if there is one: --kaggle-all-hours <h> --kaggle-all-source "..."

The Kaggle hours are the sessions of the slowest part added up; the Mac 2025+ hours are the wall clock of the custody
extraction up to the reconciliation of its last run (log text only, no crop is opened); the live p95 is that of the
clean stretch of the rehearsal; parity is ``sat_parity.json``; the development import is verified here (every slot
resolved and every part passing its SHA-256).  The only projection is the whole extraction on the Mac (pilot report,
which decides Mac against mixed).  "All in Kaggle" needs the measured hours of the complete extraction; without them it
is not taken.  Missing evidence refuses; a failed criterion gives the branch of §17.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import stat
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
_TIMED = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ) ")


class Refused(SystemExit):
    pass


def decide(*, live_p95_s: float, mac_projection_h: float, parity: bool | None = None, kaggle_h: float | None = None,
           mac_custody_h: float | None = None, kaggle_all_h: float | None = None) -> str:
    """The table of §17.  Live p95 binds every branch; parity binds the two with Kaggle."""
    if live_p95_s > P95_LIMIT_S:
        return "none"
    if mac_projection_h <= MAC_LIMIT_H:
        return "mac"
    if None in (parity, kaggle_h, mac_custody_h):
        raise Refused("the Mac exceeds 72 h: parity, Kaggle hours and Mac 2025+ hours are needed")
    if not parity:
        return "none"
    if kaggle_h <= KAGGLE_LIMIT_H and mac_custody_h <= MAC_LIMIT_H:
        return "mixed"
    return "kaggle" if kaggle_all_h is not None and kaggle_all_h <= KAGGLE_LIMIT_H else "none"


def explain(values: dict, branch: str) -> str:
    """Why section 17 gives that branch."""
    if values["live_p95_s"] > P95_LIMIT_S:
        return "live p95 above 90 s: no satellite"
    if branch == "mac":
        return "the whole extraction fits on the Mac in 72 h (pilot projection)"
    if not values["parity"]:
        return "Kaggle-Mac parity fails: no branch with Kaggle, and the Mac alone exceeds 72 h"
    if branch == "mixed":
        return "the Mac exceeds 72 h and both parts of the mixed branch fit"
    measured = values.get("kaggle_all_h")
    if branch == "kaggle":
        return "the mixed branch does not fit; the complete extraction measured in Kaggle fits in 27 h"
    if measured is None:
        return ("the mixed branch does not fit and there is no measured time of the complete extraction in Kaggle: "
                "'all in Kaggle' is not accredited, so section 17 gives its 'otherwise without satellite'")
    return "neither the mixed branch nor the complete extraction in Kaggle fits: no satellite"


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
    """Wall clock of the custody extraction: from its first start to the reconciliation of its last run, restarts and
    pauses included.  The log has to give that instant, after the last block that run saved."""
    lines = Path(path).read_text(errors="replace").splitlines()
    starts = [(i, sl.parse(m[1])) for i, m in enumerate(map(_LOG_LINE.match, lines)) if m and m[2] == ": start"]
    if not starts:
        raise Refused(f"{path}: no custody run there")
    last_run = lines[starts[-1][0]:]
    saved = max((i for i, line in enumerate(last_run) if " custody pass " in line), default=0)
    done = next((line for line in last_run[saved:] if _RECONCILED in line), None)
    if done is None:
        raise Refused(f"{path}: the last custody run is not reconciled; no measured Mac hours yet")
    at = _TIMED.match(done)
    if at is None:
        raise Refused(f"{path}: the log gives no instant of the reconciliation; give --mac-hours and --mac-source")
    return (sl.parse(at[1]) - starts[0][1]).total_seconds() / 3600


def live_p95(path: Path) -> float:
    """``satellite_p95_s`` of a ``phase8_rehearsal.py check`` over its 48 emissions."""
    found = json.loads(Path(path).read_text())["criteria"]["latencies"]
    if found.get("emissions_with_satellite_time") != rh.SLOTS or found.get("satellite_p95_s") is None:
        raise Refused(f"{path}: not a stretch of {rh.SLOTS} emissions with a satellite time")
    return float(found["satellite_p95_s"])


def _open_dev(data_dir: Path, name: str) -> int:
    """A descriptor of a development part, walking down from the data directory without following any link."""
    month, base = name.split("/")
    fd = os.open(data_dir, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for step in ("phase8", "dev", "sat", month):
            below = os.open(step, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = below
        part = os.open(base, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    finally:
        os.close(fd)
    found = os.fstat(part)
    if not stat.S_ISREG(found.st_mode) or found.st_nlink != 1:
        os.close(part)
        raise OSError("not a file of its own")
    return part


def _check_names(entries: dict) -> None:
    """Every part of the development manifest is named and dated inside the development period."""
    allowed = {sl.iso(t) for t in sx.slots(*sx.window("dev"))}
    for name, row in entries.items():
        found = sx._PART.match(str(name))
        first = re.match(r"part-(\d{4})(\d\d)(\d\d)T(\d\d)(\d\d)(\d\d)Z-", str(name).split("/")[-1])
        key = "{}-{}-{}T{}:{}:{}Z".format(*first.groups()) if first else ""
        slots = row.get("slots")
        if (not found or key not in allowed or key[:7] != found[1] or not isinstance(slots, list)
                or any(s not in allowed or s[:7] != found[1] for s in slots)):
            raise Refused("the development manifest names a part outside the development period or folder")


def verify_dev(data_dir: Path) -> None:
    """The imported development extraction: every slot resolved and every part passing its SHA-256.  Names, periods and
    links of all the parts are checked before any of them is touched.  Reads the development side only and writes
    nothing, so the custody extraction may keep running."""
    entries = sx.manifest_entries(data_dir, "dev")
    _check_names(entries)
    present = []
    for name, row in entries.items():
        if row.get("size") == -1:  # excluded: it does not count
            continue
        try:
            os.close(_open_dev(data_dir, name))
        except FileNotFoundError:
            continue  # its slots come out as pending below
        except OSError:
            raise Refused(f"development part {name}: a link or not a file inside dev/sat") from None
        present.append(name)
    found = sx.coverage(data_dir, "dev", sx.slots(*sx.window("dev")))
    if found.get("pending") or found.get("exhausted"):
        raise Refused(f"development import incomplete: {len(found.get('pending', []))} slots pending, "
                      f"{len(found.get('exhausted', []))} exhausted")
    bad = 0
    for name in present:
        with os.fdopen(_open_dev(data_dir, name), "rb") as fh:
            bad += hashlib.sha256(fh.read()).hexdigest() != entries[name]["sha256"]
    if bad:
        raise Refused(f"development import: {bad} parts fail their SHA-256")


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
        if args.kaggle_all_hours is not None:
            if not args.kaggle_all_source:
                raise Refused("--kaggle-all-hours needs --kaggle-all-source")
            values["kaggle_all_h"], sources["kaggle_all_h"] = args.kaggle_all_hours, args.kaggle_all_source
        if args.mac_hours is not None:
            if not args.mac_source:
                raise Refused("--mac-hours needs --mac-source")
            values["mac_custody_h"], sources["mac_custody_h"] = args.mac_hours, args.mac_source
        else:
            values["mac_custody_h"] = custody_log_hours(read("custody_log", args.custody_log))
        args.verify(args.data_dir)
        sources["dev_import"] = "verified: every slot resolved, every part passes its SHA-256"
    return {"values": values, "sources": sources, "inputs_sha256": inputs}


def verify_record(record: dict, g0: Path) -> None:
    """A ``sat_branch.json`` as G0 accepts it: the figures are read again from the files it cites, and the branch
    follows from them by section 17.  Raises ``ValueError``."""
    try:
        sources, digests, values = record["sources"], record["inputs_sha256"], record["values"]

        def cited(name: str, path: Path | None = None) -> Path:
            path = Path(path or sources[name])
            if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digests[name]:
                raise ValueError(f"{name} is missing or differs from what the branch was decided with")
            return path

        pilot = json.loads(cited("pilot_report", g0 / "pilot_report.json").read_text())
        again = {"live_p95_s": live_p95(cited("rehearsal_check")),
                 "mac_projection_h": float(pilot["projection"]["hours_worst"])}
        if again["live_p95_s"] <= P95_LIMIT_S and again["mac_projection_h"] > MAC_LIMIT_H:
            parity = json.loads(cited("sat_parity", g0 / "sat_parity.json").read_text())
            again["parity"] = parity["pass"] is True
            logs = [name for name in digests if name.startswith("kaggle_log_")]
            if logs:
                parts: dict[str, float] = {}
                for name in logs:
                    part = name.split("_")[2]
                    parts[part] = parts.get(part, 0.0) + kaggle_log_hours(cited(name))
                if sorted(parts) != ["1", "2", "3"]:
                    raise ValueError("the logs of the three Kaggle parts are not cited")
                again["kaggle_h"] = max(parts.values())
            elif sources.get("kaggle_h"):
                again["kaggle_h"] = float(values["kaggle_h"])
            if "custody_log" in sources:  # the log may have grown since: its figure is what has to hold
                again["mac_custody_h"] = custody_log_hours(sources["custody_log"])
            elif sources.get("mac_custody_h"):
                again["mac_custody_h"] = float(values["mac_custody_h"])
            if sources.get("kaggle_all_h"):
                again["kaggle_all_h"] = float(values["kaggle_all_h"])
            if not sources.get("dev_import"):
                raise ValueError("the development import is not verified")
        if set(again) != set(values) or any(not math.isclose(again[k], values[k]) for k in again):
            raise ValueError("the figures of the branch are not those of the files it cites")
        if decide(**again) != record["branch"]:
            raise ValueError(f"section 17 does not give the branch {record['branch']!r} from those figures")
    except (KeyError, TypeError, OSError, Refused) as error:
        raise ValueError(f"the branch cannot be reproduced: {error!r}") from None


def main(argv: list[str] | None = None, *, verify=verify_dev) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--rehearsal-check", type=Path, required=True)
    p.add_argument("--kaggle-log", nargs=2, action="append", default=[], metavar=("PART", "FILE"))
    p.add_argument("--kaggle-hours", type=float)
    p.add_argument("--kaggle-source")
    p.add_argument("--kaggle-all-hours", type=float, help="measured: the complete extraction in Kaggle")
    p.add_argument("--kaggle-all-source")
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
              "reason": explain(found["values"], branch),
              "limits": {"kaggle_h": KAGGLE_LIMIT_H, "mac_h": MAC_LIMIT_H, "live_p95_s": P95_LIMIT_S}, **found}
    args.g0.mkdir(parents=True, exist_ok=True)
    (args.g0 / "sat_branch.json").write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())

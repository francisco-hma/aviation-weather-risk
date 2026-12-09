#!/usr/bin/env python3
"""The satellite branch of protocol 17 and amendment A3; writes ``results/phase8/g0/sat_branch.json``.

    ~/.venvs/awr/bin/python scripts/phase8_sat_branch.py --rehearsal-check <json printed by phase8_rehearsal.py check> \\
        --sessions <sessions.json> --activity <json of gh api repos/<owner>/<receipts repo>/activity>
    # a Mac log without the instant of the reconciliation: --mac-hours <h> --mac-source "<where it comes from>"
    # a complete extraction measured in Kaggle, if there is one: --kaggle-all-hours <h> --kaggle-all-source "..."

``sessions.json`` holds EVERY extraction session of the three Kaggle places (failed, cancelled and repeated ones too;
not those of parity)::

    {"sessions": [{"part": 1, "start_utc": "2026-12-07T16:08:00Z", "commit": "<commit the kernel was built from>",
                   "log": "<its Kaggle log>",
                   "end_utc": "...", "source": "<where Kaggle records it>",          # instead of, or besides, the log
                   "versions": {"eccodes": "..."}, "versions_source": "..."}]}      # only if the log does not say

The Kaggle hours are the largest, over the places, of the sum of its sessions.  Their ceiling is 72 h only if amendment
A3 is accredited in time (both stamps verified as in A2.2, the GitHub activity event of the push with its commit, and
all of them before the end of the first session to finish); otherwise 27 h.  The Mac 2025+ hours are the wall clock of
the custody extraction up to the reconciliation of its last run (log text only, no crop is opened); the live p95 is
that of the clean stretch of the rehearsal; parity is ``sat_parity.json``, and every session has to have used its
decoding code and decoders; the development import is verified here.  The only projection is the whole extraction on
the Mac (pilot report, which decides Mac against mixed).  "All in Kaggle" needs the measured hours of the complete
extraction.  Missing evidence refuses; a failed criterion gives the branch of §17.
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
from datetime import UTC, datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from awr.config import DATA_DIR  # noqa: E402
from awr.nowcast import receipts_nc as nc  # noqa: E402
from awr.nowcast import rehearsal as rh  # noqa: E402
from awr.nowcast import sat_extract as sx  # noqa: E402
from awr.nowcast import sat_latency as sl  # noqa: E402
from awr.nowcast import sat_pilot as sp  # noqa: E402

G0 = REPO / "results" / "phase8" / "g0"
KAGGLE_LIMIT_H = 27
KAGGLE_LIMIT_A3_H = 72
# The two development slots whose CLM and CTH come, in the catalogue, from two Meteosats: not a pair (annex G0,
# 2026-12-08).  This list, and no number, is what the import may leave exhausted.
MIXED_SLOTS = {
    "2021-02-11T09:30:00Z": {"CLM": "MSG2-SEVI-MSGCLMK-0100-0100-20210211093000.000000000Z-NA",
                             "CTH": "MSG4-SEVI-MSGCLTH-0100-0100-20210211093000.000000000Z-NA"},
    "2024-08-20T09:30:00Z": {"CLM": "MSG3-SEVI-MSGCLMK-0100-0100-20240820093000.000000000Z-NA",
                             "CTH": "MSG4-SEVI-MSGCLTH-0100-0100-20240820093000.000000000Z-NA"}}
# The seal of amendment A3, as pushed to the receipts repository.
A3 = {"document": "docs/nowcast_protocol_amendment_03.md",
      "manifest_sha256": "7ec84a5360d81d1a8c1542caea8051f058eaaae483cac553c603779da5af08ce",
      "commit": "4c559d867058bff8769f0369b32238cb4ead257d", "activity_id": 53618005567,
      "pushed_utc": "2026-12-07T22:45:15Z"}
A3_AUTHORITIES = ("digicert", "sectigo")
FIRST_START = datetime(2026, 12, 7, 16, 8, tzinfo=UTC)  # the first session of each place
START_SLACK = timedelta(minutes=10)
DECODERS = ("eccodes", "eccodeslib", "eccodes_c_library")
MAC_LIMIT_H = sp.MAC_LIMIT_H
P95_LIMIT_S = rh.SATELLITE_P95_LIMIT_S
A4_DOCUMENT = "docs/nowcast_protocol_amendment_04.md"
_LOG_LINE = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ) custody(: start$| pass )")
_RECONCILED = "custody: every part passes its SHA-256: reconciled"
_TIMED = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ) ")


class Refused(SystemExit):
    pass


def decide(*, live_p95_s: float, mac_projection_h: float, parity: bool | None = None, kaggle_h: float | None = None,
           mac_custody_h: float | None = None, kaggle_all_h: float | None = None,
           kaggle_limit_h: float = KAGGLE_LIMIT_H) -> str:
    """The table of §17.  Live p95 binds every branch; parity binds the two with Kaggle.  ``kaggle_limit_h``: 72 with
    amendment A3 accredited, 27 without."""
    if live_p95_s > P95_LIMIT_S:
        return "none"
    if mac_projection_h <= MAC_LIMIT_H:
        return "mac"
    if None in (parity, kaggle_h, mac_custody_h):
        raise Refused("the Mac exceeds 72 h: parity, Kaggle hours and Mac 2025+ hours are needed")
    if not parity:
        return "none"
    if kaggle_h <= kaggle_limit_h and mac_custody_h <= MAC_LIMIT_H:
        return "mixed"
    return "kaggle" if kaggle_all_h is not None and kaggle_all_h <= kaggle_limit_h else "none"


def _table_figures(values: dict) -> dict:
    """The figures section 17 reads: the partial-reading keys only say how much of the stretch stood behind the p95."""
    return {k: v for k, v in values.items() if k not in ("live_emissions", "live_min_emissions")}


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
        return "the mixed branch does not fit; the complete extraction measured in Kaggle fits under the Kaggle ceiling"
    if measured is None:
        return ("the mixed branch does not fit and there is no measured time of the complete extraction in Kaggle: "
                "'all in Kaggle' is not accredited, so section 17 gives its 'otherwise without satellite'")
    return "neither the mixed branch nor the complete extraction in Kaggle fits: no satellite"


def _log_rows(path: Path) -> list[dict]:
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
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def kaggle_log_hours(path: Path) -> float:
    """Duration of one Kaggle session: the last ``time`` (seconds since its start) of its log."""
    times = [float(r["time"]) for r in _log_rows(path) if "time" in r]
    if not times:
        raise Refused(f"{path}: no session time in this log; give end_utc and source")
    return max(times) / 3600


def log_versions(path: Path) -> dict:
    """The decoders a session says it ran: the ``versions:`` line of the kernel, or what pip installed."""
    text = "".join(str(r.get("data", "")) for r in _log_rows(path))
    said = [json.loads(found) for found in re.findall(r"^versions: (\{[^}\n]*\})", text, re.MULTILINE)]
    if said:
        if any(v != said[0] for v in said):
            raise Refused(f"{path}: two different lines of versions")
        return said[0]
    installed = re.findall(r"Successfully installed [^\n]*?\beccodes-(\d[\w.]*)", text)
    return {"eccodes": installed[-1]} if installed else {}


def session_logs(path: Path) -> list[Path]:
    return [Path(s["log"]) for s in json.loads(Path(path).read_text())["sessions"] if s.get("log")]


def mismatch_logged(slot: str, logs: list[Path]) -> bool:
    """Some session says it refused the pair of ``slot`` for its platforms."""
    line = re.compile(rf"^failed {re.escape(slot)}: stage=pair type=PlatformMismatch\b", re.MULTILINE)
    return any(line.search("".join(str(r.get("data", "")) for r in _log_rows(log))) for log in logs)


def read_sessions(path: Path) -> tuple[list[dict], dict[str, str]]:
    """``(sessions, {name: sha256 of every log})``: all the extraction sessions of the three places, with their start,
    end, hours, code commit and decoders."""
    base = Path(path)
    out, digests = [], {}
    for number, given in enumerate(json.loads(base.read_text())["sessions"]):
        part, start = given.get("part"), sl.parse(given["start_utc"])
        what = f"session {number} (place {part})"
        if part not in (1, 2, 3) or not re.fullmatch(r"[0-9a-f]{7,40}", str(given.get("commit"))):
            raise Refused(f"{what}: place 1, 2 or 3 and the commit of its code")
        durations, versions = [], {}
        if given.get("log"):
            log = Path(given["log"])
            durations.append(kaggle_log_hours(log))
            versions = log_versions(log)
            if any(str(r.get("data", "")).startswith("parity: ") for r in _log_rows(log)):
                raise Refused(f"{what}: a parity session does not count")
            digests[f"kaggle_log_{part}_{number}"] = hashlib.sha256(log.read_bytes()).hexdigest()
        if given.get("end_utc"):
            if not given.get("source"):
                raise Refused(f"{what}: end_utc needs its source")
            durations.append((sl.parse(given["end_utc"]) - start).total_seconds() / 3600)
        if not durations or min(durations) < 0:
            raise Refused(f"{what}: no duration (a log, or end_utc and source)")
        stated = given.get("versions")
        if stated and versions and any(versions.get(k, v) != v for k, v in stated.items()):
            raise Refused(f"{what}: the versions given are not those of its log")
        if not versions:
            if not stated or not given.get("versions_source"):
                raise Refused(f"{what}: its log does not say the versions; give versions and versions_source")
            versions = stated
        if not versions.get("eccodes"):
            raise Refused(f"{what}: no eccodes version")
        hours = max(durations)
        out.append({"part": part, "start_utc": sl.iso(start), "end_utc": sl.iso(start + timedelta(hours=hours)),
                    "hours": hours, "commit": given["commit"], "versions": versions,
                    "versions_source": given.get("versions_source") or "log of the session",
                    "source": given.get("source") or "log of the session"})
    out.sort(key=lambda s: (s["part"], s["start_utc"]))
    for part in (1, 2, 3):
        mine = [s for s in out if s["part"] == part]
        if not mine or abs(sl.parse(mine[0]["start_utc"]) - FIRST_START) > START_SLACK:
            raise Refused(f"place {part}: its first session, started {sl.iso(FIRST_START)}, is not listed")
        if any(a["end_utc"] > b["start_utc"] for a, b in zip(mine, mine[1:], strict=False)):
            raise Refused(f"place {part}: two sessions overlap (one listed twice?)")
    return out, digests


def kaggle_hours(sessions: list[dict]) -> float:
    return max(sum(s["hours"] for s in sessions if s["part"] == part) for part in (1, 2, 3))


def decoding_at(commit: str) -> str:
    """The hash of the decoding code of a commit of this repository."""
    sources = []
    for name in ("satellite.py", "sat_extract.py"):
        found = nc.git(REPO, "cat-file", "blob", f"{commit}:awr/nowcast/{name}", check=False)
        if found.returncode:
            raise Refused(f"commit {commit}: no awr/nowcast/{name} in this repository")
        sources.append(found.stdout.decode())
    return sx.decoding_sha256(*sources)


def check_against_parity(sessions: list[dict], parity: dict) -> None:
    """Amendment A3.2: every session decoded and cropped with the code and the decoders whose parity is checked."""
    sides = parity.get("provenance") or {}
    kaggle, mac = sides.get("kaggle") or {}, sides.get("mac") or {}
    if not kaggle.get("decoding_sha256") or kaggle.get("decoding_sha256") != mac.get("decoding_sha256"):
        raise Refused("sat_parity.json does not say which decoding code it checked")
    for session in sessions:
        if decoding_at(session["commit"]) != kaggle["decoding_sha256"]:
            raise Refused(f"commit {session['commit']}: other decoding code than the one of the parity")
        for name in DECODERS:
            used = session["versions"].get(name)
            if used not in (None, "unknown") and used != (kaggle.get("versions") or {}).get(name):
                raise Refused(f"place {session['part']}: {name} {used} is not the one of the parity kernel")


def receipts_repo() -> Path:
    return Path(json.loads(nc.CONFIG_PATH.read_text())["local_path"]).expanduser()


def accredit_a3(activity: Path | None, first_end: str) -> dict:
    """Whether amendment A3 applies: ``{"applies", "limit_h", ...}`` with what shows it, or the reason it is not shown
    (then the ceiling stays at 27 h).  No request is made: the stamps, the working copy of the receipts repository and
    the activity event saved from GitHub are read."""
    try:
        if activity is None:
            raise ValueError("no GitHub activity event given (--activity)")
        repo, cfg = receipts_repo(), nc.Config.load(nc.CONFIG_PATH)
        manifest = "amendments/A3/manifest.json"
        digest = nc.file_sha256(repo / manifest)
        if digest != A3["manifest_sha256"]:
            raise ValueError("the manifest of A3 is not the sealed one")
        held = json.loads((repo / manifest).read_text())
        if held["files"]["nowcast_protocol_amendment_03.md"] != nc.file_sha256(REPO / A3["document"]):
            raise ValueError("the amendment on disk is not the sealed one")
        for key, path in (("preregistration_manifest_sha256", "preregistration/manifest.json"),
                          ("amendment_A1_manifest_sha256", "amendments/A1/manifest.json"),
                          ("amendment_A2_manifest_sha256", "amendments/A2/manifest.json")):
            if held[key] != nc.file_sha256(repo / path):
                raise ValueError(f"A3 was not sealed over this {path}")
        tsas = {tsa.name: tsa for tsa in cfg.tsas}
        gentimes, paths = {}, [manifest]
        for name in A3_AUTHORITIES:
            stamp = f"stamps/{name}/amendment_A3.tsr"
            response = (repo / stamp).read_bytes()
            if nc.verified_at_gentime(repo, tsas[name], response, digest) is None:
                raise ValueError(f"the {name} stamp of A3 does not verify")
            gentimes[name] = nc.timestamp_time(response, nc.openssl3())
            paths.append(stamp)
        for path in paths:
            pushed = nc.git(repo, "cat-file", "blob", f"{A3['commit']}:{path}", check=False)
            if pushed.returncode or pushed.stdout != (repo / path).read_bytes():
                raise ValueError(f"{path} is not in the pushed commit")
        remote = f"refs/remotes/{cfg.remote}/{cfg.branch}"
        if nc.git(repo, "merge-base", "--is-ancestor", A3["commit"], remote, check=False).returncode:
            raise ValueError("the commit of A3 is not in the remote branch")
        events = json.loads(Path(activity).read_text())
        events = events if isinstance(events, list) else [events]
        event = next((e for e in events if e.get("id") == A3["activity_id"]), None)
        if (event is None or event["after"] != A3["commit"] or event["activity_type"] not in nc.ACCEPTED_ACTIVITY
                or event["ref"] != f"refs/heads/{cfg.branch}"
                or sl.parse(event["timestamp"]) != sl.parse(A3["pushed_utc"])):
            raise ValueError("the activity event of the push is not there or does not match")
        latest = max([*(t.to_pydatetime() for t in gentimes.values()), sl.parse(event["timestamp"])])
        if latest >= sl.parse(first_end):
            raise ValueError(f"a stamp or the push is not earlier than the end of the first session ({first_end})")
    except (ValueError, KeyError, TypeError, AttributeError, OSError, nc.ReceiptsError) as error:
        return {"applies": False, "limit_h": KAGGLE_LIMIT_H, "reason": str(error)}
    return {"applies": True, "limit_h": KAGGLE_LIMIT_A3_H, "manifest_sha256": digest, "commit": A3["commit"],
            "gentimes": {name: sl.iso(t.to_pydatetime()) for name, t in gentimes.items()},
            "event": {k: event[k] for k in nc.ENTRY_FIELDS if k in event}, "first_session_end_utc": first_end}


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


def live_p95(path: Path, min_emissions: int | None = None) -> float:
    """``satellite_p95_s`` of a ``phase8_rehearsal.py check`` over its 48 emissions, less the slots it lists as refused
    for low RAM (amendment A4.2: at most 2 of them, and then the check has to be passed and both stamps of A4 have to
    verify).  With ``min_emissions`` (operational reading, partial stretch) the check may stand on any number of
    timed emissions from that minimum up to those of the full stretch, and need not be passed unless it lists slots."""
    return _live_read(path, min_emissions)[0]


def live_emissions(path: Path, min_emissions: int | None = None) -> int:
    """The number of emissions with a satellite time that ``live_p95`` stood on."""
    return _live_read(path, min_emissions)[1]


def _live_read(path: Path, min_emissions: int | None, raw: bytes | None = None) -> tuple[float, int]:
    """``raw``: the bytes of the check already read, so that figures and digest come from one reading."""
    if min_emissions is not None and (type(min_emissions) is not int or min_emissions < 1):
        raise Refused(f"the minimum of emissions has to be an integer of at least 1, not {min_emissions!r}")
    check = json.loads(Path(path).read_text() if raw is None else raw)
    found, accepted = check["criteria"]["latencies"], check.get("accepted_low_ram_slots", [])
    if (not isinstance(accepted, list) or not all(isinstance(s, str) for s in accepted)
            or len(accepted) > rh.LOW_RAM_ACCEPTED or len(set(accepted)) != len(accepted)):
        raise Refused(f"{path}: at most {rh.LOW_RAM_ACCEPTED} different slots refused for low RAM")
    emissions = rh.SLOTS - len(accepted)
    seen = found.get("emissions_with_satellite_time")
    if min_emissions is None:
        fits = seen == emissions
    else:
        fits = type(seen) is int and min_emissions <= seen <= emissions
    if not fits or found.get("satellite_p95_s") is None:
        raise Refused(f"{path}: not a stretch of {emissions} emissions with a satellite time"
                      if min_emissions is None else
                      f"{path}: not between {min_emissions} and {emissions} emissions with a satellite time")
    if accepted:
        if check.get("passed") is not True:
            raise Refused(f"{path}: a stretch reduced under amendment A4 needs a passed check")
        try:
            stretch = rh._slots_from(rh.live._t0_of(str(check["first"])))
        except (KeyError, ValueError):
            raise Refused(f"{path}: no first slot of the stretch") from None
        if check.get("last") != stretch[-1] or not set(accepted) <= set(stretch):
            raise Refused(f"{path}: the accepted slots are not of the {rh.SLOTS} of its stretch")
        try:
            rh.amendment_sealed(receipts_repo(), nc.Config.load(nc.CONFIG_PATH), REPO / A4_DOCUMENT, "A4")
        except (nc.ReceiptsError, OSError, ValueError, KeyError) as error:
            raise Refused(f"{path}: it accepts slots under amendment A4, which does not verify: {error}") from None
    return float(found["satellite_p95_s"]), seen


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


def check_resolved(data_dir: Path, logs: list[Path]) -> dict:
    """Every development slot resolved, or ``Refused``.  An exhausted slot of ``MIXED_SLOTS`` counts as resolved if only
    bad-pair failures gave it up and one of the session ``logs`` names the platform mismatch; those accepted are
    returned with their two ids.  Reads the development manifest and index and the logs; of the parts, only their
    size."""
    _check_names(sx.manifest_entries(data_dir, "dev"))
    parts = sx.valid_parts(data_dir, "dev")
    found = sx.coverage(data_dir, "dev", sx.slots(*sx.window("dev")), parts)
    exhausted, mixed = found.get("exhausted", []), {}
    for slot in sorted(set(exhausted) & set(MIXED_SLOTS)):
        seen = sx.read_index(sx.index_root(data_dir, "dev") / f"{slot[:7]}.jsonl", parts)[slot]
        if not seen["failed"] and seen["failed_hard"] >= sx.MAX_HARD and mismatch_logged(slot, logs):
            mixed[slot] = MIXED_SLOTS[slot]
    if found.get("pending") or len(exhausted) > len(mixed):
        raise Refused(f"development import incomplete: {len(found.get('pending', []))} slots pending, "
                      f"{len(exhausted) - len(mixed)} exhausted")
    return mixed


def verify_dev(data_dir: Path, logs: list[Path] = ()) -> dict:
    """The imported development extraction: every slot resolved and every part passing its SHA-256.  Names, periods and
    links of all the parts are checked before any of them is touched.  Reads the development side only and writes
    nothing, so the custody extraction may keep running.  Returns what :func:`check_resolved` accepted."""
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
    mixed = check_resolved(data_dir, logs)
    bad = 0
    for name in present:
        with os.fdopen(_open_dev(data_dir, name), "rb") as fh:
            bad += hashlib.sha256(fh.read()).hexdigest() != entries[name]["sha256"]
    if bad:
        raise Refused(f"development import: {bad} parts fail their SHA-256")
    return mixed


def measure(args: argparse.Namespace) -> dict:
    sources, inputs, extra = {}, {}, {}

    def read(name: str, path: Path) -> Path:
        if not Path(path).is_file():
            raise Refused(f"missing evidence ({name}): {path}")
        inputs[name] = hashlib.sha256(Path(path).read_bytes()).hexdigest()
        sources[name] = str(path)
        return Path(path)

    minimum = getattr(args, "live_min_emissions", None)
    if not Path(args.rehearsal_check).is_file():
        raise Refused(f"missing evidence (rehearsal_check): {args.rehearsal_check}")
    raw = Path(args.rehearsal_check).read_bytes()  # one reading: digest, p95 and count are of these bytes
    inputs["rehearsal_check"], sources["rehearsal_check"] = hashlib.sha256(raw).hexdigest(), str(args.rehearsal_check)
    p95, seen = _live_read(args.rehearsal_check, minimum, raw)
    values: dict = {"live_p95_s": p95}
    if minimum is not None:
        values["live_emissions"], values["live_min_emissions"] = seen, minimum
    pilot = json.loads(read("pilot_report", args.g0 / "pilot_report.json").read_text())
    values["mac_projection_h"] = float(pilot["projection"]["hours_worst"])
    if values["live_p95_s"] <= P95_LIMIT_S and values["mac_projection_h"] > MAC_LIMIT_H:
        parity = json.loads(read("sat_parity", args.g0 / "sat_parity.json").read_text())
        values["parity"] = parity["pass"] is True
        if not args.sessions:
            raise Refused("--sessions is needed: every extraction session of the three places")
        sessions, digests = read_sessions(read("sessions", args.sessions))
        inputs.update(digests)
        check_against_parity(sessions, parity)
        values["kaggle_h"] = kaggle_hours(sessions)
        a3 = accredit_a3(read("activity", args.activity) if args.activity else None,
                         min(s["end_utc"] for s in sessions))
        values["kaggle_limit_h"] = a3["limit_h"]
        extra = {"sessions": sessions, "a3": a3}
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
        mixed = args.verify(args.data_dir, session_logs(args.sessions))
        if mixed:
            extra["mixed_platform_slots"] = mixed
        sources["dev_import"] = "verified: every slot resolved, every part passes its SHA-256"
    return {"values": values, "sources": sources, "inputs_sha256": inputs, **extra}


def verify_record(record: dict, g0: Path, data_dir: Path) -> None:
    """A ``sat_branch.json`` as G0 accepts it: everything is measured again from the files it cites (A3 included), the
    development index of ``data_dir`` is still complete and gives, with the session logs, the same mixed-platform slots,
    and the branch follows from that by section 17.  Raises ``ValueError``."""
    try:
        sources, values = record["sources"], record["values"]
        stated = "custody_log" not in sources
        again = measure(argparse.Namespace(
            g0=g0, rehearsal_check=Path(sources["rehearsal_check"]), sessions=sources.get("sessions"),
            activity=sources.get("activity"), live_min_emissions=values.get("live_min_emissions"), custody_log=sources.get("custody_log"),
            mac_hours=values.get("mac_custody_h") if stated else None, mac_source=sources.get("mac_custody_h"),
            kaggle_all_hours=values.get("kaggle_all_h") if sources.get("kaggle_all_h") else None,
            kaggle_all_source=sources.get("kaggle_all_h"), data_dir=None, verify=lambda data_dir, logs: None))
        if "dev_import" in again["sources"] and not sources.get("dev_import"):
            raise ValueError("the development import is not verified")
        for name in sorted(set(record["inputs_sha256"]) | set(again["inputs_sha256"])):
            digest = record["inputs_sha256"].get(name)
            if name != "custody_log" and again["inputs_sha256"].get(name) != digest:  # that log may have grown
                raise ValueError(f"{name} differs from what the branch was decided with")
        figures = again["values"]
        if ("live_emissions" in values or "live_min_emissions" in values) and not all(
                type(values.get(k)) is int and values.get(k) == figures.get(k)
                for k in ("live_emissions", "live_min_emissions")):
            raise ValueError("the emissions of the partial reading are not those of the check")
        if set(figures) != set(values) or any(not math.isclose(figures[k], values[k]) for k in figures):
            raise ValueError("the figures of the branch are not those of the files it cites")
        if (again.get("sessions"), again.get("a3")) != (record.get("sessions"), record.get("a3")):
            raise ValueError("the sessions or amendment A3 are not as recorded")
        mixed = {}
        if "dev_import" in again["sources"]:  # the session logs are those whose SHA-256 was just compared
            mixed = check_resolved(Path(data_dir), session_logs(sources["sessions"]))
        if record.get("mixed_platform_slots", {}) != mixed:
            raise ValueError("the mixed-platform slots of the record are not those of the index and the session logs")
        if decide(**_table_figures(figures)) != record["branch"]:
            raise ValueError(f"section 17 does not give the branch {record['branch']!r} from those figures")
    except (KeyError, TypeError, OSError, Refused) as error:
        raise ValueError(f"the branch cannot be reproduced: {error!r}") from None


def main(argv: list[str] | None = None, *, verify=verify_dev) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--rehearsal-check", type=Path, required=True)
    p.add_argument("--sessions", type=Path, help="every extraction session of the three Kaggle places")
    p.add_argument("--activity", type=Path, help="GitHub activity of the receipts repository, for amendment A3")
    p.add_argument("--live-min-emissions", type=int, help="partial stretch: accept the check from this many timed emissions")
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
    branch = decide(**_table_figures(found["values"]))
    result = {"date": datetime.now(UTC).strftime("%Y-%m-%d"), "branch": branch,
              "reason": explain(found["values"], branch),
              "limits": {"kaggle_h": found["values"].get("kaggle_limit_h"), "mac_h": MAC_LIMIT_H,
                         "live_p95_s": P95_LIMIT_S}, **found}
    args.g0.mkdir(parents=True, exist_ok=True)
    (args.g0 / "sat_branch.json").write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())

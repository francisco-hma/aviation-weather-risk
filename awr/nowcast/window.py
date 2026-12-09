"""The prospective opening of the nowcast window, gate G6 (protocol 13 to 15; amendments A1 and A2): calendar,
guards, the window inventory, the verification of the receipts and the reproduction audit.

Labels are read only by ``scripts/phase8_open_window.py`` and only with an :class:`Order`, which exists only after
:func:`reserve` (or :func:`reopen`) wrote ``window_opened.json``; those need the calendar condition and the recorded
authorisation of the author.  The record and its lock live beside the shared state of the window, under
``$AWR_DATA_DIR/phase8/window_opening/``, so that two checkouts cannot open it twice.  It is never deleted.

**The record of the rules** (``window/rules.json`` of the receipts repository, :data:`RULES`) is written after the
milestones of protocol 15.3, stamped by every authority (``window/rules.<tsa>.tsr``) and pushed.  It pins the frozen
choices, G3, the TAF protocol, the window inventory, documents, code, artefact, P5, the receipts destination with
its authorities and chains, and the provider versions.  **Day 0 is derived from it**: the first emission of that
artefact whose ``t_cut`` is later than the ``genTime`` of every one of those stamps.  When it is fixed
(:func:`fix_day0`), ``window_day0.json`` keeps that manifest and its stamps: that anchor holds the calendar even if
the index of its day is later refused, which only leaves those emissions out of the evidence.

Later changes enter only as annexes pushed to the receipts repository, each with ``approved_by`` and ``date``:
``annexes/chains/*.json`` (``authority, version, ca_file, untrusted, ca_sha256, untrusted_sha256``; amendment A2.2)
and ``annexes/providers/*.json`` (``provider`` in ifs, gefs, satellite; ``version``; ``from``).

Files of ``results/phase8`` the guard reads (the coordinator writes or fixes, and commits them):

* ``frozen_choices.json`` and ``g3.json``;
* ``window_day0.json``, written once by ``--fix-day0``: ``{"schema": "awr-phase8-day0-v3", "day0", "rules_sha256",
  "manifest_sha256", "manifest", "stamps": {authority: base64}}``;
* ``g6_authorization.json``: ``{"gate": "G6", "authorized": true, "authorized_by", "phrase" (the words of the
  author), "date", "day0_sha256"}``.  As the G4 record, it carries no signature of identity.

Verification reads manifests, inputs and stamps, never a label.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from awr.config import DATA_DIR
from awr.custody import PROSPECTIVE_ONLY
from awr.nowcast import evaluate, live, opening
from awr.nowcast import receipts_nc as nc
from awr.nowcast import rehearsal as rh
from awr.nowcast.custody import REPO, RESULTS
from awr.nowcast.opening import OpeningRefused
from awr.nowcast.tramo import CUT_DELAY, utc

WEEKS = 46
LENGTH = pd.Timedelta(days=7 * WEEKS)  # 322 days
MATURATION = pd.Timedelta(hours=6) + pd.Timedelta(days=3)
SLOTS_PER_BLOCK, MIN_SEALED, MIN_USABLE = 336, 100, 30
AUDIT_SEED = 20261201
TOLERANCE = 1e-6
DESCRIPTIVE_IN_WINDOW = ("S3.", "S5.", "S6.", "S7.", "S11.")  # S8 exists only in the test (protocol 15.4)
FAMILIES = {"principal": ("holm", 6), "secondary": ("bh", 108)}  # H1-H6; 72 seals, S1, S2, S4, S9, S10 and TAF
SCHEMA = "awr-phase8-day0-v3"
RULES_SCHEMA = "awr-phase8-window-rules-v1"
RULES = "window/rules.json"
TAF_PROTOCOL = "docs/taf_nowcast_protocol.md"
REAL_AUTHORITIES = {"digicert", "sectigo"}  # amendment A2.1
CHAIN_FIELDS = ("ca_file", "untrusted", "ca_sha256", "untrusted_sha256")
PROVIDERS = ("ifs", "gefs", "satellite")
OPEN_STATUSES = ("reserved", "cases_sealed", "labels_read")
DOCUMENTS = {"protocol_sha256": "docs/nowcast_protocol.md",
             "amendment_01_sha256": "docs/nowcast_protocol_amendment_01.md",
             "amendment_02_sha256": "docs/nowcast_protocol_amendment_02.md",
             "amendment_03_sha256": "docs/nowcast_protocol_amendment_03.md",
             "amendment_04_sha256": "docs/nowcast_protocol_amendment_04.md",
             "annex_t10_sha256": "docs/nowcast_protocol_annex_t10.md",
             "annex_g0_sha256": "docs/nowcast_protocol_annex_g0.md"}
REQUIRED_CODE = (
    "awr/nowcast/window.py", "scripts/phase8_open_window.py", "scripts/phase8_open_test.py",
    "awr/nowcast/evaluate.py", "awr/nowcast/opening.py", "awr/nowcast/verification.py", "awr/significance.py",
    "awr/contrasts.py", "awr/nowcast/labels.py", "awr/nowcast/metar_text.py", "awr/nowcast/refs.py",
    "awr/nowcast/solar.py", "awr/nowcast/tramo.py", "awr/nowcast/asof.py", "awr/nowcast/live.py",
    "awr/nowcast/receipts_nc.py", "awr/nowcast/rehearsal.py", "awr/nowcast/gentime.py", "awr/sources/metar.py",
    "awr/nowcast/taf.py",
    "awr/crosswind.py", "awr/crosswind_spain.py", "awr/fog.py", "awr/runways.py", "awr/custody.py",
)


# --------------------------------------------------------------------------- calendar
@dataclass(frozen=True)
class Calendar:
    """``anchor`` = 00:00 UTC of the date of the t0 of day 0; the window is t0 in [day 0, anchor + 322 days)."""

    first: pd.Timestamp  # t0 of day 0
    anchor: pd.Timestamp
    end: pd.Timestamp  # exclusive
    matures: pd.Timestamp  # nothing is opened before

    def holds(self, t0: pd.Timestamp) -> bool:
        return self.first <= t0 < self.end

    def block(self, t0: pd.Timestamp) -> int:
        return int((t0 - self.anchor) // pd.Timedelta(days=7))

    def label_dates(self) -> tuple:
        """The UTC days the IEM download covers: from the day before day 0 to the last t_k of the window."""
        return (self.first - pd.Timedelta(days=1)).date(), (self.end - live.STEP + pd.Timedelta(hours=6)).date()


def calendar(day0: str) -> Calendar:
    first = live._t0_of(day0)
    if first.minute not in (20, 50):
        raise OpeningRefused(f"day 0 {day0!r} is not a slot")
    anchor = first.normalize()
    return Calendar(first, anchor, anchor + LENGTH, anchor + LENGTH + MATURATION)


def blocks(cal: Calendar, sealed_t0: list) -> pd.DataFrame:
    """Sealed emissions per seven-day block by t0; usable with 100 of 336."""
    n = np.bincount([cal.block(t) for t in sealed_t0], minlength=WEEKS) if sealed_t0 else np.zeros(WEEKS, int)
    return pd.DataFrame({"block": range(WEEKS), "sealed": n[:WEEKS], "of": SLOTS_PER_BLOCK,
                         "usable": n[:WEEKS] >= MIN_SEALED})


# --------------------------------------------------------------------------- the window inventory
def inventory(rivals: dict) -> list[dict]:
    """The closed window inventory: the test contrasts without S8, S3, S5, S6, S7 and S11 descriptive, the 72 seals
    in the BH family and N* - TAF per hazard."""
    out = []
    for c in evaluate.contrasts(rivals):
        if c["id"].startswith("S8."):
            continue
        family = c["family"]
        if c["id"].startswith(DESCRIPTIVE_IN_WINDOW):
            family = "descriptive"
        elif family.startswith("seals_"):
            family = "secondary"
        na = None if _daily_b_live(c) else c["na"]
        out.append({**c, "family": family, "na": na})
    out += [evaluate._entry(f"TAF.{hazard}", "secondary", hazard, "TAF") for hazard in evaluate.HAZARDS]
    for family, (_, size) in FAMILIES.items():
        found = sum(c["family"] == family for c in out)
        if found != size:
            raise AssertionError(f"{family}: {found} contrasts, the family has {size}")
    return out


def _daily_b_live(c: dict) -> bool:
    """Fog D_B at LEMD and LEMG exists live (the N7 candidate; protocol 13.3)."""
    return (c["hazard"] == "fog" and c["comparator"] == "D_B" and c["where"].get("icao") in PROSPECTIVE_ONLY)


def not_applicable(frozen: dict, contrasts: list[dict]) -> dict[str, str]:
    known = {c["id"]: c for c in contrasts}
    na = evaluate.not_applicable(frozen["n_star_rung"], frozen["models"], frozen["satellite"]["branch"] != "none")
    return {cid: why for cid, why in na.items() if cid in known and not _daily_b_live(known[cid])}


# --------------------------------------------------------------------------- guards
@dataclass(frozen=True)
class Paths:
    results: Path
    repo: Path  # base of the code and document pins
    data_dir: Path
    config: Path

    @property
    def frozen(self) -> Path:
        return self.results / "frozen_choices.json"

    @property
    def day0(self) -> Path:
        return self.results / "window_day0.json"

    @property
    def g6(self) -> Path:
        return self.results / "g6_authorization.json"

    @property
    def g3(self) -> Path:
        return self.results / "g3.json"

    @property
    def opened(self) -> Path:
        return self.work / "window_opened.json"

    @property
    def out(self) -> Path:
        return self.results / "window"

    @property
    def work(self) -> Path:
        return self.data_dir / "phase8/window_opening"

    @property
    def receipts(self) -> Path:
        return self.data_dir / "phase8/receipts_repo"


REAL = Paths(RESULTS, REPO, DATA_DIR, nc.CONFIG_PATH)


def check_paths(paths: Paths) -> None:
    """Either the real layout or a wholly synthetic one."""
    if paths == REAL:
        return
    for name in ("results", "data_dir"):
        if Path(getattr(paths, name)).resolve() == Path(getattr(REAL, name)).resolve():
            raise OpeningRefused(f"{name} is the real one in a layout that is not the real one")


def receipts_binding(cfg: nc.Config) -> dict:
    """What the rules record holds of the destination and its authorities (the chain in force)."""
    return {"owner": cfg.owner, "repo": cfg.repo, "branch": cfg.branch, "api_base": cfg.api_base,
            "tsas": {t.name: {"url": t.url, "chain_version": t.chain_version,
                              **{k: getattr(t, k) for k in CHAIN_FIELDS}} for t in cfg.tsas}}


def _documents_off_the_freeze(paths: Paths, frozen: dict) -> list[str]:
    """The amendments and annexes of this checkout that are not the ones the freeze (and so G3) pinned."""
    pinned = frozen["amendments_sha256"]
    return [f"document {name} is not the one of the freeze" for name in opening.AMENDMENTS
            if pinned.get(name) != opening.sha(paths.repo / name)]


def inventory_sha256(rivals: dict) -> str:
    return hashlib.sha256(json.dumps([inventory(rivals), FAMILIES], sort_keys=True).encode()).hexdigest()


def pins(paths: Paths, cfg: nc.Config) -> dict:
    """The rules record as this checkout gives it.  The coordinator adds ``artifact_spec``, ``artefact_sha256``,
    ``fog_descriptive`` (P5) and ``providers`` {ifs, gefs, satellite: version}."""
    frozen = opening.read_json(paths.frozen, "frozen_choices.json")
    if off := _documents_off_the_freeze(paths, frozen):
        raise OpeningRefused(f"the rules cannot be written; {off}")
    return {
        "schema": RULES_SCHEMA, "frozen_sha256": opening.sha(paths.frozen), "g3_sha256": opening.sha(paths.g3),
        "taf_protocol_sha256": opening.sha(paths.repo / TAF_PROTOCOL),
        "inventory_sha256": inventory_sha256(frozen["rival"]),
        **{key: opening.sha(paths.repo / name) for key, name in DOCUMENTS.items()},
        "code_sha256": {name: opening.sha(paths.repo / name) for name in REQUIRED_CODE},
        "receipts": receipts_binding(cfg),
    }


def _check_rules_artefact(paths: Paths, content: Mapping) -> None:
    frozen, frozen_sha = opening._record(paths.frozen, "frozen_choices.json")
    spec = frozen.get("live_artifact")
    if (not isinstance(spec, str) or not spec or content.get("artifact_spec") != spec
            or content.get("artefact_sha256") != frozen_sha):
        raise OpeningRefused("the rules name an artefact other than the live artefact of the freeze")


def seal_rules(paths: Paths, cfg: nc.Config, content: Mapping, *, post=None) -> list[str]:
    """Write the rules record in the receipts working copy and ask every authority for its stamp, over those bytes.
    Returns the files the coordinator commits and pushes.  The only function here that sends anything."""
    path = paths.receipts / RULES
    _check_rules_artefact(paths, content)
    data = live._bytes(dict(content))
    if not path.is_file():
        live._write(path, data, immutable=True)
    elif path.read_bytes() != data:
        raise OpeningRefused(f"{path} exists with other rules")
    digest, out = nc.file_sha256(path), [RULES]
    for tsa in cfg.tsas:
        stamp = rules_stamp(tsa.name)
        if not (paths.receipts / stamp).is_file():
            response = nc.request_timestamp(digest, tsa.url, post or nc.http_post, nc.openssl3())
            if nc.verified_at_gentime(paths.receipts, tsa, response, digest) is None:
                raise OpeningRefused(f"the {tsa.name} stamp of the rules does not verify")
            live._write(paths.receipts / stamp, response, immutable=True)
        out.append(stamp)
    return out


def rules_stamp(tsa: str) -> str:
    return f"window/rules.{tsa}.tsr"


def annexes(repo: Path, kind: str, commit: str | None = None) -> list[tuple[str, dict]]:
    """The approved annexes of ``kind``: of the working copy, or all and only those of ``commit``."""
    if commit is None:
        found = {p.relative_to(repo).as_posix(): p.read_bytes()
                 for p in sorted(Path(repo).glob(f"annexes/{kind}/*.json"))}
    else:
        names = nc.git(repo, "ls-tree", "--name-only", commit, f"annexes/{kind}/").stdout.decode().splitlines()
        found = {name: nc.git(repo, "cat-file", "blob", f"{commit}:{name}").stdout
                 for name in sorted(names) if name.endswith(".json")}
    out = []
    for name, data in found.items():
        try:
            doc = json.loads(data)
            approved = str(doc.get("approved_by") or "").strip() and str(doc.get("date") or "").strip()
        except (ValueError, AttributeError):
            raise OpeningRefused(f"annex {name} is malformed") from None
        if not approved:
            raise OpeningRefused(f"annex {name} is not approved and dated")
        out.append((name, doc))
    return out


def check_config(paths: Paths, cfg: nc.Config, bound: Mapping) -> None:
    """Destination and authorities are those of the rules record; a chain other than the initial one only with its
    approved annex, and the initial one is never removed."""
    now = receipts_binding(cfg)
    bad = [key for key in ("owner", "repo", "branch", "api_base") if now[key] != bound[key]]
    if set(now["tsas"]) != set(bound["tsas"]):
        bad.append("authorities")
    elif paths == REAL and set(bound["tsas"]) != REAL_AUTHORITIES:
        bad.append("authorities of amendment A2")
    approved = annexes(paths.receipts, "chains")
    for tsa in cfg.tsas:
        if tsa.name not in bound["tsas"]:
            continue
        initial = bound["tsas"][tsa.name]
        allowed = {(initial["chain_version"], *(initial[k] for k in CHAIN_FIELDS))}
        allowed |= {(a["version"], *(a[k] for k in CHAIN_FIELDS)) for _, a in approved if a["authority"] == tsa.name}
        used = [(tsa.chain_version, *(getattr(tsa, k) for k in CHAIN_FIELDS)),
                *((e["version"], *(e[k] for k in CHAIN_FIELDS)) for e in tsa.extra_chains)]
        if tsa.url != initial["url"] or set(used) - allowed:
            bad.append(f"{tsa.name}: a URL or chain without an approved annex")
        if (initial["chain_version"], *(initial[k] for k in CHAIN_FIELDS)) not in used:
            bad.append(f"{tsa.name}: the initial chain was removed")
    if bad:
        raise OpeningRefused(f"the receipts configuration is not that of the rules record: {bad}")


def rules_sealed_at(repo: Path, cfg: nc.Config) -> pd.Timestamp:
    """The latest ``genTime`` among the stamps of the rules record; every authority must have one that verifies."""
    digest, times = nc.file_sha256(repo / RULES), []
    for tsa in cfg.tsas:
        path = repo / rules_stamp(tsa.name)
        response = path.read_bytes() if path.is_file() else None
        if response is None or nc.verified_at_gentime(repo, tsa, response, digest) is None:
            raise OpeningRefused(f"the rules record has no verified {tsa.name} stamp")
        times.append(nc.timestamp_time(response, nc.openssl3()))
    return max(times)


def first_emission(repo: Path, sealed_at: pd.Timestamp, artefact_sha256: str) -> str | None:
    """The first emission in ``repo`` of the frozen artefact whose ``t_cut`` is after the rules record was sealed."""
    for path in sorted(Path(repo).glob("manifest/*/*.json")):
        slot = f"{path.parent.name}T{path.stem}"
        if live._t0_of(slot) - CUT_DELAY > sealed_at and json.loads(path.read_bytes())["hashes"][
                "artefact"] == artefact_sha256:
            return slot
    return None


def check_rules(paths: Paths, cfg: nc.Config) -> tuple[dict, dict, str, pd.Timestamp]:
    """``(rules, frozen choices, SHA-256 of the rules, when they were sealed)``.  The confirmatory rules of the window
    are those stamped before day 0 (protocols 15.3 and 19).  No request is made."""
    check_paths(paths)
    frozen, frozen_sha = opening._record(paths.frozen, "frozen_choices.json")
    g3, g3_sha = opening._record(paths.g3, "G3 record")
    rules, rules_sha = opening._record(paths.receipts / RULES, "rules record")
    bad = []
    try:
        if rules["schema"] != RULES_SCHEMA:
            bad.append("schema")
        if rules["frozen_sha256"] != frozen_sha:
            bad.append("frozen_choices.json is not the one of the rules")
        if (rules["g3_sha256"] != g3_sha or g3.get("gate") != "G3" or g3.get("passed") is not True
                or g3.get("frozen_sha256") != frozen_sha):
            bad.append("G3 did not pass these frozen choices")
        if not (paths.repo / TAF_PROTOCOL).is_file() or opening.sha(paths.repo / TAF_PROTOCOL) != rules[
                "taf_protocol_sha256"]:
            bad.append("the TAF protocol is not the sealed one")
        for key in ("n_star_rung", "models", "satellite"):
            frozen[key]
        if rules["inventory_sha256"] != inventory_sha256(frozen["rival"]):
            bad.append("window inventory")
        if type(rules["fog_descriptive"]) is not bool:
            bad.append("fog_descriptive (P5) is not decided")
        if not rules["artifact_spec"] or not rules["artefact_sha256"]:
            bad.append("artefact")
        elif rules["artifact_spec"] != frozen["live_artifact"] or rules["artefact_sha256"] != frozen_sha:
            bad.append("artefact is not the live artefact of the freeze")
        if any(not str(rules["providers"][name]).strip() for name in PROVIDERS):
            bad.append("providers")
        bad += [key for key, name in DOCUMENTS.items() if rules[key] != opening.sha(paths.repo / name)]
        bad += _documents_off_the_freeze(paths, frozen)
        bad += [f"code {name}" for name in REQUIRED_CODE
                if rules["code_sha256"].get(name) != opening.sha(paths.repo / name)]
        if not bad:
            check_config(paths, cfg, rules["receipts"])
            sealed_at = rules_sealed_at(paths.receipts, cfg)
    except (KeyError, TypeError, ValueError, AttributeError, OSError) as error:
        raise OpeningRefused(f"the rules record is malformed: {error!r}") from None
    if bad:
        raise OpeningRefused(f"window opening refused; {sorted(bad)}")
    return rules, frozen, rules_sha, sealed_at


def _check_anchor(paths: Paths, cfg: nc.Config, record: Mapping, rules: Mapping, sealed_at: pd.Timestamp) -> None:
    """The record holds the emission of day 0 itself: its manifest, of the frozen artefact, with ``t_cut`` after the
    rules and a stamp of an authority over those bytes; and the working copy has no earlier one."""
    try:
        data = record["manifest"].encode()
        digest, doc = live._sha(data), json.loads(data)
        slot = record["day0"]
        if (digest != record["manifest_sha256"] or live.slot_key(utc(doc["t0"])) != slot
                or doc["hashes"]["artefact"] != rules["artefact_sha256"]):
            raise OpeningRefused("the anchored manifest is not the emission of day 0 by the frozen artefact")
        first = first_emission(paths.receipts, sealed_at, rules["artefact_sha256"])
        if live._t0_of(slot) - CUT_DELAY <= sealed_at or (first is not None and first < slot):
            raise OpeningRefused(f"day 0 is {first}, the first emission after the sealed rules, not {slot}")
        for tsa in cfg.tsas:
            if tsa.name in record["stamps"]:
                response = base64.b64decode(record["stamps"][tsa.name])
                if (nc.verified_at_gentime(paths.receipts, tsa, response, digest) is not None
                        and nc.timestamp_time(response, nc.openssl3()) > sealed_at):
                    return
    except (KeyError, TypeError, ValueError, AttributeError, OSError) as error:
        raise OpeningRefused(f"the day-0 record is malformed: {error!r}") from None
    raise OpeningRefused("the emission of day 0 has no verified stamp in its record")


def fix_day0(paths: Paths, cfg: nc.Config) -> str:
    """Write ``window_day0.json`` once, after the first emission that follows the sealed rules is stamped."""
    rules, _, rules_sha, sealed_at = check_rules(paths, cfg)
    if paths.day0.exists():
        raise OpeningRefused(f"day 0 is already fixed ({paths.day0})")
    slot = first_emission(paths.receipts, sealed_at, rules["artefact_sha256"])
    if slot is None:
        raise OpeningRefused("no emission of the frozen artefact after the rules record: the window has no day 0")
    relative = live._relative("manifest", slot)
    data = (paths.receipts / relative).read_bytes()
    stamps = {t.name: base64.b64encode((paths.receipts / nc.stamp_rel(relative, t.name)).read_bytes()).decode()
              for t in cfg.tsas if (paths.receipts / nc.stamp_rel(relative, t.name)).is_file()}
    record = {"schema": SCHEMA, "day0": slot, "rules_sha256": rules_sha, "manifest_sha256": live._sha(data),
              "manifest": data.decode(), "stamps": stamps}
    _check_anchor(paths, cfg, record, rules, sealed_at)
    opening._publish_new(paths.day0, record)
    return slot


def check_day0(paths: Paths, cfg: nc.Config) -> tuple[dict, dict, str]:
    """``(day 0 and its rules, frozen choices, SHA-256 of the day-0 record)``.  No request is made."""
    check_paths(paths)
    record, digest = opening._record(paths.day0, "day-0 record")
    rules, frozen, rules_sha, sealed_at = check_rules(paths, cfg)
    if record.get("schema") != SCHEMA or record.get("rules_sha256") != rules_sha:
        raise OpeningRefused("window opening refused; the rules record is not the one of day 0")
    _check_anchor(paths, cfg, record, rules, sealed_at)
    return {**rules, "day0": record["day0"], "manifest_sha256": record["manifest_sha256"]}, frozen, digest


def check_authorisation(paths: Paths, day0_sha256: str) -> str:
    g6, digest = opening._record(paths.g6, "G6 authorisation of the author")
    if (g6.get("gate") != "G6" or g6.get("authorized") is not True or g6.get("day0_sha256") != day0_sha256
            or any(not str(g6.get(k) or "").strip() for k in ("authorized_by", "phrase", "date"))):
        raise OpeningRefused("the G6 authorisation does not cover this window")
    return digest


def check_calendar(day0: str, now: pd.Timestamp) -> Calendar:
    cal = calendar(day0)
    if utc(now) < cal.matures:
        raise OpeningRefused(f"the window opens by calendar: not before {cal.matures.isoformat()}")
    return cal


_KEY = object()


class Order:
    """Proof of the reservation, re-checked on disk before every label is fetched or read."""

    def __init__(self, paths: Paths, record: dict, key: object = None):
        if key is not _KEY:
            raise OpeningRefused("a window order is made only by reserve or reopen")
        self.paths = paths
        self.day0_sha256, self.g6_sha256 = record["day0_sha256"], record["g6_sha256"]


def require(order) -> Order:
    if type(order) is not Order:
        raise OpeningRefused("reading the labels of the window needs the opening order")
    paths = order.paths
    check_paths(paths)
    try:
        record = opening.read_json(paths.opened, "opening record")
        holds = (record.get("status") in OPEN_STATUSES and record.get("day0_sha256") == order.day0_sha256
                 and record.get("g6_sha256") == order.g6_sha256 == check_authorisation(paths, order.day0_sha256)
                 and opening.sha(paths.day0) == order.day0_sha256)
    except (OpeningRefused, OSError):
        holds = False
    if not holds:
        raise OpeningRefused("the window opening order no longer holds")
    return order


def reserve(paths: Paths, cfg: nc.Config, now: Callable[[], pd.Timestamp], **fields) -> Order:
    """Check the records and the calendar and publish ``window_opened.json``, before any label."""
    day0, _, digest = check_day0(paths, cfg)
    check_calendar(day0["day0"], now())
    record = {"opened_utc": opening.now(), "status": "reserved", "day0_sha256": digest,
              "g6_sha256": check_authorisation(paths, digest), "pid": os.getpid(), **fields}
    if paths.opened.exists():
        raise OpeningRefused(f"the window was already opened ({paths.opened}): one opening")
    opening._publish_new(paths.opened, record)
    return require(Order(paths, record, _KEY))


def reopen(paths: Paths, cfg: nc.Config, now: Callable[[], pd.Timestamp], reason: str) -> Order:
    """Resume an interrupted opening with the same records; the reason is written down."""
    if not reason.strip():
        raise OpeningRefused("--resume needs a reason")
    day0, _, digest = check_day0(paths, cfg)
    check_calendar(day0["day0"], now())
    record = opening.read_json(paths.opened, "opening record to resume")
    if record.get("status") not in OPEN_STATUSES:
        raise OpeningRefused("the opening is completed: nothing to resume")
    if record.get("day0_sha256") != digest or record.get("g6_sha256") != check_authorisation(paths, digest):
        raise OpeningRefused("the day-0 record or the authorisation differ from those of the reservation")
    record["resumes"] = [*record.get("resumes", []), {"utc": opening.now(), "reason": reason,
                                                      "from": record["status"]}]
    opening.write_json(paths.opened, record)
    return require(Order(paths, record, _KEY))


def record_step(order: Order, **fields) -> None:
    require(order)
    opening.write_json(order.paths.opened, {**opening.read_json(order.paths.opened, "opening record"), **fields})


# --------------------------------------------------------------------------- receipts
@dataclass(frozen=True)
class Snapshot:
    """The blobs of the verified commits, written once.  Only a path of the batch is evidence, and its bytes are
    checked every time they are read."""

    root: Path
    batch: Mapping[str, str]  # path -> SHA-256

    def has(self, relative: str) -> bool:
        return relative in self.batch

    def read(self, relative: str) -> bytes:
        if relative not in self.batch:
            raise OpeningRefused(f"{relative} is not part of the verified batch")
        data = (self.root / relative).read_bytes()
        if live._sha(data) != self.batch[relative]:
            raise OpeningRefused(f"{relative} in the snapshot is not the verified blob")
        return data


def _extract(repo: Path, commit: str, files: Sequence[Mapping], root: Path) -> None:
    for start in range(0, len(files), 200):
        part = files[start:start + 200]
        query = "".join(f"{commit}:{f['path']}\n" for f in part).encode()
        out, at = nc.git(repo, "cat-file", "--batch", input_=query).stdout, 0
        for f in part:
            end = out.index(b"\n", at)
            size = int(out[at:end].split()[2])
            data, at = out[end + 1:end + 1 + size], end + 2 + size
            if live._sha(data) != f["sha256"] or ".." in Path(f["path"]).parts or Path(f["path"]).is_absolute():
                raise OpeningRefused(f"{f['path']}: not the blob its index lists")
            target = root / f["path"]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)


def check_published(repo: Path, cfg: nc.Config, branch: str, relative: str) -> None:
    """``relative`` is in the remote branch just fetched, byte for byte."""
    blob = nc.git(repo, "cat-file", "blob", f"FETCH_HEAD:{relative}", check=False)
    if blob.returncode or blob.stdout != (repo / relative).read_bytes():
        raise OpeningRefused(f"{relative} is not pushed to {branch}")


def verify_receipts(repo: Path, cfg: nc.Config, branch: str, cal: Calendar, root: Path, *, publish: Sequence[str] = (),
                    http_get=None) -> tuple[pd.DataFrame, dict, Snapshot]:
    """``(emissions of the window, report, snapshot)``.

    Every index is checked against the branch **as it is in the remote** (:func:`rehearsal.remote_indexes`: its
    stamps by every authority, every member of the batch against the blob of its commit, the record of the push).
    Those blobs are written to ``root`` and everything that follows reads them there, never the working copy.  The
    manifest chain is walked end to end (a record no index lists closes the chain and is not evidence) and every
    stamp of the batch is verified.  ``publish``: other files that must be in the remote.  No label is read."""
    repo, root = Path(repo), Path(root)
    good, errors = rh.remote_indexes(repo, cfg, branch, http_get)
    retry = {day: why for day, why in errors.items()
             if day == "fetch" or why.startswith("the activity record could not be read")}
    if retry:
        raise OpeningRefused(f"the remote evidence could not be read, try again: {retry}")
    if not good:
        raise OpeningRefused(f"no verified index in the remote: {errors}")
    head = nc.git(repo, "rev-parse", "FETCH_HEAD").stdout.decode().strip()  # the remote branch just verified
    for relative in publish:
        check_published(repo, cfg, branch, relative)
    shutil.rmtree(root, ignore_errors=True)
    batch = {}
    for found in good.values():
        _extract(repo, found["commit"], found["doc"]["files"], root)
        batch |= {f["path"]: f["sha256"] for f in found["doc"]["files"]}
    snapshot = Snapshot(root, batch)
    for tsa in cfg.tsas:
        tsa.chains(repo)  # the pinned certificates
        for relative in tsa.files():
            (root / relative).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(repo / relative, root / relative)
    for kind in ("manifest", "missed"):
        for path in repo.glob(f"{kind}/*/*.json"):
            relative = path.relative_to(repo).as_posix()
            if relative not in batch:
                (root / relative).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, root / relative)
    try:
        chain = live.walk_chain(root)
    except live.LiveError as error:
        raise OpeningRefused(f"the manifest chain is broken: {error}") from None
    rows, missed, invalid = [], 0, []
    for doc in chain:
        t0 = utc(doc["t0"])
        if not cal.holds(t0):
            continue
        if doc["kind"] == "missed":
            missed += 1
            continue
        relative = live._relative("manifest", doc["slot"])
        sealed = snapshot.has(relative)
        digest = nc.file_sha256(root / relative)
        stamps, versions = {}, {}
        for tsa in cfg.tsas:
            stamp = nc.stamp_rel(relative, tsa.name)
            if not sealed or not snapshot.has(stamp):
                continue
            response = snapshot.read(stamp)
            version = nc.verified_at_gentime(root, tsa, response, digest)
            if version is None:
                invalid.append(stamp)
                continue
            stamps[tsa.name] = nc.timestamp_time(response, nc.openssl3())
            versions[tsa.name] = version
        first = min(stamps.values(), default=None)
        k7 = "" if first is None else min((at, name) for name, at in stamps.items())[1]
        rows.append({"slot": doc["slot"], "t0": doc["t0"], "manifest_sha256": digest,
                     "artefact_sha256": doc["hashes"]["artefact"], "in_verified_index": sealed,
                     "stamps": len(stamps), "gentime": "" if first is None else first.isoformat(),
                     "k7_authority": k7,
                     "chain_versions": ";".join(f"{name}:v{v}" for name, v in sorted(versions.items())),
                     "leads": "".join(str(k) for k in nc.confirmatory_leads(t0, first))})
    emissions = pd.DataFrame(rows, columns=["slot", "t0", "manifest_sha256", "artefact_sha256", "in_verified_index",
                                            "stamps", "gentime", "k7_authority", "chain_versions", "leads"])
    report = {"remote_head": head, "verified_indexes": len(good), "refused_indexes": errors, "invalid_stamps": invalid,
              "chain_records": len(chain), "missed_slots": missed,
              "slots_of_the_window": int((cal.end - cal.first) / live.STEP),
              "index_chain_versions": sorted({v for found in good.values() for v in found["chain_versions"]})}
    return emissions, report, snapshot


# --------------------------------------------------------------------------- reproduction audit
def draw(n: int) -> list[int]:
    """Positions of the audited emissions among ``n`` ordered by slot key: ceil(5 % of n), seed 20261201."""
    size = (n + 19) // 20  # ceil(0.05 n) without the rounding of 0.05
    return [int(i) for i in np.random.default_rng(AUDIT_SEED).choice(n, size=size, replace=False)]


def rerun(snapshot: Snapshot, slot: str, artifact) -> str | None:
    """Run the artefact again on the sealed inputs of ``slot``.  Returns why it differs from the manifest, or None."""
    manifest = json.loads(snapshot.read(live._relative("manifest", slot)))
    relative = live._relative("inputs", slot)
    if not snapshot.has(relative) or snapshot.batch[relative] != manifest["hashes"]["inputs"]:
        return "inputs not in the batch or not those of the manifest"
    if artifact.sha256 != manifest["hashes"]["artefact"]:
        return "another artefact"
    inputs = json.loads(snapshot.read(relative))
    taf = None
    if manifest["taf_used"]:
        previous = live._relative("inputs", manifest["taf_used"]["slot"])
        if not snapshot.has(previous):
            return "TAF capture not in the batch"
        taf = json.loads(snapshot.read(previous))["taf_capture"]["body"]
        if live._sha(taf.encode()) != manifest["hashes"]["taf"]:
            return "TAF capture not that of the manifest"
    batch = live.load_batch(inputs, taf)
    keys = live.candidate_keys(utc(inputs["t0"]), inputs["airports"])
    if keys != manifest["keys"]:
        return "candidate keys"
    again, _ = live.predictions(artifact, batch, keys, inputs["daily"])

    def values(rows):
        return {(r["risk"], r["event"], r["icao"], r["lead"], series): p
                for r in rows for series, p in r["p"].items() if p is not None}

    sealed, found = values(manifest["predictions"]), values(again)
    if "taf_reports" not in manifest:  # sealed before the series existed (rehearsal)
        found = {key: p for key, p in found.items() if key[-1] != "TAF"}
    elif any("TAF" not in r["p"] for r in manifest["predictions"] if r["event"] == live.HEADLINE[r["risk"]]):
        return "TAF series missing"
    if set(sealed) != set(found):
        return "different series or cases"
    worst = max((abs(sealed[k] - found[k]) for k in sealed), default=0.0)
    return f"difference {worst:.3g}" if worst > TOLERANCE else None


def audit(snapshot: Snapshot, emissions: pd.DataFrame, artifact) -> dict:
    """The 5 % audit over the emissions in a verified index with at least one valid stamp, ordered by slot key."""
    universe = sorted(emissions.loc[emissions["in_verified_index"] & (emissions["stamps"] > 0), "slot"])
    if not universe:
        raise OpeningRefused("no emission of the window is in a verified index with a valid stamp")
    sample = [universe[i] for i in draw(len(universe))]
    reconstructed, raised = {}, 0
    for slot in sample:
        try:
            why = rerun(snapshot, slot, artifact)
        except Exception as error:  # noqa: BLE001 - an emission that cannot be run again is not reproduced
            why = f"{type(error).__name__}: {error}"[:200]
            raised += 1
        if why:
            reconstructed[slot] = why
    if raised == len(sample):
        raise OpeningRefused(f"the artefact fails on every audited emission: {next(iter(reconstructed.values()))}")
    return {"universe": len(universe), "sample": sample, "reconstructed": reconstructed,
            "not_reproducible": len(reconstructed) * 20 > len(sample)}


def status(emissions: pd.DataFrame, found: dict, artefact_sha256: str) -> pd.DataFrame:
    """``sealed`` (evidence), ``reconstructed``, ``other_artefact`` (another evidence line) or ``unsealed``."""
    out = emissions.copy()
    out["status"] = "sealed"
    out.loc[out["artefact_sha256"] != artefact_sha256, "status"] = "other_artefact"
    out.loc[out["slot"].isin(found["reconstructed"]), "status"] = "reconstructed"
    out.loc[~out["in_verified_index"] | (out["stamps"] == 0), "status"] = "unsealed"
    return out


# --------------------------------------------------------------------------- provider versions
def provider_register(initial: Mapping[str, str], changes: Sequence[Mapping] = ()) -> dict:
    """``{provider: [(from, version)]}``: the versions of the rules record and, after them, those of the annexes."""
    out = {name: [(None, str(initial[name]))] for name in PROVIDERS}
    for change in sorted(changes, key=lambda c: utc(c["from"])):
        out[change["provider"]].append((utc(change["from"]), str(change["version"])))
    return out


def case_version(register: dict, manifest: Mapping, icao: str, hazard: str, satellite: bool) -> str:
    """The provider versions behind one case, from its sealed manifest: IFS and GEFS by the daily run the emission
    used ("no daily" without one) and the satellite by whether it had it at that airport."""
    def at(provider, when):
        return [version for since, version in register[provider] if since is None or since <= when][-1]

    run = (manifest["certificate"].get(icao) or {}).get(f"daily_run_{hazard}")
    daily = "no daily" if run is None else f"ifs {at('ifs', utc(run))}; gefs {at('gefs', utc(run))}"
    seen = satellite and icao not in manifest["sat_missing"]
    return f"{daily}; {at('satellite', utc(manifest['t0'])) if seen else 'without satellite'}"


# --------------------------------------------------------------------------- the IEM response
def check_iem(text: str, icao: str, columns: Sequence[str], first, last) -> list[str]:
    """The report lines of one response; refuses another station (its column), a day outside ``[first, last]`` or a
    cut or malformed line.  A report whose text is missing (``M``) is a valid line."""
    def bad(why):
        raise OpeningRefused(f"{icao}: IEM {why}; resume to ask again")

    lines = text.splitlines()
    if not text.endswith("\n") or not lines or lines[0] != ",".join(columns):
        bad("response truncated or without its header")
    for line in lines[1:]:
        row = line.split(",", len(columns) - 1)
        if len(row) != len(columns):
            bad(f"truncated or malformed line {line[:60]!r}")
        if row[0] != icao:
            bad(f"report of another station {row[0]!r}")
        try:
            day = datetime.strptime(row[1], "%Y-%m-%d %H:%M").date()
        except ValueError:
            bad(f"unreadable time {row[1]!r}")
        if not first <= day <= last:
            bad(f"report of {day}, outside {first}..{last}")
    return lines[1:]


def months(first: date, last: date) -> list[tuple[date, date]]:
    """``[first, last]`` cut at the ends of the calendar months."""
    out = []
    while first <= last:
        following = (first.replace(day=1) + timedelta(days=32)).replace(day=1)
        out.append((first, min(last, following - timedelta(days=1))))
        first = following
    return out


def iem_archive(fetch: Callable[[date, date], str], icao: str, columns: Sequence[str], first: date,
                last: date) -> str:
    """The response for the whole window, accepted only if asking month by month gives the same lines.  IEM sends no
    end mark or row count; a response cut anywhere, a line end included, or capped by its size, differs between the
    two.  No report is expected anywhere: a day or an airport without any is the same in both."""
    whole = fetch(first, last)
    rows = check_iem(whole, icao, columns, first, last)
    parts = [line for a, b in months(first, last) for line in check_iem(fetch(a, b), icao, columns, a, b)]
    if sorted(parts) != sorted(rows):
        raise OpeningRefused(f"{icao}: IEM incomplete: {len(rows)} lines at once and {len(parts)} month by month; "
                             "resume to ask again")
    return whole

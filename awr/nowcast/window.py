"""The prospective opening of the nowcast window, gate G6 (protocol 13 to 15; amendments A1 and A2): calendar,
guards, the window inventory, the verification of the receipts and the reproduction audit.

Labels are read only by ``scripts/phase8_open_window.py`` and only with an :class:`Order`, which exists only after
:func:`reserve` (or :func:`reopen`) wrote ``window_opened.json``; those need the calendar condition and the recorded
authorisation of the author.  The record is never deleted: one opening, no extension.

Files of ``results/phase8`` the guard reads and never writes (the coordinator writes them):

* ``frozen_choices.json``;
* ``window_day0.json``, before day 0: ``{"schema": "awr-phase8-day0-v1", "day0": "YYYYMMDDTHHMM", "frozen_sha256",
  "artifact_spec", "artefact_sha256", "fog_descriptive": bool (P5), "protocol_sha256", "amendment_01_sha256",
  "amendment_02_sha256", "code_sha256"}`` (the hashes: :func:`pins`);
* ``g6_authorization.json``: ``{"gate": "G6", "authorized": true, "authorized_by", "date", "day0_sha256"}``.

Verification reads manifests, inputs and stamps, never a label.
"""
from __future__ import annotations

import json
import os
from collections.abc import Callable
from dataclasses import dataclass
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
from awr.nowcast.tramo import utc

WEEKS = 46
LENGTH = pd.Timedelta(days=7 * WEEKS)  # 322 days
MATURATION = pd.Timedelta(hours=6) + pd.Timedelta(days=3)
SLOTS_PER_BLOCK, MIN_SEALED, MIN_USABLE = 336, 100, 30
AUDIT_SEED = 20261201
TOLERANCE = 1e-6
DESCRIPTIVE_IN_WINDOW = ("S3.", "S5.", "S6.", "S7.", "S11.")  # S8 exists only in the test (protocol 15.4)
FAMILIES = {"principal": ("holm", 6), "secondary": ("bh", 108)}  # H1-H6; 72 seals, S1, S2, S4, S9, S10 and TAF
SCHEMA = "awr-phase8-day0-v1"
OPEN_STATUSES = ("reserved", "cases_sealed", "labels_read")
DOCUMENTS = {"protocol_sha256": "docs/nowcast_protocol.md",
             "amendment_01_sha256": "docs/nowcast_protocol_amendment_01.md",
             "amendment_02_sha256": "docs/nowcast_protocol_amendment_02.md"}
REQUIRED_CODE = (
    "awr/nowcast/window.py", "scripts/phase8_open_window.py", "scripts/phase8_open_test.py",
    "awr/nowcast/evaluate.py", "awr/nowcast/opening.py", "awr/nowcast/verification.py", "awr/significance.py",
    "awr/contrasts.py", "awr/nowcast/labels.py", "awr/nowcast/metar_text.py", "awr/nowcast/refs.py",
    "awr/nowcast/solar.py", "awr/nowcast/tramo.py", "awr/nowcast/asof.py", "awr/nowcast/live.py",
    "awr/nowcast/receipts_nc.py", "awr/nowcast/rehearsal.py", "awr/nowcast/gentime.py", "awr/sources/metar.py",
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
    def opened(self) -> Path:
        return self.results / "window_opened.json"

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


def pins(repo: Path = REPO) -> dict:
    """The hashes ``window_day0.json`` holds, computed from what is on disk now."""
    return {**{key: opening.sha(repo / name) for key, name in DOCUMENTS.items()},
            "code_sha256": {name: opening.sha(repo / name) for name in REQUIRED_CODE}}


def check_day0(paths: Paths) -> tuple[dict, dict, str]:
    """``(day-0 record, frozen choices, SHA-256 of the record)``: the confirmatory rules of the window are those
    pinned before day 0 (protocol 19)."""
    check_paths(paths)
    record, digest = opening._record(paths.day0, "day-0 record")
    frozen, frozen_sha = opening._record(paths.frozen, "frozen_choices.json")
    bad = []
    try:
        if record["schema"] != SCHEMA:
            bad.append("schema")
        calendar(record["day0"])
        if record["frozen_sha256"] != frozen_sha:
            bad.append("frozen_choices.json is not the one of day 0")
        if type(record["fog_descriptive"]) is not bool:
            bad.append("fog_descriptive (P5) is not decided")
        if not record["artifact_spec"] or not record["artefact_sha256"]:
            bad.append("artefact")
        current = pins(paths.repo)
        bad += [key for key in DOCUMENTS if record[key] != current[key]]
        bad += [f"code {name}" for name, sha in current["code_sha256"].items()
                if record["code_sha256"].get(name) != sha]
        for key in ("rival", "n_star_rung", "models", "satellite"):
            frozen[key]
    except (KeyError, TypeError, ValueError, AttributeError, OSError) as error:
        raise OpeningRefused(f"the day-0 record or the frozen choices are malformed: {error!r}") from None
    if bad:
        raise OpeningRefused(f"window opening refused; mismatches: {sorted(bad)}")
    return record, frozen, digest


def check_authorisation(paths: Paths, day0_sha256: str) -> str:
    g6, digest = opening._record(paths.g6, "G6 authorisation of the author")
    if (g6.get("gate") != "G6" or g6.get("authorized") is not True or g6.get("day0_sha256") != day0_sha256
            or not str(g6.get("authorized_by") or "").strip() or not str(g6.get("date") or "").strip()):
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


def reserve(paths: Paths, now: Callable[[], pd.Timestamp], **fields) -> Order:
    """Check the records and the calendar and publish ``window_opened.json``, before any label."""
    day0, _, digest = check_day0(paths)
    check_calendar(day0["day0"], now())
    record = {"opened_utc": opening.now(), "status": "reserved", "day0_sha256": digest,
              "g6_sha256": check_authorisation(paths, digest), "pid": os.getpid(), **fields}
    if paths.opened.exists():
        raise OpeningRefused(f"the window was already opened ({paths.opened}): one opening")
    opening._publish_new(paths.opened, record)
    return require(Order(paths, record, _KEY))


def reopen(paths: Paths, now: Callable[[], pd.Timestamp], reason: str) -> Order:
    """Resume an interrupted opening with the same records; the reason is written down."""
    if not reason.strip():
        raise OpeningRefused("--resume needs a reason")
    day0, _, digest = check_day0(paths)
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
def verify_receipts(repo: Path, cfg: nc.Config, branch: str, cal: Calendar, *, http_get=None) -> tuple[pd.DataFrame, dict]:
    """``(emissions of the window, report)``.

    Every index is checked against the branch **as it is in the remote** (:func:`rehearsal.remote_indexes`: its
    stamps by every authority, every member of the batch against the blob of its commit, the record of the push), the
    manifest chain is walked end to end and every stamp is verified.  Only a file listed in a verified index is
    evidence.  Nothing here reads a label."""
    repo = Path(repo)
    good, errors = rh.remote_indexes(repo, cfg, branch, http_get)
    retry = {day: why for day, why in errors.items()
             if day == "fetch" or why.startswith("the activity record could not be read")}
    if retry:
        raise OpeningRefused(f"the remote evidence could not be read, try again: {retry}")
    if not good:
        raise OpeningRefused(f"no verified index in the remote: {errors}")
    listed = {f["path"]: f["sha256"] for found in good.values() for f in found["doc"]["files"]}
    altered = sorted(p for p, sha in listed.items() if not (repo / p).is_file() or nc.file_sha256(repo / p) != sha)
    if altered:
        raise OpeningRefused(f"the working copy differs from the sealed batch: {altered[:5]}; restore it from the remote")
    try:
        chain = live.walk_chain(repo)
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
        sealed = relative in listed
        stamps = {}
        if sealed:
            valid = nc.valid_stamps(repo, relative, cfg.tsas)
            stamps = {name: at for name, at in valid.items() if nc.stamp_rel(relative, name) in listed}
            invalid += [nc.stamp_rel(relative, t.name) for t in cfg.tsas
                        if nc.stamp_rel(relative, t.name) in listed and t.name not in valid]
        first = min(stamps.values(), default=None)
        rows.append({"slot": doc["slot"], "t0": doc["t0"], "manifest_sha256": nc.file_sha256(repo / relative),
                     "artefact_sha256": doc["hashes"]["artefact"], "in_verified_index": sealed,
                     "stamps": len(stamps), "gentime": "" if first is None else first.isoformat(),
                     "leads": "".join(str(k) for k in nc.confirmatory_leads(t0, first))})
    emissions = pd.DataFrame(rows, columns=["slot", "t0", "manifest_sha256", "artefact_sha256", "in_verified_index",
                                            "stamps", "gentime", "leads"])
    report = {"verified_indexes": len(good), "refused_indexes": errors, "invalid_stamps": invalid,
              "chain_records": len(chain), "missed_slots": missed,
              "slots_of_the_window": int((cal.end - cal.first) / live.STEP),
              "chain_versions": sorted({v for found in good.values() for v in found["chain_versions"]})}
    return emissions, report


# --------------------------------------------------------------------------- reproduction audit
def draw(n: int) -> list[int]:
    """Positions of the audited emissions among ``n`` ordered by slot key: ceil(5 % of n), seed 20261201."""
    size = (n + 19) // 20  # ceil(0.05 n) without the rounding of 0.05
    return [int(i) for i in np.random.default_rng(AUDIT_SEED).choice(n, size=size, replace=False)]


def rerun(repo: Path, slot: str, artifact) -> str | None:
    """Run the artefact again on the sealed inputs of ``slot``.  Returns why it differs from the manifest, or None."""
    repo = Path(repo)
    manifest = json.loads((repo / live._relative("manifest", slot)).read_bytes())
    path = repo / live._relative("inputs", slot)
    if not path.is_file() or nc.file_sha256(path) != manifest["hashes"]["inputs"]:
        return "inputs missing or not those of the manifest"
    if artifact.sha256 != manifest["hashes"]["artefact"]:
        return "another artefact"
    inputs = json.loads(path.read_bytes())
    taf = None
    if manifest["taf_used"]:
        previous = json.loads((repo / live._relative("inputs", manifest["taf_used"]["slot"])).read_bytes())
        taf = previous["taf_capture"]["body"]
        if live._sha(taf.encode()) != manifest["hashes"]["taf"]:
            return "TAF capture not that of the manifest"
    batch = live.load_batch(inputs, taf)
    keys = live.candidate_keys(utc(inputs["t0"]), inputs["airports"])
    if keys != manifest["keys"]:
        return "candidate keys"
    again = live._predictions(artifact.predict(batch), keys, inputs["daily"]) if len(batch.features) else []

    def values(rows):
        return {(r["risk"], r["event"], r["icao"], r["lead"], series): p
                for r in rows for series, p in r["p"].items() if p is not None}

    sealed, found = values(manifest["predictions"]), values(again)
    if set(sealed) != set(found):
        return "different series or cases"
    worst = max((abs(sealed[k] - found[k]) for k in sealed), default=0.0)
    return f"difference {worst:.3g}" if worst > TOLERANCE else None


def audit(repo: Path, emissions: pd.DataFrame, artifact) -> dict:
    """The 5 % audit over the emissions in a verified index with at least one valid stamp, ordered by slot key."""
    universe = sorted(emissions.loc[emissions["in_verified_index"] & (emissions["stamps"] > 0), "slot"])
    if not universe:
        raise OpeningRefused("no emission of the window is in a verified index with a valid stamp")
    sample = [universe[i] for i in draw(len(universe))]
    reconstructed, raised = {}, 0
    for slot in sample:
        try:
            why = rerun(repo, slot, artifact)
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

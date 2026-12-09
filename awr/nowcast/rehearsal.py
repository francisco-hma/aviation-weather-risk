"""The rehearsal of the live pipeline (protocol 15.3 and 4.7; amendments A1.3, A2 and A4.2): 24 consecutive clean hours.

An **attempt** starts after the last fix, with its own working copy on an ``ensayo/`` branch and the fingerprints of the
code, the artefact and the configuration (:func:`new_attempt`); none of them may change inside it.

* :func:`amendment_sealed`: nothing starts before amendment A2 is stamped by both authorities and pushed; A4 applies
  only if it is too.
* :func:`init_repo`: the working copy of the attempt, never the one of the window.
* :func:`render`: the launchd files with their paths filled in, written to a folder.  Nothing is installed.
* :func:`check`: every criterion over 48 consecutive emissions of the attempt.  What counts as sealed is read from the
  **remote** commits and the server's record of the push; ``.seal.json`` is only a cache.
* :func:`parity`: features from the AWC captures against features from IEM for the same emissions.
"""
from __future__ import annotations

import hashlib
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
from awr.nowcast.asof import LAT_METAR, LAT_SAT, AsofReader
from awr.nowcast.metar_text import Report, from_iem
from awr.nowcast.tramo import CUT_DELAY, Case, utc

SLOTS = 48
P95_LIMIT_S = 180.0
RSS_LIMIT_MB = 400.0
SWAP_GROWTH_LIMIT_GB = 1.0
SATELLITE_P95_LIMIT_S = 90.0  # protocol 17: per emission, live
PARITY_LIMIT = 0.02
LATENCIES = {"lat_metar": LAT_METAR, "lat_sat": LAT_SAT}  # amendment A1.1
DRILL_SLOT = "2350"  # no stamp until an index lists it: leads 2 to 6 can still be confirmatory
TEMPLATES = ("com.francisco.awr-nowcast.plist", "com.francisco.awr-nowcast-seal.plist")
SOURCES = "awr.nowcast.live_sources:factory"
AMENDMENT, AMENDMENT_AUTHORITY = "A2", "sectigo"  # the amendment a rehearsal needs, and the authority it brings
EARLIER = {"A2": ("A1",), "A4": ("A1", "A2", "A3")}  # the manifests each amendment was sealed over
A4_AUTHORITIES = ("digicert", "sectigo")  # the two amendment A4 names
LOW_RAM_ACCEPTED = 2  # amendment A4.2: slots refused for low RAM that do not break the stretch


# --------------------------------------------------------------------------- before an attempt
def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def amendment_sealed(receipts: Path | str, cfg: nc.Config, document: Path | str,
                     name: str = AMENDMENT) -> dict[str, pd.Timestamp]:
    """``{authority: genTime}`` of the seal of amendment ``name`` in the receipts working copy of the window.  Raises unless
    its manifest holds the hashes the amendment says, **every** configured authority stamped it, and all of it is in
    the branch of the remote as last seen by this copy (no request is made)."""
    receipts = Path(receipts).expanduser()
    if name == "A4":  # every configured authority is verified below, so these two must be among them
        unknown = sorted(set(A4_AUTHORITIES) - {tsa.name for tsa in cfg.tsas})
        if unknown:
            raise nc.ReceiptsError(f"amendment A4 needs the stamps of {', '.join(unknown)}: not configured")
    manifest = f"amendments/{name}/manifest.json"
    if not (receipts / manifest).is_file():
        raise nc.ReceiptsError(f"amendment {name} is not sealed: {manifest} is missing")
    held = set(_strings(json.loads((receipts / manifest).read_bytes())))
    wanted = {"amendment": document, "pre-registration manifest": receipts / "preregistration/manifest.json"}
    wanted |= {f"{other} manifest": receipts / f"amendments/{other}/manifest.json" for other in EARLIER[name]}
    wanted = {what: nc.file_sha256(path) for what, path in wanted.items()}
    for tsa in cfg.tsas:
        if name == AMENDMENT and tsa.name == AMENDMENT_AUTHORITY:
            wanted |= {f"{tsa.name} CA file": tsa.ca_sha256, f"{tsa.name} chain file": tsa.untrusted_sha256}
    absent = sorted(what for what, digest in wanted.items() if digest not in held)
    if absent:
        raise nc.ReceiptsError(f"the manifest of {name} lacks the SHA-256 of: {', '.join(absent)}")
    digest = nc.file_sha256(receipts / manifest)
    out, paths = {}, [manifest]
    for tsa in cfg.tsas:
        stamp = f"stamps/{tsa.name}/amendment_{name}.tsr"
        if not (receipts / stamp).is_file() or nc.verified_at_gentime(
                receipts, tsa, (receipts / stamp).read_bytes(), digest) is None:
            raise nc.ReceiptsError(f"amendment {name} has no verified {tsa.name} stamp ({stamp})")
        out[tsa.name] = nc.timestamp_time((receipts / stamp).read_bytes(), nc.openssl3())
        paths.append(stamp)
    remote = f"refs/remotes/{cfg.remote}/{cfg.branch}"
    for path in paths:
        pushed = nc.git(receipts, "cat-file", "blob", f"{remote}:{path}", check=False)
        if pushed.returncode or pushed.stdout != (receipts / path).read_bytes():
            raise nc.ReceiptsError(f"{path} is not in the pushed branch {remote}")
    return out


def amendment_a4(receipts: Path | str, cfg: nc.Config, document: Path | str | None) -> dict:
    """``{"applies", ...}``: whether amendment A4 verifies, with its stamp times or why it does not."""
    if document is None:
        return {"applies": False, "error": "no amendment given"}
    try:
        sealed = amendment_sealed(receipts, cfg, document, "A4")
    except (nc.ReceiptsError, OSError, ValueError) as error:
        return {"applies": False, "error": str(error)}
    return {"applies": True, "stamped": {k: nc._iso(v) for k, v in sealed.items()}}


def new_attempt(*, name: str, started_at, artifact_spec: str, artefact_sha256: str, sat_anchor: str,
                config_path: Path | str, seal_script: Path | str, commit: str) -> dict:
    return {
        "name": name, "branch": f"ensayo/{name}", "started_at": nc._iso(started_at), "commit": commit,
        "code": live.code_sha256(), "seal_code": nc.file_sha256(seal_script), "artefact": artefact_sha256,
        "artifact_spec": artifact_spec, "sources": SOURCES, "sat_anchor": sat_anchor,
        "config_path": str(config_path), "config_sha256": nc.file_sha256(config_path),
    }


def attempt_id(attempt: Mapping) -> str:
    return hashlib.sha256(live._bytes(dict(attempt))).hexdigest()


def init_repo(repo: Path | str, cfg: nc.Config, *, branch: str, certs: Path | str, drill: bool = True) -> Path:
    """A new empty working copy on ``branch`` with the pinned certificates, pointing at the repository of the
    configuration.  Sends nothing."""
    repo, certs = nc._checked(repo), Path(certs).expanduser()
    if not branch.startswith("ensayo/"):
        raise nc.ReceiptsError("a rehearsal pushes only to an ensayo/ branch")
    if repo.exists() and any(repo.iterdir()):
        raise nc.ReceiptsError(f"{repo} is not empty: every attempt of the rehearsal starts its own copy")
    repo.mkdir(parents=True, exist_ok=True)
    nc.git(repo, "init", "-q")
    nc.git(repo, "symbolic-ref", "HEAD", f"refs/heads/{branch}")
    nc.git(repo, "remote", "add", cfg.remote, cfg.test_remote or f"https://github.com/{cfg.owner}/{cfg.repo}.git")
    for tsa in cfg.tsas:
        for relative in tsa.files():
            (repo / relative).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(certs / relative, repo / relative)
        tsa.chains(repo)
    nc.destination(repo, cfg, branch)
    if drill:  # a late stamp after the index, and a push that fails (protocol 15.2 and 15.3)
        (repo / ".drill.json").write_text(json.dumps({"defer": [DRILL_SLOT], "fail_push": True}))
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


# --------------------------------------------------------------------------- the stretch
def _lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines()] if path.is_file() else []


def _slots_from(first: pd.Timestamp) -> list[str]:
    return [live.slot_key(first + i * live.STEP) for i in range(SLOTS)]


def _records(repo: Path) -> dict[str, str]:
    return {f"{p.parent.name}T{p.stem}": kind for kind in ("manifest", "missed")
            for p in Path(repo).glob(f"{kind}/*/*.json")}


def refused_for_ram(repo: Path | str, slots: Sequence[str]) -> list[str]:
    """The slots of a stretch recorded as ``missed`` for low RAM; none of them if they are more than amendment A4.2
    allows.  Whether the records are sealed is for :func:`check` to see."""
    found = []
    for slot in slots:
        path = Path(repo) / f"missed/{slot[:8]}/{slot[9:]}.json"
        if path.is_file() and str(json.loads(path.read_bytes())["cause"]).startswith("low_ram"):
            found.append(slot)
    return found if len(found) <= LOW_RAM_ACCEPTED else []


def window(repo: Path, start: str | None = None, since=None, *, low_ram: bool = False) -> list[str]:
    """The 48 slots judged: from ``start``; without it the latest 48 consecutive emitted ones with ``t_cut`` not
    before ``since``, else the last 48.  ``low_ram`` (amendment A4 applies): :func:`refused_for_ram` slots count as
    emitted ones."""
    if start:
        return _slots_from(live._t0_of(start))
    records = _records(repo)
    if since is not None:
        records = {s: k for s, k in records.items() if live._t0_of(s) - CUT_DELAY >= utc(since)}
    if not records:
        raise ValueError("no emission yet")
    last = live._t0_of(max(records))
    while last >= live._t0_of(min(records)):
        slots = _slots_from(last - (SLOTS - 1) * live.STEP)
        refused = refused_for_ram(repo, slots) if low_ram else []
        if all(records.get(s) == "manifest" or (s in records and s in refused) for s in slots):
            return slots
        last -= live.STEP
    return _slots_from(live._t0_of(max(records)) - (SLOTS - 1) * live.STEP)


def remote_indexes(repo: Path, cfg: nc.Config, branch: str, http_get=None) -> tuple[dict, dict]:
    """``(good, errors)`` by day, from the branch as it is **in the remote now**: for each index, the commit that added
    it must hold it, every stamp of every authority over those bytes and every listed blob with its hash, and the
    server must have a record of its push."""
    nc.destination(repo, cfg, branch)
    if nc.git(repo, "fetch", "-q", cfg.remote, f"refs/heads/{branch}", check=False).returncode:
        return {}, {"fetch": "the branch could not be fetched"}
    head = nc.git(repo, "rev-parse", "FETCH_HEAD").stdout.decode().strip()
    names = nc.git(repo, "ls-tree", "--name-only", head, "index/").stdout.decode().split()
    good, errors, seen = {}, {}, set()
    for name in sorted(names):
        day = Path(name).stem
        added = nc.git(repo, "log", head, "--diff-filter=A", "--format=%H", "--", name).stdout.decode().split()
        commit = added[-1]
        data = nc.git(repo, "cat-file", "blob", f"{commit}:{name}").stdout
        doc = json.loads(data)
        digest = hashlib.sha256(data).hexdigest()
        paths = [f["path"] for f in doc["files"]]
        own = [nc.stamp_rel(name, tsa.name) for tsa in cfg.tsas]
        stamped, versions = [], {}
        for tsa in cfg.tsas:
            blob = nc.git(repo, "cat-file", "blob", f"{commit}:{nc.stamp_rel(name, tsa.name)}", check=False)
            version = None if blob.returncode else nc.verified_at_gentime(repo, tsa, blob.stdout, digest)
            if version is not None:
                stamped.append(tsa.name)
                versions[f"{tsa.name} v{version}"] = versions.get(f"{tsa.name} v{version}", 0) + 1
        problem = None
        if len(stamped) != len(cfg.tsas):
            problem = f"the commit holds the stamps of {stamped} only"
        elif nc._blob_digests(repo, commit, paths) != [f["sha256"] for f in doc["files"]]:
            problem = "a listed blob is missing or differs"
        elif (nc._blob_digests(repo, head, [name, *paths, *own])
              != [digest, *(f["sha256"] for f in doc["files"]), *nc._blob_digests(repo, commit, own)]):
            problem = "the index, one of its stamps or a listed blob was changed later"
        elif seen & set(paths):
            problem = "it lists a file an earlier index lists"
        else:
            try:
                if nc.fetch_activity(cfg, branch, commit, http_get) is None:
                    problem = "the server has no record of the push of its commit"
            except Exception as error:  # noqa: BLE001 - no evidence, whatever the reason
                problem = f"the activity record could not be read ({type(error).__name__})"
        seen |= set(paths)
        if problem:
            errors[day] = problem
        else:
            good[day] = {"commit": commit, "doc": doc, "tsas": stamped, "chain_versions": sorted(versions)}
    return good, errors


def _metar_latencies(repo: Path, slots: Sequence[str]) -> dict:
    """``receiptTime - obsTime`` of every non-COR report in the captured responses of those emissions."""
    seen = {}
    for slot in slots:
        path = repo / f"inputs/{slot[:8]}/{slot[9:]}.json"
        if not path.is_file():
            continue
        for row in json.loads(json.loads(path.read_bytes())["metar"]["body"]):
            if row.get("receiptTime") and row.get("obsTime") is not None and " COR " not in f" {row.get('rawOb')} ":
                observed = pd.Timestamp(row["obsTime"], unit="s", tz="UTC")
                seen[(row["icaoId"], observed, row["rawOb"])] = (utc(row["receiptTime"]) - observed).total_seconds() / 60
    return _stats(list(seen.values()))


def _stats(values: list[float]) -> dict:
    values = sorted(values)
    if not values:
        return {"n": 0}
    return {"n": len(values), "p99": round(values[math.ceil(0.99 * len(values)) - 1], 2), "max": round(values[-1], 2)}


def check(repo: Path | str, live_root: Path | str, cfg: nc.Config, attempt: Mapping, *, receipts: Path | str,
          amendment: Path | str, amendment4: Path | str | None = None, start: str | None = None,
          http_get=None) -> dict:
    """Every criterion over one stretch of 24 h of ``attempt``.  ``passed`` only if all hold.  With amendment A4
    sealed, the sealed slots of :func:`refused_for_ram` are not lost ones, and what is measured over emissions is
    measured over the others."""
    repo, live_root = Path(repo), Path(live_root)
    since = utc(attempt["started_at"])
    a4 = amendment_a4(receipts, cfg, amendment4)
    slots = window(repo, start, since, low_ram=a4["applies"])

    def criterion(ok, **detail):
        return {"ok": bool(ok), **detail}

    try:
        sealed = amendment_sealed(receipts, cfg, amendment)
        a2 = criterion(all(t <= since for t in sealed.values()), stamped={k: nc._iso(v) for k, v in sealed.items()})
    except nc.ReceiptsError as error:
        a2 = criterion(False, error=str(error))
    try:
        live.walk_chain(repo)
        chain = None
    except live.LiveError as error:
        chain = str(error)

    # one attempt: nothing may change inside it
    runs_all, seals_all = _lines(live_root / "runs.jsonl"), _lines(live_root / "seal_runs.jsonl")
    changed = []
    if any(live._t0_of(s) - CUT_DELAY < since for s in slots):
        changed.append("the stretch starts before the attempt")
    for path in sorted(repo.glob("manifest/*/*.json")):
        hashes = json.loads(path.read_bytes())["hashes"]
        if (hashes["code"], hashes["artefact"]) != (attempt["code"], attempt["artefact"]):
            changed.append(f"code or artefact of {path.parent.name}/{path.stem}")
    for kind, rows, fields in (("emission", runs_all, ("code", "config_sha256", "sources", "sat_anchor")),
                               ("seal", seals_all, ("code", "seal_code", "config_sha256", "branch"))):
        different = {f for row in rows for f in fields if row.get(f) != attempt[f]}
        if different or not rows:
            changed.append(f"{kind} runs: {sorted(different) or 'none logged'}")

    good, errors = remote_indexes(repo, cfg, attempt["branch"], http_get)
    where = {f["path"]: (day, f["sha256"]) for day, found in good.items() for f in found["doc"]["files"]}

    def sealed_here(path):
        return path in where and (repo / path).is_file() and nc.file_sha256(repo / path) == where[path][1]

    accepted = [s for s in refused_for_ram(repo, slots)
                if sealed_here(f"missed/{s[:8]}/{s[9:]}.json")] if a4["applies"] else []
    judged = [s for s in slots if s not in accepted]  # the slots that have to be emissions

    drill = json.loads((repo / ".drill.json").read_text())["defer"] if (repo / ".drill.json").is_file() else []
    missing, unstamped, late, unsealed, after_index = [], [], [], [], []
    per_tsa = {t.name: 0 for t in cfg.tsas}
    chain_versions: dict[str, int] = {}
    for slot in judged:
        relative = f"manifest/{slot[:8]}/{slot[9:]}.json"
        if not (repo / relative).is_file():
            missing.append(slot)
            continue
        stamps = nc.valid_stamps(repo, relative, cfg.tsas)
        for tsa in cfg.tsas:
            if tsa.name in stamps:
                per_tsa[tsa.name] += 1
                response = (repo / nc.stamp_rel(relative, tsa.name)).read_bytes()
                key = f"{tsa.name} v{nc.verified_at_gentime(repo, tsa, response, nc.file_sha256(repo / relative))}"
                chain_versions[key] = chain_versions.get(key, 0) + 1
        t0 = nc.slot_t0(relative)
        first = min(stamps.values(), default=None)
        if first is None:
            unstamped.append(slot)
        elif first > t0 and slot[9:] not in drill:
            late.append(slot)
        evidence = [relative, relative.replace("manifest/", "inputs/", 1)]
        evidence += [nc.stamp_rel(relative, name) for name in stamps]
        if not stamps or not all(sealed_here(path) for path in evidence):
            unsealed.append(slot)
            continue
        # protocol 15.3: the index that takes in the manifest has no stamp of it, a later one does, and that stamp
        # (the first one, so the K7 time) still makes a lead confirmatory
        manifest_day = where[relative][0]
        if (all(where[nc.stamp_rel(relative, name)][0] > manifest_day for name in stamps)
                and nc.confirmatory_leads(t0, first)):
            after_index.append(slot)

    # reconciliation: a slot nobody ran, recorded by a later run between two emissions of the attempt
    records = {s: k for s, k in _records(repo).items() if live._t0_of(s) - CUT_DELAY >= since}
    emitted = sorted(s for s, k in records.items() if k == "manifest")
    reconciled = [
        s for s, k in sorted(records.items())
        if k == "missed" and emitted and emitted[0] < s < emitted[-1]
        and sealed_here(f"missed/{s[:8]}/{s[9:]}.json")
        and json.loads((repo / f"missed/{s[:8]}/{s[9:]}.json").read_bytes())["cause"] == "no_run"
    ]
    # a failed push: the same commit reached the remote later, and the cut had not advanced
    retried = [e["day"] for e in nc.events(repo)
               if e["event"] == "push_failed" and good.get(e["day"], {}).get("commit") == e["commit"]]

    runs = {r["slot"]: r for r in runs_all if r["status"] == "emitted"}
    mine = [runs[s] for s in judged if s in runs]
    complete = len(mine) == len(judged)

    def p95(values):
        values = sorted(values)
        return values[math.ceil(0.95 * len(values)) - 1] if values else None

    seconds = p95([r["seconds"] for r in mine])
    satellite = [r["satellite_s"] for r in mine if r.get("satellite_s") is not None]
    metar = _metar_latencies(repo, judged)
    rss = max((r["rss_mb"] for r in mine), default=None)
    swap = [r["swap_used_gb"] for r in mine if r.get("swap_used_gb") is not None]
    unmeasured = [s for s in judged if runs.get(s, {}).get("swap_used_gb") is None]
    growth = max(swap) - swap[0] if swap else None
    disk = min((r["free_disk_gb"] for r in mine), default=None)
    parity_path = live_root / "parity.json"
    found = json.loads(parity_path.read_text()) if parity_path.is_file() else None
    if found and (found.get("attempt") != attempt_id(attempt) or found["slots"] != judged):
        found = None
    used = sorted({where[p][0] for s in slots for p in where if p.endswith(f"/{s[:8]}/{s[9:]}.json")})

    criteria = {
        "amendment_a2_sealed": a2,
        "one_attempt": criterion(not changed, changed=changed),
        "no_lost_emission": criterion(not missing, missed=missing),
        "chain": criterion(chain is None, error=chain),
        "remote_evidence": criterion(good and not errors, errors=errors),
        "index_stamped_by_both_tsas": criterion(
            used and all(len(good[d]["tsas"]) == len(cfg.tsas) for d in used),
            indexes={d: good[d]["tsas"] for d in used}),
        "every_emission_stamped": criterion(not unstamped, unstamped=unstamped),
        "stamped_before_t0": criterion(not late, late=late),
        "all_in_a_verified_index": criterion(not unsealed and not missing, pending=unsealed),
        "late_stamp_after_index_still_confirmatory": criterion(after_index, slots=after_index),
        "reconciliation": criterion(reconciled, slots=reconciled),
        "failed_push_retried": criterion(retried, indexes=retried),
        "latencies": criterion(
            complete and len(satellite) == len(judged) and p95(satellite) <= SATELLITE_P95_LIMIT_S and metar["n"],
            satellite_p95_s=p95(satellite), emissions_with_satellite_time=len(satellite), metar_min=metar,
            satellite_publication_min=_stats(
                [r["sat_publication_min"] for r in mine if r.get("sat_publication_min") is not None])),
        "p95_seconds": criterion(complete and seconds <= P95_LIMIT_S, value=seconds, runs=len(mine)),
        "rss_mb": criterion(complete and rss <= RSS_LIMIT_MB, value=rss),
        "swap_growth_gb": criterion(not unmeasured and growth <= SWAP_GROWTH_LIMIT_GB, value=growth,
                                    pending=bool(unmeasured), unmeasured=unmeasured),
        "free_disk_gb": criterion(disk is not None and disk >= live.MIN_DISK_GB, value=disk),
        "parity": criterion(found and found["share"] <= PARITY_LIMIT, share=found and found["share"],
                            pending=found is None),
    }
    return {"attempt": attempt["name"], "first": slots[0], "last": slots[-1],
            "passed": all(c["ok"] for c in criteria.values()), "criteria": criteria,
            "amendment_a4": a4, "accepted_low_ram_slots": accepted,
            "emissions_stamped_by_tsa": per_tsa, "emission_stamps_by_chain_version": chain_versions,
            "index_chain_versions": {day: found["chain_versions"] for day, found in good.items()}}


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


def parity(repo: Path | str, slots: Sequence[str], iem: Mapping[str, pd.DataFrame], *, attempt: str | None = None) -> dict:
    """``iem``: per airport the IEM rows ``valid, metar``; ``attempt``: :func:`attempt_id`.  A case is an airport of an
    emission usable on either side; it differs if any METAR feature or usability does.  Both sides go through the same
    reader and features."""
    repo = Path(repo)
    reader = AsofReader(live=False, **LATENCIES)
    reports = {icao: sorted(from_iem(icao, iem[icao]), key=lambda r: r.observed_at) for icao in PHASE7_AIRPORTS}
    cases, differing, causes, columns = 0, 0, {}, {}
    for slot in slots:
        path = repo / f"inputs/{slot[:8]}/{slot[9:]}.json"
        if not path.is_file():
            raise ValueError(f"no inputs for {slot}")
        doc = json.loads(path.read_bytes())
        if doc.get("schema") not in live.READ_INPUTS_SCHEMAS:
            raise live.LiveError(f"inputs schema {doc.get('schema')!r}: only "
                                 f"{' or '.join(map(repr, live.READ_INPUTS_SCHEMAS))} is read")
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
    return {"attempt": attempt, "slots": list(slots), "cases": cases, "differing": differing,
            "share": differing / cases, "causes": causes, "columns": columns, "limit": PARITY_LIMIT}

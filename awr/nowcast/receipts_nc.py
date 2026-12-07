"""Receipts of the nowcast window (protocol 15.2; plan 7.2): two TSA stamps, the daily index and its push.

Everything is derived from the files of the receipts working copy, so every step can be repeated:

* **Authorities.**  Names, URLs, certificate chains and the pause an authority asks for between requests
  (``min_interval_s``) come only from the configuration; at least two.  OpenSSL 3 is required (:func:`openssl3`).
* **Stamps.**  ``stamps/<tsa>/YYYYMMDD/HHMM.tsr`` for a manifest and ``stamps/<tsa>/index/YYYYMMDD.tsr`` for an
  index.  A response is stored only after ``openssl ts -verify`` against the pinned chain of its TSA, always on the
  bytes already on disk.  :func:`after` is the burst of the emission; :func:`retry` the later attempts (one per run
  of the seal job, every 10 min, for 6 h).  One request at a time per file and authority (:func:`attempt`).
* **Index.**  ``index/YYYYMMDD.json`` lists path and SHA-256 of every immutable file listed in no earlier index.  It
  stays pending, on the same bytes, until **every** authority has stamped it (asked again every 10 min for 6 h, then
  every hour, without limit: amendment A2.3); the index and all its stamps go in one commit.  A new one is built only when every earlier one is verified on the remote (:func:`seal`).
* **Destination.**  Nothing is fetched or pushed unless the effective URLs of the remote are those of the repository of
  the configuration and the working copy is on the expected branch (:func:`destination`).
* Not evidence: ``.seal.json`` (a cache of verified commits), ``.events.jsonl``, ``.locks/``, ``.seal.lock``,
  ``.stamps.log``, ``.drill.json`` and ``keys/``.

Every stamp, when received and later, is verified at its signed ``genTime`` with OpenSSL 3 (``-attime``) against one
pinned chain version of its authority, and the record names which (amendment A2.2); revocation is not checked.

Only the four pure functions of :mod:`awr.receipts` are imported: phase 7 is not touched.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
import requests

import awr  # noqa: F401  (sets SSL_CERT_FILE)
from awr.nowcast import live
from awr.nowcast.gentime import timestamp_time
from awr.nowcast.tramo import utc
from awr.receipts import request_timestamp

_signed_at = timestamp_time  # the genTime openssl itself will be asked to verify at

CONFIG_PATH = Path(__file__).resolve().parents[2] / "results/phase8/receipts_config.json"
ATTEMPT_S = 20
BURST_ATTEMPTS = 3
RETRY_FOR = pd.Timedelta(hours=6)
SLOW_EVERY = pd.Timedelta(minutes=55)  # "every hour" for a job that runs every 10 min, with its jitter
SEAL_AFTER = pd.Timedelta(minutes=30)  # a day is sealed from 00:30 UTC of the next one
LOCK_WAIT_S = 60
GIT_TIMEOUT_S = 180
INDEX_SCHEMA = "awr-nowcast-index-v1"
LEADS = range(1, 7)
GIT_IDENTITY = ("-c", "user.name=awr-nowcast", "-c", "user.email=awr-nowcast@users.noreply.invalid",
                "-c", "commit.gpgsign=false")
ACCEPTED_ACTIVITY = ("push", "branch_creation")
ENTRY_FIELDS = ("id", "before", "after", "ref", "timestamp", "activity_type")
EVIDENCE = ("manifest/*/*.json", "inputs/*/*.json", "missed/*/*.json", "stamps/*/*/*.tsr")
KEY_COLUMNS = ("slot", "t0", "icao", "lead", "valid_time", "deadline", "manifest_sha256")

HttpPost = Callable[[str, bytes, dict], bytes]


class ReceiptsError(RuntimeError):
    """The receipts on disk, the configuration or the repository cannot be used."""


@dataclass(frozen=True)
class Tsa:
    name: str
    url: str
    ca_file: str  # relative to the working copy
    untrusted: str
    ca_sha256: str
    untrusted_sha256: str
    min_interval_s: float = 0.0  # at least this between two requests, unless waiting would miss t0
    chain_version: int = 1  # of the four fields above (A2.2)
    # Other pinned versions (a rotation adds one, never removes): ``{version, ca_file, untrusted, ca_sha256,
    # untrusted_sha256}``
    extra_chains: tuple | list = ()

    def chain(self, repo: Path) -> tuple[Path, Path]:
        """The two certificate files in force, only if they are the pinned ones."""
        return self.chains(repo)[0]

    def chains(self, repo: Path) -> list[tuple[Path, Path]]:
        """Every pinned chain, the one in force first."""
        current = {"ca_file": self.ca_file, "untrusted": self.untrusted, "ca_sha256": self.ca_sha256,
                   "untrusted_sha256": self.untrusted_sha256}
        found = []
        for entry in (current, *self.extra_chains):
            pair = []
            for relative, digest in ((entry["ca_file"], entry["ca_sha256"]),
                                     (entry["untrusted"], entry["untrusted_sha256"])):
                path = Path(repo) / relative
                if not path.is_file() or file_sha256(path) != digest:
                    raise ReceiptsError(f"{self.name}: {relative} is missing or is not the pinned certificate")
                pair.append(path)
            found.append((pair[0], pair[1]))
        return found

    def versions(self) -> list[int]:
        """In the order of :meth:`chains`."""
        return [self.chain_version, *(entry["version"] for entry in self.extra_chains)]

    def files(self) -> list[str]:
        return [e[k] for e in ({"ca_file": self.ca_file, "untrusted": self.untrusted}, *self.extra_chains)
                for k in ("ca_file", "untrusted")]


@dataclass(frozen=True)
class Config:
    owner: str
    repo: str
    tsas: tuple[Tsa, ...]
    remote: str = "origin"
    branch: str = "main"
    api_base: str = "https://api.github.com"
    token_env: str = "AWR_RECEIPTS_TOKEN"
    test_remote: str | None = None  # a local repository, only for tests: never read from the configuration file

    def __post_init__(self):
        if len({t.name for t in self.tsas}) < 2 or len({t.name for t in self.tsas}) != len(self.tsas):
            raise ReceiptsError("the configuration needs two time-stamping authorities with different names")

    @classmethod
    def load(cls, path: Path | str = CONFIG_PATH) -> Config:
        doc = json.loads(Path(path).read_text())
        names = ("owner", "repo", "remote", "branch", "api_base", "token_env")
        return cls(tsas=tuple(Tsa(**t) for t in doc["tsas"]), **{k: doc[k] for k in names if k in doc})


# --------------------------------------------------------------------------- small helpers
def file_sha256(path: Path | str) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


_clock, _sleep = time.time, time.sleep  # of the pause between requests


def _now() -> pd.Timestamp:
    return pd.Timestamp.now("UTC")


def _iso(t) -> str:
    return utc(t).isoformat().replace("+00:00", "Z")


def _append(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as handle:
        handle.write(json.dumps(row, sort_keys=True) + "\n")


def _checked(repo: Path | str) -> Path:
    repo = Path(repo).expanduser()
    if "phase7" in repo.resolve().parts:
        raise ReceiptsError(f"phase 8 never writes under phase7: {repo}")
    return repo


def slot_t0(relative: str) -> pd.Timestamp:
    """``manifest/YYYYMMDD/HHMM.json`` -> t0."""
    _, day, name = relative.split("/")
    return utc(pd.to_datetime(day + name[:4], format="%Y%m%d%H%M"))


def stamp_rel(relative: str, tsa: str) -> str:
    """The stamp of ``manifest/D/HHMM.json`` or of ``index/D.json``."""
    parts = relative.removesuffix(".json").split("/")
    tail = parts[1:] if parts[0] == "manifest" else ["index", *parts[1:]]
    return "/".join(["stamps", tsa, *tail]) + ".tsr"


# --------------------------------------------------------------------------- openssl
OPENSSL_DIRS = ("/opt/homebrew/bin", "/usr/local/bin")
_openssl_found: dict[str, str] = {}


def openssl3(path: str | None = None) -> str:
    """An OpenSSL 3 (or later) binary: the one of ``PATH``, else Homebrew's.  The LibreSSL of macOS rejects the
    responses of some authorities (amendment A2), so anything else is an error, never a silent "does not verify"."""
    path = os.environ.get("PATH", "") if path is None else path
    if path not in _openssl_found:
        seen = []
        for candidate in (shutil.which("openssl", path=path), *(f"{d}/openssl" for d in OPENSSL_DIRS)):
            if not candidate or not os.access(candidate, os.X_OK):
                continue
            version = subprocess.run([candidate, "version"], capture_output=True, text=True, timeout=30).stdout.split()
            if version[:1] == ["OpenSSL"] and int(version[1].split(".")[0]) >= 3:
                _openssl_found[path] = candidate
                break
            seen.append(f"{candidate}: {' '.join(version[:2])}")
        else:
            raise ReceiptsError(f"OpenSSL 3 is needed to verify the time stamps; found {seen or 'none'}")
    return _openssl_found[path]


# --------------------------------------------------------------------------- stamps
def http_post(url: str, data: bytes, headers: dict) -> bytes:
    """THE request to a TSA, bounded in wall time (a read timeout alone lets a trickling answer run on)."""
    box: dict = {}

    def run():
        try:
            response = requests.post(url, data=data, headers=headers, timeout=ATTEMPT_S)
            response.raise_for_status()
            box["body"] = response.content
        except Exception as error:  # noqa: BLE001 - re-raised in the caller
            box["error"] = error

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(ATTEMPT_S)
    if thread.is_alive():
        raise TimeoutError(f"no answer in {ATTEMPT_S} s")
    if "error" in box:
        raise box["error"]
    return box["body"]


def _pace(repo: Path, tsa: Tsa, deadline: pd.Timestamp | None, now: Callable[[], pd.Timestamp]) -> None:
    """Wait until ``tsa.min_interval_s`` have passed since the last request to it from any process of this working
    copy.  A request still before its ``deadline`` (t0) is not delayed past it: then it goes at once."""
    if not tsa.min_interval_s:
        return
    last = repo / ".locks" / f"{tsa.name}.last"
    while True:
        with open(repo / ".locks" / f"{tsa.name}.pace", "w") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)  # never held while waiting
            at = _clock()
            wait = min(float(last.read_text()) + tsa.min_interval_s - at, tsa.min_interval_s) if last.is_file() else 0
            missed = deadline is not None and now() < deadline <= now() + pd.Timedelta(seconds=max(wait, 0))
            if wait <= 0 or missed:
                last.write_text(repr(at))
                return
        _sleep(wait)


def attempt(repo: Path, relative: str, tsa: Tsa, post: HttpPost | None = None,
            now: Callable[[], pd.Timestamp] = _now) -> bool:
    """One request for the bytes of ``relative`` as they are on disk.  Stores the response only if it verifies.

    A stored stamp counts only if it still verifies.  One that does not is set aside and asked again over the same
    bytes, unless it is under custody (committed or listed in an index): then :class:`ReceiptsError`."""
    target = repo / stamp_rel(relative, tsa.name)
    # One request at a time for this file and authority, across processes: otherwise an answer with a later genTime
    # that arrives first would take the name and the earlier one would be thrown away.
    lock = repo / ".locks" / (stamp_rel(relative, tsa.name).replace("/", "_") + ".lock")
    lock.parent.mkdir(exist_ok=True)
    with open(lock, "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)  # the holder is bounded by the wall limit of its request
        if target.is_file():
            if verified_at_gentime(repo, tsa, target.read_bytes(), file_sha256(repo / relative)) is not None:
                return True
            _set_aside(repo, target)
        t0 = slot_t0(relative) if relative.startswith("manifest/") else None
        _pace(repo, tsa, t0 if t0 is not None and now() < t0 else None, now)
        return _request(repo, relative, tsa, target, post)


def _set_aside(repo: Path, target: Path) -> None:
    """Move a stamp that does not verify out of the evidence, keeping its bytes in ``.quarantine/``."""
    name = target.relative_to(repo).as_posix()
    if not git(repo, "ls-files", "--error-unmatch", "--", name, check=False).returncode or name in listed(repo):
        raise ReceiptsError(f"integrity: {name} is under custody and does not verify")
    kept = repo / ".quarantine" / f"{name.replace('/', '_')}.{file_sha256(target)[:12]}"
    kept.parent.mkdir(exist_ok=True)
    os.replace(target, kept)
    _append(repo / ".stamps.log", {"at": _iso(_now()), "file": name, "set_aside": kept.name})


def _request(repo: Path, relative: str, tsa: Tsa, target: Path, post: HttpPost | None) -> bool:
    openssl = openssl3()
    tsa.chains(repo)
    digest = file_sha256(repo / relative)
    error = version = None
    try:
        response = request_timestamp(digest, tsa.url, post or http_post, openssl)
        version = verified_at_gentime(repo, tsa, response, digest)
        if version is None:
            error = "response does not verify"
        else:
            timestamp_time(response, openssl)
            live._write(target, response, immutable=True)
    except Exception as failure:  # noqa: BLE001 - a TSA that fails is retried, never fatal
        error = f"{type(failure).__name__}: {failure}"[:200]
    _append(repo / ".stamps.log", {"at": _iso(_now()), "tsa": tsa.name, "file": relative, "chain_version": version,
                                    "error": error})
    return error is None


def burst(repo: Path, relative: str, tsas: Sequence[Tsa], *, until: pd.Timestamp, post: HttpPost | None = None,
          now: Callable[[], pd.Timestamp] = _now, attempts: int = BURST_ATTEMPTS) -> None:
    """All TSAs at once; up to ``attempts`` each, the second and later ones only before ``until``."""
    for tsa in tsas:
        tsa.chain(repo)  # a wrong certificate is an error of this step, not a silent failure of a thread
    openssl3()
    errors: list[ReceiptsError] = []

    def one(tsa):
        for i in range(attempts):
            if i and now() >= until:
                return
            try:
                if attempt(repo, relative, tsa, post, now):
                    return
            except ReceiptsError as error:
                errors.append(error)
                return

    threads = [threading.Thread(target=one, args=(tsa,)) for tsa in tsas]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    if errors:
        raise errors[0]


def verify_at_gentime(response: bytes, sha256_hex: str, ca: Path | str, untrusted: Path | str) -> bool:
    """``openssl ts -verify`` with OpenSSL 3 and the verification time set to the signed ``genTime`` (A2.2)."""
    openssl = openssl3()
    try:
        at = str(int(_signed_at(response, openssl).timestamp()))
    except Exception:  # noqa: BLE001 - not a time-stamp response
        return False
    with tempfile.TemporaryDirectory() as folder:
        reply = Path(folder) / "reply.tsr"
        reply.write_bytes(response)
        command = [openssl, "ts", "-verify", "-digest", sha256_hex, "-in", str(reply), "-CAfile", str(ca),
                   "-untrusted", str(untrusted), "-attime", at]
        return subprocess.run(command, capture_output=True, timeout=60).returncode == 0


def verified_at_gentime(repo: Path, tsa: Tsa, response: bytes, sha256_hex: str) -> int | None:
    """The version of the pinned chain ``response`` verifies against at its ``genTime``, or None."""
    for version, (ca, untrusted) in zip(tsa.versions(), tsa.chains(repo), strict=True):
        if verify_at_gentime(response, sha256_hex, ca, untrusted):
            return version
    return None


def valid_stamps(repo: Path, relative: str, tsas: Sequence[Tsa]) -> dict[str, pd.Timestamp]:
    """``{tsa: genTime}`` of the stored stamps that verify against the bytes of ``relative`` now."""
    repo = Path(repo)
    out = {}
    for tsa in tsas:
        path = repo / stamp_rel(relative, tsa.name)
        if path.is_file():
            response = path.read_bytes()
            if verified_at_gentime(repo, tsa, response, file_sha256(repo / relative)) is not None:
                out[tsa.name] = timestamp_time(response, openssl3())
    return out


def k7_time(repo: Path, relative: str, tsas: Sequence[Tsa]) -> pd.Timestamp | None:
    """The ``genTime`` of the first valid stamp of the emission."""
    return min(valid_stamps(repo, relative, tsas).values(), default=None)


def confirmatory_leads(t0: pd.Timestamp, gentime: pd.Timestamp | None) -> tuple[int, ...]:
    if gentime is None:
        return ()
    return tuple(k for k in LEADS if utc(gentime) <= utc(t0) + pd.Timedelta(hours=k - 1))


# --------------------------------------------------------------------------- git
def git(repo: Path, *args: str, check: bool = True, input_: bytes | None = None) -> subprocess.CompletedProcess:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    try:
        result = subprocess.run(["git", *GIT_IDENTITY, "-C", str(repo), *args], capture_output=True, env=env,
                                input=input_, timeout=GIT_TIMEOUT_S)
    except subprocess.TimeoutExpired as error:
        if check:
            raise ReceiptsError(f"git {args[0]} did not finish in {GIT_TIMEOUT_S} s") from error
        return subprocess.CompletedProcess(args, 124, b"", b"timeout")
    if check and result.returncode:
        raise ReceiptsError(f"git {args[0]} failed: {result.stderr.decode(errors='replace').strip()[:300]}")
    return result


def branch_of(repo: Path) -> str:
    """The branch of the working copy: ``main`` for the window, ``ensayo/...`` for a rehearsal."""
    return git(repo, "symbolic-ref", "--short", "HEAD").stdout.decode().strip()


def _commit_adding(repo: Path, relative: str) -> str | None:
    result = git(repo, "log", "--diff-filter=A", "--format=%H", "--", relative, check=False)
    found = result.stdout.decode().split() if result.returncode == 0 else []
    return found[-1] if found else None


def _blob_digests(repo: Path, commit: str, paths: Sequence[str]) -> list[str | None]:
    """SHA-256 of every ``paths`` as stored in ``commit`` (None: not there)."""
    query = "".join(f"{commit}:{p}\n" for p in paths).encode()
    out = git(repo, "cat-file", "--batch", input_=query).stdout
    digests, at = [], 0
    for _ in paths:
        end = out.index(b"\n", at)
        header = out[at:end].split()
        at = end + 1
        if header[-1] == b"missing":
            digests.append(None)
            continue
        size = int(header[2])
        digests.append(hashlib.sha256(out[at:at + size]).hexdigest())
        at += size + 1
    return digests


def allowed_urls(cfg: Config) -> set[str]:
    if cfg.test_remote:
        return {cfg.test_remote}
    name = f"{cfg.owner}/{cfg.repo}"
    return {f"{prefix}{name}{suffix}" for prefix in ("https://github.com/", "git@github.com:", "ssh://git@github.com/")
            for suffix in ("", ".git")}


def destination(repo: Path, cfg: Config, branch: str) -> None:
    """Raise unless fetch and push of ``cfg.remote`` really go to the repository of the configuration (the URLs after
    any ``insteadOf`` rewrite) and the working copy is on ``branch``: the configured one, or a rehearsal's."""
    if branch != cfg.branch and not branch.startswith("ensayo/"):
        raise ReceiptsError(f"branch {branch!r} is neither {cfg.branch!r} nor an ensayo/ branch")
    if branch_of(repo) != branch:
        raise ReceiptsError(f"the working copy is on {branch_of(repo)!r}, not on {branch!r}")
    for push in ((), ("--push",)):
        urls = git(repo, "remote", "get-url", "--all", *push, cfg.remote).stdout.decode().split()
        if not urls or set(urls) - allowed_urls(cfg):
            raise ReceiptsError(f"the {'push' if push else 'fetch'} destination of {cfg.remote} is not the "
                                f"repository of the configuration")


def events(repo: Path) -> list[dict]:
    path = Path(repo) / ".events.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.is_file() else []


# --------------------------------------------------------------------------- index
def inventory(repo: Path) -> list[str]:
    """Every immutable evidence file there is now (temporaries and ``.pending`` match none of the patterns)."""
    return sorted(p.relative_to(repo).as_posix() for pattern in EVIDENCE for p in Path(repo).glob(pattern))


def indexes(repo: Path) -> list[tuple[str, dict]]:
    return [(p.stem, json.loads(p.read_bytes())) for p in sorted(Path(repo).glob("index/*.json"))]


def listed(repo: Path) -> set[str]:
    return {f["path"] for _, doc in indexes(repo) for f in doc["files"]}


def verified(repo: Path) -> dict[str, str]:
    """``{date: commit}`` of the indexes whose push was verified."""
    path = Path(repo) / ".seal.json"
    return json.loads(path.read_text())["verified"] if path.is_file() else {}


def _file_day(relative: str) -> str:
    """The day a file belongs to (``YYYYMMDD``)."""
    parts = relative.split("/")
    if parts[0] != "stamps":
        return parts[1]
    return parts[3].removesuffix(".tsr") if parts[2] == "index" else parts[2]


def _locked_inventory(repo: Path) -> list[str]:
    """The names under the repository lock (listing only: the files are immutable and are hashed afterwards)."""
    deadline = time.monotonic() + LOCK_WAIT_S
    while True:
        with live.repo_lock(repo) as got:
            if got:
                return inventory(repo)
        if time.monotonic() > deadline:
            raise ReceiptsError("the repository lock stayed taken")
        time.sleep(0.2)


def write_index(repo: Path, day: str, paths: Sequence[str], inventory_at) -> Path:
    """Publish ``index/<day>.json``; refused if a path is already listed or the day already has one."""
    repo = Path(repo)
    again = sorted(set(paths) & listed(repo))
    if again:
        raise ReceiptsError(f"already listed in an index: {again[:3]}")
    earlier = indexes(repo)
    previous = None
    if earlier:
        name = f"index/{earlier[-1][0]}.json"
        previous = {"path": name, "sha256": file_sha256(repo / name)}
    doc = {"schema": INDEX_SCHEMA, "date": day, "inventory_at": _iso(inventory_at), "previous": previous,
           "files": [{"path": p, "sha256": file_sha256(repo / p)} for p in sorted(paths)]}
    path = repo / f"index/{day}.json"
    live._write(path, live._bytes(doc), immutable=True)
    return path


def _push(repo: Path, cfg: Config, branch: str, day: str, commit: str) -> bool:
    """Push ``commit``.  Rehearsal drill ``fail_push``: the first push of the attempt really fails (a remote that does
    not exist), so that the retry of the same commit is exercised."""
    drill = repo / ".drill.json"
    target = cfg.remote
    if (branch.startswith("ensayo/") and drill.is_file() and json.loads(drill.read_text()).get("fail_push")
            and not any(e["event"] == "push_failed" and e["drill"] for e in events(repo))):
        target = str(repo / ".drill-no-remote")
    ok = not git(repo, "push", "-q", target, f"{commit}:refs/heads/{branch}", check=False).returncode
    if not ok:
        _append(repo / ".events.jsonl", {"event": "push_failed", "at": _iso(_now()), "day": day, "commit": commit,
                                         "drill": target != cfg.remote})
    return ok


def _finish(repo: Path, day: str, cfg: Config, branch: str, post, now, http_get) -> str:
    """Stamp, commit, push and verify ``index/<day>.json``; safe to repeat until it says ``sealed``."""
    relative = f"index/{day}.json"
    doc = json.loads((repo / relative).read_bytes())
    files = [f["path"] for f in doc["files"]]
    wanted = [file_sha256(repo / relative), *(f["sha256"] for f in doc["files"])]
    for f in doc["files"]:
        if not (repo / f["path"]).is_file() or file_sha256(repo / f["path"]) != f["sha256"]:
            raise ReceiptsError(f"{f['path']} was altered or deleted after being listed")
    commit = _commit_adding(repo, relative)
    if commit is None:
        # One request per missing stamp and run (every 10 min) for 6 h, then one an hour: the bytes never change.
        asked = repo / ".locks" / f"index_{day}.asked"
        at = utc(now())
        slow = at - utc(doc["inventory_at"]) > RETRY_FOR
        if not (slow and asked.is_file() and at - utc(asked.read_text()) < SLOW_EVERY):
            asked.parent.mkdir(exist_ok=True)
            asked.write_text(_iso(at))
            burst(repo, relative, cfg.tsas, until=at, post=post, now=now, attempts=1)
        if len(valid_stamps(repo, relative, cfg.tsas)) != len(cfg.tsas):
            return "unstamped"
        stamps = [stamp_rel(relative, t.name) for t in cfg.tsas]
        extra = [c for t in cfg.tsas for c in t.files()]
        extra += [p.relative_to(repo).as_posix() for p in repo.glob("activity/*.json")]
        spec = "\0".join([relative, *stamps, *files, *extra]).encode()
        git(repo, "add", "--pathspec-from-file=-", "--pathspec-file-nul", input_=spec)
        git(repo, "commit", "-q", "-m", f"index {day}", "--pathspec-from-file=-", "--pathspec-file-nul", input_=spec)
        commit = _commit_adding(repo, relative)
    if not _push(repo, cfg, branch, day, commit):
        return "push_failed"
    if git(repo, "fetch", "-q", cfg.remote, f"refs/heads/{branch}", check=False).returncode:
        return "push_failed"
    if git(repo, "merge-base", "--is-ancestor", commit, "FETCH_HEAD", check=False).returncode:
        return "push_failed"
    if _blob_digests(repo, commit, [relative, *files]) != wanted:
        raise ReceiptsError(f"commit {commit} does not hold what index {day} lists")
    live._write(repo / ".seal.json", live._bytes({"verified": {**verified(repo), day: commit}}))
    _append(repo / ".events.jsonl", {"event": "sealed", "at": _iso(_now()), "day": day, "commit": commit})
    _store_activity(repo, day, commit, cfg, http_get)
    return "sealed"


def seal(repo: Path | str, cfg: Config, *, branch: str | None = None, now: Callable[[], pd.Timestamp] = _now, post: HttpPost | None = None,
         http_get=None, after_inventory: Callable[[], None] | None = None) -> str:
    """The daily step: finish the unverified index if there is one, else build the index due, if any.

    Returns ``sealed``, ``push_failed``, ``unstamped``, ``nothing_due`` or ``locked``.  The cut only advances on
    ``sealed``: with an unverified index no other is built.
    """
    repo = _checked(repo)
    branch = branch or cfg.branch
    destination(repo, cfg, branch)
    with open(repo / ".seal.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return "locked"
        done = verified(repo)
        waiting = [day for day, _ in indexes(repo) if day not in done]
        if waiting:
            return _finish(repo, waiting[0], cfg, branch, post, now, http_get)
        def missing_activity():  # an activity entry that was not there yet
            for earlier, commit in sorted(done.items())[-3:]:
                _store_activity(repo, earlier, commit, cfg, http_get)

        at = utc(now())
        day = f"{(at - SEAL_AFTER).normalize() - pd.Timedelta(days=1):%Y%m%d}"
        if (repo / f"index/{day}.json").exists():
            missing_activity()
            return "nothing_due"
        found = _locked_inventory(repo)
        at = utc(now())  # the inventory is the one just taken
        missing_activity()
        old = listed(repo)
        pending = [p for p in found if p not in old]
        if not any(_file_day(p) <= day for p in pending):  # nothing of a day that has ended
            return "nothing_due"
        if after_inventory:
            after_inventory()
        write_index(repo, day, pending, at)
        return _finish(repo, day, cfg, branch, post, now, http_get)


# --------------------------------------------------------------------------- server record of the push
def load_token(name: str) -> None:
    """The GitHub token, in memory only, from ``gh auth token`` (as phase 7).  Never printed or written."""
    if os.environ.get(name):
        return
    try:
        result = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return  # the activity record is asked for again by a later run
    if result.returncode == 0 and result.stdout.strip():
        os.environ[name] = result.stdout.strip()


def default_http_get(url: str, headers: dict, params: dict) -> tuple[int, dict, object]:
    response = requests.get(url, headers=headers, params=params, timeout=30)
    return response.status_code, dict(response.headers), (response.json() if response.content else None)


def fetch_activity(cfg: Config, branch: str, commit: str, http_get=None) -> dict | None:
    """The entry of ``GET /repos/{owner}/{repo}/activity`` whose ``after`` is ``commit``."""
    http_get = http_get or default_http_get
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    token = os.environ.get(cfg.token_env)
    if token:
        headers["Authorization"] = f"Bearer {token}"
    url = f"{cfg.api_base}/repos/{cfg.owner}/{cfg.repo}/activity"
    params = {"per_page": 100, "ref": f"refs/heads/{branch}"}
    for _ in range(20):
        status, answered, body = http_get(url, headers, params)
        if status != 200 or not isinstance(body, list):
            raise ReceiptsError(f"activity API answered {status}")
        for entry in body:
            if entry.get("after") == commit and entry.get("activity_type") in ACCEPTED_ACTIVITY:
                return {k: entry.get(k) for k in ENTRY_FIELDS}
        link = {k.lower(): v for k, v in answered.items()}.get("link", "")
        found = re.search(r'<([^>]*)>;\s*rel="next"', link)
        if not found or not found[1].startswith(cfg.api_base + "/"):  # the token only goes to the API
            return None
        url, params = found[1], {}
    return None


def _store_activity(repo: Path, day: str, commit: str, cfg: Config, http_get) -> None:
    """``activity/<day>.json``, committed with the next push.  A failure is retried by a later run."""
    path = repo / f"activity/{day}.json"
    if path.is_file():
        return
    try:
        entry = fetch_activity(cfg, branch_of(repo), commit, http_get)
    except Exception as error:  # noqa: BLE001 - custody is the push; its record can be asked for again
        _append(repo / ".stamps.log", {"at": _iso(_now()), "activity": day, "error": type(error).__name__})
        return
    if entry:
        live._write(path, live._bytes({"commit": commit, "index": f"index/{day}.json", "entry": entry}))


# --------------------------------------------------------------------------- the emission's burst and the retries
def deferred(repo: Path, relative: str) -> bool:
    """Rehearsal drill (protocol 15.3): the slots named in ``.drill.json`` get no stamp until an index lists their
    manifest, so that their stamp arrives after the daily index.  Ignored outside an ``ensayo/`` branch."""
    path = Path(repo) / ".drill.json"
    if not path.is_file() or relative.split("/")[-1][:4] not in json.loads(path.read_text())["defer"]:
        return False
    return branch_of(repo).startswith("ensayo/") and relative not in listed(repo)


def after(result, *, cfg: Config | None = None, post: HttpPost | None = None,
          now: Callable[[], pd.Timestamp] = _now) -> None:
    """``phase8_emit.py --after``: stamp the manifests of ``Result.handoff`` (safe to repeat).

    A manifest older than the retry window is left alone.  Missed entries are not stamped on their own: they are
    chained and listed in the daily index."""
    if not result.handoff:
        return
    cfg = cfg or Config.load()
    repo = _checked(Path(result.handoff[0]).parents[2])
    errors = []
    for path in reversed(result.handoff):  # the newest first: it is the one a lead may still depend on
        relative = Path(path).relative_to(repo).as_posix()
        if not relative.startswith("manifest/") or deferred(repo, relative):
            continue
        t0 = slot_t0(relative)
        if now() > t0 + RETRY_FOR:
            continue
        try:
            burst(repo, relative, cfg.tsas, until=t0, post=post, now=now,
                  attempts=BURST_ATTEMPTS if now() < t0 else 1)
        except ReceiptsError as error:  # an older one must not keep the rest without a stamp
            errors.append(error)
    if errors:
        raise errors[0]


def retry(repo: Path | str, cfg: Config, *, now: Callable[[], pd.Timestamp] = _now,
          post: HttpPost | None = None) -> int:
    """One attempt per missing stamp of the manifests whose t0 is at most 6 h old (a pending index is stamped by
    :func:`seal` until it has all of them).  Returns the number of stamps still missing among them."""
    repo = _checked(repo)
    at = utc(now())
    days = {f"{at - pd.Timedelta(days=d):%Y%m%d}" for d in (0, 1)}
    found = [p.relative_to(repo).as_posix() for d in days for p in repo.glob(f"manifest/{d}/*.json")]
    wanted = [r for r in sorted(found, reverse=True) if at - RETRY_FOR <= slot_t0(r) and not deferred(repo, r)]
    missing = [0] * len(cfg.tsas)
    errors: list[ReceiptsError] = []

    def one(i, tsa):
        for relative in wanted:
            try:
                missing[i] += not attempt(repo, relative, tsa, post, now)
            except ReceiptsError as error:
                errors.append(error)

    for tsa in cfg.tsas:
        tsa.chain(repo)
    openssl3()
    threads = [threading.Thread(target=one, args=(i, tsa)) for i, tsa in enumerate(cfg.tsas)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    if errors:
        raise errors[0]
    return sum(missing)


# --------------------------------------------------------------------------- keys for the blind counter
def key_rows(manifest: dict, sha256: str, risk: str) -> Iterable[tuple]:
    t0 = utc(manifest["t0"])
    for icao, lead in manifest["keys"][risk]:
        yield (manifest["slot"], t0, icao, int(lead), t0 + pd.Timedelta(hours=lead),
               t0 + pd.Timedelta(hours=lead - 1), sha256)


def write_keys(repo: Path | str) -> None:
    """``keys/nowcast_{wind,fog}.parquet``: the cases without any probability.  Local and rebuilt from the
    manifests (only those not yet in the file are read)."""
    repo = _checked(repo)
    manifests = sorted(repo.glob("manifest/*/*.json"))
    for risk in ("wind", "fog"):
        path = repo / f"keys/nowcast_{risk}.parquet"
        old = pd.read_parquet(path) if path.is_file() else pd.DataFrame(columns=list(KEY_COLUMNS))
        known = set(old["slot"])
        rows = []
        for manifest in manifests:
            if f"{manifest.parent.name}T{manifest.stem}" in known:
                continue
            data = manifest.read_bytes()
            rows += key_rows(json.loads(data), hashlib.sha256(data).hexdigest(), risk)
        if not rows:
            continue
        new = pd.DataFrame(rows, columns=list(KEY_COLUMNS))
        table = new if old.empty else pd.concat([old, new], ignore_index=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        table.to_parquet(temporary, index=False)
        os.replace(temporary, path)

"""Phase 7, block M6: the K7 receipt (plan v4, section 9.2).

A pass is confirmatory only if its manifest was recorded OUTSIDE before the label could exist.  The receipt is
the **server's record** of the push, not the commit date (the author sets that):

1. the manifest is committed to the receipts repository and pushed (:func:`commit_and_push`, one commit per pass);
2. the receipt is the entry of ``GET /repos/{owner}/{repo}/activity`` whose ``after`` field is the SHA of the
   commit, with its ``timestamp`` (:func:`fetch_activity_entry`);
3. the entry is kept in ``receipts/{sha}.json`` and committed with the NEXT push (:func:`store_receipt`);
4. when the test opens, the entry is requested again and compared (:func:`verify_receipt`);
5. safeguard: 7 days after the first push, :func:`check_recoverable` asks whether the entry can still be
   retrieved; if not, from that day every manifest also carries an RFC 3161 time stamp of its SHA-256
   (``openssl ts``; :func:`request_timestamp`, :func:`verify_timestamp`) and the earlier cases without a
   recoverable receipt become "reconstructed".

Nothing here creates a repository or talks to a network by itself: the destination is a
:class:`ReceiptsConfig`, the HTTP calls are injectable (``http_get``, ``http_post``) and the git remote is whatever
``remote`` names in the working copy.  No credential is read from disk; the API token, if any, comes from the
environment variable named in the configuration.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pandas as pd

from awr.prospective_common import (
    RESULTS,
    ProspectiveError,
    is_sha256,
    iso,
    read_json,
    sha256_file,
    utc,
    write_json,
)

CONFIG_PATH = RESULTS / "receipts_config.json"
GIT_IDENTITY = ("-c", "user.name=awr-prospective", "-c", "user.email=awr-prospective@users.noreply.invalid",
                "-c", "commit.gpgsign=false")
ACCEPTED_ACTIVITY = ("push", "branch_creation")  # a force push or any rewrite is not a receipt
ENTRY_FIELDS = ("id", "before", "after", "ref", "timestamp", "activity_type")
RECOVERABILITY_DAYS = 7
RFC3161_FLAG = "receipts/rfc3161_required.json"


@dataclass(frozen=True)
class ReceiptsConfig:
    """Where the receipts live.  Left configurable: the coordinator creates the repository with Francisco."""

    owner: str
    repo: str
    remote: str = "origin"
    branch: str = "main"
    api_base: str = "https://api.github.com"
    token_env: str = "AWR_RECEIPTS_TOKEN"  # name of the environment variable that holds the API token, if any
    tsa_url: str | None = None  # RFC 3161 server used by the safeguard; nothing is sent until it is called
    local_path: str | None = None  # local working copy of the receipts repository (``~`` allowed); used by the daily pass

    @classmethod
    def load(cls, path: Path | str = CONFIG_PATH) -> ReceiptsConfig:
        d = read_json(path)
        if d is None:
            raise ProspectiveError(f"no receipts repository configured ({path}): the coordinator sets it with Francisco")
        return cls(**d)


# =========================================================================== git
def git(repo: Path | str, *args: str, check: bool = True, text: bool = True) -> subprocess.CompletedProcess:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1"}
    res = subprocess.run(["git", *GIT_IDENTITY, "-C", str(repo), *args], capture_output=True, text=text, env=env)
    if check and res.returncode != 0:
        err = res.stderr if text else res.stderr.decode(errors="replace")
        raise ProspectiveError(f"git {' '.join(args)} failed: {err.strip()}")
    return res


def head_sha(repo: Path | str) -> str:
    return git(repo, "rev-parse", "HEAD").stdout.strip()


def commit_and_push(repo: Path | str, paths: list[str], message: str, cfg: ReceiptsConfig, *, push: bool = True) -> str:
    """One commit with ``paths`` (relative to the working copy) and, unless ``push`` is False, its push.  One commit
    per push on purpose: the receipt is the entry whose ``after`` is this commit.  Returns the commit SHA."""
    if not paths:
        raise ProspectiveError("nothing to commit")
    git(repo, "add", "--", *paths)
    git(repo, "commit", "-m", message, "--", *paths)
    sha = head_sha(repo)
    if push:
        git(repo, "push", cfg.remote, f"HEAD:refs/heads/{cfg.branch}")
    return sha


def commit_of(repo: Path | str, rel: str) -> str | None:
    """The commit that ADDED ``rel`` (a manifest is never rewritten, so it is also the one that sealed it)."""
    out = git(repo, "log", "--diff-filter=A", "--format=%H", "--", rel).stdout.split()
    return out[-1] if out else None


def blob_matches(repo: Path | str, sha: str, rel: str) -> bool:
    """The file in the working copy equals the one in the sealed commit."""
    res = git(repo, "show", f"{sha}:{rel}", check=False, text=False)
    return res.returncode == 0 and res.stdout == (Path(repo) / rel).read_bytes()


# =========================================================================== server record (GitHub activity API)
HttpGet = Callable[[str, dict, dict], tuple[int, dict, object]]


def default_http_get(url: str, headers: dict, params: dict) -> tuple[int, dict, object]:
    import requests

    r = requests.get(url, headers=headers, params=params, timeout=30)
    return r.status_code, dict(r.headers), (r.json() if r.content else None)


def _next_url(headers: dict) -> str | None:
    link = {k.lower(): v for k, v in headers.items()}.get("link", "")
    for part in link.split(","):
        if 'rel="next"' in part and "<" in part:
            return part[part.index("<") + 1: part.index(">")]
    return None


def iter_activity(cfg: ReceiptsConfig, http_get: HttpGet | None = None, max_pages: int = 20):
    """The entries of ``GET /repos/{owner}/{repo}/activity`` for the branch, newest first, following ``Link: next``."""
    http_get = http_get or default_http_get
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    token = os.environ.get(cfg.token_env)
    if token:
        headers["Authorization"] = f"Bearer {token}"
    url, params = f"{cfg.api_base}/repos/{cfg.owner}/{cfg.repo}/activity", {"per_page": 100, "ref": f"refs/heads/{cfg.branch}"}
    for _ in range(max_pages):
        status, hdrs, body = http_get(url, headers, params)
        if status != 200 or not isinstance(body, list):
            raise ProspectiveError(f"activity API answered {status}")
        yield from body
        url = _next_url(hdrs)
        if url is None:
            return
        params = {}


def fetch_activity_entry(cfg: ReceiptsConfig, sha: str, http_get: HttpGet | None = None) -> dict | None:
    """The receipt of commit ``sha``: the entry with ``after == sha``, or None (not recoverable)."""
    if not is_sha1(sha):
        raise ProspectiveError("not a commit SHA")
    for e in iter_activity(cfg, http_get):
        if e.get("after") == sha:
            return {k: e.get(k) for k in ENTRY_FIELDS}
    return None


def is_sha1(s) -> bool:
    return isinstance(s, str) and len(s) == 40 and all(c in "0123456789abcdef" for c in s)


def activity_lookup(cfg: ReceiptsConfig, http_get: HttpGet | None = None) -> Callable[[str], dict | None]:
    """One listing, many look-ups: the activity is fetched once, on first use, and indexed by ``after``."""
    cache: dict[str, dict] = {}
    state = {"loaded": False}

    def lookup(sha: str) -> dict | None:
        if not state["loaded"]:
            for e in iter_activity(cfg, http_get):
                cache.setdefault(e.get("after"), {k: e.get(k) for k in ENTRY_FIELDS})
            state["loaded"] = True
        return cache.get(sha)

    return lookup


def store_receipt(repo: Path | str, entry: dict, manifest_rel: str, cfg: ReceiptsConfig, fetched_at=None) -> str:
    """Write ``receipts/{sha}.json``; it goes in the next push (the pipeline never amends a pushed commit)."""
    sha = entry["after"]
    path = Path(repo) / "receipts" / f"{sha}.json"
    rec = {
        "commit_sha": sha,
        "manifest_path": manifest_rel,
        "manifest_sha256": sha256_file(Path(repo) / manifest_rel),
        "repo": f"{cfg.owner}/{cfg.repo}",
        "entry": {k: entry.get(k) for k in ENTRY_FIELDS},
        "fetched_at": iso(fetched_at if fetched_at is not None else pd.Timestamp.now(tz="UTC")),
    }
    write_json(path, rec)
    return f"receipts/{sha}.json"


def pending_manifests(repo: Path | str, risk: str) -> list[str]:
    """Manifests of ``risk`` whose receipt is not stored yet (to retry on the next push)."""
    out = []
    for p in sorted((Path(repo) / "manifest" / risk).glob("*.json")):
        rel = p.relative_to(repo).as_posix()
        sha = commit_of(repo, rel)
        if sha is not None and not (Path(repo) / "receipts" / f"{sha}.json").exists():
            out.append(rel)
    return out


# =========================================================================== verification
@dataclass(frozen=True)
class Receipt:
    ok: bool
    reason: str
    commit: str | None = None
    timestamp: pd.Timestamp | None = None
    manifest_sha256: str | None = None


def verify_receipt(repo: Path | str, manifest_rel: str, lookup: Callable[[str], dict | None]) -> Receipt:
    """K7 check of one manifest, at opening: the commit that sealed it, the stored entry, and the server's entry
    requested again.  Anything missing or different makes the cases "reconstructed" (never an exception)."""
    repo = Path(repo)
    path = repo / manifest_rel
    if not path.is_file():
        return Receipt(False, "manifest missing")
    msha = sha256_file(path)
    sha = commit_of(repo, manifest_rel)
    if sha is None:
        return Receipt(False, "manifest was never committed", None, None, msha)
    if not blob_matches(repo, sha, manifest_rel):
        return Receipt(False, "manifest differs from the sealed commit", sha, None, msha)
    stored = read_json(repo / "receipts" / f"{sha}.json")
    if stored is None:
        return Receipt(False, "no stored receipt", sha, None, msha)
    if stored.get("manifest_sha256") != msha or stored.get("manifest_path") != manifest_rel:
        return Receipt(False, "stored receipt names another manifest", sha, None, msha)
    live = lookup(sha)
    if live is None:
        return Receipt(False, "server entry no longer recoverable", sha, None, msha)
    if live.get("activity_type") not in ACCEPTED_ACTIVITY:
        return Receipt(False, f"activity type {live.get('activity_type')!r} is not a receipt", sha, None, msha)
    if {k: live.get(k) for k in ENTRY_FIELDS} != {k: stored["entry"].get(k) for k in ENTRY_FIELDS}:
        return Receipt(False, "server entry differs from the stored one", sha, None, msha)
    return Receipt(True, "ok", sha, utc(live["timestamp"]), msha)


def verify_all(repo: Path | str, risk: str, lookup: Callable[[str], dict | None]) -> dict[str, Receipt]:
    """Every manifest of ``risk`` -> its :class:`Receipt` (by manifest relative path)."""
    return {
        p.relative_to(repo).as_posix(): verify_receipt(repo, p.relative_to(repo).as_posix(), lookup)
        for p in sorted((Path(repo) / "manifest" / risk).glob("*.json"))
    }


def receipt_times(results: dict[str, Receipt]) -> dict[str, pd.Timestamp]:
    """``manifest_sha256 -> server time`` of the valid receipts: all the blind counter gets to know."""
    return {r.manifest_sha256: r.timestamp for r in results.values() if r.ok}


# =========================================================================== 7-day safeguard
def check_recoverable(repo: Path | str, lookup: Callable[[str], dict | None], now, days: int = RECOVERABILITY_DAYS) -> str:
    """At 7 days from the first push: can its entry still be retrieved?  If not, write the RFC 3161 flag.

    Returns ``"too_early"``, ``"ok"``, ``"rfc3161_required"`` (new or already flagged) or ``"no_receipts"``."""
    repo = Path(repo)
    if (repo / RFC3161_FLAG).is_file():
        return "rfc3161_required"
    stored = [read_json(p) for p in sorted((repo / "receipts").glob("*.json")) if p.name != "rfc3161_required.json"]
    stored = [s for s in stored if s]
    if not stored:
        return "no_receipts"
    first = min(stored, key=lambda s: utc(s["entry"]["timestamp"]))
    if utc(now) < utc(first["entry"]["timestamp"]) + pd.Timedelta(days=days):
        return "too_early"
    live = lookup(first["commit_sha"])
    if live is not None and live.get("timestamp") == first["entry"]["timestamp"]:
        return "ok"
    write_json(repo / RFC3161_FLAG, {"since": iso(utc(now).normalize()), "reason": "first receipt not recoverable after 7 days"})
    return "rfc3161_required"


def rfc3161_since(repo: Path | str) -> pd.Timestamp | None:
    d = read_json(Path(repo) / RFC3161_FLAG)
    return utc(d["since"]) if d else None


def needs_rfc3161(repo: Path | str, pass_date) -> bool:
    since = rfc3161_since(repo)
    return since is not None and utc(pass_date).normalize() >= since


# =========================================================================== RFC 3161 (openssl ts)
HttpPost = Callable[[str, bytes, dict], bytes]


def default_http_post(url: str, data: bytes, headers: dict) -> bytes:
    """THE call to a time-stamping authority.  Only :func:`request_timestamp` reaches it, and only with a URL."""
    import requests

    r = requests.post(url, data=data, headers=headers, timeout=30)
    r.raise_for_status()
    return r.content


def _openssl(args: list[str], openssl: str, input_: bytes | None = None) -> subprocess.CompletedProcess:
    res = subprocess.run([openssl, *args], capture_output=True, input=input_)
    if res.returncode != 0:
        raise ProspectiveError(f"openssl {' '.join(args[:2])} failed: {res.stderr.decode(errors='replace').strip()[:300]}")
    return res


def timestamp_query(sha256_hex: str, openssl: str = "openssl") -> bytes:
    """The DER request (``openssl ts -query``) for the SHA-256 of a manifest, asking for the certificate."""
    if not is_sha256(sha256_hex):
        raise ProspectiveError("not a SHA-256 hex digest")
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "req.tsq"
        _openssl(["ts", "-query", "-digest", sha256_hex, "-sha256", "-cert", "-out", str(out)], openssl)
        return out.read_bytes()


def request_timestamp(
    sha256_hex: str, tsa_url: str, http_post: HttpPost | None = None, openssl: str = "openssl"
) -> bytes:
    """Ask a TSA for a time stamp of ``sha256_hex``; returns the DER response.  The only call that leaves the
    machine; the tests pass an ``http_post`` that answers from a local test authority."""
    query = timestamp_query(sha256_hex, openssl)
    post = http_post or default_http_post
    return post(tsa_url, query, {"Content-Type": "application/timestamp-query", "Accept": "application/timestamp-reply"})


def verify_timestamp(
    response: bytes, sha256_hex: str, ca_file: Path | str, untrusted: Path | str | None = None, openssl: str = "openssl"
) -> bool:
    """``openssl ts -verify`` of a response against a SHA-256 and the TSA's chain."""
    with tempfile.TemporaryDirectory() as d:
        rs = Path(d) / "resp.tsr"
        rs.write_bytes(response)
        args = ["ts", "-verify", "-digest", sha256_hex, "-in", str(rs), "-CAfile", str(ca_file)]
        if untrusted:
            args += ["-untrusted", str(untrusted)]
        try:
            _openssl(args, openssl)
        except ProspectiveError:
            return False
    return True


def timestamp_time(response: bytes, openssl: str = "openssl") -> pd.Timestamp:
    """The ``genTime`` of a time-stamp response."""
    with tempfile.TemporaryDirectory() as d:
        rs = Path(d) / "resp.tsr"
        rs.write_bytes(response)
        text = _openssl(["ts", "-reply", "-in", str(rs), "-text"], openssl).stdout.decode()
    for line in text.splitlines():
        if line.startswith("Time stamp:"):
            raw = line.split(":", 1)[1].strip().removesuffix(" GMT")
            return pd.Timestamp(datetime.strptime(raw, "%b %d %H:%M:%S %Y")).tz_localize("UTC")
    raise ProspectiveError("no time stamp in the response")


def stamp_path(manifest_rel: str) -> str:
    return (Path("timestamps") / Path(manifest_rel).relative_to("manifest").with_suffix(".tsr")).as_posix()


def stamp_manifest(
    repo: Path | str, manifest_rel: str, cfg: ReceiptsConfig, http_post: HttpPost | None = None, openssl: str = "openssl"
) -> str:
    """RFC 3161 stamp of the SHA-256 of a manifest, stored as ``timestamps/{risk}/{date}.tsr``; returns that
    relative path (to commit with the manifest).  Needs ``cfg.tsa_url``."""
    if not cfg.tsa_url:
        raise ProspectiveError("no TSA configured (ReceiptsConfig.tsa_url)")
    repo = Path(repo)
    resp = request_timestamp(sha256_file(repo / manifest_rel), cfg.tsa_url, http_post, openssl)
    rel = stamp_path(manifest_rel)
    (repo / rel).parent.mkdir(parents=True, exist_ok=True)
    (repo / rel).write_bytes(resp)
    return rel


def verify_stamp(repo: Path | str, manifest_rel: str, ca_file: Path | str, untrusted=None, openssl: str = "openssl") -> pd.Timestamp | None:
    """The stamped time of a manifest if its ``.tsr`` verifies against the manifest as it is now, else None."""
    repo = Path(repo)
    tsr = repo / stamp_path(manifest_rel)
    if not tsr.is_file():
        return None
    if not verify_timestamp(tsr.read_bytes(), sha256_file(repo / manifest_rel), ca_file, untrusted, openssl):
        return None
    return timestamp_time(tsr.read_bytes(), openssl)

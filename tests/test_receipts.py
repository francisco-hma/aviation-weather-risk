"""Tests of the K7 receipt (plan v4, 9.2), entirely LOCAL: the "remote" is a bare git repository in a temporary
folder whose post-receive hook plays the part of the server's activity log; the activity API and the time-stamping
authority are simulated (the authority is a local ``openssl ts -reply`` with a throw-away key).  Nothing goes to
GitHub and nothing is sent to any TSA."""
import json
import shutil
import subprocess
from pathlib import Path

import pandas as pd
import pytest
from test_prospective import make_manifest

from awr import prospective as pr
from awr import prospective_common as pc
from awr import receipts as rc

H = "ab" * 32
CFG = rc.ReceiptsConfig(owner="acme", repo="awr-prospective", tsa_url="https://tsa.invalid/tsr")


def _have_ts():
    if not shutil.which("openssl"):
        return False
    r = subprocess.run(["openssl", "ts", "-help"], capture_output=True)
    return b"-query" in r.stdout + r.stderr


HAVE_TS = _have_ts()


def ts(s):
    return pd.Timestamp(s, tz="UTC")


class Server:
    """The server side: a bare repository plus its push log, served in the shape of the activity API."""

    def __init__(self, root: Path):
        self.bare = root / "server.git"
        self.log = root / "activity.jsonl"
        subprocess.run(["git", "init", "--bare", "-q", "-b", "main", str(self.bare)], check=True)
        hook = self.bare / "hooks" / "post-receive"
        hook.write_text(
            "#!/bin/sh\nwhile read old new ref; do\n"
            f'  printf \'{{"id":%s,"before":"%s","after":"%s","ref":"%s","timestamp":"%s","activity_type":"push"}}\\n\''
            f' "$(date +%s)" "$old" "$new" "$ref" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" >> "{self.log}"\ndone\n'
        )
        hook.chmod(0o755)
        self.overrides: dict[str, dict] = {}
        self.page_size = 2
        self.calls: list[tuple] = []
        self.up = True

    def entries(self):
        rows = [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []
        rows = [{**r, **self.overrides.get(r["after"], {})} for r in rows]
        return rows[::-1]  # newest first, like the API

    def http_get(self, url, headers, params):
        self.calls.append((url, dict(params)))
        if not self.up:
            return 404, {}, None
        rows = self.entries()
        page = int(url.split("page=")[1]) if "page=" in url else 1
        chunk = rows[(page - 1) * self.page_size: page * self.page_size]
        hdrs = {}
        if page * self.page_size < len(rows):
            hdrs["Link"] = f'<https://api.invalid/repos/acme/awr-prospective/activity?page={page + 1}>; rel="next"'
        return 200, hdrs, chunk


@pytest.fixture
def env(tmp_path):
    server = Server(tmp_path)
    work = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(server.bare), str(work)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(work), "checkout", "-q", "-b", "main"], check=True, capture_output=True)
    return server, work


def seal(work, init="2027-01-02", risk="wind"):
    """Write the manifest of a pass and commit+push it (one commit per push)."""
    rel, _ = pr.write_manifest(work, make_manifest(init=init))
    return rel, rc.commit_and_push(work, [rel], f"manifest {risk} {init}", CFG)


def test_commit_push_and_the_server_record_is_the_receipt(env):
    server, work = env
    rel, sha = seal(work)
    assert rc.is_sha1(sha) and rc.commit_of(work, rel) == sha
    entry = rc.fetch_activity_entry(CFG, sha, server.http_get)
    assert entry["after"] == sha and entry["ref"] == "refs/heads/main" and entry["activity_type"] == "push"
    assert entry["before"] == "0" * 40 and entry["timestamp"].endswith("Z")
    assert server.calls[0][0] == "https://api.github.com/repos/acme/awr-prospective/activity"
    assert server.calls[0][1]["ref"] == "refs/heads/main"
    assert rc.fetch_activity_entry(CFG, "f" * 40, server.http_get) is None


def test_the_receipt_is_not_the_commit_date(env):
    server, work = env
    rel, _ = pr.write_manifest(work, make_manifest())
    rc.git(work, "add", rel)
    rc.git(work, "-c", "user.name=x", "commit", "-q", "-m", "m", "--date", "2020-01-01T00:00:00Z", "--", rel)
    rc.git(work, "push", "origin", "HEAD:refs/heads/main")
    sha = rc.head_sha(work)
    commit_date = rc.git(work, "show", "-s", "--format=%cI", sha).stdout.strip()
    entry = rc.fetch_activity_entry(CFG, sha, server.http_get)
    assert pd.Timestamp(entry["timestamp"]) >= pd.Timestamp.now(tz="UTC") - pd.Timedelta(minutes=5)
    assert commit_date is not None


def test_activity_is_paginated_through_the_link_header(env):
    server, work = env
    shas = [seal(work, f"2027-01-0{d}")[1] for d in (2, 3, 4, 5)]
    server.calls.clear()
    assert rc.fetch_activity_entry(CFG, shas[0], server.http_get)["after"] == shas[0]  # the oldest: last page
    assert len(server.calls) == 2
    look = rc.activity_lookup(CFG, server.http_get)
    server.calls.clear()
    assert all(look(s)["after"] == s for s in shas) and len(server.calls) == 2  # fetched once for all look-ups


def test_the_receipt_is_stored_and_travels_in_the_next_push(env):
    server, work = env
    rel1, sha1 = seal(work, "2027-01-02")
    assert rc.pending_manifests(work, "wind") == [rel1]
    stored = rc.store_receipt(work, rc.fetch_activity_entry(CFG, sha1, server.http_get), rel1, CFG)
    assert stored == f"receipts/{sha1}.json" and rc.pending_manifests(work, "wind") == []
    rel2, _ = pr.write_manifest(work, make_manifest(init="2027-01-03"))
    sha2 = rc.commit_and_push(work, [rel2, stored], "next pass + previous receipt", CFG)
    assert rc.git(work, "show", "--name-only", "--format=", sha2).stdout.count("receipts/") == 1
    assert rc.pending_manifests(work, "wind") == [rel2]


def sealed_repo(server, work, n=3, start="2027-01-02"):
    d = pd.Timestamp(start)
    rels = []
    for k in range(n):
        rel, sha = seal(work, str((d + pd.Timedelta(days=k)).date()))
        rc.store_receipt(work, rc.fetch_activity_entry(CFG, sha, server.http_get), rel, CFG)
        rels.append(rel)
    rc.commit_and_push(work, ["receipts"], "receipts", CFG)
    return rels


def test_verification_at_opening_re_requests_and_compares(env):
    server, work = env
    rels = sealed_repo(server, work)
    look = rc.activity_lookup(CFG, server.http_get)
    res = rc.verify_all(work, "wind", look)
    assert [r.ok for r in res.values()] == [True] * 3
    times = rc.receipt_times(res)
    assert set(times) == {r.manifest_sha256 for r in res.values()} and all(isinstance(t, pd.Timestamp) for t in times.values())
    # the server entry changed: not the same receipt
    sha = res[rels[0]].commit
    server.overrides[sha] = {"timestamp": "2027-01-01T00:00:00Z"}
    bad = rc.verify_all(work, "wind", rc.activity_lookup(CFG, server.http_get))
    assert not bad[rels[0]].ok and "differs" in bad[rels[0]].reason and bad[rels[1]].ok


def test_a_force_push_or_a_missing_entry_is_not_a_receipt(env):
    server, work = env
    rels = sealed_repo(server, work, n=2)
    sha0, sha1 = (rc.commit_of(work, r) for r in rels)
    server.overrides[sha0] = {"activity_type": "force_push"}
    res = rc.verify_all(work, "wind", rc.activity_lookup(CFG, server.http_get))
    assert not res[rels[0]].ok and "force_push" in res[rels[0]].reason
    server.log.write_text("")  # the server no longer has the entry
    res = rc.verify_all(work, "wind", rc.activity_lookup(CFG, server.http_get))
    assert not res[rels[1]].ok and "recoverable" in res[rels[1]].reason and rc.receipt_times(res) == {}
    assert sha1


def test_an_edited_manifest_or_a_missing_receipt_makes_the_pass_reconstructed(env):
    server, work = env
    rel, sha = seal(work)  # receipt not stored
    look = rc.activity_lookup(CFG, server.http_get)
    assert rc.verify_receipt(work, rel, look).reason == "no stored receipt"
    rc.store_receipt(work, rc.fetch_activity_entry(CFG, sha, server.http_get), rel, CFG)
    assert rc.verify_receipt(work, rel, look).ok
    (work / rel).write_text((work / rel).read_text().replace("0.1", "0.2"))
    assert rc.verify_receipt(work, rel, look).reason == "manifest differs from the sealed commit"
    (work / "manifest/wind/29990101.json").parent.mkdir(exist_ok=True)
    (work / "manifest/wind/29990101.json").write_text("{}")
    assert rc.verify_receipt(work, "manifest/wind/29990101.json", look).reason == "manifest was never committed"


def test_k7_with_the_server_time_decides_the_cases(env):
    server, work = env
    rels = sealed_repo(server, work, n=1)
    sha = rc.commit_of(work, rels[0])
    man = pr.read_manifest(work / rels[0])
    server.overrides[sha] = {"timestamp": "2027-01-02T08:00:00Z"}
    # stored entry still has the real time: realign it so the test is about K7, not about tampering
    stored = json.loads((work / "receipts" / f"{sha}.json").read_text())
    stored["entry"]["timestamp"] = "2027-01-02T08:00:00Z"
    (work / "receipts" / f"{sha}.json").write_text(json.dumps(stored))
    r = rc.verify_receipt(work, rels[0], rc.activity_lookup(CFG, server.http_get))
    assert r.ok and r.timestamp == ts("2027-01-02 08:00")
    got = {c["lead_h"]: pc.is_confirmatory(r.timestamp, c["deadline"]) for c in man["cases"]}
    assert got == {9: False, 12: True, 24: True}


def test_seven_day_safeguard_flags_rfc3161_when_the_first_entry_is_gone(env):
    server, work = env
    rels = sealed_repo(server, work, n=2)
    sha0 = rc.commit_of(work, rels[0])
    first_ts = ts(json.loads((work / "receipts" / f"{sha0}.json").read_text())["entry"]["timestamp"])
    look = lambda s: rc.activity_lookup(CFG, server.http_get)(s)  # noqa: E731
    assert rc.check_recoverable(work, look, first_ts + pd.Timedelta(days=6)) == "too_early"
    assert rc.check_recoverable(work, look, first_ts + pd.Timedelta(days=7)) == "ok"
    assert not rc.needs_rfc3161(work, "2027-02-01")
    server.log.write_text("")
    now = first_ts + pd.Timedelta(days=8)
    assert rc.check_recoverable(work, look, now) == "rfc3161_required"
    assert rc.needs_rfc3161(work, now + pd.Timedelta(days=1)) and not rc.needs_rfc3161(work, now - pd.Timedelta(days=2))
    assert rc.check_recoverable(work, look, now + pd.Timedelta(days=5)) == "rfc3161_required"  # stays flagged
    assert rc.check_recoverable(Path(work) / "nothing", look, now) == "no_receipts"


def test_activity_errors_and_config(tmp_path, env):
    server, work = env
    server.up = False
    with pytest.raises(pc.ProspectiveError, match="404"):
        rc.fetch_activity_entry(CFG, "a" * 40, server.http_get)
    with pytest.raises(pc.ProspectiveError, match="no receipts repository configured"):
        rc.ReceiptsConfig.load(tmp_path / "none.json")
    p = tmp_path / "cfg.json"
    p.write_text(json.dumps({"owner": "o", "repo": "r"}))
    c = rc.ReceiptsConfig.load(p)
    assert (c.owner, c.repo, c.remote, c.branch, c.tsa_url) == ("o", "r", "origin", "main", None)
    with pytest.raises(pc.ProspectiveError, match="nothing to commit"):
        rc.commit_and_push(work, [], "x", CFG)


def test_the_token_comes_from_the_environment_only(env, monkeypatch):
    server, work = env
    seen = {}

    def get(url, headers, params):
        seen.update(headers)
        return 200, {}, []

    monkeypatch.delenv("AWR_RECEIPTS_TOKEN", raising=False)
    list(rc.iter_activity(CFG, get))
    assert "Authorization" not in seen
    monkeypatch.setenv("AWR_RECEIPTS_TOKEN", "t0ken")
    list(rc.iter_activity(CFG, get))
    assert seen["Authorization"] == "Bearer t0ken"


# --------------------------------------------------------------------------- RFC 3161 (openssl ts), simulated TSA
@pytest.fixture
def tsa(tmp_path):
    if not HAVE_TS:
        pytest.skip("openssl ts not available")
    d = tmp_path / "tsa"
    d.mkdir()
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(d / "tsa.key"), "-out",
                    str(d / "tsa.crt"), "-days", "2", "-subj", "/CN=test-tsa", "-addext", "extendedKeyUsage=critical,timeStamping"],
                   check=True, capture_output=True)
    (d / "serial").write_text("01\n")
    (d / "tsa.cnf").write_text(
        "[ tsa ]\ndefault_tsa = t\n[ t ]\ndir = .\nserial = ./serial\ncrypto_device = builtin\nsigner_cert = ./tsa.crt\n"
        "certs = ./tsa.crt\nsigner_key = ./tsa.key\nsigner_digest = sha256\ndefault_policy = 1.2.3.4\ndigests = sha256\n"
        "accuracy = secs:1\nordering = yes\ntsa_name = yes\ness_cert_id_alg = sha256\n")
    sent = []

    def post(url, data, headers):
        """The simulated authority: answers locally; nothing leaves the machine."""
        sent.append((url, headers["Content-Type"]))
        (d / "q.tsq").write_bytes(data)
        subprocess.run(["openssl", "ts", "-reply", "-queryfile", "q.tsq", "-config", "tsa.cnf", "-out", "r.tsr"], cwd=d,
                       check=True, capture_output=True)
        return (d / "r.tsr").read_bytes()

    return d, post, sent


def test_rfc3161_request_stamp_and_verification_against_a_local_authority(env, tsa):
    d, post, sent = tsa
    _, work = env
    rel, _ = pr.write_manifest(work, make_manifest())
    digest = pc.sha256_file(work / rel)
    stamp_rel = rc.stamp_manifest(work, rel, CFG, post)
    assert stamp_rel == "timestamps/wind/20270102.tsr" and sent == [("https://tsa.invalid/tsr", "application/timestamp-query")]
    when = rc.verify_stamp(work, rel, d / "tsa.crt")
    assert when is not None and abs(when - pd.Timestamp.now(tz="UTC")) < pd.Timedelta(minutes=5)
    # the stamp is of that SHA-256 only
    assert rc.verify_timestamp((work / stamp_rel).read_bytes(), digest, d / "tsa.crt")
    assert not rc.verify_timestamp((work / stamp_rel).read_bytes(), "0" * 64, d / "tsa.crt")
    assert not rc.verify_timestamp((work / stamp_rel).read_bytes(), digest, d / "tsa.key")
    # an edited manifest no longer verifies
    (work / rel).write_text((work / rel).read_text() + " ")
    assert rc.verify_stamp(work, rel, d / "tsa.crt") is None


def test_the_query_is_a_der_request_on_the_digest_and_needs_a_tsa_url(env, tsa):
    _, post, _ = tsa
    q = rc.timestamp_query(H)
    assert q[:1] == b"\x30" and bytes.fromhex(H) in q
    with pytest.raises(pc.ProspectiveError, match="SHA-256"):
        rc.timestamp_query("nothex")
    _, work = env
    rel, _ = pr.write_manifest(work, make_manifest())
    with pytest.raises(pc.ProspectiveError, match="no TSA"):
        rc.stamp_manifest(work, rel, rc.ReceiptsConfig("o", "r"), post)


def test_the_default_post_is_the_only_network_path_and_is_not_used_by_the_tests():
    import inspect

    src = inspect.getsource(rc)
    assert src.count("requests.post") == 1 and "def default_http_post" in src
    assert src.count("requests.get") == 1

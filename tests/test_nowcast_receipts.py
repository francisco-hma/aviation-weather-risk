"""Stamps, daily index and push (T12b): two throw-away local TSAs (``openssl ts -reply``) and a local bare repository.

Nothing leaves the machine.  The ``genTime`` the code reads is replaced by the test clock, so K7 can be placed.
"""
import hashlib
import json
import plistlib
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path

import pandas as pd
import pytest
from test_nowcast_live import T0, Clock, at, emitter

from awr import receipts as rc
from awr.nowcast import live, live_daily
from awr.nowcast import receipts_nc as nc
from awr.nowcast.tramo import utc

HALF = pd.Timedelta(minutes=30)
HOUR = pd.Timedelta(hours=1)


def _authority(folder: Path, name: str) -> None:
    folder.mkdir()
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(folder / "tsa.key"),
                    "-out", str(folder / "tsa.crt"), "-days", "2", "-subj", f"/CN={name}", "-addext",
                    "extendedKeyUsage=critical,timeStamping"], check=True, capture_output=True)
    (folder / "serial").write_text("01\n")
    (folder / "tsa.cnf").write_text(
        "[ tsa ]\ndefault_tsa = t\n[ t ]\ndir = .\nserial = ./serial\ncrypto_device = builtin\n"
        "signer_cert = ./tsa.crt\ncerts = ./tsa.crt\nsigner_key = ./tsa.key\nsigner_digest = sha256\n"
        "default_policy = 1.2.3.4\ndigests = sha256\naccuracy = secs:1\nordering = yes\ntsa_name = yes\n"
        "ess_cert_id_alg = sha256\n")


@pytest.fixture(scope="module")
def authorities(tmp_path_factory):
    root = tmp_path_factory.mktemp("tsas")
    for name in ("one", "two"):
        _authority(root / name, name)
    return root


class Tsas:
    """The two local authorities behind one ``post``; ``down`` and ``answer`` simulate failures."""

    def __init__(self, root: Path, clock):
        self.root, self.clock = root, clock
        self.down: set[str] = set()
        self.answer = None  # (name, query, good response) -> bytes
        self.sent: list[tuple[str, bytes]] = []
        self.times: dict[bytes, pd.Timestamp] = {}
        self._lock = threading.Lock()

    def post(self, url, data, headers):
        name = url.rsplit("/", 1)[1]
        with self._lock:
            self.sent.append((name, data))
            if name in self.down:
                raise ConnectionError("rejected")
            folder = self.root / name
            (folder / "q.tsq").write_bytes(data)
            subprocess.run(["openssl", "ts", "-reply", "-queryfile", "q.tsq", "-config", "tsa.cnf", "-out", "r.tsr"],
                           cwd=folder, check=True, capture_output=True)
            response = (folder / "r.tsr").read_bytes()
            if self.answer:
                response = self.answer(name, data, response)
            self.times[response] = self.clock()
            return response

    def count(self, name):
        return sum(1 for n, _ in self.sent if n == name)


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def config(authorities, **kw):
    tsas = tuple(
        nc.Tsa(name, f"https://tsa.invalid/{name}", f"tsa/{name}.pem", f"tsa/{name}.crt",
               _sha(authorities / name / "tsa.crt"), _sha(authorities / name / "tsa.crt"))
        for name in ("one", "two"))
    return nc.Config("owner", "repo", tsas, **kw)


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


def no_activity(url, headers, params):
    return 200, {}, []


class Env:
    def __init__(self, tmp_path, authorities, monkeypatch, branch="main"):
        self.clock = Clock(at(T0))
        self.tsas = Tsas(authorities, self.clock)
        monkeypatch.setattr(nc, "timestamp_time", lambda response, openssl="openssl": self.tsas.times[response])
        self.tmp = tmp_path
        self.repo = tmp_path / "repo"
        self.bare = tmp_path / "remote.git"
        self.cfg = config(authorities, test_remote=str(self.bare))
        subprocess.run(["git", "init", "-q", "--bare", str(self.bare)], check=True, capture_output=True)
        (self.repo / "tsa").mkdir(parents=True)
        for name in ("one", "two"):
            for suffix in ("pem", "crt"):
                shutil.copyfile(authorities / name / "tsa.crt", self.repo / f"tsa/{name}.{suffix}")
        nc.git(self.repo, "init", "-q")
        nc.git(self.repo, "symbolic-ref", "HEAD", f"refs/heads/{branch}")
        nc.git(self.repo, "remote", "add", "origin", str(self.bare))
        self.emitter, _ = emitter(tmp_path, self.clock)
        self.branch = branch

    def emit(self, t0):
        self.clock.now = at(t0)
        result = live.run_once(self.emitter)
        assert result.status == "emitted", result
        return result

    def after(self, result):
        nc.after(result, cfg=self.cfg, post=self.tsas.post, now=self.clock)

    def seal(self, when=None, **kw):
        if when is not None:
            self.clock.now = utc(when)
        kw.setdefault("http_get", no_activity)
        return nc.seal(self.repo, self.cfg, branch=self.branch, now=self.clock, post=self.tsas.post, **kw)

    def retry(self, when):
        self.clock.now = utc(when)
        return nc.retry(self.repo, self.cfg, now=self.clock, post=self.tsas.post)

    def index(self, day):
        return json.loads((self.repo / f"index/{day}.json").read_bytes())

    def paths(self, day):
        return [f["path"] for f in self.index(day)["files"]]

    def remote_files(self):
        return git(self.bare, "ls-tree", "-r", "--name-only", f"refs/heads/{self.branch}").split()

    def commits(self):
        return int(git(self.bare, "rev-list", "--count", f"refs/heads/{self.branch}"))


@pytest.fixture
def env(tmp_path, authorities, monkeypatch):
    return Env(tmp_path, authorities, monkeypatch)


MANIFEST = "manifest/20270112/0920.json"
NEXT_DAY = "2027-01-13 00:35Z"


# --------------------------------------------------------------------------- stamps
def test_both_tsas_stamp_the_bytes_of_the_manifest_once(env):
    result = env.emit(T0)
    env.after(result)
    stamps = nc.valid_stamps(env.repo, MANIFEST, env.cfg.tsas)
    assert set(stamps) == {"one", "two"}
    assert (env.repo / "stamps/one/20270112/0920.tsr").is_file()
    digest = bytes.fromhex(_sha(env.repo / MANIFEST))
    assert all(digest in query for _, query in env.tsas.sent)
    env.after(result)  # the step is safe to repeat: nothing is asked again
    assert len(env.tsas.sent) == 2


def test_a_response_that_does_not_verify_is_never_stored_and_is_asked_three_times_before_t0(env):
    result = env.emit(T0)
    other = hashlib.sha256(b"other").hexdigest()

    def wrong(name, query, response):
        if name == "one":  # truncated
            return response[: len(response) // 2]
        folder = env.tsas.root / name  # a good stamp of another digest
        (folder / "q.tsq").write_bytes(nc.request_timestamp(other, "u", lambda u, data, h: data))
        subprocess.run(["openssl", "ts", "-reply", "-queryfile", "q.tsq", "-config", "tsa.cnf", "-out", "w.tsr"],
                       cwd=folder, check=True, capture_output=True)
        return (folder / "w.tsr").read_bytes()

    env.tsas.answer = wrong
    env.after(result)
    assert not list(env.repo.glob("stamps/*/*/*.tsr"))
    assert env.tsas.count("one") == env.tsas.count("two") == 3
    errors = [json.loads(line)["error"] for line in (env.repo / ".stamps.log").read_text().splitlines()]
    assert len(errors) == 6 and all(errors)


def test_after_t0_a_single_attempt_and_nothing_beyond_the_retry_window(env):
    result = env.emit(T0)
    env.tsas.down = {"one", "two"}
    env.clock.now = T0 + HOUR
    env.after(result)
    assert env.tsas.count("one") == 1
    env.clock.now = T0 + 7 * HOUR
    env.after(result)
    assert env.tsas.count("one") == 1


def test_one_tsa_down_the_k7_time_is_the_first_valid_stamp(env):
    result = env.emit(T0)
    env.tsas.down = {"one"}
    env.after(result)
    first = nc.k7_time(env.repo, MANIFEST, env.cfg.tsas)
    assert first == at(T0) and set(nc.valid_stamps(env.repo, MANIFEST, env.cfg.tsas)) == {"two"}
    env.tsas.down = set()
    assert env.retry(T0 + 3 * HOUR) == 0  # the late backup is stored, and does not move the K7 time
    assert nc.k7_time(env.repo, MANIFEST, env.cfg.tsas) == first
    assert nc.confirmatory_leads(T0, first) == (1, 2, 3, 4, 5, 6)


def test_confirmatory_leads_at_the_boundaries():
    assert nc.confirmatory_leads(T0, T0) == (1, 2, 3, 4, 5, 6)
    assert nc.confirmatory_leads(T0, T0 + pd.Timedelta(seconds=1)) == (2, 3, 4, 5, 6)
    assert nc.confirmatory_leads(T0, T0 + 5 * HOUR) == (6,)
    assert nc.confirmatory_leads(T0, T0 + 5 * HOUR + pd.Timedelta(seconds=1)) == ()
    assert nc.confirmatory_leads(T0, None) == ()


def test_the_real_gentime_of_a_stamp_is_read(tmp_path, authorities):
    tsas = Tsas(authorities, lambda: pd.Timestamp.now("UTC"))
    cfg = config(authorities)
    (tmp_path / "tsa").mkdir()
    for suffix in ("pem", "crt"):
        shutil.copyfile(authorities / "one/tsa.crt", tmp_path / f"tsa/one.{suffix}")
    (tmp_path / MANIFEST).parent.mkdir(parents=True)
    (tmp_path / MANIFEST).write_text("{}\n")
    assert nc.attempt(tmp_path, MANIFEST, cfg.tsas[0], tsas.post)
    stamped = nc.k7_time(tmp_path, MANIFEST, cfg.tsas[:1])
    assert abs(stamped - pd.Timestamp.now("UTC")) < pd.Timedelta(minutes=5)
    (tmp_path / MANIFEST).write_text("{ }\n")
    assert nc.k7_time(tmp_path, MANIFEST, cfg.tsas[:1]) is None  # the stamp is of the original bytes only


def _der(tag: int, body: bytes) -> bytes:
    size = len(body)
    if size < 128:
        return bytes([tag, size]) + body
    length = size.to_bytes((size.bit_length() + 7) // 8, "big")
    return bytes([tag, 0x80 | len(length)]) + length + body


def _split(data: bytes) -> tuple[bytes, bytes]:
    """The content of the first DER element of ``data`` and what follows it."""
    size, start = data[1], 2
    if size & 0x80:
        start = 2 + (size & 0x7F)
        size = int.from_bytes(data[2:start], "big")
    return data[start:start + size], data[start + size:]


def with_status_text(response: bytes, text: str) -> bytes:
    """The same signed token behind a ``statusString`` that nobody signs."""
    token = _split(_split(response)[0])[1]
    status = _der(0x30, _der(0x02, b"\x00") + _der(0x30, _der(0x0C, text.encode())))
    return _der(0x30, status + token)


def test_a_gentime_written_in_the_unsigned_status_is_not_read(tmp_path, authorities):
    manifest = tmp_path / MANIFEST
    manifest.parent.mkdir(parents=True)
    manifest.write_text("{}\n")
    (tmp_path / "tsa").mkdir()
    for name in ("one.pem", "one.crt", "cacert.pem", "tsa.crt"):
        shutil.copyfile(authorities / "one/tsa.crt", tmp_path / "tsa" / name)
    tsa = config(authorities).tsas[0]
    digest = _sha(manifest)
    good = Tsas(authorities, lambda: at(T0)).post(tsa.url, rc.timestamp_query(digest), {})
    forged = with_status_text(good, "x\nTime stamp: Jan  1 00:00:00 2020 GMT")
    openssl = nc.openssl3()
    # the attack is real: the response still verifies and the phase 7 reader takes the written date
    assert rc.verify_timestamp(forged, digest, tmp_path / "tsa/one.pem", tmp_path / "tsa/one.crt", openssl)
    assert rc.timestamp_time(forged, openssl).year == 2020
    signed = nc.timestamp_time(good, openssl)
    assert signed.year >= 2026 and nc.timestamp_time(forged, openssl) == signed
    assert nc.verified_at_gentime(tmp_path, tsa, forged, digest) == 1
    for relative in (nc.stamp_rel(MANIFEST, "one"), "timestamps/20270112/0920.tsr"):
        (tmp_path / relative).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / relative).write_bytes(forged)
    assert nc.valid_stamps(tmp_path, MANIFEST, [tsa]) == {"one": signed}
    assert live_daily.sealed_time(tmp_path, MANIFEST) == signed
    with pytest.raises(rc.ProspectiveError):
        nc.timestamp_time(_der(0x30, _der(0x30, _der(0x02, b"\x02"))), openssl)  # a rejection carries no token


def test_a_certificate_that_is_not_the_pinned_one_stops_the_step(env):
    result = env.emit(T0)
    (env.repo / "tsa/two.pem").write_text("another")
    with pytest.raises(nc.ReceiptsError, match="pinned"):
        env.after(result)
    assert not env.tsas.sent


def test_retries_cover_six_hours(env):
    env.tsas.down = {"one", "two"}
    env.after(env.emit(T0))
    before = env.tsas.count("one")
    assert env.retry(T0 + 6 * HOUR) == 2 and env.tsas.count("one") == before + 1
    assert env.retry(T0 + 6 * HOUR + pd.Timedelta(minutes=10)) == 0 and env.tsas.count("one") == before + 1


def test_handoff_is_stamped_not_only_the_records_of_this_run(env):
    env.emit(T0)  # never stamped: the run died before its step
    result = env.emit(T0 + HALF)
    assert len(result.records) == 1 and len(result.handoff) == 2
    env.after(result)
    assert set(nc.valid_stamps(env.repo, MANIFEST, env.cfg.tsas)) == {"one", "two"}


def test_phase7_is_refused(tmp_path, authorities):
    for call in (lambda p: nc.seal(p, config(authorities)), lambda p: nc.retry(p, config(authorities)),
                 nc.write_keys):
        with pytest.raises(nc.ReceiptsError, match="phase7"):
            call(tmp_path / "phase7/prospective/receipts_repo")
    assert not (tmp_path / "phase7").exists()


# --------------------------------------------------------------------------- daily index and push
def test_the_day_is_sealed_after_0030_in_one_pushed_commit(env):
    env.after(env.emit(T0))
    missed_then = env.emit(T0 + 2 * HALF)  # one slot lost in between
    env.after(missed_then)
    (env.repo / ".pending").mkdir(exist_ok=True)
    (env.repo / ".pending/20270112T1050.json").write_text("{}")
    (env.repo / "manifest/20270112/.1050.json.1.tmp").write_text("{}")
    assert env.seal("2027-01-12 23:55Z") == "nothing_due"  # the day has not ended
    assert env.seal("2027-01-13 00:25Z") == "nothing_due" and not (env.repo / "index").exists()
    assert env.seal(NEXT_DAY) == "sealed"
    listed = env.paths("20270112")
    assert listed == sorted([
        MANIFEST, "manifest/20270112/1020.json", "inputs/20270112/0920.json", "inputs/20270112/1020.json",
        "missed/20270112/0950.json", "stamps/one/20270112/0920.tsr", "stamps/two/20270112/0920.tsr",
        "stamps/one/20270112/1020.tsr", "stamps/two/20270112/1020.tsr"])
    assert all(f["sha256"] == _sha(env.repo / f["path"]) for f in env.index("20270112")["files"])
    assert env.commits() == 1
    remote = env.remote_files()
    assert set(listed) | {"index/20270112.json", "stamps/one/index/20270112.tsr",
                          "stamps/two/index/20270112.tsr", "tsa/one.pem"} <= set(remote)
    assert not any(p.startswith((".", "keys/")) or p.endswith(".tmp") for p in remote)
    assert env.seal("2027-01-13 00:45Z") == "nothing_due"


def test_a_stamp_during_or_after_the_index_goes_to_the_next_and_nothing_is_listed_twice(env):
    env.tsas.down = {"one", "two"}
    env.after(env.emit(T0))
    env.after(env.emit(T0 + HALF))
    env.tsas.down = set()
    env.clock.now = utc(NEXT_DAY)

    def between():  # written after the inventory, before the index
        assert nc.attempt(env.repo, MANIFEST, env.cfg.tsas[0], env.tsas.post)

    assert env.seal(after_inventory=between) == "sealed"
    late = "stamps/one/20270112/0920.tsr"
    assert late not in env.paths("20270112")
    assert nc.attempt(env.repo, "manifest/20270112/0950.json", env.cfg.tsas[0], env.tsas.post)  # after the index
    assert env.seal("2027-01-14 00:35Z") == "sealed"
    second = env.paths("20270113")
    assert {late, "stamps/one/20270112/0950.tsr", "stamps/one/index/20270112.tsr"} <= set(second)
    assert env.index("20270112")["inventory_at"] == "2027-01-13T00:35:00Z"
    assert not set(second) & set(env.paths("20270112"))
    assert env.index("20270113")["previous"] == {"path": "index/20270112.json",
                                                 "sha256": _sha(env.repo / "index/20270112.json")}
    with pytest.raises(nc.ReceiptsError, match="already listed"):
        nc.write_index(env.repo, "20270114", [MANIFEST], utc(NEXT_DAY))
    assert not (env.repo / "index/20270114.json").exists()


def test_a_failed_push_does_not_advance_the_cut_and_the_same_commit_is_pushed_later(env):
    env.after(env.emit(T0))
    away = env.tmp / "away.git"
    env.bare.rename(away)
    assert env.seal(NEXT_DAY) == "push_failed"
    commit = git(env.repo, "rev-parse", "HEAD").strip()
    assert nc.verified(env.repo) == {}
    env.after(env.emit(utc("2027-01-13 00:50Z")))
    assert env.seal("2027-01-14 00:35Z") == "push_failed"
    assert [d for d, _ in nc.indexes(env.repo)] == ["20270112"]  # no new index on top of an unverified one
    away.rename(env.bare)
    assert env.seal("2027-01-14 00:45Z") == "sealed"
    assert nc.verified(env.repo) == {"20270112": commit}
    assert git(env.bare, "rev-parse", "refs/heads/main").strip() == commit
    assert env.seal("2027-01-14 00:55Z") == "sealed" and env.commits() == 2


def test_a_listed_file_altered_before_the_push_is_an_error(env):
    env.after(env.emit(T0))
    env.bare.rename(env.tmp / "away.git")
    assert env.seal(NEXT_DAY) == "push_failed"
    (env.repo / MANIFEST).write_text("{}")
    with pytest.raises(nc.ReceiptsError, match="altered"):
        env.seal()


def test_an_index_waits_on_the_same_bytes_for_both_authorities_and_no_other_is_built(env):
    env.after(env.emit(T0))
    env.tsas.down = {"two"}
    assert env.seal(NEXT_DAY) == "unstamped"
    written = (env.repo / "index/20270112.json").read_bytes()
    assert subprocess.run(["git", "-C", str(env.repo), "rev-parse", "HEAD"], capture_output=True).returncode
    assert subprocess.run(["git", "-C", str(env.bare), "rev-parse", "refs/heads/main"], capture_output=True).returncode
    asked = env.tsas.count("two")
    for minutes in (10, 20, 30):  # every 10 min during the first 6 h
        assert env.seal(utc(NEXT_DAY) + pd.Timedelta(minutes=minutes)) == "unstamped"
    assert env.tsas.count("two") == asked + 3 and env.tsas.count("one") == 2  # one manifest, one index
    env.after(env.emit(utc("2027-01-13 07:20Z")))  # written meanwhile: pending
    asked = env.tsas.count("two")
    for minutes in range(0, 180, 10):  # after 6 h: once an hour, without limit
        assert env.seal(utc("2027-01-14 09:05Z") + pd.Timedelta(minutes=minutes)) == "unstamped"
    assert env.tsas.count("two") == asked + 3
    assert [d for d, _ in nc.indexes(env.repo)] == ["20270112"]
    assert (env.repo / "index/20270112.json").read_bytes() == written
    env.tsas.down = set()
    assert env.seal("2027-01-17 10:00Z") == "sealed"
    assert env.commits() == 1  # the index and both stamps went in one commit
    assert {"index/20270112.json", "stamps/one/index/20270112.tsr", "stamps/two/index/20270112.tsr"} <= set(
        env.remote_files())
    assert env.seal("2027-01-17 10:10Z") == "sealed"  # the first one after recovery lists what was left
    assert {"manifest/20270113/0720.json", "inputs/20270113/0720.json"} <= set(env.paths("20270116"))


def test_the_inventory_is_taken_under_the_repository_lock(env, monkeypatch):
    env.after(env.emit(T0))
    held = []

    def spy(repo):
        with live.repo_lock(repo) as got:
            held.append(not got)
        return original(repo)

    original = nc.inventory
    monkeypatch.setattr(nc, "inventory", spy)
    assert env.seal(NEXT_DAY) == "sealed"
    assert held == [True]


def test_the_activity_entry_is_stored_with_the_token_and_committed_next(env, monkeypatch):
    env.after(env.emit(T0))
    monkeypatch.setenv("AWR_RECEIPTS_TOKEN", "placeholder")
    seen = []

    def http_get(url, headers, params):
        seen.append((url, headers.get("Authorization")))
        head = git(env.bare, "rev-parse", "refs/heads/main").strip()
        if "page2" not in url:
            return 200, {"Link": '<https://api.github.com/page2>; rel="next"'}, [{"after": "0" * 40}]
        return 200, {}, [{"id": 7, "after": head, "activity_type": "branch_creation", "timestamp": "x"}]

    env.clock.now = utc(NEXT_DAY)
    assert nc.seal(env.repo, env.cfg, now=env.clock, post=env.tsas.post, http_get=http_get) == "sealed"
    record = json.loads((env.repo / "activity/20270112.json").read_bytes())
    assert record["entry"]["id"] == 7 and record["commit"] == nc.verified(env.repo)["20270112"]
    assert seen[0] == ("https://api.github.com/repos/owner/repo/activity", "Bearer placeholder")
    assert env.seal("2027-01-14 00:35Z") == "sealed"
    assert "activity/20270112.json" in env.remote_files()


def test_the_token_never_follows_a_link_to_another_host(env):
    urls = []

    def http_get(url, headers, params):
        urls.append(url)
        return 200, {"Link": '<https://elsewhere.invalid/x>; rel="next"'}, []

    assert nc.fetch_activity(env.cfg, "main", "0" * 40, http_get) is None
    assert len(urls) == 1


def test_keys_hold_the_cases_and_no_probability(env):
    env.emit(T0)
    nc.write_keys(env.repo)
    env.emit(T0 + HALF)
    nc.write_keys(env.repo)
    for risk in ("wind", "fog"):
        table = pd.read_parquet(env.repo / f"keys/nowcast_{risk}.parquet")
        assert list(table.columns) == list(nc.KEY_COLUMNS)
        wanted = []
        for name in ("0920", "0950"):
            doc = json.loads((env.repo / f"manifest/20270112/{name}.json").read_bytes())
            wanted += [(doc["slot"], icao, lead) for icao, lead in doc["keys"][risk]]
        assert list(table[["slot", "icao", "lead"]].itertuples(index=False, name=None)) == wanted
        row = table.iloc[0]
        assert row["deadline"] == T0 + pd.Timedelta(hours=row["lead"] - 1)
        assert row["manifest_sha256"] == _sha(env.repo / MANIFEST)


# --------------------------------------------------------------------------- drill
@pytest.mark.parametrize("branch", ["ensayo/x", "main"])
def test_the_drill_defers_a_stamp_until_the_index_only_on_a_rehearsal_branch(tmp_path, authorities, monkeypatch,
                                                                            branch):
    env = Env(tmp_path, authorities, monkeypatch, branch)
    (env.repo / ".drill.json").write_text(json.dumps({"defer": ["2350"]}))
    t0 = utc("2027-01-12 23:50Z")
    name = "manifest/20270112/2350.json"
    env.after(env.emit(t0))
    env.retry("2027-01-13 00:15Z")
    if branch == "main":
        assert nc.valid_stamps(env.repo, name, env.cfg.tsas)
        return
    assert not nc.valid_stamps(env.repo, name, env.cfg.tsas)
    assert env.seal(NEXT_DAY) == "sealed"
    env.retry("2027-01-13 00:45Z")
    first = nc.k7_time(env.repo, name, env.cfg.tsas)
    assert first == utc("2027-01-13 00:45Z")
    assert nc.confirmatory_leads(t0, first) == (2, 3, 4, 5, 6)
    assert env.seal("2027-01-14 00:35Z") == "sealed"
    assert "stamps/one/20270112/2350.tsr" in env.paths("20270113")


def test_the_burst_stops_when_t0_passes_during_it(env):
    result = env.emit(T0)
    env.tsas.down = {"one", "two"}

    def slow(url, data, headers):
        env.clock.now = T0  # the first attempt ends at t0
        return env.tsas.post(url, data, headers)

    env.clock.now = at(T0)
    nc.after(result, cfg=env.cfg, post=slow, now=env.clock)
    assert env.tsas.count("one") <= 1 and env.tsas.count("two") <= 1
    assert env.tsas.count("one") + env.tsas.count("two") >= 1


# --------------------------------------------------------------------------- one request per file and authority
RACE = """
import json, sys, time
from pathlib import Path
import pandas as pd
sys.path.insert(0, {tests!r})
from awr.nowcast import receipts_nc as nc
from test_nowcast_receipts import Tsas, config
authorities, repo, who = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
tsas = Tsas(authorities, lambda: pd.Timestamp.now("UTC"))
def post(url, data, headers):
    response = tsas.post(url, data, headers)  # signed now: its genTime is this instant
    if who == "slow":
        (repo / "signed").touch()
        time.sleep(3.0)  # and the answer arrives late
    return response
nc.attempt(repo, "manifest/20270112/0920.json", config(authorities).tsas[0], post)
print(len(tsas.sent))
"""


def test_two_processes_never_throw_away_the_earlier_stamp(tmp_path, authorities):
    repo = tmp_path / "repo"
    (repo / "tsa").mkdir(parents=True)
    for suffix in ("pem", "crt"):
        shutil.copyfile(authorities / "one/tsa.crt", repo / f"tsa/one.{suffix}")
    (repo / "tsa/two.pem").write_bytes((authorities / "two/tsa.crt").read_bytes())
    (repo / MANIFEST).parent.mkdir(parents=True)
    (repo / MANIFEST).write_text("{}\n")
    code = RACE.format(tests=str(Path(__file__).parent))
    root = str(Path(__file__).resolve().parent.parent)

    def start(who):
        return subprocess.Popen([sys.executable, "-c", code, str(authorities), str(repo), who], cwd=root,
                                stdout=subprocess.PIPE, text=True)

    slow = start("slow")
    for _ in range(600):
        if (repo / "signed").exists():
            break
        time.sleep(0.05)
    assert (repo / "signed").exists()
    time.sleep(1.1)  # a later request would get a later genTime, and its answer would come first
    signed_before = pd.Timestamp.now("UTC") - pd.Timedelta(seconds=1)
    fast = start("fast")
    assert fast.communicate(timeout=120)[0].strip() == "0"  # it waited and found the stamp there
    assert slow.communicate(timeout=120)[0].strip() == "1"
    stored = nc._signed_at((repo / "stamps/one/20270112/0920.tsr").read_bytes(), nc.openssl3())
    assert stored <= signed_before


# --------------------------------------------------------------------------- the pause an authority asks for
class Pause:
    def __init__(self, monkeypatch):
        self.at, self.slept = 1000.0, []
        monkeypatch.setattr(nc, "_clock", lambda: self.at)
        monkeypatch.setattr(nc, "_sleep", self.sleep)

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.at += seconds


def paced(env):
    one, two = env.cfg.tsas
    return replace(env.cfg, tsas=(one, replace(two, min_interval_s=15)))


def test_retries_and_late_stamps_leave_the_pause_between_requests(env, monkeypatch):
    env.cfg = paced(env)
    pause = Pause(monkeypatch)
    env.tsas.down = {"one", "two"}
    for i in range(3):
        env.after(env.emit(T0 + i * HALF))
    env.tsas.down = set()
    pause.at += 1000
    pause.slept.clear()
    times = []
    env.tsas.answer = lambda name, query, response: (times.append((name, pause.at)), response)[1]
    assert env.retry(T0 + 2 * HOUR) == 0
    asked = [t for name, t in times if name == "two"]
    assert len(asked) == 3 and all(b - a >= 15 for a, b in zip(asked, asked[1:]))
    assert len({t for name, t in times if name == "one"}) <= 3 and sum(pause.slept) == 30


def test_the_pause_never_delays_a_request_past_t0(env, monkeypatch):
    env.cfg = paced(env)
    result = env.emit(T0)
    pause = Pause(monkeypatch)
    env.tsas.down = {"two"}
    env.after(result)  # 8 min before t0: the three attempts are spaced
    assert pause.slept == [15, 15]
    env.clock.now = T0 - pd.Timedelta(seconds=5)  # a wait of 15 s would miss t0: the request goes at once
    env.after(result)
    assert pause.slept == [15, 15] and env.tsas.count("two") == 6
    env.clock.now = T0 + pd.Timedelta(minutes=1)  # late: it waits again
    env.after(result)
    assert pause.slept == [15, 15, 15]


# --------------------------------------------------------------------------- destination
@pytest.mark.parametrize("damage", ["other_repository", "push_url", "instead_of", "branch", "not_test_mode"])
def test_nothing_is_sent_to_a_destination_that_is_not_the_configured_one(env, damage):
    env.after(env.emit(T0))
    other = env.tmp / "other.git"
    subprocess.run(["git", "init", "-q", "--bare", str(other)], check=True, capture_output=True)
    cfg, branch = env.cfg, "main"
    if damage == "other_repository":
        git(env.repo, "remote", "set-url", "origin", str(other))
    if damage == "push_url":
        git(env.repo, "remote", "set-url", "--push", "origin", str(other))
    if damage == "instead_of":
        git(env.repo, "config", f"url.{other}.insteadOf", str(env.bare))
    if damage == "branch":
        git(env.repo, "symbolic-ref", "HEAD", "refs/heads/work")
    if damage == "not_test_mode":
        cfg = replace(cfg, test_remote=None)  # a local path is never the repository of the configuration
    env.clock.now = utc(NEXT_DAY)
    sent = len(env.tsas.sent)
    with pytest.raises(nc.ReceiptsError, match="destination|working copy"):
        nc.seal(env.repo, cfg, branch=branch, now=env.clock, post=env.tsas.post, http_get=no_activity)
    assert len(env.tsas.sent) == sent and not (env.repo / "index").exists()
    for bare in (env.bare, other):
        assert not git(bare, "for-each-ref")


def test_the_configured_repository_and_only_ensayo_or_the_configured_branch(env):
    cfg = replace(env.cfg, test_remote=None)
    for url in ("https://github.com/owner/repo.git", "git@github.com:owner/repo.git"):
        git(env.repo, "remote", "set-url", "origin", url)
        nc.destination(env.repo, cfg, "main")
    git(env.repo, "symbolic-ref", "HEAD", "refs/heads/work")
    with pytest.raises(nc.ReceiptsError, match="neither"):
        nc.destination(env.repo, cfg, "work")


# --------------------------------------------------------------------------- later verification and chains
def test_a_stored_stamp_stays_valid_after_the_certificate_expires(tmp_path):
    folder = tmp_path / "short"
    _authority(folder, "short")
    end = pd.Timestamp.now("UTC") + pd.Timedelta(seconds=6)
    subprocess.run(["openssl", "req", "-x509", "-key", str(folder / "tsa.key"), "-out", str(folder / "tsa.crt"),
                    "-subj", "/CN=short", "-addext", "extendedKeyUsage=critical,timeStamping", "-not_before",
                    "20260101000000Z", "-not_after", f"{end:%Y%m%d%H%M%S}Z"], check=True, capture_output=True)
    repo = tmp_path / "repo"
    (repo / "tsa").mkdir(parents=True)
    shutil.copyfile(folder / "tsa.crt", repo / "tsa/a.pem")
    digest = _sha(folder / "tsa.crt")
    tsa = nc.Tsa("short", "https://tsa.invalid/short", "tsa/a.pem", "tsa/a.pem", digest, digest)
    (repo / MANIFEST).parent.mkdir(parents=True)
    (repo / MANIFEST).write_text("{}\n")
    tsas = Tsas(tmp_path, lambda: None)
    assert nc.attempt(repo, MANIFEST, tsa, tsas.post)
    time.sleep(max((end - pd.Timestamp.now("UTC")).total_seconds(), 0) + 1.5)
    response = (repo / "stamps/short/20270112/0920.tsr").read_bytes()
    (tmp_path / "reply.tsr").write_bytes(response)
    today = subprocess.run([nc.openssl3(), "ts", "-verify", "-digest", _sha(repo / MANIFEST), "-in",
                            str(tmp_path / "reply.tsr"), "-CAfile", str(repo / "tsa/a.pem")], capture_output=True)
    assert today.returncode  # verified at today's date the certificate has expired
    assert set(nc.valid_stamps(repo, MANIFEST, [tsa])) == {"short"}


def test_an_older_pinned_chain_still_verifies_its_stamps(env):
    env.after(env.emit(T0))
    one, two = env.cfg.tsas
    old = {"version": 1, "ca_file": one.ca_file, "untrusted": one.untrusted, "ca_sha256": one.ca_sha256,
           "untrusted_sha256": one.untrusted_sha256}
    changed = nc.Tsa(one.name, one.url, two.ca_file, two.untrusted, two.ca_sha256, two.untrusted_sha256,
                     chain_version=2)
    assert nc.valid_stamps(env.repo, MANIFEST, [changed]) == {}
    rotated = replace(changed, extra_chains=[old])
    assert set(nc.valid_stamps(env.repo, MANIFEST, [rotated])) == {"one"}
    response = (env.repo / "stamps/one/20270112/0920.tsr").read_bytes()
    assert nc.verified_at_gentime(env.repo, rotated, response, _sha(env.repo / MANIFEST)) == 1
    log = [json.loads(line) for line in (env.repo / ".stamps.log").read_text().splitlines()]
    assert {r["chain_version"] for r in log} == {1}  # the record names the version


# --------------------------------------------------------------------------- openssl and configuration
def test_only_openssl_3_is_accepted(tmp_path, monkeypatch):
    fake = tmp_path / "bin/openssl"
    fake.parent.mkdir()
    fake.write_text("#!/bin/sh\necho 'LibreSSL 3.3.6'\n")
    fake.chmod(0o755)
    real = nc.openssl3()
    monkeypatch.setattr(nc, "_openssl_found", {})
    monkeypatch.setattr(nc, "OPENSSL_DIRS", (str(Path(real).parent),))  # the fallback directory (Homebrew's on the Mac)
    assert nc.openssl3(str(fake.parent)) != str(fake)  # the fallback is used instead
    monkeypatch.setattr(nc, "_openssl_found", {})
    monkeypatch.setattr(nc, "OPENSSL_DIRS", ())
    with pytest.raises(nc.ReceiptsError, match="OpenSSL 3 is needed.*LibreSSL"):
        nc.openssl3(str(fake.parent))
    assert nc.openssl3(str(Path(real).parent)) == real


def test_the_sealed_configuration_has_digicert_and_sectigo_and_needs_two(authorities):
    cfg = nc.Config.load()
    assert {t.name: (t.url, t.min_interval_s) for t in cfg.tsas} == {
        "sectigo": ("http://timestamp.sectigo.com", 15), "digicert": ("http://timestamp.digicert.com", 0)}
    sectigo = cfg.tsas[0]
    assert (sectigo.ca_sha256[:8], sectigo.untrusted_sha256[:8]) == ("8a3dbcb9", "c15d30ce")
    assert cfg.test_remote is None
    with pytest.raises(nc.ReceiptsError, match="two time-stamping"):
        nc.Config("o", "r", cfg.tsas[:1])
    code = "".join((Path(nc.__file__).parent / f"{m}.py").read_text() for m in ("receipts_nc", "live_sources"))
    assert "freetsa" not in code and "digicert" not in code and "sectigo" not in code


# --------------------------------------------------------------------------- a stored stamp that does not verify
STAMP = "stamps/one/20270112/0920.tsr"


def test_a_damaged_stamp_outside_custody_is_set_aside_and_asked_again(env):
    env.after(env.emit(T0))
    good = (env.repo / STAMP).read_bytes()
    (env.repo / STAMP).write_bytes(good[:100])
    asked = env.tsas.count("one")
    assert env.retry(T0 + HOUR) == 0 and env.tsas.count("one") == asked + 1
    assert set(nc.valid_stamps(env.repo, MANIFEST, env.cfg.tsas)) == {"one", "two"}
    assert [p.read_bytes() for p in (env.repo / ".quarantine").iterdir()] == [good[:100]]
    # a pending index recovers the same way, over the same bytes
    env.tsas.down = {"two"}
    assert env.seal(NEXT_DAY) == "unstamped"
    own = env.repo / "stamps/one/index/20270112.tsr"
    own.write_bytes(b"rubbish")
    env.tsas.down = set()
    data = (env.repo / "index/20270112.json").read_bytes()
    assert env.seal("2027-01-13 00:50Z") == "sealed"
    assert (env.repo / "index/20270112.json").read_bytes() == data and own.read_bytes() != b"rubbish"


@pytest.mark.parametrize("custody", ["listed", "committed"])
def test_a_damaged_stamp_under_custody_is_an_integrity_error(env, custody):
    env.after(env.emit(T0))
    if custody == "listed":
        env.tsas.down = {"one", "two"}
        assert env.seal(NEXT_DAY) == "unstamped"  # the index lists the stamp and is not committed
        env.tsas.down = set()
    else:
        git(env.repo, "add", STAMP)
    (env.repo / STAMP).write_bytes(b"rubbish")
    asked = len(env.tsas.sent)
    for step in (lambda: nc.attempt(env.repo, MANIFEST, env.cfg.tsas[0], env.tsas.post),
                 lambda: env.retry(T0 + HOUR)):
        with pytest.raises(nc.ReceiptsError, match="integrity"):
            step()
    assert len(env.tsas.sent) == asked and (env.repo / STAMP).read_bytes() == b"rubbish"


def test_one_damaged_stamp_does_not_leave_the_others_unasked(env):
    env.after(env.emit(T0))
    git(env.repo, "add", STAMP)
    (env.repo / STAMP).write_bytes(b"rubbish")
    env.emit(T0 + HALF)  # not stamped yet
    with pytest.raises(nc.ReceiptsError, match="integrity"):
        env.retry(T0 + HOUR)
    assert set(nc.valid_stamps(env.repo, "manifest/20270112/0950.json", env.cfg.tsas)) == {"one", "two"}


# --------------------------------------------------------------------------- the seal job: 00:30 UTC
def seal_script():
    import importlib.util

    path = Path(__file__).resolve().parent.parent / "scripts/phase8_seal.py"
    spec = importlib.util.spec_from_file_location("phase8_seal_job", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_job_takes_the_inventory_before_its_retries(env, tmp_path, monkeypatch):
    monkeypatch.setattr(nc.Config, "load", classmethod(lambda cls, path=None: env.cfg))
    config_file = tmp_path / "config.json"
    config_file.write_text("{}")
    env.tsas.down = {"two"}
    env.after(env.emit(T0 + 29 * HALF))  # 23:50: stamped by one authority only
    env.tsas.down = set()
    env.clock.now = utc("2027-01-13 00:30Z")
    argv = ["--live-root", str(tmp_path / "live"), "--repo-root", str(env.repo), "--config", str(config_file)]
    seal_script().main(argv, token=lambda name: None, post=env.tsas.post, http_get=no_activity, now=env.clock)
    assert set(env.paths("20270112")) == {"manifest/20270112/2350.json", "inputs/20270112/2350.json",
                                          "stamps/one/20270112/2350.tsr"}  # what was there at 00:30
    assert (env.repo / "stamps/two/20270112/2350.tsr").is_file()  # brought by the retries of the same run
    # something under custody does not verify: the run says so, and still retries the emissions
    (env.repo / "stamps/one/20270112/2350.tsr").write_bytes(b"rubbish")
    env.emit(T0 + 30 * HALF)
    code = seal_script().main(argv, token=lambda name: None, post=env.tsas.post, http_get=no_activity, now=env.clock)
    row = json.loads((tmp_path / "live/seal_runs.jsonl").read_text().splitlines()[-1])
    assert code == 1 and any("integrity" in e or "altered" in e for e in row["errors"])
    assert len(nc.valid_stamps(env.repo, "manifest/20270113/0020.json", env.cfg.tsas)) == 2


@pytest.mark.parametrize("zone", ["UTC", "Europe/Madrid", "Asia/Kolkata", "America/St_Johns"])
def test_the_seal_job_has_a_run_at_0030_utc_in_any_zone(zone):
    text = (Path(__file__).resolve().parent.parent / "scripts/launchd/com.francisco.awr-nowcast-seal.plist").read_bytes()
    minutes = {entry["Minute"] for entry in plistlib.loads(text)["StartCalendarInterval"]}
    for day in ("2027-01-15", "2027-07-15"):
        assert pd.Timestamp(f"{day} 00:30Z").tz_convert(zone).minute in minutes
    assert not minutes & {12, 42}


# --------------------------------------------------------------------------- fractions of a second
def test_a_gentime_with_a_fraction_is_read_and_kept(tmp_path):
    folder = tmp_path / "fine"
    _authority(folder, "fine")
    with open(folder / "tsa.cnf", "a") as handle:
        handle.write("clock_precision_digits = 6\n")
    repo = tmp_path / "repo"
    (repo / "tsa").mkdir(parents=True)
    shutil.copyfile(folder / "tsa.crt", repo / "tsa/a.pem")
    digest = _sha(folder / "tsa.crt")
    tsa = nc.Tsa("fine", "https://tsa.invalid/fine", "tsa/a.pem", "tsa/a.pem", digest, digest)
    (repo / MANIFEST).parent.mkdir(parents=True)
    (repo / MANIFEST).write_text("{}\n")
    assert nc.attempt(repo, MANIFEST, tsa, Tsas(tmp_path, lambda: None).post)
    signed = nc.valid_stamps(repo, MANIFEST, [tsa])["fine"]
    assert signed.microsecond or signed.nanosecond
    t0 = signed.floor("s")  # the limit of lead 1, a fraction of a second before the stamp
    assert nc.confirmatory_leads(t0, signed) == (2, 3, 4, 5, 6)
    assert nc.confirmatory_leads(signed, signed) == (1, 2, 3, 4, 5, 6)


# --------------------------------------------------------------------------- the guard of the fit
def test_the_fit_guard_verifies_at_gentime_with_the_pinned_versions(tmp_path, capsys):
    short, newer = tmp_path / "short", tmp_path / "newer"
    _authority(short, "short")
    _authority(newer, "newer")
    end = pd.Timestamp.now("UTC") + pd.Timedelta(seconds=6)
    subprocess.run(["openssl", "req", "-x509", "-key", str(short / "tsa.key"), "-out", str(short / "tsa.crt"),
                    "-subj", "/CN=short", "-addext", "extendedKeyUsage=critical,timeStamping", "-not_before",
                    "20260101000000Z", "-not_after", f"{end:%Y%m%d%H%M%S}Z"], check=True, capture_output=True)
    repo = tmp_path / "receipts"
    for name in ("tsa", "preregistration", "amendments/A1", "stamps/digicert"):
        (repo / name).mkdir(parents=True)
    shutil.copyfile(short / "tsa.crt", repo / "tsa/old.pem")
    shutil.copyfile(newer / "tsa.crt", repo / "tsa/new.pem")
    protocol, amendment = tmp_path / "protocol.md", tmp_path / "amendment.md"
    protocol.write_text("p\n")
    amendment.write_text("a\n")
    pre = repo / "preregistration/manifest.json"
    pre.write_text(json.dumps({"files": {"nowcast_protocol.md": _sha(protocol)}}))
    a1 = repo / "amendments/A1/manifest.json"
    a1.write_text(json.dumps({"files": {"nowcast_protocol_amendment_01.md": _sha(amendment)},
                              "preregistration_manifest_sha256": _sha(pre)}))
    for manifest, stem in ((pre, "preregistration"), (a1, "amendment_A1")):
        response = Tsas(tmp_path, lambda: None).post("https://tsa.invalid/short", rc.timestamp_query(_sha(manifest)), {})
        (repo / f"stamps/digicert/{stem}.tsr").write_bytes(response)
    old = {"version": 1, "ca_file": "tsa/old.pem", "untrusted": "tsa/old.pem", "ca_sha256": _sha(repo / "tsa/old.pem"),
           "untrusted_sha256": _sha(repo / "tsa/old.pem")}
    entry = {"name": "digicert", "chain_version": 2, "ca_file": "tsa/new.pem", "untrusted": "tsa/new.pem",
             "ca_sha256": _sha(repo / "tsa/new.pem"), "untrusted_sha256": _sha(repo / "tsa/new.pem"),
             "extra_chains": [old]}
    config_file = tmp_path / "config.json"
    config_file.write_text(json.dumps({"preregistration": {"manifest_sha256": _sha(pre)},
                                       "amendment_A1": {"manifest_sha256": _sha(a1)}, "tsas": [entry]}))
    scripts = str(Path(__file__).resolve().parent.parent / "scripts")
    sys.path.insert(0, scripts)
    try:
        import phase8_refs
    finally:
        sys.path.remove(scripts)
    time.sleep(max((end - pd.Timestamp.now("UTC")).total_seconds(), 0) + 1.5)  # the signing certificate has expired
    assert phase8_refs.check_seal(protocol, config_file, repo, amendment=amendment) == _sha(protocol)
    assert "chain version 1" in capsys.readouterr().err

"""Stamps, daily index and push (T12b): two throw-away local TSAs (``openssl ts -reply``) and a local bare repository.

Nothing leaves the machine.  The ``genTime`` the code reads is replaced by the test clock, so K7 can be placed.
"""
import hashlib
import json
import shutil
import subprocess
import threading
from pathlib import Path

import pandas as pd
import pytest
from test_nowcast_live import T0, Clock, at, emitter

from awr.nowcast import live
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


def config(authorities):
    tsas = tuple(
        nc.Tsa(name, f"https://tsa.invalid/{name}", f"tsa/{name}.pem", f"tsa/{name}.crt",
               _sha(authorities / name / "tsa.crt"), _sha(authorities / name / "tsa.crt"))
        for name in ("one", "two"))
    return nc.Config("owner", "repo", tsas)


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


def no_activity(url, headers, params):
    return 200, {}, []


class Env:
    def __init__(self, tmp_path, authorities, monkeypatch, branch="main"):
        self.clock = Clock(at(T0))
        self.tsas = Tsas(authorities, self.clock)
        monkeypatch.setattr(nc, "timestamp_time", lambda response: self.tsas.times[response])
        self.cfg = config(authorities)
        self.tmp = tmp_path
        self.repo = tmp_path / "repo"
        self.bare = tmp_path / "remote.git"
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
        return nc.seal(self.repo, self.cfg, now=self.clock, post=self.tsas.post, http_get=no_activity, **kw)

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


def test_without_any_stamp_the_index_is_not_committed_with_one_it_is(env):
    env.after(env.emit(T0))
    env.tsas.down = {"one", "two"}
    assert env.seal(NEXT_DAY) == "unstamped"
    assert subprocess.run(["git", "-C", str(env.repo), "rev-parse", "HEAD"], capture_output=True).returncode
    written = (env.repo / "index/20270112.json").read_bytes()
    env.tsas.down = {"one"}
    assert env.seal("2027-01-13 00:45Z") == "sealed"
    assert (env.repo / "index/20270112.json").read_bytes() == written
    assert "stamps/two/index/20270112.tsr" in env.remote_files()
    env.tsas.down = set()
    env.retry("2027-01-13 00:55Z")  # the missing index stamp is retried too, and listed by the next index
    assert env.seal("2027-01-14 00:35Z") == "sealed"
    assert "stamps/one/index/20270112.tsr" in env.paths("20270113")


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

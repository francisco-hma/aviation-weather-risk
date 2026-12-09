"""The prospective opening (T18, gate G6) on synthetic data: emissions of the real live pipeline stamped by two local
TSAs, indexed and pushed to a local bare repository; labels from a synthetic IEM; nothing leaves the machine."""
import base64
import fcntl
import importlib.util
import json
import shutil
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from test_nowcast_live import T0, Artifact, Clock, Satellite, Sources, at, emitter
from test_nowcast_receipts import Env, Tsas, _authority, config, git
from test_nowcast_taf import capture

from awr.custody import PHASE7_AIRPORTS
from awr.nowcast import live, opening, taf, window
from awr.nowcast import receipts_nc as nc
from awr.nowcast.opening import OpeningRefused
from awr.nowcast.tramo import utc

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("phase8_open_window", ROOT / "scripts/phase8_open_window.py")
script = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = script
_spec.loader.exec_module(script)

HALF = pd.Timedelta(minutes=30)
SLOTS = [T0 + i * HALF for i in range(24)]
MISSED, LATE, UNSTAMPED, AFTER_INDEX = SLOTS[5], SLOTS[8], SLOTS[11], T0 + 40 * HALF
DAY0 = live.slot_key(T0)
OPENS = utc("2027-01-12") + pd.Timedelta(days=325, hours=6)


class Taf(Artifact):
    """The fake artefact plus the 3 h wind, and an optional shift of N for the audit."""

    shift = 0.0

    def predict(self, batch):
        out = super().predict(batch)
        three = out[(out["event"] == "wind") & out["series"].isin(["N", "N_noL2", "C", "P"])].assign(event="wind3h")
        out = pd.concat([out, three], ignore_index=True)
        out.loc[out["series"] == "N", "p"] = (out.loc[out["series"] == "N", "p"] * 0.9 + self.shift)
        return out


FROZEN_FACTORY = "awr.nowcast.provisional:factory"


def rehearsal_frozen() -> dict:
    return {**script.REHEARSAL_CHOICES, "live_artifact": FROZEN_FACTORY, "amendments_sha256": {
        name: opening.sha(ROOT / name) for name in opening.AMENDMENTS}}


def _frozen_sha() -> str:
    return opening.sha_bytes((json.dumps(rehearsal_frozen(), indent=2, sort_keys=True, default=str) + "\n").encode())


Taf.sha256 = _frozen_sha()  # the live artefact is identified by the hash of frozen_choices.json


def shifted(by):
    artifact = Taf()
    artifact.shift = by
    return lambda: artifact


def name(t0):
    return f"manifest/{t0:%Y%m%d}/{t0:%H%M}.json"


def build_world(root: Path, authorities: Path, branch: str, second_index: bool = False) -> dict:
    with pytest.MonkeyPatch.context() as patch:
        env = Env(root, authorities, patch, branch=branch)
        env.emitter, _ = emitter(root, env.clock, artifact=Taf(), sources=Sources(
            env.clock, satellite=Satellite(), taf=capture))

        def stamp(t0, when):
            env.clock.now = utc(when)
            for tsa in env.cfg.tsas:
                assert nc.attempt(env.repo, name(t0), tsa, env.tsas.post, env.clock)

        for t0 in SLOTS:
            if t0 == MISSED:
                continue
            env.emit(t0)
            if t0 not in (LATE, UNSTAMPED):
                stamp(t0, at(t0, -5))
        stamp(LATE, LATE + pd.Timedelta(hours=3))  # leads 4, 5 and 6 only
        assert env.seal("2027-01-13 00:35Z") == "sealed"
        env.emit(AFTER_INDEX)  # in no index
        stamp(AFTER_INDEX, at(AFTER_INDEX, -5))
        if second_index:
            assert env.seal("2027-01-14 00:35Z") == "sealed"
        return env.tsas.times


@pytest.fixture(scope="module")
def authorities(tmp_path_factory):
    root = tmp_path_factory.mktemp("tsas")
    for tsa in ("one", "two"):
        _authority(root / tsa, tsa)
    return root


@pytest.fixture(scope="module")
def template(tmp_path_factory, authorities):
    root = tmp_path_factory.mktemp("window")
    return root, build_world(root, authorities, "main")


def iem(icao, first, last):
    """The synthetic archive has reports on two days only; every other day of the window is empty."""
    lines = ["station,valid,drct,sknt,gust,vsby,metar"]
    for t in pd.date_range("2027-01-12 06:00", "2027-01-13 12:00", freq="30min"):
        if not first <= t.date() <= last:
            continue
        step = int(t.timestamp() // 1800)
        raw = (f"{icao} {t:%d%H%M}Z {('27003KT', '34028G35KT', '09012KT')[step % 3]} "
               f"{('9999 FEW012', '0500 FG VV002')[step % 5 == 0]} 12/07 Q1015")
        lines.append(f"{icao},{t:%Y-%m-%d %H:%M},270,3,M,6.21,{raw}")
    return "\n".join(lines) + "\n"


BEFORE_DAY0 = at(T0, -20)  # the rules are sealed before the t_cut of T0


class World:
    def __init__(self, tmp_path, authorities, template, monkeypatch):
        source, times = template
        self.tmp = tmp_path
        self.data = tmp_path / "data"
        self.results = tmp_path / "results"
        self.results.mkdir()
        self.repo = self.data / "phase8/receipts_repo"
        shutil.copytree(source / "repo", self.repo)
        self.bare = tmp_path / "remote.git"
        shutil.copytree(source / "remote.git", self.bare)
        git(self.repo, "remote", "set-url", "origin", str(self.bare))
        self.clock = Clock(BEFORE_DAY0)
        self.tsas = Tsas(authorities, self.clock)
        self.tsas.times.update(times)
        monkeypatch.setattr(nc, "timestamp_time", lambda response, openssl="openssl": self.tsas.times[response])
        self.cfg = config(authorities, test_remote=str(self.bare))
        self.code = tmp_path / "checkout"  # a checkout with a TAF protocol, which does not exist yet
        for relative in (*window.REQUIRED_CODE, *window.DOCUMENTS.values()):
            (self.code / relative).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / relative, self.code / relative)
        (self.code / window.TAF_PROTOCOL).write_text("synthetic TAF protocol\n")
        self.paths = window.Paths(self.results, self.code, self.data, tmp_path / "unused.json")
        self.fetched = []
        self.hooks = script.Hooks(now=Clock(OPENS), fetch=self.fetch, sleep=lambda s: None, http_get=self.activity,
                                  artifact=shifted(0.0), config=self.cfg, n_boot=200,
                                  resources=lambda path: (1e12, 1e12))
        self.records()

    def fetch(self, icao, first, last):
        self.fetched.append((icao, str(first), str(last)))
        return iem(icao, first, last)

    def activity(self, url, headers, params):
        commits = git(self.bare, "rev-list", "--all").split()
        return 200, {}, [{"after": c, "activity_type": "push"} for c in commits]

    def write(self, file, content):
        opening.write_json(self.results / file, content)

    def push(self, *files):
        nc.git(self.repo, "add", "--", *files)
        nc.git(self.repo, "commit", "-q", "-m", "window")
        nc.git(self.repo, "push", "-q", "origin", "HEAD:refs/heads/main")

    def records(self, *, sealed=BEFORE_DAY0, day0=DAY0, push=True, **changes):
        self.write("frozen_choices.json", rehearsal_frozen())
        self.write("g3.json", {"gate": "G3", "passed": True, "frozen_sha256": opening.sha(self.paths.frozen)})
        content = {**window.pins(self.paths, self.cfg), "artifact_spec": FROZEN_FACTORY,
                   "artefact_sha256": Taf.sha256, "fog_descriptive": False,
                   "providers": dict(script.UNKNOWN_PROVIDERS), **changes}
        shutil.rmtree(self.repo / "window", ignore_errors=True)
        self.clock.now = utc(sealed)
        files = window.seal_rules(self.paths, self.cfg, content, post=self.tsas.post)
        if push:
            self.push(*files)
        self.anchor(day0)

    def anchor(self, day0, **changes):
        """A day-0 record written by hand, for any emission: what ``fix_day0`` writes, or a forgery of it."""
        relative = live._relative("manifest", day0)
        source = self.repo / relative
        data = source.read_bytes() if source.is_file() else git(self.bare, "show", f"main:{relative}").encode()
        stamps = {t.name: base64.b64encode((self.repo / nc.stamp_rel(relative, t.name)).read_bytes()).decode()
                  for t in self.cfg.tsas}
        self.write("window_day0.json", {"schema": window.SCHEMA, "day0": day0,
                                        "rules_sha256": opening.sha(self.repo / window.RULES),
                                        "manifest_sha256": live._sha(data), "manifest": data.decode(),
                                        "stamps": stamps, **changes})
        self.authorise()

    def authorise(self, **changes):
        self.write("g6_authorization.json", {"gate": "G6", "authorized": True, "authorized_by": "author",
                                             "phrase": "autorizo abrir la ventana", "date": "2027-12-01",
                                             "day0_sha256": opening.sha(self.paths.day0), **changes})

    def final(self, resume=None, paths=None, **hooks):
        return script.run_final(paths or self.paths, replace(self.hooks, **hooks), resume)

    def receipts(self):
        return window.verify_receipts(self.repo, self.cfg, "main", window.calendar(DAY0), self.tmp / "snapshot",
                                      http_get=self.activity)

    def refused(self, match, **hooks):
        with pytest.raises(OpeningRefused, match=match):
            self.final(**hooks)
        assert not self.paths.opened.exists() and not self.fetched


@pytest.fixture
def w(tmp_path, authorities, template, monkeypatch):
    return World(tmp_path, authorities, template, monkeypatch)


# --------------------------------------------------------------------------- calendar, draw, inventory
def test_the_window_is_46_weeks_from_the_midnight_of_day_0_and_opens_9_days_and_6_hours_later():
    cal = window.calendar("20270112T0920")
    assert cal.anchor == utc("2027-01-12") and cal.end == utc("2027-11-30")
    assert cal.matures == utc("2027-12-03 06:00")
    assert cal.holds(utc("2027-01-12 09:20")) and not cal.holds(utc("2027-01-12 08:50"))
    assert cal.holds(utc("2027-11-29 23:50")) and not cal.holds(cal.end)
    assert cal.block(utc("2027-01-18 23:50")) == 0 and cal.block(utc("2027-01-19 00:20")) == 1
    assert [str(d) for d in cal.label_dates()] == ["2027-01-11", "2027-11-30"]
    table = window.blocks(cal, [cal.anchor + i * HALF for i in range(99)] + [cal.anchor + pd.Timedelta(days=7)] * 100)
    assert len(table) == 46 and list(table["usable"][:3]) == [False, True, False]


def test_the_audit_draws_ceil_5_percent_with_the_seed_of_the_protocol():
    assert [len(window.draw(n)) for n in (1, 20, 21, 60, 100, 15456)] == [1, 1, 2, 3, 5, 773]
    assert window.draw(60) == list(np.random.default_rng(20261201).choice(60, size=3, replace=False))


def test_the_window_inventory_is_that_of_protocol_15_4():
    inventory = {c["id"]: c for c in window.inventory({"wind": "D_B", "fog": "D_B"})}
    family = [c["family"] for c in inventory.values()]
    assert (family.count("principal"), family.count("secondary"), family.count("descriptive")) == (6, 108, 15)  # S3 3, S5 2, S6 4, S7 4, S11 2
    assert not any(i.startswith("S8.") for i in inventory)
    assert {inventory[i]["family"] for i in ("S3.C", "S5.raw_B", "S6.wind.P", "S7.fog.canarias", "S11.wind")} == {
        "descriptive"}
    assert inventory["TAF.fog"]["comparator"] == "TAF" and inventory["seal.wind.LEMD.C"]["family"] == "secondary"
    na = window.not_applicable(script.REHEARSAL_CHOICES, list(inventory.values()))
    assert "seal.wind.LEMD.D_B" in na and "seal.fog.LEZL.P" in na
    assert "seal.fog.LEMD.D_B" not in na and inventory["seal.fog.LEMG.D_B"]["na"] is None
    assert not any(i.startswith("S8.") for i in na)


# --------------------------------------------------------------------------- guards
def test_not_before_the_calendar(w):
    w.refused("not before", now=Clock(OPENS - pd.Timedelta(seconds=1)))
    w.final()


@pytest.mark.parametrize("change", [{"authorized": False}, {"authorized_by": " "}, {"phrase": ""}, {"date": ""},
                                    {"gate": "G4"}, {"day0_sha256": "0" * 64}])
def test_the_authorisation_of_the_author_must_cover_this_window(w, change):
    w.authorise(**change)
    w.refused("G6 authorisation")


def test_without_a_record_of_authorisation_or_of_day_0_nothing_opens(w):
    w.paths.g6.unlink()
    w.refused("G6 authorisation")
    w.paths.day0.unlink()
    w.refused("day-0 record")


@pytest.mark.parametrize(("change", "match"), [
    ({"fog_descriptive": None}, "P5"), ({"frozen_sha256": "0" * 64}, "frozen_choices"),
    ({"g3_sha256": "0" * 64}, "G3"), ({"taf_protocol_sha256": "0" * 64}, "TAF protocol"),
    ({"inventory_sha256": "0" * 64}, "inventory"), ({"providers": {"ifs": " ", "gefs": "x", "satellite": "y"}}, "providers"),
    ({"amendment_02_sha256": "0" * 64}, "amendment_02"),
    ({"amendment_03_sha256": "0" * 64}, "amendment_03"), ({"amendment_04_sha256": "0" * 64}, "amendment_04"),
    ({"annex_t10_sha256": "0" * 64}, "annex_t10"), ({"annex_g0_sha256": "0" * 64}, "annex_g0"), ({"code_sha256": {}}, "code awr/nowcast/window.py"),
])
def test_the_rules_are_those_sealed_before_day_0(w, change, match):
    w.records(**change)
    w.refused(match)


@pytest.mark.parametrize("change", [{"artifact_spec": "awr.nowcast.other:factory"}, {"artefact_sha256": "b" * 64}])
def test_rules_naming_another_artefact_are_refused_even_with_valid_stamps(w, monkeypatch, change):
    monkeypatch.setattr(window, "_check_rules_artefact", lambda paths, content: None)  # a forged record, stamped
    w.records(**change)
    w.refused("artefact is not the live artefact of the freeze")


@pytest.mark.parametrize("change", [{"artifact_spec": "awr.nowcast.other:factory"}, {"artefact_sha256": "b" * 64}])
def test_seal_rules_refuses_another_artefact_before_writing_anything(w, change):
    shutil.rmtree(w.repo / "window", ignore_errors=True)
    content = {**window.pins(w.paths, w.cfg), "artifact_spec": FROZEN_FACTORY, "artefact_sha256": Taf.sha256,
               "fog_descriptive": False, "providers": dict(script.UNKNOWN_PROVIDERS), **change}
    with pytest.raises(OpeningRefused, match="other than the live artefact"):
        window.seal_rules(w.paths, w.cfg, content, post=w.tsas.post)
    assert not (w.repo / "window").exists()


def test_an_artefact_missing_in_both_the_freeze_and_the_rules_is_refused(w):
    w.records()
    frozen = json.loads(w.paths.frozen.read_bytes())
    frozen.pop("live_artifact")
    w.paths.frozen.write_text(json.dumps(frozen))
    for content in ({"artefact_sha256": opening.sha(w.paths.frozen)},
                    {"artifact_spec": None, "artefact_sha256": opening.sha(w.paths.frozen)}):
        with pytest.raises(OpeningRefused, match="other than the live artefact"):
            window._check_rules_artefact(w.paths, content)


def test_a_day_0_dated_back_to_an_authentic_manifest_is_refused(w):
    # sealed after the first two emissions: day 0 is the third, whatever the record says
    w.records(sealed=at(SLOTS[2], -9), day0=DAY0)
    w.refused(f"day 0 is {live.slot_key(SLOTS[2])}")
    w.records(sealed=at(SLOTS[2], -9), day0=live.slot_key(SLOTS[2]))
    assert window.check_day0(w.paths, w.cfg)[0]["day0"] == live.slot_key(SLOTS[2])
    w.records(day0=live.slot_key(SLOTS[3]))  # nor a later one than the first
    w.refused(f"day 0 is {DAY0}")


def test_a_working_copy_that_lost_a_record_cannot_move_day_0(w):
    (w.repo / name(T0)).unlink()  # the record then names the second emission, the first one left on disk
    w.records(day0=live.slot_key(SLOTS[1]))
    w.refused("day 0 differs")


def test_day_0_is_fixed_once_with_the_manifest_and_its_stamps(w):
    by_hand = opening.read_json(w.paths.day0, "record")
    with pytest.raises(OpeningRefused, match="already fixed"):
        window.fix_day0(w.paths, w.cfg)
    w.paths.day0.unlink()
    assert window.fix_day0(w.paths, w.cfg) == DAY0
    assert opening.read_json(w.paths.day0, "record") == by_hand


@pytest.mark.parametrize(("change", "match"), [
    ({"stamps": {}}, "no verified stamp"),
    ({"stamps": {"one": base64.b64encode(b"not a token").decode()}}, "no verified stamp"),
    ({"manifest": "{}"}, "anchored manifest"),
    ({"manifest_sha256": "0" * 64}, "anchored manifest"),
])
def test_the_anchor_of_day_0_is_verified(w, change, match):
    w.anchor(DAY0, **change)
    w.refused(match)


def test_a_refused_index_of_day_0_leaves_its_emissions_out_and_does_not_stop_the_opening(
        tmp_path, authorities, monkeypatch):
    (tmp_path / "built").mkdir()
    times = build_world(tmp_path / "built", authorities, "main", second_index=True)
    (tmp_path / "w").mkdir()
    w = World(tmp_path / "w", authorities, (tmp_path / "built", times), monkeypatch)
    first = sorted(git(w.bare, "ls-tree", "--name-only", "main", "index/").split())[0]
    lost = git(w.bare, "log", "main", "--diff-filter=A", "--format=%H", "--", first).split()[0]

    def activity(url, headers, params):
        status, head, found = w.activity(url, headers, params)
        return status, head, [r for r in found if r["after"] != lost]

    summary = w.final(http_get=activity)
    assert list(summary["receipts"]["refused_indexes"]) == [Path(first).stem]
    emissions = pd.read_csv(w.paths.out / "emissions.csv", dtype={"slot": str}).set_index("slot")
    assert emissions.loc[DAY0, "status"] == "unsealed"
    assert emissions.loc[live.slot_key(AFTER_INDEX), "status"] != "unsealed"
    assert summary["day0"] == DAY0
    cases = pd.read_parquet(w.paths.work / "cases_202701.parquet")
    assert utc(T0) not in set(cases["t0"]) and utc(AFTER_INDEX) in set(cases["t0"])


def test_the_rules_need_both_stamps_and_must_be_pushed(w):
    (w.repo / window.rules_stamp("two")).unlink()
    w.refused("no verified two stamp")
    w.records(push=False)
    w.refused("not pushed")


def test_another_artefact_is_refused(w):
    w.refused("artefact", artifact=lambda: type("A", (), {"sha256": "b" * 64})())


def test_destination_authorities_and_chains_are_those_of_the_rules(w):
    bound = window.receipts_binding(w.cfg)
    window.check_config(w.paths, w.cfg, bound)
    for changed in (replace(w.cfg, repo="other"), replace(w.cfg, branch="other"),
                    replace(w.cfg, tsas=(w.cfg.tsas[0], replace(w.cfg.tsas[1], name="three")))):
        w.refused("not that of the rules", config=changed)
    one = w.cfg.tsas[0]
    extra = {"version": 2, "ca_file": "tsa/new.pem", "untrusted": "tsa/new.crt", "ca_sha256": "1" * 64,
             "untrusted_sha256": "2" * 64}
    rotated = replace(w.cfg, tsas=(replace(one, extra_chains=(extra,)), w.cfg.tsas[1]))
    with pytest.raises(OpeningRefused, match="without an approved annex"):
        window.check_config(w.paths, rotated, bound)
    annex = w.repo / "annexes/chains/one_v2.json"
    opening.write_json(annex, {"authority": "one", **extra})
    with pytest.raises(OpeningRefused, match="not approved"):
        window.check_config(w.paths, rotated, bound)
    opening.write_json(annex, {"authority": "one", "approved_by": "author", "date": "2027-06-01", **extra})
    window.check_config(w.paths, rotated, bound)
    removed = replace(one, chain_version=2, **{k: extra[k] for k in window.CHAIN_FIELDS})
    with pytest.raises(OpeningRefused, match="initial chain was removed"):
        window.check_config(w.paths, replace(w.cfg, tsas=(removed, w.cfg.tsas[1])), bound)
    w.refused("not pushed")  # an approved annex that is only on disk


def test_two_checkouts_with_one_data_directory_open_once(w):
    def down(*args):
        raise RuntimeError("IEM down")

    with pytest.raises(RuntimeError):
        w.final(fetch=down)
    other = replace(w.paths, results=w.tmp / "second")
    shutil.copytree(w.results, other.results)
    with pytest.raises(OpeningRefused, match="already opened"):
        w.final(paths=other)
    with open(w.paths.work / ".lock", "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        with pytest.raises(OpeningRefused, match="another process"):
            w.final(paths=other, resume="from the other checkout")
    assert not w.fetched


def test_the_real_layout_takes_no_substitute_and_an_order_cannot_be_made(w):
    with pytest.raises(OpeningRefused, match="real clock"):
        script.run_final(window.REAL, w.hooks)
    with pytest.raises(OpeningRefused, match="only by reserve"):
        window.Order(w.paths, {})
    with pytest.raises(OpeningRefused, match="needs the opening order"):
        script.ingest(None, window.calendar(DAY0), w.hooks)
    with pytest.raises(OpeningRefused, match="not the real one"):
        window.check_paths(replace(window.REAL, results=w.results))
    assert not w.fetched


# --------------------------------------------------------------------------- receipts and audit
def test_only_what_a_verified_index_lists_is_evidence_and_k7_comes_from_the_first_stamp(w):
    emissions, report, snapshot = w.receipts()
    rows = emissions.set_index("slot")
    assert len(rows) == 24 and report["missed_slots"] == 1 + (40 - 24)  # the gap and the slots before AFTER_INDEX
    assert rows.loc[DAY0, "leads"] == "123456" and rows.loc[live.slot_key(LATE), "leads"] == "456"
    assert rows.loc[DAY0, "chain_versions"] == "one:v1;two:v1" and rows.loc[DAY0, "k7_authority"] in ("one", "two")
    assert rows.loc[live.slot_key(UNSTAMPED), "stamps"] == 0
    assert not rows.loc[live.slot_key(AFTER_INDEX), "in_verified_index"]
    assert rows.loc[live.slot_key(AFTER_INDEX), "stamps"] == 0  # its stamps are on disk but listed nowhere
    assert not snapshot.has(name(AFTER_INDEX)) and snapshot.has(name(T0))
    assert not report["invalid_stamps"] and not report["refused_indexes"]


def test_what_is_read_is_the_verified_blob_not_the_working_copy(w):
    emissions, _, snapshot = w.receipts()
    sealed = snapshot.read(name(T0))
    (w.repo / name(T0)).write_bytes(b"replaced after the verification")
    assert snapshot.read(name(T0)) == sealed
    again = w.receipts()  # replaced before it: still the blob of the commit
    assert again[2].read(name(T0)) == sealed and again[0].equals(emissions)
    (w.tmp / "snapshot" / name(T0)).write_bytes(b"replaced in the snapshot")
    with pytest.raises(OpeningRefused, match="not the verified blob"):
        again[2].read(name(T0))


def test_inputs_that_no_index_lists_are_not_used_even_with_the_right_hash(w):
    emissions, _, snapshot = w.receipts()
    relative = live._relative("inputs", DAY0)
    without = replace(snapshot, batch={k: v for k, v in snapshot.batch.items() if k != relative})
    assert (snapshot.root / relative).is_file()
    with pytest.raises(OpeningRefused, match="not part of the verified batch"):
        without.read(relative)
    assert "not in the batch" in window.rerun(without, DAY0, shifted(0.0)())
    row = next(window.status(emissions, {"reconstructed": {}}, Taf.sha256).itertuples())
    cases, _ = script._emission(without, row, REGISTER, True)
    assert {c["receipt"] for c in cases} == {"inputs_not_sealed"} and all(np.isnan(c["state"]) for c in cases)


def test_the_audit_compares_the_taf_only_where_the_manifest_declares_it(w):
    _, _, snapshot = w.receipts()
    slot = live.slot_key(SLOTS[1])  # it used the capture of day 0
    relative = live._relative("manifest", slot)

    def sealed_as(change):
        doc = json.loads(snapshot.read(relative))
        assert doc["taf_used"] and any(r["p"].get("TAF") is not None for r in doc["predictions"])
        change(doc)
        data = live._bytes(doc)
        (snapshot.root / relative).write_bytes(data)
        return window.rerun(replace(snapshot, batch=snapshot.batch | {relative: live._sha(data)}), slot, Taf())

    original = (snapshot.root / relative).read_bytes()

    def before_t17(doc):
        del doc["taf_reports"]
        for row in doc["predictions"]:
            row["p"].pop("TAF", None)

    def altered(doc):
        row = next(r for r in doc["predictions"] if r["p"].get("TAF") is not None)
        row["p"]["TAF"] += 0.25

    def series_omitted(doc):
        for row in doc["predictions"]:
            row["p"].pop("TAF", None)

    assert sealed_as(before_t17) is None
    (snapshot.root / relative).write_bytes(original)
    assert sealed_as(altered).startswith("difference")
    (snapshot.root / relative).write_bytes(original)
    assert sealed_as(series_omitted) == "TAF series missing"


def test_a_null_taf_cannot_be_omitted_either(w):
    _, _, snapshot = w.receipts()
    relative = live._relative("manifest", DAY0)  # no capture before it: every TAF is null
    doc = json.loads(snapshot.read(relative))
    row = next(r for r in doc["predictions"] if r["event"] == "v800")
    assert row["p"].pop("TAF", 0) is None
    data = live._bytes(doc)
    (snapshot.root / relative).write_bytes(data)
    changed = replace(snapshot, batch=snapshot.batch | {relative: live._sha(data)})
    assert window.rerun(changed, DAY0, Taf()) == "TAF series missing"


def test_a_broken_chain_is_refused(w):
    (w.repo / name(AFTER_INDEX).replace("manifest", "missed").replace("0520", "0450")).unlink()
    with pytest.raises(OpeningRefused, match="chain is broken"):
        w.receipts()


def test_a_push_without_a_record_leaves_no_evidence(w):
    for answer, match in (((200, {}, []), "no verified index"), ((500, {}, None), "try again")):
        with pytest.raises(OpeningRefused, match=match):
            window.verify_receipts(w.repo, w.cfg, "main", window.calendar(DAY0), w.tmp / "snapshot",
                                   http_get=lambda *a, answer=answer: answer)


def test_the_audit_reconstructs_only_a_difference_above_the_tolerance(w):
    emissions, _, snapshot = w.receipts()
    honest = window.audit(snapshot, emissions, shifted(0.0)())
    assert honest["universe"] == 22 and len(honest["sample"]) == 2 and not honest["reconstructed"]
    assert not window.audit(snapshot, emissions, shifted(5e-7)())["reconstructed"]
    off = window.audit(snapshot, emissions, shifted(2e-6)())
    assert sorted(off["reconstructed"]) == sorted(off["sample"]) and off["not_reproducible"]
    status = window.status(emissions, off, Taf.sha256).set_index("slot")["status"]
    assert status[off["sample"][0]] == "reconstructed" and status[live.slot_key(UNSTAMPED)] == "unsealed"
    other = window.status(emissions, honest, "b" * 64)["status"]
    assert set(other) == {"other_artefact", "unsealed"}


def test_the_audit_refuses_a_tool_that_fails_everywhere(w):
    emissions, _, snapshot = w.receipts()

    class Broken(Taf):
        def predict(self, batch):
            raise RuntimeError("no weights")

    with pytest.raises(OpeningRefused, match="fails on every"):
        window.audit(snapshot, emissions, Broken())


def test_the_raw_daily_value_of_s5_is_the_sealed_logit(w):
    emissions, _, snapshot = w.receipts()
    row = next(window.status(emissions, {"reconstructed": {}}, Taf.sha256).itertuples())
    relative, manifest_rel = (live._relative(kind, row.slot) for kind in ("inputs", "manifest"))
    inputs = json.loads(snapshot.read(relative))
    inputs["daily"] = [[*r[:4], 1.0 if r[3] == "B" else None] for r in inputs["daily"]]
    (snapshot.root / relative).write_bytes(live._bytes(inputs))
    manifest = json.loads(snapshot.read(manifest_rel))
    manifest["hashes"]["inputs"] = nc.file_sha256(snapshot.root / relative)
    (snapshot.root / manifest_rel).write_bytes(live._bytes(manifest))
    hashes = {p: nc.file_sha256(snapshot.root / p) for p in (relative, manifest_rel)}
    cases, absent = script._emission(replace(snapshot, batch={**snapshot.batch, **hashes}),
                                     row._replace(manifest_sha256=hashes[manifest_rel]), REGISTER, True)
    three = [c for c in cases if c["event"] == "wind3h"]
    assert three and all(c["p_raw_B"] == pytest.approx(1 / (1 + np.exp(-1.0))) for c in three)
    assert not any(c["has_raw_A0"] for c in three) and absent["daily"]
    assert all(np.isnan(c["p_raw_B"]) for c in cases if c["event"] != "wind3h")


# --------------------------------------------------------------------------- provider versions and the IEM response
REGISTER = window.provider_register(script.UNKNOWN_PROVIDERS)


def test_provider_versions_follow_the_sealed_daily_run_and_satellite():
    register = window.provider_register({"ifs": "49r1", "gefs": "12", "satellite": "MSG L2"},
                                        [{"provider": "ifs", "from": "2027-05-01T00:00Z", "version": "50r2"}])
    manifest = {"t0": "2027-05-01T09:20:00Z", "sat_missing": ["LEMD"],
                "certificate": {"LEBL": {"daily_run_wind": "2027-04-30T00:00:00Z",
                                         "daily_run_fog": "2027-05-01T00:00:00Z"}, "LEMD": {}}}
    assert window.case_version(register, manifest, "LEBL", "wind", True) == "ifs 49r1; gefs 12; MSG L2"
    assert window.case_version(register, manifest, "LEBL", "fog", True) == "ifs 50r2; gefs 12; MSG L2"
    assert window.case_version(register, manifest, "LEMD", "fog", True) == "no daily; without satellite"
    assert window.case_version(register, manifest, "LEBL", "fog", False).endswith("without satellite")


@pytest.mark.parametrize(("damage", "match"), [
    (lambda t: t.replace("\nLEBL,", "\nLEMD,"), "another station"),
    (lambda t: t.replace("\nLEBL,", "\nLEMD,", 3), "another station"),
    (lambda t: t[:-20], "truncated"),
    (lambda t: t[:t.rindex("LEBL ") - 25] + "\n", "truncated or malformed"),
    (lambda t: t.replace("2027-01-12 06:00", "2026-12-01 06:00"), "outside"),
    (lambda t: "ERROR\n", "header"),
])
def test_an_iem_response_is_checked_before_it_is_written_down(damage, match):
    first, last = window.calendar(DAY0).label_dates()
    whole = iem("LEBL", first, last)
    window.check_iem(whole, "LEBL", script.metar.COLUMNS, first, last)
    with pytest.raises(OpeningRefused, match=match):
        window.check_iem(damage(whole), "LEBL", script.metar.COLUMNS, first, last)


def archive(fetch):
    first, last = window.calendar(DAY0).label_dates()
    return window.iem_archive(fetch, "LEBL", script.metar.COLUMNS, first, last)


def cut(text, lines=1):
    return "\n".join(text.splitlines()[:-lines]) + "\n"  # at the end of a line: every line left is whole


def test_the_months_of_the_window_cover_it_once():
    parts = window.months(date(2027, 1, 11), date(2027, 11, 30))
    assert parts[0] == (date(2027, 1, 11), date(2027, 1, 31)) and parts[-1] == (date(2027, 11, 1), date(2027, 11, 30))
    days = [d for a, b in parts for d in pd.date_range(a, b).date]
    assert days == list(pd.date_range("2027-01-11", "2027-11-30").date)


@pytest.mark.parametrize("which", ["whole", "month", "size cap"])
def test_an_iem_response_cut_at_a_line_end_is_refused(which):
    def fetch(a, b):
        text, long = iem("LEBL", a, b), (b - a).days > 31
        if which == "size cap":  # the same cut every time, of any response over 40 lines
            return "\n".join(text.splitlines()[:41]) + "\n" if long else text
        return cut(text) if (which == "whole") == long and len(text.splitlines()) > 1 else text

    with pytest.raises(OpeningRefused, match="IEM incomplete"):
        archive(fetch)


def test_days_and_airports_without_reports_do_not_stop_the_download():
    whole = archive(lambda a, b: iem("LEBL", a, b))  # reports on two days of 324
    assert len(whole.splitlines()) > 40
    header = whole.splitlines()[0] + "\n"
    assert archive(lambda a, b: header) == header
    assert script._reports(header).empty


def test_a_missing_report_is_a_valid_line_that_never_reaches_the_decoder():
    def fetch(a, b):
        return iem("LEBL", a, b).replace("\n", "\nLEBL,2027-01-12 05:00,M,M,M,M,M\n", 1) if a.month == 1 else (
            iem("LEBL", a, b))

    reports = script._reports(archive(fetch))
    assert len(reports) > 40 and "M" not in set(reports["metar"])


def test_an_airport_without_a_single_report_does_not_block_the_opening(w):
    def silent(icao, first, last):
        text = iem(icao, first, last)
        return text.splitlines()[0] + "\n" if icao == PHASE7_AIRPORTS[0] else text

    w.final(fetch=silent)
    assert opening.read_json(w.paths.opened, "record")["status"] == "completed"


def test_the_response_of_another_airport_is_never_recorded(w):
    def routed(icao, first, last):
        return iem(PHASE7_AIRPORTS[0] if icao == PHASE7_AIRPORTS[1] else icao, first, last)

    with pytest.raises(OpeningRefused, match="another station"):
        w.final(fetch=routed)
    record = opening.read_json(w.paths.opened, "record")
    assert set(record["iem"]) == {PHASE7_AIRPORTS[0]}
    assert not (w.paths.work / f"iem/{PHASE7_AIRPORTS[1]}.csv").exists()


# --------------------------------------------------------------------------- the opening
def asked(w):
    return list(dict.fromkeys(f[0] for f in w.fetched))


def test_one_opening_end_to_end(w):
    opening.write_json(w.repo / "annexes/providers/satellite.json", {
        "provider": "satellite", "version": "FCI L2", "from": "2027-01-12T12:00:00Z", "approved_by": "author",
        "date": "2027-01-12"})
    w.push("annexes/providers/satellite.json")
    (w.repo / "annexes/providers/satellite.json").unlink()  # in the remote commit, not in this checkout
    opening.write_json(w.repo / "annexes/providers/local.json", {  # and one that was never pushed
        "provider": "satellite", "version": "local", "from": "2027-01-12T00:00:00Z", "approved_by": "author",
        "date": "2027-01-12"})
    summary = w.final()
    assert asked(w) == list(PHASE7_AIRPORTS)
    assert {f[1:] for f in w.fetched if f[0] == "LEBL"} == {("2027-01-11", "2027-11-30"), *(
        (str(a), str(b)) for a, b in window.months(date(2027, 1, 11), date(2027, 11, 30)))}
    record = opening.read_json(w.paths.opened, "record")
    assert record["status"] == "completed" and set(record["iem"]) == set(PHASE7_AIRPORTS)
    assert summary["emissions"] == {"sealed": 22, "unsealed": 2} and not summary["not_reproducible"]
    assert summary["usable_blocks"] == 0 and not summary["enough_usable_blocks"]
    out = w.paths.out
    contrasts = pd.read_csv(out / "contrasts.csv").set_index("contrast_id")
    assert contrasts.loc["H1", "verdict"] == "n/r" and contrasts.loc["H1", "p"] == 1  # one day: below 3.2
    assert contrasts.loc["H1", "n_cases"] > 0 and contrasts.loc["TAF.wind", "n_cases"] > 0
    exclusions = pd.read_csv(out / "exclusions.csv")
    late = exclusions[exclusions["reason"] == "not_confirmatory"]
    assert set(late["lead"]) == {1, 2, 3}
    cases = pd.read_parquet(w.paths.work / "cases_202701.parquet")
    assert utc(UNSTAMPED) not in set(cases["t0"]) and utc(AFTER_INDEX) not in set(cases["t0"])
    assert cases["has_TAF"].any() and set(cases.loc[cases["event"] == "wind3h", "lead"]) == {3, 4, 5, 6}
    assert cases["state"].notna().all()
    labels = pd.read_parquet(w.paths.work / "labels_202701.parquet")
    wind = cases["event"] == "wind"
    # label of (t_k - 1 h, t_k] in the synthetic IEM: the gusty direction comes every third report
    assert set(labels.loc[wind & (labels["reason"] == ""), "o"]) <= {0.0, 1.0} and labels.loc[wind, "o"].max() == 1
    assert (out / "blocks.csv").is_file() and (out / "summary.json").is_file()
    coverage = pd.read_csv(out / "coverage.csv")
    h1 = coverage[(coverage["contrast_id"] == "H1") & (coverage["scope"] == "all")]
    assert set(h1["version"]) == {"no daily; MSG L2", "no daily; FCI L2"}  # the window crosses a change
    assert set(h1["event"]) == {"wind"} and set(h1["artefact"]) == {Taf.sha256} and set(h1["lead"]) == set(range(1, 7))
    assert (out / "window_opened.json").is_file()
    before = len(w.fetched)
    with pytest.raises(OpeningRefused, match="already opened"):
        w.final()
    with pytest.raises(OpeningRefused, match="nothing to resume"):
        w.final(resume="again")
    assert len(w.fetched) == before


def test_an_interrupted_download_is_resumed_without_asking_twice(w):
    def flaky(icao, first, last):
        if icao == PHASE7_AIRPORTS[3]:
            raise RuntimeError("IEM down")
        return w.fetch(icao, first, last)

    with pytest.raises(RuntimeError, match="IEM down"):
        w.final(fetch=flaky)
    sealed = opening.read_json(w.paths.opened, "record")
    assert sealed["status"] == "cases_sealed"
    with pytest.raises(OpeningRefused, match="already opened"):
        w.final()
    with pytest.raises(OpeningRefused, match="needs a reason"):
        w.final(resume=" ")
    w.final(resume="IEM was down", artifact=lambda: pytest.fail("the audit is not run again"))
    assert asked(w) == list(PHASE7_AIRPORTS) and len(w.fetched) == 12 * len(PHASE7_AIRPORTS)
    assert opening.read_json(w.paths.opened, "record")["cases"] == sealed["cases"]


def test_a_changed_authorisation_or_changed_cases_stop_the_resume(w):
    def down(*args):
        raise RuntimeError("IEM down")

    with pytest.raises(RuntimeError):
        w.final(fetch=down)
    w.authorise(date="2027-12-02")
    with pytest.raises(OpeningRefused, match="differ from those of the reservation"):
        w.final(resume="x")
    w.authorise()
    path = next(w.paths.work.glob("cases_*.parquet"))
    frame = pd.read_parquet(path)
    frame["p_N"] = 0.5
    frame.to_parquet(path, index=False)
    with pytest.raises(OpeningRefused, match="sealed cases"):
        w.final(resume="x")
    assert not w.fetched


# --------------------------------------------------------------------------- TEMPO sensitivities of the TAF
SENSITIVITIES = ["TAF.wind.tempo_0.3", "TAF.wind.tempo_0.7", "TAF.fog.tempo_0.3", "TAF.fog.tempo_0.7"]


def test_the_opening_writes_the_tempo_sensitivities_apart_from_the_contrasts(w):
    w.final()
    out = w.paths.out
    table = pd.read_csv(out / "taf_sensitivity.csv").set_index("contrast_id")
    contrasts = pd.read_csv(out / "contrasts.csv").set_index("contrast_id")
    assert sorted(table.index) == sorted(SENSITIVITIES) and not set(SENSITIVITIES) & set(contrasts.index)
    assert set(table["family"]) == {"descriptive"} and not [c for c in table.columns if c == "rejected" or
                                                            c.startswith("p_") or c == "p"]
    for cid, row in table.iterrows():
        main = contrasts.loc[cid.split(".tempo_")[0]]
        assert (row["n_cases"], row["n_without_text"]) == (main["n_cases"], 0) and row["verdict"] == main["verdict"]
    assert "taf_sensitivity.csv" in opening.read_json(w.paths.opened, "record")["outputs"]


def test_the_sensitivities_read_the_same_cases_and_change_no_main_number(whole, tmp_path):
    _, table = scored(whole, tmp_path / "a")
    found = pd.read_csv(tmp_path / "a/taf_sensitivity.csv").set_index("contrast_id")
    cases = pd.read_parquet(whole / "cases_all.parquet")
    labels = pd.read_parquet(whole / "labels_all.parquet")
    wind = cases["hazard"] == "wind"
    o = labels.loc[wind, "o"]
    for tempo, p in ((0.3, 0.15), (0.7, 0.35)):
        row = found.loc[f"TAF.wind.tempo_{tempo}"]
        expected = ((cases.loc[wind, "p_N"] - o) ** 2 - (p - o) ** 2).mean()
        assert row["estimate"] == pytest.approx(expected) and row["verdict"] == "descriptive"
        assert row["ci_lo"] < row["estimate"] < row["ci_hi"] and row["n_cases"] == table.loc["TAF.wind", "n_cases"]
    other = tmp_path / "other"
    other.mkdir()
    cases.assign(p_TAF_tempo03=np.nan, p_TAF_tempo07=0.9).to_parquet(other / "cases_all.parquet")
    labels.to_parquet(other / "labels_all.parquet")
    scored(other, tmp_path / "b")
    assert (tmp_path / "a/contrasts.csv").read_bytes() == (tmp_path / "b/contrasts.csv").read_bytes()
    assert (tmp_path / "a/summary.json").read_bytes() == (tmp_path / "b/summary.json").read_bytes()
    without = pd.read_csv(tmp_path / "b/taf_sensitivity.csv").set_index("contrast_id").loc["TAF.wind.tempo_0.3"]
    assert (without["n_cases"], without["n_without_text"], without["verdict"]) == (0, wind.sum(), "n/r")


def test_a_sensitivity_is_published_only_on_exactly_the_cases_of_the_main_contrast(whole, tmp_path):
    cases = pd.read_parquet(whole / "cases_all.parquet")
    cases.loc[cases.index[cases["hazard"] == "wind"][0], "p_TAF_tempo03"] = np.nan
    folder = tmp_path / "cases"
    folder.mkdir()
    cases.to_parquet(folder / "cases_all.parquet")
    shutil.copy(whole / "labels_all.parquet", folder)
    _, table = scored(folder, tmp_path / "out")
    found = pd.read_csv(tmp_path / "out/taf_sensitivity.csv").set_index("contrast_id")
    short, full = found.loc["TAF.wind.tempo_0.3"], found.loc["TAF.wind.tempo_0.7"]
    assert (short["verdict"], short["n_without_text"]) == ("n/r", 1)
    assert short["n_cases"] == table.loc["TAF.wind", "n_cases"] - 1
    assert short[["estimate", "ci_lo", "ci_hi", "brier_model", "brier_comparator"]].isna().all()
    assert full["verdict"] == "descriptive" and np.isfinite(full["estimate"]) and full["n_without_text"] == 0


def test_the_sensitivities_are_read_from_the_sealed_text_only(w):
    emissions, _, snapshot = w.receipts()
    slot = live.slot_key(SLOTS[1])
    relative = live._relative("manifest", slot)
    row = next(r for r in window.status(emissions, {"reconstructed": {}}, Taf.sha256).itertuples()
               if r.slot == slot)
    previous = live._relative("inputs", DAY0)
    text = json.dumps([{"icaoId": icao, "issueTime": "2027-01-12T08:00:00Z",
                        "rawTAF": f"TAF {icao} 120800Z 1209/1315 00000KT 9999 TEMPO 1209/1315 0300"}
                       for icao in PHASE7_AIRPORTS])
    keys = {"wind": [], "fog": [[icao, 1] for icao in PHASE7_AIRPORTS]}
    texts = {icao: r["sha256"] for icao, r in taf.probabilities(text, keys, T0)[1].items()}

    def read(*, body_sha=None, text_sha=None, earlier_format=False):
        """The emission of ``slot`` as if the sealed capture were ``text``, with the sealed hashes given."""
        inputs = json.loads(snapshot.read(previous))
        inputs["taf_capture"]["body"] = text
        manifest = json.loads(snapshot.read(relative))
        manifest["hashes"]["taf"] = body_sha or live._sha(text.encode())
        for icao, record in manifest["taf_reports"].items():
            record["sha256"] = (text_sha or {}).get(icao, texts[icao])
        if earlier_format:
            del manifest["taf_reports"]
        batch, kept = dict(snapshot.batch), {}
        for path, doc in ((previous, inputs), (relative, manifest)):
            kept[path] = (snapshot.root / path).read_bytes()
            data = live._bytes(doc)
            (snapshot.root / path).write_bytes(data)
            batch[path] = live._sha(data)
        cases, _ = script._emission(replace(snapshot, batch=batch), row._replace(manifest_sha256=batch[relative]),
                                    REGISTER, True)
        for path, data in kept.items():
            (snapshot.root / path).write_bytes(data)
        fog = pd.DataFrame(cases)
        return fog[(fog["event"] == "v800") & (fog["lead"] == 1)].set_index("icao")

    good = read()
    assert set(good["p_TAF_tempo03"]) == {0.3} and set(good["p_TAF_tempo07"]) == {0.7}
    assert set(good["p_TAF"]) == {0.4}  # the sealed value of the manifest, untouched
    one = read(text_sha={"LEBL": "0" * 64})
    assert np.isnan(one.loc["LEBL", ["p_TAF_tempo03", "p_TAF_tempo07"]].astype(float)).all()
    assert one.loc["LEBL", "p_TAF"] == 0.4 and one.loc["LEMD", "p_TAF_tempo03"] == 0.3
    none = read(body_sha="0" * 64)
    assert none["p_TAF_tempo03"].isna().all() and none["p_TAF_tempo07"].isna().all()
    earlier = read(earlier_format=True)  # sealed before T17: no per-airport record, and nothing aborts
    assert earlier["p_TAF_tempo03"].isna().all() and earlier["p_TAF_tempo07"].isna().all()


# --------------------------------------------------------------------------- contrasts over a whole window
def synthetic_cases(folder: Path) -> None:
    """46 weeks, three airports: N knows more than every comparator."""
    rng = np.random.default_rng(1)
    rows = []
    for number, day in enumerate(pd.date_range("2027-01-12", periods=322, freq="D", tz="UTC")):
        for at_site, icao in enumerate(("LEBL", "LEMD", "GCXO")):
            event_day = (number // 7 + at_site) % 2 == 0 and rng.random() < 0.6  # whole weeks without any event
            for hazard, event in (("wind", "wind"), ("fog", "v800")):
                for t0 in (day + pd.Timedelta(hours=h, minutes=20) for h in (2, 8, 14)):
                    for lead in (1, 3):
                        o = float(event_day and rng.random() < 0.5)
                        rows.append({"hazard": hazard, "icao": icao, "event": event, "t0": t0, "lead": lead,
                                     "valid": t0 + pd.Timedelta(hours=lead), "state": 0.0, "night": t0.hour < 6,
                                     "receipt": "", "o": o})
    frame = pd.DataFrame(rows)
    for series in script.SERIES:
        frame[f"p_{series}"] = 0.25
        frame[f"has_{series}"] = True
    frame["version"] = "no daily; MSG L2"
    frame["p_N"] = 0.05 + 0.8 * frame["o"]
    folder.mkdir()
    frame["p_TAF_tempo03"], frame["p_TAF_tempo07"] = 0.15, 0.35
    columns = [*script.CASE_COLUMNS, *(f"p_{s}" for s in (*script.SERIES, *script.TAF_SENSITIVITY.values()))]
    frame[columns].to_parquet(folder / "cases_all.parquet")
    frame.assign(reason="")[["o", "reason"]].to_parquet(folder / "labels_all.parquet")


@pytest.fixture(scope="module")
def whole(tmp_path_factory):
    folder = tmp_path_factory.mktemp("whole") / "cases"
    synthetic_cases(folder)
    return folder


def scored(folder, out, *, usable=46, not_reproducible=False, fog_descriptive=False):
    cal = window.calendar(DAY0)
    counts = script.blind(folder, ["all"], script.REHEARSAL_CHOICES, cal, out)
    summary = script.score(folder, ["all"], counts, script.REHEARSAL_CHOICES, cal, out, {},
                           usable=usable, not_reproducible=not_reproducible, fog_descriptive=fog_descriptive, n_boot=500)
    return summary, pd.read_csv(out / "contrasts.csv").set_index("contrast_id")


def test_a_reportable_window_reads_its_families(whole, tmp_path):
    summary, table = scored(whole, tmp_path)
    assert list(table.loc[["H1", "H2", "TAF.wind", "TAF.fog"], "verdict"]) == ["demostrado"] * 4
    assert table.loc["S11.wind", "verdict"] == "descriptive" and np.isnan(table.loc["S11.wind", "p_adj"])
    assert summary["success"]["wind"]["reading"] == "success"


def test_under_30_usable_blocks_every_table_is_descriptive(whole, tmp_path):
    summary, table = scored(whole, tmp_path / "a", usable=29)
    assert table.loc["H1", "verdict"] == "descriptive" and not table["rejected"].any()
    assert np.isfinite(table.loc["H1", "estimate"]) and summary["success"]["wind"]["reading"] == "descriptive"
    _, table = scored(whole, tmp_path / "b", usable=30)
    assert table.loc["H1", "verdict"] == "demostrado"


def test_a_window_that_is_not_reproducible_becomes_descriptive(whole, tmp_path):
    summary, table = scored(whole, tmp_path, not_reproducible=True)
    assert not table["rejected"].any() and table.loc["H1", "verdict"] == "descriptive"
    assert np.isfinite(table.loc["H1", "estimate"])
    assert {v["reading"] for v in summary["success"].values()} == {"descriptive"}


def test_fog_declared_descriptive_before_day_0_is_never_shown(whole, tmp_path):
    summary, table = scored(whole, tmp_path, fog_descriptive=True)
    assert table.loc["H2", "verdict"] == "descriptive" and not table.loc[table["hazard"] == "fog", "rejected"].any()
    assert table.loc["H1", "verdict"] == "demostrado" and summary["success"]["fog"]["reading"] == "descriptive"


# --------------------------------------------------------------------------- the rehearsal
def test_the_rehearsal_verifies_and_audits_with_synthetic_labels_only(tmp_path, authorities, monkeypatch):
    (tmp_path / "built").mkdir()
    times = build_world(tmp_path / "built", authorities, "ensayo/x")
    data = tmp_path / "data"
    root = data / "phase8/ensayo/x"
    shutil.copytree(tmp_path / "built/repo", root / "receipts_repo")
    opening.write_json(root / "attempt.json", {
        "branch": "ensayo/x", "started_at": "2027-01-12T00:00:00Z", "artifact_spec": "unused:factory",
        "artefact": Taf.sha256, "config_path": "unused"})
    monkeypatch.setattr(nc, "timestamp_time", lambda response, openssl="openssl": times[response])
    bare = tmp_path / "built/remote.git"

    def activity(url, headers, params):
        return 200, {}, [{"after": c, "activity_type": "push"} for c in git(bare, "rev-list", "--all").split()]

    hooks = script.Hooks(fetch=lambda *a: pytest.fail("the rehearsal reads no report"), http_get=activity,
                         artifact=shifted(0.0), config=config(authorities, test_remote=str(bare)), n_boot=200)
    summary = script.run_rehearsal("x", data, hooks)
    assert summary["emissions"] == {"sealed": 22, "unsealed": 2} and not summary["audit"]["reconstructed"]
    assert "synthetic" in summary["note"] and (root / "opening/contrasts.csv").is_file()
    assert not (data / "phase8/receipts_repo").exists()


def test_a_document_that_is_not_the_one_of_the_freeze_is_listed(tmp_path):
    names = window.opening.AMENDMENTS
    for name in names:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_bytes(name.encode())
    paths = type("P", (), {"repo": tmp_path})()
    frozen = {"amendments_sha256": {name: window.opening.sha(tmp_path / name) for name in names}}
    assert window._documents_off_the_freeze(paths, frozen) == []
    (tmp_path / names[2]).write_bytes(b"one byte more")
    assert window._documents_off_the_freeze(paths, frozen) == [f"document {names[2]} is not the one of the freeze"]
    assert window._documents_off_the_freeze(paths, {"amendments_sha256": {}})


def test_rules_are_not_written_over_a_document_that_changed_after_the_freeze(w):
    window.pins(w.paths, w.cfg)
    third = w.code / "docs/nowcast_protocol_amendment_03.md"
    third.write_bytes(third.read_bytes() + b"x")
    with pytest.raises(window.OpeningRefused, match="not the one of the freeze"):
        window.pins(w.paths, w.cfg)

"""The prospective opening (T18, gate G6) on synthetic data: emissions of the real live pipeline stamped by two local
TSAs, indexed and pushed to a local bare repository; labels from a synthetic IEM; nothing leaves the machine."""
import importlib.util
import json
import shutil
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from test_nowcast_live import T0, Artifact, Clock, Satellite, Sources, at, emitter
from test_nowcast_receipts import Env, _authority, config, git

from awr.custody import PHASE7_AIRPORTS
from awr.nowcast import live, opening, window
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
    """The fake artefact plus a TAF series, and an optional shift of N for the audit."""

    shift = 0.0

    def predict(self, batch):
        out = super().predict(batch)
        three = out[(out["event"] == "wind") & out["series"].isin(["N", "N_noL2", "C", "P"])].assign(event="wind3h")
        out = pd.concat([out, three], ignore_index=True)
        taf = out[(out["series"] == "P") & out["event"].isin(["wind", "v800"])].assign(series="TAF")
        taf["p"] = 0.2 if batch.taf else 0.1
        out.loc[out["series"] == "N", "p"] = (out.loc[out["series"] == "N", "p"] * 0.9 + self.shift)
        return pd.concat([out, taf], ignore_index=True)


def shifted(by):
    artifact = Taf()
    artifact.shift = by
    return lambda: artifact


def name(t0):
    return f"manifest/{t0:%Y%m%d}/{t0:%H%M}.json"


def build_world(root: Path, authorities: Path, branch: str) -> dict:
    with pytest.MonkeyPatch.context() as patch:
        env = Env(root, authorities, patch, branch=branch)
        env.emitter, _ = emitter(root, env.clock, artifact=Taf(), sources=Sources(
            env.clock, satellite=Satellite(), taf=lambda now: f"TAF {now:%H%M}".encode()))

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
    lines = ["station,valid,drct,sknt,gust,vsby,metar"]
    for t in pd.date_range("2027-01-12 06:00", "2027-01-13 12:00", freq="30min"):
        step = int(t.timestamp() // 1800)
        raw = (f"{icao} {t:%d%H%M}Z {('27003KT', '34028G35KT', '09012KT')[step % 3]} "
               f"{('9999 FEW012', '0500 FG VV002')[step % 5 == 0]} 12/07 Q1015")
        lines.append(f"{icao},{t:%Y-%m-%d %H:%M},270,3,M,6.21,{raw}")
    return "\n".join(lines) + "\n"


class World:
    def __init__(self, tmp_path, authorities, template, monkeypatch):
        source, times = template
        self.data = tmp_path / "data"
        self.results = tmp_path / "results"
        self.results.mkdir()
        self.repo = self.data / "phase8/receipts_repo"
        shutil.copytree(source / "repo", self.repo)
        self.bare = tmp_path / "remote.git"
        shutil.copytree(source / "remote.git", self.bare)
        git(self.repo, "remote", "set-url", "origin", str(self.bare))
        monkeypatch.setattr(nc, "timestamp_time", lambda response, openssl="openssl": times[response])
        self.cfg = config(authorities, test_remote=str(self.bare))
        self.paths = window.Paths(self.results, ROOT, self.data, tmp_path / "unused.json")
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

    def records(self, **changes):
        self.write("frozen_choices.json", script.REHEARSAL_CHOICES)
        self.write("window_day0.json", {
            "schema": window.SCHEMA, "day0": DAY0, "frozen_sha256": opening.sha(self.paths.frozen),
            "artifact_spec": "awr.nowcast.provisional:factory", "artefact_sha256": Artifact.sha256,
            "fog_descriptive": False, **window.pins(ROOT), **changes})
        self.authorise()

    def authorise(self, **changes):
        self.write("g6_authorization.json", {"gate": "G6", "authorized": True, "authorized_by": "author",
                                             "date": "2027-12-01", "day0_sha256": opening.sha(self.paths.day0),
                                             **changes})

    def final(self, resume=None, **hooks):
        return script.run_final(self.paths, replace(self.hooks, **hooks), resume)

    def receipts(self):
        return window.verify_receipts(self.repo, self.cfg, "main", window.calendar(DAY0), http_get=self.activity)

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


@pytest.mark.parametrize("change", [{"authorized": False}, {"authorized_by": " "}, {"date": ""}, {"gate": "G4"},
                                    {"day0_sha256": "0" * 64}])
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
    ({"amendment_02_sha256": "0" * 64}, "amendment_02"), ({"code_sha256": {}}, "code awr/nowcast/window.py"),
])
def test_the_rules_are_those_pinned_before_day_0(w, change, match):
    w.records(**change)
    w.refused(match)


def test_another_artefact_or_a_day_0_that_did_not_emit_is_refused(w):
    w.refused("artefact", artifact=lambda: type("A", (), {"sha256": "b" * 64})())
    w.records(day0=live.slot_key(MISSED))
    w.refused("day 0")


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
    emissions, report = w.receipts()
    rows = emissions.set_index("slot")
    assert len(rows) == 24 and report["missed_slots"] == 1 + (40 - 24)  # the gap and the slots before AFTER_INDEX
    assert rows.loc[DAY0, "leads"] == "123456" and rows.loc[live.slot_key(LATE), "leads"] == "456"
    assert rows.loc[live.slot_key(UNSTAMPED), "stamps"] == 0
    assert not rows.loc[live.slot_key(AFTER_INDEX), "in_verified_index"]
    assert rows.loc[live.slot_key(AFTER_INDEX), "stamps"] == 0  # its stamps are on disk but listed nowhere
    assert not report["invalid_stamps"] and not report["refused_indexes"]


def test_a_working_copy_that_differs_from_the_batch_is_refused(w):
    path = w.repo / name(SLOTS[2])
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(OpeningRefused, match="differs from the sealed batch"):
        w.receipts()


def test_a_broken_chain_is_refused(w):
    (w.repo / name(AFTER_INDEX).replace("manifest", "missed").replace("0520", "0450")).unlink()
    with pytest.raises(OpeningRefused, match="chain is broken"):
        w.receipts()


def test_a_push_without_a_record_leaves_no_evidence(w):
    with pytest.raises(OpeningRefused, match="no verified index"):
        window.verify_receipts(w.repo, w.cfg, "main", window.calendar(DAY0), http_get=lambda *a: (200, {}, []))
    with pytest.raises(OpeningRefused, match="try again"):
        window.verify_receipts(w.repo, w.cfg, "main", window.calendar(DAY0), http_get=lambda *a: (500, {}, None))


def test_the_audit_reconstructs_only_a_difference_above_the_tolerance(w):
    emissions, _ = w.receipts()
    honest = window.audit(w.repo, emissions, shifted(0.0)())
    assert honest["universe"] == 22 and len(honest["sample"]) == 2 and not honest["reconstructed"]
    assert not window.audit(w.repo, emissions, shifted(5e-7)())["reconstructed"]
    off = window.audit(w.repo, emissions, shifted(2e-6)())
    assert sorted(off["reconstructed"]) == sorted(off["sample"]) and off["not_reproducible"]
    status = window.status(emissions, off, Artifact.sha256).set_index("slot")["status"]
    assert status[off["sample"][0]] == "reconstructed" and status[live.slot_key(UNSTAMPED)] == "unsealed"
    other = window.status(emissions, honest, "b" * 64)["status"]
    assert set(other) == {"other_artefact", "unsealed"}


def test_the_audit_refuses_a_tool_that_fails_everywhere_and_marks_altered_inputs(w):
    emissions, _ = w.receipts()

    class Broken(Taf):
        def predict(self, batch):
            raise RuntimeError("no weights")

    with pytest.raises(OpeningRefused, match="fails on every"):
        window.audit(w.repo, emissions, Broken())
    slot = window.audit(w.repo, emissions, shifted(0.0)())["sample"][0]
    path = w.repo / live._relative("inputs", slot)
    path.write_bytes(path.read_bytes() + b" ")
    assert "inputs" in window.audit(w.repo, emissions, shifted(0.0)())["reconstructed"][slot]


def test_the_raw_daily_value_of_s5_is_the_sealed_logit(w):
    emissions, _ = w.receipts()
    row = next(window.status(emissions, {"reconstructed": {}}, Artifact.sha256).itertuples())
    path, manifest_path = (w.repo / live._relative(kind, row.slot) for kind in ("inputs", "manifest"))
    inputs = json.loads(path.read_bytes())
    inputs["daily"] = [[*r[:4], 1.0 if r[3] == "B" else None] for r in inputs["daily"]]
    path.write_bytes(live._bytes(inputs))
    manifest = json.loads(manifest_path.read_bytes())
    manifest["hashes"]["inputs"] = nc.file_sha256(path)
    manifest_path.write_bytes(live._bytes(manifest))
    cases, absent = script._emission(w.repo, row._replace(manifest_sha256=nc.file_sha256(manifest_path)))
    three = [c for c in cases if c["event"] == "wind3h"]
    assert three and all(c["p_raw_B"] == pytest.approx(1 / (1 + np.exp(-1.0))) for c in three)
    assert not any(c["has_raw_A0"] for c in three) and absent["daily"]
    assert all(np.isnan(c["p_raw_B"]) for c in cases if c["event"] != "wind3h")


# --------------------------------------------------------------------------- the opening
def test_one_opening_end_to_end(w):
    summary = w.final()
    assert [f[0] for f in w.fetched] == list(PHASE7_AIRPORTS)
    assert {f[1:] for f in w.fetched} == {("2027-01-11", "2027-11-30")}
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
    assert [f[0] for f in w.fetched] == list(PHASE7_AIRPORTS)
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
    frame["p_N"] = 0.05 + 0.8 * frame["o"]
    folder.mkdir()
    frame[[*script.CASE_COLUMNS, *(f"p_{s}" for s in script.SERIES)]].to_parquet(folder / "cases_all.parquet")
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
        "artefact": Artifact.sha256, "config_path": "unused"})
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

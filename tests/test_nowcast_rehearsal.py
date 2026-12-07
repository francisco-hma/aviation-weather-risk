"""Rehearsal, real sources (with fake network) and the two entry scripts (T12b)."""
import importlib.util
import json
import plistlib
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from test_nowcast_live import PHASE7_AIRPORTS, SITES, T0, Clock, Sources, at, metar_rows
from test_nowcast_receipts import Env, config, git, no_activity
from test_nowcast_receipts import authorities as authorities  # fixture

from awr.nowcast import features as ft
from awr.nowcast import live, provisional
from awr.nowcast import live_sources as ls
from awr.nowcast import receipts_nc as nc
from awr.nowcast import rehearsal as rh
from awr.nowcast import sat_extract as se
from awr.nowcast.asof import AsofReader, SlotCalendar
from awr.nowcast.sat_latency import iso
from awr.nowcast.sat_store import Item
from awr.nowcast.tramo import utc

ROOT = Path(__file__).resolve().parent.parent
HALF = pd.Timedelta(minutes=30)


def script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --------------------------------------------------------------------------- the 24 hours
def a_day(env, *, start=T0, slots=48, skip=(), drill="2350"):
    """48 emissions with their stamps, the seal runs around midnight and one run log line each."""
    (env.repo / ".drill.json").write_text(json.dumps({"defer": [drill]}))
    live_root = env.tmp / "live"
    live_root.mkdir(exist_ok=True)
    # the only runs of the seal job that change anything here: the index at 00:35 and the late stamp at 00:45
    jobs = [start.floor("D") + pd.Timedelta(days=d, minutes=m) for d in (1, 2) for m in (35, 45)]

    def seal_job(until):
        while jobs and jobs[0] < until:
            when = jobs.pop(0)
            env.retry(when)
            env.seal(when)

    for i in range(slots):
        t0 = start + i * HALF
        if i in skip:
            continue
        seal_job(at(t0))
        env.after(env.emit(t0))
        with open(live_root / "runs.jsonl", "a") as handle:
            handle.write(json.dumps({"slot": live.slot_key(t0), "status": "emitted", "seconds": 20.0 + i,
                                     "rss_mb": 250.0, "swap_used_gb": 1.0 + i / 100, "free_disk_gb": 40.0}) + "\n")
    seal_job(start + pd.Timedelta(days=2, hours=1))
    slots_ = [live.slot_key(start + i * HALF) for i in range(48)]
    (live_root / "parity.json").write_text(json.dumps({"slots": slots_, "share": 0.0}))
    return live_root


def test_a_clean_day_passes_every_criterion(tmp_path, authorities, monkeypatch):
    env = Env(tmp_path, authorities, monkeypatch, "ensayo/x")
    live_root = a_day(env)
    result = rh.check(env.repo, live_root, env.cfg)
    assert result["passed"], result
    assert result["first"] == "20270112T0920" and result["last"] == "20270113T0850"
    assert result["criteria"]["late_stamp_after_index_still_confirmatory"]["slots"] == ["20270112T2350"]
    assert result["criteria"]["p95_seconds"]["value"] == 20.0 + 45
    assert result["emissions_stamped_by_tsa"] == {"one": 48, "two": 48}
    # each limit fails on its own
    rows = [json.loads(line) for line in (live_root / "runs.jsonl").read_text().splitlines()]
    for field, value, name in (("seconds", 181.0, "p95_seconds"), ("rss_mb", 401.0, "rss_mb"),
                               ("swap_used_gb", 2.6, "swap_growth_gb"), ("free_disk_gb", 1.9, "free_disk_gb")):
        changed = [r | {field: value} if i >= 40 else r for i, r in enumerate(rows)]
        (live_root / "runs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in changed))
        assert not rh.check(env.repo, live_root, env.cfg)["criteria"][name]["ok"], name
    (live_root / "parity.json").write_text(json.dumps({"slots": ["20270101T0020"], "share": 0.0}))
    assert rh.check(env.repo, live_root, env.cfg)["criteria"]["parity"] == {"ok": False, "share": None,
                                                                          "pending": True}


def test_one_tsa_down_all_day_fails_only_the_two_tsa_criterion(tmp_path, authorities, monkeypatch):
    env = Env(tmp_path, authorities, monkeypatch, "ensayo/x")
    env.tsas.down = {"one"}
    result = rh.check(env.repo, a_day(env), env.cfg)
    assert [n for n, c in result["criteria"].items() if not c["ok"]] == ["index_stamped_by_both_tsas"]
    assert result["emissions_stamped_by_tsa"] == {"one": 0, "two": 48}


def test_a_lost_emission_fails_and_the_stretch_starts_again(tmp_path, authorities, monkeypatch):
    env = Env(tmp_path, authorities, monkeypatch, "ensayo/x")
    live_root = a_day(env, slots=60, skip=(5,))
    judged = rh.check(env.repo, live_root, env.cfg, start="20270112T0920")
    assert judged["criteria"]["no_lost_emission"] == {"ok": False, "missed": ["20270112T1150"]}
    assert rh.window(env.repo)[-1] == "20270113T1450"  # the latest 48 consecutive emitted ones
    assert rh.window(env.repo)[0] == "20270112T1520"


def test_a_pending_stamp_or_a_late_one_is_not_clean(tmp_path, authorities, monkeypatch):
    env = Env(tmp_path, authorities, monkeypatch, "ensayo/x")
    env.after(env.emit(T0))
    env.tsas.down = {"one", "two"}
    env.after(env.emit(T0 + HALF))
    env.tsas.down = set()
    env.retry(T0 + HALF + pd.Timedelta(minutes=10))
    criteria = rh.check(env.repo, tmp_path / "live", env.cfg, start="20270112T0920")["criteria"]
    assert criteria["stamped_before_t0"]["late"] == ["20270112T0950"]
    assert criteria["all_in_a_verified_index"]["pending"] == ["20270112T0920", "20270112T0950"]
    assert not criteria["late_stamp_after_index_still_confirmatory"]["ok"]


# --------------------------------------------------------------------------- working copy and launchd
def test_the_rehearsal_copy_is_its_own_on_an_ensayo_branch(tmp_path, authorities):
    cfg = config(authorities)
    certs = tmp_path / "certs"
    (certs / "tsa").mkdir(parents=True)
    for name in ("one", "two"):
        for suffix in ("pem", "crt"):
            (certs / f"tsa/{name}.{suffix}").write_bytes((authorities / name / "tsa.crt").read_bytes())
    for branch in ("main", "ensayos"):
        with pytest.raises(nc.ReceiptsError, match="ensayo/"):
            rh.init_repo(tmp_path / "a", cfg, url="x", branch=branch, certs=certs)
    repo = rh.init_repo(tmp_path / "a", cfg, url=str(tmp_path / "bare"), branch="ensayo/1", certs=certs)
    assert nc.branch_of(repo) == "ensayo/1"
    assert git(repo, "remote", "get-url", "origin").strip() == str(tmp_path / "bare")
    assert json.loads((repo / ".drill.json").read_text()) == {"defer": ["2350"]}
    cfg.tsas[0].chain(repo)
    with pytest.raises(nc.ReceiptsError, match="not empty"):
        rh.init_repo(repo, cfg, url="x", branch="ensayo/2", certs=certs)


def test_the_rendered_launchd_files(tmp_path):
    module = script("phase8_rehearsal")
    module.main(["render", "--name", "n", "--out", str(tmp_path / "out"), "--data-dir", str(tmp_path / "data")])
    emit = plistlib.loads((tmp_path / "out/com.francisco.awr-nowcast.plist").read_bytes())
    seal = plistlib.loads((tmp_path / "out/com.francisco.awr-nowcast-seal.plist").read_bytes())
    assert [i["Minute"] for i in emit["StartCalendarInterval"]] == [12, 42] and emit["RunAtLoad"]
    assert [i["Minute"] for i in seal["StartCalendarInterval"]] == [5, 15, 25, 35, 45, 55]
    for plist in (emit, seal):
        args = plist["ProgramArguments"]
        assert Path(args[1]).is_file()
        assert args[args.index("--repo-root") + 1] == str(tmp_path / "data/phase8/ensayo/n/receipts_repo")
    args = emit["ProgramArguments"]
    for flag, value in (("--lat-metar-min", "10"), ("--lat-sat-min", "20"),
                        ("--after", "awr.nowcast.receipts_nc:after"), ("--sat-anchor", "2026-12-01T00:12:30Z"),
                        ("--artifact", "awr.nowcast.provisional:factory"),
                        ("--sources", "awr.nowcast.live_sources:factory")):
        assert args[args.index(flag) + 1] == value
    with pytest.raises(ValueError, match="does not install"):
        rh.render(tmp_path / "Library/LaunchAgents", {}, ROOT / "scripts/launchd")
    with pytest.raises(ValueError, match="marker"):
        rh.render(tmp_path / "other", {}, ROOT / "scripts/launchd")


# --------------------------------------------------------------------------- entry scripts
def test_the_emission_script_stamps_acknowledges_and_logs_its_budgets(tmp_path, authorities, monkeypatch):
    env = Env(tmp_path, authorities, monkeypatch)
    monkeypatch.setattr(nc.Config, "load", classmethod(lambda cls, path=None: env.cfg))
    monkeypatch.setattr(nc, "http_post", env.tsas.post)
    monkeypatch.setattr(nc.after, "__kwdefaults__", {"cfg": None, "post": None, "now": env.clock})
    monkeypatch.setattr(live, "free_resources", lambda path: (8.0, 50.0))
    monkeypatch.setattr(ft, "airport_elevations", lambda: dict.fromkeys(PHASE7_AIRPORTS, 10.0))
    module = script("phase8_emit")
    specs = {"a": lambda: provisional.factory(), "s": lambda: Sources(env.clock),
             "n": nc.after}
    monkeypatch.setattr(module, "load", lambda spec: specs[spec])
    argv = ["--artifact", "a", "--sources", "s", "--after", "n", "--lat-metar-min", "10", "--lat-sat-min", "20",
            "--live-root", str(tmp_path / "live"), "--repo-root", str(env.repo)]
    assert module.main(argv, now=env.clock) == 0
    assert set(nc.valid_stamps(env.repo, "manifest/20270112/0920.json", env.cfg.tsas)) == {"one", "two"}
    assert json.loads((env.repo / ".handoff.json").read_text())["last"] == "20270112T0920"
    row = json.loads((tmp_path / "live/runs.jsonl").read_text())
    assert row["slot"] == "20270112T0920" and row["status"] == "emitted" and row["after_ok"]
    assert row["seconds"] > 0 and row["rss_mb"] > 10 and row["free_disk_gb"] > 0
    # a step that fails is logged and not acknowledged
    env.clock.now = at(T0 + HALF)
    specs["n"] = lambda result: (_ for _ in ()).throw(RuntimeError("boom"))
    with pytest.raises(RuntimeError, match="boom"):
        module.main(argv, now=env.clock)
    last = json.loads((tmp_path / "live/runs.jsonl").read_text().splitlines()[-1])
    assert last["slot"] == "20270112T0950" and not last["after_ok"]
    assert json.loads((env.repo / ".handoff.json").read_text())["last"] == "20270112T0920"


def test_the_seal_script_reports_a_failed_push(tmp_path, authorities, monkeypatch):
    env = Env(tmp_path, authorities, monkeypatch)
    env.emit(T0)  # T0 is in the future of the real clock the script uses: nothing is due yet
    monkeypatch.setattr(nc.Config, "load", classmethod(lambda cls, path=None: env.cfg))
    module = script("phase8_seal")
    argv = ["--live-root", str(tmp_path / "live"), "--repo-root", str(env.repo)]
    asked = []
    assert module.main(argv, token=asked.append, post=env.tsas.post, http_get=no_activity) == 0
    assert asked == ["AWR_RECEIPTS_TOKEN"]
    assert json.loads((tmp_path / "live/seal_runs.jsonl").read_text())["status"] == "nothing_due"
    assert not (env.repo / "keys").exists()
    monkeypatch.setattr(nc, "seal", lambda *a, **k: "push_failed")
    assert module.main(argv, token=asked.append, post=env.tsas.post) == 1
    monkeypatch.setattr(nc, "seal", lambda *a, **k: "sealed")
    assert module.main(argv, token=asked.append, post=env.tsas.post) == 0
    assert (env.repo / "keys/nowcast_wind.parquet").is_file()
    with pytest.raises(nc.ReceiptsError, match="working copy"):
        module.main(["--repo-root", str(tmp_path / "empty")], token=asked.append)


# --------------------------------------------------------------------------- parity AWC <-> IEM
def iem_of(*untils):
    rows = {(r["icaoId"], r["obsTime"]): r["rawOb"] for until in untils for r in metar_rows(until)}
    return {icao: pd.DataFrame([(pd.Timestamp(t, unit="s", tz="UTC"), raw.removeprefix("METAR "))
                                for (site, t), raw in sorted(rows.items()) if site == icao],
                               columns=["valid", "metar"])
            for icao in PHASE7_AIRPORTS}


def test_parity_of_the_captured_features_against_iem(tmp_path, authorities, monkeypatch):
    env = Env(tmp_path, authorities, monkeypatch)
    env.emit(T0)
    env.emit(T0 + HALF)
    slots = ["20270112T0920", "20270112T0950"]
    iem = iem_of(at(T0), utc("2027-01-12 12:00Z"))  # also later reports, which the reader must not use
    same = rh.parity(env.repo, slots, iem)
    assert same["cases"] == 2 * len(SITES) and same["differing"] == 0 and same["share"] == 0
    changed = dict(iem)
    frame = iem["LEMD"].copy()
    last = frame["valid"] == utc("2027-01-12 09:00Z")
    frame.loc[last, "metar"] = frame.loc[last, "metar"].str.replace("Q10", "Q09")
    changed["LEMD"] = frame
    found = rh.parity(env.repo, slots, changed)
    assert found["differing"] == 1 and found["causes"] == {"different report text": 1}  # LEMD at 09:20 only
    assert found["share"] == pytest.approx(1 / 6) and any("qnh" in c for c in found["columns"]), found["columns"]
    changed["LEMD"] = iem["LEMD"][~last]
    assert rh.parity(env.repo, slots, changed)["causes"] == {"report only in the AWC capture": 1}


# --------------------------------------------------------------------------- real sources, fake network
def test_the_metar_and_taf_requests():
    asked = []

    def get(url, params):
        asked.append((url, params))
        return b"[]"

    sources = ls.LiveSources(get=get, now=Clock(at(T0)))
    assert sources.metar() == (b"[]", at(T0)) and sources.taf() == (b"[]", at(T0))
    metar, taf = asked
    assert metar[0].endswith("/api/data/metar") and metar[1]["hours"] >= 8
    assert metar[1]["ids"].split(",") == list(PHASE7_AIRPORTS) and taf[0].endswith("/api/data/taf")


class Store:
    def __init__(self, absent=(), fail=False):
        self.absent, self.fail, self.downloads = set(absent), fail, []

    def search(self, product, start, end):
        if self.fail:
            raise RuntimeError("token=SECRETVALUE rejected")
        if (product, iso(start)) in self.absent:
            return []
        return [Item(f"MSG3-{product}-{iso(start)}", start, start + timedelta(minutes=14))]

    def download(self, product, product_id, dest):
        self.downloads.append((product, product_id))
        Path(dest).write_bytes(b"zip")
        return 3


def fake_crop(paths, coords, cache_dir, slot=None):
    """Cloudy everywhere; the cloud top is 100 m higher in each later slot, so a trend is visible."""
    sites = len(coords)
    height = 500.0 + 100.0 * (pd.Timestamp(slot).timestamp() // 1800 % 48)
    return {"clm": np.full((sites, 15, 15), 2, np.uint8), "cth": np.full((sites, 7, 7), height, np.float32),
            "pixel_rc": np.full((sites, 2), 100, np.int32), "products": {}}


def satellite(tmp_path, store, now):
    coords = {icao: (40.0, -3.0) for icao in PHASE7_AIRPORTS}
    return ls.LiveSatellite(tmp_path / "sat", coords=coords, elevations=dict.fromkeys(PHASE7_AIRPORTS, 10.0),
                            store=lambda: store, read_crop=fake_crop, now=now, )


CALENDAR = SlotCalendar(utc("2026-12-01 00:12:30Z"), HALF)


def emission_with(source, t0=T0):
    reader = AsofReader(live=True, slot_calendar=CALENDAR, **rh.LATENCIES)
    return ft.emission_features("LEMD", t0, reader, versions=[], daily={}, elevation_m=10.0, satellite=source)


def test_the_live_satellite_uses_the_expected_slot_and_downloads_each_once(tmp_path):
    store = Store()
    got = emission_with(satellite(tmp_path, store, Clock(at(T0))))
    assert got.features["sat_missing"] == 0 and got.features["cloud_frac_r1"] == 1
    assert got.features["d30_cth_min_r1"] == 100 and got.features["d60_cth_min_r1"] == 200
    # t_cut 09:12 - 20 min -> scan end 08:42:30, nominal 08:30
    assert got.certificate["sat_slot_end"] == utc("2027-01-12 08:42:30Z")
    assert sorted({p[1][-20:] for p in store.downloads}) == [
        "2027-01-12T07:30:00Z", "2027-01-12T08:00:00Z", "2027-01-12T08:30:00Z"]
    again = Store()
    emission_with(satellite(tmp_path, again, Clock(at(T0 + HALF))), T0 + HALF)
    assert sorted({p[1][-20:] for p in again.downloads}) == ["2027-01-12T09:00:00Z"]


def test_a_pair_downloaded_after_t0_is_not_used(tmp_path):
    assert emission_with(satellite(tmp_path, Store(), Clock(T0))).features["sat_missing"] == 1


def test_a_missing_product_or_a_failing_service_only_marks_the_satellite_missing(tmp_path):
    absent = Store(absent={("CTH", "2027-01-12T08:30:00Z")})
    assert emission_with(satellite(tmp_path / "a", absent, Clock(at(T0)))).features["sat_missing"] == 1
    got = emission_with(satellite(tmp_path / "b", Store(fail=True), Clock(at(T0))))
    assert got.features["sat_missing"] == 1
    log = (tmp_path / "b/sat/errors.jsonl").read_text()
    assert "RuntimeError" in log and "SECRETVALUE" not in log


def test_the_provisional_artefact_emits_with_the_real_satellite_source(tmp_path):
    clock = Clock(at(T0))
    source = satellite(tmp_path, Store(), clock)
    emitter = live.Emitter(
        paths=live.Paths(tmp_path / "live", tmp_path / "repo"),
        reader=AsofReader(live=True, slot_calendar=CALENDAR, **rh.LATENCIES), artifact=provisional.factory,
        sources=lambda: Sources(clock, satellite=source), elevations=lambda: dict.fromkeys(PHASE7_AIRPORTS, 10.0),
        now=clock, resources=lambda path: (8.0, 50.0))
    result = live.run_once(emitter)
    assert result.status == "emitted", result.cause
    doc = json.loads((tmp_path / "repo/manifest/20270112/0920.json").read_bytes())
    assert doc["sat_missing"] == [] and {p["event"] for p in doc["predictions"]} == {
        "wind", "wind3h", "v800", "v1500"}
    assert doc["hashes"]["artefact"] == provisional.Provisional.sha256


def test_the_real_crop_function_is_the_default(tmp_path):
    source = ls.LiveSatellite(tmp_path, coords={}, elevations={})
    assert source._read_crop is se.read_crop

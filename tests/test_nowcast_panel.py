"""Panel data for 0-6 h (T13): synthetic emissions of the live pipeline, written into temporary folders."""
import contextlib
import json
import os
import zipfile

import pandas as pd
import pytest
import test_nowcast_live as nl
import test_panel_cli as pc
from scipy.special import expit, logit

from awr.custody import PHASE7_AIRPORTS
from awr.nowcast import evaluate, features, live, panel_data
from awr.nowcast.asof import DailyRun
from awr.nowcast.tramo import utc
from awr.panel import schema as sch
from awr.panel import site

T0 = nl.T0
NOW = T0 - pd.Timedelta(minutes=5)
PNG = b"\x89PNG\r\n\x1a\n" + b"synthetic"
RISKS = ("wind", "fog")


def emit(tmp_path, *t0s, **sources):
    """Run the live emission at each t0 (in order); the slots in between are recorded as missed."""
    clock = nl.Clock(nl.at(t0s[0]))
    src = nl.Sources(clock, **({"satellite": nl.Satellite()} | sources))
    em, _ = nl.emitter(tmp_path, clock, sources=src)
    for t0 in t0s:
        clock.now = utc(nl.at(t0))
        assert live.run_once(em).status == "emitted"
    return tmp_path / "repo"


def key(path):
    k, obj = sch.validate_js(path.read_text())
    return k, obj


def latest(root):
    k, obj = key(root / "site/data/nowcast/latest.js")
    assert k == "nowcast/latest"
    return obj


def image(zone="canarias", at=None, source="eumetview"):
    return panel_data.Image(zone, at if at is not None else T0 - pd.Timedelta(minutes=20), PNG, source)


def all_seals():
    out = {risk: {icao: {"vs_p": "not_demonstrated", "vs_db": "nr"} for icao in PHASE7_AIRPORTS} for risk in RISKS}
    return out


# --------------------------------------------------------------------------- round trip
def test_latest_and_archive_say_what_the_manifest_and_inputs_say(tmp_path):
    repo = emit(tmp_path, T0)
    root = tmp_path / "panel"
    done = panel_data.publish(repo, root, now=NOW)
    assert done.status == "published" and done.slot == "20270112T0920"
    got = latest(root)
    manifest_path = repo / "manifest/20270112/0920.json"
    manifest = json.loads(manifest_path.read_bytes())
    inputs = json.loads((repo / "inputs/20270112/0920.json").read_bytes())
    assert (got["t0"], got["t_cut"]) == ("2027-01-12T09:20:00Z", "2027-01-12T09:12:00Z")
    assert got["manifest_sha256"] == nl.hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    assert got["satellite"] == "msg_l2" and got["evidence"] == "test_pending" and got["line"] is None
    assert tuple(got["airports"]) == tuple(sorted(sch.AIRPORTS))

    headline = {(r["risk"], r["icao"], r["lead"]): r["p"] for r in manifest["predictions"]
                if r["event"] == live.HEADLINE[r["risk"]]}
    assert headline
    for risk in RISKS:
        for icao in PHASE7_AIRPORTS:
            assert got["airports"][icao]["seal"][risk] is None
            for lead, cell in enumerate(got["airports"][icao][risk], start=1):
                p = None if (risk, icao) == ("fog", "LEZL") else headline.get((risk, icao, lead))
                if p is None:
                    assert cell is None
                    continue
                assert cell == {"valid": f"{T0 + pd.Timedelta(hours=lead):%Y-%m-%dT%H:%M:%SZ}", "p": p["N"],
                                "served": "N", "x_clim": round(p["N"] / p["C"], 2)}

    bl = got["airports"]["LEBL"]
    reports = bl["metar"]
    want = [r for r in inputs["airports"]["LEBL"]["reports"] if utc(r[0]) > utc("2027-01-12 03:12")]
    assert [r["raw"] for r in reports] == [r[4] for r in want] and len(reports) == 12  # the strip of the last 6 h
    assert reports[-1]["observed_at"] == "2027-01-12T09:00:00Z" and reports[-1]["received_at"] == "2027-01-12T09:04:00Z"
    for report in reports:
        assert report["visibility_m"] == (500 if " 0500 " in report["raw"] else 9999)
        assert [e["runway_true_deg"] for e in report["wind"]] == pytest.approx(
            list(features.wind_event("LEBL").bearings))
    calm = next(r for r in reports if "27003KT" in r["raw"])
    for end in calm["wind"]:
        head, cross = features.wind_components(3.0, 270.0, end["runway_true_deg"])
        assert end["crosswind_kt"] == pytest.approx(cross, abs=0.05)
        assert end["tailwind_kt"] == pytest.approx(max(-head, 0), abs=0.05)
    assert bl["satellite"]["missing"] is False and bl["satellite"]["slot_end"] is not None
    assert set(bl["satellite"]["features"]) == set(features.SATELLITE_COLUMNS) - {"sat_missing"}
    assert got["airports"]["LEIB"]["metar"] == []  # no report: no cell, no strip
    assert got["airports"]["LEIB"]["wind"] == [None] * 6

    k, archived = key(root / "site/data/nowcast/20270112/0920.js")
    assert k == "nowcast/20270112/0920" and archived == got | {"line": None, "images": []}


def test_without_satellite_the_header_says_so(tmp_path):
    repo = emit(tmp_path, T0, satellite=None)
    panel_data.publish(repo, tmp_path / "panel", now=NOW)
    got = latest(tmp_path / "panel")
    assert got["satellite"] == "unavailable" and got["airports"]["LEBL"]["satellite"]["missing"] is True


# --------------------------------------------------------------------------- seals (protocol 14.2)
def test_after_the_opening_p_is_served_exactly_where_n_is_worse_than_p(tmp_path):
    repo = emit(tmp_path, T0)
    seals = all_seals()
    seals["fog"]["LEMD"] = {"vs_p": "worse", "vs_db": "not_applicable"}
    panel_data.publish(repo, tmp_path / "panel", now=NOW, seals=seals)
    got = latest(tmp_path / "panel")
    manifest = json.loads((repo / "manifest/20270112/0920.json").read_bytes())
    p = {(r["risk"], r["icao"], r["lead"]): r["p"] for r in manifest["predictions"] if r["event"] != "v1500"}
    assert got["evidence"] == "test_opened" and got["airports"]["LEMD"]["seal"]["fog"] == seals["fog"]["LEMD"]
    for lead, cell in enumerate(got["airports"]["LEMD"]["fog"], start=1):
        assert (cell["served"], cell["p"]) == ("P", p["fog", "LEMD", lead]["P"])
    for lead, cell in enumerate(got["airports"]["LEBL"]["fog"], start=1):
        assert (cell["served"], cell["p"]) == ("N", p["fog", "LEBL", lead]["N"])


def test_an_incomplete_table_of_seals_is_refused_and_nothing_is_written(tmp_path):
    repo = emit(tmp_path, T0)
    seals = all_seals()
    del seals["wind"]["GCXO"]
    with pytest.raises(panel_data.PanelDataError, match="GCXO"):
        panel_data.publish(repo, tmp_path / "panel", now=NOW, seals=seals)
    assert not (tmp_path / "panel/site").exists()


# --------------------------------------------------------------------------- served.csv of the opening (T11)
def served_csv(path, verdicts=()):
    """``served.csv`` as the opening writes it: ``evaluate.served`` over a table of verdicts."""
    verdict = {c["id"]: "no demostrado" for c in evaluate.build_inventory()} | dict(verdicts)
    table = pd.DataFrame({"contrast_id": list(verdict), "verdict": list(verdict.values())})
    path.parent.mkdir(parents=True, exist_ok=True)
    evaluate.served(table).to_csv(path, index=False)
    return path


def confirm(results, status="completed"):
    """The record of the opening as it leaves it: the status and the digest of ``served.csv``."""
    digest = nl.hashlib.sha256((results / "test/served.csv").read_bytes()).hexdigest()
    (results / "test_opened.json").write_text(json.dumps({"status": status, "outputs": {"served.csv": digest}}))


def opened(results, verdicts=(), status="completed"):
    served_csv(results / "test/served.csv", verdicts)
    confirm(results, status)
    return results


def test_the_seals_of_the_panel_are_those_of_served_csv(tmp_path):
    seals = panel_data.read_served(opened(tmp_path / "results", {
        "seal.fog.LEMD.P": "peor", "seal.fog.LEMD.D_B": "no aplica",
        "seal.wind.LEBL.P": "demostrado", "seal.wind.LEBL.D_B": "n/r"}))
    assert seals["fog"]["LEMD"] == {"vs_p": "worse", "vs_db": "not_applicable"}
    assert seals["wind"]["LEBL"] == {"vs_p": "demonstrated", "vs_db": "nr"}
    assert seals["wind"]["LEZL"] == {"vs_p": "not_demonstrated", "vs_db": "not_demonstrated"}
    assert seals["fog"]["LEZL"] is None and all(set(seals[r]) == set(PHASE7_AIRPORTS) for r in RISKS)

    repo = emit(tmp_path, T0)
    panel_data.publish(repo, tmp_path / "panel", now=NOW, seals=seals)
    got = latest(tmp_path / "panel")
    assert got["airports"]["LEMD"]["fog"][0]["served"] == "P"
    assert got["airports"]["LEBL"]["wind"][0]["served"] == "N"
    assert got["airports"]["LEBL"]["seal"]["wind"] == seals["wind"]["LEBL"]
    zafra = got["airports"]["LEZL"]
    assert zafra["fog"] == [None] * 6 and zafra["seal"]["fog"] is None
    assert zafra["wind"][0] is not None and zafra["seal"]["wind"] is not None


@pytest.mark.parametrize("status", [None, "reserved", "predictions_sealed", "labels_read"])
def test_the_verdicts_of_an_unconfirmed_opening_are_not_read(tmp_path, status):
    served_csv(tmp_path / "test/served.csv", {"seal.fog.LEMD.P": "peor"})
    if status:
        confirm(tmp_path, status)
    assert panel_data.read_served(tmp_path) is None


def test_a_served_csv_that_is_not_the_confirmed_one_is_refused(tmp_path):
    opened(tmp_path)
    served_csv(tmp_path / "test/served.csv", {"seal.fog.LEMD.P": "peor"})  # coherent, but another table
    with pytest.raises(panel_data.PanelDataError, match="record of the opening"):
        panel_data.read_served(tmp_path)
    (tmp_path / "test/served.csv").unlink()
    with pytest.raises(OSError):
        panel_data.read_served(tmp_path)


@pytest.mark.parametrize(("damage", "match"), [
    (lambda t: t.drop(index=3), "24 cells"),
    (lambda t: pd.concat([t, t.iloc[[3]]]), "24 cells"),
    (lambda t: t.assign(served=t["served"].where(t.index != 3, "P")), "contradicts"),
    (lambda t: t.assign(seal_vs_P=t["seal_vs_P"].where(t.index != 3, "peor")), "contradicts"),
    (lambda t: t.assign(seal_vs_P=t["seal_vs_P"].where(t.index != 3, "no aplica")), "unknown verdict"),
    (lambda t: t.assign(seal_vs_D_B=t["seal_vs_D_B"].where(t.index != 3, "mejor")), "unknown verdict"),
    (lambda t: t.assign(served=t["served"].where(t["served"] != "absent", "N*")), "contradicts"),
])
def test_a_served_csv_that_is_not_the_one_of_the_evaluator_is_refused(tmp_path, damage, match):
    path = served_csv(tmp_path / "test/served.csv")
    damage(pd.read_csv(path, keep_default_na=False)).to_csv(path, index=False)
    confirm(tmp_path)
    with pytest.raises(panel_data.PanelDataError, match=match):
        panel_data.read_served(tmp_path)


def test_fog_at_lezl_is_absent_live_also_before_the_opening_and_the_schema_says_so(tmp_path):
    repo = emit(tmp_path, T0)
    assert any(r["icao"] == "LEZL" and r["risk"] == "fog"
               for r in json.loads((repo / "manifest/20270112/0920.json").read_bytes())["predictions"])
    panel_data.publish(repo, tmp_path / "panel", now=NOW)
    got = latest(tmp_path / "panel")
    assert got["airports"]["LEZL"]["fog"] == [None] * 6 and got["airports"]["LEZL"]["wind"][0] is not None
    got["airports"]["LEZL"]["fog"][0] = got["airports"]["LEBL"]["fog"][0]
    with pytest.raises(sch.PanelSchemaError, match="LEZL"):
        sch.validate("nowcast", got, "nowcast/latest")


def test_the_publication_after_an_emission_takes_served_csv_the_daily_pass_and_the_frozen_maps(tmp_path):
    repo = emit(tmp_path, T0)
    results = opened(tmp_path / "results", {"seal.fog.LEBL.P": "peor"})
    maps = results / "refs/cut_2025-01-01/maps.json"
    maps.parent.mkdir(parents=True)
    asked = []

    def run_of(risk, cutoff):
        asked.append((risk, utc(cutoff)))
        return None

    maps.write_text(json.dumps({"D_A0_wind": {"series": "A0"}}))
    done = panel_data.publish_after(repo, tmp_path / "panel", results=results, now=NOW, daily=run_of)
    assert done.status == "published"
    assert latest(tmp_path / "panel")["airports"]["LEBL"]["fog"][0]["served"] == "P"
    assert asked == [] and latest(tmp_path / "panel")["line"] is None  # no D_B map: no line
    maps.write_text(json.dumps({"D_B_wind": {"series": "B", "risk": "wind"}}))
    panel_data.publish_after(repo, tmp_path / "panel", results=results, now=NOW, daily=run_of)
    assert asked == [(risk, utc("2027-01-12 09:12")) for risk in RISKS]  # the pass in force at t_cut


@pytest.mark.parametrize("damage", [
    lambda o: o.update(extra=1),
    lambda o: o["airports"]["LEBL"]["fog"][0].update(served="P"),  # P while the test is pending
    lambda o: o["airports"]["LEBL"]["fog"][0].update(p=1.5),
    lambda o: o["airports"]["LEBL"].update(seal={"wind": {"vs_p": "worse", "vs_db": "nr"}, "fog": None}),
    lambda o: o["airports"].pop("LEIB"),
    lambda o: o["airports"]["LEBL"]["wind"].pop(),
    lambda o: o["images"].append({"zone": "canarias", "slot_end": o["t0"], "file": "/Users/x.png",
                                  "source": "eumetview", "attribution": "EUMETSAT"}),
])
def test_the_schema_is_closed(tmp_path, damage):
    repo = emit(tmp_path, T0)
    panel_data.publish(repo, tmp_path / "panel", now=NOW)
    obj = latest(tmp_path / "panel")
    sch.validate("nowcast", obj)
    damage(obj)
    with pytest.raises(sch.PanelSchemaError):
        sch.validate("nowcast", obj)


def test_inputs_that_are_not_those_of_the_manifest_are_never_published(tmp_path):
    repo = emit(tmp_path, T0)
    inputs = repo / "inputs/20270112/0920.json"
    inputs.write_bytes(inputs.read_bytes().replace(b"Q10", b"Q09"))
    with pytest.raises(panel_data.PanelDataError, match="inputs"):
        panel_data.publish(repo, tmp_path / "panel", now=NOW)
    assert not (tmp_path / "panel/site").exists()


# --------------------------------------------------------------------------- the line after the nowcast (plan 8.1)
def daily_runs():
    run = utc("2027-01-12")
    wind = {("wind", "LEBL", features.wind_event("LEBL").event_id, "B", run + pd.Timedelta(hours=h)): 0.1 + h / 1000
            for h in range(9, 73, 3)}
    wind["wind", "LEBL", features.wind_event("LEBL").event_id, "B", run + pd.Timedelta(hours=18)] = float("nan")
    fog = {("fog", "LEBL", "v800", "B", run + pd.Timedelta(days=1, hours=h)): 0.2 for h in range(13)}
    sealed = utc("2027-01-12 07:00")
    return {"wind": DailyRun(run, wind, sealed), "fog": DailyRun(run, fog, sealed)}


def maps():
    return {
        "wind": {"risk": "wind", "event": "wind", "series": "B", "intercepts": {"LEBL": -0.5}, "b": 0.8},
        "fog": {"risk": "fog", "event": "v800", "series": "B", "intercepts": {"2": 0.25}, "b": 1.0},
    }


def test_the_line_is_b_through_the_frozen_map_with_gaps_left_as_gaps(tmp_path):
    repo = emit(tmp_path, T0)
    panel_data.publish(repo, tmp_path / "panel", now=NOW, daily=daily_runs(), maps=maps())
    line = latest(tmp_path / "panel")["line"]
    assert line["runs"] == {"wind": "2027-01-12T00:00:00Z", "fog": "2027-01-12T00:00:00Z"}
    assert line["hours"][0] == "2027-01-12T09:00:00Z" and line["hours"][-1] == "2027-01-15T00:00:00Z"
    wind = dict(zip(line["hours"], line["series"]["LEBL"]["wind"], strict=True))
    fog = dict(zip(line["hours"], line["series"]["LEBL"]["fog"], strict=True))
    mid = (2 * logit(0.1 + 9 / 1000) + logit(0.1 + 12 / 1000)) / 3  # 10 UTC, interpolated in logit
    assert wind["2027-01-12T10:00:00Z"] == pytest.approx(expit(-0.5 + 0.8 * mid), abs=1e-4)
    assert wind["2027-01-12T17:00:00Z"] is None and wind["2027-01-12T19:00:00Z"] is None  # a missing hour, no bridge
    assert wind["2027-01-12T21:00:00Z"] is not None
    assert wind["2027-01-13T02:00:00Z"] is None  # outside the local window of LEBL
    assert fog["2027-01-13T02:00:00Z"] == pytest.approx(expit(0.25 + logit(0.2)), abs=1e-4)
    assert fog["2027-01-12T10:00:00Z"] is None and fog["2027-01-13T03:00:00Z"] is None  # no night, no intercept
    assert line["series"]["LEIB"] == {"wind": [None] * len(line["hours"]), "fog": [None] * len(line["hours"])}


def test_only_the_b_map_may_draw_the_line(tmp_path):
    repo = emit(tmp_path, T0)
    wrong = maps()
    wrong["wind"]["series"] = "A0"
    with pytest.raises(panel_data.PanelDataError, match="D_B"):
        panel_data.publish(repo, tmp_path / "panel", now=NOW, daily=daily_runs(), maps=wrong)


# --------------------------------------------------------------------------- files, lock, retention
def test_a_failed_write_leaves_the_previous_latest_whole(tmp_path, monkeypatch):
    repo = emit(tmp_path, T0)
    root = tmp_path / "panel"
    panel_data.publish(repo, root, now=NOW)
    before = pc.tree(root / "site")
    emit(tmp_path, T0 + nl.HALF)
    real = os.replace

    def broken(source, target):
        if str(target).endswith("site/data/nowcast/latest.js"):
            raise OSError("disk")
        real(source, target)

    monkeypatch.setattr(os, "replace", broken)
    with pytest.raises(OSError, match="disk"):
        panel_data.publish(repo, root, now=NOW + nl.HALF)
    after = pc.tree(root / "site")
    assert after["data/nowcast/latest.js"] == before["data/nowcast/latest.js"]
    assert not [name for name in after if name.endswith(".tmp")]
    monkeypatch.setattr(os, "replace", real)
    assert panel_data.publish(repo, root, now=NOW + nl.HALF).status == "published"
    assert latest(root)["slot"] == "20270112T0950"


def test_while_the_panel_job_holds_the_site_the_data_wait_and_are_promoted_later(tmp_path):
    repo = emit(tmp_path, T0)
    root = tmp_path / "panel"
    with pc.panel.panel_lock(root):
        done = panel_data.publish(repo, root, now=NOW, images=[image()])
        assert done.status == "staged" and not (root / "site").exists()
    emit(tmp_path, T0 + nl.HALF)
    assert panel_data.publish(repo, root, now=NOW + nl.HALF).status == "published"
    names = set(pc.tree(root / "site/data/nowcast"))
    assert names == {"latest.js", "20270112/0920.js", "20270112/0950.js", "sat/canarias-eumetview-20270112T0900.png"}
    assert latest(root)["slot"] == "20270112T0950" and len(latest(root)["images"]) == 1
    assert not pc.tree(root / "nowcast_pending")


def test_images_newest_per_zone_within_six_hours(tmp_path):
    repo = emit(tmp_path, T0)
    root = tmp_path / "panel"
    ago = lambda h: T0 - pd.Timedelta(hours=h)  # noqa: E731
    panel_data.publish(repo, root, now=NOW, images=[
        image("canarias", ago(2)), image("canarias", ago(1)), image("iberia_baleares", ago(7), "clm_cth")])
    assert latest(root)["images"] == [{
        "zone": "canarias", "slot_end": "2027-01-12T08:20:00Z", "source": "eumetview",
        "attribution": panel_data.ATTRIBUTION, "file": "data/nowcast/sat/canarias-eumetview-20270112T0820.png"}]
    with pytest.raises(panel_data.PanelDataError, match="PNG"):
        panel_data.publish(repo, root, now=NOW, images=[panel_data.Image("canarias", T0, b"<html>", "eumetview")])


def test_retention_is_30_days_of_archive_and_12_hours_of_images_and_never_touches_the_records(tmp_path):
    repo = emit(tmp_path, T0)
    root = tmp_path / "panel"
    panel_data.publish(repo, root, now=NOW, images=[image()])
    records = nl.snapshot(repo)
    panel_data.publish(repo, root, now=NOW + pd.Timedelta(hours=13))
    assert set(pc.tree(root / "site/data/nowcast")) == {"latest.js", "20270112/0920.js"}
    assert latest(root)["images"] == []
    panel_data.publish(repo, root, now=NOW + pd.Timedelta(days=31))
    assert set(pc.tree(root / "site/data/nowcast")) == {"latest.js"}  # the last emission stays, shown as stale
    assert nl.snapshot(repo) == records


def test_nothing_is_published_without_a_manifest_and_nothing_under_phase7(tmp_path):
    assert panel_data.publish(tmp_path / "repo", tmp_path / "panel", now=NOW).status == "empty"
    assert not (tmp_path / "panel/site").exists()
    with pytest.raises(ValueError, match="phase7"):
        panel_data.publish(tmp_path / "repo", tmp_path / "phase7/panel", now=NOW)


# --------------------------------------------------------------------------- what changes after it was written
@pytest.mark.parametrize("busy", [False, True])
def test_the_opening_rewrites_the_file_of_a_turn_already_published(tmp_path, busy):
    repo = emit(tmp_path, T0)
    root, results = tmp_path / "panel", tmp_path / "results"
    first = pc.panel.panel_lock(root) if busy else contextlib.nullcontext()
    with first:
        panel_data.publish_after(repo, root, now=NOW, results=results)
    folder = root / ("nowcast_pending" if busy else "site/data/nowcast")
    assert key(folder / "20270112/0920.js")[1]["evidence"] == "test_pending"
    opened(results, {"seal.fog.LEBL.P": "peor"})
    panel_data.publish_after(repo, root, now=NOW, results=results)
    archived = key(root / "site/data/nowcast/20270112/0920.js")[1]
    assert archived["evidence"] == "test_opened" and archived["airports"]["LEBL"]["fog"][0]["served"] == "P"
    assert archived["airports"] == latest(root)["airports"]


def test_another_representation_rewrites_the_archive_once_and_drops_what_cannot_be_redone(tmp_path, monkeypatch):
    repo = emit(tmp_path, T0)
    root = tmp_path / "panel"
    panel_data.publish(repo, root, now=NOW)
    turn = root / "site/data/nowcast/20270112/0920.js"
    whole = turn.read_bytes()
    orphan = turn.with_name("0850.js")  # no manifest: it cannot be written again
    orphan.write_bytes(b"old")
    turn.write_bytes(b"old")
    panel_data.publish(repo, root, now=NOW)
    assert turn.read_bytes() == b"old" and orphan.exists()  # written once while nothing changes
    monkeypatch.setattr(panel_data, "_fingerprint", lambda seals: "another code")
    panel_data.publish(repo, root, now=NOW)
    assert turn.read_bytes() == whole and not orphan.exists()


def test_the_line_is_that_of_the_manifest_of_latest_and_a_pass_sealed_after_its_cut_is_not_used(tmp_path):
    repo = emit(tmp_path, T0)
    asked = []

    def run_of(risk, cutoff):
        if not asked:
            emit(tmp_path, T0 + nl.HALF)  # another emission arrives while this one is being published
        asked.append(utc(cutoff))
        run = daily_runs()[risk]
        late = utc(cutoff) + pd.Timedelta(seconds=1)
        return DailyRun(run.run, run.probabilities, late if risk == "wind" else utc(cutoff))

    panel_data.publish(repo, tmp_path / "panel", now=NOW, daily=run_of, maps=maps())
    got = latest(tmp_path / "panel")
    assert got["slot"] == "20270112T0920" and asked == [utc("2027-01-12 09:12")] * 2
    assert got["line"]["runs"] == {"wind": None, "fog": "2027-01-12T00:00:00Z"}
    assert set(got["line"]["series"]["LEBL"]["wind"]) == {None}


# --------------------------------------------------------------------------- the disk of the emission
def test_a_batch_that_would_invade_the_disk_reserve_of_the_emission_is_skipped(tmp_path, monkeypatch):
    repo = emit(tmp_path, T0)
    root = tmp_path / "panel"
    assert panel_data.DISK_RESERVE_BYTES >= live.MIN_DISK_GB * 1e9
    monkeypatch.setattr(panel_data, "_free_bytes", lambda path: panel_data.DISK_RESERVE_BYTES + 100)
    done = panel_data.publish(repo, root, now=NOW, images=[image()])
    assert done.status == "skipped" and not pc.tree(root / "nowcast_pending") and not (root / "site").exists()
    monkeypatch.setattr(panel_data, "_free_bytes", lambda path: panel_data.DISK_RESERVE_BYTES + 10**8)
    assert panel_data.publish(repo, root, now=NOW).status == "published"


def test_the_pending_area_is_bounded_and_cleaned(tmp_path, monkeypatch):
    repo = emit(tmp_path, T0)
    root = tmp_path / "panel"
    pending = root / "nowcast_pending"
    (pending / "sat").mkdir(parents=True)
    old = pending / "sat/canarias-eumetview-20270101T0000.png"
    left = pending / ".latest.js.tmp"
    big = pending / "sat/canarias-eumetview-20270112T0830.png"
    for path in (old, left, big):
        path.write_bytes(PNG + b"x" * 200_000)
    with pc.panel.panel_lock(root):
        assert panel_data.publish(repo, root, now=NOW).status == "staged"
        assert not old.exists() and not left.exists() and big.exists()
        monkeypatch.setattr(panel_data, "MAX_PENDING_BYTES", 150_000)
        assert panel_data.publish(repo, root, now=NOW).status == "staged"
        assert not big.exists() and sum(p.stat().st_size for p in pending.rglob("*") if p.is_file()) <= 150_000
        monkeypatch.setattr(panel_data, "MAX_PENDING_BYTES", 100)
        assert panel_data.publish(repo, root, now=NOW).status == "skipped"


def test_a_write_that_fails_leaves_no_temporary_file(tmp_path, monkeypatch):
    repo = emit(tmp_path, T0)

    def full(source, target):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "replace", full)
    with pytest.raises(OSError):
        panel_data.publish(repo, tmp_path / "panel", now=NOW)
    assert not [p for p in (tmp_path / "panel").rglob("*.tmp")]


# --------------------------------------------------------------------------- the panel: loader, check, zip
def test_the_loader_takes_the_nowcast_screen_when_it_exists(tmp_path, monkeypatch):
    (tmp_path / "js").mkdir()
    for name in ("core", "nowcast"):
        (tmp_path / "js" / f"{name}.js").write_text("")
    monkeypatch.setattr(site, "WEB_DIR", tmp_path)
    assert site.js_files() == ["core", "nowcast"]
    assert sch.kind_of("nowcast/latest") == sch.kind_of("nowcast/20270112/0920") == "nowcast"
    with pytest.raises(sch.PanelSchemaError):
        sch.kind_of("nowcast/other")


@pytest.fixture
def panel_site(tmp_path):
    """A synthetic panel day plus emissions 25 h, 1 h and 0 h before T0, with images 5 h and 0 h before it."""
    w = pc.World(tmp_path / "w")
    w.products()
    assert w.cli("daily", "--upper", "existing") == 0
    t0s = (T0 - pd.Timedelta(hours=25), T0 - pd.Timedelta(hours=1), T0)
    repo = emit(tmp_path, *t0s)
    ago = lambda h: T0 - pd.Timedelta(hours=h)  # noqa: E731
    panel_data.publish(repo, w.root, now=NOW, images=[image("canarias", ago(7)), image("canarias", ago(5)),
                                                        image("iberia_baleares", ago(0))])
    return w


def test_check_accepts_the_nowcast_files_and_catches_what_is_wrong_in_them(panel_site):
    w = panel_site
    assert w.cli("check") == 0
    data = w.site / "data/nowcast"
    png = data / "sat/canarias-eumetview-20270112T0420.png"
    for path, bad in (
        (png, b"not an image"),
        (data / "latest.js", (data / "latest.js").read_bytes().replace(b'"msg_l2"', b'"rumour"')),
        (data / "20270112/0920.js", (data / "20270112/0820.js").read_bytes()),
        (data / "20270112/0920.js", (data / "20270112/0920.js").read_bytes() + b"// ghp_" + b"a" * 30),
    ):
        good = path.read_bytes()
        path.write_bytes(bad)
        assert w.cli("check") == 1, (path, bad[:20])
        path.write_bytes(good)
    assert w.cli("check") == 0
    png.unlink()  # latest.js names an image that is gone
    assert w.cli("check") == 1


def test_check_knows_the_owner_of_the_nowcast_receipts(panel_site):
    w = panel_site
    config = w.paths.results / "phase8/receipts_config.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(json.dumps({"owner": "SomeoneElse"}))
    assert w.cli("check") == 0
    (w.site / "data/leak.txt").write_text("someoneelse")
    assert w.cli("check") == 1


def test_the_zip_carries_latest_24_hours_of_archive_and_6_hours_of_images(panel_site, tmp_path):
    w = panel_site
    (w.site / "data/nowcast/sat/notes.png").write_bytes(PNG)
    out, again = tmp_path / "p.zip", tmp_path / "q.zip"
    assert w.cli("zip", "--out", str(out)) == 0 and w.cli("zip", "--out", str(again)) == 0
    assert out.read_bytes() == again.read_bytes()
    clean = tmp_path / "clean"
    with zipfile.ZipFile(out) as z:
        assert z.testzip() is None
        z.extractall(clean)
    assert set(pc.tree(clean / "data/nowcast")) == {
        "latest.js", "20270112/0820.js", "20270112/0920.js",
        "sat/canarias-eumetview-20270112T0420.png", "sat/iberia_baleares-eumetview-20270112T0920.png"}
    for path in sorted((clean / "data/nowcast").rglob("*.js")):
        assert key(path)[0] == path.relative_to(clean / "data").with_suffix("").as_posix()
    for entry in latest_of(clean)["images"]:
        assert (clean / entry["file"]).is_file()


def latest_of(folder):
    return key(folder / "data/nowcast/latest.js")[1]

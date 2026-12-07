"""The G0 annex writer on a synthetic repository: what it writes passes the guards of the fit and of the opening, and
it refuses anything incomplete.  The only real file read is the published presence table of the daily model."""
import hashlib
import importlib.util
import json
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from awr import metar_latency as ml
from awr.custody import PHASE7_AIRPORTS
from awr.nowcast import opening
from awr.nowcast import sat_latency as sl

REPO = Path(__file__).resolve().parent.parent
CUT = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


def _script(name):
    spec = importlib.util.spec_from_file_location(name, REPO / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gx = _script("phase8_g0_annex")


def _counts_csv():
    rows = [{"airport": "ALL", "tramo": t, "event": e, "cases": 10, "events": 1, "days_with": 1, "blocks_7d": 2}
            for t in ("entrenamiento", "validacion_interna", "validacion") for e in ("wind", "v800", "v1500")]
    return pd.DataFrame(rows).to_csv(index=False)


def _night_csv():
    rows = [{"airport": a, "population": p, "scenario": s, "cases": 4, "events": 1}
            for a in (*PHASE7_AIRPORTS, "ALL") for p in ("H2", "H4") for s in ("100", "50", "day")]
    return pd.DataFrame(rows).to_csv(index=False)


def _tree(tmp_path, branch="mixed"):
    repo, data = tmp_path / "repo", tmp_path / "data"
    (repo / "results/phase8/g0").mkdir(parents=True)
    (repo / "docs").mkdir()
    parity = json.dumps({"pass": True})
    files = {
        gx.PROSE: "# annex\nall figures read\n",
        gx.COUNTS: _counts_csv(),
        gx.NIGHT: _night_csv(),
        gx.MATRIX: "rasgo\nicao\n",
        gx.PILOT: json.dumps({"lat_sat_min": 20}),
        gx.PARITY: parity,
        gx.BRANCH: json.dumps({"branch": branch,
                               "inputs_sha256": {"sat_parity": hashlib.sha256(parity.encode()).hexdigest()}}),
        gx.EXPOSURE: "9. a\n10. b\n11. c\n",
        gx.MEMORY: json.dumps({"peak_gb": 3.1}),
    }
    for name, text in files.items():
        (repo / name).write_text(text)
    shutil.copy(REPO / gx.DAILY, repo / gx.DAILY)
    metar = ml.latency_root(data)
    metar.mkdir(parents=True)
    (metar / "runs.jsonl").write_text(json.dumps({"at": sl.iso(CUT - timedelta(hours=1)), "status": "ok"}) + "\n")
    satellite = sl.latency_root(data)
    satellite.mkdir(parents=True)
    sl.append_jsonl(satellite / "runs.jsonl", {"at": sl.iso(CUT - timedelta(hours=2)), "status": "ok"})
    (satellite / "state.json").write_text(json.dumps({"misses": {}}))
    return gx.Tree(repo=repo, data_dir=data)


def test_what_is_written_passes_the_guards_of_the_fit_and_of_the_opening(tmp_path):
    tree = _tree(tmp_path)
    assert gx.problems(tree) == []
    annex = gx.write(tree, CUT)
    assert json.loads(tree.annex.read_text()) == annex
    assert gx.phase8_refs.lat_metar_from_annex(tree.annex) == pd.Timedelta(minutes=10)
    frozen = {"rival": {"wind": "D_B", "fog": "D_B"},
              "satellite": {"branch": "mixed", "slot_anchor": "2026-12-01T00:12:30Z"}}
    assert opening._check_annex(SimpleNamespace(file=lambda key: tree.annex), frozen) == []
    assert annex["closed_utc"] == annex["latency_logs"]["cut_utc"] == "2026-12-07T12:00:00Z"
    assert annex["latency_logs"]["metar"]["captures_scheduled"] == 7
    assert annex["slot_grid"] == {"scan_end_anchor": "2026-12-01T00:12:30Z", "step_min": 30}
    copy = "results/phase8/g0/sat_latency_state_20261207T120000Z.json"
    assert set(annex["evidence"]) == {*gx.EVIDENCE, copy}
    for name, digest in annex["evidence"].items():
        assert hashlib.sha256((tree.repo / name).read_bytes()).hexdigest() == digest
    assert (tree.repo / copy).read_bytes() == tree.logger_state.read_bytes()
    assert set(annex["d_coverage"]) == {"D_B", "D_A0"} and annex["branch_evidence"]["branch"] == "mixed"


def test_it_is_written_once(tmp_path):
    tree = _tree(tmp_path)
    gx.write(tree, CUT)
    first = tree.annex.read_bytes()
    with pytest.raises(gx.Refused, match="ya existe"):
        gx.write(tree, CUT + timedelta(minutes=1))
    assert tree.annex.read_bytes() == first


def test_a_future_cut_is_refused(tmp_path):
    tree = _tree(tmp_path)
    with pytest.raises(gx.Refused, match="future"):
        gx.write(tree, datetime.now(UTC) + timedelta(hours=1))
    assert not tree.annex.exists()


@pytest.mark.parametrize("name", [*gx.EVIDENCE, gx.MEMORY])
def test_a_missing_proof_refuses_and_is_listed(tmp_path, name, capsys):
    tree = _tree(tmp_path)
    (tree.repo / name).unlink()
    assert gx.main(["--check"], tree=tree) == 1
    assert name in capsys.readouterr().out
    with pytest.raises(gx.Refused, match="cannot close"):
        gx.write(tree, CUT)
    assert not tree.annex.exists() and not list(tree.annex.parent.glob("sat_latency_state_*"))


@pytest.mark.parametrize("name, text, what", [
    (gx.PROSE, "value PENDING\n", "PENDING"),
    (gx.COUNTS, "airport,tramo,event,cases,events,days_with,blocks_7d\nLEMD,validacion,wind,1,0,0,1\n", "ALL"),
    (gx.PILOT, '{"lat_sat_status": "x"}', "A1"),
    (gx.PARITY, '{"pass": false}', "sat_parity"),
    (gx.MEMORY, "{}", "filled"),
    (gx.EXPOSURE, "8. only\n", "missing"),
])
def test_a_proof_without_its_figure_refuses(tmp_path, name, text, what):
    tree = _tree(tmp_path)
    (tree.repo / name).write_text(text)
    assert any(what in problem for problem in gx.problems(tree))


def test_a_branch_with_kaggle_needs_a_parity_that_passes(tmp_path):
    tree = _tree(tmp_path)
    failed = json.dumps({"pass": False})
    (tree.repo / gx.PARITY).write_text(failed)
    (tree.repo / gx.BRANCH).write_text(json.dumps(
        {"branch": "mixed", "inputs_sha256": {"sat_parity": hashlib.sha256(failed.encode()).hexdigest()}}))
    assert any("needs a parity" in problem for problem in gx.problems(tree))
    (tree.repo / gx.BRANCH).write_text(json.dumps({"branch": "none"}))
    assert gx.problems(tree) == []


def test_empty_latency_logs_write_nothing(tmp_path):
    tree = _tree(tmp_path)
    (ml.latency_root(tree.data_dir) / "runs.jsonl").unlink()
    with pytest.raises(gx.Refused, match="captures_scheduled"):
        gx.write(tree, CUT)
    assert not tree.annex.exists() and not list(tree.annex.parent.glob("sat_latency_state_*"))


def _drop(key):
    return lambda annex: annex.pop(key)


@pytest.mark.parametrize("change", [
    *(_drop(k) for k in ("closed_utc", "LAT_METAR_min", "LAT_SAT_min", "satellite_branch", "slot_grid",
                         "latency_logs", "rival", "rival_coverage")),
    lambda a: a.update(LAT_METAR_min=15),
    lambda a: a.update(LAT_SAT_min=25),
    lambda a: a.update(LAT_SAT_min=20.0),
    lambda a: a["slot_grid"].update(scan_end_anchor="2026-12-01T00:15:00Z"),
    lambda a: a["latency_logs"]["metar"].update(on_time=a["latency_logs"]["metar"]["on_time"] + 1),
    lambda a: a["latency_logs"]["satellite"].update(due=a["latency_logs"]["satellite"]["due"] + 1),
    lambda a: a.update(closed_utc="2999-01-01T00:00:00Z"),
])
def test_validation_rejects_a_broken_annex(tmp_path, change):
    tree = _tree(tmp_path)
    annex = gx.write(tree, CUT)
    gx.validate(tree.annex)
    change(annex)
    broken = tmp_path / "broken.json"
    broken.write_text(json.dumps(annex))
    with pytest.raises(gx.Refused):
        gx.validate(broken)


def test_rival_coverage_of_the_published_daily_series():
    coverage = gx.coverage_of(pd.read_csv(REPO / gx.DAILY), "B")

    def row(archive, test, window):
        return {"archive": archive, "test": test, "window": window}

    wind = {site: row(*(3 * [site not in ("LEMD", "LEMG")])) for site in PHASE7_AIRPORTS}
    fog = {site: row(True, True, True) for site in PHASE7_AIRPORTS}
    fog |= {"LEMD": row(False, False, True), "LEMG": row(False, False, True), "LEZL": row(False, False, False)}
    assert coverage == {"wind": wind, "fog": fog}
    assert gx.rivals(coverage) == {"wind": "D_B", "fog": "D_B"}
    nowhere = {h: {s: row(True, False, True) for s in PHASE7_AIRPORTS} for h in ("wind", "fog")}
    assert gx.rivals(nowhere) == {"wind": "D_A0", "fog": "D_A0"}

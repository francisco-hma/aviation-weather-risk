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
from awr.nowcast import sat_extract as sx
from awr.nowcast import sat_latency as sl

REPO = Path(__file__).resolve().parent.parent
CUT = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


def _script(name):
    spec = importlib.util.spec_from_file_location(name, REPO / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gx = _script("phase8_g0_annex")


def _load_test(name):
    spec = importlib.util.spec_from_file_location(f"_g0_{name}", REPO / "tests" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sat = _load_test("test_nowcast_g0_satellite")
mc, nc = _script("phase8_metar_counts"), _script("phase8_night_coverage")


@pytest.fixture(autouse=True)
def one_dev_slot(monkeypatch):
    """The development period of ``_tree``: one slot."""
    start = sx.window("dev")[0]
    monkeypatch.setattr(sx, "SETS", {**sx.SETS, "dev": (start, start)})


def _counts_csv():
    figures = {"cases": 10, "events": 1, "days_with": 1, "days_without": 2, "weeks_with": 1, "weeks_without": 1}
    rows = [{"airport": s, "tramo": "2012-2024", "event": "reports", "lat_metar_min": 10, "reports": 9, "cor": 1,
             "speci": "no identificable en IEM", "duplicates": 0} for s in PHASE7_AIRPORTS]
    tramos = ("entrenamiento", "validacion_interna", "validacion")
    rows += [{"airport": s, "tramo": t, "event": e, "lat_metar_min": 10, **figures, "blocks_7d": 2}
             for s in PHASE7_AIRPORTS for t in tramos for e in mc.EVENTS]
    rows += mc.aggregate(rows, {(t, e): {0, 1} for t in tramos for e in mc.EVENTS}, 10)
    return pd.DataFrame(rows).to_csv(index=False)


def _night_csv():
    cases = pd.DataFrame({"t0": pd.to_datetime(["2024-01-10 02:20Z", "2024-01-10 09:20Z"]),
                          "valid": pd.to_datetime(["2024-01-10 03:20Z", "2024-01-10 10:20Z"]), "v800": [1.0, 1.0]})
    return nc.table([row for s in PHASE7_AIRPORTS for row in nc.tallies(s, cases)]).to_csv(index=False)


def _pilot():
    seen = {s: {"clear_land": 5, "water_centre": 0, "max_water": 0 if s in ("LEMD", "LEZL") else 3}
            for s in PHASE7_AIRPORTS}
    return {"lat_sat_min": 20,
            "batch": {"slots": {"fixed": {"ok": 24, "missing": 0, "failed": 0},
                                "week": {"ok": 336, "missing": 0, "failed": 0}}},
            "projection": {"slots": 107424, "hours_worst": 120.0, "hours_mean": 100.0, "limit_h": 72},
            "geolocation": {"batch": {"pass": True, "failed": [], "airports": seen}},
            "products_check": {"grid_shapes": {"CLM": [[3712, 3712]], "CTH": [[1237, 1237]]}},
            "archive_vs_live": {"pairs_compared": 1}}


def _tree(tmp_path, *branch_arguments, **evidence):
    """A repository with every proof complete; the branch is the one the branch script gives (mixed)."""
    repo, data = tmp_path / "repo", tmp_path / "data"
    (repo / "results/phase8/g0").mkdir(parents=True)
    (repo / "docs").mkdir()
    parity = sat.par.compare(sat._side(tmp_path / "mac"), sat._side(tmp_path / "kaggle"), sat.ELEVATIONS)
    files = {
        gx.PROSE: "# annex\nall figures read\n",
        gx.COUNTS: _counts_csv(),
        gx.NIGHT: _night_csv(),
        gx.PILOT: json.dumps(_pilot()),
        gx.PARITY: json.dumps(parity),
        gx.EXPOSURE: "".join(f"{n}. item\n" for n in range(1, 12)),
        gx.MEMORY: json.dumps({"refit_c": {"peak_gb": 3.1}}),
    }
    for name, text in files.items():
        (repo / name).write_text(text)
    for name in (gx.DAILY, gx.MATRIX):
        shutil.copy(REPO / name, repo / name)
    _, argv = sat._evidence(tmp_path, g0=repo / "results/phase8/g0", **evidence)
    sat.br.main([*argv, *branch_arguments], verify=lambda d, logs: None)
    index = sx.index_root(data, "dev")
    index.mkdir(parents=True)
    sx.append_index(index / "2020-10.jsonl", [(sl.iso(sx.window("dev")[0]), "absent")] * 2)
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
    (gx.MEMORY, "{}", "filled"),
    (gx.MEMORY, '{"note": "later"}', "no measured figure"),
    (gx.EXPOSURE, "9. a\n10. b\n11. c\n", "missing"),
    (gx.MATRIX, "rasgo\nicao\n", "matrix"),
])
def test_a_proof_without_its_figure_refuses(tmp_path, name, text, what):
    tree = _tree(tmp_path)
    (tree.repo / name).write_text(text)
    assert any(what in problem for problem in gx.problems(tree))


def _minimal(tree):
    """The proofs the first version accepted: a figure each and nothing behind it."""
    parity = json.dumps({"pass": True})
    counts = [{"airport": "ALL", "tramo": t, "event": e, "cases": 10, "events": 1, "days_with": 1, "blocks_7d": 2}
              for t in ("entrenamiento", "validacion_interna", "validacion") for e in mc.EVENTS]
    night = [{"airport": a, "population": p, "scenario": s, "cases": 4, "events": 1}
             for a in (*PHASE7_AIRPORTS, "ALL") for p in ("H2", "H4") for s in ("100", "50", "day")]
    return {gx.PARITY: parity, gx.PILOT: json.dumps({"lat_sat_min": 20}),
            gx.BRANCH: json.dumps({"branch": "mixed",
                                   "inputs_sha256": {"sat_parity": hashlib.sha256(parity.encode()).hexdigest()}}),
            gx.COUNTS: pd.DataFrame(counts).to_csv(index=False), gx.NIGHT: pd.DataFrame(night).to_csv(index=False)}


@pytest.mark.parametrize("name", [gx.PARITY, gx.PILOT, gx.BRANCH, gx.COUNTS, gx.NIGHT])
def test_the_minimal_proofs_are_refused(tmp_path, name):
    tree = _tree(tmp_path)
    (tree.repo / name).write_text(_minimal(tree)[name])
    assert any(name in problem for problem in gx.problems(tree))
    with pytest.raises(gx.Refused):
        gx.write(tree, CUT)
    assert not tree.annex.exists()


def _csv(tree, name, change):
    table = pd.read_csv(tree.repo / name, dtype={"scenario": str})
    change(table)
    table.to_csv(tree.repo / name, index=False)


def _cell(column, value, **where):
    def change(table):
        mask = pd.Series(True, index=table.index)
        for key, wanted in where.items():
            mask &= table[key] == wanted
        table.loc[mask, column] = value

    return change


@pytest.mark.parametrize("name, change", [
    (gx.COUNTS, _cell("cor", None, airport="LEMD", event="reports")),
    (gx.COUNTS, _cell("speci", None, airport="LEMD", event="reports")),
    (gx.COUNTS, _cell("events", 5, airport="ALL", tramo="validacion", event="v800")),
    (gx.NIGHT, _cell("factor", 1.0, airport="LEMD", population="H2", scenario="day")),
    (gx.NIGHT, _cell("night_fraction", None, airport="LEMD", population="H2", scenario="100")),
    (gx.NIGHT, _cell("events", 1.0, airport="LEMD", population="H2", scenario="50")),
])
def test_a_table_that_does_not_hold_together_refuses(tmp_path, name, change):
    tree = _tree(tmp_path)
    assert gx.problems(tree) == []
    _csv(tree, name, change)
    assert any(name in problem for problem in gx.problems(tree))


@pytest.mark.parametrize("change", [
    lambda r: r["geolocation"]["batch"]["airports"]["LEBL"].update(max_water=0),
    lambda r: r["batch"]["slots"]["fixed"].update(ok=23),
    lambda r: r.pop("products_check"),
])
def test_an_incomplete_pilot_refuses(tmp_path, change):
    tree = _tree(tmp_path)
    report = _pilot()
    change(report)
    (tree.repo / gx.PILOT).write_text(json.dumps(report))
    assert any(gx.PILOT in problem for problem in gx.problems(tree))


def test_a_branch_other_than_the_one_the_measures_give_refuses(tmp_path):
    tree = _tree(tmp_path)
    record = json.loads((tree.repo / gx.BRANCH).read_text())
    (tree.repo / gx.BRANCH).write_text(json.dumps({**record, "branch": "mac"}))
    assert any("does not give the branch" in problem for problem in gx.problems(tree))


def test_the_state_copy_of_another_attempt_is_neither_overwritten_nor_removed(tmp_path, monkeypatch):
    tree = _tree(tmp_path)
    rival = tree.repo / "results/phase8/g0/sat_latency_state_20261207T120000Z.json"
    rival.write_text('{"of": "the other attempt"}')
    # the other attempt created it after this one had looked
    exists = Path.exists
    monkeypatch.setattr(Path, "exists", lambda self: False if self == rival else exists(self))
    with pytest.raises(gx.Refused, match="already exists"):
        gx.write(tree, CUT)
    assert rival.read_text() == '{"of": "the other attempt"}' and not tree.annex.is_file()


def test_the_counts_come_from_the_copy_the_annex_pins(tmp_path, monkeypatch):
    tree = _tree(tmp_path)
    pinned = tree.logger_state.read_bytes()
    real, used = gx.phase8_latency_counts.main, []

    def later(argv):
        tree.logger_state.write_text(json.dumps({"misses": {"after the copy": "x"}}))  # the logger goes on
        used.append((sl.latency_root(Path(argv[1])) / "state.json").read_bytes())
        return real(argv)

    monkeypatch.setattr(gx.phase8_latency_counts, "main", later)
    annex = gx.write(tree, CUT)
    copy = "results/phase8/g0/sat_latency_state_20261207T120000Z.json"
    assert used == [pinned] and (tree.repo / copy).read_bytes() == pinned
    assert annex["evidence"][copy] == hashlib.sha256(pinned).hexdigest()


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


def test_the_annex_check_accepts_a_partial_branch_record(tmp_path):
    tree = _tree(tmp_path, "--live-min-emissions", "24", emissions=24, report={"passed": False})
    record = json.loads((tree.repo / gx.BRANCH).read_text())
    assert record["values"]["live_min_emissions"] == 24
    assert not any("rama de satélite" in problem for problem in gx.problems(tree))

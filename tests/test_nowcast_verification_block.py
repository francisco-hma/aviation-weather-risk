"""The Verification block of the 0-6 h nowcast (T16): every figure it shows equals its CSV.

The results are those of a synthetic opening (``test_nowcast_opening``): the real evaluator and the real script write
them, over invented METAR and a fake predictor.  Without a completed opening the block holds no figure at all.
"""
import csv
import json
import shutil
import subprocess
from types import SimpleNamespace

import pytest
from test_nowcast_opening import World, template  # noqa: F401  (a fixture)
from test_panel_site import NODE, REPO, needs_node

from awr.panel import i18n, nowverif, site
from scripts.phase8_open_test import OUTPUTS
from tests import panel_factory as pf

PENDING = {"schema": 1, "kind": "nowverif", "state": "pending"}
UNAVAILABLE = {"schema": 1, "kind": "nowverif", "state": "unavailable"}


@pytest.fixture(scope="module")
def one_opening(tmp_path_factory, template):  # noqa: F811
    """The opening, run once: it takes the best part of a minute."""
    with pytest.MonkeyPatch.context() as patch:
        world = World(tmp_path_factory.mktemp("opening"), template, patch)
        world.gates()
        world.open()
    return world.paths


@pytest.fixture
def opened(one_opening, tmp_path):
    """A copy of its records and results, which a test may spoil."""
    repo = tmp_path / "opened"
    results = repo / "results/phase8"
    shutil.copytree(one_opening.out, results / "test")
    shutil.copy(one_opening.opened, results / "test_opened.json")
    return SimpleNamespace(repo=repo, results=results, out=results / "test", opened=results / "test_opened.json")


def rows(paths, name):
    with open(paths.out / name, newline="") as handle:
        return list(csv.DictReader(handle))


def same(shown, written):
    """A value of the block against the text of its CSV cell: an empty cell is ``None``, a number is exact."""
    if written == "":
        return shown is None or shown == ""
    if isinstance(shown, str):
        return shown == written
    return shown is not None and float(shown) == float(written)


def assert_equals_csv(shown, written):
    assert len(shown) == len(written) > 0
    for got, want in zip(shown, written):
        for column, value in got.items():
            assert same(value, want[column]), (column, value, want)


# --------------------------------------------------------------------------- before the opening: nothing
def test_without_an_opening_there_are_no_figures(tmp_path):
    assert nowverif.build(tmp_path) == PENDING


def test_rehearsal_outputs_are_never_shown(opened, tmp_path):
    results = tmp_path / "results"
    shutil.copytree(opened.out, results / "test")  # complete result files, but no record of an opening
    assert nowverif.build(results) == PENDING


def test_an_opening_that_has_not_completed_shows_nothing(opened):
    record = json.loads(opened.opened.read_text())
    opened.opened.write_text(json.dumps({**record, "status": "labels_read"}))
    assert nowverif.build(opened.results) == PENDING


@pytest.mark.parametrize("name", OUTPUTS)  # every output of the evaluator, shown or not
def test_an_altered_output_of_the_opening_hides_every_figure(opened, name):
    (opened.out / name).write_text((opened.out / name).read_text() + "\n")
    assert nowverif.build(opened.results) == UNAVAILABLE


@pytest.mark.parametrize("name", OUTPUTS)
def test_a_missing_output_of_the_opening_hides_every_figure(opened, name):
    (opened.out / name).unlink()
    assert nowverif.build(opened.results) == UNAVAILABLE


@pytest.mark.parametrize("name", nowverif.FILES)
def test_a_record_that_does_not_declare_a_file_that_is_read_hides_every_figure(opened, name):
    record = json.loads(opened.opened.read_text())
    del record["outputs"][name]
    opened.opened.write_text(json.dumps(record))
    assert nowverif.build(opened.results) == UNAVAILABLE


def test_a_validation_summary_is_not_a_result_even_with_its_hash(opened):
    summary = json.loads((opened.out / "summary.json").read_text())
    (opened.out / "summary.json").write_text(json.dumps({**summary, "period": "validation"}))
    record = json.loads(opened.opened.read_text())
    record["outputs"]["summary.json"] = nowverif.digest((opened.out / "summary.json").read_bytes())
    opened.opened.write_text(json.dumps(record))
    assert nowverif.build(opened.results) == UNAVAILABLE


def test_a_broken_record_shows_nothing_and_does_not_stop_the_panel(tmp_path):
    (tmp_path / "test_opened.json").write_text("{not json")
    assert nowverif.build(tmp_path) == UNAVAILABLE


# --------------------------------------------------------------------------- after: each figure is that of its file
def test_every_table_equals_its_csv(opened):
    block = nowverif.build(opened.results)
    assert block["state"] == "opened"
    for name in ("star", "reliability", "scores", "metrics"):
        assert_equals_csv(block[name], rows(opened, f"{name}.csv"))
        assert list(block[name][0]) == list(rows(opened, f"{name}.csv")[0])  # no column left out
    principal = [r for r in rows(opened, "contrasts.csv") if r["family"] == "principal"]
    units = {r["contrast_id"]: r["units"] for r in rows(opened, "cells.csv")}
    assert [r["contrast_id"] for r in block["principal"]] == ["H1", "H2", "H3", "H4", "H5", "H6"]
    assert_equals_csv([{k: v for k, v in r.items() if k != "airports"} for r in block["principal"]], principal)
    assert [r["airports"] for r in block["principal"]] == [units[r["contrast_id"]] for r in principal]
    summary = json.loads((opened.out / "summary.json").read_text())
    assert block["crossing"] == summary["crossing_lead_of_P_and_D_B"]
    assert block["success"] == summary["success"] and block["airports"] == summary["airports"]


def test_the_coverage_by_contrast_lead_and_version_equals_its_csv(opened):
    block = nowverif.build(opened.results)["coverage"]
    totals = [r for r in rows(opened, "coverage.csv") if r["icao"] == "all"]
    assert block["columns"] == [c for c in totals[0] if c != "icao"]
    assert_equals_csv([dict(zip(block["columns"], row)) for row in block["rows"]], totals)


def test_the_site_carries_the_block_of_its_repository(opened, tmp_path):
    paths = SimpleNamespace(repo=opened.repo)
    assert site.nowverif_static(paths) == nowverif.build(opened.results)
    assert site.nowverif_static(SimpleNamespace(repo=tmp_path)) == PENDING


def test_this_repository_has_not_opened_the_test():
    if not (REPO / "results/phase8/test_opened.json").exists():
        assert site.nowverif_static() == PENDING


# --------------------------------------------------------------------------- the screen
def test_the_built_site_has_the_block_and_the_verification_tab_draws_it(tmp_path):
    out = tmp_path / "site"
    manifest = site.write_site(out, pf.site_files(pf.make_day(tmp_path / "inputs")))
    assert {"data/static/nowverif.js", "assets/js/nowverif.js"} <= set(manifest)
    assert "assets/js/nowverif.js" in (out / "index.html").read_text()
    tab = (out / "assets/js/verification.js").read_text()
    assert "AWR.tryLoad('static/nowverif')" in tab and "AWR.nowVerifSection()" in tab


@needs_node
def test_the_pure_half_of_the_screen():
    done = subprocess.run([NODE, "--test", str(REPO / "tests/js/nowverif.test.js")], capture_output=True, text=True)
    assert done.returncode == 0, done.stdout[-4000:] + done.stderr[-2000:]


@needs_node
def test_the_points_of_the_two_figures_equal_their_csv(opened, tmp_path):
    path = tmp_path / "block.json"
    path.write_text(json.dumps(nowverif.build(opened.results)))
    script = """
const N = require(process.argv[1]), d = require(process.argv[2]);
const out = {star: [], rel: []};
for (const hz of ['wind', 'fog']) {
  for (const s of N.star(d, hz).series)
    for (const p of s.points) out.star.push({hazard: hz, series: s.id, lead: p.lead, n_cases: p.n, bss_vs_C: p.v});
  for (const s of N.relSeries(d, hz))
    for (const p of N.relPoints(d, hz, s))
      out.rel.push({hazard: hz, series: s, bin_lo: p.bin[0], bin_hi: p.bin[1], n: p.n, p_mean: p.x, o_freq: p.y,
                    ci_lo: p.lo, ci_hi: p.hi});
}
console.log(JSON.stringify(out));
"""
    done = subprocess.run([NODE, "-e", script, str(REPO / "awr/panel/web/js/nowverif.js"), str(path)],
                          capture_output=True, text=True, check=True)
    drawn = json.loads(done.stdout)
    star = {(r["hazard"], r["series"], r["lead"]): r for r in rows(opened, "star.csv")
            for r in [{**r, "lead": int(r["lead"])}]}
    assert len(drawn["star"]) == len(star) > 0
    for point in drawn["star"]:
        want = star[point["hazard"], point["series"], point["lead"]]
        assert same(point["n_cases"], want["n_cases"]) and same(point["bss_vs_C"], want["bss_vs_C"])
    written = {(r["hazard"], r["series"], float(r["bin_lo"])): r for r in rows(opened, "reliability.csv")
               if int(r["n"]) > 0}
    assert len(drawn["rel"]) == len(written) > 0
    for point in drawn["rel"]:
        want = written[point["hazard"], point["series"], point["bin_lo"]]
        for column in ("bin_hi", "n", "p_mean", "o_freq", "ci_lo", "ci_hi"):
            assert same(point[column], want[column]), (column, point, want)


def test_the_texts_say_plainly_that_there_are_no_results_yet():
    en, es = i18n.load("en"), i18n.load("es")
    assert en["nowverif.pending"] == "The closed test has not been opened: there are no 0-6 h results to show."
    assert es["nowverif.pending"] == "El test cerrado no se ha abierto: no hay resultados de 0 a 6 h que mostrar."

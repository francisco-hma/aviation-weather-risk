"""The GitHub Pages demo is prepared but not live: manual-only workflow, README link behind a flag, export that refuses private
content, and a CITATION.cff that agrees with pyproject."""
from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
import export_pages_demo as E  # noqa: E402
import render_readme as R  # noqa: E402


def test_demo_line_shows_the_link_only_when_pages_is_live():
    assert R.PAGES_LIVE is True, "v1.0: the README links the demo from the moment the repository is public and Pages is enabled"
    for lang in ("en", "es"):
        off, on = R.overview_demo(lang, live=False), R.overview_demo(lang, live=True)
        assert "http" not in off and R.PAGES_URL not in off
        assert f"({R.PAGES_URL})" in on and f"({R.PANEL_URL})" in on
    assert R.PAGES_URL == "https://francisco-hma.github.io/aviation-weather-risk/"
    for path in (R.README_ES, REPO / "README.md"):
        assert (R.PAGES_URL in path.read_text()) == R.PAGES_LIVE


def test_workflow_is_manual_only_and_publishes_the_demo_folder():
    text = (REPO / ".github" / "workflows" / "pages.yml").read_text()
    wf = yaml.safe_load(text)
    # by hand, or a push to the branch ``live`` (the daily panel; the branch does not exist until Francisco publishes the repository)
    assert list(wf[True]) == ["workflow_dispatch", "push"] and wf[True]["push"] == {"branches": ["live"]}, "on: (YAML reads the key «on» as True)"
    assert "git archive origin/live" in text and "docs/site/live" in text and "ref: main" in text
    steps = wf["jobs"]["deploy"]["steps"]
    uses = [s.get("uses", "") for s in steps]
    assert any(u.startswith("actions/upload-pages-artifact@") for u in uses) and any(u.startswith("actions/deploy-pages@") for u in uses)
    assert next(s for s in steps if s.get("uses", "").startswith("actions/upload-pages-artifact"))["with"]["path"] == "docs/site"
    assert "scripts/export_pages_demo.py" in text and "Settings > Pages" in text  # the manual steps are written in the header
    assert wf["permissions"] == {"contents": "read", "pages": "write", "id-token": "write"}


def make_site(tmp_path: Path, extra: dict[str, str] | None = None) -> Path:
    site = tmp_path / "panel_demo" / "site"
    (site / "assets").mkdir(parents=True)
    (site / "index.html").write_text("<html><body></body></html>")
    (site / "assets" / "app.css").write_text("body{}")
    (site / "data" / "days").mkdir(parents=True)
    (site / "data" / "days" / "index.js").write_text('AWR.data["days/index"]={"days":["20261202"],"latest":"20261202"};')
    (site / "data" / "days" / "20261202").mkdir()
    for name in ("meta", "surface", "upper"):
        (site / "data" / "days" / "20261202" / f"{name}.js").write_text(f'AWR.data["days/20261202/{name}"]={{"kind":"{name}"}};')
    for name, text in (extra or {}).items():
        (site / name).write_text(text)
    return site


def test_export_copies_a_clean_site_and_replaces_the_destination(tmp_path):
    site, dest = make_site(tmp_path), tmp_path / "dest"
    dest.mkdir()
    (dest / "stale.txt").write_text("old")
    n, size = E.export(site, dest, ctx=E.L.NO_OWNER_CHECK, problems=lambda ctx, src: [])
    assert n == 6 and size > 0 and (dest / "assets" / "app.css").is_file() and not (dest / "stale.txt").exists()
    html = (dest / "index.html").read_text()
    assert '<html data-static="2026-12-02"' in html and html.count("data-static") == 1  # the flag is written by the exporter, once
    assert "data-static" not in (site / "index.html").read_text()  # the source site is left alone


def test_export_refuses_a_site_without_a_latest_pass(tmp_path):
    site, dest = make_site(tmp_path), tmp_path / "dest"
    (site / "data" / "days" / "index.js").write_text("AWR.data={};")
    with pytest.raises(E.ExportRefusal, match="no latest pass"):
        E.export(site, dest, ctx=E.L.NO_OWNER_CHECK, problems=lambda ctx, src: [])


def test_export_refuses_on_a_panel_check_problem_and_leaves_the_destination(tmp_path):
    site, dest = make_site(tmp_path), tmp_path / "dest"
    dest.mkdir()
    (dest / "keep.txt").write_text("keep")
    with pytest.raises(E.ExportRefusal, match="boom"):
        E.export(site, dest, ctx=E.L.NO_OWNER_CHECK, problems=lambda ctx, src: ["boom"])
    assert (dest / "keep.txt").read_text() == "keep"
    with pytest.raises(E.ExportRefusal, match="not a panel site"):
        E.export(tmp_path / "nowhere", dest, ctx=E.L.NO_OWNER_CHECK, problems=lambda c, s: [])


def test_export_privacy_scan_finds_a_local_path_and_a_token(tmp_path):
    site = make_site(tmp_path, {"leak.js": 'var p="/Users/someone/x"; var t="ghp_' + "a" * 24 + '";'})
    ctx = E.make_ctx(site)
    bad = E.P.private_problems(ctx, E.files_of(site).items())
    assert len(bad) >= 2 and all("leak.js" in b for b in bad)


def test_the_published_demo_folder_is_private_clean_and_small():
    demo = REPO / "docs" / "site" / "panel"
    if not demo.is_dir():
        pytest.skip("docs/site/panel not exported")
    assert (demo / "index.html").is_file() and (demo / "data" / "static" / "i18n.js").is_file()
    html = (demo / "index.html").read_text()
    assert re.search(r'<html data-static="\d{4}-\d{2}-\d{2}" data-tabs="summary,airport,enroute,route,verification,how"', html)  # never published without saying it is a saved example
    assert 'rel="icon"' in html  # no favicon 404
    files = E.files_of(demo)
    assert sum(len(b) for b in files.values()) < 9e6  # the saved example: under 9 MB
    assert not any(r.startswith(("data/obs", "data/score", "data/nowcast")) for r in files)  # nothing of the sealed window
    from publish_live_panel import NO_OWNER_CHECK, public_problems
    assert public_problems(demo, ctx=NO_OWNER_CHECK) == []
    assert E.P.private_problems(E.make_ctx(demo), files.items()) == []


def test_citation_cff_agrees_with_pyproject():
    cff = yaml.safe_load((REPO / "CITATION.cff").read_text())
    proj = tomllib.loads((REPO / "pyproject.toml").read_text())["project"]
    assert cff["cff-version"] == "1.2.0" and cff["license"] == "MIT" and cff["version"] == proj["version"]
    assert cff["authors"] == [{"family-names": "Heras Martínez-Amo", "given-names": "Francisco"}]
    assert cff["repository-code"] == "https://github.com/francisco-hma/aviation-weather-risk"
    assert str(cff["date-released"]) == "2026-12-09" and "email" not in cff["authors"][0]


def test_export_default_destination_is_the_panel_folder_of_the_pages_site():
    assert E.DEFAULT_DEST == REPO / "docs" / "site" / "panel"


def test_re_export_leaves_the_landing_page_of_the_site_alone(tmp_path):
    site, dest = make_site(tmp_path), tmp_path / "site" / "panel"
    dest.mkdir(parents=True)
    (dest.parent / "index.html").write_text("<html>landing</html>")
    E.export(site, dest, ctx=E.L.NO_OWNER_CHECK, problems=lambda ctx, src: [])
    assert (dest.parent / "index.html").read_text() == "<html>landing</html>"


def test_the_flag_is_replaced_not_duplicated_when_the_exporter_runs_twice(tmp_path):
    site, dest = make_site(tmp_path), tmp_path / "dest"
    E.export(site, dest, ctx=E.L.NO_OWNER_CHECK, problems=lambda ctx, src: [])
    page = dest / "index.html"
    page.write_text(E.L.mark_html(page.read_text(), "static", "2026-12-09"))
    assert page.read_text().count("data-static") == 1 and page.read_text().count("data-tabs") == 1


def test_the_saved_example_holds_no_observation_score_or_nowcast(tmp_path):
    site = make_site(tmp_path, {"index.html": "<html><body></body></html>"})
    for rel in ("data/obs/LEMD", "data/score", "data/nowcast"):
        (site / rel).mkdir(parents=True)
    (site / "data" / "obs" / "LEMD" / "2026-12.js").write_text('AWR.data["obs/LEMD/2026-12"]={"wind":{}};')
    (site / "data" / "score" / "provisional.js").write_text('AWR.data["score/provisional"]={};')
    (site / "data" / "nowcast" / "latest.js").write_text('AWR.data["nowcast/latest"]={};')
    dest = tmp_path / "dest"
    E.export(site, dest, ctx=E.L.NO_OWNER_CHECK, problems=lambda ctx, src: [])
    held = {p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()}
    assert not any(r.startswith(("data/obs", "data/score", "data/nowcast")) for r in held)
    assert 'data-tabs="summary,airport,enroute,route,verification,how"' in (dest / "index.html").read_text()


def test_export_without_a_context_checks_the_receipts_owner_and_refuses_a_site_that_names_it(tmp_path, monkeypatch):
    site = make_site(tmp_path, {"assets/app.css": "/* by SomeOwner42 */"})
    monkeypatch.setattr(E.L.P, "_receipts_owners", lambda ctx: {"someowner42"})
    with pytest.raises(E.ExportRefusal, match="owner of the receipts repository"):
        E.export(site, tmp_path / "dest", problems=lambda ctx, src: [])  # no ctx: the exporter resolves ONE and uses it for the copy too
    assert not (tmp_path / "dest").exists()


def test_export_refuses_a_context_of_another_site(tmp_path):
    from types import SimpleNamespace
    site, other = make_site(tmp_path), tmp_path / "elsewhere" / "site"
    with pytest.raises(E.ExportRefusal, match="not of the source site"):
        E.export(site, tmp_path / "dest", ctx=SimpleNamespace(site=other), problems=lambda ctx, src: [])
    assert not (tmp_path / "dest").exists()


def test_export_refuses_a_stray_file_of_the_site(tmp_path):
    site = make_site(tmp_path, {"assets/private.txt": "private"})
    with pytest.raises(E.ExportRefusal, match="no part of the site"):
        E.export(site, tmp_path / "dest", ctx=E.L.NO_OWNER_CHECK, problems=lambda ctx, src: [])

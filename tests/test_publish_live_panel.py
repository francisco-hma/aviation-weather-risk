"""The public copies (saved example and daily panel): one filter, a check that finds what must not be there, and a publisher that is safe to repeat.

Everything runs on synthetic files: no real observation, score or pass is opened.  The git remote of the publisher tests is a bare repository in a
temporary folder.  The Chrome test opens a synthetic copy from disk and needs Chrome (skipped where it is not installed).
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
import publish_live_panel as L  # noqa: E402

from awr.panel import i18n, schema, site  # noqa: E402
from tests import panel_factory as pf  # noqa: E402

CHROME = next((p for p in ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", shutil.which("google-chrome") or "",
                           shutil.which("chromium") or "") if p and Path(p).exists()), None)
needs_chrome = pytest.mark.skipif(CHROME is None, reason="Chrome is not installed")
NO = L.NO_OWNER_CHECK  # these tests have no receipts repository: the owner check is skipped on purpose (and tested on its own below)


def copy(src, out, **kw):
    return L.public_copy(src, out, ctx=kw.pop("ctx", NO), **kw)


def check(root, **kw):
    return L.public_problems(root, ctx=kw.pop("ctx", NO))


def put(root: Path, rel: str, key: str | None, obj=None, text: str | None = None) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text if text is not None else schema.to_js(key, obj), encoding="utf-8")


def manifest_text(risk: str, day: str) -> str:
    return json.dumps({"risk": risk, "pass_date": day})


def put_meta(site: Path, day: str, risks=("wind",), **over) -> None:
    d = site / "data" / "days" / day
    meta = {"pass_date": day, "kind": "meta", "files": {n: L.rc.sha256_file(d / f"{n}.js") for n in ("surface", "upper")},
            "manifests": {r: hashlib.sha256(manifest_text(r, day).encode()).hexdigest() for r in risks}}
    put(site, f"data/days/{day}/meta.js", f"days/{day}/meta", {**meta, **over})


def make_site(tmp_path: Path, days=("20261226", "20261227", "20261228"), extra_files: dict[str, str] | None = None) -> Path:
    """A tiny panel site: the page, assets, fixed data, days, and everything that must NOT come out (observations, scores, 0-6 h, logs)."""
    s = tmp_path / "root" / "site"
    put(s, "index.html", None, text='<!doctype html><html lang="en"><head><title>x</title></head><body>{{x}}</body></html>')
    put(s, "assets/app.css", None, text="body{}")
    put(s, "assets/js/core.js", None, text="//")
    put(s, "assets/vendor/LICENSES.md", None, text="vendor licences")
    put(s, "data/static/i18n.js", "static/i18n", {"en": {"a": "b"}, "es": {"a": "b"}})
    put(s, "data/static/seals.js", "static/seals", {"cells": [{"cell": "LEBL|wind", "evidence": [{"opened": "2026-12-01", "n_cases": 3}]}]})
    put(s, "data/static/verification.js", "static/verification", {"blocks": [{"id": "prospective-coverage", "rows": [["day 8 of 322"]]}]})
    put(s, "data/days/index.js", "days/index", {"days": list(days), "latest": days[-1], "kind": "index", "schema": 1,
                                                "obs": {"LEMD": ["2026-12"]}, "lost": [{"pass_date": "20261220", "cause": "x"}]})
    for d in days:
        for name in ("surface", "upper"):
            put(s, f"data/days/{d}/{name}.js", f"days/{d}/{name}", {"pass_date": d, "kind": name})
        put_meta(s, d)
    put(s, "data/obs/LEMD/2026-12.js", "obs/LEMD/2026-12", {"wind": {"valid_times": ["2026-12-02T00:00:00Z"]}})
    put(s, "data/score/provisional.js", "score/provisional", {"day0": "2026-12-03", "rows": []})
    put(s, "data/nowcast/latest.js", "nowcast/latest", {"airports": {"LEMD": {"metar": {"text": "LEMD 2812 ..."}}}})
    put(s, "data/nowcast/sat/x.png", None, text="png")
    for rel, text in (extra_files or {}).items():
        put(s, rel, None, text=text)
    return s


# =========================================================================== one function, one filter
def test_the_copy_holds_only_the_whitelist_and_no_observation_score_nowcast_or_log(tmp_path):
    src, out = make_site(tmp_path), tmp_path / "out"
    n, size, latest = copy(src, out, mode="static")
    held = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
    assert latest == "20261228" and n == len(held)
    assert not any(r.startswith(("data/obs", "data/score", "data/nowcast", "log/")) for r in held)
    assert "data/static/verification.js" not in held  # the tables of the sealed window
    assert {"index.html", "data/days/index.js", "data/static/seals.js", "data/days/20261228/surface.js", "assets/vendor/LICENSES.md"} <= held
    _, idx = schema.from_js((out / "data/days/index.js").read_text())
    assert "obs" not in idx and "lost" not in idx and idx["days"] == ["20261226", "20261227", "20261228"] and idx["latest"] == "20261228"
    assert check(out) == []


def test_both_public_modes_write_their_own_flag_the_tabs_and_nothing_else(tmp_path):
    src = make_site(tmp_path)
    for mode in ("static", "public"):
        out = tmp_path / mode
        copy(src, out, mode=mode)
        html = (out / "index.html").read_text()
        other = "public" if mode == "static" else "static"
        assert f'data-{mode}="2026-12-28"' in html and f"data-{other}=" not in html
        assert 'data-tabs="summary,airport,flight,works"' in html
        for tab in ("nowcast", "history", "scoreboard"):
            assert tab not in re.search(r'data-tabs="([^"]*)"', html).group(1)
    assert "data-static" not in (src / "index.html").read_text() and "data-public" not in (src / "index.html").read_text()  # the source is not touched


def test_the_flag_is_replaced_never_duplicated():
    once = L.mark_html('<html lang="en">', "public", "2026-12-27")
    twice = L.mark_html(once, "public", "2026-12-28")
    assert twice.count("data-public") == 1 and 'data-public="2026-12-28"' in twice and twice.count("data-tabs") == 1


def test_days_kept_are_the_ones_asked_for_and_the_copy_is_replaced_whole(tmp_path):
    src, out = make_site(tmp_path), tmp_path / "out"
    (out / "data").mkdir(parents=True)
    (out / "data" / "old.js").write_text("old")
    copy(src, out, mode="public", days=["20261227", "20261228"])
    assert not (out / "data" / "old.js").exists()
    assert sorted(p.name for p in (out / "data" / "days").iterdir() if p.is_dir()) == ["20261227", "20261228"]


def test_a_refused_copy_leaves_the_destination_as_it_was(tmp_path):
    src = make_site(tmp_path)
    put(src, "assets/js/leak.js", None, text="var p='/Users/someone/data'")
    out = tmp_path / "out"
    out.mkdir()
    (out / "keep.txt").write_text("keep")
    with pytest.raises(L.PublicRefusal, match="leak.js"):
        copy(src, out, mode="public")
    assert (out / "keep.txt").read_text() == "keep" and not (tmp_path / "out.building").exists()


def test_size_limits_refuse_a_copy_that_is_too_big(tmp_path):
    src = make_site(tmp_path)
    put(src, "assets/vendor/LICENSES.md", None, text="x" * 3_000_000)
    with pytest.raises(L.PublicRefusal, match="over 2 MB"):
        copy(src, tmp_path / "out", mode="public", max_mb=2)


# =========================================================================== the check finds what is planted
@pytest.fixture()
def clean_copy(tmp_path):
    out = tmp_path / "clean"
    copy(make_site(tmp_path), out, mode="public")
    return out


@pytest.mark.parametrize("rel,text,why", [
    ("data/obs/LEMD/2026-12.js", None, "not a file of a public copy"),  # an observation file
    ("data/score/provisional.js", None, "not a file of a public copy"),  # a score file
    ("data/nowcast/sat/iberia.png", "png", "not a file of a public copy"),  # a satellite image
    ("data/nowcast/latest.js", None, "not a file of a public copy"),  # a 0-6 h emission
    ("log/panel.log", "x", "not a file of a public copy"),  # a log
    ("receipts/abc.json", "{}", "not a file of a public copy"),  # a receipt
    ("assets/js/paths.js", "var a='/Users/francisco/data'", "/Users/"),  # a local path
    ("assets/js/paths2.js", "var a='~/data/aviation-weather-risk'", "local path"),
    ("assets/js/tok.js", "var t='ghp_" + "a" * 30 + "'", "gh[pousr]_"),  # a token
])
def test_the_check_finds_a_planted_file_of_each_kind(clean_copy, rel, text, why):
    if text is None:
        put(clean_copy, rel, rel.removeprefix("data/").removesuffix(".js"), {"x": 1})
    else:
        put(clean_copy, rel, None, text=text)
    problems = check(clean_copy)
    assert problems and any(why in p for p in problems), problems


def test_the_check_finds_the_key_of_an_observation_and_a_late_date_on_an_observation_path(clean_copy):
    put(clean_copy, "data/static/metar.js", "static/metar", {"cells": {"LEBL": {"metar": "LEBL 281200Z 27010KT"}}})
    put(clean_copy, "data/static/dated.js", "static/dated", {"coverage": {"first_label": "2026-12-03"}})
    problems = check(clean_copy)
    assert any("static/metar.js" in p and "key of an observation" in p for p in problems)
    assert any("static/dated.js" in p and "sealed window" in p for p in problems)
    assert not any("seals.js" in p for p in problems)  # the date a closed test was opened is not an observation


def test_the_check_finds_the_observation_months_of_the_index_and_the_non_public_tabs(clean_copy):
    put(clean_copy, "data/days/index.js", "days/index", {"days": ["20261228"], "latest": "20261228", "obs": {"LEMD": ["2026-12"]}})
    page = clean_copy / "index.html"
    page.write_text(page.read_text().replace('data-tabs="', 'data-tabs="history,nowcast,'))
    problems = check(clean_copy)
    assert any("key of an observation" in p for p in problems) and any("are not public" in p for p in problems)


def test_the_check_finds_the_owner_of_the_receipts_repository_and_fails_closed_without_a_context(clean_copy, monkeypatch):
    from types import SimpleNamespace
    put(clean_copy, "assets/js/who.js", None, text="// by SomeOwner42")
    monkeypatch.setattr(L.P, "_receipts_owners", lambda ctx: {"someowner42"})
    assert any("owner" in p for p in check(clean_copy, ctx=SimpleNamespace(site=clean_copy)))
    assert not any("owner" in p for p in check(clean_copy))  # the explicit opt-out of the tests
    assert any("no context" in p for p in L.public_problems(clean_copy, ctx=None))  # no context at all: the check fails closed


def test_a_copy_without_a_context_is_refused(tmp_path):
    with pytest.raises(L.PublicRefusal, match="no context"):
        L.public_copy(make_site(tmp_path), tmp_path / "out", mode="public", ctx=None)
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("rel", ["assets/js/notes.js", "assets/private.txt", "assets/vendor/secret.txt", "extra.html"])
def test_a_stray_file_of_the_site_refuses_the_copy_it_is_not_dropped_silently(tmp_path, rel):
    src = make_site(tmp_path, extra_files={rel: "private notes"})
    with pytest.raises(L.PublicRefusal, match="no part of the site") as e:
        copy(src, tmp_path / "out", mode="public")
    assert rel in str(e.value) and not (tmp_path / "out").exists()


def test_the_check_flags_a_stray_file_under_assets_even_when_it_is_in_the_copy(clean_copy):
    put(clean_copy, "assets/private.txt", None, text="private notes")
    put(clean_copy, "assets/js/notes.js", None, text="//")
    problems = check(clean_copy)
    assert any("assets/private.txt: not a file of a public copy" in p for p in problems)
    assert any("assets/js/notes.js: not a file of a public copy" in p for p in problems)


def test_the_check_wants_the_flag_and_the_tabs(clean_copy):
    page = clean_copy / "index.html"
    page.write_text(re.sub(r' data-(?:public|tabs)="[^"]*"', "", page.read_text()))
    problems = check(clean_copy)
    assert any("no data-tabs" in p for p in problems) and any("no data-static or data-public" in p for p in problems)


# =========================================================================== the passes: no forecast without its receipt
def git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", *args], cwd=cwd, check=True,
                          capture_output=True, text=True).stdout.strip()


def make_receipts(tmp_path, days, *, stored=None, tamper=()):
    stored = tuple(days) if stored is None else stored
    repo = tmp_path / "receipts"
    (repo / "manifest" / "wind").mkdir(parents=True)
    git(repo, "init", "-q")
    for d in days:
        p = repo / "manifest" / "wind" / f"{d}.json"
        p.write_text(manifest_text("wind", d))
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", d)
        sha = git(repo, "rev-parse", "HEAD")
        if d in stored:
            (repo / "receipts").mkdir(exist_ok=True)
            (repo / "receipts" / f"{sha}.json").write_text(json.dumps({"manifest_path": f"manifest/wind/{d}.json", "manifest_sha256": L.rc.sha256_file(p),
                                                                         "entry": {}}))
        if d in tamper:
            p.write_text(json.dumps({"risk": "wind", "pass_date": d, "x": 1}))
    return repo


def test_receipt_ok_reads_the_stored_receipt_of_the_sealing_commit(tmp_path):
    repo = make_receipts(tmp_path, ["20261226", "20261227", "20261228"], stored=("20261226",), tamper=("20261227",))
    assert L.receipt_ok(repo, "wind", "20261226") == (True, "ok")
    assert L.receipt_ok(repo, "wind", "20261227")[0] is False and "differs" in L.receipt_ok(repo, "wind", "20261227")[1]
    assert "no push receipt" in L.receipt_ok(repo, "wind", "20261228")[1]
    assert "no sealed" in L.receipt_ok(repo, "wind", "20261230")[1]


def test_the_latest_pass_without_a_receipt_is_refused_and_an_older_one_is_left_out(tmp_path):
    site_dir = make_site(tmp_path)
    repo = make_receipts(tmp_path, ["20261226", "20261227", "20261228"], stored=("20261226", "20261228"))
    days, why = L.sealed_days(site_dir, repo)
    assert days == ["20261226", "20261228"] and any("20261227" in w for w in why)
    repo2 = make_receipts(tmp_path / "b", ["20261226", "20261227", "20261228"], stored=("20261226", "20261227"))
    days2, why2 = L.sealed_days(site_dir, repo2)
    assert days2 == [] and "20261228" in why2[0]


def test_a_pass_is_published_only_from_its_own_sealed_manifests(tmp_path):
    """What is asked for comes from the pass: every manifest it lists, the same bytes, and the files it was written with."""
    day = "20261228"
    site_dir, repo = make_site(tmp_path, days=(day,)), make_receipts(tmp_path, [day])
    assert L.pass_ok(site_dir, repo, day) == (True, "ok")
    for over, why in (({"manifests": {"wind": "0" * 64}}, "another manifest"), ({"manifests": {}}, "wind manifest"), ({"rehearsal": True}, "rehearsal"),
                      ({"manifests": None}, "does not say"), ({"files": {}}, "not the file"), ({"pass_date": "20261227"}, "its own")):
        put_meta(site_dir, day, **over)
        good, reason = L.pass_ok(site_dir, repo, day)
        assert not good and why in reason, (over, reason)
        assert L.sealed_days(site_dir, repo)[0] == []
    put_meta(site_dir, day, risks=("wind", "fog"))  # fog on the page, and no sealed fog manifest
    assert L.sealed_days(site_dir, repo)[0] == [] and "no sealed fog manifest" in L.pass_ok(site_dir, repo, day)[1]


def test_the_check_sees_an_observation_key_with_a_list_and_a_late_date_as_a_key(clean_copy):
    put(clean_copy, "data/static/metar.js", "static/metar", {"cells": {"LEBL": {"observations": ["x", "y"]}}})
    put(clean_copy, "data/static/perf.js", "static/perf", {"obs_by_day": {"2026-12-03": 1}})
    problems = check(clean_copy)
    assert any("static/metar.js" in p and "key of an observation" in p for p in problems)
    assert any("static/perf.js" in p and "sealed window" in p for p in problems)


def test_build_refuses_without_a_receipt_and_writes_nothing(tmp_path):
    site_dir = make_site(tmp_path)
    repo = make_receipts(tmp_path, ["20261226", "20261227", "20261228"], stored=())
    out = tmp_path / "out"
    with pytest.raises(L.PublicRefusal, match="no pass with its push receipt"):
        L.build(site_dir, out, ctx=NO, check_source=False, receipts_repo=repo)
    assert not out.exists()


def test_build_makes_the_copy_of_the_passes_that_have_their_receipt(tmp_path):
    site_dir = make_site(tmp_path)
    repo = make_receipts(tmp_path, ["20261226", "20261227", "20261228"])
    n, size, latest = L.build(site_dir, tmp_path / "out", ctx=NO, check_source=False, receipts_repo=repo)
    assert latest == "20261228" and (tmp_path / "out" / "data" / "days" / "20261226" / "surface.js").is_file() and size < L.MAX_MB_LIVE * 1e6


# =========================================================================== the publisher
@pytest.fixture()
def remote(tmp_path):
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    git(bare, "symbolic-ref", "HEAD", "refs/heads/main")
    return bare


def config(tmp_path, remote, branch="live", enabled=True):
    p = tmp_path / "live_panel.json"
    p.write_text(json.dumps({"enabled": enabled, "remote": str(remote), "branch": branch}))
    return p


def run(tmp_path, remote, site_dir, repo, *, dry=False, cfg=None):
    out: list[str] = []
    code = L.publish(src=site_dir, config_path=cfg or config(tmp_path, remote), dry_run=dry, ctx=NO, check_source=False, receipts_repo=repo,
                     cache_dir=tmp_path / "cache", say=out.append)
    return code, " ".join(out)


def heads(bare):
    return git(bare, "for-each-ref", "--format=%(refname)").split()


def test_without_the_config_file_publish_does_nothing_and_says_so(tmp_path, remote):
    code, said = run(tmp_path, remote, make_site(tmp_path), make_receipts(tmp_path, ["20261228"]), cfg=tmp_path / "absent.json")
    assert code == 0 and "disabled" in said and heads(remote) == []
    code, said = run(tmp_path, remote, make_site(tmp_path), make_receipts(tmp_path / "b", ["20261228"]), cfg=config(tmp_path, remote, enabled=False))
    assert code == 0 and "disabled" in said and heads(remote) == []


@pytest.mark.parametrize("branch", ["main", "master", "gh-pages", "live2"])
def test_any_branch_but_live_is_refused_and_main_is_never_pushed(tmp_path, remote, branch):
    code, said = run(tmp_path, remote, make_site(tmp_path), make_receipts(tmp_path, ["20261228"]), cfg=config(tmp_path, remote, branch=branch))
    assert code == 2 and "refused" in said and heads(remote) == []
    with pytest.raises(L.PublicRefusal):
        L.push_copy(tmp_path, str(remote), branch, "20261228", tmp_path)


def test_a_dry_run_builds_and_compares_but_pushes_nothing(tmp_path, remote):
    code, said = run(tmp_path, remote, make_site(tmp_path), make_receipts(tmp_path, ["20261226", "20261227", "20261228"]), dry=True)
    assert code == 0 and "dry run: would publish the pass 20261228" in said and heads(remote) == []


def test_publish_pushes_one_commit_and_the_same_pass_twice_is_nothing(tmp_path, remote):
    site_dir, repo = make_site(tmp_path), make_receipts(tmp_path, ["20261226", "20261227", "20261228"])
    code, said = run(tmp_path, remote, site_dir, repo)
    assert code == 0 and "published the pass 20261228" in said and heads(remote) == ["refs/heads/live"]
    first = git(remote, "rev-parse", "refs/heads/live")
    assert git(remote, "rev-list", "--count", "refs/heads/live") == "1"
    assert 'data-public="2026-12-28"' in git(remote, "show", "refs/heads/live:index.html")
    code, said = run(tmp_path, remote, site_dir, repo)
    assert code == 0 and "up to date" in said and git(remote, "rev-parse", "refs/heads/live") == first


def test_a_newer_pass_replaces_the_commit_and_the_repository_does_not_grow(tmp_path, remote):
    repo = make_receipts(tmp_path, ["20261226", "20261227", "20261228", "20261229"])
    assert run(tmp_path, remote, make_site(tmp_path), make_receipts(tmp_path / "r1", ["20261226", "20261227", "20261228"]))[0] == 0  # the day before
    site2 = make_site(tmp_path / "s2", days=("20261227", "20261228", "20261229"))
    code, said = run(tmp_path, remote, site2, repo)
    assert code == 0 and "published the pass 20261229" in said
    assert git(remote, "rev-list", "--count", "refs/heads/live") == "1"  # one commit: the old one is replaced
    assert 'data-public="2026-12-29"' in git(remote, "show", "refs/heads/live:index.html")
    tree = git(remote, "ls-tree", "-r", "--name-only", "refs/heads/live").split("\n")
    assert not any(t.startswith(("data/obs", "data/score", "data/nowcast")) for t in tree) and "data/days/20261226/surface.js" not in tree


def test_an_older_pass_never_replaces_a_newer_one(tmp_path, remote):
    repo = make_receipts(tmp_path, ["20261226", "20261227", "20261228", "20261229"])
    assert run(tmp_path, remote, make_site(tmp_path / "s", days=("20261227", "20261228", "20261229")), repo)[0] == 0
    code, said = run(tmp_path, remote, make_site(tmp_path), repo)
    assert code == 0 and "up to date" in said and 'data-public="2026-12-29"' in git(remote, "show", "refs/heads/live:index.html")


def test_no_network_is_an_exit_code_and_a_log_line(tmp_path):
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({"enabled": True, "remote": str(tmp_path / "does-not-exist.git"), "branch": "live"}))
    code, said = run(tmp_path, tmp_path, make_site(tmp_path), make_receipts(tmp_path, ["20261226", "20261227", "20261228"]), cfg=cfg)
    assert code == 3 and "no network" in said
    assert "no network" in (tmp_path / "cache" / "live_panel.log").read_text()


def test_less_than_2_gb_free_is_refused(tmp_path, remote, monkeypatch):
    monkeypatch.setattr(L.shutil, "disk_usage", lambda p: type("U", (), {"free": 1.5e9})())
    code, said = run(tmp_path, remote, make_site(tmp_path), make_receipts(tmp_path, ["20261228"]))
    assert code == 2 and "1.5 GB free" in said and heads(remote) == []


def test_a_second_run_while_one_holds_the_lock_does_nothing(tmp_path, remote):
    import fcntl
    (tmp_path / "cache").mkdir()
    with open(tmp_path / "cache" / "live_panel.lock", "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        code, said = run(tmp_path, remote, make_site(tmp_path), make_receipts(tmp_path, ["20261228"]))
    assert code == 4 and "lock" in said and heads(remote) == []


def test_a_refused_build_pushes_nothing_and_leaves_no_half_copy(tmp_path, remote):
    site_dir = make_site(tmp_path, extra_files={"assets/js/leak.js": "var a='/Users/x'"})
    code, said = run(tmp_path, remote, site_dir, make_receipts(tmp_path, ["20261226", "20261227", "20261228"]))
    assert code == 2 and "refused" in said and heads(remote) == []
    assert not [p for p in (tmp_path / "cache").glob("awr_live_*")]


# =========================================================================== the page in a browser
def _dump(out: Path, fragment: str, tmp: Path) -> str:
    cmd = [CHROME, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={tmp / 'chrome'}", "--use-mock-keychain", "--window-size=1280,900",
           "--virtual-time-budget=20000", "--dump-dom", f"file://{out}/index.html#{fragment}&map=0"]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
    assert 'data-ready="1"' in r.stdout and 'data-errors="0"' in r.stdout, r.stdout[-500:]
    return r.stdout


@pytest.fixture(scope="module")
def synthetic_public(tmp_path_factory):
    root = tmp_path_factory.mktemp("pub")
    day = pf.make_day(root / "inputs")
    src = root / "site"
    site.write_site(src, pf.site_files(day))
    out = root / "copy"
    copy(src, out, mode="public")
    return out, root


def _text(dom: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", dom))


@needs_chrome
@pytest.mark.parametrize("lang,fresh,old", [("en", "Forecast issued on {d}. Student project, not for flight planning.", "Last forecast: 15 December 2026, not updated since."),
                                            ("es", "Pronóstico emitido el {d}. Proyecto de estudiante, no sirve para planificar vuelos.",
                                             "Último pronóstico: 15 de diciembre de 2026, sin actualizar desde entonces.")])
def test_the_daily_copy_says_when_it_was_issued_and_when_it_is_old(synthetic_public, tmp_path, lang, fresh, old):
    out, root = synthetic_public
    dom = _dump(out, f"s=summary&l={lang}", tmp_path)
    text = _text(dom)
    assert old in text  # the synthetic pass is of 15 December: far more than 36 h old at viewing time
    assert 'href="../index.html"' in dom
    today = datetime.now(UTC)
    copy = tmp_path / "today"
    shutil.copytree(out, copy)
    page = copy / "index.html"
    page.write_text(re.sub(r'data-public="[^"]*"', f'data-public="{today:%Y-%m-%d}"', page.read_text()))
    months = {"en": ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"],
              "es": ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]}[lang]
    date = f"{today.day} {months[today.month - 1]} {today.year}" if lang == "en" else f"{today.day} de {months[today.month - 1]} de {today.year}"
    assert fresh.format(d=date) in _text(_dump(copy, f"s=summary&l={lang}", tmp_path))


@needs_chrome
def test_the_daily_copy_has_only_its_tabs_opens_at_plus_36_and_names_the_cities(synthetic_public, tmp_path):
    out, _ = synthetic_public
    dom = _dump(out, "s=summary&l=en", tmp_path)
    tabs = re.findall(r'role="tab"[^>]*data-screen="([a-z]+)"', dom)
    assert tabs == ["summary", "airport", "flight", "works"]
    assert "+36 h" in _text(dom)  # the opening hour: noon tomorrow
    assert 'class="apcity"' in dom and 'class="apcode"' in dom  # the city first, the code small
    hist = _dump(out, "s=history&l=en", tmp_path)  # a link to a tab that is not in the copy falls back to the summary
    assert 'class="summary"' in hist and 'class="history"' not in hist
    es = _dump(out, "s=airport&ap=LEBL&l=es", tmp_path)
    assert i18n.load("es")["app.static.model"] in _text(es) and "aip_" not in es  # the same notice as the saved example, and no internal identifier


def test_git_signs_in_with_the_github_cli(tmp_path):
    """The system configuration is off, so without this helper a push to GitHub cannot sign in."""
    assert L.git(tmp_path, "config", "--get-all", "credential.helper").stdout.strip().splitlines()[-1] == "!gh auth git-credential"


def test_the_page_is_rebuilt_after_a_push_and_asked_again_if_that_failed(tmp_path, monkeypatch):
    calls, ok = [], [1, 0]
    monkeypatch.setattr(L.subprocess, "run", lambda cmd, **k: calls.append(cmd) or type("R", (), {"returncode": ok.pop(0)})())
    pending, lp, url = tmp_path / "p", tmp_path / "log", "https://github.com/a-b/c.d.git"
    assert L.settle(url, pending, lp, print) == 0 and not calls  # nothing waiting: GitHub is not asked
    pending.write_text("20261228")
    assert L.settle(url, pending, lp, print) == 3 and pending.exists()  # refused: it stays waiting
    assert L.settle(url, pending, lp, print) == 0 and not pending.exists()
    assert calls[1] == ["gh", "workflow", "run", "pages.yml", "-R", "a-b/c.d", "--ref", "main"]
    assert L.deploy(str(tmp_path)) and len(calls) == 2  # a remote that is not GitHub has no page

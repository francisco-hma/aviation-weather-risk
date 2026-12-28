"""Phase 8, T15 (plan 8.4): the upper air at 06, 12 and 18 UTC.  Synthetic GEFS and products only; nothing touches the network.

The 00 UTC run must not change: the hash of ``GOLDEN_00`` was computed with the code of the base commit (57787dd)."""
from __future__ import annotations

import hashlib
import json
import os
import plistlib
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from test_panel_cli import DAY, World, panel, tree
from test_panel_upper import make_fetch

from awr.panel import schema as sch
from awr.panel import upper_display as ud
from awr.panel import upper_site
from awr.upper import gefs

REPO = Path(__file__).resolve().parents[1]
WEB = REPO / "awr" / "panel" / "web" / "js"
GOLDEN_00 = "0370d54e1f4fb4057f6f9465cf85969f3af2cef38517e97e2025aafa39cc9bc3"
META_00 = ["contrail_leads", "contrails_model", "contrails_status", "domain", "fields", "init_time", "inputs_sha256", "kind",
           "lead_set", "leads", "schema", "thresholds", "upper_schema_version", "verified_range_h"]
N = 39 * 53
LABEL = "refresh {} UTC: display only; verification refers to the 00 UTC run"


# =========================================================================== synthetic products
def frame(leads, k: int = 0) -> pd.DataFrame:
    """Products with integer arithmetic only (the same bytes everywhere); ``k`` makes two runs differ."""
    rows = []

    def add(lead, risk, level, unit, j):
        values = ((np.arange(N) * 7 + j + k) % 101).astype("float32") / np.float32(100)
        rows.append({"lead_h": lead, "risk": risk, "unit": unit, "level": level, "verified": bool(24 <= lead <= 48), "values": values})

    for lead in leads:
        add(lead, "icing", 100, "FL", lead)
        add(lead, "turbulence", 300, "FL", lead + 1)
        add(lead, "wind_u", 300, "FL", lead + 2)
        add(lead, "wind_v", 300, "FL", lead + 3)
        if lead in (24, 36):
            add(lead, "contrails", 250, "hPa", lead + 4)
    return pd.DataFrame(rows)


def meta(cycle: int = 0, day: str = DAY) -> dict:
    out = {"init_time": f"{day[:4]}-{day[4:6]}-{day[6:]}T{cycle:02d}:00:00Z", "domain": ud.DOMAIN,
           "thresholds": {"icing": 0.3, "turbulence": 0.07}}
    return {**out, "cycle": cycle} if cycle else out


def run00():
    return frame(range(6, 73, 6)), meta()


def refresh(cycle: int):
    return frame((24, 30, 36, 42, 48), k=cycle), meta(cycle)


def layer(up, risk, lead):
    return next(ly for ly in up["layers"] if ly["risk"] == risk and ly["lead_h"] == lead)


# =========================================================================== the extraction: cycle as a parameter
@pytest.fixture
def short(monkeypatch):
    monkeypatch.setattr(ud, "LEADS_L48", (24, 30, 36))
    return dict(members=range(4), workers=2, min_members=3, cells=ud.display_cells()[::97], guard=lambda root: {})


def test_a_refresh_run_is_written_under_its_date_and_cycle(tmp_path, short):
    inits: list = []
    base = make_fetch()

    def fetch(init, *a, **kw):
        inits.append(init)
        return base(init, *a, **kw)

    rep = ud.run_day(datetime(2026, 12, 15, 6), tmp_path, fetch=fetch, **short)
    out = tmp_path / "upper" / "20261215_06"
    assert sorted(p.name for p in out.iterdir()) == ["measure.json", "products.parquet"]
    assert not (tmp_path / "upper" / "20261215").exists() and not (tmp_path / "work" / "upper_20261215_06").exists()
    assert {i.hour for i in inits} == {6}
    df, md = ud.read_products(out / "products.parquet")
    assert md["cycle"] == 6 and md["init_time"] == "2026-12-15T06:00:00Z" and md["leads"] == [24, 30, 36]
    assert rep["plan"] == {"set": "L48", "leads": [24, 30, 36], "budget_min": 40.0}
    assert set(df["valid_time"]) == {pd.Timestamp("2026-12-15T06:00Z") + pd.Timedelta(hours=h) for h in (24, 30, 36)}
    assert [m for _, m in ud.read_refreshes(tmp_path, "20261215")] == [md]


def test_only_the_four_cycles_of_gefs_are_accepted(tmp_path, short):
    with pytest.raises(ValueError, match="00, 06, 12 or 18"):
        ud.run_day(datetime(2026, 12, 15, 3), tmp_path, fetch=make_fetch(), **short)


def test_the_00_run_keeps_its_name_metadata_and_budget(tmp_path, short):
    rep = ud.run_day(datetime(2026, 12, 15), tmp_path, p2_full=False, fetch=make_fetch(), **short)
    _, md = ud.read_products(tmp_path / "upper" / "20261215" / "products.parquet")
    assert sorted(md) == META_00 and rep["plan"]["budget_min"] == ud.BUDGET_MIN == 150.0
    assert ud.read_refreshes(tmp_path, "20261215") == []


def test_a_cycle_over_40_minutes_is_not_published_and_leaves_nothing(tmp_path, short):
    ud.run_day(datetime(2026, 12, 15, 6), tmp_path, fetch=make_fetch(), **short)
    before = tree(tmp_path / "upper")
    t = iter(range(0, 100_000, 500))  # every look at the clock is 500 s later
    with pytest.raises(ud.OverBudget, match="40"):
        ud.run_day(datetime(2026, 12, 15, 12), tmp_path, fetch=make_fetch(), clock=lambda: next(t), **short)
    assert tree(tmp_path / "upper") == before and not (tmp_path / "work" / "upper_20261215_12").exists()


def test_an_incomplete_cycle_is_not_published_and_leaves_nothing(tmp_path, short):
    with pytest.raises(ud.IncompleteCycle):
        ud.run_day(datetime(2026, 12, 15, 12), tmp_path, fetch=make_fetch(fail_lead=36), **short)
    assert not (tmp_path / "upper").exists() and not (tmp_path / "work" / "upper_20261215_12").exists()


def test_a_cycle_is_ready_when_the_last_member_has_the_last_lead_in_both_files():
    asked: list = []

    def read_idx(key):
        asked.append(key)
        if "pgrb2bp5" in key and "/18/" in key:
            raise FileNotFoundError(key)

    assert ud.cycle_ready(datetime(2026, 12, 15, 12), read_idx)
    assert not ud.cycle_ready(datetime(2026, 12, 15, 18), read_idx)
    assert asked[0] == gefs.file_key(datetime(2026, 12, 15, 12), 30, 48, "a")


# =========================================================================== the site file
def test_the_file_of_the_00_run_alone_is_the_one_of_the_base_commit():
    up = upper_site.build_upper(*run00(), DAY)
    assert hashlib.sha256(sch.to_js(f"days/{DAY}/upper", up).encode()).hexdigest() == GOLDEN_00
    assert upper_site.build_upper(*run00(), DAY, []) == up


def test_each_valid_hour_is_served_by_the_last_complete_run():
    only00 = upper_site.build_upper(*run00(), DAY)
    up = upper_site.build_upper(*run00(), DAY, [refresh(12), refresh(6)])  # the order given does not matter
    got = {ly["lead_h"]: ly.get("refresh") for ly in up["layers"] if ly["risk"] == "icing"}  # hours from 00 UTC
    assert got == {6: None, 12: None, 18: None, 24: None, 30: 6, 36: 12, 42: 12, 48: 12, 54: 12, 60: 12, 66: None, 72: None}
    assert {w["lead_h"]: w.get("refresh") for w in up["winds"]} == got
    # contrails keep their own leads (24 and 36 h of each run), at the hour from 00 UTC
    assert {ly["lead_h"]: ly.get("refresh") for ly in up["layers"] if ly["risk"] == "contrails"} == {24: None, 30: 6, 36: 12,
                                                                                                   42: 6, 48: 12}
    # the 06 run's +30 h is 36 h from 00 UTC, replaced by the 12 run's +24 h
    want = sch.encode_pct(frame((24,), k=12).iloc[0]["values"].reshape(39, 53))
    assert layer(up, "icing", 36)["grid"] == want and layer(up, "icing", 36)["verified"] is False
    assert layer(up, "icing", 24) == layer(only00, "icing", 24) and layer(up, "icing", 24)["verified"] is True
    assert up["init_time"] == only00["init_time"] and up["zones"] != only00["zones"]


@pytest.mark.parametrize("change", [{"init_time": "2026-12-16T06:00:00Z"}, {"thresholds": {"icing": 0.5, "turbulence": 0.07}},
                                    {"contrails_model": {"sha256": "0" * 64}}])
def test_a_refresh_of_another_day_or_another_definition_is_refused(change):
    df, md = refresh(6)
    with pytest.raises(upper_site.UpperSiteError):
        upper_site.build_upper(*run00(), DAY, [(df, {**md, **change})])


def test_the_schema_never_shows_a_refresh_layer_as_verified():
    up = upper_site.build_upper(*run00(), DAY, [refresh(6)])
    layer(up, "icing", 30)["verified"] = True
    with pytest.raises(sch.PanelSchemaError, match="00 UTC"):
        sch.validate("upper", up)


# =========================================================================== the command
def write_run(root: Path, cycle: int, day: str = DAY) -> None:
    df, md = refresh(cycle)
    init = pd.Timestamp(md["init_time"])
    rows = [{**r, "init_time": init, "valid_time": init + pd.Timedelta(hours=r["lead_h"]), "n_members": 31} for r in df.to_dict("records")]
    base = ud.read_products(_products00(root, day))[1]
    ud._atomic_write(ud._table(rows, {**base, "init_time": md["init_time"], "cycle": cycle}), root / "upper" / f"{day}_{cycle:02d}" / "products.parquet")


def _products00(root: Path, day: str) -> Path:
    own = root / "upper" / day / "products.parquet"
    return own if own.is_file() else root.parent / "upper" / day / "products.parquet"  # measure mode writes under <root>/measure


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A day already published by the 00 UTC run; the extraction of a refresh is replaced by synthetic products."""
    w = World(tmp_path)
    w.products()
    assert w.cli("build", "--date", DAY) == 0
    w.calls, w.fail, w.ready = [], None, {6, 12, 18}

    def run_day(init, root, *, workers=3, **kw):
        w.calls.append((init.hour, workers, Path(root)))
        if w.fail:
            raise w.fail
        write_run(Path(root), init.hour)
        return {"total_seconds_this_run": 61.0, "peak_rss_mb": 321.0, "download_gb": 1.1}

    monkeypatch.setattr(ud, "run_day", run_day)
    monkeypatch.setattr(ud, "cycle_ready", lambda init, *a: init.hour in w.ready)
    return w


def log_of(w) -> list[dict]:
    p = w.root / "log" / "upper_refresh.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines()] if p.is_file() else []


def published(w) -> set:
    up = panel.read_key(w.ctx(), f"days/{DAY}/upper")
    return {ly["refresh"] for ly in up["layers"] if "refresh" in ly}


def test_refresh_publishes_the_latest_ready_cycle_and_the_site_stays_consistent(world):
    surface = (world.site / "data" / "days" / DAY / "surface.js").read_bytes()
    products00 = (world.root / "upper" / DAY / "products.parquet").read_bytes()
    assert world.cli("refresh", now="2026-12-15T16:20:00Z") == 0
    assert world.calls == [(12, 2, world.root)] and published(world) == {12}
    assert (world.site / "data" / "days" / DAY / "surface.js").read_bytes() == surface
    assert (world.root / "upper" / DAY / "products.parquet").read_bytes() == products00
    assert not [p for p in panel.check_site(world.ctx()) if "upper" in p or "meta" in p]
    row = log_of(world)[-1]
    assert (row["status"], row["cycle"], row["seconds"], row["peak_rss_mb"], row["within_budget"], row["within_ram"]) == \
        ("published", 12, 61.0, 321.0, True, True)
    assert world.cli("refresh", now="2026-12-15T17:20:00Z") == 0
    assert len(world.calls) == 1 and len(log_of(world)) == 1  # already published: nothing is fetched
    # a forced rebuild of the day keeps the refresh
    assert world.cli("build", "--date", DAY, "--force") == 0 and published(world) == {12}


@pytest.mark.parametrize("error,status", [(ud.OverBudget("over 40 min"), "over budget"), (ud.IncompleteCycle("lead 36"), "incomplete"),
                                          (ud.ResourceError("1.2 GB"), "refused")])
def test_a_cycle_that_fails_leaves_the_previous_one(world, error, status):
    assert world.cli("refresh", "--cycle", "6", now="2026-12-15T10:20:00Z") == 0
    before = tree(world.site)
    world.fail = error
    assert world.cli("refresh", now="2026-12-15T16:20:00Z") == 0
    assert tree(world.site) == before and published(world) == {6} and log_of(world)[-1]["status"] == status
    world.fail = None
    assert world.cli("refresh", now="2026-12-15T17:20:00Z") == 0
    # a cycle over the budget is not tried again; the others are
    assert published(world) == ({6} if status == "over budget" else {6, 12})


def test_measure_mode_records_duration_and_memory_and_publishes_nothing(world):
    before = tree(world.site)
    assert world.cli("refresh", "--measure", now="2026-12-15T16:20:00Z") == 0
    assert tree(world.site) == before and not (world.root / "upper" / f"{DAY}_12").exists() and not (world.root / "measure").exists()
    assert (log_of(world)[-1]["status"], log_of(world)[-1]["measure"]) == ("measured", True)
    assert world.cli("refresh", "--measure", now="2026-12-15T17:20:00Z") == 0 and len(world.calls) == 1


def test_refresh_waits_for_the_00_run_and_for_the_cycle(world):
    world.ready = set()
    assert world.cli("refresh", now="2026-12-15T16:20:00Z") == 0 and world.calls == []
    world.ready = {6}
    assert world.cli("refresh", now="2026-12-16T10:20:00Z") == 0 and world.calls == []  # the 16th has no 00 UTC panel yet
    shutil.rmtree(world.root / "upper" / DAY)
    assert world.cli("refresh", now="2026-12-15T10:20:00Z") == 0 and world.calls == [] and log_of(world) == []


def test_refresh_does_not_start_while_the_panel_holds_the_lock(world, capsys):
    with panel.panel_lock(world.root):
        assert world.cli("refresh", now="2026-12-15T16:20:00Z") == 0
    assert world.calls == [] and "another panel job" in capsys.readouterr().err


# =========================================================================== the page and the template
@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_page_labels_a_file_with_a_refresh():
    script = """
      require(process.argv[1] + '/core.js');
      const UP = require(process.argv[1] + '/enroute.js');
      console.log(JSON.stringify([UP.refreshNote({layers: [{refresh: 6}, {}], winds: [{refresh: 12}]}), UP.refreshNote({layers: [{}], winds: []})]));
    """
    r = subprocess.run([shutil.which("node"), "-e", script, str(WEB)], capture_output=True, text=True, check=True)
    assert json.loads(r.stdout) == [LABEL.format(12), None]
    for name in ("enroute.js", "summary.js"):
        assert "refreshNote(" in (WEB / name).read_text()


def test_the_launchd_template_runs_the_refresh_and_is_only_a_template():
    p = REPO / "scripts" / "launchd" / "com.francisco.awr-upper-refresh.plist"
    d = plistlib.loads(p.read_bytes())
    assert d["Label"] == "com.francisco.awr-upper-refresh"
    assert d["ProgramArguments"][-3:] == ["__PYTHON__", "__REPO__/scripts/phase7_panel.py", "refresh"]
    assert d["StartCalendarInterval"] == {"Minute": 20} and "/Users/" not in p.read_text()
    assert d["EnvironmentVariables"]["AWR_DATA_DIR"] == "__DATA_DIR__"


# =========================================================================== review round 1: deadline and atomic publication
def test_a_cycle_that_runs_out_of_time_while_the_product_is_written_is_not_published(tmp_path, short, monkeypatch):
    now, write = [0.0], ud._atomic_write

    def slow(table, path):
        write(table, path)
        if path.name == "products.parquet":
            now[0] = 2401.0  # the last lead was in time; writing the product was not

    monkeypatch.setattr(ud, "_atomic_write", slow)
    with pytest.raises(ud.OverBudget):
        ud.run_day(datetime(2026, 12, 15, 6), tmp_path, fetch=make_fetch(), clock=lambda: now[0], **short)
    assert not (tmp_path / "upper" / "20261215_06").exists() and not (tmp_path / "work" / "upper_20261215_06").exists()


def test_a_product_left_without_its_measure_is_made_again(tmp_path, short):
    init = datetime(2026, 12, 15, 6)
    ud.run_day(init, tmp_path, fetch=make_fetch(), **short)
    (tmp_path / "upper" / "20261215_06" / "measure.json").unlink()
    assert ud.run_day(init, tmp_path, fetch=make_fetch(), **short)["leads"] == [24, 30, 36]


HANG = """
import importlib.util, sys, time
spec = importlib.util.spec_from_file_location("panel_hang", sys.argv[1])
panel = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = panel
spec.loader.exec_module(panel)
from awr.panel import upper_display as ud
ud.REFRESH_BUDGET_MIN = 1 / 60  # one second
ud.cycle_ready = lambda init, *a: True
def hang(init, root, **kw):
    (root / "work" / f"upper_{init:%Y%m%d_%H}").mkdir(parents=True)
    time.sleep(60)  # a download that never ends
ud.run_day = hang
raise SystemExit(panel.main(sys.argv[2:]))
"""


def test_the_deadline_ends_a_hung_refresh_and_frees_the_lock(world):
    before = tree(world.site)
    args = ["--root", str(world.root), "--live", str(world.paths.live), "--receipts", str(world.paths.receipts),
            "--results", str(world.paths.results), "--now", "2026-12-15T16:20:00Z", "--synthetic", "refresh"]
    r = subprocess.run([sys.executable, "-c", HANG, str(REPO / "scripts" / "phase7_panel.py"), *args], capture_output=True,
                       text=True, timeout=45)
    assert r.returncode == panel.EXIT_DEADLINE, r.stdout + r.stderr
    with panel.panel_lock(world.root):
        pass
    assert tree(world.site) == before and not (world.root / "work" / f"upper_{DAY}_12").exists()
    row = log_of(world)[-1]
    assert (row["status"], row["cycle"], row["within_budget"]) == ("over budget", 12, False)
    assert world.cli("refresh", now="2026-12-15T17:20:00Z") == 0 and world.calls == []  # not tried again


def changed(before: dict, after: dict) -> set:
    return {k for k in before.keys() | after.keys() if before.get(k) != after.get(k)}


def test_publishing_replaces_only_the_upper_file_and_then_its_meta(world, monkeypatch):
    before, order, replace = tree(world.site), [], os.replace

    def spy(src, dst):
        order.append(Path(dst).name)
        replace(src, dst)

    monkeypatch.setattr(os, "replace", spy)
    assert world.cli("refresh", now="2026-12-15T16:20:00Z") == 0
    assert changed(before, tree(world.site)) == {f"data/days/{DAY}/upper.js", f"data/days/{DAY}/meta.js"}
    assert order[-2:] == ["upper.js", "meta.js"] and not (world.root / "publish_tmp").exists()


def test_a_failure_between_the_two_files_leaves_the_site_as_it_was(world, monkeypatch):
    before, replace = tree(world.site), os.replace

    def broken(src, dst):
        if Path(dst).name == "meta.js" and "restore" not in Path(src).name:
            raise OSError("disk full")
        replace(src, dst)

    monkeypatch.setattr(os, "replace", broken)
    assert world.cli("refresh", now="2026-12-15T16:20:00Z") == 1
    assert tree(world.site) == before and log_of(world)[-1]["status"] == "failed"
    monkeypatch.setattr(os, "replace", replace)
    assert world.cli("refresh", now="2026-12-15T17:20:00Z") == 0 and published(world) == {12}


def test_an_old_meta_left_by_a_killed_process_is_repaired_by_the_next_run(world):
    meta_js = world.site / "data" / "days" / DAY / "meta.js"
    old = meta_js.read_bytes()
    assert world.cli("refresh", now="2026-12-15T16:20:00Z") == 0
    new = meta_js.read_bytes()
    meta_js.write_bytes(old)
    assert world.cli("refresh", now="2026-12-15T17:20:00Z") == 0
    assert meta_js.read_bytes() == new


def test_an_old_page_is_brought_up_to_date_whole_not_two_files(world):
    from awr.panel import site

    assets = [world.site / "index.html", world.site / "assets" / "app.css", *(world.site / "assets" / "js" / f"{n}.js" for n in site.js_files())]
    (world.site / "assets" / "js" / "enroute.js").write_text("// the page of an earlier version")
    (world.site / "assets" / "app.css").write_text("/* old */")
    (world.site / "index.html").write_text("<!-- old -->")
    (world.site / "assets" / "js" / "core.js").write_text("// old core")
    texts = world.site / "data" / "static" / "i18n.js"
    texts_before = texts.read_bytes()
    texts.write_text("// old texts")
    assert world.cli("refresh", now="2026-12-15T16:20:00Z") == 0
    want = {"index.html": site.index_html().encode(), "assets/app.css": site.app_css().encode()}
    want.update({f"assets/js/{n}.js": (WEB / f"{n}.js").read_bytes() for n in site.js_files()})
    for rel, data in want.items():
        assert (world.site / rel).read_bytes() == data, rel
    assert texts.read_bytes() == texts_before  # the same bytes the daily build writes
    assert len(assets) == len(want)

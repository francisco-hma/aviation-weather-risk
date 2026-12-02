"""Phase 7 panel, T6: the provisional scoreboard (E-4) (plan 3.6, 5.4 tests 2 and 3, 8.1; answers P4 and P5).

Brier against a hand calculation, the minimum sample (no BSS below 20 events and 20 non-events), one file per arm the page can
show, day 0 and rehearsal passes left out, and the isolation: the module imports nothing of the evaluator and writes
nothing with the receipts and ``results/`` read-only.
"""
import ast
import hashlib
import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import panel_factory as fac  # tests/panel_factory.py: the synthetic day (tests/ is on sys.path)
import pytest

from awr.panel import inputs as pin
from awr.panel import observed as ob
from awr.panel import schema as sch
from awr.panel import scoreboard as sb
from awr.panel import surface as sf
from awr.prospective_common import REPO

PASSES = [f"202612{d:02d}" for d in range(3, 16)]  # 13 passes from day 0 (2026-12-03)
BEFORE_DAY0 = "20261202"
REHEARSAL = "20261216"
FORBIDDEN = ("awr.prospective_eval", "awr.prospective_blind", "awr.m4_entry", "awr.custody", "awr.receipts")


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("a panel test touched the network")
    monkeypatch.setattr(socket.socket, "connect", boom)


# --------------------------------------------------------------------------- the labels the tests decide
def wind_label(t: pd.Timestamp) -> float:
    return np.nan if t.day == 7 else float((t.hour // 3 + t.day) % 4 == 0)


def fog_label(night: pd.Timestamp) -> float:
    return np.nan if night.day == 5 else float(night.day % 3 == 0)


def fake_wind_observed(icao, metar, times, event_ids=None, asof=None, assignment=None):
    t = pd.DatetimeIndex(times)
    return pd.DataFrame({"valid_time": t, event_ids[0]: [wind_label(x) for x in t]})


def fake_fog_observed(icao, metar, nights, event_ids=None, asof=None):
    n = pd.DatetimeIndex(nights)
    return pd.DataFrame({"night": n, event_ids[0]: [fog_label(x) for x in n]})


def write_metar_half_hourly(live: Path, first_pass: str, hours_after: int, seed: int = 3) -> None:
    """Half-hourly reports (the window (t - 3 h, t] needs 4 or more; the factory's hourly METAR gives 3): wind and text."""
    rng = np.random.default_rng(seed)
    t = pd.date_range(pd.Timestamp(first_pass, tz="UTC") - pd.Timedelta(hours=48),
                      pd.Timestamp(first_pass, tz="UTC") + pd.Timedelta(hours=hours_after), freq="30min")
    for icao in sch.AIRPORTS:
        sk = rng.integers(0, 30, len(t)).astype(np.float32)
        vis = rng.choice([600, 3000, 9999], len(t))
        df = pd.DataFrame({
            "valid": t.astype("datetime64[us, UTC]"), "drct": (rng.integers(1, 37, len(t)) * 10).astype(np.float32),
            "sknt": sk, "gust": np.where(sk > 15, sk + 8, np.nan).astype(np.float32), "vsby": vis.astype(np.float32),
            "is_vrb": np.zeros(len(t), dtype=bool),
            "metar": [f"{icao} {x:%d%H%M}Z 18{int(s):02d}KT {v:04d} FEW020 10/09 Q1015" for x, s, v in zip(t, sk, vis)]})
        path = live / "metar" / f"{icao}.parquet"
        path.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(path, index=False)


@pytest.fixture(scope="module")
def multi(tmp_path_factory):
    """13 passes from day 0, one before day 0 and one rehearsal, with the synthetic cells and a METAR."""
    day = fac.make_day(tmp_path_factory.mktemp("score"), PASSES[0])
    for d in PASSES[1:] + [BEFORE_DAY0]:
        fac.write_manifests(day.paths.receipts, d)
    fac.write_manifests(day.paths.receipts, REHEARSAL, rehearsal=True)
    write_metar_half_hourly(day.paths.live, PASSES[0], 13 * 24 + 96)
    return day


@pytest.fixture
def fake_labels(monkeypatch):
    monkeypatch.setattr(ob, "wind_observed", fake_wind_observed)
    monkeypatch.setattr(ob, "fog_observed", fake_fog_observed)


GEN = "2026-12-20T09:00:00Z"


@pytest.fixture
def built(multi, fake_labels):
    return sb.build_scoreboard(multi.paths, generated_at=GEN)


def hand(risk: str, icao: str, arm: str):
    """``(n_events, n_nonevents, brier_arm, brier_c)`` straight from the synthetic probabilities and the decided labels."""
    ps, cs_, ys = [], [], []
    for d in PASSES:
        init = pd.Timestamp(d, tz="UTC")
        if risk == "wind":
            for lead in sch.WIND_LEADS:
                y = wind_label(init + pd.Timedelta(hours=lead))
                if np.isfinite(y):
                    ps.append(fac.prob(icao, lead, arm)); cs_.append(fac.prob(icao, lead, "C")); ys.append(y)  # noqa: E702
        else:
            night = (init + pd.Timedelta(days=1)).tz_localize(None).normalize()
            y = fog_label(night)
            if np.isfinite(y):
                ps.append(fac.prob(icao, 24, arm)); cs_.append(fac.prob(icao, 24, "C")); ys.append(y)  # noqa: E702
    ps, cs_, ys = map(np.array, (ps, cs_, ys))
    return int((ys == 1).sum()), int((ys == 0).sum()), float(np.mean((ps - ys) ** 2)), float(np.mean((cs_ - ys) ** 2))


def row_of(files, key, icao, risk):
    return next(r for r in files[key]["rows"] if r["icao"] == icao and r["risk"] == risk)


# =========================================================================== the arithmetic
def test_brier_by_hand():
    p, y = [0.5, 0.2, 0.1, 0.9], [1, 0, 0, 1]
    assert sb.brier(p, y) == pytest.approx((0.25 + 0.04 + 0.01 + 0.01) / 4)  # 0.075
    assert sb.brier([0.25] * 4, y) == pytest.approx((0.5625 + 0.0625 + 0.0625 + 0.5625) / 4)  # 0.3125
    assert sb.bss(0.075, 0.3125) == pytest.approx(1 - 0.075 / 0.3125)
    assert sb.brier([], []) is None and sb.bss(None, 0.3) is None and sb.bss(0.1, 0.0) is None


def test_score_row_by_hand_and_minimum_sample():
    y = [1] * 20 + [0] * 20
    p = [0.6] * 20 + [0.2] * 20
    c = [0.5] * 40
    r = sb.score_row("LEBL", "wind", "A0", p, c, y)
    assert (r["n_cases"], r["n_events"], r["n_nonevents"]) == (40, 20, 20) and r["sufficient"] is True
    assert r["brier_shown"] == pytest.approx((0.16 * 20 + 0.04 * 20) / 40)  # 0.1
    assert r["brier_c"] == pytest.approx(0.25)
    assert r["bss"] == pytest.approx(0.6)
    assert (r["shown_arm"], r["icao"], r["risk"]) == ("A0", "LEBL", "wind")


@pytest.mark.parametrize("n_ev,n_non", [(19, 20), (20, 19), (0, 50), (50, 0), (3, 3)])
def test_below_the_minimum_there_is_no_bss(n_ev, n_non):
    y = [1] * n_ev + [0] * n_non
    r = sb.score_row("LEBL", "wind", "A0", [0.3] * len(y), [0.4] * len(y), y)
    assert r["sufficient"] is False and r["bss"] is None
    assert r["n_events"] == n_ev and r["n_nonevents"] == n_non
    assert r["brier_shown"] is not None or not y  # the Brier of the sample is still shown
    sch.validate("score", {"schema": 1, "kind": "score", "provisional": True, "generated_at": GEN, "day0": None,
                           "min_events": 20, "rows": [r]})


def test_empty_row_and_climatology_perfect_and_c_against_itself():
    r = sb.score_row("LEBL", "wind", "A0", [], [], [])
    assert r["n_cases"] == 0 and r["brier_shown"] is None and r["brier_c"] is None and r["bss"] is None and not r["sufficient"]
    y = [1] * 25 + [0] * 25
    perfect = sb.score_row("LEBL", "wind", "A0", [0.5] * 50, y, y)  # C with a Brier of 0: no skill score
    assert perfect["sufficient"] and perfect["brier_c"] == 0.0 and perfect["bss"] is None
    same = sb.score_row("LEBL", "wind", "C", [0.3] * 50, [0.3] * 50, y)  # C against C
    assert same["brier_shown"] == same["brier_c"] and same["bss"] == 0.0


def test_custom_minimum_is_honoured():
    y = [1] * 5 + [0] * 5
    r = sb.score_row("LEBL", "wind", "A0", [0.5] * 10, [0.4] * 10, y, min_events=5)
    assert r["sufficient"] and r["bss"] is not None


# =========================================================================== the files of the site
def test_every_file_is_provisional_and_valid(built):
    files, _ = built
    assert set(files) == {sb.KEY, sb.arm_key("A0"), sb.arm_key("B"), sb.arm_key("C")}
    for key, f in files.items():
        assert f["provisional"] is True and f["kind"] == "score" and f["deviation_key"] == "E-4"
        assert f["min_events"] == sch.MIN_EVENTS == 20
        assert f["generated_at"] == GEN and f["day0"] == "2026-12-03T00:00:00Z"
        sch.validate("score", json.loads(sch.dumps(f)), key)  # round trip of the bytes the site gets
        assert sch.kind_of(key) == "score"
        assert sch.validate_js(sch.to_js(key, f))[0] == key
    bad = {**files[sb.KEY], "provisional": False}
    with pytest.raises(sch.PanelSchemaError):
        sch.validate("score", bad)


@pytest.mark.parametrize("risk,airports", [("wind", fac.NEW_AIRPORTS), ("fog", fac.FOG_AIRPORTS)])
def test_every_arm_matches_the_hand_calculation(built, risk, airports):
    files, _ = built
    for arm in ("A0", "B", "C"):
        for icao in airports:
            n_ev, n_non, b_arm, b_c = hand(risk, icao, arm)
            r = row_of(files, sb.arm_key(arm), icao, risk)
            assert r["shown_arm"] == arm
            assert (r["n_events"], r["n_nonevents"], r["n_cases"]) == (n_ev, n_non, n_ev + n_non)
            assert r["brier_shown"] == pytest.approx(b_arm, abs=1e-6)
            assert r["brier_c"] == pytest.approx(b_c, abs=1e-6)
            ok = n_ev >= 20 and n_non >= 20
            assert r["sufficient"] is ok
            assert (r["bss"] is not None) == ok
            if ok:
                assert r["bss"] == pytest.approx(1 - b_arm / b_c, abs=1e-5)
            if arm == "C":
                assert r["brier_shown"] == r["brier_c"] and (r["bss"] in (None, 0.0))


def test_wind_is_sufficient_and_fog_is_not_with_these_sample_sizes(built):
    files, _ = built
    w = row_of(files, sb.arm_key("A0"), "LEBL", "wind")
    f = row_of(files, sb.arm_key("A0"), "LEBL", "fog")
    assert w["sufficient"] and w["bss"] is not None
    assert w["n_cases"] > 200  # 13 passes x 22 leads, less the unlabelled day
    assert not f["sufficient"] and f["bss"] is None and f["n_cases"] == 12  # 13 nights, one without label (day 5)


def test_default_file_has_the_arm_the_page_opens_on(built):
    files, _ = built
    rows = files[sb.KEY]["rows"]
    keys = [(r["icao"], r["risk"]) for r in rows]
    assert len(keys) == len(set(keys))
    for r in rows:
        want = sf.load_posthoc_defaults().get(f"{r['icao']}|{r['risk']}", "A0")  # latest model by default (2026-12-02)
        assert r["shown_arm"] == want, (r["icao"], r["risk"])
        other = row_of(files, sb.arm_key(want), r["icao"], r["risk"])
        assert r == other  # the default file is a selection of the per-arm files, not a different calculation


def test_the_arm_files_hold_only_that_arm_and_no_contrast(built):
    files, _ = built
    for arm in ("A0", "B", "C"):
        f = files[sb.arm_key(arm)]
        assert {r["shown_arm"] for r in f["rows"]} == {arm}
        for r in f["rows"]:
            assert set(r) == {"icao", "risk", "shown_arm", "n_cases", "n_events", "n_nonevents", "brier_shown", "brier_c",
                              "bss", "sufficient"}  # nothing else: no B - A0, no interval, no verdict
    text = json.dumps(files)
    assert "B-A0" not in text and "B_minus" not in text and "verdict" not in text and "ci" not in files[sb.KEY]


def test_surface_only_and_unsealed_airports_have_empty_rows(built):
    files, _ = built
    for f in files.values():
        assert {r["risk"] for r in f["rows"]} <= {"wind", "fog"}
    # LEMD and LEMG are not sealed in the synthetic pass: their wind cell exists, with no cases and no BSS
    for icao in ("LEMD", "LEMG"):
        r = row_of(files, sb.KEY, icao, "wind")
        assert r["n_cases"] == 0 and r["brier_shown"] is None and r["bss"] is None and r["sufficient"] is False


def test_day0_and_rehearsal_leave_cases_out(built, multi):
    files, notes = built
    assert any(REHEARSAL in n and "rehearsal" in n for n in notes)
    # the pass before day 0 and the rehearsal change nothing: ``hand`` only uses the 13 passes from day 0
    r = row_of(files, sb.arm_key("A0"), "LEBL", "wind")
    assert (r["n_events"], r["n_nonevents"]) == hand("wind", "LEBL", "A0")[:2]


def test_no_window_no_cases(multi, fake_labels, monkeypatch):
    monkeypatch.setattr(pin, "read_windows", lambda paths: None)
    files, notes = sb.build_scoreboard(multi.paths, generated_at=GEN)
    assert files[sb.KEY]["day0"] is None
    assert all(r["n_cases"] == 0 and r["bss"] is None for r in files[sb.KEY]["rows"])
    assert any("has not started" in n for n in notes)


def test_a_manifest_without_climatology_is_not_scored(tmp_path, fake_labels):
    day = fac.make_day(tmp_path / "d", PASSES[0])
    fac.write_metar(day.paths.live, PASSES[0], hours_before=48, hours_after=96)
    path = day.paths.receipts / "manifest" / "wind" / f"{PASSES[0]}.json"
    # an arm of the manifest absent from one case is refused by the reader, not repaired here
    man = json.loads(path.read_text())
    man["cases"][0]["p"].pop("C")
    path.write_text(json.dumps(man))
    with pytest.raises(pin.PanelInputError):
        sb.build_scoreboard(day.paths, generated_at=GEN)


def test_real_labels_through_the_observed_module(multi, monkeypatch):
    """No fake: the cases are the ones ``awr.panel.observed`` labels in the METAR of the capture."""
    files, _ = sb.build_scoreboard(multi.paths, generated_at=GEN)
    metar = pin.read_metar(multi.paths, "LEBL")
    assert not metar.empty
    asof = metar["valid"].max()
    event = ob.wind_event_ids("LEBL")[0]
    expected = 0
    for d in PASSES:
        t = pd.DatetimeIndex([pd.Timestamp(d, tz="UTC") + pd.Timedelta(hours=h) for h in sch.WIND_LEADS])
        w = ob.wind_observed("LEBL", metar, t, (event,), asof=asof)
        expected += int(np.isfinite(w[event]).sum())
    r = row_of(files, sb.arm_key("A0"), "LEBL", "wind")
    assert expected > 0 and r["n_cases"] == expected
    f = row_of(files, sb.arm_key("A0"), "LEBL", "fog")
    assert f["n_cases"] <= len(PASSES)


# =========================================================================== isolation (plan 5.4, tests 2 and 3)
def _tree(root: Path) -> dict[str, str]:
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob("*")) if p.is_file()}


def test_read_only_receipts_and_results(multi, fake_labels):
    """Test 3: with the receipts, the live store and ``results/`` read-only the scoreboard finishes well, writes nothing and
    every output says ``provisional``."""
    roots = [multi.paths.receipts, multi.paths.results, multi.paths.live]
    before = [_tree(r) for r in roots]
    dirs = [d for r in roots for d in [r, *[p for p in r.rglob("*") if p.is_dir()]]]
    modes = {d: d.stat().st_mode for d in dirs}
    try:
        for d in dirs:
            os.chmod(d, 0o555)
        files, _ = sb.build_scoreboard(multi.paths, generated_at=GEN)
        if os.geteuid() != 0:  # the read-only mount is real: writing there must fail
            with pytest.raises(OSError):
                (multi.paths.results / "phase7" / "panel" / "x.json").write_text("{}")
    finally:
        for d, m in modes.items():
            os.chmod(d, m)
    assert [_tree(r) for r in roots] == before
    assert files and all(f["provisional"] is True for f in files.values())


def _imported(tree: ast.AST) -> set[str]:
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            out |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            base = n.module or ""
            out.add(base)
            out |= {f"{base}.{a.name}" for a in n.names}
    return out


def test_the_scoreboard_imports_nothing_of_the_evaluator():
    """Test 2: no module of ``awr.panel`` imports the evaluator, the blind run, the entry of the test or the custody, and
    importing the scoreboard does not load them either."""
    panel = Path(sb.__file__).parent
    for f in sorted(panel.glob("*.py")):
        imp = _imported(ast.parse(f.read_text()))
        for bad in FORBIDDEN:
            assert not any(i == bad or i.startswith(bad + ".") for i in imp), f"{f.name} imports {bad}"
        assert "from awr import " + "custody" not in f.read_text()
    # Runtime: the evaluator modules are never loaded.  ``awr.custody`` is loaded as a MODULE by ``awr.frozen_refs`` (the
    # constants of the labels' latency, imported by T5's ``observed``); that is the only way it gets in, and none of its
    # functions of opening is used or reachable from the scoreboard.
    code = ("import sys, awr.panel.scoreboard as m; "
            "bad = [x for x in ('awr.prospective_eval', 'awr.prospective_blind', 'awr.m4_entry', 'awr.receipts') if x in sys.modules]; "
            "print(bad, 'awr.custody' in sys.modules and 'awr.frozen_refs' not in sys.modules, "
            "[n for n in vars(m) if 'custody' in n.lower() or 'open' in n.lower()])")
    out = subprocess.run([sys.executable, "-c", code], cwd=REPO, capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[] False []", out.stdout


def test_the_scoreboard_source_does_not_write_or_reach_out():
    tree = ast.parse(Path(sb.__file__).read_text())
    tree.body[0].value.value = ""  # the module docstring says what it does NOT do; only the code counts
    code = ast.unparse(tree)
    for token in ("write_text", "write_bytes", "open(", "to_parquet", "to_csv", "mkdir", "shutil", "http", "requests",
                  "urllib", "test_predictions", "evidence.json", "write_json", "rename", "unlink"):
        assert token not in code, token

"""Phase 7, block M4 (plan v4, 8.1-8.5; G4): the single-opening script, rehearsed on synthetic data in a
temporary folder.  Nothing here touches results/phase7, the custody or any 2025+ label."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pandas as pd
import pytest

from awr import contrasts as ct
from awr import custody as cu

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("phase7_open_test", ROOT / "scripts" / "phase7_open_test.py")
OT = importlib.util.module_from_spec(_spec)
sys.modules["phase7_open_test"] = OT
_spec.loader.exec_module(OT)


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A dry-run freeze and spies on the two entry points."""
    calls = {"predict": 0, "labels": 0, "label_cols": None, "sealed_before_labels": None}
    paths = OT.dry_world(tmp_path)

    def predict(order, fr):
        calls["predict"] += 1
        return OT._dry_predict(order, fr)

    def labels(order, keys, fr):
        calls["labels"] += 1
        calls["label_cols"] = list(keys.columns)
        rec = json.loads(paths.opened.read_text())
        calls["sealed_before_labels"] = rec.get("predictions", {}).get("sha256") == OT.sha(paths.predictions)
        return OT._dry_labels(order, keys, fr)

    monkeypatch.setitem(OT.DRY_HOOKS, "predict", predict)
    monkeypatch.setitem(OT.DRY_HOOKS, "labels", labels)
    return paths, calls


def _edit_frozen(paths, fn):
    fr = json.loads(paths.frozen.read_text())
    fn(fr)
    paths.frozen.write_text(json.dumps(fr, indent=1))


def test_dry_run_end_to_end_and_single_opening(world):
    paths, calls = world
    s = OT.run(paths)
    rec = json.loads(paths.opened.read_text())
    assert rec["status"] == "completed" and rec["mode"] == "dry_run"
    assert rec["frozen_sha256"] == OT.sha(paths.frozen)
    assert rec["predictions"]["sha256"] == OT.sha(paths.predictions) == s["predictions_sha256"]
    assert calls == {"predict": 1, "labels": 1, "label_cols": [*OT.KEYS, *OT.CASE_COLUMNS],
                     "sealed_before_labels": True}  # the labeler sees keys only, after the seal
    tab = pd.read_csv(paths.out / "contrasts.csv")
    assert len(tab) == 4 + 30 + 27 + 72 and set(tab["family"]) == {*ct.CONFIRMATORY, *ct.SECONDARY}
    assert set(tab["verdict"]) <= {"demostrado", "peor", "no demostrado", "n/r", "no aplica"}
    assert (tab.loc[tab["filled"], "p"] == 1.0).all()
    assert (tab["ci_label"] == "nominal, sin corregir").all()
    na = tab.set_index("contrast_id")
    assert na.loc["S2.fog.B-A1", "verdict"] == "no aplica"  # B is N1 in the rehearsal
    assert na.loc["S3.wind.STAR-A0", "p"] == 1.0 or na.loc["S3.wind.STAR-A0", "verdict"] != "n/r"
    served = pd.read_csv(paths.out / "served.csv")
    assert len(served) == 19 and set(served["served"]) <= {"A0", "B"}
    assert (served.loc[served["served"] == "B", "skill_gap"] >= 0.01).all()
    assert s["reportable"]["wind"].endswith("de 10") and s["reportable"]["fog"].endswith("de 9")
    # the opening order of the custody follows from the record
    assert isinstance(cu.authorize_opening(paths.frozen, paths.opened), cu.OpeningOrder)
    before = paths.opened.read_bytes()
    with pytest.raises(OT.OpeningRefused, match="already opened"):
        OT.run(paths)
    assert paths.opened.read_bytes() == before and calls["predict"] == 1


@pytest.mark.parametrize("what", ["code", "file", "inventory", "recipe", "options", "manifest", "missing",
                                  "entry", "mode", "schema", "inputs", "no_input_check"])
def test_guard_refuses_before_any_label(world, what):
    paths, calls = world
    if what == "code":
        _edit_frozen(paths, lambda f: f["code_sha256"].__setitem__("awr/significance.py", "0" * 64))
    elif what == "file":
        (paths.files_root / "artifacts" / "B_wind.json").write_text("{}")
    elif what == "inventory":
        _edit_frozen(paths, lambda f: f.__setitem__("contrast_inventory_sha256", "0" * 64))
    elif what == "recipe":
        _edit_frozen(paths, lambda f: f["bootstrap"].__setitem__("n_boot", 2000))
    elif what == "options":
        _edit_frozen(paths, lambda f: f["site_options"]["wind"].pop("LEBL"))
    elif what == "manifest":
        paths.manifest.write_text('{"entries": {"x": 1}}')
    elif what == "missing":
        paths.frozen.unlink()
    elif what == "entry":  # an entry point whose module is not pinned
        _edit_frozen(paths, lambda f: f["entry_points"].__setitem__("labeler", "awr.runways:load"))
    elif what == "mode":
        _edit_frozen(paths, lambda f: f.__setitem__("mode", "final"))  # a real freeze outside results/phase7
    elif what == "schema":
        _edit_frozen(paths, lambda f: f.pop("b_is"))
    elif what == "inputs":  # the annulled opening of 2026-12-02: an input that does not resolve fails BEFORE reserving
        _edit_frozen(paths, lambda f: f.__setitem__("dry_missing_inputs", ["ens_fog/ifs/LEZL/2025-01.parquet"]))
    elif what == "no_input_check":
        _edit_frozen(paths, lambda f: f["entry_points"].pop("input_check"))
    with pytest.raises(OT.OpeningRefused):
        OT.run(paths)
    assert not paths.opened.exists() and calls["predict"] == calls["labels"] == 0


def test_dry_hooks_refused_in_a_real_opening():
    with pytest.raises(OT.OpeningRefused, match="dry-run hook"):
        OT.resolve(OT.DRY + "predict", "final")
    assert OT.entry_module_file("awr.selection:serve_decision") == "awr/selection.py"


def _annulled(paths):
    return json.loads((paths.results / "test_reservations_annulled.json").read_text())


def test_predictions_with_labels_are_refused_and_annulled(world, monkeypatch):
    paths, calls = world
    monkeypatch.setitem(OT.DRY_HOOKS, "predict", lambda order, fr: OT._synthetic_cases().rename(columns={"_o": "o"}))
    with pytest.raises(OT.OpeningRefused, match="label columns"):
        OT.run(paths)
    assert calls["labels"] == 0 and not paths.predictions.exists()
    assert not paths.opened.exists()  # a failure before the seal does not spend the opening
    (entry,) = _annulled(paths)
    assert "label columns" in entry["annul_reason"] and entry["status"] == "reserved" and entry["annulled_utc"]


def test_failure_before_seal_goes_back_to_the_gate(world, monkeypatch):
    paths, calls = world

    def broken(order, fr):
        raise RuntimeError("disco lleno")

    monkeypatch.setitem(OT.DRY_HOOKS, "predict", broken)
    with pytest.raises(RuntimeError, match="disco lleno"):
        OT.run(paths)
    assert not paths.opened.exists() and calls["labels"] == 0
    assert _annulled(paths)[0]["annul_reason"] == "RuntimeError: disco lleno"
    monkeypatch.setitem(OT.DRY_HOOKS, "predict", OT._dry_predict)
    OT.run(paths)  # through the gate again
    assert json.loads(paths.opened.read_text())["status"] == "completed"


def test_resume_of_an_unsealed_reservation_annuls_and_reruns(world):
    paths, calls = world
    fr, raw = OT.guard(paths)
    OT.reserve(paths, fr, raw)  # a crash right after the reservation
    with pytest.raises(OT.OpeningRefused, match="guard|already opened"):
        OT.run(paths)  # a plain rerun is still refused while the reservation stands
    OT.resume(paths, "corte de luz")
    rec = json.loads(paths.opened.read_text())
    assert rec["status"] == "completed" and calls["predict"] == 1
    assert _annulled(paths)[0]["annul_reason"] == "resume before the seal: corte de luz"


def test_resume_after_seal_rescores_from_saved_predictions(world, monkeypatch, tmp_path_factory):
    paths, calls = world
    real_labels = OT.DRY_HOOKS["labels"]

    def flaky(order, keys, fr):
        raise ConnectionError("red caída")

    monkeypatch.setitem(OT.DRY_HOOKS, "labels", flaky)
    with pytest.raises(ConnectionError):
        OT.run(paths)
    rec = json.loads(paths.opened.read_text())
    assert rec["status"] == "predictions_sealed" and not (paths.results / "test_reservations_annulled.json").exists()
    sealed = OT.sha(paths.predictions)
    with pytest.raises(OT.OpeningRefused, match="annulled"):
        OT.annul(paths, "no")
    monkeypatch.setitem(OT.DRY_HOOKS, "labels", real_labels)
    s = OT.resume(paths, "red caída al leer etiquetas")
    rec = json.loads(paths.opened.read_text())
    assert calls["predict"] == 1 and calls["labels"] == 1  # never predicts again
    assert OT.sha(paths.predictions) == sealed == rec["predictions"]["sha256"] == s["predictions_sha256"]
    assert rec["status"] == "completed" and len(rec["resumes"]) == 1
    assert rec["resumes"][0]["reason"] == "red caída al leer etiquetas" and rec["resumes"][0]["utc"]
    assert rec["resumes"][0]["from_status"] == "predictions_sealed"
    with pytest.raises(OT.OpeningRefused, match="completed"):
        OT.resume(paths, "otra vez")
    # deterministic: the same tables as an uninterrupted opening of the same freeze
    other = OT.dry_world(tmp_path_factory.mktemp("straight"))
    OT.run(other)
    a = pd.read_csv(paths.out / "contrasts.csv")
    b = pd.read_csv(other.out / "contrasts.csv")
    pd.testing.assert_frame_equal(a, b)


@pytest.mark.parametrize("what", ["parquet", "frozen", "reason", "none"])
def test_resume_refusals(world, monkeypatch, what):
    paths, calls = world
    if what == "none":
        with pytest.raises(OT.OpeningRefused, match="nothing to resume"):
            OT.resume(paths, "x")
        return
    fr, raw = OT.guard(paths)
    order = OT.reserve(paths, fr, raw)
    OT.seal_predictions(paths, OT._dry_predict(order, fr))
    if what == "parquet":
        df = pd.read_parquet(paths.predictions)
        df.loc[0, "p_B"] = 0.123
        df.to_parquet(paths.predictions, index=False)
        match = "seal"
    elif what == "frozen":
        _edit_frozen(paths, lambda f: f.__setitem__("note", "edited after the reservation"))
        match = "differs from the one reserved"
    else:
        match = "needs a reason"
    with pytest.raises(OT.OpeningRefused, match=match):
        OT.resume(paths, "" if what == "reason" else "fallo")
    assert calls["labels"] == 0 and "resumes" not in json.loads(paths.opened.read_text())


def test_scoring_reads_only_the_sealed_file(world):
    paths, _ = world
    fr, raw = OT.guard(paths)
    order = OT.reserve(paths, fr, raw)
    OT.seal_predictions(paths, OT._dry_predict(order, fr))
    df = pd.read_parquet(paths.predictions)
    df.loc[0, "p_B"] = 0.5
    df.to_parquet(paths.predictions, index=False)
    with pytest.raises(OT.OpeningRefused, match="does not match its seal"):
        OT.load_sealed(paths)


def test_reservation_is_exclusive(world):
    paths, _ = world
    fr, raw = OT.guard(paths)
    OT.reserve(paths, fr, raw)
    with pytest.raises(OT.OpeningRefused, match="already opened or reserved"):
        OT.reserve(paths, fr, raw)


def test_dry_run_stays_outside_results_and_custody():
    with pytest.raises(OT.OpeningRefused, match="outside"):
        OT.dry_world(cu.RESULTS / "dry")
    with pytest.raises(OT.OpeningRefused, match="outside"):
        OT.dry_world(cu.custody_dir() / "dry")
    assert not (cu.RESULTS / "dry").exists()


def test_cell_minimum():
    t = pd.date_range("2025-01-01", periods=280, freq="D", tz="UTC")
    day = pd.Series(range(280))
    o = ((day % 7 == 0) & ((day // 7) % 2 == 0)).astype(float).to_numpy()  # one event every other block
    cell = pd.DataFrame({"init_time": t, "valid_time": t + pd.Timedelta(hours=12), "o": o})
    r = OT.cell_minimum(cell)
    assert r["reportable"] and r["blocks"] == 40 and r["units_with"] == 20
    assert not OT.cell_minimum(cell.iloc[:200])["reportable"]  # 29 blocks
    assert not OT.cell_minimum(cell.assign(o=1.0))["reportable"]  # no week without event

"""The single opening of phase 8 on a wholly synthetic layout: nothing reads custody without the authorisation,
the opening happens once, and the rehearsal runs the same pipeline on development data only."""
import hashlib
import importlib.util
import json
import os
import shutil
import stat
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from awr import custody as phase7
from awr.custody import PHASE7_AIRPORTS, PROSPECTIVE_ONLY
from awr.nowcast import features as ft
from awr.nowcast import opening, refs, sat_extract
from awr.nowcast.custody import _metar_path
from awr.nowcast.labels import report_events, wind_event, window_labels
from awr.nowcast.metar_text import from_iem
from awr.nowcast.tramo import Case, assign_tramo

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("phase8_open_test", ROOT / "scripts/phase8_open_test.py")
ot = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = ot
spec.loader.exec_module(ot)

ELEVATIONS = {site: 10.0 for site in PHASE7_AIRPORTS}
TEST = ot.Period("test", pd.Timestamp("2025-01-01", tz="UTC"), pd.Timestamp("2025-01-04", tz="UTC"),
                 pd.Timestamp("2025-01-01", tz="UTC"))
VALIDATION = ot.Period("validacion", pd.Timestamp("2024-12-27", tz="UTC"), pd.Timestamp("2024-12-30", tz="UTC"),
                       pd.Timestamp("2024-01-01", tz="UTC"))
FAKES = '''"""Synthetic predictor of the opening tests."""
import pandas as pd

CALLS, FAIL = [], []


class Predictor:
    def predict(self, icao, table):
        CALLS.append((icao, list(table.columns), table["t0"].min(), len(table)))
        if FAIL:
            raise RuntimeError(FAIL.pop())
        rows = []
        for lead in range(1, 7):
            for event, series in (("wind", "N"), ("wind", "N_noL2"), ("wind", "N_sens"), ("v800", "N"),
                                  ("v800", "N_noL2"), ("v800", "N_sens"), ("v1500", "N"), ("wind3h", "N")):
                if event == "wind3h" and lead < 3:
                    continue
                rows.append(pd.DataFrame({"icao": icao, "t0": table["t0"], "lead": lead, "event": event,
                                          "series": series, "p": 0.1 + lead / 100}))
        return pd.concat(rows, ignore_index=True)


def factory(frozen, resolve_file):
    return Predictor()
'''

# every open / chmod of a path under a custody directory, whoever asks
TOUCHED: list = []


def _audit(event, args):
    if event in ("open", "os.chmod") and args and isinstance(args[0], (str, os.PathLike)):
        path = os.fspath(args[0])
        if "t11-world" in path and "/custody/" in path:
            TOUCHED.append((event, path))


sys.addaudithook(_audit)


def _metar_frame(site, start, stop, fog_every=11):
    valid = pd.date_range(start, stop, freq="30min", inclusive="left", tz="UTC")
    text = []
    for i, t in enumerate(valid):
        wind = ("24012KT", "36025G35KT", "09008KT")[i % 7 % 3]
        sky = "0300 FG VV001" if (i // 3) % fog_every == 0 else "9999 FEW020"
        text.append(f"{site} {t:%d%H%M}Z {wind} {sky} 12/08 Q1015")
    return pd.DataFrame({"valid": valid, "metar": text})


def _digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _daily(paths, period):
    rows = []
    for run in pd.date_range("2024-12-24", "2025-01-04", tz="UTC"):
        for site in PHASE7_AIRPORTS:
            for series in ("A0", "B"):
                if series == "B" and site in PROSPECTIVE_ONLY:
                    continue
                for risk, hours in (("wind", range(3, 73, 3)), ("fog", (24, 48))):  # as the A0 files: +3 and +6
                    event = wind_event(site).event_id if risk == "wind" else "v800"
                    rows += [{"risk": risk, "icao": site, "event": event, "series": series, "init_time": run,
                              "valid_time": run + pd.Timedelta(hours=h), "p": 0.05 + (h % 5) / 20,
                              "source": "synthetic", "source_sha256": "0" * 64, "fit_cut": run} for h in hours]
    daily = pd.DataFrame(rows)
    return daily.loc[daily["init_time"] < period.stop].reset_index(drop=True)


def _write_references(data):
    labels, cases = [], []
    for site in PHASE7_AIRPORTS:
        reports = list(from_iem(site, _metar_frame(site, "2024-12-16", "2025-01-01")))
        site_labels, site_cases, _ = refs.site_frames(site, reports, "2024-12-17", "2025-01-01",
                                                      pd.Timedelta(minutes=10))
        labels.append(refs.compact_labels(site_labels))
        cases.append(refs.compact(site_cases))
    cut = pd.Timestamp("2025-01-01", tz="UTC")
    maps = {"maps": {
        f"D_{series}_{risk}": {"risk": risk, "event": refs.MAP_EVENT[risk], "b": 1.0, "intercepts": (
            {s: 0.0 for s in PHASE7_AIRPORTS} if risk == "wind" else {str(h): 0.0 for h in range(12)})}
        for series in ("B", "A0") for risk in ("wind", "fog")}, "meta": {}, "failures": {}}
    built = refs.build_refs(pd.concat(labels, ignore_index=True), pd.concat(cases, ignore_index=True), None, cut,
                            pd.Timedelta(minutes=10), maps=maps)
    refs.write_refs(built, data / "phase8/refs")
    return built


class World:
    def __init__(self, root: Path, template: Path, monkeypatch):
        root = root / "t11-world"
        shutil.copytree(template, root)
        self.root = root
        self.paths = opening.Paths(root / "results", root / "repo", root / "data", root / "results/custody.json",
                                   root / "results/allow.json")
        monkeypatch.syspath_prepend(str(self.paths.repo))
        sys.modules.pop("t11_fakes", None)
        self.fakes = importlib.import_module("t11_fakes")
        self.hooks = ot.Hooks(daily=_daily, elevations=lambda: ELEVATIONS, test=TEST, validation=VALIDATION,
                              seal=lambda: _digest(self.paths.repo / opening.PROTOCOL), n_boot=200)
        for entry in json.loads(self.paths.custody_manifest.read_text())["metar"].values():
            os.chmod(self.paths.data_dir / entry["path"], 0)
        refs_dir = "$AWR_DATA_DIR/phase8/refs/cut_2025-01-01"
        references = {"climatology": f"{refs_dir}/climatology.csv", "persistence": f"{refs_dir}/persistence.csv",
                      "maps": f"{refs_dir}/maps.json"}
        files = {key: _digest(self.paths.file(key)) for key in [*references.values(), "model.bin"]}
        models = {h: {name: ["model.bin"] for name in ids} for h, ids in opening.MODEL_IDS.items()}
        self.freeze(**opening.pins(self.paths, ("t11_fakes:factory",)), mode="synthetic", files=files,
                    n_star_rung={"wind": "c", "fog": "b"}, rival={"wind": "D_B", "fog": "D_B"}, models=models,
                    references=references, predictor="t11_fakes:factory", satellite={"branch": "none"})
        TOUCHED.clear()

    def freeze(self, **changes):
        content = json.loads(self.paths.frozen.read_text()) if self.paths.frozen.exists() else {}
        self.paths.frozen.write_text(json.dumps({**content, **changes}, indent=1))

    def gates(self, **g4_changes):
        digest = _digest(self.paths.frozen)
        # the record a rehearsal leaves (test_the_rehearsal_* run the real one)
        self.paths.rehearsal.write_text(json.dumps({"status": "completed", "frozen_sha256": digest}))
        self.paths.g3.write_text(json.dumps({"gate": "G3", "passed": True, "frozen_sha256": digest,
                                             "rehearsal_sha256": _digest(self.paths.rehearsal)}))
        self.paths.g4.write_text(json.dumps({"gate": "G4", "authorized": True, "authorized_by": "author",
                                             "date": "2027-01-01", "frozen_sha256": digest, **g4_changes}))
        TOUCHED.clear()

    def custody_modes(self):
        return {p.stat().st_mode & 0o777 for p in (self.paths.data_dir).glob("phase*/custody/metar/*.parquet")}

    def open(self, **kwargs):
        return ot.run_final(self.paths, self.hooks, **kwargs)


@pytest.fixture(scope="module")
def template(tmp_path_factory):
    root = tmp_path_factory.mktemp("template")
    repo, data, results = root / "repo", root / "data", root / "results"
    for name in (*opening.REQUIRED_CODE, opening.PROTOCOL, opening.AMENDMENT):
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / name, repo / name)
    (repo / "t11_fakes.py").write_text(FAKES)
    (repo / "model.bin").write_bytes(b"weights")
    results.mkdir()
    allowed, closed = {}, {}
    for site in PHASE7_AIRPORTS:
        rel = _metar_path(site, "dev")
        (data / rel).parent.mkdir(parents=True, exist_ok=True)
        _metar_frame(site, "2024-12-24", "2025-01-01").to_parquet(data / rel, index=False)
        allowed[rel] = {"icao": site, "kind": "metar_dev", "sha256": _digest(data / rel)}
        phase = "phase8" if site in PROSPECTIVE_ONLY else "phase7"
        rel = f"{phase}/custody/metar/{site}.parquet"
        (data / rel).parent.mkdir(parents=True, exist_ok=True)
        _metar_frame(site, "2025-01-01", "2025-01-05", fog_every=5).to_parquet(data / rel, index=False)
        closed[site] = {"path": rel, "sha256": _digest(data / rel)}
    (results / "allow.json").write_text(json.dumps({"files": allowed}))
    (results / "custody.json").write_text(json.dumps({"metar": closed}))
    _write_references(data)
    return root


@pytest.fixture
def w(tmp_path, template, monkeypatch):
    return World(tmp_path, template, monkeypatch)


def _refused(w, match):
    with pytest.raises(opening.OpeningRefused, match=match):
        w.open()
    assert TOUCHED == [] and w.custody_modes() == {0} and not w.paths.opened.exists() and not w.paths.out.exists()


# --------------------------------------------------------------------------- nothing without authorisation
def test_the_audit_sees_a_custody_read(w):
    path = next((w.paths.data_dir / "phase8/custody/metar").glob("*.parquet"))
    with pytest.raises(PermissionError):
        path.read_bytes()
    assert TOUCHED


@pytest.mark.parametrize("missing", ["g3", "g4", "rehearsal", "frozen"])
def test_each_gate_record_is_required(w, missing):
    w.gates()
    getattr(w.paths, missing).unlink()
    _refused(w, "no |freeze")


@pytest.mark.parametrize("change", [{"authorized": False}, {"authorized": "yes"}, {"authorized_by": " "},
                                    {"date": ""}, {"gate": "G3"}, {"frozen_sha256": "0" * 64}])
def test_the_g4_authorisation_must_cover_these_choices(w, change):
    w.gates(**change)
    _refused(w, "G4 authorisation")


def test_g3_must_pass_and_match_the_rehearsal(w):
    w.gates()
    record = json.loads(w.paths.g3.read_text())
    w.paths.g3.write_text(json.dumps({**record, "passed": False}))
    _refused(w, "G3 record")
    w.paths.g3.write_text(json.dumps(record))
    report = json.loads(w.paths.rehearsal.read_text())
    w.paths.rehearsal.write_text(json.dumps({**report, "total_seconds": 0}))
    _refused(w, "rehearsal of G3")


def test_the_seal_must_be_that_of_the_protocol_on_disk(w):
    w.gates()
    w.hooks = ot.Hooks(**{**w.hooks.__dict__, "seal": lambda: "0" * 64})
    _refused(w, "sealed protocol")


@pytest.mark.parametrize(("change", "match"), [
    ({"LAT_METAR_min": 15}, "LAT_METAR_min"),
    ({"mode": "final"}, "mode"),
    ({"environment": {}}, "environment"),
    ({"contrast_inventory_sha256": "0"}, "contrast_inventory"),
    ({"bootstrap": {}}, "bootstrap"),
    ({"models": {"wind": {}, "fog": {}}}, "N\\* of"),
    ({"files": {}}, "not pinned"),
    ({"rival": {"wind": "C", "fog": "D_B"}}, "rival"),
    ({"references": {}}, "malformed"),
])
def test_the_frozen_choices_are_checked(w, change, match):
    w.freeze(**change)
    with pytest.raises(opening.OpeningRefused, match=match):
        opening.check_frozen(w.paths)


@pytest.mark.parametrize("name", ["awr/nowcast/features.py", "scripts/phase8_open_test.py", "t11_fakes.py",
                                  "model.bin", "docs/nowcast_protocol.md"])
def test_a_changed_pinned_file_stops_the_opening(w, name):
    w.gates()
    with open(w.paths.repo / name, "ab") as handle:
        handle.write(b"\n# changed\n")
    _refused(w, "mismatches")


def test_unlocked_or_missing_custody_stops_before_the_reservation(w):
    w.gates()
    path = w.paths.data_dir / "phase7/custody/metar/LEBL.parquet"
    os.chmod(path, 0o400)
    TOUCHED.clear()
    with pytest.raises(opening.OpeningRefused, match="unlocked"):
        w.open()
    os.chmod(path, 0)
    path.rename(path.with_suffix(".gone"))
    TOUCHED.clear()
    with pytest.raises(opening.OpeningRefused, match="missing"):
        w.open()
    assert not w.paths.opened.exists()


def test_the_real_custody_manifest_is_accepted_and_nothing_else(w):
    real = opening.custody_files(opening.REAL)  # the committed manifest: only its JSON is read
    assert set(real) == set(PHASE7_AIRPORTS)
    manifest = json.loads(w.paths.custody_manifest.read_text())
    for rel in ("metar/LEBL.parquet", "phase7/custody/metar/../../../metar/LEBL.parquet", "/etc/hosts"):
        manifest["metar"]["LEBL"]["path"] = rel
        w.paths.custody_manifest.write_text(json.dumps(manifest))
        with pytest.raises(opening.OpeningRefused, match="not a METAR custody path"):
            opening.custody_files(w.paths)


def test_no_order_no_custody(w, tmp_path):
    for order in (None, object(), "G4"):
        with pytest.raises(opening.OpeningRefused, match="opening order"):
            opening.Custody(order)
    with pytest.raises(opening.OpeningRefused, match="only by reserve"):
        opening.Order(w.paths, {"frozen_sha256": "", "g4_sha256": ""})
    # a valid order of phase 7 opens nothing here
    frozen, opened = tmp_path / "f7.json", tmp_path / "o7.json"
    frozen.write_text("{}")
    opened.write_text(json.dumps({"frozen_sha256": _digest(frozen)}))
    with pytest.raises(opening.OpeningRefused, match="phase 8 opening order"):
        opening.Custody(phase7.authorize_opening(frozen, opened))
    inputs = ot.prepare(w.paths, opening.check_frozen(w.paths)[0], TEST, w.hooks)
    with pytest.raises(opening.OpeningRefused, match="opening order"):
        ot.predictions(inputs, None, w.paths.sealed)
    assert TOUCHED == [] and w.custody_modes() == {0}


def test_the_order_dies_with_its_authorisation(w):
    w.gates()
    order = opening.reserve(w.paths, w.paths.frozen.read_bytes(), w.hooks.seal)
    reader = opening.Custody(order)
    assert reader.metar("LEBL") and w.custody_modes() == {0}
    w.paths.g4.unlink()
    TOUCHED.clear()
    with pytest.raises(opening.OpeningRefused, match="no longer holds"):
        reader.metar("LEBL")
    assert TOUCHED == []


def test_a_custody_file_that_differs_is_refused_and_locked_again(w):
    w.gates()
    path = w.paths.data_dir / "phase7/custody/metar/LEBL.parquet"
    os.chmod(path, 0o600)
    path.write_bytes(b"other")
    os.chmod(path, 0)
    order = opening.reserve(w.paths, w.paths.frozen.read_bytes(), w.hooks.seal)
    with pytest.raises(opening.OpeningRefused, match="custody manifest"):
        opening.Custody(order).metar("LEBL")
    assert stat.S_IMODE(path.stat().st_mode) == 0


def test_a_daily_input_that_cannot_be_used_fails_before_the_reservation(w):
    w.gates()
    w.hooks = ot.Hooks(**{**w.hooks.__dict__, "daily": lambda p, period: pd.concat([_daily(p, period)] * 2)})
    with pytest.raises(ValueError, match="two daily probabilities"):
        w.open()
    assert TOUCHED == [] and not w.paths.opened.exists()


def test_the_real_layout_takes_no_substitute(w, monkeypatch):
    with pytest.raises(opening.OpeningRefused, match="real sources"):
        ot.run_final(opening.REAL, w.hooks)
    for field in ("results", "data_dir", "custody_manifest"):
        mixed = opening.Paths(**{**w.paths.__dict__, field: getattr(opening.REAL, field)})
        with pytest.raises(opening.OpeningRefused, match="real one"):
            opening.check_paths(mixed)
    w.gates()
    monkeypatch.setattr(opening, "REAL", w.paths)  # these paths now play the real layout
    with pytest.raises(opening.OpeningRefused, match="real protocol seal"):
        opening.check_gates(w.paths, _digest(w.paths.frozen), w.hooks.seal)


# --------------------------------------------------------------------------- rehearsal
def test_the_rehearsal_runs_everything_without_custody(w):
    report = ot.run_rehearsal(w.paths, w.hooks)
    assert TOUCHED == [] and w.custody_modes() == {0} and not w.paths.opened.exists() and not w.paths.out.exists()
    assert report["status"] == "completed" and report["frozen_sha256"] == _digest(w.paths.frozen)
    assert report["cases"] > 0 and report["peak_rss_bytes"] > 0
    assert set(report["seconds"]) == {"inputs", "features_and_predictions", "labels", "blind_counter", "contrasts"}
    out = w.paths.data_dir / "phase8/rehearsal"
    assert {p.name for p in out.iterdir()} >= {"cells.csv", "contrasts.csv", "served.csv", "summary.json"}
    late = ot.Hooks(**{**w.hooks.__dict__, "validation": TEST})
    with pytest.raises(opening.OpeningRefused, match="never reaches"):
        ot.run_rehearsal(w.paths, late)


def test_check_reads_no_custody(w):
    problems = " ".join(ot.check(w.paths))
    assert "no G3 record" in problems
    assert TOUCHED == [] and w.custody_modes() == {0}


# --------------------------------------------------------------------------- the single opening
def test_one_opening_end_to_end(w, monkeypatch):
    w.gates()
    w.fakes.CALLS.clear()
    seen = []
    original = opening._read_locked

    def spy(path, digest):
        seen.append(json.loads(w.paths.opened.read_text())["status"])  # the record exists before any read
        return original(path, digest)

    monkeypatch.setattr(opening, "_read_locked", spy)
    summary = w.open()
    assert seen[0] == "reserved" and len(seen) == 24 and w.custody_modes() == {0}
    record = json.loads(w.paths.opened.read_text())
    assert record["status"] == "completed" and record["frozen_sha256"] == _digest(w.paths.frozen)
    assert set(record["outputs"]) == {"cells.csv", "contrasts.csv", "served.csv", "summary.json"}
    contrasts = pd.read_csv(w.paths.out / "contrasts.csv")
    assert len(contrasts) == 131 and len(pd.read_csv(w.paths.out / "served.csv")) == 24
    assert summary["period"] == "test" and summary["exposure"].startswith("test fuera de muestra")
    preds, labels = (pd.concat([pd.read_parquet(w.paths.sealed / f"{kind}_{h}.parquet") for h in ("wind", "fog")],
                               ignore_index=True) for kind in ("predictions", "labels"))
    assert "o" not in preds and len(labels) == len(preds)
    assert preds[ot.KEYS].astype(str).equals(labels[ot.KEYS].astype(str)) and not preds[ot.KEYS].duplicated().any()
    assert preds["t0"].min() >= TEST.start + pd.Timedelta(minutes=8) and preds["valid"].max() < TEST.stop
    assert (preds["t0"].min(), labels["o"].sum() > 0) == (pd.Timestamp("2025-01-01 00:20", tz="UTC"), True)
    assert preds.loc[preds["event"] == "v800", "p_P"].notna().all()
    assert preds.loc[preds["event"] == "wind3h", "p_raw_B"].notna().any()
    assert preds.loc[(preds["icao"] == "LEMD"), "p_D_B"].isna().all()
    # the predictor never sees a label, and gets the 11 emissions before the period
    for _, columns, first, _ in w.fakes.CALLS:
        assert columns == ["icao", "t0", "has_metar_wind", "has_metar_fog", *ft.FEATURE_COLUMNS]
        assert first == pd.Timestamp("2024-12-31 18:50", tz="UTC")
    TOUCHED.clear()
    with pytest.raises(opening.OpeningRefused, match="no second opening"):
        w.open()
    with pytest.raises(opening.OpeningRefused, match="completed"):
        w.open(resume="again")
    assert TOUCHED == []


def test_the_membership_of_cases_is_that_of_the_periods(w):
    reports = list(from_iem("LEBL", _metar_frame("LEBL", "2024-12-31", "2025-01-02")))
    t0 = pd.date_range("2024-12-31 22:20", "2025-01-01 02:20", freq="30min", tz="UTC")
    table = pd.DataFrame({"t0": t0, "has_metar_wind": True, "has_metar_fog": True})
    period = ot.Period("test", TEST.start, pd.Timestamp("2025-01-01 06:00", tz="UTC"), TEST.start)
    cases = ot.site_cases(period, "LEBL", reports, table)
    found = set(zip(cases.loc[cases["event"] == "v800", "t0"], cases.loc[cases["event"] == "v800", "lead"]))
    expected = {(t, k) for t in t0 for k in range(1, 7)
                if assign_tramo(Case(t, k)) == "test" and Case(t, k).valid < period.stop}
    assert found == expected
    assert cases.loc[cases["event"] == "wind", "valid"].dt.tz_convert("Europe/Madrid").dt.hour.between(7, 22).all()


def test_interrupted_before_the_seal(w):
    w.gates()
    w.fakes.FAIL.append("power cut")
    with pytest.raises(RuntimeError, match="power cut"):
        w.open()
    assert json.loads(w.paths.opened.read_text())["status"] == "reserved" and w.custody_modes() == {0}
    TOUCHED.clear()
    with pytest.raises(opening.OpeningRefused, match="no second opening"):
        w.open()
    with pytest.raises(opening.OpeningRefused, match="needs a reason"):
        w.open(resume=" ")
    assert TOUCHED == []
    w.open(resume="power cut")
    record = json.loads(w.paths.opened.read_text())
    assert record["status"] == "completed" and [r["reason"] for r in record["resumes"]] == ["power cut"]


def test_interrupted_after_the_seal_predicts_nothing_again(w, monkeypatch):
    w.gates()
    original = ot.labels

    def broken(*args):
        raise RuntimeError("stop")

    monkeypatch.setattr(ot, "labels", broken)
    with pytest.raises(RuntimeError):
        w.open()
    assert json.loads(w.paths.opened.read_text())["status"] == "predictions_sealed"
    monkeypatch.setattr(ot, "labels", original)
    w.fakes.CALLS.clear()
    sealed = _digest(w.paths.sealed / "predictions_wind.parquet")
    w.open(resume="labels failed")
    assert w.fakes.CALLS == [] and _digest(w.paths.sealed / "predictions_wind.parquet") == sealed


def test_changed_sealed_predictions_are_not_scored(w, monkeypatch):
    w.gates()
    original = ot.labels
    monkeypatch.setattr(ot, "labels", lambda *args: (_ for _ in ()).throw(RuntimeError("stop")))
    with pytest.raises(RuntimeError):
        w.open()
    monkeypatch.setattr(ot, "labels", original)
    path = w.paths.sealed / "predictions_fog.parquet"
    pd.read_parquet(path).assign(p_N=0.0).to_parquet(path, index=False)
    with pytest.raises(opening.OpeningRefused, match="do not match their record"):
        w.open(resume="tampered")


def test_a_case_without_label_does_not_exist(tmp_path):
    t0 = pd.date_range("2025-01-01 00:20", periods=3, freq="30min", tz="UTC")
    cases = pd.DataFrame({"hazard": "fog", "icao": "LEBL", "event": "v800", "t0": t0, "lead": 1,
                          "valid": t0 + pd.Timedelta(hours=1), "state": 0.0, "night": True,
                          **{f"p_{name}": 0.5 for name in ot.evaluate.SERIES}})
    with ot._writers(tmp_path, "predictions", ot.PREDICTION_SCHEMA) as (write, _):
        write("fog", cases)
    with ot._writers(tmp_path, "labels", ot.LABEL_SCHEMA) as (write, _):
        write("fog", cases.assign(o=[1.0, np.nan, 0.0]))
    frame = ot.loader(tmp_path)("fog")
    assert list(frame["o"]) == [1.0, 0.0] and list(frame["t0"]) == [t0[0], t0[2]]


def test_labels_match_a_direct_computation(w):
    reports = list(from_iem("LEBL", _metar_frame("LEBL", "2024-12-27", "2024-12-30")))
    events = report_events("LEBL", reports)
    valid = pd.date_range("2024-12-28 08:20", periods=12, freq="30min", tz="UTC")
    keys = pd.DataFrame({"event": ["wind", "v800", "v1500", "wind3h"] * 3, "valid": valid})
    got = ot._site_labels("LEBL", events, keys)
    for i, row in keys.iterrows():
        hours, column = (3, "wind") if row["event"] == "wind3h" else (1, row["event"])
        expected = window_labels("LEBL", events, [row["valid"]], hours=hours)[column].iloc[0]
        assert np.array_equal(got[i], float(expected), equal_nan=True)
    assert np.nansum(got) > 0


def test_a_resume_cannot_change_the_choices(w):
    w.gates()
    w.fakes.FAIL.append("stop")
    with pytest.raises(RuntimeError):
        w.open()
    w.freeze(n_star_rung={"wind": "b", "fog": "b"})
    w.gates()  # a new rehearsal and authorisation of other choices
    with pytest.raises(opening.OpeningRefused, match="differ from those of the reservation"):
        w.open(resume="new choices")
    assert TOUCHED == []


def test_a_pinned_model_must_cover_every_case_and_an_unpinned_one_stays_out(w):
    frozen = opening.check_frozen(w.paths)[0]
    frozen["models"] = {"wind": {"N": ["model.bin"]}, "fog": {"N": ["model.bin"]}}
    inputs = ot.prepare(w.paths, frozen, VALIDATION, w.hooks)
    reports = ot.site_reports(inputs, None, "LEBL")
    table = ot.site_table(inputs, "LEBL", reports, None)
    cases = ot.site_cases(VALIDATION, "LEBL", reports, table)
    cases = cases.join(ot.reference_columns(inputs, "LEBL", cases))
    columns = ot.model_columns(inputs, "LEBL", table, cases)
    assert columns["p_N"][cases["event"] == "wind"].notna().all()
    assert columns["p_N"][cases["event"].isin(["wind3h", "v1500"])].isna().all()
    assert columns[["p_N_noL2", "p_N_sens"]].isna().all().all()
    inputs.frozen["n_star_rung"] = {"wind": "a", "fog": "a"}
    persistence = ot.model_columns(inputs, "LEBL", table, cases)
    wind = cases["event"] == "wind"
    assert np.array_equal(persistence["p_N"][wind], cases["p_P"][wind])
    inputs.frozen["n_star_rung"] = {"wind": "c", "fog": "c"}
    predict = inputs.predictor.predict
    inputs.predictor.predict = lambda site, t: predict(site, t).iloc[100:]
    with pytest.raises(opening.OpeningRefused, match="lacks"):
        ot.model_columns(inputs, "LEBL", table, cases)


def test_references_are_read_back_as_built(w):
    built = _write_references(w.paths.data_dir)
    frozen = opening.check_frozen(w.paths)[0]
    ctable, ptables, _ = ot.load_references(w.paths, frozen)
    cases = pd.DataFrame({"icao": "LEBL", "event": "v800", "lead": [1, 2, 3, 4], "state": [0, 1, 0, 1],
                          "t0": pd.date_range("2025-01-01 00:20", periods=4, freq="5h", tz="UTC")})
    expected = refs.persistence_at(built.ptables, built.climatology, cases)
    got = refs.persistence_at(ptables, ctable, cases)
    assert np.allclose(got["p"], expected["p"], atol=1e-10) and np.array_equal(got["level"], expected["level"])


# --------------------------------------------------------------------------- satellite custody
def _part(data, month):
    record = {"meta": {"slot": f"{month}-01T00:00:00Z", "present": ["CLM", "CTH"]},
              "clm": np.zeros((12, 15, 15), np.uint8), "cth": np.zeros((12, 7, 7)), "pixel_rc": np.zeros((12, 2))}
    folder = sat_extract.output_root(data, "custody") / month
    row = sat_extract.write_part(folder, [record], list(PHASE7_AIRPORTS), closed=True)
    manifest = sat_extract.manifest_root(data, "custody") / f"{month}.jsonl"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps(row) + "\n")
    return folder / Path(row["part"]).name


def test_satellite_custody_needs_the_order_and_every_month(w):
    part = _part(w.paths.data_dir, f"{datetime(2025, 1, 1):%Y-%m}")
    w.freeze(satellite={"branch": "mac", "factory": "t11_fakes:factory", "slot_anchor": "2025-01-01T00:12Z"})
    with pytest.raises(opening.OpeningRefused, match="not pinned"):
        opening.check_frozen(w.paths)
    files = json.loads(w.paths.frozen.read_text())["files"]
    files |= {key: _digest(w.paths.file(key)) for key in opening.sat_manifests(w.paths)}
    w.freeze(files=files)
    frozen = opening.check_frozen(w.paths)[0]
    with pytest.raises(opening.OpeningRefused, match="2025-02 not extracted"):
        opening.check_custody_closed(w.paths, frozen, TEST.start, pd.Timestamp("2025-03-01", tz="UTC"))
    opening.check_custody_closed(w.paths, frozen, TEST.start, TEST.stop)
    with pytest.raises(PermissionError):
        part.read_bytes()
    w.paths.g3.write_text(json.dumps({"gate": "G3", "passed": True, "frozen_sha256": _digest(w.paths.frozen),
                                      "rehearsal_sha256": ""}))
    TOUCHED.clear()
    with pytest.raises(opening.OpeningRefused):
        opening.reserve(w.paths, w.paths.frozen.read_bytes(), w.hooks.seal)
    assert TOUCHED == []
    w.paths.rehearsal.write_text(json.dumps({"status": "completed", "frozen_sha256": _digest(w.paths.frozen)}))
    w.paths.g3.write_text(json.dumps({"gate": "G3", "passed": True, "frozen_sha256": _digest(w.paths.frozen),
                                      "rehearsal_sha256": _digest(w.paths.rehearsal)}))
    w.paths.g4.write_text(json.dumps({"gate": "G4", "authorized": True, "authorized_by": "author",
                                      "date": "2027-01-01", "frozen_sha256": _digest(w.paths.frozen)}))
    order = opening.reserve(w.paths, w.paths.frozen.read_bytes(), w.hooks.seal)
    records = opening.Custody(order).satellite()
    assert list(records) == ["2025-01-01T00:00:00Z"] and stat.S_IMODE(part.stat().st_mode) == 0

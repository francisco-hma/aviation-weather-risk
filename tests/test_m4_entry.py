"""Phase 7, block M4: the entry points of the opening (awr.m4_entry), amendment E-1 and the MDE of the freeze
(awr.m4_freeze), on synthetic data.  Nothing here reads the custody or any 2025+ value."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from awr import contrasts as ct
from awr import custody as cu
from awr import m4_entry as me
from awr import m4_freeze as mz

ROOT = Path(__file__).resolve().parent.parent
if "phase7_open_test" not in sys.modules:
    _spec = importlib.util.spec_from_file_location("phase7_open_test", ROOT / "scripts" / "phase7_open_test.py")
    _mod = importlib.util.module_from_spec(_spec)
    sys.modules["phase7_open_test"] = _mod
    _spec.loader.exec_module(_mod)
OT = sys.modules["phase7_open_test"]


def _ens(seed=0, n_init=3):
    rng = np.random.default_rng(seed)
    rows = [(pd.Timestamp("2026-06-01", tz="UTC") + pd.Timedelta(days=i), h, m)
            for i in range(n_init) for h in (12, 24) for m in range(3)]
    df = pd.DataFrame(rows, columns=list(me.ENS_KEYS))
    df["u10"], df["v10"] = rng.normal(size=len(df)), rng.normal(size=len(df))
    return df


# --------------------------------------------------------------------------- E-1
def test_compare_copies():
    a = _ens()
    r = me.compare_copies(a, a.sample(frac=1, random_state=1))  # row order does not matter
    assert r["same_columns"] and r["same_keys"] and r["max_abs_diff"] == {"u10": 0.0, "v10": 0.0}
    b = a.copy()
    b["u10"] += 1e-3
    assert me.compare_copies(a, b)["max_abs_diff"]["u10"] == pytest.approx(1e-3)
    c = a.copy()
    c.loc[0, "v10"] = np.nan
    assert me.compare_copies(a, c)["max_abs_diff"]["v10"] == float("inf")
    d = a.drop(columns="v10").assign(w=1.0)
    r = me.compare_copies(a, d)
    assert not r["same_columns"] and r["columns_only_mac"] == ["v10"] and r["columns_only_kaggle"] == ["w"]
    assert me.compare_copies(a, a.iloc[:-1])["max_abs_diff"]["u10"] == float("inf")


def test_quarantine_check_rules(tmp_path):
    q = tmp_path / "q"
    mac = {"ens/gefs/LEBL/2026-06.parquet": _ens(0), "ens_fog/gefs/LEBL/2026-07.parquet": _ens(1),
           "ens/gefs/LEPA/2026-08.parquet": _ens(2)}
    tiny = mac["ens_fog/gefs/LEBL/2026-07.parquet"].copy()
    tiny["u10"] += 1e-8  # below the tolerance
    big = mac["ens/gefs/LEBL/2026-06.parquet"].copy()
    big["u10"] += 1e-3
    unused = mac["ens/gefs/LEPA/2026-08.parquet"].assign(extra_unused=1.0)  # a column no model uses
    for rel, df in (("pull1/ens/gefs/LEBL/2026-06.parquet", big), ("pull2/ens_fog/gefs/LEBL/2026-07.parquet", tiny),
                    ("ens/gefs/LEPA/2026-08.parquet", unused), ("odd/LEBL_2026-09.parquet", big)):
        (q / rel).parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(q / rel, index=False)
    fr = {"e1": {"used_variables": ["u10", "v10"]}}
    res = me.quarantine_check(None, fr, q, mac_copy=mac.get)
    t = res["table"].set_index("kaggle_copy")
    assert t.loc["pull1/ens/gefs/LEBL/2026-06.parquet", "status"] == "differs"
    assert t.loc["pull2/ens_fog/gefs/LEBL/2026-07.parquet", "status"] == "equal"
    assert t.loc["ens/gefs/LEPA/2026-08.parquet", "status"] == "differs"  # columns differ: published as differing
    assert t.loc["odd/LEBL_2026-09.parquet", "status"] == "unmatched"
    assert res["sensitivity_required"] and set(res["override"]) == {"ens/gefs/LEBL/2026-06.parquet",
                                                                    "ens/gefs/LEPA/2026-08.parquet"}
    assert res["n_files"] == 4 and res["n_unmatched"] == 1
    assert t["kaggle_sha256"].str.len().eq(64).all()


def test_quarantine_check_needs_the_order(tmp_path):
    with pytest.raises(cu.CustodyError):
        me.quarantine_check(None, {"e1": {"used_variables": []}}, tmp_path)


# --------------------------------------------------------------------------- pieces of the predictor
def test_test_reader_needs_the_order():
    with pytest.raises(cu.CustodyError):
        me.TestReader(None)


def test_window_masks():
    t = pd.to_datetime(["2024-12-30", "2025-01-02", "2026-11-29"], utc=True)
    m = me.TEST.mask(t, t + pd.Timedelta(hours=7), t + pd.Timedelta(hours=48), t + pd.Timedelta(hours=48))
    assert m.tolist() == [False, True, False]  # straddles 2025-01-01; ends after 2026-11-30
    r = me.REHEARSAL.mask(t, t, t + pd.Timedelta(hours=9), t + pd.Timedelta(hours=9))
    assert r.tolist() == [True, False, False]
    assert me.TEST.months[0] == "2025-01" and me.TEST.months[-1] == "2026-11"
    assert me.TEST.warmup == ["2024-09", "2024-10", "2024-11", "2024-12"]


def test_apply_option():
    p = np.array([0.1, 0.5, 0.9])
    assert np.array_equal(me.apply_option(p, "G", None), p)
    lp = me.apply_option(p, "L", {"a": 0.0, "b": 1.0, "ok": True})
    assert np.allclose(lp, p)
    assert np.array_equal(me.apply_option(p, "L", {"a": 1.0, "b": 2.0, "ok": False}), p)  # degenerate -> G
    with pytest.raises(me.EntryError):
        me.apply_option(p, "S", None)


def test_artefacts_are_checked_before_parsing(tmp_path, monkeypatch):
    f = tmp_path / "x.json"
    f.write_text('{"a": 1}')
    monkeypatch.setattr(me, "data_path", lambda key: f)
    good = {"files": {"k": hashlib.sha256(f.read_bytes()).hexdigest()}}
    assert me.load_json(good, "k") == {"a": 1}
    with pytest.raises(me.EntryError):
        me.load_json({"files": {"k": "0" * 64}}, "k")
    with pytest.raises(me.EntryError):
        me.load_json({"files": {}}, "k")


def test_quarantine_paths(tmp_path):
    for rel in ("a/ens/gefs/LEBL/2026-06.parquet", "ens_fog/gefs/GCLP/2026-11.parquet", "x/ifs/LEBL/2026-06.parquet"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes(b"x")
    got = {p.relative_to(tmp_path).as_posix(): r for r, p in me.quarantine_files(tmp_path)}
    assert got == {"a/ens/gefs/LEBL/2026-06.parquet": "ens/gefs/LEBL/2026-06.parquet",
                   "ens_fog/gefs/GCLP/2026-11.parquet": "ens_fog/gefs/GCLP/2026-11.parquet",
                   "x/ifs/LEBL/2026-06.parquet": None}


# --------------------------------------------------------------------------- the opening script with E-1
def test_dry_run_with_e1_sensitivity(tmp_path):
    paths = OT.dry_world(tmp_path)
    fr = json.loads(paths.frozen.read_text())
    fr["dry_e1_differs"] = True
    paths.frozen.write_text(json.dumps(fr, indent=1))
    s = OT.run(paths)
    rec = json.loads(paths.opened.read_text())
    assert rec["e1"]["sensitivity_required"] and rec["e1"]["sensitivity_predictions"]["sha256"]
    assert (paths.out / OT.E1_TABLE).is_file()
    sens = paths.out / "sensitivity_kaggle_gefs" / "contrasts.csv"
    assert sens.is_file() and s["e1_sensitivity"]["which"] == "kaggle_gefs"
    assert s["e1"]["sensitivity_required"] and rec["status"] == "completed"
    # the E-1 stage ran after the main seal and before the labels
    assert rec["predictions"]["sealed_utc"] <= rec["e1"]["compared_utc"] <= rec["labels"]["read_utc"]


def test_dry_run_without_e1_difference(tmp_path):
    paths = OT.dry_world(tmp_path)
    s = OT.run(paths)
    rec = json.loads(paths.opened.read_text())
    assert not rec["e1"]["sensitivity_required"] and "sensitivity_predictions" not in rec["e1"]
    assert "e1_sensitivity" not in s and not (paths.out / "sensitivity_kaggle_gefs").exists()


def test_freeze_refused_after_opening(tmp_path):
    paths = OT.Paths(tmp_path, tmp_path, tmp_path / "m.json", tmp_path / "a.json")
    paths.opened.write_text("{}")
    with pytest.raises(OT.OpeningRefused, match="final"):
        OT.freeze(paths)


def test_guard_requires_referenced_files_pinned(tmp_path):
    paths = OT.dry_world(tmp_path)
    fr = json.loads(paths.frozen.read_text())
    fr["models"] = {"wind": {"B": ["$AWR_DATA_DIR/phase7/m3/not_pinned.pkl"]}}
    paths.frozen.write_text(json.dumps(fr))
    with pytest.raises(OT.OpeningRefused, match="not pinned"):
        OT.guard(paths)


# --------------------------------------------------------------------------- MDE of the freeze
def _val(seed=0, airports=("LEBL", "LEPA", "LEAL")):
    rng = np.random.default_rng(seed)
    t = pd.date_range("2023-01-01", "2024-12-31", freq="D", tz="UTC")
    rows = []
    for a in airports:
        o = (rng.random(t.size) < 0.2).astype(float)
        c = np.full(t.size, 0.2)
        a0 = np.clip(0.2 + 0.2 * (o - 0.2) + rng.normal(0, 0.15, t.size), 0.01, 0.99)
        b = np.clip(0.2 + 0.5 * (o - 0.2) + rng.normal(0, 0.10, t.size), 0.01, 0.99)
        rows.append(pd.DataFrame({"icao": a, "init_time": t, "case_key": t + pd.Timedelta(hours=12), "o": o,
                                  "p_B": b, "p_A0": a0, "p_C": c}))
    return pd.concat(rows, ignore_index=True)


def test_mde_table(monkeypatch):
    monkeypatch.setitem(ct.HAZARD_AIRPORTS, "wind", ("LEBL", "LEPA", "LEAL"))
    val = _val()
    rare = val[val.icao == "LEAL"].index
    val.loc[rare, "o"] = 0.0
    val.loc[rare[:5], "o"] = 1.0  # LEAL: 5 events, below the minimum sample
    t = mz.mde_table("wind", val)
    pr = t[t.contrast_id == "principal.wind.improvement"].set_index("window")
    assert pr.loc["test", "airports"] == "LEBL,LEPA" and pr.loc["test", "n_blocks"] == 100
    assert pr.loc["prospective_46", "mde"] > pr.loc["test", "mde"]
    seal = t.set_index("contrast_id")
    assert seal.loc["seal.wind.LEAL.B-A0", "label"] == "n/r en validación"
    assert seal.loc["seal.wind.LEBL.B-A0", "gain_validation"] < 0
    assert set(t["label"]) <= {"con potencia", "sin potencia", "n/r en validación"}


def test_reportable_rule():
    v = _val(airports=("LEBL",))
    assert mz.reportable(v)
    assert not mz.reportable(v.iloc[:150])  # fewer than 30 blocks
    assert not mz.reportable(v.assign(o=0.0))
    assert mz.test_blocks() == 100


# --------------------------------------------------------------------------- G3 review: F1, D1, D2
def _real_names_frame(seed=0):
    """Wind predictions with the REAL event names of ``m4_entry.wind_event_rows`` (E4 file and
    ``crosswind_spain.event_ids``) and synthetic probabilities, over the test calendar."""
    rng = np.random.default_rng(seed)
    days = pd.date_range("2025-01-01", "2026-11-27", freq="D", tz="UTC")
    rows = []
    for icao in ct.WIND_AIRPORTS:
        eff = me.cs.effective_event(icao).event_id
        for eid, name, with_b in me.wind_event_rows(icao, eff):
            d = pd.DataFrame({"hazard": "wind", "icao": icao, "event": name, "init_time": days,
                              "valid_time": days + pd.Timedelta(hours=12), "lead_h": 12.0, "night": np.nan})
            o = (rng.random(len(d)) < 0.12).astype(float)
            d["o"] = o
            d["p_A0"] = np.clip(0.3 + 0.2 * (o - 0.3) + rng.normal(0, 0.1, len(d)), 0, 1)
            d["p_A0_nocorr"], d["p_C"], d["p_P"] = d["p_A0"], 0.3, 0.3
            if with_b:
                d["p_B"] = d["p_STAR"] = np.clip(d["p_A0"] + 0.05 * (o - 0.3), 0, 1)
            rows.append(d)
    df = pd.concat(rows, ignore_index=True)
    df["case_id"] = df["init_time"].dt.strftime("%Y%m%d") + "_12"
    return df


def test_s5_common_20_10_has_the_ten_airports():
    """F1: the 20/10 rows exist at the ten airports, also where 20/10 is the effective event; S5 is a mean over
    the ten (fails with fewer)."""
    names = {a: {n for _, n, _ in me.wind_event_rows(a, me.cs.effective_event(a).event_id)} for a in ct.WIND_AIRPORTS}
    assert all("common_20_10" in v and "main" in v and "common_15_10" in v for v in names.values())
    assert sum("main" in v and me.cs.effective_event(a).event_id == "comun_20_10" for a, v in names.items()) == 7
    df = _real_names_frame()
    inv = ct.load_inventory()
    fr = {"b_is": {"wind": "V5", "fog": "N7"}, "star": {"wind": "V1", "fog": "N1"}, "a1_is": {"fog": "N1"},
          "not_applicable": mz.not_applicable(inv, {"wind": "V5", "fog": "N7"}, {"wind": "V1", "fog": "N1"},
                                              {"fog": "N1"})}
    res, _ = OT.evaluate(df, fr, 7, inv)
    s5 = res["S5.wind.common_20_10.A0-C"]
    assert s5.defined and len(s5.units) == 10, s5.units
    assert len(res["S5.wind.common_15_10.A0-C"].units) == 10
    assert not res["S5.wind.common_20_10.B-A0"].defined
    assert res["S5.wind.common_20_10.B-A0"].reason.startswith("no B")


def test_labels_of_the_duplicated_20_10_rows():
    """F1, label path: for an airport whose effective event is the 20/10, ``main`` and ``common_20_10`` get the
    same observed labels from the real ``crosswind_spain`` code."""
    t = pd.date_range("2025-03-01", periods=24 * 20, freq="30min", tz="UTC")
    rng = np.random.default_rng(3)
    metar = pd.DataFrame({"valid": t, "drct": rng.integers(0, 36, t.size) * 10.0, "sknt": rng.integers(0, 40, t.size).astype(float),
                          "gust": np.nan, "is_vrb": False, "metar": ""})

    class FakeReader:
        def metar(self, icao, columns=None):
            return metar.copy()

    valid = pd.date_range("2025-03-02", periods=40, freq="3h", tz="UTC")
    keys = pd.concat([pd.DataFrame({"hazard": "wind", "icao": "GCLP", "event": ev, "case_id": valid.strftime("%Y%m%d%H"),
                                    "init_time": valid.normalize(), "valid_time": valid, "lead_h": 12.0, "night": np.nan})
                      for ev in ("main", "common_20_10", "common_15_10")], ignore_index=True)
    lab = me.labels(None, keys, {"e4_file": "results/phase7/g0/event_assignment.csv"}, reader=FakeReader())
    a = lab[lab.event == "main"].set_index("case_id")["o"]
    b = lab[lab.event == "common_20_10"].set_index("case_id")["o"]
    assert a.notna().sum() > 30 and a.equals(b)
    assert not a.equals(lab[lab.event == "common_15_10"].set_index("case_id")["o"]) or a.sum() == 0


def test_not_applicable_declared_and_published(tmp_path):
    """D1: the declared contrasts come out "no aplica" (p = 1), not "n/r", even when every arm column exists."""
    inv = ct.load_inventory()
    na = mz.not_applicable(inv, {"wind": "V5", "fog": "N7"}, {"wind": "V1", "fog": "N1"}, {"fog": "N1"})
    assert set(na) == {"S4.fog.XI4hgb-C", "S4.fog.B-XI4hgb", "S5.wind.common_20_10.B-A0", "S5.wind.common_15_10.B-A0",
                       "S6.fog.night2.A0-C", "S6.fog.night2.B-A0", "S8.fog.V1500_oct_mar.B-A0"}
    paths = OT.dry_world(tmp_path)
    fr = json.loads(paths.frozen.read_text())
    fr["not_applicable"] = na
    paths.frozen.write_text(json.dumps(fr, indent=1))
    OT.run(paths)
    t = pd.read_csv(paths.out / "contrasts.csv").set_index("contrast_id")
    assert (t.loc[list(na), "verdict"] == "no aplica").all() and (t.loc[list(na), "p"] == 1.0).all()


def test_provenance_is_checked():
    """D2: obs_time_max / avail_assumed per case and arm, refused after the availability."""
    df = pd.DataFrame({"init_time": pd.to_datetime(["2025-02-01", "2025-02-02"], utc=True),
                       "obs_time_max_A0": pd.to_datetime(["2025-01-31 21:00", "2025-02-01 21:00"], utc=True),
                       "obs_time_max_B": pd.to_datetime(["2025-02-01 07:00", "2025-02-02 06:50"], utc=True)})
    out = me.add_provenance(df.copy())
    assert (out["avail_assumed_B"] - out["obs_time_max_B"] == cu.LAT_METAR).all()
    assert out["avail_assumed_P"].isna().all()
    late = df.copy()
    late.loc[1, "obs_time_max_B"] = pd.Timestamp("2025-02-02 07:31", tz="UTC")  # + 10 min > 07:40
    with pytest.raises(cu.CustodyError):
        me.add_provenance(late)
    keys = OT._synthetic_cases().drop(columns="_o").head(5).copy()
    keys["avail_assumed_B"] = keys["init_time"] + pd.Timedelta(hours=8)
    with pytest.raises(OT.OpeningRefused, match="availability"):
        OT.check_predictions(keys)


def test_refreeze_needs_a_reason(tmp_path):
    paths = OT.Paths(tmp_path, tmp_path, tmp_path / "m.json", tmp_path / "a.json")
    paths.frozen.write_text("{}")
    with pytest.raises(OT.OpeningRefused, match="--reason"):
        OT.freeze(paths)


# --------------------------------------------------------------------------- inputs left in place (annulled opening 2026-12-02)
SMALL = me.Window("2025-01-01", "2025-03-01", test=True)  # months 2025-01, 2025-02; warm-up 2024-09 .. 2024-12


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _input_world(tmp_path, lezl_in_place=True):
    """A miniature data directory shaped like the real one for LEZL: wind ens months in custody, ens_fog
    2025+ months of LEZL left IN PLACE by M1 (pinned by phase 3, an exception of the manifest), METAR split."""
    d = tmp_path / "data"
    files, entries, exceptions = {}, {}, {}
    body = _ens().to_parquet(index=False)
    custody = cu.custody_dir(d)

    def put(path: Path, data=body):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return _sha(data)

    for m in ("ifs", "gefs"):
        for mo in SMALL.warmup:
            for root in ("ens", "ens_fog"):
                rel = f"{root}/{m}/LEZL/{mo}.parquet"
                files[rel] = {"kind": root, "icao": "LEZL", "sha256": put(d / rel)}
        for mo in SMALL.months:
            rel = f"ens/{m}/LEZL/{mo}.parquet"
            entries[rel] = {"kind": "ens", "original": {"path": rel, "sha256": put(custody / rel)}}
            rel = f"ens_fog/{m}/LEZL/{mo}.parquet"
            if lezl_in_place:
                exceptions[rel] = {"sha256": put(d / rel), "pinned_by": ["results/phase3/run_manifest.json"],
                                   "status": "left in place, not split; has rows on or after the cut"}
    src = "metar_ext/LEZL.parquet"
    files[f"phase7/dev/{src}"] = {"kind": "metar_dev", "icao": "LEZL", "source": src,
                                  "sha256": put(d / "phase7/dev" / src)}
    entries[src] = {"kind": "metar", "original": {"path": src, "sha256": put(custody / src)},
                    "test": {"path": cu.test_part_rel(src), "sha256": put(custody / cu.test_part_rel(src))}}
    man, al = tmp_path / "manifest.json", tmp_path / "allow.json"
    man.write_text(json.dumps({"entries": entries, "exceptions": exceptions}))
    al.write_text(json.dumps({"files": files}))
    frozen = {"population": {"wind": {"airports": ["LEZL"]}, "fog": {"airports": []}}}
    return d, man, al, frozen


def _order(tmp_path):
    f, o = tmp_path / "frozen.json", tmp_path / "opened.json"
    f.write_text("{}")
    o.write_text(json.dumps({"frozen_sha256": _sha(f.read_bytes())}))
    return cu.authorize_opening(f, o)


def test_input_check_finds_the_lezl_ens_fog_left_in_place(tmp_path):
    d, man, al, frozen = _input_world(tmp_path)
    assert me.missing_inputs(frozen, SMALL, man, al, d) == []
    # the annulled opening: the files exist in place but the manifest does not list them -> named, before reserving
    m = json.loads(man.read_text())
    m["exceptions"] = {}
    man.write_text(json.dumps(m))
    miss = me.missing_inputs(frozen, SMALL, man, al, d)
    assert len(miss) == 4 and all("ens_fog/" in x and "/LEZL/2025-0" in x for x in miss)


def test_input_check_names_a_file_that_is_not_there(tmp_path):
    d, man, al, frozen = _input_world(tmp_path)
    (d / "ens_fog/gefs/LEZL/2025-02.parquet").unlink()
    (cu.custody_dir(d) / "ens/ifs/LEZL/2025-01.parquet").unlink()
    (cu.custody_dir(d) / cu.test_part_rel("metar_ext/LEZL.parquet")).unlink()
    miss = me.missing_inputs(frozen, SMALL, man, al, d)
    assert len(miss) == 3
    assert any(x.startswith("ens_fog/gefs/LEZL/2025-02.parquet") for x in miss)
    assert any(x.startswith("ens/ifs/LEZL/2025-01.parquet") for x in miss)
    assert any(x.startswith("metar:LEZL") for x in miss)


def test_test_reader_reads_the_in_place_files_with_the_order_and_their_hash(tmp_path):
    d, man, al, _ = _input_world(tmp_path)
    r = me.TestReader(_order(tmp_path), manifest=man, allowlist=al, data_dir=d)
    assert r.months("ifs", "LEZL", "ens_fog", SMALL.months) == SMALL.months  # before the fix: [] -> concat error
    pd.testing.assert_frame_equal(r.ens("ifs", "LEZL", "2025-01", root="ens_fog"), _ens())
    assert r.ens("gefs", "LEZL", "2025-02").shape == _ens().shape  # a custody month
    (d / "ens_fog/ifs/LEZL/2025-02.parquet").write_bytes(_ens(seed=5).to_parquet(index=False))
    with pytest.raises(cu.CustodyError, match="SHA-256"):
        r.ens("ifs", "LEZL", "2025-02", root="ens_fog")
    with pytest.raises(me.EntryError, match="not found"):  # a missing month is an error, never a silent drop
        r.months("ifs", "LEZL", "ens_fog", SMALL.months + ["2025-03"])
    with pytest.raises(cu.CustodyError):
        me.TestReader(None, manifest=man, allowlist=al, data_dir=d)


@pytest.mark.data
def test_real_inputs_resolve_by_name():
    """The real freeze: every input of the test resolves (names and stat only), including the 46 ens_fog months
    of LEZL left in place, and the AIFS files are not an input of any arm."""
    fr = json.loads((ROOT / "results/phase7/frozen_choices.json").read_text())
    req = me.required_inputs(fr)
    assert not any("/aifs/" in k for k in req)
    assert sum(k.startswith(("ens_fog/ifs/LEZL/2025", "ens_fog/gefs/LEZL/2025", "ens_fog/ifs/LEZL/2026",
                             "ens_fog/gefs/LEZL/2026")) for k in req) == 46
    if not cu.MANIFEST_PATH.is_file() or not cu.ALLOWLIST_PATH.is_file():
        pytest.skip("no custody manifest on this machine")
    assert me.check_inputs(fr) == []

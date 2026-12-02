"""Tests of the prospective pipeline, block M6 (plan v4, section 9): windows, deadlines, manifest, lost passes,
usable blocks, keys without probabilities, delays, the blind counter and the evaluator's guards."""
import ast
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from awr import a0_surface as a0
from awr import prospective as pr
from awr import prospective_blind as pb
from awr import prospective_common as pc
from awr import prospective_eval as pe

REPO = Path(pc.REPO)
A0_DIR = REPO / "results" / "phase7" / "a0"
H = "ab" * 32


def ts(s):
    return pd.Timestamp(s, tz="UTC")


# --------------------------------------------------------------------------- window and opening dates (9.1)
def test_day0_is_the_first_pass_strictly_after_the_freeze():
    assert pc.day0_after("2026-12-14 12:00") == ts("2026-12-15")
    assert pc.day0_after("2026-12-14 00:00") == ts("2026-12-15")  # a pass at the very instant is not "after"
    assert pc.day0_after("2026-12-13 23:59:59") == ts("2026-12-14")


def test_window_is_46_weeks_322_days():
    assert pc.WINDOW_WEEKS == 46 and pc.WINDOW_DAYS == 322
    d0 = ts("2026-12-15")
    assert pc.window_last_pass(d0) == d0 + pd.Timedelta(days=321)
    assert pc.block_of(d0, d0) == 0 and pc.block_of(d0 + pd.Timedelta(days=6, hours=12), d0) == 0
    assert pc.block_of(d0 + pd.Timedelta(days=7), d0) == 1


def test_openings_reproduce_the_orientative_dates_of_the_plan():
    surface = pc.day0_after("2026-12-14")
    upper = pc.day0_after("2026-12-21")
    assert pc.earliest_opening("wind", surface) == ts("2027-11-08")
    assert pc.earliest_opening("icing", upper) == ts("2027-11-18")
    assert pc.earliest_opening("turbulence", upper) == ts("2027-11-18")
    assert pc.earliest_opening("contrails", upper) == ts("2027-12-11")
    assert pc.earliest_opening("fog", surface) == ts("2028-04-03")
    # a day later at the freeze moves the opening by a day, except fog
    assert pc.earliest_opening("wind", pc.day0_after("2026-12-15")) == ts("2027-11-09")
    assert pc.earliest_opening("fog", pc.day0_after("2026-12-15")) == ts("2028-04-03")


def test_last_label_needed_covers_the_longest_lead():
    d0 = ts("2026-12-15")
    assert pc.last_label_needed("wind", d0) == ts("2027-11-01") + pd.Timedelta(hours=72)
    assert pc.last_label_needed("fog", d0) == ts("2028-03-31") + pd.Timedelta(hours=60)


# --------------------------------------------------------------------------- deadlines (9.2)
@pytest.mark.parametrize("risk,valid,expected", [
    ("wind", "2027-01-02 09:00", "2027-01-02 06:00"),  # valid - 3 h
    ("fog", "2027-01-03 00:00", "2027-01-03 00:00"),  # 00 UTC of the target night
    ("icing", "2027-01-03 12:00", "2027-01-03 11:00"),  # PIREP: valid - 1 h
    ("turbulence", "2027-01-03 12:00", "2027-01-03 11:00"),
    ("contrails", "2027-01-02 12:00", "2027-01-02 10:00"),  # sounding: valid - 2 h
])
def test_case_deadline_per_truth(risk, valid, expected):
    assert pc.case_deadline(risk, valid) == ts(expected)


def test_k7_confirmatory_only_if_the_receipt_is_strictly_before_the_deadline():
    dl = pc.case_deadline("wind", "2027-01-02 12:00")  # 09:00
    assert pc.is_confirmatory("2027-01-02 08:59:59", dl)
    assert not pc.is_confirmatory("2027-01-02 09:00:00", dl)
    assert not pc.is_confirmatory(None, dl)


def test_wind_nine_hour_lead_is_never_confirmatory_with_the_usual_pass_time():
    # the pass is generated after 07:40 UTC and the 9 h lead (valid 09 UTC) has its deadline at 06 UTC
    assert not pc.is_confirmatory("2027-01-02 08:00", pc.case_deadline("wind", "2027-01-02 09:00"))
    assert pc.is_confirmatory("2027-01-02 08:00", pc.case_deadline("wind", "2027-01-02 12:00"))


# --------------------------------------------------------------------------- manifest (9.2)
def arms_wind():
    return [pr.arm_from_artifact(A0_DIR / "wind_A0.json", "A0"), pr.ArmRef("B", "bb" * 32),
            pr.ArmRef("C", "cc" * 32, "reference")]


def wind_cases(init="2027-01-02", leads=(9, 12, 24), sites=("LEMD", "LEMG")):
    i = ts(init)
    return [{"site": s, "level": None, "lead_h": lead, "valid_time": i + pd.Timedelta(hours=lead),
             "p": {"A0": 0.1 + 0.01 * lead / 3, "B": 0.2, "C": 0.15}} for s in sites for lead in leads]


def make_manifest(init="2027-01-02", **kw):
    return pr.build_manifest("wind", init, kw.pop("cases", wind_cases(init)), kw.pop("arms", arms_wind()),
                             {"awr/crosswind.py": H}, {"ens_sha": H}, generated_at=f"{init} 07:55",
                             day0=kw.pop("day0", "2026-12-15"), **kw)


def test_the_arm_hashes_come_from_the_a0_artifacts_and_match_a0_surface():
    for name in ("wind_A0", "wind_A0_nocorr", "fog_L1_S2024"):
        art = json.loads((A0_DIR / f"{name}.json").read_text())
        arm = pr.arm_from_artifact(A0_DIR / f"{name}.json")
        assert arm.inference_sha256 == art["inference_sha256"] == a0.inference_hash(art) == pc.inference_hash(art)
        assert arm.name == "A0"


def test_a_tampered_artifact_is_refused(tmp_path):
    bad = json.loads((A0_DIR / "wind_A0.json").read_text())
    bad["procedure"]["window_days"] = 91
    p = tmp_path / "x.json"
    p.write_text(json.dumps(bad))
    with pytest.raises(pc.ProspectiveError, match="inference hash"):
        pr.arm_from_artifact(p)


def test_manifest_seals_arms_deadlines_and_probabilities():
    m = make_manifest()
    assert set(m["arms"]) == {"A0", "B", "C"} and all(len(a["inference_sha256"]) == 64 for a in m["arms"].values())
    assert m["arms"]["A0"]["inference_sha256"] == json.loads((A0_DIR / "wind_A0.json").read_text())["inference_sha256"]
    assert m["block"] == 2 and m["truth"] == "metar_wind" and m["generated_at"] == "2027-01-02T07:55:00Z"
    nine = next(c for c in m["cases"] if c["lead_h"] == 9)
    assert nine["deadline"] == "2027-01-02T06:00:00Z" and set(nine["p"]) == {"A0", "B", "C"}


def test_manifest_without_the_hash_of_an_arm_is_refused():
    with pytest.raises(pc.ProspectiveError, match="inference hash"):
        make_manifest(arms=arms_wind()[:2])


def test_manifest_refuses_missing_or_invalid_probabilities_and_bad_times():
    bad = wind_cases()
    del bad[0]["p"]["B"]
    with pytest.raises(pc.ProspectiveError, match="without probability"):
        make_manifest(cases=bad)
    bad = wind_cases()
    bad[0]["p"]["A0"] = 1.2
    with pytest.raises(pc.ProspectiveError, match=r"\[0, 1\]"):
        make_manifest(cases=bad)
    bad = wind_cases()
    bad[0]["p"]["A0"] = float("nan")
    with pytest.raises(pc.ProspectiveError):
        make_manifest(cases=bad)
    bad = wind_cases()
    bad[0]["valid_time"] = ts("2027-01-02 10:00")
    with pytest.raises(pc.ProspectiveError, match="init \\+ lead"):
        make_manifest(cases=bad)
    with pytest.raises(pc.ProspectiveError, match="duplicate"):
        make_manifest(cases=wind_cases() + wind_cases()[:1])
    with pytest.raises(pc.ProspectiveError, match="SHA-256"):
        pr.build_manifest("wind", "2027-01-02", wind_cases(), arms_wind(), {"x": "nothex"}, {"y": H})
    with pytest.raises(pc.ProspectiveError, match="00 UTC"):
        pr.build_manifest("wind", "2027-01-02 06:00", wind_cases(), arms_wind(), {"x": H}, {"y": H})


def test_optional_arms_are_sealed_and_unknown_ones_refused():
    cases = wind_cases()
    for c in cases:
        c["p"]["A1"] = 0.3
    assert "A1" in make_manifest(cases=cases)["cases"][0]["p"]
    cases[0]["p"]["Z9"] = 0.3
    with pytest.raises(pc.ProspectiveError, match="not in the inventory"):
        make_manifest(cases=cases)


def test_altitude_risks_need_a0p_and_the_west_arm_of_icing():
    assert pc.REQUIRED_ARMS["icing"] == ("A0p", "B", "B_west", "C") and pc.REQUIRED_ARMS["turbulence"] == ("A0p", "B", "C")


def test_write_manifest_is_immutable_and_idempotent(tmp_path):
    m = make_manifest()
    rel, sha = pr.write_manifest(tmp_path, m)
    assert rel == "manifest/wind/20270102.json" and sha == pc.sha256_file(tmp_path / rel)
    assert pr.write_manifest(tmp_path, m) == (rel, sha)
    m2 = make_manifest()
    m2["cases"][0]["p"]["A0"] = 0.99
    with pytest.raises(pc.ProspectiveError, match="never changed"):
        pr.write_manifest(tmp_path, m2)
    assert pr.read_manifest(tmp_path / rel)["pass_date"] == "20270102"


def test_read_manifest_detects_a_deadline_that_does_not_follow_the_rule(tmp_path):
    m = make_manifest()
    m["cases"][0]["deadline"] = "2027-01-02T20:00:00Z"
    p = tmp_path / "m.json"
    p.write_text(json.dumps(m))
    with pytest.raises(pc.ProspectiveError, match="deadline"):
        pr.read_manifest(p)


def test_grid_manifest_seals_the_parquet_and_its_schema(tmp_path):
    import pyarrow as pa
    import pyarrow.parquet as pq

    init = ts("2027-01-03")
    rows = {"init_time": [init] * 4, "lead_h": [24, 24, 30, 30], "level_hpa": [850, 700, 850, 700],
            "lat": [40.0] * 4, "lon": [-100.0] * 4, "arm": ["A0p"] * 4, "p": np.float32([0.1, 0.2, 0.3, 0.4])}
    path = tmp_path / "grid" / "icing" / "20270103.parquet"
    path.parent.mkdir(parents=True)
    pq.write_table(pa.table(rows), path)
    ref = pr.grid_reference(path, "grid/icing/20270103.parquet")
    assert ref["rows"] == 4 and ref["sha256"] == pc.sha256_file(path)
    arms = [pr.ArmRef(a, H) for a in ("A0p", "B", "B_west")] + [pr.ArmRef("C", H, "reference")]
    m = pr.build_manifest("icing", init, [], arms, {"c": H}, {"i": H}, generated_at="2027-01-03 06:00", grid=ref)
    keys = pr.keys_from_manifest(m, H, tmp_path)
    assert len(keys) == 4 and "p" not in keys.columns and "arm" not in keys.columns
    assert (pd.to_datetime(keys["valid_time"], utc=True) - pd.to_datetime(keys["deadline"], utc=True) == pd.Timedelta(hours=1)).all()
    pq.write_table(pa.table({**rows, "p": np.float64([0.1] * 4)}), path)
    with pytest.raises(pc.ProspectiveError, match="float32"):
        pr.grid_reference(path, "grid/icing/20270103.parquet")
    with pytest.raises(pc.ProspectiveError, match="does not match the grid seal"):
        pr.keys_from_manifest(m, H, tmp_path)
    with pytest.raises(pc.ProspectiveError, match="only icing and turbulence"):
        pr.build_manifest("wind", "2027-01-02", wind_cases(), arms_wind(), {"c": H}, {"i": H}, grid=ref)


# --------------------------------------------------------------------------- lost passes (9.2)
def test_lost_passes_registry(tmp_path):
    d0 = ts("2026-12-15")
    for k in (0, 1, 3):
        pr.write_manifest(tmp_path, make_manifest(init=str((d0 + pd.Timedelta(days=k)).date())))
    assert pr.unaccounted_passes(tmp_path, "wind", d0, d0 + pd.Timedelta(days=4)) == ["20261217", "20261219"]
    rec = pr.register_missed(tmp_path, "wind", "2026-12-17", "quota", "IFS download over quota", recorded_at="2026-12-18")
    assert rec["cause"] == "quota" and rec["recorded_at"] == "2026-12-18T00:00:00Z"
    assert pr.unaccounted_passes(tmp_path, "wind", d0, d0 + pd.Timedelta(days=4)) == ["20261219"]
    with pytest.raises(pc.ProspectiveError, match="already"):
        pr.register_missed(tmp_path, "wind", "2026-12-17", "quota", "again")
    with pytest.raises(pc.ProspectiveError, match="has a manifest"):
        pr.register_missed(tmp_path, "wind", "2026-12-15", "other", "x")
    with pytest.raises(pc.ProspectiveError, match="cause"):
        pr.register_missed(tmp_path, "wind", "2026-12-19", "forgot", "x")
    with pytest.raises(pc.ProspectiveError, match="written cause"):
        pr.register_missed(tmp_path, "wind", "2026-12-19", "other", "  ")


def test_expected_passes_follow_the_cadence_and_its_changes():
    d0 = ts("2026-12-15")
    assert len(pr.expected_passes("wind", d0)) == 322
    assert len(pr.expected_passes("icing", d0)) == 161  # one every 2 days: the 161 passes of plan 9.4
    sched = [(d0 + pd.Timedelta(days=10), 72)]  # rounded up to the next block (day 14)
    got = pr.expected_passes("icing", d0, d0 + pd.Timedelta(days=22), sched)
    assert [(t - d0).days for t in got] == [0, 2, 4, 6, 8, 10, 12, 14, 17, 20]


# --------------------------------------------------------------------------- usable blocks (9.1)
def test_usable_block_with_daily_passes_needs_five_of_seven():
    d0 = ts("2026-12-15")
    sealed = [d0 + pd.Timedelta(days=k) for k in (0, 1, 2, 3, 4)] + [d0 + pd.Timedelta(days=7 + k) for k in (0, 1, 2, 3)]
    t = pc.block_table("wind", d0, sealed)
    assert len(t) == 46 and t.loc[0, "usable"] and not t.loc[1, "usable"] and t.loc[1, "n_sealed"] == 4
    assert pc.usable_blocks(t) == 1 and not pc.blocks_reportable(t)


def test_table_is_reportable_with_30_usable_blocks_of_46():
    d0 = ts("2026-12-15")
    days = [7 * b + k for b in range(30) for k in range(5)]
    assert pc.blocks_reportable(pc.block_table("contrails", d0, [d0 + pd.Timedelta(days=d) for d in days]))
    days = [7 * b + k for b in range(29) for k in range(5)]
    assert not pc.blocks_reportable(pc.block_table("contrails", d0, [d0 + pd.Timedelta(days=d) for d in days]))


def test_pirep_block_needs_two_passes_at_48h_and_72h_blocks_are_sensitivity():
    d0 = ts("2026-12-15")
    sealed = [d0 + pd.Timedelta(days=d) for d in (0, 2, 4, 6, 8, 10, 12, 14, 17, 20)]
    t = pc.block_table("icing", d0, sealed, [(d0 + pd.Timedelta(days=10), 72)])
    assert list(t["cadence_h"][:4]) == [48, 48, 72, 72]
    assert t.loc[0, "usable"] and t.loc[1, "usable"]
    assert not t.loc[2, "usable"] and t.loc[2, "sensitivity"] and t.loc[2, "n_sealed"] == 3  # sealed, but sensitivity
    one = pc.block_table("icing", d0, [d0, d0 + pd.Timedelta(days=9)])
    assert not one.loc[0, "usable"] and not one.loc[1, "usable"]  # one pass is not enough


# --------------------------------------------------------------------------- keys without probabilities (9.2)
def test_keys_file_has_no_probabilities_and_is_read_only(tmp_path):
    for init in ("2027-01-02", "2027-01-03"):
        pr.write_manifest(tmp_path / "repo", make_manifest(init=init))
    path, sha = pr.write_keys(tmp_path / "repo", "wind", tmp_path / "keys")
    k = pd.read_parquet(path)
    assert set(k.columns) <= set(pc.KEY_COLUMNS) and not {"p", "arm"} & set(k.columns)
    assert len(k) == 12 and sha == pc.sha256_file(path)
    assert (path.stat().st_mode & 0o777) == 0o444
    pr.write_keys(tmp_path / "repo", "wind", tmp_path / "keys")  # rewritable by the pipeline
    with pytest.raises(pc.ProspectiveError, match="allowed"):
        pc.assert_keys_schema([*pc.KEY_COLUMNS, "p"])
    with pytest.raises(pc.ProspectiveError, match="allowed"):
        pc.assert_keys_schema(["site", "prob_A0"])


# --------------------------------------------------------------------------- delays (9.1)
def test_delay_measure_gives_coverage_at_3_7_and_30_days():
    obs = pd.date_range("2027-01-01", periods=100, freq="h", tz="UTC")
    delay_h = np.r_[np.full(90, 10.0), np.full(5, 5 * 24.0), np.full(4, 20 * 24.0), [40 * 24.0]]
    df = pd.DataFrame({"obs_time": obs, "first_seen": obs + pd.to_timedelta(delay_h, unit="h")})
    r = pr.measure_delays(df, "pirep")
    assert r["coverage"] == {3: 0.90, 7: 0.95, 30: 0.99} and r["n"] == 100 and r["max_h"] == 960
    assert r["floor_days"] == 7 and not r["floor_holds"] and r["suggested_days"] == 30
    assert pr.measure_delays(df, "sounding")["floor_holds"]  # the 30-day floor covers 99 %
    assert pr.measure_delays(df, "metar")["floor_days"] == 3
    with pytest.raises(pc.ProspectiveError):
        pr.measure_delays(df, "radar")
    with pytest.raises(pc.ProspectiveError, match="before it was made"):
        pr.measure_delays(df.assign(first_seen=df["obs_time"] - pd.Timedelta(hours=1)), "metar")


# --------------------------------------------------------------------------- windows file and guards
WINDOWS = {"wind": {"freeze": "2026-12-14T10:00:00Z"}, "fog": {"freeze": "2026-12-14T10:00:00Z"},
           "icing": {"freeze": "2026-12-21T10:00:00Z"}, "contrails": {"freeze": "2026-12-21T10:00:00Z"}}


def test_no_window_file_fails_closed(tmp_path):
    with pytest.raises(pc.ProspectiveError, match="no window file"):
        pc.load_windows(tmp_path / "none.json")
    with pytest.raises(pc.ProspectiveError, match="not frozen"):
        pc.require_open_date("turbulence", "2030-01-01", WINDOWS)


def test_nothing_opens_before_the_opening_date():
    with pytest.raises(pc.ProspectiveError, match="closed until 2027-11-08"):
        pc.require_open_date("wind", "2027-11-07 23:59", WINDOWS)
    assert pc.require_open_date("wind", "2027-11-08", WINDOWS) == ts("2027-11-08")


def test_fog_in_lemd_is_never_open_before_2028_04_03_even_without_windows_or_a_bad_day0():
    with pytest.raises(pc.ProspectiveError, match="hard floor"):
        pc.require_open_date("fog", "2028-04-02 23:59", windows={})  # fails on the floor first
    with pytest.raises(pc.ProspectiveError, match="hard floor"):
        pc.require_open_date("fog", "2028-04-02", {"fog": {"day0": "2020-01-01"}})
    assert pc.require_open_date("fog", "2028-04-03", WINDOWS) == ts("2028-04-03")


def test_opening_needs_the_labels_of_the_last_day():
    with pytest.raises(pc.ProspectiveError, match="not published"):
        pc.require_open_date("wind", "2027-11-08", WINDOWS, labels_through="2027-11-03")
    pc.require_open_date("wind", "2027-11-08", WINDOWS, labels_through="2027-11-04 12:00")


def test_day0_must_follow_the_freeze():
    with pytest.raises(pc.ProspectiveError, match="not the first 00 UTC"):
        pc.day0_of("wind", {"wind": {"freeze": "2026-12-14T10:00:00Z", "day0": "2026-12-20"}})


def test_pirep_and_sounding_labels_are_not_downloaded_before_the_opening_but_metar_is():
    with pytest.raises(pc.ProspectiveError, match="label download"):
        pc.require_label_download("icing", "2027-06-01", WINDOWS)
    with pytest.raises(pc.ProspectiveError, match="label download"):
        pc.require_label_download("contrails", "2027-06-01", WINDOWS)
    pc.require_label_download("wind", "2027-06-01", WINDOWS)  # METAR is read daily
    pc.require_label_download("fog", "2027-06-01", WINDOWS)
    pc.require_label_download("icing", "2027-11-18", WINDOWS)


# --------------------------------------------------------------------------- blind counter (9.2)
def test_the_blind_counter_imports_nothing_that_reads_probabilities():
    tree = ast.parse(Path(pb.__file__).read_text())
    mods = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            mods.add(n.module)
    assert {m for m in mods if m.startswith("awr")} == {"awr.prospective_common"}
    common = ast.parse(Path(pc.__file__).read_text())
    assert not any(isinstance(n, (ast.Import, ast.ImportFrom)) and "awr." in ast.unparse(n) for n in ast.walk(common))
    assert not any(isinstance(n, ast.Attribute) and n.attr in ("read_manifest", "list_manifests") for n in ast.walk(tree))


def blind_fixture(tmp_path, n_days=250, event_rate=0.06, seed=0, sealed=True):
    """A wind keys file of two sites over ``n_days`` daily passes, 2 leads, with labels and server receipts."""
    d0 = ts("2026-12-15")
    rng = np.random.default_rng(seed)
    repo = tmp_path / "repo"
    labels, rec = [], {}
    for k in range(n_days):
        init = d0 + pd.Timedelta(days=k)
        cases = [{"site": s, "level": None, "lead_h": lead, "valid_time": init + pd.Timedelta(hours=lead),
                  "p": {"A0": 0.1, "B": 0.2, "C": 0.15}} for s in ("LEMD", "LEMG") for lead in (24, 48)]
        m = pr.build_manifest("wind", init, cases, arms_wind(), {"c": H}, {"i": H}, generated_at=init + pd.Timedelta(hours=8),
                              day0=d0)
        _, sha = pr.write_manifest(repo, m)
        if sealed:
            rec[sha] = init + pd.Timedelta(hours=9)  # server receipt: before every deadline of leads >= 12 h
        for c in cases:
            labels.append({"site": c["site"], "level": pd.NA, "init_time": m["init_time"], "lead_h": c["lead_h"],
                           "event": bool(rng.random() < event_rate)})
    keys, _ = pr.write_keys(repo, "wind", tmp_path / "keys")
    lab = pd.DataFrame(labels).astype({"level": "Int64", "lead_h": "Int64"})
    return keys, lab, rec


def test_blind_counter_counts_reportable_tables_and_runs_once(tmp_path):
    keys, lab, rec = blind_fixture(tmp_path)
    tables = {"LEMD": {"filter": {"site": ["LEMD"]}}, "LEMG": {"filter": {"site": ["LEMG"]}}}
    with pytest.raises(pc.ProspectiveError, match="closed until"):
        pb.run_blind_counter("wind", keys, lab, rec, tables, windows=WINDOWS, now="2027-11-07", out_dir=tmp_path / "out")
    rep = pb.run_blind_counter("wind", keys, lab, rec, tables, windows=WINDOWS, now="2027-11-08", out_dir=tmp_path / "out")
    assert rep["n_eligible"] == rep["n_keys"] == 250 * 4 and rep["usable_blocks"] == 36
    t = rep["tables"]["LEMD"]
    assert t["status"] == "reportable" and t["blocks"] == 36 and t["failed"] == [] and t["n_cases"] == 500
    assert t["hours_event"] >= 20 and t["weeks_no_event"] >= 10
    assert (tmp_path / "out" / "wind.json").is_file()
    with pytest.raises(pc.ProspectiveError, match="runs once"):
        pb.run_blind_counter("wind", keys, lab, rec, tables, windows=WINDOWS, now="2027-11-09", out_dir=tmp_path / "out")
    assert pb.load_report("wind", tmp_path / "out")["keys_sha256"] == pc.sha256_file(keys)


def test_blind_counter_marks_unreportable_tables_and_reconstructed_cases(tmp_path):
    keys, lab, rec = blind_fixture(tmp_path, n_days=250, event_rate=0.002)
    rep = pb.run_blind_counter("wind", keys, lab, rec, {"LEMD": {"filter": {"site": ["LEMD"]}}}, windows=WINDOWS,
                               now="2027-11-08", out_dir=tmp_path / "o1")
    assert rep["tables"]["LEMD"]["status"] == "no reportable" and {"hours", "weeks"} <= set(rep["tables"]["LEMD"]["failed"])
    # no receipt at all: every case is reconstructed, nothing counts
    keys, lab, _ = blind_fixture(tmp_path / "b", sealed=False)
    rep = pb.run_blind_counter("wind", keys, lab, {}, {"LEMD": {"filter": {"site": ["LEMD"]}}}, windows=WINDOWS,
                               now="2027-11-08", out_dir=tmp_path / "o2")
    assert rep["n_eligible"] == 0 and rep["n_reconstructed"] == rep["n_keys"] and rep["tables"]["LEMD"]["status"] == "no reportable"
    assert "usable_blocks" in rep["tables"]["LEMD"]["failed"]


def test_blind_counter_uses_only_cases_that_beat_their_deadline(tmp_path):
    keys, lab, rec = blind_fixture(tmp_path, n_days=250)
    late = {sha: t + pd.Timedelta(hours=30) for sha, t in rec.items()}  # after every 24 h and 48 h deadline? 24 h: 21:00
    rep = pb.run_blind_counter("wind", keys, lab, late, {"all": {}}, windows=WINDOWS, now="2027-11-08", out_dir=tmp_path / "o")
    assert rep["n_eligible"] < rep["n_keys"]  # the 24 h lead (deadline 21 UTC of day D) lost its receipt; the 48 h one did not
    assert rep["n_eligible"] == 250 * 2


def test_blind_counter_refuses_a_keys_file_with_probabilities(tmp_path):
    keys, lab, rec = blind_fixture(tmp_path, n_days=3)
    df = pd.read_parquet(keys)
    bad = tmp_path / "bad.parquet"
    df.assign(p_A0=0.1).to_parquet(bad)
    with pytest.raises(pc.ProspectiveError, match="allowed"):
        pb.read_keys(bad)


def test_class_row_minimum_for_the_west(tmp_path):
    m = pd.DataFrame({"valid_time": ["2027-01-01T00:00:00Z"] * 3, "init_time": ["2027-01-01T00:00:00Z"] * 3,
                      "event": [True, False, False]})
    assert pb.count_table(m, ts("2026-12-15"), min_class_rows=100)["failed"].count("class_rows") == 1


# --------------------------------------------------------------------------- evaluator (9.2)
def order_files(tmp_path, risk="wind", ok=True):
    frozen = tmp_path / "frozen_choices.json"
    frozen.write_text('{"frozen": true}\n')
    order = tmp_path / "order.json"
    order.write_text(json.dumps({"risk": risk, "authorization": "G4", "authorized_by": "coordinator",
                                 "frozen_sha256": pc.sha256_file(frozen) if ok else "0" * 64}))
    wpath = tmp_path / "windows.json"
    wpath.write_text(json.dumps(WINDOWS))
    return frozen, order, wpath


def test_the_evaluator_does_not_start_before_the_opening_date(tmp_path):
    frozen, order, wpath = order_files(tmp_path)
    with pytest.raises(pc.ProspectiveError, match="closed until"):
        pe.authorize_opening("wind", order, frozen_path=frozen, opened_path=tmp_path / "opened.json", windows_path=wpath,
                             now="2027-11-07")
    assert not (tmp_path / "opened.json").exists()  # nothing recorded, nothing read


def test_fog_evaluator_is_closed_before_2028_04_03(tmp_path):
    frozen, order, wpath = order_files(tmp_path, "fog")
    with pytest.raises(pc.ProspectiveError, match="hard floor"):
        pe.authorize_opening("fog", order, frozen_path=frozen, opened_path=tmp_path / "opened.json", windows_path=wpath,
                             now="2028-04-02 23:59")
    tok = pe.authorize_opening("fog", order, frozen_path=frozen, opened_path=tmp_path / "opened.json", windows_path=wpath,
                               now="2028-04-03")
    assert tok.risk == "fog"


def test_the_evaluator_needs_the_g4_order_naming_the_frozen_choices(tmp_path):
    frozen, order, wpath = order_files(tmp_path, ok=False)
    kw = dict(frozen_path=frozen, opened_path=tmp_path / "opened.json", windows_path=wpath, now="2027-11-08")
    with pytest.raises(pc.ProspectiveError, match="SHA-256 of the frozen"):
        pe.authorize_opening("wind", order, **kw)
    with pytest.raises(pc.ProspectiveError, match="no opening order"):
        pe.authorize_opening("wind", tmp_path / "missing.json", **kw)
    frozen, order2, wpath = order_files(tmp_path, "icing")
    with pytest.raises(pc.ProspectiveError, match="not a G4"):
        pe.authorize_opening("wind", order2, **kw | {"frozen_path": frozen})


def test_the_opening_is_recorded_before_anything_is_read_and_happens_once(tmp_path):
    frozen, order, wpath = order_files(tmp_path)
    kw = dict(frozen_path=frozen, opened_path=tmp_path / "opened.json", windows_path=wpath, now="2027-11-08")
    tok = pe.authorize_opening("wind", order, **kw)
    log = json.loads((tmp_path / "opened.json").read_text())["openings"]
    assert log[0]["risk"] == "wind" and log[0]["order_sha256"] == pc.sha256_file(order) and log[0]["opened_at"] == "2027-11-08T00:00:00Z"
    with pytest.raises(pc.ProspectiveError, match="one opening"):
        pe.authorize_opening("wind", order, **kw)
    assert tok.risk == "wind"


def test_an_evaluator_cannot_be_made_without_the_token_or_after_the_record_is_removed(tmp_path):
    frozen, order, wpath = order_files(tmp_path)
    with pytest.raises(pc.ProspectiveError, match="made only by"):
        pe.ProspectiveOpening("wind", "x", "y", tmp_path / "o.json", None, None)
    with pytest.raises(pc.ProspectiveError):
        pe.Evaluator(object())
    kw = dict(frozen_path=frozen, opened_path=tmp_path / "opened.json", windows_path=wpath, now="2027-11-08")
    tok = pe.authorize_opening("wind", order, **kw)
    ev = pe.Evaluator(tok, now=lambda: ts("2027-11-08"), blind_dir=tmp_path / "blind")
    (tmp_path / "opened.json").write_text('{"openings": []}')
    with pytest.raises(pc.ProspectiveError, match="not recorded"):
        ev.blind_report()


def test_every_evaluator_call_rechecks_the_date(tmp_path):
    frozen, order, wpath = order_files(tmp_path)
    kw = dict(frozen_path=frozen, opened_path=tmp_path / "opened.json", windows_path=wpath, now="2027-11-08")
    tok = pe.authorize_opening("wind", order, **kw)
    clock = {"t": ts("2027-11-08")}
    ev = pe.Evaluator(tok, now=lambda: clock["t"], blind_dir=tmp_path / "blind")
    clock["t"] = ts("2027-01-01")
    for call in (ev.blind_report, ev.reportable_tables, lambda: ev.confirmatory_cases(tmp_path, lambda s: None),
                 lambda: ev.grid_receipts(tmp_path, lambda s: None), lambda: ev.run(tmp_path, lambda s: None, lambda *a: 1)):
        with pytest.raises(pc.ProspectiveError, match="closed until"):
            call()


def test_the_evaluator_refuses_to_start_before_the_blind_counter_ran(tmp_path):
    frozen, order, wpath = order_files(tmp_path)
    kw = dict(frozen_path=frozen, opened_path=tmp_path / "opened.json", windows_path=wpath, now="2027-11-08")
    tok = pe.authorize_opening("wind", order, **kw)
    ev = pe.Evaluator(tok, now=lambda: ts("2027-11-08"), blind_dir=tmp_path / "blind")
    with pytest.raises(pc.ProspectiveError, match="has not run"):
        ev.confirmatory_cases(tmp_path, lambda s: None)



# --------------------------------------------------------------------------- command line
def _cli():
    import importlib.util

    spec = importlib.util.spec_from_file_location("phase7_prospective", REPO / "scripts" / "phase7_prospective.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_cli_arms_and_dates(capsys):
    cli = _cli()
    assert cli.main(["arms"]) == 0
    out = capsys.readouterr().out
    assert "wind_A0" in out and "MISMATCH" not in out
    assert cli.main(["dates", "--freeze-surface", "2026-12-14", "--freeze-upper", "2026-12-21"]) == 0
    out = capsys.readouterr().out
    assert "wind\tday0=2026-12-15\topening not before 2027-11-08" in out
    assert "fog\tday0=2026-12-15\topening not before 2028-04-03" in out
    assert "contrails\tday0=2026-12-22\topening not before 2027-12-11" in out


def test_cli_refuses_to_open_without_a_window_file(tmp_path, capsys, monkeypatch):
    cli = _cli()
    monkeypatch.setattr(pc, "WINDOWS_PATH", tmp_path / "none.json")
    order = tmp_path / "o.json"
    order.write_text("{}")
    assert cli.main(["open", "--risk", "fog", "--order", str(order)]) == 2
    assert "refused" in capsys.readouterr().err


def test_cli_delays(tmp_path, capsys):
    obs = pd.date_range("2027-01-01", periods=10, freq="h", tz="UTC")
    pd.DataFrame({"obs_time": obs, "first_seen": obs + pd.Timedelta(hours=5)}).to_csv(tmp_path / "d.csv", index=False)
    assert _cli().main(["delays", str(tmp_path / "d.csv"), "--kind", "metar"]) == 0
    assert json.loads(capsys.readouterr().out)["coverage"]["3"] == 1.0

"""Tests of awr.turbulence and scripts/phase5_turbulence.py (phase 5): split embargo, labels, indices against
analytic fields, EDR mapping, climatology, colocation, freeze-before-open and figure layout checks.

No disk fixture is used and every numerical library runs on one thread (fast and sandbox-safe)."""

import os

for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
    os.environ.setdefault(_v, "1")
# read-only sandboxes: keep matplotlib's cache and temporary files under the system temporary directory
os.environ.setdefault("TMPDIR", "/tmp")
os.environ.setdefault("MPLCONFIGDIR", os.path.join(os.environ["TMPDIR"], "awr-tests-mpl"))
os.makedirs(os.environ["MPLCONFIGDIR"], exist_ok=True)
# reuse the user's font list when it is readable (rebuilding it calls system_profiler, which can fail)
import glob as _glob  # noqa: E402
import shutil as _shutil  # noqa: E402

for _f in _glob.glob(os.path.expanduser("~/.matplotlib/fontlist-*.json")):
    _dst = os.path.join(os.environ["MPLCONFIGDIR"], os.path.basename(_f))
    if not os.path.exists(_dst):
        try:
            _shutil.copyfile(_f, _dst)
        except OSError:
            pass

import functools  # noqa: E402
import importlib.util  # noqa: E402
from pathlib import Path  # noqa: E402

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import pytest  # noqa: E402

import awr.turbulence as T  # noqa: E402
from awr.physics import thermo  # noqa: E402
from awr.physics.kinematics import coriolis_parameter  # noqa: E402

REPO = Path(__file__).resolve().parent.parent


@functools.lru_cache(maxsize=1)
def _script():
    spec = importlib.util.spec_from_file_location(
        "phase5_turbulence", REPO / "scripts" / "phase5_turbulence.py"
    )
    S = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(S)
    return S


def _ts(xs):
    return pd.to_datetime(xs, format="%Y-%m-%d %H:%M", utc=True)


# ------------------------------------------------------------------------------------------------ split
def test_split_uses_init_valid_and_report_time_with_embargo():
    it = _ts(["2023-12-30 00:00", "2023-12-30 00:00", "2023-12-31 00:00", "2024-06-01 00:00"]
             + ["2024-12-31 00:00", "2024-12-30 00:00", "2025-03-01 00:00"])  # fmt: skip
    vt = _ts(["2023-12-31 00:00", "2023-12-31 18:00", "2024-01-01 00:00", "2024-06-02 00:00"]
             + ["2025-01-01 00:00", "2024-12-31 18:00", "2025-03-02 00:00"])  # fmt: skip
    rt = _ts(["2023-12-31 00:30", "2024-01-01 00:10", "2023-12-31 23:30", "2024-06-02 01:00"]
             + ["2024-12-31 23:20", "2024-12-31 19:00", "2025-03-02 00:40"])  # fmt: skip
    s = list(T.assign_split(it, vt, rt))
    assert s == ["train", "embargo_train", "embargo_train", "val", "embargo_val", "val", "test"]
    # no train case verifies (valid or report time) inside validation, no validation case inside the test
    for name, lo, hi in (("train", None, T.TRAIN_END), ("val", T.TRAIN_END, T.TEST_START)):
        sel = np.array(s) == name
        for t in (vt[sel], rt[sel], it[sel]):
            assert (t < hi).all() and (lo is None or (t >= lo).all())


# ----------------------------------------------------------------------------------------------- labels
def _pirep_frame():
    return pd.DataFrame(
        {
            "valid": _ts(["2024-01-05 00:00"] * 7 + ["2024-07-05 00:00", "2024-01-05 00:00"]),
            "lat": [40.0] * 8 + [60.0],
            "lon": [-100.0] * 9,
            "fl_ft": [35000.0] * 6 + [10000.0, 35000.0, 35000.0],
            "dup": [False] * 9,
            "aircraft": ["B738"] * 9,
            "turb_raw": ["MOD CAT", "NEG", "SMOOTH", "LGT CHOP", "SEV", "MOD CHOP", "MOD", "MOD", "NEG"],
            "turb_int": ["MOD", "NEG", "SMOOTH", "LGT", "SEV", "MOD", "MOD", "MOD", "NEG"],
            "turb_rank": [3.0, 0.0, 0.0, 2.0, 4.0, 3.0, 3.0, 3.0, 0.0],
            "turb_type": ["CAT", None, None, "CHOP", None, "CHOP", None, None, None],
            "report": [
                "/TB MOD CAT",
                "/TB NEG",
                "/TB SMOOTH",
                "/TB LGT CHOP",
                "/TB SEV /RM TS VC",
                "/TB MOD CHOP",
                "/TB MOD",
                "/TB MOD",
                "/TB NEG",
            ],
        }  # fmt: skip
    )


def test_scope_positions_have_no_intensity_and_events():
    pos, lab = T.scope_from_frames({"2024-01": _pirep_frame()})
    # FL100 (below 400 hPa) and 60 N are out of scope
    assert len(pos) == 7 and set(pos.columns).isdisjoint(
        {"turb_int", "turb_rank", "mog", "cat", "noconv", "sev"}
    )
    lab = lab.set_index(pos["rid"].to_numpy())
    r = lab.to_dict("list")
    nan = np.nan
    np.testing.assert_array_equal(r["mog"], [1, 0, 0, nan, 1, 1, 1])
    np.testing.assert_array_equal(r["cat"], [1, 0, nan, nan, nan, nan, nan])  # SMOOTH is not NEG here
    # SEV mentions TS -> not NOCONV; MOD CHOP -> not NOCONV; the July report is outside the event
    np.testing.assert_array_equal(r["noconv"], [1, 0, nan, nan, nan, nan, nan])
    np.testing.assert_array_equal(r["sev"], [nan, 0, nan, nan, 1, nan, nan])
    assert list(lab["conv"]) == [False, False, False, False, True, False, False]


def test_bands_and_bracketing_layer():
    assert list(T.band_of([400, 350, 300, 299, 250, 200, 150, 149, 401])) == [
        "400-300", "400-300", "300-250", "300-250", "250-200", "200-150", "200-150", None, None,
    ]  # fmt: skip
    assert list(T.bracket([400, 350, 300, 260, 250, 210, 150])) == [0, 0, 0, 1, 1, 2, 3]
    p = thermo.flight_level_to_pressure(np.array([240, 450])) / 100
    # FL450 (147.5 hPa ISA) lies just above the 150 hPa scope; the route product reaches it via 150-100 hPa
    assert p[0] < 400 and p[1] < 150 and list(T.bracket(p)) == [0, 4]


# ---------------------------------------------------------------------------------------------- indices
def _prof(n=1, u=None, gh=None, t=None, extra=None):
    """(n, 31, 6, 10) profile: wind u(level), heights gh(level), temperature t(level), zero derivatives."""
    prof = np.zeros((n, T.N_MEMBERS, len(T.LEVELS_HPA), len(T.VARS)), "float32")
    V = {k: i for i, k in enumerate(T.VARS)}
    for name, vals in (("u", u), ("gh", gh), ("t", t)):
        if vals is not None:
            prof[..., V[name]] = np.asarray(vals, "float32")
    for name, val in (extra or {}).items():
        prof[..., V[name]] = val
    return prof


GH = [7200.0, 9200.0, 10400.0, 11800.0, 13600.0, 16200.0]
TK = [242.0, 229.0, 222.0, 218.0, 216.0, 212.0]


def test_member_indices_against_analytic_values():
    u = [20.0, 40.0, 46.0, 40.0, 30.0, 20.0]
    k = 2e-5  # pure stretching deformation dudx = k, dvdy = -k: DEF = 2k, divergence 0
    prof = _prof(u=u, gh=GH, t=TK, extra={"dudx": k, "dvdy": -k})
    ind = T.member_cat_indices(prof, [350.0], [40.0])
    vws = 20.0 / 2000.0
    assert ind["vws"][0, 0] == pytest.approx(vws, rel=1e-6)
    assert ind["ti1"][0, 0] == pytest.approx(vws * 2 * k, rel=1e-5)
    assert ind["ti2"][0, 0] == pytest.approx(vws * 2 * k, rel=1e-5)  # no convergence
    # bulk Richardson number of the 400-300 layer from theta
    th_u, th_l = thermo.potential_temperature(TK[1], 30000.0), thermo.potential_temperature(TK[0], 40000.0)
    n2 = thermo.G0 * (th_u - th_l) / (0.5 * (th_u + th_l) * 2000.0)
    assert ind["ri"][0, 0] == pytest.approx(n2 / vws**2, rel=1e-5)
    assert ind["inv_ri"][0, 0] == pytest.approx(vws**2 / n2, rel=1e-5)
    # wind at 350 hPa interpolated in ln p, times DEF
    w = np.log(400 / 350) / np.log(400 / 300)
    assert ind["speed"][0, 0] == pytest.approx(20 + w * 20, rel=1e-5)
    assert ind["wdef"][0, 0] == pytest.approx((20 + w * 20) * 2 * k, rel=1e-5)
    # solid layer (no shear, no deformation): TI1 = 0, 1/Ri = 0 (stable, no shear)
    still = T.member_cat_indices(_prof(u=[30.0] * 6, gh=GH, t=TK), [350.0], [40.0])
    assert still["ti1"][0, 0] == 0 and still["vws"][0, 0] == 0
    # all members identical here; the layer above exists, the one beyond the top does not
    assert np.allclose(ind["ti1"][0], ind["ti1"][0, 0])
    up = T.member_cat_indices(prof, [160.0], [40.0], shift=1)
    assert np.isfinite(up["ti1"]).all()
    beyond = T.member_cat_indices(prof, [120.0], [40.0], shift=1)  # bracket 150-100 is the last layer
    assert np.isnan(beyond["ti1"]).all()


def test_dutton_and_brown_against_hand_values():
    # westerly 40 m/s with cyclonic shear du/dy = -2e-5 s-1: S_H = (u/s) ds/dy = -2 m/s per 100 km
    e = T.dutton_index(40.0, 0.0, 0.0, -2e-5, 0.0, 0.0, 0.006)
    assert e == pytest.approx(1.25 * (-2.0) + 0.25 * 6.0**2 + 10.5)
    # same shear with a southerly wind: S_H = -(v/s) ds/dx with ds/dx = dv/dx
    assert T.dutton_index(0.0, 40.0, 0.0, 0.0, 2e-5, 0.0, 0.0) == pytest.approx(1.25 * (-2.0) + 10.5)
    f = coriolis_parameter(45.0)
    zeta, dst, dsh, s = 3e-5, 1e-5, 2e-5, 0.01
    b = T.brown_index(zeta, 45.0, dst, dsh, s)
    assert b == pytest.approx(np.sqrt(0.3 * (zeta + f) ** 2 + dst**2 + dsh**2) * s**2 / 24)


def test_edr_mapping_matches_climatological_moments():
    rng = np.random.default_rng(3)
    d = np.exp(rng.normal(-15, 0.9, 20000))
    par = T.fit_lognormal({"ti1": d})["ti1"]
    e = T.edr_map(d, par)
    assert np.log(e).mean() == pytest.approx(T.EDR_C1, abs=0.02)
    assert np.log(e).std() == pytest.approx(T.EDR_C2, abs=0.02)
    assert np.all(np.diff(T.edr_map(np.sort(d)[::500], par)) >= 0)  # monotone
    assert np.isnan(T.edr_map([np.nan], par)[0])
    assert T.EDR_VALIDATED is False and "NOT verified" in T.EDR_SOURCE


def test_gtg_and_member_fraction():
    pa = {"floor": 1e-9, "mu": 0.0, "sd": T.EDR_C2}  # b = 1, a = C1: EDR = exp(C1) * D
    params = {"a": pa, "b": pa}
    g = T.gtg({"a": np.array([1.0, 2.0]), "b": np.array([3.0, np.nan])}, params)
    assert g[0] == pytest.approx(2.0 * np.exp(T.EDR_C1)) and np.isnan(g[1])
    gw = T.gtg({"a": np.array([1.0]), "b": np.array([3.0])}, params, {"a": 3.0, "b": 1.0})
    assert gw[0] == pytest.approx(1.5 * np.exp(T.EDR_C1))
    x = np.array([[0.1, 0.2, np.nan, 0.4], [np.nan] * 4])
    f = T.frac_ge(x, 0.2)
    assert f[0] == pytest.approx(2 / 3) and np.isnan(f[1])


# ------------------------------------------------------------------------------------------ climatology
def test_walk_forward_climatology_uses_only_the_past():
    rng = np.random.default_rng(0)
    n = 400
    t = pd.Timestamp("2024-01-01", tz="UTC") + pd.to_timedelta(rng.uniform(0, 60, n), unit="D")
    hist = pd.DataFrame(
        {"valid": t, "p_hpa": 250.0, "lat": 40.0, "lon": -100.0, "mog": rng.integers(0, 2, n).astype(float)}
    )
    cases = pd.DataFrame(
        {
            "init_time": [pd.Timestamp("2023-12-31", tz="UTC"), pd.Timestamp("2024-02-01", tz="UTC")],
            "valid_time": [pd.Timestamp("2024-01-02", tz="UTC"), pd.Timestamp("2024-02-02", tz="UTC")],
            "p_hpa": 250.0,
            "lat": 40.0,
            "lon": -100.0,
        }
    )
    c1 = T.walk_forward_climatology(hist, cases)
    assert c1[0] == pytest.approx(0.5)
    h2 = hist.copy()
    # everything from the second run's availability (init + 6 h) on is the future
    fut = h2["valid"] >= pd.Timestamp("2024-02-01 06:00", tz="UTC")
    h2.loc[fut, "mog"] = 1 - h2.loc[fut, "mog"]
    np.testing.assert_allclose(T.walk_forward_climatology(h2, cases), c1)


# ------------------------------------------------------------------------------------------- colocation
def _cat_points(init="2024-01-01"):
    it = pd.Timestamp(init, tz="UTC")
    rows = []
    for m in range(T.N_MEMBERS):
        for lev, gh, tk, uu in zip(T.LEVELS_HPA, GH, TK, [20.0, 40.0, 46.0, 40.0, 30.0, 20.0]):
            rows.append(
                {"init_time": it, "lead_h": 24, "valid_time": it + pd.Timedelta(hours=24), "member": m,
                 "ilat": 100, "ilon": 520, "level_hpa": lev, "u": uu + 0.1 * m, "v": 0.0, "t": tk, "gh": gh,
                 "dudx": 2e-5, "dudy": 0.0, "dvdx": 0.0, "dvdy": -2e-5, "dtdx": 1e-5, "dtdy": 0.0}
            )  # fmt: skip
    return pd.DataFrame(rows)


def test_colocate_init_from_positions_only():
    pts = _cat_points()
    pos = pd.DataFrame(
        {
            "rid": [1, 2],
            "valid": _ts(["2024-01-02 00:30", "2024-01-02 03:00"]),
            "lat": [40.1, 40.0],
            "lon": [-100.1, -100.0],
            "fl_ft": [27000.0, 27000.0],
            "p_hpa": [343.7, 343.7],
            "aircraft": ["B738", "A320"],
        }
    )
    m = T.match_valid_times(pos, pts[["init_time", "lead_h", "valid_time"]].drop_duplicates())
    assert list(m["rid"]) == [1]
    f = T.colocate_init(pts, m).set_index("rid")
    assert not {"turb_int", "turb_rank", "mog"} & set(f.columns)
    assert f.loc[1, "ctrl_vws"] == pytest.approx(0.01, rel=1e-5)
    assert f.loc[1, "ctrl_ti1"] == pytest.approx(0.01 * 4e-5, rel=1e-4)
    assert f.loc[1, "m_ti1_30"] == pytest.approx(f.loc[1, "ctrl_ti1"], rel=1e-4)
    assert f.loc[1, "n_members"] == 31 and f.loc[1, "ctrl_gradt"] == pytest.approx(1e-5, rel=1e-5)
    # neighbours were not extracted: the 3 x 3 maximum is the centre
    assert f.loc[1, "nb_max_ctrl_ti1"] == pytest.approx(f.loc[1, "ctrl_ti1"])


# ------------------------------------------------------------------------------------- protocol / figures
def test_cli_final_refuses_before_logging_features_or_labels():
    S = _script()
    saved = S.FROZEN, S.OPENED, S.RECHECK, S.build_features, S.setup_logging, S.load_labels

    def boom(*a, **k):
        raise AssertionError("reached before the test gate")

    S.FROZEN = Path("/nonexistent-awr-phase5/frozen_choices.json")
    S.RECHECK = Path("/nonexistent-awr-phase5/frozen_choices_recheck.json")
    S.OPENED = Path("/nonexistent-awr-phase5/test_opened.json")
    S.build_features, S.setup_logging, S.load_labels = boom, boom, boom
    try:
        with pytest.raises(SystemExit, match="frozen_choices.json"):
            S.main(["--final"])
        with pytest.raises(SystemExit, match="frozen_choices_recheck.json"):
            S.main(["--final", "--rerun-final"])
    finally:
        S.FROZEN, S.OPENED, S.RECHECK, S.build_features, S.setup_logging, S.load_labels = saved
    src = (REPO / "scripts" / "phase5_turbulence.py").read_text()
    body = src.split("def main(")[1]
    assert body.index("test_gate(") < body.index("setup_logging()") < body.index("build_features(")
    gate = src.split("def test_gate(")[1].split("\ndef ")[0]
    assert gate.index("code_sha()") < gate.index("OPENED.write_text")


def test_development_never_reads_test_months_or_label_columns():
    assert T.dev_months(["2024-11", "2024-12", "2025-01", "2026-11"]) == ["2024-11", "2024-12"]
    # positions need no label column at all
    frame = _pirep_frame()[T.POS_COLS]
    pos = T.positions_from_frames({"2024-01": frame})
    assert len(pos) == 7 and set(pos.columns) == {"rid", "valid", "lat", "lon", "fl_ft", "p_hpa", "aircraft"}
    src = (REPO / "scripts" / "phase5_turbulence.py").read_text()
    loader = src.split("def load_labels(")[1].split("\ndef ")[0]
    assert "label_months(final=False)" in loader and "if not final:\n        return dev" in loader
    build = src.split("def build_features(")[1].split("\ndef ")[0]
    assert "load_positions(" in build and "load_labels" not in build and "scope_labels" not in build


def test_rerun_decision_must_match_the_evidence():
    S = _script()
    chk = {"recheck_frozen_at": "T", "recheck_choices_sha": "C", "matches_frozen": False,
           "differences": {"DL": {}, "L2": {}}}  # fmt: skip
    dec = {"accept_rerun_choices": True, "dev_rerun_check_sha": "abc", "recheck_frozen_at": "T",
           "choices_sha": "C", "accepted_fields": ["L2", "DL"]}  # fmt: skip
    assert S.rerun_allowed(chk, dec, "abc", "T", "C")
    assert not S.rerun_allowed(chk, dec, "other-file", "T", "C")  # evidence file changed
    assert not S.rerun_allowed(chk, dec, "abc", "T2", "C")  # stale re-freeze
    assert not S.rerun_allowed(chk, dec, "abc", "T", "C2")  # choices edited after check and approval
    assert not S.rerun_allowed(chk, {**dec, "choices_sha": "C2"}, "abc", "T", "C")  # approval of others
    assert not S.rerun_allowed(chk, {k: v for k, v in dec.items() if k != "choices_sha"}, "abc", "T", "C")
    assert not S.rerun_allowed(chk, {**dec, "accepted_fields": ["DL"]}, "abc", "T", "C")  # unaccepted
    assert not S.rerun_allowed(chk, {}, "abc", "T", "C")
    same = {"recheck_frozen_at": "T", "recheck_choices_sha": "C", "matches_frozen": True}
    assert S.rerun_allowed(same, {}, "x", "T", "C")
    assert not S.rerun_allowed(same, {}, "x", "T", "C2")


def test_rerun_gate_binds_the_approval_to_the_exact_choices():
    import copy
    import json
    import tempfile

    S = _script()
    saved = S.FROZEN, S.OPENED, S.RECHECK, S.RERUN_CHECK, S.RERUN_DECISION
    ch = {"frozen_at": "T", "code_sha": S.code_sha(), "DL": {"l2": 0.001, "columns": ["ctrl_lnG"]},
          "L1": {"l2": 0.001}}  # fmt: skip
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        S.FROZEN, S.OPENED, S.RECHECK = d / "f.json", d / "opened.json", d / "recheck.json"
        S.RERUN_CHECK, S.RERUN_DECISION = d / "check.json", d / "decision.json"
        try:

            def write_all(rech):
                S.RECHECK.write_text(json.dumps(rech, indent=1))
                S.OPENED.write_text(json.dumps({"runs": [{"at": "first"}]}))
                chk = {"recheck_frozen_at": "T", "recheck_choices_sha": S.choices_sha(ch),
                       "matches_frozen": False, "differences": {"DL": {}}}  # fmt: skip
                S.RERUN_CHECK.write_text(json.dumps(chk))
                dec = {"accept_rerun_choices": True, "dev_rerun_check_sha": S.sha(S.RERUN_CHECK),
                       "recheck_frozen_at": "T", "choices_sha": S.choices_sha(ch),
                       "accepted_fields": ["DL"]}  # fmt: skip
                S.RERUN_DECISION.write_text(json.dumps(dec))

            # a choice edited on disk after the check and the approval (here the DL penalty) is refused
            edited = copy.deepcopy(ch)
            edited["DL"]["l2"] = 1e-4
            write_all(edited)
            with pytest.raises(SystemExit, match="refusing"):
                S.test_gate(True)
            assert len(json.loads(S.OPENED.read_text())["runs"]) == 1  # nothing logged
            # the approved record passes and the opening is logged with its hash
            write_all(ch)
            got = S.test_gate(True)
            runs = json.loads(S.OPENED.read_text())["runs"]
            assert len(runs) == 2 and runs[1]["choices_sha"] == S.choices_sha(ch)
            # an in-memory change after the gate is refused before anything is fitted
            S.check_gate_choices(got)
            got["DL"]["l2"] = 1e-4
            with pytest.raises(SystemExit, match="approved by the test gate"):
                S.final_stage(None, None, got)
            with pytest.raises(SystemExit):
                S.check_gate_choices({k: v for k, v in ch.items()})  # never passed the gate
        finally:
            S.FROZEN, S.OPENED, S.RECHECK, S.RERUN_CHECK, S.RERUN_DECISION = saved


def test_cli_rerun_final_alone_is_rejected_before_any_setup():
    S = _script()
    saved = S.build_features, S.setup_logging, S.load_labels, S.test_gate

    def boom(*a, **k):
        raise AssertionError("reached setup or development")

    S.build_features, S.setup_logging, S.load_labels, S.test_gate = boom, boom, boom, boom
    try:
        with pytest.raises(SystemExit) as e:
            S.main(["--rerun-final"])
        assert e.value.code == 2  # argparse error, not a fall-through to the development stage
    finally:
        S.build_features, S.setup_logging, S.load_labels, S.test_gate = saved


def test_feature_manifest_hashes_test_months_only_behind_the_gate():
    import tempfile

    S = _script()
    saved = S.PIREP_DIR, S.sha
    hashed = []
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        for m in ("2024-11", "2024-12", "2025-01", "2026-11"):
            (d / f"{m}.parquet").write_bytes(b"x")
        S.PIREP_DIR = d
        S.sha = lambda p: hashed.append(Path(p).name) or "h"
        try:
            assert list(S.pirep_hashes(final=False)) == ["2024-11.parquet", "2024-12.parquet"]
            assert hashed == ["2024-11.parquet", "2024-12.parquet"]  # no test-period file was read
            assert len(S.pirep_hashes(final=True)) == 4
        finally:
            S.PIREP_DIR, S.sha = saved
    src = (REPO / "scripts" / "phase5_turbulence.py").read_text()
    build = src.split("def build_features(")[1].split("\ndef ")[0]
    assert "pirep_hashes(final)" in build and "PIREP_DIR.glob" not in build
    body = src.split("def main(")[1]
    assert "build_features(a.rebuild_features, final=a.final)" in body


def test_refit_purges_embargoed_cases():
    S = _script()
    df = pd.DataFrame(
        {"split": ["train", "embargo_train", "val", "embargo_val", "test"], "y": [0, 1, 0, 1, 1]}
    )
    assert list(S.refit_rows(df)["split"]) == ["train", "val"]


def test_climatology_history_cut_at_gefs_availability():
    from awr.pipeline import LATENCY_H

    assert T.GEFS_LATENCY_H == LATENCY_H["gefs"]
    t0 = pd.Timestamp("2024-03-01", tz="UTC")
    hist = pd.DataFrame(
        {
            "valid": [t0 - pd.Timedelta(days=3), t0 + pd.Timedelta(hours=3), t0 + pd.Timedelta(hours=7)],
            "p_hpa": 250.0,
            "lat": 40.0,
            "lon": -100.0,
            "mog": [0.0, 1.0, 1.0],
        }
    )
    case = pd.DataFrame(
        {
            "init_time": [t0],
            "valid_time": [t0 + pd.Timedelta(hours=24)],
            "p_hpa": 250.0,
            "lat": 40.0,
            "lon": -100.0,
        }
    )
    full = T.walk_forward_climatology(hist, case)[0]
    no_late = T.walk_forward_climatology(hist.iloc[:2], case)[0]
    no_mid = T.walk_forward_climatology(hist.iloc[[0, 2]], case)[0]
    assert full == pytest.approx(no_late)  # the report 7 h after init is after availability: unused
    assert full != pytest.approx(no_mid)  # the report 3 h after init is before availability: used


def test_verdict_rule():
    S = _script()
    aucs = pd.Series({"L1": 0.70, "C": 0.60, "DL": 0.66})

    def prim(c, dl, d1):
        return pd.DataFrame({"lo": [c, dl, d1]}, index=["L1-C", "L1-DL", "L1-D1"])

    assert S.verdict(prim(0.01, 0.01, 0.01), aucs)[0] == "success"
    assert S.verdict(prim(0.01, -0.01, 0.01), aucs)[0].startswith("partial")
    assert S.verdict(prim(0.01, 0.01, 0.01), pd.Series({"L1": 0.67, "C": 0.6, "DL": 0.66}))[0].startswith(
        "partial"
    )
    assert S.verdict(prim(-0.01, 0.01, 0.01), aucs)[0].startswith("stop")
    assert S.verdict(prim(0.01, 0.01, -0.01), aucs)[0].startswith("stop")


def test_layout_checker_flags_clipping_overlap_and_legend_over_data():
    S = _script()
    plt = S._style()
    fig = plt.figure(figsize=(6, 4))
    fig.add_axes([0.1, 0.1, 0.5, 0.8]).set_title("a title " * 12)
    fig.add_axes([0.4, 0.1, 0.5, 0.8])
    probs = T.layout_problems(fig)
    assert any("clipped" in p for p in probs) and any("axes 0 overlaps axes 1" in p for p in probs)
    plt.close(fig)
    fig = plt.figure(figsize=(6, 4))
    ax = fig.add_axes([0.15, 0.15, 0.8, 0.75])
    ax.errorbar([0.05, 0.5], [0.05, 0.9], yerr=0.02, fmt="o", label="data")
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.legend(loc="lower left")
    assert any("legend covers" in p for p in T.layout_problems(fig))
    ax.get_legend().remove()
    ax.set_title("fine")
    assert T.layout_problems(fig) == []
    fig.text(0.0, 0.5, "WIDE LABEL CUT AT THE EDGE", ha="right")
    assert any("border" in p or "clipped" in p for p in T.layout_problems(fig))
    plt.close(fig)


def test_spain_figure_carries_the_fixed_sentence():
    assert T.SPAIN_SENTENCE == "skill measured over the US against PIREPs; not verified over Spain"
    src = (REPO / "scripts" / "phase5_turbulence.py").read_text()
    assert "T.SPAIN_SENTENCE" in src.split("def _route_panels")[1].split("\ndef ")[0]

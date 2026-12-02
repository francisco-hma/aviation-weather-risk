"""Phase 7, block M1 (plan v4, 2.2-2.3): the four-time split rule, the physical custody of the 2025+ test,
the development allow-list and the as-of METAR reader.  Synthetic data only."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from awr import custody as cu

ROOT = Path(__file__).resolve().parent.parent
CUT = cu.TEST_START


# --------------------------------------------------------------------------- synthetic world
def _ts(t) -> pd.Timestamp:
    t = pd.Timestamp(t)
    return t.tz_localize("UTC") if t.tz is None else t


def _metar(start, end, seed=0, freq="30min") -> pd.DataFrame:
    t = pd.date_range(_ts(start), _ts(end), freq=freq, inclusive="left").as_unit("us")
    rng = np.random.default_rng(seed)
    n = len(t)
    return pd.DataFrame({
        "valid": t,
        "drct": rng.integers(0, 36, n) * 10.0,
        "sknt": rng.integers(0, 30, n).astype(float),
        "gust": np.where(rng.random(n) < 0.1, 35.0, np.nan),
        "vsby": rng.choice([0.3, 5.0, 10.0], n),
        "is_vrb": rng.random(n) < 0.05,
        "metar": [f"X {i} {seed}" for i in range(n)],
    })


def _ens(start, end, site, seed=0) -> pd.DataFrame:
    inits = pd.date_range(_ts(start), _ts(end), freq="D", inclusive="left")
    rows = [(site, i, h, i + pd.Timedelta(hours=h), m) for i in inits for h in (9, 12) for m in range(2)]
    df = pd.DataFrame(rows, columns=["site", "init_time", "lead_h", "valid_time", "member"])
    df["u10"] = np.random.default_rng(seed).normal(size=len(df))
    return df


def _sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def _build(d: Path, results: Path, future_seed: int = 1) -> dict:
    """Data dir with mixed METAR files, raw CSVs, ensemble months and a closed-phase pin on metar/LEZL.

    ``future_seed`` changes only the values of the rows on or after the cut."""
    def metar(path, start, end):
        df = pd.concat([_metar(start, CUT, 0), _metar(CUT, end, future_seed)], ignore_index=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(path, compression="zstd", index=False)

    metar(d / "metar/LEBL.parquet", "2024-12-20", "2025-01-10")
    metar(d / "metar/LEZL.parquet", "2024-12-25", "2025-01-05")  # pinned by a closed phase
    metar(d / "metar_ext/LEZL.parquet", "2024-12-20", "2025-01-10")
    metar(d / "metar/LEMD.parquet", "2024-12-20", "2025-01-10")  # prospective-only airport: never touched
    raw = d / "metar/raw"
    raw.mkdir(parents=True)
    for y in (2024, 2025, 2026):
        (raw / f"LEBL_{y}.csv").write_text(f"station,valid\nLEBL,{y}-06-01 00:00\n")
    for root, model, site, month, start, end in [
        ("ens", "ifs", "LEBL", "2024-12", "2024-12-01", "2025-01-01"),
        ("ens", "ifs", "LEBL", "2025-01", "2025-01-01", "2025-02-01"),
        ("ens_fog", "gefs", "LEBL", "2024-12", "2024-12-01", "2025-01-01"),
        ("ens", "ifs", "LEMD", "2024-12", "2024-12-01", "2025-01-01"),
        ("ens", "ifs", "LEMD", "2025-01", "2025-01-01", "2025-02-01"),
        ("ens_fog", "ifs", "LEZL", "2024-12", "2024-12-01", "2025-01-01"),  # pinned by phase 3's combined hash
        ("ens_fog", "ifs", "LEZL", "2025-01", "2025-01-01", "2025-02-01"),
    ]:
        p = d / root / model / site / f"{month}.parquet"
        p.parent.mkdir(parents=True, exist_ok=True)
        _ens(start, end, site, seed=future_seed if month >= "2025" else 0).to_parquet(p, index=False)
    (results / "phase3").mkdir(parents=True, exist_ok=True)
    pin = {"inputs": {"metar/LEZL.parquet": _sha(d / "metar/LEZL.parquet"),
                      cu.PHASE3_COMBINED_ENS_FOG: {"n_files": 2, "sha256": "0" * 64}}}
    (results / "phase3" / "run_manifest.json").write_text(json.dumps(pin))
    return {"lezl_sha": pin["inputs"]["metar/LEZL.parquet"]}


class World:
    def __init__(self, base: Path, future_seed: int = 1):
        self.base = base
        self.data, self.results = base / "data", base / "repo" / "results"
        self.data.mkdir(parents=True)
        self.info = _build(self.data, self.results, future_seed)
        self.manifest = self.results / "phase7" / "custody_manifest.json"
        self.allowlist = self.results / "phase7" / "dev_inputs_allowlist.json"
        self.frozen = self.results / "phase7" / "frozen_choices.json"
        self.opened = self.results / "phase7" / "test_opened.json"

    def run(self):
        actions = cu.run_custody(self.data, self.manifest, self.results)
        cu.build_allowlist(self.data, self.manifest, self.allowlist, self.results)
        return actions

    def reader(self):
        return cu.DevReader(self.allowlist, self.data)

    def asof(self, order=None):
        return cu.AsofReader(order, self.manifest, self.allowlist, self.data)

    def open_test(self):
        self.frozen.write_text(json.dumps({"frozen": True}))
        self.opened.write_text(json.dumps({"frozen_sha256": _sha(self.frozen)}))
        return cu.authorize_opening(self.frozen, self.opened)


def _unlock_all(path: Path) -> None:
    if not path.exists():
        return
    os.chmod(path, 0o700)
    for dirpath, dirnames, filenames in os.walk(path):
        for n in dirnames:
            os.chmod(Path(dirpath) / n, 0o700)
        for n in filenames:
            os.chmod(Path(dirpath) / n, 0o600)


@pytest.fixture
def world():
    with tempfile.TemporaryDirectory(prefix="awr-custody-") as tmp:
        w = World(Path(tmp))
        try:
            yield w
        finally:
            _unlock_all(cu.custody_dir(w.data))


@pytest.fixture
def two_worlds():
    with tempfile.TemporaryDirectory(prefix="awr-custody-") as tmp:
        a, b = World(Path(tmp) / "a", future_seed=1), World(Path(tmp) / "b", future_seed=2)
        try:
            yield a, b
        finally:
            for w in (a, b):
                _unlock_all(cu.custody_dir(w.data))


# --------------------------------------------------------------------------- the four-time rule
def test_year_end_forecast_with_72h_lead_is_purged_at_every_cut():
    """A forecast issued on 31 December with a 72 h lead straddles the cut: purged, never trained or scored."""
    for year in (2021, 2022, 2023, 2024):
        t = cu.wind_times(f"{year}-12-31", 72)
        assert t[2] == pd.Timestamp(f"{year + 1}-01-03", tz="UTC")
        assert cu.assign_tramo(*t) == f"purged_{year + 1}-01-01"
    # the final 2020-2024 refit recovers the internal crossings, never the 2025 one
    for year in (2021, 2022, 2023):
        assert cu.assign_tramo(*cu.wind_times(f"{year}-12-31", 72), cuts=cu.FINAL_REFIT_CUTS) == "aprendizaje"
    assert cu.assign_tramo(*cu.wind_times("2024-12-31", 72), cuts=cu.FINAL_REFIT_CUTS) == "purged_2025-01-01"
    assert cu.assign_tramo(*cu.wind_times("2024-12-31", 72), cuts=()) == "purged_2025-01-01"
    # the observation window (valid - 3 h, valid] ending exactly at the cut contains the 00 UTC report: purged
    assert cu.assign_tramo(*cu.wind_times("2024-12-29", 72)) == "purged_2025-01-01"
    assert cu.assign_tramo(*cu.wind_times("2024-12-28", 72)) == "aprendizaje"
    # fog: run day 30 December, N1 night ends 31 December 12 UTC; N2 ends 1 January 12 UTC
    assert cu.assign_tramo(*cu.fog_times("2024-12-30", 1)) == "aprendizaje"
    assert cu.assign_tramo(*cu.fog_times("2024-12-30", 2)) == "purged_2025-01-01"
    assert cu.assign_tramo(*cu.fog_times("2024-12-31", 1)) == "purged_2025-01-01"
    assert cu.assign_tramo(*cu.fog_times("2025-01-01", 1)) == "test"


def test_four_times_and_period_limits():
    t = cu.wind_times("2025-06-01", 9)
    assert t[1] == pd.Timestamp("2025-06-01 07:40", tz="UTC") and cu.assign_tramo(*t) == "test"
    # the test takes cases whose observation window ends on 2026-11-30 at 23:59 or before
    assert cu.assign_tramo(*cu.wind_times("2026-11-28", 69)) == "test"
    assert cu.assign_tramo(*cu.wind_times("2026-11-28", 72)) == "purged_2026-12-01"
    assert cu.assign_tramo(*cu.wind_times("2026-12-05", 24)) == "tierra_de_nadie"
    freeze = "2026-12-15"
    assert cu.assign_tramo(*cu.wind_times("2026-12-05", 24), freeze=freeze) == "tierra_de_nadie"
    assert cu.assign_tramo(*cu.wind_times("2026-12-14", 24), freeze=freeze) == "purged_2026-12-15"
    assert cu.assign_tramo(*cu.wind_times("2026-12-20", 24), freeze=freeze) == "prospectivo"
    # any one of the four times decides: an availability after the cut purges a case
    init = pd.Timestamp("2024-12-31 20:00", tz="UTC")
    assert cu.assign_tramo(init, "2025-01-01 03:40", "2024-12-31 23:00", "2024-12-31 23:00") == "purged_2025-01-01"
    # no extra embargo band: the day before a cut is training
    assert cu.assign_tramo(*cu.wind_times("2023-12-28", 72)) == "aprendizaje"
    assert cu.assign_tramo(*cu.wind_times("2024-01-01", 9)) == "aprendizaje"
    with pytest.raises(ValueError):
        cu.assign_tramo(pd.NaT, *t[1:])
    with pytest.raises(ValueError):
        cu.assign_tramo(*t, freeze="2026-06-01")


def test_assign_tramo_vectorised_matches_scalar():
    days = pd.date_range("2021-12-20", "2025-01-10", freq="D", tz="UTC")
    leads = np.tile([9, 36, 72], len(days))[: len(days)]
    rows = [cu.wind_times(d, h) for d, h in zip(days, leads)]
    cols = [pd.DatetimeIndex([r[i] for r in rows]) for i in range(4)]
    vec = cu.assign_tramo(*cols)
    assert list(vec) == [cu.assign_tramo(*r) for r in rows]
    naive = [c.tz_localize(None).as_unit("s") for c in cols]  # naive input is UTC; any resolution
    assert list(cu.assign_tramo(*naive)) == list(vec)
    assert set(vec) == {"aprendizaje", "test", "purged_2022-01-01", "purged_2023-01-01", "purged_2024-01-01",
                        "purged_2025-01-01"}


# --------------------------------------------------------------------------- physical custody
def test_custody_partition_permissions_and_manifest(world):
    w = world
    before_lemd = {p: _sha(p) for p in (w.data / "metar/LEMD.parquet", w.data / "ens/ifs/LEMD/2025-01.parquet")}
    actions = w.run()
    assert actions["metar/LEBL.parquet"] == "split"
    assert actions["metar_ext/LEZL.parquet"] == "split"
    assert actions["metar/LEZL.parquet"] == "exception_closed_phase"
    assert actions["metar/raw/LEBL_2025.csv"] == actions["metar/raw/LEBL_2026.csv"] == "moved"
    assert actions["metar/raw/LEBL_2024.csv"] == "development_in_place"
    assert actions["ens/ifs/LEBL/2025-01.parquet"] == "moved"
    assert actions["ens/ifs/LEBL/2024-12.parquet"] == actions["ens_fog/gefs/LEBL/2024-12.parquet"] == "development_in_place"
    assert not any("LEMD" in r for r in actions)
    for month in ("2024-12", "2025-01"):  # phase-3 ensemble months: pinned, never moved or split
        rel = f"ens_fog/ifs/LEZL/{month}.parquet"
        assert actions[rel] == "exception_closed_phase" and (w.data / rel).is_file()
    al = json.loads(w.allowlist.read_text())["files"]
    assert "ens_fog/ifs/LEZL/2024-12.parquet" in al and "ens_fog/ifs/LEZL/2025-01.parquet" not in al
    # the pinned file and the prospective-only airport are untouched
    assert _sha(w.data / "metar/LEZL.parquet") == w.info["lezl_sha"]
    assert all(_sha(p) == s for p, s in before_lemd.items())
    # the closed side left the open tree; custody folders 0700, files 000
    root = cu.custody_dir(w.data)
    for rel in ("metar/LEBL.parquet", "metar_ext/LEZL.parquet", "metar/raw/LEBL_2025.csv", "ens/ifs/LEBL/2025-01.parquet"):
        assert not (w.data / rel).exists() and (root / rel).exists()
    assert (root / "metar/LEBL.from2025-01-01.parquet").exists()
    files = [p for p in root.rglob("*") if p.is_file()]
    assert len(files) == 7 and all(p.stat().st_mode & 0o777 == 0 for p in files)
    assert all(p.stat().st_mode & 0o777 == 0o700 for p in [root, *(q for q in root.rglob("*") if q.is_dir())])
    man = json.loads(w.manifest.read_text())
    assert man["exceptions"]["metar/LEZL.parquet"]["sha256"] == w.info["lezl_sha"]
    e = man["entries"]["metar/LEBL.parquet"]
    assert set(e) >= {"original", "dev", "test", "split_on"} and "rows" not in e["test"]
    assert man["entries"]["ens/ifs/LEBL/2025-01.parquet"]["init_month_matches_name"] is True
    assert cu.verify_custody(w.data, w.manifest) == man["totals"]
    # the development part ends before the cut and is the whole pre-cut source
    dev = pd.read_parquet(w.data / e["dev"]["path"])
    assert dev.valid.max() < CUT and len(dev) == e["dev"]["rows"] == len(_metar("2024-12-20", CUT))


def test_custody_is_idempotent_and_handles_repulls(world):
    w = world
    keep = w.base / "keep"
    keep.mkdir()
    for rel in ("ens/ifs/LEBL/2025-01.parquet", "metar/LEBL.parquet"):
        shutil.copy2(w.data / rel, keep / Path(rel).name)
    w.run()
    man1, al1 = w.manifest.read_text(), w.allowlist.read_text()
    again = w.run()
    assert set(again.values()) <= {"in_custody", "development_in_place", "exception_closed_phase"}
    m1, m2 = json.loads(man1), json.loads(w.manifest.read_text())
    assert m1["entries"] == m2["entries"] and w.allowlist.read_text() == al1
    # an identical re-pull is dropped; a different file at a custody source is refused
    shutil.copy2(keep / "2025-01.parquet", w.data / "ens/ifs/LEBL/2025-01.parquet")
    assert w.run()["ens/ifs/LEBL/2025-01.parquet"] == "duplicate_removed"
    assert not (w.data / "ens/ifs/LEBL/2025-01.parquet").exists()
    _ens("2025-01-01", "2025-01-05", "LEBL", seed=9).to_parquet(w.data / "ens/ifs/LEBL/2025-01.parquet")
    with pytest.raises(cu.CustodyError, match="different file"):
        w.run()
    (w.data / "ens/ifs/LEBL/2025-01.parquet").unlink()
    # a pass interrupted after the record and before the move is finished on re-run
    orig = cu.custody_dir(w.data) / "metar/LEBL.parquet"
    os.chmod(orig, 0o600)
    os.replace(orig, w.data / "metar/LEBL.parquet")
    assert w.run()["metar/LEBL.parquet"] == "move_completed"
    assert cu.verify_custody(w.data, w.manifest)["custody_files"] == 7
    # new ensemble months arriving later are taken by the same command
    for month, start, end in (("2024-11", "2024-11-01", "2024-12-01"), ("2025-02", "2025-02-01", "2025-03-01")):
        p = w.data / "ens/ifs/GCLP" / f"{month}.parquet"
        p.parent.mkdir(parents=True, exist_ok=True)
        _ens(start, end, "GCLP").to_parquet(p, index=False)
    acts = w.run()
    assert acts["ens/ifs/GCLP/2025-02.parquet"] == "moved"
    assert "ens/ifs/GCLP/2024-11.parquet" in json.loads(w.allowlist.read_text())["files"]


def test_ensemble_month_name_is_checked_and_split_on_init(world):
    w = world
    p = w.data / "ens/ifs/LEVC/2024-12.parquet"  # misnamed: inits run into January
    p.parent.mkdir(parents=True, exist_ok=True)
    _ens("2024-12-25", "2025-01-04", "LEVC").to_parquet(p, index=False)
    actions = w.run()
    assert actions["ens/ifs/LEVC/2024-12.parquet"] == "split"
    man = json.loads(w.manifest.read_text())
    e = man["entries"]["ens/ifs/LEVC/2024-12.parquet"]
    assert e["init_month_matches_name"] is False and e["split_on"] == "init_time"
    assert man["ens_init_month_check"]["mismatched_this_pass"] == ["ens/ifs/LEVC/2024-12.parquet"]
    dev = w.reader().ens("ifs", "LEVC", "2024-12")
    assert dev.init_time.max() < CUT and len(dev)


# --------------------------------------------------------------------------- development reader
def test_dev_reader_rejects_custody_and_unlisted_paths(world):
    w = world
    w.run()
    r = w.reader()
    al = json.loads(w.allowlist.read_text())["files"]
    assert "metar/LEZL.parquet" not in al and not any("custody" in k for k in al)
    assert "ens/ifs/LEMD/2024-12.parquet" in al and "ens/ifs/LEMD/2025-01.parquet" not in al
    assert r.metar("LEBL").valid.max() < CUT and r.metar("LEZL").valid.max() < CUT
    root = cu.custody_dir(w.data)
    bad = [
        "metar/LEZL.parquet",  # pinned by phase 3: rejected by path, never opened
        "metar/LEMD.parquet",
        "metar/raw/LEBL_2024.csv",
        "ens/ifs/LEMD/2025-01.parquet",
        "ens_fog/ifs/LEZL/2025-01.parquet",
        "phase7/custody/metar/LEBL.parquet",
        root / "metar/LEBL.from2025-01-01.parquet",
        "phase7/dev/../custody/metar/LEBL.parquet",
        w.base / "elsewhere.parquet",
    ]
    link = w.data / "ens/ifs/LEBL/2024-11.parquet"  # a link from an open folder into the custody
    link.symlink_to(root / "ens/ifs/LEBL/2025-01.parquet")
    bad.append(link)
    for path in bad:
        with pytest.raises(cu.CustodyError):
            r.read_bytes(path)
    # no file of the list may change unnoticed
    dev = w.data / "ens/ifs/LEBL/2024-12.parquet"
    _ens("2024-12-01", "2024-12-03", "LEBL", seed=5).to_parquet(dev, index=False)
    with pytest.raises(cu.CustodyError, match="SHA-256"):
        r.ens("ifs", "LEBL", "2024-12")
    # explicit additions cannot reach the custody or a pinned file, and need a reason
    for path in ("metar/LEZL.parquet", "ens_fog/ifs/LEZL/2025-01.parquet", "phase7/custody/metar/LEBL.parquet",
                 "metar/LEBL.parquet"):
        with pytest.raises(cu.CustodyError):
            cu.build_allowlist(w.data, w.manifest, w.allowlist, w.results, extra={path: "needed for a test case"})
    with pytest.raises(cu.CustodyError, match="reason"):
        cu.build_allowlist(w.data, w.manifest, w.allowlist, w.results, extra={"metar/raw/LEBL_2024.csv": "x"})


def test_unreadable_custody_does_not_break_development(world):
    w = world
    w.run()
    root = cu.custody_dir(w.data)
    os.chmod(root, 0o000)
    try:
        r = w.reader()
        assert len(r.metar("LEBL")) and len(r.metar("LEZL"))
        assert len(r.ens("ifs", "LEBL", "2024-12")) and len(r.ens("gefs", "LEBL", "2024-12", root="ens_fog"))
        cu.build_allowlist(w.data, w.manifest, w.allowlist, w.results)
        a = w.asof()
        assert len(a.metar("LEBL", "2024-12-31 07:00"))
        assert a.metar("LEBL", CUT + cu.LAT_METAR - pd.Timedelta(seconds=1)).valid.max() < CUT
    finally:
        os.chmod(root, 0o700)


# --------------------------------------------------------------------------- as-of reader
def test_asof_reader_needs_the_opening_order(world):
    w = world
    w.run()
    a = w.asof()
    with pytest.raises(cu.CustodyError, match="opening order"):
        a.metar("LEBL", CUT + cu.LAT_METAR)
    with pytest.raises(cu.CustodyError):
        cu.authorize_opening(w.frozen, w.opened)
    with pytest.raises(cu.CustodyError):
        cu.OpeningOrder(w.frozen, w.opened, "0" * 64)
    order = w.open_test()
    b = w.asof(order)
    t_cut = pd.Timestamp("2025-01-03 07:40", tz="UTC")
    got = b.metar("LEBL", t_cut)
    obs_max, avail = b.provenance(got)
    assert obs_max == pd.Timestamp("2025-01-03 07:30", tz="UTC") and avail <= t_cut
    assert got.valid.is_monotonic_increasing and got.valid.min() == pd.Timestamp("2024-12-20", tz="UTC")
    # a report observed at 07:31 is not yet in hand at 07:40 (10 min latency)
    assert b.metar("LEBL", "2025-01-03 07:39:59").valid.max() == pd.Timestamp("2025-01-03 07:00", tz="UTC")
    # changing the freeze revokes the order
    w.frozen.write_text(json.dumps({"frozen": "changed"}))
    with pytest.raises(cu.CustodyError):
        w.asof(order).metar("LEBL", t_cut)


def test_invariance_to_future_labels(two_worlds):
    """Worlds that differ only in the values of reports on or after the cut: the development side is the same
    byte for byte, and every as-of read is the same for any cut before the first changed report is in hand."""
    a, b = two_worlds
    a.run(), b.run()
    ma, mb = (json.loads(w.manifest.read_text()) for w in (a, b))
    for rel in ("metar/LEBL.parquet", "metar_ext/LEZL.parquet"):
        assert ma["entries"][rel]["dev"]["sha256"] == mb["entries"][rel]["dev"]["sha256"]
        assert ma["entries"][rel]["test"]["sha256"] != mb["entries"][rel]["test"]["sha256"]
    fa, fb = (json.loads(w.allowlist.read_text())["files"] for w in (a, b))
    assert {k: v["sha256"] for k, v in fa.items()} == {k: v["sha256"] for k, v in fb.items()}
    # year-end case: issued 31 December, every input read as of its availability; January cannot leak in
    for day, lead in (("2024-12-31", 72), ("2024-12-30", 48)):
        t = cu.wind_times(day, lead)
        pd.testing.assert_frame_equal(a.asof().metar("LEBL", t[1]), b.asof().metar("LEBL", t[1]))
        assert a.asof().metar("LEBL", t[1]).valid.max() < t[1]
    # with the order: a and b differ from the cut on, so they agree exactly for cuts before CUT + LAT
    oa, ob = a.open_test(), b.open_test()
    for t_cut in (CUT + cu.LAT_METAR - pd.Timedelta(seconds=1), CUT - pd.Timedelta(hours=1)):
        pd.testing.assert_frame_equal(a.asof(oa).metar("LEBL", t_cut), b.asof(ob).metar("LEBL", t_cut))
    later = CUT + cu.LAT_METAR
    assert not a.asof(oa).metar("LEBL", later).equals(b.asof(ob).metar("LEBL", later))


@pytest.mark.skipif(not (ROOT / "scripts" / "phase7_custody.py").is_file(), reason="phase-7 custody CLI not in this tree")
def test_cli_runs_twice(world):
    w = world
    spec = importlib.util.spec_from_file_location("phase7_custody_cli", ROOT / "scripts" / "phase7_custody.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    args = ["--data-dir", str(w.data), "--manifest", str(w.manifest), "--allowlist", str(w.allowlist),
            "--results-root", str(w.results)]
    mod.main([*args, "run"])
    first = json.loads(w.manifest.read_text())["entries"]
    mod.main([*args, "run"])
    mod.main([*args, "verify"])
    mod.main([*args, "status"])
    assert json.loads(w.manifest.read_text())["entries"] == first

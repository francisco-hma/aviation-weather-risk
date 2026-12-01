"""Phase 6, step 2 (v0.6.1): the FROZEN step-1 ISSR model verified against IAGOS in-situ humidity.

    ~/.venvs/awr/bin/python scripts/phase6_iagos.py inventory   # flights/segments/days, NO humidity read
    ~/.venvs/awr/bin/python scripts/phase6_iagos.py freeze      # pins the addendum (sha256) before opening
    ~/.venvs/awr/bin/python scripts/phase6_iagos.py open        # reads humidity, scores (needs the freeze)
    ~/.venvs/awr/bin/python scripts/phase6_iagos.py figures     # figures from results/phase6/iagos only

Protocol: docs/phase6_iagos_addendum.md (written and frozen from the inventory before any IAGOS humidity
was read). Raw IAGOS data (DOI 10.25326/06, CC BY 4.0) stay in $AWR_DATA_DIR/iagos_raw; only aggregate
tables are written to results/phase6/iagos/. Segment-level scratch goes to $AWR_DATA_DIR/phase6/iagos/.
"""

from __future__ import annotations

import os

os.environ.setdefault("OMP_NUM_THREADS", "2")

import argparse  # noqa: E402
import hashlib  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import resource  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from awr.config import DATA_DIR  # noqa: E402
from awr.sources import iagos as I  # noqa: E402
from awr.upper import extract as ex  # noqa: E402

OUT = REPO / "results" / "phase6" / "iagos"
STEP1 = REPO / "results" / "phase6"
IMG = REPO / "docs" / "img"
ADDENDUM = REPO / "docs" / "phase6_iagos_addendum.md"
RAW = DATA_DIR / "iagos_raw"
JOB = DATA_DIR / "upper" / "contrails"
SCRATCH = DATA_DIR / "phase6" / "iagos"
FREEZE = OUT / "addendum_freeze.json"
log = logging.getLogger("phase6_iagos")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def rss_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6


# ============================================================================================== compact
COMPACT = DATA_DIR / "iagos"  # compact tables (cruise/, profiles/, flights.parquet); never in the repo


def _compact_chunk(args) -> str:
    rows, tag = args
    parts = COMPACT / "_parts"
    out = parts / f"{tag}.done"
    if out.is_file():
        return tag
    cr, pr, me = [], [], []
    for flight, ts, l4 in rows:
        c, p, m = I.compact_flight(ts, l4 if isinstance(l4, str) else None)
        m["ts_file"], m["l4_file"] = Path(ts).name, Path(l4).name if isinstance(l4, str) else ""
        me.append(m)
        if len(c):
            cr.append(c)
        if len(p):
            pr.append(p)
    for name, lst in (("cruise", cr), ("profiles", pr)):
        if lst:
            pd.concat(lst, ignore_index=True).to_parquet(parts / f"{name}_{tag}.parquet", compression="zstd")
    pd.DataFrame(me).to_parquet(parts / f"meta_{tag}.parquet")
    out.write_text("ok")
    return tag


def stage_compact(roots: list[Path], n_jobs: int = 2) -> None:
    """Copy the needed IAGOS samples (with their flags, unchanged) into monthly zstd parquet files keyed by
    the flight's departure month; resumable; at most ``n_jobs`` processes."""
    from multiprocessing import get_context

    (COMPACT / "_parts").mkdir(parents=True, exist_ok=True)
    fl = I.list_flights(roots)
    chunk = 50
    jobs = []
    for c0 in range(0, len(fl), chunk):
        g = fl.iloc[c0 : c0 + chunk]
        jobs.append(
            (list(g.itertuples(index=False, name=None)), f"{g['flight'].iloc[0]}_{g['flight'].iloc[-1]}")
        )
    t0 = time.time()
    with get_context("spawn").Pool(n_jobs) as pool:
        for k, tag in enumerate(pool.imap_unordered(_compact_chunk, jobs)):
            if k % 10 == 0:
                log.info("compact %d/%d chunks, %.0f s", k + 1, len(jobs), time.time() - t0)
    parts = COMPACT / "_parts"
    for name in ("cruise", "profiles"):
        (COMPACT / name).mkdir(exist_ok=True)
        files = sorted(parts.glob(f"{name}_*.parquet"))
        months: dict = {}
        for f in files:
            for fl_ in pd.read_parquet(f, columns=["flight"])["flight"].unique():
                months.setdefault(fl_[:4] + "-" + fl_[4:6], set()).add(f)
        for m, fs in sorted(months.items()):
            d = pd.concat([pd.read_parquet(f) for f in sorted(fs)], ignore_index=True)
            d = d[d["flight"].str[:6] == m.replace("-", "")]
            d.sort_values(["flight", "time"]).to_parquet(
                COMPACT / name / f"{m}.parquet", compression="zstd", index=False
            )
            log.info("%s %s: %d rows", name, m, len(d))
    meta = pd.concat([pd.read_parquet(f) for f in sorted(parts.glob("meta_*.parquet"))], ignore_index=True)
    meta.to_parquet(COMPACT / "flights.parquet", index=False)
    sizes = {
        n: sum(f.stat().st_size for f in (COMPACT / n).glob("*.parquet")) / 1e6
        for n in ("cruise", "profiles")
    }
    log.info("compact done: %d flights; MB %s", len(meta), sizes)
    import shutil

    shutil.rmtree(parts)


def _winds_month(args) -> str:
    f, paths = args
    d = pd.read_parquet(f)
    if "u_ms" in d:
        return f.name
    parts = []
    for fl_, g in d.groupby("flight", sort=False):
        w = I.read_winds(paths[fl_])
        parts.append(g.merge(w, on="time", how="left"))
    pd.concat(parts, ignore_index=True).to_parquet(f, compression="zstd", index=False)
    return f.name


def stage_profile_winds(roots: list[Path], n_jobs: int = 1) -> None:
    """Add the aircraft winds (zon/mer_wind_AC with flags) to the compact profile tables (icing addendum);
    newer compactions copy them directly (``awr.sources.iagos._COPY``)."""
    from multiprocessing import get_context

    paths = I.list_flights(roots).set_index("flight")["ts_path"].to_dict()
    files = sorted((COMPACT / "profiles").glob("*.parquet"))
    with get_context("spawn").Pool(n_jobs) as pool:
        for name in pool.imap_unordered(_winds_month, [(f, paths) for f in files]):
            log.info("winds %s", name)


def compact_flights() -> pd.DataFrame:
    return pd.read_parquet(COMPACT / "flights.parquet")


def iter_cruise(columns: list[str], flights=None):
    """(flight, rows) from the compact cruise table, month by month (low memory)."""
    base = ["flight", "time", "lat", "lon", "p_hpa", "p_flag", "rhi_flag", "rhi_proc"]
    cols = list(dict.fromkeys(base + columns))
    want = None if flights is None else set(flights)
    for f in sorted((COMPACT / "cruise").glob("*.parquet")):
        d = pd.read_parquet(f, columns=cols)
        if want is not None:
            d = d[d["flight"].isin(want)]
        yield from d.groupby("flight", sort=True)


# ============================================================================================ inventory
def extracted_inits() -> list[pd.Timestamp]:
    out = []
    for f in sorted((JOB / "contrail_box").glob("*.parquet")):
        out += [
            pd.Timestamp(x, tz="UTC") if pd.Timestamp(x).tzinfo is None else pd.Timestamp(x)
            for x in ex.read_meta(f).get("inits", [])
        ]
    return sorted(set(out))


def stored_cells() -> pd.DataFrame:
    """Cells with GEFS summaries: the Iberian box (``contrail_box``) and the station/route cells."""
    from awr.upper.points import box_cells

    b = pd.DataFrame(box_cells(), columns=["ilat", "ilon"]).assign(src="box")
    pts = pd.read_csv(JOB / "points.csv")[["ilat", "ilon"]].drop_duplicates().assign(src="points")
    allc = pd.concat([b, pts]).drop_duplicates(["ilat", "ilon"])
    return allc.reset_index(drop=True)


def synoptic_times(t0: pd.Timestamp, t1: pd.Timestamp) -> pd.DatetimeIndex:
    return pd.date_range(t0.floor("D"), t1.ceil("D") + pd.Timedelta(days=1), freq="12h", tz="UTC")


def flight_valid_times(tt: pd.Series, vt_ext) -> list:
    """Extracted valid times that can match a flight (within 2 h of its first/last sample)."""
    lo, hi = tt.iloc[0] - pd.Timedelta(hours=2), tt.iloc[-1] + pd.Timedelta(hours=2)
    return [v for v in vt_ext if lo <= v <= hi]


def stage_inventory() -> None:
    """Cut segments around (a) the valid times of the extracted 3-day runs and (b) every 00/12 UTC (what a
    targeted extraction could add). Reads positions, pressure and humidity FLAGS only (compact tables)."""
    SCRATCH.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)
    meta = compact_flights()
    inits = extracted_inits()
    vt_ext = sorted({i + pd.Timedelta(hours=h) for i in inits for h in (24, 36)})
    log.info("%d flights, %d extracted inits (%d valid times)", len(meta), len(inits), len(vt_ext))
    segs = []
    t0 = time.time()
    for n, (f, tab) in enumerate(iter_cruise([])):
        df = I.frame_from_table(tab, humidity=False)
        tt = df["time"]
        for kind, vts in (
            ("extracted", flight_valid_times(tt, vt_ext)),
            ("any_00_12", synoptic_times(tt.iloc[0], tt.iloc[-1])),
        ):
            sg, _ = I.cut_segments(df, vts, flight=f)
            if len(sg):
                segs.append(sg.assign(match=kind))
        if n % 500 == 0:
            log.info("inventory %d flights, %.0f s, RSS %.0f MB", n, time.time() - t0, rss_mb())
    seg = pd.concat(segs, ignore_index=True)
    cells = stored_cells()
    seg = seg.merge(cells[["ilat", "ilon"]].assign(cell_stored=True), on=["ilat", "ilon"], how="left")
    seg["cell_stored"] = seg["cell_stored"].fillna(False).astype(bool)
    seg["init_time"] = seg["valid_time"].dt.floor("D") - pd.Timedelta(days=1)
    seg["lead_h"] = np.where(seg["valid_time"].dt.hour == 0, 24, 36)
    seg["year"] = issue_year(seg["init_time"])  # issue year (00 UTC run + 6 h), the unit of every split
    seg.to_parquet(SCRATCH / "segments_inventory.parquet", index=False)  # scratch (positions, no humidity)
    fm = meta.assign(date=pd.to_datetime(meta["flight"].str[:8], format="%Y%m%d", utc=True))
    inventory_tables(seg, fm, inits)


def prior_rates() -> dict:
    """Prior event rate per level for the blind sample rule: the step-1 development (2020-10..2022) Madrid
    frequency of the sonde window event (results/phase6/humidity_bias.csv, sonde_f_ge100_window)."""
    hb = pd.read_csv(STEP1 / "humidity_bias.csv")
    hb = hb[hb["station"] == "SPM00008221"]
    return {int(r.level_hpa): float(r.sonde_f_ge100_window) for r in hb.itertuples()}


def expected_event_days(seg: pd.DataFrame, rates: dict | None = None) -> float:
    """Sum over days of 1 - prod over the levels flown that day of (1 - prior rate): the number of days with
    at least one event expected before any IAGOS humidity is read."""
    rates = rates or prior_rates()
    if len(seg) == 0:
        return 0.0
    d = seg.assign(day=seg["valid_time"].dt.normalize())[["day", "level_hpa"]].drop_duplicates()
    q = d["level_hpa"].map(lambda L: 1.0 - rates[int(L)])
    return float((1.0 - q.groupby(d["day"]).prod()).sum())


def inventory_tables(seg: pd.DataFrame, fm: pd.DataFrame, inits) -> None:
    fm = fm.copy()
    fm["year"] = pd.to_datetime(fm["date"]).dt.year
    rows = []
    for yr, g in fm.groupby("year"):
        rows.append(
            {
                "year": yr,
                "flights": len(g),
                "flights_cruise_in_areas": int((g["n_cruise_box"] > 0).sum()),
                "flights_profile_in_areas": int((g["n_profile_box"] > 0).sum()),
                "flights_with_l4": int(g["has_l4"].sum()),
                "programs": ",".join(sorted(set(g["program"]))),
            }
        )
    pd.DataFrame(rows).to_csv(OUT / "inventory_flights.csv", index=False)
    s = seg.copy()
    s["region"] = np.where(s["area"].isin(I.VERIFY_AREAS), "iberia+canaries", s["area"])
    rows = []
    for (match, region, yr), g in s.groupby(["match", "region", "year"]):
        base = g[g["labelled"] & g["cell_stored"]] if region != "france" else g[g["labelled"]]
        prim = base[base["in_window"]]
        rows.append(
            {
                "match": match,
                "region": region,
                "year": yr,
                "segments_all": len(g),
                "segments_labelled": int(g["labelled"].sum()),
                "segments_usable": len(base),
                "segments_primary": len(prim),
                "flights_primary": prim["flight"].nunique(),
                "days_primary": prim["valid_time"].dt.normalize().nunique(),
                "valid_times_primary": prim["valid_time"].nunique(),
                "blocks7_primary": prim["init_time"]
                .dt.normalize()
                .map(lambda d: (d - pd.Timestamp("1970-01-01", tz="UTC")).days // 7)
                .nunique(),
                **{f"primary_{L}": int((prim["level_hpa"] == L).sum()) for L in I.LEVELS},
                "primary_canaries": int((prim["area"] == "canaries").sum()),
                "expected_event_days": round(expected_event_days(prim), 1),
            }
        )
    tab = pd.DataFrame(rows)
    tab.to_csv(OUT / "inventory_segments.csv", index=False)
    print(pd.read_csv(OUT / "inventory_flights.csv").to_string(index=False))
    print(tab.to_string(index=False))


# ============================================================================================== freezes
STEP2_CODE = ("awr/sources/iagos.py", "scripts/phase6_iagos.py")
OPENED = OUT / "opened.json"


def step1_frozen() -> dict:
    """The frozen step-1 choices and their sha256, which must be the one under which step 1 opened its
    test (results/phase6/test_opened.json, last entry): the model verified here is that model."""
    path = STEP1 / "frozen_choices.json"
    h = sha256(path)
    opened = json.loads((STEP1 / "test_opened.json").read_text())
    if h != opened[-1]["frozen_sha256"]:
        raise SystemExit(f"step-1 freeze {h[:12]} is not the opened one {opened[-1]['frozen_sha256'][:12]}")
    return {"frozen": json.loads(path.read_text()), "sha256": h}


def code_hashes() -> dict:
    return {f: sha256(REPO / f) for f in STEP2_CODE}


def stage_freeze(note: str, after_opening: str = "") -> None:
    """Pin the addendum (and the step-2 code and inventory) before any IAGOS humidity is read. After an
    opening only the CODE may be re-pinned (a bug fix), with ``after_opening`` stating why; the addendum must
    be byte-identical, and the previous freeze is kept in the record."""
    if any(e.get("kind") == "closed" for e in opened_runs()):
        raise SystemExit("step 2 is closed: no further freeze or opening (opened.json)")
    prev = json.loads(FREEZE.read_text()) if FREEZE.is_file() else None
    if OPENED.is_file():
        if not after_opening:
            raise SystemExit("step 2 already opened: only a code re-freeze with --after-opening is allowed")
        if prev is None or prev["addendum_sha256"] != sha256(ADDENDUM):
            raise SystemExit("the addendum changed after the opening: not allowed")
    s1 = step1_frozen()
    rec = {
        "frozen_utc": pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds"),
        "addendum_sha256": sha256(ADDENDUM),
        "step1_frozen_sha256": s1["sha256"],
        "code_sha256": code_hashes(),
        "inventory_sha256": {f.name: sha256(f) for f in sorted(OUT.glob("inventory_*.csv"))},
        "inventory_parquet_sha256": sha256(SCRATCH / "segments_inventory.parquet"),
        "ladder_gate_sha256": sha256(gate_f) if (gate_f := OUT / "ladder_gate.csv").is_file() else None,
        "mode": primary_mode(pd.read_parquet(SCRATCH / "segments_inventory.parquet")),
        "note": note,
    }
    if after_opening:
        rec["refreeze_after_opening"] = after_opening
        rec["previous_freeze"] = prev  # the whole earlier manifest, history included
        rec["inventory_sha256"] = prev["inventory_sha256"]
    FREEZE.write_text(json.dumps(rec, indent=1))
    log.info("addendum frozen: %s", rec["addendum_sha256"][:12])


def load_inventory() -> pd.DataFrame:
    return pd.read_parquet(SCRATCH / "segments_inventory.parquet")


def read_frozen_gate() -> pd.DataFrame:
    return pd.read_csv(OUT / "ladder_gate.csv")


def opened_runs() -> list:
    return json.loads(OPENED.read_text()) if OPENED.is_file() else []


def label_selection(inv: pd.DataFrame, keys: pd.DataFrame) -> pd.DataFrame:
    """Segments whose labels an opening reads, decided blind: labelled; the 3-day matches plus the extra
    00/12 UTC matches at other valid times; France only for issue years before the test year (training only,
    addendum 6.3); and only segments whose (init, lead, cell) has GEFS summaries."""
    lab = inv[inv["labelled"]]
    ext_vt = set(lab.loc[lab["match"] == "extracted", "valid_time"])
    s = lab[(lab["match"] == "extracted") | ~lab["valid_time"].isin(ext_vt)]
    s = s[~((s["area"] == "france") & (issue_year(s["init_time"]) >= TEST_YEAR))]
    k = ["init_time", "lead_h", "ilat", "ilon"]
    s = s.astype({"lead_h": int, "ilat": int, "ilon": int})
    return s.merge(keys.drop_duplicates(k), on=k).reset_index(drop=True)


def primary_set(inv: pd.DataFrame) -> pd.DataFrame:
    """Primary segments (addendum section 3): 3-day-run matches, labelled, in the frozen +-25 hPa window,
    Iberia or Canaries, cell with stored GEFS summaries."""
    m = (inv["match"] == "extracted") & inv["labelled"] & inv["in_window"] & inv["cell_stored"]
    return inv[m & inv["area"].isin(I.VERIFY_AREAS)]


def primary_mode(inv: pd.DataFrame) -> dict:
    """Blind decision (addendum section 5): verification if the primary set has >= 20 expected event-days
    and >= 30 seven-day blocks, else descriptive."""
    p = primary_set(inv)
    e = expected_event_days(p)
    nb = int(p["init_time"].map(lambda d: (d - pd.Timestamp("1970-01-01", tz="UTC")).days // 7).nunique())
    mode = "verification" if e >= MIN_EVENT_DAYS and nb >= MIN_BLOCKS else "descriptive"
    return {
        "mode": mode,
        "segments": len(p),
        "days": int(p["valid_time"].dt.normalize().nunique()),
        "expected_event_days": round(e, 1),
        "blocks7": nb,
    }


def ladder_gate(inv: pd.DataFrame, have: pd.DataFrame) -> pd.DataFrame:
    """Blind gate of the IAGOS-trained ladder (addendum section 6): train, validation (any area with GEFS
    summaries, France included once extracted) and test (Iberia+Canaries) each need >= 20 expected
    event-days; the test also >= 30 blocks. ``have``: (init_time, lead_h, ilat, ilon) with summaries."""
    s = inv[inv["labelled"] & inv["in_window"]]
    ext_vt = set(s.loc[s["match"] == "extracted", "valid_time"])  # as stage_open: no double counting
    s = s[(s["match"] == "extracted") | ~s["valid_time"].isin(ext_vt)]
    hv = have.astype({"lead_h": int, "ilat": int, "ilon": int})
    s = s.astype({"lead_h": int, "ilat": int, "ilon": int})
    s = s.merge(hv, on=["init_time", "lead_h", "ilat", "ilon"])
    s = s.drop_duplicates(["flight", "valid_time", "t_start", "level_hpa"])
    m = split_masks(s)
    rows = []
    for part in ("train", "val", "test"):
        d = s[m[part]]
        if part == "test":
            d = d[d["area"].isin(I.VERIFY_AREAS)]
        nb = int(d["init_time"].map(lambda x: (x - pd.Timestamp("1970-01-01", tz="UTC")).days // 7).nunique())
        e = expected_event_days(d)
        ok = e >= MIN_EVENT_DAYS and (part != "test" or nb >= MIN_BLOCKS)
        rows.append(
            {
                "part": part,
                "segments": len(d),
                "days": int(d["valid_time"].dt.normalize().nunique()),
                "france_segments": int((d["area"] == "france").sum()),
                "expected_event_days": round(e, 1),
                "blocks7": nb,
                "passes": ok,
            }
        )
    return pd.DataFrame(rows)


def stage_gate() -> pd.DataFrame:
    """Blind ladder gate (addendum 6.3) from the inventory and the GEFS summaries that exist; no humidity."""
    inv = pd.read_parquet(SCRATCH / "segments_inventory.parquet")
    g = ladder_gate(inv, gefs_keys())
    g.to_csv(OUT / "ladder_gate.csv", index=False)
    log.info("ladder gate (blind):\n%s", g.to_string(index=False))
    return g


INVENTORY_CSVS = ("inventory_flights.csv", "inventory_segments.csv")


def check_addendum_freeze(freeze: dict | None = None) -> dict:
    """Refuse to read humidity unless the addendum, the step-2 code and the step-1 freeze are the frozen
    ones."""
    if any(e.get("kind") == "closed" for e in opened_runs()):  # checked first (review 2)
        raise SystemExit("step 2 is closed: no further opening (opened.json)")
    if freeze is None:
        if not FREEZE.is_file():
            raise SystemExit("run the freeze stage first (docs/phase6_iagos_addendum.md must be frozen)")
        freeze = json.loads(FREEZE.read_text())
    if not ADDENDUM.is_file() or freeze.get("addendum_sha256") != sha256(ADDENDUM):
        raise SystemExit("docs/phase6_iagos_addendum.md changed since the freeze")
    changed = [f for f, h in code_hashes().items() if freeze.get("code_sha256", {}).get(f) != h]
    if changed:
        raise SystemExit(f"step-2 code changed since the freeze: {changed}")
    if freeze.get("step1_frozen_sha256") != step1_frozen()["sha256"]:
        raise SystemExit("the step-1 freeze changed")
    # every kind of inventory hash is mandatory (review 2): both CSV tables, the parquet, the gate file
    inv = freeze.get("inventory_sha256") or {}
    if set(inv) != set(INVENTORY_CSVS):
        raise SystemExit(f"the freeze must pin exactly {INVENTORY_CSVS} (has {sorted(inv)})")
    for name, h in inv.items():
        if not (OUT / name).is_file() or sha256(OUT / name) != h:
            raise SystemExit(f"inventory table {name} differs from the frozen one")
    for key, f in (("inventory_parquet_sha256", SCRATCH / "segments_inventory.parquet"),
                   ("ladder_gate_sha256", OUT / "ladder_gate.csv")):
        if not freeze.get(key):
            raise SystemExit(f"the freeze does not pin {f.name} ({key})")
        if not f.is_file() or sha256(f) != freeze[key]:
            raise SystemExit(f"{f.name} differs from the frozen one")
    return freeze


def register_opening(freeze: dict, note: str, gate: pd.DataFrame | None = None) -> None:
    runs = json.loads(OPENED.read_text()) if OPENED.is_file() else []
    runs.append(
        {
            "opened_utc": pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds"),
            "addendum_sha256": freeze["addendum_sha256"],
            "step1_frozen_sha256": freeze["step1_frozen_sha256"],
            "code_sha256": code_hashes(),
            "gate_before_labels": None if gate is None else gate.to_dict("records"),
            "note": note,
        }
    )
    OPENED.write_text(json.dumps(runs, indent=1))


# ============================================================================================ outcomes
SEASON = {
    12: "DJF",
    1: "DJF",
    2: "DJF",
    3: "MAM",
    4: "MAM",
    5: "MAM",
    6: "JJA",
    7: "JJA",
    8: "JJA",
    9: "SON",
    10: "SON",
    11: "SON",
}
PRIMARY = "any_ge100"
EVENTS2 = ("any_ge100", "mean_ge100", "any_ge090", "any_ge095", "any_ge105")
N_BOOT, SEED, BLOCK_DAYS = 2000, 20261201, 7
MIN_EVENT_DAYS, MIN_BLOCKS = 20, 30
VAL_YEAR, TEST_YEAR = 2023, 2024  # IAGOS ladder split (addendum section 6)
EDGES = np.round(np.arange(0.0, 1.651, 0.05), 2)


def issue_year(init) -> np.ndarray:
    return (pd.to_datetime(pd.Series(init), utc=True) + pd.Timedelta(hours=6)).dt.year.to_numpy()


LABEL_COLS = ("rhi", "rhi_err", "t_k", "t_k_flag", "pv")  # columns read only when the test is opened


BLIND_COLS = ["flight", "time", "lat", "lon", "p_hpa", "p_flag", "rhi_flag", "rhi_proc"]


def cruise_months() -> list[Path]:
    return sorted((COMPACT / "cruise").glob("*.parquet"))


def read_month_blind(f: Path, flights) -> pd.DataFrame:
    """Blind columns (position, time, pressure, quality flags) of the given flights in one monthly table;
    the index is the row position in the flight-filtered table."""
    import pyarrow.parquet as pq

    d = pq.read_table(f, columns=BLIND_COLS, filters=[("flight", "in", sorted(flights))]).to_pandas()
    return d.reset_index(drop=True)


def read_month_labels(f: Path, flights, rows: np.ndarray) -> pd.DataFrame:
    """Label columns at the given row positions of the same flight-filtered table only. Parquet decodes the
    pages of those flights' columns; only the requested rows are kept and converted, nothing else is used."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    t = pq.read_table(f, columns=["time", *LABEL_COLS], filters=[("flight", "in", sorted(flights))])
    out = t.take(pa.array(np.asarray(rows, "int64"))).to_pandas()
    out.index = np.asarray(rows)
    return out


def segment_outcomes(seg_inv: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Humidity and ECMWF PV of the selected segments only (review 2, MUST 1): per monthly table, the blind
    columns of the selected flights are read and the flights are re-cut exactly as in the inventory; the
    label columns are then taken only at the rows of the samples of selected segments, and the summaries
    are computed on those samples alone (a non-selected segment of the same flight gets no label)."""
    inits = extracted_inits()
    vt_ext = sorted({i + pd.Timedelta(hours=h) for i in inits for h in (24, 36)})
    out = []
    hist = {L: np.zeros(len(EDGES) - 1, int) for L in I.LEVELS}
    by_flight = dict(tuple(seg_inv.groupby("flight")))
    n = 0
    for f in cruise_months():
        blind = read_month_blind(f, by_flight)
        if blind.empty:
            continue
        todo, keep = [], []
        for fl, tab in blind.groupby("flight", sort=True):
            tab = tab.sort_values("time", kind="stable")  # frame rows <-> table rows
            df = I.frame_from_table(tab, humidity=False)
            pos = tab.index.to_numpy()
            for kind, gk in by_flight[fl].groupby("match"):
                vts = (
                    flight_valid_times(df["time"], vt_ext)
                    if kind == "extracted"
                    else synoptic_times(df["time"].iloc[0], df["time"].iloc[-1])
                )
                s_, seg_of = I.cut_segments(df, vts, flight=fl)
                same = s_.set_index("seg").loc[gk["seg"], ["level_hpa", "ilat", "ilon"]].to_numpy()
                assert (same == gk[["level_hpa", "ilat", "ilon"]].to_numpy()).all(), fl
                sel = np.where(np.isin(seg_of, gk["seg"].to_numpy()), seg_of, -1)
                todo.append((fl, kind, gk, df, pos, sel))
                keep.append(pos[sel >= 0])
            n += 1
        rows = np.unique(np.concatenate(keep)) if keep else np.array([], int)
        lab = None if DRY["on"] else read_month_labels(f, by_flight, rows)
        for fl, kind, gk, df, pos, sel in todo:
            out.append(_kind_outcomes(_with_labels(df, pos, sel, lab, fl), gk, kind, sel, hist))
        log.info("humidity %s: %d flights so far, RSS %.0f MB", getattr(f, "stem", "-"), n, rss_mb())
    hrows = [
        {"level_hpa": L, "bin_lo": EDGES[i], "bin_hi": EDGES[i + 1], "iagos_samples": int(c[i])}
        for L, c in hist.items()
        for i in range(len(c))
    ]
    return pd.concat(out, ignore_index=True), pd.DataFrame(hrows)


def _with_labels(df, pos, sel, lab, fl) -> pd.DataFrame:
    """The blind frame plus label columns at the selected samples (NaN elsewhere), with the reader's flag
    rules. ``lab`` None: the dry run, seeded noise instead of any label."""
    d = df.copy()
    m = sel >= 0
    for c in ("rhi", "rhi_err", "t_k", "pv"):
        d[c] = np.nan
    if lab is None:
        rng = np.random.default_rng(int(fl[-8:]))
        d.loc[m & d["rhi_ok"].to_numpy(), "rhi"] = rng.uniform(0.3, 1.3, len(d))[m & d["rhi_ok"].to_numpy()]
        d.loc[m, "rhi_err"], d.loc[m, "t_k"] = 0.05, 220.0
        d.loc[m, "pv"] = rng.uniform(0, 6, len(d))[m]
        return d
    x = lab.loc[pos[m]]
    assert (pd.to_datetime(x["time"], utc=True).to_numpy() == d.loc[m, "time"].to_numpy()).all(), fl
    ok = d.loc[m, "rhi_ok"].to_numpy()
    d.loc[m, "rhi"] = np.where(ok, x["rhi"].to_numpy(float), np.nan)
    d.loc[m, "rhi_err"] = np.where(ok, x["rhi_err"].to_numpy(float), np.nan)
    d.loc[m, "t_k"] = np.where(x["t_k_flag"].to_numpy() == I.GOOD, x["t_k"].to_numpy(float), np.nan)
    d.loc[m, "pv"] = x["pv"].to_numpy(float)
    return d


# IAGOS humidity summaries get an ``obs_`` prefix: the GEFS summaries the frozen L1 reads are also called
# rhi_mean, rhi_max ... and must never be confused with the observation (first opening, docs section 9).
OBS_RENAME = {
    c: f"obs_{c}" for c in ("rhi_mean", "rhi_max", "rhi_p90", "rhi_err_mean", "t_mean_k", "f_ge100")
}


def _kind_outcomes(df, g, kind, seg_of, hist) -> pd.DataFrame:
    """Summaries of the selected segments (``seg_of`` is -1 for every other sample)."""
    h = I.segment_humidity(df, seg_of).rename(columns=OBS_RENAME)  # never a GEFS column name
    pv = pd.DataFrame({"seg": seg_of, "pv": df["pv"].to_numpy(float)})
    pv = pv[pv["seg"] >= 0].groupby("seg")["pv"].mean().rename("pv_mean").reset_index()
    h = h.merge(pv, on="seg", how="left")
    if kind == "extracted":  # the histogram describes the primary set only
        win = g.loc[g["in_window"] & g["area"].isin(I.VERIFY_AREAS) & g["cell_stored"], ["seg", "level_hpa"]]
        smp = pd.DataFrame({"seg": seg_of, "rhi": df["rhi"].to_numpy(float)}).merge(win, on="seg")
        for L, x in smp.groupby("level_hpa"):
            v = x["rhi"].to_numpy(float)
            hist[int(L)] += np.histogram(np.clip(v[np.isfinite(v)], 0, EDGES[-1] - 1e-4), EDGES)[0]
    return g.merge(h, on="seg", how="left")


EXTRA_JOBS = ("contrails_iagos_france", "contrails_iagos_iberia")  # Kaggle extractions (spec files)


def extra_point_summaries() -> pd.DataFrame:
    """Station/route-cell summaries of the targeted runs: the statistics of step 1's ``summaries.parquet``
    (:func:`awr.contrails.summaries_from_members`) from their member values. Forecasts only; cached."""
    import pyarrow.parquet as pq

    from awr import contrails as C

    f = SCRATCH / "summaries_extra.parquet"
    if f.is_file():
        return pd.read_parquet(f)
    pts = pd.read_csv(JOB / "points.csv")
    cells = pts[["ilat", "ilon"]].drop_duplicates().astype("int16")
    st_cells = pts[pts["point_id"].isin(C.STATIONS)][["ilat", "ilon"]].drop_duplicates().astype("int16")
    cols = ["init_time", "lead_h", "valid_time", "member", "ilat", "ilon", "level_hpa", "t", "q", "rh", "rhi"]
    out = []
    for job in EXTRA_JOBS:
        for g in sorted((DATA_DIR / "upper" / job / "contrail_points").glob("*.parquet")):
            d = pq.read_table(g, columns=cols).to_pandas()
            d = d.astype({"ilat": "int16", "ilon": "int16"}).merge(cells, on=["ilat", "ilon"], how="inner")
            out.append(C.summaries_from_members(d, sac_cells=st_cells))
            log.info("extra point summaries %s/%s: %d rows", job, g.stem, len(out[-1]))
    s = pd.concat(out, ignore_index=True) if out else pd.DataFrame()
    s.to_parquet(f, compression="zstd", index=False)
    return s


def gefs_keys() -> pd.DataFrame:
    """(init_time, lead_h, ilat, ilon) with GEFS summaries in any job (box tables and point summaries)."""
    import pyarrow.parquet as pq

    k = ["init_time", "lead_h", "ilat", "ilon"]
    parts = []
    for job in [JOB] + [DATA_DIR / "upper" / j for j in EXTRA_JOBS]:
        for f in sorted((job / "contrail_box").glob("*.parquet")):
            parts.append(pq.read_table(f, columns=k).to_pandas().drop_duplicates())
    for s in (pd.read_parquet(DATA_DIR / "phase6" / "summaries.parquet", columns=k), extra_point_summaries()):
        parts.append(s[k].drop_duplicates())
    out = pd.concat(parts, ignore_index=True)
    out["init_time"] = pd.to_datetime(out["init_time"], utc=True)
    return out.astype({"lead_h": int, "ilat": int, "ilon": int}).drop_duplicates()


def gefs_features(seg: pd.DataFrame) -> pd.DataFrame:
    """L1 predictors at each segment's (init, lead, cell): box summaries, or the station/route summaries of
    step 1 for cells outside the box (both are the same statistics of the same members)."""
    from awr import contrails as C

    need = seg[["init_time", "lead_h"]].drop_duplicates()
    months = sorted(set(need["init_time"].dt.strftime("%Y-%m")))
    cells = seg[["ilat", "ilon"]].drop_duplicates().astype("int16")
    k4 = ["init_time", "lead_h", "ilat", "ilon"]  # only the keys the segments use (neighbours are levels)
    need4 = seg[k4].drop_duplicates().astype({"lead_h": int, "ilat": int, "ilon": int})
    need4["init_time"] = pd.to_datetime(need4["init_time"], utc=True)

    def keep(d):
        d = d.astype({"lead_h": int, "ilat": int, "ilon": int})
        return d.merge(need4, on=k4)

    parts = []
    for job in [JOB] + [DATA_DIR / "upper" / j for j in EXTRA_JOBS]:
        for m in months:
            f = job / "contrail_box" / f"{m}.parquet"
            if not f.is_file():
                continue
            d = pd.read_parquet(f).merge(cells, on=["ilat", "ilon"])
            d["init_time"] = pd.to_datetime(d["init_time"], utc=True)
            parts.append(keep(d[d["init_time"].isin(set(need["init_time"]))]))
    box = pd.concat(parts, ignore_index=True)
    box = box.drop_duplicates(["init_time", "lead_h", "ilat", "ilon", "level_hpa"])  # the 3-day job first
    mf_box = C.model_frame(box)
    summ = pd.concat([pd.read_parquet(DATA_DIR / "phase6" / "summaries.parquet"), extra_point_summaries()])
    summ["init_time"] = pd.to_datetime(summ["init_time"], utc=True)
    summ = summ.drop_duplicates(["init_time", "lead_h", "ilat", "ilon", "level_hpa"])  # 3-day job first
    summ = keep(summ[summ["init_time"].isin(set(need["init_time"]))])
    mf_pts = C.model_frame(summ)
    key = ["init_time", "lead_h", "ilat", "ilon", "level_hpa"]
    mf = pd.concat([mf_box, mf_pts[~mf_pts.set_index(key).index.isin(mf_box.set_index(key).index)]])
    mf["init_time"] = pd.to_datetime(mf["init_time"], utc=True)
    for k in ("lead_h", "ilat", "ilon", "level_hpa"):
        mf[k] = mf[k].astype(int)
    return mf.drop(columns=["valid_time"], errors="ignore")


def madrid_cases():
    """Step-1 cases (all five stations), Madrid observations, the frozen choices."""
    import phase6_contrails as P6

    summ, _, pts = P6.gefs_inputs()
    ev, _ = P6.sonde_inputs(True)
    cases = P6.case_table(summ, pts, ev)
    obs = ev[ev["station"] == P6.C.MADRID].copy()
    obs["valid_time"] = pd.to_datetime(obs["valid_time"], utc=True)
    return cases, obs


def _xy(df, cols, y):
    ok = df[cols].notna().all(axis=1) & df[y].notna()
    return df.loc[ok, cols], df.loc[ok, y].to_numpy(float)


def _pred(model, df, cols):
    X = df[cols]
    ok = X.notna().all(axis=1).to_numpy()
    out = np.full(len(df), np.nan)
    if ok.any():
        out[ok] = model.predict_proba(X[ok])
    return out


def frozen_l1(cases: pd.DataFrame, frozen: dict, years) -> tuple[dict, pd.DataFrame]:
    """The frozen step-1 L1 for each issue year, exactly as step 1 built it: features and pooling from the
    freeze; for Y >= 2023 the ridge strength re-selected on (labels valid before Y-1 / issued in Y-1, labels
    valid before Y) over the frozen grid, then refitted on every Madrid label valid before Y; for 2022 the
    development model (frozen l2, labels before 2022). Returns ({year: (model, l2)}, check table)."""
    from awr import contrails as C
    from awr.postprocess.logistic import Logistic

    fz = frozen["levels"]["L1"]
    cols = C.FEATURE_SETS[fz["features"]]
    assert fz["pooling"] == "madrid"
    mad = cases[cases["station"] == C.MADRID]
    vt = pd.to_datetime(mad["valid_time"], utc=True)
    iy = issue_year(mad["init_time"])

    def before(y):
        return (vt < pd.Timestamp(f"{y}-01-01", tz="UTC")).to_numpy()

    models, rows = {}, []
    for Y in years:
        if Y <= 2022:
            l2 = frozen["dev_hyperparameters"]["L1"]["l2"]
        else:
            tr, va = mad[before(Y - 1)], mad[(iy == Y - 1) & before(Y)]
            best = (np.inf, None)
            for l2c in frozen["grids"]["L1/DL l2"]:
                m = Logistic(l2=l2c).fit(*_xy(tr, cols, "ISSR"))
                p, yv = _pred(m, va, cols), va["ISSR"].to_numpy(float)
                ok = np.isfinite(p) & np.isfinite(yv)
                bs = float(np.mean((p[ok] - yv[ok]) ** 2))
                if bs < best[0] - 1e-12:
                    best = (bs, l2c)
            l2 = best[1]
        models[Y] = (Logistic(l2=l2).fit(*_xy(mad[before(Y)], cols, "ISSR")), l2)
        rows.append({"issue_year": Y, "l2": l2, "n_fit": int(np.isfinite(mad.loc[before(Y), "ISSR"]).sum())})
    return models, pd.DataFrame(rows)


OBS_COLS_PREFIXES = ("obs_", "any_ge", "mean_ge", "n_good", "good_frac", "labelled", "pv_mean")


def leakage_check(seg: pd.DataFrame, models: dict) -> pd.DataFrame:
    """No forecast may see the observation: (1) no L1 predictor is an IAGOS-derived column; (2) the L1
    forecasts are identical when every IAGOS-derived column is shuffled (canary). Raises otherwise."""
    rng = np.random.default_rng(SEED)
    obs_cols = [c for c in seg.columns if c.startswith(OBS_COLS_PREFIXES)]
    rows = []
    for Y, (m, _) in models.items():
        bad = [c for c in m.columns_ if c in obs_cols]
        r = (seg["issue_year"] == Y).to_numpy()
        if not r.any():
            continue
        sh = seg[r].copy()
        for c in obs_cols:
            sh[c] = rng.permutation(sh[c].to_numpy())
        d = np.nanmax(np.abs(_pred(m, sh, m.columns_) - seg.loc[r, "L1"].to_numpy(float)))
        rows.append({"issue_year": Y, "obs_columns": len(obs_cols), "obs_in_predictors": len(bad),
                     "max_change_when_obs_shuffled": float(d)})  # fmt: skip
        if bad or d > 0:
            raise SystemExit(f"leakage: predictors {bad}, change {d}")
    return pd.DataFrame(rows)


def reproduce_step1(cases: pd.DataFrame, models: dict) -> pd.DataFrame:
    """The rebuilt L1 must give step 1's own Madrid test forecasts (results/phase6/predictions.parquet)."""
    from awr import contrails as C

    pr = pd.read_parquet(STEP1 / "predictions.parquet")
    pr = pr[(pr["event"] == "ISSR") & (pr["station"] == C.MADRID)]
    rows = []
    key = ["init_time", "lead_h", "level_hpa"]
    c = cases[cases["station"] == C.MADRID].copy()
    c["init_time"] = pd.to_datetime(c["init_time"], utc=True)
    for Y, (m, _) in models.items():
        if Y not in set(pr["test_year"]):
            continue
        p = pr[pr["test_year"] == Y].assign(init_time=lambda d: pd.to_datetime(d["init_time"], utc=True))
        p = p[p["L1"].notna()]
        q = p.merge(c, on=key, suffixes=("", "_c"))
        mine = _pred(m, q, m.columns_)
        d = np.abs(mine - q["L1"].to_numpy(float))
        kp = set(map(tuple, p[key].astype(str).to_numpy()))
        kq = set(map(tuple, q[key].astype(str).to_numpy()))
        cover = (  # coverage by unique key, not by counts (review 2)
            not p.duplicated(key).any() and not q.duplicated(key).any() and kp == kq and np.isfinite(d).all()
        )
        rows.append(
            {"issue_year": Y, "step1_keys": len(kp), "step1_duplicate_keys": int(p.duplicated(key).sum()),
             "matched_keys": len(kq), "matched_duplicate_keys": int(q.duplicated(key).sum()),
             "compared": int(np.isfinite(d).sum()), "full_coverage": bool(cover),
             "max_abs_diff": float(np.nanmax(d))}
        )
    out = pd.DataFrame(rows)
    if len(out) and not out["full_coverage"].all():
        raise SystemExit(f"rebuilt L1 not compared on every step-1 forecast: {out.to_dict('records')}")
    if len(out) and not (out["max_abs_diff"] < 1e-6).all():
        raise SystemExit(f"rebuilt L1 differs from step 1: {out.to_dict('records')}")
    return out


def climatology_iagos(past: pd.DataFrame, cases: pd.DataFrame, event: str, min_n: int = 20) -> np.ndarray:
    """C_IAGOS: frequency of the event in IAGOS segments by level x season, from segments whose label is
    valid before 1 January of the case's issue year (level only if that cell has fewer than ``min_n``;
    NaN if no earlier segment)."""
    o = past[past[event].notna()]
    ovt = label_time(o)
    oseas = ovt.dt.month.map(SEASON).to_numpy()
    cvt = pd.to_datetime(cases["valid_time"], utc=True)
    cseas = cvt.dt.month.map(SEASON).to_numpy()
    iy = issue_year(cases["init_time"])
    out = np.full(len(cases), np.nan)
    lev = cases["level_hpa"].astype(int).to_numpy()
    olev = o["level_hpa"].astype(int).to_numpy()
    y = o[event].astype(float).to_numpy()
    for i in range(len(cases)):
        prev = (ovt < pd.Timestamp(f"{iy[i]}-01-01", tz="UTC")).to_numpy() & (olev == lev[i])
        cell = prev & (oseas == cseas[i])
        if cell.sum() >= min_n:
            out[i] = y[cell].mean()
        elif prev.sum() >= min_n:
            out[i] = y[prev].mean()
    return out


def label_time(s: pd.DataFrame) -> pd.Series:
    """When a label is known: the last sample of the segment (``t_end``) when present, never before the
    nominal valid time (review 1: cut on the observation, not the nominal hour)."""
    vt = pd.to_datetime(s["valid_time"], utc=True)
    if "t_end" in s:
        te = pd.to_datetime(s["t_end"], utc=True)
        vt = vt.where(te.isna() | (te <= vt), te)
    return vt.reset_index(drop=True).set_axis(s.index)


def split_masks(s: pd.DataFrame, val_year: int = VAL_YEAR, test_year: int = TEST_YEAR) -> dict:
    """Walk-forward split by issue year (step-1 rule): train = labels valid before 1 Jan of ``val_year``;
    validation = issued in ``val_year`` with labels valid before 1 Jan of ``test_year``; final refit = every
    label valid before 1 Jan of ``test_year``; test = issued in ``test_year``. All segments of a valid time
    (hence of a flight leg and of a day's run) share one issue time, so they never straddle two parts."""
    vt = label_time(s)
    iy = issue_year(s["init_time"])
    b = lambda y: (vt < pd.Timestamp(f"{y}-01-01", tz="UTC")).to_numpy()  # noqa: E731
    return {
        "train": b(val_year),
        "val": (iy == val_year) & b(test_year),
        "fit_final": b(test_year),
        "test": iy == test_year,
    }


# ---------------------------------------------------------------------------------------------- scoring
def event_days(d: pd.DataFrame, event: str) -> int:
    return int(d.loc[d[event] > 0.5, "valid_time"].dt.normalize().nunique())


def score(d: pd.DataFrame, systems: list[str], ref: str, event: str, subset: str) -> tuple[list, list]:
    """Brier, BSS vs ``ref`` with 7-day block-bootstrap intervals (blocks of init dates: every segment of a
    day stays in one block), paired differences vs ``ref`` and between the listed pairs."""
    from awr import verify as V
    from awr.postprocess.evaluation import diebold_mariano

    ok = d[event].notna().to_numpy().copy()
    for s_ in systems + [ref]:
        ok &= np.isfinite(d[s_].to_numpy(float))
    d = d[ok]
    if len(d) == 0:
        return [], []
    y = d[event].to_numpy(float)
    blocks = V.date_blocks(d["init_time"], BLOCK_DAYS)
    ps = {s_: d[s_].to_numpy(float) for s_ in dict.fromkeys(systems + [ref])}
    pairs = [(s_, ref) for s_ in systems if s_ != ref]
    b = V.bootstrap_brier(ps, y, blocks, p_ref=ps[ref], n_boot=N_BOOT, seed=SEED, pairs=pairs)
    ne, nd, nb = int(y.sum()), event_days(d, event), len(np.unique(blocks))
    rep = nd >= MIN_EVENT_DAYS and nb >= MIN_BLOCKS
    rows = [
        {
            "subset": subset,
            "event": event,
            "system": s_,
            "ref": ref,
            "n": len(d),
            "events": ne,
            "event_days": nd,
            "days": int(d["valid_time"].dt.normalize().nunique()),
            "n_blocks": nb,
            "reportable": rep,
            "base_rate": float(y.mean()),
            "brier": b["ci"][s_]["bs"],
            "brier_lo": b["ci"][s_]["bs_lo"],
            "brier_hi": b["ci"][s_]["bs_hi"],
            "bss": b["ci"][s_]["bss"],
            "bss_lo": b["ci"][s_]["bss_lo"],
            "bss_hi": b["ci"][s_]["bss_hi"],
            "auc": V.roc_auc(ps[s_], y) if 0 < ne < len(y) else np.nan,
            "mean_p": float(ps[s_].mean()),
        }
        for s_ in ps
    ]
    prs = []
    for k, v in b["diff"].items():
        a, r = k.split("-")
        dm = diebold_mariano((ps[a] - y) ** 2, (ps[r] - y) ** 2, d["init_time"].dt.tz_localize(None))
        prs.append(
            {
                "subset": subset,
                "event": event,
                "a": a,
                "b": r,
                "n": len(d),
                "event_days": nd,
                "n_blocks": nb,
                "reportable": rep,
                "d_brier": v["dbs"],
                "d_lo": v["dbs_lo"],
                "d_hi": v["dbs_hi"],
                "p_boot": float(V.bootstrap_pvalue(v["frac_a_better"], N_BOOT)),
                "dm_p": dm["dm_p"],
            }
        )
    return rows, prs


def paired(d: pd.DataFrame, a: str, b_: str, event: str, subset: str) -> dict:
    return score(d, [a], b_, event, subset)[1][0]


def reliability(
    d: pd.DataFrame,
    systems: list[str],
    event: str,
    edges=(0, 0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.8, 1.0001),
):
    rows = []
    for s_ in systems:
        ok = np.isfinite(d[s_].to_numpy(float)) & d[event].notna().to_numpy()
        p, y = d.loc[ok, s_].to_numpy(float), d.loc[ok, event].to_numpy(float)
        b = np.digitize(p, edges) - 1
        for k in range(len(edges) - 1):
            m = b == k
            if m.any():
                rows.append(
                    {
                        "system": s_,
                        "bin_lo": edges[k],
                        "bin_hi": min(edges[k + 1], 1.0),
                        "n": int(m.sum()),
                        "mean_p": float(p[m].mean()),
                        "obs_freq": float(y[m].mean()),
                    }
                )
    return pd.DataFrame(rows)


# ----------------------------------------------------------------------------------------------- ladder
CURVE_FRACS = (0.25, 0.5, 0.75, 1.0)
CURVE_GAIN = 0.002  # Brier gain 75 % -> 100 % above which the curve has "not flattened" (addendum 6.4)


def learning_curve_table(curve: dict, val: pd.DataFrame, n_days: int) -> pd.DataFrame:
    """Validation Brier with 7-day block-bootstrap intervals per level and training fraction, and the paired
    gain from 75 % to 100 % with its interval; ``flattened`` per the declared rule."""
    from awr import verify as V

    y = val["y"].to_numpy(float)
    rows = []
    for lv in sorted({k[0] for k in curve}):
        ps = {f"{f:.2f}": curve[(lv, f)] for f in CURVE_FRACS}
        ok = np.isfinite(y)
        for p in ps.values():
            ok &= np.isfinite(p)
        blocks = V.date_blocks(val.loc[ok, "init_time"], BLOCK_DAYS)
        b = V.bootstrap_brier(
            {k: v[ok] for k, v in ps.items()},
            y[ok],
            blocks,
            n_boot=N_BOOT,
            seed=SEED,
            pairs=[("1.00", "0.75")],
        )
        g = b["diff"]["1.00-0.75"]
        for f in CURVE_FRACS:
            k = f"{f:.2f}"
            rows.append(
                {
                    "level": lv,
                    "train_fraction": f,
                    "train_days": max(1, int(round(f * n_days))),
                    "n_val": int(ok.sum()),
                    "val_brier": b["ci"][k]["bs"],
                    "val_brier_lo": b["ci"][k]["bs_lo"],
                    "val_brier_hi": b["ci"][k]["bs_hi"],
                }
            )
        gain, lo, hi = -g["dbs"], -g["dbs_hi"], -g["dbs_lo"]  # positive = 100 % better than 75 %
        rows.append(
            {
                "level": lv,
                "train_fraction": "gain 75->100",
                "val_brier": gain,
                "val_brier_lo": lo,
                "val_brier_hi": hi,
                "flattened": not (gain > CURVE_GAIN or lo > 0),
            }
        )
    return pd.DataFrame(rows)


# ----------------------------------------------------------------------------------------------- ladder (fit)
LADDER = ("L1_IAGOS", "L1_JOINT", "L2_JOINT", "L3_JOINT", "L4_JOINT")


def ladder(cases: pd.DataFrame, iag: pd.DataFrame, frozen: dict) -> tuple[pd.DataFrame, ...]:
    """Declared secondary levels trained with IAGOS (addendum section 6): L1_IAGOS (IAGOS rows only),
    L1_JOINT / L2_JOINT / L3_JOINT (sondes + IAGOS with a source indicator, step-1 structure and frozen
    grids), L4_JOINT (mean). Hyper-parameters on the validation year, refit on every label before the test
    year, predictions for the Iberia+Canaries test-year segments. Sonde rows are cut at the same dates."""
    from awr import contrails as C
    from awr.postprocess.logistic import Logistic

    cols = C.FEATURE_SETS[frozen["levels"]["L1"]["features"]]
    g = frozen["grids"]
    iag = iag.assign(y=iag[PRIMARY].astype(float), src_iagos=1.0, station="IAGOS")
    son = cases.assign(y=cases["ISSR"].astype(float), src_iagos=0.0)
    mi, ms = split_masks(iag), split_masks(son)
    test = iag[mi["test"] & iag["area"].isin(I.VERIFY_AREAS).to_numpy()].copy()
    val = iag[mi["val"]]
    sub = {"mask": np.ones(len(iag), bool)}  # learning curve: subset of the IAGOS training days

    def iag_rows(part):
        return iag[mi[part] & (sub["mask"] if part == "train" else True)]

    recs = []

    def sondes(mask, pooling):
        s_ = son[mask]
        return s_ if pooling == "all5" else s_[s_["station"] == C.MADRID]

    vbest = {}  # level -> validation predictions at the chosen hyper-parameters

    def best_of(level, cands, fit, pred):
        best = (np.inf, None, None)
        yv = val["y"].to_numpy(float)
        for prm in cands:
            m = fit(prm, "train")
            p = pred(m, val)
            ok = np.isfinite(p) & np.isfinite(yv)
            bs = float(np.mean((p[ok] - yv[ok]) ** 2))
            recs.append(
                {
                    "level": level,
                    **{k: str(v) for k, v in prm.items()},
                    "val_brier": bs,
                    "n_val": int(ok.sum()),
                }
            )
            if bs < best[0] - 1e-12:
                best = (bs, prm, m)
                vbest[level] = p
        return best[1]

    # L1_IAGOS
    def fit_l1i(prm, part):
        return Logistic(l2=prm["l2"]).fit(*_xy(iag_rows(part), cols, "y"))

    prm = best_of("L1_IAGOS", [{"l2": v} for v in g["L1/DL l2"]], fit_l1i, lambda m, d: _pred(m, d, cols))
    test["L1_IAGOS"] = _pred(fit_l1i(prm, "fit_final"), test, cols)
    # joint frames
    jc = cols + ["src_iagos"]

    def joint(part, pooling):
        return pd.concat([sondes(ms[part], pooling), iag_rows(part)], ignore_index=True)

    def fit_l1j(prm, part):
        return Logistic(l2=prm["l2"]).fit(*_xy(joint(part, frozen["levels"]["L1"]["pooling"]), jc, "y"))

    prm = best_of("L1_JOINT", [{"l2": v} for v in g["L1/DL l2"]], fit_l1j, lambda m, d: _pred(m, d, jc))
    test["L1_JOINT"] = _pred(fit_l1j(prm, "fit_final"), test, jc)

    def fit_l2j(prm, part):
        X, y = _xy(joint(part, frozen["levels"]["L2"]["pooling"]), jc, "y")
        return C.fit_hgb(X.to_numpy(float), y, prm["max_iter"], prm["max_depth"])

    def pred_hgb(m, d):
        X = d[jc]
        ok = X.notna().all(axis=1).to_numpy()
        out = np.full(len(d), np.nan)
        out[ok] = m.predict_proba(X[ok].to_numpy(float))[:, 1]
        return out

    cands = [{"max_depth": a, "max_iter": b} for a in g["L2"]["max_depth"] for b in g["L2"]["max_iter"]]
    prm = best_of("L2_JOINT", cands, fit_l2j, pred_hgb)
    test["L2_JOINT"] = pred_hgb(fit_l2j(prm, "fit_final"), test)
    grp = {300: 0, 250: 1, 200: 2}
    fx = g["L3 fixed"]

    def fit_l3j(prm, part, epochs=None):
        X, y = _xy(joint(part, frozen["levels"]["L3"]["pooling"]), jc, "y")
        gg = X.join(joint(part, frozen["levels"]["L3"]["pooling"])[["level_hpa"]])["level_hpa"].map(grp)
        net = C.ClassifierNet(
            hidden=prm["hidden"],
            wd=prm["wd"],
            emb=fx["emb"],
            n_seeds=fx["n_seeds"],
            lr=fx["lr"],
            max_epochs=fx["max_epochs"],
            patience=fx["patience"],
        )
        if epochs is None:
            Xv, yv = _xy(val, jc, "y")
            net.fit(
                X.to_numpy(float),
                gg.to_numpy(),
                y,
                Xv.to_numpy(float),
                val.loc[Xv.index, "level_hpa"].map(grp).to_numpy(),
                yv,
                n_groups=3,
            )
        else:
            net.fit(X.to_numpy(float), gg.to_numpy(), y, epochs=epochs, n_groups=3)
        return net

    def pred_net(m, d):
        X = d[jc]
        ok = X.notna().all(axis=1).to_numpy()
        out = np.full(len(d), np.nan)
        out[ok] = m.predict_proba(X[ok].to_numpy(float), d.loc[ok, "level_hpa"].map(grp).to_numpy())
        return out

    cands = [{"hidden": a, "wd": b} for a in g["L3"]["hidden"] for b in g["L3"]["wd"]]
    nets = {}

    def fit_l3_sel(prm, part):
        nets[str(prm)] = fit_l3j(prm, part)
        return nets[str(prm)]

    prm = best_of("L3_JOINT", cands, fit_l3_sel, pred_net)
    test["L3_JOINT"] = pred_net(fit_l3j(prm, "fit_final", epochs=nets[str(prm)].epochs_), test)
    test["L4_JOINT"] = test[["L1_JOINT", "L2_JOINT", "L3_JOINT"]].mean(axis=1)
    vdf = val.copy()
    for lv_, p_ in vbest.items():
        vdf[lv_] = p_
    vdf["L4_JOINT"] = vdf[["L1_JOINT", "L2_JOINT", "L3_JOINT"]].mean(axis=1)
    # learning curve (addendum section 6.4): validation year only, never the test window
    chosen = {r["level"]: r for r in recs}
    best = {lv: min((r for r in recs if r["level"] == lv), key=lambda r: r["val_brier"]) for lv in chosen}
    days = np.sort(iag.loc[mi["train"], "valid_time"].dt.normalize().unique())
    order = np.random.default_rng(SEED).permutation(len(days))
    vday = iag["valid_time"].dt.normalize().to_numpy()
    curve = {}
    for frac in CURVE_FRACS:
        keep = set(days[order[: max(1, int(round(frac * len(days))))]])
        sub["mask"] = np.isin(vday, list(keep))
        p1 = {k: v for k, v in best["L1_IAGOS"].items() if k == "l2"}
        curve[("L1_IAGOS", frac)] = _pred(fit_l1i({"l2": float(p1["l2"])}, "train"), val, cols)
        curve[("L1_JOINT", frac)] = _pred(fit_l1j({"l2": float(best["L1_JOINT"]["l2"])}, "train"), val, jc)
        p3 = {"hidden": int(best["L3_JOINT"]["hidden"]), "wd": float(best["L3_JOINT"]["wd"])}
        curve[("L3_JOINT", frac)] = pred_net(fit_l3j(p3, "train"), val)
    sub["mask"] = np.ones(len(iag), bool)
    lc = learning_curve_table(curve, val, n_days=len(days))
    return test, pd.DataFrame(recs), lc, vdf


# ---------------------------------------------------------------------------------------- humidity bias


def humidity_tables(seg: pd.DataFrame, hist: pd.DataFrame, obs: pd.DataFrame) -> tuple[pd.DataFrame, ...]:
    """IAGOS vs GEFS (every labelled segment of the verification areas, in the frozen window) and vs the
    step-1 sonde numbers (Madrid, development years, from results/phase6/humidity_bias.csv), plus the
    colocated subset: segments within one cell of Madrid at a sounding's valid time."""
    from awr import contrails as C

    d = seg[seg["in_window"] & seg["obs_rhi_mean"].notna() & seg["rhi_mean"].notna()]
    rows = []
    for L, g in d.groupby("level_hpa"):
        rows.append(
            {
                "source": "IAGOS segments vs GEFS (same cell, valid time)",
                "level_hpa": int(L),
                "n": len(g),
                "iagos_rhi_mean": g["obs_rhi_mean"].mean(),
                "gefs_rhi_mean": g["rhi_mean"].mean(),
                "bias_gefs_minus_obs": (g["rhi_mean"] - g["obs_rhi_mean"]).mean(),
                "bias_median": (g["rhi_mean"] - g["obs_rhi_mean"]).median(),
                "corr": np.corrcoef(g["rhi_mean"], g["obs_rhi_mean"])[0, 1],
                "obs_f_ge100_samples": float(np.average(g["obs_f_ge100"], weights=g["n_good"])),
                "obs_f_ge100_segment_any": g["any_ge100"].mean(),
                "obs_f_ge100_segment_mean": g["mean_ge100"].mean(),
                "gefs_member_f_ge100": g["f_rhi_ge100"].mean(),
                "obs_p99": g["obs_rhi_max"].quantile(0.99),
                "obs_max": g["obs_rhi_max"].max(),
                "gefs_member_max_p99": g["rhi_max"].quantile(0.99),
                "gefs_member_max": g["rhi_max"].max(),
                "obs_t_mean_c": g["obs_t_mean_k"].mean() - 273.15,
            }
        )
    if "era5_rhi" in d:
        for L, g in d[d["era5_rhi"].notna()].groupby("level_hpa"):
            rows.append(
                {
                    "source": "IAGOS segments vs ERA5 analysis (nearest 0.25 deg point, valid time)",
                    "level_hpa": int(L),
                    "n": len(g),
                    "iagos_rhi_mean": g["obs_rhi_mean"].mean(),
                    "era5_rhi_mean": g["era5_rhi"].mean(),
                    "bias_era5_minus_obs": (g["era5_rhi"] - g["obs_rhi_mean"]).mean(),
                    "corr": np.corrcoef(g["era5_rhi"], g["obs_rhi_mean"])[0, 1],
                    "era5_f_ge100": (g["era5_rhi"] >= 1).mean(),
                    "obs_f_ge100_segment_any": g["any_ge100"].mean(),
                    "obs_f_ge100_segment_mean": g["mean_ge100"].mean(),
                    "era5_p99": g["era5_rhi"].quantile(0.99),
                    "era5_max": g["era5_rhi"].max(),
                }
            )
    hb = pd.read_csv(STEP1 / "humidity_bias.csv")
    for r in hb[hb["station"] == C.MADRID].itertuples():
        rows.append(
            {
                "source": "Madrid sonde vs GEFS, 2020-10..2022 (step 1)",
                "level_hpa": int(r.level_hpa),
                "n": r.n,
                "iagos_rhi_mean": np.nan,
                "sonde_rhi_mean": r.sonde_rhi_mean,
                "gefs_rhi_mean": r.gefs_rhi_mean,
                "bias_gefs_minus_obs": r.bias_mean,
                "bias_median": r.bias_median,
                "corr": r.corr,
                "obs_f_ge100_samples": r.sonde_f_ge100_std,
                "obs_f_ge100_segment_any": r.sonde_f_ge100_window,
                "gefs_member_f_ge100": r.gefs_member_f_ge100,
                "obs_p99": r.sonde_p99,
                "obs_max": r.sonde_max,
                "gefs_member_max": r.gefs_member_max,
                "obs_t_mean_c": r.sonde_t_mean_c,
            }
        )
    bias = pd.DataFrame(rows)
    # colocated with the Madrid sonde (3 x 3 cells around 08221, same valid time and level)
    pts = pd.read_csv(JOB / "points.csv")
    mc = pts[pts["point_id"] == C.MADRID].iloc[0]
    near = d[(abs(d["ilat"] - mc["ilat"]) <= 1) & (abs(d["ilon"] - mc["ilon"]) <= 1)]
    o = obs[["valid_time", "level_hpa", "rhi_std", "rhi_max", "ISSR"]].rename(
        columns={"rhi_std": "sonde_rhi_std", "rhi_max": "sonde_rhi_max", "ISSR": "sonde_issr"}
    )
    o["level_hpa"] = o["level_hpa"].astype(int)
    co = near.merge(o, on=["valid_time", "level_hpa"], how="inner")
    col = pd.DataFrame(
        [
            {
                "n_segments": len(co),
                "valid_times": co["valid_time"].nunique(),
                "iagos_rhi_mean": co["obs_rhi_mean"].mean(),
                "sonde_rhi_std_mean": co["sonde_rhi_std"].mean(),
                "bias_sonde_std_minus_iagos": (co["sonde_rhi_std"] - co["obs_rhi_mean"]).mean(),
                "corr": co[["sonde_rhi_std", "obs_rhi_mean"]].corr().iloc[0, 1] if len(co) > 2 else np.nan,
                "iagos_any_ge100": co["any_ge100"].mean(),
                "sonde_issr_window": co["sonde_issr"].mean(),
                "agree_flags": float((co["any_ge100"] == co["sonde_issr"]).mean()) if len(co) else np.nan,
                "gefs_rhi_mean": co["rhi_mean"].mean(),
            }
        ]
    )
    return bias, hist, col


# ================================================================================================= open
DRY = {"on": False}


def stage_open(note: str, dry: bool = False) -> None:
    """Open step 2 (reads IAGOS humidity; needs the frozen addendum). ``dry``: the whole pipeline on seeded
    noise instead of humidity, outputs to the scratch folder, nothing registered (a pre-opening check)."""
    global OUT, IMG, OPENED
    from awr import contrails as C

    s1 = step1_frozen()
    frozen = s1["frozen"]
    if dry:
        DRY["on"] = True
        OUT, IMG = SCRATCH / "dryrun", SCRATCH / "dryrun"
        OPENED = OUT / "opened.json"
        OUT.mkdir(parents=True, exist_ok=True)
        for f in (STEP1 / "iagos").glob("inventory_*.csv"):
            (OUT / f.name).write_bytes(f.read_bytes())
        freeze = {"addendum_sha256": "dry-run", "step1_frozen_sha256": s1["sha256"]}
        OPENED.write_text(json.dumps([{"opened_utc": "dry-run"}]))
    else:
        freeze = check_addendum_freeze()  # addendum, code, inventory tables and parquet, gate file
    # blind part, before any label (review 1, MUST 1-2): gate and the segments whose labels will be read
    inv_all = load_inventory()
    keys = gefs_keys()
    gate = ladder_gate(inv_all, keys)
    if not dry:
        frozen_gate = read_frozen_gate()
        if not frozen_gate.equals(pd.read_csv(io.StringIO(gate.to_csv(index=False)))):
            raise SystemExit("the blind gate differs from the frozen ladder_gate.csv")
        register_opening(freeze, note, gate)
    else:
        gate.to_csv(OUT / "ladder_gate.csv", index=False)
    inv = label_selection(inv_all, keys)
    seg, hist = segment_outcomes(inv)
    feats = gefs_features(seg)
    log.info("GEFS features: %d rows, RSS %.0f MB", len(feats), rss_mb())
    key = ["init_time", "lead_h", "ilat", "ilon", "level_hpa"]
    seg = seg.merge(feats, on=key, how="left", validate="many_to_one")
    seg = seg.drop_duplicates(["flight", "valid_time", "t_start", "level_hpa"])
    seg["issue_year"] = issue_year(seg["init_time"])
    seg["season"] = seg["valid_time"].dt.month.map(SEASON)
    seg["tropo"] = np.where(
        seg["pv_mean"] < 2.0, "troposphere", np.where(seg["pv_mean"] >= 2.0, "stratosphere", "n/a")
    )
    cases, obs = madrid_cases()
    log.info("sonde cases: %d rows, RSS %.0f MB", len(cases), rss_mb())
    years = sorted(set(seg["issue_year"]))
    models, l2tab = frozen_l1(cases, frozen, years)
    rep = reproduce_step1(cases, models)
    seg["L1"] = np.nan
    for Y, (m, _) in models.items():
        r = (seg["issue_year"] == Y).to_numpy()
        seg.loc[r, "L1"] = _pred(m, seg[r], m.columns_)
    leak = leakage_check(seg, models)
    leak.to_csv(OUT / "leakage_check.csv", index=False)
    seg["E0"] = seg["f_rhi_ge100"].astype(float)
    seg = seg[seg["rhi_q50"].notna() | (seg["match"] == "extracted")]  # extra matches need GEFS summaries
    ver = seg[seg["area"].isin(I.VERIFY_AREAS) & (seg["match"] == "extracted") & seg["cell_stored"]].copy()
    ver["C"] = C.climatology_wf(obs, ver.assign(level_hpa=ver["level_hpa"].astype(int)), "ISSR")
    for e in EVENTS2:
        ver[f"C_IAGOS_{e}"] = climatology_iagos(ver[ver["in_window"]], ver, e)
    ver["C_IAGOS"] = ver[f"C_IAGOS_{PRIMARY}"]
    e5f = ERA5_DIR / "era5_rhi_points.parquet"
    if e5f.is_file():  # analysis reference (NOT a forecast): ERA5 RHi >= 1 at the segment's point and time
        e5 = pd.read_parquet(e5f).drop(columns=["month"]).drop_duplicates(["flight", "valid_time", "t_start"])
        e5["level_hpa"] = e5["level_hpa"].astype(int)
        ver["level_hpa"] = ver["level_hpa"].astype(int)
        ver = ver.merge(e5, on=["flight", "valid_time", "t_start", "level_hpa"], how="left")
        ver["ERA5"] = (ver["era5_rhi"] >= 1.0).astype(float).where(ver["era5_rhi"].notna())
        log.info("ERA5 matched for %d of %d segments", int(ver["era5_rhi"].notna().sum()), len(ver))
    pred_dir = OUT if DRY["on"] else SCRATCH  # a dry run never overwrites the saved predictions
    ver.to_parquet(pred_dir / "segments_scored.parquet", index=False)  # outside the repo (IAGOS-derived)
    prim = ver[ver["in_window"]]
    rows, prs = [], []

    def add(r):
        rows.extend(r[0])
        prs.extend(r[1])

    add(score(prim, ["L1", "E0"], "C", PRIMARY, "primary: all years"))
    for e in EVENTS2[1:]:
        add(score(prim, ["L1", "E0"], "C", e, f"event {e}"))
    add(
        score(
            prim, ["L1", "E0", "C"], "C_IAGOS", PRIMARY, "vs IAGOS climatology (years with an earlier year)"
        )
    )
    if "ERA5" in prim:
        add(score(prim, ["L1", "ERA5"], "C", PRIMARY, "ERA5 analysis reference (not a forecast)"))
    for name, sub in (
        *((f"level {L}", prim[prim["level_hpa"] == L]) for L in I.LEVELS),
        *((f"issue year {Y}", prim[prim["issue_year"] == Y]) for Y in years),
        *((f"area {a}", prim[prim["area"] == a]) for a in I.VERIFY_AREAS),
        *((f"lead {h}", prim[prim["lead_h"] == h]) for h in (24, 36)),
        *((t, prim[prim["tropo"] == t]) for t in ("troposphere", "stratosphere")),
        ("all 150-350 hPa (window not required)", ver),
    ):
        add(score(sub, ["L1", "E0"], "C", PRIMARY, name))
    ext = seg[seg["area"].isin(I.VERIFY_AREAS) & (seg["match"] == "any_00_12") & seg["in_window"]].copy()
    if len(ext):  # declared extension (targeted runs, addendum section 7.2), never pooled with the primary
        ext["C"] = C.climatology_wf(obs, ext.assign(level_hpa=ext["level_hpa"].astype(int)), "ISSR")
        add(score(ext, ["L1", "E0"], "C", PRIMARY, "extension: targeted runs"))
    # IAGOS-trained ladder (declared secondary; only if the inventory rule allowed it, addendum section 6)
    lad_tab = None
    have = seg.dropna(subset=C.FEATURE_SETS[frozen["levels"]["L1"]["features"]])
    if gate["passes"].all() or (DRY["on"] and os.environ.get("AWR_DRY_LADDER")):  # dry run: ladder code
        lad = have[have["in_window"]].copy()
        lad["level_hpa"] = lad["level_hpa"].astype(int)
        lad["C"] = C.climatology_wf(obs, lad, "ISSR")  # reference only, never a predictor
        log.info("ladder input: %d IAGOS rows, RSS %.0f MB", len(lad), rss_mb())
        test, lad_tab, lc, vdf = ladder(cases, lad, frozen)
        log.info("ladder fitted, RSS %.0f MB", rss_mb())
        lc.to_csv(OUT / "learning_curve.csv", index=False)
        # validation (the selection set): Brier of every level at its chosen hyper-parameters
        vrows, _ = score(vdf, list(LADDER) + ["L1", "E0"], "C", PRIMARY, f"ladder validation {VAL_YEAR}")
        vsel = pd.DataFrame(vrows)
        best_lv = vsel[vsel["system"].isin(LADDER)].sort_values("brier")["system"].iloc[0]
        vsel["chosen_on_validation"] = vsel["system"] == best_lv
        vsel.to_csv(OUT / "ladder_validation.csv", index=False)
        log.info("ladder: chosen on validation %s", best_lv)
        t = test.copy()
        pool = lad[lad["area"].isin(I.VERIFY_AREAS)]  # walk-forward: labels before the issue year only
        t["C_IAGOS"] = climatology_iagos(pool, t, PRIMARY)
        lv = ["L1_IAGOS", "L1_JOINT", "L2_JOINT", "L3_JOINT", "L4_JOINT", "L1", "E0"]
        add(score(t, lv, "C", PRIMARY, f"ladder test {TEST_YEAR}"))
        add(score(t, lv + ["C"], "C_IAGOS", PRIMARY, f"ladder test {TEST_YEAR} vs IAGOS climatology"))
        for a in lv[:5]:
            prs.append(paired(t, a, "L1", PRIMARY, f"ladder test {TEST_YEAR}: vs frozen L1"))
        for a in ("L2_JOINT", "L3_JOINT", "L4_JOINT", "L1_IAGOS"):
            prs.append(paired(t, a, "L1_JOINT", PRIMARY, f"ladder test {TEST_YEAR}: vs L1_JOINT"))
        reliability(t, lv[:5] + ["L1"], PRIMARY).to_csv(OUT / "ladder_reliability.csv", index=False)
        t.to_parquet(pred_dir / "ladder_predictions.parquet", index=False)  # for --tables-only re-scores
        vdf.to_parquet(pred_dir / "ladder_val_predictions.parquet", index=False)
        lad_tab.to_csv(OUT / "ladder_selection.csv", index=False)
    from awr.postprocess.evaluation import bh_qvalues

    met, pdf = pd.DataFrame(rows), pd.DataFrame(prs)
    sec = ~pdf["subset"].str.startswith("primary")
    pdf["q_bh"] = np.nan
    pdf.loc[sec, "q_bh"] = bh_qvalues(pdf.loc[sec, "p_boot"].to_numpy())
    met.to_csv(OUT / "metrics.csv", index=False)
    pdf.to_csv(OUT / "paired_differences.csv", index=False)
    reliability(prim, ["L1", "E0", "C"], PRIMARY).to_csv(OUT / "reliability.csv", index=False)
    l2tab.to_csv(OUT / "frozen_l1_refits.csv", index=False)
    rep.to_csv(OUT / "frozen_l1_reproduction.csv", index=False)
    bias, hist, col = humidity_tables(ver, hist, obs)
    hist.to_csv(OUT / "humidity_hist.csv", index=False)
    bias.to_csv(OUT / "humidity_bias.csv", index=False)
    col.to_csv(OUT / "colocated_madrid.csv", index=False)
    counts = (
        prim.groupby(["issue_year", "area", "level_hpa"])
        .agg(
            segments=("flight", "size"),
            flights=("flight", "nunique"),
            days=("valid_time", lambda x: x.dt.normalize().nunique()),
            events=(PRIMARY, "sum"),
        )
        .reset_index()
    )
    counts.to_csv(OUT / "segment_counts.csv", index=False)
    summary = {
        "opened_utc": json.loads(OPENED.read_text())[-1]["opened_utc"],
        "step1_frozen_sha256": s1["sha256"],
        "addendum_sha256": freeze["addendum_sha256"],
        "frozen_l1_reproduces_step1": rep.to_dict("records"),
        "n_segments_primary": len(prim),
        "event_days_primary": event_days(prim, PRIMARY),
        "peak_rss_mb": rss_mb(),
    }
    (OUT / "summary.json").write_text(json.dumps(summary, indent=1, default=str))
    log.info("done; peak RSS %.0f MB", rss_mb())


# ======================================================================== after the last opening (review 1)
OPEN3_PRED = SCRATCH / "segments_scored_open3.parquet"  # read-only copy of the opening-3 predictions


def stage_checks() -> None:
    """Checks that read no IAGOS label: Kaggle vs Mac GEFS summaries on the keys both extractions hold,
    station/route-point vs box summaries of the targeted runs, and the scope of the labels each selection
    reads (the opening-3 selection vs the blind selection of :func:`label_selection`)."""
    import pyarrow.parquet as pq

    k = ["init_time", "lead_h", "ilat", "ilon", "level_hpa"]
    stats = ["n_members", "rhi_mean", "rhi_sd", "rhi_min", "rhi_max", "rhi_q50", "rhi_q90", "f_rhi_ge100",
             "t_mean", "t_sd", "q_mean"]

    def read(f):
        d = pq.read_table(f, columns=k + stats).to_pandas()
        d["init_time"] = pd.to_datetime(d["init_time"], utc=True)
        return d.astype({"lead_h": int, "ilat": int, "ilon": int, "level_hpa": int})

    def compare(name, a, b):
        m = a.merge(b, on=k, suffixes=("_a", "_b"))
        out = {"check": name, "keys": len(m), "inits": int(m["init_time"].nunique()) if len(m) else 0}
        for s_ in stats:
            out[f"maxabs_{s_}"] = float((m[f"{s_}_a"] - m[f"{s_}_b"]).abs().max()) if len(m) else np.nan
        out["t_mean_a_K"] = float(m["t_mean_a"].mean()) if len(m) else np.nan  # unit check: kelvin both
        out["t_mean_b_K"] = float(m["t_mean_b"].mean()) if len(m) else np.nan
        return out

    rows, fr, mac = [], [], []
    for f in sorted((DATA_DIR / "upper" / "contrails_iagos_france" / "contrail_box").glob("*.parquet")):
        g = JOB / "contrail_box" / f.name
        if g.is_file():
            a, b = read(f), read(g)
            fr.append(a.merge(b[k], on=k))
            mac.append(b.merge(a[k], on=k))
    rows.append(compare("Kaggle France box vs Mac 3-day box (same run, cell, level)",
                        pd.concat(fr), pd.concat(mac)))
    box = pd.concat(read(f) for f in sorted(
        (DATA_DIR / "upper" / "contrails_iagos_iberia" / "contrail_box").glob("*.parquet")))
    pts = extra_point_summaries()[k + stats].copy()
    pts["init_time"] = pd.to_datetime(pts["init_time"], utc=True)
    pts = pts.astype({"lead_h": int, "ilat": int, "ilon": int, "level_hpa": int})
    rows.append(compare("targeted Iberia: point summaries (members) vs box summaries", pts, box))
    pd.DataFrame(rows).to_csv(OUT / "gefs_source_checks.csv", index=False)
    # scope of the labels read
    inv = pd.read_parquet(SCRATCH / "segments_inventory.parquet")
    lab = inv[inv["labelled"]]
    ext_vt = set(lab.loc[lab["match"] == "extracted", "valid_time"])
    old = pd.concat([  # the opening-3 selection (code that produced the results)
        lab[(lab["match"] == "extracted") & (lab["cell_stored"] | (lab["area"] == "france"))],
        lab[(lab["match"] == "any_00_12") & ~lab["valid_time"].isin(ext_vt)],
    ])
    keys = gefs_keys()
    kk = ["init_time", "lead_h", "ilat", "ilon"]
    old = old.astype({"lead_h": int, "ilat": int, "ilon": int})
    old["has_gefs"] = old.merge(keys.drop_duplicates(kk), on=kk, how="left", indicator=True)[
        "_merge"].eq("both").to_numpy()
    new = label_selection(inv, keys)
    old["issue_year"], new["issue_year"] = issue_year(old["init_time"]), issue_year(new["init_time"])
    # logical selection: the segments whose labels the code selects (opening 3 vs the final code); the
    # opening-3 code read the cruise tables of whole months before applying it (see segment_outcomes)
    a = old.groupby(["area", "issue_year"]).agg(selected_open3=("flight", "size"), selected_open3_with_gefs=(
        "has_gefs", "sum")).reset_index()
    b = new.groupby(["area", "issue_year"]).size().rename("selected_final_code").reset_index()
    scope = a.merge(b, how="outer").fillna(0).astype({"selected_final_code": int})
    scope.to_csv(OUT / "label_selection_scope.csv", index=False)
    # blind: split masks with and without t_end, the gate recomputed, the extracted runs
    sp = []
    for nm, s_ in (("all labelled", lab), ("logical selection", new)):
        a_, b_ = split_masks(s_), split_masks(s_.drop(columns="t_end"))
        sp += [{"set": nm, "part": p_, "rows_nominal_cut": int(b_[p_].sum()),
                "rows_t_end_cut": int(a_[p_].sum()), "rows_changed": int((a_[p_] != b_[p_]).sum())}
               for p_ in a_]
    pd.DataFrame(sp).to_csv(OUT / "split_tend_check.csv", index=False)
    g = ladder_gate(inv, keys)
    same = read_frozen_gate().equals(pd.read_csv(io.StringIO(g.to_csv(index=False))))
    pd.DataFrame([{"extracted_3day_runs": len(extracted_inits()),
                   "gate_file_equals_blind_recomputation": bool(same),
                   "ladder_gate_sha256": sha256(OUT / "ladder_gate.csv"),
                   "inventory_parquet_sha256": sha256(SCRATCH / "segments_inventory.parquet")}]).to_csv(
        OUT / "blind_facts.csv", index=False)
    log.info("checks written")


def register_event(kind: str, note: str, **extra) -> None:
    """Append a non-opening event (re-score from saved predictions, closing) to opened.json."""
    runs = json.loads(OPENED.read_text())
    runs.append({"kind": kind, "utc": pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds"),
                 "code_sha256": code_hashes(), **extra, "note": note})
    OPENED.write_text(json.dumps(runs, indent=1))


# sha256 of the copy of the opening-3 predictions made after that opening (rescore refuses any other file)
OPEN3_PRED_SHA256 = "08f8a054d88d017ff288826bb7e5853a93c82f9a1a6c5e4b5c12b967e362c20d"
MODELS_JSON = OUT / "frozen_l1_models.json"


def stage_coefficients(note: str) -> None:
    """Frozen L1 per issue year from step-1 inputs only (the step-1 freeze, the Madrid sonde cases including
    the step-1 test partition that step 1 itself opened, step 1's predictions.parquet); no IAGOS file. Writes
    the models (mean, scale, weights) and the coverage of the step-1 reproduction by unique key."""
    s1 = step1_frozen()
    cases, _ = madrid_cases()
    models, _ = frozen_l1(cases, s1["frozen"], [2022, 2023, 2024])
    rep = reproduce_step1(cases, models)
    rep.to_csv(OUT / "step1_reproduction_coverage.csv", index=False)
    MODELS_JSON.write_text(json.dumps({str(Y): m.to_dict() for Y, (m, _) in models.items()}, indent=1))
    coef = []
    for Y, (m, l2) in models.items():
        names = ["intercept"] + list(m.columns_)
        means = [np.nan] + list(m.mean_)
        scales = [np.nan] + list(m.scale_)
        coef += [{"issue_year": Y, "l2": l2, "term": n_, "w": float(w), "mean": float(mu), "scale": float(sc)}
                 for n_, w, mu, sc in zip(names, m.w_, means, scales)]
    pd.DataFrame(coef).to_csv(OUT / "frozen_l1_coefficients.csv", index=False)
    register_event(
        "coefficients", note,
        inputs={"results/phase6/frozen_choices.json": s1["sha256"],
                "results/phase6/predictions.parquet": sha256(STEP1 / "predictions.parquet"),
                "Madrid sondes": "step-1 partitions incl. the test partition opened by step 1"},
        outputs=["frozen_l1_models.json", "frozen_l1_coefficients.csv", "step1_reproduction_coverage.csv"],
    )


def stage_rescore(note: str) -> None:
    """--tables-only re-scores after the closing. Inputs per operation (recorded in opened.json):
    1. paired L1 - ERA5: the opening-3 predictions copy (its labels were read by opening 3);
    2. L1 check: the same copy and ``frozen_l1_models.json`` (saved coefficients; no sonde is read);
    3. openings 2 vs 3: ``run2_metrics_printed.csv`` and ``metrics.csv`` (aggregate tables only);
    4. segment statistics: the same copy.
    The copy's sha256 is checked before it is read."""
    if sha256(OPEN3_PRED) != OPEN3_PRED_SHA256:
        raise SystemExit(f"{OPEN3_PRED.name} is not the opening-3 copy")
    from awr.postprocess.logistic import Logistic

    ver = pd.read_parquet(OPEN3_PRED)
    prim = ver[ver["in_window"]]
    rows, prs = score(prim, ["L1"], "ERA5", PRIMARY, "rescore: frozen L1 vs ERA5 analysis (primary set)")
    pd.concat([pd.DataFrame(rows).assign(table="metrics"), pd.DataFrame(prs).assign(table="paired")]).to_csv(
        OUT / "rescore_l1_vs_era5.csv", index=False)
    models = {int(Y): Logistic.from_dict(d) for Y, d in json.loads(MODELS_JSON.read_text()).items()}
    chk = []
    for Y in sorted(set(ver["issue_year"])):
        r = ver[ver["issue_year"] == Y]
        mine = _pred(models[Y], r, models[Y].columns_)
        saved = r["L1"].to_numpy(float)
        chk.append({"issue_year": Y, "n": len(r), "n_saved": int(np.isfinite(saved).sum()),
                    "n_from_coefficients": int(np.isfinite(mine).sum()),
                    "max_abs_diff": float(np.nanmax(np.abs(mine - saved)))})
    pd.DataFrame(chk).to_csv(OUT / "rescore_frozen_l1_check.csv", index=False)
    r2 = pd.read_csv(OUT / "run2_metrics_printed.csv")
    r3 = pd.read_csv(OUT / "metrics.csv")
    k = ["subset", "event", "system", "ref"]
    m = r2.merge(r3, on=k, suffixes=("_2", "_3"), how="left")
    num = [c for c in r2.columns if c not in k + ["reportable"]]
    m["max_abs_diff_4dp"] = np.max([np.abs(m[f"{c}_2"] - m[f"{c}_3"].round(4)) for c in num], axis=0)
    m["identical_at_4dp"] = m["max_abs_diff_4dp"] < 5e-5
    m[k + ["max_abs_diff_4dp", "identical_at_4dp"]].to_csv(OUT / "rescore_openings_compare.csv", index=False)
    st = []
    for name, d in (("primary set", prim), ("all 150-350 hPa", ver)):
        st.append({"set": name, "segments": len(d), "median_length_km": float(d["length_km"].median()),
                   "median_samples": float(d["n"].median()),
                   "mean_rhi_err": float(d["obs_rhi_err_mean"].mean()),
                   "share_issue_2024": float((d["issue_year"] == 2024).mean())})
    pd.DataFrame(st).to_csv(OUT / "segment_stats.csv", index=False)
    pred = {OPEN3_PRED.name: OPEN3_PRED_SHA256}
    register_event("rescore", note, operations=[
        {"name": "paired L1 - ERA5", "inputs": pred, "outputs": ["rescore_l1_vs_era5.csv"]},
        {"name": "L1 from saved coefficients", "inputs": {**pred, MODELS_JSON.name: sha256(MODELS_JSON)},
         "outputs": ["rescore_frozen_l1_check.csv"]},
        {"name": "openings 2 vs 3", "inputs": {f: sha256(OUT / f) for f in ("run2_metrics_printed.csv",
                                                                              "metrics.csv")},
         "outputs": ["rescore_openings_compare.csv"]},
        {"name": "segment statistics", "inputs": pred, "outputs": ["segment_stats.csv"]},
    ])
    log.info("rescore: %s", chk)


def stage_close(note: str) -> None:
    """Close step 2: no further opening. Records the code that produced the published results (last opening)
    and the final, hardened code, which was not re-run on labels."""
    runs = json.loads(OPENED.read_text())
    last = [e for e in runs if "opened_utc" in e][-1]
    register_event("closed", note, results_code_sha256=last["code_sha256"],
                   results_opened_utc=last["opened_utc"], rerun_with_labels=False)


# ============================================================================================ extraction
MIN_PER_INIT_LEAD = 2.9  # minutes per run and lead (phase6-plan.md section 6, serial)
MB_PER_LEAD = 83.2  # MB in transit per lead x 31 members (upper_air_schema.md, v2 pilot)
MB_STORED_PER_INIT = 0.82  # both contrail tables, Iberian box + points (upper_air_schema.md)


def targeted_inits(seg: pd.DataFrame, years=None) -> list[str]:
    s = seg if years is None else seg[np.isin(issue_year(seg["init_time"]), list(years))]
    return sorted({d.strftime("%Y-%m-%d") for d in s["init_time"]})


def stage_spec() -> dict:
    """Targeted-extraction specs from the inventory (no humidity): the France strip (training only, Kaggle,
    written to results/phase6/iagos/extraction_spec_france.json) and the cost of a targeted extraction of the
    Iberia+Canaries matches the 3-day runs miss (extraction_cost_iberia.json)."""
    inv = pd.read_parquet(SCRATCH / "segments_inventory.parquet")
    lab = inv[inv["labelled"] & (inv["match"] == "any_00_12")]
    ext = set(pd.to_datetime(inv.loc[inv["match"] == "extracted", "valid_time"]))
    have_inits = {i.strftime("%Y-%m-%d") for i in extracted_inits()}
    out = {}
    # France: training only (addendum section 7); years of the frozen split's train + validation
    fr = lab[(lab["area"] == "france") & lab["in_window"]]
    fit_years = list(range(2022, TEST_YEAR))
    inits = targeted_inits(fr, fit_years)
    n_cells = int((np.arange(44.0, 52.0001, 0.5).size) * (np.arange(-10.0, 10.0001, 0.5).size))
    spec = {
        "purpose": "GEFS ensemble summaries over the France strip for IAGOS training segments (phase 6 "
        "step 2, "
        "training-only data for L1_IAGOS / L1_JOINT / L2-L4_JOINT; never verified)",
        "schema_version": "2",
        "job": "contrails (same 15 fields: TMP, SPFH, RH at 350/300/250/200/150 hPa)",
        "output_dir": "$AWR_DATA_DIR/upper/contrails_france/ (contrail_box only, one month file per month)",
        "box": {"lat_min": 44.0, "lat_max": 52.0, "lon_min": -10.0, "lon_max": 10.0},
        "grid_cells": n_cells,
        "levels_hpa": [350, 300, 250, 200, 150],
        "levels_why": "targets 300/250/200; 350 and 150 give the up/dn neighbour features of the frozen L1",
        "fields": ["TMP", "SPFH", "RH"],
        "table": "contrail_box (rhi_mean, rhi_sd, rhi_min, rhi_max, rhi_q10..q90, f_rhi_ge090..105, t_mean, "
        "t_sd, q_mean, f_sac/f_pc); the L1 features use rhi_*, f_rhi_ge100, t_mean and the "
        "neighbours' q50/q90",
        "members": 31,
        "init_hour_utc": 0,
        "leads_h": [24, 36],
        "lead_window": "each listed init D covers IAGOS cruise segments within +-1.5 h of D+1 00 UTC "
        "(lead 24) "
        "and D+1 12 UTC (lead 36), the only two leads the frozen L1 structure knows",
        "inits": inits,
        "n_inits": len(inits),
        "already_extracted_for_iberia": sorted(set(inits) & have_inits),
        "years": fit_years,
        "years_not_listed": f"{TEST_YEAR}+ (test year of the frozen split: France is training only)",
        "inits_if_test_year_wanted": targeted_inits(fr, [TEST_YEAR, TEST_YEAR + 1, TEST_YEAR + 2]),
        "selection_rule": "inits D such that a France cruise segment (150-350 hPa, within the 300/250/200 "
        "+-25 hPa windows, >= 50 % good humidity flags; flags only, no humidity values read) lies "
        "within +-1.5 h of "
        "D+1 00 or 12 UTC",
        "expected_volume": {
            "minutes_per_init_serial": 2 * MIN_PER_INIT_LEAD,
            "hours_serial": round(len(inits) * 2 * MIN_PER_INIT_LEAD / 60, 1),
            "gb_in_transit": round(len(inits) * 2 * MB_PER_LEAD / 1e3, 1),
            "mb_stored_approx": round(len(inits) * MB_STORED_PER_INIT * n_cells / 600, 1),
        },
        "extractor_changes": [
            "awr.upper extract: accept --inits FILE (one YYYY-MM-DD per line) instead of --every-days",
            "box override: --box 44,52,-10,10 instead of schema.IBERIAN_BOX; no station/route points",
            "--job-dir contrails_france so months are never mixed with upper/contrails",
        ],
        "made_from": "results/phase6/iagos/inventory_segments.csv (blind inventory)",
    }
    (OUT / "extraction_spec_france.json").write_text(json.dumps(spec, indent=1))
    out["france"] = spec["n_inits"]
    # Iberia + Canaries: matches the 3-day runs miss (cells with stored summaries)
    ib = lab[lab["area"].isin(I.VERIFY_AREAS) & lab["in_window"] & lab["cell_stored"]]
    miss = ib[~ib["valid_time"].isin(ext)]
    inits_ib = sorted(set(targeted_inits(miss)) - have_inits)
    cost = {
        "segments_missed": len(miss),
        "days_missed": int(miss["valid_time"].dt.normalize().nunique()),
        "inits_needed": len(inits_ib),
        "mac_hours_serial": round(len(inits_ib) * 2 * MIN_PER_INIT_LEAD / 60, 1),
        "gb_in_transit": round(len(inits_ib) * 2 * MB_PER_LEAD / 1e3, 1),
        "rule": "run on the Mac only if under 2 h (task brief); otherwise ask before Kaggle",
        "inits": inits_ib,
    }
    (OUT / "extraction_cost_iberia.json").write_text(json.dumps(cost, indent=1))
    out["iberia_inits"] = len(inits_ib)
    print(json.dumps({k: v for k, v in cost.items() if k != "inits"}), "france inits", len(inits))
    return out


# ================================================================================================= ERA5
ERA5_DIR = DATA_DIR / "phase6" / "iagos" / "era5"  # scratch: monthly downloads, deleted after extraction
ERA5_AREA = [44.5, -18.5, 27.5, 4.5]  # N, W, S, E: Iberian box and Canaries corridor
ERA5_LEVELS = (300, 250, 200)


def stage_era5() -> None:
    """ERA5 analysis (T, q at 300/250/200 hPa, 0.25 deg) at the primary valid times, from the Copernicus CDS
    (credentials in ~/.cdsapirc, read only by cdsapi). The analysis reference of step 2: NOT a forecast.
    Keeps only RHi (Murphy and Koop 2005, as for GEFS) at the grid points nearest to the primary segments;
    the downloads are deleted."""
    import cdsapi

    from awr.physics.thermo import rh_ice_from_q

    ERA5_DIR.mkdir(parents=True, exist_ok=True)
    prim = primary_set(pd.read_parquet(SCRATCH / "segments_inventory.parquet"))
    vts = prim["valid_time"].drop_duplicates()
    client = cdsapi.Client(quiet=True)
    out = ERA5_DIR / "era5_rhi_points.parquet"
    done = pd.read_parquet(out) if out.is_file() else pd.DataFrame()
    for ym, g in vts.groupby(vts.dt.strftime("%Y-%m")):
        if len(done) and ym in set(done["month"]):
            continue
        nc = ERA5_DIR / f"{ym}.nc"
        if not nc.is_file():
            req = {
                "product_type": ["reanalysis"],
                "variable": ["temperature", "specific_humidity"],
                "pressure_level": [str(L) for L in ERA5_LEVELS],
                "year": [ym[:4]],
                "month": [ym[5:]],
                "day": sorted({f"{d:02d}" for d in g.dt.day}),
                "time": sorted({f"{h:02d}:00" for h in g.dt.hour}),
                "area": ERA5_AREA,
                "data_format": "netcdf",
                "download_format": "unarchived",
            }
            client.retrieve("reanalysis-era5-pressure-levels", req, str(nc))
        rows = era5_points(nc, prim[prim["valid_time"].dt.strftime("%Y-%m") == ym], rh_ice_from_q)
        done = pd.concat([done, rows.assign(month=ym)], ignore_index=True)
        done.to_parquet(out, index=False)
        nc.unlink()
        log.info("ERA5 %s: %d points", ym, len(rows))


def era5_points(nc: Path, segs: pd.DataFrame, rh_ice_from_q) -> pd.DataFrame:
    import h5py

    with h5py.File(nc, "r") as f:
        tname = "valid_time" if "valid_time" in f else "time"
        t = pd.to_datetime(np.asarray(f[tname][()], "int64"), unit="s", utc=True)
        lev = np.asarray(f["pressure_level"][()], float)
        lat, lon = np.asarray(f["latitude"][()], float), np.asarray(f["longitude"][()], float)
        T, q = f["t"], f["q"]
        rows = []
        for r in segs.itertuples():
            it = int(np.flatnonzero(t == r.valid_time)[0])
            il = int(np.flatnonzero(lev == r.level_hpa)[0])
            ia, io = int(np.abs(lat - r.lat_mid).argmin()), int(np.abs(lon - r.lon_mid).argmin())
            tk, qq = float(T[it, il, ia, io]), float(q[it, il, ia, io])
            rows.append(
                {
                    "flight": r.flight,
                    "valid_time": r.valid_time,
                    "t_start": r.t_start,
                    "level_hpa": r.level_hpa,
                    "era5_t": tk,
                    "era5_rhi": float(rh_ice_from_q(tk, qq, 100.0 * r.level_hpa)),
                }
            )
    return pd.DataFrame(rows)


# ============================================================================================== figures
def check_layout(fig, pad: float = 1.0) -> None:
    """Fail if a visible text lies outside the figure or two texts overlap (titles, labels, ticks,
    annotations and legends), so a clipped or crowded figure is never saved."""
    from matplotlib.text import Text

    fig.canvas.draw()
    r = fig.canvas.get_renderer()
    W, H = fig.bbox.width, fig.bbox.height
    items, seen = [], set()
    drawn, ticklabels = set(), set()  # tick labels of ticks outside the view limits are never drawn
    for ax in fig.axes:
        for axis in (ax.xaxis, ax.yaxis):
            for tk in axis.get_major_ticks() + axis.get_minor_ticks():
                ticklabels.update({id(tk.label1), id(tk.label2)})
            for tk in axis._update_ticks():
                drawn.update({id(tk.label1), id(tk.label2)})
    for t in fig.findobj(lambda a: isinstance(a, Text)):  # Text only (legend TextArea wrappers excluded)
        if id(t) in ticklabels and id(t) not in drawn:
            continue
        if id(t) in seen or not t.get_visible() or not str(t.get_text()).strip():
            continue
        seen.add(id(t))
        bb = t.get_window_extent(r)
        key = (str(t.get_text()), round(bb.x0), round(bb.y0), round(bb.x1), round(bb.y1))
        if bb.width <= 1 or bb.height <= 1 or key in seen:  # empty, or one artist reached twice
            continue
        seen.add(key)
        if bb.x0 < -pad or bb.y0 < -pad or bb.x1 > W + pad or bb.y1 > H + pad:
            raise AssertionError(f"text outside the figure: {t.get_text()!r}")
        items.append((t, bb))
    for leg in [a.get_legend() for a in fig.axes if a.get_legend()] + fig.legends:
        bb = leg.get_window_extent(r)
        if bb.x0 < -pad or bb.y0 < -pad or bb.x1 > W + pad or bb.y1 > H + pad:
            raise AssertionError("legend outside the figure")
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            a, b = items[i][1], items[j][1]
            ov = min(a.x1, b.x1) - max(a.x0, b.x0) > pad and min(a.y1, b.y1) - max(a.y0, b.y0) > pad
            if ov:
                raise AssertionError(f"overlap: {items[i][0].get_text()!r} / {items[j][0].get_text()!r}")


def stage_figures() -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    IMG.mkdir(parents=True, exist_ok=True)
    inv = pd.read_csv(OUT / "inventory_segments.csv")
    # 1. inventory
    fig, ax = plt.subplots(1, 2, figsize=(10, 3.6))
    for k, (m, lab) in enumerate(
        (("extracted", "3-day GEFS runs (existing)"), ("any_00_12", "any 00/12 UTC"))
    ):
        d = inv[(inv["match"] == m) & (inv["region"] == "iberia+canaries")].set_index("year")
        yrs = d.index.to_numpy()
        ax[0].bar(yrs + (k - 0.5) * 0.38, d["segments_primary"], 0.38, label=lab)
        ax[1].bar(yrs + (k - 0.5) * 0.38, d["days_primary"], 0.38, label=lab)
    for a, t in zip(ax, ("Labelled cruise segments", "Days with a segment")):
        a.set_title(t, fontsize=10)
        a.set_xlabel("year")
        a.set_xticks(sorted(set(inv["year"])))
    ax[0].legend(fontsize=8, frameon=False)
    fig.suptitle(
        "IAGOS over Iberia and the Canaries corridor, matched to GEFS valid times (+-1.5 h)", fontsize=10
    )
    fig.tight_layout(pad=1.6, rect=(0, 0, 1, 0.92))
    check_layout(fig)
    fig.savefig(IMG / "phase6_iagos_inventory.png", dpi=130)
    plt.close(fig)
    met_f = OUT / "metrics.csv"
    if not met_f.is_file():
        return
    met = pd.read_csv(met_f)
    rel = pd.read_csv(OUT / "reliability.csv")
    # 2. headline: reliability + BSS by subset
    fig, ax = plt.subplots(1, 2, figsize=(11, 4.4), gridspec_kw={"width_ratios": [1, 1.35]})
    ax[0].plot([0, 1], [0, 1], color="0.6", lw=0.8)
    for s_, c, lab in (
        ("L1", "C0", "frozen L1"),
        ("E0", "C3", "raw GEFS (E0)"),
        ("C", "C2", "sonde climatology C"),
    ):
        d = rel[(rel["system"] == s_) & (rel["n"] >= 10)]
        ax[0].plot(d["mean_p"], d["obs_freq"], "o-", color=c, ms=4, label=lab)
    ax[0].set_xlim(0, 1)
    ax[0].set_ylim(0, 1)
    ax[0].set_xlabel("forecast probability")
    ax[0].set_ylabel("observed frequency (IAGOS)")
    ax[0].set_title("Reliability on IAGOS segments", fontsize=10)
    ax[0].legend(fontsize=8, frameon=False, loc="upper left")
    m = met[(met["system"] == "L1") & (met["ref"] == "C") & (met["event"] == PRIMARY)]
    m = m[~m["subset"].str.startswith("ladder")]
    yy = np.arange(len(m))[::-1]
    ax[1].errorbar(
        m["bss"], yy, xerr=[m["bss"] - m["bss_lo"], m["bss_hi"] - m["bss"]], fmt="o", color="C0", ms=4
    )
    ax[1].axvline(0, color="0.5", lw=0.8)
    lbl = [
        f"{s} (n={n}, ev.days={e})" + ("" if r else " n/r")
        for s, n, e, r in zip(m["subset"], m["n"], m["event_days"], m["reportable"])
    ]
    ax[1].set_yticks(yy)
    ax[1].set_yticklabels(lbl, fontsize=7)
    ax[1].set_xlabel("BSS of the frozen L1 vs sonde climatology C (95 % interval)")
    ax[1].set_title("Skill by subset", fontsize=10)
    fig.tight_layout(pad=1.6)
    check_layout(fig)
    fig.savefig(IMG / "phase6_iagos_headline.png", dpi=130)
    plt.close(fig)
    # 3. humidity distributions: IAGOS samples vs Madrid sonde vs GEFS members (step 1, Madrid dev years)
    h2 = pd.read_csv(OUT / "humidity_hist.csv")
    h1 = pd.read_csv(STEP1 / "humidity_hist.csv")
    fig, ax = plt.subplots(1, 3, figsize=(12, 3.6), sharey=True)
    for a, L in zip(ax, I.LEVELS):
        x2, x1 = h2[h2["level_hpa"] == L], h1[h1["level_hpa"] == L]
        for col, d, c, lab in (
            ("iagos_samples", x2, "C0", "IAGOS 4-s samples"),
            ("sonde_std", x1, "C2", "Madrid sonde (std level)"),
            ("gefs_members", x1, "C3", "GEFS members at Madrid"),
        ):
            v = d[col].to_numpy(float)
            if v.sum() > 0:
                a.step(d["bin_lo"], v / v.sum(), where="post", color=c, label=lab)
        a.axvline(1.0, color="0.4", lw=0.8, ls="--")
        a.set_yscale("log")
        a.set_title(f"{L} hPa", fontsize=10)
        a.set_xlabel("RHi")
    ax[0].set_ylabel("fraction per 0.05 bin")
    ax[0].legend(fontsize=7, frameon=False, loc="lower left")
    fig.tight_layout(pad=1.6)
    check_layout(fig)
    fig.savefig(IMG / "phase6_iagos_humidity.png", dpi=130)
    plt.close(fig)


# ================================================================================================= main
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument(
        "stage",
        choices=[
            "compact",
            "profile-winds",
            "era5",
            "inventory",
            "spec",
            "gate",
            "checks",
            "coefficients",
            "rescore",
            "close",
            "freeze",
            "dry-run",
            "open",
            "figures",
        ],
    )
    ap.add_argument("--raw", type=Path, nargs="*", default=None, help="IAGOS order folders (default: all)")
    ap.add_argument("--note", default="")
    ap.add_argument("--jobs", type=int, default=2)
    ap.add_argument("--after-opening", default="", help="freeze: reason for a code-only re-freeze")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if args.stage == "compact":
        stage_compact(args.raw or sorted(p for p in RAW.iterdir() if p.is_dir()), min(args.jobs, 2))
    elif args.stage == "profile-winds":
        stage_profile_winds(args.raw or sorted(p for p in RAW.iterdir() if p.is_dir()), min(args.jobs, 2))
    elif args.stage == "era5":
        stage_era5()
    elif args.stage == "inventory":
        stage_inventory()
    elif args.stage == "spec":
        stage_spec()
    elif args.stage == "gate":
        stage_gate()
    elif args.stage == "checks":
        stage_checks()
    elif args.stage == "coefficients":
        stage_coefficients(args.note)
    elif args.stage == "rescore":
        stage_rescore(args.note)
    elif args.stage == "close":
        stage_close(args.note)
    elif args.stage == "freeze":
        stage_freeze(args.note, args.after_opening)
    elif args.stage in ("open", "dry-run"):
        stage_open(args.note, dry=args.stage == "dry-run")
        stage_figures()
    else:
        stage_figures()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

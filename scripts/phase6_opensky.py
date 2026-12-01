"""Phase 6, step 3 (v0.6.2): MODELLED exposure of air traffic over the Iberian box to forecast ISSR.

    ~/.venvs/awr/bin/python scripts/phase6_opensky.py forecast   # frozen step-1 L1 on the stored GEFS box, no traffic
    ~/.venvs/awr/bin/python scripts/phase6_opensky.py select     # the hour-selection rule, forecasts only
    ~/.venvs/awr/bin/python scripts/phase6_opensky.py pdist      # aggregate distribution of the forecast P
    ~/.venvs/awr/bin/python scripts/phase6_opensky.py freeze     # pins addendum, code and hours (sha256)
    ~/.venvs/awr/bin/python scripts/phase6_opensky.py query      # one Trino query per hour, in series (needs freeze)
    ~/.venvs/awr/bin/python scripts/phase6_opensky.py analyse    # crosses the aggregated traffic with P(ISSR)
    ~/.venvs/awr/bin/python scripts/phase6_opensky.py figures    # figures from results/phase6/opensky only

Protocol: docs/phase6_opensky_addendum.md. Descriptive: no success criterion, no number is a verification.
Every table and figure carries the label "modelled exposure, not observed contrails". Raw OpenSky rows never
enter the repository: the per-hour aggregates stay in $AWR_DATA_DIR/phase6/opensky/. OpenSky credentials are
never read here (pyopensky reads its own configuration); nothing secret is logged.
"""

from __future__ import annotations

import os

os.environ.setdefault("OMP_NUM_THREADS", "2")

import argparse  # noqa: E402
import hashlib  # noqa: E402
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
sys.path.insert(0, str(REPO / "scripts"))

from awr import contrails as C  # noqa: E402
from awr.config import DATA_DIR  # noqa: E402
from awr.sources import opensky as O  # noqa: E402

OUT = REPO / "results" / "phase6" / "opensky"
STEP1 = REPO / "results" / "phase6"
IMG = REPO / "docs" / "img"
ADDENDUM = REPO / "docs" / "phase6_opensky_addendum.md"
JOB = DATA_DIR / "upper" / "contrails"
SCRATCH = DATA_DIR / "phase6" / "opensky"
FREEZE = OUT / "addendum_freeze.json"
CODE = ("awr/sources/opensky.py", "scripts/phase6_opensky.py")
TEST_YEARS = (2023, 2024, 2025, 2026)
LEAD = 36  # 12 UTC valid time of the 00 UTC run
log = logging.getLogger("phase6_opensky")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def rss_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6


def issue_year(init) -> np.ndarray:
    return (pd.to_datetime(pd.Series(init), utc=True) + pd.Timedelta(hours=C.ISSUE_LAG_H)).dt.year.to_numpy()


# ================================================================================================ forecast
def frozen_models() -> tuple[dict, dict]:
    """The step-1 L1 of each test year (the model step 1 itself used for that issue year), rebuilt with the
    step-1 code and checked to reproduce step 1's own Madrid forecasts exactly. Returns ({year: (model,
    l2)}, {'sha256': step-1 freeze hash, 'check': table})."""
    import phase6_iagos as PI

    fz = PI.step1_frozen()  # asserts the hash is the one under which step 1 opened its test
    cases, _ = PI.madrid_cases()
    models, refits = PI.frozen_l1(cases, fz["frozen"], TEST_YEARS)
    check = PI.reproduce_step1(cases, models)  # raises unless identical (max abs diff < 1e-6)
    refits.to_csv(OUT / "frozen_l1_refits.csv", index=False)
    check.to_csv(OUT / "frozen_l1_reproduction.csv", index=False)
    return models, {"sha256": fz["sha256"], "check": check}


def box_rows(lead: int = LEAD) -> pd.DataFrame:
    """contrail_box rows of the test period at ``lead`` with the columns L1 needs (all five stored levels:
    the neighbour features of 300/200 hPa read 350 and 150 hPa)."""
    import pyarrow.parquet as pq

    cols = ["init_time", "lead_h", "valid_time", "ilat", "ilon", "grid_lat", "grid_lon", "level_hpa", "n_members",
            "rhi_mean", "rhi_sd", "rhi_q10", "rhi_q25", "rhi_q50", "rhi_q75", "rhi_q90", "f_rhi_ge100", "t_mean"]  # fmt: skip
    parts = []
    for f in sorted((JOB / "contrail_box").glob("*.parquet")):
        if pd.Timestamp(f.stem + "-01", tz="UTC") < pd.Timestamp("2022-12-01", tz="UTC"):
            continue
        parts.append(pq.read_table(f, columns=cols, filters=[("lead_h", "=", lead)]).to_pandas())
    d = pd.concat(parts, ignore_index=True)
    d["init_time"] = pd.to_datetime(d["init_time"], utc=True)
    return d[issue_year(d["init_time"]) >= TEST_YEARS[0]].reset_index(drop=True)


def stage_forecast() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    SCRATCH.mkdir(parents=True, exist_ok=True)
    models, meta = frozen_models()
    box = box_rows()
    mf = C.model_frame(box)
    mf["valid_time"] = pd.to_datetime(mf["valid_time"], utc=True)
    iy = issue_year(mf["init_time"])
    p = np.full(len(mf), np.nan)
    for Y, (m, _) in models.items():
        r = iy == Y
        X = mf.loc[r, m.columns_]
        ok = X.notna().all(axis=1).to_numpy()
        pr = np.full(int(r.sum()), np.nan)
        if ok.any():
            pr[ok] = m.predict_proba(X[ok])
        p[r] = pr
    mf["p"] = p
    keep = ["init_time", "valid_time", "ilat", "ilon", "level_hpa", "n_members", "p"]
    pg = mf[keep].copy()
    pg.to_parquet(SCRATCH / "pissr_box_lead36.parquet", index=False)
    # one check against step 1's own forecasts at the Madrid cell: same model, same rows
    pr1 = pd.read_parquet(STEP1 / "predictions.parquet")
    pr1 = pr1[(pr1["event"] == "ISSR") & (pr1["station"] == C.MADRID) & (pr1["lead_h"] == LEAD)]
    pr1 = pr1.assign(init_time=pd.to_datetime(pr1["init_time"], utc=True))
    mad = mf.merge(pr1[["init_time", "level_hpa", "L1"]], on=["init_time", "level_hpa"])
    mad = mad[np.isfinite(mad["L1"]) & np.isfinite(mad["p"])]
    # the Madrid cell is the one whose rows have the same L1: take the cell with minimal difference
    best = mad.assign(d=(mad["p"] - mad["L1"]).abs()).groupby(["ilat", "ilon"])["d"].max().sort_values()
    chk = pd.DataFrame({"madrid_cell_ilat": [int(best.index[0][0])], "madrid_cell_ilon": [int(best.index[0][1])],
                        "rows_compared": [int(len(mad[(mad.ilat == best.index[0][0]) & (mad.ilon == best.index[0][1])]))],
                        "max_abs_diff_vs_step1_L1": [float(best.iloc[0])],
                        "step1_frozen_sha256": [meta["sha256"]]})  # fmt: skip
    chk.to_csv(OUT / "box_vs_step1_check.csv", index=False)
    print(chk.to_string(index=False))
    if float(best.iloc[0]) > 1e-6:
        raise SystemExit("box forecasts at the Madrid cell differ from step 1's L1")
    print(f"forecast rows {len(pg)}, peak RSS {rss_mb():.0f} MB")


def load_pgrid() -> pd.DataFrame:
    d = pd.read_parquet(SCRATCH / "pissr_box_lead36.parquet")
    d["valid_time"] = pd.to_datetime(d["valid_time"], utc=True)
    d["init_time"] = pd.to_datetime(d["init_time"], utc=True)
    return d


# ================================================================================================= select
def availability(pg: pd.DataFrame) -> pd.DataFrame:
    """Per valid time: forecast availability by issue time (init + 6 h) and completeness of the box."""
    full = pg["ilat"].nunique() * pg["ilon"].nunique() * len(O.LEVELS)
    g = pg[pg["level_hpa"].isin(O.LEVELS)].groupby(["init_time", "valid_time"])
    a = g.agg(cells_levels=("p", "size"), finite=("p", lambda x: int(x.notna().sum()))).reset_index()
    a["issue_time"] = a["init_time"] + pd.Timedelta(hours=C.ISSUE_LAG_H)
    a["lead_from_issue_h"] = (a["valid_time"] - a["issue_time"]).dt.total_seconds() / 3600
    a["complete"] = a["finite"] == full
    a["issue_year"] = issue_year(a["init_time"])
    return a


def stage_select() -> None:
    pg = load_pgrid()
    av = availability(pg)
    areas = pg[pg["level_hpa"] == 250].groupby("init_time").apply(O.forecast_area, include_groups=False)
    av["area"] = av["init_time"].map(areas)
    av.to_csv(OUT / "forecast_availability.csv", index=False)
    cand = av[av["complete"] & (av["lead_from_issue_h"] > 0) & av["issue_year"].isin(TEST_YEARS)]
    print(f"candidates {len(cand)} of {len(av)} test valid times")
    sel = O.select_hours(cand[["valid_time", "area"]])
    sel = sel.merge(av[["valid_time", "init_time", "issue_time", "lead_from_issue_h"]], on="valid_time")
    sel.to_csv(OUT / "selected_hours.csv", index=False)
    print(sel.groupby(["season", "tercile", "role"]).size().unstack(fill_value=0))
    print(
        f"selected hours {int((sel['role'] == 'selected').sum())}, spare {int((sel['role'] == 'spare').sum())}"
    )


def stage_pdist() -> None:
    """Aggregate distribution of the forecast P(ISSR) over every cell, level and test valid time of the box
    (forecasts only): the table the docs quote for the class edges and the ceiling of L1."""
    pg = load_pgrid()
    rows = []
    for lv, g in [("all", pg), *[(int(k), v) for k, v in pg.groupby("level_hpa")]]:
        p = g["p"].dropna().to_numpy()
        c = O.p_class(p)
        row = {"level_hpa": lv, "n": len(p), "mean": p.mean(), "min": p.min(), "max": p.max()}
        row.update({f"q{q:02d}": float(np.quantile(p, q / 100)) for q in (10, 25, 50, 75, 90, 99)})
        row.update({f"share_{lab}": float((c == i).mean()) for i, lab in enumerate(O.CLASS_LABELS)})
        row["share_>=0.75"] = float((p >= 0.75).mean())
        rows.append(row)
    pd.DataFrame(rows).to_csv(OUT / "forecast_p_distribution.csv", index=False)
    print(pd.DataFrame(rows).round(4).to_string())


# ================================================================================================= freeze
NON_CODE_KEYS = (
    "addendum_sha256",
    "step1_frozen_sha256",
    "selected_hours_sha256",
    "forecast_availability_sha256",
    "pissr_parquet_sha256",
)


def code_hashes() -> dict:
    return {f: sha256(REPO / f) for f in CODE}


def freeze_payload() -> dict:
    return {
        "addendum_sha256": sha256(ADDENDUM),
        "step1_frozen_sha256": sha256(STEP1 / "frozen_choices.json"),
        "code_sha256": code_hashes(),
        "selected_hours_sha256": sha256(OUT / "selected_hours.csv"),
        "forecast_availability_sha256": sha256(OUT / "forecast_availability.csv"),
        "pissr_parquet_sha256": sha256(SCRATCH / "pissr_box_lead36.parquet"),
    }


def stage_freeze(note: str, after_opening: str = "") -> None:
    opened = json.loads((STEP1 / "test_opened.json").read_text())
    if sha256(STEP1 / "frozen_choices.json") != opened[-1]["frozen_sha256"]:
        raise SystemExit("step-1 freeze is not the opened one")
    new = freeze_payload()
    new["frozen_utc"] = pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds")
    new["note"] = note
    if FREEZE.is_file():
        old = json.loads(FREEZE.read_text())
        if not after_opening.strip():
            raise SystemExit("a re-freeze needs --after-opening with the reason (code only)")
        new["previous_freeze"] = old
        new["refreeze_after_opening"] = after_opening
        changed = [k for k in NON_CODE_KEYS if k in old and old[k] != new[k]]
        if changed:
            raise SystemExit(
                f"{changed} changed after the first freeze: not allowed (only the code may change)"
            )
    FREEZE.write_text(json.dumps(new, indent=1))
    print(json.dumps(new, indent=1)[:600])


def check_freeze(code_too: bool = True) -> dict:
    if not FREEZE.is_file():
        raise SystemExit("no freeze: run `freeze` first")
    fz = json.loads(FREEZE.read_text())
    now = freeze_payload()
    for k in (
        "addendum_sha256",
        "step1_frozen_sha256",
        "selected_hours_sha256",
        "forecast_availability_sha256",
        "pissr_parquet_sha256",
    ):
        if k in fz and fz[k] != now[k]:
            raise SystemExit(f"{k} changed since the freeze")
    if code_too and fz["code_sha256"] != now["code_sha256"]:
        raise SystemExit(
            "code changed since the freeze: `freeze --after-opening ...` with a reason (code only)"
        )
    return fz


# ================================================================================================== query
QLOG = OUT / "query_log.csv"


def hour_file(hour) -> Path:
    return SCRATCH / f"traffic_{pd.Timestamp(hour):%Y%m%dT%H}.parquet"


def stage_query(max_minutes: float = 30.0, limit: int | None = None) -> None:
    """One query per hour, strictly in series (never two at once). The first query is the test: its time is
    measured and, if it exceeds ``max_minutes``, the run stops. A hour with fewer than ``O.MIN_POINTS``
    aircraft-minute points is not valid (receiver outage) and the next spare of its cell is used."""
    check_freeze()
    sel = pd.read_csv(OUT / "selected_hours.csv", parse_dates=["valid_time"])
    sel["valid_time"] = pd.to_datetime(sel["valid_time"], utc=True)
    log_rows = pd.read_csv(QLOG).to_dict("records") if QLOG.is_file() else []
    status = {
        pd.Timestamp(r["valid_time"]): r["status"] for r in log_rows
    }  # an errored hour counts as tried: the next spare is used
    from pyopensky.trino import Trino  # credentials are read by pyopensky itself, never here

    trino = Trino()
    kinds = O.column_kinds(trino.query("DESCRIBE state_vectors_data4", cached=False))  # metadata, no scan
    done = 0
    while limit is None or done < limit:
        hour = next_hour(sel, status)
        if hour is None:
            print("every cell has its valid hours (or no spare is left)")
            break
        t0 = time.monotonic()
        try:
            df, info = O.run_query(hour, trino, kinds)
        except Exception as e:  # noqa: BLE001 - only the class and a fixed message are ever logged
            msg = f"query failed ({type(e).__name__}); details withheld"  # never the exception text: it may hold a URL or token
            log_rows.append({"valid_time": hour, "status": "error", "seconds": round(time.monotonic() - t0, 1),
                             "rows": 0, "points_cruise": 0, "note": msg})  # fmt: skip
            pd.DataFrame(log_rows).to_csv(QLOG, index=False)
            print(f"{hour}: ERROR {msg}")
            raise SystemExit(
                "stopping on the first error (no retries in a loop); the hour is replaced by the next spare on resume"
            ) from None
        pts = O.cruise_points(df)
        ok = len(pts) >= O.MIN_POINTS
        if ok:
            df.to_parquet(hour_file(hour), index=False)
        status[hour] = "valid" if ok else "invalid"
        log_rows.append({"valid_time": hour, "status": status[hour], "seconds": info["seconds"], "rows": info["rows"],
                         "points_cruise": int(len(pts)), "note": json.dumps(info["kinds"])})  # fmt: skip
        pd.DataFrame(log_rows).to_csv(QLOG, index=False)
        print(f"{hour:%Y-%m-%d %H}: {info['seconds']:.0f} s, {info['rows']} rows, {len(pts)} cruise points, "
              f"{status[hour]}", flush=True)  # fmt: skip
        done += 1
        if info["seconds"] > max_minutes * 60:
            raise SystemExit(f"query took more than {max_minutes} min: reduce the hours (protocol)")


def next_hour(sel: pd.DataFrame, status: dict):
    """The next hour to query, or None: in each season x tercile cell the hours are used in their frozen
    order until 3 are valid; an invalid (outage) or errored hour is replaced by the next spare."""
    best = None
    for _, g in sel.groupby(["season", "tercile"]):
        g = g.sort_values("order")
        n_valid = sum(status.get(r) == "valid" for r in g["valid_time"])
        if n_valid >= 3:
            continue
        for r in g["valid_time"]:
            if r not in status:
                best = r if best is None or r < best else best
                break
    return best


# ================================================================================================ analyse
def valid_hours() -> list[pd.Timestamp]:
    lg = pd.read_csv(QLOG, parse_dates=["valid_time"])
    return sorted(pd.to_datetime(lg.loc[lg["status"] == "valid", "valid_time"], utc=True))


def stage_analyse() -> None:
    check_freeze(code_too=False)
    pg = load_pgrid()
    sel = pd.read_csv(OUT / "selected_hours.csv", parse_dates=["valid_time"])
    sel["valid_time"] = pd.to_datetime(sel["valid_time"], utc=True)
    hours = valid_hours()
    per_hour, tabs = [], {"km": [], "avoid": [], "expected": []}
    for h in hours:
        df = pd.read_parquet(hour_file(h))
        pts = O.cruise_points(df)
        g = pg[pg["valid_time"] == h][["ilat", "ilon", "level_hpa", "p"]]
        pts = O.attach_forecast(pts, g)
        pts["hour"] = h
        t = O.exposure_tables(pts)
        for k in tabs:
            tabs[k].append(t[k])
        per_hour.append({"valid_time": h, "points_cruise": len(pts), "km_total": pts["km"].sum(),
                         "km_no_forecast": pts.loc[pts["p_own"].isna(), "km"].sum()})  # fmt: skip
        pts[["lat", "lon", "level_hpa", "km", "p_own", "p_up", "p_dn", "class"]].to_parquet(
            SCRATCH / f"crossed_{h:%Y%m%dT%H}.parquet", index=False
        )
    tab = {k: pd.concat(v, ignore_index=True) for k, v in tabs.items()}
    meta = sel.drop_duplicates("valid_time").set_index("valid_time")[["season", "tercile", "area", "role"]]
    ph = pd.DataFrame(per_hour).merge(meta, left_on="valid_time", right_index=True, how="left")
    ph.to_csv(OUT / "hours_summary.csv", index=False)
    km = tab["km"].copy()
    km["class_label"] = km["class"].map(dict(enumerate(O.CLASS_LABELS)) | {-1: "no forecast"})
    km.to_csv(OUT / "km_by_hour_level_class.csv", index=False)
    pooled = km.groupby(["level_hpa", "class", "class_label"], as_index=False)[["km", "points"]].sum()
    pooled["share_of_level_km"] = pooled["km"] / pooled.groupby("level_hpa")["km"].transform("sum")
    pooled.to_csv(OUT / "km_by_level_class.csv", index=False)
    avoid = tab["avoid"]
    avoid.to_csv(OUT / "avoidable_by_hour_level.csv", index=False)
    pa = (
        avoid.groupby(["level_hpa", "threshold"], as_index=False)
        .sum(numeric_only=True)
        .drop(columns=["hour"], errors="ignore")
    )
    tot = (
        avoid.groupby("threshold", as_index=False)
        .sum(numeric_only=True)
        .drop(columns=["hour", "level_hpa"], errors="ignore")
    )
    tot.insert(0, "level_hpa", "all")
    avo = pd.concat([pa.astype({"level_hpa": object}), tot], ignore_index=True)
    avo["share_avoidable_of_high"] = avo["km_avoidable"] / avo["km_high"]
    km_lv = km.groupby("level_hpa")["km"].sum()
    avo["km_level"] = avo["level_hpa"].map(km_lv).fillna(km["km"].sum())
    avo["share_high_of_level"] = avo["km_high"] / avo["km_level"]
    avo.to_csv(OUT / "avoidable_km.csv", index=False)
    ex = tab["expected"]
    ex.to_csv(OUT / "expected_by_hour_level.csv", index=False)
    exl = (
        ex.groupby("level_hpa", as_index=False).sum(numeric_only=True).drop(columns=["hour"], errors="ignore")
    )
    exl["mean_p_own"] = exl["km_x_p_own"] / exl["km"]
    exl["mean_p_best_adjacent_or_own"] = exl["km_x_p_best"] / exl["km"]
    exl.to_csv(OUT / "expected_by_level.csv", index=False)
    # by season x tercile and the spread over hours (the hour is the sampling unit)
    rows = []
    for thr in (O.THR_MAIN,):
        tt = km.groupby("hour")["km"].sum()  # every valid hour, including those with no km at P >= thr
        a = (
            avoid[avoid["threshold"] == thr]
            .groupby("hour")[["km_high", "km_avoidable"]]
            .sum()
            .reindex(tt.index, fill_value=0.0)
        )
        e, lo, hi = O.bootstrap_ratio(a["km_avoidable"], a["km_high"])
        rows.append({"what": f"avoidable / high-P km, thr {thr}", "estimate": e, "boot_low": lo, "boot_high": hi,
                     "hours": len(a)})  # fmt: skip
        e, lo, hi = O.bootstrap_ratio(a["km_high"], tt)
        rows.append({"what": f"km at P>=thr / all km, thr {thr}", "estimate": e, "boot_low": lo, "boot_high": hi,
                     "hours": len(a)})  # fmt: skip
    pd.DataFrame(rows).to_csv(OUT / "hour_bootstrap.csv", index=False)
    a5 = avoid[avoid["threshold"] == O.THR_MAIN].groupby("hour")[["km_high", "km_avoidable"]].sum()
    st = ph.set_index("valid_time").join(a5)
    bst = st.groupby(["season", "tercile"]).agg(hours=("km_total", "size"), km_total=("km_total", "sum"),
                                                km_high=("km_high", "sum"), km_avoidable=("km_avoidable", "sum"),
                                                mean_forecast_area=("area", "mean")).reset_index()  # fmt: skip
    bst["share_high_of_km"] = bst["km_high"] / bst["km_total"]
    bst["share_avoidable_of_high"] = bst["km_avoidable"] / bst["km_high"]
    bst.to_csv(OUT / "by_season_tercile.csv", index=False)
    summ = {
        "label": O.LABEL,
        "hours_valid": len(hours),
        "km_total": float(ph["km_total"].sum()),
        "km_no_forecast": float(ph["km_no_forecast"].sum()),
        "attribution": O.ATTRIBUTION,
        "freeze": json.loads(FREEZE.read_text())["frozen_utc"],
    }
    (OUT / "summary.json").write_text(json.dumps(summ, indent=1))
    print(json.dumps(summ, indent=1))
    print(pooled.to_string())
    print(avo.to_string())


# ================================================================================================ figures
def stage_figures() -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import LogNorm

    pooled = pd.read_csv(OUT / "km_by_level_class.csv")
    avo = pd.read_csv(OUT / "avoidable_km.csv")
    hs = pd.read_csv(OUT / "hours_summary.csv", parse_dates=["valid_time"])
    lab = O.LABEL
    cols = ["#d9e8f5", "#9ecae1", "#6baed6", "#e6550d", "#bdbdbd"]
    # 1: km by level and class
    fig, ax = plt.subplots(1, 2, figsize=(10, 4.2), constrained_layout=True)
    names = [*O.CLASS_LABELS, "no forecast"]
    levels = [300, 250, 200]
    fl = {300: "FL300", 250: "FL340", 200: "FL390"}
    bottom = np.zeros(len(levels))
    for c in [0, 1, 2, 3, -1]:
        v = np.array([pooled[(pooled.level_hpa == lv) & (pooled["class"] == c)]["share_of_level_km"].sum()
                      for lv in levels])  # fmt: skip
        ax[0].bar([f"{lv} hPa\n~{fl[lv]}" for lv in levels], v * 100, bottom=bottom * 100,
                  color=cols[c if c >= 0 else 4], label=names[c if c >= 0 else 4])  # fmt: skip
        bottom += v
    ax[0].set_ylabel("share of km flown at the level (%)")
    ax[0].set_title("Distance flown by class of forecast P(ISSR)")
    ax[0].legend(title="P(ISSR)", fontsize=8, frameon=False)
    tot = avo[(avo.level_hpa.astype(str) == "all")].set_index("threshold")
    thr = list(tot.index)
    x = np.arange(len(thr))
    ax[1].bar(x - 0.2, tot["km_high"] / 1e3, 0.4, color="#e6550d", label="flown at P >= threshold")
    ax[1].bar(
        x + 0.2,
        tot["km_avoidable"] / 1e3,
        0.4,
        color="#6baed6",
        label="of which below threshold one level away",
    )
    ax[1].set_xticks(x, [f">= {t:.2f}" for t in thr])
    ax[1].set_ylabel("thousand km, all hours")
    ax[1].set_title("Kilometres a level change would take out")
    ax[1].legend(fontsize=8, frameon=False)
    fig.suptitle(f"{lab}  |  {len(hs)} hours at 12 UTC, Iberian box", fontsize=10, color="#a63603")
    fig.get_layout_engine().set(rect=(0, 0.04, 1, 0.96))
    fig.text(0.01, 0.008, O.ATTRIBUTION, fontsize=6.5, color="#555")
    fig.savefig(IMG / "phase6_opensky_exposure.png", dpi=150)
    plt.close(fig)
    # 2: per-hour share at P >= 0.5, by season and tercile
    fig, ax = plt.subplots(figsize=(8, 4), constrained_layout=True)
    a = pd.read_csv(OUT / "avoidable_by_hour_level.csv", parse_dates=["hour"])
    a = a[a.threshold == O.THR_MAIN].groupby("hour")[["km_high", "km_avoidable"]].sum()
    h2 = hs.set_index("valid_time").join(a).fillna({"km_high": 0.0, "km_avoidable": 0.0})
    h2["share_high"] = h2["km_high"] / h2["km_total"]
    mk = {"low": "v", "mid": "o", "high": "^"}
    cs = {"DJF": "#3182bd", "MAM": "#31a354", "JJA": "#e6550d", "SON": "#8c6d31"}
    for (s, t), g in h2.groupby(["season", "tercile"]):
        ax.scatter(g["area"] * 100, g["share_high"] * 100, marker=mk[t], color=cs[s], s=45, label=f"{s} {t}")
    ax.set_xlabel("forecast ISSR area, share of the box with P >= 0.5 at FL340 (%)")
    ax.set_ylabel("share of km flown at P >= 0.5 (%)")
    ax.legend(ncol=4, fontsize=7, frameon=False, loc="upper left")
    ax.set_title(f"{lab}", fontsize=10, color="#a63603")
    fig.get_layout_engine().set(rect=(0, 0.04, 1, 0.96))
    fig.text(0.01, 0.008, O.ATTRIBUTION, fontsize=6.5, color="#555")
    fig.savefig(IMG / "phase6_opensky_hours.png", dpi=150)
    plt.close(fig)
    # 3: map of P(ISSR) at FL340 with aircraft-minute positions for the lowest/middle/highest-area hours
    pg = load_pgrid()
    sel = hs.sort_values("area")
    pick = [sel.iloc[0], sel.iloc[len(sel) // 2], sel.iloc[-1]]
    fig, axs = plt.subplots(1, 3, figsize=(13, 4.4), constrained_layout=True)
    dm = None
    for ax, r in zip(axs, pick):
        h = pd.Timestamp(r["valid_time"])
        g = pg[(pg.valid_time == h) & (pg.level_hpa == 250)]
        lat = 90 - 0.5 * g.ilat.to_numpy()
        lon = 0.5 * g.ilon.to_numpy()
        lon = np.where(lon > 180, lon - 360, lon)
        grid = (
            pd.DataFrame({"lat": lat, "lon": lon, "p": g.p.to_numpy()})
            .pivot(index="lat", columns="lon", values="p")
            .sort_index()
            .sort_index(axis=1)
        )
        sc = ax.pcolormesh(
            grid.columns.to_numpy(),
            grid.index.to_numpy(),
            grid.to_numpy(),
            cmap="Blues",
            vmin=0,
            vmax=1,
            shading="nearest",
        )
        f = SCRATCH / f"crossed_{h:%Y%m%dT%H}.parquet"
        if f.is_file():  # density per 0.25 degree cell (cells with fewer than 5 aircraft-minutes are blank):
            t = pd.read_parquet(f)  # no individual track is drawn or published
            t = t[t.level_hpa == 250]
            e_lon, e_lat = np.arange(-10.0, 4.76, 0.25), np.arange(34.75, 44.76, 0.25)
            cnt, _, _ = np.histogram2d(t.lon, t.lat, bins=[e_lon, e_lat])
            dens = np.ma.masked_less(cnt.T, 5)
            dm = ax.pcolormesh(e_lon, e_lat, dens, cmap="Greys", norm=LogNorm(vmin=1, vmax=150), alpha=0.8)
        ax.set_title(f"{h:%Y-%m-%d} 12 UTC  area {100 * r['area']:.0f} %", fontsize=9)
        ax.set_xlim(-10.3, 4.8)
        ax.set_ylim(34.8, 44.7)
        ax.set_aspect(1.25)
    fig.colorbar(sc, ax=axs, shrink=0.8, label="P(ISSR), frozen step-1 L1, FL340 (250 hPa)")
    if dm is not None:
        fig.colorbar(dm, ax=axs, shrink=0.8, label="aircraft-minutes per cell")
    fig.suptitle(
        f"{lab}  |  grey: aircraft-minutes per 0.25 deg cell (5 or more) within 250 +- 25 hPa",
        fontsize=10,
        color="#a63603",
    )
    fig.get_layout_engine().set(rect=(0, 0.04, 1, 0.96))
    fig.text(0.01, 0.008, O.ATTRIBUTION, fontsize=6.5, color="#555")
    fig.savefig(IMG / "phase6_opensky_map.png", dpi=150)
    plt.close(fig)
    print("figures written")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=["forecast", "select", "pdist", "freeze", "query", "analyse", "figures"])
    ap.add_argument("--note", default="addendum, code and selected hours frozen before the first Trino query")
    ap.add_argument("--after-opening", default="")
    ap.add_argument("--limit", type=int, default=None)
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    SCRATCH.mkdir(parents=True, exist_ok=True)
    if a.stage == "forecast":
        stage_forecast()
    elif a.stage == "select":
        stage_select()
    elif a.stage == "pdist":
        stage_pdist()
    elif a.stage == "freeze":
        stage_freeze(a.note, a.after_opening)
    elif a.stage == "query":
        stage_query(limit=a.limit)
    elif a.stage == "analyse":
        stage_analyse()
    else:
        stage_figures()


if __name__ == "__main__":
    main()

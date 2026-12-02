"""Phase-1 erratum (plan v4, 5.1, block M2): the year crossing of the published persistence reference.

``awr.verify.walk_forward_persistence`` (frozen, not touched) counts the historical pair (state at d + 06 UTC,
label at d + lead) in the year of d, so a run of 29-31 December with a lead into January puts a January label
into the table used for the whole following year.  This script measures what that did to the published
phase-1 numbers at LEMD and LEMG, without regenerating them:

1. it reads the published per-case table ``AWR_DATA_DIR/phase1/verif_<site>.parquet`` and the METAR the
   published run used (SHA-256 checked against ``results/phase1/input_manifest.json``);
2. it recomputes the published persistence and climatology and checks they are reproduced exactly;
3. it recomputes P with complete pairs (``awr.frozen_refs.walk_forward_persistence_complete``: table of
   year Y cut at 1 January Y) and C the same way;
4. on the published samples, blocks, seeds and bootstrap resamples it scores every persistence figure the
   phase publishes (P against C, and each system against P) both ways and takes the paired difference
   new - old with its 95 % interval.  The sign is whatever the data give.

Outputs (new files; nothing published is rewritten): ``results/phase1/erratum_year_crossing.csv`` (every
row) and ``results/phase1/erratum_year_crossing.json`` (the figures quoted in docs/crosswind.md, Erratum).

    ~/.venvs/awr/bin/python scripts/phase1_erratum.py
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

import phase1_crosswind as P1  # noqa: E402  (constants and samples of the published run)

from awr import frozen_refs as fr  # noqa: E402
from awr import pipeline as P  # noqa: E402
from awr import verify as V  # noqa: E402
from awr.config import DATA_DIR  # noqa: E402

OUT = REPO / "results" / "phase1"
CSV = OUT / "erratum_year_crossing.csv"
JSON = OUT / "erratum_year_crossing.json"
SITES = ("LEMD", "LEMG")  # order of the published run: seed = SEED + index


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def check_inputs(site: str, manifest: dict) -> str:
    rel = f"metar/{site}.parquet"
    rec = next(r for r in manifest["files"] if r["path"] == rel)
    h = hashlib.sha256((DATA_DIR / rel).read_bytes()).hexdigest()
    if h != rec["sha256"]:
        raise SystemExit(f"{rel}: differs from the published input manifest")
    return h


def _ci(draws: np.ndarray) -> tuple[float, float]:
    return V._nq(draws, 0.025), V._nq(draws, 0.975)


def pc_row(base: dict, bt: dict, published: float, reportable: bool, bs_old: float, bs_new: float) -> dict:
    """P against C, old and new, from one bootstrap that scored both P (paired on the same resamples)."""
    c, dr = bt["ci"], bt["draws"]
    d = bt["bss_draws"]["ref_pers_new"] - bt["bss_draws"]["ref_pers"]
    dbs = dr["ref_pers_new"] - dr["ref_pers"]
    return {**base, "contrast": "P_vs_C", "system": "ref_pers", "reportable": reportable, "published": published,
            "old": c["ref_pers"]["bss"], "old_lo": c["ref_pers"]["bss_lo"], "old_hi": c["ref_pers"]["bss_hi"],
            "new": c["ref_pers_new"]["bss"], "new_lo": c["ref_pers_new"]["bss_lo"],
            "new_hi": c["ref_pers_new"]["bss_hi"], "diff": c["ref_pers_new"]["bss"] - c["ref_pers"]["bss"],
            "diff_lo": _ci(d)[0], "diff_hi": _ci(d)[1], "bs_old": bs_old, "bs_new": bs_new,
            "bs_diff": bs_new - bs_old, "bs_diff_lo": _ci(dbs)[0], "bs_diff_hi": _ci(dbs)[1]}


def strata_rows(site: str, wide: pd.DataFrame, seed: int, published: pd.DataFrame) -> list[dict]:
    """P against C by run year and by valid hour (T14, T15), as P1._score_rows on the published masks."""
    rows = []
    pub = published.set_index(["event", "sample", "stratum", "value", "system"])
    for e in P1.STRATA_EVENTS:
        for sname in ("common", "gefs_long"):
            req = P1.SAMPLES[sname][0]
            ok = wide[e].notna() & (wide["block"] != "") & (wide["lead_h"] >= P1.MIN_LEAD_H)
            for r in P1.REFS:
                ok &= wide[f"{r}_{e}"].notna()
            for s in req:
                ok &= wide[f"p_{s}_raw_{e}"].notna() & wide[f"p_{s}_cor_{e}"].notna()
            sub = wide[ok]
            for key, stratum in ((sub["init_time"].dt.year, "year"), (sub["valid_time"].dt.hour, "valid_hour_utc")):
                for k, g in sub.groupby(key.to_numpy()):
                    o = g[e].to_numpy(float)
                    ps = {"ref_pers": g[f"pers_{e}"].to_numpy(float), "ref_pers_new": g[f"persnew_{e}"].to_numpy(float)}
                    bt = V.bootstrap_brier(ps, o, V.date_blocks(g["init_date"], P1.BLOCK_DAYS),
                                           p_ref=g[f"wclim_{e}"].to_numpy(float), n_boot=P1.N_BOOT, seed=seed)
                    pk = (e, sname, stratum, int(k), "ref_pers")
                    n_changed = int((~np.isclose(ps["ref_pers"], ps["ref_pers_new"], rtol=0, atol=0,
                                                 equal_nan=True)).sum())
                    base = dict(site=site, event=e, sample=sname, block=f"{stratum}={int(k)}", n=len(o),
                                n_p_changed=n_changed)
                    rows.append({**pc_row(base, bt, float(pub.loc[pk, "bss"]) if pk in pub.index else np.nan,
                                          bool(pub.loc[pk, "reportable"]) if pk in pub.index else False,
                                          V.brier(ps["ref_pers"], o), V.brier(ps["ref_pers_new"], o)),
                                 "contrast": f"P_vs_C_by_{stratum}"})
    return rows


def score_rows(site: str, wide: pd.DataFrame, seed: int, published: pd.DataFrame) -> list[dict]:
    """Every published persistence figure, old and new, on the published resamples (P1.verify_site masks)."""
    rows = []
    pub = published.set_index(["event", "sample", "block", "system"])
    for e in P1.EVENTS:
        for sname, (req, systems, suf) in P1.SAMPLES.items():
            if sname == "aifs" and e in P1.GUST_EVENTS:
                continue
            if sname in P1.SENSITIVITY and e not in P1.GUST_EVENTS:
                continue
            ocol = f"{e}{suf}"
            ok = wide[ocol].notna() & (wide["block"] != "") & (wide["lead_h"] >= P1.MIN_LEAD_H)
            for r in P1.REFS:
                ok &= wide[f"{r}_{ocol}"].notna()
            if sname in P1.SENSITIVITY:
                for lab in (e, f"{e}_novrb"):
                    ok &= wide[lab].notna()
                    for r in P1.REFS:
                        ok &= wide[f"{r}_{lab}"].notna()
            for s in req:
                ok &= wide[f"p_{s}_raw_{e}"].notna() & wide[f"p_{s}_cor_{e}"].notna()
            sub_all = wide[ok]
            for b in list(P1.BLOCKS) + ["all"]:
                sub = sub_all if b == "all" else sub_all[sub_all["block"] == b]
                if sub.empty:
                    continue
                o = sub[ocol].to_numpy(float)
                ps = {f"{s}_{v}": sub[f"p_{s}_{v}_{e}"].to_numpy(float) for s in systems for v in ("raw", "cor")}
                ps["ref_pers"] = sub[f"pers_{ocol}"].to_numpy(float)
                ps["ref_pers_new"] = sub[f"persnew_{ocol}"].to_numpy(float)
                ps["ref_wclim"] = sub[f"wclim_{ocol}"].to_numpy(float)
                blocks = V.date_blocks(sub["init_date"], P1.BLOCK_DAYS)
                bt = V.bootstrap_brier(ps, o, blocks, p_ref=ps["ref_wclim"], n_boot=P1.N_BOOT, seed=seed)
                dr = bt["draws"]
                n_changed = int((~np.isclose(ps["ref_pers"], ps["ref_pers_new"], rtol=0, atol=0, equal_nan=True)).sum())
                base = dict(site=site, event=e, sample=sname, block=b, n=len(o), n_p_changed=n_changed)
                bs_old, bs_new = V.brier(ps["ref_pers"], o), V.brier(ps["ref_pers_new"], o)
                # P against C (the 'Persistence' column): BSS of P vs the walk-forward climatology.
                key = (e, sname, b, "ref_pers")
                rows.append(pc_row(base, bt, float(pub.loc[key, "bss"]) if key in pub.index else np.nan,
                                   bool(pub.loc[key, "reportable"]) if key in pub.index else False, bs_old, bs_new))
                # Each system against P (the 'vs persistence' columns).
                for name in [k for k in ps if not k.startswith("ref_")]:
                    bs = V.brier(ps[name], o)
                    with np.errstate(all="ignore"):
                        d_old = 1 - dr[name] / dr["ref_pers"]
                        d_new = 1 - dr[name] / dr["ref_pers_new"]
                    old = 1 - bs / bs_old if bs_old > 0 else np.nan  # as P1.verify_site
                    new = 1 - bs / bs_new if bs_new > 0 else np.nan
                    key = (e, sname, b, name)
                    with np.errstate(all="ignore"):
                        dd = d_new - d_old
                    rows.append({**base, "contrast": "system_vs_P", "system": name,
                                 "reportable": bool(pub.loc[key, "reportable"]) if key in pub.index else False,
                                 "published": float(pub.loc[key, "bss_pers"]) if key in pub.index else np.nan,
                                 "old": old, "old_lo": _ci(d_old)[0], "old_hi": _ci(d_old)[1],
                                 "new": new, "new_lo": _ci(d_new)[0], "new_hi": _ci(d_new)[1],
                                 "diff": new - old, "diff_lo": _ci(dd)[0], "diff_hi": _ci(dd)[1],
                                 "bs_old": bs_old, "bs_new": bs_new})
    return rows


def main() -> int:
    t0 = time.time()
    summary = json.loads((OUT / "summary.json").read_text())
    manifest = json.loads((OUT / "input_manifest.json").read_text())
    until = summary["settings"]["until"]
    end = P.end_from_until(until)
    metrics = pd.read_csv(OUT / "metrics.csv")
    rows, sites = [], {}
    for si, site in enumerate(SITES):
        sha = check_inputs(site, manifest)
        log(f"{site}: observations (METAR {sha[:12]}, until {until})")
        obs, _, _, _ = P.build_observations(site, end)
        wide = pd.read_parquet(DATA_DIR / "phase1" / f"verif_{site}.parquet")
        ev = obs[P1.OBS_EVENTS]
        # 1. The published references are reproduced exactly.
        old = V.walk_forward_persistence(obs["valid_time"], ev, wide["init_time"], wide["lead_h"],
                                         anchor_h=P1.PERSIST_ANCHOR_H, years_back=P1.WF_CLIM_YEARS)
        pub_p = wide[[f"pers_{e}" for e in P1.OBS_EVENTS]].to_numpy(float)
        if not np.array_equal(old.to_numpy(), pub_p, equal_nan=True):
            raise SystemExit(f"{site}: the published persistence is not reproduced")
        # 2. Complete pairs.
        new = fr.walk_forward_persistence_complete(obs["valid_time"], ev, wide["init_time"], wide["lead_h"],
                                                   anchor_h=P1.PERSIST_ANCHOR_H, years_back=P1.WF_CLIM_YEARS)
        wf_new = fr.walk_forward_climatology_complete(obs["valid_time"], ev, wide["init_time"].dt.year.unique(),
                                                      P1.WF_CLIM_YEARS)
        key = pd.MultiIndex.from_arrays([wide["init_time"].dt.year, wide["valid_time"].dt.month,
                                         wide["valid_time"].dt.hour])
        c_new = np.column_stack([wf_new[e].reindex(key).to_numpy(float) for e in P1.OBS_EVENTS])
        c_pub = wide[[f"wclim_{e}" for e in P1.OBS_EVENTS]].to_numpy(float)
        c_changed = int((~np.isclose(c_new, c_pub, rtol=0, atol=0, equal_nan=True)).any(axis=1).sum())
        wide = pd.concat([wide, new.add_prefix("persnew_").set_index(wide.index)], axis=1)
        pchg = ~np.isclose(new.to_numpy(), pub_p, rtol=0, atol=0, equal_nan=True)
        dec_only = bool(set(wide.loc[pchg.any(axis=1), "init_time"].dt.month) <= {12})
        sites[site] = {"metar_sha256": sha, "n_cases": len(wide), "cases_p_changed": int(pchg.any(axis=1).sum()),
                       "runs_p_changed": int(wide.loc[pchg.any(axis=1), "init_time"].nunique()),
                       "only_december_runs": dec_only,
                       "max_abs_dp": float(np.nanmax(np.abs(new.to_numpy() - pub_p))),
                       "cases_c_changed": c_changed}
        log(f"{site}: P changed in {sites[site]['cases_p_changed']} cases; C changed in {c_changed}")
        pub = metrics[metrics["site"] == site]
        rows += score_rows(site, wide, P1.SEED + si, pub)
        strata = pd.concat([pd.read_csv(OUT / f) for f in ("bss_by_year.csv", "bss_by_hour.csv")], ignore_index=True)
        rows += strata_rows(site, wide, P1.SEED + si, strata[strata["site"] == site])
        del obs, wide
    df = pd.DataFrame(rows)
    chk = df[df["published"].notna()]
    rel_err = np.abs(chk["old"] - chk["published"]) / np.maximum(np.abs(chk["published"]), 1e-3)
    if (rel_err > 1e-3).any():  # metrics.csv is written with 5 significant digits
        raise SystemExit("the published persistence figures are not reproduced")
    df.to_csv(CSV, index=False, float_format="%.6g")
    out = {"generated": pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds"), "until": until,
           "n_boot": P1.N_BOOT, "seed": P1.SEED, "sites": sites, "primary": {}}
    for site, rec in summary["primary"].items():
        samp = rec["sample"]
        sysname = "pool_cor" if samp == "common" else "gefs_cor"
        sel = (df["site"] == site) & (df["event"] == P1.PRIMARY_EVENT) & (df["sample"] == samp) & (df["block"] == "all")
        pc = df[sel & (df["contrast"] == "P_vs_C")].iloc[0]
        sp = df[sel & (df["contrast"] == "system_vs_P") & (df["system"] == sysname)].iloc[0]
        out["primary"][site] = {
            "sample": samp, "system": sysname,
            **{f"pers_{k}": float(pc[k]) for k in ("old", "old_lo", "old_hi", "new", "new_lo", "new_hi",
                                                    "diff", "diff_lo", "diff_hi", "bs_old", "bs_new",
                                                    "bs_diff", "bs_diff_lo", "bs_diff_hi")},
            **{f"sys_{k}": float(sp[k]) for k in ("old", "old_lo", "old_hi", "new", "new_lo", "new_hi",
                                                   "diff", "diff_lo", "diff_hi")}}
    # Every reportable published figure, by site and kind of contrast (P vs C: + = the fix raises P's
    # skill; system vs P: + = the fix raises the system's skill over P).
    rep = df[df["reportable"]].assign(kind=lambda x: np.where(x["contrast"] == "system_vs_P", "system_vs_P", "P_vs_C"))
    out["all_reportable"] = {
        site: {kind: {"n_figures": int(len(g)),
                      "n_changed": int((g["diff"] != 0).sum()),
                      "n_rounded_2dp_changed": int((g["old"].round(2) != g["new"].round(2)).sum()),
                      "n_positive": int((g["diff"] > 0).sum()), "n_negative": int((g["diff"] < 0).sum()),
                      "n_interval_excludes_zero": int(((g["diff_lo"] > 0) | (g["diff_hi"] < 0)).sum()),
                      "min_diff": float(g["diff"].min()), "max_diff": float(g["diff"].max()),
                      "max_abs_diff": float(g["diff"].abs().max())}
               for kind, g in gs.groupby("kind")}
        for site, gs in rep.groupby("site")}
    out["runtime_s"] = round(time.time() - t0, 1)
    JSON.write_text(json.dumps(out, indent=2))
    log(f"wrote {CSV.name} ({len(df)} rows) and {JSON.name}")
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

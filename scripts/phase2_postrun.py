"""Phase 2: post-run reporting of the confirmatory run (Codex review 1, 2026-12-02).

Reads the finished run (``results/phase2`` and ``<run>/cache/predictions_<config>.parquet``)
and the ensemble archive; never refits and never touches the frozen code (the freeze
hashes stay valid). Writes:

- ``results/phase2/coverage_usable.csv``: usable data per model, airport, month and
  variable (runs, runs with the variable, fraction of finite member values);
- ``results/phase2/coverage_gaps.csv``: contiguous run ranges where a variable is missing;
- ``results/phase2/cases_by_year.csv``: scored cases per configuration, airport, issue year;
- ``results/phase2/sensitivity_coverage.csv``: E3 Brier skill vs C (walk-forward
  climatology) and vs L0 (raw pooled ensemble), all test years and without 2024 (the IFS
  gust gap), plus Q2 (L2 - L1cm), with the published bootstrap (7-day blocks, same seeds);
- ``results/phase2/postrun.json``: the headline used by the README and docs/phase2_results.md;
- ``docs/phase2_results.md``: the generated results page (headline, coverage, Q1-Q4,
  deviations and provenance).

    ~/.venvs/awr/bin/python scripts/phase2_postrun.py --run ~/data/aviation-weather-risk/phase2_runs/20261201T1641Z
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from awr import pipeline as P  # noqa: E402
from awr import verify as V  # noqa: E402

RES = REPO / "results" / "phase2"
DOC = REPO / "docs" / "phase2_results.md"
SEED = 20261130  # scripts/phase2_postprocess.py SEED (published bootstrap seeds: SEED + site index)
LEVELS = ("L0", "L1", "L1c", "L1cm", "L2", "Cplus")  # awr.postprocess.assess.LEVELS (identical cases)
SITES = ("LEMD", "LEMG")
PRIMARY = "ifs_gefs"


# --------------------------------------------------------------------------- coverage
def usable_coverage(until: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    end = P.end_from_until(until)
    rows, gaps = [], []
    for m in P.MODELS:
        for s in SITES:
            per_run = []
            for f in P.month_files(m, s, end):
                d = pd.read_parquet(f)
                vars_ = [v for v in ("u10", "v10", "gust") if v in d]
                g = d.groupby("init_time")[vars_].agg(lambda x: np.isfinite(x.to_numpy(float)).mean())
                per_run.append(g)
                for v in vars_:
                    rows.append({"model": m, "site": s, "month": f.stem, "variable": v, "runs": len(g),
                                 "runs_with_variable": int((g[v] > 0.5).sum()),
                                 "frac_values_finite": float(np.isfinite(d[v].to_numpy(float)).mean())})
            if not per_run:
                continue
            g = pd.concat(per_run).sort_index()
            for v in g.columns:
                bad = (g[v] <= 0.5).to_numpy()
                if not bad.any():
                    continue
                t = g.index
                start = None
                for i, b in enumerate(bad):
                    if b and start is None:
                        start = i
                    if start is not None and (not b or i == len(bad) - 1):
                        stop = i if b else i - 1
                        gaps.append({"model": m, "site": s, "variable": v, "first_run": t[start], "last_run": t[stop],
                                     "runs": stop - start + 1})
                        start = None
    return pd.DataFrame(rows), pd.DataFrame(gaps)


# --------------------------------------------------------------------------- sensitivity
def e3_skill(pred: pd.DataFrame, config: str, label: str) -> list[dict]:
    out = []
    for si, site in enumerate(sorted(pred["site"].unique())):
        ps = pred[pred["site"] == site]
        lv = [x for x in LEVELS if f"{x}_p_E3" in ps]
        ok = ps["E3"].notna() & ps["wclim_E3"].notna() & ps["pers_E3"].notna()
        for x in lv:
            ok &= ps[f"{x}_p_E3"].notna()
        sub = ps[ok]
        o = sub["E3"].to_numpy(float)
        psys = {x: sub[f"{x}_p_E3"].to_numpy(float) for x in lv}
        psys["clim"] = sub["wclim_E3"].to_numpy(float)
        bb = V.date_blocks(sub["init_date"], P.BLOCK_DAYS)
        bc = V.bootstrap_brier(psys, o, bb, p_ref=psys["clim"], n_boot=P.N_BOOT, seed=SEED + si,
                               pairs=[("L2", "L1cm"), ("L2", "L0")])
        b0 = V.bootstrap_brier(psys, o, bb, p_ref=psys["L0"], n_boot=P.N_BOOT, seed=SEED + si)
        for x in lv:
            c, z = bc["ci"][x], b0["ci"][x]
            out.append({"config": config, "site": site, "years": label, "level": x, "n": len(o), "n_events": int(o.sum()),
                        "bs": c["bs"], "bss_clim": c["bss"], "bss_clim_lo": c["bss_lo"], "bss_clim_hi": c["bss_hi"],
                        "bss_l0": z["bss"], "bss_l0_lo": z["bss_lo"], "bss_l0_hi": z["bss_hi"]})
        q2 = bc["diff"]["L2-L1cm"]
        out.append({"config": config, "site": site, "years": label, "level": "Q2: L2 - L1cm (BS difference)",
                    "n": len(o), "n_events": int(o.sum()), "bs": q2["dbs"], "bss_clim": np.nan,
                    "q2_d": q2["dbs"], "q2_lo": q2["dbs_lo"], "q2_hi": q2["dbs_hi"]})
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True, help="confirmatory run directory")
    ap.add_argument("--until", default=P.DEFAULT_UNTIL)
    a = ap.parse_args(argv)
    run = Path(a.run).expanduser()
    cov, gaps = usable_coverage(a.until)
    cov.to_csv(RES / "coverage_usable.csv", index=False, float_format="%.4g")
    gaps.to_csv(RES / "coverage_gaps.csv", index=False)
    sens, cases = [], []
    for config in ("ifs_gefs", "gefs"):
        pred = pd.read_parquet(run / "cache" / f"predictions_{config}.parquet")
        cases.append(pred.groupby(["site", "issue_year"]).size().rename("test_cases").reset_index().assign(config=config))
        sens += e3_skill(pred, config, "2022-2026")
        sens += e3_skill(pred[pred["issue_year"] != 2024], config, "2022-2026 without 2024")
    pd.concat(cases).to_csv(RES / "cases_by_year.csv", index=False)
    S = pd.DataFrame(sens)
    S.to_csv(RES / "sensitivity_coverage.csv", index=False, float_format="%.5g")
    # the all-years figures must reproduce the published scores.csv (same cases, blocks, seeds)
    pub = pd.read_csv(RES / "scores.csv")
    pub = pub[(pub["product"] == "E3") & (pub["block"] == "all")].set_index(["config", "site", "level"])["skill_clim"]
    chk = S[(S["years"] == "2022-2026") & S["level"].isin(LEVELS)]
    dev = max(abs(r.bss_clim - pub[(r.config, r.site, r.level)]) for r in chk.itertuples())
    if dev > 5e-5:  # scores.csv is written with 5 significant digits
        raise SystemExit(f"sensitivity does not reproduce scores.csv (max |diff| {dev:.2g})")
    summary = json.loads((RES / "summary.json").read_text())
    best = summary["best_level_validation"][PRIMARY]
    head = {}
    for site in SITES:
        lv = best[site]["E3"]
        r = {y: S[(S.config == PRIMARY) & (S.site == site) & (S.level == lv) & (S.years == y)].iloc[0].to_dict()
             for y in ("2022-2026", "2022-2026 without 2024")}
        q2 = {y: S[(S.config == PRIMARY) & (S.site == site) & S.level.str.startswith("Q2") & (S.years == y)].iloc[0].to_dict()
              for y in ("2022-2026", "2022-2026 without 2024")}
        l2 = {y: S[(S.config == PRIMARY) & (S.site == site) & (S.level == "L2") & (S.years == y)].iloc[0].to_dict()
              for y in ("2022-2026", "2022-2026 without 2024")}
        head[site] = {"level": lv, "all": r["2022-2026"], "no2024": r["2022-2026 without 2024"], "q2": q2,
                      "L2_all": l2["2022-2026"], "L2_no2024": l2["2022-2026 without 2024"]}
    aifs = pd.read_csv(RES / "aifs_contribution.csv")
    plc = pd.read_csv(RES / "aifs_placebo.csv")
    q3 = {}
    for (a_, b_) in (("B", "R"), ("B", "A")):
        x = aifs[(aifs.event == "E3") & (aifs.site == "both") & (aifs.a == a_) & (aifs.b == b_)].iloc[0]
        q3[f"{a_}-{b_}"] = {k: float(x[k]) for k in ("d", "d_lo", "d_hi", "bs_a", "bs_b", "dm_p")} | {"n": int(x["n"])}
    p = plc[(plc.event == "E3") & (plc.site == "both")].iloc[0]
    q3["placebo_p"], q3["n_placebo"] = float(p["placebo_p"]), int(p["n_placebo"])
    q3["placebo_p_min"] = 1 / (q3["n_placebo"] + 1)
    q3["rel_B_R"] = -q3["B-R"]["d"] / q3["B-R"]["bs_b"]
    q3["pass"] = bool(q3["B-R"]["d_hi"] < 0 and q3["placebo_p"] <= 0.05)
    gap = gaps[(gaps.model == "ifs") & (gaps.variable == "gust")]
    post = {"run": run.name, "primary_config": PRIMARY, "headline_E3": head, "q3_aifs": q3,
            "ifs_gust_gap": [{"site": r.site, "first_run": str(r.first_run.date()), "last_run": str(r.last_run.date()),
                              "runs": int(r.runs)} for r in gap.itertuples()],
            "cases_by_year": pd.concat(cases).to_dict("records")}
    (RES / "postrun.json").write_text(json.dumps(post, indent=1, default=str))
    import phase2_results_doc as RD  # local module next to this script

    DOC.write_text(RD.render(post, RES, run))
    print(f"wrote coverage, sensitivity, postrun.json and {DOC.relative_to(REPO)}")


if __name__ == "__main__":
    main()

"""Post hoc audit (2026-12-28): does L1 still beat the native NCEP icing field (ICIP) inside each region?

Reads the case-level test predictions of the icing closed test (``phase4/test_predictions.parquet`` under
AWR_DATA_DIR), keeps the rows where ICIP exists (p <= 800 hPa), and computes
  * the pooled AUC difference L1 - N_mean (the number quoted in docs/icing.md, section 6.1), and
  * the difference inside each region, then the average of the regional differences weighted by the
    number of (yes, no) pairs of each region ("pair-weighted within-region difference").
Intervals: block bootstrap over forecast runs (init_time), 2000 resamples, seed 0, the same scheme as the study.
Writes results/audit_2026_12/icing_within_region.csv. Read-only on the data; changes no published number.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

from awr import config
from awr import icing as I

OUT = Path(__file__).resolve().parents[1] / "results" / "audit_2026_12" / "icing_within_region.csv"
N_BOOT, SEED = 2000, 0


def main() -> int:
    src = config.DATA_DIR / "phase4" / "test_predictions.parquet"
    p = pd.read_parquet(src)
    p = p[(p["p_hpa"] <= I.ICIP_P_MAX_HPA) & np.isfinite(p["pred_N_mean"]) & p["y"].notna()].reset_index(drop=True)
    y = p["y"].to_numpy(float).astype(bool)
    W, inv, nb = I.boot_weights(p["init_time"].astype(str).to_numpy(), N_BOOT, SEED)
    regions = sorted(p["region"].unique())
    rows, dd, pw = [], [], []
    for r in regions:
        m = (p["region"] == r).to_numpy()
        d_obs = I.weighted_auc(p.loc[m, "pred_L1"].to_numpy(), y[m]) - I.weighted_auc(p.loc[m, "pred_N_mean"].to_numpy(), y[m])
        a = I.auc_draws(p.loc[m, "pred_L1"].to_numpy(), y[m], W, inv[m], nb)
        b = I.auc_draws(p.loc[m, "pred_N_mean"].to_numpy(), y[m], W, inv[m], nb)
        P = np.zeros(nb); Nn = np.zeros(nb)
        np.add.at(P, inv[m][y[m]], 1.0); np.add.at(Nn, inv[m][~y[m]], 1.0)
        w_draw = (W @ P) * (W @ Nn)
        dd.append(a - b); pw.append(w_draw)
        rows.append({"region": r, "n": int(m.sum()), "n_yes": int(y[m].sum()), "n_no": int((~y[m]).sum()),
                     "auc_L1": I.weighted_auc(p.loc[m, "pred_L1"].to_numpy(), y[m]),
                     "auc_N_mean": I.weighted_auc(p.loc[m, "pred_N_mean"].to_numpy(), y[m]),
                     "d_L1_minus_N": d_obs, "pairs": int(y[m].sum() * (~y[m]).sum())})
    dd, pw = np.array(dd), np.array(pw)
    wobs = np.array([r["pairs"] for r in rows], float)
    wd = np.nansum(dd * pw, axis=0) / np.nansum(np.where(np.isfinite(dd), pw, 0), axis=0)
    wobs_d = float(np.sum(wobs * np.array([r["d_L1_minus_N"] for r in rows])) / wobs.sum())
    pooled = I.weighted_auc(p["pred_L1"].to_numpy(), y) - I.weighted_auc(p["pred_N_mean"].to_numpy(), y)
    pd_ = I.auc_draws(p["pred_L1"].to_numpy(), y, W, inv, nb) - I.auc_draws(p["pred_N_mean"].to_numpy(), y, W, inv, nb)
    rows.append({"region": "POOLED (all rows)", "n": len(p), "n_yes": int(y.sum()), "n_no": int((~y).sum()),
                 "d_L1_minus_N": pooled, "ci_lo": float(np.nanquantile(pd_, 0.025)), "ci_hi": float(np.nanquantile(pd_, 0.975))})
    rows.append({"region": "PAIR-WEIGHTED WITHIN-REGION", "n": len(p), "n_yes": int(y.sum()), "n_no": int((~y).sum()),
                 "d_L1_minus_N": wobs_d, "ci_lo": float(np.nanquantile(wd, 0.025)), "ci_hi": float(np.nanquantile(wd, 0.975))})
    for i, r in enumerate(rows[: len(regions)]):
        r["ci_lo"], r["ci_hi"] = float(np.nanquantile(dd[i], 0.025)), float(np.nanquantile(dd[i], 0.975))
    pd.DataFrame(rows).to_csv(OUT, index=False, float_format="%.4f")
    print(pd.DataFrame(rows).to_string(index=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())

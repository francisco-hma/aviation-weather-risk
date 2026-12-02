"""Aggregate figures of the phase-4 IAGOS addendum, from results/phase4/iagos and the saved final predictions.

    ~/.venvs/awr/bin/python scripts/phase4_iagos_figures.py

Kept outside scripts/phase4_iagos.py so that the analysis code stays the one hashed in
results/phase4/iagos/frozen_iagos_protocol.json; it reads tables and predictions only, fits and scores
nothing.  No single flight or profile is drawn.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from phase4_iagos import IMG, MAIN_SYSTEMS, RES, WORK  # noqa: E402

import awr.icing as I  # noqa: E402
import awr.icing_iagos as E  # noqa: E402

# ================================================================================================ figures
COL = {"C_EU": "#8c8c8c", "H": "#1f78b4", "W": "#a6cee3", "P": "#a6761d", "L1": "#d95f02", "L2": "#e7298a",
       "R1": "#d95f02", "R2": "#e7298a", "R3": "#66a61e", "R4": "#386cb0"}


def _plt():
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams.update({"figure.dpi": 110, "savefig.dpi": 130, "font.size": 9, "axes.spines.top": False,
                         "axes.spines.right": False, "axes.grid": True, "grid.alpha": 0.25})
    return plt


def roc_band(score, y, blocks, n_boot=300, seed=1):
    grid = np.linspace(0, 1, 101)
    y = np.asarray(y, bool)
    W, inv, _ = I.boot_weights(blocks, n_boot, seed)
    s = np.asarray(score, float)
    o = np.argsort(-s, kind="stable")
    yy, ii, ss = y[o], inv[o], s[o]
    last = np.r_[np.flatnonzero(np.diff(ss) != 0), len(ss) - 1]
    cur = []
    for w in W:
        ww = w[ii]
        tp, fp = np.cumsum(ww * yy)[last], np.cumsum(ww * ~yy)[last]
        cur.append(np.interp(grid, np.r_[0, fp / fp[-1]], np.r_[0, tp / tp[-1]]))
    c = np.array(cur)
    return grid, np.quantile(c, 0.025, axis=0), np.quantile(c, 0.975, axis=0)


def figures(res: Path = RES, preds: Path = WORK / "final_predictions.parquet", img: Path = IMG, pre: str = "phase4_iagos_"):
    """Aggregate figures only: no single flight or profile is drawn."""
    plt = _plt()
    img.mkdir(parents=True, exist_ok=True)
    df = pd.read_parquet(preds)
    met = pd.read_csv(res / "metrics.csv")
    summ = json.loads((res / "summary.json").read_text())
    m = met.loc[(met["event"] == "sat") & (met["subset"] == "all")].set_index("level")
    # 1. headline ROC
    fig, ax = plt.subplots(figsize=(7.2, 5.6))
    blocks = pd.factorize(df["block"])[0]
    for k in MAIN_SYSTEMS:
        g, lo, hi = roc_band(df[k], df["y"], blocks)
        r = I.roc_points(df[k], df["y"])
        ax.fill_between(g, lo, hi, color=COL[k], alpha=0.12, lw=0)
        lab = f"{k}{' (retrospective)' if k == 'C_EU' else ''}  AUC {m.loc[k, 'auc']:.3f} [{m.loc[k, 'lo']:.3f}, {m.loc[k, 'hi']:.3f}]"
        ax.plot(1 - r["podn"], r["pody"], color=COL[k], lw=1.5, label=lab)
    ax.plot([0, 1], [0, 1], color="k", lw=0.6, ls=":")
    ax.set_xlabel("1 - PODn (share of dry layers flagged)")
    ax.set_ylabel("PODy (share of saturated layers flagged)")
    ax.set_title(f"Proxy verification (supercooled-saturation proxy, not icing): IAGOS layers 850-400 hPa\n"
                 f"{summ['n_yes']} saturated / {summ['n_no']} dry layers, {summ['n_profiles']} profiles, "
                 f"{summ['first_valid'][:10]}..{summ['last_valid'][:10]}; shaded: 95 % block-bootstrap bands",
                 fontsize=8.5, loc="left")
    ax.legend(loc="lower right", fontsize=7.5)
    fig.tight_layout()
    fig.savefig(img / f"{pre}headline.png")
    plt.close(fig)
    # 2. ladder by event
    fig, ax = plt.subplots(figsize=(8.5, 3.6))
    evs = [("sat", "SAT"), ("sat_dura", "SAT_dura"), ("sat_todo", "SAT_todo")]
    for j, (ev, name) in enumerate(evs):
        mm = met.loc[(met["event"] == ev) & (met["subset"] == "all")].set_index("level")
        for i, k in enumerate(MAIN_SYSTEMS):
            if k not in mm.index:
                continue
            x = i + (j - 1) * 0.25
            ax.errorbar(x, mm.loc[k, "auc"], yerr=[[mm.loc[k, "auc"] - mm.loc[k, "lo"]], [mm.loc[k, "hi"] - mm.loc[k, "auc"]]],
                        fmt="os^"[j], color=COL[k], capsize=2, ms=4, label=name if i == 0 else None)
    ax.set_xticks(range(len(MAIN_SYSTEMS)))
    ax.set_xticklabels([k + ("\n(retro.)" if k == "C_EU" else "") for k in MAIN_SYSTEMS])
    ax.set_ylabel("AUC (95 % block bootstrap)")
    ax.set_title("Ladder on the same rows per event (o SAT, s SAT_dura, ^ SAT_todo)", fontsize=9, loc="left")
    ax.legend(fontsize=7, loc="lower right")
    fig.tight_layout()
    fig.savefig(img / f"{pre}ladder.png")
    plt.close(fig)
    # 3. strata
    bs = met.loc[met["subset"].str.contains("=")].copy()
    vars_ = ["airport_group", "band", "phase", "year"]
    fig, axes = plt.subplots(1, len(vars_), figsize=(12, 3.4), sharey=True)
    for ax, v in zip(axes, vars_):
        b = bs.loc[bs["subset"].str.startswith(v + "=")]
        strata = list(dict.fromkeys(b["subset"].str.split("=").str[1]))
        for j, k in enumerate(["C_EU", "H", "L2"]):
            r = b.loc[b["level"] == k].assign(s=lambda x: x["subset"].str.split("=").str[1]).set_index("s").reindex(strata)
            x = np.arange(len(strata)) + (j - 1) * 0.22
            ok = r["minimum_sample_met"].fillna(False).astype(bool).to_numpy()
            ax.errorbar(x[ok], r["auc"][ok], yerr=[(r["auc"] - r["lo"])[ok], (r["hi"] - r["auc"])[ok]], fmt="o", ms=3,
                        color=COL[k], capsize=2, label=k if v == vars_[0] else None)
            ax.scatter(x[~ok], r["auc"][~ok], marker="x", color=COL[k], s=14)
        ax.set_xticks(range(len(strata)))
        ax.set_xticklabels(strata, rotation=45, ha="right", fontsize=7)
        ax.set_title(v, fontsize=9)
    axes[0].set_ylabel("AUC of SAT (x = below the minimum sample)")
    axes[0].legend(fontsize=7)
    fig.tight_layout()
    fig.savefig(img / f"{pre}by_stratum.png")
    plt.close(fig)
    # 4. density of verifying layers per 0.5 deg cell (counts, no trajectories)
    fig, ax = plt.subplots(figsize=(6.4, 5.2))
    la, lo = np.floor(df["lat"] * 2) / 2, np.floor(df["lon"] * 2) / 2
    cnt = pd.DataFrame({"la": la, "lo": lo}).value_counts().rename("n").reset_index()
    sc = ax.scatter(cnt["lo"] + 0.25, cnt["la"] + 0.25, c=np.log10(cnt["n"]), s=14, marker="s", cmap="viridis")
    cb = fig.colorbar(sc, ax=ax)
    cb.set_label("log10(layers per 0.5 deg cell)")
    for name, (a0, a1, o0, o1) in E.BOXES.items():
        ax.plot([o0, o1, o1, o0, o0], [a0, a0, a1, a1, a0], color="k", lw=0.6, ls="--")
    ax.set_xlim(-19, 11)
    ax.set_ylim(27, 53)
    ax.set_xlabel("longitude")
    ax.set_ylabel("latitude")
    ax.set_title("Where the verifying layers are (counts per cell; dashed: boxes)", fontsize=9, loc="left")
    fig.tight_layout()
    fig.savefig(img / f"{pre}density.png")
    plt.close(fig)
    # 5. learning curve
    lcf = res / "development" / "learning_curve.csv"
    if lcf.is_file():
        lc = pd.read_csv(lcf)
        s = lc.loc[(lc["kind"] == "summary") & (lc["size"] != "gain 75->100")].copy()
        s["size"] = s["size"].astype(float)
        fig, ax = plt.subplots(figsize=(6.4, 4))
        for j, k in enumerate(["R1", "R2", "R3", "R4"]):
            r = s.loc[s["level"] == k]
            x = r["size"] * 100 + (j - 1.5) * 1.2
            ax.errorbar(x, r["auc_mean"], yerr=[r["auc_mean"] - r["lo"], r["hi"] - r["auc_mean"]], fmt="o-", ms=3,
                        color=COL[k], capsize=2, label={"R1": "logistic", "R2": "boosting", "R3": "network (decides)",
                                                         "R4": "combination"}[k])
        g = lc.loc[(lc["kind"] == "summary") & (lc["size"] == "gain 75->100") & (lc["level"] == "R3")].iloc[0]
        ax.set_xticks([25, 50, 75, 100])
        ax.set_xlabel("share of the training groups (%)")
        ax.set_ylabel("validation AUC of SAT (mean of 10 draws)")
        ax.set_title(f"Learning curve of the refit (retrospective; validation 2024-05..08)\nnetwork gain 75->100 %: "
                     f"{float(g['auc_mean']):+.3f} [{float(g['lo']):+.3f}, {float(g['hi']):+.3f}]", fontsize=8.5, loc="left")
        ax.legend(fontsize=7)
        fig.tight_layout()
        fig.savefig(img / f"{pre}learning_curve.png")
        plt.close(fig)



if __name__ == "__main__":
    figures()

"""Figures for phase 3, drawn from results/phase3 (development: dev_*.csv and the dev
prediction tables; final: metrics.csv, reliability.csv, roc_pr.csv, ...).

Usage: ~/.venvs/awr/bin/python scripts/phase3_figures.py [--final]
Development figures are named docs/img/phase3_dev_*.png and say "development" in the title.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from awr import fog  # noqa: E402
from awr.postprocess.evaluation import corp_reliability  # noqa: E402
from awr.verify import economic_value  # noqa: E402

OUT = ROOT / "results" / "phase3"
IMG = ROOT / "docs" / "img"
INK, INK2, GRID, SURF = "#191919", "#666666", "#e4e4e4", "#ffffff"
COL = {
    "C": "#9a9a9a",
    "P": "#6a4ce2",
    "C+": "#ee7fac",
    "P+": "#b38bff",
    "L0_pool": "#257de0",
    "L0_gefs": "#7fb2ee",
    "L1": "#f47230",
    "L1-local": "#f7a878",
    "L1+obs": "#c0501a",
    "L1c": "#f2a600",
    "L2": "#00b894",
    "L3": "#0a7c66",
    "L4w": "#191919",
    "L4m": "#555555",
    "L1-ifs": "#d98c5f",
    "L1-gefs": "#8c5fd9",
}
plt.rcParams.update(
    {
        "font.family": "DejaVu Sans",
        "font.size": 9.5,
        "axes.edgecolor": GRID,
        "axes.labelcolor": INK2,
        "axes.titlesize": 10,
        "axes.titlecolor": INK,
        "axes.titleweight": "bold",
        "xtick.color": INK2,
        "ytick.color": INK2,
        "axes.grid": True,
        "grid.color": GRID,
        "grid.linewidth": 0.6,
        "axes.axisbelow": True,
        "figure.facecolor": SURF,
        "axes.facecolor": SURF,
        "legend.frameon": False,
        "axes.spines.top": False,
        "axes.spines.right": False,
    }
)
LADDER = ["C+", "P+", "L0_pool", "L1", "L1-local", "L1+obs", "L1c", "L2", "L3", "L4w", "L4m"]


def layout_problems(fig, pad: float = 1.0) -> list[str]:
    """Clipped or overlapping text in rendered pixels: every visible text (titles, labels, tick
    labels, annotations, legend entries) must lie inside the figure, no two texts may overlap,
    a legend may not cover a text outside it, and a text may not run into another axes."""
    fig.canvas.draw()
    r = fig.canvas.get_renderer()
    W, H = fig.bbox.width, fig.bbox.height
    texts, out, seen = [], [], set()
    for ax in fig.axes:  # tick labels of ticks outside the view limits are kept but never drawn
        for axis in (ax.xaxis, ax.yaxis):
            drawn = {id(t) for t in axis._update_ticks()}
            for t in axis.get_major_ticks() + axis.get_minor_ticks():
                if id(t) not in drawn:
                    seen.update({id(t.label1), id(t.label2)})
    for t in fig.findobj(matplotlib.text.Text):
        if id(t) in seen or not t.get_visible() or not str(t.get_text()).strip():
            continue
        seen.add(id(t))
        bb = t.get_window_extent(r)
        if bb.width <= 0 or bb.height <= 0:
            continue
        if bb.x0 < -pad or bb.y0 < -pad or bb.x1 > W + pad or bb.y1 > H + pad:
            out.append(f"clipped: {t.get_text()!r}")
        texts.append((t, bb))

    def ov(a, b):
        return min(a.x1, b.x1) - max(a.x0, b.x0) > pad and min(a.y1, b.y1) - max(a.y0, b.y0) > pad

    for i, (t1, b1) in enumerate(texts):
        out += [f"overlap: {t1.get_text()!r} / {t2.get_text()!r}" for t2, b2 in texts[i + 1 :] if ov(b1, b2)]
    for leg in [a.get_legend() for a in fig.axes if a.get_legend()] + list(fig.legends):
        lb = leg.get_window_extent(r)
        if lb.x0 < -pad or lb.y0 < -pad or lb.x1 > W + pad or lb.y1 > H + pad:
            out.append("legend clipped")
        own = {id(x) for x in leg.get_texts()} | {id(leg.get_title())}
        out += [f"legend covers {t.get_text()!r}" for t, b in texts if id(t) not in own and ov(lb, b)]
    for ax in fig.axes:
        ab = ax.get_window_extent(r)
        for t, b in texts:
            host = getattr(t, "axes", None)
            if host is not None and host is not ax and t.figure is fig and ov(ab, b):
                out.append(f"{t.get_text()!r} runs into another panel")
    return out


def _save(fig, name):
    problems = layout_problems(fig)
    if problems:
        plt.close(fig)
        raise AssertionError(f"{name}: " + "; ".join(problems[:5]))
    IMG.mkdir(parents=True, exist_ok=True)
    fig.savefig(IMG / name, dpi=160, bbox_inches="tight", facecolor=SURF)
    plt.close(fig)
    print("wrote", IMG / name)


def ladder(met: pd.DataFrame, panels, name, title):
    fig, axes = plt.subplots(
        1, len(panels), figsize=(5.6 * len(panels), 4.6), squeeze=False, layout="constrained"
    )
    for ax, (scope, issue, sub) in zip(axes[0], panels):
        m = met[(met.scope == scope) & (met.issue == issue) & (met.night == "N1")].set_index("system")
        levels = [lv for lv in LADDER if lv in m.index]
        y = np.arange(len(levels))[::-1]
        for yi, lv in zip(y, levels):
            r = m.loc[lv]
            ax.plot([r.bss_C_lo, r.bss_C_hi], [yi, yi], color=COL.get(lv, INK), lw=2.2, alpha=0.8)
            ax.plot(r.bss_C, yi, "o", color=COL.get(lv, INK), ms=6)
        if "P" in m.index:
            ax.axvline(m.loc["P", "bss_C"], color=COL["P"], lw=1, ls="--")
            ax.text(
                m.loc["P", "bss_C"],
                0.01,
                " P",
                color=COL["P"],
                fontsize=8.5,
                va="bottom",
                transform=ax.get_xaxis_transform(),
            )
        ax.axvline(0, color=INK2, lw=0.8)
        ax.set_yticks(y, levels)
        ax.set_xlabel("Brier skill score vs walk-forward climatology C (95 % block bootstrap)")
        r0 = m.iloc[0]
        ax.set_title(
            f"{sub}\n{int(r0.n_events)} event nights in {int(r0.n)} cases"
            + ("" if r0.reportable else " (n/r)"),
            loc="left",
            fontsize=9.5,
        )
    fig.suptitle(title, x=0.01, ha="left", color=INK2, fontsize=9.5)
    _save(fig, name)


def reliability_roc(pred: pd.DataFrame, event: str, mask, systems, name, title):
    d = pred[mask(pred)].dropna(subset=[f"y_{event}"] + [f"{s}_{event}" for s in systems])
    o = d[f"y_{event}"].to_numpy(float)
    fig, ax = plt.subplots(1, 3, figsize=(14, 4.6), layout="constrained")
    for s in systems:
        p = d[f"{s}_{event}"].to_numpy(float)
        r = corp_reliability(p, o, n_points=60)
        ax[0].plot(r.p, r.recalibrated, color=COL.get(s, INK), lw=1.8, label=s)
        rc = fog.roc_curve(p, o)
        ax[1].plot(rc.far, rc.hr, color=COL.get(s, INK), lw=1.6, label=s)
        pr = fog.pr_curve(p, o)
        ax[2].step(pr.recall, pr.precision, where="post", color=COL.get(s, INK), lw=1.6, label=s)
    top = max(0.05, float(np.nanmax([d[f"{s}_{event}"].max() for s in systems])))
    ax[0].plot([0, top], [0, top], color=INK2, lw=0.8, ls=":")
    ax[0].set(
        xlabel="forecast probability",
        ylabel="CORP recalibrated (observed) probability",
        title="Reliability (CORP)",
        xlim=(0, top),
        ylim=(0, max(top, 0.05)),
    )
    ax[1].plot([0, 1], [0, 1], color=INK2, lw=0.8, ls=":")
    ax[1].set(xlabel="false-alarm rate", ylabel="hit rate", title="ROC")
    ax[2].axhline(o.mean(), color=INK2, lw=0.8, ls=":")
    ax[2].text(1.0, o.mean(), "base rate", ha="right", va="bottom", fontsize=8, color=INK2)
    ax[2].set(xlabel="recall (hit rate)", ylabel="precision", title="Precision-recall", ylim=(0, 1.02))
    ax[2].legend(loc="upper right", fontsize=8)
    fig.suptitle(
        f"{title} - {int(o.sum())} event nights in {len(o)} cases",
        x=0.01,
        ha="left",
        color=INK2,
        fontsize=9.5,
    )
    _save(fig, name)


def headline(pred: pd.DataFrame, site: str, season: int, name: str, title: str, level: str = "L1"):
    d = pred[
        (pred.site == site)
        & (pred.season == season)
        & (pred.issue == "morning")
        & pred.month.isin(fog.OCT_MAR)
    ]
    d = d.dropna(subset=["y_lvp", f"{level}_lvp"]).sort_values("night")
    fig, ax = plt.subplots(figsize=(11, 3.8), layout="constrained")
    ax.fill_between(d.night, 0, d[f"{level}_lvp"], step="mid", color=COL[level], alpha=0.25, lw=0)
    ax.step(
        d.night, d[f"{level}_lvp"], where="mid", color=COL[level], lw=1.4, label=f"{level}: model probability"
    )
    ax.step(d.night, d.C_lvp, where="mid", color=COL["C"], lw=1.2, label="C: climatology")
    ax.step(d.night, d.P_lvp, where="mid", color=COL["P"], lw=1.0, alpha=0.8, label="P: persistence")
    ev = d[d.y_lvp == 1]
    ax.scatter(
        ev.night, np.full(len(ev), -0.04), marker="|", s=160, color=INK, label="night with approximate LVP"
    )
    ax.set_ylim(-0.08, max(0.4, float(d[f"{level}_lvp"].max()) + 0.05))
    ax.set_ylabel("probability of LVP next night")
    ax.legend(loc="upper left", ncol=4, fontsize=8.5)
    ax.set_title(title, loc="left")
    _save(fig, name)


def econ(pred, event, mask, systems, name, title):
    d = pred[mask(pred)].dropna(subset=[f"y_{event}"] + [f"{s}_{event}" for s in systems])
    o = d[f"y_{event}"].to_numpy(float)
    al = np.round(np.linspace(0.01, 0.5, 50), 3)
    fig, ax = plt.subplots(figsize=(6.5, 4.2), layout="constrained")
    for s in systems:
        v = economic_value(d[f"{s}_{event}"].to_numpy(float), o, al)
        ax.plot(v.alpha, v.v_at_alpha, color=COL.get(s, INK), lw=1.8, label=f"{s} (protect if p >= C/L)")
    ax.axhline(0, color=INK2, lw=0.8)
    ax.set(xlabel="cost/loss ratio C/L", ylabel="relative economic value", ylim=(-0.5, 1), title=title)
    lows = [
        s
        for s in systems
        if (economic_value(d[f"{s}_{event}"].to_numpy(float), o, al).v_at_alpha < -0.5).any()
    ]
    if lows:  # the axis is clipped at -0.5: say which curves leave it
        ax.text(
            0.99,
            0.02,
            "below -0.5 (not shown): " + ", ".join(lows),
            transform=ax.transAxes,
            ha="right",
            va="bottom",
            fontsize=7.5,
            color=INK2,
        )
    ax.legend(fontsize=8)
    _save(fig, name)


def development():
    met = pd.read_csv(OUT / "dev_metrics.csv")
    ladder(
        met,
        [
            ("devA train-airports v800 Oct-Mar", "morning", "devA: six training airports, V800, Oct-Mar"),
            ("devB LEMD lvp Oct-Mar", "morning", "devB: LEMD approximate LVP, Oct-Mar 2020-22"),
        ],
        "phase3_dev_ladder.png",
        "DEVELOPMENT ONLY - night N1, issue 07:40 UTC. devB is cross-season, not walk-forward.",
    )
    pa = pd.read_parquet(OUT / "dev_predictions_devA.parquet")
    pb = pd.read_parquet(OUT / "dev_predictions_devB.parquet")
    fog.assert_closed(pb, final=False)
    sysA = [s for s in ["C", "P", "L0_pool", "L1", "L2", "L3"] if f"{s}_v800" in pa]
    reliability_roc(
        pa[pa.issue == "morning"],
        "v800",
        lambda d: d.month.isin(fog.OCT_MAR),
        sysA,
        "phase3_dev_reliability_roc_pr_devA.png",
        "DEVELOPMENT devA - six training airports, V800, N1, Oct-Mar, 2022-26",
    )
    sysB = [s for s in ["C", "P", "L0_pool", "L1", "L2", "L3"] if f"{s}_lvp" in pb]
    reliability_roc(
        pb[pb.issue == "morning"],
        "lvp",
        lambda d: (d.site == "LEMD") & d.month.isin(fog.OCT_MAR),
        sysB,
        "phase3_dev_reliability_roc_pr_devB.png",
        "DEVELOPMENT devB - LEMD approximate LVP, N1, Oct-Mar 2020-22 (not walk-forward)",
    )
    headline(
        pb,
        "LEMD",
        2021,
        "phase3_dev_headline_LEMD_2021.png",
        "DEVELOPMENT (devB, not walk-forward): LEMD, winter 2021-22, "
        "LVP probability for the next night issued at 07:40 UTC",
    )
    econ(
        pa[pa.issue == "morning"],
        "v800",
        lambda d: d.month.isin(fog.OCT_MAR),
        [s for s in ["C", "P", "L1", "L2", "L3"] if f"{s}_v800" in pa],
        "phase3_dev_economic_value_devA.png",
        "DEVELOPMENT devA: V800, training airports, Oct-Mar",
    )


def final():
    met = pd.read_csv(OUT / "metrics.csv")
    if "experiment" in met:  # main scoring only (not the 28-day sensitivity or delivered-only rows)
        met = met[met["experiment"].isna()]
    ladder(
        met,
        [
            ("PRIMARY LEMD lvp N1 morning Oct-Mar", "morning", "LEMD approximate LVP, Oct-Mar, test 2022-26"),
            ("LEMG lvp all-year", "morning", "LEMG approximate LVP, all year, test 2022-26"),
        ],
        "phase3_ladder.png",
        "Test seasons 2022-23 ... autumn 2026 - night N1, issue 07:40 UTC",
    )
    p = pd.read_parquet(OUT / "predictions.parquet")
    systems = [s for s in ["C", "P", "L0_pool", "L1", "L2", "L3"] if f"{s}_lvp" in p]
    reliability_roc(
        p[p.issue == "morning"],
        "lvp",
        lambda d: (d.site == "LEMD") & d.month.isin(fog.OCT_MAR),
        systems,
        "phase3_reliability_roc_pr.png",
        "Test: LEMD approximate LVP, N1, Oct-Mar",
    )
    worst = p[(p.site == "LEMD") & p.month.isin(fog.OCT_MAR)].groupby("season").y_lvp.sum().idxmax()
    headline(
        p,
        "LEMD",
        int(worst),
        "phase3_headline.png",
        f"LEMD, winter {int(worst)}-{(int(worst) + 1) % 100:02d}: "
        "LVP probability for the next night issued at 07:40 UTC",
    )
    econ(
        p[p.issue == "morning"],
        "lvp",
        lambda d: (d.site == "LEMD") & d.month.isin(fog.OCT_MAR),
        [s for s in ["C", "P", "L1"] if f"{s}_lvp" in p],
        "phase3_economic_value.png",
        "Test: LEMD approximate LVP, Oct-Mar",
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--final", action="store_true")
    a = ap.parse_args()
    final() if a.final else development()

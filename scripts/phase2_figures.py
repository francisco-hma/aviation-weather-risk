"""Figures for phase 2, drawn from the CSVs in results/phase2 (called by
phase2_postprocess.py; also runnable alone: ~/.venvs/awr/bin/python scripts/phase2_figures.py)."""
from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

# Reference palette (dataviz skill, light mode), fixed slot per level (colour follows the entity).
INK, INK2, GRID, SURF = "#191919", "#666666", "#e4e4e4", "#ffffff"
C = {"L0": "#257de0", "L1": "#f47230", "L2": "#00b894", "L1c": "#f2a600", "Cplus": "#ee7fac", "P": "#6a4ce2", "L1cm": "#8a6d00"}
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac"]
LABEL = {"L0": "L0 raw", "L1": "L1 EMOS / logistic", "L1c": "L1c linear (same inputs)", "L1cm": "L1cm linear, L2 family", "L2": "L2 network",
         "Cplus": "C+ calendar only", "P": "P persistence", "clim": "climatology"}
SHORT = {"L0": "L0\nraw", "L1": "L1\nEMOS/logit", "L1c": "L1c\nlinear", "L1cm": "L1cm\nlin.+fam.", "L2": "L2\nnetwork", "Cplus": "C+\ncalendar", "P": "P\npersist."}
LADDER = ("P", "Cplus", "L0", "L1", "L1c", "L1cm", "L2")  # P: events only
BLOCKS = ["0-24", "24-48", "48-72"]
PRIMARY = ("ifs_gefs", "gefs")

plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 9.5, "axes.edgecolor": GRID, "axes.labelcolor": INK2,
    "axes.titlesize": 10, "axes.titlecolor": INK, "axes.titleweight": "bold", "xtick.color": INK2,
    "ytick.color": INK2, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6,
    "axes.axisbelow": True, "figure.facecolor": SURF, "axes.facecolor": SURF, "legend.frameon": False,
    "axes.spines.top": False, "axes.spines.right": False, "lines.solid_capstyle": "round",
})


def _save(fig, path: Path) -> None:
    fig.savefig(path, dpi=170, bbox_inches="tight", facecolor=SURF)
    plt.close(fig)


def _read(out: Path, name: str) -> pd.DataFrame:
    f = out / name
    return pd.read_csv(f) if f.is_file() and f.stat().st_size > 1 else pd.DataFrame()


def primary_config(df: pd.DataFrame, yearly: pd.DataFrame | None = None) -> str:
    """The configuration with the most test years (IFS+GEFS first on ties): while the IFS
    extraction is incomplete, the long GEFS sample is the informative one."""
    present = [c for c in PRIMARY if c in set(df["config"])] + sorted(set(df["config"]) - set(PRIMARY))
    if yearly is not None and len(yearly):
        n = yearly.groupby("config")["test_year"].nunique()
        return max(present, key=lambda c: (n.get(c, 0), -present.index(c)))
    return present[0]


def _title(fig, text, y=1.03):
    fig.suptitle(text, x=0.02, ha="left", y=y, color=INK2, fontsize=9.5)


def _legend(fig, levels, ncol=None):
    h = [plt.Line2D([], [], color=C[lv], marker="o", lw=2, ms=6, label=LABEL[lv]) for lv in levels]
    fig.legend(handles=h, loc="upper right", ncol=ncol or len(h), fontsize=8.5, bbox_to_anchor=(1.0, 1.0))


# --------------------------------------------------------------------------- ladder (headline)
def ladder(sc: pd.DataFrame, out: Path, config: str) -> None:
    d = sc[(sc["config"] == config) & sc["block"].eq("all")]
    sites = sorted(d["site"].unique())
    prods = [("xw", "CRPSS, best-axis gust crosswind"), ("E3", "BSS, AIP wind criterion E3")]
    fig, axes = plt.subplots(len(prods), len(sites), figsize=(4.4 * len(sites), 3.0 * len(prods)), sharey="row", squeeze=False)
    for i, (p, lab) in enumerate(prods):
        for j, site in enumerate(sites):
            ax = axes[i, j]
            ax.axhline(0, color=INK2, lw=0.8)
            g = d[(d["site"] == site) & (d["product"] == p)].set_index("level")
            for k, lv in enumerate(LADDER):
                if lv not in g.index:
                    continue
                r = g.loc[lv]
                ax.errorbar([k], [r.skill_clim], yerr=[[r.skill_clim - r.skill_clim_lo], [r.skill_clim_hi - r.skill_clim]],
                            fmt="o", color=C[lv], ms=7, elinewidth=1.4, mec=SURF, mew=1)
                ax.annotate(f"{r.skill_clim:+.2f}", (k, r.skill_clim_hi), textcoords="offset points", xytext=(0, 4),
                            ha="center", fontsize=8, color=INK)
            ax.set_xticks(range(len(LADDER)), [SHORT[lv] for lv in LADDER], fontsize=8)
            ax.set_title(f"{site}: {lab}", loc="left", fontsize=9.5)
            if j == 0:
                ax.set_ylabel("skill vs climatology")
    _title(fig, f"Ladder of levels on identical cases ({config}, lead 9-72 h, 95 % block-bootstrap intervals)")
    fig.tight_layout()
    _save(fig, out)


# --------------------------------------------------------------------------- CRPSS by lead
def by_lead(sc: pd.DataFrame, out: Path, config: str, levels=("L0", "L1", "L1c", "L2")) -> None:
    d = sc[(sc["config"] == config) & ~sc["block"].eq("all") & sc["product"].isin(["xw", "E3"])]
    sites = sorted(d["site"].unique())
    fig, axes = plt.subplots(2, len(sites), figsize=(4.4 * len(sites), 5.6), sharex=True, squeeze=False)
    x = np.arange(len(BLOCKS))
    for i, p in enumerate(("xw", "E3")):
        for j, site in enumerate(sites):
            ax = axes[i, j]
            ax.axhline(0, color=INK2, lw=0.8)
            for k, lv in enumerate(levels):
                g = d[(d["site"] == site) & (d["product"] == p) & (d["level"] == lv)].set_index("block").reindex(BLOCKS)
                y = g["skill_clim"].to_numpy(float)
                ax.errorbar(x + (k - 1.5) * 0.1, y, yerr=[y - g["skill_clim_lo"], g["skill_clim_hi"] - y], fmt="o-",
                            color=C[lv], lw=2, ms=5, elinewidth=1.1, mec=SURF, mew=1)
            ax.set_xticks(x, ["9-24 h", "24-48 h", "48-72 h"])
            ax.set_title(f"{site}: {'CRPSS gust crosswind' if p == 'xw' else 'BSS E3'}", loc="left")
            if j == 0:
                ax.set_ylabel("skill vs climatology")
    _legend(fig, levels)
    _title(fig, f"Skill by lead block ({config}; 95 % intervals)", y=1.05)
    fig.tight_layout()
    _save(fig, out)


# --------------------------------------------------------------------------- PIT and tails
def pit_histograms(pit: pd.DataFrame, out: Path, config: str, levels=("L0", "L1", "L2")) -> None:
    d = pit[(pit["config"] == config) & (pit["product"] == "xw")]
    sites = sorted(d["site"].unique())
    fig, axes = plt.subplots(len(sites), len(levels), figsize=(2.9 * len(levels), 2.5 * len(sites)), sharey="row", squeeze=False)
    bins = [f"bin{i}" for i in range(10)]
    for i, site in enumerate(sites):
        for j, lv in enumerate(levels):
            ax = axes[i, j]
            r = d[(d["site"] == site) & (d["level"] == lv)]
            if r.empty:
                continue
            h = r[bins].to_numpy(float)[0]
            ax.bar(np.arange(10) / 10 + 0.05, h / h.sum() * 10, width=0.1 - 0.012, color=C[lv])
            ax.axhline(1, color=INK2, lw=1, ls="--")
            ax.set_xlim(0, 1)
            ax.set_title(f"{site}: {LABEL[lv]}", loc="left", fontsize=9)
            if j == 0:
                ax.set_ylabel("density / uniform")
            if i == len(sites) - 1:
                ax.set_xlabel("PIT")
    _title(fig, f"PIT, best-axis gust crosswind ({config}; flat = calibrated, U = too narrow, hump = too wide)", y=1.02)
    fig.tight_layout()
    _save(fig, out)


def tails(t: pd.DataFrame, out: Path, config: str) -> None:
    d = t[(t["config"] == config) & (t["product"] == "xw")]
    sites = sorted(d["site"].unique())
    stats = [("cover80", "inside central 80 %", 0.80), ("exceed95", "above predicted p95", 0.05),
             ("exceed99", "above predicted p99", 0.01)]
    fig, axes = plt.subplots(len(sites), 3, figsize=(12, 2.9 * len(sites)), squeeze=False)
    for i, site in enumerate(sites):
        g = d[d["site"] == site].set_index("level")
        for j, (k, lab, exp) in enumerate(stats):
            ax = axes[i, j]
            ax.axhline(exp, color=INK2, lw=1, ls="--")
            for n, lv in enumerate(LADDER):
                if lv not in g.index:
                    continue
                r = g.loc[lv]
                ax.errorbar([n], [r[k]], yerr=[[r[k] - r[f"{k}_lo"]], [r[f"{k}_hi"] - r[k]]], fmt="o", color=C[lv], ms=7,
                            elinewidth=1.4, mec=SURF, mew=1)
            ax.set_xticks(range(len(LADDER)), [SHORT[lv] for lv in LADDER], fontsize=8)
            ax.set_title(f"{site}: {lab} (expected {exp:.0%})", loc="left", fontsize=9.5)
            ax.yaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1.0, decimals=0))
    _title(fig, f"Tail calibration, best-axis gust crosswind ({config}; dashed = calibrated value)")
    fig.tight_layout()
    _save(fig, out)


def reliability(rel: pd.DataFrame, out: Path, config: str, events=("E3", "E2_20"), levels=("L0", "L1", "L2")) -> None:
    d = rel[rel["config"] == config]
    sites = sorted(d["site"].unique())
    fig, axes = plt.subplots(len(events), len(sites), figsize=(4.3 * len(sites), 4.0 * len(events)), squeeze=False)
    for i, e in enumerate(events):
        for j, site in enumerate(sites):
            ax = axes[i, j]
            ax.plot([0, 1], [0, 1], color=INK2, lw=0.8)
            for lv in levels:
                t = d[(d["site"] == site) & (d["event"] == e) & (d["level"] == lv)].sort_values("p")
                ax.plot(t["p"], t["recalibrated"], "-", color=C[lv], lw=2)
            ax.set_xlim(0, 1)
            ax.set_ylim(0, 1)
            ax.set_aspect("equal")
            ax.set_title(f"{site}: {'E3' if e == 'E3' else 'gust crosswind >= 20 kt'}", loc="left")
            ax.set_xlabel("forecast probability")
            if j == 0:
                ax.set_ylabel("CORP recalibrated probability")
    _legend(fig, levels)
    _title(fig, f"CORP reliability diagrams (isotonic recalibration, no binning; {config}, test years)", y=1.04)
    fig.tight_layout()
    _save(fig, out)


README_TEXT = {
    "en": {"title": "Do the probabilities mean what they say? Runway wind, test years {y0}-{y1}",
           "sites": {"LEMD": "Madrid-Barajas", "LEMG": "Málaga"}, "x": "Forecast probability", "y": "Observed frequency",
           "diag": "perfect calibration",
           "levels": {"L0": "Raw ensemble", "L1": "Post-processed (logistic / EMOS)", "L2": "Post-processed (neural network)"}},
    "es": {"title": "¿Significan las probabilidades lo que dicen? Viento en pista, años de test {y0}-{y1}",
           "sites": {"LEMD": "Madrid-Barajas", "LEMG": "Málaga"}, "x": "Probabilidad pronosticada", "y": "Frecuencia observada",
           "diag": "calibración perfecta",
           "levels": {"L0": "Conjunto bruto", "L1": "Post-procesado (logística / EMOS)", "L2": "Post-procesado (red neuronal)"}},
}


def reliability_readme(rel: pd.DataFrame, years: pd.DataFrame, out: Path, config: str, lang: str = "en") -> None:
    """The README version of the E3 reliability diagram: plain labels; the method (CORP, isotonic) goes in the caption."""
    t_ = README_TEXT[lang]
    d = rel[(rel["config"] == config) & (rel["event"] == "E3")]
    yrs = years[years["config"] == config]["issue_year"]
    sites = sorted(d["site"].unique())
    fig, axes = plt.subplots(1, len(sites), figsize=(4.3 * len(sites), 4.4), squeeze=False)
    for j, site in enumerate(sites):
        ax = axes[0, j]
        ax.plot([0, 1], [0, 1], color=INK2, lw=0.8)
        for lv in ("L0", "L1", "L2"):
            t = d[(d["site"] == site) & (d["level"] == lv)].sort_values("p")
            ax.plot(t["p"], t["recalibrated"], "-", color=C[lv], lw=2)
        ax.set_xlim(0, 1)
        ax.set_ylim(0, 1)
        ax.set_aspect("equal")
        ax.set_title(t_["sites"].get(site, site), loc="left")
        ax.set_xlabel(t_["x"])
        if j == 0:
            ax.set_ylabel(t_["y"])
    h = [plt.Line2D([], [], color=C[lv], marker="o", lw=2, ms=6, label=t_["levels"][lv]) for lv in ("L0", "L1", "L2")]
    h.append(plt.Line2D([], [], color=INK2, lw=0.8, label=t_["diag"]))  # the diagonal, named in the legend so no label covers a curve
    fig.legend(handles=h, loc="upper center", ncol=4, fontsize=8.5, bbox_to_anchor=(0.5, 0.0), frameon=False)
    fig.suptitle(t_["title"].format(y0=int(yrs.min()), y1=int(yrs.max())), x=0.02, ha="left", y=1.02, fontsize=11)
    fig.tight_layout()
    _save(fig, out)


# --------------------------------------------------------------------------- learning
def learning(monthly: pd.DataFrame, curve: pd.DataFrame, step: pd.DataFrame, out: Path, config: str) -> None:
    d = monthly[monthly["config"] == config]
    sites = sorted(d["site"].unique())
    series = [("L2 frozen (trained to the year before the first test year)", "L2 frozen in 2021", SERIES[0]),
              ("L2 yearly refit", "L2 refitted yearly", SERIES[1]), ("L2 monthly refit", "L2 refitted monthly", SERIES[2])]
    fig, axes = plt.subplots(len(sites), 1, figsize=(9.5, 2.9 * len(sites)), sharex=True, squeeze=False)
    for i, site in enumerate(sites):
        ax = axes[i, 0]
        g = d[d["site"] == site].sort_values("month")
        x = pd.to_datetime(g["month"])
        ax.axhline(0, color=INK2, lw=0.8)
        for col, lab, colr in series:
            if col in g:
                ax.plot(x, g[col].rolling(3, min_periods=1).mean(), color=colr, lw=2, label=lab)
        ax.set_title(f"{site}: monthly CRPSS vs raw ensemble, gust crosswind (3-month running mean)", loc="left")
        ax.set_ylabel("CRPSS vs L0")
        if i == 0:
            ax.legend(loc="lower left", fontsize=8.5, ncol=3)
    _title(fig, f"Does it learn? Frozen vs refitted network ({config})")
    fig.tight_layout()
    _save(fig, out / "phase2_learning.png")

    if len(curve):
        c = curve[curve["config"] == config]
        fig, axes = plt.subplots(1, 2, figsize=(9.5, 3.2))
        for k, (col, lab) in enumerate((("crpss_xw_vs_L0", "CRPSS gust crosswind vs L0"), ("bss_E3_vs_clim", "BSS E3 vs climatology"))):
            ax = axes[k]
            for n, site in enumerate(sorted(c["site"].unique())):
                g = c[c["site"] == site].sort_values("history_days")
                ax.plot(g["history_days"] / 365.25, g[col], "-o", color=SERIES[n], lw=2, ms=5, mec=SURF, label=site)
                ax.annotate(site, (g["history_days"].iloc[-1] / 365.25, g[col].iloc[-1]), textcoords="offset points",
                            xytext=(6, 0), va="center", fontsize=8.5, color=INK)
                bad = g[g[col].isna()]
                for _, r in bad.iterrows():  # surfaced, not hidden: a fit whose output could not be scored
                    ax.annotate(f"{site}: no valid score\n({int(r.get('n_invalid', 0))} cases)", (r.history_days / 365.25, 0),
                                xycoords=("data", "axes fraction"), xytext=(0, 4), textcoords="offset points",
                                ha="center", fontsize=7.5, color=SERIES[n])
            ax.set_xscale("log")
            ax.set_xticks([0.25, 0.5, 1, 2, 3, 4, 5], ["3 m", "6 m", "1 y", "2 y", "3 y", "4 y", "5 y"])
            ax.set_xlabel("history used for training")
            ax.set_title(lab, loc="left")
        axes[0].legend(fontsize=8.5)
        _title(fig, f"Learning curve: skill in the last test year vs length of history ({config})")
        fig.tight_layout()
        _save(fig, out / "phase2_learning_curve.png")

    if len(step):
        fig, ax = plt.subplots(figsize=(8, 3.4))
        ax.axhline(0, color=INK2, lw=0.8)
        for n, (w, g) in enumerate(step.groupby("window_days")):
            g = g.sort_values("day")
            y = g.set_index("day")["rel_location_error"].rolling(7, min_periods=1).mean()
            ax.plot(y.index, y.to_numpy(), color=SERIES[n % len(SERIES)], lw=2)
            ax.annotate(f"N = {int(w)} d", (y.index[-1], y.iloc[-1]), textcoords="offset points", xytext=(4, 0),
                        va="center", fontsize=8.5, color=INK)
        ax.set_xlabel("days after a synthetic +20 % step in every member")
        ax.set_ylabel("relative location error\n(7-day mean)")
        ax.set_title("EMOS step response: how fast the daily refit absorbs a model change", loc="left")
        fig.tight_layout()
        _save(fig, out / "phase2_step_response.png")


def importance(imp: pd.DataFrame, out: Path, config: str) -> None:
    d = imp[imp["config"] == config]
    if d.empty:
        return
    g = d.groupby("group")[["d_crps_xw", "d_bs_E3"]].mean()
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.6), sharey=True)
    order = g["d_crps_xw"].sort_values().index
    for k, (col, lab) in enumerate((("d_crps_xw", "CRPS gust crosswind (kt)"), ("d_bs_E3", "Brier score E3"))):
        ax = axes[k]
        ax.barh(range(len(order)), g.loc[order, col], color=C["L2"], height=0.7)
        ax.set_yticks(range(len(order)), order)
        ax.set_title(f"Increase of {lab}", loc="left")
        ax.axvline(0, color=INK2, lw=0.8)
    _title(fig, f"What the network uses: permutation importance of input groups ({config}, test years)")
    fig.tight_layout()
    _save(fig, out)


def aifs(a: pd.DataFrame, out: Path) -> None:
    d = a[a["event"] == "E3"] if len(a) else a
    if d.empty:
        return
    pairs = [("B", "R", "B - R: AIFS (primary)"), ("C0", "R", "C - R: placebo"), ("R", "A", "R - A: recalibration"),
             ("B", "A", "B - A: total")]
    sites = ["both"] + sorted(s for s in d["site"].unique() if s != "both")
    fig, axes = plt.subplots(1, len(sites), figsize=(3.8 * len(sites), 3.2), sharey=True, squeeze=False)
    for j, site in enumerate(sites):
        ax = axes[0, j]
        ax.axhline(0, color=INK2, lw=0.8)
        for k, (pa, pb, lab) in enumerate(pairs):
            r = d[(d["site"] == site) & (d["a"] == pa) & (d["b"] == pb)]
            if r.empty:
                continue
            r = r.iloc[0]
            ax.errorbar([k], [r.d], yerr=[[r.d - r.d_lo], [r.d_hi - r.d]], fmt="o", color=INK2 if pa.startswith("C") else SERIES[0],
                        ms=7, elinewidth=1.4, mec=SURF, mew=1)
        ax.set_xticks(range(len(pairs)), [p[2] for p in pairs], rotation=25, ha="right", fontsize=8)
        ax.set_title("both airports (primary)" if site == "both" else site, loc="left")
        if j == 0:
            ax.set_ylabel("difference in Brier score, E3")
    _title(fig, "AIFS contribution: nested stacking with placebo donors, monthly walk-forward (negative = better)")
    fig.tight_layout()
    _save(fig, out)


def make_all(res: Path, img: Path) -> None:
    sc = _read(res, "scores.csv")
    if sc.empty:
        return
    config = primary_config(sc, _read(res, "yearly.csv"))
    ladder(sc, img / "phase2_ladder.png", config)
    by_lead(sc, img / "phase2_crpss_by_lead.png", config)
    pit_histograms(_read(res, "pit.csv"), img / "phase2_pit.png", config)
    tails(_read(res, "tails.csv"), img / "phase2_tails.png", config)
    reliability(_read(res, "reliability.csv"), img / "phase2_reliability.png", config)
    reliability(_read(res, "reliability.csv"), img / "phase2_reliability_e3.png", config, events=("E3",))  # README
    for lang, suffix in (("en", ""), ("es", ".es")):  # README front page
        reliability_readme(_read(res, "reliability.csv"), _read(res, "cases_by_year.csv"), img / f"phase2_reliability_readme{suffix}.png",
                           config, lang)
    learning(_read(res, "learning_monthly.csv"), _read(res, "learning_curve.csv"), _read(res, "emos_step_response.csv"),
             img, config)
    importance(_read(res, "permutation_importance.csv"), img / "phase2_importance.png", config)
    aifs(_read(res, "aifs_contribution.csv"), img / "phase2_aifs.png")
    (img / "phase2_bss.png").unlink(missing_ok=True)  # superseded by phase2_ladder.png


if __name__ == "__main__":
    repo = Path(__file__).resolve().parent.parent
    make_all(repo / "results" / "phase2", repo / "docs" / "img")

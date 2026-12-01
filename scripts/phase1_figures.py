"""Figures for phase 1 (called by phase1_crosswind.py). Static PNGs for the README."""
from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from awr.crosswind import events_from_quantities, in_config_window  # noqa: E402

# Reference palette (dataviz skill, light mode); slots 1-3 validate all-pairs.
INK, INK2, GRID, SURF = "#191919", "#666666", "#e4e4e4", "#ffffff"
C = {"pool": "#257de0", "ifs": "#f47230", "gefs": "#00b894", "aifs": "#6a4ce2"}
LABEL = {"ifs_raw": "IFS ENS (raw)", "gefs_raw": "GEFS (raw)", "aifs_raw": "AIFS ENS (raw)",
         "pool_raw": "Pooled (raw)", "pool_cor": "Pooled (corrected)", "gefs_cor": "GEFS (corrected)",
         "ref_pers": "Persistence (06 UTC obs.)"}
MIN_LEAD = 9
EVENT_TITLE = {"E1_15": "Sustained crosswind >= 15 kt", "E1_20": "Sustained crosswind >= 20 kt",
               "E2_20": "Best-axis gust crosswind >= 20 kt",
               "E3": "AIP wind limit for the preferential configuration exceeded (E3)",
               "E3b": "Change may be considered (E3b)"}

SHORT = {"E1_15": "crosswind >= 15 kt", "E1_20": "crosswind >= 20 kt", "E2_20": "best-axis gust crosswind >= 20 kt",
         "E3": "AIP wind limit exceeded (E3)", "E3b": "change may be considered (E3b)"}
MIN_EVENTS = 20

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


# --------------------------------------------------------------------------- reliability
def reliability(rel: pd.DataFrame, out: Path, events=("E2_20", "E3"), min_n: int = 10, show_pool: bool = True) -> None:
    sites = [s for s in ("LEMD", "LEMG") if s in set(rel["site"])]
    fig = plt.figure(figsize=(5.4 * len(events), 6.0 * len(sites)))
    outer = fig.add_gridspec(len(sites), len(events), hspace=0.42, wspace=0.25)
    handles = None
    for i, site in enumerate(sites):
        for j, e in enumerate(events):
            inner = outer[i, j].subgridspec(2, 1, height_ratios=[3, 1], hspace=0.08)
            ax = fig.add_subplot(inner[0])
            axh = fig.add_subplot(inner[1], sharex=ax)
            sub = rel[(rel["site"] == site) & (rel["event"] == e) & (rel["sample"] == "common") & (rel["block"] == "all")]
            ax.plot([0, 1], [0, 1], color=INK2, lw=0.8)
            n_tot = n_ev = 0
            for k, (sysname, mk, fill) in enumerate([("pool_raw", "o", True), ("pool_cor", "s", False)] if show_pool else []):
                t = sub[sub["system"] == sysname].sort_values("bin_lo")
                if t.empty:
                    continue
                n_tot = int(t["n"].sum())
                n_ev = int(round((t["o_freq"].fillna(0) * t["n"]).sum()))
                good = t["n"] >= min_n
                ax.plot(t.loc[good, "p_mean"], t.loc[good, "o_freq"], "-", color=C["pool"], lw=1.8 if fill else 1.2,
                        alpha=1 if fill else 0.8, marker=mk, ms=6, mfc=C["pool"] if fill else SURF, mec=C["pool"],
                        label=LABEL[sysname])
                w = 0.04
                nz = t["n"] > 0
                axh.bar(t.loc[nz, "bin_lo"] + 0.05 + (k - 0.5) * w, t.loc[nz, "n"], width=w, color=C["pool"],
                        alpha=1 if fill else 0.4, log=True)
            g = rel[(rel["site"] == site) & (rel["event"] == e) & (rel["sample"] == "gefs_long") & (rel["block"] == "all")]
            for sysname, mk, fill in [("gefs_raw", "D", True), ("gefs_cor", "D", False)]:
                t = g[g["system"] == sysname].sort_values("bin_lo")
                if t.empty:
                    continue
                good = t["n"] >= min_n
                ng, eg = int(t["n"].sum()), int(round((t["o_freq"].fillna(0) * t["n"]).sum()))
                ax.plot(t.loc[good, "p_mean"], t.loc[good, "o_freq"], "-", color=C["gefs"], lw=1.4 if fill else 1.0,
                        alpha=0.9, marker=mk, ms=4.5, mfc=C["gefs"] if fill else SURF, mec=C["gefs"],
                        label=f"GEFS alone, all runs since 2020-10 ({'raw' if fill else 'corrected'})")
                if fill and not show_pool:
                    n_tot, n_ev = ng, eg
                    w = 0.04
                    axh.bar(t.loc[t["n"] > 0, "bin_lo"] + 0.05, t.loc[t["n"] > 0, "n"], width=w, color=C["gefs"], log=True)
                if fill and show_pool:
                    ax.text(0.98, 0.03, f"GEFS long sample: {ng:,} cases, {eg:,} events", ha="right", va="bottom",
                            transform=ax.transAxes, fontsize=8, color=INK2)
            if n_tot:
                ax.axhline(n_ev / n_tot, color=INK2, lw=0.6, alpha=0.5, zorder=0)
            ax.set_xlim(0, 1)
            ax.set_ylim(0, 1)
            short = {"E2_20": "best-axis gust crosswind >= 20 kt", "E3": "AIP wind limit exceeded (E3)",
                     "E1_20": "crosswind >= 20 kt", "E3b": "change may be considered (E3b)"}[e]
            ax.set_title(f"{site} · {short}\n{n_tot:,} cases, {n_ev:,} events", loc="left")
            ax.tick_params(labelbottom=False)
            if j == 0:
                ax.set_ylabel("Observed frequency")
                axh.set_ylabel("Cases (log)")
            axh.set_xlabel("Forecast probability")
            axh.grid(axis="x", visible=False)
            handles = ax.get_legend_handles_labels()
    if handles:
        fig.legend(*handles, loc="upper right", ncol=2, bbox_to_anchor=(0.98, 0.975), fontsize=8.5)
    head = ("Pooled IFS+GEFS on the common sample (counts below each panel);\nGEFS alone on its longer sample."
            if show_pool else "GEFS alone, all runs (counts below each panel); the multi-model common sample\nis not "
            "reportable yet (too few bootstrap blocks) and is not shown.")
    fig.suptitle(f"Reliability, lead {MIN_LEAD}-72 h. {head} Bins with < {min_n} cases not plotted; grey line = base rate.", x=0.06, ha="left", y=1.0, color=INK2, fontsize=9.5,
                 fontweight="normal")
    _save(fig, out)


# --------------------------------------------------------------------------- BSS by lead
def _systems_for(sample: str):
    if sample == "common":
        return [("ifs_raw", C["ifs"], "o", True), ("gefs_raw", C["gefs"], "D", True),
                ("pool_raw", C["pool"], "s", True), ("pool_cor", C["pool"], "s", False), ("ref_pers", INK2, "^", False)]
    return [("gefs_raw", C["gefs"], "D", True), ("gefs_cor", C["gefs"], "D", False), ("ref_pers", INK2, "^", False)]


def _lead_panel(ax, metrics, site, e, sample, xb, block_label, systems):
    sub = metrics[(metrics["site"] == site) & (metrics["event"] == e) & (metrics["sample"] == sample)]
    ax.axhline(0, color=INK2, lw=0.8)
    lo_all = []
    k0 = (len(systems) - 1) / 2
    for k, (sysname, col, mk, fill) in enumerate(systems):
        t = sub[sub["system"] == sysname].set_index("block").reindex(xb)
        x = np.arange(len(xb)) + (k - k0) * 0.14
        y, lo, hi = t["bss"].to_numpy(float), t["bss_lo"].to_numpy(float), t["bss_hi"].to_numpy(float)
        rep = t["reportable"].fillna(False).to_numpy(bool)
        y, lo, hi = (np.where(rep, a, np.nan) for a in (y, lo, hi))
        lo_all += list(lo[np.isfinite(lo)])
        ax.errorbar(x, y, yerr=[y - lo, hi - y], fmt=mk, color=col, mfc=col if fill else SURF, mec=col,
                    ms=6, lw=1.2, capsize=0, label=LABEL[sysname])
    ref = systems[0][0]
    ev = sub[sub["system"] == ref].set_index("block").reindex(xb)
    if not ev["reportable"].fillna(False).astype(bool).any():
        ax.text(0.5, 0.55, "not reportable:\ntoo few events or bootstrap blocks", ha="center", va="center",
                transform=ax.transAxes, color=INK2, fontsize=9)
    ax.set_xticks(np.arange(len(xb)))
    ax.set_xticklabels([f"{block_label.get(b, b)} h\n{int(n) if np.isfinite(n) else 0} ev." for b, n in zip(xb, ev["n_events"])])
    ax.set_ylim(max(-1.0, min(lo_all + [0]) - 0.05), 1.0)
    ax.grid(axis="x", visible=False)


def bss_by_lead(metrics: pd.DataFrame, out: Path, blocks, events=("E2_20", "E3", "E3b"), sample="common",
                block_label=None) -> None:
    block_label = block_label or {}
    sites = [s for s in ("LEMD", "LEMG") if s in set(metrics["site"])]
    systems = _systems_for(sample)
    fig, axes = plt.subplots(len(sites), len(events), figsize=(4.1 * len(events), 3.5 * len(sites)), squeeze=False)
    xb = list(blocks)
    for i, site in enumerate(sites):
        for j, e in enumerate(events):
            ax = axes[i, j]
            _lead_panel(ax, metrics, site, e, sample, xb, block_label, systems)
            ax.set_title(f"{site} · {SHORT[e]}", loc="left")
            if j == 0:
                ax.set_ylabel("BSS vs walk-forward climatology")
    fig.tight_layout(rect=(0, 0, 1, 0.93))
    fig.legend(*axes[0, 0].get_legend_handles_labels(), loc="upper right", ncol=len(systems), bbox_to_anchor=(0.99, 0.985))
    what = "same cases for every system" if sample == "common" else "GEFS alone, all runs since 2020-10"
    fig.suptitle(f"Brier skill score by nominal lead (from 00 UTC), 95% block-bootstrap intervals\n({what}; "
                 "y-axis cut at -1)", x=0.02, ha="left", y=0.995, color=INK2, fontsize=9.5)
    _save(fig, out)


def headline(metrics: pd.DataFrame, rel: pd.DataFrame, out: Path, blocks, primary: dict, block_label=None,
             event="E3", min_n: int = 10) -> None:
    """Front-page figure: the declared primary result per airport (BSS of E3 by lead with
    persistence, and the reliability of the corrected primary system)."""
    block_label = block_label or {}
    sites = [s for s in ("LEMD", "LEMG") if s in primary]
    fig, axes = plt.subplots(len(sites), 2, figsize=(10.5, 3.6 * len(sites)), squeeze=False,
                             gridspec_kw={"width_ratios": [1.35, 1]})
    for i, site in enumerate(sites):
        samp = primary[site]["sample"]
        systems = _systems_for(samp)
        if samp == "common":
            systems = [x for x in systems if x[0] in ("pool_raw", "pool_cor", "ref_pers")]
        ax = axes[i, 0]
        _lead_panel(ax, metrics, site, event, samp, list(blocks), block_label, systems)
        ax.set_ylabel("BSS vs walk-forward climatology")
        ax.set_title(f"{site} · {SHORT[event]} · skill by lead", loc="left")
        ax.legend(loc="upper right", fontsize=8, ncol=1)
        ax2 = axes[i, 1]
        cor = "pool_cor" if samp == "common" else "gefs_cor"
        col = C["pool"] if samp == "common" else C["gefs"]
        t = rel[(rel["site"] == site) & (rel["event"] == event) & (rel["sample"] == samp) & (rel["block"] == "all")
                & (rel["system"] == cor)].sort_values("bin_lo")
        ax2.plot([0, 1], [0, 1], color=INK2, lw=0.8)
        good = t["n"] >= min_n
        ax2.plot(t.loc[good, "p_mean"], t.loc[good, "o_freq"], "-", color=col, lw=2, marker="o", ms=6, mfc=SURF, mec=col)
        n_tot = int(t["n"].sum())
        n_ev = int(round((t["o_freq"].fillna(0) * t["n"]).sum()))
        if n_tot:
            ax2.axhline(n_ev / n_tot, color=INK2, lw=0.6, alpha=0.5, zorder=0)
        ax2.set_xlim(0, 1)
        ax2.set_ylim(0, 1)
        ax2.set_xlabel("Forecast probability")
        ax2.set_ylabel("Observed frequency")
        ax2.set_title(f"{site} · reliability, {LABEL[cor]}\n{n_tot:,} cases, {n_ev:,} events", loc="left")
    fig.suptitle(f"Primary result: P(E3, AIP wind limit for the preferential configuration exceeded), leads "
                 f"{MIN_LEAD}-72 h from 00 UTC.\nBars = 95% block-bootstrap intervals; reliability bins with < {min_n} "
                 "cases not plotted; grey line = base rate.", x=0.01, ha="left", y=1.02, color=INK2, fontsize=9.5)
    fig.tight_layout()
    _save(fig, out)


# --------------------------------------------------------------------------- economic value
def economic_value(val: pd.DataFrame, out: Path, site="LEMD", event="E3", block="all", sample="common") -> None:
    sub = val[(val["site"] == site) & (val["event"] == event) & (val["block"] == block) & (val["sample"] == sample)]
    if sub.empty:
        return
    fig, ax = plt.subplots(figsize=(9.6, 4.4))
    ax.axhline(0, color=INK2, lw=0.8)
    lines = ([("ifs_raw", C["ifs"], "-", 1.4), ("gefs_raw", C["gefs"], "-", 1.4), ("pool_raw", C["pool"], "--", 1.4),
              ("pool_cor", C["pool"], "-", 2.0)] if sample == "common"
             else [("gefs_raw", C["gefs"], "--", 1.4), ("gefs_cor", C["gefs"], "-", 2.0)])
    for sysname, col, ls, lw in lines:
        t = sub[sub["system"] == sysname].sort_values("alpha")
        ax.plot(t["alpha"], t["v_at_alpha"], ls, color=col, lw=lw, label=LABEL[sysname])
    best = lines[-1][0]
    env = sub[sub["system"] == best].sort_values("alpha")
    ax.plot(env["alpha"], env["v_envelope"], ":", color=lines[-1][1], lw=1.2, label=f"{LABEL[best]}, best threshold in hindsight")
    ax.set_xlim(0, 1)
    ax.set_ylim(-0.5, 1)
    ax.set_xlabel("Cost/loss ratio C/L of the user (protect if P >= C/L)")
    ax.set_ylabel("Relative economic value")
    ax.set_title(f"{site} · E3, AIP wind limit exceeded · relative economic value (Richardson 2000), lead {MIN_LEAD}-72 h",
                 loc="left")
    ax.legend(loc="upper left", bbox_to_anchor=(1.01, 1.0), fontsize=8.5)
    _save(fig, out)


# --------------------------------------------------------------------------- case study
def case_study(cs: dict, out: Path) -> None:
    site, init = cs["site"], cs["init"]
    mem = cs["members"]
    fig, (ax, ax2) = plt.subplots(2, 1, figsize=(9.5, 6.6), sharex=True, gridspec_kw={"height_ratios": [2.2, 1]})
    # (a) pooled IFS+GEFS member best-axis gust crosswind
    vals, times = [], None
    for m in ("ifs", "gefs"):
        if m not in mem:
            continue
        cases, q = mem[m]
        vals.append(q["xw_g"])
        times = pd.DatetimeIndex(cases["valid_time"]).tz_convert("UTC").tz_localize(None)
    if not vals:
        return
    pool = np.concatenate(vals, axis=1)
    qs = np.nanpercentile(pool, [5, 25, 50, 75, 95], axis=1)
    ax.fill_between(times, qs[0], qs[4], color=C["pool"], alpha=0.15, lw=0, label="Ensemble 5-95%")
    ax.fill_between(times, qs[1], qs[3], color=C["pool"], alpha=0.35, lw=0, label="Ensemble 25-75%")
    ax.plot(times, qs[2], color=C["pool"], lw=1.8, label="Ensemble median")
    rep = cs["reports"]
    rt = pd.DatetimeIndex(rep["valid"]).tz_localize(None)
    ax.plot(rt, rep["xw_g"], "o", ms=3.2, color=INK, label="METAR best-axis gust crosswind (each report)")
    ax.axhline(20, color=INK2, lw=0.9)
    ax.text(times[0], 20.4, "20 kt", color=INK2, fontsize=8.5, va="bottom")
    ax.set_ylabel("Best-axis gust crosswind (kt)")
    n_m = pool.shape[1]
    title = f"{site} · run of {init:%Y-%m-%d} 00 UTC, IFS ENS + GEFS ({n_m} members, raw) vs METAR"
    if cs.get("chosen_by") == "forecast":
        title += (f"\nCase chosen by the FORECAST: highest P(E3) = {cs['p_max']:.2f} at {cs['peak_time']:%Y-%m-%d %H} UTC; "
                  f"observed: {'yes' if cs['observed'] else 'no (false alarm)'}")
    else:
        title += "\nCase chosen by the OBSERVATION: highest observed best-axis gust crosswind"
    ax.set_title(title, loc="left")
    ax.legend(loc="upper left", fontsize=8.5, ncol=2)
    # (b) probabilities of E2_20 and E3 from the pooled members, with the observed outcome
    k = {"E2_20": 0, "E3": 0}
    nn = 0
    for m in ("ifs", "gefs"):
        if m not in mem:
            continue
        cases, q = mem[m]
        mask = in_config_window(cases["valid_time"].to_numpy(), site)[:, None]
        ev = events_from_quantities(q, site, cfg_mask=mask)
        for e in k:
            k[e] = k[e] + np.nansum(ev[e], axis=1)
        nn = nn + np.isfinite(ev["E3"]).sum(axis=1)
    p_e2 = k["E2_20"] / pool.shape[1]
    with np.errstate(all="ignore"):
        p_e3 = np.where(nn > 0, k["E3"] / np.maximum(nn, 1), np.nan)
    ax2.step(times, p_e2, where="mid", color=C["pool"], lw=1.8, label="P(best-axis gust crosswind >= 20 kt)")
    ax2.step(times, p_e3, where="mid", color=C["ifs"], lw=1.8, label="P(E3: AIP wind limit exceeded)")
    obs = cs["obs"]
    ot = pd.DatetimeIndex(obs["valid_time"]).tz_localize(None)
    ax2.plot(ot, obs["E2_20"], "|", color=C["pool"], ms=9, mew=2, label="observed (1 = yes, 0 = no)")
    ax2.plot(ot, obs["E3"], "x", color=C["ifs"], ms=5, mew=1.4, label="observed (1 = yes, 0 = no)")
    ax2.set_ylim(-0.08, 1.55)
    ax2.set_yticks([0, 0.25, 0.5, 0.75, 1.0])
    ax2.set_ylabel("Probability")
    ax2.set_xlabel("Valid time (UTC); E3 only 07-23 local time")
    ax2.legend(loc="upper left", fontsize=8, ncol=2)
    fig.autofmt_xdate()
    fig.tight_layout()
    _save(fig, out)


def metar_drift(yearly: pd.DataFrame, out: Path) -> None:
    """Yearly METAR statistics per airport; shaded = years rebuilt from NOAA ISD by IEM."""
    panels = [("mean_sknt", "Mean wind (kt)", 1), ("share_le2kt", "Reports with wind <= 2 kt (%)", 100),
              ("share_gust_group", "Reports with a gust group (%)", 100), ("rate_E3", "E3 frequency (%)", 100)]
    fig, axes = plt.subplots(1, len(panels), figsize=(13, 3.2), sharex=True)
    for ax, (col, title, k) in zip(axes, panels):
        for site, colr, mk in (("LEMD", C["pool"], "o"), ("LEMG", C["ifs"], "s")):
            t = yearly[(yearly["site"] == site) & (yearly["year"] < pd.Timestamp.now().year)]
            ax.plot(t["year"], t[col] * k, "-", marker=mk, ms=3.5, color=colr, lw=1.5, label=site)
        isd = yearly[(yearly["site"] == "LEMD") & (yearly["share_isd_rebuilt"] > 0.5)]["year"]
        if len(isd):
            ax.axvspan(isd.min() - 0.5, isd.max() + 0.5, color=GRID, alpha=0.6, lw=0, zorder=0)
        ax.axvline(2019.5, color=INK2, lw=0.8)
        ax.set_title(title, loc="left", fontsize=9.5)
        ax.grid(axis="x", visible=False)
    axes[0].legend(loc="lower left", fontsize=8.5)
    fig.suptitle("METAR by year (complete years). Shaded: archive entries rebuilt from NOAA ISD, not original METAR "
                 "text (no VRB coding); line: start of 2020", x=0.01, ha="left", y=1.02, color=INK2, fontsize=9.5)
    fig.tight_layout()
    _save(fig, out)


def make_all(metrics, rel, val, cs, img: Path, blocks, yearly=None, cs2=None, primary=None, block_label=None) -> None:
    c = metrics[(metrics["sample"] == "common") & (metrics["system"] == "pool_raw") & (metrics["block"] == "all")
                & metrics["event"].isin(["E2_20", "E3"])]
    common_ok = bool(len(c) and c["reportable"].any())
    sample = "common" if common_ok else "gefs_long"
    if yearly is not None:
        metar_drift(yearly, img / "phase1_metar_drift.png")
    reliability(rel, img / "phase1_reliability.png", show_pool=common_ok)
    bss_by_lead(metrics, img / "phase1_bss_by_lead.png", blocks, sample=sample, block_label=block_label)
    economic_value(val, img / "phase1_value_E3_LEMD.png", sample=sample)
    if primary:
        headline(metrics, rel, img / "phase1_headline.png", blocks, primary, block_label=block_label)
    if cs:
        case_study(cs, img / "phase1_case_LEMD.png")
    if cs2:
        case_study(cs2, img / "phase1_case_forecast_LEMD.png")

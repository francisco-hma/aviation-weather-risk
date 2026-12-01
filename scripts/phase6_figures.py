"""Figures of phase 6 (ISSR / persistent contrails), drawn only from results/phase6 (and, for the track
overlay, the filtered adsb.lol points under DATA_DIR/adsb). Figures whose inputs do not exist yet (the test
metrics before ``--final``) are skipped.

    ~/.venvs/awr/bin/python scripts/phase6_figures.py
"""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "results" / "phase6"
IMG = REPO / "docs" / "img"
import sys  # noqa: E402

sys.path.insert(0, str(REPO))
from awr.config import DATA_DIR  # noqa: E402

INK, INK2, GRID, SURF = "#191919", "#666666", "#e4e4e4", "#ffffff"
COL = {
    "C": "#9a9a9a",
    "P": "#6a4ce2",
    "E0": "#257de0",
    "D": "#8a6d00",
    "Q": "#f2a600",
    "DL": "#ee7fac",
    "L1": "#f47230",
    "L2": "#00b894",
    "L3": "#0f6e56",
    "L4": "#191919",
}
NAME = {
    "C": "C climatology",
    "P": "P persistence",
    "E0": "E0 raw ensemble",
    "D": "D control, lowered threshold",
    "Q": "Q quantile mapping",
    "DL": "DL logistic on control",
    "L1": "L1 logistic (ensemble)",
    "L2": "L2 boosting",
    "L3": "L3 network",
    "L4": "L4 mean of L1-L3",
}
AIRPORTS = {"LEMD": (40.472, -3.561), "LEBL": (41.297, 2.078), "LEMG": (36.675, -4.499)}
EXTENT = (-10.0, 4.5, 35.0, 44.5)
LABEL_EXPOSURE = "modelled exposure, not observed contrails"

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


def _read(name: str) -> pd.DataFrame:
    f = OUT / name
    return pd.read_csv(f) if f.is_file() and f.stat().st_size > 1 else pd.DataFrame()


def _save(fig, name: str) -> None:
    IMG.mkdir(parents=True, exist_ok=True)
    fig.savefig(IMG / name, dpi=170, bbox_inches="tight", facecolor=SURF)
    plt.close(fig)


def _coast(ax) -> None:
    f = DATA_DIR / "naturalearth" / "ne_50m_coastline.geojson"
    if not f.is_file():
        return
    gj = json.loads(f.read_text())
    for feat in gj["features"]:
        g = feat["geometry"]
        lines = g["coordinates"] if g["type"] == "MultiLineString" else [g["coordinates"]]
        for ln in lines:
            a = np.asarray(ln)
            if (
                (a[:, 0] > EXTENT[0] - 2)
                & (a[:, 0] < EXTENT[1] + 2)
                & (a[:, 1] > EXTENT[2] - 2)
                & (a[:, 1] < EXTENT[3] + 2)
            ).any():
                ax.plot(a[:, 0], a[:, 1], color=INK, lw=0.6)


def humidity_bias() -> None:
    h = _read("humidity_hist.csv")
    if h.empty:
        return
    fig, axes = plt.subplots(1, 3, figsize=(11, 3.2), sharey=True)
    for ax, L in zip(axes, (300, 250, 200)):
        d = h[h["level_hpa"] == L]
        x = d["bin_lo"] * 100
        w = (d["bin_hi"] - d["bin_lo"]).iloc[0] * 100
        for col, lab, c in (
            ("sonde_std", "radiosonde (standard level)", INK),
            ("gefs_members", "GEFS members", COL["E0"]),
        ):
            dens = d[col] / d[col].sum() / w
            ax.step(x, dens, where="post", color=c, lw=1.6, label=lab)
        ax.axvline(100, color=COL["L1"], lw=1, ls="--")
        n_s, n_g = d["sonde_std"].sum(), d["gefs_members"].sum()
        f_s = d.loc[d["bin_lo"] >= 1.0, "sonde_std"].sum() / n_s
        f_g = d.loc[d["bin_lo"] >= 1.0, "gefs_members"].sum() / n_g
        ax.set_title(f"{L} hPa")
        ax.text(
            0.98,
            0.95,
            f"RHi >= 100 %:\nsonde {f_s:.2%}\nGEFS {f_g:.2%}",
            transform=ax.transAxes,
            ha="right",
            va="top",
            fontsize=8.5,
            color=INK2,
        )
        ax.set_xlabel("RHi (%)")
        ax.set_xlim(0, 160)
    axes[0].set_ylabel("density")
    h, lab = axes[0].get_legend_handles_labels()
    # legend in its own band below the x-axis labels (not over the middle "RHi (%)")
    fig.subplots_adjust(bottom=0.3, wspace=0.08)
    fig.legend(h, lab, loc="lower center", ncol=2, fontsize=8.5, bbox_to_anchor=(0.5, -0.02))
    fig.suptitle(
        "Humidity bias, Madrid 08221, development years 2020-10..2022 (GEFS lead 24/36 h)",
        x=0.01,
        ha="left",
        fontsize=10.5,
        color=INK,
        fontweight="bold",
    )
    _save(fig, "phase6_humidity_bias.png")


def _map(ax, m: pd.DataFrame, vt, tracks: pd.DataFrame | None, title: str):
    d = m[(m["valid_time"] == vt) & (m["level_hpa"] == 250)].copy()
    d["lon"] = np.where(d["grid_lon"] > 180, d["grid_lon"] - 360, d["grid_lon"])
    lats, lons = np.sort(d["grid_lat"].unique()), np.sort(d["lon"].unique())
    grid = d.pivot_table(index="grid_lat", columns="lon", values="p_deliv").reindex(index=lats, columns=lons)
    pc = ax.pcolormesh(lons, lats, grid.to_numpy(), cmap="Blues", vmin=0, vmax=1, shading="nearest")
    _coast(ax)
    if tracks is not None and len(tracks):
        tr = tracks[(tracks["alt_ft"] >= 31000) & (tracks["alt_ft"] <= 37000)]
        for _, g in tr.groupby("icao"):
            ax.plot(g["lon"], g["lat"], color=COL["L1"], lw=0.5, alpha=0.6)
    for k, (la, lo) in AIRPORTS.items():
        ax.plot(lo, la, "o", ms=3, color=INK)
        ax.text(lo + 0.15, la + 0.15, k, fontsize=7.5, color=INK)
    ax.set_xlim(EXTENT[0], EXTENT[1])
    ax.set_ylim(EXTENT[2], EXTENT[3])
    ax.set_aspect(1 / np.cos(np.deg2rad(40)))
    ax.set_title(title, fontsize=9.5)
    ax.grid(False)
    return pc


def _tracks(vt) -> pd.DataFrame | None:
    f = DATA_DIR / "adsb" / f"{pd.Timestamp(vt):%Y-%m-%d}_box_fl290.parquet"
    if not f.is_file():
        return None
    t = pd.read_parquet(f)
    vt = pd.Timestamp(vt)
    return t[(t["time"] >= vt - pd.Timedelta(minutes=45)) & (t["time"] <= vt + pd.Timedelta(minutes=45))]


def headline() -> None:
    corp = _read("corp_reliability.csv")
    maps, days = _read("maps_cases.csv"), _read("case_days.csv")
    summ = json.loads((OUT / "summary.json").read_text()) if (OUT / "summary.json").is_file() else None
    if corp.empty or maps.empty or days.empty or summ is None:
        return
    deliv = summ["delivered_level"]
    fig = plt.figure(figsize=(11.5, 4.6))
    ax = fig.add_axes([0.05, 0.12, 0.36, 0.78])
    ax.plot([0, 1], [0, 1], color=GRID, lw=1)
    for s in dict.fromkeys(["E0", "Q", "L1", deliv]):
        d = corp[corp["system"] == s]
        ax.plot(d["p"], d["recalibrated"], color=COL[s], lw=2, label=NAME[s])
    ax.set_xlabel("forecast probability")
    ax.set_ylabel("observed frequency (CORP, PAV)")
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.legend(loc="upper left", fontsize=8)
    ax.set_title("P(ISSR) reliability, Madrid, test 2023-2026")
    maps["valid_time"] = pd.to_datetime(maps["valid_time"], utc=True)
    days["valid_time"] = pd.to_datetime(days["valid_time"], utc=True)
    vt = days.loc[days["rule"] == "max", "valid_time"].iloc[0]
    ax2 = fig.add_axes([0.47, 0.08, 0.45, 0.84])
    tr = _tracks(vt)
    pc = _map(
        ax2, maps, vt, tr, f"P(ISSR) at 250 hPa (FL340), {deliv}, valid {vt:%Y-%m-%d %H} UTC (lead 36 h)"
    )
    cb = fig.colorbar(pc, ax=ax2, fraction=0.035, pad=0.02)
    cb.set_label("P(ISSR)")
    if tr is not None:
        ax2.text(
            0.01,
            0.01,
            f"orange: adsb.lol tracks FL310-370, +-45 min (ODbL); {LABEL_EXPOSURE}",
            transform=ax2.transAxes,
            fontsize=7,
            color=INK2,
        )
    _save(fig, "phase6_headline.png")


def skill() -> None:
    mt = _read("metrics.csv")
    if mt.empty:
        return
    mt = mt[mt["event"] == "ISSR"]
    fig, axes = plt.subplots(1, 2, figsize=(11.5, 3.8), gridspec_kw={"width_ratios": [1.1, 1.4]})
    ax = axes[0]
    a = mt[mt["subset"] == "all"].set_index("system")
    order = [s for s in ["P", "E0", "D", "Q", "DL", "L1", "L2", "L3", "L4"] if s in a.index]
    y = np.arange(len(order))
    v = a.loc[order, "bss_C"].to_numpy()
    lo, hi = a.loc[order, "bss_C_lo"].to_numpy(), a.loc[order, "bss_C_hi"].to_numpy()
    ax.barh(y, v, color=[COL[s] for s in order], height=0.6)
    ax.errorbar(v, y, xerr=[v - lo, hi - v], fmt="none", ecolor=INK, lw=1, capsize=2)
    ax.set_yticks(y, [NAME[s] for s in order], fontsize=8)
    ax.axvline(0, color=INK, lw=0.8)
    ax.axvline(0.05, color=INK2, lw=0.8, ls=":")
    ax.set_xlabel("Brier skill score vs climatology C (95 % block bootstrap)")
    ax.set_title("ISSR ladder, Madrid, test 2023-2026")
    ax.invert_yaxis()
    ax = axes[1]
    subs = [f"level={L},lead={ld}" for L in (300, 250, 200) for ld in (24, 36)]
    x = np.arange(len(subs))
    for k, s in enumerate(["P", "E0", "L1"]):
        d = mt[(mt["system"] == s) & mt["subset"].isin(subs)].set_index("subset").reindex(subs)
        xx = x + (k - 1) * 0.22
        ax.errorbar(
            xx,
            d["bss_C"],
            yerr=[d["bss_C"] - d["bss_C_lo"], d["bss_C_hi"] - d["bss_C"]],
            fmt="o",
            color=COL[s],
            ms=4,
            lw=1,
            capsize=2,
            label=NAME[s],
        )
    ax.set_xticks(x, [s.replace("level=", "").replace(",lead=", " hPa\n+") + " h" for s in subs], fontsize=8)
    ax.axhline(0, color=INK, lw=0.8)
    ax.set_ylabel("BSS vs C")
    ax.set_title("By level and lead")
    ax.legend(fontsize=8, loc="lower left")
    _save(fig, "phase6_skill.png")


def _km_along(lat, lon) -> np.ndarray:
    """Cumulative great-circle distance (km) along the sampled route points."""
    la, lo = np.deg2rad(np.asarray(lat, float)), np.deg2rad(np.asarray(lon, float))
    d = (
        2
        * 6371.0
        * np.arcsin(
            np.sqrt(
                np.sin(np.diff(la) / 2) ** 2 + np.cos(la[:-1]) * np.cos(la[1:]) * np.sin(np.diff(lo) / 2) ** 2
            )
        )
    )
    return np.concatenate([[0.0], np.cumsum(d)])


def route() -> None:
    r, days = _read("route_cases.csv"), _read("case_days.csv")
    if r.empty or days.empty:
        return
    r["valid_time"] = pd.to_datetime(r["valid_time"], utc=True)
    days["valid_time"] = pd.to_datetime(days["valid_time"], utc=True)
    fig, axes = plt.subplots(len(days), 3, figsize=(12, 1.9 * len(days) + 0.6), sharey=True)
    axes = np.atleast_2d(axes)
    pc = None
    for i, (_, d) in enumerate(days.iterrows()):
        for j, rt in enumerate(["LEMD-LEBL", "LEMD-LEMG", "LEMD-GCLP"]):
            ax = axes[i, j]
            g = r[(r["valid_time"] == d["valid_time"]) & (r["route"] == rt)]
            piv = g.pivot_table(index="level_hpa", columns="k", values="p_deliv").sort_index(ascending=False)
            pts = g.drop_duplicates("k").sort_values("k")
            km = pd.Series(_km_along(pts["lat"], pts["lon"]), index=pts["k"].to_numpy()).reindex(piv.columns)
            pc = ax.pcolormesh(
                km.to_numpy(),
                np.arange(len(piv.index)),
                piv.to_numpy(),
                cmap="Blues",
                vmin=0,
                vmax=1,
                shading="nearest",
            )
            ax.set_yticks(np.arange(len(piv.index)), [f"{L} hPa" for L in piv.index], fontsize=8)
            ax.grid(False)
            if i == 0:
                ax.set_title(f"{rt} ({km.iloc[-1]:.0f} km)")
            if i == len(days) - 1:
                ax.set_xlabel("great-circle distance from LEMD (km)")
            if j == 0:
                ax.text(
                    -0.32,
                    0.5,
                    f"{d['rule']}\n{d['valid_time']:%Y-%m-%d}",
                    transform=ax.transAxes,
                    ha="right",
                    va="center",
                    fontsize=8,
                    color=INK2,
                )
    fig.colorbar(pc, ax=axes, fraction=0.015, pad=0.01).set_label("P(ISSR)")
    fig.suptitle(
        "Route cross-sections of P(ISSR), delivered level, valid 12 UTC (lead 36 h); "
        "great circles, not ATS routes",
        x=0.01,
        ha="left",
        fontsize=10,
        fontweight="bold",
        color=INK,
    )
    _save(fig, "phase6_route.png")


def cases() -> None:
    maps, days = _read("maps_cases.csv"), _read("case_days.csv")
    if maps.empty or days.empty:
        return
    maps["valid_time"] = pd.to_datetime(maps["valid_time"], utc=True)
    days["valid_time"] = pd.to_datetime(days["valid_time"], utc=True)
    ex = _read("adsb_exposure.csv")
    fig, axes = plt.subplots(1, len(days), figsize=(4.1 * len(days), 3.8))
    pc = None
    for ax, (_, d) in zip(np.atleast_1d(axes), days.iterrows()):
        tr = _tracks(d["valid_time"])
        t = f"{d['rule']}: {d['valid_time']:%Y-%m-%d %H} UTC"
        if not ex.empty:
            e = ex[(pd.to_datetime(ex["valid_time"], utc=True) == d["valid_time"]) & (ex["level_hpa"] == 250)]
            if len(e):
                t += (
                    f"\n{int(e['aircraft'].iloc[0])} aircraft near FL340, "
                    f"{e['share_p_ge_0.5'].iloc[0]:.0%} of minutes in P>=0.5"
                )
        pc = _map(ax, maps, d["valid_time"], tr, t)
    fig.colorbar(pc, ax=axes, fraction=0.02, pad=0.01).set_label("P(ISSR) 250 hPa")
    any_tracks = any(_tracks(v) is not None for v in days["valid_time"])
    note = (
        f" Orange: adsb.lol tracks FL310-370 (ODbL), {LABEL_EXPOSURE}."
        if any_tracks
        else " No traffic overlay: the adsb.lol step is a hook (not run, see docs/contrails.md)."
    )
    fig.text(
        0.01,
        -0.02,
        "Days chosen by a rule on the forecasts only (max / median / min area with P >= 0.5 at 250 hPa, "
        "2023-2024 test runs, lead 36 h, delivered level fitted on 2020-2022)." + note,
        fontsize=8,
        color=INK2,
    )
    _save(fig, "phase6_cases.png")


def main() -> None:
    for f in (humidity_bias, headline, skill, route, cases):
        f()


if __name__ == "__main__":
    main()

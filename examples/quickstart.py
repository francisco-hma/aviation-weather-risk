"""Quickstart: from an ensemble wind forecast to a calibrated crosswind probability, in one short script.

Question: "Will the crosswind on the best runway at Madrid-Barajas (LEMD) reach 5 kt?"
Steps (each one uses the repository's own code):
  1. Ensemble members -> crosswind per member (`awr.crosswind.member_quantities`).
  2. Share of members above the threshold = the raw probability (`awr.crosswind.exceed_fraction`).
  3. Observed crosswind from METAR (`awr.crosswind.observed_series`).
  4. A simple recalibration fitted on December 2023 only (logistic regression on the raw probability).
  5. Brier score on January 2024, never used for fitting: raw vs recalibrated vs climatology.

This is a TEACHING SAMPLE (two winter months, one airport, a low threshold so that there are events to count), not a
published result. Run it from the repository root:  python examples/quickstart.py   (offline, under a minute).
"""

from __future__ import annotations

import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # draw to a file, no window needed
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression

from awr import crosswind as cw

HERE = Path(__file__).resolve().parent
SITE, THRESHOLD_KT = "LEMD", 5.0  # 5 kt is far below any operating limit: chosen only so that there are enough events to count


def brier(p, y):
    """Mean squared error of a probability forecast (lower is better; 0 is perfect)."""
    return float(np.mean((np.asarray(p) - np.asarray(y)) ** 2))


def logit(p, eps=0.01):
    p = np.clip(p, eps, 1 - eps)  # keep 0 and 1 finite
    return np.log(p / (1 - p))


def main(out_png: Path = HERE / "quickstart.png") -> dict:
    # --- 1. read the sample: 51 members of the IFS ensemble, and the METAR wind of the airport
    ens = pd.read_csv(HERE / "data" / "lemd_ifs_members.csv.gz", parse_dates=["init_time", "valid_time"])
    metar = pd.read_csv(HERE / "data" / "lemd_metar_wind.csv.gz", parse_dates=["valid"])

    # --- 2. crosswind of every member, then the share of members at or above the threshold
    q = cw.member_quantities(ens["u10"], ens["v10"], None, SITE)  # None: no gust in this sample
    ens["exceeds"] = (q["xw_s"] >= THRESHOLD_KT).astype(float)
    cases = ens.groupby(["init_time", "lead_h", "valid_time"], as_index=False)["exceeds"].mean()
    cases = cases.rename(columns={"exceeds": "p_raw"})  # one forecast probability per run, lead and valid time

    # --- 3. what actually happened: the observed crosswind at each valid time
    obs = cw.observed_series(metar, SITE, pd.DatetimeIndex(cases["valid_time"].unique()))
    cases = cases.merge(obs[["valid_time", "xw_s"]].rename(columns={"xw_s": "obs_xw"}), on="valid_time")
    cases = cases.dropna(subset=["obs_xw"])
    cases["y"] = (cases["obs_xw"] >= THRESHOLD_KT).astype(float)

    # --- 4. recalibrate: fit on the first month, score on the second (the future, as in the real project)
    train = cases[cases["valid_time"] < "2024-01-01"]
    test = cases[cases["valid_time"] >= "2024-01-01"].copy()
    model = LogisticRegression(C=1e6).fit(logit(train[["p_raw"]].to_numpy()), train["y"])  # C large: no shrinkage
    test["p_cal"] = model.predict_proba(logit(test[["p_raw"]].to_numpy()))[:, 1]
    climatology = train["y"].mean()  # the reference to beat: always forecast the December frequency

    # --- 5. Brier score on January
    scores = {
        "climatology (December frequency)": brier(np.full(len(test), climatology), test["y"]),
        "raw ensemble (share of members)": brier(test["p_raw"], test["y"]),
        "recalibrated (fitted on December)": brier(test["p_cal"], test["y"]),
    }
    for name, value in scores.items():
        print(f"Brier score, January 2024: {value:.4f}  {name}")
    print(f"cases: {len(train)} to fit, {len(test)} to score; events in January: {int(test['y'].sum())}")

    # --- 6. one picture: reliability (left) and scores (right)
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11, 4.6), constrained_layout=True)
    edges = [0, 0.02, 0.1, 0.25, 0.5, 1.0001]
    ax1.plot([0, 1], [0, 1], color="0.6", ls="--", label="perfect")
    for col, label, color in (("p_raw", "raw ensemble", "#d95f02"), ("p_cal", "recalibrated", "#1b9e77")):
        bins = pd.cut(test[col], edges, include_lowest=True, right=False)
        g = test.groupby(bins, observed=True).agg(p=(col, "mean"), freq=("y", "mean"), n=("y", "size"))
        ax1.plot(g["p"], g["freq"], "o-", color=color, label=label)
        for _, r in g.iterrows():
            ax1.annotate(int(r["n"]), (r["p"], r["freq"]), textcoords="offset points", xytext=(4, -10), fontsize=7)
    ax1.set(xlabel="forecast probability", ylabel="observed frequency",
            title=f"Reliability, January 2024 (crosswind >= {THRESHOLD_KT:.0f} kt)")
    ax1.legend(loc="upper left", frameon=False)
    labels = ["climatology", "raw ensemble", "recalibrated"]
    colors = ["0.55", "#d95f02", "#1b9e77"]
    bars = ax2.bar(labels, list(scores.values()), color=colors)
    ax2.bar_label(bars, fmt="%.4f")
    ax2.set(ylabel="Brier score (lower is better)", title="Brier score, January 2024")
    fig.suptitle("Teaching sample: Madrid-Barajas, IFS ensemble 2023-12 to 2024-01, not a published result", fontsize=9)
    fig.savefig(out_png, dpi=130)
    print(f"figure written: {out_png}")
    return scores


if __name__ == "__main__":
    sys.exit(0 if main() else 1)

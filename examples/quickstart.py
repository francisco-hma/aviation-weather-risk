"""Quickstart: from an ensemble wind forecast to a calibrated probability, in one short script.

Question: "Will the wind at Madrid-Barajas (LEMD) go beyond the criterion for keeping the preferential runway
configuration (event E3: crosswind >= 20 kt or tailwind >= 10 kt, gusts included), 07-23 local time?"
Steps, each with the repository's own code:
  1. ensemble members -> crosswind and tailwind on the runways in use (`awr.crosswind.member_quantities`)
  2. event E3 per member (`events_from_quantities`) and share of members with E3 = the raw probability
  3. the same event observed in METAR (`observed_series`)
  4. a simple correction (logistic regression on the raw probability and the mean crosswind, as in phase 2),
     fitted on 1 Oct - 31 Dec 2023 only; the penalty is chosen on December, never on the test
  5. Brier score on 1 Jan - 31 Mar 2024, scored once: usual frequency vs raw forecast vs corrected forecast

Teaching sample (ECMWF IFS 00 UTC runs, leads up to 48 h, one airport), not a published result.
Run from the repository root:  python examples/quickstart.py   (offline, a few seconds).
"""

from __future__ import annotations

import sys
import warnings
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # runs from a clone, installed or not
from awr import crosswind as cw  # noqa: E402

warnings.filterwarnings("ignore", category=FutureWarning, module="sklearn")  # newer scikit-learn renames ``C``

HERE, SITE = Path(__file__).resolve().parent, "LEMD"
TEST_START = pd.Timestamp("2024-01-01")  # fit before this date, test from it: fixed in advance


def brier(p, y):
    """Mean squared error of a probability (lower is better; always saying 'usual frequency' is the yardstick)."""
    return float(np.mean((np.asarray(p) - np.asarray(y)) ** 2))


def features(cases):
    p = np.clip(cases["p_raw"], 0.01, 0.99)
    return np.column_stack([np.log(p / (1 - p)), cases["xw_mean"] / 10])  # raw probability and mean crosswind


def main(out_png: Path = HERE / "quickstart.png") -> dict:
    ens = pd.read_csv(HERE / "data" / "lemd_ifs_members.csv.gz", parse_dates=["init_time", "valid_time"])
    metar = pd.read_csv(HERE / "data" / "lemd_metar_wind.csv.gz", parse_dates=["valid"])

    # 1-2. per member: crosswind/tailwind on the preferential runways, then the event E3 (NaN outside 07-23 local)
    q = cw.member_quantities(ens["u10"], ens["v10"], ens["gust"], SITE)
    ens["xw"] = q["xw_cfg"]
    ens["E3"] = cw.events_from_quantities(q, SITE, cfg_mask=cw.in_config_window(ens["valid_time"], SITE))["E3"]
    g = ens.dropna(subset=["E3"]).groupby(["valid_time", "lead_h"])
    cases = g.agg(p_raw=("E3", "mean"), xw_mean=("xw", "mean")).reset_index()  # share of members = raw probability

    # 3. what happened: E3 from the METAR reports around each valid time
    obs = cw.observed_series(metar, SITE, pd.DatetimeIndex(cases["valid_time"].unique()))
    cases = cases.merge(obs[["valid_time", "E3"]].rename(columns={"E3": "y"}), on="valid_time").dropna(subset=["y"])

    # 4. correction fitted on the first period only
    fit, test = cases[cases["valid_time"] < TEST_START], cases[cases["valid_time"] >= TEST_START].copy()
    inner, val = fit[fit["valid_time"] < "2023-12-01"], fit[fit["valid_time"] >= "2023-12-01"]
    best = min((1e-2, 1e-1, 1, 10), key=lambda c: brier(
        LogisticRegression(C=c).fit(features(inner), inner["y"]).predict_proba(features(val))[:, 1], val["y"]))
    model = LogisticRegression(C=best).fit(features(fit), fit["y"])
    test["p_cal"] = model.predict_proba(features(test))[:, 1]
    usual = fit["y"].mean()

    # 5. scores on the test period
    scores = {"usual frequency": brier(np.full(len(test), usual), test["y"]),
              "raw forecast": brier(test["p_raw"], test["y"]),
              "corrected forecast": brier(test["p_cal"], test["y"])}
    for name, value in scores.items():
        print(f"{name:20s} Brier score {value:.4f}")

    # 6. figure: of the times a forecast said X %, how often did it happen?
    fig, ax = plt.subplots(figsize=(6.4, 5.4), constrained_layout=True)
    ax.plot([0, 1], [0, 1], color="0.6", ls="--")
    ax.text(0.30, 0.355, "perfect forecast", color="0.45", rotation=43, fontsize=9, ha="center", va="center",
            bbox=dict(fc="white", ec="none", pad=1))
    edges = [0, 0.02, 0.1, 0.3, 0.6, 1.0001]
    for col, label, color, pos, ha in (("p_raw", "raw forecast", "#d95f02", (0.97, 0.28), "right"),
                                       ("p_cal", "corrected forecast", "#1b9e77", (0.03, 0.80), "left")):
        gb = test.groupby(pd.cut(test[col], edges, right=False), observed=True).agg(x=(col, "mean"), freq=("y", "mean"))
        ax.plot(gb["x"], gb["freq"], "o-", color=color)
        ax.text(*pos, f"{label}\nscore {scores[label]:.3f}", color=color, fontsize=11, weight="bold", ha=ha)
    ax.axhline(usual, color="0.5", lw=1)
    ax.text(0.99, usual - 0.045, f"usual frequency: {usual:.0%}\nscore {scores['usual frequency']:.3f}", color="0.35",
            fontsize=9, ha="right", va="top")
    ax.set(xlim=(0, 1), ylim=(0, 1), xlabel="what the forecast said (probability of strong wind)",
           ylabel="how often it really happened",
           title="Madrid-Barajas, Jan-Mar 2024: strong wind beyond the\nrunway-configuration limit. Lower score is better.")
    fig.text(0.5, -0.02, f"Teaching sample, not a published result. {len(test)} forecasts tested, strong wind in {int(test['y'].sum())}", ha="center", fontsize=8, color="0.4")
    fig.savefig(out_png, dpi=130, bbox_inches="tight")
    return scores


if __name__ == "__main__":
    sys.exit(0 if main() else 1)

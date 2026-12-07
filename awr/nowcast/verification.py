"""Descriptive verification of the phase 8 test (protocol 12.1 and 13.4): nothing here gives a verdict.

Fed the labelled cases batch by batch, it keeps only sums and histograms.  Metrics are over the headline event of
each hazard (fog without LEZL), every series on its own cases:

* Brier and BSS against C, P and D_B on the cases both arms have;
* reliability on fixed bins on a log scale, with Wilson intervals and Murphy's reliability term;
* AUC, from a histogram of the logit (width 0.007), with the interval of the 7-day block bootstrap;
* POD, FAR and CSI at the 10 % threshold;
* the data of the star figure: BSS against C by lead for P, D_B, D_A0, N* and N* without L2, and the first lead at
  which D_B is not behind P on the cases that have C, P and D_B;
* coverage, the share of each airport and the 2020-10 sensitivity.
"""
from __future__ import annotations

from collections import defaultdict

import numpy as np
import pandas as pd

from awr import significance as sg
from awr.descriptive_final import wilson
from awr.nowcast.evaluate import FOG_EXCLUDED, HEADLINE, LEADS, SERIES

SHOWN = ("N", "N_noL2", "C", "P", "D_B", "D_A0")
REFERENCES = ("C", "P", "D_B")
CURVES = ("P", "D_B", "D_A0", "N", "N_noL2")
EDGES = np.array([0.0, 0.001, 0.003, 0.01, 0.03, 0.1, 0.3, 1.0])
THRESHOLD = 0.10
LOGITS = np.linspace(-14.0, 14.0, 4001)
_CHUNK = 500  # resamples of the AUC held at a time


def _auc(pos: np.ndarray, neg: np.ndarray) -> np.ndarray:
    """ROC area of histograms (rows), ties within a bin counted 1/2; NaN with one class."""
    below = np.cumsum(neg, axis=1) - neg
    total = pos.sum(axis=1) * neg.sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(total > 0, (pos * (below + 0.5 * neg)).sum(axis=1) / np.where(total > 0, total, 1), np.nan)


def _bss(model: float, reference: float) -> float:
    return float(1 - model / reference) if reference > 0 else np.nan


class Verification:
    def __init__(self, anchor):
        self.anchor = anchor
        self.sums: dict[tuple, np.ndarray] = {}
        self.histograms: dict[tuple, dict[int, np.ndarray]] = defaultdict(dict)

    def _add(self, key: tuple, values) -> None:
        self.sums[key] = self.sums.get(key, 0) + np.asarray(values, float)

    def add(self, batch: pd.DataFrame) -> None:
        for hazard, part in batch.groupby("hazard", sort=False, observed=True):
            self._hazard(str(hazard), part)

    def _hazard(self, hazard: str, part: pd.DataFrame) -> None:
        for (event, lead), group in part.groupby(["event", "lead"], sort=False, observed=True):
            self._add(("coverage", hazard, str(event), int(lead)),
                      [len(group), *(group[f"p_{name}"].notna().sum() for name in SERIES)])
        main = part.loc[part["event"] == HEADLINE[hazard]]
        if hazard == "fog":
            main = main.loc[main["icao"] != FOG_EXCLUDED]
        if not len(main):
            return
        o = main["o"].to_numpy(float)
        p = {name: main[f"p_{name}"].to_numpy(float) for name in (*SHOWN, "N_sens")}
        has = {name: np.isfinite(values) for name, values in p.items()}
        error = {name: np.where(has[name], (values - o) ** 2, 0.0) for name, values in p.items()}
        icao = np.asarray(main["icao"], dtype=object)
        for site in set(icao):
            mine = icao == site
            self._add(("airport", hazard, site), [o[mine].sum(), error["N"][mine].sum()])
        both = has["N"] & has["N_sens"]
        self._add(("sensitivity", hazard), [both.sum(), error["N"][both].sum(), error["N_sens"][both].sum()])
        block = sg.block_ids(main["t0"], self.anchor, sg.BLOCK_DAYS)
        lead = main["lead"].to_numpy(int)
        for name in SHOWN:
            use = has[name]
            q, y = p[name][use], o[use]
            bins = np.clip(np.searchsorted(EDGES, q, side="right") - 1, 0, len(EDGES) - 2)
            self._add(("reliability", hazard, name), np.stack([
                np.bincount(bins, minlength=len(EDGES) - 1), np.bincount(bins, q, len(EDGES) - 1),
                np.bincount(bins, y, len(EDGES) - 1)]))
            said, happened = q >= THRESHOLD, y == 1
            self._add(("threshold", hazard, name),
                      [(said & happened).sum(), (~said & happened).sum(), (said & ~happened).sum(), use.sum()])
            with np.errstate(divide="ignore"):
                logit = np.log(q) - np.log1p(-q)
            at = np.searchsorted(LOGITS, logit, side="right")  # 0 .. len(LOGITS)
            for b in np.unique(block[use]):
                mine = block[use] == b
                found = np.stack([np.bincount(at[mine & (y == c)], minlength=len(LOGITS) + 1) for c in (1, 0)])
                store = self.histograms[hazard, name]
                store[int(b)] = store.get(int(b), 0) + found
            for reference in REFERENCES:
                paired = use & has[reference]
                self._add(("bss", hazard, name, reference),
                          [paired.sum(), error[name][paired].sum(), error[reference][paired].sum()])
        common = has["C"] & has["P"] & has["D_B"]
        for k in LEADS:
            here = lead == k
            for name in CURVES:
                paired = here & has[name] & has["C"]
                self._add(("star", hazard, name, k),
                          [paired.sum(), error[name][paired].sum(), error["C"][paired].sum()])
            self._add(("common", hazard, k), [error[name][here & common].sum() for name in ("P", "D_B", "C")])

    def _items(self, kind: str):
        return sorted((key[1:], value) for key, value in self.sums.items() if key[0] == kind)

    def metrics(self) -> pd.DataFrame:
        rows = []
        for (hazard, name, reference), (n, model, other) in self._items("bss"):
            if name != reference and n:
                rows.append({"hazard": hazard, "series": name, "reference": reference, "n_cases": int(n),
                             "brier": model / n, "brier_reference": other / n, "bss": _bss(model, other)})
        return pd.DataFrame(rows)

    def reliability(self) -> pd.DataFrame:
        rows = []
        for (hazard, name), (n, sp, so) in self._items("reliability"):
            for i in range(len(EDGES) - 1):
                count = int(n[i])
                ci = wilson(int(so[i]), count) or (np.nan, np.nan)
                rows.append({"hazard": hazard, "series": name, "bin_lo": EDGES[i], "bin_hi": EDGES[i + 1], "n": count,
                             "p_mean": sp[i] / count if count else np.nan,
                             "o_freq": so[i] / count if count else np.nan, "ci_lo": ci[0], "ci_hi": ci[1]})
        return pd.DataFrame(rows)

    def scores(self, n_boot: int = sg.N_BOOT) -> pd.DataFrame:
        """Reliability term, AUC with its nominal interval and the 10 % contingency scores."""
        rows = []
        for (hazard, name), (hits, misses, false, n) in self._items("threshold"):
            if not n:
                continue
            count, sp, so = self.sums["reliability", hazard, name]
            full = count > 0
            term = float(np.sum((sp[full] - so[full]) ** 2 / count[full]) / count.sum())
            store = self.histograms[hazard, name]
            stacked = np.stack([store[b] for b in sorted(store)]).astype(float)  # block x class x bin
            total = stacked.sum(axis=0)
            auc = float(_auc(total[:1], total[1:])[0])
            weights = sg.weights(len(stacked), n_boot, sg.SEED)
            draws = np.concatenate([_auc(w @ stacked[:, 0], w @ stacked[:, 1])
                                    for w in (weights[i:i + _CHUNK] for i in range(0, n_boot, _CHUNK))])
            result = sg.summarize(draws, auc)
            rows.append({"hazard": hazard, "series": name, "n_cases": int(n), "reliability_term": term, "auc": auc,
                         "auc_ci_lo": result.ci_lo, "auc_ci_hi": result.ci_hi,
                         "pod": hits / (hits + misses) if hits + misses else np.nan,
                         "far": false / (hits + false) if hits + false else np.nan,
                         "csi": hits / (hits + misses + false) if hits + misses + false else np.nan})
        return pd.DataFrame(rows)

    def star(self) -> pd.DataFrame:
        return pd.DataFrame([
            {"hazard": hazard, "series": name, "lead": k, "n_cases": int(n),
             "bss_vs_C": _bss(model, climate)}
            for (hazard, name, k), (n, model, climate) in self._items("star") if n])

    def crossing(self) -> dict:
        """Per hazard, the first lead at which D_B is not behind P (None: P stays ahead up to 6 h)."""
        out = {}
        for (hazard, k), (persistence, daily, climate) in self._items("common"):
            out.setdefault(hazard, None)
            if out[hazard] is None and climate > 0 and daily <= persistence:
                out[hazard] = k
        return out

    def descriptives(self) -> dict:
        coverage = [{"hazard": hazard, "event": event, "lead": lead, "cases": int(values[0]),
                     **{name: int(v) for name, v in zip(SERIES, values[1:])}}
                    for (hazard, event, lead), values in self._items("coverage")]
        airports = []
        totals = defaultdict(lambda: np.zeros(2))
        for (hazard, _), values in self._items("airport"):
            totals[hazard] += values
        for (hazard, icao), (events, error) in self._items("airport"):
            all_events, all_error = totals[hazard]
            airports.append({"hazard": hazard, "icao": icao, "events": int(events),
                             "event_share": float(events / all_events) if all_events else None,
                             "brier_share": float(error / all_error) if all_error else None})
        sensitivity = {hazard: {"cases": int(n), "brier_N": model / n, "brier_2020_10": refit / n}
                       for (hazard,), (n, model, refit) in self._items("sensitivity") if n}
        return {"coverage": coverage, "airports": airports, "sensitivity_2020_10": sensitivity}

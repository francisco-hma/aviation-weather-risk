"""Phase 7, block M3: the deviation coding of plan v4, section 7 ("Reglas comunes", codificación por desviación).

``awr.fog_models.Design`` codes airports with a REFERENCE level (the first site is the baseline and a new
airport with every indicator at zero is predicted as that site).  The plan wants something else for V1 to V4
and N2 to N4:

* one COMMON intercept, not penalised (``awr.postprocess.logistic.Logistic`` never penalises its intercept);
* one indicator column per level of every grouping (airport, airport type), WITHOUT a reference level;
* optionally, per level, a deviation of the slope of chosen columns: the column (standardised with the
  constants of the training rows) times the level's indicator;
* the ridge penalty ``l2`` of the grid acts on those deviations and on the slopes of the base columns, all on
  standardised columns (``Logistic`` standardises every column with the training constants).

A level never seen in the training rows has no column: it is predicted with deviation 0.  The base columns
go through ``awr.fog_models.Design`` (smoothed logit of member fractions, mean imputation with the training
mean), so a column list means the same here as in phase 3.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from awr import fog_models as fm


class DeviationDesign:
    """``columns``: base columns (``fm.Design`` transforms and imputes them).  ``intercept_groups``: mapping
    ``{group column of the frame: prefix}``; every level ``v`` gives the indicator ``dev_ordenada_<prefix><v>``.
    ``slope_groups``: mapping ``{base column: group column}``; every level ``v`` gives
    ``dev_pend_<prefix><v>_<column>`` = standardised column x indicator."""

    def __init__(self, columns, intercept_groups: dict[str, str] | None = None,
                 slope_groups: dict[str, str] | None = None, prefixes: dict[str, str] | None = None):
        self.columns = list(columns)
        self.intercept_groups = dict(intercept_groups or {})
        self.slope_groups = dict(slope_groups or {})
        self.prefixes = dict(prefixes or {})
        for c in self.slope_groups:
            if c not in self.columns:
                raise ValueError(f"slope column {c!r} is not a base column")
        self.base = fm.Design(self.columns)
        self.levels_: dict[str, list] = {}
        self.slope_stats_: dict[str, tuple[float, float]] = {}

    def _prefix(self, group: str) -> str:
        return self.intercept_groups.get(group, self.prefixes.get(group, ""))

    def _base(self, df: pd.DataFrame) -> pd.DataFrame:
        return self.base._transform(df, self.columns).fillna(self.base.fill_)

    def fit(self, df: pd.DataFrame) -> DeviationDesign:
        self.base.fit(df)
        X = self._base(df)
        groups = list(dict.fromkeys(list(self.intercept_groups) + list(self.slope_groups.values())))
        self.levels_ = {g: sorted(df[g].dropna().unique().tolist()) for g in groups}
        self.slope_stats_ = {}
        for c in self.slope_groups:
            sd = float(X[c].std(ddof=0))
            self.slope_stats_[c] = (float(X[c].mean()), sd if sd > 1e-9 else 1.0)
        return self

    def __call__(self, df: pd.DataFrame) -> pd.DataFrame:
        X = self._base(df)
        cols = {}
        for g in self.intercept_groups:
            for lv in self.levels_[g]:
                cols[f"dev_ordenada_{self._prefix(g)}{lv}"] = (df[g] == lv).to_numpy(float)
        for c, g in self.slope_groups.items():
            m, s = self.slope_stats_[c]
            z = (X[c].to_numpy(float) - m) / s
            for lv in self.levels_[g]:
                cols[f"dev_pend_{self._prefix(g)}{lv}_{c}"] = z * (df[g] == lv).to_numpy(float)
        if not cols:
            return X
        return pd.concat([X, pd.DataFrame(cols, index=df.index)], axis=1)

    def column_names(self) -> list[str]:
        """Names of the columns produced after ``fit`` (base first)."""
        out = list(self.columns)
        for g in self.intercept_groups:
            out += [f"dev_ordenada_{self._prefix(g)}{lv}" for lv in self.levels_[g]]
        for c, g in self.slope_groups.items():
            out += [f"dev_pend_{self._prefix(g)}{lv}_{c}" for lv in self.levels_[g]]
        return out


def site_indicators(df: pd.DataFrame, sites, col: str = "icao", prefix: str = "site_") -> pd.DataFrame:
    """One indicator per airport of ``sites`` (no reference level): the plain coding of the boosting learners
    (V5) and of the type indicators of N6."""
    return pd.DataFrame({f"{prefix}{s}": (df[col] == s).to_numpy(float) for s in sites}, index=df.index)


def mean_impute_columns(df: pd.DataFrame, columns, fill: dict[str, float] | None = None):
    """``(frame, fill)``: the columns with NaN replaced by the training mean (``fill`` when given)."""
    X = df[list(columns)].astype(float)
    if fill is None:
        fill = {c: float(np.nanmean(X[c])) if np.isfinite(X[c]).any() else 0.0 for c in X.columns}
    return X.fillna(fill), fill

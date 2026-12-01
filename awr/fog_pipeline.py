"""Phase 3 pipeline: case table, folds, levels and scores (used by scripts/phase3_fog.py).

Folds (docs/phase3_protocol.md, section 5):

* ``final``: walk-forward by season, test S = 2022 ... 2026, validation S-1, training every
  earlier season, at every airport of the configuration; scored at LEMD/LEMG (and the
  training airports, secondary).
* ``devA``: the same walk-forward folds, scored only at the six training airports (their
  labels are open). LEMD/LEMG rows exist only up to 2022-06-30 in development mode.
* ``devB``: a development look at LEMD/LEMG on the two open seasons (2020-21, 2021-22):
  test season s, validation season 2022-23 (training airports only), training every other
  open row. Not walk-forward (later seasons of the training airports are used) and labelled
  as such; no airport contributes any night of season s.

Every level is fitted on the training rows, its hyper-parameters chosen on the validation
rows (log-score of the three V events), then refitted on training + validation and applied
to the test season.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from awr import fog
from awr import fog_models as fm
from awr.fog import EVENTS_V, OBS_FEATURES, TARGETS, TRAIN_IFS

CAL = ["doy_sin", "doy_cos", "night_len"]
CORE = ["ifs_rhmax", "gefs_rhmax", "ifs_l0", "gefs_l0", "wspd", "ifs_inv850", "gefs_ceil300", "tcc_dusk"]
CORE_IFS = ["ifs_rhmax", "ifs_l0", "ifs_wspd", "ifs_inv850"]
CORE_GEFS = ["gefs_rhmax", "gefs_l0", "gefs_wspd", "gefs_ceil300", "gefs_tcc_dusk"]
# IFS total cloud cover is missing in the dynamical.org IFS ENS archive from 2024-04 to 2025-11
# (whole 2024-25 season; docs/phase3_protocol.md, deviation log): the models use GEFS cloud cover only.
IFS_UNUSED = ("tcc_dusk", "tcc_night")
I3 = [f"ifs_{c}" for c in fog.ENS_FEATURES["ifs"] if c not in IFS_UNUSED] + [
    f"gefs_{c}" for c in fog.ENS_FEATURES["gefs"]
]
SEASONS = list(range(2020, 2027))
TEST_SEASONS = list(range(2022, 2027))


@dataclass(frozen=True)
class Level:
    name: str
    kind: str  # logit | hgb | mlp | rule | ref
    cols: tuple[str, ...] = ()
    local: bool = False  # one model per airport (no pooling)
    obs: bool = False  # uses observations: issue-dependent
    ceiling_layer: bool = True  # LVP layer uses the GEFS ceiling fraction


LEVELS = {
    "C+": Level("C+", "logit", tuple(CAL), ceiling_layer=False),
    "P+": Level("P+", "logit", tuple(CAL + OBS_FEATURES), obs=True, ceiling_layer=False),
    "L1": Level("L1", "logit", tuple(CAL + CORE)),
    "L1-local": Level("L1-local", "logit", tuple(CAL + CORE), local=True),
    "L1+obs": Level("L1+obs", "logit", tuple(CAL + CORE + OBS_FEATURES), obs=True),
    "L1c": Level("L1c", "logit", tuple(CAL + I3)),
    "L2": Level("L2", "hgb", tuple(CAL + I3)),
    "L3": Level("L3", "mlp", tuple(CAL + I3)),
    "L1-ifs": Level("L1-ifs", "logit", tuple(CAL + CORE_IFS)),
    "L1-gefs": Level("L1-gefs", "logit", tuple(CAL + CORE_GEFS)),
}
COMBO_MEMBERS = ("L1c", "L2", "L3")


# --------------------------------------------------------------------------- case table
def build_case_table(
    final: bool,
    sites=fog.SITES_IFS,
    data_dir=fog.DATA_DIR,
    cache_dir=None,
    ens: dict | None = None,
    reports: dict | None = None,
    log=print,
    available_h: dict | None = None,
    auth=None,
):
    """Cases (site, run R, night_k, issue) with labels, references C and P, observation and
    ensemble predictors. Returns (cases, nights) with ``nights[site]`` the night table.

    ``ens``/``reports`` may be passed in (tests); otherwise they are read from ``data_dir``.
    In development mode the LEMD/LEMG reports are read through the closed reader, their
    night tables stop on 2022-06-30 and the case table is checked by ``fog.assert_closed``.
    ``final=True`` needs the G4 authorization ``auth`` (checked before anything is read, even
    when tables are passed in)."""
    if final:
        fog.require_g4(auth, "case table")
    if ens is None:
        ens = {
            "ifs": fog.build_ensemble_features(
                "ifs", [s for s in sites if s in fog.SITES_IFS], data_dir, cache_dir, final=final, auth=auth
            ),
            "gefs": fog.build_ensemble_features(
                "gefs", list(sites), data_dir, cache_dir, final=final, auth=auth
            ),
        }
    nights, frames = {}, []
    runs_all = pd.date_range(
        fog.FIRST_NIGHT - pd.Timedelta(days=1), fog.LAST_NIGHT - pd.Timedelta(days=1), freq="D"
    )
    for s in sites:
        rep = (
            reports[s]
            if reports is not None
            else fog.load_reports(s, final=final, data_dir=data_dir, cache_dir=cache_dir, auth=auth)
        )
        closed = s in TARGETS and not final
        last = (fog.CLOSED_FROM.tz_localize(None) - pd.Timedelta(days=1)) if closed else fog.LAST_NIGHT
        if closed and len(rep) and rep["valid"].max() >= fog.CLOSED_FROM:
            raise fog.ClosedLabelError(s)
        nt = fog.night_table(rep, s, fog.CLIM_START.tz_localize(None), last)
        nights[s] = nt
        evs = fog.event_columns(s)
        states = {
            iss: fog.obs_state(rep, s, pd.date_range(fog.CLIM_START.tz_localize(None), last), iss)
            for iss in fog.ISSUES
        }
        for k in (1, 2):
            runs = runs_all[runs_all + pd.Timedelta(days=k) <= last]
            tn = runs + pd.Timedelta(days=k)
            lab = nt.reindex(tn)
            prev = nt.reindex(tn - pd.Timedelta(days=1))
            cal = fog.calendar_columns(tn, fog.SITE_LAT[s])
            for iss in fog.ISSUES:
                avail = fog.available_until(runs, iss)
                clim = {e: fog.walk_forward_climatology(nt, e, tn, avail) for e in evs}
                st = states[iss].reindex(runs)
                d = pd.DataFrame(
                    {
                        "site": s,
                        "run": runs,
                        "night_k": k,
                        "issue": iss,
                        "night": tn,
                        "season": fog.season_of(tn),
                        "month": tn.month,
                        "ok": lab["ok"].fillna(False).to_numpy(bool),
                    }
                )
                for e in fog.EVENTS_V + ("lvp",):
                    d[e] = lab[e].to_numpy() if e in lab else np.nan
                    d[f"{e}_2"] = lab[f"{e}_2"].to_numpy() if f"{e}_2" in lab else np.nan
                    d[f"prev_{e}"] = prev[e].to_numpy() if e in prev else np.nan
                for c in cal:
                    d[c] = cal[c].to_numpy()
                for c in OBS_FEATURES + ["obs_age_h"]:
                    d[c] = st[c].to_numpy()
                for e in evs:
                    d[f"p_C_{e}"] = clim[e]
                    d[f"p_P_{e}"] = fog.walk_forward_persistence(
                        nt, states[iss][f"state_{e}"], e, runs, k, avail=avail
                    )
                    d[f"state_{e}"] = st[f"state_{e}"].to_numpy()
                frames.append(d)
    cases = pd.concat(frames, ignore_index=True)
    for m in ("ifs", "gefs"):
        e = ens[m].rename(columns={"run": "run"})
        cases = cases.merge(e, on=["site", "run", "night_k"], how="left")
        # publication check, case by case: a run not published by the issue time is not used
        # (nominal times fog.ENS_AVAILABLE_H; the case then has no ensemble and is not usable)
        ok = cases["issue"].map(lambda iss, m=m: fog.ensemble_available(m, iss, available_h)).to_numpy(bool)
        cases[f"{m}_available"] = ok
        cols = [c for c in e.columns if c.startswith(f"{m}_")]
        cases.loc[~ok, cols] = np.nan
    cases["wspd"] = cases[["ifs_wspd", "gefs_wspd"]].mean(axis=1, skipna=False)
    cases["tcc_dusk"] = cases["gefs_tcc_dusk"]  # IFS cloud cover has a 20-month gap (IFS_UNUSED)
    cases["l0_pool"] = (51 * cases["ifs_l0"] + 31 * cases["gefs_l0"]) / 82.0
    cases["has_ens"] = cases[CORE + ["l0_pool"]].notna().all(axis=1) & cases[I3].notna().mean(axis=1).ge(0.9)
    fog.assert_closed(cases, final)
    log(
        f"case table: {len(cases)} rows; usable (night ok, ensembles present): "
        f"{int((cases.ok & cases.has_ens).sum())}"
    )
    return cases, nights


def usable(cases: pd.DataFrame) -> pd.DataFrame:
    """Same cases for every system: night with complete truth and both ensembles present."""
    return cases[cases["ok"] & cases["has_ens"]].reset_index(drop=True)


# --------------------------------------------------------------------------- folds
@dataclass
class Fold:
    name: str
    kind: str  # final | devA | devB
    train: tuple[int, ...]
    val: tuple[int, ...]
    test: tuple[int, ...]
    score_sites: tuple[str, ...]
    walk_forward: bool = True
    extra: dict = field(default_factory=dict)


def make_folds(mode: str) -> list[Fold]:
    if mode == "final":
        return [
            Fold(f"S{s}", "final", tuple(range(2020, s - 1)), (s - 1,), (s,), TARGETS + TRAIN_IFS)
            for s in TEST_SEASONS
        ]
    if mode == "devA":
        return [
            Fold(f"A{s}", "devA", tuple(range(2020, s - 1)), (s - 1,), (s,), TRAIN_IFS) for s in TEST_SEASONS
        ]
    if mode == "devB":
        return [
            Fold(
                f"B{s}",
                "devB",
                tuple(x for x in SEASONS if x not in (s, 2022)),
                (2022,),
                (s,),
                TARGETS,
                walk_forward=False,
            )
            for s in (2020, 2021)
        ]
    raise ValueError(mode)


EMBARGO_DAYS = 3  # >= the 72-h observation look-back (obs_hsince_fog) and the length of most fog spells


def purge(rows: pd.DataFrame, held) -> pd.DataFrame:
    """Drop from a fitting set every case whose time span touches a held-out season.

    Cases belong to a season by the valid time of their target night. The span of a case runs
    from ``EMBARGO_DAYS`` before its run day (oldest observation it uses) to ``EMBARGO_DAYS``
    after its target night (embargo against serially correlated nights), so a fitting case
    is at least three days away from every held-out case on both sides of the boundary."""
    held = np.asarray(sorted(set(held)), int)
    if len(rows) == 0 or len(held) == 0:
        return rows
    gap = pd.Timedelta(days=EMBARGO_DAYS)
    lo = fog.season_of(pd.to_datetime(rows["run"]) - gap)
    hi = fog.season_of(pd.to_datetime(rows["night"]) + gap)
    touch = np.isin(lo, held) | np.isin(hi, held) | np.isin(rows["season"].to_numpy(int), held)
    return rows[~touch]


def check_fold(f: Fold) -> None:
    """No overlap of seasons; walk-forward folds train and validate strictly before the test."""
    assert not set(f.test) & (set(f.train) | set(f.val)), f
    assert not set(f.train) & set(f.val), f
    if f.walk_forward:
        assert max(f.train + f.val) < min(f.test), f


# --------------------------------------------------------------------------- fitting levels
class Fitted:
    """A level fitted in one fold: hyper-parameters chosen on validation, refit on all
    pre-test rows. ``fit_rows(rows)`` refits with the chosen hyper-parameters (used for the
    out-of-fold predictions of the local LVP layer)."""

    def __init__(self, level: Level, sites: list[str]):
        self.level, self.sites = level, list(sites)
        self.params, self.n_iter, self.epochs = None, None, None
        self.val_pred, self.val_loss = None, np.nan

    # ---- one model on given rows
    def _fit(self, rows, params, n_iter=None, epochs=None, val=None, seeds=None):
        lv = self.level
        if lv.kind == "mlp":
            des = fm.Design(list(lv.cols)).fit(rows)
            net = fm.FogNet(
                params["hidden"],
                params["weight_decay"],
                epochs=epochs,
                seeds=seeds if seeds is not None else range(fm.N_SEEDS),
            )
            if val is not None:
                net.fit(
                    des(rows),
                    rows[list(EVENTS_V)],
                    rows["site"].to_numpy(),
                    des(val),
                    val[list(EVENTS_V)],
                    val["site"].to_numpy(),
                )
            else:
                net.fit(des(rows), rows[list(EVENTS_V)], rows["site"].to_numpy())
            return ("mlp", des, net)
        sites = None if lv.local else self.sites
        des = Design_fit = fm.Design(list(lv.cols), sites).fit(rows)
        m = fm.Nested(lv.kind, params, n_iter=dict(n_iter) if n_iter else None)
        if val is not None and lv.kind == "hgb":
            m.fit(Design_fit(rows), rows[list(EVENTS_V)], Design_fit(val), val[list(EVENTS_V)])
        else:
            m.fit(des(rows), rows[list(EVENTS_V)])
        return ("nested", des, m)

    @staticmethod
    def _predict(model, df):
        kind, des, m = model
        if kind == "mlp":
            return m.predict(des(df), df["site"].to_numpy())
        return m.predict(des(df))

    def select(self, tr, va, fallback_params=None):
        grid = fm.GRIDS["mlp" if self.level.kind == "mlp" else self.level.kind]
        best = None
        if len(va) == 0 or va[list(EVENTS_V)].notna().sum().sum() == 0:
            self.params = fallback_params or grid[len(grid) // 2]
            return self
        for params in grid:
            if self.level.kind == "mlp":
                model = self._fit(tr, params, val=va, seeds=[0])
                epochs = model[2].epochs
            else:
                model = self._fit(tr, params, val=va)
                epochs = None
            P = self._predict(model, va)
            v = fm.val_loss(P, va)
            if best is None or v < best[0]:
                n_iter = dict(model[2].n_iter) if model[0] == "nested" else None
                best = (v, params, n_iter, epochs, P)
        self.val_loss, self.params, self.n_iter, self.epochs, self.val_pred = best
        if self.level.kind == "mlp":  # validation predictions of the 5-seed train-only model
            model = self._fit(tr, self.params, epochs=self.epochs)
            self.val_pred = self._predict(model, va)
            self.val_loss = fm.val_loss(self.val_pred, va)
        return self

    def fit_rows(self, rows):
        return self._fit(rows, self.params, n_iter=self.n_iter, epochs=self.epochs)

    def predict(self, model, df):
        return self._predict(model, df)


def fit_level(level: Level, data: pd.DataFrame, fold: Fold, sites: list[str], fallback=None):
    """Fit ``level`` in ``fold``: returns (fitted, model on train+val, predictor callable).
    For ``local`` levels a dict of per-airport models is used."""
    tr = purge(data[data.season.isin(fold.train)], fold.val + fold.test)  # selection fits: val held out
    va = purge(data[data.season.isin(fold.val)], fold.test)
    full = purge(data[data.season.isin(fold.train + fold.val)], fold.test)  # refit: only the test held out
    if not level.local:
        f = Fitted(level, sites).select(tr, va, fallback)
        model = f.fit_rows(full)
        return f, (lambda df, f=f, model=model: f.predict(model, df)), {"joint": f}
    fits, models = {}, {}
    for s in sites:
        trs, vas = tr[tr.site == s], va[va.site == s]
        if len(trs) == 0:
            continue
        f = Fitted(level, [s]).select(trs, vas, fallback)
        fits[s] = f
        models[s] = f.fit_rows(full[full.site == s])

    def predict(df):
        out = pd.DataFrame(np.nan, index=df.index, columns=list(EVENTS_V))
        for s, m in models.items():
            r = df.site == s
            if r.any():
                out.loc[r] = fits[s].predict(m, df[r]).to_numpy()
        return out

    first = next(iter(fits.values())) if fits else None
    return first, predict, fits


def oof_target(
    level: Level, fitted, data: pd.DataFrame, fold: Fold, sites: list[str], target: str
) -> pd.DataFrame:
    """Out-of-fold V predictions at ``target`` over the pre-test seasons: each season q is
    predicted by the level refitted (same hyper-parameters) on the other pre-test seasons."""
    pre = purge(data[data.season.isin(fold.train + fold.val)], fold.test)
    tgt = pre[pre.site == target]
    out = []
    for q in sorted(tgt.season.unique()):
        rows = purge(pre[pre.season != q], (q,))
        if level.local:
            rows = rows[rows.site == target]
            f = fitted.get(target) if isinstance(fitted, dict) else None
            if f is None or len(rows) == 0:
                continue
        else:
            f = fitted["joint"]
        if len(rows) == 0:
            continue
        model = f.fit_rows(rows)
        q_rows = tgt[tgt.season == q]
        out.append(f.predict(model, q_rows))
    return pd.concat(out) if out else pd.DataFrame(columns=list(EVENTS_V))


def lvp_layer(oof: pd.DataFrame, data: pd.DataFrame, use_ceiling: bool) -> fm.LocalLayer:
    rows = data.loc[oof.index]
    g = fm.frac_logit(rows["gefs_ceil300"], fog.N_MEMBERS["gefs"]) if use_ceiling else None
    return fm.LocalLayer(use_ceiling).fit(oof["v800"].to_numpy(), g, rows["lvp"].to_numpy())


def apply_layer(layer: fm.LocalLayer, p800, rows: pd.DataFrame) -> np.ndarray:
    g = fm.frac_logit(rows["gefs_ceil300"], fog.N_MEMBERS["gefs"]) if layer.use_ceiling else None
    return layer.predict(np.asarray(p800, float), g)


# --------------------------------------------------------------------------- running a fold
def run_fold(
    cases: pd.DataFrame,
    fold: Fold,
    levels: list[str],
    k: int = 1,
    issues=("morning",),
    sites=fog.SITES_IFS,
    log=print,
    lvp: bool = True,
    transform=None,
):
    """Predictions of every level for the test rows of ``fold`` (night k, given issues).

    ``transform(train_like_rows) -> rows`` (optional) modifies the training+validation rows
    only (used by the canaries). Returns (pred table, info dict)."""
    check_fold(fold)
    d = cases[(cases.night_k == k) & cases.site.isin(sites)]
    test = d[d.season.isin(fold.test) & d.site.isin(fold.score_sites) & d.issue.isin(issues)].copy()
    info = {"fold": fold.name, "params": {}, "val_loss": {}, "val_pred": {}, "weights": {}}
    out = test[["site", "run", "night_k", "issue", "night", "season", "month"]].copy()
    pre_all = purge(d[d.season.isin(fold.train + fold.val)], fold.test)
    if transform is not None:
        pre_all = transform(pre_all)
    # references (computed walk-forward in the case table)
    for e in fog.EVENTS_V + ("lvp",):
        out[f"C_{e}"] = test.get(f"p_C_{e}", pd.Series(np.nan, index=test.index))
        out[f"P_{e}"] = test.get(f"p_P_{e}", pd.Series(np.nan, index=test.index))
        out[f"y_{e}"] = test[e]
        out[f"y2_{e}"] = test[f"{e}_2"]
        out[f"prev_{e}"] = test[f"prev_{e}"]
    out["L0_pool"] = test["l0_pool"]
    out["L0_gefs"] = test["gefs_l0g"]
    fitted_store = {}
    for name in levels:
        if name in ("L4w", "L4m"):
            continue
        lv = LEVELS[name]
        iss_list = issues if lv.obs else ("morning",)
        for iss in iss_list:
            data = pre_all[pre_all.issue == iss]
            fb = None
            if name == "L1-local" and "L1" in fitted_store:
                fb = fitted_store["L1"].params
            t0 = time.time()
            f, predict, fits = fit_level(lv, data, fold, list(sites), fb)
            if f is None:
                continue
            rows = test if not lv.obs else test[test.issue == iss]
            P = predict(rows) if len(rows) else pd.DataFrame(columns=list(EVENTS_V), dtype=float)
            for e in EVENTS_V:
                out.loc[rows.index, f"{name}_{e}"] = P[e].to_numpy()
            key = name if not lv.obs else f"{name}@{iss}"
            info["params"][key] = f.params if not lv.local else {s: x.params for s, x in fits.items()}
            info["val_loss"][key] = f.val_loss if not lv.local else np.nan
            if iss == "morning" and not lv.local:
                fitted_store[name] = f
                info["val_pred"][name] = f.val_pred
            if lvp:
                for t in TARGETS:
                    if t not in fold.score_sites or not (rows.site == t).any():
                        continue
                    trow = data[(data.site == t) & data.season.isin(fold.train + fold.val)]
                    if trow["lvp"].notna().sum() == 0:
                        continue
                    oof = oof_target(lv, fits, data, fold, list(sites), t)
                    if len(oof) == 0:
                        continue
                    layer = lvp_layer(oof, data, lv.ceiling_layer)
                    r = rows.site == t
                    out.loc[rows.index[r], f"{name}_lvp"] = apply_layer(layer, P.loc[r, "v800"], rows[r])
                    info.setdefault("oof", {})[(name, t, iss)] = oof
            log(f"    {fold.name} k={k} {name}@{iss}: {time.time() - t0:.0f} s")
    # combinations of L1c, L2, L3 (V events, and LVP through the members' layers' p800)
    if {"L4w", "L4m"} & set(levels) and all(m in fitted_store for m in COMBO_MEMBERS):
        va = pre_all[(pre_all.issue == "morning") & pre_all.season.isin(fold.val)]
        vp = [info["val_pred"][m] for m in COMBO_MEMBERS]
        w = fm.simplex_weights(vp, va) if len(va) else np.full(3, 1 / 3)
        info["weights"]["L4w"] = w.tolist()
        for name, ww in (("L4w", w), ("L4m", np.full(3, 1 / 3))):
            if name not in levels:
                continue
            for e in EVENTS_V:
                out[f"{name}_{e}"] = sum(wi * out[f"{m}_{e}"] for wi, m in zip(ww, COMBO_MEMBERS))
            if lvp and all(f"{m}_lvp" in out for m in COMBO_MEMBERS):
                out[f"{name}_lvp"] = sum(wi * out[f"{m}_lvp"] for wi, m in zip(ww, COMBO_MEMBERS))
            info["val_pred"][name] = fm.pool(vp, ww)
    return out, info


# --------------------------------------------------------------------------- scoring
MIN_EVENTS, MIN_BLOCKS = 20, 30  # "n/r" below these (plan, section 7)


def systems_in(pred: pd.DataFrame, event: str) -> list[str]:
    return [
        c[: -len(event) - 1]
        for c in pred.columns
        if c.endswith(f"_{event}") and not c.startswith(("y_", "y2_", "prev_", "p_"))
    ]


def scored_columns(pred: pd.DataFrame, event: str, systems) -> dict:
    """Forecast columns ``score_scope`` scores: the systems present plus C and P."""
    cols = {s: f"{s}_{event}" for s in systems if f"{s}_{event}" in pred}
    for ref in ("C", "P"):
        if f"{ref}_{event}" in pred and ref not in cols:
            cols[ref] = f"{ref}_{event}"
    return cols


def scored_rows(pred: pd.DataFrame, event: str, systems, truth: str = "y") -> pd.DataFrame:
    """The identical cases ``score_scope`` scores (every system, C, P and the truth finite)."""
    return pred.dropna(subset=list(scored_columns(pred, event, systems).values()) + [f"{truth}_{event}"])


def score_scope(
    pred: pd.DataFrame,
    event: str,
    systems: list[str],
    scope: str,
    block_days: int = 7,
    n_boot: int = 1000,
    seed: int = 0,
    pairs: list[tuple[str, str]] | None = None,
    truth: str = "y",
) -> tuple[list[dict], list[dict]]:
    """Scores of ``systems`` on identical cases (rows where every system and the truth are
    finite). Returns (metric rows, paired-difference rows). Brier with a block bootstrap of
    ``block_days``-day blocks of the target night (same blocks at every airport), BSS
    against C and against P, logarithmic score, ROC and PR areas, CORP decomposition,
    Diebold-Mariano p-values."""
    from awr.postprocess.evaluation import corp_decomposition, diebold_mariano
    from awr.verify import bootstrap_brier, date_blocks, roc_auc

    cols = scored_columns(pred, event, systems)
    df = pred.dropna(subset=list(cols.values()) + [f"{truth}_{event}"])
    if df.empty:
        return [], []
    o = df[f"{truth}_{event}"].to_numpy(float)
    P = {s: np.clip(df[c].to_numpy(float), 0, 1) for s, c in cols.items()}
    blocks = date_blocks(df["night"], block_days)
    n_ev, n_bl = int(o.sum()), len(np.unique(blocks))
    reportable = n_ev >= MIN_EVENTS and n_bl >= MIN_BLOCKS
    ref_pairs = [(s, r) for s in P for r in ("C", "P") if r in P and s != r and not (s == "P" and r == "C")]
    all_pairs = list(dict.fromkeys(ref_pairs + [p for p in (pairs or []) if p[0] in P and p[1] in P]))
    bc = bootstrap_brier(P, o, blocks, p_ref=P.get("C"), n_boot=n_boot, seed=seed, pairs=all_pairs)
    bp = bootstrap_brier(P, o, blocks, p_ref=P.get("P"), n_boot=n_boot, seed=seed) if "P" in P else None
    rows, prs = [], []
    for s, p in P.items():
        cd = corp_decomposition(p, o) if 0 < n_ev < len(o) else {"mcb": np.nan, "dsc": np.nan, "unc": np.nan}
        r = {
            "scope": scope,
            "event": event,
            "truth": truth,
            "system": s,
            "n": len(o),
            "n_events": n_ev,
            "base_rate": o.mean(),
            "n_blocks": n_bl,
            "reportable": reportable,
            "bs": bc["ci"][s]["bs"],
            "bs_lo": bc["ci"][s]["bs_lo"],
            "bs_hi": bc["ci"][s]["bs_hi"],
            "bss_C": bc["ci"][s].get("bss"),
            "bss_C_lo": bc["ci"][s].get("bss_lo"),
            "bss_C_hi": bc["ci"][s].get("bss_hi"),
            "logs": float(fog.log_score(p, o).mean()),
            "auc": roc_auc(p, o),
            "pr_auc": fog.pr_auc(p, o),
            "mcb": cd["mcb"],
            "dsc": cd["dsc"],
            "unc": cd["unc"],
        }
        if bp is not None:
            r.update(bss_P=bp["ci"][s]["bss"], bss_P_lo=bp["ci"][s]["bss_lo"], bss_P_hi=bp["ci"][s]["bss_hi"])
        rows.append(r)
    for a, b in all_pairs:
        dd = bc["diff"][f"{a}-{b}"]
        la, lb = (P[a] - o) ** 2, (P[b] - o) ** 2
        dm = diebold_mariano(la, lb, df["night"].to_numpy(), lag=block_days)
        prs.append(
            {
                "scope": scope,
                "event": event,
                "truth": truth,
                "a": a,
                "b": b,
                "n": len(o),
                "n_events": n_ev,
                "reportable": reportable,
                "dbs": dd["dbs"],
                "dbs_lo": dd["dbs_lo"],
                "dbs_hi": dd["dbs_hi"],
                "frac_a_better": dd["frac_a_better"],
                "dm_p": dm["dm_p"],
                "dlogs": float(fog.log_score(P[a], o).mean() - fog.log_score(P[b], o).mean()),
            }
        )
    return rows, prs


def daily_loss_autocorr(pred: pd.DataFrame, a: str, b: str, event: str, lag_days: int = 14) -> float:
    """Autocorrelation at ``lag_days`` (calendar days) of the daily mean Brier difference a - b
    (the plan's check of the bootstrap block length)."""
    df = pred.dropna(subset=[f"{a}_{event}", f"{b}_{event}", f"y_{event}"])
    o = df[f"y_{event}"].to_numpy(float)
    d = (df[f"{a}_{event}"] - o) ** 2 - (df[f"{b}_{event}"] - o) ** 2
    s = d.groupby(pd.to_datetime(df["night"]).to_numpy()).mean()
    s = s.reindex(pd.date_range(s.index.min(), s.index.max(), freq="D"))
    x = s - s.mean()
    num = (x * x.shift(lag_days)).sum()
    den = (x * x).sum()
    return float(num / den) if den > 0 else np.nan

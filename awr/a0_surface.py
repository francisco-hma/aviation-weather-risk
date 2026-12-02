"""Phase 7, block M2: inference artifacts of the surface A0 arms (plan v4, sections 5.2-5.4).

Each A0 is ONE object with a SHA-256 (the "inference hash"): weights or procedure plus everything its
prediction needs, so that evidence can be indexed by it (plan 10).

* **Wind** (``wind_artifact``): the principal system of phase 1, IFS + GEFS pooled, labelled
  "procedimiento congelado con adaptación causal de 90 días" (the speed correction is the walk-forward
  ratio of the last 90 days: causal, but it crosses the 2025 cut in the test), and the sensitivity version
  without the correction.  There is no fitted weight; the state that is updated is the 90-day factor.
  LEMD and LEMG run through the frozen code (``awr.pipeline.case_counts``); the ten new airports through
  ``awr.crosswind_spain``.  Both use the SAME procedure (``wind_model_predict``).
* **Fog** (``fog_artifact``): level L1 of phase 3, fitted by the frozen code in fold ``S2024``
  (``awr.fog_pipeline.make_folds("final")``: tests season 2024-25; every training and validation label is
  before 2024-07-01; eight airports), serialised with its weights, and the airport adapter of plan 5.3:
  for an airport that is not one of the eight, the three nested stages run eight times, once per source
  airport (its indicator on, the others off) and the probabilities are averaged with equal weights.

Reproduction (plan 5.4): ``reproduce_wind`` against ``results/phase1`` (LEMD and LEMG, bit by bit) and
``reproduce_fog`` against the S2024 rows of LEMD and LEMG in ``results/phase3/predictions.parquet``
(difference <= 1e-9).  Predictions for the new airports are made by ``predict_wind_new`` and
``predict_fog_new``, which read ONLY through ``awr.custody.DevReader`` (nothing from 2025 on).

Commands (``python -m awr.a0_surface``): ``build``, ``reproduce {wind,fog}``, ``status``,
``predict {wind,fog} --airports ...``.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import inspect
import json
import sys
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pandas as pd

from awr import crosswind_spain as cs
from awr import fog
from awr import fog_models as fm
from awr import fog_pipeline as fp
from awr import pipeline as P
from awr import verify as V
from awr.config import DATA_DIR
from awr.crosswind import GUST_EVENTS, pooled_probability
from awr.postprocess.logistic import Logistic

REPO = Path(__file__).resolve().parent.parent
A0_DIR = REPO / "results" / "phase7" / "a0"
FROZEN3 = REPO / "results" / "phase3" / "frozen_choices.json"
OPENED3 = REPO / "results" / "phase3" / "test_opened.json"
PHASE1_SCRIPT = REPO / "scripts" / "phase1_crosswind.py"
ARTIFACT_VERSION = 1

# plan 5.4: these seven must keep matching the hashes of results/phase3/frozen_choices.json
WIND_MODULES = ("awr/verify.py", "awr/correction.py", "awr/crosswind.py", "awr/fog.py", "awr/fog_models.py",
                "awr/runways.py", "awr/pipeline.py")
FOG_MODULES = WIND_MODULES + ("awr/fog_pipeline.py", "awr/postprocess/logistic.py", "awr/config.py")
WIND_LABEL = "procedimiento congelado con adaptación causal de 90 días"
WIND_LABEL_NOCORR = "procedimiento congelado sin corrección (sensibilidad)"
WIND_MODELS = ("ifs", "gefs")
WINDOW_DAYS, MIN_DAYS, CLIP = 90, 20, (0.5, 2.0)  # asserted equal to scripts/phase1_crosswind.py
LEARN_MONTHS = pd.period_range("2020-10", "2024-12", freq="M").strftime("%Y-%m").tolist()
MAIN_EVENTS = ("E2_20", "E3")  # the gust events: IFS + GEFS only (E1 events also pool AIFS in phase 1)
FOG_FOLD = "S2024"
FOG_SOURCE_SITES = tuple(fog.SITES_IFS)  # the eight airports of the S-folds (LEMD is the reference level)


class FrozenCodeError(RuntimeError):
    """A frozen module changed since phase 3 froze it (plan 5.4: they must keep matching)."""


# =========================================================================== hashes
def sha256_file(path: Path | str) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def canonical(obj) -> bytes:
    """Canonical JSON (sorted keys, no spaces, Python's round-trip float repr)."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def inference_hash(payload: dict) -> str:
    """SHA-256 of the payload without its own ``inference_sha256`` field."""
    return hashlib.sha256(canonical({k: v for k, v in payload.items() if k != "inference_sha256"})).hexdigest()


def function_digest(*funcs) -> str:
    """Digest of the source of the functions that make a prediction (comments and docstrings included)."""
    h = hashlib.sha256()
    for f in funcs:
        h.update(inspect.getsource(f).encode())
    return h.hexdigest()


def frozen_code_hashes(names, frozen: Path = FROZEN3, check: bool = True) -> dict[str, str]:
    """The ``code_sha256`` of phase 3's frozen choices for ``names``; with ``check`` each one must equal the
    SHA-256 of the file as it is now."""
    rec = json.loads(Path(frozen).read_text())["code_sha256"]
    out = {n: rec[n] for n in names}
    if check:
        bad = [n for n, h in out.items() if sha256_file(REPO / n) != h]
        if bad:
            raise FrozenCodeError(f"frozen modules changed since phase 3: {bad}")
    return out


_PHASE1 = None


def phase1_script():
    """``scripts/phase1_crosswind.py`` loaded as a module (it only defines functions and constants on import):
    the factor procedure ``factors_for`` and the constants are the script's own."""
    global _PHASE1
    if _PHASE1 is None:
        spec = importlib.util.spec_from_file_location("awr_phase1_crosswind", PHASE1_SCRIPT)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["awr_phase1_crosswind"] = mod
        spec.loader.exec_module(mod)
        _PHASE1 = mod
    return _PHASE1


# =========================================================================== wind: the procedure
def members_from_parts(parts: list[pd.DataFrame], model: str, end: pd.Timestamp, max_lead: int = 72):
    """Members as 2D arrays (case x member), the tail of ``awr.pipeline.load_members`` on month tables read by
    the caller (cases: 0 < lead <= max_lead, init >= VERIF_START, valid < ``end``).  ``(cases, arrays)`` or None."""
    cols = ["init_time", "lead_h", "valid_time", "member", "u10", "v10"] + (["gust"] if model in P.GUST_MODELS else [])
    kept = []
    for d in parts:
        d = d[cols]
        kept.append(d[(d["lead_h"] > 0) & (d["lead_h"] <= max_lead) & (d["init_time"] >= P.VERIF_START)
                      & (d["valid_time"] < end)])
    if not kept:
        return None
    df = pd.concat(kept, ignore_index=True)
    if df.empty:
        return None
    codes, uniq = pd.factorize(pd.MultiIndex.from_arrays([df["init_time"], df["lead_h"]]), sort=True)
    cases = uniq.to_frame(index=False, name=["init_time", "lead_h"])
    vt = df.groupby(codes)["valid_time"].first()
    cases["valid_time"] = vt.reindex(np.arange(len(cases))).to_numpy()
    mem = df["member"].to_numpy(int)
    nmem = int(mem.max()) + 1
    arrs = {}
    for c in ("u10", "v10", "gust"):
        if c in df:
            a = np.full((len(cases), nmem), np.nan, dtype=np.float32)
            a[codes, mem] = df[c].to_numpy(np.float32)
            arrs[c] = a
    return cases, arrs


def wind_model_predict(counts_fn, cases: pd.DataFrame, arrs: dict, obs: pd.DataFrame, model: str):
    """Per-case counts of one model, raw and with the 90-day factor, for the events ``counts_fn`` knows.

    ``counts_fn(cases, arrs, sf=None, gf=None)`` returns ``k_<event>``, ``n_<event>``, ``mean_speed`` and
    ``mean_gspd`` per case.  The factors are ``scripts/phase1_crosswind.factors_for``: ratio observed /
    ensemble-mean speed (or gust speed) over the pairs with valid time in [D - 90, D), per model, airport
    and lead block, clipped to [0.5, 2.0], 1 with fewer than 20 days.  Returns ``(table, factors)``; the
    table has the layout of ``process_model_site`` of the phase-1 script."""
    ph1 = phase1_script()
    raw = counts_fn(cases, arrs)
    sf, gf, fac = ph1.factors_for(cases, raw, obs, model in P.GUST_MODELS)
    cor = counts_fn(cases, arrs, sf, gf)
    out = cases.copy()
    out["block"] = P.lead_block(out["lead_h"].to_numpy())
    out["f_speed"], out["f_gust"] = sf, gf
    events = [c[2:] for c in raw.columns if c.startswith("k_")]
    for e in events:
        out[f"k_raw_{e}"], out[f"n_raw_{e}"] = raw[f"k_{e}"], raw[f"n_{e}"]
        out[f"k_cor_{e}"], out[f"n_cor_{e}"] = cor[f"k_{e}"], cor[f"n_{e}"]
    out["mean_speed_raw"], out["mean_gspd_raw"] = raw["mean_speed"], raw["mean_gspd"]
    return out, fac.assign(model=model)


def pooled_probabilities(per_model: dict[str, pd.DataFrame], events, models=WIND_MODELS) -> pd.DataFrame:
    """Wide table of probabilities ``p_<model|pool>_<raw|cor>_<event>``: k / n per model and the IFS + GEFS
    pooled probability (every member weighs the same; a case needs both models), the formulas of
    ``assemble`` in the phase-1 script."""
    keys = ["init_time", "lead_h", "valid_time", "block"]
    wide = None
    for m in models:
        df = per_model[m]
        cols = [c for c in df.columns if c.startswith(("k_", "n_"))]
        d = df[keys + cols].rename(columns={c: f"{m}_{c}" for c in cols})
        wide = d if wide is None else wide.merge(d, on=keys, how="outer")
    new = {}
    for e in events:
        for v in ("raw", "cor"):
            ks, ns = [], []
            for m in models:
                kk, nn = wide[f"{m}_k_{v}_{e}"].to_numpy(float), wide[f"{m}_n_{v}_{e}"].to_numpy(float)
                with np.errstate(all="ignore"):
                    new[f"p_{m}_{v}_{e}"] = np.where(nn > 0, kk / nn, np.nan)
                ks.append(kk)
                ns.append(nn)
            both = np.all([np.isfinite(new[f"p_{m}_{v}_{e}"]) for m in models], axis=0)
            new[f"p_pool_{v}_{e}"] = np.where(both, pooled_probability(ks, ns), np.nan)
    return pd.concat([wide[keys], pd.DataFrame(new, index=wide.index)], axis=1)


def spain_counts_fn(specs):
    """``counts_fn`` of ``wind_model_predict`` for the new airports: every spec's counts side by side."""
    def fn(cases, arrs, sf=None, gf=None):
        parts = [cs.case_counts(cases, arrs, s, sf, gf) for s in specs]
        out = pd.concat([parts[0]] + [p.drop(columns=["mean_speed", "mean_gspd"]) for p in parts[1:]], axis=1)
        return out
    return fn


def frozen_counts_fn(site: str):
    """``counts_fn`` for LEMD / LEMG: the frozen ``awr.pipeline.case_counts``."""
    return lambda cases, arrs, sf=None, gf=None: P.case_counts(cases, arrs, site, sf, gf)


# =========================================================================== wind: the artifact
def wind_specs(airports=None, assignment=cs.E4_PATH, runways=None) -> dict[str, dict]:
    """Events of each new airport in the artifact: the effective one (E4) and the secondaries of plan 4.1."""
    airports = airports or pd.read_csv(assignment)["icao"].tolist()
    out = {}
    for a in airports:
        eff = cs.effective_event(a, assignment, runways)
        out[a] = {
            "effective": None if eff is None else eff.event_id,
            "events": {eid: asdict(cs.event_spec(a, eid, runways)) for eid in cs.event_ids(a)},
        }
    return out


def wind_artifact(variant: str = "corrected", assignment=cs.E4_PATH, runways=None) -> dict:
    """The A0 wind artifact (``variant`` ``corrected`` or ``raw``) with its inference hash."""
    if variant not in ("corrected", "raw"):
        raise ValueError(variant)
    ph1 = phase1_script()
    if (ph1.WINDOW_DAYS, ph1.MIN_DAYS, tuple(ph1.CLIP)) != (WINDOW_DAYS, MIN_DAYS, CLIP):
        raise FrozenCodeError("the correction constants of scripts/phase1_crosswind.py changed")
    fns = (members_from_parts, wind_model_predict, pooled_probabilities, spain_counts_fn, frozen_counts_fn,
           cs.indicator, cs.case_counts, cs.member_speed_dir, cs.observed_table, cs.clean_reports,
           cs.observed_labels, cs.in_local_window)
    payload = {
        "artifact_version": ARTIFACT_VERSION,
        "name": "wind_A0" if variant == "corrected" else "wind_A0_nocorr",
        "arm": "A0",
        "risk": "wind",
        "variant": variant,
        "label": WIND_LABEL if variant == "corrected" else WIND_LABEL_NOCORR,
        "pooling": "IFS ENS + GEFS, every member weighs the same; a case needs both models",
        "procedure": {
            "speed_correction": variant == "corrected",
            "window_days": WINDOW_DAYS, "min_days": MIN_DAYS, "clip": list(CLIP),
            "factor_per": "model x airport x lead block (0-24, 24-48, 48-72 h)",
            "pairs": "valid time in [D - 90 d, D) for the issue day D at 00 UTC; obs speed = report within 10 min, "
                     "obs gust = window max with >= 4 reports",
            "leads_h": list(range(9, 73, 3)), "models": list(WIND_MODELS), "latency_h": P.LATENCY_H,
            "frozen_sites": ["LEMD", "LEMG"],
        },
        "weights": None,
        "state_updated": "the 90-day factor" if variant == "corrected" else None,
        "frozen_code_sha256": frozen_code_hashes(WIND_MODULES),
        "recipe": {"scripts/phase1_crosswind.py": sha256_file(PHASE1_SCRIPT),
                   "results/phase3/frozen_choices.json": sha256_file(FROZEN3)},
        "adapter": {
            "module": "awr/crosswind_spain.py",
            "functions_sha256": function_digest(*fns),
            "e4_event_assignment_sha256": sha256_file(assignment),
            "airports": wind_specs(assignment=assignment, runways=runways),
            "runways_json_sha256": sha256_file(cs.RUNWAYS_JSON),
        },
        "reproduction_reference": "results/phase1 (LEMD, LEMG), pool_raw / pool_cor of E1_20, E2_20, E3; "
                                  "per-case probabilities against $AWR_DATA_DIR/phase1/verif_<site>.parquet",
    }
    payload["inference_sha256"] = inference_hash(payload)
    return payload


# =========================================================================== wind: reproduction
def published_scores(wide: pd.DataFrame, events=MAIN_EVENTS) -> dict:
    """``{(event, system): (n, n_events, bs)}`` for the common sample, all leads >= 9 h, the way
    ``verify_site`` of the phase-1 script scores it (same cases for every system)."""
    ph1 = phase1_script()
    out = {}
    for e in events:
        ok = wide[e].notna() & (wide["block"] != "") & (wide["lead_h"] >= P.MIN_LEAD_H)
        for r in ph1.REFS:
            ok &= wide[f"{r}_{e}"].notna()
        for s in ("ifs", "gefs", "pool"):
            ok &= wide[f"p_{s}_raw_{e}"].notna() & wide[f"p_{s}_cor_{e}"].notna()
        o = wide.loc[ok, e].to_numpy(float)
        for v in ("raw", "cor"):
            p = wide.loc[ok, f"p_pool_{v}_{e}"].to_numpy(float)
            out[(e, f"pool_{v}")] = (int(ok.sum()), int(o.sum()), float(V.brier(p, o)))
    return out


def reproduce_wind(sites=("LEMD", "LEMG"), log=print) -> dict:
    """Run the A0 procedure on LEMD and LEMG and compare with the published phase-1 results.

    * the per-case probabilities of both variants (``p_<ifs|gefs|pool>_<raw|cor>_<event>`` of the common
      sample) against ``$AWR_DATA_DIR/phase1/verif_<site>.parquet`` (bit by bit), when that file exists;
    * ``n``, ``n_events`` and the Brier score of ``pool_raw`` and ``pool_cor`` for E1_20, E2_20 and E3
      against ``results/phase1/metrics.csv`` (common sample, all leads; the csv keeps 5 significant digits)."""
    ph1 = phase1_script()
    frozen_code_hashes(WIND_MODULES)
    metrics = pd.read_csv(REPO / "results" / "phase1" / "metrics.csv")
    res = {"sites": {}, "ok": True}
    for site in sites:
        log(f"{site}: observations")
        obs, _, _, wf = P.build_observations(site, ph1.END)
        per_model = {}
        for m in WIND_MODELS:
            log(f"{site} {m}: members and factors")
            loaded = P.load_members(m, site, ph1.END)
            cases, arrs = loaded
            per_model[m], _ = wind_model_predict(frozen_counts_fn(site), cases, arrs, obs, m)
            del arrs
        log(f"{site}: pooling and references")
        mine = pooled_probabilities(per_model, list(GUST_EVENTS))
        # assemble() of the phase-1 script on top of the SAME per-model tables gives the references
        wide = ph1.assemble(site, per_model, obs, wf)
        rec = {"max_abs_diff_vs_script_assemble": 0.0, "cases": int(len(wide))}
        mine_a = _aligned(mine, wide)
        for c in [c for c in mine.columns if c.startswith("p_")]:
            a, b = wide[c].to_numpy(float), mine_a[c].to_numpy(float)
            if not np.array_equal(a, b, equal_nan=True):
                rec["max_abs_diff_vs_script_assemble"] = float(np.nanmax(np.abs(a - b)))
                res["ok"] = False
        verif = DATA_DIR / "phase1" / f"verif_{site}.parquet"
        if verif.is_file():
            pub = _aligned(pd.read_parquet(verif), wide)
            # IFS and GEFS columns of every event, and the pooled columns of the gust events (the E1 pools also
            # contain AIFS in phase 1, which is not part of A0)
            pcols = [c for c in wide.columns if c in pub and (
                c.startswith(("p_ifs_", "p_gefs_")) or (c.startswith("p_pool_") and c.endswith(tuple(GUST_EVENTS))))]
            bit = {c: bool(np.array_equal(wide[c].to_numpy(float), pub[c].to_numpy(float), equal_nan=True)) for c in pcols}
            rec["verif_parquet"] = {"columns": len(pcols), "bit_identical": all(bit.values()),
                                    "differing": [c for c, v in bit.items() if not v][:10]}
            res["ok"] &= rec["verif_parquet"]["bit_identical"]
        scores = published_scores(wide)
        pub_rows = []
        for (e, system), (n, nev, bs) in scores.items():
            row = metrics[(metrics.site == site) & (metrics.event == e) & (metrics["sample"] == "common")
                          & (metrics.block == "all") & (metrics.system == system)].iloc[0]
            good = (int(row["n"]) == n and int(row["n_events"]) == nev and float(f"{bs:.5g}") == float(row["bs"]))
            pub_rows.append({"event": e, "system": system, "n": n, "n_events": nev, "bs": bs,
                             "published_bs": float(row["bs"]), "match": bool(good)})
            res["ok"] &= bool(good)
        rec["scores"] = pub_rows
        res["sites"][site] = rec
        log(f"{site}: {'OK' if all(r['match'] for r in pub_rows) else 'MISMATCH'}")
        del per_model, wide
    return res


def _aligned(frame: pd.DataFrame, ref: pd.DataFrame) -> pd.DataFrame:
    """``frame`` rows in the order of ``ref`` (matched on init time and lead)."""
    return frame.set_index(["init_time", "lead_h"]).reindex(pd.MultiIndex.from_frame(ref[["init_time", "lead_h"]]))


# =========================================================================== wind: new airports
def available_months(reader, model: str, icao: str, root: str = "ens", months=LEARN_MONTHS) -> list[str]:
    """Learning months of ``root/model/icao`` present in the reader's allow-list."""
    have = set(reader.files)
    out = []
    for mo in months:
        rel = f"{root}/{model}/{icao}/{mo}.parquet"
        if rel in have or f"phase7/dev/{rel}" in have:
            out.append(mo)
    return out


def wind_times(metar: pd.DataFrame) -> pd.DatetimeIndex:
    """3-hourly valid times from the first whole day to the last 3-hour mark of the METAR, as ``build_observations``."""
    return pd.date_range(metar["valid"].min().ceil("D"), metar["valid"].max().floor("3h"), freq="3h")


def predict_wind_new(icao: str, reader, variant_events: str = "all", log=print) -> pd.DataFrame:
    """A0 wind probabilities for a new airport in the learning period, read through ``reader`` (a
    ``DevReader``): per case (init, lead) ``p_<ifs|gefs|pool>_<raw|cor>_<event>`` for the airport's events
    plus the observed labels.  ``variant_events``: ``effective`` (the E4 event only) or ``all`` (also the
    secondaries of plan 4.1).  Raises if a model has no month in the allow-list."""
    eff = cs.effective_event(icao)
    ids = [eff.event_id] if (variant_events == "effective" and eff is not None) else list(cs.event_ids(icao))
    specs = [cs.event_spec(icao, e) for e in ids]
    metar = reader.metar(icao)
    obs = cs.observed_table(metar, specs, wind_times(metar))
    per_model = {}
    for m in WIND_MODELS:
        months = available_months(reader, m, icao)
        if not months:
            raise FileNotFoundError(f"{icao}: no {m} ensemble month in the development allow-list yet")
        parts = [reader.ens(m, icao, mo) for mo in months]
        loaded = members_from_parts(parts, m, pd.Timestamp("2025-01-01", tz="UTC"))
        cases, arrs = loaded
        log(f"{icao} {m}: {len(cases)} cases, months {months[0]}..{months[-1]} ({len(months)})")
        per_model[m], _ = wind_model_predict(spain_counts_fn(specs), cases, arrs, obs, m)
        del arrs
    wide = pooled_probabilities(per_model, ids)
    for m in WIND_MODELS:
        wide[f"f_speed_{m}"] = wide[["init_time", "lead_h"]].merge(per_model[m][["init_time", "lead_h", "f_speed"]],
                                                                    how="left")["f_speed"].to_numpy()
    lab = obs.set_index("valid_time")[[c for c in obs.columns if c in ids or c.endswith("_novrb")]]
    wide = wide.merge(lab.add_prefix("label_"), left_on="valid_time", right_index=True, how="left")
    wide.insert(0, "icao", icao)
    return wide


# =========================================================================== fog: serialisation
def _dump_nested(des: fm.Design, m: fm.Nested) -> dict:
    stages = {}
    for ev, st in m.stages.items():
        if isinstance(st, fm.Constant):
            stages[ev] = {"type": "constant", "p": float(st.p)}
        elif isinstance(st, fm.LogitStage):
            stages[ev] = {"type": "logit", "l2": float(st.l2), "model": st.m.to_dict()}
        else:  # pragma: no cover - L1 is a ridge logistic
            raise TypeError(f"cannot serialise {type(st).__name__}")
    return {"columns": list(des.columns), "sites": list(des.sites), "fill": {k: float(v) for k, v in des.fill_.items()},
            "kind": m.kind, "params": dict(m.params), "stages": stages}


def _load_nested(d: dict) -> tuple[fm.Design, fm.Nested]:
    des = fm.Design(d["columns"], d["sites"])
    des.fill_ = dict(d["fill"])
    m = fm.Nested(d["kind"], dict(d["params"]))
    for ev, s in d["stages"].items():
        if s["type"] == "constant":
            st = fm.Constant(np.array([0.0]))
            st.p = s["p"]
        else:
            st = fm.LogitStage(s["l2"])
            st.m = Logistic.from_dict(s["model"])
        m.stages[ev] = st
    return des, m


def _dump_layer(layer: fm.LocalLayer) -> dict:
    return {"use_ceiling": bool(layer.use_ceiling), "gfill": float(layer.gfill_),
            "const": None if layer.const_ is None else float(layer.const_),
            "model": None if layer.const_ is not None else layer.m.to_dict()}


def _load_layer(d: dict) -> fm.LocalLayer:
    layer = fm.LocalLayer(d["use_ceiling"])
    layer.gfill_, layer.const_ = d["gfill"], d["const"]
    if d["model"] is not None:
        layer.m = Logistic.from_dict(d["model"])
    return layer


class FogL1:
    """A fitted fog L1 (fold ``S2024``) rebuilt from its artifact payload.  ``predict`` gives the nested V
    probabilities; an airport outside the eight source airports goes through the plan's adapter."""

    def __init__(self, payload: dict):
        self.payload = payload
        self.design, self.nested = _load_nested(payload["model"])
        self.sites = list(payload["sites"])
        self.layers = {t: _load_layer(d) for t, d in payload["layers"].items()}

    def predict(self, df: pd.DataFrame) -> pd.DataFrame:
        """``v1500, v800, v550`` for every row of ``df`` (columns: the design's, and ``site``)."""
        out = pd.DataFrame(np.nan, index=df.index, columns=list(fog.EVENTS_V))
        own = df["site"].isin(self.sites).to_numpy()
        if own.any():
            out.loc[own] = self.nested.predict(self.design(df[own])).to_numpy()
        if (~own).any():
            out.loc[~own] = self.adapter(df[~own]).to_numpy()
        return out

    def adapter(self, df: pd.DataFrame) -> pd.DataFrame:
        """Plan 5.3: the three nested stages once per source airport (``site`` set to it; the first, LEMD,
        is the reference level, so setting it switches every site indicator off), probabilities of
        V1500, V800 and V550 averaged with equal weights."""
        acc = None
        for s in self.sites:
            p = self.nested.predict(self.design(df.assign(site=s)))
            acc = p if acc is None else acc + p
        return acc / len(self.sites)

    def lvp(self, df: pd.DataFrame, p800) -> np.ndarray:
        """Approximate LVP of the target airports through their local layer (NaN elsewhere)."""
        out = np.full(len(df), np.nan)
        p800 = np.asarray(p800, float)
        for t, layer in self.layers.items():
            r = (df["site"] == t).to_numpy()
            if r.any():
                out[r] = fp.apply_layer(layer, p800[r], df[r])
        return out


# =========================================================================== fog: the artifact
def fog_fold(name: str = FOG_FOLD) -> fp.Fold:
    return next(f for f in fp.make_folds("final") if f.name == name)


def fit_fog_l1(cases: pd.DataFrame, fold: fp.Fold, sites=FOG_SOURCE_SITES, k: int = 1, issue: str = "morning"):
    """Fit L1 in ``fold`` with the frozen code: hyper-parameter chosen on the validation season, refit on
    train + validation, local LVP layers from out-of-fold predictions.  Returns the payload (no hash yet)."""
    lv = fp.LEVELS["L1"]
    sites = list(sites)
    d = cases[(cases.night_k == k) & cases.site.isin(sites)]
    pre_all = fp.purge(d[d.season.isin(fold.train + fold.val)], fold.test)
    data = pre_all[pre_all.issue == issue]
    tr = fp.purge(data[data.season.isin(fold.train)], fold.val + fold.test)
    va = fp.purge(data[data.season.isin(fold.val)], fold.test)
    full = fp.purge(data[data.season.isin(fold.train + fold.val)], fold.test)
    f = fp.Fitted(lv, sites).select(tr, va, None)
    kind, des, m = f.fit_rows(full)
    layers = {}
    for t in fog.TARGETS:
        trow = data[(data.site == t) & data.season.isin(fold.train + fold.val)]
        if trow["lvp"].notna().sum() == 0:
            continue
        oof = fp.oof_target(lv, {"joint": f}, data, fold, sites, t)
        if len(oof):
            layers[t] = _dump_layer(fp.lvp_layer(oof, data, lv.ceiling_layer))
    return {
        "model": _dump_nested(des, m),
        "layers": layers,
        "sites": sites,
        "fold": {"name": fold.name, "train": list(fold.train), "val": list(fold.val), "test": list(fold.test)},
        "validation_loss": float(f.val_loss),
        "chosen_params": dict(f.params),
        "n_fit_rows": int(len(full)),
    }


def fog_artifact(fitted: dict, frozen: Path = FROZEN3) -> dict:
    """The A0 fog artifact around a fitted payload, with its inference hash."""
    fns = (FogL1.predict, FogL1.adapter, FogL1.lvp, _load_nested, _load_layer, fp.apply_layer, fm.Nested.predict,
           fm.Design.__call__, fm.LocalLayer.predict, predict_fog_cases)
    payload = {
        "artifact_version": ARTIFACT_VERSION,
        "name": f"fog_L1_{fitted['fold']['name']}",
        "arm": "A0",
        "risk": "fog",
        "level": "L1",
        "label": "L1 de la fase 3 con el adaptador de aeropuerto del plan (5.3)",
        "event": "V800 (visibility < 800 m), night N1 00-12 UTC, issue 07:40 UTC; also V1500, V550 and, at LEMD / LEMG, LVP",
        **fitted,
        "adapter": {
            "name": "mean over the source airports of the nested probabilities",
            "source_sites": fitted["sites"], "reference_site": fitted["sites"][0],
            "averaged": list(fog.EVENTS_V),
            "applies_to": "every airport that is not a source airport (LEZL is a source airport)",
        },
        "frozen_code_sha256": frozen_code_hashes(FOG_MODULES, frozen),
        "recipe": {"results/phase3/frozen_choices.json": sha256_file(frozen),
                   "results/phase3/dev_hyperparameters.csv": sha256_file(REPO / "results" / "phase3" / "dev_hyperparameters.csv"),
                   "scripts/phase3_fog.py": sha256_file(REPO / "scripts" / "phase3_fog.py"),
                   "fold": "awr.fog_pipeline.make_folds('final')[S2024]"},
        "inference_functions_sha256": function_digest(*fns),
        "reproduction_reference": "results/phase3/predictions.parquet, fold S2024, LEMD and LEMG rows, "
                                  "L1_v1500 / L1_v800 / L1_v550 / L1_lvp, difference <= 1e-9",
    }
    payload["inference_sha256"] = inference_hash(payload)
    return payload


def fog_case_table(auth=None, log=print):
    """The final-mode case table of phase 3, restricted to the usable cases (night with complete truth and both
    ensembles present: ``fp.usable``, what ``phase3_fog.py --final`` fits and scores).  It needs the G4
    authorization that ``results/phase3/test_opened.json`` already records: the phase-3 test was opened on
    2026-12-01 and this reads it, it opens nothing."""
    if auth is None:
        auth = fog.authorize_g4(FROZEN3, OPENED3)
    cases, _ = fp.build_case_table(True, sites=list(fog.SITES_IFS), auth=auth, log=log)
    return fp.usable(cases)


def predict_fog_cases(model: FogL1, rows: pd.DataFrame, with_lvp: bool = True) -> pd.DataFrame:
    """Predictions of the fitted L1 on case rows (``site`` and the L1 columns present)."""
    p = model.predict(rows)
    if with_lvp:
        p["lvp"] = model.lvp(rows, p["v800"].to_numpy())
    return p


def reproduce_fog(artifact_path: Path | None = None, log=print) -> dict:
    """Fit L1 in fold S2024 with the frozen code, serialise it, reload it and compare its predictions with the
    S2024 rows of LEMD and LEMG of ``results/phase3/predictions.parquet`` (<= 1e-9)."""
    frozen_code_hashes(FOG_MODULES)
    fold = fog_fold()
    cases = fog_case_table(log=log)
    log("fitting L1 in S2024")
    art = fog_artifact(fit_fog_l1(cases, fold))
    if artifact_path is not None:
        Path(artifact_path).parent.mkdir(parents=True, exist_ok=True)
        Path(artifact_path).write_text(json.dumps(art, indent=1, sort_keys=True, allow_nan=False))
        art = json.loads(Path(artifact_path).read_text())  # what is compared is what was written
    model = FogL1(art)
    d = cases[(cases.night_k == 1) & cases.site.isin(model.sites)]
    test = d[d.season.isin(fold.test) & d.site.isin(fold.score_sites) & (d.issue == "morning")]
    pred = predict_fog_cases(model, test)
    pub = pd.read_parquet(REPO / "results" / "phase3" / "predictions.parquet")
    pub = pub[(pub.fold == fold.name) & (pub.issue == "morning") & (pub.night_k == 1)]
    key = ["site", "run", "night_k", "issue"]
    mine = pd.concat([test[key].reset_index(drop=True), pred.reset_index(drop=True)], axis=1)
    res = {"fold": fold.name, "inference_sha256": art["inference_sha256"], "chosen_params": art["chosen_params"],
           "rows": {}, "ok": True}
    for site in fog.TARGETS:
        a = mine[mine.site == site].set_index(["run"]).sort_index()
        b = pub[pub.site == site].set_index(["run"]).sort_index()
        same_rows = a.index.equals(b.index)
        rec = {"n": int(len(a)), "same_rows": bool(same_rows)}
        worst = 0.0
        if same_rows:
            for col, pcol in (("v1500", "L1_v1500"), ("v800", "L1_v800"), ("v550", "L1_v550"), ("lvp", "L1_lvp")):
                diff = np.abs(a[col].to_numpy(float) - b[pcol].to_numpy(float))
                rec[f"max_abs_diff_{col}"] = float(np.nanmax(diff))
                worst = max(worst, rec[f"max_abs_diff_{col}"])
                if not np.array_equal(np.isnan(a[col].to_numpy(float)), np.isnan(b[pcol].to_numpy(float))):
                    worst = float("inf")
        rec["max_abs_diff"] = worst
        rec["match"] = bool(same_rows and worst <= 1e-9)
        res["rows"][site] = rec
        res["ok"] &= rec["match"]
    res["fold_cache"] = fold_cache_report(fold)
    return res


def fold_cache_report(fold: fp.Fold) -> dict:
    """Plan 5.3: does the phase-3 fold cache hold fitted models?  (It holds predictions and the selection
    record only, so the fold is refitted.)"""
    import pickle

    out = {"has_fitted_models": False, "files": 0}
    cdir = DATA_DIR / "phase3" / "fold_cache" / "final"
    if not cdir.is_dir():
        return out
    for js in sorted(cdir.glob("*.json")):
        meta = json.loads(js.read_text())
        pkl = js.with_suffix(".pkl")
        if meta.get("fold") != fold.name or not pkl.is_file() or sha256_file(pkl) != meta.get("sha256"):
            continue
        out["files"] += 1
        # our own phase-3 cache: the pickle is read only after its SHA-256 matched the provenance record above
        with open(pkl, "rb") as fh:
            res = pickle.load(fh)
        out["info_keys"] = sorted(res[1].keys())
        out["has_fitted_models"] |= any(k in res[1] for k in ("model", "models", "fitted"))
    return out


# =========================================================================== fog: new airports
def aip_latitude(icao: str, runways: dict | None = None) -> float:
    """Latitude of the aerodrome reference point of the AIP page (decimal degrees)."""
    import re

    rw = runways or cs.load_runways()
    body = re.match(r"\s*(\d{6})([NS])", rw["airports"][icao]["arp_aip"])
    d, mi, s = int(body.group(1)[:2]), int(body.group(1)[2:4]), int(body.group(1)[4:])
    v = d + mi / 60 + s / 3600
    return -v if body.group(2) == "S" else v


def fog_features_from_parts(parts_by_model: dict[str, list[pd.DataFrame]], icao: str, lat: float, k: int = 1):
    """Case rows (run R, night N1, issue 07:40) with the L1 predictors from month tables of ``ens_fog`` read by
    the caller: ``fog.ensemble_night_features`` per model, merged, with the calendar columns, as in
    ``awr.fog_pipeline.build_case_table``."""
    feats = {}
    for m, parts in parts_by_model.items():
        want = list(fog.VAR_MAP[m].values())
        fs = []
        for df in parts:
            cols = ["init_time", "lead_h", "member"] + [c for c in want if c in df.columns]
            fs.append(fog.ensemble_night_features(df[cols], m))
        f = pd.concat(fs, ignore_index=True)
        feats[m] = f[f["night_k"] == k].drop_duplicates(["run", "night_k"], keep="last")
    cases = feats["ifs"].merge(feats["gefs"], on=["run", "night_k"], how="outer")
    cases.insert(0, "site", icao)
    cases["night"] = pd.to_datetime(cases["run"]) + pd.Timedelta(days=k)
    cases["issue"] = "morning"
    cal = fog.calendar_columns(cases["night"], lat)
    for c in cal:
        cases[c] = cal[c].to_numpy()
    cases["wspd"] = cases[["ifs_wspd", "gefs_wspd"]].mean(axis=1, skipna=False)
    cases["tcc_dusk"] = cases["gefs_tcc_dusk"]
    cases["l0_pool"] = (51 * cases["ifs_l0"] + 31 * cases["gefs_l0"]) / 82.0
    cases["has_ens"] = cases[fp.CORE + ["l0_pool"]].notna().all(axis=1) & cases[fp.I3].notna().mean(axis=1).ge(0.9)
    return cases.sort_values("run").reset_index(drop=True)


def predict_fog_new(icao: str, model: FogL1, reader, runways: dict | None = None, log=print) -> pd.DataFrame:
    """A0 fog (L1 + adapter) probabilities of V1500, V800 and V550 for N1 nights of a new airport in the
    learning period, read through ``reader`` (a ``DevReader``; ``ens_fog`` months).  LEZL is a source airport:
    its own indicator is used and its labels were seen in training."""
    parts = {}
    for m in ("ifs", "gefs"):
        months = available_months(reader, m, icao, root="ens_fog")
        if not months:
            raise FileNotFoundError(f"{icao}: no {m} ens_fog month in the development allow-list yet")
        parts[m] = [reader.ens(m, icao, mo, root="ens_fog") for mo in months]
        log(f"{icao} {m}: ens_fog months {months[0]}..{months[-1]} ({len(months)})")
    lat = fog.SITE_LAT[icao] if icao in fog.SITE_LAT else aip_latitude(icao, runways)
    cases = fog_features_from_parts(parts, icao, lat)
    cases = cases[cases["night"] < pd.Timestamp("2025-01-01")]
    p = model.predict(cases)
    out = pd.concat([cases[["site", "run", "night", "issue", "has_ens"]], p], axis=1)
    out["adapter"] = icao not in model.sites
    return out


# =========================================================================== command line
def _write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=1, sort_keys=True, allow_nan=False) + "\n")


def cmd_build(args) -> int:
    for variant in ("corrected", "raw"):
        art = wind_artifact(variant)
        _write_json(A0_DIR / f"{art['name']}.json", art)
        print(f"{art['name']}: {art['inference_sha256']}")
    return 0


def cmd_reproduce(args) -> int:
    if args.what == "wind":
        res = reproduce_wind()
        for variant in ("corrected", "raw"):
            art = wind_artifact(variant)
            res.setdefault("inference_sha256", {})[art["name"]] = art["inference_sha256"]
        _write_json(A0_DIR / "reproduction_wind.json", res)
    else:
        res = reproduce_fog(A0_DIR / f"fog_L1_{FOG_FOLD}.json")
        _write_json(A0_DIR / "reproduction_fog.json", res)
    print(json.dumps({k: v for k, v in res.items() if k != "sites"}, indent=1, sort_keys=True))
    return 0 if res["ok"] else 1


def cmd_status(args) -> int:
    """Which extractions of the new airports are already in the development allow-list."""
    from awr import custody as cu

    reader = cu.DevReader()
    for icao in args.airports or cs_airports():
        w = {m: len(available_months(reader, m, icao)) for m in WIND_MODELS}
        fg = {m: len(available_months(reader, m, icao, root="ens_fog")) for m in WIND_MODELS}
        print(f"{icao}: wind months {w} of {len(LEARN_MONTHS)}; fog months {fg}")
    return 0


def cs_airports() -> list[str]:
    return pd.read_csv(cs.E4_PATH)["icao"].tolist()


def cmd_predict(args) -> int:
    from awr import custody as cu

    reader = cu.DevReader()
    out_dir = DATA_DIR / "phase7" / "a0"
    out_dir.mkdir(parents=True, exist_ok=True)
    airports = args.airports or cs_airports()
    if args.what == "fog":
        art = json.loads((A0_DIR / f"fog_L1_{FOG_FOLD}.json").read_text())
        if inference_hash(art) != art["inference_sha256"]:
            raise SystemExit("the fog artifact does not match its inference hash; rebuild it with `reproduce fog`")
        model = FogL1(art)
    rc = 0
    for icao in airports:
        try:
            if args.what == "wind":
                df = predict_wind_new(icao, reader, args.events)
                name = "wind"
            else:
                df = predict_fog_new(icao, model, reader)
                name = "fog"
        except FileNotFoundError as e:
            print(f"skipped: {e}")
            rc = 2
            continue
        path = out_dir / f"predictions_{name}_{icao}.parquet"
        df.to_parquet(path, index=False)
        print(f"{icao}: {len(df)} rows -> {path}")
    return rc


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("build", help="write the wind A0 artifacts (corrected and raw) with their inference hashes")
    r = sub.add_parser("reproduce", help="reproduction test of plan 5.4")
    r.add_argument("what", choices=["wind", "fog"])
    s = sub.add_parser("status", help="which extractions of the new airports are in the allow-list")
    s.add_argument("--airports", nargs="*")
    p = sub.add_parser("predict", help="A0 predictions of the new airports (learning period, DevReader only)")
    p.add_argument("what", choices=["wind", "fog"])
    p.add_argument("--airports", nargs="*")
    p.add_argument("--events", choices=["effective", "all"], default="all")
    args = ap.parse_args(argv)
    return {"build": cmd_build, "reproduce": cmd_reproduce, "status": cmd_status, "predict": cmd_predict}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())

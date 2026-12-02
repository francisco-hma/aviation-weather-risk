"""Phase 7, block M3: the combinations V8 / N7, the global method G and the G / L / S development filter
(plan v4, sections 6.1 and 6.2) on the predictions of the rolling origin.  Nothing here freezes anything:
``frozen_choices.json`` is closed by M4 and reviewed by the coordinator (G3).

* :func:`combine` -- V8 / N7: equal mean of the two candidates of smallest paired loss among V1..V6 / N1..N6
  (2023 + 2024 cases, which every candidate predicts);
* :func:`choose` -- ``awr.selection.choose_global`` on the 2023 + 2024 cases of the airports of the hazard (10
  in wind, the 9 of the fog family: LEZL is scored apart), and the three options of 6.2 with
  ``awr.selection.site_filter`` (BH at q = 0.05, family of 20 or 18, 10 000 resamples, anchor 2023-01-01);
* S needs the airport's own rows with the ``l2`` that V1 / N1 chose at each origin; L needs the predictions of
  G of the years before (``rolling_recalibration``).

The development filter is not an inference: G was chosen with the same years, and nothing here is quoted as a
result (plan 6.2).
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from awr import contrasts as ct
from awr import m3_models as mm
from awr import m3_origin as mo
from awr import m3_run as run
from awr import selection as sel
from awr import significance as sg

TARGET = {"wind": "o", "fog": "v800"}
TIME_COL = {"wind": "init_time", "fog": "run"}
CASE_KEY = {"wind": "valid_time", "fog": "night"}


def ids_of(risk: str) -> tuple[str, ...]:
    return run.WIND_IDS if risk == "wind" else run.FOG_IDS


def hazard_airports(risk: str) -> tuple[str, ...]:
    return tuple(ct.HAZARD_AIRPORTS[risk])


def load_wide(risk: str, ids=None) -> pd.DataFrame:
    """One row per scored case of 2022-2024 (all airports of the frame) with ``icao``, ``init_time``, ``year``,
    the objective ``o`` and one probability column ``p_<id>`` per candidate with predictions (V8 / N7 too)."""
    frame = run.load_frame(risk)
    ids = list(ids or (*ids_of(risk), run.COMBINED[risk]))
    wide = None
    for cid in ids:
        path = run.cand_path(risk, cid)
        if not path.is_file():
            continue
        d = pd.read_parquet(path).set_index("rid")
        if wide is None:
            wide = frame.loc[d.index, ["icao", TIME_COL[risk], CASE_KEY[risk], TARGET[risk]]].copy()
            wide.columns = ["icao", "init_time", "case_key", "o"]
            wide["year"] = d["year"]
        wide[f"p_{cid}"] = d["p"]
    if wide is None:
        raise FileNotFoundError(f"no predictions of {risk} yet")
    return wide.reset_index().rename(columns={"index": "rid"})


def paired_losses(wide: pd.DataFrame, ids, risk: str, years=(2023, 2024)) -> pd.Series:
    d = wide[wide["year"].isin(years) & wide["icao"].isin(hazard_airports(risk))]
    return sel.paired_loss(d, [f"p_{c}" for c in ids]).rename(lambda s: s[2:])


def combine(risk: str) -> dict:
    """V8 / N7: write ``pred_<risk>_<V8|N7>.parquet`` (mean of the two members) and return the record."""
    ids = ids_of(risk)
    wide = load_wide(risk, ids)
    loss = paired_losses(wide, ids, risk)
    best = sorted(ids, key=lambda c: (loss[c], ids.index(c)))[:2]
    out = pd.DataFrame({"rid": wide["rid"], "year": wide["year"], "p": wide[[f"p_{c}" for c in best]].mean(axis=1)})
    out.to_parquet(run.cand_path(risk, run.COMBINED[risk]), index=False)
    rec = {"risk": risk, "candidate": run.COMBINED[risk], "members": best, "paired_loss_2023_2024": loss.to_dict(),
           "rule": "equal mean of the two candidates of smallest paired loss among " + "/".join(ids)}
    exp = pd.DataFrame([{"risk": risk, "candidate": run.COMBINED[risk], "kind": "combination", "origin": 0,
                         "config_index": -1, "config": json.dumps({"members": best}), "train_rows": 0, "eval_rows": len(out),
                         "evaluaciones": 0, "entrenamientos": 0, "aux_fits": 0, "loss": float(loss[best].mean()),
                         "seconds": 0.0, "chosen_for_next": False, "used_in_predictions": True,
                         "started_utc": pd.Timestamp.now("UTC").isoformat()}])
    exp.to_csv(run.cand_path(risk, run.COMBINED[risk], "exp"), index=False)
    return rec


# =========================================================================== option S
def _chosen_l2(risk: str, cid: str) -> dict[int, float]:
    """The ``l2`` the logistic candidate ``cid`` used at each origin (2022 default, 2023, 2024 and the test refit)."""
    exp = pd.read_csv(run.cand_path(risk, cid, "exp"))
    used = exp[exp["used_in_predictions"] | (exp["kind"] == "final_fit")]
    return {int(r.origin): float(json.loads(r.config)["l2"]) for r in used.itertuples()}


def option_s(risk: str, frame: pd.DataFrame, airports, years=(2022, 2023, 2024), log=print):
    """Predictions of option S (the logistic of V1 / N1 fitted with the airport's own cases, with the ``l2`` that
    V1 / N1 chose at that origin) and, per airport and origin, the eligibility of the plan (>= 50 distinct cases
    per class and >= 20 weeks with event in the training)."""
    l2 = _chosen_l2(risk, "V1" if risk == "wind" else "N1")
    tgt, key = TARGET[risk], CASE_KEY[risk]
    pred, elig = [], []
    for a in airports:
        fa = frame[frame["icao"] == a]
        for y in (*years, mo.FINAL_ORIGIN):
            tr = fa[mo.train_mask(fa, y)]
            e = sel.s_eligible(tr[tgt], tr[key], tr[key])
            elig.append({"icao": a, "origin": y, **e})
            if y == mo.FINAL_ORIGIN:
                continue
            ev = fa[mo.score_mask(fa, y)]
            if not e["eligible"] or ev.empty:
                continue
            if risk == "wind":
                model = mm.WindLogit(mm.WIND_COLUMNS["V1"], {"l2": l2[y]}, deviation=False)
            else:
                model = mm.FogS(a, l2[y])
            model.fit(tr)
            pred.append(pd.DataFrame({"rid": ev.index.to_numpy(), "year": y, "p_S": model.predict(ev)}))
        log(f"S {a}: " + ", ".join(f"{r['origin']}:{'ok' if r['eligible'] else 'no'}" for r in elig if r["icao"] == a))
    ps = pd.concat(pred) if pred else pd.DataFrame(columns=["rid", "year", "p_S"])
    return ps, pd.DataFrame(elig)


def choose(risk: str, log=print, n_boot: int = sg.N_BOOT) -> dict:
    """The global method G, the options L and S and the filter, with every number that goes to the record."""
    ids = (*ids_of(risk), run.COMBINED[risk])
    wide = load_wide(risk, ids)
    air = hazard_airports(risk)
    w = wide[wide["icao"].isin(air)]
    val = w[w["year"].isin((2023, 2024))].reset_index(drop=True)
    g = sel.choose_global(val, [f"p_{c}" for c in ids], icao="icao", o="o", init="init_time")
    chosen = g["chosen"][2:]
    log(f"{risk}: G = {chosen} (best {g['best'][2:]}), {g['n_cases']} cases")
    w = w.assign(p_G=w[f"p_{chosen}"])
    # option L, airport by airport, with G's out-of-sample predictions of 2022-2024
    pl = pd.Series(np.nan, index=w.index)
    el_l, fits = {}, {}
    for a in air:
        ga = w[w["icao"] == a]
        r = sel.rolling_recalibration(ga[["p_G", "o", "year"]].reset_index(drop=True))
        pl.loc[ga.index] = r["p_L"].to_numpy()
        el_l[a] = r["eligible"]
        fits[a] = {str(k): {"a": f.a, "b": f.b, "ok": f.ok, "reason": f.reason, "n_pos": f.n_pos, "n_neg": f.n_neg}
                   for k, f in r["fits"].items()}
    w = w.assign(p_L=pl)
    frame = run.load_frame(risk)
    ps, el_s = option_s(risk, frame, air, log=log)
    w = w.merge(ps, on=["rid", "year"], how="left")
    # S is eligible for the filter only if every origin that is scored (2023, 2024) and the test refit qualify
    need = el_s[el_s["origin"].isin((2023, 2024, mo.FINAL_ORIGIN))].groupby("icao")["eligible"].all()
    strict = el_s.groupby("icao")["eligible"].all()
    eligible = {(a, "L"): bool(el_l[a]) for a in air} | {(a, "S"): bool(need.get(a, False)) for a in air}
    v = w[w["year"].isin((2023, 2024))].reset_index(drop=True)
    flt = sel.site_filter(v, risk, eligible, icao="icao", o="o", init="init_time", p_g="p_G", n_boot=n_boot)
    rec = {
        "risk": risk, "global": chosen, "best": g["best"][2:], "table": g["table"].assign(
            candidate=lambda d: d["candidate"].str[2:]).to_dict("records"),
        "n_cases": g["n_cases"], "n_airports": g["n_airports"], "n_blocks": g["n_blocks"], "n_boot_se": g["n_boot"],
        "options": flt["option"], "filter": flt["table"].to_dict("records"), "filter_n_boot": flt["n_boot"],
        "n_blocks_filter": flt["n_blocks"], "seed": flt["seed"],
        "s_eligibility": el_s.to_dict("records"), "s_eligible_if_2022_origin_counted": strict.to_dict(),
        "l_fits": fits, "l_eligible": el_l,
        "note": "development filter, not an inference: G was chosen with the same 2023-2024 years; no figure of this "
                "filter is a result (plan 6.2)",
    }
    return rec


# =========================================================================== A0 for the report
def a0_comparison(risk: str, chosen: str, wide: pd.DataFrame | None = None) -> dict:
    """Paired loss (mean over the airports of each airport's mean Brier) of G and of A0 on the 2023-2024 cases
    where A0 has a prediction.  Wind: A0 corrected (IFS + GEFS pooled, 90-day correction) of the effective
    event.  Fog: A0 = L1 with the adapter, fold S2024 (``results/phase7/a0``).  Development figures, selection-inflated."""
    from awr import a0_surface as a0
    from awr import crosswind_spain as cs

    frame = run.load_frame(risk)
    wide = load_wide(risk, [chosen]) if wide is None else wide
    air = hazard_airports(risk)
    w = wide[wide["year"].isin((2023, 2024)) & wide["icao"].isin(air)].merge(
        frame[["lead_h"]] if risk == "wind" else frame[["site"]], left_on="rid", right_index=True)
    rows = []
    adir = Path(run.DATA_DIR) / "phase7" / "a0"
    for a in air:
        wa = w[w["icao"] == a].copy()
        if risk == "wind":
            ev = cs.effective_event(a).event_id
            t = pd.read_parquet(adir / f"predictions_wind_{a}.parquet", columns=["init_time", "lead_h", f"p_pool_cor_{ev}"])
            wa = wa.merge(t.rename(columns={f"p_pool_cor_{ev}": "p_A0"}), on=["init_time", "lead_h"], how="left")
        else:
            t = pd.read_parquet(adir / f"predictions_fog_{a}.parquet", columns=["run", "v800"])
            t["run"] = pd.DatetimeIndex(t["run"]).tz_localize("UTC").as_unit("ns")
            fr = frame.loc[wa["rid"], ["run"]].reset_index(drop=True)
            wa = wa.reset_index(drop=True).assign(run=fr["run"]).merge(t.rename(columns={"v800": "p_A0"}), on="run", how="left")
        wa = wa[wa["p_A0"].notna()]
        rows.append({"icao": a, "n": len(wa), "brier_G": float(((wa[f"p_{chosen}"] - wa["o"]) ** 2).mean()),
                     "brier_A0": float(((wa["p_A0"] - wa["o"]) ** 2).mean())})
    tab = pd.DataFrame(rows)
    return {"risk": risk, "G": chosen, "mean_brier_G": float(tab["brier_G"].mean()), "mean_brier_A0": float(tab["brier_A0"].mean()),
            "per_airport": tab.to_dict("records"), "a0": a0.WIND_LABEL if risk == "wind" else "L1 + adaptador, pliegue S2024"}

"""Phase 7, block M4: what the surface freeze needs besides the choices of M3 (plan v4, sections 5.1, 8 and 9.1).

* :func:`build_references` -- the frozen C and P of every airport of the test at the cut 2025-01-01 (and, for
  the minimum detectable effect only, the C of the validation cuts 2023-01-01 and 2024-01-01), built by
  ``awr.frozen_refs`` from the development METAR read through ``awr.custody.DevReader``.  Each table is written
  to ``$AWR_DATA_DIR/phase7/m4/refs/`` and indexed with its canonical hash (``frozen_refs.table_sha256``).
* :func:`validation_frame` -- the 2023-2024 validation cases of the hazard with B (= G of M3), A0 and C.
* :func:`mde_table` -- the minimum detectable effect of the improvement contrasts (per airport B - A0 in Brier,
  and the mean over airports of BSS(B) - BSS(A0)) with the recipe of ``awr.significance``: SE of the 8.2
  bootstrap on validation (anchor 2023-01-01, 10 000 resamples), scaled to the number of 7-day blocks of the
  test (and of the 46-week prospective window), alpha = the strictest Holm step of the family, power 0.8.  The
  label "sin potencia" is written beforehand when the MDE exceeds the gain seen in selection.

Caveats that go to the freeze (and to the docs): the fog A0 of validation is the fold S2024 for every origin,
which favours A0 in development and does not affect the test; the seven old fog airports of M3 were read with a
< 2025 filter at reading time, not through ``DevReader``.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from awr import contrasts as ct
from awr import crosswind_spain as cs
from awr import custody as cu
from awr import frozen_refs as fr_
from awr import m3_run as run
from awr import m3_select as ms
from awr import significance as sg
from awr.config import DATA_DIR
from awr.fog import night_table

M4_DIR = DATA_DIR / "phase7" / "m4"
REFS_DIR = M4_DIR / "refs"
RESULTS = cu.RESULTS / "m4"
FROZEN_CUT = cu.TEST_START
VALIDATION_CUTS = {2023: pd.Timestamp("2023-01-01", tz="UTC"), 2024: pd.Timestamp("2024-01-01", tz="UTC")}
FOG_REF_EVENTS = ("v800", "v1500")


def data_key(path: Path) -> str:
    return "$AWR_DATA_DIR/" + Path(path).relative_to(DATA_DIR).as_posix()


def _save(df: pd.DataFrame, name: str) -> dict:
    REFS_DIR.mkdir(parents=True, exist_ok=True)
    p = REFS_DIR / f"{name}.parquet"
    df.to_parquet(p, index=False)
    return {"file": data_key(p), "table_sha256": fr_.table_sha256(df), "rows": len(df)}


# =========================================================================== references
def wind_reference(icao: str, reader, cuts) -> dict[int, dict]:
    ids = list(cs.event_ids(icao))
    specs = [cs.event_spec(icao, e) for e in ids]
    metar = reader.metar(icao)
    first = min(fr_.wind_window(c)[0] for c in cuts)
    times = pd.date_range(first, FROZEN_CUT + pd.Timedelta(hours=72), freq="3h", inclusive="left")
    obs = cs.observed_table(metar, specs, times)
    tt, ev = obs["valid_time"], obs[ids]
    out = {}
    for c in cuts:
        rec = {"C": _save(fr_.wind_climatology_table(tt, ev, c), f"wind_{icao}_{c:%Y}_C")}
        if c == FROZEN_CUT:
            rec["P"] = _save(fr_.wind_persistence_table(tt, ev, c), f"wind_{icao}_{c:%Y}_P")
        out[c.year] = rec
    return out


def fog_reference(icao: str, reader, cuts) -> dict[int, dict]:
    rep = fr_.fog_parse(icao)(reader.metar(icao, columns=["valid", "metar"]))
    nights = night_table(rep, icao)
    st = fr_.fog_day_states(rep, list(FOG_REF_EVENTS), nights.index)
    out = {}
    for c in cuts:
        rec = {}
        for e in FOG_REF_EVENTS:
            rec[f"C_{e}"] = _save(fr_.fog_climatology_table(nights, e, c), f"fog_{icao}_{c:%Y}_C_{e}")
            if c == FROZEN_CUT:
                p = pd.concat([fr_.fog_persistence_table(nights, st[f"state_{e}"], e, k, c) for k in (1, 2)],
                              ignore_index=True)
                rec[f"P_{e}"] = _save(p, f"fog_{icao}_{c:%Y}_P_{e}")
        out[c.year] = rec
    return out


def build_references(log=print) -> dict:
    reader = cu.DevReader()
    cuts = [*VALIDATION_CUTS.values(), FROZEN_CUT]
    rec = {"wind": {}, "fog": {}}
    for icao in ct.WIND_AIRPORTS:
        rec["wind"][icao] = wind_reference(icao, reader, cuts)
        log(f"references wind {icao}")
    for icao in ct.FOG_AIRPORTS:
        rec["fog"][icao] = fog_reference(icao, reader, cuts)
        log(f"references fog {icao}")
    RESULTS.mkdir(parents=True, exist_ok=True)
    text = json.dumps(rec, indent=1, sort_keys=True) + "\n"
    (RESULTS / "reference_tables.json").write_text(text)
    return json.loads(text)  # keys as written (years as strings)


def _table(entry: dict) -> pd.DataFrame:
    return pd.read_parquet(DATA_DIR / entry["file"][len("$AWR_DATA_DIR/"):])


# =========================================================================== validation and MDE
def validation_frame(risk: str, g: str, refs: dict) -> pd.DataFrame:
    """2023-2024 cases of the hazard's airports with ``o``, ``p_B`` (G of M3; every airport stays in G),
    ``p_A0`` and ``p_C`` (the C of the cut of the case's year)."""
    wide = ms.load_wide(risk, [g])
    frame = run.load_frame(risk)
    w = wide[wide["year"].isin((2023, 2024)) & wide["icao"].isin(ct.HAZARD_AIRPORTS[risk])].copy()
    w = w.rename(columns={f"p_{g}": "p_B"})
    adir = DATA_DIR / "phase7" / "a0"
    parts = []
    for a in ct.HAZARD_AIRPORTS[risk]:
        wa = w[w["icao"] == a].copy()
        if risk == "wind":
            ev = cs.effective_event(a).event_id
            wa["lead_h"] = frame.loc[wa["rid"], "lead_h"].to_numpy()
            t = pd.read_parquet(adir / f"predictions_wind_{a}.parquet", columns=["init_time", "lead_h", f"p_pool_cor_{ev}"])
            wa = wa.merge(t.rename(columns={f"p_pool_cor_{ev}": "p_A0"}), on=["init_time", "lead_h"], how="left")
            wa["p_C"] = np.nan
            for y, c in VALIDATION_CUTS.items():
                m = (wa["year"] == y).to_numpy()
                wa.loc[m, "p_C"] = fr_.wind_climatology_forecast(_table(refs["wind"][a][str(y)]["C"]), ev,
                                                                  wa.loc[m, "case_key"])
        else:
            t = pd.read_parquet(adir / f"predictions_fog_{a}.parquet", columns=["run", "v800"])
            t["run"] = pd.DatetimeIndex(t["run"]).tz_localize("UTC").as_unit("ns")
            wa["run"] = pd.DatetimeIndex(frame.loc[wa["rid"], "run"]).as_unit("ns")
            wa = wa.merge(t.rename(columns={"v800": "p_A0"}), on="run", how="left")
            wa["p_C"] = np.nan
            for y, c in VALIDATION_CUTS.items():
                m = (wa["year"] == y).to_numpy()
                wa.loc[m, "p_C"] = fr_.fog_climatology_forecast(_table(refs["fog"][a][str(y)]["C_v800"]),
                                                                 wa.loc[m, "case_key"])
        parts.append(wa)
    out = pd.concat(parts, ignore_index=True)
    return out[out[["p_B", "p_A0", "p_C", "o"]].notna().all(axis=1)].reset_index(drop=True)


def test_blocks() -> int:
    days = pd.date_range(cu.TEST_START, cu.TEST_END - pd.Timedelta(days=1), freq="D")
    return int(np.unique(sg.block_ids(days)).size)


def reportable(cell: pd.DataFrame, anchor=sg.VALIDATION_ANCHOR) -> bool:
    """The minimum sample of plan 4.5 on validation cases (``case_key`` = valid hour or night): >= 20 distinct
    units with event and >= 20 without, >= 30 7-day blocks, >= 10 weeks with event and >= 10 without."""
    o = cell["o"].to_numpy(float)
    key = pd.Series(pd.to_datetime(cell["case_key"], utc=True).to_numpy())
    pos, neg = key[o == 1].nunique(), key[o == 0].nunique()
    blocks = np.unique(sg.block_ids(cell["init_time"], anchor)).size
    wk = pd.DatetimeIndex(key).tz_convert("UTC").tz_localize(None).to_period("W-SUN")
    ev = pd.Series(o).groupby(np.asarray(wk)).max()
    return bool(pos >= 20 and neg >= 20 and blocks >= 30 and (ev == 1).sum() >= 10 and (ev == 0).sum() >= 10)


def mde_table(risk: str, val: pd.DataFrame) -> pd.DataFrame:
    """MDE of the improvement contrasts of ``risk`` on its validation cases (see the module docstring).  Only the
    airports that pass the minimum sample of 4.5 on validation enter the mean (as at the opening); a seal of an
    airport below it is written as "n/r en validación"."""
    boot = sg.BlockBootstrap(val["init_time"], sg.VALIDATION_ANCHOR)
    o = val["o"].to_numpy(float)
    pb, pa, pc = (val[c].to_numpy(float) for c in ("p_B", "p_A0", "p_C"))
    seals = {"wind": 30, "fog": 27}[risk]
    rows = []
    rep = {a: reportable(val[val["icao"] == a]) for a in ct.HAZARD_AIRPORTS[risk] if (val["icao"] == a).any()}
    units = {a: (val["icao"] == a).to_numpy() for a, ok in rep.items() if ok}
    r = boot.mean_dbss(units, o, pb, pa, pc)
    for label, nb, m in (("test", test_blocks(), 4), ("prospective_46", sg.PROSPECTIVE_BLOCKS, 4)):
        d = sg.mde_for_contrast(boot, r, r.estimate, "positive", nb, m)
        rows.append({"contrast_id": f"principal.{risk}.improvement", "window": label, "family_size": m,
                     "gain_validation": r.estimate, "se_validation": r.se, "airports": ",".join(units), **d})
    for a, ok in rep.items():
        r = boot.brier_diff(pb, pa, o, (val["icao"] == a).to_numpy())
        d = sg.mde_for_contrast(boot, r, r.estimate, "negative", test_blocks(), seals)
        if not ok:
            d["label"] = "n/r en validación"
        rows.append({"contrast_id": f"seal.{risk}.{a}.B-A0", "window": "test", "family_size": seals,
                     "gain_validation": r.estimate, "se_validation": r.se, "airports": a, **d})
    out = pd.DataFrame(rows)
    out.insert(1, "n_blocks_validation_total", boot.nb)
    return out


def build_mde(refs: dict, g: dict, log=print) -> pd.DataFrame:
    tabs = []
    for risk in ("wind", "fog"):
        val = validation_frame(risk, g[risk], refs)
        tabs.append(mde_table(risk, val).assign(risk=risk, n_cases_validation=len(val)))
        log(f"MDE {risk}: {len(val)} validation cases")
    t = pd.concat(tabs, ignore_index=True)
    RESULTS.mkdir(parents=True, exist_ok=True)
    t.to_csv(RESULTS / "mde.csv", index=False)
    return t


NOTES = [
    "M3 (a): the fog A0 used in the 2023-2024 validation is the fold S2024 for every origin; it favours A0 in "
    "development (selection gains of B over A0 in fog are understated) and does not affect the test.",
    "M3 (b): the seven old fog source airports were read with a < 2025 filter at reading time "
    "(awr.m3_fog.LegacySource), not through awr.custody.DevReader; the ten new airports through DevReader.",
    "MDE: recipe of awr.significance.minimum_detectable_effect (SE of the validation bootstrap scaled by "
    "sqrt(nb_val / nb), alpha = 0.05 / family size, power 0.8); improvement contrasts only, where a selection gain exists.",
    "Fog: B, the star and A1 predict V800 of night N1 only; contrasts on V1500 or night N2 with B have no B "
    "(p = 1, 'no aplica'). X-I4-hgb (S4 fog) has no artefact in this freeze: p = 1.",
    "Wind: B and the star exist for the effective event (E4) only; the secondary events (S5, S8) have A0, A0 "
    "without correction, C and P.",
]


# =========================================================================== contrasts without an arm (declared)
def not_applicable(inventory: dict, b_is: dict, star: dict, a1_is: dict) -> dict[str, str]:
    """The contrasts of the inventory that cannot exist in this freeze, with the reason; declared in
    ``frozen_choices.json`` before the opening and published as "no aplica" with p = 1 (never as "n/r").

    * B and the star are fitted on the effective event (E4) of wind only: every wind contrast with B or the star
      on another event (S5 B - A0 on 20/10 and 15/10) has no B;
    * in fog, B, the star and A1 predict V800 of night N1 only (S8 V1500 B - A0);
    * no arm is predicted on night N2 in this freeze (S6 N2, also A0 - C);
    * X-I4-hgb has no artefact (S4 fog);
    * B - A1 when B is A1, and star - A0 when B is the star."""
    out = {}
    for c in inventory["contrasts"]:
        arms = {c["model"], c["comparator"]}
        sub = c["subset"]
        if c["hazard"] == "wind" and arms & {"B", "STAR"} and sub.get("event", "main") != "main":
            out[c["id"]] = "no B / star on this event: they are fitted on the effective event (E4) only"
        elif c["hazard"] == "fog" and sub.get("night", 1) == 2:
            out[c["id"]] = "night N2 is not predicted by any arm in this freeze"
        elif c["hazard"] == "fog" and arms & {"B", "STAR", "A1"} and sub.get("event", "V800") != "V800":
            out[c["id"]] = "B, the star and A1 predict V800 (night N1) only"
        elif "XI4hgb" in arms:
            out[c["id"]] = "X-I4-hgb has no artefact in this freeze"
        elif c["id"] == "S2.fog.B-A1" and b_is.get("fog") == a1_is.get("fog"):
            out[c["id"]] = "B is A1"
        elif c["id"].startswith("S3.") and b_is.get(c["hazard"]) == star.get(c["hazard"]):
            out[c["id"]] = "B is the star"
    return out


def legacy_fog_inputs() -> list[str]:
    """``$AWR_DATA_DIR`` keys of the files M3 read for the seven old fog source airports with the < 2025 filter
    (``awr.m3_fog.LegacySource``): the METAR source and the ``ens_fog`` months before 2025-01, pinned by SHA-256."""
    from awr import a0_surface as a0
    from awr import fog
    from awr import m3_fog as mf

    auth = fog.authorize_g4(a0.FROZEN3, a0.OPENED3)
    keys = []
    for icao in mf.SOURCE_OLD:
        keys.append(data_key(fog.metar_path(icao, True, DATA_DIR, auth)))
        for m in ("ifs", "gefs"):
            keys += [data_key(p) for p in fog.ensemble_files(m, icao, True, DATA_DIR, auth) if p.stem < "2025-01"]
    return sorted(set(keys))

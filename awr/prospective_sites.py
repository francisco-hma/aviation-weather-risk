"""Phase 7, block M6: LEMD and LEMG in the prospective capture (wind and fog), the two main airports.

The surface freeze of phase 7 fixed A0, B and C for the ten NEW airports only (frozen_choices.json has no B and no
reference table for LEMD or LEMG).  For these two the capture uses what the earlier phases already delivered, pinned
here by hash BEFORE the first pass of the window (``results/phase7/prospective_extra_freeze.json``; the surface
freeze itself is not touched):

* wind  A0 = phase 1 (``awr.a0_surface`` procedure with the frozen ``awr.pipeline`` events, IFS + GEFS pooled, 90-day
  correction; hash = the ``wind_A0`` inference hash of the freeze, whose frozen sites are LEMD and LEMG);
  B = the delivered phase-2 models (``$AWR_DATA_DIR/phase2/models/ifs_gefs``: L1c at LEMD and L2 at LEMG for E3,
  the level chosen on the validation year; ``awr.postprocess.api.predict``); C = frozen month x hour climatology
  at the cut of the window (``awr.frozen_refs``, the 5 calendar years before the cut).  Events: E3 (AIP criterion)
  and E2_20.
* fog   A0 = L1 of phase 3 (fold S2024, the freeze's ``fog_L1_S2024``); B = the freeze's global B (N7 = mean of N5
  and N6; LEMD and LEMG are among the airports it was trained on); C = frozen monthly climatology at the cut.
  Event V800 of night N1.  The approximate LVP of LEMD (the headline of the fog window) has A0 (L1's local layer) and
  C but NO B: the manifest needs B in every case, so LVP is NOT sealed (written in the manifest coverage).

Nothing here is fitted: every model is read as delivered and checked against the hash pinned in the extra freeze.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from awr import custody as cu
from awr import frozen_refs as fr_
from awr.config import DATA_DIR, SITES
from awr.prospective_common import (
    REPO,
    ProspectiveError,
    canonical,
    iso,
    sha256_bytes,
    sha256_file,
    utc,
    write_json,
)

SITES_LIVE = ("LEMD", "LEMG")
EXTRA_FREEZE_PATH = cu.RESULTS / "prospective_extra_freeze.json"
REFS_DIR = DATA_DIR / "phase7" / "prospective" / "refs"
PHASE2_DIR = DATA_DIR / "phase2" / "models"
PHASE2_CONFIG = "ifs_gefs"
WIND_EVENTS = ("E3", "E2_20")
FOG_REF_EVENTS = ("v800", "lvp")
LEADS = tuple(range(9, 73, 3))
SCHEMA = "phase7-prospective-extra-v1"


class ExtraFreezeError(ProspectiveError):
    """What the extra freeze pinned does not hold on this machine."""


def site_coords() -> dict[str, tuple[float, float]]:
    return {s: SITES[s] for s in SITES_LIVE}


# =========================================================================== reference tables at the cut
def _metar(icao: str) -> pd.DataFrame:
    return pd.read_parquet(DATA_DIR / "metar" / f"{icao}.parquet")


def build_reference_tables(cut, refs_dir: Path = REFS_DIR, metar_fn=_metar) -> dict:
    """C of wind (E3, E2_20) and fog (V800, LVP) of LEMD and LEMG at ``cut`` (labels that were available at the cut,
    the 5 calendar years before it for wind), written as parquet; returns ``{name: {file, rows, table_sha256}}``."""
    from awr.crosswind import observed_series

    refs_dir = Path(refs_dir)
    refs_dir.mkdir(parents=True, exist_ok=True)
    out = {}
    for icao in SITES_LIVE:
        reader = fr_.FrameReader(metar_fn(icao))
        wt = fr_.build_wind_tables(reader, icao, cut, lambda rep, times, i=icao: observed_series(rep, i, pd.DatetimeIndex(times).as_unit(rep["valid"].dt.unit)), WIND_EVENTS)
        ft = fr_.build_fog_tables(reader, icao, cut, FOG_REF_EVENTS)
        for name, tab in {f"wind_{icao}_C": wt["C"], **{f"fog_{icao}_{k}": v for k, v in ft.items() if k.startswith("C_")}}.items():
            path = refs_dir / f"{name}.parquet"
            tab.to_parquet(path, index=False)
            out[name] = {"file": f"$AWR_DATA_DIR/phase7/prospective/refs/{name}.parquet", "rows": len(tab),
                         "table_sha256": fr_.table_sha256(tab)}
    return out


def phase2_files(models_dir: Path = PHASE2_DIR, config: str = PHASE2_CONFIG) -> dict[str, str]:
    d = Path(models_dir) / config
    files = {f"{config}/{p.name}": sha256_file(p) for p in sorted(d.iterdir()) if p.is_file()}
    files["default.json"] = sha256_file(Path(models_dir) / "default.json")
    return files


def pin_extra(frozen_sha256: str, cut, *, path: Path = EXTRA_FREEZE_PATH, refs_dir: Path = REFS_DIR,
              models_dir: Path = PHASE2_DIR, metar_fn=_metar) -> dict:
    """Write the extra freeze (once: an existing file is never overwritten)."""
    if Path(path).exists():
        raise ExtraFreezeError(f"{path} exists: the pin is written once, before the first pass")
    frozen = json.loads(cu.FROZEN_PATH.read_bytes())
    if sha256_file(cu.FROZEN_PATH) != frozen_sha256:
        raise ExtraFreezeError("frozen_choices.json is not the freeze named in the windows file")
    tables = build_reference_tables(cut, refs_dir, metar_fn)
    p2 = phase2_files(models_dir)
    inf = frozen["inference_sha256"]
    rec = {
        "schema": SCHEMA,
        "pinned_utc": iso(pd.Timestamp.now(tz="UTC")),
        "frozen_choices_sha256": frozen_sha256,
        "cut": iso(cut),
        "sites": list(SITES_LIVE),
        "note": "LEMD and LEMG have no B and no reference tables in frozen_choices.json: these artefacts (delivered by "
                "phases 1-3, unchanged) are pinned here before day 0. The surface freeze is not modified.",
        "wind": {
            "events": list(WIND_EVENTS),
            "A0": {"inference_sha256": inf["A0"]["wind_A0"], "source": "results/phase7/a0/wind_A0.json (frozen sites LEMD, LEMG)"},
            "B": {"what": "phase-2 delivered models (L1c at LEMD, L2 at LEMG for E3), config ifs_gefs", "files": p2,
                  "inference_sha256": sha256_bytes(canonical({"arm": "B", "sites": list(SITES_LIVE), "files": p2}))},
            "C": {k: v for k, v in tables.items() if k.startswith("wind_")},
        },
        "fog": {
            "event": "V800 night N1 (LVP: A0 and C only, no B: not sealed)",
            "A0": {"inference_sha256": inf["A0"]["fog_L1_S2024"], "source": "results/phase7/a0/fog_L1_S2024.json"},
            "B": {"what": "the freeze's global B (mean of N5 and N6), applied to LEMD and LEMG",
                  "members": {k: inf["B"][k] for k in frozen["models"]["fog"]["B"]}},
            "C": {k: v for k, v in tables.items() if k.startswith("fog_")},
        },
    }
    rec["sha256"] = sha256_bytes(canonical({k: v for k, v in rec.items() if k != "sha256"}))
    write_json(Path(path), rec)
    return rec


def load_extra(path: Path = EXTRA_FREEZE_PATH, models_dir: Path = PHASE2_DIR, refs_dir: Path = REFS_DIR) -> dict | None:
    """The pinned set, re-checked: the record's own hash, every phase-2 file and every reference table.  None if the
    file does not exist (the pass then seals the new airports only)."""
    path = Path(path)
    if not path.is_file():
        return None
    rec = json.loads(path.read_text())
    if rec.get("sha256") != sha256_bytes(canonical({k: v for k, v in rec.items() if k != "sha256"})):
        raise ExtraFreezeError("prospective_extra_freeze.json does not match its own hash")
    now = phase2_files(models_dir)
    if now != rec["wind"]["B"]["files"]:
        bad = sorted(k for k in set(now) | set(rec["wind"]["B"]["files"]) if now.get(k) != rec["wind"]["B"]["files"].get(k))
        raise ExtraFreezeError(f"phase-2 models changed since the pin: {bad}")
    tables = {}
    for name, e in {**rec["wind"]["C"], **rec["fog"]["C"]}.items():
        df = pd.read_parquet(Path(refs_dir) / f"{name}.parquet")
        if fr_.table_sha256(df) != e["table_sha256"]:
            raise ExtraFreezeError(f"{name}: does not match the pinned table")
        tables[name] = df
    rec["_tables"] = tables
    rec["_file_sha256"] = sha256_file(path)
    return rec


def arm_hashes(extra: dict) -> dict:
    """Hashes of the arms of LEMD and LEMG, for the manifest."""
    return {"wind": {"A0": extra["wind"]["A0"]["inference_sha256"], "B": extra["wind"]["B"]["inference_sha256"],
                     "C": sha256_bytes(canonical({k: v["table_sha256"] for k, v in sorted(extra["wind"]["C"].items())}))},
            "fog": {"C": sha256_bytes(canonical({k: v["table_sha256"] for k, v in sorted(extra["fog"]["C"].items())}))}}


# =========================================================================== wind
def predict_wind(extra: dict, reader, day, win, log=print) -> pd.DataFrame:
    """A0 (phase 1), B (phase-2 delivered) and C of E3 and E2_20 at LEMD and LEMG for the run of ``day``."""
    from awr import a0_surface as a0
    from awr.crosswind import observed_series
    from awr.postprocess import api as p2
    from awr.postprocess import features as F

    d = utc(day).normalize()
    rows = []
    for site in SITES_LIVE:
        metar = reader.metar(site)
        times = pd.date_range(metar["valid"].min().ceil("D"), metar["valid"].max().floor("3h"), freq="3h")
        obs = observed_series(metar, site, times)
        per_pred, per_feat = {}, {}
        for m in a0.WIND_MODELS:
            months = reader.months(m, site, "ens", win.warmup + win.months)
            parts = [reader.ens(m, site, mo) for mo in months]
            cases, arrs = a0.members_from_parts(parts, m, win.end)
            per_pred[m], _ = a0.wind_model_predict(a0.frozen_counts_fn(site), cases, arrs, obs, m)
            sel = (pd.DatetimeIndex(cases["init_time"]).tz_convert("UTC") == d)
            per_feat[m] = (cases[sel].reset_index(drop=True), {k: v[sel] for k, v in arrs.items()})
        wide = a0.pooled_probabilities(per_pred, list(WIND_EVENTS))
        wide = wide[(pd.DatetimeIndex(wide["init_time"]).tz_convert("UTC") == d) & wide["lead_h"].isin(LEADS)]
        tab, _ = F.ensemble_features(per_feat, site)
        tab = tab[tab["lead_h"].isin(LEADS)].reset_index(drop=True)
        p2out = []
        for blk, g in tab.groupby("block"):
            o = p2.predict(g, site, blk, config=PHASE2_CONFIG, models_dir=PHASE2_DIR)
            o["lead_h"], o["init_time"] = g["lead_h"].to_numpy(), g["init_time"].to_numpy()
            p2out.append(o)
        b = pd.concat(p2out, ignore_index=True)
        b["init_time"] = pd.to_datetime(b["init_time"], utc=True)
        for ev in WIND_EVENTS:
            ctab = extra["_tables"][f"wind_{site}_C"]
            df = wide[["init_time", "lead_h", "valid_time", f"p_pool_cor_{ev}"]].rename(columns={f"p_pool_cor_{ev}": "p_A0"})
            df["init_time"] = pd.to_datetime(df["init_time"], utc=True)
            df = df.merge(b[["init_time", "lead_h", f"p_{ev}"]].rename(columns={f"p_{ev}": "p_B"}),
                          on=["init_time", "lead_h"], how="left")
            df["p_C"] = fr_.wind_climatology_forecast(ctab, ev, df["valid_time"])
            df["icao"], df["event"], df["hazard"], df["night"] = site, ev, "wind", np.nan
            rows.append(df)
        log(f"wind {site}: {len(wide)} cases (A0 phase 1, B phase 2, C at the cut)")
    out = pd.concat(rows, ignore_index=True)
    out["p_P"], out["p_A1"] = np.nan, np.nan
    return out


# =========================================================================== fog
def predict_fog(frozen: dict, extra: dict, reader, day, win, log=print) -> pd.DataFrame:
    """A0 (L1, S2024), B (the freeze's global B) and C of V800 of night N1 at LEMD and LEMG."""
    from awr import a0_surface as a0
    from awr import m4_entry as m4

    a0m = a0.FogL1(m4.load_json(frozen, frozen["models"]["fog"]["A0"]))
    members = [m4.load_model(frozen, k) for k in frozen["models"]["fog"]["B"]]
    desc = pd.read_csv(m4.data_path(frozen["e3_file"])).set_index("icao")
    rows = []
    for site in SITES_LIVE:
        c = m4.fog_case_frame(site, reader, desc, win)
        if c.empty:
            continue
        runs = pd.DatetimeIndex(c["run"]).tz_localize("UTC")
        p_g = np.mean([m.predict(c) for m in members], axis=0)  # option G: the global model as it is
        pa0 = a0m.predict(c)
        df = pd.DataFrame({"init_time": runs, "valid_time": runs + pd.Timedelta(days=1), "p_A0": pa0["v800"].to_numpy(float),
                           "p_B": p_g})
        df["p_C"] = fr_.fog_climatology_forecast(extra["_tables"][f"fog_{site}_C_v800"], df["valid_time"])
        df["icao"], df["event"], df["hazard"], df["lead_h"], df["night"] = site, "V800", "fog", np.nan, 1.0
        df["p_P"], df["p_A1"] = np.nan, np.nan
        rows.append(df)
        log(f"fog {site}: {len(df)} nights (A0 L1, B global, C at the cut)")
    return pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()


def repo_hash(rel: str) -> str:
    return sha256_file(REPO / rel)

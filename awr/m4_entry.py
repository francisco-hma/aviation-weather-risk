"""Phase 7, block M4: the entry points of the single opening of the 2025+ surface test (plan v4, 8.1; gate G4),
called by ``scripts/phase7_open_test.py`` only after the reservation (``test_opened.json``) exists.

* :func:`predict` -- the frozen inference on the closed test cases, every arm in one long table (keys and
  probabilities, NO label): A0 (``awr.a0_surface``: wind IFS + GEFS pooled with the 90-day correction, and its
  sensitivity without it; fog L1 S2024 with the airport adapter), B = the G of M3 with the airport option
  (V5 in wind, N7 = mean of N5 and N6 in fog; option L applies the frozen 2-parameter recalibration), the star
  (V1 / N1), A1 (N1, fog), and the frozen references C and P of the cut 2025-01-01 (``awr.frozen_refs``).
  Every artefact is re-hashed against ``frozen_choices.json`` before it is parsed.  The METAR a case consumes
  as an input is read as of its cut (``awr.custody.AsofReader``) and its ``avail_assumed`` is checked against
  the case availability.  Only cases whose four times are in the test (``awr.custody.assign_tramo``) are kept.
* :func:`labels` -- the observed events for the KEYS of the sealed cases (no probability is given to it).
* :func:`quarantine_check` -- amendment E-1: before any score, the 114 Kaggle copies of GEFS 2026-06..2026-11 in
  ``$AWR_DATA_DIR/phase7/quarantine_pull/`` are compared value by value with the custodied Mac copies
  (column equality, row count, maximum absolute difference per variable).  The table is published as a
  deviation; with a difference > 1e-6 in a variable the predictor uses, the script makes and seals a
  sensitivity prediction with the Kaggle copies substituted.

Nothing here runs before the opening: every function needs the opening order of ``awr.custody``.
"""
from __future__ import annotations

import hashlib
import io
import json
import pickle
import re
from pathlib import Path

import numpy as np
import pandas as pd

from awr import a0_surface as a0
from awr import crosswind_spain as cs
from awr import custody as cu
from awr import fog
from awr import frozen_refs as fr_
from awr import m3_fog as mf
from awr import m3_models as mm
from awr import m3_wind as mw
from awr.config import DATA_DIR
from awr.pipeline import PERSIST_ANCHOR_H


class Window:
    """The cases scored: the closed test (default) or, for the rehearsal, a learning window outside the custody.
    ``months`` are the init months read; ``warmup`` the months before (90-day factor, rain24, last METAR)."""

    def __init__(self, start, end, test: bool):
        self.start, self.end, self.test = cu._utc([start])[0], cu._utc([end])[0], test
        last = self.end - pd.Timedelta(days=1)
        self.months = pd.period_range(self.start.strftime("%Y-%m"), last.strftime("%Y-%m"), freq="M").strftime("%Y-%m").tolist()
        first_warm = (self.start - pd.Timedelta(days=120)).strftime("%Y-%m")
        prev = (self.start - pd.Timedelta(days=1)).strftime("%Y-%m")
        self.warmup = pd.period_range(first_warm, prev, freq="M").strftime("%Y-%m").tolist()

    def mask(self, init, avail, valid, obs_end) -> np.ndarray:
        if self.test:
            return cu.assign_tramo(init, avail, valid, obs_end) == "test"
        t = [pd.DatetimeIndex(x) for x in (init, avail, valid, obs_end)]
        return np.all([(x >= self.start) & (x < self.end) for x in t], axis=0)


TEST = Window(cu.TEST_START, cu.TEST_END, test=True)
REHEARSAL = Window("2024-01-01", "2025-01-01", test=False)  # learning data: wiring rehearsal, in-sample for B
QUARANTINE_DIR = DATA_DIR / "phase7" / "quarantine_pull"
E1_TOL = 1e-6
ENS_KEYS = ("init_time", "lead_h", "member")
# the event name of the inventory (subset "event") of each wind event id of awr.crosswind_spain
WIND_ALIAS = {"comun_20_10": "common_20_10", "comun_15_10": "common_15_10", "aip_lebl_noche": "night",
              "aip_leib_cola_medio": "nogust"}
FOG_EVENTS = {"V800": "v800", "V1500": "v1500"}


class EntryError(RuntimeError):
    """The frozen inference cannot run as frozen (an artefact does not match its pin, a missing input)."""


# =========================================================================== artefacts, checked before parsing
def data_path(key: str) -> Path:
    """A ``files`` key of frozen_choices.json: ``$AWR_DATA_DIR/...`` or repo-relative."""
    if key.startswith("$AWR_DATA_DIR/"):
        return DATA_DIR / key[len("$AWR_DATA_DIR/"):]
    return cu.REPO_ROOT / key


def checked_bytes(frozen: dict, key: str) -> bytes:
    data = data_path(key).read_bytes()
    if hashlib.sha256(data).hexdigest() != frozen["files"].get(key):
        raise EntryError(f"{key}: does not match frozen_choices.json")
    return data


def load_json(frozen: dict, key: str) -> dict:
    return json.loads(checked_bytes(frozen, key))


def load_table(frozen: dict, key: str) -> pd.DataFrame:
    return pd.read_parquet(io.BytesIO(checked_bytes(frozen, key)))


def _rebuild_net(d: dict):
    """A network exported by ``awr.m3_run.exportable`` (arrays) back into a predicting model."""
    import torch

    if d["learner"] == "FogNetModel":
        model = mm.FogNetModel(d["config"])
    elif d["learner"] == "WindNet":
        model = mm.WindNet(mm.WIND_COLUMNS["V4"], d["config"])
    else:  # pragma: no cover
        raise EntryError(f"unknown network {d['learner']}")
    net = model._net(d["epochs"])
    net.mean_, net.scale_, net.site_index_ = d["mean"], d["scale"], d["site_index"]
    nets = []
    for seed, sd in zip(net.seeds, d["state_dicts"]):
        n = net._net(len(d["mean"]), len(d["site_index"]), seed)
        n.load_state_dict({k: torch.tensor(v) for k, v in sd.items()})
        n.eval()
        nets.append(n)
    net.nets_ = nets
    model.net, model.design, model.epochs = net, d["design"], d["epochs"]
    return model


def load_model(frozen: dict, key: str):
    """A final model of M3 (our own pickle, unpickled only after its SHA-256 matched the freeze)."""
    obj = pickle.loads(checked_bytes(frozen, key))["model"]
    return _rebuild_net(obj) if isinstance(obj, dict) and obj.get("kind") == "net" else obj


def apply_option(p_g: np.ndarray, option: str, fit: dict | None) -> np.ndarray:
    """B of one airport from G: G itself, or the frozen recalibration L (``logit p = a + b logit p_G``)."""
    from awr.selection import Recalibration

    if option == "G":
        return np.asarray(p_g, float)
    if option == "L":
        return Recalibration(fit["a"], fit["b"], bool(fit["ok"])).predict(p_g)
    raise EntryError(f"option {option!r} has no frozen artefact (S is not served by this freeze)")


# =========================================================================== the test reader
class RehearsalReader:
    """The ``TestReader`` interface over the DEVELOPMENT files only (``DevReader`` + the as-of rule of
    ``awr.frozen_refs.FrameReader``): the rehearsal never touches the custody."""

    def __init__(self, override: dict[str, Path] | None = None):
        self.dev = cu.DevReader()
        self.files = self.dev.files
        self.entries: dict = {}
        self.override = {k: Path(v) for k, v in (override or {}).items()}
        self._asof: dict[str, fr_.FrameReader] = {}
        self.used: set[str] = set()
        self.asof = self

    @property
    def lat(self):
        return cu.LAT_METAR

    def metar(self, icao: str, t_cut=None, columns=None):
        if icao not in self._asof:
            self._asof[icao] = fr_.FrameReader(self.dev.metar(icao))
        if t_cut is None:  # the TestReader signature: the whole development series
            df = self._asof[icao].reports
            return df[list(columns)].copy() if columns is not None else df.copy()
        return self._asof[icao].metar(icao, t_cut)

    def ens(self, model: str, icao: str, month: str, root: str = "ens") -> pd.DataFrame:
        rel = f"{root}/{model}/{icao}/{month}.parquet"
        self.used.add(rel)
        if rel in self.override:
            return pd.read_parquet(self.override[rel])
        return self.dev.ens(model, icao, month, root)

    def months(self, model: str, icao: str, root: str, months) -> list[str]:
        return [m for m in months if f"{root}/{model}/{icao}/{m}.parquet" in self.files
                or f"phase7/dev/{root}/{model}/{icao}/{m}.parquet" in self.files]


class TestReader:
    """The ``DevReader`` interface over learning + closed test (``.files``, ``.metar``, ``.ens``), for the
    evaluator only: it needs the opening order.  ``override`` maps a data-relative ensemble path to another
    file (E-1 sensitivity with the Kaggle copies)."""

    def __init__(self, order, override: dict[str, Path] | None = None, manifest: Path | None = None,
                 allowlist: Path | None = None, data_dir: Path | None = None):
        cu.require_opening(order, "test reader")
        self.order = order
        self.data_dir = Path(data_dir or DATA_DIR)
        manifest = Path(manifest or cu.MANIFEST_PATH)
        man = json.loads(manifest.read_text())
        self.asof = cu.AsofReader(order, manifest=manifest, allowlist=Path(allowlist or cu.ALLOWLIST_PATH),
                                  data_dir=self.data_dir)
        self.dev = self.asof.dev
        self.entries = man["entries"]
        # files of a closed phase left IN PLACE by M1 with rows on or after the cut (never in the allow-list):
        # today ens_fog/{ifs,gefs}/LEZL/2025-*, 2026-* (pinned by phase 3).  Read only with the opening order,
        # each checked against the SHA-256 the custody manifest recorded for it (the manifest is pinned).
        self.in_place = {k: v for k, v in man.get("exceptions", {}).items() if k not in self.dev.files}
        self.files = {**self.dev.files, **{k: {} for k in self.entries}, **{k: {} for k in self.in_place}}
        self.override = {k: Path(v) for k, v in (override or {}).items()}
        self.used: set[str] = set()

    def custody_bytes(self, rel: str) -> bytes:
        e = self.entries[rel]
        return self.asof.read_custody(e["test"]["path"] if "test" in e else e["original"]["path"])

    def in_place_bytes(self, rel: str) -> bytes:
        """A closed-phase file left in place (see ``in_place``): opening order, then its recorded SHA-256."""
        cu.require_opening(self.order, rel)
        data = (self.data_dir / rel).read_bytes()
        if hashlib.sha256(data).hexdigest() != self.in_place[rel]["sha256"]:
            raise cu.CustodyError(f"{rel}: does not match the SHA-256 the custody manifest recorded for it")
        return data

    def ens(self, model: str, icao: str, month: str, root: str = "ens") -> pd.DataFrame:
        rel = f"{root}/{model}/{icao}/{month}.parquet"
        self.used.add(rel)
        if rel in self.override:
            return pd.read_parquet(self.override[rel])
        if rel in self.entries:
            test = pd.read_parquet(io.BytesIO(self.custody_bytes(rel)))
            if "test" in self.entries[rel]:  # a split file: development part + closed part
                return pd.concat([self.dev.ens(model, icao, month, root), test], ignore_index=True)
            return test
        if rel in self.in_place:
            return pd.read_parquet(io.BytesIO(self.in_place_bytes(rel)))
        return self.dev.ens(model, icao, month, root)

    def metar(self, icao: str, columns=None) -> pd.DataFrame:
        df = self.asof._full(icao)
        return df[list(columns)].copy() if columns is not None else df.copy()

    def months(self, model: str, icao: str, root: str, months) -> list[str]:
        """The months asked, all of them: a missing month is an error, never a silent drop of cases."""
        have = [m for m in months if f"{root}/{model}/{icao}/{m}.parquet" in self.files
                or f"phase7/dev/{root}/{model}/{icao}/{m}.parquet" in self.files]
        if len(have) != len(months):
            raise EntryError(f"{root}/{model}/{icao}: months {sorted(set(months) - set(have))} not found")
        return have


# =========================================================================== inputs of the opening, by name only
def required_inputs(frozen: dict, win: Window = TEST) -> dict[str, str]:
    """``{data-relative path: what}`` of every ensemble month the predictor of ``win`` opens (each airport,
    model and root, exactly the months of :func:`wind_case_frame`, :func:`wind_a0` and :func:`fog_case_frame`),
    plus ``metar:<ICAO>`` for the METAR of every airport (development part + closed part)."""
    out: dict[str, str] = {}
    pop = frozen["population"]
    for icao in pop["wind"]["airports"]:
        for m in a0.WIND_MODELS:
            for mo in dict.fromkeys(win.warmup + win.months):
                out[f"ens/{m}/{icao}/{mo}.parquet"] = f"wind {icao}: members ({m})"
            for mo in win.months:
                out[f"ens_fog/{m}/{icao}/{mo}.parquet"] = f"wind {icao}: ens_fog means ({m})"
    for icao in pop["fog"]["airports"]:
        for m in ("ifs", "gefs"):
            for mo in win.warmup[-1:] + win.months:
                out.setdefault(f"ens_fog/{m}/{icao}/{mo}.parquet", f"fog {icao}: N1 features ({m})")
    for icao in dict.fromkeys(pop["wind"]["airports"] + pop["fog"]["airports"]):
        out[f"metar:{icao}"] = f"METAR {icao}"
    return out


def missing_inputs(frozen: dict, win: Window = TEST, manifest: Path | None = None, allowlist: Path | None = None,
                   data_dir: Path | None = None) -> list[str]:
    """The inputs of :func:`required_inputs` that would not resolve at the opening, looking ONLY at names: the
    allow-list, the custody manifest (its entries and the closed-phase files left in place) and the existence of
    the file each resolves to (``stat``, no byte is read).  On a learning window (``win.test`` False) only the
    allow-list counts, as in the rehearsal."""
    d = Path(data_dir or DATA_DIR)
    man = json.loads(Path(manifest or cu.MANIFEST_PATH).read_text())
    files = json.loads(Path(allowlist or cu.ALLOWLIST_PATH).read_text())["files"]
    entries = man.get("entries", {}) if win.test else {}
    in_place = {k: v for k, v in man.get("exceptions", {}).items() if k not in files} if win.test else {}
    custody = cu.custody_dir(d)

    def where(rel: str) -> list[Path] | None:
        if f"phase7/dev/{rel}" in files:
            out = [d / "phase7" / "dev" / rel]
            if rel in entries and "test" in entries[rel]:
                out.append(custody / entries[rel]["test"]["path"])
            return out
        if rel in entries:
            e = entries[rel]
            return [custody / (e["test"]["path"] if "test" in e else e["original"]["path"])]
        if rel in in_place:
            return [d / rel]
        if rel in files:
            return [d / rel]
        return None

    miss = []
    for rel, what in required_inputs(frozen, win).items():
        if rel.startswith("metar:"):
            icao = rel.split(":", 1)[1]
            dev = [r for r, m in files.items() if m.get("kind") == "metar_dev" and m.get("icao") == icao]
            if len(dev) != 1:
                miss.append(f"{rel} ({what}): {len(dev)} development METAR files in the allow-list")
                continue
            paths = [d / dev[0]]
            if win.test:
                src = files[dev[0]].get("source")
                if src not in entries or "test" not in entries[src]:
                    miss.append(f"{rel} ({what}): no closed part of {src} in the custody manifest")
                    continue
                paths.append(custody / entries[src]["test"]["path"])
        else:
            paths = where(rel)
            if paths is None:
                miss.append(f"{rel} ({what}): neither in the allow-list nor in the custody manifest")
                continue
        miss += [f"{rel} ({what}): {p} does not exist" for p in paths if not p.exists()]
    return miss


def check_inputs(frozen: dict, manifest: Path | None = None, allowlist: Path | None = None) -> list[str]:
    """Entry point ``input_check`` (called by the guard BEFORE the reservation): :func:`missing_inputs` of the
    closed test.  Reads names and manifests only."""
    return missing_inputs(frozen, TEST, manifest, allowlist)


def _check_avail(obs_time_max, case_avail, what: str) -> None:
    oa = pd.DatetimeIndex(pd.to_datetime(obs_time_max, utc=True)) + cu.LAT_METAR
    ca = pd.DatetimeIndex(pd.to_datetime(case_avail, utc=True))
    bad = oa.notna() & (oa > ca)
    if bad.any():
        raise cu.CustodyError(f"{what}: {int(bad.sum())} cases consume a METAR after their availability")


# =========================================================================== wind
def wind_tables(frozen: dict, icao: str) -> dict[str, pd.DataFrame]:
    ref = frozen["references"]["wind"][icao]
    return {k: load_table(frozen, v) for k, v in ref["files"].items()}


def wind_case_frame(icao: str, reader, spec: cs.WindEventSpec, win: Window = TEST, models: tuple = a0.WIND_MODELS):
    """The V1..V6 columns of ``awr.m3_wind`` for the test cases of ``icao`` (no label): member counts, XW/TW,
    sectors x bands, ens_fog means and the last METAR <= 07:00 UTC of the run day."""
    tabs = {}
    for m in models:
        months = reader.months(m, icao, "ens", win.warmup[-1:] + win.months)
        parts = [reader.ens(m, icao, mo) for mo in months]
        cases, arrs = a0.members_from_parts(parts, m, win.end)
        cases = cases[cases["init_time"] >= win.start]
        arrs = {k: v[cases.index.to_numpy()] for k, v in arrs.items()}
        tabs[m] = mw.member_pass(spec, cases.reset_index(drop=True), arrs)
    keys = ["init_time", "lead_h", "valid_time"]
    t = tabs["ifs"].merge(tabs["gefs"], on=keys, suffixes=("_i", "_g"))
    df = t[keys].copy()
    df.insert(0, "icao", icao)
    for m, sfx in (("ifs", "_i"), ("gefs", "_g")):
        df[f"{m}_k"], df[f"{m}_n"] = t[f"k{sfx}"].to_numpy(float), t[f"n{sfx}"].to_numpy(float)
        with np.errstate(all="ignore"):
            df[f"{m}_f"] = np.where(df[f"{m}_n"] > 0, mw._logit((df[f"{m}_k"] + 0.5) / (df[f"{m}_n"] + 1.0)), np.nan)
    both = lambda c: t[f"{c}_i"].to_numpy(float) + t[f"{c}_g"].to_numpy(float)
    df["xw_mean"], df["xw_sd"] = mw._mean_sd(both("nxw"), both("sxw"), both("sxw2"))
    df["tw_mean"], df["tw_sd"] = mw._mean_sd(both("ntw"), both("stw"), both("stw2"))
    with np.errstate(all="ignore"):
        um, vm = both("su") / both("nuv"), both("sv") / both("nuv")
    sec, band = mw.sector_band(um, vm, df["valid_time"])
    df = mw.add_sector_columns(df, sec, band)
    for m in models:
        months = reader.months(m, icao, "ens_fog", win.months)
        df = df.merge(mw._fog_means(reader, icao, m, months), on=["init_time", "lead_h"], how="left")
    df["init_time"] = pd.DatetimeIndex(df["init_time"]).as_unit("ns")
    days = pd.DatetimeIndex(df["init_time"].unique())
    rep = reader.asof.metar(icao, days.max() + pd.Timedelta(hours=mw.OBS_CUT_H) + cu.LAT_METAR)
    ob = mw.last_report_features(rep, spec, days)  # merge_asof backward at D + 07:00: causal by construction
    df = df.merge(ob, on="init_time", how="left")
    _check_avail(df["obs_time_max"], df["init_time"] + pd.Timedelta(hours=cu.WIND_AVAIL_H), f"V4 METAR {icao}")
    for c in ("obs_spd", "obs_xw", "obs_tw"):
        df[f"{c}_x"] = df[c] * (1.0 - df["lead_h"] / 72.0)
    keep = (df["ifs_n"] > 0) & (df["gefs_n"] > 0) & df["lead_h"].isin(mw.LEADS)
    return df.loc[keep].reset_index(drop=True)


def wind_a0(icao: str, reader, event_ids, win: Window = TEST) -> pd.DataFrame:
    """A0 (corrected and raw) of every event on the test cases: ``awr.a0_surface`` procedure; the 90-day factor
    uses only the observed speed and gust of [D - 90 d, D) (no label column is passed)."""
    specs = [cs.event_spec(icao, e) for e in event_ids]
    metar = reader.metar(icao)
    obs = cs.observed_table(metar, [], a0.wind_times(metar))[["valid_time", "obs_speed", "obs_gust"]]
    per_model = {}
    for m in a0.WIND_MODELS:
        months = reader.months(m, icao, "ens", win.warmup + win.months)
        parts = [reader.ens(m, icao, mo) for mo in months]
        cases, arrs = a0.members_from_parts(parts, m, win.end)
        per_model[m], _ = a0.wind_model_predict(a0.spain_counts_fn(specs), cases, arrs, obs, m)
        del arrs
    wide = a0.pooled_probabilities(per_model, list(event_ids))
    wide = wide[wide["init_time"] >= win.start].reset_index(drop=True)
    # provenance of the 90-day factor (plan 2.3, 11): its pairs have valid time in [D - 90 d, D), so the latest
    # report it can use is the one nearest to D - 3 h within 10 min (an upper bound on what was consumed)
    t = pd.DatetimeIndex(pd.to_datetime(cs.clean_reports(metar)["valid"], utc=True)).as_unit("ns").asi8
    lim = (pd.DatetimeIndex(pd.to_datetime(wide["init_time"], utc=True)).as_unit("ns")
           - pd.Timedelta(hours=3) + pd.Timedelta(minutes=10)).asi8
    idx = np.searchsorted(t, lim, side="right") - 1
    last = np.where(idx >= 0, t[np.clip(idx, 0, max(len(t) - 1, 0))] if len(t) else pd.NaT.value, pd.NaT.value)
    wide["obs_time_max_A0"] = pd.to_datetime(last, utc=True)
    return wide


def wind_event_rows(icao: str, eff_id: str) -> list[tuple[str, str, bool]]:
    """``(event id, inventory event name, with B and the star)`` of the rows written for ``icao``: the effective
    event as ``main`` (with B and the star), and every event of ``awr.crosswind_spain.event_ids`` under its
    inventory name, the effective one included (the common 20/10 of S5 exists at the ten airports; B and the
    star are fitted on the effective event only, so its duplicate row carries A0, A0 without correction, C, P)."""
    rows = []
    for eid in cs.event_ids(icao):
        if eid == eff_id:
            rows.append((eid, "main", True))
        if eid in WIND_ALIAS:
            rows.append((eid, WIND_ALIAS[eid], False))
        elif eid != eff_id:  # pragma: no cover - every secondary event has an inventory name
            raise EntryError(f"{icao}: event {eid} has no inventory name")
    return rows


def predict_wind(frozen: dict, reader, log=print, win: Window = TEST) -> pd.DataFrame:
    star = load_model(frozen, frozen["models"]["wind"]["STAR"])
    b_members = [load_model(frozen, k) for k in frozen["models"]["wind"]["B"]]
    out = []
    for icao in frozen["population"]["wind"]["airports"]:
        eff = cs.effective_event(icao, data_path(frozen["e4_file"]))
        if eff is None:
            continue
        ids = list(cs.event_ids(icao))
        feats = wind_case_frame(icao, reader, eff, win)
        p_g = np.mean([m.predict(feats) for m in b_members], axis=0)
        fit = frozen["site_l_fits"]["wind"].get(icao)
        feats["p_B"] = apply_option(p_g, frozen["site_options"]["wind"][icao], fit)
        feats["p_STAR"] = star.predict(feats)
        a0w = wind_a0(icao, reader, ids, win)
        tabs = wind_tables(frozen, icao)
        days = pd.DatetimeIndex(a0w["init_time"].unique())
        st = fr_.wind_state_asof(reader.asof, icao, days, lambda r, t: cs.observed_table(r, [cs.event_spec(icao, e) for e in ids], t),
                                 ids, PERSIST_ANCHOR_H)
        feats["obs_time_max_B"] = feats["obs_time_max"]
        for eid, name, with_b in wind_event_rows(icao, eff.event_id):
            d = a0w[["init_time", "lead_h", "valid_time", f"p_pool_cor_{eid}", f"p_pool_raw_{eid}", "obs_time_max_A0"]].rename(
                columns={f"p_pool_cor_{eid}": "p_A0", f"p_pool_raw_{eid}": "p_A0_nocorr"})
            d["p_C"] = fr_.wind_climatology_forecast(tabs["C"], eid, d["valid_time"])
            day = pd.DatetimeIndex(d["init_time"]).tz_localize(None).normalize()
            state = st[f"state_{eid}"].reindex(day).to_numpy()
            d["p_P"] = fr_.wind_persistence_forecast(tabs["P"], eid, d["init_time"], d["lead_h"], state)
            d["obs_time_max_P"] = st["obs_time_max"].reindex(day).to_numpy()
            if with_b:
                d = d.merge(feats[["init_time", "lead_h", "p_B", "p_STAR", "obs_time_max_B"]], on=["init_time", "lead_h"],
                            how="left")
            d["event"] = name
            d["icao"] = icao
            out.append(d)
        log(f"wind {icao}: {len(a0w)} test cases, events {ids}")
    df = pd.concat(out, ignore_index=True)
    init = pd.DatetimeIndex(df["init_time"])
    valid = pd.DatetimeIndex(df["valid_time"])
    keep = win.mask(init, init + pd.Timedelta(hours=cu.WIND_AVAIL_H), valid, valid) & df["lead_h"].isin(mw.LEADS)
    df = df[keep].reset_index(drop=True)
    df["hazard"], df["night"] = "wind", np.nan
    df["case_id"] = init[keep].strftime("%Y%m%d") + "_" + df["lead_h"].astype(int).map("{:02d}".format)
    return df


# =========================================================================== fog
def fog_case_frame(icao: str, reader, desc: pd.DataFrame, win: Window = TEST) -> pd.DataFrame:
    """The N1..N6 columns of ``awr.m3_fog`` for the N1 nights of the test (no label)."""
    lat = fog.SITE_LAT[icao] if icao in fog.SITE_LAT else a0.aip_latitude(icao)
    parts = {m: [reader.ens(m, icao, mo, root="ens_fog") for mo in reader.months(m, icao, "ens_fog", win.warmup[-1:] + win.months)]
             for m in ("ifs", "gefs")}
    cases = a0.fog_features_from_parts(parts, icao, lat)
    cases = cases[pd.DatetimeIndex(cases["run"]) >= win.start.tz_localize(None)].reset_index(drop=True)
    runs = pd.DatetimeIndex(cases["run"]).tz_localize("UTC")
    rep = reader.asof.metar(icao, runs.max() + pd.Timedelta(hours=7) + cu.LAT_METAR)[["valid", "metar"]]
    mt = mf.clean_metar(rep)
    rain = np.fromiter((mf.has_rain(t) for t in mt["metar"].to_numpy()), bool, count=len(mt))
    r24, _, omax = mf.rain_window(mt["valid"], rain, runs)
    cases["rain24"] = r24
    cases["rain_missing"] = np.isnan(r24).astype(float)
    cases["obs_time_max"] = omax.to_numpy() if hasattr(omax, "to_numpy") else omax
    _check_avail(cases["obs_time_max"], runs + pd.Timedelta(hours=cu.FOG_AVAIL_H), f"rain24 {icao}")
    cases["rain24_x_cloud"] = cases["rain24"] * (1.0 - cases["gefs_tcc_dusk"] / 100.0)
    tipo, theta = desc.loc[icao, "tipo"], desc.loc[icao, "rumbo_mar_deg"]
    u = cases[["ifs_u", "gefs_u"]].mean(axis=1, skipna=False).to_numpy(float)
    v = cases[["ifs_v", "gefs_v"]].mean(axis=1, skipna=False).to_numpy(float)
    if tipo == "cuenca" or not np.isfinite(float(theta)):
        cases["onshore"] = 0.0
    else:
        from awr.crosswind import uv_to_speed_dir

        _, d = uv_to_speed_dir(u, v)
        cases["onshore"] = np.where(np.isfinite(d), np.maximum(0.0, np.hypot(u, v) * np.cos(np.deg2rad(d - float(theta)))), np.nan)
    cases["onshore_x_tddmin"] = cases["onshore"] * cases[["ifs_tddmin", "gefs_tddmin"]].mean(axis=1, skipna=False)
    cases["icao"], cases["tipo"] = icao, tipo
    cases["tipo_costa"], cases["tipo_isla_relieve"] = float(tipo == "costa"), float(tipo == "isla_relieve")
    return cases[cases["has_ens"]].reset_index(drop=True)


def predict_fog(frozen: dict, reader, log=print, win: Window = TEST) -> pd.DataFrame:
    a0m = a0.FogL1(load_json(frozen, frozen["models"]["fog"]["A0"]))
    star = load_model(frozen, frozen["models"]["fog"]["STAR"])
    b_members = [load_model(frozen, k) for k in frozen["models"]["fog"]["B"]]
    desc = pd.read_csv(data_path(frozen["e3_file"])).set_index("icao")
    out = []
    for icao in frozen["population"]["fog"]["airports"]:
        c = fog_case_frame(icao, reader, desc, win)
        pa0 = a0m.predict(c)
        p_g = np.mean([m.predict(c) for m in b_members], axis=0)
        p_b = apply_option(p_g, frozen["site_options"]["fog"][icao], frozen["site_l_fits"]["fog"].get(icao))
        p_star = star.predict(c)
        runs = pd.DatetimeIndex(c["run"]).tz_localize("UTC")
        refs = {k: load_table(frozen, v) for k, v in frozen["references"]["fog"][icao]["files"].items()}
        st = fr_.fog_state_asof(reader.asof, icao, runs, list(FOG_EVENTS.values()), fr_.fog_parse(icao))
        day = runs.tz_localize(None).normalize()
        for name, ev in FOG_EVENTS.items():
            state = st[f"state_{ev}"].reindex(day).to_numpy()
            d = pd.DataFrame({"init_time": runs, "valid_time": runs + pd.Timedelta(days=1), "p_A0": pa0[ev].to_numpy(float)})
            d["p_C"] = fr_.fog_climatology_forecast(refs[f"C_{ev}"], d["valid_time"])
            d["p_P"] = fr_.fog_persistence_forecast(refs[f"C_{ev}"], refs[f"P_{ev}"], runs, 1, state)
            d["obs_time_max_P"] = st["obs_time_max"].reindex(day).to_numpy()
            if name == "V800":
                d["p_B"], d["p_STAR"], d["p_A1"] = p_b, p_star, p_star  # A1 = N1 = the star of fog
                d["obs_time_max_B"] = pd.to_datetime(c["obs_time_max"], utc=True).to_numpy()  # rain24 of N4..N6
            d["event"], d["icao"] = name, icao
            out.append(d)
        log(f"fog {icao}: {len(c)} test runs")
    df = pd.concat(out, ignore_index=True)
    init = pd.DatetimeIndex(df["init_time"])
    night = pd.DatetimeIndex(df["valid_time"])
    keep = win.mask(init, init + pd.Timedelta(hours=cu.FOG_AVAIL_H), night, night + pd.Timedelta(hours=fog.WINDOW_H))
    df = df[keep].reset_index(drop=True)
    df["hazard"], df["lead_h"], df["night"] = "fog", np.nan, 1.0
    df["case_id"] = pd.DatetimeIndex(df["init_time"]).strftime("%Y%m%d") + "_N1"
    return df


# =========================================================================== entry points
COLUMNS = ["hazard", "icao", "event", "case_id", "init_time", "valid_time", "lead_h", "night", "p_A0", "p_A0_nocorr",
           "p_B", "p_STAR", "p_A1", "p_C", "p_P", "obs_time_max_A0", "avail_assumed_A0", "obs_time_max_B",
           "avail_assumed_B", "obs_time_max_P", "avail_assumed_P"]
PROVENANCE_ARMS = ("A0", "B", "P")  # the arms that consume METAR as an input (2.3); C is a frozen table


def add_provenance(df: pd.DataFrame) -> pd.DataFrame:
    """``avail_assumed_<arm> = obs_time_max_<arm> + LAT_METAR`` per case and arm, checked against the case
    availability (init + 07:40 in both hazards)."""
    avail = pd.DatetimeIndex(pd.to_datetime(df["init_time"], utc=True)) + pd.Timedelta(hours=cu.WIND_AVAIL_H)
    for arm in PROVENANCE_ARMS:
        c = f"obs_time_max_{arm}"
        df[c] = pd.to_datetime(df[c], utc=True) if c in df else pd.NaT
        df[f"avail_assumed_{arm}"] = df[c] + cu.LAT_METAR
        _check_avail(df[c], avail, f"provenance {arm}")
    return df


def predict(order, frozen: dict, override: dict | None = None, log=print, win: Window = TEST, reader=None) -> pd.DataFrame:
    """Entry point ``predictor``: every arm on the test cases of both hazards (keys + probabilities)."""
    reader = reader or TestReader(order, override)
    parts = [predict_wind(frozen, reader, log, win), predict_fog(frozen, reader, log, win)]
    df = add_provenance(pd.concat(parts, ignore_index=True))
    for c in COLUMNS:
        if c not in df:
            df[c] = np.nan
    return df[COLUMNS]


def labels(order, keys: pd.DataFrame, frozen: dict, reader=None) -> pd.DataFrame:
    """Entry point ``labeler``: the observed event of each sealed key (wind: E4 event or the named secondary of
    ``awr.crosswind_spain`` in (valid - 3 h, valid], >= 4 reports; fog: the night's V800 / V1500 with the 80 %
    completeness rule of ``awr.fog.night_table``)."""
    reader = reader or TestReader(order)
    out = []
    for (hz, icao), k in keys.groupby(["hazard", "icao"]):
        metar = reader.metar(icao)
        if hz == "wind":
            eff = cs.effective_event(icao, data_path(frozen["e4_file"]))
            inv = {"main": eff.event_id} | {v: e for e, v in WIND_ALIAS.items()}
            for ev, kk in k.groupby("event"):
                lab = cs.observed_labels(metar, cs.event_spec(icao, inv[ev]), pd.DatetimeIndex(kk["valid_time"]))
                out.append(kk[cu_keys()].assign(o=lab["label"].to_numpy(float)))
        else:
            rep = fr_.fog_parse(icao)(metar[["valid", "metar"]])
            nights = pd.DatetimeIndex(k["valid_time"]).tz_convert("UTC").tz_localize(None).normalize()
            nt = fog.night_table(rep, icao, nights.min(), nights.max())
            for ev, kk in k.groupby("event"):
                idx = pd.DatetimeIndex(kk["valid_time"]).tz_convert("UTC").tz_localize(None).normalize()
                t = nt.reindex(idx)
                o = np.where(t["ok"].fillna(False).to_numpy(bool), t[FOG_EVENTS[ev]].to_numpy(float), np.nan)
                out.append(kk[cu_keys()].assign(o=o))
    return pd.concat(out, ignore_index=True)


def cu_keys() -> list[str]:
    return ["hazard", "icao", "event", "case_id"]


# =========================================================================== amendment E-1
_Q = re.compile(r"(?:^|/)(?P<root>ens|ens_fog)/gefs/(?P<icao>[A-Z]{4})/(?P<month>\d{4}-\d{2})\.parquet$")


def quarantine_files(qdir: Path = QUARANTINE_DIR) -> list[tuple[str | None, Path]]:
    """``(custodied relative path or None, Kaggle copy)`` for every parquet of the quarantine folder."""
    out = []
    for p in sorted(Path(qdir).rglob("*.parquet")):
        m = _Q.search(p.relative_to(qdir).as_posix())
        out.append((f"{m['root']}/gefs/{m['icao']}/{m['month']}.parquet" if m else None, p))
    return out


def compare_copies(a: pd.DataFrame, b: pd.DataFrame) -> dict:
    """Column equality, row counts and the maximum absolute difference per numeric variable of two copies
    (rows aligned on init_time, lead_h, member when present).  A NaN on one side only counts as +inf."""
    rec = {"same_columns": list(a.columns) == list(b.columns), "rows_mac": len(a), "rows_kaggle": len(b),
           "columns_only_mac": sorted(set(a.columns) - set(b.columns)),
           "columns_only_kaggle": sorted(set(b.columns) - set(a.columns)), "max_abs_diff": {}}
    keys = [k for k in ENS_KEYS if k in a.columns and k in b.columns]
    if keys:
        a, b = a.sort_values(keys, ignore_index=True), b.sort_values(keys, ignore_index=True)
    rec["same_keys"] = len(a) == len(b) and all(a[k].equals(b[k]) for k in keys)
    for c in sorted(set(a.columns) & set(b.columns)):
        if c in keys or not (pd.api.types.is_numeric_dtype(a[c]) and pd.api.types.is_numeric_dtype(b[c])):
            continue
        if len(a) != len(b):
            rec["max_abs_diff"][c] = float("inf")
            continue
        x, y = a[c].to_numpy(float), b[c].to_numpy(float)
        nan_x, nan_y = np.isnan(x), np.isnan(y)
        diff = np.abs(np.where(nan_x | nan_y, 0.0, x - y))
        rec["max_abs_diff"][c] = float("inf") if (nan_x != nan_y).any() else float(diff.max(initial=0.0))
    return rec


def quarantine_check(order, frozen: dict, qdir: Path = QUARANTINE_DIR, mac_copy=None) -> dict:
    """Entry point ``quarantine_check`` (E-1).  Returns ``{"table": DataFrame, "sensitivity_required": bool,
    "override": {rel: path}}``; ``override`` substitutes every Kaggle copy that differs in a used variable.
    ``mac_copy(rel)`` gives the custodied copy (default: the custody, with the opening order) or None."""
    if mac_copy is None:
        reader = TestReader(order)

        def mac_copy(rel):
            return pd.read_parquet(io.BytesIO(reader.custody_bytes(rel))) if rel in reader.entries else None

    used = set(frozen["e1"]["used_variables"])
    rows, override = [], {}
    for rel, path in quarantine_files(qdir):
        row = {"kaggle_copy": path.relative_to(qdir).as_posix(), "custodied": rel,
               "kaggle_sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
        mac = mac_copy(rel) if rel is not None else None
        if mac is None:
            rows.append({**row, "status": "unmatched"})
            continue
        kag = pd.read_parquet(path)
        rec = compare_copies(mac, kag)
        worst = max([v for k, v in rec["max_abs_diff"].items() if k in used] or [0.0])
        differs = (not rec["same_columns"]) or (not rec["same_keys"]) or worst > E1_TOL
        if differs:
            override[rel] = path
        rows.append({**row, "status": "differs" if differs else "equal", "same_columns": rec["same_columns"],
                     "same_keys": rec["same_keys"], "rows_mac": rec["rows_mac"], "rows_kaggle": rec["rows_kaggle"],
                     "max_abs_diff_used": worst, "max_abs_diff": json.dumps(rec["max_abs_diff"], sort_keys=True)})
    table = pd.DataFrame(rows)
    return {"table": table, "sensitivity_required": bool(override), "override": override,
            "n_files": len(rows), "n_unmatched": int((table.get("status") == "unmatched").sum()) if len(rows) else 0}

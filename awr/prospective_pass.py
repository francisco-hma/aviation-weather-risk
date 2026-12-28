"""Phase 7, block M6: the DAILY PASS of the prospective capture of the surface (plan v4, sections 9.1 and 9.2).

One pass = the 00 UTC run of day D, available about 07:40 UTC (``awr.custody.WIND_AVAIL_H``).  For wind and fog it

1. checks the freeze (SHA-256 of ``frozen_choices.json``, of the frozen code and of every model and reference file);
2. downloads the new IFS ENS and GEFS members of the airports from dynamical.org (public archive) into the LIVE
   store ``$AWR_DATA_DIR/phase7/prospective`` and refreshes the METAR the arms take as an input;
3. runs the FROZEN predictor (``awr.m4_entry``: A0, B, C and, as optional arms, P and the fog A1) on that day;
4. writes one manifest per risk (``awr.prospective``), stamps its SHA-256 (RFC 3161), commits and pushes it to the
   receipts repository (one commit per manifest) and asks the server for the receipt (``awr.receipts``);
5. keeps the registry of lost passes: a pass that cannot be made is written down with its cause, **never rebuilt
   afterwards** (a run only ever builds the pass of its own UTC day).

What is NOT done here, on purpose: no ``--final``, no evaluator, no label, nothing from the closed custody.  The
90-day wind correction of A0 needs the last days of members and METAR; they are read from the live store
(downloaded from the public sources), never from ``phase7/custody``.

Credentials: the GitHub token is taken from the environment variable named in the receipts configuration, which
the launcher fills in memory with ``gh auth token``; nothing here reads, prints or writes it.
"""
from __future__ import annotations

import fcntl
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from awr import custody as cu
from awr import frozen_refs as fr_
from awr import prospective as pr
from awr import prospective_sites as ps
from awr import receipts as rc
from awr.config import DATA_DIR
from awr.nowcast.gentime import timestamp_time as token_time
from awr.prospective_common import (
    FOG_WINDOW_END,
    REPO,
    ProspectiveError,
    canonical,
    day0_of,
    iso,
    read_json,
    sha256_bytes,
    sha256_file,
    utc,
    window_last_pass,
    write_json,
)

LIVE_DIR = DATA_DIR / "phase7" / "prospective"
WORKDIR = LIVE_DIR / "receipts_repo"
SURFACE_RISKS = ("wind", "fog")
MODELS = ("ifs", "gefs")
EXPECTED_MEMBERS = {"ifs": 51, "gefs": 31}
EXPECTED_LEADS = 27  # 0..78 h every 3 h, as in the archive extraction
WARMUP_DAYS = 100  # members of D-100..D-1: the 90-day factor uses pairs with valid time in [D-90, D)
METAR_BACKFILL_DAYS = 110
METAR_OVERLAP_DAYS = 3
POLL_S = 600
GIVE_UP_AFTER_H = 20  # a pass whose source is not there 20 h after 00 UTC is lost (the fog night starts at 24 h)
MIN_FREE_GB = 2.0  # plan 12.1: never less than 2 GB free
LEAD_CODE_FILES = (
    "awr/prospective_pass.py", "awr/prospective_sites.py", "awr/prospective.py", "awr/prospective_common.py", "awr/receipts.py",
    "scripts/phase7_prospective_pass.py", "scripts/fetch_spain_airports.py",
)
# What the frozen surface set does NOT cover (it is written in every manifest, not hidden).
NOT_SEALED = {
    site: "no frozen B and no reference tables (C, P) for the window cut: the freeze fixed them for the ten new airports only"
    for site in ("LEMD", "LEMG")
}
SECONDARY_NOT_SEALED = (
    "the secondary wind events (common_15_10 and the AIP events other than the effective one) have no B: "
    "the manifest needs A0, B and C in every case, so they are not sealed"
)


class FrozenError(ProspectiveError):
    """What the freeze fixed does not hold on this machine (a hash differs)."""


class SourceNotReady(ProspectiveError):
    """The public archive does not hold the complete run yet."""


# =========================================================================== the fetch script (sites, variables)
_FSA = None


def fetch_script():
    """``scripts/fetch_spain_airports.py`` loaded as a module: the SAME sites, variables and writers that built the
    development and closed-test members, so the live members come from the same grid points."""
    global _FSA
    if _FSA is None:
        spec = importlib.util.spec_from_file_location("awr_fetch_spain_airports", REPO / "scripts" / "fetch_spain_airports.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules["awr_fetch_spain_airports"] = mod
        spec.loader.exec_module(mod)
        _FSA = mod
    return _FSA


def live_sites(frozen: dict, with_extra: bool = True) -> dict[str, tuple[float, float]]:
    """Airports of the frozen population (wind and fog) with their reference points, plus LEMD and LEMG."""
    pop = frozen["population"]
    icaos = list(dict.fromkeys([*pop["wind"]["airports"], *pop["fog"]["airports"]]))
    sites = fetch_script().NEW_SITES
    out = {i: sites[i] for i in icaos}
    return {**out, **ps.site_coords()} if with_extra else out


# =========================================================================== the freeze
def load_frozen(expected_sha256: str, path: Path | str = cu.FROZEN_PATH) -> dict:
    """``frozen_choices.json`` after checking its SHA-256 against the one written with the window, the frozen code
    against ``code_sha256`` and every model, artefact and reference table against ``files``."""
    from awr import m4_entry as m4

    path = Path(path)
    data = path.read_bytes()
    if sha256_bytes(data) != expected_sha256:
        raise FrozenError(f"{path.name}: its SHA-256 is not the one of the freeze ({expected_sha256[:8]}...)")
    frozen = json.loads(data)
    bad = [k for k, v in frozen["code_sha256"].items() if sha256_file(REPO / k) != v]
    if bad:
        raise FrozenError(f"frozen code changed since the freeze: {bad}")
    keys = []
    for risk in SURFACE_RISKS:
        for v in frozen["models"][risk].values():
            keys += v if isinstance(v, list) else [v]
        for icao, ref in frozen["references"][risk].items():
            keys += list(ref["files"].values())
    keys += [frozen["e3_file"], frozen["e4_file"]]
    for k in dict.fromkeys(keys):
        try:
            m4.checked_bytes(frozen, k)
        except (m4.EntryError, FileNotFoundError, KeyError) as e:
            raise FrozenError(f"{k}: does not match the freeze ({type(e).__name__})") from e
    for risk, name in (("wind", "wind_A0"), ("fog", "fog_L1_S2024")):
        art = json.loads(m4.checked_bytes(frozen, frozen["models"][risk]["A0"]))
        if art["inference_sha256"] != pr.inference_hash(art) or art["inference_sha256"] != frozen["inference_sha256"]["A0"][name]:
            raise FrozenError(f"{name}: its inference hash does not match the freeze")
    return frozen


def _sha_of(obj) -> str:
    return sha256_bytes(canonical(obj))


def arm_refs(frozen: dict, risk: str, extra: dict | None = None) -> list[pr.ArmRef]:
    """The inference hash of every arm the manifest seals.  A0 and A1 carry the hash the freeze wrote; B (a mean of
    final models, with the airport option), C and P (frozen tables) are one SHA-256 over what makes them up."""
    inf = frozen["inference_sha256"]
    ref = frozen["references"][risk]
    members = {k: inf["B"][k] for k in frozen["models"][risk]["B"]}
    b = _sha_of({"arm": "B", "risk": risk, "members": members, "site_options": frozen["site_options"][risk],
                 "site_l_fits": frozen["site_l_fits"][risk], "rule": "mean of the final models, option G or L"})
    pick = (lambda t: {k: v for k, v in t.items() if k.startswith("C")}) if risk == "fog" else (lambda t: {"C": t["C"]})
    cp = (lambda t: {k: v for k, v in t.items() if k.startswith("P")}) if risk == "fog" else (lambda t: {"P": t["P"]})
    c = _sha_of({"arm": "C", "risk": risk, "cut": next(iter(ref.values()))["cut"],
                 "tables": {i: pick(r["table_sha256"]) for i, r in sorted(ref.items())}})
    p = _sha_of({"arm": "P", "risk": risk, "cut": next(iter(ref.values()))["cut"],
                 "tables": {i: cp(r["table_sha256"]) for i, r in sorted(ref.items())}})
    a0 = inf["A0"]["wind_A0" if risk == "wind" else "fog_L1_S2024"]
    if extra is not None:  # LEMD and LEMG have their own B (wind) and C tables: one hash over both groups, per-site ones in coverage
        own = ps.arm_hashes(extra)[risk]
        if risk == "wind":  # fog: the SAME frozen B (N7) serves LEMD and LEMG, its hash stays the freeze's
            b = _sha_of({"arm": "B", "new_airports": b, "lemd_lemg": own["B"]})
        c = _sha_of({"arm": "C", "new_airports": c, "lemd_lemg": own["C"]})
    out = [pr.ArmRef("A0", a0), pr.ArmRef("B", b), pr.ArmRef("C", c, "reference"), pr.ArmRef("P", p, "reference")]
    if risk == "fog":
        out.append(pr.ArmRef("A1", inf["A1"]["fog"]))
    return out


# =========================================================================== live store: members and METAR
def _merge_months(root: Path, frame: pd.DataFrame, key=("init_time", "lead_h", "member")) -> None:
    """Merge ``frame`` into ``root/{YYYY-MM}.parquet`` by the month of the initialisation (a re-fetch of a day replaces it)."""
    if frame.empty:
        return
    root.mkdir(parents=True, exist_ok=True)
    month = frame["init_time"].dt.strftime("%Y-%m")
    for label, sub in frame.groupby(month):
        path = root / f"{label}.parquet"
        if path.is_file():
            sub = pd.concat([pd.read_parquet(path), sub], ignore_index=True).drop_duplicates(list(key), keep="last")
        sub = sub.sort_values(list(key), ignore_index=True)
        tmp = path.with_suffix(".tmp")
        sub.to_parquet(tmp, compression="zstd", index=False)
        tmp.replace(path)


def extract(model: str, first, last, sites: dict, *, with_fog: bool, workers: int = 8) -> pd.DataFrame:
    fsa = fetch_script()
    variables = fsa._all_vars(model) if with_fog else list(fsa.dyn.MODELS[model].variables.values())
    return fsa.dfog.extract_fog_points(model, variables, sites, pd.Timestamp(first).date(), pd.Timestamp(last).date(),
                                       workers=workers)


def write_live(store: Path, model: str, df: pd.DataFrame, *, with_fog: bool) -> None:
    fsa = fetch_script()
    for site, sub in df.groupby("site"):
        sub = sub.reset_index(drop=True)
        _merge_months(store / "ens" / model / site, fsa._wind_frame(sub, model))
        if with_fog:
            fv = list(fsa.FOG_VARS[model])
            _merge_months(store / "ens_fog" / model / site,
                          sub[[*fsa.dfog.KEY_COLS, *fv]].dropna(subset=fv, how="all").reset_index(drop=True))


def check_complete(df: pd.DataFrame, model: str, sites: dict, day) -> None:
    """The run of ``day`` is complete: every airport, every member, every lead (else :class:`SourceNotReady`)."""
    d = utc(day).normalize()
    if df.empty:
        raise SourceNotReady(f"{model}: the archive has no data for the run of {d.date()} yet")
    day_rows = df[pd.DatetimeIndex(df["init_time"]).tz_convert("UTC").normalize() == d]
    for site in sites:
        n = int((day_rows["site"] == site).sum())
        want = EXPECTED_MEMBERS[model] * EXPECTED_LEADS
        if n != want:
            raise SourceNotReady(f"{model} {site}: {n} rows of {want} for the run of {d.date()}")


def fetch_day(store: Path, day, sites: dict, *, workers: int = 8, extractor=extract) -> dict[str, str]:
    """The members of the run of ``day`` (wind and fog variables) into the live store, plus a snapshot of exactly
    what was downloaded (``snap/{YYYYMMDD}``) whose SHA-256 goes into the manifest.  Returns ``{name: sha256}``."""
    d = utc(day).normalize()
    snap = store / "snap" / d.strftime("%Y%m%d")
    snap.mkdir(parents=True, exist_ok=True)
    hashes = {}
    for model in MODELS:
        df = extractor(model, d, d, sites, with_fog=True, workers=workers)
        check_complete(df, model, sites, d)
        write_live(store, model, df, with_fog=True)
        path = snap / f"members_{model}.parquet"
        df.sort_values(["site", "init_time", "lead_h", "member"], ignore_index=True).to_parquet(path, compression="zstd", index=False)
        hashes[f"snap/members_{model}"] = sha256_file(path)
    return hashes


def missing_warmup(store: Path, day, sites: dict) -> dict[str, list[pd.Timestamp]]:
    """Per airport, the inits of D-100..D-1 that the live store does not hold for some model."""
    d = utc(day).normalize()
    want = pd.date_range(d - pd.Timedelta(days=WARMUP_DAYS), d - pd.Timedelta(days=1), freq="D")
    out: dict[str, list[pd.Timestamp]] = {}
    for site in sites:
        missing: set[pd.Timestamp] = set()
        for model in MODELS:
            have: set[pd.Timestamp] = set()
            for p in (store / "ens" / model / site).glob("*.parquet"):
                have |= set(pd.DatetimeIndex(pd.read_parquet(p, columns=["init_time"])["init_time"].unique()).tz_convert("UTC"))
            missing |= {t for t in want if t not in have}
        if missing:
            out[site] = sorted(missing)
    return out


def seed_open_members(store: Path, day, sites, *, source: Path = DATA_DIR, log=print) -> int:
    """LEMD and LEMG are not in the closed custody: their members of D-100..D-1 already extracted with the same code
    (``$AWR_DATA_DIR/ens``) are copied into the live store instead of downloading them again.  Returns rows copied."""
    d = utc(day).normalize()
    first = d - pd.Timedelta(days=WARMUP_DAYS)
    n = 0
    for site in sites:
        for model in MODELS:
            for p in sorted((Path(source) / "ens" / model / site).glob("*.parquet")):
                if p.stem < first.strftime("%Y-%m"):
                    continue
                df = pd.read_parquet(p)
                df = df[(df["init_time"] >= first) & (df["init_time"] < d)]
                _merge_months(store / "ens" / model / site, df)
                n += len(df)
    log(f"seeded {n} member rows of {list(sites)} from the open extraction")
    return n


def ensure_warmup(store: Path, day, sites: dict, *, workers: int = 8, extractor=extract, log=print) -> int:
    """Download the members of the 100 days before ``day`` that the store lacks, per airport (wind variables only: it is
    the 90-day factor's input; nothing is sealed from them).  Returns the largest number of days fetched."""
    miss = missing_warmup(store, day, sites)
    own = [s for s in ps.SITES_LIVE if s in miss]
    if own:
        seed_open_members(store, day, own, log=log)
        miss = missing_warmup(store, day, sites)
    if not miss:
        return 0
    fsa = fetch_script()
    by_range: dict[tuple, dict] = {}
    for site, days in miss.items():
        by_range.setdefault((days[0], days[-1]), {})[site] = sites[site]
    for (first, last), ss in by_range.items():
        log(f"warm-up: {len(ss)} airports, members missing {first.date()}..{last.date()}")
        for label, a, b in fsa.dyn.month_windows(first.date(), last.date()):
            for model in MODELS:
                df = extractor(model, a, b, ss, with_fog=False, workers=workers)
                write_live(store, model, df, with_fog=False)
                log(f"warm-up {model} {label}: {df['init_time'].nunique() if len(df) else 0} inits")
    return max(len(v) for v in miss.values())


def update_metar(store: Path, icaos, day, *, fetch=None, sleep=time.sleep, log=print) -> dict[str, str]:
    """Refresh ``metar/{ICAO}.parquet`` of the live store from IEM, from 3 days before its last report to ``day``
    (110 days when the file does not exist).  Returns ``{metar/ICAO: sha256}``."""
    ms = fetch_script().metar_src
    fetch = fetch or ms.fetch
    d = utc(day).normalize()
    out = {}
    for icao in icaos:
        path = store / "metar" / f"{icao}.parquet"
        old = pd.read_parquet(path) if path.is_file() else None
        d0 = (old["valid"].max() - pd.Timedelta(days=METAR_OVERLAP_DAYS)).date() if old is not None else (d - pd.Timedelta(days=METAR_BACKFILL_DAYS)).date()
        new = ms.parse_csv(fetch(icao, d0, d.date()))
        merged = pd.concat([x for x in (old, new) if x is not None and not x.empty], ignore_index=True)
        merged["valid"] = pd.to_datetime(merged["valid"], utc=True)
        merged = merged.drop_duplicates(["valid", "metar"]).sort_values("valid", ignore_index=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        merged.to_parquet(tmp, compression="zstd", index=False)
        tmp.replace(path)
        out[f"metar/{icao}"] = sha256_file(path)
        log(f"metar {icao}: {len(merged)} reports up to {merged['valid'].max()}")
        sleep(1.0)
    return out


class LiveReader:
    """The reader of the live store with the interface ``awr.m4_entry`` expects of a reader (``ens``, ``months``,
    ``metar``, ``asof``): the ``RehearsalReader`` of M4 over the live files instead of the development files, and with
    the same as-of rule (``valid + LAT_METAR <= t_cut``).  It never opens the closed custody."""

    def __init__(self, root: Path = LIVE_DIR, lat: pd.Timedelta = cu.LAT_METAR):
        self.root = Path(root)
        self.lat = lat
        self.asof = self
        self.used: set[str] = set()
        self._asof: dict[str, fr_.FrameReader] = {}

    @property
    def files(self) -> dict:
        return {p.relative_to(self.root).as_posix(): {} for r in ("ens", "ens_fog") for p in (self.root / r).rglob("*.parquet")}

    def _series(self, icao: str) -> fr_.FrameReader:
        if icao not in self._asof:
            path = self.root / "metar" / f"{icao}.parquet"
            self.used.add(f"metar/{icao}.parquet")
            self._asof[icao] = fr_.FrameReader(pd.read_parquet(path), self.lat)
        return self._asof[icao]

    def metar(self, icao: str, t_cut=None, columns=None) -> pd.DataFrame:
        fr = self._series(icao)
        df = fr.reports if t_cut is None else fr.metar(icao, t_cut)
        return df[list(columns)].copy() if columns is not None else df.copy()

    def ens(self, model: str, icao: str, month: str, root: str = "ens") -> pd.DataFrame:
        rel = f"{root}/{model}/{icao}/{month}.parquet"
        self.used.add(rel)
        return pd.read_parquet(self.root / rel)

    def months(self, model: str, icao: str, root: str, months) -> list[str]:
        return [m for m in months if (self.root / root / model / icao / f"{m}.parquet").is_file()]

    def used_sha256(self) -> str:
        """One SHA-256 over every live file the predictor opened (path and content hash, sorted)."""
        lines = [f"{rel}:{sha256_file(self.root / rel)}" for rel in sorted(self.used)]
        return sha256_bytes("\n".join(lines).encode())


# =========================================================================== prediction and manifests
def live_window(day):
    """The window of one pass: init day ``D``; the end is far enough for the 72 h leads and the fog night N1."""
    from awr import m4_entry as m4

    d = utc(day).normalize()
    return m4.Window(d, d + pd.Timedelta(days=5), test=False)


def predict_day(frozen: dict, reader: LiveReader, day, log=print) -> pd.DataFrame:
    """The frozen predictor (``awr.m4_entry.predict``) on the run of ``day``; keys and probabilities, no label."""
    from awr import m4_entry as m4

    win = live_window(day)
    pred = m4.predict(None, frozen, log=log, win=win, reader=reader)
    extra = frozen.get("_extra")
    if extra is not None:  # LEMD and LEMG: what phases 1-3 delivered, pinned by hash (awr.prospective_sites)
        parts = [pred, ps.predict_wind(extra, reader, day, win, log), ps.predict_fog(frozen, extra, reader, day, win, log)]
        pred = pd.concat([x for x in parts if len(x)], ignore_index=True)
    return pred


def _opt(p) -> float | None:
    return None if p is None or not np.isfinite(float(p)) else float(p)


def cases_from_prediction(pred: pd.DataFrame, risk: str) -> tuple[list[dict], list[dict]]:
    """``(cases, dropped)`` of one risk: wind = the effective event (``main``, the only one with B); fog = V800 of
    night N1.  A case without a finite A0, B or C is not sealed and is listed in ``dropped`` with the reason."""
    events = ("main", *ps.WIND_EVENTS) if risk == "wind" else ("V800",)
    sel = pred[(pred["hazard"] == risk) & pred["event"].isin(events)]
    cases, dropped = [], []
    for r in sel.itertuples(index=False):
        p = {a: _opt(getattr(r, f"p_{a}")) for a in ("A0", "B", "C", "P") + (("A1",) if risk == "fog" else ())}
        lead = None if risk == "fog" else int(r.lead_h)
        lacking = [a for a in ("A0", "B", "C") if p[a] is None]
        if lacking and r.event == "E3":  # E3 exists only inside the AIP scoring window (LEMD 07-23 h local): not a case
            continue
        if lacking:
            dropped.append({"site": r.icao, "lead_h": lead, "event": r.event, "reason": f"no finite probability of {lacking}"})
            continue
        c = {"site": r.icao, "level": None, "lead_h": lead, "valid_time": r.valid_time, "event": r.event,
             "p": {a: v for a, v in p.items() if v is not None}}
        if risk == "fog":
            c["night"] = 1
        cases.append(c)
    return cases, dropped


def build_pass_manifest(pred, frozen, risk, day, windows, *, code, inputs, generated_at=None) -> dict:
    d0 = day0_of(risk, windows)
    rehearsal = utc(day).normalize() < d0
    cases, dropped = cases_from_prediction(pred, risk)
    extra = frozen.get("_extra")
    man = pr.build_manifest(risk, day, cases, arm_refs(frozen, risk, extra), code, inputs, generated_at=generated_at,
                            day0=None if rehearsal else d0)
    man["coverage"] = {
        "sealed_sites": sorted({c["site"] for c in cases}),
        "not_sealed_sites": {**({} if extra is not None else NOT_SEALED),
                             **({"LEZL": "descriptive in fog (a training airport of phase 3)"} if risk == "fog" else {})},
        "arm_hashes_by_group": {"new_airports": {a.name: a.inference_sha256 for a in arm_refs(frozen, risk)},
                                "LEMD_LEMG": None if extra is None else {
                                    **({"A0": frozen["inference_sha256"]["A0"]["fog_L1_S2024"],
                                        "B": {a.name: a.inference_sha256 for a in arm_refs(frozen, risk)}["B"]}
                                       if risk == "fog" else {}), **ps.arm_hashes(extra)[risk]}},
        "extra_freeze_sha256": None if extra is None else extra["sha256"],
        "dropped_cases": dropped,
        "frozen_choices_sha256": frozen["_sha256"],
        "references_cut": "2025-01-01 (the freeze's own tables; none was rebuilt for the window)",
    }
    if risk == "wind":
        man["coverage"]["note"] = SECONDARY_NOT_SEALED + ("; LEMD and LEMG: events E3 and E2_20 (A0 phase 1, B phase-2 "
                                                            "delivered models, C at the cut)" if extra is not None else "")
    elif extra is not None:
        man["coverage"]["lvp_lemd_lemg"] = "not sealed: A0 (L1 layer) and C exist but there is no B of LVP; V800 is sealed"
    if rehearsal:
        man["rehearsal"] = True  # before day 0: kept apart, never counted
    return man


def code_hashes(frozen: dict) -> dict[str, str]:
    out = dict(frozen["code_sha256"])
    out.update({f: sha256_file(REPO / f) for f in LEAD_CODE_FILES})
    return out


# =========================================================================== registry, git, time stamps
def active_risks(day, windows) -> list[str]:
    """Risks whose window contains ``day``: wind 322 passes from day 0, fog until 2028-03-31; before day 0 both (rehearsal)."""
    d = utc(day).normalize()
    out = []
    for risk in SURFACE_RISKS:
        if risk not in windows:
            continue
        end = FOG_WINDOW_END if risk == "fog" else window_last_pass(day0_of(risk, windows))
        if d <= end:
            out.append(risk)
    return out


def expected_end(risk: str, day0) -> pd.Timestamp:
    return FOG_WINDOW_END if risk == "fog" else window_last_pass(day0)


def reconcile_missed(repo: Path, windows: dict, today, *, recorded_at=None) -> list[tuple[str, str]]:
    """Every expected pass up to yesterday with neither a manifest nor an entry in the registry is written down as lost
    (the Mac did not run).  It is a record, never a rebuild.  Returns ``[(risk, date)]``."""
    out = []
    yesterday = utc(today).normalize() - pd.Timedelta(days=1)
    for risk in SURFACE_RISKS:
        if risk not in windows:
            continue
        d0 = day0_of(risk, windows)
        until = min(yesterday, expected_end(risk, d0))
        if until < d0:
            continue
        for ds in pr.unaccounted_passes(repo, risk, d0, until):
            pr.register_missed(repo, risk, ds, "machine_off",
                               "no run of the pass was recorded for this day: the pass is lost and is not rebuilt",
                               recorded_at)
            out.append((risk, ds))
    return out


def git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return rc.git(repo, *args, check=check)


def ensure_workcopy(cfg: rc.ReceiptsConfig, workdir: Path = WORKDIR, identity: tuple[str, str] | None = None) -> Path:
    """The working copy of the receipts repository (cloned on first use).  Authentication is the ``gh`` credential
    helper, set in this copy only; no token is written anywhere."""
    workdir = Path(cfg.local_path).expanduser() if cfg.local_path else Path(workdir)
    if not (workdir / ".git").is_dir():
        workdir.parent.mkdir(parents=True, exist_ok=True)
        url = f"https://github.com/{cfg.owner}/{cfg.repo}.git"
        res = subprocess.run(["git", "-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential", "clone", "-q",
                              url, str(workdir)], capture_output=True, text=True, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
        if res.returncode != 0:
            raise ProspectiveError(f"git clone failed: {res.stderr.strip()[:300]}")
        git(workdir, "config", "credential.helper", "!gh auth git-credential")
        if identity:
            git(workdir, "config", "user.name", identity[0])
            git(workdir, "config", "user.email", identity[1])
    head = git(workdir, "symbolic-ref", "-q", "HEAD", check=False).stdout.strip()
    if head != f"refs/heads/{cfg.branch}":
        git(workdir, "symbolic-ref", "HEAD", f"refs/heads/{cfg.branch}")
    remote = git(workdir, "ls-remote", "--heads", cfg.remote, cfg.branch, check=False)
    if remote.returncode == 0 and remote.stdout.strip():
        if git(workdir, "fetch", "-q", cfg.remote, cfg.branch, check=False).returncode == 0:  # offline: work locally
            if git(workdir, "rev-parse", "-q", "--verify", "HEAD", check=False).returncode != 0:
                git(workdir, "reset", "-q", "--hard", f"{cfg.remote}/{cfg.branch}")
            else:
                git(workdir, "merge", "-q", "--ff-only", f"{cfg.remote}/{cfg.branch}", check=False)
    return workdir


def manifest_paths(risk: str, day, rehearsal: bool) -> tuple[str, str]:
    """(manifest, stamp) relative paths; a rehearsal (before day 0) lives under ``rehearsal/`` and is never counted."""
    rel = pr.manifest_relpath(risk, day)
    tsr = rc.stamp_path(rel)
    return (f"rehearsal/{rel}", f"rehearsal/{tsr}") if rehearsal else (rel, tsr)


def write_manifest_at(repo: Path, man: dict, rel: str) -> str:
    """Write the manifest at ``rel`` (a sealed manifest is never changed); returns its SHA-256."""
    path = Path(repo) / rel
    data = json.dumps(man, indent=1, sort_keys=True, allow_nan=False).encode() + b"\n"
    if path.exists():
        if path.read_bytes() != data:
            raise ProspectiveError(f"{rel} already exists with other content: a sealed manifest is never changed")
        return sha256_bytes(data)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return sha256_bytes(data)


def stamp_at(repo: Path, manifest_rel: str, tsr_rel: str, cfg: rc.ReceiptsConfig, http_post=None) -> str | None:
    """RFC 3161 stamp of the manifest's SHA-256 into ``tsr_rel``; only the digest leaves the machine.  None if the
    authority did not answer or did not grant the stamp: nothing is written then, so the stamp is retried by
    :func:`stamp_pending` and never blocks the push."""
    if not cfg.tsa_url:
        return None
    digest = sha256_file(Path(repo) / manifest_rel)
    try:
        resp = rc.request_timestamp(digest, cfg.tsa_url, http_post)
    except Exception:
        return None
    if not is_granted(resp, digest):  # verified apart (``verify_stamp_at``): a chain problem must not lose a granted stamp
        return None
    path = Path(repo) / tsr_rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(resp)
    return tsr_rel


def stamp_response_time(repo: Path, manifest_rel: str, resp: bytes) -> pd.Timestamp | None:
    """The stamped time of a response, or None if it is a rejection or does not verify against the manifest and the
    authority's chain kept in ``tsa/`` (without that chain only a readable token is asked for)."""
    repo = Path(repo)
    ca, crt = repo / "tsa" / "cacert.pem", repo / "tsa" / "tsa.crt"
    if ca.is_file() and not rc.verify_timestamp(
        resp, sha256_file(repo / manifest_rel), ca, crt if crt.is_file() else None
    ):
        return None
    try:
        return token_time(resp)
    except ProspectiveError:
        return None


def is_granted(resp: bytes, digest: str) -> bool:
    """Whether a time-stamp response is complete, says «granted» (PKIStatus 0 or 1) and stamps this SHA-256.  It decides
    what is stored and whether a stored answer can be replaced, so it must not depend on a chain, a clock or a program
    that may fail; the signature is verified apart (:func:`verify_stamp_at`)."""

    def split(b: bytes, tag: int) -> tuple[bytes, bytes] | None:
        """(content, rest) of the first DER element, or None if it is not ``tag`` or is cut short."""
        if len(b) < 2 or b[0] != tag:
            return None
        n, at = b[1], 2
        if n & 0x80:
            k = n & 0x7F
            if not 1 <= k <= 4 or len(b) < 2 + k:
                return None
            n, at = int.from_bytes(b[2 : 2 + k], "big"), 2 + k
        return (b[at : at + n], b[at + n :]) if len(b) >= at + n else None

    outer = split(resp, 0x30)
    if outer is None or outer[1]:
        return False
    info = split(outer[0], 0x30)
    status = split(info[0], 0x02) if info else None
    if status is None or status[0] not in (b"\x00", b"\x01"):
        return False
    token = split(info[1], 0x30)  # ContentInfo of the signed token, whose messageImprint is an OCTET STRING of 32 bytes
    return token is not None and not token[1] and b"\x04\x20" + bytes.fromhex(digest) in token[0]


def verify_stamp_at(repo: Path, manifest_rel: str, tsr_rel: str) -> pd.Timestamp | None:
    """The stamped time if the ``.tsr`` verifies against the manifest and the authority's chain kept in ``tsa/``."""
    repo = Path(repo)
    tsr = repo / tsr_rel
    if not (tsr.is_file() and (repo / "tsa" / "cacert.pem").is_file()):
        return None
    return stamp_response_time(repo, manifest_rel, tsr.read_bytes())


def stamp_pending(repo: Path, cfg: rc.ReceiptsConfig, http_post=None) -> list[str]:
    """Stamp every manifest whose ``.tsr`` is missing or holds no granted stamp (a late stamp proves a later time, and
    says so).  A granted stamp is never replaced, even if it does not verify today: a chain that expires or a failing
    ``openssl`` must not cost an earlier proof."""
    done = []
    repo = Path(repo)
    for base in ("", "rehearsal/"):
        for risk in SURFACE_RISKS:
            for p in sorted((repo / base / "manifest" / risk).glob("*.json")):
                rel = p.relative_to(repo).as_posix()
                tsr = base + rc.stamp_path(rel.removeprefix(base))
                if (repo / tsr).is_file() and is_granted((repo / tsr).read_bytes(), sha256_file(p)):
                    continue
                if stamp_at(repo, rel, tsr, cfg, http_post):
                    done.append(tsr)
    return done


@dataclass
class Sealed:
    risk: str
    manifest: str
    manifest_sha256: str
    commit: str
    stamp: str | None = None
    receipt: dict | None = None
    notes: list[str] = field(default_factory=list)


def seal_manifest(repo: Path, cfg: rc.ReceiptsConfig, man: dict, *, rehearsal: bool, http_get=None, http_post=None,
                  sleep=time.sleep, retries: int = 6, wait_s: float = 10.0) -> Sealed:
    """Write, stamp, commit and push one manifest and fetch the server's receipt (kept in ``receipts/{sha}.json``;
    it goes with the next push).  A push that fails leaves nothing behind: the local commit and the file are removed
    so that the pass can be registered as lost."""
    rel, tsr_rel = manifest_paths(man["risk"], man["init_time"], rehearsal)
    msha = write_manifest_at(repo, man, rel)
    stamp = stamp_at(repo, rel, tsr_rel, cfg, http_post)
    paths = [rel] + ([stamp] if stamp else [])
    before = rc.head_sha(repo) if git(repo, "rev-parse", "-q", "--verify", "HEAD", check=False).returncode == 0 else None
    try:
        sha = rc.commit_and_push(repo, paths, f"{'rehearsal ' if rehearsal else ''}{man['risk']} {man['pass_date']}", cfg)
    except ProspectiveError:
        if before:
            git(repo, "reset", "-q", "--hard", before)
        else:
            git(repo, "rm", "-q", "-f", "--cached", "--ignore-unmatch", "--", *paths, check=False)
            for p in paths:
                (Path(repo) / p).unlink(missing_ok=True)
        raise
    out = Sealed(man["risk"], rel, msha, sha, stamp)
    for _ in range(retries):
        entry = rc.fetch_activity_entry(cfg, sha, http_get)
        if entry is not None:
            out.receipt = entry
            rc.store_receipt(repo, entry, rel, cfg)
            break
        sleep(wait_s)
    if out.receipt is None:
        out.notes.append("the server entry was not retrievable yet; the receipt is stored by the next run")
    return out


def store_pending_receipts(repo: Path, cfg: rc.ReceiptsConfig, http_get=None) -> list[str]:
    """Store the server entry of every manifest committed without one (retried by every run)."""
    stored = []
    lookup = rc.activity_lookup(cfg, http_get)
    for base in ("", "rehearsal/"):
        for risk in SURFACE_RISKS:
            for p in sorted((Path(repo) / base / "manifest" / risk).glob("*.json")):
                rel = p.relative_to(repo).as_posix()
                sha = rc.commit_of(repo, rel)
                if sha is None or (Path(repo) / "receipts" / f"{sha}.json").exists():
                    continue
                entry = lookup(sha)
                if entry is not None:
                    stored.append(rc.store_receipt(repo, entry, rel, cfg))
    return stored


def push_housekeeping(repo: Path, cfg: rc.ReceiptsConfig, message: str) -> str | None:
    """Commit and push receipts, late stamps and the lost-pass registry (never a manifest) that are still loose."""
    repo = Path(repo)
    res = git(repo, "status", "--porcelain", "--untracked-files=all", "--", "receipts", "timestamps", "rehearsal/timestamps",
              "missed_passes", "tsa")
    paths = sorted({line[3:].strip() for line in res.stdout.splitlines() if line.strip()})
    if not paths:
        return None
    return rc.commit_and_push(repo, paths, message, cfg)


# =========================================================================== the pass
@contextmanager
def single_run(lock: Path = LIVE_DIR / "pass.lock"):
    lock.parent.mkdir(parents=True, exist_ok=True)
    fh = open(lock, "w")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as e:
        fh.close()
        raise ProspectiveError("another pass is running") from e
    try:
        yield
    finally:
        fcntl.flock(fh, fcntl.LOCK_UN)
        fh.close()


def free_gb(path: Path) -> float:
    p = Path(path)
    while not p.exists():
        p = p.parent
    return shutil.disk_usage(p).free / 1e9


def lost_cause(exc: BaseException) -> str:
    if isinstance(exc, SourceNotReady):
        return "source_unavailable"
    text = f"{type(exc).__name__} {exc}".lower()
    if "429" in text or "quota" in text or "too many" in text:
        return "quota"
    if any(k in text for k in ("connection", "timeout", "resolve", "unreachable", "ssl", "network")):
        return "source_unavailable"
    return "pipeline_error"


@dataclass
class Hooks:
    """The parts of a pass that touch the network or the models; tests replace them."""

    fetch_day: Callable = fetch_day
    ensure_warmup: Callable = ensure_warmup
    update_metar: Callable = update_metar
    predict: Callable = predict_day
    load_extra: Callable = ps.load_extra
    http_get: Callable | None = None
    http_post: Callable | None = None
    sleep: Callable = time.sleep
    now: Callable = lambda: pd.Timestamp.now(tz="UTC")  # noqa: E731
    log: Callable = print


def write_done(store: Path, repo: Path, day, risks: list[str], rehearsal: bool, frozen_sha256: str, extra_sha256: str | None,
               now) -> dict:
    """The witness of "capture finished" for one day: ``done/{YYYYMMDD}/done.json`` (and ``done/latest.json``), with
    per risk the manifest, its SHA-256, the commit, the server receipt time, the stamp and the arm hashes; a lost pass
    appears with its cause.  ``complete`` is true when every active risk is sealed or registered as lost."""
    d = utc(day).normalize()
    out = {}
    for risk in risks:
        rel, tsr = manifest_paths(risk, d, rehearsal)
        path = Path(repo) / rel
        lost = [r for r in read_json(pr.missed_path(repo, risk), []) if r["pass_date"] == d.strftime("%Y%m%d")]
        if path.is_file():
            man = json.loads(path.read_text())
            sha = rc.commit_of(repo, rel)
            rec = read_json(Path(repo) / "receipts" / f"{sha}.json") if sha else None
            out[risk] = {"status": "sealed", "manifest": rel, "manifest_sha256": sha256_file(path), "commit": sha,
                         "receipt_timestamp": None if rec is None else rec["entry"]["timestamp"],
                         "stamp": tsr if (Path(repo) / tsr).is_file() else None, "n_cases": len(man["cases"]),
                         "sites": man["coverage"]["sealed_sites"],
                         "arms": {k: v["inference_sha256"] for k, v in man["arms"].items()},
                         "code_sha256": man["code_sha256"], "input_sha256": man["input_sha256"]}
        elif lost:
            out[risk] = {"status": "lost", "cause": lost[0]["cause"], "detail": lost[0]["detail"]}
        else:
            out[risk] = {"status": "pending"}
    done = {"day": str(d.date()), "rehearsal": rehearsal, "complete": all(v["status"] != "pending" for v in out.values()),
            "frozen_choices_sha256": frozen_sha256, "extra_freeze_sha256": extra_sha256, "risks": out,
            "written_utc": iso(now)}
    write_json(Path(store) / "done" / d.strftime("%Y%m%d") / "done.json", done)
    write_json(Path(store) / "done" / "latest.json", done)
    return done


def run_pass(day, *, cfg: rc.ReceiptsConfig, windows: dict, frozen_sha256: str, workdir: Path = WORKDIR,
             store: Path = LIVE_DIR, hooks: Hooks | None = None, wait: bool = True, workers: int = 8) -> dict:
    """The pass of the run of ``day`` (must be today, UTC).  Returns a summary; a pass that cannot be made is
    registered as lost (cause and detail) and the summary says so.  Never builds a pass of another day."""
    h = hooks or Hooks()
    d = utc(day).normalize()
    now = utc(h.now())
    if d != now.normalize():
        raise ProspectiveError(f"a run builds the pass of its own UTC day only ({now.date()}), not {d.date()}: it is never rebuilt")
    risks = active_risks(d, windows)
    if not risks:
        return {"day": str(d.date()), "status": "outside every window", "sealed": [], "lost": []}
    d0 = day0_of(risks[0], windows)
    rehearsal = d < d0
    repo = ensure_workcopy(cfg, workdir)
    summary: dict = {"day": str(d.date()), "rehearsal": rehearsal, "sealed": [], "lost": [], "notes": []}
    if not rehearsal:
        for risk, ds in reconcile_missed(repo, windows, d, recorded_at=now):
            summary["lost"].append({"risk": risk, "date": ds, "cause": "machine_off"})
    todo = [r for r in risks if not (Path(repo) / manifest_paths(r, d, rehearsal)[0]).exists()]
    if not todo:
        summary["status"] = "already sealed"
    else:
        try:
            if free_gb(store) < MIN_FREE_GB:
                raise ProspectiveError(f"less than {MIN_FREE_GB} GB free")
            frozen = load_frozen(frozen_sha256)
            frozen["_sha256"] = frozen_sha256
            frozen["_extra"] = h.load_extra()
            if frozen["_extra"] is not None and frozen["_extra"]["frozen_choices_sha256"] != frozen_sha256:
                raise FrozenError("the extra freeze names another surface freeze")
            sites = live_sites(frozen, with_extra=frozen["_extra"] is not None)
            h.log(f"frozen set verified; airports {list(sites)}")
            inputs = {"frozen_choices.json": frozen_sha256}
            if frozen["_extra"] is not None:
                inputs["prospective_extra_freeze.json"] = frozen["_extra"]["_file_sha256"]
            give_up = d + pd.Timedelta(hours=GIVE_UP_AFTER_H)
            while True:
                try:
                    inputs.update(h.fetch_day(store, d, sites, workers=workers))
                    break
                except SourceNotReady as e:
                    if not wait or utc(h.now()) >= give_up:
                        raise
                    h.log(f"source not ready ({e}); waiting {POLL_S} s")
                    h.sleep(POLL_S)
            h.ensure_warmup(store, d, sites, workers=workers, log=h.log)
            inputs.update(h.update_metar(store, list(sites), d, sleep=h.sleep, log=h.log))
            reader = LiveReader(store)
            pred = h.predict(frozen, reader, d, log=h.log)
            inputs["live_store_files_read"] = reader.used_sha256()
            code = code_hashes(frozen)
            for risk in todo:
                man = build_pass_manifest(pred, frozen, risk, d, windows, code=code, inputs=inputs, generated_at=now)
                s = seal_manifest(repo, cfg, man, rehearsal=rehearsal, http_get=h.http_get, http_post=h.http_post, sleep=h.sleep)
                summary["sealed"].append({"risk": risk, "manifest": s.manifest, "manifest_sha256": s.manifest_sha256,
                                          "commit": s.commit, "stamp": s.stamp,
                                          "receipt_timestamp": None if s.receipt is None else s.receipt["timestamp"],
                                          "n_cases": len(man["cases"]), "dropped": len(man["coverage"]["dropped_cases"]),
                                          "notes": s.notes})
        except Exception as exc:  # noqa: BLE001 - every failure of a pass is registered, none is swallowed
            cause, detail = lost_cause(exc), f"{type(exc).__name__}: {str(exc)[:240]}"
            sealed = {s["risk"] for s in summary["sealed"]}
            for risk in todo:
                if risk in sealed or rehearsal:
                    continue
                try:
                    pr.register_missed(repo, risk, d, cause, detail, now)
                    summary["lost"].append({"risk": risk, "date": d.strftime("%Y%m%d"), "cause": cause, "detail": detail})
                except ProspectiveError as e2:
                    summary["notes"].append(f"could not register {risk}: {e2}")
            summary["error"] = detail
    try:
        store_pending_receipts(repo, cfg, h.http_get)
        stamp_pending(repo, cfg, h.http_post)
        sha = push_housekeeping(repo, cfg, f"receipts and registry {d.strftime('%Y%m%d')}")
        summary["housekeeping_commit"] = sha
    except Exception as exc:  # noqa: BLE001 - the pass is sealed; loose files are pushed by the next run
        summary["notes"].append(f"housekeeping push pending: {type(exc).__name__}: {str(exc)[:200]}")
    try:
        extra_sha = None
        if Path(ps.EXTRA_FREEZE_PATH).is_file():
            extra_sha = sha256_file(ps.EXTRA_FREEZE_PATH)
        done = write_done(store, repo, d, risks, rehearsal, frozen_sha256, extra_sha, now)
        summary["done"] = {"complete": done["complete"], "path": str(Path(store) / "done" / d.strftime("%Y%m%d") / "done.json")}
    except Exception as exc:  # noqa: BLE001
        summary["notes"].append(f"done.json not written: {type(exc).__name__}: {str(exc)[:200]}")
    summary.setdefault("status", "error" if "error" in summary else "sealed")
    return summary


def verify_pass(repo: Path, cfg: rc.ReceiptsConfig, risk: str, day, *, rehearsal: bool, http_get=None) -> dict:
    """End-to-end check of one sealed manifest: the commit that added it, the stored entry, the server's entry
    requested again, and the RFC 3161 stamp against the authority's chain."""
    rel, tsr = manifest_paths(risk, day, rehearsal)
    lookup = rc.activity_lookup(cfg, http_get)
    r = rc.verify_receipt(repo, rel, lookup)
    out = {"risk": risk, "manifest": rel, "ok": r.ok, "reason": r.reason, "commit": r.commit,
           "server_time": None if r.timestamp is None else iso(r.timestamp), "manifest_sha256": r.manifest_sha256}
    st = verify_stamp_at(repo, rel, tsr)
    out["stamp_time"] = None if st is None else iso(st)
    out["stamp_ok"] = st is not None
    return out


def load_config(path: Path | str = rc.CONFIG_PATH) -> rc.ReceiptsConfig:
    return rc.ReceiptsConfig.load(path)


def frozen_sha_of(windows: dict) -> str:
    sha = windows.get("wind", {}).get("frozen_choices_sha256") or windows.get("fog", {}).get("frozen_choices_sha256")
    if not sha:
        raise ProspectiveError("prospective_windows.json does not name the SHA-256 of the freeze")
    return sha


def status(repo: Path, windows: dict, today) -> dict:
    """Passes sealed, lost and unaccounted per risk, up to yesterday."""
    out = {}
    yesterday = utc(today).normalize() - pd.Timedelta(days=1)
    for risk in SURFACE_RISKS:
        if risk not in windows:
            continue
        d0 = day0_of(risk, windows)
        have = len(pr.list_manifests(repo, risk))
        lost = len(read_json(pr.missed_path(repo, risk), []))
        until = min(yesterday, expected_end(risk, d0))
        out[risk] = {"day0": str(d0.date()), "sealed": have, "lost": lost,
                     "unaccounted": pr.unaccounted_passes(repo, risk, d0, until) if until >= d0 else []}
    return out


def utcnow_str() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

"""Phase 3: low visibility, fog and approximate LVP at LEMD and LEMG (data layer).

Everything here works on the **night** as the unit (plan decision 1):

* a night is the UTC window [D 00:00, D 12:00) of a UTC day D; it has an event when at
  least one METAR/SPECI of the window meets the event definition (``night_table``);
* a case is (airport, 00 UTC run of day R, target night): N1 = night of R+1 (leads 24-36 h),
  N2 = night of R+2 (48-60 h), issued at 07:40 UTC of R ("morning", observations up to
  07:00) or 18:00 UTC ("evening", observations up to 17:30) (``ISSUES``).

Pieces:

* ``metar_path`` / ``read_metar``: the ONLY way to the METAR archive in phase 3. Every reader
  of anything from the closed period (``final=True``: METAR, parsed reports, ensemble files,
  the case table) first calls the single guard ``require_g4`` with a ``G4Authorization``
  (built by ``authorize_g4`` from the frozen choices and the ``test_opened.json`` record that
  ``--final`` writes before its first read); without it nothing is opened. In development the
  LEMD/LEMG reports come from the open partition, whose SHA-256 is checked against its custody
  record before every read (plan decision 7).
* ``parse_reports``: vectorised METAR parser (visibility, RVR, ceiling, weather, T/Td,
  wind). Same rules as ``scripts/audit_phase3.parse_report`` (TREND and RMK cut first);
  the test suite checks that both agree on real reports.
* ``night_table``: nightly events V1500 / V800 / V550 and the AIP LVP proxies.
* ``obs_state``: observation predictors at the issue cut-off (no report after the cut-off
  is used; a test corrupts later reports and checks nothing changes).
* ``ensemble_night_features``: per-member window statistics of the IFS ENS / GEFS
  archives, then ensemble mean, spread and member fractions.
* ``walk_forward_climatology`` / ``walk_forward_persistence``: the C and P references.
* Scores that ``awr.verify`` lacks (logarithmic score, precision-recall curve and area).

Units: visibility and RVR in m, ceiling in ft (METAR) or m above ground (GEFS), temperature
in degC, wind in kt (METAR) or m/s (models).
"""

from __future__ import annotations

import hashlib
import json
import warnings
from collections.abc import Iterable
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

import awr  # noqa: F401  (sets SSL_CERT_FILE)
from awr.config import DATA_DIR

# --------------------------------------------------------------------------- design constants
TARGETS = ("LEMD", "LEMG")
TRAIN_IFS = ("LEDA", "LEVD", "LEJR", "LEZG", "LEZL", "LEGR")  # IFS+GEFS configuration
TRAIN_GEFS_EXTRA = ("LEVT", "LEPP")  # GEFS-only configuration adds these two
SITES_IFS = TARGETS + TRAIN_IFS
SITES_GEFS = SITES_IFS + TRAIN_GEFS_EXTRA
SITE_LAT = {
    "LEMD": 40.4719,
    "LEMG": 36.6749,
    "LEDA": 41.728,
    "LEVD": 41.706,
    "LEJR": 36.745,
    "LEZG": 41.666,
    "LEZL": 37.418,
    "LEGR": 37.189,
    "LEVT": 42.883,
    "LEPP": 42.77,
    "LETO": 40.488,
}

CLOSED_FROM = pd.Timestamp("2022-07-01", tz="UTC")  # LEMD/LEMG labels closed until --final
CLIM_START = pd.Timestamp("2012-01-01", tz="UTC")  # genuine METAR era (audit 2.1)
FIRST_NIGHT = pd.Timestamp("2020-10-16")  # first N1 night of the IFS archive (run 2020-10-15)
LAST_NIGHT = pd.Timestamp("2026-11-30")  # data cut-off
OCT_MAR = (10, 11, 12, 1, 2, 3)

WINDOW_H = 12  # night window [00, 12) UTC
MIN_HOURS = 10  # night is usable if >= 10 of its 12 UTC hours have a report with visibility
EVENTS_V = ("v1500", "v800", "v550")
V_THRESH = {"v1500": 1500.0, "v800": 800.0, "v550": 550.0}
FOG_VIS_M = 1000.0  # "fog report" for the hours-since-fog predictor (WMO fog definition)
OBS_LOOKBACK_H = 72.0

ISSUES = {  # hour of the observation cut-off and of the issue, UTC, on the run day R
    "morning": {"cutoff_h": 7.0, "issue_h": 7 + 40 / 60},
    "evening": {"cutoff_h": 17.5, "issue_h": 18.0},
}
NIGHT_LEADS = {1: 24, 2: 48}  # first lead (h) of the target night: 00 UTC of R+k

MAGNUS_A, MAGNUS_B = 17.625, 243.04  # Alduchov and Eskridge (1996), degC
SIGMA_SB = 5.670374419e-8
CEIL_LOW_M = 300 * 0.3048  # 300 ft (LEMD LVP ceiling criterion) in m
L0_RH, L0_WIND = 95.0, 3.0  # L0 rule: RH2m >= 95 % and 10-m wind <= 3 m/s (plan, section 5)


class ClosedLabelError(RuntimeError):
    """Raised when development code would touch LEMD/LEMG observations from CLOSED_FROM on."""


class G4Authorization:
    """Proof that gate G4 was opened: the frozen choices and the ``test_opened.json`` record that
    names them by SHA-256. Made only by ``authorize_g4``; ``require_g4`` re-checks both files on
    disk at every use, so a record removed or a freeze changed afterwards revokes it."""

    __slots__ = ("frozen", "opened", "frozen_sha256")

    def __init__(self, frozen: Path, opened: Path, frozen_sha256: str, _key: object = None):
        if _key is not _G4_KEY:
            raise ClosedLabelError("a G4 authorization is made only by awr.fog.authorize_g4")
        self.frozen, self.opened, self.frozen_sha256 = Path(frozen), Path(opened), frozen_sha256


_G4_KEY = object()


def _g4_record_ok(frozen: Path, opened: Path, frozen_sha256: str | None = None) -> str | None:
    """SHA-256 of the frozen file when ``opened`` is a G4 record naming it, else None."""
    frozen, opened = Path(frozen), Path(opened)
    if not (frozen.is_file() and opened.is_file()):
        return None
    try:
        rec = json.loads(opened.read_text())
    except (json.JSONDecodeError, OSError):
        return None
    digest = file_sha256(frozen)
    if rec.get("frozen_sha256") != digest or (frozen_sha256 is not None and digest != frozen_sha256):
        return None
    return digest


def authorize_g4(frozen: Path, opened: Path) -> G4Authorization:
    """The G4 authorization, or ClosedLabelError. ``scripts/phase3_fog.py --final`` calls it only
    after validating the freeze and writing ``opened``."""
    digest = _g4_record_ok(frozen, opened)
    if digest is None:
        raise ClosedLabelError(
            "no G4 record: the closed period is read only by --final, after the freeze is validated "
            "and results/phase3/test_opened.json is written"
        )
    return G4Authorization(frozen, opened, digest, _key=_G4_KEY)


def require_g4(auth, what: str) -> None:
    """THE guard of the closed period: called first by every reader in final mode, before any
    path is resolved or any file is opened."""
    if (
        not isinstance(auth, G4Authorization)
        or _g4_record_ok(auth.frozen, auth.opened, auth.frozen_sha256) is None
    ):
        raise ClosedLabelError(f"{what}: reading the closed period needs the G4 authorization")


def season_of(dates) -> np.ndarray:
    """Fog season (1 July - 30 June) labelled by the year it starts in."""
    d = pd.DatetimeIndex(pd.to_datetime(dates))
    return np.where(d.month >= 7, d.year, d.year - 1).astype(int)


def season_start(season: int) -> pd.Timestamp:
    return pd.Timestamp(f"{int(season)}-07-01")


# --------------------------------------------------------------------------- METAR reading
def metar_source(station: str, data_dir: Path = DATA_DIR) -> Path:
    return Path(data_dir) / "metar" / f"{station}.parquet"


def split_paths(station: str, data_dir: Path = DATA_DIR) -> tuple[Path, Path, Path]:
    """(open partition, closed partition, record) of a target airport's METAR file."""
    d = Path(data_dir) / "phase3" / "metar_split"
    return d / f"{station}_open.parquet", d / f"{station}_closed.parquet", d / f"{station}_split.json"


def _stamp(path: Path) -> dict:
    """Identity of a file from its directory entry only (size, modification time): checking
    that a partition is current never opens the source."""
    st = Path(path).stat()
    return {"size": st.st_size, "mtime_ns": st.st_mtime_ns}


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def custody_log(data_dir: Path = DATA_DIR) -> Path:
    return Path(data_dir) / "phase3" / "metar_split" / "custody_log.jsonl"


def partition_metar(station: str, data_dir: Path = DATA_DIR, custody: str | None = None) -> dict:
    """Custody operation, run once before development (``phase3_fog.py --partition``): split the
    METAR file of a target airport at ``CLOSED_FROM`` into an open partition (development) and a
    closed one (final run only). Only the ``valid`` column is read to decide; the other columns
    are copied as opaque record batches, never converted, parsed or counted by event. A repeat
    (any trace of an earlier split: record, either partition or a custody-log entry) is refused
    unless ``custody`` gives an explicit reason (``--repartition REASON``, at least 10
    non-blank characters); every split is appended to ``custody_log.jsonl``."""
    import pyarrow as pa
    import pyarrow.compute as pc

    if station not in TARGETS:
        raise ValueError(f"{station} is not a target airport")
    src = metar_source(station, data_dir)
    op, cp, rec = split_paths(station, data_dir)
    log = custody_log(data_dir)
    earlier = rec.exists() or op.exists() or cp.exists()
    if log.is_file():
        lines = [x for x in log.read_text().splitlines() if x.strip()]
        earlier |= any(json.loads(x).get("station") == station for x in lines)
    reason = (custody or "").strip()
    if earlier and len(reason) < 10:
        raise ClosedLabelError(
            f"{station}: already partitioned; a repeat needs an explicit custody reason "
            "(--repartition REASON)"
        )
    valid = pq.read_table(src, columns=["valid"])["valid"]
    cut = pa.scalar(CLOSED_FROM.to_pydatetime(), type=valid.type)
    before = pc.fill_null(pc.less(valid, cut), False)
    op.parent.mkdir(parents=True, exist_ok=True)
    pf = pq.ParquetFile(src)
    writers = {
        name: pq.ParquetWriter(path.with_suffix(".tmp"), pf.schema_arrow, compression="zstd")
        for name, path in (("open", op), ("closed", cp))
    }
    rows = {"open": 0, "closed": 0}
    start = 0
    for batch in pf.iter_batches():
        m = before.slice(start, batch.num_rows)
        start += batch.num_rows
        for name, mask in (("open", m), ("closed", pc.invert(m))):
            part = batch.filter(mask)
            if part.num_rows:
                writers[name].write_batch(part)
                rows[name] += part.num_rows
    out = {
        "station": station,
        "closed_from": CLOSED_FROM.isoformat(),
        "source": _stamp(src),
        "created_utc": pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds"),
        "decided_on": "valid column only",
    }
    for name, path in (("open", op), ("closed", cp)):
        writers[name].close()
        path.with_suffix(".tmp").replace(path)
        out[name] = {"rows": rows[name], "sha256": file_sha256(path)}
    rec.write_text(json.dumps(out, indent=1))
    with open(log, "a") as fh:
        fh.write(
            json.dumps(
                {
                    "station": station,
                    "utc": out["created_utc"],
                    "repeat": bool(earlier),
                    "reason": reason or "first split",
                    "open_sha256": out["open"]["sha256"],
                    "closed_sha256": out["closed"]["sha256"],
                }
            )
            + "\n"
        )
    return out


def development_metar_path(station: str, data_dir: Path = DATA_DIR) -> Path:
    """File that development code reads for ``station``: the open partition for LEMD/LEMG
    (checked current against the source's directory entry), the source otherwise."""
    if station not in TARGETS:
        return metar_source(station, data_dir)
    op, _, rec = split_paths(station, data_dir)
    if not (op.is_file() and rec.is_file()):
        raise ClosedLabelError(f"{station}: no open METAR partition; run scripts/phase3_fog.py --partition")
    meta = json.loads(rec.read_text())
    if (
        meta.get("source") != _stamp(metar_source(station, data_dir))
        or meta.get("closed_from") != CLOSED_FROM.isoformat()
    ):
        raise ClosedLabelError(
            f"{station}: METAR partition is stale; rerun scripts/phase3_fog.py --partition"
        )
    if meta["open"].get("sha256") != file_sha256(op):  # digest checked before anything reads it
        raise ClosedLabelError(f"{station}: open partition does not match the SHA-256 of its custody record")
    return op


def metar_path(station: str, final: bool = False, data_dir: Path = DATA_DIR, auth=None) -> Path:
    """The METAR file a phase-3 reader may open. Final mode: the whole source, only with the G4
    authorization (checked first). Development: the verified open partition for LEMD/LEMG, the
    source for the other airports (no closed period there)."""
    if final:
        require_g4(auth, f"METAR {station}")
        return metar_source(station, data_dir)
    return development_metar_path(station, data_dir)


def read_metar(
    station: str,
    final: bool = False,
    data_dir: Path = DATA_DIR,
    start: pd.Timestamp = CLIM_START,
    auth=None,
) -> pd.DataFrame:
    """Reports ``valid, metar`` of ``station`` from ``start`` (genuine METAR era).

    In development mode LEMD/LEMG are read from their open partition (``partition_metar``):
    the reports from ``CLOSED_FROM`` on live in another file that development code never
    opens; the reader also filters and checks the dates. Reconstructed ISD reports (text
    ending in ``IEM_DS3505``) are dropped. ``final=True`` needs the G4 authorization ``auth``."""
    closed = station in TARGETS and not final
    path = metar_path(station, final, data_dir, auth)
    filters = [("valid", ">=", start)]
    if closed:
        filters.append(("valid", "<", CLOSED_FROM))
    df = pd.read_parquet(path, columns=["valid", "metar"], filters=filters)
    if closed and len(df) and df["valid"].max() >= CLOSED_FROM:
        raise ClosedLabelError(f"{station}: closed reports returned by the reader")
    df = df[~df["metar"].fillna("").str.contains("IEM_DS3505", regex=False)]
    return df.drop_duplicates(["valid", "metar"]).sort_values("valid").reset_index(drop=True)


def assert_closed(frame: pd.DataFrame, final: bool, site_col: str = "site", date_col: str = "night") -> None:
    """Guard used before any scoring or figure: no LEMD/LEMG row dated from CLOSED_FROM on
    in development mode."""
    if final or frame.empty:
        return
    d = pd.to_datetime(frame[date_col])
    d = d.dt.tz_localize("UTC") if d.dt.tz is None else d
    bad = frame[site_col].isin(TARGETS).to_numpy() & (d >= CLOSED_FROM).to_numpy()
    if bad.any():
        raise ClosedLabelError(f"{int(bad.sum())} closed LEMD/LEMG rows reached development code")


# --------------------------------------------------------------------------- METAR parsing
_RMK = r"\sRMK\b.*$"
_TREND = r"\s(?:NOSIG|TEMPO|BECMG)\b.*$"
_VIS = r"(?:KT|MPS)(?:\s+\d{3}V\d{3})?\s+(\d{4})(?:NDV|[NSEW]{1,2})?(?=\s)"
_RVR = r"\bR(?:\d\d[LRC]?)/(?:[PM])?(\d{4})(?:V(?:[PM])?(\d{4}))?(?:FT)?(?:[UDN])?(?=\s|$)"
_CLOUD = r"\b(BKN|OVC|VV)(\d{3})(?:CB|TCU)?\b"
_ANYCLOUD = r"\b(?:FEW|SCT|BKN|OVC|VV)(?:\d{3}|///)|\b(?:NSC|NCD|SKC|CLR|CAVOK)\b"
_FG = r"(?:^|\s)(?:\+|-|VC)?(?:MI|BC|PR|FZ)?FG(?=\s|$)"
_BR = r"(?:^|\s)(?:\+|-|VC)?BR(?=\s|$)"
_TT = r"\s(M?\d{2})/(M?\d{2})?(?=\s)"
_WIND = r"\s(?:VRB|\d{3}|///)(\d{2,3})(?:G\d{2,3})?(KT|MPS)\b"


def _signed(x: pd.Series) -> pd.Series:
    s = x.fillna("")
    v = pd.to_numeric(s.str.replace("M", "", regex=False), errors="coerce")
    return v.where(~s.str.startswith("M"), -v)


def parse_reports(texts: Iterable[str]) -> pd.DataFrame:
    """Parse METAR texts (vectorised). Columns: ``vis_m`` (prevailing visibility, CAVOK =
    9999), ``rvr_n`` (number of RVR groups), ``rvr_min`` (lowest RVR value of any group,
    m), ``ceil_ft`` (lowest BKN/OVC/VV base), ``has_cloud``, ``fg``, ``br``, ``temp_c``,
    ``dewp_c``, ``wspd_kt``, ``auto``. TREND and RMK are cut before parsing."""
    s = pd.Series(list(texts), dtype=object).fillna("").astype(str)
    body = " " + s.str.replace(_RMK, "", regex=True).str.replace(_TREND, "", regex=True) + " "
    out = pd.DataFrame(index=s.index)
    cavok = body.str.contains(r"\sCAVOK\s", regex=True)
    vis = pd.to_numeric(body.str.extract(_VIS)[0], errors="coerce")
    out["vis_m"] = vis.where(~cavok, 9999.0).astype(float)
    rvr = body.str.extractall(_RVR)
    if len(rvr):
        lo = pd.to_numeric(rvr[0], errors="coerce")
        hi = pd.to_numeric(rvr[1], errors="coerce")
        m = pd.concat([lo, hi], axis=1).min(axis=1).groupby(level=0).min()
        out["rvr_n"] = rvr.groupby(level=0).size().reindex(s.index, fill_value=0).astype(int)
        out["rvr_min"] = m.reindex(s.index).astype(float)
    else:
        out["rvr_n"], out["rvr_min"] = 0, np.nan
    cl = body.str.extractall(_CLOUD)
    if len(cl):
        out["ceil_ft"] = (pd.to_numeric(cl[1]) * 100.0).groupby(level=0).min().reindex(s.index).astype(float)
    else:
        out["ceil_ft"] = np.nan
    out["has_cloud"] = body.str.contains(_ANYCLOUD, regex=True)
    out["fg"] = body.str.contains(_FG, regex=True)
    out["br"] = body.str.contains(_BR, regex=True)
    tt = body.str.extract(_TT)
    out["temp_c"], out["dewp_c"] = _signed(tt[0]).astype(float), _signed(tt[1]).astype(float)
    w = body.str.extract(_WIND)
    spd = pd.to_numeric(w[0], errors="coerce")
    out["wspd_kt"] = np.where(w[1] == "MPS", spd * 1.943844, spd).astype(float)
    out["auto"] = body.str.contains(r"\sAUTO\s", regex=True)
    return out


def report_events(rep: pd.DataFrame, site: str) -> pd.DataFrame:
    """Per-report event flags (plan, section 2). ``lvp`` only at LEMD and LEMG (AIP
    criteria approximated on the METAR); absent elsewhere."""
    vis = rep["vis_m"]
    ev = pd.DataFrame(index=rep.index)
    for e, t in V_THRESH.items():
        ev[e] = (vis < t).to_numpy()
    no_rvr = rep["rvr_n"] == 0
    if site == "LEMD":  # RVR <= 700 m, or vis < 800 m without RVR groups, or ceiling < 300 ft
        ev["lvp"] = ((rep["rvr_min"] <= 700) | (no_rvr & (vis < 800)) | (rep["ceil_ft"] < 300)).to_numpy()
    elif site == "LEMG":  # RVR <= 550 m, or vis <= 800 m without RVR groups
        ev["lvp"] = ((rep["rvr_min"] <= 550) | (no_rvr & (vis <= 800))).to_numpy()
    return ev


def event_columns(site: str) -> list[str]:
    return list(EVENTS_V) + (["lvp"] if site in TARGETS else [])


PARSER_VERSION = "1"


def _code_digest(*funcs) -> str:
    """Digest of the source of the functions that make a cached table (its transformation)."""
    import inspect

    h = hashlib.sha256()
    for f in funcs:
        h.update(inspect.getsource(f).encode())
    return h.hexdigest()[:16]


def _parser_digest() -> str:
    return PARSER_VERSION + ":" + _code_digest(parse_reports, report_events)


def _reports_cache(station: str, final: bool, cache_dir: Path) -> tuple[Path, Path]:
    d = cache_dir / ("reports_final" if final else "reports_dev")  # one directory per mode
    return d / f"reports_{station}.parquet", d / f"reports_{station}.json"


def _check_reports_provenance(meta: dict, station: str, final: bool, src: Path, cpath: Path) -> bool:
    """Provenance of a parsed-report cache, checked BEFORE the cache is opened. False = rebuild;
    a development cache of LEMD/LEMG that claims a closed source or date raises."""
    closed = station in TARGETS and not final
    if closed and (
        meta.get("max_valid") is None
        or pd.Timestamp(meta["max_valid"]) >= CLOSED_FROM
        or meta.get("source") != src.name
        or meta.get("mode") != "dev"
    ):
        raise ClosedLabelError(f"{station}: the development report cache does not certify open dates only")
    return (
        meta.get("mode") == ("final" if final else "dev")
        and meta.get("station") == station
        and meta.get("source") == src.name
        and meta.get("fingerprint") == _fingerprint([src]) + _parser_digest()
        and cpath.is_file()
        and meta.get("sha256") == file_sha256(cpath)
    )


def load_reports(
    station: str,
    final: bool = False,
    data_dir: Path = DATA_DIR,
    cache_dir: Path | None = None,
    auth=None,
) -> pd.DataFrame:
    """``read_metar`` + ``parse_reports`` + ``report_events``, cached per station in one directory
    per mode (``reports_dev`` / ``reports_final``). The cache's provenance record (mode, source
    file and fingerprint, parser version, last date, SHA-256) is checked before the cache is
    opened; the development cache of LEMD/LEMG must certify a last date before ``CLOSED_FROM``
    and is read with that date filter as well. ``final=True`` needs the G4 authorization."""
    closed = station in TARGETS and not final
    src = metar_path(station, final, data_dir, auth)
    cache_dir = Path(cache_dir) if cache_dir is not None else Path(data_dir) / "phase3"
    cpath, mpath = _reports_cache(station, final, cache_dir)
    rep = None
    if mpath.is_file() and _check_reports_provenance(
        json.loads(mpath.read_text()), station, final, src, cpath
    ):
        rep = pd.read_parquet(cpath, filters=[("valid", "<", CLOSED_FROM)] if closed else None)
    if rep is None:
        df = read_metar(station, final=final, data_dir=data_dir, auth=auth)
        par = parse_reports(df["metar"].to_numpy())
        rep = pd.concat([df[["valid"]].reset_index(drop=True), par.reset_index(drop=True)], axis=1)
        rep = pd.concat([rep, report_events(rep, station)], axis=1)
        cpath.parent.mkdir(parents=True, exist_ok=True)
        rep.to_parquet(cpath, index=False)
        mpath.write_text(
            json.dumps(
                {
                    "mode": "final" if final else "dev",
                    "station": station,
                    "source": src.name,
                    "fingerprint": _fingerprint([src]) + _parser_digest(),
                    "rows": len(rep),
                    "max_valid": rep["valid"].max().isoformat() if len(rep) else None,
                    "sha256": file_sha256(cpath),
                }
            )
        )
    if closed and len(rep) and rep["valid"].max() >= CLOSED_FROM:
        raise ClosedLabelError(f"{station}: closed reports in the development cache")
    return rep


# --------------------------------------------------------------------------- nights
def night_table(rep: pd.DataFrame, site: str, first=None, last=None) -> pd.DataFrame:
    """One row per UTC day D (night window [D 00:00, D 12:00)).

    Columns: ``n_hours`` (UTC hours of the window with >= 1 report carrying visibility),
    ``ok`` (n_hours >= MIN_HOURS: the 80 % completeness rule), one 0/1 column per event
    ("at least one report"), ``<event>_2`` (two consecutive reports of the window), and
    ``n_reports``. Index ``night`` (tz-naive midnight UTC)."""
    r = rep[rep["valid"].dt.hour < WINDOW_H].sort_values("valid")
    day = r["valid"].dt.floor("D").dt.tz_localize(None)
    first = pd.Timestamp(first) if first is not None else (day.min() if len(day) else LAST_NIGHT)
    last = pd.Timestamp(last) if last is not None else (day.max() if len(day) else LAST_NIGHT)
    idx = pd.date_range(first, last, freq="D", name="night")
    out = pd.DataFrame(index=idx)
    hv = r.loc[r["vis_m"].notna()]
    hh = pd.DataFrame({"day": day.loc[hv.index], "h": hv["valid"].dt.hour})
    out["n_hours"] = hh.drop_duplicates().groupby("day").size().reindex(idx, fill_value=0)
    out["n_reports"] = r.groupby(day)["valid"].size().reindex(idx, fill_value=0)
    out["ok"] = out["n_hours"] >= MIN_HOURS
    same = day.eq(day.shift(1))
    for e in event_columns(site):
        f = r[e].astype(bool)
        two = f & f.shift(1, fill_value=False) & same
        out[e] = f.groupby(day).any().reindex(idx, fill_value=False).astype(float)
        out[f"{e}_2"] = two.groupby(day).any().reindex(idx, fill_value=False).astype(float)
    return out


# --------------------------------------------------------------------------- observation state
OBS_FEATURES = [
    "obs_v1500",
    "obs_v550",
    "obs_logvis12",
    "obs_tdd",
    "obs_wspd",
    "obs_logceil",
    "obs_hsince_fog",
]


def obs_state(rep: pd.DataFrame, site: str, days, issue: str) -> pd.DataFrame:
    """Observation predictors at the issue cut-off of run day R (index ``day`` = R).

    Only reports with ``valid <= R + cutoff`` are used. Columns: ``state_<event>`` event
    among the reports of night R up to the cut-off (morning: the partial night 00-07 UTC;
    evening: the whole night R) - the persistence state; ``obs_v1500``/``obs_v550`` the
    same two states as predictors; ``obs_logvis12`` log10 of the minimum visibility of the
    last 12 h; ``obs_tdd``, ``obs_wspd`` (kt), ``obs_logceil`` (log10 of the ceiling in ft,
    5000 ft when none or higher) of the last report; ``obs_hsince_fog`` hours since the last
    report with visibility < 1000 m (capped at 72 h); ``obs_age_h`` age of the last report.
    The last-report predictors are NaN when that report is more than 3 h old."""
    days = pd.DatetimeIndex(pd.to_datetime(days))
    days = (days.tz_localize(None) if days.tz is not None else days).normalize()
    cut64 = (days + pd.Timedelta(hours=ISSUES[issue]["cutoff_h"])).to_numpy(dtype="datetime64[ns]")
    t = rep["valid"].dt.tz_localize(None).to_numpy(dtype="datetime64[ns]")
    start64 = days.to_numpy(dtype="datetime64[ns]")
    nend64 = start64 + np.timedelta64(WINDOW_H, "h")
    hi = np.searchsorted(t, cut64, side="right")  # reports [.., hi) are <= cut-off
    lo_n = np.searchsorted(t, start64, side="left")
    hi_n = np.minimum(np.searchsorted(t, nend64, side="left"), hi)  # night window, < 12 UTC
    out = pd.DataFrame(index=pd.Index(days, name="day"))
    has = hi_n > lo_n
    for e in event_columns(site):
        cs = np.concatenate([[0.0], np.cumsum(rep[e].fillna(False).astype(float).to_numpy())])
        cnt = cs[np.maximum(hi_n, lo_n)] - cs[lo_n]
        out[f"state_{e}"] = np.where(has, cnt > 0, np.nan).astype(float)
    out["obs_v1500"] = out["state_v1500"]
    out["obs_v550"] = out["state_v550"]
    vis = rep["vis_m"].fillna(9999.0).to_numpy()
    lo12 = np.searchsorted(t, cut64 - np.timedelta64(12, "h"), side="right")
    vmin = np.full(len(days), np.nan)
    for i in np.flatnonzero(hi > lo12):
        vmin[i] = vis[lo12[i] : hi[i]].min()
    last = hi - 1
    okl = last >= 0
    li = np.maximum(last, 0)
    age = np.where(okl, (cut64 - t[li]) / np.timedelta64(1, "h") if len(t) else np.nan, np.nan)
    out["obs_age_h"] = age
    fresh = okl & (age <= 3.0)
    tdd = (rep["temp_c"] - rep["dewp_c"]).to_numpy() if len(t) else np.zeros(1)
    wsp = rep["wspd_kt"].to_numpy() if len(t) else np.zeros(1)
    ceil = rep["ceil_ft"].fillna(5000.0).clip(upper=5000.0).to_numpy() if len(t) else np.zeros(1)
    out["obs_logvis12"] = np.where(fresh, np.log10(np.clip(vmin, 50, 9999)), np.nan)
    out["obs_tdd"] = np.where(fresh, tdd[li] if len(t) else np.nan, np.nan)
    out["obs_wspd"] = np.where(fresh, wsp[li] if len(t) else np.nan, np.nan)
    out["obs_logceil"] = np.where(fresh, np.log10(np.maximum(ceil[li], 50.0)) if len(t) else np.nan, np.nan)
    fog_t = t[rep["vis_m"].to_numpy() < FOG_VIS_M] if len(t) else t
    j = np.searchsorted(fog_t, cut64, side="right") - 1
    hs = np.where(
        j >= 0, (cut64 - fog_t[np.maximum(j, 0)]) / np.timedelta64(1, "h") if len(fog_t) else np.inf, np.inf
    )
    out["obs_hsince_fog"] = np.minimum(hs, OBS_LOOKBACK_H)
    return out


# --------------------------------------------------------------------------- calendar
def night_length_h(dates, lat_deg: float) -> np.ndarray:
    """Astronomical night length (h) at latitude ``lat_deg``: 24 - day length, with the
    solar declination of Cooper (1969) and sunrise/sunset at zero solar elevation."""
    doy = pd.DatetimeIndex(pd.to_datetime(dates)).day_of_year.to_numpy()
    dec = np.deg2rad(23.44) * np.sin(2 * np.pi * (284 + doy) / 365.0)
    x = np.clip(-np.tan(np.deg2rad(lat_deg)) * np.tan(dec), -1, 1)
    return 24.0 - 2 * np.rad2deg(np.arccos(x)) / 15.0


def calendar_columns(nights, lat_deg) -> pd.DataFrame:
    """Day-of-year harmonics and night length of the target night."""
    d = pd.DatetimeIndex(pd.to_datetime(nights))
    ang = 2 * np.pi * (d.day_of_year.to_numpy() - 1) / 365.25
    return pd.DataFrame(
        {
            "doy_sin": np.sin(ang),
            "doy_cos": np.cos(ang),
            "night_len": night_length_h(d, np.asarray(lat_deg, float)),
        }
    )


# --------------------------------------------------------------------------- ensemble features
def rh_from_t_td(t, td):
    """Relative humidity (%) from temperature and dew point (degC), Magnus form."""
    return 100.0 * np.exp(MAGNUS_A * td / (MAGNUS_B + td) - MAGNUS_A * t / (MAGNUS_B + t))


def td_from_t_rh(t, rh):
    """Dew point (degC) from temperature (degC) and relative humidity (%), Magnus form."""
    g = np.log(np.clip(rh, 1e-3, 100.0) / 100.0) + MAGNUS_A * t / (MAGNUS_B + t)
    return MAGNUS_B * g / (MAGNUS_A - g)


def model_surface_height(ps, pmsl, t2_c):
    """Height (m) of the model surface from the surface and mean-sea-level pressures
    (hypsometric equation, layer mean temperature = T2m + 3.25 K). Used to put the GEFS
    ceiling, a height above mean sea level (audit T0, part ``ceiling``), above the model
    ground."""
    tm = np.asarray(t2_c, float) + 273.15 + 3.25
    with np.errstate(all="ignore"):
        return 287.05 * tm / 9.80665 * np.log(np.asarray(pmsl, float) / np.asarray(ps, float))


VAR_MAP = {
    "ifs": {
        "t2": "temperature_2m",
        "td2": "dew_point_temperature_2m",
        "tcc": "total_cloud_cover_atmosphere",
        "t850": "temperature_850hpa",
        "u": "wind_u_10m",
        "v": "wind_v_10m",
    },
    "gefs": {
        "t2": "temperature_2m",
        "rh2": "relative_humidity_2m",
        "tcc": "total_cloud_cover_atmosphere",
        "ceil": "geopotential_height_cloud_ceiling",
        "lw": "downward_long_wave_radiation_flux_surface",
        "pw": "precipitable_water_atmosphere",
        "mslp": "pressure_reduced_to_mean_sea_level",
        "ps": "pressure_surface",
        "u": "wind_u_10m",
        "v": "wind_v_10m",
    },
}
N_MEMBERS = {"ifs": 51, "gefs": 31}
ENS_FEATURES = {
    "ifs": [
        "rhmax",
        "rhmax_sd",
        "tddmin",
        "tddmin_sd",
        "l0",
        "rh95",
        "wspd",
        "wspd_sd",
        "u",
        "v",
        "inv850",
        "tcc_dusk",
        "tcc_night",
        "cool",
        "xover",
    ],
    "gefs": [
        "rhmax",
        "rhmax_sd",
        "tddmin",
        "tddmin_sd",
        "l0",
        "rh95",
        "l0g",
        "ceil300",
        "wspd",
        "wspd_sd",
        "u",
        "v",
        "tcc_dusk",
        "tcc_night",
        "cool",
        "xover",
        "lwdef",
        "pw",
        "mslp",
    ],
}
FRACTION_FEATURES = ("l0", "rh95", "l0g", "ceil300")


def _cube(df: pd.DataFrame, cols: list[str]):
    """(init times, {col: array (n_init, 27 leads 0..78 h, n_member)})."""
    it = df["init_time"]
    if getattr(it.dt, "tz", None) is not None:
        it = it.dt.tz_convert("UTC").dt.tz_localize(None)
    inits, ii = np.unique(it.to_numpy(dtype="datetime64[ns]"), return_inverse=True)
    lead = df["lead_h"].to_numpy().astype(int)
    li = lead // 3
    _, mi = np.unique(df["member"].to_numpy(), return_inverse=True)
    shape = (len(inits), 27, int(mi.max()) + 1 if len(mi) else 0)
    ok = (lead % 3 == 0) & (li < 27)
    out = {}
    for c in cols:
        a = np.full(shape, np.nan, dtype="float64")
        if c in df:
            a[ii[ok], li[ok], mi[ok]] = df[c].to_numpy()[ok]
        out[c] = a
    return pd.DatetimeIndex(inits), out


def _agg(fn, a, axis):
    with warnings.catch_warnings(), np.errstate(all="ignore"):
        warnings.simplefilter("ignore", RuntimeWarning)
        return fn(a, axis=axis)


def ensemble_night_features(df: pd.DataFrame, model: str, nights: tuple[int, ...] = (1, 2)) -> pd.DataFrame:
    """Window statistics per member, then across members, for one site's long table of the
    archive (``init_time, lead_h, member`` + archive variables).

    Windows for night k (first lead L = 24 k): predictor window W = [L-6, L+12] h (18 UTC of
    the evening before to 12 UTC), night N = [L, L+12] h, dusk D = {L-6, L-3} (18, 21 UTC),
    pre-dawn = {L+3, L+6, L+9} (03-09 UTC), 15 UTC of the afternoon before = L-9.

    Per member: ``rhmax`` max RH2m over W; ``tddmin`` min T2m-Td2m over W; ``l0`` RH2m >= 95 %
    and wind <= 3 m/s at the same lead, at some lead of N (the L0 rule); ``rh95`` rhmax >= 95;
    ``wspd``, ``u``, ``v`` means over W; ``inv850`` (IFS) max of T850-T2m over W;
    ``tcc_dusk``, ``tcc_night`` mean cloud cover (%) over D and pre-dawn; ``cool`` T2m(18 UTC)
    - min T2m over N; ``xover`` min T2m over N - Td2m(15 UTC) (cross-over temperature).
    GEFS only: ``ceil300`` ceiling above the model ground < 300 ft at some lead of N,
    ``l0g`` = l0 or ceil300, ``lwdef`` mean over D of sigma T2m^4 - downward long wave
    (W m-2), ``pw`` mean precipitable water over W, ``mslp`` mean MSLP over W (hPa).
    Across members: means, ``*_sd`` spreads, member fractions for the 0/1 ones. A run is
    NaN when fewer than half of the members are valid."""
    vm = VAR_MAP[model]
    inits, cb = _cube(df, [c for c in vm.values() if c in df.columns])
    g = {k: cb[v] for k, v in vm.items() if v in cb}
    t2 = g["t2"]
    if model == "ifs":
        td = g["td2"]
        rh = rh_from_t_td(t2, td)
    else:
        rh = np.minimum(g["rh2"], 100.0)
        td = td_from_t_rh(t2, rh)
    has_wind = "u" in g and np.isfinite(g["u"]).any()
    nanc = np.full_like(t2, np.nan)
    u, v = (g["u"], g["v"]) if has_wind else (nanc, nanc)
    wspd = np.hypot(u, v)
    runs = inits.tz_localize(None) if inits.tz is not None else inits
    rows = []
    for k in nights:
        L = NIGHT_LEADS[k]
        W = slice((L - 6) // 3, (L + 12) // 3 + 1)
        N = slice(L // 3, (L + 12) // 3 + 1)
        D = [(L - 6) // 3, (L - 3) // 3]
        PD = [(L + 3) // 3, (L + 6) // 3, (L + 9) // 3]
        a15, a18 = (L - 9) // 3, (L - 6) // 3
        m = {"rhmax": _agg(np.nanmax, rh[:, W], 1), "tddmin": _agg(np.nanmin, (t2 - td)[:, W], 1)}
        wn = wspd[:, N]
        m["l0"] = np.where(
            np.isfinite(wn).any(axis=1), ((rh[:, N] >= L0_RH) & (wn <= L0_WIND)).any(axis=1), np.nan
        )
        m["rh95"] = np.where(np.isfinite(m["rhmax"]), m["rhmax"] >= L0_RH, np.nan)
        m["wspd"] = _agg(np.nanmean, wspd[:, W], 1)
        m["u"], m["v"] = _agg(np.nanmean, u[:, W], 1), _agg(np.nanmean, v[:, W], 1)
        m["tcc_dusk"] = _agg(np.nanmean, g["tcc"][:, D], 1)
        m["tcc_night"] = _agg(np.nanmean, g["tcc"][:, PD], 1)
        tmin = _agg(np.nanmin, t2[:, N], 1)
        m["cool"] = t2[:, a18] - tmin
        m["xover"] = tmin - td[:, a15]
        if model == "ifs":
            m["inv850"] = _agg(np.nanmax, (g["t850"] - t2)[:, W], 1)
        else:
            agl = g["ceil"] - model_surface_height(g["ps"], g["mslp"], t2)
            an = agl[:, N]
            m["ceil300"] = np.where(np.isfinite(an).any(axis=1), (an < CEIL_LOW_M).any(axis=1), np.nan)
            both = np.isfinite(m["l0"]) | np.isfinite(m["ceil300"])
            m["l0g"] = np.where(both, (np.nan_to_num(m["l0"]) + np.nan_to_num(m["ceil300"])) > 0, np.nan)
            m["lwdef"] = _agg(np.nanmean, SIGMA_SB * (t2[:, D] + 273.15) ** 4 - g["lw"][:, D], 1)
            m["pw"] = _agg(np.nanmean, g["pw"][:, W], 1)
            m["mslp"] = _agg(np.nanmean, g["mslp"][:, W], 1) / 100.0
        valid = np.isfinite(m["rhmax"])
        n_ok = valid.sum(axis=1)
        enough = n_ok >= 0.5 * N_MEMBERS[model]
        f = {"run": runs.normalize(), "night_k": k}
        for name in ENS_FEATURES[model]:
            base = name[:-3] if name.endswith("_sd") else name
            x = np.where(valid, m[base], np.nan)
            val = _agg(np.nanstd, x, 1) if name.endswith("_sd") else _agg(np.nanmean, x, 1)
            f[f"{model}_{name}"] = np.where(enough, val, np.nan)
        f[f"{model}_n"] = n_ok
        rows.append(pd.DataFrame(f))
    return pd.concat(rows, ignore_index=True)


def _fingerprint(paths: list[Path]) -> str:
    h = hashlib.sha256()
    for p in sorted(paths):
        st = p.stat()
        h.update(f"{p.parent.name}/{p.name}|{st.st_size}|{int(st.st_mtime)}".encode())
    return h.hexdigest()[:16]


def ensemble_files(model: str, site: str, final: bool, data_dir: Path = DATA_DIR, auth=None) -> list[Path]:
    """Month files of ``site``. In development the LEMD/LEMG months from ``CLOSED_FROM`` on are
    left out by their file name, before anything is opened (their runs only serve closed nights;
    the June 2022 file still serves the open nights up to 30 June). Final mode needs G4."""
    if final:
        require_g4(auth, f"ensemble files {model}/{site}")
    files = sorted((Path(data_dir) / "ens_fog" / model / site).glob("*.parquet"))
    if site in TARGETS and not final:
        files = [p for p in files if p.stem < CLOSED_FROM.strftime("%Y-%m")]
    return files


def build_ensemble_features(
    model: str,
    sites: Iterable[str],
    data_dir: Path = DATA_DIR,
    cache_dir: Path | None = None,
    final: bool = False,
    auth=None,
) -> pd.DataFrame:
    """Ensemble night features for every site and run in
    ``DATA_DIR/ens_fog/{model}/{site}/*.parquet`` (``ensemble_files``), cached per mode in
    ``cache_dir/ens_features_{model}_{dev|final}.parquet``; a month file is recomputed only when
    its size or modification time changed. The cache's record (mode, model, transformation digest,
    SHA-256 of the cache file) is checked before the cache is opened; any difference -> rebuilt
    from the month files. In development the target airports' rows stop with the nights before
    ``CLOSED_FROM``. Final mode needs the G4 authorization (checked first)."""
    if final:
        require_g4(auth, f"ensemble features {model}")
    sites = list(sites)
    cache_dir = Path(cache_dir) if cache_dir is not None else Path(data_dir) / "phase3"
    mode = "final" if final else "dev"
    cpath = cache_dir / f"ens_features_{model}_{mode}.parquet"
    mpath = cpath.with_suffix(".json")
    transform = _code_digest(ensemble_night_features, model_surface_height)
    cached = pd.DataFrame(columns=["src", "src_fp"])
    if cpath.is_file() and mpath.is_file():
        try:
            meta = json.loads(mpath.read_text())
        except json.JSONDecodeError:
            meta = {}
        if (
            meta.get("mode") == mode
            and meta.get("model") == model
            and meta.get("transform") == transform
            and meta.get("sha256") == file_sha256(cpath)
        ):
            cached = pd.read_parquet(cpath)
    have = dict(zip(cached["src"], cached["src_fp"]))
    want = list(VAR_MAP[model].values())
    keep, new, changed = [], [], False
    for s in sites:
        for p in ensemble_files(model, s, final, data_dir, auth):
            src, fp = f"{s}/{p.name}", _fingerprint([p])
            if have.get(src) == fp:
                keep.append(src)
                continue
            names = pq.read_schema(p).names
            df = pd.read_parquet(
                p, columns=["init_time", "lead_h", "member"] + [c for c in want if c in names]
            )
            f = ensemble_night_features(df, model)
            f.insert(0, "site", s)
            f["src"], f["src_fp"] = src, fp
            new.append(f)
            changed = True
    parts = [cached[cached["src"].isin(keep)]] + new
    res = pd.concat([x for x in parts if len(x)], ignore_index=True)
    if changed:
        cache_dir.mkdir(parents=True, exist_ok=True)
        res.to_parquet(cpath, index=False)
        mpath.write_text(
            json.dumps({"mode": mode, "model": model, "transform": transform, "sha256": file_sha256(cpath)})
        )
    res = res[res["site"].isin(sites)].sort_values(["site", "run", "night_k"])
    if not final:  # no target-airport night from CLOSED_FROM on in development
        night = pd.to_datetime(res["run"]) + pd.to_timedelta(res["night_k"], unit="D")
        night = night.dt.tz_localize(None) if night.dt.tz is not None else night
        res = res[~(res["site"].isin(TARGETS) & (night >= CLOSED_FROM.tz_localize(None)))]
    return (
        res.drop_duplicates(["site", "run", "night_k"], keep="last")
        .drop(columns=["src", "src_fp"])
        .reset_index(drop=True)
    )


# --------------------------------------------------------------------------- references
ENS_AVAILABLE_H = {"ifs": 7 + 40 / 60, "gefs": 6.0}  # nominal: hours after the 00 UTC initial time


def ensemble_available(model: str, issue: str, available_h: dict | None = None) -> bool:
    """Is the 00 UTC run of ``model`` published by the issue time (nominal publication times:
    IFS ENS 07:40 UTC, GEFS +6 h; ``available_h`` overrides them, e.g. for a late run)?"""
    av = ENS_AVAILABLE_H if available_h is None else {**ENS_AVAILABLE_H, **available_h}
    return av[model] <= ISSUES[issue]["issue_h"] + 1e-9


def available_until(runs, issue: str) -> pd.DatetimeIndex:
    """First night NOT complete at the issue time of run day R: a night (00-12 UTC) is
    known only after 12 UTC, so the morning issue (07:40) knows the nights before R and the
    evening issue (18:00) also knows night R."""
    runs = pd.DatetimeIndex(pd.to_datetime(runs)).normalize()
    return runs + pd.Timedelta(days=1 if ISSUES[issue]["cutoff_h"] >= WINDOW_H else 0)


def _cutoffs(tn: pd.DatetimeIndex, avail) -> np.ndarray:
    """History cut-off of each case: the start of the target night's season (growing window,
    refreshed once per season), or earlier when the issue time comes first (cases near
    1 July, or any synthetic case)."""
    cut = season_start_index(season_of(tn))
    if avail is not None:
        cut = np.minimum(
            cut, pd.DatetimeIndex(pd.to_datetime(avail)).tz_localize(None).to_numpy("datetime64[ns]")
        )
    return cut


def season_start_index(seasons) -> np.ndarray:
    return pd.to_datetime([f"{int(x)}-07-01" for x in np.asarray(seasons)]).to_numpy("datetime64[ns]")


def walk_forward_climatology(nights: pd.DataFrame, event: str, target_nights, avail=None) -> np.ndarray:
    """C: frequency of ``event`` in the usable nights of the same calendar month, counted over
    every genuine-METAR night (from 2012) strictly before the season of the target night
    (growing window) and before ``avail`` (per case: first night not yet complete at the issue
    time, ``available_until``). ``nights``: ``night_table`` of the site. NaN without history."""
    h = nights[nights["ok"] & nights[event].notna() & (nights.index >= CLIM_START.tz_localize(None))]
    tn = pd.DatetimeIndex(pd.to_datetime(target_nights))
    cut, mon = _cutoffs(tn, avail), tn.month.to_numpy()
    out = np.full(len(tn), np.nan)
    hidx, hm, hv = h.index.to_numpy("datetime64[ns]"), h.index.month.to_numpy(), h[event].to_numpy(float)
    keys = pd.DataFrame({"c": cut, "m": mon})
    for (c, mo), idx in keys.groupby(["c", "m"]).indices.items():
        sel = (hidx < np.datetime64(c)) & (hm == mo)
        if sel.any():
            out[idx] = hv[sel].mean()
    return out


def walk_forward_persistence(
    nights: pd.DataFrame, state: pd.Series, event: str, runs, k: int, min_n: int = 10, avail=None
) -> np.ndarray:
    """P: P(event on night R+k | observed state on run day R, month of the target night),
    counted over the history pairs (d, d+k) whose target night lies before the season of
    the case's target night and before ``avail`` (night complete at the issue time); C when
    the (month, state) cell has fewer than ``min_n`` pairs or the state is missing. ``state``:
    ``obs_state(...)["state_<event>"]`` indexed by day, i.e. the latest observations at the
    issue's cut-off."""
    runs = pd.DatetimeIndex(pd.to_datetime(runs))
    tn = runs + pd.Timedelta(days=k)
    out = walk_forward_climatology(nights, event, tn, avail)
    h = nights[nights["ok"] & nights[event].notna() & (nights.index >= CLIM_START.tz_localize(None))]
    hs = state.reindex(h.index - pd.Timedelta(days=k)).to_numpy()
    ok = np.isfinite(hs)
    hy, hidx, hs = h[event].to_numpy(float)[ok], h.index[ok], hs[ok]
    hm, hidx = hidx.month.to_numpy(), hidx.to_numpy("datetime64[ns]")
    cs = state.reindex(runs).to_numpy()
    cut, mon = _cutoffs(tn, avail), tn.month.to_numpy()
    keys = pd.DataFrame({"c": cut, "m": mon, "s": cs}).dropna()
    for (c, mo, st), idx in keys.groupby(["c", "m", "s"]).indices.items():
        sel = (hidx < np.datetime64(c)) & (hm == mo) & (hs == st)
        if sel.sum() >= min_n:
            out[keys.index[idx]] = hy[sel].mean()
    return out


# --------------------------------------------------------------------------- scores
LOG_CLIP = 1e-4  # declared clipping of the logarithmic score


def log_score(p, o, clip: float = LOG_CLIP) -> np.ndarray:
    """Per-case logarithmic score -ln p(outcome), p clipped to [clip, 1 - clip]."""
    p = np.clip(np.asarray(p, float), clip, 1 - clip)
    o = np.asarray(o, float)
    return -(o * np.log(p) + (1 - o) * np.log(1 - p))


def _ranked(p, o):
    p, o = np.asarray(p, float), np.asarray(o, float)
    order = np.argsort(-p, kind="mergesort")
    ps, os_ = p[order], o[order]
    last = np.r_[np.flatnonzero(np.diff(ps) != 0), len(ps) - 1]
    return ps[last], np.cumsum(os_)[last], np.cumsum(1 - os_)[last], o.sum(), (1 - o).sum()


def pr_curve(p, o) -> pd.DataFrame:
    """Precision-recall points for every distinct threshold (yes when p >= threshold)."""
    thr, tp, fp, n1, _ = _ranked(p, o)
    return pd.DataFrame(
        {"threshold": thr, "recall": tp / max(n1, 1), "precision": tp / np.maximum(tp + fp, 1)}
    )


def pr_auc(p, o) -> float:
    """Area under the precision-recall curve as average precision (step-wise, the definition
    of scikit-learn's ``average_precision_score``); NaN without events."""
    if np.asarray(o, float).sum() == 0:
        return np.nan
    c = pr_curve(p, o)
    return float(np.sum(np.diff(np.r_[0.0, c["recall"].to_numpy()]) * c["precision"].to_numpy()))


def roc_curve(p, o) -> pd.DataFrame:
    """ROC points (false-alarm rate, hit rate) for every distinct threshold."""
    thr, tp, fp, n1, n0 = _ranked(p, o)
    return pd.DataFrame(
        {
            "threshold": np.r_[np.inf, thr],
            "far": np.r_[0.0, fp / max(n0, 1)],
            "hr": np.r_[0.0, tp / max(n1, 1)],
        }
    )

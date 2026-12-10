"""Phase 7 panel: the schema of the files the site is made of (plan v7 plan, section 5.2).

``validate(kind, obj)`` checks one file of the site (``meta``, ``surface``, ``upper``, ``obs``, ``score``, ``seals``,
``verification``, and ``nowcast`` of phase 8).  The generator validates before it writes; the browser checks ``schema`` when it loads.  Schemas are
closed: an unknown key is an error, so a typo in one builder cannot reach the web side unseen.

Also here, because both ends depend on them:

* the grid codec: a grid of the display domain travels as base64 bytes (``pct``: 0-100 = %, 255 = no data;
  ``signed``: wind components, whole knots, stored as v + 127, 255 = no data);
* the ``.js`` envelope: ``AWR.data["days/20261215/surface"] = {...};`` (``file://`` forbids ``fetch`` of local files);
* the rule that nothing private leaves in a file (no absolute path, no home directory).

This module reads nothing and writes nothing but strings.
"""
from __future__ import annotations

import base64
import json
import math
import re
from collections.abc import Iterable, Sequence

import numpy as np

SCHEMA_VERSION = 1
KINDS = ("meta", "surface", "upper", "obs", "score", "seals", "verification", "nowcast")

# The 12 airports of the panel (E-2: 12 of the first 14): LEMD and LEMG of phases 1-2 plus the ten of phase 7.
AIRPORTS = ("LEMD", "LEMG", "LEBL", "LEPA", "LEAL", "GCLP", "GCTS", "GCXO", "LEVC", "LEZL", "LEBB", "LEIB")
CANARY_AIRPORTS = ("GCLP", "GCTS", "GCXO")
WIND_LEADS = tuple(range(9, 73, 3))  # +9 .. +72 h every 3 h: 22 leads (``frozen_refs.WIND_LEADS``)
ARMS = ("A0", "A1", "B", "C", "P", "I5")
SURFACE_RISKS = ("wind", "fog")
UPPER_RISKS = ("icing", "turbulence", "contrails")
ZONES = ("iberia_baleares", "canarias")
COLORS = ("green", "amber", "red", "grey")
CLIM_BANDS = ("above", "normal", "below")  # x_clim in words: above / normal / below the climatology of the time of year
DAY_PEAK_QUANTITIES = ("crosswind", "tailwind")
DAY_PEAK_SCOPES = ("worst_event_end", "best_end")
DAY_PEAK_BASES = ("members_raw",)  # uncorrected IFS+GEFS members; the only basis the data allow (A0 and B give no knots)
LABEL_KEYS = ("demonstrated", "not_demonstrated", "nr", "worse", "sensitivity", "no_evidence", "procedure_verified")
CONTRAIL_LEADS = (24, 36)  # the contrail model only distinguishes these two leads (plan 2.4)
UPPER_REFRESH_CYCLES = (6, 12, 18)  # the GEFS runs that only refresh the display (phase 8, plan 8.4)
MIN_EVENTS = 20  # the scoreboard shows a BSS only with this many hours with and without the event (plan 3.6)

# Phase 8, 0-6 h (docs/nowcast_panel_data.md)
NOWCAST_LEADS = tuple(range(1, 7))
SEAL_VS_P = ("demonstrated", "not_demonstrated", "nr", "worse")
SEAL_VS_DB = (*SEAL_VS_P, "not_applicable")
NOWCAST_ABSENT = ("fog", "LEZL")  # nothing is served there live (nowcast protocol 6.2): no cell and no seal
IMAGE_SOURCES = ("eumetview", "clm_cth")

NO_DATA_PCT = 255
NO_DATA_SIGNED = 255
SIGNED_OFFSET = 127

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_DATE = re.compile(r"^\d{8}$")
_SLOT = re.compile(r"^\d{8}T\d{4}$")
_IMAGE_FILE = re.compile(r"^data/nowcast/sat/[a-z0-9_]+-[a-z0-9_]+-\d{8}T\d{4}\.png$")
_MONTH = re.compile(r"^\d{4}-\d{2}$")
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_PRIVATE = re.compile(r"(/Users/|/home/|^~/|[A-Za-z]:\\|^/(var|tmp|private|etc|opt|Volumes|Library|usr|root|mnt|srv)(/|$))")
_JS = re.compile(r'^AWR\.data\[(".*?")\]\s*=\s*(.*);\s*$', re.DOTALL)
_JS_HEAD = "window.AWR=window.AWR||{data:{}};\n"


class PanelSchemaError(ValueError):
    """A site file does not follow its schema."""


# =========================================================================== small checks
def _fail(where: str, msg: str):
    raise PanelSchemaError(f"{where}: {msg}")


def _is_num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _closed(obj, required: Iterable[str], optional: Iterable[str], where: str) -> dict:
    if not isinstance(obj, dict):
        _fail(where, f"expected an object, got {type(obj).__name__}")
    req, opt = set(required), set(optional)
    missing = sorted(req - obj.keys())
    if missing:
        _fail(where, f"missing keys {missing}")
    extra = sorted(obj.keys() - req - opt)
    if extra:
        _fail(where, f"unknown keys {extra}")
    return obj


def _str(x, where: str, *, null: bool = False) -> None:
    if x is None and null:
        return
    if not isinstance(x, str) or not x:
        _fail(where, f"expected a non-empty string, got {x!r}")


def _pattern(x, rx: re.Pattern, what: str, where: str, *, null: bool = False) -> None:
    if x is None and null:
        return
    if not isinstance(x, str) or not rx.match(x):
        _fail(where, f"not a valid {what}: {x!r}")


def _opt_num(x, where: str, lo: float | None = None, hi: float | None = None) -> None:
    if x is None:
        return
    if not _is_num(x):
        _fail(where, f"expected a finite number or null, got {x!r}")
    if (lo is not None and x < lo) or (hi is not None and x > hi):
        _fail(where, f"{x} outside [{lo}, {hi}]")


def _int(x, where: str, lo: int | None = None) -> None:
    if not isinstance(x, int) or isinstance(x, bool):
        _fail(where, f"expected an integer, got {x!r}")
    if lo is not None and x < lo:
        _fail(where, f"{x} < {lo}")


def _bool(x, where: str) -> None:
    if not isinstance(x, bool):
        _fail(where, f"expected a boolean, got {x!r}")


def _series(x, n: int, where: str, lo: float | None = None, hi: float | None = None) -> None:
    if not isinstance(x, list) or len(x) != n:
        _fail(where, f"expected a list of {n} values")
    for i, v in enumerate(x):
        _opt_num(v, f"{where}[{i}]", lo, hi)


def _enum(x, allowed: Sequence, where: str) -> None:
    if x not in allowed:
        _fail(where, f"{x!r} not in {tuple(allowed)}")


def _header(obj: dict, kind: str, where: str) -> None:
    if obj.get("schema") != SCHEMA_VERSION:
        _fail(where, f"unknown schema version {obj.get('schema')!r} (this panel reads {SCHEMA_VERSION})")
    if obj.get("kind") != kind:
        _fail(where, f"kind is {obj.get('kind')!r}, expected {kind!r}")


def assert_public(obj, where: str = "file") -> None:
    """Nothing private in a site file: no absolute path, no home directory (plan 5.4, test 4)."""
    if isinstance(obj, str):
        if _PRIVATE.search(obj):
            _fail(where, f"a private or absolute path in the file: {obj[:60]!r}")
    elif isinstance(obj, dict):
        for k, v in obj.items():
            assert_public(k, f"{where}.<key>")
            assert_public(v, f"{where}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            assert_public(v, f"{where}[{i}]")


# =========================================================================== grid codec
def encode_pct(grid: np.ndarray) -> str:
    """A 2-D grid of fractions (0-1) as base64 bytes: 0-100 = whole %, 255 = no data (NaN)."""
    a = np.asarray(grid, float)
    out = np.full(a.shape, NO_DATA_PCT, dtype=np.uint8)
    ok = np.isfinite(a)
    out[ok] = np.clip(np.rint(a[ok] * 100.0), 0, 100).astype(np.uint8)
    return base64.b64encode(out.tobytes()).decode("ascii")


def decode_pct(b64: str, nlat: int, nlon: int) -> np.ndarray:
    """Inverse of :func:`encode_pct`: fractions 0-1 (to the whole %), NaN where there is no data."""
    raw = np.frombuffer(base64.b64decode(b64.encode("ascii"), validate=True), dtype=np.uint8)
    if raw.size != nlat * nlon:
        raise PanelSchemaError(f"grid has {raw.size} bytes, expected {nlat * nlon}")
    if (bad := raw[(raw > 100) & (raw != NO_DATA_PCT)]).size:
        raise PanelSchemaError(f"grid byte {int(bad[0])} is neither a percentage nor the no-data code")
    a = raw.reshape(nlat, nlon).astype(float) / 100.0
    a[raw.reshape(nlat, nlon) == NO_DATA_PCT] = np.nan
    return a


def encode_signed(grid: np.ndarray) -> str:
    """A 2-D grid of wind components in knots as base64 bytes (whole knots, ``v + 127``, clipped to +-127, 255 = no data)."""
    a = np.asarray(grid, float)
    out = np.full(a.shape, NO_DATA_SIGNED, dtype=np.uint8)
    ok = np.isfinite(a)
    out[ok] = (np.clip(np.rint(a[ok]), -SIGNED_OFFSET, SIGNED_OFFSET) + SIGNED_OFFSET).astype(np.uint8)
    return base64.b64encode(out.tobytes()).decode("ascii")


def decode_signed(b64: str, nlat: int, nlon: int) -> np.ndarray:
    raw = np.frombuffer(base64.b64decode(b64.encode("ascii"), validate=True), dtype=np.uint8)
    if raw.size != nlat * nlon:
        raise PanelSchemaError(f"grid has {raw.size} bytes, expected {nlat * nlon}")
    if (bad := raw[(raw > 2 * SIGNED_OFFSET) & (raw != NO_DATA_SIGNED)]).size:
        raise PanelSchemaError(f"signed grid byte {int(bad[0])} is out of range")
    r = raw.reshape(nlat, nlon)
    a = r.astype(float) - SIGNED_OFFSET
    a[r == NO_DATA_SIGNED] = np.nan
    return a


def _check_grid(b64, nlat: int, nlon: int, signed: bool, where: str) -> None:
    if not isinstance(b64, str):
        _fail(where, "a grid is a base64 string")
    try:
        (decode_signed if signed else decode_pct)(b64, nlat, nlon)
    except (PanelSchemaError, ValueError) as e:  # binascii.Error is a ValueError
        _fail(where, str(e))


# =========================================================================== the .js envelope
def dumps(obj) -> str:
    """Canonical JSON text of a site file (sorted keys, compact, ASCII, no NaN): the same bytes every time."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def to_js(key: str, obj) -> str:
    """``AWR.data["days/20261215/surface"] = {...};``: a script that ``file://`` pages can load with a ``<script>`` tag."""
    if not key or key.startswith("/") or ".." in key.split("/"):
        raise PanelSchemaError(f"not a relative data key: {key!r}")
    return f"{_JS_HEAD}AWR.data[{json.dumps(key)}]={dumps(obj)};\n"


def from_js(text: str) -> tuple[str, dict]:
    """Inverse of :func:`to_js`: ``(key, object)``."""
    body = text[len(_JS_HEAD):] if text.startswith(_JS_HEAD) else text
    m = _JS.match(body.strip())
    if not m:
        raise PanelSchemaError("not an AWR.data assignment")
    return json.loads(m.group(1)), json.loads(m.group(2))


# =========================================================================== meta
def _validate_meta(o: dict, w: str) -> None:
    _closed(o, ("schema", "kind", "pass_date", "init_time", "generated_at", "stage", "risks", "manifests", "files"),
            ("forced", "rehearsal", "stale_hours", "lost_passes", "panel_version"), w)
    _pattern(o["pass_date"], _DATE, "pass date YYYYMMDD", f"{w}.pass_date")
    _pattern(o["init_time"], _ISO, "UTC time", f"{w}.init_time")
    if o["init_time"][:10].replace("-", "") != o["pass_date"] or not o["init_time"].endswith("T00:00:00Z"):
        _fail(w, "the pass is initialised at 00 UTC of its pass date")
    _pattern(o["generated_at"], _ISO, "UTC time", f"{w}.generated_at")
    _enum(o["stage"], (1, 2), f"{w}.stage")
    if not isinstance(o["risks"], list) or not o["risks"] or any(r not in SURFACE_RISKS + UPPER_RISKS for r in o["risks"]):
        _fail(f"{w}.risks", "a non-empty list of known risks")
    m = _closed(o["manifests"], (), tuple(SURFACE_RISKS + ("contrails",)), f"{w}.manifests")
    for r, h in m.items():
        _pattern(h, _HEX64, "SHA-256", f"{w}.manifests.{r}")
    f = _closed(o["files"], ("surface", "upper"), (), f"{w}.files")
    for k, h in f.items():
        _pattern(h, _HEX64, "SHA-256", f"{w}.files.{k}", null=True)
    if o["stage"] == 1 and f["upper"] is not None:
        _fail(w, "stage 1 has no upper-air file yet")
    for k in ("forced", "rehearsal"):
        if k in o:
            _bool(o[k], f"{w}.{k}")
    if "stale_hours" in o:
        _opt_num(o["stale_hours"], f"{w}.stale_hours", 0)
    if "lost_passes" in o:
        if not isinstance(o["lost_passes"], list):
            _fail(f"{w}.lost_passes", "a list")
        for i, lp in enumerate(o["lost_passes"]):
            _closed(lp, ("pass_date", "cause"), ("detail",), f"{w}.lost_passes[{i}]")
            _pattern(lp["pass_date"], _DATE, "pass date", f"{w}.lost_passes[{i}].pass_date")
    if "panel_version" in o:
        _str(o["panel_version"], f"{w}.panel_version")


# =========================================================================== surface
def _quantiles(q, n: int, where: str) -> None:
    _closed(q, ("med", "p10", "p90"), (), where)
    for k in ("med", "p10", "p90"):
        _series(q[k], n, f"{where}.{k}", 0)


def _validate_tiles(tiles, arms: Sequence[str], n_days: int, where: str) -> None:
    t = _closed(tiles, (), tuple(arms), where)
    for arm, rows in t.items():
        if not isinstance(rows, list) or len(rows) > n_days:
            _fail(f"{where}.{arm}", "a list of tiles, one per day")
        for i, r in enumerate(rows):
            w = f"{where}.{arm}[{i}]"
            _closed(r, ("day", "max_p", "x_clim", "color"), ("lead_h", "peak_h", "windows_h", "clim_band"), w)
            _int(r["day"], f"{w}.day", 0)
            _opt_num(r["max_p"], f"{w}.max_p", 0, 1)
            _opt_num(r["x_clim"], f"{w}.x_clim", 0)
            _enum(r["color"], COLORS, f"{w}.color")
            if r["max_p"] is None and r["color"] != "grey":
                _fail(w, "a tile without a probability is grey")
            if "clim_band" in r:  # the words for the ratio to the climatology: above / normal / below (keys ``tile.clim.<band>``)
                _enum(r["clim_band"], CLIM_BANDS, f"{w}.clim_band")
                if r["x_clim"] is None:
                    _fail(w, "a climatology band without a ratio")
            if "peak_h" in r:  # the window of maximum risk: the leads at the maximum, and the run around it
                if not isinstance(r["peak_h"], list) or not r["peak_h"] or any(not isinstance(x, int) or isinstance(x, bool) for x in r["peak_h"]):
                    _fail(f"{w}.peak_h", "a non-empty list of leads")
                runs = r.get("windows_h")
                if not isinstance(runs, list) or not runs or any(
                        not isinstance(w_, list) or len(w_) != 2 or any(not isinstance(x, int) or isinstance(x, bool) for x in w_) or w_[0] > w_[1]
                        for w_ in runs) or any(a_[1] >= b_[0] for a_, b_ in zip(runs, runs[1:])) \
                        or not all(any(a_[0] <= x <= a_[1] for a_ in runs) for x in r["peak_h"]):
                    _fail(f"{w}.windows_h", "sorted runs [first lead, last lead] that hold every peak lead")


def _validate_by_model(o, n: int, where: str) -> None:
    """Per model, the fraction of raw members that meet the event: per lead (``frac``, ``n``) and per day (``day_frac``, ``day_n``); a model
    with no member is null, and so is a fraction with no member behind it."""
    _closed(o, ("ifs", "gefs"), (), where)
    for name, b in o.items():
        if b is None:
            continue
        w = f"{where}.{name}"
        _closed(b, ("frac", "n", "day_frac", "day_n"), (), w)
        _series(b["frac"], n, f"{w}.frac", 0, 1)
        _series(b["day_frac"], 3, f"{w}.day_frac", 0, 1)
        for k, m in (("n", n), ("day_n", 3)):
            if not isinstance(b[k], list) or len(b[k]) != m:
                _fail(f"{w}.{k}", f"a list of {m} counts")
            for i, c in enumerate(b[k]):
                _int(c, f"{w}.{k}[{i}]", 0)
        for fk, nk in (("frac", "n"), ("day_frac", "day_n")):
            if any((f is None) != (c == 0) for f, c in zip(b[fk], b[nk])):
                _fail(w, f"{fk} is null exactly where {nk} is 0")


def _validate_day_peak(rows, where: str) -> None:
    """Per UTC day: the median and p90 of the members' largest crosswind (or tailwind) of the day, against the event's limit."""
    if not isinstance(rows, list) or len(rows) > 3:
        _fail(where, "a list with one row per day")
    for i, r in enumerate(rows):
        w = f"{where}[{i}]"
        _closed(r, ("day", "quantity", "scope", "limit_kt", "n", "med", "p90", "basis"), (), w)
        _int(r["day"], f"{w}.day", 0)
        _enum(r["quantity"], DAY_PEAK_QUANTITIES, f"{w}.quantity")
        _enum(r["scope"], DAY_PEAK_SCOPES, f"{w}.scope")
        _opt_num(r["limit_kt"], f"{w}.limit_kt", 0)
        _int(r["n"], f"{w}.n", 0)
        _enum(r["basis"], DAY_PEAK_BASES, f"{w}.basis")
        for k in ("med", "p90"):
            _opt_num(r[k], f"{w}.{k}", 0)
        if (r["n"] == 0) != (r["med"] is None):
            _fail(w, "no members means no figure, and the other way round")
        if r["med"] is not None and r["p90"] < r["med"]:
            _fail(w, "p90 below the median")


def _validate_wind(o: dict, n: int, w: str) -> None:
    _closed(o, ("event_id", "served_arm", "default_arm", "arms", "p"), ("members", "tiles", "posthoc"), w)
    _str(o["event_id"], f"{w}.event_id")
    arms = o["arms"]
    if not isinstance(arms, list) or not arms or any(a not in ARMS for a in arms) or len(set(arms)) != len(arms):
        _fail(f"{w}.arms", f"a non-empty list of distinct arms of {ARMS}")
    _enum(o["served_arm"], arms, f"{w}.served_arm")
    _enum(o["default_arm"], arms, f"{w}.default_arm")
    p = _closed(o["p"], arms, (), f"{w}.p")  # exactly the arms listed
    for a in arms:
        _series(p[a], n, f"{w}.p.{a}", 0, 1)
    if "posthoc" in o:
        _bool(o["posthoc"], f"{w}.posthoc")
    if "tiles" in o:
        _validate_tiles(o["tiles"], arms, 3, f"{w}.tiles")
    if "members" in o:
        m = _closed(o["members"], ("n", "speed_kt", "gust_kt", "dir_deg"), ("ends", "day_peak", "by_model"), f"{w}.members")
        if "by_model" in m:
            _validate_by_model(m["by_model"], n, f"{w}.members.by_model")
        if "day_peak" in m:
            _validate_day_peak(m["day_peak"], f"{w}.members.day_peak")
        _series(m["n"], n, f"{w}.members.n", 0)
        _series(m["dir_deg"], n, f"{w}.members.dir_deg", 0, 360)
        _quantiles(m["speed_kt"], n, f"{w}.members.speed_kt")
        _quantiles(m["gust_kt"], n, f"{w}.members.gust_kt")
        for des, e in (m.get("ends") or {}).items():
            _str(des, f"{w}.members.ends")
            _closed(e, ("xw", "tw"), (), f"{w}.members.ends.{des}")
            _quantiles(e["xw"], n, f"{w}.members.ends.{des}.xw")
            _quantiles(e["tw"], n, f"{w}.members.ends.{des}.tw")


def _validate_fog(o: dict, w: str) -> None:
    _closed(o, ("event_id", "served_arm", "default_arm", "arms", "night_start", "night_end", "p"), ("tiles", "posthoc"), w)
    _str(o["event_id"], f"{w}.event_id")
    arms = o["arms"]
    if not isinstance(arms, list) or not arms or any(a not in ARMS for a in arms) or len(set(arms)) != len(arms):
        _fail(f"{w}.arms", f"a non-empty list of distinct arms of {ARMS}")
    _enum(o["served_arm"], arms, f"{w}.served_arm")
    _enum(o["default_arm"], arms, f"{w}.default_arm")
    _pattern(o["night_start"], _ISO, "UTC time", f"{w}.night_start")
    _pattern(o["night_end"], _ISO, "UTC time", f"{w}.night_end")
    p = _closed(o["p"], arms, (), f"{w}.p")
    for a in arms:
        _opt_num(p[a], f"{w}.p.{a}", 0, 1)
    if "posthoc" in o:
        _bool(o["posthoc"], f"{w}.posthoc")
    if "tiles" in o:
        _validate_tiles(o["tiles"], arms, 1, f"{w}.tiles")


def _validate_surface(o: dict, w: str) -> None:
    _closed(o, ("schema", "kind", "pass_date", "init_time", "leads", "valid_times", "airports"), (), w)
    _pattern(o["pass_date"], _DATE, "pass date", f"{w}.pass_date")
    _pattern(o["init_time"], _ISO, "UTC time", f"{w}.init_time")
    leads = o["leads"]
    if not isinstance(leads, list) or not leads or any(not isinstance(x, int) or isinstance(x, bool) for x in leads) \
            or leads != sorted(set(leads)):
        _fail(f"{w}.leads", "a strictly increasing list of integer hours")
    vt = o["valid_times"]
    if not isinstance(vt, list) or len(vt) != len(leads):
        _fail(f"{w}.valid_times", "one valid time per lead")
    for i, (lead, t) in enumerate(zip(leads, vt)):
        _pattern(t, _ISO, "UTC time", f"{w}.valid_times[{i}]")
        want = (np.datetime64(o["init_time"][:-1]) + np.timedelta64(lead, "h")).astype("datetime64[s]")
        if np.datetime64(t[:-1]) != want:
            _fail(f"{w}.valid_times[{i}]", f"is not the init time + {lead} h")
    ap = o["airports"]
    if not isinstance(ap, dict) or not ap:
        _fail(f"{w}.airports", "a non-empty object")
    for icao, a in ap.items():
        _enum(icao, AIRPORTS, f"{w}.airports")
        ww = f"{w}.airports.{icao}"
        _closed(a, ("status",), ("reason", "wind", "fog"), ww)
        _enum(a["status"], ("ok", "no_data"), f"{ww}.status")
        if a["status"] == "no_data":
            _str(a.get("reason"), f"{ww}.reason")  # a cell with no arm in the manifest is shown as 'no data', never filled
            if "wind" in a or "fog" in a:
                _fail(ww, "an airport with no data carries no series")
            continue
        if a.get("wind") is None and a.get("fog") is None:
            _fail(ww, "an airport with data has wind or fog")
        if a.get("wind") is not None:
            _validate_wind(a["wind"], len(leads), f"{ww}.wind")
        if a.get("fog") is not None:
            _validate_fog(a["fog"], f"{ww}.fog")


# =========================================================================== upper air
def _validate_upper(o: dict, w: str) -> None:
    _closed(o, ("schema", "kind", "pass_date", "init_time", "domain", "thresholds", "layers", "winds", "zones"),
            ("contrails_model_sha256",), w)
    _pattern(o["pass_date"], _DATE, "pass date", f"{w}.pass_date")
    _pattern(o["init_time"], _ISO, "UTC time", f"{w}.init_time")
    d = _closed(o["domain"], ("lat_min", "lat_max", "lon_min", "lon_max", "step", "nlat", "nlon"), (), f"{w}.domain")
    for k in ("lat_min", "lat_max", "lon_min", "lon_max", "step"):
        if not _is_num(d[k]):
            _fail(f"{w}.domain.{k}", "a number")
    _int(d["nlat"], f"{w}.domain.nlat", 1)
    _int(d["nlon"], f"{w}.domain.nlon", 1)
    if d["step"] <= 0 or d["lat_min"] >= d["lat_max"] or d["lon_min"] >= d["lon_max"]:
        _fail(f"{w}.domain", "an empty or reversed domain")
    if round((d["lat_max"] - d["lat_min"]) / d["step"]) + 1 != d["nlat"] or round((d["lon_max"] - d["lon_min"]) / d["step"]) + 1 != d["nlon"]:
        _fail(f"{w}.domain", "nlat and nlon do not match the bounds and the step")
    nlat, nlon = d["nlat"], d["nlon"]
    t = _closed(o["thresholds"], (), ("icing", "turbulence"), f"{w}.thresholds")
    for k, v in t.items():
        _opt_num(v, f"{w}.thresholds.{k}", 0, 1)
    if o.get("contrails_model_sha256") is not None:
        _pattern(o["contrails_model_sha256"], _HEX64, "SHA-256", f"{w}.contrails_model_sha256")
    if not isinstance(o["layers"], list):
        _fail(f"{w}.layers", "a list")
    seen = set()
    for i, ly in enumerate(o["layers"]):
        ww = f"{w}.layers[{i}]"
        _closed(ly, ("risk", "level", "unit", "lead_h", "verified", "grid"), ("refresh",), ww)
        _enum(ly["risk"], UPPER_RISKS, f"{ww}.risk")
        _int(ly["level"], f"{ww}.level", 1)
        _enum(ly["unit"], ("FL", "hPa"), f"{ww}.unit")
        if (ly["risk"] == "contrails") != (ly["unit"] == "hPa"):
            _fail(ww, "contrails are given in hPa, icing and turbulence in flight levels")
        _int(ly["lead_h"], f"{ww}.lead_h", 0)
        _bool(ly["verified"], f"{ww}.verified")
        if "refresh" in ly:
            _enum(ly["refresh"], UPPER_REFRESH_CYCLES, f"{ww}.refresh")
            if ly["verified"]:
                _fail(ww, "a refresh is for display only: verification refers to the 00 UTC run")
        if ly["risk"] == "contrails" and ly["lead_h"] - ly.get("refresh", 0) not in CONTRAIL_LEADS:
            _fail(ww, f"contrails are not drawn outside {CONTRAIL_LEADS} h (plan 2.4)")
        key = (ly["risk"], ly["level"], ly["lead_h"])
        if key in seen:
            _fail(ww, f"layer {key} twice")
        seen.add(key)
        _check_grid(ly["grid"], nlat, nlon, False, f"{ww}.grid")
    if not isinstance(o["winds"], list):
        _fail(f"{w}.winds", "a list")
    for i, wd in enumerate(o["winds"]):
        ww = f"{w}.winds[{i}]"
        _closed(wd, ("level", "lead_h", "u", "v"), ("refresh",), ww)
        if "refresh" in wd:
            _enum(wd["refresh"], UPPER_REFRESH_CYCLES, f"{ww}.refresh")
        _int(wd["level"], f"{ww}.level", 1)
        _int(wd["lead_h"], f"{ww}.lead_h", 0)
        _check_grid(wd["u"], nlat, nlon, True, f"{ww}.u")
        _check_grid(wd["v"], nlat, nlon, True, f"{ww}.v")
    z = _closed(o["zones"], (), ZONES, f"{w}.zones")
    for zone, by_risk in z.items():
        _closed(by_risk, (), UPPER_RISKS, f"{w}.zones.{zone}")
        for risk, rows in by_risk.items():
            if not isinstance(rows, list):
                _fail(f"{w}.zones.{zone}.{risk}", "a list of days")
            for i, r in enumerate(rows):
                ww = f"{w}.zones.{zone}.{risk}[{i}]"
                _closed(r, ("day", "area_share", "worst_level", "color"), (), ww)
                _int(r["day"], f"{ww}.day", 0)
                _opt_num(r["area_share"], f"{ww}.area_share", 0, 1)
                if r["worst_level"] is not None:
                    _int(r["worst_level"], f"{ww}.worst_level", 1)
                _enum(r["color"], COLORS, f"{ww}.color")


# =========================================================================== observed
def _validate_obs(o: dict, w: str) -> None:
    _closed(o, ("schema", "kind", "icao", "month", "generated_at"), ("wind", "fog"), w)
    _enum(o["icao"], AIRPORTS, f"{w}.icao")
    _pattern(o["month"], _MONTH, "month YYYY-MM", f"{w}.month")
    _pattern(o["generated_at"], _ISO, "UTC time", f"{w}.generated_at")
    if o.get("wind") is not None:
        x = _closed(o["wind"], ("event_id", "valid_times", "label", "n_reports", "speed_kt", "gust_kt"), (), f"{w}.wind")
        _str(x["event_id"], f"{w}.wind.event_id", null=True)
        n = len(x["valid_times"]) if isinstance(x["valid_times"], list) else -1
        if n < 0:
            _fail(f"{w}.wind.valid_times", "a list")
        for i, t in enumerate(x["valid_times"]):
            _pattern(t, _ISO, "UTC time", f"{w}.wind.valid_times[{i}]")
            if not t.startswith(o["month"]):
                _fail(f"{w}.wind.valid_times[{i}]", "outside the month of the file")
        _label_series(x["label"], n, f"{w}.wind.label")
        _series(x["n_reports"], n, f"{w}.wind.n_reports", 0)
        _series(x["speed_kt"], n, f"{w}.wind.speed_kt", 0)
        _series(x["gust_kt"], n, f"{w}.wind.gust_kt", 0)
    if o.get("fog") is not None:
        x = _closed(o["fog"], ("event_id", "nights", "label", "n_reports"), (), f"{w}.fog")
        _str(x["event_id"], f"{w}.fog.event_id", null=True)
        n = len(x["nights"]) if isinstance(x["nights"], list) else -1
        if n < 0:
            _fail(f"{w}.fog.nights", "a list")
        for i, t in enumerate(x["nights"]):
            _pattern(t, _DAY, "date YYYY-MM-DD", f"{w}.fog.nights[{i}]")
        _label_series(x["label"], n, f"{w}.fog.label")
        _series(x["n_reports"], n, f"{w}.fog.n_reports", 0)


def _label_series(x, n: int, where: str) -> None:
    if not isinstance(x, list) or len(x) != n or any(v not in (0, 1, None) or isinstance(v, bool) for v in x):
        _fail(where, f"a list of {n} values, each 0, 1 or null (no label)")


# =========================================================================== provisional scoreboard (E-4)
def _validate_score(o: dict, w: str) -> None:
    _closed(o, ("schema", "kind", "provisional", "generated_at", "day0", "min_events", "rows"), ("deviation_key",), w)
    if o["provisional"] is not True:  # every figure of the scoreboard is provisional, not confirmatory (E-4)
        _fail(f"{w}.provisional", "must be true")
    _pattern(o["generated_at"], _ISO, "UTC time", f"{w}.generated_at")
    _pattern(o["day0"], _ISO, "UTC time", f"{w}.day0", null=True)
    _int(o["min_events"], f"{w}.min_events", 1)
    if not isinstance(o["rows"], list):
        _fail(f"{w}.rows", "a list")
    seen = set()
    for i, r in enumerate(o["rows"]):
        ww = f"{w}.rows[{i}]"
        _closed(r, ("icao", "risk", "shown_arm", "n_cases", "n_events", "n_nonevents", "brier_shown", "brier_c", "bss",
                    "sufficient"), (), ww)
        _enum(r["icao"], AIRPORTS, f"{ww}.icao")
        _enum(r["risk"], SURFACE_RISKS, f"{ww}.risk")  # surface only: there is no truth aloft over Spain (plan 3.6)
        _enum(r["shown_arm"], ARMS, f"{ww}.shown_arm")
        for k in ("n_cases", "n_events", "n_nonevents"):
            _int(r[k], f"{ww}.{k}", 0)
        if r["n_events"] + r["n_nonevents"] != r["n_cases"]:
            _fail(ww, "events and non-events do not add up to the cases")
        for k in ("brier_shown", "brier_c"):
            _opt_num(r[k], f"{ww}.{k}", 0, 1)
        _bool(r["sufficient"], f"{ww}.sufficient")
        enough = r["n_events"] >= o["min_events"] and r["n_nonevents"] >= o["min_events"]
        if r["sufficient"] != enough:
            _fail(ww, "'sufficient' must follow the minimum of events and non-events")
        if not r["sufficient"] and r["bss"] is not None:
            _fail(ww, "below the minimum sample no BSS is shown")
        _opt_num(r["bss"], f"{ww}.bss")
        if (r["icao"], r["risk"]) in seen:
            _fail(ww, "airport and risk twice")
        seen.add((r["icao"], r["risk"]))


# =========================================================================== seals
def _validate_seals(o: dict, w: str) -> None:
    _closed(o, ("schema", "kind", "cells_sha256", "cells"), ("posthoc_sha256", "switch"), w)
    _pattern(o["cells_sha256"], _HEX64, "SHA-256", f"{w}.cells_sha256")
    if "posthoc_sha256" in o:
        _pattern(o["posthoc_sha256"], _HEX64, "SHA-256", f"{w}.posthoc_sha256")
    if not isinstance(o["cells"], list) or not o["cells"]:
        _fail(f"{w}.cells", "a non-empty list")
    ids = []
    for i, c in enumerate(o["cells"]):
        ww = f"{w}.cells[{i}]"
        _closed(c, ("cell", "zone", "risk", "served_arm", "served_inference_sha256", "label_key", "field1", "field2"),
                ("scope", "field1_note", "measured", "candidate", "evidence", "posthoc", "figures", "short", "climatology_frequency", "hover"), ww)
        _str(c["cell"], f"{ww}.cell")
        if c["cell"] != f"{c['zone']}|{c['risk']}":
            _fail(ww, "the cell id is 'zone|risk'")
        _enum(c["risk"], SURFACE_RISKS + UPPER_RISKS, f"{ww}.risk")
        _enum(c["served_arm"], ARMS + ("A0p", "B_west"), f"{ww}.served_arm")
        _pattern(c["served_inference_sha256"], _HEX64, "SHA-256", f"{ww}.served_inference_sha256")
        _enum(c["label_key"], LABEL_KEYS, f"{ww}.label_key")
        _str(c["field1"], f"{ww}.field1")
        _str(c["field2"], f"{ww}.field2")
        for k in ("measured", "hover", "short"):  # a plain string (Spanish, as in cells.json) or {"en": ..., "es": ...}
            if k in c and isinstance(c[k], dict):
                _closed(c[k], ("en", "es"), (), f"{ww}.{k}")
                _str(c[k]["en"], f"{ww}.{k}.en")
                _str(c[k]["es"], f"{ww}.{k}.es")
        if "posthoc" in c:
            _bool(c["posthoc"], f"{ww}.posthoc")
        for fg in c.get("figures", []):
            _closed(fg, ("name", "value", "source"), ("column",), f"{ww}.figures")  # every figure names its file
            _str(fg["source"], f"{ww}.figures.source")
        ids.append(c["cell"])
    if len(set(ids)) != len(ids):
        _fail(f"{w}.cells", "a cell twice")
    if "switch" in o:
        _validate_switch(o["switch"], f"{w}.switch")


def _short_pair(x, where: str) -> None:
    if x is None:
        return
    _closed(x, ("en", "es"), (), where)
    _str(x["en"], f"{where}.en")
    _str(x["es"], f"{where}.es")


def _validate_switch(o: dict, w: str) -> None:
    """The model switch of every airport (answer P4): ``awr.panel.seals.model_switch_table``, one row per cell with the
    options A0, B (each with the seal of its own hash) and C (the reference, no seal)."""
    _closed(o, ("schema", "posthoc_sha256", "cells"), (), w)
    if o["schema"] != SCHEMA_VERSION:
        _fail(w, f"unknown schema version {o['schema']!r}")
    _pattern(o["posthoc_sha256"], _HEX64, "SHA-256", f"{w}.posthoc_sha256")
    if not isinstance(o["cells"], list):  # empty: a served.json whose cells carry no arms has no switch
        _fail(f"{w}.cells", "a list")
    ids = []
    for i, c in enumerate(o["cells"]):
        ww = f"{w}.cells[{i}]"
        _closed(c, ("cell", "zone", "risk", "scope", "served_by_rule", "default_arm", "default_reason", "options"),
                ("posthoc", "superseded"), ww)
        if c["cell"] != f"{c['zone']}|{c['risk']}":
            _fail(ww, "the cell id is 'zone|risk'")
        _enum(c["risk"], SURFACE_RISKS, f"{ww}.risk")
        _str(c["scope"], f"{ww}.scope")
        _enum(c["served_by_rule"], ARMS + ("A0p", "B_west"), f"{ww}.served_by_rule")
        _enum(c["default_arm"], ARMS, f"{ww}.default_arm")
        _str(c["default_reason"], f"{ww}.default_reason")
        if not isinstance(c["options"], list) or not c["options"]:
            _fail(f"{ww}.options", "a non-empty list")
        arms = []
        for j, op in enumerate(c["options"]):
            wo = f"{ww}.options[{j}]"
            _closed(op, ("arm", "role", "field1", "label_key", "short"),
                    ("inference_sha256", "figures", "field1_note", "improvement_vs_A0", "improvement_margin_ok"), wo)
            _enum(op["arm"], ARMS, f"{wo}.arm")
            _enum(op["role"], ("served", "candidate", "previous", "reference"), f"{wo}.role")
            if op["label_key"] is not None:
                _enum(op["label_key"], LABEL_KEYS, f"{wo}.label_key")
            _str(op["field1"], f"{wo}.field1", null=True)
            _short_pair(op["short"], f"{wo}.short")
            if (op["role"] == "reference") != (op["label_key"] is None):
                _fail(wo, "only the reference (climatology) has no seal")
            if "inference_sha256" in op:
                _pattern(op["inference_sha256"], _HEX64, "SHA-256", f"{wo}.inference_sha256")
            for fg in op.get("figures", []):
                _closed(fg, ("name", "value", "source"), ("column",), f"{wo}.figures")
                _str(fg["source"], f"{wo}.figures.source")
            arms.append(op["arm"])
        if len(set(arms)) != len(arms):
            _fail(f"{ww}.options", "an arm twice")
        if c["default_arm"] not in arms:
            _fail(ww, "the default arm is not one of the options")
        if "posthoc" in c:
            ph = _closed(c["posthoc"], ("date", "reason", "post_hoc", "switch_arm", "texts"),
                         ("amendment", "decided_by", "compare_arms"), f"{ww}.posthoc")
            _bool(ph["post_hoc"], f"{ww}.posthoc.post_hoc")
            _enum(ph["switch_arm"], ARMS, f"{ww}.posthoc.switch_arm")
            if "decided_by" in ph:
                _str(ph["decided_by"], f"{ww}.posthoc.decided_by")
            for a in ph.get("compare_arms", []):  # latest_model: the arms the switch serves to compare with
                _enum(a, ARMS, f"{ww}.posthoc.compare_arms")
            for lang in ("en", "es"):
                _closed(ph["texts"].get(lang), ("default", "switch"), ("frozen_rule", "title"), f"{ww}.posthoc.texts.{lang}")
        for j, old in enumerate(c.get("superseded", [])):  # earlier decisions kept as history (E-3)
            wo = f"{ww}.superseded[{j}]"
            _closed(old, ("amendment", "date", "default_arm", "status", "superseded_by", "superseded_date"), ("texts",), wo)  # the texts stay in posthoc.json
            _enum(old["default_arm"], ARMS, f"{wo}.default_arm")
            _enum(old["status"], ("superseded",), f"{wo}.status")
            for lang in ("en", "es") if "texts" in old else ():
                _closed(old["texts"].get(lang), ("default", "switch"), ("frozen_rule", "title"), f"{wo}.texts.{lang}")
        ids.append(c["cell"])
    if len(set(ids)) != len(ids):
        _fail(f"{w}.cells", "a cell twice")


# =========================================================================== verification
def _validate_verification(o: dict, w: str) -> None:
    _closed(o, ("schema", "kind", "generated_at", "blocks"), (), w)
    _pattern(o["generated_at"], _ISO, "UTC time", f"{w}.generated_at")
    if not isinstance(o["blocks"], list) or not o["blocks"]:
        _fail(f"{w}.blocks", "a non-empty list")
    ids = []
    for i, b in enumerate(o["blocks"]):
        ww = f"{w}.blocks[{i}]"
        _closed(b, ("id", "type", "title_key", "sources"), ("columns", "rows", "text_key", "text"), ww)
        _str(b["id"], f"{ww}.id")
        _enum(b["type"], ("table", "text", "figures"), f"{ww}.type")
        _str(b["title_key"], f"{ww}.title_key")
        if not isinstance(b["sources"], list) or not b["sources"]:  # no number by hand: every block says where it comes from
            _fail(f"{ww}.sources", "a non-empty list of the files the block is made from")
        for s in b["sources"]:
            _str(s, f"{ww}.sources")
        if b["type"] == "table":
            cols, rows = b.get("columns"), b.get("rows")
            if not isinstance(cols, list) or not cols or not isinstance(rows, list):
                _fail(ww, "a table has columns and rows")
            for j, r in enumerate(rows):
                if not isinstance(r, list) or len(r) != len(cols):
                    _fail(f"{ww}.rows[{j}]", f"a row of {len(cols)} cells")
        ids.append(b["id"])
    if len(set(ids)) != len(ids):
        _fail(f"{w}.blocks", "a block id twice")


# =========================================================================== nowcast (phase 8)
def _validate_nowcast_cell(c, seal, where: str) -> None:
    if c is None:
        return
    _closed(c, ("valid", "p", "served", "x_clim"), (), where)
    _pattern(c["valid"], _ISO, "time", f"{where}.valid")
    _opt_num(c["p"], f"{where}.p", 0, 1)
    _opt_num(c["x_clim"], f"{where}.x_clim", 0)
    want = "P" if seal is not None and seal["vs_p"] == "worse" else "N"
    if c["served"] != want:
        _fail(f"{where}.served", f"{c['served']!r}, but the seal serves {want!r}")


def _validate_nowcast_airport(icao: str, a, evidence: str, where: str) -> None:
    _closed(a, (*SURFACE_RISKS, "seal", "metar", "satellite"), (), where)
    _closed(a["seal"], SURFACE_RISKS, (), f"{where}.seal")
    for risk in SURFACE_RISKS:
        seal = a["seal"][risk]
        if (risk, icao) == NOWCAST_ABSENT:
            if seal is not None or a[risk] != [None] * len(NOWCAST_LEADS):
                _fail(f"{where}.{risk}", "nothing is served here: no cell and no seal")
            continue
        if (seal is None) != (evidence == "test_pending"):
            _fail(f"{where}.seal.{risk}", "a seal exists exactly once the test is opened")
        if seal is not None:
            _closed(seal, ("vs_p", "vs_db"), (), f"{where}.seal.{risk}")
            _enum(seal["vs_p"], SEAL_VS_P, f"{where}.seal.{risk}.vs_p")
            _enum(seal["vs_db"], SEAL_VS_DB, f"{where}.seal.{risk}.vs_db")
        if not isinstance(a[risk], list) or len(a[risk]) != len(NOWCAST_LEADS):
            _fail(f"{where}.{risk}", f"expected one cell or null per lead ({len(NOWCAST_LEADS)})")
        for i, cell in enumerate(a[risk]):
            _validate_nowcast_cell(cell, seal, f"{where}.{risk}[{i}]")
    if not isinstance(a["metar"], list):
        _fail(f"{where}.metar", "expected a list")
    for i, r in enumerate(a["metar"]):
        w = f"{where}.metar[{i}]"
        _closed(r, ("observed_at", "received_at", "type", "raw", "wind", "visibility_m", "ceiling_ft"), (), w)
        _pattern(r["observed_at"], _ISO, "time", f"{w}.observed_at")
        _pattern(r["received_at"], _ISO, "time", f"{w}.received_at", null=True)
        _enum(r["type"], ("METAR", "SPECI"), f"{w}.type")
        _str(r["raw"], f"{w}.raw")
        _opt_num(r["visibility_m"], f"{w}.visibility_m", 0)
        _opt_num(r["ceiling_ft"], f"{w}.ceiling_ft", 0)
        for j, end in enumerate(r["wind"]):
            _closed(end, ("runway_true_deg", "crosswind_kt", "tailwind_kt"), (), f"{w}.wind[{j}]")
            _opt_num(end["runway_true_deg"], f"{w}.wind[{j}].runway_true_deg", 0, 360)
            _opt_num(end["crosswind_kt"], f"{w}.wind[{j}].crosswind_kt", 0)
            _opt_num(end["tailwind_kt"], f"{w}.wind[{j}].tailwind_kt", 0)
    sat = _closed(a["satellite"], ("missing", "slot_end", "features"), (), f"{where}.satellite")
    _bool(sat["missing"], f"{where}.satellite.missing")
    _pattern(sat["slot_end"], _ISO, "time", f"{where}.satellite.slot_end", null=True)
    for name, value in sat["features"].items():
        _opt_num(value, f"{where}.satellite.features.{name}")


def _validate_nowcast(o: dict, w: str) -> None:
    _closed(o, ("schema", "kind", "slot", "t0", "t_cut", "generated_at", "manifest_sha256", "satellite", "evidence",
                "airports", "line", "images"), (), w)
    _pattern(o["slot"], _SLOT, "slot", f"{w}.slot")
    for key in ("t0", "t_cut", "generated_at"):
        _pattern(o[key], _ISO, "time", f"{w}.{key}")
    _pattern(o["manifest_sha256"], _HEX64, "SHA-256", f"{w}.manifest_sha256")
    _enum(o["satellite"], ("msg_l2", "unavailable"), f"{w}.satellite")
    _enum(o["evidence"], ("test_pending", "test_opened"), f"{w}.evidence")
    _closed(o["airports"], AIRPORTS, (), f"{w}.airports")
    for icao, airport in o["airports"].items():
        _validate_nowcast_airport(icao, airport, o["evidence"], f"{w}.airports.{icao}")
    if o["line"] is not None:
        line = _closed(o["line"], ("runs", "hours", "series"), (), f"{w}.line")
        _closed(line["runs"], SURFACE_RISKS, (), f"{w}.line.runs")
        for risk, run in line["runs"].items():
            _pattern(run, _ISO, "time", f"{w}.line.runs.{risk}", null=True)
        for i, hour in enumerate(line["hours"]):
            _pattern(hour, _ISO, "time", f"{w}.line.hours[{i}]")
        _closed(line["series"], AIRPORTS, (), f"{w}.line.series")
        for icao, series in line["series"].items():
            _closed(series, SURFACE_RISKS, (), f"{w}.line.series.{icao}")
            for risk, values in series.items():
                _series(values, len(line["hours"]), f"{w}.line.series.{icao}.{risk}", 0, 1)
    for i, image in enumerate(o["images"]):
        wi = f"{w}.images[{i}]"
        _closed(image, ("zone", "slot_end", "source", "attribution", "file"), (), wi)
        _enum(image["zone"], ZONES, f"{wi}.zone")
        _enum(image["source"], IMAGE_SOURCES, f"{wi}.source")
        _pattern(image["slot_end"], _ISO, "time", f"{wi}.slot_end")
        _str(image["attribution"], f"{wi}.attribution")
        _pattern(image["file"], _IMAGE_FILE, "image path", f"{wi}.file")


_VALIDATORS = {
    "meta": _validate_meta, "surface": _validate_surface, "upper": _validate_upper, "obs": _validate_obs,
    "score": _validate_score, "seals": _validate_seals, "verification": _validate_verification,
    "nowcast": _validate_nowcast,
}


def validate(kind: str, obj, where: str | None = None) -> dict:
    """Validate a site file of ``kind``; return it unchanged or raise :class:`PanelSchemaError`."""
    if kind not in _VALIDATORS:
        raise PanelSchemaError(f"unknown kind {kind!r}; known: {KINDS}")
    w = where or kind
    if not isinstance(obj, dict):
        _fail(w, "a site file is an object")
    _header(obj, kind, w)
    assert_public(obj, w)
    _VALIDATORS[kind](obj, w)
    return obj


def kind_of(key: str) -> str:
    """The kind of a data key: ``days/D/surface`` -> ``surface``, ``obs/LEBL/2026-12`` -> ``obs``, ``score/provisional`` -> ``score``."""
    head = key.split("/")
    if head[0] == "days" and len(head) == 3 and head[2] in ("meta", "surface", "upper"):
        return head[2]
    if head[0] == "obs":
        return "obs"
    if head[0] == "score":
        return "score"
    if head[0] == "static" and len(head) == 2 and head[1] in ("seals", "verification"):
        return head[1]
    if re.fullmatch(r"nowcast/(latest|\d{8}/\d{4})", key):
        return "nowcast"
    raise PanelSchemaError(f"no schema for the data key {key!r}")


def validate_js(text: str) -> tuple[str, dict]:
    """Parse a ``.js`` data file and validate its payload against the schema its key names."""
    key, obj = from_js(text)
    validate(kind_of(key), obj, key)
    return key, obj

"""Phase 7, block M6: constants and helpers shared by the whole prospective pipeline (plan v4, section 9).

This module holds NO probabilities and reads no manifest: the blind counter (``awr.prospective_blind``)
imports only from here, so that it cannot reach a forecast probability (plan 9.2, "two separate permissions").

* the 46-week fixed window and the earliest opening date of every risk (9.1);
* the time limit of every case, per truth (9.2, "Límite temporal de cada caso");
* the arms every manifest must seal;
* canonical JSON, SHA-256 and UTC helpers.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parent.parent
RESULTS = REPO / "results" / "phase7"

# --------------------------------------------------------------------------- window (plan 9.1)
WINDOW_WEEKS = 46
WINDOW_DAYS = 7 * WINDOW_WEEKS  # 322 days of passes
BLOCK_DAYS = 7
MIN_USABLE_BLOCKS = 30  # of the 46, for a table to be reportable
MIN_DAILY_PASSES = 5  # usable block with daily passes: >= 5 sealed of 7
MIN_PIREP_PASSES = 2  # usable block with PIREP: >= 2 sealed passes at 48 h cadence
PIREP_CADENCE_H = 48

RISKS = ("wind", "fog", "icing", "turbulence", "contrails")
TRUTH_OF = {
    "wind": "metar_wind",
    "fog": "metar_fog",
    "icing": "pirep",
    "turbulence": "pirep",
    "contrails": "sounding",
}
CADENCE_H = {"wind": 24, "fog": 24, "icing": PIREP_CADENCE_H, "turbulence": PIREP_CADENCE_H, "contrails": 24}

# Maturation of the labels (plan 9.1 table; (†) provisional floors): hours + days, then "published until the last day".
MATURATION = {
    "metar_wind": pd.Timedelta(hours=72, days=3),
    "metar_fog": pd.Timedelta(hours=72, days=3),
    "pirep": pd.Timedelta(hours=48, days=7),
    "sounding": pd.Timedelta(hours=36, days=30),
}
MATURATION_DAYS = {"metar": 3, "pirep": 7, "sounding": 30}  # the three delays measured by ``prospective.measure_delays``
# Longest horizon of a case of each risk, from its 00 UTC run (wind 72 h; fog night N2 ends 12 UTC of R+2;
# altitude 48 h; contrails 24 and 36 h). Used for "the source has published the label of the last day".
LAST_LEAD_H = {"wind": 72, "fog": 60, "icing": 48, "turbulence": 48, "contrails": 36}

# Fog in LEMD has its own window: day 0 until 2028-03-31, ONE opening, not before 2028-04-03 (plan 9.1, K).
FOG_WINDOW_END = pd.Timestamp("2028-03-31", tz="UTC")
FOG_OPEN_NOT_BEFORE = pd.Timestamp("2028-04-03", tz="UTC")
# Floors written in code on purpose: no configuration file can bring a risk's opening before them.
HARD_FLOORS = {"fog": FOG_OPEN_NOT_BEFORE}

# --------------------------------------------------------------------------- arms sealed per pass (plan 9.2)
REQUIRED_ARMS = {
    "wind": ("A0", "B", "C"),
    "fog": ("A0", "B", "C"),
    "contrails": ("A0", "B", "C"),
    "icing": ("A0p", "B", "B_west", "C"),  # icing: B of the whole domain and B of the West (plan 9.1 families)
    "turbulence": ("A0p", "B", "C"),
}
OPTIONAL_ARMS = ("A1", "P", "I5")  # any other arm with a row in the inventory; unsealed ones are descriptive only

# Leads and deadlines, per truth (plan 9.2 table): deadline = valid time - offset, except the fog night.
DEADLINE_OFFSET_H = {"metar_wind": 3, "pirep": 1, "sounding": 2}

_HEX64 = re.compile(r"^[0-9a-f]{64}$")


class ProspectiveError(RuntimeError):
    """A rule of the prospective pipeline (plan 9) is broken."""


# --------------------------------------------------------------------------- helpers
def utc(t) -> pd.Timestamp:
    """A timezone-aware UTC timestamp from a string, datetime or Timestamp (naive input is taken as UTC)."""
    ts = pd.Timestamp(t)
    return ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")


def iso(t) -> str:
    return utc(t).strftime("%Y-%m-%dT%H:%M:%SZ")


def canonical(obj) -> bytes:
    """Canonical JSON (sorted keys, no spaces); the same convention as ``awr.a0_surface.canonical``."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def inference_hash(payload: dict) -> str:
    """SHA-256 of the payload without its own ``inference_sha256`` (equals ``awr.a0_surface.inference_hash``)."""
    return hashlib.sha256(canonical({k: v for k, v in payload.items() if k != "inference_sha256"})).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path | str) -> str:
    return sha256_bytes(Path(path).read_bytes())


def is_sha256(s) -> bool:
    return isinstance(s, str) and bool(_HEX64.match(s))


def write_json(path: Path, obj, *, canonical_form: bool = False) -> bytes:
    """Write JSON (indented, sorted; canonical single-line form when ``canonical_form``) and return the bytes."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (canonical(obj) if canonical_form else json.dumps(obj, indent=1, sort_keys=True, allow_nan=False).encode()) + b"\n"
    path.write_bytes(data)
    return data


def read_json(path: Path, default=None):
    path = Path(path)
    if not path.is_file():
        return default
    return json.loads(path.read_text())


def check_risk(risk: str) -> str:
    if risk not in RISKS:
        raise ProspectiveError(f"unknown risk {risk!r}; known: {RISKS}")
    return risk


def pass_date_str(t) -> str:
    return utc(t).strftime("%Y%m%d")


# --------------------------------------------------------------------------- window arithmetic
def day0_after(freeze) -> pd.Timestamp:
    """Day 0 = the first 00 UTC pass strictly after the freeze of the risk (plan 9.1)."""
    f = utc(freeze)
    d = f.normalize()
    return d + pd.Timedelta(days=1) if f >= d else d


def window_last_pass(day0) -> pd.Timestamp:
    """The last 00 UTC pass of the window (day 321 of the 322 days of passes); fog: until 2028-03-31."""
    return utc(day0) + pd.Timedelta(days=WINDOW_DAYS - 1)


def block_of(init, day0) -> int:
    """7-day block of an initialisation date, anchored at day 0 (block 0 = days 0..6)."""
    days = (utc(init).normalize() - utc(day0).normalize()).days
    return days // BLOCK_DAYS


def earliest_opening(risk: str, day0) -> pd.Timestamp:
    """The first day (00 UTC) a risk may be opened: day 322 plus the maturation of its truth (plan 9.1),
    rounded up to a whole day.  Fog in LEMD: never before 2028-04-03.  The hard floors apply to all."""
    check_risk(risk)
    if risk == "fog":
        return FOG_OPEN_NOT_BEFORE
    t = utc(day0) + pd.Timedelta(days=WINDOW_DAYS) + MATURATION[TRUTH_OF[risk]]
    out = t.ceil("D")
    return max(out, HARD_FLOORS.get(risk, out))


def last_label_needed(risk: str, day0) -> pd.Timestamp:
    """The truth of the last case of the window: the source must have published labels until here."""
    check_risk(risk)
    if risk == "fog":
        return FOG_WINDOW_END + pd.Timedelta(hours=LAST_LEAD_H["fog"])  # night N2 of the last run, 12 UTC
    return window_last_pass(day0) + pd.Timedelta(hours=LAST_LEAD_H[risk])


# --------------------------------------------------------------------------- case deadline (plan 9.2)
def case_deadline(risk: str, valid_time) -> pd.Timestamp:
    """A case is confirmatory only if the receipt of its manifest is BEFORE this time.

    * wind (METAR): valid time - 3 h (start of the gust window);
    * fog (METAR): 00 UTC of the target night (``valid_time`` is the start of the night);
    * PIREP (+-1 h tolerance): valid time - 1 h;
    * sounding: valid time - 2 h (the balloon is released before the nominal hour).
    """
    truth = TRUTH_OF[check_risk(risk)]
    v = utc(valid_time)
    if truth == "metar_fog":
        return v.normalize()
    return v - pd.Timedelta(hours=DEADLINE_OFFSET_H[truth])


def is_confirmatory(receipt_time, deadline) -> bool:
    """K7: confirmatory iff the (server side) receipt is strictly before the deadline; no receipt = not."""
    if receipt_time is None:
        return False
    return utc(receipt_time) < utc(deadline)


# --------------------------------------------------------------------------- keys without probabilities (plan 9.2)
# The ONLY columns a ``keys/{risk}.parquet`` may carry.  An allow-list, not a deny-list: a probability under any
# name (p, prob, arm columns, a score) is refused.
KEY_COLUMNS = (
    "site", "level", "init_time", "lead_h", "valid_time", "deadline", "pass_date", "manifest_sha256", "event", "night",
)


def assert_keys_schema(columns) -> None:
    extra = [c for c in columns if c not in KEY_COLUMNS]
    if extra:
        raise ProspectiveError(f"a keys file carries only the case keys; not allowed: {extra}")


def eligible_mask(keys: pd.DataFrame, receipt_times: dict) -> pd.Series:
    """K7 over a keys frame: ``receipt_times`` maps ``manifest_sha256`` -> server receipt time (absent = none)."""
    rec = keys["manifest_sha256"].map(receipt_times)
    dl = pd.to_datetime(keys["deadline"], utc=True)
    out = pd.Series(
        [r is not None and not pd.isna(r) and utc(r) < d for r, d in zip(rec, dl)], index=keys.index, dtype=bool
    )
    return out


# --------------------------------------------------------------------------- cadence and usable blocks (plan 9.1)
def cadence_schedule(risk: str, day0, changes: list[tuple] | None = None) -> list[tuple[pd.Timestamp, int]]:
    """[(start, cadence_h)], the first at day 0; each change rounded UP to the next block start
    (plan 9.1: a change of cadence rules from the next block)."""
    d0 = utc(day0).normalize()
    sched = [(d0, CADENCE_H[check_risk(risk)])]
    for start, cad in sorted(changes or [], key=lambda x: utc(x[0])):
        b = -(-(utc(start).normalize() - d0).days // BLOCK_DAYS)
        sched.append((d0 + pd.Timedelta(days=BLOCK_DAYS * b), int(cad)))
    return sched


def block_table(risk: str, day0, sealed_dates: Iterable, changes: list[tuple] | None = None) -> pd.DataFrame:
    """One row per 7-day block of the 46: its cadence, the number of sealed passes, and whether it is **usable**.

    * daily passes (surface, contrails): usable with >= 5 sealed passes of 7;
    * PIREP: usable with >= 2 sealed passes **at 48 h cadence**; a block under another cadence (72 h, forced by
      the quota from the next block on) is **sensitivity**, never usable.
    ``sealed_dates`` are the dates of the passes with a valid (K7) receipt."""
    risk = check_risk(risk)
    d0 = utc(day0).normalize()
    sched = cadence_schedule(risk, d0, changes)
    dates = sorted({utc(s).normalize() for s in sealed_dates})
    rows = []
    for b in range(WINDOW_DAYS // BLOCK_DAYS):
        start = d0 + pd.Timedelta(days=BLOCK_DAYS * b)
        cad = [c for s, c in sched if s <= start][-1]
        n = sum(1 for t in dates if block_of(t, d0) == b)
        if TRUTH_OF[risk] == "pirep":
            usable, sens = cad == PIREP_CADENCE_H and n >= MIN_PIREP_PASSES, cad != PIREP_CADENCE_H
        else:
            usable, sens = n >= MIN_DAILY_PASSES, False
        rows.append({"block": b, "start": start, "cadence_h": cad, "n_sealed": n, "usable": usable, "sensitivity": sens})
    return pd.DataFrame(rows)


def usable_blocks(table: pd.DataFrame) -> int:
    return int(table["usable"].sum())


def blocks_reportable(table: pd.DataFrame) -> bool:
    """>= 30 usable blocks of the 46 (plan 9.1); if not, the table is published as descriptive."""
    return usable_blocks(table) >= MIN_USABLE_BLOCKS


# --------------------------------------------------------------------------- windows and the opening-date guards
WINDOWS_PATH = RESULTS / "prospective_windows.json"


def load_windows(path: Path | str = WINDOWS_PATH) -> dict:
    """``{risk: {"freeze": iso, "day0": iso}}``, written at the freeze of each risk.  Absent = fail closed."""
    w = read_json(path)
    if w is None:
        raise ProspectiveError(f"no window file ({path}): the prospective windows are written at the freeze")
    return w


def day0_of(risk: str, windows: dict) -> pd.Timestamp:
    check_risk(risk)
    if risk not in windows:
        raise ProspectiveError(f"{risk}: no window (not frozen yet)")
    w = windows[risk]
    d0 = utc(w["day0"]) if "day0" in w else day0_after(w["freeze"])
    if "freeze" in w and d0 != day0_after(w["freeze"]):
        raise ProspectiveError(f"{risk}: day 0 is not the first 00 UTC pass after the freeze")
    return d0


def opening_date(risk: str, windows: dict) -> pd.Timestamp:
    return earliest_opening(risk, day0_of(risk, windows))


def require_open_date(risk: str, now=None, windows: dict | None = None, labels_through=None, what: str = "") -> pd.Timestamp:
    """THE date guard of the prospective evaluation: nothing that reads a label next to a forecast, counts the
    cases or scores may run before the opening date of the risk (fog in LEMD: never before 2028-04-03), nor before
    the source has published the labels of the last day (``labels_through``, when given)."""
    check_risk(risk)
    now = utc(now if now is not None else pd.Timestamp.now(tz="UTC"))
    floor = HARD_FLOORS.get(risk)
    if floor is not None and now < floor:  # first, so it holds even with no windows file
        raise ProspectiveError(f"{what or risk}: closed until {floor.date()} (hard floor of {risk})")
    if windows is None:
        windows = load_windows()
    opening = opening_date(risk, windows)
    if now < opening:
        raise ProspectiveError(f"{what or risk}: closed until {opening.date()} (day 322 plus maturation)")
    if labels_through is not None and utc(labels_through) < last_label_needed(risk, day0_of(risk, windows)):
        raise ProspectiveError(f"{what or risk}: the source has not published the labels of the last day yet")
    return opening


def require_label_download(risk: str, now=None, windows: dict | None = None) -> None:
    """PIREP and soundings after the freeze are not downloaded until the opening (plan 9.2); METAR is read daily
    (it is an input of the panel; what is closed is the pairing with the forecasts)."""
    if TRUTH_OF[check_risk(risk)] in ("pirep", "sounding"):
        require_open_date(risk, now, windows, what=f"label download for {risk}")

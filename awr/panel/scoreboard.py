"""Phase 7 panel, T6: the provisional scoreboard (E-4), the ``score`` files of the site (plan 3.6, 5.4 and 8.1; answers P4 and
P5 of section 17).

What it shows.  Per airport and surface risk (wind, fog), from day 0 of the window: the number of cases with an observation,
how many had the event and how many did not, the Brier score of the arm being shown, the Brier score of the climatology
``C`` on the SAME cases, and the Brier skill score ``BSS = 1 - Brier(shown) / Brier(C)`` only when there are at least
``min_events`` (20) cases with the event AND 20 without it (the minimum of the plan; ``awr.panel.schema.MIN_EVENTS``).
Below that there is no BSS and the row says ``sufficient: false`` ("not enough sample").  No intervals, no verdicts.

Which arms.  Answer P5: the arm being shown against the climatology, and nothing else.  Answer P4: the page can switch the
arm in EVERY airport, so the scoreboard of every arm the page can show is computed (``A0``, ``B``, ``C`` and the served arm)
and the page picks the one of the arm chosen.  No contrast B - A0 is computed here.  The schema allows one row per
airport and risk per file, so the result is one file per arm: ``score/provisional`` has the arm the page opens on in each
cell (the served arm, or ``C`` in the post-hoc cells of E-3) and ``score/provisional_<ARM>`` has every cell for that arm.

Cases.  A case is a forecast of a sealed manifest: a valid time of the wind slider (+9 to +72 h) or the night of the fog
pass, with the probability of the arm and the one of ``C``.  Only passes from day 0 of the risk on count; rehearsal passes
and the cases without an observation (``awr.panel.observed``: fewer than 4 reports, or the window not complete in the METAR
the capture has) are left out.  A case enters an arm's Brier only if that arm and ``C`` both have a probability in it.
The same valid time forecast in different passes counts once per pass: the unit is the forecast, as in the verification.

Isolation (E-4, plan 5.4 tests 2 and 3).  This module reads manifests, the METAR and ``cells.json`` through
``awr.panel.inputs`` and returns dictionaries: it writes nothing (not in the sealed window, not in the receipts, not in
``results/``), makes no ``evidence.json`` and imports nothing of the evaluator (``prospective_eval``, ``prospective_blind``,
``m4_entry``, ``custody``, ``receipts``).  Every file carries ``"provisional": true``.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from awr.panel import inputs as pin
from awr.panel import observed as ob
from awr.panel import schema as sch
from awr.panel import surface as sf
from awr.prospective_common import iso, utc

KEY = "score/provisional"  # the data key of the default file (plan 3.6: ``score/provisional.js``)
DEVIATION_KEY = "E-4"
BRIER_DECIMALS = 6
SCORE_RISKS = sch.SURFACE_RISKS  # surface only: there is no truth aloft over Spain (plan 3.6)
FROZEN_WIND_EVENT = ob.DEFAULT_FROZEN_WIND_EVENT  # LEMD and LEMG (phase 1-2)
CASE_COLUMNS = ["risk", "icao", "pass_date", "valid_time", "arm", "p", "c", "y"]


class ScoreboardError(RuntimeError):
    """The scoreboard cannot be built from the inputs."""


def arm_key(arm: str) -> str:
    """The data key of the scoreboard file of one arm: ``score/provisional_B``."""
    return f"{KEY}_{arm}"


# =========================================================================== the arithmetic
def brier(p, y) -> float | None:
    """Mean squared error of the probabilities ``p`` against the 0/1 outcomes ``y``; ``None`` without cases."""
    p, y = np.asarray(p, float), np.asarray(y, float)
    return None if p.size == 0 else float(np.mean((p - y) ** 2))


def bss(brier_shown: float | None, brier_c: float | None) -> float | None:
    """``1 - Brier(shown) / Brier(C)``; ``None`` if either is missing or the climatology is perfect (0)."""
    if brier_shown is None or brier_c is None or brier_c <= 0:
        return None
    return 1.0 - brier_shown / brier_c


def sufficient(n_events: int, n_nonevents: int, min_events: int = sch.MIN_EVENTS) -> bool:
    """The minimum sample of the plan: ``min_events`` cases with the event and as many without it."""
    return n_events >= min_events and n_nonevents >= min_events


def score_row(icao: str, risk: str, arm: str, p, c, y, min_events: int = sch.MIN_EVENTS) -> dict:
    """The row of one airport, risk and arm from the paired probabilities of the arm ``p``, of ``C`` ``c`` and the 0/1
    outcomes ``y`` (the same cases).  No BSS below the minimum sample."""
    y = np.asarray(y, float)
    n_events = int((y == 1).sum())
    n_non = int((y == 0).sum())
    b_shown, b_c = brier(p, y), brier(c, y)
    ok = sufficient(n_events, n_non, min_events)
    skill = bss(b_shown, b_c) if ok else None
    rnd = lambda v: None if v is None else round(v, BRIER_DECIMALS)  # noqa: E731
    return {"icao": icao, "risk": risk, "shown_arm": arm, "n_cases": n_events + n_non, "n_events": n_events,
            "n_nonevents": n_non, "brier_shown": rnd(b_shown), "brier_c": rnd(b_c), "bss": rnd(skill), "sufficient": ok}


# =========================================================================== the cases
def _wind_event(icao: str, assignment: dict[str, str]) -> str | None:
    if icao in ob.FROZEN_WIND_AIRPORTS:
        return FROZEN_WIND_EVENT
    ev = assignment.get(icao, "nr")
    return None if ev == "nr" else ev


def _fog_event(case: dict) -> str:
    return str(case.get("event") or ob.DEFAULT_FOG_EVENT).lower()


def _labels(risk: str, icao: str, cases: list[dict], metar: pd.DataFrame, event: str | None, asof) -> dict:
    """``{key: 0/1}`` of the observed cases: key = valid time (wind) or night (fog); unlabelled cases are not in it."""
    if event is None or metar.empty:
        return {}
    if risk == "wind":
        times = pd.DatetimeIndex(sorted({utc(c["valid_time"]) for c in cases}))
        w = ob.wind_observed(icao, metar, times, (event,), asof=asof)
        return {pd.Timestamp(t): int(v) for t, v in zip(w["valid_time"], w[event]) if np.isfinite(v)}
    nights = pd.DatetimeIndex(sorted({utc(c["valid_time"]).tz_localize(None).normalize() for c in cases}))
    f = ob.fog_observed(icao, metar, nights, (event,), asof=asof)
    return {pd.Timestamp(t): int(v) for t, v in zip(f["night"], f[event]) if np.isfinite(v)}


def read_cases(paths: pin.PanelPaths, notes: list[str], asof=None) -> tuple[pd.DataFrame, dict, dict]:
    """Every forecast of the sealed manifests from day 0 with an observation, in long format (``CASE_COLUMNS``: one row
    per case and arm, with the probability of ``C`` of the same case), the arms each cell has in the manifests, and the day
    0 of each risk.  Reads; writes nothing."""
    day0 = {r: pin.day0_of_risk(paths, r) for r in SCORE_RISKS}
    assignment = pin.read_event_assignment(paths)
    metar = {icao: pin.read_metar(paths, icao) for icao in sch.AIRPORTS}
    rows: list[dict] = []
    arms_seen: dict[tuple[str, str], set[str]] = {}
    for risk in SCORE_RISKS:
        if day0[risk] is None:
            notes.append(f"{risk}: the window has not started (no day 0), no cases")
            continue
        by_site: dict[str, list[dict]] = {}
        for pass_date in pin.list_pass_dates(paths, risk):
            if utc(pass_date) < day0[risk]:
                continue  # before day 0: not part of the window
            man = pin.read_manifest(paths, risk, pass_date)
            if man.rehearsal:
                notes.append(f"{risk} {pass_date}: rehearsal pass, left out")
                continue
            for c in man.data["cases"]:
                by_site.setdefault(c["site"], []).append({**c, "pass_date": pass_date})
        for icao, cases in sorted(by_site.items()):
            for c in cases:
                arms_seen.setdefault((icao, risk), set()).update(c["p"])
            event = _wind_event(icao, assignment) if risk == "wind" else None
            if risk == "fog":
                event = _fog_event(cases[0])
            mt = metar[icao]
            if event is None:
                notes.append(f"{icao}|{risk}: no effective event (n/r), no cases")
                continue
            if mt.empty:
                notes.append(f"{icao}|{risk}: no METAR, no labels")
                continue
            lim = mt["valid"].max() if asof is None else asof
            lab = _labels(risk, icao, cases, mt, event, lim)
            for c in cases:
                t = utc(c["valid_time"])
                y = lab.get(t if risk == "wind" else t.tz_localize(None).normalize())
                if y is None or "C" not in c["p"]:
                    continue
                for arm, p in c["p"].items():
                    if p is not None:
                        rows.append({"risk": risk, "icao": icao, "pass_date": c["pass_date"], "valid_time": t, "arm": arm,
                                     "p": float(p), "c": float(c["p"]["C"]), "y": y})
    return pd.DataFrame(rows, columns=CASE_COLUMNS), arms_seen, day0


# =========================================================================== the files
def _default_arms(cells: dict[str, dict], posthoc: dict[str, str], notes: list[str]) -> dict[tuple[str, str], tuple[str, str]]:
    """``{(icao, risk): (served arm, default arm)}`` of the cells of the surface; the default is the arm the page opens on."""
    out = {}
    for icao in sch.AIRPORTS:
        for risk in SCORE_RISKS:
            cid = f"{icao}|{risk}"
            cell = cells.get(cid)
            if cell is None:
                continue
            served = cell["served_arm"]
            default = sf.default_arm(posthoc, cid, served)
            if served not in sch.ARMS or default not in sch.ARMS:
                notes.append(f"{cid}: served arm {served} is not one the page can draw, no scoreboard")
                continue
            out[(icao, risk)] = (served, default)
    return out


def _arms_of_cell(seen: set[str], served: str, default: str) -> list[str]:
    return [a for a in sch.ARMS if a == default or (a in seen and (a in sf.SHOWN_ARMS or a == served))]


def assemble(cases: pd.DataFrame, arms_seen: dict, defaults: dict, day0: dict, generated_at,
             min_events: int = sch.MIN_EVENTS) -> dict[str, dict]:
    """The pure part: ``{data key: score file}`` from the cases already read.  ``defaults`` is
    :func:`_default_arms`; ``day0`` is ``{risk: Timestamp or None}``."""
    days = [d for d in day0.values() if d is not None]
    head = {"schema": sch.SCHEMA_VERSION, "kind": "score", "provisional": True, "generated_at": iso(utc(generated_at)),
            "day0": iso(min(days)) if days else None, "min_events": min_events, "deviation_key": DEVIATION_KEY}
    groups = {k: g for k, g in cases.groupby(["icao", "risk", "arm"], sort=False)}
    per_arm: dict[str, list[dict]] = {}
    for (icao, risk), (served, default) in sorted(defaults.items(), key=lambda kv: (sch.AIRPORTS.index(kv[0][0]), kv[0][1])):
        for arm in _arms_of_cell(arms_seen.get((icao, risk), set()), served, default):
            g = groups.get((icao, risk, arm))
            if g is None:
                row = score_row(icao, risk, arm, [], [], [], min_events)
            else:
                row = score_row(icao, risk, arm, g["p"], g["c"], g["y"], min_events)
            per_arm.setdefault(arm, []).append(row)
    files: dict[str, dict] = {}
    for arm, rows in per_arm.items():
        files[arm_key(arm)] = sch.validate("score", {**head, "rows": rows}, arm_key(arm))
    first = [r for arm, rows in per_arm.items() for r in rows
             if defaults[(r["icao"], r["risk"])][1] == arm]
    first.sort(key=lambda r: (sch.AIRPORTS.index(r["icao"]), r["risk"]))
    files[KEY] = sch.validate("score", {**head, "rows": first}, KEY)
    return files


def build_scoreboard(paths: pin.PanelPaths, *, generated_at=None, asof=None, posthoc: dict[str, str] | None = None,
                     min_events: int = sch.MIN_EVENTS) -> tuple[dict[str, dict], list[str]]:
    """``({data key: score file}, notes)``: ``score/provisional`` (the arm the page opens on in every cell) and
    ``score/provisional_<ARM>`` for every arm the page can show.  ``notes`` lists what was left out and why.  Writes
    nothing; the generator writes the site (``awr.panel.schema.to_js``)."""
    notes: list[str] = []
    cells = {c["cell"]: c for c in pin.read_cells(paths)["cells"]}
    ph = sf.load_posthoc_defaults() if posthoc is None else posthoc
    cases, arms_seen, day0 = read_cases(paths, notes, asof)
    now = pd.Timestamp.now(tz="UTC").floor("s") if generated_at is None else generated_at
    return assemble(cases, arms_seen, _default_arms(cells, ph, notes), day0, now, min_events), notes

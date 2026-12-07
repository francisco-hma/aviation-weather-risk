"""The official TAF as the probability of each 1 h case (protocol 15.5; every rule: docs/taf_nowcast_protocol.md).

Input: the body of the AWC capture chosen by the emission (retrieved up to ``t_cut``).  Only ``rawTAF`` is decoded,
and ``issueTime`` anchors its month.  A report issued after ``t_cut`` is never read.  The probability is the largest
weight among the groups in force at least :data:`MIN_IN_FORCE` of the window whose state meets the event; a TEMPO or
PROB group inherits, at each instant, what it does not state from the prevailing state (E-7 section 3).  It is a
rival of the prospective window: nothing is fitted or chosen with it.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np
import pandas as pd

from awr import crosswind_spain, fog
from awr.custody import PHASE7_AIRPORTS
from awr.nowcast.labels import wind_event
from awr.nowcast.tramo import Case, utc

TEMPO_WEIGHT = 0.5  # the sealed one; 0.3 and 0.7 are descriptive, at the opening
PROB_WEIGHTS = {"PROB30": 0.3, "PROB40": 0.4}  # initial, FM and BECMG: 1
MIN_IN_FORCE = pd.Timedelta(minutes=30)
MPS_TO_KT = 1.943844  # as awr.nowcast.metar_text
_WIND = re.compile(r"(\d{3}|VRB)P?(\d{2,3})(?:GP?(\d{2,3}))?(KT|MPS)")
_ISSUED = re.compile(r"(\d{2})(\d{2})(\d{2})Z")
_PERIOD = re.compile(r"(\d{2})(\d{2})/(\d{2})(\d{2})")
_FM = re.compile(r"FM(\d{2})(\d{2})(\d{2})")


class _Unreadable(ValueError):
    """The text holds something these rules cannot decode: no TAF."""


@dataclass(frozen=True)
class _Group:
    start: pd.Timestamp
    end: pd.Timestamp
    weight: float
    wind: tuple[float, float, float] | None  # direction (NaN: VRB), mean and gust in kt; None: not stated
    visibility: float | None  # m


def _near(anchor: pd.Timestamp, day: str, hour: str, minute: str = "0") -> pd.Timestamp:
    """The instant of ``day hour:minute`` closest to ``anchor`` (the text has no month; hour 24 is the next day)."""
    d, h, m = int(day), int(hour), int(minute)
    if not (1 <= d <= 31 and 0 <= h <= 24 and 0 <= m < 60 and not (h == 24 and m)):
        raise _Unreadable(f"time {day}{hour}{minute}")
    first = anchor.normalize().replace(day=1)
    found = []
    for shift in (-1, 0, 1):
        month = first + pd.DateOffset(months=shift)
        if d <= month.days_in_month:
            found.append(month + pd.Timedelta(days=d - 1, hours=h, minutes=m))
    return min(found, key=lambda t: abs(t - anchor))


def _wind_of(token: str) -> tuple[float, float, float]:
    direction, speed, gust, unit = _WIND.fullmatch(token).groups()
    factor = MPS_TO_KT if unit == "MPS" else 1.0
    mean = int(speed) * factor
    return np.nan if direction == "VRB" else float(direction), mean, max(mean, int(gust or 0) * factor)


def _elements(tokens: list[str]) -> tuple[tuple | None, float | None]:
    """``(wind, visibility)`` stated by the tokens of one group; weather, cloud and the rest are not read."""
    wind = visibility = None
    for token in tokens:
        if token.startswith("WS"):  # wind shear aloft
            continue
        if _WIND.fullmatch(token):
            if wind is not None:
                raise _Unreadable("two winds in one group")
            wind = _wind_of(token)
        elif token == "CAVOK" or re.fullmatch(r"\d{4}", token):
            if visibility is not None:
                raise _Unreadable("two visibilities in one group")
            visibility = 9999.0 if token == "CAVOK" else float(token)
        elif token.endswith(("KT", "MPS", "KMH", "SM")) or token.startswith(("PROB", "FM", "INTER")):
            raise _Unreadable(f"token {token}")
    return wind, visibility


def _split(tokens: list[str]) -> list[tuple[str, str | None, list[str]]]:
    """``(indicator, time, element tokens)`` per group; the first one is the initial group."""
    groups, i = [("INITIAL", None, [])], 0
    while i < len(tokens):
        token = tokens[i]
        if token == "RMK":
            break
        if _FM.fullmatch(token):
            groups.append(("FM", token, []))
        elif token in ("BECMG", "TEMPO", "PROB30", "PROB40"):
            if token.startswith("PROB") and tokens[i + 1 : i + 2] == ["TEMPO"]:
                i += 1  # PROBnn TEMPO weighs as PROBnn
            period = tokens[i + 1] if i + 1 < len(tokens) else ""
            if not _PERIOD.fullmatch(period):
                raise _Unreadable(f"{token} without its period")
            groups.append((token, period, []))
            i += 1
        else:
            groups[-1][2].append(token)
        i += 1
    return groups


def _decode(raw: str, icao: str, issued_at: pd.Timestamp, tempo: float = TEMPO_WEIGHT) -> tuple:
    """``(status, issue time of the text, validity, (prevailing states, overlays))``; status is used, nil or cnl."""
    tokens = raw.upper().replace("=", " ").split()
    if not tokens or tokens.pop(0) != "TAF":
        raise _Unreadable("not a TAF")
    while tokens and tokens[0] in ("AMD", "COR"):
        tokens.pop(0)
    if len(tokens) < 3 or tokens[0] != icao or not _ISSUED.fullmatch(tokens[1]):
        raise _Unreadable("header")
    issued = _near(issued_at, *_ISSUED.fullmatch(tokens[1]).groups())
    rest = tokens[2:]
    if "NIL" in rest or "CNL" in rest:
        return ("nil" if "NIL" in rest else "cnl"), issued, None, ([], [])
    validity = _PERIOD.fullmatch(rest[0])
    if not validity:
        raise _Unreadable("validity")
    first = _near(issued, *validity.group(1, 2))
    last = _near(first, *validity.group(3, 4))
    if not first < last:
        raise _Unreadable("validity")

    def period(text: str) -> tuple[pd.Timestamp, pd.Timestamp]:
        match = _PERIOD.fullmatch(text)
        start, end = _near(first, *match.group(1, 2)), _near(first, *match.group(3, 4))
        if not first <= start < end <= last:
            raise _Unreadable(f"period {text}")
        return start, end

    prevailing: list[_Group] = []
    overlays: list[_Group] = []
    for kind, when, words in _split(rest[1:]):
        wind, visibility = _elements(words)
        if kind in ("TEMPO", "PROB30", "PROB40"):
            weight = tempo if kind == "TEMPO" else PROB_WEIGHTS[kind]
            overlays.append(_Group(*period(when), weight, wind, visibility))
            continue
        if kind == "BECMG":
            start, end = period(when)  # the old state holds until b, the new one from a
            old = prevailing[-1]
            wind = old.wind if wind is None else wind
            visibility = old.visibility if visibility is None else visibility
        else:  # initial or FM: every element anew
            if wind is None or visibility is None:
                raise _Unreadable(f"{kind} without wind or visibility")
            start = first if kind == "INITIAL" else _near(first, *_FM.fullmatch(when).groups())
            end = start
        if prevailing and not (prevailing[-1].start <= start < last and start >= first):
            raise _Unreadable(f"{kind} out of order")
        prevailing = [g if g.end <= end else _Group(g.start, end, g.weight, g.wind, g.visibility) for g in prevailing]
        prevailing.append(_Group(start, last, 1.0, wind, visibility))
    return "used", issued, (first, last), (prevailing, overlays)


def _meets(group: _Group, risk: str, icao: str) -> bool:
    if risk == "fog":
        return group.visibility < fog.V_THRESH["v800"]
    spec = wind_event(icao)
    direction, mean, gust = group.wind
    speed = mean if spec.use_mean_speed else gust
    return bool(crosswind_spain.indicator(spec, speed, direction, bool(np.isnan(direction))) == 1)


def _probability(validity: tuple, groups: tuple, risk: str, icao: str, case: Case) -> float | None:
    """None if the window is not wholly inside the validity."""
    if not (validity[0] <= case.start and case.valid <= validity[1]):
        return None
    prevailing, overlays = groups
    element = "visibility" if risk == "fog" else "wind"
    found = [0.0]
    for group in (*prevailing, *overlays):
        start, end = max(group.start, case.start), min(group.end, case.valid)
        if end - start < MIN_IN_FORCE:
            continue
        # what an overlay does not state is that of the states prevailing at some instant of its overlap
        states = [group] if getattr(group, element) is not None else [
            p for p in prevailing if min(p.end, end) > max(p.start, start)]
        if any(_meets(state, risk, icao) for state in states):
            found.append(group.weight)
    return max(found)


def _choose(entries: list[tuple[int, dict]], icao: str, cutoff: pd.Timestamp, tempo: float) -> tuple[dict, tuple | None]:
    """The record and the decoded report of one airport: the last one issued up to ``t_cut``.  An ``issueTime`` after
    ``t_cut`` discards the entry unread.  Equal issue times: AMD or COR before the plain one, then the later in the
    response.  A NIL, CNL or unreadable one is never replaced by an older report."""
    known = []
    for position, entry in entries:
        try:
            field = utc(entry["issueTime"])
            if field > cutoff:
                continue
            raw = entry["rawTAF"]
            head = raw.upper().split()[:6]
            stamp = next(match for match in map(_ISSUED.fullmatch, head) if match)
            issued = max(field, _near(field, *stamp.groups()))
        except Exception:  # noqa: BLE001 - its time of issue is unknown: causality cannot be shown
            return {"status": "unreadable", "issued": None, "sha256": None}, None
        if issued <= cutoff:
            amended = any(token in ("AMD", "COR") for token in head)
            known.append(((issued, amended, position), raw, field))
    if not known:
        return {"status": "not_issued" if entries else "absent", "issued": None, "sha256": None}, None
    (issued, _, _), raw, field = max(known, key=lambda item: item[0])
    record = {"status": "unreadable", "issued": issued.strftime("%Y-%m-%dT%H:%M:%SZ"), "sha256": None}
    try:
        record["sha256"] = hashlib.sha256(raw.encode()).hexdigest()  # fails on a lone surrogate
        status, _, validity, groups = _decode(raw, icao, field, tempo)
    except Exception:  # noqa: BLE001 - the TAF is a rival, never a reason to lose the emission
        return record, None
    return record | {"status": status}, (validity, groups) if status == "used" else None


def probabilities(body: str | None, keys: Mapping[str, list], t0,
                  tempo: float = TEMPO_WEIGHT) -> tuple[dict, dict]:
    """``({(risk, airport, lead): p or None}, {airport: {status, issued, sha256 of the text}})`` for the candidate keys
    of the emission of ``t0``; the events are the headline ones (wind of the airport and V800)."""
    empty = {"status": "no_capture", "issued": None, "sha256": None}
    entries: dict[str, list] = {}
    if body is not None:
        try:
            rows = json.loads(body)
            if not isinstance(rows, list):
                raise _Unreadable("the response is not a list")
            for position, entry in enumerate(rows):
                entries.setdefault(entry["icaoId"], []).append((position, entry))
        except Exception:  # noqa: BLE001
            entries, empty = {}, empty | {"status": "bad_response"}
        else:
            empty = empty | {"status": "absent"}
    cutoff = Case(t0, 1).cutoff
    values = {(risk, icao, lead): None for risk, pairs in keys.items() for icao, lead in pairs}
    records = {}
    for icao in PHASE7_AIRPORTS:
        if icao not in entries:
            records[icao] = dict(empty)
            continue
        try:  # whatever fails in one bulletin stays at its airport
            records[icao], found = _choose(entries[icao], icao, cutoff, tempo)
            if found is not None:
                values.update({(risk, icao, lead): _probability(*found, risk, icao, Case(t0, lead))
                               for risk, pairs in keys.items() for site, lead in pairs if site == icao})
        except Exception:  # noqa: BLE001 - the TAF is a rival, never a reason to lose the emission
            records[icao] = {"status": "unreadable", "issued": None, "sha256": None}
    return values, records

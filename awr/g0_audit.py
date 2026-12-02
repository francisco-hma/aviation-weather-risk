"""Phase 7, block M0 (plan v4, 13.2): the audit deliverables of gate G0 that are computed here.

    E3  site_descriptors.csv   type and bearing towards the sea of the 17 fog airports
    E4  event_assignment.csv   effective wind event of the 10 airports (reserve chain of 4.3), learning only
    E5  aip_lvp.csv            literal LVP activation criteria of the AIP (optional)
    E7  fit_inventory.csv      fits per candidate (6.1 and 7.3)

(E1 and E2 are in ``awr/g0_features.py``; E6 is the pilot's.)

Everything that reads weather data goes through :class:`awr.custody.DevReader`: only files of the
development allow-list open, so nothing from 2025-01-01 on can be read, counted or hashed-and-parsed here.
The wind-event formulas below are the observation side of plan v4, section 4.2, written for the audit; the
module of block M2 (``awr/crosswind_spain.py``) implements the full specification and must agree with them.
"""
from __future__ import annotations

import html
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd

from awr import custody as cu
from awr.config import DATA_DIR
from awr.fog import N_MEMBERS
from awr.fog_models import GRIDS, N_SEEDS
from awr.runways import wind_components

REPO_ROOT = cu.REPO_ROOT
G0_DIR = REPO_ROOT / "results" / "phase7" / "g0"
RUNWAYS_JSON = REPO_ROOT / "awr" / "data" / "runways_spain.json"
PLAN = "awr-notes/mejoras-dirigidas-plan-v4.md"
ACCESS_DATE = "2026-12-01"  # day the AIP pages and the coastline file were read (docs/sources_phase7_airports.md)

WIND_AIRPORTS = cu.NEW_AIRPORTS  # the ten airports of the wind test
LEARN_END = pd.Timestamp("2025-01-01", tz="UTC")  # nothing at or after this instant is touched here


# =========================================================================== E3: site descriptors
FOG_TYPES = {  # plan 13.2 defaults
    "cuenca": ("LEMD", "LEDA", "LEVD", "LEZG", "LEGR", "LEZL"),
    "costa": ("LEMG", "LEJR", "LEBL", "LEPA", "LEAL", "LEVC", "LEBB", "LEIB"),
    "isla_relieve": ("GCLP", "GCTS", "GCXO"),
}
NE_COASTLINE = DATA_DIR / "naturalearth" / "ne_10m_coastline.geojson"
NE_COASTLINE_URL = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/v5.1.2/geojson/ne_10m_coastline.geojson"
BASIN_MIN_KM, COAST_MAX_KM = 30.0, 40.0  # sanity limits for the type check (basin far from, coast near the sea)
EARTH_KM = 6371.0088


def _dms_to_deg(s: str) -> float:
    """``411749N`` / ``0020442E`` (ddmmss / dddmmss) to decimal degrees."""
    hemi, body = s[-1], s[:-1]
    sec, minute, deg = float(body[-2:]), int(body[-4:-2]), int(body[:-4])
    v = deg + minute / 60 + sec / 3600
    return -v if hemi in "SW" else v


def aip_arp(icao: str, runways: dict | None = None) -> tuple[float, float]:
    """Aerodrome reference point of the AIP page (``arp_aip`` of ``runways_spain.json``), (lat, lon)."""
    rw = runways or json.loads(RUNWAYS_JSON.read_text())
    lat, lon = re.match(r"\s*(\d{6}[NS])\s+(\d{7}[EW])", rw["airports"][icao]["arp_aip"]).groups()
    return _dms_to_deg(lat), _dms_to_deg(lon)


def site_reference_points() -> dict[str, tuple[tuple[float, float], str]]:
    """``{icao: ((lat, lon), source)}`` for the 17 fog airports: the AIP ARP where the AIP page was saved
    (the new airports), otherwise the reference point used by the ensemble extraction
    (``awr.sources.dynamical_fog.FOG_SITES``).  LEZL keeps the ``FOG_SITES`` point (its ensemble grid point)."""
    from awr.sources import dynamical_fog as dfog

    rw = json.loads(RUNWAYS_JSON.read_text())
    out: dict[str, tuple[tuple[float, float], str]] = {}
    for icao in sum(FOG_TYPES.values(), ()):
        if icao in dfog.FOG_SITES:
            out[icao] = (dfog.FOG_SITES[icao], "awr.sources.dynamical_fog.FOG_SITES")
        else:
            out[icao] = (aip_arp(icao, rw), f"AIP AD 2 {icao} ARP (runways_spain.json arp_aip)")
    return out


def load_coastline(path: Path = NE_COASTLINE) -> list[np.ndarray]:
    """Lines of a Natural Earth coastline GeoJSON as arrays of (lon, lat)."""
    gj = json.loads(Path(path).read_text())
    lines: list[np.ndarray] = []
    for f in gj["features"]:
        g = f["geometry"]
        if g["type"] == "LineString":
            lines.append(np.asarray(g["coordinates"], float)[:, :2])
        elif g["type"] == "MultiLineString":
            lines += [np.asarray(c, float)[:, :2] for c in g["coordinates"]]
    return lines


def _haversine_km(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = np.radians(lat1), np.radians(lat2)
    a = np.sin((p2 - p1) / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(np.radians(lon2 - lon1) / 2) ** 2
    return float(2 * EARTH_KM * np.arcsin(np.sqrt(a)))


def initial_bearing(lat1, lon1, lat2, lon2) -> float:
    """True initial great-circle bearing from point 1 to point 2, degrees in [0, 360)."""
    p1, p2, dl = np.radians(lat1), np.radians(lat2), np.radians(lon2 - lon1)
    y = np.sin(dl) * np.cos(p2)
    x = np.cos(p1) * np.sin(p2) - np.sin(p1) * np.cos(p2) * np.cos(dl)
    return float(np.degrees(np.arctan2(y, x)) % 360.0)


def nearest_coast_point(lat: float, lon: float, lines: list[np.ndarray], box_deg: float = 6.0):
    """(distance km, point lat, point lon) of the nearest point of the coastline polylines.

    Segments inside a +-``box_deg`` window are projected on the plane tangent at the airport (equirectangular);
    the winner is re-measured on the sphere.  The window grows until a segment is found (or covers the globe)."""
    k = np.pi / 180.0 * EARTH_KM
    best = (np.inf, lat, lon)
    while not np.isfinite(best[0]) and box_deg < 200:
        for ln in lines:
            dlon = (ln[:, 0] - lon + 180.0) % 360.0 - 180.0
            sel = (np.abs(ln[:, 1] - lat) <= box_deg) & (np.abs(dlon) <= box_deg / max(np.cos(np.radians(lat)), 0.2))
            if sel.sum() < 2 and not (sel[:-1] | sel[1:]).any():
                continue
            x = dlon * np.cos(np.radians(lat)) * k
            y = (ln[:, 1] - lat) * k
            p0, p1 = np.c_[x[:-1], y[:-1]], np.c_[x[1:], y[1:]]
            d = p1 - p0
            len2 = (d**2).sum(axis=1)
            with np.errstate(invalid="ignore", divide="ignore"):
                t = np.clip(np.where(len2 > 0, -(p0 * d).sum(axis=1) / len2, 0.0), 0.0, 1.0)
            q = p0 + d * t[:, None]
            dist = np.hypot(q[:, 0], q[:, 1])
            dist = np.where(sel[:-1] | sel[1:], dist, np.inf)
            i = int(np.argmin(dist))
            if dist[i] < best[0]:
                qlat = lat + q[i, 1] / k
                qlon = lon + q[i, 0] / (k * np.cos(np.radians(lat)))
                best = (float(dist[i]), float(qlat), float(qlon))
        box_deg *= 2
    dist = _haversine_km(lat, lon, best[1], best[2])
    return dist, best[1], best[2]


def sea_bearing_deg(lat: float, lon: float, lines: list[np.ndarray]) -> tuple[float, float]:
    """(true bearing from the point to the nearest coast point, distance km), bearing unrounded."""
    dist, qlat, qlon = nearest_coast_point(lat, lon, lines)
    return initial_bearing(lat, lon, qlat, qlon), dist


def build_site_descriptors(coast_path: Path = NE_COASTLINE) -> pd.DataFrame:
    """E3.  The plan's defaults (types) are checked against the distance to the coast; the bearing towards the
    sea is the true bearing to the nearest point of the Natural Earth 1:10 m coastline, rounded to 10 degrees,
    empty for basin airports."""
    from awr.custody import sha256_file

    lines = load_coastline(coast_path)
    sha = sha256_file(coast_path)
    rows = []
    for tipo, icaos in FOG_TYPES.items():
        for icao in icaos:
            (lat, lon), src = site_reference_points()[icao]
            brg, dist = sea_bearing_deg(lat, lon, lines)
            ok = dist >= BASIN_MIN_KM if tipo == "cuenca" else dist <= COAST_MAX_KM
            rumbo = "" if tipo == "cuenca" else int(round(brg / 10.0) * 10) % 360
            rows.append(
                {
                    "icao": icao,
                    "tipo": tipo,
                    "rumbo_mar_deg": rumbo,
                    "fuente": f"Natural Earth ne_10m_coastline v5.1.2 (sha256 {sha[:16]}), {NE_COASTLINE_URL}; "
                    f"punto de referencia {lat:.5f},{lon:.5f} de {src}; leído {ACCESS_DATE}",
                    "método": (
                        f"tipo del valor por defecto del plan 13.2, "
                        f"{'confirmado' if ok else 'REVISAR'}: distancia a la costa {dist:.1f} km "
                        f"(cuenca >= {BASIN_MIN_KM:.0f}, costa e isla <= {COAST_MAX_KM:.0f}); rumbo verdadero "
                        f"{'sin definir (cuenca)' if tipo == 'cuenca' else f'{brg:.1f} grados al punto más cercano de la línea de costa, redondeado a 10'}"
                    ),
                }
            )
    return pd.DataFrame(rows, columns=["icao", "tipo", "rumbo_mar_deg", "fuente", "método"])


# =========================================================================== E4: effective wind event
# Plan 4.1 (table), 4.2 (formulas), 4.3 (reserve).  Bearings of the table, checked against the JSON.
PLAN_BEARINGS = {  # (icao, config) -> true bearings of the plan's table, rounded as printed there
    ("LEBL", "dia"): (245.6,),
    ("LEPA", "unica"): (238.6,),
    ("LEIB", "unica"): (242.1,),
}
BEARING_TOL_DEG = 0.1
AIP_EVENTS = {  # icao -> (id, ends, crosswind limit or None, tailwind limit, local window or None)
    "LEBL": ("aip_lebl_dia", ("24L", "24R"), 20.0, 10.0, (7, 23)),
    "LEPA": ("aip_lepa_cola", ("24L", "24R"), None, 10.0, None),
    "LEIB": ("aip_leib_cola", ("24",), None, 5.0, None),
}
TIPO_AIP = {"LEBL": "A", "LEPA": "A_cola", "LEIB": "A_cola"}  # everything else: B
CHAIN_COMMON = (("comun_20_10", 20.0), ("comun_15_10", 15.0))
COMMON_TW_KT = 10.0
MIN_HOURS_EACH, MIN_WEEKS_EVENT = 20, 10  # plan 4.3
WINDOW_H, MIN_REPORTS = 3, 4  # plan 4.2, observation: (t - 3 h, t], at least 4 reports
WEEK_ANCHOR = pd.Timestamp("2020-10-01", tz="UTC")  # 7-day blocks, anchored at the start of the learning period
WIND_LEADS = tuple(range(9, 73, 3))
MIN_MEMBER_FRAC = 0.5  # as ``awr.fog.ensemble_night_features``: a run needs half of its members


def runway_ends(icao: str, runways: dict | None = None) -> pd.DataFrame:
    """Runway ends of an airport (designator, true bearing, usable for landing) from ``runways_spain.json``.
    An end is unusable only if the AIP remark says ``Not available for landing`` (today: LEBL 20)."""
    rw = runways or json.loads(RUNWAYS_JSON.read_text())
    rows = []
    for e in rw["airports"][icao]["ad_2_12"]["ends"]:
        blocked = any(re.search(r"not available for landing", r, re.I) for r in e.get("remarks", []))
        rows.append({"designator": e["designator"], "bearing": float(e["true_bearing_deg"]), "usable": not blocked})
    return pd.DataFrame(rows)


def check_plan_bearings(runways: dict | None = None) -> dict[str, float]:
    """The JSON rules; the plan's table must agree within 0.1 degrees or the audit stops (plan 4.1)."""
    out = {}
    for (icao, _), brgs in PLAN_BEARINGS.items():
        ends = runway_ends(icao, runways).set_index("designator")["bearing"]
        for d in AIP_EVENTS[icao][1]:
            for b in brgs:
                diff = abs(float(ends[d]) - b)
                out[f"{icao} {d}"] = diff
                if diff > BEARING_TOL_DEG:
                    raise ValueError(f"{icao} {d}: JSON bearing {ends[d]} differs from the plan's {b} by {diff:.2f}")
    return out


def _components(g, d, bearings, vrb):
    """Per report x per end: crosswind |.| and tailwind (kt) of gust speed ``g`` from direction ``d``;
    variable or missing direction gives xw = tw = g on every end (conservative, plan 4.2)."""
    g = np.asarray(g, float)[:, None]
    dd = np.where(np.isfinite(d), d, 0.0)[:, None]
    hw, xw = wind_components(g, dd, np.asarray(bearings, float)[None, :])
    tw = np.maximum(-hw, 0.0)
    v = np.asarray(vrb, bool)[:, None]
    return np.where(v, g, xw), np.where(v, g, tw)


def report_indicator_aip(g, d, vrb, bearings, xw_limit, tw_limit) -> np.ndarray:
    """AIP criterion: (max xw > xw_limit) or (max tw > tw_limit); the crosswind part only where the AIP gives a limit."""
    xw, tw = _components(g, d, bearings, vrb)
    ev = tw.max(axis=1) > tw_limit
    if xw_limit is not None:
        ev = ev | (xw.max(axis=1) > xw_limit)
    return ev


def report_indicator_common(g, d, vrb, bearings, xw_limit, tw_limit=COMMON_TW_KT) -> np.ndarray:
    """Common 20/10 (or 15/10): event when NO usable end has xw < xw_limit and tw < tw_limit at the same time."""
    xw, tw = _components(g, d, bearings, vrb)
    return ~((xw < xw_limit) & (tw < tw_limit)).any(axis=1)


def clean_reports(metar: pd.DataFrame) -> pd.DataFrame:
    """Reports as ``awr.crosswind.metar_quantities`` takes them: wind speed present, one report per instant
    (the last), sorted.  Gust speed g = max(gust, mean wind) (mean wind if no gust group)."""
    m = metar.loc[metar["sknt"].notna(), ["valid", "drct", "sknt", "gust", "is_vrb"]].copy()
    m = m.drop_duplicates("valid", keep="last").sort_values("valid").reset_index(drop=True)
    spd = m["sknt"].to_numpy(float)
    m["g"] = np.fmax(m["gust"].to_numpy(float), spd)
    m["vrb"] = m["is_vrb"].to_numpy(bool) | ~np.isfinite(m["drct"].to_numpy(float))
    return m


def window_labels(reports: pd.DataFrame, indicator: np.ndarray) -> pd.DataFrame:
    """Observed label at each 3-hourly valid time t: 1 if any report of (t - 3 h, t] has indicator 1, 0 if
    none, missing if the window has fewer than 4 reports (``awr.crosswind.observed_series`` rule)."""
    wend = reports["valid"].dt.ceil(f"{WINDOW_H}h")
    g = pd.DataFrame({"wend": wend, "ev": np.asarray(indicator, float)}).groupby("wend")["ev"].agg(["max", "size"])
    g["label"] = np.where(g["size"] >= MIN_REPORTS, g["max"], np.nan)
    return g[["label", "size"]].rename(columns={"size": "n_reports"})


def paired_wind_valid_times(reader: cu.DevReader, icao: str = "LEMD") -> pd.DatetimeIndex:
    """Valid times (3-hourly, before 2025-01-01) of the cases that exist for the IFS + GEFS pool: run day D at
    00 UTC, leads 9..72 h every 3 h, both models with u10, v10 and gust finite in at least half of their members.

    The calendar is read from the development ensemble files of the airport ``icao`` itself."""
    ok: dict[str, set[tuple[pd.Timestamp, int]]] = {}
    months = pd.period_range("2020-10", "2024-12", freq="M").strftime("%Y-%m")
    for model in ("ifs", "gefs"):
        good: set[tuple[pd.Timestamp, int]] = set()
        for mo in months:
            d = reader.ens(model, icao, mo)
            d = d[d["lead_h"].isin(WIND_LEADS)]
            fin = d[["u10", "v10", "gust"]].notna().all(axis=1)
            cnt = fin.groupby([d["init_time"], d["lead_h"]]).sum()
            need = MIN_MEMBER_FRAC * N_MEMBERS[model]
            good |= {(t, int(h)) for (t, h), n in cnt.items() if n >= need}
        ok[model] = good
    both = ok["ifs"] & ok["gefs"]
    valid = pd.DatetimeIndex(sorted({t + pd.Timedelta(hours=h) for t, h in both}))
    return valid[valid < LEARN_END]


def event_counts(label: pd.Series) -> dict:
    """Plan 4.3 counts on a label series indexed by valid time: distinct valid hours with and without event
    and 7-day blocks with an event / with cases and none."""
    lab = label.dropna()
    wk = ((lab.index - WEEK_ANCHOR) // pd.Timedelta(days=7)).to_numpy()
    ev = lab.to_numpy() > 0
    weeks_all = set(wk.tolist())
    weeks_ev = set(wk[ev].tolist())
    return {
        "horas_con": int(ev.sum()),
        "horas_sin": int((~ev).sum()),
        "semanas_con": len(weeks_ev),
        "semanas_sin": len(weeks_all - weeks_ev),
    }


def passes_reserve(c: dict) -> bool:
    return c["horas_con"] >= MIN_HOURS_EACH and c["horas_sin"] >= MIN_HOURS_EACH and c["semanas_con"] >= MIN_WEEKS_EVENT


def chain_steps(icao: str, runways: dict | None = None) -> list[tuple[str, str, callable]]:
    """The reserve chain of plan 4.3 for one airport: ``[(escalon, evento_id, f(reports) -> indicator)]`` in
    order aip -> 20_10 -> 15_10.  ``f`` returns the per-report indicator; the LEBL local window is applied on
    the valid time by :func:`event_label_series`."""
    ends = runway_ends(icao, runways)
    steps = []
    if icao in AIP_EVENTS:
        eid, names, xwl, twl, _ = AIP_EVENTS[icao]
        brg = ends.set_index("designator").loc[list(names), "bearing"].to_numpy()
        steps.append(("aip", eid, lambda r, b=brg, x=xwl, t=twl: report_indicator_aip(r["g"], r["drct"], r["vrb"], b, x, t)))
    usable = ends[ends["usable"]]["bearing"].to_numpy()
    for eid, xwl in CHAIN_COMMON:
        steps.append(("20_10" if xwl == 20.0 else "15_10", eid,
                      lambda r, b=usable, x=xwl: report_indicator_common(r["g"], r["drct"].to_numpy(float), r["vrb"], b, x)))
    return steps


def event_label_series(icao: str, escalon: str, reports: pd.DataFrame, step, valid: pd.DatetimeIndex) -> pd.Series:
    """Label at the valid times ``valid`` for one step of the chain, with the local window of LEBL's day event."""
    lab = window_labels(reports, step(reports))["label"].reindex(valid)
    if escalon == "aip" and icao in AIP_EVENTS and AIP_EVENTS[icao][4] is not None:
        lo, hi = AIP_EVENTS[icao][4]
        h = valid.tz_convert("Europe/Madrid").hour
        lab = lab.where((h >= lo) & (h < hi))
    return lab


def assign_events(
    reader: cu.DevReader | None = None,
    airports=WIND_AIRPORTS,
    valid: pd.DatetimeIndex | None = None,
    reports_by_airport: dict[str, pd.DataFrame] | None = None,
    runways: dict | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """E4 and its detail: the chain of plan 4.3 for each airport on the learning set.

    Returns ``(event_assignment, detail)``; ``detail`` has one row per airport and tested step."""
    reader = reader or cu.DevReader()
    rows, det = [], []
    for icao in airports:
        valid_a = valid if valid is not None else paired_wind_valid_times(reader, icao)  # the airport's own IFS + GEFS calendar
        rep = clean_reports(reports_by_airport[icao] if reports_by_airport else reader.metar(icao))
        if (rep["valid"] >= LEARN_END).any():
            raise cu.CustodyError(f"{icao}: reports at or after {LEARN_END} reached the audit")
        chosen = None
        for esc, eid, step in chain_steps(icao, runways):
            c = event_counts(event_label_series(icao, esc, rep, step, valid_a))
            ok = passes_reserve(c)
            det.append({"icao": icao, "escalón": esc, "evento": eid, **c, "pasa": ok})
            if ok and chosen is None:
                chosen = (esc, eid, c)
                break
            last = (esc, eid, c)
        esc, eid, c = chosen if chosen else ("nr", "nr", last[2])
        rows.append({"icao": icao, "tipo_aip": TIPO_AIP.get(icao, "B"), "evento_efectivo": eid, "escalón": esc, **c})
    cols = ["icao", "tipo_aip", "evento_efectivo", "escalón", "horas_con", "horas_sin", "semanas_con", "semanas_sin"]
    return pd.DataFrame(rows, columns=cols), pd.DataFrame(det)


# =========================================================================== E5: AIP LVP criteria
AIP_PAGE_DIR = DATA_DIR / "phase7" / "sources" / "aip"
LVP_CRITERIA = {  # verbatim segments of the saved AD 2 pages, separated by " || " (table cells by " | ")
    "LEBL": (
        "Low Visibility Procedures (LVP) in the manoeuvring area shall be applied when any of the following weather conditions exist: || "
        "RWY in use for ARR | RVR in any transmissometer of that RWY | Cloud ceiling || "
        "24R | 600 m or below | 250 ft (75 m) or below || "
        "24L | 800 m or below | 250 ft (75 m) or below || "
        "06L or 06R | 650 m or below | 300 ft (90 m) or below"
    ),
    "LEPA": (
        "In any case, LVP are active in the manoeuvring area when RVR is equal to or lower than 550 m and in apron when RVR is lower than 400 m."
    ),
    "LEAL": (
        "Low Visibility Procedures (LVP) will be applied when: || Runway visual range (RVR) is 550 m or below, or || "
        "The general visibility in the movement area is 800 m or below (only in the event that all the visibility measuring systems are out of service)."
    ),
    "GCXO": (
        "In addition to the general procedures, Low Visibility Procedures (LVP) shall be applied when the RVR value of any transmissometer "
        "is lower than 800 m or the general visibility (VVVV) is lower than 800 m when all the transmissometer are out of service."
    ),
    "LEVC": (
        "Low Visibility Procedures (LVP) for take-off will be applied in the following cases: || "
        "When the minimum weather conditions established below are defined in terms of: || "
        "RWY visual range (RVR) for RWY 12 and 30, or || "
        "general visibility in the movement area, for RWY 12 and 30 when anyone of them is 550 m or below, and not below 350 m, "
        "in this case all take-offs will be cancelled."
    ),
    "LEBB": (
        "Low visibility procedures (LVP) shall be applied, when: || "
        "runway visual range (RVR) measurement of any transmissometers is lower than 550 m, or || "
        "visibility is lower than 800 m when transmissometers are out of service."
    ),
    "LEIB": (
        "Ground Low Visibility Procedures (LVP) will be applied whenever meteorological minima reach the following values: || "
        "Runway Visual Range (RVR) for both runways (the most adverse value will always be used) equal or lower than 550 m. || "
        "In case all RVR equipment fails, horizontal visibility in the manoeuvring area equal or lower than 800 m."
    ),
}
# GCLP and GCTS: the AIP says "Low Visibility Procedures (LVP) are not available" (a standstill procedure, PPOAM,
# by RVR < 550 m exists but it is not an LVP); LEZL: the page has no activation criterion.  No row for them.
LVP_ABSENT = ("GCLP", "GCTS", "LEZL")


def aip_text(page_html: str) -> str:
    """Visible text of a saved AIP page (scripts and styles dropped, tags to spaces, entities decoded)."""
    t = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", page_html, flags=re.S | re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"\s+", " ", html.unescape(t)).strip()


def _norm(s: str) -> str:
    """Comparison form: lower case, anything that is not a letter or digit collapsed to one space."""
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def literal_in_page(literal: str, page_html: str) -> bool:
    """Every ``||`` segment of ``literal`` appears verbatim (up to spacing and punctuation) in the page."""
    text = _norm(aip_text(page_html))
    return all(_norm(seg) in text for seg in literal.split("||") if _norm(seg))


def build_aip_lvp(page_dir: Path = AIP_PAGE_DIR, runways: dict | None = None, check: bool = True) -> pd.DataFrame:
    """E5.  Only the airports whose saved AIP page states an LVP activation criterion; each literal is checked
    against the saved page and the page against the SHA-256 recorded in ``runways_spain.json``."""
    from awr.custody import sha256_file

    rw = runways or json.loads(RUNWAYS_JSON.read_text())
    rows = []
    for icao, lit in LVP_CRITERIA.items():
        info = rw["airports"][icao]
        page = Path(page_dir) / f"{icao}_AD2_en.html"
        if check:
            if sha256_file(page) != info["aip_page_sha256"]:
                raise ValueError(f"{icao}: the saved AIP page does not match runways_spain.json")
            if not literal_in_page(lit, page.read_text(encoding="utf-8", errors="replace")):
                raise ValueError(f"{icao}: the LVP literal is not in the saved AIP page")
        rows.append(
            {
                "icao": icao,
                "criterio_literal": lit,
                "fuente": f"{info['aip_page']} ({info['aip_page_wef']}), section 'LOW VISIBILITY PROCEDURES (LVP)'; "
                f"page sha256 {info['aip_page_sha256'][:16]}",
                "fecha_de_acceso": ACCESS_DATE,
            }
        )
    return pd.DataFrame(rows, columns=["icao", "criterio_literal", "fuente", "fecha_de_acceso"])


# =========================================================================== E7: fit inventory
ORIGINS = 3  # rolling origins / grids of plan 6.1 (surface) and 7.3 (upper air)
STAGES_N = 3  # nested fog stages V1500, V800, V550 (awr.fog_models.STAGES)
RIDGE_UPPER = (1e-4, 1e-3, 1e-2, 1e-1)  # plan 7.3, I1 (and the other ridge candidates)
I4_DECAY = (1e-3, 1e-2)


def build_fit_inventory() -> pd.DataFrame:
    """E7: evaluations of the grid and real trainings per candidate, from the sizes of ``fog_models.GRIDS``
    (plan 6.1) and the grids of plan 7.3, plus the final-refit rows of the surface (10 wind, 20 fog)."""
    nl, nh, nm = len(GRIDS["logit"]), len(GRIDS["hgb"]), len(GRIDS["mlp"])
    g_logit = f"GRIDS['logit'] {nl} valores de l2 x {ORIGINS} rejillas"
    g_hgb = f"GRIDS['hgb'] {nh} configuraciones x {ORIGINS} rejillas"
    g_mlp = f"GRIDS['mlp'] {nm} configuraciones x {ORIGINS} rejillas"
    rows: list[dict] = []

    def add(cand, learner, grid, seeds, ev, tr):
        rows.append({"candidato": cand, "aprendiz": learner, "rejilla": grid, "semillas": seeds,
                     "evaluaciones": ev, "entrenamientos": tr})

    for c in ("V1", "V2", "V3", "V4"):
        add(c, "logística ridge (DeviationDesign)", g_logit, 1, ORIGINS * nl, ORIGINS * nl)
    add("V5", "HistGradientBoostingClassifier", g_hgb, 1, ORIGINS * nh, ORIGINS * nh)
    add("V6", "FogNet, una cabeza binaria", g_mlp, N_SEEDS, ORIGINS * nm, ORIGINS * nm * N_SEEDS)
    add("V8", "media a partes iguales de los dos mejores de V1 y V6", "sin rejilla", 0, 0, 0)
    for c in ("N1", "N2", "N3", "N4"):
        add(c, "etapas logísticas (V1500, V800, V550)", g_logit, 1, ORIGINS * nl, ORIGINS * nl * STAGES_N)
    add("N5", "etapas de boosting", g_hgb, 1, ORIGINS * nh, ORIGINS * nh * STAGES_N)
    add("N6", "FogNet, tres cabezas", g_mlp, N_SEEDS, ORIGINS * nm, ORIGINS * nm * N_SEEDS)
    add("N7", "media a partes iguales de los dos mejores de N1 y N6", "sin rejilla", 0, 0, 0)
    # final refits (plan 6.1: 10 for wind, 20 for fog), one per surface learner configuration
    for c in ("V1", "V2", "V3", "V4", "V5"):
        add(f"{c}[ajuste_final]", "reajuste 2020-2024 con la configuración elegida", "una configuración", 1, 0, 1)
    add("V6[ajuste_final]", "reajuste 2020-2024 con la configuración elegida", "una configuración", N_SEEDS, 0, N_SEEDS)
    for c in ("N1", "N2", "N3", "N4", "N5"):
        add(f"{c}[ajuste_final]", "reajuste 2020-2024 con la configuración elegida", "una configuración", 1, 0, STAGES_N)
    add("N6[ajuste_final]", "reajuste 2020-2024 con la configuración elegida", "una configuración", N_SEEDS, 0, N_SEEDS)
    # upper air (plan 7.3): ridge l2 in RIDGE_UPPER x 3 origins; boosting GRIDS['hgb'] x 3; I4 two decays x 3 x 5 seeds
    r_grid = f"l2 en {{1e-4, 1e-3, 1e-2, 1e-1}} ({len(RIDGE_UPPER)}) x {ORIGINS} orígenes"
    h_grid = f"GRIDS['hgb'] {nh} configuraciones x {ORIGINS} orígenes"
    for c, who in (("I1", "logística ridge"), ("I2", "logística ridge (DeviationDesign por región)"),
                   ("U1", "logística ridge"), ("U2", "logística ridge"), ("U3", "logística ridge"),
                   ("E1", "logística ridge")):
        add(c, who, r_grid, 1, len(RIDGE_UPPER) * ORIGINS, len(RIDGE_UPPER) * ORIGINS)
    add("I3", "HistGradientBoostingClassifier", h_grid, 1, nh * ORIGINS, nh * ORIGINS)
    add("E2", "HistGradientBoostingClassifier", h_grid, 1, nh * ORIGINS, nh * ORIGINS)
    add("I4", "red por miembros (phi 16 -> media y máximo -> rho 16)",
        f"weight_decay en {{1e-3, 1e-2}} ({len(I4_DECAY)}) x {ORIGINS} orígenes", N_SEEDS,
        len(I4_DECAY) * ORIGINS, len(I4_DECAY) * ORIGINS * N_SEEDS)
    add("I6", "media a partes iguales de A1 y los dos mejores de I1 e I4", "sin rejilla", 0, 0, 0)
    return pd.DataFrame(rows, columns=["candidato", "aprendiz", "rejilla", "semillas", "evaluaciones", "entrenamientos"])


def inventory_totals(inv: pd.DataFrame) -> dict[str, tuple[int, int]]:
    """(evaluations, trainings) of the surface groups, to compare with plan 6.1: wind 159/267 (+10 final),
    fog 159/531 (+20 final)."""
    c = inv["candidato"]
    fin = c.str.endswith("[ajuste_final]")
    wind = c.str.startswith("V")
    fog = c.str.startswith("N")
    out = {}
    for name, m in (("viento", wind), ("niebla", fog)):
        out[name] = (int(inv.loc[m & ~fin, "evaluaciones"].sum()), int(inv.loc[m & ~fin, "entrenamientos"].sum()))
        out[f"{name}_final"] = (0, int(inv.loc[m & fin, "entrenamientos"].sum()))
    return out

"""Runway geometry and crosswind limits for LEMD and LEMG (phase 1: crosswind).

All wind directions are degrees TRUE (as in METAR/ATIS), so every computation uses
the TRUE runway bearing, never the magnetic one.

Provenance (accessed 2026-11-30; full tables in docs/sources_phase1.md):

* Runway data: ENAIRE AIP Espana, AD 2-LEMD and AD 2-LEMG, item AD 2.12
  "Runway physical characteristics" (WEF 26-NOV-26), English HTML:
    https://aip.enaire.es/AIP/contenido_AIP/AD/AD2/LEMD/LE_AD_2_LEMD_en.html
    https://aip.enaire.es/AIP/contenido_AIP/AD/AD2/LEMG/LE_AD_2_LEMG_en.html
  The AIP lists "GEO" (true) and "MAG" bearings, the threshold position (THR PSN,
  displaced threshold where applicable) and the runway length (DIM, metres).
* OurAirports runways.csv differs from the AIP by 1.2-2.2 deg in true bearing
  (LEMD 14/32: +2.0; 18/36: +1.2/+2.2; LEMG 12/30 and 13/31: +1.4), so it is NOT
  used for bearings here.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class RunwayEnd:
    """One runway direction.

    ``role`` is the AIP usage: "A" arrivals only, "D" departures only, "AD" both.
    ``thr_displaced_m`` is the displacement of the published threshold (0 if none).
    """

    designator: str
    true_bearing_deg: float
    mag_bearing_deg: float | None
    lat: float
    lon: float
    length_m: float
    role: str = "AD"
    thr_displaced_m: float = 0.0


def _dms(s: str) -> float:
    """Parse an AIP coordinate such as '402941.71N' / '0033328.33W' to decimal degrees."""
    hemi, body = s[-1], s[:-1]
    dot = body.find(".")
    dot = len(body) if dot < 0 else dot
    sec = float(body[dot - 2 :])
    minute = int(body[dot - 4 : dot - 2])
    deg = int(body[: dot - 4])
    value = deg + minute / 60.0 + sec / 3600.0
    return -value if hemi in "SW" else value


def _end(des, geo, mag, lat, lon, length, role="AD", displaced=0.0) -> RunwayEnd:
    return RunwayEnd(des, geo, mag, _dms(lat), _dms(lon), float(length), role, float(displaced))


# --- LEMD Adolfo Suarez Madrid-Barajas -------------------------------------------------
# AIP AD 2-LEMD item 12. Role per AIP remarks (7) "not available for take-off" and
# (8) "not available for landing"; consistent with the AD 2.20 preferential
# configurations (north: arr 32L/32R, dep 36L/36R; south: arr 18L/18R, dep 14L/14R).
# Thresholds of 32R/32L/18L/18R are displaced (500/928/500/814 m, remarks 1-4).
# Length = DIM of the runway (same for both ends).
# --- LEMG Malaga-Costa del Sol ---------------------------------------------------------
# AIP AD 2-LEMG item 12. 12 not available for take-off, 30 not available for landing
# (30 has a 340 x 45 m starter extension before the threshold, take-off only).
# AD 2.20 runway configuration: south (preferential) arr 12 / dep 13 (or 13/13);
# north arr 31 / dep 30 (or 31/31).
RUNWAYS: dict[str, list[RunwayEnd]] = {
    "LEMD": [
        _end("14L", 142.21, 143, "402941.71N", "0033328.33W", 3500, "D"),
        _end("32R", 322.22, 323, "402824.85N", "0033210.30W", 3500, "A", 500),
        _end("14R", 142.20, 143, "402905.50N", "0033433.64W", 3988, "D"),
        _end("32L", 322.21, 323, "402747.10N", "0033314.02W", 3988, "A", 928),
        _end("18L", 179.76, 180, "403141.22N", "0033333.68W", 3500, "A", 500),
        _end("36R", 359.76, 360, "403003.97N", "0033333.15W", 3500, "D"),
        _end("18R", 179.76, 180, "403122.40N", "0033429.27W", 4179, "A", 814),
        _end("36L", 359.76, 360, "402933.32N", "0033428.64W", 4179, "D"),
    ],
    "LEMG": [
        _end("12", 117.57, 117, "364127.79N", "0043028.07W", 2749, "A"),
        _end("30", 297.58, 297, "364046.49N", "0042849.89W", 2749, "D"),
        _end("13", 131.56, 131, "364104.35N", "0043045.32W", 3198),
        _end("31", 311.58, 311, "363955.49N", "0042908.94W", 3198),
    ],
}

# --- Limits and criteria ------------------------------------------------------------------
# Every entry carries its source. "type": primary = regulator / manufacturer / AIP text;
# secondary = research lab, safety foundation or union quoting a primary document;
# manufacturer_copy = manufacturer manual hosted by a third party. Values are knots.
# Not verified (left out on purpose): A320 take-off demonstrated crosswind (only forum
# posts were found), any A320 / 737 tailwind AFM limit, the 737 MAX demonstrated value.
_B737_FCTM = (
    "Boeing 737 Flight Crew Training Manual FCT 737 (TM) Rev 15, 30-Jun-2016, "
    "https://aviationtricks.com/wp-content/uploads/2025/03/B737_FCTM-1.pdf (third-party copy)"
)
LIMITS: dict[str, dict] = {
    "a320_demonstrated_crosswind_landing_kt": {
        "value": 33,
        "gust_max_kt": 38,
        "conditions": "A320 landing, 'maximum crosswind demonstrated for landing', "
        "FCOM/OM value 33 kt gusting up to 38 kt; not defined as a limit in the OM "
        "(BFU finding)",
        "source": "Flight Safety Foundation summary of BFU report 5X003-0/08 (A320 D-AIQP, "
        "Hamburg, 2008-03-01), https://flightsafety.org/?p=2113",
        "type": "secondary",
        "accessed": "2026-11-30",
    },
    "a319_demonstrated_crosswind_incl_gust_kt": {
        "value": 38,
        "conditions": "A319 maximum lateral wind component demonstrated by Airbus, "
        "including gusts, expressed in ground wind speed",
        "source": "BEA report f-hs111213 (A319 F-GRHS, 2011-12-13, Mar 2017), footnote 4, "
        "https://bea.aero/fileadmin/uploads/tx_elydbrapports/f-hs111213.en.pdf",
        "type": "primary_investigator",
        "accessed": "2026-11-30",
    },
    "b737_demonstrated_crosswind_to_ldg_kt": {
        "value": 36,
        "conditions": "Boeing 'typical' AFM statement: max demonstrated crosswind for "
        "take-off and landing 36 kt at 10 m, not limiting on a dry runway all engines "
        "operating (AFM D631A001 section 4 page 9, as shown by Boeing's chief test pilot)",
        "source": "Boeing 'Crosswind Guidelines' (Capt. J. Cashman), slide 3, "
        "https://www.leonardo-in-flight.nl/PDF/Boeing%20Crosswind_Guidelines.pdf",
        "type": "manufacturer_copy",
        "accessed": "2026-11-30",
    },
    "b737_400_demonstrated_crosswind_to_ldg_kt": {
        "value": 35,
        "conditions": "B737-400 AFM wording: 35 kt reported wind at 10 m, not considered "
        "limiting on a dry runway, all engines operating; gust treatment unstated",
        "source": "NLR-TP-2006-324, G.W.H. van Es, sect. 3, "
        "https://reports.nlr.nl/bitstream/handle/10921/343/TP-2006-324.pdf?sequence=1",
        "type": "secondary",
        "accessed": "2026-11-30",
    },
    # Boeing FCTM crosswind guidelines by Runway Condition Code (RCC, TALPA/GRF).
    "b737_fctm_takeoff_crosswind_by_rcc_kt": {
        "value": {6: 36, 5: 25, 4: 22, 3: 20, 2: 15, 1: 13},
        "conditions": "737-600 to 737-900ER table: RCC 6 dry = 36 kt (34 kt with "
        "winglets). Steady wind, no gust; 10 m height; RCC 0 (nil) has no value",
        "source": _B737_FCTM + ", p. 3.19",
        "type": "manufacturer_copy",
        "accessed": "2026-11-30",
    },
    "b737_fctm_landing_crosswind_by_rcc_kt": {
        "value": {6: 40, 5: 40, 4: 35, 3: 25, 2: 17, 1: 15},
        "conditions": "Steady wind, no gust; winds at 10 m; runways >= 45 m wide; subtract "
        "5 kt on wet/contaminated runways if asymmetric reverse thrust is used; "
        "sideslip-only landings are advised only up to 17/20/23 kt (flaps 15/30/40)",
        "source": _B737_FCTM + ", p. 6.55",
        "type": "manufacturer_copy",
        "accessed": "2026-11-30",
    },
    # Airbus: maximum recommended crosswind, contaminated runway (typical).
    "airbus_max_recommended_crosswind_by_braking_kt": {
        "value": {"good_5": "max demonstrated", "good_medium_4": 30, "medium_3": 25,
                  "medium_poor_2": 20, "poor_1": 15, "unreliable_9": 5},
        "conditions": "Airbus 'typical' table; computed not flight-tested, adjusted "
        "conservatively; max demonstrated crosswind applies only to dry or wet runway",
        "source": "Airbus FOBN Landing Techniques - Crosswind Landings, FLT_OPS-LAND-SEQ 05 "
        "Rev 03 Mar 2008, Table 1, https://skybrary.aero/sites/default/files/bookshelf/179.pdf",
        "type": "primary_manufacturer",
        "accessed": "2026-11-30",
    },
    "cs25_237_demonstrated_crosswind_min_kt": {
        "value": 20,
        "conditions": "Certification: 90 deg crosswind demonstrated safe for take-off and "
        "landing on DRY runways, at least 20 kt or 0.2 VS0 whichever is greater, but "
        "need not exceed 25 kt, wind at 10 m. Establishes a demonstrated value, not a limit",
        "source": "14 CFR / CS-25.237 as reproduced in NLR-TP-2006-324 sect. 2, "
        "https://reports.nlr.nl/bitstream/handle/10921/343/TP-2006-324.pdf?sequence=1",
        "type": "secondary",
        "accessed": "2026-11-30",
    },
    "cert_tailwind_kt": {
        "value": 10,
        "conditions": "FAR/JAR 25 aircraft are approved for tailwind up to 10 kt without "
        "specific flight tests (origin: CAR release 60-14, 1960)",
        "source": "NLR-TP-2001-003, van Es & Karwal, sect. 2.2, "
        "https://reports.nlr.nl/bitstream/handle/10921/738/TP-2001-003.pdf",
        "type": "secondary",
        "accessed": "2026-11-30",
    },
    "icao_noise_preferential_runway": {
        "crosswind_kt": 15,
        "tailwind_kt": 5,
        "conditions": "Noise abatement should not decide runway nomination when crosswind "
        "(incl. gusts) exceeds 15 kt or tailwind (incl. gusts) exceeds 5 kt. Text is "
        "PANS-OPS Doc 8168 (older edition) reproduced by NLR; IFALPA 25POS28 says the "
        "5/15 kt criteria are in PANS-ATM Doc 4444 (current edition not retrieved)",
        "source": "NLR-TP-2001-003 Appendix A, https://reports.nlr.nl/bitstream/handle/"
        "10921/738/TP-2001-003.pdf ; IFALPA 25POS28 (2025-11-14), sect. E, "
        "https://ifalpa.org/media/4306/25pos28-tailwind-operations.pdf",
        "type": "secondary",
        "accessed": "2026-11-30",
    },
    "faa_order_8400_9_runway_use": {
        "dry": {"crosswind_kt": 20, "tailwind_kt": 5, "tailwind_with_anemometer_kt": 7},
        "not_dry": {"crosswind_kt": 15, "tailwind_kt": 0},
        "conditions": "US runway-use programs, gusts included in crosswind",
        "source": "FAA Order 8400.9 sect. 7 as reproduced in NLR-TP-2001-003 Appendix C",
        "type": "secondary",
        "accessed": "2026-11-30",
    },
    "icao_annex14_max_crosswind_kt": {
        "value": {"ARFL>=1500m": 20, "ARFL>=1500m_poor_braking": 13,
                  "ARFL 1200-1500m": 13, "ARFL<1200m": 10},
        "conditions": "Recommendation for runway orientation / 95 % usability factor "
        "(3.1.1); landing or take-off normally precluded above these crosswinds",
        "source": "ICAO Annex 14 Vol I, 9th ed. July 2022, 3.1.3, "
        "https://www.bazl.admin.ch/dam/en/sd-web/PzvzqQpFptul/an14_v1_cons.pdf",
        "type": "primary_regulator",
        "accessed": "2026-11-30",
    },
    "aip_lemd_lemg_preferential_config": {
        "tailwind_incl_gusts_kt": 10,
        "crosswind_incl_gusts_kt": 20,
        "tailwind_change_considered_from_kt": 7,
        "conditions": "ATC keeps the preferential configuration until wind components "
        "including gusts reach 10 kt tailwind and/or 20 kt crosswind; a change may be "
        "considered from 7 kt tailwind. LEMD also excepts reduced braking action, "
        "ceiling < 500 ft, visibility < 1.9 km, wind shear/storms",
        "source": "ENAIRE AIP AD 2-LEMD and AD 2-LEMG, AD 2.20 (preferential configurations / "
        "runway configuration), WEF 26-NOV-26, "
        "https://aip.enaire.es/AIP/contenido_AIP/AD/AD2/LEMD/LE_AD_2_LEMD_en.html",
        "type": "primary",
        "accessed": "2026-11-30",
    },
}


# --- Geometry ---------------------------------------------------------------------------
def wind_components(speed, dir_from_deg, runway_true_deg):
    """Return ``(headwind, crosswind_abs)`` in the units of ``speed``.

    Headwind is positive, tailwind negative. ``dir_from_deg`` is the direction the wind
    blows FROM (true, as in METAR); ``runway_true_deg`` the true bearing of the runway
    direction of travel. Accepts scalars or numpy-broadcastable arrays; NaN propagates.
    """
    angle = np.radians(np.asarray(dir_from_deg, dtype=float) - np.asarray(runway_true_deg, dtype=float))
    speed = np.asarray(speed, dtype=float)
    headwind = speed * np.cos(angle)
    crosswind = np.abs(speed * np.sin(angle))
    # Clean float noise so that exact 0 / exact ties behave predictably.
    headwind = np.where(np.abs(headwind) < 1e-12, 0.0, headwind)
    crosswind = np.where(crosswind < 1e-12, 0.0, crosswind)
    if headwind.ndim == 0:
        return float(headwind), float(crosswind)
    return headwind, crosswind


_TIE_KT = 0.05  # wind speeds are reported in whole knots; finer differences are noise


def best_runway_crosswind(speed, dir_from_deg, airport, max_tailwind=None, role=None):
    """Pick the runway end with the smallest crosswind.

    Ends whose crosswind is within 0.05 kt of the minimum are ties and the one with the
    larger headwind wins (the AIP bearings of opposite ends differ by only 0.01-0.02
    deg, so without a tolerance the tailwind end could win by noise). If
    ``max_tailwind`` is given, ends whose tailwind exceeds it are excluded. ``role``
    ("A" or "D") keeps only ends usable for arrivals or departures. Returns
    ``(crosswind_abs, designator)``; arrays in, arrays out. Where no end qualifies or
    the wind is not finite the result is ``(nan, "")``. With calm wind every end ties
    and the first listed end is returned.
    """
    ends = [e for e in RUNWAYS[airport] if role is None or role in e.role]
    if not ends:
        raise ValueError(f"no runway ends for airport={airport!r} role={role!r}")
    speed_a = np.asarray(speed, dtype=float)
    dir_a = np.asarray(dir_from_deg, dtype=float)
    shape = np.broadcast(speed_a, dir_a).shape
    hw = np.empty((len(ends),) + shape)
    xw = np.empty_like(hw)
    for i, e in enumerate(ends):
        h, x = wind_components(speed_a, dir_a, e.true_bearing_deg)
        hw[i], xw[i] = h, x
    eligible = np.ones_like(xw, dtype=bool)
    if max_tailwind is not None:
        eligible = -hw <= max_tailwind
    xw_e = np.where(eligible, xw, np.inf)
    xw_min = xw_e.min(axis=0)
    tied = eligible & (xw_e <= xw_min + _TIE_KT)
    idx = np.where(tied, hw, -np.inf).argmax(axis=0)  # first end wins exact ties
    best_xw = np.take_along_axis(xw, idx[None, ...], axis=0)[0]
    desig = np.array([e.designator for e in ends], dtype=object)[idx]
    bad = ~np.isfinite(xw_min) | ~np.isfinite(speed_a) | ~np.isfinite(dir_a)
    best_xw = np.where(bad, np.nan, best_xw)
    desig = np.where(bad, "", desig)
    if best_xw.ndim == 0:
        return float(best_xw), str(desig)
    return best_xw, desig

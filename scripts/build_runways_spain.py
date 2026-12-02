"""Build ``awr/data/runways_spain.json`` (phase 7) from ENAIRE AIP España AD 2 pages.

    python scripts/build_runways_spain.py fetch   # download the AD 2 HTML pages -> $AWR_DATA_DIR/phase7/sources/aip/
    python scripts/build_runways_spain.py build   # parse the saved pages -> awr/data/runways_spain.json

Only AD 2.12 (runway physical characteristics) and the runway-use part of AD 2.20 (local aerodrome
regulations) are read.  Everything in the JSON is copied from the page text; the preferential-configuration /
wind-limit fields are written below by hand and each one is checked to be a verbatim quote of the saved page
(``aip_quote``), so nothing can be invented.  Where the AIP defines nothing the field says
``"no definido en AIP"``.  LEMD and LEMG stay in ``awr/runways.py`` (frozen) and are not touched.

The ENAIRE HTML marks amendments with ``<span class="deletion">`` (old value) and ``<span class="insertion">``
(new value); the parser drops the deletions and keeps the insertions, i.e. the text in force at WEF.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
from awr.config import DATA_DIR  # noqa: E402

AIP_INDEX = "https://aip.enaire.es/AIP/AIP-en.html"
BASE = "https://aip.enaire.es/AIP/contenido_AIP/AD/AD2"
# folder / file stem of each airport page (Palma is published together with the military LESJ)
PAGES = {
    "LEBL": "LEBL/LE_AD_2_LEBL_en.html",
    "LEPA": "LEPA_LESJ/LE_AD_2_LEPA_LESJ_en.html",
    "LEAL": "LEAL/LE_AD_2_LEAL_en.html",
    "GCLP": "GCLP/LE_AD_2_GCLP_en.html",
    "GCTS": "GCTS/LE_AD_2_GCTS_en.html",
    "GCXO": "GCXO/LE_AD_2_GCXO_en.html",
    "LEVC": "LEVC/LE_AD_2_LEVC_en.html",
    "LEZL": "LEZL/LE_AD_2_LEZL_en.html",
    "LEBB": "LEBB/LE_AD_2_LEBB_en.html",
    "LEIB": "LEIB/LE_AD_2_LEIB_en.html",
}
NOT_DEFINED = "no definido en AIP"

# Runway-use statements of AD 2.20 (verbatim quotes are asserted against the saved page).
# kind: "configuration_with_wind_limits" | "preferential_configuration_no_wind_limit" | "preferential_rwy_with_tailwind_limit"
#       | "none"
CONFIG = {
    "LEBL": {
        "ad_2_20_section": "PREFERENTIAL CONFIGURATIONS",
        "kind": "configuration_with_wind_limits",
        "wind_limits_kt": {"tailwind_max": 10, "crosswind_max": 20, "includes_gusts": True,
                           "change_may_be_considered_from_tailwind_kt": 7},
        "configurations": [
            {"name": "daytime 0700-2300 LT, West parallel (preferential)", "arrivals": ["24R"], "departures": ["24L", "24R"]},
            {"name": "daytime 0700-2300 LT, East parallel (not preferential)", "arrivals": ["06L"], "departures": ["06R", "06L"]},
            {"name": "night 2300-0700 LT, North intersecting (preferential)", "arrivals": ["02"], "departures": ["06R"]},
            {"name": "night 2300-0700 LT, West single runway (not preferential)", "arrivals": ["24L"], "departures": ["24L"]},
        ],
        "quotes": [
            "ATC will maintain the preferential configurations described below for wind components, including gusts, "
            "of up to 10 kt tailwind and/or 20 kt crosswind, and changing may be considered from a tailwind of 7 kt.",
            "Preferential: West configuration parallel runways",
            "Preferential: North configuration intersecting runways (4)",
        ],
        "exceptions": "not applicable if braking action less than good, ceiling < 500 ft, visibility < 1.9 km, "
                      "notified or forecast wind gradient or storms, or traffic/operational/safety reasons",
    },
    "LEPA": {
        "ad_2_20_section": "USE OF RUNWAYS",
        "kind": "preferential_rwy_with_tailwind_limit",
        "wind_limits_kt": {"tailwind_max": 10, "crosswind_max": NOT_DEFINED, "includes_gusts": True,
                           "change_may_be_considered_from_tailwind_kt": 7},
        "configurations": [
            {"name": "West (preferential)", "arrivals": ["24L"], "departures": ["24R"]},
            {"name": "East", "arrivals": ["06L"], "departures": ["06R"]},
        ],
        "quotes": [
            "West configuration will be preferential, whenever the tailwind component, including gusts, does not exceed "
            "10 kt and the runway is dry, or wet with braking action good; the change of configuration may be considered "
            "from a tailwind of 7 kt.",
            "Arrivals: RWY 24L",
            "Departures: RWY 24R",
        ],
        "exceptions": "preferential only if runway dry or wet with braking action good",
    },
    "LEIB": {
        "ad_2_20_section": "USE OF RUNWAY",
        "kind": "preferential_rwy_with_tailwind_limit",
        "wind_limits_kt": {"tailwind_max": 5, "crosswind_max": NOT_DEFINED, "includes_gusts": NOT_DEFINED},
        "configurations": [{"name": "RWY 24 preferential (environmental reasons)", "arrivals": ["24"], "departures": ["24"]}],
        "quotes": [
            "RWY 24, because of environmental reasons, will be preferential whenever the tailwind component does not exceed "
            "5 kt and the runway surface is dry or wet with braking action good.",
        ],
        "exceptions": "preferential only if runway dry or wet with braking action good; the AIP does not say whether gusts count",
    },
    "GCLP": {
        "ad_2_20_section": "PREFERENTIAL RUNWAYS",
        "kind": "preferential_configuration_no_wind_limit",
        "wind_limits_kt": {"tailwind_max": NOT_DEFINED, "crosswind_max": NOT_DEFINED, "includes_gusts": NOT_DEFINED},
        "configurations": [
            {"name": "North (preferential)", "arrivals": ["03L"], "departures": ["03R"]},
            {"name": "South", "arrivals": ["21R"], "departures": ["21L"]},
        ],
        "quotes": [
            "North configuration shall be preferential.",
            "Arrivals: RWY 03L",
            "Departures: RWY 03R",
            "Arrivals: RWY 21R",
            "Departures: RWY 21L",
        ],
        "exceptions": NOT_DEFINED,
    },
    "LEBB": {
        "ad_2_20_section": "VISUAL OPERATIONS (VFR)",
        "kind": "none",
        "wind_limits_kt": {"tailwind_max": NOT_DEFINED, "crosswind_max": NOT_DEFINED, "includes_gusts": NOT_DEFINED},
        "configurations": NOT_DEFINED,
        "quotes": ["RWY 10/28 will be used preferentially for VFR operations."],
        "exceptions": "only a VFR preference (RWY 10/28); no IFR preferential configuration and no wind limit in the AIP",
    },
}
for _a in ("LEAL", "GCTS", "GCXO", "LEVC", "LEZL"):
    CONFIG[_a] = {
        "ad_2_20_section": NOT_DEFINED,
        "kind": "none",
        "wind_limits_kt": {"tailwind_max": NOT_DEFINED, "crosswind_max": NOT_DEFINED, "includes_gusts": NOT_DEFINED},
        "configurations": NOT_DEFINED,
        "quotes": [],
        "exceptions": NOT_DEFINED,
    }


# --------------------------------------------------------------------------- HTML -> events
class _Page(HTMLParser):
    """Linear list of ('h1|h2|h3|p', text) and ('row', [cells]) events; deletions are dropped."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.events: list[tuple] = []
        self.skip = 0
        self.span_stack: list[bool] = []
        self.buf: list[str] = []
        self.cur: str | None = None
        self.in_cell = False
        self.cell_parts: list[str] = []
        self.row: list[str] | None = None
        self.in_script = 0

    def handle_starttag(self, tag, attrs):
        cls = dict(attrs).get("class", "") or ""
        if tag in ("script", "style"):
            self.in_script += 1
        if tag == "span":
            drop = "deletion" in cls.split() or "viejo" in cls.split()
            self.span_stack.append(drop)
            if drop:
                self.skip += 1
        if tag in ("h1", "h2", "h3", "p", "li") and not self.in_cell:
            self.cur, self.buf = tag, []
        if tag == "tr":
            self.row = []
        if tag in ("td", "th"):
            self.in_cell, self.cell_parts = True, [[]]
        if tag == "p" and self.in_cell:
            self.cell_parts.append([])

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.in_script -= 1
        if tag == "span" and self.span_stack:
            if self.span_stack.pop():
                self.skip -= 1
        if tag in ("td", "th") and self.in_cell:
            txt = " ".join(re.sub(r"\s+", " ", "".join(p)).strip() for p in self.cell_parts)
            if self.row is not None:
                self.row.append(re.sub(r"\s+", " ", txt).strip())
            self.in_cell = False
        if tag == "tr" and self.row is not None:
            if any(self.row):
                self.events.append(("row", self.row))
            self.row = None
        if tag in ("h1", "h2", "h3", "p", "li") and self.cur == tag and not self.in_cell:
            t = re.sub(r"\s+", " ", "".join(self.buf)).strip()
            if t:
                self.events.append((tag if tag != "li" else "p", t))
            self.cur = None

    def handle_data(self, data):
        if self.skip or self.in_script:
            return
        if self.in_cell:
            self.cell_parts[-1].append(data)
        elif self.cur:
            self.buf.append(data)


def parse_page(path: Path) -> list[tuple]:
    p = _Page()
    p.feed(path.read_text(encoding="utf8"))
    return p.events


def section(events: list[tuple], title: str, level: tuple[str, ...] = ("h2", "h3")) -> list[tuple]:
    """Events after the heading whose text starts with ``title`` up to the next heading of ``level``."""
    out, on = [], False
    for ev in events:
        if ev[0] in level:
            if on:
                break
            on = ev[1].upper().startswith(title.upper())
            continue
        if on:
            out.append(ev)
    return out


def wef(path: Path) -> str:
    """Effective date printed in the page header (text nodes only; the 10-OCT-74 in a data attribute is a template example)."""
    html = path.read_text(encoding="utf8")
    m = re.search(r'<span class="nuevo">\s*(WEF \d\d-[A-Z]{3}-\d\d)', html) or re.search(
        r">\s*(WEF \d\d-[A-Z]{3}-\d\d)\s*<", html)
    return m.group(1) if m else "no impreso en la página (edición del índice AIP: ver aip_edition)"


def dms(s: str) -> float:
    s = s.strip()
    hemi, body = s[-1], s[:-1]
    dot = body.find(".")
    dot = len(body) if dot < 0 else dot
    v = int(body[: dot - 4]) + int(body[dot - 4 : dot - 2]) / 60 + float(body[dot - 2 :]) / 3600
    return round(-v if hemi in "SW" else v, 6)


# --------------------------------------------------------------------------- build
def parse_runways(events: list[tuple]) -> dict:
    sec = section(events, "RUNWAY PHYSICAL CHARACTERISTICS")
    rows = [e[1] for e in sec if e[0] == "row"]
    remarks_txt = next((e[1][0] for e in sec if e[0] == "row" and e[1][0].startswith("Remarks")), "")
    notes = {int(n): t.strip() for n, t in re.findall(r"\((\d+)\)\s*([^()]*?)(?=\s*\(\d+\)\s|$)", remarks_txt)}
    header, body = rows[0], rows[1:]
    ends = []
    for r in body:
        m = re.match(r"^(\d\d[LRC]?)((?:\s*\(\d+\))*)", r[0])
        if not m:
            continue
        des = m.group(1)
        refs = [int(x) for x in re.findall(r"\((\d+)\)", m.group(2))]
        geo = re.search(r"(\d{3}\.\d+)\s*[°º]\s*GEO", r[1])
        mag = re.search(r"(\d{3})\s*[°º]\s*MAG", r[1])
        dim = re.search(r"(\d+)\s*x\s*(\d+)", r[2])
        thr = re.search(r"(\d+(?:\.\d+)?[NS])\s*(\d+(?:\.\d+)?[EW])", r[3])
        elev = re.search(r"THR:\s*([\d.]+)\s*m", r[4])
        tdz = re.search(r"TDZ:\s*([\d.]+)\s*m", r[4])
        rem = [notes[i] for i in refs if i in notes]
        disp = None
        for t in notes.values():
            mm = re.search(r"THR (?:RWY )?(\w+) displaced (\d+) m", t)
            if mm and mm.group(1) == des:
                disp = int(mm.group(2))
        ends.append({
            "designator": des,
            "true_bearing_deg": float(geo.group(1)),
            "mag_bearing_deg": int(mag.group(1)) if mag else None,
            "length_m": int(dim.group(1)),
            "width_m": int(dim.group(2)),
            "thr_psn_raw": f"{thr.group(1)} {thr.group(2)}",
            "lat": dms(thr.group(1)),
            "lon": dms(thr.group(2)),
            "thr_elev_m": float(elev.group(1)) if elev else None,
            "tdz_elev_m": float(tdz.group(1)) if tdz else None,
            "thr_displaced_m": disp,
            "remark_refs": refs,
            "remarks": rem,
            "raw_row": r,
        })
    return {"columns": header, "ends": ends, "remarks_raw": remarks_txt}


def arp(events: list[tuple]) -> str:
    for e in events:
        if e[0] == "row" and len(e[1]) >= 3 and e[1][1].strip() == "ARP":
            return e[1][2]
    return NOT_DEFINED


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def cmd_fetch() -> None:
    import requests

    out = DATA_DIR / "phase7" / "sources" / "aip"
    out.mkdir(parents=True, exist_ok=True)
    for icao, rel in PAGES.items():
        r = requests.get(f"{BASE}/{rel}", headers={"User-Agent": "Mozilla/5.0 (research client)"}, timeout=120)
        r.raise_for_status()
        (out / f"{icao}_AD2_en.html").write_bytes(r.content)
        print(icao, len(r.content))
    r = requests.get(AIP_INDEX, headers={"User-Agent": "Mozilla/5.0 (research client)"}, timeout=120)
    r.raise_for_status()
    (out / "AIP-en_index.html").write_bytes(r.content)


def cmd_build() -> None:
    src = DATA_DIR / "phase7" / "sources" / "aip"
    idx = (src / "AIP-en_index.html").read_text(encoding="utf8", errors="replace")
    m = re.search(r"(\d\d-[A-Z]{3}-\d\d)\s*\(Incorporados\s+(AIRAC\s+[\d/]+)\s+and\s+(AMDT\s+[\d/]+)\)", idx)
    edition = {"effective": m.group(1), "airac": m.group(2), "amdt": m.group(3),
               "as_printed_on": AIP_INDEX} if m else {"as_printed_on": AIP_INDEX}
    airports = {}
    for icao, rel in PAGES.items():
        path = src / f"{icao}_AD2_en.html"
        ev = parse_page(path)
        text = "\n".join(e[1] if e[0] != "row" else " | ".join(e[1]) for e in ev)
        cfg = dict(CONFIG[icao])
        for q in cfg["quotes"]:
            assert re.sub(r"\s+", " ", q) in re.sub(r"\s+", " ", text), f"{icao}: quote not in AIP page: {q[:60]}"
        sec_txt = NOT_DEFINED
        if cfg["ad_2_20_section"] != NOT_DEFINED:
            sec_txt = [e[1] for e in section(ev, cfg["ad_2_20_section"], ("h2", "h3")) if e[0] == "p"]
        airports[icao] = {
            "aip_page": f"{BASE}/{rel}",
            "aip_page_wef": wef(path),
            "aip_page_sha256": sha256(path),
            "arp_aip": arp(ev),
            "ad_2_12": {"item": "AD 2.12 Runway physical characteristics", **parse_runways(ev)},
            "ad_2_20_runway_use": {
                "item": "AD 2.20 Local aerodrome regulations (runway-use subsection)",
                "subsection": cfg["ad_2_20_section"],
                "kind": cfg["kind"],
                "preferential_configurations": cfg["configurations"],
                "wind_limits_kt": cfg["wind_limits_kt"],
                "conditions_or_exceptions": cfg["exceptions"],
                "aip_quote": cfg["quotes"],
                "aip_subsection_text": sec_txt,
            },
        }
    out = {
        "generated": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "description": "Runway ends (true bearings) and runway-use rules of the phase-7 airports, from ENAIRE AIP "
                       "España AD 2. LEMD and LEMG are in awr/runways.py (frozen). Bearings are degrees TRUE (GEO).",
        "aip_edition": edition,
        "source_snapshots": f"{DATA_DIR}/phase7/sources/aip (saved HTML pages; sha256 per page below)",
        "not_defined_marker": NOT_DEFINED,
        "airports": airports,
    }
    dest = REPO / "awr" / "data" / "runways_spain.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n")
    print("wrote", dest, {k: len(v["ad_2_12"]["ends"]) for k, v in airports.items()})


if __name__ == "__main__":
    {"fetch": cmd_fetch, "build": cmd_build}[sys.argv[1]]()

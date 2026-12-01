# Phase 1 (crosswind): sources and verified values

All values below were read in the cited documents on **2026-11-30**. Nothing here is
filled in from memory; items that could not be verified are listed at the end.
Source type: **primary** = AIP / regulator / manufacturer / investigation authority text;
**secondary** = research lab, safety foundation or pilot union quoting a primary text;
**manufacturer copy** = a manufacturer manual hosted by a third party.

METAR wind directions are degrees **true**, so crosswind is computed with the true runway
bearing (the AIP column "GEO"), never the magnetic one.

## 1. Runways

Source: ENAIRE AIP Espana, AD 2 pages, item AD 2.12 "Runway physical characteristics"
(item number taken from the document's own cross-references), WEF 26-NOV-26, AIRAC AMDT 11/26 (primary).

- LEMD: <https://aip.enaire.es/AIP/contenido_AIP/AD/AD2/LEMD/LE_AD_2_LEMD_en.html>
  (PDF: `.../LE_AD_2_LEMD_en.pdf`)
- LEMG: <https://aip.enaire.es/AIP/contenido_AIP/AD/AD2/LEMG/LE_AD_2_LEMG_en.html>
  (PDF: `.../LE_AD_2_LEMG_en.pdf`)

The AIP was retrievable programmatically (plain HTTPS GET), so the AIP is the source
used in `awr/runways.py`. "Length" is the AIP DIM (physical runway length, same for both ends).
"Use" is derived from the AIP remarks "not available for take-off / landing" and is
consistent with the preferential configurations in section 2.

### LEMD Madrid-Barajas

| End | True (GEO) | Mag | Threshold (AIP THR PSN) | Length m | Use (AIP) | Note |
|---|---|---|---|---|---|---|
| 14L | 142.21 | 143 | 40.494919 N, 3.557869 W | 3500 | departures | not available for landing |
| 32R | 322.22 | 323 | 40.473569 N, 3.536194 W | 3500 | arrivals | THR displaced 500 m; not for take-off |
| 14R | 142.20 | 143 | 40.484861 N, 3.576011 W | 3988 | departures | not available for landing |
| 32L | 322.21 | 323 | 40.463083 N, 3.553894 W | 3988 | arrivals | THR displaced 928 m; not for take-off |
| 18L | 179.76 | 180 | 40.528117 N, 3.559356 W | 3500 | arrivals | THR displaced 500 m; not for take-off |
| 36R | 359.76 | 360 | 40.501103 N, 3.559208 W | 3500 | departures | not available for landing |
| 18R | 179.76 | 180 | 40.522889 N, 3.574797 W | 4179 | arrivals | THR displaced 814 m; not for take-off |
| 36L | 359.76 | 360 | 40.492589 N, 3.574622 W | 4179 | departures | not available for landing; first 273.5 m concrete |

Preferential configurations (AD 2.20 "Local aerodrome regulations", section
"Preferential configurations"), 0700-2300 LT: north (preferential) arrivals 32L/32R,
departures 36L/36R; south arrivals 18L/18R, departures 14L/14R. 2300-0700 LT: north
arrivals 32R, departures 36L; south arrivals 18L, departures 14L.

### LEMG Malaga-Costa del Sol

| End | True (GEO) | Mag | Threshold (AIP THR PSN) | Length m | Use (AIP) | Note |
|---|---|---|---|---|---|---|
| 12 | 117.57 | 117 | 36.691053 N, 4.507797 W | 2749 | arrivals | not available for take-off |
| 30 | 297.58 | 297 | 36.679581 N, 4.480525 W | 2749 | departures | not for landing; 340 x 45 m starter extension before THR (TORA 3089 m) |
| 13 | 131.56 | 131 | 36.684542 N, 4.512589 W | 3198 | both | TODA 3448 m |
| 31 | 311.58 | 311 | 36.665414 N, 4.485817 W | 3198 | both | |

Runway configuration (AD 2.20, "Runway configuration"): south configuration is
preferential: two runways, arrivals 12 / departures 13; one runway, 13 for both. North:
two runways, arrivals 31 / departures 30; one runway, 31 for both.

### Preferential-configuration wind criterion (both airports, primary)

LEMD: the preferential configuration is kept "until wind components are produced, including
10 kt gusts of tailwind and/or 20 kt crosswind"; a change may be considered from 7 kt of
tailwind, except for safety reasons, runway/aid inoperative, or when runway surface
conditions are adversely affected / braking action below good, ceiling below 500 ft,
visibility below 1.9 km (1 NM), wind shear notified or forecast, or storms.
LEMG: "ATC will maintain the preferential configuration described for wind components,
including gusts, of up to 10 kt tailwind and/or 20 kt crosswind, and changing may be
considered from a tailwind of 7 kt."
(The LEMD wording is ambiguous on whether "10 kt gusts" means 10 kt tailwind including
gusts; the LEMG wording is explicit. The module records 10 / 20 / 7 kt.)
LEMG also restricts aircraft exceeding the aerodrome's certified design characteristics
(code F) to RWY 13/31 for take-off; irrelevant for A320/737.

### Cross-check with OurAirports (secondary, community data)

`runways.csv` from <https://davidmegginson.github.io/ourairports-data/runways.csv>,
accessed 2026-11-30. **All bearings differ from the AIP true bearing by more than 1 deg**
(OurAirports minus AIP):

| End | AIP true | OurAirports | Diff deg |
|---|---|---|---|
| LEMD 14L / 32R | 142.21 / 322.22 | 144.2 / 324.2 | +1.99 / +1.98 |
| LEMD 14R / 32L | 142.20 / 322.21 | 144.2 / 324.2 | +2.00 / +1.99 |
| LEMD 18L / 36R | 179.76 / 359.76 | 181 / 1 | +1.24 / +1.24 |
| LEMD 18R / 36L | 179.76 / 359.76 | 181 / 2 | +1.24 / +2.24 |
| LEMG 12 / 30 | 117.57 / 297.58 | 119 / 299 | +1.43 / +1.42 |
| LEMG 13 / 31 | 131.56 / 311.58 | 133 / 313 | +1.44 / +1.42 |

Length: OurAirports matches the AIP except LEMD 18R/36L (14271 ft = 4350 m vs AIP 4179 m;
cause not verified) and rounding at LEMG (2750 vs 2749, 3200 vs 3198 m). A sanity check of
the AIP values: the great-circle bearing between each AIP threshold and its AIP runway-end
coordinates reproduces the AIP GEO bearing within 0.14 deg and the DIM length within 6 m.
A 1-2 deg error changes crosswind by up to 3.5 percent of wind speed (0.7 kt at 20 kt).

## 2. Limits

"Demonstrated" crosswind is the largest crosswind encountered and documented during
certification flight tests (or later manufacturer tests). It is **not an operating
limitation** unless the manual says so, not necessarily the aircraft's capability, and
generally applies to a steady wind (FSF ALAR Briefing Note 8.6, secondary). FAA AC 25-7 allows either an informative
"demonstrated" value or a "limiting" value in the AFM; practically all FAA/JAA aircraft
were not limited (NLR-TP-2006-324, secondary). Certification only requires a dry-runway
demonstration (CS-25.237: at least 20 kt or 0.2 VS0, not more than 25 kt needed, at 10 m);
Airbus states there is no flight test on wet or contaminated runways and that the value is
"not considered as the limit: published as a demonstrated crosswind". EASA SIB 2014-20
(primary, regulator) asks manufacturers to state whether gusts are included and operators
to set their own operational crosswind limits, based on the AFM demonstrated value when no
more limiting value is published, taking into account runway width and state and weather.
Operational limits therefore come from the operator's manual, the manufacturer's
guidelines by runway condition, and ATC runway-selection rules. Runway condition (dry /
wet / contaminated, reported as Runway Condition Code, RCC 6 to 0, or braking action)
lowers the usable crosswind: the lower the friction, the lower the guideline.

| Limit | Value (kt) | Conditions | Source | Type |
|---|---|---|---|---|
| A320 max demonstrated crosswind, landing | 33, gusting up to 38 | "maximum crosswind demonstrated for landing" in FCOM/OM; BFU found the term undefined and misleading | FSF summary of BFU 5X003-0/08 (A320, Hamburg 2008): <https://flightsafety.org/?p=2113> | secondary |
| A319 max demonstrated lateral wind | 38 incl. gusts | ground wind speed | BEA f-hs111213 (Mar 2017), footnote 4: <https://bea.aero/fileadmin/uploads/tx_elydbrapports/f-hs111213.en.pdf> | primary (investigator) |
| Airbus max recommended crosswind, contaminated | braking 5 good: max demonstrated; 4: 30; 3: 25; 2: 20; 1: 15; unreliable 9: 5 | "typical"; computed not flight-tested; demonstrated value valid only dry/wet | Airbus FOBN Crosswind Landings, Rev 03 Mar 2008, Table 1: <https://skybrary.aero/sites/default/files/bookshelf/179.pdf> | primary (manufacturer) |
| 737 AFM statement ("typical") | 36 for take-off and landing | at 10 m, not limiting on dry runway, all engines | Boeing "Crosswind Guidelines" slide 3 (D631A001 sect. 4 p. 9): <https://www.leonardo-in-flight.nl/PDF/Boeing%20Crosswind_Guidelines.pdf> | manufacturer copy |
| 737-400 AFM statement | 35 | at 10 m, not limiting on dry runway; gust treatment unstated | NLR-TP-2006-324 sect. 3: <https://reports.nlr.nl/bitstream/handle/10921/343/TP-2006-324.pdf?sequence=1> | secondary |
| 737 FCTM take-off guideline by RCC (737-600 to -900ER) | RCC 6: 36 (34 with winglets); 5: 25; 4: 22; 3: 20; 2: 15; 1: 13; 0: none | steady wind, no gust; 10 m; engine-out included | Boeing FCT 737 (TM) Rev 15, 30-Jun-2016, p. 3.19: <https://aviationtricks.com/wp-content/uploads/2025/03/B737_FCTM-1.pdf> | manufacturer copy |
| 737 FCTM landing guideline by RCC | RCC 6: 40; 5: 40; 4: 35; 3: 25; 2: 17; 1: 15; 0: none | steady wind, no gust; runway width >= 45 m; minus 5 kt on wet/contaminated if asymmetric reverse; sideslip-only advised only up to 17/20/23 kt (flaps 15/30/40) | same, p. 6.55 | manufacturer copy |
| 737 rolling take-off advised | crosswind > 20, tailwind > 10 | engine surge risk | Copa 737 FCTM Rev 2 (2018) p. 3.13 (airline edition of Boeing text): <https://cmpva.org/descargas/B737_FCTM.pdf> | manufacturer copy |
| CS-25.237 demonstration requirement | >= 20 or 0.2 VS0, need not exceed 25 | dry runway, 10 m | quoted in NLR-TP-2006-324 sect. 2 | secondary |
| Certified tailwind (FAR/JAR 25) | 10 | no specific tests needed up to 10 kt (CAR 60-14, 1960) | NLR-TP-2001-003 sect. 2.2: <https://reports.nlr.nl/bitstream/handle/10921/738/TP-2001-003.pdf> | secondary |
| ICAO noise-preferential runway selection | crosswind <= 15, tailwind <= 5 | including gusts; noise should not decide the runway above these | PANS-OPS Doc 8168 2.1.3 (older edition) in NLR-TP-2001-003 App. A; IFALPA 25POS28 (14-Nov-2025) sect. E cites 5 and 15 kt in PANS-ATM Doc 4444: <https://ifalpa.org/media/4306/25pos28-tailwind-operations.pdf> | secondary |
| FAA Order 8400.9 runway-use programs | dry: crosswind <= 20 (incl. gusts), tailwind <= 5 (7 with anemometer); not dry: crosswind <= 15, tailwind 0 | US noise runway programs | NLR-TP-2001-003 App. C | secondary |
| ICAO Annex 14 Vol I (9th ed., 2022) 3.1.3 | 20 (ARFL >= 1500 m; 13 if poor braking is frequent); 13 (1200-1500 m); 10 (< 1200 m) | runway orientation, 95 percent usability (3.1.1) | <https://www.bazl.admin.ch/dam/en/sd-web/PzvzqQpFptul/an14_v1_cons.pdf> | primary (regulator) |
| AIP LEMD / LEMG preferential configuration | crosswind 20, tailwind 10 (incl. gusts); change from tailwind 7 | see section 1 | ENAIRE AIP AD 2.20 (links above) | primary |

Note on the "dry runway" qualifier: the dry/not-dry split (15 vs 20 kt, 0 vs 5 kt) was
found in FAA Order 8400.9, not in the ICAO text as quoted by NLR; the ICAO values there
are 15 / 5 kt including gusts with no stated runway-condition split.

## 3. Proposed event thresholds for verification

Evaluate crosswind on the best runway end (`best_runway_crosswind`) for sustained wind
and for gust speed separately, because Boeing guidelines are steady-wind while the AIP and
ICAO criteria include gusts.

- **>= 15 kt**: ICAO noise-preferential cut-off; Boeing 737 take-off RCC 2 and landing RCC 1
  (15); Airbus poor-braking recommendation (15). Notable on contaminated runways.
- **>= 20 kt**: the AIP threshold at which Madrid and Malaga stop keeping the preferential
  configuration; Annex 14 maximum for large aircraft; Boeing take-off RCC 3 (20); rolling
  take-off advised. Main "operationally significant" event.
- **>= 25 kt**: Boeing 737 take-off RCC 5 (25) and landing RCC 3 (25); Airbus medium braking
  (25); at the upper end of CS-25.237's required demonstration. Severe.
- **Reference lines only**: demonstrated values 33 kt (A320 landing, 38 incl. gusts) and 36 kt
  (737 typical). They are not limits and a METAR rarely exceeds them, so they help
  describe the tail, not define events. Also record tailwind >= 5, 7 and 10 kt on the
  runway in use (ICAO 5; AIP change at 7; AIP and certification 10).

Caveats: METAR gives a 10-minute mean wind (direction to 10 deg, speed to 1 kt) and an
optional gust, so instantaneous crosswinds are underestimated; the runway in use is
unknown, so the minimum-crosswind end is a lower bound of the realised crosswind; the
wind is measured at 10 m, matching the guideline reference height; runway condition
(RCC) is not in the METAR, so the thresholds act as proxies for dry versus degraded runways.

## 4. Not verified

- A320 take-off demonstrated crosswind (only forum posts, not used) and the A320
  autoland limit; no first-hand Airbus FCOM/AFM text was available.
- Current 737 MAX demonstrated value and current FCTM revision (the Boeing FCTM is Rev 15,
  2016, hosted by a third party; the 737-400 and "typical" 36 kt values are older AFM wording).
- Exact current wording of ICAO Doc 4444 / Doc 8168 criteria (only the older Doc 8168 text
  via NLR and the IFALPA citation were read; the 5 kt / 15 kt values agree).
- Aircraft tailwind AFM limits for A320 and 737 (only the certification default of 10 kt
  and IFALPA's "order of 10 to 15 kt" were found).
- Why OurAirports differs by 1.2 to 2.2 deg and by 171 m for LEMD 18R/36L.
- AIP item numbers AD 2.20 and AD 2.21 are inferred from the document structure
  (item 12 and item 21 are cited by the AIP itself).

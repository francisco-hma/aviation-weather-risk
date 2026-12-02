# Phase 7: data sources for the 12 busiest Spanish airports

Scope: DATA ONLY. Nothing in this document or in `scripts/fetch_spain_airports.py` compares a forecast with an
observation, and no event frequency (wind above thresholds, fog, LVP) has been computed on the new airports.
The frozen phase-1 (crosswind) and phase-3 (fog) models will be verified on them later with a protocol frozen
before looking. Accessed 2026-12-01.

## 1. Airport list and the Aena ranking

List: LEMD, LEMG, LEBL, LEPA, LEAL, GCLP, GCTS, GCXO, LEVC, LEZL, LEBB, LEIB (from `awr-notes/phase7-idea.md`;
the list was NOT changed).

Ranking source: Aena, "Datos definitivos 2025" (annual traffic report, passengers per airport), downloaded from
https://www.aena.es/es/estadisticas/inicio.html ("Informe anual 2025", XLS, file `DEFINITIVOS 2025.xlsx`,
last-modified header 2026-11-17); the headline figures agree with the Aena press release of 2026-01-13
(https://www.aena.es/es/prensa/los-aeropuertos-del-grupo-aena-superan-los-3848-millones-de-pasajeros---en-2025.html,
PDF https://www.aena.es/doc/detalleprensa/260113-aena-estadisticas-2025.pdf). Copies:
`$AWR_DATA_DIR/phase7/sources/aena_DEFINITIVOS_2025.xlsx` and `aena_260113_estadisticas_2025.pdf`.

| Rank 2025 | Airport | ICAO | Passengers 2025 | In the list |
|---|---|---|---|---|
| 1 | Madrid-Barajas | LEMD | 68,178,927 | yes |
| 2 | Barcelona-El Prat | LEBL | 57,481,990 | yes |
| 3 | Palma de Mallorca | LEPA | 33,806,263 | yes |
| 4 | Málaga-Costa del Sol | LEMG | 26,760,639 | yes |
| 5 | Alicante-Elche | LEAL | 19,950,345 | yes |
| 6 | Gran Canaria | GCLP | 15,826,412 | yes |
| 7 | Tenerife Sur | GCTS | 13,969,638 | yes |
| 8 | Valencia | LEVC | 11,848,069 | yes |
| 9 | Sevilla | LEZL | 9,686,469 | yes |
| 10 | Ibiza | LEIB | 9,138,347 | yes |
| 11 | Lanzarote-César Manrique | GCRR | 8,921,019 | **no** |
| 12 | Tenerife Norte-Ciudad de La Laguna | GCXO | 7,175,152 | yes |
| 13 | Bilbao | LEBB | 7,062,677 | yes (but it is 13th) |
| 14 | Fuerteventura | GCFV | 6,886,938 | no |

**Difference with the real top 12:** Lanzarote (GCRR, 8.92 M, 11th) is in the real top 12 and Bilbao (LEBB, 7.06 M,
13th) is not. The list was kept as instructed (12 airports, Bilbao included); GCRR was not downloaded. If the list
is ever aligned to the ranking, GCRR would have to be added (METAR, IFS/GEFS/AIFS points, AIP AD 2).

LEZL (Sevilla) was a TRAINING airport of the phase-3 fog model (listed in `awr/sources/dynamical_fog.py`
`FOG_SITES`/`_IFS_SITES`, METAR from 2011-12-01 in `metar/LEZL.parquet`). It is therefore NOT independent for fog.
For wind/crosswind (phase 1 trained on LEMD/LEMG only) it is a new airport.

## 2. METAR (IEM)

Iowa Environmental Mesonet ASOS/METAR archive, https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py, with the
same reader (`awr.sources.metar`: `download`, `parse_csv`, `build`), same fields (`valid, drct, sknt, gust, vsby,
is_vrb, metar`), report types routine+special, from 2005-01-01 to the download time (2026-12-01 ~19:30 UTC; a protocol must state its own cut-off).
Output `metar/{ICAO}.parquet` and the raw per-year CSVs in `metar/raw/`; afterwards the coordinator's custody pass (`scripts/phase7_custody.py`, plan v4 M1) moved the nine new airports' files into `phase7/dev` (before 2025-01-01) and `phase7/custody` (2025 onwards, closed test); their hashes are in `results/phase7/custody_manifest.json`. LEZL: `metar/LEZL.parquet` (2011-12-01 on) is
left untouched (phase-3 custody stamps depend on it); the 2005-2011 part was downloaded into `metar_ext/` and the
full series is `metar_ext/LEZL.parquet` (rows of the overlap are checked equal to `metar/LEZL.parquet` in the log
`logs/spain_metar.log`).

## 3. Ensemble point series (dynamical.org)

IFS ENS, GEFS 35-day and AIFS ENS from dynamical.org Icechunk archives (anonymous HTTPS, STAC
https://stac.dynamical.org/catalog.json: collections `ecmwf-ifs-ens-forecast-15-day-0-25-degree`,
`noaa-gefs-forecast-35-day`, `ecmwf-aifs-ens-forecast`), nearest grid point to each airport, 00 UTC inits, leads
0..78 h, all members, same files as the existing ones: `ens/{model}/{ICAO}/{YYYY-MM}.parquet` (u10, v10, gust; phase
1) and `ens_fog/{model}/{ICAO}/{YYYY-MM}.parquet` (phase-3 predictors, the union of the jobs J1+J5+J8 GEFS,
J2+J4+J9 IFS, J7 AIFS that exist for LEMD/LEMG). Periods: IFS from 2020-10-15, GEFS from 2020-10-01, AIFS from
2025-07-02, to 2026-11-30. Reference points: OurAirports `airports.csv`
(https://davidmegginson.github.io/ourairports-data/airports.csv, 2026-12-01; LEZL as in `FOG_SITES`).
Extraction code: `scripts/fetch_spain_airports.py ens` (reuses `awr.sources.dynamical` and
`awr.sources.dynamical_fog.extract_fog_points`, chunk-aware); `check-equiv` re-extracted one month of LEMD/LEMG with
this path and the result was bit-identical to the stored `ens/` and `ens_fog/` files. Run in two private Kaggle
script kernels (`awr-es-gefs`: GEFS, about 5 h; `awr-es-ifs`: IFS then AIFS, 2.2 h; `scripts/kaggle_spain.sh`,
`scripts/kaggle_spain_kernel.py`, pandas 3.1.1), with a few GEFS months (2026-06..2026-11) also extracted on the Mac
by the same code with `--months` (about 30-40 min per month on the Mac). The Kaggle copies of those six months
differed byte-wise from the Mac copies already in custody (parquet writer metadata) and were moved, unread, to
`phase7/quarantine_pull/`; the custody keeps the Mac copies. After every pull `phase7_custody.py run` was executed.
A Kaggle copy of LEZL `ens_fog/ifs` months 2022-01..03 was compared with the existing Mac files: identical.
Downloads from the Kaggle CLI are one folder per call (the CLI returns only one page of files and answers HTTP 429
when called fast); one partial file (an HTTP 502 page saved as parquet) was detected by its magic bytes and re-fetched.

## 4. Runways (ENAIRE AIP España)

AIP edition: ENAIRE AIP España, https://aip.enaire.es/AIP/AIP-en.html, printed as "26-NOV-26 (Incorporados AIRAC
11/26 and AMDT 413/26)". AD 2.12 = "Runway physical characteristics"; AD 2.20 = "Local aerodrome regulations".
The saved HTML pages (with SHA-256) are in `$AWR_DATA_DIR/phase7/sources/aip/`; `scripts/build_runways_spain.py`
parses them into `awr/data/runways_spain.json` (bearings are TRUE = "GEO"; amendment markup: deletions dropped,
insertions kept; every preferential-configuration quote is asserted to be verbatim in the saved page).
`awr/runways.py` (LEMD, LEMG) is not touched. The parsed runway bearings were checked against the bearing computed
from the published threshold coordinates (agreement within 0.2 deg).

| ICAO | AIP page (AD 2) | Page WEF | AD 2.12 runways (true bearing) | AD 2.20 runway use / wind limits |
|---|---|---|---|---|
| LEBL | https://aip.enaire.es/AIP/contenido_AIP/AD/AD2/LEBL/LE_AD_2_LEBL_en.html | 26-NOV-26 | 02/20 (19.0/199.0), 06L/24R (65.6/245.6), 06R/24L (65.6/245.6); 06L THR displaced 430 m; 20 not available for landing | "Preferential configurations": ATC keeps them for wind components, including gusts, up to **10 kt tailwind and/or 20 kt crosswind**, change may be considered from 7 kt tailwind. Day 0700-2300 LT: West (arr 24R, dep 24L/24R) preferential; East (arr 06L, dep 06R/06L). Night: North (arr 02, dep 06R) preferential; West single runway 24L. Exceptions: braking action < good, ceiling < 500 ft, visibility < 1.9 km, wind gradient/storms. |
| LEPA | https://aip.enaire.es/AIP/contenido_AIP/AD/AD2/LEPA_LESJ/LE_AD_2_LEPA_LESJ_en.html (published jointly with LESJ) | 26-NOV-26 | 06L/24R (58.6/238.6), 06R/24L (58.6/238.6); 24R THR displaced 70 m, 06R 410 m | "Use of runways": West (arr 24L, dep 24R) preferential whenever the **tailwind including gusts does not exceed 10 kt** and the runway is dry or wet with good braking action; change may be considered from 7 kt. East: arr 06L, dep 06R. No crosswind limit defined. (The AIP prints the THR 06R longitude as `00024408.94E`, an extra zero; read as 002 44 08.94 E, consistent with the bearing.) |
| LEAL | https://aip.enaire.es/AIP/contenido_AIP/AD/AD2/LEAL/LE_AD_2_LEAL_en.html | 01-OCT-26 | 10/28 (100.0/280.1) | no definido en AIP (single runway; item 20 has no preferential configuration or wind limit) |
| GCLP | https://aip.enaire.es/AIP/contenido_AIP/AD/AD2/GCLP/LE_AD_2_GCLP_en.html | 01-OCT-26 | 03L/21R (21.4/201.4), 03R/21L (21.4/201.4); remark: designators do not match the magnetic orientation | "Preferential runways": North preferential (arr 03L, dep 03R); South (arr 21R, dep 21L). Wind limits: no definido en AIP. |
| GCTS | https://aip.enaire.es/AIP/contenido_AIP/AD/AD2/GCTS/LE_AD_2_GCTS_en.html | 29-OCT-26 | 07/25 (68.6/248.6) | no definido en AIP |
| GCXO | https://aip.enaire.es/AIP/contenido_AIP/AD/AD2/GCXO/LE_AD_2_GCXO_en.html | 29-OCT-26 | 12/30 (110.6/290.6); remark: designators do not match the magnetic orientation | no definido en AIP (item 20 only describes take-offs on the opposite runway in calm wind) |
| LEVC | https://aip.enaire.es/AIP/contenido_AIP/AD/AD2/LEVC/LE_AD_2_LEVC_en.html | 29-OCT-26 | 12/30 (116.2/296.2); 30 THR displaced 300 m | no definido en AIP |
| LEZL | https://aip.enaire.es/AIP/contenido_AIP/AD/AD2/LEZL/LE_AD_2_LEZL_en.html | not printed in the page (index: 26-NOV-26) | 09/27 (89.7/269.8) | no definido en AIP |
| LEBB | https://aip.enaire.es/AIP/contenido_AIP/AD/AD2/LEBB/LE_AD_2_LEBB_en.html | 29-OCT-26 | 10/28 (96.6/276.7), 12/30 (116.6/296.7); 28 THR displaced 555 m, 30 THR displaced 460 m; last 715 m of 10 not usable for take-off | Only "RWY 10/28 will be used preferentially for VFR operations"; no IFR preferential configuration and no wind limit: no definido en AIP |
| LEIB | https://aip.enaire.es/AIP/contenido_AIP/AD/AD2/LEIB/LE_AD_2_LEIB_en.html | 26-NOV-26 | 06/24 (62.1/242.1) | "Use of runway": RWY 24 preferential (environmental reasons) whenever the **tailwind component does not exceed 5 kt** and the runway is dry or wet with good braking action (the AIP does not say whether gusts count). No crosswind limit defined. |

The AD 2.12 coordinates, elevations, lengths and remarks of every runway end are in the JSON (`raw_row` keeps the
published row). Where the table says nothing about a field the JSON says so; nothing was filled from other sources.
The AIP does not define crosswind limits at any of these airports except LEBL (20 kt) and tailwind limits except
LEBL (10 kt), LEPA (10 kt) and LEIB (5 kt).

## 5. Completeness

See `$AWR_DATA_DIR/phase7/completeness_spain_airports.md` (and `.json`): METAR reports per year, % of the year in
gaps > 3 h, ensemble inits and members per model and year. Because of the closed test (custody, 2025-01-01 on),
only data before 2025 was read for these counts; the 2025+ ensemble months of the new airports were only checked by
file name (all present: IFS/GEFS 23 months, AIFS 17 months, for `ens/` and `ens_fog/` at each of the ten airports).
Open-period result: IFS and GEFS have every 00 UTC init of 2020-10..2024-12 at the ten airports with all members
(IFS 51, GEFS 31), no missing init. METAR gaps over 3 h (2012-2024): below 0.5 % of the time at LEMD, LEMG, LEBL,
LEPA, LEAL, GCLP, LEVC; 1.9 % GCTS; 2.4 % LEZL; 3.7 % LEIB; 7.7 % LEBB; 8.2 % GCXO (probably night
closures of airports that are not open 24 h, not checked against the AIP operating hours; the IEM files are as served). Manifest with the SHA-256 of every file:
`$AWR_DATA_DIR/spain_airports_manifest.json`.

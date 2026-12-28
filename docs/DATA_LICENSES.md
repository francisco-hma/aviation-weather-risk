# Data licences and attribution

Read on 2026-11-30 from the pages linked below; quotations are verbatim. This repository
stores **derived results only** (scores, tables, figures, runway numbers); the raw ensemble
and METAR files live outside it, in `AWR_DATA_DIR`. Whether the raw inputs may be
redistributed (for a data release) is noted per source.

## ECMWF IFS ENS and AIFS ENS (ECMWF open data)

- Licence: **CC BY 4.0**, under the ECMWF Terms of Use
  (<https://apps.ecmwf.int/datasets/licences/general/>). The terms ask for a copyright
  statement "© [year] European Centre for Medium-Range Weather Forecasts (ECMWF)", the
  source www.ecmwf.int, the licence statement "This data is published under a Creative
  Commons Attribution 4.0 International (CC BY 4.0)" with a link to
  <https://creativecommons.org/licenses/by/4.0/>, ECMWF's disclaimer of liability, and
  "where applicable, an indication of whether the material has been modified and an
  indication of previous modifications".
- ECMWF's open-data page states the data "may be redistributed and used commercially,
  subject to appropriate attribution".
- Attribution used in this project:

  > © 2020-2026 European Centre for Medium-Range Weather Forecasts (ECMWF). Source:
  > www.ecmwf.int. This data is published under a Creative Commons Attribution 4.0
  > International (CC BY 4.0), <https://creativecommons.org/licenses/by/4.0/>. ECMWF does
  > not accept any liability whatsoever for any error or omission in the data, their
  > availability, or for any loss or damage arising from their use. **Modified:** the
  > results in this repository are derived from ECMWF IFS ENS and AIFS ENS forecasts
  > (nearest grid point extracted; crosswind, tailwind and event probabilities computed;
  > wind speeds rescaled by a walk-forward factor; low-visibility and fog probabilities computed
  > from near-surface fields by a statistical model). ECMWF IFS ENS and AIFS ENS forecast
  > data processed by dynamical.org from ECMWF Open Data.

## NOAA GEFS

- Source licence (AWS Open Data Registry, <https://registry.opendata.aws/noaa-gefs/>):
  "NOAA data disseminated through NODD are open to the public and can be used as
  desired." NOAA "requests attribution for the use or dissemination of unaltered NOAA
  data"; it is "not permissible to state or imply endorsement by or affiliation with NOAA";
  "If you modify NOAA data, you may not state or imply that it is original, unaltered NOAA
  data."
- Attribution used: "NOAA NWS NCEP GEFS data processed by dynamical.org from NOAA Open Data
  Dissemination archives. The results here are derived from, and are not, original NOAA
  data; no endorsement by NOAA is implied."

- Phases 4 to 6 also read the GEFS upper-air fields (`TMP`, `RH`, `SPFH`, and for phase 5 `UGRD`, `VGRD`, `HGT`
  by pressure level, and the NCEP icing fields `ICIP`, `ICSEV`) straight from the NOAA Open Data Dissemination archive on AWS
  (<https://registry.opendata.aws/noaa-gefs/>), same terms and attribution as above. Only the values
  at the grid cells near pilot reports and three Spanish routes are extracted; no GRIB data is stored here.

## dynamical.org archives

- Catalogue pages for the three datasets used
  (`ecmwf-ifs-ens-forecast-15-day-0-25-degree`, `ecmwf-aifs-ens-forecast`,
  `noaa-gefs-forecast-35-day`, <https://dynamical.org/catalog/>): IFS ENS and AIFS ENS
  "Dataset licensed under CC BY 4.0 and ECMWF Terms of Use"; GEFS "Dataset licensed under
  CC BY 4.0". Suggested citations, used above: "ECMWF IFS ENS forecast data processed by
  dynamical.org from ECMWF Open Data", "ECMWF AIFS ENS forecast data processed by
  dynamical.org from ECMWF Open Data", "NOAA NWS NCEP GEFS data processed by dynamical.org
  from NOAA Open Data Dissemination archives".
- Licence page (<https://dynamical.org/license/>): "Each dataset in the catalog is licensed
  as stated on its catalog page and in its STAC Collection metadata."

## METAR archive, Iowa Environmental Mesonet (IEM)

- <https://mesonet.agron.iastate.edu/disclaimer.php>: "The materials found on this website
  are in the public domain and may be used freely by anyone for any lawful purpose."
  "Attributing the Iowa Environmental Mesonet of Iowa State University would be
  appreciated." The IEM also provides the data "without any warranty of accuracy".
- Attribution used: "METAR observations from the Iowa Environmental Mesonet (IEM), Iowa
  State University."
- Phase 3 also reads the METAR of six more Spanish airports (LEDA, LEVD, LEJR, LEZG, LEZL, LEGR) from the same
  archive, as training data for the fog model; same terms. Only derived scores and predictions are stored here.

## PIREP archive, Iowa Environmental Mesonet (IEM)

- Same IEM disclaimer as for METAR (<https://mesonet.agron.iastate.edu/disclaimer.php>): public
  domain, usable "for any lawful purpose", attribution appreciated, no warranty of accuracy. Source of
  the data: <https://mesonet.agron.iastate.edu/request/gis/pireps.php>; the reports are US
  pilot reports as relayed by the National Weather Service.
- Attribution used: "Pilot reports (PIREP) from the Iowa Environmental Mesonet (IEM), Iowa State
  University." Phases 4 and 5 store derived scores only, not the reports (phase 5 keeps, in the parser hand check, 400 turbulence strings such as `MOD CHOP` with their valid time, no position or aircraft).

## IGRA v2.2 radiosondes (NOAA NCEI)

- (Added 2026-12-01 from the archive's documentation as cited in `docs/contrails.md`; the NCEI terms page was not
  re-read for this entry, so no quotation is given.)
- Integrated Global Radiosonde Archive, version 2.2, NOAA National Centers for Environmental Information
  (<https://www.ncei.noaa.gov/products/weather-balloon/integrated-global-radiosonde-archive>); period-of-record
  files read from <https://www.ncei.noaa.gov/pub/data/igra/data/data-por/>. NCEI data are open to the public.
- Citation requested by the archive: Durre, I., Vose, R. S., Yin, X., Applequist, S., and Arnfield, J. (2018),
  Enhancements of the Integrated Global Radiosonde Archive, *J. Atmos. Oceanic Technol.* 35, 1753-1770. Not
  endorsed by NOAA; the results here are derived, not original NCEI data.
- Phase 6 (step 1) uses the Madrid 08221 soundings as ice-supersaturation truth and four more Spanish stations
  for training. Only derived scores are stored in this repository, not the soundings.
- The `adsb.lol` `globe_history` reader of phase 6 (Open Database License 1.0, (c) adsb.lol contributors) is
  written but was not run for any published number; nothing derived from that data is published.

## IAGOS (AERIS)

- IAGOS Time Series (L2, version 3.1.x) and ancillary L4, AERIS, DOI <https://doi.org/10.25326/06>, Creative
  Commons Attribution 4.0 (<https://creativecommons.org/licenses/by/4.0/>), downloaded 2026-12-01 from the IAGOS
  portal (<https://iagos.aeris-data.fr/>). Only aggregate statistics derived from them are published here;
  for the original data and possible updates see the IAGOS data portal. Phase 6 step 2 uses the humidity of
  the cruise segments over Iberia and the Canaries corridor.
- Acknowledgement required by the IAGOS data policy (<https://iagos.aeris-data.fr/data-policy/>, read on
  2026-12-28): *MOZAIC/CARIBIC/IAGOS data were created with support from the European Commission, national
  agencies in Germany (BMBF), France (MESR), and the UK (NERC), and the IAGOS member institutions
  (http://www.iagos.org/partners). The participating airlines (Lufthansa, Air France, Austrian, China Airlines,
  Hawaiian Airlines, Air Canada, Iberia, Eurowings Discover, Cathay Pacific, Air Namibia, Sabena) supported
  IAGOS by carrying the measurement equipment free of charge since 1994. The data are available at
  http://www.iagos.org thanks to additional support from AERIS.*

## ERA5 (Copernicus Climate Change Service)

- ERA5 hourly data on pressure levels, Copernicus Climate Change Service (C3S) Climate Data Store, DOI
  <https://doi.org/10.24381/cds.bd0915c6>; Hersbach, H. et al. (2020), *Q. J. R. Meteorol. Soc.* 146,
  1999-2049. Used in phase 6 step 2 as an analysis reference (temperature and humidity at the valid times of
  the IAGOS segments). Attribution used: "Contains modified Copernicus Climate Change Service information
  2026. Neither the European Commission nor ECMWF is responsible for any use that may be made of the
  Copernicus information or data it contains." The licence terms were not re-read for this entry; check
  the CDS licence page before redistributing any ERA5 values. Only derived scores are stored here.

## OpenSky Network (ADS-B state vectors)

- OpenSky Network, <https://opensky-network.org>, historical database read through Trino
  (`state_vectors_data4`), used in phase 6 step 3 for the modelled traffic exposure. Access is under OpenSky's
  research terms, which, as understood here, allow non-commercial use only: this project is research and
  educational, not commercial.
- Citation OpenSky asks for, as recorded in `docs/contrails_opensky.md`: Schäfer, M., Strohmeier, M., Lenders,
  V., Martinovic, I., Wilhelm, M., "Bringing Up OpenSky: A Large-scale ADS-B Sensor Network for Research",
  *Proceedings of the 13th IEEE/ACM International Symposium on Information Processing in Sensor Networks
  (IPSN)*, 2014. Attribution line used: "Traffic: OpenSky Network (https://opensky-network.org), Trino
  historical database; Schafer, Strohmeier, Lenders, Martinovic, Wilhelm, IPSN 2014."
- **Not verified against the source.** The OpenSky pages (data and terms of use) answered HTTP 403 to an
  automated fetch on 2026-12-01, so neither the exact citation wording nor the exact wording of the terms
  (non-commercial use, redistribution) was checked here; confirm both on the OpenSky site before reusing the
  data or publishing beyond this repository.
- No OpenSky state vector, trajectory or per-aircraft or per-minute value is stored or redistributed here: the
  repository holds aggregates (kilometres by hour, level and class), the query log (times and counts) and
  figures (a density per 0.25 degree cell, not tracks).

## ENAIRE AIP España

- Pages used: AD 2 of the 12 airports (<https://aip.enaire.es/AIP/>), AIRAC AMDT 11/26: runway bearings and
  thresholds (AD 2.12) and preferential configurations (AD 2.20). LEMD and LEMG are in `awr/runways.py`; the other ten
  are in `awr/data/runways_spain.json`.
- No reuse licence or legal notice was found on the AIP pages read (checked 2026-11-30).
  `awr/data/runways_spain.json` holds short literal extracts of those public AIP pages (runway designators,
  bearings, dimensions, threshold positions and elevations, and the text of the runway-use rules), each airport with its
  source page and the SHA-256 of the page it was read from. The file is kept unchanged because its hash is part of the
  sealed tests. The AIP pages themselves are not stored here. **Not for navigation**; always use the current AIP and NOTAM.

## ETOPO 2022 terrain (NOAA NCEI)

- ETOPO 2022 Global Relief Model, 60 arc-second grid (bedrock elevation), NOAA National Centers for
  Environmental Information, DOI 10.25921/fd45-gt74: the terrain under the vertical section of the Route screen of
  the 72-hour panel. Public domain (U.S. Government work); NCEI asks for a citation. Downloaded by
  `scripts/phase7_panel_terrain.py` and kept outside the repository; source, date and SHA-256 in
  `awr/panel/vendor/LICENSES.md`.

## Panel map layers (online only)

- PNOA orthophoto, Instituto Geográfico Nacional de España (IGN): CC BY 4.0, shown darkened and desaturated on screen, with its attribution under
  every airport map. OpenFreeMap base map (OpenMapTiles, data from OpenStreetMap, ODbL) and Natural Earth (public
  domain, offline coastline): attribution shown on every map. Conditions read on 2026-12-02 and details in
  [`panel.md`](panel.md) and `awr/panel/vendor/LICENSES.md`.
- The project page keeps one cropped copy of the same orthophoto (`docs/site/img/madrid.jpg`, Madrid-Barajas), darkened on screen
  and with drawings on top, credited under the picture.

## Official TAF (Aviation Weather Center)

- Hourly capture of the TAF of the 12 airports from the public API of the NOAA Aviation Weather Center
  (<https://aviationweather.gov/api/data/taf>), amendment E-7; the API needs no key and asks for few and spaced requests
  and a custom User-Agent; no licence text beyond that was found there (2026-12-02). The raw responses stay outside the
  repository; the protocol is [`taf_comparison_protocol.md`](taf_comparison_protocol.md). In phase 8 the same capture feeds
  the TAF probability that serves as a rival of the 0-6 h nowcast only ([`taf_nowcast_protocol.md`](taf_nowcast_protocol.md)).
- A 12-record sample of raw TAF responses is kept in `tests/data/taf_sample_20261202.json` so that the parser tests run offline;
  the full captures stay outside the repository.

## EUMETSAT Meteosat Second Generation (MSG) products (phase 8)

- **Level 2 products used by the model:** cloud mask (CLM) and cloud-top height (CTH) of MSG, obtained through the
  EUMETSAT Data Store with the `eumdac` client (`awr/nowcast/sat_extract.py`). Only small crops around the 12 airports
  and features derived from them are kept outside the repository; no EUMETSAT file is stored here. **Licence (read on
  2026-12-09 in the EUMETSAT Data Policy, last amended 25 November 2025,**
  <https://www-cdn.eumetsat.int/files/2026-01/45173%20-%20Data_Policy.pdf>**):** the Policy classes as "Core" all SEVIRI
  Derived Products, defined as the products generated from Level 1 data, typically Level 2, including all those made by
  the EUMETSAT ground segment (Annex II); CLM and CTH are of that kind. Article 5 gives Core products to all users on a
  free and unrestricted basis under **CC BY 4.0**, Article 6 lets users redistribute them, and Article 6.3 asks for the
  attribution "Contains modified EUMETSAT Meteosat data, year". The repository therefore keeps only derived crops and
  statistics and gives that attribution. One caveat: this classification is read from the text of the Policy, not from
  a licence field of the Data Store collection pages (EO:EUM:DAT:MSG:CLM and CTH), which need a browser with
  JavaScript and were not read; the reading is recorded here so that anyone can check it against those pages.
- **Display images (EUMETView):** the SEVIRI visualisations of EUMETView (WMS layers `msg_fes:clm`, `msg_fes:cth`,
  `msg_fes:ir108`) are licensed **CC BY 4.0, with attribution** (`results/phase8/g0/pilot_report.json`, field
  `display_images_license`; the WMS declares no fees or access constraints). They are shown on the panel for viewing
  only, never as a model input. Attribution used in the panel data (`awr/nowcast/panel_data.py`): "EUMETSAT, CC BY
  4.0"; the panel credit reads "Contains modified EUMETSAT data ({year}): MSG SEVIRI IR 10.8 µm from EUMETView,
  airport markers and time added. CC BY 4.0. Coastline and borders: Natural Earth".
- Research use; not an operational service. See [`nowcast.md`](nowcast.md).

## METAR in real time, NOAA Aviation Weather Center (phase 8)

- The 0-6 h nowcast reads the METAR of the 12 airports in real time from the public API of the NOAA Aviation Weather
  Center (<https://aviationweather.gov/api/data/metar>), always decoded from the raw text, alongside the IEM archive
  (section above) for the history. The page of the API states no licence, only limits (100 requests per minute, a custom
  User-Agent, no cross-origin use). The site links the disclaimer of the National Weather Service
  (<https://www.weather.gov/disclaimer>, read 2026-12-09), which says that the information of NWS web pages "is in the
  public domain, unless specifically noted otherwise" and may be used without charge for any lawful purpose, provided
  it is not presented as one's own, as endorsed by NOAA/NWS, or as official government material after being modified.
  The raw responses stay outside the repository.

## Vendored files

The MIT licence of the repository does not cover the third-party files vendored in `awr/panel/vendor/` (MapLibre GL JS, GSAP, Geist fonts):
each keeps its own licence, listed in `awr/panel/vendor/LICENSES.md` with the full MapLibre text in `LICENSE-maplibre-gl.txt`.

## Redistribution of the raw inputs

ECMWF open data (CC BY 4.0, with the attribution above), the dynamical.org archives (CC BY
4.0) and NOAA and IEM data (open / public domain) permit redistribution under the terms
quoted. The AIP extracts stay as short literal extracts with a source link.

# Phases 4-6 (in-flight icing, clear-air turbulence, persistent contrails + ADS-B): data audit

Audit date: **2026-11-30**. Everything below was measured or read on that day by
[`scripts/audit_upper_air.py`](../scripts/audit_upper_air.py) (parts `ifs`, `aifs`, `gefsv`, `gefsaws`,
`wb2`, `cost`, `pirep`, `contrails`) or quoted from the cited page (URL, accessed 2026-11-30). No bulk
download was made: every read is a single message or chunk, and timings were taken while other extractions
were running on the same machine (load average 7-18), so they are pessimistic and noisy. Things that were
not checked are marked **not verified**.

## 0. Findings in one page

| Question | Answer |
|---|---|
| Which ensemble archive has the levels the three hazards need, for the longest period? | **GEFS (31 members, 0.5 deg)**: 31 pressure levels, every level of every design (850 ... 150 hPa) and `T, RH, SPFH, U, V, HGT`, from **2020-10-01** (dynamical.org virtual dataset) / 2020-09-23 (raw files on AWS); about 0.11-0.26 MB per field, so a byte-range read is ~1 s. It also carries NCEP icing fields (`ICIP`, `ICSEV`, 800-300 hPa). |
| And IFS ENS (51 members, 0.25 deg)? | The dynamical.org virtual archive starts 2024-04-01 but **only 9 pressure levels exist before 2025-01-14 12 UTC** (50, 200, 250, 300, 500, 700, 850, 925, 1000 hPa: no 400, 600, 150 hPa); all 13-14 levels after that. Every message is a whole global 0.25 deg field (610 kB, 2-5 s), so cost scales with messages, not points. |
| AIFS ENS? | Virtual dataset from 2025-07-01 (4 inits/day, 6-hourly steps to 360 h): `T, Q, U, V, GH, W` (no `RH`), all of 400/600/150 hPa present from the first init. Only ~17 months; not a training archive. |
| A cheaper archive of IFS ENS pressure-level members? | **WeatherBench2 `ifs_ens`, 2016-2024** (TIGGE-derived, 50 members, 00/12 UTC, 6-hourly to 15 d): `T, RH, Q, U, V, Z` but **only 500/700/850 hPa**, so it serves icing (3 of 5 levels) and nothing above 500 hPa (about FL180). CC BY-NC 4.0 (research and education). The 1.5 deg version reads ~90 MB per 8 steps for all members and levels. About 16-22 % of its chunks are absent. It ends on 2024-12-31. |
| Verification of icing / turbulence | PIREPs from IEM are **US-only in practice** (CONUS + oceanic strip; 12 of 162 396 sampled reports fall in a Europe box, none demonstrably over Spain). ~1.0-1.2 M reports/yr, but only ~210 k with an icing field (44 % NEG) and ~600 k with a turbulence field (32 % NEG); `CAT`-tagged upper-level reports are ~9 k/yr. No public objective EDR/GTG archive was found; nothing for Europe. |
| Verification of contrails / ISSR over Spain | **No open contrail-label dataset overlaps 2024-2026 over Spain.** OpenContrails (GOES-16, Americas) is 2019-04..2020-04; the SEVIRI-Europe set has 140 scenes, ends 2024-03. In-situ humidity: IAGOS (free non-commercial after registration) and radiosondes (IGRA2 Madrid 08221, RH reported, but the sensor is poor at ice-supersaturation conditions). |
| ADS-B | OpenSky REST is useless for history (anonymous historical calls return 403, measured); OpenSky Trino is free for university-affiliated researchers after an application; adsb.lol publishes **one global daily archive (~2-3 GB) under ODbL**. Realistic: a **handful of selected days**, not a continuous record. |

## 1. Ensemble upper-air members

### 1.1 dynamical.org IFS ENS 15-day 0.25 deg, virtual (`ecmwf-ifs-ens-forecast-15-day-0-25-degree-virtual`, group `pressure_level`)

Opened with `authorize_virtual_chunk_access` for `s3://ecmwf-forecasts/` and `gs://ecmwf-open-data/` (both
anonymous), as in `scripts/audit_phase3.py`. Output of `audit_upper_air.py ifs`.

| Item | Value (measured) |
|---|---|
| dims | init_time 1948 x lead_time 85 x member 51 x lat 721 x lon 1440 x level 14 |
| inits | 2024-04-01 00 UTC .. 2026-11-30 12 UTC, **00 and 12 UTC** |
| lead steps | 85: 3-hourly 0-144 h, then 6-hourly 150-360 h |
| variables | `temperature`, `relative_humidity`, `specific_humidity`, `wind_u`, `wind_v`, `geopotential`, `geopotential_height`, `vertical_velocity`, `divergence`, `relative_vorticity` (10) |
| array levels (hPa) | 10, 50, 100, 150, 200, 250, 300, 400, 500, 600, 700, 850, 925, 1000 |
| chunking | (1, 1, 1, 721, 1440, 1): **one chunk = one global GRIB message** (init, lead, member, level, variable) |
| levels that really have a chunk | 2024-04-01 and 2024-11-30: 50, 200, 250, 300, 500, 700, 850, 925, 1000 (9 levels, the same for `T, RH, U, V, GH, Q`). 2025-08-01 and 2026-04-01: + 100, 150, 400, 600 (13 levels). 2026-11-25: + 10 (14 levels). **Start of 400 and 150 hPa (binary search on the init axis, manifest lookups): the 2025-01-14 12 UTC init is the first with a chunk, the 2025-01-14 00 UTC init has none.** 600 hPa is absent at 2024-11-30 and present at 2025-08-01; its exact start was not searched (assumed equal). A first-lookup of a manifest took 40-170 s under load, hence a slow audit part |
| leads present (T, 500 hPa, one init) | 85/85 |
| message size and read time | `temperature` 500 hPa, lead 24 h: **609 614 bytes** (manifest), **read 3.4 s (first) and 1.7 s (second member); 4.8 s and 2.2 s in an earlier run** |

Consequence: with the 2024-04..2025 inits only 3 of the 5 icing levels (850/700/500), 3 of 5 CAT levels
(300/250/200) and 3 of 4 contrail levels (300/250/200) exist. A chunk in this archive is a full global field;
a point read downloads the whole message, so the cost does not depend on the number of airports or routes.

### 1.2 dynamical.org AIFS ENS virtual (`ecmwf-aifs-ens-forecast-virtual`, group `pressure_level`)

Virtual chunk container: `gs://ecmwf-open-data/` only. Output of `audit_upper_air.py aifs`.

| Item | Value (measured) |
|---|---|
| dims | init_time 2070 x lead_time 61 x member 51 x lat 721 x lon 1440 x level 14 |
| inits | 2025-07-01 06 UTC .. 2026-11-30 12 UTC, 00/06/12/18 UTC |
| lead steps | 61, 6-hourly 0-360 h |
| variables | `temperature`, `specific_humidity`, `wind_u`, `wind_v`, `geopotential_height`, `vertical_velocity` (6; **no `relative_humidity`**: RH must be derived from `T`, `q`, `p`) |
| levels with a chunk | first init (2025-07-01 06): 50, 100, 150, 200, 250, 300, 400, 500, 600, 700, 850, 925, 1000 (13). 10 hPa from **2026-05-12 06 UTC** (binary search); `specific_humidity` has no 10 hPa chunk at any sampled init |
| completeness | 61/61 leads for `T` 500 hPa at 2026-05-20 12 UTC; 51/51 members at 400 hPa at 2026-11-27 18 UTC |
| chunking, message | (1, 1, 1, 721, 1440, 1), one global message; `temperature` 500 hPa lead 24 h: **604 562 bytes**; read **21.0 s** (first) and 7.4 s (second member), under load |

Only 17 months of history (4 inits/day): enough to compare with IFS/GEFS, not to train a post-processing model.

### 1.3 GEFS: dynamical.org virtual 0.5 deg (`noaa-gefs-forecast-16-day-0-5-degree-virtual`, group `pressure_level`)

Virtual chunk container `s3://noaa-gefs-pds/` (anonymous). Output of `audit_upper_air.py gefsv`.

| Item | Value (measured) |
|---|---|
| dims | init_time 9007 x member 31 x lead_time 105 x lat 361 x lon 720 x level 31 |
| inits | 2020-10-01 00 UTC .. 2026-11-30 12 UTC, 00/06/12/18 UTC |
| lead steps | 105: 3-hourly to 240 h, then 6-hourly to 384 h |
| variables | `temperature`, `relative_humidity`, `specific_humidity`, `wind_u`, `wind_v`, `geopotential_height`, `vertical_velocity`, `absolute_vorticity`, `cloud_mixing_ratio`, `ozone_mixing_ratio`, **`icing_probability`, `icing_severity`** (12) |
| levels | 31 (1000 ... 1 hPa); `relative_humidity` stops at 10 hPa; `icing_*` only 800, 700, 600, 500, 400, 300 hPa |
| coverage | at every sampled init (2020-10-01, 2024-08-08, 2026-11-27) all 31 levels of `T, U, V, GH`, 26 of `RH` and the 6 `icing_*` levels have a chunk; 105/105 leads for `T` 500 hPa; 31/31 members at 400 hPa |
| message size and read time | `temperature` 500 hPa, lead 24 h: **113 635 bytes**, read **4.2 s** (first) and 0.4 s (second member), under load |

`ICIP` / `ICSEV` are NCEP model diagnostics (icing potential and severity); their exact definition and whether
they are comparable between GEFS versions was **not verified**. They are a model product, not an observation.

### 1.4 GEFS on AWS (`s3://noaa-gefs-pds`, anonymous HTTPS, `.idx` files, byte-range reads)

Output of `audit_upper_air.py gefsaws`.

| Item | Value (measured) |
|---|---|
| history | folders from **2017-01-01** (flat layout `gefs.YYYYMMDD/HH/gec00.t00zpgrb2af06`, GEFS v11); both layouts exist on 2020-09-23; the current `atmos/pgrb2ap5` + `atmos/pgrb2bp5` layout (GEFS v12) from **2020-09-24**. In the old layout `pgrb2a` has the same 10-11 standard levels as today's `pgrb2a`; its `pgrb2b` was **not verified** |
| members | `gec00` (control) + `gep01 ... gep30` = 31, plus `geavg` |
| steps (00 UTC, `gep01`) | 181: 3-hourly to 240 h, 6-hourly to 840 h (35 days) |
| `pgrb2ap5` (0.5 deg, 85 records, 14.5 MB per file) | `TMP` and `RH`: 10, 50, 100, **200, 250, 500, 700, 850**, 925, 1000; `UGRD`/`VGRD`: also 300 and **400**; `HGT`: also 300; no 600, 400, 300 or 150 hPa for `TMP`/`RH` |
| `pgrb2bp5` (0.5 deg, 505 records, 97.7 MB per file) | `TMP`: 150, 300, 400, 600 (+ 350, 450, ... and the stratosphere); `RH`: 150, 300, 400, 600 ...; `SPFH` every 50 hPa 1000-100; `UGRD`/`VGRD`: 150, 350, 450, 550, 600 ... (not 200-400, which are in `a`); `HGT`: 150, 400, 600; **`ICIP`, `ICSEV`: 300, 400, 500, 600, 700, 800 hPa** (the `.idx` lists them at 2020-10-01, 2021-10-01, 2023-06-01, 2025-06-01 and 2026-06-01) |
| field size (compressed message, `.idx` offsets, 33 requested var/level pairs) | min 112 221, median 174 393, max 258 216, mean **182 792 bytes** (TMP ~120 kB, RH ~226 kB, UGRD/VGRD ~185 kB, HGT ~212 kB) |
| one range read | `TMP` 500 hPa: HTTP 206, 119 146 bytes, **0.69 s**; `RH` 300 hPa (in `pgrb2b`): 237 862 bytes, **0.91 s**; one `.idx` read 0.41-0.45 s. The bytes are valid GRIB2: `gribberish.parse_grib_array` decodes 259 920 values = 361 x 720 |

All requested fields exist in the 0.5 deg files for **all five icing levels, all five CAT levels and all four
contrail levels** (no missing level in the 33 pairs checked). GEFS resolution (0.5 deg, ~55 km) is coarser than
IFS ENS (0.25 deg); for CAT diagnostics from horizontal gradients (Ellrod) that is a real limitation.

### 1.5 Cheaper archive? WeatherBench2 on GCS (`gs://weatherbench2/datasets/`, anonymous HTTPS)

Output of `audit_upper_air.py wb2`; the data-guide page <https://weatherbench2.readthedocs.io/en/latest/data-guide.html>
(accessed 2026-11-30) says the ensembles were downloaded from TIGGE and "can only be used for research purposes".

| Dataset | Content | Period | Verdict |
|---|---|---|---|
| `ifs_ens/2016-2024-1440x721.zarr` (0.25 deg), `...-240x121_equiangular_with_poles_conservative.zarr` (1.5 deg), `...-64x32...` | 50 perturbed members (no control), init 00 and 12 UTC (6576 inits), steps 0-360 h every 6 h (61), **levels 500, 700, 850 hPa only**; `T, RH, Q, U, V, Z, wind speed` + surface | 2016-01-01 00 UTC .. **2024-12-31 12 UTC** | Useful for icing only (and 2016-2024 overlaps the PIREP archive; **US only**). Nothing above 500 hPa. Licence CC BY-NC 4.0 (file `datasets/ifs_ens/LICENSE`, "Data from ECMWF TIGGE") |
| `ifs_ens/2018-2022-*`, `ens/` (mean) | older copies / means | 2018-2022 | superseded |
| `gencast`, `neuralgcm_ens`, `fgn` | ML ensembles (not IFS) | 2020 / 2020 / 2022 | not useful as a verification archive |
| `ifs_extended_range`, `hres`, `metar` | other | not audited | `metar/` has a zarr METAR set 2001-07..2024-01 (not needed: IEM METAR is already used) |

Measured layout and cost for `temperature`:

| Version | chunk (init, 50 members, 8 or 1 steps, 3 levels) | sampled chunks present | read |
|---|---|---|---|
| 0.25 deg | `[1, 50, 1, 3, 721, 1440]` = 1 step, all members, 3 levels: median object **298 MB** (compressed, Blosc lz4) | 333 of 427 (78 %) over 7 sampled inits (42-50 of 61 per init) | not timed |
| 1.5 deg | 8 steps x 50 members x 3 levels x 121 x 240 floats = 34 848 000 values, **90 MB** per chunk | 47 of 56 (84 %) over the same 7 inits (5-8 of 8) | one chunk: 90 098 271 bytes in 22 s (4.1 MB/s; 34 s in an earlier probe), decoded exactly 34 848 000 floats, no NaN |

Missing chunks are objects that do not exist (all-fill chunks are normally not written; the reason for these gaps
was **not verified**). A design that needs steps 24-48 h reads 2 chunks per variable and init at 1.5 deg
(180 MB) or 5 chunks at 0.25 deg (1.5 GB): icing (T, RH) for 104 inits is ~37 GB at 1.5 deg and ~310 GB at 0.25 deg.
At the measured 4.1 MB/s the 1.5 deg icing read is ~2.5 h (the 0.25 deg figure was not timed).

### 1.6 Cost of the sample design

Design: **1 init per week x 104 weeks, steps 24-48 h every 6 h (5 steps), all members**. Message counts are
exact (variables x levels x members x steps x inits); the time is serial, at the measured per-message time
(IFS: 3.5 s per message, the first-read time; later reads of other members took 1.7-2.2 s; GEFS: 0.80 s per range read + 2 `.idx` reads of 0.43 s per member-step, since each design needs
fields from both `pgrb2a` and `pgrb2b`). Parallel readers were not tested under the load of the day.
Variables: icing `T, RH`; CAT `U, V, T, GH` (Ellrod and a Richardson number need the horizontal gradients and
the vertical shear, hence the winds and the thickness); contrails `T, RH` (`RH` w.r.t. ice must be derived; the
reference phase of each model's `RH` was **not verified**).

| phase | source | fields per member-step | messages | serial time (3.5 s/msg IFS, 0.80 s/range + 0.43 s/.idx GEFS) |
|---|---|---|---|---|
| icing | IFS ENS virtual, all levels (only from the expansion date) | 2 vars x 5 levels [850, 700, 600, 500, 400] | 265,200 | 258 h |
| icing | IFS ENS virtual, old level set (from 2024-04) | 2 vars x 3 levels [850, 700, 500] | 159,120 | 155 h |
| icing | GEFS on AWS 0.5 deg (2020-09 on) | 2 vars x 5 levels [850, 700, 600, 500, 400] | 161,200 | 40 h |
| cat | IFS ENS virtual, all levels (only from the expansion date) | 4 vars x 5 levels [400, 300, 250, 200, 150] | 530,400 | 516 h |
| cat | IFS ENS virtual, old level set (from 2024-04) | 4 vars x 3 levels [300, 250, 200] | 318,240 | 309 h |
| cat | GEFS on AWS 0.5 deg (2020-09 on) | 4 vars x 5 levels [400, 300, 250, 200, 150] | 322,400 | 75 h |
| contrails | IFS ENS virtual, all levels (only from the expansion date) | 2 vars x 4 levels [300, 250, 200, 150] | 212,160 | 206 h |
| contrails | IFS ENS virtual, old level set (from 2024-04) | 2 vars x 3 levels [300, 250, 200] | 159,120 | 155 h |
| contrails | GEFS on AWS 0.5 deg (2020-09 on) | 2 vars x 4 levels [300, 250, 200, 150] | 128,960 | 33 h |

Remarks. (a) One IFS message yields the whole globe: there is no saving from reading one airport or one route,
the unit of cost is the message. (b) The IFS window with all levels starts at 2025-01-14 12 UTC (about 98 weeks to 2026-11-30), so the "all levels"
rows are an upper bound for a 104-week design and must be truncated to ~98 weeks; the "old level set" rows can
use the 140 weeks since 2024-04. (c) The GEFS download volume is small (icing 29.5 GB, CAT 58.9 GB, contrails 23.6 GB over the whole design);
the cost is request latency, which parallel readers could attack (not tested). (d) For the same period GEFS gives 31 members at 0.5 deg, IFS 51 at 0.25 deg.

## 2. Verification data

### 2.1 PIREPs (IEM archive)

Source: <https://mesonet.agron.iastate.edu/cgi-bin/request/gis/pireps.py> (CSV), download page
<https://mesonet.agron.iastate.edu/request/gis/pireps.php> (accessed 2026-11-30). Output of `audit_upper_air.py pirep`.

- **Archive start:** the page says December 2000. Weekly probes (03-03..03-10) returned 0 rows in 2000, 28 036
  in 2001, 16 978 in 2002, **310 in 2003**, 9 745 in 2006, 8 362 in 2010, 7 313 in 2015, 16 496 in 2020. The page
  states the archive "should not be considered complete" and that the 2003-2015 backfill is incomplete.
- **Fields (CSV):** `VALID, URGENT, AIRCRAFT, REPORT (raw text), ICING, TURBULENCE, ATRCC, PRODUCT_ID, FL, LAT, LON`.
  `ICING`/`TURBULENCE` were added in 2023-01 (page change log), so the parsed intensity fields are reliable only
  from then; earlier years need parsing `REPORT`. `FL` is **feet** (FL270 -> 27000), one value per report; icing layer
  base/top and the tops exist only inside `REPORT`.
- **Coding:** free text, not a code list. Top raw strings: `NEG`, `LGT RIME`, `TRACE RIME`, `MOD RIME`, `LGT MX`,
  `LGT CLR`; turbulence `NEG`, `MOD`, `LGT CHOP`, `CONS LGT CHOP`, `MOD CHOP`, `LGT`, `SMOOTH`. Intensity must be
  parsed from the string (the script keeps the highest intensity mentioned; `CHOP` is not CAT).
- **Location:** the decoder is "crude" (does not handle magnetic north, may err on VOR baselines), reports with an
  unknown location are `None` lat/lon (since 2020-01) and a navaid error that put reports in Florida was fixed in
  2025-02 (IEM page). In the sample 0.02 % have no lat/lon and 11.8 % no `FL`.

Sample: 8 weeks (week of the 15th of Jan/Apr/Jul/Oct 2024 and of the 13th-14th of the same months of 2025),
162 396 reports. **Extrapolation = x52 of the weekly mean, four weeks per year, one per season; seasonality is not
resolved, treat as an order of magnitude.**

| Quantity | Sample (8 weeks) | Extrapolated per year |
|---|---|---|
| all reports | 162 396 (20 300/week; 2024 17 822/week, 2025 22 776/week) | ~0.93 M (2024), ~1.18 M (2025) |
| `ICING` field filled | 32 236 (19.9 %): NEG 14 128 (**43.8 %**), LGT 11 701, MOD 3 182, TRACE 2 080, SEV 72, unparsed 1 073 | ~210 k (positives ~110 k) |
| `TURBULENCE` field filled | 92 014 (56.7 %): NEG 29 647 (**32.2 %**), LGT 29 965, MOD 30 019, SEV 1 037, EXTRM 44, unparsed 1 302 | ~600 k |
| turbulence at FL>=180 | 57 369 filled: NEG 16 213, LGT 20 879, MOD+ 19 891; text contains `CAT`: **1 351** | MOD+ ~129 k; CAT-tagged ~9 k |
| icing at FL 030-250 with a filled field | 23 771 | ~155 k |
| icing positives: FL quantiles 5/50/95 % | 3 000 / 12 000 / 25 000 ft (NEG: 1 000 / 11 000 / 33 000 ft) | |
| geography | 90.7 % inside a CONUS box; **12 inside a Europe box (34-72N, 12W-40E), 9 inside a Spain box** | |

The 12 Europe-box reports are trans-Atlantic reports with positions such as `4200N0500W` (the decoder places them at
5 W; whether this is a decoding error or the pilot's typo was **not verified**), not reports from European airspace.
There is no public PIREP archive for Spain/Europe in this source.

### 2.2 Objective turbulence data

| Source | What | Public? (evidence) |
|---|---|---|
| NOAA MADIS ABO (aircraft-based observations) | In-situ EDR (`MEDEDR`, `MAXEDR`), US carriers and AMDAR incl. BA, KLM, Air France, SAS, Lufthansa | <https://madis.ncep.noaa.gov/madis_acars.shtml> (2026-11-30): data "either available to the public or restricted by the airlines"; an application form and accounts exist; hourly files, complete ~13 h after the hour. The page says nothing on an archive: **historical access not verified**, European EDR share **not verified** |
| NCAR in-situ EDR climatology | 2014 AMS paper, >137 million archived EDR reports through 2013 | UCAR record: "restricted to the United States"; reuse needs AMS permission (search result, <https://ckanprod.data-commons.k8s.ucar.edu/dataset/8c1b5817-b8ea-47ad-a066-3ec80db4ac53>) |
| IATA Turbulence Aware | EDR platform | not a public dataset: airlines own their data (<https://www.iata.org/en/services/data/safety/turbulence-platform/meteo/>) |
| NOAA GTG | model diagnostic (what a "ground truth" would be only for the diagnostic itself) | GRIB2 on NOMADS (rolling); **no public multi-year archive found** (AWC archive view covers days to weeks; <https://aviationweather.gov/graphics/help.html>) |
| E-AMDAR / Europe | EDR monitoring by EUMETNET E-ABO | only slide decks found; **no public European EDR dataset found** |

Reading: for CAT the only public, multi-year, location-resolved "truth" is the US PIREP archive (subjective, sparse
over Spain-equivalent airspace, biased to positive reports above FL180). EDR through MADIS is the thing to try for an
objective dataset (a registration is needed to find out what the archive holds); until then CAT cannot be verified at
all over Spain.

### 2.3 Icing references

| Source | What | Public? |
|---|---|---|
| NCEP CIP / FIP (AWC) | analysis / forecast icing product | the search found no public archive on AWS / NOAA NODD; **not verified** |
| GEFS `ICIP` / `ICSEV` | NCEP icing diagnostic from the GEFS members, 300-800 hPa | yes (section 1.3-1.4); a model product, so it can be a **predictor/benchmark**, not a verification truth |
| Europe | no European PIREP or icing-observation archive found | none |

## 3. Contrails and ISSR

### 3.1 Contrail datasets

| Dataset | Period / coverage | Size / access | Overlap with 2024-2026 over Spain |
|---|---|---|---|
| **OpenContrails** (Ng et al. 2023/24, GOES-16 ABI) | scenes randomly sampled **April 2019 to April 2020**, latitudes -50..50, longitudes -135..-30 (Americas), day and night; 20 544 train + 1 866 validation scenes of 256 x 256, 4 labelers (>= 3 agree); ERA5 used to choose scenes (<https://ar5iv.labs.arxiv.org/html/2304.02122>) | `gs://goes_contrails_dataset/20230419/` (967 GB TFRecords, 200 objects) and `20250305/` (286 GB, 200 objects, README: update 2025-03-05); LICENSE file = **CC BY 4.0**; GOES-16 data free to redistribute | none: wrong region and period; ensemble archives start 2020-10, so not even the GEFS archive overlaps |
| **SEVIRI Europe** (Santos Gabriel et al., ESSD 2026) | Meteosat-10, "January 2013 through February 2018 and March 2023 through March 2024"; 140 scenes of 256 x 256, mainly Europe and the North Atlantic, 14 labelers, 3 per image (>= 2 agree); PNG, NetCDF, GeoJSON, CSV; <https://essd.copernicus.org/articles/18/2397/2026/essd-18-2397-2026.html>, Zenodo <https://doi.org/10.5281/zenodo.17669443> | size and Zenodo licence **not verified** | none with IFS virtual (starts 2024-04-01); with GEFS only the 2023-03..2024-03 part, number of scenes in it **not verified** |
| Landsat-8 contrails (McCloskey et al. 2021) | 3 431 or 4 289 scenes (two pages disagree); period, region, download and licence **not stated** on the pages read (<https://research.google/pubs/a-human-labeled-landsat-contrails-dataset/>) | **not verified** | **not verified** |

"Hoffman et al." was not found as a contrail-dataset author; no 2024-2026 open contrail label set for Europe was found.

### 3.2 In-situ humidity

| Source | Facts | Usefulness for ISSR over Spain |
|---|---|---|
| **IAGOS** (<https://www.iagos.org/iagos-data/>, 2026-11-30) | "free for non-commercial users" after registration and acceptance of the data protocol; portal run by AERIS; humidity (ICH capacitive sensor in IAGOS-CORE, since 2011; MOZAIC H2O record from 1994); near-real-time through WIS; downloads NetCDF/NASA Ames (older abstract) | the only open in-situ humidity at cruise level; **whether flights over Spain in 2024-2026 are in the archive, and the delay of the validated level, was not verified** |
| **IGRA2 radiosondes** | station list: Madrid-Barajas **SPM00008221, 1950-2026, 48 020 soundings**; also Barcelona Servei (2007-2026), Huelva (2018-2026), Tenerife-Guimar (2002-2026) and others; `data-por` and `derived-por` zips for 08221 (35 MB and 73 MB), last modified 2026-11-29/30; the format carries `PRESS, GPH, TEMP, RH, DPDP` (<https://www.ncei.noaa.gov/pub/data/igra/data/igra2-data-format.txt>) | daily-ish launches at one point, so sample size for ISSR is small (counts per year not verified). Humidity caveat: capacitive radiosonde RH at cold UT temperatures is uncertain (dry bias of 3-4 % on RS92, time-lag corrections, icing of the sensor read too high; <https://www.mdpi.com/2072-4292/13/2/173>); no RH-over-ice uncertainty for RS41 below -40 C was found, so **ISSR frequency from radiosondes is a weak verification** |
| University of Wyoming soundings | six probes of the new `wsgi/sounding` endpoint for 08221 (2025-06-15 and 2026-11-29, 00/12 UTC, `src=BUFR` and `UNKNOWN`) returned "Unable to retrieve" | **not verified**; use IGRA2 |

## 4. ADS-B trajectories

Output of `audit_upper_air.py contrails` (OpenSky and adsb.lol probes) and the cited pages.

| Source | Access | Limits and terms | Fit for "which flights crossed ISSRs over Spain on a given day" |
|---|---|---|---|
| **OpenSky REST** (<https://openskynetwork.github.io/opensky-api/rest.html>, 2026-11-30) | OAuth2 client credentials; anonymous works for live `states/all` (probe: Spain box, 321 aircraft, 3 credits of 400) | credits per day: anonymous 400, standard 4 000, active feeder 8 000, licensed 14 400/h. Anonymous `flights/all` and `tracks` for 2025-06-15: **HTTP 403 "You cannot access historical flights / tracks"**. Registered: `states/all` only 1 h back; `flights/all` <= 2 h; `flights/aircraft` and arrivals <= 2 days (nightly batch); `tracks` experimental, <= 30 days back | no |
| **OpenSky Trino** (<https://openskynetwork.github.io/opensky-api/trino.html>) | free for university-affiliated researchers, governmental organisations, aviation authorities, after an application ("My OpenSky > Request Data Access"); commercial users need a licence | `state_vectors_data4` since 2013, `flights_data4` since 2016; always filter the `hour`/`day` partition; max 2 concurrent + 2 queued queries, 30 min per query, 100 GB scan limit; bulk extractions discouraged | **yes**, for selected days or weeks: query a Spain box x hours; acceptance of a personal/master's project application is **not verified** |
| **ADS-B Exchange** (<https://www.adsbexchange.com/data-products/sample-data/>) | "complete data from the 1st of each month are made available free of charge"; gzip JSON; archive since 2020-03 (5-s readsb history from 2020-05) | licence not stated on that page; their terms require written authorization for commercial use (search result) | only the 1st of each month: a very small, arbitrary sample |
| **adsb.lol** `globe_history` (<https://github.com/adsblol/globe_history>) | GitHub releases, one global day per release (prod/staging tarballs split in 2 GB parts), **ODbL-1.0** (repo also lists CC0-1.0); repos per year (`globe_history_2024/2025/2026`) | observed sizes: 2024-12-30 2.07 GB, 2025-12-30 3.2 GB, 2026-11-29 ~3.0-3.4 GB per day (whole world); start date and trace resolution **not stated / not verified**; coverage over Spain **not verified** | **yes**, for a handful of days: download, filter to a Spain box, join with the forecast ISSR mask |
| traffic library sample data | (not checked) | **not verified** | |

What "usable" means: ADS-B gives position and altitude (and sometimes Mode-S derived wind/temperature). Overlaying it on an
ensemble ISSR probability field shows **modelled exposure** (how many flights would have crossed a region with
P(RHi > 100 %) above a threshold), **not** an observed contrail or an observed ISSR. Observed truth needs satellite
labels (none for Spain 2024-26) or in-situ humidity.

## 5. Feasibility per phase

| Phase | What can be verified, where | Sample size | Cost | Cannot be done |
|---|---|---|---|---|
| **4 icing** | Over **CONUS**: GEFS (31 members, all 5 levels, native `ICIP`/`ICSEV`) and the IFS archives vs. IEM PIREPs. WB2 `ifs_ens` 2016-2024 (3 levels, 1.5 deg) allows a long US sample cheaply | PIREPs: ~210 k icing-filled reports/yr (44 % NEG, ~110 k positives) | WB2 1.5 deg: ~37 GB, ~2.5 h for the design; GEFS: 161 200 range reads ~40 h serial (~30 GB) | verification over Spain/Europe (no icing observations); a claim of skill in Spanish airspace |
| **5 CAT** | Over **CONUS**: PIREPs above FL180 (MOD+ ~129 k/yr but `CAT`-tagged only ~9 k/yr; CHOP/unspecified dominate); GEFS 0.5 deg (all levels) | as left | GEFS 322 400 range reads ~75 h serial (~59 GB); IFS needs the post-expansion window for 400/150 hPa | verification over Spain; objective EDR (only MADIS, access unconfirmed); WB2 has nothing above 500 hPa |
| **6 contrails** | ISSR/RHi **forecast climatology and calibration vs. radiosondes (IGRA2 08221)** and, if registration works, IAGOS; GEFS or IFS (post-expansion) levels 300-150 hPa | radiosondes at one site; IAGOS size not verified; contrail labels: SEVIRI 140 scenes, no 2024-26 overlap | GEFS 128 960 reads ~33 h serial (~24 GB) | verifying **persistent contrail formation** over Spain 2024-26 (no labels); a contrail-skill claim |
| **6 ADS-B** | exposure maps for selected days: OpenSky Trino (if approved) or adsb.lol daily archives (2-3 GB each) | a handful to tens of days | a few GB per day | continuous 2-year flight-level exposure; observed contrails |

Recommendation, in order of value:

1. **Use GEFS as the common ensemble for phases 4-6** (one archive, 31 members, 2020-10 onward, all levels, cheap bytes);
   add IFS ENS only for the window in which its levels exist and only if the 51-member 0.25 deg gain is worth a read of a whole 0.6 MB global message
   (2-5 s in these probes) per field instead of a 0.1-0.26 MB byte range (~1 s).
2. **Re-scope verification claims.** Icing and CAT: report skill **against US PIREPs** and say so; do not claim Spanish
   verification. Contrails: calibrate **RHi / ISSR probabilities** against radiosondes (Madrid 08221 and the other
   Spanish stations) and, if IAGOS access works, IAGOS; present contrail persistence as a forecast diagnostic
   without observational skill.
3. Treat ADS-B as an **illustration** (selected days), not a verification layer.
4. Before building: (a) check whether MADIS EDR can be fetched for a past month; (b) apply for OpenSky Trino
   access; (c) register at IAGOS and list the 2024-2026 flights over Europe; (d) decide on the WB2
   `CC BY-NC 4.0` constraint if the repository is published.

## 6. Not verified

IFS/AIFS RH reference phase (water vs. ice); the definition and version-stability of `ICIP`/`ICSEV`; why WB2 chunks
are absent; parallel read throughput; the 0.25 deg WB2 read time; the old GEFS v11 `pgrb2b` content; IAGOS
2024-26 Europe coverage and validated-data delay; MADIS historical EDR access and the European share; any CIP/FIP/GTG
public archive; Landsat contrail dataset period and download; SEVIRI dataset size; OpenSky Trino approval for a
personal project; adsb.lol start date and Spain coverage; traffic-library sample data; radiosonde sounding counts per
year; University of Wyoming service for 08221.

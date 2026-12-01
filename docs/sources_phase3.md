# Phase 3 (low visibility / fog, LVP): data audit

Audit date: **2026-11-30**. Everything below was measured or read on that day by
[`scripts/audit_phase3.py`](../scripts/audit_phase3.py) (`metar`, `dyn`, `timing`, `virtual`
parts) or quoted from the cited AIP pages. No bulk download was made; model reads are
single-point probes. Items not found are said so.

## 1. Official LVP criteria (ENAIRE AIP, primary source)

Source: ENAIRE AIP Espana, AD 2 pages, section "LOW VISIBILITY PROCEDURES (LVP)" inside the
flight-procedures item (AD 2.22 by position: the LEMD page cites noise procedures as AD 2.21
just before it; the HTML has no item numbers on the headings). WEF 26-NOV-26, AIRAC AMDT 11/26.
Accessed (plain HTTPS GET) **2026-11-30**.

- LEMD: <https://aip.enaire.es/AIP/contenido_AIP/AD/AD2/LEMD/LE_AD_2_LEMD_en.html>
- LEMG: <https://aip.enaire.es/AIP/contenido_AIP/AD/AD2/LEMG/LE_AD_2_LEMG_en.html>

| | LEMD | LEMG |
|---|---|---|
| Precision category | CAT II/III approach and landing on **32R, 32L, 18R, 18L** (ILS CAT III on all four; AD 2.14/2.18 text: "suitable for CAT II and III operations by those air operators whose operating minima have been approved"). Low-visibility take-off (LVTO, RVR < 550 m) from 36R, 36L, 14R, 14L | **CAT I only** (ILS CAT I on 12, 13, 31; GBAS CAT I). No CAT II/III runway. Take-off allowed on 13/31 and 30 in low visibility; "if RVR is below 125 m, no take-offs will be cleared" |
| LVP activation (manoeuvring area) | RVR **<= 700 m** on at least one transmissometer of the runways in use, **or** visibility < 800 m if transmissometers are out of service, **or** cloud ceiling **< 300 ft** (METAR/SPECI) or cloud height < 300 ft on a threshold ceilometer. The TWR supervisor may decide not to implement when RVR is < 700 m (never < 600 m) at one take-off runway end with good visibility elsewhere | "in any case whenever the RVR at any transmissometer is **550 m or below**" (or visibility **<= 800 m** when all transmissometers are out of service) |
| LVP activation (apron) | visibility <= 400 m on the apron equipment (or nearest RVR) | not stated |
| Cancellation | cumulative: RVR > 800 m on all transmissometers (or METAR visibility if all out), ceiling >= 400 ft, **and** an improving trend (TAF without PROB: visibility >= 1500 m and ceiling >= 800 ft, or TREND VIS >= 1500 m / ceiling >= 800 ft followed by such a TAF) | RVR >= 750 m on all transmissometers for 5 consecutive minutes (if out of service: VIS >= 800 m and METAR TREND (2 h) VIS >= 1000 m) |
| Preparation phase | **Not defined** in the AIP text (no "preparation"/"phase" wording in the LVP section of either page). LEMG mentions "Phase III of the LVP" only in a push-and-hold remark (AD 2.20), without defining the phases | same |

Consequences for the event definitions (section 4): the LVP trigger is an **RVR/ceiling**
criterion that the METAR carries (RVR groups for any report with visibility < 1500 m); a
visibility-only proxy is a fair, slightly noisier substitute. The METAR cannot show the
ceilometer-at-threshold values, so the LEMD ceiling rule is approximated by the METAR ceiling.

## 2. Observations: METAR (IEM archive, `DATA_DIR/metar/{LEMD,LEMG}.parquet`)

Parsing: visibility from the METAR text (4-digit group, CAVOK = 9999; `vsby` of IEM is in statute
miles and is not used), RVR groups `R\d\d[LRC]?/[PM]?\d{4}(V[PM]?\d{4})?[UDN]?`, ceiling = lowest
BKN/OVC/VV (100-ft steps, so "< 200 ft" is the same as "<= 100 ft"), FG/BR from the weather
groups (the "FG" row includes shallow/partial `MIFG BCFG PRFG VCFG`, i.e. it is not a visibility
event by itself). The TREND part (NOSIG/TEMPO/BECMG) and RMK are cut before parsing.
Local day = Europe/Madrid. **Episode** = run of event reports with gaps of less than 6 h.
Every number in this section is reproduced by `python scripts/audit_phase3.py metar`.

### 2.1 What the archive contains (reporting drift, the equivalent of the wind finding)

There is a hard break, identical at both airports: reports up to **2011-12-20** are
**reconstructed NOAA ISD (DS3505) reports** (text ends in `IEM_DS3505`, US style: `4SM`, `A3012`
pressure), the genuine Spanish METAR starts on 2011-12-20 (2010-2011 mixes both: the ISD share is
0.92 in 2010 and 0.61 in 2011).

| | ISD era (2005 .. 2011-12-20) | METAR era (2011-12-20 ..) |
|---|---|---|
| Visibility | statute miles, only 8 distinct values below 3 km (LEMD: 0, 201, 402, 604, 805, 1609, 2012, 2414 m); 5-15 % of reports have no visibility (`vis_ok` 0.85-0.97); `< 1500 m` really means `<= 0.5 SM` (805 m) | metres, 100 % present (LEMG 2012: 99.9 %) |
| RVR groups | none | present in 100 % of reports with visibility < 1500 m (0.87-1.00 per year at LEMG, 0.98-1.00 at LEMD) |
| Cloud groups / ceiling | none (0 % of reports; 8 % in 2010, 39 % in 2011 as the METAR starts to mix in) | 100 % |
| Weather codes (FG, BR) | none | 100 % |

So FG/BR codes, RVR, ceiling and any LVP-type criterion exist **only from 2012**; before that only a
coarse visibility is available. The yearly event counts of visibility < 1500 m in the ISD years
(LEMD 11-78 reports/year) are not comparable with the METAR years and should not be pooled.
Within the METAR era the report count per year is stable (17.3-17.8 k) and RVR coverage of low-visibility
reports is stable, so there is **no wind-like reporting drift after 2012**; what varies is the
weather (LEMD visibility < 1500 m: 6 to 22 event days per year, 2020 the maximum; LEMG: 4 to 21,
2012 the maximum).

RVR share of all reports in the METAR era: LEMD 0.82 %, LEMG 0.42 % (these are the low-visibility reports;
median of the lowest RVR 1000 m at LEMD, 800 m at LEMG).

### 2.2 Event counts, forecast window (2020-10 .. 2026-11-30, the span of the IFS/GEFS archives)

Days = distinct local days with >= 1 event report; hours = distinct UTC hours; "LVP-proxy" uses the
AIP rules of section 1 on the METAR (LEMD: lowest RVR <= 700 m, or visibility < 800 m in a report
without RVR groups, or ceiling < 300 ft; LEMG: lowest RVR <= 550 m, or visibility <= 800 m in a report without RVR).

| Event | LEMD reports | LEMD days | LEMD episodes | LEMD hours | LEMG reports | LEMG days | LEMG episodes | LEMG hours |
|---|---|---|---|---|---|---|---|---|
| vis < 1500 m | 584 | 75 | 70 | 311 | 362 | 58 | 56 | 183 |
| vis < 800 m | 345 | 55 | 49 | 208 | 230 | 43 | 43 | 132 |
| vis < 550 m | 253 | 48 | 43 | 155 | 186 | 36 | 36 | 111 |
| vis < 300 m | 123 | 25 | 23 | 78 | 99 | 23 | 23 | 64 |
| RVR <= 550 m | 171 | 52 | 47 | 112 | 169 | 38 | 36 | 104 |
| RVR <= 700 m | 285 | 61 | 55 | 175 | (not defined for LEMG) | | | |
| ceiling < 200 ft (<= 100 ft) | 338 | 46 | 40 | 175 | 249 | 39 | 37 | 135 |
| ceiling <= 200 ft | 546 | 68 | 62 | 281 | 322 | 41 | 39 | 157 |
| ceiling < 100 ft | 1 | 1 | 1 | 1 | 0 | 0 | 0 | 0 |
| fog code FG (incl. MI/BC/PR/VC) | 1144 | 140 | 133 | 588 | 632 | 71 | 71 | 318 |
| FZFG | 53 | 8 | 8 | 30 | 0 | 0 | 0 | 0 |
| **LVP-proxy (AIP)** | **673** | **90** | **84** | **352** | **179** | **39** | **37** | **110** |

Whole METAR era (2011-12-20 .. 2026-11-30, 14.9 years; useful for climatology, not for forecast training):
LEMD vis < 1500 m 164 days / 155 episodes, vis < 550 m 102 / 96, LVP-proxy 186 / 177;
LEMG vis < 1500 m 136 / 131, vis < 550 m 74 / 70, LVP-proxy 78 / 73.

Event days per year (METAR era, vis < 1500 m / vis < 550 m / LVP-proxy):
LEMD 2012-2026: 10/6/12, 9/6/8, 6/2/8, 6/3/7, 13/9/16, 9/6/11, 14/9/16, 10/5/6, 22/15/22, 15/8/18, 9/5/9, 12/10/16, 12/8/17, 8/6/9, 9/4/11 (2026 to Nov 30).
LEMG 2012-2026: 21/14/14, 4/1/3, 10/4/5, 10/6/3, 6/1/1, 6/1/1, 10/5/5, 4/1/2, 9/6/7, 12/10/8, 16/10/11, 8/4/5, 7/5/4, 7/1/4, 5/4/4.

### 2.3 Seasonal and diurnal structure (forecast window)

- **Month** (Jan..Dec, event days): LEMD vis < 1500 m `27 2 2 1 1 0 0 0 1 5 17 19`; LEMD LVP-proxy `29 5 8 1 0 1 0 0 0 3 20 23`;
  LEMG vis < 1500 m `7 5 6 3 4 1 1 1 5 3 12 10`; LEMG LVP-proxy `6 4 1 1 2 1 1 1 4 2 10 6`.
  At LEMD the events are almost entirely **November-February (72 of 90 LVP-proxy days are in Nov, Dec and Jan)**: effectively 6 winters of
  data. LEMG is less seasonal but also peaks Nov-Jan.
- **Local hour** (reports): LEMD vis < 1500 m is concentrated 00-11 local (maximum 06-10), almost none 12-18; vis < 550 m none 12-18.
  LEMG is similar with a maximum 04-09 local. So fog is a night/morning phenomenon: the relevant forecast target is
  "event between 00 and 12 UTC-ish of the day", and leads 12-36 h of the 00 UTC init (and the 12 UTC init of
  the AIFS) are the useful ones.

### 2.4 Statistical feasibility

The forecast-window sample is **days**, not reports (reports within an episode are strongly dependent).
Independent episodes: LEMD 43-84 for the useful definitions, LEMG 36-56, only for ~6 winters.

- LEMD: vis < 1500 m (70 episodes), vis < 800 m (49), vis < 550 m (43), RVR <= 700 m (55) and the LVP-proxy (84) are
  workable with a handful of predictors and walk-forward by winter; vis < 300 m (23) is marginal.
- LEMG: vis < 1500 m (56 episodes) is workable; vis < 800 m / vis < 550 m (43 / 36) only with very few predictors
  (rule of thumb of ~10 events per predictor); vis < 300 m (23) and the LVP-proxy (37) are marginal and a
  per-winter walk-forward would leave folds with very few events.
- Both airports pooled (site as covariate or shared coefficients) roughly doubles the events and is the more credible route for the rare definitions.
- Ceiling < 200 ft has 40 (LEMD) / 37 (LEMG) episodes but it is a **low-stratus** event; the available ensembles have
  no ceiling except GEFS `geopotential_height_cloud_ceiling` (section 3), so it is only forecastable with GEFS.

## 3. Predictors

Open-dataset reads: `stac.dynamical.org`, nearest grid point, one tiny read each (`audit_phase3.py dyn` lists the metadata,
`timing` the reads). Grid 0.25 deg; IFS/AIFS chunks hold 32 x 32 grid cells x 85 (61) leads x 51 members for one init
(time-optimized layout), GEFS chunks 17 x 16 cells x 64 leads x 31 members. LEMD and LEMG fall in the **same** latitude chunk
but in different longitude chunks for IFS/AIFS (indices 22 and 21) and in different chunks for GEFS (11/44 and 12/43), so a read serves one airport only.

### 3.1 Time-optimized archives

| Model | Init range in archive | Members | Variables useful for fog | Missing for fog |
|---|---|---|---|---|
| IFS ENS `ecmwf-ifs-ens-forecast-15-day-0-25-degree` | 2020-10-15 .. today (daily 00 UTC) | 51 | `temperature_2m`, `dew_point_temperature_2m`, `total_cloud_cover_atmosphere`, `temperature_925hpa`, `temperature_850hpa`, `geopotential_height_925/850/500hpa`, `wind_u/v_10m`, `wind_u/v_100m`, `wind_gust_10m`, `pressure_reduced_to_mean_sea_level`, `pressure_surface`, `downward_long/short_wave_radiation_flux_surface`, `precipitation_surface`, `categorical_precipitation_type_surface` | visibility, low cloud cover, cloud base/ceiling, relative humidity, humidity at pressure levels, soil moisture |
| GEFS `noaa-gefs-forecast-35-day` | 2020-10-01 .. today | 31 | `relative_humidity_2m`, `temperature_2m`, `total_cloud_cover_atmosphere`, **`geopotential_height_cloud_ceiling`**, `precipitable_water_atmosphere`, `wind_u/v_10m`, `wind_gust_surface`, `pressure_reduced_to_mean_sea_level`, `downward_long/short_wave_radiation_flux_surface`, `minimum/maximum_temperature_2m` | visibility, dew point, low cloud cover, pressure-level variables |
| AIFS ENS `ecmwf-aifs-ens-forecast` | 2025-07-02 .. today (00/06/12/18 UTC) | 51 | `temperature_2m`, `dew_point_temperature_2m`, `total_cloud_cover_atmosphere`, `temperature_925/850hpa`, `geopotential_height_925/850/500hpa`, `wind_u/v_10m`, downward radiation | visibility, low cloud, ceiling, relative humidity |

Neither IFS nor GEFS nor AIFS in these archives provides a visibility variable: **visibility must be derived** (a
fog-risk index from `T2m - Td2m` or RH2m, wind speed, cloud cover, T925 - T2m inversion, radiative cooling) and the
statistical layer maps it to the observed event. GEFS ceiling is a model diagnostic and is the only direct ceiling/low-cloud predictor.

### 3.2 Virtual IFS ENS dataset (`...-0-25-degree-virtual`, GRIB files referenced from the ECMWF open-data buckets)

- **Coverage**: 2024-04-01 .. today, inits at 00 and 12 UTC, 85 leads (3-hourly to 144 h), 51 members; one chunk = one **global** 0.25 deg GRIB message per (init, lead, member).
  A point read therefore downloads a whole message.
- **Surface group** (selected): `temperature_2m`, `dew_point_temperature_2m`, `low_cloud_cover`, `medium_cloud_cover`, `high_cloud_cover`, `total_cloud_cover_atmosphere`,
  `precipitable_water_atmosphere`, `total_column_water_atmosphere`, `total_column_cloud_liquid_water_atmosphere`, `skin_temperature_surface`, soil temperature/moisture layers 1-4,
  `downward/net_long_wave_radiation_run_total_surface`, `pressure_reduced_to_mean_sea_level`, winds 10/100 m, gust, CAPE. **No visibility, no cloud base/ceiling variable**
  (searched names containing `vis`, `base`, `ceil`: none).
- **`pressure_level` group**: 14 levels (10 .. 1000 hPa; 850, 925, 1000 included): `temperature`, `relative_humidity`, `specific_humidity`, `geopotential(_height)`, `wind_u/v`,
  `vertical_velocity`, `divergence`, `relative_vorticity`. This is the only thing the time-optimized IFS archive lacks (RH and humidity aloft).
- **Are the cloud variables actually filled?** One-point reads (lead 6 h, member 0): `low_cloud_cover` and `medium_cloud_cover` are **NaN** at inits 2024-06-01, 2025-09-01 and 2026-10-01
  (missing chunks, not in the ECMWF open-data ENS feed); `total_column_cloud_liquid_water` NaN (2026-10-01); `total_cloud_cover_atmosphere` is NaN at every monthly init
  probed 2025-06-01 .. 2025-11-01 and finite at every monthly init probed from 2025-12-01 to 2026-11-01, i.e. about **one winter** (2025-26) of total cloud cover. Finite (single read each):
  `temperature_2m`, `dew_point_temperature_2m`, `skin_temperature_surface`, soil temperature/moisture layer 1, `downward_long_wave_radiation_run_total_surface`, `total_column_water_atmosphere`, `precipitable_water_atmosphere`, pressure-level `relative_humidity` (14 levels).
- **Can it be read?** Yes, after `uv pip install gribberish` into `~/.venvs/awr` (installed version 1.11.0, with `import gribberish.zarr` to register the codec) and opening the
  repository with `authorize_virtual_chunk_access` for **both** `s3://ecmwf-forecasts/` (anonymous S3) and `gs://ecmwf-open-data/` (anonymous GCS): chunks of 2025-09 resolve to
  the `gs://` bucket and fail with `InvalidInputError` if it is not authorised. The snippet is `open_collection(..., virtual=True)` in `audit_phase3.py`.
  (The package was installed into the shared venv; it changes nothing else there.)
- **Timing** (one init, while the bulk extraction was running, so pessimistic): 1 message 8.6 s (`temperature_2m`) to 35 s (`dew_point_temperature_2m`, first read); 6 leads x 5 members = 30 messages 4.9 s;
  14 pressure-level messages (one point, all levels) 40-85 s. A full forecast-window read for one variable is 27 leads (0-78 h, 3-hourly) x 51 members = **1377 messages per init**;
  at the best observed rate (30 messages / 4.9 s = 0.16 s) that is ~220 s per variable-init, i.e. ~59 h per variable for the ~970 00 UTC inits from 2024-04 (and ~hundreds of hours at the loaded single-message latency).
  This is not comparable with the 200 s per variable-**month** of the time-optimized archive.
- **Verdict**: nothing here is worth the cost for fog except pressure-level RH (925/1000 hPa), which can be derived from `T2m`, `Td2m` and `T925` of the time-optimized archive; skip it.

### 3.3 Open-Meteo collector (`~/aviation-weather-collector/data`)

Collected for both airports (2 sites x 96 hourly rows per file), all members. Only **one day exists so far** (the first files
are dated 2026-11-30), so it is useful from now on, not for training: with ~1 init per day and fog concentrated Nov-Feb, a usable
number of fog episodes (tens) needs several winters, and the earliest realistic point is the 2027-28 winter.

| Model (file) | Visibility | Low cloud | Dew point / RH | Members seen in the first files |
|---|---|---|---|---|
| `gfs025` (GEFS via Open-Meteo) | **yes** (`visibility`, 31 columns) | no | yes | 31 |
| `ukmo_global_ensemble_20km` | **yes** (18 columns) | no | yes | 18 |
| `ecmwf_ifs025` | no | **yes** (`cloud_cover_low`, 51 columns) | yes | 51 |
| `ecmwf_aifs025` | no | **yes** (51 columns) | yes | 51 |
| `gem_global` | no | no | yes | 21 |
| `icon_global_eps` | no | no | yes | 40 |
| `icon_eu_eps` | no | no | no | (cloud cover only) |

## 4. Extraction cost for 2020-10 .. 2026-11 (both airports, leads 0-78 h)

Reference measurements from this project's own wind extraction logs (`DATA_DIR/logs/extract_*.log`, 24 workers, both sites,
network shared with other jobs): IFS 196-532 s per month for 3 variables (median 96 s per variable-month in the 6 months done so far;
the figure used for planning, **200 s per variable-month**, is the one observed in the earlier wind run and is the conservative value);
GEFS median 31 s per month for 3 variables (10 s per variable-month; planning figure **30 s**); AIFS mean 169 s per month for 2 variables
(**85 s per variable-month**, 17 months). Single-point read latencies measured by `audit_phase3.py timing` (one init, one thread, 79 leads x 51 members,
2025-09-01 00 UTC, while the bulk extraction ran) were very noisy: IFS 1-53 s, GEFS 3.6-8 s, AIFS 2-137 s per variable-init; they do not scale linearly
(threads and chunk caching), so the monthly extraction figures above are the ones to use.

| Predictor set | Variables | Months | Planning cost (cons. / log-median) |
|---|---|---|---|
| IFS: `temperature_2m`, `dew_point_temperature_2m`, `total_cloud_cover_atmosphere`, `temperature_925hpa` (+ `temperature_850hpa`) (wind u/v already extracted) | 4 (5) | 74 | **4 x 74 x 200 s = 16.4 h** (5: 20.6 h); with 96 s: 7.9 h (9.9 h) |
| IFS optional: `downward_long_wave_radiation_flux_surface` | +1 | 74 | +4.1 h (+2.0 h) |
| GEFS: `relative_humidity_2m`, `temperature_2m`, `total_cloud_cover_atmosphere`, `geopotential_height_cloud_ceiling` | 4 | 74 | **4 x 74 x 30 s = 2.5 h**; with 10 s: 0.8 h |
| AIFS: `temperature_2m`, `dew_point_temperature_2m`, `total_cloud_cover_atmosphere`, `temperature_925hpa` (2025-07 onward only) | 4 | 17 | 4 x 17 x 85 s = 1.6 h |
| Virtual IFS (see 3.2) | per variable | 2024-04 onward | see 3.2: not recommended |

Totals: **~19-23 h** (IFS+GEFS+AIFS, conservative) or ~9-12 h with the log-median figures; the IFS dominates (>85 %).
Reading fewer leads does not cut the IFS cost: a chunk holds all 85 leads of one init, so the cost is per chunk. The two airports are in
different longitude chunks, so each airport needs its own read. Running these reads at the same time as other extractions slows all of them.

## 5. Recommendation

1. **Event definition**: use observation-based, day-resolved events with AIP-consistent thresholds. Primary target at both airports,
   pooled with a site effect: **P(visibility < 1500 m in the 00-12 UTC window of the day)** (LEMD 70 episodes, LEMG 56) and the
   **LVP-proxy** (LEMD: 84 episodes, quite workable; LEMG: 37, marginal, report with wide intervals). Secondary, LEMD only: vis < 550 m / RVR <= 700 m
   (43 / 55 episodes). **Do not** promise vis < 300 m separately (23 episodes per site), nor a CAT II/III-specific event at LEMG (CAT I airport),
   nor FZFG (8 days at LEMD, 0 at LEMG).
2. **Ground truth**: METAR from 2011-12-20 only (2005-2011 is reconstructed ISD: coarse SM visibility, no RVR, no cloud, no weather codes). The training window is
   in any case 2020-10 onward (ensemble archive), so the ISD era is not needed; it is useful only for climatology (and then with the coarse threshold `<= 0.5 SM`).
3. **Models/predictors**: IFS ENS (51 members: `T2m`, `Td2m`, `tcc`, `T925` and `T850` for inversion strength, wind already extracted) + GEFS (31 members:
   RH2m, T2m, tcc, **cloud ceiling**) pooled; AIFS only as an extra with a single winter (2025-26) of overlap, so it can be evaluated but not used for training.
   Derived features per member: `T2m - Td2m`, RH, wind speed at 10 m, `T925 - T2m`, cloud cover, and the fraction of members above a dew-point-spread / wind / cloud
   fog index; the post-processing is a logistic regression / EMOS-type model on those ensemble statistics (the distributional NN has too few events to be credible here).
4. **Skip the virtual IFS dataset**: it has no visibility or cloud base, its cloud variables are empty for most of its range, and a read costs a whole global GRIB message (section 3.2).
5. **Collector** (Open-Meteo): keep collecting; GFS/UKMO members are the only ones with a native visibility variable and IFS/AIFS the only with low cloud. It becomes a verification
   of the derived visibility index from winter 2027-28.
6. **What cannot be done**: a native-visibility forecast verification over 2020-2026 (no archived model with visibility), RVR-resolved forecasts (the models have no RVR; RVR enters only as an
   observed target), runway-specific (32L vs 18R) LVP, probabilities of CAT III minima (< 200 m) with this sample, ceiling-based events for IFS/AIFS, and any
   statement for the ISD era beyond climatology.

## 6. T0 add-on (2026-12-01)

Reproduced in the repository by `scripts/audit_phase3.py nights|candidates|ceiling|taf` (outputs in
`results/phase3/audit_*.csv` and `candidates.csv`), with the night definitions of `awr.fog`
(window 00-12 UTC; usable night = >= 10 of its 12 hours with a report carrying visibility).

- **Closed labels.** LEMD and LEMG are counted only up to 2022-06-30 (`nights` without
  `--include-closed`): their later nights are the closed test set of phase 3. Open counts (usable
  nights): LEMD V1500 24, V800 14, V550 11, LVP 24 (23 in October-March; 19 onset nights;
  P(LVP | LVP the night before) 0.21 vs 0.032); LEMG V1500 18, LVP 12. The per-season LEMD numbers
  match the plan's checks (LVP 15 and 9 nights in 2020-21 and 2021-22; V1500 16 and 8).
- **Candidates** (2020-10-16 .. 2026-11-30, all nights): V1500 nights LEDA 305, LEVD 288, LEJR 215,
  LEZG 130, LEZL 109, LEGR 98, LEVT 325, LEPP 136, LESA 245, LEAB 134, LEBG 155, LELN 150, LETO 59,
  LEAM 32; hours 00-11 UTC with a report 0.754-0.999 (LESA, LEAB, LEBG, LELN below 0.80). These are
  the numbers the plan used for the selection rule, so the selection stands. "Nights in common with
  LEMD" is counted on the open seasons only.
- **GEFS `geopotential_height_cloud_ceiling`.** A height **above mean sea level**: its minimum at
  every site equals the model ground height (derived hypsometrically from surface pressure and MSLP)
  within -50 .. +20 m; with no ceiling the field holds ~20 000 m (19 970 / 20 030 m after rounding;
  65-81 % of member-leads). The ceiling above ground is below 300 ft in 0.00-0.3 % of member-leads
  at the targets and training airports (2.5 % at Vitoria). Phase 3 uses ceiling minus model ground.
- **TAF archive.** None reachable for free: IEM `cgi-bin/request/taf.py` returns no rows for LEMD
  (2021 and 2025 probes; it archives US NWS TAFs); Ogimet's `display_metars2.php` with `tipo=FT`
  returned a 1.7 kB page without reports to a scripted request and there is no TAF CGI
  (`cgi-bin/gettaf`: HTTP 404). The TAF comparison of the plan is therefore not made.
- **Chunk read test** (plan, item 4): done before T1 by the coordinator; the extraction logs of
  J1-J9 (`DATA_DIR/logs/extract_fog_J*.log`) record reads per month (e.g. IFS 124 box reads instead
  of 558 point reads for 9 sites).

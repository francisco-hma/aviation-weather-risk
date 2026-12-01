# Phase 6, step 3: OpenSky Trino protocol addendum (`v0.6.2`)

Written on 2026-12-01 **from the forecasts only** (no OpenSky query had been sent, no trajectory read) and
frozen before the first query. The freeze (sha256 of this file, of `awr/sources/opensky.py` and
`scripts/phase6_opensky.py`, of the selected-hours table and of the forecast-availability table, and the
step-1 freeze) is `results/phase6/opensky/addendum_freeze.json`; the runner refuses to query or cross if
any of them changed, except for code-only re-freezes recorded with their reason (`previous_freeze` chain).
It adds to `phase6-plan.md` (sections 3, 6, 8, 12) and to `docs/contrails.md`. The step-1 model is **not**
changed: `results/phase6/frozen_choices.json` keeps its sha256 `c5a29560499c...`.

> **Everything in this step is *modelled exposure, not observed contrails*.** It is descriptive: there is
> no success criterion, no score, no verdict, and no number of this step is a verification. P(ISSR) is a
> forecast, the aircraft positions are what the aircraft flew; whether a contrail formed or persisted at
> any of those points is not observed anywhere in this project.

## 1. Question

How many kilometres of the cruise traffic over the Iberian box, on a small set of days chosen without
looking at the traffic, were flown at model levels and places where the frozen step-1 L1 forecast gave a
high probability of an ice-supersaturated region, and how many of them would have been outside the high
class had the flight been at the adjacent model level (50 hPa, about 1.8 km, about 6 000 ft away)?

## 2. Forecasts

- **Model**: the step-1 **L1** exactly as step 1 and step 2 used it, with no refit on traffic or on
  anything else: for issue year *Y* in 2023-2026, the Madrid-pooled ridge logistic with features
  `base+neighbours`, ridge strength re-selected on the frozen grid (labels before *Y*-1 / issued in *Y*-1)
  and refitted on every Madrid label valid before 1 January of *Y* (`phase6_iagos.frozen_l1`, imported, not
  copied). Checked before this freeze: the rebuilt models reproduce step 1's own Madrid test forecasts
  (`results/phase6/predictions.parquet`) with maximum absolute difference 0.0 for every year, and the box
  forecasts equal step 1's at the Madrid cell to 2e-16 (`results/phase6/opensky/frozen_l1_reproduction.csv`,
  `box_vs_step1_check.csv`). The hash of the step-1 choices file is asserted equal to the one under which
  step 1 opened its test.
- **Fields**: the `contrail_box` summaries of the 751 GEFS v12 runs of the `contrails` job
  (`$AWR_DATA_DIR/upper/contrails`, 00 UTC every 3 days from 2020-10-01), lead 36 h, i.e. valid at **12 UTC
  the next day**; 600 cells of 0.5 degrees (35-44.5 N, 10 W-4.5 E) at 300, 250 and 200 hPa. L1 only reads
  functions of those stored summaries (and the 350 and 150 hPa neighbours), so nothing is re-extracted.
  (The step-1 map product fitted L1 on the development years only; this step uses the per-year
  step-1 models, the ones that produced the step-1 test forecasts.)
- **Issue time** (project convention): init + 6 h, i.e. 06 UTC of the init day. The valid hour (12 UTC next
  day) is therefore **30 h after issue**; every candidate was checked to have its forecast available at its
  issue time with a complete box (600 cells x 3 levels, all finite): **477 of 477** test valid times
  (2023-01-02 to 2026-11-30), `results/phase6/opensky/forecast_availability.csv`.
- **What P means**: L1 is calibrated to the *sonde* event of step 1 (RHi >= 100 % at any sonde level within
  L +- 25 hPa), not to a 55 km traffic segment and not to contrail formation. It does not include the
  Schmidt-Appleman criterion: *persistence* is what ISSR is about, *formation* is a separate condition
  that this step does not evaluate (cf. the errata of the step-2 addendum).
- **Forecast distribution, read before choosing the classes** (no traffic involved): over the 858 600
  cell-level-time forecasts of the test period P has mean 0.195, median 0.078, maximum 0.84; 54.0 % are
  below 0.10, 14.9 % in 0.10-0.25, 14.9 % in 0.25-0.50, 16.3 % at or above 0.50 (0.2 % above 0.75). Hence
  four classes, below.

## 3. Hours (the choice is made on forecasts only)

- **Candidate set**: the 477 valid times above. Years: **2023-2026**, the step-1 test years; OpenSky data
  before 2023 are unavailable and are not used.
- **Rule** (`awr.sources.opensky.select_hours`, tested): for each candidate, the **forecast ISSR area** =
  cos-latitude-weighted share of the box with P(ISSR) >= 0.5 at 250 hPa (FL340) at the valid time (the
  step-1 case rule). Season = DJF/MAM/JJA/SON of the valid month. **Tercile** = rank of the area inside the
  season, ties broken by the hash below (lowest third `low`, middle `mid`, highest `high`). Inside each of
  the 12 season x tercile cells the candidates are ordered by sha256 of `awr-opensky-20261201|` plus the
  ISO valid time (a fixed pseudo-random order that knows nothing about traffic); the first **3** are
  *selected*, the next **3** are *spare*.
- **Result**: **36 selected hours** (at most 40 were allowed), 3 per cell; 9 in 2023, 6 in 2024, 13 in
  2025, 8 in 2026 (`results/phase6/opensky/selected_hours.csv`, with the 36 spares). Many low-tercile
  hours have a forecast area of exactly 0 (summer and winter ties): ties are broken by the hash, so which
  zero-area days appear is arbitrary but not chosen.
- **Traffic window**: the hour partition that **starts at the valid time** (12:00-12:59 UTC). The forecast
  is valid at 12:00; the traffic is on average 30 min later. Declared limitation (a window centred on the
  valid time would need two partitions).
- **Valid hour**: an hour is valid if its query returns **at least 3 000 aircraft-minute points** at
  cruise inside the box (a receiver outage returns far fewer). An invalid hour (or one whose query fails)
  is replaced by the next spare of its cell in the frozen order; a cell with no spare left is reported with
  fewer hours. The 3 000 is set a priori; it is a plausibility floor, not tuned on any result.

## 4. Box, levels and distance

- **Box**: 35.0-44.5 N, 10.0 W-4.5 E, the extraction box of step 1 (so every point has a forecast cell).
  It contains the Iberian Peninsula and Balearics, the Strait of Gibraltar and a strip of North Africa and
  of the Atlantic and the Bay of Biscay; it is **not** limited to Spanish airspace.
- **Levels**: a point belongs to the model level L (300, 250, 200 hPa, about FL300 / FL340 / FL390) when
  the ISA pressure of its **barometric altitude** is within L +- 25 hPa (the window of the frozen event;
  windows 275-325, 225-275, 175-225 hPa, half-open at the upper pressure). Points outside 175-325 hPa
  (about FL285 to FL415) are dropped. SQL pre-filter on barometric altitude: 8 400-12 900 m.
- **Point and distance**: one **aircraft-minute** = one row per aircraft and minute (the average of that
  minute's state vectors, aggregated in SQL). Its distance is **mean ground speed x 60 s**. Airborne
  only; the aircraft identifier is a grouping key and is not stored.
- **Cell**: the 0.5 degree GEFS cell nearest to the point's mean position; no spatial tolerance, no
  interpolation, and P is that of the point's *own* level (no interpolation between levels).

## 5. Queries

- **One query per valid hour, in series, never more than one at a time** (the OpenSky limit is two; the
  runner uses one), always with the `hour` partition in the WHERE clause, the Iberian box, cruise altitude
  and one row per aircraft and minute computed in SQL (`awr.sources.opensky.build_query`, tested: the
  partition filter is present and the SELECT list holds no identifier). Output per hour: about 10^4-10^5
  rows (measured and reported after the run).
- **Test query first**: the first hour is queried alone and its time measured. **If any query exceeds
  30 min the run stops** and the number of hours is reduced (hours are dropped from the end of the
  frozen order, never chosen). The runner stops on the first error: no retry loop. One metadata call
  (`DESCRIBE state_vectors_data4`, no table scan) reads the column types once per run.
- **Credentials**: `pyopensky` reads its own configuration. No code of this repository opens that file, and
  no credential, token or request header is printed or logged (the log keeps the exception class and a
  short message only).
- **Storage**: aggregated per-minute points of each hour in `$AWR_DATA_DIR/phase6/opensky/` (outside the
  repository). **The repository carries only aggregates (km by hour, level and class) and figures.**

## 6. Metrics (all descriptive; each cell reports hours and points)

P(ISSR) **classes** at the point's own level: `<0.10`, `0.10-0.25`, `0.25-0.50`, `>=0.50`; class "no
forecast" if the cell lacks one (expected: none inside the box).

1. **Kilometres flown by model level and class**, pooled over the valid hours and as shares of each level's
   km; per hour, and by season x tercile.
2. **Avoidable kilometres** (main threshold 0.50; sensitivities 0.25 and 0.40): km flown at own-level
   P >= threshold, and of those the km for which **at least one adjacent model level has P below the
   threshold** (300 <-> 250 <-> 200 hPa; 250 hPa has two neighbours, 300 and 200 one each), also split by
   direction (the adjacent level of lower pressure, higher altitude, `up`; of higher pressure, `dn`).
   The share is `km_avoidable / km_high`.
3. **Expected-ISSR km** = sum of km x P(own level), and the same with every point moved to its lowest-P
   adjacent level when that is lower than its own (never worse than staying): the mean forecast P along
   the traffic with and without the change.
4. **Spread over hours**: percentile bootstrap of the two ratios `km_avoidable/km_high` and
   `km_high/km_total` with the **hour as the sampling unit** (2 000 resamples, seed 20261201). It shows how
   much the hours differ; it is not a test and nothing is compared against a null.

What these numbers are **not**: not the km that formed contrails; not the km of an observed ISSR; not a
fuel or climate trade-off; not an avoidable-km figure for an operator (no air traffic control, fuel,
sector or weather-deviation constraint; 50 hPa is more than the usual 2 000 ft level step; P at the
adjacent levels is not independent of P at the own level, because L1 uses the neighbour-level humidity as
a predictor). A km at P >= 0.5 is a km in a place where L1 believes the *sonde* event more likely than
not.

## 7. Leakage and validity checks (as for the step-2 addendum)

- [x] The hours are chosen on forecast columns only (`select_hours` takes `valid_time` and `area`; tested
  that adding a traffic column changes nothing). No query was sent and no trajectory read before this
  freeze.
- [x] The frozen L1 is rebuilt with the step-1 freeze hash, reproduces step 1's forecasts and is never
  refitted on traffic; its predictors are functions of the stored GEFS summaries only.
- [x] Every forecast is available at its issue time (init + 6 h), 30 h before its valid hour.
- [x] The published tables carry no aircraft identifier, position or raw row (tested).
- [ ] After the run: counts of valid and invalid hours, query times and sizes, written without editing
  the rules above.

## 8. Limitations declared in advance

ADS-B coverage is receiver-based and uneven (gaps over the sea and at the box edges, and aircraft without
ADS-B Out are absent); one hour per day of 36 days is a sample of the climate and of the traffic, not a
climatology; 0.5 degree cells and three levels; the traffic hour is 30 min later than the valid time; P is
a probability of a different event (sonde window) and the L1 ceiling is 0.84; GEFS has no state at the
cruise altitudes finer than three levels; the Atlantic and North African parts of the box are included.
**The contrast with adsb.lol on a common day is not planned in this freeze**; if done, it will be a
separate declared addition and otherwise stays a limitation.

## 9. Licences, attribution, what is published

OpenSky Network data are used under the research terms of OpenSky's Trino access (credentials held by the
project's owner, never in the repository); the data are **not redistributed**: no state vector, trajectory or per-aircraft or
per-minute value enters the repository. Attribution on every figure and in the docs: OpenSky Network,
<https://opensky-network.org>; Schafer, Strohmeier, Lenders, Martinovic and Wilhelm, "Bringing Up OpenSky:
A Large-scale ADS-B Sensor Network for Research", ACM/IEEE IPSN 2014. GEFS: NOAA, as in step 1.
Published: `results/phase6/opensky/*.csv` (aggregates), `docs/contrails_opensky.md` and
`docs/img/phase6_opensky_*.png`. Figures show aircraft-minute positions of single hours as dots over a
forecast map (an image, not data); they are labelled **modelled exposure, not observed contrails**.

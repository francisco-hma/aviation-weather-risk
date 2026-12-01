# Hazard 6, step 3: modelled traffic exposure to forecast ISSR, OpenSky Trino (`v0.6.2`)

> **Everything on this page is *modelled exposure, not observed contrails*.** P(ISSR) is a forecast (the
> frozen step-1 L1), the positions are what aircraft flew, and nothing is compared with an observation of
> ice supersaturation or of a contrail. This step is **descriptive: it has no success criterion, no score
> and no verdict, and no number below is a verification.** The verifications of the model are step 1
> ([contrails.md](contrails.md), radiosondes) and step 2 ([contrails_iagos.md](contrails_iagos.md), in-situ
> humidity).

Question: on a small set of days chosen without looking at the traffic, how many kilometres of cruise
traffic over the Iberian box were flown where the frozen step-1 model gave a high probability of an
ice-supersaturated region (ISSR, where a contrail that forms would persist), and how many of those would
have been in a lower class one model level (50 hPa, about 1.8 km) away?

The protocol was written from the forecasts only and frozen before the first OpenSky query:
[phase6_opensky_addendum.md](phase6_opensky_addendum.md) (sha256 in
`results/phase6/opensky/addendum_freeze.json`). Every number below comes from a table in
`results/phase6/opensky/` written by `scripts/phase6_opensky.py`.

## 1. Data and method

- **Forecasts**: the step-1 **L1** with no refit (the per-issue-year model step 1 itself used; reproduces
  step 1's Madrid test forecasts with maximum difference 0.0, and the box forecasts equal them at the Madrid
  cell to 2e-16; hash of the step-1 choices `c5a29560499c…` unchanged), applied to the stored GEFS v12
  `contrail_box` summaries (600 cells of 0.5°, 35-44.5 N, 10 W-4.5 E; 300, 250, 200 hPa), 36 h after the
  00 UTC run, i.e. valid at 12 UTC. All 477 test valid times (2023-01-02 to 2026-11-30) have a complete box
  at their issue time (init + 6 h, so 30 h before the valid hour).
- **Hours**: 36 of the 12 UTC valid times of 2023-2026 (the addendum allowed 40), chosen by a fixed rule on
  forecasts only: season (DJF/MAM/JJA/SON) × tercile of the forecast ISSR area (share of the box with
  P ≥ 0.5 at FL340), 3 hours per cell, in a pseudo-random order given by a hash of the date (9 hours in
  2023, 6 in 2024, 13 in 2025, 8 in 2026). OpenSky data before 2023 are not available.
- **Traffic**: OpenSky Trino `state_vectors_data4`, **one query per hour** (the hour partition starting at
  the valid time, 12:00-12:59 UTC), run **in series** (never two at once), filtered by the `hour` partition,
  the box, barometric altitude 8 400-12 900 m and airborne, aggregated in SQL to **one point per aircraft
  and minute** (mean position, altitude and ground speed). A point belongs to the model level whose
  pressure window (L ± 25 hPa, ISA pressure of the barometric altitude) contains it, so 175-325 hPa
  (about FL285-FL415); its distance is the ground speed × 60 s; its P is that of the nearest 0.5° cell at
  its own level.
- **Classes** of P(ISSR): below 0.10, 0.10-0.25, 0.25-0.50, 0.50 or more (the maximum of the model is 0.842;
  54 % of all test forecasts are below 0.10, 16 % are 0.50 or more; `forecast_p_distribution.csv` holds the
  distribution over the 858 600 cell-level-time forecasts, by level and overall).

**Query cost.** A test query for the first hour and then the other 35, one after another: **2.2-6.2 s each,
139.4 s in total**, 10 266-21 059 aircraft-minute rows per hour (594 156 rows, 580 389 inside the level
windows). Nothing came near the 30 min limit, so no hour was dropped; **all 36 hours were valid** (the
floor was 3 000 points) and no spare was used (`query_log.csv`). One metadata call (`DESCRIBE`) read the
column types once; no credential was read or logged by the code.

## 2. Results (36 hours, 7.97 million km flown inside the windows)

![Kilometres by P(ISSR) class and level, and avoidable kilometres](img/phase6_opensky_exposure.png)

**Kilometres flown by level and class** (`km_by_level_class.csv`; share of the level's km):

| level | km flown | share of all km | P < 0.10 | 0.10-0.25 | 0.25-0.50 | ≥ 0.50 |
|---|---|---|---|---|---|---|
| 300 hPa (~FL300) | 0.67 M | 8.5 % | 50.3 % | 15.1 % | 14.7 % | 19.9 % |
| 250 hPa (~FL340) | 3.81 M | 47.8 % | 52.0 % | 14.4 % | 16.0 % | 17.5 % |
| 200 hPa (~FL390) | 3.49 M | 43.8 % | 66.5 % | 10.5 % | 10.2 % | 12.8 % |
| all | 7.97 M | 100 % | | | | **15.7 %** (1.25 M km) |

**Kilometres a level change would take out** (`avoidable_km.csv`). `km_high` = km flown at own-level
P ≥ threshold; `avoidable` = of those, the km for which **at least one adjacent model level** has P below
the threshold. Main threshold 0.50, sensitivities 0.40 and 0.25:

| level | threshold | km at P ≥ thr | avoidable km | share avoidable |
|---|---|---|---|---|
| 300 hPa | 0.50 | 0.134 M | 0.042 M | 31 % |
| 250 hPa | 0.50 | 0.667 M | 0.392 M (0.311 M by going up, 0.158 M down) | 59 % |
| 200 hPa | 0.50 | 0.447 M | 0.106 M | 24 % |
| **all** | **0.50** | **1.248 M (15.7 % of all km)** | **0.540 M** | **43 %** |
| all | 0.40 | 1.664 M (20.9 %) | 0.705 M | 42 % |
| all | 0.25 | 2.313 M (29.0 %) | 0.887 M | 38 % |

The share is not a property of the traffic only: 250 hPa has two neighbours and 300 and 200 hPa one each,
so it is easier to find a lower adjacent level from 250 hPa. Mean forecast P along the traffic is
**0.182 at the flown level and 0.118 if every point moved to its lowest-P adjacent level when that is
lower** (`expected_by_level.csv`: 250 hPa 0.205 → 0.102; 200 hPa 0.149 → 0.126; 300 hPa 0.221 → 0.173).

**Spread over hours** (`hour_bootstrap.csv`; percentile bootstrap with the hour as the unit, 36 hours; a
description of how much hours differ, not a test): the share of km at P ≥ 0.50 is 15.7 % [8.8, 24.0] and
the avoidable share of those km is 43 % [30, 64].

![Share of km at P ≥ 0.5 against the forecast ISSR area, by hour](img/phase6_opensky_hours.png)

The hours differ a lot, as the selection intended. By season × tercile (`by_season_tercile.csv`; 3 hours
each, mean forecast ISSR area in brackets):

| season | low tercile | middle tercile | high tercile |
|---|---|---|---|
| DJF | 0.1 % of km at P ≥ 0.5 (0 %) | 12 % (21 %) | 47 % (52 %) |
| MAM | 1.4 % (0.3 %) | 8.5 % (14 %) | 32 % (35 %) |
| JJA | 0 % (0 %) | 0.6 % (1.6 %) | 14 % (9.1 %) |
| SON | 0.9 % (1.9 %) | 15 % (12 %) | 57 % (49 %) |

Avoidable share of the km at P ≥ 0.50, by stratum: DJF high 37 %, MAM high 43 %, SON high 22 %, JJA high
83 %; in the low and middle terciles it is 54-100 % on small kilometres (the JJA low tercile has no km at
P ≥ 0.50, so its share is undefined). With 3 hours per cell these are illustrations of the spread, not
estimates.

**How the pooled figures are weighted.** The design balances the *number of hours* per tercile (12 of 36
each), and each tercile holds about a third of the km flown. The pooled 15.7 % and 43.2 % are **ratios of
sums, weighted by distance**, not averages over hours or strata, and the high tercile dominates them: it
contributes 80.3 % of the km at P ≥ 0.50 (the denominator of the 43.2 %) and 68.3 % of the avoidable km.
By tercile (`by_season_tercile.csv`, summed over seasons):

| tercile | km at P ≥ 0.50 / all km | avoidable / km at P ≥ 0.50 | share of the pooled km at P ≥ 0.50 |
|---|---|---|---|
| low | 0.6 % | 97.8 % | 1.3 % |
| middle | 8.9 % | 67.6 % | 18.4 % |
| high | 37.2 % | 36.8 % | 80.3 % |
| pooled | 15.7 % | 43.2 % | 100 % |

Because the terciles were sampled in equal numbers of hours, the pooled figures are **not** the share of
the traffic of 2023-2026; the 4-season × 3-tercile design would need weights by the frequency of each
tercile to estimate that, and none were applied.

![P(ISSR) at FL340 with aircraft density, three hours](img/phase6_opensky_map.png)

*Map*: the lowest-, middle- and highest-area hours of the 36 (2025-08-10, 2025-05-03, 2024-02-08), P(ISSR)
at 250 hPa with the **density** of aircraft-minutes inside 250 ± 25 hPa per 0.25° cell (cells with fewer than
5 are blank). No individual track is drawn or published.

## 3. What this does not say

- **Not contrails.** No contrail is observed, and formation is not evaluated: it needs the
  Schmidt-Appleman condition (exhaust and ambient temperature and humidity), which this step does not
  compute. P(ISSR) is the probability of the step-1 *sonde* event (RHi ≥ 100 % within a ± 25 hPa window), the
  persistence condition, not of formation.
- **Not an avoidance recommendation.** The adjacent model level is 50 hPa (~6 000 ft), more than a usual
  level change; air traffic control, fuel, sectors and weather are ignored; and P at the neighbouring
  levels is not independent of P at the own level, because L1 reads the neighbour-level humidity as a
  predictor. No fuel or climate trade-off, no radiative forcing.
- **Not a climatology.** 36 hours at 12 UTC (3 per season × tercile cell) over four years; the terciles
  are of the forecast area, so the pooled shares above are distance-weighted ratios over equal numbers of
  hours per tercile (section 2) and are **not** the share of all 2023-2026 traffic.
- **Coverage and definitions.** ADS-B coverage is receiver-based (aircraft without ADS-B Out are absent;
  gaps at the edges and over the sea); the box (35-44.5 N, 10 W-4.5 E) includes parts of North Africa, the
  Atlantic and the Bay of Biscay and is not Spanish airspace; the traffic hour starts at the valid time (an
  offset of about 30 min); a point takes the 0.5° cell and the level window it falls in, with no
  interpolation; distance is ground speed × 60 s per aircraft-minute with a barometric-altitude ISA
  pressure; three levels only.
- **Forecast ceiling.** The maximum of L1 is 0.842 (about 0.84; `forecast_p_distribution.csv`) and is calibrated to a different event; P ≥ 0.5 means the
  model believes the sonde event more likely than not.
- **No contrast with adsb.lol.** The optional comparison on a common day was not done: it stays a
  limitation. The step-1 attempt to read an adsb.lol day on the shared machine was stopped
  ([contrails.md](contrails.md), the adsb.lol note).
- **Deviations.** The queries ran under the first freeze (19:42 UTC). Afterwards code-only re-freezes were
  recorded (`addendum_freeze.json`, `previous_freeze` chain): (1) the hour-spread bootstrap and the hours
  figure first left out the 5 hours with no km at P ≥ 0.5 (31 of 36 were counted; fixed to 36) and the map
  layout was adjusted; (2) after the independent review: the error log keeps only the exception class and a
  fixed message (no query failed, so the log has none), an errored hour is replaced by the next spare on
  resume, a re-freeze needs a reason and checks every non-code hash (including the forecast table), the
  aggregate P distribution is published, and the map shows density per 0.25° cell instead of the
  individual aircraft-minute positions the addendum mentioned (stricter than the addendum, so no tracks are
  published). No rule, hour or table definition changed; the addendum and the selected hours are
  byte-identical to the freeze, and no further query was sent.

## 4. Reproduce

```bash
~/.venvs/awr/bin/python scripts/phase6_opensky.py forecast   # frozen L1 on the stored GEFS box, no traffic
~/.venvs/awr/bin/python scripts/phase6_opensky.py select     # the hour rule (forecasts only)
~/.venvs/awr/bin/python scripts/phase6_opensky.py pdist      # distribution of the forecast P (forecasts only)
~/.venvs/awr/bin/python scripts/phase6_opensky.py freeze     # sha256 of addendum, code, hours
~/.venvs/awr/bin/python scripts/phase6_opensky.py query      # one Trino query per hour, in series (needs a Trino account)
~/.venvs/awr/bin/python scripts/phase6_opensky.py analyse    # crosses the aggregates with P(ISSR)
~/.venvs/awr/bin/python scripts/phase6_opensky.py figures
~/.venvs/awr/bin/python -m pytest tests/test_opensky.py      # no network: SQL, aggregation, cross, selection
```

The per-hour aggregates of the traffic stay in `$AWR_DATA_DIR/phase6/opensky/` (outside the repository).
Credentials are read by `pyopensky` from its own configuration; this code never opens that file.

## 5. Data, licences and acknowledgement

Traffic data: **OpenSky Network**, <https://opensky-network.org>, Trino historical database, used under
OpenSky's research terms for Trino access. Cite: Schäfer, M., Strohmeier, M., Lenders, V., Martinovic, I.,
Wilhelm, M., "Bringing Up OpenSky: A Large-scale ADS-B Sensor Network for Research", *Proceedings of the 13th
IEEE/ACM International Symposium on Information Processing in Sensor Networks (IPSN)*, 2014. **No OpenSky
state vector, trajectory or per-aircraft or per-minute value is redistributed**: the repository holds
aggregates (kilometres by hour, level and class), the query log (times and counts) and figures (the map
draws density per 0.25° cell, not tracks, labelled as above). Forecasts: NOAA GEFS v12, as in step 1.

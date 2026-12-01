# Hazard 6: ice-supersaturated regions and persistent contrails over Spain (phase 6, step 1)

Every number here comes from `results/phase6/` (written by `scripts/phase6_contrails.py`; the test tables
are in [`results/phase6/readme_tables.md`](../results/phase6/readme_tables.md)). Test 2023-01 .. 2026-11,
opened with `--final` only after the design was frozen in `results/phase6/frozen_choices.json`. It has been
opened **twice**, both times with the same frozen choices: run 1 (freeze `0278b18e875c…`, 2026-12-01 06:13
UTC) and run 2 after a review found issue-time and provenance defects (re-freeze `90cd8b239209…`, 09:22
UTC). The numbers below are run 2, with the persistence reference P re-scored after a second review (11.4; no
model refitted); section 11 sets the runs side by side. Openings are logged in
`results/phase6/test_opened.json`; inputs are pinned with SHA-256 in `results/phase6/input_manifest_final.json`.

## 1. Primary result (declared before the test was opened)

> **Brier score of ISSR (RHi ≥ 100 %) at Madrid 08221, levels 300/250/200 hPa pooled, leads 24 and 36 h of
> the 00 UTC GEFS run, test years 2023-2026; level L1 against climatology C and persistence P. Success =
> both paired differences with a 95 % interval below 0 and BSS ≥ 0.05 against the better reference.**

| | Brier | BSS vs C | BSS vs P | AUC |
|---|---|---|---|---|
| **L1** (logistic on the ensemble) | **0.1038** | **+0.307 [+0.265, +0.347]** | **+0.309 [+0.267, +0.349]** | 0.879 |
| C climatology | 0.1496 | 0 | +0.004 [−0.010, +0.016] | 0.607 |
| P persistence | 0.1502 | −0.004 [−0.017, +0.009] | 0 | 0.615 |
| E0 raw ensemble | 0.1742 | −0.164 [−0.209, −0.115] | −0.160 [−0.210, −0.109] | 0.682 |

477 runs × 2 leads × 3 levels = 2 862 cases, of which 2 753 have a matching sounding; 515 ISSR events (base rate 0.187),
205 seven-day blocks. Paired differences: **L1 − C = −0.0459 [−0.0537, −0.0386]**, **L1 − P = −0.0464
[−0.0544, −0.0391]** (Diebold-Mariano p < 10⁻³⁰ for both). **Verdict: success** — both intervals below 0
and BSS +0.307 against the better reference (C), well above 0.05. Run 1 gave the same verdict and the
same headline to the third decimal (section 11).

What this means in practice: the raw GEFS ensemble is **worse than climatology** at saying where the air is
ice-supersaturated, because it almost never supersaturates; a simple calibrated model on the same ensemble
removes a third of the climatological Brier score. The skill is measured against a radiosonde at one
point, a weak truth for ice supersaturation (section 3.1); it is not a skill at predicting observed
contrails.

![Reliability of P(ISSR) before and after the correction, and a forecast map at FL340](img/phase6_headline.png)
## 2. Problem

A flight planner who wants to avoid persistent contrails decides the day before which flight levels
and route segments over the Iberian Peninsula to avoid, usually by a change of one level. A
contrail persists only where the air is **supersaturated with respect to ice** (ice-supersaturated
regions, ISSR: relative humidity over ice RHi ≥ 100 %, Schumann 1996, sect. 3), and forms only where
the Schmidt-Appleman criterion holds (Schumann 1996, eqs. 8-12). The temperature half is easy for a
numerical model; the humidity half is not: global models are known to under-represent
supersaturation, and the common practice is a deterministic model run with the humidity rescaled.
What is missing is a **calibrated probability** of ISSR at the cruise levels, and an honest measure
of how good it is.

What this phase is **not**: it does not verify observed contrails (no open contrail labels exist over
Spain for 2023-2026), it does not compute radiative forcing, and it is not a meteorological service
for aviation.

## 3. Data

| Role | Source | Period | Notes |
|---|---|---|---|
| Forecast | GEFS v12, 31 members, 0.5°, 00 UTC runs, leads 24 and 36 h; `TMP`, `SPFH`, `RH` at 350/300/250/200/150 hPa | 751 runs, every 3 days, 2020-10-01 .. 2026-11-29 | streamed extraction, only derived values stored ([upper_air_schema.md](upper_air_schema.md)); RHi from `SPFH`, T and p (Murphy and Koop 2005) |
| Truth | IGRA2 radiosondes: Madrid 08221 (primary); Barcelona 08190, Huelva 08383, Murcia 08430, Tenerife 60018 (training only) | 2020-01 .. 2026-11, 00 and 12 UTC | NOAA NCEI, period-of-record files |
| Illustration (hook, not run) | adsb.lol `globe_history`, 3 days chosen by rule | 2024 | ODbL 1.0; reader ready, see section 6.1 |

### 3.1 Radiosonde humidity: what the truth really is

- **The RH column of IGRA2 is empty** for all five stations since 2020; the humidity is the
  **dewpoint depression** (DPDP) of the TEMP/BUFR message. RHi is computed as
  e_w(T − DPDP) / e_i(T) (Murphy and Koop 2005), i.e. **the dewpoint is taken over liquid water at every
  temperature**, the usual radiosonde reporting convention. IGRA2 does not state the convention, so this
  is an assumption, and **the whole truth rests on it**: were the dewpoint a frost point, RHi would be
  e_i(T − DPDP) / e_i(T) ≤ 100 % by construction (DPDP ≥ 0), no ice supersaturation could ever be reported
  and every ISSR label would vanish. Under the water convention RHi is bounded by water saturation
  (e_w/e_i = 141 % at −35 °C, 160 % at −50 °C, 183 % at −70 °C); the 2020-2022 maxima (143-159 %,
  humidity_checks.csv) stay below that bound in every temperature band. That is consistent with the
  convention, not a proof of it.
- **Missing humidity is not a cold-temperature problem here.** Levels without DPDP (about 28 % of the
  175-325 hPa levels at Madrid in 2020-2022) are wind-only levels with no temperature either. Every Madrid sounding of
  2020-2026 has at least one level with humidity inside each ± 25 hPa window (sounding_counts.csv).
- **Resolution.** The TEMP code reports depressions up to 5.0 °C in tenths and above 5 °C in whole
  degrees. Ice saturation is a depression of 3.4-4.1 °C between −35 and −70 °C, inside the fine part, but
  labels near the threshold still depend on the rounding: shifting every reported depression by half a
  step (± 0.05 °C) flips 16 (−0.05 °C, all 0 → 1) or 17 (+0.05 °C, all 1 → 0) of the 2 753 primary test
  labels (resolution_sensitivity.csv; section
  5.4). RHi between about 78 % and 85-89 % cannot be represented at all (5.0 °C jumps to 6 °C), so the 90 %
  sensitivity threshold is coarse.
- **Sensor.** The sonde model in use in 2020-2026 is not in the IGRA2 station history (its last entries
  for these stations are from 1992-2004). Capacitive sensors read dry and with a time lag at cold
  temperatures (lag), and a sensor can come out of a cloud iced and read too moist; a sonde ISSR flag is a
  **weak truth**. The
  results are therefore also given for the 90/95/105 % thresholds and by sonde temperature band; no level
  or temperature range was dropped from the primary result (the plan did not foresee it, and dropping it
  after the fact would be a choice made with the data).
- **GEFS humidity.** GEFS `RH` is over water above 0 °C, over ice below −20 °C and blended in between
  ([upper_air_schema.md](upper_air_schema.md)). At 350-150 hPa (T < −20 °C) and RH below 95 % it equals the
  RHi derived from `SPFH` within a median 0.1-0.3 % (rh_field_check.csv, first band). The second band,
  RH ≥ 95 %, is where supersaturation can show, but most of its values are still below ice saturation
  (RHi > 100 % in 0.3 % of them at 200 hPa, 5 % at 250 hPa, 14 % at 300 hPa); there the two agree within a
  median 0.4-1.1 %. Both bands are computed over the members at the five station cells, all years
  2020-2026 (forecasts only). RHi from `SPFH` is used everywhere.

## 4. Approach

### 4.1 Event and cases

One case = (00 UTC GEFS run, lead 24 or 36 h, target level L ∈ {300, 250, 200} hPa ≈ FL300/340/390).
The 24 h lead verifies on the 00 UTC sounding of the next day, the 36 h lead on the 12 UTC one (nominal
times; at Madrid the balloon is released 45 min before the nominal hour (median of the IGRA2 release
times) and reaches 300 hPa after a median 32 min and 200 hPa after 38 min, so the sonde samples the
cruise levels 7-13 min before the valid time).

- **ISSR (primary):** RHi ≥ 100 % at any sonde level with humidity inside L ± 25 hPa.
- ISSR090 / ISSR095 / ISSR105: the same with other thresholds (sensor-error sensitivity).
- **PC:** ISSR and Schmidt-Appleman satisfied (T below T_LC, Schumann 1996, propulsion efficiency 0.30 as a
  design choice; 0.40 is stored) at the same sonde level.

### 4.2 Ladder (same rows, same columns)

| Level | What it is |
|---|---|
| C | climatology: frequency by month × level from the Madrid soundings of all calendar years before the **issue** year (from 2020) |
| P | persistence: P(event at the valid time ∣ event in the latest sounding usable at the issue time, month, level, lead), from every calendar day (with or without a sounding that day) of all years before the issue year; the state falls back to the previous 12 UTC sounding, and so on back 48 h; falls back to C below 10 past pairs |
| E0 | raw ensemble: fraction of the 31 members with RHi ≥ 100 % at L |
| D | control member with a lowered RHi threshold (minimum training Brier, grid 0.60-1.08), the deterministic practice of the literature |
| Q | quantile mapping of member RHi onto the sonde window-maximum RHi, per level; P = fraction of mapped members ≥ 100 % |
| DL | logistic regression on the control member (RHi, T, level, season, lead) |
| **L1** | ridge logistic regression on ensemble summaries: mean, sd and 10/25/50/75/90 % quantiles of member RHi, logit of the member fraction ≥ 100 %, mean T, level, season, lead, and the median and 90 % quantile of RHi at the stored levels 50 hPa above and below (chosen on validation over the set without them) |
| L2 | gradient boosting (sklearn HistGradientBoosting, depth 2-3, iterations chosen on validation) |
| L3 | neural classifier: one hidden layer, level embedding, 5 seeds averaged, early stopping on the validation year |
| L4 | simple mean of L1, L2 and L3 |

All learned levels use only functions of the stored `contrail_box` summaries, so the same models produce
the maps over the Iberian box and the route cross-sections without new downloads. Training may pool the
five Spanish stations (Madrid, Barcelona, Huelva, Murcia, Tenerife); whether it does is chosen on
validation: it did for L3 (all five stations), not for L1, L2 and DL (Madrid only); experiments.csv
lists every candidate. **Verification is always Madrid only.**

### 4.3 Protocol

- **Issue time.** A 00 UTC run is taken as issued at 06 UTC (`ISSUE_LAG_H`; the convention of phases 1-2,
  an assumption, not a measured GEFS latency), and a sounding as usable 2 h after its nominal time
  (`SONDE_LAG_H`, an assumption: at Madrid the balloon is released 45 min before the nominal hour and
  passes 200 hPa 38 min later, so the cruise part of the message exists before the nominal time; the GTS
  delay was not measured). The latest sounding usable at 06 UTC is therefore the 00 UTC one of the run day.
- **Development:** train 2020-10 .. 2021-12, validate 2022 (Madrid). Every choice — feature set, station
  pooling, grids, block length, the delivered level — was made here and written to
  `results/phase6/frozen_choices.json` **before** the test humidity was read. Without `--final` the
  soundings from 2023-01-01 on are **not read at all**: the IGRA2 levels are split once, as data
  preparation (`--partition-sondes`), into a pre-test and a test file per station, development opens and
  hashes only the pre-test files, and the date filter in the reader stays as a second guard
  (`awr.contrails.load_levels`; until the second re-freeze it was only that filter, see 11.4), and `--final` validates the freeze (keys, code hashes, not already opened)
  before anything is loaded; both are tested. A development rerun may re-freeze only if every field the test
  consumes is unchanged — the level set with its features and pooling, the grids, the L1/L2/DL/D
  hyper-parameters, the delivered level and the block length (`CONSUMED_FIELDS`, tested); any other
  difference is written into the freeze under `dev_only_differences`. Each opening of the test is logged in
  `results/phase6/test_opened.json` (section 11).
- **Test (walk-forward):** cases belong to the year of their issue time. For each test year Y in
  2023..2026, hyper-parameters are re-selected with the frozen grids on (train: labels valid before
  1 January Y−1; validation: runs issued in Y−1 whose labels are valid before 1 January Y), the model is
  refitted on every case whose label is valid before 1 January Y — which includes the earlier test years —
  and the runs issued in Y are predicted. So every label a model or a reference uses is older than every
  issue time it serves; C and P follow the same calendar-year cut. (Run 1 split by valid-time year, which
  let a few hours of labels around 31 December into the following year's references and fits; section 11.)
- **Delivered level:** the simplest of L1 < L2 < L3 < L4 whose 2022 Brier is not significantly worse
  than the best (paired 95 % block-bootstrap interval includes 0). Measured, never chosen, on test.
- **Uncertainty:** block bootstrap of the paired Brier differences over 7-day blocks of run dates (the
  development autocorrelation check keeps 7 days), 2 000 resamples; Diebold-Mariano with a Newey-West
  variance as a cross-check; Benjamini-Hochberg over the secondary comparisons; "n/r" below 20 events or
  30 blocks.

## 5. Results

### 5.1 First the humidity bias (development years only)

![Humidity bias at Madrid, 2020-2022](img/phase6_humidity_bias.png)

| Madrid, 2020-10..2022 | 300 hPa | 250 hPa | 200 hPa |
|---|---|---|---|
| sonde RHi ≥ 100 % at the standard level | 12.3 % | 8.9 % | 3.6 % |
| sonde RHi ≥ 100 % anywhere in L ± 25 hPa (the event) | 24.9 % | 24.2 % | 16.1 % |
| GEFS members with RHi ≥ 100 % | 2.7 % | 0.7 % | 0.05 % |
| 99th percentile of RHi: GEFS members / sonde | 1.003 / 1.20 | 0.999 / 1.21 | 0.993 / 1.12 |
| 99.9th percentile / maximum of member RHi | 1.007 / 1.010 | 1.003 / 1.005 | 0.999 / 1.002 |
| maximum sonde RHi | 1.29 | 1.37 | 1.30 |
| mean RHi: GEFS ensemble mean − sonde | +0.050 | +0.057 | +0.062 |

(humidity_bias.csv, humidity_hist.csv; the other four stations look alike.) **GEFS is not too dry on
average — it is slightly moister than the sonde — but its supersaturated tail is very thin**: member RHi
does exceed ice saturation (2.7 % of member values at 300 hPa), but by little — the 99.9th percentile is
100.0-100.7 % and the highest member value at Madrid in 2020-10..2022 101.0 %; over the members at all
five station cells and all years 2020-2026 the highest RHi is 101.3 % (rh_field_check.csv, at 300 and
350 hPa) — while the sonde reaches 112-121 % at the 99th percentile and up to 137 %. So the tail is not cut at 100 %, it is compressed into the first percent above it: what the
sonde calls a strong ISSR, GEFS shows at best as "just saturated". The two are also not scored alike: the
member value is one grid level, the sonde event is any level inside L ± 25 hPa, which by itself doubles
the sonde frequency (12.3 % → 24.9 % at 300 hPa). Hence E0 (fraction of members ≥ 100 %) is
below 0.1 in 97 % of the test cases and never above 0.39, and when it does exceed 0.1 the sonde shows ISSR
76 % of the time: E0 is sharp but almost always silent. Every correction below works by reading **how
close to saturation** the ensemble gets. The GEFS `RH` field adds nothing here: at these temperatures it is
the same RHi as derived from `SPFH` (median difference 0.1-0.3 % where RH < 95 %, 0.4-1.1 % where
RH ≥ 95 %, a band that is mostly sub-saturated; rh_field_check.csv).

### 5.2 The ladder on the test

![Skill of the ladder and by level and lead](img/phase6_skill.png)

| System | Brier | BSS vs C [95 %] | AUC |
|---|---|---|---|
| E0 raw ensemble | 0.1742 | −0.164 [−0.209, −0.115] | 0.682 |
| D control, lowered threshold (0.84-0.92) | 0.1522 | −0.017 [−0.110, +0.069] | 0.730 |
| Q quantile mapping | 0.1150 | +0.232 [+0.168, +0.290] | 0.858 |
| DL logistic on the control | 0.1092 | +0.270 [+0.233, +0.308] | 0.856 |
| **L1 logistic on the ensemble (delivered)** | **0.1038** | **+0.307 [+0.265, +0.347]** | 0.879 |
| L2 boosting | 0.1045 | +0.301 [+0.259, +0.341] | 0.876 |
| L3 network (5 seeds) | 0.1024 | +0.316 [+0.276, +0.354] | 0.884 |
| L4 mean of L1-L3 | 0.1025 | +0.315 [+0.276, +0.355] | 0.883 |

Declared secondary comparisons (paired Brier differences, negative favours the first; Benjamini-Hochberg q
over all secondaries):

| Question | Difference [95 %] | q |
|---|---|---|
| Q2: does the correction beat the raw ensemble? L1 − E0 | −0.0704 [−0.0851, −0.0575] | 0.001 |
| Q3: does the ensemble add to the control? L1 − DL | −0.0054 [−0.0080, −0.0028] | 0.001 |
| L1 − Q (regression vs quantile mapping) | −0.0112 [−0.0156, −0.0068] | 0.001 |
| Q4: boosting, L2 − L1 | +0.0008 [−0.0011, +0.0027] | 0.43 |
| network, L3 − L1 | −0.0014 [−0.0033, +0.0006] | 0.19 |
| combination, L4 − L1 | −0.0013 [−0.0024, −0.0003] | 0.014 |

- **The ensemble helps, the non-linear models barely.** L1 beats the control-only logistic (DL) and the
  quantile mapping. Boosting and the network are not distinguishable from L1; the L1-L3 mean (L4) is
  better by 0.0013 in Brier (about 1 %), a difference that survives the FDR control but is of no practical
  weight. The delivered level was fixed **on validation** by the declared rule (the simplest level not
  significantly worse than the best in 2022): that was L1, with L4 just on the boundary (2022 interval of
  L1 − L4 [−0.00004, +0.0047]; in run 1 [−0.00001, +0.0047]). The L3 seeds spread over 0.1021-0.1038 in test Brier, a range
  that reaches L1 (0.1038) (seed_spread.csv): the non-linearity is within seed noise, as the amendment
  anticipated with few events.
- **Calibration.** L1 is reliable (CORP miscalibration 0.0028 against 0.047 for E0 and 0.011 for Q;
  corp_decomposition.csv); see the reliability panel of the headline figure.
- **D does not work**: a lowered threshold on one member gives a yes/no forecast that is no better than
  climatology.
- **Persistence is no reference here**: the latest sounding usable at the issue time (the 00 UTC one of the
  run day for 97 % of the cases) says almost nothing about ISSR 24-36 h later (P ≈ C). ISSR layers are thin and short-lived at one point.

### 5.3 Where and when (L1, BSS vs C)

| Subset | BSS vs C [95 %] | Events |
|---|---|---|
| 300 hPa (≈ FL300) | +0.348 [+0.291, +0.403] | 199 |
| 250 hPa (≈ FL340) | +0.298 [+0.236, +0.361] | 187 |
| 200 hPa (≈ FL390) | +0.259 [+0.171, +0.328] | 129 |
| lead 24 h (valid 00 UTC) / 36 h (valid 12 UTC) | +0.300 / +0.313 | 257 / 258 |
| DJF / MAM / JJA / SON | +0.342 / +0.266 / +0.235 / +0.357 | 118 / 154 / 80 / 163 |
| 2023 / 2024 / 2025 / 2026 | +0.321 / +0.344 / +0.261 / +0.296 | 138 / 131 / 130 / 116 |

All six level × lead cells beat both references with intervals below 0 (paired_differences.csv), and
every test year is positive. Lead and synoptic hour coincide here (24 h ↔ 00 UTC, 36 h ↔ 12 UTC), so the
two cannot be separated.

### 5.4 Sensitivity to the imperfect truth

| Event | Base rate | BSS L1 vs C [95 %] | BSS L1 vs P | E0 − C (Brier) |
|---|---|---|---|---|
| ISSR090 (RHi ≥ 90 %) | 0.271 | +0.405 [+0.361, +0.449] | +0.402 | −0.0546 (E0 helps) |
| ISSR095 | 0.233 | +0.367 [+0.327, +0.411] | +0.370 | −0.0413 (E0 helps) |
| **ISSR (primary)** | 0.187 | +0.307 [+0.265, +0.347] | +0.309 | +0.0245 (E0 hurts) |
| ISSR105 | 0.146 | +0.243 [+0.195, +0.287] | +0.249 | +0.0230 (E0 hurts) |
| PC (ISSR + Schmidt-Appleman, η = 0.30) | 0.139 | +0.252 [+0.205, +0.295] | +0.255 | +0.0185 (E0 hurts) |

| Sonde temperature at L | Cases | BSS L1 vs C [95 %] | AUC |
|---|---|---|---|
| below −60 °C | 291 | +0.162 [+0.016, +0.275] | 0.752 |
| −60 .. −50 °C | 1 113 | +0.326 [+0.270, +0.380] | 0.889 |
| −50 .. −40 °C | 1 015 | +0.350 [+0.287, +0.409] | 0.899 |
| above −40 °C | 334 | +0.288 [+0.196, +0.370] | 0.878 |

The skill holds for every threshold, and falls smoothly as the event becomes rarer and more dependent on
the supersaturated tail. It is weakest below −60 °C — mostly at and above the tropopause and in the coldest
part of the sonde's range, where its humidity is least trustworthy — and that is the only band where the
interval against P includes 0. These bands are conditioned on the observed temperature (a diagnostic, not
a forecast stratum). Nothing was excluded from the primary result on account of temperature.

**Rounding of the depression** (resolution_sensitivity.csv). Moving every reported DPDP by half a reporting
step changes the primary truth by about 3 % of its events:

| Truth | Events (515 reported) | Labels flipped | BSS L1 vs C |
|---|---|---|---|
| DPDP − 0.05 °C (moister) | 531 | 16 (0 → 1) | +0.316 |
| as reported | 515 | — | +0.307 |
| DPDP + 0.05 °C (drier) | 498 | 17 (1 → 0) | +0.293 |

The forecasts are not refitted for these truths; the verdict does not depend on the rounding, but the
second decimal of the BSS does.

### 5.5 Checks

- **Canaries** (development, canaries.csv): the 2022 L1 forecasts scored against corrupted truths lose
  their skill: shuffled labels BSS −0.37, labels of a year earlier −0.35, truth shifted by 12 h +0.04,
  truth from the adjacent level +0.17 (against +0.33 with the real truth; adjacent levels are correlated).
- **Leakage**: without `--final` the test soundings are not read at all (pre-test partition only,
  tested); cases belong to the year of their issue time and every fit, reference and persistence
  pair uses only labels valid before 1 January of that year; the persistence state is the latest sounding
  usable at the issue time; the illustration days are chosen from forecasts only.
- **Extraction**: the station summaries recomputed from the members equal the stored `contrail_box`
  summaries exactly (test against the 2021-03 file).
- **Economic value** (cost/loss, economic_value.csv): the maximum relative value of L1 is 0.58 (at a
  cost/loss ratio of 0.2), against 0.11 for climatology and 0.02 for the raw ensemble.

## 6. Product for Spain: maps and route cross-sections

The learned levels use only the ensemble summaries stored for every cell of the Iberian box
(35-44.5 °N, 10 °W-4.5 °E) and for the route cells, so the same model gives P(ISSR) everywhere without a new
download. For the figures the delivered level (L1) is fitted on all years before 2023 and applied to the
lead-36 h forecasts (valid 12 UTC) of the 2023-2024 test runs. Three days are picked **by a rule on the
forecasts only**: the largest, median and smallest box area with P(ISSR) ≥ 0.5 at 250 hPa (FL340):
2024-02-14 (87 % of the box), 2024-04-29 (11 %) and 2024-12-31 (0 %); case_days.csv. Restricting the
candidates to 2023-2024 was a rule on dates fixed beforehand: those adsb.lol daily archives are 1.8-2.0 GB,
inside the 3 GB budget, while 2025-2026 days are about 3.2 GB.

![Three days chosen by rule](img/phase6_cases.png)

![Route cross-sections](img/phase6_route.png)

The routes are great circles LEMD-LEBL, LEMD-LEMG and LEMD-GCLP sampled every 20 km (not ATS routes). The
maps and cross-sections are verified at **one point** (Madrid); elsewhere they are the same model applied
to other cells.

### 6.1 Traffic overlay (adsb.lol): left as a hook

The reader (`awr/sources/adsb.py`) and the exposure count (`scripts/phase6_products.py`, `--adsb`) are
written and tested offline: one day at a time, download the release parts (1.8-2.0 GB for the three chosen
days), keep only points inside the box at FL ≥ 290 within ± 1.5 h of 12 UTC, delete the parts, and count
cruise minutes over P(ISSR) ≥ 0.5 per level, labelled *modelled exposure, not observed contrails*. The
first day (2024-02-14) was downloaded in about 7 minutes, but parsing it on the shared build machine
(heavily loaded by other jobs) ran at roughly 100 MB of archive per 3 minutes, i.e. about an hour per day;
the step did not meet the "only if cheap" condition and was stopped, and the transient file deleted. No
traffic number is reported. `python scripts/phase6_contrails.py --adsb` runs it on a quieter machine;
step 3 (OpenSky Trino) would replace it anyway.
## 7. Limitations

- **One point of truth.** The primary result is one station (Madrid); the maps and route cuts over the
  rest of Spain are the same model applied elsewhere, not verified there.
- **The sonde is a weak truth for ice supersaturation.** Humidity is reconstructed from a dewpoint
  depression with a coarse code (whole degrees above 5 °C), under the assumed water convention, from a
  sensor whose model in 2020-2026 is undocumented in IGRA2 and which is known to be dry and slow in the
  cold. The thresholds 90/95/105 % and the temperature bands show how much the result depends on it.
- **Point vs cell.** A balloon drifting tens of km and sampling thin ISSR layers is compared with a 0.5°
  cell (about 55 km) at one pressure level; the ± 25 hPa window helps but does not remove the mismatch.
- **GEFS hardly ever supersaturates.** Members exceed 100 % RHi in under 3 % of cases while the sonde
  shows ISSR in 16-25 % of the windows; the information has to come from how close to saturation the
  ensemble gets, not from its own ISSR flags.
- **Sample.** Runs every 3 days (751 runs), two leads, three levels: about 2 800 Madrid test cases, and
  only about two years of training data for the first test year.
- **No contrails are verified.** PC is a sonde diagnostic (ISSR and Schmidt-Appleman); a traffic overlay,
  when run, is modelled exposure, not observed contrails. No forcing, no fuel trade-off.
- **Product maps** use the delivered level fitted on 2020-2022 (not the yearly walk-forward refits), and
  the delivered level L1 was chosen on 2022; on the test L4 is marginally better (section 5.2).
- **Three levels, 0.5°.** 300/250/200 hPa only; flight levels in between are attributed to the nearest one.
## 8. Steps 2 and 3 (hooks, pending access)

- **Step 2, IAGOS (`v0.6.1`).** In-situ humidity from airliners as a second truth for the **frozen** step-1
  model (same `frozen_choices.json` hash), on cruise segments of about 55 km within ± 1.5 h of a valid time.
  Done: [contrails_iagos.md](contrails_iagos.md), under the frozen addendum `phase6_iagos_addendum.md`;
  `awr/sources/iagos.py` reads and segments the IAGOS files and `scripts/phase6_iagos.py` runs the
  verification (`awr.contrails.iagos_hook` is unused).
- **Step 3, OpenSky Trino (`v0.6.2`).** Historical trajectories over the Iberian box crossed with the
  forecast ISSR of the frozen L1, 36 valid hours at 12 UTC chosen by a rule on the forecasts; descriptive,
  labelled *modelled exposure, not observed contrails*, no verification. Done:
  [contrails_opensky.md](contrails_opensky.md), under the frozen addendum `phase6_opensky_addendum.md`.

## 9. Reproduce

```bash
~/.venvs/awr/bin/python -m awr.sources.igra                         # IGRA2 levels (5 stations)
~/.venvs/awr/bin/python -m awr.upper extract --job contrails --start 2020-10-01 --every-days 3  # GEFS
~/.venvs/awr/bin/python scripts/phase6_contrails.py                # development, writes frozen_choices.json
~/.venvs/awr/bin/python scripts/phase6_contrails.py --refreeze "why"  # same choices only (consumed fields equal)
~/.venvs/awr/bin/python scripts/phase6_contrails.py --final --note "why"  # opens the test (refuses without a valid freeze)
~/.venvs/awr/bin/python scripts/phase6_contrails.py --adsb         # adsb.lol overlay (one day at a time, deleted after)
~/.venvs/awr/bin/python -m pytest tests/test_contrails.py
```

Inputs are pinned with SHA-256 in `results/phase6/input_manifest_*.json`; the GEFS station and route
summaries are cached in `$AWR_DATA_DIR/phase6/` (forecasts only, no labels).

## 10. Sources and licences

- Schumann, U. (1996), *Meteorol. Z.* 5, 4-23 (Schmidt-Appleman criterion; eqs. 8-12, 31-32; Table 1).
- Murphy, D. M. and Koop, T. (2005), *Q. J. R. Meteorol. Soc.* 131, 1539-1565 (saturation vapour pressures).
- Dimitriadis, T., Gneiting, T. and Jordan, A. I. (2021), *PNAS* 118 (CORP reliability).
- Diebold, F. X. and Mariano, R. S. (1995); Benjamini, Y. and Hochberg, Y. (1995); Richardson, D. S. (2000).
- Data: NOAA GEFS v12 (NOAA Open Data Dissemination, public domain); IGRA v2.2, NOAA NCEI (Durre et al.
  2018); adsb.lol `globe_history` (Open Database License 1.0, © adsb.lol contributors; reader only, nothing
  derived from it is published in this step); Natural Earth coastlines (public domain).

## 11. Deviation: second opening of the test

### 11.1 Why the test was opened twice

After run 1 an independent review (G3) found defects in the protocol, not in the results:
the runner hash differed between the development and final manifests with no record of why; development
read the test soundings (and blanked them), instead of not reading them; `--final` did not check the
freeze before loading; cases, fits and the C/P references were split by **valid-time** year, so a run
issued on 31 December with a label on 1 January belonged to the next year and its references and fits
admitted that day's 12 UTC sounding; persistence used only the 00 UTC sounding of the run day and fell
back to climatology when it had no humidity at the level (78 of the 2 862 test cases), although an older
sounding was available; and the humidity text had the frost-point counterfactual the wrong way round
and no rounding sensitivity. All of these were fixed (sections 3.1, 4.3, 5.1, 5.4) **without re-making any
choice**, and the test was opened a second time. Run 2 is therefore not a first opening: the test had
been seen once, and the reader should weigh it as such. The fixes were dictated by the review of the
protocol, not by the test numbers, and they move nothing that matters (11.3).

### 11.2 Provenance

| Item | Run 1 | Run 2 |
|---|---|---|
| runner `scripts/phase6_contrails.py` | dev `3ff93260…`, final `47e1d449…` | `87b282f9…` at the re-freeze and the opening |
| `awr/contrails.py` | `012520c0…` (dev and final) | `149024bf…` |
| freeze | `0278b18e875c…`, 06:13 UTC | re-freeze `90cd8b239209…`, 09:22 UTC, same choices |
| test opened | 06:38-07:49 UTC | 09:23-10:08 UTC |

- **Run 1, dev → final** (`3ff93260` → `47e1d449`): the only change is a `--tables-only` option (re-score
  saved predictions without refitting) and the matching `stage_final` signature; nothing that computes a
  forecast or a score. **Run 1 final → state before the fixes** (`47e1d449` → `8d9deae7`): the module
  docstring and the help text of `--adsb` only. Both runner versions were rebuilt from the later file by
  reverting these edits; their SHA-256 match the manifests exactly. The files and both diffs are in
  `results/phase6/run1_original/provenance/`, next to the run 1 logs.
- **Earlier development attempts.** Two development runs before the one that froze were stopped: the first
  crashed, the second stalled (training too slow on the loaded machine). Neither wrote a freeze nor
  produced a validation score. The L3 training settings were then changed to what the freeze records
  (full batch, learning rate 0.01, at most 400 epochs, patience 40), and the third run (05:43-06:13 UTC)
  froze the choices.
- **Registry.** `test_opened.json` did not exist for run 1; its first entry was added afterwards from the
  run 1 log and manifest and says so. Run 2 was logged by the runner when it opened the test.
- **Run 2 code.** The development rerun ran on the fixed runner before `refreeze` was narrowed to the
  consumed fields; that narrowing (and the matching rerun-check record) is the only edit between the
  rerun and the re-freeze, which pins `87b282f9…`.
- **Re-freeze.** A development rerun with the fixed code may re-freeze only if every field the test
  consumes is unchanged (`CONSUMED_FIELDS`: levels with features and pooling, grids, L1/L2/DL/D
  hyper-parameters, delivered level, block length); `refreeze` refuses otherwise (tested). They were all
  unchanged. Development-only fields that differ are kept in the freeze under `dev_only_differences`:
  - **L3 epochs (development only):** the five seeds stopped at 171, **173**, 199, 203, 235 epochs instead of
    171, **161**, 199, 203, 235. The test does not use these: every walk-forward year early-stops its own.
  - L3 seed validation Brier on 2022 (0.105-0.108 instead of 0.108-0.110), and the block-length check
    (121 instead of 122 run dates; same 7 days).
  - The 2022 validation set lost 6 cases and 4 events (716 → 710 cases, 149 → 145 events): runs issued
    in 2022 whose label falls in 2023 now count as unusable rather than as validation.
  - The delivered-level rule is still decided at the margin. The L1 − L4 interval on 2022 is
    [−0.00004, +0.0047] instead of [−0.00001, +0.0047]. L2 − L4 now has a lower bound of +0.00005
    (it was −0.00025), so L2 would now count as worse than L4. That does not change the delivery: L1
    is simpler than L2 and still passes.

### 11.3 Run 1 and run 2 side by side (test 2023-2026, Madrid)

| System | Brier run 1 | Brier run 2 | BSS vs C run 1 | BSS vs C run 2 | BSS vs P run 1 | BSS vs P run 2 |
|---|---|---|---|---|---|---|
| **L1 (delivered)** | 0.1037 | 0.1038 | +0.307 [+0.265, +0.347] | +0.307 [+0.265, +0.347] | +0.309 [+0.267, +0.350] | +0.309 [+0.268, +0.350] |
| L2 | 0.1045 | 0.1045 | +0.301 | +0.301 | +0.304 | +0.304 |
| L3 | 0.1024 | 0.1024 | +0.316 | +0.316 | +0.318 | +0.318 |
| L4 | 0.1025 | 0.1025 | +0.315 | +0.315 | +0.318 | +0.318 |
| DL | 0.1091 | 0.1092 | +0.271 | +0.270 | +0.273 | +0.273 |
| Q | 0.1150 | 0.1150 | +0.232 | +0.232 | +0.234 | +0.235 |
| E0 | 0.1742 | 0.1742 | −0.164 | −0.164 | −0.160 | −0.159 |
| C | 0.1496 | 0.1496 | 0 | 0 | +0.003 | +0.004 |
| P | 0.1501 | 0.1502 | −0.003 | −0.004 | 0 | 0 |

Primary paired differences: L1 − C −0.0459 [−0.0537, −0.0386] in both runs; L1 − P −0.0464
[−0.0543, −0.0392] → −0.0465 [−0.0544, −0.0392]. Same 2 753 cases, 515 events, 205 blocks, same verdict.
The secondary comparisons and their q values agree to the third decimal (L3 − L1 −0.0013 → −0.0014).
Over all subsets of section 5.3 the BSS of L1 moves by at most 0.006, in 2025 and 2026, because one
event of a 31-December run now belongs to the year it was issued in (129/117 → 130/116 events).

**Reading.** The differences are one to two orders of magnitude smaller than the intervals and say
nothing about skill either way; the review fixes make the protocol correct, they do not change the result.
The C references are the same to four decimals because only cases at the turn of a year are affected. P
changes slightly more: its conditional frequencies are rebuilt with the new state rule from past days (so
most P values move a little), and it now uses an older sounding for the 78 test cases without a 00 UTC state: 76
use the previous 12 UTC sounding (18 h old at the issue time) and 2 use the previous 00 UTC one (30 h
old). Before, those cases fell back to C. Run 1's tables, figures and predictions are kept in
`results/phase6/run1_original/`.

### 11.4 Second review pass: what changed without refitting

A second review pass found five more defects. None of the fixes refits a model or re-makes a choice:

- **Development decoded the test humidity.** Each station's IGRA2 levels file is a single row group
  covering 2020-2026, so the date filter of the parquet reader decoded the test rows first and then
  dropped them, and the development manifest hashed the whole files. **Runs 1 and 2 therefore physically
  decoded test dewpoint depressions in development,** although no fit, choice or table used those rows (the
  filter dropped them before any computation, and a guard checked it). The levels are now split once into
  a pre-test and a test file per station (`--partition-sondes`, data preparation: it decodes the whole file
  once and checks that the two parts add up). Development opens and hashes only the pre-test files (tested;
  `input_manifest_dev.json`).
- **Re-freeze binding.** The rerun evidence (`dev_rerun_check.json`) now records the code hashes that
  produced it, and `--refreeze` refuses unless they equal the code being frozen (tested). That rule caught
  one case: another agent's unrelated edit to `awr/upper/derive.py` (a new surface-pressure function), so
  development was rerun once more before the re-freeze.
- **Frozen grids.** The test grid search now reads the grids from the freeze, not from module
  constants, and refuses if they differ from the code's grids. The grids of the run 1 and run 2 freezes
  are identical to each other and to the code's grids (they are a consumed field, compared at every
  re-freeze), so runs 1 and 2 searched the frozen grids in effect.
- **`--tables-only`** re-scores from the saved predictions only (no sounding is read) and logs the access
  as `rescore` in `test_opened.json`.
- **Persistence history.** The past runs that P counts were the days with at least one Madrid sounding.
  They are now every calendar day, because a day without a sounding still has a state (an older
  sounding) and an outcome (a later one). That recovers 21 history pairs, all in 2021 (2 058 → 2 079).
  P is a reference, not a frozen choice, so only P was recomputed on the saved test predictions
  (`--rescore-reference P`, logged as `reference-rescore (P)`). Every other column, L1 included, is
  asserted identical before writing (`results/phase6/predictions_before_P_rescore.parquet` keeps the
  previous file):

| | Run 2 | After the P re-score |
|---|---|---|
| Brier of P | 0.15022 | 0.15019 |
| L1 − P [95 %] | −0.0465 [−0.0544, −0.0392] | −0.0464 [−0.0544, −0.0391] |
| BSS of L1 vs P | +0.309 [+0.268, +0.350] | +0.309 [+0.267, +0.349] |
| L1 Brier / BSS vs C | 0.1038 / +0.307 [+0.265, +0.347] | unchanged (bit-identical predictions) |

P moved in 413 of the 2 862 primary test cases. The BSS of L1 against P moved by at most 0.002 in any
subset, the verdict is unchanged, and the difference is far inside the intervals.

- **GEFS tail wording** (sections 3.1 and 5.1): 101.3 % is the highest member RHi over the five station
  cells and all years. The RH ≥ 95 % band is mostly sub-saturated, so it is no longer described as the
  supersaturated tail.

# Hazard 6, step 2: the frozen ISSR model against IAGOS in-situ humidity (`v0.6.1`)

Step 1 ([contrails.md](contrails.md)) verified a calibrated probability of ice supersaturation (ISSR,
RHi ≥ 100 %) at 300/250/200 hPa against the Madrid radiosonde, a weak truth for humidity in the cold. Step 2
asks the same model, **frozen**, to forecast what airliners actually measured: IAGOS in-situ humidity on
cruise segments over the Iberian Peninsula and the Canaries corridor. The protocol was written and frozen
from a blind inventory before any IAGOS humidity was read:
[phase6_iagos_addendum.md](phase6_iagos_addendum.md). Every result number below comes from a table in
`results/phase6/iagos/` (written by `scripts/phase6_iagos.py`), named next to it or in its section;
numbers taken from step 1 or from the frozen protocol are marked as such.

## 1. Primary result (declared in the addendum before any humidity was read)

> **Brier score of ISSR (at least one good 4-s IAGOS sample with RHi ≥ 100 % in a ~55 km cruise segment)
> over Iberia and the Canaries corridor, segments within ± 1.5 h of the valid times of the 3-day GEFS runs,
> issue years 2022-2024, levels 300/250/200 hPa pooled: the FROZEN step-1 L1 against the frozen step-1
> climatology C. Success = paired difference L1 − C with a 95 % interval below 0 and BSS ≥ 0.05.**

| | Brier | BSS vs C [95 %] | AUC | mean forecast |
|---|---|---|---|---|
| **L1, frozen step-1 model** | **0.0822** | **+0.475 [+0.376, +0.552]** | 0.935 | 0.200 |
| C, step-1 sonde climatology | 0.1565 | 0 | 0.545 | 0.199 |
| E0, raw GEFS (fraction of members ≥ 100 %) | 0.1850 | −0.182 [−0.307, −0.012] | 0.604 | 0.006 |
| ERA5 analysis, RHi ≥ 100 % — *analysis reference, not a forecast* | 0.1505 | +0.038 [−0.122, +0.207] | 0.647 | 0.082 |

1 063 segments from 119 flight legs, **203 events on 33 event-days** (base rate 0.191), 64 seven-day
blocks. Paired difference **L1 − C = −0.0744 [−0.1085, −0.0442]** (Diebold-Mariano p < 0.001).
**Verdict: success** — interval below 0, BSS +0.475 ≥ 0.05. The mode (verification, not descriptive) was
fixed from the blind inventory: 31.8 expected event-days and 64 blocks; 33 were realised.

**These primary numbers come from the second opening of step 2** (section 7): the first one had a leakage
bug and its L1 numbers are void; a third opening (section 5) added the IAGOS-trained levels and left the
primary table unchanged: all 61 rows of the opening-2 metrics table, as printed to 4 decimals in the session
log (`run2_metrics_printed.csv`), equal opening 3 at that precision (`rescore_openings_compare.csv`). The
frozen model was rebuilt from the step-1 freeze — `90cd8b239209…` for openings 1-2 and `c5a29560499c…` for
opening 3, after step 1 re-scored its persistence reference P; the two differ only in provenance fields
(code hashes, dates, reason) and every modelling choice is identical (`step1_freeze_versions.csv`) — and it
reproduces step 1's own Madrid test forecasts on every unique (init, lead, level) key of step 1's
`predictions.parquet`: 732 of 732 in 2023 and in 2024, no duplicate key, maximum difference 0.0
(`step1_reproduction_coverage.csv`). Its saved coefficients (`frozen_l1_models.json`,
`frozen_l1_coefficients.csv`) give the saved opening-3 L1 forecast on every segment, largest difference
3e-16 (`rescore_frozen_l1_check.csv`). A canary shuffles every IAGOS-derived column and checks that no L1
forecast moves (`leakage_check.csv`: change 0.0 for every issue year).

What it means: the model built in step 1 against a weak truth — a radiosonde at one point — transfers to an
independent, better instrument on airliners at cruise, with a larger skill than at Madrid (BSS +0.307 there
against C: step 1, [contrails.md](contrails.md) section 1). The raw ensemble is again worse than
climatology: it almost never supersaturates. Even a deterministic ERA5 **analysis** — which knows the state
at the valid time — is no better than climatology at saying where an aircraft meets ice supersaturation,
because its humidity is also too dry in the supersaturated tail (section 4). The calibrated ensemble
forecast, 18-30 h ahead of its issue time (leads 24-36 h), beats it: paired L1 − ERA5 = −0.0684 [−0.1125,
−0.0300] (re-scored from the saved opening-3 predictions, `rescore_l1_vs_era5.csv`). Caveats in section 6:
75 % of the segments (801 of 1 063, `segment_counts.csv`) fall in 2024; events cluster in few days; nearly
all segments are at 12 UTC.

![Reliability on IAGOS segments and skill by subset](img/phase6_iagos_headline.png)

## 2. Data and protocol

IAGOS-CORE in-situ humidity (capacitive hygrometer, `RHI_P1`, only samples with validity flag "good" and
process flag "final") from 4 416 flights, 2022-01-01 to 2024-12-31 (`inventory_flights.csv`; the L2 files
available end on 2024-12-31). Cruise samples at 150-350 hPa are cut into ~55 km segments (median 55.0 km and
56 samples in the primary set, `segment_stats.csv`), assigned to the nearest
of 300/250/200 hPa; the primary set keeps the segments inside the frozen step-1 window L ± 25 hPa whose
GEFS 0.5° cell (at the segment midpoint) has stored ensemble summaries, within ± 1.5 h of a valid time of
the 751 GEFS runs already extracted for step 1 (`blind_facts.csv`; 00 UTC every 3 days, leads 24 h and
36 h). The exact rules,
the blind inventory, the minimum-sample rule and every secondary analysis are in
[phase6_iagos_addendum.md](phase6_iagos_addendum.md).

![Inventory: segments and days per year, existing runs vs any 00/12 UTC run](img/phase6_iagos_inventory.png)

The 3-day runs catch 99 of the 303 days with an Iberian or Canary cruise segment near 00 or 12 UTC
(`inventory_segments.csv`). The missing
204 runs (19.7 h of serial GEFS reads, 33.9 GB in transit; `extraction_cost_iberia.json`) were too much for
the build Mac and were extracted on Kaggle afterwards, together with the 273 France runs
(`extraction_spec_france.json`), into the job folders `contrails_iagos_iberia` and `contrails_iagos_france`
with the step-1 extractor. On the 85 runs and 51 000 (run, lead, cell, level) keys that both the Kaggle France
job and the 3-day job built on the Mac hold, every summary is identical, temperatures in K on both sides
(`gefs_source_checks.csv`). The station/route-cell summaries of the new runs are computed from their member
values with the step-1 function; on the 95 880 keys a cell is in both, they equal the box summaries
exactly.

## 3. Secondary results (Benjamini-Hochberg q over all secondary comparisons in `paired_differences.csv`)

**Sensitivity to the event definition** (the frozen L1 is the same forecast in every row):

| Event | Events (days) | BSS L1 vs C [95 %] | L1 − C | E0 − C |
|---|---|---|---|---|
| any sample ≥ 90 % | 266 (41) | +0.508 [+0.425, +0.576] | −0.0953 [−0.1360, −0.0612] | +0.0547 [+0.0234, +0.0864] |
| any sample ≥ 95 % | 235 (36) | +0.487 [+0.399, +0.557] | −0.0836 [−0.1198, −0.0532] | +0.0423 [+0.0135, +0.0722] |
| **any sample ≥ 100 % (primary)** | 203 (33) | +0.475 [+0.376, +0.552] | −0.0744 [−0.1085, −0.0442] | +0.0285 [+0.0013, +0.0562] |
| any sample ≥ 105 % | 157 (28) | +0.381 [+0.223, +0.496] | −0.0511 [−0.0830, −0.0230] | +0.0090 [−0.0125, +0.0316] |
| segment mean ≥ 100 % | 146 (26) | +0.378 [+0.222, +0.497] | −0.0489 [−0.0802, −0.0217] | +0.0037 [−0.0171, +0.0257] |

The skill holds for every definition and falls, as at Madrid, as the event moves into the supersaturated
tail. The mean per-sample uncertainty reported in the files (`RHI_P1_error`) is 0.11 RHi on these segments
(`segment_stats.csv`), so the threshold is within the sensor error; the 90-105 % rows show how much that
matters.

**Where and when** (L1 vs C; "n/r" = fewer than 20 event-days or 30 blocks, reported but not interpreted):

| Subset | Segments | Events (days) | BSS L1 vs C [95 %] |
|---|---|---|---|
| 250 hPa (≈ FL340) | 562 | 103 (25) | +0.376 [+0.230, +0.493] |
| 200 hPa (≈ FL390) | 444 | 86 (8) | +0.623 [+0.534, +0.732] n/r |
| 300 hPa (≈ FL300) | 57 | 14 (9) | +0.219 [+0.100, +0.352] n/r |
| issue year 2024 | 801 | 142 (26) | +0.416 [+0.282, +0.520] |
| issue year 2023 | 166 | 60 (6) | +0.599 [+0.459, +0.769] n/r |
| issue year 2022 | 96 | 1 (1) | n/r |
| troposphere (ECMWF PV < 2 PVU) | 622 | 176 (30) | +0.456 [+0.289, +0.557] |
| stratosphere (PV ≥ 2 PVU) | 395 | 24 (9) | +0.543 [+0.387, +0.702] n/r |
| lead 36 h (valid 12 UTC) | 974 | 192 (33) | +0.512 [+0.423, +0.580] |
| lead 24 h (valid 00 UTC) | 89 | 11 (2) | −0.152 [−0.644, +0.240] n/r |
| Iberia / Canaries corridor | 1 032 / 31 | 200 (33) / 3 (2) | +0.475 [+0.372, +0.553] / n/r |
| all 150-350 hPa (window not required) | 1 135 | 220 (39) | +0.469 [+0.374, +0.546] |

Against the walk-forward **IAGOS climatology** (by level × season from earlier years, so 2023-2024 only;
844 segments, 29 event-days) the frozen L1 has BSS +0.601 [+0.495, +0.674]; the sonde climatology C is
itself better than that IAGOS climatology (+0.223 [+0.127, +0.307]), because one or two earlier years of
segments make a noisy climatology.

## 4. Humidity bias: sonde vs IAGOS vs GEFS vs ERA5

| | 300 hPa | 250 hPa | 200 hPa |
|---|---|---|---|
| IAGOS segment-mean RHi (primary segments) | 0.559 | 0.574 | 0.476 |
| GEFS ensemble mean at the same cell and time − IAGOS | +0.010 | −0.008 | −0.090 |
| correlation GEFS vs IAGOS (segment means) | 0.77 | 0.86 | 0.93 |
| correlation ERA5 vs IAGOS (segment means) | 0.90 | 0.86 | 0.93 |
| ERA5 at the nearest 0.25° point and time − IAGOS | −0.040 | −0.027 | −0.083 |
| GEFS ensemble mean − Madrid sonde (step 1, 2020-22) | +0.050 | +0.057 | +0.061 |
| IAGOS 4-s samples with RHi ≥ 100 % | 15.4 % | 12.7 % | 16.3 % |
| Madrid sonde levels with RHi ≥ 100 % (step 1) | 12.3 % | 8.9 % | 3.6 % |
| IAGOS segments with any sample ≥ 100 % (the event) | 24.6 % | 18.3 % | 19.4 % |
| Madrid sonde window event (step 1) | 24.9 % | 24.2 % | 16.1 % |
| GEFS member values ≥ 100 % | 2.4 % | 0.8 % | 0.0 % |
| ERA5 RHi ≥ 100 % | 8.8 % | 8.4 % | 7.9 % |
| 99th percentile / maximum of IAGOS segment maxima | 1.26 / 1.26 | 1.29 / 1.42 | 1.35 / 1.41 |
| maximum GEFS member RHi in the cell | 1.008 | 1.008 | 1.001 |
| 99th percentile / maximum of ERA5 RHi | 1.06 / 1.06 | 1.07 / 1.16 | 1.17 / 1.29 |

(`humidity_bias.csv`, `humidity_hist.csv`.) Three findings:

1. **GEFS is not too dry on average against IAGOS** at 250 and 300 hPa (within 0.01), and drier by 0.09
   at 200 hPa; against the Madrid sonde it was 0.05-0.06 **moister** at all three levels. Taken together
   (different samples and periods, so an indirect comparison), the radiosonde reads drier than IAGOS at
   cruise — consistent with the known dry bias of capacitive sondes in the cold — and the step-1 statement
   "GEFS is slightly moister than the truth" is a statement about the sonde.
2. **The supersaturated tail is missing in GEFS**: 13-16 % of IAGOS samples are ice-supersaturated, up to
   RHi 1.42, while no GEFS member in the cell exceeds 1.008. This is the step-1 finding, now confirmed with
   an aircraft hygrometer: the information is in how close to saturation the ensemble gets, not in its own
   ISSR flags.
3. **ERA5** has a supersaturation scheme and reaches RHi 1.29, but flags only 8 % of segments against
   18-25 % in IAGOS, and is drier than IAGOS at every level (−0.03 to −0.08).

A direct colocation with the Madrid sonde (segments within one GEFS cell of 08221 at a sounding's valid
time) found only 6 segments at 2 valid times: n/r (`colocated_madrid.csv`).

![RHi distributions: IAGOS samples, Madrid sonde and GEFS members](img/phase6_iagos_humidity.png)

## 5. Extension and levels trained with IAGOS (third opening)

Once the Kaggle runs existed, the blind gate of addendum 6.3 was recomputed from the inventory and the
available GEFS summaries by the `gate` stage, before opening 3 (`ladder_gate.csv`): training
1 111 segments (862 France), 39.6 expected event-days; validation 2 058 (1 560 France), 54.0; test (2024,
Iberia + Canaries) 2 350 segments, 84.9 expected event-days, 52 blocks. It passed, the code was re-frozen
(addendum byte-identical) and the test was opened once more (third entry of `opened.json`).

**Declared extension (addendum 7.2), targeted Iberian runs, reported apart from the primary**: 2 043
segments, 360 events on 80 event-days, 79 blocks, 2022-2024. Frozen L1 vs C: **BSS +0.370 [+0.253, +0.471]**,
L1 − C = −0.0542 [−0.0756, −0.0337]; raw GEFS E0 BSS −0.126 [−0.220, −0.011]. The transfer of the step-1
model to IAGOS holds on segments it was never matched to before, with a somewhat smaller skill than in the
primary set.

**Selection on validation only** (issue year 2023, every area, France included; 2 058 segments, 84
event-days; hyper-parameters on the frozen step-1 grids, `ladder_selection.csv`):

| Level (chosen hyper-parameters) | Validation Brier [95 %] | BSS vs C |
|---|---|---|
| L1_IAGOS, IAGOS rows only (l2 0.01) | 0.1221 [0.0949, 0.1547] | +0.368 |
| **L1_JOINT, sondes + IAGOS (l2 0.0001) — chosen** | **0.1107 [0.0874, 0.1388]** | +0.427 |
| L2_JOINT, boosting (depth 2, 100 iterations) | 0.1144 [0.0896, 0.1440] | +0.408 |
| L3_JOINT, network (16 hidden, wd 0.001, 5 seeds) | 0.1154 [0.0904, 0.1454] | +0.403 |
| L4_JOINT, mean of L1-L3 | 0.1126 [0.0884, 0.1421] | +0.418 |
| *frozen step-1 L1 (not a candidate)* | *0.1084 [0.0861, 0.1340]* | *+0.439* |
| C, sonde climatology | 0.1934 | 0 |

The frozen sonde-trained L1 is better on validation than every level trained with IAGOS.

**Test 2024** (Iberia + Canaries, 2 350 segments: the 801 primary ones, whose humidity the first two
openings had already read, plus the targeted ones; 420 events on 93 event-days, 52 blocks):

| | Brier | BSS vs C [95 %] | vs frozen L1: Δ Brier [95 %] |
|---|---|---|---|
| **L1_JOINT (chosen on validation)** | 0.1012 | +0.307 [+0.184, +0.408] | +0.0060 [+0.0012, +0.0111], q 0.02 |
| L1_IAGOS | 0.0979 | +0.330 [+0.212, +0.428] | +0.0026 [−0.0023, +0.0081] |
| L2_JOINT | 0.0941 | +0.356 [+0.246, +0.445] | −0.0012 [−0.0043, +0.0019] |
| L3_JOINT | 0.0981 | +0.329 [+0.213, +0.425] | +0.0029 [−0.0016, +0.0080] |
| L4_JOINT | 0.0967 | +0.339 [+0.224, +0.434] | +0.0014 [−0.0023, +0.0054] |
| **frozen step-1 L1** | **0.0952** | **+0.348 [+0.253, +0.428]** | 0 |
| E0, raw GEFS | 0.1689 | −0.156 [−0.241, −0.043] | |
| C | 0.1461 | 0 | |

All levels beat both climatologies by a wide margin (against the walk-forward IAGOS climatology, on the
2 127 segments where it is defined, BSS +0.31 to +0.36; C and C_IAGOS tie, +0.016 [−0.042, +0.065]).
**L2_JOINT has a slightly better point Brier than the frozen L1 (0.0941 vs 0.0952), with an uncertain
difference (−0.0012 [−0.0043, +0.0019]); the level chosen on validation, L1_JOINT, is worse than the frozen
L1 (+0.0060 [+0.0012, +0.0111]).** The verdict is on the chosen level: training on IAGOS did not improve on
the sonde-trained model in this split. L2's point advantage on the test was not visible on validation (where
it ranked third) and is within the noise.

**Learning curve** (addendum 6.4; validation 2023, nested subsets of the 118 training days, seed 20261201;
`learning_curve.csv`): validation Brier at 25 / 50 / 75 / 100 % of the days

| Level | 25 % | 50 % | 75 % | 100 % | gain 75 → 100 % [95 %] | flattened |
|---|---|---|---|---|---|---|
| L1_IAGOS | 0.1401 | 0.1343 | 0.1281 | 0.1221 | +0.0060 [+0.0011, +0.0111] | no |
| L1_JOINT | 0.1123 | 0.1115 | 0.1107 | 0.1107 | −0.0000 [−0.0014, +0.0012] | yes |
| L3_JOINT | 0.1186 | 0.1183 | 0.1175 | 0.1154 | +0.0020 [−0.0002, +0.0046] | no (0.00203 > 0.002) |

By the declared rule the curve has not flattened for L1_IAGOS and, by a hair, for L3_JOINT, so the
recommendation is to extend training to Western Europe / the North Atlantic (a new Kaggle extraction). The
chosen level (L1_JOINT) is already flat, and on validation every IAGOS-trained level is behind the frozen L1,
so the expected return of that extension is small: it would mainly help the IAGOS-only model catch up with
the sonde-trained one. Moreover, IAGOS L2 ends in 2024-12 for every area,
so there is no unseen test year left to judge a model retrained with more regions: that extension belongs
to a later round of targeted improvements with prospective confirmation, not to this phase.

## 6. Limitations

- **The 2024 test was opened three times.** Run 1 (13:50 UTC) is invalid: the IAGOS segment-mean humidity
  shared the name `rhi_mean` with a GEFS predictor, so the frozen L1 read the observation (and the ECMWF PV
  was scaled by 10⁶); run 2 (14:14 UTC) is the primary result after the fix; run 3 added the IAGOS-trained
  levels and the extension (section 7). The ladder's 2024 test set includes 801 segments whose humidity
  runs 1 and 2 had already read. Selection never used 2024, but these segments are not unseen data.
- **What the opening-3 code read.** Its *logical selection* of segments included 3 279 France segments of
  issue year 2024 (France is training-only and 2024 is the test year) and 743 segments without GEFS
  summaries (Canaries 24 in 2022, 48 in 2023 and 645 in 2024; France 12 in 2022 and 14 in 2023); none
  entered a fit, a selection or a score (`label_selection_scope.csv`). The selection was only logical: that
  code loaded the label columns of every monthly cruise table and computed the humidity summaries of every
  segment of each selected flight before keeping the selected segments, so the labels it held in memory went
  beyond the selection. The final code takes the label columns only at the rows of the samples of selected
  segments (Parquet still decodes the pages of those flights' columns) and computes nothing for the other
  segments of a flight (tested on a flight with a selected and an excluded segment); it has not been run on
  labels.
- **Sample concentration.** 801 of the 1 063 segments are from 2024; the 2023 events come from 6 days
  (53 of the 60 on 7 Iberian flights at 200 hPa). Segments of one flight are strongly dependent; the
  7-day block bootstrap keeps every day and flight in one block, but 33 event-days is a small number.
- **One synoptic hour.** 974 segments verify at 12 UTC (lead 36 h) and only 89 at 00 UTC (lead 24 h,
  2 event-days, n/r); the result is essentially about the 36 h forecast valid at noon.
- **Sensor.** The ICH uncertainty (mean 0.11 RHi per sample, `segment_stats.csv`) is of the size of the
  margin that defines ISSR; the "any sample" event is sensitive to it (section 3 shows the 90-105 % range).
- **Point vs cell, mismatch of events.** The frozen model predicts the sonde window event (any level
  within ± 25 hPa) and is scored here on a horizontal segment; the base rates happen to agree (0.19 vs a
  mean forecast of 0.20), but the two events are not the same.
- **Persistence, not formation.** Ice supersaturation is the condition for a contrail to persist; whether
  one forms (Schmidt-Appleman) is not evaluated, and no contrail was observed. The addendum's wording that
  equated the two is corrected in [phase6_iagos_addendum_errata.md](phase6_iagos_addendum_errata.md).
- **Few Canary segments** (31) and no CARIBIC data; IAGOS ends in 2024.
- **One training year.** The ladder learns from issue year 2022 (France mostly) and is chosen on 2023; with
  three IAGOS years nothing else is possible without touching the test.

## 7. Deviations

- **Second opening.** The first opening (2026-12-01 13:50 UTC) had two code bugs, found when its numbers
  looked too good: (1) after a rename, the IAGOS segment-mean column `rhi_mean` and the GEFS predictor
  `rhi_mean` collided, so the frozen L1 read the observation (it gave BSS +0.538, AUC 0.957 — void;
  `run1_invalid/metrics.csv`);
  (2) the ECMWF L4 PV, stored in PVU although its attribute says SI units, was multiplied by 10⁶, putting
  every segment in the "stratosphere" stratum. Both were fixed without changing any protocol choice: IAGOS
  summaries now carry an `obs_` prefix, a canary aborts if any forecast changes when every IAGOS-derived
  column is shuffled (tested), and PV is read as stored (the compact tables were corrected in place,
  `$AWR_DATA_DIR/iagos/PV_FIX.txt`). The code was re-frozen with the addendum byte-identical
  (`addendum_freeze.json`, `refreeze_after_opening`), and the test was opened a second time (14:14 UTC),
  both logged in `opened.json`. The run-1 tables are kept in `results/phase6/iagos/run1_invalid/`. The
  numbers that did not depend on the bugs are identical in both runs (C, E0, ERA5, event counts, humidity
  bias). The primary result should be weighed as opened twice; the ladder (section 5) came from a third
  opening.
- **No ECMWF L4 analysis reference**: the L4 files hold no humidity or temperature; ERA5 at the segment
  points replaces them (declared in the addendum before opening).
- **No BCP cloud data** in any IAGOS L2 file of 2022-2024; nothing uses clouds.
- **Third opening.** The IAGOS-trained ladder needed the Kaggle runs; the code was re-frozen once more
  (code only, addendum byte-identical: job folder names, point summaries of the new runs, a blind `gate`
  stage, references C and C_IAGOS for every ladder test row, a validation table per level, GEFS features
  read only for the segment keys to stay under the RAM budget) and the test was opened a third time. Its
  2024 test set contains the 801 primary 2024 segments already read in the first two openings; no choice
  was made on them (selection on 2023 only).
- **Code hardened after opening 3, not re-run.** The published numbers are those of opening 3, produced by
  `scripts/phase6_iagos.py` `cf8483c85e1e…` and `awr/sources/iagos.py` `01ea88a53cfb…`. After two
  independent reviews the runner was hardened; final hash `45519ece3ff5…` (`iagos.py` unchanged; every
  intermediate hash is in `opened.json`). Changes: the step is closed (`closed` in `opened.json`, checked
  first) and `freeze` and `open` refuse; in an opening, the blind gate is recomputed and compared with the
  frozen file, and the logical selection of segments is fixed, before the opening is registered and before
  any label column is requested; label columns are then taken only at the rows of the selected samples; the
  dry run requests no label column; every inventory hash is mandatory (both CSV tables, the inventory
  parquet, the gate file) and the freeze keeps its whole history; time cuts use the last sample of a segment
  (`t_end`; on this inventory no row changes split, `split_tend_check.csv`); the step-1 reproduction is
  checked by unique key. Each change is tested on synthetic data. **The hardened code was not run on IAGOS
  labels.** The opening-3 freeze (`addendum_freeze.json`) pinned the addendum, the code and the two
  inventory CSV tables but not the inventory parquet or the gate file; their current hashes are in
  `blind_facts.csv`, and the gate file equals the gate recomputed blind. Errata to the addendum text:
  `phase6_iagos_addendum_errata.md`.
- **Re-scores after the closing** (`rescore` and `coefficients` in `opened.json`, inputs per operation):
  paired L1 − ERA5 and the segment statistics read only the copy of the opening-3 predictions (whose labels
  opening 3 had read; its sha256 is checked before reading); the L1 check reads that copy and the saved
  coefficients, no sounding; the opening-2/3 comparison reads two aggregate tables. The coefficients
  themselves were rebuilt once by the `coefficients` stage from step-1 inputs only (the step-1 freeze, the
  Madrid soundings including the test partition step 1 had opened, step 1's `predictions.parquet`).
- **C_IAGOS for the ladder test** is the declared walk-forward climatology computed from the Iberia +
  Canaries ladder segments (3-day and targeted runs), not only the primary ones.

## Reproduce

Step 2 is closed: the published tables were written by opening 3 (`open`), and `freeze` and `open` now
refuse. What can be rerun:

```bash
~/.venvs/awr/bin/python scripts/phase6_iagos.py compact        # raw NetCDF -> $AWR_DATA_DIR/iagos/
~/.venvs/awr/bin/python scripts/phase6_iagos.py profile-winds  # aircraft winds into the profile table
~/.venvs/awr/bin/python scripts/phase6_iagos.py inventory      # blind: positions, pressure, humidity flags
~/.venvs/awr/bin/python scripts/phase6_iagos.py spec           # France / targeted extraction specs and cost
~/.venvs/awr/bin/python scripts/phase6_iagos.py era5           # ERA5 T, q at the primary valid times (CDS)
~/.venvs/awr/bin/python scripts/phase6_iagos.py gate           # blind ladder gate (GEFS availability only)
~/.venvs/awr/bin/python scripts/phase6_iagos.py checks         # blind checks (see below)
~/.venvs/awr/bin/python scripts/phase6_iagos.py dry-run        # whole pipeline on seeded noise (no label)
~/.venvs/awr/bin/python scripts/phase6_iagos.py coefficients --note "..."  # frozen L1 from step-1 inputs
~/.venvs/awr/bin/python scripts/phase6_iagos.py rescore --note "..."       # tables only (see below)
~/.venvs/awr/bin/python -m pytest tests/test_iagos.py
```

`checks` writes `gefs_source_checks.csv`, `label_selection_scope.csv`, `split_tend_check.csv` and
`blind_facts.csv`; `coefficients` writes `frozen_l1_models.json`, `frozen_l1_coefficients.csv` and
`step1_reproduction_coverage.csv`; `rescore` writes `rescore_l1_vs_era5.csv`, `rescore_frozen_l1_check.csv`,
`rescore_openings_compare.csv` and `segment_stats.csv`. The last two log their inputs in `opened.json`.
The raw IAGOS files, the compact tables and every per-segment table stay under `$AWR_DATA_DIR`; the
repository holds only the aggregate tables of `results/phase6/iagos/`.

## Data, licences and acknowledgement

- **IAGOS**: IAGOS Time Series (L2, version 3.1.x) and ancillary L4, AERIS, DOI
  [10.25326/06](https://doi.org/10.25326/06), Creative Commons Attribution 4.0
  (<https://creativecommons.org/licenses/by/4.0/>); downloaded 2026-12-01 from the IAGOS portal. Only
  aggregate statistics derived from them are published here; for the original data and possible updates see
  the IAGOS data portal (<https://iagos.aeris-data.fr/>).
  Acknowledgement required by the IAGOS data policy (<https://iagos.aeris-data.fr/data-policy/>):
  *MOZAIC/CARIBIC/IAGOS data were created with support from the European Commission, national agencies in
  Germany (BMBF), France (MESR), and the UK (NERC), and the IAGOS member institutions. The participating
  airlines (Lufthansa, Air France, Austrian, China
  Airlines, Hawaiian Airlines, Air Canada, Iberia, Eurowings Discover, Cathay Pacific, Air Namibia, Sabena)
  supported IAGOS by carrying the measurement equipment free of charge since 1994. The data are available at
  http://www.iagos.fr thanks to additional support from AERIS.*
- **ERA5**: Hersbach, H. et al. (2020), *Q. J. R. Meteorol. Soc.* 146, 1999-2049; ERA5 hourly data on
  pressure levels, Copernicus Climate Change Service (C3S) Climate Data Store, DOI
  [10.24381/cds.bd0915c6](https://doi.org/10.24381/cds.bd0915c6). Contains modified Copernicus Climate
  Change Service information 2026.
- GEFS v12 and IGRA2 as in [contrails.md](contrails.md).

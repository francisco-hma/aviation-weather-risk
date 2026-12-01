# Phase 6, step 2: IAGOS protocol addendum (`v0.6.1`)

Written on 2026-12-01 **from the blind inventory only** (positions, pressure, times and the humidity
*flags*; no IAGOS humidity value had been read) and frozen before the first humidity value is crossed with
a forecast. The freeze (sha256 of this file, of `awr/sources/iagos.py` and `scripts/phase6_iagos.py`, of the
inventory tables and of the step-1 freeze) is `results/phase6/iagos/addendum_freeze.json`; the runner
refuses to read humidity if any of them changed, and logs every opening in `results/phase6/iagos/opened.json`.
It adds to `phase6-plan.md` (sections 3, 6, 7, 12 and the 2026-12-01 amendment) and to `docs/contrails.md`;
the step-1 model is **not** changed.

## 1. Data as read (inventory: `scripts/phase6_iagos.py inventory`, blind)

- **Two IAGOS orders**: Iberia + Canaries corridor (1 170 flights) and the France strip (3 840 flights);
  4 416 distinct flights after removing the flights present in both. All **IAGOS-CORE** (no CARIBIC flight
  in either order), L2 versions 3.1.0-3.1.4, departures **2022-01-01 to 2024-12-31**: the portal returns no
  L2 for 2025-2026 (confirmed by Francisco). Carriers: Lufthansa 1 629, Eurowings Discover 1 032,
  Air France 810, Iberia 524, Air Canada 420.
- **Humidity**: `RHI_P1` (fraction) from the package-1 capacitive hygrometer (ICH), with `RHI_P1_error`,
  validity flag (0 good, 2 limited, 3 erroneous, 4 not validated, 7 missing) and process flag (2 final).
  **Only samples with validity 0 and process 2 are used.** `RHL_P1`, `H2O_gas_P1` and `air_temp_P1` come
  with the same flags. **No cloud-probe (BCP) variable exists in any of the 4 416 files.**
- **ECMWF L4 files** (one per flight): PV, PV-surface pressures, θ, w, orography — **no humidity and no
  temperature**, so they cannot serve as an analysis reference (section 6.1).
- **Compact tables** (outside the repository, `$AWR_DATA_DIR/iagos/`): `cruise/` (samples at 150-350 hPa
  inside 27.5-52 °N, 18.5 °W-10 °E; 178 MB) and `profiles/` (400-850 hPa, the same box, with the aircraft
  winds, for a later icing addendum; 42 MB), every variable copied with its flags, no flag applied.

**Inventory** (`results/phase6/iagos/inventory_segments.csv`; segments of section 2 by issue year; "labelled"
= humidity flags good on ≥ 50 % of samples; "primary" = labelled, in the ± 25 hPa window, cell with GEFS
summaries; expected event-days per section 5):

| match | region | issue year | labelled segments | primary segments | flights | days | 7-day blocks | expected event-days |
|---|---|---|---|---|---|---|---|---|
| 3-day GEFS runs | Iberia + Canaries | 2022 | 108 | 96 | 7 | 7 | 7 | 1.2 |
| 3-day GEFS runs | Iberia + Canaries | 2023 | 185 | 166 | 13 | 13 | 10 | 3.2 |
| 3-day GEFS runs | Iberia + Canaries | 2024 | 1 131 | 801 | 99 | 79 | 47 | 27.4 |
| 3-day GEFS runs | France (no GEFS yet) | 2022 | 351 | 315 | 42 | 36 | 30 | 12.1 |
| 3-day GEFS runs | France (no GEFS yet) | 2023 | 566 | 510 | 65 | 49 | 32 | 17.4 |
| 3-day GEFS runs | France (no GEFS yet) | 2024 | 1 166 | 1 076 | 104 | 72 | 45 | 26.8 |
| any 00/12 UTC | Iberia + Canaries | 2022 | 285 | 249 | 20 | 19 | 15 | 3.6 |
| any 00/12 UTC | Iberia + Canaries | 2023 | 579 | 507 | 44 | 39 | 19 | 10.1 |
| any 00/12 UTC | Iberia + Canaries | 2024 | 3 468 | 2 350 | 290 | 245 | 52 | 84.9 |
| any 00/12 UTC | France | 2022 | 971 | 862 | 132 | 117 | 39 | 39.2 |
| any 00/12 UTC | France | 2023 | 1 740 | 1 574 | 207 | 156 | 40 | 51.9 |
| any 00/12 UTC | France | 2024 | 3 279 | 3 017 | 327 | 235 | 52 | 84.5 |

The **primary set** (3-day runs, Iberia + Canaries, 2022-2024): **1 063 segments** (Iberia 1 032, Canaries
corridor 31; 300 hPa 57, 250 hPa 562, 200 hPa 444; lead 36 h / 12 UTC 974, lead 24 h / 00 UTC 89) from
119 flight legs on **99 days**, **64 seven-day blocks**, **31.8 expected event-days**. Median segment
length 55.0 km (27.6-56.0), median 56 samples. Another 72 labelled segments lie at 150-175 or 325-350 hPa
(sensitivity only). The 3-day runs catch about a third of what any 00/12 UTC run would (99 of ~300 days).

## 2. Cruise segments

Code: `awr.sources.iagos.cut_segments` (tested in `tests/test_iagos.py`).

- **Samples kept**: valid position; aircraft pressure `air_press_AC` with validity flag 0; 150 ≤ p ≤ 350 hPa;
  inside Iberia (35.5-44 °N, 10 °W-4 °E) or the Canaries corridor (27.5-35.5 °N, 18.5-5 °W) (France,
  44-52 °N, 10 °W-10 °E, is training only, section 7); within ± 1.5 h of a GEFS valid time.
- **Level**: each sample is assigned to the nearest of 300/250/200 hPa. A segment is **in the window** when
  every sample is within L ± 25 hPa — the window of the frozen step-1 event; the primary set uses only
  in-window segments (175-325 hPa). Segments at 150-175 or 325-350 hPa (assigned to 200 or 300 hPa) are a
  declared sensitivity.
- **Runs and cuts**: a run is a sequence of kept samples with the same valid time, area and level and no gap
  over 60 s; each run is cut every **55 km** of great-circle distance (one 0.5° GEFS cell); a remainder
  shorter than 27.5 km is dropped.
- **Label coverage**: a segment carries a label only if at least 50 % (and at least 10) of its samples have
  RHI validity flag 0 (good) **and** process flag 2 (final). Only those samples enter its humidity.
- **Cell**: the GEFS 0.5° grid point nearest to the sample at half the segment's along-track length
  (`awr.upper.points` convention). It must have stored GEFS summaries: a `contrail_box` cell (Iberian box
  35-44.5 °N, 10 °W-4.5 °E) or a station/route cell of the `contrails` job (the Canaries corridor is covered
  only along LEMD-GCLP and at Tenerife). No spatial tolerance.

## 3. Time match and forecasts

- **Runs**: the 751 GEFS runs already extracted for step 1 (`upper/contrails`, 00 UTC every 3 days from
  2020-10-01). Valid times: init + 24 h (00 UTC) and init + 36 h (12 UTC), the two leads the frozen model
  knows. A segment belongs to the valid time it is within ± 1.5 h of.
- **Issue time** and **years**: as in step 1, init + 6 h; every split and every reference uses the issue
  year, and a label is usable for fitting only if its valid time is before 1 January of the year it serves.
  All segments of one valid time share one issue time, so a flight leg and a day never straddle two parts.

## 4. Event

**ISSR (primary) = at least one good 4-s sample of the segment with RHi ≥ 100 %** (`any_ge100`).

Why "any" and not the segment mean:
1. it is the analogue of the frozen event, which is a **maximum over a sample** (any sonde level within
   L ± 25 hPa); a mean would be a different, rarer event and the frozen model was not built for it;
2. it is the operational question: a persistent contrail forms wherever along the segment the air is
   ice-supersaturated, not where the 55 km average is;
3. the ICH capacitive sensor responds slowly at cruise temperatures, so consecutive 4-s values are
   smoothed and not independent; a single value above 100 % is not one isolated noisy sample.
The price is sensitivity to the sensor uncertainty (`RHI_P1_error`, per sample in the files; its mean is
reported after opening): declared sensitivities are the segment mean ≥ 100 % (`mean_ge100`) and any sample
≥ 90/95/105 % (`any_ge090/095/105`).

## 5. Primary result and the minimum-sample rule

> **Brier score of ISSR (section 4) on the IAGOS cruise segments over Iberia and the Canaries corridor
> (section 2), matched to the 3-day GEFS runs (section 3), issue years 2022-2024, all three levels pooled:
> the FROZEN step-1 L1 against the frozen step-1 climatology C. Success = paired difference L1 − C with a
> 95 % interval below 0 and BSS ≥ 0.05 — the step-1 criterion unchanged.**

- **Frozen L1, no refit on IAGOS.** For each issue year Y, the model step 1 itself used for Y: features
  `base+neighbours`, Madrid pooling, ridge strength re-selected on the frozen grid (labels before Y−1 /
  issued in Y−1) and refitted on every Madrid label valid before Y; for Y = 2022 (before the step-1 test)
  the development model (frozen l2 = 0.01, labels 2020-10..2021). The runner asserts that
  `results/phase6/frozen_choices.json` has the sha256 under which step 1 opened its test
  (`90cd8b239209…`, `results/phase6/test_opened.json`) and that the rebuilt models reproduce step 1's own
  Madrid test forecasts (`results/phase6/predictions.parquet`) exactly; checked before this addendum was
  frozen: maximum absolute difference 0.0 for 2023, 2024, 2025 and 2026.
- **C** is step 1's climatology unchanged: the Madrid sonde frequency of the step-1 event by month × level
  over the calendar years before the issue year. It is a climatology of a different event (a vertical
  ± 25 hPa sonde window, not a 55 km horizontal segment); L1 is calibrated to the same sonde event, so the
  comparison is a fair transfer test of both, and the base-rate mismatch is shown, not corrected.
- **Uncertainty**: block bootstrap of the paired Brier differences, 7-day blocks of init dates (the frozen
  step-1 block length; every segment of a day, hence of a flight leg, stays in one block), 2 000 resamples,
  seed 20261201; Diebold-Mariano as a cross-check.
- **Minimum-sample rule, decided here from the inventory.** Expected event-days are computed blind:
  Σ over days of 1 − Π over the levels flown that day of (1 − p_L), with p_L the step-1 development
  frequency of the sonde window event at Madrid (300 hPa 0.249, 250 hPa 0.242, 200 hPa 0.161;
  `results/phase6/humidity_bias.csv`). **Step 2 is a verification if the primary set has ≥ 20 expected
  event-days and ≥ 30 seven-day blocks; otherwise it is descriptive** (numbers reported, no verdict). After
  opening, any table cell with fewer than 20 realised event-days or 30 blocks is labelled "n/r", as in step 1.

## 6. Declared secondary analyses (Benjamini-Hochberg over every paired comparison except the primary)

### 6.1 References and variants on the same segments
- **E0, the raw GEFS**: fraction of the 31 members with RHi ≥ 100 % at the cell and level.
- **C_IAGOS**: walk-forward IAGOS climatology, frequency of the event by level × season over the segments
  whose label is valid before 1 January of the issue year (level only below 20 segments in a cell);
  defined from 2023.
- **ERA5 analysis reference — NOT a forecast**: 1 if ERA5 RHi ≥ 100 % (from T and q at the target level,
  Murphy and Koop 2005, nearest 0.25° point to the segment midpoint, at the valid time), else 0. An analysis
  knows the state it describes, so it is an upper reference for a grid-model humidity, not a competitor.
  It replaces the IAGOS ECMWF L4 files, which hold no humidity or temperature (PV, θ, w and orography only)
  and are not used as a reference. Their PV is kept only to split segments into troposphere (< 2 PVU) and
  stratosphere (≥ 2 PVU), a descriptive stratum.
- **Event variants**: segment mean ≥ 100 %; any sample ≥ 90 / 95 / 105 %.
- **Subsets**: level; issue year; area (Iberia, Canaries); lead (24 h ↔ 00 UTC, 36 h ↔ 12 UTC); troposphere
  vs stratosphere; all 150-350 hPa segments (window not required).

### 6.2 Humidity bias: sonde vs IAGOS vs GEFS (and ERA5)
Per level: mean RHi of IAGOS segments vs the GEFS ensemble mean at the same cell and valid time (bias,
median, correlation); frequency of RHi ≥ 100 % in IAGOS samples, segments (any, mean), GEFS members and the
step-1 Madrid sonde; upper percentiles and maxima; the same against ERA5. A colocated subset: IAGOS segments
within one GEFS cell of Madrid 08221 at the valid time of a sounding, against that sounding (standard-level
RHi and the window event). Histograms of RHi per level for the IAGOS 4-s samples next to the step-1 Madrid
sonde and GEFS-member histograms.

### 6.3 Levels trained with IAGOS (Francisco, 2026-12-01; declared secondary, never the primary)
- **L1_IAGOS**: the L1 structure (same features, ridge logistic, frozen l2 grid) fitted on IAGOS segments
  only.
- **L1_JOINT**: the L1 structure on Madrid sonde cases + IAGOS segments, with a source indicator
  (`src_iagos`, set to 1 for prediction); **L2_JOINT** (boosting, frozen depth × iterations grid, Madrid
  sondes), **L3_JOINT** (the step-1 network, frozen hidden × weight-decay grid and fixed settings, all five
  stations' sondes, level embedding, 5 seeds, early stopping on validation), **L4_JOINT** = mean of L1-L3.
- **Split, fixed from the inventory** (IAGOS L2 ends on 2024-12-31 for every area; nothing exists for
  2025-2026): **train = labels valid before 2023-01-01 (issue year 2022); validation = issued in 2023 with
  labels before 2024-01-01; test = issued in 2024**, Iberia + Canaries only. 2024 is the only year with
  enough segments for a test (inventory table); a split with two test years would leave one training year
  with almost no segments. Final refit for the test: every label valid before 2024-01-01 (train +
  validation). Hyper-parameters chosen on validation (Brier), measured once on the test.
- **No leakage**: splits by issue year, all segments of a valid time together (so a flight leg and a day
  never straddle two parts); sonde rows cut at the same dates (labels before 2023-01-01 for selection,
  before 2024-01-01 for the refit); IAGOS climatology walk-forward; France rows only in train/validation.
- **France strip (44-52 °N, 10 °W-10 °E) is training-only**, with the same year split as Iberia: its
  issue-2022 segments in train, issue-2023 in validation, issue-2024 never used. It needs GEFS summaries the
  3-day extraction does not have (outside the Iberian box): the targeted Kaggle extraction specified in
  `results/phase6/iagos/extraction_spec_france.json`. Validation uses every area (France included).
- **Gate (blind)**: the ladder runs only if train and validation each have ≥ 20 expected event-days and the
  test ≥ 20 expected event-days and ≥ 30 blocks, counted on segments whose GEFS summaries exist at run time;
  otherwise it is reported as pending (no number). Test comparisons: each level vs the frozen L1, vs C and
  vs C_IAGOS; L2/L3/L4/L1_IAGOS vs L1_JOINT.

### 6.4 Learning curve (Francisco, 2026-12-01)
For L1_IAGOS, L1_JOINT and L3_JOINT (the network above all): refit on 25 / 50 / 75 / 100 % of the
training **days** (all flights of a kept day together; nested subsets from one permutation, seed
20261201), hyper-parameters fixed at those chosen with 100 %, sondes unchanged, the **same validation set**
(issue year 2023); validation Brier with 7-day block-bootstrap intervals at each size. **Rule**: if the
Brier gain from 75 % to 100 % exceeds **0.002**, or its paired 95 % interval excludes 0 (lower bound > 0),
the curve has **not flattened**, and the recommendation is to extend training to Western Europe / the North
Atlantic (a new Kaggle extraction); otherwise stop. The curve never touches the test window (2024). It runs
with the ladder (same gate).


## 7. Decisions taken from the inventory

1. **Mode: verification.** The primary set has 31.8 expected event-days (≥ 20) and 64 blocks (≥ 30), so the
   primary result gets a verdict under the step-1 criterion. Realised counts below the thresholds in any
   cell are reported as "n/r".
2. **No targeted extraction for the primary.** Matching every 00/12 UTC valid time over Iberia + Canaries
   would add 2 043 segments on 204 days and needs 204 extra runs: 19.7 h of serial GEFS reads (5.8 min per
   run for two leads, plan section 6) and 33.9 GB in transit — far over the 2 h Mac budget of the brief. It
   is **not** run on the Mac; the list of runs and the cost are in
   `results/phase6/iagos/extraction_cost_iberia.json` for a Kaggle run **if Francisco approves it**. If it is
   run, those segments form a declared **extension** scored with exactly these rules and reported apart from
   the primary (the primary set stays the 3-day-run matches).
3. **France strip: training only**, GEFS summaries by a targeted Kaggle extraction specified in
   `results/phase6/iagos/extraction_spec_france.json` (273 runs, issue years 2022-2023 only, leads 24/36,
   the 697 cells of 44-52 °N × 10 °W-10 °E, all five stored levels; ≈ 26 h serial, ≈ 45 GB in transit,
   ≈ 0.26 GB stored). The test year 2024 is deliberately not listed.
4. **Ladder and learning curve: pending.** With the 3-day runs alone the training part (issue year 2022,
   Iberia + Canaries) has 1.2 expected event-days and the validation part 3.2: the gate of section 6.3 fails
   and no IAGOS-trained number is reported. With the France extraction the expected event-days of train
   and validation become 39.2 (958 segments, 117 days) and 52.5 (1 740 segments, 156 days); the test (2024,
   Iberia + Canaries, 3-day runs) has 27.4 and 47 blocks, so the gate would pass. The runner re-evaluates
   the gate on whatever GEFS summaries exist when it is run.

## 8. Leakage and validity checks
- [x] No IAGOS humidity value was read before this freeze: the inventory reads positions, pressure and the
  humidity *flags* only (`read_flight(..., humidity=False)`, `frame_from_table(..., humidity=False)`;
  tested); the compact tables copy the values without reading them into any statistic.
- [x] The frozen step-1 L1 is rebuilt with the step-1 freeze hash and reproduces step 1's own forecasts
  exactly (section 5); it is never refitted on IAGOS.
- [x] A dry run of the whole open stage on seeded noise instead of humidity (`phase6_iagos.py dry-run`,
  outputs in the scratch folder, nothing registered; with `AWR_DRY_LADDER=1` it also runs the ladder and
  the learning curve whatever the gate) checked the code before the opening; it also confirmed that the
  rebuilt frozen L1 reproduces step 1 (maximum difference 0.0) and that the ERA5 points exist for all
  1 063 primary segments.
- [x] Ladder and learning curve: issue-year splits, sondes cut at the same dates, France training-only,
  test window untouched by the curve.
- [x] Every opening is logged (`results/phase6/iagos/opened.json`); the runner refuses to open if the
  addendum, the step-2 code or the step-1 freeze changed.

## 9. What is published
Aggregate tables in `results/phase6/iagos/` (counts, scores, intervals, reliability bins, bias summaries,
histograms per 0.05 RHi bin) and figures `docs/img/phase6_iagos_*.png`. **No IAGOS sample, segment or
flight-level value is redistributed**: the compact tables and per-segment scratch stay in
`$AWR_DATA_DIR` (outside the repository). IAGOS data: IAGOS Time Series, AERIS, DOI
[10.25326/06](https://doi.org/10.25326/06), CC BY 4.0; acknowledgement as required by the IAGOS data
policy (<https://iagos.aeris-data.fr/data-policy/>), reproduced in `docs/contrails_iagos.md`. ERA5:
Hersbach et al. (2020), Copernicus Climate Change Service, ERA5 hourly data on pressure levels.

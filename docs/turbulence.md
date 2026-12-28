# Hazard 5: clear-air turbulence by flight level (GEFS ensemble, verified against US pilot reports)

Phase 5 of the project ([README](../README.md) · code [`awr/turbulence.py`](../awr/turbulence.py),
[`scripts/phase5_turbulence.py`](../scripts/phase5_turbulence.py) · tables
[`results/phase5/`](../results/phase5/)). Every number on this page is read from `results/phase5/`, which
holds **run 2**: the closed test opened for the second and last time on 2026-12-01 at 14:50 UTC, after the
G3 protocol fixes, with the choices re-frozen at 14:45 UTC in
[`frozen_choices_recheck.json`](../results/phase5/frozen_choices_recheck.json). Both openings, with code
hashes, are logged in [`test_opened.json`](../results/phase5/test_opened.json); run 1 is archived in
[`results/phase5/run1_original/`](../results/phase5/run1_original/) and compared in section 12. **Skill is
measured over the contiguous US against PIREPs; nothing is verified over Spain.** The verifying event is
"moderate or worse turbulence reported at FL240-FL450", which **mixes convective and mountain-wave
turbulence with CAT** (section 3).

## 1. Primary result (declared in the plan before any test number)

> **AUC of TURB_MOG (moderate or worse turbulence reported) against explicit NEG / SMOOTH reports,
> 400-150 hPa, CONUS, leads 24-48 h of the 00 UTC GEFS run, test runs 2025-01-11..2026-11-18 (53 runs,
> 14 148 reports: 8 572 MOD+, 5 576 NEG/SMOOTH).** 95 % intervals from a block bootstrap over forecast runs
> (2 000 resamples).
>
> - **L1** (ridge logistic on the 31-member ensemble of a GTG-type combination G): AUC
>   **0.766 [0.747, 0.782]**.
> - Against the walk-forward PIREP climatology **C** (0.637 [0.613, 0.661]): **+0.129 [+0.112, +0.145]**.
> - Against **DL**, the same logistic with the control member only (0.732 [0.711, 0.752]):
>   **+0.033 [+0.023, +0.042]**.
> - Against Ellrod TI1 of the control member, **D1** (0.700 [0.679, 0.718]), the index named by the stop
>   rule: +0.066 [+0.054, +0.078].
> - Verdict by the pre-registered rule (stop unless L1 beats C and D1; success if it also beats DL with both
>   primary intervals above 0 **and** at least +0.02 over the best reference): **success**. The margin over
>   the best reference (DL) is 0.033. The 0.02 margin is a design choice of the plan, pending Francisco's
>   validation at G1.
> - Delivered level (chosen on 2024 validation only): **L1**. Boosting, the network and their combination
>   did not beat it by the 0.005 rule in validation, and on the test they are within +-0.002 of it.

![Headline: ROC curves with 95 % bands on the US test and the Spanish route section](img/phase5_headline.png)

*Left: PODy against 1 - PODn on the test reports for C, D1 (Ellrod TI1, control), G (combination, control)
and L1, with pointwise 95 % block-bootstrap bands. Right: the route product over Spain for one illustrative
run (fraction of GEFS members whose G is at least 0.07, chosen on development data for PODn about 0.8 at
"fraction >= 0.5"), with the ensemble-mean wind speed contoured (the jet); its PODy / PODn are measured on
US test PIREPs, not over Spain.*

## 2. Problem

A dispatcher planning tomorrow's flight asks: which cruise level avoids moderate or severe turbulence? A
cabin crew asks when to seat passengers. Today's tools (SIGWX, SIGMETs, the WAFS turbulence fields) are
deterministic. What is missing is a **probability by flight level one to two days ahead**. This phase builds
clear-air-turbulence (CAT) diagnostics from the 31-member NOAA GEFS ensemble and scores them, honestly,
where they can be scored: over the contiguous US, against pilot reports.

What it is not: not an aeronautical meteorological service; no convective, mountain-wave or wake turbulence
forecast (but see section 3: the verifying reports mix them in); no measured EDR (in situ EDR is not public);
**no skill claim over Spain**.

## 3. Events and truth

Truth: IEM PIREPs, `TURBULENCE` field parsed by `awr.sources.pirep`. Scope: CONUS box 24-50 N, 125-66 W;
ISA pressure of the reported flight level 400-150 hPa (FL240 at 392.7 hPa to about FL445; FL450 is 147.5
hPa and falls just outside); within +-1 h of a GEFS valid time; reports flagged `dup` and reports without
position or level removed.

| event | yes | no | outside |
|---|---|---|---|
| **TURB_MOG (primary)** | highest intensity MOD, SEV or EXTRM (`LGT-MOD` counts as MOD) | `NEG`, `SMOOTH` | LGT, unparsed |
| TURB_CAT | MOD+ typed `CAT` in the field | `NEG` | the rest |
| TURB_NOCONV | MOD+ with no TS/CB/convective word in the field or the report, not typed `CHOP`, outside June-August | `NEG` outside June-August | the rest |
| TURB_SEV | SEV or EXTRM | `NEG` | the rest |

**The primary event mixes convective and mountain-wave turbulence with CAT**: it cannot be separated without
lightning or radar. TURB_CAT and TURB_NOCONV measure how much that matters. **There is no base rate**: the
yes/no mix is set by who reports, so ranking skill (AUC, PODy against 1 - PODn) is the measure, and Brier
scores are quoted only "inside the PIREP sample".

**Counts (plan T0, development period 2023-2024, all in-scope reports with a TURBULENCE field):** 587 259
reports; 233 047 MOD+, 129 549 NEG/SMOOTH, 224 663 outside (mostly LGT). Of the MOD+ reports, 47 % name no
type; of the typed ones 91.5 % say `CHOP` and 8.3 % `CAT`; only 0.04 % name TS/CB or convection. So the
reports themselves cannot separate convective from clear-air turbulence. Counts by split, year, band, region,
hour, aircraft class and type within +-1 h of a valid time: `results/phase5/counts.csv`.

## 4. Data

- **Forecasts.** GEFS v12, 0.5 deg, 31 members, 00 UTC runs every 13 days 2023-01-01..2026-11-18 (110 runs),
  leads 24, 30, 36, 42, 48 h. Per member, at 400/300/250/200/150/100 hPa: `UGRD`, `VGRD`, `TMP`, `HGT` and
  the horizontal derivatives of u, v, T and Z computed on the full 0.5 deg grid before it was discarded
  (`cat_points` of the shared extraction, [`upper_air_schema.md`](upper_air_schema.md)); only cells within
  one cell of a PIREP (+-2 h) and along three Spanish great-circle routes were kept.
- **Colocation.** Report -> nearest 0.5 deg cell and nearest extracted valid time; vertical derivatives on
  the stored layer that brackets the report's ISA pressure (400-300, 300-250, 250-200 or 200-150 hPa); level
  quantities interpolated linearly in ln p inside that layer. The colocation code receives positions only;
  labels are joined afterwards by report id (tested).
- **Splits.** A case is train (2023), validation (2024) or test (2025-01-01..2026-11-30) only when its run's
  init, its valid time **and** the pilot's report time all fall in that period; otherwise it is embargoed
  (`awr.turbulence.assign_split`, tested). So no training case verifies inside 2024 and no validation case
  inside the test. The embargoed 2023-run cases verifying in 2024 enter only the 2023-2024 refit before the
  test.

## 5. Method: the ladder

All levels are scored on **the same reports** (rows where every input exists).

**Indices per member** (`awr.turbulence.member_cat_indices`; formulas and sources in the docstrings):

| index | definition | source of the formula |
|---|---|---|
| VWS | vertical wind shear of the bracketing layer, abs(V_up - V_lo) / dz | standard |
| TI1 | Ellrod TI1 = VWS x DEF (layer-mean total deformation) | Ellrod and Knapp (1992), as restated by Sharman et al. (2006, Eqs. A15-A17); primary not read |
| TI2 | VWS x (DEF + CVG) | same |
| 1/Ri | inverse bulk Richardson number of the layer, Ri floored at 0.01 | standard (N^2 / S^2) |
| Brown | Phi S^2 / 24, Phi = sqrt(0.3 zeta_a^2 + DSH^2 + DST^2) | Sharman et al. (2006, Eqs. A13-A14) |
| Dutton | 1.25 S_H + 0.25 S_V^2 + 10.5, S_H = (u/s) ds/dy - (v/s) ds/dx (m/s per 100 km), S_V in m/s per km | Sharman et al. (2006, Eqs. A26-A27); units from Overeem (2002, KNMI TR-244, which prints the opposite sign of S_H) |
| V x DEF | wind speed x total deformation | plan list |
| abs(grad T) | horizontal temperature gradient on the isobaric surface | plan list |

**GTG-type combination G** (`awr.turbulence.edr_map`, `gtg`): each index D is mapped to an "EDR equivalent"
with the lognormal remapping of Sharman and Pearson (2017): ln EDR = C1 + C2 (ln D - mean ln D) / sd ln D,
with C1 = -2.953 and C2 = 0.602 (climatological mean and s.d. of ln EDR at 20-45 kft). **These constants were
read in a secondary source** (Kim et al. 2020, *Atmos. Meas. Tech.* 13, sect. 3.1, Eqs. 4-6; the same values
in Kim et al. 2022, AMT 15, Eq. 11); the primary paper was not readable. The mean and s.d. of ln D were fitted
on the 2023 training reports (all members pooled) and frozen; GTG fits them over the whole domain, here only
report cells exist. G is the equal-weight mean of the eight mapped indices; Gw weights them by their 2023 AUC
above 0.5. **G is an EDR equivalent, never compared with in situ EDR** (none is public).

| level | what it is | inputs |
|---|---|---|
| **C** | walk-forward PIREP climatology: frequency of yes among reports made **before the run was available** (init + 6 h, the GEFS convention of `awr.pipeline.LATENCY_H`), pressure band x region x calendar month x synoptic hour, shrunk towards coarser strata (10 pseudo-reports) | past labels only |
| D1 | Ellrod TI1 of the control member | control |
| D2 | TI2 and VWS of the control (single-index rows) | control |
| E0 | fraction of members with TI1 above a threshold chosen on 2023 (a quantile of the training control TI1) | members |
| G / Gw | the combination on the control member | control |
| DL | ridge logistic: ln G of the control, logit C, pressure, lead | control + C |
| **L1** | ridge logistic: member mean and s.d. of ln G, fraction of members with G >= g* (g* chosen on 2023), logit C, pressure, lead | members + C |
| L2 | gradient boosting (sklearn `HistGradientBoosting`; LightGBM does not import, libomp missing), same rows and columns as L1, depth / leaf size / trees chosen on 2024 | as L1 |
| L3 | binary network built on `awr.postprocess.drn.Net` (region embedding, first event head with cross-entropy), 5 seeds averaged, width / epochs from 2024 | as L1 + region |
| L4 | combination of L1-L3: weights fitted on one half of the 2024 runs and checked on the other, both ways, kept only if they beat the simple mean on both halves | L1, L2, L3 |

- **Fitting.** Train 2023, validate 2024; every choice in `results/phase5/frozen_choices.json`
  (timestamp, code hashes) and every variant in `results/phase5/experiments.csv`. For the test, DL-L3 were
  refit on 2023-2024 with the frozen settings; the EDR mapping, thresholds, G weights and L4 weights stay as
  frozen. Delivered level: the simplest of L1-L4 unless a later one is at least 0.005 higher in validation AUC
  (design choice, as in phase 4).
- **Secondary events** are scored with the TURB_MOG models (no refit); their reference C is their own
  walk-forward climatology.
- **Verification.** AUC with a block bootstrap over forecast runs (2 000 resamples), paired differences on
  identical resamples; "n/r" with fewer than 20 valid times with an event or fewer than 30 runs;
  Benjamini-Hochberg (q = 0.05) over the secondary differences.
- **Pre-registered verdict** (plan section 3, frozen before the test): *stop* (publishable negative) if the
  interval of L1 - C or of L1 - D1 is not above 0; else *success* if L1 - DL is also above 0 and
  L1 - max(C, DL) >= 0.02; else *partial success*.

## 6. Results (test 2025-01..2026-11)

### 6.1 The ladder

| level | AUC | 95 % CI |
|---|---|---|
| C walk-forward PIREP climatology | 0.637 | [0.613, 0.661] |
| D1 Ellrod TI1, control | 0.700 | [0.679, 0.718] |
| D2 Ellrod TI2, control | 0.677 | [0.656, 0.696] |
| D2 vertical wind shear, control | 0.670 | [0.651, 0.688] |
| E0 member fraction with TI1 above the 2023 threshold | 0.726 | [0.705, 0.745] |
| G combination, control (equal weights) | 0.706 | [0.685, 0.725] |
| Gw combination, control (AUC weights) | 0.705 | [0.685, 0.724] |
| DL logistic, control | 0.732 | [0.711, 0.752] |
| L1m logistic, member mean of ln G only (ablation, added before the freeze) | 0.747 | [0.726, 0.767] |
| **L1 logistic, ensemble (delivered)** | **0.766** | **[0.747, 0.782]** |
| L2 gradient boosting | 0.766 | [0.747, 0.783] |
| L3 network (5 seeds) | 0.764 | [0.745, 0.781] |
| L4 simple mean of L1-L3 | 0.768 | [0.749, 0.785] |

All rows: the same 14 148 reports.

![Ladder of AUC with 95 % intervals](img/phase5_ladder.png)

Secondary differences (Benjamini-Hochberg at q = 0.05 over all secondary differences with enough data,
strata included):

| difference | dAUC | 95 % CI | BH |
|---|---|---|---|
| G - D1 (does the combination beat TI1 alone?) | +0.006 | [-0.000, +0.013] | - |
| Gw - G (AUC weights vs equal weights) | -0.001 | [-0.001, +0.000] | - |
| E0 - D1 (member fraction vs control, raw TI1) | +0.026 | [+0.019, +0.034] | reject |
| L1m - DL (member mean of ln G instead of the control's) | +0.014 | [+0.011, +0.019] | reject |
| L1 - L1m (adding member spread and member fraction) | +0.019 | [+0.010, +0.028] | reject |
| L2 - L1 (boosting) | +0.000 | [-0.003, +0.004] | - |
| L3 - L1 (network) | -0.001 | [-0.006, +0.003] | - |
| L4 - L1 (combination) | +0.002 | [+0.000, +0.005] | reject |

Reading:

- **Every forecast level beats the PIREP climatology** by a wide margin; the classical index alone (D1,
  Ellrod TI1 of the control) is +0.063 above C.
- **The combination G hardly beats TI1 alone** (+0.006, interval touching 0) and AUC weights change
  nothing. On a 0.5 deg grid with 50-100 hPa layers most of the eight indices carry the same information
  (shear and deformation of the same layer).
- **What the ensemble adds, and what it may not be.** L1 - DL = +0.033 splits into +0.014 from replacing
  the control's ln G by the member mean (L1m - DL) and +0.019 from the member spread and the member
  fraction (L1 - L1m). For the raw index, the ensemble-mean TI1 reaches 0.734 against 0.700 for the control,
  but the neighbourhood maximum of the control (its largest TI1 over the 3 x 3 surrounding cells) already
  reaches 0.717 (`sensitivities.csv`): about half of that gain is obtained from the control alone by
  looking at the neighbouring cells. The ensemble gain is therefore consistent with averaging noisy
  grid-scale derivatives, not necessarily with "flow-dependent uncertainty"; a control-member logistic fed
  with neighbourhood values was not tested, so the share of L1 - DL that a cheaper neighbourhood method
  would also give is unknown.
- **Non-linear learners add nothing that matters here**: L2 +0.000 and L3 -0.001 against L1 (intervals
  across 0); L4 +0.002 [+0.000, +0.005], formally above 0 after BH but far below any useful size; the five
  network seeds span 0.759-0.766 (`seed_spread.csv`), as the plan amendment anticipated with six inputs.
- Validation (2024, 28 runs) gave the same ordering: L1 0.768, DL 0.732, D1 0.687, C 0.665; L1 - C +0.104
  [+0.077, +0.131], L1 - DL +0.037 [+0.023, +0.052] (`results/phase5/validation/`).

### 6.2 Secondary events (models of TURB_MOG, no refit)

| event | yes / no | C | D1 | DL | L1 | L1 - C | L1 - DL |
|---|---|---|---|---|---|---|---|
| TURB_CAT (MOD+ typed `CAT` vs NEG) | 391 / 5 551 | 0.671 | 0.716 | 0.766 | **0.801** | +0.130 [+0.100, +0.163] | +0.035 [+0.016, +0.053] |
| TURB_NOCONV (outside Jun-Aug, no TS/CB, not `CHOP`) | 3 712 / 4 017 | 0.626 | 0.691 | 0.723 | **0.761** | +0.135 [+0.115, +0.155] | +0.039 [+0.027, +0.051] |
| TURB_SEV (SEV/EXTRM vs NEG) | 106 / 5 551 | 0.728 | 0.722 | 0.777 | **0.851** | +0.123 [+0.061, +0.191] | +0.074 [+0.037, +0.114] |

L1 [95 % CI]: TURB_CAT 0.801 [0.769, 0.831], TURB_NOCONV 0.761 [0.743, 0.780], TURB_SEV 0.851 [0.810, 0.893].
Reports explicitly typed as CAT, and severe reports, are ranked better than the mixed primary event; the
NOCONV subset is close to the primary. TURB_NOCONV has 39 test runs (summer runs excluded). For TURB_SEV,
the climatology beats TI1 alone (0.728 vs 0.722): severe reports cluster in place and season.

### 6.3 Single indices

![AUC of each index, control member and ensemble mean](img/phase5_by_index.png)

| index | control | ensemble mean |
|---|---|---|
| VWS | 0.670 | 0.704 |
| Ellrod TI1 | **0.700** | **0.734** |
| Ellrod TI2 | 0.677 | 0.718 |
| 1/Ri | 0.660 | 0.694 |
| Brown | 0.686 | 0.724 |
| Dutton | 0.624 | 0.648 |
| V x DEF | 0.652 | 0.671 |
| abs(grad T) | 0.620 | 0.658 |

(95 % intervals in `by_index.csv`, all about +-0.02.) TI1 is the best single index in both forms; every
index gains 0.02-0.04 from the ensemble mean.

### 6.4 Where and for whom it works

![AUC by stratum for C, D1 and L1](img/phase5_by_stratum.png)

| stratum | C | D1 | DL | L1 | MOD+ / reports |
|---|---|---|---|---|---|
| Central-N | 0.533 | 0.658 | 0.661 | 0.714 | 1 082 / 1 798 |
| Central-S | 0.676 | 0.707 | 0.745 | 0.781 | 1 070 / 1 578 |
| East-N | 0.555 | 0.692 | 0.703 | 0.737 | 2 619 / 4 256 |
| East-S | 0.665 | 0.729 | 0.754 | 0.785 | 1 753 / 3 652 |
| Mountain | 0.527 | 0.668 | 0.655 | 0.707 | 1 461 / 2 232 |
| West | 0.602 | 0.705 | 0.701 | 0.739 | 587 / 632 |
| 400-300 hPa | 0.660 | 0.703 | 0.741 | 0.770 | 2 240 / 3 628 |
| 300-250 hPa | 0.628 | 0.719 | 0.745 | 0.777 | 1 585 / 2 428 |
| 250-200 hPa | 0.629 | 0.691 | 0.723 | 0.760 | 3 802 / 6 531 |
| 200-150 hPa | 0.607 | 0.689 | 0.721 | 0.755 | 945 / 1 561 |
| jet | 0.639 | 0.698 | 0.732 | 0.764 | 8 171 / 13 393 |
| turboprop | 0.690 | 0.751 | 0.787 | 0.836 | 84 / 239 |
| lead 24 h | 0.635 | 0.717 | 0.741 | 0.776 | 2 223 / 3 475 |
| lead 48 h | 0.619 | 0.676 | 0.712 | 0.748 | 2 067 / 3 417 |

- **The pooled AUC flatters a little.** The mean over the six regions is 0.744 for L1 (0.593 for C, 0.693
  for D1, 0.703 for DL) against 0.766 pooled: part of the pooled skill is telling regions apart. L1 beats C
  in every region (smallest gain: Central-S, +0.106 [+0.064, +0.154]; widest interval: West, +0.136
  [+0.033, +0.234]).
- **Mountain and the West are the weakest regions**, and there the control-member logistic DL does no
  better than TI1 alone; mountain-wave turbulence is not resolved at 0.5 deg.
- Skill falls with lead (0.776 at 24 h, 0.748 at 48 h). The 06 UTC valid time (lead 30 h, 501 reports,
  night over the US) scores 0.836 on few reports.
- Seasons and years have fewer than 30 runs and are "n/r" by the protocol (JJA 0.790 and SON 0.790 against
  DJF 0.732 and MAM 0.722, `by_stratum.csv`); pistons (8 reports) and reports naming TS/CB (20) are n/r.
- Jets are 95 % of the test reports, so "jets only" is close to the pooled result (L1 0.764).

### 6.5 Operating points and value

| level | PODy at PODn 0.7 | at 0.8 | at 0.9 |
|---|---|---|---|
| C | 0.466 | 0.334 | 0.214 |
| D1 | 0.599 | 0.464 | 0.296 |
| G | 0.608 | 0.468 | 0.299 |
| DL | 0.630 | 0.506 | 0.330 |
| L1 | 0.685 | 0.558 | 0.375 |

Relative economic value (envelope over thresholds) needs the event frequency, which **is not known**; it is
shown for assumed frequencies of 5-30 %. At an assumed 10 % and a cost/loss ratio of 0.1: V = 0.191 (C),
0.301 (D1), 0.309 (G), 0.340 (DL), 0.395 (L1) (`economic_value.csv`).

![Economic value at assumed frequencies](img/phase5_value.png)

Brier score **inside the PIREP sample only** (60.6 % MOD+): C 0.225, DL 0.200, L1 0.189. These are not
atmospheric probabilities.

### 6.6 Two cases

![Two MOD+ reports: the one L1 ranked highest and the one it ranked lowest](img/phase5_cases.png)

Member wind-speed profiles at the report's cell; the dashed line is the report's level. Left: the MOD+ report
with the highest L1 probability (2025-08-08 06 UTC, 48.1 N 120.6 W, FL320, A321; L1 0.994, C 0.980; control
TI1 21.7 x 10^-7 s^-2, in the top 2 % of the test reports). Right: the MOD+ report with the lowest (2026-07-25
23:39 UTC, 26.8 N 82.0 W over Florida, FL250, C68A; L1 0.052, C 0.257): ensemble-mean wind 6.8 m/s and
control TI1 0.31 x 10^-7 s^-2 (bottom 3 %). A summer report over Florida in near-calm upper air is most likely
convective; no shear/deformation index can flag it, which is the mixing of section 3 in one example.

### 6.7 Sensitivities and the Spanish product

| sensitivity (test) | C | D1 | E0 | L1 (frozen) | reports (MOD+) |
|---|---|---|---|---|---|
| +-30 min | 0.642 | 0.699 | 0.725 | 0.766 | 7 189 (4 340) |
| **+-1 h (primary)** | **0.637** | **0.700** | **0.726** | **0.766** | 14 148 (8 572) |
| +-2 h | 0.642 | 0.701 | 0.728 | 0.769 | 27 955 (17 093) |

- One case per aircraft type, report hour and cell (the plan's "one case per aircraft and hour"; IEM gives
  no tail number): 13 976 reports, L1 0.765, DL 0.732, D1 0.699, C 0.637.
- TI1 of the control taken one stored layer higher: 0.642 (against 0.700): the vertical placement matters.
  Maximum over the 3 x 3 cells: control TI1 0.717, ensemble-mean TI1 0.727 (nearest cell 0.734).

**Spanish routes** (LEMD-LEBL, LEMD-LEMG, LEMD-GCLP great circles, not ATS routes; FL240/300/340/390/450,
lead 36 h): the product is the fraction of members with G >= 0.07 (an EDR equivalent; the member threshold
was chosen on 2023-2024 US data for PODn >= 0.8 at "fraction >= 0.5"). On the US test that rule gives
**PODy 0.379, PODn 0.862** (validation: 0.456 / 0.819). *Skill measured over the US against PIREPs; not
verified over Spain.* Domain check (not skill, `domain_check.csv`): 87-97 % of the Iberian route cases at
FL240-FL390 have all ensemble predictors (member mean and s.d. of ln G, mean wind speed) inside the 1-99 %
range of the US development rows; at FL450 only 73-75 %, and FL450 (147.5 hPa) also lies just outside the
verified 400-150 hPa band, so **FL450 over Spain is the least supported level**. The illustrated run
(2026-02-05 + 36 h) was chosen from the forecast alone, as the run of the last year with the largest mean
member fraction on the routes.

## 7. Leakage and validity checks

- **What the holdout reads, precisely (run 2).** Positions are built from position columns only (time,
  place, level, duplicate flag, aircraft type) of every monthly PIREP file; no intensity, type or raw text
  is read for them (`awr.turbulence.scope_positions`). Without `--final`, label columns are read only from
  the development files (2023-01..2024-12, files cut by report time) and cached as `labels_dev.parquet`;
  the test files' label columns are opened only inside `--final` (`load_labels`, test
  `test_development_never_reads_test_months_or_label_columns`). Cases whose init or valid time is on or
  after 2025-01-01 are dropped from the feature table before any fit (assertion). Run 1 did not meet this:
  see section 12.
- **Freeze, then open.** `--final` first runs a gate, before logging, feature building or any label read:
  it refuses without the frozen file carrying `frozen_at` and `code_sha`, when the hashes of
  `awr/turbulence.py` and the script differ from the frozen ones, and when `test_opened.json` already lists
  an opening; `--rerun-final` (the second opening, once) also needs `dev_rerun_check.json` showing that no
  choice consumed by the test changed. The opening is logged before anything else happens (test
  `test_cli_final_refuses_before_logging_features_or_labels`, through the command line).
- **Split by all three times** (`awr.turbulence.assign_split`, test
  `test_split_uses_init_valid_and_report_time_with_embargo`): a case belongs to a period only when its
  init, valid time and report time are all in it; 2023 runs verifying in 2024 are embargoed from both the
  2023 fit and the 2024 scores.
- **Climatology C** uses only reports made before the run was available, init + 6 h (the GEFS latency of
  `awr.pipeline.LATENCY_H`; tests `test_walk_forward_climatology_uses_only_the_past`,
  `test_climatology_history_cut_at_gefs_availability`). Run 1 cut at the nominal init (section 12). For a
  test run this includes earlier test-period reports: ordinary walk-forward. The IEM archive gives report
  times, not arrival times, so the cut assumes a report is available as soon as it is made.
- **Refit before the test** on train and validation cases only: cases embargoed at a boundary are purged
  (`refit_rows`, test `test_refit_purges_embargoed_cases`); run 1 kept the 2023 runs verifying in 2024.
- **Colocation from positions only** (test `test_colocate_init_from_positions_only`); labels joined by
  report id afterwards. Same rows for every system of a table.
- **Derivative operators and indices.** The shared kinematics were checked against analytic fields (solid
  rotation: zero deformation and divergence; pure deformation: known value) and against MetPy 1.7.1 on
  2026-12-01 (`tests/test_physics.py`, `test_against_metpy`; MetPy is not installed now, so that test is
  skipped in this environment). The phase-5 indices are checked against hand values (shear, TI1, TI2,
  bulk Ri, Brown, Dutton, ln-p interpolation, EDR mapping moments) in `tests/test_turbulence.py`.
- **Canaries** on development data (`results/phase5/validation/canaries.csv`, run 2; validation L1 0.768,
  C 0.665): training labels shuffled globally, 20 draws: mean 0.516 (range 0.358-0.645; a fit on
  random labels points in a random direction, so single draws scatter around 0.5); shuffled within
  band x region x season: 0.683
  (falls to near C); within the full C stratum: 0.731 (falls part of the way: one year of strata keeps much
  of the situation-to-situation information); forecast features permuted among the reports of the same
  valid time: 0.639 (below C: the place matters); control TI1 one stored layer higher: 0.641 against 0.687;
  features of the run's other lead (24 <-> 48 h, same cell, only 220 cases): 0.678 against 0.698 (a weak
  fall). The 10 deg shift is impossible (only cells near reports were extracted).
- **Intensity parser, hand check** (plan section 8). First sample (`results/phase5/parse_check.csv`, kept
  as it was; **it drew from all months, so 100 of its 200 reports are test-period reports whose raw
  turbulence text was read by hand before the freeze**, see section 12): 200 in-scope reports
  with a filled `TURBULENCE` field, drawn with a fixed seed (`awr.turbulence.parse_check_sample`, seed
  20261201), raw text read by hand against the parsed intensity and type. Intensity: **200/200 (100 %)**;
  event class (MOD+ / NEG-SMOOTH / outside): 200/200; type 199/200 (one `CAR`, read as a typo of `CAT`, is
  untyped by the parser). Three reports are ambiguous because they name different intensities at different
  levels (e.g. `MOD-SEV 290 LGT 270`): the highest-intensity rule picks the strongest, the right label
  depends on the report's level. Eleven of the 200 are `LGT-MOD`, counted as MOD by the documented rule.
  Second sample, drawn after the G3 review from development months only (`parse_check_dev.csv`, same seed,
  `parse_check_sample(dev_only=True)`): intensity 200/200, event class 200/200, type 200/200; five reports
  are level-ambiguous in the same way, two carry typos (`OCL`, `COSN`) that do not change the intensity, and
  20 are `LGT-MOD` (plus three `LGT MOD` / `LGT TO MOD`), all counted as MOD by the rule.
- **Figures** are laid out with explicit axes positions (no `tight_layout`) and checked in code for clipped
  or overlapping text, tick labels, legends and axes, for legends covering plotted points and for ink
  touching the canvas border (`awr.turbulence.layout_problems`; result per figure in
  `results/phase5/figure_checks.json`). The G3 review found two problems the run-1 check missed (a clipped
  axis title in the single-index figure and the strata legend over the Central-N interval); legends now sit
  outside the panels and the check covers legend-over-data. Scores are shown with 3 decimals.

## 8. Limitations (read these first if you use the numbers)

- **Verified over the US only.** Every skill number comes from CONUS PIREPs. Nothing is claimed for Spain;
  the route product inherits the method, not the score. The domain check only says whether Iberian
  predictor values fall inside the range seen in US development data; it is not skill.
- **The primary event is not pure CAT.** MOD+ reports at FL240-FL450 include convective and mountain-wave
  turbulence; the reports almost never say so (in 2023-2024, 0.04 % of in-scope MOD+ reports name TS/CB),
  so TURB_NOCONV removes mostly CHOP-typed and summer reports, not convection as such.
- **PIREPs are a biased truth.** Subjective, aircraft-dependent (95 % of the test reports are jets), follow traffic,
  and MOD+ outnumbers NEG/SMOOTH (64 % MOD+ among labelled 2023-2024 reports, 60.6 % of the test cases).
  `LGT-MOD` is counted as MOD by
  the parser's documented rule (11 of the 200 hand-checked reports): a convention that inflates MOD+.
- **No base rate, no EDR.** Probabilities of L1-L4 are calibrated to the PIREP sample, not to the
  atmosphere; G is an "EDR equivalent" built with constants read in a secondary source and never compared
  with in situ EDR. Do not read G as an EDR forecast or its numbers against ICAO EDR thresholds.
- **Resolution.** 0.5 deg (~55 km) and 50-100 hPa layers: gradients and shears are those of the model grid,
  far coarser than the eddies that shake an aircraft.
- **Small number of runs.** One 00 UTC run every 13 days; the test has about 53 runs. Strata with fewer
  than 30 runs (seasons) are "n/r" by the protocol however their intervals look.
- **Not an aeronautical meteorological service**; not for flight planning or operational use.

## 9. How to run

```bash
~/.venvs/awr/bin/python scripts/phase5_turbulence.py            # features (cached) + validation; freezes
~/.venvs/awr/bin/python scripts/phase5_turbulence.py --final    # the closed test (refuses a second opening)
~/.venvs/awr/bin/python scripts/phase5_turbulence.py --final --rerun-final  # second opening (section 12):
#   only with frozen_choices_recheck.json, dev_rerun_check.json and a matching rerun_decision.json
~/.venvs/awr/bin/python scripts/phase5_turbulence.py --figures  # redraw figures from saved test predictions
OMP_NUM_THREADS=1 ~/.venvs/awr/bin/python -m pytest tests/test_turbulence.py
```

Inputs: `upper/icing_cat/cat_points/*.parquet` (GEFS extraction, schema v2) and `pirep/*.parquet` under
`$AWR_DATA_DIR`. On the project Mac under heavy load (load average near 40): 53 min to build the feature
cache, 20 min validation, 33 min test; peak memory 0.93 GB; one thread.

## 10. Where every number comes from

`results/phase5/`: `summary.json` (primary and verdict), `metrics.csv` (AUC of every level, single index
and secondary event), `paired_differences.csv` (differences, p-values, BH), `by_index.csv`,
`by_stratum.csv`, `mean_of_strata.csv`, `pody_at_podn.csv`, `economic_value.csv`, `brier_in_sample.csv`,
`reliability_in_sample.csv`, `roc.csv`, `sensitivities.csv`, `seed_spread.csv`, `domain_check.csv`,
`counts.csv` (in-scope reports by split, year, band, region, hour, aircraft class, class, type and TS/CB
mention), `experiments.csv` (every development variant), `frozen_choices.json` (run 1),
`frozen_choices_recheck.json` (run 2), `dev_rerun_check.json`, `rerun_decision.json`, `test_opened.json`
(both openings), `figure_checks.json`, `parse_check.csv` (first sample, all months), `parse_check_dev.csv`
(development months only), `readme_tables.md`, `input_manifest.json`, `run_final.json`; `validation/`
(2024 numbers of run 2, canaries, route threshold table, development counts); `run1_original/` (every
output of run 1, unchanged).

## 11. Deviations from the plan (decided before the first opening, except the G3 fixes of section 12)

- **Names.** The script is `scripts/phase5_turbulence.py` (the plan said `phase5_cat.py`). No
  `docs/phase5_protocol.md` and no git tag: the frozen protocol is `frozen_choices.json` (verdict rule,
  splits, refit policy, timestamp, code hashes); git is not touched in this build.
- **Gates.** G1 (AI reviewer and Francisco) and G2 have not happened. The G3 review (AI reviewer) found protocol
  problems after run 1; the test was opened a second time after the fixes (section 12). The 0.02 margin is
  still pending Francisco's validation.
- **T0 / T2 partial.** No MADIS request. Readings with source: Brown, Dutton and the Ellrod restatement in
  Sharman et al. (2006, appendix); the lognormal constants in a secondary source (Kim et al. 2020); Ellrod
  and Knapp (1992), Sharman and Pearson (2017), Sharman et al. (2014) and ICAO Annex 3 were not read.
- **EDR scale.** The lognormal fit uses the 2023 report cells (all members pooled), not the whole-domain
  climatology of GTG; G's MOD threshold (0.07) was chosen on 2023 for ranking, not from ICAO/Sharman EDR
  thresholds. G is an EDR equivalent only by construction.
- **1/Ri** with Ri floored at 0.01 (design choice; the plan named the Richardson number).
- **Secondary events** are scored with the TURB_MOG models (no refit; their C is their own).
- **One case per aircraft and hour** (plan 7e) is a sensitivity, not the primary filter (IEM has no tail
  number; type, hour and cell are used).
- **Added before the freeze:** L1m (member mean only) as an attribution ablation of L1 - DL, and a 20-draw
  version of the shuffled-label canary (one draw of the first validation run gave 0.646, see section 7).
  After the first validation run the layout check was also told to ignore off-view tick labels. Both runs used
  identical data and choices for every pre-registered level (these are the two validation runs before the first freeze).
- **L4 validation** is a two-fold split of 2024 runs, not a clean nested validation (as in phase 4).
- **Route product** at lead 36 h only; FL450 lies outside the verified pressure band.
- **Not done here:** README row, CHANGELOG, `awr.live` route section (outside this build's scope); IFS.

## References

- Sharman, R., C. Tebaldi, G. Wiener and J. Wolff (2006): An integrated approach to mid- and upper-level
  turbulence forecasting. *Wea. Forecasting* 21, 268-287, appendix A (Brown Eqs. A13-A14; Ellrod
  Eqs. A15-A17; Dutton Eqs. A26-A27) (read 2026-12-01).
- Kim, J.-H., R. Sharman et al. (2020): *Atmos. Meas. Tech.* 13, 1373-1385, sect. 3.1, Eqs. 4-6 (lognormal
  remapping of Sharman and Pearson 2017 with C1 = -2.953, C2 = 0.602 for 20-45 kft; read 2026-12-01);
  Kim et al. (2022), *AMT* 15, 2277, Eq. 11 (same constants).
- Overeem, A. (2002): Verification of clear-air turbulence forecasts. KNMI TR-244, Eqs. 4.34-4.35 (units of
  the Dutton index; read 2026-12-01).
- Richardson, D. S. (2000): Skill and relative economic value of the ECMWF ensemble prediction system.
  *Q. J. R. Meteorol. Soc.* 126, 649-667.
- Not read (cited in the plan): Ellrod and Knapp (1992), *Wea. Forecasting* 7; Sharman and Pearson (2017),
  *J. Appl. Meteor. Climatol.* 56; Sharman et al. (2014); Brown (1973) and Dutton (1980), *Meteorol. Mag.*;
  ICAO Annex 3; Gill and Buchanan (2014); Storer et al. (2019); Kim et al. (2018).
- Data: NOAA GEFS v12 on AWS; IEM PIREP archive (<https://mesonet.agron.iastate.edu/request/gis/pireps.php>).

## 12. G3 protocol review: prior access, fixes, rerun and second opening (2026-12-01)

The test was opened twice, both times logged in `test_opened.json`: **run 1** at 12:15 UTC (choices frozen
at 12:12 UTC, `frozen_choices.json`; outputs archived unchanged in `results/phase5/run1_original/`) and
**run 2** at 14:50 UTC (choices re-frozen at 14:45 UTC, `frozen_choices_recheck.json`, bound to the code
hashes and to the hash of `dev_rerun_check.json` through `rerun_decision.json`). Every number in sections
1-7 is from run 2. The G3 review (AI reviewer) reproduced run 1 and found protocol problems, not numerical ones.

**Prior access in run 1, disclosed.** (a) The feature build and the label cache read the label columns of
every month, test months included, and the development stage loaded that cache whole and dropped test-period
labels afterwards in memory (nothing from them was fitted or scored, but they were read). (b) The positions
used for the features were selected with the TURBULENCE field filled, a label column. (c) The first
parse-check sample (`parse_check.csv`) drew from all months: 100 of its 200 reports are test-period reports
whose raw turbulence text was read by hand before the freeze. It is kept unchanged; a second sample from
development months only is in `parse_check_dev.csv` (200/200 agreement). Run 2 cannot undo this access: the
same people, code and test period were involved, so run 2 is a corrected run, not a fresh holdout.

**What changed in the code, and why.**

- *Sealing* (prior access a, b): positions from position columns only; labels read per month, development
  months only without `--final`; the test gate runs before logging, feature building or any label read
  (tested through the command line). The rebuilt features are identical to run 1's for every run-1 report
  (maximum absolute difference 0.0; 2 070 extra rows are icing-only reports, dropped when labels are
  joined), and the route features are identical.
- *Embargo purge*: run 1 refit the final models on train + validation + the embargoed boundary cases of
  2023 (`embargo_train`); run 2 refits on train + validation only, so no case straddling a period boundary
  is used.
- *Climatology cut*: C's walk-forward history now ends at the GEFS availability time (init + 6 h, the
  phase-4 convention of `awr/pipeline.py`) instead of the nominal init, so C, like the forecast, only uses
  reports that a user would have had when the run arrived.

**Development rerun** (`dev_rerun_check.json`). The climatology change moves the 2024 validation scores in
the fourth decimal (C 0.6645 -> 0.6649, DL 0.7326 -> 0.7318, L1 0.7693 -> 0.7685), and three choices that
the test consumes changed: the DL penalty (1e-4 -> 1e-3), where the validation log losses are 0.568811 and
0.568809, **a tie decided in the sixth decimal**, not evidence for either value; the boosting trees of L2
(183 -> 225); the network epochs of L3 (12 -> 14). **L1's own hyperparameters (penalty 1e-3) did not
change, nor did the delivered level (L1)**, the L1m penalty, the EDR mapping, the thresholds, the G weights,
the L4 rule or the route threshold. As in phase 4, the decision was that the corrected development wins:
run 2 uses the re-frozen choices (`rerun_decision.json`).

**Run 1 and run 2 side by side** (TURB_MOG, 14 148 test reports, 53 runs; 95 % block-bootstrap intervals):

| | run 1 | run 2 |
|---|---|---|
| L1 (delivered) | 0.766 [0.747, 0.783] | 0.766 [0.747, 0.782] |
| C | 0.636 [0.612, 0.660] | 0.637 [0.613, 0.661] |
| DL | 0.732 [0.711, 0.752] | 0.732 [0.711, 0.752] |
| L1 - C (primary) | +0.129 [+0.113, +0.145] | +0.129 [+0.112, +0.145] |
| L1 - DL | +0.033 [+0.024, +0.043] | +0.033 [+0.023, +0.042] |
| L1 - D1 | +0.066 [+0.054, +0.078] | +0.066 [+0.054, +0.078] |
| L2 - L1 | +0.000 [-0.003, +0.004] | +0.000 [-0.003, +0.004] |
| L3 - L1 | -0.002 [-0.007, +0.003] | -0.001 [-0.006, +0.003] |
| L4 - L1 | +0.002 [-0.000, +0.005], BH not rejected | +0.002 [+0.000, +0.005], BH rejected |
| verdict / delivered | success / L1 | success / L1 |

The two runs agree to the third decimal on every headline number; the differences are far inside the
intervals and say nothing about which run is "better". The only change of a decision is L4 - L1 crossing
the Benjamini-Hochberg line (bootstrap p 0.083 -> 0.039) for a difference of +0.002 in both runs: a
borderline flip of a negligible gain, not a reason to prefer L4 (the delivered level was fixed on
validation and stays L1).

**Hardening after run 2 (code only; nothing rerun, the test not reopened).** The second AI review pass asked
for three guards, added to `scripts/phase5_turbulence.py` after run 2 and tested in
`tests/test_turbulence.py`: (1) the approval is bound to the exact re-frozen record: `dev_rerun_check.json`
and `rerun_decision.json` must carry the hash of the canonical JSON of `frozen_choices_recheck.json`
(`choices_sha`), the gate verifies it, and the test stage refuses choices changed in memory after the gate;
(2) `--rerun-final` without `--final` is rejected before any setup instead of falling through to the
development stage; (3) a feature rebuild without `--final` hashes only the development-month PIREP files
for `input_manifest.json` (hashing reads whole files, label columns included); all months are hashed only
behind the gate. None of the three touches a computed path of run 2. The script hash therefore differs
from the one logged for run 2 in `test_opened.json` (`8bef070e9ec80492`, now `1ec900b829857875`), and the
run-2 `rerun_decision.json` predates the `choices_sha` field, so under the hardened gate no further opening
is possible (it is also the second and last one). The re-frozen record is unchanged since 14:45 UTC; its
`choices_sha` is `00b0d877343b0e78`.

# Hazard 4: in-flight icing by flight level (GEFS ensemble, verified against US pilot reports)

Phase 4 of the project ([README](../README.md) · code [`awr/icing.py`](../awr/icing.py),
[`scripts/phase4_icing.py`](../scripts/phase4_icing.py) · tables [`results/phase4/`](../results/phase4/)).
Every number on this page is read from `results/phase4/`. The closed test was opened **twice** on
2026-12-01: first with the choices frozen in [`frozen_choices.json`](../results/phase4/frozen_choices.json),
then once more, after the independent review found a train/validation boundary leak, with the corrected
choices of [`frozen_choices_recheck.json`](../results/phase4/frozen_choices_recheck.json) (section 11; the
primary numbers are bit-identical in both runs, the first run is archived in `results/phase4/run1_original/`). **Skill is measured over
the contiguous US against PIREPs; nothing is verified over Spain.**

> **European addendum (`v0.4.1`): a proxy check, not an icing verification.** The frozen L1 and L2 of this
> page were applied unchanged to IAGOS airliner ascents and descents in a France/Germany box and Iberia
> (2023-02..2024-12; airports of the sample in `results/phase4/iagos/summary.json`: BCN, CDG, FRA, GVA, LHR,
> LIS, MAD, PMI, dominated by Frankfurt), with a humidity truth: air saturated over liquid water at -20..0 degC
> (the "supercooled-saturation proxy"). It measures neither cloud nor ice accretion and is partly circular
> with a forecast built from GEFS humidity. Method and frozen protocol: [`phase4_iagos_protocol.md`](phase4_iagos_protocol.md). Result
> ([`icing_europe.md`](icing_europe.md)): advantage demonstrated over the IAGOS climatology, but **worse than the
> raw GEFS index P and the raw GEFS humidity H**.
> The product sentence does not change: *skill measured over the US against PIREPs; not verified over Spain.*

## 1. Primary result (declared in the plan before any test number)

> **AUC of ICE_MOG (moderate or severe icing reported) against explicit NEG reports, 850-400 hPa, CONUS,
> leads 24-48 h of the 00 UTC GEFS run, test runs 2025-01-11..2026-11-18 (53 runs, 3 979 reports: 819 MOD+,
> 3 160 NEG).** 95 % intervals from a block bootstrap over forecast runs (2 000 resamples).
>
> - **L1** (ridge logistic on the 31-member ensemble): AUC **0.807 [0.782, 0.834]**.
> - Against the walk-forward PIREP climatology **C** (0.720 [0.687, 0.756]): **+0.087 [+0.064, +0.111]**.
> - Against **DL**, the same logistic with the control member only (0.796 [0.768, 0.827]):
>   **+0.011 [+0.004, +0.017]**.
> - Verdict by the pre-registered rule (both intervals above 0 **and** at least +0.02 over the best
>   reference): **partial success**. L1 beats both references, but the ensemble adds only 0.011 of AUC over
>   the control member, below the 0.02 margin fixed in the plan. The 0.02 margin is a design choice of the
>   plan, still pending Francisco's validation at G1.
> - Delivered level (secondary, chosen on validation only): **L2**, gradient boosting, AUC 0.821
>   [0.794, 0.847]. It changed from L4 after the boundary fix of section 11; the primary numbers above are
>   bit-identical in both test runs.

![Headline: ROC curves with 95 % bands on the US test and the Spanish route section](img/phase4_headline.png)

*Left: PODy against 1 - PODn on the test reports, with pointwise 95 % block-bootstrap bands. Right: the
route product over Spain for one illustrative run (fraction of GEFS members whose FIP-like potential is
at least 0.3, chosen on development data for PODn about 0.8 at "fraction >= 0.5"); its PODy / PODn are
measured on US test PIREPs, not over Spain.*

## 2. Problem

A dispatcher planning tomorrow's flight asks: at which cruise or holding level is the route free of
in-flight icing? Today's tools (SIGWX charts, SIGMETs, the WAFS icing fields) are categorical and
deterministic. What is missing is a **probability by flight level one to two days ahead**, with its
uncertainty. This phase builds that from the 31-member NOAA GEFS ensemble and scores it, honestly, where
it can be scored: over the contiguous US, against pilot reports.

What it is not: not an aeronautical meteorological service; no severity by aircraft type; no supercooled
large drops (SLD); no ground icing; **no skill claim over Spain** (there is no public European PIREP
archive; the Spanish route product is shown with the fixed sentence "skill measured over the US against
PIREPs; not verified over Spain").

## 3. Events and truth

Truth: pilot reports (PIREPs) of the Iowa Environmental Mesonet archive, `ICING` field parsed by
`awr.sources.pirep` (reliable from 2023-01). Scope: CONUS box 24-50 N, 125-66 W; ISA pressure of the
reported flight level 850-400 hPa (about FL050-FL240); within +-1 h of a GEFS valid time; duplicates and
reports without position or level removed.

| event | yes | no | outside |
|---|---|---|---|
| **ICE_MOG (primary)** | highest intensity MOD, SEV (or EXTRM) | explicit `NEG` | TRACE, LGT, unparsed |
| ICE_ANY (secondary) | TRACE or more | explicit `NEG` | unparsed |

**Why AUC and not Brier.** The share of yes among reports is set by who chooses to report (pilots report
icing far more often than its absence, and NEG is only 44 % of filled icing fields in the audit), not by
the atmosphere. There is **no base rate**: nobody knows how many flights crossed the same air without
reporting. The ROC curve (PODy against 1 - PODn) does not depend on the yes/no mix; Brier score and
reliability do, so they are given only labelled "inside the PIREP sample".

**What a NEG is.** A pilot explicitly reporting "no icing" at that position and level. Reports without an
icing remark are never read as "no icing".

## 4. Data

- **Forecasts.** GEFS v12, 0.5 deg, 31 members, 00 UTC runs every 13 days from 2023-01-01 to 2026-11-18
  (110 runs; the weekday rotates), leads 24, 30, 36, 42 and 48 h. Per member: `TMP`, `RH`, `SPFH` at
  850-300 hPa and the native NCEP icing fields `ICIP` (0-1 potential) and `ICSEV` (code) at 800-300 hPa,
  extracted by streaming only at the grid cells within one cell of a PIREP (+-2 h) and along three Spanish
  great-circle routes ([`upper_air_schema.md`](upper_air_schema.md), job `icing_cat`). No grid is stored.
- **Colocation.** Report -> nearest 0.5 deg cell; member profiles interpolated linearly in ln p to the
  report's ISA pressure (`awr.physics.thermo.interp_log_pressure`); no extrapolation. The colocation code
  receives positions only; intensities are joined afterwards by report id (tested).
- **Humidity phase.** GEFS `RH` is over water above 0 degC, over ice below -20 degC and a blend in between
  (measured, [`upper_air_schema.md`](upper_air_schema.md)). The algorithms below assume RH over liquid
  water, so RHw is recomputed from `SPFH`, T and p (Murphy and Koop 2005).
- **Splits** (by run): train 2023, validation 2024 (all choices), **closed test 2025-01-01..2026-11-30**,
  opened with `--final` after the choices were written to `results/phase4/frozen_choices.json`, and a
  second time with `--rerun-final` after the boundary fix, with the re-frozen choices
  (`frozen_choices_recheck.json`); why and what changed: section 11. Each split boundary has an embargo.

## 5. Method: the ladder

All levels are scored on **the same reports** (rows where every input exists).

| level | what it is | inputs |
|---|---|---|
| **C** | walk-forward climatology of the PIREPs: frequency of yes among reports **before the run** in the same pressure band x region x calendar month x synoptic hour, shrunk towards coarser strata (10 pseudo-reports) | past labels only |
| D | Schultz-Politovich T/RH window on the **control** member: 0, class 1 (-20 < T < 0 degC, RHw > 50 %) or class 2 (-15 < T < -2 degC, RHw > 65 %) | control |
| N | native GEFS `ICIP` (NCEP FIP-type algorithm): control and ensemble mean; only where it exists (p <= 800 hPa) | control / members |
| E0 | fraction of members in class 1 plus fraction in class 2 (the raw ensemble version of D) | members |
| DL | ridge logistic on the control: FIP-like potential, D, control `ICIP` (+ missing flag), logit C, pressure, lead | control + C |
| **L1** | ridge logistic on the ensemble: mean and s.d. of the FIP-like potential, E0 fractions, mean `ICIP` (+ missing flag), logit C, pressure, lead | members + C |
| L2 | gradient boosting (sklearn `HistGradientBoosting`; LightGBM did not import: libomp missing), same rows and columns as L1, depth and leaf size chosen on validation, trees by early stopping on validation | as L1 |
| L3 | binary classifier network: `awr.postprocess.drn.Net` (MLP, learned embedding, here of the CONUS region), only its first event head trained with cross-entropy; 5 seeds averaged; width and epochs from validation | as L1 + region |
| L4 | combination of L1, L2, L3: weights fitted on one half of the 2024 runs and checked on the other (both ways), kept only if they beat the simple mean on both halves; otherwise the simple mean. The base models in this cross-check were already tuned (settings, early stopping) on all of 2024, so it is not a clean nested validation: it only decides between weights and the simple mean | L1, L2, L3 |

- **FIP-like potential.** Tmap(T) x RHmap(RHw), with the membership functions of the Forecast Icing
  Potential digitised from the vector figures of McDonough et al. (2004, Figs. 2 and 4): Tmap 0 at -25 degC,
  linear to 1 at -8 degC, 1 down to -4 degC, then 0.87 / 0.71 / 0.5 / 0 at -3 / -2 / -1 / 0 degC; RHmap 0
  at 30 %, 0.1 at 60 %, rising to 1 at 95 % (the text of the paper states these three anchor points).
  The real FIP adds cloud-top temperature, vertical velocity and model liquid water; this one uses only T
  and RH at the report level.
- **Schultz-Politovich thresholds: secondary source.** The primary paper (Schultz and Politovich 1992,
  *Wea. Forecasting* 7, 491-500) could not be read on 2026-12-01 (publisher PDF refused); the thresholds
  are those quoted by Rodrigues (2022, MSc thesis, IST Lisbon, sect. 2.1). Labelled
  **not verified against the primary** in code (`SP92_VERIFIED_AGAINST_PRIMARY = False`) and here.
- **Fitting.** Train 2023, validate 2024: penalties (log loss), boosting depth / leaf size / trees, network
  width / epochs, L4 rule and the delivered level were all chosen on 2024 (`results/phase4/experiments.csv`).
  The frozen settings were then refit on 2023-2024 and applied unchanged to the test. No class weights, no
  resampling. The delivered level is the simplest of L1-L4 unless a later one is at least 0.005 higher in
  validation AUC (design choice).
- **Verification.** AUC with a block bootstrap that resamples whole forecast runs (2 000 resamples),
  paired differences on identical resamples; "n/r" when a subset has fewer than 20 valid times with an
  event or fewer than 30 runs; Benjamini-Hochberg (q = 0.05) over the secondary differences.

## 6. Results (test 2025-01..2026-11)

### 6.1 The ladder

| level | AUC | 95 % CI | rows |
|---|---|---|---|
| C walk-forward PIREP climatology | 0.720 | [0.687, 0.756] | all 3 979 |
| D Schultz-Politovich, control | 0.705 | [0.679, 0.731] | all |
| E0 member fractions of D | 0.733 | [0.708, 0.756] | all |
| DL logistic, control | 0.796 | [0.768, 0.827] | all |
| **L1 logistic, ensemble** | **0.807** | **[0.782, 0.834]** | all |
| **L2 gradient boosting (delivered)** | 0.821 | [0.794, 0.847] | all |
| L3 network (5 seeds) | 0.816 | [0.788, 0.842] | all |
| L4 mean of L1-L3 | 0.820 | [0.793, 0.845] | all |
| N GEFS `ICIP`, control | 0.739 | [0.711, 0.764] | p <= 800 hPa: 3 442 (732 MOD+) |
| N GEFS `ICIP`, ensemble mean | 0.764 | [0.738, 0.788] | p <= 800 hPa |
| L1 on the same rows | 0.804 | [0.778, 0.829] | p <= 800 hPa |

![Ladder of AUC with 95 % intervals](img/phase4_ladder.png)

Secondary differences (declared in the plan; Benjamini-Hochberg at q = 0.05 over all secondary differences
with enough data, strata included):

| difference | dAUC | 95 % CI | BH |
|---|---|---|---|
| E0 - D (pure effect of the ensemble on the raw index) | +0.028 | [+0.019, +0.037] | reject |
| L1 - N (does L1 add to NCEP's `ICIP`? p <= 800 hPa) | +0.039 | [+0.020, +0.061] | reject |
| N mean - N control | +0.026 | [+0.015, +0.038] | reject |
| L2 - L1 (boosting) | +0.015 | [+0.004, +0.024] | reject |
| L3 - L1 (network) | +0.009 | [-0.000, +0.018] | - |
| L4 - L1 (combination) | +0.013 | [+0.006, +0.020] | reject |
| ICE_ANY: L1 - C | +0.082 | [+0.065, +0.100] | reject |
| ICE_ANY: L1 - DL | +0.013 | [+0.009, +0.018] | reject |

Reading:

- **Most of the skill is already in the control member, not in the ensemble.** The control-member
  logistic DL takes the AUC from 0.720 (climatology) to 0.796. DL is not "T and RH alone": it also uses the
  control's `ICIP`, the climatology C, pressure and lead, exactly the covariates L1 has, so the +0.011 of
  L1 - DL is the ensemble's increment over all of that. The cleanest T/RH-only comparison is the raw index:
  E0 - D = +0.028. Both increments are real (intervals above 0) but small.
- **Against the native NCEP icing field the result is mixed**: pooled over the reports where `ICIP` exists,
  L1 is +0.039 above the ensemble-mean `ICIP`, but inside each region the advantage disappears. A post hoc
  audit (2026-12-28, not part of the protocol; `scripts/audit_icing_within_region.py`,
  `results/audit_2026_12/icing_within_region.csv`, recomputed from the case-level test predictions) gives a
  pair-weighted within-region difference of -0.004 [-0.021, +0.014]: part of the pooled gain is telling
  regions apart, which `ICIP` does not do. Only the West shows a clear gain (+0.082 [+0.037, +0.131]).
  `ICIP` is a diagnostic product, not tuned on PIREPs; L1 is.
- **Non-linear learners add a little** (L2 +0.015, L4 +0.013 over L1, both with intervals above 0; L3
  +0.009, interval touching 0). The delivered level, chosen on 2024 only (after the boundary fix of
  section 11), is L2 (test AUC 0.821; L4 0.820). No paired L2 - L4 difference was computed, so no claim
  is made about which of the two is better; both beat L1 by small margins whose intervals exclude 0. The five network seeds span AUC 0.810-0.816
  (`seed_spread.csv`), about the size of the L3 - L1 gain.
- Validation (2024, 28 runs, corrected split) gave the same ordering: L1 - C +0.070 [+0.042, +0.096],
  L1 - DL +0.014 [+0.009, +0.019] (`results/phase4/validation/`).

### 6.2 Where and for whom it works

![AUC by stratum for C, DL and L1](img/phase4_by_stratum.png)

| stratum | C | DL | L1 | MOD+ / reports | note |
|---|---|---|---|---|---|
| East-N | 0.632 | 0.731 | 0.745 | 317 / 1 460 | |
| East-S | 0.512 | 0.756 | 0.769 | 80 / 572 | |
| Central-N | 0.713 | 0.764 | 0.786 | 92 / 895 | |
| Central-S | 0.730 | 0.741 | 0.739 | 26 / 78 | n/r (29 runs) |
| Mountain | 0.652 | 0.743 | 0.750 | 113 / 691 | |
| **West** | 0.739 | 0.720 | **0.716** | 191 / 283 | L1 - C -0.023 [-0.082, +0.041] |
| 850-700 hPa | 0.733 | 0.819 | 0.828 | 249 / 1 238 | |
| 700-600 hPa | 0.740 | 0.798 | 0.820 | 171 / 718 | |
| 600-500 hPa | 0.700 | 0.771 | 0.778 | 220 / 1 067 | |
| 500-400 hPa | 0.688 | 0.781 | 0.794 | 179 / 956 | |
| jet | 0.710 | 0.767 | 0.773 | 437 / 2 328 | |
| turboprop | 0.729 | 0.823 | 0.838 | 268 / 887 | |
| piston | 0.752 | 0.857 | 0.871 | 58 / 520 | |
| inside -20 < T < 0 degC (control) | 0.668 | 0.740 | 0.753 | 709 / 2 562 | the hard cases |

- **The pooled AUC flatters.** The mean over the five reportable regions (Central-S is n/r and excluded)
  is 0.753 for L1 (0.650 for C, 0.743 for DL, 0.771 for L2), against 0.807 pooled over all reports:
  part of the pooled skill is telling regions and levels apart. Inside the
  -20..0 degC window, where temperature alone cannot decide, L1 drops to 0.753.
- **The West is the exception**: there the forecast does not beat the PIREP climatology (few NEG reports,
  191 MOD+ out of 283, and complex terrain on a 0.5 deg grid).
- By aircraft class the ranking is the same; skill is lowest for jets (not investigated; one possible
  reason is that the same cloud is reported with different intensities by different aircraft). Classes come from a small
  hand table of common ICAO type designators (`awr.icing.AIRCRAFT_CLASS`); unknown types are "other".
- Seasons and years have fewer than 30 runs each and are "n/r" by the protocol (`by_stratum.csv`).
  Before 2025-02 (the IEM position fix) there are only 2 test runs: the before/after sensitivity is n/r.

![Where the verifying reports are](img/phase4_reports_map.png)

### 6.3 Operating points and value

| level | PODy at PODn 0.7 | at 0.8 | at 0.9 |
|---|---|---|---|
| C | 0.61 | 0.49 | 0.33 |
| DL | 0.76 | 0.64 | 0.43 |
| L1 | 0.77 | 0.64 | 0.45 |
| L2 | 0.77 | 0.66 | 0.47 |

Relative economic value (envelope over thresholds) needs the event frequency, which **is not known**: it
is shown for assumed frequencies of 5, 10, 20 and 30 %. At an assumed 10 % and a cost/loss ratio of 0.1,
for example, V = 0.32 (C), 0.47 (DL), 0.48 (L1), 0.49 (L2) (`economic_value.csv`).

![Economic value at assumed frequencies](img/phase4_value.png)

Brier score **inside the PIREP sample only** (20.6 % MOD+): C 0.144, DL 0.131, L1 0.129, L2 0.125. These
are not atmospheric probabilities; volume efficiency (the CIP/FIP verification measure) cannot be computed
because no forecast grid was stored, only cells near reports.

### 6.4 Two cases

![Two MOD+ reports: the one L1 ranked highest and the one it ranked lowest](img/phase4_cases.png)

Member profiles of T (orange) and RH over water (blue) at the report's cell; the dashed line is the
report's level. Left: the MOD+ report with the highest L1 probability (L1 0.94, C 0.91: ensemble mean
-9.5 degC, RHw 90 %, 97 % of members in the Schultz-Politovich window). Right: the MOD+ report with the lowest (L1 0.005): every member puts the
report's level above freezing (ensemble mean +4.0 degC at 9 000 ft, RHw 86 %), so no T/RH index can flag
it; either the profile is wrong at 0.5 deg or the report's level, place or intensity is. In the test, 11 %
of the MOD+ reports have no member inside the Schultz-Politovich window.

### 6.5 Sensitivities and the Spanish product

| sensitivity (test) | L1 (frozen) | ensemble-mean potential | C | reports (MOD+) |
|---|---|---|---|---|
| +-30 min | 0.812 | 0.749 | 0.731 | 2 056 (441) |
| **+-1 h (primary)** | **0.807** | 0.745 | 0.720 | 3 979 (819) |
| +-2 h | 0.800 | 0.743 | 0.719 | 7 783 (1 604) |

Taking the maximum over the 3 x 3 neighbouring cells instead of the nearest cell changes the raw scores by
less than 0.01 (`sensitivities.csv`).

**Spanish routes** (LEMD-LEBL, LEMD-LEMG, LEMD-GCLP great circles, not ATS routes; FL050/100/140/180/240):
the product is the fraction of members with FIP-like potential >= 0.3. The member threshold 0.3 was chosen
on 2023-2024 US data for PODn >= 0.8 at "fraction >= 0.5"; on the US test that rule gives **PODy 0.45,
PODn 0.83**. *Skill measured over the US against PIREPs; not verified over Spain.* Domain check (not
skill): 87-99 % of route cases at FL100-FL240 have all ensemble predictors inside the 1-99 % range of the
US training rows; at FL050 only 71-76 % (Iberian low levels are warmer than the US training reports), so
FL050 over Spain is the least supported level (`domain_check.csv`).

## 7. Leakage and validity checks

- Colocation receives positions only; labels are joined by report id afterwards (test
  `test_colocate_month_interpolates_and_never_needs_labels`, `test_scope_positions_have_no_intensity`).
- C uses only reports whose time is strictly before the run's init (test
  `test_walk_forward_climatology_uses_only_the_past`). For a test run this includes earlier test-period
  reports: that is ordinary walk-forward (they are in the forecast's past), not leakage. The IEM archive
  gives report times, not the times reports reached the archive, so "before init" assumes a report is
  available as soon as it is made.
- All penalties, settings, the combination rule, the delivered level and the route threshold were chosen
  on 2023-2024. Precisely: without `--final` the script still reads the monthly label files from disk, then
  drops in memory every label with a time on or after 2025-01-01 and every case of a test run, before any
  model is fitted or scored (`assemble`, with an assertion).
- Split boundaries carry an embargo (`awr.icing.assign_split`, test `test_split_embargo_at_the_boundaries`):
  a run is never scored in a period other than the one it was fitted in (section 11).
- Same rows for every system of a table; FL <-> pressure checked against the ISA table (test).
- Canaries on development data (`results/phase4/validation/canaries.csv`, corrected split; validation L1
  0.799, C 0.729): training labels shuffled globally -> 0.580 (0.432 with the uncorrected split; one draw
  each, and a fit on random labels points in a random direction partly aligned with C, so values scatter
  around 0.5: no sign of leakage); shuffled within band x region x season -> 0.764 (falls towards C);
  forecast features permuted among the reports of the same valid time -> 0.691 (below C: the place
  matters). Shuffling within the full C stratum
  leaves 0.788: in one year that stratum (band x region x month x hour) holds essentially the reports of
  one or two forecast times, so the shuffle keeps the situation-to-situation information; that canary is
  weak by construction and is reported as such. The 24 h shift canary is n/r (only 36 validation cells
  were extracted at both leads) and the 10 deg shift is impossible (only cells near reports exist).
- **Intensity parser, hand check** (plan section 8; `results/phase4/parse_check.csv`): 200 in-scope reports
  with a filled `ICING` field, drawn with a fixed seed (`awr.icing.parse_check_sample`, seed 20261201),
  raw text read by hand against the parsed class. Agreement 199/200 (99.5 %); for the event classes
  (MOD+ / NEG / outside) 200/200. The one miss is the typo `LOGT RIME`, parsed as UNK instead of LGT (it is
  outside ICE_MOG either way; for ICE_ANY it is dropped instead of counted as yes). One report
  (`MOD CLR 150-120 NEG AT 110`) is ambiguous: the highest-intensity rule gives MOD, but the right label
  depends on the report's level.
- Independent review (G3, AI reviewer): the result reproduces; its findings are fixed in section 11.
## 8. Limitations (read these first if you use the numbers)

- **Verified over the US only.** Every number here comes from CONUS PIREPs. Nothing is claimed for Spain;
  the route product inherits the method, not the score. The domain check (above) only says whether
  Iberian predictor values fall inside the range seen in training; it is not skill.
- **PIREPs are a biased truth.** They are subjective, follow traffic (busy corridors, daytime, airliners
  and turboprops), are biased towards reporting icing rather than its absence, and depend on the aircraft
  (a light piston aircraft reports MOD where an airliner reports LGT). The ROC is insensitive to the
  yes/no mix but not to *where and when* people report; hence the strata, the mean of regional AUCs and
  the map of reports.
- **No base rate.** The frequency of icing along a route is unknown; the probabilities of L1-L4 are
  calibrated to the PIREP sample, not to the atmosphere. Brier scores and reliability are "inside the PIREP
  sample" only; economic value is shown for assumed frequencies.
- **Resolution.** 0.5 deg cells (~55 km) and seven pressure levels against a pilot's point impression;
  no cloud water, vertical velocity or cloud-top temperature in the inputs (the real FIP / CIP use them).
- **Small sample.** One 00 UTC run every 13 days: the test has about 53 runs; strata such as seasons have
  fewer than 30 runs and are "n/r" by the protocol, however their intervals look.
- **Night hours.** 06 and 12 UTC valid times (night over the US) have few reports.
- **Duplicates.** Reports flagged `dup` by the parser are removed, but near-duplicates with different raw
  text survive (seen in the test: the same B350 report twice); they weigh twice in the AUC.
- **Positions.** IEM's position decoder is crude; a navaid error was fixed in 2025-02 (inside the test),
  so the test is split before/after as a sensitivity.
- **Schultz-Politovich thresholds** are from a secondary source (above); the FIP membership functions are
  digitised from a conference preprint, not from operational code.
- **No SLD, no icing type, no severity by aircraft, no IFS** (the IFS complement was not used).
- **Not an aeronautical meteorological service**; not for flight planning or operational use.

## 9. How to run

```bash
~/.venvs/awr/bin/python scripts/phase4_icing.py           # features (cached) + validation; freezes choices
~/.venvs/awr/bin/python scripts/phase4_icing.py --final   # the closed test (refuses a second opening)
~/.venvs/awr/bin/python scripts/phase4_icing.py --final --rerun-final  # used once (section 11); needs
                                                          # frozen_choices_recheck.json; refuses a third
~/.venvs/awr/bin/python scripts/phase4_icing.py --figures # redraw figures from saved test predictions
~/.venvs/awr/bin/python -m pytest tests/test_icing.py
```

Inputs: `upper/icing_cat/icing_points/*.parquet` (GEFS extraction, schema v2) and `pirep/*.parquet` under
`$AWR_DATA_DIR`. About 25 min to build the feature cache, 12 min validation, 18 min test on the project Mac
under load; peak memory 1.1 GB. One OpenMP thread is forced (HistGradientBoosting spin-waits on a loaded
machine).

## 10. Where every number comes from

`results/phase4/`: `summary.json` (primary), `metrics.csv` (AUC), `paired_differences.csv` (differences,
p-values, BH), `by_stratum.csv`, `mean_of_strata.csv`, `pody_at_podn.csv`, `economic_value.csv`,
`brier_in_sample.csv`, `reliability_in_sample.csv`, `roc.csv`, `sensitivities.csv`, `seed_spread.csv`,
`domain_check.csv`, `counts.csv`, `experiments.csv` (every validation variant), `frozen_choices.json`,
`frozen_choices_recheck.json` (the choices used by the second test run), `test_opened.json` (both
openings, with code hashes), `validation/` (2024 numbers and canaries, corrected split), `parse_check.csv`,
`readme_tables.md`, `input_manifest.json`; `run1_original/` keeps the first test run (tables, figures,
original validation summary) untouched.

## 11. Deviation: train/validation boundary (found by the G3 review, fixed 2026-12-01)

- **What leaked.** Runs were split by init date only. The 2023-12-31 run belongs to training, but its
  valid times (24-48 h later) fall in January 2024, the validation year. Within +-1 h that is 173 reports
  with an icing field, of which 68 enter ICE_MOG (15 MOD+, 53 NEG) and 169 enter ICE_ANY: they were fitted
  as "2023" although they verify inside the validation period. Validation only: the test was
  untouched (the latest development report is 2024-12-31 02 UTC; no 2024 run verifies in 2025).
- **Fix.** `awr.icing.assign_split` embargoes them (`embargo_train`: not fitted on 2023, not scored on
  2024; kept in the 2023-2024 refit before the test, which is all before 2025); the same rule embargoes a
  2024 run verifying in 2025 (none exist). The report time is checked as well as the valid time; that
  check is a pure guard (it moves no case: asserted in the script and tested).
- **Effect on the choices** (development rerun only, before any test number was computed for it):
  penalties of L1 and DL, the L4 rule (simple mean) and the route threshold are unchanged; L2 changes
  (min leaf 50 -> 20, 62 -> 66 trees), L3 epochs 15 -> 16, and the **delivered level L4 -> L2**: on the
  corrected validation L2 0.805 vs L1 0.799, a margin of 0.006, just over the 0.005 rule (L4 0.807 is
  not 0.005 above L2). That margin is tiny; the choice follows the rule, not a real difference.
- **Procedure.** The corrected choices were frozen with a timestamp and code hashes
  (`frozen_choices_recheck.json`) and the test was run once more (`--rerun-final`, second entry of
  `test_opened.json`). The first run is archived in `results/phase4/run1_original/`.
- **Both test runs.** C, D, E0, N, DL and L1 predictions are bit-identical (checked report by report), so
  the primary result stands exactly. Secondary levels:

  | level | run 1 (original choices) | run 2 (corrected choices) |
  |---|---|---|
  | L2 | 0.820 [0.794, 0.846] | 0.821 [0.794, 0.847] |
  | L3 | 0.815 [0.787, 0.842] | 0.816 [0.788, 0.842] |
  | L4 | 0.819 [0.792, 0.844] | 0.820 [0.793, 0.845] |
  | delivered | L4 | **L2** |

  No paired difference between L2, L3 and L4 was computed, so none is claimed better than another; in
  both runs L2 and L4 beat L1 by about 0.012-0.015 with intervals that exclude 0 (L3 - L1 touches 0). The delivered level follows the corrected validation, decided on validation alone.
- Other G3 fixes: headline layout (checked in code for clipped or overlapping text), three decimals in the
  case figure, the parser hand check (section 7), tests without disk fixtures and on one thread.

## References

- Schultz, P. and M. K. Politovich (1992): Toward the improvement of aircraft-icing forecasts for the
  continental United States. *Wea. Forecasting* 7, 491-500. **Thresholds read from a secondary source:**
  Rodrigues, L. A. G. (2022), MSc thesis, IST Lisbon, sect. 2.1, p. 7
  (<https://fenix.tecnico.ulisboa.pt/downloadFile/563345090421237/Dissertacao_86652.pdf>, read 2026-12-01).
- McDonough, F., B. C. Bernstein, M. K. Politovich and C. A. Wolff (2004): The Forecast Icing Potential
  (FIP) algorithm. AMS conference preprint, paper 3.2 (<https://ams.confex.com/ams/pdfpapers/70666.pdf>,
  read 2026-12-01; Figs. 2 and 4 digitised from the vector graphics).
- Murphy, D. M. and T. Koop (2005): Review of the vapour pressures of ice and supercooled water for
  atmospheric applications. *Q. J. R. Meteorol. Soc.* 131, 1539-1565.
- Richardson, D. S. (2000): Skill and relative economic value of the ECMWF ensemble prediction system.
  *Q. J. R. Meteorol. Soc.* 126, 649-667.
- NCEP GRIB2 tables 4.2-0-19 and 4.207 (`ICIP`, `ICSEV`); IEM PIREP archive
  (<https://mesonet.agron.iastate.edu/request/gis/pireps.php>); NOAA GEFS v12 on AWS.
- Not read for this phase (cited in the plan, still to check at T2): Thompson et al. (1997) and Brown et al.
  (1997), *Wea. Forecasting* 12 (PIREP verification, PODy/PODn, volume efficiency); Bernstein et al. (2005);
  FAA AC 91-74B and AIM (intensity definitions); ICAO Annex 3; EASA CS-25 Appendix C.

# Phase 2 protocol (frozen)

**Version:** `phase2-protocol-v1 (2026-11-30) + amendments 1-2 (2026-12-01)`. It is printed
in `results/phase2/summary.json` as `protocol`. The amendments are dated and explained in
section 11. Where an amendment replaces v1 wording, the old wording is quoted next to the
new one as "(v1: ...)", so that the change is visible.

**Status:** frozen on GEFS-only development data before the IFS extraction finishes. The
IFS + GEFS run is one **confirmatory** execution of this protocol. Nothing below is changed
after that run is seen. Any change goes to "Deviations" at the end, with its date and
reason. The hyper-parameter grids, metrics and primary results are fixed here. They are
not tuned on test years.

## 1. Questions and primary results

The primary measures are:

- the CRPS of `xw` (gust crosswind on the best-aligned runway axis, kt);
- the Brier score of E3 (the AIP wind criterion).

Both are measured per airport (LEMD, LEMG) over lead 9–72 h (the phase-1 range: `awr.pipeline.MIN_LEAD_H` = 9, the first 3-hourly lead after every system is in hand; leads 3 and 6 h are dropped from training and scoring), on the test years
2022–2026. Pooled site results and lead blocks are secondary.

All scores are negatively oriented (lower is better), so "better" means a paired
difference whose **whole 95 % interval lies below 0** (for a skill score: above 0). An
interval that excludes 0 on the wrong side is a significant *worsening* and is reported as
such (amendment 1).

| # | Question | Primary result (amended 2026-12-01) | "Yes" if |
|---|---|---|---|
| Q1 | How much does post-processing improve on the raw ensemble? | paired difference L − L0 on the primary measures (L = L1 and L2) | the whole interval is below 0 |
| Q2 | Does the network's non-linearity help with the same information? | L2 − **L1cm** on the primary measures: the linear model with the same inputs **and the same family and loss** as the network (v1: L2 − L1c, where the two could differ in family) | the whole interval is below 0 **and** \|difference\| exceeds the seed spread of L2 (`seed_spread.csv`) |
| Q3 | Does AIFS add to the best model without it? | ΔBS of E3, arm **B − arm R** (AIFS beyond recalibration), both airports pooled, AIFS 6-hourly cases (section 6) (v1: B − A, which mixed AIFS with the recalibration) | the whole interval of B − R is below 0 **and** B beats the placebo distribution (placebo p ≤ 0.05). B − A is reported as the value over the original forecast. |
| Q4 | Does the system learn? | CRPSS of `xw` of the yearly-refitted network minus the frozen one, matched cases, L0 denominator recomputed on every bootstrap draw; by month for the figure | the whole interval of the CRPSS difference is above 0. Whether the gap grows over time is also reported. |

Everything else is secondary. This includes:

- E2 at 15, 20 and 25 kt, E3b and `gust`;
- results per lead block, per year and per hour;
- the pairs L1c − L1, L1cm − L1c, L2 − L1c, L2 − L1, L2 − C+ and L1c − C+, and every
  contrast against P;
- the tails and twCRPS.

Secondary results are reported with Benjamini–Hochberg q-values over the Diebold–Mariano
p-values (`q_bh` columns). The BH family is fixed before looking at p-values: every
protocol contrast (all pairs, all products, every lead block and "all") that is not
primary and is **reportable** (≥ 20 event and non-event times, ≥ 30 bootstrap blocks);
non-reportable cells get no q-value. The secondary levels of amendment 2 form their own
family (`secondary_differences.csv`). A negative or inconclusive result is published the
same way as a positive one.

## 2. Levels (all scored on identical cases)

| Level | What | Inputs |
|---|---|---|
| C | walk-forward climatology, month × hour, the 5 previous years (`awr.verify`) | observations |
| C+ | "learned climatology": the network with calendar terms and the airport only (hour and day of year sin/cos, scoring-window flag, site embedding) | calendar |
| P | conditional persistence, binary events only (`awr.verify.walk_forward_persistence`, the phase-1 function): P(event at the valid time \| observed event at the anchor hour, run month, lead), 5 previous years. Anchor = the latest 3-hourly observation **strictly before** the forecasts are available (`features.persistence_anchor`): 03 UTC for GEFS (available 06:00), 06 UTC for configurations with IFS (07:40) (amendment 1; v1 used 06 UTC for both, i.e. an observation not yet in hand at GEFS availability). | observations |
| L0 | raw ensemble (phase 1) | members |
| L1 | EMOS for `xw` and `gust` (daily rolling refit) plus nested logistic regressions for E3 and E3b | ensemble mean and variance of the target. The logistic uses member fractions and runway components. |
| L1c | distributional regression with the **same inputs, data, loss and protocol as L2**, without a hidden layer (`DRN(hidden=())`), family chosen on validation | all configuration inputs |
| L1cm | L1c with the family (and so the loss) **imposed** = the one L2 chose for that test year (amendment 1): L2 − L1cm differs only in the hidden layers | all configuration inputs |
| L2 | distributional neural network (MLP with a site embedding) | all configuration inputs |

How to read the gains:

- L0 → L1: calibration.
- L1 → L1c: more predictors.
- L1c → L1cm: the family/loss of the network imposed on the linear model.
- L1cm → L2: non-linearity. Only this step answers Q2.

The paired differences reported are:

- L1 − L0, L1c − L1, L2 − L1c, L2 − L1, L2 − L0;
- L2 − C+ and L1c − C+.

## 3. Data and splits

- Configurations:
  - `gefs`: development;
  - `ifs_gefs`: confirmatory;
  - `+aifs` variants: only inside the AIFS test of section 6.
- Data cut-off: `--until 2026-11-29` (`awr.pipeline.DEFAULT_UNTIL`). The input files are
  pinned by `results/phase2/input_manifest.json`.
- Yearly walk-forward with test years 2022–2026. For test year Y:
  - training = runs issued before Y − 1 with valid time before Y − 1;
  - validation = runs issued in Y − 1 with valid time before Y;
  - refit = training + validation;
  - test = runs issued in Y.

  Runs of 31 December whose valid time falls in the next year are dropped from training.
  The `test_yearly_splits_no_leakage` test checks this.
- Every hyper-parameter (EMOS window, variant and family; logistic L2 penalty; network
  architecture, family and epochs) is chosen on the validation year. The model is then
  refitted with that choice on train + validation.
- 2022 is the cold-start year (the smallest training set). The primary totals are also
  given without 2022 (`primary_without_2022.csv`).

## 4. Specifications and grids (fixed)

**EMOS (L1, `xw` and `gust`).**

- Location: μ = a + Σ b_k m_k (+ hour harmonics in the "diurnal" variant; + hour and
  annual harmonics in "seasonal").
- Scale: σ² = c² + d² S².
- Fit: minimum CRPS on the window before the issue day (valid time < issue day), with
  warm starts. Windows up to 120 days are refitted every day. The 365-day, 730-day and
  all-past windows are refitted every 7 days, keeping the last parameters in between
  (`walkforward.refit_days`). This is for run time: their parameters move little in a
  week, and they still use only data before their own fit day.
- With two gust models, b_k = β_k² (EMOS+), so the weights are non-negative.
- Grid:
  - windows {30, 60, 120, 365, 730} days × variants {plain, diurnal};
  - plus "all the past" with the seasonal variant.
- Families {truncated normal, truncated logistic, log-normal, truncated normal on √y}.
- Selection on the validation year in two stages:
  1. window and variant with the truncated normal;
  2. the family, given that window and variant.

**Logistic (L1 for E3 and E3b).**

- Nested parameterisation: P(E3) and P(E3b | not E3), with
  P(E3b) = P(E3) + (1 − P(E3)) P(E3b | not E3). This makes P(E3b) ≥ P(E3) for every case.
- L2 penalty chosen from {1e-4, 1e-3, 1e-2, 1e-1} on the validation Brier score.

**Networks (L2, L1c, C+).**

- Heads: (μ, σ) for `xw` and for `gust` (loss: CRPS of the family), plus two logits for
  E3 and E3b | not E3 (loss: log-loss, nested as above).
- Training:
  - site embedding of dimension 2;
  - Adam, learning rate 1e-3, batch 1024;
  - early stopping on the validation year (patience 6; cap of 200 epochs, set so that it does not bind: with a cap of 60 the linear L1c stopped at 59);
  - the final model is refitted on train + validation with the epochs chosen;
  - 5 seeds, with the distribution parameters averaged.
- The architecture and family are selected with 2 seeds.
- Architectures:
  - L2 and C+: one hidden layer of 64, or two of 64 × 64;
  - L1c: no hidden layer.
- Families: the same four as EMOS. The selection score is the validation CRPS of `xw` and
  `gust` (each divided by its standard deviation) plus the Brier scores of E3 and E3b.
- CPU only, with at most 4 threads (4 worker processes × 1 torch thread). Seeds start at
  0. Versions and the git head are recorded in `summary.json`.

**Level used by `awr.postprocess.predict`.** It is chosen per site and product on the
**validation year of the last split**: the lowest CRPS (`xw`, `gust`) or Brier score
(E3, E3b) among L1, L1c and L2. It is never chosen on test scores. The choice is stored in
`meta.json` and in `summary.json` (`best_level_validation`).

## 5. Verification

- Proper scores:
  - CRPS: closed forms for the parametric families; fair and standard ensemble CRPS for
    L0;
  - Brier score;
  - threshold-weighted CRPS with weight 1{x ≥ 15 kt} and 1{x ≥ 20 kt}. For the ensemble it
    is computed exactly with the chaining function.
- Skill against walk-forward climatology. Paired differences use a 7-day block bootstrap
  (1000 draws, 95 % percentile interval). As a cross-check, they also use the
  Diebold–Mariano test on the daily mean loss differences with a Newey–West variance
  (lag 7 days).
- A cell is reported only with at least 20 event times **and** at least 30 bootstrap
  blocks. Otherwise it is marked "n/r".
- Calibration:
  - PIT histograms;
  - coverage of the central 80 % interval;
  - the rates of exceeding the predicted 95th and 99th percentiles (expected 5 % and 1 %);
  - CORP reliability diagrams (isotonic, no binning) for E3 and E2_20.
- Decompositions: CORP MCB/DSC/UNC for each event. For the CRPS, the same decomposition
  integrated over 1-kt thresholds from 1 to 40 kt.
- Conditional results: by lead block, by year, by UTC hour and by **effective lead**
  (nominal lead − the forecast availability latency: hours between the forecast being available and the valid time). Latencies are the phase-1 constants `awr.pipeline.LATENCY_H`: GEFS 06:00 UTC, IFS and AIFS ENS 07:40 UTC for the 00 UTC run; the pooled configurations use the later one.
- Seed spread: the standard deviation of the primary scores across the 5 single-seed
  networks.
- Permutation importance of input groups for L2 on the test years.

## 6. AIFS contribution (Q3)

- Inside the AIFS era (from 2025-07), a monthly expanding walk-forward for every test
  month from 2025-10. Only cases where AIFS exists (6-hourly valid times).
- Arms:
  - A: the best model without AIFS (the L2 out-of-sample yearly forecast);
  - R: A recalibrated on the AIFS era;
  - B: R + β·z, where z is a set of standardised AIFS statistics (tailwind and crosswind
    on the E3 ends, speed, tailwind spread). The ridge penalty is fixed at 1.0.
  - C: placebo. B with z taken from another run of the same site, calendar month, valid
    hour and lead.
- Every arm is fitted for P(E3) and for P(E3b | not E3) and recombined, so that
  P(E3b) ≥ P(E3) in every arm (amendment 1; v1 fitted E3b on its own and could break the
  nesting).
- Placebo (amendment 1): for each case, the AIFS statistics of a random **earlier** run
  (already available when the case is forecast) of the same site, valid hour and lead,
  within the previous 60 days, never the case itself; repeated over 20 seeds. (v1 permuted
  within calendar month over the whole archive, so a July-2025 case could receive
  July-2026 AIFS values, and single-member groups kept their own value.)
- Primary contrast: B − R on E3, both airports pooled (whole interval below 0), with the
  placebo p-value (1 + #{s: ΔBS(C_s − R) ≤ ΔBS(B − R)}) / 21. B − A, R − A, C − R and
  B − C are reported. If the result is inconclusive, the minimum detectable effect is
  reported (2.8 × the bootstrap standard error).
- Second question: post-processing of a single model with sustained-wind predictors only,
  on the same cases. It compares AIFS alone with GEFS alone, and with IFS alone once the
  IFS extraction covers the AIFS era.

## 7. "Learns from its errors" (Q4)

- **F-A.** Monthly CRPSS of `xw` against L0 for three versions of the network:
  - frozen: the network of the first test year, trained up to 2021 and never refitted;
  - refitted yearly;
  - refitted monthly (all data before the month, the year's hyper-parameters, 2 seeds).

  The same table also shows EMOS frozen at the start of 2022 against the daily-refitted
  EMOS.
- **F-B.** Learning curve: skill in the last test year as a function of the history used
  (3 and 6 months, 1, 2, 3, 4 and 5 years, and all; lengths beyond the available history
  are skipped). The number of optimiser steps (epochs × mini-batches) is matched to the
  full-history fit exactly, without a cap (v1 capped at 400 epochs, which left short
  histories with fewer steps). Fits whose output cannot be scored are reported as invalid
  (`valid`, `n_invalid`), not silently dropped.
- **F-C.** EMOS step response: a synthetic +20 % step in every member from 2024-03-01
  (LEMG, block 9–24 h, `xw`). It measures the relative location error by day and by window
  length.
- **Leakage canaries** (last test year):
  - the training targets are shuffled within each site;
  - the training targets are replaced by those of 364 days earlier.

  Both must lose skill down to roughly the C+ level (`canaries.csv`). The unit tests do
  the same on synthetic data, and also check that corrupting the observations of the test
  period changes no test forecast (EMOS and network).

## 8. Experiment log

`results/phase2/experiments.csv` records every configuration tried in the selection
stages, with its validation score. This includes discarded configurations: every EMOS
window, variant and family; every logistic penalty; and every network architecture and
family. The test score never enters this file.

## 9. Confirmatory run (once, when the IFS extraction is complete)

```bash
cd ~/portfolio/aviation-weather-risk
OMP_NUM_THREADS=4 ~/.venvs/awr/bin/python scripts/phase2_postprocess.py \
    --configs ifs_gefs gefs --until 2026-11-29
```

Rules for this run:

- Run it once. After that, the results are reported as they come out.
- The primary configuration becomes `ifs_gefs`. `gefs` stays as the control.
- A rerun is allowed only for a crash or a documented bug. The bug and its fix are logged
  under Deviations.

Execution (amendment 3, 2026-12-01; mechanics only, no change to what is estimated): the
run is split into jobs that each run the same script on the same frozen inputs, so it can
run on Kaggle CPU kernels (`scripts/phase2_kaggle.sh`, `scripts/phase2_kaggle_kernel.py`):

1. `--write-freeze --run-dir RUN` writes `RUN/freeze.json`: SHA-256 of this protocol, the
   phase-2 code and the phase-1 modules it imports, the settings and every input file.
2. One fit job per configuration (`--configs C --fit-only --confirmatory`): fits all levels
   for all test years, caches them with a fingerprint of the case table, writes the
   operational models and `selection_audit_C.csv`.
3. One scoring job (`--reuse --cache-from ... --confirmatory`): checks the fingerprints,
   re-runs the selection audit, validates the freeze again, then scores.
4. `--publish RUN` copies the tables to `results/phase2/` and the figures to `docs/img/`.

The freeze is validated before fitting and again before any final scoring; any mismatch
aborts the job. The selection audit (`selection_audit.csv`) logs, for every configuration
and test year, the training, validation and refit sets (sizes and last valid time) and the
choices made; the job aborts unless every set ends before the test year starts (the
training set also before the validation year) and no test case is in them. A job is not
split by test year because the frozen-model, monthly-refit and learning-curve analyses span
all test years of a configuration; each fit job stays well under the 11-h kernel limit.

## 10. History and deviations

The design was not frozen from the start. These changes came from looking at results,
including results on test years:

1. **v1, first run (GEFS).** EMOS was the plain variant only. The diurnal variant (hour
   harmonics in μ) was added after the first run showed a strong diurnal error in LEMD.
   It is now part of the frozen grid and is selected on validation only. The
   first-run numbers were seen, though.
2. **v1, bug.** The optional-model guard hid AIFS on the validation rows of the refit, so
   the refit never saw AIFS. This was fixed with separate selection and refit frames,
   guarded by `test_optional_guard_keeps_validation_rows_in_refit`.
3. **v1 → v2 (senior review, 2026-11-30).** These additions follow the review, not the
   test results:
   - L1c and C+;
   - the four families;
   - the 730-day and all-past windows;
   - nested E3 ⊂ E3b;
   - the AIFS stacking design;
   - the learning figures;
   - the tails, twCRPS, CORP, DM, BH and canaries;
   - choosing the operational level on validation.

   The v1 README draft had picked the operational level on test scores. That is replaced
   here.
4. **P.** The persistence level P uses the phase-1 function in `awr/verify.py`
   (imported, not re-implemented). It is added to the event tables with the pairs L0 − P,
   L1 − P and L2 − P.

Deviations after this freeze: see section 11.

## 11. Amendments (registered before the confirmatory run)

The confirmatory IFS + GEFS run has not been made. Both amendments were written after an
independent adversarial review (by an AI tool, 2026-12-01) of the code and of a development run on
current data, and after the user asked for more methods. Some development numbers had been
seen (the GEFS-only test years and an interim IFS + GEFS year), so these are amendments to
a pre-registered protocol, not part of the original registration.

**Amendment 1 (2026-12-01): fixes from the review.**

1. Numerical: the truncated-normal CRPS, CDF and quantile are evaluated with log survival
   functions (far tail, narrow scales); the network loss is computed in float64; sqrt_tn
   and the threshold-weighted CRPS are integrated over probability levels (quantile
   score) instead of a fixed CDF grid. The truncated logistic keeps its location floor at
   −5σ (degenerate direction). Tests compare every family against high-precision
   quadrature, including float32.
2. AIFS placebo donors from earlier runs only; Q3 primary becomes B − R; nested arms
   (section 6).
3. Wording of every criterion: "whole interval below 0" (or above 0 for skill), so that a
   significant worsening cannot pass as a result.
4. Physical coherence: P(E3) ≤ P(gust ≥ 10 kt), P(E3b) ≤ P(gust ≥ 7 kt) and
   P(E2_t) ≤ P(gust ≥ t) under the same forecast's gust distribution
   (`awr.postprocess.coherence`), in scoring, in the choice of the delivered level and in
   `predict`. The fraction of capped cases is reported (`coherence.csv`).
5. Lead-bin tables: a bug that replaced the lead-bin labels after the first airport is
   fixed (the effective-lead table had only "all" for LEMG).
6. Q2 matched comparison L2 − L1cm (section 1).
7. BH family defined from the protocol contrasts and reportability (section 1).
8. Diebold–Mariano lags are calendar lags (missing dates are not adjacent). Weighting
   differs from the bootstrap: DM weighs every run date equally, the bootstrap weighs
   cases.
9. Persistence anchor strictly before availability (section 2).
10. Q4 contrast bootstrapped on matched cases with the L0 denominator per draw.
11. Learning curve with matched optimiser steps and invalid fits reported.
12. Outputs of configurations with IFS carry `status = interim` until the IFS extraction
    covers every month GEFS covers; configurations are compared on matched cases
    (`config_comparison.csv`).
13. Validation-year predictions are kept for every split (needed by ISO and POOL); the
    delivered level is still chosen on the validation year of the last split only.

**Amendment 2 (2026-12-01): secondary levels.** AnEn (analog ensemble), QGB (gradient-
boosted quantile regression with LightGBM; trees by early stopping on the validation
year), BMA (exchangeable members per model), ISO (isotonic recalibration
of P(E3) of the validation-best level) and POOL (linear pool of the EMOS and network
CDFs). Specification and settings in `awr/postprocess/secondary.py`. Same rows and splits;
reported in `secondary_*.csv` with their own BH family; never primary; not candidates for
the delivered level (the API serves L1 / L1c / L2). `secondary_approximation.csv`
quantifies how much the 20-level pinball approximation (QGB) and the 0.05-kt CDF grid
(BMA, POOL) move a CRPS, on L2.

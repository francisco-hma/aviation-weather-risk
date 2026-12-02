> **HISTORICAL — superseded.** Pre-confirmatory development draft (2026-11-30, GEFS only), archived on 2026-12-02. Its figures come from a development run whose tables and figures were overwritten; they are **not** the results of phase 2. The confirmatory results are in [`docs/phase2_results.md`](../phase2_results.md).

# Phase 2 draft: post-processing that learns from past errors

> **PROVISIONAL: GEFS-only (plus an AIFS check on 2026).** Model coverage on disk at run
> time: GEFS 2020-10 to 2026-11 (complete); AIFS 2025-07 to 2026-11 (u/v only, extraction in
> progress); IFS ENS 2020-10 to 2020-11 and 2025-09 only (extraction in progress), too
> little for a walk-forward test year, so **the IFS+GEFS configurations did not run**. Data
> cut-off `--until 2026-11-29`.
> Every number below comes from `scripts/phase2_postprocess.py` on exactly that data
> (input files pinned in `input_manifest.json` of the development run (not kept; `results/phase2/` now holds the confirmatory run); all tables in
> `readme_tables.md` of the development run (not kept; `results/phase2/` now holds the confirmatory run)). They will change when the IFS extraction finishes and
> the script is re-run (one command, section 6).

## 1. Problem

Phase 1 turned raw ensemble members into probabilities of crosswind and of the AIP
runway-configuration wind criterion at Madrid (LEMD) and Málaga (LEMG), and found them
uneven: useful for the configuration event (E3) at Málaga, no better than climatology at
Madrid, with a minimal speed correction that helped the mean and hurt the tails. The
ensemble is a 0.25 deg grid-point forecast of an instantaneous or 3-hour gust, scored
against a METAR 3-hour maximum at the runway: its errors are systematic, and systematic
errors can be learned from the past.

Phase 2 asks two questions on identical cases:

1. **How much does statistical post-processing improve on the raw ensemble?**
2. **Is a neural network worth it compared with the classical methods?**

## 2. Targets and data

Same cases, observation matching and definitions as phase 1 (`awr/pipeline.py`, shared by
both phases): 00 UTC runs, valid times every 3 h, leads 3-72 h in blocks (0, 24], (24, 48],
(48, 72] h; observations from the METAR (gust quantities = maximum over (valid - 3 h,
valid], VRB wind counted as crosswind = speed).

| Product | Kind | Definition |
|---|---|---|
| `xw` | continuous, kt, >= 0 | observed **best-axis gust crosswind** (phase 1 E2 quantity) |
| `gust` | continuous, kt | observed gust speed (secondary target) |
| E2_15 / E2_20 / E2_25 | binary | `xw` >= 15 / 20 / 25 kt, from the predictive distribution of `xw` |
| **E3** | binary | AIP wind criterion for the preferential configuration exceeded (LEMD north 07-23 LT; LEMG runway 13) |
| E3b | binary | change may be considered (tailwind >= 7 kt, or E3) |

Model coverage, cases and test years are listed in `coverage.csv` of the development run (not kept; `results/phase2/` now holds the confirmatory run) and
`summary.json`. Configurations: **GEFS** (the long sample), **GEFS+AIFS** (AIFS has no gust:
it enters as u/v-derived features with a presence flag), **IFS+GEFS** and
**IFS+GEFS+AIFS** (run automatically when IFS has enough years; skipped today: IFS covers
one month).

## 3. Approach

### 3.1 Levels (all scored on the same cases)

| Level | Method | Products |
|---|---|---|
| **L0** | Raw pooled ensemble, exactly phase 1 (member fractions; empirical CRPS of the members) | all |
| **L1** | **EMOS** (Thorarinsdottir and Gneiting 2010): normal left-truncated at 0, mu = a + sum_k b_k m_k (+ c1 sin h + c2 cos h in the *diurnal* variant), sigma^2 = c^2 + d^2 S^2, fitted by minimum CRPS (closed form and analytic gradient) on a rolling window of the last N days, **refitted every day**, per site x lead block x target | `xw`, `gust`, E2 |
| **L1b** | **Logistic regression**: logit of the member fraction exceeding, mean/sd of the crosswind and tailwind on the E3 runway ends, mean gust, lead, hour and day of year (sin/cos); L2 penalty; per site x lead block x event | E3, E3b |
| **L2** | **Distributional regression network** (Rasp and Lerch 2018 style): per-model ensemble statistics (mean/sd of u, v, speed, gust, best-axis crosswind, crosswind/tailwind on the preferential ends, member fractions), lead, hour and day of year (sin/cos), site embedding -> truncated-normal parameters for `xw` and `gust` (CRPS loss) + two sigmoid heads for E3/E3b (cross-entropy); one hidden layer of 64 or two of 64, ensemble of 5 seeds (mu, sigma and probabilities averaged) | all |

In the tables, "L1" means EMOS for the continuous targets and E2, and the logistic
regression (L1b) for E3/E3b.

**EMOS design choice.** One location coefficient per model (multi-model EMOS of Gneiting
et al. 2005: the fit weights each model by its skill) and one spread term on the variance
of the *pooled* members: a rolling window of 30-365 days holds a few hundred to a few
thousand pairs per site and block, enough for one spread coefficient but not for one per
model. The diurnal variant was added because the ensemble misses most of the station's
diurnal wind cycle; whether to use it is decided on the validation year, like N.

### 3.2 No information from the future

- **Yearly walk-forward.** For each test year Y (2022 ... 2026, 2026 cut at
  `--until 2026-11-29`): validation = runs issued in Y-1, training = everything before.
  Hyper-parameters are chosen on the validation year only (EMOS: N in {30, 60, 120, 365}
  days x {plain, diurnal}; logistic: penalty in {1e-4 ... 1e-1}; network: architecture and
  number of epochs by early stopping); the model is then refitted on training + validation
  and predicts year Y. Besides the issue year, a training (validation) case must have its
  **valid time** before the start of the validation (test) year: a run of 31 December
  verifies on 1-3 January, so without this rule the training set would see test
  observations (`tests/test_postprocess.py::test_yearly_splits_no_leakage`).
- **EMOS rolling window.** For a run issued on day D only pairs whose valid time is before
  D 00 UTC are used (the phase-1 rule; tested by corrupting every later observation).
- **Scaling** (logistic, network) uses training-set means and standard deviations only.
- **Reference climatology** = phase 1's walk-forward climatology (month x UTC hour, the 5
  calendar years before the run's year); for the CRPS, the empirical distribution of the
  same METAR values.
- **Missing models.** A configuration is evaluated only on cases where its required models
  exist. An optional model (AIFS) is used for a test year only if the refit set holds at
  least 500 cases with it, and during hyper-parameter selection only if the training set
  does; otherwise its presence flag is cleared (the model would see inputs it was never
  trained on).

### 3.3 Verification

CRPS (closed form for L1/L2, empirical for the L0 members) and CRPSS against L0 and against
the walk-forward climatology; Brier score and BSS against the walk-forward climatology,
Murphy decomposition, reliability diagrams, ROC area; PIT histograms (randomised for the
ensemble). 95 % intervals: **block bootstrap**, 1000 resamples of 7-day blocks of run dates,
with **paired differences** L1 - L0, L2 - L1, L2 - L0 on identical resamples. All levels in a
row are scored on exactly the same cases; event scores follow phase 1's reportability gate
(>= 20 distinct observed valid times with and without the event, otherwise "n/r").

**AIFS contribution**: the GEFS+AIFS configuration is the GEFS configuration plus AIFS
features, with the *same hyper-parameters per test year* (taken from GEFS), so that with and
without AIFS differ only in those features; it is scored on the cases where AIFS was used.

## 4. Results (provisional)

Test period: runs of 2022-01-01 to 2026-11-29 (five walk-forward test years), lead 3-72 h,
GEFS configuration: 43,023 cases at LEMD and 43,017 at LEMG, 257 bootstrap blocks. All
levels in a row are scored on the same cases. Tables P1-P8 in `readme_tables.md` of the development run (not kept; `results/phase2/` now holds the confirmatory run).

### 4.1 Continuous forecasts: CRPS skill (P1, P5)

| Site | Target | L0 vs clim. | L1 EMOS vs L0 | L2 network vs L0 | L1 vs clim. | L2 vs clim. |
|---|---|---|---|---|---|---|
| LEMD | gust crosswind `xw` | -0.17 [-0.25, -0.10] | +0.29 [+0.27, +0.32] | **+0.45 [+0.43, +0.48]** | +0.18 [+0.14, +0.21] | +0.36 [+0.33, +0.39] |
| LEMD | gust speed | -0.16 [-0.23, -0.10] | +0.30 [+0.28, +0.32] | **+0.46 [+0.44, +0.48]** | +0.19 [+0.15, +0.22] | +0.37 [+0.34, +0.40] |
| LEMG | gust crosswind `xw` | -0.11 [-0.13, -0.08] | +0.17 [+0.16, +0.18] | **+0.27 [+0.26, +0.29]** | +0.08 [+0.06, +0.09] | +0.20 [+0.18, +0.21] |
| LEMG | gust speed | -0.25 [-0.30, -0.21] | +0.33 [+0.31, +0.35] | **+0.45 [+0.44, +0.47]** | +0.16 [+0.14, +0.19] | +0.32 [+0.29, +0.34] |

CRPSS [95 % block-bootstrap interval]. The raw GEFS distribution is **worse than
climatology** for every continuous target (CRPS 2.62 kt vs 2.24 kt for `xw` at LEMD). EMOS
removes most of that deficit and beats climatology; the network goes further. Paired CRPS
differences L2 - L1: LEMD `xw` -0.41 kt [-0.45, -0.38], LEMG `xw` -0.16 kt [-0.17, -0.14];
the network wins in 100 % of the bootstrap resamples for every site and target. The gains
hold at every lead block (figure below) and in every test year (P7: L2 skill vs
climatology for `xw` +0.27 to +0.40 at LEMD and +0.19 to +0.20 at LEMG, year by year).

**Calibration (PIT).** The raw ensemble is strongly under-dispersive (U-shaped PIT: 28 % of the
LEMD observations fall in the lowest PIT decile instead of 10 %). EMOS over-corrects
into an over-dispersive, hump-shaped PIT; the network's PIT is nearly flat.

**EMOS choices (P8).** On the validation years the diurnal variant was chosen for every
LEMD and every LEMG gust fit (9 of 15 LEMG `xw` fits stayed plain): the ensemble misses the
station's diurnal cycle. Windows: 60 days at LEMD, 365 days at LEMG for `xw`.

### 4.2 Events: Brier skill against climatology (P3, P4, P5)

| Site | Event | Event times | L0 raw | L1 (EMOS for E2, logistic for E3/E3b) | L2 network |
|---|---|---|---|---|---|
| LEMD | **E3** | 1,954 | -0.06 [-0.14, +0.01] | +0.37 [+0.32, +0.40] | **+0.46 [+0.42, +0.49]** |
| LEMD | E3b | 2,496 | +0.10 [+0.03, +0.17] | +0.41 [+0.37, +0.44] | **+0.53 [+0.49, +0.56]** |
| LEMD | E2_20 | 458 | +0.02 [-0.04, +0.09] | +0.15 [+0.10, +0.20] | **+0.27 [+0.22, +0.31]** |
| LEMD | E2_25 | 122 | +0.00 [-0.09, +0.07] | +0.02 [-0.09, +0.10] | **+0.19 [+0.13, +0.24]** |
| LEMG | **E3** (runway 13) | 2,530 | +0.27 [+0.23, +0.31] | +0.46 [+0.42, +0.49] | **+0.56 [+0.53, +0.59]** |
| LEMG | E3b | 4,820 | +0.17 [+0.12, +0.21] | +0.38 [+0.35, +0.41] | **+0.48 [+0.45, +0.50]** |
| LEMG | E2_20 | 88 | +0.20 [+0.09, +0.29] | +0.16 [+0.09, +0.22] | +0.20 [+0.13, +0.27] |
| LEMG | E2_25 | 40 | +0.20 [+0.08, +0.30] | +0.15 [+0.07, +0.21] | +0.18 [+0.10, +0.26] |

- **LEMD E3 goes from no skill to useful.** Phase 1's headline negative result (raw GEFS
  has no skill for the Madrid configuration criterion although it discriminates) is a
  calibration problem that post-processing fixes: BS 0.149 -> 0.089 (logistic) -> 0.076
  (network); paired L1 - L0 = -0.060 [-0.066, -0.053], L2 - L1 = -0.013 [-0.016, -0.010].
  The skill holds at 48-72 h (L2 +0.44, L1 +0.36; L0 -0.03).
- **LEMG E3**: +0.27 raw -> +0.46 logistic -> +0.56 network (L2 - L0 = -0.042 [-0.048,
  -0.036]); at 48-72 h still +0.52.
- **Rare gust crosswind at LEMG is not improved**: for E2_20 (88 event times in five years)
  L2 - L0 = -0.0001 [-0.0003, +0.0003] and EMOS is slightly worse than raw. At LEMD the
  network adds skill even at 25 kt (122 event times), where EMOS adds none.
- The reliability diagrams show the raw LEMD E3 probabilities over-forecasting above 0.3
  and the raw LEMG ones under-forecasting; L1 and L2 lie close to the diagonal. For
  E2_20 at LEMG the network still under-forecasts (forecasts never exceed ~0.45).

### 4.3 Is the neural network worth it?

**Yes, on this sample.** L2 is better than L1 for every site and product, with paired
intervals excluding zero for all continuous targets and all LEMD events and for E3/E3b at
LEMG: CRPS -0.16 to -0.60 kt, E3 Brier -0.013 (LEMD) and -0.015 (LEMG). The exception is the
rare LEMG gust-crosswind events, where neither level beats the raw ensemble. Part of the gap is not "deep learning" but information: the network sees both
airports, the direction-dependent components on the preferential runways, all member
fractions and the calendar, whereas EMOS sees one ensemble mean and one spread (plus an
optional diurnal term). Its cost is small here (about 3 min of training on 4 CPU threads
for the five test years, against about 7 min for the daily-refitted EMOS). A richer EMOS/GAM-style L1 with the same predictors would narrow the gap;
that comparison was not run.

### 4.4 Contribution of AIFS (P6)

GEFS+AIFS vs GEFS, same network/penalty hyper-parameters, test year 2026 only (the only
test year whose training data contain AIFS: 2025-07 to 2025-12), on the AIFS cases
(6-hourly; 3,981 cases per site, 2,988 for E3 at LEMD). Difference with - without
(negative = AIFS helps):

| Site | Level | Product | Difference [95 %] |
|---|---|---|---|
| LEMD | L1 logistic | E3 (BS) | **-0.0078 [-0.0129, -0.0032]** |
| LEMD | L1 logistic | E3b (BS) | -0.0079 [-0.0115, -0.0041] |
| LEMD | L2 network | E3 (BS) | -0.0016 [-0.0066, +0.0031] |
| LEMD | L2 network | `xw` (CRPS) | +0.0005 [-0.033, +0.035] |
| LEMG | L1 logistic | E3 (BS) | -0.0026 [-0.0054, +0.0001] |
| LEMG | L2 network | E3 (BS) | +0.0010 [-0.0021, +0.0043] |
| LEMG | L2 network | gust (CRPS) | +0.064 [+0.018, +0.111] |

AIFS improves the logistic E3/E3b forecasts at Madrid (about 8 % of the Brier score) and
does not measurably help the network, which even gets worse for the LEMG gust speed: with
six months of AIFS in its training data, the network cannot yet learn what AIFS adds. **Not
conclusive**: one partial test year, 48 bootstrap blocks, AIFS without gusts.

## 5. Figures

*(figure CRPSS by lead of the development run; not kept)*

*CRPSS against the walk-forward climatology by lead block, GEFS configuration, 2022-2026.
The raw ensemble is below climatology at every lead; EMOS and the network are above it at
every lead.*

*(figure PIT of the development run; not kept)*

*PIT histograms of the best-axis gust crosswind. Raw: U-shaped (too narrow, and the
observation often below every member). EMOS: hump-shaped (too wide). Network: nearly flat.*

*(figure Reliability of the development run; not kept)*

*Reliability of E3 and E2_20 on the test years. Bins with fewer than 30 cases are not drawn.*

*(figure BSS by event of the development run; not kept)*

*Brier skill by event and level, lead 3-72 h, with 95 % intervals.*

## 6. How to run

```bash
~/.venvs/awr/bin/python -m pytest -q                         # unit tests (phase 1 + phase 2)
~/.venvs/awr/bin/python scripts/phase2_postprocess.py        # whole phase 2 (--until 2026-11-29 by default)
~/.venvs/awr/bin/python scripts/phase2_postprocess.py --check-manifest   # exit 1 if any input differs
~/.venvs/awr/bin/python scripts/phase2_figures.py            # redraw the figures from results/phase2/*.csv
```

On the data above: ~10.5 min and 0.77 GB peak memory of the main process (Mac Air M2, 4 CPU threads; the 4 EMOS worker processes are not included in that figure); unit tests ~10 s. The configurations to try are chosen automatically from the data present:
when the IFS extraction is complete the same command adds IFS+GEFS and IFS+GEFS+AIFS (no
code change). Outputs: `` of the development run (not kept; `results/phase2/` now holds the confirmatory run) (small CSV/JSON/Markdown summaries, input
manifest), `docs/img/phase2_*.png`, and under `AWR_DATA_DIR/phase2/` the feature tables,
the test-set predictions and the operational models.

**Using the models.** `awr.postprocess.predict(features_df, site, lead_block)` returns the
truncated-normal parameters of `xw` and `gust`, P(E2 >= 15/20/25 kt), P(E3) and P(E3b) from
the saved models (`AWR_DATA_DIR/phase2/models/<config>/`; per product the level that
scored best on the test years, recorded in `meta.json`). `features_df` comes from
`awr.postprocess.features.ensemble_features`, which takes member arrays directly, so the
live tool can call it. The operational EMOS parameters are those of the last daily fit
before the cut-off; in operation they should be refitted daily.

## 7. Limitations

- **GEFS only.** Every conclusion above is about post-processing ONE model (GEFS, 31
  members). The pooled IFS+GEFS raw ensemble was clearly better than GEFS in phase 1's
  September 2025 sample, so the raw baseline will be stronger and the gains from
  post-processing will likely shrink when IFS is complete.
- **Same-truth caveats as phase 1**: METAR 3-hour gust maximum with the VRB rule
  (crosswind = speed when the wind is variable), the 2020 step in the LEMD METAR record,
  and E3 as the AIP wind criterion, not observed configuration changes.
- **Discrete observations.** METAR winds are whole knots and directions are multiples of
  10 deg, so the observed `xw` takes few distinct values; the truncated normal is a smooth
  approximation and the PIT histograms of L1/L2 are not exactly comparable with a
  continuous-truth PIT.
- **Rare events.** E2_20/E2_25 at LEMG have 88 and 40 event times in five years; their
  intervals are wide and no level improves them.
- **Level comparison is not purely about the method**: the network also has more
  predictors and pools both airports (4.3).
- **AIFS**: one partial test year, six months of AIFS training data, no gusts (4.4).
- **Choice of the deployed level** (`meta.json`) uses the scores of the test years: fine
  for picking which model to deploy, but those scores are then not an unbiased estimate
  for the deployed choice.
- **Operational EMOS** needs a daily refit; the saved parameters are the last fit before
  the cut-off.

## Where every number comes from

| Numbers in this draft | File |
|---|---|
| Coverage, cut-off, settings, runtime, memory, best level per product | `summary.json`, `coverage.csv`, `input_manifest.json` |
| CRPS / CRPSS with intervals (P1, P2) | `crps.csv` |
| Brier / BSS, Murphy terms, AUC, event counts, reportability (P3, P4) | `brier.csv` |
| Paired differences L1 - L0, L2 - L1, L2 - L0 (P5) | `paired_differences.csv` |
| AIFS contribution (P6) | `aifs_contribution.csv` |
| Skill by test year (P7) | `yearly.csv` |
| Hyper-parameters per test year (P8) | `hyperparameters.csv` |
| Reliability diagrams, PIT histograms | `reliability.csv`, `pit.csv` |

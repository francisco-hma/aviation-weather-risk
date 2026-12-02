# Hazard 3: fog, low visibility and approximate LVP at Madrid and Málaga

> **Test numbers from the single `--final` run (gate G4).** The design (protocol with amendments
> A1 and A2, `docs/phase3_protocol.md`) was frozen on 2026-12-01 at 18:12 UTC
> (`results/phase3/frozen_choices.json`); the test was opened once, at 18:13 UTC
> (`results/phase3/test_opened.json`), with 1000 bootstrap draws. No code of the pipeline opened
> the LEMD/LEMG labels from 2022-07-01 on before that; **aggregate counts of those seasons were
> seen by people before and while the design was written** (protocol, section 6b), so the design
> was fixed before any skill on the test seasons was seen, not without knowledge of their event
> counts. Test numbers: section 6 (`results/phase3/summary.json`, `metrics.csv`,
> `paired_differences.csv`). Development numbers: section 7 (`results/phase3/dev_*.csv`,
> `experiments.csv`). Audit counts on open data: `scripts/audit_phase3.py`,
> `results/phase3/audit_*.csv`, `candidates.csv`; each table names its source.

## 1. Primary result (declared before the tables)

Brier score of approximate LVP at Madrid-Barajas (LEMD) for the next night (00-12 UTC),
issued at 07:40 UTC the day before from the 00 UTC IFS ENS and GEFS runs, October-March of the
test seasons 2022-23 ... autumn 2026, level L1 (joint ridge logistic, 8 physical predictors
declared in advance, trained with six fog-prone Spanish airports and a local LVP layer)
against walk-forward climatology (C) and conditional persistence (P). Success: both paired
differences below 0 with 95 % block-bootstrap intervals **and** BSS >= 0.05 against the better
reference.

**Test result (G4): success by the declared rule.** On 790 cases (53 LVP nights, 117 weekly
blocks) L1 has a Brier score of 0.0508 against 0.0612 for C and 0.0609 for P: BSS **+0.169
[+0.081, +0.240]** against C and **+0.164 [+0.089, +0.227]** against P (the better reference);
paired Brier differences L1 - C -0.0104 [-0.0168, -0.0042] and L1 - P -0.0100 [-0.0153, -0.0046].
L1 beats both references in each of the 5 test seasons (the last one, autumn 2026, has 61 cases
and 2 LVP nights). 28-day blocks (sensitivity): BSS vs C +0.169 [+0.090, +0.232], L1 - C
-0.0104 [-0.0173, -0.0045], L1 - P -0.0100 [-0.0163, -0.0044]. C and P are tied (C - P +0.0004
[-0.0025, +0.0035]).

**Which system the panel serves.** The panel serves **L1**: it is the level with the verdict of the
declared rule, it is the simplest of the candidates (eight predictors, one joint ridge logistic), and on the
primary scope its interval is narrower than that of the delivered system (BSS vs C [+0.081, +0.240], width
0.159, against [+0.081, +0.299], width 0.218 for X-I4-hgb; vs P [+0.089, +0.227] against [+0.094, +0.276];
`results/phase3/metrics.csv`). **X-I4-hgb remains published as the delivered system** (the validation
minimum of section 7; its BSS vs C is +0.200, a secondary result without a verdict of its own); nothing in
the phase-3 numbers or in its choice is changed by what the panel serves.

## 2. Problem

Low visibility and low ceiling trigger the Low Visibility Procedures (LVP) at Barajas: fewer
movements per hour, CAT II/III approaches, crews and aircraft certified for them, extra fuel
and alternates. A dispatcher deciding the evening before, or a tower supervisor planning the
first morning wave, has the TAF (categorical, PROB30/40 at best) and no calibrated probability
one day ahead. None of the open global ensembles archived for this project (IFS ENS, GEFS,
AIFS) carries visibility or low cloud; GEFS has a cloud-ceiling diagnostic. The question is
whether a statistical layer on near-surface humidity, wind, stability, cloud and the GEFS
ceiling turns them into a useful LVP probability, and whether it beats what the observation
already says.

## 3. Events

A **night** is the window 00:00-12:00 UTC of a day; it has the event when at least one
METAR/SPECI of the window meets the definition (exact rules: `docs/phase3_protocol.md`,
section 2). Nights with fewer than 10 of the 12 hours reported are dropped.

| Event | Definition (per report) | Airport |
|---|---|---|
| LVP_MD (primary) | lowest RVR <= 700 m, or visibility < 800 m without RVR groups, or ceiling < 300 ft (ENAIRE AIP AD 2 LEMD) | LEMD |
| LVP_MG | lowest RVR <= 550 m, or visibility <= 800 m without RVR groups (AIP AD 2 LEMG) | LEMG |
| V1500 / V800 / V550 | visibility < 1500 / 800 / 550 m | all |

The METAR cannot show the threshold ceilometers or the tower's decision, so this is always
an **approximate** LVP.

Counts of usable nights with the event, 2020-10-16 onwards (T0 audit, not the modelling script:
`scripts/audit_phase3.py nights`, `results/phase3/audit_night_summary_open.csv`). LEMD and LEMG are counted **only up to
2022-06-30**: their later nights are the closed test set.

| Airport | span | V1500 | V800 | V550 | LVP | of which Oct-Mar (V1500 / LVP) |
|---|---|---|---|---|---|---|
| LEMD | to 2022-06-30 | 24 | 14 | 11 | 24 | 23 / 23 |
| LEMG | to 2022-06-30 | 18 | 16 | 14 | 12 | 15 / 11 |
| LEDA Lleida | to 2026-11-30 | 299 | 273 | 268 | - | 272 |
| LEVD Valladolid | to 2026-11-30 | 287 | 248 | 234 | - | 251 |
| LEJR Jerez | to 2026-11-30 | 214 | 147 | 132 | - | 171 |
| LEZG Zaragoza | to 2026-11-30 | 130 | 107 | 97 | - | 128 |
| LEZL Sevilla | to 2026-11-30 | 109 | 90 | 82 | - | 103 |
| LEGR Granada | to 2026-11-30 | 98 | 85 | 82 | - | 88 |

Fog at Barajas is mostly **onset** fog: of the 24 open LVP nights, 19 had no LVP the night
before; P(LVP | LVP the night before) = 0.21 against 0.032 without (open seasons; same audit).

## 4. Data

- **Truth:** METAR/SPECI from the Iowa Environmental Mesonet archive (genuine METAR from
  2011-12-20; the reconstructed ISD reports before that are not used). Climatology and
  persistence use every night from 2012.
- **Training airports:** LEDA, LEVD, LEJR, LEZG, LEZL, LEGR, chosen before any modelling by an
  observation-only rule (more V1500 nights than LEMD, >= 95 % of the night hours reported, valley
  or basin radiation fog, inside the archive chunks read for LEMD/LEMG). The candidate table
  (T0 audit, `results/phase3/candidates.csv`) recounts every candidate; LEMD/LEMG only on the
  open seasons (the plan's counts for them included the closed seasons, protocol section 6b).
- **Forecasts:** 00 UTC runs of IFS ENS (51 members, from 2020-10-15) and GEFS (31 members, from
  2020-10-01) from the dynamical.org archives, nearest grid point, leads 0-78 h:
  T2m, Td2m, T850, 10-m wind (IFS; its total cloud is missing in the archive from 2024-04 to
  2025-11 and is not used); RH2m, T2m, total cloud, cloud ceiling, downward
  long wave, precipitable water, MSLP, surface pressure, 10-m wind (GEFS). **No visibility and no
  low cloud** in any of them. AIFS is extracted for `awr.live` only (its archive starts
  inside the closed test period, so it is not scored).
- **GEFS ceiling:** a height above mean sea level, ~20 000 m when there is no ceiling; its minimum
  sits on the model ground (T0 audit of every sixth month file, `results/phase3/audit_gefs_ceiling.csv`;
  LEMD/LEMG months before 2022-07 only). It is converted to height above the model ground. A
  ceiling below 300 ft above ground is rare in GEFS (0.11 % of member-leads at LEMD).
- **TAF:** no free historical TAF archive was reachable (IEM serves US TAFs only; Ogimet has no
  scripted TAF access), so the TAF comparison of the plan is not made.

## 5. Method

Full design: `docs/phase3_protocol.md`. In short:

- **Cases:** airport x 00 UTC run x target night; night N1 (leads 24-36 h, primary), N2 (48-60 h);
  issued 07:40 UTC (observations to 07:00) or 18:00 UTC (to 17:30).
- **References:** C (walk-forward monthly climatology from 2012), P (conditional persistence on
  the night already observed), C+ (calendar logistic), P+ (logistic on the observations),
  L0 (fixed rule: share of members with RH2m >= 95 % and wind <= 3 m/s during the night).
- **Levels:** L1 (ridge logistic, 8 declared physical predictors, trained jointly on 8 airports
  with an intercept per airport; primary), L1-local, L1+obs, L1c (all 32 ensemble predictors used),
  L2 (gradient boosting), L3 (small neural network, 5 seeds), L4 (pool of L1c, L2, L3).
- **Nested visibility events:** p(V1500) >= p(V800) >= p(V550) by construction; the LVP of each
  target airport comes from a 3-parameter local layer on logit p(V800) and the GEFS low-ceiling
  share, fitted only at that airport on out-of-season predictions.
- **Walk-forward by fog season** (July-June): test 2022-23 ... autumn 2026, validation the season
  before, training every earlier season, at every airport. Hyper-parameters on validation only.
- **Closed test labels:** the LEMD/LEMG METAR files are split at 2022-07-01 and development code
  opens only the open part (checked again before every score; tested by making the closed part
  unreadable). Every fit is purged of the cases within 3 days of a held-out season.
- **Exploration on development data:** besides the declared levels, 40 more systems were tried
  on the training airports (feature sets, IFS-only / GEFS-only, boosting and the network on other
  feature sets, airport subsets, means of levels, isotonic recalibration, both issue times). The
  delivered system is the one with the lowest mean validation log-score; the primary result is
  still L1.

## 6. Test results (G4)

Single final run, test seasons 2022-23 ... autumn 2026, walk-forward refit on every season
before each test season at the eight airports (`refit_variant` all-seasons, chosen on
development), night N1 issued 07:40 UTC unless stated. 95 % block bootstrap with 7-day blocks.
Scopes "train-airports" are **labels already seen in development** (the devA folds scored them);
the held-out evaluation is LEMD and LEMG only.

**Primary scope, LEMD approximate LVP, October-March** (790 cases, 53 LVP nights, 117 blocks;
`readme_tables.md`):

| System | Brier | BSS vs C [95 %] | BSS vs P [95 %] | ROC area |
|---|---|---|---|---|
| C (climatology) | 0.0612 | 0 | -0.006 [-0.056, +0.042] | 0.681 |
| P (persistence) | 0.0609 | +0.006 [-0.044, +0.053] | 0 | 0.694 |
| C+ (calendar logistic) | 0.0610 | +0.003 [-0.013, +0.018] | -0.003 [-0.057, +0.049] | 0.690 |
| P+ (observations at 07:00 only) | 0.0611 | +0.001 [-0.043, +0.042] | -0.005 [-0.046, +0.035] | 0.736 |
| **L1 (primary)** | **0.0508** | **+0.169 [+0.081, +0.240]** | **+0.164 [+0.089, +0.227]** | 0.863 |
| L1-local (LEMD only) | 0.0558 | +0.089 [+0.022, +0.140] | +0.084 [+0.012, +0.152] | 0.808 |
| L1+obs | 0.0516 | +0.157 [+0.062, +0.237] | +0.152 [+0.079, +0.211] | 0.858 |
| L1c (all predictors) | 0.0503 | +0.178 [+0.092, +0.248] | +0.173 [+0.100, +0.232] | 0.858 |
| L2 (boosting) | 0.0494 | +0.194 [+0.080, +0.284] | +0.189 [+0.086, +0.273] | 0.870 |
| L3 (network) | 0.0489 | +0.202 [+0.093, +0.286] | +0.197 [+0.093, +0.274] | 0.876 |
| L4w / L4m (pools) | 0.0491 / 0.0489 | +0.197 [+0.097, +0.282] / +0.201 [+0.103, +0.280] | +0.192 / +0.196 | 0.876 / 0.877 |
| L1-ifs | 0.0505 | +0.175 [+0.086, +0.242] | +0.170 [+0.098, +0.228] | 0.866 |
| L1-gefs | 0.0567 | +0.074 [+0.026, +0.113] | +0.068 [+0.008, +0.127] | 0.807 |
| X-I4-hgb (delivered, secondary) | 0.0490 | +0.200 [+0.081, +0.299] | +0.196 [+0.094, +0.276] | 0.878 |

- **Secondary pairs** (Brier differences, Benjamini-Hochberg q over the enumerated family,
  `bh_family.csv`): pooling the airports helps (L1 - L1-local -0.0049 [-0.0092, -0.0010], q 0.035);
  IFS carries more than GEFS (L1-ifs - L1-gefs -0.0062 [-0.0107, -0.0020], q 0.008); L1 beats the
  calendar logistic (L1 - C+ -0.0102 [-0.0169, -0.0037], q 0.007). The flexible levels are not
  distinguishable from L1c (L2 - L1c -0.0010 [-0.0042, +0.0025]; L3 - L1c -0.0015 [-0.0038,
  +0.0009]; L4w - L1c -0.0012 [-0.0031, +0.0007]; L4m - L1c -0.0014 [-0.0032, +0.0005]), nor L1c
  from L1 (-0.0005 [-0.0027, +0.0013]).
- **Delivered system** X-I4-hgb (the validation minimum among 49 systems, a secondary result):
  BSS +0.200 [+0.081, +0.299] vs C; its interval overlaps L1's.
- **What the observation gives (Q3).** At 07:40 the observation-only model P+ has no skill at
  LEMD (+0.001 vs C). At the evening issue (observations to 17:30) P+ is +0.029 [-0.009, +0.059]
  vs C and the ensemble adds to it: L1+obs - P+ -0.0082 [-0.0134, -0.0032] (q 0.006); L1+obs
  +0.164 [+0.072, +0.234], L1 +0.169 [+0.081, +0.240].
- **Other LEMD scopes (N1, morning):** "two consecutive reports" (41 nights) L1 +0.163 [+0.068,
  +0.228] vs C; onset nights only (no LVP the night before, 738 cases, 42 nights) L1 +0.155
  [+0.077, +0.222], P +0.001; night N2 (leads 48-60 h) L1 +0.147 [+0.056, +0.223] vs C. Visibility
  alone is weaker: V800 (31 nights) L1 +0.102 [-0.044, +0.200], V1500 (40 nights) +0.088 [-0.056,
  +0.191], both intervals across 0.
- **Málaga (LEMG), approximate LVP all year** (1614 cases, 20 LVP nights, 231 blocks, reportable):
  **no level has skill with an interval above 0.** C and P are tied (P +0.000 [-0.001, +0.003]); L1
  +0.003 [-0.006, +0.008], L2 +0.007 [-0.012, +0.021], L3 +0.011 [-0.012, +0.026], L4w +0.010
  [-0.004, +0.021], P+ +0.012 [-0.012, +0.031], delivered X-I4-hgb +0.006 [-0.014, +0.019]. For V800
  at LEMG L1 is **worse** than climatology: -0.099 [-0.206, -0.041]. V550 at LEMG (16 nights) is
  n/r. The model does not transfer to Málaga; why (for instance a different kind of fog than at
  the training airports) is not tested here.
- **Training airports (labels seen in development):** V800 Oct-Mar L1 +0.276 [+0.240, +0.305] vs C,
  delivered X-I4-hgb +0.335 [+0.298, +0.368]; close to the development numbers, as expected for
  labels the development already scored.
- **Economic value** (LEMD LVP, envelope of V(alpha)): L1 0.62, P+ 0.43, C and P 0.29.
- 28-day sensitivity, by-season Brier scores, reliability, ROC/PR, economic value and onset:
  `results/phase3/`; figures `docs/img/phase3_ladder.png`, `phase3_reliability_roc_pr.png`,
  `phase3_headline.png` (winter 2023-24, the test winter with most LVP nights at LEMD),
  `phase3_economic_value.png`.

**Incident after G4 (figures only).** The first `scripts/phase3_figures.py --final` stopped: it
read the 28-day sensitivity and delivered-system rows of `metrics.csv` as duplicates of the main
rows. The figure script (not part of the frozen code) was changed to read the main rows only and
run again; no number changed. The protocol file is left as it was frozen.

**Reading.** The declared result holds: from the 00 UTC run, a small logistic layer on ensemble
humidity, wind, stability, cloud and the GEFS ceiling gives a next-night LVP probability at
Barajas clearly better than climatology and persistence, which are no better than each other.
The skill is smaller than in development at the training airports (+0.17 against +0.28 there),
the intervals are wide (53 events), and none of it extends to Málaga.

## 7. Development results

All numbers below are **development** numbers (`results/phase3/dev_tables.md`,
`dev_explore.csv`, `experiments.csv`); the test seasons of LEMD/LEMG are still closed. 95 %
intervals: block bootstrap with 7-day blocks (amendment A1, a design decision of the coordinator
before the freeze); 28-day blocks are a sensitivity (`experiments.csv`, set `sensitivity`). The
lag-14 autocorrelation of the daily L1 - C Brier difference is 0.20, reported only.

**devA - six training airports, walk-forward test seasons 2022-23 ... autumn 2026, V800,
October-March, night N1, issue 07:40 UTC** (4720 cases, 591 nights with visibility < 800 m,
117 blocks). BSS against climatology C [95 %]:

| System | BSS vs C | BSS vs P |
|---|---|---|
| P (persistence) | +0.023 [-0.005, +0.056] | 0 |
| P+ (observations only) | +0.085 [+0.045, +0.127] | +0.063 [+0.037, +0.090] |
| **L1 (primary model)** | **+0.276 [+0.240, +0.307]** | **+0.259 [+0.223, +0.291]** |
| L1c (all predictors) | +0.295 [+0.257, +0.328] | +0.278 [+0.244, +0.310] |
| L2 (boosting) | +0.305 [+0.269, +0.338] | +0.288 [+0.254, +0.321] |
| L3 (network) | +0.285 [+0.240, +0.325] | +0.268 [+0.226, +0.307] |
| L4w (weighted pool) | +0.312 [+0.274, +0.346] | +0.296 [+0.261, +0.329] |
| L1-ifs / L1-gefs | +0.281 [+0.241, +0.313] / +0.161 [+0.133, +0.188] | |
| X-I4-hgb (delivered, see below; nominal interval) | +0.333 [+0.294, +0.366] | |

The ensemble layer is far better than both references at the training airports; IFS carries
most of the skill (L1-ifs - L1-gefs = -0.012 [-0.016, -0.008] in Brier score). The more flexible
levels add little to L1c: L2 - L1c -0.0010 [-0.0026, +0.0007]; L4w - L1c -0.0017 [-0.0029,
-0.0005]. Night N2 (leads 48-60 h): L1 +0.264 [+0.229, +0.294]. Evening issue (observations to
17:30): P+ +0.158 [+0.116, +0.201] and L1+obs +0.327 [+0.285, +0.366]; the ensemble adds to the
observations (L1+obs - P+ = -0.017 [-0.020, -0.013]).

**devB - LEMD, approximate LVP, October-March of the two open winters 2020-22, cross-season (not
walk-forward)**: 348 cases, 23 LVP nights, 51 weekly blocks, so reportable by the n/r rule with
7-day blocks (with 28-day blocks it would have 14 blocks and be n/r). A first look only, since it
is cross-season and rests on 23 nights: L1 +0.081 [+0.024, +0.160] vs C and +0.078 [+0.016,
+0.149] vs P (28-day sensitivity: [+0.040, +0.115] and [+0.011, +0.131]); L1c +0.106, L2 +0.203,
L3 +0.024, L4w +0.123, L1+obs +0.171. At LEMG (all year, 12 LVP nights, n/r) the evidence is
insufficient to say anything: L1 -0.008 [-0.072, +0.010], the other levels between -0.011 and
+0.005.

**Checks.** Shuffled training labels: L1 -0.132 vs C (skill gone); labels one year earlier:
-0.029; target shifted by one day: +0.078 [+0.051, +0.105] (skill drops but does not vanish; the
cause is not tested). Refit on
the seasons after IFS cycle 48r1 only: no gain (L1post - L1 = +0.00004 [-0.0007, +0.0008] in
Brier score, V800 all year, folds 2025-26), so the final run trains on every season. GEFS-only with ten airports: +0.153, below
the pooled L1.

**Selection (honest note on the number of tries).** 52 systems were tried in development (the
12 protocol levels and 40 explored ones: 12 extra feature sets / model families, 8 airport
subsets, 5 means of levels, 15 isotonic recalibrations; the observation-based ones at both
issues), 49 of them eligible. By the declared rule (lowest mean validation log-score over the
validation seasons 2022-23 ... 2025-26, folds A2023-A2026) the delivered system is **X-I4-hgb**,
gradient boosting on every ensemble predictor plus the 07:00 observations (0.4327; next L4w
0.4406, mean of L1c and L2 0.4428, L2 0.4441; L1 0.4758). Choosing the minimum of 49 makes its
validation score optimistic, and the intervals of the explored systems are nominal
(not adjusted for the 52 tries); its test score at G4 is reported as a secondary result, and the
primary result remains L1, declared before any of this. Leaving out one training airport or
training on three changes L1 little on devA (BSS vs C +0.263 ... +0.277) but always worsens its
validation score; isotonic recalibration never helped.

Figures: `docs/img/phase3_dev_ladder.png`, `phase3_dev_reliability_roc_pr_devA.png`,
`phase3_dev_reliability_roc_pr_devB.png`, `phase3_dev_headline_LEMD_2021.png`,
`phase3_dev_economic_value_devA.png` (all marked DEVELOPMENT).

## 8. Limitations

- **Approximate LVP:** METAR visibility, RVR and ceiling, not the tower's decision nor the
  threshold ceilometers; one report is enough to flag a night ("two consecutive reports" is the
  sensitivity).
- **No native visibility or low cloud** in the archived ensembles; the 0.25 deg grid cell is not
  the runway. A mesoscale model or the native visibility of the Open-Meteo collector (from winter
  2027-28) would be the next step.
- **Training with other airports:** they share nights and synoptic situations with the targets,
  so the closure of the test set is of labels, not of dates. Automatic sensors (AUTO) report at
  several training airports at night.
- **Small samples:** 53 test LVP nights at LEMD (intervals of about +-0.08 in BSS) and 20 at LEMG;
  LVP_MG and V550 at LEMG are at or below the limit of what can be verified.
- **No transfer to Málaga:** at LEMG no level beats the references and L1 is worse than
  climatology for V800; the product is for Barajas.
- **Exposure before the freeze:** aggregate counts of the test seasons were seen while the design
  was written (protocol, section 6b).
- **No 12 UTC run** in the archive: the evening issue uses the 00 UTC run.
- **No TAF comparison** (no free archive).

## 9. How to run

```
~/.venvs/awr/bin/python -m awr.sources.dynamical_fog extract --job J1 ... J9   # predictors (resumable)
~/.venvs/awr/bin/python scripts/audit_phase3.py nights|candidates|ceiling|taf  # audit T0
~/.venvs/awr/bin/python scripts/phase3_fog.py                                  # development
~/.venvs/awr/bin/python scripts/phase3_figures.py                              # development figures
~/.venvs/awr/bin/python scripts/phase3_fog.py --freeze                         # after review (G1-G3)
~/.venvs/awr/bin/python scripts/phase3_fog.py --final                          # G4, once
~/.venvs/awr/bin/python scripts/phase3_figures.py --final
```

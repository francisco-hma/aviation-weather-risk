# Phase 3 protocol (frozen design): low visibility, fog and approximate LVP

**Version:** `phase3-protocol-v1 (2026-12-01)` with **amendment A1 (2026-12-01, after the first
G1-G3 review, before any freeze)**: bootstrap blocks, information seen from the closed period,
custody of the split, caches, ensemble publication times, G4 checks, verdict rule (marked "A1"
below), and **amendment A2 (2026-12-01, after the second G1-G3 review, before any freeze)**: one
guard for every read of the closed period, digests checked before every read or unpickling,
evidence sealed when written, choices re-derived from their rules, 1000 bootstrap draws fixed at
G4, the opening of the test recorded before its first read (marked "A2"). Its SHA-256 is written into `results/phase3/dev_choices.json` with the SHA-256 of every
file the phase-3 numbers depend on, and, at the freeze, into `results/phase3/frozen_choices.json`
(with a UTC timestamp, the hashes of the development evidence and the library versions).
`scripts/phase3_fog.py --final` validates `frozen_choices.json` inside `final`, before it builds
any feature or reads any label (section 10).

**Status:** written before any final run; not frozen. No code of the phase-3 pipeline reads the
LEMD/LEMG reports from 2022-07-01 on in development (section 6), **but aggregate counts of those
seasons were read by people before and while this design was written** (section 6b). The
development numbers quoted in
`docs/fog.md` (draft) come from the development mode only. Plan of reference:
`phase3-plan.md` (working notes, outside the repository) with its amendment of 2026-12-01
(levels L2/L3/L4). Every change of the plan is in the deviation log (section 11).

## 1. Question and primary result

Can a calibrated probability of approximate LVP at Madrid-Barajas for the next night (N1,
00-12 UTC of day R+1), issued at 07:40 UTC of day R from the 00 UTC IFS ENS and GEFS runs,
beat walk-forward climatology (C) **and** conditional persistence (P)?

**Primary result:** Brier score of LVP_MD, night N1, morning issue, nights of October to
March of the test seasons (2022-23, 2023-24, 2024-25, 2025-26 and July-November 2026),
level **L1** (joint ridge logistic with the 8 core predictors, plus its local LVP layer),
against C and against P, on identical cases.

- **Success:** both paired differences L1 - C and L1 - P have their whole 95 % block-bootstrap
  interval below 0 **and** BSS against the better of C and P is >= 0.05 (design choice of the
  plan, to be validated by Francisco at G1).
- **Partial success**, published with that name: (a) beats C but not P ("the model does
  not add to what the observation already says"); (b) a higher AUC than the references
  with interval but no Brier improvement (A1: ROC area of L1 minus that of C and of P, both with
  the lower end of the 7-day block-bootstrap interval above 0, while the Brier differences are
  not both below 0; `phase3_fog.auc_diff`).
- **Order (A1):** n/r (section 7) first, then success, partial (a), partial (b), negative.
- **Negative but publishable:** if L1 does not beat C, it is published as such, with
  reliability, ROC/PR and what would be needed.

**Secondary questions** (Benjamini-Hochberg over their Diebold-Mariano p-values, one family
fixed here: every reportable secondary pair of `SECONDARY_PAIRS` in `scripts/phase3_fog.py`
in every scope):

| # | Question | Contrast |
|---|---|---|
| Q2 | Does training with more airports help? | L1 - L1-local, at LEMD and at LEMG |
| Q3 | Does the ensemble add to the observation? | L1+obs - P+, evening issue (18:00 UTC) |
| Q4 | Does non-linearity help with the same information? | L2 - L1c, L3 - L1c (and beyond the seed spread of L3); L4w/L4m - L1c |
| Q5 | Which model informs more? | L1-ifs - L1-gefs, same cases |
| - | More predictors? | L1c - L1 |
| - | Other events | V1500, V800, V550 at both airports; LVP_MG (all year); N2 (48-60 h) |
| - | Truth sensitivity | "two consecutive reports" events; onset nights (no event the night before) |

## 2. Events (per night, from METAR/SPECI)

A night is the window [D 00:00, D 12:00) UTC. It has the event when **at least one** report
of the window meets the definition. A night is **usable** when at least 10 of its 12 UTC hours
have a report carrying a visibility group (the "80 % of the expected reports" rule of the plan,
counted per hour so that airports with hourly reports are treated like half-hourly ones);
unusable nights are dropped for every system.

| Event | Per report | Where |
|---|---|---|
| LVP_MD | lowest RVR <= 700 m, **or** visibility < 800 m in a report without RVR groups, **or** ceiling (lowest BKN/OVC/VV) < 300 ft | LEMD |
| LVP_MG | lowest RVR <= 550 m, **or** visibility <= 800 m in a report without RVR groups | LEMG |
| V1500 / V800 / V550 | prevailing visibility < 1500 / 800 / 550 m | all airports |

Thresholds: ENAIRE AIP AD 2 LEMD / LEMG, LVP sections, AIRAC AMDT 11/26 (`docs/sources_phase3.md`,
section 1). Parsing: `awr.fog.parse_reports` (TREND and RMK cut first; agrees with the G0 audit
parser on 99.995 % of a 20 000-report sample of LEMD; the one disagreement is a malformed report
with the weather group before the visibility). Always called "approximate LVP".

Scope of the primary result: LEMD, October-March. LEMG is verified all year.

## 3. Cases, issue times, information sets

- Run: 00 UTC of day R (IFS ENS 51 members, GEFS 31). Issue: **morning** 07:40 UTC of R
  (observations up to 07:00 inclusive) - primary; **evening** 18:00 UTC (observations up to
  17:30) - Q3. Night N1 = R+1 (leads 24-36 h); N2 = R+2 (48-60 h).
- Airports, IFS+GEFS configuration (primary): LEMD, LEMG + LEDA, LEVD, LEJR, LEZG, LEZL, LEGR
  (plan selection rule, observation counts only). GEFS-only variant adds LEVT and LEPP.
- **Ensemble publication (A1).** A run is used only if it is published by the issue time. Nominal
  publication of the 00 UTC runs: IFS ENS 07:40 UTC, GEFS 06:00 UTC (`awr.fog.ENS_AVAILABLE_H`),
  so both serve the 07:40 and the 18:00 issues. The check is made case by case when the case table
  is built (`fog_pipeline.build_case_table`, columns `ifs_available` / `gefs_available`); a run
  published after the issue time leaves the case without that ensemble, so the case is not usable
  for any system (tested with a synthetic late run). The archive keeps no publication times, so
  real delays cannot be replayed: on a day with a late run, the operational system (`awr.live`)
  issues from the latest published 00 UTC run (one day older) or not at all - a choice of the live
  tool, not of this verification.
- **Same cases for every system**: usable night, both ensembles present (>= half of the members),
  all core predictors finite, >= 90 % of the I3 predictors finite (`fog_pipeline.usable`).

Ensemble predictors (`awr.fog.ensemble_night_features`), per member then across members; for
night k with first lead L = 24 k: window W = [L-6, L+12] h, night N = [L, L+12] h, dusk =
{L-6, L-3} h (18, 21 UTC), pre-dawn = {L+3, L+6, L+9} h, afternoon = L-9 h (15 UTC).

| Name | Definition | Models |
|---|---|---|
| `rhmax` (+`_sd`) | max RH2m over W (IFS: Magnus from T2m, Td2m; GEFS: native) | IFS, GEFS |
| `tddmin` (+`_sd`) | min T2m - Td2m over W (GEFS Td from RH by Magnus) | IFS, GEFS |
| `l0` | member share with RH2m >= 95 % and 10-m wind <= 3 m/s at the same lead, some lead of N | IFS, GEFS |
| `rh95` | member share with rhmax >= 95 % | IFS, GEFS |
| `wspd` (+`_sd`), `u`, `v` | mean 10-m wind over W | IFS, GEFS |
| `inv850` | max over W of T850 - T2m | IFS |
| `tcc_dusk`, `tcc_night` | mean total cloud cover at dusk / pre-dawn | GEFS (IFS computed but not used: archive gap, section 11) |
| `cool` | T2m(18 UTC) - min T2m over N | IFS, GEFS |
| `xover` | min T2m over N - Td2m(15 UTC) (cross-over temperature) | IFS, GEFS |
| `ceil300` | member share with ceiling < 300 ft above the model ground at some lead of N | GEFS |
| `l0g` | member share with `l0` or `ceil300` | GEFS |
| `lwdef` | mean at dusk of sigma T2m^4 - downward long wave (W m-2) | GEFS |
| `pw`, `mslp` | mean precipitable water, MSLP over W | GEFS |

GEFS ceiling: `geopotential_height_cloud_ceiling` is a height **above mean sea level**; with
no ceiling it holds ~20 000 m (audit T0, `results/phase3/audit_gefs_ceiling.csv`). It is put
above the model ground with the hypsometric height of the model surface from surface pressure
and MSLP (`awr.fog.model_surface_height`).

Information sets:

- I0: day-of-year sin/cos and astronomical night length of the target night; airport (one-hot
  intercepts, or an embedding in L3).
- Observation (I1 additions; `awr.fog.obs_state`, only reports at or before the cut-off): V1500
  and V550 among the reports of night R up to the cut-off; log10 minimum visibility of the last
  12 h; T - Td, wind (kt) and log10 ceiling (5000 ft cap) of the last report (missing if > 3 h
  old); hours since the last report with visibility < 1000 m (72 h cap). Missing values are
  imputed with the training mean.
- I2 core (8, fixed): IFS `rhmax`, GEFS `rhmax`, IFS `l0`, GEFS `l0`, `wspd` = mean of the IFS
  and GEFS ensemble-mean wind speed, IFS `inv850`, GEFS `ceil300`, `tcc_dusk` = GEFS dusk cloud cover
  (IFS cloud cover has a 20-month archive gap, section 11).
- I3: I0 + every ensemble predictor of the table used by the models (32: the two IFS cloud-cover
  predictors are left out, section 11).
- Member shares enter the models as smoothed logits, logit((k + 0.5) / (n + 1)).

## 4. Levels (`awr.fog_pipeline.LEVELS`)

| Level | Method | Information |
|---|---|---|
| C | walk-forward climatology: event frequency of the calendar month over every usable night from 2012-01-01 to the start of the target night's season (growing window), and never a night not yet complete at the issue time (`awr.fog.available_until`: the 07:40 issue of run R knows the nights before R, the 18:00 issue also night R; with the calendar-month history this cannot bind for N1/N2 - the nights not yet complete are in June, the targets next to the boundary in July - and is enforced in code anyway) | METAR |
| P | conditional persistence: P(event on R+k \| state on R, month), same history with the same issue-time limit on the target nights of the history pairs; state = the latest observations, i.e. the event among the reports of night R up to the cut-off (morning: 00-07 UTC; evening: whole night); falls back to C with < 10 history pairs in the cell | METAR |
| C+ | nested ridge logistic, calendar and airport | I0 |
| P+ | nested ridge logistic with observations | I0 + obs |
| L0 | fixed rule: `L0_pool` = share of the 82 IFS+GEFS members meeting the L0 rule (RH2m >= 95 %, wind <= 3 m/s, some lead of the night); `L0_gefs` = GEFS share with L0 rule or ceiling < 300 ft. Not fitted; judged mainly by discrimination | ensemble |
| **L1** | **nested ridge logistic, joint over airports with airport intercepts** | **I0 + core** |
| L1-local | the same, one model per airport | I0 + core |
| L1+obs | L1 with observations | I0 + core + obs |
| L1c | nested ridge logistic | I3 |
| L2 | gradient boosting (scikit-learn `HistGradientBoostingClassifier`, depth <= 3, trees by early stopping on validation) | I3 |
| L3 | MLP with airport embedding and the three nested heads, 5 seeds averaged, epochs by early stopping on validation | I3 |
| L4w / L4m | linear pool of L1c, L2, L3: weights on the validation season (simplex grid, step 0.05) / equal weights | I3 |
| L1-ifs / L1-gefs | L1 with IFS-only (rhmax, l0, wspd, inv850) or GEFS-only (rhmax, l0, wspd, ceil300, tcc_dusk) core | Q5 |

- **Nested ordinal target:** p(V1500) = s0, p(V800) = p(V1500) s1, p(V550) = p(V800) s2, with s1
  fitted on V1500 nights and s2 on V800 nights; coherence holds by construction (tested).
- **Local LVP layer:** logit p(LVP) = a + b logit p(V800) + c g, g = smoothed logit of GEFS
  `ceil300` (omitted for C+ and P+), fitted only at the target airport on leave-one-season-out
  predictions of the level over the pre-test seasons (the level refitted without that season,
  same hyper-parameters). L4's LVP is the same linear pool of its members' LVP probabilities.
- **Hyper-parameter grids** (at most 12, chosen by the sum over V1500/V800/V550 of the mean
  log-score on the validation season, models trained on the training seasons): ridge penalty
  {1e-4, 3e-4, 1e-3, 3e-3, 1e-2, 3e-2, 0.1, 0.3, 1}; boosting depth {2, 3} x learning rate
  {0.03, 0.1} x L2 {0, 1}, min. 40 per leaf, <= 400 trees; MLP hidden {8, 16, 32} x weight decay
  {1e-4, 1e-3, 1e-2}, Adam lr 0.01 full batch, patience 30, <= 400 epochs. Then refit on training +
  validation, applied to the test season. No resampling or class weights.
- Training on the whole year; verification in the declared scope.

## 5. Folds

Cases are assigned to seasons by the valid time of their target night. Every fitting set is
**purged** (`awr.fog_pipeline.purge`) of the cases whose span touches a held-out season, the span
running from 3 days before the run day (the observation look-back is 72 h) to 3 days after the
target night (embargo against serially correlated nights): the test season is held out of every
fit (hyper-parameter selection, early stopping, the refit on training + validation, the
out-of-fold fits of the LVP layer), the validation season of the selection fits, the left-out
season of each out-of-fold fit. Tested by corrupting the cases inside the embargo
(`::test_embargo_canary`).

- **Final (G4):** test season S = 2022 ... 2026 (season = 1 July - 30 June; 2026 = July-November
  2026), validation S - 1, training every earlier season from 2020-21, every airport of the
  configuration. Training and validation rows are strictly before the test season at **every**
  airport (`fog_pipeline.check_fold`; tested by corrupting the test season and later at every
  airport: predictions unchanged).
- **Development A (devA):** the same folds, scored only at the six training airports (V events).
- **Development B (devB):** LEMD/LEMG on the open seasons 2020-21 and 2021-22: test season s,
  validation 2022-23 (training airports only), training every other open row. Not walk-forward
  (later seasons of the training airports are used); no airport contributes any night of season s.

## 6. Closed test labels

**One guard for the closed period (A2).** Every reader that can return anything dated from
2022-07-01 on (METAR files, parsed reports, ensemble month files and features, the case table,
the input manifest, the audits) runs in final mode only after the single check
`awr.fog.require_g4`, before it resolves a path or opens a file. It needs a `G4Authorization`,
which only `awr.fog.authorize_g4` makes, from the frozen choices and the record
`results/phase3/test_opened.json` that names them by SHA-256; `--final` writes that record after
validating the freeze and before its first read (section 10). Both files are checked again at every
use. The common METAR reader is `awr.fog.metar_path` / `read_metar`.

**Custody of the split (A1, A2).** `scripts/phase3_fog.py --partition` splits the METAR files of LEMD
and LEMG at 2022-07-01 into an open and a closed partition (`DATA_DIR/phase3/metar_split/`, with a
record of row counts and SHA-256). It decides on the `valid` column only and copies the other
columns as opaque record batches (nothing parsed or counted). A2: a repeat is refused, before the
mixed source is decoded, while any trace of an earlier split exists (record, either partition, or
an entry of `metar_split/custody_log.jsonl`); only `--repartition REASON` (at least 10 non-blank
characters) allows it, and every split is appended to the custody log. The open partition's
SHA-256 is compared with the custody record before every read (A1 compared the row count only). The partitions in use were made on 2026-12-01 by the first version of that command,
which loaded the whole table into memory before filtering it (no parsing, no counting; the record
of that run has no creation time). Without `--final`, `awr.fog.read_metar` opens only the open
partition (after checking from the source's directory entry that the partition is current),
filters and checks the dates again, and the development manifest hashes only the open partitions:
development code never opens the source files or the closed partitions (tested by making them
unreadable).

**Caches (A1, A2).** Parsed reports are cached in one directory per mode (`reports_dev`,
`reports_final`) with a provenance record (mode, source file and fingerprint, digest of the parser
code, last date, SHA-256) checked **before** the cache is opened; a development cache of LEMD/LEMG
must certify a last date before 2022-07-01. Ensemble predictors are cached per mode with a record
(mode, model, digest of the transformation code, SHA-256 of the cache) checked before the cache is
opened (A2; any difference rebuilds it from the month files); in development the LEMD/LEMG month
files from 2022-07 on are left out by name before anything is opened and the target airports' rows
stop on 2022-06-30. Fold results are cached per mode (`fold_cache/dev`, `fold_cache/final`) with a
record (mode, key, fold, levels, host, library versions, time, SHA-256) checked before the pickle
is opened; the run manifests list every fold used with the SHA-256 of its pickle (A2). A result
computed elsewhere enters only through `import_fold` (A2): its manifest must, before the pickle is
opened, be a development manifest of this fold (name, training / validation / test seasons,
levels, night, issues, airports, LVP flag), carry the content key computed locally from the case
table and the current code, and give the pickle's SHA-256; after loading, the predictions must lie
in the fold's test seasons, airports and issues, with no closed LEMD/LEMG night. Host, environment
and both digests are recorded.

**Audits (A1, A2).** `scripts/audit_phase3.py` reads LEMD/LEMG through the common reader (the
verified open partition) and applies the date cut itself; its `--include-closed` options need the
G4 authorization (validated freeze and `test_opened.json`) and stop before opening any file
otherwise. The candidate audit never requests a target airport from IEM (its request would end on
2022-07-01 anyway) and cuts every station to its period before any report is parsed.

Night tables of LEMD/LEMG stop on 2022-06-30; `awr.fog.assert_closed` checks the case table and
every prediction table before scoring. Tests: `tests/test_fog.py::test_development_never_opens_the_closed_target_labels`,
`::test_assert_closed_and_case_table_guard`, `::test_final_cli_refuses_before_reading_anything`,
`::test_final_validates_frozen_choices_first`, `::test_freeze_is_bound_to_the_code_that_made_the_evidence`.
Any hand check or audit sample made by the pipeline is drawn from development-period data only
(the T0 add-on counts LEMD/LEMG on the open seasons). Tests that fail before reading: 
`::test_audit_reads_only_the_open_partition_and_needs_g4_for_more`,
`::test_report_cache_provenance_is_checked_before_reading`,
`::test_fold_cache_checks_provenance_before_unpickling`,
`::test_development_never_opens_target_forecasts_of_closed_months`,
`::test_late_ensemble_publication_removes_the_case`, and (A2)
`::test_closed_period_readers_need_the_g4_authorization` (MUST A),
`::test_open_partition_digest_is_checked_before_reading` and
`::test_partition_is_done_once_and_a_repeat_needs_custody` (MUST B),
`::test_import_fold_checks_its_manifest_before_unpickling` and
`::test_feature_cache_is_checked_before_reading` (MUST C),
`::test_evidence_is_sealed_when_written`, `::test_choices_must_follow_from_the_evidence_by_their_rules`
and `::test_g4_is_recorded_before_the_first_read_and_cannot_be_repeated` (MUST D).
Consequently the validation seasons from 2022-23 on hold training airports only in development,
and all of them in the final run. Limit (declared): the training airports share nights and
synoptic situations with the targets, so the closure is of labels, not of dates.

## 6b. Information from the closed period seen before the freeze (A1, declared)

The closure above is of the pipeline's code. People saw aggregates of the closed seasons before
and while this design was written, and it cannot be shown that they did not influence it:

- **2026-11-30, coordinator's T0 audit** (`audit_phase3.py metar`, first version, reading the whole
  METAR files of LEMD and LEMG to 2026-11-30) published in `docs/sources_phase3.md`, section 2:
  event days, episodes and hours per event over 2020-10 .. 2026-11 and over the METAR era, event
  days per calendar year 2012-2026 (each year of the test period), and the monthly and diurnal
  distribution of events over the forecast window. The same audit's outputs fed the plan.
- **2026-11-30, the plan** (`phase3-plan.md`, figures marked (†), read-only checks by the
  coordinator on the full files): LVP nights per season including the test seasons (LEMD 15, 9,
  13, 16, 13, 10, 2; LEMG 7, 5, 7, 5, 2, 5, 1), 78 LVP nights at LEMD of which 54 in the test
  seasons, base rates (3.5 % of nights, 6.7 % October-March), the shares of the ceiling and RVR
  criteria, onset nights (62 of 78; 43 of the 54 test nights), P(LVP | LVP the night before) 0.21
  vs 0.029, 12 LVP nights in the AIFS era, 46 LEMG nights and their overlap with the other
  airports, the coverage of the night window (99.9 %).
- **2026-12-01, the builder** read the plan and `docs/sources_phase3.md` before writing this
  protocol and the code.
- **Forecasts of the closed period (no observation):** the first version of the T0 ceiling audit
  (`audit_phase3.py ceiling`) read every sixth GEFS month file of LEMD/LEMG including the months
  from 2022-07 on (ceiling, pressure, temperature; never a METAR); its share of member-leads with a
  ceiling below 300 ft at LEMD (0.08 %) was quoted in the draft. A2 limits the audit to the open
  months (0.11 %); the conversion of the ceiling to height above the model ground, decided from
  that audit, does not change.
- **Hashes of closed-period forecast files:** before A2 the development input manifest hashed the
  bytes of every ensemble month file of LEMD/LEMG, including those from 2022-07 on (a SHA-256 per
  file, no value decoded or used). A2 hashes only the files the guarded reader would open.

What these aggregates could have shaped: the choice of LVP at LEMD as the primary event and of
October-March as its scope (the plan cites the sample of test nights), the expectation that
persistence is a weak reference and the onset scope, the decision not to verify AIFS, the
estimate of ~790 primary nights and of the block count in section 12, and the training-airport
rule (its "nights in common with LEMD" used all seasons in the plan; the T0 add-on recounted it on
open seasons only). What they could not have shaped: they are counts of observations only - no
forecast, no model score and no reference score on a closed season was seen, and no
hyper-parameter, predictor or level was chosen on them (every such choice is made by the
validation rule of section 8 on development data). The primary result's design should therefore
be read as "fixed before any skill on the test seasons was seen", not as "made without knowledge
of the test seasons' event counts".

## 7. Measures and uncertainty

- Brier score; BSS against C and against P (references recomputed on every bootstrap draw);
  logarithmic score with p clipped to [1e-4, 1 - 1e-4]; CORP decomposition (MCB, DSC, UNC) and
  CORP reliability; ROC area; precision-recall curve and average precision (base rate as the
  reference line); relative economic value V(alpha), alpha = 0.01 ... 0.5, rule "protect if p >= alpha"
  and the envelope (`awr.verify.economic_value`).
- **Block bootstrap (A1, coordinator's design decision of 2026-12-01, taken before the freeze):**
  1000 draws (fixed at G4, A2: `--final` refuses any other `--n-boot`), seed 0, of the target night in blocks of **7 days** (same blocks at every airport),
  as in phases 1-6; **28-day blocks as a sensitivity** for the headline scopes (development) and
  the primary scope (final), reported next to the main result and never used for a verdict or a
  choice. Reason: the version-1 rule (14 days, or 28 if the lag-14 autocorrelation of the daily
  L1 - C Brier difference exceeded 0.1; development found 0.20 and so chose 28) would leave the
  primary scope (about 790 nights) with fewer than 30 blocks, i.e. "n/r" by construction. The
  autocorrelation is still computed and reported. Diebold-Mariano with Newey-West lag = 7 days.
  Sign of the difference per season.
- "n/r" (not reportable) with fewer than 20 event nights or 30 blocks; **the rule applies to the
  primary verdict (A1):** if the primary scope is n/r, the verdict is "not reportable" whatever
  the intervals say; with no primary case at all the verdict is "not reportable" before anything is
  indexed (A2).
- **Primary cases (A2):** the rows the primary Brier scores use (every scored system, C, P and the
  label finite) are fixed once; the ROC-area difference of partial (b), the 28-day sensitivity,
  the reliability, ROC/PR, economic-value and by-season tables use exactly those rows.
- **Benjamini-Hochberg family (A1, enumerated):** every reportable paired difference of the main
  scoring (the declared `SECONDARY_PAIRS` and the pairs against C and P that `score_scope` adds
  for every system), in every scope, except the primary pairs L1 - C and L1 - P of the primary
  scope and the sensitivity rows; written out as `bh_family.csv` (final) and
  `dev_bh_family.csv` (development), each contrast with its full identity (set, scope, event,
  label, night, issue, experiment, A, B). Declared difference (A2): in development the pairs
  L1 - C and L1 - P are left out of the family in every scope (there is no primary scope in
  development); in the final run only those of the primary scope are.
- Conditional: season, month, N1/N2, issue, onset nights, "two consecutive reports".

## 8. Choices made on development data only (frozen in `frozen_choices.json`)

| Choice | Rule |
|---|---|
| delivered level (for `awr.live`) | lowest mean validation log-score over the devA folds among L1, L1c, L2, L3, L4w, L4m and the explored systems below (L4w and the isotonic recalibrations scored with the previous fold's weights / calibrator, so not in-sample) |
| L4 method | L4w vs L4m, same rule |
| bootstrap block | 7 days, fixed by amendment A1 (28 days as sensitivity); no longer a development choice |
| refit variant | all seasons vs only seasons after IFS cycle 48r1 (2023-06-27, to be confirmed in T2): the latter is used only if it beats the former with the whole interval below 0 on devA (V800, folds 2025, 2026). A1: if it were chosen, the final folds without any training season after 48r1 (S2022-S2024) keep every season; they are listed in `summary.json` (`refit_fallback_folds`) |

**Exploration (added 2026-12-01, before any result of the full development run; Francisco's
instruction via the coordinator).** On the devA folds only (training airports; the validation
seasons are 2021-22 ... 2025-26, the test seasons of devA are development data too) the following
systems are tried in addition to the protocol levels, all with the same folds, purge, grids and
validation criterion (`scripts/phase3_fog.py`, `VARIANTS`, `SUBSETS`, `MEANS`, `ISO_BASES`):

- feature sets with the logistic model: I2 + cross-over temperature, I2 + radiative cooling
  (`cool`, `lwdef`), I2 + both, I2 + minimum T - Td, I2 + PW and MSLP, I4 = I3 + observations;
- IFS-only and GEFS-only versions of I3 (the I2 ones are L1-ifs / L1-gefs);
- model families on other feature sets: boosting and the network on I2 and on I4;
- training-airport subsets for L1: each airport left out in turn (6), the northern inland
  airports (LEVD, LEDA, LEZG) and the southern ones (LEJR, LEZL, LEGR); the training seasons use
  the subset, the validation season keeps every airport so the validation loss is measured on the
  same cases;
- combinations: equal-weight means of (L1, L2), (L1c, L2), (L2, L3), (L1, L2, L3), (L1c, L2, L3),
  besides L4w / L4m;
- isotonic recalibration (per V event, nesting kept) of L1, L1c, L2, L3 and of every explored
  level, fitted on the validation predictions; its validation loss uses the previous fold's
  calibrator (as L4w uses the previous fold's weights);
- the issue times: the observation-based logistic systems (L1+obs, X-I4) at the morning and the
  evening issue; the four heavier explored systems (boosting and network on I2 and I4) at the
  morning issue only (deviation, section 11). The delivered system is chosen for the morning
  issue. `dev_explore.csv` records for every system the issues tried and whether it was eligible;
  its intervals are nominal 95 % intervals, not adjusted for the number of systems tried.

Every system tried is logged in `results/phase3/experiments.csv` (`set = devA-explore`) and
`results/phase3/dev_explore.csv`, and the number of systems tried is written in
`dev_choices.json` (`n_systems_tried`) and in `docs/fog.md`. **Selection rule (unchanged in
kind):** the delivered system is the one with the lowest mean validation log-score
(V1500 + V800 + V550, N1, morning) over the devA folds in which every candidate has a validation
score; the candidates are the protocol candidates, L1-ifs, L1-gefs, L1+obs and every explored
system. The final run evaluates the delivered system once, scored on its own (it never changes
the cases of the primary comparison).

The primary result is L1 whatever the delivered level is.

## 9. Leakage and validity checks (tests in `tests/test_fog.py`)

- walk-forward: test-season corruption at every airport does not change test predictions (L1, L2);
  a training-season corruption does (power);
- observation cut-off: corrupting every report after the cut-off changes nothing; corrupting the
  report at the cut-off does;
- C and P walk-forward (corrupting the test season and later leaves them unchanged) and limited to
  the nights complete at the issue time (`::test_references_use_only_nights_complete_at_issue_time`);
- embargo: corrupting the fitting cases within 3 days of the test season changes nothing (L1, L2);
- coherence p(V1500) >= p(V800) >= p(V550) (logistic, boosting, network);
- shuffled training labels: the skill falls to climatology (synthetic test) and, on devA, the
  canaries in `experiments.csv` (`shuffle-train-labels`, `labels-one-year-earlier`,
  `target-shifted-one-day`);
- AUC, average precision and the CORP isotonic fit equal scikit-learn's;
- closed labels and the `--final` refusal (section 6);
- figures: every figure is checked in code for clipped text, overlapping texts, legends covering
  text and text running into another panel before it is saved (`phase3_figures.layout_problems`).

## 10. Run

```
~/.venvs/awr/bin/python scripts/audit_phase3.py nights|candidates|ceiling|taf   # T0
~/.venvs/awr/bin/python scripts/phase3_fog.py --partition                       # once
# (a repeat: --repartition REASON, custody-logged)
~/.venvs/awr/bin/python scripts/phase3_fog.py                                   # development
~/.venvs/awr/bin/python scripts/phase3_figures.py                               # development figures
# after G1-G3 (reviewers):
~/.venvs/awr/bin/python scripts/phase3_fog.py --freeze
~/.venvs/awr/bin/python scripts/phase3_fog.py --final                           # G4, once
# (an interrupted G4 of the same freeze: --final --recover, logged in test_opened.json)
~/.venvs/awr/bin/python scripts/phase3_figures.py --final
```

Tests: `TMPDIR=<dir> MPLCONFIGDIR=<dir> OMP_NUM_THREADS=1 ~/.venvs/awr/bin/python -m pytest -q
tests/test_fog.py tests/test_dynamical_fog.py` (no pytest `tmp_path`, one thread). A fresh
`MPLCONFIGDIR` needs matplotlib's font cache (`fontlist-v*.json`) copied in: on this Mac building it calls
`system_profiler`, which fails under load.

Evidence is bound to code (A1): `dev_choices.json` and `dev_run_manifest.json` record the SHA-256
of `scripts/phase3_fog.py` and of every file of the static `awr` import closure of the computing
modules (`phase3_fog.code_files`: `awr/fog.py`, `fog_models.py`, `fog_pipeline.py`, `verify.py`,
`postprocess/evaluation.py`, `postprocess/logistic.py` and what they import, package `__init__`
files included). `--freeze` is refused unless those and the protocol hash equal the current files
(a code change means a development rerun), and when a frozen file already exists (a refreeze needs
`--refreeze REASON` with at least 10 non-blank characters; every freeze is appended to
`results/phase3/freeze_log.jsonl`). **Sealed evidence (A2):** every development result
(`dev_choices.json`, `dev_run_manifest.json`, `dev_validation_losses.csv`, `dev_paired.csv`,
`dev_metrics.csv`, `dev_explore.csv`, `experiments.csv`, `dev_bh_family.csv`,
`dev_event_counts.csv`, `dev_hyperparameters.csv`, `dev_tables.md` and both prediction tables) is
hashed the moment it is written, and the hashes, with the code and protocol hashes, form
`dev_seal.json`, written last; `--freeze` takes the evidence hashes from the seal and is refused if
any file differs from it. **Choices from their rules (A2):** `--freeze` and `--final` recompute the
delivered system, the L4 method and the validation folds from `dev_validation_losses.csv`
(`phase3_fog.select_delivered`, the same function the development run uses), the refit variant
from `experiments.csv` (`refit_rule`), and require the declared primary result (`PRIMARY`: event,
airport, night, issue, months, level, references, BSS threshold 0.05), 7-day blocks and a
candidate set inside the deliverable systems; any difference refuses. **G4 (A2):** `--final`
checks, inside `final` (it cannot be bypassed by calling `final` directly): 1000 bootstrap draws;
the frozen file is complete; `frozen_utc` has offset +00:00 and is strictly in the past; protocol,
code, sealed evidence and seal hashes are unchanged; the frozen choices equal `dev_choices.json`
and follow from the evidence by their rules; the Python, numpy, pandas, scikit-learn and torch
versions equal the frozen ones (the G4 environment is the freeze's). It then writes
`test_opened.json` (time, SHA-256 of the frozen file, code hashes; exclusive creation) **before its
first read**, and only that record makes the G4 authorization. From then on `--freeze` and
`--refreeze` are refused and a second `--final` is refused, except `--final --recover` with the
same frozen file (an interrupted run; logged). It writes the hashes and the provenance of every
fold into `summary.json` and `run_manifest.json`. In the
final tables the training-airport scopes are labelled "labels seen in development": the held-out
evaluation is LEMD/LEMG only.

## 11. Deviations from the plan (decision-log style)

| Date | Deviation | Reason | Effect |
|---|---|---|---|
| 2026-12-01 | LightGBM replaced by scikit-learn `HistGradientBoostingClassifier` | `lightgbm` is installed but does not load (`libomp.dylib` missing) | none on the design (the plan named HGB as L2) |
| 2026-12-01 | Wind extraction jobs J8 (GEFS) and J9 (IFS) added to `awr.sources.dynamical_fog` | the phase-1/2 wind (`DATA_DIR/ens`) exists only for LEMD/LEMG; wind is a core predictor and part of L0 at every airport | ~3-4 h of extraction; same archive, same grid points |
| 2026-12-01 | J6 (IFS T925, IFS long wave) not extracted | plan: optional | radiation predictor GEFS-only; T925 not used (T850 is the common stability predictor) |
| 2026-12-01 | No TAF comparison | no free archive reachable: IEM `taf.py` returns no rows for LEMD (US TAFs only); Ogimet has no TAF CGI (404) and its web form returned a page without reports to a scripted request (`audit_phase3.py taf`) | the TAF row of section 5 of the plan is dropped and said so |
| 2026-12-01 | IFS total cloud cover not used; `tcc_dusk` of the core = GEFS only; L1-ifs core without cloud | `total_cloud_cover_atmosphere` of the dynamical.org IFS ENS archive is missing (all NaN) from 2024-04 to 2025-11-10 at every airport (the archive gap noted in `docs/sources_phase3.md` 3.2); found when the first full development run dropped every IFS case of the 2024-25 season (fold A2024 had no test rows). Keeping it would need imputing a whole season | I3 has 32 predictors instead of 34; cloud information comes from GEFS; decided before any result of the full run was seen |
| 2026-12-01 | Rules adopted from the reviews of phases 4-6 before G3: METAR partition of LEMD/LEMG (development opens only the open part), `--final` validates the frozen file (timestamp, protocol and code hashes) before anything else, purge with a 3-day embargo in every fit, references limited to nights complete at the issue time, evidence bound to code hashes, figure layout checks, tests without `tmp_path` on one thread | coordinator's lessons of 2026-12-01 | the development run was restarted after these changes; its numbers are the ones reported |
| 2026-12-01 | Wide exploration of feature sets, airport subsets, model families, combinations, isotonic recalibration, IFS / GEFS / pooled and issue times on the development seasons; the delivered system chosen among all of them by the same validation rule | Francisco's instruction (via the coordinator) | more candidates make the validation minimum optimistic: the number of systems tried is reported; the primary result (L1, pre-registered) is not affected |
| 2026-12-01 | A1: bootstrap blocks 7 days (28 as sensitivity) instead of 14/28 chosen on development | coordinator's design decision after the first G1-G3 review, before any freeze: consistency with phases 1-6, and 28-day blocks would leave the primary scope with < 30 blocks (n/r by construction) | `block_days` is no longer a development choice; DM lag 7 days; the n/r rule applies to the verdict |
| 2026-12-01 | A1: the four heavy explored systems were tried at the morning issue only | compute (each is the costliest fit); the delivered system is a morning product | the issue comparison covers L1+obs, P+ and X-I4 only |
| 2026-12-01 | In the development run before A1 the heavy explored levels (X-I2-hgb, X-I2-mlp, X-I4-hgb, X-I4-mlp) of devA folds A2024-A2026 were computed on private Kaggle CPU kernels | the Mac was overloaded (a fold took ~25 min there, ~1 min on Kaggle); coordinator's instruction | superseded: those results were deleted with the caches after A1, and the reported development evidence (A1, A2) was recomputed entirely on the Mac; its manifest lists every fold with host `local` and the SHA-256 of its pickle |
| 2026-12-01 | A2 (second G1-G3 review): one guard with a G4 authorization for every read of the closed period; digest of the open partition before every read; custody reason for a repeated split; records checked before any cache is read or any pickle opened (features, imported folds); evidence sealed when written; choices re-derived from their rules at freeze and G4; 1000 draws fixed at G4; `test_opened.json` before the first read, no refreeze or second G4 afterwards (except recovery of the same freeze); n/r with no primary case; the same primary rows for every primary statistic; BH contrasts exported with their identity | review findings MUST A-D and SHOULD | the development run was repeated after these changes; the development numbers and choices did not change (section 12) |
| 2026-12-01 | 3-hourly per-lead secondary verification not done | plan, section 12: first item to cut when scope grows | none on the primary result |
| 2026-12-01 | Log-score and PR curve live in `awr.fog`, not `awr.verify` | phase-1 module not edited in phase 3 | none |
| 2026-12-01 | L3 is a binary-head copy of the `awr.postprocess.drn.Net` architecture in `awr.fog_models.FogNet` | `drn.Net`'s output layer is hard-wired to the wind heads | same architecture idea (embedding + ReLU MLP, seeds averaged) |
| 2026-12-01 | L0 rule over the night leads N = [24, 36] h, not the predictor window [18, 36] h | the rule is about fog during the target night | fixed here before any score |
| 2026-12-01 | Morning persistence state = event in the partial night R (00-07 UTC) | the 07:40 issue has observations only up to 07:00 | evening state = whole night R |
| 2026-12-01 | Night completeness counted in hours (>= 10 of 12) | some training airports report hourly at night | same 80 % threshold |
| 2026-12-01 | Development look at LEMD/LEMG (devB) is cross-season, not walk-forward | only two open seasons; a walk-forward fold would train on one season | labelled "devB, not walk-forward" everywhere |
| 2026-12-01 | L1-local at LEMD/LEMG in devB uses L1's ridge penalty | no open validation rows at the targets after 2022-06-30 | development only; in the final run the validation season holds target rows |
| 2026-12-01 | Local LVP layer fitted on leave-one-season-out predictions | in-sample predictions of boosting/network are over-confident | 1-6 extra fits per level and fold |
| 2026-12-01 | The plan's (†) night counts that include the closed seasons are not reproduced in development | caller's instruction: do not open the held-out labels before G4 | `audit_phase3.py nights --include-closed` reproduces them at G4 |
| 2026-12-01 | "Nights in common with LEMD" of the candidate table counted on the open seasons only | same | candidate selection itself is unchanged (it used V1500 counts of the candidates) |
| 2026-12-01 | Local LVP layer in devB: when the level is refitted without the other open LEMD/LEMG season, the target airport has no training rows (its one-hot or embedding is untrained) | only two open seasons at the targets | devB LVP numbers of the airport-specific levels (L2, L3 in particular) are handicapped; not an issue in the final folds, where every leave-one-season-out fit keeps target rows of other seasons |
| 2026-12-01 | Headline figure: the test winter with the most LVP nights at LEMD (rule fixed here); the three rule-chosen case studies of the plan are not produced | scope; the headline, reliability, ROC/PR and economic-value figures are | can be added after G4 without touching any score |
| 2026-12-01 | Fold results cached by content (`DATA_DIR/phase3/fold_cache`, key = rows seen by the fold + fold definition + grids + source of the three phase-3 modules) | the shared machine is slow; a crash must not restart hours of fitting | identical results; delete the folder to recompute |

## 12. Notes for the reviewers (G1-G3)

- **Block length and the "n/r" rule.** Settled by amendment A1 (7-day blocks; section 7). With 7-day
  blocks the primary scope has well over 30 blocks; whether it is reportable then depends on the
  number of LVP nights (>= 20).
- The development numbers of devB (LEMD/LEMG 2020-22) rest on 23 LVP nights at LEMD and 12 at LEMG;
  with 7-day blocks LEMD has more than 30 blocks (its counts are in `dev_tables.md`), LEMG stays n/r
  for its 12 nights; devB is cross-season, not walk-forward, and is shown only as a first look.
- **Bug found in development and fixed before the reported run:** the refit-variant rule read the
  first paired difference of the variant (against C) instead of the one against L1, and so chose
  "post48r1"; with the fix the comparison L1post - L1 (+0.00004 [-0.0007, +0.0008] with 7-day
  blocks) keeps "all-seasons". No other choice changed.
- **Delivered system:** the validation minimum over 49 eligible systems (52 tried) is X-I4-hgb, an
  explored system (every fold of the reported run computed on the Mac, section 11). Its validation
  score is optimistic by selection and the intervals of the explored systems are nominal; it is a
  secondary result, never the primary.

# Annex G0 to the phase 8 nowcasting protocol (2026-12-07): what gate G0 fixes before the first fit

Fixes what `docs/nowcast_protocol.md` leaves to G0 and what it, the plan and amendments A1 and A2 leave open and that
changes results. None of those documents is edited. State of the evidence when it was written: the code of this annex
had run on synthetic data only (plus the published presence table `daily_series.csv`); no reference mapping and no
phase-8 model had been fitted on real data, nothing had been scored and no label of 2025 or later had been read by
phase-8 code. Development-only measurements existed (the exposure register lists what had been seen). The machine
readable annex is `results/phase8/g0/annex.json`, written once by `scripts/phase8_g0_annex.py`; it pins this file and
its other evidence by SHA-256.

## 1. Latencies

`LAT_METAR` = 10 min and `LAT_SAT` = 20 min, as amendment A1.1 fixes them. A1.1 overrides, in what concerns measuring:
the protocol header paragraph "What is not fixed here" (latencies fixed "after measurement") and section 4.3, the line
"Live latency logger from day one (≥ 7 days)" of section 17, and the same minimum in plan 9.3. G0 did not wait for
either logger. The counts of `latency_logs` in the json are a report: they change no value.

## 2. Satellite branch and slot grid

The branch is in `satellite_branch` of the json and its measurements in `results/phase8/g0/sat_branch.json`
(`scripts/phase8_sat_branch.py`; at G0 the branch is decided again from the files that record cites). Section 17 is
applied to what was measured, with the Kaggle ceiling of amendment A3 (`docs/nowcast_protocol_amendment_03.md`):
**72 h with 3 Kaggle places** instead of 27 h, only if A3 is accredited in time (both stamps verified as in A2.2, the
GitHub activity event of its push, all before the end of the first extraction session to finish); otherwise 27 h. The
Kaggle hours are the largest, over the three places, of the sum of all its extraction sessions (failed, cancelled and
repeated ones included; neither the gaps nor the parity sessions). The commit of the code of every session is recorded,
and all must have the decoding and cropping code and the decoder versions of the parity check;
the Mac 2025+ hours are the wall clock of the custody extraction from its first start to the reconciliation of its last
run (≤ 72 h with 2 streams), taken from its log only if the log gives that instant and otherwise stated with its source;
the live p95 is that of the 48 emissions of the clean stretch of the rehearsal (≤ 90 s; under amendment A4,
`docs/nowcast_protocol_amendment_04.md`, of the emitted ones when up to 2 of the 48 slots, listed by the check, were
refused for low RAM, and then both stamps of A4 must verify); Kaggle-Mac parity must pass;
and the imported development extraction is verified (every slot resolved, the two slots below included only on their
conditions, and every part passing its SHA-256). The only
projection is the whole extraction on the Mac (the pilot's worst throughput), which decides "Mac" against "mixed".
"All in Kaggle" is taken only with the measured hours of the complete extraction, 2025+ included, in the three Kaggle
places: nothing is scaled from the development hours. Without that measurement, when the mixed branch does not fit, the
outcome is the "otherwise without satellite" of section 17, and the record says why.

**Two slots with products of two platforms (added 2026-12-08).** For two development slots the EUMETSAT catalogue
holds a CLM of one Meteosat and a CTH of another: 2021-02-11T09:30:00Z (CLM of MSG2, CTH of MSG4) and
2024-08-20T09:30:00Z (CLM of MSG3, CTH of MSG4). They are not valid pairs, so under section 4.4 of the protocol they
are `sat_missing` like any missing slot, live included. The extraction records each attempt as a hard failure
(`PlatformMismatch`) until it gives the slot up as exhausted. The verification of the development import counts such a
slot as resolved only if all three hold: it is one of these two (the list, with their catalogue ids, in
`scripts/phase8_sat_branch.py`); its index counts no failure of the network or the service (`failed` = 0) and at least
`MAX_HARD` hard ones; and the log of at least one extraction session has its line
`failed <slot>: stage=pair type=PlatformMismatch`. Any other unresolved slot is refused, and so is one of these two
while still pending. The record of the branch lists each slot accepted this way with its two ids, and at G0 the same rule is applied again to
the index and the session logs: no slot may be unresolved and the list has to be the same. State of the evidence
when this was written: only the catalogue ids and the extraction logs had been seen; no model or mapping had been
fitted, nothing had been scored and no label of 2025 or later had been read.

**Parity (section 17).** The 24 fixed pilot slots (03:45 and 14:15) are not on the HH:00 / HH:30 grid of the bulk
extraction, so a separate `parity` mode of the Kaggle kernel crops only those slots, with the same `sat_extract` code,
`eumdac` 4.0.0, `eccodes` pinned to the version the extraction sessions used and the product ids of the pilot.
`scripts/phase8_sat_parity.py` requires identical CLM classes and airport pixels, CTH within 1e-6, and the features
computed with the Mac code from both sets of crops within 1e-6; the two sets must be different files, one from the
kernel and one from the Mac, with the same code hash, product ids and `eumdac`; the `eccodes` of both are recorded.

**Slot grid** (`slot_grid`): scan end anchor 2026-12-01T00:12:30Z, step 30 min, the anchor of the rehearsal. It is
stated in every branch. The scan of the slot of nominal time T ends 12 min 30 s after T, so with `LAT_SAT` = 20 min the
expected slot of section 4.4 is: for `t_cut` = HH:12, the slot of nominal time (HH-1):30; for `t_cut` = HH:42, that of
HH:00.

## 3. Rival of H3 / H4 and structural coverage

Rival: **D_B** in both hazards (section 13.2; D_A0 only if D_B existed at no airport of the test). The coverage is
derived from `results/phase8/g0/daily_series.csv` by presence alone (archive: 2022-2024; test: 2025-2026; window: live)
and is in `rival_coverage`; `d_coverage` repeats it for D_B and D_A0.

| D_B | Airports | archive | test | window |
|---|---|---|---|---|
| wind | LEMD, LEMG | no | no | no |
| wind | the other 10 | yes | yes | yes |
| fog | LEMD, LEMG | no | no | yes |
| fog | LEZL (descriptive, outside H4) | no | no | no |
| fog | the other 9 | yes | yes | yes |

Section 7 asks for coverage per model, hazard, group, airport and period. The json holds the structural coverage; the
groups (intercepts) that a mapping lacks come from the manifest of `phase8_refs.py --fit` and are quoted in the closing
note.

## 4. Conventions of the ladder, rungs (b) and (c)

- One configuration per hazard and rung: the one of lowest log-loss on 2023 with the 6 leads pooled.
- Every model takes both METAR blocks and the A0 of its own hazard, at its lead.
- (b): features standardised on the fit rows; absent values at the mean plus an indicator; `clm_px` numeric; single
  precision; lbfgs, at most 2000 iterations, tolerance 1e-4; without convergence there is no model.
- (c): at most 600 iterations (1200 if a fit reaches them; if it reaches them again it is published as `hit_cap`),
  patience 10, tolerance 1e-7, best iteration on 2023; the airport as 12 indicators; seed 20261201; scikit-learn computes
  the binning thresholds on 200 000 rows (the trees use all of them).
- Predictions of 2024: fit on 2012-2022, not refitted with 2023.
- Sensitivity "2020-10 → 2024": from 2020-10-15.
- Wind D_A0: development A0 carries +3 h and +6 h, a run counts from R + 8 h (section 4.5), so t_k ≥ R + 9 h; the
  daily lead times before +9 h never bracket a case and are not used.
- Section 7, reading of its failure rules: a failure of the estimator (rank deficiency, Firth not converging,
  singular matrix) leaves that mapping absent and recorded, and the fit goes on; a failure of preparation (no rows,
  inputs off the grid, unexpected error) stops the official fit before anything is written.

## 5. Specification of rung (d), the GRU

Already fixed by the protocol (8.1-8.4, 9, 10.1, 11, 16): one GRU per hazard with 6 outputs; 12 half hours, static
features and the daily input; grid hidden {32, 64} x dropout {0, 0.2}; 3 seeds 20261201-03; Kaggle CPU; the Mac predicts
the test; never subsampled; the test is never uploaded. In addition:

1. One GRU layer (batch_first, h0 = 0) → [last state ; 31 static] → Dropout(p) → Linear to 6 (to 4, leads 3-6, in the
   3 h wind of S5) → sigmoid. PyTorch default initialisation.
2. Sequence: 12 rows from t0 - 5 h 30 to t0; 109 features per step (85 METAR of wind and fog; solar_hour_sin/cos,
   doy_sin/cos and sun_elev_t0_deg of the step; 19 satellite ones, removed in "without L2"). Static (31), from the
   emission row: 12 airport indicators, elevation_m, sun_elev_k1..6, a0_<hazard>_logit and _missing k1..6. Before 2012:
   absent. Rows without METAR stay. Looking back across a cut is valid.
3. Preparation as in (b): mean and standard deviation of the fit rows after masking; absent at the mean plus an
   indicator for every feature absent in some fit row; float32; `clm_px` numeric. The refit recomputes the scaling on
   2012-2024. The masking of 8.2 follows the block of the t0 of the emission, applies to the 12 steps and to its A0, and
   only in training and refit.
4. A0 with t_k ≥ 2025: absent (indicator 1) in every fit and in the predictions of 2024 (Kaggle and Mac). In the test
   (2025+) it enters normally.
5. Adam, constant lr 1e-3, no weight decay, batch 512, gradient norm clipped at 1.0, shuffling with numpy
   default_rng(seed), torch.manual_seed(seed) before the network is built, torch.set_num_threads(4), one training at a
   time per kernel, no GPU. A non-finite loss stops the run and is reported as blocked, with no hidden retry.
6. BCE with logits, mean over the valid (emission, lead) pairs of the batch (the case mask of (b) and (c)); an emission
   enters if it has at least one pair; no class weights and no oversampling.
7. Stopping: BCE of all valid pairs of 2023 (6 leads pooled, float64); an improvement is below the best - 1e-7; patience
   5; at most 50 epochs; the best state is restored. If the cap (not the patience) ends it, it is repeated with the same
   seed and a cap of 100 (resuming from a checkpoint is allowed); if it reaches it again, `hit_cap`.
8. Each seed stops on its own; probabilities are averaged; the configuration is chosen by the 2023 log-loss of the mean
   of the 3 seeds (6 leads and 12 airports pooled); tie (< 1e-12): the first of the grid.
9. Refit 2012-2024: each seed with exactly its epochs, without validation.
10. Train in float32, infer in float64 on both sides (model.double(), eval()). Kaggle writes the 2024 predictions in
    float64; the Mac recomputes them from the same weights: |difference| ≤ 1e-6 per model. Same torch version (2.15.0),
    recorded.
11. A checkpoint per epoch (model, optimiser, torch and numpy random states, best state, patience) and batches of at
    most 9 h; at most 3 kernels at once. The kernel uses the same case mask, mask flags and feature names and records
    their SHA-256.
12. Inference on the Mac in batches of 50 000 (25 000 if the measured memory exceeds 1.5 GB).
13. A speed measurement mode in Kaggle with random tensors (it is not a fit).

The count "24 + refit" of 8.1 does not include the secondaries: `ladder.inventory` governs (at most 66 trainings; 54
without satellite).

## 6. Selection, power, freeze and reproduction

As in `docs/nowcast_protocol_annex_t10.md`, not copied here. Its L1 (the fog selection loss over 11 airports, without
LEZL) was approved by the author on 2026-12-07; `lezl_alternative` is recorded.

## 7. Figures of G0

- **Counts (sections 3.2 and 18).** `scripts/phase8_metar_counts.py` counts every labelled case with a state, not the
  intersection with D (which needs a fit; the evaluation counts it). The `airport=ALL` rows follow the aggregated rule:
  airport x day (night, week) summed over airports and common 7-day blocks; wind over 12 airports, fog over 11 without
  LEZL. SPECI cannot be identified in the IEM archive.
- **Night coverage (section 15.6).** `scripts/phase8_night_coverage.py`, development METAR 2012-2024: per airport, the
  share of V800 = 1 cases with t_k in [22, 08) local time (Europe/Madrid; Atlantic/Canary at GC**), and cases and events
  with 100 % coverage, 50 % (whole nights lost at random, analytically: half of the night emissions, t0 in [22, 08)
  local, and all those of the day) and daytime only (t0 in [08, 22) local), in the
  populations of H2 (all hours) and H4 (t_k 00-12 UTC), with `factor` = sqrt(events at 100 % / events of the scenario).
  A minimum detectable effect needs the standard error of a fitted contrast: at G3 it is the one of H2 / H4 in
  `power.csv` times that factor.
- **Memory at scale (section 16)** is recorded in `results/phase8/g0/memory.json`, outside the json.

## 8. Contradictions, as resolved

1. Section 17 and the plan ask for the branch in `frozen_choices.json` before any fit, while the code writes that file
   at the freeze. The prior record is `annex.json`; `frozen_choices.json` repeats it and the opening requires equality.
2. G0 includes the P levels, but `p_levels.csv` comes from `phase8_refs.py --fit`, which requires the annex. G0 closes
   in two steps (section 19 allows it): annex → `refs --fit` → `p_levels.csv` published → only then the base table and
   the ladder.
3. Coverage per group of section 7: see section 3 above.
4. Section 3.2 counts "on the eligible cases of each contrast": see section 7 above.
5. A pending note on an amendment if freetsa were still down at G0 is superseded by A1.2 and A2.

## 9. Kaggle key

Section 17 says the author enters the key in Kaggle himself. It was entered by a script run in the author's session with
his written authorisation of 2026-12-07; no agent saw the key.

## 10. Table of figures

Filled when G0 closes, never before, from the files named.

| Figure | Source | Read at G0 |
|---|---|---|
| Date G0 closed | `results/phase8/g0/annex.json`, `closed_utc` | the json |
| Latency logger counts | `results/phase8/g0/annex.json`, `latency_logs` | the json |
| Development events, aggregated (wind, V800, V1500) | `results/phase8/metar_dev_counts.csv`, rows `ALL` | training 2012-2022: wind 782,898 events in 12,462,219 cases, V800 38,166 in 12,145,774, V1500 56,069 in 12,145,774; internal validation 2023: 67,386 / 2,744 / 4,052 events; validation 2024: 72,355 / 3,366 / 5,142 events |
| V800 at night and coverage factors | `results/phase8/g0/night_coverage.csv`, rows `ALL` | night share of V800 events 0.562 (H2) and 0.648 (H4); factor 1.210 (50 %) and 1.655 (daytime only) in H2, 1.325 and 2.675 in H4 |
| Satellite branch and its measurements | `results/phase8/g0/sat_branch.json` | branch mixed: live p95 44.49 s over 24 emissions (limit 90 s), Mac projection 216.4 h (limit 72 h), Kaggle 18.0 h (limit 72 h), Mac custody 28.0 h |
| Kaggle-Mac parity | `results/phase8/g0/sat_parity.json` | pass: 24 slots x 12 airports, 0 mismatches, largest difference 0.0 (tolerance 1e-6) |
| Memory at scale | `results/phase8/g0/memory.json` | peak footprint of the real runs: references 5.64 GB, base table 1.20 GB, ladder 4.41 GB, GRU export 1.90 GB, GRU import 1.02 GB; refit of (b) and (c) not measured |
| Daily series and feature matrix | `results/phase8/g0/daily_series.csv`, `feature_matrix.csv` | the files |
| P levels | `results/phase8/refs/<cut>/p_levels.csv` | after the annex (section 8, point 2) |

## 11. Procedure note (2026-12-08, by the author)

Applies from this date, before the first fit. A change that can alter a number of the result (which data or cases
enter, metrics, training or test periods, event thresholds, models compared, references, exclusion rules) is a formal
dated amendment, as before. A change that cannot (RAM, retries, download times and speed, Kaggle limits, logs, child
processes, things only shown in the panel) takes no amendment and no review round: one dated line in
`docs/CHANGELOG-ops.md`. When in doubt it is operational unless it touches data, metrics or models. This narrows what
section 19 and the header of `docs/nowcast_protocol.md` call a change; neither that file nor amendments A1 to A4 are
edited.

**Order of the first fits (2026-12-08, by the author).** The reference mappings, the base table and the ladder start
before G0 closes, with a provisional stand-in of `annex.json` (latencies of A1.1, branch mixed, the slot grid of the
rehearsal), kept outside `results/`. This departs from "before the first fit" and from point 2 of section 8. Sections 1
to 6 of this annex and the code are as committed before that start; branch, latencies and slot grid follow from rules
already written. If G0 closes with another branch or grid, those fits are discarded and repeated.
A first run of the references stopped before writing anything (a date type error at airports without a series); the
fix, which changes no row of any other airport, is in `docs/CHANGELOG-ops.md` and precedes the run that is used.

**Reading of the live satellite p95 (2026-12-09, by the author).** G0 closes before the stretch of the rehearsal ends
and reads the live satellite p95 of section 2 over the emissions that have a satellite time when
`phase8_rehearsal.py check` is run, at least 24 (`phase8_sat_branch.py --live-min-emissions 24`), instead of the 48 of
the clean stretch. This departs from the wording of section 2. Slot 20261209T0850 of the stretch 20261208T2120 to
20261209T2050 was lost to a name-resolution failure of the machine (`NameResolutionError` for `aviationweather.gov`; the
sealed `missed` record of that slot keeps it), and no amendment excuses it: that stretch cannot pass the check of the
rehearsal. A clean stretch of 48 slots runs from 20261209T0920 to 20261210T0850; its check is the one G3 reads.
`results/phase8/g0/sat_branch.json` records the number of emissions read: 24, with a p95 of 44.49 s.

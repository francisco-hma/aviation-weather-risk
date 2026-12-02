# Reliability and skill by lead window of the model shown (descriptive, post-test)

**Descriptive, after the opening of the 2025+ test. It is not a contrast of the plan and draws no verdict.** Nothing of the freeze, the
custody or `results/phase7/test` is written.

* Cells: wind of the ten new airports (event `main`, leads 9-72 h) and fog of nine (V800, night 1). Arm: the one the panel shows
  (`seals.switch.default_arm`: B almost everywhere; GCLP fog is C).
* `reliability.csv` / `reliability_by_risk.csv`: ten probability bins [0, 0.1) ... [0.9, 1] with the count, the mean forecast, the observed
  frequency and its 95 % Wilson interval; by cell and pooled by risk (the shown arms of all its cells).
* `skill_by_window.csv`: BSS = 1 - Brier(arm) / Brier(reference) against the climatology C and, in wind, against the raw IFS ENS + GEFS ensemble
  (`p_A0_nocorr`), in the lead windows 9-24, 27-48 and 51-72 h and all together; fog has one night per case, so only `all`. 95 % interval: block
  bootstrap, blocks of 7 days by initialisation date, 10 000 resamples, seed 20261201, nominal and uncorrected. `low_events` marks fewer than 20 events.
* Where the shown arm is C, the BSS against C is 0 by construction.
* LEMD and LEMG (`--lemd-lemg`): the per-case frames of the E-6 script are re-run (E-6 kept only aggregates). Descriptive, out of sample, not blind
  (labels seen in phases 2 and 3; METAR labels of those phases, not the custody). Wind against C only (phase 2 gives its BSS against the raw pool); fog V800
  night 1 at both with B (N7) against C and, in `fog_vs_current.csv`, against the L1 of phase 3 on the nights where it exists.
* The altitude tables (phase 4, 5 and 6 reliability files) are collected into the panel file as they are; nothing is recomputed.

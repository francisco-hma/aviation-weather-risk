# Wind of the ten new airports against the raw IFS ENS + GEFS ensemble (descriptive, post-test)

**Descriptive, after the opening of the 2025+ test. It is not a contrast of the plan and draws no verdict.** Nothing of the freeze, the
custody or `results/phase7/test` is written.

* Raw reference: fraction of the pooled IFS ENS (51) + GEFS (31) members that meet the event, with no speed correction and no
  calibration (`p_A0_nocorr` of `test_predictions.parquet`; 83 distinct values, k / 82). It is what the professional ensembles say
  as they are.
* Arms: A0 (phase-1 procedure), B (new global model V5), C (climatology), from the same file; event `main` (the effective event of each airport).
* `pct_less_error = 100 x (1 - Brier(arm) / Brier(raw))` on the paired cases (arm, raw and label all present). Positive: less error
  than the raw ensemble. 95 % interval: block bootstrap, blocks of 7 days by initialisation date, 10 000 resamples, seed 20261201
  (`awr.significance`), nominal and uncorrected.
* `low_events` is true where there are fewer than 20 events: the figure is given and flagged.
* **Fog is not compared.** The raw models give no visibility probability; the only raw reference of phase 3 (L0: share of members with
  RH2m >= 95 % and wind <= 3 m/s) is a proxy rule of ours, judged by discrimination, never scored as a probability of the event.

> **Circularity warning: the truth here is a supercooled-saturation proxy (IAGOS humidity near saturation at -20..0 degC), not observed icing, and the GEFS forecasts it is compared with are built from the same two quantities, temperature and humidity.** A high score means "the forecast finds the humid, supercooled layers", not "the forecast finds icing".

# Phase 4.1: the frozen icing models against IAGOS profiles over Western Europe (v0.4.1)

Phase 4 ([`icing.md`](icing.md)) could only verify its icing probabilities on US pilot reports. This addendum
asks a narrower European question. The phase-4 models, frozen at `v0.4.0` and applied without any change, are
scored against IAGOS commercial-aircraft profiles over a France/Germany box and Iberia, 2023-02 to 2024-12.
The sample is dominated by Frankfurt (section 5). The question is
whether they rank the supercooled-saturated layers above the dry ones better than the references do.

The protocol was frozen before any forecast was scored against a real label. Its machine-readable twin is
[`results/phase4/iagos/frozen_iagos_protocol.json`](../results/phase4/iagos/frozen_iagos_protocol.json)
(version 4), described in [`phase4_iagos_protocol.md`](phase4_iagos_protocol.md). The test was opened **once**,
on 2026-12-02 ([`test_opened.json`](../results/phase4/iagos/test_opened.json)). Every number below is read from
[`results/phase4/iagos/`](../results/phase4/iagos/).

## 1. Result

| system | AUC of SAT (95 % block bootstrap) |
|---|---|
| **L2** frozen phase-4 boosting | **0.881 [0.850, 0.912]** |
| L1 frozen phase-4 logistic | 0.870 [0.835, 0.905] |
| **H** GEFS ensemble-mean relative humidity over water | **0.916 [0.887, 0.940]** |
| **P** GEFS ensemble-mean FIP-like potential (raw) | **0.910 [0.884, 0.934]** |
| C_EU walk-forward IAGOS climatology (*retrospective*) | 0.772 [0.730, 0.809] |
| W member fraction with -20 < T < 0 degC and RHw >= 95 % | 0.687 [0.651, 0.724] |

The table covers 4 909 layers: 257 saturated (yes) and 4 652 dry (no), from 1 044 profiles over 96 weeks
and 150 valid times with a yes. The pre-registered minimum sample is met, so the verdicts below are allowed.

**Paired differences on the same rows, with the wording fixed in advance:**

- **L2 - C_EU = +0.109 [+0.055, +0.167]: advantage demonstrated over the IAGOS climatology.**
- **L2 - P = -0.030 [-0.047, -0.009]: worse than the raw GEFS index P.**
- **L2 - H = -0.035 [-0.062, -0.008]: worse than the raw GEFS humidity H.**
- L2 - W = +0.194 [+0.152, +0.239]: advantage demonstrated over W.

**Headline (pre-registered rule): advantage demonstrated over the IAGOS climatology; worse than the raw GEFS
index P.** The frozen models beat a climatology. They do **not** beat the raw GEFS fields they are built from:
the plain ensemble-mean potential and the plain ensemble-mean humidity both rank the proxy better than L2.

L1 behaves the same way:

- L1 - C_EU +0.099 [+0.041, +0.158];
- L1 - P -0.040 [-0.055, -0.025];
- L1 - H -0.046 [-0.071, -0.019].

So a PIREP-trained calibration does not add ranking skill over the raw fields on this European proxy, and
loses some. This is **not comparable** with the phase-4 US result. There the reference was the PIREP
climatology, not the raw GEFS indices. The US result remains a US result.

![Phase 4.1 headline: ROC of the six systems on the IAGOS layers](img/phase4_iagos_headline.png)

## 2. Is the negative result robust?

- **Controls on the other events.** On SAT_dura (layer median temperature also in the window; 3 680 layers):
  - L2 - H -0.060 [-0.089, -0.030];
  - L2 - P -0.034 [-0.055, -0.011].

  On SAT_todo (yes against every layer with >= 5 valid samples and median T < 0 degC that is not yes; 6 091 layers):
  - L2 - P -0.031 [-0.050, -0.009];
  - L2 - H -0.032 [-0.063, -0.001].

  The sign never changes on these two control events.
- **Sensitivities** ([`sensitivities.csv`](../results/phase4/iagos/sensitivities.csv)): RHL thresholds 0.90 and
  1.00, three temperature windows, `air_temp_P1`, 1 / 5 / 3-consecutive saturated samples, +-2 h, start
  2023-01, `logit_C` fixed.
  - L2 - P is "worse than P" in 10 of the 12 variants. It is "advantage not demonstrated" in the other 2: the
    -20..-5 degC window and `logit_C` fixed.
  - L2 - H is "worse than H" in 8 of the 12. It is "advantage not demonstrated" in 3 (RHL 1.00, the -15..-2 degC
    window, `logit_C` fixed). In 1 it is **"advantage demonstrated over H"**: the -20..-5 degC window,
    +0.018 [+0.001, +0.039].
  - L2 - C_EU is "advantage demonstrated" in all 12.
- **ICIP** (p <= 800 hPa, 4 798 layers): the raw ensemble-mean ICIP N_mean has AUC 0.916 [0.886, 0.941].
  L2 - N_mean = -0.014 [-0.023, -0.007]: worse than N_mean too.
- **Strata** (the differences are in [`paired_differences.csv`](../results/phase4/iagos/paired_differences.csv);
  the AUCs per stratum of C_EU, H and L2 are in [`by_stratum.csv`](../results/phase4/iagos/by_stratum.csv) and in the
  figure at the end): most strata fall below the minimum sample and are descriptive only. Where the minimum holds,
  L2 - P is "worse than P" in every stratum:
  - Frankfurt;
  - France/Germany box;
  - the 850-700 hPa band;
  - ascents and descents;
  - 2024;
  - leads 30 h and 36 h.
- **Canaries** ([`canaries.csv`](../results/phase4/iagos/canaries.csv)): the checks behave as expected.
  - Shuffling the truth within the C_EU stratum drops L2 to 0.639.
  - Scoring each layer with the L2 forecast of another day drops it to 0.625.
- **Cell choice**: the nearest GEFS cell and the maximum over the 3 x 3 cells give the same AUC for P (0.910);
  H goes from 0.916 to 0.920.

## 3. Secondary results (descriptive)

- **ERA5 analysis reference** (not a forecast; it knows the state at the valid time; complete snapshot, 131 of
  131 requests, 100 % of the case layers; no verdict by design):
  - ERA5 humidity A_H has AUC 0.936 [0.916, 0.954];
  - L2 - A_H = -0.055 [-0.083, -0.026].

  *Interpretation, not a tested claim:* the proxy is probably mostly "humid air at the layer", which would explain
  why an analysis of humidity ranks it best.
- **Refit with IAGOS** (single partition, *retrospective*, descriptive).
  - The phase-4 ladder was refit on IAGOS training and validation rows from development flights only. Selection
    delivered the boosting level R2 (validation AUC 0.931).
  - On 2024-09..12 it scores 0.928 against 0.881 for the frozen L2 on the same 1 087 rows (57 yes):
    R2 - L2 +0.047 [-0.000, +0.090].
  - That test **does not meet the minimum sample** (33 valid times, 19 weeks), so no verdict.
- **Learning curve** (development data only, 33 yes in validation;
  [`learning_curve.csv`](../results/phase4/iagos/development/learning_curve.csv)):
  - Only the network R3 did not flatten by the pre-registered rule (75 -> 100 % gain above 0.005): +0.0116
    [-0.0007, +0.0244].
  - The delivered level R2 flattened (-0.0002), and so did R1 and R4.

  ![Phase 4.1: learning curve of the refit ladder](img/phase4_iagos_learning_curve.png)
- **Reliability** inside the IAGOS sample ([`brier_in_sample.csv`](../results/phase4/iagos/brier_in_sample.csv)):
  - the frozen L2 forecasts a mean probability of 0.167 where 0.052 of the layers are yes;
  - its Brier score is 0.057, against 0.048 for C_EU.

  The US-calibrated probabilities overforecast this proxy. That is expected: PIREP icing and IAGOS saturation are
  different events, and the probabilities are not recalibrated here.

## 4. What the opening is, and what it is not

This was **the first formal scoring against real labels of the reserved period, not a strictly blind opening**.
The exposure register ([`phase4_iagos_protocol.md`](phase4_iagos_protocol.md) section 7, E1-E7) lists
everything that touched the reserved period before the opening:

- class counts of the reserved period seen at the inventory (E1);
- a label file and a humidity store of all dates (E2, E3);
- a version-1 dry run that crossed the real label eligibility with forecasts under random labels (E4);
- labels classified in memory (E5);
- a superseded development run (E6);
- the phase-6 compact tables, which hold the same humidity for all dates (E7). Their 2024-08..12 files were
  locked before the opening and unlocked after it.

Which of these reached a decision:

- **E1 did.** Only the +-1 h tolerance used the SAT totals, which include the reserved period. It used them through
  the blind T0 count that the plan prescribes (labels only, no forecast). No other choice uses them.
- **E3 informed the T2 check of the sensor time constant**, through the stagnation temperatures of in-window
  samples of all dates (no humidity label). That check kept the 50 hPa layers.
- **E2, E4, E5, E6 and E7 reached no decision.**

No forecast had been scored against a real reserved label before the opening. That nothing else had an influence
cannot be proven. The opening came after two independent code reviews. Before any label was read, the code checked
every artifact against the freeze and reserved the opening atomically.

**Protocol versions** ([`results/phase4/iagos/`](../results/phase4/iagos/); every earlier version is kept and
referenced by hash in the next one):

| version | frozen (UTC) | SHA-256 (first 16) | reason |
|---|---|---|---|
| 1 | 2026-12-01 17:56 | `696032c51e4dfdff` | first freeze, after T0 and T2 |
| 2 | 2026-12-01 18:27 | `0ce21213a5cd104b` | Codex review 1 (no-go): physical development / reserved separation, pins of everything consumed, reconciliation with `v0.4.0`, learning curve without validation layers, ERA5 snapshot, minimum sample on every table |
| 3 | 2026-12-01 18:54 | `a89fa4e9a3f2bbdd` | Codex review 2 (no-go): reserved L2 files in custody, an access object for humidity, membership from whole flight times, bytes hashed and consumed once, ERA5 `expver` per dataset and rows bound by hash |
| **4** (opened) | 2026-12-01 19:22 | `94668c5e828a381d` | documentation only: E7 records the lock of the phase-6 `profiles/` files 2024-08..12 before the opening; code, settings and inputs unchanged, development rerun only to bind it to the freeze, identical choices |

## 5. Limitations, in the order they matter

1. **The truth is a proxy and is circular with the forecasts** (first line of this page). The yes class is
   "at least 3 samples with RH over liquid water >= 0.95 inside -20..0 degC", not ice accretion or a pilot report.
2. **The humidity sensor is not validated in this regime.** The 0.95 / 0.80 thresholds are a design decision.
   No uncertainty of the IAGOS hygrometer is established for warm sensor temperatures, and nobody has evaluated
   it inside supercooled liquid cloud (protocol, section 2). The yes layers are exactly that regime.
3. **The sample is dominated by Frankfurt.** Frankfurt contributes 2 775 of the 4 909 layers and 158 of the 257
   yes. The France/Germany box (44-52 N, 10 W-10 E, which holds Paris and Frankfurt) has 3 813 layers and 232 yes.
   The Iberia box has 1 074 layers and 25 yes and is descriptive only.
4. **Single 00 UTC run, leads 24-48 h, one forecast per layer**; ascents and descents only; 50 hPa layers.
5. **C_EU is retrospective** (final labels that did not exist at the issue time), and so is the refit.

## 6. Reproduction

Every stage is in [`scripts/phase4_iagos.py`](../scripts/phase4_iagos.py), with physics and helpers in
[`awr/icing_iagos.py`](../awr/icing_iagos.py). ERA5 comes from [`awr/sources/era5_points.py`](../awr/sources/era5_points.py)
and [`scripts/phase4_iagos_era5.py`](../scripts/phase4_iagos_era5.py). The development stage runs on Kaggle
through [`scripts/phase4_iagos_kaggle.sh`](../scripts/phase4_iagos_kaggle.sh). Figures come from
[`scripts/phase4_iagos_figures.py`](../scripts/phase4_iagos_figures.py). Tests are in
[`tests/test_icing_europe.py`](../tests/test_icing_europe.py).

IAGOS data: DOI 10.25326/06, CC BY 4.0. No raw file is in the repository; only aggregate statistics are
published. The original data are on the IAGOS data portal (<https://iagos.aeris-data.fr/>). Acknowledgement
required by the IAGOS data policy: *MOZAIC/CARIBIC/IAGOS data were created with support from the European
Commission, national agencies in Germany (BMBF), France (MESR), and the UK (NERC), and the IAGOS member
institutions. The participating airlines (Lufthansa, Air France, Austrian, China Airlines, Hawaiian Airlines,
Air Canada, Iberia, Eurowings Discover, Cathay Pacific, Air Namibia, Sabena) supported IAGOS by carrying the
measurement equipment free of charge since 1994. The data are available at http://www.iagos.fr thanks to
additional support from AERIS.*

ERA5: Hersbach et al. (2020), *Q. J. R. Meteorol. Soc.* 146, 1999-2049. Copernicus Climate Change Service, DOIs
10.24381/cds.bd0915c6 (pressure levels) and 10.24381/cds.adbb2d47 (single levels).

The order of the stages, the pins and the exposure register are in [`phase4_iagos_protocol.md`](phase4_iagos_protocol.md).

Further figures:

- ![Phase 4.1: AUC of C_EU, H and L2 by stratum (crosses: below the minimum sample)](img/phase4_iagos_by_stratum.png)
- ![Phase 4.1: the systems on the same rows for SAT, SAT_dura and SAT_todo](img/phase4_iagos_ladder.png)
- ![Phase 4.1: density of the verifying layers per 0.5 degree cell](img/phase4_iagos_density.png)

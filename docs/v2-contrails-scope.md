# v2.0 scope: probabilistic forecast of persistent-contrail regions

Written 2026-12-08, updated 2026-12-28. This document decides what is in and out of v2.0. It is not the verification protocol,
which is written and frozen before any test data is read.

## Objective

A probabilistic forecast of where persistent contrails form (ice-supersaturated regions, ISSR) from the
ECMWF IFS ensemble (IFS ENS), corrected with IAGOS and verified against real satellite detections
(Google Contrails API, Meteosat). Audience: researchers and contrail-avoidance teams; a reproducible, honest
verification benchmark, not a product.

**Question:** are the ensemble's persistent-contrail probabilities well calibrated, and how much do they improve once
the humidity bias is corrected?

## Status of the humidity truth (2026-12-28)

- IAGOS validated (L2) humidity ends in December 2024. The update with 2025-26 is expected in early 2027.
- The preliminary (L1) IAGOS flights of 2025-26 have been seen in aggregate only (monthly share of supersaturated
  samples over Europe). No model has been scored on them.
- **The main test is therefore 2025-26, not 2024.** 2024 is development and validation only: it was already opened as a
  test set in v0.6.1 (with GEFS).
- Levels: 300, 250 and 200 hPa. The open IFS ENS archive has no 350 hPa. Variables: temperature and specific humidity only.

## Done means

A reproducible end-to-end pipeline; Brier score, reliability and AUC with uncertainty; raw against corrected
ensemble; written limitations; a short report.

## In and out

To decide on anything new: if it is not needed to answer the question or to meet "Done means", it is out.

- **In:** ISSR probability from IFS ENS, raw and humidity-corrected; IAGOS as the basis of the correction;
  verification against Meteosat contrail detections; OpenSky traffic as support (where a contrail could have formed).
- **Out:** route optimisation and avoidance advice; climate impact; operational product; flight-to-contrail
  attribution; an own satellite detector (published detections are used); CoCiP (context only); comparison with
  Google's contrail forecast (optional extra, never in the main result).

## Main result and cross-check

- **Main result:** calibration of the ISSR probability, raw against humidity-corrected, with IAGOS humidity over Europe
  as truth (2025-26 once the validated update exists). Detections are used apart, over the domain set below and for
  hours with OpenSky traffic, to check discrimination (AUC).
- **Cross-check, not a result:** calibration against detections across a range of detection rates. A visibility mask
  (OpenSky traffic and EUMETSAT MSG cloud mask and cloud top height) keeps the cases where a contrail could have been
  seen. The range of the detection rate is declared in the protocol before looking, from published detector
  performance (not yet checked), never from the forecast under test. MSG products replace NWC SAF (local software,
  no archive found); they cover the whole detection period.

## Detection check: period and domain

Rule written on 2026-12-08, after seeing the segment counts of nine sample days and before counting the periods
below. No forecast is involved.

- **Period:** 2024-09-24 to 2026-11-30 (2024 alone has 99 detection days, at most 15 seven-day blocks, below the minimum
  of 30). Forecasts for 2025-26 are fitted on validated IAGOS data up to the end of 2024.
- **Detection day:** at least 10 detected segments inside the box.
- **Rule:** keep the Iberian box (35-44.5° N, 10° W-4.5° E) if the period has at least 100 detection days in at least 30
  different seven-day blocks; otherwise western Europe (35-60° N, 12° W-20° E); if that fails, "n/r". With 100 days the
  95 % interval of an AUC near 0.7 is about ±0.07 (Hanley-McNeil).
- **Check:** every day of 2024 and every Wednesday of 2025-26 (to 25 November); the days found are a lower bound.

## Method: the same as phases 1 to 8

Reuse the existing code and conventions; every departure is listed below with its reason.

- Walk-forward validation: fit on the past, score on the future.
- The ladder of phase 6 (climatology, raw ensemble, quantile mapping, logistic, boosting, neural, mean), the delivered
  level chosen on validation. The headline "corrected" forecast is quantile mapping, which corrects only the humidity
  bias; the delivered level is reported next to it.
- Brier score and BSS against walk-forward climatology, AUC, CORP reliability and decomposition
  (`awr/postprocess/evaluation.py`).
- Persistence as a second reference: the IFS analysis valid 24 h before the target time (1 if RHi is 100 % or more, else
  0), or the latest analysis available at issue for leads over 24 h; and its probability form (past event frequency given
  that state), because the 0/1 form alone would be too easy to beat.
- 7-day block bootstrap, 10,000 resamples, 14-day blocks as a sensitivity (`awr/significance.py`); Holm for every
  family (`awr/contrasts.py`); "n/r" below 20 events or 30 blocks.
- Protocol, models and choices frozen with SHA-256 before the test is read; every opening is logged. A change that can
  alter a number is a dated amendment; any other is one dated line in `docs/CHANGELOG-ops.md` (rule in `AGENTS.md`).
- Sealed prospective window as in v1 (`awr/receipts.py`): SHA-256 manifest and the server's receipt of each push.

### Departures, and why

| Phases 1 to 8 | v2.0 | Reason |
|---|---|---|
| Yearly test folds | One test period, 2025-26, refitted each quarter | The IFS ENS open archive starts in 2023; validated IAGOS humidity ends in 2024 and the 2025-26 update is due in early 2027 |
| Persistence from the previous observation (phase 6, step 1) | Persistence from the model analysis | Aircraft do not measure the same point twice |
| Grid of one resolution | Later years brought to the 0.4° of 2023 | The archive changed resolution between fit and test |
| Benjamini-Hochberg for secondary comparisons (phase 6) | Holm | Author's choice |
| Prospective window scored against the same truth as the history | Detections and radiosondes, not IAGOS | Validated IAGOS humidity lags by about two years |
| IGRA2 soundings (phase 6) | ECMWF BUFR soundings archived at NCEI | IGRA2 does not say which sonde flew |

The main result is retrospective and not blind. The prospective window is sealed before the observation exists.

## Radiosondes in the sealed window (secondary metric)

- Sealed passes are also scored against radiosonde humidity (Brier score, BSS, CORP); never replaces the main result.
- Only soundings that declare a Vaisala RS41 (BUFR code 002011 = 123, 124, 125, 141 or 142), from the
  [NCEI archive](https://www.ncei.noaa.gov/data/ecmwf-global-upper-air-bufr/archive/) (monthly files of about 2.6 GB).
- **Dry bias at cruise temperatures**, to state with every radiosonde number:
  [Sun et al. 2021](https://www.gruan.org/gruan/editor/documents/paper/Sun2021_remotesensing-13-00173-v2.pdf) find a
  possible 1-1.5 % RH dry bias of the RS41 in the upper troposphere (about 1.6-2.4 points of RHi at -50 °C, own
  conversion; a broad layer, not cruise temperatures). The Madrid sonde of 2020-2022 read drier than IAGOS at cruise
  ([contrails_iagos.md](contrails_iagos.md), section 4). To do: measure the RS41 bias by temperature band against
  IAGOS in 2023-2024.

## Data rules

- Google detections (CC BY-NC-SA 4.0) stay outside this MIT repository; only aggregate results are committed, with attribution.
- IAGOS data is CC BY 4.0; its policy asks for an acknowledgement and an offer of co-authorship when the data carries weight.

## Known constraints (checked 2026-12-08)

- Contrail detections start on 2024-09-24 and carry no altitude before 2026-11-07: they verify a column, not a level.
- IFS ENS open archive: 0.4° from 2023-01-18, 0.25° from February 2024 at the latest; around cruise 300, 250 and 200 hPa
  (no 350); 150 hPa only from 2025-01-14 12 UTC.
- A missing detection does not mean there was no ISSR. IFS model cycles change between the fit and verification periods.

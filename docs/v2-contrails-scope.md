# v2.0 scope: probabilistic forecast of persistent-contrail regions

Written 2026-12-08. This document decides what is in and out of v2.0. It is not the verification protocol,
which is written and frozen before any test data is read.

## Objective

A probabilistic forecast of where persistent contrails form (ice-supersaturated regions, ISSR) from the
ECMWF IFS ensemble (IFS ENS), corrected with IAGOS and verified against real satellite detections
(Google Contrails API, Meteosat).

**Question to answer:** are the ensemble's persistent-contrail probabilities well calibrated, and how much
do they improve once the humidity bias is corrected?

## Audience

1. Researchers and contrail-avoidance teams (DLR, EUROCONTROL, Google / Breakthrough Energy, Reviate):
   a reproducible, honest verification benchmark, not a product.
2. The author's profile: a result publishable as a technical report or preprint, in support of
   aerospace internships and a master's application.

## Done means

- A reproducible end-to-end pipeline.
- Verification metrics (Brier score, reliability, AUC) with uncertainty.
- Raw ensemble against corrected ensemble.
- Written limitations.
- A short report.

## In and out

To decide on anything new: if it is not needed to answer the question or to meet "Done means", it is out.

| Item | Status |
|---|---|
| ISSR probability from IFS ENS, raw and humidity-corrected | In |
| IAGOS as the basis of the humidity correction | In |
| Verification against Meteosat contrail detections | In |
| OpenSky traffic, to know where an aircraft could have made a contrail | In, as support |
| Route optimisation and avoidance advice | Out |
| Climate impact estimate | Out |
| CoCiP | Context only, never a main result |
| Operational product | Out |
| Flight-to-contrail attribution | Out: the question does not need it |
| Own satellite contrail detector | Out: published detections are used |
| Comparison with Google's contrail forecast | Out of the main result; optional extra |

## Main result and cross-check

- **Main result:** calibration of the ISSR probability, raw against humidity-corrected, with IAGOS humidity
  over Europe as truth. Detections are used apart, over the domain set by the rule below and for hours with
  OpenSky traffic, to check discrimination (AUC) and that more probability means more contrails.
- **Cross-check, not a result:** calibration against detections across a range of detection rates.
  - A visibility mask (OpenSky traffic and EUMETSAT MSG cloud mask and cloud top height) keeps the cases
    where a contrail could have been seen.
  - The mask does not tell how often the detector sees a contrail. The range of that rate is declared in the
    protocol before looking, from published detector performance (not yet checked), and is never estimated
    from the forecast under test.
  - MSG products replace NWC SAF: NWC SAF is software run locally, and no archive of its products was found.
    The MSG ones cover the whole detection period (MTG cloud type and height start on 2025-12-10).

## Detection check: period and domain

Rule written on 2026-12-08, after seeing the segment counts of nine sample days in the feasibility check and
before counting the periods below. No forecast is involved.

- **Period:** 2024-09-24 to 2026-11-30, not 2024 alone: 2024 has 99 days of detections, at most 15
  seven-day blocks, below the minimum of 30 in any domain. Forecasts for 2025 and 2026 are fitted on IAGOS
  data up to the end of 2024.
- **Detection day:** a day with at least 10 detected segments inside the box.
- **Rule:** keep the Iberian box (35-44.5° N, 10° W-4.5° E) if the period has at least 100 detection days in
  at least 30 different seven-day blocks. Otherwise use western Europe (35-60° N, 12° W-20° E). If that
  fails too, the check is reported as "n/r".
- **Why 100 days:** if each detection day counted as only one independent observation, the 95 % interval of
  an AUC near 0.7 would be about ±0.07 (Hanley-McNeil approximation).
- **How it is checked:** every day of 2024 and every Wednesday of 2025 and 2026 (to 25 November). The
  detection days found are a lower bound for the whole period.

## Method: the same as phases 1 to 8

Reuse the existing code and conventions; every departure is listed below with its reason.

- Walk-forward validation: fit on the past, score on the future.
- The ladder of phase 6 (climatology, raw ensemble, quantile mapping, logistic, boosting, neural, mean),
  with the delivered level chosen on validation.
- The headline "corrected" forecast is quantile mapping, which corrects the humidity bias and nothing else;
  the delivered level of the ladder is reported next to it.
- Brier score and BSS against walk-forward climatology, AUC, CORP reliability and decomposition
  (`awr/postprocess/evaluation.py`).
- Persistence as a second reference: the IFS analysis (step 0 of the control run) valid 24 h before the
  target time, used as the forecast (1 if RHi is 100 % or more, else 0). At leads over 24 h that analysis
  does not exist yet when the forecast is issued, so the latest analysis available at issue is used.
- Next to it, the probability form of phase 6: the event frequency, in past data, given that analysis state.
  The model rarely reaches supersaturation, so the 0/1 form alone would be too easy to beat.
- 7-day block bootstrap with 10,000 resamples and 14-day blocks as a sensitivity (`awr/significance.py`);
  Holm for every family of comparisons (`awr/contrasts.py`); "n/r" below 20 events or 30 blocks.
- Protocol, models and choices frozen with SHA-256 before the test is read; every opening is logged.
- Procedure note, also for the v2.0 protocol: a change that can alter a number of the result is a dated
  amendment; any other is one dated line in `docs/CHANGELOG-ops.md` (rule in `AGENTS.md`).
- Sealed prospective window as in v1 (`awr/receipts.py`): SHA-256 manifest and the server's receipt of each
  push, with RFC 3161 time stamps as the fallback if receipts cannot be retrieved.
- Results under `results/` with the file names and table layout of phase 6, and generated blocks in the
  README and `phases.md` (English and Spanish).

### Departures, and why

| Phases 1 to 8 | v2.0 | Reason |
|---|---|---|
| Yearly test folds | One test year, 2024, refitted each quarter | The IFS ENS open archive starts in 2023 and IAGOS humidity ends in 2024 |
| Persistence from the previous observation (phase 6, step 1) | Persistence from the model analysis | Aircraft do not measure the same point twice |
| Grid of one resolution | 2024 brought to the 0.4° of 2023 | The archive changed resolution between fit and test |
| Benjamini-Hochberg for secondary comparisons (phase 6) | Holm | Author's choice |
| Prospective window scored against the same truth as the history | Detections and radiosondes, not IAGOS | Validated IAGOS humidity lags by about two years |
| IGRA2 soundings (phase 6) | ECMWF BUFR soundings archived at NCEI | IGRA2 does not say which sonde flew |

The main result is therefore retrospective and not blind. The blind evidence is the prospective window.

## Radiosondes in the sealed window (secondary metric)

- Sealed passes are also scored against radiosonde humidity over Europe: Brier score, BSS and CORP
  reliability. This is secondary; it never replaces the main result.
- Only soundings whose own report declares a Vaisala RS41 (BUFR code 002011 = 123, 124, 125, 141 or 142),
  from the [NCEI archive](https://www.ncei.noaa.gov/data/ecmwf-global-upper-air-bufr/archive/), published in
  monthly files of about 2.6 GB.
- In a sample from early November 2026, A Coruña (08001), Santander (08023), Madrid (08221) and
  Huelva (08383) flew RS41; Barcelona (08190) and Murcia (08430) flew other sondes and drop out.

**Dry bias at cruise temperatures**, to be stated with every radiosonde number:

- [Sun et al. 2021](https://www.gruan.org/gruan/editor/documents/paper/Sun2021_remotesensing-13-00173-v2.pdf)
  find that the RS41 may still have a dry bias of 1-1.5 % RH in the upper troposphere. At -50 °C that is
  about 1.6-2.4 points of RHi (own conversion). The figure is for a broad layer, not for cruise temperatures.
- In this repository the Madrid sonde of 2020-2022 (sensor not documented) read drier than IAGOS at cruise,
  in an indirect comparison ([contrails_iagos.md](contrails_iagos.md), section 4).
- Still to do: measure the RS41 bias by temperature band against IAGOS where both coincide in 2023-2024.

## Data rules

- Google data stays outside this MIT repository; only aggregate results are committed, with attribution.
  Detections are CC BY-NC-SA 4.0.
- IAGOS data is CC BY 4.0. Its data policy asks for an acknowledgement, and for an offer of co-authorship
  when IAGOS data carries weight in a publication.

## Known constraints (checked 2026-12-08)

- Validated (L2) IAGOS humidity ends in December 2024. Contrail detections start on 2024-09-24.
- IFS ENS open archive: 0.4° from 2023-01-18, 0.25° from February 2024 at the latest. Around cruise it has
  300, 250 and 200 hPa; 150 hPa only from 2025-01-14 12 UTC.
- Detections carry no altitude before 2026-11-07, so they verify a column, not a level.
- A missing detection does not mean there was no ISSR: no aircraft, cloud above, or a detector miss give
  the same result.
- IFS model cycles change between the periods used to fit and to verify.
- IAGOS 2024 was already opened as a test set in v0.6.1 (with GEFS); it is not a blind period.

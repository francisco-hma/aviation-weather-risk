# Aviation Weather Risk

English | [Español](README.es.md)

<!-- BEGIN badges -->
![Python 3.12](https://img.shields.io/badge/python-3.12-3776ab) ![License MIT](https://img.shields.io/badge/license-MIT-green) [![CI](https://github.com/francisco-hma/aviation-weather-risk/actions/workflows/ci.yml/badge.svg)](https://github.com/francisco-hma/aviation-weather-risk/actions/workflows/ci.yml) ![Airports 12](https://img.shields.io/badge/airports-12-informational) ![Hazards 5](https://img.shields.io/badge/hazards-5-informational) ![Languages EN/ES](https://img.shields.io/badge/languages-EN%20%7C%20ES-informational)
<!-- END badges -->

<!-- BEGIN opener -->
**What it is.** A research project that turns European and American ensemble weather forecasts into risk estimates for aviation at 12 Spanish airports and in Spanish airspace: runway crosswind, fog, in-flight icing and turbulence (these two, experimental over Spain — verified only with US pilot reports) and conditions for persistent contrails.

**What it is for.** To find out, and to check honestly, whether these forecasts can be made more reliable than the raw output of the models. It is a research and educational project: not for flight planning.

**Key result.** It predicts, with 30 % less error than the raw European and American ensemble forecasts, whether the crosswind will exceed the runway limit at Madrid-Barajas (walk-forward test over 2022-2026: each year is predicted using only the earlier ones).
<!-- END opener -->

<!-- BEGIN demo -->
**Live demo:** coming when the repository is made public.
<!-- END demo -->

![The 72-hour panel: traffic-light table of the 12 airports and the cruise layers over Spain (Spanish interface)](docs/img/phase7_panel_summary.png)

An independent research project that combines atmospheric physics, ensemble weather forecasting, statistical
post-processing and machine learning to estimate aviation weather hazards at 12 Spanish airports and in Spanish
airspace. It turns ECMWF and NOAA ensemble forecasts into aviation-specific risk estimates, verifies them against
historical observations and shows them in an interactive panel.

The forecast horizon depends on the hazard: runway wind every 3 hours up to 72 hours, fog the next night, icing and
clear-air turbulence 24 to 48 hours ahead, and conditions favourable to persistent contrails 24 to 36 hours ahead.
Wind, fog and ice-supersaturated air are calibrated probabilities; icing and turbulence are experimental risk scores
(*Experimental over Spain — verified only with US pilot reports*), verified only for ranking skill.

Independent Aerospace Engineering student project.

![Key results: wind error against the raw ensemble, icing and turbulence AUC against US pilot reports, and skill for conditions favourable to persistent contrails; historical results](docs/img/key_results.png)

> **Research and educational project.** Not an aeronautical meteorological service (ICAO Annex 3 /
> Regulation (EU) 2017/373); not for flight planning or operational use. Runway data from AIP España,
> AIRAC AMDT 11/26: not for navigation.

## Key results

<!-- BEGIN key-results -->
- **Runway wind, against the raw ensemble:** at Madrid and Málaga the final model has 30.0 % and 16.4 % less Brier error than the raw ECMWF + NOAA ensemble (phase-2 walk-forward test, 2022-2026); Brier skill score +0.47 and +0.59 over climatology, out to 72 h.
- **All 12 airports:** less error than the raw ensemble at 11 of 12; at the other 11, from -0.8 % to 38.0 % (Tenerife Norte is left out of the range: its figure mainly reflects a very poor uncorrected ensemble at that airport, see the table); descriptive retrospective figures, computed after the closed test was opened.
- **Fog:** Brier skill score +0.20 at Madrid for next night's low-visibility procedures; at the new airports only 2 of 9 are reportable.
- **Icing (US PIREPs)** (*Experimental over Spain — verified only with US pilot reports*): AUC 0.807 for the primary model (L1) and 0.821 for the delivered model (L2), against 0.720 for climatology; an experimental risk score, ranking skill only.
- **Clear-air turbulence (US PIREPs)** (*Experimental over Spain — verified only with US pilot reports*): AUC 0.766 against 0.637 for climatology.
- **Conditions favourable to persistent contrails:** BSS +0.31 against Madrid radiosondes and +0.48 against IAGOS airliner humidity; no contrail is verified.

| Hazard | What is forecast | Verified against | Skill of the final model (95 % CI) | Reference |
|---|---|---|---|---|
| Crosswind and tailwind | Calibrated probability that the runway's AIP crosswind or tailwind limit is exceeded, every 3 h up to 72 h | METAR (Madrid 24,065 and Málaga 34,458 cases) | Madrid BSS +0.467 [+0.427, +0.503] · Málaga BSS +0.593 [+0.558, +0.627] (2022-2026)<br>Ten more airports: mean BSS gain of +0.63 [+0.35, +1.30] over the previous model (2025-26, 8 of 10 reportable) | climatology; previous model |
| Fog and low visibility | Calibrated probability of low-visibility procedures at Madrid next night; elsewhere of visibility < 800 m | METAR (Madrid 790 nights) | Madrid BSS +0.200 [+0.081, +0.299] (Oct-Mar nights, 2022-2026)<br>Nine more airports: mean BSS gain of +0.114 [+0.063, +0.182] over the previous model (2025-26, 2 of 9 reportable) | climatology; previous model |
| In-flight icing | **Experimental over Spain — verified only with US pilot reports.** Experimental risk score (probability calibrated to the PIREP sample) of moderate or severe icing by flight level, 24-48 h | US pilot reports, PIREP (3,979 reports); no verification over Spain | AUC 0.821 [0.794, 0.847] (delivered model L2); primary model L1: AUC 0.807 [0.782, 0.834] | climatology, AUC 0.720 [0.687, 0.756] |
| Clear-air turbulence | **Experimental over Spain — verified only with US pilot reports.** Experimental risk score of moderate or worse turbulence, FL240-FL445, 24-48 h | US PIREP (14,148 reports); no verification over Spain | AUC 0.766 [0.747, 0.782] (primary and delivered model L1) | climatology, AUC 0.637 [0.613, 0.661] |
| Conditions favourable to persistent contrails | Calibrated probability of ice-supersaturated air (ISSR; contrails are not forecast) at 300, 250 and 200 hPa, 24-36 h | humidity: Madrid radiosondes (2,753 cases) and IAGOS airliners (1,063 segments); no contrail observed | BSS +0.307 [+0.265, +0.347] (soundings) · +0.475 [+0.376, +0.552] (IAGOS) | climatology |

BSS: Brier skill score against the reference (0 = no better than the reference, 1 = perfect). AUC: how well the probability ranks reported events above non-events (0.5 = chance). Intervals are 95 % block-bootstrap intervals. «Previous model»: the procedure of the phase that was scored earlier at those airports. «Calibrated probability»: the forecast probabilities were checked against how often the event was observed. «Experimental risk score»: only how well it ranks cases was checked, against US pilot reports; calibration to the atmosphere and skill over Spain are not claimed. «Primary model»: the one declared in advance; «delivered model»: the one chosen on validation.

**Verdicts of the rules declared in advance.** Wind: the phase-1 primary test beats climatology at Madrid and at Málaga; at the other airports the improvement is demonstrated (Holm). Fog: success at Madrid, no skill at Málaga; improvement demonstrated at the other airports. Icing: partial success (in the primary model the ensemble adds only +0.011 [+0.004, +0.017] AUC over the control member, below the 0.02 margin set in the plan). Turbulence: success. Contrails: success.
<!-- END key-results -->

### By airport

<!-- BEGIN airports-skill -->
The model the panel shows today, cell by cell, 2025-01-01 to 2026-11-30. Descriptive: computed after the closed test was opened, not a contrast declared in advance; the confirmatory check is the prospective window. A cell with fewer than 5 events in the period reads «not evaluable».

| Airport | Wind: BSS vs climatology | Wind: less error than the raw ensemble | Fog (visibility < 800 m, next night): BSS vs climatology |
|---|---|---|---|
| Madrid-Barajas (LEMD) ¹ | +0.27 [+0.19, +0.34] | 30.0 % [27.3, 32.4] ² | +0.08 [-0.14, +0.26] (10 events) |
| Málaga-Costa del Sol (LEMG) ¹ | +0.35 [+0.30, +0.41] | 16.4 % [13.8, 19.1] ² | +0.00 [-0.11, +0.05] (6 events) |
| Barcelona-El Prat (LEBL) | +0.32 [+0.25, +0.38] | 22.8 % [19.8, 25.5] | -0.00 [-0.01, +0.01] (8 events) |
| Palma de Mallorca (LEPA) | +0.49 [+0.43, +0.54] | 34.0 % [27.4, 40.4] | +0.09 [+0.05, +0.14] (20 events) |
| Alicante-Elche (LEAL) | +0.13 [+0.07, +0.19] | 10.5 % [-2.4, 24.3] | not evaluable (1 event) |
| Gran Canaria (GCLP) | +0.15 [-0.04, +0.27] | 25.7 % [-3.6, 49.2] | not evaluable (0 events); climatology shown |
| Tenerife Sur (GCTS) | +0.00 [-0.01, +0.02] | 2.6 % [1.0, 4.4] | not evaluable (1 event) |
| Tenerife Norte (GCXO) | +0.09 [-0.05, +0.17] | 89.3 % [83.5, 94.0] ⁴ | +0.14 [+0.10, +0.18] (86 events) |
| Valencia (LEVC) | +0.13 [+0.03, +0.21] | 9.3 % [2.0, 16.1] | not evaluable (3 events) |
| Sevilla (LEZL) | +0.38 [+0.30, +0.45] | -0.8 % [-8.3, 6.2] | not forecast ³ |
| Bilbao (LEBB) | +0.40 [+0.30, +0.47] | 3.2 % [-0.6, 6.6] | +0.04 [-0.03, +0.09] (18 events) |
| Ibiza (LEIB) | +0.59 [+0.55, +0.62] | 38.0 % [33.9, 41.9] | +0.01 [-0.01, +0.04] (6 events) |

¹ LEMD and LEMG were not in the closed test (prospective only): their figures are out of sample for the model but not blind. ² From the phase-2 test (2022-2026). ³ LEZL trained the phase-3 fog model, so it has no fog forecast of its own. ⁴ Tenerife Norte: the figure mainly reflects a very poor uncorrected ensemble at that airport.
<!-- END airports-skill -->

The pre-registered primary models, the method comparisons and every caveat, phase by phase:
[`docs/phases.md`](docs/phases.md). Per-airport seals of the closed test:
[`docs/airports_results.md`](docs/airports_results.md).

## Research contributions

1. **Aviation-specific post-processing.** Ensemble members are turned into hazard forecasts per runway end, per
   airport and per flight level, tied to real operating limits: each airport's AIP crosswind and tailwind limits,
   approximate low-visibility procedures from the METAR, flight-level events from pilot reports. A statistical model
   per airport and hazard (logistic regression, EMOS, gradient boosting or a small neural network, chosen on
   validation years) learns from past forecast errors.
2. **Atmospheric physics combined with statistical and machine-learning models.** Physical diagnostics (crosswind and
   tailwind on the runway ends, the Schmidt-Appleman criterion and humidity over ice, clear-air turbulence indices,
   icing potential) feed the statistical and machine-learning models, which are verified against the same references.
3. **Verification with pre-registered protocols.** Models, references and success rules frozen with SHA-256 before
   scoring (the exceptions are stated per phase under «How it is verified»), custody of the closed test, walk-forward
   references, block-bootstrap intervals, multiple-testing corrections, minimum-sample rules, and daily forecasts
   sealed with receipts. Reopened tests are declared, not hidden.
4. **An integrated interactive panel for the five hazards.** The 72-hour panel (generator, screens, seals) and the
   script that writes every number in these documents from `results/`.

**What comes from others**

- Forecasts: ECMWF IFS ENS and AIFS ENS (AIFS only tested in phase 2), NOAA GEFS, through the dynamical.org
  archive and NOAA open data on AWS. The project runs no weather model.
- Observations: METAR and PIREP (Iowa Environmental Mesonet), IGRA radiosondes, IAGOS, ERA5, OpenSky ADS-B;
  runways from AIP España; map layers and terrain as listed under Data.
- Methods: published techniques (EMOS, distributional networks, logistic regression, gradient boosting, the
  Schmidt-Appleman criterion, turbulence indices, block bootstrap, Holm and Benjamini-Hochberg corrections),
  cited under References. The contribution is their combination, their adaptation to these hazards and
  airports, and the verification; no new statistical method is claimed.
- Software: numpy, pandas, scipy, scikit-learn, PyTorch, xarray, Zarr, Icechunk, MapLibre, GSAP.

## What it does

- **Five hazards.** Crosswind and tailwind against each runway's limits, fog and low visibility, in-flight
  icing and clear-air turbulence (both *Experimental over Spain — verified only with US pilot reports*) and
  conditions favourable to persistent contrails.
- **Where.** 12 Spanish airports for the surface hazards; flight levels over the Iberian Peninsula, the
  Balearic Islands and the Canary Islands for the hazards aloft.
- **How far ahead.** Every 3 hours up to 72 hours for wind, the next night for fog, 24 to 48 hours aloft.
- **What it gives.** For wind, fog and ice-supersaturated air, a calibrated probability, not a yes or no: forecast
  probabilities match how often the event is observed. For icing and turbulence, an experimental risk score: only
  how well it ranks cases is verified, against US pilot reports, and nothing is verified over Spain. Contrails are
  not forecast: the output is the probability of air in which persistent contrails could last.
- **How it is checked.** Each model was frozen before its test data were scored; each skill figure has a
  95 % interval and a reference it has to beat.
- **Where to see it.** A static web panel, rebuilt every day, in English and Spanish.

## How it works

```mermaid
flowchart LR
    A["Ensemble members<br/>ECMWF IFS ENS + NOAA GEFS<br/>00 UTC run"] --> B["Physics<br/>runway-end crosswind,<br/>fog predictors,<br/>flight-level indices"]
    B --> C["Statistical post-processing<br/>per airport and hazard"]
    C --> D["Calibrated probabilities and<br/>experimental risk scores<br/>(horizon per hazard, up to 72 h)"]
    D --> E["72-hour panel<br/>static web page"]
    D --> F["Verification<br/>vs climatology, raw ensemble,<br/>previous model"]
    G["Observations<br/>METAR, PIREP, radiosondes, IAGOS"] --> F
```

1. **Ensemble input.** Each day's 00 UTC run of ECMWF IFS ENS and NOAA GEFS, read at the airports from the
   dynamical.org archive; GEFS pressure-level fields from NOAA's open-data bucket for the hazards aloft. Every
   member is kept: the spread is the information.
2. **Physics.** Each member is turned into what the hazard depends on: crosswind and tailwind on the AIP runway
   ends; near-surface humidity, stability and cloud for fog; temperature, humidity and icing potential at flight
   level; shear and Richardson-number turbulence indices; relative humidity over ice and the Schmidt-Appleman criterion.
3. **Statistical post-processing.** A model per hazard (logistic regression, EMOS, gradient boosting or a small
   neural network, chosen on validation years) learns from past forecast errors and turns the members into a
   probability (a risk score for icing and turbulence, whose calibration is only to the pilot-report sample).
   Nothing from a test period is used to fit or to choose.
4. **Panel.** A daily job captures the run, seals the forecasts and writes a static page that opens from disk.

## How it is verified

<!-- BEGIN verification -->
- **What this evidence is, and is not.** The project was built in a few days, with AI-assisted implementation. The historical tests are retrospective verification, with the models fixed before each opening of their test data; they are not a blind pre-registration. The only truly blind evidence is the prospective window that starts on 2026-12-03: its receipts make that checkable.
- **Frozen before scoring.** Each model, its reference and its success rule were fixed, with their SHA-256, before the test period was looked at, except in phases 1 and 2 (walk-forward tests with no sealed holdout and no opening registry). Not every test was opened only once: where a review forced a reopening, this is stated with the reason and the result of each opening (table below and [`docs/phases.md`](docs/phases.md)).
- **Out of sample.** Madrid and Málaga: walk-forward test by year (2022-2026). The other ten airports: a closed test from 2025-01-01 to 2026-11-30, held in custody and opened once (2026-12-02).
- **References to beat.** Walk-forward climatology (built from the past only), persistence, the raw ensemble and the previous model.
- **Uncertainty.** 7-day block bootstrap (10,000 resamples), with 14-day blocks as a sensitivity; Holm correction on the four headlines of the closed test.
- **Minimum sample.** A cell below the declared minimum sample is reported as «n/r», with no p-value; on the panel, a cell with fewer than 5 events reads «not evaluable», not «no skill».
- **Prospective window** (running since 2026-12-03). Wind: 46 weeks, to 2027-10-20. Fog: to 2028-03-31, opened once, not before 2028-04-03. Each daily pass is sealed with a receipt before its observation exists ([how](docs/phases.md#phase-7-sealed-passes-and-receipts)).
- **Against forecasters.** The official TAF of the 12 airports is captured every hour. The comparison protocol was fixed before any comparison ([`docs/taf_comparison_protocol.md`](docs/taf_comparison_protocol.md), SHA-256 `24fe1fd3173eee62…`); the comparison opens in 2027.

| Evaluation | Times the test was opened | Note |
|---|---|---|
| Phase 1: wind, Madrid and Málaga | walk-forward test with no sealed holdout; no opening registry | Primary result declared in advance; an erratum later re-scored the persistence reference, with no model changed. |
| Phase 2: wind post-processing | walk-forward test with no sealed holdout; no opening registry | Protocol frozen on GEFS-only development data before the IFS extraction finished. |
| Phase 3: fog at Madrid | once | Aggregate event counts of the test seasons (not skill) were seen while the design was written. |
| Phase 4: icing | twice | Review found a train/validation boundary leak; the primary numbers are identical in both runs. |
| Phase 5: clear-air turbulence | twice | Review found protocol problems; the headline agrees to the third decimal. |
| Phase 6 step 1: contrails (soundings) | twice, plus one re-score of persistence | Review found protocol defects; the primary result agrees to the third decimal. |
| Phase 6 step 2: contrails (IAGOS) | three times, plus two tables-only re-scores | Run 1 is invalid (a leakage bug); the step-1 model stayed frozen. |
| Phase 7: closed test of the ten airports | once | One earlier attempt was annulled before the seal, with no label read. |
| Prospective window | not opened yet | Passes sealed daily; opened when the window closes. |
<!-- END verification -->

Design documents: [`docs/airports_protocol.md`](docs/airports_protocol.md) (closed test) and the protocol of
each phase, linked from [`docs/phases.md`](docs/phases.md).

## The panel

<!-- BEGIN panel-short -->
A static web page, rebuilt every day after the forecast capture and opened from disk with no server. It shows the 12 airports and the hazards aloft over Spain for the next 72 hours, in English or Spanish. Each forecast carries a seal that says what its own test showed (for example «demonstrated» or «not evaluable»).

| Screen | What it shows |
|---|---|
| **Summary** | Traffic-light table of the airports for today, tomorrow and the day after, and a map of Spain with the cruise layers (top of this page). |
| **Airport** | Probability by hour, the AIP runways on the PNOA orthophoto with live wind, and the seal. |
| **En route** | Icing, turbulence or contrails by flight level. |
| **Route** | Vertical section between two airports, with the terrain, and what the aircraft meets in each phase of flight. |
| **History** | Past forecasts against what the METAR reported. |
| **Scoreboard** | Running score of the prospective window (provisional). |
| **Model performance** | Skill, calibration and the whole protocol. |

![Airport screen: LEBL wind, AIP runways on the PNOA orthophoto (Spanish interface)](docs/img/phase7_panel_airport_lebl.png)

![Route screen: LEMD to GCLP, vertical section with its terrain (Spanish interface)](docs/img/phase7_panel_route_lemd_gclp.png)

![En route screen: turbulence at FL300 (Spanish interface)](docs/img/phase7_panel_enroute_turbulence.png)

Colours are presentation thresholds with no operational authority: green below 10 %, amber 10 to 40 %, red from 40 %.

Build it with `scripts/phase7_panel.py daily` (also `build`, `check`, `zip`). Where each number comes from, the defaults and the licences: [`docs/panel.md`](docs/panel.md).
<!-- END panel-short -->

## Limitations

<!-- BEGIN limitations -->
- **Icing and turbulence are verified only over the contiguous US**, with pilot reports (3,979 and 14,148 reports). The maps over Spain use the same models with no verified skill there. PIREPs are subjective and follow traffic: only ranking skill (AUC) is claimed.
- **Not every output is a calibrated probability.** Icing and turbulence are experimental risk scores (AUC only, US PIREPs only); contrails are conditions favourable to persistence (ice-supersaturated air), not forecast contrails.
- **Descriptive figures.** The per-airport table and the comparison with the raw ensemble were computed after the closed test was opened, or on the phase-2 walk-forward test with no sealed holdout: they are descriptive retrospective results, not confirmatory ones; the prospective window is.
- **Contrails: the truth is humidity, not contrails.** One radiosonde station (Madrid) and 1,063 IAGOS segments. The raw GEFS is worse than climatology (BSS -0.164 [-0.209, -0.115]): all the skill comes from calibration. The traffic exposure of phase 6 is modelled, not observed.
- **Fog is rare.** Madrid's test had 53 nights with LVP in 790; at the new airports only 2 of 9 are reportable; 4 of the 23 panel cells read «not evaluable», among them Gran Canaria (GCLP), with 0 fog nights in 698, which shows climatology. Málaga has no fog skill (BSS +0.003 [-0.006, +0.008]).
- **Canary Islands wind.** The phase-1 method fails under the trade wind (BSS vs climatology: GCLP -1.70, GCXO -2.69). The final model does much better (table above), but its gain over climatology is not demonstrated at GCLP and GCXO.
- **Reopened tests.** The icing, turbulence and contrail tests were reopened after reviews (table under «How it is verified»): the reruns are corrected runs, not fresh holdouts.
- **Wind depends on the IFS gust.** The IFS ENS archive has no gust for runs 2024-04-01 to 2024-11-12; those cases are left out.
- **Panel limits.** Aloft it covers 24 to 48 h only; wind aloft starts at FL240; the scoreboard is provisional, not confirmatory.
<!-- END limitations -->

## Run it

```bash
python3.12 -m venv ~/.venvs/awr                                        # environment outside the repo
~/.venvs/awr/bin/pip install -r requirements.txt
~/.venvs/awr/bin/python -m pytest -q                                   # unit tests
~/.venvs/awr/bin/python scripts/render_readme.py --check               # numbers and key-results figure up to date?
~/.venvs/awr/bin/python scripts/phase7_panel.py daily                  # the 72-hour panel of today (also: build, check, zip)
~/.venvs/awr/bin/python scripts/phase1_crosswind.py                    # phase 1 end to end
~/.venvs/awr/bin/python scripts/phase1_crosswind.py --check-manifest   # inputs identical to the published run?
~/.venvs/awr/bin/python scripts/phase3_figures.py --final              # phase 3 figures from the saved results
~/.venvs/awr/bin/python scripts/phase4_icing.py --figures              # phase 4 figures from the saved results
~/.venvs/awr/bin/python scripts/phase5_turbulence.py --figures         # phase 5 figures from the saved results
~/.venvs/awr/bin/python scripts/phase6_contrails.py --figures          # phase 6 figures from the saved results
~/.venvs/awr/bin/python scripts/phase6_iagos.py rescore --note "..."   # phase 6 step 2 tables from saved inputs (the opening is closed)
```

Inputs (ensemble point series, METAR and the other observations) are read from `AWR_DATA_DIR`, outside the
repository; `results/phase1/input_manifest.json` lists every phase-1 input file with its SHA-256.

**Stack:** Python 3.12 · numpy, pandas, scipy, matplotlib · xarray, Zarr and Icechunk (cloud archives read
lazily) · pyarrow · scikit-learn and PyTorch on CPU (optional `ml` extra) · MapLibre and GSAP in the panel.

## Data and licences

<details>
<summary>Sources, uses and licences</summary>

<!-- BEGIN data -->
| Source | Use | Licence |
|---|---|---|
| ECMWF IFS ENS, AIFS ENS (open data, via the dynamical.org archive) | ensemble members, 00 UTC | CC BY 4.0 |
| NOAA GEFS (via dynamical.org) | ensemble members, 00 UTC | NOAA open data; archive CC BY 4.0 |
| NOAA GEFS upper-air fields (NODD, AWS Open Data) | wind, temperature, humidity, geopotential and icing potential by pressure level, phases 4 to 6 | NOAA open data |
| METAR, Iowa Environmental Mesonet | verification truth (LEMD, LEMG) and, in phase 3, training data from six more Spanish airports; 2005 onwards | public domain (IEM) |
| PIREP, Iowa Environmental Mesonet | icing and turbulence verification truth, US only, 2023 onwards | public domain (IEM) |
| IGRA v2.2 radiosondes, NOAA NCEI | ice-supersaturation verification truth, Madrid 08221 (and four more stations for training), phase 6 | NOAA open data (NCEI) |
| IAGOS-CORE time series (L2) and ancillary L4, AERIS, DOI 10.25326/06 | in-situ humidity on airliner cruise segments, ISSR verification truth over Iberia, phase 6 step 2 | CC BY 4.0 |
| ERA5 hourly data on pressure levels, Copernicus Climate Change Service (C3S) | analysis reference for the IAGOS comparison, phase 6 step 2 | Copernicus licence (free, with attribution) |
| OpenSky Network, Trino historical state vectors (ADS-B) | aircraft positions for the modelled traffic exposure, phase 6 step 3 | OpenSky terms: research, non-commercial use, citation required; no raw data redistributed |
| ENAIRE AIP España, AD 2 LEMD/LEMG | runway bearings, preferential configurations | see the licence notes |
| Panel map layers (online only): PNOA orthophoto (IGN), OpenFreeMap, OpenMapTiles, OpenStreetMap, Natural Earth | background of the airport and map screens of the 72-hour panel | CC BY 4.0 (PNOA); ODbL (OpenStreetMap data); public domain (Natural Earth); attribution shown on every map; see [`docs/panel.md`](docs/panel.md) |
| ETOPO 2022 Global Relief Model, 60 arc-second grid, NOAA NCEI | terrain under the vertical section of the Route screen of the 72-hour panel | public domain (NOAA NCEI); citation requested; see [`docs/DATA_LICENSES.md`](docs/DATA_LICENSES.md) |
| Official TAF, public API of the NOAA Aviation Weather Center | hourly capture for the later comparison with the model (amendment E-7) | public API without a key; few and spaced requests asked; no licence text found; raw responses not redistributed |
<!-- END data -->

</details>

Exact attribution for each source: [`docs/DATA_LICENSES.md`](docs/DATA_LICENSES.md). What exists and what
does not (phase 0 audit): [`docs/data_sources.md`](docs/data_sources.md).

## Repository layout

| Path | Content |
|---|---|
| `awr/` | Library: data access, physics, post-processing, verification, custody and receipts |
| `awr/panel/` | The 72-hour panel: site generator, screens, seals |
| `scripts/` | One entry point per phase; `render_readme.py` writes every number in these documents |
| `results/` | Published result files (CSV, JSON) by phase: the source of every figure |
| `docs/` | Method, results and limitations per hazard; protocols; data licences |
| `tests/` | Unit tests (pytest) and panel tests |

## Roadmap

<!-- BEGIN roadmap -->
- **Running: prospective window** (wind to 2027-10-20, fog to 2028-03-31). It decides whether the final model becomes the served model at every airport.
- **Running: official TAF capture**, for the comparison with the model from 2027.
- **Planned: phase 8**, nowcasting from 0 to 6 hours ahead, for wind and fog, hourly from +1 to +6 h and updated every 30 minutes, from METAR and satellite (radar if it proves feasible).
<!-- END roadmap -->

## Project history

The project was built in phases, each with a protocol frozen before its test:

| Phase | Content |
|---|---|
| 0 | Data audit and member collector |
| 1 | Runway-configuration wind criterion at Madrid and Málaga |
| 2 | Wind post-processing (EMOS, logistic regression, distributional network) |
| 3 | Fog and low-visibility procedures at Madrid and Málaga |
| 4 | In-flight icing by flight level |
| 5 | Clear-air turbulence by flight level |
| 6 | Persistent contrails: radiosondes, airliner humidity, modelled traffic exposure |
| 7 | Ten more airports (closed test), the 72-hour panel, prospective window, TAF capture |

The full record of each phase (primary results, method comparisons, reopenings and caveats) is in
[`docs/phases.md`](docs/phases.md).

## References

<details>
<summary>Papers behind the methods used, grouped by topic</summary>

<!-- BEGIN references -->
**Verification and statistics**

- Brier, G. W. (1950). Verification of forecasts expressed in terms of probability. *Monthly Weather Review*, 78(1), 1-3. <https://doi.org/10.1175/1520-0493(1950)078<0001:VOFEIT>2.0.CO;2> (Brier score)
- Gneiting, T. and Raftery, A. E. (2007). Strictly proper scoring rules, prediction, and estimation. *Journal of the American Statistical Association*, 102(477), 359-378. <https://doi.org/10.1198/016214506000001437> (proper scores, CRPS)
- Richardson, D. S. (2000). Skill and relative economic value of the ECMWF ensemble prediction system. *Quarterly Journal of the Royal Meteorological Society*, 126(563), 649-667. <https://doi.org/10.1002/qj.49712656313> (economic value)
- Dimitriadis, T., Gneiting, T. and Jordan, A. I. (2021). Stable reliability diagrams for probabilistic classifiers. *Proceedings of the National Academy of Sciences*, 118(8), e2016191118. <https://doi.org/10.1073/pnas.2016191118> (reliability diagrams)
- Wilson, E. B. (1927). Probable inference, the law of succession, and statistical inference. *Journal of the American Statistical Association*, 22(158), 209-212. <https://doi.org/10.1080/01621459.1927.10502953> (intervals of the calibration curves)
- Carlstein, E. (1986). The use of subseries values for estimating the variance of a general statistic from a stationary sequence. *The Annals of Statistics*, 14(3), 1171-1179. <https://doi.org/10.1214/aos/1176350057> (non-overlapping block resampling)
- Künsch, H. R. (1989). The jackknife and the bootstrap for general stationary observations. *The Annals of Statistics*, 17(3), 1217-1241. <https://doi.org/10.1214/aos/1176347265> (block bootstrap)
- Diebold, F. X. and Mariano, R. S. (1995). Comparing predictive accuracy. *Journal of Business & Economic Statistics*, 13(3), 253-263. <https://doi.org/10.1080/07350015.1995.10524599> (secondary comparisons)
- Holm, S. (1979). A simple sequentially rejective multiple test procedure. *Scandinavian Journal of Statistics*, 6(2), 65-70. (Holm correction)
- Benjamini, Y. and Hochberg, Y. (1995). Controlling the false discovery rate: a practical and powerful approach to multiple testing. *Journal of the Royal Statistical Society: Series B*, 57(1), 289-300. <https://doi.org/10.1111/j.2517-6161.1995.tb02031.x> (false discovery rate)

**Post-processing**

- Gneiting, T., Raftery, A. E., Westveld, A. H. and Goldman, T. (2005). Calibrated probabilistic forecasting using ensemble model output statistics and minimum CRPS estimation. *Monthly Weather Review*, 133(5), 1098-1118. <https://doi.org/10.1175/MWR2904.1> (EMOS)
- Thorarinsdottir, T. L. and Gneiting, T. (2010). Probabilistic forecasts of wind speed: ensemble model output statistics by using heteroscedastic censored regression. *Journal of the Royal Statistical Society: Series A*, 173(2), 371-388. <https://doi.org/10.1111/j.1467-985X.2009.00616.x> (truncated-normal EMOS for wind)
- Rasp, S. and Lerch, S. (2018). Neural networks for postprocessing ensemble weather forecasts. *Monthly Weather Review*, 146(11), 3885-3900. <https://doi.org/10.1175/MWR-D-18-0187.1> (distributional network)

**Physics of the hazards**

- Schumann, U. (1996). On conditions for contrail formation from aircraft exhausts. *Meteorologische Zeitschrift*, 5(1), 4-23. <https://doi.org/10.1127/metz/5/1996/4> (Schmidt-Appleman criterion, ice supersaturation)
- Murphy, D. M. and Koop, T. (2005). Review of the vapour pressures of ice and supercooled water for atmospheric applications. *Quarterly Journal of the Royal Meteorological Society*, 131(608), 1539-1565. <https://doi.org/10.1256/qj.04.94> (saturation vapour pressure)
- Sharman, R., Tebaldi, C., Wiener, G. and Wolff, J. (2006). An integrated approach to mid- and upper-level turbulence forecasting. *Weather and Forecasting*, 21(3), 268-287. <https://doi.org/10.1175/WAF924.1> (turbulence indices (Ellrod, Brown, Dutton as given in its appendix), GTG)
- Kim, S.-H., Chun, H.-Y., Kim, J.-H., Sharman, R. D. and Strahan, M. (2020). Retrieval of eddy dissipation rate from derived equivalent vertical gust included in Aircraft Meteorological Data Relay (AMDAR). *Atmospheric Measurement Techniques*, 13(3), 1373-1385. <https://doi.org/10.5194/amt-13-1373-2020> (lognormal mapping of indices to EDR)
- Schultz, P. and Politovich, M. K. (1992). Toward the improvement of aircraft-icing forecasts for the continental United States. *Weather and Forecasting*, 7(3), 491-500. <https://doi.org/10.1175/1520-0434(1992)007<0491:TTIOAI>2.0.CO;2> (icing thresholds (read through a secondary source))
<!-- END references -->

</details>

## About the author

Independent project by an Aerospace Engineering student at the Universidad Politécnica de Madrid (UPM). It is not
directed, funded or endorsed by UPM.

Research interests: computational engineering, aviation, atmospheric modelling, machine learning and probabilistic
forecasting.

Design, decisions and scientific judgement are the author's. Implementation was assisted by AI tools (Claude), with
review by OpenAI Codex.

<!-- BEGIN contact -->
**Contact:** [GitHub](https://github.com/francisco-hma) · [LinkedIn](https://www.linkedin.com/in/francisco-heras-mart%C3%ADnez-amo-4069b93b8)
<!-- END contact -->

---

Developed with the assistance of AI tools.

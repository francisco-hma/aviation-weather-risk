# Project history, phase by phase

English | [Español](phases.es.md)

The [README](../README.md) gives the final model of each hazard. This page keeps the full record: the results by airport, the
design of the verification with the times each test was opened, every limitation, and then, in the order the work was done, the
primary result declared in advance for each phase, the method comparisons, the reopenings and every caveat. Every figure is written by `scripts/render_readme.py` from
`results/`; the detailed method of each hazard is in the document linked at the end of its section.

> **Research and educational project.** Not an aeronautical meteorological service (ICAO Annex 3 /
> Regulation (EU) 2017/373); not for flight planning or operational use. Runway data from AIP España,
> AIRAC AMDT 11/26: not for navigation.

## What each output is

| Hazard | Kind of output | What is verified |
|---|---|---|
| Runway wind | Calibrated probability | Brier skill and reliability against METAR: Madrid and Málaga on a walk-forward test, ten more airports on a closed test |
| Fog and low visibility | Calibrated probability | Brier skill against METAR: skill declared in advance at Madrid only; at the new airports only those with enough fog nights are reportable (see the Phase 7 section) |
| In-flight icing | Experimental risk score: the probability is calibrated to the pilot-report sample, not to the atmosphere | Ranking skill (AUC) against US pilot reports; no skill is claimed over Spain; the primary model (declared in advance) and the delivered model (chosen on validation) are reported separately |
| Clear-air turbulence | Experimental risk score, as for icing | Ranking skill (AUC) against US pilot reports; no skill is claimed over Spain |
| Persistent contrails | Calibrated probability of ice-supersaturated air: *conditions favourable to persistent contrails*, not a contrail forecast | Brier skill against radiosonde and airliner humidity; no contrail is observed or verified; the traffic exposure is modelled |

Freezing and test openings differ by phase: phases 1 and 2 are walk-forward tests with no sealed holdout and no
opening registry, and the later phases were opened once, twice or three times; the table under «How it is verified»
below gives the count and the reason for each evaluation. The per-airport comparison with the raw
ensemble (Phase 7) is descriptive and retrospective, not a confirmatory result.

## Status by phase

<!-- BEGIN status -->
| Phase | Hazard / content | Status | Headline result | Details |
|---|---|---|---|---|
| 0 | Data audit, member collector | done | - | [`docs/data_sources.md`](data_sources.md) |
| 1 | Crosswind and runway-configuration wind criterion, LEMD/LEMG | done | E3 BSS LEMG +0.52 [+0.48, +0.55] · LEMD +0.16 [+0.11, +0.21] | [`docs/crosswind.md`](crosswind.md) |
| 2 | Post-processing (logistic, EMOS, distributional network) | done | E3 BSS vs climatology: LEMG L2 +0.593 [+0.558, +0.627] · LEMD L1c +0.467 [+0.427, +0.503] (conditional on IFS gust availability) | [`docs/phase2_results.md`](phase2_results.md) |
| 3 | Low visibility, fog and approximate LVP, LEMD/LEMG | done (success at LEMD; no skill at LEMG) | LEMD LVP, Oct-Mar nights: L1 BSS +0.169 [+0.081, +0.240] vs climatology | [`docs/fog.md`](fog.md) |
| 4 | In-flight icing by flight level | done | AUC 0.807 [0.782, 0.834] (US PIREPs; +0.087 vs climatology) | [`docs/icing.md`](icing.md) |
| 5 | Clear-air turbulence by flight level | done | AUC 0.766 [0.747, 0.782] (US PIREPs; +0.129 vs climatology) | [`docs/turbulence.md`](turbulence.md) |
| 6 | Persistent contrails | done (steps 1-3) | Step 1: L1 vs climatology BSS +0.307 [+0.265, +0.347] (Madrid soundings); step 2: frozen L1 vs climatology BSS +0.475 [+0.376, +0.552] (IAGOS), L1 - ERA5 -0.068 [-0.113, -0.030] | [`docs/contrails.md`](contrails.md) |
| 7 | Integrated 72-hour view per airport and route | in progress (closed test done; 72-hour panel built; prospective window running) | Closed 2025+ test, mean BSS(B) - BSS(A0): wind +0.63 [+0.35, +1.30] (8 of 10) · fog +0.114 [+0.063, +0.182] (2 of 9) | [`docs/airports_results.md`](airports_results.md) · [`docs/panel.md`](panel.md) |
<!-- END status -->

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

## Results by hazard

The final model of each hazard, with its reference and its interval; the highlights are on the [README](../README.md#results).

<!-- BEGIN key-results-table -->
| Hazard | What is forecast | Verified against | Skill of the final model (95 % CI) | Reference |
|---|---|---|---|---|
| Crosswind and tailwind | Calibrated probability that the runway's AIP crosswind or tailwind limit is exceeded, every 3 h up to 72 h | METAR (Madrid 24,065 and Málaga 34,458 cases) | Madrid BSS +0.467 [+0.427, +0.503] · Málaga BSS +0.593 [+0.558, +0.627] (2022-2026)<br>Ten more airports: mean BSS gain of +0.63 [+0.35, +1.30] over the previous model (without GCLP and GCXO, about +0.07; 2025-26, 8 of 10 reportable) | climatology; previous model |
| Fog and low visibility | Calibrated probability of low-visibility procedures at Madrid next night; elsewhere of visibility < 800 m | METAR (Madrid 790 nights) | Madrid BSS +0.200 [+0.081, +0.299] (Oct-Mar nights, 2022-2026)<br>Nine more airports: mean BSS gain of +0.114 [+0.063, +0.182] over the previous model (2025-26, 2 of 9 reportable) | climatology; previous model |
| In-flight icing | **Experimental over Spain — verified only with US pilot reports.** Experimental risk score (probability calibrated to the PIREP sample) of moderate or severe icing by flight level, 24-48 h | US pilot reports, PIREP (3,979 reports); no verification over Spain | AUC 0.821 [0.794, 0.847] (delivered model L2); primary model L1: AUC 0.807 [0.782, 0.834] | climatology, AUC 0.720 [0.687, 0.756] |
| Clear-air turbulence | **Experimental over Spain — verified only with US pilot reports.** Experimental risk score of moderate or worse turbulence, FL240-FL445, 24-48 h | US PIREP (14,148 reports); no verification over Spain | AUC 0.766 [0.747, 0.782] (primary and delivered model L1) | climatology, AUC 0.637 [0.613, 0.661] |
| Conditions favourable to persistent contrails | Calibrated probability of ice-supersaturated air (ISSR; contrails are not forecast) at 300, 250 and 200 hPa, 24-36 h | humidity: Madrid radiosondes (2,753 cases) and IAGOS airliners (1,063 segments); no contrail observed | BSS +0.307 [+0.265, +0.347] (soundings) · +0.475 [+0.376, +0.552] (IAGOS) | climatology |

BSS: Brier skill score against the reference (0 = no better than the reference, 1 = perfect). AUC: how well the probability ranks reported events above non-events (0.5 = chance). Intervals are 95 % block-bootstrap intervals. «Previous model»: the procedure of the phase that was scored earlier at those airports. «Calibrated probability»: the forecast probabilities were checked against how often the event was observed. «Experimental risk score»: only how well it ranks cases was checked, against US pilot reports; calibration to the atmosphere and skill over Spain are not claimed. «Primary model»: the one declared in advance; «delivered model»: the one chosen on validation.

**Verdicts of the rules declared in advance.** Wind: the phase-1 primary test beats climatology at Madrid and at Málaga; at the other airports the improvement is demonstrated (Holm). Fog: success at Madrid, no skill at Málaga; improvement demonstrated at the other airports. Icing: partial success (in the primary model the ensemble adds only +0.011 [+0.004, +0.017] AUC over the control member, below the 0.02 margin set in the plan). Turbulence: success. Contrails: success.
<!-- END key-results-table -->

## Results by airport

<!-- BEGIN airports-skill -->
The candidate model B, cell by cell, 2025-01-01 to 2026-11-30. The panel does not open with it everywhere: the sealed rule serves it only where the closed test demonstrated it, and the previous model A0 stays at the others (last column). Descriptive: computed after the closed test was opened, not a contrast declared in advance; the confirmatory check is the prospective window. A cell with fewer than 5 events in the period reads «not evaluable».

| Airport | Wind: BSS vs climatology | Wind: lower Brier score than the raw ensemble | Fog (visibility < 800 m, next night): BSS vs climatology | Wind: model the panel opens with |
|---|---|---|---|---|
| Madrid-Barajas (LEMD) ¹ | +0.27 [+0.19, +0.34] | 30.0 % [27.3, 32.4] ² | +0.08 [-0.14, +0.26] (10 events) | B |
| Málaga-Costa del Sol (LEMG) ¹ | +0.35 [+0.30, +0.41] | 16.4 % [13.8, 19.1] ² | +0.00 [-0.11, +0.05] (6 events) | B |
| Barcelona-El Prat (LEBL) | +0.32 [+0.25, +0.38] | 22.8 % [19.8, 25.5] | -0.00 [-0.01, +0.01] (8 events) | A0 (BSS +0.09) |
| Palma de Mallorca (LEPA) | +0.49 [+0.43, +0.54] | 34.0 % [27.4, 40.4] | +0.09 [+0.05, +0.14] (20 events) | B |
| Alicante-Elche (LEAL) | +0.13 [+0.07, +0.19] | 10.5 % [-2.4, 24.3] | not evaluable (1 event) | A0 (BSS +0.09) |
| Gran Canaria (GCLP) | +0.15 [-0.04, +0.27] | 25.7 % [-3.6, 49.2] | not evaluable (0 events); climatology shown | A0 (BSS -1.70) |
| Tenerife Sur (GCTS) | +0.00 [-0.01, +0.02] | 2.6 % [1.0, 4.4] | not evaluable (1 event) | A0 (BSS -0.01) |
| Tenerife Norte (GCXO) | +0.09 [-0.05, +0.17] | 89.3 % [83.5, 94.0] ⁴ | +0.14 [+0.10, +0.18] (86 events) | A0 (BSS -2.69) |
| Valencia (LEVC) | +0.13 [+0.03, +0.21] | 9.3 % [2.0, 16.1] | not evaluable (3 events) | A0 (BSS +0.06) |
| Sevilla (LEZL) | +0.38 [+0.30, +0.45] | -0.8 % [-8.3, 6.2] | not forecast ³ | B |
| Bilbao (LEBB) | +0.40 [+0.30, +0.47] | 3.2 % [-0.6, 6.6] | +0.04 [-0.03, +0.09] (18 events) | B |
| Ibiza (LEIB) | +0.59 [+0.55, +0.62] | 38.0 % [33.9, 41.9] | +0.01 [-0.01, +0.04] (6 events) | A0 (BSS +0.38) |

¹ LEMD and LEMG were not in the closed test (prospective only): their figures are out of sample for the model but not blind. ² From the phase-2 test (2022-2026). ³ LEZL trained the phase-3 fog model, so it has no fog forecast of its own. ⁴ Tenerife Norte: the figure mainly reflects a very poor uncorrected ensemble at that airport.
<!-- END airports-skill -->

## How it is verified

<!-- BEGIN verification -->
- **What this evidence is, and is not.** The project was built between 30 November and 10 December 2026, and AI tools wrote most of the code. The historical tests are retrospective verification, with the models fixed before each opening of their test data; they are not a blind pre-registration. The strongest evidence will come from the prospective window that started on 2026-12-03. Each forecast is sealed, with a receipt, before its observation exists. That is not the same as blind: the panel shows the author provisional scores.
- **Frozen before scoring.** Each model, its reference and its success rule were fixed, with their SHA-256, before the test period was looked at, except in phases 1 and 2 (walk-forward tests with no sealed holdout and no opening registry). Not every test was opened only once: where a review forced a reopening, this is stated with the reason and the result of each opening (table below and [`docs/phases.md`](phases.md)).
- **Out of sample.** Madrid and Málaga: walk-forward test by year (2022-2026). The other ten airports: a closed test from 2025-01-01 to 2026-11-30, held in custody and opened once (2026-12-02).
- **References to beat.** Walk-forward climatology (built from the past only), persistence, the raw ensemble and the previous model.
- **Uncertainty.** 7-day block bootstrap (10,000 resamples), with 14-day blocks as a sensitivity; Holm correction on the four headlines of the closed test.
- **Minimum sample.** A cell below the declared minimum sample is reported as «n/r», with no p-value; on the panel, a cell with fewer than 5 events reads «not evaluable», not «no skill».
- **Prospective window** (running since 2026-12-03). Wind: 46 weeks, to 2027-10-20. Fog: to 2028-03-31, opened once, not before 2028-04-03. Each daily pass is sealed with a receipt before its observation exists ([how](phases.md#phase-7-sealed-passes-and-receipts)).
- **Against forecasters.** The official TAF of the 12 airports is captured every hour. The comparison protocol was fixed before any comparison ([`docs/taf_comparison_protocol.md`](taf_comparison_protocol.md), SHA-256 `24fe1fd3173eee62…`); the comparison opens in 2027.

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

Design documents: [`airports_protocol.md`](airports_protocol.md) (closed test) and the protocol of each phase, linked
from its section below.

## Limitations in full

<!-- BEGIN limitations-full -->
- **Icing and turbulence are verified only over the contiguous US**, with pilot reports (3,979 and 14,148 reports). The maps over Spain use the same models with no verified skill there. Over Western Europe, against humidity measured by IAGOS airliners, the icing model did worse than the raw GEFS index: AUC 0.881 against 0.910 ([`docs/icing_europe.md`](icing_europe.md)). PIREPs are subjective and follow traffic: only ranking skill (AUC) is claimed.
- **Not every output is a calibrated probability.** Icing and turbulence are experimental risk scores (AUC only, US PIREPs only); contrails are conditions favourable to persistence (ice-supersaturated air), not forecast contrails.
- **Descriptive figures.** The per-airport table and the comparison with the raw ensemble were computed after the closed test was opened, or on the phase-2 walk-forward test with no sealed holdout: they are descriptive retrospective results, not confirmatory ones; the prospective window is.
- **Contrails: the truth is humidity, not contrails.** One radiosonde station (Madrid) and 1,063 IAGOS segments. The raw GEFS is worse than climatology (BSS -0.164 [-0.209, -0.115]): all the skill comes from calibration. The traffic exposure of phase 6 is modelled, not observed.
- **Fog is rare.** Madrid's test had 53 nights with LVP in 790; at the new airports only 2 of 9 are reportable; 4 of the 23 panel cells read «not evaluable», among them Gran Canaria (GCLP), with 0 fog nights in 698, which shows climatology. Málaga has no fog skill (BSS +0.003 [-0.006, +0.008]).
- **Canary Islands wind.** The phase-1 method fails under the trade wind (BSS vs climatology: GCLP -1.70, GCXO -2.69). The final model does much better (table above), but its gain over climatology is not demonstrated at GCLP and GCXO.
- **Reopened tests.** The icing, turbulence and contrail tests were reopened after reviews (table under «How it is verified»): the reruns are corrected runs, not fresh holdouts.
- **Wind depends on the IFS gust.** The IFS ENS archive has no gust for runs 2024-04-01 to 2024-11-12; those cases are left out.
- **Model upgrades during the period.** The IFS ENS changed cycle three times: 48r1 on 2023-06-27 (ENS 18 → 9 km), 49r1 on 2024-11-12 and 50r1 on 2026-05-12, so the link between forecasts and observations may not be stationary; the walk-forward mitigates it by refitting every year on the earlier years only, which follows an upgrade with a lag of up to one year. The frozen models of the closed test (trained before 2025) never saw 50r1: in that test the wind gain B - A0 was +0.48 [+0.25, +1.08] before 50r1 and +0.07 [+0.01, +0.11] after it, a descriptive split that also changes season, so it is not attributed to the cycle alone. At Madrid, refitting fog on the seasons after 48r1 only gave no gain ([`docs/fog.md`](fog.md)).
- **Panel limits.** Aloft it covers 24 to 48 h only; wind aloft starts at FL240; the scoreboard is provisional, not confirmatory.
- **Phase 8 deviations.** The 24-hour operational rehearsal was dropped and the satellite criterion was read on 24 emissions instead of 48, and the comparison of 48 archive-versus-live slots was not made: [`docs/nowcast.md`](nowcast.md#51-deviations-from-the-written-plan).
<!-- END limitations-full -->

## The panel

<!-- BEGIN panel-short -->
A static web page, rebuilt every day after the forecast capture and opened from disk with no server. It shows the 12 airports and the hazards aloft over Spain for the next 72 hours, in English or Spanish. Each forecast carries a seal that says what its own test showed (for example «demonstrated» or «not evaluable»).

| Screen | What it shows |
|---|---|
| **Summary** | The airports with a warning, each with its 72-hour curve, beside a map of Spain with the cruise layers (the animation at the top of the README). |
| **Airport** | The answer in one sentence, the AIP runways on the PNOA orthophoto with the wind across them, and the probability hour by hour. |
| **Flight** | Icing, turbulence and contrails between two airports, seen from the side with the terrain, or on a map by flight level. |
| **Does it work?** | Whether the percentages come true, a day it got right and a false alarm, and the whole protocol. |
| **Local panel only** | The next 6 hours, past forecasts against the METAR, and the provisional score of the prospective window. |
<!-- END panel-short -->

The screenshots, the colours and the build command are under «Phase 7: the 72-hour panel» below.

## What comes from others

- Forecasts: ECMWF IFS ENS and AIFS ENS (AIFS only tested in phase 2), NOAA GEFS, through the dynamical.org
  archive and NOAA open data on AWS. The project runs no weather model.
- Observations: METAR and PIREP (Iowa Environmental Mesonet), IGRA radiosondes, IAGOS, ERA5, OpenSky ADS-B;
  runways from AIP España; map layers and terrain as listed under Data.
- Methods: published techniques (EMOS, distributional networks, logistic regression, gradient boosting, the
  Schmidt-Appleman criterion, turbulence indices, block bootstrap, Holm and Benjamini-Hochberg corrections),
  cited under References. The contribution is their combination, their adaptation to these hazards and
  airports, and the verification; no new statistical method is claimed.
- Software: numpy, pandas, scipy, scikit-learn, PyTorch, xarray, Zarr, Icechunk, MapLibre, GSAP.

## Conclusions and future work

<!-- BEGIN conclusions -->
- **The most promising line is conditions favourable to persistent contrails.** It shows clear skill (retrospective; BSS against climatology +0.307 [+0.265, +0.347] with Madrid radiosondes and +0.475 [+0.376, +0.552] with IAGOS airliner humidity).
  - *Context from the literature:* Published studies estimate that small altitude changes for a few percent of flights could remove most of the contrail climate forcing in the region studied (Teoh et al. 2020, Japanese airspace).
  - *What AWR measured:* AWR measured only the skill of the conditions favourable to persistent contrails (not contrails observed, not climate impact, not avoidance).
  - *Future work:* verify against contrails actually observed in satellite imagery, extend to European airspace and estimate the climate impact that small re-routings could avoid.
- **Second: runway-wind post-processing**: 30.0 % and 16.4 % lower Brier score than the raw ensemble at Madrid and Málaga (retrospective: walk-forward test, no sealed holdout).
- **Honestly:** fog (a rare event; only 2 of 9 new airports are reportable) and icing and turbulence over Spain (verified only with US pilot reports) need more data or a European verification before skill can be claimed.
<!-- END conclusions -->

## Roadmap

<!-- BEGIN roadmap -->
- **Running:** the prospective window (wind to 2027-10-20, fog to 2028-03-31), which decides whether the final model becomes the served model at every airport, and the official TAF capture, for the comparison with the model from 2027.
- **Running: phase 8**, nowcasting from 0 to 6 hours for wind and fog at 12 airports, from METAR and the MSG satellite cloud products (cloud mask and cloud-top height; no night-fog infrared channel). Closed test done and opened once: 6 of the 6 principal comparisons are demonstrated; BSS against conditioned persistence 0.290 for wind and 0.061 for fog (a small gain in fog). Labels are not blind; the sealed confirmation is the prospective window of phase 8, which has produced no results yet. No additional predictive benefit was demonstrated from the satellite cloud products used. Method and limits: [`docs/nowcast.md`](nowcast.md).
- **After v1.0 (phase 8 and publication): v2.0, a verified probability of persistent-contrail regions (ISSR).** Not started. Scope: [`docs/v2-contrails-scope.md`](v2-contrails-scope.md).
  - Calibration of the IFS ENS ISSR probability, raw against humidity-corrected, with IAGOS 2023-24 as truth.
  - Published satellite detections used only to check discrimination (AUC), with a visibility filter (OpenSky traffic and MSG cloud mask) and the detection-rate range declared beforehand.
  - Vaisala RS41 radiosondes in the sealed prospective window, as a secondary metric with their dry bias declared.
  - Persistence (the IFS analysis 24 h earlier) as the reference.
  - Out of v2.0: flight-to-contrail attribution, an own detector, CoCiP except as context, an operational product.
<!-- END roadmap -->

## References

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
- Teoh, R., Schumann, U., Majumdar, A. and Stettler, M. E. J. (2020). Mitigating the climate forcing of aircraft contrails by small-scale diversions and technology adoption. *Environmental Science & Technology*, 54(5), 2941-2950. <https://doi.org/10.1021/acs.est.9b05608> (literature context on contrail mitigation; its figures are not reproduced here)
<!-- END references -->

## Repository layout

| Path | Content |
|---|---|
| `awr/` | Library: data access, physics, post-processing, verification, custody and receipts |
| `awr/panel/` | The 72-hour panel: site generator, screens, seals |
| `scripts/` | One entry point per phase; `render_readme.py` writes every number in these documents |
| `results/` | Published result files (CSV, JSON) by phase: the source of every figure |
| `docs/` | Method, results and limitations per hazard; protocols; data licences |
| `tests/` | Unit tests (pytest) and panel tests |

## Reproduce each phase

```bash
~/.venvs/awr/bin/python scripts/phase1_crosswind.py                    # phase 1 end to end
~/.venvs/awr/bin/python scripts/phase3_figures.py --final              # phase 3 figures from the saved results
~/.venvs/awr/bin/python scripts/phase4_icing.py --figures              # phase 4 figures from the saved results
~/.venvs/awr/bin/python scripts/phase5_turbulence.py --figures         # phase 5 figures from the saved results
~/.venvs/awr/bin/python scripts/phase6_contrails.py --figures          # phase 6 figures from the saved results
~/.venvs/awr/bin/python scripts/phase6_iagos.py rescore --note "..."   # phase 6 step 2 tables from saved inputs (the opening is closed)
```

**Stack:** Python 3.12 · numpy, pandas, scipy, matplotlib · xarray, Zarr and Icechunk (cloud archives read
lazily) · pyarrow · scikit-learn and PyTorch on CPU (optional `ml` extra) · MapLibre and GSAP in the panel.

## Phase 1: the runway-configuration wind criterion at Madrid and Málaga

<!-- BEGIN phase1 -->
> **Hazard 1 · runway-configuration wind criterion at Madrid and Málaga** (primary result, declared in advance: Brier skill score of E3 against a walk-forward climatology, nominal leads 9-72 h, 95 % block-bootstrap interval)
>
> - **Málaga (LEMG)** (scored leads 9-72 h): the probability from the pooled IFS ENS + GEFS ensemble, with a walk-forward speed correction, beats climatology: BSS +0.52 [+0.48, +0.55]; against persistence +0.49 [+0.45, +0.52]. Without the correction (pooled raw): +0.52 [+0.48, +0.55]; the walk-forward speed correction makes no clear difference (paired BSS difference, corrected - raw, -0.000 [-0.009, +0.007]).
> - **Madrid-Barajas (LEMD)** (scored leads 9-69 h): the probability from the pooled IFS ENS + GEFS ensemble, with a walk-forward speed correction, beats climatology: BSS +0.16 [+0.11, +0.21]; against persistence +0.14 [+0.10, +0.19]. Without the correction (pooled raw): +0.21 [+0.17, +0.27]; the walk-forward speed correction makes it worse (paired BSS difference, corrected - raw, -0.057 [-0.091, -0.023]).
> - 2,011 (LEMD) / 2,011 (LEMG) real 00 UTC ensemble runs, 30,902 (LEMD) / 44,178 (LEMG) forecast-observation pairs, no look-ahead (tested). Multi-model comparison: reported.
<!-- END phase1 -->

![Primary result: skill and reliability of P(E3) at Málaga and Madrid](img/phase1_headline.png)

Madrid-Barajas and Málaga keep a *preferential runway configuration* while the wind
allows it; the AIP (AD 2.20) gives the limit: 10 kt of tailwind and/or 20 kt of crosswind,
gusts included. **E3** is the event "that AIP wind criterion is exceeded", forecast as a
probability for every 3-hourly valid time up to 72 h ahead from the 00 UTC runs. Each
ensemble member gives a crosswind and tailwind on the AIP runway ends; the probability is
the fraction of members over the limit, pooled over models, with a minimal walk-forward
speed correction (declared in advance as the primary system; proper post-processing is
phase 2). Only leads of <!--v:min_lead-->9<!--/v--> h or more are scored: 09 UTC is the first valid time after the pooled
forecast is assumed in hand (07:40 UTC; the runs arrive 6 to 8 hours after the nominal
time). Lead is measured to the end of the 3-hour verifying window, so at the first lead part
of the window (06:00, 09:00] UTC has already elapsed. Scored leads reach <!--v:p.LEMD.lead_max-->69<!--/v--> h at Madrid (E3 there is
scored 07-23 local time only) and <!--v:p.LEMG.lead_max-->72<!--/v--> h at Málaga. Two references, both built from
the past only: a walk-forward climatology (prior years) and persistence (anchored on the
06 UTC observation); the speed correction uses prior valid days only. A TAF can only say
PROB30 or PROB40; this gives a continuous probability for the exact AIP threshold.

**What a reader should take from it:** at Málaga the pooled probability is skilful out to
72 h, with or without the correction, though its top probability bin is overconfident (mean
forecast <!--v:rel.LEMG.pool_cor.top_p-->98%<!--/v--> against <!--v:rel.LEMG.pool_cor.top_o-->88%<!--/v--> observed, corrected). At Madrid the pooled raw
ensemble is skilful (<!--v:p.LEMD.raw-->+0.21 [+0.17, +0.27]<!--/v-->) and the walk-forward speed correction makes it
worse (paired difference <!--v:p.LEMD.cor_minus_raw-->-0.057 [-0.091, -0.023]<!--/v-->): the corrected headline declared in advance
understates what the raw pool does there. GEFS alone has no skill at Madrid (it barely has
the airport's diurnal cycle of gusts). Replacing the one-factor correction with proper
post-processing is exactly what phase 2 is for.

Run it: `~/.venvs/awr/bin/python scripts/phase1_crosswind.py` (one command: verification, figures, tables and the
numbers on this page). Details, method and limitations: [`crosswind.md`](crosswind.md).

## Phase 2: wind post-processing

<!-- BEGIN phase2 -->
Phase 2 replaces the minimal correction of phase 1 with post-processing that learns from past errors: EMOS, logistic regression, a linear distributional regression (L1c) and a distributional network (L2), on IFS ENS + GEFS (`ifs_gefs`), tested walk-forward by year (2022-2026, leads 9 to 72 h). The level delivered at each airport is chosen on the validation year, never on the test. C is the walk-forward climatology and L0 the raw pooled ensemble.

**E3, conditional on IFS gust availability** (the IFS ENS archive has no gust for runs 2024-04-01 - 2024-11-12; those cases are out):

| Airport | Delivered level (chosen on validation) | Cases | BSS vs C | BSS vs L0 | BSS vs L0 without 2024 | Q2: L2 - L1cm (BS) |
|---|---|---|---|---|---|---|
| Málaga (LEMG) | L2 | 34,458 | +0.593 [+0.558, +0.627] | +0.164 [+0.138, +0.191] | +0.160 [+0.130, +0.188] | -0.0078 [-0.0096, -0.0063] |
| Madrid-Barajas (LEMD) | L1c | 24,065 | +0.467 [+0.427, +0.503] | +0.300 [+0.273, +0.324] | +0.304 [+0.278, +0.330] | -0.0000 [-0.0018, +0.0018] |

BSS vs L0 is the total gain of post-processing (per-model statistics, calendar, calibration and the gust coherence cap together); the network's non-linearity is credited only through Q2, which at Madrid is not distinguishable from zero.

**AIFS (Q3, E3 of both airports):** B - R -0.00020 [-0.00028, -0.00013] with placebo p = 0.048 (the smallest possible, 1/21); B - A +0.00076 [-0.00025, +0.00198]. AIFS gave a marginal improvement (0.3 %) over the recalibration in pooled E3; against the original forecast, inconclusive. A is L2, fixed by the protocol; the operational E3 level at Madrid is L1c.

**Limitations:** the result is conditional on IFS gust availability (2024 has fewer cases and the validation year for 2025 is shorter); two airports; the L0 reference weighs every member the same. Details, coverage and provenance in [`docs/phase2_results.md`](phase2_results.md).
<!-- END phase2 -->

## Phase 3: low visibility and fog

<!-- BEGIN phase3 -->
Low visibility and low ceiling trigger the Low Visibility Procedures (LVP) at Madrid-Barajas: fewer movements, CAT II/III approaches, extra fuel and alternates decided the evening before. Phase 3 gives the probability that the **next night (00-12 UTC)** has approximate LVP (the AIP criterion applied to the METAR: RVR of 700 m or less, visibility below 800 m without RVR, or ceiling below 300 ft), issued at 07:40 UTC from the 00 UTC IFS ENS and GEFS runs. None of the archived global ensembles forecasts visibility or low cloud, so a small statistical layer turns near-surface humidity, wind, stability, cloud and the GEFS ceiling into a probability; because Barajas has only a few fog nights per winter, it also learns from six fog-prone Spanish airports and keeps a three-parameter local layer for the Barajas criterion.

**Verification is Barajas and Málaga, METAR only.** Against walk-forward climatology and persistence on identical nights from October to March (test seasons 2022-23 to autumn 2026): 790 nights, 53 with approximate LVP, 117 weekly blocks for the bootstrap.

> **Headline (approximate LVP at Madrid-Barajas, next night, test 2022-2026):** Brier skill score of the joint logistic L1 against climatology **+0.169 [+0.081, +0.240]**; against persistence +0.164 [+0.089, +0.227]; better than both in each of the 5 seasons. Verdict by the rule declared in advance: **success**. The delivered model, chosen on validation (X-I4-hgb), gives +0.200 [+0.081, +0.299].

**Caveats, in the order they matter:**

- *Málaga has no skill.* No level beats the references at LEMG (LVP, all year: L1 +0.003 [-0.006, +0.008]); for visibility below 800 m L1 is worse than climatology (-0.099 [-0.206, -0.041]). The product is for Barajas.
- *Exposure before the freeze.* The test was opened once, but aggregate counts of the test seasons were seen while the design was written ([`docs/phase3_protocol.md`](phase3_protocol.md) section 6b): the design was fixed before any skill on the test seasons was seen, not without knowledge of their event counts.
- *Few nights, wide intervals.* With 53 LVP nights the interval of the primary result is about ±0.08 in BSS, and that of the delivered model is wider (+0.200 [+0.081, +0.299]). Climatology and persistence are tied (P against C +0.006 [-0.044, +0.053]).
- *GEFS alone is weak:* L1 on GEFS alone gives +0.074 [+0.026, +0.113], against +0.175 [+0.086, +0.242] on IFS alone; most of the information comes from IFS.
- *Test skill is lower than development skill.* The delivered model scores +0.335 [+0.298, +0.368] on the six training airports (visibility below 800 m; their labels were seen in development) against +0.200 [+0.081, +0.299] on the closed Barajas test, and those airports share nights and synoptic situations with Barajas.
- *Approximate LVP:* it is the METAR, not the tower's decision.

![Phase 3 headline: forecast probability and observed LVP nights, winter 2023-24 at Madrid](img/phase3_headline.png)

Details, limitations and reproduction: [`docs/fog.md`](fog.md); design: [`docs/phase3_protocol.md`](phase3_protocol.md).
<!-- END phase3 -->

## Phase 4: in-flight icing

<!-- BEGIN phase4 -->
In-flight icing is hard to see from the ground and today's charts (SIGWX, SIGMET, WAFS) are categorical
and deterministic. Phase 4 asks, for a cruise or holding level one to two days ahead, for a *probability*
of moderate-or-severe icing from the 31-member NOAA GEFS ensemble (temperature and humidity at 850-300 hPa
plus the NCEP icing-potential fields, interpolated to the flight level), with a ladder of models
from physical indices up to a ridge logistic regression, gradient boosting and a small network.

**Verification is US-only.** The only public, multi-year pilot-report (PIREP) archive covers the contiguous
US, so skill is scored there (Iowa Environmental Mesonet PIREPs, leads 24-48 h, 53 test runs, 3,979 reports: 819 moderate or severe, 3,160 explicit negatives). The route product is drawn for Spain, but **no skill is claimed over Spain**.

> **Headline (US PIREP test, 2025-2026):** AUC of the ensemble logistic L1 **0.807 [0.782, 0.834]**; against the walk-forward PIREP climatology +0.087 [+0.064, +0.111].

**Caveats, in the order they matter:**

- *Partial success by the rule declared in advance.* The ensemble adds +0.011 AUC over the same model fed only the control member (interval [+0.004, +0.017]), below the 0.02 margin fixed in the plan.
- *The test was opened twice* (a train/validation boundary leak found by review; [`docs/icing.md`](icing.md) section 11). The primary numbers are bit-identical in both runs.
- *The West does not beat climatology:* L1 - C -0.023 [-0.082, +0.041].

![Phase 4 headline: ROC on the US test and the Spanish route product](img/phase4_headline.png)

Details, limitations and reproduction: [`docs/icing.md`](icing.md).

**European addendum (v0.4.1): the frozen models against IAGOS profiles.** *The truth is a supercooled-saturation proxy (IAGOS humidity near saturation at -20..0 degC), not observed icing, and it is circular with forecasts built from the same temperature and humidity.* L1 and L2 of `v0.4.0`, unchanged, on 4,909 layers of 850-400 hPa over a France/Germany box and Iberia, 2023-2024 (257 saturated, 1,044 profiles); Frankfurt dominates, with 2,775 layers and 158 saturated.

> **Headline (rule declared in advance):** AUC of L2 **0.881 [0.850, 0.912]**. Against the IAGOS climatology (0.772 [0.730, 0.809]) +0.109 [+0.055, +0.167]: **advantage demonstrated over C_EU**. Against the raw GEFS index P (0.910 [0.884, 0.934]) -0.030 [-0.047, -0.009]: **worse than P**. Against the raw GEFS humidity H (0.916 [0.887, 0.940]) -0.035 [-0.062, -0.008]: **worse than H**.

- *The PIREP-calibrated models do not improve on the GEFS fields they are built from* on this European proxy. The sign holds on the control events SAT_dura and SAT_todo; in the sensitivities, "worse than P" in 10 of 12 and "worse than H" in 8 of 12, with 1 "advantage demonstrated" over H (window -20..-5 degC).
- *First formal scoring against real labels, not a strictly blind opening:* the exposure register (E1-E7) is in [`docs/phase4_iagos_protocol.md`](phase4_iagos_protocol.md).
- *The IAGOS refit* (R2, retrospective) does not meet the minimum sample on its test: descriptive, no verdict.

![Phase 4 European addendum: ROC of the six systems on the IAGOS layers](img/phase4_iagos_headline.png)

Details and limitations: [`docs/icing_europe.md`](icing_europe.md).
<!-- END phase4 -->

## Phase 5: clear-air turbulence

<!-- BEGIN phase5 -->
Clear-air turbulence (CAT) is forecast today with deterministic charts (SIGWX, SIGMET, WAFS). Phase 5 asks, for a flight level (FL240 to about FL445) one to two days ahead, for a *probability*
of moderate-or-worse turbulence from the 31-member NOAA GEFS ensemble (wind, temperature and geopotential at 400-100 hPa and their horizontal derivatives, turned into shear, Ellrod-type and Richardson-number indices and a GTG-type combination), with the same ladder of models as phase 4: from single indices up to a ridge logistic regression, gradient boosting and a small network.

**Verification is US-only.** Iowa Environmental Mesonet PIREPs are the only public, multi-year archive of turbulence reports, and they cover the contiguous US; skill is scored there (leads 24-48 h, 53 test runs, 14,148 reports: 8,572 moderate-or-worse turbulence, 5,576 explicit negatives). The route product is drawn for Spain, but **no skill is claimed over Spain**.

> **Headline (US PIREP test, 2025-2026):** AUC of the ensemble logistic L1 **0.766 [0.747, 0.782]**; against the walk-forward PIREP climatology +0.129 [+0.112, +0.145]; against the same model fed only the control member +0.033 [+0.023, +0.042]. Verdict by the rule declared in advance: **success** (margin over the best reference 0.033, above the 0.02 fixed in the plan).

**Caveats, in the order they matter:**

- *The test was opened twice* (the review found protocol problems, not numerical ones; [`docs/turbulence.md`](turbulence.md) section 12). The second run is a corrected run, not a fresh holdout: same people and same test period, with the protocol fixes in the code. The headline results agree to the third decimal (L1 AUC 0.766 [0.747, 0.783] in run 1, 0.766 [0.747, 0.782] in run 2; L1 - C +0.129 [+0.113, +0.145] and +0.129 [+0.112, +0.145]).
- *Contamination of the event and of the truth.* The verified event mixes convective and mountain-wave turbulence with CAT, and the reports almost never say which: restricted to reports typed CAT the L1 AUC is 0.801 [0.769, 0.831], and outside June-August with no convective word 0.761 [0.743, 0.780]. Also, in run 1 labels from the test period were read before the choices were frozen (the label cache, and 100 reports of the parser check sample, read by hand); nothing was fitted or scored on them, but they were read.
- *The truth is biased and there is no base rate.* PIREPs are subjective and follow traffic, and the positives outnumber the negatives because of who reports, not because of the atmosphere: only ranking skill (AUC) is claimed; probabilities are calibrated to the PIREP sample, not to the atmosphere.

![Phase 5 headline: ROC on the US test and the Spanish route section](img/phase5_headline.png)

Details, limitations and reproduction: [`docs/turbulence.md`](turbulence.md).
<!-- END phase5 -->

## Phase 6: persistent contrails

<!-- BEGIN phase6 -->
A persistent contrail lasts only where the air is ice-supersaturated (ISSR: relative humidity over ice of 100 % or more), and models say little about it. Step 1 of phase 6 asks, for the 300, 250 and 200 hPa levels one to two days ahead (leads 24 and 36 h), for a *probability* of ISSR from the 31-member NOAA GEFS ensemble, with a ladder of models from the raw ensemble up to a calibrated logistic regression on the ensemble.

**Verification is one station.** The truth is IGRA2 radiosondes at Madrid 08221 (test years 2023-2026, 2,753 cases with a sounding, 515 ISSR events, base rate 0.187, 205 seven-day blocks for the bootstrap). The maps and route sections over Spain are the same model applied elsewhere, **with no skill verified there**, and **no contrail is verified**.

> **Headline (Madrid sounding test, 2023-2026):** Brier skill score of the ensemble logistic L1 against climatology **+0.307 [+0.265, +0.347]**; against persistence +0.309 [+0.267, +0.349]; AUC 0.879. Verdict by the rule declared in advance: **success**.

**Caveats, in the order they matter:**

- *The test was opened twice* (the review found protocol defects, not result defects: issue-time cutoffs, persistence state and provenance; [`docs/contrails.md`](contrails.md) section 11), with the same frozen choices. The primary result of the first run is the same to the third decimal (+0.307 [+0.265, +0.347]). The persistence reference P was also re-scored once after a second review, with no model refitted: the second run is no longer a first opening.
- *The raw GEFS is no use for this:* the raw ensemble is worse than climatology (BSS -0.164 [-0.209, -0.115]) because it almost never supersaturates; all the skill comes from the calibration. And climatology and persistence are indistinguishable from each other (P against C -0.004 [-0.017, +0.009]).
- *The truth is weak:* sonde humidity is reconstructed from the dewpoint depression, with a coarse code and a poorly documented sensor, and a balloon point is compared with a 0.5-degree cell. It is skill against a radiosonde, not against observed contrails.
- *The delivered level (L1) was chosen on 2022;* on the test L4 is marginally better (+0.315).

![Phase 6 headline: reliability of P(ISSR) before and after the correction, and a forecast map at FL340](img/phase6_headline.png)

**Step 2: IAGOS in-situ humidity as a second truth.** The same step-1 model, frozen, is scored against humidity measured by airliners (IAGOS) on cruise segments of about 55 km over Iberia and the Canaries corridor, 2022-2024: 1,063 segments, 203 ISSR events on 33 event-days, 64 seven-day blocks.

> **Headline (IAGOS segments, step 2):** Brier skill score of the frozen L1 against climatology **+0.475 [+0.376, +0.552]**; the raw GEFS gives -0.182 [-0.307, -0.012]; paired Brier difference L1 - ERA5 analysis (a reference that knows the state at the valid time, not a forecast) **-0.068 [-0.113, -0.030]**.

**Caveats of step 2, in the order they matter:**

- *The 2024 test was opened three times* (run 1 is invalid: a leakage bug let the model read the observation; [`docs/contrails_iagos.md`](contrails_iagos.md) section 6), and the ladder's 2024 test set includes 801 segments whose humidity the first two openings had already read.
- *Training on IAGOS did not clearly beat the frozen model.* On the 2024 test L2_JOINT has a slightly better point Brier than the frozen L1 (0.0941 against 0.0952), but the difference is uncertain (-0.0012 [-0.0043, +0.0019]); the level chosen on validation, L1_JOINT, is worse than the frozen L1 (+0.0060 [+0.0012, +0.0111]).
- *Labels read without being scored.* The opening-3 code read 3,279 France segments of 2024 (a training-only area in the test year) and 743 segments without GEFS summaries; none entered a fit, a selection or a score. The code was hardened after the opening and was not re-run on IAGOS labels.
- *IAGOS measures humidity, not contrails,* and the sample is concentrated: 801 of the 1,063 segments are from 2024, there are only 33 event-days, and nearly all segments verify at 12 UTC.

![Phase 6 step 2: reliability on IAGOS segments and skill by subset](img/phase6_iagos_headline.png)

**Step 3: modelled traffic exposure (OpenSky).** *Modelled exposure, not observed contrails.* The frozen step-1 L1 is applied over the Iberian box (35-44.5 N, 10 W-4.5 E; 300, 250 and 200 hPa) for 36 valid hours at 12 UTC chosen by a rule on the forecasts only, and crossed with OpenSky cruise traffic (7.97 million km flown). It is descriptive: no score, no verdict, no verification.

> **Result (36 hours, shares weighted by kilometres flown; modelled exposure, not observed contrails):** 15.7 % [8.8, 24.0] of the kilometres were flown where the forecast P(ISSR) was 0.5 or more, and 43 % [30, 64] of those kilometres would have been in a lower class one model level away (50 hPa, about 1.8 km). The percentages are weighted by kilometres flown, not by flights or hours; the intervals are a bootstrap over the hours.

**Limitations of step 3, as they stand:**

- 36 hours at 12 UTC are not a climatology: the shares are not those of all 2023-2026 traffic.
- The adjacent level is 50 hPa (about 1.8 km), more than a usual level change. There is no Schmidt-Appleman condition (so no formation) and no recommendation to avoid anything: traffic control, fuel, sectors and weather are ignored.
- ADS-B coverage depends on the receivers: aircraft without ADS-B Out are absent, with gaps at the edges and over the sea.

![Phase 6 step 3: kilometres by level and class of P(ISSR), and avoidable kilometres (modelled exposure, not observed contrails)](img/phase6_opensky_exposure.png)

Details, limitations and reproduction: [`docs/contrails.md`](contrails.md) (step 1), [`docs/contrails_iagos.md`](contrails_iagos.md) (step 2) and [`docs/contrails_opensky.md`](contrails_opensky.md) (step 3).
<!-- END phase6 -->

## Phase 7: the new Spanish airports (closed 2025+ test)

<!-- BEGIN airports -->
The Spanish airports added after phase 1 (ten for wind, nine for fog) were scored on a closed 2025-2026 test, opened once. Four headlines declared in advance, Holm-corrected. Cases of the sealed test: wind 475,684, fog 12,554.

| Hazard | Headline | Estimate | 95 % interval (nominal, uncorrected) | Holm p | Reading | Reportable airports |
|---|---|---|---|---|---|---|
| Wind | Transfer: mean BSS of A0 against climatology C | -0.41 | [-1.11, -0.12] | 0.0030 | «peor» | 8 of 10 |
| Wind | Improvement: mean BSS(B) - BSS(A0) | +0.63 | [+0.35, +1.30] | 0.0004 | «demostrado» | 8 of 10 |
| Fog | Transfer: mean BSS of A0 against climatology C | -0.001 | [-0.066, +0.053] | 0.9310 | «no demostrado» | 2 of 9 |
| Fog | Improvement: mean BSS(B) - BSS(A0) | +0.114 | [+0.063, +0.182] | 0.0004 | «demostrado» | 2 of 9 |

Readings are the labels declared in advance: «demostrado» (Holm-corrected p of 0.05 or less, estimate on the good side), «peor» (the same, on the bad side), «no demostrado» (anything else) and «n/r» (cell below the minimum sample, p = 1). BSS is the Brier skill score against climatology; A0 is the phase-1 procedure and B the new global model. The interval is a 7-day block bootstrap and does not decide the reading.

**Limitations, first:**

- *In fog only 2 of 9 airports are reportable* (LEPA, GCXO): the rest do not reach the minimum sample of nights with and without fog.
- *In wind, A0 does not transfer to the trade-wind Canary Islands.* The mean BSS of A0 against C is dragged down by GCLP -1.70, GCXO -2.69; without them, the descriptive mean of the other 6 is +0.18.
- *The frozen rule serves A0 at GCLP and GCXO (wind), where A0 is demonstrably worse than climatology.* It is a consequence of the rule, which is not changed after the opening. What the panel shows is a separate decision (2 Dec 2026, with the test results known; replaced on 10 Dec 2026): the panel opens on the model the sealed rule serves (wind: GCLP, GCTS, GCXO, LEAL, LEBL, LEIB, LEVC: A0, LEBB, LEPA, LEZL: B; fog: GCLP, GCTS, LEAL, LEBB, LEBL, LEIB, LEPA, LEVC: A0, GCXO: B, except LEMG and LEMD, which stay on B), with the other model (V5 in wind, N7 in fog) one click away and labelled as a post hoc alternative that the rule does not serve. B keeps the seal its own test earned ("improvement not demonstrated at this airport" where B - C is not demonstrated); the comparison with the previous model A0 and with climatology C is also in the «Does it work?» screen. Its first version (E-3, post-hoc: climatology by default at these two airports, labelled "the previous model has no skill here", with a switch to the new model, labelled "improvement not demonstrated at this airport") was superseded the same day. The 2027 prospective window decides whether B becomes the served model.
- B is served at LEPA, LEZL, LEBB (wind) and GCXO (fog); A0 everywhere else.

Full per-airport table, the other limitations (list that is not the top 12, 2026 AIP applied backwards, assumed METAR latency, dependence on the IFS gust, opening attempt annulled before the seal) and deviations: [`docs/airports_results.md`](airports_results.md); design: [`docs/airports_protocol.md`](airports_protocol.md).
<!-- END airports -->

## Phase 7: the 72-hour panel

<!-- BEGIN panel -->
A static, interactive page regenerated every day after the prospective capture and opened from disk, with no server: the forecasts of 12 Spanish airports and the hazards aloft over Spain for the next 72 hours. Four main screens: **Summary** (a map with the cruise layers and the 72-hour curve of every airport with a warning), **Airport** (the answer in one sentence, AIP runways over the PNOA orthophoto with live wind, hour by hour), **Flight** (icing, turbulence and contrails along a flight seen from the side, or on a map by flight level) and **Does it work?** (reliability, two real days, skill, calibration and the whole protocol). The local panel adds the 0-6 h nowcast, **History** (forecast against METAR) and **Scoreboard** (provisional). English by default, Spanish with a switch.

![Summary screen of the panel (Spanish interface)](img/phase7_panel_summary.png)

![Airport screen, wind at Madrid, on the PNOA orthophoto (Spanish interface)](img/phase7_panel_airport.png)

![Flight screen, Madrid to Gran Canaria seen from the side, with its terrain, and compared at five heights (Spanish interface)](img/phase7_panel_flight.png)

![Does it work? screen: reliability and two real days (Spanish interface)](img/phase7_panel_works.png)

**What it shows.** Wind, at the ten airports added after phase 1: the page opens on the model the sealed rule serves (decision of 10 Dec 2026, `frozen_rule_default` of `awr/panel/data/posthoc.json`): A0 at GCLP, GCTS, GCXO, LEAL, LEBL, LEIB, LEVC; B (V5, the new global wind model) at LEBB, LEPA, LEZL. The other model is one click away on the airport screen (`m=alt` in the page address), labelled: V5 is a post hoc alternative, not the model the rule serves, and it reads «post hoc: better in the closed test, not verified blind» only where the closed test shows B better than A0, derived from the test results; where the rule serves B the alternative is the previous model A0. The wind of LEMD and LEMG is the phase-2 model already served, with no selector. Fog (decision of 10 Dec 2026, same criterion as wind): the page also opens on the model the sealed rule serves: A0 at GCLP, GCTS, LEAL, LEBB, LEBL, LEIB, LEPA, LEVC; B (N7, the new fog model) at GCXO; the other model is one click away, labelled as a post hoc alternative, not verified blind (the stronger label «better in the closed test» only where the contrast B minus A0 is demonstrated, as in wind). Two cells do not follow the rule and are left as they were: LEMG opens on B under E-6 (a rule fixed before it was computed, met only there) and LEMD on B (its A0 evidence is the phase-3 LVP event, while the panel shows V800 on night N1, so the served model and the event shown do not match); they have no closed test of the frozen B. GCLP (fog) shows the served A0 with its seal «n/r», printed next to the value: the 2025-26 test had 0 fog events there in 698 nights, so no skill can be judged («not evaluable», not skill); until 10 Dec 2026 the panel showed climatology there, a choice made after seeing the test, and the table below still counts that cell as climatology so that no count moves. Every cell keeps its own seal, and the seal of the model shown, e.g. «worse than climatology in the test», is printed next to the value; seals of the final model of each cell (B in wind), from `results/phase7/panel/switch.json`:

| Seal | Cells |
|---|---|
| demonstrated | 6 |
| procedure verified | 2 |
| not demonstrated | 4 |
| no evidence of its own | 2 |
| n/r | 8 |
| climatology | 1 |

Traffic-light colours are presentation thresholds with no operational authority: green below 10 %, amber 10 to 40 %, red from 40 %.

**Model performance.** Descriptive and retrospective, computed after the 2025+ test was opened (not a contrast of the plan; the confirmatory verification is the 2027 window): skill against climatology, by lead window (9-24, 27-48 and 51-72 h), calibration curves, and, in wind, the comparison with the raw IFS ENS + GEFS ensemble as «X % less error». Comparisons are reference only and never change the probability shown. In wind the final model has less error than the raw ensemble at 11 of 12 airports (95 % interval above zero at 8), from -0.8 % to 89.3 %; these are descriptive retrospective figures, not a confirmatory result, and the highest belongs to a single airport (GCXO), where it mainly reflects a very poor uncorrected ensemble at that airport. A cell with fewer than 5 events in the test reads «not evaluable»: 4 of the 23 wind and fog cells. Fog is not compared with the raw ensemble, which gives no probability of visibility. Sources: `results/phase7/panel/perf_final.json`, `vs_raw.json`, `results/phase7/descriptive_final/` and `results/phase7/descriptive_raw_ens/`.

**Limits.** Altitude covers 24 to 48 h only (L48) because of the download time; wind aloft exists only from FL240; the vertical section is a typical profile along a great circle, not a flight plan (its terrain is the highest ETOPO 2022 cell of each 0.05 degree box); icing and turbulence are verified only in the US and contrails are a modelled exposure; wind in knots is uncorrected members; the scoreboard is provisional, not confirmatory. Not an aeronautical meteorological service.

Where each number comes from, how to run it (`scripts/phase7_panel.py daily/build/check/zip`; `report` writes `<root>/build_report.json`; `scripts/phase7_panel_terrain.py` downloads the terrain) and the licences (PNOA of the IGN, CC BY 4.0; ETOPO 2022 of NOAA NCEI, public domain; OpenFreeMap, OpenMapTiles and OpenStreetMap; Natural Earth; MapLibre; GSAP; Geist): [`docs/panel.md`](panel.md).
<!-- END panel -->

## Phase 7: sealed passes and receipts

Every daily pass of the prospective window is sealed before the observation it will be scored against can exist. The
manifest of the pass (its inputs, models and forecasts, with their SHA-256) is committed and pushed to a separate
receipts repository, one commit per pass. The receipt is the server's own record of that push, with its time stamp, not
the commit date (the author sets that date); it is kept in the repository with the next push. When the window is
opened, each receipt is requested again and compared with the manifest. As a safeguard, if a receipt could no longer be
retrieved a week after the first push, every manifest also carries an RFC 3161 time stamp of its SHA-256, and the
earlier passes without a recoverable receipt are marked as reconstructed. The code is `awr/receipts.py`.

The historical tests are retrospective verification with the models fixed before each opening of their test data
(table under «How it is verified» above); the sealed passes are the only evidence that is blind by
construction.

## Phase 7: official TAF capture (amendment E-7)

<!-- BEGIN taf -->
From 2 Dec 2026 the official TAF of the 12 airports is captured every hour from the public API of the NOAA Aviation Weather Center (`awr/taf_capture.py`, `scripts/taf_capture.py`, launchd template `scripts/launchd/com.francisco.awr-taf.plist`), exactly as received, so that the model can later be compared with what forecasters actually issued. The comparison protocol was fixed on 2 Dec 2026, before any comparison: [`docs/taf_comparison_protocol.md`](taf_comparison_protocol.md), SHA-256 `24fe1fd3173eee62be4201858b5218cdd12a415cd4eb02ac2efd875c9dcd1a51`, time-stamped with RFC 3161 (freetsa.org) the same day. The capture runs until 2028-03-31; the comparison opens in 2027 (fog not before 2028-04-03). Nothing has been compared yet.
<!-- END taf -->

## Original scope (phase 0)

The plan as written at the start, before the data audit; the README describes what was built.

| # | Hazard | Where | Verification truth |
|---|---|---|---|
| 1 | Crosswind and the runway-configuration wind criterion | LEMD, LEMG | METAR |
| 2 | Low visibility and fog (LVP, CAT II/III) | LEMD, LEMG | METAR visibility and RVR |
| 3 | Clear-air turbulence | en route, by flight level | PIREPs (public archive covers the US only) |
| 4 | In-flight icing | en route, by flight level | PIREPs (US) |
| 5 | Persistent contrails | en route, by flight level | radiosondes / satellite contrail datasets |

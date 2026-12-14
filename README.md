# Aviation Weather Risk

English | [Español](README.es.md)

<!-- BEGIN badges -->
![Python 3.12](https://img.shields.io/badge/python-3.12-3776ab) ![License MIT](https://img.shields.io/badge/license-MIT-green) [![CI](https://github.com/francisco-hma/aviation-weather-risk/actions/workflows/ci.yml/badge.svg)](https://github.com/francisco-hma/aviation-weather-risk/actions/workflows/ci.yml) ![Airports 12](https://img.shields.io/badge/airports-12-informational) ![Hazards 5](https://img.shields.io/badge/hazards-5-informational) ![Languages EN/ES](https://img.shields.io/badge/languages-EN%20%7C%20ES-informational)
<!-- END badges -->

**Aviation Weather Risk (AWR)** turns European and American ensemble weather forecasts into calibrated risk estimates for aviation at 12 Spanish airports and in Spanish airspace, and checks them honestly against simple references.

<!-- BEGIN glance -->
**At a glance:** 12 airports · 5 hazards · ECMWF + NOAA ensembles · closed tests with sealed protocols · live 0-6 h nowcast every 30 min
<!-- END glance -->

<!-- BEGIN demo -->
## Interactive demo (static snapshot): <https://francisco-hma.github.io/aviation-weather-risk/>
<!-- END demo -->

![Tour of the 72-hour panel: summary map, scrubbing the 72-hour timeline, an airport card, the route LEMD to GCLP with its vertical profile and model performance](docs/img/panel_tour.gif)

> **Research and educational project.** Not an aeronautical meteorological service (ICAO Annex 3 /
> Regulation (EU) 2017/373); not for flight planning or operational use. Runway data from AIP España,
> AIRAC AMDT 11/26: not for navigation.

## Why it matters

Weather limits what aircraft can do at an airport and on a route, and raw ensemble forecasts do not come in the thresholds that matter there.
AWR turns them into risk estimates tied to real operating limits, and tests with sealed protocols whether they beat simple references.

## The five hazards

- 🌬️ **Runway wind:** wind beyond the E3 preferential runway-configuration criterion at Madrid and Málaga; at the other airports, the airport's own AIP rule where there is one (Barcelona, Palma, Ibiza) and a common crosswind or tailwind indicator elsewhere ([definitions](docs/crosswind.md)).
- 🌫️ **Fog:** low visibility that triggers low-visibility procedures (LVP).
- 🧊 **Icing:** supercooled water that ices an aircraft in flight (experimental over Spain).
- 🌀 **Turbulence:** clear-air turbulence at cruise levels (experimental over Spain).
- ✈️ **Persistent contrails:** air where contrails would last (ice-supersaturated): conditions, not observed contrails.

## Results in plain words

<!-- BEGIN plain-results -->
- 🌬️ **Runway wind.** Madrid-Barajas: 30 % lower Brier score than the raw ECMWF + NOAA ensemble, and Málaga 16 % (retrospective: walk-forward test 2022-2026, no sealed holdout). The other 10 airports: on average it improves on the previous model (averaged over the 8 that could be evaluated), with most of the gain coming from Gran Canaria and Tenerife Norte (closed test 2025-26).
- 🌫️ **Fog.** Madrid: Brier skill score +0.20 against climatology (retrospective: Oct-Mar nights 2022-2026). The other 9 airports: a demonstrated but small gain over the previous model, and only 2 of 9 can be reported (closed test 2025-26).
- 🧊 **Icing and turbulence.** AUC 0.82 for icing and 0.77 for turbulence, against 0.72 and 0.64 for climatology (retrospective, US pilot reports only; experimental over Spain).
- ✈️ **Conditions favourable to persistent contrails.** Brier skill score +0.31 with Madrid soundings and +0.48 with IAGOS airliner humidity, against climatology (retrospective). These are conditions, not observed contrails.
- ⏱️ **Nowcast 0-6 h.** Beats conditioned persistence for wind (BSS 0.29) and, modestly, for fog (BSS 0.06), in a closed test 2025-26, out of sample and pre-registered; the blind (prospective) confirmation is a separate window that has produced no results yet. No additional predictive benefit was demonstrated from the satellite cloud products used.
<!-- END plain-results -->

![Key results: Brier score against the raw ensemble for runway wind, icing and turbulence AUC against US pilot reports, and skill for conditions favourable to persistent contrails; retrospective results](docs/img/key_results.png)

## How it works

```mermaid
flowchart LR
  A["ECMWF IFS ENS + NOAA GEFS<br/>82 members, 00 UTC run"] --> B["Physics for each member<br/>by runway and by flight level"]
  B --> C["Statistical post-processing<br/>raw → logistic / EMOS → network,<br/>chosen on validation"]
  C --> D["Calibrated probability<br/>(experimental score for icing and turbulence)"]
  D --> E["72-hour panel"]
  O["Observations<br/>METAR, US pilot reports,<br/>radiosondes, IAGOS airliners"] -.-> V["Verification<br/>walk-forward, frozen tests,<br/>sealed prospective window"]
  D -.-> V
  M["METAR in real time + MSG clouds (level 2)"] --> N["Nowcast 0-6 h"]
  N --> E
  N -.-> V
```

![The «How it works» tab of the demo: the whole system in one picture](docs/img/how_it_works.png)

*The «How it works» tab of the [demo](https://francisco-hma.github.io/aviation-weather-risk/#s=how&l=en): one row per hazard, from the data to the verdict. It draws the data flow and each model's architecture, not why it gives each probability.*

## Key limitations

- **Icing and turbulence are verified only with US pilot reports**: they are experimental over Spain.
- **The historical tests are retrospective or closed** (the closed ones with labels already seen in aggregate); only the prospective window is blind.
- **Fog is rare and its gain is small**, concentrated in a few airports.

## Roadmap

<!-- BEGIN roadmap -->
- **Running:** the prospective window (wind to 2027-10-20, fog to 2028-03-31), which decides whether the final model becomes the served model at every airport, and the official TAF capture, for the comparison with the model from 2027.
- **Running: phase 8**, nowcasting from 0 to 6 hours for wind and fog at 12 airports, from METAR and the MSG satellite cloud products (cloud mask and cloud-top height; no night-fog infrared channel). Closed test done and opened once: 6 of the 6 principal comparisons are demonstrated; BSS against conditioned persistence 0.290 for wind and 0.061 for fog (a small gain in fog). Labels are not blind; the blind confirmation is the prospective window of phase 8, which has produced no results yet. No additional predictive benefit was demonstrated from the satellite cloud products used. Method and limits: [`docs/nowcast.md`](docs/nowcast.md).
- **After v1.0 (phase 8 and publication): v2.0, a verified probability of persistent-contrail regions (ISSR).** Not started. Scope: [`docs/v2-contrails-scope.md`](docs/v2-contrails-scope.md).
  - Calibration of the IFS ENS ISSR probability, raw against humidity-corrected, with IAGOS 2023-24 as truth.
  - Published satellite detections used only to check discrimination (AUC), with a visibility filter (OpenSky traffic and MSG cloud mask) and the detection-rate range declared beforehand.
  - Vaisala RS41 radiosondes in the sealed prospective window, as a secondary metric with their dry bias declared.
  - Persistence (the IFS analysis 24 h earlier) as the reference.
  - Out of v2.0: flight-to-contrail attribution, an own detector, CoCiP except as context, an operational product.
<!-- END roadmap -->

## About the author

Independent project by an Aerospace Engineering student at the Universidad Politécnica de Madrid (UPM). It is not
directed, funded or endorsed by UPM.

Research interests: computational engineering, aviation, atmospheric modelling, machine learning and probabilistic
forecasting.

Design, decisions and scientific judgement are the author's. How it was built: the author wrote the
protocols and took the decisions, and phases ran in parallel; implementation was assisted by AI tools (Claude), plus AI-assisted code review with OpenAI Codex; heavy computation ran on Kaggle notebooks alongside a laptop.

<!-- BEGIN contact -->
**Contact:** [GitHub](https://github.com/francisco-hma) · [LinkedIn](https://www.linkedin.com/in/francisco-heras-martinez-amo)
<!-- END contact -->

<details>
<summary>Full results table with intervals</summary>

## Key results

<!-- BEGIN key-results -->
| Hazard | Compared with | Result (95 % CI) | Verdict or status | Truth and scope |
|---|---|---|---|---|
| Runway wind, Madrid · Málaga | climatology (BSS) | +0.467 [+0.427, +0.503] · +0.593 [+0.558, +0.627] | retrospective walk-forward test 2022-2026, no sealed holdout | METAR |
| Runway wind, Madrid · Málaga | raw ECMWF + NOAA ensemble (% lower Brier score) | 30.0 % [27.4, 32.4] · 16.4 % [13.8, 19.1] | retrospective walk-forward test 2022-2026, no sealed holdout | METAR |
| Runway wind, all 12 airports | raw ECMWF + NOAA ensemble (% lower Brier score) | lower Brier score at 11 of 12 | descriptive, retrospective | METAR |
| Runway wind, 10 more airports | previous model A0 (mean BSS gain) | +0.63 [+0.35, +1.30]; without GCLP and GCXO, about +0.07¹ | demonstrated (Holm), 8 of 10 reportable | METAR, closed test 2025-26 |
| Fog (low-visibility procedures), Madrid | climatology (BSS) | declared L1 +0.169 [+0.081, +0.240] · delivered +0.200 [+0.081, +0.299] | success | METAR, Oct-Mar nights 2022-2026, retrospective; no skill at Málaga |
| Fog, 9 more airports | previous model A0 (mean BSS gain) | +0.114 [+0.063, +0.182] | demonstrated (Holm), 2 of 9 reportable | METAR, closed test 2025-26 |
| In-flight icing | climatology (AUC 0.720) | primary L1 0.807 [0.782, 0.834] · delivered L2 0.821 [0.794, 0.847] | partial success | US pilot reports only, retrospective (experimental over Spain) |
| Clear-air turbulence | climatology (AUC 0.637) | 0.766 [0.747, 0.782] | success | US pilot reports only, retrospective (experimental over Spain) |
| Persistent-contrail conditions, Madrid soundings | climatology (BSS) | +0.307 [+0.265, +0.347] | success | humidity, not observed contrails; retrospective |
| Persistent-contrail conditions, IAGOS airliners | climatology (BSS) | +0.475 [+0.376, +0.552] | success | humidity, not observed contrails; retrospective |
| Runway wind, nowcast 0-6 h, 12 airports | conditioned persistence (BSS; Brier difference) | BSS +0.290; Brier difference -0.0102 [-0.0111, -0.0094] | demonstrated (Holm) | METAR + MSG cloud products; closed test 2025-26, out of sample and pre-registered; labels not blind (the blind confirmation is the prospective window) |
| Fog (V800), nowcast 0-6 h, 11 airports | conditioned persistence (BSS; Brier difference) | BSS +0.061; Brier difference -0.00017 [-0.00026, -0.00010] | demonstrated (Holm), small gain | METAR + MSG cloud products; closed test 2025-26, pre-registered; labels not blind; only 2 of 11 airports reportable, and GCXO holds 56.5 % of the events |

¹ The mean is dominated by Gran Canaria (GCLP) and Tenerife Norte (GCXO), where A0 was much worse than climatology (BSS -1.70 and -2.69): they make 91 % of the gain; without them the descriptive mean of the other 6 is +0.07.

BSS: Brier skill score (0 = no better than the reference, 1 = perfect). AUC: ranking skill (0.5 = chance). Nowcast rows: BSS against conditioned persistence (the frequency of the event at each lead, given whether it was present in either of the last two usable reports), with no interval of its own in the results; the interval shown is for the Brier difference, nowcast minus persistence (negative = lower Brier score). The secondary contrast S2 showed no demonstrated contribution of the CLM/CTH L2 cloud products on the archive evaluated. Scope: retrospective = historical data with the models fixed before each opening, no blind test; closed test = sealed and opened once, with its labels already seen in aggregate; only the prospective window is blind.
<!-- END key-results -->

<img src="docs/img/phase2_reliability_readme.png" width="640" alt="Reliability of the probability that the wind exceeds the AIP runway-configuration criterion at Madrid and Málaga: raw ensemble against post-processed models, phase-2 test years">

*Wind beyond the AIP runway-configuration criterion (E3) at Madrid and Málaga, phase-2 test years (retrospective): the post-processed probabilities lie closer to the diagonal than the raw ensemble, most visibly at Madrid. Observed frequency is estimated with CORP (isotonic recalibration, no binning).*

The skill table by hazard, the verdicts of the rules declared in advance, per-airport results, the times each test was opened and the phase-by-phase record: [`docs/phases.md`](docs/phases.md#results-by-hazard).

</details>

<details>
<summary>How it is verified</summary>

## How it is verified

<!-- BEGIN verification-short -->
- **What this evidence is, and is not.** The project was built in a few weeks, with AI-assisted implementation. The historical tests are retrospective verification, with the models fixed before each opening of their test data; they are not a blind pre-registration. The only truly blind evidence is the prospective evidence below (two windows): its receipts make that checkable.
- **Frozen before scoring.** Each model, its reference and its success rule were fixed, with their SHA-256, before the test period was looked at, except in phases 1 and 2. Reopened tests are declared, with the reason.
- **Out of sample, against references.** Madrid and Málaga: walk-forward test by year (2022-2026). The other ten airports: a closed test from 2025-01-01 to 2026-11-30, opened once. References: walk-forward climatology, persistence, the raw ensemble and the previous model.
- **Uncertainty.** 7-day block bootstrap, Holm correction on the headlines of the closed test; below the declared minimum sample a cell is «n/r», with no p-value.
- **Phase 7 prospective window** (since 2026-12-03). Daily wind passes to 2027-10-20 and fog passes to 2028-03-31, each sealed with a receipt before its observation exists. Receipts are in [`awr-receipts`](https://github.com/francisco-hma/awr-receipts) (daily wind and fog manifests with RFC 3161 stamps and push receipts).
- **Phase 8 prospective window** (0-6 h nowcast, since 2026-12-10 00:50 UTC). Issues to 2027-10-27; not opened before 2027-10-31 06:00 UTC. Each issue is sealed with a manifest before its observation exists. Receipts are in [`awr-receipts-nowcast`](https://github.com/francisco-hma/awr-receipts-nowcast) (pre-registration, amendments A1-A4, TAF protocol, DigiCert/Sectigo stamps and one sealed manifest per issue).
- **Against forecasters.** The official TAF of the 12 airports is captured every hour; the comparison protocol was fixed before any comparison.

The full design and the times each test was opened: [`docs/phases.md`](docs/phases.md#how-it-is-verified).
<!-- END verification-short -->

</details>

<details>
<summary>Limitations</summary>

## Limitations

<!-- BEGIN limitations -->
- **Icing and turbulence are verified only over the contiguous US**, with pilot reports (3,979 and 14,148 reports).
- **Not every output is a calibrated probability.** Icing and turbulence are experimental risk scores (AUC only, US PIREPs only); contrails are conditions favourable to persistence (ice-supersaturated air), not forecast contrails.
- **Descriptive figures.** The per-airport table and the comparison with the raw ensemble were computed after the closed test was opened, or on the phase-2 walk-forward test with no sealed holdout: they are descriptive retrospective results, not confirmatory ones; the prospective window is.
- **Fog is rare.** Madrid's test had 53 nights with LVP in 790; at the new airports only 2 of 9 are reportable; 4 of the 23 panel cells read «not evaluable», among them Gran Canaria (GCLP), with 0 fog nights in 698, which shows climatology.
- **Canary Islands wind.** The phase-1 method fails under the trade wind (BSS vs climatology: GCLP -1.70, GCXO -2.69).
- **Model upgrades during the period.** The IFS ENS changed cycle three times: 48r1 on 2023-06-27 (ENS 18 → 9 km), 49r1 on 2024-11-12 and 50r1 on 2026-05-12, so the link between forecasts and observations may not be stationary; the walk-forward mitigates it by refitting every year on the earlier years only, which follows an upgrade with a lag of up to one year.
- **Phase 8 deviations.** The 24-hour operational rehearsal was dropped and the satellite criterion was read on 24 emissions instead of 48, and the comparison of 48 archive-versus-live slots was not made: [`docs/nowcast.md`](docs/nowcast.md#51-deviations-from-the-written-plan).

Every limitation, with its figures: [`docs/phases.md`](docs/phases.md#limitations-in-full).
<!-- END limitations -->

</details>

<details>
<summary>Contributions and conclusions</summary>

## Research contributions

1. **Aviation-specific post-processing.** Ensemble members become hazard forecasts per runway end, airport and flight
   level, tied to real operating limits: each airport's AIP crosswind and tailwind limits, approximate low-visibility
   procedures from the METAR, flight-level events from pilot reports.
2. **Atmospheric physics combined with statistical and machine-learning models.** Physical diagnostics (runway-end
   crosswind, the Schmidt-Appleman criterion, turbulence indices, icing potential) feed models that are verified
   against the same references.
3. **Verification with protocols frozen before testing.** Models, references and success rules frozen with SHA-256 before
   scoring, custody of the closed test, block-bootstrap intervals, minimum-sample rules and daily forecasts sealed with
   receipts. Reopened tests are declared, not hidden.
4. **An integrated interactive panel for the five hazards**, and the script that writes every number in these
   documents from `results/`.

**What comes from others.** The ECMWF and NOAA ensemble forecasts, the observations (METAR, PIREP, radiosondes,
IAGOS, ERA5, OpenSky, AIP España) and the published methods (EMOS, logistic regression, gradient boosting,
Schmidt-Appleman, block bootstrap, Holm). The project runs no weather model and claims no new statistical method:
the contribution is their combination, their adaptation to these hazards and airports, and the verification.
Sources and licences are listed below; the full attribution is in [`docs/phases.md`](docs/phases.md#what-comes-from-others).

## Conclusions and future work

<!-- BEGIN conclusions -->
- **The most promising line is conditions favourable to persistent contrails.** It shows clear skill (retrospective; BSS against climatology +0.307 [+0.265, +0.347] with Madrid radiosondes and +0.475 [+0.376, +0.552] with IAGOS airliner humidity).
  - *Context from the literature:* Published studies estimate that small altitude changes for a few percent of flights could remove most of the contrail climate forcing in the region studied (Teoh et al. 2020, Japanese airspace).
  - *What AWR measured:* AWR measured only the skill of the conditions favourable to persistent contrails (not contrails observed, not climate impact, not avoidance).
  - *Future work:* verify against contrails actually observed in satellite imagery, extend to European airspace and estimate the climate impact that small re-routings could avoid.
- **Second: runway-wind post-processing**: 30.0 % and 16.4 % lower Brier score than the raw ensemble at Madrid and Málaga (retrospective: walk-forward test, no sealed holdout).
- **Honestly:** fog (a rare event; only 2 of 9 new airports are reportable) and icing and turbulence over Spain (verified only with US pilot reports) need more data or a European verification before skill can be claimed.
<!-- END conclusions -->

</details>

<details>
<summary>Data and licences</summary>

## Data and licences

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
| EUMETSAT MSG L2 cloud mask and cloud-top height (Data Store) | satellite inputs of the 0-6 h nowcast, phase 8 | EUMETSAT Data Policy: Core product, CC BY 4.0, attribution required |
| EUMETView (EUMETSAT) SEVIRI images | panel display only | CC BY 4.0, attribution; see [`docs/DATA_LICENSES.md`](docs/DATA_LICENSES.md) |
| METAR in real time, NOAA Aviation Weather Center API | 0-6 h nowcast inputs, phase 8 | NWS public-domain disclaimer; not redistributed |
<!-- END data -->

Exact attribution for each source: [`docs/DATA_LICENSES.md`](docs/DATA_LICENSES.md). What exists and what
does not (phase 0 audit): [`docs/data_sources.md`](docs/data_sources.md).

</details>

<details>
<summary>References</summary>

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

</details>

<details>
<summary>Run it</summary>

## Run it

```bash
python3.12 -m venv ~/.venvs/awr                                        # environment outside the repo
~/.venvs/awr/bin/pip install -r requirements.txt
~/.venvs/awr/bin/python -m pytest -q                                   # unit tests
~/.venvs/awr/bin/python scripts/render_readme.py --check               # numbers and key-results figure up to date?
~/.venvs/awr/bin/python scripts/phase7_panel.py daily                  # the 72-hour panel of today (also: build, check, zip)
~/.venvs/awr/bin/python scripts/render_panel_tour.py                   # the animation at the top of this page (needs Chrome and ffmpeg)
~/.venvs/awr/bin/python scripts/phase1_crosswind.py --check-manifest   # inputs identical to the published run?
```

Inputs (ensemble point series, METAR and the other observations) are read from `AWR_DATA_DIR`, outside the
repository. The command of every phase, the stack and the repository layout:
[`docs/phases.md`](docs/phases.md#reproduce-each-phase).

</details>

---

Developed with the assistance of AI tools.

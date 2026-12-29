# Aviation Weather Risk

English | [Español](README.es.md)

**How likely is the wind to change the runways at Madrid-Barajas tomorrow?** This project answers with a probability, for 12 Spanish airports and up to 72 hours ahead. Then it checks whether those probabilities come true.

<!-- BEGIN demo -->
### [See the project page](https://francisco-hma.github.io/aviation-weather-risk/) · [Latest forecast](https://francisco-hma.github.io/aviation-weather-risk/live/index.html) · [Example of a windy day](https://francisco-hma.github.io/aviation-weather-risk/panel/index.html)
<!-- END demo -->

![Tour of the 72-hour panel: the map of Spain with the risk at each airport, the 72-hour timeline, an airport with the wind across its runways, and a flight seen from the side](docs/img/panel_tour.gif)

<!-- BEGIN contact -->
Francisco Heras Martínez-Amo, Aerospace Engineering student at UPM (Madrid) · [GitHub](https://github.com/francisco-hma) · [LinkedIn](https://www.linkedin.com/in/francisco-heras-martinez-amo)
<!-- END contact -->

<!-- BEGIN badges -->
![Python 3.12](https://img.shields.io/badge/python-3.12-3776ab) ![License MIT](https://img.shields.io/badge/license-MIT-green) [![CI](https://github.com/francisco-hma/aviation-weather-risk/actions/workflows/ci.yml/badge.svg)](https://github.com/francisco-hma/aviation-weather-risk/actions/workflows/ci.yml)
<!-- END badges -->

## Results

<!-- BEGIN plain-results -->
- **Wind at Madrid and Málaga.** 30 % and 16 % less error than the raw forecast of the European and American weather centres. When that forecast said 90 %, the wind crossed the limit 65 % of the time. When my model says 93 %, it happens 96 % of the time.
- **Air where contrails last.** I trained the model on weather balloons and tested it on 119 airliner flights that measured humidity. It has 48 % less error than using the usual frequency for the date, and given one stretch with that air and one without, it picks the right one 93 % of the time. It forecasts the conditions, not the contrails.
- **Wind in the next six hours.** 29 % less error than assuming nothing changes, and 8 % less than my own daily forecast.
<!-- END plain-results -->

![Two charts. Left: at Madrid, the raw forecast is overconfident and the corrected one follows the diagonal. Right: how much error the project removes in wind, fog and contrail conditions](docs/img/results.png)

*Error here means the Brier score, the average squared gap between a probability and what happened. Tests on past data; intervals and references are in the table at the end.*

## What did not work

<!-- BEGIN misses -->
- **Fog outside Madrid.** It is so rare that only 2 of 9 other airports had enough foggy nights to judge the forecast.
- **Icing in Europe.** Trained on US pilot reports, my model ranked European cases worse than an index NOAA already publishes (AUC 0.881 against 0.910).
- **Satellite clouds.** Adding them to the forecast of the next six hours gave no measurable improvement.
- **The final exam is still to come.** Everything above uses past data. Since 2026-12-03 I seal each daily forecast before its hour arrives; wind is scored after 2027-10-20 and fog after 2028-03-31.
<!-- END misses -->

## How it works

```mermaid
flowchart LR
  A["82 forecasts a night<br/>ECMWF + NOAA"] --> B["The wind, fog or ice limit<br/>of each runway or flight level"]
  B --> C["A model that learned<br/>from past errors"]
  C --> D["A probability<br/>in the 72-hour panel"]
  M["Airport reports and satellite clouds,<br/>every half hour"] --> N["Next six hours"]
  N --> D
  D -.-> V["Compared with what<br/>really happened"]
```

| Risk | The question | Checked against | State |
|---|---|---|---|
| Wind on the runway | Does the wind go past the limit published for the airport? | Airport reports (METAR) | Works at Madrid and Málaga; elsewhere better on average than the previous model |
| Fog | Will visibility drop below the low-visibility threshold tonight? | Airport reports (METAR) | Works at Madrid; too rare to judge at most others |
| Contrail conditions | Is there air on the route where a contrail would last? | Weather balloons and IAGOS airliners | Works |
| Icing | Is there supercooled water at this flight level? | US pilot reports | Experimental over Spain |
| Turbulence | Is there clear-air turbulence at cruise level? | US pilot reports | Experimental over Spain |

## Try it

The example runs on a small sample of real data that comes with the repository. It takes the raw forecast for Madrid, corrects it and draws the difference.

```bash
git clone https://github.com/francisco-hma/aviation-weather-risk && cd aviation-weather-risk
python3.12 -m venv .venv && .venv/bin/pip install certifi numpy pandas scipy matplotlib scikit-learn
.venv/bin/python examples/quickstart.py
```

## How it was built

I chose which hazards to study, at which airports and with which data. I asked to compare simple methods with neural networks and combinations of both, and to aim the improvements at what worked worst. I also decided to show what did not work. I built it with AI tools, which wrote most of the code and proposed the statistical details. The stack is Python (NumPy, pandas, scikit-learn, PyTorch), plain JavaScript for the panel, and free Kaggle notebooks for the heavy computing.

This is an independent student project, not endorsed by UPM or by any data provider. It is not an aeronautical weather service: do not use it for flight planning or navigation.

## In more depth

[Method and results, phase by phase](docs/phases.md) · [The panel](docs/panel.md) · [The next six hours](docs/nowcast.md) · [Contrail conditions](docs/contrails_iagos.md) · [What comes next](docs/v2-contrails-scope.md)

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
| Runway wind, nowcast 0-6 h, 12 airports | conditioned persistence (BSS; Brier difference) | BSS +0.290; Brier difference -0.0102 [-0.0111, -0.0094] | demonstrated (Holm) | METAR + MSG cloud products; closed test 2025-26, out of sample and pre-registered; labels not blind (the sealed confirmation is the prospective window) |
| Fog (V800), nowcast 0-6 h, 11 airports | conditioned persistence (BSS; Brier difference) | BSS +0.061; Brier difference -0.00017 [-0.00026, -0.00010] | demonstrated (Holm), small gain | METAR + MSG cloud products; closed test 2025-26, pre-registered; labels not blind; only 2 of 11 airports reportable, and GCXO holds 56.5 % of the events |

¹ The mean is dominated by Gran Canaria (GCLP) and Tenerife Norte (GCXO), where A0 was much worse than climatology (BSS -1.70 and -2.69): they make 91 % of the gain; without them the descriptive mean of the other 6 is +0.07. Against climatology, the new model averages +0.22.

BSS: Brier skill score (0 = no better than the reference, 1 = perfect). AUC: ranking skill (0.5 = chance). Nowcast rows: BSS against conditioned persistence (the frequency of the event at each lead, given whether it was present in either of the last two usable reports), with no interval of its own in the results; the interval shown is for the Brier difference, nowcast minus persistence (negative = lower Brier score). The secondary contrast S2 showed no demonstrated contribution of the CLM/CTH L2 cloud products on the archive evaluated. Scope: retrospective = historical data with the models fixed before each opening, no blind test; closed test = sealed and opened once, with its labels already seen in aggregate; only the forecasts of the prospective windows are sealed before their observation exists.
<!-- END key-results -->

Results by airport, the rules declared in advance and how many times each test was opened: [`docs/phases.md`](docs/phases.md#results-by-hazard).

</details>

<details>
<summary>How it is verified</summary>

## How it is verified

<!-- BEGIN verification-short -->
- **What this evidence is, and is not.** The project was built between 30 November and 10 December 2026, and AI tools wrote most of the code. The historical tests are retrospective verification, with the models fixed before each opening of their test data; they are not a blind pre-registration. The strongest evidence will come from the two prospective windows below. Each forecast is sealed, with a receipt, before its observation exists. That is not the same as blind: the panel shows the author provisional scores.
- **Frozen before scoring.** Each model, its reference and its success rule were fixed, with their SHA-256, before the test period was looked at, except in phases 1 and 2. Reopened tests are declared, with the reason.
- **Out of sample, against references.** Madrid and Málaga: walk-forward test by year (2022-2026). The other ten airports: a closed test from 2025-01-01 to 2026-11-30, opened once. References: walk-forward climatology, persistence, the raw ensemble and the previous model.
- **Uncertainty.** 7-day block bootstrap, Holm correction on the headlines of the closed test; below the declared minimum sample a cell is «n/r», with no p-value.
- **Phase 7 prospective window** (since 2026-12-03). Daily wind passes to 2027-10-20 and fog passes to 2028-03-31, each sealed with a receipt before its observation exists. Receipts are in [`awr-receipts`](https://github.com/francisco-hma/awr-receipts) (daily wind and fog manifests with RFC 3161 stamps and push receipts).
- **Phase 8 prospective window** (0-6 h nowcast, since 2026-12-10). No results yet. Each issue is sealed with a manifest before its observation exists. Receipts are in a separate repository, `awr-receipts-nowcast` (pre-registration, amendments A1-A4, TAF protocol, DigiCert/Sectigo stamps and one sealed manifest per issue), private until the window is scored because it holds the METAR reports of those days.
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

# Aviation Weather Risk

English | [Español](README.es.md)

Calibrated probabilities of aviation weather hazards from multi-model ensembles
(ECMWF IFS ENS, ECMWF AIFS ENS, NOAA GEFS), verified against two decades of METAR
observations with walk-forward references and block-bootstrap intervals.

<!-- BEGIN key-results -->
> **Hazard 1 · runway-configuration wind criterion at Madrid and Málaga** (primary result, declared in advance: Brier skill score of E3 against a walk-forward climatology, nominal leads 9-72 h, 95 % block-bootstrap interval)
>
> - **Málaga (LEMG)** (scored leads 9-72 h): the probability from the pooled IFS ENS + GEFS ensemble, with a walk-forward speed correction, beats climatology: BSS +0.52 [+0.48, +0.55]; against persistence +0.49 [+0.45, +0.52]. Without the correction (pooled raw): +0.52 [+0.48, +0.55]; the walk-forward speed correction makes no clear difference (paired BSS difference, corrected - raw, -0.000 [-0.009, +0.007]).
> - **Madrid-Barajas (LEMD)** (scored leads 9-69 h): the probability from the pooled IFS ENS + GEFS ensemble, with a walk-forward speed correction, beats climatology: BSS +0.16 [+0.11, +0.21]; against persistence +0.14 [+0.10, +0.19]. Without the correction (pooled raw): +0.21 [+0.17, +0.27]; the walk-forward speed correction makes it worse (paired BSS difference, corrected - raw, -0.057 [-0.091, -0.023]).
> - 2,011 (LEMD) / 2,011 (LEMG) real 00 UTC ensemble runs, 30,902 (LEMD) / 44,178 (LEMG) forecast-observation pairs, no look-ahead (tested). Multi-model comparison: reported.
<!-- END key-results -->

![Primary result: skill and reliability of P(E3) at Málaga and Madrid](docs/img/phase1_headline.png)

**Run it:** `~/.venvs/awr/bin/python scripts/phase1_crosswind.py` (one command: verification,
figures, tables and the numbers on this page). Details, method and limitations:
[`docs/crosswind.md`](docs/crosswind.md).

> **Research and educational project.** Not an aeronautical meteorological service (ICAO
> Annex 3 / Regulation (EU) 2017/373); not for flight planning or operational use. Runway
> data from AIP España, AIRAC AMDT 11/26: not for navigation.

## Status

<!-- BEGIN status -->
| Phase | Hazard / content | Status | Headline result | Details |
|---|---|---|---|---|
| 0 | Data audit, member collector | done | - | [`docs/data_sources.md`](docs/data_sources.md) |
| 1 | Crosswind and runway-configuration wind criterion, LEMD/LEMG | done | E3 BSS LEMG +0.52 [+0.48, +0.55] · LEMD +0.16 [+0.11, +0.21] | [`docs/crosswind.md`](docs/crosswind.md) |
| 2 | Post-processing (logistic, EMOS, distributional network) | in progress | - | - |
| 3 | Low visibility, fog and approximate LVP, LEMD/LEMG | done (success at LEMD; no skill at LEMG) | LEMD LVP, Oct-Mar nights: L1 BSS +0.169 [+0.081, +0.240] vs climatology | [`docs/fog.md`](docs/fog.md) |
| 4 | In-flight icing by flight level | done | AUC 0.807 [0.782, 0.834] (US PIREPs; +0.087 vs climatology) | [`docs/icing.md`](docs/icing.md) |
| 5 | Clear-air turbulence by flight level | done | AUC 0.766 [0.747, 0.782] (US PIREPs; +0.129 vs climatology) | [`docs/turbulence.md`](docs/turbulence.md) |
| 6 | Persistent contrails | done (step 1: Madrid soundings) | L1 vs climatology BSS +0.307 [+0.265, +0.347] | [`docs/contrails.md`](docs/contrails.md) |
| 7 | Integrated 72-hour view per airport and route | planned | - | - |
<!-- END status -->

## What phase 1 forecasts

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
worse (paired difference <!--v:p.LEMD.cor_minus_raw-->-0.057 [-0.091, -0.023]<!--/v-->): the pre-registered corrected headline
understates what the raw pool does there. GEFS alone has no skill at Madrid (it barely has
the airport's diurnal cycle of gusts). Replacing the one-factor correction with proper
post-processing is exactly what phase 2 is for.

## What phase 3 forecasts

<!-- BEGIN phase3 -->
Low visibility and low ceiling trigger the Low Visibility Procedures (LVP) at Madrid-Barajas: fewer movements, CAT II/III approaches, extra fuel and alternates decided the evening before. Phase 3 gives the probability that the **next night (00-12 UTC)** has approximate LVP (the AIP criterion applied to the METAR: RVR of 700 m or less, visibility below 800 m without RVR, or ceiling below 300 ft), issued at 07:40 UTC from the 00 UTC IFS ENS and GEFS runs. None of the archived global ensembles forecasts visibility or low cloud, so a small statistical layer turns near-surface humidity, wind, stability, cloud and the GEFS ceiling into a probability; because Barajas has only a few fog nights per winter, it also learns from six fog-prone Spanish airports and keeps a three-parameter local layer for the Barajas criterion.

**Verification is Barajas and Málaga, METAR only.** Against walk-forward climatology and persistence on identical nights from October to March (test seasons 2022-23 to autumn 2026): 790 nights, 53 with approximate LVP, 117 weekly blocks for the bootstrap.

> **Headline (approximate LVP at Madrid-Barajas, next night, test 2022-2026):** Brier skill score of the joint logistic L1 against climatology **+0.169 [+0.081, +0.240]**; against persistence +0.164 [+0.089, +0.227]; better than both in each of the 5 seasons. Verdict by the pre-registered rule: **success**. The delivered model, chosen on validation (X-I4-hgb), gives +0.200 [+0.081, +0.299].

**Caveats, in the order they matter:**

- *Málaga has no skill.* No level beats the references at LEMG (LVP, all year: L1 +0.003 [-0.006, +0.008]); for visibility below 800 m L1 is worse than climatology (-0.099 [-0.206, -0.041]). The product is for Barajas.
- *Exposure before the freeze.* The test was opened once, but aggregate counts of the test seasons were seen while the design was written ([`docs/phase3_protocol.md`](docs/phase3_protocol.md) section 6b): the design was fixed before any skill on the test seasons was seen, not without knowledge of their event counts.
- *Few nights, wide intervals.* With 53 LVP nights the interval of the primary result is about ±0.08 in BSS, and that of the delivered model is wider (+0.200 [+0.081, +0.299]). Climatology and persistence are tied (P against C +0.006 [-0.044, +0.053]).
- *GEFS alone is weak:* L1 on GEFS alone gives +0.074 [+0.026, +0.113], against +0.175 [+0.086, +0.242] on IFS alone; most of the information comes from IFS.
- *Test skill is lower than development skill.* The delivered model scores +0.335 [+0.298, +0.368] on the six training airports (visibility below 800 m; their labels were seen in development) against +0.200 [+0.081, +0.299] on the closed Barajas test, and those airports share nights and synoptic situations with Barajas.
- *Approximate LVP:* it is the METAR, not the tower's decision.

![Phase 3 headline: forecast probability and observed LVP nights, winter 2023-24 at Madrid](docs/img/phase3_headline.png)

Details, limitations and reproduction: [`docs/fog.md`](docs/fog.md); design: [`docs/phase3_protocol.md`](docs/phase3_protocol.md).
<!-- END phase3 -->

## What phase 4 forecasts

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

- *Partial success by the pre-registered rule.* The ensemble adds +0.011 AUC over the same model fed only the control member (interval [+0.004, +0.017]), below the 0.02 margin fixed in the plan.
- *The test was opened twice* (a train/validation boundary leak found by review; [`docs/icing.md`](docs/icing.md) section 11). The primary numbers are bit-identical in both runs.
- *The West does not beat climatology:* L1 - C -0.023 [-0.082, +0.041].

![Phase 4 headline: ROC on the US test and the Spanish route product](docs/img/phase4_headline.png)

Details, limitations and reproduction: [`docs/icing.md`](docs/icing.md).
<!-- END phase4 -->

## What phase 5 forecasts

<!-- BEGIN phase5 -->
Clear-air turbulence (CAT) is forecast today with deterministic charts (SIGWX, SIGMET, WAFS). Phase 5 asks, for a flight level (FL240 to about FL445) one to two days ahead, for a *probability*
of moderate-or-worse turbulence from the 31-member NOAA GEFS ensemble (wind, temperature and geopotential at 400-100 hPa and their horizontal derivatives, turned into shear, Ellrod-type and Richardson-number indices and a GTG-type combination), with the same ladder of models as phase 4: from single indices up to a ridge logistic regression, gradient boosting and a small network.

**Verification is US-only.** Iowa Environmental Mesonet PIREPs are the only public, multi-year archive of turbulence reports, and they cover the contiguous US; skill is scored there (leads 24-48 h, 53 test runs, 14,148 reports: 8,572 moderate-or-worse turbulence, 5,576 explicit negatives). The route product is drawn for Spain, but **no skill is claimed over Spain**.

> **Headline (US PIREP test, 2025-2026):** AUC of the ensemble logistic L1 **0.766 [0.747, 0.782]**; against the walk-forward PIREP climatology +0.129 [+0.112, +0.145]; against the same model fed only the control member +0.033 [+0.023, +0.042]. Verdict by the pre-registered rule: **success** (margin over the best reference 0.033, above the 0.02 fixed in the plan).

**Caveats, in the order they matter:**

- *The test was opened twice* (the review found protocol problems, not numerical ones; [`docs/turbulence.md`](docs/turbulence.md) section 12). The second run is a corrected run, not a fresh holdout: same people and same test period, with the protocol fixes in the code. The headline results agree to the third decimal (L1 AUC 0.766 [0.747, 0.783] in run 1, 0.766 [0.747, 0.782] in run 2; L1 - C +0.129 [+0.113, +0.145] and +0.129 [+0.112, +0.145]).
- *Contamination of the event and of the truth.* The verified event mixes convective and mountain-wave turbulence with CAT, and the reports almost never say which: restricted to reports typed CAT the L1 AUC is 0.801 [0.769, 0.831], and outside June-August with no convective word 0.761 [0.743, 0.780]. Also, in run 1 labels from the test period were read before the choices were frozen (the label cache, and 100 reports of the parser check sample, read by hand); nothing was fitted or scored on them, but they were read.
- *The truth is biased and there is no base rate.* PIREPs are subjective and follow traffic, and the positives outnumber the negatives because of who reports, not because of the atmosphere: only ranking skill (AUC) is claimed; probabilities are calibrated to the PIREP sample, not to the atmosphere.

![Phase 5 headline: ROC on the US test and the Spanish route section](docs/img/phase5_headline.png)

Details, limitations and reproduction: [`docs/turbulence.md`](docs/turbulence.md).
<!-- END phase5 -->

## What phase 6 forecasts

<!-- BEGIN phase6 -->
A persistent contrail lasts only where the air is ice-supersaturated (ISSR: relative humidity over ice of 100 % or more), and models say little about it. Step 1 of phase 6 asks, for the 300, 250 and 200 hPa levels one to two days ahead (leads 24 and 36 h), for a *probability* of ISSR from the 31-member NOAA GEFS ensemble, with a ladder of models from the raw ensemble up to a calibrated logistic regression on the ensemble.

**Verification is one station.** The truth is IGRA2 radiosondes at Madrid 08221 (test years 2023-2026, 2,753 cases with a sounding, 515 ISSR events, base rate 0.187, 205 seven-day blocks for the bootstrap). The maps and route sections over Spain are the same model applied elsewhere, **with no skill verified there**, and **no contrail is verified**.

> **Headline (Madrid sounding test, 2023-2026):** Brier skill score of the ensemble logistic L1 against climatology **+0.307 [+0.265, +0.347]**; against persistence +0.309 [+0.267, +0.349]; AUC 0.879. Verdict by the pre-registered rule: **success**.

**Caveats, in the order they matter:**

- *The test was opened twice* (the review found protocol defects, not result defects: issue-time cutoffs, persistence state and provenance; [`docs/contrails.md`](docs/contrails.md) section 11), with the same frozen choices. The primary result of the first run is the same to the third decimal (+0.307 [+0.265, +0.347]). The persistence reference P was also re-scored once after a second review, with no model refitted: the second run is no longer a first opening.
- *The raw GEFS is no use for this:* the raw ensemble is worse than climatology (BSS -0.164 [-0.209, -0.115]) because it almost never supersaturates; all the skill comes from the calibration. And climatology and persistence are indistinguishable from each other (P against C -0.004 [-0.017, +0.009]).
- *The truth is weak:* sonde humidity is reconstructed from the dewpoint depression, with a coarse code and a poorly documented sensor, and a balloon point is compared with a 0.5-degree cell. It is skill against a radiosonde, not against observed contrails.
- *The delivered level (L1) was chosen on 2022;* on the test L4 is marginally better (+0.315).

![Phase 6 headline: reliability of P(ISSR) before and after the correction, and a forecast map at FL340](docs/img/phase6_headline.png)

Details, limitations and reproduction: [`docs/contrails.md`](docs/contrails.md). Steps 2 and 3 (in-flight IAGOS humidity and traffic exposure) are not included.
<!-- END phase6 -->

## Data

| Source | Use | Licence |
|---|---|---|
| ECMWF IFS ENS, AIFS ENS (open data, via the dynamical.org archive) | ensemble members, 00 UTC | CC BY 4.0 |
| NOAA GEFS (via dynamical.org) | ensemble members, 00 UTC | NOAA open data; archive CC BY 4.0 |
| NOAA GEFS upper-air fields (NODD, AWS Open Data) | wind, temperature, humidity, geopotential and icing potential by pressure level, phases 4 to 6 | NOAA open data |
| METAR, Iowa Environmental Mesonet | verification truth (LEMD, LEMG) and, in phase 3, training data from six more Spanish airports; 2005 onwards | public domain (IEM) |
| PIREP, Iowa Environmental Mesonet | icing and turbulence verification truth, US only, 2023 onwards | public domain (IEM) |
| IGRA v2.2 radiosondes, NOAA NCEI | ice-supersaturation verification truth, Madrid 08221 (and four more stations for training), phase 6 | NOAA open data (NCEI) |
| ENAIRE AIP España, AD 2 LEMD/LEMG | runway bearings, preferential configurations | see the licence notes |

Exact attribution for each source: [`docs/DATA_LICENSES.md`](docs/DATA_LICENSES.md). The data
audit of phase 0 (what exists, what does not): [`docs/data_sources.md`](docs/data_sources.md).

## Scope

| # | Hazard | Where | Verification truth |
|---|---|---|---|
| 1 | Crosswind and the runway-configuration wind criterion | LEMD, LEMG | METAR |
| 2 | Low visibility and fog (LVP, CAT II/III) | LEMD, LEMG | METAR visibility and RVR |
| 3 | Clear-air turbulence | en route, by flight level | PIREPs (public archive covers the US only) |
| 4 | In-flight icing | en route, by flight level | PIREPs (US) |
| 5 | Persistent contrails | en route, by flight level | radiosondes / satellite contrail datasets |

## How to run

```bash
python3.12 -m venv ~/.venvs/awr                                        # environment outside the repo
~/.venvs/awr/bin/pip install -r requirements.txt
~/.venvs/awr/bin/python -m pytest -q                                   # unit tests
~/.venvs/awr/bin/python scripts/phase1_crosswind.py                    # phase 1 end to end
~/.venvs/awr/bin/python scripts/phase1_crosswind.py --check-manifest   # inputs identical to the published run?
~/.venvs/awr/bin/python scripts/render_readme.py --check               # numbers on this page up to date?
~/.venvs/awr/bin/python scripts/phase3_figures.py --final              # phase 3 figures from the saved results
~/.venvs/awr/bin/python scripts/phase4_icing.py --figures              # phase 4 figures from the saved results
~/.venvs/awr/bin/python scripts/phase5_turbulence.py --figures         # phase 5 figures from the saved results
~/.venvs/awr/bin/python scripts/phase6_contrails.py --figures          # phase 6 figures from the saved results
```

Inputs (ensemble point series and METAR) are read from `AWR_DATA_DIR`, outside the
repository; `results/phase1/input_manifest.json` lists every input file with its SHA-256.

## Stack

Python 3.12 · numpy, pandas, scipy, matplotlib · xarray, Zarr and Icechunk (cloud
archives read lazily) · pyarrow · scikit-learn (gradient boosting) and PyTorch, CPU
(small networks) in the optional `ml` extra.

---

Developed with the assistance of AI tools.

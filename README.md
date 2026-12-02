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
| 2 | Post-processing (logistic, EMOS, distributional network) | done | E3 BSS vs climatology: LEMG L2 +0.593 [+0.558, +0.627] · LEMD L1c +0.467 [+0.427, +0.503] (conditional on IFS gust availability) | [`docs/phase2_results.md`](docs/phase2_results.md) |
| 3 | Low visibility, fog and approximate LVP, LEMD/LEMG | done (success at LEMD; no skill at LEMG) | LEMD LVP, Oct-Mar nights: L1 BSS +0.169 [+0.081, +0.240] vs climatology | [`docs/fog.md`](docs/fog.md) |
| 4 | In-flight icing by flight level | done | AUC 0.807 [0.782, 0.834] (US PIREPs; +0.087 vs climatology) | [`docs/icing.md`](docs/icing.md) |
| 5 | Clear-air turbulence by flight level | done | AUC 0.766 [0.747, 0.782] (US PIREPs; +0.129 vs climatology) | [`docs/turbulence.md`](docs/turbulence.md) |
| 6 | Persistent contrails | done (steps 1-3) | Step 1: L1 vs climatology BSS +0.307 [+0.265, +0.347] (Madrid soundings); step 2: frozen L1 vs climatology BSS +0.475 [+0.376, +0.552] (IAGOS), L1 - ERA5 -0.068 [-0.113, -0.030] | [`docs/contrails.md`](docs/contrails.md) |
| 7 | Integrated 72-hour view per airport and route | in progress (closed test done; 72-hour panel built; prospective window running) | Closed 2025+ test, mean BSS(B) - BSS(A0): wind +0.63 [+0.35, +1.30] (8 of 10) · fog +0.114 [+0.063, +0.182] (2 of 9) | [`docs/airports_results.md`](docs/airports_results.md) · [`docs/panel.md`](docs/panel.md) |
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

## What phase 2 adds

<!-- BEGIN phase2 -->
Phase 2 replaces the minimal correction of phase 1 with post-processing that learns from past errors: EMOS, logistic regression, a linear distributional regression (L1c) and a distributional network (L2), on IFS ENS + GEFS (`ifs_gefs`), tested walk-forward by year (2022-2026, leads 9 to 72 h). The level delivered at each airport is chosen on the validation year, never on the test. C is the walk-forward climatology and L0 the raw pooled ensemble.

**E3, conditional on IFS gust availability** (the IFS ENS archive has no gust for runs 2024-04-01 - 2024-11-12; those cases are out):

| Airport | Delivered level (chosen on validation) | Cases | BSS vs C | BSS vs L0 | BSS vs L0 without 2024 | Q2: L2 - L1cm (BS) |
|---|---|---|---|---|---|---|
| Málaga (LEMG) | L2 | 34,458 | +0.593 [+0.558, +0.627] | +0.164 [+0.138, +0.191] | +0.160 [+0.130, +0.188] | -0.0078 [-0.0096, -0.0063] |
| Madrid-Barajas (LEMD) | L1c | 24,065 | +0.467 [+0.427, +0.503] | +0.300 [+0.273, +0.324] | +0.304 [+0.278, +0.330] | -0.0000 [-0.0018, +0.0018] |

BSS vs L0 is the total gain of post-processing (per-model statistics, calendar, calibration and the gust coherence cap together); the network's non-linearity is credited only through Q2, which at Madrid is not distinguishable from zero.

**AIFS (Q3, E3 of both airports):** B - R -0.00020 [-0.00028, -0.00013] with placebo p = 0.048 (the smallest possible, 1/21); B - A +0.00076 [-0.00025, +0.00198]. AIFS gave a marginal improvement (0.3 %) over the recalibration in pooled E3; against the original forecast, inconclusive. A is L2, fixed by the protocol; the operational E3 level at Madrid is L1c.

**Limitations:** the result is conditional on IFS gust availability (2024 has fewer cases and the validation year for 2025 is shorter); two airports; the L0 reference weighs every member the same. Details, coverage and provenance in [`docs/phase2_results.md`](docs/phase2_results.md).
<!-- END phase2 -->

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

**Step 2: IAGOS in-situ humidity as a second truth.** The same step-1 model, frozen, is scored against humidity measured by airliners (IAGOS) on cruise segments of about 55 km over Iberia and the Canaries corridor, 2022-2024: 1,063 segments, 203 ISSR events on 33 event-days, 64 seven-day blocks.

> **Headline (IAGOS segments, step 2):** Brier skill score of the frozen L1 against climatology **+0.475 [+0.376, +0.552]**; the raw GEFS gives -0.182 [-0.307, -0.012]; paired Brier difference L1 - ERA5 analysis (a reference that knows the state at the valid time, not a forecast) **-0.068 [-0.113, -0.030]**.

**Caveats of step 2, in the order they matter:**

- *The 2024 test was opened three times* (run 1 is invalid: a leakage bug let the model read the observation; [`docs/contrails_iagos.md`](docs/contrails_iagos.md) section 6), and the ladder's 2024 test set includes 801 segments whose humidity the first two openings had already read.
- *Training on IAGOS did not clearly beat the frozen model.* On the 2024 test L2_JOINT has a slightly better point Brier than the frozen L1 (0.0941 against 0.0952), but the difference is uncertain (-0.0012 [-0.0043, +0.0019]); the level chosen on validation, L1_JOINT, is worse than the frozen L1 (+0.0060 [+0.0012, +0.0111]).
- *Labels read without being scored.* The opening-3 code read 3,279 France segments of 2024 (a training-only area in the test year) and 743 segments without GEFS summaries; none entered a fit, a selection or a score. The code was hardened after the opening and was not re-run on IAGOS labels.
- *IAGOS measures humidity, not contrails,* and the sample is concentrated: 801 of the 1,063 segments are from 2024, there are only 33 event-days, and nearly all segments verify at 12 UTC.

![Phase 6 step 2: reliability on IAGOS segments and skill by subset](docs/img/phase6_iagos_headline.png)

**Step 3: modelled traffic exposure (OpenSky).** *Modelled exposure, not observed contrails.* The frozen step-1 L1 is applied over the Iberian box (35-44.5 N, 10 W-4.5 E; 300, 250 and 200 hPa) for 36 valid hours at 12 UTC chosen by a rule on the forecasts only, and crossed with OpenSky cruise traffic (7.97 million km flown). It is descriptive: no score, no verdict, no verification.

> **Result (36 hours, shares weighted by kilometres flown; modelled exposure, not observed contrails):** 15.7 % [8.8, 24.0] of the kilometres were flown where the forecast P(ISSR) was 0.5 or more, and 43 % [30, 64] of those kilometres would have been in a lower class one model level away (50 hPa, about 1.8 km). The percentages are weighted by kilometres flown, not by flights or hours; the intervals are a bootstrap over the hours.

**Limitations of step 3, as they stand:**

- 36 hours at 12 UTC are not a climatology: the shares are not those of all 2023-2026 traffic.
- The adjacent level is 50 hPa (about 1.8 km), more than a usual level change. There is no Schmidt-Appleman condition (so no formation) and no recommendation to avoid anything: traffic control, fuel, sectors and weather are ignored.
- ADS-B coverage depends on the receivers: aircraft without ADS-B Out are absent, with gaps at the edges and over the sea.

![Phase 6 step 3: kilometres by level and class of P(ISSR), and avoidable kilometres (modelled exposure, not observed contrails)](docs/img/phase6_opensky_exposure.png)

Details, limitations and reproduction: [`docs/contrails.md`](docs/contrails.md) (step 1), [`docs/contrails_iagos.md`](docs/contrails_iagos.md) (step 2) and [`docs/contrails_opensky.md`](docs/contrails_opensky.md) (step 3).
<!-- END phase6 -->

## What the new Spanish airports add (closed 2025+ test)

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
- *The frozen rule serves A0 at GCLP and GCXO (wind), where A0 is demonstrably worse than climatology.* It is a consequence of the rule, which is not changed after the opening. What the panel shows is a separate decision (2 Dec 2026, with the test results known): at every airport the probability shown is always the latest model B's (there is no model selector), and B keeps the seal its own test earned ("improvement not demonstrated at this airport" where B - C is not demonstrated); the comparison with the previous model A0 and with climatology C is reference only, in the «Model performance» screen. Its first version (E-3, post-hoc: climatology by default at these two airports, labelled "the previous model has no skill here", with a switch to the new model, labelled "improvement not demonstrated at this airport") was superseded the same day. The 2027 prospective window decides whether B becomes the served model.
- B is served at LEPA, LEZL, LEBB (wind) and GCXO (fog); A0 everywhere else.

Full per-airport table, the other limitations (list that is not the top 12, 2026 AIP applied backwards, assumed METAR latency, dependence on the IFS gust, opening attempt annulled before the seal) and deviations: [`docs/airports_results.md`](docs/airports_results.md); design: [`docs/airports_protocol.md`](docs/airports_protocol.md).
<!-- END airports -->

## What phase 7 adds: the 72-hour panel

<!-- BEGIN panel -->
A static, interactive page regenerated every day after the prospective capture and opened from disk, with no server: the forecasts of 12 Spanish airports and the hazards aloft over Spain for the next 72 hours. Seven screens: **Summary** (a big map with the cruise layers and a traffic-light table), **Airport** (AIP runways over the PNOA orthophoto, live wind and the seal of the cell), **En route** (icing, turbulence and contrails by flight level), **Route** (vertical section with the terrain, and a strip by phase of flight), **History** (forecast against METAR), **Scoreboard** (provisional) and **Model performance** (skill, calibration and the whole protocol). English by default, Spanish with a switch.

![Summary screen of the panel (Spanish interface)](docs/img/phase7_panel_summary.png)

![Airport screen, LEBL wind, on the PNOA orthophoto (Spanish interface)](docs/img/phase7_panel_airport_lebl.png)

![Route screen, LEMD to GCLP, with the vertical section and its terrain (Spanish interface)](docs/img/phase7_panel_route_lemd_gclp.png)

![En route screen, turbulence at FL300 (Spanish interface)](docs/img/phase7_panel_enroute_turbulence.png)

**What it shows.** The probability is always the final model's, with no model selector (default `latest_model` of `awr/panel/data/posthoc.json`, decision of 2 Dec 2026; the old `m=` and `f=` keys of the page address are ignored). It is the final model in 22 of the 23 cells (12 wind, 11 fog): B in the ten airports added after phase 1, the phase-2 model already served for the wind of LEMD and LEMG, B under E-6 for the fog of LEMG, and V800 on night N1 with B for the fog of LEMD. E-3 (climatology by default at GCLP and GCXO) is superseded. The exception is GCLP (fog), where climatology is shown: the 2025-26 test had 0 fog events there in 698 nights, so no skill can be judged («not evaluable», not skill). Every cell keeps its own seal; seals of the model shown, from `results/phase7/panel/switch.json`:

| Seal | Cells |
|---|---|
| demonstrated | 6 |
| procedure verified | 2 |
| not demonstrated | 4 |
| no evidence of its own | 2 |
| n/r | 8 |
| climatology | 1 |

Traffic-light colours are presentation thresholds with no operational authority: green below 10 %, amber 10 to 40 %, red from 40 %.

**Model performance.** Descriptive, computed after the 2025+ test was opened (not a contrast of the plan; the confirmatory verification is the 2027 window): skill against climatology, by lead window (9-24, 27-48 and 51-72 h), calibration curves, and, in wind, the comparison with the raw IFS ENS + GEFS ensemble as «X % less error». Comparisons are reference only and never change the probability shown. In wind the final model has less error than the raw ensemble at 11 of 12 airports (95 % interval above zero at 8), from -0.8 % to 89.3 %. A cell with fewer than 5 events in the test reads «not evaluable»: 4 of the 23 wind and fog cells. Fog is not compared with the raw ensemble, which gives no probability of visibility. Sources: `results/phase7/panel/perf_final.json`, `vs_raw.json`, `results/phase7/descriptive_final/` and `results/phase7/descriptive_raw_ens/`.

**Limits.** Altitude covers 24 to 48 h only (L48) because of the download time; wind aloft exists only from FL240; the vertical section is a typical profile along a great circle, not a flight plan (its terrain is the highest ETOPO 2022 cell of each 0.05 degree box); icing and turbulence are verified only in the US and contrails are a modelled exposure; wind in knots is uncorrected members; the scoreboard is provisional, not confirmatory. Not an aeronautical meteorological service.

Where each number comes from, how to run it (`scripts/phase7_panel.py daily/build/check/zip`; `report` writes `<root>/build_report.json`; `scripts/phase7_panel_terrain.py` downloads the terrain) and the licences (PNOA of the IGN, CC BY 4.0; ETOPO 2022 of NOAA NCEI, public domain; OpenFreeMap, OpenMapTiles and OpenStreetMap; Natural Earth; MapLibre; GSAP; Geist): [`docs/panel.md`](docs/panel.md).
<!-- END panel -->

## Official TAF capture (amendment E-7)

<!-- BEGIN taf -->
From 2 Dec 2026 the official TAF of the 12 airports is captured every hour from the public API of the NOAA Aviation Weather Center (`awr/taf_capture.py`, `scripts/taf_capture.py`, launchd template `scripts/launchd/com.francisco.awr-taf.plist`), exactly as received, so that the model can later be compared with what forecasters actually issued. The comparison protocol was fixed on 2 Dec 2026, before any comparison: [`docs/taf_comparison_protocol.md`](docs/taf_comparison_protocol.md), SHA-256 `24fe1fd3173eee62be4201858b5218cdd12a415cd4eb02ac2efd875c9dcd1a51`, time-stamped with RFC 3161 (freetsa.org) the same day. The capture runs until 2028-03-31; the comparison opens in 2027 (fog not before 2028-04-03). Nothing has been compared yet.
<!-- END taf -->

## What comes next

<!-- BEGIN next -->
Phase 8 is planned, not built: nowcasting from 0 to 6 hours ahead, for wind and fog, hourly from +1 to +6 h and updated every 30 minutes, from METAR and satellite (radar if it proves feasible).
<!-- END next -->

## Data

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
~/.venvs/awr/bin/python scripts/phase6_iagos.py rescore --note "..."     # phase 6 step 2 tables from saved inputs (the opening is closed)
~/.venvs/awr/bin/python scripts/phase7_panel.py daily                  # phase 7: the 72-hour panel of today (also: build, check, zip)
```

Inputs (ensemble point series and METAR) are read from `AWR_DATA_DIR`, outside the
repository; `results/phase1/input_manifest.json` lists every input file with its SHA-256.

## Stack

Python 3.12 · numpy, pandas, scipy, matplotlib · xarray, Zarr and Icechunk (cloud
archives read lazily) · pyarrow · scikit-learn (gradient boosting) and PyTorch, CPU
(small networks) in the optional `ml` extra.

---

Developed with the assistance of AI tools.

# Aviation Weather Risk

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
| 3 | Low visibility and fog | planned | - | - |
| 4 | In-flight icing by flight level | done | AUC 0.807 [0.782, 0.834] (US PIREPs; +0.087 vs climatology) | [`docs/icing.md`](docs/icing.md) |
| 5 | Clear-air turbulence by flight level | planned | - | - |
| 6 | Persistent contrails | planned | - | - |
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

## Data

| Source | Use | Licence |
|---|---|---|
| ECMWF IFS ENS, AIFS ENS (open data, via the dynamical.org archive) | ensemble members, 00 UTC | CC BY 4.0 |
| NOAA GEFS (via dynamical.org) | ensemble members, 00 UTC | NOAA open data; archive CC BY 4.0 |
| NOAA GEFS upper-air fields (NODD, AWS Open Data) | temperature, humidity and icing potential by pressure level, phase 4 | NOAA open data |
| METAR, Iowa Environmental Mesonet | verification truth, 2005 onwards | public domain (IEM) |
| PIREP, Iowa Environmental Mesonet | icing verification truth, US only, 2023 onwards | public domain (IEM) |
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
~/.venvs/awr/bin/python scripts/phase4_icing.py --figures              # phase 4 figures from the saved results
```

Inputs (ensemble point series and METAR) are read from `AWR_DATA_DIR`, outside the
repository; `results/phase1/input_manifest.json` lists every input file with its SHA-256.

## Stack

Python 3.12 · numpy, pandas, scipy, matplotlib · xarray, Zarr and Icechunk (cloud
archives read lazily) · pyarrow · scikit-learn (gradient boosting) and PyTorch, CPU
(small networks) in the optional `ml` extra.

---

Developed with the assistance of AI tools.

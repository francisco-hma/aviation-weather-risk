# Hazard 1: crosswind and the runway-configuration wind criterion at Madrid (LEMD) and Málaga (LEMG)

Every number in this document is written by `scripts/render_readme.py` from
`results/phase1/` (produced by `scripts/phase1_crosswind.py`); hand-written text holds no
results, and a test fails if it does. Data cut-off `--until <!--v:until-->2026-11-29<!--/v-->`; the exact
input files are pinned with SHA-256 in `results/phase1/input_manifest.json`.

Coverage at the last run: IFS ENS <!--v:cov.ifs_LEMD-->2020-10..2026-11<!--/v--> · GEFS <!--v:cov.gefs_LEMD-->2020-10..2026-11<!--/v--> ·
AIFS ENS <!--v:cov.aifs_LEMD-->2025-07..2026-11<!--/v--> (LEMD; LEMG: IFS <!--v:cov.ifs_LEMG-->2020-10..2026-11<!--/v-->, AIFS <!--v:cov.aifs_LEMG-->2025-07..2026-11<!--/v-->).

## 1. Primary result (declared before the tables)

Many events, airports, lead blocks and systems are scored below; with that many intervals
some would look significant by chance. The **primary result** is fixed in advance:

> **Brier skill score of E3 (AIP wind criterion for keeping the preferential configuration
> exceeded) against the walk-forward climatology, all usable leads (<!--v:min_lead-->9<!--/v-->-72 h), per
> airport**, for the pooled IFS ENS + GEFS ensemble with the walk-forward correction when
> the multi-model sample is reportable (at least <!--v:min_blocks-->30<!--/v--> bootstrap blocks), otherwise for
> GEFS alone on its six-year sample, with the multi-model comparison reported as pending.

| Airport | System (sample) | Runs | Cases | Event times | Blocks | BSS corrected | BSS raw | Persistence | Corrected vs persistence |
|---|---|---|---|---|---|---|---|---|---|
| LEMG | <!--v:p.LEMG.system-->pooled IFS ENS + GEFS ensemble, with a walk-forward speed correction<!--/v--> (<!--v:p.LEMG.sample-->IFS ENS and GEFS both available<!--/v-->) | <!--v:p.LEMG.n_runs-->2,011<!--/v--> | <!--v:p.LEMG.n_cases-->44,178<!--/v--> | <!--v:p.LEMG.n_event_times-->2,878<!--/v--> | <!--v:p.LEMG.n_blocks-->289<!--/v--> | <!--v:p.LEMG.cor-->+0.52 [+0.48, +0.55]<!--/v--> | <!--v:p.LEMG.raw-->+0.52 [+0.48, +0.55]<!--/v--> | <!--v:p.LEMG.pers-->+0.06 [+0.04, +0.08]<!--/v--> | <!--v:p.LEMG.cor_vs_pers-->+0.49 [+0.45, +0.52]<!--/v--> |
| LEMD | <!--v:p.LEMD.system-->pooled IFS ENS + GEFS ensemble, with a walk-forward speed correction<!--/v--> (<!--v:p.LEMD.sample-->IFS ENS and GEFS both available<!--/v-->) | <!--v:p.LEMD.n_runs-->2,011<!--/v--> | <!--v:p.LEMD.n_cases-->30,902<!--/v--> | <!--v:p.LEMD.n_event_times-->2,071<!--/v--> | <!--v:p.LEMD.n_blocks-->289<!--/v--> | <!--v:p.LEMD.cor-->+0.16 [+0.11, +0.21]<!--/v--> | <!--v:p.LEMD.raw-->+0.21 [+0.17, +0.27]<!--/v--> | <!--v:p.LEMD.pers-->+0.01 [+0.01, +0.03]<!--/v--> | <!--v:p.LEMD.cor_vs_pers-->+0.14 [+0.10, +0.19]<!--/v--> |

At Málaga the primary system <!--v:p.LEMG.verdict-->beats climatology<!--/v--> and <!--v:p.LEMG.verdict_pers-->beats persistence<!--/v-->; at
Madrid it <!--v:p.LEMD.verdict-->beats climatology<!--/v--> and <!--v:p.LEMD.verdict_pers-->beats persistence<!--/v-->. On the six-year
GEFS sample (<!--v:g.LEMD.n_runs-->2,251<!--/v--> runs, <!--v:g.LEMD.n_blocks-->322<!--/v--> blocks), corrected GEFS <!--v:g.LEMG.verdict-->beats climatology<!--/v--> at LEMG
(<!--v:g.LEMG.gefs_cor-->+0.44 [+0.40, +0.48]<!--/v-->) and <!--v:g.LEMD.verdict-->is worse than climatology<!--/v--> at LEMD (<!--v:g.LEMD.gefs_cor-->-0.07 [-0.13, -0.01]<!--/v-->).
The multi-model sample and the GEFS sample cover different periods, so the two LEMD numbers
are not a comparison of systems (section 6.4). Everything else in this document is
secondary or exploratory.

**Scored leads.** The declaration admits nominal leads <!--v:min_lead-->9<!--/v--> to 72 h; the leads actually scored
are <!--v:p.LEMG.lead_min-->9<!--/v-->-<!--v:p.LEMG.lead_max-->72<!--/v--> h at LEMG and <!--v:p.LEMD.lead_min-->9<!--/v-->-<!--v:p.LEMD.lead_max-->69<!--/v--> h at LEMD, where E3 is scored only 07-23 local time
and the 72 h valid time (00 UTC) falls outside that window.

**The correction does not help the primary system.** The primary system was declared
*with* the walk-forward speed correction, so it stays the headline, but the paired
comparison on identical resamples (corrected minus raw BSS) says the correction is not what
gives the skill. At LEMD <!--v:p.LEMD.cor_effect-->the walk-forward speed correction makes it worse<!--/v-->: raw <!--v:p.LEMD.raw-->+0.21 [+0.17, +0.27]<!--/v--> against corrected
<!--v:p.LEMD.cor-->+0.16 [+0.11, +0.21]<!--/v-->, difference <!--v:p.LEMD.cor_minus_raw-->-0.057 [-0.091, -0.023]<!--/v-->. At LEMG <!--v:p.LEMG.cor_effect-->the walk-forward speed correction makes no clear difference<!--/v--> (both
<!--v:p.LEMG.cor-->+0.52 [+0.48, +0.55]<!--/v--> rounded; difference <!--v:p.LEMG.cor_minus_raw-->-0.000 [-0.009, +0.007]<!--/v-->). At Madrid the raw pool is the better
of the two; replacing the one-factor correction is the job of phase 2.

![Primary result](img/phase1_headline.png)

## 2. Problem

Air traffic control at Madrid-Barajas and Málaga keeps a *preferential runway
configuration* as long as the wind allows it. The AIP (AD 2.20) states the wind
criterion: the configuration is kept until the wind components, **gusts included**,
reach **10 kt of tailwind and/or 20 kt of crosswind**; a change *may be considered* from
7 kt of tailwind. Pilots and dispatchers care about a second quantity: the crosswind
compared with company and manufacturer guidelines (15, 20, 25 kt). The 20 kt value is also
the crosswind ICAO Annex 14 (Vol I, 9th edition, July 2022, 3.1.3) uses to orient runways
for aeroplanes with a reference field length of 1 500 m or more, with a usability factor
of at least 95 % (3.1.1).

The goal is a **probability, up to 72 hours ahead**, that these wind criteria are met, and
a proof, on several years of real forecasts and observations, of whether that probability
is reliable and useful. This is a forecast of the **AIP wind criterion**, not of what ATC
actually did: no runway-configuration logs were used, so nothing here estimates the
probability of an actual configuration change or its capacity impact.

## 3. Events

All directions are degrees **true** and runway bearings are the AIP true (GEO) bearings
(`awr/runways.py`).

| Event | Definition | Wind used |
|---|---|---|
| E1_15 / E1_20 / E1_25 | **best-axis crosswind** >= 15 / 20 / 25 kt: the geometric minimum crosswind over all runway axes, regardless of runway role or tailwind (a lower bound of the crosswind on the runway in use) | sustained wind at the valid time |
| E2_15 / E2_20 / E2_25 | same with the gust speed and the mean direction | gust |
| **E3** | **AIP wind criterion for keeping the preferential configuration exceeded**: tailwind at the 10 kt limit or crosswind at the 20 kt limit on any of the E3 ends (LEMD: any of the four daytime ends 32L/32R/36L/36R; LEMG: runway 13, used by every south variant) | gust (gusts included, as in the AIP) |
| E3_2rwy (LEMG only) | the same criterion on all ends of the two-runway south variant (12 and 13) | gust |
| E3b | change may be considered: tailwind >= 7 kt on the E3 ends, or E3 | gust |

Preferential configurations (AIP AD 2.20). **LEMD north**: 07-23 LT arrivals 32L/32R and
departures 36L/36R; 23-07 LT arrivals 32R and departures 36L. **E3 at LEMD is the
criterion on any of the four daytime ends 32L/32R/36L/36R** (`awr/crosswind.py`,
`PREFERENTIAL`). Only 32R and 36L are in both variants; 32L and 32R differ by a hundredth of
a degree in true bearing and 36L and 36R share one, so in practice this is the criterion on
two bearings. It is scored 07:00-23:00 local time (Europe/Madrid, DST aware), the hours of
the daytime configuration. **LEMG south**: two
runways, arrivals 12 and departures 13, *or* one runway, 13 for both. Runway 13 is in every
south variant, so **E3 at LEMG is the criterion on runway 13**: exceeding it on runway 12
alone only removes the two-runway variant, not the south configuration. That case is the
separate secondary event E3_2rwy.

**>= or >.** The two airports use different operators, chosen from each AIP's wording
(a modelling interpretation, not a rule the AIP states as an inequality). LEMD keeps the
configuration "until wind components are produced, including 10 kt [...] of tailwind
and/or 20 kt crosswind"; this project reads it as **inclusive**: E3 starts when a component
*reaches* the value (>=). LEMG maintains it "for wind components, including gusts, of up to
10 kt tailwind and/or 20 kt crosswind", read as **strict**: 10 and 20 kt still keep it and
E3 starts *above* them (>). "Changing may be considered from a tailwind of 7 kt" gives >= 7
at both. METAR directions are multiples of 10 deg and the runway bearings are not, so a
component computed from a reported direction does not equal a threshold exactly; but the
VRB/missing-direction rule (section 5) sets both components to the reported speed, an
integer number of knots, so equality is possible there. Scored forecast-observation pairs
(common sample) whose observed E3 the opposite operator would change: <!--v:op_flips.LEMD-->3<!--/v--> at LEMD,
<!--v:op_flips.LEMG-->0<!--/v--> at LEMG.

## 4. Data

| Source | What | Period on disk at the last run |
|---|---|---|
| ECMWF IFS ENS (dynamical.org archive) | 51 members, 00 UTC runs, 10 m u/v and `10fg` (maximum gust since the previous 3-hourly step) | <!--v:cov.ifs_LEMD-->2020-10..2026-11<!--/v--> |
| NOAA GEFS (dynamical.org) | 31 members, 00 UTC, 10 m u/v and instantaneous surface gust | <!--v:cov.gefs_LEMD-->2020-10..2026-11<!--/v--> |
| ECMWF AIFS ENS (dynamical.org) | 51 members, 00 UTC, 10 m u/v every 6 h, **no gust** | <!--v:cov.aifs_LEMD-->2025-07..2026-11<!--/v--> |
| METAR (Iowa Environmental Mesonet) | half-hourly reports, routine and special | 2005-01 to the cut-off |

**Only 00 UTC runs are used.** Ensembles are the nearest grid point to the airport
reference point on the 0.25 deg grid. Leads every 3 h (AIFS every 6 h) up to 72 h, grouped
in blocks of 24 h. Verification starts with the October 2020 runs. The dynamical.org IFS
archive has no gust for runs from 2024-04-01 to 2024-11-12 (stated on its catalogue page);
IFS gust events have no cases there.

**When the forecast is in hand (latency).** A run nominally at 00 UTC is not available at
00 UTC. ECMWF's dissemination schedule (read 2026-11-30) delivers the 00 UTC IFS ENS
between 06:40 (step 0) and 07:40 UTC (step 360 h), and AIFS ENS over the same window; the
open-data copy, the source of the dynamical.org archive since April 2024, is released at
the end of the real-time schedule. NCEP Service Change Notice 20-74 gives the NOMADS/FTP
arrival window of the 00 UTC GEFSv12 cycle as 03-06 UTC. This project takes the end of each
window: GEFS in hand <!--v:lat_gefs-->6.00<!--/v--> h after 00 UTC, IFS ENS and AIFS ENS <!--v:lat_ifs-->7.67<!--/v--> h (the pool
waits for the later). **Leads 3 and 6 h are therefore not scored** (they are valid before the
pooled forecast exists); the outputs enforce a first scored lead of <!--v:min_lead-->9<!--/v--> h. Table T17 gives the
effective lead (nominal lead minus latency) for every step; "lead" elsewhere means the
nominal lead. The effective lead is measured to the **end** of the verifying window: gust
events verify against the 3 hours before the valid time, so at the first scored lead the
window is (06:00, 09:00] UTC while the pool is assumed in hand at 07:40 UTC, and part of the
window has already elapsed. Everything else uses only the past: the climatology prior
years, the speed correction prior valid days, persistence the 06 UTC observation.

**Persistence anchor and GEFS.** The persistence reference is anchored on the 06 UTC
observation for every system, GEFS included, whose assumed availability is exactly 06:00 UTC:
the 06:00 METAR may not yet have been available to a GEFS user. The phase-1 code and numbers
are left as they are. This can only favour the persistence reference (it may hold one
observation a real user would not yet have), so skill against persistence is conservative.
Phase 2 uses a strictly earlier anchor (03 UTC).

<!-- BEGIN table:T17 -->
Effective lead = nominal lead - latency (GEFS 6.00 h, IFS ENS and AIFS ENS 7.67 h after 00 UTC; pooled = the later). Only leads >= 9 h are scored.

| Nominal lead (h) | Valid (UTC) | GEFS | IFS ENS / AIFS ENS | Pooled | Scored |
|---|---|---|---|---|---|
| 3 | D 03 | -3.00 | -4.67 | -4.67 | no |
| 6 | D 06 | +0.00 | -1.67 | -1.67 | no |
| 9 | D 09 | +3.00 | +1.33 | +1.33 | yes |
| 12 | D 12 | +6.00 | +4.33 | +4.33 | yes |
| 15 | D 15 | +9.00 | +7.33 | +7.33 | yes |
| 18 | D 18 | +12.00 | +10.33 | +10.33 | yes |
| 21 | D 21 | +15.00 | +13.33 | +13.33 | yes |
| 24 | D+1 00 | +18.00 | +16.33 | +16.33 | yes |
| 27 | D+1 03 | +21.00 | +19.33 | +19.33 | yes |
| 30 | D+1 06 | +24.00 | +22.33 | +22.33 | yes |
| 33 | D+1 09 | +27.00 | +25.33 | +25.33 | yes |
| 36 | D+1 12 | +30.00 | +28.33 | +28.33 | yes |
| 39 | D+1 15 | +33.00 | +31.33 | +31.33 | yes |
| 42 | D+1 18 | +36.00 | +34.33 | +34.33 | yes |
| 45 | D+1 21 | +39.00 | +37.33 | +37.33 | yes |
| 48 | D+2 00 | +42.00 | +40.33 | +40.33 | yes |
| 51 | D+2 03 | +45.00 | +43.33 | +43.33 | yes |
| 54 | D+2 06 | +48.00 | +46.33 | +46.33 | yes |
| 57 | D+2 09 | +51.00 | +49.33 | +49.33 | yes |
| 60 | D+2 12 | +54.00 | +52.33 | +52.33 | yes |
| 63 | D+2 15 | +57.00 | +55.33 | +55.33 | yes |
| 66 | D+2 18 | +60.00 | +58.33 | +58.33 | yes |
| 69 | D+2 21 | +63.00 | +61.33 | +61.33 | yes |
| 72 | D+3 00 | +66.00 | +64.33 | +64.33 | yes |
<!-- END table:T17 -->

**Model versions in the period.** Six years of IFS are not one model. From the ECMWF
"Changes to the forecasting system" page and the NCEP notices (read 2026-11-30):

| Date in force | System | Change |
|---|---|---|
| 2020-06-30 | IFS | Cycle 47r1 (in force when verification starts, 2020-10) |
| 2020-09-23 | GEFS | Version 12.0 (FV3 core; NCEP SCN 20-74) |
| 2021-05-11 | IFS | Cycle 47r2 |
| 2021-07-20 | GEFS | Version 12.1.2, minor product fixes (SCN 21-61) |
| 2021-10-12 | IFS | Cycle 47r3 |
| 2022-10-18 | IFS | Cycle 47r3 moved to the new Atos HPC |
| 2023-06-27 | IFS | Cycle 48r1: **ENS horizontal resolution 18 km -> 9 km** |
| 2024-11-12 | IFS | Cycle 49r1 |
| 2025-07-01 | AIFS ENS | Version 1 operational |
| 2026-05-12 | IFS, AIFS ENS | Cycle 50r1; AIFS ENS version 2 |
| 2026-06-15 | GEFS | Version 12.3.20, bug fix in short-wave radiation output precision (SCN 26-57) |

GEFS is version 12 throughout (the notices read show only minor and bug-fix upgrades; any
intermediate bug-fix versions are not listed here). The skill by run year (T14) is the
check: with one model version change per year or two, a version effect would show as a
step in that table.

## 5. Method

**Per member.** u, v -> speed (kt) and direction (from, deg true). Gust speed =
max(model gust, sustained speed), defined only where the gust **and** the vector wind are
finite (otherwise the member drops out of every gust event's denominator; a gust without
a direction must not default to 0 deg). Crosswind on every runway end; the best-axis
crosswind is the smallest of them (`best_runway_crosswind`). For E3, the maximum crosswind
and maximum tailwind over the E3 ends, with the gust speed and the mean direction.

**Observation matching** (`awr/crosswind.py:observed_series`):

- *Sustained wind* = the METAR nearest to the valid time within +-10 min (the HH:00 report).
- *Gust events* (E2, E3, E3b, E3_2rwy) = the maximum over all METARs in (valid - 3 h, valid].
  This is the exact window of IFS `10fg`. GEFS's gust is instantaneous; the same window is
  used for both models so that every system is verified against the same truth.
- A METAR without a gust group contributes its mean speed (a METAR reports a gust only when
  it exceeds the mean by 10 kt or more).
- Variable wind (VRB) or a missing direction: crosswind and tailwind = the speed
  (conservative, primary). This rule alone creates <!--v:o.LEMD.E2_20.vrb-->44<!--/v--> of the <!--v:o.LEMD.E2_20-->549<!--/v--> observed E2_20
  events at LEMD (<!--v:o.LEMD.E3.vrb-->30<!--/v--> of <!--v:o.LEMD.E3-->2,329<!--/v--> E3; LEMG <!--v:o.LEMG.E2_20.vrb-->3<!--/v--> of <!--v:o.LEMG.E2_20-->94<!--/v--> E2_20, <!--v:o.LEMG.E3.vrb-->27<!--/v--> of <!--v:o.LEMG.E3-->3,222<!--/v--> E3),
  because variable wind with strong gusts is typical of convection. A sensitivity run
  **excludes** VRB reports instead (labels and every reference rebuilt; tables T5 and T6 in
  `results/phase1/readme_tables.md`); it changes no conclusion of section 6.
- Missing observations are dropped: no report within +-10 min, or fewer than 4 reports in
  the 3 h window (LEMD <!--v:o.LEMD.miss_sus-->26<!--/v--> of <!--v:o.LEMD.n_times-->18,008<!--/v--> valid times without a sustained report and
  <!--v:o.LEMD.miss_gust-->11<!--/v--> without a complete gust window; LEMG <!--v:o.LEMG.miss_sus-->27<!--/v--> and <!--v:o.LEMG.miss_gust-->14<!--/v-->).

**Probabilities.** Per model, the fraction of members exceeding. **Pooled** = every member
counts the same (IFS 51 + GEFS 31, + AIFS 51 where available). AIFS has no gust, so the
gust and configuration pools are IFS + GEFS only; AIFS enters only E1.

**Walk-forward correction (minimal).** Per model x site x lead block, a multiplicative
factor = mean(METAR speed) / mean(ensemble-mean speed) over the forecast/observation pairs
of the previous 90 days, applied to every member's speed before computing the events (a
separate factor for gusts). **No look-ahead**: for a run issued on day d only pairs whose
valid time is before d 00 UTC are used, which `tests/test_crosswind.py` checks by corrupting
every later pair. Fewer than 20 days of history -> factor 1 (raw). Factors are clipped to
[0.5, 2]. Proper post-processing (EMOS, logistic regression, distributional networks) is
phase 2.

**References.** Two, as the WMO/JWGFVR verification guidance asks:

- *Climatology (primary).* The METAR record is not stationary (6.2), so the primary
  reference is a **walk-forward climatology**: for a run issued in year Y, the event
  frequency by calendar month x UTC hour over years Y-5 to Y-1 (`walk_forward_climatology`).
  A 5-year window adapts to a step change in the record only gradually (6.2).
  Secondary: the fixed 2005-2019 climatology and the in-sample climatology of the
  verification period. The in-sample one uses future data: a retrospective comparator,
  not a forecast, and how hard a bar it is varies by site.
- *Persistence.* For a binary event, climatology **conditioned on the current state**: for
  a run of day D, P(event at D + lead | event yes/no at D 06 UTC, run month, lead), counted
  over the five calendar years before D's year (`walk_forward_persistence`, tested). 06 UTC
  is the last 3-hourly observation in hand when the pool arrives (07:40 UTC); for GEFS
  alone (06:00 UTC) see the persistence-anchor note in section 4. With a
  missing state, or fewer than 10 past days in that state, it falls back to the
  unconditional frequency.

**Verification** (`awr/verify.py`): Brier score (BS), Brier skill score (BSS), Murphy
decomposition, reliability diagrams with counts, ROC area, relative economic value
(Richardson 2000: static cost/loss model, V = 0 for the cheaper of always/never protect, V =
1 for a perfect forecast). 95 % intervals by **block bootstrap**: 1000 resamples of whole
7-day blocks of run dates, with **paired differences** on identical resamples; every system
in one table is scored on exactly the same cases.

**Reportability.** A score is reported only with at least <!--v:min_events-->20<!--/v--> **distinct observed valid
times** with the event and as many without it, **and** at least <!--v:min_blocks-->30<!--/v--> bootstrap blocks (with
fewer resampling units the interval means nothing); otherwise it is "n/r".

**Block length.** Runs on consecutive days verify overlapping weather. Table T16 gives the
autocorrelation of the daily mean Brier-score difference (system minus climatology): it
is large at a lag of one day and small from about three days on, so 7-day blocks cover the
dependence. 14-day blocks give similar intervals for the headline pooled systems, with one
change of verdict: corrected GEFS alone at LEMD on the GEFS sample goes from
<!--v:bl.LEMD.gefs_cor.7-->-0.07 [-0.13, -0.01]<!--/v--> with 7-day blocks to <!--v:bl.LEMD.gefs_cor.14-->-0.07 [-0.14, +0.00]<!--/v--> with 14-day blocks, an interval that reaches
zero at the reported precision; "worse than climatology" for that system is not robust to
the block length.

<!-- BEGIN table:T16 -->
Autocorrelation of the daily mean Brier-score difference (system - walk-forward climatology) and the BSS interval with 7- and 14-day blocks, E3, all usable leads.

| Site | Sample | System | ACF lag 1 d | lag 3 d | lag 7 d | lag 14 d | 7-day blocks | 14-day blocks |
|---|---|---|---|---|---|---|---|---|
| LEMD | common | ifs_raw | +0.75 | +0.23 | +0.19 | +0.08 | +0.13 [+0.08, +0.19] (289 blocks) | +0.13 [+0.06, +0.21] (145 blocks) |
| LEMD | common | ifs_cor | +0.75 | +0.23 | +0.17 | +0.07 | +0.17 [+0.12, +0.22] (289 blocks) | +0.17 [+0.11, +0.23] (145 blocks) |
| LEMD | common | gefs_raw | +0.75 | +0.22 | +0.10 | +0.04 | -0.02 [-0.09, +0.05] (289 blocks) | -0.02 [-0.11, +0.05] (145 blocks) |
| LEMD | common | gefs_cor | +0.76 | +0.24 | +0.13 | +0.08 | -0.06 [-0.12, +0.01] (289 blocks) | -0.06 [-0.13, +0.02] (145 blocks) |
| LEMD | common | pool_raw | +0.76 | +0.21 | +0.16 | +0.04 | +0.21 [+0.17, +0.27] (289 blocks) | +0.21 [+0.15, +0.27] (145 blocks) |
| LEMD | common | pool_cor | +0.76 | +0.24 | +0.16 | +0.07 | +0.16 [+0.11, +0.21] (289 blocks) | +0.16 [+0.10, +0.22] (145 blocks) |
| LEMD | gefs_long | gefs_raw | +0.74 | +0.19 | +0.10 | +0.04 | -0.03 [-0.11, +0.03] (322 blocks) | -0.03 [-0.11, +0.05] (161 blocks) |
| LEMD | gefs_long | gefs_cor | +0.75 | +0.22 | +0.12 | +0.08 | -0.07 [-0.13, -0.01] (322 blocks) | -0.07 [-0.14, +0.00] (161 blocks) |
| LEMG | common | ifs_raw | +0.74 | +0.17 | +0.05 | +0.08 | +0.42 [+0.37, +0.47] (289 blocks) | +0.42 [+0.37, +0.48] (145 blocks) |
| LEMG | common | ifs_cor | +0.75 | +0.18 | +0.05 | +0.08 | +0.47 [+0.43, +0.51] (289 blocks) | +0.47 [+0.43, +0.52] (145 blocks) |
| LEMG | common | gefs_raw | +0.74 | +0.25 | +0.10 | +0.09 | +0.30 [+0.26, +0.34] (289 blocks) | +0.30 [+0.26, +0.35] (145 blocks) |
| LEMG | common | gefs_cor | +0.72 | +0.15 | +0.04 | +0.06 | +0.44 [+0.39, +0.48] (289 blocks) | +0.44 [+0.39, +0.48] (145 blocks) |
| LEMG | common | pool_raw | +0.77 | +0.19 | +0.05 | +0.07 | +0.52 [+0.48, +0.55] (289 blocks) | +0.52 [+0.48, +0.56] (145 blocks) |
| LEMG | common | pool_cor | +0.75 | +0.18 | +0.05 | +0.07 | +0.52 [+0.48, +0.55] (289 blocks) | +0.52 [+0.48, +0.56] (145 blocks) |
| LEMG | gefs_long | gefs_raw | +0.74 | +0.21 | +0.09 | +0.10 | +0.29 [+0.25, +0.33] (322 blocks) | +0.29 [+0.25, +0.33] (161 blocks) |
| LEMG | gefs_long | gefs_cor | +0.71 | +0.14 | +0.03 | +0.05 | +0.44 [+0.40, +0.48] (322 blocks) | +0.44 [+0.39, +0.48] (161 blocks) |
<!-- END table:T16 -->

**Multiple comparisons.** The paired differences (T9) are many. Each gets a two-sided
bootstrap p-value, and the Benjamini-Hochberg procedure controls the false discovery rate
at <!--v:fdr-->5%<!--/v--> over the <!--v:n_bh_tested-->72<!--/v--> reportable differences of the main samples (Wilks 2016): <!--v:n_bh_reject-->39<!--/v--> survive.
Only those are read as findings; the rest are exploratory.

## 6. Results

Full tables, regenerated on every run: `results/phase1/readme_tables.md` (T1-T18).

### 6.1 Sustained crosswind is rarely reached at these two-axis airports

Each airport has two runway axes, so some axis is almost always close to the wind.
Observed every 3 h from 2020-10 to the cut-off (T1): best-axis sustained crosswind >= 15 kt
<!--v:o.LEMD.E1_15-->57<!--/v--> times at LEMD and <!--v:o.LEMG.E1_15-->11<!--/v--> at LEMG; >= 20 kt <!--v:o.LEMD.E1_20-->6<!--/v--> and <!--v:o.LEMG.E1_20-->2<!--/v--> times. E1_20
and E1_25 cannot be verified. What does happen often is the AIP wind criterion (E3:
<!--v:o.LEMD.E3.rate-->19.1%<!--/v--> of valid times at LEMD, 07-23 LT; <!--v:o.LEMG.E3.rate-->17.9%<!--/v--> at LEMG) and gust crosswind (E2).
**The decision products of this phase are therefore E3/E3b and E2.**

<!-- BEGIN table:T1 -->
| Site | Event | Verif. 2020-10+ events / times | rate | 2005-2019 rate | events that exist only with the VRB rule |
|---|---|---|---|---|---|
| LEMD | E1_15 | 57 / 17,982 | 0.32% | 0.51% | 2 |
| LEMD | E1_20 | 6 / 17,982 | 0.03% | 0.03% | 1 |
| LEMD | E1_25 | 0 / 17,982 | 0.00% | 0.00% | 0 |
| LEMD | E2_15 | 1,374 / 17,997 | 7.63% | 11.12% | 62 |
| LEMD | E2_20 | 549 / 17,997 | 3.05% | 4.42% | 44 |
| LEMD | E2_25 | 136 / 17,997 | 0.76% | 1.28% | 13 |
| LEMD | E3 | 2,329 / 12,193 | 19.10% | 26.73% | 30 |
| LEMD | E3b | 3,024 / 12,193 | 24.80% | 31.24% | 67 |
| LEMG | E1_15 | 11 / 17,981 | 0.06% | 0.07% | 0 |
| LEMG | E1_20 | 2 / 17,981 | 0.01% | 0.01% | 0 |
| LEMG | E1_25 | 2 / 17,981 | 0.01% | 0.00% | 0 |
| LEMG | E2_15 | 207 / 17,994 | 1.15% | 1.05% | 11 |
| LEMG | E2_20 | 94 / 17,994 | 0.52% | 0.57% | 3 |
| LEMG | E2_25 | 43 / 17,994 | 0.24% | 0.25% | 1 |
| LEMG | E3 | 3,222 / 17,994 | 17.91% | 21.96% | 27 |
| LEMG | E3b | 6,025 / 17,994 | 33.48% | 36.94% | 39 |
| LEMG | E3_2rwy | 3,528 / 17,994 | 19.61% | 23.20% | 27 |
<!-- END table:T1 -->

### 6.2 The reference climatology drifts at LEMD

At LEMD the METAR record steps down in 2020: from 2019 to 2020 the mean reported wind goes
from <!--v:metar.LEMD.2019.mean-->5.73<!--/v--> to <!--v:metar.LEMD.2020.mean-->4.86<!--/v--> kt, reports with wind <= 2 kt from <!--v:metar.LEMD.2019.le2-->24.4%<!--/v--> to <!--v:metar.LEMD.2020.le2-->31.9%<!--/v-->, and
reports with a gust group from <!--v:metar.LEMD.2019.gust-->6.0%<!--/v--> to <!--v:metar.LEMD.2020.gust-->2.6%<!--/v--> (T12), with no change of
report format and no comparable step at LEMG. The record establishes the shift; its cause
remains undetermined (a change of anemometer, siting or reporting practice would fit, but
the METAR alone cannot tell). Separately, the IEM archive for 2005 to mid-2011 holds reports
rebuilt from NOAA ISD (tagged `IEM_DS3505`, no VRB coding). The walk-forward reference adapts
to the shift gradually, as its 5-year window moves past it: on the GEFS sample, for E3 at
LEMD, the fixed 2005-2019 climatology scores <!--v:g.LEMD.ref_clim-->-0.03 [-0.06, -0.01]<!--/v--> against it, and the
in-sample climatology <!--v:g.LEMD.ref_sclim-->+0.03 [+0.02, +0.04]<!--/v-->. The reference that is hardest to beat differs by
site: on the common sample the fixed climatology against the walk-forward one is
<!--v:c.LEMD.ref_clim-->-0.027 [-0.055, -0.000]<!--/v--> at LEMD but <!--v:c.LEMG.ref_clim-->+0.004 [-0.009, +0.016]<!--/v--> at LEMG, where the fixed climatology has the lower
Brier score (not distinguishable). The in-sample climatology is a retrospective comparator
only.

![METAR by year](img/phase1_metar_drift.png)

### 6.3 GEFS alone over six years

<!-- BEGIN table:T3 -->
BSS vs the walk-forward 5-year climatology [95 % block-bootstrap interval]; n/r = not reportable: fewer than 20 distinct observed valid times with (or without) the event, or fewer than 30 bootstrap blocks. 'Event times' = distinct valid times with the event; 'blocks' = bootstrap blocks in total / containing events. 'Persistence' = the persistence reference (climatology conditioned on the 06 UTC observation) scored against the walk-forward climatology. Last four columns: gefs_cor scored against persistence, the fixed 2005-2019 climatology and the in-sample climatology of the verification period, and its ROC area.

| Site | Event | Cases | Event cases | Event times | Blocks (with events) | gefs_raw | gefs_cor | Persistence | gefs_cor vs persistence | gefs_cor vs 2005-2019 | gefs_cor vs in-sample | AUC gefs_cor |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| LEMD | E1_15 | 49,423 | 166 | 57 | 322 (40) | -1.44 [-2.32, -0.86] | +0.04 [-0.00, +0.09] | +0.00 [-0.00, +0.00] | +0.04 [-0.01, +0.08] | +0.04 [-0.01, +0.08] | +0.03 [-0.02, +0.07] | 0.61 |
| LEMD | E1_20 | 49,423 | 18 | 6 | 322 (9) | n/r | n/r | n/r | n/r | n/r | n/r | 0.58 |
| LEMD | E1_25 | 49,423 | 0 | 0 | 322 (0) | n/r | n/r | n/r | n/r | n/r | n/r | nan |
| LEMD | E2_15 | 49,466 | 4,042 | 1,374 | 322 (271) | -0.03 [-0.10, +0.02] | +0.03 [-0.01, +0.07] | +0.00 [-0.00, +0.00] | +0.03 [-0.01, +0.07] | +0.05 [+0.01, +0.09] | +0.01 [-0.03, +0.05] | 0.71 |
| LEMD | E2_20 | 49,466 | 1,611 | 549 | 322 (202) | +0.03 [-0.03, +0.09] | +0.03 [-0.01, +0.06] | +0.00 [-0.00, +0.00] | +0.03 [-0.01, +0.06] | +0.03 [-0.00, +0.07] | +0.01 [-0.03, +0.04] | 0.64 |
| LEMD | E2_25 | 49,466 | 401 | 136 | 322 (89) | +0.00 [-0.08, +0.08] | +0.05 [+0.01, +0.08] | +0.00 [+0.00, +0.00] | +0.04 [+0.01, +0.08] | +0.05 [+0.01, +0.08] | +0.03 [-0.00, +0.07] | 0.61 |
| LEMD | E3 | 34,316 | 6,895 | 2,329 | 322 (291) | -0.03 [-0.11, +0.03] | -0.07 [-0.13, -0.01] | +0.01 [+0.01, +0.02] | -0.08 [-0.14, -0.03] | -0.03 [-0.10, +0.02] | -0.10 [-0.16, -0.04] | 0.74 |
| LEMD | E3b | 34,316 | 8,885 | 3,024 | 322 (301) | +0.10 [+0.03, +0.16] | +0.09 [+0.03, +0.15] | +0.06 [+0.04, +0.08] | +0.04 [-0.02, +0.08] | +0.11 [+0.05, +0.16] | +0.07 [+0.01, +0.12] | 0.82 |
| LEMG | E1_15 | 49,423 | 30 | 11 | 322 (13) | n/r | n/r | n/r | n/r | n/r | n/r | 0.85 |
| LEMG | E1_20 | 49,423 | 6 | 2 | 322 (3) | n/r | n/r | n/r | n/r | n/r | n/r | 1.00 |
| LEMG | E1_25 | 49,423 | 6 | 2 | 322 (3) | n/r | n/r | n/r | n/r | n/r | n/r | 1.00 |
| LEMG | E2_15 | 49,458 | 593 | 207 | 322 (122) | +0.15 [+0.08, +0.23] | -0.05 [-0.15, +0.06] | -0.00 [-0.00, +0.00] | -0.05 [-0.15, +0.06] | -0.05 [-0.16, +0.05] | -0.06 [-0.17, +0.04] | 0.79 |
| LEMG | E2_20 | 49,458 | 267 | 94 | 322 (51) | +0.20 [+0.11, +0.29] | +0.18 [+0.02, +0.31] | +0.00 [+0.00, +0.00] | +0.17 [+0.02, +0.31] | +0.17 [+0.01, +0.30] | +0.16 [+0.00, +0.29] | 0.86 |
| LEMG | E2_25 | 49,458 | 121 | 43 | 322 (27) | +0.20 [+0.08, +0.30] | +0.16 [-0.02, +0.32] | +0.00 [-0.00, +0.00] | +0.16 [-0.02, +0.32] | +0.15 [-0.03, +0.32] | +0.15 [-0.04, +0.31] | 0.89 |
| LEMG | E3 | 49,458 | 8,761 | 3,222 | 322 (291) | +0.29 [+0.25, +0.33] | +0.44 [+0.40, +0.48] | +0.06 [+0.05, +0.08] | +0.40 [+0.36, +0.44] | +0.44 [+0.40, +0.47] | +0.42 [+0.38, +0.46] | 0.92 |
| LEMG | E3b | 49,458 | 15,892 | 6,023 | 322 (320) | +0.24 [+0.20, +0.28] | +0.29 [+0.25, +0.33] | +0.05 [+0.04, +0.06] | +0.26 [+0.22, +0.29] | +0.28 [+0.25, +0.32] | +0.27 [+0.23, +0.31] | 0.84 |
| LEMG | E3_2rwy | 49,458 | 9,572 | 3,528 | 322 (295) | +0.25 [+0.21, +0.29] | +0.44 [+0.40, +0.48] | +0.07 [+0.06, +0.08] | +0.40 [+0.36, +0.44] | +0.44 [+0.40, +0.48] | +0.43 [+0.39, +0.47] | 0.91 |
<!-- END table:T3 -->

- **LEMG, E3.** Corrected GEFS <!--v:g.LEMG.verdict-->beats climatology<!--/v--> (<!--v:g.LEMG.gefs_cor-->+0.44 [+0.40, +0.48]<!--/v-->; raw
  <!--v:g.LEMG.gefs_raw-->+0.29 [+0.25, +0.33]<!--/v-->) and persistence (<!--v:g.LEMG.cor_vs_pers-->+0.40 [+0.36, +0.44]<!--/v-->). The correction's paired
  Brier difference, corrected minus raw, is <!--v:d.LEMG.E3.gefs_cor_raw-->-0.021 [-0.027, -0.016]<!--/v--> (T9): the nearest grid
  point under-forecasts the airport's wind (GEFS speed factor <!--v:f.LEMG.gefs_speed-->1.14-1.48<!--/v-->, 5-95 % of runs, T11).
- **LEMD, E3.** Corrected GEFS <!--v:g.LEMD.verdict-->is worse than climatology<!--/v--> (<!--v:g.LEMD.gefs_cor-->-0.07 [-0.13, -0.01]<!--/v-->; raw
  <!--v:g.LEMD.gefs_raw-->-0.03 [-0.11, +0.03]<!--/v-->), although it discriminates (AUC raw <!--v:g.LEMD.auc_raw-->0.78<!--/v-->): the probabilities are
  miscalibrated (Murphy reliability term <!--v:g.LEMD.rel_raw-->0.022<!--/v--> of a Brier score of <!--v:g.LEMD.bs_raw-->0.149<!--/v-->, T8; this is
  GEFS alone: the raw IFS ENS + GEFS pool has a reliability term of <!--v:p.LEMD.rel_raw-->0.0093<!--/v--> on the
  common sample). GEFS
  over-forecasts Madrid's wind (speed factor <!--v:f.LEMD.gefs_speed-->0.58-0.77<!--/v-->), and scaling the speed does not fix
  what is a diurnal-cycle, direction and gust-definition problem (6.5).
- **For GEFS alone, the minimal correction hurts the rarer gust events at LEMG**, because
  one factor scales the whole distribution (T3, T9): paired BSS difference, corrected minus
  raw, <!--v:d.LEMG.E2_15.gefs-->-0.199 [-0.274, -0.127]<!--/v--> for E2_15 and <!--v:d.LEMG.E2_20.gefs-->-0.027 [-0.140, +0.063]<!--/v--> for E2_20 (interval includes zero).
  In the common pool the correction improves E2_15 (<!--v:d.LEMG.E2_15.pool-->+0.053 [+0.026, +0.090]<!--/v-->) and E2_20's interval
  includes zero (<!--v:d.LEMG.E2_20.pool-->+0.033 [-0.003, +0.072]<!--/v-->). Distributional post-processing is phase 2.

### 6.4 Pooled IFS + GEFS vs each model (common sample)

Only runs where IFS ENS and GEFS both exist, so all systems are scored on the same cases.
This sample is a subset of the GEFS period (coverage at the top), so its numbers are not
comparable with 6.3.

<!-- BEGIN table:T2 -->
BSS vs the walk-forward 5-year climatology [95 % block-bootstrap interval]; n/r = not reportable: fewer than 20 distinct observed valid times with (or without) the event, or fewer than 30 bootstrap blocks. 'Event times' = distinct valid times with the event; 'blocks' = bootstrap blocks in total / containing events. 'Persistence' = the persistence reference (climatology conditioned on the 06 UTC observation) scored against the walk-forward climatology. Last four columns: pool_cor scored against persistence, the fixed 2005-2019 climatology and the in-sample climatology of the verification period, and its ROC area.

| Site | Event | Cases | Event cases | Event times | Blocks (with events) | ifs_raw | gefs_raw | pool_raw | pool_cor | Persistence | pool_cor vs persistence | pool_cor vs 2005-2019 | pool_cor vs in-sample | AUC pool_cor |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| LEMD | E1_15 | 49,118 | 161 | 55 | 320 (39) | +0.07 [+0.04, +0.12] | -1.49 [-2.36, -0.92] | +0.01 [-0.13, +0.13] | +0.08 [+0.04, +0.12] | +0.00 [-0.00, +0.00] | +0.08 [+0.04, +0.12] | +0.07 [+0.03, +0.11] | +0.06 [+0.02, +0.10] | 0.71 |
| LEMD | E1_20 | 49,118 | 18 | 6 | 320 (9) | n/r | n/r | n/r | n/r | n/r | n/r | n/r | n/r | 0.64 |
| LEMD | E1_25 | 49,118 | 0 | 0 | 320 (0) | n/r | n/r | n/r | n/r | n/r | n/r | n/r | n/r | nan |
| LEMD | E2_15 | 44,186 | 3,502 | 1,192 | 289 (242) | +0.24 [+0.19, +0.28] | -0.02 [-0.08, +0.04] | +0.24 [+0.20, +0.28] | +0.13 [+0.09, +0.17] | -0.00 [-0.00, +0.00] | +0.13 [+0.08, +0.17] | +0.15 [+0.10, +0.19] | +0.11 [+0.07, +0.15] | 0.78 |
| LEMD | E2_20 | 44,186 | 1,453 | 496 | 289 (179) | +0.19 [+0.14, +0.24] | +0.04 [-0.02, +0.11] | +0.20 [+0.15, +0.25] | +0.05 [+0.02, +0.08] | +0.00 [-0.00, +0.00] | +0.05 [+0.02, +0.08] | +0.06 [+0.03, +0.09] | +0.03 [+0.00, +0.06] | 0.68 |
| LEMD | E2_25 | 44,186 | 356 | 121 | 289 (77) | +0.07 [-0.00, +0.14] | +0.01 [-0.07, +0.08] | +0.11 [+0.05, +0.17] | +0.05 [+0.02, +0.08] | +0.00 [+0.00, +0.00] | +0.04 [+0.02, +0.08] | +0.05 [+0.02, +0.08] | +0.03 [+0.00, +0.06] | 0.64 |
| LEMD | E3 | 30,902 | 6,123 | 2,071 | 289 (261) | +0.13 [+0.08, +0.19] | -0.02 [-0.09, +0.05] | +0.21 [+0.17, +0.27] | +0.16 [+0.11, +0.21] | +0.01 [+0.01, +0.03] | +0.14 [+0.10, +0.19] | +0.18 [+0.13, +0.23] | +0.13 [+0.08, +0.18] | 0.84 |
| LEMD | E3b | 30,902 | 7,937 | 2,705 | 289 (270) | +0.01 [-0.07, +0.08] | +0.11 [+0.04, +0.17] | +0.19 [+0.14, +0.25] | +0.29 [+0.24, +0.33] | +0.06 [+0.04, +0.08] | +0.24 [+0.19, +0.28] | +0.29 [+0.25, +0.33] | +0.26 [+0.22, +0.31] | 0.88 |
| LEMG | E1_15 | 49,115 | 30 | 11 | 320 (13) | n/r | n/r | n/r | n/r | n/r | n/r | n/r | n/r | 0.86 |
| LEMG | E1_20 | 49,115 | 6 | 2 | 320 (3) | n/r | n/r | n/r | n/r | n/r | n/r | n/r | n/r | 1.00 |
| LEMG | E1_25 | 49,115 | 6 | 2 | 320 (3) | n/r | n/r | n/r | n/r | n/r | n/r | n/r | n/r | 1.00 |
| LEMG | E2_15 | 44,178 | 518 | 181 | 289 (105) | -0.14 [-0.36, +0.00] | +0.17 [+0.08, +0.24] | +0.11 [-0.02, +0.20] | +0.16 [+0.06, +0.24] | +0.00 [-0.00, +0.00] | +0.16 [+0.06, +0.24] | +0.15 [+0.05, +0.24] | +0.14 [+0.05, +0.23] | 0.82 |
| LEMG | E2_20 | 44,178 | 240 | 85 | 289 (44) | +0.17 [+0.02, +0.28] | +0.22 [+0.13, +0.32] | +0.27 [+0.17, +0.35] | +0.30 [+0.20, +0.38] | +0.00 [+0.00, +0.00] | +0.30 [+0.20, +0.37] | +0.29 [+0.19, +0.37] | +0.29 [+0.19, +0.36] | 0.89 |
| LEMG | E2_25 | 44,178 | 116 | 41 | 289 (25) | +0.15 [+0.02, +0.28] | +0.21 [+0.10, +0.32] | +0.22 [+0.10, +0.33] | +0.23 [+0.14, +0.33] | +0.00 [+0.00, +0.00] | +0.23 [+0.14, +0.33] | +0.23 [+0.13, +0.32] | +0.22 [+0.13, +0.32] | 0.91 |
| LEMG | E3 | 44,178 | 7,829 | 2,878 | 289 (262) | +0.42 [+0.37, +0.47] | +0.30 [+0.26, +0.34] | +0.52 [+0.48, +0.55] | +0.52 [+0.48, +0.55] | +0.06 [+0.04, +0.08] | +0.49 [+0.45, +0.52] | +0.52 [+0.48, +0.55] | +0.51 [+0.47, +0.54] | 0.93 |
| LEMG | E3b | 44,178 | 14,315 | 5,424 | 289 (288) | +0.30 [+0.26, +0.35] | +0.22 [+0.18, +0.26] | +0.33 [+0.29, +0.37] | +0.33 [+0.29, +0.37] | +0.05 [+0.03, +0.06] | +0.30 [+0.26, +0.34] | +0.32 [+0.28, +0.36] | +0.31 [+0.27, +0.35] | 0.85 |
| LEMG | E3_2rwy | 44,178 | 8,551 | 3,151 | 289 (265) | +0.46 [+0.41, +0.50] | +0.26 [+0.22, +0.30] | +0.51 [+0.48, +0.55] | +0.51 [+0.48, +0.55] | +0.07 [+0.05, +0.09] | +0.48 [+0.44, +0.51] | +0.51 [+0.48, +0.54] | +0.50 [+0.47, +0.53] | 0.93 |
<!-- END table:T2 -->

### 6.5 Why GEFS fails on E3 at Madrid: the diurnal cycle

BSS by valid hour (T15) and the mean gust by valid hour, model against METAR (T18). At
LEMD the raw GEFS is worst in the early morning, when the observed wind is weak and the
GEFS's is not: the diurnal range of GEFS's mean gust (maximum minus minimum over valid hours)
is <!--v:dg.LEMD.gefs.model-->2.62<!--/v--> kt against <!--v:dg.LEMD.gefs.metar-->7.42<!--/v--> kt in the matched METAR. IFS's range is also smaller than
observed, <!--v:dg.LEMD.ifs.model-->6.40<!--/v--> against <!--v:dg.LEMD.ifs.metar-->7.20<!--/v--> kt, but its whole cycle sits higher: its mean gust is above the
observed at every hour, so its daytime gusts can be too strong even though its daily range
is smaller.
At LEMG skill is positive at every hour.

<!-- BEGIN table:T18 -->
Mean over scored cases (lead >= 9 h) of the raw ensemble-mean gust speed and of the observed 3-hour maximum gust (kt), by valid hour UTC. Each model on its own cases.

| Site | Model | 00 | 03 | 06 | 09 | 12 | 15 | 18 | 21 |
|---|---|---|---|---|---|---|---|---|---|
| LEMD | ifs model | 9.4 | 8.7 | 8.5 | 10.9 | 13.9 | 14.9 | 11.9 | 9.7 |
| LEMD | ifs METAR | 6.9 | 5.8 | 5.4 | 6.1 | 9.4 | 12.6 | 11.9 | 9.1 |
| LEMD | gefs model | 11.0 | 9.6 | 9.0 | 8.8 | 10.2 | 11.4 | 11.1 | 11.5 |
| LEMD | gefs METAR | 6.9 | 5.8 | 5.3 | 6.1 | 9.5 | 12.7 | 12.0 | 9.3 |
| LEMG | ifs model | 8.6 | 8.7 | 8.8 | 12.0 | 17.3 | 17.5 | 12.5 | 8.6 |
| LEMG | ifs METAR | 8.0 | 9.0 | 9.4 | 9.7 | 11.1 | 11.8 | 10.8 | 8.3 |
| LEMG | gefs model | 6.1 | 6.2 | 6.2 | 6.8 | 8.5 | 8.6 | 6.6 | 5.9 |
| LEMG | gefs METAR | 7.9 | 8.9 | 9.3 | 9.7 | 11.1 | 11.8 | 10.8 | 8.3 |
<!-- END table:T18 -->

<!-- BEGIN table:T15 -->
BSS vs walk-forward climatology [95 %], lead 9-72 h; n/r = not reportable: fewer than 20 distinct observed valid times with (or without) the event, or fewer than 30 bootstrap blocks.

**LEMD · E2_20 · common**

| Hour UTC | Cases | Event times | ifs_raw | gefs_raw | pool_raw | pool_cor | persistence |
|---|---|---|---|---|---|---|---|
| 0 | 6,024 | 22 | +0.20 [+0.07, +0.32] | -0.13 [-0.56, +0.16] | +0.22 [+0.04, +0.37] | +0.12 [+0.04, +0.23] | -0.00 [-0.00, +0.00] |
| 3 | 4,017 | 16 | n/r | n/r | n/r | n/r | n/r |
| 6 | 4,013 | 16 | n/r | n/r | n/r | n/r | n/r |
| 9 | 6,027 | 30 | +0.15 [+0.04, +0.25] | -0.16 [-0.48, +0.06] | +0.13 [-0.02, +0.24] | +0.09 [+0.03, +0.15] | +0.00 [-0.00, +0.01] |
| 12 | 6,027 | 74 | +0.23 [+0.11, +0.34] | +0.16 [+0.06, +0.27] | +0.27 [+0.17, +0.36] | +0.11 [+0.06, +0.16] | +0.00 [-0.00, +0.00] |
| 15 | 6,027 | 169 | +0.19 [+0.11, +0.26] | +0.10 [+0.03, +0.18] | +0.21 [+0.14, +0.28] | +0.03 [-0.01, +0.08] | +0.00 [-0.00, +0.00] |
| 18 | 6,027 | 125 | +0.19 [+0.13, +0.27] | +0.12 [+0.05, +0.19] | +0.21 [+0.15, +0.28] | +0.01 [-0.02, +0.04] | +0.00 [-0.00, +0.00] |
| 21 | 6,024 | 44 | +0.14 [+0.06, +0.23] | -0.24 [-0.49, -0.03] | +0.11 [-0.00, +0.21] | +0.04 [+0.00, +0.10] | +0.00 [-0.00, +0.00] |

**LEMD · E2_20 · gefs_long**

| Hour UTC | Cases | Event times | gefs_raw | gefs_cor | persistence |
|---|---|---|---|---|---|
| 0 | 6,744 | 24 | -0.13 [-0.55, +0.14] | +0.13 [-0.00, +0.27] | +0.00 [-0.00, +0.01] |
| 3 | 4,497 | 16 | n/r | n/r | n/r |
| 6 | 4,493 | 17 | n/r | n/r | n/r |
| 9 | 6,747 | 33 | -0.12 [-0.40, +0.08] | +0.11 [+0.02, +0.20] | +0.00 [-0.00, +0.01] |
| 12 | 6,747 | 80 | +0.14 [+0.02, +0.24] | +0.06 [-0.01, +0.11] | +0.00 [-0.00, +0.00] |
| 15 | 6,747 | 188 | +0.10 [+0.04, +0.17] | -0.00 [-0.04, +0.04] | +0.00 [-0.00, +0.00] |
| 18 | 6,747 | 142 | +0.10 [+0.03, +0.17] | +0.01 [-0.02, +0.06] | +0.00 [-0.00, +0.00] |
| 21 | 6,744 | 49 | -0.29 [-0.52, -0.10] | -0.03 [-0.12, +0.06] | +0.00 [-0.00, +0.00] |

**LEMD · E3 · common**

| Hour UTC | Cases | Event times | ifs_raw | gefs_raw | pool_raw | pool_cor | persistence |
|---|---|---|---|---|---|---|---|
| 6 | 4,013 | 81 | -0.35 [-0.64, -0.10] | -1.01 [-1.45, -0.64] | -0.39 [-0.69, -0.13] | +0.05 [-0.12, +0.19] | -0.00 [-0.02, +0.02] |
| 9 | 6,027 | 153 | -0.22 [-0.44, -0.04] | -0.29 [-0.51, -0.11] | -0.08 [-0.27, +0.07] | +0.17 [+0.07, +0.27] | +0.04 [+0.02, +0.07] |
| 12 | 6,027 | 437 | -0.02 [-0.14, +0.09] | +0.11 [+0.03, +0.19] | +0.21 [+0.13, +0.29] | +0.31 [+0.25, +0.38] | +0.02 [+0.01, +0.03] |
| 15 | 6,027 | 696 | +0.27 [+0.20, +0.33] | -0.02 [-0.11, +0.07] | +0.31 [+0.25, +0.36] | +0.11 [+0.04, +0.18] | +0.01 [+0.00, +0.02] |
| 18 | 6,027 | 591 | +0.27 [+0.21, +0.33] | +0.08 [+0.00, +0.17] | +0.29 [+0.23, +0.34] | +0.04 [-0.03, +0.11] | +0.01 [-0.00, +0.01] |
| 21 | 2,781 | 113 | +0.29 [+0.16, +0.40] | -0.05 [-0.28, +0.14] | +0.27 [+0.13, +0.39] | +0.31 [+0.22, +0.39] | +0.01 [-0.01, +0.03] |

**LEMD · E3 · gefs_long**

| Hour UTC | Cases | Event times | gefs_raw | gefs_cor | persistence |
|---|---|---|---|---|---|
| 6 | 4,493 | 87 | -1.06 [-1.57, -0.70] | -0.45 [-0.76, -0.21] | -0.00 [-0.02, +0.02] |
| 9 | 6,747 | 170 | -0.28 [-0.46, -0.11] | -0.04 [-0.17, +0.06] | +0.04 [+0.02, +0.06] |
| 12 | 6,747 | 493 | +0.12 [+0.04, +0.20] | +0.08 [+0.00, +0.14] | +0.02 [+0.01, +0.03] |
| 15 | 6,747 | 793 | -0.04 [-0.12, +0.05] | -0.17 [-0.26, -0.09] | +0.01 [+0.00, +0.02] |
| 18 | 6,747 | 671 | +0.05 [-0.03, +0.12] | -0.08 [-0.16, -0.02] | +0.01 [-0.00, +0.01] |
| 21 | 2,835 | 115 | -0.05 [-0.26, +0.13] | +0.13 [-0.00, +0.25] | +0.01 [-0.01, +0.03] |

**LEMG · E2_20 · common**

| Hour UTC | Cases | Event times | ifs_raw | gefs_raw | pool_raw | pool_cor | persistence |
|---|---|---|---|---|---|---|---|
| 0 | 6,021 | 6 | n/r | n/r | n/r | n/r | n/r |
| 3 | 4,015 | 8 | n/r | n/r | n/r | n/r | n/r |
| 6 | 4,013 | 5 | n/r | n/r | n/r | n/r | n/r |
| 9 | 6,027 | 8 | n/r | n/r | n/r | n/r | n/r |
| 12 | 6,027 | 12 | n/r | n/r | n/r | n/r | n/r |
| 15 | 6,027 | 24 | +0.18 [-0.09, +0.38] | +0.26 [+0.12, +0.40] | +0.32 [+0.15, +0.46] | +0.34 [+0.19, +0.48] | +0.00 [+0.00, +0.00] |
| 18 | 6,027 | 12 | n/r | n/r | n/r | n/r | n/r |
| 21 | 6,021 | 10 | n/r | n/r | n/r | n/r | n/r |

**LEMG · E2_20 · gefs_long**

| Hour UTC | Cases | Event times | gefs_raw | gefs_cor | persistence |
|---|---|---|---|---|---|
| 0 | 6,741 | 7 | n/r | n/r | n/r |
| 3 | 4,495 | 9 | n/r | n/r | n/r |
| 6 | 4,493 | 5 | n/r | n/r | n/r |
| 9 | 6,747 | 8 | n/r | n/r | n/r |
| 12 | 6,747 | 12 | n/r | n/r | n/r |
| 15 | 6,747 | 28 | +0.22 [+0.10, +0.36] | +0.20 [+0.00, +0.40] | +0.00 [+0.00, +0.00] |
| 18 | 6,747 | 15 | n/r | n/r | n/r |
| 21 | 6,741 | 10 | n/r | n/r | n/r |

**LEMG · E3 · common**

| Hour UTC | Cases | Event times | ifs_raw | gefs_raw | pool_raw | pool_cor | persistence |
|---|---|---|---|---|---|---|---|
| 0 | 6,021 | 286 | +0.25 [+0.14, +0.35] | +0.18 [+0.11, +0.25] | +0.38 [+0.31, +0.45] | +0.37 [+0.29, +0.44] | +0.02 [+0.01, +0.04] |
| 3 | 4,015 | 376 | +0.40 [+0.32, +0.47] | +0.09 [+0.04, +0.15] | +0.44 [+0.39, +0.50] | +0.47 [+0.41, +0.53] | +0.04 [+0.02, +0.06] |
| 6 | 4,013 | 425 | +0.45 [+0.37, +0.51] | +0.12 [+0.06, +0.18] | +0.47 [+0.41, +0.52] | +0.47 [+0.41, +0.52] | +0.03 [+0.01, +0.05] |
| 9 | 6,027 | 416 | +0.35 [+0.27, +0.42] | +0.24 [+0.18, +0.31] | +0.47 [+0.42, +0.53] | +0.46 [+0.40, +0.52] | +0.17 [+0.15, +0.20] |
| 12 | 6,027 | 359 | +0.43 [+0.35, +0.51] | +0.38 [+0.33, +0.43] | +0.54 [+0.49, +0.59] | +0.54 [+0.49, +0.59] | +0.08 [+0.06, +0.11] |
| 15 | 6,027 | 358 | +0.53 [+0.46, +0.59] | +0.54 [+0.50, +0.59] | +0.64 [+0.59, +0.68] | +0.64 [+0.59, +0.69] | +0.04 [+0.02, +0.06] |
| 18 | 6,027 | 352 | +0.60 [+0.53, +0.65] | +0.45 [+0.40, +0.50] | +0.66 [+0.61, +0.70] | +0.66 [+0.62, +0.71] | +0.03 [+0.01, +0.05] |
| 21 | 6,021 | 306 | +0.39 [+0.28, +0.48] | +0.29 [+0.23, +0.35] | +0.50 [+0.43, +0.56] | +0.49 [+0.41, +0.56] | +0.03 [+0.01, +0.05] |

**LEMG · E3 · gefs_long**

| Hour UTC | Cases | Event times | gefs_raw | gefs_cor | persistence |
|---|---|---|---|---|---|
| 0 | 6,741 | 321 | +0.17 [+0.11, +0.23] | +0.14 [+0.03, +0.24] | +0.02 [+0.01, +0.04] |
| 3 | 4,495 | 413 | +0.09 [+0.04, +0.15] | +0.37 [+0.29, +0.44] | +0.04 [+0.02, +0.06] |
| 6 | 4,493 | 474 | +0.11 [+0.05, +0.17] | +0.41 [+0.35, +0.47] | +0.03 [+0.01, +0.05] |
| 9 | 6,747 | 469 | +0.23 [+0.17, +0.29] | +0.40 [+0.34, +0.46] | +0.17 [+0.15, +0.19] |
| 12 | 6,747 | 404 | +0.36 [+0.30, +0.41] | +0.50 [+0.44, +0.55] | +0.09 [+0.06, +0.11] |
| 15 | 6,747 | 401 | +0.54 [+0.49, +0.59] | +0.63 [+0.58, +0.67] | +0.04 [+0.03, +0.06] |
| 18 | 6,747 | 398 | +0.44 [+0.39, +0.49] | +0.59 [+0.54, +0.64] | +0.03 [+0.02, +0.05] |
| 21 | 6,741 | 342 | +0.28 [+0.22, +0.34] | +0.39 [+0.31, +0.47] | +0.03 [+0.02, +0.05] |
<!-- END table:T15 -->

### 6.6 Skill by lead and by year

<!-- BEGIN table:T7 -->
Nominal lead from 00 UTC; the effective lead (from the time the forecast is in hand) is in T17.

| Site | Event | Sample | System | 9-24 h | 27-48 h | 51-72 h |
|---|---|---|---|---|---|---|
| LEMD | E2_20 | common | ifs_raw | +0.18 [+0.12, +0.24] | +0.19 [+0.13, +0.25] | +0.20 [+0.15, +0.25] |
| LEMD | E2_20 | common | ifs_cor | +0.04 [+0.01, +0.08] | +0.04 [+0.01, +0.07] | +0.03 [+0.01, +0.06] |
| LEMD | E2_20 | common | gefs_raw | +0.01 [-0.06, +0.09] | +0.05 [-0.02, +0.12] | +0.06 [+0.00, +0.13] |
| LEMD | E2_20 | common | gefs_cor | +0.03 [-0.02, +0.08] | +0.02 [-0.02, +0.06] | +0.04 [+0.01, +0.08] |
| LEMD | E2_20 | common | pool_raw | +0.20 [+0.14, +0.26] | +0.21 [+0.15, +0.26] | +0.20 [+0.15, +0.25] |
| LEMD | E2_20 | common | pool_cor | +0.06 [+0.02, +0.10] | +0.05 [+0.02, +0.08] | +0.05 [+0.02, +0.08] |
| LEMD | E2_20 | common | persistence | +0.00 [-0.00, +0.00] | +0.00 [-0.00, +0.00] | +0.00 [-0.00, +0.00] |
| LEMD | E2_20 | gefs_long | gefs_raw | +0.01 [-0.06, +0.08] | +0.03 [-0.03, +0.10] | +0.05 [-0.01, +0.11] |
| LEMD | E2_20 | gefs_long | gefs_cor | +0.02 [-0.02, +0.07] | +0.02 [-0.02, +0.06] | +0.04 [+0.01, +0.07] |
| LEMD | E2_20 | gefs_long | persistence | +0.00 [-0.00, +0.00] | +0.00 [-0.00, +0.00] | +0.00 [-0.00, +0.00] |
| LEMD | E3 | common | ifs_raw | +0.14 [+0.07, +0.20] | +0.11 [+0.05, +0.17] | +0.15 [+0.09, +0.20] |
| LEMD | E3 | common | ifs_cor | +0.17 [+0.11, +0.22] | +0.17 [+0.12, +0.22] | +0.18 [+0.13, +0.23] |
| LEMD | E3 | common | gefs_raw | -0.02 [-0.10, +0.07] | -0.05 [-0.12, +0.03] | -0.01 [-0.08, +0.06] |
| LEMD | E3 | common | gefs_cor | -0.06 [-0.13, +0.01] | -0.07 [-0.14, -0.00] | -0.04 [-0.10, +0.02] |
| LEMD | E3 | common | pool_raw | +0.24 [+0.18, +0.29] | +0.19 [+0.14, +0.25] | +0.22 [+0.17, +0.26] |
| LEMD | E3 | common | pool_cor | +0.16 [+0.10, +0.22] | +0.15 [+0.10, +0.20] | +0.16 [+0.11, +0.21] |
| LEMD | E3 | common | persistence | +0.04 [+0.02, +0.06] | +0.01 [-0.00, +0.02] | +0.00 [-0.01, +0.01] |
| LEMD | E3 | gefs_long | gefs_raw | -0.02 [-0.10, +0.05] | -0.05 [-0.13, +0.02] | -0.02 [-0.09, +0.04] |
| LEMD | E3 | gefs_long | gefs_cor | -0.07 [-0.14, -0.00] | -0.08 [-0.15, -0.02] | -0.05 [-0.12, +0.00] |
| LEMD | E3 | gefs_long | persistence | +0.03 [+0.02, +0.05] | +0.01 [-0.00, +0.02] | +0.00 [-0.00, +0.01] |
| LEMD | E3b | common | ifs_raw | -0.02 [-0.10, +0.07] | +0.00 [-0.08, +0.09] | +0.03 [-0.05, +0.11] |
| LEMD | E3b | common | ifs_cor | +0.20 [+0.15, +0.26] | +0.23 [+0.17, +0.28] | +0.24 [+0.19, +0.29] |
| LEMD | E3b | common | gefs_raw | +0.11 [+0.04, +0.18] | +0.10 [+0.02, +0.17] | +0.12 [+0.05, +0.18] |
| LEMD | E3b | common | gefs_cor | +0.09 [+0.02, +0.16] | +0.09 [+0.03, +0.16] | +0.11 [+0.05, +0.17] |
| LEMD | E3b | common | pool_raw | +0.20 [+0.14, +0.26] | +0.19 [+0.12, +0.25] | +0.20 [+0.14, +0.25] |
| LEMD | E3b | common | pool_cor | +0.28 [+0.23, +0.33] | +0.28 [+0.24, +0.33] | +0.29 [+0.24, +0.34] |
| LEMD | E3b | common | persistence | +0.15 [+0.11, +0.19] | +0.04 [+0.02, +0.06] | +0.01 [-0.00, +0.02] |
| LEMD | E3b | gefs_long | gefs_raw | +0.11 [+0.04, +0.18] | +0.09 [+0.02, +0.15] | +0.11 [+0.04, +0.17] |
| LEMD | E3b | gefs_long | gefs_cor | +0.09 [+0.02, +0.14] | +0.09 [+0.02, +0.14] | +0.11 [+0.04, +0.16] |
| LEMD | E3b | gefs_long | persistence | +0.14 [+0.11, +0.17] | +0.03 [+0.01, +0.05] | +0.01 [-0.00, +0.02] |
| LEMG | E2_20 | common | ifs_raw | +0.11 [-0.16, +0.28] | +0.22 [+0.07, +0.32] | +0.19 [+0.02, +0.29] |
| LEMG | E2_20 | common | ifs_cor | +0.22 [+0.10, +0.31] | +0.22 [+0.14, +0.30] | +0.19 [+0.11, +0.25] |
| LEMG | E2_20 | common | gefs_raw | +0.24 [+0.10, +0.37] | +0.22 [+0.09, +0.34] | +0.22 [+0.10, +0.32] |
| LEMG | E2_20 | common | gefs_cor | +0.13 [-0.15, +0.35] | +0.21 [-0.01, +0.36] | +0.21 [+0.03, +0.34] |
| LEMG | E2_20 | common | pool_raw | +0.26 [+0.09, +0.38] | +0.29 [+0.17, +0.38] | +0.25 [+0.14, +0.34] |
| LEMG | E2_20 | common | pool_cor | +0.31 [+0.16, +0.42] | +0.31 [+0.20, +0.41] | +0.27 [+0.17, +0.36] |
| LEMG | E2_20 | common | persistence | +0.00 [-0.00, +0.00] | +0.00 [+0.00, +0.00] | +0.00 [+0.00, +0.00] |
| LEMG | E2_20 | gefs_long | gefs_raw | +0.22 [+0.08, +0.34] | +0.20 [+0.07, +0.31] | +0.20 [+0.10, +0.30] |
| LEMG | E2_20 | gefs_long | gefs_cor | +0.12 [-0.15, +0.34] | +0.19 [-0.01, +0.35] | +0.20 [+0.05, +0.32] |
| LEMG | E2_20 | gefs_long | persistence | +0.00 [-0.00, +0.00] | +0.00 [+0.00, +0.00] | +0.00 [-0.00, +0.00] |
| LEMG | E3 | common | ifs_raw | +0.44 [+0.38, +0.49] | +0.42 [+0.36, +0.48] | +0.42 [+0.36, +0.47] |
| LEMG | E3 | common | ifs_cor | +0.50 [+0.46, +0.55] | +0.47 [+0.43, +0.52] | +0.46 [+0.41, +0.50] |
| LEMG | E3 | common | gefs_raw | +0.36 [+0.31, +0.40] | +0.29 [+0.25, +0.33] | +0.27 [+0.23, +0.31] |
| LEMG | E3 | common | gefs_cor | +0.46 [+0.41, +0.50] | +0.44 [+0.39, +0.49] | +0.42 [+0.37, +0.46] |
| LEMG | E3 | common | pool_raw | +0.55 [+0.52, +0.59] | +0.52 [+0.48, +0.55] | +0.49 [+0.46, +0.53] |
| LEMG | E3 | common | pool_cor | +0.55 [+0.51, +0.59] | +0.52 [+0.48, +0.56] | +0.49 [+0.45, +0.53] |
| LEMG | E3 | common | persistence | +0.20 [+0.16, +0.24] | +0.02 [+0.01, +0.04] | -0.00 [-0.01, +0.00] |
| LEMG | E3 | gefs_long | gefs_raw | +0.34 [+0.30, +0.39] | +0.28 [+0.24, +0.32] | +0.26 [+0.22, +0.30] |
| LEMG | E3 | gefs_long | gefs_cor | +0.46 [+0.42, +0.50] | +0.44 [+0.40, +0.49] | +0.42 [+0.38, +0.46] |
| LEMG | E3 | gefs_long | persistence | +0.20 [+0.17, +0.24] | +0.03 [+0.01, +0.04] | -0.00 [-0.01, +0.01] |
| LEMG | E3b | common | ifs_raw | +0.41 [+0.37, +0.45] | +0.27 [+0.22, +0.31] | +0.26 [+0.22, +0.31] |
| LEMG | E3b | common | ifs_cor | +0.42 [+0.38, +0.46] | +0.26 [+0.22, +0.31] | +0.25 [+0.21, +0.30] |
| LEMG | E3b | common | gefs_raw | +0.32 [+0.28, +0.37] | +0.19 [+0.15, +0.24] | +0.17 [+0.13, +0.22] |
| LEMG | E3b | common | gefs_cor | +0.34 [+0.30, +0.39] | +0.24 [+0.20, +0.29] | +0.24 [+0.19, +0.29] |
| LEMG | E3b | common | pool_raw | +0.44 [+0.41, +0.48] | +0.29 [+0.25, +0.34] | +0.28 [+0.24, +0.32] |
| LEMG | E3b | common | pool_cor | +0.44 [+0.40, +0.47] | +0.30 [+0.26, +0.34] | +0.29 [+0.24, +0.33] |
| LEMG | E3b | common | persistence | +0.12 [+0.10, +0.15] | +0.03 [+0.02, +0.05] | +0.01 [-0.00, +0.01] |
| LEMG | E3b | gefs_long | gefs_raw | +0.34 [+0.30, +0.38] | +0.21 [+0.17, +0.25] | +0.19 [+0.14, +0.23] |
| LEMG | E3b | gefs_long | gefs_cor | +0.37 [+0.33, +0.41] | +0.26 [+0.22, +0.30] | +0.26 [+0.22, +0.30] |
| LEMG | E3b | gefs_long | persistence | +0.12 [+0.10, +0.15] | +0.03 [+0.02, +0.05] | +0.01 [-0.00, +0.01] |
<!-- END table:T7 -->

<!-- BEGIN table:T14 -->
BSS vs walk-forward climatology [95 %], lead 9-72 h; n/r = not reportable: fewer than 20 distinct observed valid times with (or without) the event, or fewer than 30 bootstrap blocks.

**LEMD · E2_20 · common**

| Year | Cases | Event times | ifs_raw | gefs_raw | pool_raw | pool_cor | persistence |
|---|---|---|---|---|---|---|---|
| 2020 | 1,716 | 17 | n/r | n/r | n/r | n/r | n/r |
| 2021 | 8,006 | 71 | +0.06 [-0.08, +0.16] | +0.05 [-0.06, +0.15] | +0.15 [+0.04, +0.24] | +0.05 [-0.01, +0.11] | +0.00 [-0.00, +0.01] |
| 2022 | 8,027 | 73 | +0.08 [+0.00, +0.18] | -0.12 [-0.27, -0.01] | +0.07 [-0.02, +0.17] | -0.02 [-0.06, +0.03] | +0.00 [-0.00, +0.01] |
| 2023 | 8,030 | 117 | +0.31 [+0.18, +0.42] | +0.17 [+0.03, +0.29] | +0.31 [+0.18, +0.42] | +0.10 [+0.02, +0.18] | -0.00 [-0.01, +0.00] |
| 2024 | 3,080 | 45 | n/r | n/r | n/r | n/r | n/r |
| 2025 | 8,028 | 65 | +0.17 [+0.04, +0.30] | -0.05 [-0.17, +0.03] | +0.15 [+0.04, +0.27] | +0.00 [-0.05, +0.06] | -0.00 [-0.00, +0.00] |
| 2026 | 7,299 | 108 | +0.25 [+0.16, +0.32] | +0.08 [-0.06, +0.19] | +0.24 [+0.14, +0.33] | +0.05 [-0.02, +0.11] | +0.00 [-0.00, +0.01] |

**LEMD · E2_20 · gefs_long**

| Year | Cases | Event times | gefs_raw | gefs_cor | persistence |
|---|---|---|---|---|---|
| 2020 | 2,024 | 20 | n/r | n/r | n/r |
| 2021 | 8,006 | 71 | +0.05 [-0.06, +0.15] | +0.05 [-0.00, +0.11] | +0.00 [-0.00, +0.01] |
| 2022 | 8,027 | 73 | -0.12 [-0.27, -0.01] | -0.05 [-0.09, +0.00] | +0.00 [-0.00, +0.01] |
| 2023 | 8,030 | 117 | +0.17 [+0.03, +0.29] | +0.07 [-0.03, +0.17] | -0.00 [-0.01, +0.00] |
| 2024 | 8,052 | 95 | -0.00 [-0.19, +0.15] | +0.02 [-0.07, +0.14] | +0.00 [-0.00, +0.01] |
| 2025 | 8,028 | 65 | -0.05 [-0.17, +0.03] | -0.01 [-0.07, +0.06] | -0.00 [-0.00, +0.00] |
| 2026 | 7,299 | 108 | +0.08 [-0.06, +0.19] | +0.02 [-0.04, +0.08] | +0.00 [-0.00, +0.01] |

**LEMD · E3 · common**

| Year | Cases | Event times | ifs_raw | gefs_raw | pool_raw | pool_cor | persistence |
|---|---|---|---|---|---|---|---|
| 2020 | 1,299 | 52 | n/r | n/r | n/r | n/r | n/r |
| 2021 | 5,538 | 312 | +0.04 [-0.07, +0.17] | -0.02 [-0.17, +0.12] | +0.14 [+0.02, +0.25] | +0.11 [+0.01, +0.21] | +0.01 [-0.01, +0.04] |
| 2022 | 5,551 | 394 | +0.14 [+0.02, +0.25] | -0.25 [-0.44, -0.06] | +0.12 [+0.00, +0.24] | +0.02 [-0.13, +0.15] | +0.01 [-0.00, +0.03] |
| 2023 | 5,554 | 392 | +0.23 [+0.10, +0.36] | -0.02 [-0.17, +0.13] | +0.27 [+0.15, +0.38] | +0.16 [+0.04, +0.29] | +0.02 [-0.01, +0.05] |
| 2024 | 2,374 | 139 | n/r | n/r | n/r | n/r | n/r |
| 2025 | 5,573 | 350 | +0.01 [-0.15, +0.16] | -0.07 [-0.20, +0.07] | +0.17 [+0.07, +0.27] | +0.14 [+0.06, +0.21] | +0.01 [-0.00, +0.02] |
| 2026 | 5,013 | 432 | +0.14 [-0.07, +0.29] | +0.08 [-0.12, +0.22] | +0.28 [+0.13, +0.39] | +0.22 [+0.09, +0.32] | +0.02 [-0.00, +0.04] |

**LEMD · E3 · gefs_long**

| Year | Cases | Event times | gefs_raw | gefs_cor | persistence |
|---|---|---|---|---|---|
| 2020 | 1,495 | 63 | n/r | n/r | n/r |
| 2021 | 5,538 | 312 | -0.02 [-0.17, +0.12] | -0.01 [-0.14, +0.11] | +0.01 [-0.01, +0.04] |
| 2022 | 5,551 | 394 | -0.25 [-0.44, -0.06] | -0.25 [-0.43, -0.08] | +0.01 [-0.00, +0.03] |
| 2023 | 5,554 | 392 | -0.02 [-0.17, +0.13] | -0.07 [-0.24, +0.08] | +0.02 [-0.01, +0.05] |
| 2024 | 5,592 | 386 | +0.06 [-0.11, +0.19] | +0.02 [-0.13, +0.16] | +0.01 [-0.01, +0.03] |
| 2025 | 5,573 | 350 | -0.07 [-0.20, +0.07] | -0.09 [-0.20, +0.02] | +0.01 [-0.00, +0.02] |
| 2026 | 5,013 | 432 | +0.08 [-0.12, +0.22] | -0.04 [-0.20, +0.09] | +0.02 [-0.00, +0.04] |

**LEMG · E2_20 · common**

| Year | Cases | Event times | ifs_raw | gefs_raw | pool_raw | pool_cor | persistence |
|---|---|---|---|---|---|---|---|
| 2020 | 1,716 | 0 | n/r | n/r | n/r | n/r | n/r |
| 2021 | 8,004 | 4 | n/r | n/r | n/r | n/r | n/r |
| 2022 | 8,027 | 11 | n/r | n/r | n/r | n/r | n/r |
| 2023 | 8,030 | 7 | n/r | n/r | n/r | n/r | n/r |
| 2024 | 3,080 | 20 | n/r | n/r | n/r | n/r | n/r |
| 2025 | 8,022 | 22 | +0.13 [-0.02, +0.25] | +0.17 [+0.01, +0.28] | +0.18 [+0.05, +0.28] | +0.19 [+0.05, +0.30] | +0.00 [-0.00, +0.00] |
| 2026 | 7,299 | 21 | +0.12 [-0.31, +0.31] | +0.22 [+0.04, +0.38] | +0.23 [-0.05, +0.39] | +0.27 [-0.01, +0.42] | -0.00 [-0.00, +0.00] |

**LEMG · E2_20 · gefs_long**

| Year | Cases | Event times | gefs_raw | gefs_cor | persistence |
|---|---|---|---|---|---|
| 2020 | 2,024 | 2 | n/r | n/r | n/r |
| 2021 | 8,004 | 4 | n/r | n/r | n/r |
| 2022 | 8,027 | 11 | n/r | n/r | n/r |
| 2023 | 8,030 | 7 | n/r | n/r | n/r |
| 2024 | 8,052 | 27 | +0.09 [-0.18, +0.20] | +0.13 [-0.41, +0.33] | +0.00 [-0.00, +0.00] |
| 2025 | 8,022 | 22 | +0.17 [+0.01, +0.28] | +0.07 [-0.30, +0.30] | +0.00 [-0.00, +0.00] |
| 2026 | 7,299 | 21 | +0.22 [+0.04, +0.38] | +0.20 [-0.07, +0.36] | -0.00 [-0.00, +0.00] |

**LEMG · E3 · common**

| Year | Cases | Event times | ifs_raw | gefs_raw | pool_raw | pool_cor | persistence |
|---|---|---|---|---|---|---|---|
| 2020 | 1,716 | 110 | n/r | n/r | n/r | n/r | n/r |
| 2021 | 8,004 | 559 | +0.50 [+0.40, +0.59] | +0.29 [+0.21, +0.38] | +0.55 [+0.48, +0.62] | +0.57 [+0.49, +0.64] | +0.07 [+0.04, +0.11] |
| 2022 | 8,027 | 472 | +0.55 [+0.48, +0.63] | +0.31 [+0.22, +0.41] | +0.57 [+0.50, +0.64] | +0.58 [+0.51, +0.65] | +0.09 [+0.06, +0.12] |
| 2023 | 8,030 | 566 | +0.42 [+0.31, +0.52] | +0.31 [+0.22, +0.39] | +0.52 [+0.45, +0.59] | +0.51 [+0.44, +0.59] | +0.03 [-0.01, +0.06] |
| 2024 | 3,080 | 280 | n/r | n/r | n/r | n/r | n/r |
| 2025 | 8,022 | 487 | +0.22 [+0.05, +0.37] | +0.23 [+0.16, +0.30] | +0.41 [+0.31, +0.50] | +0.40 [+0.29, +0.50] | +0.03 [-0.00, +0.06] |
| 2026 | 7,299 | 423 | +0.39 [+0.22, +0.54] | +0.37 [+0.27, +0.46] | +0.53 [+0.43, +0.62] | +0.51 [+0.40, +0.61] | +0.07 [+0.04, +0.10] |

**LEMG · E3 · gefs_long**

| Year | Cases | Event times | gefs_raw | gefs_cor | persistence |
|---|---|---|---|---|---|
| 2020 | 2,024 | 145 | n/r | n/r | n/r |
| 2021 | 8,004 | 559 | +0.29 [+0.21, +0.38] | +0.48 [+0.39, +0.57] | +0.07 [+0.04, +0.11] |
| 2022 | 8,027 | 472 | +0.31 [+0.22, +0.41] | +0.46 [+0.38, +0.54] | +0.09 [+0.06, +0.12] |
| 2023 | 8,030 | 566 | +0.31 [+0.22, +0.39] | +0.40 [+0.30, +0.50] | +0.03 [-0.01, +0.06] |
| 2024 | 8,052 | 589 | +0.26 [+0.16, +0.38] | +0.47 [+0.38, +0.56] | +0.07 [+0.03, +0.10] |
| 2025 | 8,022 | 487 | +0.23 [+0.16, +0.30] | +0.37 [+0.25, +0.48] | +0.03 [-0.00, +0.06] |
| 2026 | 7,299 | 423 | +0.37 [+0.27, +0.46] | +0.47 [+0.35, +0.58] | +0.07 [+0.04, +0.10] |
<!-- END table:T14 -->

![BSS by lead](img/phase1_bss_by_lead.png)

### 6.7 Reliability, economic value and two case studies

![Reliability](img/phase1_reliability.png)

At LEMG the pooled probability is overconfident in its highest bins: in the top bin the mean
forecast is <!--v:rel.LEMG.pool_cor.top_p-->98%<!--/v--> against <!--v:rel.LEMG.pool_cor.top_o-->88%<!--/v--> observed with the correction, and <!--v:rel.LEMG.pool_raw.top_p-->97%<!--/v--> against <!--v:rel.LEMG.pool_raw.top_o-->90%<!--/v--> raw
(`results/phase1/reliability.csv`).

<!-- BEGIN table:T10 -->
| Site | Sample | System | max V | at C/L | C/L range with V > 0 |
|---|---|---|---|---|---|
| LEMD | common | gefs_cor | 0.33 | 0.20 | 0.13-0.62 |
| LEMD | common | gefs_raw | 0.44 | 0.20 | 0.09-0.55 |
| LEMD | common | ifs_cor | 0.49 | 0.20 | 0.09-0.79 |
| LEMD | common | ifs_raw | 0.62 | 0.20 | 0.03-0.59 |
| LEMD | common | pool_cor | 0.47 | 0.20 | 0.09-0.79 |
| LEMD | common | pool_raw | 0.60 | 0.20 | 0.03-0.66 |
| LEMD | gefs_long | gefs_cor | 0.32 | 0.20 | 0.14-0.62 |
| LEMD | gefs_long | gefs_raw | 0.43 | 0.20 | 0.10-0.55 |
| LEMG | common | gefs_cor | 0.72 | 0.18 | 0.02-0.75 |
| LEMG | common | gefs_raw | 0.52 | 0.18 | 0.08-0.89 |
| LEMG | common | ifs_cor | 0.72 | 0.18 | 0.03-0.81 |
| LEMG | common | ifs_raw | 0.74 | 0.18 | 0.02-0.72 |
| LEMG | common | pool_cor | 0.75 | 0.18 | 0.02-0.87 |
| LEMG | common | pool_raw | 0.75 | 0.18 | 0.02-0.89 |
| LEMG | gefs_long | gefs_cor | 0.72 | 0.18 | 0.02-0.76 |
| LEMG | gefs_long | gefs_raw | 0.51 | 0.18 | 0.08-0.89 |
<!-- END table:T10 -->

![Economic value](img/phase1_value_E3_LEMD.png)

**Case chosen by the observation.** Rule as implemented (`case_study` in
`scripts/phase1_crosswind.py`): the valid time with the highest observed best-axis gust
crosswind at LEMD among valid times that have a pooled raw E2_20 probability and an
observed E2_20 (no separate common-sample or scored-lead gate); the run shown is the one of
the previous day at 00 UTC, or failing that the latest run at least 24 h earlier. Result:
window ending <!--v:cs.time-->2026-02-05 15 UTC<!--/v-->, run of <!--v:cs.init-->2026-02-04<!--/v-->; in that 3-hour window the maximum best-axis
gust crosswind was <!--v:cs.xw-->38.2<!--/v--> kt and the maximum METAR gust <!--v:cs.gust-->44<!--/v--> kt, two maxima of the same window
taken separately (not necessarily from the same report):

![Case chosen by the observation](img/phase1_case_LEMD.png)

**Case chosen by the forecast** (Lerch et al. 2017: choosing cases only by what happened
favours forecasts that cried wolf). Highest pooled raw P(E3) at LEMD among scored cases,
ties broken by the earliest time: P = <!--v:cs2.p-->1.00<!--/v--> for <!--v:cs2.time-->2020-10-19 15 UTC<!--/v--> (run of <!--v:cs2.init-->2020-10-17<!--/v-->,
lead <!--v:cs2.lead-->63<!--/v--> h); E3 was <!--v:cs2.obs-->not observed (a false alarm)<!--/v-->.

![Case chosen by the forecast](img/phase1_case_forecast_LEMD.png)

## 7. Limitations

- **Latency.** Scores use 00 UTC runs only, with the latency of section 4. A user with the
  06 UTC or 12 UTC runs would have more recent forecasts; this is not evaluated. The
  open-data release time is the end of ECMWF's dissemination window, not a measured
  arrival time, and NCEP gives a window, not a minute.
- **Persistence anchor.** The persistence reference uses the 06 UTC observation for every
  system; a user of IFS at 07:40 UTC would also have the 07:00 and 07:30 METARs, while for
  GEFS (in hand at 06:00 UTC) the 06:00 METAR may not yet be available, which can only
  favour persistence (section 4). Phase 2 anchors at 03 UTC.
- **First lead.** At the first scored lead the 3-hour gust window (06:00, 09:00] UTC has partly
  elapsed when the pool is in hand (07:40 UTC).
- **Model changes.** IFS changed cycle several times and doubled the ENS resolution in
  June 2023 (section 4); the scores average over those versions.
- **Grid point vs airport.** A 0.25 deg grid-point value is an area average, not the wind on
  the runway. At LEMG the nearest grid point lies inland of the coastal airport (speed
  factors in `results/phase1/factor_summary.csv`).
- **Gust definitions differ.** IFS `10fg` is a 3-hour maximum, GEFS's gust is
  instantaneous, and a METAR gust is reported only when it exceeds the mean by 10 kt or
  more. The 3-hour window is the closest comparable truth, not an identical one.
- **No runway-configuration logs.** E3 is the AIP wind criterion computed from the wind,
  not an observed configuration change; these results say nothing about actual switches
  or capacity. E1/E2 use the best axis, a lower bound of the crosswind on the runway in use.
- **METAR resolution.** 10-minute mean wind, direction to 10 deg, half-hourly reports.
- **Climatology drift** (6.2): a 5-year walk-forward window still lags a step change.
- **Rare events.** E1 is not verifiable except E1_15 at LEMD; scores failing the event or
  block gate are n/r.
- **Ensemble size.** The pool has more members than either model; part of its advantage
  may come from size alone (no ensemble-size-adjusted Brier score is computed).
- **Minimal correction.** One factor per model, site and lead block cannot fix direction
  errors or the shape of the distribution. It makes the pooled E3 probability worse at LEMD
  (section 1), and for GEFS alone it hurts E2_15 at LEMG (6.3).

## 8. How to run

```bash
~/.venvs/awr/bin/python -m pytest -q                                   # unit tests
~/.venvs/awr/bin/python scripts/phase1_crosswind.py                    # whole phase 1, then renders README.md and this file
~/.venvs/awr/bin/python scripts/phase1_crosswind.py --check-manifest   # exit 1 if any input differs from the manifest
~/.venvs/awr/bin/python scripts/render_readme.py --check               # exit 1 if a document is stale
```

Last run: <!--v:runtime_s-->2865<!--/v--> s, peak memory <!--v:peak_mb-->592<!--/v--> MB. Inputs are read from `AWR_DATA_DIR`;
outputs go to `results/phase1/`, `docs/img/phase1_*.png` and, for per-case tables,
`AWR_DATA_DIR/phase1/` (outside the repository).

## 9. Where every number comes from

| Numbers | File (table) |
|---|---|
| Data cut-off, exact input files | `input_manifest.json`, `summary.json` |
| Primary result | `summary.json` (`primary`), `metrics.csv` |
| Observed events, VRB-rule counts, missing observations | `observed_event_counts.csv` (T1) |
| BSS, intervals, AUC, persistence and secondary references | `metrics.csv` (T2-T8) |
| Paired differences, p-values, Benjamini-Hochberg | `paired_differences.csv` (T9) |
| Economic value | `economic_value.csv` (T10) |
| Walk-forward factors | `factor_summary.csv` (T11) |
| METAR by year | `metar_yearly.csv` (T12) |
| Case studies | `summary.json` (T13) |
| BSS by run year, by valid hour | `bss_by_year.csv` (T14), `bss_by_hour.csv` (T15) |
| Block length | `block_length.csv` (T16) |
| Latency and effective lead | `lead_latency.csv` (T17) |
| Diurnal cycle of the gust | `diurnal_gust.csv` (T18) |
| Runtime, memory, settings | `summary.json` |

Sources for definitions: `docs/sources_phase1.md`. Data licences and attribution:
[`DATA_LICENSES.md`](DATA_LICENSES.md).

## Erratum: the persistence reference crossed the year

**What was wrong.** `awr.verify.walk_forward_persistence` takes the historical label at run day + lead
and counts the pair in the year of the run day. A run of 29-31 December whose lead reaches January
therefore put a January label into the table used for the whole of that January's year. In this phase
that label only enters the December cell, which is consulted by December runs, after the label was
observed, so no forecast consumed a label it could not have had (checked by a test). But the table of a
year held labels of that same year, against the rule the walk-forward references are meant to follow,
and the same code would let test labels into phase 7.

**The fix.** `awr/frozen_refs.py` (`walk_forward_persistence_complete`) builds the table of each issue
year from complete pairs only: state and label both inside the five calendar years before the issue
year, and the label available before 1 January of that year. `scripts/phase1_erratum.py` first checks
the METAR files against `results/phase1/input_manifest.json` and reproduces the published persistence and
climatology of every case exactly; then it recomputes P with complete pairs and scores every published
figure that involves P on the published samples, seeds and bootstrap resamples. The direction of each
difference is the measured one. The published result files are not regenerated: the figures below come
from `results/phase1/erratum_year_crossing.json` (summary) and `erratum_year_crossing.csv` (every row).

<!-- BEGIN erratum -->
E3, all scored leads, primary sample; BSS and paired difference (complete pairs minus published) with 95 % block-bootstrap intervals on the published resamples (1000 resamples, same seeds).

| Airport | P vs C, published | P vs C, complete pairs | Difference | Primary system vs P, published | Primary system vs P, complete pairs | Difference |
|---|---|---|---|---|---|---|
| LEMG | +0.0609 [+0.0445, +0.0768] | +0.0607 [+0.0444, +0.0766] | -0.00022 [-0.00058, +0.00008] | +0.4868 [+0.4493, +0.5221] | +0.4869 [+0.4493, +0.5222] | +0.00012 [-0.00004, +0.00031] |
| LEMD | +0.0146 [+0.0051, +0.0254] | +0.0145 [+0.0050, +0.0253] | -0.00007 [-0.00015, +0.00001] | +0.1447 [+0.0963, +0.1942] | +0.1447 [+0.0964, +0.1943] | +0.00006 [-0.00001, +0.00013] |

- LEMG: the fix makes no clear change in the skill of P over C (point estimate lower; the interval includes zero) and makes no clear change in the skill of the primary system over P (point estimate higher; the interval includes zero). Brier score of P 0.13522 published, 0.13525 with complete pairs (difference +0.000031 [-0.000011, +0.000083]).
- LEMD: the fix makes no clear change in the skill of P over C (point estimate lower; the interval includes zero) and makes no clear change in the skill of the primary system over P (point estimate higher; the interval includes zero). Brier score of P 0.14179 published, 0.14180 with complete pairs (difference +0.000009 [-0.000002, +0.000020]).

Every reportable figure of the phase that involves P (T2-T8, T14, T15):

| Airport | Cases whose P changes (runs) | Cases whose C changes | Contrast | Figures | Changed | Lower / higher | Interval excludes zero | Largest difference | Changed at two decimals |
|---|---|---|---|---|---|---|---|---|---|
| LEMG | 3,118 of 53,997 (186, all December) | 0 | P vs C | 178 | 162 | 150 / 12 | 45 | -0.00051 | 1 |
| LEMG | 3,118 of 53,997 (186, all December) | 0 | system vs P | 576 | 528 | 48 / 480 | 156 | +0.00037 | 1 |
| LEMD | 3,162 of 53,997 (186, all December) | 0 | P vs C | 174 | 158 | 156 / 2 | 71 | -0.00021 | 0 |
| LEMD | 3,162 of 53,997 (186, all December) | 0 | system vs P | 512 | 464 | 0 / 464 | 218 | +0.00028 | 4 |
<!-- END erratum -->

**What does not change.** The walk-forward climatology already used only labels from before the issue
year; rebuilt with the same rule it is identical in every case (table above), so the headline results,
which are against climatology, stand. Sections 1-6 keep the published persistence; their persistence
figures are to be read with this erratum.

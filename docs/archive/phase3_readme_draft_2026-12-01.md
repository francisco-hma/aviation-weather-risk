# Phase 3 README draft: fog and approximate LVP (to be merged into README.md after G4)

> **Draft for README.md.** Test numbers from the single `--final` run of 2026-12-01 (gate G4;
> `results/phase3/summary.json`, `readme_tables.md`), after the freeze of the same day. Aggregate
> counts of the test seasons were seen before the design was written (`docs/phase3_protocol.md`,
> section 6b).

## Row for the status table

| 3 | Low visibility, fog and approximate LVP, LEMD/LEMG | done (G4 2026-12-01): success at LEMD; no skill at LEMG | LEMD LVP Oct-Mar, next night: BSS of L1 +0.169 [+0.081, +0.240] vs climatology, +0.164 [+0.089, +0.227] vs persistence (53 LVP nights) | [`docs/fog.md`](docs/fog.md) |

## Key-results block

> **Hazard 3 · approximate LVP at Madrid-Barajas for the next night** (primary result,
> declared in advance: Brier score of the joint logistic L1 against walk-forward climatology
> and conditional persistence, nights of October-March of the test seasons 2022-23 ... autumn
> 2026, issued 07:40 UTC the day before, 95 % block-bootstrap intervals, 7-day blocks)
>
> - **Verdict: success** by the declared rule (possible verdicts: not reportable (n/r) /
>   success / partial / not better than the references). 790 nights, 53 with approximate LVP:
>   BSS **+0.169 [+0.081, +0.240]** vs climatology and **+0.164 [+0.089, +0.227]** vs persistence;
>   L1 is better than both in each of the 5 test seasons. Climatology and persistence are tied.
> - Observations alone add nothing at 07:40 (P+ +0.001 vs climatology); at the 18:00 issue the
>   ensemble still adds to the afternoon observations (L1+obs - P+ in Brier -0.0082 [-0.0134,
>   -0.0032]).
> - IFS carries more than GEFS (L1 on GEFS alone +0.074 [+0.026, +0.113]); boosting, network and
>   pools are not distinguishable from the logistic. The delivered system (boosting on all
>   predictors and the 07:00 observations, chosen on validation among 49) gives +0.200
>   [+0.081, +0.299].
> - **Málaga (LEMG, all year, 20 LVP nights): no skill.** No level beats the references with an
>   interval above 0 (L1 +0.003 [-0.006, +0.008]); for visibility < 800 m L1 is worse than
>   climatology (-0.099 [-0.206, -0.041]).

## What phase 3 forecasts (text for the README)

Low visibility and low ceiling trigger the Low Visibility Procedures (LVP) at Madrid-Barajas:
fewer movements, CAT II/III approaches, extra fuel and alternates decided the evening before.
Phase 3 gives the probability that the **next night (00-12 UTC)** has approximate LVP (the AIP
criterion applied to the METAR: RVR <= 700 m, visibility < 800 m without RVR, or ceiling < 300
ft), issued at 07:40 UTC from the 00 UTC IFS ENS and GEFS runs. None of the archived global
ensembles forecasts visibility or low cloud, so a small statistical layer turns near-surface
humidity, wind, stability, cloud and the GEFS ceiling into a probability; because Barajas has
only a few fog nights per winter, it learns from six fog-prone Spanish airports as well
(Lleida, Valladolid, Jerez, Zaragoza, Sevilla, Granada) and keeps a three-parameter local layer
for the Barajas criterion. It is verified against walk-forward climatology and persistence on
identical nights, with the Barajas and Málaga labels of the test seasons closed during
development.

**Run it:** `~/.venvs/awr/bin/python scripts/phase3_fog.py` (development);
`--final` was run once at G4 and refuses a second run. Details: [`docs/fog.md`](docs/fog.md), design:
[`docs/phase3_protocol.md`](docs/phase3_protocol.md).

## Development numbers (not the result; for the reviewer)

Development only (before G4; `docs/fog.md`, section 7):

- Six training airports, walk-forward 2022-26, visibility < 800 m, October-March, next night,
  issued 07:40 UTC: L1 BSS +0.276 [+0.240, +0.307] vs climatology and +0.259 [+0.223, +0.291]
  vs persistence (4720 cases, 591 events; 7-day block bootstrap, 117 blocks).
- LEMD approximate LVP, the two open winters (23 LVP nights, 51 weekly blocks, cross-season, a
  first look only): L1 +0.081 [+0.024, +0.160] vs C, +0.078 [+0.016, +0.149] vs P.
- 52 systems tried in development; the validation rule delivers X-I4-hgb (boosting on all
  ensemble predictors and the 07:00 observations; devA +0.333 [+0.294, +0.366] vs C, nominal
  interval).

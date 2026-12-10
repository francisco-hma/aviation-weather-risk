# Results: surface improvements at the new Spanish airports (closed 2025+ test)

Wind and fog at the Spanish airports added after phase 1, scored once on the closed test of 2025-01-01 to 2026-11-30.
Design, frozen before the opening: [`airports_protocol.md`](airports_protocol.md) (v2). Everything below is read from
`results/phase7/` by `scripts/render_readme.py`; no figure is written by hand. This is a research result, not an
aeronautical meteorological service.

The test was opened once and is not opened again. A protocol failure found afterwards needs its own amendment.

## Limitations

These come first, with the same care as the results.

<!-- BEGIN airports-limits -->
1. **Fog: only 2 of 9 airports are reportable** (LEPA and GCXO). Every other fog cell is below the minimum sample (20 nights with and 20 without the event, 30 blocks, 10 weeks with and 10 without) and is shown as «n/r», without a p-value. The fog headlines are therefore means over two airports, and the fog verdicts say little about the other 7.
2. **In wind, the mean BSS of A0 against C is dragged down by GCLP (-1.70) and GCXO (-2.69).** The phase-1 procedure does not transfer to the Canary Islands with the trade wind. Without them the descriptive arithmetic mean of the other 6 reportable airports is +0.18 (published per-airport BSS, no interval, not a test). The frozen rule therefore serves A0 at these two airports (see «What is served»).
3. **GCLP, fog: the extreme BSS values (A0 -1052.46, B -1.97) come from an almost empty event class** (0 nights with the event of 698 cases), and the cell is «n/r». They are shown in the table with an asterisk and are not to be read; the same holds for every starred value.
4. **The airport list is not the 2025 top 12 of Aena.** Lanzarote (GCRR, 11th) is not in it and Bilbao (LEBB, 13th) is; the frozen list is kept and published as «12 of the first 14» (amendment E-2, [`sources_phase7_airports.md`](sources_phase7_airports.md)). LEMD and LEMG are prospective only and are not part of this test.
5. **The 2026 AIP is applied backwards.** The effective event of LEBL, LEPA and LEIB comes from the AIP rules in force in November 2026, applied to the whole period including the cases before they were published; editions are not reconstructed.
6. **METAR latency is assumed, not measured.** The METAR used as input of the arms are read with an assumed 10-minute latency after the observation time (plan section 2.3); the archive gives observation times, not arrival times. The assumed availability is stored per case and checked against the case availability.
7. **Dependence on the IFS gust.** As in phases 1 and 2, the wind results inherit the dependence on the IFS ensemble gust being available ([`phase2_results.md`](phase2_results.md)).
8. **An opening attempt was annulled before the seal, with no label read.** Reserved 2026-12-02T02:28:29+00:00, annulled 2026-12-02T02:29:51+00:00 (`ValueError: No objects to concatenate`: the reader did not look for the months of the LEZL fog ensemble that phase 3 had left in place). No prediction was sealed. The freeze was renewed with this reason and the test was then opened once (2026-12-02T02:49:47+00:00, status `completed`). Record: `results/phase7/test_reservations_annulled.json`.
9. **E-1, quarantined GEFS copies.** The 114 Kaggle copies of GEFS 2026-06 to 2026-11 differ byte by byte from the custodied Mac copies, but they agree in values: 114 of 114 files equal, 0 unmatched, the maximum absolute difference of the used variables is 0.0. The Kaggle sensitivity was not required. Table: `results/phase7/test/e1_quarantine_gefs.csv`.
10. **LEZL in fog is descriptive.** It is a fog training airport of phase 3 (labels seen in training); it is outside every family, mean and table of this test, and no figure for it is published here.
11. **Validation figures are not quoted.** The 2023-2024 validation (model selection, minimum detectable effect) was used to choose and to plan; it is not a result and none of its figures appears in this document.
12. **Case coverage per arm** is not published in the result files used here. What is published: every contrast of an airport is paired on the same cases (the three seals of an airport carry the same case count).
<!-- END airports-limits -->

## The four headlines, as declared

<!-- BEGIN airports-headlines -->
| Hazard | Headline | Estimate | 95 % interval (nominal, uncorrected) | Holm p | Reading | Reportable airports |
|---|---|---|---|---|---|---|
| Wind | Transfer: mean BSS of A0 against climatology C | -0.41 | [-1.11, -0.12] | 0.0030 | «peor» | 8 of 10 |
| Wind | Improvement: mean BSS(B) - BSS(A0) | +0.63 | [+0.35, +1.30] | 0.0004 | «demostrado» | 8 of 10 |
| Fog | Transfer: mean BSS of A0 against climatology C | -0.001 | [-0.066, +0.053] | 0.9310 | «no demostrado» | 2 of 9 |
| Fog | Improvement: mean BSS(B) - BSS(A0) | +0.114 | [+0.063, +0.182] | 0.0004 | «demostrado» | 2 of 9 |

Readings are the labels declared in advance: «demostrado» (Holm-corrected p of 0.05 or less, estimate on the good side), «peor» (the same, on the bad side), «no demostrado» (anything else) and «n/r» (cell below the minimum sample, p = 1). BSS is the Brier skill score against climatology; A0 is the phase-1 procedure and B the new global model. The interval is a 7-day block bootstrap and does not decide the reading.

- **Wind, 8 of 10 airports reportable** (122,749 paired cases). Transfer (A0 − C): -0.41 [-1.11, -0.12], Holm p 0.0030, «peor». Improvement (B − A0): +0.63 [+0.35, +1.30], Holm p 0.0004, «demostrado». The airports in the mean: LEPA,LEAL,GCLP,GCTS,GCXO,LEVC,LEZL,LEBB.
- **Fog, 2 of 9 airports reportable** (1,395 paired cases). Transfer (A0 − C): -0.001 [-0.066, +0.053], Holm p 0.9310, «no demostrado». Improvement (B − A0): +0.114 [+0.063, +0.182], Holm p 0.0004, «demostrado». The airports in the mean: LEPA,GCXO.

Bootstrap: 10,000 resamples, seed 20261201, blocks of 7 days anchored at 2025-01-01; the 14-day block sensitivity gives the same reading in the four headlines. A0 in wind is the phase-1 pooled IFS + GEFS ensemble with the «procedimiento congelado con adaptación causal de 90 días»; its sensitivity without the correction is in the secondary table below. B is the global model chosen on validation (wind V5; fog N7), applied at every airport.
<!-- END airports-headlines -->

## Per airport

<!-- BEGIN airports-tables -->
**Wind** (10 airports, 8 reportable; headline event: the effective event of each airport; `aip_*` is the airport's own AIP rule, `comun_20_10` the common indicator of 20 kt crosswind or 10 kt tailwind):

| Airport | Effective event | Cases | Hours with / without event | Reportable | A0 − C | B − C | B − A0 | BSS A0 | BSS B | Served | Why B is not served |
|---|---|---|---|---|---|---|---|---|---|---|---|
| LEBL | `aip_lebl_dia` | 10,601 | 833 / 2,938 | no | «n/r» | «n/r» | «n/r» | +0.091 * | +0.315 * | A0 (B candidate) | B − C: n/r; B − A0: n/r |
| LEPA | `aip_lepa_cola` | 15,349 | 589 / 4,999 | yes | «demostrado» | «demostrado» | «demostrado» | +0.383 | +0.492 | B | - |
| LEAL | `comun_20_10` | 15,346 | 50 / 5,537 | yes | «no demostrado» | «demostrado» | «no demostrado» | +0.091 | +0.133 | A0 (B candidate) | B − A0: no demostrado |
| GCLP | `comun_20_10` | 15,349 | 40 / 5,548 | yes | «peor» | «no demostrado» | «demostrado» | -1.699 | +0.145 | A0 (B candidate) | B − C: no demostrado |
| GCTS | `comun_20_10` | 15,344 | 51 / 5,535 | yes | «no demostrado» | «no demostrado» | «no demostrado» | -0.009 | +0.002 | A0 (B candidate) | B − C: no demostrado; B − A0: no demostrado |
| GCXO | `comun_20_10` | 15,336 | 60 / 5,523 | yes | «peor» | «no demostrado» | «demostrado» | -2.693 | +0.093 | A0 (B candidate) | B − C: no demostrado |
| LEVC | `comun_20_10` | 15,349 | 91 / 5,497 | yes | «no demostrado» | «no demostrado» | «no demostrado» | +0.058 | +0.129 | A0 (B candidate) | B − C: no demostrado; B − A0: no demostrado |
| LEZL | `comun_20_10` | 15,346 | 114 / 5,473 | yes | «demostrado» | «demostrado» | «demostrado» | +0.269 | +0.383 | B | - |
| LEBB | `comun_20_10` | 15,330 | 348 / 5,232 | yes | «demostrado» | «demostrado» | «demostrado» | +0.300 | +0.395 | B | - |
| LEIB | `aip_leib_cola` | 15,349 | 1,854 / 3,734 | no | «n/r» | «n/r» | «n/r» | +0.375 * | +0.588 * | A0 (B candidate) | B − C: n/r; B − A0: n/r |

**Fog** (9 airports, 2 reportable; headline event V800 on night N1; LEZL is descriptive and is not here):

| Airport | Event | Cases | Nights with / without event | Reportable | A0 − C | B − C | B − A0 | BSS A0 | BSS B | Served | Why B is not served |
|---|---|---|---|---|---|---|---|---|---|---|---|
| LEBL | `V800` | 698 | 8 / 690 | no | «n/r» | «n/r» | «n/r» | -0.240 * | -0.001 * | A0 (B candidate) | B − C: n/r; B − A0: n/r |
| LEPA | `V800` | 698 | 20 / 678 | yes | «no demostrado» | «demostrado» | «no demostrado» | +0.067 | +0.087 | A0 (B candidate) | B − A0: no demostrado |
| LEAL | `V800` | 698 | 1 / 697 | no | «n/r» | «n/r» | «n/r» | -0.913 * | +0.119 * | A0 (B candidate) | B − C: n/r; B − A0: n/r |
| GCLP | `V800` | 698 | 0 / 698 | no | «n/r» | «n/r» | «n/r» | -1052.464 * | -1.975 * | A0 (B candidate) | B − C: n/r; B − A0: n/r |
| GCTS | `V800` | 698 | 1 / 697 | no | «n/r» | «n/r» | «n/r» | -0.039 * | -0.006 * | A0 (B candidate) | B − C: n/r; B − A0: n/r |
| GCXO | `V800` | 697 | 86 / 611 | yes | «no demostrado» | «demostrado» | «demostrado» | -0.069 | +0.139 | B | - |
| LEVC | `V800` | 698 | 3 / 695 | no | «n/r» | «n/r» | «n/r» | -1.053 * | +0.000 * | A0 (B candidate) | B − C: n/r; B − A0: n/r |
| LEBB | `V800` | 694 | 18 / 676 | no | «n/r» | «n/r» | «n/r» | -0.781 * | +0.041 * | A0 (B candidate) | B − C: n/r; B − A0: n/r |
| LEIB | `V800` | 698 | 6 / 692 | no | «n/r» | «n/r» | «n/r» | +0.005 * | +0.010 * | A0 (B candidate) | B − C: n/r; B − A0: n/r; skill gap 0.0053 < margin 0.01 |

\* Cell «n/r» (below the minimum sample): the BSS is shown because it is in `served.csv` and is not to be read. A0 − C, B − C and B − A0 are the Brier-score seals of each airport (Holm over 30 wind and 27 fog contrasts, 7-day blocks); a negative difference favours the first model. «Cases» are paired cases of the headline event; the same cases are used by the three seals. The full contrasts, with estimates and intervals, are in `results/phase7/test/contrasts.csv`.
<!-- END airports-tables -->

## What is served

<!-- BEGIN airports-served -->
The frozen rule (plan section 8.5, protocol section 4) serves B at an airport only if B − C and B − A0 are «demostrado» and BSS(B) − BSS(A0) is at least 0.01 as a point estimate; otherwise it serves A0 and shows B as a candidate. Result: wind, B at LEPA, LEZL, LEBB and A0 at LEBL, LEAL, GCLP, GCTS, GCXO, LEVC, LEIB (3 B, 7 A0); fog, B at GCXO and A0 at LEBL, LEPA, LEAL, GCLP, GCTS, LEVC, LEBB, LEIB (1 B, 8 A0). In fog the comparison with X-I4-hgb does not decide (plan section 8.5).

> **The frozen rule serves A0 at GCLP and GCXO (wind), where A0 is demonstrably worse than climatology.**
> - GCLP: A0 − C +0.0127 [+0.0063, +0.0186] in Brier score, Holm p 0.0085, «peor»; BSS of A0 -1.70; B − A0 «demostrado», but B − C «no demostrado», so the rule does not serve B.
> - GCXO: A0 − C +0.0299 [+0.0176, +0.0443] in Brier score, Holm p 0.0030, «peor»; BSS of A0 -2.69; B − A0 «demostrado», but B − C «no demostrado», so the rule does not serve B.
>
> This is a consequence of the rule, which is not changed after the opening; the frozen served model stays in `served.csv` and the 2027 prospective window decides whether B becomes the served model.

**What the panel shows is a separate, presentation-only choice.** Amendment E-3 (**post-hoc**, 2 Dec 2026, after seeing these results, so not a pre-declared choice) first showed climatology by default at these two airports, labelled "the previous model has no skill here". The same day it was superseded by a decision of Francisco: the panel opens on the latest model B of each risk. On 10 Dec 2026 a further decision of Francisco replaced it: the panel opens on the model the sealed rule serves (wind: GCLP, GCTS, GCXO, LEAL, LEBL, LEIB, LEVC: A0, LEBB, LEPA, LEZL: B; fog: GCLP, GCTS, LEAL, LEBB, LEBL, LEIB, LEPA, LEVC: A0, GCXO: B, except LEMG, kept on B under E-6, and LEMD, left as it was), with the other model (V5 in wind, N7 in fog) one click away and labelled as a post hoc alternative that the rule does not serve. The comparison with the previous model A0 and with climatology C is also in the «Model performance» screen. B keeps the seal its own test earned: at GCLP and GCXO in wind, B − C is «no demostrado», so the label reads "improvement not demonstrated at this airport". See [`panel.md`](panel.md).

**LEMD and LEMG are not part of this test** (prospective only). For wind the panel keeps the model already delivered by phase 2 (E-6 changes nothing there). For fog it shows B at both: at LEMD with V800 on night N1, like the other airports (the phase-3 LVP event stays as history), and at LEMG because the rule fixed before computing E-6 was met: paired Brier difference B − current -0.00065 [-0.00131, -0.00015], BSS of B against C +0.004, with 6 nights with the event in 699: out of sample for the model, not blind, weak evidence. Table: `results/phase7/descriptive_lemd_lemg/resultados.csv`.
<!-- END airports-served -->

## Secondary contrasts and sensitivities

<!-- BEGIN airports-secondary -->
Secondary contrasts S2 to S8 (closed list, Benjamini-Hochberg at q = 0.05 over 72 contrasts; the estimate is a difference of BSS for the means and of Brier score for the rest, as in the plan; 95 % intervals nominal). The sensitivity of A0 in wind without the correction (S4) reads «peor» against climatology (-0.83 [-1.91, -0.40]).

| Contrast | Estimate | BH p | Reading | Cases | Note |
|---|---|---|---|---|---|
| `S2.fog.A1-A0` | +0.050 [+0.013, +0.109] | 0.0160 | «demostrado» | 1,395 |  |
| `S2.fog.B-A1` | +0.064 [+0.031, +0.099] | 0.0003 | «demostrado» | 1,395 |  |
| `S3.wind.STAR-A0` | +0.61 [+0.31, +1.29] | 0.0003 | «demostrado» | 122,749 |  |
| `S3.fog.STAR-A0` | +0.050 [+0.013, +0.109] | 0.0160 | «demostrado» | 1,395 |  |
| `S4.wind.A0nocorr-C` | -0.83 [-1.91, -0.40] | 0.0003 | «peor» | 122,749 |  |
| `S4.wind.B-A0nocorr` | +1.05 [+0.64, +2.11] | 0.0003 | «demostrado» | 122,749 |  |
| `S5.wind.common_20_10.A0-C` | -0.32 [-0.88, -0.09] | 0.0058 | «peor» | 153,445 |  |
| `S5.wind.common_15_10.A0-C` | -0.80 [-1.38, -0.48] | 0.0003 | «peor» | 138,098 |  |
| `S6.wind.lead09_24.A0-C` | -0.38 [-1.07, -0.10] | 0.0067 | «peor» | 33,535 |  |
| `S6.wind.lead09_24.B-A0` | +0.62 [+0.36, +1.27] | 0.0003 | «demostrado» | 33,535 |  |
| `S6.wind.lead24_48.A0-C` | -0.45 [-1.32, -0.13] | 0.0022 | «peor» | 44,639 |  |
| `S6.wind.lead24_48.B-A0` | +0.67 [+0.36, +1.51] | 0.0003 | «demostrado» | 44,639 |  |
| `S6.wind.lead48_72.A0-C` | -0.40 [-1.09, -0.11] | 0.0055 | «peor» | 44,575 |  |
| `S6.wind.lead48_72.B-A0` | +0.61 [+0.32, +1.28] | 0.0003 | «demostrado» | 44,575 |  |
| `S7.wind.before_2026-05-12.A0-C` | -0.26 [-0.88, -0.01] | 0.0766 | «no demostrado» | 87,250 |  |
| `S7.wind.before_2026-05-12.B-A0` | +0.48 [+0.25, +1.08] | 0.0003 | «demostrado» | 87,250 |  |
| `S7.wind.from_2026-05-12.A0-C` | +0.158 [+0.053, +0.254] | 0.0003 | «demostrado» | 8,871 |  |
| `S7.wind.from_2026-05-12.B-A0` | +0.067 [+0.014, +0.108] | 0.0181 | «demostrado» | 8,871 | sensible a la longitud de bloque |
| `S7.fog.before_2026-05-12.A0-C` | -0.076 [-0.131, -0.021] | 0.0142 | «peor» | 496 |  |
| `S7.fog.before_2026-05-12.B-A0` | +0.196 [+0.118, +0.266] | 0.0003 | «demostrado» | 496 |  |
| `S7.fog.from_2026-05-12.A0-C` | -0.055 [-0.152, +0.064] | 0.6046 | «no demostrado» | 201 |  |
| `S7.fog.from_2026-05-12.B-A0` | +0.234 [+0.077, +0.373] | 0.0136 | «demostrado» | 201 |  |
| `S8.fog.V1500_oct_mar.A0-C` | -0.044 [-0.076, -0.007] | 0.0376 | «peor» | 332 | sensible a la longitud de bloque |
| `S8.fog.V800_oct_mar.A0-C` | -0.022 [-0.055, +0.020] | 0.4757 | «no demostrado» | 332 |  |
| `S8.fog.V800_oct_mar.B-A0` | +0.140 [+0.089, +0.182] | 0.0003 | «demostrado» | 332 |  |
| `S8.wind.LEBL.night.A0-C` | +0.0016 [-0.0091, +0.0127] | 1.0000 | «no demostrado» | 4,746 |  |
| `S8.wind.LEIB.nogust.A0-C` | - | 1.0000 | «n/r» | 0 |  |

7 secondary contrasts are «no aplica» (declared before the opening: B and the star are fitted on the effective event only; no arm is predicted on fog night N2; no X-I4-hgb artefact), with p = 1. S1 (A0 − P and B − P per airport, 38 contrasts): «demostrado» 10, «peor» 3, «no demostrado» 7, «n/r» 18. The two readings marked «sensible a la longitud de bloque» change with the 14-day block; the seal follows the 7-day block.
<!-- END airports-secondary -->

## Provenance

<!-- BEGIN airports-provenance -->
- Freeze: `2aee8be0284e9f90...`; predictions `6a62b2672e326c92...`; labels `a22e7fec0766b96a...`. Opened once, 2026-12-02T02:49:47+00:00, completed 2026-12-02T02:53:06+00:00.
- Cases of the sealed predictions: wind 475,684, fog 12,554.
- Inputs of this document: `results/phase7/test/` (`summary.json`, `contrasts.csv`, `served.csv`, `cells.csv`, `e1_quarantine_gefs.csv`), `results/phase7/test_opened.json`, `results/phase7/test_reservations_annulled.json` and, for the effective event, `results/phase7/g0/event_assignment.csv`.
<!-- END airports-provenance -->

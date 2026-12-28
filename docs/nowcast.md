# Nowcasting 0 to 6 hours (phase 8)

Research project; not an operational aeronautical service. It does not replace the TAF, the METAR or the tower.

## 1. What it is and what it is for

Phases 1 to 7 forecast runway crosswind and low visibility (fog) one to three days ahead, from ensemble forecasts.
Phase 8 asks a different, shorter question: **given the last METAR reports and the latest satellite cloud products,
how likely is the hazard in each of the next six hours?**

- **Airports:** the 12 Spanish airports of phase 7 (LEMD, LEMG, LEBL, LEPA, LEAL, GCLP, GCTS, GCXO, LEVC, LEZL, LEBB,
  LEIB). In fog LEZL is descriptive only, so fog is scored at 11.
- **Hazards:** the crosswind event of each airport (the effective event of phase 7) and visibility below 800 m (V800).
  Visibility below 1 500 m is a secondary event.
- **Output:** a probability for every hour from +1 h to +6 h, issued every 30 minutes.
- **Question the evaluation answers:** does the model beat the simplest things one could use instead, namely
  conditioned persistence, climatology and the daily model of phase 7 re-expressed per hour, over a period it was
  never fitted on?

Nowcasting is where the near past of the observation carries most of the information. A model must therefore beat
persistence conditioned on the last reports, not only climatology, before it can claim anything. That is the headline
comparison here.

## 2. Data

| Input | What is used | Limits |
|---|---|---|
| METAR | Archive of the Iowa Environmental Mesonet (IEM) for 2012 onwards; the NOAA Aviation Weather Center (AWC) in real time. Every report is decoded from its raw text by a single reader. Corrected reports (COR) are never predictors. | Reports arrive with a delay; a report counts only if it was available at the cut time of the emission. |
| Satellite | EUMETSAT Meteosat Second Generation (MSG) Level 2 products: cloud mask (CLM) and cloud-top height (CTH), cropped around each airport, from 2020-10-15. Source for display images: EUMETView. | **Only the cloud mask and the cloud-top height.** The infrared brightness difference that reveals night fog is not used (it could not be obtained at the needed scale), so the satellite cannot see low fog under clear sky at night. When a scan is missing, the model runs without satellite. |
| Daily forecast | The phase 7 daily model (probability by hour of the 00 UTC run) as an input of the nowcast and as one of its rivals. | It exists from 2020 onwards and has a gap in 2024, April to October, for wind. |
| TAF | The official TAF of the AWC, decoded into a probability. | **A rival only**: it fits, selects and serves nothing and is never shown on the panel. See `docs/taf_nowcast_protocol.md`. |

Time split of the closed experiment: training 2012-2022, internal validation 2023, model selection on 2024, **closed
test 2025-01-01 to 2026-11-30**, then a prospective window. The satellite exists only from 2020, so earlier years are
fitted with the satellite features masked as absent (in about 15 % of the rows, in blocks of 7 days, so the model has
seen absences in training).

Licences and attribution: [`DATA_LICENSES.md`](DATA_LICENSES.md).

## 3. Method

### 3.1 References

- **C**, climatology: frequency of the event by airport, day of year and hour, smoothed.
- **P**, conditioned persistence: frequency of the event at each lead given whether the event was present in either of
  the last two usable reports, with a hierarchical back-off to coarser groups when a cell has fewer than 30 pairs.
- **D_B**, the daily model of phase 7 re-expressed per hour, interpolated to the valid hour and mapped to the 1 h event
  by a small fitted calibration. It does not exist at LEMD and LEMG, so contrasts against it leave those two airports
  out. An absent D is never filled with another series.

### 3.2 The ladder of models

| Rung | Model |
|---|---|
| (a) | P itself |
| (b) | Logistic regression with L2 penalty, one per lead |
| (c) | Gradient boosting (`HistGradientBoostingClassifier` of scikit-learn), one per lead |
| (d) | A GRU network per hazard with six outputs, reading the last 12 half hours of features; three seeds averaged |
| (e) | The plain mean of (b), (c) and (d) |

Hyper-parameters of (b) to (d) were chosen on 2023 by log-loss.

### 3.3 Choosing the model (N*): the one-standard-error rule

On 2024 the Brier score of every rung was computed per hazard over the 12 airports and the 6 leads together. **The
simplest rung whose loss is within one standard error (paired 7-day block bootstrap) of the best was chosen.** The
result of that choice is published as "validation, not evidence": it is a modelling decision, not a result.

| Hazard | Chosen model N* | Why |
|---|---|---|
| Wind | **(c) boosting** | Best loss on 2024; no simpler rung within one standard error. |
| Fog | **(e) mean of logistic, boosting and GRU** | Best loss on 2024; no simpler rung within one standard error. |

The selection table is in `results/phase8/selection/`. The rest of the choices (features, thresholds, contrasts, sample
rules) were written before any fit in [`nowcast_protocol.md`](nowcast_protocol.md) and its amendments, which are
sealed and not edited.

## 4. The closed test: frozen choices, one opening

The final models were refitted on 2012-2024 and **frozen** (the hashes of the models, the code, the inputs, the
protocol and its amendments are in `results/phase8/frozen_choices.json`). The closed test, 2025-01-01 to
2026-11-30, was then **opened once**, on 2026-12-09, by `scripts/phase8_open_test.py --final`. Its outputs are in
`results/phase8/test/` and are the only source of the figures below.

### 4.1 The six principal comparisons

Statistic: Brier score of the model N* minus that of the reference, so **negative favours the model**. The interval is
a 95 % interval from a 7-day block bootstrap (10 000 resamples) and is nominal, not corrected for the six
comparisons; the p value is adjusted for the six with Holm's method. A reading of "demonstrated" means the adjusted p
is below 5 %; it says nothing about the size of the gain.

| Id | Hazard | Reference | Cases | Brier N* | Brier reference | Difference | 95 % interval | Adjusted p (Holm) | Reading |
|---|---|---|---|---|---|---|---|---|---|
| H1 | Wind | P, persistence | 2 277 207 | 0.025016 | 0.035254 | -0.010238 | [-0.011082, -0.009436] | 0.0006 | demonstrated |
| H2 | Fog (V800) | P, persistence | 2 209 550 | 0.002693 | 0.002867 | -0.000174 | [-0.000260, -0.000102] | 0.0006 | demonstrated |
| H3 | Wind | D_B, daily model | 1 917 586 | 0.019564 | 0.021356 | -0.001792 | [-0.002289, -0.001333] | 0.0006 | demonstrated |
| H4 | Fog (V800) | D_B, daily model | 826 847 | 0.004200 | 0.004909 | -0.000709 | [-0.001228, -0.000327] | 0.0006 | demonstrated |
| H5 | Wind | C, climatology | 2 277 207 | 0.025016 | 0.049422 | -0.024406 | [-0.027075, -0.021856] | 0.0006 | demonstrated |
| H6 | Fog (V800) | C, climatology | 2 209 550 | 0.002693 | 0.003204 | -0.000511 | [-0.000783, -0.000295] | 0.0006 | demonstrated |

- 0.0006 is the smallest adjusted p the bootstrap can return with 10 000 resamples (six times 1 / 10 001). All six
  comparisons reached that floor, so the exact p value is not resolved; it is not claimed to be below it.
- The H3 and H4 populations are smaller because the daily model does not exist at LEMD and LEMG, and the fog contrast
  uses only the hours from 00 to 12 UTC. The reference Brier of those rows
  is computed on those same cases.
- A 14-day block bootstrap, run as a sensitivity check, gives the same readings.

### 4.2 Overall reading per hazard

Brier skill score (BSS) of N* against persistence, pooled over the test:

| Hazard | BSS against persistence | Against persistence | Against the daily model |
|---|---|---|---|
| Wind | **0.290** | demonstrated | demonstrated |
| Fog (V800) | **0.061** | demonstrated | demonstrated |

Wind is a clear gain over persistence. Fog is a statistically detectable but **small** gain: in absolute terms the
Brier difference is a few parts in ten thousand. Fog is also rare and concentrated: in the test only 2 of the 11
airports have enough events to be reported on their own, and one airport (GCXO) holds 56.5 % of the fog events.
For wind, 9 of 12 airports are reportable.

The nowcast with and without the satellite cloud products (a secondary contrast) shows **no demonstrated
contribution of the satellite** in either hazard (wind difference -0.0000002, fog -0.000005, both with intervals
containing zero). The result is stated as the contribution of the L2 cloud products only, not of "the satellite", and
only as measured on the archive used for the test: the comparison of 48 archive and live slots that would show whether
the live products behave the same was not made (section 5.1, deviation 7).

## 5. What this does not prove

1. **The labels are not blind.** The METAR labels of 2025 to November 2026 had been seen aggregated at daily scale in
   phase 7. No nowcast model was fitted or chosen with them, but the test is an **out-of-sample, pre-registered
   test, not a prospective confirmation**. The prospective confirmation is the window of section 6 (sealed before the
   observation exists, but not blind to the author: the scoreboard was visible, see deviation E-4 in `panel.md`, section 7).
2. **Gain over a baseline is not operational value.** The Brier differences for fog are tiny; a better Brier score
   does not mean forecasters or airlines would act differently.
3. **Four of the six comparisons were underpowered in validation (H2, H3, H4, H6).** Validation power computations
   did not reach 80 % for those. They came out "demonstrated" at the test, so the effect was larger than
   expected from the validation, but this was not guaranteed in advance and the intervals are wide for fog.
4. **Daily model rival.** The daily model of phase 7 is not an hourly product: re-expressing it per hour needs a
   declared mapping, and a different mapping could shift H3 and H4. The rival was fixed before the opening.
5. **Fog depends on very few airports.** GCXO dominates the events; results are not representative of every Spanish
   airport. LEZL is descriptive only.
6. **No infrared night-fog channel**, so low fog forming under clear night skies is the case the satellite inputs
   cannot help with.
7. **The IFS gap of 2024.** The daily input has no finite probability for wind from April to October 2024.

### 5.1 Deviations from the written plan

The record of the opening (`results/phase8/g3.json`, field `deviations`) declares the following, which are reproduced
here without softening:

1. The 24-hour operational rehearsal of amendment A1.3 (consecutive valid hours, AWC-IEM parity of that stretch,
   index of the late stamps) was **dropped by the author on 2026-12-09**; the satellite rule of the G0 annex was read
   on **24 emissions**, not 48 (`docs/nowcast_protocol_annex_g0.md`, section 11). The historical opening rehearsal
   on 2024 (`results/phase8/rehearsal.json`) and the live reproduction on 3 days of 2024
   (`results/phase8/reproduction.json`) passed.
2. `reproduction.json` declares the daily series of wind (D_A0, D_B) **absent** on the 3 reproduction dates: the daily
   input has no finite probability there (the IFS gap of 2024, April to October). So the reproduction does not check
   the wind rival series.
3. The rehearsal reads the phase 1 A0 forecast probabilities of LEMD and LEMG up to 2026 before filtering to
   validation (forecasts, not labels or observations).
4. The single-opening reservation lives under the checkout results folder; the opening runs only from the checkout
   dedicated to phase 8.
5. The freeze was written more than once on 2026-12-09 before the gate G3 (the annex says written once); each rewrite
   followed a blocking finding of the double review or a rule of the reproduction check, and the previous file was
   deleted by hand before any G3 record existed. The last one is the pinned hash
   (`4023af9b588adbb30227115553a5b93064e79ef64a1e9501431dcaceccfc8020`, see `docs/CHANGELOG-ops.md`).
6. The G0 annex says G3 reads the full check of the clean 48-slot stretch (which ends 2026-12-10 08:50 UTC): **it was
   not read**. The satellite branch (data and models) rests on the 24 emissions read in partial mode (95th percentile
   of the emission time 44.49 s against a 90 s limit).
7. The dated annex comparing 48 archive and live slots (protocol 4.8, required by amendment A1.1 before G3) **was not
   found in the repository and was not written**. It decides only the label of the satellite-contribution contrast
   (S2).
8. An independent review noted that the operational rehearsal of A1.3 is not tied to the G3 record. Adjudication:
   it was dropped by the author (deviation 1); the opening of 2025 is historical and no number depends on it.

## 6. The prospective window

The prospective confirmation is a window that starts after the closed test. Its issues are sealed before the observation
exists; it is not blind to the author, who could see the live scoreboard (deviation E-4, `panel.md` section 7):

- **What is emitted:** every 30 minutes, at the 12 airports, the nowcast probability of wind and fog for each lead
  from +1 h to +6 h, together with the persistence, climatology, daily-model and TAF probabilities of the same case.
  Every emission is sealed in an immutable manifest that chains the SHA-256 of the previous one, together with
  the artefact, code and input hashes. A slot that is missed is recorded as missed and is never redone.
- **Night coverage (decision P5 = B):** the machine that runs the emission also covers the nights, and fog is **not**
  declared descriptive. This was decided by the author on 2026-12-09.
- **Sealing:** each manifest is stamped by two RFC 3161 time-stamping authorities (**DigiCert** and **Sectigo**) and
  committed with a daily index to a **separate receipts repository** (`awr-receipts-nowcast`). A lead counts as confirmatory only if the stamp
  time of the first valid stamp is at or before its issue time, so that the forecast demonstrably predates what it
  forecasts.
- **TAF:** a rival only, never a model input and never shown on the panel; its probability is decoded from the raw
  TAF text under causal rules (`docs/taf_nowcast_protocol.md`).

## 7. Current state

- The closed test **has been opened, once, and is closed**. No second opening is possible with the same record.
- The **prospective window has not been opened yet**. No confirmation is claimed.

## 8. How to reproduce

Inputs (METAR, satellite crops, daily series) are read from `AWR_DATA_DIR`, outside the repository; the raw data are
not redistributed here (see `DATA_LICENSES.md`).

```bash
# checks that every pin, input and lock of the opening is in order; reads no custody and writes nothing
~/.venvs/awr/bin/python scripts/phase8_open_test.py --check

# the live reproduction on 3 days of 2024 against the frozen artefacts
~/.venvs/awr/bin/python scripts/phase8_freeze.py --reproduce

# the panel, with the 0-6 h tab and the closed-test block of the Verification and Summary tabs
~/.venvs/awr/bin/python scripts/phase7_panel.py daily
```

The final opening (`--final`) cannot be run again: it needs an authorisation and refuses once the reservation of
the single opening exists. How the panel shows these results is in [`panel.md`](panel.md).

## 9. Files

| File | Content |
|---|---|
| `docs/nowcast_protocol.md` and amendments, `docs/nowcast_protocol_annex_*.md` | The protocol, sealed before the fits; not edited afterwards. |
| `docs/taf_nowcast_protocol.md` | How the TAF is turned into a probability, as a rival. |
| `results/phase8/selection/` | Selection of N* on validation 2024. |
| `results/phase8/frozen_choices.json` | Hashes of everything that was frozen. |
| `results/phase8/g3.json` | Record of the gate before the opening, with the deviations. |
| `results/phase8/test_opened.json` | Record of the single opening. |
| `results/phase8/test/` | Outputs of the opening: `contrasts.csv`, `summary.json`, `metrics.csv`, `star.csv`, `reliability.csv`, `cells.csv`, `coverage.csv`. |

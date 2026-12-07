# Phase 8 protocol (pre-registration): nowcasting 0-6 h at the 12 airports

**Version:** `phase8-nowcast-protocol-v1 (2026-12-07)`. Written from plan v2 of phase 8
(`awr-notes/fase8-plan-v2.md`, outside the repo, dated 2026-12-02 and approved at G1 on 2026-12-07) and from its dated
amendments of 2026-12-07 (`awr-notes/fase8-enmiendas.md`: G1, E8-1, E8-2, the T4 fact on D_B coverage, and E8-3, whose numbered items settle the gaps of the plan
found before this file was sealed, together with the author's answer on the satellite branch; rulings marked "E8-3"
below). Section
numbers in brackets ("plan 2.5") point to plan v2.

**Status:** pre-registration. Written **before G0 and before any model of phase 8 is fitted**. No model, reference
table or mapping of phase 8 has been fitted on real data. Nothing of phase 8 has read a label of 2025-01-01 or later.
Before sealing, development-only G0 measurements existed (≤ 2024 METAR counts, satellite pilot, daily series, AWC-IEM
parity, causal fog A0). The counting rule of section 3.2 and the satellite branch rows of section 17 were written after
them; no label of 2025 or later and no phase-8 fit was involved (E8-3).

**Sealing.** This file and the approved plan are time-stamped with the two RFC 3161 authorities of section 15.2
(freetsa.org and DigiCert) and pushed to the private receipts repository `awr-receipts-nowcast` **before G0, that is,
before the first fit** (plan 5.5). A file cannot carry its own hash: its SHA-256 is recorded in the receipts repository
and, at the freeze, in `results/phase8/frozen_choices.json`.

**One protocol, written in C0 (E8-3).** This file is the protocol of the phase. T10 does not rewrite it: T10 writes
`frozen_choices.json` and the dated annexes.

**What is not fixed here.** Some values are fixed at G0 by a rule written below, after measurement and before any
feature is built: the latencies `LAT_METAR` and `LAT_SAT` (section 4.3), the satellite branch (section 17) and the grid
of satellite slots that follows from `LAT_SAT` (section 4.4). They are written in a **dated annex** to this protocol;
this file is not edited to hold them. Any other change is a dated amendment made before the gate that consumes it
(section 19).

---

## 1. Question and scope

- **Forecast.** Every 30 min, at the 12 airports (LEMD, LEMG, LEBL, LEPA, LEAL, GCLP, GCTS, GCXO, LEVC, LEZL, LEBB,
  LEIB), for every hour from +1 to +6 h: the probability of the airport's **effective crosswind event** (that of phase
  7; E3 at LEMD and LEMG) and of **visibility < 800 m (V800)**. V1500 is secondary. Upper air is not nowcast.
- **Inputs.** METAR (IEM archive, AWC in real time, always decoded from the raw text by one reader); MSG L2 cloud
  products only, cloud mask (CLM) and cloud-top height (CTH); the daily model of phase 7 (A0 as input).
- **Out, and said so.** The 10.8-3.9 µm brightness difference (Data Tailor is not viable by arithmetic), MTG-FCI and
  any adapter to it, the AEMET radar (no archive), OPERA (no radar, G1 answer P2), limited-area models and the ECMWF
  06/18 runs. Removing an input is always possible; adding one is possible only by dated amendment before G0.
- **Not a service.** The nowcast is a research product; it does not replace the TAF or the tower.

## 2. Events and cases

### 2.1 Emissions and cases (plan 3.1)

- 48 emissions per day x 12 airports x 6 leads.
- **A case** = (airport, t0, k). It exists if its label exists **and** the emission has at least one usable METAR in
  the 2 h before `t_cut`.
- **Candidate keys and scored cases (E8-3).** The second condition is known at `t_cut`; the first is not. An
  emission therefore seals every **candidate key**: each (airport, t0, k) whose emission has a usable METAR observed in
  [`t_cut` - 2 h, `t_cut`] (and, in wind, at every airport whose effective event has a local window, whose t_k is in
  it; section 2.3). The sealed keys are never changed. At the
  opening the blind counter joins them with the labels; a candidate key without a label (fewer than 2 reports, or
  fewer than 2 with visibility) is excluded and counted by reason, airport and lead. The same rule holds in the
  archive.
- **Usable report, per hazard (E8-3).** A usable METAR is a report that is not a COR, is available at `t_cut` by the
  rule of section 4.2, and carries the magnitude of the hazard: in wind, a decodable direction (or VRB) and speed, so
  that `crosswind_spain.report_indicator` gives a value; in fog, a decodable prevailing visibility (`vis_m`). The same
  definition serves the candidate keys, the state of P (section 7) and the inputs of N\*. A candidate key without a
  state is not a case: it is excluded and counted by reason, airport and lead, never kept with P absent.
- **The state (E8-3).** The state of a case is computed from the usable reports of the hazard observed in
  [`t_cut` - 2 h, `t_cut`] (the interval of the candidate key, both ends closed), ordered by observation time; at most
  one report per observation time (section 2.5). State = 1 if either of the two most recent of them has the event; if
  the interval holds only one, the state is that report's. Reports observed before `t_cut` - 2 h never count, so the
  state does not depend on the history kept. Example (`LAT_METAR` = 10 min, `t_cut` = 10:12): usable reports at 10:00
  (no event), 09:30 (no event) and 08:00 (event). The interval is [08:12, 10:12]; 10:00 is available (10:10 ≤ 10:12)
  and 09:30 too, so the state is 0; the 08:00 report is outside and ignored. With only 10:00 inside, the state is 0 from
  that report alone. The same state serves P, P0, S10 and the state features of N\*.
- **Base table:** one row per (airport, t0) with all the features and the labels of the 6 leads in columns. Features are
  common to the leads and are not copied.

### 2.2 Label windows (plan 2.5)

- t0 at HH:20 and HH:50 UTC; t_k = t0 + k h, k = 1..6. The window of lead k is (t_k - 1 h, t_k].
- The window of lead +1 starts at t0, not at `t_cut`.

### 2.3 Wind label (plan 3.2)

- **Effective event** of each airport (E3 at LEMD and LEMG), computed **per report** with
  `awr.crosswind_spain.report_indicator`.
- The label is 1 if any report in (t_k - 1 h, t_k] gives 1. At least **2 reports** are required in the window.
- **Local window (E8-3):** at every airport whose effective event has a local window (today LEBL, and LEMD with
  E3; the window comes from the event definition of phase 7), the case exists only if t_k falls in [07:00, 23:00)
  local time (`crosswind_spain.in_local_window` with the airport's event). All reports of the window count, even if
  some fall outside the local window.
- **Secondary 3 h (S5):** the 3 h window of phase 7, leads 3 to 6 h only.

### 2.4 Fog labels (plan 3.3)

- **Headline: V800.** Any report of the window with prevailing visibility < 800 m. At least 2 reports with visibility
  are required. At all hours.
- **Secondary: V1500.** Same rule.
- **LEZL:** descriptive in fog, outside the confirmatory populations.

### 2.5 METAR versions, duplicates, COR and SPECI (plan 2.1)

- **Key of a report:** (station, observation time, type METAR/SPECI, COR yes/no, SHA-256 of the text). The IEM text
  does not keep the METAR/SPECI prefix, so in the archive the type is "unknown"; AWC gives it live (E8-3).
- **Predictors:** **every COR is excluded**, in the archive and live. If at an observation time there is only a COR,
  that observation does not exist as an input. SPECI enter like any report. **One report per observation time
  (E8-3):** when two non-COR reports share an observation time, exactly one enters as a predictor: the last received
  (live, by `receiptTime`) or the last archive row (IEM), whatever its METAR/SPECI type.
- **Labels:** per (station, observation time) the **last** version (a COR replaces the original), the same grouping in
  both sources; the type is not used to group (E8-3). Exact duplicates are counted once.
- **One reader from the raw text** (`awr/nowcast/metar_text.py`): wind, gust, variable wind, visibility, present
  weather, clouds, T, Td and QNH are decoded from the text (`metar` in IEM, `rawOb` in AWC). It reuses
  `fog.parse_reports` and the semantics of `crosswind_spain` for wind and visibility. **The decoded columns of either
  source are not used.**
- G0 publishes the number of COR and duplicates in development; the number of SPECI is published as "not
  identifiable in IEM".

## 3. Periods, one cut and minimum sample

### 3.1 Periods (by t0; plan 3.4)

| Period | Dates | Use |
|---|---|---|
| Training | 2012-01-01 → 2022-12-31 | Fit. Daily model and satellite absent before 2020-10-15 |
| Internal validation | 2023 | Hyper-parameters and early stopping |
| Validation | 2024 | Choice of the rung (section 9) |
| **Final refit** | 2012-01-01 → 2024-12-31 | Frozen artefact: **cut 2025-01-01** |
| Closed test | 2025-01-01 → 2026-11-30 | One opening |
| No man's land | 2026-12-01 → day 0 | Not scored |
| Prospective | from day 0 | Section 15 |

- **Reference tables and mappings by cut:** cut 2023-01-01 (fit and internal validation); cut 2024-01-01 (validation);
  **cut 2025-01-01, the only cut of the artefact**, used for the test and for the window.
- There is no separate freeze cut: "the cut" always means the artefact cut 2025-01-01 (E8-3). Limitation written: "in the window, C, P and the D mappings were built with data up
  to 3 years old".
- **Membership and purge:** a case belongs to a period if t0, `t_cut`, t_k and the end of its window all fall in it.
  Otherwise it is **purged on both sides of the cut**. In S5 the rule applies to the 3 h window.
- **What feeds the references of a cut (E8-3).** None of these rules uses `LAT_METAR`, which governs the inputs only
  (section 4.2).
  - **C** counts **labels**: each distinct label window (airport, t_k) once, whatever the emissions that share it,
    if t_k (the end of the window) lies in the years of C and before the cut: [cut - 5 years, cut) in wind,
    [2012-01-01, cut) in fog.
  - **P and D** count **pairs** (emission t0, lead k) with their label: a pair enters only if t0, `t_cut`, t_k and the
    end of the window all lie in the fit interval of that reference and before the cut (P: the years of C; D: the fit
    years of section 7), with its input available by section 4.5 for D.
  - Example, cut 2025-01-01: t0 = 2024-12-31 22:50, k = 1, t_k = 23:50: the label enters C and the pair enters P and
    D. Same t0, k = 2, t_k = 2025-01-01 00:50: the label is not in C and the pair is in neither P nor D of that cut;
    the case is purged from the test too (its t0 is before 2025). Start of the interval, wind, cut 2023-01-01:
    t0 = 2017-12-31 23:50, k = 1, t_k = 2018-01-01 00:50: the label enters C (t_k in [2018-01-01, 2023-01-01)), but
    the pair does not enter P (its t0 is outside).
- **Single sensitivity:** the chosen rung refitted only with 2020-10 → 2024. It is one row of the fit inventory
  (section 8.4); it is not in the closed contrast list.

### 3.2 Minimum sample per cell (plan 3.5)

Adaptation of plan v4 §4.5 to the half-hour scale, declared as such. Per cell (airport x hazard, the 6 leads pooled):

- **≥ 20 distinct days with event** (in fog, nights from 12 to 12 UTC) and ≥ 20 without;
- ≥ 30 seven-day blocks;
- ≥ 10 weeks with event and ≥ 10 without.

**How the units are counted (E8-3; as `scripts/phase8_metar_counts.py` does):**

- each labelled case is assigned by its t_k (the end of its window): wind to the UTC date of t_k; fog to the night
  [12 UTC of day D, 12 UTC of D + 1) that contains t_k; week to the 7-day block, anchored at the start of the period
  (2024-01-01 in validation, 2025-01-01 in the test, the window anchor of section 15.4 in the window), that contains
  t_k;
- a unit counts if it has at least one labelled case; no further coverage is required;
- the classes are exclusive: a unit is "with event" if any of its cases has the event, and "without event" only if
  none has;
- "seven-day blocks" are the blocks with at least one labelled case;
- the counts are made on the eligible cases of each contrast (for D, the paired intersection below).

**Two partitions, two clocks (E8-3).** The weeks and the "≥ 30 seven-day blocks" of this minimum use **t_k**. The
bootstrap blocks of section 12.2 use **t0**, as plan 6.2 fixes, and so do the usable blocks of the window (section
15.4), which count emissions. The two partitions share the anchor and the 7-day length but are not the same, and
they are not unified. Worked example (test, anchor 2025-01-01 00 UTC): t0 = 2025-01-07 23:50, k = 1, so
t_k = 2025-01-08 00:50. For the bootstrap the case is in block 0 (2025-01-01 → 2025-01-07, by t0). For this minimum
it counts in week 1 (2025-01-08 → 2025-01-14, by t_k), on day 2025-01-08 in wind and on the fog night
[2025-01-07 12 UTC, 2025-01-08 12 UTC).

If any fails: **n/r** and p = 1. In contrasts with D, reportability is computed on the **paired intersection** of
cases with D. Counted in G0 on training and validation only; never on the test before the opening.

**Scope of the minimum (E8-3).**

- It decides the reportability of each cell (airport x hazard) and of each per-airport seal.
- An aggregated contrast (H1-H6 and every secondary except S6) uses the whole fixed population of section 13.1,
  including airports whose cell is n/r. It is n/r only if it fails the minimum counted on its own eligible cases. Its
  units are **airport x day** (airport x night, airport x week), and the counts are **summed over airports**: the
  number of airport-days with event must be ≥ 20 and of airport-days without event ≥ 20, and likewise ≥ 10
  airport-weeks with and ≥ 10 without; each unit is classed by the rule above (without event = no positive in that
  airport and day). The **≥ 30 seven-day blocks** stay common calendar blocks (by t_k) with at least one eligible case.
- S1 is counted per lead, on the cases of that lead.
- S6 is a mean over the reportable airports, fixed before the bootstrap (as in phase 7).

## 4. Causal availability

### 4.1 Emission calendar (plan 2.5)

| Instant | What happens |
|---|---|
| `t_cut` = t0 - 8 min (HH:12 and HH:42 UTC) | Inputs are frozen |
| between `t_cut` and t0 | Computation, immutable manifest, two stamps |
| t0 (HH:20 and HH:50 UTC) | The label window of lead +1 starts |
| t_k = t0 + k h, k = 1..6 | The window of lead k is (t_k - 1 h, t_k] |

### 4.2 Availability rules, the same in the archive and live

| Input | Used if... | Value |
|---|---|---|
| METAR or SPECI, not COR | observation + `LAT_METAR` ≤ `t_cut`; live, also `receiptTime` ≤ `t_cut` | `LAT_METAR` = max(10 min; measured 99th percentile) |
| CLM + CTH pair | end of scan + `LAT_SAT` ≤ `t_cut`; live, also published ≤ `t_cut` and fully downloaded before t0 | `LAT_SAT` = max(20 min; measured 99th percentile) |
| Daily model | section 4.5 | — |
| TAF (window only) | section 15.5 | — |

Live, per report, the reader stores observation time, `receiptTime`, time of our first capture and SHA-256.

### 4.3 Latency rule (fixed now, value at G0)

`LAT_* = max(default; 99th percentile measured live; rounded up to 5 min)`, with defaults 10 min (METAR) and 20 min
(satellite). Measured over **≥ 7 days before G0** by a light logger (T3: AWC `receiptTime` at every emission; first
appearance of each satellite slot, polled with `eumdac` every minute during the 10 min after the expected
publication) and **frozen at G0, before any feature is built**. The values go to the G0 annex.

**When a value can be frozen (E8-3).**

- **Satellite.** The latency of a slot is the time of the first poll that saw it minus the end of its scan (section
  4.4). A slot polled until the end of polling without being seen is checked in the archive 3 days later: if it is
  **not there**, it is a **source gap**, excluded from both computations and reported; if it is there, it is **not
  seen in time**, with a lower bound (last poll minus end of scan) and no upper bound. A slot never polled because of
  our own gaps (logger not running) is **missing data**: it enters neither computation and is reported separately.
  A day is **covered** when at least 50 % of its 96 slots were determined (polled, and either seen or found later in
  the archive). The 99th percentile is computed twice over the determined slots of the covered days: **low**, with each
  slot not seen in time at its lower bound, and **high**, with each of them as infinite. Let L(p) = max(20 min; p),
  rounded up to 5 min.
  - **Frozen as soon as** there are ≥ 7 covered days and L(low) = L(high); `LAT_SAT` = that value.
  - **Fallback:** `LAT_SAT` = L(high) when the high percentile is finite; when it is infinite (more than 1 % of the
    determined slots not seen in time), `LAT_SAT` = L(polling horizon), the largest latency the logger can observe,
    and the share of slots not seen within it is published as a limitation. The larger value from the observed data
    is taken; the satellite is never dropped for an indeterminate percentile.
  - **G0 always closes (no endless wait), at the first of these moments:**
    - ≥ 7 covered days and L(low) = L(high): freeze that value;
    - 14 covered days reached with L(low) ≠ L(high): the fallback;
    - **calendar day 28 after the logger starts (hard deadline):** with 7-13 covered days, L(low) = L(high) freezes
      that value and L(low) ≠ L(high) takes the fallback; with fewer than 7 covered days the source is not available
      and there is no satellite branch (said so).
    Before day 28, with fewer than 14 covered days and no freeze, measuring continues. Every combination of covered
    days, calendar day and equality therefore ends by day 28 at the latest.
  - `LAT_SAT` is a condition only for enabling a satellite branch (section 17); G0 does not wait for it on the METAR
    side. The live rule p95 ≤ 90 s per emission still applies.
- **METAR.** The latency of a report is its AWC `receiptTime` minus its observation time, for every non-COR report seen
  by the captures of the logger; a report seen at a later capture keeps its own `receiptTime`. Every seen report has
  an exact value, so low and high coincide. A day is covered when at least 50 % of its 48 captures ran; captures
  missed through our own gaps are missing data, reported separately. `LAT_METAR` can be frozen with **≥ 7 covered
  days**: max(10 min; p99), rounded up to 5 min.

### 4.4 Time of a satellite slot

- T3 fixes in writing which time field each product carries (start or end of scan), when Spain and the Canaries are
  actually scanned, and the publication delay **measured against the end of the scan**. The rule of 4.2 uses that
  time, not the nominal one.
- A missing slot, or a pair with one of the two products missing, is absent (`sat_missing`).
- **Slot used (E8-3):** the pair of the **expected slot**, the most recent slot of the grid whose end of scan +
  `LAT_SAT` ≤ `t_cut`. If that pair is absent or incomplete, or, live, not published by `t_cut` or not fully downloaded
  before t0, then `sat_missing` = 1 and **no older pair is used** (the emission serves N\* without satellite, section
  4.8). The trends `d30_*` and `d60_*` are measured from the expected slot against the slots 30 and 60 min before it,
  and are absent if those slots are missing.
- The grid of slots used per emission (two per hour, plan 2.2) follows from the rule of 4.2 with the frozen `LAT_SAT`
  and the emission times HH:12 / HH:42; it is written in the G0 annex.

### 4.5 Daily model, per hazard, airport, event and valid hour (plan 2.5)

- The valid run is the most recent run R with R + 8 h ≤ `t_cut`.
- Live it counts only if its manifest is sealed (phase-7 stamp time ≤ `t_cut`) **and** contains that airport, event
  and the two valid hours that bracket t_k.
- **Otherwise the daily input is absent. An older run is never used.**
- In the archive the same 8 h rule applies. The **delay sensitivity** (run available at R + 12 h) is descriptive and
  published, as is the percentage of live emissions with the daily input absent.

### 4.6 Proofs and published checks

- **Causal certificate per case:** `metar_obs_max`, `metar_receipt_max` (live), `sat_slot_end`, `daily_run`,
  `daily_sealed_at` (live) and `avail_assumed`. Test: `avail_assumed ≤ t_cut` in every case.
- **Invariance:** altering a later METAR, a later slot or an unavailable run leaves the prediction bit-for-bit
  identical.
- **Boundary:** a SPECI at `t_cut` + 1 min enters nothing; one at t0 + 1 min is a label.
- **Stress (descriptive):** validation predictions with `LAT_METAR` and `LAT_SAT` doubled; the Brier difference is
  published.
- **Published:** the percentage of window emissions that used an input older than the one the archive assumes.

### 4.7 Per-emission reader (plan 4.2)

`awr/nowcast/asof.py` applies the rules above. It is the only path by which feature builders read data, and it is
**the same code in the archive and live**. Two proofs:

- equality on a synthetic day (T7);
- **parity with real data:** over the 7 days of the rehearsal (T12b), features from the AWC capture against features
  from IEM once it publishes those days. The percentage of cases with any differing feature, and the cause, are
  published. **Above 2 %, the freeze stops** until the reader is fixed and the proof repeated.

### 4.8 Satellite: archive against real time, and loss of MSG (plan 2.2)

- T3 compares 48 slots captured live with their archive copy 3 days later (CLM and CTH classes around the 12
  airports). If they differ in more than 1 % of the pixels, it is written as a limitation and S2 is labelled "possible
  difference between archive and real time".
- With no slot, or an incomplete pair, the emission serves the **N\* without satellite**, frozen and sealed in every
  emission, and is flagged.
- If EUMETSAT announces the end of the MSG L2 service at 0°, from that day there is a new evidence line "without
  satellite". FCI could enter later only by amendment, with its own window. An interruption such as the
  Meteosat-11 / Meteosat-10 swap of 24-28 April 2026 is not an end of service.

## 5. Custody and exposure

### 5.1 Custody: nothing of phase 8 reads 2025+ labels before G4 (plan 4.1)

| What | Where | Written by |
|---|---|---|
| 2025+ METAR of the 10 new airports | the physical custody of phase 7, **cited** by path and hash in `results/phase8/custody_manifest.json`; not copied | — |
| 2025+ METAR of LEMD and LEMG | `$AWR_DATA_DIR/phase8/custody/metar/` (copy of the part ≥ 2025-01-01) | T1 |
| Satellite features with t0 ≥ 2025-01-01 | `$AWR_DATA_DIR/phase8/custody/sat/` | T6b, directly on the Mac; in the all-in-Kaggle branch (section 17) the file arrives from Kaggle unopened and is written to custody (E8-3) |

- The **daily probabilities of 2025+** (`results/phase7/test/test_predictions.parquet` and those of phases 1 and 2)
  are not labels and are already public: they are not in custody and are read as they are (T4).
- **Allow-list** (`results/phase8/dev_inputs_allowlist.json`): the development reader opens only what is in it. The
  ≤ 2024 development copies of LEMD and LEMG are written by T1; the original files are not in the list.
- Test: custody made unreadable breaks no development test.

### 5.2 Exposure register (`results/phase8/exposure_register.md`, before G0; plan 4.3)

1. The METAR labels of 2025-01 → 2026-11 of the 12 airports **have already been seen**, aggregated at daily scale
   (phase 7; phases 1-3 at LEMD and LEMG). **Fixed sentence for any publication** (verbatim, Spanish original):
   «test fuera de muestra y prerregistrado; sus etiquetas ya se habían visto agregadas a escala diaria; ningún modelo
   de nowcasting se ajustó ni se eligió con ellas; la confirmación ciega es la ventana prospectiva».
   English rendering: "out-of-sample, pre-registered test; its labels had already been seen, aggregated at daily
   scale; no nowcasting model was fitted or chosen with them; the blind confirmation is the prospective window".
2. **The counts of the phase-7 test motivated design decisions:** pooled contrast, V800 at all hours, one N\* per
   hazard, S9 without GCXO and the minimum counted in days. They chose no model.
3. The A0 and B probabilities of 2025+ (`test_predictions.parquet`) are read as input and as rival. They are already
   public.
4. The AWC METAR request of 2026-12-02 (latencies): no man's land, not scored.
5. T6b sees 2025+ satellite features, not labels.
6. **The METAR of the "Next 6 h" tab is a half verification by eye:** the author will see hits and misses next to the
   emission, even with the scoreboard closed. It is unavoidable, because the METAR is an input. It is recorded as
   amendment E-4 was.
7. Selection optimism of B in 2023-2024 (section 6.3).
8. Before sealing, development-only G0 measurements existed (≤ 2024 METAR counts, satellite pilot, daily series,
   AWC-IEM parity, causal fog A0). The counting rule of section 3.2 and the satellite branch rows of section 17 were
   written after them; no label of 2025 or later and no phase-8 fit was involved (E8-3).

## 6. The daily model: input and rivals (plan 2.4)

### 6.1 A0 as input

A0 enters the nowcast as an input: a homogeneous series from 2020-10, with no fit in wind. **Clip:**
p ∈ [1/164, 1 - 1/164] (half a member of 82), so the logit is never infinite.

### 6.2 Source of every series, without opening custody

| Series | 2020-10-15 → 2021-12 | 2022 → 2024 | 2025-01 → 2026-11 | Live |
|---|---|---|---|---|
| A0 wind, 10 new | `phase7/a0/predictions_wind_*` (90-day correction with development METAR) | same | `test_predictions.parquet` (`p_A0`, event `main`) | daily manifest |
| A0 wind, LEMD and LEMG | published predictions of phase 1 (E3) | same | yearly predictions of phases 1 and 2; coverage checked in T4 | daily manifest |
| A0 fog | **absent** (no earlier causal fold) | the fold S_y **of the season of the emission**: S2022 for 2022-07 → 2023-06, S2023, S2024; every label of the fit, adapter included, precedes the emission. 2022-01 → 2022-06: absent | S2024, causal (its labels end 2024-07-01): `test_predictions.parquet` | daily manifest |
| B wind (V5) | absent | `pred_wind_V5.parquet`, rolling origin: each year predicted by a fit that saw only earlier years | `test_predictions.parquet` (`p_B`) | daily manifest |
| B fog (N7) | absent | `pred_fog_N7.parquet` | same | same |

- **Per row** the source, the cut of its fit and the hash of its artefact are stored. What cannot be rebuilt causally
  is **absent**, never filled.
- **D_B coverage at LEMD and LEMG (T4 fact, 2026-12-07):** B wind does not exist at LEMD or LEMG (neither in the
  archive nor live: the sealed field there is the phase-2 model). B fog at LEMD and LEMG is absent in the archive and
  in the test; live, it is the N7 candidate. Contrasts with D_B use the airports and cases that have it, and the
  table says so.
- **LEZL fog:** always absent live (not sealed) and descriptive everywhere.
- **G0 deliverable:** `results/phase8/g0/daily_series.csv` (airport, hazard, event, series A0 or B, period, source,
  hash, coverage).

### 6.3 Selection optimism of B (written)

G = V5 / N7 was chosen looking at 2023-2024 (`selection_*.json`, M3 note). D_B in those years is out of sample with
respect to the fit but **not** with respect to the choice. It affects the D_B mapping, not the test.

## 7. References (built in the three cuts of section 3.1; plan 5.1)

| Reference | Definition |
|---|---|
| **C**, climatology | Frequency of the 1 h event by airport x day of year x UTC hour of the end of the window, **smoothed with a moving window of ± 15 days and ± 1 h**. Wind: the 5 calendar years before the cut. Fog: from 2012-01-01 to the cut |
| **P**, conditioned persistence ("two-state Markov chain") | Frequency of the event at lead k conditioned on the **state** (event in either of the two last usable reports of the hazard available at `t_cut`; section 2.1). **Hierarchical back-off with a minimum of 30 pairs:** 1) airport x state x k x month x UTC hour of t0; 2) airport x state x k x season (DJF, MAM, JJA, SON) x day or night (night = solar elevation < 0° at the airport at t0; E8-3); 3) airport x state x k; 4) state x k, the 12 airports pooled; 5) C, only if level 4 does not reach 30. Same window of years as C. **No state** (no usable report): no case (section 2.1) |
| P0 | The label is the state. Descriptive |
| **D_B**, main rival | B at t_k, interpolated in logit between the two valid hours of its run that bracket t_k, clipped as in 6.1, and carried to the 1 h event. Wind: **logit D = a + b · logit(B) + airport intercept**. Fog: **logit D = a_h + b · logit(p_night)**, one intercept per hour of the night, only from 00 to 12 UTC. **The mapping is fitted only on out-of-sample predictions of B:** 2022 in the cut 2023, 2022-2023 in the cut 2024, 2022-2024 in the cut 2025 |
| **D_A0**, secondary | The same with A0. Its fit years are those of causal A0 (section 6.2). LEZL does not enter the fit of the fog D_A0 mapping, as for D_B; the mapping is applied to LEZL descriptively only (E8-3) |
| Raw D (B and A0) | No change of event. Only in S5 |

- **An absent D is an evaluation condition and is never filled.** There is no fallback from D to C: a case without D
  does not enter the contrasts with D.
- **Tests:** year end; invariance to labels after the cut; with state = 1, P equals C only at level 5. G0 publishes how
  many cells each level resolves.

**Rules of the references, fixed before any fit (E8-3).**

- **Solar elevation.** One function, `solar_elevation(lat, lon, t)`, gives the elevation of the geometric centre of
  the sun at the airport (its frozen coordinates) at the instant t, with the NOAA solar-position equations (declination
  and equation of time from the fractional year), without atmospheric refraction. Night = elevation < 0°. The same
  function serves level 2 of P (at the t0 of each case), S4 (at t_k) and the calendar features of section 9 (at t0 and
  t_k). A cell is never classified by a representative day or hour.
- **Back-off per case.** Level 1 does not nest in level 2 (one month x hour cell can hold t0 by day and by night).
  The level is therefore resolved **per case**: level 1 if the case's level-1 cell has ≥ 30 pairs; otherwise the
  case's own level-2 cell if it has ≥ 30; and so on to level 5. The counts of every level are stored. **G0 counts**
  by unit = level-1 cell x day/night, where the resolving level is unique: the number of units resolved at each level,
  and the number of cases resolved at each level.
- **Calendar of the references.** Every calendar field of C and P is in UTC. Level 1 of P: month and hour of t0. Level 2: the season of the month
  of t0 (DJF, MAM, JJA, SON). C: day of year and hour of the end of the window, t_k. 29 February counts as 28 February
  (day of year on a 365-day calendar).
- **Mapping estimator.** Every D_B and D_A0 mapping, in every cut, is fitted by **Firth's penalised logistic
  regression**: maximise ℓ(β) + ½ log det I(β), with I(β) the Fisher information of the model (Jeffreys prior; no
  tunable constant beyond the ½ of the definition). It gives finite coefficients even when an airport or an hour has
  only one outcome, so D stays present there.
- **Groups and identifiable parametrisation (E8-3).** A mapping is one fit per model (B or A0), hazard and cut. Its
  groups are its intercepts, written in an identifiable form that is the same model as section 7:
  - **wind:** one intercept per airport and one common slope, logit D = a_airport + b · logit(input) (the plan's
    a + airport intercept without a separate a);
  - **fog:** one intercept per UTC hour h of t_k, h = 00..11, and one common slope, logit D = a_h + b · logit(p_night);
    there is no airport term.
  - Only groups with at least one paired case in the fit interval enter the design; a group with none (an empty level)
    is left out, and D is **absent** for that group. Before the fit the design matrix must have full column rank
    (`numpy.linalg.matrix_rank` with its default tolerance); if it does not, the mapping is absent in that cut.
  - **Fit:** Newton-Raphson on Firth's modified score U\*(β), starting from β = 0, at most 100 iterations. At each
    iteration, **first** the convergence test: converged if max |U\*(β)| < 1e-8 or the full Newton step has
    max |Δβ| < 1e-8 (so a design whose score is zero at the start converges at once). Otherwise the full step is tried
    and halved while the penalised log-likelihood does not increase, at most 30 halvings. If the halvings are exhausted
    with the score still outside the tolerance, or the 100 iterations end without convergence, the mapping is absent in
    that cut and recorded.
  - **A failure affects only its own mapping or group, never C, P or the other mappings of the cut.**
- **Where D is present (E8-3).** A case has D if its own input (B or A0) exists at t_k by section 4.5 and the mapping
  has every term the case uses. In wind this needs the airport's intercept, so D is present only at airports with
  paired input in the fit years: D_B wind is absent at LEMD and LEMG everywhere (no B), and D_A0 wind is present there
  (phase-1 A0). The fog mapping has no airport term, so it applies to any airport whose input exists at t_k (LEZL is
  out of the fit and descriptive). LEMD and LEMG have no B fog in the fit years, the archive or the test, so they do
  not enter the fit and D_B fog is absent there in the test; **in the window the common fog D_B mapping is applied to
  the sealed live N7 candidate of LEMD and LEMG**, so D_B fog is present there, they enter H4 and their fog
  N\* - D_B seals are computed (section 13.3). The G0 annex records this coverage per model, hazard, group, airport
  and period.

## 8. Ladder (plan 5.2)

### 8.1 Rungs

| Rung | What | Where |
|---|---|---|
| (a) | P (section 7) | Mac |
| (b) | Logistic regression with L2 penalty, one per lead; deviation coding of the airport; missing-value indicators; regularisation C ∈ {0.01, 0.1, 1, 10} | Mac |
| (c) | scikit-learn `HistGradientBoostingClassifier` (not LightGBM: segmentation fault on the Mac), one per lead. Learning rate {0.05, 0.1} x leaves {15, 31} x minimum per leaf {50, 200}; early stopping on 2023 | Mac |
| (d) | **One GRU per hazard with 6 outputs** over the last 12 half-hours of features, plus the static and the daily features. Hidden {32, 64} x dropout {0, 0.2}; 3 seeds averaged (20261201, 20261202, 20261203; E8-3); sequences generated in batches from the base table | Kaggle (CPU) to fit; the Mac to predict the test |
| (e) | Simple mean of (b), (c) and (d), no weights | Mac |

Kaggle: 2 hazards x 4 configurations x 3 seeds = 24 trainings, plus the final refit, in a private dataset with data
≤ 2024 (authorised at G1). **No test label, METAR or prediction is ever uploaded** (satellite feature extraction in Kaggle: section 17).

### 8.2 Masking in training

In 15 % of the rows, chosen by 7-day blocks with seed 20261201, the daily features are set to absent. Likewise, in
another independent 15 %, the satellite features. The model thus sees absences like the IFS gap of 2024 or a lost
slot live. **How (E8-3):** the blocks are calendar blocks of 7 days by date of t0, common to the 12 airports, anchored
at 2012-01-01 and running to 2024-12-31 (n blocks). One generator `numpy.random.default_rng(20261201)` draws, in this
order, `u_daily = rng.random(n)` and then `u_sat = rng.random(n)`; a block is masked for the daily features if
`u_daily < 0.15` and for the satellite features if `u_sat < 0.15`. The same two vectors serve every cut and every
model; each fit uses the rows of its own training interval.

### 8.3 Final refit

No internal validation. Boosting iterations and network epochs are fixed at the early-stopping value of the cut 2024.

### 8.4 Closed fit inventory (`results/phase8/fit_inventory.csv`)

- rungs (b) to (d) of both hazards with their grids and seeds;
- N\* without L2 (S2) of both hazards;
- N\* of V1500 (S3): the same rung, refitted with the V1500 label;
- wind N\*3h (S5);
- the sensitivity 2020-10 → 2024;
- the D_B and D_A0 mappings and the C and P tables of the three cuts;
- the C and P tables of V1500 of the three cuts, built with the same rules as those of V800 (E8-3; for S3).

**What is not in the inventory does not exist.**

**How the secondary models are built (E8-3).** N\* without L2, N\*V1500, wind N\*3h and the sensitivity 2020-10 → 2024
use the rung of N\* and the hyper-parameters it chose on 2023, with no new choice, and the same training procedure
(masking of section 8.2 included). Their iterations or epochs follow the rule of section 8.3, from their own early
stopping in the cut 2024. N\* without L2 drops only the satellite features and `sat_missing`. N\*V1500 uses the same
features with the V1500 label. N\*3h uses the same features with the 3 h label and leads 3-6 only. If N\* is (e), each
of them is the mean of its own (b), (c) and (d). If N\* is (a): N\* without L2 = P and S2 enters with p = 1
("no aplica"); N\*V1500 = the P of V1500; and S5 enters with p = 1 ("no aplica": P is not defined for the 3 h event).

## 9. Features (plan 5.3, 2.2 and E8-2)

G0 deliverable `results/phase8/g0/feature_matrix.csv`, columns `feature, source, field, transformation, window, from,
to, gaps, checked, note`. **No row with "no".**

| Block | Features |
|---|---|
| METAR, wind | g, mean speed, gust (or its absence), crosswind and tailwind per heading of the event, indicator in the last report and in the two last, variable wind; changes over 1, 2 and 3 h; hours since the last event; events in 6 h |
| METAR, fog | log of `vis_m`, RVR present, FG, BR, DZ, RA, lowest BKN/OVC base, VV, T, Td, T - Td, QNH; changes over 1, 2 and 3 h; hours since visibility < 1 000 m |
| Calendar | sine and cosine of local solar hour and of day of year; solar elevation at t0 and at t_k (the single `solar_elevation` of section 7) |
| Daily | logit of A0 at t_k (clipped), absent indicator |
| Satellite | below, plus `sat_missing` |
| Static | airport, elevation |

Satellite features per airport and slot:

| Feature | Definition |
|---|---|
| `clm_px` | CLM class of the airport pixel |
| `cloud_frac_r1`, `cloud_frac_r3` | fraction of cloudy pixels in 3 x 3 and in 7 x 7 |
| `low_frac_r1`, `low_frac_r3` | fraction of CLM pixels of the window that are cloudy and whose CTH segment has height - elevation < 1 000 m (CTH is on segments of 3 x 3 pixels, its native grid, checked in T3; amendment E8-2) |
| `cth_min_r1` | minimum CTH of the cloudy segments that touch the 3 x 3 window (E8-2) |
| `d30_*`, `d60_*` | change against the slots of -30 and -60 min. **If one of those slots is missing, the trend is absent; it is not replaced by another** |
| `sat_missing` | missing slot, or one of the two products of the pair missing |

**Wording forced by the missing night-fog channel.** S2 is labelled "contribution of the L2 cloud products (CLM and
CTH)", never "contribution of the satellite"; a null S2 does not say the satellite is useless; no contribution is
expected in crosswind.

## 10. Selection on validation (plan v4 §6.1, literal; plan 5.4)

1. Each rung from (b) to (d) chooses its hyper-parameters on 2023 by log-loss.
2. **Selection loss:** Brier pooled by cases of 2024, per hazard, the 12 airports and the 6 leads together (the same
   quantity as the principal contrast).
3. **The simplest candidate whose loss does not exceed that of the best by more than one standard error of the paired
   difference is chosen.** The standard error comes from a 7-day block bootstrap anchored at 2024-01-01, 2 000
   resamples, seed 20261201. Order: a < b < c < d < e.
4. One N\* per hazard.
5. If (a) is chosen, N\* = P; it is published, and H1 and H2 enter with p = 1.
6. **Published apart, without changing the rule:** the same table on the 2024 cases that have the daily input; the
   sensitivity in which every airport weighs the same. If the chosen rung would change, the note "selection sensitive
   to the IFS gap" or "sensitive to the weighting" is added.
7. Validation figures are published labelled "validation, not evidence" and never go to a panel cell.

## 11. Artefact and freeze (plan 5.5)

- **One artefact with SHA-256 per hazard**, containing: weights, scalers, feature list and iterations; N\* and N\*
  without L2; the C and P tables and the D_B and D_A0 mappings of the **cut 2025-01-01**; the hashes of
  `metar_text.py`, `asof.py`, `features.py` and `satellite.py`; `LAT_METAR`, `LAT_SAT` and the emission calendar; the
  hash of the dependency file with the library versions.
- **Every model that feeds a contrast is frozen the same way (E8-3):** N\*V1500 (S3), wind N\*3h (S5) and the
  sensitivity 2020-10 → 2024, each with its weights, feature list, configuration and SHA-256, and the V1500 C and P
  tables; the whole fit inventory (section 8.4) is pinned in `frozen_choices.json`. The opening guard checks every pin
  of the inventory before it reserves the opening or reads custody, and the opening rehearsal at G3 runs every model
  of the inventory. A contrast whose model is not pinned is not run after the opening; it enters with p = 1.
- `results/phase8/frozen_choices.json` gathers the above plus the contrast inventory (section 13), the seeds, the
  input manifests, the satellite branch (section 17) and the SHA-256 of this protocol.
- **Reproduction:** the live pipeline, run on 3 rebuilt validation days, equals the historical one (≤ 1e-9 on the same
  machine); **between Mac and Kaggle, ≤ 1e-6 on validation**.

## 12. Verification (plan 6.1, 6.2)

### 12.1 Metrics

- **Brier** (principal) and BSS against C, P and D_B as effect size.
- **Reliability with fixed bins on a log scale** (0.1 %, 0.3 %, 1 %, 3 %, 10 %, 30 %, 100 %), with Wilson intervals
  and Murphy's reliability term.
- AUC: descriptive, with interval.
- **POD, FAR and CSI** at the 10 % threshold (that of the traffic light): descriptive.
- **Star figure:** BSS against C by lead for P, D_B, D_A0, N\* and N\* without L2, with the crossing lead of P and of
  D_B.

### 12.2 Bootstrap and p-value (plan v4 §8.2)

- `awr.significance` is imported unchanged.
- 7-day blocks by date of t0, common to all airports. Anchors: 2024-01-01 in validation, 2025-01-01 in the test, and
  in the window 00:00 UTC of the date of day 0 (section 15.4).
- 10 000 resamples, seed 20261201. Ties in both tails; p = 1 if undefined. Sensitivity with 14-day blocks.
- **Reading:** "demostrado", "peor" or "no demostrado", as defined in plan v4 §8.2 and applied in phase 7
  (`docs/airports_protocol.md`, section 3). The interval is nominal.

## 13. Closed contrast inventory (plan 6.3)

### 13.1 Population

- Wind: the 12 airports (LEBL and LEMD only in their local window; section 2.3).
- Fog: 11, **without LEZL**.
- Weighting by cases; the 6 leads pooled.
- In contrasts with D: the paired intersection of cases with D.
- Coverage is published by contrast, lead and version.

### 13.2 Principal family, Holm at 5 %, m = 6

| # | Contrast |
|---|---|
| H1 / H2 | wind / fog: **N\* - P** (the headline of each hazard) |
| H3 / H4 | wind / fog: **N\* - D_B** (in fog, t_k between 00 and 12 UTC) |
| H5 / H6 | wind / fog: **N\* - C** |

- If D_B cannot be built at some airport, H3 and H4 keep the airports that have it, and the table says so (section
  6.2: wind without LEMD and LEMG; fog without LEMD and LEMG in the test).
- Only if it existed at no airport would H3 and H4 move to D_A0, labelled "earlier headline (A0)", and no text would
  say "beats the daily model".
- **The rival is fixed at G0 (E8-3):** the G0 annex states, per hazard, the rival of H3 / H4 (D_B; D_A0 only under the
  rule above) and its **structural** coverage per airport and period (archive, test, window), with the T4 fact. That is
  the only point where the rival can change. If, at an opening, the frozen rival has no eligible paired cases in a
  cell or contrast, that cell or contrast is "n/r" with p = 1; the rival is never switched after G0.

### 13.3 Per-airport seals, Holm at 5 % per family

- **Wind:** 12 airports x {N\* - C, N\* - P, N\* - D_B} = 36.
- **Fog:** the same, with LEZL always at p = 1 = 36.
- **"No aplica" (E8-3), declared now, p = 1, never shown as "n/r":** a per-airport N\* - D_B seal where D_B does not
  exist. Today: wind LEMD and LEMG (test and window); fog LEMD and LEMG in the test. In the window, fog D_B at LEMD
  and LEMG comes from the live N7 candidate (section 6.2), so those two seals are computed and the H4 population of the
  window includes them; the populations of H4 in the test and in the window differ, and the tables say so.

### 13.4 Secondary, BH at q = 0.05 in one family, closed list

| Id | Contrast | No. |
|---|---|---|
| S1 | by lead k: N\* - P and N\* - D_B, per hazard | 24 |
| S2 | contribution of the L2 cloud products: N\* - N\* without L2, per hazard | 2 |
| S3 | V1500: N\*V1500 - C, - P and - D_B; the D_B one is "no aplica", p = 1 (B predicts V800 only; E8-3) | 3 |
| S4 | fog at night and by day (night = solar elevation < 0° at the airport at t_k; E8-3): N\* - P | 2 |
| S5 | wind with 3 h window, leads 3-6: N\*3h - raw B and N\*3h - raw A0 | 2 |
| S6 | mean over reportable airports of the BSS of N\* against P and against C, per hazard | 4 |
| S7 | Peninsula + Balearics against Canaries: N\* - P, per group and hazard | 4 |
| S8 | before and after IFS cycle 50r1 (2026-05-12): N\* - D_B, per hazard (test only) | 4 |
| S9 | fog pooled **without GCXO**: N\* - P and N\* - D_B | 2 |
| S10 | by state at emission, **formation** (state 0) and **maintenance or dissipation** (state 1): N\* - P, per hazard | 4 |
| S11 | N\* - D_A0, per hazard | 2 |

Total **53**. In the window, 2 are added (N\* - TAF per hazard, section 15.5). **Everything else is descriptive:** by
hour of day, by season, P0, AUC, reliability, POD, FAR, CSI and the star figure.

**GCXO label.** "GCXO contributes most of the events" is written only in the periods where it is measured. The
contribution of each airport to the Brier is always published.

## 14. Success criteria and what is served (plan 6.4, 6.5)

### 14.1 Criteria fixed in advance

- **Success per hazard:** H1 (wind) or H2 (fog) "demostrado" **and** BSS of N\* against P ≥ 0.02 (the margin of
  phases 4 and 5).
- **Partial:** shown against P but below the margin; or shown against D_B and not against P.
- **Negative but publishable:** "conditioned persistence is not beaten from 0 to 6 h with these data", with the star
  figure and the crossing lead.
- **Power:** the minimum detectable effect with 46 blocks (`significance.minimum_detectable_effect`), computed on
  validation before the freeze. If it exceeds the gain seen on validation, "sin potencia" is written.

### 14.2 What the panel serves from 0 to 6 h

- **Before the test is opened:** N\* with "no evidence yet: test pending".
- **After:** N\* with its seal (field 1: against P; field 2: against D_B), **except** where N\* - P is "peor": there P
  is served, labelled "the nowcast does not beat persistence here".
- "No demostrado" is not dimmed; "n/r" slightly (P7 of phase 7).

### 14.3 Single opening of the closed test (plan 6.6)

- **Before opening:** freeze (section 11); G3 passed; protocol with SHA-256; **full opening rehearsal on validation 2024
  at G3**, the same script end to end, with its time and memory.
- **Launched by the coordinator with the author's authorisation:** `scripts/phase8_open_test.py --final`. It writes
  `results/phase8/test_opened.json` before reading the custody.
- **The evaluator builds the test features** with the per-emission reader over the custody, and runs N\* and every other frozen model of the inventory (section 11) on the Mac:
  the test is not uploaded to Kaggle.
- **Blind counter first:** it reads labels and keys, never probabilities.
- **Outputs:** `results/phase8/test/{contrasts,cells,served}.csv` and `summary.json`.

## 15. Prospective window with receipts (plan 7)

### 15.1 Emission every 30 min and slot reconciliation

- A launchd job at minutes 12 and 42 of every hour, plus `RunAtLoad`.
- **Slot keys:** half hour in **UTC** (`YYYYMMDDTHHMM`, HHMM in {HH20, HH50}). The last closed slot and a log are kept
  (`$AWR_DATA_DIR/phase8/live/state.json` and `missed.jsonl`).
- **Each run, in order:** (1) **reconciliation:** every slot between the last closed one and the current one whose t0
  has passed is recorded as missed (`no_run`, or the cause if known) and **never redone**; (2) if the current slot has
  not reached its t0 it is processed (freeze, inputs per section 4, inference, manifest and stamps); otherwise it is
  recorded as missed; (3) panel data, outside the long lock of the panel.
- **Tests:** sleep, restart, login, clock change (launchd runs in local time, keys in UTC; when the clock goes forward,
  the skipped slot is missed and recorded), two concurrent runs (own lock) and, if P5 = B, the night configuration.
- A light job: it waits for no heavy lock; it checks ≥ 1.5 GB of free RAM and ≥ 2 GB of free disk.
- **Budget:** p95 ≤ 3 min end to end and ≤ 400 MB RSS, measured in the rehearsal.

### 15.2 Receipts: own repository, two validated stamps and a chain

- Private repository **`awr-receipts-nowcast`** (authorised at G1), working copy in
  `$AWR_DATA_DIR/phase8/receipts_repo/`, configuration in `results/phase8/receipts_config.json`. Phase 8 **never
  writes under `phase7/prospective/`** (tested). New code in `awr/nowcast/receipts_nc.py`, importing only the pure
  functions of `awr.receipts` (`timestamp_query`, `request_timestamp`, `verify_timestamp`, `timestamp_time`);
  `awr/receipts.py` and `awr-receipts` are not touched.
- **Per emission:**
  1. The **immutable manifest** `manifest/YYYYMMDD/HHMM.json` and its `inputs/YYYYMMDD/HHMM.json` are written. The
     manifest holds every candidate key of the emission (section 2.1); the probabilities of N\*, N\* without L2, C, P, D_B and D_A0, and that of
     the TAF; the hashes of the artefact, the code, the inputs and the daily manifest used; `t_cut`, the causal
     certificate and the generation time; the **SHA-256 of the previous manifest** (a chain that includes the missed
     entries). `inputs` holds the raw AWC response, the satellite features and the hash of the TAF used.
  2. Stamps are requested **from both TSAs at once**: `freetsa.org/tsr` and DigiCert
     (`http://timestamp.digicert.com`, chosen at G1). Each response is **validated before it is stored** with
     `verify_timestamp`, against that TSA's certificate chain saved with its hash on day 0, and the digest is checked.
     Stored in `stamps/<tsa>/YYYYMMDD/HHMM.tsr`.
  3. **Retries:** 20 s per attempt and up to 3 attempts per TSA before t0; then one every 10 min for 6 h. **Always on
     the same bytes** of the manifest written in step 1, never on a new one.
  4. **K7 time of the emission:** the `genTime` of the first valid stamp. Lead k is confirmatory if
     `genTime` ≤ t0 + (k - 1) h. Wrong digest, incomplete response, late stamp and late backup TSA are tested.
- **Daily sealing at 00:30 UTC:** an **index** `index/YYYYMMDD.json` with path and SHA-256 of every pending immutable
  file (manifest, input, stamp, missed entry). The index is stamped by both TSAs and committed in **one commit** with
  everything it lists; it is pushed, and the GitHub activity entry of that push is stored (own logic equivalent to
  `fetch_activity_entry`). It is the **remote custody of the day**, not the K7 receipt of the cases.
- **Gap-free cuts (E8-3).** The cut is not a clock time but membership:
  - a file is **pending** while it is listed in no verified index; the set of listed paths is persistent (it is the
    union of the verified indexes in the repository);
  - an index lists the pending files of an inventory taken at its start; a file written after the inventory (even one
    second later, before the index is written) is not listed and stays pending for the next index; no file is listed
    twice, and an index that would list an already listed path is refused;
  - the cut **advances only after the push is verified** (the remote commit holds the index and every listed blob);
    until then no new index is built, and the next run retries the push of the same commit;
  - a stamp that arrives after an index (for example a retry at 00:40 for the 23:50 emission, which still makes lead +2
    confirmatory) is therefore in the next index; its K7 value comes from its own `genTime`, never from the index.
  - The rehearsal tests a stamp written between the inventory and the writing of the index, a stamp written after the
    index, and a failed push.
- **Keys apart, without probabilities,** for the blind counter: `keys/nowcast_{wind,fog}.parquet`.
- **At the opening:** every stamp is verified; **every member of the batch** is verified against the blob of the commit of the index
  that lists it; a file listed in no index is not sealed evidence; the manifest chain is walked end to end; **reproduction audit:** the evaluator re-runs the artefact on 5 % of
  the emissions (chosen with seed 20261201) from their `inputs`; a difference > 1e-6 makes that emission
  "reconstructed". **Draw (E8-3):** the universe is the n emissions of the window whose manifest is in a verified
  index and has at least one valid stamp, ordered by slot key; the sample is
  `numpy.random.default_rng(20261201).choice(n, size=ceil(0.05 n), replace=False)`. If more than 5 % of the sampled
  emissions are reconstructed, the whole window is declared "not reproducible" and becomes descriptive. **A reconstructed emission is not sealed evidence (E8-3):** its cases leave the confirmatory
  contrasts and do not count towards a usable block; they are reported descriptively, with their number.

### 15.3 Order: rehearsal, freeze, day 0

1. **G1** (done 2026-12-07): written authorisation of the private destinations and of the two TSAs, which receive
   hashes only.
2. **7-day rehearsal** (T12b) with a provisional artefact and **everything real**: two TSAs, chain, daily index, push to
   an `ensayo/` branch of the own repository, reconciliation, RSS, swap and disk **with the other jobs running**,
   AWC ↔ IEM parity and latencies, and a stamp that arrives after the daily index and still makes a lead
   confirmatory (E8-3). It counts for nothing.
3. **Freeze** (G3).
4. **TAF protocol sealed** (P8 = yes at G1): `docs/taf_nowcast_protocol.md`.
5. **Day 0** = the first emission after 1-4.

### 15.4 Opening by calendar

- **46 weeks, one opening, no extension.** Not before day 322 + 6 h + 3 days, and with the IEM archive complete.
  "Complete" (E8-3) means that the IEM download, made once after those 3 days, covers every UTC day up to the last
  t_k of the window; a report still missing then is a missing label (section 2.1), never a reason to wait.
- **Window, anchor and blocks (E8-3).** Anchor = 00:00 UTC of the date of the t0 of day 0. The window holds the
  emissions with t0 from day 0 up to, not including, anchor + 322 days; block i (i = 0..45) is
  [anchor + 7i days, anchor + 7(i + 1) days) by t0 (block 0 starts at day 0).
- **Sealed emission (E8-3):** its manifest is in a verified index (section 15.2), it has at least one valid stamp,
  and it is not reconstructed.
- **Usable block:** ≥ 100 sealed emissions of 336. It decides only the reportability below (E8-3): the contrasts and
  the bootstrap use every sealed, eligible case that is confirmatory by K7, in all 46 blocks.
- **Reportable table:** meets section 3.2 on the sealed and eligible cases, and has ≥ 30 usable blocks of 46.
  Otherwise descriptive.
- **Families:** the principal H1-H6 with Holm. Secondary in BH: the 72 seals, S1, S2, S4, S9, S10 and the TAF.
  **E8-3:** this list is the closed window inventory. The "53 + 2" of section 13.4 is the test inventory plus the two
  TAF contrasts; S3, S5, S6, S7 and S11 are descriptive in the window, and S8 exists only in the test. The per-airport
  seals go to BH in the window (plan v4 §10, already decided) and to their two Holm families in the test (section
  13.3); the difference is intended.
- **Evidence key (plan v4 §10):** hash, provider version (IFS, GEFS and satellite: "MSG L2" or "without satellite"),
  event and scope.
- **Scoreboard closed** until the opening (P4).

### 15.5 TAF from 0 to 6 h (P8 = yes)

- **Own capture inside the emission:** one AWC request with the 12 airports at every emission, stored in `inputs`. The
  hourly capture of E-7 is not touched.
- **TAF of the case:** the one in force for the airport in the last capture with retrieval time ≤ `t_cut`. Without
  TAF, or NIL or CNL, the case has no TAF and is counted. AMD, COR and absences are tested.
- **Which capture that is (E8-3).** The emission runs from `t_cut`, so its own capture always completes after its
  `t_cut` and is never used by that emission: it is stored in `inputs` with its retrieval time (end of the response)
  and serves the **next** emission. The case therefore uses the capture of the previous emission, if its retrieval time
  is ≤ `t_cut` and at most 35 min before it; otherwise the case has no TAF (counted). The manifest seals the hash of the
  chosen response and its retrieval time. Limitation written: the TAF used can be up to about 30 min older than
  `t_cut`, and an AMD issued in that interval is not seen; this works against the TAF.
- **Conversion:** that of E-7 (base, FM and BECMG = 1; PROB30 = 0.3; PROB40 = 0.4; TEMPO = 0.5), applied to the 1 h
  window; a group counts if it is in force ≥ 30 min of the window.
- The TAF-derived probability and the hash of the text are sealed in the manifest.
- **Two secondaries in BH:** N\* - TAF per hazard. Details in `docs/taf_nowcast_protocol.md`, sealed before day 0.
- METAR TREND: noted for an amendment, not in v1.

### 15.6 Night coverage (P5)

- G0 publishes, with development METAR, the fraction of V800 hours falling between 22 and 08 local time per airport,
  and the minimum detectable effect with 100 %, 50 % and "daytime only" coverage.
- **P5 is decided at G3 with those numbers.** If it is A (only when the Mac is on), **the prospective fog is declared
  descriptive before day 0**, in writing.

## 16. Computation limits that bind the result

- At most 2 heavy jobs at once, with ≥ 1.5 GB of RAM and ≥ 2 GB of disk free.
- If in the rehearsal swap grows by more than 1 GB, the responsible job runs alone; if it still does not fit, it is
  fitted in Kaggle (data ≤ 2024 only). **Never subsampled silently.**

## 17. Satellite pilot and branch rule (plan 9.3, amendment E8-1)

- **Fixed sample:** 24 slots, the 15th of the odd months of 2023 and 2024, at 03:45 and 14:15.
- **Continuous batch:** 7 consecutive days of archive, 672 files; it measures sustained throughput with paging,
  limits, retries, cancellation and clean-up, from listing to features.
- **Geolocation with CLM itself:** in clear slots, each airport pixel is "land" and the surroundings of the coastal and
  Canarian airports have "water" where expected. All 12 airports; one failure stops T6b.
- **Product checks:** real grid and cadence of CTH; the GRIB library works on the Mac.
- **Live latency logger from day one (≥ 7 days):** section 4.3.
- **Projection:** worst sustained throughput of the batch x 1.2.

| Branch | Taken if |
|---|---|
| **L2 on the Mac** (default, E8-1) | projection ≤ 72 h of wall clock with 2 streams, and live p95 ≤ 90 s per emission |
| **Mixed** (E8-1) | the Mac projection exceeds 72 h: Kaggle extracts 2020-10-15 → 2024-12-31 and the Mac extracts 2025 onwards (custody; it never goes through Kaggle). Requires a new OK of the author, who enters the key in Kaggle himself. **It fits (E8-3)** if each part meets the existing thresholds: the Kaggle part ≤ 27 h with 3 Kaggle places, the Mac part (2025 onwards) ≤ 72 h with 2 streams, and live p95 ≤ 90 s per emission |
| **All in Kaggle** (rows of plan 9.3) | if not even the mixed branch fits: L2 extraction in Kaggle, **2025 onwards included**, only if ≤ 27 h with 3 Kaggle places and live p95 ≤ 90 s per emission (decided by the author before sealing, E8-3). Only public EUMETSAT L2 products are processed there: no labels, no METAR and no prediction of 2025 onwards goes to Kaggle; the features of 2025 onwards are written to a separate file that goes to custody without being inspected. Otherwise **without satellite**: S2 does not exist and the phase continues with METAR + daily |

- **Live extraction in every branch (author's decision, 2026-12-07; E8-3):** the live extraction always runs on the
  Mac and must meet p95 ≤ 90 s per emission in every satellite branch; if it does not, there is no satellite.
- **Kaggle ↔ Mac extraction parity (E8-3):** before a branch with Kaggle is taken, the 24 fixed pilot slots are
  extracted in both environments with the same `satellite.py` and the pinned dependencies. CLM classes must be
  identical and the continuous features equal to ≤ 1e-6; otherwise that branch is not taken.

The branch is recorded in the G0 annex and in `frozen_choices.json` before any fit.

## 18. Leakage and validity checks (plan 10) and gates (plan 12)

- Nothing of phase 8 opens the custody before G4; unreadable custody breaks no test.
- **One cut in the artefact (2025-01-01).** No table or mapping uses labels ≥ 2025 (test on the dates of the input
  rows).
- The 2025+ daily input comes from published files, without recomputing the 90-day correction.
- Fog A0 causal by season; what cannot be rebuilt, absent.
- Causal certificate and invariance proof; stress with doubled latencies.
- The window of lead +1 starts at t0 (SPECI test of section 4.6).
- COR excluded as predictors on both sides; labels with the last version; duplicates counted once.
- One reader from the raw text; AWC ↔ IEM parity ≤ 2 %.
- P with 5 back-off levels and 30 pairs; count per level published.
- D_B fitted only on out-of-sample B; absent D never filled.
- 15 % block masking; inventory balanced.
- Geolocation with CLM at the 12 airports.
- Canarian airports: shuffled labels and a one-year shift → the BSS falls to that of the reference.
- Phase-7 `code_sha256` hashes and `awr/receipts.py` unchanged; no phase-8 file under `phase7/prospective/`.
- Stamps validated before storage; retries on the same bytes; full chain; batch members against the commit blob.
- Nothing private in the site or the zip.

| Gate | What | Who |
|---|---|---|
| **G1** | Plan; the author's answers; authorisation of private destinations and TSAs (done 2026-12-07) | the author decides |
| **G0** | Counts (days and nights with event; COR, SPECI, duplicates); pilot and branch; `LAT_*` frozen; `feature_matrix.csv` and `daily_series.csv`; exposure register; night-coverage numbers; P levels; plan and protocol already sealed | Coordinator |
| **G2** | Per wave: tests, lint and notes | Coordinator |
| **G3** | Reproduction of the selection, inventory, leaks, hashes, **opening rehearsal on 2024**, **AWC ↔ IEM parity**, report of the 7-day rehearsal. **Freeze.** P5 decided | Independent reviewer, at most 2 passes |
| **G4** | Opening of the test (`--final`), launched by the coordinator with the author's authorisation | Coordinator and author |
| **G5** | The author sees the panel and confirms the labels. Nothing is published without this OK | Author |
| **G6** | Prospective opening by calendar (T18) | Coordinator |

The G3 reviewer looks, in order, for: an input after `t_cut`, or a label, reaching a feature; a table or mapping with
labels ≥ 2025; a P or D that gives the headline away; a fit outside the inventory; a stamp that does not protect the
lead it claims; a phase-7 file touched; private paths or credentials.

## 19. Amendments

- A default is changed only by a dated amendment, before the gate that consumes it. The P back-off is fixed: no rule
  of it changes after its level counts are seen.
- Scope additions (radar, the 10.8-3.9 µm channel, FCI, TREND, LVP, limited-area models) only by dated amendment
  before G0.
- The values fixed at G0 (see the header) are written in the dated G0 annex.
- **Confirmatory rules are frozen before the data they judge can be seen (E8-3):** those of the closed test at G3,
  before G4; those of the window before day 0. After that, a substantive change (eligibility, labels, references,
  contrasts, families, readings) applies only to future emissions, as a new evidence line with its own period and
  opening. **The line starts from a verifiable stamp, not from the date written in the amendment:** the SHA-256 of
  the amendment and of its confirmatory inventory are stamped by the two TSAs and pushed to `awr-receipts-nowcast`; the
  line covers only emissions whose `t_cut` is later than the `genTime` of the first valid stamp of that pair. A re-analysis of emissions already issued or of the opened test under a changed
  rule is descriptive and labelled so, never confirmatory.

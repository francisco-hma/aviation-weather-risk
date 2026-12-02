# Phase 7 protocol (frozen design): the closed 2025+ test of the Spanish airports, surface path

**Version:** `phase7-airports-protocol-v2 (2026-12-02)`. Written after the G3 review of the first freeze and
before any opening; required by plan v4, section 8.1 (`awr-notes/mejoras-dirigidas-plan-v4.md`, outside the
repo). Its SHA-256 is pinned in `results/phase7/frozen_choices.json` (`protocol`), with every code module, artefact,
reference table, the contrast inventory and the input files. `scripts/phase7_open_test.py --final` checks all
of them before it reserves the opening or reads any label.

**Status:** frozen, not opened. Nothing of 2025 or later of the ten new airports has been read for a value: their
METAR and ensemble files from 2025-01-01 are in custody (`results/phase7/custody_manifest.json`); development
code reads only the allow-list (`awr.custody.DevReader`). One opening attempt was annulled before its seal, with no
label read (section 6).

## 1. What is opened, once

- **Cases.** Every case whose four times (initialisation, availability, valid time, end of the observation
  window) fall in 2025-01-01 00 UTC .. 2026-11-30 23:59 UTC (`awr.custody.assign_tramo == "test"`; a case that
  straddles either limit is purged). 100 seven-day blocks.
- **Wind** (10 airports: LEBL, LEPA, LEAL, GCLP, GCTS, GCXO, LEVC, LEZL, LEBB, LEIB). Runs at 00 UTC, leads 9-72 h
  every 3 h. Headline event: the effective event of each airport (E4, `results/phase7/g0/event_assignment.csv`;
  `main`). Secondary events: the common indicator 20/10 at the ten airports (`common_20_10`; at the seven airports
  whose effective event is the 20/10 it is the same series as `main`, written twice), 15/10, LEBL night
  configuration (`night`) and LEIB mean-wind tail-wind (`nogust`).
- **Fog** (9 airports: the ten minus LEZL, which is descriptive). Morning issue 07:40 UTC of run day R, night N1
  (00-12 UTC of R + 1). Headline event V800; secondary V1500.
- **Arms.** A0 = the frozen headline of the phase (wind: phase-1 IFS + GEFS pooled, "procedimiento congelado con
  adaptación causal de 90 días", and its sensitivity without correction; fog: L1 of phase 3, fold S2024, with the
  airport adapter). B = the global model G chosen by M3 (wind V5; fog N7 = equal mean of N5 and N6) with the airport
  option (G at every airport). The star (V1 / N1), A1 (fog: N1). C and P = frozen references of the cut
  2025-01-01 (`awr.frozen_refs`). Each arm is pinned by its inference hash or file SHA-256 in the freeze.

## 2. Families, headlines and secondary contrasts

Closed inventory: `awr/data/phase7_contrasts.json` (`awr.contrasts`), SHA-256 in the freeze. Fixed sizes; a
contrast without a p-value enters with p = 1; no p-value outside the inventory.

| Family | Size | Correction | Contrasts |
|---|---|---|---|
| Principal | 4 | Holm 5 % | wind and fog x {transfer: mean BSS of A0 vs C; improvement: mean of BSS(B) - BSS(A0)} |
| Wind seals | 30 | Holm 5 % | 10 airports x {A0 - C, B - C, B - A0}, Brier difference |
| Fog seals | 27 | Holm 5 % | 9 airports x {A0 - C, B - C, B - A0}, Brier difference |
| Secondary | 72 | BH q = 0.05 | S1-S8 of plan 8.3 |

**Headlines:** the four principal contrasts, with the denominators "k de 10" and "k de 9" reportable airports.

## 3. Seal rules

- **Bootstrap** (`awr.significance`): 7-day blocks by initialisation date anchored at 2025-01-01 00 UTC, ONE weight
  matrix for all airports, 10 000 resamples, `numpy.random.default_rng(20261201)`, population fixed on the full
  sample, per-block sums precomputed. 14-day blocks are the mandatory sensitivity: a different verdict adds the
  note "sensible a la longitud de bloque", the seal follows the 7-day block.
- **p-value:** `p = min(1, (2 min(n- + n0, n+ + n0) + 1) / (B + 1))`; ties and undefined resamples count in both
  tails; p = 1 for a contrast that is not defined.
- **Reading:** "demostrado" (corrected p <= 0.05, estimate on the good side), "peor" (bad side), "no demostrado"
  otherwise. The 95 % interval is published as "nominal, sin corregir".
- **Minimum sample per cell (plan 4.5):** >= 20 distinct valid hours (nights) with event and >= 20 without, >= 30
  seven-day blocks, >= 10 weeks with event and >= 10 without; otherwise "n/r", p = 1. A mean is over the
  reportable airports, fixed before the bootstrap.
- **"no aplica" (declared before the opening, `not_applicable` in the freeze), p = 1, never shown as "n/r":**
  S5 B - A0 on 20/10 and 15/10 (B and the star are fitted on the effective event only); S8 fog V1500 B - A0 (B, star
  and A1 predict V800 N1 only); S6 fog night N2, both A0 - C and B - A0 (no arm is predicted on night N2 in this
  freeze); S4 fog X-I4-hgb - C and B - X-I4-hgb (no artefact).

## 4. What is served (plan 8.5)

B is served at an airport only if B - C and B - A0 are "demostrado" and BSS(B) - BSS(A0) >= 0.01 (point
estimate). Otherwise A0 is served and B is shown as a candidate. In fog, B - X-I4-hgb does not decide.

## 5. Opening procedure (`scripts/phase7_open_test.py`)

1. `guard`: every pin of the freeze holds on the bytes on disk; then the input check (`awr.m4_entry.check_inputs`):
   every ensemble month and METAR file the predictor will open, per airport, hazard, model and month, resolves to
   the allow-list, a custody entry or a closed-phase file left in place, and the file exists. Names, manifests and
   `stat` only; nothing is read. A missing input refuses the opening before the reservation.
2. Reservation: `test_opened.json` created with `O_CREAT | O_EXCL`, naming the SHA-256 of the freeze; it is the
   opening order of `awr.custody`.
3. Prediction (`awr.m4_entry.predict`): keys and probabilities, no label; `obs_time_max_<arm>` and
   `avail_assumed_<arm>` (A0's 90-day factor, B's METAR inputs, P's state) are stored per case and checked against
   the case availability (init + 07:40). Sealed by SHA-256 in `test_opened.json`.
4. **Amendment E-1:** before any label, the Kaggle copies of GEFS 2026-06..2026-11 in
   `$AWR_DATA_DIR/phase7/quarantine_pull/` are compared with the custodied Mac copies (column equality, keys, maximum
   absolute difference per variable); the table `results/phase7/test/e1_quarantine_gefs.csv` is published as a
   deviation. If a used variable differs by more than 1e-6, a prediction with the Kaggle copies is sealed too and
   scored as a sensitivity (`test/sensitivity_kaggle_gefs/`).
   The test reader opens custody files and the closed-phase files that M1 left in place with rows on or after the
   cut (today the 46 months `ens_fog/{ifs,gefs}/LEZL/2025-01 .. 2026-11`, pinned by phase 3), only with the opening
   order and each against the SHA-256 the custody manifest recorded for it (the manifest is pinned in the freeze).
   A requested month that does not resolve is an error, never a silent drop of cases.
5. Labels (`awr.m4_entry.labels`) for the sealed keys only; scoring from the sealed parquet only.
6. A technical failure before the seal annuls the reservation with a record (`test_reservations_annulled.json`);
   after the seal, `--resume REASON` re-checks the hashes and the seal, logs the resumption and re-scores without
   predicting again. A second opening is refused; a protocol failure found afterwards needs its own amendment
   ("segunda apertura", plan 8.1).

## 6. Declared deviations

- **(a) Fog A0 in validation.** The fog A0 used in the 2023-2024 validation (M3 comparison and the MDE) is the fold
  S2024 for every origin (the plan asked S2022 / S2023). It favours A0 in development, so the selection gains of B
  over A0 in fog are understated; it does not affect the test, where S2024 is the frozen A0.
- **(b) Old fog airports.** The seven phase-3 fog source airports used in the M3 training (LEMD, LEMG, LEDA, LEVD,
  LEJR, LEZG, LEGR) were read by `awr.m3_fog.LegacySource` with a < 2025 filter at reading time, not through
  `DevReader`. Their 2025+ data are not closed data of this test (LEMD and LEMG were scored in phase 3; the others
  are training airports). The 721 files read are pinned by SHA-256 in the freeze (`files`,
  `m3_legacy_fog_inputs`).
- **E-1.** See section 5, step 4.
- **Annulled opening attempt (2026-12-02 02:28 UTC, freeze `b4f0a48a...`).** The predictor stopped before the seal
  at the eighth wind airport, LEZL (`ValueError: No objects to concatenate` in the ens_fog means): the reader looked
  for the 2025+ `ens_fog/{ifs,gefs}/LEZL` months only in the allow-list and the custody, but M1 had left them in
  place because phase 3 pins them. The reservation was annulled with its record
  (`results/phase7/test_reservations_annulled.json`); no `test_opened.json` remained, no prediction was sealed and
  no label was read. Fix: the reader resolves the files left in place (opening order + recorded SHA-256), the guard
  checks the existence of every input before reserving, and a missing month is an error. Checked for the other
  cases: LEZL wind ensemble months are in custody; its METAR is the split `metar_ext/LEZL.parquet` (the pinned
  `metar/LEZL.parquet` is not an input); AIFS is not an input of any arm. The freeze was renewed with this reason
  (`previous_freeze`) and records the annulment (`annulled_reservations`).
- **S eligibility in M3.** Option S is eligible when its training minimums hold at the origins 2023, 2024 and the
  test refit; the plan says "every origin" (2022 too). Counting 2022, LEAL, GCXO and LEZL would not be eligible in
  wind; none of them passes the filter, so no choice changes (`selection_wind.json`,
  `s_eligible_if_2022_origin_counted`).
- **Night N2 and X-I4-hgb** are not predicted in this freeze (section 3).
- **Data not seen.** The quarantine copies and the custody have not been read; the rehearsal of the entry points
  (`--rehearse`) runs on 2024 learning data through `DevReader` only.

## 7. Minimum detectable effect (plan 9.1)

`results/phase7/m4/mde.csv`, from the 2023-2024 validation predictions: SE of the 8.2 bootstrap (anchor
2023-01-01) scaled to the number of blocks, alpha = 0.05 / family size, power 0.8. Written beforehand: the two
principal improvement contrasts have power with the 100 blocks of the test and not with the 46 of a prospective
window; most per-airport B - A0 seals are "sin potencia" and several are below the minimum sample on validation.
These are planning figures, not results.

## 8. Airports and their limitation

LEMD, LEMG (prospective only), LEBL, LEPA, LEAL, GCLP, GCTS, GCXO, LEVC, LEZL, LEBB, LEIB. The list is not exactly
the Aena 2025 top 12: Lanzarote (GCRR, 11th) is not in it and Bilbao (LEBB, 13th) is; the frozen list is kept and
published as "12 de los 14 primeros" (amendment E-2; `docs/sources_phase7_airports.md`, section 1).

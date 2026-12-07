# Amendment A3 to the phase 8 nowcasting protocol (2026-12-07)

Amends section 17 of `docs/nowcast_protocol.md` as sealed on 2026-12-07, which stays byte for byte unchanged, and the
matching conditions of the approved plan. Amendments A1 and A2 stay unchanged. It is a dated amendment under section
19. Decided by the author.

**State of the evidence when it was decided.** No phase-8 nowcasting model and no reference mapping had been fitted,
no phase-8 prediction had been scored and no label of 2025 or later had been read by phase-8 code. The first sessions
of the Kaggle extraction (2020-10-15 → 2024-12-31) were running: none had finished, no log or output of them had been
read and the total duration of that extraction was not known. The Mac extraction of the custody period was running;
its rate up to 2026-12-07T22:26Z with 2 streams (6,441 of 33,552 slots in 7.4 h) projected 38.5 h. The live rehearsal
was running; its emissions are not scored.

## A3.1 Time ceiling of the extraction in Kaggle: 72 h instead of 27 h

Wherever section 17 or the plan limit an extraction in Kaggle to 27 h with 3 Kaggle places (the rows "Mixed" and "All
in Kaggle"), the limit is now **72 h with 3 Kaggle places**. The hours are the sum of the durations of the sessions of
the slowest of the three places; time between sessions does not count.

**Why.** The ceiling is a limit of logistics, not a condition of validity: the values extracted do not depend on how
long the extraction takes. It is raised to the ceiling that the Mac part already has, before the duration of the
Kaggle extraction is known, so that the choice cannot depend on it.

## A3.2 What does not change

- The Kaggle ↔ Mac extraction parity on the 24 fixed pilot slots, with identical CLM classes and continuous features
  equal to ≤ 1e-6.
- The live p95 ≤ 90 s per emission, and the Mac part ≤ 72 h with 2 streams.
- The order and the other conditions of the branches, including "without satellite" when they are not met.
- The 3 Kaggle places, the period each of them extracts, and the separation of custody: in the mixed branch nothing of
  2025 onwards goes through Kaggle, and in no branch do labels, METAR or predictions of 2025 onwards.
- The record of the branch in the G0 annex and in `frozen_choices.json` before any fit.
- No event, feature, model, comparison or threshold of evaluation.

The number of parallel downloads inside a Kaggle session and the network time-outs are settings of transport that the
protocol does not fix; they may change without changing any extracted value.

**How this amendment is sealed.** In the receipts repository, `amendments/A3/manifest.json` records the SHA-256 of
this file and of the pre-registration, A1 and A2 manifests. Its stamps are `stamps/digicert/amendment_A3.tsr` and
`stamps/sectigo/amendment_A3.tsr`, verified under A2.2 and pushed before any of the running Kaggle sessions finishes.
G3 requires both to verify, and a branch that relies on this amendment is recorded in the G0 annex only if they do.

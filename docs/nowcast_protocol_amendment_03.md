# Amendment A3 to the phase 8 nowcasting protocol (2026-12-07)

Amends section 17 of `docs/nowcast_protocol.md` as sealed on 2026-12-07, which stays byte for byte unchanged, and the
matching conditions of the approved plan. Amendments A1 and A2 stay unchanged. It is a dated amendment under section
19. Decided by the author on 2026-12-07 at about 22:45 UTC.

**State of the evidence when it was decided.** No phase-8 nowcasting model and no reference mapping had been fitted,
no phase-8 prediction had been scored and no label of 2025 or later had been read by phase-8 code. The first three
sessions of the Kaggle extraction (2020-10-15 → 2024-12-31), started at 16:08 UTC with a length of 11 h, were running.
Only their run status had been consulted: no log, output or progress figure of them had been read, and their rate in
Kaggle was not known. Known from the Mac: its extraction of the custody period had saved 6,441 of 33,552 slots in
7.4 h with 2 streams (up to 22:26 UTC), which extrapolates linearly to 38.5 h; **at that rate one of the three Kaggle
places (24,624 slots) would take about 28 h, above the old ceiling.** The author had asked for more parallel downloads
in the next Kaggle sessions. The live rehearsal was running; its emissions are not scored.

## A3.1 Time ceiling of the extraction in Kaggle: 72 h instead of 27 h

Wherever an extraction in Kaggle is limited to 27 h with 3 Kaggle places (section 17: the rows "Mixed" and "All in
Kaggle"; plan: the row "L2 en Kaggle" of 9.3 and the list of pilot thresholds), the limit is now **72 h with 3 Kaggle
places**, and the G0 annex applies it. The hours are the largest, over the three places, of the sum of the durations of
all the extraction sessions of that place, from start to end as Kaggle records them, failed, cancelled or repeated
sessions included; the time between sessions and the sessions of the parity check do not count.

**Why.** The ceiling is a limit of logistics, not a condition of validity: the values extracted do not depend on how
long the extraction takes. It is raised to the number of hours the Mac part already has (there counted as wall clock),
before any Kaggle session has finished, and it does not depend on the duration that will be measured. The estimate from
the Mac rate given above was known when it was decided.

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
protocol does not fix; they may change between sessions. The commit of every version of the extraction code used by a
Kaggle session is recorded, and all of them must have the same decoding and cropping code and the same versions of the
decoding dependencies as the code whose parity is checked.

**How this amendment is sealed.** In the receipts repository, `amendments/A3/manifest.json` records the SHA-256 of
this file and of the pre-registration, A1 and A2 manifests. Its stamps are `stamps/digicert/amendment_A3.tsr` and
`stamps/sectigo/amendment_A3.tsr`, verified under A2.2 and pushed. Both `genTime`s and the push must be earlier than
the end, as Kaggle records it, of the first extraction session to finish. The time of the push is that of the GitHub
activity event of the receipts repository, kept with the remote commit SHA that holds the manifest and both stamps, as
section 15.2 does for the daily index. The G0 annex records those UTC times and that event. If this cannot be shown,
this amendment does not apply and the limit stays at 27 h. G3 requires both stamps to verify.

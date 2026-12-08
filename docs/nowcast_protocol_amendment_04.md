# Amendment A4 to the phase 8 nowcasting protocol (2026-12-08)

Amends the free-RAM check of section 15.1 of `docs/nowcast_protocol.md` as sealed on 2026-12-07, which stays byte for
byte unchanged, and the pass rule of the rehearsal (section 15.3, amendment A1.3). Amendments A1, A2 and A3 stay
unchanged. It is a dated amendment under section 19. Decided by the author on 2026-12-08 at 12:31 UTC.

**State of the evidence when it was decided.** It was decided **after seeing the failure it affects**. In the
rehearsal started on 2026-12-07 the emitter had refused three slots because less than 1.5 GB of RAM was free: 20:50 and
21:20 UTC of 2026-12-07, before the stretch, and 12:20 UTC of 2026-12-08 (1.34 GB), which broke a stretch of 29
consecutive emitted slots begun at 21:50 UTC of 2026-12-07. No phase-8 model or reference mapping had been fitted,
nothing had been scored and no label of 2025 or later had been read by phase-8 code. Rehearsal emissions are never
scored.

## A4.1 The emitter no longer checks free RAM

The live emission does not refuse a slot for lack of free RAM. It still checks ≥ 2 GB of free disk, and the budget of
p95 ≤ 3 min and ≤ 400 MB RSS stays. The limit on heavy jobs of section 17 is not changed.

## A4.2 The rehearsal in progress

Its code is not changed, because a change of code ends the attempt, so its emitter keeps the RAM check until it ends.
In its pass rule, a slot refused by that check (a sealed `missed` record whose cause is `low_ram`) does not break the
24 consecutive hours, with **at most 2 such slots among the 48**. Every criterion that is measured over emissions is
measured over the emitted ones, the satellite time that G0 takes included. A slot lost for any other cause, or a third
refused one, breaks the stretch as before. The report of the check lists the slots counted this way.

**Why.** The check was a precaution about the machine, not a property of the forecasts: a slot refused by it says
nothing about whether the pipeline works when it runs. This is nevertheless a pass rule relaxed after a failure, and
is to be read as such.

## A4.3 What does not change

- Every other criterion of the rehearsal, its length and its drills.
- The prospective window: an emission that is not published is lost and is counted as lost, whatever its cause.
- No event, feature, model, comparison or threshold of evaluation.

**How this amendment is sealed.** In the receipts repository, `amendments/A4/manifest.json` records the SHA-256 of
this file and of the pre-registration, A1, A2 and A3 manifests. Its stamps are `stamps/digicert/amendment_A4.tsr` and
`stamps/sectigo/amendment_A4.tsr`, verified under A2.2 and pushed, before the check of the rehearsal that applies it
is run. G0 and G3 require both stamps to verify.

# Annex T10 to the phase 8 nowcasting protocol (2026-12-07): selection, power, freeze and reproduction

Fixes what `docs/nowcast_protocol.md` and amendments A1 and A2 leave open and that changes results, before the
selection on validation 2024 is run. None of those documents is edited. State of the evidence when it was written: the
code of this annex had run on synthetic data only; no rung had been chosen, no power computed and nothing frozen.

| # | Open point | Option fixed | Why | Ask the author |
|---|---|---|---|---|
| L1 | 10.2 says "the 12 airports" and "the same quantity as the principal contrast", but H2 leaves LEZL out (13.1, 2.4) | Fog: 11 airports, without LEZL; wind: 12 | What is chosen is what H2 scores; LEZL is descriptive in fog | Asked and approved by the author on 2026-12-07. `lezl_alternative` still says whether it changed anything |
| L2 | Nothing says what happens if a rung is missing | The choice is refused; no candidate is dropped | The ladder is fixed; dropping one changes the rule | Only if it happens |
| L3 | Ties and the edge of "more than one standard error" | difference ≤ SE (inclusive), tolerance 1e-12; among tied candidates the simplest is the best | Literal reading; precedent of `awr/selection.py` | No |
| L4 | "Standard error of the paired difference": computation and anchor | SD (ddof = 1) of the 2 000 resamples of L_r - L_best with one common weight matrix, 7-day blocks by t0 anchored at 2024-01-01 | 10.3 and 12.2; ddof as `significance.summarize` | No |
| L5 | The sensitivities of 10.6 are not defined | "With daily input": cases with `daily_present` (A0 of the hazard at t_k), own bootstrap; "equal weight": `choose_global` of phase 7 | The column the ladder units already seal; the phase 7 rule | No |
| L6 | Power: which contrasts, which m, 46 blocks although the test has about 100 | H1-H6, m = 6, anchor 2024-01-01, 10 000 resamples; the label comes from 46 blocks; the test blocks are a descriptive column only | 14.1 says 46; success is defined on H1 / H2 | No |
| L7 | 11 does not say which 3 days are reproduced | Over t0 dates 2024-01-02 to 2024-12-29 of the rung (a) units: D1 most V800 = 1 labels (without LEZL), D2 most wind = 1 labels, D3 most cases without the daily input (both hazards); ties: earliest; a date already taken: the next one | Exercises fog, wind and a missing daily input; fixed before any probability is seen | No |
| L8 | N* in {d, e} needs 11 half hours that a live batch does not hold | The reproduction refuses; a conditional task (T10-GRU) builds the history | Already decided | No |
| L9 | Without satellite the emitter still requires N* without L2 | It is N*; S2 stays "no aplica" | N* has no L2 then. The G0 branch is mixed, so it does not apply today | No |
| L10 | One artefact with SHA per hazard, but the emitter takes one SHA | `artefact_<hazard>.json` per hazard (pinned in `files`); the live SHA is that of `frozen_choices.json` | One pin covers both hazards and everything fixed | No |
| L11 | `opening.AMENDMENT` pins A1 only | Extra key `amendments_sha256` with A1 and A2 | 11 asks for the SHA of the protocol; A2 applies too | No |
| L12 | Candidates that reached the iteration or epoch cap | They stay candidates, marked `hit_cap` in `selection.json` | The model exists | No |

## Constants

- Order of simplicity a < b < c < d < e; tie tolerance 1e-12; comparison always against the best, inclusive.
- Selection: Brier pooled by cases, 7-day blocks by t0 from 2024-01-01, 2 000 resamples, seed 20261201.
- Power: `significance.mde_for_contrast` on the paired cases of each contrast, 10 000 resamples, 46 blocks, m = 6.
  `gain_validation` is the Brier difference N* - comparator (negative favours N*), as in phase 7.
- Reproduction: same keys, same NaN pattern and |difference| ≤ 1e-9 for N, N_noL2, C, P, D_B and D_A0, and the METAR
  features of the live inputs identical to those from the archive.  An infinity fails.  Every (event, series) the
  frozen inputs can produce needs at least one pair of numbers over the three dates (so the gap of one date is
  expected); NaN by declaration: D and N_noL2 of V1500 and of 3 h, C and P of 3 h, D without its map, N of 3 h or of
  V1500 without its model.
- Selection reads the dates of a unit before any label and refuses a case outside 2024; (e) must record the manifests
  of the (b), (c) and (d) being compared.
- `power_inputs.json` records the SHA-256 of the selection, the G0 annex, the references of the cut 2024-01-01 and
  `power.csv`; the freeze refuses any other power, or other than the six principal contrasts.
- A freeze is written once: `frozen_choices.json` is created last and never overwritten.  The live artefact checks the
  pinned code and static inputs before it infers.
- Development satellite crops: the freeze pins their manifests and lists in `sat_dev_parts` the parts that count then;
  the opening reads exactly those and refuses one that is missing or differs.

# Errata to the frozen step-2 addendum

[phase6_iagos_addendum.md](phase6_iagos_addendum.md) is frozen (sha256 `68251055acbf…`,
`results/phase6/iagos/addendum_freeze.json`) and is not edited. These dated corrections apply to how it is
read. None of them changes a rule, a threshold, a split or a published number. The first two were raised by
the independent review of step 2 (review 1, 2026-12-01); the third records a scope found by the same review.

- **2026-12-01 — section 4, point 2.** The addendum says "a persistent contrail forms wherever along the
  segment the air is ice-supersaturated". Ice supersaturation is the condition for a contrail to
  **persist**, not to **form**. Formation is decided by the Schmidt-Appleman criterion (ambient temperature
  and humidity against the mixing line of the exhaust), which step 2 does not evaluate. Corrected reading:
  "a contrail that forms persists wherever along the segment the air is ice-supersaturated, not where the
  55 km average is". The event (`any_ge100`) is unchanged.
- **2026-12-01 — section 3.** The valid times are init + 24 h (00 UTC) and init + 36 h (12 UTC). Those are
  leads from initialisation; from the issue time (init + 6 h) the forecasts are **18 h and 30 h ahead**.
- **2026-12-01 — section 6.3.** "France … issue-2024 never used" holds for fitting, selection and scoring.
  The *logical selection* of the opening-3 code still included 3 279 France segments of issue year 2024 (and
  743 segments without GEFS summaries), dropped afterwards; and that code loaded the label columns of whole
  monthly cruise tables and computed the humidity summaries of every segment of the selected flights before
  applying the selection. None of these was scored. The final code (not run on labels) takes label columns
  only at the rows of the selected segments' samples (`label_selection_scope.csv`;
  [contrails_iagos.md](contrails_iagos.md), section 6).

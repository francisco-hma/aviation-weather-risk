# Project rules (phase 8 and v2.0)

## Amendment or changelog (from 2026-12-08)

Before opening an amendment, ask: can this change alter any number of the result?

- **Yes** → formal dated amendment, as until now. Examples: which data or cases enter, metrics, training or test
  periods, event thresholds, models compared, references, exclusion rules.
- **No** → no amendment and no review round. One dated line in `docs/CHANGELOG-ops.md` saying what changes and why.
  Examples: RAM, retries, download times and speed, Kaggle limits, logs, child processes, things only shown in the
  panel.

When in doubt it is operational, unless it touches data, metrics or models. A limit (RAM, Kaggle hours, download time)
that would force different data, models or seeds is a **yes**. Amendments A1 to A4 are not rewritten.

# Operational changes

Changes that cannot alter any number of the result (rule in `AGENTS.md`). One dated line each: what and why.

- 2026-12-08: until 21:12Z the custody download is paused around each rehearsal emission if free RAM is under 2.0 GB; why: two slots were already refused for low RAM and the rehearsal tolerates no third.
- 2026-12-08 20:17Z: rehearsal restarted as attempt 20261208 on commit 47a4b11 (no RAM check); why: a third slot refused for low RAM broke the stretch of attempt 20261207.
- 2026-12-08: last retry of the two mixed-platform development slots run with the free-RAM wait of the extraction set to 0; why: the run waited for RAM instead of asking.
- 2026-12-08, by the author's decision: references, base table and ladder fits start before G0 closes, with a provisional stand-in of the annex (branch mixed); why: not to wait for the rehearsal check. If G0 closes with another branch or slot grid, those fits are discarded and repeated.
- 2026-12-08: `refs.daily_at_cases` keeps the fit-cut columns in UTC when an airport has no daily value of a series; why: the first reference fit stopped with a date type error before writing anything. Rows of the other airports are unchanged (LEBL, D_B wind: 139998 before and after).
- 2026-12-09: rung (d) (GRU, private Kaggle kernels without secrets, private dataset awr-gru-dev of 2012-2024) starts before G0 closes, under the same condition as the other ladder fits: it is discarded and repeated if G0 closes with another branch or slot grid.
- 2026-12-09, by the author's decision: G0 reads the live satellite p95 over the 24 emissions measured so far (`phase8_sat_branch.py --live-min-emissions 24`, recorded in `sat_branch.json`) instead of waiting for the 48 of the stretch; why: slot 20261209T0850 was lost to a name-resolution failure of the machine and no amendment excuses it, so a clean stretch from 20261209T0920 runs on for G3. The default reading (48 emissions) is unchanged.
- 2026-12-09: the live emitter builds the 11 earlier half hours that rung (d) reads (inputs v3, METAR request 13 h, satellite of earlier steps from the local cache only); an airport with a missing step has no (d)/(e) in that emission; why: fog N* = (e) could not emit live. No fitted model or result changes.
- 2026-12-09: the reproduction (`replay.reproduce`) no longer refuses when N* is (d) or (e): the historical side leaves an emission without its 11 earlier half hours with no (d)/(e) (null, never a fill), as the live emitter does; why: the check had to run with the GRU rungs. No fitted model or result changes.

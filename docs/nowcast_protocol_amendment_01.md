# Amendment A1 to the phase 8 nowcasting protocol (2026-12-07)

Amends `docs/nowcast_protocol.md` as sealed on 2026-12-07 (DigiCert genTime 15:08:43 UTC), which stays byte for byte
unchanged, and the matching conditions of the approved plan. It is a dated amendment under section 19: both changes
are made before the gate that consumes them (G0). Decided by the author.

**State of the evidence when it was decided.** No phase-8 model or mapping had been fitted, no phase-8 prediction had
been scored, and no label of 2025 or later had been read by phase-8 code. The only information used is the latency
measured so far by the two loggers:

- METAR (since 2026-12-03): 99th percentile 4.5 min, maximum 5.1 min, against a default of 10 min.
- Satellite (since 2026-12-07 13:43 UTC): 12 pairs observed, maximum 2.35 min, against a default of 20 min.

## A1.1 Latencies fixed at their defaults

`LAT_METAR` = **10 min** and `LAT_SAT` = **20 min**.

This replaces, in sections 4.2 and 4.3 and in the plan, the rule `max(default; measured 99th percentile)`, the minimum
of 7 measured days before G0, and the whole procedure for deciding when a value can be frozen (covered days, low and
high percentiles, fallback, day 14, day 28, and "the source is not available" for lack of covered days). G0 does not
wait for either logger. The grid of satellite slots of section 4.4 follows from `LAT_SAT` = 20 min.

- Both loggers keep running until G0. The G0 annex reports what they measured, over how many days, and the share of
  reports and slots later than the fixed value. These figures change no value.
- Causality is unchanged. Live, a report counts only if its `receiptTime` is ≤ `t_cut`, and a pair only if it was
  published by `t_cut` and fully downloaded before t0 (section 4.2); a late pair gives `sat_missing` and no older
  pair is used (section 4.4). A fixed value that turned out too small would cost missing inputs live, never
  information from after `t_cut`.
- **Stated limitation:** the two values rest on a few days of measurement. If live inputs are later more often late
  than the archive assumes, the archive is optimistic about their availability; the share of live emissions with a
  missing input is published with the results.
- Unchanged: the satellite branch conditions of section 17 (including p95 ≤ 90 s per emission live), the comparison of
  archive and live pairs, the descriptive stress with doubled latencies, and the 7-day rehearsal.

## A1.2 One stamp suffices for the pre-registration

freetsa.org rejected every request on 2026-12-07. The seal of the pre-registration (section 1, "Sealing") and the seal
of this amendment are valid with a **verified DigiCert stamp**. A freetsa stamp is added when that authority answers,
recorded as late with its own genTime; its absence does not block G0 or any fit.

This does not change the stamping of emissions or of the daily index (section 15.2), nor the two stamps required for a
change made after the data it judges can be seen (section 19).

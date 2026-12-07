# Amendment A1 to the phase 8 nowcasting protocol (2026-12-07)

Amends `docs/nowcast_protocol.md` as sealed on 2026-12-07 (DigiCert genTime 15:08:43 UTC), which stays byte for byte
unchanged, and the matching conditions of the approved plan. It is a dated amendment under section 19: both changes
are made before the gate that consumes them (G0). Decided by the author.

**State of the evidence when it was decided.** No phase-8 nowcasting model and no reference mapping had been fitted,
no phase-8 prediction had been scored, and no label of 2025 or later had been read by phase-8 code. As the protocol
header already records, development-only measurements existed, including the causal fog A0 series (seasonal refits of
an earlier-phase model on data up to 2024, with its reproduction check). The latency measured so far, which is what
motivated this amendment:

- METAR (loggers' days 2026-12-02 to 2026-12-07; 1,475 non-COR reports, `receiptTime` minus observation time):
  99th percentile 6.2 min, maximum 15.2 min, against a default of 10 min.
- Satellite (since 2026-12-07 13:43 UTC, read at 16:42 UTC): 12 pairs observed, maximum 2.35 min, against a default of
  20 min.

## A1.1 Latencies fixed at their defaults

`LAT_METAR` = **10 min** and `LAT_SAT` = **20 min**.

This replaces, in sections 4.2 and 4.3 and in the plan, the rule `max(default; measured 99th percentile)`, the minimum
of 7 measured days before G0, and the whole procedure for deciding when a value can be frozen (covered days, low and
high percentiles, fallback, day 14, day 28, and "the source is not available" for lack of covered days). The same
7-day minimum is removed where section 17 and task T3 of the plan repeat it. G0 does not wait for either logger. The
grid of satellite slots of section 4.4 follows from `LAT_SAT` = 20 min.

- The G0 annex states exactly these two values. A fit with any other value is refused; the doubled latencies of the
  descriptive stress (section 4.6) are the only other values used, and only there.
- Both loggers keep running until G0. The G0 annex reports what they measured, over how many days, and the share of
  reports and slots later than the fixed value. These figures change no value.
- Causality is unchanged. Live, a report counts only if its `receiptTime` is ≤ `t_cut`, and a pair only if it was
  published by `t_cut` and fully downloaded before t0 (section 4.2); a late pair gives `sat_missing` and no older
  pair is used (section 4.4). A fixed value that turned out too small would cost missing inputs live, never
  information from after `t_cut` in a live emission.
- **Stated limitation:** the two values rest on a few days of measurement, and some reports arrive later than 10 min
  (the maximum above). The archive treats them as available, so it is slightly optimistic about availability; the
  share of live emissions with a missing input is published with the results.
- Unchanged: the satellite branch conditions of section 17 (including p95 ≤ 90 s per emission live), the descriptive
  stress, and the 7-day rehearsal. The comparison of 48 archive and live slots (section 4.8) decides only a stated
  limitation: it is recorded in a dated annex before G3, and G0 does not wait for it.

## A1.2 One stamp suffices before G0

freetsa.org rejected every request on 2026-12-07. The seal of the pre-registration (section 1, "Sealing") and the seal
of this amendment are valid with a **verified DigiCert stamp**. A freetsa stamp is added when that authority answers,
recorded as late with its own genTime; its absence does not block G0 or any fit.

**How this amendment is sealed.** In the receipts repository, `amendments/A1/manifest.json` holds the SHA-256 of this
file and of the pre-registration manifest (`preregistration/manifest.json`); its DigiCert stamp is
`stamps/digicert/amendment_A1.tsr`, pushed before G0. A fit requires both DigiCert stamps to verify: that of the
pre-registration and that of this amendment.

This does not change the stamping of emissions or of the daily index (section 15.2), nor the two stamps required for a
change made after the data it judges can be seen (section 19).

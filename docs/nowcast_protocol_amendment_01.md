# Amendment A1 to the phase 8 nowcasting protocol (2026-12-07)

Amends `docs/nowcast_protocol.md` as sealed on 2026-12-07 (DigiCert genTime 15:08:43 UTC), which stays byte for byte
unchanged, and the matching conditions of the approved plan. It is a dated amendment under section 19: its three
changes are made before the gates that consume them (G0 and G3). Decided by the author.

**State of the evidence when it was decided.** No phase-8 nowcasting model and no reference mapping had been fitted,
no phase-8 prediction had been scored, and no label of 2025 or later had been read by phase-8 code. As the protocol
header already records, development-only measurements existed, including the causal fog A0 series (seasonal refits of
an earlier-phase model on data up to 2024, with its reproduction check). The latency measured so far, which is what
motivated A1.1:

- METAR (loggers' days 2026-12-02 to 2026-12-07; 1,475 non-COR reports, `receiptTime` minus observation time):
  99th percentile 6.2 min, maximum 15.2 min, against a default of 10 min.
- Satellite (since 2026-12-07 13:43 UTC, read at 16:42 UTC): over the 12 pairs that had a previous poll without them,
  maximum 2.35 min from the estimated end of scan to the first detection, against a default of 20 min.

## A1.1 Latencies fixed at their defaults

`LAT_METAR` = **10 min** and `LAT_SAT` = **20 min**.

This replaces, in sections 4.2 and 4.3 and in the plan, the rule `max(default; measured 99th percentile)`, the minimum
of 7 measured days before G0, and the whole procedure for deciding when a value can be frozen (covered days, low and
high percentiles, fallback, day 14, day 28, and "the source is not available" for lack of covered days). The same
7-day minimum is removed where section 17 and task T3 of the plan repeat it. G0 does not wait for either logger. The
grid of satellite slots of section 4.4 follows from `LAT_SAT` = 20 min.

- The G0 annex states exactly these two values. A fit with any other value is refused; the doubled latencies of the
  descriptive stress (section 4.6) are the only other values used, and only there.
- Both loggers keep running until G0. The G0 annex reports what they measured and over how many days, counting
  separately those on time, those confirmed later than the fixed value, and those undetermined at the cut. For the
  satellite the denominator is the grid of slots due since the logger started (undetermined: not polled, or not yet
  resolved). For METAR it is the non-COR reports observed by the captures (undetermined: observed without a computable
  latency), with the coverage of captures run against captures scheduled published beside it. These figures change no
  value.
- Causality is unchanged. Live, a report counts only if its `receiptTime` is ≤ `t_cut`, and a pair only if it was
  published by `t_cut` and fully downloaded before t0 (section 4.2); a late pair gives `sat_missing` and no older
  pair is used (section 4.4). A fixed value that turned out too small would cost missing inputs live, never
  information from after `t_cut` in a live emission.
- **Stated limitation:** the two values rest on a few days of measurement, and some reports arrive later than 10 min
  (the maximum above). The archive treats them as available, so it is slightly optimistic about availability; the
  share of live emissions with a missing input is published with the results.
- Unchanged: the satellite branch conditions of section 17 (including p95 ≤ 90 s per emission live) and the
  descriptive stress. What of task T3 unblocks T6a and G0 is its pilot report with the branch chosen by the rule of
  section 17, and the geolocation check. The comparison of 48 archive and live slots (section 4.8) decides only a
  stated limitation: it is a deliverable due before G3, in a dated annex; its captures continue until the 48 are
  taken, also after G0.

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

## A1.3 A rehearsal of one day

The rehearsal of the live pipeline (task T12b, plan 7.3) lasts **24 consecutive hours** instead of 7 days. Its content
and its pass criteria are unchanged. It is passed only by 24 consecutive hours that meet all of them; after a fix, the
24 hours start again. The real-data parity check of section 4.7, and any other check defined over the days of the
rehearsal, is computed over those emissions, with the same thresholds. The 24 hours are those of the emissions: G3
also waits for the verification of the daily index that takes in any stamp of those emissions arriving after the index
before it (section 15.2), and for the parity of that same stretch. **Stated limitation:** a failure that appears
only after more than a day is not seen before the window; the window's rules for lost emissions and usable blocks
apply to it.

# Aviation Weather Risk v1.0

**What it is.** A research and educational project that turns ECMWF and NOAA ensemble forecasts into calibrated risk estimates
for aviation at 12 Spanish airports and in Spanish airspace: runway crosswind, fog, icing, turbulence and conditions favourable
to persistent contrails. Not for flight planning or operational use.

**What v1.0 includes.** Phases 1 to 8: crosswind post-processing, fog, icing and turbulence, persistent-contrail conditions,
the closed test of the 12 airports, the 72-hour panel (with a static demo) and the 0-6 h nowcast of wind and fog.

**Main result, by kind of evidence.** The figures are in the [README](../README.md#results) and in
[`phases.md`](phases.md); they are not copied here.
- Retrospective (walk-forward, no sealed holdout): runway wind at Madrid-Barajas and Málaga against the raw ensemble and
  climatology; fog at Madrid; icing and turbulence (US pilot reports only); persistent-contrail conditions.
- Closed test 2025-26 (sealed, opened once; labels already seen in aggregate): wind and fog at the other airports against the previous
  model, and the 0-6 h nowcast against conditioned persistence (wind clearly, fog modestly).
- Prospective, sealed before the observation exists but not blind to the author (the live scoreboard was visible; see `panel.md` section 7, deviation E-4): two separate windows, nothing claimed from either yet. Phase 7 (daily wind and fog passes) runs since 2026-12-03,
  with receipts in `awr-receipts`. Phase 8 (0-6 h nowcast) has its own window, which started on 2026-12-10 (slot 00:50 UTC; `results/phase8/window_day0.json`),
  and its receipts go to `awr-receipts-nowcast` (private until the window is scored: it holds the METAR reports of those days).

**Key limitations.** Icing and turbulence are verified only with US pilot reports and are experimental over Spain. Fog is rare and
its gain is small and concentrated. The secondary contrast S2 showed no demonstrated contribution of the CLM/CTH L2 cloud products on the archive evaluated.

**Deviations in phase 8.** The 24-hour operational rehearsal was dropped, and the satellite criterion was read on 24 emissions
instead of 48, and the comparison of 48 archive-versus-live slots was not made. See [`nowcast.md`](nowcast.md#51-deviations-from-the-written-plan).

**How to cite.** Use [`CITATION.cff`](../CITATION.cff) (version 1.0.0). Reproduction: [`phases.md`](phases.md#reproduce-each-phase).

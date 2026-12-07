# Phase 8: the official TAF from 0 to 6 h (protocol, to be sealed before day 0 of the prospective window)

It details section 15.5 of `docs/nowcast_protocol.md` (P8 = yes) and changes nothing of that protocol or of its
amendments. The code of every rule below is `awr/nowcast/taf.py`; the window rules record pins both by SHA-256. A
change after the seal is a new numbered amendment dated before the opening and is published as a deviation.

**The TAF is a rival only.** Its probability fits, tunes, selects and serves nothing, and it is never shown on the
panel. The artefact does not give it: the emission adds it, and the reproduction audit computes it again.

**What the author has seen.** The text of the TAFs of the E-7 hourly archive of December 2026, to check that the
decoder reads them. No observation was paired with any TAF and no rule or number below was tuned on data.

## 1. Which TAF a case uses

1. **Capture** (nowcast protocol 15.5): the AWC response (12 airports, one request) of the previous emission, if its
   retrieval time is in [`t_cut` - 35 min, `t_cut`]. Otherwise no airport has a TAF.
2. **Only `rawTAF` is decoded.** The API field `issueTime` gives the month and year of the days in the text. The
   decoded fields of the API are never read.
3. **Causal:** an entry whose `issueTime` is after `t_cut` is discarded first, without reading its text. Of the rest, a
   report counts only if the `DDHHMMZ` of its text is also at or before `t_cut`.
4. **One report per airport:** among those, the latest issue time (the later of the two). Equal times: AMD or COR
   before the plain one, then the later in the response.
5. **No fallback.** If that report is NIL, CNL or unreadable (section 4), the airport has no TAF: an older report is
   never used in its place. A report of the airport whose issue time cannot be read also leaves it without a TAF, unless
   its `issueTime` already discarded it (rule 3).
6. **Coverage of a case:** the whole label window (t0 + k - 1 h, t0 + k] must lie inside the validity written in the
   text (as in E-7). Otherwise the case has no TAF, also when a new TAF has been issued before its validity starts.

**A case without a TAF has no probability (null), never 0.** It stays in every other contrast, leaves only the TAF
ones and is counted. Each manifest records per airport the status (`used`, `no_capture`, `bad_response`, `absent`,
`not_issued`, `nil`, `cnl`, `unreadable`), the issue time and the SHA-256 of the text, and the SHA-256 and retrieval
time of the whole response.

## 2. Groups and the probability

Only the two headline events have a TAF probability: **wind** (the event of the airport) and **V800**. The 3 h wind
and V1500 have none.

- **Prevailing states** (weight 1): the initial group, each `FM` and each `BECMG`.
  - The initial group and `FM` state everything anew; both must give wind and visibility.
  - `BECMG a/b` keeps what it does not state. The new state is in force from `a` and the old one until `b`, so during
    the transition both count.
  - A state holds until the next `FM`, until the `b` of the next `BECMG`, or to the end of the validity.
- **Overlays:** `TEMPO a/b` (weight **0.5**), `PROB30 a/b` and `PROB30 TEMPO a/b` (**0.3**), `PROB40 a/b` and
  `PROB40 TEMPO a/b` (**0.4**), in force during [a, b).
  - As in E-7 section 3, the elements an overlay does not state are inherited from the prevailing state at each instant.
    The group counts if it is in force at least 30 min of the window and its resulting state meets the event at some
    instant of that overlap.
- **A group counts** for a case if it is in force **at least 30 min** of the 1 h window. Each group is measured on its
  own; the times of two states are not added. (An overlay may meet the event through an inherited state that lasts
  less than 30 min.)
- **p_TAF** = the largest weight among the groups that count and meet the event; 0 if none. A maximum, never a union.

## 3. The events, on the TAF

- **Wind:** `awr.crosswind_spain.indicator` with the event of the labels at that airport (`awr.nowcast.labels.wind_event`:
  same runways, limits and operators). Speed = max(gust, mean) in kt (the mean where the event is defined on the mean).
  `VRB`: the conservative rule of the labels (crosswind = tailwind = speed). `MPS` x 1.943844; `P99` is 99. A wind group
  without `G` has no gust. LEBL and LEMD only have cases in their local window, as in every series.
- **V800:** prevailing visibility written in the text **< 800 m** (`0800` is not an event; `CAVOK` and `9999` are
  not). Vertical visibility, cloud or weather codes alone are not an event.

## 4. Reading the text

- Times are `DDHH` (hour 24 = 00 of the next day) and `FMDDHHMM`; each day is placed in the month that puts it closest
  to the issue time (validity) or to the start of the validity (groups).
- Not read: weather, cloud, `TX` and `TN`, wind shear (`WS...`) and everything after `RMK`.
- **Unreadable** (no TAF for that airport): a header that is not `TAF [AMD|COR] <this airport> DDHHMMZ`; a validity or
  period that is missing, empty or outside the validity; `FM` or `BECMG` out of order; two winds or two visibilities in
  one group; an initial or `FM` group without wind or visibility; any other form of wind or visibility (`/////KT`,
  `KMH`, `SM`); `INTER`, or a probability other than 30 or 40; a text that is not valid Unicode, or any other failure in
  reading or judging that bulletin.

## 5. The two contrasts

- `TAF.wind` and `TAF.fog`: paired difference of Brier score **N\* - TAF**, in the secondary BH family of the window
  (q = 0.05; nowcast protocol 15.4).
- Cases: sealed, confirmatory by K7, with both probabilities; the 6 leads pooled; wind at the 12 airports, fog without
  LEZL (13.1). Bootstrap, minimum sample, reportability and reading as every contrast (3.2, 12.2, 15.4).
- If fog is declared descriptive before day 0 (P5), `TAF.fog` is descriptive with p = 1. If N\* is P for a hazard, the
  contrast compares P with the TAF.
- Coverage is published by contrast and lead. Opened once, with the rest of the window; never before.

Descriptive, outside BH and without a p-value (E-7 §3): the same two contrasts with TEMPO = 0.3 and TEMPO = 0.7 (PROB weights unchanged), computed at the opening from the sealed texts of the manifests. The manifest seals only TEMPO = 0.5.
Each of these is published only if it scores exactly the cases of its main contrast; if the sealed text of any of them
cannot be used it reads n/r, with the number of those cases.

## 6. Limitations (published with the result)

- The TAF used can be up to about 30 min older than `t_cut`, and an AMD issued in that interval is not seen. A lost
  emission leaves the next one without a TAF. A TAF issued ahead of its validity leaves the first windows without one.
- Turning a categorical forecast into a probability is a convention; its Brier score is not the skill of the
  forecaster as a probabilist. A difference in favour of N\* means better than **this reading** of the TAF.
- The 30 min rule applies to a 1 h window: a change near the middle of the window counts both states.
- The TREND of the METAR is not used.

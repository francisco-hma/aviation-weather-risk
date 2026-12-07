# Phase 8: data of the panel from 0 to 6 h (contract for the web)

Writer: `awr/nowcast/panel_data.py`. Schema (closed): kind `nowcast` in `awr/panel/schema.py`. Sources: plan 8.1-8.3,
8.5, 8.6 and protocol 14.2 and 15.

## Files, under `<panel root>/site/`

| File | Data key | Kept |
|---|---|---|
| `data/nowcast/latest.js` | `nowcast/latest` | always the last emission |
| `data/nowcast/YYYYMMDD/HHMM.js` (t0, UTC) | `nowcast/YYYYMMDD/HHMM` | 30 days |
| `data/nowcast/sat/<zone>-<source>-<YYYYMMDDTHHMM>.png` | - | 12 h |

Each `.js` has the envelope of the other data files (`AWR.data["nowcast/latest"]={...};`) and `schema: 1`. Without any
emission there is no `latest.js`. The zip carries `latest.js`, the archive of the 24 h up to its t0, and the images of
the 6 h up to its t0 (EUMETView visualisations are CC BY 4.0 with attribution:
`results/phase8/g0/pilot_report.json`).

The files are staged in `<panel root>/nowcast_pending/` and renamed into the site when `panel.lock` is free;
`latest.js` is renamed last.

## Object

All times are `YYYY-MM-DDTHH:MM:SSZ`. Probabilities are in [0, 1]. `null` means absent: never fill or bridge it.

| Key | Content |
|---|---|
| `kind` | `"nowcast"` |
| `slot` | `YYYYMMDDTHHMM` of t0 |
| `t0`, `t_cut`, `generated_at` | of the manifest. Age of the data = browser clock - `t0` |
| `manifest_sha256` | hash of the sealed manifest |
| `satellite` | `msg_l2`, or `unavailable` when no airport had the slot |
| `evidence` | `test_pending` or `test_opened` |
| `airports.<ICAO>` | the 12 airports, below |
| `line` | `null`, or the daily model per hour; only in `latest.js` |
| `images` | at most one per zone, only in `latest.js`; `[]` if none |

`airports.<ICAO>`:

- `wind`, `fog`: 6 entries, leads +1..+6. `null` (no case: no usable METAR, or wind outside the local window of LEBL
  and LEMD) or `{valid, p, served, x_clim}`. `valid` = t0 + lead. `served` is `N` (N\*) or `P` (persistence). `p` is
  that of the served series and can be `null` (P without a state). `x_clim` = p / climatology, `null` without it.
  Colour and shape: `AWR.sem(p)`, the thresholds of phase 7.
- Fog at LEZL: nothing is served live, before or after the opening: six `null` and `seal.fog` `null` (closed in the
  schema).
- `seal.wind`, `seal.fog`: `null` while the test is pending; afterwards `{vs_p, vs_db}` with `demonstrated`,
  `not_demonstrated`, `nr`, `worse` (and `not_applicable` for `vs_db`). `served` is `P` exactly where `vs_p` is
  `worse`.
- `metar`: the reports observed in the 6 h up to `t_cut`, oldest first (the last one is the "last METAR"; `[]` if
  none): `{observed_at, received_at, type, raw, wind, visibility_m, ceiling_ft}`. `wind`: one
  `{runway_true_deg, crosswind_kt, tailwind_kt}` per bearing of the wind event, with gusts and with a variable wind
  counted in full, as the model reads it.
- `satellite`: `{missing, slot_end, features}`: the L2 features of the slot the model used (names of
  `awr.nowcast.features.SATELLITE_COLUMNS` without `sat_missing`).

`line`: `{runs: {wind, fog}, hours: [...], series: {<ICAO>: {wind: [...], fog: [...]}}}`. B through its frozen map
D_B at whole hours, from the hour of t0 to the end of the runs in force; `series` is aligned with `hours`. It overlaps
the nowcast on purpose: the web draws it after the last nowcast point, and under it when the emission is older than
90 min. The two parts are never blended.

`images[]`: `{zone, slot_end, source, attribution, file}`. `zone`: `iberia_baleares` or `canarias`; `source`:
`eumetview` or `clm_cth`; `file` is relative to `index.html`. Images are for viewing only, not the model input.

## Left to the web (T14)

- The screen is `awr/panel/web/js/nowcast.js`; `site.JS_ORDER` already lists it and loads it once it exists. Its texts
  go in `awr/panel/data/i18n.{en,es}.json` (labels of plan 8.5).
- `AWR.load` keeps what it has loaded: to reload `latest.js`, insert the script again with `?v=` (plan 8.3).
- Past hours, amber after 45 min and red after 90 min come from the browser clock.
- The scoreboard of the nowcast stays closed until the opening: these files hold no outcome of an emission.

## Writer, for the step after an emission

`scripts/phase8_emit.py --after ... --panel-root $AWR_DATA_DIR/panel` runs the stamping hook first and then
`panel_data.publish_after(repo, panel_root, now=now)`. A failure there, or one lasting over 60 s, is recorded in
`<live>/runs.jsonl` (`panel_error`) and never raised. Only a working copy on the production branch of the receipts
configuration writes in the panel; an `ensayo/` branch goes to `<live>/panel_ensayo`; anything else publishes nothing.

`publish_after` calls `publish(repo, panel_root, now=now, seals=seals, daily=daily, maps=maps)` with:

- `seals`: `read_served(results/phase8)`: `None` until `test_opened.json` says `completed`; then `test/served.csv`,
  whose SHA-256 must be the one recorded there.
- `maps`: the `D_B_*` of `results/phase8/refs/cut_2025-01-01/maps.json`; `daily`: `live_daily.current_run`, asked with
  the `t_cut` of the emission of `latest.js` and used only if sealed by then. Without the maps there is no line.

The status is `published`, `staged`, `empty` or `skipped`: the batch would leave less than 2.1 GB free (the emission
needs 2 GB) or does not fit in the 100 MB of the pending area. The files of the turns are written again when the seals
or the writing code change.

`images`: `panel_data.Image(zone, slot_end, png_bytes, source)`.

## Satellite images (`awr/nowcast/sat_image.py`)

Last of all, once the run line is written and only if the panel data were published, `phase8_emit.py` calls off its
watchdog and runs `python -m awr.nowcast.sat_image` as a child process, killed after 45 s. The outcome goes to
`<live>/images.jsonl` (`images`, `images_error`); the exit code stays that of the emission. Two `GetMap` requests to the
public EUMETView WMS (`https://view.eumetsat.int/geoserver/wms`, no key): layer `msg_fes:ir108` under
`backgrounds:ne_10m_coastline` and `backgrounds:ne_boundary_lines_land` (Natural Earth, public domain), `CRS:84`, the boxes of
`upper_site.ZONE_BOXES`, `TIME` = nominal time of the last scan the model read (end of scan - 12 min 30 s), or of the
last one it could have read if it had none. An answer that is not a PNG of the size asked for, at most 2 MB, is
discarded. Airports, end of scan and credit are painted on the image, which is then published with `publish_after`.

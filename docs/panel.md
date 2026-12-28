# The 72-hour panel (phase 7)

A static web page that shows, for the next 72 hours, the surface forecasts of the 12 Spanish airports of the project and
the hazards aloft over Spain. It is regenerated every day, after the prospective capture of the day, on the local machine,
and it is opened from disk (`index.html`, no server). It is a **research and outreach project, not an aeronautical
meteorological service** (ICAO Annex 3 / Regulation (EU) 2017/373); it is not for flight planning or for operational use,
and the runway data (AIP España, AIRAC AMDT 11/26) are not for navigation.

The panel **translates, it does not compute a verdict**: every probability comes from the sealed manifests of the daily
capture, every seal from `results/phase7/panel/cells.json` (which `awr/panel_cells.py` regenerates from the closed test of
`results/phase7/test/`), and the generator refuses to write the site if `cells.json` is not what that module regenerates.
The interface is in English by default, with a switch to Spanish.

![Summary screen: map with the cruise layers and the 72-hour curve of every airport with a warning](img/phase7_panel_summary.png)

*Summary screen (Spanish interface).*

## 1. The screens

The page has four main tabs: Summary, Airport, Flight and Does it work? The local panel adds Next 6 h, History and Scoreboard after them. Old addresses (`s=route`, `s=enroute`, `s=verification`, `s=how`) still open the right place. The lead-time slider (hours after the 00 UTC run) is shared by the screens; its state is kept in the URL
(the probability shown is always the final model's, section 3: the old `m=` and `f=` keys of the address are ignored).

| Tab | What it shows |
|---|---|
| **Summary** | Two columns on a desktop. Left, the map of Spain (Canary Islands in an inset; the **cruise layers** and the legend behind one chip) and under it the card «En route» (Peninsula and Balearics, three days). Right, the card «N airports with a warning»: one time axis, then one row per airport whose shown model reaches the red class (40 %), sorted by probability, with the window in words (the run of consecutive leads at 10 % or more around the peak), the expected peak wind against the limit, and the 72 h curve (peak labels, night shading, the 40 % line, a line at the slider hour, gaps where a lead has no product). A red fog night adds a fog line to the row, an amber one a chip; the airports without a warning are listed under the rows. With no warning the three highest are shown. The 12-airport grid (today, tomorrow, day after, fog, seals) is behind «Show all 12»; legend, notes, models and the 0-6 h test are in a folded block. On a phone: title, map, rows, en route. Code: `web/js/alerts.js` (pure half tested in `tests/js/alerts.test.js`). |
| **Airport** | One airport. The answer first: one sentence in the class colour, three figures (highest probability, expected peak wind against the limit, what is usual at this time of year), the AIP runways on the **PNOA orthophoto** with the wind across them at the slider hour, and the probability hour by hour (a click moves the slider; the thin line is climatology). In the fog view the night takes the place of the hours. The model, the seal panel and the wind at each runway end are in a folded block. |
| **Flight** | Two airports, great circle. Four legs (take-off, climb, cruise, arrival) with their warnings, worst first, and the flight **seen from the side**: contrails, turbulence and icing by height, one colour each and stronger from 40 %, with the profile of a typical aircraft and the **terrain** (ETOPO 2022, section 2). The aircraft follows the pointer, a finger or the arrow keys and the values under it are read out. Under it, «At which height is there less risk?» compares the same flight at five cruise levels: a strip per level coloured where some hazard reaches 10 % or 40 %, the kilometres at high risk and the level with fewest (never one without data of turbulence or contrails); a click flies it. It counts neither fuel nor traffic. Hatching: outside the verified range. «See on the map» opens the hazards by flight level with the route on top. Code: `web/js/route.js`, `enroute.js`. |
| **History** | Any archived day: what the pass forecast against what the METAR said afterwards (probability curve with the observed event per valid hour, observed wind against the p10-p90 band of the members; in fog, the forecast night against the observed night). A valid hour or night with no usable report is «not yet observed», never «no event». |
| **Scoreboard** | The provisional scoreboard of the prospective window (amendment E-4), surface risks only (section 7). |
| **Does it work?** | When the model says 80 %, does it happen 80 % of the time? The reliability of the wind, three figures against the raw forecasts, and two real days at Madrid, a hit and a false alarm, chosen by a fixed rule (`scripts/phase7_panel_cases.py`, `results/phase7/panel/cases.json`). Then how it works in four steps and, folded, the closed 2025+ test (section 7b), the seals, the headlines of phases 1 to 6, the limitations, the amendments (E-1 to E-6) and the diagrams of section 7c. Code: `web/js/works.js`. |
| **Next 6 h** | The 0-6 h nowcast of wind and fog of the last emission (every 30 minutes): time of the emission and age of the data, whether the satellite inputs were available, the last METAR reports, the satellite image for viewing only, and a 72 h line that joins the nowcast (+1 to +6 h) with the daily model B per hour after it; the two are never blended. Research project; see [`nowcast.md`](nowcast.md). |

![Airport screen, wind at Madrid: the answer in one sentence, the runways with the wind across them, hour by hour](img/phase7_panel_airport.png)

*Airport screen (Spanish interface).*

![Flight screen, Madrid to Gran Canaria seen from the side and at five heights](img/phase7_panel_flight.png)

*Flight screen (Spanish interface).*

![Does it work? screen: reliability and two real days](img/phase7_panel_works.png)

*Does it work? screen (Spanish interface).*

## 2. Where each number comes from

| On the screen | Source |
|---|---|
| Probability of the event (tiles, curves, fog bar) | The series of the arm shown in the sealed manifest of the pass (`awr.prospective`), lead by lead, as sealed. A lead or an arm the manifest does not have is «no data»; nothing is filled in. Wind: leads +9 to +72 h; fog: the next night, 00-12 UTC, from the 07:40 UTC issue. |
| Traffic-light colour | Fixed presentation thresholds on the maximum probability of the UTC day: green below 10 %, amber from 10 % to below 40 %, red from 40 %. They have no operational authority (`awr/panel/palette.py`). |
| «× climatology» and «above / normal / below the time of year» | Maximum probability over the probability of the frozen climatology C at the same lead (`awr/panel/surface.py`). |
| Hours of highest risk | The runs of consecutive leads whose probability is at least 90 % of the maximum of the day. |
| Seal of a cell (label, figures, intervals) | `results/phase7/panel/cells.json` and `seals.json`, from `results/phase7/test/{contrasts,cells,served}.csv`; the hover and click panels give each figure with its file, row and column. Where a cell has no evidence of its own the seal says so. |
| Expected peak crosswind / tailwind, wind arrow, compass, components at each runway end | **Uncorrected members** (section 5): IFS ENS and GEFS pooled with equal weight, through `awr.crosswind_spain._components`, the function that decides the event. Runway geometry: AIP España (`awr/data/runways_spain.json` for ten airports, `awr/runways.py` for LEMD and LEMG), AIRAC AMDT 11/26. |
| Icing layer | Fraction of GEFS members with a FIP-like icing potential at or above the threshold published in phase 4, at FL050, FL100, FL140, FL180 and FL240. Not a calibrated probability. |
| Turbulence layer | Fraction of GEFS members with the clear-air turbulence index G at or above the threshold of phase 5, at FL240, FL300, FL340, FL390 and FL450. Not a calibrated probability. |
| Contrails layer | P(ISSR) of the frozen L1 model of phase 6 at 300, 250 and 200 hPa, at leads 24 and 36 h only. **Modelled exposure**, not observed contrails. |
| Wind aloft | Ensemble-mean u and v of GEFS at FL240 to FL450 (the five turbulence levels). |
| Terrain in the vertical section | ETOPO 2022 Global Relief Model, 60 arc-second grid, NOAA NCEI (public domain), downloaded by `scripts/phase7_panel_terrain.py`; the highest cell of every 0.05 degree box, so that a summit is never hidden; the sea is 0; pinned to the aerodrome elevation within 10 km of an airport. |
| Model performance | `results/phase7/panel/perf_final.json` and `vs_raw.json`, from `results/phase7/descriptive_final/` and `results/phase7/descriptive_raw_ens/` (section 7b). |
| Strip by zone on the Summary | Share of the area (cos(latitude) weighted) where the product is at least 0.5 at the worst level; green below 5 %, amber to 25 %, red from 25 %. Zones: Peninsula and Balearics, Canary Islands. |
| Flight | Great circle sampled every 25 km, each point on the nearest 0.5 degree cell of the same grids as its map view; nothing is precomputed. A Python copy of the great-circle functions is checked against the JavaScript one in `tests/test_panel_route.py`. |
| History | METAR of the capture, labelled by the same code the verification uses (`awr.panel.observed`; fewer than 4 reports in the window gives no label). |
| Scoreboard | The forecasts of the sealed manifests from day 0 of the window that have an observation, against the same observations (section 7). |

Everything the panel needs is read through an allow-list of result files; it opens no label of the closed test, does not
read the custody, and writes nothing in the sealed window.

## 3. What is shown by default (decisions of 2 and 10 December 2026)

**Wind, the ten airports of phase 7 (decision of Francisco, 10 December 2026, `frozen_rule_default` in
`awr/panel/data/posthoc.json`).** The airport screen opens on the model the sealed rule serves in each cell
(`results/phase7/panel/served.json`): A0 at LEBL, LEAL, GCLP, GCTS, GCXO, LEVC and LEIB; B (V5, the new global wind model)
at LEPA, LEZL and LEBB. A test (`tests/test_panel_surface.py`) reads that table against `served.json` and fails if they
disagree. The other model is one click away on the airport screen, in a selector under the value (`m=alt` in the URL):
where the rule serves A0 the alternative is V5 (B), labelled as such and never presented as the served model. Its label is
derived from the closed test, never typed per airport: «post hoc: better in the closed test, not verified blind» only where
the contrast B minus A0 of the closed test is demonstrated (GCLP and GCXO), and «post hoc alternative, not verified blind»
elsewhere; where the rule serves B the alternative is the previous model A0, for comparison. At GCLP and GCXO the seal
«worse than climatology in the test» of the A0 shown is printed right under the value, not in a tooltip. LEMD and LEMG wind
(the phase-2 model that is already served) have no selector and did not change.

**Fog, the airports of phase 7 (decision of Francisco, 10 December 2026, `frozen_rule_default`, same criterion as wind).**
The airport screen opens on the model the sealed rule serves in each fog cell (`served.json`): A0 at LEBL, LEPA, LEAL, GCLP,
GCTS, LEVC, LEBB and LEIB; B (N7, the new fog model) at GCXO. Showing by default the model that did better in the closed test
would be choosing with the test after seeing it. The other model is one click away (`m=alt`), labelled as a post hoc
alternative, not verified blind; the stronger label «post hoc: better in the closed test, not verified blind» appears only
where the contrast B minus A0 of the closed test is demonstrated (derived from `contrasts.csv`, never typed; in fog it holds
at no airport where the rule serves A0), and where the rule serves B (GCXO) the alternative is the previous model A0. The
note under the chart says whether the model on screen is the default or a chosen alternative. A test reads the table against
`served.json` and fails if they disagree. Exceptions, derived from the data and left as they were:

- **LEMG, fog: B under E-6** (see below): the rule, fixed before it was computed, was met only there.
- **LEMD, fog: B, left as it was.** E-6 was not met, so B does not move in by E-6, but the A0 evidence at LEMD is the phase-3
  LVP event while the panel shows V800 on night N1: the served model and the event shown do not match, so the choice is left
  to the author. The selector offers the served A0.
- **GCLP, fog** showed climatology until 10 December (a choice made seeing the test, which had no fog event there). It now
  shows the served A0 with its seal «n/r» (not evaluable) printed next to the value; the earlier choice is kept as history.

The seal of the model shown is printed next to the value in every case. The comparison with A0 and with climatology C is also
in the «Does it work?» screen, as «X % less error». A B without proven improvement keeps the seal «not demonstrated» (full
colour, thin dashed border) and an «n/r» tile is slightly dimmed, both with their label. The earlier fog decision of
2 December (`latest_model`: B, N7, at every airport where it exists; climatology at GCLP) is kept as history (`superseded`
in `posthoc.json`) and survives only at LEMD, fog.

Both decisions are presentation only: the capture still seals every arm, `served.csv` is unchanged and the frozen rule of
the closed test is not modified. The 2027 prospective window decides whether B becomes the served model. The 2 December
default of wind (B at the ten airports) is kept as history (`superseded` in `posthoc.json`) and is no longer what the wind
shows.

What this decision changes with respect to earlier amendments:

- **E-3 is superseded.** E-3 (post-hoc, 2 December 2026) had the panel show climatology by default where the frozen rule
  serves an A0 that the test showed worse than climatology (wind at GCLP and GCXO). The same day it was replaced by the
  decision of that day (latest model by default, since replaced for wind by the decision of 10 December); the entry is kept as history in `awr/panel/data/posthoc.json` and on the Model performance tab.
- **E-6 stays at LEMG, fog.** E-6 was a rule fixed before it was computed: B is shown by default in a LEMD or LEMG cell only
  if the paired Brier difference B minus the current model has its 95 % interval entirely below 0 (7-day block bootstrap,
  10 000 resamples, seed 20261201) and the BSS of B against C is above 0. The rule was met only in LEMG fog; the evidence is
  weak (very few nights with fog) and is labelled «out of sample, not blind». For wind at LEMD and LEMG the model already
  delivered by phase 2 is kept (E-6 does not move it). Results: `results/phase7/descriptive_lemd_lemg/`.
- **LEMD fog is now V800, night N1**, like the other airports, instead of the phase-3 LVP event. LEMD and LEMG have no
  closed test of the frozen B: their seals read «no evidence of its own» or «procedure verified» (rolling fits of the same
  procedure, not this fit), never «demonstrated».

## 4. Seals and labels

Each cell has one short label (demonstrated, not demonstrated, worse than climatology, n/r, procedure verified,
sensitivity, no evidence of its own), generated from the hash of the model shown. «Demonstrated» means a Holm-corrected
p of 0.05 or less with the estimate on the good side; «not demonstrated» is anything else; «n/r» is a cell below the minimum
sample. Labels such as «post-hoc» and «provisional, not confirmatory» are never dropped.

## 5. What «uncorrected members» means

Wind speeds, gusts, directions and the crosswind and tailwind in knots come straight from the ensemble members of IFS ENS
and GEFS pooled with the same weight for each member, without the walk-forward speed correction and without any
post-processing. A0 and B are probability classifiers: they give a probability, not knots, so there is one such figure per
airport and day, not one per model. The panel therefore shows the **raw spread** of the ensemble (median and p10-p90) next
to the probability and says so on the figure («uncorrected members»); the number in knots is not the output of the model
shown and may look different from what its probability implies. The wind is one vector per airport: no spatial variation is
made up over the orthophoto.

## 6. Limits

- **Altitude covers 24 to 48 h only (L48).** The daily GEFS download needed for 0-72 h does not fit the 40-minute budget
  fixed for the page (`awr/panel/upper_display.py`), so the icing, turbulence and contrails layers and the route section
  are produced for leads 24 to 48 h every 6 h. Outside that range there is no layer (never extrapolated); if a day did fit
  the budget it would be produced for 6 to 72 h and the leads outside 24-48 h would be hatched as «outside the verified
  range».
- **Wind aloft exists only from FL240.** The wind layer has only the flight levels of the turbulence table (FL240 to FL450);
  below FL240 nothing is drawn, and the route section shows wind along the track only where there is wind.
- **Icing and turbulence are verified only in the US** (PIREPs of the Iowa Environmental Mesonet); over Spain they carry the
  visible badge «Experimental over Spain — verified only with US pilot reports» (layer controls, legend, route section and strip,
  verification rows; Spanish: «Experimental sobre España — verificado solo con reportes de piloto de EE. UU.»), and FL050 and FL450 are marked as the least supported levels. Contrails are labelled
  «modelled exposure».
- **The vertical section is a typical profile, not a flight plan.** Climb and descent at about 3:1, with a chosen cruise
  level, along a **great circle, not an ATS route**, for a single valid hour; flight time along the route is not computed.
- **Surface verification truth is METAR only.** There is no ground truth for icing, turbulence or contrails over Spain, so
  the scoreboard is surface only.
- **The airport list is not the 2025 top 12 of Aena**: it is published as «12 of the first 14» (amendment E-2). The 2026
  AIP criteria are applied backwards, and the wind results depend on the availability of the IFS gust. Full list:
  [`airports_results.md`](airports_results.md).
- **Not an aeronautical meteorological service.** See the first paragraph of this page.

## 7. The provisional scoreboard (amendment E-4)

From day 0 of the prospective window the panel keeps, per airport and surface risk, the number of cases with an
observation, how many had the event, the Brier score of the model shown and of climatology on the same cases and, only with
at least 20 hours or nights with the event and 20 without it, the BSS. Below that there is no BSS («insufficient sample»);
there are no intervals and no verdicts. It is computed by a separate module (`awr/panel/scoreboard.py`) that writes nothing
in the sealed window, in the receipts or in `results/`. Everything on it is labelled **provisional, not confirmatory**: the
confirmatory window was not blind to its author, its opening stays fixed by the calendar, and no frozen choice changes
because of what the scoreboard shows. This is the deviation E-4.

**What the history of the repository contains (note of 2026-12-28).** Old demo copies of the panel, committed between 2 and 10
December 2026 under `docs/demo/` and later removed, hold airport reports of 1 to 10 December 2026 and the event labels computed
from them, besides the scoreboard. Those from 3 December belong to the prospective window of phase 7, and those after 00:50 UTC on
10 December also to the one of phase 8. The rules and models of each window were frozen before it began (tag
`p7-surface-freeze-2`, 2 December; `results/phase8/frozen_choices.json`, 9 December) and do not change because of them; the
reports are public data. The history is kept as it is because its dates and hashes are the record of when each thing was frozen.
From 28 December 2026 no public copy carries observations, labels or scores of the window (`scripts/publish_live_panel.py` refuses
them).

## 7b. Model performance

Descriptive, computed after the 2025+ test was opened: it is not a contrast of the plan and draws no verdict; the confirmatory
verification is the 2027 window. For each wind and fog cell it shows the skill against climatology (and, in wind, against the
raw IFS ENS + GEFS ensemble as «X % less error», 100 x (1 - Brier of the model / Brier of the raw ensemble)), the skill by lead
window (9-24, 27-48 and 51-72 h), and calibration curves with their 95 % Wilson intervals; the altitude tables are those
published in phases 4 to 6, unchanged. A cell with fewer than 5 events in the test reads «not evaluable». Fog is not compared
with the raw ensemble: it gives no probability of visibility. Sources: `results/phase7/panel/perf_final.json` and
`vs_raw.json`, built by `scripts/phase7_panel_perf_final.py` and `scripts/phase7_panel_vs_raw.py` from
`results/phase7/descriptive_final/` and `results/phase7/descriptive_raw_ens/`.

## 7c. How it works

The diagrams of **How it works** (`#s=how`, folded at the end of «Does it work?») draw the whole system in three depths: the overview (one row per hazard: data, variables, model,
output, what it is verified with, verdict), the step-by-step path of one hazard (`#s=how&v=wind`) and the architecture of one model
(`#s=how&v=wind/v5`), with breadcrumbs and the browser's back button. A model is drawn from its real parameters (trees, depth, layers, GRU
steps and widths, inputs); a parameter the data does not carry is not drawn. They are **presentation only**: they compute nothing and
change no figure, metric, model, protocol or result. Every sentence, number and verdict comes from `awr/panel/data/how_it_works.json`
(EN and ES), written by `scripts/render_how_it_works.py` from `results/how_it_works/architecture.json` (frozen artefacts read with their
SHA-256 checked) and from the same functions as the README «Key results»; the script `web/js/howitworks.js` only draws and navigates.
The site carries one file per language (`data/static/how_en.js`, `how_es.js`) and loads only the one in use; the page asks for nothing
from the network. The colours follow the theme of the panel, the letters in the drawings are 12 px or more, and `phase7_panel.py check`
compares both files with the generator.

Each verdict badge of the overview has a short subject in front of it («Madrid (phase 3): success», «10 airports vs A0: demonstrated (Holm),
8 of 10 reportable»), generated from a closed vocabulary whose words are checked against the first column (or the scope column) of the
README «Key results» row it describes; the full sentence of the README stays on the second level. The Spanish tab says «reportable(s)»,
as the README and the protocol of phase 7, with the legend «reportable: con eventos suficientes para evaluarse». The caution of the
fog row reads `served.json` and `posthoc.json`: it says that the panel opens on the model the sealed rule serves and names the two cells
that do not (LEMG under E-6, LEMD as it was).

## 8. How to run it

```bash
~/.venvs/awr/bin/python scripts/phase7_panel.py daily     # today's pass, in two stages (surface, then upper air); idempotent
~/.venvs/awr/bin/python scripts/phase7_panel.py build --date YYYYMMDD   # the files of one pass
~/.venvs/awr/bin/python scripts/phase7_panel.py check     # everything the panel promises, checked on the written site
~/.venvs/awr/bin/python scripts/phase7_panel.py zip       # today and the last 30 days, one file you can send
```

- `daily` waits for the capture: if the pass of the day has not finished it does nothing and exits; a day already archived
  is never rewritten (unless `--force`, which is recorded). `rebuild-static` regenerates the page, texts and seals without
  touching any day, and `report` measures times and sizes against the budgets and writes
  `<root>/build_report.json` (or the `--out` it is given; it no longer writes into `results/`). `zip` only packs the files
  the generator writes (page, assets, data by key) and runs the same privacy check as `check` before writing.
- The site is written under `$AWR_DATA_DIR/panel/site/` (outside the repository); open `index.html`. The zip is written
  under `$AWR_DATA_DIR/panel/export/` and opens from a clean folder.
- **Scheduling.** `scripts/launchd/com.francisco.awr-panel.plist` is a launchd **template** (installed on the author's Mac since 2026-12-02): install it with the
  `sed` given in its header (it replaces the `__PYTHON__`, `__REPO__` and `__DATA_DIR__` markers) and load it with `launchctl bootstrap` to have the panel regenerated
  as soon as the capture of the day ends (it watches `done/latest.json` of the capture and also has four calendar triggers
  in case the Mac slept). The **prospective capture** (`com.francisco.awr-prospective-pass`) is already loaded; it is the
  one that seals the passes the panel shows.
- **Phones and the static copy.** Below 1100 px the panel is one column (map, then table); below 760 px the header stacks, the tabs are one swipeable
  row (fade on the side with more, the active tab centred), the slider is full width and the tables scroll inside their own box
  (`web/responsive.css`, last in `assets/app.css`). On the Summary map the Canary inset and the legend take the first corner that holds no airport
  mark (`placeOverlays` in `summary.js`; on a phone the legend is a «Legend» chip). The public demo is a static copy made by
  `scripts/export_pages_demo.py` into `docs/site/panel/` (the Pages workflow publishes `docs/site/`, whose `index.html` is the project landing page):
  the exporter alone writes `<html data-static="YYYY-MM-DD">`. In that mode there is no «data are N h old», no age chip, gauge or «Expired»; the
  header and the 0-6 h screen say «Saved example · date», the 0-6 h clock stands 20 min after the saved emission, one short bar (active language) links back to
  `../index.html`, and «test pending» is replaced by the closed-test reading. The saved example has no 0-6 h, History or Scoreboard screen (see «The public daily panel»: both copies are made by one function and one filter). In that mode every cell opens on the new model B (climatology where the day's own `default_arm` is `C`), decided at one point (`shownArm` in `core.js`; the one-click alternative is the model the sealed rule serves), with one line saying so on the screens that choose a model and the «How it works» sentences about what the panel opens with reworded as «live panel»; the seals shown are those of the model on screen. A display default of the saved example only: the rule, `switch.json`, the seals and the live panel do not change. The live panel never has the flag and keeps its staleness logic.
- Tests: `~/.venvs/awr/bin/python -m pytest tests/test_panel_*.py` and `node --test tests/js/*.test.js`.

## 8b. The public daily panel

A visitor of the project page can open today's forecast, not a snapshot: `scripts/publish_live_panel.py` takes a public copy of the latest pass of the
live panel (read only) and, when it is switched on, publishes it. No model runs and nothing is downloaded.

- **One function, one filter.** `public_copy` makes both public copies, the saved example (`scripts/export_pages_demo.py`, `data-static`) and the daily one
  (`data-public`). It copies only a whitelist (the page, `assets/`, `data/static/*`, `data/days/index.js` and the `meta`, `surface` and `upper` files of the days
  kept), rewrites the day index without the observation months, drops `data/static/verification.js` (the tables of the sealed window) and the 0-6 h, History and
  Scoreboard screens (`data-tabs` lists the six that remain), and writes the flag. `public_problems` then checks the copy by path, key and date, never by value:
  a file outside the whitelist (observations, scores, 0-6 h emissions and images, logs, receipts), the key of an observation (`metar`, `observed`, `obs`),
  a date of the sealed window (2026-12-01 on) on a path that names an observation, a label, a score or a case, a tab that is not public, a token, a local path or
  the owner of the receipts repositories. A copy with a problem is never written to its destination.
- **What a visitor sees.** One line, in the language on screen: «Forecast issued on 28 December 2026. Student project, not for flight planning.» (more than 36 h
  after the pass: «Last forecast: …, not updated since»), a link back to the project page, no staleness chip. Every cell opens on the new model B (as in the
  saved example, with the same note), the page opens at +36 h (noon tomorrow; at +24 h it is midnight UTC and the runway wind is not computed, and an hour
  outside the window of the model says so in words), and the airports are named by city first with the code small and muted. Attribution of ECMWF, NOAA and
  the map layers is the footer and map credit of the panel.
- **Which passes.** The latest pass and the two before it (under 6 MB), and only passes whose sealed manifest has its push receipt stored in the receipts
  working copy (`receipts/<commit>.json` naming that manifest and its SHA-256); the latest pass without one is refused. The panel's own check runs on the
  source site first.
- **Transport.** `build --out DIR` makes the copy and touches nothing else. `publish` needs `~/.config/awr/live_panel.json` =
  `{"enabled": true, "remote": "...", "branch": "live"}`; without it nothing happens. It pushes ONE commit (the whole copy, replacing the last) to
  `refs/heads/live`, refuses any other branch, never touches `main`, does nothing if the pass on `live` is the same or newer, and `--dry-run` stops before the
  push. A lock, a 15 min limit, one log line per run in `~/.cache/awr/live_panel.log`, at least 2 GB free; no network is exit code 3 and a retry at the next
  trigger. After the push the script asks GitHub to run `.github/workflows/pages.yml` (and again at the next trigger if that failed): it takes `docs/site` from `main` and puts the content of `live` in `docs/site/live/`
  (without the branch it deploys without it). `scripts/launchd/com.francisco.awr-live-panel.plist` is a template that is not installed.

## 9. Licences and attributions

The panel bundles its libraries and fonts in `awr/panel/vendor/` (file hashes in `SHA256SUMS`; details and licence texts in
[`awr/panel/vendor/LICENSES.md`](../awr/panel/vendor/LICENSES.md)). Online, the map layers need a network; offline, an
embedded coastline is drawn instead.

| Component | Use | Licence or condition (as read on 2 December 2026) |
|---|---|---|
| **PNOA orthophoto, Instituto Geográfico Nacional de España (IGN)**, WMTS `OI.OrthoimageCoverage` | Background of the airport screen (online only), shown darkened and desaturated on screen; runways drawn on top as vector layers | **CC BY 4.0** (`AccessConstraints: CC BY 4.0 scne.es`; fees: none). The attribution «Orthophoto: PNOA, Instituto Geográfico Nacional de España · CC BY 4.0 scne.es» is shown under every airport map, as the IGN licence document asks. |
| **OpenFreeMap** «Dark» style | Base map (online only), no key | Attribution required, shown on every map. |
| **OpenMapTiles** and **OpenStreetMap** | Map data of the base map | Data from OpenStreetMap, ODbL (<https://www.openstreetmap.org/copyright>); attribution shown on every map. |
| **Natural Earth** | Embedded coastline, offline fallback | Public domain. |
| **ETOPO 2022 Global Relief Model**, 60 arc-second grid (bedrock elevation), NOAA NCEI, DOI 10.25921/fd45-gt74 | Terrain under the vertical section of the Route screen; the subset is downloaded by `scripts/phase7_panel_terrain.py` and kept outside the repository | Public domain (U.S. Government work); NCEI asks for a citation. Source, date and SHA-256 in [`awr/panel/vendor/LICENSES.md`](../awr/panel/vendor/LICENSES.md). |
| **MapLibre GL JS** 5.24.1 (UMD build) | Maps | BSD-3-Clause. Version 5.24.1 and not 6.x because 6.x is ES-module only and does not load from `file://`. |
| **GSAP** (core) 3.13.0 | Motion | GSAP Standard «no charge» licence (effective 2025-04-30); bundled unmodified with its header. The licence page does not address redistribution inside a zip explicitly; the zip goes to people chosen by its owner. |
| **Geist** and **Geist Mono** (Vercel) 1.3.1 | Typefaces, loaded with `@font-face` from the bundle | SIL Open Font License 1.1 (`awr/panel/vendor/OFL-Geist.txt`). |

The weather inputs (IFS ENS, GEFS, METAR, PIREP, IGRA, IAGOS, ERA5, OpenSky) and their attributions are in
[`DATA_LICENSES.md`](DATA_LICENSES.md); the AIP runway data are credited on every airport screen.

### 0-6 h closed test in the Summary tab

The Summary tab ends with a compact block, "Nowcasting 0-6 h · closed test 2025", that reads the same `static/nowverif` block as the Verification tab (`summary.js`, `AWR.nowSummarySection`). Only when the state is `opened` it shows, per hazard (wind and fog), the overall reading (`success[hazard].reading`, `bss_vs_P`, `against_P`, `against_rival`) and the six principal contrasts H1-H6 as the block gives them, with the labels `nowcast.label.test` and `nowcast.label.research` and a link to the full block in Verification. `pending` shows the pending label, `unavailable` a neutral notice, anything else nothing. No figure is computed in the browser.

### 0-6 h block in the Verification tab

The results block of «Does it work?» has a section "Nowcast, 0 to 6 h: closed test" (`awr/panel/nowverif.py`, `static/nowverif`), the same block the Summary tab reads. It has figures only when `results/phase8/test_opened.json` records a completed opening and every output file is byte for byte the one recorded; before that it is `pending`, and if a file does not match it is `unavailable`, with no figure in either case. When opened it shows the six principal contrasts H1-H6 (Brier difference, interval, adjusted p, reading), the skill against climatology by lead, reliability, scores, the contribution of each airport and the coverage by contrast. Nothing is computed in the browser or in the block: every value is that of the CSV or of `summary.json` of the opening. Details of the test: [`nowcast.md`](nowcast.md).

### Labels of the 0-6 h nowcast

The panel carries these texts for the 0-6 h nowcast (`nowcast.label.*` in `awr/panel/data/i18n.en.json`):

| Key | Text |
|---|---|
| `line` | Nowcast · updated {time} UTC |
| `daily` | daily model B expressed per hour (declared mapping, verified only as the +1..+6 h reference) |
| `research` | Research project; not an operational service. Satellite: EUMETSAT |
| `test` | closed test for the nowcast; labels not blind (seen in phase 7) |
| `pending` | no evidence yet: test pending |
| `view_only` | view only, not the model input |
| `no_satellite` | satellite unavailable: model without satellite |
| `l2` | cloud mask and cloud-top height only; no infrared night-fog channel |
| `persistence` | the nowcast does not beat persistence here |

### 0-6 h nowcast on the Summary map

When the last emission (`nowcast/latest`) is at most 90 min old on the browser clock and the slider hour is one of its leads (t0+1 h..t0+6 h, by whole hours), the map marks show the nowcast p of that lead for wind and fog (`served` N or P, shown in the tooltip and the card with the valid hour), a label "Nowcast · updated HH:MM UTC" appears over the map, and the ring of each mark follows the wind p of that lead (the small fog mark its fog p). A `null` entry is no data; it is never filled from the daily model. Outside that window, with an older emission or none, the marks are the daily model as before. p is taken as published; nothing is computed in the browser. To see it with an old emission, override the clock in the browser console, e.g. `Date.now = () => Date.parse('2026-12-08T10:40:00Z')`, then move the slider to a lead hour.

### The maps: runway marks, wind and the flight into an airport

Spain (Summary). Each airport is a small disc (64 px; 56 on a narrower map; 46 on a phone and in the Canary inset) with its real runways drawn from `static/runways`
(`web/js/runwaymark.js`: true headings, positions and lengths scaled to fit, a strip is never thinner than 3 px, two almost parallel runways are kept apart, a white
dashed centre line where there is room). The **ring** carries the wind risk of the day (colour, the class shape at the top, and a thickness that grows with the
probability); a small separate mark on the ring is the fog of the next night. The **arrow** across the disc is the ground wind of the slider hour (the median of
the members the map already used), pointing the way the wind goes (the text says where it comes from, «from 330°»), in three steps (under 10 kt, 10 to 20, over 20)
and sliding gently along its direction. Under the disc: the code, the speed in kt from 768 px, and the probability only where it is 10 % or more. Marks that would
overlap are pushed apart on the screen (never more than about two thirds of a disc) with a thin leader to the true position. The moving field is the wind at cruise
altitude (FL300 to FL390, about 10 km), coloured by speed in one ramp (blue to cyan to white, `AWR.wind.RAMP`) and explained in the legend, which also says that the arrows
are at ground level; there is no gridded ground wind and none is interpolated. The base map is dark with land clearly lighter than sea; offline, and at the zoom of the
whole peninsula before the tiles arrive, the land and the coast are drawn from the embedded coastline (`static/coast`, closed into polygons by
`AWR.runwaymark.landPolygons`). The particles start when the map has drawn (or after 3.5 s), lower their number if frames are slow, and stop when the tab is hidden or the
map is off screen. Choosing an airport flies the camera down to its runways (about 1.2 s) and the airport screen opens on that same view (reduced motion: direct change).

Airport. The orthophoto is darkened and slightly desaturated; each runway is a wide strip with an edge glow, a dashed centre line and threshold bars, and each half is
coloured by the class of the wind at that end against the limits the panel already uses (`A.limitClass`: fine, close, over, with the class shape and a word) for the
ends the airport's rule looks at; the other runways stay neutral. The number of each end is a plate in large type. From the middle of the main runway (the longest of the
event's) an arrow at right angles shows the crosswind in knots («11 kt crosswind») with the limit as a tick on the same line. The wind streaks are parallel, with a bright
head and a fading tail; their speed, length and density grow with the wind, their speeds spread between the p10 and the p90 of the members, and a gust is a brief faster
pulse. The wind rose is a slim strip under the map (from where, speed, gust, spread, and «uncorrected members» once, in small type). The view fits every runway end with
padding at each width. Fog mode keeps the veil. Reduced motion: still arrows instead of streaks, and no sliding.

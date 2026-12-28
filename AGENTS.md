# AGENTS.md · Aviation Weather Risk

Guide for anyone contributing to this repository, human or AI assistant. Load only what you need: the documents in
`docs/` are 10 to 70 KB each, so search first and read by sections.

## What this is

A research project that turns ECMWF and NOAA ensemble forecasts into verified probabilistic aviation-weather risk for
12 Spanish airports and Spanish airspace: runway crosswind, fog and low visibility, icing, clear-air turbulence and
conditions favourable to persistent contrails. It is educational and **not operational**.

## Layout

| Path | Contents |
|---|---|
| `awr/` | Code by hazard (`crosswind*`, `fog*`, `icing*`, `turbulence`, `contrails`), model selection and freezing (`m3_*`, `m4_*`), prospective evaluation (`prospective_*`), SHA-256 custody (`custody.py`, `frozen_refs.py`), the 72-hour panel (`panel/`), the 0-6 h nowcast (`nowcast/`), data sources (`sources/`, `upper/`) |
| `examples/` | A runnable quickstart on a small sample: start here (`python examples/quickstart.py`) |
| `tests/` | pytest. Marker `data`: needs local data or network (skipped when there is none). Marker `slow`: over 10 minutes (deselected by default) |
| `results/` | Results and custody manifests (`results/*/custody_manifest.json`) |
| `docs/` | Protocols, results and sources (index below) |
| `scripts/` | Command-line entry points for each phase, plus checks |

Raw data are not in the repository. Set `AWR_DATA_DIR` to the folder that holds them (default
`~/data/aviation-weather-risk`); the daily collectors write there and must not be edited by hand.

## Commands

- Install: `pip install -e ".[ml,dev]"` (versions: `requirements.txt`, `requirements-lock.txt`, `requirements-full-lock.txt`)
- Lint: `ruff check .`
- Tests without data (the same as CI): `pytest -q -m "not data and not slow"`. Plain `pytest -q` also works without data.
- Relative-link check: `python scripts/check_links.py`

## Scientific rules (not negotiable)

- **Protocol before data.** Protocols (`docs/*protocol*.md` and their addenda) are frozen before test data are seen. A later
  change is a dated amendment in its own document, never a silent edit.
- **Custody.** Sealed test data and frozen models are verified by SHA-256 (`awr/custody.py`, manifests in `results/`). Do not
  modify files pinned by the manifest of a closed phase.
- **`--final` runs.** They open the sealed test: once per phase, after its gates pass, never to explore.
- **Honest results.** With confidence intervals, against the declared reference, with limitations visible. No result is
  described as better than its numbers say. Prospective windows are sealed before the observation exists but are not
  blind to the author.
- **Bilingual docs.** A change to `README.md` or `docs/phases.md` is mirrored in `README.es.md` or `docs/phases.es.md`.

## Amendment or changelog (from 2026-12-08, phase 8 and v2.0)

Ask first: **can this change alter any number of the result?**

- **Yes**: a dated formal amendment. Examples: which data or cases enter, metrics, training and test periods, event
  thresholds, the models compared, references, exclusion rules.
- **No**: no amendment and no review round; one dated line in `docs/CHANGELOG-ops.md` saying what changes and why. Examples:
  memory, retries, timings and download speed, logs, child processes, what is only shown in the panel.

If in doubt, it is operational unless it touches data, metrics or models. A limit (memory, compute hours, download time)
that forces different data, models or seeds is a **yes**. Amendments A1 to A4 are not rewritten; the procedure note is in
section 11 of `docs/nowcast_protocol_annex_g0.md`.

## Index of `docs/`

| Document | Read it for |
|---|---|
| `phases.md` (ES: `phases.es.md`) | History and status of each phase: the entry point |
| `crosswind.md`, `sources_phase1.md` | Hazard 1: crosswind at LEMD and LEMG; verified sources |
| `phase2_protocol.md`, `phase2_results.md` | Post-processing that learns from past errors |
| `phase3_protocol.md`, `fog.md`, `sources_phase3.md` | Fog, low visibility and LVP |
| `icing.md`, `icing_europe.md`, `phase4_iagos_protocol.md` | Icing: US pilot reports and IAGOS over Europe |
| `turbulence.md` | Clear-air turbulence |
| `contrails.md`, `contrails_iagos.md`, `contrails_opensky.md`, `phase6_*`, `v2-contrails-scope.md` | Persistent contrails: ISSR, IAGOS, OpenSky traffic, addenda, v2 scope |
| `sources_upper_air.md`, `upper_air_schema.md` | Upper-air data and schema |
| `airports_protocol.md`, `airports_results.md`, `sources_phase7_airports.md` | Phase 7: closed test at the 12 airports |
| `panel.md`, `nowcast.md` | The 72-hour panel; the 0-6 h nowcast |
| `taf_comparison_protocol.md` | Comparison with the official TAF (amendment E-7) |
| `data_sources.md`, `DATA_LICENSES.md` | Source audit and licences |
| `archive/` | Superseded drafts: do not load unless asked |

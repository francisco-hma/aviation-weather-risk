# Aviation Weather Risk

Calibrated probabilities of weather hazards for aviation, built from multi-model
ensemble forecasts and verified against real observations.

> **Status: phase 0 of 8 (data audit and infrastructure).** No hazard model is
> published yet. This README describes the scope, the data that actually exists
> (audited, not assumed) and the roadmap. Each later phase adds one hazard with its
> own method, verification and figures.

## 1. Problem

Much of aviation meteorology still works with single deterministic forecasts:
"wind 25 kt at 18 UTC". Decisions such as alternates, fuel, runway configuration,
de-icing or flight level are better served by a **reliable probability**:

- *P(crosswind > 20 kt on the best runway at LEMD tomorrow 18 UTC) = 0.35*
- *P(persistent-contrail region at FL360 along this route) = 0.7*

A probability is only useful if it is **calibrated** (events forecast at 30 %
happen about 30 % of the time) and **sharp** (it departs from climatology when the
weather allows). This project builds such probabilities from pooled ensembles of
several global models, corrects them statistically and proves their calibration
with the Brier score, the Brier skill score, the CRPS and reliability diagrams.

## 2. Scope: five hazards

| # | Hazard | Where | Verification truth |
|---|---|---|---|
| 1 | Crosswind and gusts on the most favourable runway | Madrid-Barajas (LEMD), Málaga (LEMG) | METAR (Iowa Environmental Mesonet archive) |
| 2 | Low visibility and fog (LVP, CAT II/III) | LEMD, LEMG | METAR visibility and RVR |
| 3 | Clear-air turbulence (Ellrod TI1/TI2, vertical wind shear) | En route, by flight level | PIREPs (public archive covers the US only) |
| 4 | In-flight icing (supercooled liquid water) | En route, by flight level | PIREPs (US) |
| 5 | Persistent contrails (ice supersaturation + Schmidt-Appleman) | En route, by flight level | Radiosondes / satellite contrail datasets where they exist |

A statistical post-processing layer (phase 2) learns each model's errors from the
past, walk-forward, and compares three levels: raw ensemble, logistic regression /
EMOS, and a distributional neural network.

## 3. Data: what actually exists

The full, machine-generated audit is in [`docs/data_sources.md`](docs/data_sources.md)
(produced by [`scripts/audit_data_sources.py`](scripts/audit_data_sources.py)).
The findings that shape the design:

- **Real ensemble members are archived.** The dynamical.org Zarr archives hold
  every member of ECMWF IFS ENS (51 members) and NOAA GEFS (31) from October 2020,
  and ECMWF AIFS ENS (51, machine-learning based) from July 2025. Surface
  hazards can therefore be backtested on several years of *real* members rather
  than on members rebuilt from a mean and a spread.
- **Upper-air ensembles exist only for some models.** Through Open-Meteo, only
  ECMWF IFS and AIFS provide pressure-level variables per member, and its quota
  (which scales with members × locations) rules out gridded downloads. Pressure-level
  members for IFS ENS (from April 2024, 14 levels) are read from the dynamical.org
  virtual dataset over the ECMWF open-data GRIB archive. The GEFS virtual dataset has
  no pressure levels, so GEFS upper-air members will be read directly from NOAA's
  GRIB archive on AWS (byte-range requests on the `.idx` files).
- **Some models are not archived anywhere.** DWD ICON-EPS, ICON-EU-EPS, ECCC GEPS
  and UKMO MOGREPS-G members are kept by Open-Meteo for only a few days. A small
  private collector, run locally and outside this repository, saves every new run
  for LEMD and LEMG so that these models can be evaluated as the sample grows.
- **PIREPs are a US-only verification source.** The public PIREP archive has
  thousands of reports per day over the US and none over Europe. Turbulence and icing
  will therefore be verified over the US, and that limitation is stated, not hidden.

## 4. Roadmap

Each phase ends with the repository in a self-contained, publishable state: method,
real results and figures, limitations.

| Phase | Content | Status |
|---|---|---|
| 0 | Data audit, member collector, repository skeleton | **done** |
| 1 | Crosswind and gusts at LEMD/LEMG: official runway headings, per-member crosswind on the best runway, A320/B737 limits, METAR verification | next |
| 2 | Post-processing that learns from past errors: raw vs logistic/EMOS vs distributional neural network; Brier, CRPS, reliability; walk-forward; contribution of AIFS | planned |
| 3 | Low visibility and fog: statistical post-processing on ensemble predictors | planned |
| 4 | In-flight icing by flight level | planned |
| 5 | Clear-air turbulence by flight level | planned |
| 6 | Persistent contrails: ISSR + Schmidt-Appleman per member, ADS-B trajectories, flight-level changes | planned |
| 7 | Integrated 72-hour view per airport and route | planned |

## 5. Stack

Python 3.12 · xarray, Zarr and Icechunk (cloud archives read lazily) · pandas,
pyarrow · Open-Meteo Ensemble API · Iowa Environmental Mesonet.

## 6. How to run

```bash
python3.12 -m venv ~/.venvs/awr          # keep the environment outside the repo
~/.venvs/awr/bin/pip install -r requirements.txt
cp .env.example .env                      # optional settings
~/.venvs/awr/bin/python scripts/audit_data_sources.py   # re-run the data audit (~minutes, rate-limited)
```

Large data and caches are written outside the repository (`AWR_DATA_DIR`).

## 7. Limitations (so far)

- Upper-air hazards will have fewer models than surface hazards (IFS, AIFS and GEFS).
- Turbulence and icing verification relies on US PIREPs: no open pilot-report
  archive exists for Europe.
- Models only available from the local collector start their sample on 2026-11-30.

## Data credits

Ensemble data © ECMWF (CC BY 4.0), NOAA (public domain), DWD, ECCC and the Met Office
via Open-Meteo (CC BY 4.0); archives by dynamical.org; METAR and PIREP archives by the
Iowa Environmental Mesonet.

---

Developed with the assistance of AI tools.

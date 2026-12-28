# Upper-air primitives: stored schema (version 2)

Frozen on **2026-12-01**, before any extraction. Shared by phases 4 (icing), 5 (clear-air turbulence) and 6
(contrails / ISSR); it implements section 16 of the phase-4 plan (task S4, "the frozen list of primitives").
The code that enforces it is [`awr/upper/schema.py`](../awr/upper/schema.py) (`validate` rejects any other
column, dtype, level or duplicated key; `tests/test_upper.py` checks this page against the code).
Any change is a **new version**: bump `SCHEMA_VERSION`, update this page, never mix versions in one directory.

Version history: **v1** (2026-12-01, never extracted) was rejected by an independent review (AI reviewer):
no `ICSEV`, no `ICIP` at 300 hPa, icing T/RH without a level on the low-pressure side of 400 hPa
(FL240 ≈ 393 hPa), no CAT level above 150 hPa (FL450 ≈ 147 hPa), contrail levels without two-sided
neighbours, no Spanish route cells (the Canary corridor lies outside the Iberian box), member values only
at stations, gaps (HTTP 404) not kept after the monthly merge, GEFS `RH` phase and `ICIP`/`ICSEV` scaling
unchecked. **v2** fixes all of them (below).

## Principles

- **Streaming.** One member and one lead of one init are decoded at a time (byte-range reads of single GRIB2
  messages from `s3://noaa-gefs-pds`); the grids are discarded as soon as the primitives are derived. No GRIB
  file and no grid is ever written to disk.
- **Only derived values are stored**: point values at grid cells, horizontal derivatives that need the
  neighbouring grid points (they cannot be recomputed once the grid is gone), and ensemble summaries for the
  Iberian box. Indices that need only per-level values (vertical shear, N², Richardson number, Ellrod TI1/TI2,
  icing algorithms, Schmidt-Appleman) are **not** stored: they are rebuilt from the primitives, so variants
  can be tested without downloading again.
- **Cells, not reports.** Every point is reduced to its nearest GEFS 0.5° grid point (`ilat`, `ilon`); reports
  in the same cell share rows. Dynamic points (PIREP positions) are read with only `valid`, `lat`, `lon`,
  `fl_ft`, `dup`: the extractor never opens intensity columns.
- **Resumable** per init and per month; zstd parquet under `$AWR_DATA_DIR/upper/{job}/{table}/{YYYY-MM}.parquet`
  (default `~/data/aviation-weather-risk`); finished inits wait in `_parts/` until their month is complete.
  The run stops (exit code 3) when less than **1.5 GB** is free.
- **Gaps are never forgotten.** A member-lead whose file is absent (HTTP 404) is listed in
  `upper/{job}/_manifest/{YYYY-MM}.json` (`{"inits": {init: {"missing": [[lead, member], ...], "attempts": n}}}`);
  later runs re-extract the affected leads (all members, so the box summaries are rebuilt) until the gap is
  filled or 3 attempts have been made (`MAX_ATTEMPTS`, a design choice). Remaining gaps stay listed and are
  shown by `python -m awr.upper status`.

## Source and grid

GEFS v12, 0.5° (`pgrb2ap5` + `pgrb2bp5`), 31 members (`gec00` = member 0, `gep01..gep30` = 1..30), 00 UTC
runs, layout from 2020-09-24 ([sources_upper_air.md](sources_upper_air.md) section 1.4). Grid 361 × 720,
latitude 90 → −90 (`ilat` 0..360), longitude 0 → 359.5 (`ilon` 0..719); the decoder checks variable, level
and grid of every message. Every field of v2 was checked present in the `.idx` of 2024-10-01 (both files).

### Measured conventions (2026-12-01)

- **GEFS `RH` reference phase.** Compared with RH computed from `SPFH`, `TMP` and p (Murphy and Koop 2005)
  over all grid points of member 0, lead 24 h, inits 2021-07-01, 2024-10-01 and 2025-01-15, at 850-200 hPa
  (points with 5 % < RH < 95 %): for T ≥ 0 °C the median |RH − RH_water| is 0.09-0.12 % (vs 2.8-6.9 % for
  RH_ice); for T < −20 °C the median |RH − RH_ice| is 0.15-0.92 % (vs 11.8-18.9 % for RH_water); between
  0 and −20 °C neither matches (medians 0.7-3.6 %). So **GEFS `RH` is over water above 0 °C, over ice below
  −20 °C and a blend in between** (consistent with NCEP post-processing; the weights of the blend were not
  read from documentation). Consequences: humidity w.r.t. a fixed phase must come from `SPFH` (stored in
  both jobs); T/RH icing thresholds taken from papers must state which RH they assume (T2).
- **`ICIP`**: NCEP GRIB2 Table 4.2-0-19 lists parameter 20 "Icing", units "%", abbreviation ICIP
  (<https://www.nco.ncep.noaa.gov/pmb/docs/grib2/grib2_doc/grib2_table4-2-0-19.shtml>, read 2026-12-01), but
  the decoded values are 0-1 (2024-10-01: max 0.636 at 400 hPa, 1.0 at 800 hPa, 0.269 at 300 hPa) and NaN
  under the terrain (9 % of the 800 hPa grid). Stored as decoded; read as a 0-1 potential, the "%" of the
  table notwithstanding (not resolved from documentation).
- **`ICSEV`**: decoded values {0, 1, 2, 4, 5}. Table 4.2-0-19 lists parameter 234 "Icing Severity",
  "non-dim"; the values match NCEP Code Table 4.207 "Icing" (0 None, 1 Light, 2 Moderate, 3 Severe,
  4 Trace, 5 Heavy). The link between parameter 234 and Table 4.207 is evident, not documented. ICSEV is a
  **code, not a quantity**: never interpolated; `awr.physics.icing.icsev_rank` gives the ordinal used
  (design choice: Trace < Light < Moderate < Severe = Heavy) and `bracket_max` takes the max over the two
  bracketing levels.
- The decoder (`gribberish`) has no name for ICIP/ICSEV (reports "missing"); for those two the level and the
  `.idx` record identify the message.

The IFS ENS virtual archive is an optional complement (`awr/upper/ifs.py`, 0.25°, 51 members, no `ICIP`/
`ICSEV`, 400/600/150 hPa only from the 2025-01-14 12 UTC init); its output would go to `upper/{job}_ifs/`.

## Jobs

| job | plan lane | fields per member and lead | leads (h) | tables |
|---|---|---|---|---|
| `contrails` | J6 (phase 6) | `TMP`, `SPFH`, `RH` at 350/300/250/200/150 hPa (15) | 24, 36 | `contrail_points`, `contrail_box` |
| `icing_cat` | U1 (phases 4-5) | `TMP`, `RH`, `SPFH` at 850/800/700/600/500/400/300; `ICIP`, `ICSEV` at 800/700/600/500/400/300; `UGRD`, `VGRD`, `HGT` at 400/300/250/200/150/100; `TMP` at 250/200/150/100 (55) | 24, 30, 36, 42, 48 | `icing_points`, `cat_points` |

| `icing_iagos` | phase-4 IAGOS addendum (schema **v3**, additive) | `TMP`, `RH`, `SPFH` at 850/800/700/600/500/400/300 (21); `ICIP`, `ICSEV` at 800/700/600/500/400/300 (12); plus `PRES` at the surface, control member only | 24, 30, 36, 42, 48 (only the leads with a profile layer within ± 3 h) | `icing_points`, `surface_points` |

### Schema v3 addition (`icing_iagos`)

Version 3 only **adds** the job `icing_iagos` and the table `surface_points`; it changes nothing in the
version 2 jobs, tables or directories (`SCHEMA_VERSION` stays "2" for them; only files of `icing_iagos` carry
`schema_version` "3" in their parquet metadata and manifests; the two versions are never mixed in one
directory). Points are the centres of the 50 hPa layers of IAGOS ascent / descent profiles
(`awr/upper/iagos_points.py`: position, time and pressure only), rounded to GEFS cells, `tol_h` = 3,
`radius` = 1, one init per day at 00 UTC listed with `--inits` (the days and leads that have a layer). No
route or station cells. Output `upper/icing_iagos/`; `surface_points` holds the control member's `PRES`
(`pres`, Pa) at the same cells and leads, to mask levels below the terrain.

Targeted contrail runs of the phase-6 IAGOS step use the version 2 `contrails` job unchanged, with an explicit
init list (`--inits`), a separate directory (`--job-dir`, e.g. `upper/contrails_iagos_iberia/`) and, for the
France strip, `--box 44,52,-10,10 --no-fixed` (summaries only: `contrail_box`, no `contrail_points`).

### Vertical coverage and edge rules (no extrapolation anywhere)

| quantity | stored levels | targets covered by ln-p interpolation | rule outside |
|---|---|---|---|
| icing T, RH, q | 850 … 300 | 850-300 hPa, i.e. FL050 (843 hPa) to FL300 (301 hPa); FL240 (393 hPa) lies between 400 and 300 | NaN |
| `ICIP` (continuous) | 800 … 300 | 800-300 hPa | NaN: **reports with p > 800 hPa (below about FL064) have no ICIP/ICSEV**; the N level and anything using ICIP/ICSEV is evaluated only for p ≤ 800 hPa, and that restriction is part of the phase-4 protocol |
| `ICSEV` (code) | 800 … 300 | max of the two bracketing levels (`bracket_max`) | NaN, same domain as ICIP |
| CAT u, v, T, Z and derivatives | 400 … 100 | 400-100 hPa: FL240 (393 hPa) and FL450 (147 hPa) both bracketed | NaN |
| contrail T, q, RH | 350 … 150 | the targets 300/250/200 have a neighbour on each side; ± 25 hPa sounding windows inside 350-150 | NaN |

## Points

- **Spanish routes** (both jobs, every init and lead): great circles LEMD-LEBL, LEMD-LEMG and LEMD-GCLP of
  the phase-4 plan (not ATS routes), sampled every 20 km and reduced to their cells (LEMD/LEMG from
  `awr.config.SITES`; LEBL/GCLP from OurAirports, read 2026-12-01). The LEMD-GCLP corridor reaches 28 °N,
  outside the Iberian box. Member values are stored at these cells in `icing_points`, `cat_points` and
  `contrail_points`, so the route products and any member-level model (logistic, boosting, combinations)
  can use per-member features paired across levels.
- **IGRA2 stations** (`contrails`): the eight Spanish stations reporting in 2020-2026 (IGRA2 station list read
  2026-12-01: La Coruña 08001, Santander 08023, Barcelona 08190, Madrid 08221, Mallorca-Son Bonet 08302,
  Huelva 08383, Murcia 08430, Tenerife-Güímar 60018).
- **Iberian box** (`contrails`, summaries only): 35.0-44.5 °N, 10.0 °W-4.5 °E (design choice: mainland,
  Portugal, Balearics).
- **PIREP cells** (`icing_cat`): reports inside the CONUS box of the audit (24-50 °N, 125-66 °W), not flagged
  `dup`, with an ISA pressure of their flight level in 850-150 hPa, within ± `tol_h` = 2 h of each valid time
  (so the ± 2 h sensitivity needs no new download), expanded by `radius` = **1** (the 3 × 3 block of the
  plan's "maximum in 3 × 3 cells" sensitivity; the nearest cell is the centre). Both are the CLI and queue
  defaults and are recorded in the parquet metadata.
- The point → cell mapping of fixed points is written to `upper/{job}/points.csv` (`point_id`, `kind`,
  `lat`, `lon`, `ilat`, `ilon`, `grid_lat`, `grid_lon`).

The `icing_cat` queue waits until the PIREP files reach 2026-11: route cells alone would make every init
non-empty, and an init extracted before its PIREPs exist would lack the report cells.

## Tables

Keys of the per-member tables: `init_time` (UTC), `lead_h`, `valid_time` (UTC), `member`, `ilat`, `ilon`,
`grid_lat`, `grid_lon` (°, float32), `level_hpa`. Rows whose values are all missing are not written.

| table | levels (hPa) | value columns (float32) |
|---|---|---|
| `icing_points` | 850, 800, 700, 600, 500, 400, 300 | `t` K, `rh` % (GEFS, blended phase), `q` kg/kg, `icip` (0-1 as decoded), `icsev` (code); `icip`/`icsev` NaN at 850 |
| `cat_points` | 400, 300, 250, 200, 150, 100 | `u`, `v` m/s; `t` K; `gh` gpm; `dudx`, `dudy`, `dvdx`, `dvdy` s⁻¹; `dtdx`, `dtdy` K/m; `dzdx`, `dzdy` gpm/m |
| `contrail_points` | 350, 300, 250, 200, 150 | `t` K, `q` kg/kg, `rh` % (GEFS), `rhi`, `rhw` (fractions from `t`, `q`, p with Murphy and Koop 2005) |
| `contrail_box` | 350, 300, 250, 200, 150 | per cell, over members: `n_members`; `rhi_mean`, `rhi_sd`, `rhi_min`, `rhi_max`, `rhi_q10/25/50/75/90`; `f_rhi_ge090/095/100/105` (fraction of members with RHi ≥ 0.90 ... 1.05); `t_mean`, `t_sd`, `q_mean`; `f_sac_eta30/40` (fraction satisfying Schmidt-Appleman with propulsion efficiency 0.3 / 0.4); `f_pc_eta30/40` (Schmidt-Appleman and RHi ≥ 1 in the same member) |

| `surface_points` (v3) | surface | `pres` Pa: GEFS `PRES:surface` of the control member (no `member`, no `level_hpa`; key: `init_time`, `lead_h`, `ilat`, `ilon`) |

The `contrail_box` table has no `member` column (key: `init_time`, `lead_h`, `level_hpa`, `ilat`, `ilon`).

### Horizontal derivatives (`cat_points`)

Centred differences on the 0.5° grid (longitude periodic), computed on the whole level and then sampled.
The four velocity-gradient components include the spherical metric terms
([`awr/physics/kinematics.py`](../awr/physics/kinematics.py)):

- `dudx` = (a cos φ)⁻¹ ∂u/∂λ − v tan φ / a, `dvdx` = (a cos φ)⁻¹ ∂v/∂λ + u tan φ / a, `dudy` = a⁻¹ ∂u/∂φ, `dvdy` = a⁻¹ ∂v/∂φ;
- so divergence = `dudx + dvdy`, relative vorticity = `dvdx − dudy`, stretching deformation = `dudx − dvdy`,
  shearing deformation = `dvdx + dudy`, total deformation = √(DST² + DSH²); absolute vorticity adds
  f = 2Ω sin φ.

What this allows without a new download: Ellrod TI1/TI2, vertical wind shear, bulk N² and Richardson
number between adjacent levels, Brown-type indices (vorticity and deformation), wind × deformation,
horizontal temperature gradient (and potential-temperature gradient on the isobaric surface, ∇θ =
(p₀/p)^κ ∇T), geostrophic wind from ∇Z. What it does **not** allow: anything needing second horizontal
derivatives (Laplacians, 3-D frontogenesis with tilting terms), derivatives at other points than the stored
cells, vertical velocity, cloud water, or levels not listed above.

## Disk and time

Measured by the pilot (`python -m awr.upper pilot`); v1 runs on 2026-11-30 23:47 and 23:58 UTC, v2 run on
2026-12-01 (see the next table), on the project Mac while other downloads were running, one HTTP keep-alive
session per thread. Merging byte ranges across gaps up to 1 MB was slower in v1 (76-198 s instead of 25-34 s
for the same 31 member-leads; 116 MB instead of 51 MB): the link, not latency, is the limit, so `max_gap`
stays 0.

v2 pilot (init 2024-10-01 00 UTC, run 2026-12-01 00:06 UTC, 6 threads, `max_gap` 0; the machine was also
running the test suite and other downloads, so these times are pessimistic: mean 2.04 s per range request
against 0.74 s in the v1 run):

| measurement | value |
|---|---|
| `contrails` (15 fields), 1 lead × 31 members, 70 station/route cells + 600 box cells | 102.1 s = 3.29 s per member-lead; 217 range + 62 `.idx` requests, 83.2 MB; peak RSS 191 MB |
| `icing_cat` (55 fields), 1 lead × 31 members, 3 197 cells (synthetic CONUS lattice with radius 1 + route cells) | 203.9 s = 6.58 s per member-lead; 651 range + 62 `.idx` requests, 277.3 MB; peak RSS 443 MB |
| stored size | `contrails` 0.82 MB per init (2 leads, both tables); `icing_cat` 237 bytes per cell × member × lead (both tables, zstd) |

Arithmetic on those numbers (6 threads, serial in inits): `contrails` every 3 days from 2020-10-01 (751 inits)
42.6 h, 125 GB in transit, 0.6 GB stored; daily (2 252 inits) 127.7 h; `icing_cat` every 13 days
2023-01-01..2026-11-30 (110 inits, 5 leads) 31.1 h, 152.5 GB in transit, and 237 B × cells × 31 × 5 × 110 on
disk (12.9 GB if every valid time had as many cells as the 3 197 of the pilot; the real count depends on the
PIREPs, T0). v1 for comparison: 9 and 34 fields, 0.81-1.09 and 2.30 s per member-lead.

## Physics used at extraction time

Only the `rhi`/`rhw` columns and the `contrail_box` summaries use formulas at extraction time (Murphy and
Koop 2005 saturation pressures; Schumann 1996 Schmidt-Appleman criterion with EI = 1.25, Q = 43 MJ/kg,
c_p = 1004 J kg⁻¹ K⁻¹, ε = 0.622). Their per-member inputs (`t`, `q`) are stored at the station and route
cells, so those columns can always be recomputed there; in the box only the summaries exist.

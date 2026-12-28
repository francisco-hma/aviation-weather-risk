# Vendored libraries of the panel

**The MIT licence of this repository does not cover the files in this folder**: each keeps its own licence (BSD-3-Clause for MapLibre GL JS, with the full text in `LICENSE-maplibre-gl.txt`; SIL OFL for the Geist fonts in `OFL-Geist.txt`; see the table and the sections below for the rest).

| File | Library | Version | License | SHA-256 |
|---|---|---|---|---|
| `maplibre-gl.js` | MapLibre GL JS (UMD build) | 5.24.1 | BSD-3-Clause | `a9c9e2aa36d4d5b63b131f27c1272f1a28883eeecc0eddd1e0dbfae4033bc7c9` |
| `maplibre-gl.css` | MapLibre GL JS (styles) | 5.24.1 | BSD-3-Clause | `ab1e70d59ec40465bae7e7030da2f3ccf28133fd502e62bd598eefbadfd7a732` |

Source: <https://github.com/maplibre/maplibre-gl-js/releases/tag/v5.24.1> (files `dist/maplibre-gl.js` and `dist/maplibre-gl.css`),
checked in task T1 (2026-12-02).  Full licence text: [`LICENSE-maplibre-gl.txt`](LICENSE-maplibre-gl.txt) (copy of <https://github.com/maplibre/maplibre-gl-js/blob/v5.24.1/LICENSE.txt>).

**Why 5.24.1 and not 6.x.**  The 6.x series is ES-module only and does not load from `file://` in Chrome or Safari, and the panel is
opened by double click.  Do not update while the panel is opened from disk (`fase7-t1-prueba.md`).

BSD 3-Clause License. Copyright (c) MapLibre contributors.  Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met: (1) redistributions of source code must retain the
copyright notice, this list of conditions and the following disclaimer; (2) redistributions in binary form must reproduce the
copyright notice, this list of conditions and the following disclaimer in the documentation and/or other materials provided with the
distribution; (3) neither the name of the copyright holder nor the names of its contributors may be used to endorse or promote
products derived from this software without specific prior written permission.  THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND
CONTRIBUTORS "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES ARE DISCLAIMED.  (Abridged: the text at the link above governs.)

## Map data and base map (used online only)

* Base map style: OpenFreeMap "Dark" (<https://openfreemap.org>), no key; read the terms of service on 2026-12-02: attribution required.
* Map data: OpenMapTiles (<https://www.openmaptiles.org>), data from OpenStreetMap (ODbL, <https://www.openstreetmap.org/copyright>).
* Embedded coastline (offline fallback): Natural Earth, public domain.

## Orthophoto of the airport screen (online only)

* **PNOA orthophoto, IGN (Instituto Geográfico Nacional de España).**  WMTS `https://www.ign.es/wmts/pnoa-ma`, layer
  `OI.OrthoimageCoverage`, tile matrix set `GoogleMapsCompatible` (Web Mercator, JPEG, to level 19), no key.  Read on 2026-12-02:
  the service's capabilities say `Fees: No se aplican condiciones` and `AccessConstraints: CC BY 4.0 scne.es`; the IGN licence document
  (`https://www.ign.es/resources/licencia/Condiciones_licenciaUso_IGN.pdf`, Orden FOM/2807/2015) requires the attribution to be shown
  visibly, legibly, at the foot of the map or image, with the formula of the service's `AccessConstraints` (a hyperlink to the
  producers' address where feasible).  The panel shows "Orthophoto: PNOA, Instituto Geográfico Nacional de España · CC BY 4.0 scne.es"
  under every airport map.  The orthophoto is shown darkened and desaturated on screen (the runways are drawn on top as separate vector layers).
* The service sends no CORS header, but MapLibre 5.24.1 draws it as a raster source from `file://` (tested in Chrome, 2026-12-02).
  If the tiles do not load the map falls back to the OpenFreeMap dark base map and then to a plain background.

## Fonts and motion (added in the redesign, 2026-12-02)

| File | Library | Version | License | Source |
|---|---|---|---|---|
| `Geist-Variable.woff2`, `GeistMono-Variable.woff2` | Geist and Geist Mono (Vercel) | npm `geist` 1.3.1 | SIL Open Font License 1.1 (`OFL-Geist.txt`, "Copyright 2026 The Geist Project Authors") | <https://github.com/vercel/geist-font> |
| `gsap.min.js` | GSAP core | 3.13.0 | GSAP Standard "no charge" License, effective 2025-04-30, last modified 2025-05-30 (<https://gsap.com/standard-license>) | npm `gsap` 3.13.0 via jsDelivr |

* The fonts are loaded from `assets/vendor/` with `@font-face` (the panel works from `file://` without a network).
* GSAP: read on 2026-12-02.  Commercial use is covered; the only prohibited uses are tools that compete with Webflow's visual animation builders
  and removing GSAP's notices (the file is bundled unmodified, with its header).  The page does not address redistributing the file inside a zip
  explicitly; the panel's zip goes to people chosen by its owner and carries the file unmodified with this notice.

## Terrain of the Route section (data, not a library; added 2026-12-02)

* **ETOPO 2022 Global Relief Model, 60 arc-second grid (bedrock elevation)**, NOAA National Centers for Environmental Information (NCEI).
  DOI <https://doi.org/10.25921/fd45-gt74>.  Public domain (U.S. Government work); NCEI asks for a citation: *NOAA National Centers for
  Environmental Information. 2022: ETOPO 2022 15 Arc-Second Global Relief Model. NOAA NCEI. DOI 10.25921/fd45-gt74.*
* Source read: OPeNDAP of the NCEI THREDDS server,
  `https://www.ngdc.noaa.gov/thredds/dodsC/global/ETOPO2022/60s/60s_bed_elev_netcdf/ETOPO_2022_v1_60s_N90W180_bed.nc`, variable `z`, rows
  6960-8100 and columns 9600-11160 (26-45 N, 20 W-6 E), fetched on **2026-12-02** by `scripts/phase7_panel_terrain.py fetch`.
* The subset is kept outside the repository, in `$AWR_DATA_DIR/static/etopo/etopo2022_60s_panel_domain.npz` (2.7 MB, int16 metres) with
  `SOURCE.json`.  SHA-256 of that file: `611fbadecbde87988475f3ef376e9ad6ef0e862677ae11b3ce58cb28c20bf53d`; of the 1 141 x 1 561 float32 values
  as the server sent them (big endian): `d1f0f267e336469a3ca42fe114db5e36a7a65a1ec7c5604d761c032efa26c0da`.
* In the site (`data/static/terrain.js`) the grid is made coarser by taking the **highest** cell of every 0.05 degree box; the sea is 0.  The
  section pins the terrain to the aerodrome elevation within 10 km of each airport.  Aerodrome elevations: the highest threshold or
  touchdown-zone elevation of the AIP runway table (`awr/data/runways_spain.json`), and for LEMD and LEMG, which that file does not carry, the
  ETOPO elevation at the reference point (shown as `ETOPO`, not AIP).

# AGENTS.md · Aviation Weather Risk

Instrucciones del proyecto para Claude Code y Codex. Las normas generales están en `~/.codex/AGENTS.md`. Aquí solo va lo propio de AWR. Carga lo mínimo y lee por secciones: los documentos de `docs/` ocupan entre 10 y 70 KB.

## Qué es

Proyecto de investigación que convierte ensembles ECMWF y NOAA en riesgo aeronáutico para 12 aeropuertos españoles y el espacio aéreo español: viento cruzado, niebla/LVP, engelamiento, turbulencia y estelas persistentes. Es educativo y no operativo.

## Estructura

| Ruta | Contenido |
|---|---|
| `awr/` | Código por peligro: `crosswind*`, `fog*`, `icing*`, `turbulence`, `contrails`. Además: `m3_*`/`m4_*` (selección y congelación), `prospective_*` (evaluación prospectiva), `custody.py` y `frozen_refs.py` (custodia SHA-256), `panel/` (panel de 72 h), `sources/` y `upper/` (datos) |
| `tests/` | pytest. El marcador `data` necesita datos locales o red |
| `results/` | Resultados y manifiestos de custodia (`results/*/custody_manifest.json`) |
| `docs/` | Protocolos, resultados y fuentes (índice abajo) |
| `~/data/aviation-weather-risk/` | Datos crudos y logs, fuera del repo. El recolector de launchd escribe aquí: no lo toques |

## Comandos

- Lint: `ruff check .`
- Pruebas sin datos (las mismas que en CI): `pytest -q -m "not data"`
- Pruebas completas: `pytest -q`. Guarda la salida larga en un archivo y lee solo el resumen.

## Reglas científicas: no se negocian

- **Protocolo antes que datos.** Los protocolos (`docs/*protocol*.md` y sus addenda) se congelan antes de ver los datos de test. Un cambio posterior es una enmienda fechada en un documento propio, nunca una edición silenciosa.
- **Custodia.** Los datos de test sellados y los modelos congelados se verifican por SHA-256 (`awr/custody.py`, manifiestos en `results/`). No modifiques archivos fijados por el manifiesto de una fase cerrada.
- **Ejecuciones `--final`.** Abren el test sellado: se lanzan una sola vez por fase, después de pasar sus puertas y nunca para explorar.
- **Honestidad de resultados.** Con intervalos de confianza, contra la referencia declarada y con las limitaciones visibles. Ningún resultado se describe mejor de lo que dicen los números.
- **Documentación bilingüe.** Lo que cambie en `README.md` o `docs/phases.md` se refleja en `README.es.md` o `docs/phases.es.md`.

## Enmienda o changelog (desde 2026-12-08, fase 8 y v2.0)

Antes de abrir una enmienda, pregúntate: **¿este cambio puede alterar algún número del resultado?**

- **Sí** → enmienda formal fechada, como hasta ahora. Ejemplos: qué datos o casos entran, métricas, periodos de entrenamiento y test, umbrales de los eventos, modelos que se comparan, referencias, reglas de exclusión.
- **No** → sin enmienda ni ronda de revisión. Una línea fechada en `docs/CHANGELOG-ops.md` con qué cambia y por qué. Ejemplos: RAM, reintentos, tiempos y velocidad de descarga, límites de Kaggle, logs, procesos hijos, lo que solo se muestra en el panel.

Si dudas, es operativo salvo que toque datos, métricas o modelos. Un límite (RAM, horas de Kaggle, tiempo de descarga) que obligue a usar otros datos, modelos o semillas es un **sí**. Las enmiendas A1–A4 no se reescriben. La nota de procedimiento está en la sección 11 de `docs/nowcast_protocol_annex_g0.md` (rama `fase8`).

## Índice de `docs/`: qué leer y cuándo

| Documento | Léelo para |
|---|---|
| `phases.md` (ES: `phases.es.md`) | Historia y estado de cada fase: el punto de entrada |
| `crosswind.md`, `sources_phase1.md` | Peligro 1: viento cruzado en LEMD y LEMG; fuentes verificadas |
| `phase2_protocol.md`, `phase2_results.md` | Postproceso que aprende de errores pasados |
| `phase3_protocol.md`, `fog.md`, `sources_phase3.md` | Niebla, baja visibilidad y LVP |
| `icing.md`, `icing_europe.md`, `phase4_iagos_protocol.md` | Engelamiento: PIREP de EE. UU. e IAGOS en Europa |
| `turbulence.md` | Turbulencia en aire claro |
| `contrails.md`, `contrails_iagos.md`, `contrails_opensky.md`, `phase6_*` | Estelas persistentes: ISSR, IAGOS, tráfico de OpenSky y addenda |
| `sources_upper_air.md`, `upper_air_schema.md` | Datos de altura y su esquema |
| `airports_protocol.md`, `airports_results.md`, `sources_phase7_airports.md` | Fase 7: test cerrado en los 12 aeropuertos |
| `panel.md` | Panel de 72 horas |
| `taf_comparison_protocol.md` | Comparación con el TAF oficial (enmienda E-7) |
| `data_sources.md`, `DATA_LICENSES.md` | Auditoría de fuentes y licencias |
| `archive/` | Borradores superados: no cargar salvo que se pida |

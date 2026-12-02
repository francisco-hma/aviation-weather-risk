# Registro de exposición de la fase 7 (E8)

Fechado 2026-12-01. Bloque M0, auditoría de la puerta G0. Plan: `awr-notes/mejoras-dirigidas-plan-v4.md`, secciones 3 y 13.2.
Un solo propósito: dejar escrito qué se ha visto del periodo de test (2025-01-01 en adelante) y por qué no
cambia ninguna decisión, para que el lector pueda juzgar la independencia del test.

## Entradas de la sección 3

1. **Informe de completitud.** `scripts/fetch_spain_airports.py report` cuenta METAR por año y huecos, también de
   2025-26 (`metar_year_counts` lee solo la columna `valid`), y las pasadas y miembros por año de `ens/` y
   `ens_fog/`. No lee valores meteorológicos, pero enseña el patrón de muestra de 2025-26 de los aeropuertos
   nuevos (`phase7/completeness_spain_airports.{json,md}`). Por eso el final del test y las reglas de inclusión
   están fijados en el plan y no se piden más desgloses de cobertura de 2025+ hasta la apertura.
2. **Revisiones de Codex y redacción de v3 y v4.** Leyeron código, documentos y `frozen_choices.json`.
   Ningún dato de 2025 en adelante.
3. **Pruebas de reproducción de A0 y medida de la errata de la fase 1.** Releen tests ya abiertos (fases 1, 2 y 3).
   No se elige nada con ellas.
4. **`metar/LEZL.parquet` queda sin partir.** Es una entrada del manifest de la fase 3 y del que depende su
   custodia; tiene informes de 2025 en adelante en el mismo fichero. No entra en la lista de entradas autorizadas
   (`results/phase7/custody_manifest.json`, `exceptions`).

## Anotación de LEZL (viento y niebla)

- **Viento.** LEZL es independiente (la fase 1 solo entrenó con LEMD y LEMG). Su METAR de desarrollo sale de la parte
  anterior a 2025 de `metar_ext/LEZL.parquet`, partida por la custodia; la lista autorizada abre esa parte.
- **Niebla.** LEZL no es independiente: es aeropuerto de entrenamiento de la fase 3 (`awr.fog.TRAIN_IFS`).
  Se puntúa aparte, con el rótulo «labels seen in training», fuera de familias y medias.
- **`ens_fog` de LEZL dejados en su sitio por el hash de la fase 3.** 148 ficheros mensuales
  (`ens_fog/ifs/LEZL` y `ens_fog/gefs/LEZL`, 2020-10 a 2026-11) están fijados por el hash combinado de la fase 3
  (`ens_fog (combined, sorted, per-file sha256)`), así que M1 no los movió ni los partió: se registran en `exceptions`. De ellos,
  46 son de 2025-01 en adelante: contienen predicciones del periodo de test, **no están en la lista de
  entradas autorizadas** y ningún código de desarrollo los abre. Solo se les calculó el SHA-256 (bytes, sin
  parsear). Cuando se abra el test, un lector con orden de apertura los leerá por su ruta original.
  `metar/LEZL.parquet` (entrada 4) sigue el mismo criterio.

## Entradas de M1 y M0

5. **Custodia (M1).** 1252 ficheros y 310116956 bytes del test cerrado en
   `$AWR_DATA_DIR/phase7/custody/` (carpetas 0700, ficheros 000), con su SHA-256 en
   `results/phase7/custody_manifest.json`. M1 solo movió bytes, calculó resúmenes y partió los METAR por la
   columna `valid` sin leer valores; el manifest guarda el número de filas de desarrollo y nada del lado cerrado.
6. **Auditoría M0.** Todo dato meteorológico pasó por `DevReader`: METAR de los diez aeropuertos con `valid`
   anterior a 2025-01-01 (E4, E2), ensemble de `ens/` y `ens_fog/` de LEMD, LEMG y (solo `ens_fog`) LEZL anteriores a 2025-01 (calendario de
   casos de E4 y cobertura de E2) y los manifests de las extracciones de altura (solo nombres de campo, pasadas
   y huecos; los PIREP e IGRA solo por esquema y calendario). E4 cuenta eventos **solo** del aprendizaje
   (2020-10-15 a 2024-12-31 en la hora válida); no se contó ningún evento de 2025 en adelante.
7. **E1 y custodia.** E1 compara con `original.sha256` del manifest de custodia y con las rutas esperadas; no abre
   ningún fichero de la custodia ni sus carpetas más allá de comprobar que existen.
8. **Fuentes estáticas.** Para E3 se descargó la línea de costa de Natural Earth 1:10 000 000 (versión 5.1.2, sin
   datos meteorológicos) y para E5 se releyeron las páginas AD 2 del AIP ya guardadas el 2026-12-01
   (`phase7/sources/aip/`); ninguna contiene valores del test.

## Método de los recuentos de E4 (no es exposición; se deja escrito para reproducirlos)

- **Casos.** Los de la sección 4.3: pasadas de las 00 UTC del día D, plazos de 9 a 72 h cada 3 h, con IFS y GEFS
  (cada modelo con `u10`, `v10` y racha finitos en al menos la mitad de sus miembros) y hora válida anterior a
  2025-01-01. El calendario de pasadas y plazos que existen es el
  del propio aeropuerto: cada uno de los diez usa su calendario real de pasadas y plazos IFS + GEFS (ficheros
  `ens/{ifs,gefs}/<ICAO>` de la lista autorizada).
  Consecuencia visible: no hay casos con pasada del 2024-04-01 al 2024-11-12 (IFS sin racha).
- **Etiqueta.** Fórmulas de la sección 4.2 sobre los METAR de la lista autorizada (`valid` < 2025-01-01): indicador
  por informe (g = máx(racha, viento medio); viento variable o sin dirección: xw = tw = g), evento en la hora válida
  t si algún informe de (t - 3 h, t] lo cumple, con al menos 4 informes en la ventana (si no, el caso no existe).
  LEBL, evento de día: solo horas válidas con hora local de Europe/Madrid en [07, 23).
- **Horas y semanas.** `horas_con` y `horas_sin` son horas válidas distintas con y sin evento. Una semana es un
  bloque de 7 días anclado en 2020-10-01 00 UTC; `semanas_con` = bloques con al menos una hora con evento;
  `semanas_sin` = bloques con casos y ninguna hora con evento.
- **Cadena.** Criterio del AIP (solo LEBL, LEPA y LEIB) -> indicador común 20/10 -> 15/10 -> n/r; se para en el primer
  escalón con al menos 20 horas con evento, 20 sin él y 10 semanas con evento. Identificadores: `aip_lebl_dia`
  (cola > 10 kt o cruzado > 20 kt en 24L/24R, 07-23 h locales), `aip_lepa_cola` (cola > 10 kt en 24L/24R),
  `aip_leib_cola` (cola > 5 kt en 24), `comun_20_10`, `comun_15_10`. `event_assignment_detail.csv` guarda cada
  escalón probado.

## Entradas añadidas al cerrar M0

9. **Copias de Kaggle de GEFS 2026-06 a 2026-11.** Las 114 copias descargadas de Kaggle están en
   `$AWR_DATA_DIR/phase7/quarantine_pull/`, **sin leer**. Difieren byte a byte de las del Mac, que son las que están
   en custodia. Decisión del coordinador: se usan las del Mac; al abrir el test se comparan los valores de ambas
   copias antes de puntuar y la diferencia se publica como desviación.
10. **La lista de aeropuertos no es exactamente el top 12 de Aena 2025.** GCRR (Lanzarote, 11.º) no está y LEBB
    (Bilbao, 13.º) sí. Se mantiene la lista congelada y se publica como limitación
    (`docs/sources_phase7_airports.md`, sección 1).

## Límite que se mantiene

El cierre es de etiquetas, no de fechas: los aeropuertos nuevos comparten días y situaciones con LEMD y LEMG, cuyo
2025-26 ya se puntuó (sección 3 del plan).

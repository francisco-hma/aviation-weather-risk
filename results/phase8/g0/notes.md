# Notas para G0

- **Franja local de viento.** LEBL y LEMD (evento E3) solo cuentan los casos cuyo fin de ventana (t_k) cae en [07:00, 23:00) hora local, en etiquetas y en recuentos. `feature_matrix.csv` (T7) debe recogerlo.
- **SPECI.** El texto del archivo IEM no conserva el prefijo METAR/SPECI: su número es «no identificable en IEM», no cero.
- **Recuentos** (`metar_dev_counts.csv`). Día, noche (12 a 12 UTC, niebla) y semana se asignan por t_k. «Sin evento» es la unidad en la que ningún caso lo tiene. Los bloques de 7 días se anclan al inicio de cada tramo.
- **Igualdad por informe, viento** (`metar_parity.csv`, `scripts/phase8_metar_parity.py`, desarrollo 2012-2024, 12 aeropuertos). El indicador del lector de texto difiere del de las columnas de IEM en un máximo del 0,016 % de los informes (LEMD). En todos esos casos el viento decodificado es distinto; con el mismo viento no hay ninguna diferencia. Cada texto se compara con las columnas de su misma fila.
- **Elección de versión**, medida aparte: en desarrollo no hay ningún instante con dos textos distintos, así que quedarse con el COR o con la última fila no cambia nada.

## Series del modelo diario (T4, `daily_series.csv`)

- **A0 de niebla causal**, 2022-07 a 2024-12 (`scripts/phase8_fog_a0.py`, `fog_a0.json`): ajustes S2022, S2023 y S2024 con informes anteriores a su temporada, leídos solo de copias de desarrollo con hash fijado; reproduce lo publicado en las fases 3 y 7 con diferencia < 1e-15. La elección de L1 como modelo es posterior a esos años. LEZL se reconstruye como **descriptivo** (aeropuerto fuente; nunca en vivo).
- **B en LEMD y LEMG**: ausente en el histórico. N7 (niebla) vio sus etiquetas; V5 (viento) no, pero no hay predicciones de origen rodante suyas; E-6 dejó solo agregados para 2025+. En vivo, el B de viento sellado allí son los modelos de la fase 2, no el candidato: ausente. El de niebla sí es N7.
- **Optimismo de selección de B** (plan 2.4): G = V5/N7 se eligió mirando 2023-2024 (`selection_*.json`, nota de M3). D_B en esos años está fuera de muestra respecto al ajuste, pero **no** respecto a la elección. Afecta al mapa D_B, no al test.
- **2025+**: solo probabilidades publicadas. LEZL no tiene niebla; LEMD y LEMG no tienen A0 de niebla en las fuentes autorizadas.
- **Regla de 8 h y niebla**: desde `t_cut` 08:00 UTC la pasada vigente es la del día, cuya noche es la siguiente. Las emisiones desde esa hora no tienen diario para lo que queda de la noche, de 08 a 12 UTC: 12 de los 144 casos de cada noche (emisión y plazo con t_k entre 00 y 12 UTC).
- **Cobertura en vivo** (filas `vivo`): el denominador es el calendario de emisiones desde el día 0 + 8 h, no los manifiestos encontrados; un caso cuenta solo si el lector causal le da diario en su `t_cut`.

### Viento A0 de 2024: dos denominadores (`wind_a0_2024_denominators.csv`)

La tabla preliminar dividía por todas las filas del fichero fuente (24 plazos por pasada, 3-72 h, también fuera de la franja local). La nueva divide por los casos programados (plazos 9-72 h dentro de la franja).

| Aeropuertos | Preliminar: presentes / filas | Nueva: presentes / casos | Faltan en preliminar: solo hueco IFS / solo franja / ambos |
|---|---|---|---|
| LEMD | 2514 / 8784 = 0,286 | 2374 / 5592 = 0,425 | 3444 / 846 / 1980 |
| LEBL | 2496 / 8757 = 0,285 | 2356 / 5592 = 0,421 | 3444 / 837 / 1980 |
| LEMG | 3360 / 8784 = 0,383 | 3080 / 8052 = 0,383 | 5424 / 0 / 0 |
| Los otros nueve | 3333 / 8757 = 0,381 | 3053 / 8052 = 0,379 | 5424 / 0 / 0 |

- El **~0,29** de LEBL y LEMD lo reproduce el denominador **preliminar**: hueco de IFS y franja local a la vez.
- El **~0,38** del resto lo reproducen los dos: solo el hueco de IFS (226 de 366 pasadas, del 2024-04-01 al 11-12).
- La tabla nueva cuenta además como ausentes los casos que el fichero de desarrollo no tiene (pasadas de finales de diciembre de 2024 con hora válida en 2025: 27 en los aeropuertos nuevos sin franja, 18 en LEBL).
- El **0,42** de LEBL y LEMD es del denominador **nuevo**: sin la franja, queda el hueco; sale algo más alto que 0,38 porque los días presentes son de invierno y caben más plazos en la franja.
- El **~0,68** no es de 2024: es LEBL y LEMD en 2023 con el denominador preliminar (solo franja).
- En las filas del fichero no hay ausencias por otra causa. El B de viento tiene el mismo hueco.

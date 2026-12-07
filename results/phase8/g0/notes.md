# Notas para G0

- **Franja local de viento.** LEBL y LEMD (evento E3) solo cuentan los casos cuyo fin de ventana (t_k) cae en [07:00, 23:00) hora local, en etiquetas y en recuentos. `feature_matrix.csv` (T7) debe recogerlo.
- **SPECI.** El texto del archivo IEM no conserva el prefijo METAR/SPECI: su número es «no identificable en IEM», no cero.
- **Recuentos** (`metar_dev_counts.csv`). Día, noche (12 a 12 UTC, niebla) y semana se asignan por t_k. «Sin evento» es la unidad en la que ningún caso lo tiene. Los bloques de 7 días se anclan al inicio de cada tramo.
- **Igualdad por informe, viento** (`metar_parity.csv`, `scripts/phase8_metar_parity.py`, desarrollo 2012-2024, 12 aeropuertos). El indicador del lector de texto difiere del de las columnas de IEM en un máximo del 0,016 % de los informes (LEMD). En todos esos casos el viento decodificado es distinto; con el mismo viento no hay ninguna diferencia. Cada texto se compara con las columnas de su misma fila.
- **Elección de versión**, medida aparte: en desarrollo no hay ningún instante con dos textos distintos, así que quedarse con el COR o con la última fila no cambia nada.

## Series del modelo diario (T4, `daily_series.csv`)

- A0 niebla causal 2022-07 a 2024-12 (`scripts/phase8_fog_a0.py`, `fog_a0.json`): un ajuste S2022, S2023 y S2024 con informes anteriores a su temporada; reproduce lo publicado en las fases 3 y 7 con diferencia < 1e-15. La elección de L1 como modelo es posterior a esos años.
- B en LEMD y LEMG: ausente. N7 (niebla) vio sus etiquetas; V5 (viento) no, pero no hay predicciones de origen rodante suyas; E-6 dejó solo agregados para 2025+.
- Viento 2024 (A0 y B): cobertura 0,38 (0,42 en LEBL y LEMD) por la falta de la racha de IFS en las 226 pasadas del 2024-04-01 al 11-12. Cobertura = presentes / casos programados (plazos 9-72 h dentro de la franja local del evento).
- 2025+: solo probabilidades publicadas. LEZL niebla no se construye; LEMD y LEMG no tienen A0 de niebla 2025+ publicado en las fuentes autorizadas.
- En vivo (`awr/nowcast/live_daily.py`): sin sello verificado la pasada es ausente. La cobertura «vivo» no aplica todavía «sello <= t_cut»; eso lo hace el lector causal caso a caso.

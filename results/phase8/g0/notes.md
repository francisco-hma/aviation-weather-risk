# Notas para G0

- **Franja local de viento.** LEBL y LEMD (evento E3) solo cuentan los casos cuyo fin de ventana (t_k) cae en [07:00, 23:00) hora local, en etiquetas y en recuentos. `feature_matrix.csv` (T7) debe recogerlo.
- **SPECI.** El texto del archivo IEM no conserva el prefijo METAR/SPECI: su número es «no identificable en IEM», no cero.
- **Recuentos** (`metar_dev_counts.csv`). Día, noche (12 a 12 UTC, niebla) y semana se asignan por t_k. «Sin evento» es la unidad en la que ningún caso lo tiene. Los bloques de 7 días se anclan al inicio de cada tramo.
- **Igualdad por informe, viento** (`metar_parity.csv`, `scripts/phase8_metar_parity.py`, desarrollo 2012-2024, 12 aeropuertos). El indicador del lector de texto difiere del de las columnas de IEM en un máximo del 0,016 % de los informes (LEMD). En todos esos casos el viento decodificado es distinto; con el mismo viento no hay ninguna diferencia. Cada texto se compara con las columnas de su misma fila.
- **Elección de versión**, medida aparte: en desarrollo no hay ningún instante con dos textos distintos, así que quedarse con el COR o con la última fila no cambia nada.

# Registro de exposición de la fase 8

Actualizado el 2026-12-07, antes de G0.

1. Las etiquetas METAR de enero de 2025 a noviembre de 2026 de los 12 aeropuertos ya se habían visto agregadas a escala diaria en la fase 7 y, para LEMD y LEMG, en las fases 1 a 3. Frase fijada para publicaciones. «test fuera de muestra y prerregistrado; sus etiquetas ya se habían visto agregadas a escala diaria; ningún modelo de nowcasting se ajustó ni se eligió con ellas; la confirmación ciega es la ventana prospectiva».
2. Los recuentos de la fase 7 motivaron el contraste agrupado, V800 a todas las horas, un N* por riesgo, S9 sin GCXO y el mínimo por días. La selección de los modelos de nowcasting sigue pendiente.
3. Las probabilidades A0 y B de 2025 en adelante, publicadas en `results/phase7/test/test_predictions.parquet`, se usan como entrada y rival. T4 consultó probabilidades y claves ya existentes. Para los ficheros de A0 de viento que incluyen columnas de verificación, el lector proyectó solo la probabilidad y las claves de caso.
4. La consulta de latencia de METAR a AWC del 2026-12-02 está en tierra de nadie.
5. T3 consultó tres pares de satélite. El slot reciente del 2026-12-03 está en tierra de nadie. T6b incorporará rasgos de satélite de 2025 en adelante a su custodia.
6. La pestaña «Próximas 6 h» mostrará el último METAR como entrada. El autor podrá ver aciertos y fallos junto a la emisión con el marcador cerrado.
7. V5 y N7 se eligieron con resultados de 2023 y 2024. Las predicciones de origen rodante de B en esos años están fuera de muestra respecto a su ajuste y participaron en la elección del candidato. Afecta al mapa D_B, cuyo test empieza en 2025.
8. El 2026-12-07 se leyeron los textos TAF del archivo E-7 (capturas de diciembre de 2026) para comprobar el formato y que el descodificador de la fase 8 los lee. Sin observaciones: no se emparejó ni se puntuó ningún TAF.
9. Los recortes de satélite de desarrollo (2020-10-15 a 2024-12-31) se procesaron en Kaggle: solo productos L2 públicos de EUMETSAT hasta 2024, sin etiquetas, METAR ni predicciones.
10. Ensayo en directo del 2026-12-07 al 2026-12-08: se vieron emisiones del sistema provisional. Están en tierra de nadie y no se puntúan.
11. Antes de escribir el anexo de G0 se vieron las cifras de latencia de los registradores y las de la rama de satélite. No cambian ningún valor fijado por la enmienda A1.

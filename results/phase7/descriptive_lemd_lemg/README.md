# E-6: B congelado de superficie frente al modelo actual, LEMD y LEMG (2025-01-01..2026-11-30)

**Fuera de muestra para el modelo, no ciego (etiquetas vistas en las fases 2/3).** Descriptivo: no es un test confirmatorio ni cambia `served.csv`.

- **B**: freeze `2aee8be0…` (hashes de `frozen_choices.json`, del código fijado, de V5/N5/N6 y de `b_wind.json`/`b_fog.json` comprobados antes de predecir). Viento: V5 con el evento E3. Niebla: N7 = media de N5 y N6 (V800, noche N1, emisión de la mañana).
- **Actual**: viento, L1c en LEMD y L2 en LEMG (E3, ifs_gefs), predicciones de 2025 y 2026 de `phase2_runs/20261201T1641Z/cache/predictions_ifs_gefs.parquet`; niebla, L1 de `results/phase3/predictions.parquet` (fila del pliegue de su temporada).
- **C**: climatología congelada de `awr.frozen_refs` con corte 2025-01-01 (no existía para LEMD/LEMG en el freeze; se construyó con la misma función y el mismo corte).
- **Casos comunes** de B y del actual con etiqueta METAR. Las etiquetas coinciden con las de las fases 2/3 (0 discrepancias).
- **Estadística**: ΔBrier = Brier(B) − Brier(actual) emparejado; bootstrap por bloques de 7 días (por fecha de emisión), 10 000 remuestras, semilla 20261201 (`awr/significance.py`). BSS de B frente a C = 1 − BS(B)/BS(C) (IC informativo, no entra en la regla).
- **Regla (fijada antes de calcular)**: «B por defecto» solo si el IC95 de ΔBrier queda entero por debajo de 0 y el BSS de B frente a C es mayor que 0. Si no, todo sigue igual.

## Limitaciones
- **Viento**: V5 no se entrenó en LEMD/LEMG ni con el evento E3 (solo en los diez aeropuertos nuevos, con su evento efectivo). Es una transferencia: los indicadores de aeropuerto de V5 quedan a 0.
- **Niebla LEMD (LVP)**: no evaluable. B (N5, N6) predice V800; su capa local de LVP se entrena con las predicciones fuera de muestra del propio B en LEMD (plan 4.4) y no está en el freeze. No se reconstruyó nada.
- **Niebla LEMG**: solo 6 noches con V800 en 699; el IC del BSS frente a C incluye 0 y A0 tampoco supera a C aquí. La regla se cumple mecánicamente, la evidencia es muy débil.

Reproducir: `~/.venvs/awr/bin/python scripts/phase7_descriptive_lemd_lemg.py`. Archivos: `resultados.csv`, `summary.json`.

# Aviation Weather Risk

[English](README.md) | Español

<!-- BEGIN badges -->
![Python 3.12](https://img.shields.io/badge/python-3.12-3776ab) ![Licencia MIT](https://img.shields.io/badge/license-MIT-green) [![CI](https://github.com/francisco-hma/aviation-weather-risk/actions/workflows/ci.yml/badge.svg)](https://github.com/francisco-hma/aviation-weather-risk/actions/workflows/ci.yml) ![Aeropuertos 12](https://img.shields.io/badge/airports-12-informational) ![Peligros 5](https://img.shields.io/badge/hazards-5-informational) ![Idiomas EN/ES](https://img.shields.io/badge/languages-EN%20%7C%20ES-informational)
<!-- END badges -->

<!-- BEGIN opener -->
**Qué es.** Un proyecto de investigación que convierte pronósticos meteorológicos de conjunto europeos y estadounidenses en estimaciones de riesgo para la aviación en 12 aeropuertos españoles y en el espacio aéreo español: viento cruzado en pista, niebla, engelamiento en vuelo y turbulencia (estos dos, experimental sobre España — verificado solo con reportes de piloto de EE. UU.) y condiciones para estelas persistentes.

**Para qué sirve.** Para comprobar con honestidad si esos pronósticos se pueden hacer más fiables que la salida en bruto de los modelos. Es un proyecto de investigación y divulgación: no sirve para planificar vuelos.

**Resultado clave.** Predice, con un 30 % menos de error que los pronósticos de conjunto europeo y estadounidense sin corregir, si el viento cruzado superará el límite de la pista en Madrid-Barajas (test walk-forward de 2022-2026: cada año se predice usando solo los anteriores).
<!-- END opener -->

<!-- BEGIN demo -->
**Demo en vivo:** llegará cuando el repositorio se haga público.
<!-- END demo -->

![Recorrido por el panel de 72 horas: mapa resumen, la línea de tiempo de 72 horas, la ficha de un aeropuerto, la ruta LEMD a GCLP con su perfil vertical y el rendimiento del modelo](docs/img/panel_tour.es.gif)

![Resultados principales: error del viento frente al conjunto en bruto, AUC de engelamiento y turbulencia frente a reportes de piloto de EE. UU. y habilidad para las condiciones favorables a estelas persistentes; resultados históricos](docs/img/key_results.es.png)

> **Proyecto de investigación y divulgación.** No es un servicio de meteorología aeronáutica (ICAO Anexo 3 /
> Reglamento (UE) 2017/373); no sirve para planificar vuelos ni para uso operativo. Datos de pistas del AIP
> España, AIRAC AMDT 11/26: no para navegación.

## Resultados principales

<!-- BEGIN key-results -->
- **Viento en pista, frente al conjunto en bruto:** en Madrid y Málaga el modelo final tiene un 30.0 % y un 16.4 % menos de error de Brier que el conjunto ECMWF + NOAA en bruto (test walk-forward de la fase 2, 2022-2026); Brier skill score de +0.47 y +0.59 frente a la climatología, hasta 72 h.
- **Los 12 aeropuertos:** menos error que el conjunto en bruto en 11 de 12; en los otros 11, del -0.8 % al 38.0 % (Tenerife Norte queda fuera del rango: su cifra refleja sobre todo un conjunto sin corregir muy malo en ese aeropuerto, véase la tabla); cifras descriptivas retrospectivas, calculadas después de abrir el test cerrado.
- **Niebla:** Brier skill score de +0.20 en Madrid para los procedimientos de baja visibilidad de la noche siguiente; en los aeropuertos nuevos solo 2 de 9 son reportables.
- **Engelamiento (PIREP de EE. UU.)** (*Experimental sobre España — verificado solo con reportes de piloto de EE. UU.*): AUC de 0.807 en el modelo principal (L1) y de 0.821 en el modelo entregado (L2), frente a 0.720 de la climatología; puntuación de riesgo experimental, solo habilidad de ordenación.
- **Turbulencia en aire claro (PIREP de EE. UU.)** (*Experimental sobre España — verificado solo con reportes de piloto de EE. UU.*): AUC de 0.766 frente a 0.637 de la climatología.
- **Condiciones favorables a estelas persistentes:** BSS de +0.31 frente a radiosondeos de Madrid y +0.48 frente a la humedad medida por aviones IAGOS; no se verifica ninguna estela.

| Peligro | Qué se pronostica | Verificado con | Habilidad del modelo final (IC 95 %) | Referencia |
|---|---|---|---|---|
| Viento cruzado y de cola | Probabilidad calibrada de que se supere el límite de viento cruzado o de cola de la pista según el AIP, cada 3 h hasta 72 h | METAR (Madrid 24 065 y Málaga 34 458 casos) | Madrid BSS +0.467 [+0.427, +0.503] · Málaga BSS +0.593 [+0.558, +0.627] (2022-2026)<br>Otros diez aeropuertos: ganancia media de BSS de +0.63 [+0.35, +1.30] sobre el modelo anterior (2025-26, 8 de 10 reportables) | climatología; modelo anterior |
| Niebla y baja visibilidad | Probabilidad calibrada de procedimientos de baja visibilidad en Madrid la noche siguiente; en los demás aeropuertos, de visibilidad < 800 m | METAR (Madrid 790 noches) | Madrid BSS +0.200 [+0.081, +0.299] (noches de oct-mar, 2022-2026)<br>Otros nueve aeropuertos: ganancia media de BSS de +0.114 [+0.063, +0.182] sobre el modelo anterior (2025-26, 2 de 9 reportables) | climatología; modelo anterior |
| Engelamiento en vuelo | **Experimental sobre España — verificado solo con reportes de piloto de EE. UU..** Puntuación de riesgo experimental (probabilidad calibrada a la muestra PIREP) de engelamiento moderado o severo por nivel de vuelo, 24-48 h | PIREP de EE. UU. (3 979 reportes); sin verificación sobre España | AUC 0.821 [0.794, 0.847] (modelo entregado L2); modelo principal L1: AUC 0.807 [0.782, 0.834] | climatología, AUC 0.720 [0.687, 0.756] |
| Turbulencia en aire claro | **Experimental sobre España — verificado solo con reportes de piloto de EE. UU..** Puntuación de riesgo experimental de turbulencia moderada o peor, FL240-FL445, 24-48 h | PIREP de EE. UU. (14 148 reportes); sin verificación sobre España | AUC 0.766 [0.747, 0.782] (modelo principal y entregado L1) | climatología, AUC 0.637 [0.613, 0.661] |
| Condiciones favorables a estelas persistentes | Probabilidad calibrada de aire sobresaturado respecto al hielo (ISSR; no se pronostican estelas) a 300, 250 y 200 hPa, 24-36 h | humedad: radiosondeos de Madrid (2 753 casos) y aviones IAGOS (1 063 tramos); ninguna estela observada | BSS +0.307 [+0.265, +0.347] (sondeos) · +0.475 [+0.376, +0.552] (IAGOS) | climatología |

BSS: Brier skill score frente a la referencia (0 = no mejora a la referencia, 1 = perfecto). AUC: lo bien que la probabilidad ordena los sucesos reportados por encima de los no sucesos (0.5 = azar). Intervalos al 95 % por bootstrap por bloques. «Modelo anterior»: el procedimiento de la fase que se evaluó antes en esos aeropuertos. «Probabilidad calibrada»: se comprobó que las probabilidades pronosticadas coinciden con la frecuencia observada. «Puntuación de riesgo experimental»: solo se comprobó cómo ordena los casos, contra reportes de piloto de EE. UU.; no se afirma calibración sobre la atmósfera ni habilidad sobre España. «Modelo principal»: el declarado de antemano; «modelo entregado»: el elegido en validación.

**Veredictos de las reglas declaradas de antemano.** Viento: el test principal de la fase 1 supera a la climatología en Madrid y en Málaga; en los otros aeropuertos la mejora queda demostrada (Holm). Niebla: éxito en Madrid, sin habilidad en Málaga; mejora demostrada en los otros aeropuertos. Engelamiento: éxito parcial (en el modelo principal el conjunto solo añade +0.011 [+0.004, +0.017] de AUC sobre el miembro de control, por debajo del margen de 0.02 fijado en el plan). Turbulencia: éxito. Estelas: éxito.
<!-- END key-results -->

Resultados por aeropuerto, las veces que se abrió cada test y el registro fase a fase: [`docs/phases.es.md`](docs/phases.es.md#resultados-por-aeropuerto).

## Aportaciones

1. **Post-procesado específico de aviación.** Los miembros del conjunto se convierten en pronósticos de cada peligro
   por cabecera de pista, aeropuerto y nivel de vuelo, ligados a límites operativos reales: los límites de viento
   cruzado y de cola del AIP de cada aeropuerto, los procedimientos de baja visibilidad aproximados a partir del METAR
   y los sucesos por nivel de vuelo a partir de los reportes de piloto.
2. **Física de la atmósfera combinada con modelos estadísticos y de aprendizaje automático.** Diagnósticos físicos
   (viento cruzado en las cabeceras, el criterio de Schmidt-Appleman, índices de turbulencia, potencial de
   engelamiento) alimentan modelos que se verifican frente a las mismas referencias.
3. **Verificación con protocolos preregistrados.** Modelos, referencias y reglas de éxito congelados con SHA-256 antes
   de puntuar, custodia del test cerrado, intervalos por bootstrap por bloques, reglas de muestra mínima y
   pronósticos diarios sellados con recibos. Los tests reabiertos se declaran, no se ocultan.
4. **Un panel interactivo integrado para los cinco peligros**, y el script que escribe desde `results/` cada número de
   estos documentos.

**Tomado de otros.** Los pronósticos de conjunto de ECMWF y NOAA, las observaciones (METAR, PIREP, radiosondeos,
IAGOS, ERA5, OpenSky, AIP España) y los métodos publicados (EMOS, regresión logística, gradient boosting,
Schmidt-Appleman, bootstrap por bloques, Holm). El proyecto no ejecuta ningún modelo meteorológico ni presenta un
método estadístico nuevo: la aportación es combinarlos, adaptarlos a estos peligros y aeropuertos y verificarlos.
Las fuentes y sus licencias están más abajo; la atribución completa, en [`docs/phases.es.md`](docs/phases.es.md#tomado-de-otros).

## Limitaciones

<!-- BEGIN limitations -->
- **Engelamiento y turbulencia solo se verifican en los EE. UU. contiguos**, con reportes de piloto (3 979 y 14 148 reportes).
- **No todo es una probabilidad calibrada.** Engelamiento y turbulencia son puntuaciones de riesgo experimentales (solo AUC, solo PIREP de EE.
- **Cifras descriptivas.** La tabla por aeropuerto y la comparación con el conjunto en bruto se calcularon después de abrir el test cerrado, o sobre el test walk-forward de la fase 2 sin reserva sellada: son resultados descriptivos retrospectivos, no confirmatorios; la verificación confirmatoria es la ventana prospectiva.
- **La niebla es rara.** El test de Madrid tuvo 53 noches con LVP en 790; en los aeropuertos nuevos solo 2 de 9 son reportables; 4 de las 23 celdas del panel dicen «no evaluable», entre ellas Gran Canaria (GCLP), con 0 noches de niebla en 698, que muestra la climatología.
- **Viento en Canarias.** El método de la fase 1 falla con el alisio (BSS frente a la climatología: GCLP -1.70, GCXO -2.69).

Todas las limitaciones, con sus cifras: [`docs/phases.es.md`](docs/phases.es.md#limitaciones-completas).
<!-- END limitations -->

## Cómo se verifica

<!-- BEGIN verification-short -->
- **Qué es y qué no es esta evidencia.** El proyecto se construyó en pocos días, con implementación asistida por IA. Los tests históricos son una verificación retrospectiva, con los modelos fijados antes de cada apertura de sus datos de test; no son un preregistro a ciegas. La única evidencia realmente a ciegas es la ventana prospectiva que empieza el 2026-12-03: sus recibos permiten comprobarlo.
- **Congelado antes de puntuar.** Cada modelo, su referencia y su regla de éxito se fijaron, con su SHA-256, antes de mirar el periodo de test, salvo en las fases 1 y 2. Los tests reabiertos se declaran, con su motivo.
- **Fuera de muestra, frente a referencias.** Madrid y Málaga: test walk-forward por años (2022-2026). Los otros diez aeropuertos: un test cerrado del 2025-01-01 al 2026-11-30, abierto una sola vez. Referencias: climatología walk-forward, persistencia, conjunto en bruto y modelo anterior.
- **Incertidumbre.** Bootstrap por bloques de 7 días, corrección de Holm en los titulares del test cerrado; por debajo de la muestra mínima declarada, «n/r», sin p-valor.
- **Ventana prospectiva** (desde el 2026-12-03). Viento hasta el 2027-10-20; niebla hasta el 2028-03-31. Cada pasada diaria se sella con un recibo antes de que exista su observación.
- **Frente a los predictores.** Se captura cada hora el TAF oficial de los 12 aeropuertos; el protocolo de comparación se fijó antes de comparar nada.

El diseño completo y las veces que se abrió cada test: [`docs/phases.es.md`](docs/phases.es.md#cómo-se-verifica).
<!-- END verification-short -->

## Cómo ejecutarlo

```bash
python3.12 -m venv ~/.venvs/awr                                        # entorno fuera del repositorio
~/.venvs/awr/bin/pip install -r requirements.txt
~/.venvs/awr/bin/python -m pytest -q                                   # tests unitarios
~/.venvs/awr/bin/python scripts/render_readme.py --check               # ¿números y figura de resultados al día?
~/.venvs/awr/bin/python scripts/phase7_panel.py daily                  # el panel de 72 horas de hoy (también: build, check, zip)
~/.venvs/awr/bin/python scripts/render_panel_tour.py                   # la animación de arriba de esta página (necesita Chrome y ffmpeg)
~/.venvs/awr/bin/python scripts/phase1_crosswind.py --check-manifest   # ¿entradas idénticas a la pasada publicada?
```

Las entradas (series puntuales del conjunto, METAR y el resto de observaciones) se leen de `AWR_DATA_DIR`, fuera del
repositorio. El comando de cada fase, el stack y la estructura del repositorio:
[`docs/phases.es.md`](docs/phases.es.md#reproducir-cada-fase).

## Datos y licencias

<details>
<summary>Fuentes, usos y licencias</summary>

<!-- BEGIN data -->
| Fuente | Uso | Licencia |
|---|---|---|
| ECMWF IFS ENS, AIFS ENS (datos abiertos, vía el archivo de dynamical.org) | miembros del conjunto, 00 UTC | CC BY 4.0 |
| NOAA GEFS (vía dynamical.org) | miembros del conjunto, 00 UTC | datos abiertos de NOAA; archivo CC BY 4.0 |
| Campos de altura de NOAA GEFS (NODD, AWS Open Data) | viento, temperatura, humedad, geopotencial y potencial de engelamiento por nivel de presión, fases 4 a 6 | datos abiertos de NOAA |
| METAR, Iowa Environmental Mesonet | verdad de verificación (LEMD, LEMG) y, en la fase 3, datos de entrenamiento de otros seis aeropuertos españoles; desde 2005 | dominio público (IEM) |
| PIREP, Iowa Environmental Mesonet | verdad de verificación de engelamiento y turbulencia, solo EE. UU., desde 2023 | dominio público (IEM) |
| Radiosondeos IGRA v2.2, NOAA NCEI | verdad de verificación de la sobresaturación de hielo, Madrid 08221 (y otras cuatro estaciones solo para entrenar), fase 6 | datos abiertos de NOAA (NCEI) |
| Series temporales IAGOS-CORE (L2) y L4 auxiliar, AERIS, DOI 10.25326/06 | humedad in situ en tramos de crucero de aviones comerciales, verdad de verificación de ISSR sobre Iberia, fase 6 paso 2 | CC BY 4.0 |
| Datos horarios ERA5 en niveles de presión, Copernicus Climate Change Service (C3S) | referencia de análisis para la comparación con IAGOS, fase 6 paso 2 | licencia Copernicus (gratuita, con atribución) |
| OpenSky Network, vectores de estado históricos (ADS-B) vía Trino | posiciones de aeronaves para la exposición modelada del tráfico, fase 6 paso 3 | términos de OpenSky: investigación, uso no comercial, cita obligatoria; no se redistribuyen datos crudos |
| ENAIRE AIP España, AD 2 LEMD/LEMG | rumbos de pista, configuraciones preferentes | véanse las notas de licencia |
| Capas de mapa del panel (solo en línea): ortofoto PNOA (IGN), OpenFreeMap, OpenMapTiles, OpenStreetMap, Natural Earth | fondo de las pantallas de aeropuerto y de mapa del panel de 72 horas | CC BY 4.0 (PNOA); ODbL (datos de OpenStreetMap); dominio público (Natural Earth); atribución visible en cada mapa; véase [`docs/panel.md`](docs/panel.md) |
| ETOPO 2022 Global Relief Model, malla de 60 segundos de arco, NOAA NCEI | terreno bajo el corte vertical de la pantalla Ruta del panel de 72 horas | dominio público (NOAA NCEI); se pide cita; véase [`docs/DATA_LICENSES.md`](docs/DATA_LICENSES.md) |
| TAF oficial, API pública del Aviation Weather Center de NOAA | captura horaria para la comparación posterior con el modelo (enmienda E-7) | API pública sin clave; piden pocas peticiones y espaciadas; no se encontró texto de licencia; las respuestas en bruto no se redistribuyen |
<!-- END data -->

</details>

Atribución exacta de cada fuente: [`docs/DATA_LICENSES.md`](docs/DATA_LICENSES.md). Qué existe y qué no
(auditoría de la fase 0): [`docs/data_sources.md`](docs/data_sources.md).

## Hoja de ruta

<!-- BEGIN roadmap -->
- **En marcha:** la ventana prospectiva (viento hasta el 2027-10-20, niebla hasta el 2028-03-31), que decide si el modelo final pasa a ser el servido en todos los aeropuertos, y la captura del TAF oficial, para compararlo con el modelo a partir de 2027.
- **Prevista: fase 8**, nowcasting de 0 a 6 horas, para viento y niebla, de hora en hora de +1 a +6 h y actualizado cada 30 minutos, a partir de METAR y satélite (radar si resulta viable).
<!-- END roadmap -->

## Sobre el autor

Proyecto independiente de un estudiante de Ingeniería Aeroespacial de la Universidad Politécnica de Madrid (UPM). La
UPM no lo dirige, no lo financia ni lo respalda.

Intereses de investigación: ingeniería computacional, aviación, modelización atmosférica, aprendizaje automático y
predicción probabilística.

El diseño, las decisiones y el criterio científico son del autor. La implementación se hizo con ayuda de herramientas
de IA (Claude), con revisión de OpenAI Codex.

<!-- BEGIN contact -->
**Contacto:** [GitHub](https://github.com/francisco-hma) · [LinkedIn](https://www.linkedin.com/in/francisco-heras-mart%C3%ADnez-amo-4069b93b8)
<!-- END contact -->

## Referencias

<details>
<summary>Artículos detrás de los métodos usados, por tema</summary>

<!-- BEGIN references -->
**Verificación y estadística**

- Brier, G. W. (1950). Verification of forecasts expressed in terms of probability. *Monthly Weather Review*, 78(1), 1-3. <https://doi.org/10.1175/1520-0493(1950)078<0001:VOFEIT>2.0.CO;2> (puntuación de Brier)
- Gneiting, T. and Raftery, A. E. (2007). Strictly proper scoring rules, prediction, and estimation. *Journal of the American Statistical Association*, 102(477), 359-378. <https://doi.org/10.1198/016214506000001437> (puntuaciones propias, CRPS)
- Richardson, D. S. (2000). Skill and relative economic value of the ECMWF ensemble prediction system. *Quarterly Journal of the Royal Meteorological Society*, 126(563), 649-667. <https://doi.org/10.1002/qj.49712656313> (valor económico)
- Dimitriadis, T., Gneiting, T. and Jordan, A. I. (2021). Stable reliability diagrams for probabilistic classifiers. *Proceedings of the National Academy of Sciences*, 118(8), e2016191118. <https://doi.org/10.1073/pnas.2016191118> (diagramas de fiabilidad)
- Wilson, E. B. (1927). Probable inference, the law of succession, and statistical inference. *Journal of the American Statistical Association*, 22(158), 209-212. <https://doi.org/10.1080/01621459.1927.10502953> (intervalos de las curvas de calibración)
- Carlstein, E. (1986). The use of subseries values for estimating the variance of a general statistic from a stationary sequence. *The Annals of Statistics*, 14(3), 1171-1179. <https://doi.org/10.1214/aos/1176350057> (remuestreo por bloques no solapados)
- Künsch, H. R. (1989). The jackknife and the bootstrap for general stationary observations. *The Annals of Statistics*, 17(3), 1217-1241. <https://doi.org/10.1214/aos/1176347265> (bootstrap por bloques)
- Diebold, F. X. and Mariano, R. S. (1995). Comparing predictive accuracy. *Journal of Business & Economic Statistics*, 13(3), 253-263. <https://doi.org/10.1080/07350015.1995.10524599> (comparaciones secundarias)
- Holm, S. (1979). A simple sequentially rejective multiple test procedure. *Scandinavian Journal of Statistics*, 6(2), 65-70. (corrección de Holm)
- Benjamini, Y. and Hochberg, Y. (1995). Controlling the false discovery rate: a practical and powerful approach to multiple testing. *Journal of the Royal Statistical Society: Series B*, 57(1), 289-300. <https://doi.org/10.1111/j.2517-6161.1995.tb02031.x> (tasa de falsos descubrimientos)

**Post-procesado**

- Gneiting, T., Raftery, A. E., Westveld, A. H. and Goldman, T. (2005). Calibrated probabilistic forecasting using ensemble model output statistics and minimum CRPS estimation. *Monthly Weather Review*, 133(5), 1098-1118. <https://doi.org/10.1175/MWR2904.1> (EMOS)
- Thorarinsdottir, T. L. and Gneiting, T. (2010). Probabilistic forecasts of wind speed: ensemble model output statistics by using heteroscedastic censored regression. *Journal of the Royal Statistical Society: Series A*, 173(2), 371-388. <https://doi.org/10.1111/j.1467-985X.2009.00616.x> (EMOS normal truncada para el viento)
- Rasp, S. and Lerch, S. (2018). Neural networks for postprocessing ensemble weather forecasts. *Monthly Weather Review*, 146(11), 3885-3900. <https://doi.org/10.1175/MWR-D-18-0187.1> (red distribucional)

**Física de los peligros**

- Schumann, U. (1996). On conditions for contrail formation from aircraft exhausts. *Meteorologische Zeitschrift*, 5(1), 4-23. <https://doi.org/10.1127/metz/5/1996/4> (criterio de Schmidt-Appleman, sobresaturación de hielo)
- Murphy, D. M. and Koop, T. (2005). Review of the vapour pressures of ice and supercooled water for atmospheric applications. *Quarterly Journal of the Royal Meteorological Society*, 131(608), 1539-1565. <https://doi.org/10.1256/qj.04.94> (presión de vapor de saturación)
- Sharman, R., Tebaldi, C., Wiener, G. and Wolff, J. (2006). An integrated approach to mid- and upper-level turbulence forecasting. *Weather and Forecasting*, 21(3), 268-287. <https://doi.org/10.1175/WAF924.1> (índices de turbulencia (Ellrod, Brown, Dutton según su apéndice), GTG)
- Kim, S.-H., Chun, H.-Y., Kim, J.-H., Sharman, R. D. and Strahan, M. (2020). Retrieval of eddy dissipation rate from derived equivalent vertical gust included in Aircraft Meteorological Data Relay (AMDAR). *Atmospheric Measurement Techniques*, 13(3), 1373-1385. <https://doi.org/10.5194/amt-13-1373-2020> (conversión lognormal de índices a EDR)
- Schultz, P. and Politovich, M. K. (1992). Toward the improvement of aircraft-icing forecasts for the continental United States. *Weather and Forecasting*, 7(3), 491-500. <https://doi.org/10.1175/1520-0434(1992)007<0491:TTIOAI>2.0.CO;2> (umbrales de engelamiento (leídos en una fuente secundaria))
<!-- END references -->

</details>

---

Desarrollado con la ayuda de herramientas de IA.

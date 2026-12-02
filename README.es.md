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

![El panel de 72 horas: tabla de semáforo de los 12 aeropuertos y las capas en crucero sobre España](docs/img/phase7_panel_summary.png)

Proyecto de investigación independiente que combina física de la atmósfera, predicción meteorológica por conjuntos,
post-procesado estadístico y aprendizaje automático para estimar peligros meteorológicos para la aviación en 12
aeropuertos españoles y en el espacio aéreo español. Convierte las predicciones por conjuntos del ECMWF y de NOAA en
estimaciones de riesgo específicas para la aviación, las verifica con observaciones históricas y las muestra en un
panel interactivo.

El horizonte de predicción depende del peligro: viento en pista cada 3 horas hasta 72 horas, niebla la noche
siguiente, engelamiento y turbulencia en aire claro de 24 a 48 horas vista, y condiciones favorables a estelas
persistentes de 24 a 36 horas vista. Viento, niebla y aire sobresaturado de hielo son probabilidades calibradas;
engelamiento y turbulencia son puntuaciones de riesgo experimentales (*Experimental sobre España — verificado solo con
reportes de piloto de EE. UU.*), verificadas solo en cuanto a su capacidad de ordenar los casos.

Proyecto independiente de un estudiante de Ingeniería Aeroespacial.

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

### Por aeropuerto

<!-- BEGIN airports-skill -->
El modelo que muestra hoy el panel, celda a celda, del 2025-01-01 al 2026-11-30. Es descriptivo: se calculó después de abrir el test cerrado y no es un contraste declarado de antemano; la verificación confirmatoria es la ventana prospectiva. Una celda con menos de 5 eventos en el periodo dice «no evaluable».

| Aeropuerto | Viento: BSS frente a la climatología | Viento: menos error que el conjunto en bruto | Niebla (visibilidad < 800 m, noche siguiente): BSS frente a la climatología |
|---|---|---|---|
| Madrid-Barajas (LEMD) ¹ | +0.27 [+0.19, +0.34] | 30.0 % [27.3, 32.4] ² | +0.08 [-0.14, +0.26] (10 eventos) |
| Málaga-Costa del Sol (LEMG) ¹ | +0.35 [+0.30, +0.41] | 16.4 % [13.8, 19.1] ² | +0.00 [-0.11, +0.05] (6 eventos) |
| Barcelona-El Prat (LEBL) | +0.32 [+0.25, +0.38] | 22.8 % [19.8, 25.5] | -0.00 [-0.01, +0.01] (8 eventos) |
| Palma de Mallorca (LEPA) | +0.49 [+0.43, +0.54] | 34.0 % [27.4, 40.4] | +0.09 [+0.05, +0.14] (20 eventos) |
| Alicante-Elche (LEAL) | +0.13 [+0.07, +0.19] | 10.5 % [-2.4, 24.3] | no evaluable (1 evento) |
| Gran Canaria (GCLP) | +0.15 [-0.04, +0.27] | 25.7 % [-3.6, 49.2] | no evaluable (0 eventos); se muestra la climatología |
| Tenerife Sur (GCTS) | +0.00 [-0.01, +0.02] | 2.6 % [1.0, 4.4] | no evaluable (1 evento) |
| Tenerife Norte (GCXO) | +0.09 [-0.05, +0.17] | 89.3 % [83.5, 94.0] ⁴ | +0.14 [+0.10, +0.18] (86 eventos) |
| Valencia (LEVC) | +0.13 [+0.03, +0.21] | 9.3 % [2.0, 16.1] | no evaluable (3 eventos) |
| Sevilla (LEZL) | +0.38 [+0.30, +0.45] | -0.8 % [-8.3, 6.2] | sin pronóstico ³ |
| Bilbao (LEBB) | +0.40 [+0.30, +0.47] | 3.2 % [-0.6, 6.6] | +0.04 [-0.03, +0.09] (18 eventos) |
| Ibiza (LEIB) | +0.59 [+0.55, +0.62] | 38.0 % [33.9, 41.9] | +0.01 [-0.01, +0.04] (6 eventos) |

¹ LEMD y LEMG no entraron en el test cerrado (solo prospectivos): sus cifras están fuera de la muestra del modelo, pero no a ciegas. ² Del test de la fase 2 (2022-2026). ³ LEZL entrenó el modelo de niebla de la fase 3, así que no tiene pronóstico de niebla propio. ⁴ Tenerife Norte: la cifra refleja sobre todo un conjunto sin corregir muy malo en ese aeropuerto.
<!-- END airports-skill -->

Los modelos principales preregistrados, las comparaciones de métodos y todas las salvedades, fase a fase:
[`docs/phases.es.md`](docs/phases.es.md). Los sellos por aeropuerto del test cerrado (en inglés):
[`docs/airports_results.md`](docs/airports_results.md).

## Aportaciones

1. **Post-procesado específico de aviación.** Los miembros del conjunto se convierten en pronósticos de cada peligro
   por cabecera de pista, por aeropuerto y por nivel de vuelo, ligados a límites operativos reales: los límites de
   viento cruzado y de cola del AIP de cada aeropuerto, los procedimientos de baja visibilidad aproximados a partir
   del METAR y los sucesos por nivel de vuelo a partir de los reportes de piloto. Un modelo estadístico por
   aeropuerto y peligro (regresión logística, EMOS, gradient boosting o una red neuronal pequeña, elegido en años de
   validación) aprende de los errores pasados del pronóstico.
2. **Física de la atmósfera combinada con modelos estadísticos y de aprendizaje automático.** Diagnósticos físicos
   (viento cruzado y de cola en las cabeceras, el criterio de Schmidt-Appleman y la humedad sobre hielo, índices de
   turbulencia en aire claro, potencial de engelamiento) alimentan los modelos estadísticos y de aprendizaje
   automático, que se verifican frente a las mismas referencias.
3. **Verificación con protocolos preregistrados.** Modelos, referencias y reglas de éxito congelados con SHA-256 antes
   de puntuar (las excepciones se indican por fase en «Cómo se verifica»), custodia del test cerrado, referencias
   walk-forward, intervalos por bootstrap por bloques, correcciones por comparaciones múltiples, reglas de muestra
   mínima y pronósticos diarios sellados con recibos. Los tests reabiertos se declaran, no se ocultan.
4. **Un panel interactivo integrado para los cinco peligros.** El panel de 72 horas (generador, pantallas, sellos) y
   el script que escribe desde `results/` cada número de estos documentos.

**Tomado de otros**

- Pronósticos: ECMWF IFS ENS y AIFS ENS (AIFS solo se probó en la fase 2) y NOAA GEFS, a través del archivo de
  dynamical.org y de los datos abiertos de NOAA en AWS. El proyecto no ejecuta ningún modelo meteorológico.
- Observaciones: METAR y PIREP (Iowa Environmental Mesonet), radiosondeos IGRA, IAGOS, ERA5 y ADS-B de
  OpenSky; pistas del AIP España; capas de mapa y terreno según la sección de datos.
- Métodos: técnicas publicadas (EMOS, redes distribucionales, regresión logística, gradient boosting, el
  criterio de Schmidt-Appleman, índices de turbulencia, bootstrap por bloques, correcciones de Holm y de
  Benjamini-Hochberg), citadas en las referencias. La aportación es combinarlas, adaptarlas a estos peligros y
  aeropuertos y verificarlas; no se presenta ningún método estadístico nuevo.
- Software: numpy, pandas, scipy, scikit-learn, PyTorch, xarray, Zarr, Icechunk, MapLibre, GSAP.

## Qué hace

- **Cinco peligros.** Viento cruzado y de cola frente a los límites de cada pista, niebla y baja visibilidad,
  engelamiento en vuelo y turbulencia en aire claro (ambos *Experimental sobre España — verificado solo con reportes
  de piloto de EE. UU.*) y condiciones favorables a estelas de condensación persistentes.
- **Dónde.** 12 aeropuertos españoles para los peligros en superficie; niveles de vuelo sobre la Península,
  Baleares y Canarias para los peligros en altura.
- **Con cuánta antelación.** Cada 3 horas hasta 72 horas en viento, la noche siguiente en niebla, de 24 a 48
  horas en altura.
- **Qué da.** En viento, niebla y aire sobresaturado de hielo, una probabilidad calibrada, no un sí o un no: las
  probabilidades pronosticadas coinciden con la frecuencia con la que se observa el suceso. En engelamiento y
  turbulencia, una puntuación de riesgo experimental: solo se verifica cómo ordena los casos, con reportes de piloto
  de EE. UU., y nada se verifica sobre España. Las estelas no se pronostican: lo que se da es la probabilidad de aire
  en el que una estela persistente podría mantenerse.
- **Cómo se comprueba.** Cada modelo se congeló antes de puntuar sus datos de test; cada cifra de habilidad
  lleva un intervalo al 95 % y una referencia a la que tiene que batir.
- **Dónde se ve.** Un panel web estático que se regenera cada día, en inglés y en español.

## Cómo funciona

```mermaid
flowchart LR
    A["Miembros del conjunto<br/>ECMWF IFS ENS + NOAA GEFS<br/>pasada de 00 UTC"] --> B["Física<br/>viento cruzado en cabecera,<br/>predictores de niebla,<br/>índices por nivel de vuelo"]
    B --> C["Post-procesado estadístico<br/>por aeropuerto y peligro"]
    C --> D["Probabilidades calibradas y<br/>puntuaciones de riesgo experimentales<br/>(horizonte según el peligro, hasta 72 h)"]
    D --> E["Panel de 72 horas<br/>página web estática"]
    D --> F["Verificación<br/>frente a climatología, conjunto en bruto,<br/>modelo anterior"]
    G["Observaciones<br/>METAR, PIREP, radiosondeos, IAGOS"] --> F
```

1. **Entrada del conjunto.** La pasada de las 00 UTC de cada día de ECMWF IFS ENS y NOAA GEFS, leída en los
   aeropuertos desde el archivo de dynamical.org; los campos de GEFS por niveles de presión salen de los datos
   abiertos de NOAA para los peligros en altura. Se conservan todos los miembros: la dispersión es la
   información.
2. **Física.** Cada miembro se convierte en aquello de lo que depende el peligro: viento cruzado y de cola en
   las cabeceras de pista del AIP; humedad, estabilidad y nubosidad cerca del suelo para la niebla;
   temperatura, humedad y potencial de engelamiento en el nivel de vuelo; cizalladura e índices de turbulencia
   con el número de Richardson; humedad relativa sobre hielo y criterio de Schmidt-Appleman.
3. **Post-procesado estadístico.** Un modelo por peligro (regresión logística, EMOS, gradient boosting o una
   red neuronal pequeña, elegido en años de validación) aprende de los errores pasados del pronóstico y
   convierte los miembros en una probabilidad (una puntuación de riesgo en engelamiento y turbulencia, cuya
   calibración es solo a la muestra de reportes de piloto). Nada de un periodo de test se usa para ajustar ni para
   elegir.
4. **Panel.** Un proceso diario captura la pasada, sella los pronósticos y escribe una página estática que se
   abre desde disco.

## Cómo se verifica

<!-- BEGIN verification -->
- **Qué es y qué no es esta evidencia.** El proyecto se construyó en pocos días, con implementación asistida por IA. Los tests históricos son una verificación retrospectiva, con los modelos fijados antes de cada apertura de sus datos de test; no son un preregistro a ciegas. La única evidencia realmente a ciegas es la ventana prospectiva que empieza el 2026-12-03: sus recibos permiten comprobarlo.
- **Congelado antes de puntuar.** Cada modelo, su referencia y su regla de éxito se fijaron, con su SHA-256, antes de mirar el periodo de test, salvo en las fases 1 y 2 (tests walk-forward sin reserva sellada ni registro de aperturas). No todos los tests se abrieron una sola vez: cuando una revisión obligó a reabrir uno, se dice, con el motivo y con los resultados de cada apertura (tabla de abajo y [`docs/phases.es.md`](docs/phases.es.md)).
- **Fuera de muestra.** Madrid y Málaga: test walk-forward por años (2022-2026). Los otros diez aeropuertos: un test cerrado del 2025-01-01 al 2026-11-30, en custodia hasta abrirse una sola vez (2026-12-02).
- **Referencias que hay que batir.** Climatología walk-forward (construida solo con el pasado), persistencia, el conjunto en bruto y el modelo anterior.
- **Incertidumbre.** Bootstrap por bloques de 7 días (10 000 remuestreos), con bloques de 14 días como sensibilidad; corrección de Holm en los cuatro titulares del test cerrado.
- **Muestra mínima.** Una celda por debajo de la muestra mínima declarada sale como «n/r», sin p-valor; en el panel, una celda con menos de 5 eventos dice «no evaluable», no «sin habilidad».
- **Ventana prospectiva** (en marcha desde el 2026-12-03). Viento: 46 semanas, hasta el 2027-10-20. Niebla: hasta el 2028-03-31, con una sola apertura, no antes del 2028-04-03. Cada pasada diaria se sella con un recibo antes de que exista su observación ([cómo](docs/phases.es.md#fase-7-pasadas-selladas-y-recibos)).
- **Frente a los predictores.** Se captura cada hora el TAF oficial de los 12 aeropuertos. El protocolo de comparación se fijó antes de comparar nada ([`docs/taf_comparison_protocol.md`](docs/taf_comparison_protocol.md), SHA-256 `24fe1fd3173eee62…`); la comparación se abre en 2027.

| Evaluación | Veces que se abrió el test | Nota |
|---|---|---|
| Fase 1: viento, Madrid y Málaga | test walk-forward sin reserva sellada; sin registro de aperturas | Resultado principal declarado de antemano; una errata volvió a puntuar la referencia de persistencia, sin cambiar ningún modelo. |
| Fase 2: post-procesado del viento | test walk-forward sin reserva sellada; sin registro de aperturas | Protocolo congelado con datos de desarrollo solo GEFS antes de terminar la extracción de IFS. |
| Fase 3: niebla en Madrid | una vez | Mientras se escribía el diseño se vieron recuentos agregados de sucesos de las temporadas de test (no la habilidad). |
| Fase 4: engelamiento | dos veces | La revisión halló una fuga en la frontera entrenamiento/validación; los números principales son idénticos en las dos pasadas. |
| Fase 5: turbulencia en aire claro | dos veces | La revisión halló problemas de protocolo; el resultado principal coincide hasta el tercer decimal. |
| Fase 6, paso 1: estelas (sondeos) | dos veces, más una re-puntuación de la persistencia | La revisión halló defectos de protocolo; el resultado principal coincide hasta el tercer decimal. |
| Fase 6, paso 2: estelas (IAGOS) | tres veces, más dos re-puntuaciones solo de tablas | La primera pasada no es válida (un error de fuga); el modelo del paso 1 siguió congelado. |
| Fase 7: test cerrado de los diez aeropuertos | una vez | Un intento anterior se anuló antes del sellado, sin leer ninguna etiqueta. |
| Ventana prospectiva | todavía no se ha abierto | Pasadas selladas a diario; se abre al cerrar la ventana. |
<!-- END verification -->

Documentos de diseño (en inglés): [`docs/airports_protocol.md`](docs/airports_protocol.md) (test cerrado) y el
protocolo de cada fase, enlazado desde [`docs/phases.es.md`](docs/phases.es.md).

## El panel

<!-- BEGIN panel-short -->
Una página web estática que se regenera cada día tras capturar el pronóstico y se abre desde disco, sin servidor. Muestra los 12 aeropuertos y los peligros en altura sobre España para las próximas 72 horas, en inglés o en español. Cada pronóstico lleva un sello que dice qué mostró su propio test (por ejemplo «demostrado» o «no evaluable»).

| Pantalla | Qué muestra |
|---|---|
| **Resumen** | Tabla de semáforo de los aeropuertos para hoy, mañana y pasado, y un mapa de España con las capas en crucero (arriba de esta página). |
| **Aeropuerto** | Probabilidad por hora, las pistas del AIP sobre la ortofoto PNOA con el viento en vivo, y el sello. |
| **En ruta** | Engelamiento, turbulencia o estelas por nivel de vuelo. |
| **Ruta** | Corte vertical entre dos aeropuertos, con el terreno, y lo que encuentra el avión en cada fase del vuelo. |
| **Histórico** | Pronósticos pasados frente a lo que dijo el METAR. |
| **Marcador** | Marcador de la ventana prospectiva (provisional). |
| **Rendimiento del modelo** | Habilidad, calibración y todo el protocolo. |

![Pantalla Aeropuerto: viento en LEBL, pistas del AIP sobre la ortofoto PNOA](docs/img/phase7_panel_airport_lebl.png)

![Pantalla Ruta: de LEMD a GCLP, corte vertical con su terreno](docs/img/phase7_panel_route_lemd_gclp.png)

![Pantalla En ruta: turbulencia en FL300](docs/img/phase7_panel_enroute_turbulence.png)

Los colores son umbrales de presentación sin autoridad operativa: verde por debajo del 10 %, ámbar del 10 al 40 %, rojo desde el 40 %.

Se genera con `scripts/phase7_panel.py daily` (también `build`, `check`, `zip`). De dónde sale cada número, qué se muestra por defecto y las licencias: [`docs/panel.md`](docs/panel.md) (en inglés).
<!-- END panel-short -->

## Limitaciones

<!-- BEGIN limitations -->
- **Engelamiento y turbulencia solo se verifican en los EE. UU. contiguos**, con reportes de piloto (3 979 y 14 148 reportes). Los mapas sobre España usan los mismos modelos sin habilidad verificada allí. Los PIREP son subjetivos y siguen al tráfico: solo se afirma habilidad de ordenación (AUC).
- **No todo es una probabilidad calibrada.** Engelamiento y turbulencia son puntuaciones de riesgo experimentales (solo AUC, solo PIREP de EE. UU.); las estelas son condiciones favorables a la persistencia (aire sobresaturado de hielo), no estelas pronosticadas.
- **Cifras descriptivas.** La tabla por aeropuerto y la comparación con el conjunto en bruto se calcularon después de abrir el test cerrado, o sobre el test walk-forward de la fase 2 sin reserva sellada: son resultados descriptivos retrospectivos, no confirmatorios; la verificación confirmatoria es la ventana prospectiva.
- **Estelas: la verdad es la humedad, no las estelas.** Una estación de radiosondeo (Madrid) y 1 063 tramos IAGOS. El GEFS en bruto es peor que la climatología (BSS -0.164 [-0.209, -0.115]): toda la habilidad sale de la calibración. La exposición del tráfico de la fase 6 es modelada, no observada.
- **La niebla es rara.** El test de Madrid tuvo 53 noches con LVP en 790; en los aeropuertos nuevos solo 2 de 9 son reportables; 4 de las 23 celdas del panel dicen «no evaluable», entre ellas Gran Canaria (GCLP), con 0 noches de niebla en 698, que muestra la climatología. Málaga no tiene habilidad en niebla (BSS +0.003 [-0.006, +0.008]).
- **Viento en Canarias.** El método de la fase 1 falla con el alisio (BSS frente a la climatología: GCLP -1.70, GCXO -2.69). El modelo final lo hace mucho mejor (tabla de arriba), pero su mejora sobre la climatología no está demostrada en GCLP y GCXO.
- **Tests reabiertos.** Los de engelamiento, turbulencia y estelas se reabrieron tras revisiones (tabla de «Cómo se verifica»): son pasadas corregidas, no conjuntos de reserva nuevos.
- **Viento dependiente de la ráfaga IFS.** El archivo IFS ENS no tiene ráfaga en las pasadas del 2024-04-01 al 2024-11-12; esos casos no entran.
- **Límites del panel.** En altura solo cubre de 24 a 48 h; el viento en altura empieza en FL240; el marcador es provisional, no confirmatorio.
<!-- END limitations -->

## Cómo ejecutarlo

```bash
python3.12 -m venv ~/.venvs/awr                                        # entorno fuera del repositorio
~/.venvs/awr/bin/pip install -r requirements.txt
~/.venvs/awr/bin/python -m pytest -q                                   # tests unitarios
~/.venvs/awr/bin/python scripts/render_readme.py --check               # ¿números y figura de resultados al día?
~/.venvs/awr/bin/python scripts/phase7_panel.py daily                  # el panel de 72 horas de hoy (también: build, check, zip)
~/.venvs/awr/bin/python scripts/phase1_crosswind.py                    # fase 1 de principio a fin
~/.venvs/awr/bin/python scripts/phase1_crosswind.py --check-manifest   # ¿entradas idénticas a la pasada publicada?
~/.venvs/awr/bin/python scripts/phase3_figures.py --final              # figuras de la fase 3 a partir de los resultados guardados
~/.venvs/awr/bin/python scripts/phase4_icing.py --figures              # figuras de la fase 4 a partir de los resultados guardados
~/.venvs/awr/bin/python scripts/phase5_turbulence.py --figures         # figuras de la fase 5 a partir de los resultados guardados
~/.venvs/awr/bin/python scripts/phase6_contrails.py --figures          # figuras de la fase 6 a partir de los resultados guardados
~/.venvs/awr/bin/python scripts/phase6_iagos.py rescore --note "..."   # tablas del paso 2 de la fase 6 desde entradas guardadas (la apertura está cerrada)
```

Las entradas (series puntuales del conjunto, METAR y el resto de observaciones) se leen de `AWR_DATA_DIR`,
fuera del repositorio; `results/phase1/input_manifest.json` lista cada archivo de entrada de la fase 1 con su
SHA-256.

**Stack:** Python 3.12 · numpy, pandas, scipy, matplotlib · xarray, Zarr e Icechunk (archivos en la nube
leídos de forma perezosa) · pyarrow · scikit-learn y PyTorch en CPU (extra opcional `ml`) · MapLibre y GSAP en
el panel.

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

## Estructura del repositorio

| Ruta | Contenido |
|---|---|
| `awr/` | Biblioteca: acceso a datos, física, post-procesado, verificación, custodia y recibos |
| `awr/panel/` | El panel de 72 horas: generador del sitio, pantallas, sellos |
| `scripts/` | Un punto de entrada por fase; `render_readme.py` escribe cada número de estos documentos |
| `results/` | Archivos de resultados publicados (CSV, JSON) por fase: la fuente de cada cifra |
| `docs/` | Método, resultados y limitaciones por peligro; protocolos; licencias de datos (en inglés) |
| `tests/` | Tests unitarios (pytest) y tests del panel |

## Hoja de ruta

<!-- BEGIN roadmap -->
- **En marcha: ventana prospectiva** (viento hasta el 2027-10-20, niebla hasta el 2028-03-31). Decide si el modelo final pasa a ser el modelo servido en todos los aeropuertos.
- **En marcha: captura del TAF oficial**, para compararlo con el modelo a partir de 2027.
- **Prevista: fase 8**, nowcasting de 0 a 6 horas, para viento y niebla, de hora en hora de +1 a +6 h y actualizado cada 30 minutos, a partir de METAR y satélite (radar si resulta viable).
<!-- END roadmap -->

## Historia del proyecto

El proyecto se construyó por fases, cada una con un protocolo congelado antes de su test:

| Fase | Contenido |
|---|---|
| 0 | Auditoría de datos y recolector de miembros |
| 1 | Criterio de viento de configuración de pista en Madrid y Málaga |
| 2 | Post-procesado del viento (EMOS, regresión logística, red distribucional) |
| 3 | Niebla y procedimientos de baja visibilidad en Madrid y Málaga |
| 4 | Engelamiento en vuelo por nivel de vuelo |
| 5 | Turbulencia en aire claro por nivel de vuelo |
| 6 | Estelas persistentes: radiosondeos, humedad medida por aviones, exposición modelada del tráfico |
| 7 | Diez aeropuertos más (test cerrado), el panel de 72 horas, ventana prospectiva, captura del TAF |

El registro completo de cada fase (resultados principales, comparaciones de métodos, reaperturas y
salvedades) está en [`docs/phases.es.md`](docs/phases.es.md).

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

---

Desarrollado con la ayuda de herramientas de IA.

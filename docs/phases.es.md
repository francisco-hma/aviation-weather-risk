# Historia del proyecto, fase a fase

[English](phases.md) | Español

El [README](../README.es.md) da el modelo final de cada peligro. Esta página guarda el registro completo: los resultados
por aeropuerto, el diseño de la verificación con las veces que se abrió cada test, todas las limitaciones y, en el orden en
que se hizo el trabajo, el resultado principal declarado de antemano en cada fase, las comparaciones de métodos, las
reaperturas y todas las salvedades. Cada cifra la escribe
`scripts/render_readme.py` a partir de `results/`; el método detallado de cada peligro está en el documento
enlazado al final de su sección (en inglés).

> **Proyecto de investigación y divulgación.** No es un servicio de meteorología aeronáutica (ICAO Anexo 3 /
> Reglamento (UE) 2017/373); no sirve para planificar vuelos ni para uso operativo. Datos de pistas del AIP
> España, AIRAC AMDT 11/26: no para navegación.

## Qué es cada salida

| Peligro | Tipo de salida | Qué se verifica |
|---|---|---|
| Viento en pista | Probabilidad calibrada | Brier skill y fiabilidad frente al METAR: Madrid y Málaga en un test walk-forward, diez aeropuertos más en un test cerrado |
| Niebla y baja visibilidad | Probabilidad calibrada | Brier skill frente al METAR: habilidad declarada de antemano solo en Madrid; en los aeropuertos nuevos solo son reportables los que tienen suficientes noches de niebla (véase la sección de la fase 7) |
| Engelamiento en vuelo | Puntuación de riesgo experimental: la probabilidad está calibrada a la muestra de reportes de piloto, no a la atmósfera | Habilidad de ordenación (AUC) frente a reportes de piloto de EE. UU.; no se afirma habilidad sobre España; el modelo principal (declarado de antemano) y el entregado (elegido en validación) se dan por separado |
| Turbulencia en aire claro | Puntuación de riesgo experimental, como el engelamiento | Habilidad de ordenación (AUC) frente a reportes de piloto de EE. UU.; no se afirma habilidad sobre España |
| Estelas persistentes | Probabilidad calibrada de aire sobresaturado de hielo: *condiciones favorables a estelas persistentes*, no un pronóstico de estelas | Brier skill frente a la humedad de radiosondeos y de aviones; no se observa ni se verifica ninguna estela; la exposición del tráfico es modelada |

La congelación y la apertura de los tests difieren según la fase: las fases 1 y 2 son tests walk-forward sin reserva
sellada ni registro de aperturas, y las posteriores se abrieron una, dos o tres veces; la tabla de «Cómo se verifica» más
abajo da el recuento y el motivo de cada evaluación. La comparación por aeropuerto con el conjunto
en bruto (fase 7) es descriptiva y retrospectiva, no un resultado confirmatorio.

## Estado por fase

<!-- BEGIN status -->
| Fase | Peligro / contenido | Estado | Resultado principal | Detalles |
|---|---|---|---|---|
| 0 | Auditoría de datos, recolector de miembros | hecha | - | [`docs/data_sources.md`](data_sources.md) |
| 1 | Viento cruzado y criterio de viento de configuración de pista, LEMD/LEMG | hecha | BSS de E3 LEMG +0.52 [+0.48, +0.55] · LEMD +0.16 [+0.11, +0.21] | [`docs/crosswind.md`](crosswind.md) |
| 2 | Post-procesado (logística, EMOS, red distribucional) | hecha | E3 BSS frente a la climatología: LEMG L2 +0.593 [+0.558, +0.627] · LEMD L1c +0.467 [+0.427, +0.503] (condicionado a la disponibilidad de ráfaga IFS) | [`docs/phase2_results.md`](phase2_results.md) |
| 3 | Baja visibilidad, niebla y LVP aproximado, LEMD/LEMG | hecha (éxito en LEMD; sin habilidad en LEMG) | LVP en LEMD, noches de oct-mar: L1 BSS +0.169 [+0.081, +0.240] frente a la climatología | [`docs/fog.md`](fog.md) |
| 4 | Engelamiento en vuelo por nivel de vuelo | hecha | AUC 0.807 [0.782, 0.834] (PIREP de EE. UU.; +0.087 frente a la climatología) | [`docs/icing.md`](icing.md) |
| 5 | Turbulencia en aire claro por nivel de vuelo | hecha | AUC 0.766 [0.747, 0.782] (PIREP de EE. UU.; +0.129 frente a la climatología) | [`docs/turbulence.md`](turbulence.md) |
| 6 | Estelas de condensación persistentes | hecha (pasos 1-3) | Paso 1: L1 frente a la climatología BSS +0.307 [+0.265, +0.347] (sondeos de Madrid); paso 2: L1 congelado frente a la climatología BSS +0.475 [+0.376, +0.552] (IAGOS), L1 - ERA5 -0.068 [-0.113, -0.030] | [`docs/contrails.md`](contrails.md) |
| 7 | Vista integrada a 72 horas por aeropuerto y ruta | en curso (test cerrado hecho; panel de 72 h construido; ventana prospectiva en marcha) | Test cerrado 2025+, BSS(B) - BSS(A0) medio: viento +0.63 [+0.35, +1.30] (8 de 10) · niebla +0.114 [+0.063, +0.182] (2 de 9) | [`docs/airports_results.md`](airports_results.md) · [`docs/panel.md`](panel.md) |
<!-- END status -->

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

## Resultados por peligro

El modelo final de cada peligro, con su referencia y su intervalo; los titulares están en el [README](../README.es.md#resultados).

<!-- BEGIN key-results-table -->
| Peligro | Qué se pronostica | Verificado con | Habilidad del modelo final (IC 95 %) | Referencia |
|---|---|---|---|---|
| Viento cruzado y de cola | Probabilidad calibrada de que se supere el límite de viento cruzado o de cola de la pista según el AIP, cada 3 h hasta 72 h | METAR (Madrid 24 065 y Málaga 34 458 casos) | Madrid BSS +0.467 [+0.427, +0.503] · Málaga BSS +0.593 [+0.558, +0.627] (2022-2026)<br>Otros diez aeropuertos: ganancia media de BSS de +0.63 [+0.35, +1.30] sobre el modelo anterior (sin GCLP y GCXO, unos +0.07; 2025-26, 8 de 10 reportables) | climatología; modelo anterior |
| Niebla y baja visibilidad | Probabilidad calibrada de procedimientos de baja visibilidad en Madrid la noche siguiente; en los demás aeropuertos, de visibilidad < 800 m | METAR (Madrid 790 noches) | Madrid BSS +0.200 [+0.081, +0.299] (noches de oct-mar, 2022-2026)<br>Otros nueve aeropuertos: ganancia media de BSS de +0.114 [+0.063, +0.182] sobre el modelo anterior (2025-26, 2 de 9 reportables) | climatología; modelo anterior |
| Engelamiento en vuelo | **Experimental sobre España — verificado solo con reportes de piloto de EE. UU..** Puntuación de riesgo experimental (probabilidad calibrada a la muestra PIREP) de engelamiento moderado o severo por nivel de vuelo, 24-48 h | PIREP de EE. UU. (3 979 reportes); sin verificación sobre España | AUC 0.821 [0.794, 0.847] (modelo entregado L2); modelo principal L1: AUC 0.807 [0.782, 0.834] | climatología, AUC 0.720 [0.687, 0.756] |
| Turbulencia en aire claro | **Experimental sobre España — verificado solo con reportes de piloto de EE. UU..** Puntuación de riesgo experimental de turbulencia moderada o peor, FL240-FL445, 24-48 h | PIREP de EE. UU. (14 148 reportes); sin verificación sobre España | AUC 0.766 [0.747, 0.782] (modelo principal y entregado L1) | climatología, AUC 0.637 [0.613, 0.661] |
| Condiciones favorables a estelas persistentes | Probabilidad calibrada de aire sobresaturado respecto al hielo (ISSR; no se pronostican estelas) a 300, 250 y 200 hPa, 24-36 h | humedad: radiosondeos de Madrid (2 753 casos) y aviones IAGOS (1 063 tramos); ninguna estela observada | BSS +0.307 [+0.265, +0.347] (sondeos) · +0.475 [+0.376, +0.552] (IAGOS) | climatología |

BSS: Brier skill score frente a la referencia (0 = no mejora a la referencia, 1 = perfecto). AUC: lo bien que la probabilidad ordena los sucesos reportados por encima de los no sucesos (0.5 = azar). Intervalos al 95 % por bootstrap por bloques. «Modelo anterior»: el procedimiento de la fase que se evaluó antes en esos aeropuertos. «Probabilidad calibrada»: se comprobó que las probabilidades pronosticadas coinciden con la frecuencia observada. «Puntuación de riesgo experimental»: solo se comprobó cómo ordena los casos, contra reportes de piloto de EE. UU.; no se afirma calibración sobre la atmósfera ni habilidad sobre España. «Modelo principal»: el declarado de antemano; «modelo entregado»: el elegido en validación.

**Veredictos de las reglas declaradas de antemano.** Viento: el test principal de la fase 1 supera a la climatología en Madrid y en Málaga; en los otros aeropuertos la mejora queda demostrada (Holm). Niebla: éxito en Madrid, sin habilidad en Málaga; mejora demostrada en los otros aeropuertos. Engelamiento: éxito parcial (en el modelo principal el conjunto solo añade +0.011 [+0.004, +0.017] de AUC sobre el miembro de control, por debajo del margen de 0.02 fijado en el plan). Turbulencia: éxito. Estelas: éxito.
<!-- END key-results-table -->

## Resultados por aeropuerto

<!-- BEGIN airports-skill -->
El modelo candidato B, celda a celda, del 2025-01-01 al 2026-11-30. El panel no abre con él en todos los aeropuertos: la regla sellada solo lo sirve donde el test cerrado lo demostró, y en los demás se mantiene el modelo anterior A0 (última columna). Es descriptivo: se calculó después de abrir el test cerrado y no es un contraste declarado de antemano; la verificación confirmatoria es la ventana prospectiva. Una celda con menos de 5 eventos en el periodo dice «no evaluable».

| Aeropuerto | Viento: BSS frente a la climatología | Viento: menor Brier score que el conjunto en bruto | Niebla (visibilidad < 800 m, noche siguiente): BSS frente a la climatología | Viento: modelo con el que abre el panel |
|---|---|---|---|---|
| Madrid-Barajas (LEMD) ¹ | +0.27 [+0.19, +0.34] | 30.0 % [27.3, 32.4] ² | +0.08 [-0.14, +0.26] (10 eventos) | B |
| Málaga-Costa del Sol (LEMG) ¹ | +0.35 [+0.30, +0.41] | 16.4 % [13.8, 19.1] ² | +0.00 [-0.11, +0.05] (6 eventos) | B |
| Barcelona-El Prat (LEBL) | +0.32 [+0.25, +0.38] | 22.8 % [19.8, 25.5] | -0.00 [-0.01, +0.01] (8 eventos) | A0 (BSS +0.09) |
| Palma de Mallorca (LEPA) | +0.49 [+0.43, +0.54] | 34.0 % [27.4, 40.4] | +0.09 [+0.05, +0.14] (20 eventos) | B |
| Alicante-Elche (LEAL) | +0.13 [+0.07, +0.19] | 10.5 % [-2.4, 24.3] | no evaluable (1 evento) | A0 (BSS +0.09) |
| Gran Canaria (GCLP) | +0.15 [-0.04, +0.27] | 25.7 % [-3.6, 49.2] | no evaluable (0 eventos); se muestra la climatología | A0 (BSS -1.70) |
| Tenerife Sur (GCTS) | +0.00 [-0.01, +0.02] | 2.6 % [1.0, 4.4] | no evaluable (1 evento) | A0 (BSS -0.01) |
| Tenerife Norte (GCXO) | +0.09 [-0.05, +0.17] | 89.3 % [83.5, 94.0] ⁴ | +0.14 [+0.10, +0.18] (86 eventos) | A0 (BSS -2.69) |
| Valencia (LEVC) | +0.13 [+0.03, +0.21] | 9.3 % [2.0, 16.1] | no evaluable (3 eventos) | A0 (BSS +0.06) |
| Sevilla (LEZL) | +0.38 [+0.30, +0.45] | -0.8 % [-8.3, 6.2] | sin pronóstico ³ | B |
| Bilbao (LEBB) | +0.40 [+0.30, +0.47] | 3.2 % [-0.6, 6.6] | +0.04 [-0.03, +0.09] (18 eventos) | B |
| Ibiza (LEIB) | +0.59 [+0.55, +0.62] | 38.0 % [33.9, 41.9] | +0.01 [-0.01, +0.04] (6 eventos) | A0 (BSS +0.38) |

¹ LEMD y LEMG no entraron en el test cerrado (solo prospectivos): sus cifras están fuera de la muestra del modelo, pero no a ciegas. ² Del test de la fase 2 (2022-2026). ³ LEZL entrenó el modelo de niebla de la fase 3, así que no tiene pronóstico de niebla propio. ⁴ Tenerife Norte: la cifra refleja sobre todo un conjunto sin corregir muy malo en ese aeropuerto.
<!-- END airports-skill -->

## Cómo se verifica

<!-- BEGIN verification -->
- **Qué es y qué no es esta evidencia.** El proyecto se construyó entre el 30 de noviembre y el 10 de diciembre de 2026, y las herramientas de IA escribieron la mayor parte del código. Los tests históricos son una verificación retrospectiva, con los modelos fijados antes de cada apertura de sus datos de test; no son un preregistro a ciegas. La evidencia más fuerte vendrá de la ventana prospectiva que empezó el 2026-12-03. Cada pronóstico se sella, con un recibo, antes de que exista su observación. Eso no es lo mismo que «a ciegas»: el panel enseña al autor puntuaciones provisionales.
- **Congelado antes de puntuar.** Cada modelo, su referencia y su regla de éxito se fijaron, con su SHA-256, antes de mirar el periodo de test, salvo en las fases 1 y 2 (tests walk-forward sin reserva sellada ni registro de aperturas). No todos los tests se abrieron una sola vez: cuando una revisión obligó a reabrir uno, se dice, con el motivo y con los resultados de cada apertura (tabla de abajo y [`docs/phases.es.md`](phases.es.md)).
- **Fuera de muestra.** Madrid y Málaga: test walk-forward por años (2022-2026). Los otros diez aeropuertos: un test cerrado del 2025-01-01 al 2026-11-30, en custodia hasta abrirse una sola vez (2026-12-02).
- **Referencias que hay que batir.** Climatología walk-forward (construida solo con el pasado), persistencia, el conjunto en bruto y el modelo anterior.
- **Incertidumbre.** Bootstrap por bloques de 7 días (10 000 remuestreos), con bloques de 14 días como sensibilidad; corrección de Holm en los cuatro titulares del test cerrado.
- **Muestra mínima.** Una celda por debajo de la muestra mínima declarada sale como «n/r», sin p-valor; en el panel, una celda con menos de 5 eventos dice «no evaluable», no «sin habilidad».
- **Ventana prospectiva** (en marcha desde el 2026-12-03). Viento: 46 semanas, hasta el 2027-10-20. Niebla: hasta el 2028-03-31, con una sola apertura, no antes del 2028-04-03. Cada pasada diaria se sella con un recibo antes de que exista su observación ([cómo](phases.es.md#fase-7-pasadas-selladas-y-recibos)).
- **Frente a los predictores.** Se captura cada hora el TAF oficial de los 12 aeropuertos. El protocolo de comparación se fijó antes de comparar nada ([`docs/taf_comparison_protocol.md`](taf_comparison_protocol.md), SHA-256 `24fe1fd3173eee62…`); la comparación se abre en 2027.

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

Documentos de diseño (en inglés): [`airports_protocol.md`](airports_protocol.md) (test cerrado) y el protocolo de cada
fase, enlazado desde su sección más abajo.

## Limitaciones completas

<!-- BEGIN limitations-full -->
- **Engelamiento y turbulencia solo se verifican en los EE. UU. contiguos**, con reportes de piloto (3 979 y 14 148 reportes). Los mapas sobre España usan los mismos modelos sin habilidad verificada allí. En Europa occidental, frente a la humedad medida por aviones IAGOS, el modelo de engelamiento fue peor que el índice del GEFS en bruto: AUC 0.881 frente a 0.910 ([`docs/icing_europe.md`](icing_europe.md)). Los PIREP son subjetivos y siguen al tráfico: solo se afirma habilidad de ordenación (AUC).
- **No todo es una probabilidad calibrada.** Engelamiento y turbulencia son puntuaciones de riesgo experimentales (solo AUC, solo PIREP de EE. UU.); las estelas son condiciones favorables a la persistencia (aire sobresaturado de hielo), no estelas pronosticadas.
- **Cifras descriptivas.** La tabla por aeropuerto y la comparación con el conjunto en bruto se calcularon después de abrir el test cerrado, o sobre el test walk-forward de la fase 2 sin reserva sellada: son resultados descriptivos retrospectivos, no confirmatorios; la verificación confirmatoria es la ventana prospectiva.
- **Estelas: la verdad es la humedad, no las estelas.** Una estación de radiosondeo (Madrid) y 1 063 tramos IAGOS. El GEFS en bruto es peor que la climatología (BSS -0.164 [-0.209, -0.115]): toda la habilidad sale de la calibración. La exposición del tráfico de la fase 6 es modelada, no observada.
- **La niebla es rara.** El test de Madrid tuvo 53 noches con LVP en 790; en los aeropuertos nuevos solo 2 de 9 son reportables; 4 de las 23 celdas del panel dicen «no evaluable», entre ellas Gran Canaria (GCLP), con 0 noches de niebla en 698, que muestra la climatología. Málaga no tiene habilidad en niebla (BSS +0.003 [-0.006, +0.008]).
- **Viento en Canarias.** El método de la fase 1 falla con el alisio (BSS frente a la climatología: GCLP -1.70, GCXO -2.69). El modelo final lo hace mucho mejor (tabla de arriba), pero su mejora sobre la climatología no está demostrada en GCLP y GCXO.
- **Tests reabiertos.** Los de engelamiento, turbulencia y estelas se reabrieron tras revisiones (tabla de «Cómo se verifica»): son pasadas corregidas, no conjuntos de reserva nuevos.
- **Viento dependiente de la ráfaga IFS.** El archivo IFS ENS no tiene ráfaga en las pasadas del 2024-04-01 al 2024-11-12; esos casos no entran.
- **Cambios del modelo durante el periodo.** El IFS ENS cambió de ciclo tres veces: 48r1 el 2023-06-27 (ENS 18 → 9 km), 49r1 el 2024-11-12 y 50r1 el 2026-05-12, así que la relación entre pronóstico y observación puede no ser estacionaria; el walk-forward lo mitiga reajustando cada año solo con los años anteriores, de modo que sigue un cambio con un retraso de hasta un año. Los modelos congelados del test cerrado (entrenados antes de 2025) nunca vieron 50r1: en ese test la ganancia de viento B - A0 fue +0.48 [+0.25, +1.08] antes de 50r1 y +0.07 [+0.01, +0.11] después, un corte descriptivo que además cambia de estación, así que no se atribuye solo al ciclo. En Madrid, reajustar la niebla solo con las temporadas posteriores a 48r1 no mejoró nada ([`docs/fog.md`](fog.md)).
- **Límites del panel.** En altura solo cubre de 24 a 48 h; el viento en altura empieza en FL240; el marcador es provisional, no confirmatorio.
- **Desviaciones de la fase 8.** El ensayo operativo de 24 h se descartó y el criterio del satélite se leyó con 24 emisiones en vez de 48, y no se hizo la comparación de 48 ranuras archivo-directo: [`docs/nowcast.md`](nowcast.md#51-deviations-from-the-written-plan).
<!-- END limitations-full -->

## El panel

<!-- BEGIN panel-short -->
Una página web estática que se regenera cada día tras capturar el pronóstico y se abre desde disco, sin servidor. Muestra los 12 aeropuertos y los peligros en altura sobre España para las próximas 72 horas, en inglés o en español. Cada pronóstico lleva un sello que dice qué mostró su propio test (por ejemplo «demostrado» o «no evaluable»).

| Pantalla | Qué muestra |
|---|---|
| **Resumen** | Los aeropuertos con aviso, cada uno con su curva de 72 horas, junto a un mapa de España con las capas en crucero (la animación de arriba del README). |
| **Aeropuerto** | La respuesta en una frase, las pistas del AIP sobre la ortofoto PNOA con el viento cruzado, y la probabilidad hora a hora. |
| **Vuelo** | Engelamiento, turbulencia y estelas entre dos aeropuertos, visto de lado con el terreno, o en un mapa por nivel de vuelo. |
| **¿Acierta?** | Si los porcentajes se cumplen, un día que acertó y una falsa alarma, y todo el protocolo. |
| **Solo en el panel local** | Las próximas 6 horas, los pronósticos pasados frente al METAR y el marcador provisional de la ventana prospectiva. |
<!-- END panel-short -->

Las capturas, los colores y el comando para generarlo están más abajo, en «Fase 7: el panel de 72 horas».

## Tomado de otros

- Pronósticos: ECMWF IFS ENS y AIFS ENS (AIFS solo se probó en la fase 2) y NOAA GEFS, a través del archivo de
  dynamical.org y de los datos abiertos de NOAA en AWS. El proyecto no ejecuta ningún modelo meteorológico.
- Observaciones: METAR y PIREP (Iowa Environmental Mesonet), radiosondeos IGRA, IAGOS, ERA5 y ADS-B de
  OpenSky; pistas del AIP España; capas de mapa y terreno según la sección de datos.
- Métodos: técnicas publicadas (EMOS, redes distribucionales, regresión logística, gradient boosting, el
  criterio de Schmidt-Appleman, índices de turbulencia, bootstrap por bloques, correcciones de Holm y de
  Benjamini-Hochberg), citadas en las referencias. La aportación es combinarlas, adaptarlas a estos peligros y
  aeropuertos y verificarlas; no se presenta ningún método estadístico nuevo.
- Software: numpy, pandas, scipy, scikit-learn, PyTorch, xarray, Zarr, Icechunk, MapLibre, GSAP.

## Conclusiones y trabajo futuro

<!-- BEGIN conclusions -->
- **La línea más prometedora son las condiciones favorables a estelas persistentes.** Muestra una habilidad clara (retrospectiva; BSS frente a la climatología +0.307 [+0.265, +0.347] con radiosondeos de Madrid y +0.475 [+0.376, +0.552] con la humedad medida por aviones IAGOS).
  - *Contexto de la literatura:* estudios publicados estiman que pequeños cambios de altitud en un pequeño porcentaje de los vuelos podrían eliminar la mayor parte del forzamiento climático de las estelas en la región estudiada (Teoh et al. 2020, espacio aéreo japonés).
  - *Lo que AWR ha medido:* AWR solo midió la habilidad de las condiciones favorables a estelas persistentes (no estelas observadas, no impacto climático, no evitación).
  - *Trabajo futuro:* verificar contra estelas realmente observadas en imágenes de satélite, extender a todo el espacio aéreo europeo y estimar el impacto climático evitable con pequeños cambios de ruta.
- **Segunda: el posprocesado del viento en pista**: un 30.0 % y un 16.4 % menos de Brier score que el conjunto en bruto en Madrid y Málaga (retrospectivo: test walk-forward, sin reserva sellada).
- **Con honestidad:** la niebla (suceso raro; solo 2 de 9 aeropuertos nuevos son reportables) y el engelamiento y la turbulencia sobre España (verificados solo con reportes de piloto de EE. UU.) necesitan más datos o una verificación europea antes de poder afirmar habilidad.
<!-- END conclusions -->

## Hoja de ruta

<!-- BEGIN roadmap -->
- **En marcha:** la ventana prospectiva (viento hasta el 2027-10-20, niebla hasta el 2028-03-31), que decide si el modelo final pasa a ser el servido en todos los aeropuertos, y la captura del TAF oficial, para compararlo con el modelo a partir de 2027.
- **En marcha: fase 8**, nowcasting de 0 a 6 horas de viento y niebla en 12 aeropuertos con METAR y nubes de satélite MSG. Test cerrado hecho y abierto una vez: 6 de 6 comparaciones principales salen demostradas; BSS frente a la persistencia 0.290 en viento y 0.061 en niebla (pequeña). Etiquetas no ciegas; la confirmación sellada es la ventana prospectiva de la fase 8, que aún no ha dado resultados. No se demostró una mejora predictiva adicional con los productos satelitales utilizados. Método y límites: [`docs/nowcast.md`](nowcast.md).
- **Después de la v1.0 (fase 8 y publicación): v2.0, probabilidad de regiones de estelas persistentes (ISSR) verificada.** Sin empezar. Alcance: [`docs/v2-contrails-scope.md`](v2-contrails-scope.md).
  - Calibración de la probabilidad de ISSR del IFS ENS, cruda frente a corregida de humedad, con IAGOS 2023-24 como verdad.
  - Detecciones de satélite publicadas solo para comprobar la discriminación (AUC), con filtro de visibilidad (tráfico OpenSky y máscara de nubes MSG) y el rango de la tasa de detección declarado antes.
  - Globos sonda Vaisala RS41 en la ventana prospectiva sellada, como métrica secundaria y con su sesgo seco declarado.
  - Persistencia (análisis del IFS 24 h antes) como referencia.
  - Fuera de v2.0: atribución vuelo-estela, detector propio, CoCiP salvo como contexto, producto operativo.
<!-- END roadmap -->

## Referencias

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
- Teoh, R., Schumann, U., Majumdar, A. and Stettler, M. E. J. (2020). Mitigating the climate forcing of aircraft contrails by small-scale diversions and technology adoption. *Environmental Science & Technology*, 54(5), 2941-2950. <https://doi.org/10.1021/acs.est.9b05608> (contexto de la literatura sobre mitigación de estelas; sus cifras no se reproducen aquí)
<!-- END references -->

## Estructura del repositorio

| Ruta | Contenido |
|---|---|
| `awr/` | Biblioteca: acceso a datos, física, post-procesado, verificación, custodia y recibos |
| `awr/panel/` | El panel de 72 horas: generador del sitio, pantallas, sellos |
| `scripts/` | Un punto de entrada por fase; `render_readme.py` escribe cada número de estos documentos |
| `results/` | Archivos de resultados publicados (CSV, JSON) por fase: la fuente de cada cifra |
| `docs/` | Método, resultados y limitaciones por peligro; protocolos; licencias de datos (en inglés) |
| `tests/` | Tests unitarios (pytest) y tests del panel |

## Reproducir cada fase

```bash
~/.venvs/awr/bin/python scripts/phase1_crosswind.py                    # fase 1 de principio a fin
~/.venvs/awr/bin/python scripts/phase3_figures.py --final              # figuras de la fase 3 a partir de los resultados guardados
~/.venvs/awr/bin/python scripts/phase4_icing.py --figures              # figuras de la fase 4 a partir de los resultados guardados
~/.venvs/awr/bin/python scripts/phase5_turbulence.py --figures         # figuras de la fase 5 a partir de los resultados guardados
~/.venvs/awr/bin/python scripts/phase6_contrails.py --figures          # figuras de la fase 6 a partir de los resultados guardados
~/.venvs/awr/bin/python scripts/phase6_iagos.py rescore --note "..."   # tablas del paso 2 de la fase 6 desde entradas guardadas (la apertura está cerrada)
```

**Stack:** Python 3.12 · numpy, pandas, scipy, matplotlib · xarray, Zarr e Icechunk (archivos en la nube
leídos de forma perezosa) · pyarrow · scikit-learn y PyTorch en CPU (extra opcional `ml`) · MapLibre y GSAP en
el panel.

## Fase 1: el criterio de viento de configuración de pista en Madrid y Málaga

<!-- BEGIN phase1 -->
> **Peligro 1 · criterio de viento de configuración de pista en Madrid y Málaga** (resultado principal, declarado de antemano: Brier skill score de E3 frente a una climatología walk-forward, plazos nominales 9-72 h, intervalo bootstrap por bloques al 95 %)
>
> - **Málaga (LEMG)** (plazos evaluados 9-72 h): la probabilidad del conjunto combinado IFS ENS + GEFS, con corrección de velocidad walk-forward, supera a la climatología: BSS +0.52 [+0.48, +0.55]; frente a persistencia +0.49 [+0.45, +0.52]. Sin la corrección (combinado en bruto): +0.52 [+0.48, +0.55]; la corrección de velocidad walk-forward no marca una diferencia clara (diferencia pareada de BSS, corregido - bruto, -0.000 [-0.009, +0.007]).
> - **Madrid-Barajas (LEMD)** (plazos evaluados 9-69 h): la probabilidad del conjunto combinado IFS ENS + GEFS, con corrección de velocidad walk-forward, supera a la climatología: BSS +0.16 [+0.11, +0.21]; frente a persistencia +0.14 [+0.10, +0.19]. Sin la corrección (combinado en bruto): +0.21 [+0.17, +0.27]; la corrección de velocidad walk-forward la empeora (diferencia pareada de BSS, corregido - bruto, -0.057 [-0.091, -0.023]).
> - 2 011 (LEMD) / 2 011 (LEMG) pasadas reales del conjunto de las 00 UTC, 30 902 (LEMD) / 44 178 (LEMG) pares predicción-observación, sin mirada al futuro (verificado con tests). Comparación multimodelo: informada.
<!-- END phase1 -->

![Resultado principal: habilidad y fiabilidad de P(E3) en Málaga y Madrid](img/phase1_headline.png)

Madrid-Barajas y Málaga mantienen una *configuración de pista preferente* mientras el viento
lo permite; el AIP (AD 2.20) da el límite: 10 kt de viento de cola y/o 20 kt de viento cruzado,
incluidas las rachas. **E3** es el suceso «se supera ese criterio de viento del AIP», pronosticado como
una probabilidad para cada hora válida cada 3 horas hasta 72 h vista a partir de las pasadas de las 00 UTC.
Cada miembro del conjunto da un viento cruzado y un viento de cola en las cabeceras de pista del AIP; la
probabilidad es la fracción de miembros por encima del límite, combinada entre modelos, con una corrección
mínima de velocidad walk-forward (declarada de antemano como sistema principal; el post-procesado propiamente
dicho es la fase 2). Solo se evalúan plazos de <!--v:min_lead-->9<!--/v--> h o más: las 09 UTC son la primera
hora válida después de que se supone disponible la predicción combinada (07:40 UTC; las pasadas llegan de 6 a
8 horas después de la hora nominal). El plazo se mide hasta el final de la ventana de verificación de 3 horas,
así que en el primer plazo ya ha transcurrido parte de la ventana (06:00, 09:00] UTC. Los plazos evaluados
llegan hasta <!--v:p.LEMD.lead_max-->69<!--/v--> h en Madrid (allí E3 se evalúa solo de 07 a 23 h locales) y
<!--v:p.LEMG.lead_max-->72<!--/v--> h en Málaga. Dos referencias, ambas construidas solo con el pasado: una
climatología walk-forward (años anteriores) y la persistencia (anclada en la observación de las 06 UTC); la
corrección de velocidad usa solo días válidos anteriores. Un TAF solo puede decir PROB30 o PROB40; esto da una
probabilidad continua para el umbral exacto del AIP.

**Lo que debe llevarse el lector:** en Málaga la probabilidad combinada tiene habilidad hasta las 72 h, con o
sin la corrección, aunque su intervalo de probabilidad más alto es demasiado confiado (predicción media
<!--v:rel.LEMG.pool_cor.top_p-->98%<!--/v--> frente a <!--v:rel.LEMG.pool_cor.top_o-->88%<!--/v--> observado,
corregida). En Madrid el conjunto combinado en bruto tiene habilidad (<!--v:p.LEMD.raw-->+0.21 [+0.17, +0.27]<!--/v-->)
y la corrección de velocidad walk-forward la empeora (diferencia pareada
<!--v:p.LEMD.cor_minus_raw-->-0.057 [-0.091, -0.023]<!--/v-->): el resultado principal corregido y declarado de antemano
subestima lo que hace allí el conjunto en bruto. GEFS por sí solo no tiene habilidad en Madrid (apenas recoge el
ciclo diurno de rachas del aeropuerto). Sustituir la corrección de un factor por un post-procesado propiamente
dicho es justo para lo que sirve la fase 2.

Ejecútalo: `~/.venvs/awr/bin/python scripts/phase1_crosswind.py` (un solo comando: verificación, figuras, tablas
y los números de esta página). Detalles, método y limitaciones: [`crosswind.md`](crosswind.md).

## Fase 2: post-procesado del viento

<!-- BEGIN phase2 -->
La fase 2 sustituye la corrección mínima de la fase 1 por un post-procesado que aprende de los errores pasados: EMOS, regresión logística, una regresión distribucional lineal (L1c) y una red distribucional (L2), con IFS ENS + GEFS (`ifs_gefs`) y test walk-forward por año (2022-2026, plazos de 9 a 72 h). El nivel que se entrega por aeropuerto se elige en el año de validación, nunca en el test. C es la climatología walk-forward y L0 el conjunto combinado en bruto.

**E3, condicionado a la disponibilidad de ráfaga IFS** (el archivo IFS ENS no tiene ráfaga en las pasadas 2024-04-01 - 2024-11-12; esos casos no entran):

| Aeropuerto | Nivel entregado (elegido en validación) | Casos | BSS frente a C | BSS frente a L0 | BSS frente a L0 sin 2024 | Q2: L2 - L1cm (BS) |
|---|---|---|---|---|---|---|
| Málaga (LEMG) | L2 | 34 458 | +0.593 [+0.558, +0.627] | +0.164 [+0.138, +0.191] | +0.160 [+0.130, +0.188] | -0.0078 [-0.0096, -0.0063] |
| Madrid-Barajas (LEMD) | L1c | 24 065 | +0.467 [+0.427, +0.503] | +0.300 [+0.273, +0.324] | +0.304 [+0.278, +0.330] | -0.0000 [-0.0018, +0.0018] |

El BSS frente a L0 mide la ganancia total del post-procesado (estadísticas por modelo, calendario, calibración y límite de coherencia de ráfaga juntos); la no linealidad de la red solo se atribuye con Q2, que en Madrid no se distingue de cero.

**AIFS (Q3, E3 de los dos aeropuertos):** B - R -0.00020 [-0.00028, -0.00013] con placebo p = 0.048 (el mínimo posible, 1/21); B - A +0.00076 [-0.00025, +0.00198]. AIFS aportó una mejora marginal (0.3 %) sobre la recalibración en E3 agrupado; frente al pronóstico original, inconcluyente. A es L2, fijado por el protocolo; el nivel operativo de E3 en Madrid es L1c.

**Limitaciones:** resultado condicionado a la ráfaga IFS disponible (2024 con menos casos y un año de validación más corto para 2025); dos aeropuertos; la referencia L0 pondera igual a todos los miembros. Detalle, cobertura y procedencia en [`docs/phase2_results.md`](phase2_results.md).
<!-- END phase2 -->

## Fase 3: baja visibilidad y niebla

<!-- BEGIN phase3 -->
La visibilidad baja y el techo bajo activan los Procedimientos de Baja Visibilidad (LVP) en Madrid-Barajas: menos movimientos, aproximaciones CAT II/III, combustible extra y alternativos que se deciden la tarde anterior. La fase 3 da la probabilidad de que la **noche siguiente (00-12 UTC)** tenga LVP aproximado (el criterio del AIP aplicado al METAR: RVR de 700 m o menos, visibilidad por debajo de 800 m sin RVR, o techo por debajo de 300 ft), emitida a las 07:40 UTC con las pasadas de las 00 UTC de IFS ENS y GEFS. Ninguno de los conjuntos globales archivados pronostica visibilidad ni nube baja, así que una pequeña capa estadística convierte humedad, viento, estabilidad, nubosidad y techo GEFS cerca de la superficie en una probabilidad; como Barajas tiene pocas noches de niebla por invierno, aprende también de seis aeropuertos españoles propensos a la niebla y mantiene una capa local de tres parámetros para el criterio de Barajas.

**La verificación es de Barajas y de Málaga, solo con METAR.** Contra la climatología y la persistencia walk-forward, en las mismas noches de octubre a marzo (temporadas de test 2022-23 a otoño de 2026): 790 noches, 53 con LVP aproximado, 117 bloques semanales para el bootstrap.

> **Resultado principal (LVP aproximado en Madrid-Barajas, noche siguiente, test 2022-2026):** Brier skill score de la logística conjunta L1 frente a la climatología **+0.169 [+0.081, +0.240]**; frente a la persistencia +0.164 [+0.089, +0.227]; mejor que ambas en las 5 temporadas. Veredicto de la regla declarada de antemano: **éxito**. El modelo entregado, elegido en validación (X-I4-hgb), da +0.200 [+0.081, +0.299].

**Salvedades, por orden de importancia:**

- *Málaga no tiene habilidad.* Ningún nivel supera a las referencias en LEMG (LVP, todo el año: L1 +0.003 [-0.006, +0.008]); con visibilidad por debajo de 800 m L1 es peor que la climatología (-0.099 [-0.206, -0.041]). El producto es para Barajas.
- *Exposición antes del congelado.* El test se abrió una sola vez, pero se vieron recuentos agregados de las temporadas de test mientras se escribía el diseño ([`docs/phase3_protocol.md`](phase3_protocol.md) sección 6b): el diseño se fijó antes de ver ninguna habilidad en el test, no sin conocer sus recuentos de sucesos.
- *Pocas noches, intervalos anchos.* Con 53 noches de LVP el intervalo del resultado principal es de unos ±0.08 en BSS, y el del modelo entregado es más ancho (+0.200 [+0.081, +0.299]). La climatología y la persistencia están empatadas (P frente a C +0.006 [-0.044, +0.053]).
- *GEFS solo es flojo:* L1 solo con GEFS da +0.074 [+0.026, +0.113], frente a +0.175 [+0.086, +0.242] con IFS solo; la información la aporta sobre todo IFS.
- *La habilidad en el test es menor que en desarrollo.* El modelo entregado puntúa +0.335 [+0.298, +0.368] en los seis aeropuertos de entrenamiento (visibilidad por debajo de 800 m; sus etiquetas se vieron en desarrollo) frente a +0.200 [+0.081, +0.299] en el test cerrado de Barajas, y esos aeropuertos comparten noches y situaciones sinópticas con Barajas.
- *LVP aproximado:* es el METAR, no la decisión de la torre.

![Resultado principal de la fase 3: probabilidad pronosticada y noches de LVP observadas en el invierno 2023-24 en Madrid](img/phase3_headline.png)

Detalles, limitaciones y reproducción: [`docs/fog.md`](fog.md); diseño: [`docs/phase3_protocol.md`](phase3_protocol.md).
<!-- END phase3 -->

## Fase 4: engelamiento en vuelo

<!-- BEGIN phase4 -->
El engelamiento en vuelo es difícil de ver desde tierra y las cartas actuales (SIGWX, SIGMET, WAFS) son categóricas
y deterministas. La fase 4 pide, para un nivel de crucero o de espera a uno o dos días vista, una *probabilidad*
de engelamiento moderado o severo a partir del conjunto NOAA GEFS de 31 miembros (temperatura y humedad a 850-300 hPa
más los campos de potencial de engelamiento de NCEP, interpolados al nivel de vuelo), con una escalera de modelos
desde índices físicos hasta una regresión logística ridge, gradient boosting y una red pequeña.

**La verificación es solo de EE. UU.** El único archivo público y plurianual de reportes de piloto (PIREP) cubre los
EE. UU. contiguos, así que la habilidad se mide allí (PIREP del Iowa Environmental Mesonet, plazos de 24-48 h, 53 pasadas de test, 3 979 reportes: 819 moderados o severos, 3 160 negativos explícitos). El producto de ruta se dibuja para España, pero **no se afirma ninguna habilidad sobre España**.

> **Resultado principal (test de PIREP de EE. UU., 2025-2026):** AUC de la logística del conjunto L1 **0.807 [0.782, 0.834]**; frente a la climatología PIREP walk-forward +0.087 [+0.064, +0.111].

**Salvedades, por orden de importancia:**

- *Éxito parcial según la regla declarada de antemano.* El conjunto añade +0.011 de AUC sobre el mismo modelo alimentado solo con el miembro de control (intervalo [+0.004, +0.017]), por debajo del margen de 0.02 fijado en el plan.
- *El test se abrió dos veces* (una fuga en la frontera entrenamiento/validación hallada en la revisión; [`docs/icing.md`](icing.md) sección 11). Los números principales son idénticos bit a bit en ambas pasadas.
- *El Oeste no supera a la climatología:* L1 - C -0.023 [-0.082, +0.041].

![Resultado principal de la fase 4: ROC en el test de EE. UU. y el producto de ruta en España](img/phase4_headline.png)

Detalles, limitaciones y reproducción: [`docs/icing.md`](icing.md).

**Añadido europeo (v0.4.1): los modelos congelados frente a perfiles IAGOS.** *La verdad es un proxy de saturación sobreenfriada (humedad IAGOS cerca de la saturación entre -20 y 0 °C), no engelamiento observado, y es circular con pronósticos construidos con la misma temperatura y humedad.* L1 y L2 de `v0.4.0`, sin cambios, en 4 909 capas de 850-400 hPa sobre una caja Francia/Alemania e Iberia, 2023-2024 (257 saturadas, 1 044 perfiles); domina Frankfurt, con 2 775 capas y 158 saturadas.

> **Resultado (regla declarada de antemano):** AUC de L2 **0.881 [0.850, 0.912]**. Frente a la climatología IAGOS (0.772 [0.730, 0.809]) +0.109 [+0.055, +0.167]: **ventaja demostrada frente a C_EU**. Frente al índice GEFS en bruto P (0.910 [0.884, 0.934]) -0.030 [-0.047, -0.009]: **peor que P**. Frente a la humedad GEFS en bruto H (0.916 [0.887, 0.940]) -0.035 [-0.062, -0.008]: **peor que H**.

- *Los modelos calibrados con PIREP no mejoran los campos GEFS de los que salen* en este proxy europeo. El signo se mantiene en los sucesos de control SAT_dura y SAT_todo; en las sensibilidades, «peor que P» en 10 de 12 y «peor que H» en 8 de 12, con 1 «ventaja demostrada» frente a H (ventana -20..-5 °C).
- *Primera puntuación formal contra etiquetas reales, no una apertura estrictamente ciega:* el registro de exposición (E1-E7) está en [`docs/phase4_iagos_protocol.md`](phase4_iagos_protocol.md).
- *El reajuste con IAGOS* (R2, retrospectivo) no alcanza la muestra mínima en su test: descriptivo, sin veredicto.

![Añadido europeo de la fase 4: ROC de los seis sistemas en las capas IAGOS](img/phase4_iagos_headline.png)

Detalles y limitaciones: [`docs/icing_europe.md`](icing_europe.md).
<!-- END phase4 -->

## Fase 5: turbulencia en aire claro

<!-- BEGIN phase5 -->
La turbulencia en aire claro (CAT) se pronostica hoy con cartas deterministas (SIGWX, SIGMET, WAFS). La fase 5 pide, para un nivel de vuelo (de FL240 a unos FL445) a uno o dos días vista, una *probabilidad*
de turbulencia moderada o peor a partir del conjunto NOAA GEFS de 31 miembros (viento, temperatura y geopotencial a 400-100 hPa y sus derivadas horizontales, convertidos en cizalladura, índices tipo Ellrod y número de Richardson, y una combinación tipo GTG), con la misma escalera de modelos que la fase 4: desde índices sueltos hasta una regresión logística ridge, gradient boosting y una red pequeña.

**La verificación es solo de EE. UU.** Los PIREP del Iowa Environmental Mesonet son el único archivo público y plurianual de reportes de turbulencia, y cubren los EE. UU. contiguos; ahí se mide la habilidad (plazos de 24-48 h, 53 pasadas de test, 14 148 reportes: 8 572 de turbulencia moderada o peor, 5 576 negativos explícitos). El producto de ruta se dibuja para España, pero **no se afirma ninguna habilidad sobre España**.

> **Resultado principal (test de PIREP de EE. UU., 2025-2026):** AUC de la logística del conjunto L1 **0.766 [0.747, 0.782]**; frente a la climatología PIREP walk-forward +0.129 [+0.112, +0.145]; frente al mismo modelo alimentado solo con el miembro de control +0.033 [+0.023, +0.042]. Veredicto de la regla declarada de antemano: **éxito** (margen sobre la mejor referencia 0.033, por encima de los 0.02 fijados en el plan).

**Salvedades, por orden de importancia:**

- *El test se abrió dos veces* (la revisión halló problemas de protocolo, no numéricos; [`docs/turbulence.md`](turbulence.md) sección 12). La segunda pasada es una pasada corregida, no un conjunto de reserva nuevo: mismas personas y mismo periodo de test, con las correcciones de protocolo en el código. Los resultados principales coinciden hasta el tercer decimal (AUC de L1 0.766 [0.747, 0.783] en la primera pasada, 0.766 [0.747, 0.782] en la segunda; L1 - C +0.129 [+0.113, +0.145] y +0.129 [+0.112, +0.145]).
- *Contaminación del suceso y de la verdad.* El suceso verificado mezcla turbulencia convectiva y de onda de montaña con CAT, y los reportes casi nunca dicen cuál es: restringido a los reportes tipados CAT el AUC de L1 es 0.801 [0.769, 0.831], y fuera de junio-agosto y sin palabra convectiva 0.761 [0.743, 0.780]. Además, en la primera pasada se leyeron etiquetas del periodo de test antes de congelar las decisiones (caché de etiquetas y 100 reportes de la muestra de comprobación del parser, leídos a mano); no se ajustó ni puntuó nada con ellas, pero se leyeron.
- *La verdad es sesgada y no hay tasa base.* Los PIREP son subjetivos y siguen al tráfico, y los positivos superan a los negativos por quién reporta, no por la atmósfera: solo se afirma habilidad de ordenación (AUC); las probabilidades están calibradas a la muestra PIREP, no a la atmósfera.

![Resultado principal de la fase 5: ROC en el test de EE. UU. y la sección de ruta en España](img/phase5_headline.png)

Detalles, limitaciones y reproducción: [`docs/turbulence.md`](turbulence.md).
<!-- END phase5 -->

## Fase 6: estelas de condensación persistentes

<!-- BEGIN phase6 -->
Una estela persistente solo se mantiene donde el aire está sobresaturado respecto al hielo (ISSR: humedad relativa sobre hielo de 100 % o más), y los modelos dicen poco de eso. El paso 1 de la fase 6 pide, para los niveles de 300, 250 y 200 hPa a uno o dos días vista (plazos de 24 y 36 h), una *probabilidad* de ISSR a partir del conjunto NOAA GEFS de 31 miembros, con una escalera de modelos desde el conjunto en bruto hasta una regresión logística calibrada sobre el conjunto.

**La verificación es de una sola estación.** La verdad son los radiosondeos IGRA2 de Madrid 08221 (años de test 2023-2026, 2 753 casos con sondeo, 515 sucesos ISSR, tasa base 0.187, 205 bloques de siete días para el bootstrap). Los mapas y las secciones de ruta sobre España son el mismo modelo aplicado en otros sitios, **sin habilidad verificada allí**, y **no se verifica ninguna estela**.

> **Resultado principal (sondeos de Madrid, test 2023-2026):** Brier skill score de la logística del conjunto L1 frente a la climatología **+0.307 [+0.265, +0.347]**; frente a la persistencia +0.309 [+0.267, +0.349]; AUC 0.879. Veredicto de la regla declarada de antemano: **éxito**.

**Salvedades, por orden de importancia:**

- *El test se abrió dos veces* (la revisión halló defectos de protocolo, no de resultados: cortes en el momento de emisión, estado de la persistencia y procedencia; [`docs/contrails.md`](contrails.md) sección 11), con las mismas decisiones congeladas. El resultado principal de la primera pasada es el mismo hasta el tercer decimal (+0.307 [+0.265, +0.347]). Además, la referencia de persistencia P se volvió a puntuar una vez tras una segunda revisión, sin reajustar ningún modelo: la segunda pasada ya no es una primera apertura.
- *El GEFS en bruto no sirve para esto:* el conjunto crudo es peor que la climatología (BSS -0.164 [-0.209, -0.115]), porque casi nunca sobresatura; toda la habilidad viene de calibrarlo. Y la climatología y la persistencia no se distinguen entre sí (P frente a C -0.004 [-0.017, +0.009]).
- *La verdad es débil:* la humedad del sondeo se reconstruye a partir de la depresión del punto de rocío, con un código grueso y un sensor mal documentado, y se compara un punto de globo con una celda de 0.5 grados. Es habilidad frente a un radiosondeo, no frente a estelas observadas.
- *El nivel entregado (L1) se eligió en 2022;* en el test L4 es algo mejor (+0.315).

![Resultado principal de la fase 6: fiabilidad de P(ISSR) antes y después de la corrección, y un mapa de pronóstico a FL340](img/phase6_headline.png)

**Paso 2: la humedad in situ de IAGOS como segunda verdad.** El mismo modelo del paso 1, congelado, se puntúa contra la humedad medida por aviones comerciales (IAGOS) en tramos de crucero de unos 55 km sobre Iberia y el corredor de Canarias, 2022-2024: 1 063 tramos, 203 sucesos ISSR en 33 días con suceso, 64 bloques de siete días.

> **Resultado principal (tramos IAGOS, paso 2):** Brier skill score del L1 congelado frente a la climatología **+0.475 [+0.376, +0.552]**; el GEFS en bruto da -0.182 [-0.307, -0.012]; diferencia pareada de Brier L1 - análisis ERA5 (una referencia que conoce el estado en el momento válido, no un pronóstico) **-0.068 [-0.113, -0.030]**.

**Salvedades del paso 2, por orden de importancia:**

- *El test de 2024 se abrió tres veces* (la primera pasada no es válida: un error de fuga dejó que el modelo leyera la observación; [`docs/contrails_iagos.md`](contrails_iagos.md) sección 6), y el test de 2024 de la escalera incluye 801 tramos cuya humedad ya habían leído las dos primeras aperturas.
- *Entrenar con IAGOS no superó con claridad al modelo congelado.* En el test de 2024 L2_JOINT tiene un Brier puntual algo mejor que el L1 congelado (0.0941 frente a 0.0952), pero la diferencia es incierta (-0.0012 [-0.0043, +0.0019]); el nivel elegido en validación, L1_JOINT, es peor que el L1 congelado (+0.0060 [+0.0012, +0.0111]).
- *Etiquetas leídas sin puntuarse.* El código de la tercera apertura leyó 3 279 tramos de Francia de 2024 (zona solo de entrenamiento en el año de test) y 743 tramos sin resúmenes GEFS; ninguno entró en un ajuste, una selección ni una puntuación. El código se endureció después de la apertura y no se volvió a ejecutar sobre etiquetas IAGOS.
- *IAGOS mide humedad, no estelas,* y la muestra está concentrada: 801 de los 1 063 tramos son de 2024, solo hay 33 días con suceso y casi todos los tramos verifican a las 12 UTC.

![Paso 2 de la fase 6: fiabilidad en los tramos IAGOS y habilidad por subconjuntos](img/phase6_iagos_headline.png)

**Paso 3: exposición modelada del tráfico (OpenSky).** *Modelled exposure, not observed contrails* (exposición modelada, no estelas observadas). El L1 congelado del paso 1 se aplica sobre la caja ibérica (35-44.5 N, 10 O-4.5 E; 300, 250 y 200 hPa) en 36 horas válidas a las 12 UTC elegidas con una regla que solo mira los pronósticos, y se cruza con el tráfico de crucero de OpenSky (7.97 millones de km volados). Es descriptivo: sin puntuación, sin veredicto, sin verificación.

> **Resultado (36 horas, porcentajes ponderados por kilómetros volados; exposición modelada, no estelas observadas):** 15.7 % [8.8, 24.0] de los kilómetros se volaron donde la P(ISSR) pronosticada era 0.5 o más, y 43 % [30, 64] de esos kilómetros habrían estado en una clase inferior a un nivel del modelo de distancia (50 hPa, unos 1.8 km). Los porcentajes se ponderan por kilómetros volados, no por vuelos ni por horas; los intervalos son un bootstrap sobre las horas.

**Limitaciones del paso 3, tal cual:**

- 36 horas a las 12 UTC no son una climatología: los porcentajes no son los de todo el tráfico de 2023-2026.
- El nivel adyacente está a 50 hPa (unos 1.8 km), más que un cambio de nivel habitual. No hay condición de Schmidt-Appleman (así que no hay formación) ni recomendación de evitar nada: se ignoran el control de tráfico, el combustible, los sectores y el tiempo.
- La cobertura ADS-B depende de los receptores: faltan las aeronaves sin ADS-B Out y hay huecos en los bordes y sobre el mar.

![Paso 3 de la fase 6: kilómetros por nivel y clase de P(ISSR), y kilómetros evitables (exposición modelada, no estelas observadas)](img/phase6_opensky_exposure.png)

Detalles, limitaciones y reproducción: [`docs/contrails.md`](contrails.md) (paso 1), [`docs/contrails_iagos.md`](contrails_iagos.md) (paso 2) y [`docs/contrails_opensky.md`](contrails_opensky.md) (paso 3).
<!-- END phase6 -->

## Fase 7: los nuevos aeropuertos españoles (test cerrado 2025+)

<!-- BEGIN airports -->
Los aeropuertos españoles añadidos después de la fase 1 (diez en viento, nueve en niebla) se puntuaron en un test cerrado de 2025 a 2026, abierto una sola vez. Cuatro titulares declarados de antemano, con corrección de Holm. Casos del test sellado: viento 475 684, niebla 12 554.

| Peligro | Titular | Estimación | Intervalo al 95 % (nominal, sin corregir) | p de Holm | Lectura | Aeropuertos reportables |
|---|---|---|---|---|---|---|
| Viento | Transferencia: BSS medio de A0 frente a la climatología C | -0.41 | [-1.11, -0.12] | 0.0030 | «peor» | 8 de 10 |
| Viento | Mejora: BSS(B) - BSS(A0) medio | +0.63 | [+0.35, +1.30] | 0.0004 | «demostrado» | 8 de 10 |
| Niebla | Transferencia: BSS medio de A0 frente a la climatología C | -0.001 | [-0.066, +0.053] | 0.9310 | «no demostrado» | 2 de 9 |
| Niebla | Mejora: BSS(B) - BSS(A0) medio | +0.114 | [+0.063, +0.182] | 0.0004 | «demostrado» | 2 de 9 |

Las lecturas son las etiquetas declaradas de antemano: «demostrado» (p corregido por Holm de 0.05 o menos, estimación del lado bueno), «peor» (lo mismo, del lado malo), «no demostrado» (lo demás) y «n/r» (celda por debajo de la muestra mínima, p = 1). BSS es el Brier skill score frente a la climatología; A0 es el procedimiento de la fase 1 y B el nuevo modelo global. El intervalo es un bootstrap por bloques de 7 días y no decide la lectura.

**Limitaciones, primero:**

- *En niebla solo hay 2 de 9 aeropuertos reportables* (LEPA, GCXO): el resto no llega a la muestra mínima de noches con y sin niebla.
- *En viento A0 no transfiere a las Canarias con alisio.* La media de BSS de A0 frente a C la arrastran GCLP -1.70, GCXO -2.69; sin ellos, la media descriptiva de los otros 6 es +0.18.
- *La regla congelada sirve A0 en GCLP y GCXO (viento), donde A0 es demostrablemente peor que la climatología.* Es una consecuencia de la regla, que no se cambia tras abrir el test. Lo que enseña el panel es una decisión aparte (2-12-2026, ya conocido el test; sustituida el 10-12-2026): el panel abre en el modelo que sirve la regla sellada (viento: GCLP, GCTS, GCXO, LEAL, LEBL, LEIB, LEVC: A0, LEBB, LEPA, LEZL: B; niebla: GCLP, GCTS, LEAL, LEBB, LEBL, LEIB, LEPA, LEVC: A0, GCXO: B, salvo LEMG y LEMD, que siguen en B), con el otro modelo (V5 en viento, N7 en niebla) a un clic y rotulado como alternativa post hoc que la regla no sirve. B conserva el sello que ganó en su propio test («mejora no demostrada en este aeropuerto» donde B - C no está demostrado); la comparación con el modelo anterior A0 y con la climatología C está también en la pantalla «¿Acierta?». Su primera versión (E-3, post-hoc: climatología por defecto en esos dos aeropuertos, rotulada «el modelo anterior no tiene habilidad aquí», con un interruptor al modelo nuevo, rotulado «mejora no demostrada en este aeropuerto») quedó superada el mismo día. La ventana prospectiva de 2027 decide si B pasa a ser el modelo servido.
- Se sirve B en LEPA, LEZL, LEBB (viento) y en GCXO (niebla); A0 en el resto.

Tabla completa por aeropuerto, resto de limitaciones (lista que no es el top 12, AIP de 2026 aplicado hacia atrás, latencia de METAR asumida, dependencia de la ráfaga IFS, intento de apertura anulado antes del sellado) y desviaciones: [`docs/airports_results.md`](airports_results.md); diseño: [`docs/airports_protocol.md`](airports_protocol.md).
<!-- END airports -->

## Fase 7: el panel de 72 horas

<!-- BEGIN panel -->
Una página estática e interactiva que se regenera cada día tras la captura prospectiva y se abre desde disco, sin servidor: los pronósticos de 12 aeropuertos españoles y los peligros en altura sobre España para las próximas 72 horas. Cuatro pantallas principales: **Resumen** (mapa con las capas en crucero y la curva de 72 horas de cada aeropuerto con aviso), **Aeropuerto** (la respuesta en una frase, las pistas del AIP sobre la ortofoto PNOA con el viento, hora a hora), **Vuelo** (engelamiento, turbulencia y estelas a lo largo de un vuelo visto de lado, o en un mapa por nivel de vuelo) y **¿Acierta?** (fiabilidad, dos días reales, habilidad, calibración y todo el protocolo). El panel local añade el pronóstico de 0 a 6 h, **Histórico** (pronóstico frente al METAR) y **Marcador** (provisional). Inglés por defecto, español con un interruptor.

![Pantalla Resumen del panel](img/phase7_panel_summary.png)

![Pantalla Aeropuerto, viento en Madrid, sobre la ortofoto PNOA](img/phase7_panel_airport.png)

![Pantalla Vuelo, de Madrid a Gran Canaria visto de lado, con su terreno, y comparado a cinco alturas](img/phase7_panel_flight.png)

![Pantalla ¿Acierta?: fiabilidad y dos días reales](img/phase7_panel_works.png)

**Qué muestra.** Viento, en los diez aeropuertos añadidos tras la fase 1: la página abre en el modelo que sirve la regla sellada (decisión del 10-12-2026, `frozen_rule_default` de `awr/panel/data/posthoc.json`): A0 en GCLP, GCTS, GCXO, LEAL, LEBL, LEIB, LEVC; B (V5, el nuevo modelo global de viento) en LEBB, LEPA, LEZL. El otro modelo está a un clic en la pantalla de aeropuerto (`m=alt` en la dirección de la página), rotulado: V5 es una alternativa post hoc, no el modelo que sirve la regla, y dice «post hoc: mejor en el test cerrado, no verificado a ciegas» solo donde el test cerrado muestra B mejor que A0, derivado de los resultados del test; donde la regla sirve B la alternativa es el modelo anterior A0. El viento de LEMD y LEMG es el modelo de la fase 2 ya servido, sin selector. Niebla (decisión del 10-12-2026, mismo criterio que en viento): la página también abre en el modelo que sirve la regla sellada: A0 en GCLP, GCTS, LEAL, LEBB, LEBL, LEIB, LEPA, LEVC; B (N7, el nuevo modelo de niebla) en GCXO; el otro modelo está a un clic, rotulado como alternativa post hoc, no verificada a ciegas (el rótulo más fuerte «mejor en el test cerrado» solo donde el contraste B menos A0 está demostrado, como en viento). Dos celdas no siguen la regla y se dejan como estaban: LEMG abre en B por E-6 (regla fijada antes de calcularse, cumplida solo allí) y LEMD en B (su evidencia de A0 es el evento LVP de la fase 3, mientras que el panel muestra V800 en la noche N1, así que el modelo servido y el evento mostrado no coinciden); no tienen test cerrado del B congelado. GCLP (niebla) muestra el A0 servido con su sello «n/r», impreso junto al valor: el test 2025-26 tuvo 0 eventos de niebla allí en 698 noches, así que no se puede juzgar la habilidad («no evaluable», no habilidad); hasta el 10-12-2026 el panel mostraba allí la climatología, elección hecha tras ver el test, y la tabla siguiente sigue contando esa celda como climatología para que no se mueva ninguna cifra. Cada celda conserva su propio sello, y el sello del modelo mostrado, p. ej. «peor que la climatología en el test», se imprime junto al valor; sellos del modelo final de cada celda (B en viento), de `results/phase7/panel/switch.json`:

| Sello | Celdas |
|---|---|
| demostrado | 6 |
| procedimiento verificado | 2 |
| no demostrado | 4 |
| sin evidencia propia | 2 |
| n/r | 8 |
| climatología | 1 |

Los colores del semáforo son umbrales de presentación sin autoridad operativa: verde por debajo del 10 %, ámbar del 10 al 40 %, rojo desde el 40 %.

**Rendimiento del modelo.** Descriptivo y retrospectivo, calculado después de abrir el test 2025+ (no es un contraste del plan; la verificación confirmatoria es la ventana de 2027): habilidad frente a la climatología, por ventana de plazo (9-24, 27-48 y 51-72 h), curvas de calibración y, en viento, la comparación con el conjunto IFS ENS + GEFS en bruto como «X % menos error». Las comparaciones son solo de referencia y nunca cambian la probabilidad mostrada. En viento el modelo final tiene menos error que el conjunto en bruto en 11 de 12 aeropuertos (intervalo del 95 % por encima de cero en 8), del -0.8 % al 89.3 %; son cifras descriptivas retrospectivas, no un resultado confirmatorio, y la más alta es de un solo aeropuerto (GCXO), donde refleja sobre todo un conjunto sin corregir muy malo en ese aeropuerto. Una celda con menos de 5 eventos en el test dice «no evaluable»: 4 de las 23 celdas de viento y niebla. La niebla no se compara con el conjunto en bruto, que no da probabilidad de visibilidad. Fuentes: `results/phase7/panel/perf_final.json`, `vs_raw.json`, `results/phase7/descriptive_final/` y `results/phase7/descriptive_raw_ens/`.

**Límites.** La altura solo cubre de 24 a 48 h (L48) por el tiempo de descarga; el viento en altura solo existe desde FL240; el corte vertical es un perfil típico sobre un círculo máximo, no un plan de vuelo (su terreno es la celda más alta de ETOPO 2022 de cada recuadro de 0.05 grados); el engelamiento y la turbulencia están verificados solo en EE. UU. y las estelas son una exposición modelada; el viento en nudos es de miembros sin corregir; el marcador es provisional, no confirmatorio. No es un servicio de meteorología aeronáutica.

De dónde sale cada número, cómo se ejecuta (`scripts/phase7_panel.py daily/build/check/zip`; `report` escribe `<root>/build_report.json`; `scripts/phase7_panel_terrain.py` descarga el terreno) y las licencias (PNOA del IGN, CC BY 4.0; ETOPO 2022 de NOAA NCEI, dominio público; OpenFreeMap, OpenMapTiles y OpenStreetMap; Natural Earth; MapLibre; GSAP; Geist): [`docs/panel.md`](panel.md) (en inglés).
<!-- END panel -->

## Fase 7: pasadas selladas y recibos

Cada pasada diaria de la ventana prospectiva se sella antes de que pueda existir la observación con la que se
puntuará. El manifiesto de la pasada (entradas, modelos y pronósticos, con su SHA-256) se sube a un repositorio de
recibos aparte, un commit por pasada. El recibo es el registro del propio servidor de esa subida, con su sello de
tiempo, no la fecha del commit (la fija el autor); se guarda en el repositorio con la subida siguiente. Al abrir la
ventana se vuelve a pedir cada recibo y se compara con el manifiesto. Como salvaguarda, si una semana después de la
primera subida un recibo ya no se pudiera recuperar, cada manifiesto lleva además un sello de tiempo RFC 3161 de su
SHA-256, y las pasadas anteriores sin recibo recuperable se marcan como reconstruidas. El código es `awr/receipts.py`.

Los tests históricos son una verificación retrospectiva con los modelos fijados antes de cada apertura de sus datos de
test (tabla de «Cómo se verifica» más arriba); las pasadas selladas son la única evidencia a ciegas por
construcción.

## Fase 7: captura del TAF oficial (enmienda E-7)

<!-- BEGIN taf -->
Desde el 2-12-2026 se captura cada hora el TAF oficial de los 12 aeropuertos desde la API pública del Aviation Weather Center de NOAA (`awr/taf_capture.py`, `scripts/taf_capture.py`, plantilla de launchd `scripts/launchd/com.francisco.awr-taf.plist`), tal como llega, para poder comparar después el modelo con lo que emitieron los predictores. El protocolo de comparación se fijó el 2-12-2026, antes de cualquier comparación: [`docs/taf_comparison_protocol.md`](taf_comparison_protocol.md) (en inglés), SHA-256 `24fe1fd3173eee62be4201858b5218cdd12a415cd4eb02ac2efd875c9dcd1a51`, con sello de tiempo RFC 3161 (freetsa.org) el mismo día. La captura sigue hasta el 2028-03-31; la comparación se abre en 2027 (la niebla, no antes del 2028-04-03). Todavía no se ha comparado nada.
<!-- END taf -->

## Alcance original (fase 0)

El plan tal como se escribió al empezar, antes de la auditoría de datos; el README describe lo que se construyó.

| # | Peligro | Dónde | Verdad de verificación |
|---|---|---|---|
| 1 | Viento cruzado y criterio de viento de configuración de pista | LEMD, LEMG | METAR |
| 2 | Baja visibilidad y niebla (LVP, CAT II/III) | LEMD, LEMG | visibilidad METAR y RVR |
| 3 | Turbulencia en aire claro | en ruta, por nivel de vuelo | PIREP (el archivo público cubre solo EE. UU.) |
| 4 | Engelamiento en vuelo | en ruta, por nivel de vuelo | PIREP (EE. UU.) |
| 5 | Estelas de condensación persistentes | en ruta, por nivel de vuelo | radiosondeos / conjuntos de datos satelitales de estelas |

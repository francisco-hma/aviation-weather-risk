# Aviation Weather Risk

[English](README.md) | Español

<!-- BEGIN badges -->
![Python 3.12](https://img.shields.io/badge/python-3.12-3776ab) ![Licencia MIT](https://img.shields.io/badge/licencia-MIT-green) [![CI](https://github.com/francisco-hma/aviation-weather-risk/actions/workflows/ci.yml/badge.svg)](https://github.com/francisco-hma/aviation-weather-risk/actions/workflows/ci.yml) ![Aeropuertos 12](https://img.shields.io/badge/aeropuertos-12-informational) ![Peligros 5](https://img.shields.io/badge/peligros-5-informational) ![Idiomas EN/ES](https://img.shields.io/badge/idiomas-EN%20%7C%20ES-informational)
<!-- END badges -->

**Aviation Weather Risk (AWR)** convierte pronósticos meteorológicos de conjunto europeos y estadounidenses en estimaciones calibradas de riesgo para la aviación en 12 aeropuertos españoles y en el espacio aéreo español, y las comprueba con honestidad frente a referencias sencillas.

<!-- BEGIN glance -->
**De un vistazo:** 12 aeropuertos · 5 peligros · conjuntos ECMWF + NOAA · tests cerrados con protocolos sellados · nowcasting en vivo de 0-6 h cada 30 min
<!-- END glance -->

<!-- BEGIN demo -->
## Demo interactiva (captura estática): <https://francisco-hma.github.io/aviation-weather-risk/>
<!-- END demo -->

![Recorrido por el panel de 72 horas: mapa resumen, la línea de tiempo de 72 horas, la ficha de un aeropuerto, la ruta LEMD a GCLP con su perfil vertical y el rendimiento del modelo](docs/img/panel_tour.es.gif)

> **Proyecto de investigación y divulgación.** No es un servicio de meteorología aeronáutica (ICAO Anexo 3 /
> Reglamento (UE) 2017/373); no sirve para planificar vuelos ni para uso operativo. Datos de pistas del AIP
> España, AIRAC AMDT 11/26: no para navegación.

## Por qué importa

El tiempo limita lo que los aviones pueden hacer en un aeropuerto y en una ruta, y los pronósticos de conjunto en bruto no vienen en los umbrales que allí importan.
AWR los convierte en estimaciones de riesgo ligadas a límites operativos reales y comprueba, con protocolos sellados, si superan a referencias sencillas.

## Los cinco peligros

- 🌬️ **Viento en pista:** viento por encima del criterio E3 de configuración de pista preferente en Madrid y Málaga; en los demás aeropuertos, la regla AIP propia del aeropuerto donde la hay (Barcelona, Palma, Ibiza) y un indicador común de viento cruzado o de cola en el resto ([definiciones](docs/crosswind.md)).
- 🌫️ **Niebla:** baja visibilidad que activa los procedimientos de baja visibilidad (LVP).
- 🧊 **Engelamiento:** agua sobreenfriada que forma hielo en el avión en vuelo (experimental sobre España).
- 🌀 **Turbulencia:** turbulencia en aire claro a niveles de crucero (experimental sobre España).
- ✈️ **Estelas persistentes:** aire donde las estelas durarían (sobresaturado de hielo): condiciones, no estelas observadas.

## Resultados en palabras llanas

<!-- BEGIN plain-results -->
- 🌬️ **Viento en pista.** Madrid-Barajas: un Brier score un 30 % menor que el conjunto ECMWF + NOAA en bruto, y Málaga un 16 % menor (retrospectivo: test walk-forward 2022-2026, sin reserva sellada). Los otros 10 aeropuertos: de media mejora al modelo anterior (promedio sobre los 8 que se pudieron evaluar), y la mayor parte de la ganancia viene de Gran Canaria y Tenerife Norte (test cerrado 2025-26).
- 🌫️ **Niebla.** Madrid: Brier skill score +0,20 frente a la climatología (retrospectivo: noches de oct-mar 2022-2026). Los otros 9 aeropuertos: ganancia demostrada sobre el modelo anterior, pero pequeña, y solo 2 de 9 son informables (test cerrado 2025-26).
- 🧊 **Engelamiento y turbulencia.** AUC 0,82 en engelamiento y 0,77 en turbulencia, frente a 0,72 y 0,64 de la climatología (retrospectivo, solo con reportes de piloto de EE. UU.; experimentales sobre España).
- ✈️ **Condiciones favorables a estelas persistentes.** Brier skill score +0,31 con radiosondeos de Madrid y +0,48 con la humedad de aviones IAGOS, frente a la climatología (retrospectivo). Son condiciones, no estelas observadas.
- ⏱️ **Nowcasting de 0-6 h.** Supera a la persistencia condicionada en viento (BSS 0,29) y, de forma modesta, en niebla (BSS 0,06), en un test cerrado 2025-26 fuera de muestra y preregistrado; la confirmación ciega (prospectiva) es una ventana aparte que aún no ha dado resultados. No se demostró una mejora predictiva adicional con los productos satelitales utilizados.
<!-- END plain-results -->

![Resultados principales: Brier score del viento en pista frente al conjunto en bruto, AUC de engelamiento y turbulencia frente a reportes de piloto de EE. UU. y habilidad para las condiciones favorables a estelas persistentes; resultados retrospectivos](docs/img/key_results.es.png)

## Cómo funciona

```mermaid
flowchart LR
  A["ECMWF IFS ENS + NOAA GEFS<br/>82 miembros, pasada de 00 UTC"] --> B["Física para cada miembro<br/>por pista y por nivel de vuelo"]
  B --> C["Post-proceso estadístico<br/>bruto → logística / EMOS → red,<br/>elegido en validación"]
  C --> D["Probabilidad calibrada<br/>(puntuación experimental en hielo y turbulencia)"]
  D --> E["Panel de 72 h"]
  O["Observaciones<br/>METAR, reportes de pilotos de EE. UU.,<br/>radiosondeos, aviones IAGOS"] -.-> V["Verificación<br/>walk-forward, tests congelados,<br/>ventana prospectiva sellada"]
  D -.-> V
  M["METAR en tiempo real + nubes MSG (nivel 2)"] --> N["Nowcast 0-6 h"]
  N --> E
  N -.-> V
```

![La pestaña «Cómo funciona» de la demo: el sistema entero en una imagen](docs/img/how_it_works.es.png)

*Pestaña «Cómo funciona» de la [demo](https://francisco-hma.github.io/aviation-weather-risk/#s=how&l=es): una fila por peligro, de los datos al veredicto. Dibuja el flujo de datos y la arquitectura de cada modelo, no por qué da cada probabilidad.*

## Limitaciones clave

- **Engelamiento y turbulencia solo se verifican con reportes de piloto de EE. UU.**: son experimentales sobre España.
- **Los tests históricos son retrospectivos o cerrados** (los cerrados, con etiquetas ya vistas en agregado); solo la ventana prospectiva es ciega.
- **La niebla es rara y su ganancia es pequeña**, concentrada en pocos aeropuertos.

## Hoja de ruta

<!-- BEGIN roadmap -->
- **En marcha:** la ventana prospectiva (viento hasta el 2027-10-20, niebla hasta el 2028-03-31), que decide si el modelo final pasa a ser el servido en todos los aeropuertos, y la captura del TAF oficial, para compararlo con el modelo a partir de 2027.
- **En marcha: fase 8**, nowcasting de 0 a 6 horas de viento y niebla en 12 aeropuertos con METAR y nubes de satélite MSG. Test cerrado hecho y abierto una vez: 6 de 6 comparaciones principales salen demostradas; BSS frente a la persistencia 0.290 en viento y 0.061 en niebla (pequeña). Etiquetas no ciegas; la confirmación ciega es la ventana prospectiva de la fase 8, que aún no ha dado resultados. No se demostró una mejora predictiva adicional con los productos satelitales utilizados. Método y límites: [`docs/nowcast.md`](docs/nowcast.md).
- **Después de la v1.0 (fase 8 y publicación): v2.0, probabilidad de regiones de estelas persistentes (ISSR) verificada.** Sin empezar. Alcance: [`docs/v2-contrails-scope.md`](docs/v2-contrails-scope.md).
  - Calibración de la probabilidad de ISSR del IFS ENS, cruda frente a corregida de humedad, con IAGOS 2023-24 como verdad.
  - Detecciones de satélite publicadas solo para comprobar la discriminación (AUC), con filtro de visibilidad (tráfico OpenSky y máscara de nubes MSG) y el rango de la tasa de detección declarado antes.
  - Globos sonda Vaisala RS41 en la ventana prospectiva sellada, como métrica secundaria y con su sesgo seco declarado.
  - Persistencia (análisis del IFS 24 h antes) como referencia.
  - Fuera de v2.0: atribución vuelo-estela, detector propio, CoCiP salvo como contexto, producto operativo.
<!-- END roadmap -->

## Sobre el autor

Proyecto independiente de un estudiante de Ingeniería Aeroespacial de la Universidad Politécnica de Madrid (UPM). La
UPM no lo dirige, no lo financia ni lo respalda.

Intereses de investigación: ingeniería computacional, aviación, modelización atmosférica, aprendizaje automático y
predicción probabilística.

El diseño, las decisiones y el criterio científico son del autor. Cómo se hizo: el autor escribió los
protocolos y tomó las decisiones, y las fases se ejecutaron en paralelo; la implementación se hizo con ayuda de
herramientas de IA (Claude), más revisión de código asistida por IA con OpenAI Codex; el cálculo pesado se hizo en cuadernos de
Kaggle, junto a un portátil.

<!-- BEGIN contact -->
**Contacto:** [GitHub](https://github.com/francisco-hma) · [LinkedIn](https://www.linkedin.com/in/francisco-heras-martinez-amo)
<!-- END contact -->

<details>
<summary>Tabla completa de resultados con intervalos</summary>

## Resultados principales

<!-- BEGIN key-results -->
| Peligro | Frente a | Resultado (IC 95 %) | Veredicto o estado | Verdad y alcance |
|---|---|---|---|---|
| Viento en pista, Madrid · Málaga | climatología (BSS) | +0,467 [+0,427, +0,503] · +0,593 [+0,558, +0,627] | test walk-forward retrospectivo 2022-2026, sin reserva sellada | METAR |
| Viento en pista, Madrid · Málaga | conjunto ECMWF + NOAA en bruto (% menos de Brier score) | 30,0 % [27,4, 32,4] · 16,4 % [13,8, 19,1] | test walk-forward retrospectivo 2022-2026, sin reserva sellada | METAR |
| Viento en pista, los 12 aeropuertos | conjunto ECMWF + NOAA en bruto (% menos de Brier score) | menor Brier score en 11 de 12 | descriptivo, retrospectivo | METAR |
| Viento en pista, otros 10 aeropuertos | modelo anterior A0 (ganancia media de BSS) | +0,63 [+0,35, +1,30]; sin GCLP y GCXO, unos +0,07¹ | demostrada (Holm), 8 de 10 reportables | METAR, test cerrado 2025-26 |
| Niebla (procedimientos de baja visibilidad), Madrid | climatología (BSS) | declarado L1 +0,169 [+0,081, +0,240] · entregado +0,200 [+0,081, +0,299] | éxito | METAR, noches de oct-mar 2022-2026, retrospectivo; sin habilidad en Málaga |
| Niebla, otros 9 aeropuertos | modelo anterior A0 (ganancia media de BSS) | +0,114 [+0,063, +0,182] | demostrada (Holm), 2 de 9 reportables | METAR, test cerrado 2025-26 |
| Engelamiento en vuelo | climatología (AUC 0,720) | principal L1 0,807 [0,782, 0,834] · entregado L2 0,821 [0,794, 0,847] | éxito parcial | solo reportes de piloto de EE. UU., retrospectivo (experimental sobre España) |
| Turbulencia en aire claro | climatología (AUC 0,637) | 0,766 [0,747, 0,782] | éxito | solo reportes de piloto de EE. UU., retrospectivo (experimental sobre España) |
| Condiciones para estelas persistentes, sondeos de Madrid | climatología (BSS) | +0,307 [+0,265, +0,347] | éxito | humedad, no estelas observadas; retrospectivo |
| Condiciones para estelas persistentes, aviones IAGOS | climatología (BSS) | +0,475 [+0,376, +0,552] | éxito | humedad, no estelas observadas; retrospectivo |
| Viento en pista, nowcasting 0-6 h, 12 aeropuertos | persistencia condicionada (BSS; diferencia de Brier) | BSS +0,290; diferencia de Brier -0,0102 [-0,0111, -0,0094] | demostrado (Holm) | METAR + productos de nubes MSG; test cerrado 2025-26, fuera de muestra y preregistrado; etiquetas no ciegas (la confirmación ciega es la ventana prospectiva) |
| Niebla (V800), nowcasting 0-6 h, 11 aeropuertos | persistencia condicionada (BSS; diferencia de Brier) | BSS +0,061; diferencia de Brier -0,00017 [-0,00026, -0,00010] | demostrado (Holm), ganancia pequeña | METAR + productos de nubes MSG; test cerrado 2025-26, preregistrado; etiquetas no ciegas; solo 2 de 11 aeropuertos reportables, y GCXO concentra el 56,5 % de los eventos |

¹ La media la dominan Gran Canaria (GCLP) y Tenerife Norte (GCXO), donde A0 era mucho peor que la climatología (BSS -1,70 y -2,69): suman el 91 % de la ganancia; sin ellos, la media descriptiva de los otros 6 es +0,07.

BSS: Brier skill score (0 = no mejora a la referencia, 1 = perfecto). AUC: habilidad de ordenación (0,5 = azar). Filas de nowcasting: BSS frente a la persistencia condicionada (la frecuencia del evento en cada plazo, dado que estuviera presente en cualquiera de los dos últimos informes utilizables), sin intervalo propio en los resultados; el intervalo mostrado es el de la diferencia de Brier, nowcasting menos persistencia (negativa = menor Brier score). El contraste secundario S2 no mostró una contribución demostrada de los productos L2 de nubes CLM/CTH en el archivo evaluado. Alcance: retrospectivo = datos históricos con los modelos fijados antes de cada apertura, sin test ciego; test cerrado = sellado y abierto una vez, con sus etiquetas ya vistas en agregado; solo la ventana prospectiva es ciega.
<!-- END key-results -->

<img src="docs/img/phase2_reliability_readme.es.png" width="640" alt="Fiabilidad de la probabilidad de que el viento supere el criterio AIP de configuración de pistas en Madrid y Málaga: conjunto bruto frente a modelos post-procesados, años de test de la fase 2">

*Viento por encima del criterio AIP de configuración de pistas (E3) en Madrid y Málaga, años de test de la fase 2 (retrospectivo): las probabilidades post-procesadas quedan más cerca de la diagonal que el conjunto bruto, sobre todo en Madrid. La frecuencia observada se estima con CORP (recalibración isotónica, sin intervalos).*

La tabla de habilidad por peligro, los veredictos de las reglas declaradas de antemano, los resultados por aeropuerto, las veces que se abrió cada test y el registro fase a fase: [`docs/phases.es.md`](docs/phases.es.md#resultados-por-peligro).

</details>

<details>
<summary>Cómo se verifica</summary>

## Cómo se verifica

<!-- BEGIN verification-short -->
- **Qué es y qué no es esta evidencia.** El proyecto se construyó en unas semanas, con implementación asistida por IA. Los tests históricos son una verificación retrospectiva, con los modelos fijados antes de cada apertura de sus datos de test; no son un preregistro a ciegas. La única evidencia realmente a ciegas es la prospectiva de abajo (dos ventanas): sus recibos permiten comprobarlo.
- **Congelado antes de puntuar.** Cada modelo, su referencia y su regla de éxito se fijaron, con su SHA-256, antes de mirar el periodo de test, salvo en las fases 1 y 2. Los tests reabiertos se declaran, con su motivo.
- **Fuera de muestra, frente a referencias.** Madrid y Málaga: test walk-forward por años (2022-2026). Los otros diez aeropuertos: un test cerrado del 2025-01-01 al 2026-11-30, abierto una sola vez. Referencias: climatología walk-forward, persistencia, conjunto en bruto y modelo anterior.
- **Incertidumbre.** Bootstrap por bloques de 7 días, corrección de Holm en los titulares del test cerrado; por debajo de la muestra mínima declarada, «n/r», sin p-valor.
- **Ventana prospectiva de la fase 7** (desde el 2026-12-03). Pasadas diarias de viento hasta el 2027-10-20 y de niebla hasta el 2028-03-31, cada una sellada con un recibo antes de que exista su observación. Los recibos están en [`awr-receipts`](https://github.com/francisco-hma/awr-receipts) (manifiestos diarios de viento y niebla con sellos RFC 3161 y recibos de push).
- **Ventana prospectiva de la fase 8** (nowcasting de 0-6 h, desde el 2026-12-10 00:50 UTC). Emisiones hasta el 2027-10-27; no se abre antes del 2027-10-31 06:00 UTC. Cada emisión se sella con un manifiesto antes de que exista su observación. Los recibos están en [`awr-receipts-nowcast`](https://github.com/francisco-hma/awr-receipts-nowcast) (preregistro, enmiendas A1-A4, protocolo TAF, sellos DigiCert/Sectigo y un manifiesto sellado por emisión).
- **Frente a los predictores.** Se captura cada hora el TAF oficial de los 12 aeropuertos; el protocolo de comparación se fijó antes de comparar nada.

El diseño completo y las veces que se abrió cada test: [`docs/phases.es.md`](docs/phases.es.md#cómo-se-verifica).
<!-- END verification-short -->

</details>

<details>
<summary>Limitaciones</summary>

## Limitaciones

<!-- BEGIN limitations -->
- **Engelamiento y turbulencia solo se verifican en los EE. UU. contiguos**, con reportes de piloto (3 979 y 14 148 reportes).
- **No todo es una probabilidad calibrada.** Engelamiento y turbulencia son puntuaciones de riesgo experimentales (solo AUC, solo PIREP de EE. UU.); las estelas son condiciones favorables a la persistencia (aire sobresaturado de hielo), no estelas pronosticadas.
- **Cifras descriptivas.** La tabla por aeropuerto y la comparación con el conjunto en bruto se calcularon después de abrir el test cerrado, o sobre el test walk-forward de la fase 2 sin reserva sellada: son resultados descriptivos retrospectivos, no confirmatorios; la verificación confirmatoria es la ventana prospectiva.
- **La niebla es rara.** El test de Madrid tuvo 53 noches con LVP en 790; en los aeropuertos nuevos solo 2 de 9 son reportables; 4 de las 23 celdas del panel dicen «no evaluable», entre ellas Gran Canaria (GCLP), con 0 noches de niebla en 698, que muestra la climatología.
- **Viento en Canarias.** El método de la fase 1 falla con el alisio (BSS frente a la climatología: GCLP -1,70, GCXO -2,69).
- **Cambios del modelo durante el periodo.** El IFS ENS cambió de ciclo tres veces: 48r1 el 2023-06-27 (ENS 18 → 9 km), 49r1 el 2024-11-12 y 50r1 el 2026-05-12, así que la relación entre pronóstico y observación puede no ser estacionaria; el walk-forward lo mitiga reajustando cada año solo con los años anteriores, de modo que sigue un cambio con un retraso de hasta un año.
- **Desviaciones de la fase 8.** El ensayo operativo de 24 h se descartó y el criterio del satélite se leyó con 24 emisiones en vez de 48, y no se hizo la comparación de 48 ranuras archivo-directo: [`docs/nowcast.md`](docs/nowcast.md#51-deviations-from-the-written-plan).

Todas las limitaciones, con sus cifras: [`docs/phases.es.md`](docs/phases.es.md#limitaciones-completas).
<!-- END limitations -->

</details>

<details>
<summary>Aportaciones y conclusiones</summary>

## Aportaciones

1. **Post-procesado específico de aviación.** Los miembros del conjunto se convierten en pronósticos de cada peligro
   por cabecera de pista, aeropuerto y nivel de vuelo, ligados a límites operativos reales: los límites de viento
   cruzado y de cola del AIP de cada aeropuerto, los procedimientos de baja visibilidad aproximados a partir del METAR
   y los sucesos por nivel de vuelo a partir de los reportes de piloto.
2. **Física de la atmósfera combinada con modelos estadísticos y de aprendizaje automático.** Diagnósticos físicos
   (viento cruzado en las cabeceras, el criterio de Schmidt-Appleman, índices de turbulencia, potencial de
   engelamiento) alimentan modelos que se verifican frente a las mismas referencias.
3. **Verificación con protocolos congelados antes del test.** Modelos, referencias y reglas de éxito congelados con SHA-256 antes
   de puntuar, custodia del test cerrado, intervalos por bootstrap por bloques, reglas de muestra mínima y
   pronósticos diarios sellados con recibos. Los tests reabiertos se declaran, no se ocultan.
4. **Un panel interactivo integrado para los cinco peligros**, y el script que escribe desde `results/` cada número de
   estos documentos.

**Tomado de otros.** Los pronósticos de conjunto de ECMWF y NOAA, las observaciones (METAR, PIREP, radiosondeos,
IAGOS, ERA5, OpenSky, AIP España) y los métodos publicados (EMOS, regresión logística, gradient boosting,
Schmidt-Appleman, bootstrap por bloques, Holm). El proyecto no ejecuta ningún modelo meteorológico ni presenta un
método estadístico nuevo: la aportación es combinarlos, adaptarlos a estos peligros y aeropuertos y verificarlos.
Las fuentes y sus licencias están más abajo; la atribución completa, en [`docs/phases.es.md`](docs/phases.es.md#tomado-de-otros).

## Conclusiones y trabajo futuro

<!-- BEGIN conclusions -->
- **La línea más prometedora son las condiciones favorables a estelas persistentes.** Muestra una habilidad clara (retrospectiva; BSS frente a la climatología +0,307 [+0,265, +0,347] con radiosondeos de Madrid y +0,475 [+0,376, +0,552] con la humedad medida por aviones IAGOS).
  - *Contexto de la literatura:* estudios publicados estiman que pequeños cambios de altitud en un pequeño porcentaje de los vuelos podrían eliminar la mayor parte del forzamiento climático de las estelas en la región estudiada (Teoh et al. 2020, espacio aéreo japonés).
  - *Lo que AWR ha medido:* AWR solo midió la habilidad de las condiciones favorables a estelas persistentes (no estelas observadas, no impacto climático, no evitación).
  - *Trabajo futuro:* verificar contra estelas realmente observadas en imágenes de satélite, extender a todo el espacio aéreo europeo y estimar el impacto climático evitable con pequeños cambios de ruta.
- **Segunda: el posprocesado del viento en pista**: un 30,0 % y un 16,4 % menos de Brier score que el conjunto en bruto en Madrid y Málaga (retrospectivo: test walk-forward, sin reserva sellada).
- **Con honestidad:** la niebla (suceso raro; solo 2 de 9 aeropuertos nuevos son reportables) y el engelamiento y la turbulencia sobre España (verificados solo con reportes de piloto de EE. UU.) necesitan más datos o una verificación europea antes de poder afirmar habilidad.
<!-- END conclusions -->

</details>

<details>
<summary>Datos y licencias</summary>

## Datos y licencias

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
| Máscara de nubes y altura de la cima L2 de EUMETSAT MSG (Data Store) | satélite del nowcast 0-6 h | política de datos de EUMETSAT: producto Core, CC BY 4.0, con atribución |
| Imágenes SEVIRI de EUMETView (EUMETSAT) | solo visualización | CC BY 4.0, atribución; véase [`docs/DATA_LICENSES.md`](docs/DATA_LICENSES.md) |
| METAR en tiempo real, API del Aviation Weather Center de NOAA | nowcast 0-6 h | aviso de dominio público del NWS; no se redistribuyen |
<!-- END data -->

Atribución exacta de cada fuente: [`docs/DATA_LICENSES.md`](docs/DATA_LICENSES.md). Qué existe y qué no
(auditoría de la fase 0): [`docs/data_sources.md`](docs/data_sources.md).

</details>

<details>
<summary>Referencias</summary>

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

</details>

<details>
<summary>Cómo ejecutarlo</summary>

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

</details>

---

Desarrollado con la ayuda de herramientas de IA.

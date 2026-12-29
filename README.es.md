# Aviation Weather Risk

[English](README.md) | Español

**¿Qué probabilidad hay de que mañana el viento cambie las pistas de Madrid-Barajas?** Este proyecto responde con una probabilidad, para 12 aeropuertos españoles y hasta 72 horas antes. Después comprueba si esas probabilidades se cumplen.

<!-- BEGIN demo -->
### [Ver la página del proyecto](https://francisco-hma.github.io/aviation-weather-risk/) · [Último pronóstico](https://francisco-hma.github.io/aviation-weather-risk/live/index.html) · [Ejemplo de un día de viento](https://francisco-hma.github.io/aviation-weather-risk/panel/index.html)
<!-- END demo -->

![Recorrido por el panel de 72 horas: el mapa de España con el riesgo en cada aeropuerto, la línea de tiempo de 72 horas, un aeropuerto con el viento cruzado en sus pistas y un vuelo visto de lado](docs/img/panel_tour.es.gif)

<!-- BEGIN contact -->
Francisco Heras Martínez-Amo, estudiante de Ingeniería Aeroespacial en la UPM (Madrid) · [GitHub](https://github.com/francisco-hma) · [LinkedIn](https://www.linkedin.com/in/francisco-heras-martinez-amo)
<!-- END contact -->

<!-- BEGIN badges -->
![Python 3.12](https://img.shields.io/badge/python-3.12-3776ab) ![Licencia MIT](https://img.shields.io/badge/licencia-MIT-green) [![CI](https://github.com/francisco-hma/aviation-weather-risk/actions/workflows/ci.yml/badge.svg)](https://github.com/francisco-hma/aviation-weather-risk/actions/workflows/ci.yml)
<!-- END badges -->

## Resultados

<!-- BEGIN plain-results -->
- **Viento en Madrid y Málaga.** Un 30 % y un 16 % menos de error que el pronóstico en bruto de los centros europeo y americano. Cuando ese pronóstico decía 90 %, el viento superó el límite el 65 % de las veces. Cuando mi modelo dice 93 %, ocurre el 96 %.
- **Aire donde duran las estelas.** Entrené el modelo con globos sonda y lo probé con 119 vuelos de línea que midieron la humedad. Tiene un 48 % menos de error que usar la frecuencia habitual de la fecha, y entre un tramo con ese aire y otro sin él acierta cuál es el 93 % de las veces. Predice las condiciones, no las estelas.
- **Viento en las próximas seis horas.** Un 29 % menos de error que suponer que todo sigue como ahora, y un 8 % menos que mi propio pronóstico diario.
<!-- END plain-results -->

![Dos gráficos. A la izquierda: en Madrid, el pronóstico en bruto se pasa de seguro y el corregido sigue la diagonal. A la derecha: cuánto error quita el proyecto en viento, niebla y condiciones de estelas](docs/img/results.es.png)

*«Error» es aquí el índice de Brier, la distancia cuadrática media entre una probabilidad y lo que ocurrió. Pruebas con datos pasados; los intervalos y las referencias están en la tabla del final.*

## Lo que no salió

<!-- BEGIN misses -->
- **Niebla fuera de Madrid.** Es tan rara que solo 2 de otros 9 aeropuertos tuvieron noches de niebla suficientes para juzgar el pronóstico.
- **Hielo en Europa.** Entrenado con informes de pilotos de EE. UU., mi modelo ordenó peor los casos europeos que un índice que ya publica NOAA (AUC 0,881 frente a 0,910).
- **Nubes por satélite.** Añadirlas al pronóstico de las próximas seis horas no aportó una mejora medible.
- **Falta el examen final.** Todo lo anterior usa datos pasados. Desde el 2026-12-03 sello cada pronóstico diario antes de que llegue su hora; los de viento se puntúan después del 2027-10-20 y los de niebla después del 2028-03-31.
<!-- END misses -->

## Cómo funciona

```mermaid
flowchart LR
  A["82 pronósticos cada noche<br/>ECMWF + NOAA"] --> B["El límite de viento, niebla o hielo<br/>de cada pista o nivel de vuelo"]
  B --> C["Un modelo que aprendió<br/>de los errores pasados"]
  C --> D["Una probabilidad<br/>en el panel de 72 horas"]
  M["Partes de aeropuerto y nubes por satélite,<br/>cada media hora"] --> N["Próximas seis horas"]
  N --> D
  D -.-> V["Se compara con lo que<br/>pasó de verdad"]
```

| Riesgo | La pregunta | Se comprueba con | Estado |
|---|---|---|---|
| Viento en pista | ¿Supera el viento el límite publicado para el aeropuerto? | Partes de aeropuerto (METAR) | Funciona en Madrid y Málaga; en el resto, mejor de media que el modelo anterior |
| Niebla | ¿Bajará esta noche la visibilidad del umbral de baja visibilidad? | Partes de aeropuerto (METAR) | Funciona en Madrid; demasiado rara para juzgarla en casi todos los demás |
| Condiciones de estelas | ¿Hay en la ruta aire donde una estela duraría? | Globos sonda y aviones IAGOS | Funciona |
| Hielo | ¿Hay agua subfundida en este nivel de vuelo? | Informes de pilotos de EE. UU. | Experimental sobre España |
| Turbulencia | ¿Hay turbulencia en aire claro en crucero? | Informes de pilotos de EE. UU. | Experimental sobre España |

## Pruébalo

El ejemplo usa una muestra pequeña de datos reales que viene con el repositorio. Coge el pronóstico en bruto de Madrid, lo corrige y dibuja la diferencia.

```bash
git clone https://github.com/francisco-hma/aviation-weather-risk && cd aviation-weather-risk
python3.12 -m venv .venv && .venv/bin/pip install certifi numpy pandas scipy matplotlib scikit-learn
.venv/bin/python examples/quickstart.py
```

## Cómo se hizo

Elegí qué riesgos estudiar, en qué aeropuertos y con qué datos. Pedí comparar métodos sencillos con redes neuronales y combinaciones, y centrar las mejoras en lo que peor funcionaba. También decidí enseñar lo que no salió bien. Lo desarrollé con herramientas de IA, que escribieron la mayor parte del código y propusieron los detalles estadísticos. Está hecho con Python (NumPy, pandas, scikit-learn, PyTorch), JavaScript sin librerías de interfaz para el panel y cuadernos gratuitos de Kaggle para el cálculo pesado.

Es un proyecto independiente de un estudiante, sin respaldo de la UPM ni de ningún proveedor de datos. No es un servicio de meteorología aeronáutica: no lo uses para planificar vuelos ni para navegar.

## Con más detalle

[Método y resultados, fase a fase](docs/phases.es.md) · [El panel](docs/panel.md) · [Las próximas seis horas](docs/nowcast.md) · [Condiciones de estelas](docs/contrails_iagos.md) · [Lo que viene después](docs/v2-contrails-scope.md)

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
| Viento en pista, nowcasting 0-6 h, 12 aeropuertos | persistencia condicionada (BSS; diferencia de Brier) | BSS +0,290; diferencia de Brier -0,0102 [-0,0111, -0,0094] | demostrado (Holm) | METAR + productos de nubes MSG; test cerrado 2025-26, fuera de muestra y preregistrado; etiquetas no ciegas (la confirmación sellada es la ventana prospectiva) |
| Niebla (V800), nowcasting 0-6 h, 11 aeropuertos | persistencia condicionada (BSS; diferencia de Brier) | BSS +0,061; diferencia de Brier -0,00017 [-0,00026, -0,00010] | demostrado (Holm), ganancia pequeña | METAR + productos de nubes MSG; test cerrado 2025-26, preregistrado; etiquetas no ciegas; solo 2 de 11 aeropuertos reportables, y GCXO concentra el 56,5 % de los eventos |

¹ La media la dominan Gran Canaria (GCLP) y Tenerife Norte (GCXO), donde A0 era mucho peor que la climatología (BSS -1,70 y -2,69): suman el 91 % de la ganancia; sin ellos, la media descriptiva de los otros 6 es +0,07. Frente a la climatología, el modelo nuevo promedia +0,22.

BSS: Brier skill score (0 = no mejora a la referencia, 1 = perfecto). AUC: habilidad de ordenación (0,5 = azar). Filas de nowcasting: BSS frente a la persistencia condicionada (la frecuencia del evento en cada plazo, dado que estuviera presente en cualquiera de los dos últimos informes utilizables), sin intervalo propio en los resultados; el intervalo mostrado es el de la diferencia de Brier, nowcasting menos persistencia (negativa = menor Brier score). El contraste secundario S2 no mostró una contribución demostrada de los productos L2 de nubes CLM/CTH en el archivo evaluado. Alcance: retrospectivo = datos históricos con los modelos fijados antes de cada apertura, sin test ciego; test cerrado = sellado y abierto una vez, con sus etiquetas ya vistas en agregado; solo los pronósticos de las ventanas prospectivas se sellan antes de que exista su observación.
<!-- END key-results -->

Resultados por aeropuerto, reglas declaradas de antemano y veces que se abrió cada test: [`docs/phases.es.md`](docs/phases.es.md#resultados-por-peligro).

</details>

<details>
<summary>Cómo se verifica</summary>

## Cómo se verifica

<!-- BEGIN verification-short -->
- **Qué es y qué no es esta evidencia.** El proyecto se construyó entre el 30 de noviembre y el 10 de diciembre de 2026, y las herramientas de IA escribieron la mayor parte del código. Los tests históricos son una verificación retrospectiva, con los modelos fijados antes de cada apertura de sus datos de test; no son un preregistro a ciegas. La evidencia más fuerte vendrá de las dos ventanas prospectivas de abajo. Cada pronóstico se sella, con un recibo, antes de que exista su observación. Eso no es lo mismo que «a ciegas»: el panel enseña al autor puntuaciones provisionales.
- **Congelado antes de puntuar.** Cada modelo, su referencia y su regla de éxito se fijaron, con su SHA-256, antes de mirar el periodo de test, salvo en las fases 1 y 2. Los tests reabiertos se declaran, con su motivo.
- **Fuera de muestra, frente a referencias.** Madrid y Málaga: test walk-forward por años (2022-2026). Los otros diez aeropuertos: un test cerrado del 2025-01-01 al 2026-11-30, abierto una sola vez. Referencias: climatología walk-forward, persistencia, conjunto en bruto y modelo anterior.
- **Incertidumbre.** Bootstrap por bloques de 7 días, corrección de Holm en los titulares del test cerrado; por debajo de la muestra mínima declarada, «n/r», sin p-valor.
- **Ventana prospectiva de la fase 7** (desde el 2026-12-03). Pasadas diarias de viento hasta el 2027-10-20 y de niebla hasta el 2028-03-31, cada una sellada con un recibo antes de que exista su observación. Los recibos están en [`awr-receipts`](https://github.com/francisco-hma/awr-receipts) (manifiestos diarios de viento y niebla con sellos RFC 3161 y recibos de push).
- **Ventana prospectiva de la fase 8** (nowcasting de 0-6 h, desde el 2026-12-10). Aún no ha dado resultados. Cada emisión se sella con un manifiesto antes de que exista su observación. Los recibos están en un repositorio aparte, `awr-receipts-nowcast` (preregistro, enmiendas A1-A4, protocolo TAF, sellos DigiCert/Sectigo y un manifiesto sellado por emisión), que sigue privado hasta que se puntúe la ventana porque guarda los METAR de esos días.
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

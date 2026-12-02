# Aviation Weather Risk

[English](README.md) | Español

Probabilidades calibradas de fenómenos meteorológicos peligrosos para la aviación a partir de
conjuntos multimodelo (ECMWF IFS ENS, ECMWF AIFS ENS, NOAA GEFS), verificadas con dos décadas de
observaciones METAR mediante referencias walk-forward e intervalos bootstrap por bloques.

<!-- BEGIN key-results -->
> **Peligro 1 · criterio de viento de configuración de pista en Madrid y Málaga** (resultado principal, declarado de antemano: Brier skill score de E3 frente a una climatología walk-forward, plazos nominales 9-72 h, intervalo bootstrap por bloques al 95 %)
>
> - **Málaga (LEMG)** (plazos evaluados 9-72 h): la probabilidad del conjunto combinado IFS ENS + GEFS, con corrección de velocidad walk-forward, supera a la climatología: BSS +0.52 [+0.48, +0.55]; frente a persistencia +0.49 [+0.45, +0.52]. Sin la corrección (combinado en bruto): +0.52 [+0.48, +0.55]; la corrección de velocidad walk-forward no marca una diferencia clara (diferencia pareada de BSS, corregido - bruto, -0.000 [-0.009, +0.007]).
> - **Madrid-Barajas (LEMD)** (plazos evaluados 9-69 h): la probabilidad del conjunto combinado IFS ENS + GEFS, con corrección de velocidad walk-forward, supera a la climatología: BSS +0.16 [+0.11, +0.21]; frente a persistencia +0.14 [+0.10, +0.19]. Sin la corrección (combinado en bruto): +0.21 [+0.17, +0.27]; la corrección de velocidad walk-forward la empeora (diferencia pareada de BSS, corregido - bruto, -0.057 [-0.091, -0.023]).
> - 2 011 (LEMD) / 2 011 (LEMG) pasadas reales del conjunto de las 00 UTC, 30 902 (LEMD) / 44 178 (LEMG) pares predicción-observación, sin mirada al futuro (verificado con tests). Comparación multimodelo: informada.
<!-- END key-results -->

![Resultado principal: habilidad y fiabilidad de P(E3) en Málaga y Madrid](docs/img/phase1_headline.png)

**Ejecútalo:** `~/.venvs/awr/bin/python scripts/phase1_crosswind.py` (un solo comando: verificación,
figuras, tablas y los números de esta página). Detalles, método y limitaciones (la documentación
técnica de `docs/` está en inglés):
[`docs/crosswind.md`](docs/crosswind.md).

> **Proyecto de investigación y divulgación.** No es un servicio de meteorología aeronáutica (ICAO
> Anexo 3 / Reglamento (UE) 2017/373); no sirve para planificar vuelos ni para uso operativo. Datos
> de pistas del AIP España, AIRAC AMDT 11/26: no para navegación.

## Estado

<!-- BEGIN status -->
| Fase | Peligro / contenido | Estado | Resultado principal | Detalles |
|---|---|---|---|---|
| 0 | Auditoría de datos, recolector de miembros | hecha | - | [`docs/data_sources.md`](docs/data_sources.md) |
| 1 | Viento cruzado y criterio de viento de configuración de pista, LEMD/LEMG | hecha | BSS de E3 LEMG +0.52 [+0.48, +0.55] · LEMD +0.16 [+0.11, +0.21] | [`docs/crosswind.md`](docs/crosswind.md) |
| 2 | Post-procesado (logística, EMOS, red distribucional) | hecha | E3 BSS frente a la climatología: LEMG L2 +0.593 [+0.558, +0.627] · LEMD L1c +0.467 [+0.427, +0.503] (condicionado a la disponibilidad de ráfaga IFS) | [`docs/phase2_results.md`](docs/phase2_results.md) |
| 3 | Baja visibilidad, niebla y LVP aproximado, LEMD/LEMG | hecha (éxito en LEMD; sin habilidad en LEMG) | LVP en LEMD, noches de oct-mar: L1 BSS +0.169 [+0.081, +0.240] frente a la climatología | [`docs/fog.md`](docs/fog.md) |
| 4 | Engelamiento en vuelo por nivel de vuelo | hecha | AUC 0.807 [0.782, 0.834] (PIREP de EE. UU.; +0.087 frente a la climatología) | [`docs/icing.md`](docs/icing.md) |
| 5 | Turbulencia en aire claro por nivel de vuelo | hecha | AUC 0.766 [0.747, 0.782] (PIREP de EE. UU.; +0.129 frente a la climatología) | [`docs/turbulence.md`](docs/turbulence.md) |
| 6 | Estelas de condensación persistentes | hecha (pasos 1-3) | Paso 1: L1 frente a la climatología BSS +0.307 [+0.265, +0.347] (sondeos de Madrid); paso 2: L1 congelado frente a la climatología BSS +0.475 [+0.376, +0.552] (IAGOS), L1 - ERA5 -0.068 [-0.113, -0.030] | [`docs/contrails.md`](docs/contrails.md) |
| 7 | Vista integrada a 72 horas por aeropuerto y ruta | en curso (test cerrado hecho; panel de 72 h construido; ventana prospectiva en marcha) | Test cerrado 2025+, BSS(B) - BSS(A0) medio: viento +0.63 [+0.35, +1.30] (8 de 10) · niebla +0.114 [+0.063, +0.182] (2 de 9) | [`docs/airports_results.md`](docs/airports_results.md) · [`docs/panel.md`](docs/panel.md) |
<!-- END status -->

## Qué pronostica la fase 1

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
<!--v:p.LEMD.cor_minus_raw-->-0.057 [-0.091, -0.023]<!--/v-->): el resultado principal corregido y preregistrado
subestima lo que hace allí el conjunto en bruto. GEFS por sí solo no tiene habilidad en Madrid (apenas recoge el
ciclo diurno de rachas del aeropuerto). Sustituir la corrección de un factor por un post-procesado propiamente
dicho es justo para lo que sirve la fase 2.

## Qué aporta la fase 2

<!-- BEGIN phase2 -->
La fase 2 sustituye la corrección mínima de la fase 1 por un post-procesado que aprende de los errores pasados: EMOS, regresión logística, una regresión distribucional lineal (L1c) y una red distribucional (L2), con IFS ENS + GEFS (`ifs_gefs`) y test walk-forward por año (2022-2026, plazos de 9 a 72 h). El nivel que se entrega por aeropuerto se elige en el año de validación, nunca en el test. C es la climatología walk-forward y L0 el conjunto combinado en bruto.

**E3, condicionado a la disponibilidad de ráfaga IFS** (el archivo IFS ENS no tiene ráfaga en las pasadas 2024-04-01 - 2024-11-12; esos casos no entran):

| Aeropuerto | Nivel entregado (elegido en validación) | Casos | BSS frente a C | BSS frente a L0 | BSS frente a L0 sin 2024 | Q2: L2 - L1cm (BS) |
|---|---|---|---|---|---|---|
| Málaga (LEMG) | L2 | 34 458 | +0.593 [+0.558, +0.627] | +0.164 [+0.138, +0.191] | +0.160 [+0.130, +0.188] | -0.0078 [-0.0096, -0.0063] |
| Madrid-Barajas (LEMD) | L1c | 24 065 | +0.467 [+0.427, +0.503] | +0.300 [+0.273, +0.324] | +0.304 [+0.278, +0.330] | -0.0000 [-0.0018, +0.0018] |

El BSS frente a L0 mide la ganancia total del post-procesado (estadísticas por modelo, calendario, calibración y límite de coherencia de ráfaga juntos); la no linealidad de la red solo se atribuye con Q2, que en Madrid no se distingue de cero.

**AIFS (Q3, E3 de los dos aeropuertos):** B - R -0.00020 [-0.00028, -0.00013] con placebo p = 0.048 (el mínimo posible, 1/21); B - A +0.00076 [-0.00025, +0.00198]. AIFS aportó una mejora marginal (0.3 %) sobre la recalibración en E3 agrupado; frente al pronóstico original, inconcluyente. A es L2, fijado por el protocolo; el nivel operativo de E3 en Madrid es L1c.

**Limitaciones:** resultado condicionado a la ráfaga IFS disponible (2024 con menos casos y un año de validación más corto para 2025); dos aeropuertos; la referencia L0 pondera igual a todos los miembros. Detalle, cobertura y procedencia en [`docs/phase2_results.md`](docs/phase2_results.md).
<!-- END phase2 -->

## Qué pronostica la fase 3

<!-- BEGIN phase3 -->
La visibilidad baja y el techo bajo activan los Procedimientos de Baja Visibilidad (LVP) en Madrid-Barajas: menos movimientos, aproximaciones CAT II/III, combustible extra y alternativos que se deciden la tarde anterior. La fase 3 da la probabilidad de que la **noche siguiente (00-12 UTC)** tenga LVP aproximado (el criterio del AIP aplicado al METAR: RVR de 700 m o menos, visibilidad por debajo de 800 m sin RVR, o techo por debajo de 300 ft), emitida a las 07:40 UTC con las pasadas de las 00 UTC de IFS ENS y GEFS. Ninguno de los conjuntos globales archivados pronostica visibilidad ni nube baja, así que una pequeña capa estadística convierte humedad, viento, estabilidad, nubosidad y techo GEFS cerca de la superficie en una probabilidad; como Barajas tiene pocas noches de niebla por invierno, aprende también de seis aeropuertos españoles propensos a la niebla y mantiene una capa local de tres parámetros para el criterio de Barajas.

**La verificación es de Barajas y de Málaga, solo con METAR.** Contra la climatología y la persistencia walk-forward, en las mismas noches de octubre a marzo (temporadas de test 2022-23 a otoño de 2026): 790 noches, 53 con LVP aproximado, 117 bloques semanales para el bootstrap.

> **Resultado principal (LVP aproximado en Madrid-Barajas, noche siguiente, test 2022-2026):** Brier skill score de la logística conjunta L1 frente a la climatología **+0.169 [+0.081, +0.240]**; frente a la persistencia +0.164 [+0.089, +0.227]; mejor que ambas en las 5 temporadas. Veredicto de la regla preregistrada: **éxito**. El modelo entregado, elegido en validación (X-I4-hgb), da +0.200 [+0.081, +0.299].

**Salvedades, por orden de importancia:**

- *Málaga no tiene habilidad.* Ningún nivel supera a las referencias en LEMG (LVP, todo el año: L1 +0.003 [-0.006, +0.008]); con visibilidad por debajo de 800 m L1 es peor que la climatología (-0.099 [-0.206, -0.041]). El producto es para Barajas.
- *Exposición antes del congelado.* El test se abrió una sola vez, pero se vieron recuentos agregados de las temporadas de test mientras se escribía el diseño ([`docs/phase3_protocol.md`](docs/phase3_protocol.md) sección 6b): el diseño se fijó antes de ver ninguna habilidad en el test, no sin conocer sus recuentos de sucesos.
- *Pocas noches, intervalos anchos.* Con 53 noches de LVP el intervalo del resultado principal es de unos ±0.08 en BSS, y el del modelo entregado es más ancho (+0.200 [+0.081, +0.299]). La climatología y la persistencia están empatadas (P frente a C +0.006 [-0.044, +0.053]).
- *GEFS solo es flojo:* L1 solo con GEFS da +0.074 [+0.026, +0.113], frente a +0.175 [+0.086, +0.242] con IFS solo; la información la aporta sobre todo IFS.
- *La habilidad en el test es menor que en desarrollo.* El modelo entregado puntúa +0.335 [+0.298, +0.368] en los seis aeropuertos de entrenamiento (visibilidad por debajo de 800 m; sus etiquetas se vieron en desarrollo) frente a +0.200 [+0.081, +0.299] en el test cerrado de Barajas, y esos aeropuertos comparten noches y situaciones sinópticas con Barajas.
- *LVP aproximado:* es el METAR, no la decisión de la torre.

![Resultado principal de la fase 3: probabilidad pronosticada y noches de LVP observadas en el invierno 2023-24 en Madrid](docs/img/phase3_headline.png)

Detalles, limitaciones y reproducción: [`docs/fog.md`](docs/fog.md); diseño: [`docs/phase3_protocol.md`](docs/phase3_protocol.md).
<!-- END phase3 -->

## Qué pronostica la fase 4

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

- *Éxito parcial según la regla preregistrada.* El conjunto añade +0.011 de AUC sobre el mismo modelo alimentado solo con el miembro de control (intervalo [+0.004, +0.017]), por debajo del margen de 0.02 fijado en el plan.
- *El test se abrió dos veces* (una fuga en la frontera entrenamiento/validación hallada en la revisión; [`docs/icing.md`](docs/icing.md) sección 11). Los números principales son idénticos bit a bit en ambas pasadas.
- *El Oeste no supera a la climatología:* L1 - C -0.023 [-0.082, +0.041].

![Resultado principal de la fase 4: ROC en el test de EE. UU. y el producto de ruta en España](docs/img/phase4_headline.png)

Detalles, limitaciones y reproducción: [`docs/icing.md`](docs/icing.md).
<!-- END phase4 -->

## Qué pronostica la fase 5

<!-- BEGIN phase5 -->
La turbulencia en aire claro (CAT) se pronostica hoy con cartas deterministas (SIGWX, SIGMET, WAFS). La fase 5 pide, para un nivel de vuelo (de FL240 a unos FL445) a uno o dos días vista, una *probabilidad*
de turbulencia moderada o peor a partir del conjunto NOAA GEFS de 31 miembros (viento, temperatura y geopotencial a 400-100 hPa y sus derivadas horizontales, convertidos en cizalladura, índices tipo Ellrod y número de Richardson, y una combinación tipo GTG), con la misma escalera de modelos que la fase 4: desde índices sueltos hasta una regresión logística ridge, gradient boosting y una red pequeña.

**La verificación es solo de EE. UU.** Los PIREP del Iowa Environmental Mesonet son el único archivo público y plurianual de reportes de turbulencia, y cubren los EE. UU. contiguos; ahí se mide la habilidad (plazos de 24-48 h, 53 pasadas de test, 14 148 reportes: 8 572 de turbulencia moderada o peor, 5 576 negativos explícitos). El producto de ruta se dibuja para España, pero **no se afirma ninguna habilidad sobre España**.

> **Resultado principal (test de PIREP de EE. UU., 2025-2026):** AUC de la logística del conjunto L1 **0.766 [0.747, 0.782]**; frente a la climatología PIREP walk-forward +0.129 [+0.112, +0.145]; frente al mismo modelo alimentado solo con el miembro de control +0.033 [+0.023, +0.042]. Veredicto de la regla preregistrada: **éxito** (margen sobre la mejor referencia 0.033, por encima de los 0.02 fijados en el plan).

**Salvedades, por orden de importancia:**

- *El test se abrió dos veces* (la revisión halló problemas de protocolo, no numéricos; [`docs/turbulence.md`](docs/turbulence.md) sección 12). La segunda pasada es una pasada corregida, no un conjunto de reserva nuevo: mismas personas y mismo periodo de test, con las correcciones de protocolo en el código. Los resultados principales coinciden hasta el tercer decimal (AUC de L1 0.766 [0.747, 0.783] en la primera pasada, 0.766 [0.747, 0.782] en la segunda; L1 - C +0.129 [+0.113, +0.145] y +0.129 [+0.112, +0.145]).
- *Contaminación del suceso y de la verdad.* El suceso verificado mezcla turbulencia convectiva y de onda de montaña con CAT, y los reportes casi nunca dicen cuál es: restringido a los reportes tipados CAT el AUC de L1 es 0.801 [0.769, 0.831], y fuera de junio-agosto y sin palabra convectiva 0.761 [0.743, 0.780]. Además, en la primera pasada se leyeron etiquetas del periodo de test antes de congelar las decisiones (caché de etiquetas y 100 reportes de la muestra de comprobación del parser, leídos a mano); no se ajustó ni puntuó nada con ellas, pero se leyeron.
- *La verdad es sesgada y no hay tasa base.* Los PIREP son subjetivos y siguen al tráfico, y los positivos superan a los negativos por quién reporta, no por la atmósfera: solo se afirma habilidad de ordenación (AUC); las probabilidades están calibradas a la muestra PIREP, no a la atmósfera.

![Resultado principal de la fase 5: ROC en el test de EE. UU. y la sección de ruta en España](docs/img/phase5_headline.png)

Detalles, limitaciones y reproducción: [`docs/turbulence.md`](docs/turbulence.md).
<!-- END phase5 -->

## Qué pronostica la fase 6

<!-- BEGIN phase6 -->
Una estela persistente solo se mantiene donde el aire está sobresaturado respecto al hielo (ISSR: humedad relativa sobre hielo de 100 % o más), y los modelos dicen poco de eso. El paso 1 de la fase 6 pide, para los niveles de 300, 250 y 200 hPa a uno o dos días vista (plazos de 24 y 36 h), una *probabilidad* de ISSR a partir del conjunto NOAA GEFS de 31 miembros, con una escalera de modelos desde el conjunto en bruto hasta una regresión logística calibrada sobre el conjunto.

**La verificación es de una sola estación.** La verdad son los radiosondeos IGRA2 de Madrid 08221 (años de test 2023-2026, 2 753 casos con sondeo, 515 sucesos ISSR, tasa base 0.187, 205 bloques de siete días para el bootstrap). Los mapas y las secciones de ruta sobre España son el mismo modelo aplicado en otros sitios, **sin habilidad verificada allí**, y **no se verifica ninguna estela**.

> **Resultado principal (sondeos de Madrid, test 2023-2026):** Brier skill score de la logística del conjunto L1 frente a la climatología **+0.307 [+0.265, +0.347]**; frente a la persistencia +0.309 [+0.267, +0.349]; AUC 0.879. Veredicto de la regla preregistrada: **éxito**.

**Salvedades, por orden de importancia:**

- *El test se abrió dos veces* (la revisión halló defectos de protocolo, no de resultados: cortes en el momento de emisión, estado de la persistencia y procedencia; [`docs/contrails.md`](docs/contrails.md) sección 11), con las mismas decisiones congeladas. El resultado principal de la primera pasada es el mismo hasta el tercer decimal (+0.307 [+0.265, +0.347]). Además, la referencia de persistencia P se volvió a puntuar una vez tras una segunda revisión, sin reajustar ningún modelo: la segunda pasada ya no es una primera apertura.
- *El GEFS en bruto no sirve para esto:* el conjunto crudo es peor que la climatología (BSS -0.164 [-0.209, -0.115]), porque casi nunca sobresatura; toda la habilidad viene de calibrarlo. Y la climatología y la persistencia no se distinguen entre sí (P frente a C -0.004 [-0.017, +0.009]).
- *La verdad es débil:* la humedad del sondeo se reconstruye a partir de la depresión del punto de rocío, con un código grueso y un sensor mal documentado, y se compara un punto de globo con una celda de 0.5 grados. Es habilidad frente a un radiosondeo, no frente a estelas observadas.
- *El nivel entregado (L1) se eligió en 2022;* en el test L4 es algo mejor (+0.315).

![Resultado principal de la fase 6: fiabilidad de P(ISSR) antes y después de la corrección, y un mapa de pronóstico a FL340](docs/img/phase6_headline.png)

**Paso 2: la humedad in situ de IAGOS como segunda verdad.** El mismo modelo del paso 1, congelado, se puntúa contra la humedad medida por aviones comerciales (IAGOS) en tramos de crucero de unos 55 km sobre Iberia y el corredor de Canarias, 2022-2024: 1 063 tramos, 203 sucesos ISSR en 33 días con suceso, 64 bloques de siete días.

> **Resultado principal (tramos IAGOS, paso 2):** Brier skill score del L1 congelado frente a la climatología **+0.475 [+0.376, +0.552]**; el GEFS en bruto da -0.182 [-0.307, -0.012]; diferencia pareada de Brier L1 - análisis ERA5 (una referencia que conoce el estado en el momento válido, no un pronóstico) **-0.068 [-0.113, -0.030]**.

**Salvedades del paso 2, por orden de importancia:**

- *El test de 2024 se abrió tres veces* (la primera pasada no es válida: un error de fuga dejó que el modelo leyera la observación; [`docs/contrails_iagos.md`](docs/contrails_iagos.md) sección 6), y el test de 2024 de la escalera incluye 801 tramos cuya humedad ya habían leído las dos primeras aperturas.
- *Entrenar con IAGOS no superó con claridad al modelo congelado.* En el test de 2024 L2_JOINT tiene un Brier puntual algo mejor que el L1 congelado (0.0941 frente a 0.0952), pero la diferencia es incierta (-0.0012 [-0.0043, +0.0019]); el nivel elegido en validación, L1_JOINT, es peor que el L1 congelado (+0.0060 [+0.0012, +0.0111]).
- *Etiquetas leídas sin puntuarse.* El código de la tercera apertura leyó 3 279 tramos de Francia de 2024 (zona solo de entrenamiento en el año de test) y 743 tramos sin resúmenes GEFS; ninguno entró en un ajuste, una selección ni una puntuación. El código se endureció después de la apertura y no se volvió a ejecutar sobre etiquetas IAGOS.
- *IAGOS mide humedad, no estelas,* y la muestra está concentrada: 801 de los 1 063 tramos son de 2024, solo hay 33 días con suceso y casi todos los tramos verifican a las 12 UTC.

![Paso 2 de la fase 6: fiabilidad en los tramos IAGOS y habilidad por subconjuntos](docs/img/phase6_iagos_headline.png)

**Paso 3: exposición modelada del tráfico (OpenSky).** *Modelled exposure, not observed contrails* (exposición modelada, no estelas observadas). El L1 congelado del paso 1 se aplica sobre la caja ibérica (35-44.5 N, 10 O-4.5 E; 300, 250 y 200 hPa) en 36 horas válidas a las 12 UTC elegidas con una regla que solo mira los pronósticos, y se cruza con el tráfico de crucero de OpenSky (7.97 millones de km volados). Es descriptivo: sin puntuación, sin veredicto, sin verificación.

> **Resultado (36 horas, porcentajes ponderados por kilómetros volados; exposición modelada, no estelas observadas):** 15.7 % [8.8, 24.0] de los kilómetros se volaron donde la P(ISSR) pronosticada era 0.5 o más, y 43 % [30, 64] de esos kilómetros habrían estado en una clase inferior a un nivel del modelo de distancia (50 hPa, unos 1.8 km). Los porcentajes se ponderan por kilómetros volados, no por vuelos ni por horas; los intervalos son un bootstrap sobre las horas.

**Limitaciones del paso 3, tal cual:**

- 36 horas a las 12 UTC no son una climatología: los porcentajes no son los de todo el tráfico de 2023-2026.
- El nivel adyacente está a 50 hPa (unos 1.8 km), más que un cambio de nivel habitual. No hay condición de Schmidt-Appleman (así que no hay formación) ni recomendación de evitar nada: se ignoran el control de tráfico, el combustible, los sectores y el tiempo.
- La cobertura ADS-B depende de los receptores: faltan las aeronaves sin ADS-B Out y hay huecos en los bordes y sobre el mar.

![Paso 3 de la fase 6: kilómetros por nivel y clase de P(ISSR), y kilómetros evitables (exposición modelada, no estelas observadas)](docs/img/phase6_opensky_exposure.png)

Detalles, limitaciones y reproducción: [`docs/contrails.md`](docs/contrails.md) (paso 1), [`docs/contrails_iagos.md`](docs/contrails_iagos.md) (paso 2) y [`docs/contrails_opensky.md`](docs/contrails_opensky.md) (paso 3).
<!-- END phase6 -->

## Qué aportan los nuevos aeropuertos españoles (test cerrado 2025+)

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
- *La regla congelada sirve A0 en GCLP y GCXO (viento), donde A0 es demostrablemente peor que la climatología.* Es una consecuencia de la regla, que no se cambia tras abrir el test. Lo que enseña el panel es una decisión aparte (2-12-2026, ya conocido el test): en todos los aeropuertos la probabilidad mostrada es siempre la del modelo más reciente B (sin selector de modelo), y B conserva el sello que ganó en su propio test («mejora no demostrada en este aeropuerto» donde B - C no está demostrado); la comparación con el modelo anterior A0 y con la climatología C es solo de referencia, en la pantalla «Rendimiento del modelo». Su primera versión (E-3, post-hoc: climatología por defecto en esos dos aeropuertos, rotulada «el modelo anterior no tiene habilidad aquí», con un interruptor al modelo nuevo, rotulado «mejora no demostrada en este aeropuerto») quedó superada el mismo día. La ventana prospectiva de 2027 decide si B pasa a ser el modelo servido.
- Se sirve B en LEPA, LEZL, LEBB (viento) y en GCXO (niebla); A0 en el resto.

Tabla completa por aeropuerto, resto de limitaciones (lista que no es el top 12, AIP de 2026 aplicado hacia atrás, latencia de METAR asumida, dependencia de la ráfaga IFS, intento de apertura anulado antes del sellado) y desviaciones: [`docs/airports_results.md`](docs/airports_results.md); diseño: [`docs/airports_protocol.md`](docs/airports_protocol.md).
<!-- END airports -->

## Qué aporta la fase 7: el panel de 72 horas

<!-- BEGIN panel -->
Una página estática e interactiva que se regenera cada día tras la captura prospectiva y se abre desde disco, sin servidor: los pronósticos de 12 aeropuertos españoles y los peligros en altura sobre España para las próximas 72 horas. Siete pantallas: **Resumen** (mapa grande con las capas en crucero y una tabla de semáforo), **Aeropuerto** (pistas del AIP sobre la ortofoto PNOA, viento vivo y el sello de la celda), **En ruta** (engelamiento, turbulencia y estelas por nivel de vuelo), **Ruta** (corte vertical con el terreno y tira por fases de vuelo), **Histórico** (pronóstico frente al METAR), **Marcador** (provisional) y **Rendimiento del modelo** (habilidad, calibración y todo el protocolo). Inglés por defecto, español con un interruptor.

![Pantalla Resumen del panel](docs/img/phase7_panel_summary.png)

![Pantalla de aeropuerto, viento en LEBL, sobre la ortofoto PNOA](docs/img/phase7_panel_airport_lebl.png)

![Pantalla Ruta, LEMD a GCLP, con el corte vertical y su terreno](docs/img/phase7_panel_route_lemd_gclp.png)

![Pantalla En ruta, turbulencia en FL300](docs/img/phase7_panel_enroute_turbulence.png)

**Qué muestra.** La probabilidad es siempre la del modelo final, sin selector de modelo (por defecto `latest_model` de `awr/panel/data/posthoc.json`, decisión del 2-12-2026; las claves antiguas `m=` y `f=` de la dirección de la página se ignoran). Es el modelo final en 22 de las 23 celdas (12 de viento, 11 de niebla): B en los diez aeropuertos añadidos tras la fase 1, el modelo de la fase 2 ya servido para el viento de LEMD y LEMG, B bajo E-6 para la niebla de LEMG y V800 en la noche N1 con B para la niebla de LEMD. E-3 (climatología por defecto en GCLP y GCXO) queda superada. La excepción es GCLP (fog), donde se muestra la climatología: el test 2025-26 tuvo 0 eventos de niebla allí en 698 noches, así que no se puede juzgar la habilidad («no evaluable», no habilidad). Cada celda conserva su propio sello; sellos del modelo mostrado, de `results/phase7/panel/switch.json`:

| Sello | Celdas |
|---|---|
| demostrado | 6 |
| procedimiento verificado | 2 |
| no demostrado | 4 |
| sin evidencia propia | 2 |
| n/r | 8 |
| climatología | 1 |

Los colores del semáforo son umbrales de presentación sin autoridad operativa: verde por debajo del 10 %, ámbar del 10 al 40 %, rojo desde el 40 %.

**Rendimiento del modelo.** Descriptivo, calculado después de abrir el test 2025+ (no es un contraste del plan; la verificación confirmatoria es la ventana de 2027): habilidad frente a la climatología, por ventana de plazo (9-24, 27-48 y 51-72 h), curvas de calibración y, en viento, la comparación con el conjunto IFS ENS + GEFS en bruto como «X % menos error». Las comparaciones son solo de referencia y nunca cambian la probabilidad mostrada. En viento el modelo final tiene menos error que el conjunto en bruto en 11 de 12 aeropuertos (intervalo del 95 % por encima de cero en 8), del -0.8 % al 89.3 %. Una celda con menos de 5 eventos en el test dice «no evaluable»: 4 de las 23 celdas de viento y niebla. La niebla no se compara con el conjunto en bruto, que no da probabilidad de visibilidad. Fuentes: `results/phase7/panel/perf_final.json`, `vs_raw.json`, `results/phase7/descriptive_final/` y `results/phase7/descriptive_raw_ens/`.

**Límites.** La altura solo cubre de 24 a 48 h (L48) por el tiempo de descarga; el viento en altura solo existe desde FL240; el corte vertical es un perfil típico sobre un círculo máximo, no un plan de vuelo (su terreno es la celda más alta de ETOPO 2022 de cada recuadro de 0.05 grados); el engelamiento y la turbulencia están verificados solo en EE. UU. y las estelas son una exposición modelada; el viento en nudos es de miembros sin corregir; el marcador es provisional, no confirmatorio. No es un servicio de meteorología aeronáutica.

De dónde sale cada número, cómo se ejecuta (`scripts/phase7_panel.py daily/build/check/zip`; `report` escribe `<root>/build_report.json`; `scripts/phase7_panel_terrain.py` descarga el terreno) y las licencias (PNOA del IGN, CC BY 4.0; ETOPO 2022 de NOAA NCEI, dominio público; OpenFreeMap, OpenMapTiles y OpenStreetMap; Natural Earth; MapLibre; GSAP; Geist): [`docs/panel.md`](docs/panel.md) (en inglés).
<!-- END panel -->

## Captura del TAF oficial (enmienda E-7)

<!-- BEGIN taf -->
Desde el 2-12-2026 se captura cada hora el TAF oficial de los 12 aeropuertos desde la API pública del Aviation Weather Center de NOAA (`awr/taf_capture.py`, `scripts/taf_capture.py`, plantilla de launchd `scripts/launchd/com.francisco.awr-taf.plist`), tal como llega, para poder comparar después el modelo con lo que emitieron los predictores. El protocolo de comparación se fijó el 2-12-2026, antes de cualquier comparación: [`docs/taf_comparison_protocol.md`](docs/taf_comparison_protocol.md) (en inglés), SHA-256 `24fe1fd3173eee62be4201858b5218cdd12a415cd4eb02ac2efd875c9dcd1a51`, con sello de tiempo RFC 3161 (freetsa.org) el mismo día. La captura sigue hasta el 2028-03-31; la comparación se abre en 2027 (la niebla, no antes del 2028-04-03). Todavía no se ha comparado nada.
<!-- END taf -->

## Lo que viene

<!-- BEGIN next -->
La fase 8 está planificada, no construida: nowcasting de 0 a 6 horas, para viento y niebla, de hora en hora de +1 a +6 h y actualizado cada 30 minutos, a partir de METAR y satélite (radar si resulta viable).
<!-- END next -->

## Datos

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

Atribución exacta de cada fuente: [`docs/DATA_LICENSES.md`](docs/DATA_LICENSES.md). La auditoría de datos
de la fase 0 (qué existe y qué no): [`docs/data_sources.md`](docs/data_sources.md).

## Alcance

| # | Peligro | Dónde | Verdad de verificación |
|---|---|---|---|
| 1 | Viento cruzado y criterio de viento de configuración de pista | LEMD, LEMG | METAR |
| 2 | Baja visibilidad y niebla (LVP, CAT II/III) | LEMD, LEMG | visibilidad METAR y RVR |
| 3 | Turbulencia en aire claro | en ruta, por nivel de vuelo | PIREP (el archivo público cubre solo EE. UU.) |
| 4 | Engelamiento en vuelo | en ruta, por nivel de vuelo | PIREP (EE. UU.) |
| 5 | Estelas de condensación persistentes | en ruta, por nivel de vuelo | radiosondeos / conjuntos de datos satelitales de estelas |

## Cómo ejecutarlo

```bash
python3.12 -m venv ~/.venvs/awr                                        # entorno fuera del repositorio
~/.venvs/awr/bin/pip install -r requirements.txt
~/.venvs/awr/bin/python -m pytest -q                                   # tests unitarios
~/.venvs/awr/bin/python scripts/phase1_crosswind.py                    # fase 1 de principio a fin
~/.venvs/awr/bin/python scripts/phase1_crosswind.py --check-manifest   # ¿entradas idénticas a la pasada publicada?
~/.venvs/awr/bin/python scripts/render_readme.py --check               # ¿números de esta página al día?
~/.venvs/awr/bin/python scripts/phase3_figures.py --final              # figuras de la fase 3 a partir de los resultados guardados
~/.venvs/awr/bin/python scripts/phase4_icing.py --figures              # figuras de la fase 4 a partir de los resultados guardados
~/.venvs/awr/bin/python scripts/phase5_turbulence.py --figures         # figuras de la fase 5 a partir de los resultados guardados
~/.venvs/awr/bin/python scripts/phase6_contrails.py --figures          # figuras de la fase 6 a partir de los resultados guardados
~/.venvs/awr/bin/python scripts/phase6_iagos.py rescore --note "..."     # tablas del paso 2 de la fase 6 desde entradas guardadas (la apertura está cerrada)
~/.venvs/awr/bin/python scripts/phase7_panel.py daily                  # fase 7: el panel de 72 horas de hoy (también: build, check, zip)
```

Las entradas (series puntuales del conjunto y METAR) se leen de `AWR_DATA_DIR`, fuera del
repositorio; `results/phase1/input_manifest.json` lista cada archivo de entrada con su SHA-256.

## Stack

Python 3.12 · numpy, pandas, scipy, matplotlib · xarray, Zarr e Icechunk (archivos en la
nube leídos de forma perezosa) · pyarrow · scikit-learn (gradient boosting) y PyTorch, CPU
(redes pequeñas) en el extra opcional `ml`.

---

Desarrollado con la ayuda de herramientas de IA.

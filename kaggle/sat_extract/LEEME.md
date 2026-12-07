# Extracción de satélite 2020-10-15 → 2024-12-31 en Kaggle

Tres kernels privados (`awr-sat-extract-1`, `-2`, `-3`), cada uno con un tercio del periodo. Solo datos hasta 2024.

## Lo que haces tú a mano (la clave no la ve ningún agente)
1. En api.eumetsat.int/api-key copia tu *consumer key* y tu *consumer secret*.
2. Di que se suban los kernels (o súbelos tú, ver abajo). La primera ejecución fallará por falta de secretos: es normal.
3. En kaggle.com abre cada kernel → Edit → *Add-ons → Secrets* → crea `EUMDAC_KEY` y `EUMDAC_SECRET` y márcalos.
4. Comprueba que *Internet* está activado (pide la cuenta verificada por teléfono) y pulsa *Save Version → Save & Run All*.
5. Cada sesión se corta sola a las 11 h. Si el log acaba en `run again` (`TIME UP`, `SLOTS LEFT`, `HUNG`, `STUCK`), hay que lanzar otra
   (ver «Reanudar»), hasta que los tres digan `FINISHED`. Si dice `EXHAUSTED SLOTS LEFT`, avisa.

## Subir
    ~/.venvs/awr/bin/python kaggle/sat_extract/build.py
    kaggle kernels push -p kaggle/sat_extract/build/part1      # y part2, part3

## Reanudar
Cada sesión nueva necesita como entrada la salida de la anterior, y solo esa: en el editor, *Add Input → Your Work →*
el propio kernel, y *Save & Run All*. Por línea de órdenes: `build.py --resume` y `kaggle kernels push` otra vez.
Comprueba en el log que aparece `resuming from`; si no aparece, para la ejecución (empezaría de cero).

Si el log acaba en `CHECKPOINT NOT RESTORED` (estado 125), **no uses la salida de esa ejecución**: puede estar vacía o
a medias. Tampoco `build.py --resume`, que toma la última salida. En el editor vuelve a poner como entrada el último
checkpoint válido (la versión anterior de la salida, la que acabó en `run again`) y *Save & Run All*. Si era la primera
sesión no hay ninguno: arregla el fallo y lánzala sin entrada.

## Recoger
    kaggle kernels output franciscoheras/awr-sat-extract-1 -p <carpeta vacía>   # y 2, 3
    ~/.venvs/awr/bin/python scripts/phase8_sat_extract.py --import <carpeta>/phase8   # una vez por carpeta
Solo entra lo que declara el manifiesto, comprobado por SHA-256.

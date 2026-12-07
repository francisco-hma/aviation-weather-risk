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

## Conexiones
Una conexión por flujo. EUMETSAT admite 15 por usuario: 4 + 4 + 3 de los kernels, 2 del Mac y hasta 2 del
emisor/registrador en directo. El reparto se cambia con `build.py --flows N N N` (partes 1, 2 y 3; como mucho suman 11):
da 3 a la parte a la que menos le quede (la última línea `... slots; ... h left` de cada log). No lances una versión
nueva de un kernel mientras otra suya siga en marcha: sumaría conexiones y partiría de la salida anterior. Ante un 429,
el kernel quita un flujo (4→3→2→1) y no empieza ningún slot hasta que pasa el `Retry-After` (como mucho 10 min; la
sesión siguiente vuelve a empezar con todos). El Mac baja a 1 de golpe, como antes.

## Reanudar
Cada sesión nueva necesita como entrada la salida de la anterior, y solo esa: en el editor, *Add Input → Your Work →*
el propio kernel, y *Save & Run All*. Por línea de órdenes: `build.py --resume` y `kaggle kernels push` otra vez.
Comprueba en el log que aparece `resuming from`; si no aparece, para la ejecución (empezaría de cero).

### Si acaba en `CHECKPOINT NOT RESTORED` (estado 125)
**No uses la salida de esa ejecución**: puede estar vacía o a medias. Tampoco `build.py --resume` ni el propio kernel
como entrada: una ejecución guardada toma su última salida, que es esa. Si era la primera sesión no hay checkpoint:
arregla el fallo y lánzala sin entrada. Si no (el ejemplo es la parte 1):

1. En la web, abre el kernel, elige en el historial de versiones el número de la última buena (la que acabó en
   `run again`) y en *Output* descarga todo. **No lo hagas con `kaggle kernels output .../<versión>`**: el CLI 2.2.4
   acepta el número pero no lo envía y baja la última.
2. Deja en una carpeta vacía `ckpt` solo el árbol `phase8/`, sin cambiar nada dentro. Comprueba antes que el
   `status_part1.txt` descargado no dice `125`.
3. Súbelo como dataset privado (sin `-u`). Sin `-r zip` las carpetas no se suben.

       kaggle datasets init -p ckpt       # edita ckpt/dataset-metadata.json: "title" e "id" (franciscoheras/awr-sat-ckpt-1)
       kaggle datasets create -p ckpt -r zip -t

4. En el editor del kernel quita **todas** las entradas, *Add Input →* ese dataset, fija su versión (*pin*) y
   *Save & Run All*. Lánzalo desde el editor: `build.py` no declara datasets y un `kernels push` lo quitaría.
5. El log debe decir `resuming from ... 'lost': 0}`. Si no aparece `resuming from` o `lost` no es 0, para la ejecución.

Cuando esa sesión acabe bien, las siguientes se reanudan como siempre.

**Sin probar en Kaggle real:** la descarga de una versión anterior desde la web (1), que el dataset se monte
descomprimido y con los `.npz` intactos (3; lo delata el paso 5) y el fijado de versión en el editor (4). En local solo
se ha comprobado que el kernel reanuda desde una carpeta bajo `/kaggle/input` (la busca a cualquier profundidad) y la
sintaxis de las órdenes con la ayuda del CLI 2.2.4.

## Recoger
    kaggle kernels output franciscoheras/awr-sat-extract-1 -p <carpeta vacía>   # y 2, 3
    ~/.venvs/awr/bin/python scripts/phase8_sat_extract.py --import <carpeta>/phase8   # una vez por carpeta
Solo entra lo que declara el manifiesto, comprobado por SHA-256.

## Paridad Kaggle ↔ Mac (protocolo §17)
Un kernel aparte, `awr-sat-parity`, recorta solo los 24 slots fijos del piloto (2023-2024) con el mismo código que la
extracción, `eumdac==4.0.0` y `eccodes` fijado a la versión que usaron las sesiones de extracción (de sus logs). Necesita los mismos secretos que los otros (paso 3).

    ~/.venvs/awr/bin/python kaggle/sat_extract/build.py --parity --sessions <sessions.json>
    kaggle kernels push -p kaggle/sat_extract/build/parity
    kaggle kernels output franciscoheras/awr-sat-parity -p <carpeta vacía>        # el log debe acabar en FINISHED
    ~/.venvs/awr/bin/python scripts/phase8_sat_parity.py --extract <carpeta vacía del Mac>
    ~/.venvs/awr/bin/python scripts/phase8_sat_parity.py --mac <carpeta del Mac> --kaggle <carpeta de Kaggle>

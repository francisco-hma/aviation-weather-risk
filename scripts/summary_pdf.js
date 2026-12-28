/* Turns the project page (?card=print) into the two pages of the PDF. SHOTS (data URLs) comes from scripts/render_summary_pdf.py. */
(() => {
  const $ = (s) => document.querySelector(s), es = document.documentElement.dataset.lang === "es", main = $("main"), T = (en, sp) => (es ? sp : en);
  const page = (...els) => { const d = document.createElement("div"); d.className = "page"; d.append(...els); main.append(d); };
  const c = document.createElement("canvas"); c.width = c.height = 1200; window.AWR_PLANE(c)({ heading: 2.62, roll: -0.2, pitch: 0.05, elev: 0.72 });
  const plane = new Image(); plane.className = "big"; plane.src = c.toDataURL(); $(".hero").append(plane);
  $(".hero .air img").src = SHOTS.photo;
  const how = document.createElement("div"); how.className = "how"; const layers = new Image(); layers.src = SHOTS.layers; how.append(layers, $("#how .steps")); $("#how").append(how); $("#how .stick").remove();
  const panel = document.createElement("section"); panel.innerHTML = `<h2>${T("The panel", "El panel")}</h2><div class="shots"><figure><img src="${SHOTS.summary}"><figcaption>${
    T("The forecast of 18 December 2026. On the right, each airport with a warning and its wind risk hour by hour: Madrid reached 99 % on the 19th. Map: OpenFreeMap, OpenMapTiles, OpenStreetMap.",
      "La previsión del 18 de diciembre de 2026. A la derecha, cada aeropuerto con aviso y su riesgo de viento hora a hora: Madrid llegaba al 99 % el día 19. Mapa: OpenFreeMap, OpenMapTiles, OpenStreetMap.")
  }</figcaption></figure><div class="two"><figure><img src="${SHOTS.airport}"><figcaption>${T("Barajas with the wind across its runways. Aerial photo: PNOA, IGN España, CC BY 4.0.", "Barajas con el viento cruzado en sus pistas. Ortofoto: PNOA, IGN España, CC BY 4.0.")
  }</figcaption></figure><figure><img src="${SHOTS.flight}"><figcaption>${T("Madrid to Gran Canaria seen from the side: contrail conditions (purple), turbulence (orange) and icing (blue).", "De Madrid a Gran Canaria visto de lado: condiciones de estelas (morado), turbulencia (naranja) y hielo (azul).")
  }</figcaption></figure></div></div>`;
  const s = (q) => $(q); page(s(".hero"), s(".figs"), s("#days"), s("#how")); page(panel, s("#results"), s("#limits"), s("#author"));
  return document.querySelectorAll(".page").length;
})()

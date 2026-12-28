"""Write docs/site/summary.{en,es}.pdf: the project on two A4 pages, drawn from the project page and the saved panel, so all of them look the same.

Page 1: the question, three results, two real days and how it works. Page 2: the panel, the charts, what did not work and who made it. The words
and the figures are those of docs/site/index.html and data.js; the pictures are taken here from docs/site/panel and from the sheets of the
page (the maps need network). Needs Google Chrome (see render_panel_tour.py).

    ~/.venvs/awr/bin/python scripts/render_summary_pdf.py
"""
from __future__ import annotations

import base64
import io
import json
import sys
import time
from pathlib import Path

from PIL import Image, ImageEnhance

sys.path.insert(0, str(Path(__file__).resolve().parent))
from render_panel_tour import Chrome  # noqa: E402

HERE = Path(__file__).resolve().parent
SITE = HERE.parent / "docs" / "site"
PANEL = {  # address, window height, seconds, crop (x0, y0, x1, y1), width of the picture
    "summary": ("s=summary&h=36", 860, 9, (20, 214, 1340, 850), 1500), "airport": ("s=airport&ap=LEMD&r=wind&h=36", 860, 8, (33, 338, 773, 630), 760),
    "flight": ("s=flight&from=LEMD&to=GCLP&h=36", 1120, 6, (33, 455, 1327, 1012), 1150)}
FLAT = """(() => { const s = document.createElement('style'); s.textContent = `.sheet, .deck { transition: none !important; } .bar, #fly, .steps, main > section:not(#how) { display: none !important; }
  #how, .stick { height: 760px !important; padding: 0 !important; max-width: none !important; top: 0 !important; } .stick { grid-template-columns: 1fr !important; } .deck { --e: 1 !important; } .sheet[data-step] { opacity: 1 !important; } .sheet[data-step='3'] svg { transform: translateY(-60%); overflow: visible; }`;
  document.head.append(s); document.querySelectorAll('.sheet').forEach((n) => n.classList.remove('off')); return 0; })()"""


def jpeg(im: Image.Image, quality: int = 86) -> str:
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=quality)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def shot(chrome: Chrome, crop, width: int) -> str:
    im = Image.open(io.BytesIO(base64.b64decode(chrome.call("Page.captureScreenshot", {"format": "png"}, session=True)["data"]))).convert("RGB")
    im = im.crop([2 * v for v in crop])
    return jpeg(im.resize((width, round(im.height * width / im.width)), Image.LANCZOS))


def size(chrome: Chrome, w: int, h: int, scale: int) -> None:
    chrome.call("Emulation.setDeviceMetricsOverride", {"width": w, "height": h, "deviceScaleFactor": scale, "mobile": False}, session=True)


def main() -> int:
    # the darker photo of the top as a JPEG (a CSS filter would be kept in the PDF as a large bitmap)
    with Image.open(SITE / "img" / "madrid.jpg") as im:
        photo = jpeg(ImageEnhance.Color(ImageEnhance.Brightness(im.convert("RGB").resize((1250, 1000), Image.LANCZOS)).enhance(0.55)).enhance(0.72), 80)
    chrome = Chrome(1360, 860, gpu=sys.platform == "darwin")
    try:
        for lang in ("en", "es"):
            shots = {"photo": photo}
            for name, (where, h, wait, crop, width) in PANEL.items():
                size(chrome, 1360, h, 2)
                chrome.call("Page.navigate", {"url": "about:blank"}, session=True)
                chrome.call("Page.navigate", {"url": f"{(SITE / 'panel' / 'index.html').as_uri()}#{where}&l={lang}"}, session=True)
                time.sleep(wait)
                chrome.js("document.querySelectorAll('.maplibregl-ctrl-top-left').forEach((n) => n.remove()); 0")
                time.sleep(0.3)
                shots[name] = shot(chrome, crop, width)
            size(chrome, 1000, 800, 2)
            chrome.call("Page.navigate", {"url": f"{(SITE / 'index.html').as_uri()}?lang={lang}"}, session=True)
            time.sleep(2.5)
            chrome.js(FLAT)
            time.sleep(1.5)
            shots["layers"] = shot(chrome, (120, 20, 880, 760), 900)
            size(chrome, 881, 1247, 1)
            chrome.call("Page.navigate", {"url": f"{(SITE / 'index.html').as_uri()}?card=print&lang={lang}"}, session=True)
            time.sleep(2.0)
            css = json.dumps((HERE / "summary_pdf.css").read_text())
            chrome.js(f"(() => {{ const s = document.createElement('style'); s.textContent = {css}; document.head.append(s); return 0; }})()")
            pages = chrome.js(f"const SHOTS = {json.dumps(shots)};\n" + (HERE / "summary_pdf.js").read_text())
            size(chrome, 882, 1247, 1)  # a new width: the charts are drawn again at their size on paper
            time.sleep(1.0)
            over = chrome.js("[...document.querySelectorAll('.page')].map((p) => p.scrollHeight - p.clientHeight).join()")
            assert pages == 2 and over == "0,0", f"{lang}: {pages} pages, overflow {over} px"
            out = SITE / f"summary.{lang}.pdf"
            out.write_bytes(base64.b64decode(chrome.call("Page.printToPDF", {"printBackground": True, "preferCSSPageSize": True, "scale": 0.9}, session=True)["data"]))
            print(f"{out.name}: {out.stat().st_size // 1024} kB")
    finally:
        chrome.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

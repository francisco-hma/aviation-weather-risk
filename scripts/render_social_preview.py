"""Draw docs/img/social_preview.png (1280 x 640: the GitHub social preview and the picture of a shared link) from the project page.

It is the top of ``docs/site/index.html`` with larger words and the airliner in the foreground, so the picture and the page always look the same. The
photo of Barajas keeps its credit. Needs Google Chrome (see render_panel_tour.py).

    ~/.venvs/awr/bin/python scripts/render_social_preview.py
"""
from __future__ import annotations

import base64
import io
import sys
import time
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
from render_panel_tour import Chrome  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
OUTS = (REPO / "docs" / "img" / "social_preview.png", REPO / "docs" / "site" / "img" / "social_preview.png")
SIZE = (1280, 640)
CSS = """.bar, .cta, .lead, .figs, #days, #try, #how, #results, #limits, #author, #fly, .by { display: none !important; }
.hero { min-height: 0 !important; height: 640px !important; padding: 0 !important; } .hero .say { position: absolute !important; left: 60px; top: 74px; max-width: 610px; padding: 0 !important; }
.hero h1 { font-size: 66px !important; line-height: 1.04 !important; } .who { margin-top: 26px; font-size: 27px; line-height: 1.4; color: #c3d0df; } .who b { color: #56b4e9; font-weight: 650; }
.big { position: absolute; z-index: 3; width: 470px; height: 470px; right: 6px; bottom: -42px; } text.xw { display: none; }"""
JS = """(() => { const s = document.createElement('style'); s.textContent = @CSS@; document.head.append(s); window.scrollTo(0, 0);
  const p = document.createElement('p'); p.className = 'who'; p.innerHTML = '<b>Aviation Weather Risk</b><br>12 Spanish airports, 72 hours ahead,<br>checked against what really happened'; document.querySelector('.hero .say').append(p);
  const c = document.createElement('canvas'); c.className = 'big'; c.width = c.height = 940; document.querySelector('.hero').append(c);
  window.AWR_PLANE(c)({ heading: 2.62, roll: -0.2, pitch: 0.05, elev: 0.72 }); return 0; })()"""


def main() -> int:
    chrome = Chrome(*SIZE, gpu=sys.platform == "darwin")
    try:
        chrome.call("Page.navigate", {"url": (REPO / "docs" / "site" / "index.html").as_uri() + "?lang=en"}, session=True)
        time.sleep(3.0)
        chrome.js(JS.replace("@CSS@", repr(CSS.replace("\n", " "))))
        time.sleep(1.5)
        shot = base64.b64decode(chrome.call("Page.captureScreenshot", {"format": "png"}, session=True)["data"])
    finally:
        chrome.close()
    img = Image.open(io.BytesIO(shot)).convert("RGB")
    assert img.size == SIZE, img.size
    for out in OUTS:
        img.quantize(256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.FLOYDSTEINBERG).save(out, optimize=True)
        print("wrote", out.relative_to(REPO), f"{out.stat().st_size / 1000:.0f} kB")
    return 0


if __name__ == "__main__":
    sys.exit(main())

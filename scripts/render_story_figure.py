"""Draw docs/img/results*.png (the results figure of the README) and docs/site/summary.*.pdf (one A4 page) from the landing page.

The two charts of the figure are those of ``docs/site/index.html?card=results``: one drawing for the page and for the README. The numbers
come from docs/site/data.js (``render_readme.story_values``) and are also written into the PNG metadata, so
``render_readme.py --check`` notices a figure that no longer matches results/. Needs Google Chrome (see render_panel_tour.py).

    ~/.venvs/awr/bin/python scripts/render_story_figure.py
"""
from __future__ import annotations

import base64
import io
import json
import sys
import time
from pathlib import Path

from PIL import Image, PngImagePlugin

sys.path.insert(0, str(Path(__file__).resolve().parent))
import render_readme as R  # noqa: E402
from render_panel_tour import Chrome  # noqa: E402

WIDTH = 1180


def main() -> None:
    values = R.story_values(R.load())
    chrome = Chrome(WIDTH, 800)
    try:
        for lang, out in R.STORY_FIGURE.items():
            chrome.call("Emulation.setDeviceMetricsOverride", {"width": WIDTH, "height": 800, "deviceScaleFactor": 1.4,
                                                               "mobile": False}, session=True)
            chrome.call("Page.navigate", {"url": f"{(R.DOCS / 'site' / 'index.html').as_uri()}?card=results&lang={lang}"}, session=True)
            time.sleep(1.5)
            chrome.js("document.fonts.ready.then(() => 1)")
            h = chrome.js("Math.ceil(document.getElementById('results').getBoundingClientRect().bottom)")
            png = chrome.call("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": True, "clip": {
                "x": 0, "y": 0, "width": WIDTH, "height": h, "scale": 1}}, session=True)["data"]
            meta = PngImagePlugin.PngInfo()
            meta.add_text("Description", json.dumps(values, ensure_ascii=True))
            im = Image.open(io.BytesIO(base64.b64decode(png))).convert("RGB")
            im.quantize(256, dither=Image.Dither.NONE).save(out, optimize=True, pnginfo=meta)
            print(f"{out.relative_to(R.REPO)}: {im.width} x {im.height}, {out.stat().st_size // 1024} kB")
            chrome.call("Emulation.setDeviceMetricsOverride", {"width": 882, "height": 1247, "deviceScaleFactor": 1, "mobile": False}, session=True)
            chrome.call("Page.navigate", {"url": f"{(R.DOCS / 'site' / 'index.html').as_uri()}?card=print&lang={lang}"}, session=True)
            time.sleep(1.5)
            pdf = R.DOCS / "site" / f"summary.{lang}.pdf"
            pdf.write_bytes(base64.b64decode(chrome.call("Page.printToPDF", {"printBackground": True, "preferCSSPageSize": True, "scale": 0.9}, session=True)["data"]))
            print(f"{pdf.relative_to(R.REPO)}: {pdf.stat().st_size // 1024} kB")
    finally:
        chrome.close()


if __name__ == "__main__":
    main()

"""Draw docs/img/social_preview.png (1280 x 640, the GitHub social preview) from a frame of docs/img/panel_tour.gif.

The panel frame goes to the right with a drop shadow; the title, one line of description and the tagline go to the left, large
enough to read at 300 px wide. Deterministic: a fixed frame, a system font and no randomness, so the same inputs give the same
PNG. The text is fixed wording, not a result: no figure of results/ appears.

    ~/.venvs/awr/bin/python scripts/render_social_preview.py
"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

REPO = Path(__file__).resolve().parent.parent
GIF = REPO / "docs" / "img" / "panel_tour.gif"
OUT = REPO / "docs" / "img" / "social_preview.png"
FRAME = 5  # the summary screen, whose own caption reads «Summary: 12 airports and the cruise layers over Spain»
SIZE = (1280, 640)
FONT = Path("/System/Library/Fonts/Helvetica.ttc")  # index 0 regular, 1 bold
BG, INK, MUTED, ACCENT = (11, 18, 32), (244, 247, 252), (160, 174, 196), (86, 170, 245)
TITLE = ("Aviation", "Weather Risk")
LINE = "Calibrated aviation-weather risk for 12 Spanish airports"
TAGLINE = "Open research · sealed protocols"
PANEL_W = 680  # the 800 x 480 frame, scaled to 680 x 408


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT), size, index=1 if bold else 0)


def _wrap(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, width: int) -> list[str]:
    lines, cur = [], ""
    for word in text.split():
        trial = f"{cur} {word}".strip()
        if cur and draw.textlength(trial, font=font) > width:
            lines.append(cur)
            cur = word
        else:
            cur = trial
    return lines + [cur]


def render(out: Path = OUT) -> Path:
    with Image.open(GIF) as gif:
        gif.seek(FRAME)
        frame = gif.convert("RGB")
    h = round(frame.height * PANEL_W / frame.width)
    frame = frame.resize((PANEL_W, h), Image.LANCZOS)
    img = Image.new("RGB", SIZE, BG)
    x0, y0 = SIZE[0] - PANEL_W - 36, (SIZE[1] - h) // 2
    shadow = Image.new("RGBA", SIZE, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle((x0, y0 + 14, x0 + PANEL_W, y0 + h + 14), 14, fill=(0, 0, 0, 200))
    img.paste(Image.alpha_composite(img.convert("RGBA"), shadow.filter(ImageFilter.GaussianBlur(18))).convert("RGB"))
    mask = Image.new("L", frame.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, *frame.size), 12, fill=255)
    img.paste(frame, (x0, y0), mask)
    d = ImageDraw.Draw(img)
    left, width = 56, x0 - 56 - 40
    y = 128
    big = _font(72, True)
    for t in TITLE:
        d.text((left, y), t, font=big, fill=INK)
        y += 80
    d.rectangle((left, y + 14, left + 96, y + 20), fill=ACCENT)
    y += 52
    mid = _font(34)
    for t in _wrap(d, LINE, mid, width):
        d.text((left, y), t, font=mid, fill=MUTED)
        y += 44
    d.text((left, SIZE[1] - 96), TAGLINE, font=_font(30, True), fill=ACCENT)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, optimize=False)
    return out


def main() -> int:
    print("wrote", render().relative_to(REPO))
    return 0


if __name__ == "__main__":
    sys.exit(main())

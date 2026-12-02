"""Phase 7 panel, task T9: palette of the "operations room" dark theme, traffic light, risk layers and seal styles.

Everything is plain data plus a few pure colour functions (no third-party dependency), so that the site
generator can write the same values into the CSS, and ``tests/test_panel_palette.py`` can check them:

* **Text contrast** of every declared text/background pair is at least 4.5:1 (WCAG AA); the colours that carry
  meaning without text (traffic light, dashed seal border) are at least 3:1 (WCAG 1.4.11).
* **Colour-vision deficiency.**  :func:`simulate_cvd` applies the Machado, Oliveira and Fernandes (2009)
  matrices (severity 1, linear RGB) and :func:`delta_e2000` measures the difference; the traffic light (and the
  continuous layers) must stay distinguishable for protanopia, deuteranopia and tritanopia.  The traffic light
  never relies on colour alone: it also has a shape and the number (plan 6.2).
* The thresholds of the traffic light are **presentation thresholds without operational authority** (plan 3.1,
  question P3 = A): green below 10 %, amber from 10 % to 40 %, red from 40 %.

Colours: traffic light from the Okabe and Ito palette (bluish green, orange, vermillion); layers from the
cividis scale (Nunez, Anderton and Renslow, 2018), sampled once from matplotlib and written here as data.
"""
from __future__ import annotations

import json
import math

# --------------------------------------------------------------------------------------- thresholds
GREEN_BELOW = 0.10  # p < 10 %  -> green
RED_FROM = 0.40  # p >= 40 % -> red; in between, amber
ZONE_GREEN_BELOW = 0.05  # share of the area with the product >= 0.5 at the worst level (plan 3.1, P8)
ZONE_RED_FROM = 0.25
CLASSES = ("green", "amber", "red", "none")


def semaphore_class(p: float | None) -> str:
    """Class of a probability in [0, 1]; ``none`` when there is no product (``None`` or NaN)."""
    if p is None or (isinstance(p, float) and math.isnan(p)):
        return "none"
    if not 0.0 <= p <= 1.0:
        raise ValueError(f"probability outside [0, 1]: {p!r}")
    if p < GREEN_BELOW:
        return "green"
    if p < RED_FROM:
        return "amber"
    return "red"


def zone_class(share: float | None) -> str:
    """Same three classes for the en-route strip (share of the area, plan 3.1)."""
    if share is None or (isinstance(share, float) and math.isnan(share)):
        return "none"
    if not 0.0 <= share <= 1.0:
        raise ValueError(f"share outside [0, 1]: {share!r}")
    if share < ZONE_GREEN_BELOW:
        return "green"
    if share < ZONE_RED_FROM:
        return "amber"
    return "red"


# --------------------------------------------------------------------------------------- theme tokens
# Almost-black bluish background, panels one step above, light grey text, one accent (plan 6.1).
TOKENS: dict[str, str] = {
    "bg": "#0b1118",
    "panel": "#121a24",
    "panel-2": "#182230",
    "border": "#2a3646",  # decorative separators only
    "border-strong": "#9fb0c3",  # borders that carry meaning (dashed seal border, focus ring)
    "text": "#e6edf3",
    "text-muted": "#9fb0c3",
    "text-dark": "#0b1118",  # text on the coloured fills
    "accent": "#56b4e9",
    "grid": "#2a3646",
}

# Text and background pairs that must reach 4.5:1 (name of the text token, name of the background token).
TEXT_PAIRS: tuple[tuple[str, str], ...] = (
    ("text", "bg"), ("text", "panel"), ("text", "panel-2"),
    ("text-muted", "bg"), ("text-muted", "panel"), ("text-muted", "panel-2"),
    ("accent", "bg"), ("accent", "panel"), ("accent", "panel-2"),
)

# --------------------------------------------------------------------------------------- traffic light
SEMAPHORE: dict[str, dict[str, str]] = {
    "green": {"fill": "#009e73", "shape": "circle"},  # Okabe-Ito bluish green
    "amber": {"fill": "#e69f00", "shape": "triangle"},  # Okabe-Ito orange
    "red": {"fill": "#d55e00", "shape": "square"},  # Okabe-Ito vermillion
    "none": {"fill": "#7d8995", "shape": "dash"},  # no product: neutral grey
}
MIN_DELTA_E_SEMAPHORE = 10.0  # CIEDE2000, between any two classes, in every simulated vision type

# --------------------------------------------------------------------------------------- risk layers
# One sequential, perceptually uniform scale for every probability layer (plan 6.2): cividis between 15 % and
# 100 % of its range, so that the lowest step can still be told apart from the dark base map.  The risk is told
# by the label, not by the hue.
LAYER_STOPS: tuple[str, ...] = (
    "#243c6e", "#444f6c", "#5e626e", "#767676", "#8f8a78", "#a99f73", "#c5b568", "#e2cd54", "#fee838",
)
LAYER_NODATA = "transparent"  # cells without data are never painted
LAYER_MIN_STEP_DELTA_E = 5.0  # CIEDE2000 between neighbouring stops, in every simulated vision type
# Forecast arms in the curves of the airport detail (B is drawn dashed, plan 3.2).
ARM_COLORS: dict[str, str] = {"A0": "#56b4e9", "B": "#f0e442", "C": "#b8c4d0"}
ARM_DASH: dict[str, str] = {"A0": "solid", "B": "dashed", "C": "dotted"}
MIN_DELTA_E_ARMS = 10.0

# --------------------------------------------------------------------------------------- seal styles
# Plan 4.1 and Francisco's answer P7 (2026-12-02): «no demostrado» keeps its full colour, with a thin dashed
# border and the seal; «n/r» is a little dimmed (the fill keeps 75 % of its colour and 25 % goes to the neutral
# grey, so the text keeps its contrast), with its seal.  ``fill_mix`` is the share of the traffic-light colour
# kept; the text colour is chosen for contrast, never dimmed.
SEAL_STYLES: dict[str, dict] = {
    "demonstrated": {"border_style": "solid", "border_width_px": 1, "fill_mix": 1.0, "glyph": "✓"},
    "not_demonstrated": {"border_style": "dashed", "border_width_px": 2, "fill_mix": 1.0, "glyph": "?"},
    "nr": {"border_style": "solid", "border_width_px": 1, "fill_mix": 0.75, "glyph": "–"},
    "worse": {"border_style": "solid", "border_width_px": 1, "fill_mix": 1.0, "glyph": "▼"},
    "sensitivity": {"border_style": "dotted", "border_width_px": 1, "fill_mix": 1.0, "glyph": "~"},
    # «procedimiento verificado» (C0): evidence of the procedure, not of this fit; never to be mistaken for «demostrado».
    "procedure_verified": {"border_style": "double", "border_width_px": 3, "fill_mix": 1.0, "glyph": "≈"},
}
# Modifiers added to the short seal (not to the tile): E-3 "+ post-hoc" and every scoreboard/history figure.
MODIFIER_STYLES: dict[str, dict] = {
    "post_hoc": {"font_style": "normal", "suffix": "+"},
    "provisional": {"font_style": "italic", "suffix": ""},
}
SEAL_IDS = tuple(SEAL_STYLES)
BORDER_TOKEN = "text-dark"  # tile border: dark, so that it reads against every fill (the fill is its gap)


# --------------------------------------------------------------------------------------- colour functions
def hex_to_rgb(color: str) -> tuple[float, float, float]:
    """``#rrggbb`` -> (r, g, b) in [0, 1] (sRGB, non-linear)."""
    h = color.lstrip("#")
    if len(h) != 6:
        raise ValueError(f"expected #rrggbb, got {color!r}")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]


def rgb_to_hex(rgb) -> str:
    return "#" + "".join(f"{round(min(1.0, max(0.0, c)) * 255):02x}" for c in rgb)


def _to_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _to_srgb(c: float) -> float:
    c = min(1.0, max(0.0, c))
    return 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055


def relative_luminance(color: str) -> float:
    r, g, b = (_to_linear(c) for c in hex_to_rgb(color))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(a: str, b: str) -> float:
    """WCAG 2.x contrast ratio between two ``#rrggbb`` colours (1 to 21)."""
    la, lb = relative_luminance(a), relative_luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def mix(color: str, background: str, keep: float) -> str:
    """``keep`` of ``color`` over ``1 - keep`` of ``background`` (in sRGB, as a CSS alpha would do)."""
    if not 0.0 <= keep <= 1.0:
        raise ValueError("keep must be in [0, 1]")
    c, b = hex_to_rgb(color), hex_to_rgb(background)
    return rgb_to_hex(tuple(keep * x + (1 - keep) * y for x, y in zip(c, b)))


# Machado, Oliveira and Fernandes (2009), severity 1.0, applied to linear RGB.
CVD_MATRICES: dict[str, tuple[tuple[float, float, float], ...]] = {
    "protanopia": ((0.152286, 1.052583, -0.204868), (0.114503, 0.786281, 0.099216),
                   (-0.003882, -0.048116, 1.051998)),
    "deuteranopia": ((0.367322, 0.860646, -0.227968), (0.280085, 0.672501, 0.047413),
                     (-0.011820, 0.042940, 0.968881)),
    "tritanopia": ((1.255528, -0.076749, -0.178779), (-0.078411, 0.930809, 0.147602),
                   (0.004733, 0.691367, 0.303900)),
}
VISION_TYPES = ("normal", *CVD_MATRICES)


def simulate_cvd(color: str, kind: str) -> tuple[float, float, float]:
    """The colour as seen with ``kind`` (``normal`` returns it unchanged), as non-linear sRGB in [0, 1]."""
    rgb = hex_to_rgb(color)
    if kind == "normal":
        return rgb
    m = CVD_MATRICES[kind]
    lin = [_to_linear(c) for c in rgb]
    return tuple(_to_srgb(sum(m[i][j] * lin[j] for j in range(3))) for i in range(3))  # type: ignore[return-value]


def to_lab(rgb) -> tuple[float, float, float]:
    """sRGB in [0, 1] -> CIE L*a*b* (D65)."""
    r, g, b = (_to_linear(c) for c in rgb)
    x = 0.4124564 * r + 0.3575761 * g + 0.1804375 * b
    y = 0.2126729 * r + 0.7151522 * g + 0.0721750 * b
    z = 0.0193339 * r + 0.1191920 * g + 0.9503041 * b

    def f(t: float) -> float:
        return t ** (1 / 3) if t > 216 / 24389 else (24389 / 27 * t + 16) / 116

    fx, fy, fz = f(x / 0.95047), f(y), f(z / 1.08883)
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


def delta_e2000(lab1, lab2) -> float:
    """CIEDE2000 colour difference (Sharma, Wu and Dalal, 2005); the test checks two of their data pairs."""
    l1, a1, b1 = lab1
    l2, a2, b2 = lab2
    cbar = (math.hypot(a1, b1) + math.hypot(a2, b2)) / 2
    g = 0.5 * (1 - math.sqrt(cbar ** 7 / (cbar ** 7 + 25 ** 7)))
    a1p, a2p = (1 + g) * a1, (1 + g) * a2
    c1p, c2p = math.hypot(a1p, b1), math.hypot(a2p, b2)

    def hue(b: float, a: float) -> float:
        return math.degrees(math.atan2(b, a)) % 360 if (a or b) else 0.0

    h1, h2 = hue(b1, a1p), hue(b2, a2p)
    dl, dc = l2 - l1, c2p - c1p
    if c1p * c2p == 0:
        dh = 0.0
    else:
        dh = h2 - h1
        dh = dh - 360 if dh > 180 else dh + 360 if dh < -180 else dh
    dh_big = 2 * math.sqrt(c1p * c2p) * math.sin(math.radians(dh / 2))
    lbar, cpbar = (l1 + l2) / 2, (c1p + c2p) / 2
    if c1p * c2p == 0:
        hbar = h1 + h2
    elif abs(h1 - h2) <= 180:
        hbar = (h1 + h2) / 2
    elif h1 + h2 < 360:
        hbar = (h1 + h2 + 360) / 2
    else:
        hbar = (h1 + h2 - 360) / 2
    t = (1 - 0.17 * math.cos(math.radians(hbar - 30)) + 0.24 * math.cos(math.radians(2 * hbar))
         + 0.32 * math.cos(math.radians(3 * hbar + 6)) - 0.20 * math.cos(math.radians(4 * hbar - 63)))
    d_theta = 30 * math.exp(-(((hbar - 275) / 25) ** 2))
    rc = 2 * math.sqrt(cpbar ** 7 / (cpbar ** 7 + 25 ** 7))
    sl = 1 + 0.015 * (lbar - 50) ** 2 / math.sqrt(20 + (lbar - 50) ** 2)
    sc, sh = 1 + 0.045 * cpbar, 1 + 0.015 * cpbar * t
    rt = -math.sin(math.radians(2 * d_theta)) * rc
    return math.sqrt((dl / sl) ** 2 + (dc / sc) ** 2 + (dh_big / sh) ** 2 + rt * (dc / sc) * (dh_big / sh))


def color_difference(a: str, b: str, kind: str = "normal") -> float:
    """CIEDE2000 between two ``#rrggbb`` colours as seen with the vision type ``kind``."""
    return delta_e2000(to_lab(simulate_cvd(a, kind)), to_lab(simulate_cvd(b, kind)))


def min_pairwise_difference(colors: dict[str, str], kind: str) -> tuple[float, tuple[str, str]]:
    """The smallest CIEDE2000 between any two colours of the dict, and the pair that gives it."""
    names = list(colors)
    best = (float("inf"), ("", ""))
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            d = color_difference(colors[a], colors[b], kind)
            if d < best[0]:
                best = (d, (a, b))
    return best


# --------------------------------------------------------------------------------------- derived styles
def layer_color(value: float) -> str:
    """Colour of a layer value in [0, 1] on the cividis steps (linear interpolation in sRGB)."""
    if not 0.0 <= value <= 1.0:
        raise ValueError(f"layer value outside [0, 1]: {value!r}")
    pos = value * (len(LAYER_STOPS) - 1)
    i = min(int(pos), len(LAYER_STOPS) - 2)
    return mix(LAYER_STOPS[i + 1], LAYER_STOPS[i], pos - i)


def best_text_color(fill: str) -> str:
    """Whichever of the dark and the light text colour reads better on ``fill``."""
    dark, light = TOKENS["text-dark"], TOKENS["text"]
    return dark if contrast_ratio(dark, fill) >= contrast_ratio(light, fill) else light


def tile_style(sem_class: str, seal: str) -> dict:
    """Style of a traffic-light tile with its seal: fill, text, border (P7).  Pure function of this module."""
    if sem_class not in SEMAPHORE:
        raise KeyError(sem_class)
    st = SEAL_STYLES[seal]
    fill = mix(SEMAPHORE[sem_class]["fill"], SEMAPHORE["none"]["fill"], st["fill_mix"])
    return {"fill": fill, "text": best_text_color(fill), "border_style": st["border_style"],
            "border_width_px": st["border_width_px"], "border_color": TOKENS[BORDER_TOKEN],
            "glyph": st["glyph"], "shape": SEMAPHORE[sem_class]["shape"]}


def css_variables() -> str:
    """``:root`` block with the theme tokens, the traffic light and the layer steps (for ``app.css``)."""
    lines = [f"  --{k}: {v};" for k, v in TOKENS.items()]
    for k, v in SEMAPHORE.items():
        lines.append(f"  --sem-{k}: {v['fill']};")
        lines.append(f"  --sem-{k}-text: {best_text_color(v['fill'])};")
    lines += [f"  --layer-{i}: {c};" for i, c in enumerate(LAYER_STOPS)]
    lines += [f"  --arm-{k.lower()}: {v};" for k, v in ARM_COLORS.items()]
    return ":root {\n" + "\n".join(lines) + "\n}\n"


def seal_css() -> str:
    """One rule per (traffic-light class, seal): fill, text and border of the tile (``.tile.sem-red.seal-nr``)."""
    rules = []
    for sem in SEMAPHORE:
        for seal in SEAL_STYLES:
            s = tile_style(sem, seal)
            rules.append(
                f".tile.sem-{sem}.seal-{seal.replace('_', '-')} {{ background: {s['fill']}; color: {s['text']}; "
                f"border: {s['border_width_px']}px {s['border_style']} {s['border_color']}; }}"
            )
    rules.append(".seal-mod-provisional { font-style: italic; }")
    return "\n".join(rules) + "\n"


def palette_json() -> str:
    """The palette as JSON for the scripts of the site (deterministic: sorted keys)."""
    tiles = {f"{sem}/{seal}": tile_style(sem, seal) for sem in SEMAPHORE for seal in SEAL_STYLES}
    data = {
        "tokens": TOKENS, "semaphore": SEMAPHORE, "thresholds": {
            "green_below": GREEN_BELOW, "red_from": RED_FROM,
            "zone_green_below": ZONE_GREEN_BELOW, "zone_red_from": ZONE_RED_FROM},
        "layer_stops": list(LAYER_STOPS), "arm_colors": ARM_COLORS, "arm_dash": ARM_DASH,
        "seal_styles": SEAL_STYLES, "modifier_styles": MODIFIER_STYLES, "tiles": tiles,
    }
    return json.dumps(data, sort_keys=True, ensure_ascii=False, indent=1)

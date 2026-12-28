"""Layers of the Madrid scene of the project page: docs/site/img/madrid.jpg (aerial photo) and docs/site/scene.js (runways, the 82 forecasts, the probability).

The page draws the runways and the wind itself, on the photo, from the numbers written here:

* the photo is the PNOA orthophoto (IGN Spain, CC BY 4.0, public tile service) and the runway ends are the coordinates of ``static/runways`` in
  pixels of that photo;
* the 82 forecasts are the members of the pass (51 ECMWF, 31 NOAA) for one hour: direction, gust and crosswind on runway 36L, only forecasts;
* the probability is the one the saved example shows for that hour.

    ~/.venvs/awr/bin/python scripts/render_site_scene.py            # pass of 18 December 2026, +39 h
"""
from __future__ import annotations

import argparse
import io
import json
import math
import ssl
import sys
import urllib.request
from pathlib import Path

import certifi
import numpy as np
import pandas as pd
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from render_panel_tour import DEFAULT_SITE, REPO, SITE_IMG  # noqa: E402

from awr.config import DATA_DIR  # noqa: E402
from awr.panel import schema  # noqa: E402

W, H, PAD, ZOOM, KT = 1500, 1200, 190, 15, 3600 / 1852
PNOA = "https://www.ign.es/wmts/pnoa-ma?request=getTile&layer=OI.OrthoimageCoverage&TileMatrixSet=GoogleMapsCompatible&TileMatrix={z}&TileRow={y}&TileCol={x}&format=image/jpeg"
SITE, MAIN = "LEMD", "36L"


def forecasts(day: str, lead: int, bearing: float, limit: float) -> list[list]:
    """``[direction, gust in kt, crosswind in kt, over the limit]`` of each member, ECMWF first."""
    out = []
    for model, gust, n in (("ifs", "wind_gust_10m", 51), ("gefs", "wind_gust_surface", 31)):
        d = pd.read_parquet(DATA_DIR / "phase7" / "prospective" / "snap" / day / f"members_{model}.parquet",
                            columns=["site", "lead_h", "member", "wind_u_10m", "wind_v_10m", gust])
        d = d[(d["site"] == SITE) & (d["lead_h"] == lead)].sort_values("member")
        assert len(d) == n and d.notna().all().all(), f"{model}: {len(d)} complete members of {n}"
        way = np.degrees(np.arctan2(-d["wind_u_10m"], -d["wind_v_10m"])) % 360
        cross = np.abs(np.sin(np.radians(way - bearing))) * d[gust] * KT
        out += [[round(a), round(g, 1), round(x, 1), bool(x > limit)] for a, g, x in zip(way, d[gust] * KT, cross)]
    return out


def aerial(points: list[tuple[float, float]]) -> tuple[Image.Image, list[list[int]]]:
    """The orthophoto around ``points`` (lon, lat) as a W x H picture and the points in its pixels: Web Mercator tiles of the IGN, joined and scaled."""
    n = 2**ZOOM * 256
    px = [((lon + 180) / 360 * n, (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n) for lon, lat in points]
    xs, ys = [p[0] for p in px], [p[1] for p in px]
    k = min((W - 2 * PAD) / (max(xs) - min(xs)), (H - 2 * PAD) / (max(ys) - min(ys)))  # picture pixels per tile pixel
    x0, y0 = (max(xs) + min(xs)) / 2 - W / 2 / k, (max(ys) + min(ys)) / 2 - H / 2 / k
    cols, rows = range(int(x0 // 256), int((x0 + W / k) // 256) + 1), range(int(y0 // 256), int((y0 + H / k) // 256) + 1)
    sheet = Image.new("RGB", (256 * len(cols), 256 * len(rows)))
    tls = ssl.create_default_context(cafile=certifi.where())
    for i, c in enumerate(cols):
        for j, r in enumerate(rows):
            with urllib.request.urlopen(urllib.request.Request(PNOA.format(z=ZOOM, x=c, y=r), headers={"User-Agent": "Mozilla/5.0"}), timeout=60, context=tls) as f:
                sheet.paste(Image.open(io.BytesIO(f.read())).convert("RGB"), (256 * i, 256 * j))
    box = (x0 - 256 * cols[0], y0 - 256 * rows[0], x0 - 256 * cols[0] + W / k, y0 - 256 * rows[0] + H / k)
    return sheet.resize((W, H), Image.LANCZOS, box=box), [[round((x - x0) * k), round((y - y0) * k)] for x, y in px]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--day", default="20261218")
    ap.add_argument("--lead", type=int, default=39)
    a = ap.parse_args(argv)
    data = DEFAULT_SITE.parent / "data"
    read = lambda rel: schema.from_js((data / rel).read_text(encoding="utf-8"))[1]  # noqa: E731
    ends = read("static/runways.js")["airports"][SITE]["ends"]
    surface = read(f"days/{a.day}/surface.js")
    wind = surface["airports"][SITE]["wind"]
    limit = wind["members"]["day_peak"][0]["limit_kt"]
    k = surface["leads"].index(a.lead)

    photo, xy = aerial([(e["lon"], e["lat"]) for e in ends])
    photo.save(SITE_IMG / "madrid.jpg", quality=76, optimize=True, progressive=True)

    at = {e["d"]: p for e, p in zip(ends, xy)}
    pairs = [(x, y) for x in at for y in at if int(x[:2]) + 18 == int(y[:2]) and {"L": "R", "R": "L"}[x[2]] == y[2]]
    brg = next(e["brg"] for e in ends if e["d"] == MAIN)
    valid = pd.Timestamp(surface["init_time"]) + pd.Timedelta(hours=a.lead)
    members = forecasts(a.day, a.lead, brg, limit)
    scene = {"w": W, "h": H, "valid": valid.strftime("%Y-%m-%dT%H:%MZ"), "limit_kt": limit, "main": MAIN, "p": round(wind["p"]["B"][k], 3),
             "cross_kt": round(float(np.median([m[2] for m in members]))), "over": sum(m[3] for m in members),
             "runways": [[*at[x], *at[y], x, y] for x, y in pairs], "members": members}
    assert len(members) == 82 and len(pairs) == 4 and math.isfinite(scene["p"])
    (REPO / "docs" / "site" / "scene.js").write_text("/* Written by scripts/render_site_scene.py. Do not edit. */\nwindow.AWR_SCENE = " + json.dumps(scene, separators=(",", ":")) + ";\n", encoding="utf-8")
    print({k: v for k, v in scene.items() if k != "members"}, f"madrid.jpg {(SITE_IMG / 'madrid.jpg').stat().st_size / 1e3:.0f} kB")
    return 0


if __name__ == "__main__":
    sys.exit(main())

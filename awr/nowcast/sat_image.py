"""The satellite images of the «Next 6 h» tab (plan 8.2, P7 = EUMETView): view only, never an input of the model.

Two crops of the MSG SEVIRI IR 10.8 µm layer of the public EUMETView WMS (no key), under the coastline and borders of
the same server (Natural Earth, public domain), with the airports, the end of the scan and the credit painted on them
(EUMETSAT, CC BY 4.0).  The step after the publication of the panel data runs this module as a child process
(``scripts/phase8_emit.py``), which prints one line of JSON: ``{"status", "error"}``.  The URL and every parameter but the time are constants of this file.
"""
from __future__ import annotations

import argparse
import io
import json
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

import pandas as pd
import requests
from PIL import Image, ImageDraw, ImageFont

from awr.nowcast import panel_data
from awr.nowcast.sat_latency import SCAN
from awr.nowcast.tramo import utc
from awr.panel import inputs, schema
from awr.panel.upper_site import ZONE_BOXES

URL = "https://view.eumetsat.int/geoserver/wms"
# IR 10.8 (day and night alike; its times are the nominal ones of the 15 min repeat cycle), then the lines over it
LAYERS = "msg_fes:ir108,backgrounds:ne_10m_coastline,backgrounds:ne_boundary_lines_land"
STYLES = ",whitelines,whitelines"
SIZES = {"iberia_baleares": (800, 680), "canarias": (800, 455)}  # about the shape of each box on the ground
SOURCE = "eumetview"
MAX_BYTES = 2_000_000
TIMEOUT_S = (5, 10)  # connect, read; the script bounds the whole step
LAT_SAT = pd.Timedelta(minutes=20)  # amendment A1.1
MARKER = (255, 196, 0)


class ImageError(RuntimeError):
    """No image can be made of what the server answered."""


def _get(url: str, params: dict) -> tuple[int, str, bytes]:
    with requests.get(url, params=params, timeout=TIMEOUT_S, stream=True, allow_redirects=False) as response:
        data = bytearray()
        for chunk in response.iter_content(65_536):
            data += chunk
            if len(data) > MAX_BYTES:
                break
        return response.status_code, response.headers.get("Content-Type", ""), bytes(data)


def scan_end(airports: dict, t_cut: pd.Timestamp) -> pd.Timestamp:
    """The end of the scan to show: the last one the model read (``airports`` of the inputs), or, in an emission
    without satellite, the last one it could have read."""
    used = [utc(a["certificate"]["sat_slot_end"]) for a in airports.values() if a["certificate"]["sat_slot_end"]]
    if used:
        return max(used)
    return (utc(t_cut) - LAT_SAT - SCAN).floor("15min") + SCAN


def _open(status: int, kind: str, data: bytes, size: tuple[int, int]) -> Image.Image:
    if status != 200 or kind.split(";")[0].strip() != "image/png":
        raise ImageError(f"answered {status} {kind[:60]!r}")
    if len(data) > MAX_BYTES:
        raise ImageError(f"over {MAX_BYTES} bytes")
    try:
        image = Image.open(io.BytesIO(data), formats=["PNG"])
        if image.size != size:  # before decoding
            raise ImageError(f"{image.size[0]}x{image.size[1]} instead of {size[0]}x{size[1]}")
        return image.convert("RGB")
    except (OSError, SyntaxError, ValueError) as error:
        raise ImageError(f"not a whole PNG: {error}") from error


def _paint(image: Image.Image, zone: str, end: pd.Timestamp) -> bytes:
    south, north, west, east = ZONE_BOXES[zone]
    width, height = image.size
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=14)
    outline = {"stroke_width": 2, "stroke_fill": (0, 0, 0)}
    for icao, (lat, lon) in inputs.airport_coordinates().items():
        if (icao in schema.CANARY_AIRPORTS) != (zone == "canarias"):
            continue
        x, y = round((lon - west) / (east - west) * width), round((north - lat) / (north - south) * height)
        draw.ellipse((x - 5, y - 5, x + 5, y + 5), fill=MARKER, outline=(0, 0, 0))
        draw.text((x + 8, y), icao, font=font, fill=(255, 255, 255), anchor="lm", **outline)
    draw.rectangle((0, height - 20, width, height), fill=(0, 0, 0))
    draw.text((6, height - 10), f"{end:%Y-%m-%d %H:%M} UTC (end of scan) · MSG IR 10.8 · EUMETSAT {end:%Y}, modified "
              "(airports added) · CC BY 4.0 · Natural Earth", font=font, fill=(255, 255, 255), anchor="lm")
    out = io.BytesIO()
    image.save(out, "PNG", optimize=False)
    return out.getvalue()


def fetch(zone: str, end: pd.Timestamp, *, get: Callable | None = None) -> bytes:
    """The painted PNG of ``zone`` for the scan that ends at ``end``."""
    end = utc(end)
    south, north, west, east = ZONE_BOXES[zone]
    width, height = SIZES[zone]
    params = {"SERVICE": "WMS", "VERSION": "1.3.0", "REQUEST": "GetMap", "LAYERS": LAYERS, "STYLES": STYLES,
              "CRS": "CRS:84", "BBOX": f"{west},{south},{east},{north}", "WIDTH": str(width), "HEIGHT": str(height),
              "FORMAT": "image/png", "TIME": f"{(end - SCAN).round('15min'):%Y-%m-%dT%H:%M:%SZ}"}
    return _paint(_open(*(get or _get)(URL, params), (width, height)), zone, end)


def add_images(repo: Path, root: Path, *, now: pd.Timestamp, get: Callable | None = None) -> tuple[str, str | None]:
    """Fetch the images of the last emission of ``repo`` and publish them under ``root``: ``(status of the
    publication, what failed)``.  A zone that fails is left out; :class:`ImageError` if none is obtained."""
    repo = Path(repo)
    manifests = panel_data._manifests(repo)
    if not manifests:
        return "empty", None
    manifest = json.loads(manifests[-1].read_bytes())
    frozen = json.loads((repo / "inputs" / manifests[-1].relative_to(repo / "manifest")).read_bytes())
    end = scan_end(frozen["airports"], manifest["t_cut"])
    images, failed = [], []
    for zone in schema.ZONES:
        try:
            images.append(panel_data.Image(zone, end, fetch(zone, end, get=get), SOURCE))
        except Exception as error:  # noqa: BLE001 - the other zone is still worth showing
            failed.append(f"{zone}: {type(error).__name__}: {error}")
    error = "; ".join(failed) or None
    if not images:
        raise ImageError(error)
    return panel_data.publish_after(repo, root, now=now, images=images).status, error


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Add the satellite images to the panel data.")
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--now", required=True)
    args = parser.parse_args(argv)
    try:
        status, error = add_images(args.repo, args.root, now=utc(args.now))
    except Exception as failure:  # noqa: BLE001 - for the caller to record
        status, error = None, f"{type(failure).__name__}: {failure}"
    print(json.dumps({"status": status, "error": error}))
    return 0


if __name__ == "__main__":
    sys.exit(main())

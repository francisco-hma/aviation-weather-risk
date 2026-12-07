"""The satellite images of the «Next 6 h» tab (plan 8.2, P7 = EUMETView).  No network: every response is simulated.

The step of the emission script is tested in ``test_nowcast_live.py``.
"""
import io
import json

import pandas as pd
import pytest
import test_nowcast_panel as np_
from PIL import Image

from awr.nowcast import panel_data, sat_image
from awr.nowcast.tramo import utc
from awr.panel import i18n

END = utc("2027-01-12 09:12:30")  # end of the scan whose nominal time is 09:00


def png(width, height, colour=(0, 0, 0), kind="PNG"):
    out = io.BytesIO()
    Image.new("RGB", (width, height), colour).save(out, kind)
    return out.getvalue()


def wms(calls=None):
    def get(url, params):
        if calls is not None:
            calls.append((url, params))
        return 200, "image/png", png(int(params["WIDTH"]), int(params["HEIGHT"]))

    return get


def test_the_request_is_fixed_but_for_the_nominal_time_of_the_scan():
    calls = []
    for zone in ("iberia_baleares", "canarias"):
        sat_image.fetch(zone, END, get=wms(calls))
    (url, iberia), (_, canarias) = calls
    assert url == "https://view.eumetsat.int/geoserver/wms"
    assert iberia == {"SERVICE": "WMS", "VERSION": "1.3.0", "REQUEST": "GetMap",
                      "LAYERS": "msg_fes:ir108,backgrounds:ne_10m_coastline,backgrounds:ne_boundary_lines_land",
                      "STYLES": ",whitelines,whitelines", "CRS": "CRS:84", "BBOX": "-10.0,35.0,4.5,44.5",
                      "WIDTH": "800", "HEIGHT": "680", "FORMAT": "image/png", "TIME": "2027-01-12T09:00:00Z"}
    assert canarias["BBOX"] == "-19.0,27.0,-13.0,30.0" and (canarias["WIDTH"], canarias["HEIGHT"]) == ("800", "455")


@pytest.mark.parametrize("zone, icao, x, y", [
    ("iberia_baleares", "LEMD", 355, 288),  # 40.472 N 3.563 W
    ("canarias", "GCLP", 482, 314),  # 27.932 N 15.387 W
])
def test_the_airports_are_marked_where_they_are(zone, icao, x, y):
    image = Image.open(io.BytesIO(sat_image.fetch(zone, END, get=wms()))).convert("RGB")
    assert image.getpixel((x, y)) == sat_image.MARKER
    assert image.getpixel((x, y + 25)) == (0, 0, 0)


def test_the_slot_and_the_credit_are_written_on_the_image():
    one = Image.open(io.BytesIO(sat_image.fetch("canarias", END, get=wms()))).convert("RGB")
    other = Image.open(io.BytesIO(sat_image.fetch("canarias", END + pd.Timedelta(minutes=30), get=wms()))).convert("RGB")
    band = (0, one.height - 20, one.width, one.height)
    assert one.crop(band).getbbox() is not None and one.crop(band).tobytes() != other.crop(band).tobytes()


@pytest.mark.parametrize("answer", [
    lambda w, h: (500, "image/png", png(w, h)),
    lambda w, h: (302, "image/png", png(w, h)),
    lambda w, h: (200, "text/xml", b"<ServiceExceptionReport/>"),
    lambda w, h: (200, "text/html", png(w, h)),
    lambda w, h: (200, "image/png", b"<html>"),
    lambda w, h: (200, "image/png", png(w, h)[:60]),
    lambda w, h: (200, "image/png", png(w, h, kind="JPEG")),
    lambda w, h: (200, "image/png", png(w + 1, h)),
    lambda w, h: (200, "image/png", png(w, h) + b"\0" * sat_image.MAX_BYTES),
], ids=["error", "redirect", "xml", "type", "not_png", "truncated", "jpeg", "size", "too_big"])
def test_an_answer_that_is_not_the_png_asked_for_is_not_saved(tmp_path, answer):
    repo = np_.emit(tmp_path, np_.T0)

    def get(url, params):
        return answer(int(params["WIDTH"]), int(params["HEIGHT"]))

    with pytest.raises(sat_image.ImageError):
        sat_image.add_images(repo, tmp_path / "panel", now=np_.NOW, get=get)
    assert not list((tmp_path / "panel").rglob("*.png"))


def test_the_download_stops_past_the_largest_image(monkeypatch):
    read = []

    class Response:
        status_code, headers = 200, {"Content-Type": "image/png"}

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def iter_content(self, size):
            while True:  # endless
                read.append(size)
                yield b"\0" * size

    def get(url, **kwargs):
        assert kwargs["allow_redirects"] is False and kwargs["stream"] and kwargs["timeout"]
        return Response()

    monkeypatch.setattr(sat_image.requests, "get", get)
    status, _, data = sat_image._get(sat_image.URL, {})
    assert status == 200 and sat_image.MAX_BYTES < len(data) <= sat_image.MAX_BYTES + read[0]


def test_the_images_of_the_emission_reach_latest_js_and_are_kept_12_h(tmp_path):
    repo, root = np_.emit(tmp_path, np_.T0), tmp_path / "panel"
    calls = []
    assert sat_image.add_images(repo, root, now=np_.NOW, get=wms(calls)) == ("published", None)
    shown = np_.latest(root)["images"]
    assert [i["zone"] for i in shown] == ["canarias", "iberia_baleares"]
    assert {i["source"] for i in shown} == {"eumetview"}
    for item in shown:
        assert (root / "site" / item["file"]).is_file()
        end = utc(item["slot_end"])
        assert end <= np_.T0 - pd.Timedelta(minutes=20) and end.minute in (12, 42)  # a scan the emission could read
    assert not list(root.rglob(".*.tmp"))
    panel_data.publish(repo, root, now=np_.NOW + pd.Timedelta(hours=13))
    assert not list((root / "site/data/nowcast/sat").glob("*.png")) and np_.latest(root)["images"] == []


def test_one_zone_that_fails_does_not_lose_the_other(tmp_path):
    repo, root = np_.emit(tmp_path, np_.T0), tmp_path / "panel"

    def get(url, params):
        if params["BBOX"].startswith("-19"):
            raise TimeoutError("slow")
        return wms()(url, params)

    status, error = sat_image.add_images(repo, root, now=np_.NOW, get=get)
    assert status == "published" and error == "canarias: TimeoutError: slow"
    assert [i["zone"] for i in np_.latest(root)["images"]] == ["iberia_baleares"]


def test_the_child_process_answers_one_line_whatever_happens(tmp_path, monkeypatch, capsys):
    repo = np_.emit(tmp_path, np_.T0)
    argv = ["--repo", str(repo), "--root", str(tmp_path / "panel"), "--now", np_.NOW.isoformat()]
    monkeypatch.setattr(sat_image, "_get", wms())
    assert sat_image.main(argv) == 0
    assert json.loads(capsys.readouterr().out) == {"status": "published", "error": None}

    def down(url, params):
        raise ConnectionError("down")

    monkeypatch.setattr(sat_image, "_get", down)
    assert sat_image.main(argv) == 0
    answer = json.loads(capsys.readouterr().out)
    assert answer["status"] is None and answer["error"].startswith("ImageError")


def test_the_scan_is_that_of_the_model_or_else_the_last_one_it_could_have_read():
    cut = utc("2027-01-12 09:12")
    used = {"a": {"certificate": {"sat_slot_end": "2027-01-12T08:12:30+00:00"}},
            "b": {"certificate": {"sat_slot_end": None}}}
    assert sat_image.scan_end(used, cut) == utc("2027-01-12 08:12:30")
    none = {"a": {"certificate": {"sat_slot_end": None}}}
    assert sat_image.scan_end(none, cut) == utc("2027-01-12 08:42:30")  # nominal 08:30, 20 min before the cut


def test_the_labels_of_the_images_are_in_both_languages():
    en, es = i18n.load("en"), i18n.load("es")
    assert en["nowcast.label.view_only"] == "view only, not the model input"
    assert es["nowcast.label.view_only"] != en["nowcast.label.view_only"]
    for text in (en["nowcast.credit.eumetview"], es["nowcast.credit.eumetview"]):
        for part in ("EUMETSAT", "CC BY 4.0", "{year}", "MSG SEVIRI IR", "EUMETView", "Natural Earth"):
            assert part in text
    assert "modified" in en["nowcast.credit.eumetview"] and "modificados" in es["nowcast.credit.eumetview"]

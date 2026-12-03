from zipfile import ZipFile

import numpy as np
import pytest

from awr.nowcast.satellite import grib_payload, read_sample
from awr.nowcast.tramo import utc


def _zip(path, contents):
    with ZipFile(path, "w") as archive:
        archive.writestr("pilot.grb", contents)


def test_grib_product_wrapper_is_checked(tmp_path):
    p = tmp_path / "pilot.zip"
    payload = b"GRIB\x00\x00\x03\x02" + (21).to_bytes(8, "big") + b"\x00" + b"7777"
    _zip(p, b"bulletin header" + payload)
    assert grib_payload(p) == payload
    _zip(p, payload[:-2])
    with pytest.raises(ValueError, match="truncated"):
        grib_payload(p)


@pytest.mark.parametrize(("name", "category", "number"), [("CLM", 0, 7), ("CTH", 1, 2)])
def test_native_scan_from_synthetic_grib(tmp_path, name, category, number):
    ecc = pytest.importorskip("eccodes")
    m = ecc.codes_grib_new_from_samples("GRIB2")
    try:
        ecc.codes_set(m, "gridDefinitionTemplateNumber", 90)
        for key, value in {
            "shapeOfTheEarth": 6,
            "Nx": 15, "Ny": 15, "dx": 12, "dy": 12, "Xp": 7000, "Yp": 7000,
            "Xo": 0, "Yo": 0, "Nr": 6610700, "scanningMode": 192,
            "latitudeOfSubSatellitePoint": 0, "longitudeOfSubSatellitePoint": 0, "orientationOfTheGrid": 0,
            "dataDate": 20240115, "dataTime": 1415, "discipline": 3,
            "parameterCategory": category, "parameterNumber": number,
        }.items():
            ecc.codes_set(m, key, value)
        if name == "CLM":
            values = np.indices((15, 15))[1] % 4
        else:
            values = np.arange(225).reshape(15, 15) * 80
        ecc.codes_set_values(m, values.ravel())
        near, = ecc.codes_grib_find_nearest(m, 30, -10)
        path = tmp_path / "pilot.zip"
        _zip(path, ecc.codes_get_message(m))
    finally:
        ecc.codes_release(m)
    got = read_sample(path, name, {"TEST": (30, -10)}, radius=1)
    assert got.nominal_time == utc("2024-01-15 14:15")
    assert got.shape == (15, 15)
    nav_row, nav_col = divmod(near.index, 15)
    row, col = 14 - nav_row, 14 - nav_col
    win = got.windows["TEST"]
    assert (win.pixels.row, win.pixels.col) == (row, col)
    np.testing.assert_array_equal(win.values, values[row-1:row+2, col-1:col+2])

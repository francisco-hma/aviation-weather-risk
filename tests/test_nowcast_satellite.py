"""MSG CLM/CTH reader.  Geolocation is checked against two things that do not go through ecCodes: the CGMS normalised
geostationary navigation (LRIT/HRIT Global Specification 4.4) with the published SEVIRI constants, and a crop of a
real CLM field with known land and open-sea points.  ecCodes is required: without it these tests fail, not skip."""
import math
from pathlib import Path
from zipfile import ZipFile

import eccodes as ecc
import numpy as np
import pytest

from awr.nowcast.satellite import CLM_LAND, CLM_WATER, grib_payload, read_sample
from awr.nowcast.tramo import utc

FIXTURE = Path(__file__).parent / "data" / "msg_clm_20240715T1415_iberia.npz"


def cgms_pixel(lat, lon):
    """(row, column) of the 3712x3712 SEVIRI grid in stored order (rows south to north, columns east to west),
    0-based, sub-satellite point at 0 degrees: CFAC = LFAC = 13642337 (2**-16 pixel per degree), COFF = LOFF = 1856."""
    r_eq, r_pol, h = 6378.169, 6356.5838, 42164.0
    ratio = (r_pol / r_eq) ** 2
    phi = math.atan(ratio * math.tan(math.radians(lat)))
    lam = math.radians(lon)
    radius = r_pol / math.sqrt(1 - (1 - ratio) * math.cos(phi) ** 2)
    east = radius * math.cos(phi) * math.sin(lam)
    north = radius * math.sin(phi)
    depth = h - radius * math.cos(phi) * math.cos(lam)
    x = math.degrees(math.atan(east / depth))
    y = math.degrees(math.asin(north / math.sqrt(depth**2 + east**2 + north**2)))
    per_degree = 13642337 / 65536
    return 1856 + y * per_degree, 1856 - x * per_degree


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
def test_airport_pixels_agree_with_cgms_navigation(tmp_path, name, category, number):
    """On the geometry of the real CTH grid (1237x1237 segments of 3x3 pixels, segment 619 at nadir)."""
    n = 1237
    row, col = np.indices((n, n))
    values = (row + col) % 4 if name == "CLM" else ((7 * row + col) % 200) * 80
    m = ecc.codes_grib_new_from_samples("GRIB2")
    try:
        ecc.codes_set(m, "gridDefinitionTemplateNumber", 90)
        for key, value in {
            "shapeOfTheEarth": 3,  # oblate, as in the real products
            "scaleFactorOfEarthMajorAxis": 4, "scaledValueOfEarthMajorAxis": 63781400,
            "scaleFactorOfEarthMinorAxis": 4, "scaledValueOfEarthMinorAxis": 63567550,
            "Nx": n, "Ny": n, "dx": 1207, "dy": 1203, "Xp": 619000, "Yp": 619000,
            "Xo": 0, "Yo": 0, "Nr": 6610700, "scanningMode": 192,
            "latitudeOfSubSatellitePoint": 0, "longitudeOfSubSatellitePoint": 0, "orientationOfTheGrid": 0,
            "dataDate": 20240115, "dataTime": 1415, "discipline": 3,
            "parameterCategory": category, "parameterNumber": number,
        }.items():
            ecc.codes_set(m, key, value)
        ecc.codes_set_values(m, values.ravel().astype(float))
        path = tmp_path / "pilot.zip"
        _zip(path, ecc.codes_get_message(m))
    finally:
        ecc.codes_release(m)
    sites = {"LEMD": (40.4719, -3.5626), "LEBL": (41.2971, 2.0785), "GCLP": (27.9319, -15.3866)}
    got = read_sample(path, name, sites, radius=1, cache_dir=tmp_path / "pixels")
    assert got.nominal_time == utc("2024-01-15 14:15")
    assert got.shape == (n, n)
    for site, (lat, lon) in sites.items():
        fine_row, fine_col = cgms_pixel(lat, lon)
        window = got.windows[site]
        i, j = window.pixels.row, window.pixels.col
        assert abs(i - (619 + (fine_row - 1856) / 3)) < 0.75, site
        assert abs(j - (619 + (fine_col - 1856) / 3)) < 0.75, site
        np.testing.assert_array_equal(window.values, values[i-1:i+2, j-1:j+2])
    again = read_sample(path, name, sites, radius=1, cache_dir=tmp_path / "pixels")
    assert {s: w.pixels for s, w in again.windows.items()} == {s: w.pixels for s, w in got.windows.items()}


@pytest.mark.parametrize(("lat", "lon", "expected"), [
    (40.4719, -3.5626, CLM_LAND),   # LEMD
    (38.0, -3.8, CLM_LAND),         # inland Andalusia
    (27.95, -15.6, CLM_LAND),       # centre of Gran Canaria
    (26.5, -12.0, CLM_LAND),        # Sahara coast, inland
    (38.0, 2.0, CLM_WATER),         # Mediterranean south of the Balearics
    (36.2, -3.5, CLM_WATER),        # Alboran Sea
    (39.5, -10.5, CLM_WATER),       # Atlantic off Portugal
    (27.95, -15.95, CLM_WATER),     # between Gran Canaria and Tenerife
    (29.5, -15.5, CLM_WATER),       # Atlantic north of the Canaries
])
def test_real_clm_field_has_land_and_sea_where_the_navigation_says(lat, lon, expected):
    """Real MSG3 CLM of 2024-07-15 14:15 UTC in stored order (EUMETSAT, CC-BY-4.0), cropped to Iberia and the
    Canaries: it pins down the storage order that the reader assumes for scanning mode 192."""
    with np.load(FIXTURE) as crop:
        classes, row0, col0 = crop["classes"], int(crop["row0"]), int(crop["col0"])
    row, col = (round(v) for v in cgms_pixel(lat, lon))
    assert classes[row - row0, col - col0] == expected

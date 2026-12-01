"""Optional complement: ECMWF IFS ENS pressure levels from the dynamical.org *virtual* Icechunk archive.

Collection ``ecmwf-ifs-ens-forecast-15-day-0-25-degree-virtual``, group ``pressure_level``
(``docs/sources_upper_air.md`` section 1.1): 51 members, 0.25 deg (721 x 1440), init 00/12 UTC from
2024-04-01; one chunk = one global GRIB message, so the cost is per message (2-5 s measured in the audit),
not per point.  Levels 400, 600 and 150 hPa exist only from the **2025-01-14 12 UTC** init
(``FULL_LEVELS_FROM``); before that a read of those levels is refused here rather than returning fill
values.  There is no ``ICIP``: the ``icing_cat`` job cannot run on IFS without dropping that field.

Phase plans: IFS is used only in Kaggle and only if Francisco asks (``phase4-plan.md`` section 9).
Not exercised against the network by the test suite (an offline fake dataset is used instead).
"""
from __future__ import annotations

import threading
from datetime import datetime

import numpy as np

from awr.upper.schema import Field

COLLECTION = "ecmwf-ifs-ens-forecast-15-day-0-25-degree-virtual"
STAC_CATALOG = "https://stac.dynamical.org/catalog.json"
N_MEMBERS = 51
LAT = 90.0 - 0.25 * np.arange(721)
LON = -180.0 + 0.25 * np.arange(1440)
FULL_LEVELS_FROM = datetime(2025, 1, 14, 12)
EARLY_LEVELS = (50, 200, 250, 300, 500, 700, 850, 925, 1000)
VARIABLES = {
    "TMP": "temperature",
    "RH": "relative_humidity",
    "SPFH": "specific_humidity",
    "UGRD": "wind_u",
    "VGRD": "wind_v",
    "HGT": "geopotential_height",
}
_CELSIUS = {"degree_Celsius", "degC", "C", "°C", "celsius"}


def open_dataset():
    """Open the virtual archive lazily (no dask), with anonymous access to its chunk containers."""
    import icechunk
    import pystac
    import xarray as xr

    import gribberish.zarr  # noqa: F401  (registers the GRIB codec)

    href = pystac.Catalog.from_file(STAC_CATALOG).get_child(COLLECTION).assets["icechunk-https"].href
    storage = icechunk.http_storage(href)
    cfg = icechunk.Repository.fetch_config(storage)
    creds = {
        prefix: (icechunk.s3_anonymous_credentials() if prefix.startswith("s3://")
                 else icechunk.gcs_credentials(anonymous=True))
        for prefix in (cfg.virtual_chunk_containers or {})
    }
    repo = icechunk.Repository.open(storage, config=cfg,
                                    authorize_virtual_chunk_access=icechunk.containers_credentials(creds))
    return xr.open_zarr(repo.readonly_session("main").store, chunks=None, group="pressure_level")


def level_available(init: datetime, level: int) -> bool:
    return init >= FULL_LEVELS_FROM or level in EARLY_LEVELS


class IfsReader:
    """``fetch(init, member, lead_h, fields, max_gap=None, stats=None)`` over an opened dataset.

    Temperatures are returned in K (converted if the archive stores degC), RH in %, q in kg/kg, winds in
    m/s, heights in gpm -- the same units as GEFS, so :mod:`awr.upper.derive` applies unchanged.
    """

    lat = LAT
    lon = LON

    def __init__(self, ds):
        self.ds = ds
        self._lock = threading.Lock()
        self._inits = np.asarray(ds["init_time"].values)
        self._leads = np.asarray(ds["lead_time"].values)
        self._levels = np.asarray(ds["pressure_level"].values, dtype="float64")
        lat = np.asarray(ds["latitude"].values)
        lon = np.asarray(ds["longitude"].values)
        if not (np.allclose(lat, LAT) and np.allclose(lon, LON)):
            raise ValueError("IFS grid differs from the expected 0.25 deg layout")

    def _index(self, init: datetime, lead_h: int, level: int) -> tuple[int, int, int]:
        i = np.flatnonzero(self._inits == np.datetime64(init, "ns"))
        j = np.flatnonzero(self._leads == np.timedelta64(lead_h, "h"))
        k = np.flatnonzero(np.isclose(self._levels, level))
        if not (len(i) and len(j) and len(k)):
            raise FileNotFoundError(f"IFS {init} lead {lead_h} h level {level} not in archive axes")
        return int(i[0]), int(j[0]), int(k[0])

    def __call__(self, init: datetime, member: int, lead_h: int, fields: list[Field], max_gap=None, stats=None):
        out = {}
        for f in fields:
            if f.var not in VARIABLES:
                raise KeyError(f"{f.var} is not in the IFS archive")
            if not level_available(init, f.level):
                raise KeyError(f"{f.level} hPa is not in IFS before {FULL_LEVELS_FROM:%Y-%m-%d %H} UTC")
            i, j, k = self._index(init, lead_h, f.level)
            da = self.ds[VARIABLES[f.var]]
            arr = np.asarray(
                da.isel(init_time=i, lead_time=j, ensemble_member=member, pressure_level=k)
                .transpose("latitude", "longitude").values,
                dtype="float32",
            )
            units = str(da.attrs.get("units", ""))
            if f.var == "TMP":
                if units in _CELSIUS:
                    arr = arr + np.float32(273.15)
                elif units not in ("K", "kelvin"):
                    raise ValueError(f"unknown temperature units {units!r}")
            out[f] = arr
        return out

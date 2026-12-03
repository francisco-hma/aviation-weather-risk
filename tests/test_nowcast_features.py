import numpy as np
import pandas as pd

from awr.nowcast.asof import AsofReader
from awr.nowcast.features import metar_features
from awr.nowcast.metar_text import from_awc, from_iem
from awr.nowcast.tramo import Case


def test_a_full_synthetic_day_gives_the_same_metar_features():
    times = pd.date_range("2024-06-11 20:00Z", periods=56, freq="30min")
    winds = ["27003KT", "09018G24KT", "VRB03KT", "27003KT"]
    visibility = ["0080 FG VV004", "0900 BR OVC007", "9999 FEW012", "CAVOK"]
    body = [f"LEBL {t:%d%H%M}Z {winds[i % 4]} {visibility[i % 4]} 08/07 Q1010" for i, t in enumerate(times)]
    hist = list(from_iem("LEBL", pd.DataFrame({"valid": times, "metar": body})))
    live = list(from_awc(
        [{"icaoId": "LEBL", "obsTime": int(t.timestamp()), "rawOb": "METAR " + r,
          "receiptTime": (t + pd.Timedelta(minutes=4)).isoformat()} for t, r in zip(times, body)],
        times[-1] + pd.Timedelta(hours=1),
    ))
    settings = {"lat_metar": pd.Timedelta(minutes=10), "lat_sat": pd.Timedelta(minutes=20)}
    history, realtime = AsofReader(live=False, **settings), AsofReader(live=True, **settings)
    for issue in pd.date_range("2024-06-12 00:20Z", periods=48, freq="30min"):
        case = Case(issue, 1)
        args = {"station": "LEBL", "risk": "wind", "event": "aip_lebl_dia"}
        a = metar_features("LEBL", case, history.select(case, versions=hist, **args))
        b = metar_features("LEBL", case, realtime.select(case, versions=live, **args))
        assert a is not None and b is not None and a.keys() == b.keys()
        np.testing.assert_array_equal(list(a.values()), list(b.values()))
        assert a["rvr_present"] == 0

"""Offline unit tests for awr.sources.pirep (fixtures are verbatim IEM rows, no network)."""
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from awr.sources import pirep

HDR = "VALID,URGENT,AIRCRAFT,REPORT,ICING,TURBULENCE,ATRCC,PRODUCT_ID,FL,LAT,LON\n"
ROWS = [
    "202404150002,F,A321,SMQ UA /OV SBJ/TM 0002/FL180/TP A321/TA M17/IC LGT RIME,LGT RIME,None,ZNY,None,18000,40.58,-74.74",
    "202404150055,F,E75L,OME UA /OV OME /TM 0055 /FL060 /TP E75L /SK OVC006-TOP062 /TA M11/IC LGT RIME /RM (AKFSS),LGT RIME,None,ZAN,None,6000,64.51,-165.44",
    "202404150055,F,E75L,OME UA /OV OME /TM 0055 /FL060 /TP E75L /SK OVC006-TOP062 /TA M11 /IC LGT RIME /RM (AKFSS,LGT RIME,None,ZAN,None,6000,64.51,-165.44",
    "202404150102,F,A319,SPA UA /OV SPA360010/TM 0102/FL350/TP A319/TB NEG CAT/RM SMOOTH ZTLFD-28,None,NEG CAT,ZTL,None,35000,35.082402366680164,-81.9565",
    "202404150118,T,C56X,JFK UA /OV JFK130052/TM 0119/FL170/TP C56X/TB MOD CAT 160-190,None,MOD CAT 160-190,ZNY,None,17000,40.08148228120301,-72.88724577867454",
    "202404150122,F,B737,ABQ UA /OV ABQ230028/TM 0122/FL 155/TP B737/SK SKC/TB LGT-MOD CAT INT 120-165/RM DURD AWC-WEB,None,LGT-MOD CAT INT 120-165,ZAB,None,None,34.741908151417,-107.05217060829595",
    # unquoted commas inside REPORT
    "202404150130,F,MD11,ONT UA /OV KBNG/TM 0130/FL110/TP MD11/TB OCNL LGT CHOP/RM SMOOTH, DURC, THEN BUMPY,None,OCNL LGT CHOP,ZLA,None,11000,33.92,-116.85",
    # neither ICING nor TURBULENCE: dropped
    "202404150140,F,UNKN,XYZ UA /OV XYZ/TM 0140/FL100/TP UNKN/WV 250018KT,None,None,ZLA,None,10000,33.0,-117.0",
    # a lone quote in REPORT and TURBULENCE must not swallow the rest of the line
    '202404150145,F,B737,LAN UA /OV 28L DEPARTURE/TM 1645/FL018/TP B737/TB "BUMPY,None,"BUMPY,ZOB,None,1800,42.78,-84.58',
    # no position, no FL, no aircraft
    '202404150150,F,UNKN,"XYZ UA /OV ??? /TM 0150, /IC NEG",NEG,None,ZLA,None,None,None,None',
]
CSV = HDR + "\n".join(ROWS) + "\n"


def test_intensity():
    f = pirep.parse_intensity
    assert f("NEG") == "NEG" and f("N") == "NEG" and f("NEG WINDSHEAR") == "NEG" and f("NEG CAT") == "NEG"
    assert f("SMOOTH") == "SMOOTH" and f("SMOOTH  IN THE CLEAR") == "SMOOTH"
    assert f("LGT RIME") == "LGT" and f("LT RM") == "LGT" and f("LIGHT CHOP") == "LGT"
    assert f("TRACE RIME 167-176") == "TRACE"
    assert f("LGT-MOD") == "MOD" and f("MOD-SEV CAT") == "SEV" and f("SEVERE") == "SEV"
    assert f("OCNL LGT INT MOD") == "MOD"
    assert f("EXTRM") == "EXTRM"
    assert f("CHOP") == "UNK" and f("BUMPY") == "UNK"
    assert f(None) is None and f("None") is None and f(np.nan) is None and f("") is None


def test_layer():
    f = pirep.parse_layer
    assert f("MOD CAT 160-190") == (16000.0, 19000.0)
    assert f("LGT RIME 168-145") == (14500.0, 16800.0)  # reversed range is sorted
    assert f("LGT CHOP 330") == (33000.0, 33000.0)
    assert all(np.isnan(v) for v in f("LGT RIME BLO 190"))
    assert all(np.isnan(v) for v in f("LGT-MOD"))
    assert all(np.isnan(v) for v in f(None))


def test_types_and_freq():
    assert pirep.parse_ice_type("LGT RIME") == "RIME" and pirep.parse_ice_type("LT RM") == "RIME"
    assert pirep.parse_ice_type("LT CLR") == "CLR" and pirep.parse_ice_type("MOD MX 170-160") == "MX"
    assert pirep.parse_ice_type("LGT MIX") == "MX" and pirep.parse_ice_type("NEG") is None
    assert pirep.parse_turb_type("MOD CAT 160-190") == "CAT" and pirep.parse_turb_type("LGT CHOP") == "CHOP"
    assert pirep.parse_turb_type("NEG WINDSHEAR") == "OTHER" and pirep.parse_turb_type("MOD") is None
    assert pirep.parse_turb_freq("CONS LGT OCNL MOD CHOP") == "CONS"
    assert pirep.parse_turb_freq("OCNL LGT CHOP") == "OCNL" and pirep.parse_turb_freq("LGT") is None


def test_fl_from_report():
    assert pirep.fl_from_report("ABQ UA /OV ABQ/TM 0122/FL 155/TP B737") == 15500.0
    assert pirep.fl_from_report("ABQ UA /OV ABQ/TM 0122/FL180/TP B737") == 18000.0
    assert np.isnan(pirep.fl_from_report("no level here"))


def test_parse_csv():
    df, counts = pirep.parse_csv(CSV)
    assert counts == {"seen": 10, "malformed": 0, "kept": 9}  # the wind-only report is dropped
    assert str(df["valid"].dt.tz) == "UTC" and df["valid"].is_monotonic_increasing
    # duplicate pair (differs only in raw text) flagged, first kept
    assert int(df["dup"].sum()) == 1
    ome = df[df["aircraft"] == "E75L"]
    assert list(ome["dup"]) == [False, True]
    neg = df[df["turb_raw"] == "NEG CAT"].iloc[0]
    assert neg["turb_int"] == "NEG" and neg["turb_type"] == "CAT" and neg["turb_rank"] == 0
    assert neg["ice_int"] is None or pd.isna(neg["ice_int"])
    cat = df[df["turb_raw"] == "MOD CAT 160-190"].iloc[0]
    assert cat["turb_int"] == "MOD" and cat["turb_rank"] == 3 and cat["urgent"]
    assert (cat["turb_base_ft"], cat["turb_top_ft"]) == (16000.0, 19000.0)
    assert cat["aircraft"] == "C56X" and cat["fl_ft"] == 17000 and not cat["fl_from_text"]
    rng = df[df["turb_raw"].str.startswith("LGT-MOD", na=False)].iloc[0]
    assert rng["turb_int"] == "MOD" and rng["turb_freq"] == "INT"
    assert rng["fl_ft"] == 15500 and rng["fl_from_text"] and rng["lat"] == pytest.approx(34.7419, abs=1e-3)
    chop = df[df["turb_raw"] == "OCNL LGT CHOP"].iloc[0]
    assert chop["turb_type"] == "CHOP" and chop["report"].endswith("DURC, THEN BUMPY")
    bumpy = df[df["aircraft"] == "B737"].iloc[-1]
    assert bumpy["turb_raw"] == '"BUMPY' and bumpy["fl_ft"] == 1800
    last = df.iloc[-1]  # quoted REPORT with a comma; no position, FL or aircraft
    assert last["ice_int"] == "NEG" and np.isnan(last["lat"]) and np.isnan(last["fl_ft"]) and pd.isna(last["aircraft"])
    assert df["lat"].dtype == np.float32


def test_parse_csv_keep_all_and_errors():
    df, counts = pirep.parse_csv(CSV, keep_all=True)
    assert counts["kept"] == 10 and len(df) == 10
    assert df["ice_int"].isna().sum() == 6
    df0, c0 = pirep.parse_csv(HDR)
    assert df0.empty and c0["seen"] == 0
    with pytest.raises(ValueError):
        pirep.parse_csv("Too many requests")
    _, c1 = pirep.parse_csv(HDR + "garbage,line\n")
    assert c1["malformed"] == 1


def test_month_windows_and_final():
    w = pirep.month_windows(date(2025, 11, 1), date(2026, 2, 10))
    assert [x[0] for x in w] == ["2025-11", "2025-12", "2026-01", "2026-02"]
    assert w[0][1] == datetime(2025, 11, 1, tzinfo=UTC) and w[1][2] == datetime(2026, 1, 1, tzinfo=UTC)
    p = pirep.build_params(w[1][1], w[1][2])
    assert p == {"sts": "2025-12-01T00:00:00Z", "ets": "2026-01-01T00:00:00Z", "fmt": "csv"}
    ets = datetime(2026, 12, 1, tzinfo=UTC)
    assert not pirep.is_final(ets, ets + timedelta(days=1))
    assert pirep.is_final(ets, ets + timedelta(days=3))


def test_download_resumes_and_retries(tmp_path, monkeypatch):
    calls = []

    def fake_fetch(sts, ets, tries=6, sleep=None):
        calls.append(sts.strftime("%Y-%m"))
        return CSV

    monkeypatch.setattr(pirep, "fetch", fake_fetch)
    sleeps = []
    s1 = pirep.download(date(2024, 1, 1), date(2024, 2, 29), data_dir=tmp_path, sleep=sleeps.append)
    assert calls == ["2024-01", "2024-02"] and sleeps == [pirep.SLEEP_S]
    assert [x["rows"] for x in s1] == [9, 9]
    s2 = pirep.download(date(2024, 1, 1), date(2024, 3, 31), data_dir=tmp_path, sleep=sleeps.append)
    assert calls == ["2024-01", "2024-02", "2024-03"]  # closed months were cached
    assert [x["cached"] for x in s2] == [True, True, False]
    assert not list((tmp_path / "pirep").glob("*.part"))
    assert len(pirep.load(tmp_path, "2024-02", "2024-03")) == 18


def test_fetch_backoff(monkeypatch):
    class R:
        def __init__(self, code, text):
            self.status_code, self.text = code, text

    answers = iter([R(503, "busy"), R(200, "Too many requests"), R(200, CSV)])
    monkeypatch.setattr(pirep.requests, "get", lambda *a, **k: next(answers))
    waits = []
    t = datetime(2024, 1, 1, tzinfo=UTC)
    assert pirep.fetch(t, t + timedelta(days=31), sleep=waits.append) == CSV
    assert waits == [30, 60]

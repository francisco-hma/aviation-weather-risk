import numpy as np
import pandas as pd
import pytest

from awr import crosswind, crosswind_spain, fog
from awr.nowcast.asof import AsofReader
from awr.nowcast.labels import report_events, wind_event, wind_quantities, window_labels
from awr.nowcast.metar_text import Report, from_awc, from_iem, label_versions, parse
from awr.nowcast.tramo import Case, utc


def test_decode_weather_from_observation_only():
    raw = [
        "SPECI LEBL 011201Z AUTO VRB10G14MPS 060V120 0750 R24/0600 PRFG -DZRA BKN008CB VV005 M03/M05 Q0995 "
        "TEMPO 0200 OVC001 RMK Q1010",
        "METAR LEBL 011230Z 12004KT CAVOK 03/01 Q1020 NOSIG",
    ]
    got = parse(raw)
    expected = fog.parse_reports(raw)
    pd.testing.assert_frame_equal(got[expected.columns], expected)
    row = got.iloc[0]
    assert row["weather"] == ("PRFG", "-DZRA")
    assert row["dz"] and row["ra"] and row["fg"]
    assert row["wind_from_deg"] == 60 and row["wind_to_deg"] == 120
    assert row["gust"] == pytest.approx(14 * 1.943844)
    assert row["bkn_ovc_ft"] == 800 and row["vv_ft"] == 500
    assert row["qnh_hpa"] == 995


@pytest.mark.parametrize("site", ["LEBL", "LEMD", "LEMG", "LEIB", "GCTS"])
def test_wind_per_report_matches_frozen_formula(site):
    times = pd.date_range("2024-06-01 10:00Z", periods=4, freq="30min")
    winds = ("VRB23G27KT", "09001KT", "27017G40KT", "///05KT")
    reports = [
        Report(site, time, f"{site} {time:%d%H%M}Z {wind} 9999")
        for time, wind in zip(times, winds)
    ]
    decoded = parse(r.raw for r in reports).assign(valid=times)
    quantities = crosswind_spain.clean_reports(decoded)
    if site in crosswind.PREFERENTIAL:
        phase1 = crosswind.metar_quantities(decoded, site)
        expected = crosswind.preferential_exceedance(phase1["xw_cfg"], phase1["tw_cfg"], site)[0]
    else:
        expected = crosswind_spain.report_indicator(wind_event(site), quantities)
    np.testing.assert_array_equal(report_events(site, reports)["wind"], expected)
    assert wind_quantities(decoded)["vrb"].tolist() == [True, False, False, True]


def test_versions_source_adapters_and_causal_windows():
    case = Case("2024-01-01 06:20", 1)
    raw = "LEBL 010602Z 27002KT 9999"
    original = Report("LEBL", case.cutoff - pd.Timedelta("10min"), raw, received_at=case.cutoff)
    correction = Report("LEBL", original.observed_at, "COR " + raw.replace("9999", "0500"),
                        received_at=case.t0)
    spec_gap = Report("LEBL", case.cutoff + pd.Timedelta("1min"), "SPECI LEBL 010613Z 09030KT 0000")
    spec_label = Report("LEBL", case.t0 + pd.Timedelta("1min"), "SPECI LEBL 010621Z 09030KT 0799 NOSIG")
    label_end = Report("LEBL", case.valid, "LEBL 010720Z 27002KT 0800")
    same_time = Report("LEBL", original.observed_at, "SPECI " + raw.replace("9999", "1800"), received_at=case.cutoff)
    archive = list(from_iem("LEBL", pd.DataFrame({"valid": [original.observed_at], "metar": [raw]})))
    live = list(from_awc([{"icaoId": "LEBL", "obsTime": int(original.observed_at.timestamp()), "rawOb": raw,
                           "metarType": "METAR", "receiptTime": case.cutoff.isoformat(), "visib": 1}], case.cutoff))
    assert archive[0].key == live[0].key == original.key
    assert live[0].first_seen_at == case.cutoff
    versions = [original, original, correction, same_time, spec_gap, spec_label, label_end]
    assert label_versions(versions)[:2] == [correction, spec_gap]  # one per time, the COR first
    reader = AsofReader(lat_metar=pd.Timedelta("10min"), lat_sat=pd.Timedelta("20min"), live=False)
    # As predictors, one report per observation time, the last row; the labels keep both.
    assert reader.metar_at("LEBL", case, versions) == (same_time,)
    labels = window_labels("LEBL", report_events("LEBL", versions), [case.valid]).iloc[0]
    assert labels["v800_reports"] == 2 and labels["v800"] == labels["v1500"] == 1
    assert labels["wind_reports"] == 2 and labels["wind"] == 1


def test_window_counts_and_lebl_fringe():
    events = pd.DataFrame({
        "valid": pd.to_datetime(["2024-06-01T04:20Z", "2024-06-01T04:55Z", "2024-06-01T05:10Z",
                                 "2024-06-01T05:20Z"], utc=True),
        "wind": [1., 1., 0., 0.], "v800": [1., np.nan, 0., 0.], "v1500": [1., np.nan, 1., 0.],
    })
    ends = [utc("2024-06-01T04:50Z"), utc("2024-06-01T05:20Z")]
    one = window_labels("LEBL", events, ends)
    assert np.isnan(one["wind"].iloc[0])
    assert one["wind"].iloc[1] == 1  # 04:55 UTC is before 07:00 local but contributes.
    assert one["v800"].iloc[1] == 0  # 04:20 UTC is at the open edge.
    assert one["v1500"].iloc[1] == 1
    three = window_labels("LEBL", events, ends, hours=3)
    assert three["wind_reports"].iloc[1] == 4 and three["wind"].iloc[1] == 1

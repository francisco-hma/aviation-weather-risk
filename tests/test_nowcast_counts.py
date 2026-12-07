"""G0 sample counts (plan 3.5) and the per-report parity check, on synthetic development reports."""
import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd


def _script(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).parents[1] / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Reader:
    def __init__(self, frame):
        self.frame = frame

    def metar(self, site, columns):
        return self.frame[columns]


def _reports(site, times, foggy=()):
    raw = [f"{site} {t:%d%H%M}Z 27003KT {'0200 FG' if t in foggy else '9999'} 08/07 Q1010" for t in times]
    return pd.DataFrame({"valid": times, "metar": raw})


def _rows(site, frame):
    out = _script("phase8_metar_counts").counts(_Reader(frame), site, 10)
    return {(row["tramo"], row["event"]): row for row in out}


def test_without_event_means_no_event_at_all_in_the_unit():
    # Two separate days, three weeks apart; one fog report pair on the first.
    first = pd.date_range("2024-03-05 00:00Z", "2024-03-05 10:00Z", freq="30min")
    second = pd.date_range("2024-03-26 00:00Z", "2024-03-26 10:00Z", freq="30min")
    foggy = set(pd.date_range("2024-03-05 05:00Z", periods=2, freq="30min"))
    rows = _rows("LEBL", _reports("LEBL", first.append(second), foggy))
    fog = rows["validacion", "v800"]
    assert (fog["days_with"], fog["days_without"]) == (1, 1)
    assert (fog["weeks_with"], fog["weeks_without"], fog["blocks_7d"]) == (1, 1, 2)
    wind = rows["validacion", "wind"]
    assert (wind["days_with"], wind["days_without"], wind["blocks_7d"]) == (0, 2, 2)


def test_fog_night_is_assigned_by_the_end_of_the_window():
    # Every issue is before noon (t0 - 12 h is 12 March), but the last windows end after noon and so
    # belong to the night of 13 March, which has no fog. Assigned by t0 there would be no such night.
    times = pd.date_range("2024-03-13 04:00Z", "2024-03-13 12:30Z", freq="30min")
    foggy = set(pd.date_range("2024-03-13 05:00Z", periods=2, freq="30min"))
    fog = _rows("LEPA", _reports("LEPA", times, foggy))["validacion", "v800"]
    assert (fog["days_with"], fog["days_without"]) == (1, 1)


def test_wind_day_is_assigned_by_the_end_of_the_window():
    # The only window ending on 13 March (00:20) is issued on 12 March.
    times = pd.date_range("2024-03-12 20:00Z", "2024-03-13 00:00Z", freq="30min")
    frame = _reports("LEPA", times)
    gale = frame["valid"].isin(pd.date_range("2024-03-12 21:00Z", periods=2, freq="30min"))
    frame.loc[gale, "metar"] = frame.loc[gale, "metar"].str.replace("27003KT", "VRB45KT")
    wind = _rows("LEPA", frame)["validacion", "wind"]
    assert (wind["days_with"], wind["days_without"]) == (1, 1)


def test_speci_and_local_window_are_declared():
    times = pd.date_range("2024-03-05 08:00Z", "2024-03-05 12:00Z", freq="30min")
    rows = _rows("LEMD", _reports("LEMD", times))
    assert rows["2012-2024", "reports"]["speci"] == "no identificable en IEM"
    assert rows["validacion", "wind"]["local_window"] == "07-23 Europe/Madrid"
    assert pd.isna(rows["validacion", "v800"].get("local_window", np.nan))


def test_parity_compares_the_text_reader_with_the_iem_columns():
    times = pd.date_range("2024-06-01 10:00Z", periods=4, freq="30min")
    winds = ["27003KT", "36030KT", "36030KT", "27004KT"]
    frame = _reports("LEBL", times).assign(
        metar=[f"LEBL {t:%d%H%M}Z {w} 9999" for t, w in zip(times, winds)],
        drct=[270.0, 360.0, 270.0, np.nan], sknt=[3.0, 30.0, 3.0, np.nan], gust=[np.nan] * 4,
        is_vrb=[False] * 4,
    )
    row = _script("phase8_metar_parity").parity("LEBL", frame)
    # Third instant: IEM decoded another wind. Fourth: IEM has no speed and is not comparable.
    assert row["compared"] == 3 and row["iem_without_speed"] == 1
    assert row["wind_differs"] == 1 and row["indicator_differs"] == 1
    assert row["indicator_differs_same_wind"] == 0


def test_parity_matches_each_text_with_its_own_row_and_measures_versions_apart():
    # One instant with a gale COR first and the calm original last. Both rows are decoded alike by
    # both readers; only the version each rule picks differs.
    time = pd.Timestamp("2024-06-01 10:00Z")
    frame = pd.DataFrame({
        "valid": [time, time], "metar": ["COR LEBL 011000Z VRB45KT 9999", "LEBL 011000Z 27003KT 9999"],
        "drct": [np.nan, 270.0], "sknt": [45.0, 3.0], "gust": [np.nan, np.nan], "is_vrb": [True, False],
    })
    row = _script("phase8_metar_parity").parity("LEBL", frame)
    assert row["compared"] == 2
    assert row["wind_differs"] == row["indicator_differs"] == 0
    assert row["instants_with_versions"] == 1
    assert row["version_choice_differs"] == row["version_indicator_differs"] == 1


def test_parity_without_text_wind_is_not_a_version_difference():
    frame = pd.DataFrame({
        "valid": [pd.Timestamp("2024-06-01 10:00Z")], "metar": ["LEBL 011000Z /////KT 9999"],
        "drct": [270.0], "sknt": [3.0], "gust": [np.nan], "is_vrb": [False],
    })
    row = _script("phase8_metar_parity").parity("LEBL", frame)
    assert row["wind_differs"] == 1 and row["version_indicator_differs"] == 0


def test_parity_picks_the_iem_version_on_the_full_frame():
    # Labels keep the gale COR; clean_reports keeps the calm last row, which has no text to decode.
    time = pd.Timestamp("2024-06-01 10:00Z")
    frame = pd.DataFrame({
        "valid": [time, time], "metar": ["COR LEBL 011000Z VRB45KT 9999", None],
        "drct": [np.nan, 270.0], "sknt": [45.0, 3.0], "gust": [np.nan, np.nan], "is_vrb": [True, False],
    })
    row = _script("phase8_metar_parity").parity("LEBL", frame)
    assert row["compared"] == 1 and row["iem_without_text"] == 1
    assert row["version_choice_not_comparable"] == 1
    assert row["version_choice_differs"] == row["version_indicator_differs"] == 0

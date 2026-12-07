"""The aggregated METAR counts and the night coverage of G0, on synthetic reports and hand-made cases."""
import importlib.util
import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

REPO = Path(__file__).resolve().parent.parent


def _script(name):
    spec = importlib.util.spec_from_file_location(name, REPO / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mc = _script("phase8_metar_counts")
nc = _script("phase8_night_coverage")


class _Reader:
    def __init__(self, frames):
        self.frames = frames

    def metar(self, site, columns):
        return self.frames[site][columns]


def _reports(site, day, foggy):
    times = pd.date_range(f"{day} 00:00Z", f"{day} 10:00Z", freq="30min")
    fog = set(pd.date_range(f"{day} 05:00Z", periods=2, freq="30min")) if foggy else set()
    raw = [f"{site} {t:%d%H%M}Z 27003KT {'0200 FG' if t in fog else '9999'} 08/07 Q1010" for t in times]
    return pd.DataFrame({"valid": times, "metar": raw})


def test_the_all_rows_sum_airport_units_and_share_the_calendar_blocks():
    # LEPA and LEAL on the same day, LEZL three weeks later (out of fog, in wind).
    reader = _Reader({"LEPA": _reports("LEPA", "2024-03-05", True), "LEAL": _reports("LEAL", "2024-03-05", False),
                      "LEZL": _reports("LEZL", "2024-03-26", True)})
    blocks: dict = {}
    rows = [row for site in reader.frames for row in mc.counts(reader, site, 10, blocks)]
    by = {(r["airport"], r["tramo"], r["event"]): r for r in rows + mc.aggregate(rows, blocks, 10)}
    fog, wind = by["ALL", "validacion", "v800"], by["ALL", "validacion", "wind"]
    for key in mc.SUMMED:
        assert fog[key] == by["LEPA", "validacion", "v800"][key] + by["LEAL", "validacion", "v800"][key]
        assert wind[key] == sum(by[s, "validacion", "wind"][key] for s in reader.frames)
    assert (fog["days_with"], fog["days_without"], fog["blocks_7d"]) == (1, 1, 1)  # one airport-day each, one block
    assert (wind["days_without"], wind["blocks_7d"]) == (3, 2)
    assert fog["events"] > 0 and by["LEZL", "validacion", "v800"]["events"] > 0


def test_the_command_appends_the_all_rows(tmp_path, monkeypatch):
    def fake(reader, site, lat_min, blocks=None):
        row = {"airport": site, "tramo": "validacion", "event": "v800", "blocks_7d": 1, **dict.fromkeys(mc.SUMMED, 1)}
        if blocks is not None and mc.in_aggregate(site, "v800"):
            blocks.setdefault(("validacion", "v800"), set()).add(0)
        return [row]

    monkeypatch.setattr(mc, "counts", fake)
    monkeypatch.setattr(mc, "DevelopmentMetar", lambda: None)
    monkeypatch.setattr(mc, "RESULTS", tmp_path)
    mc.main([])
    table = pd.read_csv(tmp_path / "metar_dev_counts.csv")
    pooled = table.loc[table["airport"] == "ALL"].iloc[0]
    assert (pooled["cases"], pooled["blocks_7d"]) == (11, 1)  # without LEZL


def _cases(rows):
    return pd.DataFrame({"t0": pd.to_datetime([f"2024-01-10 {a}Z" for a, _, _ in rows], utc=True),
                         "valid": pd.to_datetime([f"2024-01-10 {b}Z" for _, b, _ in rows], utc=True),
                         "v800": [e for _, _, e in rows]})


def test_night_coverage_by_hand():
    # Madrid in January is UTC+1.
    cases = _cases([("02:20", "03:20", 1.0),   # night, in H4, issued at night
                    ("08:20", "09:20", 1.0),   # day, in H4, issued by day
                    ("20:50", "21:50", 1.0),   # t_k 22:50 local (night), issued at 21:50 local (day), not in H4
                    ("12:20", "13:20", 0.0),
                    ("13:20", "14:20", np.nan)])  # unlabelled
    out = nc.table(nc.tallies("LEMD", cases)).set_index(["airport", "population", "scenario"]).sort_index()
    h2 = out.loc["LEMD", "H2"]
    assert h2.loc["100", ["cases", "events"]].tolist() == [4, 3]
    assert h2.loc["100", "night_fraction"] == pytest.approx(2 / 3) and h2.loc["100", "factor"] == 1
    # 50 %: only the night emission (02:20) is halved; the three of the day stay.
    assert h2.loc["50", ["cases", "events"]].tolist() == [3.5, 2.5]
    assert h2.loc["50", "factor"] == pytest.approx(math.sqrt(3 / 2.5))
    assert h2.loc["day", ["cases", "events"]].tolist() == [3, 2]
    assert h2.loc["day", "factor"] == pytest.approx(math.sqrt(1.5))
    h4 = out.loc["LEMD", "H4"]
    assert h4.loc["100", ["cases", "events"]].tolist() == [2, 2]
    assert h4.loc["100", "night_fraction"] == pytest.approx(0.5)
    assert h4.loc["day", "factor"] == pytest.approx(math.sqrt(2))
    assert h4.loc["50", ["cases", "events"]].tolist() == [1.5, 1.5]
    assert h4.loc["50", "factor"] == pytest.approx(math.sqrt(2 / 1.5))
    assert out.loc["ALL", "H2", "day"]["events"] == 2


def test_the_canaries_use_their_own_clock_and_lezl_stays_out_of_the_pool():
    cases = _cases([("07:50", "08:50", 1.0)])  # 07:50 in the Canaries (night), 08:50 in Madrid (day)
    rows = nc.tallies("GCLP", cases) + nc.tallies("LEZL", cases)
    out = nc.table(rows).set_index(["airport", "population", "scenario"]).sort_index()
    assert out.loc["GCLP", "H2", "day"]["events"] == 0 and math.isinf(out.loc["GCLP", "H2", "day"]["factor"])
    assert out.loc["LEZL", "H2", "day"]["events"] == 1
    assert out.loc["ALL", "H2", "100"]["events"] == 1

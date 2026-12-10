"""Phase 7 panel, T4: the surface file of the day (plan 3.1, 3.2, 4.2; answers P3, P4, P7).

The criterion of the task: the series the page shows is IDENTICAL to the series of the arm the manifest holds.  Hand cases
for the components per runway end, the reciprocal ends of the 12 airports, the default arm (latest model, E-3 superseded), the
window of maximum risk, the climatology bands, the peak crosswind of the day and the 'no data' rules.
"""
import ast
import copy
import json
import socket

import numpy as np
import pandas as pd
import panel_factory as fac  # tests/panel_factory.py: the synthetic day (tests/ is on sys.path)
import pytest

from awr import crosswind_spain as cs
from awr.panel import inputs as pin
from awr.panel import schema as sch
from awr.panel import surface as sf
from awr.prospective_common import REPO

KT = 1852.0 / 3600.0  # m/s per knot
NO_DEFAULTS = {}  # no declared default: every cell opens on the arm the frozen rule serves


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("a panel test touched the network")
    monkeypatch.setattr(socket.socket, "connect", boom)


@pytest.fixture(scope="module")
def day(tmp_path_factory):
    return fac.make_day(tmp_path_factory.mktemp("surface"))


@pytest.fixture(scope="module")
def day12(tmp_path_factory):
    """A pass that also seals LEMD and LEMG, to exercise their runways."""
    return fac.make_day(tmp_path_factory.mktemp("surface12"), sealed=sch.AIRPORTS)


@pytest.fixture(scope="module")
def built(day):
    return sf.build_surface(day.paths, day.pass_date)


def raw_series(day, risk, icao, arm):
    """The manifest read straight from its JSON file, with no panel code in between."""
    man = json.loads(pin.manifest_path(day.paths, risk, day.pass_date).read_text())
    cases = [c for c in man["cases"] if c["site"] == icao]
    if risk == "fog":
        return cases[0]["p"].get(arm)
    by_lead = {c["lead_h"]: c["p"].get(arm) for c in cases}
    return [by_lead.get(lead) for lead in sch.WIND_LEADS]


# =========================================================================== the criterion: the shown series is the served one
def test_surface_validates_and_is_deterministic(day, built):
    surface, notes = built
    sch.validate("surface", surface)
    assert notes == []
    assert surface["kind"] == "surface" and surface["pass_date"] == day.pass_date
    assert surface["leads"] == list(sch.WIND_LEADS) and len(surface["valid_times"]) == 22
    assert sch.dumps(sf.build_surface(day.paths, day.pass_date)[0]) == sch.dumps(surface)  # the same bytes every time
    assert sch.from_js(sch.to_js(sf.data_key(day.pass_date), surface))[1] == surface


SERVED_JSON = REPO / "results" / "phase7" / "panel" / "served.json"


def _served_wind():
    """``{icao: arm}`` the sealed rule serves for the wind of the ten airports of phase 7 (``served.json``, the frozen rule)."""
    cells = json.loads(SERVED_JSON.read_text())["cells"]
    return {c["scope"]: c["served"]["arm"] for c in cells if c["risk"] == "wind" and c["scope"] not in ("LEMD", "LEMG")}


def _served_fog():
    """``{icao: arm}`` the sealed rule serves for the fog of the airports of phase 7 (``served.json``)."""
    cells = json.loads(SERVED_JSON.read_text())["cells"]
    return {c["scope"]: c["served"]["arm"] for c in cells if c["risk"] == "fog"}


FOG_EXCEPTIONS = {"LEMD": "B", "LEMG": "B"}  # E-6 (met only at LEMG fog) and LEMD fog left as it was: the A0 evidence there is the LVP event, the panel shows V800 N1
EXPECTED_DEFAULT = {("LEZL", "fog"): "A0",
                    **{(i, "wind"): a for i, a in (_served_wind().items() if SERVED_JSON.is_file() else [])},
                    **{(i, "fog"): FOG_EXCEPTIONS.get(i, a) for i, a in (_served_fog().items() if SERVED_JSON.is_file() else [])}}


def test_shown_series_is_identical_to_the_manifest_series_of_the_arm(day, built):
    surface, _ = built
    n_wind = n_fog = 0
    for icao, a in surface["airports"].items():
        if a["status"] != "ok":
            continue
        for risk in ("wind", "fog"):
            if risk not in a:
                continue
            blk = a[risk]
            assert set(blk["p"]) == set(blk["arms"]) == {"A0", "B", "C"}
            for arm in blk["arms"]:  # every arm, so the switch of P4 shows the manifest's series too
                assert blk["p"][arm] == raw_series(day, risk, icao, arm), (icao, risk, arm)
            shown = blk["p"][blk["default_arm"]]
            want = sf.load_posthoc_defaults().get(f"{icao}|{risk}", "A0")  # the synthetic day has a LEZL fog the real table has no cell for
            assert blk["served_arm"] == "A0" and blk["default_arm"] == want == EXPECTED_DEFAULT.get((icao, risk), "B")
            assert shown == raw_series(day, risk, icao, want)
            assert "posthoc" not in blk  # no active default is a post-hoc decision made knowing the test any more (GCLP fog showed climatology until 2026-12-10)
            n_wind += risk == "wind"
            n_fog += risk == "fog"
    assert (n_wind, n_fog) == (10, 10)


def test_the_arm_is_the_one_the_cells_serve(day, built):
    cells = {c["cell"]: c for c in pin.read_cells(day.paths)["cells"]}
    for icao, a in built[0]["airports"].items():
        for risk in ("wind", "fog"):
            if a.get(risk):
                assert a[risk]["served_arm"] == cells[f"{icao}|{risk}"]["served_arm"]


def test_event_ids_come_from_the_e4_table_and_the_manifest(day, built):
    e4 = pin.read_event_assignment(day.paths)
    for icao, a in built[0]["airports"].items():
        if a["status"] == "ok":
            assert a["wind"]["event_id"] == e4[icao]
            assert a["fog"]["event_id"] == "V800"


# =========================================================================== the default arm and the switch (P4)
def test_wind_and_fog_open_on_the_arm_the_sealed_rule_serves_with_two_declared_fog_exceptions(built):
    surface, _ = built
    for icao, a in surface["airports"].items():
        if a["status"] != "ok":
            continue
        for risk in ("wind", "fog"):
            want = EXPECTED_DEFAULT.get((icao, risk), "B")  # no LEZL fog cell in the real table
            assert a[risk]["default_arm"] == want, (icao, risk)  # decision of Francisco, 2026-12-10 (frozen_rule_default)
            assert a[risk]["served_arm"] == "A0"  # what the frozen rule serves is not changed: this is presentation
            assert "A0" in a[risk]["arms"] and "C" in a[risk]["arms"]  # the switch compares with A0 or with climatology


@pytest.mark.skipif(not SERVED_JSON.is_file(), reason="results/phase7/panel/served.json is not generated")
def test_the_declared_wind_default_of_the_ten_airports_is_what_served_json_serves():
    """The test that fails if posthoc.json and the sealed rule disagree: the table is read against served.json, nothing is typed per airport."""
    served = _served_wind()
    assert set(served) == {"LEBL", "LEPA", "LEAL", "GCLP", "GCTS", "GCXO", "LEVC", "LEZL", "LEBB", "LEIB"}
    raw = {e["cell"]: e for e in json.loads(sf.POSTHOC_PATH.read_text())["cells"]}
    for icao, arm in served.items():
        e = raw[f"{icao}|wind"]
        assert e["default_arm"] == arm and e["reason"] == "frozen_rule_default" and e["switch_arm"] == ("B" if arm == "A0" else "A0"), icao
    assert "LEMD|wind" not in raw and "LEMG|wind" not in raw  # phase-2 wind: no entry, the served model is shown


@pytest.mark.skipif(not SERVED_JSON.is_file(), reason="results/phase7/panel/served.json is not generated")
def test_the_declared_fog_default_is_what_served_json_serves_except_the_two_documented_cells():
    """Fog, same criterion as wind: nothing is typed per airport.  LEMG (E-6, a rule fixed before it was computed, met only there) and LEMD (left as it
    was: its A0 evidence is the LVP event while the panel shows V800 N1) are the only cells that differ; both are derived below, not assumed."""
    served = _served_fog()
    raw = {e["cell"]: e for e in json.loads(sf.POSTHOC_PATH.read_text())["cells"]}
    for icao, arm in served.items():
        if icao in FOG_EXCEPTIONS:
            continue
        e = raw[f"{icao}|fog"]
        assert e["default_arm"] == arm and e["reason"] == "frozen_rule_default" and e["switch_arm"] == ("B" if arm == "A0" else "A0"), icao
        assert not e["post_hoc"]
    assert {i for i in served if raw[f"{i}|fog"]["default_arm"] != served[i]} == set(FOG_EXCEPTIONS)  # and nobody else
    assert raw["LEMG|fog"]["reason"] == "E-6" and raw["LEMD|fog"]["reason"] == "latest_model"
    # E-6 for LEMG: the declared rule holds in the descriptive results (interval of B minus the current model entirely below 0 and BSS(B vs C) > 0)
    s6 = {(c["icao"], c["risk"]): c for c in json.loads((REPO / "results" / "phase7" / "descriptive_lemd_lemg" / "summary.json").read_text())["cells"]}
    g = s6[("LEMG", "fog")]
    assert g["dbrier_ci_hi"] < 0 and g["bss_B_vs_C"] > 0 and g["decision"] == "B por defecto"
    d = s6[("LEMD", "fog")]
    assert d["decision"].startswith("no evaluable") and d["event"] == "LVP N1 morning"  # E-6 not met at LEMD: it does not move to B by E-6, and its A0 evidence is LVP
    assert "GCLP|fog" in {e["cell"] for e in json.loads(sf.POSTHOC_PATH.read_text())["superseded"] if e["default_arm"] == "C"}  # the climatology choice is history


def test_the_declared_defaults_are_the_sealed_rule_for_wind_and_fog_and_e3_is_history():
    d = sf.load_posthoc_defaults()
    fog_cells = {k for k in d if k.endswith("|fog")}
    assert fog_cells == {f"{i}|fog" for i in ("LEBL", "LEPA", "LEAL", "GCLP", "GCTS", "GCXO", "LEVC", "LEBB", "LEIB", "LEMD", "LEMG")}
    assert d["LEMG|fog"] == "B" and d["LEMD|fog"] == "B" and d["GCLP|fog"] == "A0" and d["GCXO|fog"] == "B"
    assert {k for k in d if k.endswith("|wind")} == {f"{i}|wind" for i in ("LEBL", "LEPA", "LEAL", "GCLP", "GCTS", "GCXO", "LEVC", "LEZL", "LEBB", "LEIB")}
    assert not {k for k in d if k in ("LEMD|wind", "LEMG|wind")}
    raw = json.loads(sf.POSTHOC_PATH.read_text())
    e3 = [e for e in raw["superseded"] if e["amendment"] == "E-3"]
    assert {e["cell"] for e in e3} == {"GCLP|wind", "GCXO|wind"}
    assert all(e["status"] == "superseded" and e["superseded_by"] == "latest_model" and e["default_arm"] == "C" for e in e3)
    assert {e["superseded_by"] for e in raw["superseded"] if e["amendment"] == "latest_model"} == {"frozen_rule_default"}
    assert sf.load_posthoc_flags() == set()  # no active entry is post hoc (GCLP fog, made knowing the test, is history since 2026-12-10); E-3 is history too


def test_a_switch_to_b_shows_the_series_and_tiles_of_b(day, built):
    a = built[0]["airports"]["GCLP"]["wind"]
    assert a["p"]["B"] == raw_series(day, "wind", "GCLP", "B")
    inside = [v for lead, v in zip(sch.WIND_LEADS, a["p"]["B"]) if lead < 72 and v is not None]
    assert max(t["max_p"] for t in a["tiles"]["B"]) == max(inside)  # the tiles cover leads 9-69 h
    assert [t["day"] for t in a["tiles"]["B"]] == [0, 1, 2]


# =========================================================================== traffic light (P3)
@pytest.mark.parametrize("p,color", [(None, "grey"), (0.0, "green"), (0.0999, "green"), (0.10, "amber"), (0.3999, "amber"),
                                     (0.40, "red"), (0.95, "red")])
def test_tile_color_thresholds(p, color):
    assert sf.tile_color(p) == color


def test_tiles_are_the_daily_maximum_with_times_climatology():
    leads = sch.WIND_LEADS
    a0 = [0.05] * len(leads)
    a0[leads.index(15)] = 0.12  # today (leads 9-21)
    a0[leads.index(30)] = 0.41  # tomorrow (24-45)
    a0[leads.index(72)] = 0.9  # lead 72 is the fourth day: no tile shows it
    c = [0.04] * len(leads)
    c[leads.index(30)] = 0.05
    tiles = sf.wind_tiles({"A0": a0}["A0"], c)
    assert tiles[0] == {"day": 0, "max_p": 0.12, "x_clim": 3.0, "color": "amber", "lead_h": 15, "peak_h": [15], "windows_h": [[15, 15]],
                        "clim_band": "above"}
    assert tiles[1] == {"day": 1, "max_p": 0.41, "x_clim": 8.2, "color": "red", "lead_h": 30, "peak_h": [30], "windows_h": [[30, 30]],
                        "clim_band": "above"}
    assert tiles[2]["max_p"] == 0.05 and tiles[2]["color"] == "green" and tiles[2]["x_clim"] == 1.25
    assert all(t["max_p"] != 0.9 for t in tiles)


def test_tiles_without_data_are_grey_and_none_is_not_filled_in():
    leads = sch.WIND_LEADS
    series = [None] * len(leads)
    series[leads.index(27)] = 0.2
    t = sf.wind_tiles(series, [0.05] * len(leads))
    assert t[0] == {"day": 0, "max_p": None, "x_clim": None, "color": "grey"}
    assert t[1]["max_p"] == 0.2 and t[1]["x_clim"] == 4.0 and t[2]["color"] == "grey"
    assert sf.wind_tiles(series, None)[1]["x_clim"] is None  # no C: no ratio
    assert sf.wind_tiles(series, [0.0] * len(leads))[1]["x_clim"] is None


# =========================================================================== no data: nothing is filled in (plan 5.3)
def test_airports_the_pass_does_not_seal_come_out_as_no_data(day, built):
    a = built[0]["airports"]
    for icao in ("LEMD", "LEMG"):
        assert a[icao]["status"] == "no_data" and a[icao]["reason"] and "wind" not in a[icao] and "fog" not in a[icao]


def test_the_two_madrid_malaga_airports_appear_when_the_capture_seals_them(day12):
    surface, notes = sf.build_surface(day12.paths, day12.pass_date)
    for icao in ("LEMD", "LEMG"):
        w = surface["airports"][icao]["wind"]
        assert w["event_id"] == "E3" and w["p"]["A0"] == raw_series(day12, "wind", icao, "A0")
        assert "fog" not in surface["airports"][icao]  # the fog manifest does not seal them
    assert notes == []


def _manifest(day, risk):
    return pin.read_manifest(day.paths, risk, day.pass_date)


def _with(man, data):
    return pin.SealedManifest(data, man.sha256, man.path)


def _assemble(day, wind, fog, cells=None, members=lambda i: None):
    cells = cells or {c["cell"]: c for c in pin.read_cells(day.paths)["cells"]}
    ev = pin.read_event_assignment(day.paths)
    return sf.assemble(day.pass_date, wind, fog, cells, ev, members, NO_DEFAULTS)


def test_a_lead_missing_in_the_manifest_is_none_and_never_filled(day):
    wind = _manifest(day, "wind")
    data = copy.deepcopy(wind.data)
    data["cases"] = [c for c in data["cases"] if not (c["site"] == "LEBL" and c["lead_h"] == 18)]
    surface, _ = _assemble(day, _with(wind, data), _manifest(day, "fog"))
    p = surface["airports"]["LEBL"]["wind"]["p"]["A0"]
    i = sch.WIND_LEADS.index(18)
    assert p[i] is None and sum(v is None for v in p) == 1
    assert p[:i] + p[i + 1:] == [v for k, v in zip(sch.WIND_LEADS, raw_series(day, "wind", "LEBL", "A0")) if k != 18]


def test_a_served_arm_missing_in_the_manifest_is_no_data_not_filled(day):
    wind, fog = _manifest(day, "wind"), _manifest(day, "fog")
    cells = {c["cell"]: dict(c) for c in pin.read_cells(day.paths)["cells"]}
    cells["LEBL|wind"]["served_arm"] = "B"
    cells["LEBL|fog"]["served_arm"] = "B"
    cells["LEPA|wind"]["served_arm"] = "B"
    data = copy.deepcopy(wind.data)
    for c in data["cases"]:
        if c["site"] in ("LEBL", "LEPA"):
            c["p"].pop("B")  # B is absent for these two airports
    fdata = copy.deepcopy(fog.data)
    for c in fdata["cases"]:
        if c["site"] == "LEBL":
            c["p"].pop("B")
    surface, notes = _assemble(day, _with(wind, data), _with(fog, fdata), cells)
    assert surface["airports"]["LEBL"] == {"status": "no_data", "reason": sf.NO_DATA_REASON}
    lepa = surface["airports"]["LEPA"]
    assert "wind" not in lepa and lepa["fog"]["served_arm"] == "A0"  # only the risk with no served arm disappears
    assert any("LEBL|wind" in n and "no data" in n for n in notes)
    assert surface["airports"]["LEAL"]["wind"]["served_arm"] == "A0"


def test_no_effective_event_means_no_wind(day):
    wind, fog = _manifest(day, "wind"), _manifest(day, "fog")
    cells = {c["cell"]: c for c in pin.read_cells(day.paths)["cells"]}
    ev = {**pin.read_event_assignment(day.paths), "LEAL": None}
    surface, notes = sf.assemble(day.pass_date, wind, fog, cells, ev, lambda i: None, NO_DEFAULTS)
    assert "wind" not in surface["airports"]["LEAL"] and "fog" in surface["airports"]["LEAL"]
    assert any("LEAL|wind" in n for n in notes)


def test_without_a_fog_manifest_the_wind_still_shows(day):
    surface, _ = _assemble(day, _manifest(day, "wind"), None)
    assert all("fog" not in a for a in surface["airports"].values())
    assert surface["airports"]["LEBL"]["wind"]["served_arm"] == "A0"


def test_a_cell_missing_from_cells_json_is_left_out_with_a_note(day):
    cells = {c["cell"]: c for c in pin.read_cells(day.paths)["cells"] if c["cell"] != "LEIB|wind"}
    surface, notes = _assemble(day, _manifest(day, "wind"), _manifest(day, "fog"), cells)
    assert "wind" not in surface["airports"]["LEIB"] and any("LEIB|wind" in n for n in notes)


# =========================================================================== components per runway end (hand cases)
def comp(speed, direction, bearing, vrb=None):
    x, t = sf.end_components(np.array([speed], float), np.array([direction], float), bearing, vrb)
    return round(float(x[0]), 6), round(float(t[0]), 6)


def test_components_hand_cases():
    assert comp(20, 90, 90) == (0.0, 0.0)  # head wind on the end: no crosswind, no tailwind
    assert comp(20, 270, 90) == (0.0, 20.0)  # straight tailwind
    assert comp(20, 0, 90) == (20.0, 0.0)  # pure crosswind from the left
    assert comp(20, 180, 90) == (20.0, 0.0)  # pure crosswind from the right (absolute value)
    x, t = comp(10, 135, 90)  # 45 deg off the nose: head-and-cross, no tail
    assert x == pytest.approx(10 * np.sin(np.pi / 4), abs=1e-5) and t == 0.0
    x, t = comp(10, 225, 90)  # 135 deg off: tailwind and crosswind
    assert x == pytest.approx(7.071068, abs=1e-5) and t == pytest.approx(7.071068, abs=1e-5)
    assert comp(15, 123, 90, vrb=True) == (15.0, 15.0)  # variable wind: both are the speed (frozen rule)


def test_components_equal_the_frozen_function_on_every_case():
    rng = np.random.default_rng(3)
    g, d = rng.uniform(0, 40, 200), rng.uniform(0, 360, 200)
    for b in (18.98, 65.57, 245.59, 359.76):
        xw, tw = cs._components(g, d, [b])
        x, t = sf.end_components(g, d, b)
        assert np.array_equal(x, xw[0]) and np.array_equal(t, tw[0])


def test_circular_median_wraps_around_north():
    assert sf.circular_median([350, 355, 10, 5, 0]) == 0.0
    assert sf.circular_median([90, 100, 110]) == 100.0
    assert sf.circular_median([np.nan]) is None and sf.circular_median([]) is None
    assert sf.circular_median([359.96]) == 0.0  # rounding never leaves the [0, 360) range


def _members(rows):
    """rows: (lead, speed kt, direction FROM deg, gust kt) -> u10, v10, gust in m/s."""
    out = []
    for lead, s, d, g in rows:
        r = np.radians(d)
        out.append({"lead_h": lead, "u10": -s * KT * np.sin(r), "v10": -s * KT * np.cos(r), "gust": g * KT})
    return pd.DataFrame(out)


def test_member_block_statistics_by_hand():
    ends = [sf.End("09", 90.0, True), sf.End("27", 270.0, True)]
    rows = [(9, 10, 90, 10), (9, 20, 90, 20), (9, 30, 90, 30), (9, 40, 90, 40), (12, 10, 0, 25)]
    blk = sf.member_block(_members(rows), ends, leads=(9, 12, 15))
    assert blk["n"] == [4, 1, 0]
    assert blk["speed_kt"]["med"] == [25.0, 10.0, None]  # median of 10, 20, 30, 40
    assert blk["speed_kt"]["p10"][0] == 13.0 and blk["speed_kt"]["p90"][0] == 37.0  # np.percentile, linear
    assert blk["gust_kt"]["med"][1] == 25.0 and blk["dir_deg"] == [90.0, 0.0, None]
    # wind from 090 at lead 9: head wind on 09 (no cross, no tail), tail wind on 27 (the gust speed)
    assert blk["ends"]["09"]["xw"]["med"][0] == 0.0 and blk["ends"]["09"]["tw"]["med"][0] == 0.0
    assert blk["ends"]["27"]["tw"]["med"][0] == 25.0 and blk["ends"]["27"]["tw"]["p90"][0] == 37.0
    # at lead 12 the wind is from the north, gust 25 kt: crosswind 25 on both ends
    assert blk["ends"]["09"]["xw"]["med"][1] == 25.0 and blk["ends"]["27"]["xw"]["med"][1] == 25.0
    assert blk["ends"]["09"]["xw"]["med"][2] is None  # no members: no value


def test_member_block_uses_the_mean_speed_for_the_mean_wind_event_and_ignores_undefined_members():
    ends = [sf.End("24", 242.1, True)]
    rows = [(9, 10, 242.1 - 180, 30), (9, 10, 242.1 - 180, 30)]  # tail wind of 10 kt mean, 30 kt gust
    df = _members(rows)
    df.loc[1, "gust"] = np.nan  # a member with no gust: no gust speed, no component of the gust
    gust = sf.member_block(df, ends, leads=(9,))
    mean = sf.member_block(df, ends, leads=(9,), use_mean_speed=True)
    assert gust["n"] == [2] and gust["gust_kt"]["med"] == [30.0] and gust["ends"]["24"]["tw"]["med"] == [30.0]
    assert mean["ends"]["24"]["tw"]["med"] == [10.0]
    assert sf.member_block(pd.DataFrame(columns=["lead_h", "u10", "v10", "gust"]), ends) is None


def test_members_of_the_synthetic_day_are_pooled_ifs_plus_gefs(day, built):
    m = built[0]["airports"]["LEBL"]["wind"]["members"]
    assert m["n"] == [82] * 22  # 51 IFS + 31 GEFS, every member weighing the same
    assert set(m["ends"]) == {"02", "20", "06L", "24R", "06R", "24L"}
    assert all(a <= b <= c for a, b, c in zip(m["speed_kt"]["p10"], m["speed_kt"]["med"], m["speed_kt"]["p90"]))
    df = sf.pooled_members(day.paths, "LEBL", day.pass_date)
    sp, gs, dr = cs.member_speed_dir(df["u10"], df["v10"], df["gust"])
    sel = (df["lead_h"] == 9).to_numpy()
    assert m["speed_kt"]["med"][0] == round(float(np.percentile(sp[sel], 50)), 1)
    x, _ = cs._components(gs[sel], dr[sel], [245.59])
    assert m["ends"]["24R"]["xw"]["p90"][0] == round(float(np.percentile(x[0], 90)), 1)


def test_the_size_is_inside_the_budget(day12):
    n = len(sch.dumps(sf.build_surface(day12.paths, day12.pass_date)[0]))
    assert n <= 400_000  # plan 7.1: surface.js of one day <= 0.4 MB


# =========================================================================== runway ends
def test_reciprocal_designators():
    assert [sf.reciprocal(d) for d in ("06L", "24R", "18", "36", "13", "31", "03R", "21L", "02", "20")] == \
        ["24R", "06L", "36", "18", "31", "13", "21L", "03R", "20", "02"]
    with pytest.raises(sf.SurfaceError):
        sf.reciprocal("40")


EXPECTED_PAIRS = {
    "LEMD": [("14L", "32R"), ("14R", "32L"), ("18L", "36R"), ("18R", "36L")],
    "LEMG": [("12", "30"), ("13", "31")],
    "LEBL": [("02", "20"), ("06L", "24R"), ("06R", "24L")],
    "LEPA": [("06L", "24R"), ("06R", "24L")],
    "LEAL": [("10", "28")], "GCLP": [("03L", "21R"), ("03R", "21L")], "GCTS": [("07", "25")], "GCXO": [("12", "30")],
    "LEVC": [("12", "30")], "LEZL": [("09", "27")], "LEBB": [("10", "28"), ("12", "30")], "LEIB": [("06", "24")],
}


@pytest.mark.parametrize("icao", sch.AIRPORTS)
def test_runway_ends_are_paired_with_their_reciprocal_in_the_12_airports(icao):
    pairs = sf.runway_pairs(icao)
    assert pairs == EXPECTED_PAIRS[icao]
    flat = [d for p in pairs for d in p]
    assert sorted(flat) == sorted(e.designator for e in sf.airport_ends(icao))  # every end in exactly one pair
    b = {e.designator: e.bearing for e in sf.airport_ends(icao)}
    for x, y in pairs:
        assert abs(abs(b[x] - b[y]) - 180.0) <= sf.RECIPROCAL_TOL_DEG


def test_a_pair_that_is_not_reciprocal_stops(monkeypatch):
    bad = [sf.End("09", 90.0, True), sf.End("27", 300.0, True)]
    monkeypatch.setattr(sf, "airport_ends", lambda icao, runways=None: bad)
    with pytest.raises(sf.SurfaceError, match="not reciprocal"):
        sf.runway_pairs("LEZL")
    monkeypatch.setattr(sf, "airport_ends", lambda icao, runways=None: bad[:1])
    with pytest.raises(sf.SurfaceError, match="no reciprocal"):
        sf.runway_pairs("LEZL")


@pytest.mark.parametrize("icao", [i for i in sch.AIRPORTS if i not in ("LEMD", "LEMG")])
def test_event_ends_match_the_bearings_of_the_event_spec(icao):
    for eid in cs.event_ids(icao):
        spec = cs.event_spec(icao, eid)
        b = {e.designator: e.bearing for e in sf.airport_ends(icao)}
        got = sorted(b[d] for d in sf.event_ends(icao, eid))
        assert got == pytest.approx(sorted(spec.bearings), abs=1e-9), (icao, eid)


def test_event_ends_of_lemd_and_lemg_are_the_frozen_core_ends():
    from awr.crosswind import PREFERENTIAL
    for icao in ("LEMD", "LEMG"):
        assert tuple(sf.event_ends(icao, "E3")) == PREFERENTIAL[icao].core_ends
    with pytest.raises(sf.SurfaceError):
        sf.event_ends("LEBL", "nonsense")


def test_the_ends_of_the_surface_file_are_the_ends_of_the_airport(day12):
    surface, _ = sf.build_surface(day12.paths, day12.pass_date)
    for icao, a in surface["airports"].items():
        assert set(a["wind"]["members"]["ends"]) == {e.designator for e in sf.airport_ends(icao)}, icao


# =========================================================================== isolation and privacy (plan 5.4)
def test_surface_module_opens_nothing_closed_and_writes_nothing():
    src = (REPO / "awr" / "panel" / "surface.py").read_text()
    tree = ast.parse(src)
    mods = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module} | \
           {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    banned = ("awr.prospective_eval", "awr.prospective_blind", "awr.m4_entry", "awr.custody")
    assert not [m for m in mods if m.startswith(banned)]
    assert "test_predictions" not in src and "open(" not in src and "write_text" not in src and "to_parquet" not in src


def test_nothing_private_in_the_file(built):
    sch.assert_public(built[0])
    assert "/Users/" not in sch.dumps(built[0])


# =========================================================================== window of maximum risk and climatology in words
def test_the_windows_of_maximum_risk_are_the_runs_near_the_peak():
    leads = sch.WIND_LEADS
    p = [0.02] * len(leads)
    for lead, v in ((27, 0.30), (30, 0.40), (33, 0.38), (36, 0.20), (39, 0.40)):  # tomorrow: two leads tie at the maximum
        p[leads.index(lead)] = v
    t = sf.wind_tiles(p, [0.05] * len(leads))[1]
    assert t["max_p"] == 0.40 and t["lead_h"] == 30 and t["peak_h"] == [30, 39]  # the ties, all of them
    assert t["windows_h"] == [[30, 33], [39, 39]]  # 0.38 >= 0.9 x 0.40; 0.30 and 0.20 are not: two runs, the dip between is not hidden
    assert sf.WINDOW_FRAC == 0.9


def test_clim_band_thresholds_are_documented_and_exact():
    assert (sf.CLIM_ABOVE, sf.CLIM_BELOW) == (1.5, 0.67)
    for x, band in ((None, None), (3.0, "above"), (1.5, "above"), (1.49, "normal"), (1.0, "normal"), (0.68, "normal"), (0.67, "below"),
                    (0.0, "below")):
        assert sf.clim_band(x) == band, x
    t = sf.wind_tiles([0.1] * len(sch.WIND_LEADS), [0.1] * len(sch.WIND_LEADS))
    assert t[0]["x_clim"] == 1.0 and t[0]["clim_band"] == "normal"
    assert "clim_band" not in sf.wind_tiles([0.1] * len(sch.WIND_LEADS), None)[0]  # no climatology, no words


def test_fog_tiles_have_the_band_and_no_hourly_window(built):
    f = built[0]["airports"]["LEBL"]["fog"]
    t = f["tiles"]["A0"][0]
    assert "peak_h" not in t and "windows_h" not in t  # one probability for the night: nothing hourly
    assert t["clim_band"] == sf.clim_band(t["x_clim"])


def test_the_surface_tiles_carry_the_window_and_the_band(built):
    w = built[0]["airports"]["LEBL"]["wind"]
    for arm, tiles in w["tiles"].items():
        for t in tiles:
            if t["max_p"] is None:
                continue
            assert t["lead_h"] in t["peak_h"] and all(any(a <= lead <= b for a, b in t["windows_h"]) for lead in t["peak_h"])
            assert all(t["day"] == lead // 24 for run in t["windows_h"] for lead in run)
            assert t["clim_band"] == sf.clim_band(t["x_clim"])
            series = w["p"][arm]
            for lead in t["peak_h"]:
                assert series[sch.WIND_LEADS.index(lead)] == t["max_p"]


# =========================================================================== peak crosswind of the day, against the event's limit
def _frame(rows):
    """``rows``: (lead, member id, speed kt, direction deg) -> the pooled frame (no gust above the wind: gust speed = speed)."""
    lead, mid, spd, ang = zip(*rows)
    spd, ang = np.array(spd, float) * KT, np.radians(np.array(ang, float))
    return pd.DataFrame({"lead_h": lead, "mid": mid, "u10": -spd * np.sin(ang), "v10": -spd * np.cos(ang), "gust": spd})


def test_event_metric_per_kind_of_event():
    assert sf.event_metric("GCLP", "comun_20_10")["scope"] == "best_end" and sf.event_metric("GCLP", "comun_15_10")["limit_kt"] == 15.0
    lebl = sf.event_metric("LEBL", "aip_lebl_dia")
    assert (lebl["quantity"], lebl["scope"], lebl["limit_kt"], lebl["window"]) == ("crosswind", "worst_event_end", 20.0, (7, 23))
    lepa = sf.event_metric("LEPA", "aip_lepa_cola")  # an AIP event with a tailwind limit only
    assert (lepa["quantity"], lepa["limit_kt"]) == ("tailwind", 10.0)
    assert sf.event_metric("LEIB", "aip_leib_cola_medio")["mean"] is True
    e3 = sf.event_metric("LEMD", "E3")
    assert (e3["limit_kt"], e3["window"]) == (20.0, (7, 23))


def test_day_peak_is_the_median_and_p90_of_the_largest_value_of_each_member():
    # LEBL, ends 24L/24R (bearing ~245.6): a wind from 335.6 deg is pure crosswind; 4 members, all hours of day 1 in the local window
    d = 335.6
    rows = []
    for mid, peak in enumerate((10.0, 14.0, 18.0, 30.0)):
        rows += [(24, mid, 5.0, d), (30, mid, peak, d), (33, mid, 6.0, d)]
        rows += [(9, mid, 40.0, d)]  # day 0 is far above, to show the days are kept apart
    ap = built_ends("LEBL")
    peak = sf.day_peak_spec("LEBL", "aip_lebl_dia", None, sf.utc("2026-12-15"), [])
    out = sf._day_peak(_frame(rows), ap, *_speeds(_frame(rows)), peak, sch.WIND_LEADS)
    d1 = out[1]
    assert d1["n"] == 4 and d1["limit_kt"] == 20.0 and d1["quantity"] == "crosswind" and d1["basis"] == "members_raw"
    assert d1["med"] == pytest.approx(np.percentile([10, 14, 18, 30], 50), abs=0.1)
    assert d1["p90"] == pytest.approx(np.percentile([10, 14, 18, 30], 90), abs=0.1)
    assert out[0]["med"] == pytest.approx(40.0, abs=0.1)
    assert out[2]["n"] == 0 and out[2]["med"] is None and out[2]["p90"] is None  # no members that day: no number


def built_ends(icao):
    return sf.airport_ends(icao)


def _speeds(frame):
    speed, gspd, direction = cs.member_speed_dir(frame["u10"].to_numpy(float), frame["v10"].to_numpy(float), frame["gust"].to_numpy(float))
    return gspd, speed, direction


def test_day_peak_respects_the_local_hours_of_the_event_and_the_best_end():
    d = 335.6
    # LEBL day configuration: 07-23 local (Madrid, UTC+1 in December): 22:00 UTC is 23 local and is out; 21:00 UTC (22 local) is in
    rows = [(21, 0, 8.0, d), (21, 1, 9.0, d)] + [(24, 0, 30.0, d), (24, 1, 30.0, d)]  # lead 24 on 2026-12-16 00 UTC: 01 local, out
    peak = sf.day_peak_spec("LEBL", "aip_lebl_dia", None, sf.utc("2026-12-15"), [])
    out = sf._day_peak(_frame(rows), sf.airport_ends("LEBL"), *_speeds(_frame(rows)), peak, sch.WIND_LEADS)
    assert out[0]["med"] == pytest.approx(8.5, abs=0.1) and out[1]["n"] == 0
    # common indicator: the smallest crosswind of the usable ends, here GCLP (03L/03R and 21L/21R, parallel)
    peak2 = sf.day_peak_spec("GCLP", "comun_20_10", None, sf.utc("2026-12-15"), [])
    assert peak2["scope"] == "best_end"
    ends = [e for e in sf.airport_ends("GCLP")]
    brg = ends[0].bearing
    f = _frame([(9, 0, 25.0, brg + 90.0)])  # a 25 kt crosswind on the first end's axis; the reciprocal axis has the same crosswind
    res = sf._day_peak(f, ends, *_speeds(f), peak2, sch.WIND_LEADS)
    assert res[0]["med"] == pytest.approx(25.0, abs=0.2)


def test_day_peak_is_in_the_member_block_and_validates(day12, tmp_path):
    surface, notes = sf.build_surface(day12.paths, day12.pass_date)
    sch.validate("surface", surface)
    for icao, a in surface["airports"].items():
        if a["status"] != "ok":
            continue
        m = a["wind"]["members"]
        assert [r["day"] for r in m["day_peak"]] == [0, 1, 2], icao
        for r in m["day_peak"]:
            assert r["n"] == 82 or (icao in ("LEBL", "LEMD") and r["n"] in (0, 82))  # 51 IFS + 31 GEFS members, or none in the local hours
            assert r["basis"] == "members_raw" and r["limit_kt"] in (10.0, 20.0, 5.0)
    assert notes == []


def test_day_peak_without_member_ids_is_left_out_not_invented():
    frame = _frame([(9, 0, 10.0, 0.0)]).drop(columns="mid")
    blk = sf.member_block(frame, sf.airport_ends("GCLP"), peak=sf.day_peak_spec("GCLP", "comun_20_10", None, sf.utc("2026-12-15"), []))
    assert "day_peak" not in blk


# =========================================================================== fraction of raw members that meet the event, per model
def _by_model(rows, icao="LEBL", event="aip_lebl_dia"):
    frame = _frame(rows)
    gspd, speed, direction = _speeds(frame)
    peak = sf.day_peak_spec(icao, event, None, sf.utc("2026-12-15"), [])
    return sf._by_model(frame, speed, gspd, direction, peak, sch.WIND_LEADS)


def test_by_model_is_the_fraction_of_each_models_members_that_meet_the_event():
    d = 335.6  # pure crosswind on the end 24L/24R of LEBL: the speed is the crosswind (20 kt is the limit; the event needs more)
    # lead 30 (day 1, 07:00 local-ish): IFS ids 0-3 (3 of 4 over the limit), GEFS ids 1000-1001 (none).  Lead 33: IFS 1 of 4.
    rows = []
    for mid, (a, b) in zip((0, 1, 2, 3), ((25, 5), (30, 25), (21, 5), (10, 5))):
        rows += [(30, mid, a, d), (33, mid, b, d)]
    for mid in (1000, 1001):
        rows += [(30, mid, 8.0, d), (33, mid, 9.0, d)]
    out = _by_model(rows)
    i30, i33 = sch.WIND_LEADS.index(30), sch.WIND_LEADS.index(33)
    assert out["ifs"]["frac"][i30] == 0.75 and out["ifs"]["n"][i30] == 4 and out["ifs"]["frac"][i33] == 0.25
    assert out["gefs"]["frac"][i30] == 0.0 and out["gefs"]["n"][i30] == 2  # a model with members and no event: 0, not null
    assert out["ifs"]["day_frac"][1] == 0.75 and out["ifs"]["day_n"][1] == 4  # the day: members that meet it at some lead of the day
    assert out["gefs"]["day_frac"][1] == 0.0 and out["ifs"]["day_frac"][0] is None and out["ifs"]["day_n"][0] == 0
    assert out["ifs"]["frac"][sch.WIND_LEADS.index(9)] is None and out["ifs"]["n"][sch.WIND_LEADS.index(9)] == 0  # no member at that lead: null


def test_by_model_hours_outside_the_event_window_and_a_missing_model_are_null():
    d = 335.6
    # lead 24 is 2026-12-16 00 UTC = 01 local: outside the 07-23 window of the LEBL day event
    out = _by_model([(24, 0, 30.0, d), (30, 0, 30.0, d)])
    assert out["ifs"]["frac"][sch.WIND_LEADS.index(24)] is None and out["ifs"]["n"][sch.WIND_LEADS.index(24)] == 0
    assert out["ifs"]["frac"][sch.WIND_LEADS.index(30)] == 1.0
    assert out["gefs"] is None  # no GEFS member at all: null, not 0


def test_by_model_in_the_real_surface_validates_and_counts_the_members_of_each_model(day12):
    surface, _ = sf.build_surface(day12.paths, day12.pass_date)
    sch.validate("surface", surface)
    for icao, a in surface["airports"].items():
        bm = a["wind"]["members"]["by_model"]
        assert set(bm) == {"ifs", "gefs"}
        for name, size in (("ifs", 51), ("gefs", 31)):
            b = bm[name]
            assert b is not None and max(b["n"]) <= size and max(b["day_n"]) <= size, (icao, name)
            assert all((f is None) == (n == 0) for f, n in zip(b["frac"], b["n"]))
    bad = copy.deepcopy(surface)
    bad["airports"]["LEBL"]["wind"]["members"]["by_model"]["ifs"]["frac"][0] = 0.5  # a fraction where no member is counted
    bad["airports"]["LEBL"]["wind"]["members"]["by_model"]["ifs"]["n"][0] = 0
    with pytest.raises(sch.PanelSchemaError, match="null exactly"):
        sch.validate("surface", bad)

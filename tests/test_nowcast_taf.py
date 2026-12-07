"""TAF to probability (protocol 15.5 and docs/taf_nowcast_protocol.md).  Synthetic texts only."""
from __future__ import annotations

import hashlib
import json

import numpy as np
import pytest
from test_nowcast_live import HALF, T0, Artifact, Clock, Sources, at, emitter, manifest

from awr import crosswind_spain
from awr.custody import PHASE7_AIRPORTS
from awr.nowcast import live, taf
from awr.nowcast.labels import wind_event
from awr.nowcast.tramo import utc

# t0 = 2027-01-12 09:20 UTC: t_cut 09:12, the window of lead k is (09:20 + k - 1 h, 09:20 + k h]
CLEAR = "TAF LEBB 120800Z 1209/1315 00000KT 9999 FEW030"


def entry(raw, icao="LEBB", issued="2027-01-12T08:00:00.000Z"):
    return {"icaoId": icao, "issueTime": issued, "rawTAF": raw, "validTimeFrom": 0, "validTimeTo": 1}


def body(*entries):
    return json.dumps(list(entries))


def probabilities(text, risk="fog", icao="LEBB", t0=T0, leads=(1, 2, 3, 4, 5, 6)):
    keys = {"wind": [], "fog": []} | {risk: [[icao, lead] for lead in leads]}
    values, reports = taf.probabilities(text, keys, t0)
    return [values[risk, icao, lead] for lead in leads], reports[icao]["status"]


def fog(raw, **kwargs):
    return probabilities(body(entry(raw)), **kwargs)[0]


# --------------------------------------------------------------------------- the event of a state
@pytest.mark.parametrize(("vis", "p"), [("0350", 1.0), ("0750", 1.0), ("0800", 0.0), ("9999", 0.0), ("CAVOK", 0.0)])
def test_fog_is_prevailing_visibility_strictly_below_800_m(vis, p):
    assert fog(f"TAF LEBB 120800Z 1209/1315 00000KT {vis} VV001") == [p] * 6


def _wind_case(speed, gust="", direction=None, icao="LEBB"):
    spec = wind_event(icao)
    direction = "VRB" if direction is None else f"{direction:03d}"
    raw = f"TAF {icao} 120800Z 1209/1315 {direction}{speed:02d}{gust}KT 9999"
    return probabilities(body(entry(raw, icao=icao)), risk="wind", icao=icao, leads=[1])[0][0], spec


@pytest.mark.parametrize("icao", PHASE7_AIRPORTS)
def test_wind_is_judged_with_the_indicator_of_the_labels_with_the_gust_and_vrb(icao):
    spec = wind_event(icao)
    for direction in range(0, 360, 30):
        for speed, gust in ((5, ""), (15, ""), (15, "G45"), (45, "")):
            g = float(speed if spec.use_mean_speed or not gust else gust[1:])
            expected = float(crosswind_spain.indicator(spec, g, float(direction), False))
            assert _wind_case(speed, gust, direction, icao)[0] == expected, (direction, speed, gust)
    for speed in (3, 45):
        assert _wind_case(speed, icao=icao)[0] == float(crosswind_spain.indicator(spec, speed, np.nan, True))


def test_metres_per_second_are_converted_and_p99_is_99():
    def wind(token):
        return probabilities(body(entry(f"TAF LEBB 120800Z 1209/1315 {token} 9999")), risk="wind", leads=[1])[0][0]

    assert (wind("VRB05KT"), wind("VRB30MPS"), wind("VRBP99KT")) == (0.0, 1.0, 1.0)


# --------------------------------------------------------------------------- groups and weights
@pytest.mark.parametrize(("group", "p"), [
    ("TEMPO", 0.5), ("PROB30", 0.3), ("PROB30 TEMPO", 0.3), ("PROB40", 0.4), ("PROB40 TEMPO", 0.4),
])
def test_the_weight_of_each_overlay(group, p):
    assert fog(f"{CLEAR} {group} 1209/1315 0300 FG") == [p] * 6


def test_the_probability_is_the_largest_weight_never_a_union():
    assert fog(f"{CLEAR} PROB30 1209/1315 0300 TEMPO 1209/1315 0300 PROB40 1209/1315 0300") == [0.5] * 6


def test_a_group_counts_only_if_in_force_30_minutes_of_the_window():
    # window of lead 1: (09:20, 10:20]; of lead 2: (10:20, 11:20]
    assert fog(f"{CLEAR} TEMPO 1210/1211 0300")[:3] == [0.0, 0.5, 0.0]  # 20 min of lead 1, 40 of lead 2


@pytest.mark.parametrize(("change", "p"), [("FM121150", 1.0), ("FM121149", 0.0)])
def test_29_minutes_do_not_count_and_30_do(change, p):
    assert fog(f"TAF LEBB 120800Z 1209/1315 00000KT 0300 {change} 00000KT 9999", leads=[3]) == [p]


def test_fm_replaces_every_element_from_its_time():
    raw = "TAF LEBB 120800Z 1209/1315 00000KT 0300 FM121150 00000KT 9999"
    # (10:20, 11:20] still fog; (11:20, 12:20] holds 30 min of each: both prevail; then clear
    assert fog(raw) == [1.0, 1.0, 1.0, 0.0, 0.0, 0.0]


def test_becmg_counts_the_old_and_the_new_state_during_the_transition():
    onset = f"{CLEAR} BECMG 1211/1213 0300"
    assert fog(onset) == [0.0, 0.0, 1.0, 1.0, 1.0, 1.0]  # new from 11:00 on
    clearing = "TAF LEBB 120800Z 1209/1315 00000KT 0300 BECMG 1211/1213 9999"
    assert fog(clearing) == [1.0, 1.0, 1.0, 1.0, 0.0, 0.0]  # old until 13:00


def test_becmg_keeps_the_elements_it_does_not_state():
    assert fog("TAF LEBB 120800Z 1209/1315 00000KT 0300 BECMG 1209/1210 36005KT") == [1.0] * 6


# no state of lead 1, (09:20, 10:20], lasts 30 min
THREE = ("TAF LEBB 120800Z 1209/1315 00000KT 0300 FM120940 00000KT 0300 FM121000 00000KT 0300 "
         "FM121020 00000KT 9999")


def test_an_overlay_inherits_at_each_instant_what_it_does_not_state():
    assert fog(THREE, leads=[1]) == [0.0]
    assert fog(f"{THREE} TEMPO 1209/1315 BKN010", leads=[1]) == [0.5]
    assert fog(f"{THREE} PROB40 TEMPO 1209/1315 BKN010", leads=[1]) == [0.4]
    assert fog(f"{THREE} TEMPO 1209/1315 9999", leads=[1]) == [0.0]  # it states its own visibility


def test_the_inherited_state_crosses_fm_and_becmg():
    clouds = "TEMPO 1209/1315 BKN010"
    fm = "TAF LEBB 120800Z 1209/1315 00000KT 0300 FM120930 00000KT 9999"
    assert fog(f"{fm} {clouds}") == [0.5, 0.0, 0.0, 0.0, 0.0, 0.0]  # 10 min of the fog before the FM
    onset = f"{CLEAR} BECMG 1210/1212 0300"
    assert (fog(onset, leads=[1]), fog(f"{onset} {clouds}", leads=[1])) == ([0.0], [0.5])
    clearing = "TAF LEBB 120800Z 1209/1315 00000KT 0300 BECMG 1209/1210 9999"
    text = body(entry(f"{clearing} {clouds}"))  # (09:50, 10:50]: the old state lasts until 10:00
    assert probabilities(text, t0=T0 + HALF, leads=[1, 2])[0] == [0.5, 0.0]


def test_only_the_instants_of_the_overlap_are_inherited():
    raw = "TAF LEBB 120800Z 1209/1315 00000KT 0300 FM121000 00000KT 9999 TEMPO 1210/1215 BKN010"
    assert probabilities(body(entry(raw)), t0=T0 + HALF, leads=[1])[0] == [0.0]  # the fog ended before the TEMPO


def test_an_overlay_of_visibility_inherits_the_wind():
    raw = ("TAF LEBB 120800Z 1209/1315 VRB45KT 9999 FM120940 VRB45KT 9999 FM121000 VRB45KT 9999 "
           "FM121020 00000KT 9999 TEMPO 1209/1315 4000")
    assert probabilities(body(entry(raw)), risk="wind", leads=[1])[0] == [0.5]


@pytest.mark.parametrize("tempo", [0.3, 0.7])
def test_the_tempo_weight_moves_only_the_cases_whose_maximum_comes_from_a_tempo(tempo):
    cases = {  # text: (sealed, with the other TEMPO weight)
        f"{CLEAR} TEMPO 1209/1315 0300": (0.5, tempo),
        f"{THREE} TEMPO 1209/1315 BKN010": (0.5, tempo),
        f"{CLEAR} PROB30 TEMPO 1209/1315 0300": (0.3, 0.3),
        f"{CLEAR} PROB40 1209/1315 0300": (0.4, 0.4),
        f"{CLEAR} PROB40 1209/1315 0300 TEMPO 1209/1315 0300": (0.5, max(0.4, tempo)),
        "TAF LEBB 120800Z 1209/1315 00000KT 0300 TEMPO 1209/1315 0200": (1.0, 1.0),
        CLEAR: (0.0, 0.0),
    }
    keys = {"wind": [], "fog": [["LEBB", 1]]}
    for raw, (sealed, other) in cases.items():
        text = body(entry(raw))
        assert taf.probabilities(text, keys, T0)[0]["fog", "LEBB", 1] == sealed, raw
        assert taf.probabilities(text, keys, T0, tempo=tempo)[0]["fog", "LEBB", 1] == other, raw


def test_hour_24_and_the_change_of_month():
    raw = "TAF LEBB 311700Z 3118/0124 00000KT 9999 TEMPO 3124/0106 0300"
    text = body(entry(raw, issued="2027-01-31T17:00:00Z"))
    assert probabilities(text, t0=utc("2027-01-31 23:50Z"), leads=[1, 6])[0] == [0.5, 0.5]


def test_a_window_outside_the_validity_has_no_taf():
    raw = "TAF LEBB 120800Z 1210/1214 00000KT 9999"
    assert fog(raw) == [None, 0.0, 0.0, 0.0, None, None]


def test_rmk_and_the_temperatures_are_not_read():
    assert fog(f"{CLEAR} TX12/1214Z TN01/1306Z WS020/24040KT RMK 0100 TEMPO") == [0.0] * 6


# --------------------------------------------------------------------------- which report, AMD, COR, absences
def test_amd_and_cor_are_the_taf_of_the_case():
    old = entry(CLEAR)
    for kind in ("AMD", "COR"):
        new = entry(f"TAF {kind} LEBB 120900Z 1209/1315 00000KT 0300", issued="2027-01-12T09:00:00Z")
        for text in (body(old, new), body(new, old)):
            assert probabilities(text) == ([1.0] * 6, "used")
        same_time = entry(f"TAF {kind} LEBB 120800Z 1209/1315 00000KT 0300")
        for text in (body(old, same_time), body(same_time, old)):
            assert probabilities(text) == ([1.0] * 6, "used")


def test_a_bulletin_issued_after_the_cut_is_never_read():
    old = entry("TAF LEBB 120800Z 1209/1315 00000KT 0300")
    late_text = entry("TAF AMD LEBB 120913Z 1209/1315 00000KT 9999")  # t_cut 09:12
    late_field = entry("TAF AMD LEBB 120900Z 1209/1315 00000KT 9999", issued="2027-01-12T09:13:00Z")
    for late in (late_text, late_field):
        assert probabilities(body(old, late)) == ([1.0] * 6, "used")
        assert probabilities(body(late)) == ([None] * 6, "not_issued")
    on_the_cut = entry("TAF AMD LEBB 120912Z 1209/1315 00000KT 9999", issued="2027-01-12T09:12:00Z")
    assert probabilities(body(old, on_the_cut))[0] == [0.0] * 6


@pytest.mark.parametrize("raw", ["TAF AMD LEBB", "TAF COR LEBB 1209", "", None])
def test_a_report_issued_after_the_cut_is_discarded_before_its_text_is_read(raw):
    older = entry("TAF LEBB 120800Z 1209/1315 00000KT 0300")
    late = entry(raw, issued="2027-01-12T09:13:00Z")
    for text in (body(older, late), body(late, older)):
        assert probabilities(text) == ([1.0] * 6, "used")
    assert probabilities(body(late)) == ([None] * 6, "not_issued")


@pytest.mark.parametrize(("raw", "status"), [
    ("TAF LEBB 120900Z NIL", "nil"),
    ("TAF AMD LEBB 120900Z 1209/1315 CNL", "cnl"),
    ("TAF LEBB 120900Z 1209/1315 00000KT", "unreadable"),  # no visibility
    ("TAF LEBB 120900Z 1209/1315 9999", "unreadable"),  # no wind
    ("TAF LEBB 120900Z 1209/1315 /////KT 9999", "unreadable"),
    ("TAF LEBB 120900Z 1209/1315 00000KT P6SM", "unreadable"),
    ("TAF LEBB 120900Z 1209/1315 00000KT 9999 TEMPO 0300", "unreadable"),
    ("TAF LEBB 120900Z 1209/1315 00000KT 9999 PROB50 1210/1212 0300", "unreadable"),
    ("TAF LEBB 120900Z 1209/1315 00000KT 9999 FM121100 9999", "unreadable"),
    ("TAF LEBB 120900Z 1209/1315 00000KT 9999 0300", "unreadable"),  # two visibilities: an indicator was lost
    ("TAF LEMD 120900Z 1209/1315 00000KT 9999", "unreadable"),  # another station
])
def test_nil_cnl_and_unreadable_leave_no_taf_and_no_fallback_to_the_older_one(raw, status):
    older = entry("TAF LEBB 120800Z 1209/1315 00000KT 0300")
    text = body(older, entry(raw, issued="2027-01-12T09:00:00Z"))
    assert probabilities(text) == ([None] * 6, status)


def test_absent_airport_no_capture_and_a_bad_response():
    assert probabilities(body(entry(CLEAR, icao="LEMD")))[1] == "absent"
    assert probabilities(None) == ([None] * 6, "no_capture")
    for text in ("TAF at 0912", "{}", "[1]"):
        assert probabilities(text) == ([None] * 6, "bad_response")


def test_the_report_record_holds_the_issue_time_and_the_hash_of_the_text():
    _, reports = taf.probabilities(body(entry(CLEAR)), {"wind": [], "fog": []}, T0)
    assert reports["LEBB"] == {"status": "used", "issued": "2027-01-12T08:00:00Z",
                               "sha256": hashlib.sha256(CLEAR.encode()).hexdigest()}
    assert set(reports) == set(PHASE7_AIRPORTS)


# --------------------------------------------------------------------------- in the emission
def capture(now):
    return body(*(entry(f"TAF {icao} 120800Z 1209/1315 00000KT 9999 PROB40 1209/1315 0300 FG", icao=icao)
                  for icao in PHASE7_AIRPORTS)).encode()


def test_the_manifest_seals_the_probability_of_the_previous_capture_for_the_headline_events(tmp_path):
    clock, artifact = Clock(at(T0)), Artifact()
    emit, _ = emitter(tmp_path, clock, sources=Sources(clock, taf=capture), artifact=artifact)
    live.run_once(emit)
    first = manifest(tmp_path, T0)
    assert {r["p"]["TAF"] for r in first["predictions"] if r["event"] in ("wind", "v800")} == {None}
    assert {r["status"] for r in first["taf_reports"].values()} == {"no_capture"}
    clock.now = at(T0 + HALF)
    live.run_once(emit)
    doc = manifest(tmp_path, T0 + HALF)
    headline = {(r["risk"], r["p"]["TAF"]) for r in doc["predictions"] if r["event"] in ("wind", "v800")}
    assert headline == {("wind", 0.0), ("fog", 0.4)}
    assert not any("TAF" in r["p"] for r in doc["predictions"] if r["event"] == "v1500")
    assert doc["hashes"]["taf"] == hashlib.sha256(capture(None)).hexdigest()
    assert doc["taf_reports"]["LEBB"]["status"] == "used"
    inputs = json.loads((tmp_path / "repo" / live._relative("inputs", doc["slot"])).read_text())
    assert inputs["taf_used"]["sha256"] == doc["hashes"]["taf"]


def test_an_artefact_never_gives_the_taf_series(tmp_path):
    class Cheating(Artifact):
        def predict(self, batch):
            out = super().predict(batch)
            return out.assign(series=out["series"].replace({"N": "TAF"}))

    emit, _ = emitter(tmp_path, artifact=Cheating())
    result = live.run_once(emit)
    assert result.status == "failed" and "TAF" in result.cause


def test_a_broken_taf_never_loses_the_emission(tmp_path, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(taf, "_decode", broken)
    clock = Clock(at(T0))
    emit, _ = emitter(tmp_path, clock, sources=Sources(clock, taf=capture))
    live.run_once(emit)
    clock.now = at(T0 + HALF)
    assert live.run_once(emit).status == "emitted"
    assert manifest(tmp_path, T0 + HALF)["taf_reports"]["LEBB"]["status"] == "unreadable"


def test_a_text_that_cannot_be_hashed_leaves_only_that_airport_without_taf(tmp_path):
    def surrogate(now):
        rows = json.loads(capture(now))
        for row in rows:
            if row["icaoId"] == "LEBL":
                row["rawTAF"] += " \ud800"
        return json.dumps(rows).encode()  # escaped: the response itself is valid UTF-8

    clock = Clock(at(T0))
    emit, _ = emitter(tmp_path, clock, sources=Sources(clock, taf=surrogate))
    live.run_once(emit)
    clock.now = at(T0 + HALF)
    result = live.run_once(emit)
    assert result.status == "emitted", result.cause
    doc = manifest(tmp_path, T0 + HALF)
    assert doc["taf_reports"]["LEBL"]["status"] == "unreadable"
    fog_rows = {r["icao"]: r["p"] for r in doc["predictions"] if r["event"] == "v800" and r["lead"] == 1}
    assert fog_rows["LEBL"]["TAF"] is None and fog_rows["LEBL"]["N"] is not None
    assert {p["TAF"] for icao, p in fog_rows.items() if icao != "LEBL"} == {0.4}


def test_a_failure_in_judging_one_bulletin_stays_at_its_airport(monkeypatch):
    judge = taf._meets

    def broken(*args):
        if "LEBB" in args:
            raise RuntimeError("boom")
        return judge(*args)

    monkeypatch.setattr(taf, "_meets", broken)
    keys = {"wind": [], "fog": [["LEBB", 1], ["LEMD", 1]]}
    values, reports = taf.probabilities(capture(None).decode(), keys, T0)
    assert values == {("fog", "LEBB", 1): None, ("fog", "LEMD", 1): 0.4}
    assert reports["LEBB"]["status"] == "unreadable" and reports["LEMD"]["status"] == "used"

import json

import numpy as np
import pandas as pd
import pytest

from awr.nowcast import live_daily
from awr.nowcast.asof import AsofReader, DailyBracket
from awr.nowcast.tramo import Case, utc

RUN = utc("2026-12-05")
LAT = {"lat_metar": pd.Timedelta(minutes=10), "lat_sat": pd.Timedelta(minutes=20)}


def _case(risk, site, event, valid, p=0.2):
    return {"site": site, "event": event, "valid_time": valid.strftime("%Y-%m-%dT%H:%M:%SZ"), "p": {"A0": p, "B": p / 2}}


def _repo(tmp_path, risk, cases, run=RUN):
    path = tmp_path / f"manifest/{risk}/{run:%Y%m%d}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"risk": risk, "init_time": f"{run:%Y-%m-%d}T00:00:00Z", "cases": cases}))
    return tmp_path


def _wind(tmp_path, leads=(9, 12, 15), run=RUN):
    cases = [_case("wind", "LEBL", "main", run + pd.Timedelta(hours=h), p=h / 100) for h in leads]
    cases += [_case("wind", "LEMD", "E2_20", run + pd.Timedelta(hours=9), p=0.9)]
    return _repo(tmp_path, "wind", cases, run)


def _select(repo, case, sealed_at, risk="wind", site="LEBL", event="aip_lebl_dia", series="A0"):
    daily = live_daily.current_run(risk, case.cutoff, repo, stamp=lambda *_: sealed_at)
    reader = AsofReader(live=True, **LAT)
    return reader.select(case, station=site, risk=risk, event=event, series=series, daily_run=daily)


CASE = Case("2026-12-05 09:20", 1)  # t_cut 09:12, t_k 10:20: needs the 09 and 12 UTC hours of the 00 UTC run


def test_sealed_pass_gives_the_two_hours_around_the_valid_time(tmp_path):
    out = _select(_wind(tmp_path), CASE, CASE.cutoff)
    assert out.daily == DailyBracket(RUN + pd.Timedelta(hours=9), RUN + pd.Timedelta(hours=12), 0.09, 0.12)
    assert out.certificate.daily_run == RUN and out.certificate.daily_sealed_at == CASE.cutoff
    assert _select(_wind(tmp_path), CASE, CASE.cutoff, series="B").daily.left == 0.045


@pytest.mark.parametrize("sealed_at", [None, CASE.cutoff + pd.Timedelta("1s")])
def test_unsealed_or_late_sealed_pass_is_absent(tmp_path, sealed_at):
    assert _select(_wind(tmp_path), CASE, sealed_at).daily is None


def test_a_missing_hour_is_absent_and_never_bridged(tmp_path):
    case = Case("2026-12-05 12:20", 1)  # t_k 13:20, between 12 (missing) and 15
    assert _select(_wind(tmp_path, leads=(9, 15)), case, case.cutoff).daily is None
    assert _select(_wind(tmp_path, leads=(9, 15)), CASE, CASE.cutoff).daily is None


def test_an_older_pass_never_replaces_the_current_one(tmp_path):
    repo = _wind(tmp_path, leads=range(9, 73, 3), run=RUN - pd.Timedelta(days=1))
    assert _select(repo, CASE, CASE.cutoff).daily is None


def test_the_pass_changes_at_run_plus_eight_hours(tmp_path):
    repo = _wind(tmp_path, leads=range(9, 73, 3), run=RUN - pd.Timedelta(days=1))
    _wind(tmp_path, leads=range(9, 73, 3))
    stamp = lambda *_: RUN  # noqa: E731
    before = live_daily.current_run("wind", RUN + pd.Timedelta("7h59min"), repo, stamp=stamp)
    at = live_daily.current_run("wind", RUN + pd.Timedelta("8h"), repo, stamp=stamp)
    late = live_daily.current_run("wind", RUN + pd.Timedelta("8h"), repo, stamp=stamp, delay=pd.Timedelta(hours=12))
    assert (before.run, at.run, late.run) == (RUN - pd.Timedelta(days=1), RUN, RUN - pd.Timedelta(days=1))


def test_legacy_airports_use_e3_and_an_absent_airport_is_absent(tmp_path):
    repo = _wind(tmp_path)
    assert _select(repo, CASE, CASE.cutoff, site="LEMD", event="E3").daily is None  # only the secondary E2_20
    assert _select(repo, CASE, CASE.cutoff, site="LEPA", event="aip_lepa_cola").daily is None


def test_fog_night_probability_covers_00_to_12_utc_only(tmp_path):
    night = RUN + pd.Timedelta(days=1)
    repo = _repo(tmp_path, "fog", [_case("fog", "LEBL", "V800", night, p=0.3)])
    inside, outside = Case("2026-12-06 04:20", 1), Case("2026-12-05 21:20", 1)
    got = _select(repo, inside, inside.cutoff, risk="fog", event="v800").daily
    assert (got.left, got.right) == (0.3, 0.3)
    assert _select(repo, outside, outside.cutoff, risk="fog", event="v800").daily is None


def test_series_run_does_not_bridge_a_dropped_row():
    rows = pd.DataFrame({"risk": "wind", "icao": "LEBL", "event": "aip_lebl_dia", "series": "B", "init_time": RUN,
                         "valid_time": [RUN + pd.Timedelta(hours=h) for h in (9, 15)], "p": [0.1, 0.2]})
    run = live_daily.series_run(rows, "wind", RUN)
    assert np.isnan(run.probabilities[("wind", "LEBL", "aip_lebl_dia", "B", RUN + pd.Timedelta(hours=12))])
    reader = AsofReader(live=False, **LAT)
    assert reader.select(CASE, station="LEBL", risk="wind", event="aip_lebl_dia", series="B", daily_run=run).daily is None


def test_a_response_that_does_not_verify_is_no_seal(tmp_path):
    repo = _wind(tmp_path)
    (repo / "timestamps/wind").mkdir(parents=True)
    (repo / "timestamps/wind/20261205.tsr").write_bytes(b"not a time stamp")
    (repo / "tsa").mkdir()
    (repo / "tsa/cacert.pem").write_text("")
    assert live_daily.sealed_time(repo, "manifest/wind/20261205.json") is None

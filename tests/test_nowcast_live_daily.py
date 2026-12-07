import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from awr.nowcast import live_daily
from awr.nowcast.asof import AsofReader, DailyBracket
from awr.nowcast.tramo import Case, utc

RUN = utc("2026-12-05")
PHASE2_WIND_B = "3dc5699580f0ea4e45a06b43fd36022b403c353f903e841d3339906c468ce7f3"
# Today's answer of the authority (2026-12-07), stored by phase 7 as a .tsr: a rejection, 55 bytes.
REJECTION = bytes.fromhex(
    "3035303302010230280c264572726f7220647572696e672073657269616c206e756d6265722067656e65726174696f6e2e030406000040"
)
LAT = {"lat_metar": pd.Timedelta(minutes=10), "lat_sat": pd.Timedelta(minutes=20)}


def _case(risk, site, event, valid, p=0.2):
    return {"site": site, "event": event, "valid_time": valid.strftime("%Y-%m-%dT%H:%M:%SZ"), "p": {"A0": p, "B": p / 2}}


def _hashes(risk):
    """Arm hashes by group as the real manifests write them: the wind B of LEMD / LEMG is the phase 2 one."""
    new = dict(live_daily.CANDIDATE[risk])
    legacy = {**new, "B": PHASE2_WIND_B} if risk == "wind" else dict(new)
    return {"new_airports": new, "LEMD_LEMG": legacy}


def _repo(tmp_path, risk, cases, run=RUN):
    path = tmp_path / f"manifest/{risk}/{run:%Y%m%d}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"risk": risk, "init_time": f"{run:%Y-%m-%d}T00:00:00Z", "cases": cases,
                                "coverage": {"arm_hashes_by_group": _hashes(risk)}}))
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


def test_a_rejection_stored_as_a_stamp_is_no_seal_and_the_pass_is_absent(tmp_path):
    repo = _wind(tmp_path)
    (repo / "timestamps/wind").mkdir(parents=True)
    (repo / "timestamps/wind/20261205.tsr").write_bytes(REJECTION)
    (repo / "tsa").mkdir()
    (repo / "tsa/cacert.pem").write_text("")
    assert len(REJECTION) == 55
    assert live_daily.sealed_time(repo, "manifest/wind/20261205.json") is None
    assert live_daily.current_run("wind", CASE.cutoff, repo) is None


@pytest.mark.parametrize("stamp", [live_daily.sealed_time, lambda *_: CASE.cutoff])
def test_a_half_written_manifest_is_an_absent_pass_and_no_older_one_is_used(tmp_path, stamp):
    _wind(tmp_path, leads=range(9, 73, 3), run=RUN - pd.Timedelta(days=1))
    repo = _wind(tmp_path)
    path = repo / "manifest/wind/20261205.json"
    path.write_bytes(path.read_bytes()[:120])
    assert live_daily.current_run("wind", CASE.cutoff, repo, stamp=stamp) is None


@pytest.mark.parametrize("text", ['{"risk": "wind"}', '[]', '{"risk": "fog", "init_time": "2026-12-05T00:00:00Z"}'])
def test_a_manifest_of_the_wrong_shape_is_absent(tmp_path, text):
    repo = _wind(tmp_path)
    (repo / "manifest/wind/20261205.json").write_text(text)
    assert live_daily.current_run("wind", CASE.cutoff, repo, stamp=lambda *_: CASE.cutoff) is None


def _both_groups(tmp_path):
    valid = [RUN + pd.Timedelta(hours=h) for h in (9, 12)]
    cases = [_case("wind", site, event, t) for site, event in (("LEBL", "main"), ("LEMD", "E3")) for t in valid]
    _repo(tmp_path, "wind", cases)
    night = RUN + pd.Timedelta(days=1)
    return _repo(tmp_path, "fog", [_case("fog", site, "V800", night) for site in ("LEBL", "LEMD")])


def test_b_of_lemd_wind_is_the_phase_2_model_and_not_the_candidate(tmp_path):
    repo = _both_groups(tmp_path)
    assert _select(repo, CASE, CASE.cutoff, series="B").daily is not None
    assert _select(repo, CASE, CASE.cutoff, site="LEMD", event="E3", series="A0").daily is not None
    assert _select(repo, CASE, CASE.cutoff, site="LEMD", event="E3", series="B").daily is None
    night = Case("2026-12-06 04:20", 1)  # the same frozen N7 serves LEMD in fog; run of 12-05
    assert _select(repo, night, RUN, risk="fog", site="LEMD", event="v800", series="B").daily is not None


def test_the_pinned_candidate_is_the_frozen_one():
    from awr import prospective_pass as pp

    frozen = json.loads((Path(__file__).parents[1] / "results/phase7/frozen_choices.json").read_text())
    for risk, hashes in live_daily.CANDIDATE.items():
        refs = {arm.name: arm.inference_sha256 for arm in pp.arm_refs(frozen, risk)}
        assert hashes == {"A0": refs["A0"], "B": refs["B"]}


# --------------------------------------------------------------------------- live coverage
START, END = utc("2026-12-05 08:00"), utc("2026-12-05 11:00")  # 6 emissions x 6 leads, all with run 12-05


def _coverage(repo, sealed_at=START, series="A0", site="LEBL"):
    table = live_daily.live_coverage(START, END, repo, stamp=lambda *_: sealed_at)
    row = table[(table["aeropuerto"] == site) & (table["riesgo"] == "wind") & (table["serie"] == series)]
    return row.iloc[0]


def test_coverage_denominator_is_the_emission_calendar(tmp_path):
    full = _wind(tmp_path, leads=range(9, 73, 3))
    row = _coverage(full)
    assert (row["casos"], row["presentes"], row["cobertura"]) == (36, 36, 1.0)


def test_coverage_of_an_empty_repository_is_zero(tmp_path):
    row = _coverage(tmp_path)
    assert (row["casos"], row["presentes"], row["fuente"], row["hash"]) == (36, 0, "ausente", "")
    assert "sin pasada" in row["motivo"]


def test_coverage_counts_a_lost_day(tmp_path):
    repo = _wind(tmp_path, leads=range(9, 73, 3), run=RUN - pd.Timedelta(days=1))  # 12-05 was never sealed
    assert _coverage(repo)["presentes"] == 0


def test_coverage_does_not_count_a_late_seal(tmp_path):
    repo = _wind(tmp_path, leads=range(9, 73, 3))
    row = _coverage(repo, sealed_at=utc("2026-12-05 09:30"))  # cutoffs 08:12 ... 10:42: the last three are in time
    assert (row["casos"], row["presentes"]) == (36, 18)
    assert "sello posterior" in row["motivo"]


def test_coverage_does_not_count_a_case_with_a_missing_neighbour_hour(tmp_path):
    repo = _wind(tmp_path, leads=[h for h in range(9, 73, 3) if h != 12])
    # t_k runs from 09:20 to 16:50; those before 15:00 need the missing 12 UTC hour
    row = _coverage(repo)
    assert 0 < row["presentes"] < 36 and "sin las dos horas" in row["motivo"]


@pytest.mark.parametrize("change", ["replace", "delete"])
def test_coverage_hash_is_of_the_bytes_verified_even_if_the_manifest_changes_right_after(tmp_path, change):
    repo = _wind(tmp_path, leads=range(9, 73, 3))
    path = repo / "manifest/wind/20261205.json"
    verified = hashlib.sha256(path.read_bytes()).hexdigest()

    def stamp(_repo, _rel, digest):
        assert digest == verified
        if change == "replace":
            path.write_text('{"another": "version"}')
        else:
            path.unlink()
        return START

    table = live_daily.live_coverage(START, END, repo, stamp=stamp)
    row = table[(table["aeropuerto"] == "LEBL") & (table["riesgo"] == "wind") & (table["serie"] == "A0")].iloc[0]
    assert (row["presentes"], row["hash"]) == (36, hashlib.sha256(verified.encode()).hexdigest())

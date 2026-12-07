import importlib.util
import io
import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from scipy.special import logit

from awr.nowcast import features, live_daily, refs
from awr.nowcast.asof import AsofReader, SatellitePair, SlotCalendar
from awr.nowcast.features import emission_features, metar_block
from awr.nowcast.labels import report_events, window_labels
from awr.nowcast.metar_text import Report, from_awc, from_iem
from awr.nowcast.tramo import Case, utc

SITE = "LEBL"
LAT = {"lat_metar": pd.Timedelta(minutes=10), "lat_sat": pd.Timedelta(minutes=20)}
CALENDAR = SlotCalendar(pd.Timestamp("2024-06-11 00:12Z"), pd.Timedelta(minutes=30))
ISSUES = pd.date_range("2024-06-12 00:20Z", periods=48, freq="30min")
ELEVATION = 4.3


def _script(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).parents[1] / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _metar_day():
    times = pd.date_range("2024-06-11 14:00Z", periods=80, freq="30min")
    winds = ["27003KT", "34028G35KT", "VRB03KT", "09012KT"]
    visibility = ["0080 FG VV004", "0900 BR OVC007", "9999 FEW012", "CAVOK", "3000 -DZ BKN015"]
    body = [f"{SITE} {t:%d%H%M}Z {winds[i % 4]} {visibility[i % 5]} 1{i % 7}/07 Q10{10 + i % 9}"
            for i, t in enumerate(times)]
    return times, body


def _hist(times, body):
    return list(from_iem(SITE, pd.DataFrame({"valid": times, "metar": body})))


def _live(times, body):
    rows = [{"icaoId": SITE, "obsTime": int(t.timestamp()), "rawOb": "METAR " + r,
             "receiptTime": (t + pd.Timedelta(minutes=4)).isoformat()} for t, r in zip(times, body)]
    return list(from_awc(rows, times[-1] + pd.Timedelta(hours=1)))


def _p(run, hour):
    return 0.0 if hour % 4 == 0 else round(0.01 + ((run.day * 7 + hour) % 23) / 25, 6)


def _daily_rows():
    """Historical A0 rows of two runs, wind on its 3 h grid and fog night N1."""
    rows = []
    for run in (utc("2024-06-11"), utc("2024-06-12")):
        for lead in live_daily.WIND_LEADS:
            rows.append(("wind", "aip_lebl_dia", run, run + pd.Timedelta(hours=lead), _p(run, lead)))
        rows.append(("fog", "v800", run, run + pd.Timedelta(days=1), _p(run, 1)))
    frame = pd.DataFrame(rows, columns=["risk", "event", "init_time", "valid_time", "p"])
    return frame.assign(icao=SITE, series="A0", source="synthetic", source_sha256="abc", fit_cut=frame["init_time"])


def _live_runs(tmp_path):
    """The same two passes, as sealed phase 7 manifests read by the real live reader."""
    rows = _daily_rows()
    for (risk, run), group in rows.groupby(["risk", "init_time"]):
        event = "main" if risk == "wind" else "V800"
        cases = [{"site": SITE, "event": event, "valid_time": v.isoformat(), "p": {"A0": p, "B": p}}
                 for v, p in zip(group["valid_time"], group["p"])]
        path = tmp_path / f"manifest/{risk}/{run:%Y%m%d}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "risk": risk, "init_time": run.isoformat(), "cases": cases,
            "coverage": {"arm_hashes_by_group": {"new_airports": live_daily.CANDIDATE[risk]}},
        }))

    def runs(cutoff):
        stamp = lambda repo, rel, digest: (utc(cutoff) - pd.Timedelta(hours=8)).normalize() + pd.Timedelta(hours=7)  # noqa: E731
        return {risk: live_daily.current_run(risk, cutoff, tmp_path, stamp) for risk in ("wind", "fog")}

    return runs


class Satellite:
    """Synthetic stand-in of sat_features: each crop is one number; every column is derived from it."""

    def __init__(self, pairs):
        self.all = list(pairs)

    def pairs(self, station, ends):
        return [pair for pair in self.all if pair.scan_end in set(ends)]

    def features(self, station, current, minus30, minus60):
        value = float(current.clm)
        row = {name: value for name in features.SATELLITE_LEVELS}
        for minutes, lag in ((30, minus30), (60, minus60)):
            for name in features.SATELLITE_TRENDS:
                # deliberately a number even without the slot: features.py must not trust it
                row[f"d{minutes}_{name}"] = value - float(lag.clm) if lag else 99.0
        row["sat_missing"] = 0.0
        return row


def _pairs(*, live, drop=()):
    ends = pd.date_range("2024-06-11 18:12Z", periods=64, freq="30min")
    out = []
    for i, end in enumerate(ends):
        if end in drop:
            continue
        times = {} if not live else {
            "clm_published_at": end + pd.Timedelta(minutes=12), "cth_published_at": end + pd.Timedelta(minutes=13),
            "downloaded_at": end + pd.Timedelta(minutes=14)}
        out.append(SatellitePair(end, float(i), float(i), **times))
    return out


def _readers(**kwargs):
    return (AsofReader(live=False, slot_calendar=CALENDAR, **LAT, **kwargs),
            AsofReader(live=True, slot_calendar=CALENDAR, **LAT, **kwargs))


def _hist_runs(rows, cutoff):
    run = (utc(cutoff) - pd.Timedelta(hours=8)).normalize()
    return {risk: live_daily.series_run(rows, risk, run) for risk in ("wind", "fog")}


def _emit(reader, t0, versions, daily, pairs, **kwargs):
    return emission_features(SITE, t0, reader, versions=versions, daily=daily, elevation_m=ELEVATION,
                             satellite=Satellite(pairs), **kwargs)


def _same(a, b):
    assert list(a) == list(b)
    np.testing.assert_array_equal(np.array(list(a.values()), float), np.array(list(b.values()), float))


def test_a_full_synthetic_day_gives_the_same_features_in_the_archive_and_live(tmp_path):
    times, body = _metar_day()
    history, realtime = _readers()
    rows, live_runs = _daily_rows(), _live_runs(tmp_path)
    present = {name: 0 for name in ("a0_wind", "a0_fog")}
    for t0 in ISSUES:
        cutoff = t0 - pd.Timedelta(minutes=8)
        a = _emit(history, t0, _hist(times, body), _hist_runs(rows, cutoff), _pairs(live=False))
        b = _emit(realtime, t0, _live(times, body), live_runs(cutoff), _pairs(live=True))
        assert a.usable == b.usable == {"wind": True, "fog": True}
        _same(a.features, b.features)
        assert list(a.features) == list(features.FEATURE_COLUMNS)
        assert a.features["sat_missing"] == 0
        for emission in (a, b):
            assert emission.certificate["avail_assumed"] <= cutoff
        for name in present:
            present[name] += a.features[f"{name}_missing_k1"] == 0
    assert present["a0_wind"] == 48 and present["a0_fog"] > 0  # the equality is not between two absences


def test_inputs_after_the_cut_never_change_a_bit():
    times, body = _metar_day()
    _, reader = _readers()
    rows = _daily_rows()
    t0 = utc("2024-06-12 06:20Z")
    cutoff = t0 - pd.Timedelta(minutes=8)
    versions, pairs, runs = _live(times, body), _pairs(live=True), _hist_runs(rows, cutoff)
    runs = {risk: type(run)(run.run, run.probabilities, run.run + pd.Timedelta(hours=7)) for risk, run in runs.items()}
    base = _emit(reader, t0, versions, runs, pairs)

    late = [Report(SITE, r.observed_at, r.raw.replace("Q10", "Q09"), r.report_type, cutoff + pd.Timedelta(minutes=1),
                   cutoff + pd.Timedelta(minutes=1))
            if r.observed_at + LAT["lat_metar"] > cutoff else r for r in versions]
    unpublished = [SatellitePair(p.scan_end, p.clm + 1000, p.cth, cutoff + pd.Timedelta(minutes=1),
                                 cutoff + pd.Timedelta(minutes=1), t0) if p.scan_end + LAT["lat_sat"] > cutoff else p
                   for p in pairs]
    assert late != versions and unpublished != pairs
    changed = _emit(reader, t0, late, runs, unpublished)
    _same(base.features, changed.features)

    # A pass that is not the one in force at this cut is not used, whatever it says.
    newer = _hist_runs(rows.assign(p=0.9), utc("2024-06-12 20:12Z"))
    absent = _emit(reader, t0, versions, newer, pairs)
    assert absent.features["a0_wind_missing_k1"] == 1 and np.isnan(absent.features["a0_wind_logit_k1"])
    _same(absent.features, _emit(reader, t0, versions, {"wind": None, "fog": None}, pairs).features)


def test_speci_after_the_cut_enters_nothing_and_after_t0_is_a_label():
    script = _script("phase8_features")
    t0 = utc("2024-06-12 06:20Z")
    times = pd.date_range("2024-06-11 20:00Z", "2024-06-12 13:00Z", freq="30min")
    body = [f"{SITE} {t:%d%H%M}Z 27003KT 9999 12/07 Q1010" for t in times]
    calm = _hist(times, body)

    def speci(at):
        return Report(SITE, at, f"SPECI {SITE} {at:%d%H%M}Z 34030G45KT 0100 FG VV001 12/12 Q1010")

    def row(reports):
        reader, _ = _readers()
        return script.build_site(SITE, pd.DatetimeIndex([t0]), reports, _daily_rows(), reader, ELEVATION,
                                 Satellite(_pairs(live=False))).iloc[0]

    base = row(calm)
    before = row([*calm, speci(t0 - pd.Timedelta(minutes=7))])  # t_cut + 1 min
    after = row([*calm, speci(t0 + pd.Timedelta(minutes=1))])
    columns = list(features.FEATURE_COLUMNS)
    pd.testing.assert_series_equal(base[columns], before[columns])
    pd.testing.assert_series_equal(base[columns], after[columns])
    pd.testing.assert_series_equal(base, before)
    assert base["y_v800_k1"] == 0 and after["y_v800_k1"] == 1 and after["y_v1500_k1"] == 1
    assert base["y_wind_k1"] == 0 and after["y_wind_k1"] == 1
    assert after["y_v800_k2"] == 0


def _state(reports, case, station=SITE):
    return refs.metar_state(station, reports, [case.cutoff], LAT["lat_metar"]).iloc[0]


def test_cached_decoding_gives_the_same_metar_block():
    times, body = _metar_day()
    reports = _hist(times, body)
    twin = Report(SITE, times[30], f"SPECI {SITE} {times[30]:%d%H%M}Z 33025G40KT 0200 R24L/0300 FG VV002 12/12 Q1001")
    reports = sorted([*reports, twin], key=lambda r: r.observed_at)
    reader, _ = _readers()
    cache = features.ReportValues(SITE, reports)
    for t0 in ISSUES:
        case = Case(t0, 1)
        inputs = reader.select(case, station=SITE, risk="wind", event="aip_lebl_dia", versions=reports)
        state = _state(reports, case)
        plain, cached = metar_block(SITE, case, inputs, state), metar_block(SITE, case, inputs, state, values=cache)
        _same(plain[0], cached[0])
        assert plain[1] == cached[1]


def test_metar_block_values_and_fixed_columns_across_runway_sets():
    t0 = utc("2024-06-12 06:20Z")
    reader, _ = _readers()
    times = pd.date_range("2024-06-12 00:00Z", "2024-06-12 06:00Z", freq="30min")
    for station, ends in (("LEIB", 1), ("GCLP", 4)):
        body = [f"{station} {t:%d%H%M}Z 24215KT 9999 12/07 Q1010" for t in times]
        body[-1] = f"{station} {times[-1]:%d%H%M}Z 24215G25KT 0600 R24/0900 FG VV002 08/07 Q1008"
        reports = list(from_iem(station, pd.DataFrame({"valid": times, "metar": body})))
        case = Case(t0, 1)
        inputs = reader.select(case, station=station, risk="fog", event="v800", versions=reports)
        block, _ = metar_block(station, case, inputs, _state(reports, case, station))
        assert list(block) == list(features.METAR_COLUMNS)
        assert np.isfinite(block[f"crosswind_kt_{ends}"])
        assert ends == 4 or np.isnan(block[f"crosswind_kt_{ends + 1}"])
        assert block["g"] == 25 and block["s"] == 15 and block["gust_missing"] == 0 and block["rvr_present"] == 1
        assert block["d1h_g"] == 10 and block["d1h_qnh_hpa"] == -2
        assert block["hours_since_vis_below_1000"] == pytest.approx(12 / 60)


def test_without_a_report_in_the_two_hours_the_metar_block_is_absent():
    reader, _ = _readers()
    t0 = utc("2024-06-12 06:20Z")
    old = list(from_iem(SITE, pd.DataFrame({"valid": [t0 - pd.Timedelta(hours=3)],
                                            "metar": [f"{SITE} 120320Z 27003KT 9999 12/07 Q1010"]})))
    out = _emit(reader, t0, old, {"wind": None, "fog": None}, [])
    assert out.usable == {"wind": False, "fog": False}
    assert all(np.isnan(out.features[name]) for name in features.METAR_COLUMNS)
    assert np.isfinite(out.features["sun_elev_k6_deg"]) and out.features["sat_missing"] == 1


def test_daily_logit_is_clipped_and_taken_at_the_valid_time_of_each_lead():
    reader, _ = _readers()
    t0 = utc("2024-06-12 12:20Z")
    rows = _daily_rows()
    rows.loc[rows["risk"].eq("wind"), "p"] = 0.0
    out = _emit(reader, t0, [], _hist_runs(rows, t0 - pd.Timedelta(minutes=8)), [])
    assert out.features["a0_wind_logit_k1"] == pytest.approx(logit(1 / 164))
    assert out.features["a0_wind_missing_k6"] == 0
    # fog: the run in force from 08:00 stands for the next night, so there is no value today
    assert out.features["a0_fog_missing_k1"] == 1


def _late_pairs(kind, end, t0):
    """Live pairs whose slot ``end`` is unusable for one reason only."""
    cutoff = t0 - pd.Timedelta(minutes=8)
    out = []
    for pair in _pairs(live=True):
        if pair.scan_end == end:
            if kind == "absent":
                continue
            change = {
                "no_clm": {"clm": None}, "no_cth": {"cth": None},
                "published_late": {"cth_published_at": cutoff + pd.Timedelta(seconds=1)},
                "downloaded_late": {"downloaded_at": t0},
            }[kind]
            pair = replace(pair, **change)
        out.append(pair)
    return out


@pytest.mark.parametrize("kind", ["absent", "no_clm", "no_cth", "published_late", "downloaded_late"])
def test_only_the_expected_slot_is_used_and_its_trends_count_from_it(kind):
    _, realtime = _readers()
    t0 = utc("2024-06-12 06:20Z")
    end = utc("2024-06-12 05:42Z")  # the expected slot: end + 20 min <= t_cut (06:12); its value is 23
    none = {"wind": None, "fog": None}
    base = _emit(realtime, t0, [], none, _pairs(live=True))
    assert base.certificate["sat_slot_end"] == end and base.features["clm_px"] == 23
    assert base.features["d30_cth_min_r1"] == 1 and base.features["d60_cth_min_r1"] == 2

    # older complete pairs are there, but none replaces the expected one
    lost = _emit(realtime, t0, [], none, _late_pairs(kind, end, t0))
    assert lost.features["sat_missing"] == 1 and lost.certificate["sat_slot_end"] is None
    assert all(np.isnan(lost.features[n]) for n in features.SATELLITE_COLUMNS if n != "sat_missing")

    # the same defect 30 min before: its trend is absent, never taken from another slot
    gap = _emit(realtime, t0, [], none, _late_pairs(kind, end - pd.Timedelta(minutes=30), t0)).features
    assert gap["sat_missing"] == 0 and gap["clm_px"] == 23
    assert np.isnan(gap["d30_cth_min_r1"]) and gap["d60_cth_min_r1"] == 2


def test_satellite_source_with_other_columns_is_rejected_and_no_source_means_missing():
    history, _ = _readers()
    t0 = utc("2024-06-12 06:20Z")
    source = Satellite(_pairs(live=False))
    source.features = lambda *args: {"clm_px": 1.0}
    with pytest.raises(ValueError, match="columns"):
        emission_features(SITE, t0, history, versions=[], daily={}, elevation_m=ELEVATION, satellite=source)
    without = emission_features(SITE, t0, history, versions=[], daily={}, elevation_m=ELEVATION, satellite=None)
    assert without.features["sat_missing"] == 1 and without.certificate["sat_slot_end"] is None


def test_calendar_uses_the_solar_time_and_elevation_of_the_airport():
    hour, elevation = features.solar_position(
        40.47, -3.56, pd.DatetimeIndex(["2024-06-21 12:16Z", "2024-03-20 00:21Z"]))
    assert hour[0] == pytest.approx(12.0, abs=0.05)
    assert elevation[0] == pytest.approx(90 - 40.47 + 23.44, abs=0.1)
    assert elevation[1] == pytest.approx(-(90 - 40.47), abs=0.5)  # equinox midnight
    block = features.calendar_features(SITE, utc("2024-12-31 23:50Z"))
    assert block["doy_cos"] == pytest.approx(1, abs=1e-3)
    assert block["solar_hour_sin"] ** 2 + block["solar_hour_cos"] ** 2 == pytest.approx(1)
    assert block["sun_elev_k6_deg"] < 0 and block["sun_elev_t0_deg"] < 0
    assert list(block) == list(features.CALENDAR_COLUMNS)


def test_base_table_is_one_row_per_issue_equal_to_live_and_purged_at_the_cuts(tmp_path):
    script = _script("phase8_features")
    times, body = _metar_day()
    history, realtime = _readers()
    table = script.build_site(SITE, ISSUES, _hist(times, body), _daily_rows(), history, ELEVATION,
                              Satellite(_pairs(live=False)))
    assert len(table) == 48 and table["t0"].is_unique and list(table.columns) == list(script.TABLE_COLUMNS)
    live_runs, live_versions = _live_runs(tmp_path), _live(times, body)
    for t0, (_, row) in zip(ISSUES, table.iterrows()):
        live = _emit(realtime, t0, live_versions, live_runs(t0 - pd.Timedelta(minutes=8)), _pairs(live=True))
        _same({n: row[n] for n in features.FEATURE_COLUMNS}, live.features)
    assert (table["cert_avail_assumed"] <= table["t0"] - pd.Timedelta(minutes=8)).all()
    assert table["daily_wind_source"].eq("synthetic").all()

    edge = pd.DatetimeIndex(["2022-12-31 20:50Z", "2024-12-31 23:50Z"])
    t = pd.date_range("2022-12-31 18:00Z", "2023-01-01 04:00Z", freq="30min")
    t = t.append(pd.date_range("2024-12-31 18:00Z", "2024-12-31 23:30Z", freq="30min"))
    reports = _hist(t, [f"{SITE} {x:%d%H%M}Z 27003KT 9999 12/07 Q1010" for x in t])
    out = script.build_site(SITE, edge, reports, _daily_rows(), history, ELEVATION, None)
    first, last = out.iloc[0], out.iloc[1]
    assert first["tramo_k3"] == "entrenamiento" and first["tramo_k4"] == "purged_2023-01-01"
    assert first["tramo_refit_k4"] == "entrenamiento"
    assert last["tramo_k1"] == "purged_2025-01-01" and np.isnan(last["y_v800_k1"])  # no label reaches 2025


def test_lebl_wind_labels_exist_only_in_the_local_window():
    script = _script("phase8_features")
    t = pd.date_range("2024-06-11 14:00Z", periods=90, freq="30min")
    reports = _hist(t, [f"{SITE} {x:%d%H%M}Z 27003KT 9999 12/07 Q1010" for x in t])
    history, _ = _readers()
    row = script.build_site(SITE, pd.DatetimeIndex(["2024-06-12 19:20Z"]), reports, _daily_rows(), history,
                            ELEVATION, None).iloc[0]
    assert row["y_wind_k1"] == 0 and np.isnan(row["y_wind_k2"])  # t_k 22:20 and 23:20 local
    assert row["y_v800_k2"] == 0 and np.isnan(row["y_wind3h_k3"])


def test_the_table_is_written_in_chunks_with_one_schema_and_a_memory_limit(tmp_path, monkeypatch):
    script = _script("phase8_features")
    times, body = _metar_day()
    history, _ = _readers()
    reports = _hist(times, body)
    args = (SITE, lambda start, end: [r for r in reports if start <= r.observed_at <= end], _daily_rows(), history,
            ELEVATION, None)
    t0s = pd.date_range("2024-06-12 23:20Z", periods=4, freq="30min")
    chunks = [t0s[:2], t0s[2:]]
    script.write_site(tmp_path / "LEBL.parquet", chunks, *args)
    written = pd.read_parquet(tmp_path / "LEBL.parquet")
    whole = script.build_site(SITE, t0s, reports, *args[2:])
    pd.testing.assert_frame_equal(written, whole, check_dtype=False)
    monkeypatch.setattr(script, "peak_rss", lambda: script.RSS_LIMIT + 1)
    with pytest.raises(MemoryError):
        script.write_site(tmp_path / "again.parquet", chunks, *args)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["LEBL.parquet"]


def test_feature_matrix_covers_every_feature_and_has_no_unchecked_row():
    script = _script("phase8_features")
    committed = pd.read_csv(script.MATRIX, dtype=str, keep_default_na=False)
    assert list(committed.columns) == ["rasgo", "fuente", "campo", "transformación", "ventana", "desde", "hasta",
                                       "huecos", "comprobado", "nota"]
    assert list(committed["rasgo"]) == ["icao", *features.FEATURE_COLUMNS]
    assert committed["comprobado"].eq("sí").all()
    pd.testing.assert_frame_equal(committed, script.feature_matrix())
    local = committed.set_index("rasgo").loc[["last_wind_event", "a0_wind_logit_k1"], "nota"]
    assert local.str.contains("LEBL y LEMD").all() and local.str.contains(r"\[07:00, 23:00\)").all()


def test_check_mode_writes_nothing_and_a_build_needs_the_frozen_latencies(tmp_path, monkeypatch):
    script = _script("phase8_features")
    monkeypatch.setattr(script, "check_inputs", lambda satellite: [])
    monkeypatch.setattr(script, "OUT", tmp_path / "out")
    monkeypatch.setattr(script, "write_site", lambda *a, **k: pytest.fail("--check must not write"))
    script.main(["--check"])
    assert not (tmp_path / "out").exists()
    with pytest.raises(SystemExit):
        script.main(["--build", "--no-satellite"])


def test_inputs_on_time_by_observation_but_received_published_or_sealed_late_change_nothing():
    times, body = _metar_day()
    _, reader = _readers()
    t0 = utc("2024-06-12 06:20Z")
    cutoff = t0 - pd.Timedelta(minutes=8)
    late_at = cutoff + pd.Timedelta(seconds=1)
    end = utc("2024-06-12 05:42Z")
    versions = _live(times, body)
    pairs = [p for p in _pairs(live=True) if p.scan_end != end]
    none = {"wind": None, "fog": None}
    base = _emit(reader, t0, versions, none, pairs)

    observed = cutoff - LAT["lat_metar"]  # on time by its observation, received after the cut
    report = Report(SITE, observed, f"SPECI {SITE} {observed:%d%H%M}Z 34040G55KT 0050 FG VV001 12/12 Q0990",
                    None, late_at, late_at)
    assert end + LAT["lat_sat"] <= cutoff
    published = SatellitePair(end, 1000.0, 1000.0, late_at, late_at, late_at)
    downloaded = SatellitePair(end, 1000.0, 1000.0, cutoff, cutoff, t0)
    runs = _hist_runs(_daily_rows(), cutoff)
    sealed = {risk: replace(run, sealed_at=late_at) for risk, run in runs.items()}
    for changed in (
        _emit(reader, t0, [*versions, report], none, pairs),
        _emit(reader, t0, versions, none, [*pairs, published]),
        _emit(reader, t0, versions, none, [*pairs, downloaded]),
        _emit(reader, t0, versions, sealed, pairs),
    ):
        _same(base.features, changed.features)
        assert changed.certificate == base.certificate
    # and each of them does enter when it is on time
    on_time = _emit(reader, t0, [*versions, replace(report, received_at=cutoff)],
                    {risk: replace(run, sealed_at=cutoff) for risk, run in runs.items()},
                    [*pairs, replace(published, clm_published_at=cutoff, cth_published_at=cutoff, downloaded_at=cutoff)])
    assert on_time.features["g"] == 55 and on_time.features["clm_px"] == 1000
    assert on_time.features["a0_wind_missing_k1"] == 0


def test_iem_without_prefix_and_awc_with_type_take_the_same_report_at_one_time():
    t0 = utc("2024-06-12 06:20Z")
    times = pd.date_range("2024-06-12 02:00Z", "2024-06-12 06:00Z", freq="30min")
    body = [f"{SITE} {t:%d%H%M}Z 27003KT 9999 12/07 Q1010" for t in times]
    second = f"{SITE} {times[-1]:%d%H%M}Z 34028G35KT 0500 FG VV002 08/08 Q1002"
    archive = _hist(times.append(times[-1:]), [*body, second])
    rows = [{"icaoId": SITE, "obsTime": int(t.timestamp()), "rawOb": f"{kind} {raw}", "metarType": kind,
             "receiptTime": (t + pd.Timedelta(minutes=minutes)).isoformat()}
            for t, raw, kind, minutes in [*((t, r, "METAR", 3) for t, r in zip(times, body)),
                                          (times[-1], second, "SPECI", 5)]]
    live = list(from_awc(rows[::-1], t0))  # live goes by receipt, not by the order of the response
    history, realtime = _readers()
    a, b = _emit(history, t0, archive, {}, []), _emit(realtime, t0, live, {}, [])
    _same(a.features, b.features)
    assert a.features["g"] == 35 and a.features["d1h_g"] == 32 and a.features["wind_events_6h"] == 1


def _block(raws):
    """METAR block at t_cut 06:12 from ``{HH:MM: groups after the time}``."""
    history, _ = _readers()
    times = pd.DatetimeIndex([f"2024-06-12 {t}Z" for t in raws])
    reports = _hist(times, [f"{SITE} {t:%d%H%M}Z {r}" for t, r in zip(times, raws.values())])
    case = Case("2024-06-12 06:20Z", 1)
    inputs = history.select(case, station=SITE, risk="wind", event="aip_lebl_dia", versions=reports)
    return metar_block(SITE, case, inputs, _state(reports, case))


def test_a_nil_report_alone_gives_no_case():
    block, usable = _block({"06:00": "NIL"})
    assert usable == {"wind": False, "fog": False}
    assert all(np.isnan(v) for v in block.values())


def test_the_usable_report_is_decided_after_decoding_and_per_hazard():
    valid = {"04:30": "27010KT 0900 BR 12/11 Q1010", "05:00": "34028KT 3000 12/10 Q1011"}
    block, usable = _block(valid | {"06:00": "NIL"})
    reference, _ = _block(valid)
    assert usable == {"wind": True, "fog": True}
    _same(block, reference)
    assert block["g"] == 28 and block["wind_event_last_two"] == 1

    # wind without visibility, and visibility without wind: each hazard keeps its own last report
    block, usable = _block(valid | {"05:30": "09005KT //// 13/10 Q1012", "06:00": "/////KT 0400 FG Q1013"})
    assert usable == {"wind": True, "fog": True}
    assert block["g"] == 5 and block["log_vis_m"] == pytest.approx(np.log(400)) and block["qnh_hpa"] == 1013

    # a valid report older than 2 h followed by NIL does not make the emission usable
    block, usable = _block({"04:00": "27010KT 9999 12/11 Q1010", "06:00": "NIL"})
    assert usable == {"wind": False, "fog": False} and np.isnan(block["g"])
    block, usable = _block({"05:00": "27010KT //// Q1010"})
    assert usable == {"wind": True, "fog": False} and block["g"] == 10 and np.isnan(block["log_vis_m"])


def test_metar_is_read_in_batches_and_gives_the_same_table(tmp_path):
    script = _script("phase8_features")
    times = pd.date_range("2024-05-28 00:00Z", "2024-06-05 00:00Z", freq="30min")
    frame = pd.DataFrame({"valid": times, "metar": [
        f"{SITE} {t:%d%H%M}Z {('34028KT' if i % 5 == 0 else '27003KT')} {('0500 FG' if i % 7 == 0 else '9999')} "
        "12/07 Q1010" for i, t in enumerate(times)]})
    sink = io.BytesIO()
    frame.to_parquet(sink, row_group_size=48)
    archive = script.MetarArchive(SITE, sink.getvalue())
    asked = []

    def load(start, end):
        reports = archive.between(start, end)
        asked.append(len(reports))
        return reports

    history, _ = _readers()
    t0s = pd.date_range("2024-05-31 20:20Z", periods=16, freq="30min")
    script.write_site(tmp_path / "x.parquet", [t0s[:5], t0s[5:8], t0s[8:]], SITE, load, _daily_rows(), history,
                      ELEVATION, None)
    whole = script.build_site(SITE, t0s, list(from_iem(SITE, frame)), _daily_rows(), history, ELEVATION, None)
    expected = pa.Table.from_pandas(whole, schema=script.SCHEMA, preserve_index=False)
    assert pq.read_table(tmp_path / "x.parquet").equals(expected.replace_schema_metadata(None), check_metadata=False)
    assert whole["y_v800_k1"].sum() > 0 and len(asked) == 3 and max(asked) < 40 < len(times)


def _both_sources(rows):
    """The same reports as IEM rows (no prefix, row order) and as AWC (type, receipt in that order).
    ``rows``: (HH:MM, type, groups after the time, minutes to receipt)."""
    times = pd.DatetimeIndex([f"2024-06-12 {hhmm}Z" for hhmm, *_ in rows])
    raws = [f"{SITE} {t:%d%H%M}Z {row[2]}" for t, row in zip(times, rows)]
    live = from_awc(
        [{"icaoId": SITE, "obsTime": int(t.timestamp()), "rawOb": f"{row[1]} {raw}", "metarType": row[1],
          "receiptTime": (t + pd.Timedelta(minutes=row[3])).isoformat()} for t, raw, row in zip(times, raws, rows)],
        times.max() + pd.Timedelta(hours=1),
    )
    return _hist(times, raws), list(live)


CALM, EVENT = "27003KT 9999 12/07 Q1010", "34028G35KT 9999 12/07 Q1010"


@pytest.mark.parametrize(("rows", "state"), [
    # the event of 04:00 is outside [04:12, 06:12]: only the aggregates still see it
    ([("04:00", "METAR", EVENT, 3), ("06:00", "METAR", CALM, 3)], 0),
    # two versions of one time: the last one, in the features as in P
    ([("05:30", "METAR", CALM, 3), ("06:00", "METAR", CALM, 3), ("06:00", "SPECI", EVENT, 5)], 1),
    ([("05:30", "METAR", CALM, 3), ("06:00", "METAR", EVENT, 3), ("06:00", "SPECI", CALM, 5)], 0),
])
def test_the_wind_state_feature_is_the_state_of_p(rows, state):
    t0 = utc("2024-06-12 06:20Z")
    cutoff = t0 - pd.Timedelta(minutes=8)
    history, realtime = _readers()
    for reader, reports in zip((history, realtime), _both_sources(rows)):
        out = _emit(reader, t0, reports, {}, [])
        p = refs.metar_state(SITE, reports, [cutoff], LAT["lat_metar"], live=reader.live).iloc[0]
        assert out.features["wind_event_last_two"] == p["wind"] == state
        assert out.usable == {"wind": bool(p["wind_usable"]), "fog": bool(p["v800_usable"])}
        table = _script("phase8_features").build_site(
            SITE, pd.DatetimeIndex([t0]), reports, _daily_rows(), reader, ELEVATION, None)
        assert table["wind_event_last_two"].iloc[0] == state
    if rows[0][0] == "04:00":
        assert out.features["wind_events_6h"] == 1
        assert out.features["hours_since_wind_event"] == pytest.approx(2.2)


@pytest.mark.parametrize(("rows", "count", "label"), [
    # one instant with a METAR and a SPECI: one report, below the minimum of two
    ([("06:30", "METAR", CALM, 3), ("06:30", "SPECI", "27003KT 0400 FG 12/12 Q1010", 5)], 1, np.nan),
    # a second instant reaches it; the last version of 06:30 decides, whatever its type
    ([("06:30", "METAR", CALM, 3), ("06:30", "SPECI", "27003KT 0400 FG 12/12 Q1010", 5),
      ("07:00", "METAR", CALM, 3)], 2, 1),
    ([("06:30", "SPECI", "27003KT 0400 FG 12/12 Q1010", 3), ("06:30", "METAR", CALM, 5),
      ("07:00", "METAR", CALM, 3)], 2, 0),
])
def test_labels_count_one_report_per_instant_in_the_archive_and_live(rows, count, label):
    archive, live = _both_sources(rows)
    out = [window_labels(SITE, report_events(SITE, reports), [utc("2024-06-12 07:20Z")]).iloc[0]
           for reports in (archive, live)]
    for got in out:
        assert got["v800_reports"] == got["wind_reports"] == count
        np.testing.assert_equal(got["v800"], label)
    pd.testing.assert_series_equal(*out)


@pytest.mark.parametrize("receipts", [(3, 5, 8), (None, None, None)])
def test_a_then_b_then_a_copy_gives_predictor_a_and_label_b(receipts):
    """Calm A, then B with wind and fog, then an exact copy of A (protocol 2.5): the predictor is the last row or
    the last received, the copy of A; the label is the last distinct version, B."""
    at, later = utc("2024-06-12 06:00Z"), utc("2024-06-12 06:30Z")
    calm, foggy = f"{SITE} 120600Z {CALM}", f"{SITE} 120600Z 34028G35KT 0400 FG 12/12 Q1010"

    def report(raw, minutes, time=at):
        received = None if minutes is None else time + pd.Timedelta(minutes=minutes)
        return Report(SITE, time, raw, "METAR", received, received)

    versions = [report(raw, minutes) for raw, minutes in zip((calm, foggy, calm), receipts)]
    reports = [*versions, report(f"{SITE} 120630Z {CALM}", receipts[0], later)]
    got = window_labels(SITE, report_events(SITE, reports), [utc("2024-06-12 06:50Z")]).iloc[0]
    assert got["v800"] == got["wind"] == 1 and got["v800_reports"] == 2
    assert refs.predictor_versions(SITE, versions) == [versions[2]]
    t0 = utc("2024-06-12 06:20Z")
    cutoff = t0 - pd.Timedelta(minutes=8)
    history, realtime = _readers()
    for reader in (history, realtime) if receipts[0] is not None else (history,):
        chosen = reader.select(Case(t0, 1), station=SITE, risk="wind", event="aip_lebl_dia", versions=versions).metar
        assert list(chosen) == [versions[2]]
        out = _emit(reader, t0, versions, {}, [])
        assert out.features["wind_event_last_two"] == 0 and out.features["log_vis_m"] > np.log(800)
        state = refs.metar_state(SITE, versions, [cutoff], LAT["lat_metar"], live=reader.live).iloc[0]
        assert state["wind"] == 0 and state["v800"] == 0


@pytest.mark.parametrize("captured", ["first", "second"])
@pytest.mark.parametrize("swap", [False, True])
def test_a_receipt_tie_with_one_capture_time_missing_gives_one_report_to_both(captured, swap):
    t0 = utc("2024-06-12 06:20Z")
    cutoff = t0 - pd.Timedelta(minutes=8)
    at = utc("2024-06-12 06:00Z")
    received = at + pd.Timedelta(minutes=4)
    raws = [f"{SITE} 120600Z NIL", f"{SITE} 120600Z {EVENT}"]
    if swap:
        raws = raws[::-1]
    seen = {"first": (received, None), "second": (None, received)}[captured]
    versions = [Report(SITE, at, raw, "METAR", received, first_seen) for raw, first_seen in zip(raws, seen)]
    _, realtime = _readers()
    chosen = realtime.select(Case(t0, 1), station=SITE, risk="wind", event="aip_lebl_dia", versions=versions).metar
    assert list(chosen) == refs.predictor_versions(SITE, versions)
    out = _emit(realtime, t0, versions, {}, [])  # the issue completes
    state = refs.metar_state(SITE, versions, [cutoff], LAT["lat_metar"], live=True).iloc[0]
    assert out.usable == {"wind": bool(state["wind_usable"]), "fog": bool(state["v800_usable"])}
    assert out.usable["wind"] == ("NIL" not in chosen[0].raw)


def test_wind_without_direction_is_not_a_usable_wind_report_in_the_features():
    block, usable = _block({"05:00": "27010KT 9999 12/11 Q1010", "06:00": "///40KT 9999 12/11 Q1010"})
    assert usable == {"wind": True, "fog": True}
    assert block["g"] == 10 and block["wind_event_last_two"] == 0 and block["wind_events_6h"] == 0
    assert _block({"06:00": "///40KT 9999 12/11 Q1010"})[1]["wind"] is False


@pytest.mark.parametrize(("script", "argv"), [
    ("phase8_features", ["--build", "--no-satellite", "--lat-metar-min", "15", "--lat-sat-min", "20"]),
    ("phase8_features", ["--build", "--no-satellite", "--lat-metar-min", "10", "--lat-sat-min", "40"]),
    ("phase8_emit", ["--artifact", "a:f", "--sources", "s:f", "--lat-metar-min", "20", "--lat-sat-min", "40"]),
])
def test_the_scripts_refuse_any_latency_but_the_fixed_ones(tmp_path, monkeypatch, script, argv):
    module = _script(script)

    def unreachable(*args, **kwargs):
        raise AssertionError("the latencies were accepted and an input was about to be read")

    if script == "phase8_features":
        monkeypatch.setattr(module, "DevelopmentMetar", unreachable)
    else:  # never the real live folders, whatever the code does
        monkeypatch.setattr(module.live, "run_once", unreachable)
        argv = [*argv, "--live-root", str(tmp_path / "live"), "--repo-root", str(tmp_path / "repo")]
    with pytest.raises(ValueError, match="fixed"):
        module.main(argv)


def test_metar_counts_refuse_any_latency_but_the_fixed_one():
    with pytest.raises(SystemExit):
        _script("phase8_metar_counts").main(["--lat-metar-min", "15"])

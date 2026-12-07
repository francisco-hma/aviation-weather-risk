import numpy as np
import pandas as pd
import pytest

from awr import a0_surface as a0
from awr import fog
from awr import fog_pipeline as fp
from awr.nowcast import fog_a0
from awr.nowcast.tramo import utc


def _cases():
    """Synthetic usable case table of the eight source airports, one night every three days, 2020-10 to 2024-12."""
    rng = np.random.default_rng(1)
    runs = pd.date_range("2020-10-15", "2024-12-29", freq="3D")
    frames = []
    for site in fog.SITES_IFS:
        d = pd.DataFrame({"site": site, "run": runs, "night": runs + pd.Timedelta(days=1), "night_k": 1,
                          "issue": "morning"})
        d["season"] = fog.season_of(d["night"])
        for col in fp.CAL + fp.CORE + ["gefs_ceil300"]:
            d[col] = rng.random(len(d))
        p = rng.random(len(d))
        d["v1500"] = (p < 0.4).astype(float)
        d["v800"] = (p < 0.25).astype(float)
        d["v550"] = (p < 0.15).astype(float)
        d["lvp"] = np.nan
        frames.append(d)
    return pd.concat(frames, ignore_index=True)


def _predict(cases, season):
    model, record = fog_a0.fit_season(cases, season)
    rows = cases[cases["season"] == season]
    return model.predict(rows)["v800"].to_numpy(), record


@pytest.mark.parametrize("season", fog_a0.SEASONS)
def test_season_fit_ignores_every_label_from_its_season_on(season):
    cases = _cases()
    base, record = _predict(cases, season)
    cut = pd.Timestamp(f"{season}-07-01")
    assert pd.Timestamp(record["last_fit_night"]) < cut
    later = cases.copy()
    after = later["night"] >= cut
    for event in fog.EVENTS_V:
        later.loc[after, event] = 1 - later.loc[after, event]
    np.testing.assert_array_equal(_predict(later, season)[0], base)
    earlier = cases.copy()
    for event in fog.EVENTS_V:
        earlier.loc[~after, event] = 1 - earlier.loc[~after, event]
    assert not np.allclose(_predict(earlier, season)[0], base)


def test_reports_are_cut_before_the_season_starts():
    rep = pd.DataFrame({"valid": [utc("2023-06-30 23:30"), utc("2023-07-01 00:00")], "metar": ["a", "b"]})
    assert fog_a0.truncate_reports({"LEBL": rep}, 2023)["LEBL"]["metar"].tolist() == ["a"]


def test_fold_is_the_season_of_the_run_and_nothing_before_2022():
    runs = pd.to_datetime(["2022-01-15", "2022-06-30", "2022-07-01", "2023-06-30", "2023-07-01", "2024-12-30"])
    assert fog_a0.run_seasons(runs).tolist() == [0, 0, 2022, 2022, 2023, 2024]


def test_predictions_of_a_season_are_only_its_runs_and_absent_without_ensembles():
    class Model:
        def predict(self, rows):
            return pd.DataFrame({"v800": 0.5}, index=rows.index)

    runs = pd.to_datetime(["2022-06-30", "2022-07-01", "2022-07-02", "2023-07-01", "2024-12-31"])
    features = pd.DataFrame({"run": runs, "night": runs + pd.Timedelta(days=1),
                             "has_ens": [True, True, False, True, True]})
    out = fog_a0.season_predictions(Model(), "LEBL", features, 2022)
    assert out["init_time"].tolist() == [utc("2022-07-01"), utc("2022-07-02")]
    assert out["p"].iloc[0] == 0.5 and np.isnan(out["p"].iloc[1])
    assert out["valid_time"].tolist() == [utc("2022-07-02"), utc("2022-07-03")]
    assert (out["fit_cut"] <= out["init_time"] + pd.Timedelta(hours=8)).all()
    # the night of 2025-01-01 belongs to the test period: never recalculated
    assert fog_a0.season_predictions(Model(), "LEBL", features, 2024).empty


def test_the_fold_is_the_frozen_one():
    assert a0.fog_fold("S2022").train == (2020,) and a0.fog_fold("S2022").val == (2021,)

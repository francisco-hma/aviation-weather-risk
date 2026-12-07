import numpy as np
import pandas as pd
import pytest

from awr.nowcast import ensemble, ladder

DATA = {"protocol_sha256": "p", "lat_metar_min": 10.0, "satellite_branch": "mac", "base_table_sha256": {"LEMD": "t"}}


def _predictions(rung, p):
    return pd.DataFrame({
        "icao": ["LEMD", "LEMD", "LEBL"], "t0": pd.to_datetime(["2024-03-01 00:20Z"] * 3),
        "lead": np.array([1, 2, 1], np.int8), "hazard": "wind", "variant": "main", "event": "wind", "rung": rung,
        "label": np.array([1, 0, 0], np.int8), "p": p, "daily_present": [True, True, False],
    })


def _units(tmp_path, **changed):
    units = {}
    for rung, p in (("b", [0.1, 0.2, 0.3]), ("c", [0.4, 0.2, 0.0]), ("d", [0.7, 0.8, 0.9])):
        frame = changed.get(f"{rung}_frame", _predictions(rung, p))
        units[rung] = tmp_path / f"main_wind_{rung}"
        ladder.publish(units[rung], DATA | changed.get(f"{rung}_record", {}), predictions=frame)
    return units


def test_rung_e_is_the_unweighted_mean_of_b_c_and_d_matched_by_case(tmp_path):
    shuffled = _predictions("d", [0.7, 0.8, 0.9]).iloc[[2, 0, 1]]
    units = _units(tmp_path, d_frame=shuffled)
    ensemble.publish_e(units, tmp_path / "main_wind_e")
    record = ladder.read_unit(tmp_path / "main_wind_e")
    got = pd.read_parquet(tmp_path / "main_wind_e/predictions.parquet").set_index(["icao", "lead"])
    assert got.loc[("LEMD", 1), "p"] == pytest.approx(0.4)
    assert got.loc[("LEMD", 2), "p"] == pytest.approx(0.4)
    assert got.loc[("LEBL", 1), "p"] == pytest.approx(0.4)
    assert got["rung"].eq("e").all() and got.loc[("LEBL", 1), "label"] == 0
    assert record["protocol_sha256"] == "p" and set(record["component_manifest_sha256"]) == {"b", "c", "d"}


@pytest.mark.parametrize("changed", [
    {"d_frame": _predictions("d", [0.7, 0.8, 0.9]).iloc[:2]},  # a case less
    {"c_frame": _predictions("c", [0.4, 0.2, 0.0]).assign(label=np.array([1, 1, 0], np.int8))},
    {"c_frame": _predictions("c", [0.4, 0.2, 0.0]).assign(hazard="fog")},
    {"d_frame": _predictions("d", [0.7, np.nan, 0.9])},
    {"d_frame": _predictions("b", [0.7, 0.8, 0.9])},  # not the predictions of that rung
    {"d_record": {"base_table_sha256": {"LEMD": "other"}}},
])
def test_rung_e_refuses_components_that_do_not_match(tmp_path, changed):
    units = _units(tmp_path, **changed)
    with pytest.raises(ValueError):
        ensemble.publish_e(units, tmp_path / "main_wind_e")
    assert not (tmp_path / "main_wind_e").exists()


def test_rung_e_needs_exactly_the_three_rungs(tmp_path):
    units = _units(tmp_path)
    del units["d"]
    with pytest.raises(ValueError):
        ensemble.publish_e(units, tmp_path / "main_wind_e")


def test_parity_between_mac_and_kaggle_is_1e_6_case_by_case():
    kaggle = _predictions("d", [0.7, 0.8, 0.9])
    mac = kaggle.iloc[::-1].assign(p=lambda f: f["p"] + 9e-7)
    assert ensemble.check_parity(mac, kaggle) == pytest.approx(9e-7)
    with pytest.raises(ValueError):
        ensemble.check_parity(kaggle.assign(p=kaggle["p"] + np.array([0, 2e-6, 0])), kaggle)
    with pytest.raises(ValueError):
        ensemble.check_parity(kaggle.iloc[:2], kaggle)
    for other in ({"label": np.array([1, 1, 0], np.int8)}, {"event": "v800"}, {"daily_present": [True, True, True]}):
        with pytest.raises(ValueError, match="disagree"):
            ensemble.check_parity(kaggle.assign(**other), kaggle)
    with pytest.raises(ValueError):
        ensemble.check_parity(kaggle.assign(p=[0.7, np.nan, 0.9]), kaggle)

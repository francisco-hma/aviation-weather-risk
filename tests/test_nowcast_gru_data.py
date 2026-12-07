"""The upload of rung (d) to Kaggle: only what the fits need, and nothing of 2025 or later."""
import importlib.util
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from awr.custody import PHASE7_AIRPORTS
from awr.nowcast import features as ft
from awr.nowcast import gru_data


def _script(path, name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).parents[1] / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build = _script("kaggle/gru/build.py", "gru_build")
sealed_world = _script("tests/test_nowcast_refs.py", "sealed_world_gru")

T0 = pd.DatetimeIndex(["2012-01-01 00:20Z", "2024-12-31 17:50Z", "2024-12-31 23:20Z"]).as_unit("ns")


def _table(site, t0=T0):
    columns = {"icao": site, "t0": t0}
    for name in build.mac.base_table.TABLE_COLUMNS[2:]:
        if name.startswith(("has_metar", "tramo")) or name.endswith(("_source", "_sha256", "_fit_cut")):
            columns[name] = "x"
        elif name.startswith("cert_"):
            columns[name] = t0
        else:
            columns[name] = np.full(len(t0), 0.5)
    frame = pd.DataFrame(columns)
    for name in (c for c in frame if c.startswith("y_")):  # no label for a window ending in the test
        lead = int(name.rsplit("_k", 1)[1])
        frame.loc[frame["t0"] + pd.Timedelta(hours=lead) >= pd.Timestamp("2025-01-01", tz="UTC"), name] = np.nan
    for name in (c for c in frame if c.startswith("a0_") and "_missing_" in c):
        frame[name] = 0.0
    return frame


def _tables(folder, **damaged):
    folder.mkdir(exist_ok=True)
    out = {}
    for site in PHASE7_AIRPORTS:
        out[site] = folder / f"{site}.parquet"
        damaged.get(site, _table(site)).to_parquet(out[site], index=False)
    return out


def test_the_upload_holds_only_what_the_fits_need(tmp_path):
    gru_data.export(_tables(tmp_path / "base"), tmp_path / "up")
    assert sorted(p.name for p in (tmp_path / "up").iterdir()) == sorted(
        [*(f"{s}.parquet" for s in PHASE7_AIRPORTS), "manifest.json"])
    got = pd.read_parquet(tmp_path / "up/LEMD.parquet")
    assert list(got.columns) == list(gru_data.COLUMNS)
    assert set(ft.FEATURE_COLUMNS) < set(got.columns)
    assert not [c for c in got if c.startswith(("cert_", "daily_"))]
    gru_data.check_export(tmp_path / "up")


def test_no_daily_value_or_label_valid_in_2025_leaves_the_mac(tmp_path):
    gru_data.export(_tables(tmp_path / "base"), tmp_path / "up")
    got = pd.read_parquet(tmp_path / "up/LEBL.parquet").set_index("t0")
    late = got.loc[T0[1]]  # 17:50: leads 1-6 end at 18:50 .. 23:50 of 2024
    assert late["a0_wind_logit_k6"] == 0.5 and late["y_wind_k6"] == 0.5
    last = got.loc[T0[2]]  # 23:20: every lead ends in 2025
    for risk in ft.RISKS:
        for k in ft.LEADS:
            assert np.isnan(last[f"a0_{risk}_logit_k{k}"]) and last[f"a0_{risk}_missing_k{k}"] == 1
    assert np.isnan(last["y_v800_k1"]) and last["sun_elev_k1_deg"] == 0.5


@pytest.mark.parametrize("damage", ["row_of_2025", "label_of_2025", "wind3h_label_of_2025"])
def test_the_export_refuses_anything_of_2025_and_leaves_nothing(tmp_path, damage):
    frame = _table("LEMD")
    if damage == "row_of_2025":
        frame = _table("LEMD", T0.append(pd.DatetimeIndex(["2025-01-01 00:20Z"]).as_unit("ns")))
    elif damage == "label_of_2025":
        frame.loc[2, "y_v800_k1"] = 1.0
    else:
        frame.loc[2, "y_wind3h_k3"] = 0.0
    with pytest.raises(ValueError, match="2025"):
        gru_data.export(_tables(tmp_path / "base", LEMD=frame), tmp_path / "up")
    assert not (tmp_path / "up").exists()


@pytest.mark.parametrize("damage", ["extra_file", "extra_column", "changed", "a0_of_2025", "row_of_2025"])
def test_the_check_before_uploading_catches_a_tampered_folder(tmp_path, damage):
    up = tmp_path / "up"
    gru_data.export(_tables(tmp_path / "base"), up)
    frame = pd.read_parquet(up / "LEMD.parquet")
    if damage == "extra_file":
        (up / "notes.txt").write_text("x")
    elif damage == "extra_column":
        frame.assign(cert_metar_obs_max=frame["t0"]).to_parquet(up / "LEMD.parquet", index=False)
    elif damage == "changed":
        frame.assign(s=1.0).to_parquet(up / "LEMD.parquet", index=False)
    elif damage == "a0_of_2025":
        frame.loc[2, "a0_fog_logit_k1"] = 0.3
        frame.to_parquet(up / "LEMD.parquet", index=False)
    else:
        frame.loc[2, "t0"] = pd.Timestamp("2025-01-01 00:20Z")
        frame.to_parquet(up / "LEMD.parquet", index=False)
    if damage in ("extra_column", "a0_of_2025", "row_of_2025"):  # even with the manifest rewritten to match
        manifest = json.loads((up / "manifest.json").read_text())
        manifest["files"]["LEMD.parquet"] = gru_data.sha256_file(up / "LEMD.parquet")
        (up / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError):
        gru_data.check_export(up)


def _build(tmp_path, monkeypatch, stamped=True):
    protocol, config, repo, annex, sealed = sealed_world._receipts(tmp_path)
    verify, _ = sealed_world._verifier(sealed)
    tables = _tables(tmp_path / "base")
    monkeypatch.setattr(build.mac.base_table, "check_manifest", lambda folder, stated: {s: gru_data.sha256_file(p) for s, p in tables.items()})
    monkeypatch.setattr(build.mac.ladder, "check_tables", lambda t, t0s: None)
    if not stamped:
        (repo / "stamps/digicert/preregistration.tsr").unlink()
    build.main(["--table-dir", str(tmp_path / "base"), "--upload-dir", str(tmp_path / "up"), "--protocol", str(protocol),
                "--receipts-config", str(config), "--g0-annex", str(annex)],
               verify=verify, amendment=protocol.parent / "nowcast_protocol_amendment_01.md", canonical=(protocol, config))


def test_building_the_upload_needs_the_guard_of_a_fit(tmp_path, monkeypatch):
    with pytest.raises(SystemExit):
        _build(tmp_path, monkeypatch, stamped=False)
    assert not (tmp_path / "up").exists()


def test_the_built_upload_is_a_checked_private_dataset(tmp_path, monkeypatch):
    _build(tmp_path, monkeypatch)
    metadata = json.loads((tmp_path / "up/dataset-metadata.json").read_text())
    assert metadata["id"].endswith("/awr-gru-dev")
    gru_data.check_export(tmp_path / "up")

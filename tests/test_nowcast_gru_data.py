"""The upload of rung (d) to Kaggle: only what the fits need, and nothing of 2025 or later."""
import importlib.util
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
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


@pytest.fixture(autouse=True)
def short_calendar(monkeypatch):
    """The synthetic tables hold three emissions, not the half hours of 2012-2024."""
    monkeypatch.setattr(gru_data, "calendar", lambda: T0)


def _table(site, t0=T0):
    columns = {"icao": site, "t0": t0}
    for name in build.mac.base_table.TABLE_COLUMNS[2:]:
        if name.startswith("has_metar"):
            columns[name] = True
        elif name.startswith("tramo") or name.endswith(("_source", "_sha256", "_fit_cut")):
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
    folder.mkdir(parents=True, exist_ok=True)
    out = {}
    for site in PHASE7_AIRPORTS:
        out[site] = folder / f"{site}.parquet"
        damaged.get(site, _table(site)).to_parquet(out[site], index=False)
    return out


RECORD = {"protocol_sha256": "a" * 64, "lat_metar_min": 10.0, "satellite_branch": "mac",
          "base_table_sha256": dict.fromkeys(PHASE7_AIRPORTS, "b" * 64)}


def test_the_upload_holds_only_what_the_fits_need(tmp_path):
    gru_data.export(_tables(tmp_path / "base"), tmp_path / "up", RECORD)
    assert sorted(p.name for p in (tmp_path / "up").iterdir()) == sorted(
        [*(f"{s}.parquet" for s in PHASE7_AIRPORTS), "manifest.json"])
    got = pd.read_parquet(tmp_path / "up/LEMD.parquet")
    assert list(got.columns) == list(gru_data.COLUMNS)
    assert set(ft.FEATURE_COLUMNS) < set(got.columns)
    assert not [c for c in got if c.startswith(("cert_", "daily_"))]
    gru_data.check_export(tmp_path / "up")


def test_no_daily_value_or_label_valid_in_2025_leaves_the_mac(tmp_path):
    gru_data.export(_tables(tmp_path / "base"), tmp_path / "up", RECORD)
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
        gru_data.export(_tables(tmp_path / "base", LEMD=frame), tmp_path / "up", RECORD)
    assert not (tmp_path / "up").exists()


@pytest.mark.parametrize("damage", ["extra_file", "extra_column", "changed", "a0_of_2025", "row_of_2025"])
def test_the_check_before_uploading_catches_a_tampered_folder(tmp_path, damage):
    up = tmp_path / "up"
    gru_data.export(_tables(tmp_path / "base"), up, RECORD)
    frame = pd.read_parquet(up / "LEMD.parquet")
    if damage == "extra_file":
        (up / "notes.txt").write_text("x")
    elif damage == "extra_column":
        frame.assign(cert_metar_obs_max=frame["t0"]).to_parquet(up / "LEMD.parquet", index=False)
    elif damage == "changed":
        gru_data.write_parquet(frame.assign(s=1.0), up / "LEMD.parquet")
    elif damage == "a0_of_2025":
        frame.loc[2, "a0_fog_logit_k1"] = 0.3
        gru_data.write_parquet(frame, up / "LEMD.parquet")
    else:
        frame.loc[2, "t0"] = pd.Timestamp("2025-01-01 00:20Z")
        gru_data.write_parquet(frame, up / "LEMD.parquet")
    if damage in ("extra_column", "a0_of_2025", "row_of_2025"):  # even with the manifest rewritten to match
        manifest = json.loads((up / "manifest.json").read_text())
        manifest["files"]["LEMD.parquet"] = gru_data.sha256_file(up / "LEMD.parquet")
        gru_data.write_manifest(up, manifest)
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
    def run(*extra):
        build.main([*extra, "--table-dir", str(tmp_path / "base"), "--upload-dir", str(tmp_path / "up"),
                    "--out", str(tmp_path / "units"), "--kernel-dir", str(tmp_path / "kernels"),
                    "--protocol", str(protocol), "--receipts-config", str(config), "--g0-annex", str(annex)],
                   verify=verify, amendment=protocol.parent / "nowcast_protocol_amendment_01.md",
                   canonical=(protocol, config))

    run()
    return run


def test_building_the_upload_needs_the_guard_of_a_fit(tmp_path, monkeypatch):
    with pytest.raises(SystemExit):
        _build(tmp_path, monkeypatch, stamped=False)
    assert not (tmp_path / "up").exists()


def test_the_built_upload_is_a_checked_private_dataset(tmp_path, monkeypatch):
    _build(tmp_path, monkeypatch)
    metadata = json.loads((tmp_path / "up/dataset-metadata.json").read_text())
    assert metadata["id"].endswith("/awr-gru-dev")
    gru_data.check_export(tmp_path / "up")


@pytest.mark.parametrize("damage", [
    "extra_key", "label_in_a_value", "branch", "latency", "short_hash", "extra_airport", "repeated_key", "padding",
    "metadata", "nested_folder",
])
def test_the_manifest_that_is_uploaded_has_a_closed_schema(tmp_path, damage):
    up = tmp_path / "up"
    gru_data.export(_tables(tmp_path / "base"), up, RECORD, user="someone")
    gru_data.check_export(up)
    manifest = json.loads((up / "manifest.json").read_text())
    if damage == "extra_key":
        manifest["test_labels"] = {"2025-01-02T00:20Z": 1}
    elif damage == "label_in_a_value":
        manifest["protocol_sha256"] = "2025-01-02 y=1"
    elif damage == "branch":
        manifest["satellite_branch"] = "2025-01-02:1"
    elif damage == "latency":
        manifest["lat_metar_min"] = 2025.0102
    elif damage == "short_hash":
        manifest["base_table_sha256"]["LEMD"] = "abc"
    elif damage == "extra_airport":
        manifest["base_table_sha256"]["2025"] = "c" * 64
    gru_data.write_manifest(up, manifest)
    raw = (up / "manifest.json").read_text()
    if damage == "repeated_key":
        (up / "manifest.json").write_text(raw.replace("{", '{\n  "schema": "2025-01-02 y=1",', 1))
    elif damage == "padding":
        (up / "manifest.json").write_text(raw + "      \n")
    elif damage == "metadata":
        content = json.loads((up / "dataset-metadata.json").read_text()) | {"description": "2025 labels"}
        (up / "dataset-metadata.json").write_text(json.dumps(content, indent=2, sort_keys=True) + "\n")
    elif damage == "nested_folder":
        (up / "dataset-metadata.json").unlink()
        (up / "dataset-metadata.json").mkdir()
    with pytest.raises(ValueError):
        gru_data.check_export(up)


def test_publishing_validates_the_record_with_the_same_schema(tmp_path):
    tables = _tables(tmp_path / "base")
    with pytest.raises(ValueError, match="schema"):
        gru_data.export(tables, tmp_path / "up", RECORD | {"note": "2025"})
    assert not list(tmp_path.glob("*up*"))


@pytest.mark.parametrize("where", ["the_tables", "inside", "around", "a_link", "someone_elses", "a_file"])
def test_the_export_never_writes_over_its_inputs_or_what_is_not_its_own(tmp_path, where):
    tables = _tables(tmp_path / "data" / "base")
    before = {p: gru_data.sha256_file(p) for p in tables.values()}
    out = {"the_tables": tmp_path / "data/base", "inside": tmp_path / "data/base/up", "around": tmp_path / "data",
           "a_link": tmp_path / "link", "someone_elses": tmp_path / "mine", "a_file": tmp_path / "file"}[where]
    if where == "a_link":
        out.symlink_to(tmp_path / "data/base")
    elif where == "someone_elses":
        out.mkdir()
        (out / "manifest.json").write_text('{"files": {}}')
    elif where == "a_file":
        out.write_text("keep")
    with pytest.raises(ValueError, match="overlaps|not replaced"):
        gru_data.export(tables, out, RECORD)
    assert {p: gru_data.sha256_file(p) for p in tables.values()} == before
    if where == "someone_elses":
        assert (out / "manifest.json").read_text() == '{"files": {}}'


def test_an_earlier_export_is_replaced_only_when_the_new_one_is_whole(tmp_path):
    up = tmp_path / "up"
    tables = _tables(tmp_path / "base")
    gru_data.export(tables, up, RECORD)
    first = gru_data.identity(up)
    with pytest.raises(ValueError, match="2025"):
        gru_data.export(_tables(tmp_path / "bad", LEMD=_table("LEMD").assign(y_wind3h_k3=1.0)), up, RECORD)
    assert gru_data.identity(up) == first
    gru_data.export(tables, up, RECORD | {"satellite_branch": "none"})
    assert gru_data.identity(up)["dataset_sha256"] != first["dataset_sha256"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["bad", "base", "up"]


def test_the_kernels_of_the_command_line_take_only_the_export_of_the_verified_table(tmp_path, monkeypatch):
    run = _build(tmp_path, monkeypatch)
    accepted = gru_data.identity(tmp_path / "up")["dataset_sha256"]
    run("--check")
    run("--kernels", "--stage", "ladder")
    assert accepted in (tmp_path / "kernels/ladder/part1/awr-gru-ladder-1.py").read_text()
    # the folder is changed and its manifest rewritten to match: still not the accepted export
    frame = pd.read_parquet(tmp_path / "up/LEMD.parquet").assign(s=2.0)
    gru_data.write_parquet(frame, tmp_path / "up/LEMD.parquet")
    manifest = json.loads((tmp_path / "up/manifest.json").read_text())
    manifest["files"]["LEMD.parquet"] = gru_data.sha256_file(tmp_path / "up/LEMD.parquet")
    gru_data.write_manifest(tmp_path / "up", manifest)
    gru_data.check_export(tmp_path / "up")
    with pytest.raises(SystemExit, match="not the export accepted"):
        run("--check")
    run("--kernels", "--stage", "ladder")  # the kernels stay pinned to the accepted one, whatever the folder holds
    assert accepted in (tmp_path / "kernels/ladder/part1/awr-gru-ladder-1.py").read_text()
    (tmp_path / "units/gru_dataset.json").unlink()
    for mode in (["--check"], ["--kernels", "--stage", "ladder"]):
        with pytest.raises(SystemExit, match="no accepted dataset"):
            run(*mode)


@pytest.mark.parametrize("damage", ["footer", "schema_metadata", "field_metadata", "float32", "large_string",
                                    "pandas_writer"])
def test_a_parquet_carries_nothing_but_its_typed_data(tmp_path, damage):
    up = tmp_path / "up"
    gru_data.export(_tables(tmp_path / "base"), up, RECORD)
    path = up / "LEMD.parquet"
    table = pq.read_table(path)
    secret = {b"note": b"2025-01-02 00:20 y_wind=1"}
    if damage == "footer":
        with pq.ParquetWriter(path, table.schema) as writer:
            writer.write_table(table)
            writer.add_key_value_metadata({"note": "2025-01-02 00:20 y_wind=1"})
    elif damage == "pandas_writer":
        table.to_pandas().to_parquet(path, index=False)
    else:
        if damage == "schema_metadata":
            table = table.replace_schema_metadata(secret)
        elif damage == "field_metadata":
            table = table.cast(table.schema.set(5, table.schema.field(5).with_metadata(secret)))
        else:
            name, kind = ("s", pa.float32()) if damage == "float32" else ("icao", pa.large_string())
            at = table.schema.get_field_index(name)
            table = table.set_column(at, name, table[name].cast(kind))
        pq.write_table(table, path)
    manifest = json.loads((up / "manifest.json").read_text())
    manifest["files"]["LEMD.parquet"] = gru_data.sha256_file(path)
    gru_data.write_manifest(up, manifest)
    with pytest.raises(ValueError, match="metadata|types"):
        gru_data.check_export(up)


@pytest.mark.parametrize("damage", ["gap", "twice", "order"])
def test_every_airport_holds_the_whole_calendar_once(tmp_path, damage):
    up = tmp_path / "up"
    gru_data.export(_tables(tmp_path / "base"), up, RECORD)
    frame = pd.read_parquet(up / "LEBL.parquet")
    broken = {"gap": frame.iloc[[0, 2]], "twice": frame.iloc[[0, 1, 1, 2]], "order": frame.iloc[[1, 0, 2]]}[damage]
    with pytest.raises(ValueError, match="calendar"):
        gru_data.export(_tables(tmp_path / "bad", LEBL=_table("LEBL").iloc[list(broken.index)]), tmp_path / "no", RECORD)
    gru_data.write_parquet(broken, up / "LEBL.parquet")
    manifest = json.loads((up / "manifest.json").read_text())
    manifest["files"]["LEBL.parquet"] = gru_data.sha256_file(up / "LEBL.parquet")
    gru_data.write_manifest(up, manifest)
    with pytest.raises(ValueError, match="calendar"):
        gru_data.check_export(up)


def test_the_calendar_is_every_half_hour_of_2012_to_2024(monkeypatch):
    monkeypatch.undo()
    every = gru_data.calendar()
    assert len(every) == 227_952 and str(every[0]) == "2012-01-01 00:20:00+00:00"
    assert str(every[-1]) == "2024-12-31 23:50:00+00:00"

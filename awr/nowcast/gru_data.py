"""What rung (d) uploads to Kaggle (protocol 8.1; plan 9.2): the base table of 2012-2024 and nothing of 2025+.

Per airport: the keys, the usability flags, the features, the labels and the period columns.  Certificates and daily
provenance stay on the Mac.  The last t0 of 2024 have leads valid in 2025: their labels are already absent (a label
there stops the export) and their daily features are published as absent.  Those cases are purged for those leads;
whether the network may read that daily value as an input of its other leads is open (T9 report).
"""
from __future__ import annotations

import base64
import json
import re
import shutil
import tempfile
from collections.abc import Mapping
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from awr.custody import PHASE7_AIRPORTS, TEST_START, sha256_file
from awr.nowcast import features as ft
from awr.nowcast.tramo import TRAIN_START

LABELS = (*(f"y_{event}_k{k}" for event in ("wind", "v800", "v1500") for k in ft.LEADS),
          *(f"y_wind3h_k{k}" for k in range(3, 7)))
COLUMNS = ("icao", "t0", *(f"has_metar_{risk}" for risk in ft.RISKS), *ft.FEATURE_COLUMNS, *LABELS,
           *(f"{name}_k{k}" for name in ("tramo", "tramo_refit") for k in ft.LEADS))
MANIFEST = "manifest.json"
METADATA = "dataset-metadata.json"  # of the Kaggle CLI
FILES = tuple(f"{site}.parquet" for site in PHASE7_AIRPORTS)
SCHEMA = "awr-phase8-gru-upload-v1"
RECORD_KEYS = ("protocol_sha256", "lat_metar_min", "satellite_branch", "base_table_sha256")
DATASET = "awr-gru-dev"
_SHA256 = re.compile(r"[0-9a-f]{64}")
_CREATED_BY = re.compile(r"parquet-cpp-arrow version [0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}(-SNAPSHOT)?")


def _type(name: str) -> pa.DataType:
    if name.startswith("has_metar_"):
        return pa.bool_()
    if name == "icao" or name.startswith("tramo"):
        return pa.string()
    return pa.timestamp("ns", tz="UTC") if name == "t0" else pa.float64()


TYPED = pa.schema([(name, _type(name)) for name in COLUMNS])  # and no metadata of any kind


def calendar() -> pd.DatetimeIndex:
    """The issue times every airport holds: each half hour of 2012-2024."""
    return pd.date_range(TRAIN_START + pd.Timedelta(minutes=20), TEST_START, freq="30min", inclusive="left").as_unit("ns")


def write_parquet(frame: pd.DataFrame, path: Path) -> None:
    table = pa.Table.from_pandas(frame, schema=TYPED, preserve_index=False).replace_schema_metadata(None)
    pq.write_table(table, path, compression="zstd")


def _check_layout(path: Path) -> None:
    """Types, and nothing in the file besides the data: its footer is uploaded too."""
    schema, footer = pq.read_schema(path), pq.read_metadata(path)
    if schema.names != list(COLUMNS):
        raise ValueError(f"{path.name}: other columns than those of the upload")
    if schema.types != TYPED.types:
        raise ValueError(f"{path.name}: other types than those of the upload")
    if schema.metadata or any(field.metadata for field in schema):
        raise ValueError(f"{path.name}: metadata of the file or of a field")
    stored = footer.metadata or {}
    if set(stored) != {b"ARROW:schema"} or len(base64.b64decode(stored[b"ARROW:schema"])) > TYPED.serialize().size + 8:
        raise ValueError(f"{path.name}: metadata in the footer")
    if not _CREATED_BY.fullmatch(footer.created_by):
        raise ValueError(f"{path.name}: metadata in the writer name")
    for group in range(footer.num_row_groups):
        for column in range(footer.num_columns):
            if getattr(footer.row_group(group).column(column), "metadata", None):
                raise ValueError(f"{path.name}: metadata of a column chunk")


def _canonical(content: Mapping) -> str:
    return json.dumps(content, indent=2, sort_keys=True) + "\n"


def write_manifest(folder: Path, manifest: Mapping) -> None:
    (Path(folder) / MANIFEST).write_text(_canonical(manifest))


def metadata(user: str) -> dict:
    return {"title": DATASET, "id": f"{user}/{DATASET}", "licenses": [{"name": "other"}]}


def _hashes(value, names) -> bool:
    return (isinstance(value, dict) and set(value) == set(names)
            and all(isinstance(v, str) and _SHA256.fullmatch(v) for v in value.values()))


def _closed_json(path: Path) -> dict:
    """A file that is uploaded as text says only what it parses to: no repeated key, padding or other layout."""
    raw = path.read_bytes()
    content = json.loads(raw)
    if not isinstance(content, dict) or raw != _canonical(content).encode():
        raise ValueError(f"{path.name}: not in the canonical layout")
    return content


def _check_manifest(path: Path) -> dict:
    """The closed schema of the manifest: these keys, these kinds of value and nothing that could carry data."""
    manifest = _closed_json(path)
    if set(manifest) != {"schema", "files", *RECORD_KEYS}:
        raise ValueError(f"manifest: other keys than those of the schema: {sorted(manifest)}")
    lat = manifest["lat_metar_min"]
    good = {
        "schema": manifest["schema"] == SCHEMA,
        "protocol_sha256": _hashes({"p": manifest["protocol_sha256"]}, "p"),
        "lat_metar_min": type(lat) in (int, float) and lat == 10,  # amendment A1.1
        "satellite_branch": manifest["satellite_branch"] in ("mac", "mixed", "kaggle", "none"),
        "base_table_sha256": _hashes(manifest["base_table_sha256"], PHASE7_AIRPORTS),
        "files": _hashes(manifest["files"], FILES),
    }
    bad = [name for name, fine in good.items() if not fine]
    if bad:
        raise ValueError(f"manifest: values outside the schema: {bad}")
    return manifest


def _is_own_export(folder: Path) -> bool:
    if folder.is_symlink() or not folder.is_dir():
        return False
    names = {path.name for path in folder.iterdir()}
    if not names:
        return True
    if not names <= {*FILES, MANIFEST, METADATA} or MANIFEST not in names:
        return False
    try:
        return json.loads((folder / MANIFEST).read_text()).get("schema") == SCHEMA
    except (ValueError, AttributeError):
        return False


def _check_destination(out: Path, tables: Mapping[str, Path]) -> None:
    """Never over, inside or around what is read; and only ever over an export of this module."""
    target = out.resolve()
    for path in tables.values():
        for source in (Path(path).resolve().parent, Path(path).parent.resolve()):
            if target == source or source in target.parents or target in source.parents:
                raise ValueError(f"the destination {out} overlaps the base table")
    if (out.exists() or out.is_symlink()) and not _is_own_export(out):
        raise ValueError(f"{out} exists and is not an earlier export: it is not replaced")


def _beyond(frame: pd.DataFrame, lead: int) -> np.ndarray:
    return (frame["t0"] + pd.Timedelta(hours=lead) >= TEST_START).to_numpy()


def _check_rows_and_labels(site: str, frame: pd.DataFrame) -> None:
    if frame["t0"].isna().any() or (frame["t0"] < TRAIN_START).any() or (frame["t0"] >= TEST_START).any():
        raise ValueError(f"{site}: a row outside 2012-2024 (nothing of 2025 or later is uploaded)")
    if not frame["icao"].eq(site).all():
        raise ValueError(f"{site}: rows of another airport")
    for name in LABELS:
        if frame.loc[_beyond(frame, int(name.rsplit("_k", 1)[1])), name].notna().any():
            raise ValueError(f"{site}: {name} holds a label of 2025 or later")
    got, every = pd.DatetimeIndex(frame["t0"]).as_unit("ns"), calendar()
    if len(got) != len(every) or not np.array_equal(got.asi8, every.asi8):
        raise ValueError(f"{site}: not the whole calendar, once each and in order (a fit would lose emissions)")


def _daily_beyond(frame: pd.DataFrame):
    """``(rows valid in 2025+, logit column, indicator column)`` of every daily feature."""
    for risk in ft.RISKS:
        for lead in ft.LEADS:
            yield _beyond(frame, lead), f"a0_{risk}_logit_k{lead}", f"a0_{risk}_missing_k{lead}"


def export(tables: Mapping[str, Path], out: Path, record: Mapping,
           verified: Mapping[str, str] | None = None, user: str | None = None) -> None:
    """The upload folder, one airport at a time, built aside and put in place when complete and checked.

    ``verified`` are the SHA-256 of the base table the caller checked; ``record`` (:data:`RECORD_KEYS`) goes into
    the manifest; ``user`` adds the metadata file of the Kaggle CLI.
    """
    if set(tables) != set(PHASE7_AIRPORTS):
        raise ValueError(f"the base table needs the 12 airports; got {sorted(tables)}")
    out = Path(out)
    _check_destination(out, tables)
    out.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{out.name}.new.", dir=out.parent))
    try:
        for site in PHASE7_AIRPORTS:
            frame = pq.read_table(tables[site], columns=list(COLUMNS)).to_pandas()
            if verified is not None and sha256_file(tables[site]) != verified[site]:
                raise ValueError(f"{site}: the base table changed since it was verified")
            _check_rows_and_labels(site, frame)
            for rows, logit, missing in _daily_beyond(frame):
                frame.loc[rows, logit] = np.nan
                frame.loc[rows, missing] = 1.0
            write_parquet(frame, staging / f"{site}.parquet")
        write_manifest(staging, {**record, "schema": SCHEMA,
                                 "files": {name: sha256_file(staging / name) for name in FILES}})
        if user is not None:
            (staging / METADATA).write_text(_canonical(metadata(user)))
        check_export(staging)
        if out.exists():  # the earlier export stays until the new one is in place
            old = Path(tempfile.mkdtemp(prefix=f".{out.name}.old.", dir=out.parent))
            out.replace(old)
            staging.replace(out)
            shutil.rmtree(old)
        else:
            staging.replace(out)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def check_export(folder: Path) -> dict:
    """The folder as it would be uploaded: the 12 files of its manifest and no other, a manifest of the closed
    schema, their exact columns, and nothing of 2025+ in rows, labels or daily features.  Returns the manifest.
    Run it again before uploading."""
    folder = Path(folder)
    entries = list(folder.iterdir())
    if any(path.is_symlink() or not path.is_file() for path in entries):
        raise ValueError("the upload holds something that is not a plain file")
    found = {path.name for path in entries} - {METADATA}
    if found != {*FILES, MANIFEST}:
        raise ValueError(f"the upload holds other files than the 12 airports: {sorted(found ^ {*FILES, MANIFEST})}")
    manifest = _check_manifest(folder / MANIFEST)
    if (folder / METADATA).is_file():
        content = _closed_json(folder / METADATA)
        user = str(content.get("id", "")).split("/")[0]
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", user) or content != metadata(user):
            raise ValueError("dataset metadata outside the schema")
    checked = ["icao", "t0", *LABELS, *(f"a0_{risk}_{part}_k{k}" for risk in ft.RISKS for k in ft.LEADS
                                        for part in ("logit", "missing"))]
    for site in PHASE7_AIRPORTS:
        path = folder / f"{site}.parquet"
        if sha256_file(path) != manifest["files"][path.name]:
            raise ValueError(f"{path.name}: differs from the SHA-256 of its manifest")
        _check_layout(path)
        frame = pq.read_table(path, columns=checked).to_pandas()
        _check_rows_and_labels(site, frame)
        for rows, logit, missing in _daily_beyond(frame):
            if frame.loc[rows, logit].notna().any() or not frame.loc[rows, missing].eq(1).all():
                raise ValueError(f"{site}: {logit} holds a daily value valid in 2025 or later")
    return manifest


def identity(folder: Path) -> dict:
    """What tells one exported dataset from any other, after checking it."""
    manifest = check_export(folder)
    return {"dataset_sha256": sha256_file(Path(folder) / MANIFEST), "dataset_files": manifest["files"]}

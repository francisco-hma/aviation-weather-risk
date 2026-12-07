"""What rung (d) uploads to Kaggle (protocol 8.1; plan 9.2): the base table of 2012-2024 and nothing of 2025+.

Per airport: the keys, the usability flags, the features, the labels and the period columns.  Certificates and daily
provenance stay on the Mac.  The last t0 of 2024 have leads valid in 2025: their labels are already absent (a label
there stops the export) and their daily features are published as absent.  Those cases are purged for those leads;
whether the network may read that daily value as an input of its other leads is open (T9 report).
"""
from __future__ import annotations

import json
import shutil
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


def _daily_beyond(frame: pd.DataFrame):
    """``(rows valid in 2025+, logit column, indicator column)`` of every daily feature."""
    for risk in ft.RISKS:
        for lead in ft.LEADS:
            yield _beyond(frame, lead), f"a0_{risk}_logit_k{lead}", f"a0_{risk}_missing_k{lead}"


def export(tables: Mapping[str, Path], out: Path, record: Mapping | None = None,
           verified: Mapping[str, str] | None = None) -> None:
    """The upload folder, one airport at a time, built aside and renamed in one step.

    ``verified`` are the SHA-256 of the base table the caller checked; ``record`` goes into the manifest.
    """
    if set(tables) != set(PHASE7_AIRPORTS):
        raise ValueError(f"the base table needs the 12 airports; got {sorted(tables)}")
    out = Path(out)
    staging = out.with_name(out.name + ".staging")
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    try:
        for site in PHASE7_AIRPORTS:
            frame = pq.read_table(tables[site], columns=list(COLUMNS)).to_pandas()
            if verified is not None and sha256_file(tables[site]) != verified[site]:
                raise ValueError(f"{site}: the base table changed since it was verified")
            _check_rows_and_labels(site, frame)
            for rows, logit, missing in _daily_beyond(frame):
                frame.loc[rows, logit] = np.nan
                frame.loc[rows, missing] = 1.0
            pq.write_table(pa.Table.from_pandas(frame, preserve_index=False), staging / f"{site}.parquet",
                           compression="zstd")
        manifest = {**(record or {}), "files": {name: sha256_file(staging / name) for name in FILES}}
        (staging / MANIFEST).write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
        check_export(staging)
        shutil.rmtree(out, ignore_errors=True)
        staging.replace(out)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def check_export(folder: Path) -> dict:
    """The folder as it would be uploaded: the 12 files of its manifest and no other, their exact columns, and
    nothing of 2025+ in rows, labels or daily features.  Returns the manifest.  Run it again before uploading."""
    folder = Path(folder)
    found = {path.name for path in folder.iterdir()} - {METADATA}
    if found != {*FILES, MANIFEST}:
        raise ValueError(f"the upload holds other files than the 12 airports: {sorted(found ^ {*FILES, MANIFEST})}")
    manifest = json.loads((folder / MANIFEST).read_text())
    if set(manifest["files"]) != set(FILES):
        raise ValueError("the manifest does not pin the 12 airports")
    for site in PHASE7_AIRPORTS:
        path = folder / f"{site}.parquet"
        if sha256_file(path) != manifest["files"][path.name]:
            raise ValueError(f"{path.name}: differs from the SHA-256 of its manifest")
        if tuple(pq.read_schema(path).names) != COLUMNS:
            raise ValueError(f"{path.name}: other columns than those of the upload")
        frame = pq.read_table(path).to_pandas()
        _check_rows_and_labels(site, frame)
        for rows, logit, missing in _daily_beyond(frame):
            if frame.loc[rows, logit].notna().any() or not frame.loc[rows, missing].eq(1).all():
                raise ValueError(f"{site}: {logit} holds a daily value valid in 2025 or later")
    return manifest

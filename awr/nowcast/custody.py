"""Physical METAR partition and positive development allow-lists for phase 8."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from awr import fog
from awr.config import DATA_DIR
from awr.custody import (
    MANIFEST_PATH as PHASE7_MANIFEST,
)
from awr.custody import (
    NEW_AIRPORTS,
    PHASE7_AIRPORTS,
    PROSPECTIVE_ONLY,
    TEST_START,
    CustodyError,
    DevReader,
    sha256_file,
)
from awr.nowcast.labels import wind_event

RESULTS = PHASE7_MANIFEST.parents[1] / "phase8"
REPO = RESULTS.parents[1]
ALLOWLIST = RESULTS / "dev_inputs_allowlist.json"
TEST_PREDICTIONS = "results/phase7/test/test_predictions.parquet"  # in the repository, not in the data
# Source airports of the fog A0 fit that are not phase 8 airports: development copies of their own.
TRAINING_ONLY = tuple(site for site in fog.SITES_IFS if site not in PHASE7_AIRPORTS)


def daily_columns() -> dict[str, frozenset[str]]:
    """Every daily source, with the only columns (case keys and probabilities) that may be read from it.

    Some hold observations (2025+ in the published test and the phase 1 verification files).
    """
    columns = {
        TEST_PREDICTIONS: frozenset(
            ("hazard", "icao", "event", "init_time", "valid_time", "lead_h", "night", "p_A0", "p_B")
        )
    }
    for site in PHASE7_AIRPORTS:
        probability = f"p_pool_cor_{wind_event(site).event_id}"
        rel = f"phase1/verif_{site}" if site in PROSPECTIVE_ONLY else f"phase7/a0/predictions_wind_{site}"
        columns[f"{rel}.parquet"] = frozenset(("init_time", "valid_time", "lead_h", probability))
    for risk, candidate in (("wind", "V5"), ("fog", "N7")):
        columns[f"phase7/m3/pred_{risk}_{candidate}.parquet"] = frozenset(("rid", "year", "p"))
    columns["phase7/m3/frame_wind.parquet"] = frozenset(("icao", "init_time", "valid_time", "lead_h"))
    columns["phase7/m3/frame_fog.parquet"] = frozenset(("icao", "run", "night"))
    return columns


class DailySources:
    """Pinned daily files: digest checked first, and no column outside :func:`daily_columns` is parsed."""

    def __init__(self, data_dir: Path = DATA_DIR, allowlist: Path = ALLOWLIST, repo: Path = REPO):
        self.data_dir, self.repo = Path(data_dir), Path(repo)
        self.files: dict[str, dict] = json.loads(Path(allowlist).read_text()).get("daily", {})

    def path(self, rel: str) -> Path:
        return (self.repo if rel == TEST_PREDICTIONS else self.data_dir) / rel

    def read(self, rel: str, columns: list[str]) -> pd.DataFrame:
        permitted = daily_columns().get(rel)
        if permitted is None or rel not in self.files:
            raise CustodyError(f"{rel}: not a daily source of the development allow-list")
        if not columns or not set(columns) <= permitted:
            raise CustodyError(f"{rel}: only these columns may be read: {sorted(permitted)}")
        data = self.path(rel).read_bytes()
        if hashlib.sha256(data).hexdigest() != self.files[rel]["sha256"]:
            raise CustodyError(f"{rel}: does not match the SHA-256 of the allow-list")
        return pq.read_table(pa.BufferReader(data), columns=list(columns)).to_pandas()


def _metar_path(site: str, side: str) -> str:
    if site not in PHASE7_AIRPORTS:
        raise CustodyError(f"{site}: unknown phase 8 airport")
    phase = "phase7" if side == "dev" and site in NEW_AIRPORTS else "phase8"
    folder = "metar_ext" if site == "LEZL" and phase == "phase7" else "metar"
    return f"{phase}/{side}/{folder}/{site}.parquet"


class DevelopmentMetar(DevReader):
    """Only these twelve development partitions may be opened, with the manifest digest."""

    def __init__(self, data_dir: Path = DATA_DIR, allowlist: Path = RESULTS / "dev_inputs_allowlist.json"):
        super().__init__(allowlist, data_dir)
        permitted = {_metar_path(site, "dev") for site in PHASE7_AIRPORTS}
        if self.files.keys() != permitted:
            raise CustodyError("phase 8 METAR allow-list does not match the development paths")

    def metar_path(self, icao: str) -> str:
        return _metar_path(icao, "dev")


def _training_path(site: str, side: str) -> str:
    if site not in TRAINING_ONLY:
        raise CustodyError(f"{site}: not a training-only airport of the fog A0")
    return f"phase8/{side}/metar_training/{site}.parquet"


class TrainingMetar(DevReader):
    """The pinned development copies of the training-only airports, and nothing else."""

    def __init__(self, data_dir: Path = DATA_DIR, allowlist: Path = ALLOWLIST):
        self.data_dir = Path(data_dir)
        self.files = json.loads(Path(allowlist).read_text()).get("fog_training", {})
        if self.files.keys() != {_training_path(site, "dev") for site in TRAINING_ONLY}:
            raise CustodyError("the training METAR allow-list does not match the development paths")

    def metar_path(self, icao: str) -> str:
        return _training_path(icao, "dev")


def _partition(source: Path, dev: Path, closed: Path) -> tuple[str, str]:
    """Route by valid only. Publish the closed copy already locked and without logging its contents."""
    parquet = pq.ParquetFile(source)
    cutoff = pa.scalar(TEST_START.to_pydatetime(), type=parquet.schema_arrow.field("valid").type)
    with TemporaryDirectory(dir=dev.parent) as scratch_dev, TemporaryDirectory(dir=closed.parent) as scratch_closed:
        open_tmp = Path(scratch_dev) / dev.name
        closed_tmp = Path(scratch_closed) / closed.name
        with (
            pq.ParquetWriter(open_tmp, parquet.schema_arrow, compression="zstd") as before,
            pq.ParquetWriter(closed_tmp, parquet.schema_arrow, compression="zstd") as after,
        ):
            for batch in parquet.iter_batches():
                mask = pc.fill_null(pc.less(batch["valid"], cutoff), False)
                before.write_batch(batch.filter(mask))
                after.write_batch(batch.filter(pc.invert(mask)))
        open_sha, closed_sha = sha256_file(open_tmp), sha256_file(closed_tmp)
        os.chmod(closed_tmp, 0)
        closed_tmp.replace(closed)
        open_tmp.replace(dev)
    return open_sha, closed_sha


def _write_json(path: Path, content: dict) -> None:
    with TemporaryDirectory(dir=path.parent) as scratch:
        temp = Path(scratch) / path.name
        temp.write_text(json.dumps(content, indent=2, sort_keys=True) + "\n")
        temp.replace(path)


def pin_daily_sources(data_dir: Path = DATA_DIR, allowlist: Path = ALLOWLIST, repo: Path = REPO) -> None:
    """Add the digest of each daily source to the allow-list. A digest already pinned never changes."""
    content = json.loads(allowlist.read_text())
    sources = DailySources(data_dir, allowlist, repo)
    for rel in daily_columns():
        digest = sha256_file(sources.path(rel))
        if sources.files.get(rel, {}).get("sha256", digest) != digest:
            raise CustodyError(f"{rel}: does not match the SHA-256 of the allow-list")
        sources.files[rel] = {"sha256": digest}
    _write_json(allowlist, {**content, "daily": sources.files})


def _split_site(data_dir: Path, site: str, rel: str, closed_rel: str, record: dict | None) -> dict:
    """Split one source by ``valid`` the first time; afterwards only the development copy is opened."""
    dev, closed = data_dir / rel, data_dir / closed_rel
    dev.parent.mkdir(parents=True, exist_ok=True)
    for folder in (closed.parent.parent, closed.parent):
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        folder.chmod(0o700)
    if record is not None:
        if record["path"] != closed_rel or closed.is_symlink() or closed.stat().st_mode & 0o777:
            raise CustodyError(f"{site}: closed partition differs from its manifest or is unlocked")
        if sha256_file(dev) != record["dev_sha256"]:
            raise CustodyError(f"{site}: development copy differs from its phase 8 manifest")
        return record
    dev_sha, closed_sha = _partition(data_dir / "metar" / f"{site}.parquet", dev, closed)
    return {"path": closed_rel, "sha256": closed_sha, "dev_sha256": dev_sha}


def prepare_training_metar(data_dir: Path = DATA_DIR, results: Path = RESULTS) -> None:
    """Development copies (before 2025) of the training-only airports, pinned like the other METAR."""
    manifest_path, allowlist = results / "custody_manifest.json", results / "dev_inputs_allowlist.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    previous = manifest.get("metar_training", {})
    records, allowed = {}, {}
    for site in TRAINING_ONLY:
        rel, closed_rel = _training_path(site, "dev"), _training_path(site, "custody")
        records[site] = _split_site(data_dir, site, rel, closed_rel, previous.get(site))
        allowed[rel] = {"icao": site, "kind": "metar_dev", "sha256": records[site]["dev_sha256"]}
    _write_json(manifest_path, {**manifest, "metar_training": records})
    _write_json(allowlist, {**json.loads(allowlist.read_text()), "fog_training": allowed})


def prepare_metar(
    data_dir: Path = DATA_DIR, results: Path = RESULTS, phase7_manifest: Path = PHASE7_MANIFEST
) -> None:
    """Prepare both manifests without opening any existing closed partition."""
    prior = json.loads(phase7_manifest.read_text())
    manifest_path = results / "custody_manifest.json"
    previous = json.loads(manifest_path.read_text())["metar"] if manifest_path.exists() else {}
    allowed, closed_files = {}, {}
    for site in NEW_AIRPORTS:
        rel = _metar_path(site, "dev")
        entry = prior["entries"][rel.removeprefix("phase7/dev/")]
        dev_record, test_record = entry["dev"], entry["test"]
        if rel != dev_record["path"] or sha256_file(data_dir / rel) != dev_record["sha256"]:
            raise CustodyError(f"{site}: phase 7 development copy differs from its manifest")
        allowed[rel] = {"icao": site, "kind": "metar_dev", "sha256": dev_record["sha256"]}
        closed_files[site] = {"path": "phase7/custody/" + test_record["path"], "sha256": test_record["sha256"]}

    for site in PROSPECTIVE_ONLY:
        rel, closed_rel = _metar_path(site, "dev"), _metar_path(site, "custody")
        record = _split_site(data_dir, site, rel, closed_rel, previous.get(site))
        allowed[rel] = {"icao": site, "kind": "metar_dev", "sha256": record["dev_sha256"]}
        closed_files[site] = record

    results.mkdir(parents=True, exist_ok=True)
    kept = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    _write_json(manifest_path, {
        **kept, "data_dir": "AWR_DATA_DIR", "test_start": TEST_START.isoformat(), "metar": closed_files,
    })
    allowlist = results / "dev_inputs_allowlist.json"
    previous_list = json.loads(allowlist.read_text()) if allowlist.exists() else {}
    _write_json(allowlist, {**previous_list, "data_dir": "AWR_DATA_DIR", "files": allowed})

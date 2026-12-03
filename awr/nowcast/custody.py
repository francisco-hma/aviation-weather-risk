"""Physical METAR partition and positive development allow-list for phase 8."""
from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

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

RESULTS = PHASE7_MANIFEST.parents[1] / "phase8"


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
        rel = _metar_path(site, "dev")
        closed_rel = _metar_path(site, "custody")
        dev, closed = data_dir / rel, data_dir / closed_rel
        dev.parent.mkdir(parents=True, exist_ok=True)
        for folder in (closed.parent.parent, closed.parent):
            folder.mkdir(mode=0o700, exist_ok=True)
            folder.chmod(0o700)
        if site in previous:
            record = previous[site]
            if record["path"] != closed_rel or closed.is_symlink() or closed.stat().st_mode & 0o777:
                raise CustodyError(f"{site}: closed partition differs from its manifest or is unlocked")
            dev_sha, closed_sha = sha256_file(dev), record["sha256"]
            if dev_sha != record["dev_sha256"]:
                raise CustodyError(f"{site}: development copy differs from its phase 8 manifest")
        else:
            dev_sha, closed_sha = _partition(data_dir / "metar" / f"{site}.parquet", dev, closed)
        allowed[rel] = {"icao": site, "kind": "metar_dev", "sha256": dev_sha}
        closed_files[site] = {"path": closed_rel, "sha256": closed_sha, "dev_sha256": dev_sha}

    results.mkdir(parents=True, exist_ok=True)
    _write_json(manifest_path, {"data_dir": "AWR_DATA_DIR", "test_start": TEST_START.isoformat(), "metar": closed_files})
    _write_json(results / "dev_inputs_allowlist.json", {"data_dir": "AWR_DATA_DIR", "files": allowed})

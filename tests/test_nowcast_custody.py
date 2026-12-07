import builtins
import io
import json
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq
import pytest

from awr.custody import NEW_AIRPORTS, PROSPECTIVE_ONLY, CustodyError, sha256_file
from awr.nowcast import fog_a0
from awr.nowcast.custody import (
    TRAINING_ONLY,
    DevelopmentMetar,
    TrainingMetar,
    prepare_metar,
    prepare_training_metar,
)


def test_custody_is_unreadable_and_development_is_pinned(tmp_path, monkeypatch):
    entries = {}
    before = pd.Timestamp("2024-12-31 23:30Z")
    after = pd.Timestamp("2025-01-01 00:00Z")
    closed_paths = set()
    for site in NEW_AIRPORTS:
        folder = "metar_ext" if site == "LEZL" else "metar"
        rel = f"{folder}/{site}.parquet"
        dev = tmp_path / "phase7/dev" / rel
        dev.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame({"valid": [before], "metar": ["before"]}).to_parquet(dev)
        test_rel = f"{folder}/{site}.from2025-01-01.parquet"
        closed_paths.add(tmp_path / "phase7/custody" / test_rel)
        entries[rel] = {
            "dev": {"path": "phase7/dev/" + rel, "sha256": sha256_file(dev)},
            "test": {"path": test_rel, "sha256": "a" * 64},
        }
    for site in PROSPECTIVE_ONLY:
        source = tmp_path / f"metar/{site}.parquet"
        source.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame({"valid": [after, before], "metar": ["closed", "before"]}).to_parquet(source)
        closed_paths.add(tmp_path / f"phase8/custody/metar/{site}.parquet")

    phase7 = tmp_path / "phase7.json"
    phase7.write_text(json.dumps({"entries": entries}))
    results = tmp_path / "results"
    prepare_metar(tmp_path, results, phase7)
    for site in PROSPECTIVE_ONLY:
        closed = tmp_path / f"phase8/custody/metar/{site}.parquet"
        assert not closed.stat().st_mode & 0o777

    # The real protection is mode 000 (asserted above). On top of it, fail if the second run asks
    # Python or pyarrow for a closed path, which would still work on a machine that ignores modes.
    def guard(real):
        def guarded(source, *args, **kwargs):
            if isinstance(source, (str, Path)):
                assert Path(source) not in closed_paths, f"closed partition opened: {source}"
            return real(source, *args, **kwargs)

        return guarded

    with monkeypatch.context() as patch:
        for module, name in ((builtins, "open"), (io, "open"), (pq, "ParquetFile"), (pq, "read_table")):
            patch.setattr(module, name, guard(getattr(module, name)))
        locked = tmp_path / "phase8/custody/metar/LEMD.parquet"
        for attempt in (lambda: sha256_file(locked), locked.read_bytes, lambda: pq.ParquetFile(locked)):
            with pytest.raises(AssertionError, match="closed partition"):
                attempt()
        prepare_metar(tmp_path, results, phase7)
    reader = DevelopmentMetar(tmp_path, results / "dev_inputs_allowlist.json")
    for site in (*PROSPECTIVE_ONLY, *NEW_AIRPORTS):
        assert reader.metar(site)["metar"].tolist() == ["before"]
    for forbidden in (*closed_paths, "metar/LEMD.parquet", "../outside"):
        with pytest.raises(CustodyError):
            reader.read_bytes(forbidden)
    dev = tmp_path / reader.metar_path("LEMD")
    dev.write_bytes(b"changed")
    with pytest.raises(CustodyError, match="SHA-256"):
        reader.metar("LEMD")


def test_training_airports_are_read_from_pinned_copies_with_the_originals_unreadable(tmp_path):
    before, after = pd.Timestamp("2024-06-30 23:30Z"), pd.Timestamp("2025-01-01 00:00Z")
    originals = []
    for site in TRAINING_ONLY:
        source = tmp_path / f"metar/{site}.parquet"
        source.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame({"valid": [after, before], "metar": ["closed", "before"]}).to_parquet(source)
        originals.append(source)
    results = tmp_path / "results"
    results.mkdir()
    allowlist = results / "dev_inputs_allowlist.json"
    allowlist.write_text(json.dumps({"files": {}, "daily": {}}))
    prepare_training_metar(tmp_path, results)
    try:
        for source in originals:
            source.chmod(0)
        prepare_training_metar(tmp_path, results)  # a second run opens neither the original nor the closed side
        for site in TRAINING_ONLY:
            assert fog_a0.source_metar(site, tmp_path, allowlist)[1]["metar"].tolist() == ["before"]
            closed = tmp_path / f"phase8/custody/metar_training/{site}.parquet"
            assert not closed.stat().st_mode & 0o777
        reader = TrainingMetar(tmp_path, allowlist)
        for forbidden in ("metar/LEDA.parquet", "phase8/custody/metar_training/LEDA.parquet"):
            with pytest.raises(CustodyError):
                reader.read_bytes(forbidden)
        (tmp_path / reader.metar_path("LEDA")).write_bytes(b"changed")
        with pytest.raises(CustodyError, match="SHA-256"):
            fog_a0.source_metar("LEDA", tmp_path, allowlist)
    finally:
        for source in originals:
            source.chmod(0o600)


def test_preparing_the_airports_keeps_the_training_record(tmp_path):
    results = tmp_path / "results"
    results.mkdir()
    (results / "custody_manifest.json").write_text(json.dumps({"metar": {}, "metar_training": {"LEDA": "kept"}}))
    phase7 = tmp_path / "phase7.json"
    entries = {}
    for site in NEW_AIRPORTS:
        folder = "metar_ext" if site == "LEZL" else "metar"
        dev = tmp_path / f"phase7/dev/{folder}/{site}.parquet"
        dev.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame({"valid": [pd.Timestamp("2024-01-01 00:00Z")]}).to_parquet(dev)
        entries[f"{folder}/{site}.parquet"] = {
            "dev": {"path": f"phase7/dev/{folder}/{site}.parquet", "sha256": sha256_file(dev)},
            "test": {"path": "x", "sha256": "a"},
        }
    phase7.write_text(json.dumps({"entries": entries}))
    for site in PROSPECTIVE_ONLY:
        source = tmp_path / f"metar/{site}.parquet"
        source.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame({"valid": [pd.Timestamp("2024-01-01 00:00Z")]}).to_parquet(source)
    prepare_metar(tmp_path, results, phase7)
    assert json.loads((results / "custody_manifest.json").read_text())["metar_training"] == {"LEDA": "kept"}

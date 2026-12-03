import json

import pandas as pd
import pytest

from awr.custody import NEW_AIRPORTS, PROSPECTIVE_ONLY, CustodyError, sha256_file
from awr.nowcast.custody import DevelopmentMetar, prepare_metar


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

    # Refuse even a request on a machine that can read mode-000 files (e.g. root).
    real_open = type(tmp_path).open

    def guarded_open(path, *args, **kwargs):
        assert path not in closed_paths
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(type(tmp_path), "open", guarded_open)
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

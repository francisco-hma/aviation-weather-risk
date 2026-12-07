#!/usr/bin/env python3
"""Protocol section 7 references (C, P, D_B, D_A0) at the cuts 2023-01-01, 2024-01-01 and 2025-01-01.

Default: ``--check-inputs`` checks the development inputs (path, schema footer, SHA-256 against its pin) without
reading any row into a table.  ``--fit`` builds and writes the tables and maps under ``results/phase8/refs/``; it
refuses to run, before reading or writing anything, unless the protocol carries its two verified RFC 3161 stamps
and the G0 annex gives ``LAT_METAR``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Callable
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq

from awr.config import DATA_DIR
from awr.custody import PHASE7_AIRPORTS, TEST_START, sha256_file
from awr.nowcast import refs
from awr.nowcast.custody import ALLOWLIST, REPO, RESULTS, DailySources, DevelopmentMetar, daily_columns
from awr.nowcast.fog_a0 import OUTPUT as FOG_A0_OUTPUT
from awr.nowcast.tramo import TRAIN_START

OUT = RESULTS / "refs"
PROTOCOL = REPO / "docs/nowcast_protocol.md"
SEAL = RESULTS / "protocol_seal.json"  # {"protocol": path, "stamps": [{"tsa", "tsr", "ca", "untrusted"}, ...]}
G0_ANNEX = RESULTS / "g0/annex.json"  # {"LAT_METAR_min": int, ...}
TSAS = {"freetsa", "digicert"}
FOG_A0_RECORD = RESULTS / "g0/fog_a0.json"


class Refused(SystemExit):
    pass


def _resolve(path: str | Path) -> Path:
    path = Path(path)
    return path if path.is_absolute() else REPO / path


def check_seal(seal: Path = SEAL, protocol: Path = PROTOCOL, verify: Callable | None = None) -> str:
    """SHA-256 of the protocol, only if both TSAs (freetsa.org and DigiCert) stamped exactly these bytes."""
    if verify is None:
        from awr.receipts import verify_timestamp as verify
    if not Path(seal).is_file():
        raise Refused(f"no protocol seal at {seal}: the protocol is not sealed")
    config = json.loads(Path(seal).read_text())
    if _resolve(config.get("protocol", "")) != Path(protocol):
        raise Refused("the seal names another protocol file")
    digest = hashlib.sha256(Path(protocol).read_bytes()).hexdigest()
    stamps = config.get("stamps", [])
    if {stamp.get("tsa") for stamp in stamps} != TSAS or len(stamps) != len(TSAS):
        raise Refused(f"the seal needs exactly one stamp of each of {sorted(TSAS)}")
    for stamp in stamps:
        tsr = _resolve(stamp["tsr"])
        if not tsr.is_file():
            raise Refused(f"{stamp['tsa']}: missing time-stamp response {tsr}")
        untrusted = _resolve(stamp["untrusted"]) if stamp.get("untrusted") else None
        if not verify(tsr.read_bytes(), digest, _resolve(stamp["ca"]), untrusted):
            raise Refused(f"{stamp['tsa']}: the time stamp does not verify against the protocol SHA-256")
    return digest


def lat_metar_from_annex(annex: Path = G0_ANNEX) -> pd.Timedelta:
    """``LAT_METAR`` frozen at G0 (protocol 4.3): a whole number of minutes, >= 10 and a multiple of 5."""
    if not Path(annex).is_file():
        raise Refused(f"no G0 annex at {annex}: LAT_METAR is not frozen")
    value = json.loads(Path(annex).read_text()).get("LAT_METAR_min")
    if not isinstance(value, int) or isinstance(value, bool) or value < 10 or value % 5:
        raise Refused(f"LAT_METAR_min of the G0 annex is not a valid latency: {value!r}")
    return pd.Timedelta(minutes=value)


def input_schemas() -> list[dict]:
    """Every input path with the columns refs needs, its schema (footer only) and its SHA-256 against its pin."""
    needed = {}
    reader = DevelopmentMetar()
    for site in PHASE7_AIRPORTS:
        needed[reader.metar_path(site)] = ["valid", "metar"]
    sources = DailySources()
    for rel, columns in daily_columns().items():
        if rel != "results/phase7/test/test_predictions.parquet":  # 2025+: never an input of a reference
            needed[rel] = sorted(columns)
    needed[FOG_A0_OUTPUT] = ["icao", "init_time", "valid_time", "p", "fit_cut", "descriptive"]
    allowed = json.loads(ALLOWLIST.read_text())
    pins = {rel: entry["sha256"] for rel, entry in {**allowed.get("files", {}), **allowed.get("daily", {})}.items()}
    pins[FOG_A0_OUTPUT] = json.loads(FOG_A0_RECORD.read_text())["output_sha256"]
    rows = []
    for rel, columns in needed.items():
        path = sources.path(rel) if rel in daily_columns() else DATA_DIR / rel
        row = {"path": rel, "exists": path.is_file(), "pinned": False}
        if row["exists"]:
            schema = pq.read_schema(path)
            row["missing"] = [c for c in columns if c not in schema.names]
            row["types"] = {c: str(schema.field(c).type) for c in columns if c in schema.names}
            row["pinned"] = rel in pins and sha256_file(path) == pins[rel]
        rows.append(row)
    return rows


def fit(lat_metar: pd.Timedelta, protocol_sha256: str, out: Path = OUT) -> None:
    from awr.nowcast.daily import fog_a0_dev, rolling_b, wind_a0
    from awr.nowcast.metar_text import from_iem

    reader = DevelopmentMetar()
    labels, cases, excluded, metar_sha = [], [], [], {}
    for site in PHASE7_AIRPORTS:
        frame = reader.metar(site, columns=["valid", "metar"])  # digest checked by the reader
        metar_sha[reader.metar_path(site)] = reader.files[reader.metar_path(site)]["sha256"]
        reports = [r for r in from_iem(site, frame) if r.observed_at < TEST_START]
        del frame
        site_labels, site_cases, site_excluded = refs.site_frames(site, reports, TRAIN_START, TEST_START, lat_metar)
        labels.append(site_labels)
        cases.append(refs.compact(site_cases))
        excluded.append(site_excluded)
    wind = [wind_a0(site) for site in PHASE7_AIRPORTS]  # LEMD and LEMG: the phase 1 A0 (protocol 6.2)
    daily = pd.concat([*wind, rolling_b("wind"), rolling_b("fog"), fog_a0_dev()], ignore_index=True)
    daily = daily.loc[daily["init_time"] < TEST_START]
    labels = pd.concat(labels, ignore_index=True).astype({"icao": "category", "event": "category"})
    cases = refs.compact(pd.concat(cases, ignore_index=True))
    daily_sha = sorted({f"{s}@{h}" for s, h in zip(daily["source"], daily["source_sha256"])})
    extra = {"protocol_sha256": protocol_sha256, "metar_sha256": metar_sha, "daily_sha256": daily_sha}
    maps = refs.fit_maps(cases, daily, refs.CUTS)  # one (risk, series) and one airport at a time
    del daily
    out.mkdir(parents=True, exist_ok=True)
    pd.concat(excluded, ignore_index=True).to_csv(out / "excluded_keys.csv", index=False, lineterminator="\n")
    for cut in refs.CUTS:
        refs.write_refs(refs.build_refs(labels, cases, None, cut, lat_metar, maps=maps[cut], extra=extra), out)


def main(argv=None, verify: Callable | None = None, run_fit: Callable = fit) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check-inputs", action="store_true", help="schemas and pins only (default)")
    mode.add_argument("--fit", action="store_true", help="build the references (only once the protocol is sealed)")
    parser.add_argument("--seal", type=Path, default=SEAL, help="protocol seal configuration (two .tsr)")
    parser.add_argument("--protocol", type=Path, default=PROTOCOL)
    parser.add_argument("--g0-annex", type=Path, default=G0_ANNEX)
    args = parser.parse_args(argv)
    if args.fit:
        digest = check_seal(args.seal, args.protocol, verify)  # before anything is read or written
        lat = lat_metar_from_annex(args.g0_annex)
        run_fit(lat, digest)
        return
    rows = input_schemas()
    print(json.dumps(rows, indent=2))
    if any(not r["exists"] or r.get("missing") or not r["pinned"] for r in rows):
        raise SystemExit("some reference input is missing, differs from its pin or lacks a column")


if __name__ == "__main__":
    main(sys.argv[1:])

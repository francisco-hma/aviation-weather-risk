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
RECEIPTS_CONFIG = RESULTS / "receipts_config.json"  # pins the TSA chains and the pre-registration manifest
G0_ANNEX = RESULTS / "g0/annex.json"  # {"LAT_METAR_min": int, ...}
REQUIRED_TSA = "digicert"  # freetsa rejected every request on 2026-12-07: verified if present, not required
FOG_A0_RECORD = RESULTS / "g0/fog_a0.json"


class Refused(SystemExit):
    pass


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def check_seal(protocol: Path = PROTOCOL, config: Path = RECEIPTS_CONFIG, repo: Path | None = None,
               verify: Callable | None = None) -> str:
    """The protocol SHA-256, only if the pre-registration seal of the receipts repository holds (protocol 1, 15.2).

    * ``preregistration/manifest.json`` has the SHA-256 pinned in ``receipts_config.json``;
    * the protocol on disk has the SHA-256 that manifest records for ``nowcast_protocol.md``;
    * every TSA chain file has the SHA-256 pinned in the configuration (and in the manifest);
    * the DigiCert stamp ``stamps/digicert/preregistration.tsr`` verifies over the manifest SHA-256 with its pinned
      chain; a freetsa stamp is verified the same way if present, and its absence does not block.
    """
    if verify is None:
        from awr.receipts import verify_timestamp as verify
    if not Path(config).is_file():
        raise Refused(f"no receipts configuration at {config}")
    settings = json.loads(Path(config).read_text())
    repo = Path(repo) if repo is not None else Path(settings["local_path"]).expanduser()
    manifest_path = repo / "preregistration/manifest.json"
    if not manifest_path.is_file():
        raise Refused(f"no pre-registration manifest at {manifest_path}: the protocol is not sealed")
    manifest_sha = _sha(manifest_path)
    if manifest_sha != settings.get("preregistration", {}).get("manifest_sha256"):
        raise Refused("the pre-registration manifest differs from the SHA-256 pinned in receipts_config.json")
    manifest = json.loads(manifest_path.read_text())
    digest = _sha(protocol)
    if manifest.get("files", {}).get("nowcast_protocol.md") != digest:
        raise Refused("the protocol on disk is not the sealed one")
    tsas = {tsa["name"]: tsa for tsa in settings.get("tsas", [])}
    if REQUIRED_TSA not in tsas:
        raise Refused("receipts_config.json pins no DigiCert chain")
    for name, tsa in tsas.items():
        tsr = repo / "stamps" / name / "preregistration.tsr"
        if not tsr.is_file():
            if name == REQUIRED_TSA:
                raise Refused(f"{name}: missing pre-registration stamp {tsr}")
            continue
        ca, untrusted = repo / tsa["ca_file"], repo / tsa["untrusted"]
        for path, pin in ((ca, tsa["ca_sha256"]), (untrusted, tsa["untrusted_sha256"])):
            recorded = manifest.get("tsa_certificates", {}).get(path.name)
            if not path.is_file() or _sha(path) != pin or recorded not in (None, pin):
                raise Refused(f"{name}: the chain file {path.name} differs from its pinned SHA-256")
        if not verify(tsr.read_bytes(), manifest_sha, ca, untrusted):
            raise Refused(f"{name}: the stamp does not verify over the pre-registration manifest")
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
        labels.append(refs.compact_labels(site_labels))
        cases.append(refs.compact(site_cases))
        excluded.append(site_excluded)
        del reports, site_labels, site_cases
    wind = [wind_a0(site) for site in PHASE7_AIRPORTS]  # LEMD and LEMG: the phase 1 A0 (protocol 6.2)
    daily = pd.concat([*wind, rolling_b("wind"), rolling_b("fog"), fog_a0_dev()], ignore_index=True)
    daily = daily.loc[daily["init_time"] < TEST_START]
    labels = refs.compact_labels(pd.concat(labels, ignore_index=True))
    cases = pd.concat(cases, ignore_index=True)  # same categories in every block: stays categorical
    assert isinstance(cases["icao"].dtype, pd.CategoricalDtype)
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
    parser.add_argument("--receipts-config", type=Path, default=RECEIPTS_CONFIG)
    parser.add_argument("--receipts-repo", type=Path, default=None, help="default: local_path of the configuration")
    parser.add_argument("--protocol", type=Path, default=PROTOCOL)
    parser.add_argument("--g0-annex", type=Path, default=G0_ANNEX)
    args = parser.parse_args(argv)
    if args.fit:
        digest = check_seal(args.protocol, args.receipts_config, args.receipts_repo, verify)  # before anything is read or written
        lat = lat_metar_from_annex(args.g0_annex)
        run_fit(lat, digest)
        return
    rows = input_schemas()
    print(json.dumps(rows, indent=2))
    if any(not r["exists"] or r.get("missing") or not r["pinned"] for r in rows):
        raise SystemExit("some reference input is missing, differs from its pin or lacks a column")


if __name__ == "__main__":
    main(sys.argv[1:])

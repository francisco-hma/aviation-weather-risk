#!/usr/bin/env python3
"""Protocol section 7 references (C, P, D_B, D_A0) at the cuts 2023-01-01, 2024-01-01 and 2025-01-01.

Default: ``--check-inputs`` checks the development inputs (path, schema footer, SHA-256 against its pin) without
reading any row into a table.  ``--fit`` builds and writes the tables and maps under ``results/phase8/refs/``; it
refuses to run, before reading or writing anything, unless the pre-registration and its amendment A1 each carry a
verified DigiCert stamp and the G0 annex is complete, with the latencies of A1.1 (``LAT_METAR`` 10, ``LAT_SAT`` 20)
and a ``closed_utc`` already past.  Only the protocol and the receipts configuration of the tree are accepted (the
copy of the receipts repository may be elsewhere).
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
from awr.nowcast.asof import LAT_METAR, LAT_SAT
from awr.nowcast.custody import ALLOWLIST, REPO, RESULTS, DailySources, DevelopmentMetar, daily_columns
from awr.nowcast.fog_a0 import OUTPUT as FOG_A0_OUTPUT
from awr.nowcast.sat_latency import SCAN
from awr.nowcast.tramo import TRAIN_START, utc

OUT = RESULTS / "refs"
PROTOCOL = REPO / "docs/nowcast_protocol.md"
AMENDMENT = REPO / "docs/nowcast_protocol_amendment_01.md"
RECEIPTS_CONFIG = RESULTS / "receipts_config.json"  # pins the TSA chains and both sealed manifests
G0_ANNEX = RESULTS / "g0/annex.json"  # the dated annex of G0; see lat_metar_from_annex
SATELLITE_BRANCHES = ("mac", "mixed", "kaggle", "none")  # protocol 17
REQUIRED_TSA = "digicert"  # amendment A1.2: one verified stamp suffices before G0
OPTIONAL_TSA = "sectigo"  # amendment A2: added late to the earlier seals; verified if present
FOG_A0_RECORD = RESULTS / "g0/fog_a0.json"
# The failures of the estimator that protocol 7 foresees: that mapping is absent in that cut and the fit goes on.
ESTIMATOR_FAILURES = ("the design matrix does not have full column rank", "Firth:", "Singular matrix")


class Refused(SystemExit):
    pass


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _check_stamps(repo: Path, tsas: dict, recorded_chains: dict, stem: str, digest: str, verify: Callable) -> None:
    """The DigiCert stamp ``stamps/digicert/<stem>.tsr`` and, if there, the Sectigo one, over ``digest``."""
    for name in (REQUIRED_TSA, OPTIONAL_TSA):
        tsr = repo / "stamps" / name / f"{stem}.tsr"
        if not tsr.is_file():
            if name == OPTIONAL_TSA:
                continue
            raise Refused(f"{name}: missing stamp {tsr}")
        if name not in tsas:
            raise Refused(f"receipts_config.json pins no {name} chain")
        tsa = tsas[name]
        chains = []  # every pinned version (A2.2), the one in force first
        for entry in (tsa, *tsa.get("extra_chains", ())):
            ca, untrusted = repo / entry["ca_file"], repo / entry["untrusted"]
            for path, pin in ((ca, entry["ca_sha256"]), (untrusted, entry["untrusted_sha256"])):
                recorded = recorded_chains.get(path.name)
                if not path.is_file() or _sha(path) != pin or recorded not in (None, pin):
                    raise Refused(f"{name}: the chain file {path.name} differs from its pinned SHA-256")
            chains.append((entry.get("version", entry.get("chain_version", 1)), ca, untrusted))
        response = tsr.read_bytes()
        version = next((v for v, ca, untrusted in chains if verify(response, digest, ca, untrusted)), None)
        if version is None:
            raise Refused(f"{name}: the stamp {tsr.name} does not verify over its manifest")
        print(f"{name}: {tsr.name} verifies with chain version {version}", file=sys.stderr)


def _pinned_manifest(path: Path, settings: dict, key: str) -> tuple[dict, str]:
    if not path.is_file():
        raise Refused(f"no manifest at {path}: not sealed")
    digest = _sha(path)
    if digest != settings.get(key, {}).get("manifest_sha256"):
        raise Refused(f"{path.parent.name}: the manifest differs from the SHA-256 pinned in receipts_config.json")
    return json.loads(path.read_text()), digest


def check_seal(protocol: Path = PROTOCOL, config: Path = RECEIPTS_CONFIG, repo: Path | None = None,
               verify: Callable | None = None, amendment: Path = AMENDMENT) -> str:
    """The protocol SHA-256, only if both seals of the receipts repository hold (protocol 1; amendment A1.2).

    * ``preregistration/manifest.json`` and ``amendments/A1/manifest.json`` have the SHA-256 pinned in
      ``receipts_config.json``;
    * the protocol and the amendment on disk have the SHA-256 those manifests record, and the A1 manifest names the
      SHA-256 of the pre-registration one;
    * the DigiCert stamp of each manifest verifies with its pinned chain; a missing stamp or chain refuses;
    * a Sectigo stamp is not required, but one that is there has to verify too.
    """
    if verify is None:
        # OpenSSL 3, at the signed genTime (A2.2)
        from awr.nowcast.receipts_nc import verify_at_gentime as verify
    if not Path(config).is_file():
        raise Refused(f"no receipts configuration at {config}")
    settings = json.loads(Path(config).read_text())
    repo = Path(repo) if repo is not None else Path(settings["local_path"]).expanduser()
    manifest, manifest_sha = _pinned_manifest(repo / "preregistration/manifest.json", settings, "preregistration")
    digest = _sha(protocol)
    if manifest.get("files", {}).get("nowcast_protocol.md") != digest:
        raise Refused("the protocol on disk is not the sealed one")
    a1, a1_sha = _pinned_manifest(repo / "amendments/A1/manifest.json", settings, "amendment_A1")
    if a1.get("preregistration_manifest_sha256") != manifest_sha:
        raise Refused("amendment A1 was not sealed over this pre-registration manifest")
    if a1.get("files", {}).get("nowcast_protocol_amendment_01.md") != _sha(amendment):
        raise Refused("the amendment on disk is not the sealed one")
    tsas = {tsa["name"]: tsa for tsa in settings.get("tsas", [])}
    chains = manifest.get("tsa_certificates", {})
    _check_stamps(repo, tsas, chains, "preregistration", manifest_sha, verify)
    _check_stamps(repo, tsas, chains, "amendment_A1", a1_sha, verify)
    return digest


def _need(holds: bool, what: str) -> None:
    if not holds:
        raise Refused(f"the G0 annex is not complete: {what}")


def _is_time(value) -> bool:
    try:
        return isinstance(value, str) and not pd.isna(utc(value))
    except ValueError:
        return False


def _check_counts(logs, name: str, total: str, others: tuple[str, ...] = ()) -> None:
    counts = logs.get(name) if isinstance(logs, dict) else None
    _need(isinstance(counts, dict), f"latency_logs.{name}")
    for key in ("days", total, "on_time", "late", "undetermined", *others):
        value = counts.get(key)
        _need(type(value) is int and value >= 0, f"latency_logs.{name}.{key}")
    _need(counts["on_time"] + counts["late"] + counts["undetermined"] == counts[total],
          f"latency_logs.{name}: on_time + late + undetermined is not {total}")


def lat_metar_from_annex(annex: Path = G0_ANNEX) -> pd.Timedelta:
    """``LAT_METAR``, only from a complete G0 annex.

    Required: ``closed_utc`` (the date G0 closed, not in the future); ``LAT_METAR_min`` and ``LAT_SAT_min``, exactly the values of
    amendment A1.1; ``satellite_branch`` (protocol 17); ``slot_grid`` (protocol 4.4: ``scan_end_anchor``, one scan
    end of the grid, and ``step_min``); and ``latency_logs`` with the counts of A1.1, as printed by
    ``scripts/phase8_latency_counts.py``.
    """
    if not Path(annex).is_file():
        raise Refused(f"no G0 annex at {annex}")
    stated = json.loads(Path(annex).read_text())
    _need(isinstance(stated, dict), "not a JSON object")
    _need(_is_time(stated.get("closed_utc")), "closed_utc")
    _need(utc(stated["closed_utc"]) <= pd.Timestamp.now(tz="UTC"), "closed_utc is in the future")
    for key, fixed in (("LAT_METAR_min", LAT_METAR), ("LAT_SAT_min", LAT_SAT)):
        value = stated.get(key)
        if type(value) is not int or pd.Timedelta(minutes=value) != fixed:
            raise Refused(f"{key} of the G0 annex is {value!r}; amendment A1.1 fixes {fixed.seconds // 60}")
    _need(stated.get("satellite_branch") in SATELLITE_BRANCHES, f"satellite_branch, one of {SATELLITE_BRANCHES}")
    grid = stated.get("slot_grid")
    _need(isinstance(grid, dict) and grid.get("step_min") == 30, "slot_grid.step_min, 30")
    _need(_is_time(grid.get("scan_end_anchor")), "slot_grid.scan_end_anchor")
    nominal = utc(grid["scan_end_anchor"]) - SCAN
    _need(nominal == nominal.floor("30min"), "slot_grid.scan_end_anchor is not a scan end of an HH:00 / HH:30 slot")
    logs = stated.get("latency_logs")
    _check_counts(logs, "metar", "reports", ("captures_run", "captures_scheduled"))
    _check_counts(logs, "satellite", "due")
    _need(logs["metar"]["captures_scheduled"] > 0, "latency_logs.metar.captures_scheduled")
    return LAT_METAR


def check_fit(protocol: Path, config: Path, repo: Path | None, annex: Path, verify: Callable | None = None,
              amendment: Path | None = None, canonical: tuple[Path, Path] | None = None):
    """The guard of every official fit: ``(LAT_METAR, protocol SHA-256, G0 annex)``.

    ``protocol`` and ``config`` must be the canonical ones, those of the tree: a copy with its own pins would
    vouch for itself.  ``amendment`` and ``canonical`` are for tests only; no command line reaches them.
    """
    for given, own in zip((protocol, config), canonical or (PROTOCOL, RECEIPTS_CONFIG)):
        if Path(given).resolve() != Path(own).resolve():
            raise Refused(f"an official fit takes only the canonical {Path(own).name}, not {given}")
    digest = check_seal(protocol, config, repo, verify, amendment or AMENDMENT)
    lat = lat_metar_from_annex(annex)
    return lat, digest, json.loads(Path(annex).read_text())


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


UNUSED_WIND_HOURS = (3.0, 6.0)


def wind_hours_in_use(daily: pd.DataFrame) -> pd.DataFrame:
    """Without exactly the +3 and +6 h the archive A0 also holds, which can never bracket a t_k (a run counts from
    R + 8 h, protocol 4.5, so t_k >= R + 9 h).  Anything else off the grid, a missing time included, stays and is
    rejected by ``refs``."""
    offset = (daily["valid_time"] - daily["init_time"]) / pd.Timedelta(hours=1)
    return daily.loc[~offset.isin(UNUSED_WIND_HOURS)]


def check_maps(maps: dict) -> None:
    """Every cut has its four mappings; one that is missing for anything but a failure of the estimator (no rows,
    inputs off the grid, an unexpected error) stops the fit."""
    broken = []
    for cut, entry in maps.items():
        for name in (f"D_{series}_{risk}" for series in ("B", "A0") for risk in ("wind", "fog")):
            reason = entry["failures"].get(name, "not attempted")
            if name not in entry["maps"] and not reason.startswith(ESTIMATOR_FAILURES):
                broken.append(f"{name} {cut:%Y-%m-%d}: {reason}")
    if broken:
        raise Refused("mappings that should exist failed: " + "; ".join(broken))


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
    wind = [wind_hours_in_use(wind_a0(site)) for site in PHASE7_AIRPORTS]  # LEMD, LEMG: phase 1 A0 (protocol 6.2)
    daily = pd.concat([*wind, rolling_b("wind"), rolling_b("fog"), fog_a0_dev()], ignore_index=True)
    daily = daily.loc[~(daily["init_time"] >= TEST_START)]  # a missing run time reaches the grid check of refs
    labels = refs.compact_labels(pd.concat(labels, ignore_index=True))
    cases = pd.concat(cases, ignore_index=True)  # same categories in every block: stays categorical
    assert isinstance(cases["icao"].dtype, pd.CategoricalDtype)
    daily_sha = sorted({f"{s}@{h}" for s, h in zip(daily["source"], daily["source_sha256"])})
    extra = {"protocol_sha256": protocol_sha256, "metar_sha256": metar_sha, "daily_sha256": daily_sha}
    maps = refs.fit_maps(cases, daily, refs.CUTS)  # one (risk, series) and one airport at a time
    del daily
    check_maps(maps)  # before anything is written
    out.mkdir(parents=True, exist_ok=True)
    pd.concat(excluded, ignore_index=True).to_csv(out / "excluded_keys.csv", index=False, lineterminator="\n")
    for cut in refs.CUTS:
        refs.write_refs(refs.build_refs(labels, cases, None, cut, lat_metar, maps=maps[cut], extra=extra), out)


def main(argv=None, verify: Callable | None = None, run_fit: Callable = fit, amendment: Path | None = None,
         canonical: tuple[Path, Path] | None = None) -> None:
    """``amendment`` and ``canonical`` are for tests only: from the command line those of the tree are checked."""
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
        lat, digest, _ = check_fit(args.protocol, args.receipts_config, args.receipts_repo, args.g0_annex,
                                   verify, amendment, canonical)  # before anything is read or written
        run_fit(lat, digest)
        return
    rows = input_schemas()
    print(json.dumps(rows, indent=2))
    if any(not r["exists"] or r.get("missing") or not r["pinned"] for r in rows):
        raise SystemExit("some reference input is missing, differs from its pin or lacks a column")


if __name__ == "__main__":
    main(sys.argv[1:])

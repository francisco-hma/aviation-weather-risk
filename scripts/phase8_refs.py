#!/usr/bin/env python3
"""Plan 5.1 references (C, P, D_B, D_A0) at the cuts 2023-01-01, 2024-01-01 and 2025-01-01.

Default: ``--check-inputs`` reads only the schemas of the development inputs (paths and columns), never their
rows.  ``--fit`` builds and writes the tables and maps under ``results/phase8/refs/``; it is run only once the
protocol is sealed.
"""
from __future__ import annotations

import argparse
import json

import pandas as pd
import pyarrow.parquet as pq

from awr.config import DATA_DIR
from awr.custody import PHASE7_AIRPORTS, TEST_START
from awr.nowcast import refs
from awr.nowcast.custody import ALLOWLIST, RESULTS, DailySources, DevelopmentMetar, daily_columns
from awr.nowcast.daily import fog_a0_dev, rolling_b, wind_a0
from awr.nowcast.fog_a0 import OUTPUT as FOG_A0_OUTPUT
from awr.nowcast.metar_text import from_iem
from awr.nowcast.tramo import TRAIN_START

OUT = RESULTS / "refs"


def input_schemas() -> list[dict]:
    """Every input path with the columns refs needs and whether its schema has them (footer only)."""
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
    pinned = {**allowed.get("files", {}), **allowed.get("daily", {})}
    rows = []
    for rel, columns in needed.items():
        path = sources.path(rel) if rel in daily_columns() else DATA_DIR / rel
        row = {"path": rel, "exists": path.is_file(), "pinned": rel in pinned or rel == FOG_A0_OUTPUT}
        if row["exists"]:
            schema = pq.read_schema(path)
            row["missing"] = [c for c in columns if c not in schema.names]
            row["types"] = {c: str(schema.field(c).type) for c in columns if c in schema.names}
        rows.append(row)
    return rows


def fit(lat_metar: pd.Timedelta) -> None:
    reader = DevelopmentMetar()
    labels, cases = [], []
    for site in PHASE7_AIRPORTS:
        reports = [r for r in from_iem(site, reader.metar(site, columns=["valid", "metar"])) if r.observed_at < TEST_START]
        site_labels, site_cases = refs.site_frames(site, reports, TRAIN_START, TEST_START, lat_metar)
        labels.append(site_labels)
        cases.append(site_cases)
    wind = [wind_a0(site) for site in PHASE7_AIRPORTS]  # LEMD and LEMG: the phase 1 A0 (plan 2.4)
    daily = pd.concat([*wind, rolling_b("wind"), rolling_b("fog"), fog_a0_dev()], ignore_index=True)
    daily = daily.loc[daily["init_time"] < TEST_START]
    labels, cases = pd.concat(labels, ignore_index=True), pd.concat(cases, ignore_index=True)
    for cut in refs.CUTS:
        refs.write_refs(refs.build_refs(labels, cases, daily, cut, lat_metar), OUT)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check-inputs", action="store_true", help="schemas only (default)")
    mode.add_argument("--fit", action="store_true", help="build the references (only after the seal)")
    parser.add_argument("--lat-metar-min", type=int, default=10)
    args = parser.parse_args()
    if args.lat_metar_min < 10:
        parser.error("METAR latency cannot be below 10 min")
    if args.fit:
        fit(pd.Timedelta(minutes=args.lat_metar_min))
        return
    rows = input_schemas()
    print(json.dumps(rows, indent=2))
    if any(not r["exists"] or r.get("missing") or not r["pinned"] for r in rows):
        raise SystemExit("some reference input is missing, unpinned or lacks a column")


if __name__ == "__main__":
    main()

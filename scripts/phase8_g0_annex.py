#!/usr/bin/env python3
"""The G0 annex (protocol 18), written once: ``results/phase8/g0/annex.json``.

    ~/.venvs/awr/bin/python scripts/phase8_g0_annex.py --check    # what is still missing; exit 1 if anything
    ~/.venvs/awr/bin/python scripts/phase8_g0_annex.py --write    # after the author's OK to the satellite branch

The json pins its evidence (the prose annex included) by SHA-256.  ``--write`` closes G0 at that instant: it copies the
state of the satellite latency logger and takes the counts of ``phase8_latency_counts.py`` at that cut, from that copy.
It refuses if the annex exists, the cut is in the future, any evidence is missing, incomplete or inconsistent with
itself (the satellite branch is decided again from the files it cites), or the prose still says PENDING.
Nothing of the custody is read.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import math
import os
import re
import shutil
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

import pandas as pd  # noqa: E402
import phase8_features  # noqa: E402
import phase8_latency_counts  # noqa: E402
import phase8_metar_counts as metar_counts  # noqa: E402
import phase8_refs  # noqa: E402
import phase8_sat_branch  # noqa: E402
import phase8_sat_parity  # noqa: E402
from phase8_rehearsal import SAT_ANCHOR  # noqa: E402

from awr import metar_latency as ml  # noqa: E402
from awr.config import DATA_DIR  # noqa: E402
from awr.custody import PHASE7_AIRPORTS  # noqa: E402
from awr.nowcast import opening, sat_pilot  # noqa: E402
from awr.nowcast import sat_latency as sl  # noqa: E402
from awr.nowcast.asof import LAT_METAR, LAT_SAT  # noqa: E402

PROSE = "docs/nowcast_protocol_annex_g0.md"
RESULTS = "results/phase8"
COUNTS = f"{RESULTS}/metar_dev_counts.csv"
NIGHT = f"{RESULTS}/g0/night_coverage.csv"
DAILY = f"{RESULTS}/g0/daily_series.csv"
MATRIX = f"{RESULTS}/g0/feature_matrix.csv"
PILOT = f"{RESULTS}/g0/pilot_report.json"
BRANCH = f"{RESULTS}/g0/sat_branch.json"
PARITY = f"{RESULTS}/g0/sat_parity.json"
EXPOSURE = f"{RESULTS}/exposure_register.md"
MEMORY = f"{RESULTS}/g0/memory.json"  # a figure of G0 that does not go into the annex
EVIDENCE = (PROSE, COUNTS, NIGHT, DAILY, MATRIX, PILOT, BRANCH, PARITY, EXPOSURE)
HAZARDS = ("wind", "fog")
SERIES = {"D_B": "B", "D_A0": "A0"}


class Refused(SystemExit):
    pass


class Tree(NamedTuple):
    repo: Path = REPO
    data_dir: Path = DATA_DIR

    @property
    def annex(self) -> Path:
        return self.repo / RESULTS / "g0/annex.json"

    @property
    def logger_state(self) -> Path:
        return sl.latency_root(self.data_dir) / "state.json"


def sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# --------------------------------------------------------------------------- rival and coverage
def coverage_of(daily: pd.DataFrame, series: str) -> dict:
    """Structural coverage of one series of the daily model (protocol 6.2, 13.2): presence only, from
    ``daily_series.csv``.  archive: some case in 2022-2024; test: in 2025 or 2026; window: in the live stretch."""
    out: dict = {}
    for hazard in HAZARDS:
        out[hazard] = {}
        for site in PHASE7_AIRPORTS:
            rows = daily.loc[(daily["riesgo"] == hazard) & (daily["aeropuerto"] == site) & (daily["serie"] == series)]
            period = rows["periodo"].astype(str)
            spans = {"archive": period.isin(["2022", "2023", "2024"]), "test": period.isin(["2025", "2026"]),
                     "window": period.str.startswith("vivo")}
            absent = [name for name, mask in spans.items() if not mask.any()]
            if absent:
                raise ValueError(f"daily_series.csv has no {series} {hazard} row of {site} for {absent}")
            out[hazard][site] = {name: bool((rows.loc[mask, "presentes"] > 0).any()) for name, mask in spans.items()}
    return out


def rivals(coverage: dict) -> dict:
    """D_B, unless it exists at no airport of the test (protocol 13.2)."""
    return {hazard: "D_B" if any(row["test"] for row in coverage[hazard].values()) else "D_A0" for hazard in HAZARDS}


# --------------------------------------------------------------------------- what is missing
def _json(path: Path) -> dict:
    found = json.loads(path.read_text())
    if not isinstance(found, dict) or not found:
        raise ValueError("not a filled JSON object")
    return found


def _count(value) -> bool:
    """A finite figure, not negative."""
    return isinstance(value, (int, float)) and math.isfinite(value) and value >= 0


def _check_counts(path: Path) -> None:
    """Per airport: reports with COR, SPECI and duplicates, and every (tramo, event); ``ALL``: the sums of them."""
    table = pd.read_csv(path)
    tramos = ("entrenamiento", "validacion_interna", "validacion")

    def one(airport, tramo, event):
        row = table.loc[(table["airport"] == airport) & (table["tramo"] == tramo) & (table["event"] == event)]
        if len(row) != 1:
            raise ValueError(f"no single row airport={airport} of {event} in {tramo}: regenerate")
        return row.iloc[0].to_dict()

    if not (table["lat_metar_min"] == LAT_METAR.total_seconds() / 60).all():
        raise ValueError("counted with another METAR latency")
    for site in PHASE7_AIRPORTS:
        row = one(site, "2012-2024", "reports")
        figures = [row.get(k) for k in ("reports", "cor", "duplicates")]
        figures = [float(v) if _count(float(v)) else None for v in figures]
        if None in figures or max(figures[1:]) > figures[0] or not str(row.get("speci", "nan")).replace("nan", ""):
            raise ValueError(f"{site}: reports, COR, SPECI and duplicates are not all there")
    columns = (*metar_counts.SUMMED, "blocks_7d")
    for tramo in tramos:
        for event in metar_counts.EVENTS:
            rows = {site: one(site, tramo, event) for site in (*PHASE7_AIRPORTS, "ALL")}
            for site, row in rows.items():
                if not all(_count(row[k]) for k in columns) or row["events"] > row["cases"]:
                    raise ValueError(f"{site} {event} {tramo}: a count is missing or impossible")
                if site != "ALL" and row["weeks_with"] + row["weeks_without"] != row["blocks_7d"]:
                    raise ValueError(f"{site} {event} {tramo}: weeks do not add up to the blocks")
            pooled = [rows[site] for site in PHASE7_AIRPORTS if metar_counts.in_aggregate(site, event)]
            if any(rows["ALL"][k] != sum(r[k] for r in pooled) for k in metar_counts.SUMMED):
                raise ValueError(f"ALL {event} {tramo}: not the sum of its airports")
            blocks = [r["blocks_7d"] for r in pooled]
            if not max(blocks) <= rows["ALL"]["blocks_7d"] <= sum(blocks):
                raise ValueError(f"ALL {event} {tramo}: impossible number of common blocks")


def _check_night(path: Path) -> None:
    table = pd.read_csv(path, dtype={"scenario": str})
    keys = ["airport", "population", "scenario"]
    table = table.set_index(keys).sort_index()
    wanted = {(a, p, s) for a in (*PHASE7_AIRPORTS, "ALL") for p in ("H2", "H4") for s in ("100", "50", "day")}
    if set(table.index) != wanted or len(table) != len(wanted):
        raise ValueError(f"{len(wanted - set(table.index))} rows missing or repeated")
    for airport in (*PHASE7_AIRPORTS, "ALL"):
        for population in ("H2", "H4"):
            rows = {s: table.loc[(airport, population, s)] for s in ("100", "50", "day")}
            full, share = rows["100"]["events"], rows["100"]["night_fraction"]
            for scenario, row in rows.items():
                what = f"{airport} {population} {scenario}"
                if not (_count(row["cases"]) and _count(row["events"]) and row["events"] <= row["cases"]):
                    raise ValueError(f"{what}: cases or events missing")
                if full == 0:
                    if not (math.isnan(row["factor"]) and math.isnan(row["night_fraction"])):
                        raise ValueError(f"{what}: a factor without events")
                    continue
                expected = math.sqrt(full / row["events"]) if row["events"] else math.inf
                if not math.isclose(row["factor"], expected, rel_tol=1e-9):
                    raise ValueError(f"{what}: the factor does not follow from the events")
                if not (0 <= row["night_fraction"] <= 1 and math.isclose(row["night_fraction"], share)):
                    raise ValueError(f"{what}: no night fraction")
            for column in ("cases", "events"):
                if (rows["day"][column] > rows["100"][column]
                        or rows["50"][column] != (rows["100"][column] + rows["day"][column]) / 2):
                    raise ValueError(f"{airport} {population}: the 50 % scenario does not halve the nights only")
    pooled = [a for a in PHASE7_AIRPORTS if a != metar_counts.FOG_EXCLUDED]
    for population in ("H2", "H4"):
        for scenario in ("100", "day"):
            for column in ("cases", "events"):
                if table.loc[("ALL", population, scenario), column] != sum(
                        table.loc[(a, population, scenario), column] for a in pooled):
                    raise ValueError(f"ALL {population} {scenario}: not the sum of the 11 airports")


def _check_daily(path: Path) -> None:
    table = pd.read_csv(path)
    if not (table["presentes"].between(0, table["casos"])).all():
        raise ValueError("more cases present than cases")
    periods = {str(year) for year in range(2020, 2027)}
    for site in PHASE7_AIRPORTS:
        for hazard in HAZARDS:
            for series in SERIES.values():
                found = set(table.loc[(table["aeropuerto"] == site) & (table["riesgo"] == hazard)
                                      & (table["serie"] == series), "periodo"].astype(str))
                if periods - found or not any(p.startswith("vivo") for p in found):
                    raise ValueError(f"{series} {hazard} of {site}: periods missing")


def _check_matrix(path: Path) -> None:
    if path.read_text() != phase8_features.feature_matrix().to_csv(index=False, lineterminator="\n"):
        raise ValueError("not the matrix of the code: phase8_features.py --write-matrix")


def _check_pilot(path: Path) -> None:
    """The whole pilot of section 17: 24 fixed slots, the week batch, its projection, geolocation and grids."""
    report = _json(path)
    if report.get("lat_sat_min") != LAT_SAT.total_seconds() / 60:
        raise ValueError("written before amendment A1: regenerate with phase8_sat_pilot.py --report")
    slots, projection = report["batch"]["slots"], report["projection"]
    if slots["fixed"]["ok"] != len(sat_pilot.fixed_slots()):
        raise ValueError("the 24 fixed slots are not all there")
    week = slots["week"]
    if week["ok"] <= 0 or week["ok"] + week["missing"] + week["failed"] != len(sat_pilot.week_slots()):
        raise ValueError("the week batch is not complete")
    if not all(_count(projection[k]) and projection[k] > 0 for k in ("slots", "hours_worst", "hours_mean")):
        raise ValueError("no projection")
    if projection["limit_h"] != sat_pilot.MAC_LIMIT_H:
        raise ValueError("projected against another limit")
    geo = report["geolocation"]["batch"]
    seen = geo["airports"]
    if set(seen) != set(PHASE7_AIRPORTS) or geo["pass"] is not True or geo["failed"]:
        raise ValueError("geolocation: not passed at the 12 airports")
    for site, found in seen.items():
        if (not found["clear_land"] or found["water_centre"] or (site in sat_pilot.COASTAL and not found["max_water"])
                or (site in sat_pilot.INLAND and found["max_water"])):
            raise ValueError(f"geolocation: the figures of {site} do not pass")
    if report["products_check"]["grid_shapes"] != {"CLM": [[3712, 3712]], "CTH": [[1237, 1237]]}:
        raise ValueError("products: unexpected grids")
    if type(report["archive_vs_live"]["pairs_compared"]) is not int:
        raise ValueError("no comparison of archive and live")


def _check_parity(path: Path) -> None:
    phase8_sat_parity.check_result(_json(path))


def _check_branch(tree: Tree) -> None:
    found = _json(tree.repo / BRANCH)
    if found.get("branch") not in phase8_refs.SATELLITE_BRANCHES:
        raise ValueError(f"branch, one of {phase8_refs.SATELLITE_BRANCHES}")
    phase8_sat_branch.verify_record(found, (tree.repo / BRANCH).parent, tree.data_dir)


def _check_prose(path: Path) -> None:
    pending = path.read_text().count("PENDING")
    if pending:
        raise ValueError(f"{pending} figures still PENDING")


def _check_exposure(path: Path) -> None:
    text = path.read_text()
    absent = [n for n in range(1, 12) if not re.search(rf"^{n}\. ", text, re.MULTILINE)]
    if absent:
        raise ValueError(f"items {absent} missing")


def _check_memory(path: Path) -> None:
    def figures(value):
        if isinstance(value, dict):
            return any(figures(v) for v in value.values())
        if isinstance(value, list):
            return any(figures(v) for v in value)
        return type(value) in (int, float) and value > 0

    if not figures(_json(path)):
        raise ValueError("no measured figure")


def problems(tree: Tree) -> list[str]:
    """Every reason why the annex cannot be written now.  Reads published results and, for the satellite branch, the
    index of the development extraction (states of slots); never a value of any period."""
    checks = (
        ("anexo en prosa", PROSE, _check_prose),
        ("recuentos METAR", COUNTS, _check_counts),
        ("cobertura nocturna", NIGHT, _check_night),
        ("series diarias", DAILY, _check_daily),
        ("matriz de rasgos", MATRIX, _check_matrix),
        ("piloto de satélite", PILOT, _check_pilot),
        ("rama de satélite", BRANCH, lambda p: _check_branch(tree)),
        ("paridad Kaggle-Mac", PARITY, _check_parity),
        ("registro de exposición", EXPOSURE, _check_exposure),
        ("memoria a escala", MEMORY, _check_memory),
    )
    found = []
    if tree.annex.exists():
        found.append(f"el anexo ya existe ({tree.annex}): se escribe una sola vez")
    for label, name, check in checks:
        path = tree.repo / name
        if not path.is_file():
            found.append(f"{label}: falta {name}")
            continue
        try:
            check(path)
        except (ValueError, KeyError, TypeError, AttributeError, OSError) as error:
            found.append(f"{label}: {name}: {error}")
    if not tree.logger_state.is_file():
        found.append(f"registrador de satélite: falta {tree.logger_state}")
    return found


# --------------------------------------------------------------------------- write
def latency_logs(data_dir: Path, cut: str, state: bytes) -> dict:
    """The literal output of ``phase8_latency_counts.py --cut``, over a snapshot of both loggers whose satellite state
    is ``state``, the copy the annex pins."""
    with tempfile.TemporaryDirectory() as snapshot:
        for root, patterns in ((ml.latency_root, ("*.jsonl",)), (sl.latency_root, ("*.jsonl", "slots/*.jsonl"))):
            source, target = root(data_dir), root(Path(snapshot))
            target.mkdir(parents=True, exist_ok=True)
            for path in (p for pattern in patterns for p in source.glob(pattern)):
                (target / path.relative_to(source)).parent.mkdir(exist_ok=True)
                shutil.copyfile(path, target / path.relative_to(source))
        (sl.latency_root(Path(snapshot)) / "state.json").write_bytes(state)
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            phase8_latency_counts.main(["--data-dir", snapshot, "--cut", cut])
    return json.loads(printed.getvalue())["latency_logs"]


def validate(path: Path) -> None:
    """The checks the fit and the opening will make on this file."""
    try:
        phase8_refs.lat_metar_from_annex(path)
        annex = json.loads(path.read_text())
        frozen = {"rival": annex["rival"], "satellite": {"branch": annex["satellite_branch"],
                                                         "slot_anchor": annex["slot_grid"]["scan_end_anchor"]}}
        bad = opening._check_annex(SimpleNamespace(file=lambda key: path), frozen)
    except (phase8_refs.Refused, opening.OpeningRefused) as error:
        raise Refused(str(error)) from None
    except (KeyError, TypeError) as error:
        raise Refused(f"the annex is not complete: {error!r}") from None
    if bad:
        raise Refused(f"the annex would not pass the opening: {bad}")


def build(tree: Tree, cut: str, state_copy: str) -> dict:
    daily = pd.read_csv(tree.repo / DAILY)
    coverage = {name: coverage_of(daily, series) for name, series in SERIES.items()}
    branch = json.loads((tree.repo / BRANCH).read_text())
    return {
        "closed_utc": cut,
        "LAT_METAR_min": int(LAT_METAR.total_seconds() // 60),
        "LAT_SAT_min": int(LAT_SAT.total_seconds() // 60),
        "satellite_branch": branch["branch"],
        "slot_grid": {"scan_end_anchor": SAT_ANCHOR, "step_min": 30},
        "latency_logs": latency_logs(tree.data_dir, cut, (tree.repo / state_copy).read_bytes()),
        "rival": rivals(coverage["D_B"]),
        "rival_coverage": coverage["D_B"],
        "d_coverage": coverage,
        "branch_evidence": branch,
        # amendment A3: its UTC times and event, and the code commit of every Kaggle session
        **({"amendment_A3": branch["a3"], "kaggle_sessions": branch["sessions"]} if "a3" in branch else {}),
        "evidence": {name: sha(tree.repo / name) for name in (*EVIDENCE, state_copy)},
    }


def write(tree: Tree, cut: datetime | None = None) -> dict:
    now = datetime.now(UTC).replace(microsecond=0)
    cut = cut or now
    if cut > now:
        raise Refused(f"closed_utc {sl.iso(cut)} is in the future")
    found = problems(tree)
    if found:
        raise Refused("G0 cannot close:\n- " + "\n- ".join(found))
    stamp = sl.iso(cut)
    state_copy = f"{RESULTS}/g0/sat_latency_state_{stamp.replace('-', '').replace(':', '')}.json"
    state = tree.logger_state.read_bytes()
    json.loads(state)  # a torn state is not evidence
    copied = tree.repo / state_copy
    try:
        handle = open(copied, "xb")  # noqa: SIM115 - exclusive: another closing at this second owns it
    except FileExistsError:
        raise Refused(f"{state_copy} already exists") from None
    written = False  # from here on the copy is of this attempt, and only this attempt removes it
    try:
        with handle:
            handle.write(state)
        annex = build(tree, stamp, state_copy)
        with tempfile.TemporaryDirectory(dir=tree.annex.parent) as tmp:
            staged = Path(tmp) / "annex.json"
            staged.write_text(json.dumps(annex, indent=1) + "\n")
            validate(staged)
            try:
                os.link(staged, tree.annex)  # unlike a rename, never overwrites
            except FileExistsError:
                raise Refused(f"{tree.annex} already exists") from None
        written = True
    finally:
        if not written:
            copied.unlink(missing_ok=True)
    return annex


def main(argv: list[str] | None = None, tree: Tree | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--write", action="store_true")
    args = p.parse_args(argv)
    tree = tree or Tree()
    if args.check:
        found = problems(tree)
        print("falta para cerrar G0:\n- " + "\n- ".join(found) if found else "G0 listo para --write")
        return 1 if found else 0
    annex = write(tree)
    print(f"{tree.annex}\nclosed_utc {annex['closed_utc']}  rama {annex['satellite_branch']}  sha256 {sha(tree.annex)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

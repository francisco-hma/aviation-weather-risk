#!/usr/bin/env python3
"""The G0 annex (protocol 18), written once: ``results/phase8/g0/annex.json``.

    ~/.venvs/awr/bin/python scripts/phase8_g0_annex.py --check    # what is still missing; exit 1 if anything
    ~/.venvs/awr/bin/python scripts/phase8_g0_annex.py --write    # after the author's OK to the satellite branch

The json pins its evidence (the prose annex included) by SHA-256.  ``--write`` closes G0 at that instant: it copies the
state of the satellite latency logger and takes the counts of ``phase8_latency_counts.py`` at that cut.  It refuses if
the annex exists, the cut is in the future, any evidence is missing or incomplete, or the prose still says PENDING.
Nothing of the custody is read.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import os
import re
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
import phase8_latency_counts  # noqa: E402
import phase8_refs  # noqa: E402
from phase8_rehearsal import SAT_ANCHOR  # noqa: E402

from awr.config import DATA_DIR  # noqa: E402
from awr.custody import PHASE7_AIRPORTS  # noqa: E402
from awr.nowcast import opening  # noqa: E402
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


def _check_counts(path: Path) -> None:
    table = pd.read_csv(path)
    for tramo in ("entrenamiento", "validacion_interna", "validacion"):
        for event in ("wind", "v800", "v1500"):
            row = table.loc[(table["airport"] == "ALL") & (table["tramo"] == tramo) & (table["event"] == event)]
            if len(row) != 1 or row[["cases", "events", "days_with", "blocks_7d"]].isna().any(axis=None):
                raise ValueError(f"no airport=ALL row of {event} in {tramo}: regenerate")


def _check_night(path: Path) -> None:
    table = pd.read_csv(path, dtype={"scenario": str})
    found = set(zip(table["airport"], table["population"], table["scenario"], strict=True))
    wanted = {(a, p, s) for a in (*PHASE7_AIRPORTS, "ALL") for p in ("H2", "H4") for s in ("100", "50", "day")}
    if wanted - found or table[["cases", "events"]].isna().any(axis=None):
        raise ValueError(f"{len(wanted - found)} rows missing")


def _check_pilot(path: Path) -> None:
    if "lat_sat_min" not in _json(path):
        raise ValueError("written before amendment A1: regenerate with phase8_sat_pilot.py --report")


def _check_branch(tree: Tree) -> None:
    found = _json(tree.repo / BRANCH)
    if found.get("branch") not in phase8_refs.SATELLITE_BRANCHES:
        raise ValueError(f"branch, one of {phase8_refs.SATELLITE_BRANCHES}")
    parity = tree.repo / PARITY
    used = found.get("inputs_sha256", {}).get("sat_parity")
    if used is not None and (not parity.is_file() or sha(parity) != used):
        raise ValueError("decided with another sat_parity.json: run phase8_sat_branch.py again")
    if found["branch"] in ("mixed", "kaggle") and (used is None or _json(parity).get("pass") is not True):
        raise ValueError(f"branch {found['branch']} needs a parity that passes")


def _check_prose(path: Path) -> None:
    pending = path.read_text().count("PENDING")
    if pending:
        raise ValueError(f"{pending} figures still PENDING")


def _check_exposure(path: Path) -> None:
    text = path.read_text()
    absent = [n for n in (9, 10, 11) if not re.search(rf"^{n}\. ", text, re.MULTILINE)]
    if absent:
        raise ValueError(f"items {absent} missing")


def problems(tree: Tree) -> list[str]:
    """Every reason why the annex cannot be written now.  Reads published results, never data of any period."""
    checks = (
        ("anexo en prosa", PROSE, _check_prose),
        ("recuentos METAR", COUNTS, _check_counts),
        ("cobertura nocturna", NIGHT, _check_night),
        ("series diarias", DAILY, lambda p: coverage_of(pd.read_csv(p), "B")),
        ("matriz de rasgos", MATRIX, lambda p: pd.read_csv(p)),
        ("piloto de satélite", PILOT, _check_pilot),
        ("rama de satélite", BRANCH, lambda p: _check_branch(tree)),
        ("paridad Kaggle-Mac", PARITY, _json),
        ("registro de exposición", EXPOSURE, _check_exposure),
        ("memoria a escala", MEMORY, _json),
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
def latency_logs(data_dir: Path, cut: str) -> dict:
    """The literal output of ``phase8_latency_counts.py --cut``."""
    printed = io.StringIO()
    with contextlib.redirect_stdout(printed):
        phase8_latency_counts.main(["--data-dir", str(data_dir), "--cut", cut])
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
        "latency_logs": latency_logs(tree.data_dir, cut),
        "rival": rivals(coverage["D_B"]),
        "rival_coverage": coverage["D_B"],
        "d_coverage": coverage,
        "branch_evidence": branch,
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
    if copied.exists():
        raise Refused(f"{state_copy} already exists")
    copied.write_bytes(state)
    written = False
    try:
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

"""Rung (e), the unweighted mean of (b), (c) and (d) (protocol 8.1), and the Mac <-> Kaggle parity of (d) (11).

(e) averages probabilities case by case and fits nothing, so it has no line in the fit inventory.
"""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

import numpy as np
import pandas as pd

from awr.custody import sha256_file
from awr.nowcast import ladder

COMPONENTS = ("b", "c", "d")
PARITY_TOL = 1e-6
CASE = ["icao", "t0", "lead"]
SAME = ["hazard", "variant", "event", "label", "daily_present"]  # what the components must agree on per case
INPUTS = ("protocol_sha256", "lat_metar_min", "satellite_branch", "base_table_sha256")  # and per fit


def _by_case(frame: pd.DataFrame, name: str) -> pd.DataFrame:
    out = frame.set_index(CASE).sort_index()
    if not out.index.is_unique or not len(out):
        raise ValueError(f"{name}: empty, or a case twice")
    if not (np.isfinite(out["p"]) & (out["p"] >= 0) & (out["p"] <= 1)).all():
        raise ValueError(f"{name}: a case without a probability")
    return out


def publish_e(units: Mapping[str, Path], out: Path) -> None:
    """The unit of (e) from the published units of its three components, which must hold the same cases."""
    if set(units) != set(COMPONENTS):
        raise ValueError("(e) is the mean of (b), (c) and (d)")
    records = {rung: ladder.read_unit(units[rung]) for rung in COMPONENTS}
    frames = {rung: _by_case(pd.read_parquet(Path(units[rung]) / "predictions.parquet"), rung)
              for rung in COMPONENTS}
    first = frames["b"]
    for rung in COMPONENTS:
        for key in INPUTS:
            if records[rung][key] != records["b"][key]:
                raise ValueError(f"({rung}) was fitted with another {key} than (b)")
        frame = frames[rung]
        if not frame["rung"].eq(rung).all():
            raise ValueError(f"the unit of ({rung}) holds the predictions of another rung")
        if not frame.index.equals(first.index) or not frame[SAME].equals(first[SAME]):
            raise ValueError(f"({rung}) does not hold the cases of (b)")
    mean = sum(frames[rung]["p"].to_numpy(float) for rung in COMPONENTS) / len(COMPONENTS)
    predictions = first.assign(p=mean, rung="e").reset_index()[list(
        pd.read_parquet(Path(units["b"]) / "predictions.parquet").columns)]
    ladder.publish(out, {key: records["b"][key] for key in INPUTS} | {
        "component_manifest_sha256": {r: sha256_file(Path(units[r]) / ladder.MANIFEST) for r in COMPONENTS},
    }, predictions=predictions)


def check_parity(mac: pd.DataFrame, kaggle: pd.DataFrame, tol: float = PARITY_TOL) -> float:
    """Largest absolute difference of probability over the same validation cases (same label, event and daily
    input); raises above ``tol``."""
    mac, kaggle = _by_case(mac, "Mac"), _by_case(kaggle, "Kaggle")
    if not mac.index.equals(kaggle.index):
        raise ValueError("the Mac and Kaggle do not predict the same cases")
    if not mac[SAME].equals(kaggle[SAME]):
        raise ValueError("the Mac and Kaggle disagree on the label, event or daily input of a case")
    worst = float(np.max(np.abs(mac["p"].to_numpy(float) - kaggle["p"].to_numpy(float))))
    if worst > tol:
        raise ValueError(f"Mac and Kaggle differ by {worst:.3g}, above {tol:g}")
    return worst

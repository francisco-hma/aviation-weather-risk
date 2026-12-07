"""The provisional artefact of the rehearsal (protocol 15.3): constants, and the daily probabilities where there are
any.  It is not a model and its numbers count for nothing; it only exercises the pipeline with a full-size output.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
import pandas as pd

from awr.nowcast import live

CONSTANT = 0.05


class Provisional:
    sha256 = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()

    def predict(self, batch: live.Batch) -> pd.DataFrame:
        logits = {(r.icao, r.risk, r.lead, r.series): r.logit for r in batch.daily.itertuples()}
        rows = []
        for icao in batch.features.index:
            for risk, headline in live.HEADLINE.items():
                for event in (headline, *live.SECONDARY[risk]):
                    for lead in range(1, 7):
                        rows += [(icao, lead, risk, event, s, CONSTANT) for s in live.REQUIRED_SERIES]
                        if event != headline:
                            continue
                        for series in ("A0", "B"):
                            logit = logits.get((icao, risk, lead, series), np.nan)
                            if np.isfinite(logit):
                                rows.append((icao, lead, risk, event, f"D_{series}", 1 / (1 + np.exp(-logit))))
        return pd.DataFrame(rows, columns=["icao", "lead", "risk", "event", "series", "p"])


def factory() -> Provisional:
    """``phase8_emit.py --artifact awr.nowcast.provisional:factory``."""
    return Provisional()

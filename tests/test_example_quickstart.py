"""The quickstart example runs offline on its committed sample and writes its figure."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load():
    spec = importlib.util.spec_from_file_location("quickstart", ROOT / "examples" / "quickstart.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_quickstart_runs_and_writes_the_figure(tmp_path):
    scores = _load().main(out_png=tmp_path / "q.png")
    assert (tmp_path / "q.png").stat().st_size > 10_000
    assert list(scores) == ["usual frequency", "raw forecast", "corrected forecast"]
    assert all(0 < v < 0.25 for v in scores.values())
    assert scores["raw forecast"] < scores["usual frequency"]  # the ensemble carries information beyond the usual frequency


def test_sample_stays_small_and_has_no_raw_metar_text():
    data = ROOT / "examples" / "data"
    assert sum(f.stat().st_size for f in data.iterdir()) < 1_000_000
    import pandas as pd

    metar = pd.read_csv(data / "lemd_metar_wind.csv.gz")
    assert list(metar.columns) == ["valid", "drct", "sknt", "gust", "is_vrb"]
    assert metar["valid"].min() >= "2023-10-01" and metar["valid"].max() < "2025-01-01"

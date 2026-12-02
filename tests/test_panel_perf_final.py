"""The «Model performance» file of the panel (``awr.panel.perf_final``): descriptive reliability and skill by lead window of the model shown."""
import json
import shutil
import subprocess
import sys

import pandas as pd
import pytest

from awr.panel import perf_final
from awr.prospective_common import REPO, RESULTS

PANEL = RESULTS / "panel"
needs_results = pytest.mark.skipif(not (PANEL / "served.json").is_file(), reason="results/phase7/panel is not there")


def _repo(tmp_path, with_desc: bool, with_e6: bool = False):
    for ph, f in ((4, "reliability_in_sample.csv"), (5, "reliability_in_sample.csv"), (6, "reliability.csv")):
        (tmp_path / f"results/phase{ph}").mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / f"results/phase{ph}/{f}", tmp_path / f"results/phase{ph}/{f}")
    if with_desc:
        d = tmp_path / perf_final.DESC_DIR
        d.mkdir(parents=True)
        bins = [{"bin_lo": round(0.1 * i, 1), "bin_hi": round(0.1 * i + 0.1, 1), "n": 10, "mean_p": 0.1 * i + 0.05, "obs_freq": 0.1 * i, "ci_lo": 0.0, "ci_hi": 0.5}
                for i in range(10)]
        pd.DataFrame([{"risk": "wind", "icao": "LEBL", "arm": "B", "source": "descriptive_post_test", **b} for b in bins]).to_csv(d / "reliability.csv", index=False)
        pd.DataFrame([{"risk": "wind", "arm": "shown", "cells": 1, **b} for b in bins]).to_csv(d / "reliability_by_risk.csv", index=False)
        rows = [{"risk": "wind", "icao": "LEBL", "arm": "B", "window": w, "source": "descriptive_post_test", "n_cases": 100, "n_events": 30, "n_blocks": 20,
                 "low_events": False, "bss_vs_c": 0.2, "bss_vs_c_lo": 0.1, "bss_vs_c_hi": 0.3, "bss_vs_raw": 0.4, "bss_vs_raw_lo": 0.3, "bss_vs_raw_hi": 0.5}
                for w in ("9-24", "27-48", "51-72", "all")]
        pd.DataFrame(rows).to_csv(d / "skill_by_window.csv", index=False)
    if with_e6:  # LEMD and LEMG have their own files (no custody)
        d = tmp_path / perf_final.DESC_DIR
        d.mkdir(parents=True, exist_ok=True)
        bins = [{"bin_lo": round(0.1 * i, 1), "bin_hi": round(0.1 * i + 0.1, 1), "n": 5, "mean_p": 0.1 * i + 0.05, "obs_freq": 0.2, "ci_lo": 0.0, "ci_hi": 0.6}
                for i in range(10)]
        pd.DataFrame([{"risk": "fog", "icao": "LEMD", "arm": "B", "source": "descriptive_post_test_e6", **b} for b in bins]).to_csv(
            d / "reliability_lemd_lemg.csv", index=False)
        pd.DataFrame([{"risk": "fog", "icao": "LEMD", "arm": "B", "window": "all", "source": "descriptive_post_test_e6", "n_cases": 699, "n_events": 10,
                       "n_blocks": 101, "low_events": True, "bss_vs_c": 0.08, "bss_vs_c_lo": -0.14, "bss_vs_c_hi": 0.26, "bss_vs_raw": None,
                       "bss_vs_raw_lo": None, "bss_vs_raw_hi": None}]).to_csv(d / "skill_by_window_lemd_lemg.csv", index=False)
    return tmp_path


def _served():
    return {"cells": [{"zone": "LEBL", "risk": "wind"}, {"zone": "LEMD", "risk": "fog"}, {"zone": "LEMD", "risk": "wind"}]}


def test_without_the_descriptive_files_the_cells_are_pending_and_the_altitude_tables_are_collected(tmp_path):
    o = perf_final.build(_repo(tmp_path, False), _served())
    assert o["descriptive_file"] is None and o["by_risk"] == {}
    assert all(o["cells"][c]["status"] == "pending" and not o["cells"][c]["available"] for c in ("LEBL|wind", "LEMD|fog", "LEMD|wind"))
    for zone in ("canarias", "iberia_baleares"):
        for risk in ("icing", "turbulence", "contrails"):
            a = o["cells"][f"{zone}|{risk}"]
            assert a["available"] and a["source"].startswith("phase_") and len(a["reliability"]) == 10 and a["skill_by_window"] == []
    assert o["cells"]["canarias|contrails"]["reliability_raw"]["system"] == "E0"
    assert (o["cells"]["canarias|icing"]["system"], o["cells"]["canarias|turbulence"]["system"]) == ("L2", "L1")


def test_the_descriptive_files_fill_the_cells_and_the_missing_ones_say_why(tmp_path):
    o = perf_final.build(_repo(tmp_path, True), _served())
    c = o["cells"]["LEBL|wind"]
    assert c["available"] and c["shown_arm"] == "B" and c["source"] == "descriptive_post_test" and len(c["reliability"]) == 10
    assert [s["window"] for s in c["skill_by_window"]] == ["9-24", "27-48", "51-72", "all"]
    assert c["skill_by_window"][0]["bss_vs_c"] == {"est": 0.2, "ci": [0.1, 0.3]} and c["skill_by_window"][0]["bss_vs_raw"]["est"] == 0.4
    assert o["cells"]["LEMD|fog"]["status"] == "pending" and o["cells"]["LEMD|wind"]["status"] == "pending"  # their own run (--lemd-lemg) is not there
    assert o["by_risk"]["wind"]["cells"] == 1


@needs_results
def test_the_generated_file_equals_what_build_writes():
    r = subprocess.run([sys.executable, str(REPO / "scripts" / "phase7_panel_perf_final.py"), "check"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    json.loads((PANEL / "perf_final.json").read_text())


def test_lemd_fog_is_filled_from_its_own_files_and_labelled_out_of_sample_not_blind(tmp_path):
    o = perf_final.build(_repo(tmp_path, False, with_e6=True), _served())
    c = o["cells"]["LEMD|fog"]
    assert c["available"] and c["shown_arm"] == "B" and c["source"] == "descriptive_post_test_e6" and c["skill_by_window"][0]["window"] == "all"
    assert c["skill_by_window"][0]["low_events"] is True and c["skill_by_window"][0]["bss_vs_raw"] is None
    assert c["label"]["es"].startswith("descriptivo, fuera de muestra, no ciego") and c["label"]["en"].startswith("descriptive, out of sample, not blind")
    assert o["descriptive_file"] is None and o["descriptive_file_lemd_lemg"].endswith("skill_by_window_lemd_lemg.csv")
    assert o["cells"]["LEBL|wind"]["status"] == "pending"  # the closed-test cells still wait for the labels

"""The third column of the panel: the model shown against the raw ECMWF/NOAA ensemble (``awr.panel.vs_raw``)."""
import json
import subprocess
import sys

import pandas as pd
import pytest

from awr.panel import vs_raw
from awr.prospective_common import REPO, RESULTS

PANEL = RESULTS / "panel"
needs_results = pytest.mark.skipif(not (PANEL / "served.json").is_file(), reason="results/phase7/panel is not there")


@pytest.fixture(scope="module")
def built():
    served, evidence = (json.loads((PANEL / f"{n}.json").read_text()) for n in ("served", "evidence"))
    return vs_raw.build(REPO, served, evidence), served


@needs_results
def test_every_cell_has_an_entry_and_the_unavailable_ones_say_why(built):
    obj, served = built
    want = {f"{c['zone']}|{c['risk']}" for c in served["cells"]} | {f"{z}|{r}" for z in ("iberia_baleares", "canarias") for r in ("icing", "turbulence", "contrails")}
    assert set(obj["cells"]) == want
    for k, c in obj["cells"].items():
        assert c["available"] == (c["vs_raw"] is not None) and c["status"] in ("ok", "pending", "not_comparable")
        if not c["available"]:
            assert c["reason"]["en"] and c["reason"]["es"], k
        else:
            assert {"pct_less_error", "ci", "source", "period", "n_events"} <= set(c["vs_raw"]), k
    assert all(c["status"] == "not_comparable" for k, c in obj["cells"].items() if k.endswith("|fog"))  # fog: no raw visibility probability
    assert all(c["status"] == "not_comparable" and c["auc"]["raw"] < c["auc"]["shown"] for k, c in obj["cells"].items() if k.endswith(("|icing", "|turbulence")))


@needs_results
def test_figures_come_from_the_result_files(built):
    obj, _ = built
    lemd = obj["cells"]["LEMD|wind"]["vs_raw"]
    assert lemd["source"] == "phase_2" and lemd["period"] == "2022-2026" and lemd["pct_less_error"] == pytest.approx(29.961)  # docs/phase2_results.md: 0.300
    assert lemd["ci"][0] < lemd["pct_less_error"] < lemd["ci"][1]
    c = obj["cells"]["canarias|contrails"]["vs_raw"]
    m = pd.read_csv(RESULTS.parent / "phase6" / "metrics.csv")
    m = m[(m["event"] == "ISSR") & (m["subset"] == "all")].set_index("system")
    assert c["pct_less_error"] == pytest.approx(100 * (1 - m.loc["L1", "brier"] / m.loc["E0", "brier"]))
    assert 40 < c["pct_less_error"] < 41 and c["ci"][0] < c["pct_less_error"] < c["ci"][1] and c["source"] == "phase_6"
    assert obj["cells"]["iberia_baleares|contrails"]["also"][0]["ci"] is None  # IAGOS: no interval was published


def test_wind_of_a_new_airport_is_pending_without_the_descriptive_file_and_reads_it_when_it_is_there():
    assert vs_raw.wind_new("LEBL", "B", None, REPO)["status"] == "pending"
    desc = pd.DataFrame([{"icao": "LEBL", "arm": a, "pct_less_error": p, "ci_lo": p - 5, "ci_hi": p + 5, "brier_arm": 0.1, "brier_raw": 0.2,
                          "n_cases": 100, "n_events": 30, "n_blocks": 10, "low_events": False} for a, p in (("A0", 10.0), ("B", 40.0), ("C", -50.0))])
    e = vs_raw.wind_new("LEBL", "B", desc, REPO)
    assert e["available"] and e["vs_raw"]["pct_less_error"] == 40.0 and e["vs_raw"]["source"] == "descriptive_post_test"
    assert e["vs_raw"]["ci"] == [35.0, 45.0] and set(e["by_arm"]) == {"A0", "B", "C"} and e["by_arm"]["C"]["pct_less_error"] == -50.0
    assert e["shown_arm"] == "B" and e["label"]["en"].startswith("descriptive")


@needs_results
def test_the_generated_file_equals_what_build_writes():
    r = subprocess.run([sys.executable, str(REPO / "scripts" / "phase7_panel_vs_raw.py"), "check"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr

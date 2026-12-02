"""Tests of the panel cells (plan v4, section 10): generated from the served hash, two fields, evidence key."""
import json
import shutil
from pathlib import Path

import pytest

from awr import panel_cells as pcell
from awr import prospective_common as pc

REPO = Path(pc.REPO)
WIND = "results/phase7/a0/wind_A0.json"
FOG = "results/phase7/a0/fog_L1_S2024.json"
RAW = "results/phase7/a0/wind_A0_nocorr.json"
HW = json.loads((REPO / WIND).read_text())["inference_sha256"]
HR = json.loads((REPO / RAW).read_text())["inference_sha256"]
HF = json.loads((REPO / FOG).read_text())["inference_sha256"]
V1 = {"ifs": "49r1", "gefs": "v12"}
V2 = {"ifs": "50r1", "gefs": "v12"}


def ev(h=HW, kind="closed_test", verdict="demostrada", contrast="A0-C", version=V1, event="E4", scope="LEMD", sealed=True, **kw):
    return {"inference_sha256": h, "provider_version": version, "event": event, "scope": scope, "kind": kind, "sealed": sealed,
            "contrast": contrast, "verdict": verdict, "opened": kw.pop("opened", "2026-12-14"), "n_cases": 1000, "n_events": 120,
            "link": "docs/crosswind.md#6", **kw}


def spec(**kw):
    s = {"zone": "LEMD", "risk": "wind", "scope": "LEMD", "event": "E4", "provider_version": V1,
         "served": {"arm": "A0", "artifact": WIND}, "candidate": None,
         "measured": {"truth_place": "METAR, LEMD", "event": "viento cruzado y de cola del AIP", "range": "07-23 h local"}}
    s.update(kw)
    return s


def cell(evidence, **kw):
    return pcell.build_cell(spec(**kw), evidence, REPO)


# --------------------------------------------------------------------------- field 1
def test_field1_confirmada_needs_closed_and_prospective_with_the_same_four_fields():
    c = cell([ev(), ev(kind="prospective", opened="2027-11-08")])
    assert c["field1"] == "confirmada" and c["field2"] == "no aplica: se sirve el titular"
    assert c["served_inference_sha256"] == HW


@pytest.mark.parametrize("change", [{"version": V2}, {"event": "E2_20"}, {"scope": "LEMG"}])
def test_a_change_of_provider_version_event_or_scope_breaks_the_confirmation(change):
    pros = ev(kind="prospective", opened="2027-11-08", **change)
    c = cell([ev(), pros], **({"provider_version": V2} if "version" in change else {}))
    assert c["field1"] != "confirmada"


def test_a_new_provider_version_has_no_evidence_of_its_own_but_keeps_the_old_lines():
    c = cell([ev()], provider_version=V2)
    assert c["field1"] == "no demostrada" and c["field1_note"] == "sin evidencia propia"
    assert len(c["evidence"]) == 1 and c["evidence"][0]["key"]["provider_version"] == V1


def test_a_new_version_in_the_window_is_demostrada_ventana_prospectiva():
    c = cell([ev(), ev(kind="prospective", version=V2, opened="2027-11-08")], provider_version=V2)
    assert c["field1"] == "demostrada (ventana prospectiva)"
    assert len(c["evidence"]) == 2  # the old line is not erased


def test_only_the_evidence_of_the_served_hash_counts():
    c = cell([ev(h=HR), ev(h=HF)])  # evidence of the other hashes of the same airport
    assert c["field1"] == "no demostrada" and c["field1_note"] == "sin evidencia propia" and c["evidence"] == []


def test_altitude_a0p_is_not_the_hash_of_the_closed_phases():
    # closed evidence of the phase-4 hash (HF here), prospective evidence of the served A0p hash (HW here)
    c = cell([ev(h=HF, scope="CONUS"), ev(kind="prospective", scope="CONUS", opened="2027-11-18")], scope="CONUS")
    assert c["field1"] == "demostrada (ventana prospectiva)"  # at most this: no "confirmada" across hashes
    assert [e["key"]["inference_sha256"] for e in c["evidence"]] == [HW]  # the other hash is not this cell's evidence


def test_closed_test_only_and_not_demonstrated_paths():
    assert cell([ev()])["field1"] == "demostrada (test cerrado)"
    assert cell([ev(verdict="no demostrada")])["field1"] == "no demostrada"
    assert cell([ev(verdict="n/r")])["field1"] == "n/r"
    assert cell([ev(verdict="peor")])["field1"] == "peor que la climatología"


def test_prospective_without_a_prior_receipt_is_sensitivity_and_grants_nothing():
    c = cell([ev(kind="prospective", sealed=False, opened="2027-11-08")])
    assert c["field1"] == "sensibilidad (sin recibo previo)"
    assert cell([ev(), ev(kind="prospective", sealed=False)])["field1"] == "demostrada (test cerrado)"
    assert cell([ev(kind="prospective", sealed=False)])["evidence"][0]["kind"] == "prospective_unsealed"


def test_worse_in_the_window_shows_the_climatological_frequency_and_inconclusive_keeps_the_old_state():
    c = cell([ev(), ev(kind="prospective", verdict="peor", opened="2027-11-08", climatology_frequency=0.19)])
    assert c["field1"] == "peor que la climatología" and c["climatology_frequency"] == 0.19
    assert "frecuencia climatológica 19 %" in pcell.render_markdown({"cells": [c]})
    c = cell([ev(), ev(kind="prospective", verdict="no demostrada", opened="2027-11-08")])
    assert c["field1"] == "demostrada (test cerrado)" and c["field1_note"] == "confirmación no concluyente"


def test_a_second_opening_keeps_both_lines_and_the_latest_decides():
    c = cell([ev(opened="2026-12-14", verdict="no demostrada"), ev(opened="2027-03-01", verdict="no demostrada"),
              ev(opened="2027-11-08", kind="prospective", verdict="demostrada")])
    assert len([e for e in c["evidence"] if e["kind"] == "closed_test"]) == 2 and c["field1"] == "demostrada (ventana prospectiva)"


# --------------------------------------------------------------------------- field 2 and the served rule
def test_b_is_served_only_with_the_three_conditions():
    ok = [ev(h=HF, contrast="B-C"), ev(h=HF, contrast="B-A0", margin_ok=True)]
    c = cell(ok, served={"arm": "B", "artifact": FOG})
    assert c["field1"] == "demostrada (test cerrado)" and c["field2"] == "demostrada" and c["served_inference_sha256"] == HF
    with pytest.raises(pcell.ServedRuleError, match="B - C"):
        cell([ev(h=HF, contrast="B-A0", margin_ok=True)], served={"arm": "B", "artifact": FOG})
    with pytest.raises(pcell.ServedRuleError, match="B - A0"):
        cell([ev(h=HF, contrast="B-C")], served={"arm": "B", "artifact": FOG})
    with pytest.raises(pcell.ServedRuleError, match="margin"):
        cell([ev(h=HF, contrast="B-C"), ev(h=HF, contrast="B-A0", margin_ok=False)], served={"arm": "B", "artifact": FOG})
    with pytest.raises(pcell.ServedRuleError):
        cell([ev(h=HF, contrast="B-C"), ev(h=HF, contrast="B-A0", margin_ok=True, verdict="no demostrada")],
             served={"arm": "B", "artifact": FOG})


def test_edge_case_a0_is_served_and_the_candidate_is_shown_beside_it():
    c = cell([ev(verdict="no demostrada")], candidate={"arm": "B", "artifact": FOG, "test": "demostrada"})
    assert c["field1"] == "no demostrada" and c["field2"] == "no aplica: se sirve el titular"
    assert c["candidate"] == {"arm": "B", "inference_sha256": HF, "test": "demostrada"}
    assert cell([ev()], candidate={"arm": "B", "artifact": FOG})["candidate"]["test"] == "sin test: pendiente de la ventana"
    with pytest.raises(pc.ProspectiveError, match="never a figure"):
        cell([ev()], candidate={"arm": "B", "artifact": FOG, "test": "BSS 0.03"})


# --------------------------------------------------------------------------- what was measured, figures, hashes
def test_what_was_measured_and_where_is_composed_and_has_no_validation_figures():
    c = cell([ev()], measured={"truth_place": "PIREP, CONUS", "event": "engelamiento moderado o fuerte, 850-400 hPa",
                               "caveat": "no verificado sobre España"})
    assert c["measured"] == "PIREP, CONUS · engelamiento moderado o fuerte, 850-400 hPa · no verificado sobre España"
    with pytest.raises(pc.ProspectiveError, match="validation figures"):
        cell([ev()], measured={"truth_place": "METAR, LEMD", "event": "BSS 0.12 frente a C"})
    with pytest.raises(pc.ProspectiveError, match="validation figures"):
        cell([ev(link="AUC=0.71")])


def test_the_hash_is_read_from_the_artifact_and_checked(tmp_path):
    root = tmp_path
    (root / "a").mkdir()
    art = json.loads((REPO / WIND).read_text())
    art["procedure"]["window_days"] = 91  # edited by hand: its hash no longer matches
    (root / "a" / "x.json").write_text(json.dumps(art))
    with pytest.raises(pc.ProspectiveError, match="does not match its content"):
        pcell.artifact_hash("a/x.json", root)
    shutil.copy(REPO / WIND, root / "a" / "y.json")
    assert pcell.artifact_hash("a/y.json", root) == HW


def test_evidence_key_has_four_fields_and_is_canonical():
    a, b = ev(), {**ev(), "n_cases": 5, "link": "x"}
    assert pcell.evidence_key(a) == pcell.evidence_key(b)
    assert pcell.evidence_key(a) != pcell.evidence_key(ev(version=V2))
    assert set(json.loads(pcell.evidence_key(a))) == {"inference_sha256", "provider_version", "event", "scope"}


# --------------------------------------------------------------------------- no cell by hand (10)
def test_cells_file_is_generated_and_a_hand_edit_is_detected(tmp_path):
    served = tmp_path / "served.json"
    evid = tmp_path / "evidence.json"
    out = tmp_path / "cells.json"
    served.write_text(json.dumps({"cells": [spec(), spec(zone="LEMG", scope="LEMG")]}))
    evid.write_text(json.dumps({"evidence": [ev(), ev(scope="LEMG", verdict="no demostrada")]}))
    cells = pcell.build_from_files(served, evid, REPO)
    out.write_text(pcell.dumps(cells))
    pcell.check_cells(out, served, evid, REPO)
    assert [c["cell"] for c in cells["cells"]] == ["LEMD|wind", "LEMG|wind"]
    assert cells["generated_from"]["served_sha256"] == pc.sha256_file(served)
    out.write_text(out.read_text().replace("demostrada (test cerrado)", "confirmada"))  # edited by hand
    with pytest.raises(pc.ProspectiveError, match="by hand"):
        pcell.check_cells(out, served, evid, REPO)
    with pytest.raises(pc.ProspectiveError, match="missing"):
        pcell.check_cells(tmp_path / "nope.json", served, evid, REPO)
    evid.write_text(json.dumps({"evidence": []}))  # the evidence changed: the file is stale
    out.write_text(pcell.dumps(cells))
    with pytest.raises(pc.ProspectiveError, match="stale"):
        pcell.check_cells(out, served, evid, REPO)


def test_a_cell_twice_or_missing_inputs_are_refused(tmp_path):
    with pytest.raises(pc.ProspectiveError, match="twice"):
        pcell.build_cells({"cells": [spec(), spec()]}, {"evidence": []}, REPO)
    with pytest.raises(pc.ProspectiveError, match="written by the coordinator"):
        pcell.build_from_files(tmp_path / "a.json", tmp_path / "b.json", REPO)


def test_no_cell_text_in_the_module_is_a_literal_verdict_outside_the_vocabulary():
    # every value the module can put in the two fields is in the closed vocabulary of section 10
    vals = {"demostrada (test cerrado)", "demostrada (ventana prospectiva)", "confirmada", "no demostrada",
            "peor que la climatología", "n/r", "sensibilidad (sin recibo previo)", "procedimiento verificado"}
    assert set(pcell.FIELD1) == vals
    assert set(pcell.FIELD2) == {"demostrada", "no aplica: se sirve el titular", "no aplica: modelo entregado por la fase anterior"}


def test_panel_script_build_and_check(tmp_path, capsys):
    import importlib.util

    sp = importlib.util.spec_from_file_location("phase7_panel_cells", REPO / "scripts" / "phase7_panel_cells.py")
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    served, evid, out = tmp_path / "s.json", tmp_path / "e.json", tmp_path / "cells.json"
    served.write_text(json.dumps({"cells": [spec()]}))
    evid.write_text(json.dumps({"evidence": [ev()]}))
    args = ["--served", str(served), "--evidence", str(evid), "--out", str(out)]
    assert mod.main(["check", *args]) == 2  # nothing generated yet
    assert mod.main(["build", *args]) == 0 and mod.main(["check", *args]) == 0
    assert "demostrada (test cerrado)" in out.with_suffix(".md").read_text()
    out.write_text("{}")
    assert mod.main(["check", *args]) == 2
    assert "by hand" in capsys.readouterr().err

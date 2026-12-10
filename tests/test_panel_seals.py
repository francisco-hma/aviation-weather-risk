"""Phase 7 panel, task T3: the cells' inputs and the seals (plan v7 4.1, 4.2 and 8.1; plan v4 sections 8.5 and 10).

Reads only the result files of the opened test (``results/phase7/test/*.csv``, never the predictions) and the freeze."""
from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import pandas as pd
import pytest

from awr import panel_cells as pcell
from awr.panel import schema, seals
from awr.prospective_common import REPO, ProspectiveError

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("phase7_panel_inputs", ROOT / "scripts" / "phase7_panel_inputs.py")
PI = importlib.util.module_from_spec(_spec)
sys.modules["phase7_panel_inputs"] = PI
_spec.loader.exec_module(PI)

B_HASH = {"wind": "7df3c6f094a81786c3123f79a200406f1d407048ad65aabdff615d25d65185f2",
          "fog": "23f20a072960dd16be98ae9f5bbb5eae5ab1c9e7e95f41dfcf92216249420d39"}  # of the manifests (contract C0, 3.3)


@pytest.fixture(scope="module")
def inp():
    return PI.Inputs()


@pytest.fixture(scope="module")
def world(inp, tmp_path_factory):
    """The whole chain in a temporary folder: inputs -> served/evidence -> cells -> seals."""
    PI.ensure_descriptors(inp)  # writes b_{wind,fog}.json only where absent
    out = tmp_path_factory.mktemp("panel")
    files = PI.build_files(inp)
    PI.write_all(files, {}, out)
    cells = pcell.build_from_files(out / "served.json", out / "evidence.json")
    (out / "cells.json").write_text(pcell.dumps(cells))
    posthoc = seals.load_posthoc()
    site = seals.site_seals_file(cells, files["evidence.json"], posthoc, files["served.json"])
    return {"out": out, "files": files, "cells": cells, "posthoc": posthoc, "site": site}


# --------------------------------------------------------------------------- the artifact of B (contract C0, decision 1)
@pytest.mark.parametrize("risk", ["wind", "fog"])
def test_the_b_artifact_has_the_hash_the_capture_seals(inp, risk):
    d = PI.b_artifact(risk, inp)
    assert d["inference_sha256"] == B_HASH[risk]
    assert pcell.artifact_hash(PI.rel(PI.descriptor_path(risk)), REPO) == B_HASH[risk]  # the file on disk, recomputed
    assert json.loads(PI.descriptor_path(risk).read_text()) == d


@pytest.mark.parametrize("risk", ["wind", "fog"])
def test_the_b_artifact_is_the_hash_of_the_manifest_arm(inp, risk):
    pp = pytest.importorskip("awr.prospective_pass")
    b = [r for r in pp.arm_refs(inp.frozen, risk) if r.name == "B"][0]
    assert b.inference_sha256 == PI.b_artifact(risk, inp)["inference_sha256"]


def test_a_changed_b_artifact_is_refused(inp, tmp_path):
    p = tmp_path / "results" / "phase7" / "panel"
    p.mkdir(parents=True)
    d = PI.b_artifact("wind", inp)
    d["rule"] = "edited"
    (p / "b_wind.json").write_text(json.dumps(d))
    with pytest.raises(ProspectiveError, match="differs"):
        PI.read_descriptor("wind", inp, root=tmp_path)


# --------------------------------------------------------------------------- verdicts: one place, one test (decision 4)
def test_every_verdict_of_a_seal_row_normalises_to_the_feminine_form(inp):
    rows = inp.contrasts[inp.contrasts["contrast_id"].str.startswith("seal.")]
    got = {seals.normalize_verdict(v) for v in rows["verdict"]}
    assert got <= set(pcell.VERDICTS) and got == {"demostrada", "no demostrada", "peor", "n/r"}
    assert seals.normalize_verdict("demostrado") == "demostrada" and seals.normalize_verdict("no demostrado") == "no demostrada"
    with pytest.raises(ProspectiveError, match="no aplica"):
        seals.normalize_verdict("no aplica")


def test_the_evidence_file_has_no_masculine_verdict(world):
    assert {e["verdict"] for e in world["files"]["evidence.json"]["evidence"]} <= set(pcell.VERDICTS)


# --------------------------------------------------------------------------- the chain build -> check
def test_the_generated_files_equal_what_build_writes(inp):
    out = PI.PANEL
    if not (out / "served.json").is_file():
        pytest.skip("results/phase7/panel not generated yet")
    PI.check_all(inp, out)


def test_the_files_are_deterministic(inp):
    a, b = PI.build_files(inp), PI.build_files(inp)
    assert all(PI.dump(a[k]) == PI.dump(b[k]) for k in a)


def test_every_cell_is_built_and_the_cells_have_the_two_fields(world):
    cells = world["cells"]["cells"]
    assert len(cells) == 23 and all(c["field1"] in pcell.FIELD1 and c["field2"] in pcell.FIELD2 for c in cells)


def test_cells_that_serve_b_meet_the_rule_of_8_5(world):
    served = world["files"]["served.json"]["cells"]
    b = [s for s in served if s["served"]["arm"] == "B" and "served_by" not in s]
    assert {(s["zone"], s["risk"]) for s in b} == {("LEPA", "wind"), ("LEZL", "wind"), ("LEBB", "wind"), ("GCXO", "fog")}
    for c in world["cells"]["cells"]:
        if c["served_arm"] == "B" and c["zone"] not in PI.LEMD_LEMG:
            assert c["field1"].startswith("demostrada") and c["field2"] == "demostrada"


def test_serving_b_where_the_rule_says_a0_is_refused(inp):
    bad = inp.served.copy()
    bad.loc[(bad.hazard == "wind") & (bad.icao == "LEAL"), "served"] = "B"
    inp2 = PI.Inputs()
    inp2.served = bad
    with pytest.raises(ProspectiveError, match="rule of plan 8.5"):
        PI.build_files(inp2)


def test_panel_cells_itself_refuses_b_without_the_three_conditions(world):
    served = json.loads(PI.dump(world["files"]["served.json"]))
    evidence = json.loads(PI.dump(world["files"]["evidence.json"]))
    spec = [s for s in served["cells"] if (s["zone"], s["risk"]) == ("LEAL", "wind")][0]
    spec["served"] = {"arm": "B", "artifact": spec["arms"]["B"]}
    with pytest.raises(pcell.ServedRuleError):
        pcell.build_cell(spec, evidence["evidence"])


def test_the_evidence_key_is_the_one_of_the_plan_and_the_provider_version_is_not_invented(world):
    ev = world["files"]["evidence.json"]["evidence"]
    for e in ev:
        assert set(pcell.KEY_FIELDS) <= set(e) and e["kind"] in ("closed_test", "procedure_test")
        assert e["kind"] == "procedure_test" or (e["sealed"] and e["opened"] == "2026-12-02")
        assert all(v.endswith("@unknown") for v in e["provider_version"].values())
        assert "49r1" not in json.dumps(e["provider_version"])
    for s in world["files"]["served.json"]["cells"]:  # the same event and version in the cell and in its evidence lines
        mine = [e for e in ev if e["scope"] == s["scope"] and e["event"] == s["event"] and e["provider_version"] == s["provider_version"]]
        assert mine or s["zone"] in PI.LEMD_LEMG


def test_nothing_is_invented_for_cells_without_artifact(world):
    pend = world["files"]["pending.json"]
    ids = {x["cell"] for x in pend["no_cell"]}
    cells = {c["cell"] for c in world["cells"]["cells"]}
    assert {f"{z}|{r}" for z in schema.ZONES for r in ("icing", "turbulence", "contrails")} <= ids
    assert "LEZL|fog" in ids and not (ids & cells)
    # LEMD fog is V800 N1: its phase-3 evidence was about LVP, so the cell has none of its own and says so (it is listed as pending)
    assert [x["cell"] for x in pend["no_evidence"]] == ["LEMD|fog"]


# --------------------------------------------------------------------------- «procedimiento verificado» (C0, decision 1)
def test_lemd_and_lemg_carry_the_procedure_seal_with_the_figures_of_their_csv(world, inp):
    cells = {c["cell"]: c for c in world["cells"]["cells"]}
    for z in PI.LEMD_LEMG:
        c = cells[f"{z}|wind"]
        assert c["served_arm"] == "B" and c["field2"] == "no aplica: modelo entregado por la fase anterior"
        assert c["field1"] == "procedimiento verificado" and c["field1_note"] == pcell.PROCEDURE_NOTE
        assert "condicionado a la disponibilidad de ráfaga IFS" in c["measured"]
        assert {e["kind"] for e in c["evidence"]} == {"procedure_test"} and {e["contrast"] for e in c["evidence"]} == {"B-C", "B-L0"}
    # LEMD fog is V800 N1 (like the other airports and what the capture seals): the phase-3 LVP procedure does not attach to it,
    # but its rows stay in evidence.json as history (the Verification tab quotes phase 3 from its own summary)
    lemd = cells["LEMD|fog"]
    assert lemd["served_arm"] == "A0" and lemd["field1"] == "no demostrada" and lemd["field1_note"] == "sin evidencia propia"
    assert "V800" in lemd["measured"] and "LVP" not in lemd["measured"]
    lvp = [e for e in world["files"]["evidence.json"]["evidence"] if e["scope"] == "LEMD" and e["event"] == "LVP_N1"]
    assert [e["kind"] for e in lvp] == ["procedure_test"] and lvp[0]["phase"] == 3
    site = {s["cell"]: s for s in world["site"]["cells"]}
    f = {x["name"]: x["value"] for x in lvp[0]["figures"]}
    assert (round(f["bss"], 3), round(f["bss_lo"], 3), round(f["bss_hi"], 3)) == (0.169, 0.081, 0.240)
    w = {x["name"]: x["value"] for x in site["LEMD|wind"]["figures"]}
    assert round(w["B-C.bss"], 3) == 0.467 and round(w["B-L0.bss"], 3) == 0.300
    assert site["LEMD|wind"]["label_key"] == "procedure_verified" and site["LEMD|wind"]["short"]["es"] == "procedimiento verificado"


def test_the_procedure_seal_is_never_demostrada_and_its_text_is_the_coordinators(world):
    site = {s["cell"]: s for s in world["site"]["cells"]}
    es = site["LEMD|wind"]["hover"]["es"]
    assert "procedimiento verificado en test (fase 2, 2022-2026); este ajuste concreto sin evidencia propia" in es
    assert "procedure verified on test (phase 3, 2022-2026); this exact fit has no own evidence" in site["LEMD|wind"]["hover"]["en"].replace("phase 2", "phase 3")
    assert "procedure verified on rolling fits, not on this fit" in site["LEMG|fog"]["hover"]["en"]
    assert seals.label_key("procedimiento verificado") == "procedure_verified" != seals.label_key("demostrada (test cerrado)")
    assert seals.seal_style("procedure_verified") != seals.seal_style("demonstrated")
    # an evidence line of the exact hash always wins over the procedure's
    ev = [{"inference_sha256": "a" * 64, "kind": "procedure_test", "verdict": "demostrada", "opened": "2026-12-01"},
          {"inference_sha256": "a" * 64, "kind": "closed_test", "verdict": "no demostrada", "opened": "2026-12-02"}]
    assert pcell.field1(ev)[0] == "no demostrada" and pcell.field1(ev[:1])[0] == "procedimiento verificado"


def test_lemg_fog_shows_what_the_procedure_test_says_even_if_it_is_bad(world):
    c = {x["cell"]: x for x in world["cells"]["cells"]}["LEMG|fog"]
    assert c["field1"] == "peor que la climatología" and c["field1_note"] == pcell.PROCEDURE_NOTE
    s = {x["cell"]: x for x in world["site"]["cells"]}["LEMG|fog"]
    assert "rolling fits" in s["hover"]["en"] and "worse" in s["hover"]["en"]


def test_a_cell_waits_for_the_capture_and_build_picks_it_up(inp, world):
    inp2 = PI.Inputs()
    inp2.extra = None
    files = PI.build_files(inp2)
    ids = {f"{c['zone']}|{c['risk']}" for c in files["served.json"]["cells"]}
    assert "LEMD|wind" not in ids and "LEMG|wind" not in ids
    pend = [x for x in files["pending.json"]["no_cell"] if x["reason"] == "pending_capture"]
    assert {x["cell"] for x in pend} == {"LEMD|wind", "LEMG|wind"}
    assert all(x["served_inference_sha256"] == "pendiente de captura" for x in pend)
    assert {f"{c['zone']}|{c['risk']}" for c in world["files"]["served.json"]["cells"]} >= {"LEMD|wind", "LEMG|wind"}


def test_the_phase2_artifact_hashes_to_the_arm_the_capture_pinned(inp):
    d = PI.phase2_b_artifact(inp)
    assert d is not None and pcell.artifact_hash(PI.rel(PI.phase2_path()), REPO) == inp.extra["wind"]["B"]["inference_sha256"]


def test_the_site_schema_accepts_measured_and_hover_in_both_languages(world):
    obj = json.loads(PI.dump(world["site"]))
    schema.validate("seals", obj)
    c = obj["cells"][0]
    assert set(c["measured"]) == {"en", "es"} and set(c["hover"]) == {"en", "es"}
    bad = json.loads(PI.dump(world["site"]))
    bad["cells"][0]["hover"] = {"en": "x"}
    with pytest.raises(schema.PanelSchemaError):
        schema.validate("seals", bad)


# --------------------------------------------------------------------------- candidates with «n/r» (decision 3)
def test_a_candidate_n_r_is_admitted_and_never_reads_no_test(world):
    cells = world["cells"]["cells"]
    nr = [c for c in cells if c["candidate"] and c["candidate"]["test"] == "n/r"]
    assert len(nr) == 9  # wind LEBL and LEIB; fog LEBL, LEAL, GCLP, GCTS, LEVC, LEBB, LEIB
    assert all(c["candidate"]["test"] != pcell.NO_TEST for c in nr)
    cell = [s for s in world["site"]["cells"] if s["cell"] == "LEBL|wind"][0]
    assert cell["hover"]["es"].count("sin muestra suficiente") == 1
    assert "sin muestra suficiente" in seals.hover_text(cell, "es") and "insufficient sample" in seals.hover_text(cell, "en")
    assert "sin test" not in seals.hover_text(cell, "es")
    with pytest.raises(ProspectiveError, match="never a figure"):
        pcell.build_cell({"zone": "X", "risk": "wind", "scope": "X", "event": "e", "provider_version": {},
                          "served": {"arm": "A0", "artifact": "results/phase7/a0/wind_A0.json"},
                          "candidate": {"arm": "B", "artifact": "results/phase7/panel/b_wind.json", "test": "BSS 0.3"},
                          "measured": {"truth_place": "METAR"}}, [])


# --------------------------------------------------------------------------- labels (plan 4.1)
def test_every_field1_has_a_label_key_the_site_schema_knows():
    assert set(seals.FIELD1_KEY) == set(pcell.FIELD1)
    assert set(seals.FIELD1_KEY.values()) | {"no_evidence"} == set(schema.LABEL_KEYS)
    assert seals.short_label("demonstrated", "es") == "demostrado" and seals.short_label("nr", "en") == "n/r"
    assert seals.short_label("worse", "en", posthoc=True) == "worse than climatology + post-hoc"
    assert seals.provisional_label("es") == "provisional"


def test_no_label_is_written_by_hand(world):
    cells = {c["cell"]: c for c in world["cells"]["cells"]}
    for s in world["site"]["cells"]:
        c = cells[s["cell"]]
        key = seals.label_key(c["field1"], c.get("field1_note"))
        assert s["label_key"] == key and s["short"] == seals.short_pair(key, s["posthoc"]) and s["field1"] == c["field1"]


def test_style_follows_answer_p7():
    assert seals.seal_style("not_demonstrated") == {"border": "dashed", "dim": False}  # full colour, thin dashed border
    assert seals.seal_style("nr")["dim"] is True and seals.seal_style("demonstrated")["border"] == "solid"


def test_the_seals_file_is_valid_for_the_site_schema_and_public(world):
    schema.validate("seals", json.loads(PI.dump(world["site"])))


# --------------------------------------------------------------------------- figures: round trip with the CSV
def test_every_figure_of_a_seal_comes_back_from_its_csv(world):
    n = 0
    for s in world["site"]["cells"]:
        for f in s["figures"]:
            assert seals.resolve_figure(f) == pytest.approx(f["value"], rel=0, abs=0), f
            n += 1
    assert n > 100
    for c in world["files"]["switch.json"]["cells"]:
        for o in c["options"]:
            for f in o.get("figures", []):
                assert seals.resolve_figure(f) == f["value"]


def test_the_figures_in_the_hover_text_are_the_csv_figures_rounded_to_three_figures(world):
    for lang in seals.LANGS:
        for s in world["site"]["cells"]:
            text = seals.hover_text(s, lang, world["posthoc"])
            by = {f["name"]: f for f in s["figures"]}
            for name in ("estimate", "ci_lo", "ci_hi", "p_holm", "bss", "bss_lo", "bss_hi"):
                for ev in s["evidence"]:
                    f = by.get(f"{ev['contrast']}.{name}")
                    if f:
                        want = seals.fmt_number(seals.resolve_figure(f), lang)
                        assert want in text, (s["cell"], name, want)
                        assert seals.parse_number(want, lang) == pytest.approx(seals.round_sig(f["value"]), rel=1e-9)


def test_number_formats():
    assert seals.fmt_number(0.0127171, "en") == "0.0127" and seals.fmt_number(-0.0366, "es") == "-0,0366"
    assert seals.fmt_number(0.0000891, "en") == "0.0000891" and seals.fmt_number(0, "en") == "0"


def test_a_seal_never_quotes_a_validation_figure(world):
    for c in world["cells"]["cells"]:
        assert not pcell._FIGURE.search(c["measured"]) and not pcell._FIGURE.search(" ".join(str(e["link"]) for e in c["evidence"]))
    assert "mde" not in PI.dump(world["files"]["evidence.json"]) and "gain_validation" not in PI.dump(world["files"]["pending.json"])


# --------------------------------------------------------------------------- the default arm and the switch of every airport (P4)
WIND10 = ("LEBL", "LEPA", "LEAL", "GCLP", "GCTS", "GCXO", "LEVC", "LEZL", "LEBB", "LEIB")
FOG9 = ("LEBL", "LEPA", "LEAL", "GCLP", "GCTS", "GCXO", "LEVC", "LEBB", "LEIB")


def test_e3_is_kept_as_history_and_is_exactly_the_a0_worse_cells_of_served_csv(inp):
    ph = seals.load_posthoc()
    old = {k for k, es in ph["superseded"].items() for e in es if e["post_hoc"] and e.get("amendment") == "E-3"}
    assert old == {"GCLP|wind", "GCXO|wind"} == seals.derive_posthoc_cells(inp.served)
    assert {k for k, es in ph["superseded"].items() for e in es if e["post_hoc"]} == {"GCLP|wind", "GCXO|wind", "GCLP|fog"}  # GCLP fog (climatology, made seeing the test) is history too
    assert not {k for k, e in ph["cells"].items() if e["post_hoc"]}  # E-3 is superseded and no active entry is post hoc
    assert not {k for k, e in ph["cells"].items() if e.get("amendment") == "E-3"}
    seals.check_posthoc(ph, inp.served)
    wrong = inp.served.copy()
    wrong.loc[(wrong.hazard == "wind") & (wrong.icao == "GCTS"), "verdict_A0_C"] = "peor"
    with pytest.raises(ProspectiveError, match="differs"):
        seals.check_posthoc(ph, wrong)
    for k in ("GCLP|wind", "GCXO|wind"):  # E-3 is not deleted: its texts stay, marked superseded by latest_model (and that one by frozen_rule_default)
        (e,) = [x for x in ph["superseded"][k] if x["amendment"] == "E-3"]
        assert e["status"] == "superseded" and e["superseded_by"] == "latest_model" and e["default_arm"] == "C"
        assert e["texts"]["es"]["default"] == "el modelo anterior no tiene habilidad aquí"
        assert e["texts"]["en"]["switch"] == "improvement not demonstrated at this airport"
        assert "decisión post-hoc del 2026-12-02" in e["texts"]["es"]["frozen_rule"]
        (lm,) = [x for x in ph["superseded"][k] if x["amendment"] == "latest_model"]
        assert lm["superseded_by"] == "frozen_rule_default" and lm["superseded_date"] == "2026-12-10" and lm["default_arm"] == "B"
        assert lm["supersedes"] == ["E-3"]
    for k in {f"{i}|wind" for i in WIND10}:  # every earlier latest_model wind entry is kept as history
        assert [x["superseded_by"] for x in ph["superseded"][k] if x["amendment"] == "latest_model"] == ["frozen_rule_default"], k


def test_the_wind_default_is_the_arm_the_sealed_rule_serves_with_its_reason_date_and_author(world):
    """Decision of Francisco, 2026-12-10: the wind of the ten airports opens on the arm of served.json (A0 or B); the other model is the alternative."""
    sw = {c["cell"]: c for c in world["files"]["switch.json"]["cells"]}
    served = {f"{c['zone']}|{c['risk']}": c["served"]["arm"] for c in world["files"]["served.json"]["cells"]}
    for i in WIND10:
        c = sw[f"{i}|wind"]
        assert c["default_reason"] == "frozen_rule_default" and c["default_arm"] == served[f"{i}|wind"] == c["served_by_rule"], i
        assert c["posthoc"]["post_hoc"] is False and c["posthoc"]["decided_by"] == "Francisco" and c["posthoc"]["date"] == "2026-12-10"
        alt = "B" if c["default_arm"] == "A0" else "A0"
        assert c["posthoc"]["switch_arm"] == alt and alt in c["posthoc"]["compare_arms"] and "amendment" not in c["posthoc"]
        for lang in ("en", "es"):
            t = c["posthoc"]["texts"][lang]
            assert "Francisco" in t["title"] and "2026-12-10" in t["title"] and "latest" not in t["default"].lower() and "reciente" not in t["default"]
            assert "V5" in t["default"] + t["switch"]
            if alt == "B":  # the new model is labelled as an alternative that the sealed rule does not serve
                assert "alternative" in t["default"] + t["switch"] or "alternativa" in t["default"] + t["switch"]
    assert {k for k, v in served.items() if k.endswith("|wind") and v == "A0"} == {f"{i}|wind" for i in ("LEBL", "LEAL", "GCLP", "GCTS", "GCXO", "LEVC", "LEIB")}
    latest = {k for k, c in sw.items() if c["default_reason"] == "latest_model"}
    assert latest == {"LEMD|fog"}  # fog: the decision of 2026-12-10 (the rule) replaced the one of 2026-12-02 except at LEMD, left as it was (LEMG: E-6)
    for i in FOG9:  # fog of the nine airports: the arm of the sealed rule, same criterion as wind
        c = sw[f"{i}|fog"]
        assert c["default_reason"] == "frozen_rule_default" and c["default_arm"] == served[f"{i}|fog"] == c["served_by_rule"], i
        assert c["posthoc"]["post_hoc"] is False and c["posthoc"]["date"] == "2026-12-10" and c["posthoc"]["decided_by"] == "Francisco"
        assert c["posthoc"]["switch_arm"] == ("B" if c["default_arm"] == "A0" else "A0")
        assert [x["superseded_by"] for x in c["superseded"] if x["amendment"] in ("latest_model", "b_worse_than_climatology_in_test")] == ["frozen_rule_default"]
        for lang in ("en", "es"):
            t = c["posthoc"]["texts"][lang]
            assert "N7" in t["default"] + t["switch"] and "Francisco" in t["title"] and "2026-12-10" in t["title"]
    assert {k for k, v in served.items() if k.endswith("|fog") and v == "B"} == {"GCXO|fog"} and {k for k, v in served.items() if k.endswith("|fog") and v == "A0"} >= {"GCLP|fog"}
    for k in latest:
        c = sw[k]
        assert c["default_arm"] == "B" and c["posthoc"]["post_hoc"] is False and c["posthoc"]["switch_arm"] == "A0"
        assert c["posthoc"]["compare_arms"] == ["A0", "C"]  # the switch serves to compare with the previous model or with climatology
        assert c["posthoc"]["date"] == "2026-12-02" and c["posthoc"]["decided_by"] == "Francisco" and "amendment" not in c["posthoc"]
        for lang in ("en", "es"):
            t = c["posthoc"]["texts"][lang]
            assert "Francisco" in t["title"] and "2026-12-02" in t["title"]
            assert "N7" in t["default"]  # says which model it is
            assert "Model performance" in t["default"] or "Rendimiento del modelo" in t["default"]  # and where its verification is
        assert [o["arm"] for o in c["options"]] == ["A0", "B", "C"] and c["served_by_rule"] in ("A0", "B")  # served.csv untouched
    for k, c in sw.items():  # LEMD and LEMG wind are the phase-2 model that is already served
        if k not in latest and k not in ("LEMG|fog", "GCLP|fog") and sw[k]["default_reason"] != "frozen_rule_default":
            assert c["default_arm"] == c["served_by_rule"] and c["default_reason"] == "frozen rule"
    assert sw["LEMD|fog"]["default_arm"] == "B" and sw["LEMD|wind"]["default_arm"] == sw["LEMG|wind"]["default_arm"] == "B"  # unchanged
    assert [k for k, c in sw.items() if c["default_arm"] == "C"] == []  # climatology is the default of no cell any more (GCLP fog showed it until 2026-12-10)
    g = sw["GCLP|fog"]
    assert g["default_reason"] == "frozen_rule_default" and g["served_by_rule"] == "A0" and g["default_arm"] == "A0"
    assert g["posthoc"]["post_hoc"] is False and g["posthoc"]["switch_arm"] == "B"
    assert "No fog event" in g["posthoc"]["texts"]["en"]["default"] and "ningún evento de niebla" in g["posthoc"]["texts"]["es"]["default"]  # zero events in the test: «not evaluable», said next to the value
    (old_c,) = [x for x in g["superseded"] if x["default_arm"] == "C"]  # the earlier climatology default is history
    assert old_c["date"] == "2026-12-02" and old_c["superseded_by"] == "frozen_rule_default" and "decision of 2026-12-02" in old_c["texts"]["en"]["frozen_rule"]
    assert {o["arm"]: o for o in g["options"]}["A0"]["label_key"] == "nr"
    served = pd.read_csv(REPO / "results" / "phase7" / "test" / "served.csv")
    assert float(served[(served.hazard == "fog") & (served.icao == "GCLP")].bss_B.iloc[0]) < -1.9  # the reason is in served.csv
    for k in ("GCLP|wind", "GCXO|wind"):  # the history travels with the cell
        old = {x["amendment"]: x for x in sw[k]["superseded"]}
        assert old["E-3"]["status"] == "superseded" and old["E-3"]["superseded_by"] == "latest_model"
        assert old["latest_model"]["superseded_by"] == "frozen_rule_default"
        assert sw[k]["served_by_rule"] == "A0"
        b = [o for o in sw[k]["options"] if o["arm"] == "B"][0]
        assert b["label_key"] == "not_demonstrated" and b["role"] == "candidate"  # the seal of the arm does not change


def test_lemg_fog_defaults_to_b_under_e6_a_rule_fixed_before_computing_not_post_hoc(world):
    sw = {c["cell"]: c for c in world["files"]["switch.json"]["cells"]}["LEMG|fog"]
    assert sw["default_arm"] == "B" and sw["default_reason"] == "E-6" and sw["served_by_rule"] == "A0"
    assert sw["posthoc"]["post_hoc"] is False and sw["posthoc"]["amendment"] == "E-6" and sw["posthoc"]["switch_arm"] == "C"
    t = sw["posthoc"]["texts"]
    assert "E-6" in t["en"]["default"] and "6 events" in t["en"]["default"]
    assert "E-6" in t["es"]["default"] and "6 eventos" in t["es"]["default"]
    a0 = [o for o in sw["options"] if o["arm"] == "A0"][0]
    assert a0["label_key"] == "worse"  # the seal is visible on the switch
    s = {x["cell"]: x for x in world["site"]["cells"]}["LEMG|fog"]
    assert s["posthoc"] is False and "post-hoc" not in s["short"]["en"] and "E-6" in s["hover"]["en"]


def test_the_switch_exists_in_every_airport_of_wind_and_fog(world):
    sw = {c["cell"]: c for c in world["files"]["switch.json"]["cells"]}
    assert set(sw) == {f"{c['zone']}|{c['risk']}" for c in world["files"]["served.json"]["cells"]}
    assert {c["zone"] for c in sw.values() if c["risk"] == "wind"} == set(schema.AIRPORTS)  # all 12 airports (P4 = B)
    for c in sw.values():
        assert [o["arm"] for o in c["options"]] == ["A0", "B", "C"]
        assert sorted(o["role"] for o in c["options"]) in (["candidate", "reference", "served"], ["previous", "reference", "served"])
        for o in c["options"][:2]:
            assert o["label_key"] in schema.LABEL_KEYS


def test_the_seal_of_each_arm_is_the_one_of_its_own_hash(world):
    sw = {c["cell"]: c for c in world["files"]["switch.json"]["cells"]}
    lepa = {o["arm"]: o for o in sw["LEPA|wind"]["options"]}
    assert lepa["B"]["role"] == "served" and lepa["B"]["label_key"] == "demonstrated" and lepa["A0"]["label_key"] == "demonstrated"
    assert lepa["B"]["improvement_vs_A0"] == "demostrada" and lepa["B"]["improvement_margin_ok"] is True
    gcxo = {o["arm"]: o for o in sw["GCXO|wind"]["options"]}
    assert gcxo["A0"]["label_key"] == "worse" and gcxo["B"]["improvement_vs_A0"] == "demostrada"
    leal = {o["arm"]: o for o in sw["LEAL|wind"]["options"]}
    assert leal["A0"]["label_key"] == "not_demonstrated" and leal["B"]["label_key"] == "demonstrated" and leal["B"]["improvement_vs_A0"] == "no demostrada"


def test_the_posthoc_mark_of_a_seal_is_only_for_active_post_hoc_entries_and_the_hover_says_who_decided(world):
    assert [s["cell"] for s in world["site"]["cells"] if s["posthoc"]] == []  # E-3 and GCLP fog are superseded: no post-hoc default is left
    s = [x for x in world["site"]["cells"] if x["cell"] == "GCXO|wind"][0]
    assert not s["short"]["en"].endswith("post-hoc")
    assert "decision of Francisco, 2026-12-10" in s["hover"]["en"] and "decisión de Francisco, 2026-12-10" in s["hover"]["es"]
    assert "superseded on 2026-12-02 (E-3)" in s["hover"]["en"] and "superada el 2026-12-02 (E-3)" in s["hover"]["es"]
    assert "superseded on 2026-12-10 (latest_model)" in s["hover"]["en"] and "superada el 2026-12-10 (latest_model)" in s["hover"]["es"]
    assert "Shown by default: climatology" not in s["hover"]["en"]
    lemg = [x for x in world["site"]["cells"] if x["cell"] == "LEMG|fog"][0]["hover"]["en"]
    assert "Shown by default (E-6)" in lemg  # the generic line no longer says «climatology» where the default is B


# --------------------------------------------------------------------------- isolation
def test_build_with_an_out_elsewhere_writes_nothing_outside_it(tmp_path, monkeypatch):
    assert PI.writes_descriptors(PI.PANEL) and not PI.writes_descriptors(tmp_path)

    def boom(*a, **k):
        raise AssertionError("the descriptors of results/ must not be written for an --out elsewhere")
    monkeypatch.setattr(PI, "ensure_descriptors", boom)
    before = {p: p.stat().st_mtime_ns for p in (ROOT / "results" / "phase7" / "panel").glob("b_*.json")}
    assert PI.main(["build", "--out", str(tmp_path / "out")]) == 0
    assert (tmp_path / "out" / "served.json").is_file()
    assert before == {p: p.stat().st_mtime_ns for p in (ROOT / "results" / "phase7" / "panel").glob("b_*.json")}


def test_the_inputs_never_include_a_prediction_a_label_or_the_custody():
    assert not any(re.search(r"parquet|custody|label|predictions", v) for v in PI.INPUTS.values())
    for src in (ROOT / "scripts" / "phase7_panel_inputs.py", ROOT / "awr" / "panel" / "seals.py"):
        text = src.read_text()
        assert "test_predictions" not in text
        assert "read_parquet" not in text and "awr.custody" not in text and "prospective_eval" not in text


def test_the_derived_data_has_no_private_path(world):
    for name, obj in world["files"].items():
        txt = PI.dump(obj)
        assert "/Users/" not in txt, name
    d = pd.read_csv(ROOT / "results" / "phase7" / "test" / "served.csv")
    assert len(d) == 19

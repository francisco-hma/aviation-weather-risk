"""Phase 7 panel, task T3: derive ``served.json`` and ``evidence.json`` of the panel cells from ``results/``.

    phase7_panel_inputs.py build   # results/phase7/{test,frozen_choices,...} -> results/phase7/panel/{served,evidence,pending,switch}.json
    phase7_panel_inputs.py check   # every one of those files must equal what ``build`` would write (nothing by hand)
    phase7_panel_inputs.py seals   # cells.json + evidence.json + posthoc.json -> results/phase7/panel/seals.json (the site file)

Then ``scripts/phase7_panel_cells.py build`` writes ``cells.json`` from the two files of this script.  Nothing here is typed by
hand: every verdict, estimate, interval, p-value and count is read from ``results/phase7/test/{served,contrasts,cells}.csv``,
every hash from ``results/phase7/frozen_choices.json`` and the artifact files, every event from the frozen choices, and the
summaries of phases 1 to 6 are only the pointers of the list of cells the panel cannot seal yet (``pending.json``).  The text
of the cells (what was measured) is composed from closed vocabularies below; an event that is not in them is refused.

What this script does NOT do (the plan says the constructor does not invent a cell): altitude (icing, turbulence, contrails),
the evidence of LEMD and LEMG, and fog of LEZL (descriptive) have no sealed evidence of the served hash.  They go to
``pending.json`` for the coordinator; LEMD and LEMG enter ``served.json`` without evidence, so their cell reads «sin evidencia
propia» (plan v7 section 10, row 2) until the coordinator writes theirs.

No label, prediction or custody file is read: only the CSV and JSON result files listed in ``INPUTS``.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from awr import panel_cells as pcell  # noqa: E402
from awr.panel import seals  # noqa: E402
from awr.panel.schema import AIRPORTS, ZONES  # noqa: E402
from awr.prospective_common import (  # noqa: E402
    REPO,
    RESULTS,
    ProspectiveError,
    inference_hash,
    sha256_file,
)

PANEL = RESULTS / "panel"
DESCRIPTORS = PANEL / "descriptors"
TEST = RESULTS / "test"

# The only inputs, relative to the repo.  An allow-list on purpose: the closed predictions sit next to them.
INPUTS = {
    "served": "results/phase7/test/served.csv",
    "contrasts": "results/phase7/test/contrasts.csv",
    "cells": "results/phase7/test/cells.csv",
    "test_summary": "results/phase7/test/summary.json",
    "frozen": "results/phase7/frozen_choices.json",
    "opened": "results/phase7/test_opened.json",
    "events": "results/phase7/g0/event_assignment.csv",
    "posthoc": "awr/panel/data/posthoc.json",
    **{f"phase{n}": f"results/phase{n}/summary.json" for n in range(1, 7)},
    "scores2": "results/phase2/scores.csv",
    "sens2": "results/phase2/sensitivity_coverage.csv",
    "metrics3": "results/phase3/metrics.csv",
    "season3": "results/phase3/by_season.csv",
}
OPTIONAL_INPUTS = {"extra_freeze": "results/phase7/prospective_extra_freeze.json"}  # written by the capture before day 0
OUTPUTS = ("served.json", "evidence.json", "pending.json", "switch.json")

# The provider version is not recorded in any results file.  The dataset id is the Icechunk collection of dynamical.org the
# project reads (``awr.sources.dynamical.MODELS``); the dataset version is "unknown": no local metadata carries it (coordinator,
# C0).  Flagged in pending.json.
PROVIDER_VERSION_UNKNOWN = "unknown"
PROVIDER_VERSION_SOURCE = "dataset ids from awr.sources.dynamical.MODELS; the dataset version is in no local file"


CONTRASTS = ("A0-C", "B-C", "B-A0")
CONTRAST_ORDER = (*CONTRASTS, "B-L0")
RISK_ORDER = {"wind": 0, "fog": 1}
LEMD_LEMG = ("LEMD", "LEMG")
ALTITUDE = {  # risk -> (phase of its closed evidence, why it has no cell)
    "icing": 4,
    "turbulence": 5,
    "contrails": 6,
}

# --------------------------------------------------------------------------- closed vocabularies of "what was measured"
# event key -> (Spanish, English).  Descriptions of the events of docs/airports_protocol.md and docs/crosswind.md.
EVENT_TEXT = {
    "comun_20_10": ("viento cruzado de 20 kt o de cola de 10 kt (indicador común)",
                    "crosswind of 20 kt or tailwind of 10 kt (common indicator)"),
    "aip_lebl_dia": ("criterio de viento del AIP de LEBL, de día", "AIP wind criterion of LEBL, daytime"),
    "aip_lepa_cola": ("viento de cola del AIP de LEPA", "AIP tailwind criterion of LEPA"),
    "aip_leib_cola": ("viento de cola del AIP de LEIB", "AIP tailwind criterion of LEIB"),
    "E3": ("criterio del AIP de la configuración preferente de pistas: cruzado de 20 kt o de cola de 10 kt, rachas incluidas",
           "AIP criterion of the preferential runway configuration: crosswind 20 kt or tailwind 10 kt, gusts included"),
    "V800_N1": ("visibilidad < 800 m (V800) en la noche siguiente 00-12 UTC, emisión de las 07:40 UTC",
                "visibility < 800 m (V800) in the next night 00-12 UTC, issue 07:40 UTC"),
    "LVP_N1": ("procedimientos de baja visibilidad (LVP) en la noche siguiente 00-12 UTC, emisión de las 07:40 UTC",
               "low visibility procedures (LVP) in the next night 00-12 UTC, issue 07:40 UTC"),
}
CAVEAT_BACKWARDS = ("AIP de 2026 aplicado hacia atrás", "2026 AIP applied backwards")
CAVEAT_GUST = ("condicionado a la disponibilidad de ráfaga IFS", "conditional on IFS gust availability")
CAVEAT_LVP = ("LVP aproximado con el METAR, no la decisión de la torre", "approximate LVP from the METAR, not the tower's decision")


# --------------------------------------------------------------------------- reading
def rel(p: Path) -> str:
    try:
        return str(Path(p).resolve().relative_to(REPO))
    except ValueError:
        return Path(p).name


class Inputs:
    """Every input read once, with its SHA-256 (no label, prediction or custody file)."""

    def __init__(self, root: Path = REPO):
        self.root = Path(root)
        p = {k: self.root / v for k, v in INPUTS.items()}
        for k, v in p.items():
            if not v.is_file():
                raise ProspectiveError(f"missing input {INPUTS[k]}")
        self.sha = {INPUTS[k]: sha256_file(v) for k, v in p.items()}
        self.served = pd.read_csv(p["served"], keep_default_na=False, na_values=[""])
        self.contrasts = pd.read_csv(p["contrasts"])
        self.cells = pd.read_csv(p["cells"])
        self.test_summary = json.loads(p["test_summary"].read_text())
        self.frozen = json.loads(p["frozen"].read_text())
        self.opened = json.loads(p["opened"].read_text())
        self.events = pd.read_csv(p["events"])
        self.scores2 = pd.read_csv(p["scores2"])
        self.sens2 = pd.read_csv(p["sens2"])
        self.metrics3 = pd.read_csv(p["metrics3"])
        self.season3 = pd.read_csv(p["season3"])
        ef = self.root / OPTIONAL_INPUTS["extra_freeze"]
        self.extra = json.loads(ef.read_text()) if ef.is_file() else None  # None: the capture has not pinned LEMD and LEMG yet
        if self.extra is not None:
            self.sha[OPTIONAL_INPUTS["extra_freeze"]] = sha256_file(ef)
        self.phases = {n: json.loads(p[f"phase{n}"].read_text()) for n in range(1, 7)}


def _one(df: pd.DataFrame, what: str) -> pd.Series:
    if len(df) != 1:
        raise ProspectiveError(f"{what}: {len(df)} rows; expected exactly one")
    return df.iloc[0]


def _num(v):
    return None if v is None or (isinstance(v, float) and not math.isfinite(v)) else float(v)


# --------------------------------------------------------------------------- the artifacts (A0 files, B descriptors)
def b_artifact(risk: str, inp: Inputs) -> dict:
    """The JSON of arm B: exactly the dictionary the daily capture seals as ``arms.B`` (``prospective_pass.arm_refs``), plus its
    ``inference_sha256``.  B is a set of pickles, so ``awr.panel_cells.artifact_hash`` needs this file; its hash is the one of
    the manifests.  Derived from ``frozen_choices.json``; never typed."""
    fz = inp.frozen
    d = {"arm": "B", "risk": risk, "members": {k: fz["inference_sha256"]["B"][k] for k in fz["models"][risk]["B"]},
         "site_options": fz["site_options"][risk], "site_l_fits": fz["site_l_fits"][risk],
         "rule": "mean of the final models, option G or L"}
    d["inference_sha256"] = inference_hash(d)
    return d


def descriptor_path(risk: str, inp: Inputs | None = None, root: Path = REPO) -> Path:
    return Path(root) / "results" / "phase7" / "panel" / f"b_{risk}.json"


def read_descriptor(risk: str, inp: Inputs, root: Path = REPO) -> dict:
    """The B artifact on disk, or the one ``build`` would write.  It must be what the freeze says, byte for key."""
    p = descriptor_path(risk, inp, root)
    want = b_artifact(risk, inp)
    if not p.is_file():
        return want
    got = json.loads(p.read_text())
    if got != want:
        raise ProspectiveError(f"{rel(p)} differs from the dictionary frozen_choices.json implies (the capture seals that one)")
    return got


def arm_artifacts(risk: str, inp: Inputs, root: Path = REPO) -> dict:
    """{"A0": repo-relative artifact, "B": repo-relative descriptor}, with the A0 hash cross-checked against the freeze."""
    fz = inp.frozen
    a0 = fz["models"][risk]["A0"]
    name = {"wind": "wind_A0", "fog": "fog_L1_S2024"}[risk]
    if pcell.artifact_hash(a0, root) != fz["inference_sha256"]["A0"][name]:
        raise ProspectiveError(f"{a0}: its hash differs from the one frozen_choices.json pins")
    return {"A0": a0, "B": rel(descriptor_path(risk, inp, root))}


# --------------------------------------------------------------------------- what was measured
def measured(risk: str, icao: str, event: str, inp: Inputs) -> tuple[dict, dict]:
    if event not in EVENT_TEXT:
        raise ProspectiveError(f"{icao} {risk}: event {event!r} has no declared description; add it to EVENT_TEXT")
    leads = inp.frozen["population"]["wind"]["leads_h"]
    rng = (f"plazos de +{min(leads)} a +{max(leads)} h", f"leads +{min(leads)} to +{max(leads)} h")
    caveat = (CAVEAT_BACKWARDS if event.startswith("aip_") else CAVEAT_LVP if event.startswith("LVP")
              else CAVEAT_GUST if event == "E3" else None)
    es = {"truth_place": f"METAR, {icao}", "event": EVENT_TEXT[event][0], "range": rng[0]}
    en = {"truth_place": f"METAR, {icao}", "event": EVENT_TEXT[event][1], "range": rng[1]}
    if caveat:
        es["caveat"], en["caveat"] = caveat
    return es, en


def fog_event(inp: Inputs) -> str:
    pop = inp.frozen["population"]["fog"]
    return f"{pop['events'][0].split()[0]}_N{pop['nights'][0]}"


def lemd_lemg_event(risk: str, icao: str, inp: Inputs) -> str:
    """The fog event of the two airports of the early phases: V800 of night N1, like the other 10 airports and like what the
    capture seals (decision of the coordinator, 2026-12-02).  The LVP evidence of phase 3 at LEMD (the primary of that phase) is not
    a cell any more: its rows stay in ``evidence.json`` (``fog_lemd_lemg``) as history for the Verification tab."""
    if risk != "fog":
        raise ProspectiveError("only the fog of LEMD and LEMG has a cell derived here")
    return fog_event(inp)


# --------------------------------------------------------------------------- LEMD and LEMG: evidence of the procedure (C0)
def interval_verdict(lo: float, hi: float) -> str:
    """The reading of a skill interval, mechanical: wholly above 0 «demostrada», wholly below «peor», else «no demostrada»."""
    return "demostrada" if lo > 0 else ("peor" if hi < 0 else "no demostrada")


def phase2_b_artifact(inp: Inputs) -> dict | None:
    """The artifact of the phase-2 delivered models the capture pinned (``prospective_extra_freeze.json``): the same dictionary
    whose hash the capture seals as arm B of LEMD and LEMG.  None while the capture has not pinned it («pendiente de captura»)."""
    rec = inp.extra
    if rec is None:
        return None
    if rec.get("frozen_choices_sha256") != inp.test_summary["frozen_sha256"]:
        raise ProspectiveError("prospective_extra_freeze.json names another freeze than the surface one")
    d = {"arm": "B", "sites": list(rec["sites"]), "files": rec["wind"]["B"]["files"]}
    if inference_hash(d) != rec["wind"]["B"]["inference_sha256"]:
        raise ProspectiveError("the phase-2 artifact does not hash to the arm B the capture pinned")
    d["inference_sha256"] = rec["wind"]["B"]["inference_sha256"]
    return d


def phase2_path(root: Path = REPO) -> Path:
    return Path(root) / "results" / "phase7" / "panel" / "b_phase2_wind.json"


def read_phase2(inp: Inputs, root: Path = REPO) -> dict | None:
    d = phase2_b_artifact(inp)
    p = phase2_path(root)
    if d is not None and p.is_file() and json.loads(p.read_text()) != d:
        raise ProspectiveError(f"{rel(p)} differs from what the capture pinned")
    return d


def _phase_date(summary: dict) -> str:
    t = summary.get("generated") or summary.get("frozen_choices", {}).get("made_utc")
    return str(t)[:10]


def _proc_row(inp: Inputs, hz: str, icao: str, event: str, contrast: str, h: str, *, phase: int, years: str, n: int, n_events: int,
              est: float, lo: float, hi: float, figs: list, opened: str, link: str) -> dict:
    return {
        "inference_sha256": h, "provider_version": provider_version(), "event": event, "scope": icao, "kind": pcell.PROCEDURE_KIND,
        "sealed": False, "contrast": contrast, "verdict": interval_verdict(lo, hi), "opened": opened, "n_cases": int(n),
        "n_events": int(n_events), "link": link, "phase": phase, "years": years,
        "fits": "rolling fits of the same procedure, not the served hash", "figures": [f for f in figs if f],
    }


def wind_lemd_lemg(inp: Inputs, b_hash: str) -> tuple[list, list]:
    """Evidence of the delivered phase-2 model (E3, ifs_gefs, the level the validation chose) at LEMD and LEMG: BSS against C
    (``scores.csv``) and against L0 (``sensitivity_coverage.csv``), each with its interval."""
    s2, opened = inp.phases[2], _phase_date(inp.phases[2])
    rows = []
    mk = seals.make_figure
    for icao in LEMD_LEMG:
        level = s2["best_level_validation"]["ifs_gefs"][icao]["E3"]
        sc = _one(inp.scores2[(inp.scores2["config"] == "ifs_gefs") & (inp.scores2["site"] == icao) & (inp.scores2["product"] == "E3")
                              & (inp.scores2["metric"] == "BS") & (inp.scores2["block"] == "all") & (inp.scores2["level"] == level)],
                  f"phase 2 scores {icao} E3 {level}")
        rk = f"ifs_gefs.{icao}.E3.BS.all.{level}"
        fig = lambda n, c, v=sc: mk(n, _num(v[c]), "scores.csv", rk, c, "results/phase2")  # noqa: E731
        rows.append(_proc_row(inp, "wind", icao, "E3", "B-C", b_hash, phase=2, years="2022-2026", n=sc["n"], n_events=sc["n_events"],
                              link=f"results/phase2/scores.csv#{rk}", est=sc["skill_clim"], lo=sc["skill_clim_lo"], hi=sc["skill_clim_hi"], opened=opened, figs=[
                                  fig("bss", "skill_clim"), fig("bss_lo", "skill_clim_lo"), fig("bss_hi", "skill_clim_hi"),
                                  fig("n_cases", "n"), fig("n_events", "n_events")]))
        sv = _one(inp.sens2[(inp.sens2["config"] == "ifs_gefs") & (inp.sens2["site"] == icao) & (inp.sens2["level"] == level)
                            & (inp.sens2["years"] == "2022-2026")], f"phase 2 sensitivity {icao} {level}")
        rk2 = f"ifs_gefs.{icao}.2022-2026.{level}"
        fig2 = lambda n, c, v=sv: mk(n, _num(v[c]), "sensitivity_coverage.csv", rk2, c, "results/phase2")  # noqa: E731
        rows.append(_proc_row(inp, "wind", icao, "E3", "B-L0", b_hash, phase=2, years="2022-2026", n=sv["n"], n_events=sv["n_events"],
                              link=f"results/phase2/sensitivity_coverage.csv#{rk2}", est=sv["bss_l0"], lo=sv["bss_l0_lo"], hi=sv["bss_l0_hi"], opened=opened, figs=[
                                  fig2("bss", "bss_l0"), fig2("bss_lo", "bss_l0_lo"), fig2("bss_hi", "bss_l0_hi")]))
    return rows, []


def fog_lemd_lemg(inp: Inputs, a0_hash: str) -> list:
    """Evidence of L1 of phase 3 at LEMD (the primary: LVP, night N1, October-March) and LEMG (V800, night N1, all year):
    BSS against C from ``metrics.csv``.  The test of phase 3 fitted L1 season by season: it is the procedure, not this fit."""
    s3 = inp.phases[3]
    seasons = inp.season3["season"]
    years = f"{int(seasons.min())}-{int(seasons.max())}"
    opened = _phase_date(s3)
    scopes = {"LEMD": ("PRIMARY LEMD lvp N1 morning Oct-Mar", "LVP_N1"), "LEMG": ("LEMG v800 all-year", "V800_N1")}
    rows = []
    m = inp.metrics3
    for icao, (scope, event) in scopes.items():
        r = _one(m[(m["scope"] == scope) & (m["system"] == "L1") & (m["mode"] == "final") & m["experiment"].isna()], f"phase 3 {scope}")
        rk = f"{scope}|L1|final"
        fig = lambda n, c, v=r: seals.make_figure(n, _num(v[c]), "metrics.csv", rk, c, "results/phase3")  # noqa: E731
        row = _proc_row(inp, "fog", icao, event, "A0-C", a0_hash, phase=3, years=years, n=r["n"], n_events=r["n_events"],
                        link=f"results/phase3/metrics.csv#{rk}", est=r["bss_C"], lo=r["bss_C_lo"], hi=r["bss_C_hi"], opened=opened, figs=[
                            fig("bss", "bss_C"), fig("bss_lo", "bss_C_lo"), fig("bss_hi", "bss_C_hi"), fig("n_cases", "n"),
                            fig("n_events", "n_events")])
        if icao == "LEMD" and s3.get("verdict") == "success" and row["verdict"] != "demostrada":
            raise ProspectiveError("phase 3 declares «success» for the LEMD primary but its interval does not exclude 0")
        rows.append(row)
    return rows


# --------------------------------------------------------------------------- the build
def provider_version() -> dict:
    from awr.sources.dynamical import MODELS
    return {m: f"{MODELS[m].collection}@{PROVIDER_VERSION_UNKNOWN}" for m in ("ifs", "gefs")}


def _figures(inp: Inputs, hazard: str, icao: str, contrast: str, served_row: pd.Series) -> list[dict]:
    cid = f"seal.{hazard}.{icao}.{contrast}"
    crow = _one(inp.contrasts[inp.contrasts["contrast_id"] == cid], cid)
    cell = _one(inp.cells[(inp.cells["hazard"] == hazard) & (inp.cells["icao"] == icao)
                          & inp.cells["subset"].map(lambda s: json.loads(s) == seals.HEADLINE_SUBSET[hazard])], f"cells {hazard} {icao}")
    mk = seals.make_figure
    out = []
    if bool(crow["defined"]):
        for name, col in (("estimate", "estimate"), ("ci_lo", "ci_lo"), ("ci_hi", "ci_hi"), ("p_holm", "p_adj")):
            out.append(mk(name, _num(crow[col]), "contrasts.csv", seals.row_key_contrast(cid), col))
    crk = seals.row_key_cells(hazard, icao, seals.HEADLINE_ROW_EVENT[hazard])
    out += [mk("n_cases", int(cell["n_cases"]), "cells.csv", crk, "n_cases"),
            mk("units_with", int(cell["units_with"]), "cells.csv", crk, "units_with"),
            mk("units_without", int(cell["units_without"]), "cells.csv", crk, "units_without")]
    if contrast == "B-A0" and bool(crow["defined"]):
        srk = seals.row_key_served(hazard, icao)
        out += [mk(n, _num(served_row[c]), "served.csv", srk, c) for n, c in
                (("bss_B", "bss_B"), ("bss_A0", "bss_A0"), ("skill_gap", "skill_gap"), ("margin", "margin"))]
    return [f for f in out if f]


def rule_serves(inp: Inputs, hazard: str, icao: str, srow: pd.Series) -> str:
    """Plan 8.5 recomputed from the contrasts: B is served only with B - C and B - A0 «demostrado» and a gap >= margin."""
    v = {c: _one(inp.contrasts[inp.contrasts["contrast_id"] == f"seal.{hazard}.{icao}.{c}"], f"{hazard} {icao} {c}")["verdict"]
         for c in CONTRASTS}
    ok = v["B-C"] == "demostrado" and v["B-A0"] == "demostrado" and float(srow["skill_gap"]) >= float(srow["margin"])
    if v["A0-C"] != srow["verdict_A0_C"]:
        raise ProspectiveError(f"{hazard} {icao}: served.csv reads A0 - C {srow['verdict_A0_C']!r}, contrasts.csv {v['A0-C']!r}")
    return "B" if ok else "A0"


def build_files(inp: Inputs, root: Path = REPO) -> dict:
    """All the derived files, as objects (no I/O besides reading the descriptors)."""
    fz = inp.frozen
    opened = inp.opened["opened_utc"][:10]
    if inp.opened.get("status") != "completed":
        raise ProspectiveError("the closed test is not 'completed' in test_opened.json")
    eff = fz["choices"]["effective_event_E4"]
    margin = float(fz["serve_margin"])
    arts = {r: arm_artifacts(r, inp, root) for r in ("wind", "fog")}
    desc = {r: read_descriptor(r, inp, root) for r in ("wind", "fog")}
    hashes = {r: {"A0": pcell.artifact_hash(arts[r]["A0"], root), "B": desc[r]["inference_sha256"]} for r in arts}
    served_cells, evidence = [], []
    posthoc = seals.load_posthoc(root / INPUTS["posthoc"])
    seals.check_posthoc(posthoc, inp.served)

    for _, srow in inp.served.iterrows():
        hz, ic = srow["hazard"], srow["icao"]
        event = eff[ic] if hz == "wind" else fog_event(inp)
        if rule_serves(inp, hz, ic, srow) != srow["served"]:
            raise ProspectiveError(f"{hz} {ic}: served.csv serves {srow['served']} but the rule of plan 8.5 gives otherwise")
        if abs(float(srow["margin"]) - margin) > 1e-12:
            raise ProspectiveError(f"{hz} {ic}: the margin of served.csv differs from serve_margin of the freeze")
        verd = {}
        for c in CONTRASTS:
            crow = _one(inp.contrasts[inp.contrasts["contrast_id"] == f"seal.{hz}.{ic}.{c}"], f"{hz} {ic} {c}")
            verd[c] = seals.normalize_verdict(crow["verdict"])
            cell = _one(inp.cells[(inp.cells["hazard"] == hz) & (inp.cells["icao"] == ic)
                                  & inp.cells["subset"].map(lambda s: json.loads(s) == seals.HEADLINE_SUBSET[hz])], f"cells {hz} {ic}")
            arm = c.split("-")[0]
            e = {
                "inference_sha256": hashes[hz][arm], "provider_version": provider_version(), "event": event, "scope": ic,
                "kind": "closed_test", "sealed": True, "contrast": c, "verdict": verd[c], "opened": opened,
                "n_cases": int(cell["n_cases"]), "n_events": int(cell["units_with"]), "n_without": int(cell["units_without"]),
                "link": f"results/phase7/test/contrasts.csv#seal.{hz}.{ic}.{c}", "figures": _figures(inp, hz, ic, c, srow),
            }
            if c == "B-A0":
                e["margin_ok"] = bool(float(srow["skill_gap"]) >= margin)
            evidence.append(e)
        es, en = measured(hz, ic, event, inp)
        cand = None
        if srow["candidate"] == "B":
            cand = {"arm": "B", "artifact": arts[hz]["B"], "test": verd["B-C"]}
        served_cells.append({
            "zone": ic, "risk": hz, "scope": ic, "event": event, "provider_version": provider_version(),
            "served": {"arm": srow["served"], "artifact": arts[hz][srow["served"]]}, "candidate": cand, "arms": arts[hz],
            "measured": es, "measured_en": en,
        })
    p2 = read_phase2(inp, root)
    if p2 is not None:  # wind of LEMD and LEMG: the phase-2 delivered models, shown with the seal their procedure earns
        arts_w = {"A0": arts["wind"]["A0"], "B": rel(phase2_path(root))}
        wrows, _ = wind_lemd_lemg(inp, p2["inference_sha256"])
        evidence += wrows
        for ic in LEMD_LEMG:
            es, en = measured("wind", ic, "E3", inp)
            served_cells.append({
                "zone": ic, "risk": "wind", "scope": ic, "event": "E3", "provider_version": provider_version(),
                "served": {"arm": "B", "artifact": arts_w["B"]}, "served_by": pcell.DELIVERED, "candidate": None, "arms": arts_w,
                "measured": es, "measured_en": en,
            })
    frows = fog_lemd_lemg(inp, hashes["fog"]["A0"])
    evidence += frows
    for ic in LEMD_LEMG:  # fog: L1 of phase 3 (= A0 of fog) served, B a candidate with no test
        event = lemd_lemg_event("fog", ic, inp)
        es, en = measured("fog", ic, event, inp)
        served_cells.append({
            "zone": ic, "risk": "fog", "scope": ic, "event": event, "provider_version": provider_version(),
            "served": {"arm": "A0", "artifact": arts["fog"]["A0"]},
            "candidate": {"arm": "B", "artifact": arts["fog"]["B"], "test": None}, "arms": arts["fog"],
            "measured": es, "measured_en": en,
        })
    order = {a: i for i, a in enumerate(AIRPORTS)}
    served_cells.sort(key=lambda c: (order[c["zone"]], RISK_ORDER[c["risk"]]))
    evidence.sort(key=lambda e: (order[e["scope"]], e["event"], CONTRAST_ORDER.index(e["contrast"]), e["inference_sha256"]))
    gen = {k: v for k, v in inp.sha.items()}
    served = {"schema": 1, "generated_from": gen, "cells": served_cells}
    ev = {"schema": 1, "generated_from": gen, "evidence": evidence}
    pending = build_pending(inp, served_cells, evidence, desc, root)
    switch = seals.model_switch_table(served, ev, posthoc, root)
    switch["generated_from"] = gen
    return {"served.json": served, "evidence.json": ev, "pending.json": pending, "switch.json": switch}


def build_pending(inp: Inputs, served_cells: list[dict], evidence: list[dict], desc: dict, root: Path) -> dict:
    """What the panel cannot seal yet: cells that have no sealed evidence of their served hash.  For the coordinator."""
    reg = []
    for n in range(1, 7):
        s = inp.phases[n]
        reg.append({"phase": n, "file": INPUTS[f"phase{n}"], "sha256": inp.sha[INPUTS[f"phase{n}"]],
                    "verdict": s.get("verdict"), "delivered_level": s.get("delivered_level")})
    reg_by = {r["phase"]: r for r in reg}
    no_cell = []
    for zone in ZONES:
        for risk, ph in ALTITUDE.items():
            no_cell.append({"cell": f"{zone}|{risk}", "reason": "no_served_artifact",
                            "needs": "an artifact with an inference hash for the product the panel paints (plan v7 11.1 D3 and 11.2) and its own evidence; "
                                     "the phase-4/5/6 hash is not the served one (plan v4 section 10)",
                            "closed_phase": ph, "phase_summary": reg_by[ph]["file"], "phase_verdict": reg_by[ph]["verdict"]})
    desc_fog = inp.frozen["population"]["fog"]["descriptive"]
    for ic in desc_fog:
        no_cell.append({"cell": f"{ic}|fog", "reason": "descriptive_training_airport",
                        "needs": "a decision on how the panel shows a fog training airport (frozen_choices.population.fog.descriptive); no figure is published for it"})
    if inp.extra is None:  # the capture has not pinned the phase-2 models yet: the cell waits, and ``build`` picks it up by itself
        for ic in LEMD_LEMG:
            no_cell.append({"cell": f"{ic}|wind", "reason": "pending_capture", "served_inference_sha256": "pendiente de captura",
                            "needs": "results/phase7/prospective_extra_freeze.json (the capture pins the phase-2 delivered models there); "
                                     "the cell then reads «procedimiento verificado» from results/phase2/scores.csv and sensitivity_coverage.csv",
                            "closed_phase": 2, "phase_summary": reg_by[2]["file"]})
    no_cell.sort(key=lambda c: c["cell"])
    with_ev = {(e["scope"], e["event"]) for e in evidence}
    no_evidence = [{"cell": f"{c['zone']}|{c['risk']}", "served_arm": c["served"]["arm"], "event": c["event"],
                    "needs": "evidence rows of the served hash; none exists in the result files"}
                   for c in served_cells if (c["scope"], c["event"]) not in with_ev]
    no_evidence.sort(key=lambda c: c["cell"])
    return {
        "schema": 1,
        "provider_version": {"value": provider_version(), "source": PROVIDER_VERSION_SOURCE,
                             "status": "dataset version «unknown» (coordinator, C0): the ids come from awr.sources.dynamical.MODELS; a dynamical.org version, if it exists, replaces it"},
        "no_cell": no_cell, "no_evidence": no_evidence,
        "descriptors": [{"file": rel(descriptor_path(r, inp, root)), "risk": r, "inference_sha256": d["inference_sha256"], "status": "mechanical; identical to the arm B the capture seals (plan v7 contract C0, 3.3)",
                         "members": d["members"]} for r, d in desc.items()],
        "phase_register": reg, "inputs": inp.sha,
    }


# --------------------------------------------------------------------------- I/O
def dump(obj) -> str:
    return pcell.dumps(obj)


def write_all(files: dict, desc: dict, out: Path = PANEL, root: Path = REPO) -> list[Path]:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for name, obj in files.items():
        p = out / name
        p.write_text(dump(obj))
        written.append(p)
    return written


def ensure_descriptors(inp: Inputs, root: Path = REPO) -> list[Path]:
    """Write the B artifacts (``results/phase7/panel/b_{wind,fog}.json``) where there are none (never overwrite one)."""
    done = []
    for risk in ("wind", "fog"):
        p = descriptor_path(risk, inp, root)
        if not p.is_file():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(dump(b_artifact(risk, inp)))
            done.append(p)
    p2 = phase2_b_artifact(inp)
    if p2 is not None and not phase2_path(root).is_file():
        phase2_path(root).write_text(dump(p2))
        done.append(phase2_path(root))
    return done


def writes_descriptors(out: Path) -> bool:
    """``build`` may create the B descriptors (derived files of ``results/phase7/panel``) only when it writes to that folder itself; with
    ``--out`` elsewhere nothing is written outside ``--out`` (a missing descriptor is derived in memory and ``build`` says so if it cannot go on)."""
    return Path(out).resolve() == PANEL.resolve()


def check_all(inp: Inputs, out: Path = PANEL, root: Path = REPO) -> None:
    files = build_files(inp, root)
    for name, obj in files.items():
        p = Path(out) / name
        if not p.is_file():
            raise ProspectiveError(f"{p}: missing; generate it with scripts/phase7_panel_inputs.py build")
        if p.read_text() != dump(obj):
            raise ProspectiveError(f"{p} differs from the generated file: edited by hand or stale")
    cells = Path(out) / "cells.json"
    if cells.is_file():
        pcell.check_cells(cells, Path(out) / "served.json", Path(out) / "evidence.json", root)
    pcell.build_from_files(Path(out) / "served.json", Path(out) / "evidence.json", root)  # the served rule of plan 8.5, in dry run


def build_seals_file(out: Path = PANEL, root: Path = REPO) -> dict:
    out = Path(out)
    cells = json.loads((out / "cells.json").read_text())
    evidence = json.loads((out / "evidence.json").read_text())
    posthoc = seals.load_posthoc(Path(root) / INPUTS["posthoc"])
    served = json.loads((out / "served.json").read_text())
    return seals.site_seals_file(cells, evidence, posthoc, served, Path(root))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["build", "check", "seals"])
    ap.add_argument("--out", type=Path, default=PANEL)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "seals":
            from awr.panel.schema import validate
            obj = validate("seals", build_seals_file(a.out))
            (a.out / "seals.json").write_text(dump(obj))
            print(f"{len(obj['cells'])} seals -> {a.out / 'seals.json'}")
            return 0
        inp = Inputs()
        if a.cmd == "check":
            check_all(inp, a.out)
            print(f"{a.out}: ok")
            return 0
        new = ensure_descriptors(inp) if writes_descriptors(a.out) else []  # an explicit --out elsewhere writes there and only there
        files = build_files(inp)
        write_all(files, {}, a.out)
        pcell.build_from_files(a.out / "served.json", a.out / "evidence.json")  # refuses a B served without its three conditions
        print(f"{len(files['served.json']['cells'])} cells, {len(files['evidence.json']['evidence'])} evidence rows, "
              f"{len(files['pending.json']['no_cell'])} without cell, {len(new)} descriptors written -> {a.out}")
        return 0
    except ProspectiveError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

"""Phase 8 evaluator: closed contrast inventory, minimum sample, blind counter, families and what is served.

Protocol sections 3.2, 12.2, 13 and 14.  Pure functions over case frames; nothing here reads data.

Where a function takes ``cases``, it is a frame or ``load(hazard) -> frame``: only one hazard (about five million
rows in the test) is held at a time.

A case frame has one row per case: ``hazard, icao, event, t0, lead, valid, state, night`` with ``event`` in
``wind, wind3h, v800, v1500``.  The blind counter gets ``o`` and boolean ``has_<series>`` columns and refuses any
probability column; the evaluator gets ``o`` and ``p_<series>`` and takes reportability from the counter.
``p_N`` holds the N* of the event of its row (N*V1500 on ``v1500`` rows, N*3h on ``wind3h`` rows).
"""
from __future__ import annotations

import hashlib
import json

import numpy as np
import pandas as pd

from awr import significance as sg
from awr.contrasts import bh, holm
from awr.custody import PHASE7_AIRPORTS, PROSPECTIVE_ONLY

HAZARDS = ("wind", "fog")
LEADS = tuple(range(1, 7))
HEADLINE = {"wind": "wind", "fog": "v800"}
CANARIES = ("GCLP", "GCTS", "GCXO")
FOG_EXCLUDED = "LEZL"
IFS_50R1 = "2026-05-12"
SERIES = ("N", "N_noL2", "N_sens", "C", "P", "D_B", "D_A0", "raw_B", "raw_A0")
MIN_UNITS, MIN_BLOCKS, MIN_WEEKS = 20, 30, 10
MARGIN_BSS = 0.02
ALPHA = 0.05
FAMILIES = {"principal": ("holm", 6), "seals_wind": ("holm", 36), "seals_fog": ("holm", 36), "secondary": ("bh", 53)}
RIVALS = ("D_B", "D_A0")
EXPOSURE_SENTENCE = (
    "test fuera de muestra y prerregistrado; sus etiquetas ya se habían visto agregadas a escala diaria; ningún "
    "modelo de nowcasting se ajustó ni se eligió con ellas; la confirmación ciega es la ventana prospectiva"
)
NOT_SERVED_LABEL = "the nowcast does not beat persistence here"
BLIND_COLUMNS = ("hazard", "icao", "event", "t0", "lead", "valid", "state", "night", "o",
                 *(f"has_{name}" for name in SERIES))
NA, NR = "no aplica", "n/r"


def _entry(cid, family, hazard, comparator, *, model="N", event=None, where=None, statistic="brier",
           sample="aggregated", na=None):
    return {"id": cid, "family": family, "hazard": hazard, "event": event or HEADLINE[hazard], "model": model,
            "comparator": comparator, "where": where or {}, "statistic": statistic, "sample": sample, "na": na}


def build_inventory() -> list[dict]:
    """The closed list of protocol 13.  ``comparator`` "rival" is the one fixed at G0 for H3 / H4."""
    out = []
    for number, comparator in ((1, "P"), (3, "rival"), (5, "C")):
        out += [_entry(f"H{number + i}", "principal", hazard, comparator) for i, hazard in enumerate(HAZARDS)]
    for hazard in HAZARDS:
        for icao in PHASE7_AIRPORTS:
            for comparator in ("C", "P", "D_B"):
                na = None
                if hazard == "fog" and icao == FOG_EXCLUDED:
                    na = "LEZL is descriptive in fog"
                elif comparator == "D_B" and icao in PROSPECTIVE_ONLY:
                    na = "D_B does not exist here"
                out.append(_entry(f"seal.{hazard}.{icao}.{comparator}", f"seals_{hazard}", hazard, comparator,
                                  where={"icao": icao}, sample="cell", na=na))

    def add(cid, hazard, comparator, **kwargs):
        out.append(_entry(cid, "secondary", hazard, comparator, **kwargs))

    for hazard in HAZARDS:
        for lead in LEADS:
            for comparator in ("P", "D_B"):
                add(f"S1.{hazard}.k{lead}.{comparator}", hazard, comparator, where={"lead": lead})
        add(f"S2.{hazard}", hazard, "N_noL2")
        for reference in ("P", "C"):
            add(f"S6.{hazard}.{reference}", hazard, reference, statistic="mean_bss", sample="airport_mean")
        add(f"S7.{hazard}.peninsula_baleares", hazard, "P", where={"group": "peninsula_baleares"})
        add(f"S7.{hazard}.canarias", hazard, "P", where={"group": "canarias"})
        add(f"S8.{hazard}.before", hazard, "D_B", where={"before": IFS_50R1})
        add(f"S8.{hazard}.after", hazard, "D_B", where={"from": IFS_50R1})
        for state in (0, 1):
            add(f"S10.{hazard}.state{state}", hazard, "P", where={"state": state})
        add(f"S11.{hazard}", hazard, "D_A0")
    for comparator in ("C", "P", "D_B"):
        na = "B predicts V800 only" if comparator == "D_B" else None
        add(f"S3.{comparator}", "fog", comparator, event="v1500", na=na)
    add("S4.night", "fog", "P", where={"night": True})
    add("S4.day", "fog", "P", where={"night": False})
    for comparator in ("raw_B", "raw_A0"):
        add(f"S5.{comparator}", "wind", comparator, event="wind3h")
    for comparator in ("P", "D_B"):
        add(f"S9.{comparator}", "fog", comparator, where={"without": "GCXO"})
    for family, (_, size) in FAMILIES.items():
        found = sum(c["family"] == family for c in out)
        if found != size:
            raise AssertionError(f"{family}: {found} contrasts, the family has {size}")
    return out


def inventory_sha256() -> str:
    return hashlib.sha256(json.dumps(build_inventory(), sort_keys=True).encode()).hexdigest()


def contrasts(rivals: dict) -> list[dict]:
    """The inventory with the rival of H3 / H4 of each hazard filled in."""
    if set(rivals) != set(HAZARDS) or any(r not in RIVALS for r in rivals.values()):
        raise ValueError(f"the rival of H3 / H4 must be D_B or D_A0 per hazard: {rivals}")
    return [{**c, "comparator": rivals[c["hazard"]]} if c["comparator"] == "rival" else c for c in build_inventory()]


def not_applicable(rungs: dict, pinned: dict, satellite: bool) -> dict[str, str]:
    """Contrasts that enter with p = 1 for reasons known at the freeze (protocol 8.4, 10.5, 11).

    ``rungs``: the rung of N* per hazard; ``pinned``: the model ids frozen per hazard.
    """
    out = {c["id"]: c["na"] for c in build_inventory() if c["na"]}
    for hazard, headline in (("wind", "H1"), ("fog", "H2")):
        if rungs[hazard] == "a":
            out[headline] = "N* is P"
            out[f"S2.{hazard}"] = "N* is P"
            if hazard == "wind":
                out.update({f"S5.{name}": "N* is P: no 3 h model" for name in ("raw_B", "raw_A0")})
        elif "N_noL2" not in pinned[hazard]:
            out[f"S2.{hazard}"] = "model not pinned"
        if not satellite:
            out[f"S2.{hazard}"] = "no satellite"
    if rungs["wind"] != "a" and "N_3h" not in pinned["wind"]:
        out.update({f"S5.{name}": "model not pinned" for name in ("raw_B", "raw_A0")})
    if "N_V1500" not in pinned["fog"]:
        for comparator in ("C", "P"):
            out.setdefault(f"S3.{comparator}", "model not pinned")
    return out


def eligible(frame: pd.DataFrame, contrast: dict) -> np.ndarray:
    """Cases of a contrast: population of protocol 13.1, its subset and the paired intersection of both arms."""
    mask = np.array(frame["hazard"].eq(contrast["hazard"]) & frame["event"].eq(contrast["event"]), dtype=bool)
    icao = frame["icao"]
    where = contrast["where"]
    if contrast["hazard"] == "fog" and where.get("icao") != FOG_EXCLUDED:
        mask &= np.asarray(icao != FOG_EXCLUDED)
    for key, value in where.items():
        if key == "icao":
            mask &= np.asarray(icao == value)
        elif key == "without":
            mask &= np.asarray(icao != value)
        elif key == "group":
            canary = np.asarray(icao.isin(CANARIES))
            mask &= canary if value == "canarias" else ~canary
        elif key in ("lead", "state", "night"):
            mask &= (frame[key] == value).to_numpy(bool)
        elif key in ("before", "from"):  # by t0, as every period of phase 8 (protocol 3.1)
            limit = pd.Timestamp(value, tz="UTC")
            mask &= (frame["t0"] < limit if key == "before" else frame["t0"] >= limit).to_numpy(bool)
        else:
            raise KeyError(f"unknown subset {key!r}")
    return mask


def sample_counts(cases: pd.DataFrame, hazard: str, anchor) -> dict:
    """Protocol 3.2 on labelled cases, by t_k.  Units are airport x day (fog: night 12-12 UTC) and airport x
    week, summed over airports; the seven-day blocks are common calendar blocks."""
    if not len(cases):
        return {"n_cases": 0, "units_with": 0, "units_without": 0, "blocks": 0, "weeks_with": 0,
                "weeks_without": 0, "reportable": False}
    valid = pd.DatetimeIndex(cases["valid"])
    day = (valid - pd.Timedelta(hours=12 if hazard == "fog" else 0)).normalize()
    week = sg.block_ids(valid, anchor, sg.BLOCK_DAYS)
    data = pd.DataFrame({"icao": cases["icao"].to_numpy(), "day": day, "week": week,
                         "o": cases["o"].to_numpy(float)})
    days = data.groupby(["icao", "day"])["o"].max()
    weeks = data.groupby(["icao", "week"])["o"].max()
    out = {"n_cases": int(len(data)), "units_with": int((days == 1).sum()), "units_without": int((days == 0).sum()),
           "blocks": int(data["week"].nunique()), "weeks_with": int((weeks == 1).sum()),
           "weeks_without": int((weeks == 0).sum())}
    out["reportable"] = bool(out["units_with"] >= MIN_UNITS and out["units_without"] >= MIN_UNITS
                             and out["blocks"] >= MIN_BLOCKS and out["weeks_with"] >= MIN_WEEKS
                             and out["weeks_without"] >= MIN_WEEKS)
    return out


def by_hazard(cases):
    """``load(hazard)`` from a frame or from a loader."""
    if callable(cases):
        return cases
    return lambda hazard: cases.loc[cases["hazard"] == hazard].reset_index(drop=True)


def blind_count(frame: pd.DataFrame, inventory: list[dict], anchor) -> pd.DataFrame:
    """The blind counter (protocol 14.3): labels, keys and which series exist; never a probability."""
    extra = sorted(set(frame.columns) - set(BLIND_COLUMNS))
    if extra:
        raise ValueError(f"the blind counter takes labels and keys only, not {extra}")
    rows = []
    for c in inventory:
        mask = eligible(frame, c) & frame[f"has_{c['model']}"].to_numpy(bool) & frame[
            f"has_{c['comparator']}"].to_numpy(bool)
        cases = frame.loc[mask]
        row = {"contrast_id": c["id"], "hazard": c["hazard"], **sample_counts(cases, c["hazard"], anchor)}
        row["units"] = ""
        if c["sample"] == "airport_mean":
            units = [icao for icao, group in cases.groupby("icao", sort=True, observed=True)
                     if sample_counts(group, c["hazard"], anchor)["reportable"]]
            row["units"], row["reportable"] = ",".join(units), bool(units)
        rows.append(row)
    return pd.DataFrame(rows)


def _contrast(boot: sg.BlockBootstrap, frame: pd.DataFrame, c: dict, count: pd.Series) -> sg.ContrastResult:
    model, comparator = frame[f"p_{c['model']}"].to_numpy(float), frame[f"p_{c['comparator']}"].to_numpy(float)
    mask = eligible(frame, c) & np.isfinite(model) & np.isfinite(comparator)
    if int(mask.sum()) != int(count["n_cases"]):
        raise ValueError(f"{c['id']}: the cases differ from those of the blind counter")
    if not count["reportable"]:
        return sg.undefined(NR, boot.block_days)
    o = frame["o"].to_numpy(float)
    if c["statistic"] == "mean_bss":
        units = {a: mask & (frame["icao"] == a).to_numpy() for a in count["units"].split(",")}
        return boot.mean_bss(units, o, model, comparator)
    return boot.brier_diff(model, comparator, o, mask)


def _reading(result: sg.ContrastResult, rejected: bool, sign: str) -> str:
    if result.reason.startswith(NA):
        return NA
    if not result.defined:
        return NR
    return sg.verdict(rejected, result.estimate, sign)


def evaluate(cases, counts: pd.DataFrame, inventory: list[dict], na: dict[str, str], anchor,
             n_boot: int = sg.N_BOOT) -> pd.DataFrame:
    """Every contrast with 7-day blocks (the reading) and 14-day blocks (the sensitivity note), corrected by
    family with fixed sizes."""
    counts = counts.set_index("contrast_id")
    load = by_hazard(cases)
    all_results: dict[int, dict] = {sg.BLOCK_DAYS: {}, sg.BLOCK_DAYS_SENSITIVITY: {}}
    for hazard in HAZARDS:
        part = load(hazard)
        for days, results in all_results.items():
            boot = sg.BlockBootstrap(part["t0"], anchor, days, n_boot, sg.SEED) if len(part) else None
            for c in (c for c in inventory if c["hazard"] == hazard):
                if c["id"] in na:
                    results[c["id"]] = sg.undefined(f"{NA}: {na[c['id']]}", days)
                elif boot is None:
                    results[c["id"]] = sg.undefined(NR, days)
                else:
                    results[c["id"]] = _contrast(boot, part, c, counts.loc[c["id"]])
        del part
    by_days: dict[int, tuple] = {}
    for days, results in all_results.items():
        corrected = {}
        for family, (method, size) in FAMILIES.items():
            ids = [c["id"] for c in inventory if c["family"] == family]
            if len(ids) != size:
                raise ValueError(f"{family}: {len(ids)} contrasts, the family has {size}")
            rejected, adjusted = (holm if method == "holm" else bh)([results[i].p for i in ids], ALPHA)
            corrected.update({i: (bool(r), float(a)) for i, r, a in zip(ids, rejected, adjusted)})
        by_days[days] = (results, corrected)

    rows = []
    for c in inventory:
        sign = "positive" if c["statistic"] == "mean_bss" else "negative"
        verdicts, row = {}, {}
        for days, (results, corrected) in by_days.items():
            result, (rejected, adjusted) = results[c["id"]], corrected[c["id"]]
            verdicts[days] = _reading(result, rejected, sign)
            if days == sg.BLOCK_DAYS:
                row = {"contrast_id": c["id"], "family": c["family"], "hazard": c["hazard"],
                       "icao": c["where"].get("icao", ""), "event": c["event"], "model": c["model"],
                       "comparator": c["comparator"], "statistic": c["statistic"], "sign": sign,
                       "estimate": result.estimate, "p": result.p, "p_adj": adjusted, "rejected": rejected,
                       "ci_lo": result.ci_lo, "ci_hi": result.ci_hi, "ci_label": "nominal, sin corregir",
                       "n_cases": int(counts.loc[c["id"], "n_cases"]), "reason": result.reason}
            else:
                row |= {"p_14d": result.p, "p_adj_14d": adjusted}
        seven, fourteen = verdicts[sg.BLOCK_DAYS], verdicts[sg.BLOCK_DAYS_SENSITIVITY]
        row |= {"verdict": seven, "verdict_14d": fourteen, "note": sg.block_sensitivity_note(seven, fourteen)}
        rows.append(row)
    return pd.DataFrame(rows)


def served(table: pd.DataFrame) -> pd.DataFrame:
    """Protocol 14.2: N* with its two seals (against P and against D_B), P only where N* - P is "peor"."""
    verdict = table.set_index("contrast_id")["verdict"]
    rows = []
    for hazard in HAZARDS:
        for icao in PHASE7_AIRPORTS:
            against_p, against_b = verdict[f"seal.{hazard}.{icao}.P"], verdict[f"seal.{hazard}.{icao}.D_B"]
            worse = against_p == "peor"
            rows.append({"hazard": hazard, "icao": icao, "served": "P" if worse else "N*",
                         "seal_vs_P": against_p, "seal_vs_D_B": against_b,
                         "label": NOT_SERVED_LABEL if worse else ""})
    return pd.DataFrame(rows)


def success(table: pd.DataFrame, cases, inventory: list[dict]) -> dict:
    """Protocol 14.1, per hazard, with the BSS of N* against P on the cases of H1 / H2."""
    verdict = table.set_index("contrast_id")["verdict"]
    by_id = {c["id"]: c for c in inventory}
    out = {}
    for hazard, headline, rival in (("wind", "H1", "H3"), ("fog", "H2", "H4")):
        c = by_id[headline]
        frame = by_hazard(cases)(hazard)
        part = frame.loc[eligible(frame, c) & frame["p_N"].notna().to_numpy() & frame["p_P"].notna().to_numpy()]
        reference = float(np.mean((part["p_P"] - part["o"]) ** 2)) if len(part) else np.nan
        model = float(np.mean((part["p_N"] - part["o"]) ** 2)) if len(part) else np.nan
        bss = 1 - model / reference if reference > 0 else np.nan
        shown, shown_rival = verdict[headline] == "demostrado", verdict[rival] == "demostrado"
        if shown and bss >= MARGIN_BSS:
            reading = "success"
        elif shown or (shown_rival and by_id[rival]["comparator"] == "D_B"):
            reading = "partial"
        else:
            reading = "negative"
        out[hazard] = {"reading": reading, "bss_vs_P": None if np.isnan(bss) else bss,
                       "against_P": verdict[headline], "against_rival": verdict[rival],
                       "rival": by_id[rival]["comparator"],
                       "rival_label": "earlier headline (A0)" if by_id[rival]["comparator"] == "D_A0" else ""}
    return out


def descriptives(cases) -> dict:
    """Coverage by hazard, event, lead and series; each airport's share of events and of the Brier of N*; and the
    Brier of the 2020-10 sensitivity refit beside N* on their common cases (descriptive only)."""
    load = by_hazard(cases)
    coverage, airports, sensitivity = [], [], {}
    for hazard in HAZARDS:
        frame = load(hazard)
        coverage += [
            {"hazard": hazard, "event": e, "lead": int(k), "cases": int(len(g)),
             **{name: int(g[f"p_{name}"].notna().sum()) for name in SERIES}}
            for (e, k), g in frame.groupby(["event", "lead"], sort=True, observed=True)
        ]
        main = frame.loc[frame["event"] == HEADLINE[hazard]]
        if hazard == "fog":
            main = main.loc[main["icao"] != FOG_EXCLUDED]
        error = (main["p_N"] - main["o"]) ** 2
        events, total = main["o"].sum(), error.sum()
        for icao, group in main.groupby("icao", sort=True, observed=True):
            airports.append({"hazard": hazard, "icao": icao, "events": int(group["o"].sum()),
                             "event_share": float(group["o"].sum() / events) if events else None,
                             "brier_share": float(error[group.index].sum() / total) if total else None})
        both = main.loc[main["p_N"].notna() & main["p_N_sens"].notna()]
        if len(both):
            sensitivity[hazard] = {"cases": int(len(both)),
                                   "brier_N": float(np.mean((both["p_N"] - both["o"]) ** 2)),
                                   "brier_2020_10": float(np.mean((both["p_N_sens"] - both["o"]) ** 2))}
    return {"coverage": coverage, "airports": airports, "sensitivity_2020_10": sensitivity}

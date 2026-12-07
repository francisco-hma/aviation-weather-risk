"""Phase 8 evaluator: closed contrast inventory, minimum sample, blind counter, families and what is served.

Protocol sections 3.2, 12.2, 13 and 14.  Pure functions over case frames; nothing here reads data.

Where a function takes ``cases``, it is a frame or ``load(hazard) -> frame or frames``: counts and Brier terms are
accumulated batch by batch (the opening gives one airport at a time), per unit and per bootstrap block.

The blind counter also takes the exclusion ``reason`` of each candidate key ("" for a case).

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
ABSENT = "absent"
ABSENT_LABEL = "fog at LEZL is descriptive and absent live: nothing is served"
BLIND_COLUMNS = ("hazard", "icao", "event", "t0", "lead", "valid", "state", "night", "o", "reason",
                 *(f"has_{name}" for name in (*SERIES, "TAF")),
                 "version")  # has_TAF and version (providers of the sealed evidence): only in the prospective window
NA, NR = "no aplica", "n/r"
DESCRIPTIVE = "descriptive"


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


def versions(t0: pd.Series) -> np.ndarray:
    """IFS cycle of each case, split as S8 splits it."""
    return np.where(np.asarray(t0 >= pd.Timestamp(IFS_50R1, tz="UTC")), "from_50r1", "before_50r1")


def _units(cases: pd.DataFrame, hazard: str, anchor) -> tuple[pd.Series, pd.Series]:
    """Largest label of each airport x day (fog: night 12-12 UTC) and airport x week, by t_k."""
    valid = pd.DatetimeIndex(cases["valid"])
    data = pd.DataFrame({
        "icao": np.asarray(cases["icao"], dtype=object),
        "day": (valid - pd.Timedelta(hours=12 if hazard == "fog" else 0)).normalize(),
        "week": sg.block_ids(valid, anchor, sg.BLOCK_DAYS), "o": cases["o"].to_numpy(float),
    })
    return data.groupby(["icao", "day"])["o"].max(), data.groupby(["icao", "week"])["o"].max()


def _summary(n_cases: int, days: pd.Series, weeks: pd.Series) -> dict:
    out = {"n_cases": int(n_cases), "units_with": int((days == 1).sum()), "units_without": int((days == 0).sum()),
           "blocks": int(weeks.index.get_level_values("week").nunique()) if len(weeks) else 0,
           "weeks_with": int((weeks == 1).sum()), "weeks_without": int((weeks == 0).sum())}
    out["reportable"] = bool(out["units_with"] >= MIN_UNITS and out["units_without"] >= MIN_UNITS
                             and out["blocks"] >= MIN_BLOCKS and out["weeks_with"] >= MIN_WEEKS
                             and out["weeks_without"] >= MIN_WEEKS)
    return out


def sample_counts(cases: pd.DataFrame, hazard: str, anchor) -> dict:
    """Protocol 3.2 on labelled cases, by t_k.  Units are airport x day (fog: night 12-12 UTC) and airport x
    week, summed over airports; the seven-day blocks are common calendar blocks."""
    if not len(cases):
        return _summary(0, pd.Series(dtype=float), pd.Series(dtype=float))
    return _summary(len(cases), *_units(cases, hazard, anchor))


def by_hazard(cases):
    """``load(hazard)`` from a frame or from a loader."""
    if callable(cases):
        return cases
    return lambda hazard: cases.loc[cases["hazard"] == hazard].reset_index(drop=True)


def batches(cases, hazard: str):
    """The cases of one hazard as one frame or as the frames of a loader."""
    part = by_hazard(cases)(hazard)
    yield from ([part] if isinstance(part, pd.DataFrame) else part)


class BlindCounter:
    """The blind counter (protocol 14.3): labels, keys, exclusion reasons and which series exist; never a
    probability.  Fed batch by batch."""

    def __init__(self, inventory: list[dict], anchor):
        self.inventory, self.anchor = inventory, anchor
        self.n = {c["id"]: 0 for c in inventory}
        self.days: dict[str, list] = {c["id"]: [] for c in inventory}
        self.weeks: dict[str, list] = {c["id"]: [] for c in inventory}
        self.paired: list[pd.DataFrame] = []
        self.excluded: list[pd.DataFrame] = []

    def add(self, batch: pd.DataFrame) -> None:
        extra = sorted(set(batch.columns) - set(BLIND_COLUMNS))
        if extra:
            raise ValueError(f"the blind counter takes labels and keys only, not {extra}")
        if "reason" in batch:
            out = batch["reason"].astype(str) != ""
            if out.any():
                keys = ["hazard", "event", "icao", "lead", "reason"]
                self.excluded.append(batch.loc[out, keys].astype({k: str for k in keys if k != "lead"})
                                     .value_counts().rename("n").reset_index())
            batch = batch.loc[~out]
        if not len(batch):
            return
        present = set(batch["hazard"].astype(str))
        version = batch["version"].to_numpy() if "version" in batch else versions(batch["t0"])
        for c in self.inventory:
            if c["hazard"] not in present:
                continue
            population = eligible(batch, c)
            if not population.any():
                continue
            model = batch[f"has_{c['model']}"].to_numpy(bool)
            comparator = batch[f"has_{c['comparator']}"].to_numpy(bool)
            mask = population & model & comparator
            self.paired.append(pd.DataFrame({
                "contrast_id": c["id"], "hazard": c["hazard"],
                "icao": np.asarray(batch["icao"], dtype=object)[population],
                "lead": batch["lead"].to_numpy()[population],
                "version": version[population], "n_cases": 1, "n_model": model[population].astype(int),
                "n_comparator": comparator[population].astype(int), "n_paired": mask[population].astype(int),
            }).groupby(["contrast_id", "hazard", "icao", "lead", "version"], as_index=False).sum())
            if mask.any():
                days, weeks = _units(batch.loc[mask], c["hazard"], self.anchor)
                self.n[c["id"]] += int(mask.sum())
                self.days[c["id"]].append(days)
                self.weeks[c["id"]].append(weeks)

    def _merged(self, parts: list) -> pd.Series:
        if not parts:
            return pd.Series(dtype=float)
        return pd.concat(parts).groupby(level=[0, 1]).max()

    def cells(self) -> pd.DataFrame:
        rows = []
        for c in self.inventory:
            days, weeks = self._merged(self.days[c["id"]]), self._merged(self.weeks[c["id"]])
            row = {"contrast_id": c["id"], "hazard": c["hazard"], **_summary(self.n[c["id"]], days, weeks),
                   "units": ""}
            if c["sample"] == "airport_mean":
                units = [] if not len(days) else [
                    icao for icao in sorted(set(days.index.get_level_values("icao")))
                    if _summary(0, days.loc[[icao]], weeks.loc[[icao]])["reportable"]]
                row["units"], row["reportable"] = ",".join(units), bool(units)
            rows.append(row)
        return pd.DataFrame(rows)

    def coverage(self) -> pd.DataFrame:
        """Paired coverage by contrast, airport, lead and version, and the totals over airports (``icao``
        "all"): which airports hold a contrast and how much (protocol 13.1 to 13.3)."""
        keys = ["contrast_id", "hazard", "icao", "lead", "version"]
        columns = [*keys, "n_cases", "n_model", "n_comparator", "n_paired"]
        if not self.paired:
            return pd.DataFrame(columns=columns)
        by_airport = pd.concat(self.paired, ignore_index=True).groupby(keys, as_index=False).sum()
        totals = by_airport.drop(columns="icao").groupby(
            [k for k in keys if k != "icao"], as_index=False).sum().assign(icao="all")
        return pd.concat([by_airport, totals], ignore_index=True)[columns]

    def exclusions(self) -> pd.DataFrame:
        """Candidate keys that are not cases, by reason, airport and lead (protocol 2.1)."""
        keys = ["hazard", "event", "icao", "lead", "reason"]
        if not self.excluded:
            return pd.DataFrame(columns=[*keys, "n"])
        return pd.concat(self.excluded, ignore_index=True).groupby(keys, as_index=False)["n"].sum()


def blind_count(cases, inventory: list[dict], anchor) -> pd.DataFrame:
    counter = BlindCounter(inventory, anchor)
    for hazard in HAZARDS:
        for batch in batches(cases, hazard):
            counter.add(batch)
    return counter.cells()


class Scorer:
    """Per-block sums of the Brier terms of every contrast, so that no more than one batch of cases is held."""

    DAYS = (sg.BLOCK_DAYS, sg.BLOCK_DAYS_SENSITIVITY)

    def __init__(self, inventory: list[dict], anchor):
        self.inventory, self.anchor = inventory, pd.Timestamp(anchor)
        self.population = {(h, d): set() for h in HAZARDS for d in self.DAYS}
        self.sums: dict[tuple, list] = {(c["id"], d): [] for c in inventory for d in self.DAYS}

    def add(self, batch: pd.DataFrame) -> None:
        if not len(batch):
            return
        hazards = np.asarray(batch["hazard"], dtype=object)
        blocks = {d: sg.block_ids(batch["t0"], self.anchor, d) for d in self.DAYS}
        present = set(hazards)
        for hazard in present:
            for d in self.DAYS:
                self.population[hazard, d].update(np.unique(blocks[d][hazards == hazard]).tolist())
        o = batch["o"].to_numpy(float)
        icao = np.asarray(batch["icao"], dtype=object)
        for c in self.inventory:
            if c["hazard"] not in present:
                continue
            model = batch[f"p_{c['model']}"].to_numpy(float)
            comparator = batch[f"p_{c['comparator']}"].to_numpy(float)
            mask = eligible(batch, c) & np.isfinite(model) & np.isfinite(comparator)
            if not mask.any():
                continue
            m, r = (model[mask] - o[mask]) ** 2, (comparator[mask] - o[mask]) ** 2
            for d in self.DAYS:  # the difference is summed per case: two identical arms give exactly 0
                self.sums[c["id"], d].append(pd.DataFrame(
                    {"icao": icao[mask], "block": blocks[d][mask], "n": 1.0, "d": m - r, "m": m, "r": r}
                ).groupby(["icao", "block"]).sum())

    def merged(self, cid: str, days: int) -> pd.DataFrame | None:
        parts = self.sums[cid, days]
        return pd.concat(parts).groupby(level=[0, 1]).sum() if parts else None

    def boot(self, hazard: str, days: int, n_boot: int) -> sg.BlockBootstrap | None:
        """The bootstrap over the blocks of every case of the hazard: one pseudo case per block, so the blocks and
        the weights are those of ``awr.significance`` over the cases themselves."""
        blocks = np.array(sorted(self.population[hazard, days]), dtype=np.int64)
        if not len(blocks):
            return None
        return sg.BlockBootstrap(self.anchor + pd.to_timedelta(blocks * days, unit="D"), self.anchor, days, n_boot,
                                 sg.SEED)


def score_cases(cases, inventory: list[dict], anchor, *others) -> Scorer:
    """One pass over the labelled cases; ``others`` are fed the same batches."""
    scorer = Scorer(inventory, anchor)
    for hazard in HAZARDS:
        for batch in batches(cases, hazard):
            scorer.add(batch)
            for other in others:
                other.add(batch)
    return scorer


def _per_block(boot: sg.BlockBootstrap, sums: pd.DataFrame, column: str) -> np.ndarray:
    out = np.zeros(boot.nb)
    np.add.at(out, np.searchsorted(boot.uniq, sums.index.get_level_values("block")), sums[column].to_numpy(float))
    return out


def _contrast(boot: sg.BlockBootstrap, sums: pd.DataFrame | None, c: dict, count: pd.Series) -> sg.ContrastResult:
    """``brier_diff`` and ``mean_bss`` of ``awr.significance``, from the per-block sums."""
    n = 0 if sums is None else int(sums["n"].sum())
    if n != int(count["n_cases"]):
        raise ValueError(f"{c['id']}: the cases differ from those of the blind counter")
    days = boot.block_days
    if not count["reportable"]:
        return sg.undefined(NR, days)
    if c["statistic"] != "mean_bss":
        sd, sn = _per_block(boot, sums, "d"), _per_block(boot, sums, "n")
        draws = boot._ratio(boot.resample(sd), boot.resample(sn))
        return sg.summarize(draws, float(sd.sum() / sn.sum()), days, n_cases=n)
    units = count["units"].split(",")
    draws, point, used = np.zeros(boot.n_boot), [], 0
    for unit in units:
        mine = sums.loc[[unit]]
        sn, sm, sr = (_per_block(boot, mine, column) for column in ("n", "m", "r"))
        n_rs = boot.resample(sn)
        m_rs, r_rs = boot._ratio(boot.resample(sm), n_rs), boot._ratio(boot.resample(sr), n_rs)
        with np.errstate(invalid="ignore", divide="ignore"):
            draws += np.where((n_rs > 0) & (r_rs > 0), 1.0 - m_rs / r_rs, np.nan)
        point.append(1.0 - sm.sum() / sr.sum() if sr.sum() > 0 else np.nan)
        used += int(sn.sum())
    return sg.summarize(draws / len(units), float(np.mean(point)), days, n_cases=used, units=units)


def _reading(result: sg.ContrastResult, rejected: bool, sign: str) -> str:
    if result.reason.startswith(NA):
        return NA
    if not result.defined:
        return NR
    return sg.verdict(rejected, result.estimate, sign)


def evaluate(cases, counts: pd.DataFrame, inventory: list[dict], na: dict[str, str], anchor,
             n_boot: int = sg.N_BOOT, families: dict = FAMILIES, descriptive=frozenset()) -> pd.DataFrame:
    """Every contrast with 7-day blocks (the reading) and 14-day blocks (the sensitivity note), corrected by
    family with fixed sizes.  ``cases`` may be a :class:`Scorer` already fed.

    A contrast in ``descriptive``, or of a family not in ``families``, keeps its estimate and nominal interval, is
    never rejected (inside a family it enters with p = 1) and reads "descriptive"."""
    counts = counts.set_index("contrast_id")
    scorer = cases if isinstance(cases, Scorer) else score_cases(cases, inventory, anchor)
    all_results: dict[int, dict] = {days: {} for days in Scorer.DAYS}
    for days, results in all_results.items():
        boots = {hazard: scorer.boot(hazard, days, n_boot) for hazard in HAZARDS}
        for c in inventory:
            if c["id"] in na:
                results[c["id"]] = sg.undefined(f"{NA}: {na[c['id']]}", days)
            elif boots[c["hazard"]] is None:
                results[c["id"]] = sg.undefined(NR, days)
            else:
                results[c["id"]] = _contrast(boots[c["hazard"]], scorer.merged(c["id"], days), c,
                                             counts.loc[c["id"]])
    by_days: dict[int, tuple] = {}
    for days, results in all_results.items():
        corrected = {c["id"]: (False, np.nan) for c in inventory}
        for family, (method, size) in families.items():
            ids = [c["id"] for c in inventory if c["family"] == family]
            if len(ids) != size:
                raise ValueError(f"{family}: {len(ids)} contrasts, the family has {size}")
            p = [1.0 if i in descriptive else results[i].p for i in ids]
            rejected, adjusted = (holm if method == "holm" else bh)(p, ALPHA)
            corrected.update({i: (bool(r), np.nan if i in descriptive else float(a))
                              for i, r, a in zip(ids, rejected, adjusted)})
        by_days[days] = (results, corrected)

    rows = []
    for c in inventory:
        sums = scorer.merged(c["id"], sg.BLOCK_DAYS)
        brier = (np.nan, np.nan) if sums is None else (sums["m"].sum() / sums["n"].sum(),
                                                       sums["r"].sum() / sums["n"].sum())
        sign = "positive" if c["statistic"] == "mean_bss" else "negative"
        verdicts, row = {}, {}
        for days, (results, corrected) in by_days.items():
            result, (rejected, adjusted) = results[c["id"]], corrected[c["id"]]
            verdicts[days] = _reading(result, rejected, sign)
            if (c["id"] in descriptive or c["family"] not in families) and verdicts[days] not in (NA, NR):
                verdicts[days] = DESCRIPTIVE
            if days == sg.BLOCK_DAYS:
                row = {"contrast_id": c["id"], "family": c["family"], "hazard": c["hazard"],
                       "icao": c["where"].get("icao", ""), "event": c["event"], "model": c["model"],
                       "comparator": c["comparator"], "statistic": c["statistic"], "sign": sign,
                       "estimate": result.estimate, "p": result.p, "p_adj": adjusted, "rejected": rejected,
                       "ci_lo": result.ci_lo, "ci_hi": result.ci_hi, "ci_label": "nominal, sin corregir",
                       "n_cases": int(counts.loc[c["id"], "n_cases"]), "reason": result.reason,
                       "brier_model": float(brier[0]), "brier_comparator": float(brier[1])}
            else:
                row |= {"p_14d": result.p, "p_adj_14d": adjusted}
        seven, fourteen = verdicts[sg.BLOCK_DAYS], verdicts[sg.BLOCK_DAYS_SENSITIVITY]
        row |= {"verdict": seven, "verdict_14d": fourteen, "note": sg.block_sensitivity_note(seven, fourteen)}
        rows.append(row)
    return pd.DataFrame(rows)


def served(table: pd.DataFrame) -> pd.DataFrame:
    """Protocol 14.2: N* with its two seals (against P and against D_B), P only where N* - P is "peor".  Fog at
    LEZL is absent whatever the table says (protocol 6.2): neither N* nor P."""
    verdict = table.set_index("contrast_id")["verdict"]
    rows = []
    for hazard in HAZARDS:
        for icao in PHASE7_AIRPORTS:
            if hazard == "fog" and icao == FOG_EXCLUDED:
                rows.append({"hazard": hazard, "icao": icao, "served": ABSENT, "seal_vs_P": NA, "seal_vs_D_B": NA,
                             "label": ABSENT_LABEL})
                continue
            against_p, against_b = verdict[f"seal.{hazard}.{icao}.P"], verdict[f"seal.{hazard}.{icao}.D_B"]
            worse = against_p == "peor"
            rows.append({"hazard": hazard, "icao": icao, "served": "P" if worse else "N*",
                         "seal_vs_P": against_p, "seal_vs_D_B": against_b,
                         "label": NOT_SERVED_LABEL if worse else ""})
    return pd.DataFrame(rows)


def success(table: pd.DataFrame, inventory: list[dict]) -> dict:
    """Protocol 14.1, per hazard, with the BSS of N* against P on the cases of H1 / H2."""
    rows = table.set_index("contrast_id")
    verdict = rows["verdict"]
    by_id = {c["id"]: c for c in inventory}
    out = {}
    for hazard, headline, rival in (("wind", "H1", "H3"), ("fog", "H2", "H4")):
        reference, model = rows.loc[headline, "brier_comparator"], rows.loc[headline, "brier_model"]
        bss = float(1 - model / reference) if reference > 0 else np.nan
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

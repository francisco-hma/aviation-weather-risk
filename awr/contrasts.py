"""Phase 7, block M4: the closed inventory of contrasts and their families (plan v4, sections 6.2 and 8.3), as
versioned data (``awr/data/phase7_contrasts.json``, built by :func:`build_inventory`) plus the function that
applies the corrections.

* Confirmatory families of the closed 2025+ test, Holm at 5 % per family: the principal family (4), the wind
  seals (10 airports x {A0 - C, B - C, B - A0} = 30) and the fog seals (9 x 3 = 27).
* Development filter of section 6.2, BH at q = 0.05 with a FIXED size: 20 in wind and 18 in fog
  (airports x {L, S}).  A development filter, not an inference.
* Secondary contrasts, BH at q = 0.05 in ONE family, closed list S1-S8 (72).  Anything else is descriptive and
  gets no p-value.

Every family has a fixed size: a contrast that is not eligible, not defined or not computed enters with
``p = 1``; a p-value whose id is not in the inventory is refused.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from pathlib import Path

import numpy as np
import pandas as pd

from awr.custody import NEW_AIRPORTS

INVENTORY_PATH = Path(__file__).resolve().parent / "data" / "phase7_contrasts.json"
INVENTORY_VERSION = 1
ALPHA = 0.05
WIND_AIRPORTS = tuple(NEW_AIRPORTS)  # the ten airports of the wind test
FOG_AIRPORTS = tuple(a for a in NEW_AIRPORTS if a != "LEZL")  # the nine of the fog test (LEZL: descriptive)
HAZARD_AIRPORTS = {"wind": WIND_AIRPORTS, "fog": FOG_AIRPORTS}
DEFAULT_SUBSET = {"wind": {"event": "main"}, "fog": {"event": "V800", "night": 1}}
CYCLE_50R1 = "2026-05-12"  # IFS cycle 50r1 (S7)

CONFIRMATORY = ("principal", "seals_wind", "seals_fog")
FILTER = ("filter_wind", "filter_fog")
SECONDARY = ("secondary",)


def _c(cid, family, hazard, statistic, model, comparator, scope="mean", icao=None, ref=None, subset=None,
       note=""):
    sign = "negative" if statistic == "brier_diff" else "positive"
    sub = dict(DEFAULT_SUBSET[hazard])
    sub.update(subset or {})
    return {"id": cid, "family": family, "hazard": hazard, "scope": scope, "icao": icao,
            "statistic": statistic, "model": model, "comparator": comparator, "ref": ref, "sign": sign,
            "subset": sub, "note": note}


def _mean(cid, family, hazard, model, comparator, subset=None, note=""):
    """A mean-over-airports contrast: X - C is the mean BSS of X vs C; X - Y the mean of BSS(X) - BSS(Y)."""
    if comparator == "C":
        return _c(cid, family, hazard, "mean_bss", model, "C", ref="C", subset=subset, note=note)
    return _c(cid, family, hazard, "mean_dbss", model, comparator, ref="C", subset=subset, note=note)


def _airport(cid, family, hazard, icao, model, comparator, subset=None, note=""):
    return _c(cid, family, hazard, "brier_diff", model, comparator, scope="airport", icao=icao, subset=subset,
              note=note)


def build_inventory() -> dict:
    """The closed inventory (plan v4, 6.2 and 8.3).  Deterministic: the versioned JSON must equal it."""
    C: list[dict] = []
    # principal: transfer (A0 vs C) and improvement (BSS of B minus BSS of A0), mean over airports
    for hz in ("wind", "fog"):
        C.append(_mean(f"principal.{hz}.transfer", "principal", hz, "A0", "C"))
        C.append(_mean(f"principal.{hz}.improvement", "principal", hz, "B", "A0"))
    for hz, fam in (("wind", "seals_wind"), ("fog", "seals_fog")):
        for a in HAZARD_AIRPORTS[hz]:
            for m, c in (("A0", "C"), ("B", "C"), ("B", "A0")):
                C.append(_airport(f"seal.{hz}.{a}.{m}-{c}", fam, hz, a, m, c))
    for hz, fam in (("wind", "filter_wind"), ("fog", "filter_fog")):
        for a in HAZARD_AIRPORTS[hz]:
            for alt in ("L", "S"):
                C.append(_airport(f"filter.{hz}.{a}.{alt}", fam, hz, a, alt, "G",
                                  note="2023-2024 validation cases; development filter, not an inference"))
    f = "secondary"
    for hz in ("wind", "fog"):  # S1: 38
        for a in HAZARD_AIRPORTS[hz]:
            for m in ("A0", "B"):
                C.append(_airport(f"S1.{hz}.{a}.{m}-P", f, hz, a, m, "P"))
    C.append(_mean("S2.fog.A1-A0", f, "fog", "A1", "A0"))  # S2: 2
    C.append(_mean("S2.fog.B-A1", f, "fog", "B", "A1", note="p = 1 if B is N1 (= A1)"))
    for hz in ("wind", "fog"):  # S3: 2
        C.append(_mean(f"S3.{hz}.STAR-A0", f, hz, "STAR", "A0", note="p = 1 if B is the star"))
    C += [  # S4: 4
        _mean("S4.wind.A0nocorr-C", f, "wind", "A0_nocorr", "C"),
        _mean("S4.wind.B-A0nocorr", f, "wind", "B", "A0_nocorr"),
        _mean("S4.fog.XI4hgb-C", f, "fog", "XI4hgb", "C"),
        _mean("S4.fog.B-XI4hgb", f, "fog", "B", "XI4hgb", note="does not decide what is served (8.5)"),
    ]
    for ev in ("common_20_10", "common_15_10"):  # S5: 4
        for m, c in (("A0", "C"), ("B", "A0")):
            C.append(_mean(f"S5.wind.{ev}.{m}-{c}", f, "wind", m, c, subset={"event": ev}))
    for name, lo, hi in (("09_24", 6, 24), ("24_48", 24, 48), ("48_72", 48, 72)):  # S6: 6 + 2; leads in (lo, hi]
        for m, c in (("A0", "C"), ("B", "A0")):
            C.append(_mean(f"S6.wind.lead{name}.{m}-{c}", f, "wind", m, c, subset={"lead_h": [lo, hi]}))
    for m, c in (("A0", "C"), ("B", "A0")):
        C.append(_mean(f"S6.fog.night2.{m}-{c}", f, "fog", m, c, subset={"night": 2}))
    for hz in ("wind", "fog"):  # S7: 8
        for side, key in (("before", "init_before"), ("from", "init_from")):
            for m, c in (("A0", "C"), ("B", "A0")):
                C.append(_mean(f"S7.{hz}.{side}_{CYCLE_50R1}.{m}-{c}", f, hz, m, c, subset={key: CYCLE_50R1}))
    oct_mar = [10, 11, 12, 1, 2, 3]
    for ev in ("V1500", "V800"):  # S8: 4 + 2
        for m, c in (("A0", "C"), ("B", "A0")):
            C.append(_mean(f"S8.fog.{ev}_oct_mar.{m}-{c}", f, "fog", m, c, subset={"event": ev, "months": oct_mar}))
    C.append(_airport("S8.wind.LEBL.night.A0-C", f, "wind", "LEBL", "A0", "C", subset={"event": "night"}))
    C.append(_airport("S8.wind.LEIB.nogust.A0-C", f, "wind", "LEIB", "A0", "C", subset={"event": "nogust"}))

    sizes = {"principal": 4, "seals_wind": 30, "seals_fog": 27, "filter_wind": 20, "filter_fog": 18,
             "secondary": 72}
    families = {
        "principal": {"method": "holm", "level": ALPHA, "size": 4, "section": "8.3"},
        "seals_wind": {"method": "holm", "level": ALPHA, "size": 30, "section": "8.3"},
        "seals_fog": {"method": "holm", "level": ALPHA, "size": 27, "section": "8.3"},
        "filter_wind": {"method": "bh", "level": ALPHA, "size": 20, "section": "6.2", "n_boot": 10_000},
        "filter_fog": {"method": "bh", "level": ALPHA, "size": 18, "section": "6.2", "n_boot": 10_000},
        "secondary": {"method": "bh", "level": ALPHA, "size": 72, "section": "8.3"},
    }
    got = pd.Series([c["family"] for c in C]).value_counts().to_dict()
    if got != sizes:
        raise AssertionError(f"inventory sizes {got} != {sizes}")
    return {"version": INVENTORY_VERSION, "plan": "mejoras-dirigidas-plan-v4, sections 6.2 and 8.3",
            "wind_airports": list(WIND_AIRPORTS), "fog_airports": list(FOG_AIRPORTS),
            "default_subset": DEFAULT_SUBSET, "families": families, "contrasts": C,
            "descriptive_only": "anything not listed: by hour, by season and LEZL in fog (no p-value)"}


def _dump(inv: dict) -> str:
    return json.dumps(inv, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def write_inventory(path: Path = INVENTORY_PATH) -> str:
    """Write the versioned JSON (only when the plan is amended); returns its SHA-256."""
    path.write_text(_dump(build_inventory()))
    return inventory_sha256(path)


def load_inventory(path: Path = INVENTORY_PATH) -> dict:
    return json.loads(Path(path).read_text())


def inventory_sha256(path: Path = INVENTORY_PATH) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def contrasts_frame(inventory: dict | None = None) -> pd.DataFrame:
    inv = inventory or load_inventory()
    return pd.DataFrame(inv["contrasts"])


# --------------------------------------------------------------------------- the corrections, fixed m
def holm(pvalues, level: float = ALPHA) -> tuple[np.ndarray, np.ndarray]:
    """Holm step-down on a family whose size is ``len(pvalues)`` (fixed: missing contrasts are already p = 1).
    Sorted ascending, the i-th (1-based) is rejected while p_(i) <= level / (m - i + 1); stop at the first
    failure.  Returns ``(rejected, adjusted p)``."""
    p = np.asarray(pvalues, float)
    if not np.all(np.isfinite(p)):
        raise ValueError("Holm: every p-value of the family must be finite (undefined contrasts enter as 1)")
    m = p.size
    order = np.argsort(p, kind="stable")
    rej = np.zeros(m, bool)
    for i, j in enumerate(order):
        if p[j] <= level / (m - i):
            rej[j] = True
        else:
            break
    adj_sorted = np.minimum(1.0, np.maximum.accumulate(p[order] * (m - np.arange(m))))
    adj = np.empty(m)
    adj[order] = adj_sorted
    return rej, adj


def bh(pvalues, level: float = ALPHA) -> tuple[np.ndarray, np.ndarray]:
    """Benjamini-Hochberg step-up with the family size fixed at ``len(pvalues)``.  Returns
    ``(rejected, adjusted p)``."""
    p = np.asarray(pvalues, float)
    if not np.all(np.isfinite(p)):
        raise ValueError("BH: every p-value of the family must be finite (undefined contrasts enter as 1)")
    m = p.size
    order = np.argsort(p, kind="stable")
    below = p[order] <= level * np.arange(1, m + 1) / m
    rej = np.zeros(m, bool)
    if below.any():
        rej[order[: int(np.flatnonzero(below).max()) + 1]] = True
    adj_sorted = np.minimum(1.0, np.minimum.accumulate((p[order] * m / np.arange(1, m + 1))[::-1])[::-1])
    adj = np.empty(m)
    adj[order] = adj_sorted
    return rej, adj


def apply_corrections(pvalues: Mapping[str, float], families: Iterable[str] | None = None,
                      inventory: dict | None = None) -> pd.DataFrame:
    """Corrected p-values and rejections of the requested families (all by default).

    ``pvalues`` maps contrast id -> p.  An id outside the inventory, or of a family not requested, is refused
    (no p-value outside the inventory); a contrast of a requested family without a p-value, or with a NaN
    one, enters with p = 1 (``filled``).  Each family is corrected with its fixed size."""
    inv = inventory or load_inventory()
    fams = list(families) if families is not None else list(inv["families"])
    unknown = [f for f in fams if f not in inv["families"]]
    if unknown:
        raise KeyError(f"families not in the inventory: {unknown}")
    by_id = {c["id"]: c for c in inv["contrasts"]}
    stray = [k for k in pvalues if k not in by_id or by_id[k]["family"] not in fams]
    if stray:
        raise KeyError(f"p-values outside the inventory (or of another family): {sorted(stray)[:5]}")
    rows = []
    for fam in fams:
        spec = inv["families"][fam]
        ids = [c["id"] for c in inv["contrasts"] if c["family"] == fam]
        if len(ids) != spec["size"]:
            raise AssertionError(f"{fam}: {len(ids)} contrasts, fixed size {spec['size']}")
        raw = np.array([pvalues.get(i, np.nan) for i in ids], float)
        filled = ~np.isfinite(raw)
        p = np.where(filled, 1.0, np.clip(raw, 0.0, 1.0))
        rej, adj = (holm if spec["method"] == "holm" else bh)(p, spec["level"])
        for i, cid in enumerate(ids):
            rows.append({"contrast_id": cid, "family": fam, "method": spec["method"], "m": spec["size"],
                         "p": p[i], "filled": bool(filled[i]), "p_adj": adj[i], "rejected": bool(rej[i])})
    return pd.DataFrame(rows)

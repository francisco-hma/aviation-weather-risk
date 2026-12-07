"""Phase 8 evaluator on synthetic case frames: inventory, minimum sample, blind counter, families, what is served."""
from collections import Counter

import numpy as np
import pandas as pd
import pytest

from awr import significance as sg
from awr.custody import PHASE7_AIRPORTS
from awr.nowcast import evaluate as ev

ANCHOR = pd.Timestamp("2025-01-01", tz="UTC")
RIVALS = {"wind": "D_B", "fog": "D_B"}
PINNED = {"wind": ["N", "N_noL2", "N_3h", "N_sens"], "fog": ["N", "N_noL2", "N_V1500", "N_sens"]}
RUNGS = {"wind": "c", "fog": "c"}


def test_inventory_is_the_closed_list():
    inventory = ev.build_inventory()
    assert len({c["id"] for c in inventory}) == len(inventory)
    assert Counter(c["family"] for c in inventory) == {"principal": 6, "seals_wind": 36, "seals_fog": 36,
                                                       "secondary": 53}
    per_id = Counter(c["id"].split(".")[0] for c in inventory if c["family"] == "secondary")
    assert per_id == {"S1": 24, "S2": 2, "S3": 3, "S4": 2, "S5": 2, "S6": 4, "S7": 4, "S8": 4, "S9": 2, "S10": 4,
                      "S11": 2}
    by_id = {c["id"]: c for c in ev.contrasts({"wind": "D_B", "fog": "D_A0"})}
    assert (by_id["H3"]["comparator"], by_id["H4"]["comparator"], by_id["H1"]["comparator"],
            by_id["H6"]["comparator"]) == ("D_B", "D_A0", "P", "C")
    with pytest.raises(ValueError):
        ev.contrasts({"wind": "C", "fog": "D_B"})


def test_declared_not_applicable():
    na = ev.not_applicable(RUNGS, PINNED, satellite=True)
    assert {"seal.fog.LEZL.C", "seal.fog.LEZL.P", "seal.fog.LEZL.D_B", "seal.wind.LEMD.D_B", "seal.wind.LEMG.D_B",
            "seal.fog.LEMD.D_B", "seal.fog.LEMG.D_B", "S3.D_B"} == set(na)
    persistence = ev.not_applicable({"wind": "a", "fog": "c"}, PINNED, satellite=True)
    assert {"H1", "S2.wind", "S5.raw_B", "S5.raw_A0"} <= set(persistence) and "H2" not in persistence
    assert {"S2.wind", "S2.fog"} <= set(ev.not_applicable(RUNGS, PINNED, satellite=False))
    unpinned = ev.not_applicable(RUNGS, {"wind": ["N"], "fog": ["N"]}, satellite=True)
    assert {"S2.wind", "S2.fog", "S5.raw_B", "S3.C", "S3.P"} <= set(unpinned)


def _cases(rows):
    frame = pd.DataFrame(rows, columns=["icao", "valid", "o"])
    frame["valid"] = pd.to_datetime(frame["valid"], utc=True)
    return frame


def test_units_are_airport_days_and_fog_nights():
    rows = [("LEBL", "2025-01-01 23:20", 1), ("LEBL", "2025-01-02 00:20", 0), ("LEPA", "2025-01-01 10:20", 0)]
    wind = ev.sample_counts(_cases(rows), "wind", ANCHOR)
    assert (wind["units_with"], wind["units_without"]) == (1, 2)
    fog = ev.sample_counts(_cases(rows), "fog", ANCHOR)
    # 23:20 and 00:20 belong to the night 12-12 UTC of 1 January, which has the event
    assert (fog["units_with"], fog["units_without"], fog["blocks"], fog["weeks_without"]) == (1, 1, 1, 1)
    assert ev.sample_counts(_cases([]), "fog", ANCHOR)["reportable"] is False


def _minimum_rows(n_days=210, positive=lambda i: (i // 7) % 2 == 0 and i % 7 == 0):
    return [("LEBL", ANCHOR + pd.Timedelta(days=i), int(positive(i))) for i in range(n_days)]


def test_minimum_sample_thresholds():
    # 30 blocks, 15 weeks with an event, 15 without, but only 15 days with event
    assert not ev.sample_counts(_cases(_minimum_rows()), "wind", ANCHOR)["reportable"]
    enough = _minimum_rows(positive=lambda i: (i // 7) % 2 == 0 and i % 7 < 2)
    assert ev.sample_counts(_cases(enough), "wind", ANCHOR)["reportable"]
    short = _minimum_rows(203, positive=lambda i: (i // 7) % 2 == 0 and i % 7 < 2)
    assert ev.sample_counts(_cases(short), "wind", ANCHOR)["blocks"] == 29
    assert not ev.sample_counts(_cases(short), "wind", ANCHOR)["reportable"]


def world(worse=("LEPA",), days=280):
    """One case per airport, day and event; N is better than every comparator except at ``worse`` against P."""
    rng = np.random.default_rng(3)
    parts = []
    for hazard, event in (("wind", "wind"), ("wind", "wind3h"), ("fog", "v800"), ("fog", "v1500")):
        for icao in PHASE7_AIRPORTS:
            i = np.arange(days)
            o = (((i // 7) % 2 == 0) & (i % 7 < 2)).astype(float)
            t0 = ANCHOR + pd.to_timedelta(i * 24 + 2, unit="h") + pd.Timedelta(minutes=20)
            part = pd.DataFrame({"hazard": hazard, "icao": icao, "event": event, "t0": t0,
                                 "lead": 3 if event == "wind3h" else 1,
                                 "valid": t0 + pd.Timedelta(hours=1), "state": i % 2, "night": i % 2 == 0, "o": o})
            noise = rng.uniform(0, 0.02, days)
            for name in ev.SERIES:
                part[f"p_{name}"] = np.clip(o * 0.5 + (1 - o) * 0.3 + noise, 0, 1)
            part["p_N"] = np.clip(o * 0.8 + (1 - o) * 0.1 + noise, 0, 1)
            part["p_N_noL2"] = part["p_N"]
            if icao in worse:
                part["p_P"] = o * 0.99 + (1 - o) * 0.01
            if icao in ("LEMD", "LEMG"):
                part["p_D_B"] = np.nan
            parts.append(part)
    return pd.concat(parts, ignore_index=True)


def _blind(frame):
    seen = frame[[c for c in frame.columns if not c.startswith("p_")]].copy()
    for name in ev.SERIES:
        seen[f"has_{name}"] = frame[f"p_{name}"].notna()
    return seen


def _run(frame, rungs=RUNGS):
    inventory = ev.contrasts(RIVALS)
    counts = ev.blind_count(_blind(frame), inventory, ANCHOR)
    na = ev.not_applicable(rungs, PINNED, satellite=True)
    return ev.evaluate(frame, counts, inventory, na, ANCHOR, n_boot=2000), counts, inventory


def test_blind_counter_refuses_probabilities():
    frame = world(days=20)
    with pytest.raises(ValueError, match="labels and keys only"):
        ev.blind_count(frame, ev.contrasts(RIVALS), ANCHOR)


def test_populations():
    frame = _blind(world(days=14))
    by_id = {c["id"]: c for c in ev.contrasts(RIVALS)}
    sites = {cid: set(frame.loc[ev.eligible(frame, by_id[cid]), "icao"]) for cid in
             ("H2", "H1", "S9.P", "S7.wind.canarias", "S7.fog.peninsula_baleares", "seal.fog.LEZL.C")}
    assert sites["H1"] == set(PHASE7_AIRPORTS)
    assert sites["H2"] == set(PHASE7_AIRPORTS) - {"LEZL"}
    assert sites["S9.P"] == set(PHASE7_AIRPORTS) - {"LEZL", "GCXO"}
    assert sites["S7.wind.canarias"] == {"GCLP", "GCTS", "GCXO"}
    assert sites["S7.fog.peninsula_baleares"] == set(PHASE7_AIRPORTS) - {"LEZL", "GCLP", "GCTS", "GCXO"}
    assert sites["seal.fog.LEZL.C"] == {"LEZL"}
    split = {c: frame.loc[ev.eligible(frame, {**by_id["S8.wind.before"], "where": {c: "2025-01-05"}}), "t0"]
             for c in ("before", "from")}
    assert split["before"].max() < pd.Timestamp("2025-01-05", tz="UTC") <= split["from"].min()


def test_verdicts_families_and_what_is_served():
    table, counts, inventory = _run(world())
    verdict = table.set_index("contrast_id")["verdict"]
    assert verdict["H1"] == verdict["H2"] == verdict["H5"] == "demostrado"
    assert verdict["seal.wind.LEBL.P"] == "demostrado" and verdict["seal.wind.LEPA.P"] == "peor"
    assert verdict["seal.fog.LEZL.P"] == verdict["seal.wind.LEMD.D_B"] == verdict["S3.D_B"] == "no aplica"
    assert verdict["S2.wind"] == "no demostrado"  # identical arms: ties in both tails
    assert verdict["S6.wind.C"] == "demostrado" and verdict["S8.wind.after"] == "n/r"
    p = table.set_index("contrast_id")["p"]
    assert p["S2.wind"] == p["seal.fog.LEZL.P"] == p["S8.wind.after"] == 1
    for family, (method, size) in ev.FAMILIES.items():
        part = table.loc[table["family"] == family]
        assert len(part) == size
        correct = ev.holm if method == "holm" else ev.bh
        rejected, adjusted = correct(part["p"].to_numpy(), 0.05)
        assert np.array_equal(part["rejected"], rejected) and np.allclose(part["p_adj"], adjusted)
    served = ev.served(table).set_index(["hazard", "icao"])
    assert served.loc[("wind", "LEPA"), "served"] == "P"
    assert served.loc[("wind", "LEPA"), "label"] == ev.NOT_SERVED_LABEL
    assert served.loc[("wind", "LEBL"), "served"] == "N*" and served.loc[("wind", "LEBL"), "label"] == ""
    assert served.loc[("wind", "LEBL"), "seal_vs_D_B"] == "demostrado"
    assert len(served) == 24


def test_s6_averages_only_the_reportable_airports():
    frame = world(worse=())
    quiet = (frame["icao"] == "LEIB") & (frame["event"] == "wind")
    frame.loc[quiet, "o"] = 0.0
    _, counts, _ = _run(frame)
    row = counts.set_index("contrast_id").loc["S6.wind.C"]
    assert row["reportable"] and "LEIB" not in row["units"].split(",") and len(row["units"].split(",")) == 11
    assert not counts.set_index("contrast_id").loc["seal.wind.LEIB.C", "reportable"]


def test_success_reading_needs_the_margin():
    frame = world(worse=())
    table, _, inventory = _run(frame)
    out = ev.success(table, frame, inventory)
    assert out["wind"]["reading"] == "success" and out["wind"]["bss_vs_P"] > 0.02
    # a gain that is certain but tiny is partial
    slight = frame.copy()
    slight["p_N"] = slight["p_P"] + (slight["o"] - slight["p_P"]) * 0.005
    table, _, inventory = _run(slight)
    out = ev.success(table, slight, inventory)
    assert out["wind"]["against_P"] == "demostrado" and 0 < out["wind"]["bss_vs_P"] < 0.02
    assert out["wind"]["reading"] == "partial"
    # N* = P: H1 does not exist and nothing is beaten
    same = frame.assign(p_N=frame["p_P"], p_D_B=frame["p_P"])
    table, _, inventory = _run(same, rungs={"wind": "a", "fog": "a"})
    assert table.set_index("contrast_id").loc["H1", "verdict"] == "no aplica"
    assert ev.success(table, same, inventory)["wind"]["reading"] == "negative"


def test_counts_must_be_those_of_the_blind_counter():
    frame = world(days=100)
    inventory = ev.contrasts(RIVALS)
    counts = ev.blind_count(_blind(frame), inventory, ANCHOR)
    with pytest.raises(ValueError, match="blind counter"):
        ev.evaluate(frame.iloc[:-500], counts, inventory, ev.not_applicable(RUNGS, PINNED, True), ANCHOR, 100)


def test_block_sensitivity_is_published():
    table, _, _ = _run(world())
    assert set(table["verdict_14d"]) <= {"demostrado", "peor", "no demostrado", "n/r", "no aplica"}
    differs = table["verdict"] != table["verdict_14d"]
    assert (table.loc[differs, "note"] == sg.block_sensitivity_note("a", "b")).all()
    assert (table.loc[~differs, "note"] == "").all()

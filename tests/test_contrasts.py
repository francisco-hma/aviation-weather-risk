"""Phase 7, block M4 (plan v4, 6.2 and 8.3): the closed inventory of contrasts as versioned data, fixed family
sizes, Holm and BH with a fixed m, nothing outside the inventory."""
from __future__ import annotations

import json

import numpy as np
import pytest

from awr import contrasts as ct
from awr import verify as V


def test_versioned_json_is_the_builder():
    """The JSON in the repo is exactly the closed list of the plan (amending it means rewriting both)."""
    assert ct.INVENTORY_PATH.read_text() == json.dumps(ct.build_inventory(), indent=1, sort_keys=True,
                                                       ensure_ascii=False) + "\n"


def test_family_sizes_and_methods():
    inv = ct.load_inventory()
    fams = inv["families"]
    sizes = {k: v["size"] for k, v in fams.items()}
    assert sizes == {"principal": 4, "seals_wind": 30, "seals_fog": 27, "filter_wind": 20, "filter_fog": 18,
                     "secondary": 72}
    assert {k: v["method"] for k, v in fams.items()} == {
        "principal": "holm", "seals_wind": "holm", "seals_fog": "holm", "filter_wind": "bh", "filter_fog": "bh",
        "secondary": "bh"}
    assert all(v["level"] == 0.05 for v in fams.values())
    df = ct.contrasts_frame(inv)
    assert df["id"].is_unique
    assert df.groupby("family").size().to_dict() == sizes
    sec = df[df.family == "secondary"]["id"].str.split(".").str[0].value_counts().to_dict()
    assert sec == {"S1": 38, "S2": 2, "S3": 2, "S4": 4, "S5": 4, "S6": 8, "S7": 8, "S8": 6}


def test_airports_and_seals():
    inv = ct.load_inventory()
    assert inv["wind_airports"] == ["LEBL", "LEPA", "LEAL", "GCLP", "GCTS", "GCXO", "LEVC", "LEZL", "LEBB", "LEIB"]
    assert "LEZL" not in inv["fog_airports"] and len(inv["fog_airports"]) == 9
    df = ct.contrasts_frame(inv)
    seals = df[df.family == "seals_wind"]
    assert set(zip(seals.model, seals.comparator)) == {("A0", "C"), ("B", "C"), ("B", "A0")}
    assert (seals.statistic == "brier_diff").all() and (seals.sign == "negative").all()
    pr = df[df.family == "principal"].set_index("id")
    assert pr.loc["principal.wind.transfer", "statistic"] == "mean_bss"
    assert pr.loc["principal.fog.improvement", "statistic"] == "mean_dbss"
    assert (pr.sign == "positive").all()


def test_holm_fixed_size_and_step_down():
    p = np.array([0.001, 0.012, 0.03, 0.04])
    rej, adj = ct.holm(p)
    # 0.001 <= .05/4; 0.012 <= .05/3; 0.03 > .05/2 -> stop (0.04 <= .05 is NOT rejected: step-down)
    assert rej.tolist() == [True, True, False, False]
    assert adj.tolist() == pytest.approx([0.004, 0.036, 0.06, 0.06])
    # the family size is fixed: one small p among 30 needs p <= 0.05/30
    one = np.ones(30)
    one[0] = 0.01
    assert not ct.holm(one)[0].any()
    one[0] = 0.0015
    assert ct.holm(one)[0].tolist() == [True] + [False] * 29
    with pytest.raises(ValueError):
        ct.holm([0.01, np.nan])


def test_bh_fixed_size_matches_verify_when_complete():
    rng = np.random.default_rng(0)
    p = rng.random(20) ** 3
    rej, adj = ct.bh(p)
    assert rej.tolist() == V.benjamini_hochberg(p).tolist()
    assert np.all((adj <= 0.05) == rej)
    # with 18 entries where only 2 were computed the size stays 18 (missing ones are 1), unlike verify's BH
    p2 = np.ones(18)
    p2[:2] = [0.002, 0.02]
    assert ct.bh(p2)[0][:2].tolist() == [True, False]
    assert V.benjamini_hochberg(np.array([0.002, 0.02])).tolist() == [True, True]


def test_apply_corrections_fills_and_refuses():
    pv = {"seal.wind.LEBL.A0-C": 1e-4, "seal.wind.LEBL.B-C": np.nan, "principal.fog.transfer": 0.001}
    out = ct.apply_corrections(pv, families=["principal", "seals_wind"])
    assert len(out) == 34
    row = out.set_index("contrast_id")
    assert row.loc["seal.wind.LEBL.B-C", "filled"] and row.loc["seal.wind.LEBL.B-C", "p"] == 1.0
    assert row.loc["seal.wind.LEPA.B-A0", "filled"]
    assert row.loc["seal.wind.LEBL.A0-C", "rejected"] and row.loc["principal.fog.transfer", "rejected"]
    assert row.loc["seal.wind.LEBL.A0-C", "m"] == 30
    with pytest.raises(KeyError):
        ct.apply_corrections({"seal.wind.XXXX.A0-C": 0.01})
    with pytest.raises(KeyError):  # an id of a family that was not requested
        ct.apply_corrections({"principal.fog.transfer": 0.01}, families=["seals_fog"])
    with pytest.raises(KeyError):
        ct.apply_corrections({}, families=["nope"])
    every = ct.apply_corrections({})
    assert len(every) == 4 + 30 + 27 + 20 + 18 + 72 and not every["rejected"].any()


def test_inventory_hash_is_stable():
    assert ct.inventory_sha256() == ct.inventory_sha256(ct.INVENTORY_PATH)
    assert len(ct.inventory_sha256()) == 64

"""Choice of N* and power (T10) on synthetic ladder units: each case separates the rule of protocol 10 from a wrong
one.  Squared errors are set by hand; the probabilities follow from them."""
import functools
import importlib.util
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from awr import significance as sg
from awr.custody import PHASE7_AIRPORTS, sha256_file
from awr.nowcast import evaluate, ladder, opening, refs
from awr.nowcast import select_rung as sr
from awr.nowcast.labels import wind_event
from awr.nowcast.metar_text import from_iem

ROOT = Path(__file__).resolve().parents[1]
RUNGS = sr.ORDER
CONFIGS = {"b": {"C": 1.0}, "c": {"learning_rate": 0.1, "max_leaf_nodes": 15, "min_samples_leaf": 200},
           "d": {"hidden": 32, "dropout": 0.0}}
INPUTS = {"protocol_sha256": "a" * 64, "lat_metar_min": 10.0, "satellite_branch": "none",
          "base_table_sha256": {s: "b" * 64 for s in PHASE7_AIRPORTS}}
MONDAY = pd.Timestamp("2024-01-01 12:20", tz="UTC")  # a block of the anchor starts here


def layout(root) -> opening.Paths:
    results = Path(root) / "repo/results/phase8"
    results.mkdir(parents=True, exist_ok=True)
    return opening.Paths(results, Path(root) / "repo", Path(root) / "data", results / "custody.json",
                         results / "allow.json")


def scores(rung, config):
    """2023 scores in which ``config`` is the one of lowest loss, and not the first one."""
    if rung == "d":
        return [{**g, "n": 10, "log_loss": 0.1 if g == config else 0.2} for g in ladder.GRU_GRID]
    other = ladder.GRIDS[rung][0] if ladder.GRIDS[rung][0] != config else ladder.GRIDS[rung][1]
    rows = []
    for lead in (1, 2):
        rows += [{"lead": lead, "config": 0, **other, "n": 10, "log_loss_sum": 5.0},
                 {"lead": lead, "config": 1, **config, "n": 10, "log_loss_sum": 4.0}]
    return rows


def cases(blocks=20, per_block=2, sites=("LEBL", "LEMD"), label=None, lead=1):
    """One row per (airport, t0): ``per_block`` emissions of every airport in each 7-day block."""
    rows = [{"icao": site, "t0": MONDAY + pd.Timedelta(days=7 * b, minutes=30 * i), "lead": lead, "block": b}
            for b in range(blocks) for i in range(per_block) for site in sites]
    frame = pd.DataFrame(rows)
    frame["label"] = (np.arange(len(frame)) % 7 == 0).astype(np.int8) if label is None else label
    frame["daily_present"] = True
    return frame.sort_values(["icao", "t0", "lead"]).reset_index(drop=True)


def probability(label, squared):
    return np.where(np.asarray(label) == 1, 1 - np.sqrt(squared), np.sqrt(squared))


def write_units(paths, hazard, frame, p, records=None):
    """The five units of one hazard; ``p``: probabilities per rung.  That of (e) is not taken: it is the mean."""
    p = {**p, "e": (np.asarray(p["b"], float) + np.asarray(p["c"], float) + np.asarray(p["d"], float)) / 3}
    for rung in RUNGS:
        predictions = ladder.prediction_frame(
            frame[["icao", "t0", "daily_present"]], frame["label"].to_numpy(), p[rung],
            ladder.main_variant(hazard), rung, 1)
        predictions["lead"] = frame["lead"].astype(np.int8)
        record = dict(INPUTS)
        if rung in CONFIGS:
            record |= {"config": CONFIGS[rung], "scores": scores(rung, CONFIGS[rung]), "hit_cap": rung == "c"}
        if rung == "e":  # the mean of these (b), (c) and (d), as ``ensemble.publish_e`` records them
            record["component_manifest_sha256"] = {
                r: sha256_file(sr.ladder_dir(paths) / "ladder" / f"main_{hazard}_{r}" / ladder.MANIFEST)
                for r in ("b", "c", "d")}
        record |= (records or {}).get(rung, {})
        ladder.publish(sr.ladder_dir(paths) / "ladder" / f"main_{hazard}_{rung}", record, predictions=predictions)


def chosen(tmp_path, frame, errors, hazard="wind"):
    """The result of one hazard for squared errors per rung; rungs not given are far behind."""
    paths = layout(tmp_path)
    worst = np.minimum(np.max(list(errors.values()), axis=0) + 0.3, 1.0)
    p = {rung: probability(frame["label"], errors.get(rung, worst)) for rung in RUNGS}
    write_units(paths, hazard, frame, p)
    return sr.select_hazard(paths, hazard)


def _alternating(frame):
    return np.where(frame["block"] % 2 == 0, 1.0, -1.0)


def _row(result, rung):
    return next(r for r in result["candidates"] if r["candidate"] == rung)


# --------------------------------------------------------------------------- the rule
def test_r1_the_se_is_that_of_the_paired_difference(tmp_path):
    frame = cases()
    base = np.where(frame["block"] % 5 == 0, 0.5, 0.01)  # very unequal blocks: a loss alone is noisy
    result = chosen(tmp_path, frame, {"a": base + 0.002, "b": base})
    assert result["best"] == "b" and result["n_star"] == "b"
    assert _row(result, "a")["se"] < 1e-12 and not _row(result, "a")["within_1se"]
    alone = sg.BlockBootstrap(frame["t0"], sr.ANCHOR, 7, 2000, sr.SEED).mean_diff(base + 0.002, 0 * base).se
    assert 0.002 < alone  # an unpaired SE would keep (a)


def test_r2_a_noisy_gain_is_not_enough_to_leave_the_simplest(tmp_path):
    frame = cases()
    s = _alternating(frame)
    result = chosen(tmp_path, frame, {"a": 0.2 + 0.1 * s + 0.001, "c": 0.2 - 0.1 * s})
    assert result["best"] == "c" and result["n_star"] == "a"
    assert _row(result, "a")["diff_vs_best"] / _row(result, "a")["se"] < 0.5


def test_r3_every_rung_is_compared_with_the_best_not_with_its_neighbour(tmp_path):
    frame = cases()
    s = _alternating(frame)
    c = 0.3 + 0.05 * (frame["block"] % 3)
    result = chosen(tmp_path, frame, {"a": c + 0.01, "b": c + 0.005 + 0.1 * s, "c": c})
    assert result["best"] == "c" and not _row(result, "a")["within_1se"] and result["n_star"] == "b"


def test_r4_a_rung_identical_to_the_best_is_within(tmp_path):
    frame = cases()
    base = np.full(len(frame), 0.1)
    result = chosen(tmp_path, frame, {"a": base + 0.01, "b": base, "c": base})
    assert result["best"] == "b" and result["n_star"] == "b"
    assert _row(result, "c")["diff_vs_best"] == 0 and _row(result, "c")["se"] == 0 and _row(result, "c")["within_1se"]


def test_r4_a_difference_equal_to_the_se_is_within(tmp_path, monkeypatch):
    real = sg.BlockBootstrap.mean_diff

    def boundary(self, a, b, mask=None, **extra):
        out = real(self, a, b, mask, **extra)
        return out if out.estimate <= 1e-12 or out.estimate > 0.05 else type(out)(
            **{**out.__dict__, "se": out.estimate})

    monkeypatch.setattr(sg.BlockBootstrap, "mean_diff", boundary)
    frame = cases()
    base = np.full(len(frame), 0.1)
    assert chosen(tmp_path, frame, {"a": base + 0.01, "b": base})["n_star"] == "a"


def test_r5_the_main_rule_weighs_cases_and_the_note_airports(tmp_path):
    frame = pd.concat([cases(per_block=100, sites=("LEBL",)), cases(per_block=1, sites=("LEMD",))])
    frame = frame.sort_values(["icao", "t0", "lead"]).reset_index(drop=True)
    big = (frame["icao"] == "LEBL").to_numpy()
    result = chosen(tmp_path, frame, {"a": np.where(big, 0.10, 0.5), "c": np.where(big, 0.11, 0.05)})
    assert result["n_star"] == "a"
    assert result["equal_airport_weight"]["chosen"] == "c"
    assert result["equal_airport_weight"]["note"] == "sensitive to the weighting"


def test_r6_the_loss_is_brier_not_log_loss(tmp_path):
    frame = cases(per_block=50, label=0)
    frame.loc[frame.groupby(["block", "icao"]).head(1).index, "label"] = 1
    o = frame["label"].to_numpy()
    p = {"a": np.where(o == 1, 0.5, 0.15), "b": np.where(o == 1, 1e-12, 0.001)}
    assert ladder.log_loss_sum(o, p["b"]) > ladder.log_loss_sum(o, p["a"])
    result = chosen(tmp_path, frame, {rung: (p[rung] - o) ** 2 for rung in p})
    assert result["n_star"] == "b"


def test_r7_the_se_is_that_of_the_recipe_of_the_protocol(tmp_path):
    rng = np.random.default_rng(5)
    # emissions all over 2024, many on Sunday evenings, whose t_k falls in the next block
    t0 = sorted({pd.Timestamp("2024-01-07 23:20", tz="UTC") + pd.Timedelta(days=int(d), hours=int(h))
                 for d, h in zip(rng.integers(0, 330, 150), rng.choice([0, -40], 150, p=[0.7, 0.3]))})
    frame = pd.DataFrame({"icao": "LEBL", "t0": t0, "lead": 6, "label": 0, "daily_present": True, "block": 0})
    frame["label"] = frame["label"].astype(np.int8)
    errors = {"a": rng.random(len(frame)) * 0.5, "b": rng.random(len(frame)) * 0.4}
    result = chosen(tmp_path, frame, errors)
    o = frame["label"].to_numpy(float)
    squared = {rung: (probability(o, errors[rung]) - o) ** 2 for rung in errors}

    def se(times, anchor="2024-01-01", n_boot=2000):
        boot = sg.BlockBootstrap(times, pd.Timestamp(anchor, tz="UTC"), 7, n_boot, 20261201)
        return boot.mean_diff(squared["a"], squared["b"]).se

    published = _row(result, "a")["se"]
    assert published == pytest.approx(se(frame["t0"]), rel=1e-12)
    for other in (se(frame["t0"], anchor="2023-01-01"), se(frame["t0"] + pd.Timedelta(hours=6)),
                  se(frame["t0"], n_boot=10_000)):
        assert abs(other / published - 1) > 1e-6


def test_r8_all_equal_gives_a_and_a_decisive_e_gives_e(tmp_path):
    frame = cases()
    base = np.full(len(frame), 0.2)
    assert chosen(tmp_path / "same", frame, dict.fromkeys(RUNGS, base))["n_star"] == "a"
    third = np.arange(len(frame)) % 3  # each component fails on its own third: their mean beats the three
    better = {"a": base + 0.1, **{rung: np.where(third == k, 0.9, 0.0) for k, rung in enumerate("bcd")}}
    assert chosen(tmp_path / "e", frame, better)["n_star"] == "e"


@pytest.mark.parametrize("sensitive", [True, False])
def test_r9_the_daily_subset_only_adds_a_note(tmp_path, sensitive):
    frame = cases()
    frame["daily_present"] = frame["block"] % 2 == 0
    base = np.full(len(frame), 0.2)
    gap = ~frame["daily_present"].to_numpy()
    # (b) wins in the whole sample thanks to the gap; with the daily input (a) is better, or (b) still is
    a = base + np.where(gap, 0.2, -0.01 if sensitive else 0.01)
    result = chosen(tmp_path, frame, {"a": a, "b": base})
    assert result["n_star"] == "b"
    assert result["with_daily"]["chosen"] == ("a" if sensitive else "b")
    assert result["with_daily"]["note"] == ("selection sensitive to the IFS gap" if sensitive else None)
    assert result["with_daily"]["table"][0]["n_cases"] == int((~gap).sum())


def test_r10_fog_is_chosen_without_lezl(tmp_path):
    frame = cases(sites=("LEBL", "LEZL"))
    lezl = (frame["icao"] == "LEZL").to_numpy()
    base = np.full(len(frame), 0.3)
    errors = {"a": base + np.where(lezl, 0.4, -0.02), "b": base}
    result = chosen(tmp_path / "fog", frame, errors, hazard="fog")
    assert result["n_star"] == "a" and result["lezl_alternative"] == "b"
    assert _row(result, "a")["n_cases"] == int((~lezl).sum())
    wind = chosen(tmp_path / "wind", frame, errors)  # wind keeps the 12 airports
    assert wind["n_star"] == "b" and wind["lezl_alternative"] is None


# --------------------------------------------------------------------------- refusals
def _plain(tmp_path, hazard="wind", **records):
    paths = layout(tmp_path)
    frame = cases()
    p = {rung: probability(frame["label"], np.full(len(frame), 0.1)) for rung in RUNGS}
    write_units(paths, hazard, frame, p, records)
    return paths, frame, p


def _unit(paths, rung):
    return sr.ladder_dir(paths) / "ladder" / f"main_wind_{rung}"


def _rewrite(paths, rung, change):
    """Publish a unit again with other predictions (so that its manifest is right)."""
    unit = _unit(paths, rung)
    record = json.loads((unit / "manifest.json").read_text())
    del record["files"]
    ladder.publish(unit, record, predictions=change(pd.read_parquet(unit / "predictions.parquet")))


def test_a_missing_unit_refuses(tmp_path):
    paths, *_ = _plain(tmp_path)
    (_unit(paths, "d") / "manifest.json").unlink()
    with pytest.raises(sr.Refused, match="no published fit"):
        sr.select_hazard(paths, "wind")


@pytest.mark.parametrize(("change", "match"), [
    (lambda f: f.iloc[1:], "does not hold the cases"),
    (lambda f: f.assign(lead=np.where(np.arange(len(f)) == 0, 2, f["lead"]).astype(np.int8)), "does not hold"),
    (lambda f: f.assign(label=np.where(np.arange(len(f)) == 0, 1 - f["label"], f["label"]).astype(np.int8)),
     "another label"),
    (lambda f: f.assign(daily_present=np.arange(len(f)) != 0), "another daily_present"),
])
def test_other_cases_labels_or_daily_input_refuse(tmp_path, change, match):
    paths, *_ = _plain(tmp_path)
    _rewrite(paths, "c", change)
    with pytest.raises(sr.Refused, match=match):
        sr.select_hazard(paths, "wind")


@pytest.mark.parametrize("t0", ["2025-01-01 00:20", "2024-12-31 23:20"])
def test_a_case_of_2025_refuses(tmp_path, t0):
    paths, *_ = _plain(tmp_path)
    for rung in RUNGS:
        _rewrite(paths, rung, lambda f: f.assign(
            t0=f["t0"].where(np.arange(len(f)) != len(f) - 1, pd.Timestamp(t0, tz="UTC"))))
    with pytest.raises(sr.Refused, match="2025"):
        sr.select_hazard(paths, "wind")


def test_an_altered_parquet_and_other_inputs_refuse(tmp_path):
    paths, *_ = _plain(tmp_path)
    with open(_unit(paths, "b") / "predictions.parquet", "ab") as handle:
        handle.write(b"x")
    with pytest.raises(sr.Refused, match="SHA-256"):
        sr.select_hazard(paths, "wind")
    other, *_ = _plain(tmp_path / "other", e={"base_table_sha256": {"LEBL": "c" * 64}})
    with pytest.raises(sr.Refused, match="another base_table_sha256"):
        sr.select_hazard(other, "wind")


@pytest.mark.parametrize("rung", ["b", "c", "d"])
def test_a_configuration_that_is_not_the_one_of_2023_refuses(tmp_path, rung):
    other = ladder.GRU_GRID[3] if rung == "d" else ladder.GRIDS[rung][0]
    if other == CONFIGS[rung]:
        other = ladder.GRIDS[rung][1]
    paths, *_ = _plain(tmp_path, **{rung: {"config": dict(other), "scores": scores(rung, CONFIGS[rung])}})
    with pytest.raises(sr.Refused, match="2023 loss"):
        sr.select_hazard(paths, "wind")


def test_the_tie_of_2023_takes_the_first_of_the_grid():
    tied = [{**g, "n": 10, "log_loss": 0.1} for g in reversed(ladder.GRU_GRID)]
    assert sr.check_hyperparameters("d", {"config": ladder.GRU_GRID[0], "scores": tied})
    rows = [{"lead": 1, "config": i, "C": c, "n": 10, "log_loss_sum": 1.0} for i, c in enumerate((0.01, 0.1))]
    assert sr.check_hyperparameters("b", {"config": {"C": 0.01}, "scores": rows})
    with pytest.raises(sr.Refused):
        sr.check_hyperparameters("b", {"config": {"C": 0.1}, "scores": rows})


def test_the_selection_file_holds_both_hazards_and_the_order(tmp_path):
    paths = layout(tmp_path)
    frame = cases()
    for hazard, best in (("wind", "c"), ("fog", "b")):
        errors = {rung: np.full(len(frame), 0.1 if rung == best else 0.3) for rung in RUNGS}
        write_units(paths, hazard, frame, {r: probability(frame["label"], e) for r, e in errors.items()})
    sr.write_selection(paths)
    found = json.loads(paths.file(sr.SELECTION_KEY).read_text())
    assert found["order"] == "--nstar wind=c,fog=b" and found["label"] == "validation, not evidence"
    assert (found["n_boot"], found["seed"], found["tie"], found["anchor"]) == (
        2000, 20261201, 1e-12, "2024-01-01T00:00:00+00:00")
    assert found["hazards"]["wind"]["hit_cap"]["c"] and set(found["hazards"]["fog"]["unit_manifest_sha256"]) == set(
        RUNGS)
    table = pd.read_csv(paths.file(sr.SELECTION_KEY).with_suffix(".csv"))
    assert list(table.columns) == ["hazard", "candidate", "loss", "diff_vs_best", "se", "within_1se", "n_cases",
                                   "n_blocks", "label"]
    assert len(table) == 10 and sr.read_selection(paths)["order"] == found["order"]
    _rewrite(paths, "e", lambda f: f.assign(p=f["p"] / 2))
    with pytest.raises(sr.Refused, match="not the unit the selection"):
        sr.read_selection(paths)


# --------------------------------------------------------------------------- power
LAT = pd.Timedelta(minutes=10)


def metar_frame(site, start, stop, fog_every=11, freq="30min"):
    valid = pd.date_range(start, stop, freq=freq, inclusive="left", tz="UTC")
    text = []
    for i, t in enumerate(valid):
        wind = ("24012KT", "36025G35KT", "09008KT")[i % 7 % 3]
        sky = "0300 FG VV001" if (i // 3) % fog_every == 0 else "9999 FEW020"
        text.append(f"{site} {t:%d%H%M}Z {wind} {sky} 12/08 Q1015")
    return pd.DataFrame({"valid": valid, "metar": text})


@functools.cache
def _inputs_of_references():
    """Labels of every hour of 2022, for a climatology of every day and hour, and the pairs of a fortnight."""
    rng = np.random.default_rng(3)
    hours = pd.date_range("2022-01-01", "2022-12-31 23:00", freq="h", tz="UTC")
    labels, found = [], []
    for site in PHASE7_AIRPORTS:
        reports = list(from_iem(site, metar_frame(site, "2022-06-01", "2022-06-16")))
        _, site_cases, _ = refs.site_frames(site, reports, "2022-06-02", "2022-06-15", LAT)
        found.append(refs.compact(site_cases))
        labels += [pd.DataFrame({"icao": site, "event": event, "valid": hours,
                                 "label": (rng.random(len(hours)) < 0.2).astype(np.int8)}) for event in refs.EVENTS]
    return refs.compact_labels(pd.concat(labels, ignore_index=True)), pd.concat(found, ignore_index=True)


def write_references(paths, cuts=("2023-01-01", "2024-01-01", "2025-01-01")):
    """C, P and hand-made maps of each cut."""
    labels, found = _inputs_of_references()
    maps = {"maps": {
        f"D_{series}_{risk}": {"risk": risk, "event": refs.MAP_EVENT[risk], "b": 1.0, "intercepts": (
            {s: 0.0 for s in PHASE7_AIRPORTS} if risk == "wind" else {str(h): 0.0 for h in range(12)})}
        for series in ("B", "A0") for risk in ("wind", "fog")}, "meta": {}, "failures": {}}
    for cut in cuts:
        built = refs.build_refs(labels, found, None, pd.Timestamp(cut, tz="UTC"), LAT, maps=maps)
        built.meta["protocol_sha256"] = opening.sha(ROOT / opening.PROTOCOL)
        refs.write_refs(built, paths.results / "refs")


def daily_rows(start, stop, sites=PHASE7_AIRPORTS):
    rng = np.random.default_rng(7)
    rows = []
    for run in pd.date_range(start, stop, tz="UTC", inclusive="left"):
        for site in sites:
            for series in ("A0", "B"):
                for risk, hours in (("wind", range(9, 73, 3)), ("fog", (24, 48))):
                    event = wind_event(site).event_id if risk == "wind" else "v800"
                    rows += [{"risk": risk, "icao": site, "event": event, "series": series, "init_time": run,
                              "valid_time": run + pd.Timedelta(hours=h), "p": float(rng.uniform(0.02, 0.6)),
                              "source": "synthetic", "source_sha256": "0" * 64, "fit_cut": run} for h in hours]
    return pd.DataFrame(rows)


def annex(paths, **changes):
    coverage = {h: {site: {"archive": True, "test": site not in ("LEMD", "LEMG"), "window": True}
                    for site in PHASE7_AIRPORTS} for h in ("wind", "fog")}
    counts = {"days": 1, "on_time": 1, "late": 0, "undetermined": 0}
    content = {"closed_utc": "2026-01-02T00:00:00Z", "LAT_METAR_min": 10, "LAT_SAT_min": 20,
               "satellite_branch": "none",
               "slot_grid": {"step_min": 30, "scan_end_anchor": "2024-01-01T00:12:30+00:00"},
               "latency_logs": {"metar": {**counts, "reports": 1, "captures_run": 1, "captures_scheduled": 1},
                                "satellite": {**counts, "due": 1}},
               "rival": {"wind": "D_B", "fog": "D_B"}, "rival_coverage": coverage, **changes}
    paths.file(opening.ANNEX_KEY).parent.mkdir(parents=True, exist_ok=True)
    paths.file(opening.ANNEX_KEY).write_text(json.dumps(content))
    return content


def _power_world(tmp_path, nstar=("c", "b")):
    paths = layout(tmp_path)
    annex(paths)
    write_references(paths, cuts=("2024-01-01",))
    rng = np.random.default_rng(11)
    rows = [{"icao": site, "t0": pd.Timestamp("2024-02-01", tz="UTC") + pd.Timedelta(days=9 * d, hours=h, minutes=20),
             "lead": 2} for site in ("LEBL", "LEMD", "LEZL") for d in range(25) for h in range(0, 24, 5)]
    frame = pd.DataFrame(rows)
    frame["label"] = (rng.random(len(frame)) < 0.25).astype(np.int8)
    frame["daily_present"] = True
    frame = frame.sort_values(["icao", "t0", "lead"]).reset_index(drop=True)
    for hazard, rung in zip(evaluate.HAZARDS, nstar):
        if rung == "a":
            p = {r: probability(frame["label"], np.full(len(frame), 0.01 if r == "a" else 0.5)) for r in RUNGS}
        else:  # N* is far ahead of the others, with a noisy error of its own
            p = {r: probability(frame["label"], rng.random(len(frame)) * 0.05 + (0.01 if r == rung else 0.5))
                 for r in RUNGS}
        write_units(paths, hazard, frame, p)
    sr.write_selection(paths)
    assert [sr.read_selection(paths)["hazards"][h]["n_star"] for h in evaluate.HAZARDS] == list(nstar)
    return paths, daily_rows("2024-01-25", "2024-09-20", sites=("LEBL", "LEMD", "LEZL"))


def test_p1_p2_the_mde_of_the_six_contrasts_on_their_paired_cases(tmp_path):
    paths, daily = _power_world(tmp_path)
    table = sr.write_power(paths, lambda: daily)
    assert list(table.columns) == list(sr.POWER_COLUMNS)
    assert list(table["contrast_id"]) == [f"H{i}" for i in range(1, 7)]
    assert table["family_size"].eq(6).all() and table["n_blocks"].eq(46).all()
    rows = table.set_index("contrast_id")
    frames = {h: sr.validation_frame(paths, h, n, daily) for h, n in (("wind", "c"), ("fog", "b"))}
    for name, hazard, comparator in (("H1", "wind", "P"), ("H3", "wind", "D_B"), ("H4", "fog", "D_B"),
                                     ("H6", "fog", "C")):
        f = frames[hazard]
        keep = np.isfinite(f[f"p_{comparator}"]) & np.isfinite(f["p_N"])
        if hazard == "fog":
            keep &= f["icao"] != "LEZL"
        mine = f.loc[keep]
        boot = sg.BlockBootstrap(mine["t0"], pd.Timestamp("2024-01-01", tz="UTC"), 7, 10_000, 20261201)
        result = boot.brier_diff(mine["p_N"], mine[f"p_{comparator}"], mine["o"])
        row = rows.loc[name]
        assert row["n_cases"] == len(mine) and row["n_blocks_validation"] == boot.nb
        assert row["se_validation"] == pytest.approx(result.se, rel=1e-12)
        assert row["gain_validation"] == pytest.approx(result.estimate, rel=1e-12) and row["gain_validation"] < 0
        assert row["mde"] == pytest.approx(sg.minimum_detectable_effect(result.se, boot.nb, 46, 6)["mde"], rel=1e-12)
        weeks = len({(t - pd.Timestamp("2025-01-01", tz="UTC")).days // 7 for t in pd.date_range(
            "2025-01-01 00:20", "2026-11-30 23:50", freq="30min", tz="UTC")})
        assert row["mde_test_blocks"] == pytest.approx(
            sg.minimum_detectable_effect(result.se, boot.nb, weeks, 6)["mde"], rel=1e-12)
    # D exists only where the daily run covers t_k: fewer cases than P, and in fog only before noon
    assert rows.loc["H3", "n_cases"] <= rows.loc["H1", "n_cases"]
    assert rows.loc["H4", "n_cases"] < rows.loc["H2", "n_cases"]
    fog = frames["fog"]
    assert fog.loc[(fog["t0"] + pd.Timedelta(hours=2)).dt.hour >= 12, "p_D_B"].isna().all()
    assert pd.read_csv(paths.file(sr.POWER_KEY)).shape == (6, len(sr.POWER_COLUMNS))


@pytest.mark.parametrize(("window", "test", "label"), [(1e9, 0.0, "sin potencia"), (0.0, 1e9, "con potencia")])
def test_p3_the_label_comes_from_46_blocks(tmp_path, monkeypatch, window, test, label):
    paths, daily = _power_world(tmp_path)

    def fake(se, nb, n_blocks=46, family_size=1, **kwargs):
        return {"mde": window if n_blocks == 46 else test}

    monkeypatch.setattr(sg, "minimum_detectable_effect", fake)
    assert sr.power(paths, daily)["label"].eq(label).all()


def test_p4_with_persistence_as_n_star_h1_and_h2_do_not_apply(tmp_path):
    paths, daily = _power_world(tmp_path, nstar=("a", "a"))
    labels = sr.power(paths, daily).set_index("contrast_id")["label"]
    assert labels["H1"] == labels["H2"] == "no aplica"
    assert set(labels[["H3", "H4", "H5", "H6"]]) <= {"sin potencia", "con potencia"}


def test_the_power_takes_no_daily_run_of_2025(tmp_path):
    paths, daily = _power_world(tmp_path)
    late = daily.iloc[:1].assign(init_time=pd.Timestamp("2025-01-01", tz="UTC"))
    with pytest.raises(sr.Refused, match="2025"):
        sr.power(paths, pd.concat([daily, late]))


def test_the_command_is_refused_before_anything_is_read(tmp_path):
    spec = importlib.util.spec_from_file_location("phase8_select_t", ROOT / "scripts/phase8_select.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    paths = layout(tmp_path)  # no unit, no annex: the guard speaks first
    for mode in ("--select", "--power"):
        with pytest.raises(cli.seal.Refused, match="canonical"):
            cli.main([mode, "--protocol", str(tmp_path / "other.md")], paths=paths)
    assert not (paths.results / "selection").exists()


# --------------------------------------------------------------------------- (e) belongs to these (b), (c) and (d)
@pytest.mark.parametrize("component", ["b", "c", "d"])
def test_a_component_published_again_under_an_old_mean_is_refused(tmp_path, component):
    paths = layout(tmp_path)
    frame = cases()
    write_units(paths, "wind", frame, {r: np.full(len(frame), 0.1) for r in RUNGS})
    sr.select_hazard(paths, "wind")
    unit = sr.ladder_dir(paths) / "ladder" / f"main_wind_{component}"
    record = json.loads((unit / ladder.MANIFEST).read_bytes())
    again = pd.read_parquet(unit / "predictions.parquet").assign(p=0.2)  # same cases, labels and inputs
    ladder.publish(unit, {k: v for k, v in record.items() if k != "files"}, predictions=again)
    with pytest.raises(sr.Refused, match=r"\(e\) is not the mean"):
        sr.select_hazard(paths, "wind")


# --------------------------------------------------------------------------- dates are checked before any label
@pytest.mark.parametrize("t0", ["2025-01-01 00:20", "2024-12-31 23:50", "2023-12-31 23:50", None])
def test_no_label_is_asked_for_when_a_date_is_outside_the_validation(tmp_path, monkeypatch, t0):
    paths = layout(tmp_path)
    frame = cases()
    write_units(paths, "wind", frame, {r: np.full(len(frame), 0.1) for r in RUNGS})
    unit = sr.ladder_dir(paths) / "ladder" / "main_wind_a"
    record = json.loads((unit / ladder.MANIFEST).read_bytes())
    bad = pd.read_parquet(unit / "predictions.parquet")
    bad.loc[bad.index[0], "t0"] = pd.NaT if t0 is None else pd.Timestamp(t0, tz="UTC")
    ladder.publish(unit, {k: v for k, v in record.items() if k != "files"}, predictions=bad)
    asked, real = [], pd.read_parquet

    def spy(source, *args, **kwargs):
        asked.append(kwargs.get("columns"))
        return real(source, *args, **kwargs)

    monkeypatch.setattr(sr.pd, "read_parquet", spy)
    with pytest.raises(sr.Refused, match="2024"):
        sr.predictions(unit, ladder.read_unit(unit), "wind", "a")
    assert asked and all(columns is not None and "label" not in columns for columns in asked)


# --------------------------------------------------------------------------- the power says what it came from
def test_the_power_records_what_it_was_computed_from(tmp_path):
    paths, daily = _power_world(tmp_path)
    sr.write_power(paths, lambda: daily)
    record = json.loads(paths.file(sr.POWER_INPUTS_KEY).read_bytes())
    refs_dir = paths.results / "refs/cut_2024-01-01"
    assert record["selection_sha256"] == sha256_file(paths.file(sr.SELECTION_KEY))
    assert record["g0_annex_sha256"] == sha256_file(paths.file(opening.ANNEX_KEY))
    assert record["references_sha256"] == {
        name: sha256_file(refs_dir / name)
        for name in ("manifest.json", "climatology.csv", "persistence.csv", "maps.json")}
    assert record["power_sha256"] == sha256_file(paths.file(sr.POWER_KEY))
    sr.check_power(paths)


@pytest.mark.parametrize("lead", [0, 7, -1, 1.5, np.nan])
def test_a_lead_that_is_not_a_whole_hour_from_1_to_6_is_refused_before_any_label(tmp_path, monkeypatch, lead):
    paths = layout(tmp_path)
    frame = cases()
    write_units(paths, "wind", frame, {r: np.full(len(frame), 0.1) for r in RUNGS})
    unit = sr.ladder_dir(paths) / "ladder" / "main_wind_a"
    record = json.loads((unit / ladder.MANIFEST).read_bytes())
    bad = pd.read_parquet(unit / "predictions.parquet")
    bad["lead"] = bad["lead"].astype(float)
    bad.loc[bad.index[-1], "lead"] = lead
    ladder.publish(unit, {k: v for k, v in record.items() if k != "files"}, predictions=bad)
    asked, real = [], pd.read_parquet

    def spy(source, *args, **kwargs):
        asked.append(kwargs.get("columns"))
        return real(source, *args, **kwargs)

    monkeypatch.setattr(sr.pd, "read_parquet", spy)
    with pytest.raises(sr.Refused, match="lead"):
        sr.predictions(unit, ladder.read_unit(unit), "wind", "a")
    assert asked == [["t0", "lead"]]


def test_a_mean_that_is_not_that_of_its_components_is_refused(tmp_path):
    paths, *_ = _plain(tmp_path)
    sr.select_hazard(paths, "wind")
    _rewrite(paths, "e", lambda f: f.assign(p=f["p"] + 1e-9))  # same component manifests, other numbers
    with pytest.raises(sr.Refused, match="not the mean of the probabilities"):
        sr.select_hazard(paths, "wind")

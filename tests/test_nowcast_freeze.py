"""The freeze of phase 8 (T10) on a wholly synthetic layout: what it writes passes ``opening.check_frozen``, and
anything that does not add up is refused before a file is written."""
import functools
import importlib.util
import json
import shutil
import sys
import zlib
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from awr.nowcast import freeze, gru, ladder, opening, sat_extract
from awr.nowcast import select_rung as sr

ROOT = Path(__file__).resolve().parents[1]


def load(name, path):
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, ROOT / path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


units = load("t10_select_tests", "tests/test_nowcast_select.py")  # its synthetic units, references and annex


def _seed(*parts):
    return zlib.crc32("_".join(map(str, parts)).encode())


@functools.cache
def small_model(variant: ladder.Variant, rung: str, config_text: str):
    """A refit unit's models of the right shape, fitted on noise (or a GRU with random weights)."""
    config = json.loads(config_text)
    rng = np.random.default_rng(_seed(variant.name, variant.hazard, rung))
    if rung == "d":
        steps, static = gru.step_names(variant.hazard, variant.satellite), gru.static_names(variant.hazard)
        scaler = {part: {"mean": np.zeros(len(n)), "scale": np.ones(len(n)), "absent": np.array([], np.int64)}
                  for part, n in (("step", steps), ("static", static))}
        seeds = {}
        for seed in ladder.GRU_SEEDS:
            gru.torch.manual_seed(_seed(variant.name, variant.hazard, seed) % 2**31)
            seeds[seed] = gru._weights(gru.new_net(scaler, config, len(variant.leads)))
        return {"rung": "d", "variant": variant.name, "hazard": variant.hazard, "leads": list(variant.leads),
                "config": config, "seeds": seeds, "scaler": scaler}
    models = {}
    for lead in variant.leads:
        names = ladder.feature_names(variant.hazard, lead, variant.satellite)
        X = rng.normal(size=(300, len(names) + ladder.N_SITES))
        X[:, len(names):] = np.eye(ladder.N_SITES)[rng.integers(0, ladder.N_SITES, 300)]
        y = (X[:, :len(names)] @ rng.normal(size=len(names)) > 0).astype(np.int8)
        if rung == "b":
            scaler = ladder.scaler_of(X)
            model = ladder.fit_logistic(ladder.logistic_design(X, scaler), y, config["C"]) | {"scaler": scaler}
        else:
            model = ladder.fit_boosting(X, y, config, iterations=4)
        models[lead] = model | {"rung": rung, "features": names, "lead": lead, "config": config}
    return models


# what the opening of the integration branch requires in ``files`` besides what this branch already does
DATA_KEYS = ("results/phase8/g0/fog_a0.json", "awr/data/runways_spain.json",
             "$AWR_DATA_DIR/static/etopo/etopo2022_60s_panel_domain.npz")


class World:
    """A synthetic repository and data directory as they are just before the freeze."""

    def __init__(self, root: Path, rungs=("c", "b"), branch="none", cases=None, power=True):
        self.paths = paths = units.layout(root)
        self.rungs = dict(zip(("wind", "fog"), rungs))
        satellite = branch != "none"
        for name in (*opening.REQUIRED_CODE, *freeze.EXTRA_CODE, opening.PROTOCOL, *freeze.AMENDMENTS,
                     "awr/nowcast/sat_features.py"):
            (paths.repo / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / name, paths.repo / name)
        paths.custody_manifest.write_text(json.dumps({"metar": {}}))
        paths.allowlist.write_text(json.dumps({"files": {}}))
        units.annex(paths, satellite_branch=branch)
        ladder.inventory(satellite).to_csv(paths.file(opening.INVENTORY_KEY), index=False, lineterminator="\n")
        units.write_references(paths)
        (paths.results / "g0/daily_series.csv").write_text("synthetic\n")
        for key in DATA_KEYS:  # the real elevations are never read: any bytes stand for them
            paths.file(key).parent.mkdir(parents=True, exist_ok=True)
            paths.file(key).write_text('{"synthetic": true}\n')
        for name in ("base_table/manifest.json", "ladder/gru_dataset.json"):
            (paths.data_dir / "phase8/dev" / name).parent.mkdir(parents=True, exist_ok=True)
            (paths.data_dir / "phase8/dev" / name).write_text("{}\n")
        if satellite:
            manifest = sat_extract.manifest_root(paths.data_dir, "custody") / "2025-01.jsonl"
            manifest.parent.mkdir(parents=True)
            manifest.write_text('{"synthetic": true}\n')
        self.inputs = {**units.INPUTS, "satellite_branch": branch}
        self.cases = units.cases() if cases is None else cases
        for hazard, wanted in self.rungs.items():
            p = {rung: units.probability(self.cases["label"], np.full(len(self.cases), 0.1 if rung == wanted else 0.3))
                 for rung in sr.ORDER}
            units.write_units(paths, hazard, self.cases, p, {rung: self.inputs for rung in sr.ORDER})
        sr.write_selection(paths)
        for variant in (*ladder.MAIN, *ladder.secondaries(satellite)):
            for rung in opening.COMPONENTS[self.rungs[variant.hazard]]:
                self.refit(variant, rung)
        if power:
            sr.write_power(paths, lambda: units.daily_rows("2024-01-01", "2024-01-03"))
        else:
            paths.file(sr.POWER_KEY).write_text("synthetic\n")

    def unit(self, name: str) -> Path:
        return sr.ladder_dir(self.paths) / "refit" / name

    def refit(self, variant, rung, config=None, name=None):
        config = config or units.CONFIGS[rung]
        models = small_model(variant, rung, json.dumps(units.CONFIGS[rung], sort_keys=True))
        record = {**self.inputs, "config": config}
        if rung == "d":
            record["epochs"] = {str(s): 3 for s in ladder.GRU_SEEDS}
        ladder.publish(self.unit(name or f"{variant.name}_{variant.hazard}_{rung}"), record, models=models)

    def written(self) -> list[str]:
        found = [self.paths.frozen, self.paths.file(opening.ARTEFACTS_KEY),
                 *(self.paths.file(freeze.artefact_key(h)) for h in ("wind", "fog"))]
        return [p.name for p in found if p.exists()]


def _refused(world, match):
    with pytest.raises(sr.Refused, match=match):
        freeze.write(world.paths)
    assert world.written() == []


@pytest.mark.parametrize("branch", ["none", "mixed"])
@pytest.mark.parametrize("rungs", [("a", "a"), ("c", "b"), ("e", "d")])
def test_f1_what_is_written_passes_the_check_of_the_opening(tmp_path, rungs, branch):
    world = World(tmp_path, rungs, branch)
    frozen = freeze.write(world.paths)
    checked, raw = opening.check_frozen(world.paths)
    assert checked == json.loads(raw) == json.loads(json.dumps(frozen))
    assert frozen["mode"] == "synthetic" and frozen["n_star_rung"] == world.rungs
    assert frozen["predictor"] == "awr.nowcast.artefact:opening_factory"
    assert frozen["live_artifact"] == "awr.nowcast.artefact:live_factory"
    assert frozen["gru_live_history"] == ("pending" if "d" in rungs else "not_needed")
    assert set(frozen["amendments_sha256"]) == {"docs/nowcast_protocol_amendment_01.md",
                                                "docs/nowcast_protocol_amendment_02.md"}
    assert len(frozen["contrast_inventory"]) == 131
    satellite = branch != "none"
    wind, fog = frozen["models"]["wind"], frozen["models"]["fog"]
    if rungs == ("a", "a"):
        assert wind == {"N": [], **({"N_noL2": []} if satellite else {})}
        assert fog == {"N": [], **({"N_noL2": []} if satellite else {}), "N_V1500": []}
        assert frozen["not_applicable"]["H1"] == frozen["not_applicable"]["H2"] == "N* is P"
    else:
        assert set(wind) == {"N", "N_3h", "N_sens", *(["N_noL2"] if satellite else [])}
        assert set(fog) == {"N", "N_V1500", "N_sens", *(["N_noL2"] if satellite else [])}
        for hazard in ("wind", "fog"):
            for name, keys in frozen["models"][hazard].items():
                assert keys == [f"$AWR_DATA_DIR/phase8/dev/ladder/refit/{opening.VARIANTS[name]}_{hazard}_{r}/"
                                "models.joblib" for r in opening.COMPONENTS[world.rungs[hazard]]]
    if satellite:
        assert frozen["satellite"] == {"branch": "mixed", "factory": "awr.nowcast.sat_features:CropSource",
                                       "slot_anchor": "2024-01-01T00:12:30+00:00"}
        assert set(opening.sat_manifests(world.paths)) <= set(frozen["files"])
    else:
        assert frozen["satellite"] == {"branch": "none"}


def test_f5_the_code_of_the_ladder_the_live_path_and_the_freeze_is_pinned(tmp_path):
    frozen = freeze.write(World(tmp_path).paths)
    extra = {f"awr/nowcast/{n}.py" for n in ("ladder", "gru", "gru_data", "ensemble", "live", "live_daily",
                                             "select_rung", "artefact", "freeze", "replay")}
    extra |= {"scripts/phase8_select.py", "scripts/phase8_freeze.py"}
    assert extra | set(opening.REQUIRED_CODE) <= set(frozen["code_sha256"])
    assert all(frozen["code_sha256"][name] == opening.sha(ROOT / name) for name in extra)
    assert set(frozen["input_manifests"]) == {"base_table", "references", "g0_annex", "daily_series", "fit_inventory",
                                              "gru_dataset", "fog_a0", "aip_runways",
                                              "etopo"}
    assert set(frozen["input_manifests"]["references"]) == {"2023-01-01", "2024-01-01", "2025-01-01"}


@pytest.mark.parametrize("rungs", [("c", "b"), ("e", "d")])
def test_f7_the_artefact_of_each_hazard_holds_what_section_11_asks(tmp_path, rungs):
    world = World(tmp_path, rungs)
    frozen = freeze.write(world.paths)
    for hazard in ("wind", "fog"):
        key = f"results/phase8/models/artefact_{hazard}.json"
        content = json.loads(world.paths.file(key).read_text())
        assert frozen["files"][key] == opening.sha(world.paths.file(key)) == frozen["artefacts"][hazard]
        assert content["schema"] == "awr-phase8-artefact-v1" and content["hazard"] == hazard
        assert content["rung"] == world.rungs[hazard] and set(content["models"]) == set(frozen["models"][hazard])
        for name, entries in content["models"].items():
            for e in entries:
                assert e["sha256"] == frozen["files"][e["key"]] and e["config"] == units.CONFIGS[e["rung"]]
                if e["rung"] == "d":
                    assert e["epochs"] and "step" in e["features"] and "static" in e["features"]
                else:
                    leads = {"3", "4", "5", "6"} if name == "N_3h" else {"1", "2", "3", "4", "5", "6"}
                    assert set(e["features"]) == set(e["iterations"]) == leads
        assert set(content["references"]) == {"climatology", "persistence", "maps"}
        assert all(frozen["files"][r["key"]] == r["sha256"] for r in content["references"].values())
        assert set(content["code_sha256"]) == {"metar_text.py", "asof.py", "features.py", "satellite.py"}
        assert (content["LAT_METAR_min"], content["LAT_SAT_min"]) == (10, 20)
        assert content["calendar"] == {"t0_minutes": [20, 50], "t_cut": "t0 - 8 min", "step_min": 30}
        assert content["requirements_lock_sha256"] == opening.sha(ROOT / "requirements-lock.txt")
        assert content["environment"] == opening.environment()
    listed = json.loads(world.paths.file(opening.ARTEFACTS_KEY).read_text())["artefacts"]
    keys = [k for by_id in frozen["models"].values() for ks in by_id.values() for k in ks]
    assert sorted(row["key"] for row in listed) == sorted(keys) and len(set(keys)) == len(keys)


@pytest.mark.parametrize("name", ["v1500_fog_b", "without_l2_wind_c"])
def test_f2_a_secondary_with_another_configuration_is_refused(tmp_path, name):
    world = World(tmp_path, branch="mixed")
    variant, hazard, rung = name.rsplit("_", 2)
    other = {"C": 0.1} if rung == "b" else {**units.CONFIGS["c"], "max_leaf_nodes": 31}  # also in the grid
    mine = next(v for v in ladder.SECONDARY if (v.name, v.hazard) == (variant, hazard))
    world.refit(mine, rung, config=other)
    _refused(world, "the ladder chose")


def test_f2_a_missing_model_is_refused(tmp_path):
    world = World(tmp_path)
    shutil.rmtree(world.unit("v1500_fog_b"))
    _refused(world, "no published fit")


def test_f2_a_model_that_changed_after_its_manifest_is_refused(tmp_path):
    world = World(tmp_path)
    with open(world.unit("main_wind_c") / "models.joblib", "ab") as handle:
        handle.write(b"x")
    _refused(world, "SHA-256")


def test_a_refit_on_other_inputs_is_refused(tmp_path):
    world = World(tmp_path)
    world.inputs = {**world.inputs, "base_table_sha256": {"LEBL": "c" * 64}}
    world.refit(ladder.main_variant("wind"), "c")
    _refused(world, "another base_table_sha256")


def test_f3_nothing_is_frozen_again_after_g3(tmp_path):
    world = World(tmp_path)
    world.paths.g3.write_text("{}")
    _refused(world, "g3.json")


def test_f4_the_refit_units_must_be_those_of_the_selection(tmp_path):
    world = World(tmp_path)  # N* of wind is (c)
    world.refit(ladder.main_variant("wind"), "b")
    _refused(world, "the selection says")
    shutil.rmtree(world.unit("main_wind_b"))
    # and a selection computed from other units is not used
    unit = sr.ladder_dir(world.paths) / "ladder/main_wind_e"
    record = json.loads((unit / "manifest.json").read_text())
    predictions = pd.read_parquet(unit / "predictions.parquet")
    ladder.publish(unit, {**record, "again": True}, predictions=predictions)
    _refused(world, "not the unit the selection")


@pytest.mark.parametrize("name", ["without_l2_wind_c", "bogus_fog_b"])
def test_f6_a_unit_outside_the_fit_inventory_is_refused(tmp_path, name):
    world = World(tmp_path)  # branch without satellite: no model without L2 exists
    world.refit(ladder.main_variant("wind" if "wind" in name else "fog"), name[-1], name=name)
    _refused(world, "closed inventory")


def test_a_freeze_the_opening_would_refuse_leaves_no_frozen_choices(tmp_path):
    world = World(tmp_path)
    content = json.loads(world.paths.file(opening.ANNEX_KEY).read_text())
    content["rival_coverage"]["wind"]["LEMD"]["test"] = True  # D_B does not exist there
    world.paths.file(opening.ANNEX_KEY).write_text(json.dumps(content))
    with pytest.raises(opening.OpeningRefused, match="does not exist"):
        freeze.write(world.paths)
    assert not world.paths.frozen.exists()


def test_the_command_is_refused_before_anything_is_written(tmp_path):
    cli = load("t10_freeze_cli", "scripts/phase8_freeze.py")
    world = World(tmp_path)
    for mode in ("--write", "--reproduce"):
        with pytest.raises(SystemExit, match="canonical"):
            cli.main([mode, "--protocol", str(tmp_path / "other.md")], paths=world.paths)
    assert world.written() == [] and not (world.paths.results / "reproduction.json").exists()


def test_the_data_the_opening_requires_is_frozen(tmp_path, monkeypatch):
    """The opening of the integration branch refuses a freeze whose ``files`` lack any of these."""
    assert (freeze.FOG_A0_KEY, freeze.AIP_KEY, freeze.ETOPO_KEY) == DATA_KEYS
    assert all(getattr(opening, n, getattr(freeze, n)) == getattr(freeze, n)
               for n in ("FOG_A0_KEY", "AIP_KEY", "ETOPO_KEY"))
    monkeypatch.setattr(opening, "_FIXED_KEYS", opening._FIXED_KEYS | set(DATA_KEYS))
    world = World(tmp_path)
    frozen = freeze.write(world.paths)
    for name, key in zip(("fog_a0", "aip_runways", "etopo"), DATA_KEYS):
        digest = opening.sha(world.paths.file(key))
        assert frozen["files"][key] == digest and frozen["input_manifests"][name] == {"path": key, "sha256": digest}
    opening.check_frozen(world.paths)
    for key in DATA_KEYS:
        kept = world.paths.file(key).read_bytes()
        world.paths.file(key).write_text("{}\n")
        with pytest.raises(SystemExit, match=key.rsplit("/", 1)[1]):
            opening.check_frozen(world.paths)
        world.paths.file(key).write_bytes(kept)


@pytest.mark.parametrize("key", DATA_KEYS, ids=["fog_a0", "aip", "etopo"])
def test_without_the_data_the_opening_requires_nothing_is_frozen(tmp_path, key):
    world = World(tmp_path)
    world.paths.file(key).unlink()
    with pytest.raises(sr.Refused, match=key.rsplit("/", 1)[1]):
        freeze.write(world.paths)
    assert not world.paths.frozen.exists() and not world.paths.file(opening.ARTEFACTS_KEY).exists()

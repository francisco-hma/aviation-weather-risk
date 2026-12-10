"""Extract the architecture figures of the «How it works» tab from the frozen artefacts (read only).

Run locally, with the data (``$AWR_DATA_DIR``, default ``~/data/aviation-weather-risk``) and scikit-learn / joblib in the
version of the artefacts::

    python scripts/extract_architecture.py            # writes results/how_it_works/architecture.json
    python scripts/extract_architecture.py --check    # compares with the file on disk

Every figure is ``{"value", "source", "file", "sha256", "origin"}``: ``file`` is the repository path (or ``$AWR_DATA_DIR/...``)
it was read from, ``sha256`` the hash of that file, ``origin`` one of ``manifest`` (a JSON/CSV committed in the repository),
``code`` (a constant or list in the code) or ``frozen_binary`` (a pickle / joblib / torch file kept outside the repository;
its SHA-256 is checked against the manifest of the repository BEFORE it is opened, and the run aborts if it differs).
Only frozen weights and hyperparameters are read: no sealed test data, no labels.

The nowcast window comes from ``results/phase8/window_day0.json``, which lives only on the ``fase8`` branch: its values and
its SHA-256 are copied under ``windows.nowcast`` (origin: branch fase8) and the generator and the tests only check them
against the source file when it exists.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import inspect
import json
import os
import pickle  # our own frozen artefacts only, opened after their SHA-256 matched the repository manifest (verify())
import re
import sys
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
OUT = REPO / "results" / "how_it_works" / "architecture.json"
DATA = Path(os.environ.get("AWR_DATA_DIR", "~/data/aviation-weather-risk")).expanduser()
FASE8_WINDOW = Path.home() / "portfolio" / "awr-fase8" / "results" / "phase8" / "window_day0.json"
SCHEMA = "awr-how-it-works-architecture-v1"


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def rel(path: Path) -> str:
    try:
        return str(path.relative_to(REPO))
    except ValueError:
        return "$AWR_DATA_DIR/" + str(path.relative_to(DATA))


class Figures:
    def __init__(self) -> None:
        self.items: dict[str, dict] = {}
        self._hash: dict[Path, str] = {}

    def hash(self, path: Path) -> str:
        if path not in self._hash:
            self._hash[path] = sha256_of(path)
        return self._hash[path]

    def add(self, key: str, value, path: Path, where: str, origin: str) -> None:
        assert key not in self.items, key
        self.items[key] = {"value": value, "source": f"{rel(path)} :: {where}", "file": rel(path),
                           "sha256": self.hash(path), "origin": origin}


def verify(path: Path, expected: str) -> None:
    got = sha256_of(path)
    if got != expected:
        raise SystemExit(f"ABORT: {path} has SHA-256 {got}, the repository manifest says {expected}")


# --------------------------------------------------------------------------------------- torch files without torch
class _Stub:
    def __init__(self, *a, **k) -> None:
        pass

    def __setstate__(self, s) -> None:
        pass


class _Unpickler(pickle.Unpickler):
    """Reads a ``torch.save`` zip file with plain pickle: tensors become ``("T", shape)``, nothing else is built."""

    def find_class(self, module, name):
        if name == "_rebuild_tensor_v2":
            return lambda storage, off, size, stride, *a: ("T", tuple(size))
        if module == "collections" and name == "OrderedDict":
            import collections
            return collections.OrderedDict
        if module.startswith("torch") and name.endswith("Storage"):
            return _Stub
        if module == "builtins":
            return super().find_class(module, name)
        return _Stub

    def persistent_load(self, pid):
        return pid


def load_pt(path: Path) -> dict:
    with zipfile.ZipFile(path) as z:
        name = next(n for n in z.namelist() if n.endswith("data.pkl"))
        return _Unpickler(z.open(name)).load()


# --------------------------------------------------------------------------------------- helpers over the code
def code_line(path: Path, pattern: str) -> tuple[int, re.Match]:
    for i, line in enumerate(path.read_text().splitlines(), 1):
        m = re.search(pattern, line)
        if m:
            return i, m
    raise SystemExit(f"ABORT: {pattern!r} not found in {path}")


def add_code(fig: Figures, key: str, relpath: str, pattern: str, cast=float) -> None:
    p = REPO / relpath
    n, m = code_line(p, pattern)
    fig.items[key] = {"value": cast(m.group(1).replace("_", "")), "source": f"{relpath}:{n} :: {m.group(0).strip()}",
                      "file": relpath, "sha256": fig.hash(p), "origin": "code"}


def add_len(fig: Figures, key: str, relpath: str, module: str, attr: str) -> None:
    obj = getattr(importlib.import_module(module), attr)
    fig.items[key] = {"value": len(obj), "source": f"{relpath} :: len({attr})", "file": relpath,
                      "sha256": fig.hash(REPO / relpath), "origin": "code"}


# --------------------------------------------------------------------------------------- the groups of figures
def phase2(fig: Figures) -> None:
    served = json.loads((REPO / "results/phase7/panel/b_phase2_wind.json").read_text())
    base = DATA / "phase2" / "models"
    for name, sha in served["files"].items():
        verify(base / name, sha)
    meta_p = base / "ifs_gefs" / "meta.json"
    meta = json.loads(meta_p.read_text())
    mp = REPO / "results/phase7/panel/b_phase2_wind.json"
    for lv, fname in (("L2", "net_L2.pt"), ("L1c", "net_L1c.pt")):
        p = base / "ifs_gefs" / fname
        o = load_pt(p)
        net0 = o["nets"][0]
        out_w = net0["out.weight"][1]
        first = net0["body.0.weight"][1][1] if "body.0.weight" in net0 else out_w[1]
        fig.add(f"phase2.{lv}.columns", len(o["columns"]), p, "len(columns)", "frozen_binary")
        fig.add(f"phase2.{lv}.embedding_dim", net0["emb.weight"][1][1], p, "nets[0]['emb.weight'].shape[1]", "frozen_binary")
        fig.add(f"phase2.{lv}.embedding_sites", net0["emb.weight"][1][0], p, "nets[0]['emb.weight'].shape[0]", "frozen_binary")
        fig.add(f"phase2.{lv}.first_layer_inputs", first, p,
                "nets[0]['body.0.weight'].shape[1]" if lv == "L2" else "nets[0]['out.weight'].shape[1]", "frozen_binary")
        fig.add(f"phase2.{lv}.outputs", out_w[0], p, "nets[0]['out.weight'].shape[0]", "frozen_binary")
        fig.add(f"phase2.{lv}.seeds", len(o["nets"]), p, "len(nets)", "frozen_binary")
        fig.add(f"phase2.{lv}.hidden", list(o["hidden"]), p, "hidden", "frozen_binary")
        fig.add(f"phase2.{lv}.family", o["family"], p, "family", "frozen_binary")
        fig.add(f"phase2.{lv}.epochs", meta["nets"][lv]["epochs"], meta_p, f"nets.{lv}.epochs", "frozen_binary")
    fig.add("phase2.until", meta["until"], meta_p, "until", "frozen_binary")
    fig.add("phase2.best_level", meta["best_level"], meta_p, "best_level", "frozen_binary")
    fig.add("phase2.served_by", "phase_delivery", mp, "arm B artefact", "manifest")
    import pandas as pd
    hp = REPO / "results/phase2/hyperparameters.csv"
    h = pd.read_csv(hp)
    x = h[(h.test_year == 2026) & (h.config == "ifs_gefs") & h.n_refit.notna()]
    assert x.n_refit.nunique() == 1 and x.n_train.nunique() == 1, "ambiguous refit"
    fig.add("phase2.refit_rows", int(x.n_refit.iloc[0]), hp, "test_year==2026, config==ifs_gefs: n_refit", "manifest")
    fig.add("phase2.refit_test_year", 2026, hp, "test_year==2026, config==ifs_gefs", "manifest")


def phase7(fig: Figures) -> None:
    man = json.loads((REPO / "results/phase7/m3/manifest.json").read_text())["files"]
    d = DATA / "phase7" / "m3"
    for name in ("final_wind_V5.pkl", "final_fog_N5.pkl", "final_fog_N6.pkl"):
        verify(d / name, man[name]["sha256"])
    ex = REPO / "results/phase7/m3/experiments.csv"
    import csv
    rows = list(csv.DictReader(ex.open()))

    def row(cand: str, kind: str) -> dict:
        return next(r for r in rows if r["candidate"] == cand and r["kind"] == kind)

    # V5
    p = d / "final_wind_V5.pkl"
    m = pickle.load(p.open("rb"))["model"]
    est = m.stage.m
    fig.add("v5.inputs", int(est.n_features_in_), p, "model.stage.m.n_features_in_", "frozen_binary")
    fig.add("v5.trees", int(m.n_iter), p, "model.n_iter", "frozen_binary")
    fig.add("v5.depth", int(est.max_depth), p, "model.stage.m.max_depth", "frozen_binary")
    fig.add("v5.leaves", int(est.max_leaf_nodes), p, "model.stage.m.max_leaf_nodes", "frozen_binary")
    fig.add("v5.learning_rate", float(est.learning_rate), p, "model.stage.m.learning_rate", "frozen_binary")
    fig.add("v5.airports", len(m.sites), p, "len(model.sites)", "frozen_binary")
    fig.add("v5.train_rows", int(row("V5", "final_fit")["train_rows"]), ex, "V5 final_fit train_rows", "manifest")
    add_code(fig, "v5.tree_cap", "awr/fog_models.py", r"^HGB_MAX_ITER = (\d+)", int)
    # N5
    p = d / "final_fog_N5.pkl"
    m = pickle.load(p.open("rb"))["model"]
    for st in ("v1500", "v800", "v550"):
        fig.add(f"n5.trees.{st}", int(m.n_iter[st]), p, f"model.n_iter['{st}']", "frozen_binary")
    st0 = m.nested.stages["v1500"]
    est = st0.m
    fig.add("n5.inputs", int(est.n_features_in_), p, "model.nested.stages['v1500'].m.n_features_in_", "frozen_binary")
    fig.add("n5.depth", int(m.config["max_depth"]), p, "model.config['max_depth']", "frozen_binary")
    fig.add("n5.leaves", int(est.max_leaf_nodes), p, "model.nested.stages['v1500'].m.max_leaf_nodes", "frozen_binary")
    fig.add("n5.learning_rate", float(m.config["learning_rate"]), p, "model.config['learning_rate']", "frozen_binary")
    fig.add("n5.min_samples_leaf", int(m.config["min_samples_leaf"]), p, "model.config['min_samples_leaf']", "frozen_binary")
    fig.add("n5.stages", len(m.nested.stages), p, "len(model.nested.stages)", "frozen_binary")
    fig.add("n5.train_rows", int(row("N5", "final_fit")["train_rows"]), ex, "N5 final_fit train_rows", "manifest")
    # N6
    p = d / "final_fog_N6.pkl"
    m = pickle.load(p.open("rb"))["model"]
    sd = m["state_dicts"][0]
    fig.add("n6.numeric_inputs", len(m["mean"]), p, "len(model['mean'])", "frozen_binary")
    fig.add("n6.first_layer_inputs", int(sd["body.0.weight"].shape[1]), p, "state_dicts[0]['body.0.weight'].shape[1]", "frozen_binary")
    fig.add("n6.hidden", int(sd["body.0.weight"].shape[0]), p, "state_dicts[0]['body.0.weight'].shape[0]", "frozen_binary")
    fig.add("n6.outputs", int(sd["out.weight"].shape[0]), p, "state_dicts[0]['out.weight'].shape[0]", "frozen_binary")
    fig.add("n6.embedding_dim", int(sd["emb.weight"].shape[1]), p, "state_dicts[0]['emb.weight'].shape[1]", "frozen_binary")
    fig.add("n6.embedding_sites", int(sd["emb.weight"].shape[0]), p, "state_dicts[0]['emb.weight'].shape[0]", "frozen_binary")
    fig.add("n6.seeds", len(m["state_dicts"]), p, "len(model['state_dicts'])", "frozen_binary")
    fig.add("n6.epochs", int(m["epochs"]), p, "model['epochs']", "frozen_binary")
    fig.add("n6.weight_decay", float(m["weight_decay"]), p, "model['weight_decay']", "frozen_binary")
    fig.add("n6.train_rows", int(row("N6", "final_fit")["train_rows"]), ex, "N6 final_fit train_rows", "manifest")
    add_code(fig, "n6.learning_rate", "awr/fog_models.py", r"lr: float = ([0-9.]+),")
    # N7
    c7 = json.loads(row("N7", "combination")["config"])
    fig.add("n7.members", c7["members"], ex, "N7 combination config.members", "manifest")
    sel = REPO / "results/phase7/m3/selection_fog.json"
    tab = {t["candidate"]: t["loss"] for t in json.loads(sel.read_text())["table"]}
    for k in ("N5", "N6", "N7"):
        fig.add(f"n7.validation_loss.{k}", tab[k], sel, f"table[{k}].loss", "manifest")


def phases456(fig: Figures) -> None:
    f4 = REPO / "results/phase4/frozen_choices_recheck.json"
    j = json.loads(f4.read_text())["mog"]
    assert j["delivered"]["level"] == "L2"
    fig.add("ice.delivered_level", j["delivered"]["level"], f4, "mog.delivered.level", "manifest")
    fig.add("ice.trees", j["L2"]["n_iter"], f4, "mog.L2.n_iter", "manifest")
    fig.add("ice.depth", j["L2"]["max_depth"], f4, "mog.L2.max_depth", "manifest")
    fig.add("ice.min_samples_leaf", j["L2"]["min_samples_leaf"], f4, "mog.L2.min_samples_leaf", "manifest")
    add_len(fig, "ice.inputs", "awr/icing.py", "awr.icing", "L1_COLS")  # L2 is fitted on I.L1_COLS: scripts/phase4_icing.py:220
    add_code(fig, "ice.learning_rate", "awr/icing.py", r"learning_rate: float = ([0-9.]+)")
    f5 = REPO / "results/phase5/frozen_choices_recheck.json"
    j5 = json.loads(f5.read_text())
    assert j5["delivered"]["level"] == "L1"
    fig.add("turb.delivered_level", j5["delivered"]["level"], f5, "delivered.level", "manifest")
    fig.add("turb.inputs", len(j5["L1"]["columns"]), f5, "len(L1.columns)", "manifest")
    fig.add("turb.ridge", j5["L1"]["l2"], f5, "L1.l2", "manifest")
    fig.add("turb.diagnostics", len(j5["gw_weights"]), f5, "len(gw_weights)", "manifest")
    fig.add("turb.g_threshold", j5["g_thr"], f5, "g_thr", "manifest")
    f6 = REPO / "results/phase6/frozen_choices.json"
    j6 = json.loads(f6.read_text())
    assert j6["delivered_level"] == "L1"
    fig.add("con.delivered_level", j6["delivered_level"], f6, "delivered_level", "manifest")
    fig.add("con.test_years", len(j6["primary"]["test_years"]), f6, "len(primary.test_years)", "manifest")
    fig.add("con.levels_hpa", j6["primary"]["levels_hpa"], f6, "primary.levels_hpa", "manifest")
    fig.add("con.leads_h", j6["primary"]["leads_h"], f6, "primary.leads_h", "manifest")
    fig.add("con.pooling", j6["levels"]["L1"]["pooling"], f6, "levels.L1.pooling", "manifest")
    cs = importlib.import_module("awr.contrails")
    fig.items["con.inputs"] = {"value": len(cs.FEATURE_SETS[j6["levels"]["L1"]["features"]]),
                               "source": "awr/contrails.py :: len(FEATURE_SETS['base+neighbours'])",
                               "file": "awr/contrails.py", "sha256": fig.hash(REPO / "awr/contrails.py"), "origin": "code"}
    s4, s5, s6 = (json.loads((REPO / f"results/phase{n}/summary.json").read_text()) for n in (4, 5, 6))
    for k, n, s, w in (("ice", 4, s4, "n_cases"), ("turb", 5, s5, "n_cases"), ("con", 6, s6, "n")):
        fig.add(f"{k}.test_cases", s[w], REPO / f"results/phase{n}/summary.json", w, "manifest")
    fig.add("ice.test_runs", s4["n_runs"], REPO / "results/phase4/summary.json", "n_runs", "manifest")
    fig.add("turb.test_runs", s5["n_runs"], REPO / "results/phase5/summary.json", "n_runs", "manifest")


def nowcast(fig: Figures) -> None:
    feats = "awr/nowcast/features.py"
    for key, attr in (("metar", "METAR_COLUMNS"), ("calendar", "CALENDAR_COLUMNS"), ("daily", "DAILY_COLUMNS"),
                      ("satellite", "SATELLITE_COLUMNS"), ("static", "STATIC_COLUMNS"), ("total", "FEATURE_COLUMNS")):
        add_len(fig, f"nowcast.features.{key}", feats, "awr.nowcast.features", attr)
    add_code(fig, "nowcast.gru.steps", "awr/nowcast/gru.py", r"^STEPS = (\d+)", int)
    add_code(fig, "nowcast.gru.layers", "awr/nowcast/gru.py", r"num_layers=(\d+)", int)
    add_code(fig, "nowcast.logit.max_iter", "awr/nowcast/ladder.py", r"^LOGIT_MAX_ITER = (\d+)", int)
    add_code(fig, "nowcast.hgb.max_iter", "awr/nowcast/ladder.py", r"^HGB_MAX_ITER = (\d+)", int)
    import joblib
    for hz in ("wind", "fog"):
        ap = REPO / f"results/phase8/models/artefact_{hz}.json"
        a = json.loads(ap.read_text())
        fig.add(f"nowcast.{hz}.rung", a["rung"], ap, "rung", "manifest")
        ms = a["models"]["N"]
        for m in ms:
            verify(Path(m["key"].replace("$AWR_DATA_DIR", str(DATA))), m["sha256"])
        for m in ms:
            r = m["rung"]
            jp = Path(m["key"].replace("$AWR_DATA_DIR", str(DATA)))
            idx = ms.index(m)
            if r == "c":
                cfg = m["config"]
                fig.add(f"nowcast.{hz}.c.trees", [m["iterations"][str(k)] for k in range(1, 7)], ap,
                        f"models.N[{idx}].iterations", "manifest")
                fig.add(f"nowcast.{hz}.c.learning_rate", cfg["learning_rate"], ap, f"models.N[{idx}].config", "manifest")
                fig.add(f"nowcast.{hz}.c.max_leaf_nodes", cfg["max_leaf_nodes"], ap, f"models.N[{idx}].config", "manifest")
                fig.add(f"nowcast.{hz}.c.min_samples_leaf", cfg["min_samples_leaf"], ap, f"models.N[{idx}].config", "manifest")
                fig.add(f"nowcast.{hz}.model_variables", len(m["features"]["1"]), ap, f"models.N[{idx}].features.1", "manifest")
                est = joblib.load(jp)[1]["estimator"]
                fig.add(f"nowcast.{hz}.c.inputs", int(est.n_features_in_), jp, "models[1]['estimator'].n_features_in_",
                        "frozen_binary")
            if hz == "fog" and r == "b":
                o = joblib.load(jp)[1]
                fig.add("nowcast.fog.b.C", m["config"]["C"], ap, f"models.N[{idx}].config.C", "manifest")
                fig.add("nowcast.fog.b.coefficients", int(o["coef"].shape[0]), jp, "models[1]['coef'].shape[0]", "frozen_binary")
                fig.add("nowcast.fog.b.absence_indicators", len(o["scaler"]["absent"]), jp,
                        "len(models[1]['scaler']['absent'])", "frozen_binary")
            if hz == "fog" and r == "d":
                o = joblib.load(jp)
                s0 = next(iter(o["seeds"].values()))
                hid = o["config"]["hidden"]
                fig.add("nowcast.fog.d.hidden", hid, ap, f"models.N[{idx}].config.hidden", "manifest")
                fig.add("nowcast.fog.d.dropout", m["config"]["dropout"], ap, f"models.N[{idx}].config.dropout", "manifest")
                fig.add("nowcast.fog.d.step_variables", len(m["features"]["step"]), ap, f"models.N[{idx}].features.step", "manifest")
                fig.add("nowcast.fog.d.static_variables", len(m["features"]["static"]), ap,
                        f"models.N[{idx}].features.static", "manifest")
                fig.add("nowcast.fog.d.step_inputs", int(s0["gru.weight_ih_l0"].shape[1]), jp,
                        "seeds[*]['gru.weight_ih_l0'].shape[1]", "frozen_binary")
                fig.add("nowcast.fog.d.static_inputs", int(s0["head.weight"].shape[1]) - int(hid), jp,
                        "seeds[*]['head.weight'].shape[1] - hidden", "frozen_binary")
                fig.add("nowcast.fog.d.outputs", int(s0["head.weight"].shape[0]), jp, "seeds[*]['head.weight'].shape[0]",
                        "frozen_binary")
                fig.add("nowcast.fog.d.seeds", len(o["seeds"]), jp, "len(seeds)", "frozen_binary")
    ap = REPO / "results/phase8/models/artefact_fog.json"
    cal = json.loads(ap.read_text())["calendar"]
    fig.add("nowcast.step_min", cal["step_min"], ap, "calendar.step_min", "manifest")
    fig.add("nowcast.t0_minutes", cal["t0_minutes"], ap, "calendar.t0_minutes", "manifest")
    fig.add("nowcast.t_cut_min", int(re.search(r"(\d+) min", cal["t_cut"]).group(1)), ap, "calendar.t_cut", "manifest")
    fig.add("nowcast.leads", 6, REPO / "results/phase8/models/artefact_fog.json", "models.N[0].iterations keys", "manifest")


def a0(fig: Figures) -> None:
    sig = inspect.signature(importlib.import_module("awr.correction").walk_forward_factor).parameters
    p = REPO / "awr/correction.py"
    for k, name in (("window_days", "a0.window_days"), ("min_days", "a0.min_days")):
        fig.items[name] = {"value": sig[k].default, "source": f"awr/correction.py :: walk_forward_factor({k}=)",
                           "file": "awr/correction.py", "sha256": fig.hash(p), "origin": "code"}
    fig.items["a0.clip_low"] = {"value": sig["clip"].default[0], "source": "awr/correction.py :: walk_forward_factor(clip=)",
                                "file": "awr/correction.py", "sha256": fig.hash(p), "origin": "code"}
    fig.items["a0.clip_high"] = {"value": sig["clip"].default[1], "source": "awr/correction.py :: walk_forward_factor(clip=)",
                                 "file": "awr/correction.py", "sha256": fig.hash(p), "origin": "code"}


def windows() -> dict:
    pc = importlib.import_module("awr.prospective_common")
    pw_p = REPO / "results/phase7/prospective_windows.json"
    pw = json.loads(pw_p.read_text())
    out = {}
    for hz in ("wind", "fog"):
        day0 = pw[hz]["day0"]
        out[hz] = {"day0": day0, "source": f"{rel(pw_p)} :: {hz}.day0", "file": rel(pw_p), "sha256": sha256_of(pw_p),
                   "origin": "manifest"}
    out["wind"]["last_pass"] = str(pc.window_last_pass(out["wind"]["day0"]).date())
    out["wind"]["source"] += " ; awr/prospective_common.py :: window_last_pass"
    out["fog"]["end"] = str(pc.FOG_WINDOW_END.date())
    out["fog"]["open_not_before"] = str(pc.FOG_OPEN_NOT_BEFORE.date())
    out["fog"]["source"] += " ; awr/prospective_common.py :: FOG_WINDOW_END, FOG_OPEN_NOT_BEFORE"
    w = importlib.import_module("awr.nowcast.window")
    if FASE8_WINDOW.exists():
        wj = json.loads(FASE8_WINDOW.read_text())
        sha = sha256_of(FASE8_WINDOW)
    else:  # keep what is committed: the file only exists on the fase8 branch
        prev = json.loads(OUT.read_text())["windows"]["nowcast"]
        wj, sha = {"day0": prev["day0_slot"]}, prev["sha256"]
    import pandas as pd
    slot = wj["day0"]
    t0 = pd.Timestamp(slot[:8] + "T" + slot[9:11] + ":" + slot[11:13] + ":00Z")
    anchor = t0.normalize()
    end = anchor + w.LENGTH
    out["nowcast"] = {"day0_slot": slot, "day0": t0.strftime("%Y-%m-%d %H:%M UTC"),
                      "end_exclusive": end.strftime("%Y-%m-%d"),
                      "open_not_before": (end + w.MATURATION).strftime("%Y-%m-%d %H:%M UTC"),
                      "source": "results/phase8/window_day0.json :: day0 ; awr/nowcast/window.py :: LENGTH, MATURATION",
                      "file": "results/phase8/window_day0.json", "sha256": sha, "origin": "branch fase8"}
    return out


def build() -> dict:
    fig = Figures()
    phase2(fig)
    phase7(fig)
    phases456(fig)
    nowcast(fig)
    a0(fig)
    return {"schema": SCHEMA, "figures": dict(sorted(fig.items.items())), "windows": windows()}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    text = json.dumps(build(), indent=1, ensure_ascii=False, sort_keys=False) + "\n"
    if a.check:
        if OUT.read_text() != text:
            print("architecture.json differs from the artefacts", file=sys.stderr)
            return 1
        print("architecture.json: current")
        return 0
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text)
    print(f"wrote {OUT.relative_to(REPO)} ({len(text)} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

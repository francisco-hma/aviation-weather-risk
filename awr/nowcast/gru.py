"""Rung (d): one GRU per hazard with 6 outputs (protocol 8.1-8.4; the fixed specification of T9, 2026-12-07).

The same code trains in Kaggle (``run_kernel``), checks parity and predicts on the Mac (``predict``).  Cases, masking
and features are those of ``ladder`` (``case_mask``, ``mask_flags``, ``feature_names``).

Fixed by the specification:

* one GRU layer; [last state; static features] -> dropout -> linear, one output per lead;
* 12 steps from t0 - 5 h 30 to t0 (what is not in the table is absent); static features are those of the issue row;
* inputs prepared as in (b), with the statistics of the masked fit rows; a fit draws its masking block by the t0
  of the emission, for the 12 steps and its daily value;
* a daily value valid in 2025+ of an emission before 2025 is absent, in every fit and prediction;
* Adam, batch 512, gradient norm 1; early stopping on the 2023 BCE (patience 5, at most 50 epochs, 100 if the cap
  and not the patience ended it); three seeds, each with its own epochs, probabilities averaged;
* trained in single precision, inferred in double precision on both machines.

``predict`` never fills a missing half hour: without the 11 earlier ones it fails.  Live, that history is not built
yet (only needed if N* turns out to be (d) or (e)).

Reading taken here: the "fit rows" of the statistics are the issue rows of the emissions of the fit, as the rows of
(b), not the 11 earlier steps of each sequence.
"""
from __future__ import annotations

import copy
import json
import math
import os
import platform
import shutil
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import torch
from torch import nn

from awr.custody import PHASE7_AIRPORTS, TEST_START, sha256_file
from awr.nowcast import features as ft
from awr.nowcast import gru_data, ladder

TORCH_VERSION = "2.15.0"
THREADS = 4
STEPS = 12
HALF_HOUR = pd.Timedelta(minutes=30)
LR = 1e-3
BATCH = 512
CLIP_NORM = 1.0
PATIENCE = 5
MIN_DELTA = 1e-7
MAX_EPOCHS, RETRY_MAX_EPOCHS = 50, 100
TIE = 1e-12
INFER_BLOCK = 5_000  # emissions of one inference block: the whole Mac import stays under 1.5 GB (T9 report)
KERNELS = 3
SESSION_S = 9 * 3600
RESERVE_S = 1800  # kept at the end of a session to predict and write what was trained
SAFETY = 1.2  # on the slowest epoch seen
N_SITES = ladder.N_SITES
CODE_FILES = ("gru.py", "gru_data.py", "ladder.py", "features.py", "refs.py")


class MissingHistory(ValueError):
    """An emission without its 11 earlier half hours: there is no prediction, never a sequence filled with absents."""


class NonFiniteLoss(RuntimeError):
    """The training stops here: no retry (specification 5)."""


def environment() -> dict:
    return {"python": platform.python_version(), "numpy": np.__version__, "pandas": pd.__version__,
            "torch": torch.__version__, "machine": platform.machine(), "threads": THREADS}


def code_sha256() -> dict[str, str]:
    folder = Path(__file__).resolve().parent
    return {name: sha256_file(folder / name) for name in CODE_FILES}


def step_names(hazard: str, satellite: bool = True) -> list[str]:
    """Features of each half hour: both METAR blocks, the calendar of t0 of the step and the satellite."""
    return [n for n in ladder.feature_names(hazard, 1, satellite)
            if not n.startswith(("a0_", "sun_elev_k")) and n not in ft.STATIC_COLUMNS]


def static_names(hazard: str) -> list[str]:
    """Features of the issue row besides the 12 airport indicators."""
    return [*ft.STATIC_COLUMNS, *(f"sun_elev_k{k}_deg" for k in ft.LEADS),
            *(f"a0_{hazard}_{part}_k{k}" for k in ft.LEADS for part in ("logit", "missing"))]


# --------------------------------------------------------------------------- sequences from the base table
@dataclass
class Samples:
    step: np.ndarray  # (rows + 1, step features), float32; the last row is the absent one
    seq: np.ndarray  # (samples, STEPS) rows of ``step``
    static: np.ndarray  # (samples, static features), float32, without the airport
    airport: np.ndarray  # (samples,)
    t0: pd.DatetimeIndex
    y: np.ndarray  # (samples, leads), 0 where the pair is not a case
    valid: np.ndarray  # (samples, leads): the pair is a case
    daily_present: np.ndarray  # (samples, leads)
    step_names: list[str]
    static_names: list[str]

    def __len__(self) -> int:
        return len(self.seq)


def _sequences(rows: pd.DatetimeIndex, targets: pd.DatetimeIndex) -> np.ndarray:
    """``(targets, STEPS)`` positions in ``rows``; -1 where the table has no such emission."""
    if not rows.is_unique:
        raise ValueError("an emission is twice in the table")
    return np.column_stack([rows.get_indexer(targets - HALF_HOUR * back) for back in range(STEPS - 1, -1, -1)])


def _matrix(frame: pd.DataFrame, names: Sequence[str]) -> np.ndarray:
    out = np.empty((len(frame), len(names)), dtype=np.float32)
    for i, name in enumerate(names):
        out[:, i] = frame[name].to_numpy(dtype=np.float32)
    return out


def _static(frame: pd.DataFrame, t0: pd.DatetimeIndex, names: Sequence[str]) -> np.ndarray:
    out = _matrix(frame, names)
    for i, name in enumerate(names):
        if name.startswith("a0_"):
            lead = int(name.rsplit("_k", 1)[1])
            beyond = np.asarray((t0 < TEST_START) & (t0 + pd.Timedelta(hours=lead) >= TEST_START))
            out[beyond, i] = 1.0 if "_missing_" in name else np.nan
    return out


def _assemble(sites: Iterable[tuple], variant: ladder.Variant) -> Samples:
    """``sites`` gives ``(airport, frame, positions of the issue rows, y, valid, daily_present)``."""
    steps, statics = step_names(variant.hazard, variant.satellite), static_names(variant.hazard)
    parts = {k: [] for k in ("step", "seq", "static", "airport", "t0", "y", "valid", "daily")}
    at = 0
    for site, frame, targets, y, valid, daily in sites:
        t0 = pd.DatetimeIndex(frame["t0"]).as_unit("ns")
        seq = _sequences(t0, t0[targets])
        used = np.unique(seq[seq >= 0])
        where = np.full(len(frame) + 1, -1)  # the extra slot keeps the absent steps (-1) at -1
        where[used] = at + np.arange(len(used))
        parts["step"].append(_matrix(frame.iloc[used], steps))
        parts["seq"].append(where[seq])
        parts["static"].append(_static(frame.iloc[targets], t0[targets], statics))
        parts["airport"].append(np.full(len(targets), PHASE7_AIRPORTS.index(site), np.int64))
        parts["t0"].append(t0[targets])
        parts["y"].append(y)
        parts["valid"].append(valid)
        parts["daily"].append(daily)
        at += len(used)
    if not parts["seq"] or not sum(map(len, parts["seq"])):
        raise ValueError(f"{variant.name} {variant.hazard}: no emission")
    step = np.concatenate([*parts["step"], np.full((1, len(steps)), np.nan, np.float32)])
    seq = np.concatenate(parts["seq"])
    seq[seq < 0] = at
    return Samples(
        step, seq, np.concatenate(parts["static"]), np.concatenate(parts["airport"]),
        parts["t0"][0].append(parts["t0"][1:]), np.concatenate(parts["y"]), np.concatenate(parts["valid"]),
        np.concatenate(parts["daily"]), steps, statics)


def _case_keys(variant: ladder.Variant, period: str) -> list[str]:
    keys = [c for lead in variant.leads for c in ladder._case_columns(variant, lead, period)]
    return list(dict.fromkeys([*keys, *(f"a0_{variant.hazard}_missing_k{k}" for k in variant.leads)]))


def _site_cases(frame: pd.DataFrame, variant: ladder.Variant, period: str):
    """``(positions of the emissions with a case, y, valid, daily_present)`` of the rows of one airport."""
    pairs = np.column_stack([ladder.case_mask(frame, variant, lead, period) for lead in variant.leads])
    targets = np.flatnonzero(pairs.any(axis=1))
    valid = pairs[targets]
    y = np.column_stack([frame[f"y_{variant.event}_k{k}"].to_numpy(np.float32)[targets] for k in variant.leads])
    daily = np.column_stack([frame[f"a0_{variant.hazard}_missing_k{k}"].to_numpy()[targets] == 0
                             for k in variant.leads])
    return targets, np.where(valid, y, 0).astype(np.float32), valid, daily


def _input_names(variant: ladder.Variant) -> list[str]:
    return [*step_names(variant.hazard, variant.satellite), *static_names(variant.hazard)]


def samples(tables: Mapping[str, Path], variant: ladder.Variant, period: str) -> Samples:
    """The emissions of one period of ``ladder.PERIODS``: those with at least one lead that is a case."""
    columns = list(dict.fromkeys([*_case_keys(variant, period), *_input_names(variant)]))

    def sites():
        for site in (s for s in PHASE7_AIRPORTS if s in tables):
            frame = pq.read_table(tables[site], columns=columns).to_pandas()
            targets, y, valid, daily = _site_cases(frame, variant, period)
            if len(targets):
                yield site, frame, targets, y, valid, daily

    return _assemble(sites(), variant)


def blocks(tables: Mapping[str, Path], variant: ladder.Variant, period: str,
           size: int = INFER_BLOCK) -> Iterable[Samples]:
    """The same emissions as :func:`samples`, ``size`` at a time and one airport at a time: each block reads only
    its rows and the 11 before the first one."""
    names = list(dict.fromkeys(["t0", *_input_names(variant)]))
    for site in (s for s in PHASE7_AIRPORTS if s in tables):
        keys = pq.read_table(tables[site], columns=_case_keys(variant, period)).to_pandas()
        targets, y, valid, daily = _site_cases(keys, variant, period)
        wanted = pd.DatetimeIndex(keys["t0"]).as_unit("ns")[targets]
        del keys
        for start in range(0, len(targets), size):
            mine = slice(start, start + size)
            first, last = wanted[mine].min() - HALF_HOUR * (STEPS - 1), wanted[mine].max()
            frame = pq.read_table(tables[site], columns=names, filters=[
                ("t0", ">=", first.to_pydatetime()), ("t0", "<=", last.to_pydatetime())]).to_pandas()
            at = pd.DatetimeIndex(frame["t0"]).as_unit("ns").get_indexer(wanted[mine])
            yield _assemble([(site, frame, at, y[mine], valid[mine], daily[mine])], variant)


def cases(tables: Mapping[str, Path], variant: ladder.Variant, period: str) -> pd.DataFrame:
    """Every case of the period as the base table has it, laid out as predictions (``p`` is 0)."""
    parts = []
    for site in (s for s in PHASE7_AIRPORTS if s in tables):
        keys = pq.read_table(tables[site], columns=_case_keys(variant, period)).to_pandas()
        targets, y, valid, daily = _site_cases(keys, variant, period)
        t0 = pd.DatetimeIndex(keys["t0"]).as_unit("ns")[targets]
        for j, lead in enumerate(variant.leads):
            rows = pd.DataFrame({"icao": site, "t0": t0[valid[:, j]], "daily_present": daily[valid[:, j], j]})
            parts.append(ladder.prediction_frame(rows, y[valid[:, j], j], np.zeros(len(rows)), variant, "d", lead))
    return pd.concat(parts, ignore_index=True)


# --------------------------------------------------------------------------- preparation, as (b)
def _scaler(columns: Iterable[np.ndarray]) -> dict:
    mean, scale, absent = [], [], []
    for i, column in enumerate(columns):
        if np.isnan(column).any():
            absent.append(i)
        m, s = ladder._moments(column)
        mean.append(m)
        scale.append(s)
    return {"mean": np.array(mean), "scale": np.array(scale), "absent": np.array(absent, np.int64)}


def fit_scaler(data: Samples) -> dict:
    """Statistics of the issue rows of a fit, masked as that fit sees them (protocol 8.2)."""
    issue = data.seq[:, -1]

    def masked(values, names):
        for i, name in enumerate(names):
            column = values(i)
            ladder.apply_masking(column[:, None], [name], data.t0)
            yield column

    return {"step": _scaler(masked(lambda i: data.step[issue, i], data.step_names)),
            "static": _scaler(masked(lambda i: data.static[:, i].copy(), data.static_names))}


def _prepare(X: np.ndarray, scaler: Mapping) -> np.ndarray:
    """Standardised features as in (b), then the indicators; column by column, to hold no double-precision copy."""
    p, absent = X.shape[1], scaler["absent"]
    out = np.empty((len(X), p + len(absent)), dtype=np.float32)
    out[:, p:] = np.isnan(X[:, absent])
    for i in range(p):
        out[:, i] = ladder._standardised(X[:, i], scaler["mean"][i], scaler["scale"][i])
    return out


def batch(data: Samples, rows: np.ndarray, scaler: Mapping, masked: bool) -> tuple[np.ndarray, np.ndarray]:
    """``(sequences, static)`` in single precision; ``masked`` only in fits."""
    seq = data.step[data.seq[rows]]  # a copy: (rows, STEPS, features)
    flat = seq.reshape(-1, seq.shape[2])
    static = data.static[rows]  # a copy
    if masked:
        ladder.apply_masking(flat, data.step_names, data.t0[rows].repeat(STEPS))
        ladder.apply_masking(static, data.static_names, data.t0[rows])
    airports = np.eye(N_SITES, dtype=np.float32)[data.airport[rows]]
    static = np.concatenate([airports, _prepare(static, scaler["static"])], axis=1)
    seq = _prepare(flat, scaler["step"])
    return seq.reshape(len(rows), STEPS, seq.shape[1]), static


# --------------------------------------------------------------------------- network
class Net(nn.Module):
    def __init__(self, n_step: int, n_static: int, hidden: int, dropout: float, outputs: int):
        super().__init__()
        self.gru = nn.GRU(n_step, hidden, num_layers=1, batch_first=True)
        self.drop = nn.Dropout(dropout)
        self.head = nn.Linear(hidden + n_static, outputs)

    def forward(self, sequences: torch.Tensor, static: torch.Tensor) -> torch.Tensor:
        _, state = self.gru(sequences)  # h0 = 0
        return self.head(self.drop(torch.cat([state[-1], static], dim=1)))


def _widths(scaler: Mapping) -> tuple[int, int]:
    step, static = scaler["step"], scaler["static"]
    return len(step["mean"]) + len(step["absent"]), N_SITES + len(static["mean"]) + len(static["absent"])


def new_net(scaler: Mapping, config: Mapping, outputs: int) -> Net:
    return Net(*_widths(scaler), config["hidden"], config["dropout"], outputs)


def _weights(net: nn.Module) -> dict[str, np.ndarray]:
    return {name: value.detach().numpy().copy() for name, value in net.state_dict().items()}


def _logits(net: Net, data: Samples, scaler: Mapping, size: int) -> torch.Tensor:
    """Double precision, no masking; ``net`` must be double and in eval mode."""
    out = []
    with torch.no_grad():
        for start in range(0, len(data), size):
            seq, static = batch(data, np.arange(start, min(start + size, len(data))), scaler, masked=False)
            seq = torch.from_numpy(seq).double()  # the single-precision copy goes before the network runs
            out.append(net(seq, torch.from_numpy(static).double()))
    return torch.cat(out)


def infer(weights: Mapping, config: Mapping, scaler: Mapping, data: Samples,
          size: int = INFER_BLOCK) -> np.ndarray:
    """``(samples, leads)`` probabilities of one seed."""
    torch.set_num_threads(THREADS)
    net = new_net(scaler, config, len(weights["head.bias"]))
    net.load_state_dict({name: torch.from_numpy(np.asarray(value)) for name, value in weights.items()})
    return torch.sigmoid(_logits(net.double().eval(), data, scaler, size)).numpy()


def _bce(net: Net, data: Samples, scaler: Mapping) -> float:
    logits = _logits(copy.deepcopy(net).double().eval(), data, scaler, INFER_BLOCK)
    valid = torch.from_numpy(data.valid)
    return float(nn.functional.binary_cross_entropy_with_logits(logits[valid], torch.from_numpy(data.y).double()[valid]))


# --------------------------------------------------------------------------- training
def _save(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f".{path.name}.tmp")
    torch.save(state, partial)
    os.replace(partial, path)


def train(data: Samples, scaler: Mapping, config: Mapping, seed: int, *, internal: Samples | None = None,
          epochs: int | None = None, checkpoint: Path | None = None, key: str = "", deadline: float | None = None,
          clock: dict | None = None, log: Callable[[str], None] = lambda message: None) -> dict | None:
    """One seed.  With ``internal``: early stopping on it, and the weights of the best epoch.  With ``epochs``:
    exactly that many, no stopping set (final refit, protocol 8.3).

    The state is saved after every epoch under ``checkpoint`` (``key`` says what it belongs to).  Returns None when
    ``deadline`` (``time.monotonic``) does not leave room: call again to go on.  No epoch starts if the slowest one
    seen (``clock["slowest"]``, kept with the checkpoint) would pass it, except the first of a session, and an epoch
    that reaches it is dropped half way: the checkpoint stays at the end of the previous one.
    """
    stopping = epochs is None
    if stopping == (internal is None):
        raise ValueError("either a stopping set or a fixed number of epochs")
    clock = {} if clock is None else clock
    torch.set_num_threads(THREADS)
    torch.manual_seed(seed)
    net = new_net(scaler, config, data.y.shape[1])
    optimizer = torch.optim.Adam(net.parameters(), lr=LR)
    rng = np.random.default_rng(seed)
    state = {"epoch": 0, "best": math.inf, "best_epoch": 0, "bad": 0, "best_weights": None, "history": []}
    if checkpoint is not None and Path(checkpoint).is_file():
        saved = torch.load(checkpoint, weights_only=True)
        if saved["key"] != key:
            raise ValueError(f"{Path(checkpoint).name}: checkpoint of another training")
        net.load_state_dict(saved["model"])
        optimizer.load_state_dict(saved["optimizer"])
        torch.set_rng_state(saved["torch_rng"])
        rng.bit_generator.state = saved["numpy_rng"]
        state = {name: saved[name] for name in state}
        clock["slowest"] = max(saved["slowest"], clock.get("slowest", 0.0))
    y, valid = torch.from_numpy(data.y), torch.from_numpy(data.valid)
    limit = RETRY_MAX_EPOCHS if stopping else int(epochs)
    while state["epoch"] < limit and not (stopping and state["bad"] >= PATIENCE):
        started = time.monotonic()
        estimate = SAFETY * clock.get("slowest", 0.0) if clock.get("trained") else 0.0
        if deadline is not None and (started >= deadline or started + estimate > deadline):
            return None
        net.train()
        order = rng.permutation(len(data))
        for start in range(0, len(order), BATCH):
            if deadline is not None and time.monotonic() >= deadline:
                clock["slowest"] = max(time.monotonic() - started, clock.get("slowest", 0.0))
                log(f"{key} epoch {state['epoch'] + 1} cut by the session: it will be run again")
                return None
            rows = order[start:start + BATCH]
            seq, static = batch(data, rows, scaler, masked=True)
            logits = net(torch.from_numpy(seq), torch.from_numpy(static))
            pairs = valid[rows]
            loss = nn.functional.binary_cross_entropy_with_logits(logits[pairs], y[rows][pairs])
            if not torch.isfinite(loss):
                raise NonFiniteLoss(f"{key}: training loss {loss.item()} in epoch {state['epoch'] + 1}")
            optimizer.zero_grad()
            loss.backward()
            nn.utils.clip_grad_norm_(net.parameters(), CLIP_NORM)
            optimizer.step()
        state["epoch"] += 1
        if stopping:
            loss = _bce(net, internal, scaler)
            if not math.isfinite(loss):
                raise NonFiniteLoss(f"{key}: 2023 loss {loss} in epoch {state['epoch']}")
            state["history"].append(loss)
            if loss < state["best"] - MIN_DELTA:
                state.update(best=loss, best_epoch=state["epoch"], bad=0,
                             best_weights={n: v.clone() for n, v in net.state_dict().items()})
            else:
                state["bad"] += 1
        seconds = time.monotonic() - started
        clock["slowest"] = max(seconds, clock.get("slowest", 0.0))
        clock["trained"] = clock.get("trained", 0) + 1
        if checkpoint is not None:
            _save(Path(checkpoint), {"key": key, "slowest": clock["slowest"], "model": net.state_dict(), "optimizer": optimizer.state_dict(),
                                     "torch_rng": torch.get_rng_state(), "numpy_rng": rng.bit_generator.state,
                                     **state})
        log(f"{key} epoch {state['epoch']} {seconds:.0f} s" + (f" 2023 {state['history'][-1]:.6f}" if stopping else ""))
    if stopping:
        net.load_state_dict(state["best_weights"])
    return {"weights": _weights(net), "epochs": state["best_epoch"] if stopping else state["epoch"],
            "ran": state["epoch"], "history": state["history"],
            "hit_cap": bool(stopping and state["bad"] < PATIENCE)}


# --------------------------------------------------------------------------- jobs of the closed inventory
def jobs(stage: str, satellite: bool, nstar: Mapping[str, str] | None = None,
         configs: Mapping[str, Mapping] | None = None, epochs: Mapping | None = None) -> list[dict]:
    """The trainings of one stage.  ``secondary`` and ``refit`` only for a hazard whose N* is (d) or (e), with
    its configuration; ``refit`` takes ``epochs[(variant, hazard)][seed]`` (protocol 8.3, 8.4)."""
    if stage == "ladder":
        return [{"stage": stage, "variant": v.name, "hazard": v.hazard, "config": dict(c), "seed": seed}
                for v in ladder.MAIN for c in ladder.GRU_GRID for seed in ladder.GRU_SEEDS]
    variants = ladder.secondaries(satellite)
    if stage == "refit":
        variants = (*ladder.MAIN, *variants)
    elif stage != "secondary":
        raise ValueError(f"unknown stage {stage}")
    out = []
    for v in variants:
        if nstar[v.hazard] not in ("d", "e"):
            continue
        for seed in ladder.GRU_SEEDS:
            job = {"stage": stage, "variant": v.name, "hazard": v.hazard, "config": dict(configs[v.hazard]),
                   "seed": seed}
            if stage == "refit":
                job["epochs"] = int(epochs[v.name, v.hazard][seed])
            out.append(job)
    return out


def job_id(job: Mapping) -> str:
    config = job["config"]
    return (f"{job['stage']}_{job['variant']}_{job['hazard']}_h{config['hidden']}_"
            f"p{round(100 * config['dropout'])}_s{job['seed']}")


def variant_of(job: Mapping) -> ladder.Variant:
    return next(v for v in (*ladder.MAIN, *ladder.SECONDARY)
                if (v.name, v.hazard) == (job["variant"], job["hazard"]))


def _pack(weights: Mapping, scaler: Mapping) -> dict[str, np.ndarray]:
    return {**{f"w:{n}": v for n, v in weights.items()},
            **{f"s:{part}:{n}": v for part, values in scaler.items() for n, v in values.items()}}


def read_weights(path: Path) -> tuple[dict, dict]:
    """``(weights, scaler)`` of a job, without unpickling anything."""
    weights, scaler = {}, {"step": {}, "static": {}}
    with np.load(path, allow_pickle=False) as stored:
        for name in stored.files:
            kind, _, rest = name.partition(":")
            if kind == "w":
                weights[rest] = stored[name]
            else:
                part, _, field = rest.partition(":")
                scaler[part][field] = stored[name]
    return weights, scaler


def prediction_frame(data: Samples, p: np.ndarray, variant: ladder.Variant) -> pd.DataFrame:
    """Predictions of (d) laid out as those of the other rungs, one row per case."""
    parts = []
    sites = np.array(PHASE7_AIRPORTS)[data.airport]
    for j, lead in enumerate(variant.leads):
        keep = data.valid[:, j]
        cases = pd.DataFrame({"icao": sites[keep].astype(object), "t0": data.t0[keep],
                              "daily_present": data.daily_present[keep, j]})
        parts.append(ladder.prediction_frame(cases, data.y[keep, j], p[keep, j], variant, "d", lead))
    return pd.concat(parts, ignore_index=True)


def run_job(job: Mapping, tables: Mapping[str, Path], out: Path, checkpoints: Path, record: Mapping, *,
            end: float | None = None, clock: dict | None = None, cache: dict | None = None,
            log: Callable[[str], None] = print) -> bool:
    """One training as one folder of ``out``: weights, 2023 and 2024 predictions (none for a refit) and a manifest
    that pins them.  A folder already there is kept, if it comes from the same inputs, code and environment.  False
    if the session, which ends at ``end`` (``time.monotonic``), ran out of time: training stops, and predictions
    wait for the next session, when less than the reserve is left."""
    name = job_id(job)
    unit = Path(out) / name
    identity = {"job": dict(job), "inputs": dict(record), "code_sha256": code_sha256(),
                "torch": torch.__version__.split("+")[0], "environment": environment()}
    key = json.dumps(identity, sort_keys=True)
    if unit.is_dir():
        done = ladder.read_unit(unit)
        if json.dumps({k: done[k] for k in identity}, sort_keys=True) != key:
            raise ValueError(f"{name}: already there, from other inputs, code or environment")
        return True
    variant = variant_of(job)
    refit = job["stage"] == "refit"
    clock = {} if clock is None else clock
    deadline = None if end is None else end - max(RESERVE_S, 1.5 * clock.get("publish", 0.0))
    if deadline is not None and time.monotonic() >= deadline:
        return False
    cache = {} if cache is None else cache
    if cache.get("variant") != (variant, refit):
        cache.clear()
        cache["variant"] = variant, refit
        cache["fit"] = samples(tables, variant, "refit" if refit else "train")
        cache["scaler"] = fit_scaler(cache["fit"])
        if not refit:
            cache["internal"] = samples(tables, variant, "internal")
            cache["validation"] = samples(tables, variant, "validation")
    data, scaler = cache["fit"], cache["scaler"]
    result = train(data, scaler, job["config"], job["seed"], internal=None if refit else cache["internal"],
                   epochs=job.get("epochs"), checkpoint=Path(checkpoints) / f"{name}.pt", key=key,
                   deadline=deadline, clock=clock, log=log)
    if result is None or (deadline is not None and time.monotonic() >= deadline):
        return False  # the checkpoint keeps what was trained
    publishing = time.monotonic()
    staging = unit.with_name(f".{name}.staging")
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    np.savez(staging / "weights.npz", **_pack(result["weights"], scaler))
    if not refit:
        for part in ("internal", "validation"):
            p = infer(result["weights"], job["config"], scaler, cache[part])
            prediction_frame(cache[part], p, variant).to_parquet(staging / f"{part}.parquet", index=False,
                                                                 compression="zstd")
    files = {path.name: sha256_file(path) for path in sorted(staging.iterdir())}
    (staging / ladder.MANIFEST).write_text(json.dumps({
        **identity, **{k: result[k] for k in ("epochs", "ran", "history", "hit_cap")}, "fit_emissions": len(data),
        "files": files}, indent=2, sort_keys=True) + "\n")
    staging.replace(unit)
    (Path(checkpoints) / f"{name}.pt").unlink(missing_ok=True)
    clock["publish"] = max(time.monotonic() - publishing, clock.get("publish", 0.0))
    return True


def run_kernel(data: Path, working: Path, previous: Path | None, todo: Sequence[Mapping], *, dataset_sha256: str,
               started: float | None = None, session_s: float = SESSION_S, log: Callable[[str], None] = print) -> int:
    """One Kaggle session: the jobs of one kernel, one at a time, on the checked upload ``data``, which must be the
    dataset the kernel was built for.  ``previous`` is searched for the output of an earlier session; ``started``
    (``time.monotonic``) is when the session began.  0 finished, 130 time up (run again)."""
    if torch.__version__.split("+")[0] != TORCH_VERSION:
        raise RuntimeError(f"torch {torch.__version__}: the fit needs {TORCH_VERSION}")
    end = (time.monotonic() if started is None else started) + session_s
    dataset = gru_data.identity(data)  # nothing of 2025+ is ever fitted on
    if dataset["dataset_sha256"] != dataset_sha256:
        raise ValueError("the dataset attached is not the one this kernel was built for")
    manifest = gru_data.check_export(data)
    record = {**{key: manifest[key] for key in gru_data.RECORD_KEYS}, **dataset}
    root = Path(working) / "gru"
    if previous is not None:
        found = sorted(p for p in Path(previous).rglob("gru") if (p / "jobs").is_dir() or (p / "checkpoints").is_dir())
        if len(found) > 1:
            raise RuntimeError("more than one earlier output attached")
        for source in found:
            log(f"resuming from {source}")
            shutil.copytree(source, root, dirs_exist_ok=True)
    tables = {site: Path(data) / f"{site}.parquet" for site in PHASE7_AIRPORTS}
    # the slowest epoch and publication of every session so far; the epochs of this one start at none
    stored = root / "clock.json"
    clock, cache = (json.loads(stored.read_text()) if stored.is_file() else {}), {}
    clock["trained"] = 0
    for job in todo:
        done = run_job(job, tables, root / "jobs", root / "checkpoints", record, end=end, clock=clock,
                       cache=cache, log=log)
        root.mkdir(parents=True, exist_ok=True)
        stored.write_text(json.dumps({k: v for k, v in clock.items() if k != "trained"}) + "\n")
        if not done:
            return 130
    return 0


def measure_speed(batches: int = 40, samples_per_epoch: int = 2_500_000, n_step: int = 200,
                  n_static: int = 50) -> list[dict]:
    """Seconds per training batch with random tensors: the speed of the machine, not a fit."""
    torch.set_num_threads(THREADS)
    torch.manual_seed(0)
    seq, static = torch.randn(BATCH, STEPS, n_step), torch.randn(BATCH, n_static)
    y = (torch.rand(BATCH, len(ft.LEADS)) < 0.1).float()
    out = []
    for hidden in sorted({c["hidden"] for c in ladder.GRU_GRID}):
        net = Net(n_step, n_static, hidden, 0.2, len(ft.LEADS))
        optimizer = torch.optim.Adam(net.parameters(), lr=LR)
        started = time.perf_counter()
        for _ in range(batches):
            optimizer.zero_grad()
            nn.functional.binary_cross_entropy_with_logits(net(seq, static), y).backward()
            nn.utils.clip_grad_norm_(net.parameters(), CLIP_NORM)
            optimizer.step()
        each = (time.perf_counter() - started) / batches
        out.append({"hidden": hidden, "seconds_per_batch": each,
                    "seconds_per_epoch_network_only": each * samples_per_epoch / BATCH})
    return out


# --------------------------------------------------------------------------- the model of one hazard
def predict(model: Mapping, frame: pd.DataFrame, targets: pd.DataFrame, size: int = INFER_BLOCK) -> pd.DataFrame:
    """The path of the test and of live use: the mean of the three seeds for the emissions ``targets`` (icao, t0).

    ``frame`` holds base-table or live rows (icao, t0 and the features) of those emissions and of the 11 half hours
    before each; without any of them there is no prediction (:class:`MissingHistory`).  Returns ``icao, t0, lead, p``.
    """
    variant = variant_of(model)
    t0_wanted = pd.DatetimeIndex(targets["t0"]).as_unit("ns")
    chosen = []
    for site in PHASE7_AIRPORTS:
        wanted = t0_wanted[(targets["icao"] == site).to_numpy()]
        if not len(wanted):
            continue
        rows = frame.loc[frame["icao"] == site].reset_index(drop=True)
        have = pd.DatetimeIndex(rows["t0"]).as_unit("ns")
        lacking = (_sequences(have, wanted) < 0).sum(axis=1)
        if lacking.any():
            worst = int(np.argmax(lacking > 0))
            raise MissingHistory(
                f"{site} {wanted[worst]:%Y-%m-%d %H:%M}: {int(lacking[worst])} of the {STEPS} half hours up to t0 are "
                "not in the frame; rung (d) needs the 11 earlier ones (live history is not built yet)")
        chosen.append((site, rows, have.get_indexer(wanted)))
    if sum(len(at) for *_, at in chosen) != len(targets):
        raise ValueError("an emission to predict of an unknown airport")
    out = []
    for site, rows, at in chosen:
        for start in range(0, len(at), size):
            mine = at[start:start + size]
            nothing = np.zeros((len(mine), len(model["leads"])), bool)
            data = _assemble([(site, rows, mine, nothing.astype(np.float32), nothing, nothing)], variant)
            p = sum(infer(model["seeds"][seed], model["config"], model["scaler"], data, size)
                    for seed in ladder.GRU_SEEDS) / len(ladder.GRU_SEEDS)
            out += [pd.DataFrame({"icao": site, "t0": data.t0, "lead": lead, "p": p[:, j]})
                    for j, lead in enumerate(model["leads"])]
    return pd.concat(out, ignore_index=True)


def predict_batch(model: Mapping, batch) -> pd.DataFrame:
    """The way in of the emitter (``live.Batch``).  A batch holds only the current emission, so for now this always
    raises :class:`MissingHistory`: the live history is pending, only if N* is (d) or (e)."""
    frame = batch.features.reset_index().assign(t0=batch.t0)
    return predict(model, frame, frame[["icao", "t0"]])

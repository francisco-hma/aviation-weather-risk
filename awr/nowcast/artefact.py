"""The frozen N* at work: the predictor of the opening and the artefact of the live emitter (protocol 11; T10).

Both load only files pinned in ``frozen_choices.json``, and nothing is unpickled before its SHA-256 has been checked
on the very bytes that are loaded.  Rungs: (b) and (c) through ``ladder.predict_frame``; (d) through ``gru.predict``;
(e) the mean of the three, in that order, as ``ensemble.publish_e``; (a) is P and has no file.
"""
from __future__ import annotations

import io
import json
from collections.abc import Callable
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from awr.nowcast import ladder, live, opening, refs
from awr.nowcast.evaluate import HEADLINE
from awr.nowcast.tramo import CUT_DELAY

PREDICTOR = "awr.nowcast.artefact:opening_factory"
LIVE = "awr.nowcast.artefact:live_factory"
STEPS_BEFORE = live.HISTORY_STEPS  # the half hours before t0 that (d) reads
LAT_METAR = pd.Timedelta(minutes=opening.LAT_METAR_MIN)
# model id -> (event of its predictions, series), as ``MODEL_OUTPUT`` of scripts/phase8_open_test.py
MODEL_OUTPUT = {
    "wind": {"N": ("wind", "N"), "N_noL2": ("wind", "N_noL2"), "N_3h": ("wind3h", "N"), "N_sens": ("wind", "N_sens")},
    "fog": {"N": ("v800", "N"), "N_noL2": ("v800", "N_noL2"), "N_V1500": ("v1500", "N"), "N_sens": ("v800", "N_sens")},
}


class ArtefactError(RuntimeError):
    pass


def pinned_bytes(frozen: dict, file: Callable[[str], Path], key: str) -> bytes:
    """The bytes of a pinned file, only if they are the pinned ones."""
    data = Path(file(key)).read_bytes()
    if opening.sha_bytes(data) != frozen["files"].get(key):
        raise ArtefactError(f"{key}: not the file pinned in frozen_choices.json")
    return data


def load_joblib(data: bytes, digest: str, what: str):
    """Unpickle bytes only once they are known to be the expected ones."""
    if opening.sha_bytes(data) != digest:
        raise ArtefactError(f"{what}: differs from its SHA-256; not loaded")
    return joblib.load(io.BytesIO(data))


def check_live_pins(paths: opening.Paths, frozen: dict) -> None:
    """Before anything is inferred: the code, and the static inputs the live path uses, are the frozen ones.  Neither
    the version of the environment nor anything of the custody is looked at."""
    files = frozen["files"]
    static = {opening.E4_KEY, opening.AIP_KEY, opening.ETOPO_KEY} | {
        key for key in files if "/sat_extract/" not in key and key != opening.FOG_A0_KEY}
    pinned = [(name, paths.repo / name, digest) for name, digest in frozen["code_sha256"].items()]
    pinned += [(key, paths.file(key), files.get(key)) for key in sorted(static)]
    changed = [name for name, path, digest in pinned if not path.is_file() or opening.sha(path) != digest]
    if changed:
        raise ArtefactError(f"not what the freeze pinned, nothing is emitted: {changed}")
    try:
        opening.check_wind_events(paths, frozen)
    except opening.OpeningRefused as error:
        raise ArtefactError(str(error)) from None


def load_models(frozen: dict, file: Callable[[str], Path]) -> dict:
    """``{hazard: {model id: {rung: model}}}`` of every pinned file; each id holds the components of N*."""
    out: dict = {}
    for hazard, by_id in frozen["models"].items():
        needed = set(opening.COMPONENTS[frozen["n_star_rung"][hazard]])
        out[hazard] = {}
        for name, keys in by_id.items():
            found = {}
            for key in keys:
                model = load_joblib(pinned_bytes(frozen, file, key), frozen["files"][key], key)
                found["d" if "seeds" in model else next(iter(model.values()))["rung"]] = model
            if set(found) != needed:
                raise ArtefactError(f"{hazard} {name}: rungs {sorted(found)}, N* needs {sorted(needed)}")
            out[hazard][name] = found
    return out


def _regression(model: dict, frame: pd.DataFrame) -> pd.DataFrame:
    """(b) or (c): ``icao, t0, lead, p`` of every row of ``frame``."""
    return pd.concat([pd.DataFrame({"icao": frame["icao"].to_numpy(), "t0": frame["t0"].to_numpy(), "lead": lead,
                                    "p": ladder.predict_frame(model[lead], frame)}) for lead in sorted(model)],
                     ignore_index=True)


def _utc_rows(frame: pd.DataFrame) -> pd.DataFrame:
    return frame.assign(t0=pd.to_datetime(frame["t0"], utc=True).dt.as_unit("ns")).set_index(
        ["icao", "t0", "lead"])


def n_star(rung: str, components: dict, frame: pd.DataFrame, history: Callable[[dict], pd.DataFrame]) -> pd.DataFrame:
    """``icao, t0, lead, p`` of N* of one model id.  ``history(model)`` runs (d)."""
    if rung in ("b", "c"):
        return _regression(components[rung], frame)
    if rung == "d":
        return history(components["d"])
    network = _utc_rows(history(components["d"]))
    parts = [_utc_rows(_regression(components[r], frame)).loc[network.index, "p"].to_numpy(float) for r in ("b", "c")]
    mean = (parts[0] + parts[1] + network["p"].to_numpy(float)) / 3
    return network.assign(p=mean).reset_index()


class OpeningPredictor:
    """``predict(icao, table)`` of ``scripts/phase8_open_test.py``."""

    def __init__(self, frozen: dict, file: Callable[[str], Path]):
        self.rungs = frozen["n_star_rung"]
        self.models = load_models(frozen, file)

    def predict(self, site: str, table: pd.DataFrame) -> pd.DataFrame:
        out = []
        for hazard, by_id in self.models.items():
            rung = self.rungs[hazard]
            if rung == "a":
                continue
            for name, components in by_id.items():
                event, series = MODEL_OUTPUT[hazard][name]
                rows = n_star(rung, components, table, lambda model: self._network(model, table))
                out.append(rows.assign(event=event, series=series))
        columns = ["icao", "t0", "lead", "event", "series", "p"]
        return pd.concat(out, ignore_index=True)[columns] if out else pd.DataFrame(columns=columns)

    @staticmethod
    def _network(model: dict, table: pd.DataFrame) -> pd.DataFrame:
        """(d) for the emissions of ``table`` that have their 11 earlier half hours in it."""
        from awr.nowcast import gru

        keep = np.ones(len(table), bool)
        have = pd.MultiIndex.from_arrays([table["icao"], table["t0"]])
        for step in range(1, STEPS_BEFORE + 1):
            keep &= pd.MultiIndex.from_arrays([table["icao"], table["t0"] - step * live.STEP]).isin(have)
        return gru.predict(model, table, table.loc[keep, ["icao", "t0"]])


def opening_factory(frozen: dict, file: Callable[[str], Path]) -> OpeningPredictor:
    return OpeningPredictor(frozen, file)


def history_frame(batch: live.Batch) -> tuple[pd.DataFrame, pd.DataFrame]:
    """``(rows, targets)`` for ``gru.predict``: the earlier half hours plus the row of t0, and the airports that have
    all of them."""
    issue = batch.features.reset_index().assign(t0=batch.t0)
    if batch.history is None:
        return issue, issue.iloc[:0][["icao", "t0"]]
    rows = pd.concat([batch.history, issue], ignore_index=True)
    return rows, issue.loc[~issue["icao"].isin(live.lacking_history(batch)), ["icao", "t0"]]


class LiveArtifact:
    """``live.Artifact``: the headline series of both hazards, N* of 3 h and N, C and P of V1500."""

    def __init__(self, paths: opening.Paths):
        raw = paths.frozen.read_bytes()
        self.sha256 = opening.sha_bytes(raw)
        frozen = json.loads(raw)
        self.rungs = frozen["n_star_rung"]
        self.satellite = frozen["satellite"]["branch"] != "none"
        check_live_pins(paths, frozen)
        self.models = load_models(frozen, paths.file)
        keys = frozen["references"]
        for key in (*keys.values(), opening.REFS_MANIFEST_KEY):
            pinned_bytes(frozen, paths.file, key)
        self.maps = json.loads(pinned_bytes(frozen, paths.file, keys["maps"]))
        folder = paths.file(keys["climatology"]).parent
        self.ptables, self.climatology = ladder.load_refs(folder, LAT_METAR, opening.ARTEFACT_CUT)

    def _model(self, hazard: str, name: str, batch: live.Batch, frame: pd.DataFrame) -> pd.Series:
        """N* of one model id, indexed by (icao, lead)."""
        def network(model):
            from awr.nowcast import gru

            rows, targets = history_frame(batch)
            if targets.empty:  # no airport has its 11 earlier half hours: no (d) and no (e)
                return pd.DataFrame({"icao": pd.Series(dtype=object), "t0": pd.Series(dtype="datetime64[ns, UTC]"),
                                     "lead": pd.Series(dtype="int64"), "p": pd.Series(dtype=float)})
            return gru.predict(model, rows, targets)

        rows = n_star(self.rungs[hazard], self.models[hazard][name], frame, network)
        return rows.set_index(["icao", "lead"])["p"]

    def _cases(self, batch: live.Batch) -> pd.DataFrame:
        """One row per airport, event and lead, with the state at ``t_cut`` by the live rule."""
        cutoff = batch.t0 - CUT_DELAY
        rows = []
        for icao in batch.features.index:
            state = refs.metar_state(icao, batch.metar[icao], [cutoff], LAT_METAR, live=True).iloc[0]
            rows += [(icao, event, batch.t0, lead, float(state[event])) for event in refs.EVENTS
                     for lead in range(1, 7)]
        return pd.DataFrame(rows, columns=["icao", "event", "t0", "lead", "state"])

    def predict(self, batch: live.Batch) -> pd.DataFrame:
        frame = batch.features.reset_index().assign(t0=batch.t0)
        cases = self._cases(batch)
        cases["C"] = refs.climatology_at(self.climatology, cases)
        cases["P"] = refs.persistence_at(self.ptables, self.climatology, cases)["p"].to_numpy(float)
        logits = {(r.icao, r.risk, int(r.lead), r.series): r.logit for r in batch.daily.itertuples()}
        out = []

        def add(part, risk, event, series, p):
            out.append(pd.DataFrame({"icao": part["icao"].to_numpy(), "lead": part["lead"].to_numpy(), "risk": risk,
                                     "event": event, "series": series, "p": np.asarray(p, float)}))

        def modelled(part, hazard, name):
            if name not in self.models[hazard]:
                return np.full(len(part), np.nan)
            values = self._model(hazard, name, batch, frame)
            return values.reindex(pd.MultiIndex.from_frame(part[["icao", "lead"]])).to_numpy(float)

        for hazard, headline in HEADLINE.items():
            persistence = self.rungs[hazard] == "a"
            part = cases.loc[cases["event"] == headline]
            p_n = part["P"].to_numpy() if persistence else modelled(part, hazard, "N")
            # without satellite N* has no L2 to drop (annex L9); with it the model without L2 must be there
            if persistence or not self.satellite:
                without = p_n
            else:
                without = self._model(hazard, "N_noL2", batch, frame).reindex(
                    pd.MultiIndex.from_frame(part[["icao", "lead"]])).to_numpy(float)
            add(part, hazard, headline, "N", p_n)
            add(part, hazard, headline, "N_noL2", without)
            add(part, hazard, headline, "C", part["C"])
            add(part, hazard, headline, "P", part["P"])
            for series in ("B", "A0"):
                x = pd.DataFrame({"x": [logits.get((i, hazard, lead, series), np.nan)
                                        for i, lead in zip(part["icao"], part["lead"])]}, index=part.index)
                fitted = self.maps.get(f"D_{series}_{hazard}")
                add(part, hazard, headline, f"D_{series}",
                    np.full(len(part), np.nan) if fitted is None else refs.apply_map(fitted, part, x))
        long = cases.loc[(cases["event"] == "wind") & (cases["lead"] >= 3)]
        add(long, "wind", "wind3h", "N", np.full(len(long), np.nan) if self.rungs["wind"] == "a"
            else modelled(long, "wind", "N_3h"))
        low = cases.loc[cases["event"] == "v1500"]
        add(low, "fog", "v1500", "N", low["P"] if self.rungs["fog"] == "a" else modelled(low, "fog", "N_V1500"))
        add(low, "fog", "v1500", "C", low["C"])
        add(low, "fog", "v1500", "P", low["P"])
        return pd.concat(out, ignore_index=True)


def live_artifact(paths: opening.Paths) -> LiveArtifact:
    opening.check_paths(paths)
    return LiveArtifact(paths)


def live_factory() -> LiveArtifact:
    """``phase8_emit.py --artifact awr.nowcast.artefact:live_factory``."""
    return live_artifact(opening.REAL)

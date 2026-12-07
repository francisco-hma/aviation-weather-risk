#!/usr/bin/env python3
"""The prospective opening of the nowcast window, gate G6 (see ``awr/nowcast/window.py``), and its rehearsal.

``--check`` (default)  rules record, day 0, authorisation and calendar; reads no label and writes nothing.
``--pins``             prints the rules record as this checkout gives it (the coordinator completes it).
``--seal-rules FILE``  after the milestones of protocol 15.3 and before day 0: copies the completed record to the
                       receipts working copy and asks both authorities for its stamp (sends a hash).
``--fix-day0``         writes ``window_day0.json`` once, with the manifest and stamps of the first emission after
                       the sealed rules.
``--rehearsal NAME [--start SLOT]``  the same pipeline over a rehearsal attempt (``phase8_rehearsal.py``), with
                       SYNTHETIC labels: no report is downloaded or read.  It counts for nothing; writes under the
                       folder of the attempt.
``--final``            the opening.  Not before day 322 + 6 h + 3 days, and with the G6 authorisation of the author.
``--final --resume R`` resumes an interrupted opening with the same records; R is written down.

Order of the opening: records, authorisation, calendar and room -> receipts (index stamps, snapshot of the commit
blobs, chain, every stamp) and 5 % reproduction audit over that snapshot, without labels -> reservation (``window_opened.json``) ->
cases from the sealed manifests, hashed -> IEM download (whole and month by month, kept once) -> labels -> blind counter (never reads a probability)
-> contrasts, families and descriptive verification in ``results/phase8/window/``.

``--final`` and ``--rehearsal`` fetch the receipts branch and read the push records with the token of ``gh``.
"""
from __future__ import annotations

import argparse
import fcntl
import importlib
import importlib.util
import json
import shutil
import sys
import time
from collections.abc import Callable, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.special import expit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from awr.config import DATA_DIR  # noqa: E402
from awr.custody import PHASE7_AIRPORTS  # noqa: E402
from awr.nowcast import evaluate, live, opening, verification, window  # noqa: E402
from awr.nowcast import receipts_nc as nc  # noqa: E402
from awr.nowcast import rehearsal as rh  # noqa: E402
from awr.nowcast import taf as official_taf  # noqa: E402
from awr.nowcast.asof import LAT_METAR  # noqa: E402
from awr.nowcast.labels import report_events  # noqa: E402
from awr.nowcast.metar_text import Report, from_iem  # noqa: E402
from awr.nowcast.opening import OpeningRefused  # noqa: E402
from awr.nowcast.refs import metar_state  # noqa: E402
from awr.nowcast.solar import airport_point, solar_position  # noqa: E402
from awr.nowcast.tramo import CUT_DELAY, utc  # noqa: E402
from awr.sources import metar  # noqa: E402


def _sibling(name: str):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # its dataclasses look themselves up
    spec.loader.exec_module(module)
    return module


test_opening = _sibling("phase8_open_test")  # the label of a key, as in the closed test

SERIES = (*evaluate.SERIES, "TAF")
SEALED_SERIES = (*live.SERIES, *live.OPTIONAL_SERIES)
TAF_SENSITIVITY = {0.3: "TAF_tempo03", 0.7: "TAF_tempo07"}  # TAF protocol 5: descriptive, recomputed from the texts
CASE_COLUMNS = ["hazard", "icao", "event", "t0", "lead", "valid", "state", "night",
                *(f"has_{name}" for name in SERIES), "version", "receipt"]
UNKNOWN_PROVIDERS = {"ifs": "unknown", "gefs": "unknown", "satellite": "MSG L2"}
# What the rehearsal assumes where the freeze does not exist yet; its figures count for nothing.
REHEARSAL_CHOICES = {"rival": {"wind": "D_B", "fog": "D_B"}, "n_star_rung": {"wind": "b", "fog": "b"},
                     "models": {h: {"N": [], "N_noL2": []} for h in evaluate.HAZARDS}, "satellite": {"branch": "l2"}}
OUTPUTS = ("emissions.csv", "blocks.csv", "cells.csv", "coverage.csv", "exclusions.csv", "contrasts.csv",
           "metrics.csv", "reliability.csv", "scores.csv", "star.csv", "reconstructed.csv", "taf_sensitivity.csv",
           "summary.json")


@dataclass(frozen=True)
class Hooks:
    """Replaceable only outside the real layout."""

    now: Callable[[], pd.Timestamp] = lambda: pd.Timestamp.now("UTC")
    fetch: Callable = metar.fetch  # (airport, first day, last day) -> IEM CSV
    sleep: Callable[[float], None] = time.sleep
    http_get: Callable | None = None
    artifact: Callable | None = None  # () -> the artefact; None: the factory the day-0 record names
    config: nc.Config | None = None
    n_boot: int = evaluate.sg.N_BOOT
    resources: Callable | None = None


REAL_HOOKS = Hooks()


def load_artifact(spec: str, sha256: str, hooks: Hooks):
    if hooks.artifact is None:
        module, _, name = spec.partition(":")
        artifact = getattr(importlib.import_module(module), name)()
    else:
        artifact = hooks.artifact()
    if artifact.sha256 != sha256:
        raise OpeningRefused("the artefact is not the one that emitted: its SHA-256 differs")
    return artifact


# --------------------------------------------------------------------------- cases, from the sealed manifests
def _taf_again(snapshot: window.Snapshot, manifest: dict) -> dict:
    """``{(tempo, hazard, airport, lead): p}`` with the other TEMPO weights, from the capture the manifest names.  A
    response, or the text of an airport, whose SHA-256 is not the sealed one is not used."""
    if "taf_reports" not in manifest:  # sealed before the series existed: no record of the texts
        return {}
    used = manifest["taf_used"]
    relative = live._relative("inputs", used["slot"]) if used else None
    if not (relative and snapshot.has(relative)):
        return {}
    body = (json.loads(snapshot.read(relative))["taf_capture"] or {}).get("body")
    if body is None or live._sha(body.encode()) != manifest["hashes"]["taf"]:
        return {}
    out = {}
    for tempo in TAF_SENSITIVITY:
        values, reports = official_taf.probabilities(body, manifest["keys"], utc(manifest["t0"]), tempo=tempo)
        out.update({(tempo, *key): p for key, p in values.items()
                    if reports[key[1]]["sha256"] == manifest["taf_reports"][key[1]]["sha256"]})
    return out


def _emission(snapshot: window.Snapshot, row, register: dict, satellite: bool) -> tuple[list[dict], dict]:
    """The candidate keys of one emission with their sealed probabilities, state at emission and what stands
    between each and the confirmatory contrasts; and which inputs the emission lacked."""
    data = snapshot.read(live._relative("manifest", row.slot))
    if live._sha(data) != row.manifest_sha256:
        raise OpeningRefused(f"{row.slot}: the manifest is not the one verified")
    manifest = json.loads(data)
    relative = live._relative("inputs", row.slot)
    inputs = None
    if snapshot.has(relative) and snapshot.batch[relative] == manifest["hashes"]["inputs"]:
        inputs = json.loads(snapshot.read(relative))
    t0 = utc(manifest["t0"])
    states, daily = {}, {}
    if inputs:
        for icao in {r["icao"] for r in manifest["predictions"]}:
            reports = [Report(icao, observed, raw, kind, received, seen)
                       for observed, kind, received, seen, raw in inputs["airports"][icao]["reports"]]
            states[icao] = metar_state(icao, reports, [t0 - CUT_DELAY], LAT_METAR).iloc[0]
        daily = {(icao, risk, lead, series): value for icao, risk, lead, series, value in inputs["daily"]}
    leads = {int(k) for k in row.leads}
    again = _taf_again(snapshot, manifest)
    out = []
    for prediction in manifest["predictions"]:
        hazard, event, icao, lead = (prediction[k] for k in ("risk", "event", "icao", "lead"))
        if event == "wind3h" and lead < 3:
            continue
        receipt = "" if row.status == "sealed" else row.status
        if not receipt and inputs is None:
            receipt = "inputs_not_sealed"
        if not receipt and lead not in leads:
            receipt = "not_confirmatory"
        case = {"hazard": hazard, "icao": icao, "event": event, "t0": t0, "lead": lead,
                "version": window.case_version(register, manifest, icao, hazard, satellite),
                "valid": t0 + pd.Timedelta(hours=lead), "receipt": receipt,
                "state": float(states[icao]["wind" if event == "wind3h" else event]) if icao in states else np.nan}
        for name in SERIES:
            value = prediction["p"].get(name) if name in SEALED_SERIES else None
            if event == "wind3h" and name in ("raw_B", "raw_A0"):  # raw D of S5: the sealed daily logit at t_k
                logit = daily.get((icao, hazard, lead, name.removeprefix("raw_")))
                value = None if logit is None else float(expit(logit))
            case[f"p_{name}"] = np.nan if value is None else value
            case[f"has_{name}"] = value is not None
        for tempo, name in TAF_SENSITIVITY.items():  # the same cases as the sealed TAF, or none
            paired = event == live.HEADLINE[hazard] and case["has_TAF"]
            value = again.get((tempo, hazard, icao, lead)) if paired else None
            case[f"p_{name}"] = np.nan if value is None else value
        out.append(case)
    usable = [a["usable"] for a in inputs["airports"].values()] if inputs else []
    absent = {"satellite": bool(manifest["sat_missing"]),
              "metar": any(not all(u.values()) for u in usable),
              "daily": bool(inputs) and any(value is None for *_, value in inputs["daily"])}
    return out, absent


def build_cases(snapshot: window.Snapshot, emissions: pd.DataFrame, folder: Path, register: dict,
                satellite: bool) -> tuple[dict, dict]:
    """``cases_YYYYMM.parquet`` of every emission with a verified index and a stamp.  No label."""
    folder.mkdir(parents=True, exist_ok=True)
    used = emissions.loc[emissions["status"] != "unsealed"].sort_values("slot")
    files, missing = {}, {"emissions": len(used), "satellite": 0, "metar": 0, "daily": 0}
    for month, part in used.groupby(used["slot"].str[:6]):
        rows = []
        for row in part.itertuples():
            cases, absent = _emission(snapshot, row, register, satellite)
            rows += cases
            for name, value in absent.items():
                missing[name] += value
        if not rows:
            continue
        frame = pd.DataFrame(rows)
        frame["night"] = False
        for icao, group in frame.groupby("icao"):
            frame.loc[group.index, "night"] = solar_position(*airport_point(icao), group["valid"])[1] < 0
        path = folder / f"cases_{month}.parquet"
        frame.to_parquet(path, index=False)
        files[month] = opening.sha(path)
    if not files:
        raise OpeningRefused("the window holds no case")
    return files, missing


# --------------------------------------------------------------------------- labels: IEM, once, after maturation
def _reports(text: str) -> pd.DataFrame:
    """The parsed archive without the lines whose report is missing: ``M`` never reaches the decoder."""
    frame = metar.parse_csv(text)
    return frame.loc[~frame["metar"].astype(str).str.strip().isin(("", "M"))]


def ingest(order: window.Order, cal: window.Calendar, hooks: Hooks) -> dict[str, pd.DataFrame]:
    """The IEM archive of the window, per airport after the calendar condition; a response found complete
    (:func:`window.iem_archive`) is written down with its hash and never asked again."""
    paths = window.require(order).paths
    first, last = cal.label_dates()
    out = {}
    for icao in PHASE7_AIRPORTS:
        window.require(order)
        path = paths.work / "iem" / f"{icao}.csv"
        done = opening.read_json(paths.opened, "opening record").get("iem", {})
        if icao in done:
            if not path.is_file() or opening.sha(path) != done[icao]["sha256"]:
                raise OpeningRefused(f"{icao}: the downloaded archive is not the one written down")
            out[icao] = _reports(path.read_text())
            continue

        def ask(a, b, icao=icao):
            window.require(order)
            hooks.sleep(metar.SLEEP_S)
            return hooks.fetch(icao, a, b)

        text = window.iem_archive(ask, icao, metar.COLUMNS, first, last)  # before its hash is written down
        out[icao] = _reports(text)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        window.record_step(order, iem={**done, icao: {"sha256": opening.sha(path), "first": str(first),
                                                      "last": str(last), "downloaded_utc": opening.now()}})
    return out


def write_labels(folder: Path, months: Sequence[str], reports: dict[str, pd.DataFrame]) -> dict:
    """``labels_YYYYMM.parquet``, row for row with the cases: the label of the last version of each report, and why a
    candidate key is not a case."""
    events = {icao: report_events(icao, sorted(from_iem(icao, frame), key=lambda r: r.observed_at))
              for icao, frame in reports.items()}
    files = {}
    for month in months:
        keys = pd.read_parquet(folder / f"cases_{month}.parquet", columns=["icao", "event", "valid", "state"])
        o, reason = np.full(len(keys), np.nan), np.full(len(keys), "", dtype=object)
        for icao in keys["icao"].unique():
            at = (keys["icao"] == icao).to_numpy()
            o[at], reason[at] = test_opening._site_labels(icao, events[icao], keys.loc[at])
        reason[keys["state"].isna().to_numpy()] = test_opening.NO_STATE
        path = folder / f"labels_{month}.parquet"
        pd.DataFrame({"o": o, "reason": reason}).to_parquet(path, index=False)
        files[month] = opening.sha(path)
    return files


def synthetic_labels(folder: Path, months: Sequence[str]) -> None:
    """For the rehearsal only: labels drawn at random; no report is read."""
    rng = np.random.default_rng(window.AUDIT_SEED)
    for month in months:
        keys = pd.read_parquet(folder / f"cases_{month}.parquet", columns=["state"])
        reason = np.where(keys["state"].isna(), test_opening.NO_STATE, "")
        pd.DataFrame({"o": (rng.random(len(keys)) < 0.1).astype(float), "reason": reason}).to_parquet(
            folder / f"labels_{month}.parquet", index=False)


def _batches(folder: Path, months: Sequence[str], hazard: str, columns: list[str]):
    """Cases of one hazard beside their labels, a month at a time.  ``reason``: what the receipts say, else the
    label's."""
    for month in months:
        cases = pd.read_parquet(folder / f"cases_{month}.parquet", columns=columns)
        labels = pd.read_parquet(folder / f"labels_{month}.parquet")
        if len(cases) != len(labels):
            raise OpeningRefused("labels and cases are not row for row")
        cases["o"], cases["reason"] = labels["o"].to_numpy(), labels["reason"].to_numpy()
        yield cases.loc[cases["hazard"] == hazard].reset_index(drop=True)


# --------------------------------------------------------------------------- blind counter and contrasts
def blind(folder: Path, months, choices: dict, cal: window.Calendar, out: Path) -> pd.DataFrame:
    """The blind counter over the sealed, confirmatory keys; no probability column is read."""
    counter = evaluate.BlindCounter(window.inventory(choices["rival"]), cal.anchor)
    for hazard in evaluate.HAZARDS:
        for batch in _batches(folder, months, hazard, CASE_COLUMNS):
            receipt = batch.pop("receipt")
            batch["reason"] = np.where(receipt != "", receipt, batch["reason"])
            counter.add(batch)
    counts = counter.cells()
    out.mkdir(parents=True, exist_ok=True)
    counts.to_csv(out / "cells.csv", index=False)
    counter.coverage().to_csv(out / "coverage.csv", index=False)
    counter.exclusions().to_csv(out / "exclusions.csv", index=False)
    return counts


def taf_sensitivity(scorer: evaluate.Scorer, counts: pd.DataFrame, anchor, n_boot: int) -> pd.DataFrame:
    """N* - TAF with the other TEMPO weights: estimate and nominal interval, no p-value and in no family.  Published
    only on exactly the cases of the main contrast, and where that one is reportable; ``n_without_text`` counts its
    cases whose sealed text could not be used."""
    main = counts.set_index("contrast_id")
    own, short = [], []
    for c in scorer.inventory:
        sums = scorer.merged(c["id"], evaluate.sg.BLOCK_DAYS)
        n = 0 if sums is None else int(sums["n"].sum())
        row = main.loc[f"TAF.{c['hazard']}"]
        short.append(int(row["n_cases"]) - n)  # its cases are a subset of those of the main contrast
        own.append({"contrast_id": c["id"], "n_cases": n, "reportable": bool(row["reportable"]) and not short[-1],
                    "units": row["units"]})
    table = evaluate.evaluate(scorer, pd.DataFrame(own), scorer.inventory, {}, anchor, n_boot, families={})
    table["tempo"] = [c["tempo"] for c in scorer.inventory]
    table["n_without_text"] = short
    table.loc[table["n_without_text"] > 0, ["brier_model", "brier_comparator"]] = np.nan
    return table[["contrast_id", "family", "hazard", "event", "model", "comparator", "tempo", "estimate", "ci_lo",
                  "ci_hi", "ci_label", "n_cases", "n_without_text", "brier_model", "brier_comparator", "verdict"]]


def score(folder: Path, months, counts, choices: dict, cal: window.Calendar, out: Path, extra: dict, *,
          usable: int, not_reproducible: bool, fog_descriptive: bool, n_boot: int) -> dict:
    """The window is descriptive as a whole below 30 usable blocks (protocol 15.4) or when it is not reproducible
    (15.2); the minimum sample of 3.2 stays per contrast ("n/r")."""
    whole = not_reproducible or usable < window.MIN_USABLE
    inventory = window.inventory(choices["rival"])
    na = window.not_applicable(choices, inventory)
    descriptive = frozenset(c["id"] for c in inventory
                            if whole or (fog_descriptive and c["hazard"] == "fog"))
    columns = [*CASE_COLUMNS, *(f"p_{name}" for name in (*SERIES, *TAF_SENSITIVITY.values()))]
    reconstructed = verification.Verification(cal.anchor)

    def load(hazard):
        for batch in _batches(folder, months, hazard, columns):
            again = batch.loc[(batch["receipt"] == "reconstructed") & (batch["reason"] == "")]
            if len(again):
                reconstructed.add(again)
            batch = batch.loc[(batch["receipt"] == "") & (batch["reason"] == "")]
            if len(batch):
                yield batch.reset_index(drop=True)

    described = verification.Verification(cal.anchor)
    sensitivity = evaluate.Scorer(
        [{**evaluate._entry(f"TAF.{hazard}.tempo_{tempo}", "descriptive", hazard, name), "tempo": tempo}
         for hazard in evaluate.HAZARDS for tempo, name in TAF_SENSITIVITY.items()], cal.anchor)
    scorer = evaluate.score_cases(load, inventory, cal.anchor, described, sensitivity)
    table = evaluate.evaluate(scorer, counts, inventory, na, cal.anchor, n_boot, window.FAMILIES, descriptive)
    success = evaluate.success(table, inventory)
    for hazard in evaluate.HAZARDS:
        if whole or (fog_descriptive and hazard == "fog"):
            success[hazard]["reading"] = evaluate.DESCRIPTIVE
    summary = {
        "period": "prospective window", **extra, "not_reproducible": not_reproducible,
        "fog_descriptive": fog_descriptive, "success": success, "not_applicable": na,
        "principal": table.loc[table["family"] == "principal",
                               ["contrast_id", "estimate", "p", "p_adj", "ci_lo", "ci_hi", "verdict", "note"]
                               ].to_dict("records"),
        **described.descriptives(), "crossing_lead_of_P_and_D_B": described.crossing(),
        "bootstrap": evaluate.sg.recipe(), "n_boot": n_boot,
    }
    out.mkdir(parents=True, exist_ok=True)
    table.to_csv(out / "contrasts.csv", index=False)
    taf_sensitivity(sensitivity, counts, cal.anchor, n_boot).to_csv(out / "taf_sensitivity.csv", index=False)
    described.metrics().to_csv(out / "metrics.csv", index=False)
    described.reliability().to_csv(out / "reliability.csv", index=False)
    described.scores(n_boot).to_csv(out / "scores.csv", index=False)
    described.star().to_csv(out / "star.csv", index=False)
    reconstructed.metrics().to_csv(out / "reconstructed.csv", index=False)  # descriptive only
    opening.write_json(out / "summary.json", json.loads(json.dumps(summary, default=float).replace("NaN", "null")))
    return summary


# --------------------------------------------------------------------------- receipts and audit, without labels
VERIFIED = ("emissions.csv", "receipts.json", "audit.json", "batch.json", "providers.json")


def verify(repo: Path, cfg: nc.Config, branch: str, cal: window.Calendar, artifact, hooks: Hooks, folder: Path,
           providers: dict, publish: Sequence[str] = (), anchor: str | None = None) -> None:
    """The snapshot of the batch and the files of :data:`VERIFIED` in ``folder``.  ``providers``: the initial
    versions; their later annexes are those of the remote commit that verifies the batch.  ``anchor``: SHA-256 of the
    manifest of day 0, in a verified index or not."""
    emissions, receipts, snapshot = window.verify_receipts(repo, cfg, branch, cal, folder / "snapshot",
                                                           publish=publish, http_get=hooks.http_get)
    first = emissions.loc[emissions["slot"] == live.slot_key(cal.first)]
    if list(first["artefact_sha256"]) != [artifact.sha256] or (
            anchor is not None and list(first["manifest_sha256"]) != [anchor]):
        raise OpeningRefused("the chain does not hold the emission of day 0")
    changes = [doc for _, doc in window.annexes(repo, "providers", receipts["remote_head"])]
    found = window.audit(snapshot, emissions, artifact)
    folder.mkdir(parents=True, exist_ok=True)
    window.status(emissions, found, artifact.sha256).to_csv(folder / "emissions.csv", index=False)
    opening.write_json(folder / "receipts.json", receipts)
    opening.write_json(folder / "audit.json", found)
    opening.write_json(folder / "batch.json", dict(snapshot.batch))
    opening.write_json(folder / "providers.json", {"initial": providers, "changes": changes})


def _verified(folder: Path) -> tuple[pd.DataFrame, dict, dict, window.Snapshot, dict]:
    emissions = pd.read_csv(folder / "emissions.csv", keep_default_na=False,
                            dtype={"slot": str, "leads": str, "chain_versions": str, "k7_authority": str})
    receipts, found, batch, providers = (opening.read_json(folder / f"{name}.json", name)
                                         for name in ("receipts", "audit", "batch", "providers"))
    register = window.provider_register(providers["initial"], providers["changes"])
    return emissions, receipts, found, window.Snapshot(folder / "snapshot", batch), register


def _blocks(emissions: pd.DataFrame, cal: window.Calendar, out: Path) -> int:
    table = window.blocks(cal, [utc(t) for t in emissions.loc[emissions["status"] == "sealed", "t0"]])
    out.mkdir(parents=True, exist_ok=True)
    table.to_csv(out / "blocks.csv", index=False)
    emissions.to_csv(out / "emissions.csv", index=False)
    return int(table["usable"].sum())


def _extra(emissions: pd.DataFrame, receipts: dict, found: dict, missing: dict, usable: int) -> dict:
    return {
        "receipts": receipts,
        "emissions": {str(k): int(v) for k, v in emissions["status"].value_counts().items()},
        "audit": {"universe": found["universe"], "sampled": len(found["sample"]),
                  "reconstructed": found["reconstructed"]},
        "missing_inputs": missing, "usable_blocks": usable, "blocks": window.WEEKS,
        "enough_usable_blocks": usable >= window.MIN_USABLE,
    }


def _evidence_key(out: Path, choices: dict, artefact: str) -> None:
    """``coverage.csv`` with the whole evidence key of protocol 15.4: by contrast, lead and provider version, with
    the artefact, the event and the scope (airport, or "all" of the population of the contrast)."""
    coverage = pd.read_csv(out / "coverage.csv")
    events = {c["id"]: c["event"] for c in window.inventory(choices["rival"])}
    coverage.insert(0, "artefact", artefact)
    coverage["event"] = coverage["contrast_id"].map(events)
    coverage.rename(columns={"icao": "scope"}).to_csv(out / "coverage.csv", index=False)


def _finish(order: window.Order, day0: dict, choices: dict, cal: window.Calendar, hooks: Hooks) -> dict:
    paths = order.paths
    folder, out = paths.work, paths.out
    record = opening.read_json(paths.opened, "opening record")
    if {name: opening.sha(folder / name) for name in VERIFIED} != record["verification"]:
        raise OpeningRefused("the verification of the receipts is not the one of the reservation")
    emissions, receipts, found, snapshot, register = _verified(folder)
    if "cases" in record:  # resumed after the seal
        if {m: opening.sha(folder / f"cases_{m}.parquet") for m in record["cases"]} != record["cases"]:
            raise OpeningRefused("the sealed cases do not match their record")
    else:
        files, missing = build_cases(snapshot, emissions, folder, register, choices["satellite"]["branch"] != "none")
        window.record_step(order, status="cases_sealed", cases=files, missing_inputs=missing)
        record = opening.read_json(paths.opened, "opening record")
    months = sorted(record["cases"])
    stored = write_labels(folder, months, ingest(order, cal, hooks))
    if "labels" in record and record["labels"] != stored:
        raise OpeningRefused("the labels differ from those of the interrupted opening")
    window.record_step(order, status="labels_read", labels=stored)
    usable = _blocks(emissions, cal, out)
    counts = blind(folder, months, choices, cal, out)  # before any probability meets a label
    _evidence_key(out, choices, day0["artefact_sha256"])
    extra = _extra(emissions, receipts, found, record["missing_inputs"], usable)
    extra |= {"day0": day0["day0"], "anchor": cal.anchor.isoformat(), "end": cal.end.isoformat(),
              "day0_sha256": order.day0_sha256,
              "evidence_key": {"artefact": day0["artefact_sha256"], "satellite": choices["satellite"]["branch"]}}
    summary = score(folder, months, counts, choices, cal, out, extra, usable=usable,
                    not_reproducible=found["not_reproducible"],
                    fog_descriptive=day0["fog_descriptive"], n_boot=hooks.n_boot)
    window.record_step(order, status="completed", completed_utc=opening.now(),
                       outputs={name: opening.sha(out / name) for name in OUTPUTS})
    shutil.copyfile(paths.opened, out / "window_opened.json")  # a copy for git; the canonical one stays beside the state
    return summary


@contextmanager
def _one_process(paths: window.Paths):
    paths.work.mkdir(parents=True, exist_ok=True)
    with open(paths.work / ".lock", "w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise OpeningRefused("another process is running the opening") from None
        yield


def run_final(paths: window.Paths = window.REAL, hooks: Hooks | None = None, resume: str | None = None) -> dict:
    hooks = hooks or REAL_HOOKS
    window.check_paths(paths)
    if paths == window.REAL and hooks != REAL_HOOKS:
        raise OpeningRefused("the real layout runs with the real clock, sources and recipe only")
    with _one_process(paths):
        if resume is None and paths.opened.exists():
            raise OpeningRefused(f"the window was already opened ({paths.opened}): one opening")
        cfg = hooks.config or nc.Config.load(paths.config)
        day0, choices, digest = window.check_day0(paths, cfg)
        window.check_authorisation(paths, digest)
        cal = window.check_calendar(day0["day0"], hooks.now())
        opening.check_resources(paths, hooks.resources)
        if resume is None:
            artifact = load_artifact(day0["artifact_spec"], day0["artefact_sha256"], hooks)
            publish = [window.RULES, *(window.rules_stamp(t.name) for t in cfg.tsas),
                       *(name for name, _ in window.annexes(paths.receipts, "chains"))]
            verify(paths.receipts, cfg, cfg.branch, cal, artifact, hooks, paths.work, day0["providers"], publish,
                   day0["manifest_sha256"])
            # again over the verified blobs: a working copy that lost an earlier record cannot move day 0
            first = window.first_emission(paths.work / "snapshot", window.rules_sealed_at(paths.receipts, cfg),
                                          day0["artefact_sha256"])
            if first is None or first < day0["day0"]:
                raise OpeningRefused("day 0 differs between the working copy and the verified batch")
            order = window.reserve(paths, cfg, hooks.now,
                                   verification={name: opening.sha(paths.work / name) for name in VERIFIED})
        else:
            order = window.reopen(paths, cfg, hooks.now, resume)
        return _finish(order, day0, choices, cal, hooks)


def run_rehearsal(name: str, data_dir: Path = DATA_DIR, hooks: Hooks | None = None, start: str | None = None) -> dict:
    """The pipeline of the opening over a rehearsal attempt.  No order, no calendar and no report: the labels are
    synthetic."""
    hooks = hooks or REAL_HOOKS
    root = Path(data_dir) / "phase8/ensayo" / name
    attempt = opening.read_json(root / "attempt.json", "rehearsal attempt")
    cfg = hooks.config or nc.Config.load(attempt["config_path"])
    repo, folder = root / "receipts_repo", root / "opening"
    emitted = sorted(slot for slot, kind in rh._records(repo).items()
                     if kind == "manifest" and live._t0_of(slot) - CUT_DELAY >= utc(attempt["started_at"]))
    if not emitted:
        raise OpeningRefused("the attempt has no emission")
    cal = window.calendar(start or emitted[0])
    artifact = load_artifact(attempt["artifact_spec"], attempt["artefact"], hooks)
    clock = time.monotonic()
    verify(repo, cfg, attempt["branch"], cal, artifact, hooks, folder, UNKNOWN_PROVIDERS)
    emissions, receipts, found, snapshot, register = _verified(folder)
    files, missing = build_cases(snapshot, emissions, folder, register, True)
    months = sorted(files)
    synthetic_labels(folder, months)
    usable = _blocks(emissions, cal, folder)
    counts = blind(folder, months, REHEARSAL_CHOICES, cal, folder)
    _evidence_key(folder, REHEARSAL_CHOICES, artifact.sha256)
    extra = _extra(emissions, receipts, found, missing, usable)
    extra["note"] = "rehearsal: synthetic labels, counts for nothing"
    summary = score(folder, months, counts, REHEARSAL_CHOICES, cal, folder, extra, usable=usable,
                    not_reproducible=found["not_reproducible"], fog_descriptive=False, n_boot=hooks.n_boot)
    summary["seconds"] = round(time.monotonic() - clock, 1)
    return summary


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--pins", action="store_true")
    mode.add_argument("--seal-rules", type=Path, metavar="FILE")
    mode.add_argument("--fix-day0", action="store_true")
    mode.add_argument("--rehearsal", metavar="NAME")
    mode.add_argument("--final", action="store_true")
    parser.add_argument("--resume", metavar="REASON")
    parser.add_argument("--start", help="--rehearsal: t0 of its day 0, YYYYMMDDTHHMM")
    args = parser.parse_args(argv)
    if args.resume is not None and not args.final:
        parser.error("--resume only with --final")
    if args.pins:
        print(json.dumps(window.pins(window.REAL, nc.Config.load(window.REAL.config)), indent=2, sort_keys=True))
        return 0
    if args.seal_rules:
        files = window.seal_rules(window.REAL, nc.Config.load(window.REAL.config),
                                  opening.read_json(args.seal_rules, "completed rules record"))
        print(f"commit and push in {window.REAL.receipts}: {' '.join(files)}; "
              f"rules_sha256 {opening.sha(window.REAL.receipts / window.RULES)}")
        return 0
    if args.fix_day0:
        slot = window.fix_day0(window.REAL, nc.Config.load(window.REAL.config))
        print(f"day 0 {slot} fixed in {window.REAL.day0}: commit it")
        return 0
    if args.rehearsal or args.final:
        config = (Path(opening.read_json(DATA_DIR / "phase8/ensayo" / args.rehearsal / "attempt.json",
                                         "rehearsal attempt")["config_path"]) if args.rehearsal else window.REAL.config)
        nc.load_token(nc.Config.load(config).token_env)
        summary = (run_rehearsal(args.rehearsal, start=args.start) if args.rehearsal
                   else run_final(resume=args.resume))
        print(json.dumps({k: summary[k] for k in ("emissions", "audit", "usable_blocks", "not_reproducible", "success")},
                         indent=1, default=float))
        return 0
    day0, _, digest = window.check_day0(window.REAL, nc.Config.load(window.REAL.config))
    cal = window.calendar(day0["day0"])
    print(f"day 0 {day0['day0']}; opens not before {cal.matures.isoformat()}; day-0 record sha256 {digest}")
    window.check_authorisation(window.REAL, digest)
    window.check_calendar(day0["day0"], pd.Timestamp.now("UTC"))
    print("calendar and authorisation hold" + ("; already opened" if window.REAL.opened.exists() else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())

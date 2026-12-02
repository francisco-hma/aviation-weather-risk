"""Phase 7, block M6: the EVALUATOR of the prospective window (plan v4, section 9.2, "Dos permisos separados").

It is the only part that reads probabilities next to labels.  Three guards, all fail-closed:

1. **Date.**  Nothing runs before the opening date of the risk (:func:`awr.prospective_common.require_open_date`):
   day 322 of the window plus the maturation of its truth, and never before the hard floors written in code
   (fog in LEMD: not before 2028-04-03); and, when given, only after the source has published the labels of the
   last day.
2. **Opening order.**  The evaluator needs the G4 order (a JSON naming the risk and the SHA-256 of
   ``frozen_choices.json``) and writes it into ``prospective_opened.json`` BEFORE it reads anything.  One opening
   per risk: no extensions.  A token (:class:`ProspectiveOpening`) made only by :func:`authorize_opening` is
   required by every method of :class:`Evaluator`, and each call re-checks the date and the record on disk.
3. **Blind counter first.**  The evaluator refuses to start until the blind counter has written its report for the
   risk; it only sees the tables that are "reportable".

Scoring itself (bootstrap p-value, Holm) is NOT here: ``run`` hands the confirmatory cases to a ``score_fn``.
"""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pandas as pd

from awr.prospective import read_manifest
from awr.prospective_blind import BLIND_DIR, load_report
from awr.prospective_common import (
    RESULTS,
    ProspectiveError,
    check_risk,
    day0_of,
    iso,
    load_windows,
    read_json,
    require_open_date,
    sha256_file,
    utc,
    write_json,
)
from awr.receipts import verify_all

OPENED_PATH = RESULTS / "prospective_opened.json"
FROZEN_PATH = RESULTS / "frozen_choices.json"
ORDER_KEYS = ("risk", "authorization", "authorized_by", "frozen_sha256")
_KEY = object()


class ProspectiveOpening:
    """Proof of an opening: made only by :func:`authorize_opening`."""

    __slots__ = ("risk", "order_sha256", "frozen_sha256", "opened_path", "windows_path", "labels_through")

    def __init__(self, risk, order_sha256, frozen_sha256, opened_path, windows_path, labels_through, _key=None):
        if _key is not _KEY:
            raise ProspectiveError("an opening is made only by awr.prospective_eval.authorize_opening")
        self.risk, self.order_sha256, self.frozen_sha256 = risk, order_sha256, frozen_sha256
        self.opened_path, self.windows_path, self.labels_through = Path(opened_path), windows_path, labels_through


def _entry(opened_path: Path, risk: str) -> dict | None:
    log = read_json(opened_path, {"openings": []})
    return next((e for e in log["openings"] if e["risk"] == risk), None)


def authorize_opening(
    risk: str,
    order_path: Path | str,
    *,
    frozen_path: Path | str = FROZEN_PATH,
    opened_path: Path | str = OPENED_PATH,
    windows_path: Path | str | None = None,
    labels_through=None,
    now=None,
) -> ProspectiveOpening:
    """Check the date, check the G4 order against the frozen choices, record the opening in
    ``prospective_opened.json`` and only then hand back the token."""
    check_risk(risk)
    now = utc(now if now is not None else pd.Timestamp.now(tz="UTC"))
    windows = load_windows(windows_path) if windows_path else load_windows()
    require_open_date(risk, now, windows, labels_through, what="the evaluator")
    order_path, frozen_path, opened_path = Path(order_path), Path(frozen_path), Path(opened_path)
    order = read_json(order_path)
    if not order or any(k not in order for k in ORDER_KEYS):
        raise ProspectiveError(f"no opening order (needs {ORDER_KEYS}): the evaluator does not start without the G4 order")
    if order["risk"] != risk or order["authorization"] != "G4":
        raise ProspectiveError("the order is not a G4 authorization for this risk")
    if not frozen_path.is_file() or order["frozen_sha256"] != sha256_file(frozen_path):
        raise ProspectiveError("the order does not name the SHA-256 of the frozen choices")
    if _entry(opened_path, risk) is not None:
        raise ProspectiveError(f"{risk} was already opened: one opening, no extensions")
    log = read_json(opened_path, {"openings": []})
    log["openings"].append({
        "risk": risk,
        "opened_at": iso(now),
        "order_sha256": sha256_file(order_path),
        "frozen_sha256": order["frozen_sha256"],
        "authorized_by": order["authorized_by"],
        "day0": iso(day0_of(risk, windows)),
        "labels_through": None if labels_through is None else iso(labels_through),
    })
    write_json(opened_path, log)  # written BEFORE anything is read
    return ProspectiveOpening(risk, sha256_file(order_path), order["frozen_sha256"], opened_path, windows_path,
                              labels_through, _key=_KEY)


class Evaluator:
    """Reads manifests and receipts and hands the confirmatory cases to a scorer.  Every method re-checks the
    token, the record in ``prospective_opened.json`` and the date."""

    def __init__(self, opening: ProspectiveOpening, *, now: Callable[[], pd.Timestamp] | None = None,
                 blind_dir: Path | str = BLIND_DIR):
        self.opening, self._now, self.blind_dir = opening, now, Path(blind_dir)
        self._guard()

    def _guard(self) -> None:
        o = self.opening
        if not isinstance(o, ProspectiveOpening):
            raise ProspectiveError("the evaluator needs an opening order")
        e = _entry(o.opened_path, o.risk)
        if e is None or e["order_sha256"] != o.order_sha256:
            raise ProspectiveError("the opening is not recorded in prospective_opened.json")
        windows = load_windows(o.windows_path) if o.windows_path else load_windows()
        now = self._now() if self._now else None
        require_open_date(o.risk, now, windows, o.labels_through, what="the evaluator")

    def blind_report(self) -> dict:
        self._guard()
        return load_report(self.opening.risk, self.blind_dir)

    def reportable_tables(self) -> list[str]:
        return [n for n, t in self.blind_report()["tables"].items() if t["status"] == "reportable"]

    def confirmatory_cases(self, repo: Path | str, lookup: Callable[[str], dict | None]) -> pd.DataFrame:
        """Every case of the risk, one row per case, ``confirmatory`` = the server receipt of its manifest is
        strictly before its deadline (K7).  Otherwise ``reconstructed``: sensitivity only.  Probabilities as
        ``p_<arm>`` columns.  Grid manifests (icing, turbulence) are read by :meth:`grid_receipts`."""
        self._guard()
        self.blind_report()  # the blind counter ran first
        risk, repo = self.opening.risk, Path(repo)
        receipts = verify_all(repo, risk, lookup)
        rows = []
        for rel, rec in receipts.items():
            man = read_manifest(repo / rel)
            for c in man["cases"]:
                conf = rec.ok and rec.timestamp < utc(c["deadline"])
                row = {k: c.get(k) for k in ("site", "level", "init_time", "lead_h", "valid_time", "deadline", "event", "night")}
                row.update({f"p_{a}": p for a, p in c["p"].items()})
                row.update(pass_date=man["pass_date"], manifest_sha256=rec.manifest_sha256, receipt_time=rec.timestamp,
                           receipt_reason=rec.reason, confirmatory=bool(conf))
                rows.append(row)
        return pd.DataFrame(rows)

    def grid_receipts(self, repo: Path | str, lookup: Callable[[str], dict | None]) -> list[dict]:
        """For grid risks: ``{pass_date, grid_path, receipt_time, ok}`` per pass; the grid is checked against its
        seal.  A PIREP cell is confirmatory when ``receipt_time < valid time - 1 h``."""
        self._guard()
        repo = Path(repo)
        out = []
        for rel, rec in verify_all(repo, self.opening.risk, lookup).items():
            man = read_manifest(repo / rel)
            g = man.get("grid")
            if not g:
                continue
            path = repo / g["path"]
            ok = rec.ok and path.is_file() and sha256_file(path) == g["sha256"]
            out.append({"pass_date": man["pass_date"], "grid_path": path, "receipt_time": rec.timestamp, "ok": ok})
        return out

    def run(self, repo: Path | str, lookup: Callable[[str], dict | None], score_fn: Callable[[pd.DataFrame, dict], object]):
        """Hand the confirmatory cases of the reportable tables to the scorer (``score_fn(cases, blind_report)``)."""
        self._guard()
        report = self.blind_report()
        cases = self.confirmatory_cases(repo, lookup)
        return score_fn(cases[cases["confirmatory"]], report)

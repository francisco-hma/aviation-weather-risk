"""Phase 7, block M6: the BLIND COUNTER (plan v4, section 9.2, "Dos permisos separados").

It reads the labels and the **keys** of the sealed, eligible cases, WITHOUT probabilities (the file
``keys/{risk}.parquet`` that the pipeline writes apart), runs ONCE at the opening, and writes per table
"reportable" or "no reportable" with the counts of section 4.5:

* >= 20 distinct valid hours with an event (nights, in fog) and >= 20 without;
* >= 30 blocks of 7 days;
* >= 10 weeks with an event and >= 10 weeks without;
* and >= 30 usable blocks of the 46 (9.1);  icing in the West also asks >= 100 reports of each class.

Separation: this module imports ONLY :mod:`awr.prospective_common` (no manifest reader, no receipts module, no
scorer).  It receives the server receipt times as a plain mapping ``manifest_sha256 -> time``.  A keys file with
any column outside the allow-list is refused.  ``tests/test_prospective.py`` checks the imports by parsing this
file.  Run it under the account that can read keys and labels but cannot read manifests or ``grid/``.
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from awr.prospective_common import (
    BLOCK_DAYS,
    RESULTS,
    ProspectiveError,
    assert_keys_schema,
    block_of,
    block_table,
    blocks_reportable,
    check_risk,
    day0_of,
    eligible_mask,
    iso,
    load_windows,
    require_open_date,
    sha256_file,
    usable_blocks,
    utc,
    write_json,
)

BLIND_DIR = RESULTS / "prospective_blind"
MIN_HOURS = 20  # distinct valid hours (nights) with an event, and without (plan 4.5)
MIN_BLOCKS = 30
MIN_WEEKS = 10  # weeks with an event, and without
KEY = ["site", "level", "init_time", "lead_h"]


def read_keys(path: Path | str) -> pd.DataFrame:
    """A keys file, after checking that it carries no probability (columns on the allow-list only)."""
    import pyarrow.parquet as pq

    names = pq.read_schema(path).names
    assert_keys_schema(names)
    return pd.read_parquet(path)


def count_table(merged: pd.DataFrame, day0, *, min_class_rows: int | None = None) -> dict:
    """The counts of 4.5 for one table: ``merged`` = eligible keys with their label ``event`` (bool)."""
    m = merged
    if m.empty:
        counts = dict(n_cases=0, hours_event=0, hours_no_event=0, blocks=0, weeks_event=0, weeks_no_event=0, class_rows=[0, 0])
    else:
        ev = m["event"].astype(bool)
        by_hour = ev.groupby(pd.to_datetime(m["valid_time"], utc=True)).any()
        blk = m["init_time"].map(lambda t: block_of(t, day0))
        by_week = ev.groupby(blk).any()
        counts = dict(
            n_cases=int(len(m)),
            hours_event=int(by_hour.sum()),
            hours_no_event=int((~by_hour).sum()),
            blocks=int(blk.nunique()),
            weeks_event=int(by_week.sum()),
            weeks_no_event=int((~by_week).sum()),
            class_rows=[int((~ev).sum()), int(ev.sum())],
        )
    failed = []
    if counts["hours_event"] < MIN_HOURS or counts["hours_no_event"] < MIN_HOURS:
        failed.append("hours")
    if counts["blocks"] < MIN_BLOCKS:
        failed.append("blocks")
    if counts["weeks_event"] < MIN_WEEKS or counts["weeks_no_event"] < MIN_WEEKS:
        failed.append("weeks")
    if min_class_rows is not None and min(counts["class_rows"]) < min_class_rows:
        failed.append("class_rows")
    return {**counts, "failed": failed}


def run_blind_counter(
    risk: str,
    keys_path: Path | str,
    labels: pd.DataFrame,
    receipt_times: dict,
    tables: dict[str, dict],
    *,
    windows: dict | None = None,
    labels_through=None,
    now=None,
    cadence_changes: list[tuple] | None = None,
    out_dir: Path | str = BLIND_DIR,
) -> dict:
    """The one blind count of a risk.  ``labels``: ``site, level, init_time, lead_h, event`` (+ any column a
    table filters on, e.g. ``region``).  ``tables``: ``{name: {"filter": {col: [values]}, "min_class_rows": int}}``.
    Refuses to run before the opening date, or a second time."""
    check_risk(risk)
    windows = windows if windows is not None else load_windows()
    require_open_date(risk, now, windows, labels_through, what="blind counter")
    out = Path(out_dir) / f"{risk}.json"
    if out.exists():
        raise ProspectiveError(f"the blind counter of {risk} already ran: it runs once")
    day0 = day0_of(risk, windows)
    keys = read_keys(keys_path)
    ok = eligible_mask(keys, receipt_times)
    sealed_dates = sorted(set(keys.loc[keys["manifest_sha256"].isin(set(receipt_times)), "pass_date"]))
    sealed_dates = [pd.Timestamp(d, tz="UTC") for d in sealed_dates]
    btab = block_table(risk, day0, sealed_dates, cadence_changes)
    eligible = keys[ok]
    merged = eligible.merge(labels, on=KEY, how="inner", validate="many_to_many")
    res = {}
    for name, spec in tables.items():
        sub = merged
        for col, vals in spec.get("filter", {}).items():
            sub = sub[sub[col].isin(vals)]
        c = count_table(sub, day0, min_class_rows=spec.get("min_class_rows"))
        if not blocks_reportable(btab):
            c["failed"].append("usable_blocks")
        res[name] = {**c, "status": "reportable" if not c["failed"] else "no reportable"}
    report = {
        "risk": risk,
        "ran_at": iso(utc(now if now is not None else pd.Timestamp.now(tz="UTC"))),
        "keys_sha256": sha256_file(keys_path),
        "n_keys": int(len(keys)),
        "n_eligible": int(ok.sum()),
        "n_reconstructed": int((~ok).sum()),
        "usable_blocks": usable_blocks(btab),
        "block_days": BLOCK_DAYS,
        "tables": res,
    }
    write_json(out, report)
    return report


def load_report(risk: str, out_dir: Path | str = BLIND_DIR) -> dict:
    d = Path(out_dir) / f"{check_risk(risk)}.json"
    if not d.is_file():
        raise ProspectiveError(f"the blind counter of {risk} has not run")
    return json.loads(d.read_text())

"""Phase 7 panel: the two real days of the «Does it work?» screen (a hit and a false alarm of the wind forecast at Madrid).

    phase7_panel_cases.py build   # predictions_gefs.parquet -> results/phase7/panel/cases.json
    phase7_panel_cases.py check   # cases.json must equal what ``build`` would write (nothing by hand)

The days are chosen by a fixed rule, written in the file and on the page, never by looking at the pictures:

* a **day** is one forecast issue (00 UTC) read at the lead times 24 to 48 h, that is, the forecast of the next day issued the day before;
* it counts only if it has the **full set**: the 9 lead times and the largest number of scored hours a day has (the scored hours are those the
  evaluation keeps, ``E3`` not missing);
* **hit**: among the days with every scored hour over the limit (``E3`` = 1 in all of them), the one with the highest mean probability over its
  scored hours;
* **false alarm**: among the days with no scored hour over the limit (``E3`` = 0 in all of them), the one with the highest mean probability.

It is descriptive, on the 2025-26 test that was already opened: it proves nothing new.  Only valid times before 2026-12-01 are read (the filter is
applied while reading the file and the selection refuses a table that holds a later one).  Nothing is written by hand.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from awr.config import DATA_DIR  # noqa: E402
from awr.prospective_common import RESULTS  # noqa: E402

PANEL = RESULTS / "panel"
SOURCE = Path("phase2") / "predictions_gefs.parquet"
COLUMNS = ["site", "init_time", "lead_h", "valid_time", "E3", "L1c_p_E3", "y_gust"]
SITE = "LEMD"
LEADS = (24, 48)
CUTOFF = pd.Timestamp("2026-12-01", tz="UTC")  # nothing observed on or after this day is opened
RULE = {
    "en": "A day is one forecast issued at 00 UTC and read at 24 to 48 h (the next day, issued the day before), with all 9 lead times and the full "
          "set of scored hours. Hit: among the days with every scored hour over the limit, the one with the highest mean probability. False alarm: "
          "among the days with no scored hour over the limit, the one with the highest mean probability.",
    "es": "Un día es un pronóstico emitido a las 00 UTC y leído de 24 a 48 h (el día siguiente, emitido el día antes), con los 9 plazos y el "
          "conjunto completo de horas evaluadas. Acierto: entre los días con todas las horas evaluadas por encima del límite, el de mayor "
          "probabilidad media. Falsa alarma: entre los días sin ninguna hora evaluada por encima del límite, el de mayor probabilidad media.",
}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def load(path: Path) -> pd.DataFrame:
    """The table of one site, leads 24 to 48 h, valid times before the cutoff only (the filter runs inside the reader)."""
    return pd.read_parquet(path, columns=COLUMNS, filters=[("valid_time", "<", CUTOFF), ("site", "==", SITE)])


def days(df: pd.DataFrame) -> pd.DataFrame:
    """One row per complete day: ``init_time, scored, frac_over (of the scored hours), mean_p (over the scored hours)``.  Refuses a table with a valid time at or after the cutoff."""
    if len(df) and df["valid_time"].max() >= CUTOFF:
        raise ValueError(f"a valid time on or after {CUTOFF.date()} is in the table: the sealed window is never opened")
    x = df[(df["lead_h"] >= LEADS[0]) & (df["lead_h"] <= LEADS[1])]
    rows = []
    for t, g in x.groupby("init_time"):
        sc = g[g["E3"].notna()]
        rows.append({"init_time": t, "n": len(g), "scored": len(sc), "frac_over": float(sc["E3"].mean()) if len(sc) else None,
                     "mean_p": float(sc["L1c_p_E3"].mean()) if len(sc) else None})
    out = pd.DataFrame(rows, columns=["init_time", "n", "scored", "frac_over", "mean_p"])
    if out.empty:
        return out
    n_leads = len(range(LEADS[0], LEADS[1] + 1, 3))
    full = out[(out["n"] == n_leads) & (out["scored"] == out["scored"].max())]
    return full.reset_index(drop=True)


def pick(full: pd.DataFrame, over: bool) -> pd.Timestamp | None:
    """The day with the highest mean probability among those with every scored hour over the limit (``over``) or none (ties: the earlier day)."""
    q = full[full["frac_over"] == (1.0 if over else 0.0)]
    if q.empty:
        return None
    return q.sort_values(["mean_p", "init_time"], ascending=[False, True]).iloc[0]["init_time"]


def case_rows(df: pd.DataFrame, init: pd.Timestamp) -> list[dict]:
    g = df[(df["init_time"] == init) & (df["lead_h"] >= LEADS[0]) & (df["lead_h"] <= LEADS[1])].sort_values("lead_h")
    return [{"lead_h": int(r.lead_h), "valid": r.valid_time.strftime("%Y-%m-%dT%H:%MZ"), "p": round(float(r.L1c_p_E3), 3),
             "gust_kt": None if pd.isna(r.y_gust) else round(float(r.y_gust), 1), "over": None if pd.isna(r.E3) else bool(r.E3 == 1)} for r in g.itertuples()]


def build_from(df: pd.DataFrame, source_sha: str) -> dict:
    full = days(df)
    out = {"schema": 1, "rule": RULE, "period": [df["valid_time"].min().strftime("%Y-%m-%d"), df["valid_time"].max().strftime("%Y-%m-%d")],
           "n_days": int(len(full)), "input_sha256": source_sha, "cases": []}
    for name, over in (("hit", True), ("false_alarm", False)):
        t = pick(full, over)
        if t is None:
            continue
        rows = case_rows(df, t)
        out["cases"].append({"id": name, "site": SITE, "issue": t.strftime("%Y-%m-%d"), "day": rows[0]["valid"][:10] if rows else None, "rows": rows})
    return out


def generate(data_dir: Path = DATA_DIR) -> str:
    src = Path(data_dir) / SOURCE
    return json.dumps(build_from(load(src), sha256(src)), indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["build", "check"])
    ap.add_argument("--out", type=Path, default=PANEL)
    ap.add_argument("--data-dir", type=Path, default=DATA_DIR)
    a = ap.parse_args(argv)
    path = a.out / "cases.json"
    text = generate(a.data_dir)
    if a.cmd == "build":
        path.write_text(text)
        c = json.loads(text)
        print(f"{c['n_days']} days; " + ", ".join(f"{x['id']} {x['issue']}" for x in c["cases"]) + f" -> {path}")
        return 0
    if not path.is_file() or path.read_text() != text:
        print(f"refused: {path} differs from the generated file: edited by hand or stale", file=sys.stderr)
        return 2
    print("ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""G0 table of the daily series (A0 and B) by airport, risk and period.  Run ``phase8_fog_a0.py`` first.

Only probabilities and case keys are read; the phase 7 pass manifests are read, never written.
"""
import hashlib

import pandas as pd

from awr import crosswind_spain
from awr.custody import PHASE7_AIRPORTS
from awr.nowcast.custody import RESULTS, DailySources
from awr.nowcast.daily import PUBLISHED_REPO, coverage_table, fog_a0_dev, published_test, rolling_b, wind_a0
from awr.nowcast.labels import wind_event
from awr.nowcast.live_daily import RECEIPTS_REPO, WIND_LEADS, live_run


def live_rows() -> list[dict]:
    """Passes on disk today: a pass without a verified seal counts as absent."""
    rows = []
    for risk in ("wind", "fog"):
        paths = sorted((RECEIPTS_REPO / "manifest" / risk).glob("*.json"))
        runs = [live_run(risk, pd.Timestamp(p.stem, tz="UTC")) for p in paths]
        digest = hashlib.sha256("".join(hashlib.sha256(p.read_bytes()).hexdigest() for p in paths).encode()).hexdigest()
        for site in PHASE7_AIRPORTS:
            event = wind_event(site).event_id if risk == "wind" else "v800"
            for series in ("A0", "B"):
                cases = present = 0
                for run in runs:
                    keys = [(risk, site, event, series, t) for t in _live_hours(site, risk, run.run)]
                    cases += len(keys)
                    if run.sealed_at is not None:
                        present += int(pd.Series([run.probabilities.get(k) for k in keys], dtype=float).count())
                unsealed = [f"{run.run:%Y%m%d}" for run in runs if run.sealed_at is None]
                reason = "LEZL niebla no se sella" if risk == "fog" and site == "LEZL" else ""
                if unsealed:
                    reason = "; ".join(filter(None, [reason, "sin sello verificable: " + " ".join(unsealed)]))
                rows.append({
                    "aeropuerto": site, "riesgo": risk, "evento": event, "serie": series,
                    "periodo": f"vivo {paths[0].stem}..{paths[-1].stem}",
                    "fuente": f"phase7/prospective/receipts_repo/manifest/{risk}" if present else "ausente",
                    "corte_ajuste": "2024-07-01" if (risk, series) == ("fog", "A0") else "2025-01-01",
                    "hash": digest if present else "", "casos": cases, "presentes": present,
                    "cobertura": round(present / cases, 4), "motivo": reason,
                })
    return rows


def _live_hours(site: str, risk: str, run: pd.Timestamp) -> list[pd.Timestamp]:
    if risk == "fog":
        return [run + pd.Timedelta(days=1)]
    hours = pd.DatetimeIndex([run + pd.Timedelta(hours=h) for h in WIND_LEADS])
    return list(hours[crosswind_spain.in_local_window(hours.to_numpy(), wind_event(site))])


def main() -> None:
    frames = [wind_a0(site) for site in PHASE7_AIRPORTS]
    published = DailySources(repo=PUBLISHED_REPO)  # test_predictions.parquet, digest checked, never copied
    frames += [rolling_b("wind"), rolling_b("fog"), published_test("wind", published), published_test("fog", published)]
    frames.append(fog_a0_dev())
    table = coverage_table(pd.concat(frames, ignore_index=True))
    unexplained = table[(table["presentes"] == 0) & table["motivo"].eq("")]
    if len(unexplained):
        raise SystemExit(f"absent without a known reason:\n{unexplained.to_string(index=False)}")
    table = pd.concat([table, pd.DataFrame(live_rows())], ignore_index=True)
    table.to_csv(RESULTS / "g0/daily_series.csv", index=False)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Rebuild the causal A0 fog of 2022-07 to 2024-12 and prove it against the published phase 3 and 7 predictions.

No report from 2024-07-01 on enters any fit (each fold sees only reports before its season), and no 2025+ METAR
row is parsed.  Writes ``$AWR_DATA_DIR/phase8/daily/a0_fog.parquet`` and ``results/phase8/g0/fog_a0.json``.
"""
import hashlib
import json

import numpy as np
import pandas as pd

from awr import a0_surface as a0
from awr import fog
from awr import fog_pipeline as fp
from awr.config import DATA_DIR
from awr.custody import NEW_AIRPORTS, PROSPECTIVE_ONLY, DevReader, sha256_file
from awr.nowcast import fog_a0
from awr.nowcast.custody import RESULTS, DevelopmentMetar
from awr.nowcast.daily import PUBLISHED_REPO

TARGET_SITES = (*(site for site in NEW_AIRPORTS if site != "LEZL"), *PROSPECTIVE_ONLY)
TOLERANCE = 1e-9


def _reports(site: str, metar: DevelopmentMetar, inputs: dict) -> pd.DataFrame:
    """As ``fog.read_metar`` + the parser, from a source cut before the last fold's season."""
    last = fog_a0.season_cut(fog_a0.SEASONS[-1])
    window = [("valid", ">=", fog.CLIM_START), ("valid", "<", last)]
    if site in (*PROSPECTIVE_ONLY, *NEW_AIRPORTS):  # the phase 8 development copies, all before 2025
        rel = metar.metar_path(site)
        df = metar.metar(site, columns=["valid", "metar"])
        df = df[(df["valid"] >= fog.CLIM_START) & (df["valid"] < last)]
    else:  # training-only airports of phase 3: not phase 8 airports, so no development copy exists
        rel = f"metar/{site}.parquet"
        df = pd.read_parquet(DATA_DIR / rel, columns=["valid", "metar"], filters=window)
    inputs[rel] = sha256_file(DATA_DIR / rel)
    df = df[~df["metar"].fillna("").str.contains("IEM_DS3505", regex=False)]
    df = df.drop_duplicates(["valid", "metar"]).sort_values("valid").reset_index(drop=True)
    parsed = pd.concat([df[["valid"]], fog.parse_reports(df["metar"].to_numpy())], axis=1)
    return pd.concat([parsed, fog.report_events(parsed, site)], axis=1)


def _ensemble_parts(model: str, site: str, last_month: str, inputs: dict) -> list[pd.DataFrame]:
    paths = [p for p in sorted((DATA_DIR / "ens_fog" / model / site).glob("*.parquet")) if p.stem <= last_month]
    digest = hashlib.sha256("".join(f"{p.name}:{sha256_file(p)}\n" for p in paths).encode()).hexdigest()
    inputs[f"ens_fog/{model}/{site}/<={last_month}"] = digest
    return [pd.read_parquet(p) for p in paths]


def _source_features(inputs: dict) -> dict[str, pd.DataFrame]:
    out = {}
    for model in ("ifs", "gefs"):
        frames = []
        for site in fog.SITES_IFS:
            for part in _ensemble_parts(model, site, "2024-06", inputs):
                columns = [c for c in ["init_time", "lead_h", "member", *fog.VAR_MAP[model].values()] if c in part]
                frames.append(fog.ensemble_night_features(part[columns], model).assign(site=site))
        out[model] = pd.concat(frames, ignore_index=True)
    return out


def _target_features(site: str, reader: DevReader, inputs: dict) -> pd.DataFrame:
    parts = {}
    for model in ("ifs", "gefs"):
        if site in PROSPECTIVE_ONLY:
            parts[model] = _ensemble_parts(model, site, "2024-12", inputs)
        else:
            months = a0.available_months(reader, model, site, root="ens_fog")
            parts[model] = [reader.ens(model, site, month, root="ens_fog") for month in months]
    lat = fog.SITE_LAT[site] if site in fog.SITE_LAT else a0.aip_latitude(site)
    return a0.fog_features_from_parts(parts, site, lat)


def _max_diff(mine: pd.DataFrame, published: pd.DataFrame) -> tuple[int, float]:
    """Common runs with a probability in both; ``published`` has ``run, p`` (probabilities only)."""
    both = mine.assign(run=mine["init_time"].dt.tz_localize(None)).merge(published, on="run", suffixes=("", "_pub"))
    both = both.dropna(subset=["p", "p_pub"])
    return len(both), float(np.abs(both["p"] - both["p_pub"]).max()) if len(both) else float("nan")


def _reproduction(out: pd.DataFrame) -> list[dict]:
    checks = []
    path = PUBLISHED_REPO / "results/phase3/predictions.parquet"  # ignored by git: only in the main tree
    published = pd.read_parquet(path, columns=["fold", "site", "run", "night_k", "issue", "L1_v800"])
    published = published[(published["night_k"] == 1) & (published["issue"] == "morning")]
    for season in fog_a0.SEASONS:
        for site in PROSPECTIVE_ONLY:
            mine = out[(out["icao"] == site) & (out["fit_cut"] == fog_a0.season_cut(season))]
            ref = published[(published["fold"] == f"S{season}") & (published["site"] == site)]
            n, diff = _max_diff(mine, ref.rename(columns={"L1_v800": "p"})[["run", "p"]])
            checks.append({"reference": "results/phase3/predictions.parquet", "reference_sha256": sha256_file(path), "season": season, "icao": site,
                           "cases": n, "max_abs_diff": diff})
    for site in TARGET_SITES:
        if site in PROSPECTIVE_ONLY:
            continue
        rel = f"phase7/a0/predictions_fog_{site}.parquet"
        ref = pd.read_parquet(DATA_DIR / rel, columns=["run", "v800", "has_ens"])
        ref = ref[ref["has_ens"]].rename(columns={"v800": "p"})[["run", "p"]]
        mine = out[(out["icao"] == site) & (out["fit_cut"] == fog_a0.season_cut(2024))]
        n, diff = _max_diff(mine, ref)
        checks.append({"reference": rel, "season": 2024, "icao": site, "cases": n, "max_abs_diff": diff})
    return checks


def main() -> None:
    code = a0.frozen_code_hashes(a0.FOG_MODULES)
    auth = fog.authorize_g4(a0.FROZEN3, a0.OPENED3)  # phase 3 opened these labels on 2026-12-01
    inputs: dict[str, str] = {}
    metar = DevelopmentMetar()
    reports = {site: _reports(site, metar, inputs) for site in fog.SITES_IFS}
    ensembles = _source_features(inputs)
    reader = DevReader()
    targets = {site: _target_features(site, reader, inputs) for site in TARGET_SITES}
    frames, folds = [], []
    for season in fog_a0.SEASONS:
        cut = fog_a0.season_cut(season)
        past = fog_a0.truncate_reports(reports, season)
        assert all(rep["valid"].max() < cut for rep in past.values())
        cases, _ = fp.build_case_table(True, sites=list(fog.SITES_IFS), ens=ensembles, reports=past, auth=auth)
        model, record = fog_a0.fit_season(fp.usable(cases), season)
        assert pd.Timestamp(record["last_fit_night"], tz="UTC") < cut
        folds.append(record)
        frames += [fog_a0.season_predictions(model, site, targets[site], season) for site in TARGET_SITES]
        print(record, flush=True)
    out = pd.concat(frames, ignore_index=True).sort_values(["icao", "init_time"]).reset_index(drop=True)
    assert (out["fit_cut"] <= out["init_time"] + pd.Timedelta(hours=8)).all()
    checks = _reproduction(out)
    print(pd.DataFrame(checks).to_string(index=False))
    if not all(c["cases"] > 0 and c["max_abs_diff"] <= TOLERANCE for c in checks):
        raise SystemExit("the refit does not reproduce the published probabilities")
    path = DATA_DIR / fog_a0.OUTPUT
    path.parent.mkdir(parents=True, exist_ok=True)
    out.to_parquet(path, index=False)
    record = {"output": fog_a0.OUTPUT, "output_sha256": sha256_file(path), "rows": len(out), "folds": folds,
              "reproduction": checks, "frozen_code_sha256": code, "inputs_sha256": inputs}
    (RESULTS / "g0/fog_a0.json").write_text(json.dumps(record, indent=1, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()

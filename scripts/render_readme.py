"""Fill every number in README.md, README.es.md, docs/phases.md, docs/phases.es.md, docs/crosswind.md and
docs/airports_results.md from results/.

The README is the short overview (key results, method, verification, limitations); docs/phases.md keeps the full
phase-by-phase record (every headline, caveat and reopening) that the README used to carry.

The Markdown files are their own templates. Generated parts are delimited by HTML
comments, invisible on GitHub:

    <!-- BEGIN name -->            a block (a table from results/phase1/readme_tables.md,
    ...                             or a generated box); replaced as a whole
    <!-- END name -->
    <!--v:key-->0.44<!--/v-->      one inline value

Hand-written text outside those regions may not contain result figures: the test
``tests/test_render_readme.py`` fails on any decimal number or percentage there that is
not a fixed definition listed in ``STATIC_NUMBERS``.

    ~/.venvs/awr/bin/python scripts/render_readme.py          # rewrite both files
    ~/.venvs/awr/bin/python scripts/render_readme.py --check  # exit 1 if they are stale

``scripts/phase1_crosswind.py`` calls it at the end of every run.

Bilingual README: README.md (English) and README.es.md (Spanish) are rendered from the same
results. The generated words (verdicts, system labels, whole blocks) are translated through
``I18N`` and the block functions. Spanish uses a space for thousands and README.es.md uses
a decimal comma for numeric values. The detailed phase record and figures use a decimal point.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from functools import partial
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))  # awr.panel.palette (the thresholds of the panel) is read, not copied
RES = REPO / "results" / "phase1"
RES2 = REPO / "results" / "phase2"
RES4 = REPO / "results" / "phase4"
RES3 = REPO / "results" / "phase3"
RES5 = REPO / "results" / "phase5"
RES6 = REPO / "results" / "phase6"
README_ES = REPO / "README.es.md"
DOCS = REPO / "docs"
PHASES = DOCS / "phases.md"
PHASES_ES = DOCS / "phases.es.md"
TARGETS = [REPO / "README.md", README_ES, PHASES, PHASES_ES, DOCS / "crosswind.md", DOCS / "airports_results.md"]


def lang_of(path: Path) -> str:
    """Language a target is written in: *.es.md is Spanish, everything else English."""
    return "es" if path.name.endswith(".es.md") else "en"


BLOCK_RE = re.compile(r"(<!-- BEGIN (\S+) -->\n)(.*?)(<!-- END \2 -->)", re.S)
INLINE_RE = re.compile(r"(<!--v:([\w.]+)-->)(.*?)(<!--/v-->)", re.S)
# Decimal numbers that are definitions, not results (grid spacing, factor clip, ...), and
# fixed percentages (interval level, FDR level). Anything else with a decimal point or a
# percent sign must sit inside a generated region.
STATIC_NUMBERS = {"0.25", "0.5", "95 %", "5 %", "3.12",  # 3.12 = Python version
                  "2.20", "4.0", "12.0",  # AIP section AD 2.20, CC BY 4.0, GEFS version 12.0
                  "10.25326",  # DOI prefix of IAGOS (10.25326/06)
                  *(f"6.{i}" for i in range(1, 8))}  # section numbers of docs/crosswind.md
NUMBER_RE = re.compile(r"(?<![\w.])[-+]?\d+(?:\.\d+)?\s?%|(?<![\w.])[-+]?\d+\.\d+(?![\w.])")

I18N = {
    "en": {
        "system": {"pool_cor": "pooled IFS ENS + GEFS ensemble, with a walk-forward speed correction",
                   "pool_raw": "pooled IFS ENS + GEFS ensemble, raw",
                   "gefs_cor": "GEFS ensemble, with a walk-forward speed correction", "gefs_raw": "GEFS ensemble, raw"},
        "beats": "beats {ref}", "worse": "is worse than {ref}", "same": "is not distinguishable from {ref}",
        "climatology": "climatology", "persistence": "persistence",
        "cor_better": "the walk-forward speed correction improves it",
        "cor_worse": "the walk-forward speed correction makes it worse",
        "cor_none": "the walk-forward speed correction makes no clear difference",
        "sample_common": "IFS ENS and GEFS both available", "sample_gefs": "GEFS, all runs",
        "observed": "observed", "not_observed": "not observed (a false alarm)",
        "raw_pool": "pooled raw", "raw_gefs": "raw GEFS",
    },
    "es": {
        "system": {"pool_cor": "conjunto combinado IFS ENS + GEFS, con corrección de velocidad walk-forward",
                   "pool_raw": "conjunto combinado IFS ENS + GEFS, en bruto",
                   "gefs_cor": "conjunto GEFS, con corrección de velocidad walk-forward",
                   "gefs_raw": "conjunto GEFS, en bruto"},
        "beats": "supera a la {ref}", "worse": "es peor que la {ref}",
        "same": "no se distingue de la {ref}",
        "climatology": "climatología", "persistence": "persistencia",
        "cor_better": "la corrección de velocidad walk-forward la mejora",
        "cor_worse": "la corrección de velocidad walk-forward la empeora",
        "cor_none": "la corrección de velocidad walk-forward no marca una diferencia clara",
        "sample_common": "IFS ENS y GEFS disponibles a la vez", "sample_gefs": "GEFS, todas las pasadas",
        "observed": "observado", "not_observed": "no observado (una falsa alarma)",
        "raw_pool": "combinado en bruto", "raw_gefs": "GEFS en bruto",
    },
}
SITE_NAME = {"LEMD": "Madrid-Barajas (LEMD)", "LEMG": "Málaga (LEMG)"}
# Icing and clear-air turbulence over Spain: the wording is the panel's label (awr/panel/data/i18n.*.json, label.experimental_spain)
EXPERIMENTAL = {"en": "Experimental over Spain — verified only with US pilot reports",
                "es": "Experimental sobre España — verificado solo con reportes de piloto de EE. UU."}
# The one airport whose «less error than the raw ensemble» is not a feature: the raw ensemble is very poor there. Never a highlight;
# wherever it appears in a table it carries this note (checked against the results: it must be the highest figure).
RAW_OUTLIER = "GCXO"
RAW_OUTLIER_NOTE = {"en": "mainly reflects a very poor uncorrected ensemble at that airport",
                    "es": "refleja sobre todo un conjunto sin corregir muy malo en ese aeropuerto"}


def nf(n: int, lang: str = "en") -> str:
    """Integer with a thousands separator: comma in English, space in Spanish (see the module docstring)."""
    return f"{n:,}".replace(",", " ") if lang == "es" else f"{n:,}"


def decimal_text(value: str, lang: str) -> str:
    """Localize a formatted decimal, percentage or interval, keeping its precision and signs."""
    return value.replace(".", ",") if lang == "es" else value


# --------------------------------------------------------------------------- inputs
def load() -> dict:
    d = {"summary": json.loads((RES / "summary.json").read_text())}
    for name in ("metrics", "paired_differences", "metar_yearly", "observed_event_counts", "event_counts",
                 "factor_summary", "economic_value", "reliability", "diurnal_gust", "block_length"):
        d[name] = pd.read_csv(RES / f"{name}.csv")
    d["tables"] = split_tables((RES / "readme_tables.md").read_text())
    d["erratum"] = json.loads((RES / "erratum_year_crossing.json").read_text())  # scripts/phase1_erratum.py
    d["p2"] = {"summary": json.loads((RES2 / "summary.json").read_text()),  # scripts/phase2_postprocess.py
               "post": json.loads((RES2 / "postrun.json").read_text())}  # scripts/phase2_postrun.py
    d["p4"] = {"summary": json.loads((RES4 / "summary.json").read_text()),
               "paired": pd.read_csv(RES4 / "paired_differences.csv"),
               "metrics": pd.read_csv(RES4 / "metrics.csv"),
               "opened": json.loads((RES4 / "test_opened.json").read_text()),
               "iagos": {"summary": json.loads((RES4 / "iagos" / "summary.json").read_text()),  # phase4_iagos.py
                         "metrics": pd.read_csv(RES4 / "iagos" / "metrics.csv"),
                         "sens": pd.read_csv(RES4 / "iagos" / "sensitivities.csv"),
                         "opened": json.loads((RES4 / "iagos" / "test_opened.json").read_text())}}
    d["p3"] = {"summary": json.loads((RES3 / "summary.json").read_text()),
               "metrics": pd.read_csv(RES3 / "metrics.csv"),
               "opened": json.loads((RES3 / "test_opened.json").read_text())}
    d["p5"] = {"summary": json.loads((RES5 / "summary.json").read_text()),
               "paired": pd.read_csv(RES5 / "paired_differences.csv"),
               "metrics": pd.read_csv(RES5 / "metrics.csv"),
               "opened": json.loads((RES5 / "test_opened.json").read_text()),
               "run1_summary": json.loads((RES5 / "run1_original" / "summary.json").read_text()),
               "run1_paired": pd.read_csv(RES5 / "run1_original" / "paired_differences.csv"),
               "run1_metrics": pd.read_csv(RES5 / "run1_original" / "metrics.csv")}
    d["p6"] = {"summary": json.loads((RES6 / "summary.json").read_text()),
               "metrics": pd.read_csv(RES6 / "metrics.csv"),
               "opened": json.loads((RES6 / "test_opened.json").read_text()),
               "run1_summary": json.loads((RES6 / "run1_original" / "summary.json").read_text()),
               "iagos": {"summary": json.loads((RES6 / "iagos" / "summary.json").read_text()),
                         "metrics": pd.read_csv(RES6 / "iagos" / "metrics.csv"),
                         "paired": pd.read_csv(RES6 / "iagos" / "paired_differences.csv"),
                         "era5": pd.read_csv(RES6 / "iagos" / "rescore_l1_vs_era5.csv"),
                         "segments": pd.read_csv(RES6 / "iagos" / "segment_counts.csv"),
                         "labels": pd.read_csv(RES6 / "iagos" / "label_selection_scope.csv"),
                         "opened": json.loads((RES6 / "iagos" / "opened.json").read_text())},
               "opensky": {"summary": json.loads((RES6 / "opensky" / "summary.json").read_text()),
                           "boot": pd.read_csv(RES6 / "opensky" / "hour_bootstrap.csv")}}
    d["p7"] = load_p7()  # results/phase7: the closed 2025+ test of the Spanish airports
    return d


def split_tables(text: str) -> dict[str, str]:
    """'## T3. title' sections of readme_tables.md -> {'T3': body without the heading}."""
    out = {}
    for m in re.finditer(r"^## (T\d+[a-z]?)\. [^\n]*\n(.*?)(?=^## |\Z)", text, re.S | re.M):
        body = m.group(2).strip("\n")
        body = re.sub(r"\n+Runtime .*$", "", body, flags=re.S)
        out[m.group(1)] = body
    return out


# --------------------------------------------------------------------------- formatting
def ci(r: dict | pd.Series, col: str = "bss") -> str:
    return f"{r[col]:+.2f} [{r[col + '_lo']:+.2f}, {r[col + '_hi']:+.2f}]"


def verdict(r, col: str = "bss", ref: str = "climatology", lang: str = "en") -> str:
    t = I18N[lang]
    ref = t[ref]
    if r[col + "_lo"] > 0:
        return t["beats"].format(ref=ref)
    if r[col + "_hi"] < 0:
        return t["worse"].format(ref=ref)
    return t["same"].format(ref=ref)


def ci3(r, col: str) -> str:
    return f"{r[col]:+.3f} [{r[col + '_lo']:+.3f}, {r[col + '_hi']:+.3f}]"


def correction_effect(r, lang: str = "en") -> str:
    """Paired BSS difference corrected - raw -> plain words."""
    t = I18N[lang]
    if r["dbss_lo"] > 0:
        return t["cor_better"]
    if r["dbss_hi"] < 0:
        return t["cor_worse"]
    return t["cor_none"]


def paired(dd: pd.DataFrame, site, event, sample, a, b, block="all") -> pd.Series:
    r = dd[(dd["site"] == site) & (dd["event"] == event) & (dd["sample"] == sample) & (dd["block"] == block)
           & (dd["a"] == a) & (dd["b"] == b)]
    if len(r) != 1:
        raise KeyError(f"paired row {site}/{event}/{sample}/{a}-{b}/{block}: {len(r)} rows")
    return r.iloc[0]


def metric(m: pd.DataFrame, site, event, sample, system, block="all") -> pd.Series:
    r = m[(m["site"] == site) & (m["event"] == event) & (m["sample"] == sample) & (m["system"] == system)
          & (m["block"] == block)]
    if len(r) != 1:
        raise KeyError(f"metrics row {site}/{event}/{sample}/{system}/{block}: {len(r)} rows")
    return r.iloc[0]


# --------------------------------------------------------------------------- values
def values(d: dict, lang: str = "en") -> dict[str, str]:
    s, m = d["summary"], d["metrics"]
    T = I18N[lang]
    st = s["settings"]
    v: dict[str, str] = {
        "until": st["until"], "min_lead": str(st["min_scored_lead_h"]), "min_blocks": str(st["min_bootstrap_blocks"]),
        "min_events": str(st["min_event_times"]), "runtime_s": f"{s['runtime_s']:.0f}",
        "peak_mb": f"{s['peak_rss_mb']:.0f}", "lat_gefs": f"{st['latency_h']['gefs']:.2f}",
        "lat_ifs": f"{st['latency_h']['ifs']:.2f}", "n_bh_tested": str(s["n_paired_differences_tested"]),
        "n_bh_reject": str(s["n_paired_differences_bh_reject"]), "fdr": f"{st['fdr_q']:.0%}",
    }
    for k, cov in s["coverage"].items():
        v[f"cov.{k.replace('/', '_')}"] = cov
    # primary result per airport
    for site, p in s["primary"].items():
        cor = "pool_cor" if p["sample"] == "common" else "gefs_cor"
        raw = cor.replace("_cor", "_raw")
        k = f"p.{site}"
        v.update({f"{k}.system": T["system"][cor], f"{k}.cor": ci(p[cor]), f"{k}.raw": ci(p[raw]),
                  f"{k}.pers": ci(p["ref_pers"]), f"{k}.cor_vs_pers": ci(p[cor], "bss_pers"),
                  f"{k}.verdict": verdict(p[cor], lang=lang),
                  f"{k}.verdict_pers": verdict(p[cor], "bss_pers", "persistence", lang),
                  f"{k}.auc": f"{p[cor]['auc']:.2f}", f"{k}.n_runs": nf(p["n_runs"], lang),
                  f"{k}.n_cases": nf(p["n_cases"], lang), f"{k}.n_event_times": nf(p["n_event_times"], lang),
                  f"{k}.n_blocks": str(p["n_boot_blocks"]), f"{k}.base_rate": f"{p['base_rate']:.1%}",
                  f"{k}.multi": p["multi_model"],
                  f"{k}.sample": T["sample_common"] if p["sample"] == "common" else T["sample_gefs"],
                  f"{k}.lead_min": str(p["lead_min"]), f"{k}.lead_max": str(p["lead_max"])})
        pr = paired(d["paired_differences"], site, "E3", p["sample"], cor, raw)
        v[f"{k}.cor_minus_raw"] = ci3(pr, "dbss")
        v[f"{k}.cor_effect"] = correction_effect(pr, lang)
        v[f"{k}.rel_raw"] = f"{metric(m, site, 'E3', p['sample'], raw)['rel']:.4f}"
    # GEFS long sample, E3 (always reported next to the primary)
    for site in ("LEMD", "LEMG"):
        for sy in ("gefs_raw", "gefs_cor", "ref_pers"):
            r = metric(m, site, "E3", "gefs_long", sy)
            v[f"g.{site}.{sy}"] = ci(r) if r["reportable"] else "n/r"
        r = metric(m, site, "E3", "gefs_long", "gefs_cor")
        v[f"g.{site}.verdict"] = verdict(r, lang=lang)
        v[f"g.{site}.n_runs"] = nf(int(r["n_init_dates"]), lang)
        v[f"g.{site}.n_blocks"] = str(int(r["n_boot_blocks"]))
        v[f"g.{site}.cor_vs_pers"] = ci(r, "bss_pers")
        raw = metric(m, site, "E3", "gefs_long", "gefs_raw")
        v[f"g.{site}.rel_raw"] = f"{raw['rel']:.3f}"
        v[f"g.{site}.bs_raw"] = f"{raw['bs']:.3f}"
        v[f"g.{site}.auc_raw"] = f"{raw['auc']:.2f}"
        # reference vs reference (drift check): 2005-2019 and in-sample climatologies vs walk-forward
        v[f"g.{site}.ref_clim"] = ci(metric(m, site, "E3", "gefs_long", "ref_clim"))
        v[f"g.{site}.ref_sclim"] = ci(metric(m, site, "E3", "gefs_long", "ref_sclim"))
    # paired difference corrected - raw, GEFS long, LEMG E3
    dd = d["paired_differences"]
    r = dd[(dd["site"] == "LEMG") & (dd["event"] == "E3") & (dd["sample"] == "gefs_long") & (dd["block"] == "all")
           & (dd["a"] == "gefs_cor") & (dd["b"] == "gefs_raw")].iloc[0]
    v["d.LEMG.E3.gefs_cor_raw"] = f"{r['dbs']:+.3f} [{r['dbs_lo']:+.3f}, {r['dbs_hi']:+.3f}]"
    # correction effect on the rarer gust events at LEMG: GEFS alone vs the common pool
    for e in ("E2_15", "E2_20"):
        v[f"d.LEMG.{e}.gefs"] = ci3(paired(dd, "LEMG", e, "gefs_long", "gefs_cor", "gefs_raw"), "dbss")
        v[f"d.LEMG.{e}.pool"] = ci3(paired(dd, "LEMG", e, "common", "pool_cor", "pool_raw"), "dbss")
    # top reliability bin, pooled E3 at LEMG (common sample)
    rl = d["reliability"]
    for sy in ("pool_cor", "pool_raw"):
        r = rl[(rl["site"] == "LEMG") & (rl["event"] == "E3") & (rl["sample"] == "common") & (rl["block"] == "all")
               & (rl["system"] == sy)].sort_values("bin_lo").iloc[-1]
        v[f"rel.LEMG.{sy}.top_p"] = f"{r['p_mean']:.0%}"
        v[f"rel.LEMG.{sy}.top_o"] = f"{r['o_freq']:.0%}"
    # diurnal range (max - min over valid hours) of the mean gust, model vs matched METAR
    dg = d["diurnal_gust"]
    for (site, mod), g in dg.groupby(["site", "model"]):
        v[f"dg.{site}.{mod}.model"] = f"{g['model_gust_kt'].max() - g['model_gust_kt'].min():.2f}"
        v[f"dg.{site}.{mod}.metar"] = f"{g['metar_gust_kt'].max() - g['metar_gust_kt'].min():.2f}"
    # block-length sensitivity: corrected GEFS at LEMD on the GEFS sample, 7- vs 14-day blocks
    bl = d["block_length"]
    for bd in (7, 14):
        r = bl[(bl["site"] == "LEMD") & (bl["event"] == "E3") & (bl["sample"] == "gefs_long")
               & (bl["system"] == "gefs_cor") & (bl["block_days"] == bd)].iloc[0]
        v[f"bl.LEMD.gefs_cor.{bd}"] = ci(r)
    # fixed 2005-2019 climatology against the walk-forward one, common sample (3 decimals)
    for site in ("LEMD", "LEMG"):
        v[f"c.{site}.ref_clim"] = ci3(metric(m, site, "E3", "common", "ref_clim"), "bss")
    # walk-forward speed factors (5-95 % over runs, across lead blocks)
    f = d["factor_summary"]
    for site in ("LEMD", "LEMG"):
        g = f[(f["site"] == site) & (f["model"] == "gefs") & (f["kind"] == "speed")]
        v[f"f.{site}.gefs_speed"] = f"{g['5%'].min():.2f}-{g['95%'].max():.2f}"
    # METAR drift at LEMD, 2019 -> 2020
    y = d["metar_yearly"]
    for yr in (2019, 2020):
        r = y[(y["site"] == "LEMD") & (y["year"] == yr)].iloc[0]
        v[f"metar.LEMD.{yr}.mean"] = f"{r['mean_sknt']:.2f}"
        v[f"metar.LEMD.{yr}.le2"] = f"{r['share_le2kt']:.1%}"
        v[f"metar.LEMD.{yr}.gust"] = f"{r['share_gust_group']:.1%}"
    # observed counts
    oc = d["observed_event_counts"].set_index(["site", "event"])
    for site in ("LEMD", "LEMG"):
        for e in ("E1_15", "E1_20", "E2_20", "E3"):
            r = oc.loc[(site, e)]
            v[f"o.{site}.{e}"] = nf(int(r["verif_period_events"]), lang)
            v[f"o.{site}.{e}.vrb"] = nf(int(r["events_only_with_vrb_rule_verif_period"]), lang)
            v[f"o.{site}.{e}.rate"] = f"{r['verif_period_rate']:.1%}"
        v[f"o.{site}.miss_sus"] = str(int(oc.loc[(site, "_missing_sustained_obs_verif"), "verif_period_events"]))
        v[f"o.{site}.miss_gust"] = str(int(oc.loc[(site, "_missing_gust_window_verif"), "verif_period_events"]))
        v[f"o.{site}.n_times"] = nf(int(oc.loc[(site, "_missing_sustained_obs_verif"), "verif_period_n"]), lang)
    ec = d["event_counts"]
    v["op_flips"] = str(int(ec.loc[(ec["event"] == "E3") & (ec["block"] == "all"), "operator_flips"].sum()))
    for site in ("LEMD", "LEMG"):
        v[f"op_flips.{site}"] = str(int(ec.loc[(ec["site"] == site) & (ec["event"] == "E3") & (ec["block"] == "all"),
                                               "operator_flips"].sum()))
    # case studies
    if "case_study" in s:
        c = s["case_study"]
        v.update({"cs.time": c["peak_time"][:13] + " UTC", "cs.init": c["init"][:10], "cs.site": c["site"],
                  "cs.xw": f"{c['peak_obs_best_axis_gust_crosswind_kt']:.1f}", "cs.gust": f"{c['peak_obs_gust_kt']:.0f}"})
    if "case_study_forecast" in s:
        c = s["case_study_forecast"]
        v.update({"cs2.time": c["peak_time"][:13] + " UTC", "cs2.init": c["init"][:10], "cs2.lead": str(c["lead_h"]),
                  "cs2.p": f"{c['p_max']:.2f}", "cs2.obs": T["observed"] if c["observed"] else T["not_observed"]})
    return v


# --------------------------------------------------------------------------- blocks
def key_results(d: dict, v: dict, lang: str = "en") -> str:
    s = d["summary"]
    T = I18N[lang]
    if lang == "es":
        L = ["> **Peligro 1 · criterio de viento de configuración de pista en Madrid y Málaga** "
             f"(resultado principal, declarado de antemano: Brier skill score de E3 frente a una climatología "
             f"walk-forward, plazos nominales {v['min_lead']}-72 h, intervalo bootstrap por bloques al 95 %)", ">"]
    else:
        L = ["> **Hazard 1 · runway-configuration wind criterion at Madrid and Málaga** "
             f"(primary result, declared in advance: Brier skill score of E3 against a walk-forward climatology, "
             f"nominal leads {v['min_lead']}-72 h, 95 % block-bootstrap interval)", ">"]
    for site in ("LEMG", "LEMD"):
        if site not in s["primary"]:
            continue
        k = f"p.{site}"
        p = s["primary"][site]
        raw_word = T["raw_pool"] if p["sample"] == "common" else T["raw_gefs"]
        if lang == "es":
            L.append(f"> - **{SITE_NAME[site]}** (plazos evaluados {v[k + '.lead_min']}-{v[k + '.lead_max']} h): la "
                     f"probabilidad del {v[k + '.system']}, {v[k + '.verdict']}: BSS {v[k + '.cor']}; frente a "
                     f"persistencia {v[k + '.cor_vs_pers']}. Sin la corrección ({raw_word}): {v[k + '.raw']}; "
                     f"{v[k + '.cor_effect']} (diferencia pareada de BSS, corregido - bruto, "
                     f"{v[k + '.cor_minus_raw']}).")
        else:
            L.append(f"> - **{SITE_NAME[site]}** (scored leads {v[k + '.lead_min']}-{v[k + '.lead_max']} h): the "
                     f"probability from the {v[k + '.system']}, {v[k + '.verdict']}: BSS {v[k + '.cor']}; against "
                     f"persistence {v[k + '.cor_vs_pers']}. Without the correction ({raw_word}): {v[k + '.raw']}; "
                     f"{v[k + '.cor_effect']} (paired BSS difference, corrected - raw, {v[k + '.cor_minus_raw']}).")
    multi = {p["multi_model"] for p in s["primary"].values()}
    n_runs = " / ".join(f"{v[f'p.{x}.n_runs']} ({x})" for x in s["primary"])
    n_cases = " / ".join(f"{v[f'p.{x}.n_cases']} ({x})" for x in s["primary"])
    if lang == "es":
        L.append(f"> - {n_runs} pasadas reales del conjunto de las 00 UTC, {n_cases} pares predicción-observación, "
                 "sin mirada al futuro (verificado con tests). "
                 + ("Comparación multimodelo: informada." if multi == {"reported"} else
                    "Comparación multimodelo: **pendiente** (la muestra de IFS aún no es informable)."))
    else:
        L.append(f"> - {n_runs} real 00 UTC ensemble runs, {n_cases} forecast-observation pairs, no look-ahead "
                 "(tested). " + ("Multi-model comparison: reported." if multi == {"reported"} else
                                 "Multi-model comparison: **pending** (the IFS sample is not reportable yet)."))
    return "\n".join(L) + "\n"


def _auc(x: float, lo: float, hi: float) -> str:
    return f"{x:.3f} [{lo:.3f}, {hi:.3f}]"


def _d(x: float, lo: float, hi: float) -> str:
    return f"{x:+.3f} [{lo:+.3f}, {hi:+.3f}]"


VS_CLIM = {"en": "vs climatology", "es": "frente a la climatología"}
US_PIREPS = {"en": "US PIREPs", "es": "PIREP de EE. UU."}


def p4_headline(d: dict, lang: str = "en") -> str:
    """Phase 4 headline for the status table, from results/phase4 (AUC of L1 on the US PIREP test)."""
    s = d["p4"]["summary"]
    ps = d["p4"]["paired"]
    m = ps[(ps["event"] == "mog") & (ps["subset"] == "all") & (ps["pair"] == "L1-C")].iloc[0]
    return (f"AUC {_auc(*_l1(d))} ({US_PIREPS[lang]}; {m['d']:+.3f} {VS_CLIM[lang]})"
            if s["stage"] == "test" else "-")


def _l1(d: dict) -> tuple[float, float, float]:
    mt = d["p4"]["metrics"]
    r = mt[(mt["event"] == "mog") & (mt["subset"] == "all") & (mt["level"] == "L1")].iloc[0]
    return float(r["auc"]), float(r["lo"]), float(r["hi"])


def _p5_auc(m: pd.DataFrame, event: str, level: str) -> tuple[float, float, float]:
    r = m[(m["event"] == event) & (m["subset"] == "all") & (m["level"] == level)]
    if len(r) != 1:
        raise KeyError(f"phase 5 metrics row {event}/{level}: {len(r)} rows")
    r = r.iloc[0]
    return float(r["auc"]), float(r["lo"]), float(r["hi"])


def _p5_pair(ps: pd.DataFrame, event: str, pair: str) -> tuple[float, float, float]:
    r = ps[(ps["event"] == event) & (ps["subset"] == "all") & (ps["pair"] == pair)]
    if len(r) != 1:
        raise KeyError(f"phase 5 paired row {event}/{pair}: {len(r)} rows")
    r = r.iloc[0]
    return float(r["d"]), float(r["lo"]), float(r["hi"])


def p5_headline(d: dict, lang: str = "en") -> str:
    """Phase 5 headline for the status table, from results/phase5 (AUC of L1 on the US PIREP test)."""
    p5 = d["p5"]
    if p5["summary"]["stage"] != "test":
        return "-"
    c = _p5_pair(p5["paired"], "TURB_MOG", "L1-C")
    return f"AUC {_auc(*_p5_auc(p5['metrics'], 'TURB_MOG', 'L1'))} ({US_PIREPS[lang]}; {c[0]:+.3f} {VS_CLIM[lang]})"


def _p4i_verdict(v: str, lang: str) -> str:
    """Pre-registered verdict of results/phase4/iagos, in the document's language."""
    if lang != "es":
        return v
    for en, es in (("advantage not demonstrated over ", "ventaja no demostrada frente a "),
                   ("advantage demonstrated over ", "ventaja demostrada frente a "), ("worse than ", "peor que ")):
        if v.startswith(en):
            return es + v[len(en):]
    return v


def phase4_iagos_text(d: dict, lang: str = "en") -> str:
    """The European addendum (v0.4.1), every number and verdict read from results/phase4/iagos/summary.json."""
    s = d["p4"]["iagos"]["summary"]
    if d["p4"]["iagos"]["opened"].get("status") != "completed":
        return ""
    a, df = s["auc"], s["differences_sat"]
    au = {k: _auc(a[k]["auc"], a[k]["lo"], a[k]["hi"]) for k in ("L2", "P", "H", "C_EU")}
    dd = {k: _d(df[k]["d"], df[k]["lo"], df[k]["hi"]) for k in ("L2-C_EU", "L2-P", "L2-H")}
    vw = {k: _p4i_verdict(df[k]["verdict"], lang) for k in ("L2-C_EU", "L2-P", "L2-H")}
    r = s["refit"]
    n, ny, npr = nf(s["n_cases"], lang), nf(s["n_yes"], lang), nf(s["n_profiles"], lang)
    mt, sv = d["p4"]["iagos"]["metrics"], d["p4"]["iagos"]["sens"]
    fra = mt[(mt["event"] == "sat") & (mt["subset"] == "airport_group=FRA") & (mt["level"] == "L2")].iloc[0]
    f_n, f_y = nf(int(fra["n"]), lang), nf(int(fra["n_yes"]), lang)
    sd = sv[sv["kind"] == "difference"]
    n_sens = sd["sensitivity"].nunique()
    worse = {k: int(sd.loc[sd["name"] == f"L2-{k}", "verdict"].str.startswith("worse").sum()) for k in ("P", "H")}
    h_adv = sd.loc[(sd["name"] == "L2-H") & sd["verdict"].str.startswith("advantage demonstrated"), "sensitivity"]
    h_adv_txt = ", ".join(h_adv.str.replace(" degC", " °C").str.replace("window", "ventana").tolist() if lang == "es"
                          else h_adv.tolist())
    if lang == "es":
        return (
            "\n**Añadido europeo (v0.4.1): los modelos congelados frente a perfiles IAGOS.** *La verdad es un proxy de "
            "saturación sobreenfriada (humedad IAGOS cerca de la saturación entre -20 y 0 °C), no engelamiento "
            "observado, y es circular con pronósticos construidos con la misma temperatura y humedad.* L1 y L2 de "
            f"`v0.4.0`, sin cambios, en {n} capas de 850-400 hPa sobre una caja Francia/Alemania e Iberia, 2023-2024 "
            f"({ny} saturadas, {npr} perfiles); domina Frankfurt, con {f_n} capas y {f_y} saturadas.\n\n"
            f"> **Resultado (regla declarada de antemano):** AUC de L2 **{au['L2']}**. Frente a la climatología "
            f"IAGOS ({au['C_EU']}) {dd['L2-C_EU']}: **{vw['L2-C_EU']}**. Frente al índice GEFS en bruto P "
            f"({au['P']}) {dd['L2-P']}: **{vw['L2-P']}**. Frente a la humedad GEFS en bruto H ({au['H']}) "
            f"{dd['L2-H']}: **{vw['L2-H']}**.\n\n"
            "- *Los modelos calibrados con PIREP no mejoran los campos GEFS de los que salen* en este proxy "
            "europeo. El signo se mantiene en los sucesos de control SAT_dura y SAT_todo; en las sensibilidades, "
            f"«peor que P» en {worse['P']} de {n_sens} y «peor que H» en {worse['H']} de {n_sens}, con "
            f"{len(h_adv)} «ventaja demostrada» frente a H ({h_adv_txt}).\n"
            "- *Primera puntuación formal contra etiquetas reales, no una apertura estrictamente ciega:* el "
            "registro de exposición (E1-E7) está en [`docs/phase4_iagos_protocol.md`](docs/phase4_iagos_protocol.md).\n"
            f"- *El reajuste con IAGOS* ({r['delivered']}, retrospectivo) no alcanza la muestra mínima en su test: "
            "descriptivo, sin veredicto.\n\n"
            "![Añadido europeo de la fase 4: ROC de los seis sistemas en las capas IAGOS]"
            "(docs/img/phase4_iagos_headline.png)\n\n"
            "Detalles y limitaciones: [`docs/icing_europe.md`](docs/icing_europe.md).\n")
    return (
        "\n**European addendum (v0.4.1): the frozen models against IAGOS profiles.** *The truth is a "
        "supercooled-saturation proxy (IAGOS humidity near saturation at -20..0 degC), not observed icing, and it "
        "is circular with forecasts built from the same temperature and humidity.* L1 and L2 of `v0.4.0`, "
        f"unchanged, on {n} layers of 850-400 hPa over a France/Germany box and Iberia, 2023-2024 ({ny} saturated, "
        f"{npr} profiles); Frankfurt dominates, with {f_n} layers and {f_y} saturated.\n\n"
        f"> **Headline (rule declared in advance):** AUC of L2 **{au['L2']}**. Against the IAGOS climatology "
        f"({au['C_EU']}) {dd['L2-C_EU']}: **{vw['L2-C_EU']}**. Against the raw GEFS index P ({au['P']}) "
        f"{dd['L2-P']}: **{vw['L2-P']}**. Against the raw GEFS humidity H ({au['H']}) {dd['L2-H']}: "
        f"**{vw['L2-H']}**.\n\n"
        "- *The PIREP-calibrated models do not improve on the GEFS fields they are built from* on this European "
        "proxy. The sign holds on the control events SAT_dura and SAT_todo; in the sensitivities, \"worse than P\" "
        f"in {worse['P']} of {n_sens} and \"worse than H\" in {worse['H']} of {n_sens}, with {len(h_adv)} "
        f"\"advantage demonstrated\" over H ({h_adv_txt}).\n"
        "- *First formal scoring against real labels, not a strictly blind opening:* the exposure register "
        "(E1-E7) is in [`docs/phase4_iagos_protocol.md`](docs/phase4_iagos_protocol.md).\n"
        f"- *The IAGOS refit* ({r['delivered']}, retrospective) does not meet the minimum sample on its test: "
        "descriptive, no verdict.\n\n"
        "![Phase 4 European addendum: ROC of the six systems on the IAGOS layers]"
        "(docs/img/phase4_iagos_headline.png)\n\n"
        "Details and limitations: [`docs/icing_europe.md`](docs/icing_europe.md).\n")


def phase4_block(d: dict, lang: str = "en") -> str:
    """'What phase 4 forecasts', every number read from results/phase4."""
    s, ps = d["p4"]["summary"], d["p4"]["paired"]
    pr = s["primary"]
    c = pr["L1-C"]
    dl = pr["L1-DL"]
    west = ps[(ps["event"] == "mog") & (ps["subset"] == "region=West") & (ps["pair"] == "L1-C")].iloc[0]
    if lang == "es":
        return (
            "El engelamiento en vuelo es difícil de ver desde tierra y las cartas actuales (SIGWX, SIGMET, WAFS) son "
            "categóricas\ny deterministas. La fase 4 pide, para un nivel de crucero o de espera a uno o dos días "
            "vista, una *probabilidad*\nde engelamiento moderado o severo a partir del conjunto NOAA GEFS de 31 "
            "miembros (temperatura y humedad a 850-300 hPa\nmás los campos de potencial de engelamiento de NCEP, "
            "interpolados al nivel de vuelo), con una escalera de modelos\ndesde índices físicos hasta una regresión "
            "logística ridge, gradient boosting y una red pequeña.\n\n"
            "**La verificación es solo de EE. UU.** El único archivo público y plurianual de reportes de piloto "
            "(PIREP) cubre los\nEE. UU. contiguos, así que la habilidad se mide allí (PIREP del Iowa Environmental "
            f"Mesonet, plazos de 24-48 h, {s['n_runs']} pasadas de test, {nf(s['n_cases'], lang)} reportes: "
            f"{s['n_yes']} moderados o severos, {nf(s['n_no'], lang)} negativos explícitos). "
            "El producto de ruta se dibuja para España, pero **no se afirma ninguna habilidad sobre España**.\n\n"
            "> **Resultado principal (test de PIREP de EE. UU., 2025-2026):** AUC de la logística del conjunto L1 "
            f"**{_auc(*_l1(d))}**; frente a la climatología PIREP walk-forward {_d(c['d'], c['lo'], c['hi'])}.\n\n"
            "**Salvedades, por orden de importancia:**\n\n"
            f"- *Éxito parcial según la regla declarada de antemano.* El conjunto añade {dl['d']:+.3f} de AUC sobre el mismo "
            f"modelo alimentado solo con el miembro de control (intervalo [{dl['lo']:+.3f}, {dl['hi']:+.3f}]), por "
            f"debajo del margen de {s['success_margin']:.2f} fijado en el plan.\n"
            "- *El test se abrió dos veces* (una fuga en la frontera entrenamiento/validación hallada en la revisión; "
            "[`docs/icing.md`](docs/icing.md) sección 11). Los números principales son idénticos bit a bit en ambas "
            "pasadas.\n"
            f"- *El Oeste no supera a la climatología:* L1 - C {_d(west['d'], west['lo'], west['hi'])}.\n\n"
            "![Resultado principal de la fase 4: ROC en el test de EE. UU. y el producto de ruta en España]"
            "(docs/img/phase4_headline.png)\n\n"
            "Detalles, limitaciones y reproducción: [`docs/icing.md`](docs/icing.md).\n")
    return (
        "In-flight icing is hard to see from the ground and today's charts (SIGWX, SIGMET, WAFS) are categorical\n"
        "and deterministic. Phase 4 asks, for a cruise or holding level one to two days ahead, for a *probability*\n"
        "of moderate-or-severe icing from the 31-member NOAA GEFS ensemble (temperature and humidity at 850-300 hPa\n"
        "plus the NCEP icing-potential fields, interpolated to the flight level), with a ladder of models\n"
        "from physical indices up to a ridge logistic regression, gradient boosting and a small network.\n\n"
        "**Verification is US-only.** The only public, multi-year pilot-report (PIREP) archive covers the contiguous\n"
        "US, so skill is scored there (Iowa Environmental Mesonet PIREPs, leads 24-48 h, "
        f"{s['n_runs']} test runs, {nf(s['n_cases'], lang)} reports: {s['n_yes']} moderate or severe, "
        f"{nf(s['n_no'], lang)} explicit negatives). "
        "The route product is drawn for Spain, but **no skill is claimed over Spain**.\n\n"
        f"> **Headline (US PIREP test, 2025-2026):** AUC of the ensemble logistic L1 "
        f"**{_auc(*_l1(d))}**; against the walk-forward PIREP climatology {_d(c['d'], c['lo'], c['hi'])}.\n\n"
        "**Caveats, in the order they matter:**\n\n"
        f"- *Partial success by the rule declared in advance.* The ensemble adds {dl['d']:+.3f} AUC over the same model "
        f"fed only the control member (interval [{dl['lo']:+.3f}, {dl['hi']:+.3f}]), below the "
        f"{s['success_margin']:.2f} margin fixed in the plan.\n"
        "- *The test was opened twice* (a train/validation boundary leak found by review; "
        "[`docs/icing.md`](docs/icing.md) section 11). The primary numbers are bit-identical in both runs.\n"
        f"- *The West does not beat climatology:* L1 - C {_d(west['d'], west['lo'], west['hi'])}.\n\n"
        "![Phase 4 headline: ROC on the US test and the Spanish route product](docs/img/phase4_headline.png)\n\n"
        "Details, limitations and reproduction: [`docs/icing.md`](docs/icing.md).\n")


def phase5_block(d: dict, lang: str = "en") -> str:
    """'What phase 5 forecasts', every number read from results/phase5 (run 2, and run 1 for the comparison)."""
    p5 = d["p5"]
    s, m, ps = p5["summary"], p5["metrics"], p5["paired"]
    l1 = _auc(*_p5_auc(m, "TURB_MOG", "L1"))
    l1_c = _d(*_p5_pair(ps, "TURB_MOG", "L1-C"))
    l1_dl = _d(*_p5_pair(ps, "TURB_MOG", "L1-DL"))
    cat = _auc(*_p5_auc(m, "TURB_CAT", "L1"))
    noconv = _auc(*_p5_auc(m, "TURB_NOCONV", "L1"))
    r1_l1 = _auc(*_p5_auc(p5["run1_metrics"], "TURB_MOG", "L1"))
    r1_l1_c = _d(*_p5_pair(p5["run1_paired"], "TURB_MOG", "L1-C"))
    margin, adv = s["success_margin"], s["advantage_over_best_reference"]
    verdict_word = {"en": {"success": "success", "partial success": "partial success"},
                    "es": {"success": "éxito", "partial success": "éxito parcial"}}[lang].get(
        s["verdict"], s["verdict"])
    n_runs, n_cases = s["n_runs"], nf(s["n_cases"], lang)
    n_yes, n_no = nf(s["n_yes"], lang), nf(s["n_no"], lang)
    if lang == "es":
        return (
            "La turbulencia en aire claro (CAT) se pronostica hoy con cartas deterministas (SIGWX, SIGMET, WAFS). "
            "La fase 5 pide, para un nivel de vuelo (de FL240 a unos FL445) a uno o dos días vista, una "
            "*probabilidad*\nde turbulencia moderada o peor a partir del conjunto NOAA GEFS de 31 miembros (viento, "
            "temperatura y geopotencial a 400-100 hPa y sus derivadas horizontales, convertidos en cizalladura, "
            "índices tipo Ellrod y número de Richardson, y una combinación tipo GTG), con la misma escalera de "
            "modelos que la fase 4: desde índices sueltos hasta una regresión logística ridge, gradient boosting y "
            "una red pequeña.\n\n"
            "**La verificación es solo de EE. UU.** Los PIREP del Iowa Environmental Mesonet son el único archivo "
            "público y plurianual de reportes de turbulencia, y cubren los EE. UU. contiguos; ahí se mide la "
            f"habilidad (plazos de 24-48 h, {n_runs} pasadas de test, {n_cases} reportes: {n_yes} de turbulencia "
            f"moderada o peor, {n_no} negativos explícitos). El producto de ruta se dibuja para España, pero "
            "**no se afirma ninguna habilidad sobre España**.\n\n"
            "> **Resultado principal (test de PIREP de EE. UU., 2025-2026):** AUC de la logística del conjunto L1 "
            f"**{l1}**; frente a la climatología PIREP walk-forward {l1_c}; frente al mismo modelo alimentado solo "
            f"con el miembro de control {l1_dl}. Veredicto de la regla declarada de antemano: **{verdict_word}** (margen "
            f"sobre la mejor referencia {adv:.3f}, por encima de los {margin:.2f} fijados en el plan).\n\n"
            "**Salvedades, por orden de importancia:**\n\n"
            "- *El test se abrió dos veces* (la revisión halló problemas de protocolo, no numéricos; "
            "[`docs/turbulence.md`](docs/turbulence.md) sección 12). La segunda pasada es una pasada corregida, no "
            "un conjunto de reserva nuevo: mismas personas y mismo periodo de test, con las correcciones de protocolo en el código. Los resultados "
            f"principales coinciden hasta el tercer decimal (AUC de L1 {r1_l1} en la primera pasada, {l1} en la "
            f"segunda; L1 - C {r1_l1_c} y {l1_c}).\n"
            "- *Contaminación del suceso y de la verdad.* El suceso verificado mezcla turbulencia convectiva y de "
            "onda de montaña con CAT, y los reportes casi nunca dicen cuál es: restringido a los reportes tipados "
            f"CAT el AUC de L1 es {cat}, y fuera de junio-agosto y sin palabra convectiva {noconv}. Además, en la "
            "primera pasada se leyeron etiquetas del periodo de test antes de congelar las decisiones (caché de "
            "etiquetas y 100 reportes de la muestra de comprobación del parser, leídos a mano); no se ajustó ni "
            "puntuó nada con ellas, pero se leyeron.\n"
            "- *La verdad es sesgada y no hay tasa base.* Los PIREP son subjetivos y siguen al tráfico, y los "
            "positivos superan a los negativos por quién reporta, no por la atmósfera: solo se afirma habilidad de "
            "ordenación (AUC); las probabilidades están calibradas a la muestra PIREP, no a la atmósfera.\n\n"
            "![Resultado principal de la fase 5: ROC en el test de EE. UU. y la sección de ruta en España]"
            "(docs/img/phase5_headline.png)\n\n"
            "Detalles, limitaciones y reproducción: [`docs/turbulence.md`](docs/turbulence.md).\n")
    return (
        "Clear-air turbulence (CAT) is forecast today with deterministic charts (SIGWX, SIGMET, WAFS). Phase 5 "
        "asks, for a flight level (FL240 to about FL445) one to two days ahead, for a *probability*\n"
        "of moderate-or-worse turbulence from the 31-member NOAA GEFS ensemble (wind, temperature and geopotential "
        "at 400-100 hPa and their horizontal derivatives, turned into shear, Ellrod-type and Richardson-number "
        "indices and a GTG-type combination), with the same ladder of models as phase 4: from single indices up to "
        "a ridge logistic regression, gradient boosting and a small network.\n\n"
        "**Verification is US-only.** Iowa Environmental Mesonet PIREPs are the only public, multi-year archive of "
        "turbulence reports, and they cover the contiguous US; skill is scored there "
        f"(leads 24-48 h, {n_runs} test runs, {n_cases} reports: {n_yes} moderate-or-worse turbulence, {n_no} "
        "explicit negatives). The route product is drawn for Spain, but **no skill is claimed over Spain**.\n\n"
        "> **Headline (US PIREP test, 2025-2026):** AUC of the ensemble logistic L1 "
        f"**{l1}**; against the walk-forward PIREP climatology {l1_c}; against the same model fed only the "
        f"control member {l1_dl}. Verdict by the rule declared in advance: **{verdict_word}** (margin over the best "
        f"reference {adv:.3f}, above the {margin:.2f} fixed in the plan).\n\n"
        "**Caveats, in the order they matter:**\n\n"
        "- *The test was opened twice* (the review found protocol problems, not numerical ones; "
        "[`docs/turbulence.md`](docs/turbulence.md) section 12). The second run is a corrected run, not a fresh "
        "holdout: same people and same test period, with the protocol fixes in the code. The headline results agree to the third decimal "
        f"(L1 AUC {r1_l1} in run 1, {l1} in run 2; L1 - C {r1_l1_c} and {l1_c}).\n"
        "- *Contamination of the event and of the truth.* The verified event mixes convective and mountain-wave "
        "turbulence with CAT, and the reports almost never say which: restricted to reports typed CAT the L1 AUC "
        f"is {cat}, and outside June-August with no convective word {noconv}. Also, in run 1 labels from the test "
        "period were read before the choices were frozen (the label cache, and 100 reports of the parser check "
        "sample, read by hand); nothing was fitted or scored on them, but they were read.\n"
        "- *The truth is biased and there is no base rate.* PIREPs are subjective and follow traffic, and the "
        "positives outnumber the negatives because of who reports, not because of the atmosphere: only ranking "
        "skill (AUC) is claimed; probabilities are calibrated to the PIREP sample, not to the atmosphere.\n\n"
        "![Phase 5 headline: ROC on the US test and the Spanish route section](docs/img/phase5_headline.png)\n\n"
        "Details, limitations and reproduction: [`docs/turbulence.md`](docs/turbulence.md).\n")


def _bss(x: float, lo: float, hi: float) -> str:
    return f"{x:+.3f} [{lo:+.3f}, {hi:+.3f}]"


def _p6_row(d: dict, system: str) -> pd.Series:
    m = d["p6"]["metrics"]
    r = m[(m["event"] == "ISSR") & (m["subset"] == "all") & (m["system"] == system)]
    if len(r) != 1:
        raise KeyError(f"phase 6 metrics row ISSR/all/{system}: {len(r)} rows")
    return r.iloc[0]


def _iagos_row(d: dict, subset: str, system: str) -> pd.Series:
    m = d["p6"]["iagos"]["metrics"]
    r = m[(m["subset"] == subset) & (m["system"] == system) & (m["event"] == "any_ge100")]
    if len(r) != 1:
        raise KeyError(f"phase 6 IAGOS metrics row {subset}/{system}: {len(r)} rows")
    return r.iloc[0]


def _iagos_pair(d: dict, subset: str, a: str, b: str) -> pd.Series:
    p = d["p6"]["iagos"]["paired"]
    r = p[(p["subset"] == subset) & (p["a"] == a) & (p["b"] == b)]
    if len(r) != 1:
        raise KeyError(f"phase 6 IAGOS paired row {subset}/{a}-{b}: {len(r)} rows")
    return r.iloc[0]


def _dd(r: pd.Series) -> str:
    return f"{r['d_brier']:+.4f} [{r['d_lo']:+.4f}, {r['d_hi']:+.4f}]"


def _era5_diff(d: dict) -> str:
    e = d["p6"]["iagos"]["era5"]
    r = e[e["table"] == "paired"]
    if len(r) != 1:
        raise KeyError(f"phase 6 IAGOS ERA5 paired row: {len(r)} rows")
    r = r.iloc[0]
    return _bss(r["d_brier"], r["d_lo"], r["d_hi"])


def _iagos_bss(d: dict) -> str:
    r = _iagos_row(d, "primary: all years", "L1")
    return _bss(r["bss"], r["bss_lo"], r["bss_hi"])


def p6_headline(d: dict, lang: str = "en") -> str:
    """Phase 6 headline for the status table: step 1 (Madrid soundings) and step 2 (IAGOS), L1 against climatology."""
    s = d["p6"]["summary"]
    b = _bss(*s["bss_L1_vs_C"])
    if lang == "es":
        return (f"Paso 1: L1 {VS_CLIM[lang]} BSS {b} (sondeos de Madrid); paso 2: L1 congelado {VS_CLIM[lang]} "
                f"BSS {_iagos_bss(d)} (IAGOS), L1 - ERA5 {_era5_diff(d)}")
    return (f"Step 1: L1 {VS_CLIM[lang]} BSS {b} (Madrid soundings); step 2: frozen L1 {VS_CLIM[lang]} "
            f"BSS {_iagos_bss(d)} (IAGOS), L1 - ERA5 {_era5_diff(d)}")


def phase6_block(d: dict, lang: str = "en") -> str:
    """'What phase 6 forecasts' (step 1), every number read from results/phase6."""
    s = d["p6"]["summary"]
    n, events, blocks_n = nf(s["n"], lang), nf(s["events"], lang), s["n_blocks"]
    base = f"{s['base_rate']:.3f}"
    l1_c, l1_p = _bss(*s["bss_L1_vs_C"]), _bss(*s["bss_L1_vs_P"])
    auc = f"{s['auc_L1']:.3f}"
    e0 = _p6_row(d, "E0")
    e0_c = _bss(e0["bss_C"], e0["bss_C_lo"], e0["bss_C_hi"])
    pp = _p6_row(d, "P")
    p_c = _bss(pp["bss_C"], pp["bss_C_lo"], pp["bss_C_hi"])
    l4 = _p6_row(d, "L4")
    l4_c = f"{l4['bss_C']:+.3f}"
    r1 = _bss(*d["p6"]["run1_summary"]["bss_L1_vs_C"])
    opened = d["p6"]["opened"]
    n_open = sum(1 for o in opened if "kind" not in o)
    n_resc = sum(1 for o in opened if o.get("kind", "").startswith("reference-rescore"))
    ia = d["p6"]["iagos"]
    i_l1 = _iagos_row(d, "primary: all years", "L1")
    i_e0 = _iagos_row(d, "primary: all years", "E0")
    i_bss, i_e0_bss = _iagos_bss(d), _bss(i_e0["bss"], i_e0["bss_lo"], i_e0["bss_hi"])
    i_era5 = _era5_diff(d)
    i_n, i_ev, i_days, i_blocks = nf(int(i_l1["n"]), lang), int(i_l1["events"]), int(i_l1["event_days"]), int(i_l1["n_blocks"])
    seg = ia["segments"]
    n_2024 = nf(int(seg.loc[seg["issue_year"] == 2024, "segments"].sum()), lang)
    t1 = _iagos_row(d, "ladder test 2024", "L1")
    t2 = _iagos_row(d, "ladder test 2024", "L2_JOINT")
    d_l2 = _dd(_iagos_pair(d, "ladder test 2024: vs frozen L1", "L2_JOINT", "L1"))
    d_j = _dd(_iagos_pair(d, "ladder test 2024: vs frozen L1", "L1_JOINT", "L1"))
    lab = ia["labels"]
    fr24 = nf(int(lab.loc[(lab["area"] == "france") & (lab["issue_year"] == 2024), "selected_open3"].sum()), lang)
    other = lab[~((lab["area"] == "france") & (lab["issue_year"] == 2024))]
    no_gefs = nf(int((other["selected_open3"] - other["selected_open3_with_gefs"]).sum()), lang)
    n_open2 = sum(1 for o in ia["opened"] if "kind" not in o)
    three = {"en": {3: "three times"}, "es": {3: "tres veces"}}[lang].get(n_open2, str(n_open2))
    osk = d["p6"]["opensky"]
    ob = osk["boot"].set_index("what")
    hi = ob[ob.index.str.startswith("km at P>=thr")].iloc[0]
    av = ob[ob.index.str.startswith("avoidable / high-P")].iloc[0]
    o_high = f"{100 * hi['estimate']:.1f} % [{100 * hi['boot_low']:.1f}, {100 * hi['boot_high']:.1f}]"
    o_av = f"{100 * av['estimate']:.0f} % [{100 * av['boot_low']:.0f}, {100 * av['boot_high']:.0f}]"
    o_hours = int(osk["summary"]["hours_valid"])
    o_km = f"{osk['summary']['km_total'] / 1e6:.2f}"
    o_label = osk["summary"]["label"]
    success = s["verdict"].startswith("success")
    verdict_word = {"en": ("success" if success else "not a success"),
                    "es": ("éxito" if success else "sin éxito")}[lang]
    resc = {"en": {1: "once"}, "es": {1: "una vez"}}[lang].get(n_resc, str(n_resc))
    two = {"en": {1: "once", 2: "twice"}, "es": {1: "una vez", 2: "dos veces"}}[lang].get(n_open, str(n_open))
    if lang == "es":
        return (
            "Una estela persistente solo se mantiene donde el aire está sobresaturado respecto al hielo (ISSR: "
            "humedad relativa sobre hielo de 100 % o más), y los modelos dicen poco de eso. El paso 1 de la fase 6 "
            "pide, para los niveles de 300, 250 y 200 hPa a uno o dos días vista (plazos de 24 y 36 h), una "
            "*probabilidad* de ISSR a partir del conjunto NOAA GEFS de 31 miembros, con una escalera de modelos "
            "desde el conjunto en bruto hasta una regresión logística calibrada sobre el conjunto.\n\n"
            "**La verificación es de una sola estación.** La verdad son los radiosondeos IGRA2 de Madrid 08221 "
            f"(años de test 2023-2026, {n} casos con sondeo, {events} sucesos ISSR, tasa base {base}, "
            f"{blocks_n} bloques de siete días para el bootstrap). Los mapas y las secciones de ruta sobre España "
            "son el mismo modelo aplicado en otros sitios, **sin habilidad verificada allí**, y **no se verifica "
            "ninguna estela**.\n\n"
            "> **Resultado principal (sondeos de Madrid, test 2023-2026):** Brier skill score de la logística del "
            f"conjunto L1 frente a la climatología **{l1_c}**; frente a la persistencia {l1_p}; AUC {auc}. "
            f"Veredicto de la regla declarada de antemano: **{verdict_word}**.\n\n"
            "**Salvedades, por orden de importancia:**\n\n"
            f"- *El test se abrió {two}* (la revisión halló defectos de protocolo, no de resultados: cortes en el "
            "momento de emisión, estado de la persistencia y procedencia; [`docs/contrails.md`](docs/contrails.md) "
            "sección 11), con las mismas decisiones congeladas. El resultado principal de la primera pasada es el "
            f"mismo hasta el tercer decimal ({r1}). Además, la referencia de persistencia P se volvió a puntuar "
            f"{resc} tras una segunda revisión, sin reajustar ningún modelo: la segunda pasada ya no es una "
            "primera apertura.\n"
            f"- *El GEFS en bruto no sirve para esto:* el conjunto crudo es peor que la climatología (BSS {e0_c}), "
            "porque casi nunca sobresatura; toda la habilidad viene de calibrarlo. Y la climatología y la "
            f"persistencia no se distinguen entre sí (P frente a C {p_c}).\n"
            "- *La verdad es débil:* la humedad del sondeo se reconstruye a partir de la depresión del punto de "
            "rocío, con un código grueso y un sensor mal documentado, y se compara un punto de globo con una "
            "celda de 0.5 grados. Es habilidad frente a un radiosondeo, no frente a estelas observadas.\n"
            f"- *El nivel entregado (L1) se eligió en 2022;* en el test L4 es algo mejor ({l4_c}).\n\n"
            "![Resultado principal de la fase 6: fiabilidad de P(ISSR) antes y después de la corrección, y un mapa "
            "de pronóstico a FL340](docs/img/phase6_headline.png)\n\n"
            "**Paso 2: la humedad in situ de IAGOS como segunda verdad.** El mismo modelo del paso 1, congelado, se "
            "puntúa contra la humedad medida por aviones comerciales (IAGOS) en tramos de crucero de unos 55 km "
            f"sobre Iberia y el corredor de Canarias, 2022-2024: {i_n} tramos, {i_ev} sucesos ISSR en {i_days} "
            f"días con suceso, {i_blocks} bloques de siete días.\n\n"
            "> **Resultado principal (tramos IAGOS, paso 2):** Brier skill score del L1 congelado frente a la "
            f"climatología **{i_bss}**; el GEFS en bruto da {i_e0_bss}; diferencia pareada de Brier L1 - análisis "
            f"ERA5 (una referencia que conoce el estado en el momento válido, no un pronóstico) **{i_era5}**.\n\n"
            "**Salvedades del paso 2, por orden de importancia:**\n\n"
            f"- *El test de 2024 se abrió {three}* (la primera pasada no es válida: un error de fuga dejó que el "
            "modelo leyera la observación; [`docs/contrails_iagos.md`](docs/contrails_iagos.md) sección 6), y el "
            f"test de 2024 de la escalera incluye {n_2024} tramos cuya humedad ya habían leído las dos primeras "
            "aperturas.\n"
            "- *Entrenar con IAGOS no superó con claridad al modelo congelado.* En el test de 2024 L2_JOINT tiene "
            f"un Brier puntual algo mejor que el L1 congelado ({t2['brier']:.4f} frente a {t1['brier']:.4f}), pero "
            f"la diferencia es incierta ({d_l2}); el nivel elegido en validación, L1_JOINT, es peor que el L1 "
            f"congelado ({d_j}).\n"
            f"- *Etiquetas leídas sin puntuarse.* El código de la tercera apertura leyó {fr24} tramos de Francia de "
            f"2024 (zona solo de entrenamiento en el año de test) y {no_gefs} tramos sin resúmenes GEFS; ninguno "
            "entró en un ajuste, una selección ni una puntuación. El código se endureció después de la apertura y "
            "no se volvió a ejecutar sobre etiquetas IAGOS.\n"
            f"- *IAGOS mide humedad, no estelas,* y la muestra está concentrada: {n_2024} de los {i_n} tramos son "
            f"de 2024, solo hay {i_days} días con suceso y casi todos los tramos verifican a las 12 UTC.\n\n"
            "![Paso 2 de la fase 6: fiabilidad en los tramos IAGOS y habilidad por subconjuntos]"
            "(docs/img/phase6_iagos_headline.png)\n\n"
            f"**Paso 3: exposición modelada del tráfico (OpenSky).** *{o_label[0].upper() + o_label[1:]}* "
            "(exposición modelada, no estelas observadas). El L1 congelado del paso 1 se aplica sobre la caja "
            "ibérica (35-44.5 N, 10 O-4.5 E; 300, 250 y 200 hPa) en "
            f"{o_hours} horas válidas a las 12 UTC elegidas con una regla que solo mira los pronósticos, y se cruza "
            f"con el tráfico de crucero de OpenSky ({o_km} millones de km volados). Es descriptivo: sin "
            "puntuación, sin veredicto, sin verificación.\n\n"
            f"> **Resultado ({o_hours} horas, porcentajes ponderados por kilómetros volados; exposición modelada, "
            f"no estelas observadas):** {o_high} de los kilómetros se volaron donde la P(ISSR) pronosticada era 0.5 "
            f"o más, y {o_av} de esos kilómetros habrían estado en una clase inferior a un nivel del modelo de "
            "distancia (50 hPa, unos 1.8 km). Los porcentajes se ponderan por kilómetros volados, no por vuelos ni "
            "por horas; los intervalos son un bootstrap sobre las horas.\n\n"
            "**Limitaciones del paso 3, tal cual:**\n\n"
            f"- {o_hours} horas a las 12 UTC no son una climatología: los porcentajes no son los de todo el tráfico "
            "de 2023-2026.\n"
            "- El nivel adyacente está a 50 hPa (unos 1.8 km), más que un cambio de nivel habitual. No hay "
            "condición de Schmidt-Appleman (así que no hay formación) ni recomendación de evitar nada: se ignoran "
            "el control de tráfico, el combustible, los sectores y el tiempo.\n"
            "- La cobertura ADS-B depende de los receptores: faltan las aeronaves sin ADS-B Out y hay huecos en los "
            "bordes y sobre el mar.\n\n"
            "![Paso 3 de la fase 6: kilómetros por nivel y clase de P(ISSR), y kilómetros evitables (exposición "
            "modelada, no estelas observadas)](docs/img/phase6_opensky_exposure.png)\n\n"
            "Detalles, limitaciones y reproducción: [`docs/contrails.md`](docs/contrails.md) (paso 1), "
            "[`docs/contrails_iagos.md`](docs/contrails_iagos.md) (paso 2) y "
            "[`docs/contrails_opensky.md`](docs/contrails_opensky.md) (paso 3).\n")
    return (
        "A persistent contrail lasts only where the air is ice-supersaturated (ISSR: relative humidity over ice "
        "of 100 % or more), and models say little about it. Step 1 of phase 6 asks, for the 300, 250 and 200 hPa "
        "levels one to two days ahead (leads 24 and 36 h), for a *probability* of ISSR from the 31-member NOAA "
        "GEFS ensemble, with a ladder of models from the raw ensemble up to a calibrated logistic regression on "
        "the ensemble.\n\n"
        "**Verification is one station.** The truth is IGRA2 radiosondes at Madrid 08221 "
        f"(test years 2023-2026, {n} cases with a sounding, {events} ISSR events, base rate {base}, "
        f"{blocks_n} seven-day blocks for the bootstrap). The maps and route sections over Spain are the same "
        "model applied elsewhere, **with no skill verified there**, and **no contrail is verified**.\n\n"
        "> **Headline (Madrid sounding test, 2023-2026):** Brier skill score of the ensemble logistic L1 against "
        f"climatology **{l1_c}**; against persistence {l1_p}; AUC {auc}. "
        f"Verdict by the rule declared in advance: **{verdict_word}**.\n\n"
        "**Caveats, in the order they matter:**\n\n"
        f"- *The test was opened {two}* (the review found protocol defects, not result defects: issue-time "
        "cutoffs, persistence state and provenance; [`docs/contrails.md`](docs/contrails.md) section 11), with "
        f"the same frozen choices. The primary result of the first run is the same to the third decimal ({r1}). "
        f"The persistence reference P was also re-scored {resc} after a second review, with no model "
        "refitted: the second run is no longer a first opening.\n"
        f"- *The raw GEFS is no use for this:* the raw ensemble is worse than climatology (BSS {e0_c}) because it "
        "almost never supersaturates; all the skill comes from the calibration. And climatology and persistence "
        f"are indistinguishable from each other (P against C {p_c}).\n"
        "- *The truth is weak:* sonde humidity is reconstructed from the dewpoint depression, with a coarse code "
        "and a poorly documented sensor, and a balloon point is compared with a 0.5-degree cell. It is skill "
        "against a radiosonde, not against observed contrails.\n"
        f"- *The delivered level (L1) was chosen on 2022;* on the test L4 is marginally better ({l4_c}).\n\n"
        "![Phase 6 headline: reliability of P(ISSR) before and after the correction, and a forecast map at "
        "FL340](docs/img/phase6_headline.png)\n\n"
        "**Step 2: IAGOS in-situ humidity as a second truth.** The same step-1 model, frozen, is scored against "
        "humidity measured by airliners (IAGOS) on cruise segments of about 55 km over Iberia and the Canaries "
        f"corridor, 2022-2024: {i_n} segments, {i_ev} ISSR events on {i_days} event-days, {i_blocks} "
        "seven-day blocks.\n\n"
        "> **Headline (IAGOS segments, step 2):** Brier skill score of the frozen L1 against climatology "
        f"**{i_bss}**; the raw GEFS gives {i_e0_bss}; paired Brier difference L1 - ERA5 analysis (a reference "
        f"that knows the state at the valid time, not a forecast) **{i_era5}**.\n\n"
        "**Caveats of step 2, in the order they matter:**\n\n"
        f"- *The 2024 test was opened {three}* (run 1 is invalid: a leakage bug let the model read the "
        "observation; [`docs/contrails_iagos.md`](docs/contrails_iagos.md) section 6), and the ladder's 2024 test "
        f"set includes {n_2024} segments whose humidity the first two openings had already read.\n"
        "- *Training on IAGOS did not clearly beat the frozen model.* On the 2024 test L2_JOINT has a slightly "
        f"better point Brier than the frozen L1 ({t2['brier']:.4f} against {t1['brier']:.4f}), but the difference "
        f"is uncertain ({d_l2}); the level chosen on validation, L1_JOINT, is worse than the frozen L1 ({d_j}).\n"
        f"- *Labels read without being scored.* The opening-3 code read {fr24} France segments of 2024 (a "
        f"training-only area in the test year) and {no_gefs} segments without GEFS summaries; none entered a "
        "fit, a selection or a score. The code was hardened after the opening and was not re-run on IAGOS "
        "labels.\n"
        f"- *IAGOS measures humidity, not contrails,* and the sample is concentrated: {n_2024} of the {i_n} "
        f"segments are from 2024, there are only {i_days} event-days, and nearly all segments verify at 12 UTC.\n\n"
        "![Phase 6 step 2: reliability on IAGOS segments and skill by subset](docs/img/phase6_iagos_headline.png)\n\n"
        f"**Step 3: modelled traffic exposure (OpenSky).** *{o_label[0].upper() + o_label[1:]}.* The frozen step-1 "
        "L1 is applied over the Iberian box (35-44.5 N, 10 W-4.5 E; 300, 250 and 200 hPa) for "
        f"{o_hours} valid hours at 12 UTC chosen by a rule on the forecasts only, and crossed with OpenSky cruise "
        f"traffic ({o_km} million km flown). It is descriptive: no score, no verdict, no verification.\n\n"
        f"> **Result ({o_hours} hours, shares weighted by kilometres flown; {o_label}):** {o_high} of the "
        f"kilometres were flown where the forecast P(ISSR) was 0.5 or more, and {o_av} of those kilometres would "
        "have been in a lower class one model level away (50 hPa, about 1.8 km). The percentages are weighted by "
        "kilometres flown, not by flights or hours; the intervals are a bootstrap over the hours.\n\n"
        "**Limitations of step 3, as they stand:**\n\n"
        f"- {o_hours} hours at 12 UTC are not a climatology: the shares are not those of all 2023-2026 traffic.\n"
        "- The adjacent level is 50 hPa (about 1.8 km), more than a usual level change. There is no "
        "Schmidt-Appleman condition (so no formation) and no recommendation to avoid anything: traffic control, "
        "fuel, sectors and weather are ignored.\n"
        "- ADS-B coverage depends on the receivers: aircraft without ADS-B Out are absent, with gaps at the "
        "edges and over the sea.\n\n"
        "![Phase 6 step 3: kilometres by level and class of P(ISSR), and avoidable kilometres (modelled exposure, "
        "not observed contrails)](docs/img/phase6_opensky_exposure.png)\n\n"
        "Details, limitations and reproduction: [`docs/contrails.md`](docs/contrails.md) (step 1), "
        "[`docs/contrails_iagos.md`](docs/contrails_iagos.md) (step 2) and "
        "[`docs/contrails_opensky.md`](docs/contrails_opensky.md) (step 3).\n")


def _p3_row(d: dict, scope: str, system: str, experiment: str | None = None) -> pd.Series:
    m = d["p3"]["metrics"]
    r = m[(m["scope"] == scope) & (m["system"] == system) & (m["night"] == "N1") & (m["issue"] == "morning")
          & (m["experiment"].isna() if experiment is None else (m["experiment"] == experiment))]
    if len(r) != 1:
        raise KeyError(f"phase 3 metrics row {scope}/{system}/{experiment}: {len(r)} rows")
    return r.iloc[0]


P3_PRIMARY = "PRIMARY LEMD lvp N1 morning Oct-Mar"


def _p3_bss(r: pd.Series, ref: str = "C") -> str:
    return _bss(r[f"bss_{ref}"], r[f"bss_{ref}_lo"], r[f"bss_{ref}_hi"])


def p3_headline(d: dict, lang: str = "en") -> str:
    """Phase 3 headline for the status table: BSS of L1 against climatology, LEMD LVP, October-March."""
    r = _p3_row(d, P3_PRIMARY, "L1")
    return (f"LEMD LVP, Oct-Mar nights: L1 BSS {_p3_bss(r)} {VS_CLIM[lang]}" if lang == "en"
            else f"LVP en LEMD, noches de oct-mar: L1 BSS {_p3_bss(r)} {VS_CLIM[lang]}")


def phase3_block(d: dict, lang: str = "en") -> str:
    """'What phase 3 forecasts' (fog and approximate LVP), every number read from results/phase3."""
    s = d["p3"]["summary"]
    pr = s["primary"]
    l1, ifs, gefs = (_p3_row(d, P3_PRIMARY, x) for x in ("L1", "L1-ifs", "L1-gefs"))
    pc = _p3_row(d, P3_PRIMARY, "P")
    deliv = _p3_row(d, P3_PRIMARY, "X-I4-hgb", "delivered")
    mg_l1 = _p3_row(d, "LEMG lvp all-year", "L1")
    mg_v800 = _p3_row(d, "LEMG v800 all-year", "L1")
    tr = _p3_row(d, "train-airports v800 Oct-Mar (labels seen in development)", "X-I4-hgb", "delivered")
    n, ev, blocks_n = nf(pr["n"], lang), pr["n_events"], int(l1["n_blocks"])
    both = pr["seasons_L1_beats_C"] == pr["seasons_L1_beats_P"] == pr["seasons"]
    success = s["verdict"] == "success"
    n_open = len(d["p3"]["opened"]["recoveries"]) + 1 if isinstance(d["p3"]["opened"], dict) else len(d["p3"]["opened"])
    verdict_word = {"en": "success" if success else s["verdict"],
                    "es": "éxito" if success else s["verdict"]}[lang]
    once = {"en": "once", "es": "una sola vez"}[lang] if n_open == 1 else str(n_open)
    if lang == "es":
        return (
            "La visibilidad baja y el techo bajo activan los Procedimientos de Baja Visibilidad (LVP) en "
            "Madrid-Barajas: menos movimientos, aproximaciones CAT II/III, combustible extra y alternativos que se "
            "deciden la tarde anterior. La fase 3 da la probabilidad de que la **noche siguiente (00-12 UTC)** tenga "
            "LVP aproximado (el criterio del AIP aplicado al METAR: RVR de 700 m o menos, visibilidad por debajo de "
            "800 m sin RVR, o techo por debajo de 300 ft), emitida a las 07:40 UTC con las pasadas de las 00 UTC de "
            "IFS ENS y GEFS. Ninguno de los conjuntos globales archivados pronostica visibilidad ni nube baja, así "
            "que una pequeña capa estadística convierte humedad, viento, estabilidad, nubosidad y techo GEFS cerca "
            "de la superficie en una probabilidad; como Barajas tiene pocas noches de niebla por invierno, aprende "
            "también de seis aeropuertos españoles propensos a la niebla y mantiene una capa local de tres "
            "parámetros para el criterio de Barajas.\n\n"
            "**La verificación es de Barajas y de Málaga, solo con METAR.** Contra la climatología y la persistencia "
            f"walk-forward, en las mismas noches de octubre a marzo (temporadas de test 2022-23 a otoño de 2026): "
            f"{n} noches, {ev} con LVP aproximado, {blocks_n} bloques semanales para el bootstrap.\n\n"
            "> **Resultado principal (LVP aproximado en Madrid-Barajas, noche siguiente, test 2022-2026):** Brier "
            f"skill score de la logística conjunta L1 frente a la climatología **{_p3_bss(l1)}**; frente a la "
            f"persistencia {_p3_bss(l1, 'P')}"
            + (f"; mejor que ambas en las {pr['seasons']} temporadas" if both else "")
            + f". Veredicto de la regla declarada de antemano: **{verdict_word}**. El modelo entregado, elegido en "
            f"validación (X-I4-hgb), da {_p3_bss(deliv)}.\n\n"
            "**Salvedades, por orden de importancia:**\n\n"
            f"- *Málaga no tiene habilidad.* Ningún nivel supera a las referencias en LEMG (LVP, todo el año: L1 "
            f"{_p3_bss(mg_l1)}); con visibilidad por debajo de 800 m L1 es peor que la climatología "
            f"({_p3_bss(mg_v800)}). El producto es para Barajas.\n"
            f"- *Exposición antes del congelado.* El test se abrió {once}, pero se vieron recuentos agregados de las "
            "temporadas de test mientras se escribía el diseño ([`docs/phase3_protocol.md`](docs/phase3_protocol.md) "
            "sección 6b): el diseño se fijó antes de ver ninguna habilidad en el test, no sin conocer sus recuentos "
            "de sucesos.\n"
            f"- *Pocas noches, intervalos anchos.* Con {ev} noches de LVP el intervalo del resultado principal es de "
            f"unos ±0.08 en BSS, y el del modelo entregado es más ancho ({_p3_bss(deliv)}). La climatología y la "
            f"persistencia están empatadas (P frente a C {_p3_bss(pc)}).\n"
            f"- *GEFS solo es flojo:* L1 solo con GEFS da {_p3_bss(gefs)}, frente a {_p3_bss(ifs)} con IFS solo; "
            "la información la aporta sobre todo IFS.\n"
            f"- *La habilidad en el test es menor que en desarrollo.* El modelo entregado puntúa {_p3_bss(tr)} en los "
            f"seis aeropuertos de entrenamiento (visibilidad por debajo de 800 m; sus etiquetas se vieron en "
            f"desarrollo) frente a {_p3_bss(deliv)} en el test cerrado de Barajas, y esos aeropuertos comparten "
            "noches y situaciones sinópticas con Barajas.\n"
            "- *LVP aproximado:* es el METAR, no la decisión de la torre.\n\n"
            "![Resultado principal de la fase 3: probabilidad pronosticada y noches de LVP observadas en el invierno "
            "2023-24 en Madrid](docs/img/phase3_headline.png)\n\n"
            "Detalles, limitaciones y reproducción: [`docs/fog.md`](docs/fog.md); diseño: "
            "[`docs/phase3_protocol.md`](docs/phase3_protocol.md).\n")
    return (
        "Low visibility and low ceiling trigger the Low Visibility Procedures (LVP) at Madrid-Barajas: fewer "
        "movements, CAT II/III approaches, extra fuel and alternates decided the evening before. Phase 3 gives the "
        "probability that the **next night (00-12 UTC)** has approximate LVP (the AIP criterion applied to the "
        "METAR: RVR of 700 m or less, visibility below 800 m without RVR, or ceiling below 300 ft), issued at 07:40 "
        "UTC from the 00 UTC IFS ENS and GEFS runs. None of the archived global ensembles forecasts visibility or "
        "low cloud, so a small statistical layer turns near-surface humidity, wind, stability, cloud and the GEFS "
        "ceiling into a probability; because Barajas has only a few fog nights per winter, it also learns from six "
        "fog-prone Spanish airports and keeps a three-parameter local layer for the Barajas criterion.\n\n"
        "**Verification is Barajas and Málaga, METAR only.** Against walk-forward climatology and persistence on "
        f"identical nights from October to March (test seasons 2022-23 to autumn 2026): {n} nights, {ev} with "
        f"approximate LVP, {blocks_n} weekly blocks for the bootstrap.\n\n"
        "> **Headline (approximate LVP at Madrid-Barajas, next night, test 2022-2026):** Brier skill score of the "
        f"joint logistic L1 against climatology **{_p3_bss(l1)}**; against persistence {_p3_bss(l1, 'P')}"
        + (f"; better than both in each of the {pr['seasons']} seasons" if both else "")
        + f". Verdict by the rule declared in advance: **{verdict_word}**. The delivered model, chosen on validation "
        f"(X-I4-hgb), gives {_p3_bss(deliv)}.\n\n"
        "**Caveats, in the order they matter:**\n\n"
        f"- *Málaga has no skill.* No level beats the references at LEMG (LVP, all year: L1 {_p3_bss(mg_l1)}); for "
        f"visibility below 800 m L1 is worse than climatology ({_p3_bss(mg_v800)}). The product is for Barajas.\n"
        f"- *Exposure before the freeze.* The test was opened {once}, but aggregate counts of the test seasons were "
        "seen while the design was written ([`docs/phase3_protocol.md`](docs/phase3_protocol.md) section 6b): the "
        "design was fixed before any skill on the test seasons was seen, not without knowledge of their event "
        "counts.\n"
        f"- *Few nights, wide intervals.* With {ev} LVP nights the interval of the primary result is about ±0.08 "
        f"in BSS, and that of the delivered model is wider ({_p3_bss(deliv)}). Climatology and persistence are tied "
        f"(P against C {_p3_bss(pc)}).\n"
        f"- *GEFS alone is weak:* L1 on GEFS alone gives {_p3_bss(gefs)}, against {_p3_bss(ifs)} on IFS alone; most "
        "of the information comes from IFS.\n"
        f"- *Test skill is lower than development skill.* The delivered model scores {_p3_bss(tr)} on the six "
        "training airports (visibility below 800 m; their labels were seen in development) against "
        f"{_p3_bss(deliv)} on the closed Barajas test, and those airports share nights and synoptic situations "
        "with Barajas.\n"
        "- *Approximate LVP:* it is the METAR, not the tower's decision.\n\n"
        "![Phase 3 headline: forecast probability and observed LVP nights, winter 2023-24 at Madrid]"
        "(docs/img/phase3_headline.png)\n\n"
        "Details, limitations and reproduction: [`docs/fog.md`](docs/fog.md); design: "
        "[`docs/phase3_protocol.md`](docs/phase3_protocol.md).\n")


STATUS = {
    "en": {"head": "| Phase | Hazard / content | Status | Headline result | Details |\n|---|---|---|---|---|\n",
           "done": "done", "wip": "in progress", "planned": "planned",
           "wip7": "in progress (closed test done; 72-hour panel built; prospective window running)",
           "r0": "Data audit, member collector", "r1": "Crosswind and runway-configuration wind criterion, LEMD/LEMG",
           "r2": "Post-processing (logistic, EMOS, distributional network)", "r3": "Low visibility, fog and approximate LVP, LEMD/LEMG", "done3": "done (success at LEMD; no skill at LEMG)",
           "r4": "In-flight icing by flight level", "r5": "Clear-air turbulence by flight level",
           "r6": "Persistent contrails", "done6": "done (steps 1-3)", "r7": "Integrated 72-hour view per airport and route", "e3": "E3 BSS"},
    "es": {"head": "| Fase | Peligro / contenido | Estado | Resultado principal | Detalles |\n|---|---|---|---|---|\n",
           "done": "hecha", "wip": "en curso", "planned": "prevista",
           "wip7": "en curso (test cerrado hecho; panel de 72 h construido; ventana prospectiva en marcha)",
           "r0": "Auditoría de datos, recolector de miembros",
           "r1": "Viento cruzado y criterio de viento de configuración de pista, LEMD/LEMG",
           "r2": "Post-procesado (logística, EMOS, red distribucional)", "r3": "Baja visibilidad, niebla y LVP aproximado, LEMD/LEMG", "done3": "hecha (éxito en LEMD; sin habilidad en LEMG)",
           "r4": "Engelamiento en vuelo por nivel de vuelo", "r5": "Turbulencia en aire claro por nivel de vuelo",
           "r6": "Estelas de condensación persistentes", "done6": "hecha (pasos 1-3)",
           "r7": "Vista integrada a 72 horas por aeropuerto y ruta", "e3": "BSS de E3"},
}


def _s3(x: float, lo: float, hi: float) -> str:
    return f"{x:+.3f} [{lo:+.3f}, {hi:+.3f}]"


P2_TXT = {
    "en": {"cond": "conditional on IFS gust availability", "vs_c": "vs climatology", "vs_l0": "vs raw ensemble"},
    "es": {"cond": "condicionado a la disponibilidad de ráfaga IFS", "vs_c": "frente a la climatología",
           "vs_l0": "frente al conjunto en bruto"},
}


def p2_headline(d: dict, lang: str = "en") -> str:
    """Status-table cell of phase 2: E3 BSS of the delivered level vs C, per airport (results/phase2/postrun.json)."""
    h = d["p2"]["post"]["headline_E3"]
    t = P2_TXT[lang]
    parts = [f"{s} {h[s]['level']} {_s3(h[s]['all']['bss_clim'], h[s]['all']['bss_clim_lo'], h[s]['all']['bss_clim_hi'])}"
             for s in ("LEMG", "LEMD") if s in h]
    return f"E3 BSS {t['vs_c']}: " + " · ".join(parts) + f" ({t['cond']})"


def phase2_block(d: dict, lang: str = "en") -> str:
    """'What phase 2 adds' (post-processing), every number read from results/phase2."""
    post = d["p2"]["post"]
    h, q3 = post["headline_E3"], post["q3_aifs"]
    gap = post["ifs_gust_gap"][0] if post["ifs_gust_gap"] else None
    years = d["p2"]["summary"]["configs_run"][post["primary_config"]]
    br, ba = q3["B-R"], q3["B-A"]
    f5 = lambda x, lo, hi: f"{x:+.5f} [{lo:+.5f}, {hi:+.5f}]"  # noqa: E731
    f4 = lambda x, lo, hi: f"{x:+.4f} [{lo:+.4f}, {hi:+.4f}]"  # noqa: E731
    es = lang == "es"
    rows = []
    for s in ("LEMG", "LEMD"):
        r, n, q = h[s]["all"], h[s]["no2024"], h[s]["q2"]["2022-2026"]
        rows.append(f"| {SITE_NAME[s]} | {h[s]['level']} | {nf(int(r['n']), lang)} "
                    f"| {_s3(r['bss_clim'], r['bss_clim_lo'], r['bss_clim_hi'])} "
                    f"| {_s3(r['bss_l0'], r['bss_l0_lo'], r['bss_l0_hi'])} "
                    f"| {_s3(n['bss_l0'], n['bss_l0_lo'], n['bss_l0_hi'])} | {f4(q['q2_d'], q['q2_lo'], q['q2_hi'])} |")
    gap_txt = f"{gap['first_run']} - {gap['last_run']}" if gap else "-"
    q2zero = [s for s in ("LEMG", "LEMD") if h[s]["q2"]["2022-2026"]["q2_lo"] <= 0 <= h[s]["q2"]["2022-2026"]["q2_hi"]]
    city = {"LEMG": "Málaga", "LEMD": "Madrid"}
    q2_en = (f", which at {' and '.join(city[s] for s in q2zero)} is not distinguishable from zero" if q2zero
             else ", which favours the network at both airports")
    q2_es = (f", que en {' y '.join(city[s] for s in q2zero)} no se distingue de cero" if q2zero
             else ", que favorece a la red en los dos aeropuertos")
    if es:
        head = ("| Aeropuerto | Nivel entregado (elegido en validación) | Casos | BSS frente a C | BSS frente a L0 "
                "| BSS frente a L0 sin 2024 | Q2: L2 - L1cm (BS) |\n|---|---|---|---|---|---|---|\n")
        return (
            "La fase 2 sustituye la corrección mínima de la fase 1 por un post-procesado que aprende de los errores "
            "pasados: EMOS, regresión logística, una regresión distribucional lineal (L1c) y una red distribucional "
            f"(L2), con IFS ENS + GEFS (`{post['primary_config']}`) y test walk-forward por año "
            f"({years[0]}-{years[-1]}, plazos de 9 a 72 h). El nivel que se entrega por aeropuerto se elige en el año "
            "de validación, nunca en el test. C es la climatología walk-forward y L0 el conjunto combinado en bruto.\n\n"
            f"**E3, {P2_TXT['es']['cond']}** (el archivo IFS ENS no tiene ráfaga en las pasadas {gap_txt}; esos "
            "casos no entran):\n\n" + head + "\n".join(rows) + "\n\n"
            "El BSS frente a L0 mide la ganancia total del post-procesado (estadísticas por modelo, calendario, "
            "calibración y límite de coherencia de ráfaga juntos); la no linealidad de la red solo se atribuye con "
            f"Q2{q2_es}.\n\n"
            f"**AIFS (Q3, E3 de los dos aeropuertos):** B - R {f5(br['d'], br['d_lo'], br['d_hi'])} con placebo "
            f"p = {q3['placebo_p']:.3f} (el mínimo posible, 1/{q3['n_placebo'] + 1}); B - A "
            f"{f5(ba['d'], ba['d_lo'], ba['d_hi'])}. AIFS aportó una mejora marginal "
            f"({100 * q3['rel_B_R']:.1f} %) sobre la recalibración en E3 agrupado; frente al pronóstico original, "
            "inconcluyente. A es L2, fijado por el protocolo; el nivel operativo de E3 en Madrid es L1c.\n\n"
            "**Limitaciones:** resultado condicionado a la ráfaga IFS disponible (2024 con menos casos y un año de "
            "validación más corto para 2025); dos aeropuertos; la referencia L0 pondera igual a todos los miembros. "
            "Detalle, cobertura y procedencia en [`docs/phase2_results.md`](docs/phase2_results.md).\n")
    head = ("| Airport | Delivered level (chosen on validation) | Cases | BSS vs C | BSS vs L0 "
            "| BSS vs L0 without 2024 | Q2: L2 - L1cm (BS) |\n|---|---|---|---|---|---|---|\n")
    return (
        "Phase 2 replaces the minimal correction of phase 1 with post-processing that learns from past errors: EMOS, "
        "logistic regression, a linear distributional regression (L1c) and a distributional network (L2), on IFS ENS + "
        f"GEFS (`{post['primary_config']}`), tested walk-forward by year ({years[0]}-{years[-1]}, leads 9 to 72 h). "
        "The level delivered at each airport is chosen on the validation year, never on the test. C is the "
        "walk-forward climatology and L0 the raw pooled ensemble.\n\n"
        f"**E3, {P2_TXT['en']['cond']}** (the IFS ENS archive has no gust for runs {gap_txt}; those cases are "
        "out):\n\n" + head + "\n".join(rows) + "\n\n"
        "BSS vs L0 is the total gain of post-processing (per-model statistics, calendar, calibration and the gust "
        f"coherence cap together); the network's non-linearity is credited only through Q2{q2_en}.\n\n"
        f"**AIFS (Q3, E3 of both airports):** B - R {f5(br['d'], br['d_lo'], br['d_hi'])} with placebo "
        f"p = {q3['placebo_p']:.3f} (the smallest possible, 1/{q3['n_placebo'] + 1}); B - A "
        f"{f5(ba['d'], ba['d_lo'], ba['d_hi'])}. AIFS gave a marginal improvement ({100 * q3['rel_B_R']:.1f} %) over "
        "the recalibration in pooled E3; against the original forecast, inconclusive. A is L2, fixed by the protocol; "
        "the operational E3 level at Madrid is L1c.\n\n"
        "**Limitations:** the result is conditional on IFS gust availability (2024 has fewer cases and the validation "
        "year for 2025 is shorter); two airports; the L0 reference weighs every member the same. Details, coverage and "
        "provenance in [`docs/phase2_results.md`](docs/phase2_results.md).\n")


def status_table(d: dict, v: dict, lang: str = "en") -> str:
    p = d["summary"]["primary"]
    t = STATUS[lang]
    head = " · ".join(f"{x} {v[f'p.{x}.cor']}" for x in ("LEMG", "LEMD") if x in p)
    return (t["head"]
            + f"| 0 | {t['r0']} | {t['done']} | - | [`docs/data_sources.md`](docs/data_sources.md) |\n"
            f"| 1 | {t['r1']} | {t['done']} | {t['e3']} {head} | [`docs/crosswind.md`](docs/crosswind.md) |\n"
            f"| 2 | {t['r2']} | {t['done']} | {p2_headline(d, lang)} | [`docs/phase2_results.md`](docs/phase2_results.md) |\n"
            f"| 3 | {t['r3']} | {t['done3']} | {p3_headline(d, lang)} | [`docs/fog.md`](docs/fog.md) |\n"
            f"| 4 | {t['r4']} | {t['done']} | {p4_headline(d, lang)} | [`docs/icing.md`](docs/icing.md) |\n"
            f"| 5 | {t['r5']} | {t['done']} | {p5_headline(d, lang)} | [`docs/turbulence.md`](docs/turbulence.md) |\n"
            f"| 6 | {t['r6']} | {t['done6']} | {p6_headline(d, lang)} | [`docs/contrails.md`](docs/contrails.md) |\n"
            f"| 7 | {t['r7']} | {t['wip7']} | {p7_headline(d, lang)} "
            "| [`docs/airports_results.md`](docs/airports_results.md) · [`docs/panel.md`](docs/panel.md) |\n")


def _sign_words(lo: float, hi: float, x: float, what: str) -> str:
    """Direction of a paired difference new - old, as measured: the interval decides, else the point."""
    if lo > 0:
        return f"raises {what}"
    if hi < 0:
        return f"lowers {what}"
    side = "lower" if x < 0 else ("higher" if x > 0 else "the same")
    return f"makes no clear change in {what} (point estimate {side}; the interval includes zero)"


def erratum_block(d: dict) -> str:
    """docs/crosswind.md, Erratum: the phase-1 persistence with complete pairs (results/phase1/erratum_year_crossing.json)."""
    e = d["erratum"]
    f4 = lambda x, lo, hi: f"{x:+.4f} [{lo:+.4f}, {hi:+.4f}]"  # noqa: E731
    f5 = lambda x, lo, hi: f"{x:+.5f} [{lo:+.5f}, {hi:+.5f}]"  # noqa: E731
    f6 = lambda x, lo, hi: f"{x:+.6f} [{lo:+.6f}, {hi:+.6f}]"  # noqa: E731
    rows = ["| Airport | P vs C, published | P vs C, complete pairs | Difference | Primary system vs P, published "
            "| Primary system vs P, complete pairs | Difference |", "|---|---|---|---|---|---|---|"]
    words = []
    for site in ("LEMG", "LEMD"):
        p = e["primary"][site]
        g = lambda k: (p[k], p[k + "_lo"], p[k + "_hi"])  # noqa: E731
        rows.append(f"| {site} | {f4(*g('pers_old'))} | {f4(*g('pers_new'))} | {f5(*g('pers_diff'))} "
                    f"| {f4(*g('sys_old'))} | {f4(*g('sys_new'))} | {f5(*g('sys_diff'))} |")
        words.append(f"- {site}: the fix {_sign_words(p['pers_diff_lo'], p['pers_diff_hi'], p['pers_diff'], 'the skill of P over C')}"
                     f" and {_sign_words(p['sys_diff_lo'], p['sys_diff_hi'], p['sys_diff'], 'the skill of the primary system over P')}."
                     f" Brier score of P {p['pers_bs_old']:.5f} published, {p['pers_bs_new']:.5f} with complete pairs"
                     f" (difference {f6(p['pers_bs_diff'], p['pers_bs_diff_lo'], p['pers_bs_diff_hi'])}).")
    lines = ["E3, all scored leads, primary sample; BSS and paired difference (complete pairs minus published) "
             f"with 95 % block-bootstrap intervals on the published resamples ({e['n_boot']} resamples, "
             "same seeds).", "", *rows, "", *words, ""]
    lines.append("Every reportable figure of the phase that involves P (T2-T8, T14, T15):")
    lines.append("")
    lines.append("| Airport | Cases whose P changes (runs) | Cases whose C changes | Contrast | Figures | Changed "
                 "| Lower / higher | Interval excludes zero | Largest difference | Changed at two decimals |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|")
    label = {"P_vs_C": "P vs C", "system_vs_P": "system vs P"}
    for site in ("LEMG", "LEMD"):
        s = e["sites"][site]
        for kind, a in e["all_reportable"][site].items():
            big = a["max_diff"] if abs(a["max_diff"]) >= abs(a["min_diff"]) else a["min_diff"]
            lines.append(f"| {site} | {nf(s['cases_p_changed'])} of {nf(s['n_cases'])} ({nf(s['runs_p_changed'])}"
                         f"{', all December' if s['only_december_runs'] else ''}) | {nf(s['cases_c_changed'])} "
                         f"| {label[kind]} | {a['n_figures']} | {a['n_changed']} | {a['n_negative']} / {a['n_positive']} "
                         f"| {a['n_interval_excludes_zero']} | {big:+.5f} | {a['n_rounded_2dp_changed']} |")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- phase 7: the Spanish airports, closed 2025+ test
# Every figure comes from results/phase7/test/ (summary.json, contrasts.csv, served.csv, cells.csv,
# e1_quarantine_gefs.csv), results/phase7/test_opened.json, results/phase7/test_reservations_annulled.json and
# results/phase7/g0/event_assignment.csv (effective event). Nothing is recomputed that changes a published number;
# the only arithmetic is a descriptive mean of published per-airport BSS (checked against the headline in the tests).
RES7 = REPO / "results" / "phase7"
P7_WIND_MAIN = '{"event": "main"}'
P7_FOG_MAIN = '{"event": "V800", "night": 1}'
P7_LABEL = {"demostrado": "«demostrado»", "peor": "«peor»", "no demostrado": "«no demostrado»",
            "n/r": "«n/r»", "no aplica": "«no aplica»"}


def load_p7() -> dict:
    t = RES7 / "test"
    return {"summary": json.loads((t / "summary.json").read_text()),
            "contrasts": pd.read_csv(t / "contrasts.csv"),
            "served": pd.read_csv(t / "served.csv"),
            "cells": pd.read_csv(t / "cells.csv"),
            "e1": pd.read_csv(t / "e1_quarantine_gefs.csv"),
            "opened": json.loads((RES7 / "test_opened.json").read_text()),
            "annulled": json.loads((RES7 / "test_reservations_annulled.json").read_text()),
            "events": pd.read_csv(RES7 / "g0" / "event_assignment.csv").set_index("icao"),
            "e6": pd.read_csv(RES7 / "descriptive_lemd_lemg" / "resultados.csv"),  # scripts/phase7_descriptive_lemd_lemg.py
            "panel": {"cells": json.loads((RES7 / "panel" / "cells.json").read_text()),  # awr.panel_cells
                      "switch": json.loads((RES7 / "panel" / "switch.json").read_text()),  # awr.panel.seals.model_switch_table
                      "perf": json.loads((RES7 / "panel" / "perf_final.json").read_text()),  # scripts/phase7_panel_perf_final.py
                      "vs_raw": _final_model_vs_raw(json.loads((RES7 / "panel" / "vs_raw.json").read_text()))}}  # scripts/phase7_panel_vs_raw.py


def _final_model_vs_raw(obj: dict) -> dict:
    """The README speaks of the FINAL model (B) against the raw ensemble, whatever the panel opens on: where a cell carries
    ``by_arm`` (the ten airports of phase 7), read the arm B; LEMD and LEMG keep their phase-2 figure."""
    for c in obj["cells"].values():
        if c.get("by_arm", {}).get("B"):
            c["vs_raw"], c["shown_arm"] = c["by_arm"]["B"], "B"
    return obj


def _p7_of(s: str, lang: str) -> str:
    """'8 de 10' (summary.json) -> '8 of 10' / '8 de 10'."""
    k, n = re.fullmatch(r"(\d+) de (\d+)", s).groups()
    return f"{k} {'de' if lang == 'es' else 'of'} {n}"


def _p7_row(d: dict, cid: str) -> pd.Series:
    c = d["p7"]["contrasts"]
    r = c[c["contrast_id"] == cid]
    if len(r) != 1:
        raise KeyError(f"phase 7 contrast {cid}: {len(r)} rows")
    return r.iloc[0]


def _p7_est(r: pd.Series, prec: int) -> str:
    return f"{r['estimate']:+.{prec}f} [{r['ci_lo']:+.{prec}f}, {r['ci_hi']:+.{prec}f}]"


def _p7_cell(d: dict, hazard: str, icao: str) -> pd.Series:
    c = d["p7"]["cells"]
    sub = P7_WIND_MAIN if hazard == "wind" else P7_FOG_MAIN
    r = c[(c["hazard"] == hazard) & (c["icao"] == icao) & (c["subset"] == sub)]
    if len(r) != 1:
        raise KeyError(f"phase 7 cell {hazard}/{icao}: {len(r)} rows")
    return r.iloc[0]


def _p7_served(d: dict, hazard: str) -> pd.DataFrame:
    s = d["p7"]["served"]
    return s[s["hazard"] == hazard].reset_index(drop=True)


def _p7_reportable(d: dict, hazard: str) -> list[str]:
    s = _p7_served(d, hazard)
    return [i for i in s["icao"] if bool(_p7_cell(d, hazard, i)["reportable"])]


def _p7_principal(d: dict) -> list[dict]:
    """The four declared headlines, in the declared order."""
    rep = d["p7"]["summary"]["reportable"]
    out = []
    for hz, prec in (("wind", 2), ("fog", 3)):
        for kind in ("transfer", "improvement"):
            r = _p7_row(d, f"principal.{hz}.{kind}")
            out.append({"hazard": hz, "kind": kind, "r": r, "est": _p7_est(r, prec), "p": f"{r['p_adj']:.4f}",
                        "reading": str(r["verdict"]), "k_of_n": rep[hz], "prec": prec,
                        "same14": str(r["verdict"]) == str(r["verdict_14d"])})
    return out


P7_TXT = {
    "en": {"hz": {"wind": "Wind", "fog": "Fog"},
           "kind": {"transfer": "Transfer: mean BSS of A0 against climatology C",
                    "improvement": "Improvement: mean BSS(B) - BSS(A0)"},
           "head": "| Hazard | Headline | Estimate | 95 % interval (nominal, uncorrected) | Holm p | Reading | Reportable airports |\n"
                   "|---|---|---|---|---|---|---|\n",
           "legend": ("Readings are the labels declared in advance: «demostrado» (Holm-corrected p of 0.05 or less, estimate on the "
                      "good side), «peor» (the same, on the bad side), «no demostrado» (anything else) and «n/r» (cell below the "
                      "minimum sample, p = 1). BSS is the Brier skill score against climatology; A0 is the phase-1 procedure and "
                      "B the new global model. The interval is a 7-day block bootstrap and does not decide the reading."),
           "reportable": "reportable"},
    "es": {"hz": {"wind": "Viento", "fog": "Niebla"},
           "kind": {"transfer": "Transferencia: BSS medio de A0 frente a la climatología C",
                    "improvement": "Mejora: BSS(B) - BSS(A0) medio"},
           "head": "| Peligro | Titular | Estimación | Intervalo al 95 % (nominal, sin corregir) | p de Holm | Lectura | Aeropuertos reportables |\n"
                   "|---|---|---|---|---|---|---|\n",
           "legend": ("Las lecturas son las etiquetas declaradas de antemano: «demostrado» (p corregido por Holm de 0.05 o menos, "
                      "estimación del lado bueno), «peor» (lo mismo, del lado malo), «no demostrado» (lo demás) y «n/r» (celda por "
                      "debajo de la muestra mínima, p = 1). BSS es el Brier skill score frente a la climatología; A0 es el "
                      "procedimiento de la fase 1 y B el nuevo modelo global. El intervalo es un bootstrap por bloques de 7 días y "
                      "no decide la lectura."),
           "reportable": "reportables"},
}


def p7_headline_table(d: dict, lang: str = "en") -> str:
    t = P7_TXT[lang]
    rows = []
    for h in _p7_principal(d):
        r = h["r"]
        lo, hi = (f"{r['ci_lo']:+.{h['prec']}f}", f"{r['ci_hi']:+.{h['prec']}f}")
        rows.append(f"| {t['hz'][h['hazard']]} | {t['kind'][h['kind']]} | {r['estimate']:+.{h['prec']}f} "
                    f"| [{lo}, {hi}] | {h['p']} | {P7_LABEL[h['reading']]} | {_p7_of(h['k_of_n'], lang)} |")
    return t["head"] + "\n".join(rows) + "\n"


def _p7_drag(d: dict) -> dict:
    """Wind: the reportable airports where A0 is 'peor' than climatology, and the descriptive mean of the rest."""
    s = _p7_served(d, "wind")
    rep = _p7_reportable(d, "wind")
    s = s[s["icao"].isin(rep)]
    worse = s[s["verdict_A0_C"] == "peor"]
    rest = s[s["verdict_A0_C"] != "peor"]
    return {"icaos": list(worse["icao"]), "bss": dict(zip(worse["icao"], worse["bss_A0"])),
            "rest_mean": float(rest["bss_A0"].mean()), "n_rest": len(rest)}


def _p7_pair(d: dict, hazard: str, icao: str, pair: str) -> pd.Series:
    return _p7_row(d, f"seal.{hazard}.{icao}.{pair}")


def p7_readme_block(d: dict, lang: str = "en") -> str:
    """README section: the four declared headlines, the labels and the three limits that matter most."""
    p7 = d["p7"]
    fog_rep = _p7_reportable(d, "fog")
    drag = _p7_drag(d)
    sv_wind = _p7_served(d, "wind")
    sv_fog = _p7_served(d, "fog")
    b_wind = ", ".join(sv_wind[sv_wind["served"] == "B"]["icao"])
    b_fog = ", ".join(sv_fog[sv_fog["served"] == "B"]["icao"])
    a0_bad = [i for i in sv_wind[(sv_wind["served"] == "A0") & (sv_wind["verdict_A0_C"] == "peor")]["icao"]]
    a0w, bw = p7_wind_defaults(d)
    a0f, bf, _ = p7_fog_defaults(d)
    n_wind, n_fog = p7["summary"]["n_cases"]["wind"], p7["summary"]["n_cases"]["fog"]
    fog_k = _p7_of(p7["summary"]["reportable"]["fog"], lang)
    bss = ", ".join(f"{i} {drag['bss'][i]:+.2f}" for i in drag["icaos"])
    head = p7_headline_table(d, lang) + "\n" + P7_TXT[lang]["legend"] + "\n\n"
    if lang == "es":
        return (
            "Los aeropuertos españoles añadidos después de la fase 1 (diez en viento, nueve en niebla) se puntuaron en un test "
            "cerrado de 2025 a 2026, abierto una sola vez. Cuatro titulares declarados de antemano, con corrección de Holm. "
            f"Casos del test sellado: viento {nf(n_wind, lang)}, niebla {nf(n_fog, lang)}.\n\n" + head
            + "**Limitaciones, primero:**\n\n"
            f"- *En niebla solo hay {fog_k} aeropuertos reportables* ({', '.join(fog_rep)}): el resto no llega a la muestra "
            "mínima de noches con y sin niebla.\n"
            f"- *En viento A0 no transfiere a las Canarias con alisio.* La media de BSS de A0 frente a C la arrastran {bss}; "
            f"sin ellos, la media descriptiva de los otros {drag['n_rest']} es {drag['rest_mean']:+.2f}.\n"
            f"- *La regla congelada sirve A0 en {' y '.join(a0_bad)} (viento), donde A0 es demostrablemente peor que la "
            "climatología.* Es una consecuencia de la regla, que no se cambia tras abrir el test. Lo que enseña el panel es una "
            "decisión aparte (2-12-2026, ya conocido el test; sustituida el 10-12-2026): el panel abre en el modelo que "
            f"sirve la regla sellada (viento: {a0w}: A0, {bw}: B; niebla: {a0f}: A0, {bf}: B, salvo LEMG y LEMD, que siguen en B), con el otro modelo (V5 en viento, N7 en niebla) a un clic y rotulado como alternativa post hoc "
            "que la regla no sirve. B conserva el sello que ganó en su propio "
            "test («mejora no demostrada en este aeropuerto» donde B - C no está demostrado); la comparación con el modelo "
            "anterior A0 y con la climatología C está también en la pantalla «¿Acierta?». Su primera versión (E-3, "
            "post-hoc: climatología por defecto en esos dos aeropuertos, rotulada «el modelo anterior no tiene habilidad aquí», "
            "con un interruptor al modelo nuevo, rotulado «mejora no demostrada en este aeropuerto») quedó superada el mismo "
"día. La ventana prospectiva de 2027 decide si B pasa a ser el modelo servido.\n"
            f"- Se sirve B en {b_wind} (viento) y en {b_fog} (niebla); A0 en el resto.\n\n"
            "Tabla completa por aeropuerto, resto de limitaciones (lista que no es el top 12, AIP de 2026 aplicado hacia atrás, "
            "latencia de METAR asumida, dependencia de la ráfaga IFS, intento de apertura anulado antes del sellado) y "
            "desviaciones: [`docs/airports_results.md`](docs/airports_results.md); diseño: "
            "[`docs/airports_protocol.md`](docs/airports_protocol.md).\n")
    return (
        "The Spanish airports added after phase 1 (ten for wind, nine for fog) were scored on a closed 2025-2026 test, "
        "opened once. Four headlines declared in advance, Holm-corrected. "
        f"Cases of the sealed test: wind {nf(n_wind, lang)}, fog {nf(n_fog, lang)}.\n\n" + head
        + "**Limitations, first:**\n\n"
        f"- *In fog only {fog_k} airports are reportable* ({', '.join(fog_rep)}): the rest do not reach the minimum sample of "
        "nights with and without fog.\n"
        f"- *In wind, A0 does not transfer to the trade-wind Canary Islands.* The mean BSS of A0 against C is dragged down by "
        f"{bss}; without them, the descriptive mean of the other {drag['n_rest']} is {drag['rest_mean']:+.2f}.\n"
        f"- *The frozen rule serves A0 at {' and '.join(a0_bad)} (wind), where A0 is demonstrably worse than climatology.* It is a "
        "consequence of the rule, which is not changed after the opening. What the panel shows is a separate decision (2 Dec "
        "2026, with the test results known; replaced on 10 Dec 2026): the panel opens on the model the sealed rule "
        f"serves (wind: {a0w}: A0, {bw}: B; fog: {a0f}: A0, {bf}: B, except LEMG and LEMD, which stay on B), with the other model (V5 in wind, N7 in fog) one click away and labelled as a post hoc alternative that the rule "
        "does not serve. B keeps the seal its own test earned (\"improvement not demonstrated "
        "at this airport\" where B - C is not demonstrated); the comparison with the previous model A0 and with climatology "
        "C is also in the «Does it work?» screen. Its first version (E-3, post-hoc: climatology by default at these "
        "two airports, labelled \"the previous model has no skill here\", with a switch to the new model, labelled "
"\"improvement not demonstrated at this airport\") was superseded the same day. The 2027 prospective window decides "
        "whether B becomes the served model.\n"
        f"- B is served at {b_wind} (wind) and {b_fog} (fog); A0 everywhere else.\n\n"
        "Full per-airport table, the other limitations (list that is not the top 12, 2026 AIP applied backwards, assumed METAR "
        "latency, dependence on the IFS gust, opening attempt annulled before the seal) and deviations: "
        "[`docs/airports_results.md`](docs/airports_results.md); design: "
        "[`docs/airports_protocol.md`](docs/airports_protocol.md).\n")


def p7_headline(d: dict, lang: str = "en") -> str:
    """Status-table cell of phase 7: the two declared improvement headlines of the closed test (B - A0), as published."""
    pr = {(h["hazard"], h["kind"]): h for h in _p7_principal(d)}
    t = P7_TXT[lang]
    parts = [f"{t['hz'][hz].lower()} {pr[(hz, 'improvement')]['est']} ({_p7_of(pr[(hz, 'improvement')]['k_of_n'], lang)})"
             for hz in ("wind", "fog")]
    head = "Closed 2025+ test, mean BSS(B) - BSS(A0): " if lang == "en" else "Test cerrado 2025+, BSS(B) - BSS(A0) medio: "
    return head + " · ".join(parts)


PANEL_TXT = {
    "en": {
        "intro": ("A static, interactive page regenerated every day after the prospective capture and opened from disk, with no "
                  "server: the forecasts of {n_airports} Spanish airports and the hazards aloft over Spain for the next 72 hours. "
                  "Four main screens: **Summary** (a map with the cruise layers and the 72-hour curve of every airport with a warning), **Airport** "
                  "(the answer in one sentence, AIP runways over the PNOA orthophoto with live wind, hour by hour), **Flight** (icing, turbulence "
                  "and contrails along a flight seen from the side, or on a map by flight level) and **Does it work?** (reliability, two real "
                  "days, skill, calibration and the whole protocol). The local panel adds the 0-6 h nowcast, **History** (forecast against METAR) and "
                  "**Scoreboard** (provisional). English by default, Spanish with a switch."),
        "alts": ("Summary screen of the panel (Spanish interface)", "Airport screen, wind at Madrid, on the PNOA orthophoto (Spanish interface)",
                 "Flight screen, Madrid to Gran Canaria seen from the side, with its terrain, and compared at five heights (Spanish interface)", "Does it work? screen: reliability and two real days (Spanish interface)"),
        "default": ("**What it shows.** Wind, at the ten airports added after phase 1: the page opens on the model the sealed rule serves "
                    "(decision of 10 Dec 2026, `frozen_rule_default` of `awr/panel/data/posthoc.json`): A0 at {a0w}; B (V5, the new global wind model) at {bw}. "
                    "The other model is one click away on the airport screen (`m=alt` in the page address), labelled: V5 is a post hoc "
                    "alternative, not the model the rule serves, and it reads «post hoc: better in the closed test, not verified "
                    "blind» only where the closed test shows B better than A0, derived from the test results; where the rule "
                    "serves B the alternative is the previous model A0. The wind of LEMD and LEMG is the phase-2 model already "
                    "served, with no selector. Fog (decision of 10 Dec 2026, same criterion as wind): the page also opens on the model the sealed rule serves: A0 at {a0f}; B "
                    "(N7, the new fog model) at {bf}; the other model is one click away, labelled as a post hoc alternative, not verified blind (the stronger "
                    "label «better in the closed test» only where the contrast B minus A0 is demonstrated, as in wind). Two cells do not follow the rule and are left "
                    "as they were: LEMG opens on B under E-6 (a rule fixed before it was computed, met only there) and LEMD on B (its A0 evidence is the "
                    "phase-3 LVP event, while the panel shows V800 on night N1, so the served model and the event shown do not match); they have no closed test "
                    "of the frozen B. {exceptions} Every cell keeps its own seal, and "
                    "the seal of the model shown, e.g. «worse than climatology in the test», is printed next to the value; seals of the final model "
                    "of each cell (B in wind), from `results/phase7/panel/switch.json`:"),
        "exception": ("GCLP (fog) shows the served A0 with its seal «n/r», printed next to the value: the 2025-26 test had {ev} fog events there in "
                      "{n} nights, so no skill can be judged («not evaluable», not skill); until 10 Dec 2026 the panel showed climatology there, a "
                      "choice made after seeing the test, and the table below still counts that cell as climatology so that no count moves."),
        "all": "all", "of": "of the",
        "head": "| Seal | Cells |\n|---|---|\n",
        "colors": ("Traffic-light colours are presentation thresholds with no operational authority: green below {g} %, amber "
                   "{g} to {r} %, red from {r} %."),
        "perf": ("**Model performance.** Descriptive and retrospective, computed after the 2025+ test was opened (not a contrast of the plan; the "
                 "confirmatory verification is the 2027 window): skill against climatology, by lead window (9-24, 27-48 and "
                 "51-72 h), calibration curves, and, in wind, the comparison with the raw IFS ENS + GEFS ensemble as «X % less "
                 "error». Comparisons are reference only and never change the probability shown. In wind the final model has "
                 "less error than the raw ensemble at {n_pos} of {n_raw} airports (95 % interval above zero at {n_ci}), from "
                 "{lo} % to {hi} %; these are descriptive retrospective figures, not a confirmatory result, and the highest belongs "
                 "to a single airport ({top}), where it {out_note}. A cell with fewer than {min_ev} events in the test reads «not evaluable»: {n_ne} of the "
                 "{n_cells} wind and fog cells. Fog is not compared with the raw ensemble, which gives no probability of "
                 "visibility. Sources: `results/phase7/panel/perf_final.json`, `vs_raw.json`, "
                 "`results/phase7/descriptive_final/` and `results/phase7/descriptive_raw_ens/`."),
        "limits": ("**Limits.** Altitude covers 24 to 48 h only (L48) because of the download time; wind aloft exists only from "
                   "FL240; the vertical section is a typical profile along a great circle, not a flight plan (its terrain is the "
                   "highest ETOPO 2022 cell of each 0.05 degree box); icing and turbulence "
                   "are verified only in the US and contrails are a modelled exposure; wind in knots is uncorrected members; the "
                   "scoreboard is provisional, not confirmatory. Not an aeronautical meteorological service."),
        "more": ("Where each number comes from, how to run it (`scripts/phase7_panel.py daily/build/check/zip`; `report` writes "
                 "`<root>/build_report.json`; `scripts/phase7_panel_terrain.py` downloads the terrain) and the licences "
                 "(PNOA of the IGN, CC BY 4.0; ETOPO 2022 of NOAA NCEI, public domain; OpenFreeMap, OpenMapTiles and "
                 "OpenStreetMap; Natural Earth; MapLibre; GSAP; Geist): [`docs/panel.md`](docs/panel.md)."),
    },
    "es": {
        "intro": ("Una página estática e interactiva que se regenera cada día tras la captura prospectiva y se abre desde disco, sin "
                  "servidor: los pronósticos de {n_airports} aeropuertos españoles y los peligros en altura sobre España para las "
                  "próximas 72 horas. Cuatro pantallas principales: **Resumen** (mapa con las capas en crucero y la curva de 72 horas de cada aeropuerto con aviso), "
                  "**Aeropuerto** (la respuesta en una frase, las pistas del AIP sobre la ortofoto PNOA con el viento, hora a hora), **Vuelo** "
                  "(engelamiento, turbulencia y estelas a lo largo de un vuelo visto de lado, o en un mapa por nivel de vuelo) y **¿Acierta?** "
                  "(fiabilidad, dos días reales, habilidad, calibración y todo el protocolo). El panel local añade el pronóstico de 0 a 6 h, **Histórico** "
                  "(pronóstico frente al METAR) y **Marcador** (provisional). Inglés por defecto, español con un interruptor."),
        "alts": ("Pantalla Resumen del panel", "Pantalla Aeropuerto, viento en Madrid, sobre la ortofoto PNOA",
                 "Pantalla Vuelo, de Madrid a Gran Canaria visto de lado, con su terreno, y comparado a cinco alturas", "Pantalla ¿Acierta?: fiabilidad y dos días reales"),
        "default": ("**Qué muestra.** Viento, en los diez aeropuertos añadidos tras la fase 1: la página abre en el modelo que sirve la regla "
                    "sellada (decisión del 10-12-2026, `frozen_rule_default` de `awr/panel/data/posthoc.json`): A0 en {a0w}; B (V5, el nuevo "
                    "modelo global de viento) en {bw}. El otro modelo está a un clic en la pantalla de aeropuerto (`m=alt` en la dirección "
                    "de la página), rotulado: V5 es una alternativa post hoc, no el modelo que sirve la regla, y dice «post hoc: mejor en el "
                    "test cerrado, no verificado a ciegas» solo donde el test cerrado muestra B mejor que A0, derivado de los resultados del "
                    "test; donde la regla sirve B la alternativa es el modelo anterior A0. El viento de LEMD y LEMG es el modelo de la "
                    "fase 2 ya servido, sin selector. Niebla (decisión del 10-12-2026, mismo criterio que en viento): la página también abre en el modelo que sirve la regla sellada: A0 en {a0f}; B "
                    "(N7, el nuevo modelo de niebla) en {bf}; el otro modelo está a un clic, rotulado como alternativa post hoc, no verificada a ciegas (el rótulo más "
                    "fuerte «mejor en el test cerrado» solo donde el contraste B menos A0 está demostrado, como en viento). Dos celdas no siguen la regla y se dejan "
                    "como estaban: LEMG abre en B por E-6 (regla fijada antes de calcularse, cumplida solo allí) y LEMD en B (su evidencia de A0 es el evento LVP de "
                    "la fase 3, mientras que el panel muestra V800 en la noche N1, así que el modelo servido y el evento mostrado no coinciden); no tienen test "
                    "cerrado del B congelado. {exceptions} Cada celda conserva su propio sello, y el "
                    "sello del modelo mostrado, p. ej. «peor que la climatología en el test», se imprime junto al valor; sellos del modelo "
                    "final de cada celda (B en viento), de `results/phase7/panel/switch.json`:"),
        "exception": ("GCLP (niebla) muestra el A0 servido con su sello «n/r», impreso junto al valor: el test 2025-26 tuvo {ev} eventos de niebla "
                      "allí en {n} noches, así que no se puede juzgar la habilidad («no evaluable», no habilidad); hasta el 10-12-2026 el panel mostraba "
                      "allí la climatología, elección hecha tras ver el test, y la tabla siguiente sigue contando esa celda como climatología para que no se mueva ninguna cifra."),
        "all": "las", "of": "de las",
        "head": "| Sello | Celdas |\n|---|---|\n",
        "colors": ("Los colores del semáforo son umbrales de presentación sin autoridad operativa: verde por debajo del {g} %, "
                   "ámbar del {g} al {r} %, rojo desde el {r} %."),
        "perf": ("**Rendimiento del modelo.** Descriptivo y retrospectivo, calculado después de abrir el test 2025+ (no es un contraste del plan; "
                 "la verificación confirmatoria es la ventana de 2027): habilidad frente a la climatología, por ventana de plazo "
                 "(9-24, 27-48 y 51-72 h), curvas de calibración y, en viento, la comparación con el conjunto IFS ENS + GEFS en "
                 "bruto como «X % menos error». Las comparaciones son solo de referencia y nunca cambian la probabilidad "
                 "mostrada. En viento el modelo final tiene menos error que el conjunto en bruto en {n_pos} de {n_raw} "
                 "aeropuertos (intervalo del 95 % por encima de cero en {n_ci}), del {lo} % al {hi} %; son cifras descriptivas "
                 "retrospectivas, no un resultado confirmatorio, y la más alta es de un solo aeropuerto ({top}), donde {out_note}. Una celda con menos de "
                 "{min_ev} eventos en el test dice «no evaluable»: {n_ne} de las {n_cells} celdas de viento y niebla. La niebla "
                 "no se compara con el conjunto en bruto, que no da probabilidad de visibilidad. Fuentes: "
                 "`results/phase7/panel/perf_final.json`, `vs_raw.json`, `results/phase7/descriptive_final/` y "
                 "`results/phase7/descriptive_raw_ens/`."),
        "limits": ("**Límites.** La altura solo cubre de 24 a 48 h (L48) por el tiempo de descarga; el viento en altura solo existe "
                   "desde FL240; el corte vertical es un perfil típico sobre un círculo máximo, no un plan de vuelo (su terreno es "
                   "la celda más alta de ETOPO 2022 de cada recuadro de 0.05 grados); el engelamiento "
                   "y la turbulencia están verificados solo en EE. UU. y las estelas son una exposición modelada; el viento en "
                   "nudos es de miembros sin corregir; el marcador es provisional, no confirmatorio. No es un servicio de "
                   "meteorología aeronáutica."),
        "more": ("De dónde sale cada número, cómo se ejecuta (`scripts/phase7_panel.py daily/build/check/zip`; `report` escribe "
                 "`<root>/build_report.json`; `scripts/phase7_panel_terrain.py` descarga el terreno) y las licencias "
                 "(PNOA del IGN, CC BY 4.0; ETOPO 2022 de NOAA NCEI, dominio público; OpenFreeMap, OpenMapTiles y "
                 "OpenStreetMap; Natural Earth; MapLibre; GSAP; Geist): [`docs/panel.md`](docs/panel.md) (en inglés)."),
    },
}
PANEL_IMAGES = ("phase7_panel_summary", "phase7_panel_airport", "phase7_panel_flight", "phase7_panel_works")
PANEL_MIN_EVENTS = 5  # fewer events in the test: «not evaluable» (awr/panel/web/js/perf.js, MIN_EVENTS)
PANEL_SEAL_ORDER = ("demonstrated", "procedure_verified", "not_demonstrated", "no_evidence", "worse", "nr", "sensitivity")


def p7_wind_defaults(d: dict) -> tuple[str, str]:
    """``(A0 airports, B airports)`` the wind of the ten airports of phase 7 opens on, read from ``switch.json`` (the arm the sealed rule serves)."""
    sw = [c for c in d["p7"]["panel"]["switch"]["cells"] if c["risk"] == "wind" and c["zone"] not in ("LEMD", "LEMG")]
    assert all(c["default_arm"] == c["served_by_rule"] for c in sw), "the wind default is no longer the arm of the sealed rule"
    by = lambda arm: ", ".join(c["zone"] for c in sw if c["default_arm"] == arm)  # noqa: E731
    return by("A0"), by("B")


def p7_fog_defaults(d: dict) -> tuple[str, str, list[dict]]:
    """``(A0 airports, B airports, exceptions)`` the fog of the airports of phase 7 opens on, read from ``switch.json``.  The cells that follow the
    sealed rule open on the arm it serves; the exceptions are the cells whose default is not that arm (E-6 at LEMG, LEMD left as it was)."""
    sw = [c for c in d["p7"]["panel"]["switch"]["cells"] if c["risk"] == "fog"]
    exc = [c for c in sw if c["default_arm"] != c["served_by_rule"]]
    assert sorted(c["zone"] for c in exc) == ["LEMD", "LEMG"], "the text of the fog exceptions is written for LEMD and LEMG only"
    rule = [c for c in sw if c not in exc]
    assert all(c["default_arm"] == c["served_by_rule"] for c in rule)
    by = lambda arm: ", ".join(sorted(c["zone"] for c in rule if c["default_arm"] == arm))  # noqa: E731
    return by("A0"), by("B"), exc


def p7_panel_block(d: dict, lang: str = "en") -> str:
    """README section: the 72-hour panel. Counts come from results/phase7/panel (cells, model switch), thresholds from awr.panel.palette."""
    from awr.panel import palette  # pure module: the thresholds are read from the code that paints them

    t = PANEL_TXT[lang]
    pn = d["p7"]["panel"]
    sw = pn["switch"]["cells"]
    cells = pn["cells"]["cells"]
    # the table counts the seals of the FINAL model of each cell (B in wind, whatever the page opens on; the default arm in fog)
    # (fog: B too, except where the panel showed climatology until 10 Dec 2026 because the test had no event: the superseded history says so, so the counts do not move)
    final = lambda c: "C" if c["risk"] == "fog" and any(o["default_arm"] == "C" for o in c.get("superseded", [])) else "B"  # noqa: E731
    shown = {c["cell"]: next(o for o in c["options"] if o["arm"] == final(c)) for c in sw}
    airports = {c["scope"] for c in cells}
    assert {c["cell"] for c in cells} == set(shown), "cells.json and switch.json do not hold the same cells"
    counts: dict[str, int] = {}
    names: dict[str, str] = {}
    for o in shown.values():
        key = o.get("label_key") or "reference"
        counts[key] = counts.get(key, 0) + 1
        names[key] = (o.get("short") or {"en": "climatology", "es": "climatología"})[lang]
    order = [k for k in PANEL_SEAL_ORDER if k in counts] + sorted(k for k in counts if k not in PANEL_SEAL_ORDER)
    rows = "".join(f"| {names[k]} | {counts[k]} |\n" for k in order)
    green, red = round(palette.GREEN_BELOW * 100), round(palette.RED_FROM * 100)
    imgs = "\n\n".join(f"![{alt}](docs/img/{name}.png)" for alt, name in zip(t["alts"], PANEL_IMAGES))
    # the cells that do not show the final model (climatology): written from the performance file, never typed
    perf_cells = pn["perf"]["cells"]
    a0w, bw = p7_wind_defaults(d)
    a0f, bf, fexc = p7_fog_defaults(d)
    gl = next(c for c in sw if c["cell"] == "GCLP|fog")  # the cell that showed climatology until 10 Dec 2026 (superseded history) now shows the served A0
    assert gl["default_arm"] == gl["served_by_rule"] == "A0" and any(o["default_arm"] == "C" for o in gl["superseded"]), "GCLP fog: the exception no longer holds"
    gc = perf_cells["GCLP|fog"]
    ev_all = next(w for w in gc["skill_by_window"] if w["window"] == "all")
    assert ev_all["n_events"] < PANEL_MIN_EVENTS, "GCLP fog: the exception no longer holds"
    exceptions = t["exception"].format(ev=ev_all["n_events"], n=nf(ev_all["n_cases"], lang))
    # model performance: figures read from perf_final.json and vs_raw.json
    raw = [c["vs_raw"] for c in pn["vs_raw"]["cells"].values() if c["risk"] == "wind" and c["status"] == "ok"]
    pct = [r["pct_less_error"] for r in raw]
    wc = [c for c in perf_cells.values() if c["risk"] in ("wind", "fog")]
    n_ne = sum(1 for c in wc if next(w for w in c["skill_by_window"] if w["window"] == "all")["n_events"] < PANEL_MIN_EVENTS)
    perf = t["perf"].format(n_pos=sum(1 for x in pct if x > 0), n_raw=len(raw), n_ci=sum(1 for r in raw if r["ci"][0] > 0),
                            lo=f"{min(pct):.1f}", hi=f"{max(pct):.1f}", out_note=RAW_OUTLIER_NOTE[lang],
                            top=max((c for c in pn["vs_raw"]["cells"].values() if c["risk"] == "wind" and c["status"] == "ok"),
                                    key=lambda c: c["vs_raw"]["pct_less_error"])["zone"], min_ev=PANEL_MIN_EVENTS, n_ne=n_ne, n_cells=len(wc))
    assert f"({RAW_OUTLIER})" in perf, f"the note on {RAW_OUTLIER} is written for the highest figure, which is another airport now"
    return (t["intro"].format(n_airports=len(airports)) + "\n\n" + imgs + "\n\n"
            + t["default"].format(a0w=a0w, bw=bw, a0f=a0f, bf=bf, exceptions=exceptions) + "\n\n" + t["head"] + rows + "\n"
            + t["colors"].format(g=green, r=red) + "\n\n" + perf + "\n\n" + t["limits"] + "\n\n" + t["more"] + "\n")


def _join_and(xs: list[str]) -> str:
    return ", ".join(xs[:-1]) + " and " + xs[-1] if len(xs) > 1 else xs[0]


def p7_limits_block(d: dict) -> str:
    p7 = d["p7"]
    s = p7["summary"]
    drag = _p7_drag(d)
    fog_rep = _p7_reportable(d, "fog")
    fog_cell = _p7_cell(d, "fog", "GCLP")
    sv_fog = _p7_served(d, "fog").set_index("icao")
    gclp = sv_fog.loc["GCLP"]
    ev = p7["events"]
    aip_icaos = [i for i in ev.index if str(ev.loc[i, "evento_efectivo"]).startswith("aip_")]
    ann = p7["annulled"][0]
    k_fog = _p7_of(s["reportable"]["fog"], "en")
    bss = " and ".join(f"{i} ({drag['bss'][i]:+.2f})" for i in drag["icaos"])
    e1 = p7["e1"]
    return (
        f"1. **Fog: only {k_fog} airports are reportable** ({' and '.join(fog_rep)}). Every other fog cell is below the minimum "
        "sample (20 nights with and 20 without the event, 30 blocks, 10 weeks with and 10 without) and is shown as «n/r», "
        "without a p-value. The fog headlines are therefore means over two airports, and the fog verdicts say little about the "
        f"other {int(s['reportable']['fog'].split(' de ')[1]) - len(fog_rep)}.\n"
        f"2. **In wind, the mean BSS of A0 against C is dragged down by {bss}.** The phase-1 procedure does not transfer to the "
        "Canary Islands with the trade wind. Without them the descriptive arithmetic mean of the other "
        f"{drag['n_rest']} reportable airports is {drag['rest_mean']:+.2f} (published per-airport BSS, no interval, not a "
        "test). The frozen rule therefore serves A0 at these two airports (see «What is served»).\n"
        f"3. **GCLP, fog: the extreme BSS values (A0 {gclp['bss_A0']:+.2f}, B {gclp['bss_B']:+.2f}) come from an almost "
        f"empty event class** ({int(fog_cell['units_with'])} nights with the event of {int(fog_cell['n_cases'])} cases), and the cell is "
        "«n/r». They are shown in the table with an asterisk and are not to be read; the same holds for every starred value.\n"
        "4. **The airport list is not the 2025 top 12 of Aena.** Lanzarote (GCRR, 11th) is not in it and Bilbao (LEBB, 13th) "
        "is; the frozen list is kept and published as «12 of the first 14» (amendment E-2, "
        "[`sources_phase7_airports.md`](sources_phase7_airports.md)). LEMD and LEMG are prospective only and are not part "
        "of this test.\n"
        f"5. **The 2026 AIP is applied backwards.** The effective event of {_join_and(aip_icaos)} comes from the AIP rules "
        "in force in November 2026, applied to the whole period including the cases before they were published; "
        "editions are not reconstructed.\n"
        "6. **METAR latency is assumed, not measured.** The METAR used as input of the arms are read with an assumed 10-minute "
        "latency after the observation time (plan section 2.3); the archive gives observation times, not arrival times. The "
        "assumed availability is stored per case and checked against the case availability.\n"
        "7. **Dependence on the IFS gust.** As in phases 1 and 2, the wind results inherit the dependence on the IFS ensemble "
        "gust being available ([`phase2_results.md`](phase2_results.md)).\n"
        f"8. **An opening attempt was annulled before the seal, with no label read.** Reserved {ann['opened_utc']}, annulled "
        f"{ann['annulled_utc']} (`{ann['annul_reason']}`: the reader did not look for the months of the LEZL fog ensemble that "
        "phase 3 had left in place). No prediction was sealed. The freeze was renewed with this reason and the test was "
        f"then opened once ({p7['opened']['opened_utc']}, status `{p7['opened']['status']}`). Record: "
        "`results/phase7/test_reservations_annulled.json`.\n"
        f"9. **E-1, quarantined GEFS copies.** The {len(e1)} Kaggle copies of GEFS 2026-06 to 2026-11 differ byte by byte "
        "from the custodied Mac copies, but they agree in values: "
        f"{int((e1['status'] == 'equal').sum())} of {len(e1)} files equal, {s['e1']['n_unmatched']} unmatched, the maximum "
        f"absolute difference of the used variables is {e1['max_abs_diff_used'].max():.1f}. The Kaggle sensitivity was "
        f"{'required' if s['e1']['sensitivity_required'] else 'not required'}. Table: "
        "`results/phase7/test/e1_quarantine_gefs.csv`.\n"
        "10. **LEZL in fog is descriptive.** It is a fog training airport of phase 3 (labels seen in training); it is outside "
        "every family, mean and table of this test, and no figure for it is published here.\n"
        "11. **Validation figures are not quoted.** The 2023-2024 validation (model selection, minimum detectable effect) was "
        "used to choose and to plan; it is not a result and none of its figures appears in this document.\n"
        "12. **Case coverage per arm** is not published in the result files used here. What is published: every contrast of an "
        "airport is paired on the same cases (the three seals of an airport carry the same case count).\n")


def p7_headlines_block(d: dict) -> str:
    s = d["p7"]["summary"]
    b = s["bootstrap"]
    lines = [p7_headline_table(d, "en"), P7_TXT["en"]["legend"] + "\n"]
    pr = {(h["hazard"], h["kind"]): h for h in _p7_principal(d)}
    for hz in ("wind", "fog"):
        t, i = pr[(hz, "transfer")], pr[(hz, "improvement")]
        lines.append(
            f"- **{P7_TXT['en']['hz'][hz]}, {_p7_of(t['k_of_n'], 'en')} airports reportable** "
            f"({nf(int(t['r']['n_cases']))} paired cases). Transfer (A0 − C): {t['est']}, "
            f"Holm p {t['p']}, {P7_LABEL[t['reading']]}. Improvement (B − A0): {i['est']}, Holm p {i['p']}, "
            f"{P7_LABEL[i['reading']]}. The airports in the mean: {t['r']['units']}.")
    same = all(h["same14"] for h in _p7_principal(d))
    lines.append("")
    lines.append(
        f"Bootstrap: {nf(b['n_boot'])} resamples, seed {b['seed']}, blocks of {b['block_days']} days anchored at "
        f"{b['test_anchor'][:10]}; the {b['block_days_sensitivity']}-day block sensitivity "
        f"{'gives the same reading in the four headlines' if same else 'changes a headline reading (see the table)'}. "
        "A0 in wind is the phase-1 pooled IFS + GEFS ensemble with the «procedimiento congelado con adaptación causal de 90 "
        "días»; its sensitivity without the correction is in the secondary table below. B is the global model chosen on "
        "validation (wind V5; fog N7), applied at every airport.")
    return "\n".join(lines) + "\n"


def _p7_airport_table(d: dict, hazard: str) -> str:
    p7 = d["p7"]
    sv = _p7_served(d, hazard)
    unit = "hours" if hazard == "wind" else "nights"
    ev_col = "Effective event" if hazard == "wind" else "Event"
    head = (f"| Airport | {ev_col} | Cases | {unit.capitalize()} with / without event | Reportable | A0 − C | B − C | B − A0 "
            "| BSS A0 | BSS B | Served | Why B is not served |\n|---|---|---|---|---|---|---|---|---|---|---|---|\n")
    rows = []
    for _, r in sv.iterrows():
        i = r["icao"]
        c = _p7_cell(d, hazard, i)
        rep = bool(c["reportable"])
        star = "" if rep else " *"
        ev = f"`{p7['events'].loc[i, 'evento_efectivo']}`" if hazard == "wind" else "`V800`"
        v = [P7_LABEL[str(_p7_pair(d, hazard, i, pair)["verdict"])] for pair in ("A0-C", "B-C", "B-A0")]
        served = str(r["served"]) + (" (B candidate)" if str(r["candidate"]) == "B" else "")
        why = "-" if str(r["served"]) == "B" else str(r["reasons"]).replace(" - ", " − ")
        rows.append(f"| {i} | {ev} | {nf(int(c['n_cases']))} | {nf(int(c['units_with']))} / {nf(int(c['units_without']))} "
                    f"| {'yes' if rep else 'no'} | {v[0]} | {v[1]} | {v[2]} | {r['bss_A0']:+.3f}{star} | {r['bss_B']:+.3f}{star} "
                    f"| {served} | {why} |")
    return head + "\n".join(rows) + "\n"


def p7_tables_block(d: dict) -> str:
    n_w, n_f = (len(_p7_served(d, h)) for h in ("wind", "fog"))
    rep_w, rep_f = (len(_p7_reportable(d, h)) for h in ("wind", "fog"))
    return (
        f"**Wind** ({n_w} airports, {rep_w} reportable; headline event: the effective event of each airport; `aip_*` is the "
        "airport's own AIP rule, `comun_20_10` the common indicator of 20 kt crosswind or 10 kt tailwind):\n\n"
        + _p7_airport_table(d, "wind")
        + f"\n**Fog** ({n_f} airports, {rep_f} reportable; headline event V800 on night N1; LEZL is descriptive and is not here):\n\n"
        + _p7_airport_table(d, "fog")
        + "\n\\* Cell «n/r» (below the minimum sample): the BSS is shown because it is in `served.csv` and is not to be read. "
        "A0 − C, B − C and B − A0 are the Brier-score seals of each airport (Holm over 30 wind and 27 fog contrasts, 7-day "
        "blocks); a negative difference favours the first model. «Cases» are paired cases of the headline event; the "
        "same cases are used by the three seals. The full contrasts, with estimates and intervals, are in "
        "`results/phase7/test/contrasts.csv`.\n")


def p7_served_block(d: dict) -> str:
    s = d["p7"]["summary"]
    sv_w, sv_f = _p7_served(d, "wind"), _p7_served(d, "fog")
    a0w, bw = p7_wind_defaults(d)
    a0f, bf, _ = p7_fog_defaults(d)
    by = lambda sv, m: ", ".join(sv[sv["served"] == m]["icao"])  # noqa: E731
    n = lambda sv, m: int((sv["served"] == m).sum())  # noqa: E731
    assert s["served"]["wind"] == {"A0": n(sv_w, "A0"), "B": n(sv_w, "B")}
    assert s["served"]["fog"] == {"A0": n(sv_f, "A0"), "B": n(sv_f, "B")}
    bad = sv_w[(sv_w["served"] == "A0") & (sv_w["verdict_A0_C"] == "peor")]
    items = []
    for _, r in bad.iterrows():
        a = _p7_pair(d, "wind", r["icao"], "A0-C")
        bc = _p7_pair(d, "wind", r["icao"], "B-C")
        ba = _p7_pair(d, "wind", r["icao"], "B-A0")
        items.append(
            f"{r['icao']}: A0 − C {a['estimate']:+.4f} [{a['ci_lo']:+.4f}, {a['ci_hi']:+.4f}] in Brier score, Holm p "
            f"{a['p_adj']:.4f}, {P7_LABEL[str(a['verdict'])]}; BSS of A0 {r['bss_A0']:+.2f}; B − A0 {P7_LABEL[str(ba['verdict'])]}, "
            f"but B − C {P7_LABEL[str(bc['verdict'])]}, so the rule does not serve B")
    return (
        "The frozen rule (plan section 8.5, protocol section 4) serves B at an airport only if B − C and B − A0 are "
        "«demostrado» and BSS(B) − BSS(A0) is at least 0.01 as a point estimate; otherwise it serves A0 and shows B as a "
        f"candidate. Result: wind, B at {by(sv_w, 'B')} and A0 at {by(sv_w, 'A0')} ({n(sv_w, 'B')} B, {n(sv_w, 'A0')} A0); "
        f"fog, B at {by(sv_f, 'B')} and A0 at {by(sv_f, 'A0')} ({n(sv_f, 'B')} B, {n(sv_f, 'A0')} A0). "
        "In fog the comparison with X-I4-hgb does not decide (plan section 8.5).\n\n"
        f"> **The frozen rule serves A0 at {' and '.join(bad['icao'])} (wind), where A0 is demonstrably worse than "
        "climatology.**\n"
        + "".join(f"> - {x}.\n" for x in items)
        + ">\n> This is a consequence of the rule, which is not changed after the opening; the frozen served model stays in "
        "`served.csv` and the 2027 prospective window decides whether B becomes the served model.\n\n"
        "**What the panel shows is a separate, presentation-only choice.** Amendment E-3 (**post-hoc**, 2 Dec 2026, after seeing "
        "these results, so not a pre-declared choice) first showed climatology by default at these two airports, labelled "
        "\"the previous model has no skill here\". The same day it was superseded by a decision of Francisco: the panel opens on "
        f"the latest model B of each risk. On 10 Dec 2026 a further decision of Francisco replaced it: the panel opens on the model "
        f"the sealed rule serves (wind: {a0w}: A0, {bw}: B; fog: {a0f}: A0, {bf}: B, except LEMG, kept on B under E-6, and LEMD, left as it was), with the other model (V5 in wind, N7 in fog) one click away and labelled as a post hoc alternative "
        "that the rule does not serve. The comparison with the previous model A0 and with climatology C is "
        "also in the «Does it work?» screen. B keeps the seal its own test earned: at GCLP and GCXO in wind, B − C is «no demostrado», so the "
"label reads \"improvement not demonstrated at this airport\". See [`panel.md`](panel.md).\n\n"
        + p7_outside_test(d))


def p7_outside_test(d: dict) -> str:
    """LEMD and LEMG are prospective only (not in the test): what the panel shows there, from the E-6 table."""
    e6 = d["p7"]["e6"].set_index(["risk", "icao"])
    g = e6.loc[("fog", "LEMG")]
    assert all(str(e6.loc[("wind", i)]["decision"]).startswith("todo sigue igual") for i in ("LEMD", "LEMG")), "E-6 moves a wind cell"
    return (
        "**LEMD and LEMG are not part of this test** (prospective only). For wind the panel keeps the model already delivered by "
        "phase 2 (E-6 changes nothing there). For fog it "
        "shows B at both: at LEMD with V800 on night N1, like the other airports (the phase-3 LVP event stays as history), and at "
        f"LEMG because the rule fixed before computing E-6 was met: paired Brier difference B − current "
        f"{g['dbrier_B_minus_current']:+.5f} [{g['dbrier_ci_lo']:+.5f}, {g['dbrier_ci_hi']:+.5f}], BSS of B against C "
        f"{g['bss_B_vs_C']:+.3f}, with {int(g['n_events'])} nights with the event in {int(g['n_cases'])}: out of sample for the model, "
        "not blind, weak evidence. Table: `results/phase7/descriptive_lemd_lemg/resultados.csv`.\n")


def p7_secondary_block(d: dict) -> str:
    c = d["p7"]["contrasts"]
    s = c[c["family"] == "secondary"]
    s1 = s[s["contrast_id"].str.startswith("S1.")]
    rest = s[~s["contrast_id"].str.startswith("S1.")]
    na = rest[rest["verdict"] == "no aplica"]
    shown = rest[rest["verdict"] != "no aplica"]
    rows = []
    for _, r in shown.iterrows():
        if pd.isna(r["estimate"]):
            est, p = "-", f"{r['p_adj']:.4f}"
        else:
            big = max(abs(r["estimate"]), abs(r["ci_lo"]), abs(r["ci_hi"]))
            prec = 2 if big >= 0.5 else (3 if big >= 0.05 else 4)
            est, p = _p7_est(r, prec), f"{r['p_adj']:.4f}"
        note = str(r["note"]) if isinstance(r["note"], str) else ""
        rows.append(f"| `{r['contrast_id']}` | {est} | {p} | {P7_LABEL[str(r['verdict'])]} | {nf(int(r['n_cases']))} | {note} |")
    counts = s1["verdict"].value_counts().to_dict()
    cnt = ", ".join(f"{P7_LABEL[k]} {counts[k]}" for k in ("demostrado", "peor", "no demostrado", "n/r") if k in counts)
    wnc = shown[shown["contrast_id"] == "S4.wind.A0nocorr-C"].iloc[0]
    return (
        "Secondary contrasts S2 to S8 (closed list, Benjamini-Hochberg at q = 0.05 over 72 contrasts; the estimate is a "
        "difference of BSS for the means and of Brier score for the rest, as in the plan; 95 % intervals nominal). "
        f"The sensitivity of A0 in wind without the correction (S4) reads {P7_LABEL[str(wnc['verdict'])]} against climatology "
        f"({_p7_est(wnc, 2)}).\n\n"
        "| Contrast | Estimate | BH p | Reading | Cases | Note |\n|---|---|---|---|---|---|\n" + "\n".join(rows) + "\n\n"
        f"{len(na)} secondary contrasts are «no aplica» (declared before the opening: B and the star are fitted on the effective "
        "event only; no arm is predicted on fog night N2; no X-I4-hgb artefact), with p = 1. "
        f"S1 (A0 − P and B − P per airport, {len(s1)} contrasts): {cnt}. "
        "The two readings marked «sensible a la longitud de bloque» change with the 14-day block; the seal follows the 7-day "
        "block.\n")


def p7_provenance_block(d: dict) -> str:
    s = d["p7"]["summary"]
    o = d["p7"]["opened"]
    return (
        f"- Freeze: `{s['frozen_sha256'][:16]}...`; predictions `{s['predictions_sha256'][:16]}...`; labels "
        f"`{s['labels_sha256'][:16]}...`. Opened once, {o['opened_utc']}, completed {o['completed_utc']}.\n"
        f"- Cases of the sealed predictions: wind {nf(s['n_cases']['wind'])}, fog {nf(s['n_cases']['fog'])}.\n"
        "- Inputs of this document: `results/phase7/test/` (`summary.json`, `contrasts.csv`, `served.csv`, `cells.csv`, "
        "`e1_quarantine_gefs.csv`), `results/phase7/test_opened.json`, `results/phase7/test_reservations_annulled.json` and, "
        "for the effective event, `results/phase7/g0/event_assignment.csv`.\n")


def airports_blocks(d: dict) -> dict[str, str]:
    return {"airports-limits": p7_limits_block(d), "airports-headlines": p7_headlines_block(d),
            "airports-tables": p7_tables_block(d), "airports-served": p7_served_block(d),
            "airports-secondary": p7_secondary_block(d), "airports-provenance": p7_provenance_block(d)}


# --------------------------------------------------------------------------- phase 7 close: TAF capture, next phase, data table
TAF_PROTOCOL = REPO / "docs" / "taf_comparison_protocol.md"
TAF_TXT = {'en': 'From 2 Dec 2026 the official TAF of the 12 airports is captured every hour from the public API of the NOAA Aviation Weather Center (`awr/taf_capture.py`, `scripts/taf_capture.py`, launchd template `scripts/launchd/com.francisco.awr-taf.plist`), exactly as received, so that the model can later be compared with what forecasters actually issued. The comparison protocol was fixed on 2 Dec 2026, before any comparison: [`docs/taf_comparison_protocol.md`](docs/taf_comparison_protocol.md), SHA-256 `{sha}`, time-stamped with RFC 3161 (freetsa.org) the same day. The capture runs until 2028-03-31; the comparison opens in 2027 (fog not before 2028-04-03). Nothing has been compared yet.\n', 'es': 'Desde el 2-12-2026 se captura cada hora el TAF oficial de los 12 aeropuertos desde la API pública del Aviation Weather Center de NOAA (`awr/taf_capture.py`, `scripts/taf_capture.py`, plantilla de launchd `scripts/launchd/com.francisco.awr-taf.plist`), tal como llega, para poder comparar después el modelo con lo que emitieron los predictores. El protocolo de comparación se fijó el 2-12-2026, antes de cualquier comparación: [`docs/taf_comparison_protocol.md`](docs/taf_comparison_protocol.md) (en inglés), SHA-256 `{sha}`, con sello de tiempo RFC 3161 (freetsa.org) el mismo día. La captura sigue hasta el 2028-03-31; la comparación se abre en 2027 (la niebla, no antes del 2028-04-03). Todavía no se ha comparado nada.\n'}
NEXT_TXT = {'en': 'Phase 8 is planned, not built: nowcasting from 0 to 6 hours ahead, for wind and fog, hourly from +1 to +6 h and updated every 30 minutes, from METAR and satellite (radar if it proves feasible).\n', 'es': 'La fase 8 está planificada, no construida: nowcasting de 0 a 6 horas, para viento y niebla, de hora en hora de +1 a +6 h y actualizado cada 30 minutos, a partir de METAR y satélite (radar si resulta viable).\n'}
DATA_TABLE = {"en": '| Source | Use | Licence |\n|---|---|---|\n| ECMWF IFS ENS, AIFS ENS (open data, via the dynamical.org archive) | ensemble members, 00 UTC | CC BY 4.0 |\n| NOAA GEFS (via dynamical.org) | ensemble members, 00 UTC | NOAA open data; archive CC BY 4.0 |\n| NOAA GEFS upper-air fields (NODD, AWS Open Data) | wind, temperature, humidity, geopotential and icing potential by pressure level, phases 4 to 6 | NOAA open data |\n| METAR, Iowa Environmental Mesonet | verification truth (LEMD, LEMG) and, in phase 3, training data from six more Spanish airports; 2005 onwards | public domain (IEM) |\n| PIREP, Iowa Environmental Mesonet | icing and turbulence verification truth, US only, 2023 onwards | public domain (IEM) |\n| IGRA v2.2 radiosondes, NOAA NCEI | ice-supersaturation verification truth, Madrid 08221 (and four more stations for training), phase 6 | NOAA open data (NCEI) |\n| IAGOS-CORE time series (L2) and ancillary L4, AERIS, DOI 10.25326/06 | in-situ humidity on airliner cruise segments, ISSR verification truth over Iberia, phase 6 step 2 | CC BY 4.0 |\n| ERA5 hourly data on pressure levels, Copernicus Climate Change Service (C3S) | analysis reference for the IAGOS comparison, phase 6 step 2 | Copernicus licence (free, with attribution) |\n| OpenSky Network, Trino historical state vectors (ADS-B) | aircraft positions for the modelled traffic exposure, phase 6 step 3 | OpenSky terms: research, non-commercial use, citation required; no raw data redistributed |\n| ENAIRE AIP España, AD 2 LEMD/LEMG | runway bearings, preferential configurations | see the licence notes |\n| Panel map layers (online only): PNOA orthophoto (IGN), OpenFreeMap, OpenMapTiles, OpenStreetMap, Natural Earth | background of the airport and map screens of the 72-hour panel | CC BY 4.0 (PNOA); ODbL (OpenStreetMap data); public domain (Natural Earth); attribution shown on every map; see [`docs/panel.md`](docs/panel.md) |\n| ETOPO 2022 Global Relief Model, 60 arc-second grid, NOAA NCEI | terrain under the vertical section of the Route screen of the 72-hour panel | public domain (NOAA NCEI); citation requested; see [`docs/DATA_LICENSES.md`](docs/DATA_LICENSES.md) |\n| Official TAF, public API of the NOAA Aviation Weather Center | hourly capture for the later comparison with the model (amendment E-7) | public API without a key; few and spaced requests asked; no licence text found; raw responses not redistributed |\n| EUMETSAT MSG L2 cloud mask and cloud-top height (Data Store) | satellite inputs of the 0-6 h nowcast, phase 8 | EUMETSAT Data Policy: Core product, CC BY 4.0, attribution required |\n| EUMETView (EUMETSAT) SEVIRI images | panel display only | CC BY 4.0, attribution; see [`docs/DATA_LICENSES.md`](docs/DATA_LICENSES.md) |\n| METAR in real time, NOAA Aviation Weather Center API | 0-6 h nowcast inputs, phase 8 | NWS public-domain disclaimer; not redistributed |\n',
              "es": '| Fuente | Uso | Licencia |\n|---|---|---|\n| ECMWF IFS ENS, AIFS ENS (datos abiertos, vía el archivo de dynamical.org) | miembros del conjunto, 00 UTC | CC BY 4.0 |\n| NOAA GEFS (vía dynamical.org) | miembros del conjunto, 00 UTC | datos abiertos de NOAA; archivo CC BY 4.0 |\n| Campos de altura de NOAA GEFS (NODD, AWS Open Data) | viento, temperatura, humedad, geopotencial y potencial de engelamiento por nivel de presión, fases 4 a 6 | datos abiertos de NOAA |\n| METAR, Iowa Environmental Mesonet | verdad de verificación (LEMD, LEMG) y, en la fase 3, datos de entrenamiento de otros seis aeropuertos españoles; desde 2005 | dominio público (IEM) |\n| PIREP, Iowa Environmental Mesonet | verdad de verificación de engelamiento y turbulencia, solo EE. UU., desde 2023 | dominio público (IEM) |\n| Radiosondeos IGRA v2.2, NOAA NCEI | verdad de verificación de la sobresaturación de hielo, Madrid 08221 (y otras cuatro estaciones solo para entrenar), fase 6 | datos abiertos de NOAA (NCEI) |\n| Series temporales IAGOS-CORE (L2) y L4 auxiliar, AERIS, DOI 10.25326/06 | humedad in situ en tramos de crucero de aviones comerciales, verdad de verificación de ISSR sobre Iberia, fase 6 paso 2 | CC BY 4.0 |\n| Datos horarios ERA5 en niveles de presión, Copernicus Climate Change Service (C3S) | referencia de análisis para la comparación con IAGOS, fase 6 paso 2 | licencia Copernicus (gratuita, con atribución) |\n| OpenSky Network, vectores de estado históricos (ADS-B) vía Trino | posiciones de aeronaves para la exposición modelada del tráfico, fase 6 paso 3 | términos de OpenSky: investigación, uso no comercial, cita obligatoria; no se redistribuyen datos crudos |\n| ENAIRE AIP España, AD 2 LEMD/LEMG | rumbos de pista, configuraciones preferentes | véanse las notas de licencia |\n| Capas de mapa del panel (solo en línea): ortofoto PNOA (IGN), OpenFreeMap, OpenMapTiles, OpenStreetMap, Natural Earth | fondo de las pantallas de aeropuerto y de mapa del panel de 72 horas | CC BY 4.0 (PNOA); ODbL (datos de OpenStreetMap); dominio público (Natural Earth); atribución visible en cada mapa; véase [`docs/panel.md`](docs/panel.md) |\n| ETOPO 2022 Global Relief Model, malla de 60 segundos de arco, NOAA NCEI | terreno bajo el corte vertical de la pantalla Ruta del panel de 72 horas | dominio público (NOAA NCEI); se pide cita; véase [`docs/DATA_LICENSES.md`](docs/DATA_LICENSES.md) |\n| TAF oficial, API pública del Aviation Weather Center de NOAA | captura horaria para la comparación posterior con el modelo (enmienda E-7) | API pública sin clave; piden pocas peticiones y espaciadas; no se encontró texto de licencia; las respuestas en bruto no se redistribuyen |\n| Máscara de nubes y altura de la cima L2 de EUMETSAT MSG (Data Store) | satélite del nowcast 0-6 h | política de datos de EUMETSAT: producto Core, CC BY 4.0, con atribución |\n| Imágenes SEVIRI de EUMETView (EUMETSAT) | solo visualización | CC BY 4.0, atribución; véase [`docs/DATA_LICENSES.md`](docs/DATA_LICENSES.md) |\n| METAR en tiempo real, API del Aviation Weather Center de NOAA | nowcast 0-6 h | aviso de dominio público del NWS; no se redistribuyen |\n'}


def p7_taf_block(lang: str = "en") -> str:
    """Amendment E-7: the hash is computed from the protocol file itself, so the text cannot drift from it."""
    import hashlib
    return TAF_TXT[lang].format(sha=hashlib.sha256(TAF_PROTOCOL.read_bytes()).hexdigest())


# --------------------------------------------------------------------------- README overview (the short page)
# The README carries only the final model of each hazard, the verification design and the limitations; the
# phase-by-phase record (method ladders, reopenings, every caveat) lives in docs/phases.md.
READING = {"en": {"demostrado": "demonstrated", "peor": "worse", "no demostrado": "not demonstrated", "n/r": "n/r"},
           "es": {"demostrado": "demostrada", "peor": "peor", "no demostrado": "no demostrada", "n/r": "n/r"}}


def _ci2(x: float, lo: float, hi: float) -> str:
    return f"{x:+.2f} [{lo:+.2f}, {hi:+.2f}]"


def _auc_row(m: pd.DataFrame, event: str, level: str) -> str:
    return _auc(*_p5_auc(m, event, level))


def _test_years(d: dict) -> str:
    """'2025-26' from the period of the closed test as the performance file states it."""
    period = next(c["period"] for c in d["p7"]["panel"]["perf"]["cells"].values() if c.get("source") == "descriptive_post_test")
    a, b = period.split(" to ")
    return f"{a[:4]}-{b[2:4]}"


def _results_parts(d: dict, lang: str = "en") -> tuple[str, str]:
    """(highlights, table): the one-line highlights of the README front page, and the per-hazard table with its legend and the
    verdicts of the rules declared in advance, which live in docs/phases*.md (one row per hazard, final model only)."""
    es = lang == "es"
    h = d["p2"]["post"]["headline_E3"]
    years = d["p2"]["summary"]["configs_run"][d["p2"]["post"]["primary_config"]]
    yrs, ty = f"{years[0]}-{years[-1]}", _test_years(d)
    bc = lambda s: _s3(h[s]["all"]["bss_clim"], h[s]["all"]["bss_clim_lo"], h[s]["all"]["bss_clim_hi"])  # noqa: E731
    pr = {(x["hazard"], x["kind"]): x for x in _p7_principal(d)}
    wi, fi = pr[("wind", "improvement")], pr[("fog", "improvement")]
    p3 = d["p3"]["summary"]["primary"]
    deliv = _p3_row(d, P3_PRIMARY, "X-I4-hgb", "delivered")
    s4, s5, s6 = d["p4"]["summary"], d["p5"]["summary"], d["p6"]["summary"]
    assert s6["best_reference"] == "C", "the contrails row is written against climatology"
    ic, icc = _auc_row(d["p4"]["metrics"], "mog", s4["delivered_level"]), _auc_row(d["p4"]["metrics"], "mog", "C")
    tu, tuc = _auc_row(d["p5"]["metrics"], "TURB_MOG", s5["delivered_level"]), _auc_row(d["p5"]["metrics"], "TURB_MOG", "C")
    ct, ia = _bss(*s6["bss_delivered_vs_best"]), _iagos_bss(d)
    n_ia = nf(int(_iagos_row(d, "primary: all years", "L1")["n"]), lang)
    of = lambda x: _p7_of(x["k_of_n"], lang)  # noqa: E731
    n_lemd, n_lemg = (nf(int(h[s]["all"]["n"]), lang) for s in ("LEMD", "LEMG"))
    # pre-registered verdicts, in words
    p1 = d["summary"]["primary"]
    v1 = {s: verdict(p1[s]["pool_cor" if p1[s]["sample"] == "common" else "gefs_cor"], lang=lang) for s in ("LEMD", "LEMG")}
    dl = s4["primary"]["L1-DL"]
    icing_partial = s4["verdict"].startswith("partial")
    ok = lambda s: str(s).startswith("success")  # noqa: E731
    # one-line highlights (point estimates; the intervals are in the table)
    m4, m5 = d["p4"]["metrics"], d["p5"]["metrics"]
    a4, a4c = _p5_auc(m4, "mog", s4["delivered_level"])[0], _p5_auc(m4, "mog", "C")[0]
    a5, a5c = _p5_auc(m5, "TURB_MOG", s5["delivered_level"])[0], _p5_auc(m5, "TURB_MOG", "C")[0]
    raw = [c["vs_raw"] for c in d["p7"]["panel"]["vs_raw"]["cells"].values() if c["risk"] == "wind" and c["status"] == "ok"]
    pct = [r["pct_less_error"] for r in raw]
    rawc = d["p7"]["panel"]["vs_raw"]["cells"]
    top = max((c for c in rawc.values() if c["risk"] == "wind" and c["status"] == "ok"), key=lambda c: c["vs_raw"]["pct_less_error"])["zone"]
    assert top == RAW_OUTLIER, f"the note on {RAW_OUTLIER} is written for the highest figure, which is now {top}"
    pct_rest = [c["vs_raw"]["pct_less_error"] for c in rawc.values() if c["risk"] == "wind" and c["status"] == "ok" and c["zone"] != RAW_OUTLIER]
    from awr.panel.site import AIRPORT_NAMES  # the names the panel shows, read, not copied
    out_name = f"{AIRPORT_NAMES[RAW_OUTLIER]}"
    fv = figure_values(d)
    w_md, w_mg = fv["wind_vs_raw"]["values"]["LEMD"][0], fv["wind_vs_raw"]["values"]["LEMG"][0]
    a4p = _p5_auc(m4, "mog", next(iter(s4["primary"])).split("-")[0])[0]
    hl = {"mad": h["LEMD"]["all"]["bss_clim"], "mal": h["LEMG"]["all"]["bss_clim"], "fog": deliv["bss_C"],
          "ct": s6["bss_delivered_vs_best"][0], "n_pos": sum(1 for x in pct if x > 0), "n": len(raw), "max": max(pct),
          "min": min(pct_rest), "max_rest": max(pct_rest), "n_rest": len(pct_rest), "out": out_name, "top": top, "w_md": w_md, "w_mg": w_mg, "yrs": yrs,
          "iag": _iagos_row(d, "primary: all years", "L1")["bss"],
          "a4p": a4p, "lv4": s4["delivered_level"], "lv4p": next(iter(s4["primary"])).split("-")[0]}
    rep_of = _p7_of(next(x for x in _p7_principal(d) if x["hazard"] == "fog" and x["kind"] == "improvement")["k_of_n"], lang)
    if es:
        highlights = (
            f"- **Viento en pista, frente al conjunto en bruto:** en Madrid y Málaga el modelo final tiene un {hl['w_md']:.1f} % y "
            f"un {hl['w_mg']:.1f} % menos de Brier score que el conjunto ECMWF + NOAA en bruto (test walk-forward de la fase 2, "
            f"{hl['yrs']}); Brier skill score de {hl['mad']:+.2f} y {hl['mal']:+.2f} frente a la climatología, hasta 72 h.\n"
            f"- **Los {hl['n']} aeropuertos:** menor Brier score que el conjunto en bruto en {hl['n_pos']} de {hl['n']}; en los otros "
            f"{hl['n_rest']}, del {hl['min']:.1f} % al {hl['max_rest']:.1f} % ({hl['out']} queda fuera del rango: su cifra "
            f"{RAW_OUTLIER_NOTE['es']}, véase la [tabla por aeropuerto](docs/phases.es.md#resultados-por-aeropuerto)); cifras descriptivas retrospectivas, calculadas después de abrir el "
            "test cerrado.\n"
            f"- **Niebla:** Brier skill score de {hl['fog']:+.2f} en Madrid para los procedimientos de baja visibilidad de la "
            f"noche siguiente; en los aeropuertos nuevos solo {rep_of} son reportables.\n"
            f"- **Engelamiento (PIREP de EE. UU.)** (*{EXPERIMENTAL['es']}*): AUC de {hl['a4p']:.3f} en el modelo principal ({hl['lv4p']}) y de {a4:.3f} "
            f"en el modelo entregado ({hl['lv4']}), frente a {a4c:.3f} de la climatología; puntuación de riesgo experimental, "
            "solo habilidad de ordenación.\n"
            f"- **Turbulencia en aire claro (PIREP de EE. UU.)** (*{EXPERIMENTAL['es']}*): AUC de {a5:.3f} frente a {a5c:.3f} de la climatología.\n"
            f"- **Condiciones favorables a estelas persistentes:** BSS de {hl['ct']:+.2f} frente a radiosondeos de Madrid y "
            f"{hl['iag']:+.2f} frente a la humedad medida por aviones IAGOS; no se verifica ninguna estela.\n\n")
    else:
        highlights = (
            f"- **Runway wind, against the raw ensemble:** at Madrid and Málaga the final model has {hl['w_md']:.1f} % and "
            f"{hl['w_mg']:.1f} % lower Brier score than the raw ECMWF + NOAA ensemble (phase-2 walk-forward test, {hl['yrs']}); "
            f"Brier skill score {hl['mad']:+.2f} and {hl['mal']:+.2f} over climatology, out to 72 h.\n"
            f"- **All {hl['n']} airports:** lower Brier score than the raw ensemble at {hl['n_pos']} of {hl['n']}; at the other {hl['n_rest']}, from "
            f"{hl['min']:.1f} % to {hl['max_rest']:.1f} % ({hl['out']} is left out of the range: its figure {RAW_OUTLIER_NOTE['en']}, "
            "see the [per-airport table](docs/phases.md#results-by-airport)); descriptive retrospective figures, computed after the closed test was opened.\n"
            f"- **Fog:** Brier skill score {hl['fog']:+.2f} at Madrid for next night's low-visibility procedures; at the new "
            f"airports only {rep_of} are reportable.\n"
            f"- **Icing (US PIREPs)** (*{EXPERIMENTAL['en']}*): AUC {hl['a4p']:.3f} for the primary model ({hl['lv4p']}) and {a4:.3f} for the delivered "
            f"model ({hl['lv4']}), against {a4c:.3f} for climatology; an experimental risk score, ranking skill only.\n"
            f"- **Clear-air turbulence (US PIREPs)** (*{EXPERIMENTAL['en']}*): AUC {a5:.3f} against {a5c:.3f} for climatology.\n"
            f"- **Conditions favourable to persistent contrails:** BSS {hl['ct']:+.2f} against Madrid radiosondes and "
            f"{hl['iag']:+.2f} against IAGOS airliner humidity; no contrail is verified.\n\n")
    if es:
        head = ("| Peligro | Qué se pronostica | Verificado con | Habilidad del modelo final (IC 95 %) | Referencia |\n"
                "|---|---|---|---|---|\n")
        rows = [
            f"| Viento cruzado y de cola | Probabilidad calibrada de que se supere el límite de viento cruzado o de cola de la "
            f"pista según el AIP, cada 3 h hasta 72 h | METAR (Madrid {n_lemd} y Málaga {n_lemg} casos) | Madrid BSS {bc('LEMD')} · Málaga BSS "
            f"{bc('LEMG')} ({yrs})<br>Otros diez aeropuertos: ganancia media de BSS de {wi['est']} sobre el modelo anterior (sin {A0_DOMINANT[0]} y "
            f"{A0_DOMINANT[1]}, unos {_wind_gain_split(d)['rest']:+.2f}; {ty}, "
            f"{of(wi)} reportables) | climatología; modelo anterior |",
            f"| Niebla y baja visibilidad | Probabilidad calibrada de procedimientos de baja visibilidad en Madrid la noche "
            f"siguiente; en los demás aeropuertos, de visibilidad < 800 m | METAR (Madrid {nf(p3['n'], lang)} noches) | Madrid BSS {_p3_bss(deliv)} "
            f"(noches de oct-mar, 2022-2026)<br>Otros nueve aeropuertos: ganancia media de BSS de {fi['est']} sobre el modelo anterior "
            f"({ty}, {of(fi)} reportables) | climatología; modelo anterior |",
            f"| Engelamiento en vuelo | **{EXPERIMENTAL['es']}.** Puntuación de riesgo experimental (probabilidad calibrada a la muestra PIREP) de "
            f"engelamiento moderado o severo por nivel de vuelo, 24-48 h | PIREP de EE. UU. "
            f"({nf(s4['n_cases'], lang)} reportes); sin verificación sobre España | AUC {ic} (modelo entregado {hl['lv4']}); "
            f"modelo principal {hl['lv4p']}: AUC {_auc(*_p5_auc(m4, 'mog', hl['lv4p']))} | climatología, AUC {icc} |",
            f"| Turbulencia en aire claro | **{EXPERIMENTAL['es']}.** Puntuación de riesgo experimental de turbulencia moderada o peor, FL240-FL445, "
            f"24-48 h | PIREP de EE. UU. ({nf(int(s5['n_cases']), lang)} reportes); sin verificación sobre España | AUC {tu} "
            f"(modelo principal y entregado {s5['delivered_level']}) | climatología, AUC {tuc} |",
            f"| Condiciones favorables a estelas persistentes | Probabilidad calibrada de aire sobresaturado respecto al "
            f"hielo (ISSR; no se pronostican estelas) a 300, 250 y 200 hPa, 24-36 h | humedad: radiosondeos "
            f"de Madrid ({nf(s6['n'], lang)} casos) y aviones IAGOS ({n_ia} tramos); ninguna estela observada | BSS {ct} "
            f"(sondeos) · {ia} (IAGOS) | climatología |",
        ]
        legend = ("BSS: Brier skill score frente a la referencia (0 = no mejora a la referencia, 1 = perfecto). AUC: lo bien "
                  "que la probabilidad ordena los sucesos reportados por encima de los no sucesos (0.5 = azar). Intervalos al "
                  "95 % por bootstrap por bloques. «Modelo anterior»: el procedimiento de la fase que se evaluó antes en "
                  "esos aeropuertos. «Probabilidad calibrada»: se comprobó que las probabilidades pronosticadas coinciden con la "
                  "frecuencia observada. «Puntuación de riesgo experimental»: solo se comprobó cómo ordena los casos, contra "
                  "reportes de piloto de EE. UU.; no se afirma calibración sobre la atmósfera ni habilidad sobre España. "
                  "«Modelo principal»: el declarado de antemano; «modelo entregado»: el elegido en validación.")
        w1 = (f"{v1['LEMD']} en Madrid y en Málaga" if v1["LEMD"] == v1["LEMG"]
              else f"{v1['LEMD']} en Madrid y {v1['LEMG']} en Málaga")
        verd = (f"**Veredictos de las reglas declaradas de antemano.** Viento: el test principal de la fase 1 "
                f"{w1}; en los otros aeropuertos la mejora queda "
                f"{READING['es'][wi['reading']]} (Holm). Niebla: "
                + ("éxito" if ok(d["p3"]["summary"]["verdict"]) else d["p3"]["summary"]["verdict"])
                + f" en Madrid, sin habilidad en Málaga; mejora {READING['es'][fi['reading']]} en los otros aeropuertos. "
                "Engelamiento: "
                + (f"éxito parcial (en el modelo principal el conjunto solo añade {_d(dl['d'], dl['lo'], dl['hi'])} de AUC sobre el miembro de "
                   f"control, por debajo del margen de {s4['success_margin']:.2f} fijado en el plan)" if icing_partial else "éxito")
                + ". Turbulencia: " + ("éxito" if ok(s5["verdict"]) else "sin éxito")
                + ". Estelas: " + ("éxito" if ok(s6["verdict"]) else "sin éxito") + ".")
        return highlights, head + "\n".join(rows) + "\n\n" + legend + "\n\n" + verd + "\n"
    head = ("| Hazard | What is forecast | Verified against | Skill of the final model (95 % CI) | Reference |\n"
            "|---|---|---|---|---|\n")
    rows = [
        f"| Crosswind and tailwind | Calibrated probability that the runway's AIP crosswind or tailwind limit is exceeded, every 3 h up to 72 h "
        f"| METAR (Madrid {n_lemd} and Málaga {n_lemg} cases) | Madrid BSS {bc('LEMD')} · Málaga BSS {bc('LEMG')} ({yrs})"
        f"<br>Ten more airports: mean BSS gain of {wi['est']} over the previous model (without {A0_DOMINANT[0]} and "
        f"{A0_DOMINANT[1]}, about {_wind_gain_split(d)['rest']:+.2f}; {ty}, {of(wi)} reportable) "
        "| climatology; previous model |",
        f"| Fog and low visibility | Calibrated probability of low-visibility procedures at Madrid next night; elsewhere of visibility < 800 m "
        f"| METAR (Madrid {nf(p3['n'], lang)} nights) | Madrid BSS {_p3_bss(deliv)} (Oct-Mar nights, 2022-2026)"
        f"<br>Nine more airports: mean BSS gain of {fi['est']} over the previous model ({ty}, {of(fi)} reportable) "
        "| climatology; previous model |",
        f"| In-flight icing | **{EXPERIMENTAL['en']}.** Experimental risk score (probability calibrated to the PIREP sample) of moderate or severe icing "
        f"by flight level, 24-48 h | US pilot reports, PIREP ({nf(s4['n_cases'], lang)} reports); no verification over Spain "
        f"| AUC {ic} (delivered model {hl['lv4']}); primary model {hl['lv4p']}: AUC {_auc(*_p5_auc(m4, 'mog', hl['lv4p']))} "
        f"| climatology, AUC {icc} |",
        f"| Clear-air turbulence | **{EXPERIMENTAL['en']}.** Experimental risk score of moderate or worse turbulence, FL240-FL445, 24-48 h | US PIREP "
        f"({nf(int(s5['n_cases']), lang)} reports); no verification over Spain | AUC {tu} (primary and delivered model "
        f"{s5['delivered_level']}) | climatology, AUC {tuc} |",
        f"| Conditions favourable to persistent contrails | Calibrated probability of ice-supersaturated air (ISSR; contrails "
        f"are not forecast) at 300, 250 and 200 hPa, 24-36 h | humidity: Madrid radiosondes "
        f"({nf(s6['n'], lang)} cases) and IAGOS airliners ({n_ia} segments); no contrail observed | BSS {ct} (soundings) · {ia} (IAGOS) "
        "| climatology |",
    ]
    legend = ("BSS: Brier skill score against the reference (0 = no better than the reference, 1 = perfect). AUC: how well "
              "the probability ranks reported events above non-events (0.5 = chance). Intervals are 95 % block-bootstrap "
              "intervals. «Previous model»: the procedure of the phase that was scored earlier at those airports. "
              "«Calibrated probability»: the forecast probabilities were checked against how often the event was observed. "
              "«Experimental risk score»: only how well it ranks cases was checked, against US pilot reports; calibration to "
              "the atmosphere and skill over Spain are not claimed. «Primary model»: the one declared in advance; «delivered "
              "model»: the one chosen on validation.")
    w1 = (f"{v1['LEMD']} at Madrid and at Málaga" if v1["LEMD"] == v1["LEMG"]
          else f"{v1['LEMD']} at Madrid and {v1['LEMG']} at Málaga")
    verd = (f"**Verdicts of the rules declared in advance.** Wind: the phase-1 primary test {w1}; at the other airports the improvement is {READING['en'][wi['reading']]} (Holm). Fog: "
            + ("success" if ok(d["p3"]["summary"]["verdict"]) else d["p3"]["summary"]["verdict"])
            + f" at Madrid, no skill at Málaga; improvement {READING['en'][fi['reading']]} at the other airports. Icing: "
            + (f"partial success (in the primary model the ensemble adds only {_d(dl['d'], dl['lo'], dl['hi'])} AUC over the control member, "
               f"below the {s4['success_margin']:.2f} margin set in the plan)" if icing_partial else "success")
            + ". Turbulence: " + ("success" if ok(s5["verdict"]) else "not a success")
            + ". Contrails: " + ("success" if ok(s6["verdict"]) else "not a success") + ".")
    return highlights, head + "\n".join(rows) + "\n\n" + legend + "\n\n" + verd + "\n"


FRONT = {
    "en": {"head": "| Hazard | Compared with | Result (95 % CI) | Verdict or status | Truth and scope |\n|---|---|---|---|---|\n",
           "wind": "Runway wind, Madrid · Málaga", "wind12": "Runway wind, all {n} airports", "wind10": "Runway wind, {n} more airports",
           "fog": "Fog (low-visibility procedures), Madrid", "fog9": "Fog, {n} more airports", "ice": "In-flight icing",
           "cat": "Clear-air turbulence", "ct1": "Persistent-contrail conditions, Madrid soundings",
           "ct2": "Persistent-contrail conditions, IAGOS airliners",
           "clim": "climatology (BSS)", "raw": "raw ECMWF + NOAA ensemble (% lower Brier score)", "a0": "previous model A0 (mean BSS gain)",
           "climauc": "climatology (AUC {c})",
           "wf": "retrospective walk-forward test {y}, no sealed holdout", "desc": "descriptive, retrospective", "holm": "{r} (Holm), {k} reportable",
           "less": "lower Brier score at {a} of {n}", "decl": "declared L1 {a} · delivered {b}", "ice_v": "primary L1 {a} · delivered L2 {b}",
           "metar": "METAR", "closed": "METAR, closed test {t}", "fogscope": "METAR, Oct-Mar nights 2022-2026, retrospective; no skill at Málaga",
           "us": "US pilot reports only, retrospective (experimental over Spain)", "hum": "humidity, not observed contrails; retrospective",
           "succ": "success", "part": "partial success", "fail": "not a success",
           "inline": "{est}; without {a} and {b}, about {rest}¹",
           "note": "¹ The mean is dominated by {n1} ({a}) and {n2} ({b}), where A0 was much worse than climatology "
                   "(BSS {g1} and {g2}): they make {sh:.0f} % of the gain; without them the descriptive mean of the other {nr} is {rest}. "
                   "Against climatology, the new model averages {clim}.",
           "p8_wind": "Runway wind, nowcast 0-6 h, {n} airports", "p8_fog": "Fog (V800), nowcast 0-6 h, {n} airports",
           "p8_ref": "conditioned persistence (BSS; Brier difference)", "p8_res": "BSS {b}; Brier difference {e} [{lo}, {hi}]",
           "p8_ver": "{r} (Holm)", "p8_small": "{r} (Holm), small gain", "p8_demo": "demonstrated",
           "p8_wscope": "METAR + MSG cloud products; closed test {t}, out of sample and pre-registered; labels not blind "
                        "(the sealed confirmation is the prospective window)",
           "p8_fscope": "METAR + MSG cloud products; closed test {t}, pre-registered; labels not blind; only {k} of {n} "
                        "airports reportable, and {top} holds {sh} % of the events",
           "p8_legend": "Nowcast rows: BSS against conditioned persistence (the frequency of the event at each lead, given whether it was present in either of the last two usable reports), with no interval of its "
                        "own in the results; the interval shown is for the Brier difference, nowcast minus persistence "
                        "(negative = lower Brier score).",
           "sat": " The secondary contrast S2 showed no demonstrated contribution of the CLM/CTH L2 cloud products on the archive evaluated.",
           "scope": " Scope: retrospective = historical data with the models fixed before each opening, no blind test; closed test = sealed and opened once, with its labels already seen in aggregate; only the forecasts of the prospective windows are sealed before their observation exists.",
           "legend": "BSS: Brier skill score (0 = no better than the reference, 1 = perfect). AUC: ranking skill ({chance} = chance)."},
    "es": {"head": "| Peligro | Frente a | Resultado (IC 95 %) | Veredicto o estado | Verdad y alcance |\n|---|---|---|---|---|\n",
           "wind": "Viento en pista, Madrid · Málaga", "wind12": "Viento en pista, los {n} aeropuertos", "wind10": "Viento en pista, otros {n} aeropuertos",
           "fog": "Niebla (procedimientos de baja visibilidad), Madrid", "fog9": "Niebla, otros {n} aeropuertos", "ice": "Engelamiento en vuelo",
           "cat": "Turbulencia en aire claro", "ct1": "Condiciones para estelas persistentes, sondeos de Madrid",
           "ct2": "Condiciones para estelas persistentes, aviones IAGOS",
           "clim": "climatología (BSS)", "raw": "conjunto ECMWF + NOAA en bruto (% menos de Brier score)", "a0": "modelo anterior A0 (ganancia media de BSS)",
           "climauc": "climatología (AUC {c})",
           "wf": "test walk-forward retrospectivo {y}, sin reserva sellada", "desc": "descriptivo, retrospectivo", "holm": "{r} (Holm), {k} reportables",
           "less": "menor Brier score en {a} de {n}", "decl": "declarado L1 {a} · entregado {b}", "ice_v": "principal L1 {a} · entregado L2 {b}",
           "metar": "METAR", "closed": "METAR, test cerrado {t}", "fogscope": "METAR, noches de oct-mar 2022-2026, retrospectivo; sin habilidad en Málaga",
           "us": "solo reportes de piloto de EE. UU., retrospectivo (experimental sobre España)", "hum": "humedad, no estelas observadas; retrospectivo",
           "succ": "éxito", "part": "éxito parcial", "fail": "sin éxito",
           "inline": "{est}; sin {a} y {b}, unos {rest}¹",
           "note": "¹ La media la dominan {n1} ({a}) y {n2} ({b}), donde A0 era mucho peor que la climatología "
                   "(BSS {g1} y {g2}): suman el {sh:.0f} % de la ganancia; sin ellos, la media descriptiva de los otros {nr} es {rest}. "
                   "Frente a la climatología, el modelo nuevo promedia {clim}.",
           "p8_wind": "Viento en pista, nowcasting 0-6 h, {n} aeropuertos", "p8_fog": "Niebla (V800), nowcasting 0-6 h, {n} aeropuertos",
           "p8_ref": "persistencia condicionada (BSS; diferencia de Brier)", "p8_res": "BSS {b}; diferencia de Brier {e} [{lo}, {hi}]",
           "p8_ver": "{r} (Holm)", "p8_small": "{r} (Holm), ganancia pequeña", "p8_demo": "demostrado",
           "p8_wscope": "METAR + productos de nubes MSG; test cerrado {t}, fuera de muestra y preregistrado; etiquetas no "
                        "ciegas (la confirmación sellada es la ventana prospectiva)",
           "p8_fscope": "METAR + productos de nubes MSG; test cerrado {t}, preregistrado; etiquetas no ciegas; solo {k} de "
                        "{n} aeropuertos reportables, y {top} concentra el {sh} % de los eventos",
           "p8_legend": "Filas de nowcasting: BSS frente a la persistencia condicionada (la frecuencia del evento en cada plazo, dado que estuviera presente en cualquiera de los dos últimos informes utilizables), sin intervalo "
                        "propio en los resultados; el intervalo mostrado es el de la diferencia de Brier, nowcasting menos "
                        "persistencia (negativa = menor Brier score).",
           "sat": " El contraste secundario S2 no mostró una contribución demostrada de los productos L2 de nubes CLM/CTH en el archivo evaluado.",
           "scope": " Alcance: retrospectivo = datos históricos con los modelos fijados antes de cada apertura, sin test ciego; test cerrado = sellado y abierto una vez, con sus etiquetas ya vistas en agregado; solo los pronósticos de las ventanas prospectivas se sellan antes de que exista su observación.",
           "legend": "BSS: Brier skill score (0 = no mejora a la referencia, 1 = perfecto). AUC: habilidad de ordenación ({chance} = azar)."},
}
A0_DOMINANT = ("GCLP", "GCXO")  # the two airports the footnote names; checked against the results below


def _ifs_cycles() -> list[dict]:
    """The IFS cycles in force from 2022, read from the change table of docs/crosswind.md (not retyped here)."""
    out = []
    for line in (DOCS / "crosswind.md").read_text().splitlines():
        m = re.match(r"\| (\d{4}-\d{2}-\d{2}) \| IFS[^|]*\| Cycle (\w+)(.*?)\|$", line.strip())
        if m and m.group(1) >= "2022-01-01" and "moved" not in m.group(3):
            res = re.search(r"(\d+) km -> (\d+) km", m.group(3))
            out.append({"date": m.group(1), "cycle": m.group(2), "res": (res.group(1), res.group(2)) if res else None})
    assert [c["cycle"] for c in out] == ["48r1", "49r1", "50r1"], f"the cycle sentence is written for 48r1, 49r1, 50r1: {out}"
    return out


def _wind_gain_split(d: dict) -> dict:
    """The declared wind mean gain B - A0, split into the two trade-wind airports and the rest (recomputed, checked)."""
    wi = next(x for x in _p7_principal(d) if x["hazard"] == "wind" and x["kind"] == "improvement")
    sv = d["p7"]["served"]
    units = wi["r"]["units"].split(",")
    w = sv[(sv["hazard"] == "wind") & (sv["icao"].isin(units))].assign(g=lambda x: x["bss_B"] - x["bss_A0"])
    assert abs(w["g"].mean() - wi["r"]["estimate"]) < 1e-9, "the split recomputes the declared mean gain"
    top2 = tuple(sorted(w.nlargest(2, "g")["icao"]))
    assert top2 == A0_DOMINANT, f"the note names {A0_DOMINANT}; the two largest gains are now {top2}"
    dom, rest = w[w["icao"].isin(A0_DOMINANT)], w[~w["icao"].isin(A0_DOMINANT)]
    return {"a0": dict(zip(dom["icao"], dom["bss_A0"])), "share": 100 * dom["g"].sum() / w["g"].sum(),
            "b_mean": float(w["bss_B"].mean()), "n_rest": len(rest), "rest": float(rest["g"].mean())}


def _sat_no_contribution() -> None:
    """The secondary contrast N (with the L2 cloud products) against N_noL2 (without them), results/phase8/test/contrasts.csv
    (S2.wind, S2.fog): the README says «no demonstrated contribution» only while both are not rejected and their interval holds
    zero. The figures themselves are not printed (docs/nowcast.md section 4.2 has them)."""
    c = pd.read_csv(REPO / "results" / "phase8" / "test" / "contrasts.csv").set_index("contrast_id")
    for cid in ("S2.wind", "S2.fog"):
        r = c.loc[cid]
        assert (r["comparator"], r["model"], bool(r["rejected"])) == ("N_noL2", "N", False), cid
        assert r["ci_lo"] < 0 < r["ci_hi"], f"{cid}: the interval of the L2 contribution no longer contains zero"


def _p8_front(lang: str, t: dict, ty: str) -> tuple[list[tuple[str, tuple[str, ...]]], str]:
    """The two phase-8 rows of the front table and their legend sentence, every figure read from results/phase8/test
    (summary.json: success.*.bss_vs_P, airports, reportable_airports; contrasts.csv: H1 wind, H2 fog against persistence)."""
    t8 = REPO / "results" / "phase8" / "test"
    s = json.loads((t8 / "summary.json").read_text())
    c = pd.read_csv(t8 / "contrasts.csv").set_index("contrast_id")
    fmt = partial(decimal_text, lang=lang)
    rows = []
    for hz, cid, dec in (("wind", "H1", 4), ("fog", "H2", 5)):
        r = c.loc[cid]
        assert (r["hazard"], r["comparator"], r["model"], r["verdict"], bool(r["rejected"])) == (hz, "P", "N", "demostrado", True)
        n_air = sum(1 for a in s["airports"] if a["hazard"] == hz)
        res = t["p8_res"].format(b=fmt(f"{s['success'][hz]['bss_vs_P']:+.3f}"), e=fmt(f"{r['estimate']:.{dec}f}"),
                                 lo=fmt(f"{r['ci_lo']:.{dec}f}"), hi=fmt(f"{r['ci_hi']:.{dec}f}"))
        if hz == "wind":
            ver = t["p8_ver"].format(r=t["p8_demo"])
            scope = t["p8_wscope"].format(t=ty)
        else:
            top = max((a for a in s["airports"] if a["hazard"] == "fog"), key=lambda a: a["event_share"])
            ver = t["p8_small"].format(r=t["p8_demo"])
            scope = t["p8_fscope"].format(t=ty, k=s["reportable_airports"]["fog"], n=n_air, top=top["icao"],
                                          sh=fmt(f"{100 * top['event_share']:.1f}"))
        rows.append((f"p8_{hz}", (t["p8_" + hz].format(n=n_air), t["p8_ref"], res, ver, scope)))
    _sat_no_contribution()
    return rows, t["p8_legend"] + t["sat"]


def front_rows(d: dict, lang: str = "en") -> dict:
    """The rows of README «Key results» as data: ``rows`` = [(row id, the five cells)], plus the footnote and the two legend
    sentences. ``front_results`` formats them; the «How it works» tab reads the verdict cells from here."""
    t = FRONT[lang]
    fmt = partial(decimal_text, lang=lang)
    ok = lambda v: str(v).startswith("success")  # noqa: E731
    word = lambda v: t["succ"] if ok(v) else (t["part"] if str(v).startswith("partial") else t["fail"])  # noqa: E731
    h = d["p2"]["post"]["headline_E3"]
    years = d["p2"]["summary"]["configs_run"][d["p2"]["post"]["primary_config"]]
    yrs, ty = f"{years[0]}-{years[-1]}", _test_years(d)
    bc = lambda s: _s3(h[s]["all"]["bss_clim"], h[s]["all"]["bss_clim_lo"], h[s]["all"]["bss_clim_hi"])  # noqa: E731
    fv = figure_values(d)["wind_vs_raw"]["values"]
    pc = lambda s: f"{fv[s][0]:.1f} % [{fv[s][1]:.1f}, {fv[s][2]:.1f}]"  # noqa: E731
    rawc = [c for c in d["p7"]["panel"]["vs_raw"]["cells"].values() if c["risk"] == "wind" and c["status"] == "ok"]
    n_less = sum(1 for c in rawc if c["vs_raw"]["pct_less_error"] > 0)
    pr = {(x["hazard"], x["kind"]): x for x in _p7_principal(d)}
    wi, fi = pr[("wind", "improvement")], pr[("fog", "improvement")]
    of = lambda x: _p7_of(x["k_of_n"], lang)  # noqa: E731
    n_w = sum(1 for c in d["p7"]["contrasts"]["contrast_id"] if c.startswith("seal.wind.") and c.endswith(".B-A0"))
    n_f = sum(1 for c in d["p7"]["contrasts"]["contrast_id"] if c.startswith("seal.fog.") and c.endswith(".B-A0"))
    from awr.panel.site import AIRPORT_NAMES  # the names the panel shows, read, not copied
    sp = _wind_gain_split(d)
    a, b = A0_DOMINANT
    rest = fmt(f"{sp['rest']:+.2f}")
    note = t["note"].format(n1=AIRPORT_NAMES[a], n2=AIRPORT_NAMES[b], a=a, b=b,
                            g1=fmt(f"{sp['a0'][a]:+.2f}"), g2=fmt(f"{sp['a0'][b]:+.2f}"),
                            sh=sp["share"], nr=sp["n_rest"], rest=rest, clim=fmt(f"{sp['b_mean']:+.2f}"))
    wind_cell = t["inline"].format(est=fmt(wi["est"]), a=a, b=b, rest=rest)
    p3 = d["p3"]["summary"]
    fog_l1, fog_del = _p3_bss(_p3_row(d, P3_PRIMARY, "L1")), _p3_bss(_p3_row(d, P3_PRIMARY, "X-I4-hgb", "delivered"))
    s4, s5, s6 = d["p4"]["summary"], d["p5"]["summary"], d["p6"]["summary"]
    m4, m5 = d["p4"]["metrics"], d["p5"]["metrics"]
    lv4p = next(iter(s4["primary"])).split("-")[0]
    assert (lv4p, s4["delivered_level"]) == ("L1", "L2"), "the icing row names L1 (primary) and L2 (delivered)"
    c4, c5 = _p5_auc(m4, "mog", "C")[0], _p5_auc(m5, "TURB_MOG", "C")[0]
    ice_primary = fmt(_auc(*_p5_auc(m4, "mog", "L1")))
    ice_delivered = fmt(_auc(*_p5_auc(m4, "mog", "L2")))
    cat_delivered = fmt(_auc(*_p5_auc(m5, "TURB_MOG", s5["delivered_level"])))
    # IAGOS step 2: success = paired L1 - C interval below 0 and BSS >= 0.05 (docs/phase6_iagos_addendum.md)
    ia = _iagos_row(d, "primary: all years", "L1")
    iap = _iagos_pair(d, "primary: all years", "L1", "C")
    ia_ok = "success" if (iap["d_hi"] < 0 and ia["bss"] >= 0.05) else "not"
    rows = [
        ("wind_clim", (t["wind"], t["clim"], f"{fmt(bc('LEMD'))} · {fmt(bc('LEMG'))}", t["wf"].format(y=yrs), t["metar"])),
        ("wind_raw", (t["wind"], t["raw"], f"{fmt(pc('LEMD'))} · {fmt(pc('LEMG'))}", t["wf"].format(y=yrs), t["metar"])),
        ("wind12", (t["wind12"].format(n=len(rawc)), t["raw"], t["less"].format(a=n_less, n=len(rawc)), t["desc"], t["metar"])),
        ("wind10", (t["wind10"].format(n=n_w), t["a0"], wind_cell,
                    t["holm"].format(r=READING[lang][wi["reading"]], k=of(wi)), t["closed"].format(t=ty))),
        ("fog", (t["fog"], t["clim"], t["decl"].format(a=fmt(fog_l1), b=fmt(fog_del)), word(p3["verdict"]), t["fogscope"])),
        ("fog9", (t["fog9"].format(n=n_f), t["a0"], fmt(fi["est"]),
                  t["holm"].format(r=READING[lang][fi["reading"]], k=of(fi)), t["closed"].format(t=ty))),
        ("ice", (t["ice"], t["climauc"].format(c=fmt(f"{c4:.3f}")), t["ice_v"].format(a=ice_primary, b=ice_delivered),
                 word(s4["verdict"]), t["us"])),
        ("cat", (t["cat"], t["climauc"].format(c=fmt(f"{c5:.3f}")), cat_delivered, word(s5["verdict"]), t["us"])),
        ("ct1", (t["ct1"], t["clim"], fmt(_bss(*s6["bss_delivered_vs_best"])), word(s6["verdict"]), t["hum"])),
        ("ct2", (t["ct2"], t["clim"], fmt(_iagos_bss(d)), word(ia_ok), t["hum"])),
    ]
    p8_rows, p8_legend = _p8_front(lang, t, ty)
    rows += p8_rows
    return {"rows": rows, "note": note, "legend": t["legend"].format(chance=fmt("0.5")), "p8_legend": p8_legend}


def front_results(d: dict, lang: str = "en") -> str:
    """README «Key results»: one metric per row, final models, every figure read from results/; the full table, legend and
    verdict paragraph stay in docs/phases*.md."""
    t = FRONT[lang]
    fr = front_rows(d, lang)
    rows = ["| " + " | ".join(cells) + " |" for _, cells in fr["rows"]]
    return (t["head"] + "\n".join(rows) + "\n\n" + fr["note"] + "\n\n" + fr["legend"] + " " + fr["p8_legend"]
            + t["scope"] + "\n")


def overview_results(d: dict, lang: str = "en") -> str:
    """README «Key results»: the compact table of ``front_results`` (the full table and the verdicts are ``overview_results_table``)."""
    return front_results(d, lang)


def overview_results_table(d: dict, lang: str = "en") -> str:
    """docs/phases*.md «Results by hazard»: one row per hazard, final (delivered) model, reference and interval; the legend
    and the verdicts of the rules declared in advance."""
    return _results_parts(d, lang)[1]


# --------------------------------------------------------------------------- key-results figure
FIGURE = {"en": DOCS / "img" / "key_results.png", "es": DOCS / "img" / "key_results.es.png"}


def figure_values(d: dict) -> dict:
    """Every number of docs/img/key_results*.png, read from results/ (scripts/render_key_results_figure.py draws them).

    The figure carries this dictionary in its own PNG metadata, so ``--check`` and the tests can verify that what is
    drawn is what the results say (``figure_stale``)."""
    r4 = lambda t: [round(float(x), 4) for x in t]  # noqa: E731
    s4, s5, s6 = d["p4"]["summary"], d["p5"]["summary"], d["p6"]["summary"]
    m4, m5 = d["p4"]["metrics"], d["p5"]["metrics"]
    raw = d["p7"]["panel"]["vs_raw"]["cells"]
    wind = {}
    for icao in ("LEMD", "LEMG"):
        c = raw[f"{icao}|wind"]
        assert c["status"] == "ok" and c["vs_raw"]["source"] == "phase_2", f"{icao}: wind vs raw is the phase-2 figure"
        v = c["vs_raw"]
        wind[icao] = [round(float(v["pct_less_error"]), 2), *(round(float(x), 2) for x in v["ci"])]
    primary_level = next(iter(s4["primary"])).split("-")[0]  # "L1-C" -> the pre-registered model
    assert s6["best_reference"] == "C"
    return {
        "wind_vs_raw": {"values": wind, "period": raw["LEMD|wind"]["vs_raw"]["period"]},
        "icing": {"n": int(s4["n_cases"]), "climatology": r4(_p5_auc(m4, "mog", "C")),
                  "primary_level": primary_level, "primary": r4(_p5_auc(m4, "mog", primary_level)),
                  "delivered_level": s4["delivered_level"], "delivered": r4(_p5_auc(m4, "mog", s4["delivered_level"]))},
        "turbulence": {"n": int(s5["n_cases"]), "climatology": r4(_p5_auc(m5, "TURB_MOG", "C")),
                       "delivered_level": s5["delivered_level"],
                       "delivered": r4(_p5_auc(m5, "TURB_MOG", s5["delivered_level"]))},
        "contrails": {"n_soundings": int(s6["n"]), "soundings": r4(s6["bss_delivered_vs_best"]),
                      "n_iagos": int(_iagos_row(d, "primary: all years", "L1")["n"]),
                      "iagos": r4(_iagos_row(d, "primary: all years", "L1")[["bss", "bss_lo", "bss_hi"]])},
    }


def figure_embedded(path: Path) -> dict | None:
    """The numbers a figure carries in its PNG metadata (None if the file or the metadata is missing)."""
    from PIL import Image

    if not path.is_file():
        return None
    with Image.open(path) as im:
        text = im.text.get("Description") if hasattr(im, "text") else None
    return json.loads(text) if text else None


def figure_stale(d: dict) -> list[Path]:
    """Figures whose embedded numbers differ from the results (or that do not exist)."""
    want = figure_values(d)
    return [p for p in FIGURE.values() if figure_embedded(p) != want]


def _story_text(d: dict, lang: str) -> dict[str, str]:
    """The figures of the landing page as text (``story_values``), plus the rounded bars, for the README sentences."""
    st = story_values(d)
    out = {k: (v[lang] if isinstance(v, dict) else v) for k, v in st["text"].items()}
    out |= {row[0]: f"{round(row[1])} %" for g in st["bars"] for row in g["rows"]}
    c = pd.read_csv(REPO / "results" / "phase8" / "test" / "contrasts.csv").set_index("contrast_id").loc["H3"]
    assert (c["hazard"], c["model"], c["comparator"], c["verdict"]) == ("wind", "N", "D_B", "demostrado")
    out["daily"] = f"{round(100 * (1 - c['brier_model'] / c['brier_comparator']))} %"
    return out


def overview_plain_results(d: dict, lang: str = "en") -> str:
    """README «Results»: three bullets in plain words. Every figure is one of the landing page."""
    t = _story_text(d, lang)
    if lang == "es":
        return (
            f"- **Viento en Madrid y Málaga.** Un {t['md']} y un {t['mg']} menos de error que el pronóstico en bruto de los centros europeo y "
            f"americano. Cuando ese pronóstico decía {t['raw_p']}, el viento superó el límite el {t['raw_o']} de las veces. Cuando mi modelo "
            f"dice {t['own_p']}, ocurre el {t['own_o']}.\n"
            f"- **Aire donde duran las estelas.** Entrené el modelo con globos sonda y lo probé con {t['flights']} vuelos de línea que midieron la "
            f"humedad. Tiene un {t['iagos']} menos de error que usar la frecuencia habitual de la fecha, y entre un tramo con ese aire y otro sin "
            f"él acierta cuál es el {t['auc']} de las veces. Predice las condiciones, no las estelas.\n"
            f"- **Viento en las próximas seis horas.** Un {t['now_w']} menos de error que suponer que todo sigue como ahora, y un {t['daily']} menos "
            "que mi propio pronóstico diario.\n")
    return (
        f"- **Wind at Madrid and Málaga.** {t['md']} and {t['mg']} less error than the raw forecast of the European and American weather centres. "
        f"When that forecast said {t['raw_p']}, the wind crossed the limit {t['raw_o']} of the time. When my model says {t['own_p']}, it happens "
        f"{t['own_o']} of the time.\n"
        f"- **Air where contrails last.** I trained the model on weather balloons and tested it on {t['flights']} airliner flights that measured "
        f"humidity. It has {t['iagos']} less error than using the usual frequency for the date, and given one stretch with that air and one without, "
        f"it picks the right one {t['auc']} of the time. It forecasts the conditions, not the contrails.\n"
        f"- **Wind in the next six hours.** {t['now_w']} less error than assuming nothing changes, and {t['daily']} less than my own daily forecast.\n")


def overview_misses(d: dict, lang: str = "en") -> str:
    """README «What did not work»: the negative results, in plain words, with the figures behind them."""
    t, eu, f = _story_text(d, lang), _icing_europe(), _verification_facts(d)
    _sat_no_contribution()
    assert float(eu["m"]) < float(eu["p"])
    dec = partial(decimal_text, lang=lang)
    if lang == "es":
        return (
            f"- **Niebla fuera de Madrid.** Es tan rara que solo {t['fog_k']} de otros {t['fog_n']} aeropuertos tuvieron noches de niebla suficientes para juzgar el pronóstico.\n"
            f"- **Hielo en Europa.** Entrenado con informes de pilotos de EE. UU., mi modelo ordenó peor los casos europeos que un índice que ya publica NOAA (AUC {dec(eu['m'])} frente a {dec(eu['p'])}).\n"
            "- **Nubes por satélite.** Añadirlas al pronóstico de las próximas seis horas no aportó una mejora medible.\n"
            f"- **Falta el examen final.** Todo lo anterior usa datos pasados. Desde el {f['day0']} sello cada pronóstico diario antes de que llegue su hora; los de viento se puntúan después del {f['wind_end']} y los de niebla después del {f['fog_end']}.\n")
    return (
        f"- **Fog outside Madrid.** It is so rare that only {t['fog_k']} of {t['fog_n']} other airports had enough foggy nights to judge the forecast.\n"
        f"- **Icing in Europe.** Trained on US pilot reports, my model ranked European cases worse than an index NOAA already publishes (AUC {eu['m']} against {eu['p']}).\n"
        "- **Satellite clouds.** Adding them to the forecast of the next six hours gave no measurable improvement.\n"
        f"- **The final exam is still to come.** Everything above uses past data. Since {f['day0']} I seal each daily forecast before its hour arrives; wind is scored after {f['wind_end']} and fog after {f['fog_end']}.\n")


def overview_airports(d: dict, lang: str = "en") -> str:
    """README: the final model of each surface cell of the panel, per airport (perf_final.json, vs_raw.json)."""
    from awr.panel.site import AIRPORT_NAMES  # the names the panel shows, read, not copied

    es = lang == "es"
    pn = d["p7"]["panel"]
    perf, raw = pn["perf"]["cells"], pn["vs_raw"]["cells"]
    allw = lambda c: next(w for w in c["skill_by_window"] if w["window"] == "all")  # noqa: E731
    ev_word = (lambda n: "evento" if n == 1 else "eventos") if es else (lambda n: "event" if n == 1 else "events")
    rows, e6, raw_p2, outlier_name = [], [], [], ""
    default = {c["cell"]: c["default_arm"] for c in json.loads((RES7 / "panel" / "switch.json").read_text())["cells"]}
    sv = _p7_served(d, "wind")
    a0 = dict(zip(sv["icao"], sv["bss_A0"]))
    for icao, name in AIRPORT_NAMES.items():
        w = perf[f"{icao}|wind"]
        a = allw(w)
        wind = _ci2(a["bss_vs_c"]["est"], *a["bss_vs_c"]["ci"])
        r = raw[f"{icao}|wind"]["vs_raw"]
        vr = f"{r['pct_less_error']:.1f} % [{r['ci'][0]:.1f}, {r['ci'][1]:.1f}]"
        if raw[f"{icao}|wind"]["vs_raw"].get("source") == "phase_2":
            raw_p2.append(icao)
            vr += " ²"
        if icao == RAW_OUTLIER:
            outlier_name = name
            vr += " ⁴"
        f = perf.get(f"{icao}|fog")
        if f is None:
            fog = "sin pronóstico ³" if es else "not forecast ³"
        else:
            fa = allw(f)
            n_ev = fa["n_events"]
            if n_ev < PANEL_MIN_EVENTS:
                fog = (f"no evaluable ({n_ev} {ev_word(n_ev)})" if es else f"not evaluable ({n_ev} {ev_word(n_ev)})")
                if f["shown_arm"] == "C":
                    fog += "; se muestra la climatología" if es else "; climatology shown"
            else:
                fog = f"{_ci2(fa['bss_vs_c']['est'], *fa['bss_vs_c']['ci'])} ({n_ev} {ev_word(n_ev)})"
        mark = ""
        if str(w["source"]).endswith("_e6"):
            e6.append(icao)
            mark = " ¹"
        arm = default[f"{icao}|wind"]
        served = "B" if arm == "B" else f"{arm} (BSS {a0[icao]:+.2f})"
        rows.append(f"| {name} ({icao}){mark} | {wind} | {vr} | {fog} | {served} |")
    period = next(c["period"] for c in perf.values() if c.get("source") == "descriptive_post_test")
    raw_period = next(raw[f"{i}|wind"]["vs_raw"]["period"] for i in raw_p2)
    a, b = period.split(" to ")
    if es:
        head = ("| Aeropuerto | Viento: BSS frente a la climatología | Viento: menor Brier score que el conjunto en bruto "
                "| Niebla (visibilidad < 800 m, noche siguiente): BSS frente a la climatología | Viento: modelo con el que abre el panel |\n|---|---|---|---|---|\n")
        intro = (f"El modelo candidato B, celda a celda, del {a} al {b}. El panel no abre con él en todos los aeropuertos: la regla "
                 "sellada solo lo sirve donde el test cerrado lo demostró, y en los demás se mantiene el modelo anterior A0 (última "
                 "columna). Es descriptivo: se calculó después de "
                 "abrir el test cerrado y no es un contraste declarado de antemano; la verificación confirmatoria es la "
                 f"ventana prospectiva. Una celda con menos de {PANEL_MIN_EVENTS} eventos en el periodo dice «no evaluable».\n\n")
        notes = (f"¹ {' y '.join(e6)} no entraron en el test cerrado (solo prospectivos): sus cifras están fuera de la muestra "
                 f"del modelo, pero no a ciegas. ² Del test de la fase 2 ({raw_period}). ³ LEZL entrenó el modelo de niebla "
                 f"de la fase 3, así que no tiene pronóstico de niebla propio. ⁴ {outlier_name}: la cifra {RAW_OUTLIER_NOTE['es']}.\n")
    else:
        head = ("| Airport | Wind: BSS vs climatology | Wind: lower Brier score than the raw ensemble "
                "| Fog (visibility < 800 m, next night): BSS vs climatology | Wind: model the panel opens with |\n|---|---|---|---|---|\n")
        intro = (f"The candidate model B, cell by cell, {a} to {b}. The panel does not open with it everywhere: the sealed rule "
                 "serves it only where the closed test demonstrated it, and the previous model A0 stays at the others (last column). "
                 "Descriptive: computed after the closed test "
                 "was opened, not a contrast declared in advance; the confirmatory check is the prospective window. A cell "
                 f"with fewer than {PANEL_MIN_EVENTS} events in the period reads «not evaluable».\n\n")
        notes = (f"¹ {' and '.join(e6)} were not in the closed test (prospective only): their figures are out of sample for "
                 f"the model but not blind. ² From the phase-2 test ({raw_period}). ³ LEZL trained the phase-3 fog model, so "
                 f"it has no fog forecast of its own. ⁴ {outlier_name}: the figure {RAW_OUTLIER_NOTE['en']}.\n")
    return intro + head + "\n".join(rows) + "\n\n" + notes


# What «sealed» means here. The panel shows provisional scores to the author (deviation E-4, docs/panel.md section 7), so it is not «blind».
SEALED_NOT_BLIND = {
    "en": "Each forecast is sealed, with a receipt, before its observation exists. That is not the same as blind: the panel shows the author provisional scores.",
    "es": "Cada pronóstico se sella, con un recibo, antes de que exista su observación. Eso no es lo mismo que «a ciegas»: el panel enseña al autor puntuaciones provisionales."}


def _verification_facts(d: dict) -> dict:
    from awr import prospective_common as pc

    b = d["p7"]["summary"]["bootstrap"]
    perf = d["p7"]["panel"]["perf"]["cells"]
    a, z = next(c["period"] for c in perf.values() if c.get("source") == "descriptive_post_test").split(" to ")
    day0 = pd.Timestamp(json.loads((RES7 / "prospective_windows.json").read_text())["wind"]["day0"])
    years = d["p2"]["summary"]["configs_run"][d["p2"]["post"]["primary_config"]]
    slot = json.loads((REPO / "results" / "phase8" / "window_day0.json").read_text())["day0"]
    return {"day0_p8": f"{slot[:4]}-{slot[4:6]}-{slot[6:8]}", "block": b["block_days"], "a": a, "z": z, "day0": day0.date().isoformat(),
            "wind_end": (day0 + pd.Timedelta(days=pc.WINDOW_DAYS - 1)).date().isoformat(),
            "fog_end": pc.FOG_WINDOW_END.date().isoformat(), "y0": years[0], "y1": years[-1]}


def overview_verification_short(d: dict, lang: str = "en") -> str:
    """README «How it is verified»: seven lines and a link; the full design and the opening table are in docs/phases.md."""
    f = _verification_facts(d)
    link = f"docs/phases{'.es' if lang == 'es' else ''}.md"
    if lang == "es":
        return (
            "- **Qué es y qué no es esta evidencia.** El proyecto se construyó entre el 30 de noviembre y el 10 de diciembre de 2026, y las herramientas de IA escribieron la "
            "mayor parte del código. Los tests históricos son una verificación retrospectiva, con los modelos fijados antes de cada apertura de "
            "sus datos de test; no son un preregistro a ciegas. La evidencia más fuerte vendrá de las dos ventanas "
            f"prospectivas de abajo. {SEALED_NOT_BLIND['es']}\n"
            "- **Congelado antes de puntuar.** Cada modelo, su referencia y su regla de éxito se fijaron, con su SHA-256, "
            "antes de mirar el periodo de test, salvo en las fases 1 y 2. Los tests reabiertos se declaran, con su motivo.\n"
            f"- **Fuera de muestra, frente a referencias.** Madrid y Málaga: test walk-forward por años ({f['y0']}-{f['y1']}). "
            f"Los otros diez aeropuertos: un test cerrado del {f['a']} al {f['z']}, abierto una sola vez. Referencias: "
            "climatología walk-forward, persistencia, conjunto en bruto y modelo anterior.\n"
            f"- **Incertidumbre.** Bootstrap por bloques de {f['block']} días, corrección de Holm en los titulares del test "
            "cerrado; por debajo de la muestra mínima declarada, «n/r», sin p-valor.\n"
            f"- **Ventana prospectiva de la fase 7** (desde el {f['day0']}). Pasadas diarias de viento hasta el {f['wind_end']} y de "
            f"niebla hasta el {f['fog_end']}, cada una sellada con un recibo antes de que exista su observación. Los recibos están en "
            f"[`awr-receipts`]({RECEIPTS_URL}) (manifiestos diarios de viento y niebla con sellos RFC 3161 y recibos de push).\n"
            "- **Ventana prospectiva de la fase 8** (nowcasting de 0-6 h"
            f", desde el {f['day0_p8']}). Aún no ha dado resultados. "
            "Cada emisión se sella con un manifiesto antes de que exista su observación. Los recibos están en "
            "un repositorio aparte, `awr-receipts-nowcast` (preregistro, enmiendas A1-A4, protocolo TAF, sellos DigiCert/Sectigo y un "
            "manifiesto sellado por emisión), que sigue privado hasta que se puntúe la ventana porque guarda los METAR de esos días.\n"
            "- **Frente a los predictores.** Se captura cada hora el TAF oficial de los 12 aeropuertos; el protocolo de "
            "comparación se fijó antes de comparar nada.\n\n"
            f"El diseño completo y las veces que se abrió cada test: [`{link}`]({link}#cómo-se-verifica).\n")
    return (
        "- **What this evidence is, and is not.** The project was built between 30 November and 10 December 2026, and AI tools wrote most of the code. The "
        "historical tests are retrospective verification, with the models fixed before each opening of their test data; they "
        "are not a blind pre-registration. The strongest evidence will come from the two prospective windows below. "
        f"{SEALED_NOT_BLIND['en']}\n"
        "- **Frozen before scoring.** Each model, its reference and its success rule were fixed, with their SHA-256, before "
        "the test period was looked at, except in phases 1 and 2. Reopened tests are declared, with the reason.\n"
        f"- **Out of sample, against references.** Madrid and Málaga: walk-forward test by year ({f['y0']}-{f['y1']}). The "
        f"other ten airports: a closed test from {f['a']} to {f['z']}, opened once. References: walk-forward climatology, "
        "persistence, the raw ensemble and the previous model.\n"
        f"- **Uncertainty.** {f['block']}-day block bootstrap, Holm correction on the headlines of the closed test; below the "
        "declared minimum sample a cell is «n/r», with no p-value.\n"
        f"- **Phase 7 prospective window** (since {f['day0']}). Daily wind passes to {f['wind_end']} and fog passes to "
        f"{f['fog_end']}, each sealed with a receipt before its observation exists. Receipts are in "
        f"[`awr-receipts`]({RECEIPTS_URL}) (daily wind and fog manifests with RFC 3161 stamps and push receipts).\n"
        f"- **Phase 8 prospective window** (0-6 h nowcast, since {f['day0_p8']}). No results yet. "
        "Each issue is sealed with a manifest before its observation exists. Receipts are in a separate repository, `awr-receipts-nowcast` "
        "(pre-registration, amendments A1-A4, TAF protocol, DigiCert/Sectigo stamps and one sealed manifest per issue), private until "
        "the window is scored because it holds the METAR reports of those days.\n"
        "- **Against forecasters.** The official TAF of the 12 airports is captured every hour; the comparison protocol was "
        "fixed before any comparison.\n\n"
        f"The full design and the times each test was opened: [`{link}`]({link}#how-it-is-verified).\n")


def overview_verification(d: dict, lang: str = "en") -> str:
    """docs/phases.md «How it is verified»: the design, with the counts and dates read from the results."""
    import hashlib

    from awr import prospective_common as pc  # the window lengths and the hard floors are read from the code

    s7 = d["p7"]["summary"]
    b = s7["bootstrap"]
    opened = d["p7"]["opened"]["opened_utc"][:10]
    perf = d["p7"]["panel"]["perf"]["cells"]
    period = next(c["period"] for c in perf.values() if c.get("source") == "descriptive_post_test")
    a, z = period.split(" to ")
    win = json.loads((RES7 / "prospective_windows.json").read_text())
    day0 = pd.Timestamp(win["wind"]["day0"])
    assert win["fog"]["day0"] == win["wind"]["day0"]
    wind_end = (day0 + pd.Timedelta(days=pc.WINDOW_DAYS - 1)).date().isoformat()
    fog_end, fog_open = pc.FOG_WINDOW_END.date().isoformat(), pc.FOG_OPEN_NOT_BEFORE.date().isoformat()
    years = d["p2"]["summary"]["configs_run"][d["p2"]["post"]["primary_config"]]
    sha = hashlib.sha256(TAF_PROTOCOL.read_bytes()).hexdigest()
    if lang == "es":
        return (
            "- **Qué es y qué no es esta evidencia.** El proyecto se construyó entre el 30 de noviembre y el 10 de diciembre de 2026, y las herramientas de IA escribieron la "
            "mayor parte del código. Los tests históricos son una verificación retrospectiva, con los modelos fijados antes de cada apertura de "
            "sus datos de test; no son un preregistro a ciegas. La evidencia más fuerte vendrá de la ventana "
            f"prospectiva que empezó el {day0.date().isoformat()}. {SEALED_NOT_BLIND['es']}\n"
            "- **Congelado antes de puntuar.** Cada modelo, su referencia y su regla de éxito se fijaron, con su SHA-256, "
            "antes de mirar el periodo de test, salvo en las fases 1 y 2 (tests walk-forward sin reserva sellada ni "
            "registro de aperturas). No todos los tests se abrieron una sola vez: cuando una revisión obligó a "
            "reabrir uno, se dice, con el motivo y con los resultados de cada apertura (tabla de abajo y "
            "[`docs/phases.es.md`](docs/phases.es.md)).\n"
            f"- **Fuera de muestra.** Madrid y Málaga: test walk-forward por años ({years[0]}-{years[-1]}). Los otros diez "
            f"aeropuertos: un test cerrado del {a} al {z}, en custodia hasta abrirse una sola vez ({opened}).\n"
            "- **Referencias que hay que batir.** Climatología walk-forward (construida solo con el pasado), persistencia, "
            "el conjunto en bruto y el modelo anterior.\n"
            f"- **Incertidumbre.** Bootstrap por bloques de {b['block_days']} días ({nf(b['n_boot'], 'es')} remuestreos), "
            f"con bloques de {b['block_days_sensitivity']} días como sensibilidad; corrección de Holm en los cuatro titulares "
            "del test cerrado.\n"
            "- **Muestra mínima.** Una celda por debajo de la muestra mínima declarada sale como «n/r», sin p-valor; en el "
            f"panel, una celda con menos de {PANEL_MIN_EVENTS} eventos dice «no evaluable», no «sin habilidad».\n"
            f"- **Ventana prospectiva** (en marcha desde el {day0.date().isoformat()}). Viento: {pc.WINDOW_WEEKS} semanas, hasta "
            f"el {wind_end}. Niebla: hasta el {fog_end}, con una sola apertura, no antes del {fog_open}. Cada pasada diaria "
            "se sella con un recibo antes de que exista su observación ([cómo](docs/phases.es.md#fase-7-pasadas-selladas-y-recibos)).\n"
            "- **Frente a los predictores.** Se captura cada hora el TAF oficial de los 12 aeropuertos. El protocolo de "
            "comparación se fijó antes de comparar nada ([`docs/taf_comparison_protocol.md`](docs/taf_comparison_protocol.md), "
            f"SHA-256 `{sha[:16]}…`); la comparación se abre en 2027.\n\n" + overview_openings(d, lang))
    return (
        "- **What this evidence is, and is not.** The project was built between 30 November and 10 December 2026, and AI tools wrote most of the code. The "
        "historical tests are retrospective verification, with the models fixed before each opening of their test data; they "
        "are not a blind pre-registration. The strongest evidence will come from the prospective window that started on "
        f"{day0.date().isoformat()}. {SEALED_NOT_BLIND['en']}\n"
        "- **Frozen before scoring.** Each model, its reference and its success rule were fixed, with their SHA-256, before "
        "the test period was looked at, except in phases 1 and 2 (walk-forward tests with no sealed holdout and no "
        "opening registry). Not every test was opened only once: where a review forced a reopening, this is "
        "stated with the reason and the result of each opening (table below and [`docs/phases.md`](docs/phases.md)).\n"
        f"- **Out of sample.** Madrid and Málaga: walk-forward test by year ({years[0]}-{years[-1]}). The other ten airports: a "
        f"closed test from {a} to {z}, held in custody and opened once ({opened}).\n"
        "- **References to beat.** Walk-forward climatology (built from the past only), persistence, the raw ensemble and "
        "the previous model.\n"
        f"- **Uncertainty.** {b['block_days']}-day block bootstrap ({nf(b['n_boot'])} resamples), with "
        f"{b['block_days_sensitivity']}-day blocks as a sensitivity; Holm correction on the four headlines of the closed test.\n"
        "- **Minimum sample.** A cell below the declared minimum sample is reported as «n/r», with no p-value; on the panel, "
        f"a cell with fewer than {PANEL_MIN_EVENTS} events reads «not evaluable», not «no skill».\n"
        f"- **Prospective window** (running since {day0.date().isoformat()}). Wind: {pc.WINDOW_WEEKS} weeks, to {wind_end}. Fog: to "
        f"{fog_end}, opened once, not before {fog_open}. Each daily pass is sealed with a receipt before its observation "
        "exists ([how](docs/phases.md#phase-7-sealed-passes-and-receipts)).\n"
        "- **Against forecasters.** The official TAF of the 12 airports is captured every hour. The comparison protocol was "
        "fixed before any comparison ([`docs/taf_comparison_protocol.md`](docs/taf_comparison_protocol.md), SHA-256 "
        f"`{sha[:16]}…`); the comparison opens in 2027.\n\n" + overview_openings(d, lang))


def overview_openings(d: dict, lang: str = "en") -> str:
    """How many times each test was opened, from the opening registries (never «once» across the board)."""
    es = lang == "es"
    times = ({1: "una vez", 2: "dos veces", 3: "tres veces"} if es else {1: "once", 2: "twice", 3: "three times"})
    tw = lambda n: times.get(n, str(n))  # noqa: E731
    o3 = d["p3"]["opened"]
    n3 = len(o3["recoveries"]) + 1 if isinstance(o3, dict) else len(o3)
    n4, n5 = len(d["p4"]["opened"]["runs"]), len(d["p5"]["opened"]["runs"])
    o6, o6b = d["p6"]["opened"], d["p6"]["iagos"]["opened"]
    n6 = sum(1 for o in o6 if "kind" not in o)
    r6 = sum(1 for o in o6 if str(o.get("kind", "")).startswith("reference-rescore"))
    n6b = sum(1 for o in o6b if "kind" not in o)
    r6b = sum(1 for o in o6b if str(o.get("kind", "")).startswith("rescore"))
    n7 = 1 if d["p7"]["opened"]["status"] == "completed" else 0
    n7a = len(d["p7"]["annulled"])
    if es:
        num = {1: "una", 2: "dos", 3: "tres"}
        rs = lambda n, one, many: f", más {num.get(n, str(n))} {one if n == 1 else many}" if n else ""  # noqa: E731
        rows = [
            ("Fase 1: viento, Madrid y Málaga", "test walk-forward sin reserva sellada; sin registro de aperturas",
             "Resultado principal declarado de antemano; una errata volvió a puntuar la referencia de persistencia, sin "
             "cambiar ningún modelo."),
            ("Fase 2: post-procesado del viento", "test walk-forward sin reserva sellada; sin registro de aperturas",
             "Protocolo congelado con datos de desarrollo solo GEFS antes de terminar la extracción de IFS."),
            ("Fase 3: niebla en Madrid", tw(n3),
             "Mientras se escribía el diseño se vieron recuentos agregados de sucesos de las temporadas de test (no la "
             "habilidad)."),
            ("Fase 4: engelamiento", tw(n4), "La revisión halló una fuga en la frontera entrenamiento/validación; los números "
             "principales son idénticos en las dos pasadas."),
            ("Fase 5: turbulencia en aire claro", tw(n5), "La revisión halló problemas de protocolo; el resultado principal "
             "coincide hasta el tercer decimal."),
            ("Fase 6, paso 1: estelas (sondeos)", tw(n6) + rs(r6, "re-puntuación de la persistencia", "re-puntuaciones de la persistencia"),
             "La revisión halló defectos de protocolo; el resultado principal coincide hasta el tercer decimal."),
            ("Fase 6, paso 2: estelas (IAGOS)", tw(n6b) + rs(r6b, "re-puntuación solo de tablas", "re-puntuaciones solo de tablas"),
             "La primera pasada no es válida (un error de fuga); el modelo del paso 1 siguió congelado."),
            ("Fase 7: test cerrado de los diez aeropuertos", tw(n7),
             f"{'Un intento anterior se anuló' if n7a == 1 else str(n7a) + ' intentos anteriores se anularon'} antes del "
             "sellado, sin leer ninguna etiqueta."),
            ("Ventana prospectiva", "todavía no se ha abierto", "Pasadas selladas a diario; se abre al cerrar la ventana."),
        ]
        head = "| Evaluación | Veces que se abrió el test | Nota |\n|---|---|---|\n"
    else:
        num = {1: "one", 2: "two", 3: "three"}
        rs = lambda n, one, many: f", plus {num.get(n, str(n))} {one if n == 1 else many}" if n else ""  # noqa: E731
        rows = [
            ("Phase 1: wind, Madrid and Málaga", "walk-forward test with no sealed holdout; no opening registry",
             "Primary result declared in advance; an erratum later re-scored the persistence reference, with no model "
             "changed."),
            ("Phase 2: wind post-processing", "walk-forward test with no sealed holdout; no opening registry",
             "Protocol frozen on GEFS-only development data before the IFS extraction finished."),
            ("Phase 3: fog at Madrid", tw(n3),
             "Aggregate event counts of the test seasons (not skill) were seen while the design was written."),
            ("Phase 4: icing", tw(n4), "Review found a train/validation boundary leak; the primary numbers are identical in "
             "both runs."),
            ("Phase 5: clear-air turbulence", tw(n5), "Review found protocol problems; the headline agrees to the third "
             "decimal."),
            ("Phase 6 step 1: contrails (soundings)", tw(n6) + rs(r6, "re-score of persistence", "re-scores of persistence"),
             "Review found protocol defects; the primary result agrees to the third decimal."),
            ("Phase 6 step 2: contrails (IAGOS)", tw(n6b) + rs(r6b, "tables-only re-score", "tables-only re-scores"),
             "Run 1 is invalid (a leakage bug); the step-1 model stayed frozen."),
            ("Phase 7: closed test of the ten airports", tw(n7),
             f"{'One earlier attempt was' if n7a == 1 else str(n7a) + ' earlier attempts were'} annulled before the seal, "
             "with no label read."),
            ("Prospective window", "not opened yet", "Passes sealed daily; opened when the window closes."),
        ]
        head = "| Evaluation | Times the test was opened | Note |\n|---|---|---|\n"
    return head + "".join(f"| {a} | {b} | {c} |\n" for a, b, c in rows)


# GitHub Pages demo (.github/workflows/pages.yml, content docs/site/: the landing page, and the panel from scripts/export_pages_demo.py). PAGES_LIVE is True: the
# README links the demo from the start; the link works once the repository is public, Pages is enabled and the workflow has run.
PAGES_URL = "https://francisco-hma.github.io/aviation-weather-risk/"
PANEL_URL = PAGES_URL + "panel/index.html"
DAILY_URL = PAGES_URL + "live/index.html"  # the daily copy (scripts/publish_live_panel.py, branch ``live``)
PAGES_LIVE = True
DEMO_URL: str | None = PAGES_URL if PAGES_LIVE else None


GITHUB_REPO = "francisco-hma/aviation-weather-risk"
GITHUB_PROFILE = "https://github.com/francisco-hma"
LINKEDIN_URL = "https://www.linkedin.com/in/francisco-heras-martinez-amo"  # set to the profile address and the «About the author» contact line gains its link; nothing shows until then
RECEIPTS_URL = "https://github.com/francisco-hma/awr-receipts"
HAZARDS = ("wind", "fog", "icing", "turbulence", "contrails")


def overview_badges(d: dict, lang: str = "en") -> str:
    """Static shields.io badges, each a fact checkable in the repository: Python, licence, CI workflow."""
    import tomllib

    meta = tomllib.loads((REPO / "pyproject.toml").read_text())["project"]
    py = meta["requires-python"].lstrip(">=")
    lic = meta["license"]["text"]
    assert (REPO / "LICENSE").read_text().startswith(f"{lic} License"), "the LICENSE file is not the declared licence"
    ci = f"https://github.com/{GITHUB_REPO}/actions/workflows/ci.yml"
    assert (REPO / ".github" / "workflows" / "ci.yml").is_file()
    es = lang == "es"
    license_label = "Licencia" if es else "License"
    sh = "https://img.shields.io/badge/"
    return (f"![Python {py}]({sh}python-{py}-3776ab) ![{license_label} {lic}]({sh}{license_label.lower()}-{lic}-green) "
            f"[![CI]({ci}/badge.svg)]({ci})\n")


def overview_contact(lang: str = "en") -> str:
    """README author line, under the panel animation. The LinkedIn link appears only once LINKEDIN_URL is set."""
    links = [f"[GitHub]({GITHUB_PROFILE})"] + ([f"[LinkedIn]({LINKEDIN_URL})"] if LINKEDIN_URL else [])
    who = ("Francisco Heras Martínez-Amo, estudiante de Ingeniería Aeroespacial en la UPM (Madrid)" if lang == "es"
           else "Francisco Heras Martínez-Amo, Aerospace Engineering student at UPM (Madrid)")
    return who + " · " + " · ".join(links) + "\n"


def overview_demo(lang: str = "en", live: bool | None = None) -> str:
    """README link line: the real links only when ``PAGES_LIVE`` (or ``live``) says the Pages site exists."""
    if PAGES_LIVE if live is None else live:
        return (f"### [Ver la página del proyecto]({PAGES_URL}) · [Último pronóstico]({DAILY_URL}) · [Ejemplo de un día de viento]({PANEL_URL})\n" if lang == "es"
                else f"### [See the project page]({PAGES_URL}) · [Latest forecast]({DAILY_URL}) · [Example of a windy day]({PANEL_URL})\n")
    return "### La página del proyecto llegará cuando el repositorio sea público\n" if lang == "es" else "### Project page: coming when the repository is made public\n"


# The papers behind the techniques the code and docs actually use (each checked against Crossref or, for Holm 1979,
# its JSTOR record). (authors, year, title, journal, volume(issue), pages, DOI or None, use)
REFERENCES = (
    ("verification", "Brier, G. W.", 1950, "Verification of forecasts expressed in terms of probability",
     "Monthly Weather Review", "78(1)", "1-3", "10.1175/1520-0493(1950)078<0001:VOFEIT>2.0.CO;2",
     {"en": "Brier score", "es": "puntuación de Brier"}),
    ("verification", "Gneiting, T. and Raftery, A. E.", 2007, "Strictly proper scoring rules, prediction, and estimation",
     "Journal of the American Statistical Association", "102(477)", "359-378", "10.1198/016214506000001437",
     {"en": "proper scores, CRPS", "es": "puntuaciones propias, CRPS"}),
    ("verification", "Richardson, D. S.", 2000, "Skill and relative economic value of the ECMWF ensemble prediction system",
     "Quarterly Journal of the Royal Meteorological Society", "126(563)", "649-667", "10.1002/qj.49712656313",
     {"en": "economic value", "es": "valor económico"}),
    ("verification", "Dimitriadis, T., Gneiting, T. and Jordan, A. I.", 2021,
     "Stable reliability diagrams for probabilistic classifiers", "Proceedings of the National Academy of Sciences",
     "118(8)", "e2016191118", "10.1073/pnas.2016191118", {"en": "reliability diagrams", "es": "diagramas de fiabilidad"}),
    ("verification", "Wilson, E. B.", 1927, "Probable inference, the law of succession, and statistical inference",
     "Journal of the American Statistical Association", "22(158)", "209-212", "10.1080/01621459.1927.10502953",
     {"en": "intervals of the calibration curves", "es": "intervalos de las curvas de calibración"}),
    ("verification", "Carlstein, E.", 1986,
     "The use of subseries values for estimating the variance of a general statistic from a stationary sequence",
     "The Annals of Statistics", "14(3)", "1171-1179", "10.1214/aos/1176350057",
     {"en": "non-overlapping block resampling", "es": "remuestreo por bloques no solapados"}),
    ("verification", "Künsch, H. R.", 1989, "The jackknife and the bootstrap for general stationary observations",
     "The Annals of Statistics", "17(3)", "1217-1241", "10.1214/aos/1176347265",
     {"en": "block bootstrap", "es": "bootstrap por bloques"}),
    ("verification", "Diebold, F. X. and Mariano, R. S.", 1995, "Comparing predictive accuracy",
     "Journal of Business & Economic Statistics", "13(3)", "253-263", "10.1080/07350015.1995.10524599",
     {"en": "secondary comparisons", "es": "comparaciones secundarias"}),
    ("verification", "Holm, S.", 1979, "A simple sequentially rejective multiple test procedure",
     "Scandinavian Journal of Statistics", "6(2)", "65-70", None,
     {"en": "Holm correction", "es": "corrección de Holm"}),
    ("verification", "Benjamini, Y. and Hochberg, Y.", 1995,
     "Controlling the false discovery rate: a practical and powerful approach to multiple testing",
     "Journal of the Royal Statistical Society: Series B", "57(1)", "289-300", "10.1111/j.2517-6161.1995.tb02031.x",
     {"en": "false discovery rate", "es": "tasa de falsos descubrimientos"}),
    ("postprocessing", "Gneiting, T., Raftery, A. E., Westveld, A. H. and Goldman, T.", 2005,
     "Calibrated probabilistic forecasting using ensemble model output statistics and minimum CRPS estimation",
     "Monthly Weather Review", "133(5)", "1098-1118", "10.1175/MWR2904.1", {"en": "EMOS", "es": "EMOS"}),
    ("postprocessing", "Thorarinsdottir, T. L. and Gneiting, T.", 2010,
     "Probabilistic forecasts of wind speed: ensemble model output statistics by using heteroscedastic censored "
     "regression", "Journal of the Royal Statistical Society: Series A", "173(2)", "371-388",
     "10.1111/j.1467-985X.2009.00616.x", {"en": "truncated-normal EMOS for wind", "es": "EMOS normal truncada para el viento"}),
    ("postprocessing", "Rasp, S. and Lerch, S.", 2018, "Neural networks for postprocessing ensemble weather forecasts",
     "Monthly Weather Review", "146(11)", "3885-3900", "10.1175/MWR-D-18-0187.1",
     {"en": "distributional network", "es": "red distribucional"}),
    ("physics", "Schumann, U.", 1996, "On conditions for contrail formation from aircraft exhausts",
     "Meteorologische Zeitschrift", "5(1)", "4-23", "10.1127/metz/5/1996/4",
     {"en": "Schmidt-Appleman criterion, ice supersaturation", "es": "criterio de Schmidt-Appleman, sobresaturación de hielo"}),
    ("physics", "Murphy, D. M. and Koop, T.", 2005,
     "Review of the vapour pressures of ice and supercooled water for atmospheric applications",
     "Quarterly Journal of the Royal Meteorological Society", "131(608)", "1539-1565", "10.1256/qj.04.94",
     {"en": "saturation vapour pressure", "es": "presión de vapor de saturación"}),
    ("physics", "Sharman, R., Tebaldi, C., Wiener, G. and Wolff, J.", 2006,
     "An integrated approach to mid- and upper-level turbulence forecasting", "Weather and Forecasting", "21(3)", "268-287",
     "10.1175/WAF924.1", {"en": "turbulence indices (Ellrod, Brown, Dutton as given in its appendix), GTG",
                          "es": "índices de turbulencia (Ellrod, Brown, Dutton según su apéndice), GTG"}),
    ("physics", "Kim, S.-H., Chun, H.-Y., Kim, J.-H., Sharman, R. D. and Strahan, M.", 2020,
     "Retrieval of eddy dissipation rate from derived equivalent vertical gust included in Aircraft Meteorological Data "
     "Relay (AMDAR)", "Atmospheric Measurement Techniques", "13(3)", "1373-1385", "10.5194/amt-13-1373-2020",
     {"en": "lognormal mapping of indices to EDR", "es": "conversión lognormal de índices a EDR"}),
    ("physics", "Schultz, P. and Politovich, M. K.", 1992,
     "Toward the improvement of aircraft-icing forecasts for the continental United States", "Weather and Forecasting",
     "7(3)", "491-500", "10.1175/1520-0434(1992)007<0491:TTIOAI>2.0.CO;2",
     {"en": "icing thresholds (read through a secondary source)", "es": "umbrales de engelamiento (leídos en una fuente "
      "secundaria)"}),
    ("physics", "Teoh, R., Schumann, U., Majumdar, A. and Stettler, M. E. J.", 2020,
     "Mitigating the climate forcing of aircraft contrails by small-scale diversions and technology adoption",
     "Environmental Science & Technology", "54(5)", "2941-2950", "10.1021/acs.est.9b05608",
     {"en": "literature context on contrail mitigation; its figures are not reproduced here",
      "es": "contexto de la literatura sobre mitigación de estelas; sus cifras no se reproducen aquí"}),
)
REF_GROUPS = {"en": {"verification": "Verification and statistics", "postprocessing": "Post-processing",
                     "physics": "Physics of the hazards"},
              "es": {"verification": "Verificación y estadística", "postprocessing": "Post-procesado",
                     "physics": "Física de los peligros"}}


def overview_references(lang: str = "en") -> str:
    out = []
    for g, title in REF_GROUPS[lang].items():
        out.append(f"**{title}**\n")
        for grp, au, yr, ti, jo, vol, pages, doi, use in REFERENCES:
            if grp != g:
                continue
            link = f" <https://doi.org/{doi}>" if doi else ""
            out.append(f"- {au} ({yr}). {ti}. *{jo}*, {vol}, {pages}.{link} ({use[lang]})")
        out.append("")
    return "\n".join(out)


OVERVIEW_PANEL = {
    "en": {
        "intro": ("A static web page, rebuilt every day after the forecast capture and opened from disk with no server. It "
                  "shows the {n} airports and the hazards aloft over Spain for the next 72 hours, in English or Spanish. Each "
                  "forecast carries a seal that says what its own test showed (for example «demonstrated» or «not "
                  "evaluable»)."),
        "head": "| Screen | What it shows |\n|---|---|\n",
        "rows": (("Summary", "The airports with a warning, each with its 72-hour curve, beside a map of Spain with the cruise layers (the "
                  "animation at the top of the README)."),
                 ("Airport", "The answer in one sentence, the AIP runways on the PNOA orthophoto with the wind across them, and the "
                  "probability hour by hour."),
                 ("Flight", "Icing, turbulence and contrails between two airports, seen from the side with the terrain, or on a map by flight level."),
                 ("Does it work?", "Whether the percentages come true, a day it got right and a false alarm, and the whole protocol."),
                 ("Local panel only", "The next 6 hours, past forecasts against the METAR, and the provisional score of the prospective window.")),
    },
    "es": {
        "intro": ("Una página web estática que se regenera cada día tras capturar el pronóstico y se abre desde disco, sin "
                  "servidor. Muestra los {n} aeropuertos y los peligros en altura sobre España para las próximas 72 horas, en "
                  "inglés o en español. Cada pronóstico lleva un sello que dice qué mostró su propio test (por ejemplo "
                  "«demostrado» o «no evaluable»)."),
        "head": "| Pantalla | Qué muestra |\n|---|---|\n",
        "rows": (("Resumen", "Los aeropuertos con aviso, cada uno con su curva de 72 horas, junto a un mapa de España con las capas en crucero "
                  "(la animación de arriba del README)."),
                 ("Aeropuerto", "La respuesta en una frase, las pistas del AIP sobre la ortofoto PNOA con el viento cruzado, y la "
                  "probabilidad hora a hora."),
                 ("Vuelo", "Engelamiento, turbulencia y estelas entre dos aeropuertos, visto de lado con el terreno, o en un mapa por nivel de vuelo."),
                 ("¿Acierta?", "Si los porcentajes se cumplen, un día que acertó y una falsa alarma, y todo el protocolo."),
                 ("Solo en el panel local", "Las próximas 6 horas, los pronósticos pasados frente al METAR y el marcador provisional de la ventana prospectiva.")),
    },
}


def overview_panel(d: dict, lang: str = "en") -> str:
    """docs/phases.md «The panel»: what each screen shows. The screenshots, colours and build command are in «Phase 7: the
    72-hour panel» below; the summary screen is the animation at the top of the README."""
    t = OVERVIEW_PANEL[lang]
    n = len({c["scope"] for c in d["p7"]["panel"]["cells"]["cells"]})
    rows = "".join(f"| **{a}** | {b} |\n" for a, b in t["rows"])
    return t["intro"].format(n=n) + "\n\n" + t["head"] + rows


NOWCAST_DEVIATIONS = "docs/nowcast.md#51-deviations-from-the-written-plan"  # the heading «5.1 Deviations from the written plan»


def overview_limitations(d: dict, lang: str = "en", short: bool = False) -> str:
    """«Limitations»: what the results do not show, with the figures that make each point. ``short`` (the README): the
    first sentence of six of the bullets, in the same order; the full list lives in docs/phases.md."""
    full = _limitations_full(d, lang, decimal_lang=lang if short else "en")
    if not short:
        return full
    bullets = full.split("\n- ")
    bullets[0] = bullets[0][2:]  # the leading "- "
    keep = (0, 1, 2, 4, 5, 8, 10)  # US-only aloft, not all calibrated, descriptive figures, fog is rare, Canary wind, model upgrades, phase 8 deviations
    out = []
    for i in keep:
        b = bullets[i].strip()
        title_end = b.index("**", 2) + 2
        # Skip the internal stop in «EE. UU.» when looking for the first sentence after the title.
        m = re.search(r"\.(?=\s|$)(?!\s+UU\.)", b[title_end:])
        out.append("- " + (b if m is None else b[:title_end + m.end()]))
    more = ("Todas las limitaciones, con sus cifras: [`docs/phases.es.md`](docs/phases.es.md#limitaciones-completas)."
            if lang == "es" else "Every limitation, with its figures: [`docs/phases.md`](docs/phases.md#limitations-in-full).")
    return "\n".join(out) + "\n\n" + more + "\n"


def _icing_europe() -> dict[str, str]:
    """AUC of the frozen icing model (L2) and of the raw GEFS index (P) on the IAGOS layers over Western Europe."""
    m = pd.read_csv(RES4 / "iagos" / "metrics.csv")
    m = m[(m["event"] == "sat") & (m["subset"] == "all") & m["stratum_var"].isna()].set_index("level")["auc"]
    return {"m": f"{float(m['L2']):.3f}", "p": f"{float(m['P']):.3f}"}


def _limitations_full(d: dict, lang: str = "en", *, decimal_lang: str = "en") -> str:
    es = lang == "es"
    eu = _icing_europe()
    s4, s5 = d["p4"]["summary"], d["p5"]["summary"]
    i_n = nf(int(_iagos_row(d, "primary: all years", "L1")["n"]), lang)
    e0 = _p6_row(d, "E0")
    e0_c = _bss(e0["bss_C"], e0["bss_C_lo"], e0["bss_C_hi"])
    p3 = d["p3"]["summary"]["primary"]
    mg = _p3_bss(_p3_row(d, "LEMG lvp all-year", "L1"))
    fog_k = _p7_of(d["p7"]["summary"]["reportable"]["fog"], lang)
    pn = d["p7"]["panel"]
    perf = pn["perf"]["cells"]
    allw = lambda c: next(w for w in c["skill_by_window"] if w["window"] == "all")  # noqa: E731
    wc = [c for c in perf.values() if c["risk"] in ("wind", "fog")]
    n_ne = sum(1 for c in wc if allw(c)["n_events"] < PANEL_MIN_EVENTS)
    g = allw(perf["GCLP|fog"])
    drag = _p7_drag(d)
    sep = " y " if es else " and "
    bss = ", ".join(f"{icao} {decimal_text(f'{score:+.2f}', decimal_lang)}" for icao, score in drag["bss"].items())
    bc = {i: READING[lang][str(_p7_pair(d, "wind", i, "B-C")["verdict"])] for i in drag["icaos"]}
    assert len(set(bc.values())) == 1, "the Canary wind sentence assumes one reading for both airports"
    gap = d["p2"]["post"]["ifs_gust_gap"][0]
    cy = _ifs_cycles()
    c48 = cy[0]
    s7 = {k: _p7_row(d, f"S7.wind.{k}_{cy[2]['date']}.B-A0") for k in ("before", "from")}
    s7f = {k: _p7_est(r, 2) for k, r in s7.items()}
    def cyc_list(on: str, and_: str) -> str:
        parts = [f"{c['cycle']} {on} {c['date']}" + (f" (ENS {c['res'][0]} → {c['res'][1]} km)" if c["res"] else "") for c in cy]
        return ", ".join(parts[:-1]) + f" {and_} " + parts[-1]
    if es:
        return (
            f"- **Engelamiento y turbulencia solo se verifican en los EE. UU. contiguos**, con reportes de piloto "
            f"({nf(s4['n_cases'], lang)} y {nf(int(s5['n_cases']), lang)} reportes). Los mapas sobre España usan los mismos "
            f"modelos sin habilidad verificada allí. En Europa occidental, frente a la humedad medida por aviones IAGOS, el modelo de engelamiento fue peor que el índice del GEFS en bruto: "
            f"AUC {eu['m']} frente a {eu['p']} ([`docs/icing_europe.md`](docs/icing_europe.md)). Los PIREP son subjetivos y siguen al tráfico: solo se afirma habilidad de "
            "ordenación (AUC).\n"
            "- **No todo es una probabilidad calibrada.** Engelamiento y turbulencia son puntuaciones de riesgo experimentales "
            "(solo AUC, solo PIREP de EE. UU.); las estelas son condiciones favorables a la persistencia (aire sobresaturado "
            "de hielo), no estelas pronosticadas.\n"
            "- **Cifras descriptivas.** La tabla por aeropuerto y la comparación con el conjunto en bruto se calcularon después de "
            "abrir el test cerrado, o sobre el test walk-forward de la fase 2 sin reserva sellada: son resultados descriptivos "
            "retrospectivos, no confirmatorios; la verificación confirmatoria es la ventana prospectiva.\n"
            "- **Estelas: la verdad es la humedad, no las estelas.** Una estación de radiosondeo (Madrid) y "
            f"{i_n} tramos IAGOS. El GEFS en bruto es peor que la climatología (BSS {e0_c}): toda la habilidad sale de la "
            "calibración. La exposición del tráfico de la fase 6 es modelada, no observada.\n"
            f"- **La niebla es rara.** El test de Madrid tuvo {p3['n_events']} noches con LVP en {nf(p3['n'], lang)}; en los "
            f"aeropuertos nuevos solo {fog_k} son reportables; {n_ne} de las {len(wc)} celdas del panel dicen «no evaluable», "
            f"entre ellas Gran Canaria (GCLP), con {g['n_events']} noches de niebla en {nf(g['n_cases'], lang)}, que muestra "
            f"la climatología. Málaga no tiene habilidad en niebla (BSS {mg}).\n"
            f"- **Viento en Canarias.** El método de la fase 1 falla con el alisio (BSS frente a la climatología: {bss}). El "
            "modelo final lo hace mucho mejor (tabla de arriba), pero su mejora sobre la climatología no está "
            f"{next(iter(bc.values())).replace('no ', '', 1)} en {sep.join(drag['icaos'])}.\n"
            "- **Tests reabiertos.** Los de engelamiento, turbulencia y estelas se reabrieron tras revisiones (tabla de "
            "«Cómo se verifica»): son pasadas corregidas, no conjuntos de reserva nuevos.\n"
            f"- **Viento dependiente de la ráfaga IFS.** El archivo IFS ENS no tiene ráfaga en las pasadas del "
            f"{gap['first_run']} al {gap['last_run']}; esos casos no entran.\n"
            f"- **Cambios del modelo durante el periodo.** El IFS ENS cambió de ciclo tres veces: {cyc_list('el', 'y')}, así que la relación entre "
            "pronóstico y observación puede no ser estacionaria; el walk-forward lo mitiga reajustando cada año solo con los años "
            "anteriores, de modo que sigue un cambio con un retraso de hasta un año. Los modelos congelados del test cerrado "
            f"(entrenados antes de 2025) nunca vieron {cy[2]['cycle']}: en ese test la ganancia de viento B - A0 fue "
            f"{s7f['before']} antes de {cy[2]['cycle']} y {s7f['from']} después, un corte descriptivo que además cambia de "
            f"estación, así que no se atribuye solo al ciclo. En Madrid, reajustar la niebla solo con las temporadas posteriores a "
            f"{c48['cycle']} no mejoró nada ([`docs/fog.md`](docs/fog.md)).\n"
            "- **Límites del panel.** En altura solo cubre de 24 a 48 h; el viento en altura empieza en FL240; el marcador es "
            "provisional, no confirmatorio.\n"
            f"- **Desviaciones de la fase 8.** El ensayo operativo de 24 h se descartó y el criterio del satélite se leyó con "
            f"24 emisiones en vez de 48, y no se hizo la comparación de 48 ranuras archivo-directo: [`docs/nowcast.md`]({NOWCAST_DEVIATIONS}).\n")
    return (
        f"- **Icing and turbulence are verified only over the contiguous US**, with pilot reports "
        f"({nf(s4['n_cases'])} and {nf(int(s5['n_cases']))} reports). The maps over Spain use the same models with no "
        f"verified skill there. Over Western Europe, against humidity measured by IAGOS airliners, the icing model did worse than the raw GEFS index: "
        f"AUC {eu['m']} against {eu['p']} ([`docs/icing_europe.md`](docs/icing_europe.md)). PIREPs are subjective and follow traffic: only ranking skill (AUC) is claimed.\n"
        "- **Not every output is a calibrated probability.** Icing and turbulence are experimental risk scores (AUC only, "
        "US PIREPs only); contrails are conditions favourable to persistence (ice-supersaturated air), not forecast contrails.\n"
        "- **Descriptive figures.** The per-airport table and the comparison with the raw ensemble were computed after the "
        "closed test was opened, or on the phase-2 walk-forward test with no sealed holdout: they are descriptive retrospective "
        "results, not confirmatory ones; the prospective window is.\n"
        f"- **Contrails: the truth is humidity, not contrails.** One radiosonde station (Madrid) and {i_n} IAGOS segments. "
        f"The raw GEFS is worse than climatology (BSS {e0_c}): all the skill comes from calibration. The traffic exposure "
        "of phase 6 is modelled, not observed.\n"
        f"- **Fog is rare.** Madrid's test had {p3['n_events']} nights with LVP in {nf(p3['n'])}; at the new airports only "
        f"{fog_k} are reportable; {n_ne} of the {len(wc)} panel cells read «not evaluable», among them Gran Canaria (GCLP), "
        f"with {g['n_events']} fog nights in {nf(g['n_cases'])}, which shows climatology. Málaga has no fog skill "
        f"(BSS {mg}).\n"
        f"- **Canary Islands wind.** The phase-1 method fails under the trade wind (BSS vs climatology: {bss}). The final "
        f"model does much better (table above), but its gain over climatology is {next(iter(bc.values()))} at "
        f"{sep.join(drag['icaos'])}.\n"
        "- **Reopened tests.** The icing, turbulence and contrail tests were reopened after reviews (table under «How it is "
        "verified»): the reruns are corrected runs, not fresh holdouts.\n"
        f"- **Wind depends on the IFS gust.** The IFS ENS archive has no gust for runs {gap['first_run']} to "
        f"{gap['last_run']}; those cases are left out.\n"
        f"- **Model upgrades during the period.** The IFS ENS changed cycle three times: {cyc_list('on', 'and')}, so the link between forecasts "
        "and observations may not be stationary; the walk-forward mitigates it by refitting every year on the earlier years "
        "only, which follows an upgrade with a lag of up to one year. The frozen models of the closed test (trained before "
        f"2025) never saw {cy[2]['cycle']}: in that test the wind gain B - A0 was {s7f['before']} before {cy[2]['cycle']} and "
        f"{s7f['from']} after it, a descriptive split that also changes season, so it is not attributed to the cycle alone. "
        f"At Madrid, refitting fog on the seasons after {c48['cycle']} only gave no gain ([`docs/fog.md`](docs/fog.md)).\n"
        "- **Panel limits.** Aloft it covers 24 to 48 h only; wind aloft starts at FL240; the scoreboard is provisional, "
        "not confirmatory.\n"
        f"- **Phase 8 deviations.** The 24-hour operational rehearsal was dropped and the satellite criterion was read on 24 "
        f"emissions instead of 48, and the comparison of 48 archive-versus-live slots was not made: [`docs/nowcast.md`]({NOWCAST_DEVIATIONS}).\n")


def p8_nowcast_bullet(lang: str = "en") -> str:
    """Roadmap bullet for phase 8 (0-6 h nowcast), «Running»: the closed test is done and opened once; the blind confirmation is
    the prospective window. Every figure is read from results/phase8/test (summary.json, contrasts.csv); nothing is recomputed."""
    t8 = REPO / "results" / "phase8" / "test"
    s = json.loads((t8 / "summary.json").read_text())
    c = pd.read_csv(t8 / "contrasts.csv").set_index("contrast_id")
    n_ok = int(sum(c.loc[f"H{i}", "verdict"] == "demostrado" for i in range(1, 7)))
    _sat_no_contribution()
    bw, bf = s["success"]["wind"]["bss_vs_P"], s["success"]["fog"]["bss_vs_P"]
    if lang == "es":
        return (f"- **En marcha: fase 8**, nowcasting de 0 a 6 horas de viento y niebla en 12 aeropuertos con METAR y nubes de satélite MSG. "
                f"Test cerrado hecho y abierto una vez: {n_ok} de 6 comparaciones principales salen "
                f"demostradas; BSS frente a la persistencia {bw:.3f} en viento y {bf:.3f} en niebla (pequeña). Etiquetas no ciegas; la confirmación "
                "sellada es la ventana prospectiva de la fase 8, que aún no ha dado resultados. No se demostró una mejora predictiva adicional con los productos satelitales utilizados. "
                "Método y límites: [`docs/nowcast.md`](docs/nowcast.md).\n")
    return (f"- **Running: phase 8**, nowcasting from 0 to 6 hours for wind and fog at 12 airports, from METAR "
            f"and the MSG satellite cloud products (cloud mask and cloud-top height; no night-fog infrared channel). Closed test done "
            f"and opened once: {n_ok} of the 6 principal comparisons are demonstrated; BSS against conditioned persistence "
            f"{bw:.3f} for wind and {bf:.3f} for fog (a small gain in fog). Labels are not blind; the sealed confirmation is the "
            "prospective window of phase 8, which has produced no results yet. No additional predictive benefit was demonstrated from the satellite cloud products used. Method and limits: "
            "[`docs/nowcast.md`](docs/nowcast.md).\n")


def overview_roadmap(d: dict, lang: str = "en") -> str:
    """docs/phases.md «Roadmap»: the prospective window, the TAF comparison, phase 8 and the v2.0 contrail line (documented only)."""
    from awr import prospective_common as pc

    win = json.loads((RES7 / "prospective_windows.json").read_text())
    day0 = pd.Timestamp(win["wind"]["day0"])
    wind_end = (day0 + pd.Timedelta(days=pc.WINDOW_DAYS - 1)).date().isoformat()
    fog_end = pc.FOG_WINDOW_END.date().isoformat()
    if lang == "es":
        return (f"- **En marcha:** la ventana prospectiva (viento hasta el {wind_end}, niebla hasta el {fog_end}), que decide si "
                "el modelo final pasa a ser el servido en todos los aeropuertos, y la captura del TAF oficial, para "
                "compararlo con el modelo a partir de 2027.\n"
                + p8_nowcast_bullet("es") +
                "- **Después de la v1.0 (fase 8 y publicación): v2.0, probabilidad de regiones de estelas persistentes (ISSR) "
                "verificada.** Sin empezar. Alcance: [`docs/v2-contrails-scope.md`](docs/v2-contrails-scope.md).\n"
                "  - Calibración de la probabilidad de ISSR del IFS ENS, cruda frente a corregida de humedad, con IAGOS 2023-24 como verdad.\n"
                "  - Detecciones de satélite publicadas solo para comprobar la discriminación (AUC), con filtro de visibilidad "
                "(tráfico OpenSky y máscara de nubes MSG) y el rango de la tasa de detección declarado antes.\n"
                "  - Globos sonda Vaisala RS41 en la ventana prospectiva sellada, como métrica secundaria y con su sesgo seco declarado.\n"
                "  - Persistencia (análisis del IFS 24 h antes) como referencia.\n"
                "  - Fuera de v2.0: atribución vuelo-estela, detector propio, CoCiP salvo como contexto, producto operativo.\n")
    return (f"- **Running:** the prospective window (wind to {wind_end}, fog to {fog_end}), which decides whether the final "
            "model becomes the served model at every airport, and the official TAF capture, for the comparison with the "
            "model from 2027.\n"
            + p8_nowcast_bullet("en") +
            "- **After v1.0 (phase 8 and publication): v2.0, a verified probability of persistent-contrail regions (ISSR).** "
            "Not started. Scope: [`docs/v2-contrails-scope.md`](docs/v2-contrails-scope.md).\n"
            "  - Calibration of the IFS ENS ISSR probability, raw against humidity-corrected, with IAGOS 2023-24 as truth.\n"
            "  - Published satellite detections used only to check discrimination (AUC), with a visibility filter (OpenSky "
            "traffic and MSG cloud mask) and the detection-rate range declared beforehand.\n"
            "  - Vaisala RS41 radiosondes in the sealed prospective window, as a secondary metric with their dry bias declared.\n"
            "  - Persistence (the IFS analysis 24 h earlier) as the reference.\n"
            "  - Out of v2.0: flight-to-contrail attribution, an own detector, CoCiP except as context, an operational product.\n")


def overview_conclusions(d: dict, lang: str = "en") -> str:
    """docs/phases.md «Conclusions and future work»: the three lines of the project, every figure read from results/."""
    s6 = d["p6"]["summary"]
    ct = _bss(*s6["bss_delivered_vs_best"])
    ia = _iagos_bss(d)
    fv = figure_values(d)["wind_vs_raw"]["values"]
    w_md, w_mg = (f"{fv[site][0]:.1f}" for site in ("LEMD", "LEMG"))
    fog = next(x for x in _p7_principal(d) if x["hazard"] == "fog" and x["kind"] == "improvement")
    rep = _p7_of(fog["k_of_n"], lang)
    if lang == "es":
        return (
            f"- **La línea más prometedora son las condiciones favorables a estelas persistentes.** Muestra una habilidad clara "
            f"(retrospectiva; BSS frente a la climatología {ct} con radiosondeos de Madrid y {ia} con la humedad medida por aviones "
            "IAGOS).\n"
            "  - *Contexto de la literatura:* estudios publicados estiman que pequeños cambios de altitud en un pequeño porcentaje "
            "de los vuelos podrían eliminar la mayor parte del forzamiento climático de las estelas en la región estudiada (Teoh "
            "et al. 2020, espacio aéreo japonés).\n"
            "  - *Lo que AWR ha medido:* AWR solo midió la habilidad de las condiciones favorables a estelas persistentes "
            "(no estelas observadas, no impacto climático, no evitación).\n"
            "  - *Trabajo futuro:* verificar contra estelas realmente observadas en imágenes de satélite, extender "
            "a todo el espacio aéreo europeo y estimar el impacto climático evitable con pequeños cambios de ruta.\n"
            f"- **Segunda: el posprocesado del viento en pista**: un {w_md} % y un {w_mg} % menos "
            "de Brier score que el conjunto en bruto en Madrid y Málaga (retrospectivo: test walk-forward, sin reserva sellada).\n"
            f"- **Con honestidad:** la niebla (suceso raro; solo {rep} aeropuertos nuevos son reportables) y el engelamiento y la "
            "turbulencia sobre España (verificados solo con reportes de piloto de EE. UU.) necesitan más datos o una "
            "verificación europea antes de poder afirmar habilidad.\n")
    return (
        f"- **The most promising line is conditions favourable to persistent contrails.** It shows clear skill "
        f"(retrospective; BSS against climatology {ct} with Madrid radiosondes and {ia} with IAGOS airliner humidity).\n"
        "  - *Context from the literature:* Published studies estimate that small altitude changes for a few percent of flights "
        "could remove most of the contrail climate forcing in the region studied (Teoh et al. 2020, Japanese airspace).\n"
        "  - *What AWR measured:* AWR measured only the skill of the conditions favourable to persistent contrails (not "
        "contrails observed, not climate impact, not avoidance).\n"
        "  - *Future work:* verify against contrails actually observed in satellite imagery, extend to European airspace and "
        "estimate the climate impact that small re-routings could avoid.\n"
        f"- **Second: runway-wind post-processing**: {w_md} % and {w_mg} % lower Brier "
        "score than the raw ensemble at Madrid and Málaga (retrospective: walk-forward test, no sealed holdout).\n"
        f"- **Honestly:** fog (a rare event; only {rep} new airports are reportable) and icing and turbulence over Spain "
        "(verified only with US pilot reports) need more data or a European verification before skill can be claimed.\n")


def blocks(d: dict, v: dict, lang: str = "en") -> dict[str, str]:
    b = {f"table:{k}": t + "\n" for k, t in d["tables"].items()}
    # README (overview)
    b["key-results"] = overview_results(d, lang)
    b["key-results-table"] = overview_results_table(d, lang)  # docs/phases*.md, «Results by hazard»
    b["airports-skill"] = overview_airports(d, lang)
    b["misses"] = overview_misses(d, lang)
    b["plain-results"] = overview_plain_results(d, lang)
    b["verification-short"] = overview_verification_short(d, lang)
    b["limitations"] = overview_limitations(d, lang, short=True)
    b["conclusions"] = overview_conclusions(d, lang)
    # docs/phases.md: the long versions and the sections that left the README front page
    b["verification"] = overview_verification(d, lang)
    b["panel-short"] = overview_panel(d, lang)
    b["limitations-full"] = overview_limitations(d, lang)
    b["roadmap"] = overview_roadmap(d, lang)
    b["demo"] = overview_demo(lang)
    b["badges"] = overview_badges(d, lang)
    b["contact"] = overview_contact(lang)
    b["references"] = overview_references(lang)
    # docs/phases.md (the phase-by-phase record)
    b["phase1"] = key_results(d, v, lang)
    b["status"] = status_table(d, v, lang)
    b["phase2"] = phase2_block(d, lang)
    b["phase3"] = phase3_block(d, lang)
    b["phase4"] = phase4_block(d, lang) + phase4_iagos_text(d, lang)
    b["phase5"] = phase5_block(d, lang)
    b["phase6"] = phase6_block(d, lang)
    b["erratum"] = erratum_block(d)
    b["airports"] = p7_readme_block(d, lang)
    b["panel"] = p7_panel_block(d, lang)
    b["taf"] = p7_taf_block(lang)
    b["data"] = DATA_TABLE[lang]
    b.update(airports_blocks(d))  # docs/airports_results.md (English only)
    return b


def expected(d: dict) -> dict[str, tuple[dict, dict]]:
    """{lang: (inline values, blocks)} computed once from the results."""
    out = {}
    for lang in I18N:
        v = values(d, lang)
        out[lang] = (v, blocks(d, v, lang))
    return out


# --------------------------------------------------------------------------- landing page (docs/site)
STORY_JS = DOCS / "site" / "data.js"
STORY_FIGURE = {"en": DOCS / "img" / "results.png", "es": DOCS / "img" / "results.es.png"}


def story_values(d: dict) -> dict:
    """Every number of the landing page docs/site/index.html and of docs/img/results*.png, read from results/.

    ``curves``: forecast probability against observed frequency at Madrid, the raw pool (L0) and the level behind the published
    «less error than the raw ensemble»; ``marks``: the point of each curve closest to 90 %; ``bars``: % less Brier score than
    each reference with its 95 % interval, None where results/ has no interval for it."""
    fv = figure_values(d)
    raw = d["p7"]["panel"]["vs_raw"]["cells"]["LEMD|wind"]
    level = raw["link"].rsplit(".", 1)[1]
    rel = pd.read_csv(RES2 / "reliability.csv")
    rel = rel[(rel["config"] == "ifs_gefs") & (rel["site"] == "LEMD") & (rel["event"] == "E3")]
    curves, marks = {}, {}
    for key, lv in (("raw", "L0"), ("own", level)):
        c = rel[rel["level"] == lv][["p", "recalibrated"]].drop_duplicates()
        assert len(c), f"no reliability curve for {lv}"
        curves[key] = [[round(float(a), 3), round(float(b), 3)] for a, b in c.to_numpy()]
        marks[key] = min(curves[key], key=lambda q: abs(q[0] - 0.9))
    s8 = json.loads((REPO / "results" / "phase8" / "test" / "summary.json").read_text())["success"]
    fog = _p3_row(d, P3_PRIMARY, "L1")
    hundred = lambda t: [round(100 * float(x), 1) for x in t]  # noqa: E731
    one = lambda t: [round(float(x), 1) for x in t]  # noqa: E731
    bars = [
        {"ref": "raw_ref", "rows": [["md", *one(fv["wind_vs_raw"]["values"]["LEMD"])], ["mg", *one(fv["wind_vs_raw"]["values"]["LEMG"])]]},
        {"ref": "stay_ref", "rows": [["now_w", *hundred([s8["wind"]["bss_vs_P"]]), None, None],
                                     ["now_f", *hundred([s8["fog"]["bss_vs_P"]]), None, None]]},
        {"ref": "usual_ref", "rows": [["iagos", *hundred(fv["contrails"]["iagos"])], ["sound", *hundred(fv["contrails"]["soundings"])],
                                      ["fog", *hundred([fog["bss_C"], fog["bss_C_lo"], fog["bss_C_hi"]])]]},
    ]
    ia = _iagos_row(d, "primary: all years", "L1")
    inv = pd.read_csv(RES6 / "iagos" / "inventory_segments.csv")
    inv = inv[(inv["match"] == "extracted") & (inv["region"] == "iberia+canaries")]
    assert int(inv["segments_primary"].sum()) == int(ia["n"]), "the flights are those of the scored segments"
    fi = next(x for x in _p7_principal(d) if x["hazard"] == "fog" and x["kind"] == "improvement")
    k, n = re.match(r"(\d+)\D+(\d+)", fi["k_of_n"]).groups()
    pc = lambda x: f"{round(100 * x)} %"  # noqa: E731
    text = {"raw_p": pc(marks["raw"][0]), "raw_o": pc(marks["raw"][1]), "own_p": pc(marks["own"][0]), "own_o": pc(marks["own"][1]),
            "years": raw["vs_raw"]["period"], "n_md": {lg: nf(raw["vs_raw"]["n_cases"], lg) for lg in I18N},
            "flights": str(int(inv["flights_primary"].sum())), "fog_k": k, "fog_n": n,
            "auc": pc(float(ia["auc"])), "md_less": f"−{round(fv['wind_vs_raw']['values']['LEMD'][0])} %"}
    cj = json.loads((RES7 / "panel" / "cases.json").read_text())
    text["case_days"] = str(cj["n_days"])
    cases = [{"id": c["id"], "day": c["day"], "rows": [{"h": pd.Timestamp(q["valid"]).hour, "p": q["p"], "gust": round(q["gust_kt"]), "over": q["over"]}
                                                       for q in c["rows"] if q["over"] is not None]} for c in cj["cases"]]
    return {"curves": curves, "marks": marks, "bars": bars, "text": text, "cases": cases,
            "contrail": {"forecast": round(100 * float(ia["mean_p"]), 1), "observed": round(100 * float(ia["base_rate"]), 1)}}


def story_js(d: dict) -> str:
    return "/* Written by scripts/render_readme.py from results/. Do not edit. */\nwindow.AWR_STORY = " + json.dumps(story_values(d), ensure_ascii=False, indent=1) + ";\n"


# --------------------------------------------------------------------------- render
def render(text: str, v: dict[str, str], b: dict[str, str]) -> str:
    def blk(m):
        name = m.group(2)
        if name not in b:
            raise KeyError(f"unknown block {name}")
        return m.group(1) + b[name] + m.group(4)

    def inl(m):
        if m.group(2) not in v:
            raise KeyError(f"unknown value {m.group(2)}")
        return m.group(1) + v[m.group(2)] + m.group(4)

    return INLINE_RE.sub(inl, BLOCK_RE.sub(blk, text))


def render_target(path: Path, text: str, exp: dict) -> str:
    """Render one target. Blocks are written with repository-relative links (``docs/...``); in a file that lives in
    docs/ those links are made relative to it, so the same block works in the README and in docs/phases.md."""
    v, b = exp[lang_of(path)]
    if path.parent == DOCS:
        b = {k: t.replace("](docs/", "](") for k, t in b.items()}
    return render(text, v, b)


def strip_generated(text: str) -> str:
    """Hand-written text only (used by the test)."""
    return INLINE_RE.sub("", BLOCK_RE.sub("", text))


def static_numbers(text: str) -> list[str]:
    """Decimal numbers / percentages in hand-written text that are not fixed definitions."""
    return [x for x in NUMBER_RE.findall(strip_generated(text)) if re.sub(r"\s?%", " %", x) not in STATIC_NUMBERS]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="exit 1 if a file is not what the results produce")
    args = ap.parse_args(argv)
    d = load()
    exp = expected(d)
    stale = []
    for path in TARGETS:
        old = path.read_text()
        new = render_target(path, old, exp)
        if new != old:
            stale.append(path)
            if not args.check:
                path.write_text(new)
    js = story_js(d)
    if not STORY_JS.is_file() or STORY_JS.read_text() != js:
        stale.append(STORY_JS)
        if not args.check:
            STORY_JS.write_text(js)
    fig_stale = figure_stale(d)
    stale += fig_stale
    if fig_stale and not args.check:
        import render_key_results_figure as fig  # draws the PNGs from figure_values (sibling script)

        fig.draw_all(figure_values(d))
    if args.check:
        for p in stale:
            print(f"stale: {p.relative_to(REPO)}")
        print("render OK" if not stale else "render STALE: run scripts/render_readme.py")
        return 1 if stale else 0
    print("rendered: " + (", ".join(str(p.relative_to(REPO)) for p in stale) or "nothing changed"))
    return 0


if __name__ == "__main__":
    sys.exit(main())

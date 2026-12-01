"""Fill every number in README.md and docs/crosswind.md from results/phase1.

The two Markdown files are their own templates. Generated parts are delimited by HTML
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
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parent.parent
RES = REPO / "results" / "phase1"
RES4 = REPO / "results" / "phase4"
TARGETS = [REPO / "README.md", REPO / "docs" / "crosswind.md"]

BLOCK_RE = re.compile(r"(<!-- BEGIN (\S+) -->\n)(.*?)(<!-- END \2 -->)", re.S)
INLINE_RE = re.compile(r"(<!--v:([\w.]+)-->)(.*?)(<!--/v-->)", re.S)
# Decimal numbers that are definitions, not results (grid spacing, factor clip, ...), and
# fixed percentages (interval level, FDR level). Anything else with a decimal point or a
# percent sign must sit inside a generated region.
STATIC_NUMBERS = {"0.25", "0.5", "95 %", "5 %", "3.12",  # 3.12 = Python version
                  "2.20", "4.0", "12.0",  # AIP section AD 2.20, CC BY 4.0, GEFS version 12.0
                  *(f"6.{i}" for i in range(1, 8))}  # section numbers of docs/crosswind.md
NUMBER_RE = re.compile(r"(?<![\w.])[-+]?\d+(?:\.\d+)?\s?%|(?<![\w.])[-+]?\d+\.\d+(?![\w.])")

SYSTEM_LABEL = {"pool_cor": "pooled IFS ENS + GEFS ensemble, with a walk-forward speed correction",
                "pool_raw": "pooled IFS ENS + GEFS ensemble, raw",
                "gefs_cor": "GEFS ensemble, with a walk-forward speed correction", "gefs_raw": "GEFS ensemble, raw"}
SITE_NAME = {"LEMD": "Madrid-Barajas (LEMD)", "LEMG": "Málaga (LEMG)"}


# --------------------------------------------------------------------------- inputs
def load() -> dict:
    d = {"summary": json.loads((RES / "summary.json").read_text())}
    for name in ("metrics", "paired_differences", "metar_yearly", "observed_event_counts", "event_counts",
                 "factor_summary", "economic_value", "reliability", "diurnal_gust", "block_length"):
        d[name] = pd.read_csv(RES / f"{name}.csv")
    d["tables"] = split_tables((RES / "readme_tables.md").read_text())
    d["p4"] = {"summary": json.loads((RES4 / "summary.json").read_text()),
               "paired": pd.read_csv(RES4 / "paired_differences.csv"),
               "metrics": pd.read_csv(RES4 / "metrics.csv")}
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


def verdict(r, col: str = "bss", ref: str = "climatology") -> str:
    if r[col + "_lo"] > 0:
        return f"beats {ref}"
    if r[col + "_hi"] < 0:
        return f"is worse than {ref}"
    return f"is not distinguishable from {ref}"


def ci3(r, col: str) -> str:
    return f"{r[col]:+.3f} [{r[col + '_lo']:+.3f}, {r[col + '_hi']:+.3f}]"


def correction_effect(r) -> str:
    """Paired BSS difference corrected - raw -> plain words."""
    if r["dbss_lo"] > 0:
        return "the walk-forward speed correction improves it"
    if r["dbss_hi"] < 0:
        return "the walk-forward speed correction makes it worse"
    return "the walk-forward speed correction makes no clear difference"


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
def values(d: dict) -> dict[str, str]:
    s, m = d["summary"], d["metrics"]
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
        v.update({f"{k}.system": SYSTEM_LABEL[cor], f"{k}.cor": ci(p[cor]), f"{k}.raw": ci(p[raw]),
                  f"{k}.pers": ci(p["ref_pers"]), f"{k}.cor_vs_pers": ci(p[cor], "bss_pers"),
                  f"{k}.verdict": verdict(p[cor]), f"{k}.verdict_pers": verdict(p[cor], "bss_pers", "persistence"),
                  f"{k}.auc": f"{p[cor]['auc']:.2f}", f"{k}.n_runs": f"{p['n_runs']:,}",
                  f"{k}.n_cases": f"{p['n_cases']:,}", f"{k}.n_event_times": f"{p['n_event_times']:,}",
                  f"{k}.n_blocks": str(p["n_boot_blocks"]), f"{k}.base_rate": f"{p['base_rate']:.1%}",
                  f"{k}.multi": p["multi_model"],
                  f"{k}.sample": "IFS ENS and GEFS both available" if p["sample"] == "common" else "GEFS, all runs",
                  f"{k}.lead_min": str(p["lead_min"]), f"{k}.lead_max": str(p["lead_max"])})
        pr = paired(d["paired_differences"], site, "E3", p["sample"], cor, raw)
        v[f"{k}.cor_minus_raw"] = ci3(pr, "dbss")
        v[f"{k}.cor_effect"] = correction_effect(pr)
        v[f"{k}.rel_raw"] = f"{metric(m, site, 'E3', p['sample'], raw)['rel']:.4f}"
    # GEFS long sample, E3 (always reported next to the primary)
    for site in ("LEMD", "LEMG"):
        for sy in ("gefs_raw", "gefs_cor", "ref_pers"):
            r = metric(m, site, "E3", "gefs_long", sy)
            v[f"g.{site}.{sy}"] = ci(r) if r["reportable"] else "n/r"
        r = metric(m, site, "E3", "gefs_long", "gefs_cor")
        v[f"g.{site}.verdict"] = verdict(r)
        v[f"g.{site}.n_runs"] = f"{int(r['n_init_dates']):,}"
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
            v[f"o.{site}.{e}"] = f"{int(r['verif_period_events']):,}"
            v[f"o.{site}.{e}.vrb"] = f"{int(r['events_only_with_vrb_rule_verif_period']):,}"
            v[f"o.{site}.{e}.rate"] = f"{r['verif_period_rate']:.1%}"
        v[f"o.{site}.miss_sus"] = str(int(oc.loc[(site, "_missing_sustained_obs_verif"), "verif_period_events"]))
        v[f"o.{site}.miss_gust"] = str(int(oc.loc[(site, "_missing_gust_window_verif"), "verif_period_events"]))
        v[f"o.{site}.n_times"] = f"{int(oc.loc[(site, '_missing_sustained_obs_verif'), 'verif_period_n']):,}"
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
                  "cs2.p": f"{c['p_max']:.2f}", "cs2.obs": "observed" if c["observed"] else "not observed (a false alarm)"})
    return v


# --------------------------------------------------------------------------- blocks
def key_results(d: dict, v: dict) -> str:
    s = d["summary"]
    L = ["> **Hazard 1 · runway-configuration wind criterion at Madrid and Málaga** "
         f"(primary result, declared in advance: Brier skill score of E3 against a walk-forward climatology, "
         f"nominal leads {v['min_lead']}-72 h, 95 % block-bootstrap interval)", ">"]
    for site in ("LEMG", "LEMD"):
        if site not in s["primary"]:
            continue
        k = f"p.{site}"
        p = s["primary"][site]
        raw_word = "pooled raw" if p["sample"] == "common" else "raw GEFS"
        L.append(f"> - **{SITE_NAME[site]}** (scored leads {v[k + '.lead_min']}-{v[k + '.lead_max']} h): the "
                 f"probability from the {v[k + '.system']}, {v[k + '.verdict']}: BSS {v[k + '.cor']}; against persistence "
                 f"{v[k + '.cor_vs_pers']}. Without the correction ({raw_word}): {v[k + '.raw']}; "
                 f"{v[k + '.cor_effect']} (paired BSS difference, corrected - raw, {v[k + '.cor_minus_raw']}).")
    multi = {p["multi_model"] for p in s["primary"].values()}
    n_runs = " / ".join(f"{v[f'p.{x}.n_runs']} ({x})" for x in s["primary"])
    n_cases = " / ".join(f"{v[f'p.{x}.n_cases']} ({x})" for x in s["primary"])
    L.append(f"> - {n_runs} real 00 UTC ensemble runs, {n_cases} forecast-observation pairs, no look-ahead (tested). "
             + ("Multi-model comparison: reported." if multi == {"reported"} else
                "Multi-model comparison: **pending** (the IFS sample is not reportable yet)."))
    return "\n".join(L) + "\n"


def _auc(x: float, lo: float, hi: float) -> str:
    return f"{x:.3f} [{lo:.3f}, {hi:.3f}]"


def _d(x: float, lo: float, hi: float) -> str:
    return f"{x:+.3f} [{lo:+.3f}, {hi:+.3f}]"


def p4_headline(d: dict) -> str:
    """Phase 4 headline for the status table, from results/phase4 (AUC of L1 on the US PIREP test)."""
    s = d["p4"]["summary"]
    ps = d["p4"]["paired"]
    m = ps[(ps["event"] == "mog") & (ps["subset"] == "all") & (ps["pair"] == "L1-C")].iloc[0]
    return (f"AUC {_auc(*_l1(d))} (US PIREPs; {m['d']:+.3f} vs climatology)"
            if s["stage"] == "test" else "-")


def _l1(d: dict) -> tuple[float, float, float]:
    mt = d["p4"]["metrics"]
    r = mt[(mt["event"] == "mog") & (mt["subset"] == "all") & (mt["level"] == "L1")].iloc[0]
    return float(r["auc"]), float(r["lo"]), float(r["hi"])


def phase4_block(d: dict) -> str:
    """'What phase 4 forecasts', every number read from results/phase4."""
    s, ps = d["p4"]["summary"], d["p4"]["paired"]
    pr = s["primary"]
    c = pr["L1-C"]
    dl = pr["L1-DL"]
    west = ps[(ps["event"] == "mog") & (ps["subset"] == "region=West") & (ps["pair"] == "L1-C")].iloc[0]
    return (
        "In-flight icing is hard to see from the ground and today's charts (SIGWX, SIGMET, WAFS) are categorical\n"
        "and deterministic. Phase 4 asks, for a cruise or holding level one to two days ahead, for a *probability*\n"
        "of moderate-or-severe icing from the 31-member NOAA GEFS ensemble (temperature and humidity at 850-300 hPa\n"
        "plus the NCEP icing-potential fields, interpolated to the flight level), with a ladder of models\n"
        "from physical indices up to a ridge logistic regression, gradient boosting and a small network.\n\n"
        "**Verification is US-only.** The only public, multi-year pilot-report (PIREP) archive covers the contiguous\n"
        "US, so skill is scored there (Iowa Environmental Mesonet PIREPs, leads 24-48 h, "
        f"{s['n_runs']} test runs, {s['n_cases']:,} reports: {s['n_yes']} moderate or severe, {s['n_no']:,} explicit negatives). "
        "The route product is drawn for Spain, but **no skill is claimed over Spain**.\n\n"
        f"> **Headline (US PIREP test, 2025-2026):** AUC of the ensemble logistic L1 "
        f"**{_auc(*_l1(d))}**; against the walk-forward PIREP climatology {_d(c['d'], c['lo'], c['hi'])}.\n\n"
        "**Caveats, in the order they matter:**\n\n"
        f"- *Partial success by the pre-registered rule.* The ensemble adds {dl['d']:+.3f} AUC over the same model "
        f"fed only the control member (interval [{dl['lo']:+.3f}, {dl['hi']:+.3f}]), below the "
        f"{s['success_margin']:.2f} margin fixed in the plan.\n"
        "- *The test was opened twice* (a train/validation boundary leak found by review; "
        "[`docs/icing.md`](docs/icing.md) section 11). The primary numbers are bit-identical in both runs.\n"
        f"- *The West does not beat climatology:* L1 - C {_d(west['d'], west['lo'], west['hi'])}.\n\n"
        "![Phase 4 headline: ROC on the US test and the Spanish route product](docs/img/phase4_headline.png)\n\n"
        "Details, limitations and reproduction: [`docs/icing.md`](docs/icing.md).\n")


def status_table(d: dict, v: dict) -> str:
    p = d["summary"]["primary"]
    head = " · ".join(f"{x} {v[f'p.{x}.cor']}" for x in ("LEMG", "LEMD") if x in p)
    return ("| Phase | Hazard / content | Status | Headline result | Details |\n|---|---|---|---|---|\n"
            "| 0 | Data audit, member collector | done | - | [`docs/data_sources.md`](docs/data_sources.md) |\n"
            f"| 1 | Crosswind and runway-configuration wind criterion, LEMD/LEMG | done | E3 BSS {head} | "
            "[`docs/crosswind.md`](docs/crosswind.md) |\n"
            "| 2 | Post-processing (logistic, EMOS, distributional network) | in progress | - | - |\n"
            "| 3 | Low visibility and fog | planned | - | - |\n"
            f"| 4 | In-flight icing by flight level | done | {p4_headline(d)} | [`docs/icing.md`](docs/icing.md) |\n"
            "| 5 | Clear-air turbulence by flight level | planned | - | - |\n"
            "| 6 | Persistent contrails | planned | - | - |\n"
            "| 7 | Integrated 72-hour view per airport and route | planned | - | - |\n")


def blocks(d: dict, v: dict) -> dict[str, str]:
    b = {f"table:{k}": t + "\n" for k, t in d["tables"].items()}
    b["key-results"] = key_results(d, v)
    b["status"] = status_table(d, v)
    b["phase4"] = phase4_block(d)
    return b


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
    v = values(d)
    b = blocks(d, v)
    stale = []
    for path in TARGETS:
        old = path.read_text()
        new = render(old, v, b)
        if new != old:
            stale.append(path)
            if not args.check:
                path.write_text(new)
    if args.check:
        for p in stale:
            print(f"stale: {p.relative_to(REPO)}")
        print("render OK" if not stale else "render STALE: run scripts/render_readme.py")
        return 1 if stale else 0
    print("rendered: " + (", ".join(str(p.relative_to(REPO)) for p in stale) or "nothing changed"))
    return 0


if __name__ == "__main__":
    sys.exit(main())

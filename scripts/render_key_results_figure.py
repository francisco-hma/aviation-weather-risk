"""Key-results figure of the README: docs/img/key_results.png (English) and docs/img/key_results.es.png (Spanish).

Every number is read from results/ through ``render_readme.figure_values`` and is also written into the PNG's own
metadata (field ``Description``), so ``render_readme.py --check`` and ``tests/test_render_readme.py`` can verify that
the picture shows what the results say. Nothing is typed by hand.

    ~/.venvs/awr/bin/python scripts/render_key_results_figure.py
"""
from __future__ import annotations

import json
import sys
import textwrap
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

INK, MUTED, GRID = "#1f2937", "#6b7280", "#e5e7eb"
REF, PRIMARY, FINAL = "#9ca3af", "#7aa7e6", "#1d4ed8"
W_IN, H_IN, DPI = 12.8, 7.4, 120  # 1536 x 888 px: under 1600 px wide

TXT = {
    "en": {
        "title": "Key results: improvement over reference forecasts",
        "sub": "Retrospective verification (no blind test). Bars and whiskers: estimate and 95 % block-bootstrap interval.",
        "wind_t": "Runway wind: lower Brier score than the raw ensemble",
        "wind_s": "Brier score vs the raw ECMWF + NOAA ensemble, walk-forward test {period}, no sealed holdout",
        "wind_x": "% lower Brier score than the raw ensemble",
        "icing_t": "Icing: ranking skill (AUC)",
        "icing_s": "US PIREP validation, {n} reports, 24-48 h",
        "turb_t": "Clear-air turbulence: AUC",
        "turb_s": "US PIREP validation, {n} reports, 24-48 h",
        "ctr_t": "Conditions favourable to persistent contrails",
        "ctr_s": "Brier skill vs climatology for ice-supersaturated air; not contrails observed",
        "ctr_x": "Brier skill score vs climatology",
        "clim": "climatology",
        "primary": "primary model {lvl}",
        "delivered": "delivered model {lvl}",
        "sound": "Madrid radiosondes\n({n} cases)",
        "iagos": "IAGOS airliner humidity\n({n} segments)",
        "auc_x": "AUC (0.5 = chance)",
        "foot": "Historical research results; see methodology and limitations. Not an operational forecast.",
    },
    "es": {
        "title": "Resultados principales: mejora frente a las predicciones de referencia",
        "sub": "Verificación retrospectiva (sin test ciego). Barras y bigotes: estimación e intervalo del 95 % por bootstrap por bloques.",
        "wind_t": "Viento en pista: menos Brier score que el conjunto en bruto",
        "wind_s": "Brier score frente al conjunto en bruto ECMWF + NOAA, test walk-forward {period}, sin reserva sellada",
        "wind_x": "% menos de Brier score que el conjunto en bruto",
        "icing_t": "Engelamiento: capacidad de ordenar (AUC)",
        "icing_s": "Validación con PIREP de EE. UU., {n} reportes, 24-48 h",
        "turb_t": "Turbulencia en aire claro: AUC",
        "turb_s": "Validación con PIREP de EE. UU., {n} reportes, 24-48 h",
        "ctr_t": "Condiciones favorables a estelas persistentes",
        "ctr_s": "Habilidad de Brier frente a la climatología del aire sobresaturado de hielo; no son estelas observadas",
        "ctr_x": "Brier skill score frente a la climatología",
        "clim": "climatología",
        "primary": "modelo principal {lvl}",
        "delivered": "modelo entregado {lvl}",
        "sound": "Radiosondeos de Madrid\n({n} casos)",
        "iagos": "Humedad medida por aviones IAGOS\n({n} tramos)",
        "auc_x": "AUC (0.5 = azar)",
        "foot": "Resultados históricos de investigación; véanse la metodología y las limitaciones. No es una predicción operativa.",
    },
}


def _n(x: int, lang: str) -> str:
    return f"{x:,}".replace(",", " ") if lang == "es" else f"{x:,}"


def _style(ax):
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(GRID)
    ax.tick_params(colors=MUTED, labelsize=8.5, length=0)
    ax.grid(axis="x", color=GRID, lw=0.8)
    ax.set_axisbelow(True)


def _head(fig, x, y, title, sub):
    """Title and a wrapped sub-title at figure position (x, y): the panel's left edge, labels included."""
    fig.text(x, y, title, fontsize=11.5, fontweight="bold", color=INK, va="bottom")
    fig.text(x, y - 0.012, textwrap.fill(sub, 70), fontsize=8.5, color=MUTED, va="top", linespacing=1.3)


def _axes(fig, col, row):
    """Axes of one panel: 2 x 2 grid, room on the left for the labels of the rows."""
    x0 = (0.02, 0.535)[col] + 0.175
    y0 = (0.575, 0.135)[row]
    return fig.add_axes([x0, y0, 0.27, 0.17]), (0.02, 0.535)[col], (0.835, 0.395)[row]


def _dots(ax, rows, xlim, ref=None):
    """rows: (label, (est, lo, hi), colour, hollow). Plotted top to bottom."""
    for i, (lab, (e, lo, hi), col, hollow) in enumerate(rows):
        y = len(rows) - 1 - i
        ax.plot([lo, hi], [y, y], color=col, lw=2, solid_capstyle="round")
        ax.plot([e], [y], "o", ms=9, mfc="white" if hollow else col, mec=col, mew=2)
        ax.text(e, y + 0.3, f"{e:.3f}", ha="center", va="bottom", fontsize=9, color=INK, fontweight="bold")
    ax.set_yticks(range(len(rows)))
    ax.set_yticklabels([r[0] for r in rows][::-1], fontsize=8.5, color=INK)
    ax.set_xlim(*xlim)
    ax.set_xticks([0.5, 0.6, 0.7, 0.8, 0.9])
    ax.set_ylim(-0.6, len(rows) - 0.3)
    if ref is not None:
        ax.axvline(ref, color=MUTED, lw=1, ls=":")


def draw(v: dict, lang: str, out: Path) -> None:
    t = TXT[lang]
    plt.rcParams.update({"font.family": "DejaVu Sans"})
    fig = plt.figure(figsize=(W_IN, H_IN), dpi=DPI, facecolor="white")
    fig.text(0.02, 0.965, t["title"], fontsize=16, fontweight="bold", color=INK, va="top")
    fig.text(0.02, 0.918, t["sub"], fontsize=9.5, color=MUTED, va="top")

    # 1. wind vs the raw ensemble: the headline
    ax, hx, hy = _axes(fig, 0, 0)
    w = v["wind_vs_raw"]["values"]
    names = {"LEMD": "Madrid (LEMD)", "LEMG": "Málaga (LEMG)"}
    for i, (icao, (e, lo, hi)) in enumerate(w.items()):
        y = len(w) - 1 - i
        ax.barh(y, e, height=0.5, color=FINAL)
        ax.plot([lo, hi], [y, y], color=INK, lw=1.6)
        ax.text(hi + 1.0, y, f"{e:.1f} %", va="center", fontsize=11, fontweight="bold", color=INK)
    ax.set_yticks(range(len(w)))
    ax.set_yticklabels([names[k] for k in w][::-1], fontsize=9, color=INK)
    ax.set_xlim(0, max(x[2] for x in w.values()) * 1.45)
    ax.set_ylim(-0.6, len(w) - 0.4)
    ax.set_xlabel(t["wind_x"], fontsize=8.5, color=MUTED)
    _style(ax)
    _head(fig, hx, hy, t["wind_t"], t["wind_s"].format(period=v["wind_vs_raw"]["period"]))

    # 2. icing: primary and delivered model, labelled apart
    ic = v["icing"]
    ax, hx, hy = _axes(fig, 1, 0)
    same = ic["primary_level"] == ic["delivered_level"]
    rows = [(t["clim"], ic["climatology"], REF, False),
            (t["primary"].format(lvl=ic["primary_level"]), ic["primary"], PRIMARY, True)]
    if not same:
        rows.append((t["delivered"].format(lvl=ic["delivered_level"]), ic["delivered"], FINAL, False))
    _dots(ax, rows, (0.5, 0.9), ref=0.5)
    ax.set_xlabel(t["auc_x"], fontsize=8.5, color=MUTED)
    _style(ax)
    _head(fig, hx, hy, t["icing_t"], t["icing_s"].format(n=_n(ic["n"], lang)))

    # 3. turbulence
    tu = v["turbulence"]
    ax, hx, hy = _axes(fig, 0, 1)
    lab = (f"modelo principal y entregado {tu['delivered_level']}" if lang == "es"
           else f"primary and delivered model {tu['delivered_level']}")
    rows = [(t["clim"], tu["climatology"], REF, False), (lab, tu["delivered"], FINAL, False)]
    _dots(ax, rows, (0.5, 0.9), ref=0.5)
    ax.set_xlabel(t["auc_x"], fontsize=8.5, color=MUTED)
    _style(ax)
    _head(fig, hx, hy, t["turb_t"], t["turb_s"].format(n=_n(tu["n"], lang)))

    # 4. contrails: ice-supersaturated air
    ct = v["contrails"]
    ax, hx, hy = _axes(fig, 1, 1)
    rows = [(t["sound"].format(n=_n(ct["n_soundings"], lang)), ct["soundings"]),
            (t["iagos"].format(n=_n(ct["n_iagos"], lang)), ct["iagos"])]
    for i, (lab, (e, lo, hi)) in enumerate(rows):
        y = len(rows) - 1 - i
        ax.barh(y, e, height=0.5, color=FINAL)
        ax.plot([lo, hi], [y, y], color=INK, lw=1.6)
        ax.text(hi + 0.02, y, f"{e:+.3f}", va="center", fontsize=10, fontweight="bold", color=INK)
    ax.set_yticks(range(len(rows)))
    ax.set_yticklabels([r[0] for r in rows][::-1], fontsize=8.5, color=INK)
    ax.set_xlim(0, max(r[1][2] for r in rows) * 1.45)
    ax.set_ylim(-0.6, len(rows) - 0.4)
    ax.set_xlabel(t["ctr_x"], fontsize=8.5, color=MUTED)
    _style(ax)
    _head(fig, hx, hy, t["ctr_t"], t["ctr_s"])

    fig.text(0.02, 0.03, t["foot"], fontsize=8.5, color=MUTED, va="bottom", style="italic")
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=DPI, facecolor="white", metadata={"Description": json.dumps(v, sort_keys=True), "Software": "matplotlib"})
    plt.close(fig)


def draw_all(values: dict) -> None:
    import render_readme as R

    for lang, path in R.FIGURE.items():
        draw(values, lang, path)


def main() -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import render_readme as R

    draw_all(R.figure_values(R.load()))
    for p in R.FIGURE.values():
        print("wrote", p.relative_to(R.REPO))
    return 0


if __name__ == "__main__":
    sys.exit(main())

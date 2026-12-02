"""Copy a prebuilt panel site into docs/demo/, the folder the (manual, disabled) Pages workflow publishes.

    ~/.venvs/awr/bin/python scripts/export_pages_demo.py                  # ~/data/aviation-weather-risk/panel_demo/site -> docs/demo
    ~/.venvs/awr/bin/python scripts/export_pages_demo.py --src DIR/site   # another panel root (its parent holds the site)

The panel cannot be built in CI (it needs local forecast and observation data), so the demo is a static copy made here.
Before anything is copied the panel's own checks run (``phase7_panel.check_site``: schemas, hashes, seals, Verification,
frozen files and privacy) and the bytes to publish are scanned again with ``phase7_panel.private_problems`` (tokens, local
paths, the owner of the receipts repository).  Any problem refuses the export and leaves docs/demo untouched.
"""
from __future__ import annotations

import argparse
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO))

import phase7_panel as P  # noqa: E402

from awr.config import DATA_DIR  # noqa: E402
from awr.panel import inputs as pin  # noqa: E402

DEFAULT_SRC = DATA_DIR / "panel_demo" / "site"
DEFAULT_DEST = REPO / "docs" / "demo"


class ExportRefusal(RuntimeError):
    """The site is not publishable: the message lists why."""


def make_ctx(src: Path) -> P.Ctx:
    return P.Ctx(pin.PanelPaths.default(), root=src.parent)


def files_of(src: Path) -> dict[str, bytes]:
    return {p.relative_to(src).as_posix(): p.read_bytes() for p in sorted(src.rglob("*")) if p.is_file() and p.name != ".DS_Store"}


def problems_of(ctx: P.Ctx, src: Path) -> list[str]:
    """The panel check of the site, then the privacy scan of the exact bytes that would be published."""
    return P.check_site(ctx) + P.private_problems(ctx, files_of(src).items())


def snapshot_day(site: Path) -> str:
    """The latest pass in a site, as YYYY-MM-DD, read from data/days/index.js."""
    text = (site / "data" / "days" / "index.js").read_text(encoding="utf-8")
    m = re.search(r'"latest":"(\d{4})(\d{2})(\d{2})"', text)
    if not m:
        raise ExportRefusal(f"{site}: no latest pass in data/days/index.js")
    return "-".join(m.groups())


def add_snapshot_notice(index_html: Path, day: str) -> None:
    """A visible line saying the demo is a frozen copy, so an old date does not look like a broken panel."""
    html = index_html.read_text(encoding="utf-8")
    notice = (
        f'<div id="snapshot-notice" role="note" style="background:#3a2f00;color:#ffe08a;font:13px/1.4 system-ui,sans-serif;'
        f'padding:6px 12px;text-align:center">Static snapshot of the {day} pass, not a live forecast · '
        f'Foto fija de la pasada del {day}, no es una predicción en vivo</div>'
    )
    if "<body>" not in html:
        raise ExportRefusal(f"{index_html}: no <body> to put the snapshot notice in")
    index_html.write_text(html.replace("<body>", "<body>\n" + notice, 1), encoding="utf-8")


def export(src: Path, dest: Path, *, ctx=None, problems=problems_of) -> tuple[int, int]:
    """Copy ``src`` to ``dest`` (replacing it) if there is no problem; returns (files, bytes)."""
    src, dest = Path(src), Path(dest)
    if not (src / "index.html").is_file():
        raise ExportRefusal(f"{src}: not a panel site (no index.html)")
    bad = problems(ctx if ctx is not None else make_ctx(src), src)
    if bad:
        raise ExportRefusal("not exported, the panel check found: " + "; ".join(bad))
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns(".DS_Store"))
    add_snapshot_notice(dest / "index.html", snapshot_day(dest))
    files = files_of(dest)
    return len(files), sum(len(b) for b in files.values())


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--src", type=Path, default=DEFAULT_SRC, help="the panel site to publish")
    ap.add_argument("--dest", type=Path, default=DEFAULT_DEST, help="the repository folder the workflow publishes")
    a = ap.parse_args(argv)
    try:
        n, size = export(a.src, a.dest)
    except (ExportRefusal, P.PanelRefusal, pin.PanelInputError) as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    print(f"exported {n} files, {size / 1e6:.2f} MB, to {a.dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

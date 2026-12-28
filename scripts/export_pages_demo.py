"""Copy a prebuilt panel site into docs/site/panel/, inside the folder (docs/site/) the manual Pages workflow publishes.

    ~/.venvs/awr/bin/python scripts/export_pages_demo.py                  # ~/data/aviation-weather-risk/panel_example/site -> docs/site/panel
    ~/.venvs/awr/bin/python scripts/export_pages_demo.py --src DIR/site   # another panel root (its parent holds the site)

The panel cannot be built in CI (it needs local forecast and observation data), so the demo is a static copy made here.
Before anything is made the panel's own checks run on the source site (``phase7_panel.check_site``: schemas, hashes, seals,
frozen files and privacy).  The copy is then made by ``publish_live_panel.public_copy``, the one function behind every public
copy (this saved example and the daily one): a whitelist of files, no observation, score or 0-6 h emission, no History,
Scoreboard or 0-6 h screen, and ``<html data-static="YYYY-MM-DD">`` written by it alone.  Its own check refuses a copy that
holds anything of the sealed window and leaves docs/site/panel untouched.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO))

import phase7_panel as P  # noqa: E402
import publish_live_panel as L  # noqa: E402

from awr.config import DATA_DIR  # noqa: E402
from awr.panel import inputs as pin  # noqa: E402

DEFAULT_SRC = DATA_DIR / "panel_example" / "site"
DEFAULT_DEST = REPO / "docs" / "site" / "panel"


class ExportRefusal(RuntimeError):
    """The site is not publishable: the message lists why."""


def make_ctx(src: Path) -> P.Ctx:
    return P.Ctx(pin.PanelPaths.default(), root=src.parent)


def files_of(src: Path) -> dict[str, bytes]:
    return {p.relative_to(src).as_posix(): p.read_bytes() for p in sorted(src.rglob("*")) if p.is_file() and p.name != ".DS_Store"}


def problems_of(ctx: P.Ctx, src: Path) -> list[str]:
    """The panel's own check of the source site (schemas, hashes, seals, frozen files, privacy).  The public check runs on the copy, after the filter."""
    return P.check_site(ctx)


def snapshot_day(site: Path) -> str:
    """The latest pass in a site, as YYYY-MM-DD, read from data/days/index.js."""
    text = (site / "data" / "days" / "index.js").read_text(encoding="utf-8")
    m = re.search(r'"latest":"(\d{4})(\d{2})(\d{2})"', text)
    if not m:
        raise ExportRefusal(f"{site}: no latest pass in data/days/index.js")
    return "-".join(m.groups())


def export(src: Path, dest: Path, *, ctx=None, problems=problems_of) -> tuple[int, int]:
    """Make the saved example in ``dest`` (replacing it) if there is no problem; returns (files, bytes).

    The panel's own check runs on the source site; the copy itself is made by ``publish_live_panel.public_copy`` (the one function that makes every
    public copy): only the whitelisted files, no observation, score or 0-6 h emission, the mode flag ``data-static`` and the list of public screens."""
    src, dest = Path(src), Path(dest)
    if not (src / "index.html").is_file():
        raise ExportRefusal(f"{src}: not a panel site (no index.html)")
    ctx = make_ctx(src) if ctx is None else ctx  # ONE context for the source check and for the copy (the owner check needs it)
    if ctx is not L.NO_OWNER_CHECK and Path(ctx.site).resolve() != src.resolve():
        raise ExportRefusal(f"the context is of {ctx.site}, not of the source site {src}")
    bad = problems(ctx, src)
    if bad:
        raise ExportRefusal("not exported, the panel check found: " + "; ".join(bad))
    snapshot_day(src)  # a site with no latest pass is refused here
    try:
        n, size, _ = L.public_copy(src, dest, mode="static", max_mb=L.MAX_MB_STATIC, ctx=ctx)
    except L.PublicRefusal as e:
        raise ExportRefusal(str(e)) from e
    return n, size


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

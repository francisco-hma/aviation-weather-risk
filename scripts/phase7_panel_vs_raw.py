"""Phase 7 panel: the file of the third column («against the raw ECMWF/NOAA ensemble»), see ``awr/panel/vs_raw.py``.

    phase7_panel_vs_raw.py build   # results/phase7/panel/{served,evidence}.json + result files -> results/phase7/panel/vs_raw.json
    phase7_panel_vs_raw.py check   # vs_raw.json must equal what ``build`` would write (nothing by hand)
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from awr import panel_cells as pcell  # noqa: E402
from awr.panel import vs_raw  # noqa: E402
from awr.prospective_common import REPO, RESULTS  # noqa: E402

PANEL = RESULTS / "panel"


def generate(panel: Path = PANEL) -> str:
    served, evidence = (json.loads((panel / f"{n}.json").read_text()) for n in ("served", "evidence"))
    return pcell.dumps(vs_raw.build(REPO, served, evidence))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["build", "check"])
    ap.add_argument("--out", type=Path, default=PANEL)
    a = ap.parse_args(argv)
    path = a.out / "vs_raw.json"
    text = generate(a.out)
    if a.cmd == "build":
        path.write_text(text)
        print(f"{len(json.loads(text)['cells'])} cells -> {path}")
        return 0
    if not path.is_file() or path.read_text() != text:
        print(f"refused: {path} differs from the generated file: edited by hand or stale", file=sys.stderr)
        return 2
    print(f"{path}: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Phase 7 panel: the «Model performance» file, see ``awr/panel/perf_final.py``.

    phase7_panel_perf_final.py build   # results/phase7/panel/served.json + result files -> results/phase7/panel/perf_final.json
    phase7_panel_perf_final.py check   # perf_final.json must equal what ``build`` would write (nothing by hand)
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from awr import panel_cells as pcell  # noqa: E402
from awr.panel import perf_final  # noqa: E402
from awr.prospective_common import REPO, RESULTS  # noqa: E402

PANEL = RESULTS / "panel"


def generate(panel: Path = PANEL) -> str:
    served = json.loads((panel / "served.json").read_text())
    return pcell.dumps(perf_final.build(REPO, served))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["build", "check"])
    ap.add_argument("--out", type=Path, default=PANEL)
    a = ap.parse_args(argv)
    path = a.out / "perf_final.json"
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

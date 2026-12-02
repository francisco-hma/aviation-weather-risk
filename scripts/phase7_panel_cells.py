"""Phase 7, block M6: generate (or check) the cells of the panel from the served hash (plan v4, section 10).

    phase7_panel_cells.py build   # results/phase7/panel/{served,evidence}.json -> cells.json and cells.md
    phase7_panel_cells.py check   # cells.json must equal what ``build`` would write (no cell by hand)

``served.json`` and ``evidence.json`` are written by the coordinator and by the evaluator at each opening; this
script never invents either.  See ``awr/panel_cells.py`` for their format and the rules of the two fields.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from awr import panel_cells as pcell  # noqa: E402
from awr.prospective_common import ProspectiveError  # noqa: E402


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", choices=["build", "check"])
    p.add_argument("--served", type=Path, default=pcell.SERVED_PATH)
    p.add_argument("--evidence", type=Path, default=pcell.EVIDENCE_PATH)
    p.add_argument("--out", type=Path, default=pcell.CELLS_PATH)
    a = p.parse_args(argv)
    try:
        if a.cmd == "check":
            pcell.check_cells(a.out, a.served, a.evidence)
            print(f"{a.out}: ok")
            return 0
        cells = pcell.build_from_files(a.served, a.evidence)
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(pcell.dumps(cells))
        a.out.with_suffix(".md").write_text(pcell.render_markdown(cells))
        print(f"{len(cells['cells'])} cells -> {a.out}")
        return 0
    except ProspectiveError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

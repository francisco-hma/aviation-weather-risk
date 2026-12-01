"""README.md and docs/crosswind.md: every result figure comes from results/phase1.

1. Rendering the documents from results/phase1 must leave them unchanged (no stale or
   hand-edited number inside a generated region).
2. Hand-written text (outside generated regions) may not contain decimal numbers or
   percentages other than fixed definitions (render_readme.STATIC_NUMBERS).
"""
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import render_readme as R  # noqa: E402

pytestmark = pytest.mark.skipif(not (R.RES / "summary.json").is_file(), reason="no phase-1 results")


def test_documents_match_results():
    d = R.load()
    v = R.values(d)
    b = R.blocks(d, v)
    for path in R.TARGETS:
        text = path.read_text()
        assert R.render(text, v, b) == text, f"{path.name} is stale: run scripts/render_readme.py"


@pytest.mark.parametrize("path", R.TARGETS, ids=lambda p: p.name)
def test_no_hand_written_figures(path):
    found = R.static_numbers(path.read_text())
    assert not found, f"{path.name}: figures outside generated regions: {found[:10]}"


def test_static_number_detector():
    text = "BSS +0.44 [0.40, 0.48] and 17.9 % here; grid 0.25 deg; version 12.1.2; 95 % interval\n" \
           "<!--v:x-->0.33<!--/v--> <!-- BEGIN t -->\n1.5 %\n<!-- END t -->"
    assert R.static_numbers(text) == ["+0.44", "0.40", "0.48", "17.9 %"]


def test_unknown_placeholder_fails():
    with pytest.raises(KeyError):
        R.render("<!--v:nope-->1<!--/v-->", {}, {})

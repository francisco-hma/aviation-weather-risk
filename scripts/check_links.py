"""Fail if a relative link in README*, docs/*.md or examples/ points to a file that does not exist.

Checks Markdown links ``[text](path)`` and ``[text](path#anchor)`` (the file only, not the anchor) and HTML
``href="..."`` / ``src="..."`` attributes. External links (http, https, mailto) and pure anchors are ignored.
Code blocks and inline code are skipped. Usage: python scripts/check_links.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MD_LINK = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
HTML_LINK = re.compile(r"""(?:href|src)=["']([^"']+)["']""")
FENCE = re.compile(r"^\s*(```|~~~)")


def files() -> list[Path]:
    out = sorted(ROOT.glob("README*.md")) + sorted((ROOT / "docs").glob("*.md")) + sorted((ROOT / "examples").rglob("*.md"))
    return out


def targets(text: str):
    in_code = False
    for n, line in enumerate(text.splitlines(), 1):
        if FENCE.match(line):
            in_code = not in_code
            continue
        if in_code:
            continue
        line = re.sub(r"`[^`]*`", "", line)
        for m in list(MD_LINK.finditer(line)) + list(HTML_LINK.finditer(line)):
            yield n, m.group(1)


def main() -> int:
    bad = []
    for f in files():
        for n, t in targets(f.read_text(encoding="utf-8")):
            if re.match(r"^(https?:|mailto:|#|data:|\{|<)", t) or "{{" in t:
                continue
            path = t.split("#", 1)[0].split("?", 1)[0]
            if path and not (f.parent / path).resolve().exists():
                bad.append(f"{f.relative_to(ROOT)}:{n}: {t}")
    for b in bad:
        print("BROKEN", b)
    print(f"{len(files())} files checked, {len(bad)} broken relative links")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

"""Writes the three private Kaggle kernels of the development extraction under ``kaggle/sat_extract/build/``.

    ~/.venvs/awr/bin/python kaggle/sat_extract/build.py            # first session
    ~/.venvs/awr/bin/python kaggle/sat_extract/build.py --resume   # later ones: each kernel reads its own output
    kaggle kernels push -p kaggle/sat_extract/build/part1          # and part2, part3

Nothing is uploaded here.  No credential is read or written.
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import subprocess
import sys
import zipfile
from datetime import timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

from awr.nowcast import sat_extract as sx  # noqa: E402
from awr.nowcast.sat_latency import iso  # noqa: E402

PARTS = 3
_IMPORTS = ("import sys, awr.nowcast.sat_extract, awr.nowcast.sat_store\n"
            "print('\\n'.join(m.__file__ for n, m in sys.modules.items() if n == 'awr' or n.startswith('awr.')))")


def periods() -> list[tuple[str, str]]:
    """The development period in three equal runs of whole days."""
    first, last = sx.window("dev")
    days = (last - first).days + 1
    edges = [first + timedelta(days=days * k // PARTS) for k in range(PARTS + 1)]
    return [(iso(a), iso(b - timedelta(minutes=30))) for a, b in zip(edges, edges[1:], strict=False)]


def code_zip() -> str:
    """The ``awr`` modules the extraction imports, and nothing else."""
    out = subprocess.run([sys.executable, "-c", _IMPORTS], cwd=REPO, check=True, capture_output=True, text=True)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(Path(line) for line in out.stdout.split()):
            archive.write(path, path.relative_to(REPO))
    return base64.b64encode(buffer.getvalue()).decode()


def build(out: Path, coords: dict, user: str, resume: bool) -> list[Path]:
    template, code = (HERE / "kernel.py").read_text(), code_zip()
    folders = []
    for part, (start, end) in enumerate(periods(), 1):
        name = f"awr-sat-extract-{part}"
        folder = out / f"part{part}"
        folder.mkdir(parents=True, exist_ok=True)
        script = template
        for mark, value in (("__PART__", str(part)), ("__START__", start), ("__END__", end),
                            ("__COORDS__", json.dumps(coords)), ("__CODE__", code)):
            script = script.replace(mark, value)
        (folder / f"{name}.py").write_text(script)
        (folder / "kernel-metadata.json").write_text(json.dumps({
            "id": f"{user}/{name}", "title": name, "code_file": f"{name}.py", "language": "python",
            "kernel_type": "script", "is_private": "true", "enable_gpu": "false", "enable_internet": "true",
            "dataset_sources": [], "competition_sources": [],
            "kernel_sources": [f"{user}/{name}"] if resume else []}, indent=1) + "\n")
        folders.append(folder)
    return folders


def main() -> None:
    from phase8_sat_latency import site_inputs

    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--user", default="franciscoheras")
    p.add_argument("--resume", action="store_true")
    a = p.parse_args()
    for folder in build(HERE / "build", {k: list(v) for k, v in site_inputs()[0].items()}, a.user, a.resume):
        print(folder)


if __name__ == "__main__":
    main()

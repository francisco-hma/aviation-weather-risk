"""Writes the three private Kaggle kernels of the development extraction under ``kaggle/sat_extract/build/``.

    ~/.venvs/awr/bin/python kaggle/sat_extract/build.py            # first session
    ~/.venvs/awr/bin/python kaggle/sat_extract/build.py --resume   # later ones: each kernel reads its own output
    ~/.venvs/awr/bin/python kaggle/sat_extract/build.py --resume --flows 3 4 4   # 3 for the part with least left
    kaggle kernels push -p kaggle/sat_extract/build/part1          # and part2, part3
    ~/.venvs/awr/bin/python kaggle/sat_extract/build.py --parity --sessions <sessions.json>   # 24 fixed slots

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

from awr.config import DATA_DIR  # noqa: E402
from awr.nowcast import sat_extract as sx  # noqa: E402
from awr.nowcast import sat_pilot  # noqa: E402
from awr.nowcast.sat_latency import iso  # noqa: E402

PARTS = 3
FLOWS = (4, 4, 3)  # download flows of parts 1, 2 and 3: one connection each
# EUMETSAT allows 15 parallel connections per user; 2 are for the Mac's extraction and 2 for the live emitter/logger.
MAX_KERNEL_FLOWS = 15 - 2 - 2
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


def write_kernel(folder: Path, name: str, user: str, values: dict[str, str], resume: bool = False) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    script = (HERE / "kernel.py").read_text()
    for mark, value in values.items():
        script = script.replace(mark, value)
    (folder / f"{name}.py").write_text(script)
    (folder / "kernel-metadata.json").write_text(json.dumps({
        "id": f"{user}/{name}", "title": name, "code_file": f"{name}.py", "language": "python",
        "kernel_type": "script", "is_private": "true", "enable_gpu": "false", "enable_internet": "true",
        "dataset_sources": [], "competition_sources": [],
        "kernel_sources": [f"{user}/{name}"] if resume else []}, indent=1) + "\n")
    return folder


def build(out: Path, coords: dict, user: str, resume: bool, flows: tuple[int, ...] = FLOWS) -> list[Path]:
    if len(flows) != PARTS or min(flows) < 1 or sum(flows) > MAX_KERNEL_FLOWS:
        raise ValueError(f"flows: {PARTS} numbers of at least 1 that add up to at most {MAX_KERNEL_FLOWS}")
    code = code_zip()
    return [write_kernel(out / f"part{part}", f"awr-sat-extract-{part}", user, {
        "__PART__": str(part), "__START__": start, "__END__": end, "__FLOWS__": str(flows[part - 1]),
        "__COORDS__": json.dumps(coords), "__PARITY__": "None", "__KERNEL__": f"{user}/awr-sat-extract-{part}",
        "__ECCODES__": json.dumps(["eccodes>=2.50,<3"]), "__CODE__": code}, resume)
        for part, (start, end) in enumerate(periods(), 1)]


def parity_ids(data_dir: Path) -> dict[str, dict]:
    """The product ids the pilot used for its 24 fixed slots (2023-2024), the ones the Mac checks."""
    listing = json.loads((data_dir / "phase8" / "pilot" / "sat" / "listing.json").read_text())["ids"]
    return {slot: listing[slot] for slot in (iso(t) for t in sat_pilot.fixed_slots())}


def session_pins(sessions: list[dict]) -> list[str]:
    """The decoders every extraction session used (read from their logs; amendment A3.2), as exact requirements."""
    pins = []
    for name in ("eccodes", "eccodeslib"):
        used = {s["versions"].get(name) for s in sessions} - {None, "unknown"}
        if len(used) > 1:
            raise SystemExit(f"the sessions used several versions of {name}: {sorted(used)}")
        pins += [f"{name}=={v}" for v in used]
    if not pins or not pins[0].startswith("eccodes=="):
        raise SystemExit("the sessions do not say which eccodes they used")
    return pins


def build_parity(out: Path, coords: dict, user: str, ids: dict[str, dict], pins: list[str]) -> Path:
    return write_kernel(out / "parity", "awr-sat-parity", user, {
        "__PART__": '"parity"', "__START__": "", "__END__": "", "__COORDS__": json.dumps(coords),
        "__FLOWS__": "2",  # not used in parity mode, which crops 24 slots with the two flows of sat_extract
        "__PARITY__": json.dumps(ids), "__KERNEL__": f"{user}/awr-sat-parity",
        "__ECCODES__": json.dumps(pins), "__CODE__": code_zip()})


def main() -> None:
    from phase8_sat_latency import site_inputs

    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--user", default="franciscoheras")
    p.add_argument("--resume", action="store_true")
    p.add_argument("--flows", type=int, nargs=PARTS, default=FLOWS, metavar="N")
    p.add_argument("--parity", action="store_true", help="only the parity kernel")
    p.add_argument("--sessions", type=Path, help="with --parity: the extraction sessions of phase8_sat_branch.py")
    p.add_argument("--data-dir", type=Path, default=DATA_DIR)
    a = p.parse_args()
    coords = {k: list(v) for k, v in site_inputs()[0].items()}
    if a.parity:
        if not a.sessions:
            p.error("--parity needs --sessions")
        from phase8_sat_branch import read_sessions

        print(build_parity(HERE / "build", coords, a.user, parity_ids(a.data_dir),
                           session_pins(read_sessions(a.sessions)[0])))
        return
    for folder in build(HERE / "build", coords, a.user, a.resume, tuple(a.flows)):
        print(folder)


if __name__ == "__main__":
    main()

"""Writes what rung (d) needs in Kaggle: the private dataset of 2012-2024 and the private kernels.

    ~/.venvs/awr/bin/python kaggle/gru/build.py                    # the dataset, from the base table
    ~/.venvs/awr/bin/python kaggle/gru/build.py --check            # again, just before uploading
    ~/.venvs/awr/bin/python kaggle/gru/build.py --speed            # kernel that times random tensors
    ~/.venvs/awr/bin/python kaggle/gru/build.py --kernels --stage ladder [--resume]
    ~/.venvs/awr/bin/python kaggle/gru/build.py --kernels --stage secondary|refit --nstar wind=d,fog=e

The dataset and the training kernels refuse, before reading or writing anything, unless the guard of every official
fit passes (``phase8_refs.check_fit``) and the base table is the one of the G0 annex.  Exporting pins the fingerprint
of the dataset beside the units; ``--check``, the kernels and the import of their outputs take only that one.
Nothing is uploaded here; no credential is read or written.
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import shutil
import subprocess
import sys
import tempfile
import zipfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

import phase8_gru as mac  # noqa: E402
import phase8_ladder as ladder_cli  # noqa: E402

from awr.config import DATA_DIR  # noqa: E402
from awr.nowcast import gru, gru_data  # noqa: E402

OUT = DATA_DIR / "phase8/dev/gru_upload"
KERNEL_OUT = HERE / "build"
_MARK = "Kaggle script kernel of rung (d) (phase 8, T9)"  # first words of kernel.py
_IMPORTS = ("import sys, awr.nowcast.gru\n"
            "print('\\n'.join(m.__file__ for n, m in sys.modules.items() if n == 'awr' or n.startswith('awr.')))")


def code_zip() -> str:
    """The ``awr`` modules the training imports, and nothing else."""
    out = subprocess.run([sys.executable, "-c", _IMPORTS], cwd=REPO, check=True, capture_output=True, text=True)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(Path(line) for line in out.stdout.split()):
            archive.write(path, path.relative_to(REPO))
    return base64.b64encode(buffer.getvalue()).decode()


def _is_own(out: Path, stage: str) -> bool:
    """A folder this function wrote and nothing else: ``part1..``, each with exactly its script and its metadata."""
    if out.is_symlink() or not out.is_dir():
        return False
    parts = sorted(out.iterdir())
    if [p.name for p in parts] != [f"part{i}" for i in range(1, len(parts) + 1)] or len(parts) > gru.KERNELS:
        return False
    for number, folder in enumerate(parts, 1):
        name = "awr-gru-speed" if stage == "speed" else f"awr-gru-{stage}-{number}"
        if folder.is_symlink() or not folder.is_dir():
            return False
        files = list(folder.iterdir())
        if (sorted(f.name for f in files) != sorted([f"{name}.py", "kernel-metadata.json"])
                or any(f.is_symlink() or not f.is_file() for f in files)):
            return False
        try:
            meta = json.loads((folder / "kernel-metadata.json").read_text())
            if (meta["title"], meta["code_file"], meta["id"].split("/")[1]) != (name, f"{name}.py", name):
                return False
        except (ValueError, KeyError, IndexError, AttributeError, TypeError):
            return False
        if _MARK not in (folder / f"{name}.py").read_text(errors="replace")[:200]:
            return False
    return True


def write_kernels(out: Path, user: str, stage: str, todo: Sequence[Mapping], resume: bool = False,
                  speed: bool = False, dataset_sha256: str = "") -> list[Path]:
    """At most three kernels (specification 11), the jobs dealt in turn, each pinned to the exported dataset
    ``dataset_sha256``; one with ``speed``, without data.  ``out`` is replaced only if it is an earlier output of
    this function for the same stage, and only once the new one is written."""
    if not speed and not todo:
        raise SystemExit(f"no training of rung (d) in the stage {stage}")
    if not speed and not dataset_sha256:
        raise SystemExit("a training kernel needs the fingerprint of the exported dataset")
    if (out.exists() or out.is_symlink()) and not _is_own(out, stage):
        raise SystemExit(f"{out} holds something else than the kernels of {stage}: it is not replaced")
    template, code = (HERE / "kernel.py").read_text(), code_zip()
    parts = [[]] if speed else [todo[i::gru.KERNELS] for i in range(min(gru.KERNELS, len(todo)))]
    out.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{out.name}.new.", dir=out.parent))
    try:
        for part, mine in enumerate(parts, 1):
            name = "awr-gru-speed" if speed else f"awr-gru-{stage}-{part}"
            folder = staging / f"part{part}"
            folder.mkdir()
            config = json.dumps({"part": part, "jobs": list(mine), "speed": speed, "dataset_sha256": dataset_sha256})
            (folder / f"{name}.py").write_text(template.replace("__CONFIG__", config).replace("__CODE__", code))
            (folder / "kernel-metadata.json").write_text(json.dumps({
                "id": f"{user}/{name}", "title": name, "code_file": f"{name}.py", "language": "python",
                "kernel_type": "script", "is_private": "true", "enable_gpu": "false", "enable_internet": "true",
                "dataset_sources": [] if speed else [f"{user}/{gru_data.DATASET}"], "competition_sources": [],
                "kernel_sources": [f"{user}/{name}"] if resume else []}, indent=1) + "\n")
        if out.exists():
            old = Path(tempfile.mkdtemp(prefix=f".{out.name}.old.", dir=out.parent))
            out.replace(old)
            staging.replace(out)
            shutil.rmtree(old)
        else:
            staging.replace(out)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return [out / f"part{i}" for i in range(1, len(parts) + 1)]


def main(argv: Sequence[str] | None = None, verify: Callable | None = None, amendment: Path | None = None,
         canonical: tuple[Path, Path] | None = None) -> None:
    """``verify``, ``amendment`` and ``canonical`` are for tests only (see ``phase8_refs.check_fit``)."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="verify an upload folder already written")
    mode.add_argument("--kernels", action="store_true")
    mode.add_argument("--speed", action="store_true")
    parser.add_argument("--stage", choices=("ladder", "secondary", "refit"), default="ladder")
    parser.add_argument("--nstar", type=ladder_cli.parse_nstar)
    parser.add_argument("--resume", action="store_true", help="each kernel reads its own previous output")
    parser.add_argument("--user", default="franciscoheras")
    parser.add_argument("--kernel-dir", type=Path, default=KERNEL_OUT)
    parser.add_argument("--upload-dir", type=Path, default=OUT, help="the exported dataset")
    mac.add_guard_arguments(parser)
    args = parser.parse_args(argv)
    if args.check:
        if gru_data.identity(args.upload_dir) != mac.accepted_dataset(args.out):
            raise SystemExit(f"{args.upload_dir} is not the export accepted from the verified base table")
        print("upload folder: the accepted export, nothing of 2025 or later")
        return
    if args.speed:
        print(*write_kernels(args.kernel_dir / "speed", args.user, "speed", [], speed=True), sep="\n")
        return
    if args.kernels and args.stage != "ladder" and (args.nstar is None or set(ladder_cli.HAZARDS) - set(args.nstar)):
        parser.error(f"--stage {args.stage} needs --nstar for both hazards")
    tables, extra, satellite = mac.guard(args, verify, amendment, canonical)  # before anything is read or written
    if args.kernels:
        extra |= mac.accepted_dataset(args.out, extra)
        todo, _ = mac.plan(args.stage, args.out, extra, satellite, args.nstar)
        print(*write_kernels(args.kernel_dir / args.stage, args.user, args.stage, todo, args.resume,
                             dataset_sha256=extra["dataset_sha256"]), sep="\n")
        return
    gru_data.export(tables, args.upload_dir, verified=extra["base_table_sha256"], user=args.user,
                    record={key: extra[key] for key in gru_data.RECORD_KEYS})
    mac.pin_dataset(args.out, args.upload_dir, extra)
    size = sum(path.stat().st_size for path in args.upload_dir.iterdir())
    print(f"{args.upload_dir}: {size / 1e9:.2f} GB, nothing of 2025 or later")


if __name__ == "__main__":
    main()

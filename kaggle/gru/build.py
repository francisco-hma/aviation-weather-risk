"""Writes what rung (d) needs in Kaggle: the private dataset of 2012-2024 and the private kernels.

    ~/.venvs/awr/bin/python kaggle/gru/build.py                    # the dataset, from the base table
    ~/.venvs/awr/bin/python kaggle/gru/build.py --check            # again, just before uploading
    ~/.venvs/awr/bin/python kaggle/gru/build.py --speed            # kernel that times random tensors
    ~/.venvs/awr/bin/python kaggle/gru/build.py --kernels --stage ladder [--resume]
    ~/.venvs/awr/bin/python kaggle/gru/build.py --kernels --stage secondary|refit --nstar wind=d,fog=e

The dataset (and the kernels of ``secondary`` and ``refit``, which take configuration and epochs from the imported
units) refuse, before reading or writing anything, unless the guard of every official fit passes
(``phase8_refs.check_fit``) and the base table is the one of the G0 annex.  Nothing is uploaded here; no credential
is read or written.
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import shutil
import subprocess
import sys
import zipfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

import phase8_gru as mac  # noqa: E402
import phase8_ladder as ladder_cli  # noqa: E402

from awr.nowcast import gru, gru_data  # noqa: E402

KERNEL_OUT = HERE / "build"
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


def write_kernels(out: Path, user: str, stage: str, todo: Sequence[Mapping], resume: bool = False,
                  speed: bool = False, dataset_sha256: str = "") -> list[Path]:
    """At most three kernels (specification 11), the jobs dealt in turn, each pinned to the exported dataset
    ``dataset_sha256``; one with ``speed``, without data."""
    if not speed and not todo:
        raise SystemExit(f"no training of rung (d) in the stage {stage}")
    if not speed and not dataset_sha256:
        raise SystemExit("a training kernel needs the fingerprint of the exported dataset")
    template, code = (HERE / "kernel.py").read_text(), code_zip()
    parts = [[]] if speed else [todo[i::gru.KERNELS] for i in range(min(gru.KERNELS, len(todo)))]
    for old in out.glob("part*"):  # only what an earlier run of this function wrote
        if (old / "kernel-metadata.json").is_file():
            shutil.rmtree(old)
    folders = []
    for part, mine in enumerate(parts, 1):
        name = "awr-gru-speed" if speed else f"awr-gru-{stage}-{part}"
        folder = out / f"part{part}"
        folder.mkdir(parents=True)
        config = json.dumps({"part": part, "jobs": list(mine), "speed": speed, "dataset_sha256": dataset_sha256})
        (folder / f"{name}.py").write_text(template.replace("__CONFIG__", config).replace("__CODE__", code))
        (folder / "kernel-metadata.json").write_text(json.dumps({
            "id": f"{user}/{name}", "title": name, "code_file": f"{name}.py", "language": "python",
            "kernel_type": "script", "is_private": "true", "enable_gpu": "false", "enable_internet": "true",
            "dataset_sources": [] if speed else [f"{user}/{gru_data.DATASET}"], "competition_sources": [],
            "kernel_sources": [f"{user}/{name}"] if resume else []}, indent=1) + "\n")
        folders.append(folder)
    return folders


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
    mac.add_guard_arguments(parser)
    args = parser.parse_args(argv)
    if args.check:
        gru_data.check_export(args.upload_dir)
        print("upload folder: nothing of 2025 or later")
        return
    if args.speed:
        print(*write_kernels(args.kernel_dir / "speed", args.user, "speed", [], speed=True), sep="\n")
        return
    if args.kernels:
        extra, satellite = None, True
        if args.stage != "ladder":
            if args.nstar is None or set(ladder_cli.HAZARDS) - set(args.nstar):
                parser.error(f"--stage {args.stage} needs --nstar for both hazards")
            _, extra, satellite = mac.guard(args, verify, amendment, canonical)
        todo, _ = mac.plan(args.stage, args.out, extra, satellite, args.nstar)
        dataset = gru_data.identity(args.upload_dir) if extra is None else mac.dataset_identity(args.upload_dir, extra)
        print(*write_kernels(args.kernel_dir / args.stage, args.user, args.stage, todo, args.resume,
                             dataset_sha256=dataset["dataset_sha256"]), sep="\n")
        return
    tables, extra, _ = mac.guard(args, verify, amendment, canonical)  # before anything is read or written
    gru_data.export(tables, args.upload_dir, verified=extra["base_table_sha256"], user=args.user,
                    record={key: extra[key] for key in gru_data.RECORD_KEYS})
    size = sum(path.stat().st_size for path in args.upload_dir.iterdir())
    print(f"{args.upload_dir}: {size / 1e9:.2f} GB, nothing of 2025 or later")


if __name__ == "__main__":
    main()

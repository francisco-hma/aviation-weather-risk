"""Kaggle script kernel of rung (d) (phase 8, T9): a part of the trainings of one stage, on CPU.

TEMPLATE: ``build.py`` fills in the jobs and the code.  It needs no secret.  Its data is the private dataset of
2012-2024 and it refuses anything later.  One training at a time; the state is saved after every epoch and the
session stops itself before 9 h.  The next session finds the output of the previous one under /kaggle/input.
"""
import base64
import io
import json
import subprocess
import sys
import time
import zipfile
from pathlib import Path

STARTED = time.monotonic()

CONFIG = json.loads(r"""__CONFIG__""")
CODE = "__CODE__"
WORKING, INPUT = Path("/kaggle/working"), Path("/kaggle/input")
CODE_DIR = "/tmp/awr_code"

subprocess.run([sys.executable, "-m", "pip", "install", "-q", "torch==2.15.0",
                "--index-url", "https://download.pytorch.org/whl/cpu"], check=True)
zipfile.ZipFile(io.BytesIO(base64.b64decode(CODE))).extractall(CODE_DIR)
sys.path.insert(0, CODE_DIR)

from awr.nowcast import gru  # noqa: E402

if CONFIG["speed"]:  # random tensors: how fast this machine is, not a fit
    result = gru.measure_speed()
    print(json.dumps(result, indent=1))
    (WORKING / "speed.json").write_text(json.dumps(result, indent=1) + "\n")
else:
    data = [p.parent for p in INPUT.rglob("manifest.json") if (p.parent / "LEMD.parquet").is_file()]
    if len(data) != 1:
        raise SystemExit(f"{len(data)} datasets of the upload attached; exactly one is needed")
    code = gru.run_kernel(data[0], WORKING, INPUT, CONFIG["jobs"], dataset_sha256=CONFIG["dataset_sha256"],
                          started=STARTED, log=lambda message: print(message, flush=True))
    # Always a clean exit, so that the output is kept: what matters is this line.
    print(f"part {CONFIG['part']}:", {0: "FINISHED", 130: "TIME UP, run again"}[code])
    (WORKING / f"status_part{CONFIG['part']}.txt").write_text(f"{code}\n")

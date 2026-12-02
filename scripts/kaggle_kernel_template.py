"""Kaggle script-kernel template for `python -m awr.upper extract` (filled in by scripts/kaggle_upper.sh).

Placeholders (replaced by sed): __ARGS__ (extract arguments), __WORKERS__, __TIMEOUT_H__, __PIREP__ (1 = mount the
PIREP dataset and pass --pirep-dir).  Output: everything under /kaggle/working/data/upper plus the log.
Public NOAA GEFS (anonymous HTTPS): no secrets involved.
"""
import glob
import os
import platform
import re
import subprocess
import sys
import time

ARGS = "__ARGS__"
WORKERS = "__WORKERS__"
TIMEOUT_H = float("__TIMEOUT_H__")
PIREP = "__PIREP__" == "1"

print("python", platform.python_version(), "cpus", os.cpu_count(), flush=True)
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "gribberish==1.11.0", "certifi", "requests"], check=True)

init = glob.glob("/kaggle/input/**/awr/__init__.py", recursive=True)
code = os.path.dirname(os.path.dirname(init[0]))
env = dict(os.environ, AWR_DATA_DIR="/kaggle/working/data", PYTHONPATH=code)


def _resolve(tok: str) -> str:
    """``{in:NAME}`` -> path of the input file NAME found under /kaggle/input (e.g. awr-iagos-points)."""
    def one(m):
        hits = glob.glob(f"/kaggle/input/**/{m.group(1)}", recursive=True)
        if not hits:
            raise FileNotFoundError(m.group(1))
        return hits[0]
    return re.sub(r"\{in:([^}]+)\}", one, tok)


cmd = [sys.executable, "-m", "awr.upper", "extract", *[_resolve(t) for t in ARGS.split()], "--workers", WORKERS,
       "--max-gap", "0"]
if PIREP:
    pir = glob.glob("/kaggle/input/**/pirep/*.parquet", recursive=True) or glob.glob("/kaggle/input/**/*.parquet", recursive=True)
    cmd += ["--pirep-dir", os.path.dirname(pir[0])]
print(" ".join(cmd), flush=True)
t0 = time.time()
p = subprocess.Popen(cmd, cwd=code, env=env)
try:
    rc = p.wait(timeout=TIMEOUT_H * 3600)
except subprocess.TimeoutExpired:
    p.terminate()
    rc = p.wait(timeout=120)
    print("stopped by time limit (resumable)", flush=True)
print("exit", rc, "elapsed_h", round((time.time() - t0) / 3600, 2), flush=True)
subprocess.run("du -sh /kaggle/working/data; find /kaggle/working/data -type f | head -50", shell=True)

"""Kaggle script-kernel template of the G0 pilot (filled in by ``scripts/kaggle_upper.sh g0push``).

Placeholders (sed): __ARGS__ (module and arguments after ``python -m``, e.g. ``awr.g0_pilot run --workers 12`` or
``awr.upper extract --job icing_cat --points {pts} ...``), __TIMEOUT_H__.  Tokens in the arguments: ``{pts}`` = the
2023-2024 PIREP positions of the dataset, ``{in:NAME}`` = any file NAME of the mounted datasets, ``{out}`` = the
output folder of ``awr.g0_pilot`` (/kaggle/working/g0).
Mounts the dataset ``awr-g0-pilot`` (awr/, the PIREP positions 2023-2024: lat, lon, time only, and init lists).
Public NOAA GEFS (anonymous HTTPS): no secrets involved.  Output: /kaggle/working/g0 (passes.jsonl, meta.json, log).
"""
import glob
import os
import platform
import re
import subprocess
import sys
import time

ARGS = "__ARGS__"
TIMEOUT_H = float("__TIMEOUT_H__")

T0 = time.time()
print("python", platform.python_version(), "cpus", os.cpu_count(), flush=True)
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "gribberish==1.11.0", "certifi", "requests"], check=True)

init = glob.glob("/kaggle/input/**/awr/__init__.py", recursive=True)
code = os.path.dirname(os.path.dirname(init[0]))
points = glob.glob("/kaggle/input/**/g0_points.parquet", recursive=True)[0]
env = dict(os.environ, AWR_DATA_DIR="/kaggle/working/data", PYTHONPATH=code, G0_STARTUP_S=str(round(time.time() - T0, 1)))


def _resolve(tok):
    tok = tok.replace("{pts}", points).replace("{out}", "/kaggle/working/g0")

    def one(m):
        return glob.glob(f"/kaggle/input/**/{m.group(1)}", recursive=True)[0]
    return re.sub(r"\{in:([^}]+)\}", one, tok)


t0 = time.time()
rc = 0
for part in ARGS.split(" ;; "):  # several commands in sequence share the one time limit
    cmd = [sys.executable, "-m", *[_resolve(t) for t in part.split()]]
    print(" ".join(cmd), flush=True)
    left = TIMEOUT_H * 3600 - (time.time() - t0)
    p = subprocess.Popen(cmd, cwd=code, env=env)
    try:
        rc = p.wait(timeout=max(left, 1))
    except subprocess.TimeoutExpired:
        p.terminate()
        rc = p.wait(timeout=120)
        print("stopped by time limit (resumable)", flush=True)
        break
print("exit", rc, "elapsed_h", round((time.time() - t0) / 3600, 2), flush=True)
subprocess.run("du -sh /kaggle/working; find /kaggle/working -maxdepth 3 | head -40", shell=True)

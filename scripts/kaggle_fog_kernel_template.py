"""Kaggle script-kernel template for `python -m awr.sources.dynamical_fog extract` (filled in by kaggle_upper.sh fogpush).

Placeholders: __JOB__ (J1..J7), __START__, __END__, __WORKERS__, __TIMEOUT_H__.  Output: /kaggle/working/data/ens_fog.
Public dynamical.org archives (anonymous): no secrets involved.
"""
import glob
import os
import platform
import subprocess
import sys
import time

JOB, START, END, WORKERS, TIMEOUT_H = "__JOB__", "__START__", "__END__", "__WORKERS__", float("__TIMEOUT_H__")
print("python", platform.python_version(), "cpus", os.cpu_count(), flush=True)
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "icechunk==2.4.0", "zarr==3.4.2", "xarray==2026.9.0",
                "pystac==1.16.1", "numcodecs==0.17.1", "certifi", "requests", "pyarrow", "pandas"], check=True)
init = glob.glob("/kaggle/input/**/awr/__init__.py", recursive=True)
code = os.path.dirname(os.path.dirname(init[0]))
env = dict(os.environ, AWR_DATA_DIR="/kaggle/working/data", PYTHONPATH=code)
cmd = [sys.executable, "-m", "awr.sources.dynamical_fog", "extract", "--job", JOB, "--workers", WORKERS, "--end", END]
if START != "-":
    cmd += ["--start", START]
print(" ".join(cmd), flush=True)
t0 = time.time()
p = subprocess.Popen(cmd, cwd=code, env=env)
try:
    rc = p.wait(timeout=TIMEOUT_H * 3600)
except subprocess.TimeoutExpired:
    p.terminate(); rc = p.wait(timeout=120); print("stopped by time limit (resumable)", flush=True)
print("exit", rc, "elapsed_h", round((time.time() - t0) / 3600, 2), flush=True)
subprocess.run("du -sh /kaggle/working/data; find /kaggle/working/data -type f | wc -l", shell=True)

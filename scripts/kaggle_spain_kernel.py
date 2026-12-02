"""Kaggle script-kernel template for `scripts/fetch_spain_airports.py ens` (filled in by scripts/kaggle_spain.sh).

Placeholders: __MODEL__ (ifs|gefs|aifs, or a comma list run one after another, e.g. ifs,aifs), __START__ (- = model default), __END__, __WORKERS__, __TIMEOUT_H__.
Output: /kaggle/working/data/{ens,ens_fog}/... (same layout as the Mac).  Public dynamical.org archives
(anonymous S3/HTTPS): no secrets involved.  The code comes from the private dataset awr-spain-code
(a minimal copy of awr/ + scripts/fetch_spain_airports.py staged by `kaggle_spain.sh code`).
"""
import glob
import os
import platform
import subprocess
import sys
import time

MODEL, START, END, WORKERS, TIMEOUT_H = "__MODEL__", "__START__", "__END__", "__WORKERS__", float("__TIMEOUT_H__")
print("python", platform.python_version(), "cpus", os.cpu_count(), flush=True)
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "icechunk==2.4.0", "zarr==3.4.2", "xarray==2026.9.0",
                "pystac==1.16.1", "numcodecs==0.17.1", "certifi", "requests", "pyarrow", "pandas==3.1.1"], check=True)
init = glob.glob("/kaggle/input/**/awr/__init__.py", recursive=True)
code = os.path.dirname(os.path.dirname(init[0]))
env = dict(os.environ, AWR_DATA_DIR="/kaggle/working/data", PYTHONPATH=code)
t0 = time.time()
rc = 0
for model in MODEL.split(","):
    cmd = [sys.executable, os.path.join(code, "scripts", "fetch_spain_airports.py"), "ens", "--model", model,
           "--workers", WORKERS, "--end", END]
    if START != "-":
        cmd += ["--start", START]
    print(" ".join(cmd), flush=True)
    p = subprocess.Popen(cmd, cwd=code, env=env)
    try:
        rc = p.wait(timeout=max(60.0, TIMEOUT_H * 3600 - (time.time() - t0)))
    except subprocess.TimeoutExpired:
        p.terminate(); rc = p.wait(timeout=120); print("stopped by time limit (resumable)", flush=True)
        break
print("exit", rc, "elapsed_h", round((time.time() - t0) / 3600, 2), flush=True)
subprocess.run("du -sh /kaggle/working/data; find /kaggle/working/data -type f | wc -l", shell=True)

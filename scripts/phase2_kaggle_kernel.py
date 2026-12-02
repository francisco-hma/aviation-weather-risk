"""Kaggle script kernel for the phase-2 confirmatory run (filled in by scripts/phase2_kaggle.sh).

Placeholders (replaced by sed): __ARGS__ (arguments of scripts/phase2_postprocess.py), __TIMEOUT_H__,
__MERGE__ (1 = scoring job: the cached fits of the fit kernels, mounted as kernel sources, are reused),
__SMOKE__ (1 = development smoke test of the whole path with --quick; never part of the confirmatory run).
Inputs: private datasets awr-phase2-code (awr/, scripts/, docs/phase2_protocol.md, freeze.json) and
awr-phase2-data (metar/ and ens/ for LEMD and LEMG). No secrets involved; no network needed.
Output: /kaggle/working/run (cache/, models/, results/, img/, logs/).
"""
import glob
import json
import os

os.environ["CUDA_VISIBLE_DEVICES"] = ""  # CPU only, also on GPU machines: results must not depend on hardware
import platform
import shutil
import subprocess
import sys
import time

ARGS = "__ARGS__"
TIMEOUT_H = float("__TIMEOUT_H__")
MERGE = "__MERGE__" == "1"
SMOKE = "__SMOKE__" == "1"  # development check: --quick, fit-only then scoring from the cache; not confirmatory

print("python", platform.python_version(), "cpus", os.cpu_count(), flush=True)
# Same pandas major as the development environment (pandas 3: datetime resolution handling differs).
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "pandas==3.1.1", "lightgbm==4.7.0"], check=True)
code_in = os.path.dirname(os.path.dirname(os.path.dirname(
    glob.glob("/kaggle/input/**/awr/postprocess/__init__.py", recursive=True)[0])))
data_in = os.path.dirname(os.path.dirname(glob.glob("/kaggle/input/**/metar/LEMD.parquet", recursive=True)[0]))
code, data, run = "/kaggle/tmp/code", "/kaggle/tmp/data", "/kaggle/working/run"
shutil.copytree(code_in, code, ignore=shutil.ignore_patterns("__pycache__"))
os.makedirs(data, exist_ok=True)
for sub in ("metar", "ens"):
    shutil.copytree(os.path.join(data_in, sub), os.path.join(data, sub))
subprocess.run(f"ls {code} {code}/scripts; cd {data} && find . -type f | wc -l", shell=True)
env = dict(os.environ, CUDA_VISIBLE_DEVICES="", AWR_DATA_DIR=data, PYTHONPATH=code, AWR_THREADS="4", OMP_NUM_THREADS="4",
           MKL_NUM_THREADS="4", PYTHONUNBUFFERED="1")
subprocess.run([sys.executable, "-c", "import lightgbm, torch, sklearn, scipy, pandas, numpy; "
                "print('lightgbm', lightgbm.__version__, 'torch', torch.__version__, 'sklearn', sklearn.__version__, "
                "'scipy', scipy.__version__, 'pandas', pandas.__version__, 'numpy', numpy.__version__)"], env=env)
hw = subprocess.run([sys.executable, "-c", "import json, os, torch, pandas, lightgbm, numpy, scipy, sklearn, platform; "
                     "print(json.dumps({'cuda_visible_devices': os.environ.get('CUDA_VISIBLE_DEVICES'), "
                     "'torch_cuda_available': torch.cuda.is_available(), 'device': 'cpu', 'cpus': os.cpu_count(), "
                     "'python': platform.python_version(), 'torch': torch.__version__, 'pandas': pandas.__version__, "
                     "'lightgbm': lightgbm.__version__, 'numpy': numpy.__version__, 'scipy': scipy.__version__, "
                     "'sklearn': sklearn.__version__}))"], env=env, capture_output=True, text=True).stdout
os.makedirs(os.path.join(run, "logs"), exist_ok=True)
rec = dict(json.loads(hw), kernel=os.environ.get("KAGGLE_KERNEL_RUN_TYPE", "kaggle"), args=ARGS, merge=MERGE, smoke=SMOKE,
           gpu_machine=os.path.exists("/usr/bin/nvidia-smi"))
open(os.path.join(run, "logs", "hardware.json"), "w").write(json.dumps(rec, indent=1))
print("hardware:", rec, flush=True)
assert not rec["torch_cuda_available"], "CUDA must be hidden"
cmd = [sys.executable, "scripts/phase2_postprocess.py", *ARGS.split(), "--run-dir", run]
if not SMOKE:
    cmd += ["--freeze", os.path.join(code, "freeze.json"), "--confirmatory"]
else:
    r0 = subprocess.run([*cmd, "--quick", "--fit-only", "--no-figures"], cwd=code, env=env)
    print("smoke fit exit", r0.returncode, flush=True)
    cmd += ["--quick", "--reuse", "--no-save-models"]
if MERGE:
    caches = sorted({os.path.dirname(p) for p in glob.glob("/kaggle/input/**/cache/run_*.pkl", recursive=True)})
    print("cached fits:", caches, flush=True)
    cmd += ["--reuse", "--no-save-models", "--cache-from", *caches]
print(" ".join(cmd), flush=True)
t0 = time.time()
p = subprocess.Popen(cmd, cwd=code, env=env)
try:
    rc = p.wait(timeout=TIMEOUT_H * 3600)
except subprocess.TimeoutExpired:
    p.terminate()
    rc = p.wait(timeout=120)
    print("stopped by time limit", flush=True)
print("exit", rc, "elapsed_h", round((time.time() - t0) / 3600, 2), flush=True)
subprocess.run(f"du -sh {run}; find {run} -type f | head -80", shell=True)

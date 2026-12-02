"""Kaggle script kernel of the phase-4 IAGOS development stage (filled in by scripts/phase4_iagos_kaggle.sh).

Placeholder: __REPS__ (learning-curve repetitions; empty = the plan's 10).  Inputs: private datasets
awr-p4iagos-code (the code files pinned by the freeze, checked here against files.sha256) and
awr-p4iagos-dev (the files of dev_manifest.json, checked by --develop-run before reading; development flights only).  No secret, no network beyond pip.  Output: /kaggle/working/run.
"""
import glob
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import time

os.environ["CUDA_VISIBLE_DEVICES"] = ""
REPS = "__REPS__"
print("python", platform.python_version(), "cpus", os.cpu_count(), flush=True)
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "pandas==3.1.1", "lightgbm==4.7.0",
                "scikit-learn==1.9.1"], check=True)
code_in = os.path.dirname(glob.glob("/kaggle/input/**/files.sha256", recursive=True)[0])
pins = dict(reversed(line.split("  ", 1)) for line in open(os.path.join(code_in, "files.sha256")).read().split("\n") if line)
for rel, h in pins.items():  # the uploaded code must be the frozen code, before anything runs
    if hashlib.sha256(open(os.path.join(code_in, rel), "rb").read()).hexdigest() != h:
        sys.exit(f"{rel} differs from the frozen pin")
subprocess.run("find /kaggle/input -maxdepth 5 | head -60", shell=True)
hits = glob.glob("/kaggle/input/**/dev_manifest.json", recursive=True)
if not hits:  # a zipped folder that was not extracted
    for z in glob.glob("/kaggle/input/**/dev*.zip", recursive=True):
        shutil.unpack_archive(z, "/kaggle/tmp/devzip")
    hits = glob.glob("/kaggle/tmp/devzip/**/dev_manifest.json", recursive=True)
dev_in = os.path.dirname(hits[0])
code, data, run = "/kaggle/tmp/code", "/kaggle/tmp/data", "/kaggle/working/run"
shutil.copytree(code_in, code, ignore=shutil.ignore_patterns("__pycache__"))
os.makedirs(data, exist_ok=True)
os.makedirs(run, exist_ok=True)
env = dict(os.environ, AWR_DATA_DIR=data, PYTHONPATH=code, OMP_NUM_THREADS="1", MKL_NUM_THREADS="1",
           PYTHONUNBUFFERED="1")
hw = subprocess.run([sys.executable, "-c", "import json, torch, pandas, numpy, sklearn, scipy, platform; "
                     "print(json.dumps({'python': platform.python_version(), 'torch': torch.__version__, "
                     "'pandas': pandas.__version__, 'numpy': numpy.__version__, 'sklearn': sklearn.__version__, "
                     "'scipy': scipy.__version__, 'cuda': torch.cuda.is_available()}))"],
                    env=env, capture_output=True, text=True).stdout
open(os.path.join(run, "kaggle_hardware.json"), "w").write(json.dumps(dict(json.loads(hw), cpus=os.cpu_count()), indent=1))
cmd = [sys.executable, "scripts/phase4_iagos.py", "--develop-run", dev_in, "--out", run]
if REPS.strip():
    cmd += ["--reps", REPS.strip()]
print(" ".join(cmd), flush=True)
t0 = time.time()
rc = subprocess.run(cmd, cwd=code, env=env).returncode
print("exit", rc, "elapsed_min", round((time.time() - t0) / 60, 1), flush=True)
for f in glob.glob(os.path.join(data, "logs", "*.log")):
    shutil.copy(f, "/kaggle/working/")

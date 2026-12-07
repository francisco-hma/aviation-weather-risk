"""Kaggle script kernel: one third of the 2020-10-15 .. 2024-12-31 extraction of MSG CLM/CTH crops (phase 8, T6b).

TEMPLATE: ``build.py`` fills in the part, its period, the airport coordinates and the code.  The EUMETSAT key comes
from the Kaggle secrets EUMDAC_KEY and EUMDAC_SECRET and is never written or printed.  The session stops itself after
11 h; the next one finds the output of the previous one under /kaggle/input and goes on.  Only 2024 and earlier.
"""
import base64
import io
import shutil
import subprocess
import sys
import threading
import zipfile
from pathlib import Path

PART, START, END = __PART__, "__START__", "__END__"  # noqa: F821
COORDS = __COORDS__  # noqa: F821
CODE = "__CODE__"
SESSION_S = 11 * 3600
SHARD = 336  # a week per file: a kernel output holds a limited number of files
WORKING, INPUT = Path("/kaggle/working"), Path("/kaggle/input")

subprocess.run([sys.executable, "-m", "pip", "install", "-q", "eumdac==4.0.0", "eccodes>=2.50,<3"], check=True)
zipfile.ZipFile(io.BytesIO(base64.b64decode(CODE))).extractall("/tmp/awr_code")
sys.path.insert(0, "/tmp/awr_code")

from kaggle_secrets import UserSecretsClient  # noqa: E402

from awr.nowcast import sat_extract as sx  # noqa: E402
from awr.nowcast.sat_latency import parse  # noqa: E402
from awr.nowcast.sat_store import Store  # noqa: E402

secrets = UserSecretsClient()
CREDENTIALS = (secrets.get_secret("EUMDAC_KEY"), secrets.get_secret("EUMDAC_SECRET"))

# Resume: bring the parts and the index of the previous session (own output or a dataset made of it).
for found in sorted(INPUT.rglob("sat_extract/index/dev")):
    previous = found.parents[2]  # the phase8 folder
    for name in ("dev", "sat_extract"):
        for source in (previous / name).rglob("*"):
            if source.is_file():  # contents only: the input is mounted read-only
                target = WORKING / "phase8" / source.relative_to(previous)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
    print("resuming from", previous)

stop = threading.Event()
threading.Timer(SESSION_S, stop.set).start()
work, lister = sx.store_workers(lambda: Store(20, credentials=CREDENTIALS), COORDS, Path("/tmp/awr_pixels"),
                                sx.output_root(WORKING, "dev") / ".work")
code = sx.run("dev", WORKING, list(COORDS), work, lister=lister, start=parse(START), end=parse(END), shard=SHARD,
              stop=stop, log=lambda message: print(message, flush=True))
# Always a clean exit, so that the output is kept: what matters is this line.
print(f"part {PART}:", {0: "FINISHED", 1: "FAILED SLOTS LEFT, run again", 130: "TIME UP, run again"}.get(code, code))
(WORKING / f"status_part{PART}.txt").write_text(f"{code}\n")
sys.stdout.flush()
import os  # noqa: E402

os._exit(0)  # the timer thread must not keep the session open

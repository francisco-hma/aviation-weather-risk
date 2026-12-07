"""Kaggle script kernel: one third of the 2020-10-15 .. 2024-12-31 extraction of MSG CLM/CTH crops (phase 8, T6b).

TEMPLATE: ``build.py`` fills in the part, its period, the airport coordinates and the code.  The EUMETSAT key comes
from the Kaggle secrets EUMDAC_KEY and EUMDAC_SECRET and is never written or printed.  The session stops itself after
11 h; the next one finds the output of the previous one under /kaggle/input and goes on.  Only 2024 and earlier.
"""
import base64
import io
import os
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


def session() -> int:
    secrets = UserSecretsClient()
    credentials = (secrets.get_secret("EUMDAC_KEY"), secrets.get_secret("EUMDAC_SECRET"))

    # Resume: one checkpoint (own output or a dataset made of it), only what its manifest declares, checked first.
    checkpoints = sorted(INPUT.rglob("sat_extract/manifest/dev"))
    if len(checkpoints) > 1:
        raise RuntimeError("more than one checkpoint attached")
    for found in checkpoints:
        print("resuming from", found.parents[2], sx.import_checkpoint(found.parents[2], WORKING, parse(START),
                                                                      parse(END), COORDS))

    stop = threading.Event()
    timer = threading.Timer(SESSION_S, stop.set)
    timer.daemon = True
    timer.start()
    work, lister = sx.store_workers(lambda: Store(20, credentials=credentials), COORDS, Path("/tmp/awr_pixels"),
                                    sx.output_root(WORKING, "dev") / ".work")
    return sx.run("dev", WORKING, COORDS, work, lister=lister, start=parse(START), end=parse(END), shard=SHARD,
                  stop=stop, log=lambda message: print(message, flush=True))


def child() -> None:
    """The extraction, in a process of its own: a network call stuck past its limit ends it with 75 (sat_store._hung)
    and the parent still cleans up and writes the status."""
    code = 1
    try:
        code = session()
    except Exception as e:  # noqa: BLE001 - no traceback: it could quote the token
        print("session failed:", sx.describe("kernel", e))
    finally:  # never runs the parent's epilogue, whatever is raised
        sys.stdout.flush()
        os._exit(code)


def supervised() -> int:
    sys.stdout.flush()
    pid = os.fork()
    if pid == 0:
        child()
    code = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
    out = sx.output_root(WORKING, "dev")
    shutil.rmtree(out / ".work", ignore_errors=True)  # what a child ended at once leaves behind
    for leftover in out.glob("*/.*.tmp"):
        leftover.unlink()
    return code


code = supervised()
# Always a clean exit, so that the output is kept: what matters is this line.
print(f"part {PART}:", {0: "FINISHED", 1: "SLOTS LEFT, run again", 3: "EXHAUSTED SLOTS LEFT, ask for help",
                        75: "NETWORK CALL HUNG, run again (resumes)", 130: "TIME UP, run again"}.get(code, code))
(WORKING / f"status_part{PART}.txt").write_text(f"{code}\n")

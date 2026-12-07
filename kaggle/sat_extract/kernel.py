"""Kaggle script kernel: one third of the 2020-10-15 .. 2024-12-31 extraction of MSG CLM/CTH crops (phase 8, T6b).

TEMPLATE: ``build.py`` fills in the part, its period, the airport coordinates and the code.  The EUMETSAT key comes
from the Kaggle secrets EUMDAC_KEY and EUMDAC_SECRET and is never written or printed.  The session stops itself after
11 h; the next one finds the output of the previous one under /kaggle/input and goes on.  Only 2024 and earlier.
"""
import base64
import io
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

PART, START, END = __PART__, "__START__", "__END__"  # noqa: F821
COORDS = __COORDS__  # noqa: F821
PARITY = __PARITY__  # noqa: F821  None, or {slot: product ids}: only those slots, for the parity with the Mac
CODE = "__CODE__"
KERNEL, ECCODES = "__KERNEL__", __ECCODES__  # noqa: F821  parity pins the decoders of the sessions
SESSION_S = 11 * 3600
FLOWS = __FLOWS__  # noqa: F821 - one connection each; build.py keeps the three kernels within the limit
MARGIN_S = 1800  # past the session limit the parent no longer trusts the worker to end by itself
STUCK, NOT_RESTORED = 124, 125
SHARD = 336  # a week per file: a kernel output holds a limited number of files
WORKING, INPUT = Path("/kaggle/working"), Path("/kaggle/input")
CODE_DIR = "/tmp/awr_code"
RESTORED = Path(CODE_DIR) / "restored"  # made by the worker once the checkpoint is whole in the output

# The extraction, in a fresh interpreter (a forked one could inherit a lock held by a thread and hang before any timer
# of its own): a network call stuck past its limit ends it with 75 (sat_store._hung) and the parent still cleans up and
# writes the status.  The key reaches it in its environment only.
WORKER = """
import json
import os
import sys
import threading
from pathlib import Path

CONFIG = json.loads(sys.argv[1])
sys.path.insert(0, CONFIG["code"])

from awr.nowcast import sat_extract as sx
from awr.nowcast.sat_latency import parse
from awr.nowcast.sat_store import Store


def session():
    credentials = (os.environ.pop("EUMDAC_KEY"), os.environ.pop("EUMDAC_SECRET"))
    working, coords = Path(CONFIG["working"]), CONFIG["coords"]
    if CONFIG["parity"]:  # a few slots and no checkpoint
        Path(CONFIG["restored"]).touch()
        scratch = Path("/tmp/awr_parity_work")
        scratch.mkdir(parents=True, exist_ok=True)
        work, _ = sx.store_workers(lambda: Store(20, credentials=credentials), coords, Path("/tmp/awr_pixels"), scratch)
        return sx.extract_slots(working, CONFIG["parity"], coords, work, CONFIG["kernel"])
    start, end = parse(CONFIG["start"]), parse(CONFIG["end"])

    # Resume: one checkpoint (own output or a dataset made of it), only what its manifest declares, checked first.
    checkpoints = sorted(Path(CONFIG["input"]).rglob("sat_extract/manifest/dev"))
    if len(checkpoints) > 1:
        raise RuntimeError("more than one checkpoint attached")
    for found in checkpoints:
        print("resuming from", found.parents[2], sx.import_checkpoint(found.parents[2], working, start, end, coords))
    Path(CONFIG["restored"]).touch()

    stop = threading.Event()
    timer = threading.Timer(CONFIG["session_s"], stop.set)
    timer.daemon = True
    timer.start()
    work, lister = sx.store_workers(lambda: Store(20, credentials=credentials), coords, Path("/tmp/awr_pixels"),
                                    sx.output_root(working, "dev") / ".work")
    return sx.run("dev", working, coords, work, lister=lister, start=start, end=end, shard=CONFIG["shard"],
                  flows=CONFIG["flows"], step_down=True, stop=stop, log=lambda message: print(message, flush=True))


def main():
    code = 1
    try:
        code = session()
    except Exception as e:  # no traceback: it could quote the token
        print("session failed:", sx.describe("kernel", e))
    finally:
        sys.stdout.flush()
        os._exit(code)


main()
"""

subprocess.run([sys.executable, "-m", "pip", "install", "-q", "eumdac==4.0.0", *ECCODES], check=True)
zipfile.ZipFile(io.BytesIO(base64.b64decode(CODE))).extractall(CODE_DIR)
sys.path.insert(0, CODE_DIR)

from kaggle_secrets import UserSecretsClient  # noqa: E402

from awr.nowcast import sat_extract as sx  # noqa: E402

print("versions:", json.dumps(sx._versions()), flush=True)  # amendment A3.2: each session records its decoders


def work() -> int:
    """Runs the worker and waits for it no longer than the session limit plus the margin."""
    RESTORED.unlink(missing_ok=True)
    try:
        secrets = UserSecretsClient()
        env = {**os.environ, "EUMDAC_KEY": secrets.get_secret("EUMDAC_KEY"),
               "EUMDAC_SECRET": secrets.get_secret("EUMDAC_SECRET")}
        config = {"code": CODE_DIR, "working": str(WORKING), "input": str(INPUT), "start": START, "end": END,
                  "coords": COORDS, "shard": SHARD, "flows": FLOWS, "session_s": SESSION_S,
                  "restored": str(RESTORED), "parity": PARITY, "kernel": KERNEL}
        sys.stdout.flush()
        worker = subprocess.Popen([sys.executable, "-u", "-c", WORKER, json.dumps(config)], env=env)
    except Exception as e:  # noqa: BLE001 - no traceback: it could quote the key
        print("session failed:", sx.describe("kernel", e))
        return 1
    try:
        return worker.wait(timeout=SESSION_S + MARGIN_S)
    except subprocess.TimeoutExpired:
        worker.kill()
        try:
            worker.wait(timeout=60)
        except subprocess.TimeoutExpired:
            print("the killed worker has not ended yet")
        return STUCK


def clean() -> None:
    """What a worker ended at once leaves behind.  A file that cannot be removed does not cost the status."""
    out = sx.output_root(WORKING, "dev")
    shutil.rmtree(out / ".work", ignore_errors=True)
    for leftover in out.glob("*/.*.tmp"):
        try:
            leftover.unlink()
        except OSError as e:
            print("cleanup failed:", type(e).__name__)


code = work()
clean()
if code and not RESTORED.exists():  # this output may be empty or half copied
    print("the worker ended with", code, "before the checkpoint was restored")
    code = NOT_RESTORED
# Always a clean exit, so that the output is kept: what matters is this line.
print(f"part {PART}:", {0: "FINISHED", 1: "SLOTS LEFT, run again", 3: "EXHAUSTED SLOTS LEFT, ask for help",
                        75: "NETWORK CALL HUNG, run again (resumes)", STUCK: "WORKER STUCK, killed, run again (resumes)",
                        NOT_RESTORED: "CHECKPOINT NOT RESTORED, do not resume from this output: attach the last valid "
                                      "checkpoint again",
                        130: "TIME UP, run again"}.get(code, code))
(WORKING / f"status_part{PART}.txt").write_text(f"{code}\n")

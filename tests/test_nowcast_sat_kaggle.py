"""The generated Kaggle kernels: private, no credential in the code, the three parts cover the development period once
and the embedded code imports on its own."""
import base64
import hashlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import textwrap
import zipfile
from pathlib import Path

import numpy as np
import pytest

from awr.nowcast import sat_extract as sx
from awr.nowcast.sat_latency import parse

BUILD = Path(__file__).resolve().parent.parent / "kaggle" / "sat_extract" / "build.py"


def load():
    spec = importlib.util.spec_from_file_location("sat_kaggle_build", BUILD)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_three_parts_cover_development_once():
    got = [t for a, b in load().periods() for t in sx.slots(parse(a), parse(b))]
    assert got == sx.slots(*sx.window("dev"))
    sizes = [len(sx.slots(parse(a), parse(b))) for a, b in load().periods()]
    assert max(sizes) - min(sizes) <= 48


def test_kernels_are_private_self_contained_and_hold_no_key(tmp_path, monkeypatch):
    monkeypatch.setenv("EUMDAC_KEY", "sentinel-key-value")
    monkeypatch.setenv("EUMDAC_SECRET", "sentinel-secret-value")
    folders = load().build(tmp_path, {"LEMD": [40.47, -3.56]}, "someone", resume=False)
    assert len(folders) == 3
    for folder in folders:
        meta = json.loads((folder / "kernel-metadata.json").read_text())
        assert meta["is_private"] == "true" and meta["kernel_sources"] == []
        script = (folder / meta["code_file"]).read_text()
        compile(script, meta["code_file"], "exec")
        assert 'get_secret("EUMDAC_KEY")' in script and 'get_secret("EUMDAC_SECRET")' in script
        assert not re.search(r"__[A-Z]+__", script) and ".eumdac" not in script
        assert "sentinel-" not in script
    packed = zipfile.ZipFile(io.BytesIO(base64.b64decode(re.search(r'CODE = "([^"]+)"', script)[1])))
    assert not any(b"sentinel-" in packed.read(name) for name in packed.namelist())
    packed.extractall(tmp_path / "code")
    code = (f"import sys; sys.path.insert(0, {str(tmp_path / 'code')!r})\n"
            "import awr.nowcast.sat_extract as sx, awr.nowcast.sat_latency, awr.nowcast.sat_store\n"
            f"assert sx.__file__.startswith({str(tmp_path / 'code')!r})")
    subprocess.run([sys.executable, "-I", "-c", code], check=True, cwd=tmp_path)
    resumed = load().build(tmp_path / "again", {}, "someone", resume=True)
    assert json.loads((resumed[0] / "kernel-metadata.json").read_text())["kernel_sources"] == [
        "someone/awr-sat-extract-1"]


def test_the_flows_of_each_kernel_fit_the_ceiling_and_change_nothing_else(tmp_path):
    def scripts(name, **kw):
        folders = load().build(tmp_path / name, {}, "someone", resume=True, **kw)
        return [(f / f"awr-sat-extract-{n}.py").read_text() for n, f in enumerate(folders, 1)]

    default, other = scripts("default"), scripts("other", flows=(3, 4, 4))
    assert [int(re.search(r"^FLOWS = (\d+)", s, re.M)[1]) for s in default] == [4, 4, 3]
    assert [int(re.search(r"^FLOWS = (\d+)", s, re.M)[1]) for s in other] == [3, 4, 4]

    def without(script):  # the code zip carries the time of the files, not of the build
        return re.sub(r"^FLOWS = \d+", "", script, flags=re.M)

    assert [without(s) for s in default] == [without(s) for s in other]  # same periods, same code
    for flows in ((4, 4, 4), (4, 4), (4, 7, 0)):
        with pytest.raises(ValueError):
            load().build(tmp_path / "no", {}, "someone", resume=True, flows=flows)
    assert not (tmp_path / "no").exists()


COORDS = {"LEMD": (40.47, -3.56)}


def checkpoint(root, slots_absent=()):
    """A real previous output: two or three slots of the first part, made by the extraction itself."""
    def work(slot, ids):
        if slot in slots_absent:
            return {"slot": slot, "status": "absent"}
        return {"slot": slot, "status": "ok", "record": {
            "clm": np.zeros((1, 15, 15), np.uint8), "cth": np.zeros((1, 7, 7), np.float32),
            "pixel_rc": np.zeros((1, 2), np.int32),
            "meta": {"slot": slot, "present": ["CLM", "CTH"], "catalogued": ["CLM", "CTH"]}}}

    end = "2020-10-15T01:00:00Z" if slots_absent else "2020-10-15T00:30:00Z"
    sx.run("dev", root, COORDS, work, lister=lambda t: {}, start=parse("2020-10-15T00:00:00Z"), end=parse(end),
           resources=lambda p: (1e12, 1e12), log=lambda m: None)
    return root / "phase8"


def listed(root):
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


def test_only_what_the_manifest_declares_is_restored(tmp_path):
    previous = checkpoint(tmp_path / "old")
    for stray in ("custody/sat/2025-01/part-x.npz", "dev/metar/LEMD.parquet", "dev/sat/2020-10/notes.txt",
                  "sat_extract/secret.txt"):
        (previous / stray).parent.mkdir(parents=True, exist_ok=True)
        (previous / stray).write_text("not ours")
    start, end = sx.window("dev")
    assert sx.import_checkpoint(previous, tmp_path / "new", start, end, COORDS) == {"parts": 1, "lost": 0}
    files = listed(tmp_path / "new" / "phase8")
    assert len(files) == 4 and files[0].startswith("dev/sat/2020-10/part-")
    assert files[1:] == ["sat_extract/checkpoint/dev.json", "sat_extract/index/dev/2020-10.jsonl",
                         "sat_extract/manifest/dev/2020-10.jsonl"]
    assert len(sx.read_parts(tmp_path / "new", "dev")) == 2


def test_a_damaged_part_is_left_out_and_a_foreign_checkpoint_writes_nothing(tmp_path):
    previous = checkpoint(tmp_path / "old")
    (part,) = previous.glob("dev/sat/*/part-*.npz")
    part.write_bytes(b"damaged")
    start, end = sx.window("dev")
    assert sx.import_checkpoint(previous, tmp_path / "new", start, end, COORDS) == {"parts": 0, "lost": 1}
    assert len(sx.coverage(tmp_path / "new", "dev", sx.slots(start, parse("2020-10-15T00:30:00Z")))["pending"]) == 2
    index = previous / "sat_extract" / "index" / "dev" / "2020-10.jsonl"
    good = index.read_text()
    for bad in ('{"slot": "2025-01-01T00:00:00Z", "status": "absent"}', '{"slot": "2020-10-15T00:00:00Z"}',
                '{"id": "a", "slot": "2020-10-15T00:00:00Z", "status": "absent", "value": 3}'):
        index.write_text(good + bad + "\n")
        with pytest.raises(ValueError):
            sx.import_checkpoint(previous, tmp_path / "other", start, end, COORDS)
    index.write_text(good)
    with pytest.raises(ValueError):  # the slots belong to another third
        sx.import_checkpoint(previous, tmp_path / "other", parse("2023-01-01T00:00:00Z"), end, COORDS)
    assert not (tmp_path / "other").exists()


def kernel_script(tmp_path):
    folder = load().build(tmp_path / "build", {"LEMD": [40.47, -3.56]}, "someone", resume=True)[0]
    script = (folder / "awr-sat-extract-1.py").read_text()
    script = script.replace("/kaggle/working", str(tmp_path / "working")).replace("/kaggle/input", str(tmp_path / "input"))
    return script.replace("/tmp/awr_code", str(tmp_path / "code"))


def run_kernel(script, monkeypatch, tmp_path, fake):
    """The kernel as Kaggle runs it.  The worker is a fresh interpreter, so ``fake`` is source that it executes just
    before ``main()``; it reports through files."""

    class Secrets:
        def get_secret(self, name):
            return f"value-of-{name}"

    (tmp_path / "fake.py").write_text(textwrap.dedent(fake))
    assert script.count("\nmain()\n") == 1
    script = script.replace("\nmain()\n", f"\nexec(open({str(tmp_path / 'fake.py')!r}).read())\nmain()\n")
    monkeypatch.setitem(sys.modules, "kaggle_secrets", type(sys)("kaggle_secrets"))
    sys.modules["kaggle_secrets"].UserSecretsClient = Secrets
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: None)
    monkeypatch.setattr(sys, "path", list(sys.path))
    exec(compile(script, "kernel", "exec"), {"__name__": "__main__"})


def test_a_session_resumes_and_keeps_the_key_and_error_messages_to_itself(tmp_path, monkeypatch, capfd):
    script, working = kernel_script(tmp_path), tmp_path / "working"
    checkpoint(tmp_path / "input" / "old")
    asked = tmp_path / "asked.jsonl"
    fake = f"""
    def Store(timeout, credentials):
        return list(credentials)

    def store_workers(make, *a):
        global given
        given = make()
        return None, None

    def fake_run(set_name, data_dir, airports, work, **kw):
        with open({str(asked)!r}, "a") as fh:
            fh.write(json.dumps([set_name, list(airports), sx.iso(kw["start"]), kw["shard"], kw["flows"], kw["step_down"], given, sys.argv,
                                 sorted(k for k in os.environ if k.startswith("EUMDAC")), sx.__file__]) + "\\n")
        if len(open({str(asked)!r}).read().splitlines()) > 1:
            raise RuntimeError("Bearer value-of-token")
        return 130

    sx.store_workers, sx.run = store_workers, fake_run
    """
    run_kernel(script, monkeypatch, tmp_path, fake)
    ((*call, given, argv, left_in_env, module),) = [json.loads(line) for line in asked.read_text().splitlines()]
    assert call == ["dev", ["LEMD"], "2020-10-15T00:00:00Z", 336, 4, True]
    assert given == ["value-of-EUMDAC_KEY", "value-of-EUMDAC_SECRET"]  # through the environment of the worker,
    assert "value-of" not in json.dumps(argv) and left_in_env == []  # not argv, and not kept there
    assert not any(k.startswith("EUMDAC") for k in os.environ)  # nor in the environment of the kernel
    assert module.startswith(str(tmp_path / "code"))  # the bundled modules
    assert not [p for p in tmp_path.rglob("*") if p.is_file() and p.name != "asked.jsonl"
                and b"value-of-EUMDAC" in p.read_bytes()]
    assert len(sx.read_parts(working, "dev")) == 2
    assert (working / "status_part1.txt").read_text() == "130\n"
    run_kernel(script, monkeypatch, tmp_path, fake)
    out = capfd.readouterr().out
    assert "TIME UP" in out and "type=RuntimeError" in out and "value-of" not in out
    assert (working / "status_part1.txt").read_text() == "1\n"


HANGS = """
def hangs(set_name, data_dir, airports, work, **kw):
    out = sx.output_root(data_dir, "dev")
    (out / ".work").mkdir(parents=True, exist_ok=True)
    (out / ".work" / "CLM.zip").write_bytes(b"half")
    (out / "2020-10" / ".part-x.npz.tmp").write_bytes(b"half")
    os._exit(75)  # what sat_store._hung does

sx.run = hangs
"""


def test_a_child_ended_by_the_hang_exit_still_leaves_a_clean_resumable_output(tmp_path, monkeypatch, capfd):
    script, working = kernel_script(tmp_path), tmp_path / "working"
    checkpoint(tmp_path / "input" / "old")
    run_kernel(script, monkeypatch, tmp_path, HANGS)
    out = sx.output_root(working, "dev")
    assert (working / "status_part1.txt").read_text() == "75\n"
    assert "run again (resumes)" in capfd.readouterr().out
    assert not (out / ".work").exists() and not list(out.glob("*/.*.tmp"))
    assert len(sx.read_parts(working, "dev")) == 2  # what the previous session saved is still the output


def short_deadline(script):
    assert "SESSION_S = 11 * 3600\n" in script and "MARGIN_S = 1800 " in script
    return script.replace("SESSION_S = 11 * 3600\n", "SESSION_S = 4\n").replace("MARGIN_S = 1800 ", "MARGIN_S = 4 ")


STICKS = """
import signal, time

def stick(*a, **k):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    open(PID, "w").write(str(os.getpid()))
    time.sleep(120)
"""


def test_a_worker_that_never_ends_is_killed_at_the_deadline_and_reported(tmp_path, monkeypatch, capfd):
    script, working = short_deadline(kernel_script(tmp_path)), tmp_path / "working"
    checkpoint(tmp_path / "input" / "old")
    pid = tmp_path / "pid"
    # The session ignores its stop event and SIGTERM: only the parent can end it.
    run_kernel(script, monkeypatch, tmp_path, f"PID = {str(pid)!r}\n" + STICKS + "sx.run = stick\n")
    with pytest.raises(ProcessLookupError):  # killed and reaped
        os.kill(int(pid.read_text()), 0)
    assert (working / "status_part1.txt").read_text() == "124\n"
    out = capfd.readouterr().out
    assert "run again (resumes)" in out and "do not resume" not in out


@pytest.mark.parametrize(("cut", "copied"), [
    ("sx.import_checkpoint = stick", 0),  # before the first write
    ("sx._append_lines = stick", 1),  # the part is there, its index and manifest are not
    ("def fails(*a):\n    raise OSError('disk')\nsx._append_lines = fails", 1),
])
def test_an_output_cut_before_the_checkpoint_was_restored_is_not_to_be_resumed(tmp_path, monkeypatch, capfd, cut,
                                                                              copied):
    script, working = short_deadline(kernel_script(tmp_path)), tmp_path / "working"
    checkpoint(tmp_path / "input" / "old")
    working.mkdir()  # Kaggle's exists
    (tmp_path / "code").mkdir()
    (tmp_path / "code" / "restored").write_text("")  # a marker of an earlier run does not count
    run_kernel(script, monkeypatch, tmp_path, f"PID = {str(tmp_path / 'pid')!r}\n" + STICKS + cut + "\n")
    out = sx.output_root(working, "dev")
    assert len(list(out.glob("*/part-*.npz"))) == copied
    assert not list((working / "phase8" / "sat_extract").rglob("*.jsonl"))
    assert (working / "status_part1.txt").read_text() == "125\n"
    log = capfd.readouterr().out
    assert "do not resume from this output" in log and "last valid checkpoint" in log and "run again" not in log


def test_a_failing_cleanup_still_writes_the_status(tmp_path, monkeypatch, capfd):
    script, working = kernel_script(tmp_path), tmp_path / "working"
    checkpoint(tmp_path / "input" / "old")
    real, tried = Path.unlink, []

    def unlink(path, *a, **k):
        if path.name.endswith(".tmp"):
            tried.append(path.name)
            raise PermissionError("value-of-nothing: the message is not logged")
        real(path, *a, **k)

    monkeypatch.setattr(Path, "unlink", unlink)  # of the kernel only: the worker is another interpreter
    run_kernel(script, monkeypatch, tmp_path, HANGS.replace(
        "os._exit(75)", '(out / "2020-10" / ".part-y.npz.tmp").write_bytes(b"half"); os._exit(75)'))
    assert sorted(tried) == [".part-x.npz.tmp", ".part-y.npz.tmp"]  # one failure does not stop the next
    assert (working / "status_part1.txt").read_text() == "75\n"
    out = capfd.readouterr().out
    assert "PermissionError" in out and "value-of" not in out


def seen(root):
    return sx.coverage(root, "dev", sx.slots(parse("2020-10-15T00:00:00Z"), parse("2020-10-15T01:00:00Z")))


def test_importing_again_or_after_an_interruption_adds_no_observation(tmp_path, monkeypatch):
    absent = "2020-10-15T01:00:00Z"
    previous = checkpoint(tmp_path / "old", slots_absent=(absent,))
    index = previous / "sat_extract" / "index" / "dev" / "2020-10.jsonl"
    once = [line for line in index.read_text().splitlines() if absent not in line]
    once.append(next(line for line in index.read_text().splitlines() if absent in line))  # seen absent only once
    index.write_text("\n".join(once) + "\n")
    start, end = sx.window("dev")
    real = sx._append_lines

    def dies_at_the_index(path, rows):
        if path.parent.parent.name == "index":
            raise OSError("power cut")
        real(path, rows)

    monkeypatch.setattr(sx, "_append_lines", dies_at_the_index)
    with pytest.raises(OSError):
        sx.import_checkpoint(previous, tmp_path / "new", start, end, COORDS)
    monkeypatch.setattr(sx, "_append_lines", real)
    for _ in range(3):
        sx.import_checkpoint(previous, tmp_path / "new", start, end, COORDS)
    assert seen(tmp_path / "new")["pending"] == [absent] and len(seen(tmp_path / "new")["complete"]) == 2
    rows = (tmp_path / "new" / "phase8" / "sat_extract" / "index" / "dev" / "2020-10.jsonl").read_text()
    assert len(rows.splitlines()) == 3
    assert len(list((tmp_path / "new" / "phase8" / "sat_extract" / "manifest" / "dev" / "2020-10.jsonl")
                    .read_text().splitlines())) == 1


def rewrite(previous, **changes):
    """Change the arrays of the only part and declare it consistently."""
    (part,) = previous.glob("dev/sat/*/part-*.npz")
    with np.load(part) as data:
        arrays = {k: data[k] for k in data.files}
    for key, change in changes.items():
        arrays[key] = change(arrays[key])
    np.savez_compressed(part, **arrays)
    manifest = previous / "sat_extract" / "manifest" / "dev" / "2020-10.jsonl"
    row = json.loads(manifest.read_text())
    row["sha256"], row["size"] = hashlib.sha256(part.read_bytes()).hexdigest(), part.stat().st_size
    manifest.write_text(json.dumps(row) + "\n")


def other_state(metas):
    first = json.loads(str(metas[0]))
    first["present"] = first["catalogued"] = ["CLM"]
    return np.array([json.dumps(first), str(metas[1])])


@pytest.mark.parametrize("changes", [
    {"airports": lambda a: np.array(["LEMG"])},
    {"clm": lambda a: a[:, :, :11, :11]},
    {"cth": lambda a: a.astype(np.float64)},
    {"meta": other_state},
])
def test_a_checkpoint_of_something_else_is_refused_before_any_write(tmp_path, changes):
    previous = checkpoint(tmp_path / "old")
    rewrite(previous, **changes)
    with pytest.raises(ValueError):
        sx.import_checkpoint(previous, tmp_path / "new", *sx.window("dev"), COORDS)
    assert not (tmp_path / "new").exists()


def test_a_checkpoint_bound_to_other_coordinates_is_refused(tmp_path):
    previous = checkpoint(tmp_path / "old")
    with pytest.raises(ValueError):
        sx.import_checkpoint(previous, tmp_path / "new", *sx.window("dev"), {"LEMD": (40.0, -3.56)})
    assert not (tmp_path / "new").exists()


def test_a_part_excluded_after_its_row_is_not_imported(tmp_path):
    previous = checkpoint(tmp_path / "old")
    manifest = previous / "sat_extract" / "manifest" / "dev" / "2020-10.jsonl"
    (name,) = [json.loads(line)["part"] for line in manifest.read_text().splitlines()]
    sx.exclude_part(previous.parent, "dev", name, json.loads(manifest.read_text()))  # an I/O error, then readable again
    start, end = sx.window("dev")
    assert sx.import_checkpoint(previous, tmp_path / "new", start, end, COORDS) == {"parts": 0, "lost": 1}
    assert not list(sx.output_root(tmp_path / "new", "dev").glob("*/part-*"))
    assert len(seen(tmp_path / "new")["pending"]) == 3  # its index observations were left out too

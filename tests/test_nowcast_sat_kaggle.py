"""The generated Kaggle kernels: private, no credential in the code, the three parts cover the development period once
and the embedded code imports on its own."""
import base64
import importlib.util
import io
import json
import re
import subprocess
import sys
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


def test_kernels_are_private_self_contained_and_hold_no_key(tmp_path):
    folders = load().build(tmp_path, {"LEMD": [40.47, -3.56]}, "someone", resume=False)
    assert len(folders) == 3
    for folder in folders:
        meta = json.loads((folder / "kernel-metadata.json").read_text())
        assert meta["is_private"] == "true" and meta["kernel_sources"] == []
        script = (folder / meta["code_file"]).read_text()
        compile(script, meta["code_file"], "exec")
        assert 'get_secret("EUMDAC_KEY")' in script and 'get_secret("EUMDAC_SECRET")' in script
        assert not re.search(r"__[A-Z]+__", script) and ".eumdac" not in script
    packed = zipfile.ZipFile(io.BytesIO(base64.b64decode(re.search(r'CODE = "([^"]+)"', script)[1])))
    packed.extractall(tmp_path / "code")
    code = (f"import sys; sys.path.insert(0, {str(tmp_path / 'code')!r})\n"
            "import awr.nowcast.sat_extract as sx, awr.nowcast.sat_store\n"
            f"assert sx.__file__.startswith({str(tmp_path / 'code')!r})")
    subprocess.run([sys.executable, "-I", "-c", code], check=True, cwd=tmp_path)
    resumed = load().build(tmp_path / "again", {}, "someone", resume=True)
    assert json.loads((resumed[0] / "kernel-metadata.json").read_text())["kernel_sources"] == [
        "someone/awr-sat-extract-1"]


def checkpoint(root):
    """A real previous output: two slots of the first part, made by the extraction itself."""
    def work(slot, ids):
        return {"slot": slot, "status": "ok", "record": {
            "clm": np.zeros((1, 15, 15), np.uint8), "cth": np.zeros((1, 7, 7), np.float32),
            "pixel_rc": np.zeros((1, 2), np.int32), "meta": {"slot": slot, "present": ["CLM", "CTH"]}}}

    start = parse("2020-10-15T00:00:00Z")
    assert sx.run("dev", root, ["LEMD"], work, lister=lambda t: {}, start=start, end=parse("2020-10-15T00:30:00Z"),
                  resources=lambda p: (1e12, 1e12), log=lambda m: None) == 0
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
    assert sx.import_checkpoint(previous, tmp_path / "new", start, end) == {"parts": 1, "lost": 0}
    files = listed(tmp_path / "new" / "phase8")
    assert len(files) == 3 and files[0].startswith("dev/sat/2020-10/part-")
    assert files[1:] == ["sat_extract/index/dev/2020-10.jsonl", "sat_extract/manifest/dev/2020-10.jsonl"]
    assert len(sx.read_parts(tmp_path / "new", "dev")) == 2


def test_a_damaged_part_is_left_out_and_a_foreign_checkpoint_writes_nothing(tmp_path):
    previous = checkpoint(tmp_path / "old")
    (part,) = previous.glob("dev/sat/*/part-*.npz")
    part.write_bytes(b"damaged")
    start, end = sx.window("dev")
    assert sx.import_checkpoint(previous, tmp_path / "new", start, end) == {"parts": 0, "lost": 1}
    assert len(sx.coverage(tmp_path / "new", "dev", sx.slots(start, parse("2020-10-15T00:30:00Z")))["pending"]) == 2
    index = previous / "sat_extract" / "index" / "dev" / "2020-10.jsonl"
    good = index.read_text()
    for bad in ('{"slot": "2025-01-01T00:00:00Z", "status": "absent"}', '{"slot": "2020-10-15T00:00:00Z"}',
                '{"slot": "2020-10-15T00:00:00Z", "status": "absent", "value": 3}'):
        index.write_text(good + bad + "\n")
        with pytest.raises(ValueError):
            sx.import_checkpoint(previous, tmp_path / "other", start, end)
    index.write_text(good)
    with pytest.raises(ValueError):  # the slots belong to another third
        sx.import_checkpoint(previous, tmp_path / "other", parse("2023-01-01T00:00:00Z"), end)
    assert not (tmp_path / "other").exists()


def test_a_session_resumes_and_keeps_the_key_and_error_messages_to_itself(tmp_path, monkeypatch, capsys):
    folder = load().build(tmp_path / "build", {"LEMD": [40.47, -3.56]}, "someone", resume=True)[0]
    script = (folder / "awr-sat-extract-1.py").read_text()
    working = tmp_path / "working"
    checkpoint(tmp_path / "input" / "old")
    script = script.replace("/kaggle/working", str(working)).replace("/kaggle/input", str(tmp_path / "input"))
    script = script.replace("/tmp/awr_code", str(tmp_path / "code"))
    asked = []

    class Secrets:
        def get_secret(self, name):
            return f"value-of-{name}"

    def fake_run(set_name, data_dir, airports, work, **kw):
        asked.append((set_name, airports, sx.iso(kw["start"]), kw["shard"]))
        if len(asked) > 1:
            raise RuntimeError("Bearer value-of-token")
        return 130

    monkeypatch.setitem(sys.modules, "kaggle_secrets", type(sys)("kaggle_secrets"))
    sys.modules["kaggle_secrets"].UserSecretsClient = Secrets
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: None)
    monkeypatch.setattr(sx, "run", fake_run)
    monkeypatch.setattr(sys, "path", list(sys.path))
    exec(compile(script, "kernel", "exec"), {"__name__": "__main__"})
    assert asked == [("dev", ["LEMD"], "2020-10-15T00:00:00Z", 336)]
    assert len(sx.read_parts(working, "dev")) == 2
    assert (working / "status_part1.txt").read_text() == "130\n"
    exec(compile(script, "kernel", "exec"), {"__name__": "__main__"})
    out = capsys.readouterr().out
    assert "TIME UP" in out and "type=RuntimeError" in out and "value-of" not in out

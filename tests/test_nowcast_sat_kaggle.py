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


def test_a_session_resumes_from_the_previous_output_and_keeps_the_key_to_itself(tmp_path, monkeypatch, capsys):
    folder = load().build(tmp_path / "build", {"LEMD": [40.47, -3.56]}, "someone", resume=True)[0]
    script = (folder / "awr-sat-extract-1.py").read_text()
    working, previous = tmp_path / "working", tmp_path / "input" / "old" / "phase8"
    for name in ("sat_extract/index/dev/2020-10.jsonl", "dev/sat/2020-10/part-a-1.npz"):
        (previous / name).parent.mkdir(parents=True, exist_ok=True)
        (previous / name).write_text(name)
        (previous / name).chmod(0o444)
    script = script.replace("/kaggle/working", str(working)).replace("/kaggle/input", str(tmp_path / "input"))
    script = script.replace("/tmp/awr_code", str(tmp_path / "code")).replace("os._exit(0)", "stop.set()")
    script = script.replace("threading.Timer(SESSION_S, stop.set).start()", "")
    asked = []

    class Secrets:
        def get_secret(self, name):
            return f"value-of-{name}"

    def fake_run(set_name, data_dir, airports, work, **kw):
        asked.append((set_name, airports, sx.iso(kw["start"]), kw["shard"]))
        return 130

    monkeypatch.setitem(sys.modules, "kaggle_secrets", type(sys)("kaggle_secrets"))
    sys.modules["kaggle_secrets"].UserSecretsClient = Secrets
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: None)
    monkeypatch.setattr(sx, "run", fake_run)
    monkeypatch.setattr(sys, "path", list(sys.path))
    exec(compile(script, "kernel", "exec"), {"__name__": "__main__"})
    assert asked == [("dev", ["LEMD"], "2020-10-15T00:00:00Z", 336)]
    assert (working / "phase8" / "dev" / "sat" / "2020-10" / "part-a-1.npz").exists()
    assert (working / "phase8" / "sat_extract" / "index" / "dev" / "2020-10.jsonl").exists()
    assert (working / "status_part1.txt").read_text() == "130\n"
    out = capsys.readouterr().out
    assert "TIME UP" in out and "value-of" not in out

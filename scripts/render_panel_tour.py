"""Record the short animated tour of the 72-hour panel shown under the README opener (docs/img/panel_tour*.gif).

Drives a headless Chrome over the DevTools pipe (stdlib only, no Playwright or Selenium) through the demo panel and assembles the
frames with ffmpeg (palettegen / paletteuse). The tour, ~18 s: summary map -> scrubbing the 72-hour timeline -> an airport
(LEMD) -> the flight LEMD to GCLP seen from the side and at five heights -> does it work? (reliability and two real days). Screens are reached by the
hash routes of the panel (``#s=flight&from=LEMD&to=GCLP``, see docs/panel.md); nothing is computed here, the GIF only shows the page.

    ~/.venvs/awr/bin/python scripts/render_panel_tour.py                 # both languages, docs/img/panel_tour{,.es}.gif
    ~/.venvs/awr/bin/python scripts/render_panel_tour.py --lang en --site /path/to/site/index.html

The site is the saved example of the project page (docs/site/panel, written by ``scripts/export_pages_demo.py``).  The same frames also make the
video of the project page and its still (docs/site/img/tour.{en,es}.{mp4,jpg}).
Chrome is started with a temporary ``--user-data-dir`` only (HOME is never changed) and with ``--use-mock-keychain`` so macOS
shows no keychain prompt; it is always killed at the end. Needs ffmpeg and Google Chrome (or CHROME=/path/to/chrome).
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DEFAULT_SITE = REPO / "docs" / "site" / "panel" / "index.html"
SITE_IMG = REPO / "docs" / "site" / "img"
OUT = REPO / "docs" / "img"
CHROME_CANDIDATES = ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "google-chrome", "chromium")
MAX_BYTES = 4_000_000  # README budget: under 4 MB
MAX_WIDTH = 800  # readable on GitHub and light

CAPTIONS = {
    "en": {"summary": "The next 72 hours at 12 Spanish airports", "slider": "Each curve is the risk, hour by hour",
           "airport": "Madrid: the wind across the runway, over its limit", "route": "Madrid to Gran Canaria: the hazards along the flight",
           "heights": "The same flight at five heights: which has less risk?",
           "perf": "Does it work? A day it got right and a false alarm"},
    "es": {"summary": "Las próximas 72 horas en 12 aeropuertos", "slider": "Cada curva es el riesgo, hora a hora",
           "airport": "Madrid: el viento cruzado supera el límite de la pista", "route": "De Madrid a Gran Canaria: los riesgos de la ruta",
           "heights": "El mismo vuelo a cinco alturas: ¿cuál tiene menos riesgo?",
           "perf": "¿Acierta? Un día que acertó y una falsa alarma"},
}


class Chrome:
    """A headless Chrome driven over ``--remote-debugging-pipe`` (messages are JSON ended by a NUL byte)."""

    def __init__(self, width: int, height: int, gpu: bool = False):
        exe = os.environ.get("CHROME") or next((c for c in CHROME_CANDIDATES if shutil.which(c) or Path(c).is_file()), None)
        if exe is None:
            raise SystemExit("Google Chrome not found (set CHROME=/path/to/chrome)")
        self.tmp = tempfile.mkdtemp(prefix="awr_tour_chrome_")
        to_chrome_r, self.to_chrome = os.pipe()
        self.from_chrome, from_chrome_w = os.pipe()

        def child_fds():  # Chrome reads its commands on fd 3 and writes its answers on fd 4
            hi_r, hi_w = os.dup(to_chrome_r), os.dup(from_chrome_w)  # out of the way of 3 and 4
            os.dup2(hi_r, 3)
            os.dup2(hi_w, 4)
            os.set_inheritable(3, True)
            os.set_inheritable(4, True)

        args = [exe, "--headless=new", f"--user-data-dir={self.tmp}", "--remote-debugging-pipe", "--no-first-run",
                "--no-default-browser-check", "--use-mock-keychain", "--password-store=basic", "--hide-scrollbars",
                "--mute-audio", "--force-device-scale-factor=1", "--ignore-gpu-blocklist",
                *(["--use-angle=metal"] if gpu else ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"]), f"--window-size={width},{height}", "about:blank"]
        self.proc = subprocess.Popen(args, preexec_fn=child_fds, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     start_new_session=True, pass_fds=(3, 4))
        os.close(to_chrome_r)
        os.close(from_chrome_w)
        self.next_id = 0
        self.waiting: dict[int, dict] = {}
        self.events: list[dict] = []
        self.wlock = threading.Lock()
        self.lock = threading.Lock()
        self.cond = threading.Condition(self.lock)
        self.on_event = None
        threading.Thread(target=self._reader, daemon=True).start()
        target = next(t for t in self.call("Target.getTargets")["targetInfos"] if t["type"] == "page")
        self.session = self.call("Target.attachToTarget", {"targetId": target["targetId"], "flatten": True})["sessionId"]
        self.call("Emulation.setDeviceMetricsOverride", {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": False},
                  session=True)
        self.call("Page.enable", session=True)

    def _reader(self):
        buf = b""
        while True:
            try:
                chunk = os.read(self.from_chrome, 1 << 20)
            except OSError:
                return
            if not chunk:
                return
            buf += chunk
            while b"\0" in buf:
                raw, buf = buf.split(b"\0", 1)
                msg = json.loads(raw)
                if "id" in msg:
                    with self.cond:
                        self.waiting[msg["id"]] = msg
                        self.cond.notify_all()
                elif self.on_event is not None:
                    self.on_event(msg)

    def send(self, msg: dict):
        with self.wlock:  # the reader thread acknowledges screencast frames while the main thread sends commands
            os.write(self.to_chrome, json.dumps(msg).encode() + b"\0")

    def call(self, method: str, params: dict | None = None, session: bool = False, timeout: float = 60.0) -> dict:
        with self.cond:
            self.next_id += 1
            i = self.next_id
        msg = {"id": i, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = self.session
        self.send(msg)
        end = time.time() + timeout
        with self.cond:
            while i not in self.waiting:
                if not self.cond.wait(timeout=max(0.0, end - time.time())) and time.time() >= end:
                    raise TimeoutError(method)
            ans = self.waiting.pop(i)
        if "error" in ans:
            raise RuntimeError(f"{method}: {ans['error']}")
        return ans.get("result", {})

    def js(self, expression: str):
        r = self.call("Runtime.evaluate", {"expression": expression, "returnByValue": True, "awaitPromise": True}, session=True)
        if "exceptionDetails" in r:
            raise RuntimeError(f"js: {r['exceptionDetails'].get('text')} in {expression[:80]}")
        return r["result"].get("value")

    def close(self):
        try:
            self.call("Browser.close", timeout=5)
        except Exception:
            pass
        try:
            os.killpg(self.proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(self.proc.pid, signal.SIGKILL)
        for fd in (self.to_chrome, self.from_chrome):
            try:
                os.close(fd)
            except OSError:
                pass
        shutil.rmtree(self.tmp, ignore_errors=True)


class Recorder:
    """Collects the frames the page paints (Page.startScreencast) with the time each one appeared."""

    def __init__(self, chrome: Chrome, folder: Path, width: int, height: int):
        self.chrome, self.folder = chrome, folder
        self.frames: list[tuple[float, Path]] = []
        chrome.on_event = self._event
        self.size = (width, height)

    def _event(self, msg: dict):
        if msg.get("method") != "Page.screencastFrame":
            return
        p = msg["params"]
        path = self.folder / f"f{len(self.frames):05d}.jpg"
        path.write_bytes(base64.b64decode(p["data"]))
        self.frames.append((time.time(), path))
        try:  # the acknowledgement lets Chrome send the next frame
            self.chrome.send({"id": 10_000_000 + len(self.frames), "method": "Page.screencastFrameAck",
                              "params": {"sessionId": p["sessionId"]}, "sessionId": self.chrome.session})
        except OSError:
            pass

    def start(self):
        self.chrome.call("Page.startScreencast", {"format": "jpeg", "quality": 92, "maxWidth": self.size[0],
                                                  "maxHeight": self.size[1], "everyNthFrame": 1}, session=True)

    def stop(self):
        self.chrome.call("Page.stopScreencast", session=True)


def goto(chrome: Chrome, url: str, ready_js: str, wait_s: float = 1.2):
    """First call: load the page. Later calls: change only the hash, as a click on a tab would (the panel listens to it)."""
    if chrome.js("location.protocol") == "file:":
        chrome.js(f"location.hash = {json.dumps(url.split('#', 1)[1])}; 0")
    else:
        chrome.call("Page.navigate", {"url": url}, session=True)
    t0 = time.time()
    while time.time() - t0 < 30:
        try:
            if chrome.js(ready_js):
                break
        except RuntimeError:
            pass
        time.sleep(0.2)
    else:
        raise TimeoutError(f"page not ready: {url}")
    time.sleep(wait_s)


def caption(chrome: Chrome, text: str):
    chrome.js("""(() => { let c = document.getElementById('tour-caption');
      if (!c) { c = document.createElement('div'); c.id = 'tour-caption';
        c.style.cssText = 'position:fixed;left:0;right:0;top:0;height:33px;line-height:33px;text-align:center;z-index:99999;font-weight:650;font-size:17px;font-family:var(--font-sans),system-ui,sans-serif;' +
          'color:#06101a;background:#56b4e9;pointer-events:none';
        document.body.appendChild(c); }
      c.textContent = @TEXT@; return 0; })()""".replace("@TEXT@", json.dumps(text)))


def _timed(seconds: float, step):
    """Call ``step(fraction)`` as fast as the page allows for ``seconds`` (time-based, so a slow render cannot stretch the tour)."""
    t0 = time.time()
    while True:
        f = min(1.0, (time.time() - t0) / seconds)
        step(f)
        if f >= 1.0:
            return


def scrub(chrome: Chrome, lo: int, hi: int, seconds: float):
    """Move the lead-time slider the way a hand would: the real input element, an ``input`` event per hour shown."""
    def step(f):
        h = lo + round((hi - lo) * f)
        chrome.js(f"(() => {{ const s = document.getElementById('slider'); s.value = {h}; "
                  f"s.dispatchEvent(new Event('input', {{bubbles: true}})); return 0; }})()")

    _timed(seconds, step)


def tour(chrome: Chrome, site: Path, lang: str, start_recording):
    """The scenes, ~23 s of recording. The first page load is not recorded."""
    cap = CAPTIONS[lang]
    base = site.resolve().as_uri()
    ready = "!!document.getElementById('slider') && !document.querySelector('.loading') && !!document.querySelector('#view *')"
    flight = f"s=flight&from=LEMD&to=GCLP&h=36&l={lang}"
    for screen in (f"s=airport&ap=LEMD&r=wind&h=36&l={lang}", flight, f"s=works&l={lang}"):  # warm-up, not recorded: data files and map tiles load once
        goto(chrome, f"{base}#{screen}", ready, wait_s=3.0)
    chrome.js("window.scrollTo(0, 0); 0")
    goto(chrome, f"{base}#s=summary&h=24&l={lang}", ready, wait_s=6.0)
    caption(chrome, cap["summary"])
    start_recording()
    chrome.mark_still = time.time() + 1.5
    time.sleep(1.8)
    caption(chrome, cap["slider"])
    scrub(chrome, 24, 60, 3.0)
    scrub(chrome, 60, 36, 1.0)
    time.sleep(1.0)
    caption(chrome, cap["airport"])
    goto(chrome, f"{base}#s=airport&ap=LEMD&r=wind&h=36&l={lang}", ready, wait_s=0.8)
    time.sleep(2.2)
    caption(chrome, cap["route"])
    goto(chrome, f"{base}#{flight}", ready, wait_s=0.8)
    chrome.js("window.scrollTo({ top: 190, behavior: 'smooth' }); 0")
    time.sleep(0.9)
    fly_along(chrome, 3.2)
    time.sleep(0.4)
    caption(chrome, cap["heights"])
    chrome.js("window.scrollTo({ top: document.querySelector('.fl-heights').getBoundingClientRect().bottom + scrollY - innerHeight + 70, behavior: 'smooth' }); 0")
    time.sleep(2.0)
    chrome.js("document.querySelector('.fl-h.best').click(); 0")  # fly the level with less risk
    time.sleep(1.6)
    caption(chrome, cap["perf"])
    chrome.js("window.scrollTo(0, 0); 0")
    goto(chrome, f"{base}#s=works&l={lang}", ready, wait_s=0.8)
    time.sleep(2.2)


def fly_along(chrome: Chrome, seconds: float):
    """Move the pointer along the side view, as a hand would: the aircraft follows it."""
    box = json.loads(chrome.js("(() => { const r = document.querySelector('.fl-canvas').getBoundingClientRect(); return JSON.stringify([r.left, r.top, r.width, r.height]); })()"))

    def step(f):
        e = f * f * (3 - 2 * f)
        chrome.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": box[0] + box[2] * (0.02 + 0.94 * e), "y": box[1] + box[3] * 0.5}, session=True)

    _timed(seconds, step)


def gifsicle() -> str | None:
    """gifsicle (lossy LZW keeps the frame rate and cuts the size about in half): $GIFSICLE, else the one on PATH."""
    return os.environ.get("GIFSICLE") or shutil.which("gifsicle")


def squeeze(out: Path, lossy: int = 60) -> None:
    g = gifsicle()
    if g:
        subprocess.run([g, "-O3", f"--lossy={lossy}", "-b", str(out)], check=True)


def assemble(frames: list[tuple[float, Path]], t_end: float, out: Path, width: int, fps: int, colors: int, workdir: Path):
    """Constant-rate GIF from frames with their own timestamps: ffmpeg concat with durations, then palettegen / paletteuse."""
    lines = []
    for (t, p), nxt in zip(frames, [f[0] for f in frames[1:]] + [t_end]):
        lines.append(f"file '{p}'\nduration {max(nxt - t, 0.001):.4f}")
    lines.append(f"file '{frames[-1][1]}'")
    lst = workdir / "frames.txt"
    lst.write_text("\n".join(lines) + "\n")
    vf = (f"fps={fps},scale={width}:-2:flags=lanczos,split[a][b];[a]palettegen=max_colors={colors}:stats_mode=diff[p];"
          "[b][p]paletteuse=dither=bayer:bayer_scale=5:diff_mode=rectangle")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-vf", vf, "-loop", "0",
                    str(out)], check=True)


def video(frames: list[tuple[float, Path]], t_end: float, lang: str, still: float, workdir: Path):
    """The MP4 of the project page (H.264, 25 fps) and its still, the last frame before ``still``."""
    lines = [f"file '{p}'\nduration {max(nxt - t, 0.001):.4f}" for (t, p), nxt in zip(frames, [f[0] for f in frames[1:]] + [t_end])]
    lst = workdir / "video.txt"
    lst.write_text("\n".join([*lines, f"file '{frames[-1][1]}'"]) + "\n")
    mp4 = SITE_IMG / f"tour.{lang}.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-vf", "fps=25,scale=1280:-2", "-c:v", "libx264",
                    "-crf", "27", "-preset", "slow", "-pix_fmt", "yuv420p", "-movflags", "faststart", str(mp4)], check=True)
    pic = [p for t, p in frames if t <= still] or [frames[0][1]]
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(pic[-1]), "-q:v", "4", str(mp4.with_suffix(".jpg"))], check=True)
    print(f"{mp4.name}: {mp4.stat().st_size / 1e6:.2f} MB")


def render(site: Path, lang: str, out: Path, width: int, fps: int, keep: Path | None):
    height = 900
    work = Path(tempfile.mkdtemp(prefix="awr_tour_frames_"))
    chrome = Chrome(1280, height, gpu=sys.platform == "darwin")
    try:
        rec = Recorder(chrome, work, 1280, height)
        mark = {}

        def start_recording():
            rec.start()
            mark["t0"] = time.time()

        tour(chrome, site, lang, start_recording)
        t0, t_end = mark["t0"], time.time()
        rec.stop()
        time.sleep(0.3)
        frames = [f for f in rec.frames if f[0] <= t_end]
    finally:
        chrome.close()
    secs = t_end - t0
    print(f"{lang}: {len(frames)} frames in {secs:.1f} s")
    video(frames, t_end, lang, getattr(chrome, "mark_still", t0), work)
    if keep:
        keep.mkdir(parents=True, exist_ok=True)
        for _, p in frames[:: max(1, len(frames) // 16)]:
            shutil.copy(p, keep / f"{lang}_{p.name}")
    for w, c in ((min(width, MAX_WIDTH), 128), (720, 128), (640, 96)):
        assemble(frames, t_end, out, w, fps, c, work)
        squeeze(out)
        size = out.stat().st_size
        print(f"{out.name}: {w} px, {c} colours, {size / 1e6:.2f} MB")
        if size <= MAX_BYTES:
            break
    else:  # still too big: also write an MP4 (H.264, much smaller), which the README can link instead
        mp4 = out.with_suffix(".mp4")
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(out), "-movflags", "faststart", "-pix_fmt", "yuv420p",
                        "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", str(mp4)], check=True)
        print(f"{out.name}: still above {MAX_BYTES / 1e6:.0f} MB; wrote {mp4.name} ({mp4.stat().st_size / 1e6:.2f} MB)")
    shutil.rmtree(work, ignore_errors=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--site", type=Path, default=DEFAULT_SITE, help="index.html of the demo panel")
    ap.add_argument("--lang", choices=("en", "es", "both"), default="both")
    ap.add_argument("--width", type=int, default=MAX_WIDTH)
    ap.add_argument("--fps", type=int, default=8)
    ap.add_argument("--keep-frames", type=Path, help="copy a dozen sample frames here (to look at them)")
    args = ap.parse_args(argv)
    if not args.site.is_file():
        raise SystemExit(f"{args.site}: no such panel; build the demo with scripts/phase7_panel.py")
    if shutil.which("ffmpeg") is None:
        raise SystemExit("ffmpeg not found")
    for lang in (("en", "es") if args.lang == "both" else (args.lang,)):
        out = OUT / ("panel_tour.gif" if lang == "en" else "panel_tour.es.gif")
        render(args.site, lang, out, args.width, args.fps, args.keep_frames)
    return 0


if __name__ == "__main__":
    sys.exit(main())

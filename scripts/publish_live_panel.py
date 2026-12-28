"""The public copies of the 72-hour panel, and the daily one that publishes itself.

    ~/.venvs/awr/bin/python scripts/publish_live_panel.py build --out DIR        # the public copy of the latest pass; touches nothing else
    ~/.venvs/awr/bin/python scripts/publish_live_panel.py publish --dry-run      # build, compare with the published pass, say what it would do
    ~/.venvs/awr/bin/python scripts/publish_live_panel.py publish                # ... and push the copy to the branch ``live`` if the pass is newer

ONE function makes every public copy, the saved example of ``scripts/export_pages_demo.py`` and the daily one: :func:`public_copy`.  It copies only what
a whitelist names (the page, the scripts, the fixed data and the surface and upper-air files of the days kept), rewrites the day index without the
observation months, drops the screens that are not public (the 0-6 h screen, History and Scoreboard) and writes the mode flag in the page
(``<html data-public="YYYY-MM-DD" data-tabs="...">`` for the daily copy, ``data-static`` for the saved example).  :func:`public_problems` then checks the
copy by what it holds, never by reading a value: nothing outside the whitelist, none of the keys of an observation, no date of the sealed window on a
path that names an observation, a score or a label, no local path, token or owner.  A copy with a problem is never written to its destination.

The daily copy (``build`` and ``publish``):
* the source is the live panel site (``$AWR_DATA_DIR/panel/site``, read only); its own check (``phase7_panel.check_site``) runs first;
* it holds the latest pass and the two before it, and only passes whose sealed manifest has its push receipt in the receipts working copy (the stored
  ``receipts/<commit>.json`` of the commit that sealed it); the latest pass without one is refused;
* ``publish`` needs ``~/.config/awr/live_panel.json`` = ``{"enabled": true, "remote": "<git remote>", "branch": "live"}``; without it nothing happens.  It
  pushes ONE commit (the whole copy, replacing the previous one) to ``refs/heads/live`` and refuses any other branch; it never touches ``main``.
* an interrupted or repeated run is harmless (the copy is built aside and checked first; the same pass twice is "up to date"); no network is an exit code
  and a log line; less than 2 GB free is refused; one lock, a time limit and one log line per run.

Exit codes: 0 done or nothing to do, 2 refused (check, receipt, branch, space), 3 no network, 4 another run holds the lock.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO))

import phase7_panel as P  # noqa: E402

from awr import receipts as rc  # noqa: E402
from awr.config import DATA_DIR  # noqa: E402
from awr.panel import inputs as pin  # noqa: E402
from awr.panel import schema  # noqa: E402

DEFAULT_SRC = DATA_DIR / "panel" / "site"
CONFIG_PATH = Path.home() / ".config" / "awr" / "live_panel.json"
CACHE_DIR = Path.home() / ".cache" / "awr"
LOG_PATH = CACHE_DIR / "live_panel.log"
LOCK_PATH = CACHE_DIR / "live_panel.lock"
BRANCH = "live"
KEEP_DAYS = 3  # the latest pass and the two before it
MAX_MB_LIVE = 6.0
MAX_MB_STATIC = 9.0
MIN_FREE_GB = 2.0
TIME_LIMIT_S = 900
PUBLIC_TABS = ("summary", "airport", "flight", "works")  # not: next 6 h, History, Scoreboard (Flight holds the route and the en-route map; Does it work? the model performance and How it works)
SEALED_FROM = "20261201"  # the window that is sealed: nothing observed on or after this day is published

# what a public copy may hold; everything else (observations, scores, 0-6 h emissions and images, logs, the verification tables of the window) is out
_ALLOWED = (
    re.compile(r"index\.html"),
    re.compile(r"assets/.+"),
    re.compile(r"data/static/[a-z0-9_]+\.js"),
    re.compile(r"data/days/index\.js"),
    re.compile(r"data/days/\d{8}/(meta|surface|upper)\.js"),
)
_NOT_PUBLIC = ("data/static/verification.js",)  # the tables of the sealed window; the page does not read this file
_DROPPED = (re.compile(r"data/(obs|score|nowcast)/.+"),)  # what a copy leaves out on purpose: observations, scores, 0-6 h emissions and images
NO_OWNER_CHECK = object()  # a stand-in for the context, for tests that have no receipts repository: the owner check is skipped on purpose


def _publishable(rel: str) -> bool:
    """A file of the site that a public copy may hold: on the whitelist AND one the panel's generator writes (``phase7_panel.is_site_file``): a stray
    file under ``assets/`` (a note, a private copy) is neither."""
    return rel not in _NOT_PUBLIC and any(rx.fullmatch(rel) for rx in _ALLOWED) and P.is_site_file(rel)


_FORBIDDEN_KEYS = frozenset({"metar", "metars", "observed", "observations", "obs", "obs_text"})
_OBS_PATH = re.compile(r"obs|metar|label|score|coverage|case|night|valid_times|event", re.I)
_DATE = re.compile(r"(20\d{2})-?(\d{2})-?(\d{2})")


class PublicRefusal(RuntimeError):
    """The copy is not publishable (or must not be made): the message lists why."""


# =========================================================================== the one function
def _data_obj(text: str):
    key, obj = schema.from_js(text)
    return key, obj


def _day_dirs(src: Path) -> list[str]:
    d = Path(src) / "data" / "days"
    return sorted(p.name for p in d.iterdir() if p.is_dir() and re.fullmatch(r"\d{8}", p.name)) if d.is_dir() else []


def mark_html(html: str, mode: str, day: str, tabs=PUBLIC_TABS) -> str:
    """The mode flag and the list of screens on ``<html>``; any earlier flag is replaced (a copy of a copy stays one copy)."""
    if mode not in ("static", "public"):
        raise PublicRefusal(f"unknown mode {mode!r}")
    if "<html" not in html:
        raise PublicRefusal("no <html> element to put the mode flag on")
    html = re.sub(r'\s+data-(?:static|public|tabs)="[^"]*"', "", html)
    return html.replace("<html", f'<html data-{mode}="{day}" data-tabs="{",".join(tabs)}"', 1)


def public_copy(src: Path, dest: Path, *, mode: str, ctx, days: list[str] | None = None, max_mb: float = MAX_MB_LIVE) -> tuple[int, int, str]:
    """Write the public copy of the panel site ``src`` into ``dest`` (replacing it) and return ``(files, bytes, latest day)``.

    ``mode``: ``"static"`` (the saved example) or ``"public"`` (the daily copy).  ``days``: the passes to keep (default: all those of the site).
    The copy is built beside ``dest``, checked with :func:`public_problems` and only then put in its place: a refused copy leaves ``dest`` as it was."""
    src, dest = Path(src), Path(dest)
    if not (src / "index.html").is_file():
        raise PublicRefusal(f"{src}: not a panel site (no index.html)")
    if ctx is None:
        raise PublicRefusal("no context: the check of tokens, local paths and the owner of the receipts repositories needs one (tests pass NO_OWNER_CHECK on purpose)")
    have = _day_dirs(src)
    keep = sorted(set(days if days is not None else have) & set(have)) if (days is not None or have) else []
    if not keep:
        raise PublicRefusal(f"{src}: no pass to publish")
    tmp = dest.with_name(dest.name + ".building")
    shutil.rmtree(tmp, ignore_errors=True)
    stray: list[str] = []
    try:
        for p in sorted(Path(src).rglob("*")):
            if not p.is_file() or p.name == ".DS_Store":
                continue
            rel = p.relative_to(src).as_posix()
            if rel in _NOT_PUBLIC or any(rx.fullmatch(rel) for rx in _DROPPED):
                continue
            if not _publishable(rel):  # not a file of the site and not one left out on purpose: the copy is refused, nothing is dropped silently
                stray.append(rel)
                continue
            m = re.fullmatch(r"data/days/(\d{8})/.+", rel)
            if m and m.group(1) not in keep:
                continue
            out = tmp / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(p.read_bytes())
        if stray:
            raise PublicRefusal("not a public copy: files that are no part of the site: " + ", ".join(stray[:8]))
        latest = keep[-1]
        idx = tmp / "data" / "days" / "index.js"
        if idx.is_file():  # the index without the observation months and the lost-pass registry: it only lists the days that are in the copy
            key, obj = _data_obj(idx.read_text(encoding="utf-8"))
            obj = {k: v for k, v in obj.items() if k not in ("obs", "lost")}
            obj["days"], obj["latest"] = keep, latest
            idx.write_text(schema.to_js(key, obj), encoding="utf-8")
        page = tmp / "index.html"
        page.write_text(mark_html(page.read_text(encoding="utf-8"), mode, f"{latest[:4]}-{latest[4:6]}-{latest[6:]}"), encoding="utf-8")
        bad = public_problems(tmp, ctx=ctx)
        files = _files_of(tmp)
        size = sum(len(b) for b in files.values())
        if size > max_mb * 1e6:
            bad.append(f"the copy is {size / 1e6:.2f} MB, over {max_mb:g} MB")
        if bad:
            raise PublicRefusal("not a public copy: " + "; ".join(bad))
        if dest.exists():
            shutil.rmtree(dest)
        tmp.rename(dest)
        return len(files), size, latest
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _files_of(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(Path(root).rglob("*")) if p.is_file() and p.name != ".DS_Store"}


# =========================================================================== the check of a copy
def _walk(obj, path=()):
    """Every node with its path, lists and objects included: a key counts whatever its value is, an empty list too."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _walk(v, path + (str(k),))
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk(v, path + ("[]",))
    yield path, obj


def _late(text: str) -> bool:
    """A date of the sealed window in ``text`` (YYYY-MM-DD or YYYYMMDD, from 2026-12-01)."""
    return any(f"{a}{b}{c}" >= SEALED_FROM for a, b, c in _DATE.findall(text))


def public_problems(root: Path, *, ctx) -> list[str]:
    """What a public copy must not hold, found by path, key and date (no value is ever printed).

    1. a file outside the whitelist (an observation or score file, a 0-6 h emission or image, a log, a receipt);
    2. in a data file, a key of an observation (``metar``, ``observed``, ``obs``...) or, in the fixed data, a date of the sealed window on a path
       that names an observation, a label, a score or a case;
    3. the History, Scoreboard or 0-6 h screen among the tabs of the page, or the observation months in the day index;
    4. a token, a local path or the owner of the receipts repositories in any byte of the copy."""
    root = Path(root)
    problems: list[str] = []
    files = _files_of(root)
    for rel, data in files.items():
        if not _publishable(rel):
            problems.append(f"{rel}: not a file of a public copy")
            continue
        if not rel.startswith("data/") or not rel.endswith(".js"):
            continue
        try:
            _, obj = _data_obj(data.decode("utf-8"))
        except (schema.PanelSchemaError, UnicodeDecodeError, ValueError):
            problems.append(f"{rel}: not a data file")
            continue
        fixed = rel.startswith("data/static/") or rel == "data/days/index.js"
        for path, node in _walk(obj):
            if path and path[-1].lower() in _FORBIDDEN_KEYS:
                problems.append(f"{rel}: holds {'.'.join(path)}, the key of an observation")
                break
        if fixed:
            for path, node in _walk(obj):
                late = path and (isinstance(node, str) and _late(node) or _late(path[-1]))  # a date as a value or as a key
                if late and _OBS_PATH.search(".".join(path)):
                    problems.append(f"{rel}: a date of the sealed window at {'.'.join(path[:6])}")
                    break
    page = files.get("index.html", b"").decode("utf-8", "replace")
    m = re.search(r'data-tabs="([^"]*)"', page)
    tabs = set(m.group(1).split(",")) if m else set()
    if not m:
        problems.append("index.html: no data-tabs: the screens of the copy are not listed")
    if tabs & {"nowcast", "history", "scoreboard"}:
        problems.append(f"index.html: the screens {sorted(tabs & {'nowcast', 'history', 'scoreboard'})} are not public")
    if not re.search(r'<html[^>]*data-(?:static|public)="\d{4}-\d{2}-\d{2}"', page):
        problems.append("index.html: no data-static or data-public flag")
    problems += _private(files, ctx)
    return problems


def _private(files: dict[str, bytes], ctx) -> list[str]:
    out = []
    items = list(files.items())
    for rel, data in items:
        for rx in P.TOKEN_PATTERNS:
            if rx.search(data):
                out.append(f"{rel}: contains {rx.pattern.decode()!r}")
        if re.search(rb"(/home/|~/data|[A-Za-z]:\\\\Users)", data):
            out.append(f"{rel}: contains a local path")
    if ctx is None:
        out.append("no context: the owner of the receipts repositories cannot be checked")
    elif ctx is not NO_OWNER_CHECK:
        owners = P._receipts_owners(ctx)
        for rel, data in items:
            if any(o.lower().encode() in data.lower() for o in owners):
                out.append(f"{rel}: names the owner of the receipts repository")
    return out


# =========================================================================== the daily copy: which passes
def receipt_ok(receipts_repo: Path, risk: str, day: str) -> tuple[bool, str]:
    """Does the sealed manifest of ``risk`` for ``day`` have its push receipt?  Read as the receipts module stores it: the manifest was committed, the
    committed bytes are the ones on disk, and ``receipts/<commit>.json`` names this manifest and its SHA-256.  (The server is not asked again here:
    that is the opening of a test, ``receipts.verify_receipt``; a public forecast needs the receipt to exist.)"""
    repo = Path(receipts_repo)
    rel = f"manifest/{risk}/{day}.json"
    if not (repo / rel).is_file():
        return False, f"no sealed {risk} manifest for {day}"
    sha = rc.commit_of(repo, rel)
    if sha is None:
        return False, f"the {risk} manifest of {day} was never committed"
    if not rc.blob_matches(repo, sha, rel):
        return False, f"the {risk} manifest of {day} differs from its sealed commit"
    stored = rc.read_json(repo / "receipts" / f"{sha}.json")
    if stored is None:
        return False, f"no push receipt stored for the {risk} manifest of {day}"
    if stored.get("manifest_path") != rel or stored.get("manifest_sha256") != rc.sha256_file(repo / rel):
        return False, f"the stored receipt of {day} names another manifest"
    return True, "ok"


def pass_ok(site: Path, receipts_repo: Path, day: str, *, receipt=receipt_ok) -> tuple[bool, str]:
    """May the pass ``day`` of the site be published?  What is asked for comes from the pass itself: its ``meta.js`` lists the manifests its surface
    forecasts were made from (wind always, fog if there is fog).  Each must be the real sealed manifest of that day (same SHA-256; a rehearsal one is
    not) and have its receipt, and the two forecast files must be the ones the pass was written with."""
    d = Path(site) / "data" / "days" / day
    files = {name: d / f"{name}.js" for name in ("surface", "upper")}
    if not all(f.is_file() for f in files.values()):
        return False, "surface or upper-air file missing"
    try:
        _, meta = _data_obj((d / "meta.js").read_text(encoding="utf-8"))
        listed, hashes = dict(meta["manifests"]), dict(meta["files"])
    except (OSError, KeyError, TypeError, ValueError, schema.PanelSchemaError):
        return False, "the pass does not say which manifests it was made from"
    if meta.get("pass_date") != day or "wind" not in listed:
        return False, "the pass does not list its own wind manifest"
    if meta.get("rehearsal"):
        return False, "a rehearsal pass"
    for name, f in files.items():
        if hashes.get(name) != rc.sha256_file(f):
            return False, f"{name}.js is not the file the pass was written with"
    for risk, sha in sorted(listed.items()):
        good, reason = receipt(receipts_repo, risk, day)
        if not good:
            return False, reason
        if sha != rc.sha256_file(Path(receipts_repo) / "manifest" / risk / f"{day}.json"):
            return False, f"the {risk} forecast was made from another manifest than the sealed one"
    return True, "ok"


def sealed_days(site: Path, receipts_repo: Path, *, receipt=receipt_ok) -> tuple[list[str], list[str]]:
    """``(days to publish, reasons why the others are not)``: the latest pass and the two before it that have a stage-2 day and a receipt.  The latest
    pass of the site without a receipt is a refusal for the caller (it comes back as an empty list)."""
    why, ok = [], []
    for day in reversed(_day_dirs(site)):
        if len(ok) == KEEP_DAYS:
            break
        good, reason = pass_ok(site, receipts_repo, day, receipt=receipt)
        if not good and "file missing" in reason:
            why.append(f"{day}: {reason}")
            continue
        if not good:
            why.append(f"{day}: {reason}")
            if not ok:  # the latest pass has no receipt: nothing is published
                return [], why
            continue
        ok.append(day)
    return sorted(ok), why


# =========================================================================== the commands
def log(line: str, path: Path | None = None) -> None:
    p = Path(path) if path else LOG_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as fh:
        fh.write(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()) + " " + line + "\n")


def build(src: Path, out: Path, *, ctx=None, check_source=True, receipts_repo: Path | None = None, receipt=receipt_ok) -> tuple[int, int, str]:
    """The daily copy of ``src`` into ``out``: the site's own check, the passes with a receipt, the public copy and its check."""
    src, out = Path(src), Path(out)
    if ctx is None:
        ctx = P.Ctx(pin.PanelPaths.default(), root=src.parent)
    if ctx is not NO_OWNER_CHECK and Path(ctx.site).resolve() != src.resolve():
        raise PublicRefusal(f"the context is of {ctx.site}, not of the source site {src}")
    if check_source:
        bad = P.check_site(ctx)
        if bad:
            raise PublicRefusal("the panel's own check found: " + "; ".join(bad[:5]))
    repo = Path(receipts_repo) if receipts_repo is not None else Path(ctx.paths.receipts)
    days, why = sealed_days(src, repo, receipt=receipt)
    if not days:
        raise PublicRefusal("no pass with its push receipt: " + ("; ".join(why) or "the site has no pass"))
    return public_copy(src, out, mode="public", days=days, max_mb=MAX_MB_LIVE, ctx=ctx)


def load_config(path: Path = CONFIG_PATH) -> dict | None:
    p = Path(path)
    if not p.is_file():
        return None
    cfg = json.loads(p.read_text())
    return cfg if isinstance(cfg, dict) and cfg.get("enabled") is True else None


# the system configuration (with the keychain) is off, so the sign-in is the one the receipts use: the session of the GitHub CLI; nothing is stored here
SIGN_IN = ("-c", "credential.helper=!gh auth git-credential")


def git(cwd: Path, *args: str, check: bool = True, timeout: int = 120) -> subprocess.CompletedProcess:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1"}
    return subprocess.run(["git", *SIGN_IN, *args], cwd=cwd, check=check, capture_output=True, text=True, timeout=timeout, env=env)


class NoNetwork(RuntimeError):
    pass


def published_day(remote: str, branch: str, work: Path) -> str | None:
    """The pass (YYYYMMDD) of the copy on ``branch`` of ``remote``, ``None`` if the branch does not exist yet; ``NoNetwork`` if the remote cannot be reached."""
    git(work, "init", "-q")
    r = git(work, "ls-remote", "--heads", remote, f"refs/heads/{branch}", check=False)
    if r.returncode != 0:
        raise NoNetwork((r.stderr or "").strip().splitlines()[-1] if (r.stderr or "").strip() else "git ls-remote failed")
    if not r.stdout.strip():
        return None
    f = git(work, "fetch", "--depth", "1", remote, f"refs/heads/{branch}", check=False)
    if f.returncode != 0:
        raise NoNetwork((f.stderr or "").strip().splitlines()[-1] if (f.stderr or "").strip() else "git fetch failed")
    html = git(work, "show", "FETCH_HEAD:index.html", check=False).stdout
    m = re.search(r'data-public="(\d{4})-(\d{2})-(\d{2})"', html)
    return "".join(m.groups()) if m else None


def push_copy(copy: Path, remote: str, branch: str, day: str, work: Path) -> str:
    """One commit with the whole copy, pushed to ``refs/heads/<branch>`` (``live`` only) in place of the previous one."""
    if branch != BRANCH:
        raise PublicRefusal(f"the branch is {branch!r}: only {BRANCH!r} is published to")
    tree = work / "tree"
    shutil.rmtree(tree, ignore_errors=True)
    shutil.copytree(copy, tree)
    git(tree, "init", "-q")
    git(tree, "checkout", "-q", "--orphan", BRANCH)
    git(tree, "add", "-A")
    git(tree, "-c", "user.name=awr-live-panel", "-c", "user.email=awr-live-panel@users.noreply.invalid", "-c", "commit.gpgsign=false",
        "commit", "-q", "-m", f"Live panel: pass {day}")
    sha = git(tree, "rev-parse", "HEAD").stdout.strip()
    r = git(tree, "push", "--force", remote, f"HEAD:refs/heads/{BRANCH}", check=False, timeout=300)
    if r.returncode != 0:
        raise NoNetwork((r.stderr or "").strip().splitlines()[-1] if (r.stderr or "").strip() else "git push failed")
    return sha


def deploy(remote: str) -> bool:
    """Ask GitHub to build the project page again (``pages.yml`` on ``main``).  A push to ``live`` cannot do it: GitHub reads the workflows from the pushed
    branch, and the copy holds none.  True when it was asked for, or when the remote is not on GitHub."""
    m = re.fullmatch(r"https://github\.com/([\w.-]+/[\w.-]+?)(?:\.git)?", remote)
    if not m:
        return True
    try:
        return subprocess.run(["gh", "workflow", "run", "pages.yml", "-R", m.group(1), "--ref", "main"], capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def settle(remote: str, pending: Path, lp: Path, say) -> int:
    """Build the page if a pushed copy is still waiting for it (``pending`` outlives a failed or interrupted run); 0, or 3 to retry at the next trigger."""
    if not pending.exists():
        return 0
    if not deploy(remote):
        say("the copy is pushed but the page could not be rebuilt; the next run asks again")
        log("page rebuild not accepted: retry", lp)
        return 3
    pending.unlink()
    log("page rebuild asked for", lp)
    return 0


def publish(*, src: Path = DEFAULT_SRC, config_path: Path = CONFIG_PATH, dry_run: bool = False, ctx=None, check_source=True, receipts_repo=None,
            receipt=receipt_ok, cache_dir: Path = CACHE_DIR, log_path: Path | None = None, say=print) -> int:
    """The whole daily run; returns the exit code (see the module doc)."""
    lp = log_path or (Path(cache_dir) / "live_panel.log")
    cfg = load_config(config_path)
    if cfg is None:
        say(f"disabled: no {config_path} with enabled=true; nothing was done")
        return 0
    branch = cfg.get("branch", BRANCH)
    remote = cfg.get("remote")
    if branch != BRANCH or not remote:
        say(f"refused: the config must name a remote and the branch {BRANCH!r} (got {branch!r})")
        log(f"refused: config branch {branch!r}", lp)
        return 2
    Path(cache_dir).mkdir(parents=True, exist_ok=True)
    pending = Path(cache_dir) / "live_panel.pending"
    lock = open(Path(cache_dir) / "live_panel.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        say("another run holds the lock")
        log("lock held: nothing done", lp)
        return 4
    try:
        free = shutil.disk_usage(cache_dir).free / 1e9
        if free < MIN_FREE_GB:
            say(f"refused: {free:.1f} GB free, less than {MIN_FREE_GB:g} GB")
            log(f"refused: {free:.1f} GB free", lp)
            return 2
        work = Path(tempfile.mkdtemp(prefix="awr_live_", dir=cache_dir))
        try:
            out = work / "copy"
            try:
                n, size, day = build(src, out, ctx=ctx, check_source=check_source, receipts_repo=receipts_repo, receipt=receipt)
            except PublicRefusal as e:
                say(f"refused: {e}")
                log(f"refused: {str(e)[:200]}", lp)
                return 2
            (work / "probe").mkdir()
            try:
                last = published_day(remote, branch, work / "probe")
            except NoNetwork as e:
                say(f"no network: {e}")
                log(f"no network: {str(e)[:120]}", lp)
                return 3
            if last is not None and last >= day:
                say(f"up to date: the pass {last} is already published (the copy is of {day})")
                log(f"up to date: {last}", lp)
                return 0 if dry_run else settle(remote, pending, lp, say)
            if dry_run:
                say(f"dry run: would publish the pass {day} ({n} files, {size / 1e6:.2f} MB) to {branch}; published now: {last or 'nothing'}")
                log(f"dry run: {day}", lp)
                return 0
            pending.write_text(day)
            try:
                sha = push_copy(out, remote, branch, day, work)
            except NoNetwork as e:
                say(f"no network: {e}")
                log(f"no network on push: {str(e)[:120]}", lp)
                return 3
            say(f"published the pass {day} ({n} files, {size / 1e6:.2f} MB) as {sha[:10]} on {branch}")
            log(f"published {day} {sha[:10]} {size / 1e6:.2f} MB", lp)
            return settle(remote, pending, lp, say)
        finally:
            shutil.rmtree(work, ignore_errors=True)
    finally:
        fcntl.flock(lock, fcntl.LOCK_UN)
        lock.close()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="make the public copy of the latest pass into --out; touches nothing else")
    b.add_argument("--out", type=Path, required=True)
    b.add_argument("--src", type=Path, default=DEFAULT_SRC, help="the live panel site (read only)")
    p = sub.add_parser("publish", help="build, compare with the published pass and push to the branch live if the pass is newer")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--src", type=Path, default=DEFAULT_SRC)
    a = ap.parse_args(argv)
    signal.signal(signal.SIGALRM, lambda *_: (_ for _ in ()).throw(TimeoutError("time limit")))
    signal.alarm(TIME_LIMIT_S)
    try:
        if a.cmd == "build":
            try:
                n, size, day = build(a.src, a.out)
            except (PublicRefusal, P.PanelRefusal, pin.PanelInputError) as e:
                print(f"refused: {e}", file=sys.stderr)
                return 2
            print(f"built the copy of the pass {day}: {n} files, {size / 1e6:.2f} MB, in {a.out}")
            return 0
        return publish(src=a.src, dry_run=a.dry_run)
    except TimeoutError:
        log("time limit reached")
        print("time limit reached", file=sys.stderr)
        return 2
    finally:
        signal.alarm(0)


if __name__ == "__main__":
    sys.exit(main())

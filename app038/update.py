"""Jarvis auto-update (0.3.0): checks Vantage when Jarvis starts and every hour, verifies an ed25519
signature against a key pinned in this file, stages the new app files next to the old ones, and asks boot.py
(the small supervisor run.cmd starts) to swap them in and restart. boot.py rolls back if the new version does
not start. Only the app/ files are updated (python, voice libraries and the speech model stay put).

Safety: nothing is installed unless (1) the signed manifest verifies against UPDATE_PUB, (2) the zip matches the
signed size and SHA-256, (3) the zip holds only plain .py/.txt files with safe names, all of which compile, and
(4) the version is newer than the one running and has not already failed on this PC.
"""
import base64
import hashlib
import json
import os
import re
import shutil
import ssl
import threading
import time
import urllib.request
import zipfile

import link  # pure-Python ed25519 verify (the bundled Python has no crypto library)

APP = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(APP)                       # the Jarvis folder (holds python\, app\, boot.py)
UP = os.path.join(ROOT, "update")
DOMAIN = b"skydive-update-v1\n"                   # keeps an update signature from ever being valid as a task signature
UPDATE_PUB = bytes.fromhex("f039712ab605ca9fa363ca903535049806e73e6621e57655cfc7d12fdde6bcf5")  # pinned: Vantage update key (public half)
DEFAULT_URL = "https://vantageaiadvisory.com/agent-app-3495/update"
MAX_ZIP = 20 * 1024 * 1024
MAX_UNPACKED = 8 * 1024 * 1024
_LOCK = threading.Lock()
RESERVED = {"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(1, 10)} | {f"lpt{i}" for i in range(1, 10)}
NAME_OK = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,60}$")
EXT_OK = (".py", ".txt")
REQUIRED = ("jarvis.py", "VERSION", "link_pub.txt", "update.py", "agent.py", "brain.py")


class UpdateError(Exception):
    pass


def parse_ver(v):
    m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", str(v).strip())
    if not m:
        raise UpdateError(f"bad version {v!r}")
    return tuple(int(x) for x in m.groups())


def current_version(app_dir=APP):
    try:
        return open(os.path.join(app_dir, "VERSION"), encoding="utf-8").read().strip()
    except Exception:
        return "0.0.0"


def _test_overrides():
    """URL / key can be overridden only when update\\test-mode exists (used by the automated tests)."""
    if os.path.exists(os.path.join(UP, "test-mode")):
        return os.environ.get("JARVIS_UPDATE_URL"), os.environ.get("JARVIS_UPDATE_PUB")
    return None, None


def test_value(name):
    """Test hooks (shorter timers) only work when update\\test-mode exists, which only the test suite creates."""
    return os.environ.get(name) if os.path.exists(os.path.join(UP, "test-mode")) else None


def _get(url, limit, timeout=30):
    r = urllib.request.Request(url, headers={"User-Agent": "Jarvis-Win/" + current_version(), "Cache-Control": "no-cache"})
    kw = {"context": ssl.create_default_context()} if url.startswith("https://") else {}
    with urllib.request.urlopen(r, timeout=timeout, **kw) as resp:
        data = resp.read(limit + 1)
    if len(data) > limit:
        raise UpdateError("download too large")
    return data


def bad_versions():
    """Versions that failed to start here in the last 24 h (then they may be tried again)."""
    try:
        d = json.load(open(os.path.join(UP, "bad.json"), encoding="utf-8"))
    except Exception:
        return set()
    if isinstance(d, list):
        return set(d)
    return {v for v, t in d.items() if time.time() - float(t or 0) < 86400}


def verify_manifest(feed, pub):
    """feed = {"manifest": "<json text>", "sig": "<base64>"}. Returns the manifest dict or raises."""
    try:
        text, sig = feed["manifest"], base64.b64decode(feed["sig"])
    except Exception:
        raise UpdateError("malformed update feed")
    if not link.verify(pub, DOMAIN + text.encode(), sig):
        raise UpdateError("update signature is NOT valid: ignored")
    m = json.loads(text)
    for k in ("version", "sha256", "size", "file"):
        if k not in m:
            raise UpdateError(f"manifest missing {k}")
    parse_ver(m["version"])
    if not re.fullmatch(r"[0-9a-f]{64}", str(m["sha256"])) or not NAME_OK.match(str(m["file"])):
        raise UpdateError("manifest has bad sha256 or file name")
    if not (0 < int(m["size"]) <= MAX_ZIP):
        raise UpdateError("manifest size out of range")
    return m


def unpack_checked(zip_path, dest, want_version):
    """Extract only if every member is a plain, safe, compiling file. Returns list of names."""
    names = []
    total = 0
    with zipfile.ZipFile(zip_path) as z:
        infos = z.infolist()
        for i in infos:
            n = i.filename
            if i.is_dir() or not NAME_OK.match(n) or not (n.endswith(EXT_OK) or n == "VERSION"):
                raise UpdateError(f"unsafe or unexpected file in update: {n!r}")
            if (i.external_attr >> 16) & 0o170000 == 0o120000:
                raise UpdateError(f"symlink in update: {n!r}")
            if n.split(".")[0].lower() in RESERVED:
                raise UpdateError(f"reserved Windows file name in update: {n!r}")
            total += i.file_size
            names.append(n)
        if total > MAX_UNPACKED or len({x.lower() for x in names}) != len(names):
            raise UpdateError("update too big or has duplicate names")
        for need in REQUIRED:
            if need not in names:
                raise UpdateError(f"update is missing {need}")
        if os.path.exists(dest):
            shutil.rmtree(dest)
        os.makedirs(dest)
        for i in infos:
            with z.open(i) as src, open(os.path.join(dest, i.filename), "wb") as out:
                out.write(src.read())
    if open(os.path.join(dest, "VERSION"), encoding="utf-8").read().strip() != want_version:
        raise UpdateError("VERSION file inside the update does not match the signed manifest")
    for n in names:
        if n.endswith(".py"):
            compile(open(os.path.join(dest, n), "rb").read(), n, "exec")   # syntax check only, nothing runs
    return names


def check_and_stage(log=print, current=None, url=None, pub=None):
    """One check. Returns ('uptodate'|'staged'|'skipped'|'error', text). Never raises."""
    if not _LOCK.acquire(blocking=False):
        return "error", "another update check is already running"
    try:
        return _check_and_stage(log, current, url, pub)
    finally:
        _LOCK.release()


def _check_and_stage(log, current, url, pub):
    try:
        o_url, o_pub = _test_overrides()
        url = (url or o_url or DEFAULT_URL).rstrip("/")
        pub = pub or (bytes.fromhex(o_pub) if o_pub else UPDATE_PUB)
        cur = current or current_version()
        feed = json.loads(_get(url + "/latest.json", 20000))
        m = verify_manifest(feed, pub)
        ver = m["version"]
        if parse_ver(ver) <= parse_ver(cur):
            return "uptodate", f"Jarvis {cur} is the latest."
        if ver in bad_versions():
            return "skipped", f"Version {ver} failed to start on this PC before; skipping it."
        os.makedirs(UP, exist_ok=True)
        pend = os.path.join(UP, "PENDING.json")
        try:
            if json.load(open(pend))["version"] == ver and os.path.isdir(os.path.join(ROOT, "app.new")):
                return "staged", f"Version {ver} is already downloaded and waiting to be installed."
        except Exception:
            pass
        log(f"Update: found {ver} (you have {cur}); downloading.")
        zp = os.path.join(UP, "download.zip")
        data = _get(url + "/" + m["file"], MAX_ZIP)
        if len(data) != int(m["size"]) or hashlib.sha256(data).hexdigest() != m["sha256"]:
            raise UpdateError("download does not match the signed size/SHA-256: ignored")
        open(zp, "wb").write(data)
        new = os.path.join(ROOT, "app.new")
        try:
            unpack_checked(zp, new, ver)
        except Exception:
            shutil.rmtree(new, ignore_errors=True)       # never leave unverified files lying next to the app
            try:
                os.remove(pend)
            except OSError:
                pass
            raise
        finally:
            try:
                os.remove(zp)
            except OSError:
                pass
        files = {n: hashlib.sha256(open(os.path.join(new, n), "rb").read()).hexdigest() for n in os.listdir(new)}
        json.dump({"version": ver, "sha256": m["sha256"], "staged": time.time(), "files": files}, open(pend, "w"))
        return "staged", f"Version {ver} downloaded and checked. It installs when Jarvis is idle."
    except UpdateError as e:
        return "error", str(e)
    except Exception as e:   # offline, DNS, 404...
        return "error", f"{type(e).__name__}: {e}"


def under_boot():
    return os.environ.get("JARVIS_BOOT") == "1"


def request_restart():
    os.makedirs(UP, exist_ok=True)
    open(os.path.join(UP, "RESTART"), "w").write(str(time.time()))


def mark_healthy():
    os.makedirs(UP, exist_ok=True)
    open(os.path.join(UP, "HEALTHY"), "w").write(f"{current_version()} {time.time()}")

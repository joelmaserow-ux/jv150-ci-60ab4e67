"""Jarvis team link (0.2): lets Alan send tasks to this PC and get results back.

Outbound only: this PC polls https://vantageaiadvisory.com/agent-app-3495/ over HTTPS; nothing listens here.
Every task must carry a valid ed25519 signature from Vantage (public key in link_pub.txt), or it is refused,
so a leaked token or a broken relay still cannot run anything. The token is stored with Windows DPAPI.
"""
import base64
import hashlib
import json
import os
import ssl
import threading
import time
import urllib.error
import urllib.request

APP = os.path.dirname(os.path.abspath(__file__))
URL = os.environ.get("JARVIS_LINK_URL", "https://vantageaiadvisory.com/agent-app-3495")
SKEW = 120  # seconds of clock difference allowed

# ---------------- ed25519 verify (RFC 8032, pure Python; the bundled Python has no crypto library) ----------
_p = 2 ** 255 - 19
_L = 2 ** 252 + 27742317777372353535851937790883648493
_d = -121665 * pow(121666, -1, _p) % _p
_I = pow(2, (_p - 1) // 4, _p)


def _add(P, Q):
    X1, Y1, Z1, T1 = P
    X2, Y2, Z2, T2 = Q
    A = (Y1 - X1) * (Y2 - X2) % _p
    B = (Y1 + X1) * (Y2 + X2) % _p
    C = 2 * T1 * T2 * _d % _p
    D = 2 * Z1 * Z2 % _p
    E, F, G, H = B - A, D - C, D + C, B + A
    return (E * F % _p, G * H % _p, F * G % _p, E * H % _p)


def _mul(s, P):
    Q = (0, 1, 1, 0)
    while s > 0:
        if s & 1:
            Q = _add(Q, P)
        P = _add(P, P)
        s >>= 1
    return Q


def _eq(P, Q):
    return (P[0] * Q[2] - Q[0] * P[2]) % _p == 0 and (P[1] * Q[2] - Q[1] * P[2]) % _p == 0


def _recover_x(y, sign):
    if y >= _p:
        return None
    x2 = (y * y - 1) * pow(_d * y * y + 1, -1, _p) % _p
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (_p + 3) // 8, _p)
    if (x * x - x2) % _p != 0:
        x = x * _I % _p
    if (x * x - x2) % _p != 0:
        return None
    if (x & 1) != sign:
        x = _p - x
    return x


def _decompress(s):
    if len(s) != 32:
        return None
    y = int.from_bytes(s, "little")
    sign = y >> 255
    y &= (1 << 255) - 1
    x = _recover_x(y, sign)
    if x is None:
        return None
    return (x, y, 1, x * y % _p)


_gy = 4 * pow(5, -1, _p) % _p
_G = (_recover_x(_gy, 0), _gy, 1, _recover_x(_gy, 0) * _gy % _p)


def verify(pub, msg, sig):
    """True only if sig (64 bytes) is a valid ed25519 signature of msg by pub (32 bytes)."""
    try:
        if len(pub) != 32 or len(sig) != 64:
            return False
        A = _decompress(pub)
        R = _decompress(sig[:32])
        if A is None or R is None:
            return False
        s = int.from_bytes(sig[32:], "little")
        if s >= _L:
            return False
        h = int.from_bytes(hashlib.sha512(sig[:32] + pub + msg).digest(), "little") % _L
        return _eq(_mul(s, _G), _add(R, _mul(h, A)))
    except Exception:
        return False


# ---------------- token storage (DPAPI on Windows) ----------------
def _dpapi(data, protect):
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
    buf = ctypes.create_string_buffer(data, len(data))
    inp = BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out = BLOB()
    fn = ctypes.windll.crypt32.CryptProtectData if protect else ctypes.windll.crypt32.CryptUnprotectData
    if not fn(ctypes.byref(inp), None, None, None, None, 0, ctypes.byref(out)):
        raise OSError("DPAPI failed")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def save_token(home, token):
    token = token.strip().encode()
    data = _dpapi(token, True) if os.name == "nt" else token
    path = os.path.join(home, "link.token")
    with open(path, "wb") as f:
        f.write(data)
    if os.name != "nt":
        os.chmod(path, 0o600)


def load_token(home):
    path = os.path.join(home, "link.token")
    if not os.path.exists(path):
        return None
    data = open(path, "rb").read()
    return (_dpapi(data, False) if os.name == "nt" else data).decode().strip() or None


def load_pub():
    try:
        return bytes.fromhex(open(os.path.join(APP, "link_pub.txt")).read().strip())
    except Exception:
        return None


# ---------------- the link thread ----------------
class Link:
    """on_task(task_dict) -> dict(status, text, steps, screenshot_png). Called on the link thread; blocks."""

    def __init__(self, home, on_task, log, on_state):
        self.home, self.on_task, self.log, self.on_state = home, on_task, log, on_state
        self.enabled = threading.Event()
        self.killed = threading.Event()
        self.pub = load_pub()
        self.seen_path = os.path.join(home, "link-seen.json")
        try:
            self.seen = json.load(open(self.seen_path))
        except Exception:
            self.seen = {}
        self.ctx = ssl.create_default_context()
        self.thread = None
        self.state = "off"
        self.handling = False   # True from the moment a task arrives until its result is sent (blocks auto-update restarts)

    def set_state(self, s):
        if s != self.state:
            self.state = s
            self.on_state(s)

    def start(self):
        if self.killed.is_set():
            self.log("Link was stopped by STOP/Ctrl+Alt+Q. Restart Jarvis to use the link again.")
            return False
        if not self.pub:
            self.log("Link: no public key (link_pub.txt missing). Link stays off.")
            return False
        if not load_token(self.home):
            self.log("Link: no token yet. Click 'Link token' and paste the token from Alan.")
            return False
        self.enabled.set()
        if not self.thread or not self.thread.is_alive():
            self.thread = threading.Thread(target=self._loop, daemon=True)
            self.thread.start()
        return True

    def off(self):
        self.enabled.clear()
        self.set_state("off")

    def kill(self):
        self.killed.set()
        self.enabled.clear()
        self.set_state("stopped")

    def _req(self, method, path, body=None, timeout=40):
        tok = load_token(self.home)
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(URL + path, data=data, method=method,
                                   headers={"Authorization": "Bearer " + (tok or ""), "Content-Type": "application/json",
                                            "User-Agent": "Jarvis-Win/0.2"})
        kw = {"context": self.ctx} if URL.startswith("https://") else {}
        with urllib.request.urlopen(r, timeout=timeout, **kw) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else None)

    def check(self, msg):
        """Return the task dict if signature, expiry and replay checks pass, else (None, why)."""
        try:
            payload, sig = msg["payload"], base64.b64decode(msg["sig"])
        except Exception:
            return None, "malformed"
        if not verify(self.pub, payload.encode(), sig):
            return None, "bad signature"
        t = json.loads(payload)
        now = time.time() * 1000
        if t.get("expires", 0) + SKEW * 1000 < now:
            return None, "expired"
        if t.get("created", 0) - SKEW * 1000 > now:
            return None, "from the future"
        if t.get("id") in self.seen:
            return None, "already run (replay)"
        return t, None

    def _remember(self, tid):
        cut = time.time() - 86400
        self.seen = {k: v for k, v in self.seen.items() if v > cut}
        self.seen[tid] = time.time()
        json.dump(self.seen, open(self.seen_path, "w"))

    def _loop(self):
        backoff, last_ping = 5, 0
        while not self.killed.is_set():
            if not self.enabled.is_set():
                self.enabled.wait(1)
                continue
            try:
                if time.time() - last_ping > 60:
                    _, r = self._req("POST", "/ping", {"state": "on"}, timeout=15)
                    last_ping = time.time()
                    self.set_state("paused (by Alan)" if r and r.get("paused") else "connected")
                code, msg = self._req("GET", "/next", timeout=40)
                backoff = 5
                if code != 200 or not msg or self.killed.is_set() or not self.enabled.is_set():
                    continue
                self.handling = True
                t, why = self.check(msg)
                if not t:
                    self.handling = False
                    self.log(f"Link: REFUSED a task ({why}). Nothing was run.")
                    continue
                self._remember(t["id"])
                try:
                    res = self.on_task(t)
                except Exception as e:
                    res = {"status": "error", "text": f"{type(e).__name__}: {e}", "steps": []}
                png = res.pop("screenshot_png", None)
                if png and t.get("want_screenshot", True):
                    res["screenshot_b64"] = base64.b64encode(png).decode()
                res["id"] = t["id"]
                for _ in range(3):
                    try:
                        self._req("POST", "/result", res, timeout=60)
                        self.log(f"Link: result sent to Alan ({res['status']}).")
                        break
                    except Exception as e:
                        self.log(f"Link: could not send result ({e}); retrying.")
                        time.sleep(5)
                self.handling = False
            except urllib.error.HTTPError as e:
                self.handling = False
                self.set_state("token refused" if e.code == 401 else f"error {e.code}")
                self.killed.wait(min(backoff, 60))
                backoff *= 2
            except Exception:
                self.handling = False
                self.set_state("offline")
                self.killed.wait(min(backoff, 60))
                backoff *= 2

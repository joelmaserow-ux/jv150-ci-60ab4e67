"""Jarvis 0.3.1 'hands off' stops (Joel 16 Dec 2026, copying OpenAI Jarvis's behaviour):
  - moving the REAL mouse while a task runs stops it at once
  - pressing Esc twice (within 0.6 s) stops it
Windows low-level hooks see every mouse move and key. Jarvis tags its own SendInput events with MARK in
dwExtraInfo (winio.py), and its SetCursorPos moves fall inside winio's busy window, so its own actions never
count as Joel's. Hooks only watch: they never swallow an event.
"""
import ctypes
import ctypes.wintypes as wt
import os
import threading
import time

MARK = 0x4A415256          # "JARV": set on every input Jarvis sends itself
ESC_GAP = 0.6
MOVE_PX = 80               # 0.3.8 (Joel 18 Dec 2026: "Stopped by you" while his hand rested on the mouse): a deliberate move,
MOVE_WIN = 0.5             # 80 px inside half a second; small drift never adds up over a long task any more

state = {"busy_until": 0.0}   # winio sets this around its own SetCursorPos moves


class MSLL(ctypes.Structure):
    _fields_ = [("x", wt.LONG), ("y", wt.LONG), ("mouseData", wt.DWORD), ("flags", wt.DWORD),
                ("time", wt.DWORD), ("extra", ctypes.c_size_t)]


class KBLL(ctypes.Structure):
    _fields_ = [("vk", wt.DWORD), ("scan", wt.DWORD), ("flags", wt.DWORD), ("time", wt.DWORD),
                ("extra", ctypes.c_size_t)]


class Watcher:
    """on_stop(why) is called on the hook thread; why = 'mouse' or 'esc-esc'. armed() says if a task runs."""
    def __init__(self, on_stop, armed):
        self.on_stop, self.armed = on_stop, armed
        self.last_esc = 0.0
        self.moved, self.last_xy = 0, None
        self.ok = False
        self.events = {"mouse": 0, "esc": 0}

    def start(self):
        if os.name != "nt":
            return False
        threading.Thread(target=self._loop, daemon=True).start()
        return True

    def _fire(self, why):
        try:
            self.on_stop(why)
        except Exception:
            pass

    def _loop(self):
        u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
        LRESULT = ctypes.c_ssize_t
        HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wt.WPARAM, wt.LPARAM)
        u32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, wt.WPARAM, wt.LPARAM]
        u32.CallNextHookEx.restype = LRESULT
        u32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, ctypes.c_void_p, wt.DWORD]
        u32.SetWindowsHookExW.restype = ctypes.c_void_p
        k32.GetModuleHandleW.restype = ctypes.c_void_p

        def mouse(n, wp, lp):
            try:
                if n == 0 and wp == 0x0200:    # WM_MOUSEMOVE
                    m = ctypes.cast(lp, ctypes.POINTER(MSLL)).contents
                    ours = m.extra == MARK or time.time() < state["busy_until"]
                    if self.armed() and not ours:
                        now = time.time()
                        if now - getattr(self, "win_start", 0.0) > MOVE_WIN:
                            self.win_start, self.moved = now, 0
                        if self.last_xy:
                            self.moved += abs(m.x - self.last_xy[0]) + abs(m.y - self.last_xy[1])
                        self.last_xy = (m.x, m.y)
                        if self.moved >= MOVE_PX:
                            self.moved, self.last_xy = 0, None
                            self.events["mouse"] += 1
                            threading.Thread(target=self._fire, args=("mouse",), daemon=True).start()
                    else:
                        self.moved, self.last_xy = 0, None
            except Exception:
                pass
            return u32.CallNextHookEx(None, n, wp, lp)

        def key(n, wp, lp):
            try:
                if n == 0 and wp in (0x0100, 0x0104):    # WM_KEYDOWN / WM_SYSKEYDOWN
                    k = ctypes.cast(lp, ctypes.POINTER(KBLL)).contents
                    if k.vk == 0x1B and k.extra != MARK:
                        now = time.time()
                        if now - self.last_esc <= ESC_GAP:
                            self.last_esc = 0.0
                            self.events["esc"] += 1
                            threading.Thread(target=self._fire, args=("esc-esc",), daemon=True).start()
                        else:
                            self.last_esc = now
            except Exception:
                pass
            return u32.CallNextHookEx(None, n, wp, lp)

        self._m, self._k = HOOKPROC(mouse), HOOKPROC(key)    # keep references alive
        hmod = k32.GetModuleHandleW(None)
        hm = u32.SetWindowsHookExW(14, self._m, hmod, 0)      # WH_MOUSE_LL
        hk = u32.SetWindowsHookExW(13, self._k, hmod, 0)      # WH_KEYBOARD_LL
        self.ok = bool(hm and hk)
        msg = wt.MSG()
        while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
            u32.TranslateMessage(ctypes.byref(msg))
            u32.DispatchMessageW(ctypes.byref(msg))

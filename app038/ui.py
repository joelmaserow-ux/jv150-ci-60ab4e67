"""Jarvis 0.3.1 look, copying how OpenAI's Jarvis looks and behaves in use (Joel 16 Dec 2026; no OpenAI name,
logo or artwork; neutral colours). Reference: ops/jarvis-win/ref-openai/SPEC-openai-jarvis-ui.md

  Pill - the only thing on screen: one small light frosted pill, top-right, always on top.
         Inside, left to right: a "Talk or type" text box (Enter runs what you typed), a 4-dot voice meter that
         turns into moving bars while you speak, a round white stop button with a dark square.
  Chip - a small dark chip under the pill with the task's name, only while a task runs (and ~3 s after).
  No pointer badge: Jarvis moves the real mouse pointer. No panel, transcript, step list or Dry-run switch.
  The mic is on from launch ("dismiss Jarvis" pauses it; tap the dots to listen again).
  Right-click the pill: Settings and log, Quit. Both windows are hidden from Jarvis's own screen capture.
"""
import json
import ctypes
import os
import re
import threading
import time
import tkinter as tk

try:
    import glass as _g
except Exception:
    _g = None

try:
    import voice as _voice
except Exception:      # voice extras not installed: the meter just stays as dots
    _voice = None

KEY = "#FF00FF"            # transparent colour (never drawn)
GLASS = "#6B6F78"          # frosted grey glass (Jarvis reads as translucent grey over any app)
GLASS_EDGE = "#8A8E97"
INK = "#1D1E22"
MUTED = "#D9DBE0"          # placeholder text: soft white
DOT = "#F2F3F5"
CHIP = "#2B2C31"
CHIP_EDGE = "#3C3D44"
STOP_RING = "#C9CBD0"
RED = "#D94A5C"
GREEN = "#3DB46D"
FONT = "Segoe UI"


class _NoBlur:
    """0.3.3 (Joel 17 Dec 2026: 'glitchy to move around, weird black bubbles around it'): no acrylic strips.
    The ~15 strip windows moved one by one while dragging and showed black. The pill is now one solid window."""
    mode = "solid"
    key = None

    def place(self, *a, **kw):
        pass

    def hide(self):
        pass

    def handles(self):
        return []


def _dwm_round(w, border="#34343A"):
    """Win11 rounded corners, thin border, dark title bar where there is one. Never fails the app."""
    if os.name != "nt":
        return
    try:
        h = _hwnd(w)
        dwm = ctypes.windll.dwmapi
        v = ctypes.c_int(2)                                         # DWMWCP_ROUND
        dwm.DwmSetWindowAttribute(ctypes.c_void_p(h), 33, ctypes.byref(v), 4)
        col = int(border[5:7] + border[3:5] + border[1:3], 16)      # COLORREF is 0x00BBGGRR
        c = ctypes.c_int(col)
        dwm.DwmSetWindowAttribute(ctypes.c_void_p(h), 34, ctypes.byref(c), 4)
        d = ctypes.c_int(1)
        dwm.DwmSetWindowAttribute(ctypes.c_void_p(h), 20, ctypes.byref(d), 4)   # dark title bar
    except Exception:
        pass


class PopMenu:
    """0.3.3 (Joel 17 Dec 2026: 'when i right click the bubble, i still cant see the top option'): our own dark menu.
    The Windows menu opened under the always-on-top pill. This one is always-on-top itself and opens BELOW the pill
    (above it near the bottom of the screen), never over it. Closes on any click outside it, or after 15 s."""
    BG, HOV, FG, LINE = "#1B1B1F", "#2E2E35", "#F3F3F5", "#34343A"

    def __init__(self, ui):
        self.ui, self.t, self.rect, self.labels = ui, None, None, []

    def items(self):
        a = self.ui.app
        on = bool(a.listener and a.listener.running)
        return [("Stop listening" if on else "Start listening", self.ui.toggle_listen),
                ("Settings", self.ui.show_window), None, ("Quit Jarvis", a.quit)]

    def open(self):
        self.close()
        u = self.ui
        r, k = u.app.root, u.k
        t = tk.Toplevel(r)
        self.t = t
        try:   # 0.3.4: Tk owns this flag; a hand-set style is wiped when Tk rewrites the style (e.g. -alpha). Set at birth.
            t.attributes("-toolwindow", True)
        except tk.TclError:
            pass
        t.title(f"Jarvis menu - {r.title()}")
        t.overrideredirect(True)
        t.attributes("-topmost", True)
        t.configure(bg=self.BG)
        try:
            _hide_from_capture(t)       # 0.3.4: the menu also never shows in Task View / Alt+Tab
        except Exception:
            pass
        f = tk.Frame(t, bg=self.BG, padx=int(5 * k), pady=int(5 * k))
        f.pack(fill="both", expand=True)
        self.labels = []
        for it in self.items():
            if it is None:
                tk.Frame(f, bg=self.LINE, height=max(1, int(k))).pack(fill="x", pady=int(4 * k), padx=int(8 * k))
                continue
            text, cmd = it
            lab = tk.Label(f, text=text, bg=self.BG, fg=self.FG, font=(FONT, 10), anchor="w",
                           padx=int(12 * k), pady=int(6 * k), width=15, cursor="hand2")
            lab.pack(fill="x")
            lab.bind("<Enter>", lambda e, l=lab: l.configure(bg=self.HOV))
            lab.bind("<Leave>", lambda e, l=lab: l.configure(bg=self.BG))
            lab.bind("<ButtonRelease-1>", lambda e, c=cmd: (self.close(), c()))
            self.labels.append(text)
        t.update_idletasks()
        w, h = t.winfo_reqwidth(), t.winfo_reqheight()
        sw, sh = r.winfo_screenwidth(), r.winfo_screenheight()
        gap = int(8 * k)
        below = u.y + u.h + gap
        try:
            if u.chip.winfo_viewable():
                below += int(28 * k)                    # keep the task chip in view too
        except Exception:
            pass
        # 0.3.5 (Joel 17 Dec 2026): inside the screen's work area at every pill position (never on the taskbar,
        # never over the task chip when the chip sits above the pill)
        wl, wtop, wr, wb = work_area(r)
        x = max(wl, min(u.x + u.w - w, wr - w))
        above = u.y - gap - h
        try:
            if u.chip.winfo_viewable() and getattr(u, "chip_above", False):
                above -= int(28 * k)
                below = u.y + u.h + gap
        except Exception:
            pass
        y = below if below + h <= wb else max(wtop, above)
        t.geometry(f"{w}x{h}+{x}+{y}")
        self.rect = (x, y, x + w, y + h)
        _dwm_round(t, self.LINE)
        t.lift()
        self._opened = time.time()
        # 0.3.5 (Joel 17 Dec 2026): the menu shut itself if the right button was still held 0.15 s after it opened
        # (a slow click), and a very quick click elsewhere did not close it. It now waits for the buttons to be let
        # go, then closes on the next press outside it, however short.
        self._armed = False
        if os.name == "nt":
            for vk in (1, 2):
                ctypes.windll.user32.GetAsyncKeyState(vk)       # forget presses from before the menu opened
        t.after(30, self._watch)

    def _watch(self):
        """Close on a click anywhere outside the menu (the pill never takes focus, so FocusOut can't be used)."""
        if not self.t:
            return
        try:
            if os.name == "nt":
                u32 = ctypes.windll.user32
                st = [u32.GetAsyncKeyState(vk) for vk in (1, 2)]
                held = any(v & 0x8000 for v in st)
                if not self._armed:
                    self._armed = not held
                    down = False
                else:
                    down = held or any(v & 1 for v in st)
                if down:
                    x, y = self.t.winfo_pointerxy()
                    x1, y1, x2, y2 = self.rect
                    if not (x1 <= x < x2 and y1 <= y < y2):
                        self.close()
                        return
            if time.time() - self._opened > 15:
                self.close()
                return
            self.t.after(25, self._watch)
        except tk.TclError:
            self.t = None

    def is_open(self):
        return self.t is not None

    def close(self):
        if self.t is not None:
            try:
                self.t.destroy()
            except tk.TclError:
                pass
        self.t = None


def _hwnd(w):
    w.update_idletasks()
    try:
        return int(w.wm_frame(), 16)
    except Exception:
        return w.winfo_id()


def _hide_from_capture(w):
    """No taskbar button, never takes focus from the app Jarvis works in, and Desktop Duplication skips it."""
    if os.name != "nt":
        return "visible-in-shots"
    in_shots = os.environ.get("JARVIS_OVERLAY_IN_SHOTS") == "1"   # tests: stays a tool window, just visible in shots
    u32 = ctypes.windll.user32
    u32.SetWindowDisplayAffinity.argtypes = [ctypes.c_void_p, ctypes.c_uint]

    def apply():
        try:
            h = _hwnd(w)
        except tk.TclError:
            return False
        tool_window(h)
        return False if in_shots else bool(u32.SetWindowDisplayAffinity(h, 0x11))
    if not getattr(w, "_jarvis_map_bound", False):
        # 0.3.4 (Joel 17 Dec 2026, bubble in Task View): CI showed the pill listed even after the style was set, because
        # Tk recreates the frame window on show/alpha changes. Re-apply on every map so it can never come back.
        w._jarvis_map_bound = True
        w.bind("<Map>", lambda e: e.widget is w and w.after_idle(apply), add="+")
    ok = apply()
    return "visible-in-shots" if in_shots else ("excluded" if ok else "monitor-only")


def tool_window(h):
    """0.3.4 (Joel 17 Dec 2026: the bubble showed in the three-finger Task View): TOOLWINDOW on, APPWINDOW off, and
    tell Windows the frame changed. Setting the style on a window that is already showing without SWP_FRAMECHANGED
    left Task View and Alt+Tab listing it."""
    if os.name != "nt" or not h:
        return
    u32 = ctypes.windll.user32
    u32.SetWindowLongW(h, -20, (u32.GetWindowLongW(h, -20) | 0x80) & ~0x40000)
    u32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p] + [ctypes.c_int] * 4 + [ctypes.c_uint]
    u32.SetWindowPos(h, None, 0, 0, 0, 0, 0x1 | 0x2 | 0x4 | 0x10 | 0x20)   # NOSIZE NOMOVE NOZORDER NOACTIVATE FRAMECHANGED


def _procs():
    """pid -> (parent pid, exe name) for every process, standard library only (Toolhelp32)."""
    import ctypes.wintypes as wt

    class PE(ctypes.Structure):
        _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wt.DWORD), ("cntThreads", wt.DWORD),
                    ("th32ParentProcessID", wt.DWORD), ("pcPriClassBase", ctypes.c_long), ("dwFlags", wt.DWORD),
                    ("szExeFile", ctypes.c_wchar * 260)]
    k32 = ctypes.windll.kernel32
    k32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)
    out = {}
    e = PE()
    e.dwSize = ctypes.sizeof(PE)
    try:
        ok = k32.Process32FirstW(ctypes.c_void_p(snap), ctypes.byref(e))
        while ok:
            out[e.th32ProcessID] = (e.th32ParentProcessID, e.szExeFile.lower())
            ok = k32.Process32NextW(ctypes.c_void_p(snap), ctypes.byref(e))
    finally:
        k32.CloseHandle(ctypes.c_void_p(snap))
    return out


def jarvis_pids():
    """pids of every process showing a Jarvis bubble (any version since 0.3.1)."""
    import ctypes.wintypes as wt
    u32 = ctypes.windll.user32
    found = set()
    proto = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def cb(h, _):
        n = u32.GetWindowTextLengthW(h)
        if n:
            b = ctypes.create_unicode_buffer(n + 1)
            u32.GetWindowTextW(h, b, n + 1)
            if b.value.startswith("Bubble - Jarvis") or b.value.startswith("Jarvis menu - Jarvis"):
                pid = wt.DWORD()
                u32.GetWindowThreadProcessId(h, ctypes.byref(pid))
                found.add(pid.value)
        return True
    u32.EnumWindows(proto(cb), 0)
    return found


def _image_path(pid):
    """Full exe path of a process (PROCESS_QUERY_LIMITED_INFORMATION works even on a copy running as administrator)."""
    k32 = ctypes.windll.kernel32
    k32.OpenProcess.restype = ctypes.c_void_p
    h = k32.OpenProcess(0x1000, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = ctypes.c_ulong(1024)
        if k32.QueryFullProcessImageNameW(ctypes.c_void_p(h), 0, buf, ctypes.byref(n)):
            return buf.value
        return ""
    finally:
        k32.CloseHandle(ctypes.c_void_p(h))


def _cmdline(pid):
    """Command line of another process (NtQueryInformationProcess class 60, Windows 8.1+; limited-query access is
    enough, so it works on a copy running as administrator). '' when it cannot be read."""
    k32 = ctypes.windll.kernel32
    k32.OpenProcess.restype = ctypes.c_void_p
    h = k32.OpenProcess(0x1000, False, pid)
    if not h:
        return ""
    try:
        nt = ctypes.windll.ntdll
        size = ctypes.c_ulong(0)
        nt.NtQueryInformationProcess(ctypes.c_void_p(h), 60, None, 0, ctypes.byref(size))
        if not size.value or size.value > 65536:
            return ""
        buf = ctypes.create_string_buffer(size.value)
        if nt.NtQueryInformationProcess(ctypes.c_void_p(h), 60, buf, size, ctypes.byref(size)) != 0:
            return ""

        class US(ctypes.Structure):
            _fields_ = [("Length", ctypes.c_ushort), ("MaximumLength", ctypes.c_ushort), ("Buffer", ctypes.c_void_p)]
        us = US.from_buffer(buf)
        return ctypes.wstring_at(us.Buffer, us.Length // 2) if us.Buffer and us.Length else ""
    except Exception:
        return ""
    finally:
        k32.CloseHandle(ctypes.c_void_p(h))


def jarvis_python_pids(procs):
    """0.3.6 (Joel 18 Dec 2026: the server saw two Jarvis copies on his laptop for 10+ hours, and the window-title
    search had not ended the older one). Every process running Jarvis's own bundled Python (a ...\\python\\python(w).exe
    with ..\\app\\jarvis.py beside it), whether or not its bubble window can be seen."""
    out = set()
    for pid, (_pp, exe) in procs.items():
        if exe not in ("python.exe", "pythonw.exe"):
            continue
        path = _image_path(pid)
        if not (path and os.path.isfile(os.path.join(os.path.dirname(os.path.dirname(path)), "app", "jarvis.py"))):
            continue
        cl = _cmdline(pid).lower().replace("/", "\\")
        # only Jarvis itself (app\\jarvis.py) or its supervisor (boot.py); never anything else run on that Python
        if re.search(r'(^|[\\" ])(jarvis|boot)\.pyw?"?(\s|$)', cl):
            out.add(pid)
    return out


def take_over_old_copies(log=print):
    """0.3.4 (Joel 17 Dec 2026: a bubble stayed stuck on screen after he closed Jarvis, could not be moved, and
    vanished from screenshots = an older Jarvis still running). Only one Jarvis runs: a new one ends every other
    copy, and that copy's run.cmd supervisor first so it cannot start it again."""
    if os.name != "nt" or os.environ.get("JARVIS_ALLOW_SECOND") == "1":
        return []
    me = os.getpid()
    try:
        procs = _procs()
        mine, cur = {me}, me
        for _ in range(16):                  # 0.3.6: never this copy's own chain (boot.py, run.cmd, a test driver above it)
            cur = procs.get(cur, (0, ""))[0]
            if not cur or cur in mine:
                break
            mine.add(cur)
        k32 = ctypes.windll.kernel32
        k32.OpenProcess.restype = ctypes.c_void_p
        ended = []

        failed = []

        def end(pid):
            if pid in mine or procs.get(pid, (0, ""))[1] not in ("python.exe", "pythonw.exe"):
                return
            h = k32.OpenProcess(0x0001, False, pid)          # PROCESS_TERMINATE
            if h:
                if k32.TerminateProcess(ctypes.c_void_p(h), 0):
                    ended.append(pid)
                else:
                    failed.append(pid)
                k32.CloseHandle(ctypes.c_void_p(h))
            else:
                failed.append(pid)
        others = (jarvis_pids() | jarvis_python_pids(procs)) - mine
        parents = {procs.get(pid, (0, ""))[0] for pid in others} - mine
        for pid in list(parents) + [p for p in others if p not in parents]:   # supervisors first, so none restarts its copy
            if pid not in ended and pid not in failed:
                end(pid)
        if ended:
            log(f"Closed an older Jarvis that was still running (process {', '.join(map(str, ended))}).")
        if failed:
            log(f"An older Jarvis (process {', '.join(map(str, failed))}) could not be closed from here (it may be running "
                "as administrator); it is asked to close itself.")
        return ended
    except Exception as e:
        log(f"(could not check for an older Jarvis: {e})")
        return []


def ensure_desktop_shortcut(log=print):
    """0.3.4 (Joel 17 Dec 2026: double-clicked run.cmd inside the zip, which sat next to the extracted folder with the
    same name): a 'Jarvis' shortcut on the Desktop that always starts the extracted copy that is running now.
    Skipped when Jarvis itself runs from a temp folder (opened inside a zip)."""
    if os.name != "nt" or os.environ.get("JARVIS_NO_SHORTCUT") == "1":
        return ""
    import subprocess
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    pyw, boot = os.path.join(root, "python", "pythonw.exe"), os.path.join(root, "boot.py")
    tmp = os.path.abspath(os.environ.get("TEMP", "")).lower()
    if not (os.path.exists(pyw) and os.path.exists(boot)) or (tmp and root.lower().startswith(tmp)):
        return ""
    try:
        ps = ("$d=[Environment]::GetFolderPath('Desktop');$l=Join-Path $d 'Jarvis.lnk';$w=New-Object -ComObject WScript.Shell;"
              "if(Test-Path $l){$s=$w.CreateShortcut($l);if($s.TargetPath -eq $env:JPYW -and $s.Arguments -eq ('\"'+$env:JBOOT+'\"')){'same';exit}};"
              "$s=$w.CreateShortcut($l);$s.TargetPath=$env:JPYW;$s.Arguments='\"'+$env:JBOOT+'\"';"
              "$s.WorkingDirectory=$env:JROOT;$s.Description='Vantage Jarvis';$s.Save();'made'")
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, text=True,
                           timeout=20, creationflags=0x08000000,
                           env=dict(os.environ, JPYW=pyw, JBOOT=boot, JROOT=root))
        out = (r.stdout or "").strip()
        if out == "made":
            log("Put a Jarvis shortcut on your Desktop: double-click it to open Jarvis from now on.")
        return out
    except Exception as e:
        log(f"(could not make the Desktop shortcut: {e})")
        return ""


def work_area(root):
    """0.3.5 (Joel 17 Dec 2026): the part of the main screen not covered by the taskbar (left, top, right, bottom).
    The pill, its chip and its menu are kept inside it, so nothing of Jarvis sits on or under the taskbar."""
    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    if os.name == "nt":
        try:
            import ctypes.wintypes as wt
            r = wt.RECT()
            if ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(r), 0) and r.right > r.left and r.bottom > r.top:
                return max(0, r.left), max(0, r.top), min(sw, r.right), min(sh, r.bottom)
        except Exception:
            pass
    return 0, 0, sw, sh - 48


def short_error(msg):
    """0.3.5 (Joel 17 Dec 2026): the chip cut error text mid-word ("Can't: Claude Code is not install"). Known
    problems get a short plain line; anything else is cut at a word, with an ellipsis."""
    m = str(msg).lower()
    if "not installed" in m:
        return "Claude Code isn't installed"
    if "claude code exited" in m or "claude code stopped" in m:
        return "Claude Code closed. Signed in?"
    if "gave no answer" in m:
        return "Claude Code did not answer"
    t = str(msg).strip()
    if not t.startswith("Stopped"):          # "Stopped at the 30-step limit." reads fine by itself
        t = "Can't: " + t
    if len(t) > 34:
        t = t[:33].rsplit(" ", 1)[0].rstrip(" ,.;:") + "…"
    return t


def _scale(root):
    try:
        return max(1.0, root.winfo_fpixels("1i") / 96.0)
    except Exception:
        return 1.0


def round_rect(c, x1, y1, x2, y2, r, **kw):
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2, x2 - r, y2,
           x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return c.create_polygon(pts, smooth=True, **kw)


def capsule(c, x1, y1, x2, y2, fill, outline, tags):
    """A true pill: two half-circles and a band (Tk's smoothed polygon leaves the ends squarish)."""
    d = y2 - y1
    c.create_oval(x1, y1, x1 + d, y2, fill=outline, outline="", tags=tags)
    c.create_oval(x2 - d, y1, x2, y2, fill=outline, outline="", tags=tags)
    c.create_rectangle(x1 + d / 2, y1, x2 - d / 2, y2, fill=outline, outline="", tags=tags)
    c.create_oval(x1 + 1, y1 + 1, x1 + d - 1, y2 - 1, fill=fill, outline="", tags=tags)
    c.create_oval(x2 - d + 1, y1 + 1, x2 - 1, y2 - 1, fill=fill, outline="", tags=tags)
    c.create_rectangle(x1 + d / 2, y1 + 1, x2 - d / 2, y2 - 1, fill=fill, outline="", tags=tags)


def exit_soon(home, secs=4):
    """Quit must always end the app (a half-closed window kept the old copy alive in the 16 Dec engine test)."""
    def trace(what):
        try:
            with open(os.path.join(home, "logs", "quit-trace.txt"), "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%H:%M:%S')} {what}\n")
        except Exception:
            pass
    trace("quit called")

    def force():
        time.sleep(secs)
        trace("still running after quit: forced exit")
        os._exit(0)
    threading.Thread(target=force, daemon=True).start()


AUTO_HINT = ("\n(Decide for yourself: if this only asks a question or for a plan, answer it with done and take no "
             "actions; otherwise do it.)")


def auto_mode(task, plan_only):
    """No Dry-run switch (Joel 16 Dec 2026): Claude picks plan vs act. Guard blocks + Ctrl+Alt+Q unchanged."""
    return task if plan_only else task + AUTO_HINT


def mic_level():
    """(rms, seconds since last frame, talking) from the live listener, or None."""
    L = getattr(_voice, "LEVEL", None)
    if not L:
        return None
    return L[0], time.time() - L[1], L[2]


class Bubble:
    """Named Bubble so jarvis.py's hooks stay as they are; it draws the pill + chip."""
    W, H = 176, 28          # logical px at 100% scale (Jarvis: ~170x25 pt)
    TOP, RIGHT = 12, 20

    def __init__(self, app, settings, version):
        self.app, r = app, app.root
        self.k = _scale(r)
        self.state, self.text = "idle", ""
        self.task_name = ""
        self.flash_until = 0
        self.phase = 0
        self.cancel_ev = None
        self.home = getattr(__import__(type(app).__module__), "HOME", os.path.expanduser("~"))
        k = self.k
        self.w, self.h = int(self.W * k), int(self.H * k)
        # ---- the pill ----
        self.b = tk.Toplevel(r)
        try:   # 0.3.4: Tk owns this flag; a hand-set style is wiped when Tk rewrites the style (e.g. -alpha). Set at birth.
            self.b.attributes("-toolwindow", True)
        except tk.TclError:
            pass
        self.b.title(f"Bubble - {r.title()}")
        self.b.overrideredirect(True)
        self.b.attributes("-topmost", True)
        # 0.3.1 premium (Joel 11:41pm): the pill window holds Windows' acrylic blur, cut to a capsule; a
        # click-through layer above it (glass.py) draws everything you see, anti-aliased. BASE is black: under
        # the acrylic accent GDI black is see-through. No accent (or no Pillow) = a solid grey pill instead.
        self.premium = bool(_g and _g.NT and _g.Image is not None and os.environ.get("JARVIS_FLAT_PILL") != "1")
        self.base_bg = "#000000" if self.premium else GLASS
        self.b.configure(bg=self.base_bg)
        self.c = tk.Canvas(self.b, width=self.w, height=self.h, bg=self.base_bg, highlightthickness=0)
        self.c.pack()
        # the text box is an invisible input sink in premium mode; the layer draws its text and caret
        efg = self.base_bg if self.premium else MUTED
        self.entry = tk.Entry(self.c, relief="flat", bd=0, bg=self.base_bg, fg=efg, insertbackground=efg,
                              selectbackground=self.base_bg, selectforeground=efg, disabledbackground=self.base_bg,
                              font=(FONT, 9), highlightthickness=0)
        self.placeholder = True
        self.hint = "Tap to talk"
        self.shown = True
        self._last_key = None
        self._amp = 0.0
        self.entry.insert(0, self.hint)
        self.entry.bind("<FocusIn>", self._focus_in)
        self.entry.bind("<FocusOut>", self._focus_out)
        self.entry.bind("<Return>", self._typed)
        self.entry.bind("<Escape>", lambda e: (self._clear(), self.app.root.focus_set()))
        # 0.3.3 (Joel 17 Dec 2026: "i dont want to type into it, only speak"): the text box sits outside the
        # visible pill, so a tap never opens typing. The pill shows what it hears instead.
        self.heard_text, self.heard_until, self.listen_since, self.mic_note = "", 0.0, 0.0, ""
        self._peak = []
        self._drag_to = None
        self.pop = PopMenu(self)
        self.entry_win = self.c.create_window(-2000, self.h // 2, window=self.entry, anchor="w",
                                              width=int(96 * k), height=int(18 * k))
        for w in (self.c, self.entry):          # 0.3.3: press-and-move drags; a click acts on release
            w.bind("<ButtonPress-1>", self._press, add="+")
            w.bind("<B1-Motion>", self._motion)
            w.bind("<ButtonRelease-1>", self._release, add="+")
        self.c.bind("<Button-3>", self._menu)
        self.entry.bind("<Button-3>", self._menu)
        # ---- the chip ----
        self.chip = tk.Toplevel(r)
        try:   # 0.3.4: Tk owns this flag; a hand-set style is wiped when Tk rewrites the style (e.g. -alpha). Set at birth.
            self.chip.attributes("-toolwindow", True)
        except tk.TclError:
            pass
        self.chip.title(f"Chip - {r.title()}")
        self.chip.overrideredirect(True)
        self.chip.attributes("-topmost", True)
        self.chip.configure(bg=self.base_bg if self.premium else KEY)
        if not self.premium:
            try:
                self.chip.attributes("-transparentcolor", KEY)
            except tk.TclError:
                pass
        self.cc = tk.Canvas(self.chip, width=10, height=int(22 * k), bg=self.base_bg if self.premium else KEY,
                            highlightthickness=0)
        self.cc.pack()
        self.cc.bind("<Button-1>", lambda e: self.app.do_stop() if self.app.running else None)
        self.chip.withdraw()
        self.menu = tk.Menu(self.b, tearoff=0)
        self.menu.add_command(label="Settings and log...", command=self.show_window)
        self.menu.add_command(label="Listen / pause listening", command=self.toggle_listen)
        self.menu.add_separator()
        self.menu.add_command(label="Quit", command=app.quit)
        if os.environ.get("JARVIS_SHOW_WINDOW") != "1":   # automated engine tests type into it, so they keep it open
            r.protocol("WM_DELETE_WINDOW", r.withdraw)
            r.withdraw()
        self.overlay = None     # no pointer badge any more: Jarvis moves the real pointer
        self.place()
        self.b.update_idletasks()
        self.capture_mode = _hide_from_capture(self.b)
        _hide_from_capture(self.chip)
        self.glass_mode = ""
        if self.premium:
            try:
                self._premium_setup()
            except Exception as e:      # never stop the app over looks
                self._flat(e.__class__.__name__)
        self.draw()
        self.tick()

    # ---- geometry ----
    def place(self):
        r = self.app.root
        sw, sh = r.winfo_screenwidth(), r.winfo_screenheight()
        self.x, self.y = sw - self.w - int(self.RIGHT * self.k), int(self.TOP * self.k)
        try:   # 0.3.3 (Joel 17 Dec): the pill stays where you dragged it
            p = json.load(open(os.path.join(self.home, "pill.json"), encoding="utf-8"))
            x, y = int(p["x"]), int(p["y"])
            if 0 <= x <= sw - self.w and 0 <= y <= sh - self.h:
                self.x, self.y = x, y
        except Exception:
            pass
        # 0.3.5 (Joel 17 Dec 2026): always fully inside the work area (a saved spot under the taskbar, or from a
        # bigger screen, is pulled back in)
        wl, wtop, wr, wb = work_area(r)
        self.x = max(wl, min(self.x, wr - self.w))
        self.y = max(wtop, min(self.y, wb - self.h))
        self.b.geometry(f"{self.w}x{self.h}+{self.x}+{self.y}")

    # ---- 0.3.3: drag the pill anywhere (press and move; a plain click still works as before) ----
    def _press(self, e):
        self._drag = (e.x_root, e.y_root, self.x, self.y, False)

    def _motion(self, e):
        d = getattr(self, "_drag", None)
        if not d:
            return
        dx, dy = e.x_root - d[0], e.y_root - d[1]
        if not d[4] and abs(dx) + abs(dy) < 5:
            return
        r = self.app.root
        wl, wtop, wr, wb = work_area(r)      # 0.3.5: stops at the taskbar, not 18 px into it
        x = max(wl, min(wr - self.w, d[2] + dx))
        y = max(wtop, min(wb - self.h, d[3] + dy))
        self._drag = d[:4] + (True,)
        # 0.3.3: move once per screen frame with the newest position (Tk sends many motions; each used to move
        # every window and repaint, which looked jittery)
        first = self._drag_to is None
        self._drag_to = (x, y)
        if first:
            self.app.root.after(12, self._apply_drag)
        return "break"

    def _apply_drag(self):
        p, self._drag_to = self._drag_to, None
        if not p:
            return
        x, y = p
        self.x, self.y = x, y
        self.draw()                     # the visible layer first (one UpdateLayeredWindow call, position included)
        self.b.geometry(f"{self.w}x{self.h}+{x}+{y}")
        if self.chip.winfo_viewable():
            self.draw_chip()

    def _release(self, e):
        d, self._drag = getattr(self, "_drag", None), None
        if self._drag_to:
            self._apply_drag()
        if d and d[4]:
            try:
                json.dump({"x": self.x, "y": self.y}, open(os.path.join(self.home, "pill.json"), "w", encoding="utf-8"))
            except Exception:
                pass
            if self.premium:
                self._raise_layer()
            return "break"
        if e.widget in (self.c, self.entry):
            self._click(e)

    # ---- premium glass (glass.py) ----
    M = 14        # shadow margin, logical px

    def _layer(self, title):
        t = tk.Toplevel(self.app.root)
        t.title(title)
        try:   # 0.3.4: Tk owns this flag; a hand-set style is wiped when Tk rewrites the style (e.g. -alpha). Set at birth.
            t.attributes("-toolwindow", True)
        except tk.TclError:
            pass
        t.overrideredirect(True)
        t.attributes("-topmost", True)
        t.geometry("1x1+-100+-100")
        h = _g.hwnd_of(t)
        _g.ex_style(h, 0x80000 | 0x20 | 0x80 | 0x08000000)   # layered, click-through, tool window, no-activate
        _hide_from_capture(t)
        return t, h

    def _premium_setup(self):
        k = self.k
        self.m = int(self.M * k)
        self.hb = _g.hwnd_of(self.b)
        # the pill window itself only takes clicks and typing now: almost invisible (alpha 1%), above everything
        self.b.attributes("-alpha", 0.01)
        self.chip.attributes("-alpha", 0.01)
        self.blur = _NoBlur()          # 0.3.3: one solid window (see _NoBlur)
        self.blur.place(self.x, self.y, self.w, self.h, k)
        self.glass_mode = self.blur.mode
        self.cblur = _NoBlur()
        self.L, self.hl = self._layer(f"Bubble layer - {self.app.root.title()}")
        self.CL, self.hcl = self._layer(f"Bubble chip layer - {self.app.root.title()}")
        self._hide_chip_layer()
        self.hc = _g.hwnd_of(self.chip)
        self.chip_mode = self.glass_mode
        # 0.3.3: solid near-black pill, soft top rim, like Wispr Flow (no see-through strips to lag behind a drag)
        self._base_img = _g.glass_base(self.w, self.h, k, self.m, (20, 20, 24, 246), 46, 10)
        self._base_img = _g.Image.alpha_composite(self._base_img, _g.outline_ring(self.w, self.h, self.m, k))
        self._chip_cache = {}
        for ev in ("<FocusIn>", "<ButtonRelease-1>", "<Map>"):
            self.b.bind(ev, lambda e: self._raise_layer(), add="+")
        self._raise_layer()

    def _flat(self, why):
        """Any glass failure: back to the plain grey pill, fully visible (never an invisible pill)."""
        self.premium = False
        self.glass_mode = f"flat ({why})"[:80]
        for w in ("b", "chip"):
            try:
                getattr(self, w).attributes("-alpha", 1.0)
            except Exception:
                pass
        for name in ("blur", "cblur"):
            try:
                getattr(self, name).hide()
            except Exception:
                pass
        for name in ("L", "CL"):
            try:
                getattr(self, name).withdraw()
            except Exception:
                pass
        self.b.configure(bg=GLASS)
        self.c.configure(bg=GLASS)
        self.entry.configure(bg=GLASS, fg=MUTED, insertbackground="white")
        self.chip.configure(bg=KEY)
        self.cc.configure(bg=KEY)
        try:
            self.chip.attributes("-transparentcolor", KEY)
        except Exception:
            pass

    def _hide_chip_layer(self):
        """The chip layer stays mapped (withdraw/deiconify lost its layered content on the 16 Dec CI run); hiding it
        = one fully transparent pixel off screen."""
        _g.push(self.hcl, _g.Image.new("RGBA", (1, 1), (0, 0, 0, 0)), -50, -50)

    def _raise_layer(self):
        if getattr(self, "hl", None):
            _g.stack(self.hl, self.blur, self.hb)
            if self.chip.winfo_viewable():
                _g.stack(self.hcl, self.cblur, self.hc)

    def _render_pill(self):
        g, k, S = _g, self.k, _g.SS
        img = self._base_img.copy()
        W, H = img.size
        top = g.Image.new("RGBA", (W * S, H * S), (0, 0, 0, 0))
        d = g.ImageDraw.Draw(top)
        m, h = self.m, self.h
        cy = (m + h / 2) * S
        # text: placeholder in soft white, typed text in white with a blinking caret
        tx = (m + 12 * k) * S
        f = g.font(int(11.5 * k * S))
        typing = not self.placeholder
        txt, bright = (self.entry.get(), True) if typing else self.pill_text()
        maxw = 104 * k * S
        # 0.3.5 (Joel 17 Dec 2026): long heard text lost its start and opening quote; now the start stays and
        # the end is cut with an ellipsis (typing still keeps the end, where the caret is)
        if not typing and f.getlength(txt) > maxw:
            tail = "…\u201d" if txt.endswith("\u201d") else "…"
            body = txt[:-1] if txt.endswith("\u201d") else txt
            while body and f.getlength(body.rstrip() + tail) > maxw:
                body = body[:-1]
            txt = body.rstrip() + tail
        while txt and f.getlength(txt) > maxw:
            txt = txt[1:]
        self._shown_txt = txt
        d.text((tx, cy), txt, font=f, anchor="lm", fill=(255, 255, 255, 250) if (typing or bright) else (236, 237, 241, 200))
        if typing and self.app.root.focus_get() is self.entry and (self.phase // 8) % 2 == 0:
            cx = tx + f.getlength(txt) + 1.5 * k * S
            d.rounded_rectangle((cx, cy - 7 * k * S, cx + 1.2 * k * S, cy + 7 * k * S), radius=0.6 * k * S,
                                fill=(255, 255, 255, 235))
        # meter: 4 short ticks at rest (as Jarvis), moving bars while you speak
        mx = (m + self.meter_x()) * S
        lv = mic_level()
        speaking = bool(lv and lv[1] < 0.3 and (lv[2] or lv[0] > 0.01))
        listening = bool(self.app.listener and self.app.listener.running)
        bw = 1.5 * k * S
        target = min(1.0, (lv[0] if lv else 0) * 25) if speaking else 0.0
        self._amp += (target - self._amp) * 0.35          # smoothed: bars glide instead of jumping (0.3.2)
        amp = round(self._amp * 8) / 8                     # 8 steps, so a still voice = a still pill
        caret = typing and self.app.root.focus_get() is self.entry and (self.phase // 8) % 2 == 0
        key = (txt, bright, caret, amp, listening, speaking, bool(self.app.running), self.x, self.y)
        if key == self._last_key:
            return                                         # nothing visible changed: no repaint, no flicker
        self._last_key = key
        for i in range(4):
            x = mx + i * 3.6 * k * S
            if amp > 0:
                hh = max(4.5, (4.5 + 9 * amp * (0.65, 1.0, 0.85, 0.55)[i])) * k * S
            else:
                hh = (5 if i in (1, 2) else 4) * k * S
            col = (255, 255, 255, 255) if (listening or speaking) else (255, 255, 255, 120)
            d.rounded_rectangle((x - bw / 2, cy - hh / 2, x + bw / 2, cy + hh / 2), radius=bw / 2, fill=col)
        # round white stop button, dark rounded square
        x1, y1, x2, y2 = self.stop_box()
        d.ellipse(((m + x1) * S, (m + y1) * S, (m + x2) * S, (m + y2) * S), fill=(255, 255, 255, 255))
        sq = 3.6 * k * S
        sx, sy = (m + (x1 + x2) / 2) * S, (m + (y1 + y2) / 2) * S
        d.rounded_rectangle((sx - sq, sy - sq, sx + sq, sy + sq), radius=1.6 * k * S,
                            fill=(28, 29, 34, 255) if self.app.running else (70, 72, 80, 255))
        top = top.resize((W, H), g.Image.LANCZOS)
        img = g.Image.alpha_composite(img, top)
        if not g.push(self.hl, img, self.x - m, self.y - m):
            self.glass_err = "pill layer update failed"

    def _render_chip(self, text, dot, cw, ch, cx, cy):
        g, k, S = _g, self.k, _g.SS
        m = int(10 * k)
        key = (cw, ch)
        if key not in self._chip_cache:
            base = g.glass_base(cw, ch, k, m, (20, 20, 24, 246), 46, 10, 60)
            self._chip_cache = {key: base}
        img = self._chip_cache[key].copy()
        W, H = img.size
        top = g.Image.new("RGBA", (W * S, H * S), (0, 0, 0, 0))
        d = g.ImageDraw.Draw(top)
        tx = (m + 11 * k) * S
        cyy = (m + ch / 2) * S
        if dot:
            d.ellipse((tx, cyy - 3 * k * S, tx + 6 * k * S, cyy + 3 * k * S), fill=dot + (255,))
            tx += 10 * k * S
        d.text((tx, cyy), text, font=g.font(int(10.5 * k * S), "semibold"), anchor="lm", fill=(255, 255, 255, 240))
        img = g.Image.alpha_composite(img, top.resize((W, H), g.Image.LANCZOS))
        if not g.push(self.hcl, img, cx - m, cy - m):
            self.glass_err = "chip layer update failed"

    def stop_box(self):
        k = self.k
        d = int(20 * k)
        x2 = self.w - int(4 * k)
        return x2 - d, (self.h - d) // 2, x2, (self.h - d) // 2 + d

    def meter_x(self):
        return int(124 * self.k)

    # ---- 0.3.3: what the pill says (Wispr Flow style: you always see that it hears you) ----
    def pill_text(self):
        """(text, bright). Newest first: what it just heard, a mic problem, listening, the hint."""
        now = time.time()
        a = self.app
        if self.heard_text and now < self.heard_until:
            return "\u201c" + self.heard_text + "\u201d", True
        listening = bool(a.listener and a.listener.running)
        if listening and self.mic_note:
            return self.mic_note, True
        if listening:
            return ("Hearing you…" if getattr(self, "transcribing", False) else "Listening…"), True
        return self.hint, False

    def show_heard(self, text):
        self.heard_text = text.strip()
        self.heard_until = time.time() + 4.0
        self.transcribing = False
        self._last_key = None
        self.draw()

    def check_mic(self):
        """Says so on the pill when the mic sends nothing (Windows mic access off, wrong mic, muted)."""
        a = self.app
        if not (a.listener and a.listener.running):
            self.mic_note, self._peak = "", []
            return
        now = time.time()
        if not self.listen_since:
            self.listen_since = now
        lv = mic_level()
        fresh = bool(lv and lv[1] < 1.0)          # mic_level() gives seconds since the last frame
        self._peak = [(t, v) for t, v in self._peak if now - t < 4.0] + ([(now, lv[0])] if fresh else [])
        note = ""
        if getattr(a, "mic_fail", False):          # 0.3.5: no input device at all: say so at once
            note = "No microphone"
        elif now - self.listen_since > 3.0:
            if not fresh:
                note = "Mic sends nothing"
            elif max(v for _, v in self._peak) < 0.00005:
                note = "Mic is silent"
        if note != self.mic_note:
            self.mic_note = note
            self._last_key = None
            if note:
                a.log(f"MIC: {note}. Check Windows Settings > Privacy > Microphone (desktop apps on) and the input device.")

    # ---- text box ----
    def _focus_in(self, e):
        if self.placeholder:
            self.entry.delete(0, "end")
            if not self.premium:
                self.entry.configure(fg="white")
            self.placeholder = False

    def _focus_out(self, e):
        if not self.entry.get().strip():
            self._clear()

    def _clear(self):
        self.entry.delete(0, "end")
        self.entry.insert(0, self.hint)
        if not self.premium:
            self.entry.configure(fg=MUTED)
        self.placeholder = True

    def _typed(self, e=None):
        t = "" if self.placeholder else self.entry.get().strip()
        if not t:
            return
        a = self.app
        self._clear()
        a.root.focus_set()
        if a.running:
            a.voice_next = (a.voice_next + " " + t) if a.voice_next else t
            a.log("A task is running; the typed one goes next.")
            return
        a.task.delete("1.0", "end")
        a.task.insert("1.0", t)
        a.start(listen=False)

    # ---- clicks ----
    def _click(self, e):
        x1, y1, x2, y2 = self.stop_box()
        if x1 - 3 <= e.x <= x2 + 3:
            self.press_stop()
        else:
            self.pop.close()
            self.toggle_listen()          # 0.3.3: tap anywhere on the pill = start / stop listening

    def press_stop(self):
        a = self.app
        if self.cancel_ev is not None:
            self.cancel_ev.set()
        elif a.running:
            a.do_stop()
        else:                                     # nothing running: stop = dismiss (stop listening, put away)
            if a.listener and a.listener.running:
                a.listener.stop()
            a.log("Dismissed (stop button). Tap the pill or press the hotkey to talk again.")
            self.set("paused")
            if getattr(a, "summon_mode", False):
                self.hide()

    def toggle_listen(self):
        a = self.app
        if not a.listener:
            self.flash("Voice off: run install-voice")
            return
        if a.listener.running:
            a.listener.stop()
            a.log("Listening paused.")
            self.set("paused")
        else:
            a.start_listening(quiet=True)
            a.hide_at = time.time() + 8
            self.listen_since = time.time()
            self.set("idle")

    def _menu(self, e):
        self.pop.open()
        return "break"

    def show_window(self):
        r = self.app.root
        r.deiconify()
        r.lift()
        try:
            r.focus_force()
        except tk.TclError:
            pass

    # ---- drawing ----
    def set(self, state, text=""):
        self.state, self.text = state, text
        self._last_key = None
        if state in ("done", "error", "stopped"):
            self.flash_until = time.time() + (3.0 if state == "done" else 5.0)
        self.draw()
        self.draw_chip()

    def flash(self, text):
        self.set("error", text)

    def draw(self):
        if self.premium:
            try:
                self._render_pill()
                return
            except Exception as e:
                self._flat(f"{e.__class__.__name__}: {e}")
        c, k, w, h = self.c, self.k, self.w, self.h
        c.delete("pill")
        capsule(c, 1, 1, w - 1, h - 1, fill=GLASS, outline=GLASS_EDGE, tags="pill")   # fully round ends, like Jarvis
        c.tag_lower("pill")
        ptxt, _b = (self.entry.get(), True) if not self.placeholder else self.pill_text()
        if self.placeholder and len(ptxt) > 18:
            ptxt = ptxt[:17] + "…"
        c.create_text(int(12 * k), h // 2, text=ptxt[-18:], anchor="w", fill="white", font=(FONT, 9), tags="pill")
        # voice meter: 4 dots at rest, moving bars while you speak
        mx, cy = self.meter_x(), h // 2
        lv = mic_level()
        speaking = bool(lv and lv[1] < 0.3 and (lv[2] or lv[0] > 0.01))
        listening = bool(self.app.listener and self.app.listener.running)
        for i in range(4):
            x = mx + int(i * 4.5 * k)
            if speaking:
                amp = min(1.0, (lv[0] if lv else 0) * 25 + 0.25)
                hh = max(3 * k, (4 + ((self.phase * 5 + i * 7) % 9)) * k * amp)
                c.create_line(x, cy - hh / 2, x, cy + hh / 2, fill="white", width=max(2, int(2.4 * k)),
                              capstyle="round", tags="pill")
            else:
                d = 1.2 * k
                col = DOT if listening else GLASS_EDGE
                c.create_oval(x - d, cy - d, x + d, cy + d, fill=col, outline=DOT if not listening else "",
                              tags="pill")
        # round white stop button, dark square
        x1, y1, x2, y2 = self.stop_box()
        c.create_oval(x1, y1, x2, y2, fill="white", outline=STOP_RING, tags="pill")
        s = int(3.5 * k)
        mxs, mys = (x1 + x2) // 2, (y1 + y2) // 2
        c.create_rectangle(mxs - s, mys - s, mxs + s, mys + s, fill=INK if self.app.running else "#55585F",
                           outline="", tags="pill")

    def draw_chip(self):
        st = self.state
        if not self.shown and st not in ("working", "thinking", "starting"):
            st = "idle"
        if st in ("working", "thinking", "starting"):
            text = self.task_name or "Working"
        elif st == "done":
            text = "Done"
        elif st == "stopped":
            text = self.text or "Stopped"
        elif st == "error":
            text = self.text or "Can't do that"
        else:
            self.chip.withdraw()
            if self.premium:
                self._hide_chip_layer()
                self.cblur.hide()
            return
        k = self.k
        text = text if len(text) <= 34 else text[:33] + "…"
        cc = self.cc
        cc.delete("all")
        tid = cc.create_text(int(10 * k), int(11 * k), text=text, anchor="w", fill="white", font=(FONT, 8, "bold"))
        bx = cc.bbox(tid)
        dot = {"done": GREEN, "error": RED}.get(st)
        cw = bx[2] + int(10 * k) + (int(10 * k) if dot else 0)
        ch = int(22 * k)
        cc.delete("all")
        cc.configure(width=cw, height=ch)
        if self.premium:
            cw = int(_g.font(int(10.5 * k * _g.SS), "semibold").getlength(text) / _g.SS + 22 * k + (10 * k if dot else 0))
            cc.configure(width=cw, height=ch)
            px, py = self._chip_pos(cw, ch)
            self.chip.geometry(f"{cw}x{ch}+{px}+{py}")
            self.chip.deiconify()
            self.cblur.place(px, py, cw, ch, k)
            self.chip.update_idletasks()
            self._render_chip(text, {"#3DB46D": (61, 180, 109), "#D94A5C": (217, 74, 92)}.get(dot), cw, ch, px, py)
            _g.stack(self.hcl, self.cblur, self.hc)
            return
        round_rect(cc, 1, 1, cw - 1, ch - 1, ch // 2, fill=CHIP, outline=CHIP_EDGE)
        tx = int(10 * k)
        if dot:
            cc.create_oval(tx, ch // 2 - 3 * k, tx + 6 * k, ch // 2 + 3 * k, fill=dot, outline="")
            tx += int(10 * k)
        cc.create_text(tx, ch // 2, text=text, anchor="w", fill="white", font=(FONT, 8, "bold"))
        px, py = self._chip_pos(cw, ch)
        self.chip.geometry(f"{cw}x{ch}+{px}+{py}")
        self.chip.deiconify()

    def _chip_pos(self, cw, ch):
        """0.3.5 (Joel 17 Dec 2026): the chip was centred under the pill wherever the pill was, so near a screen
        edge it was cut off, and at the bottom it sat on the taskbar. It now stays on screen and goes above the pill
        when there is no room below."""
        k = self.k
        wl, wtop, wr, wb = work_area(self.app.root)
        pad = int(4 * k)
        px = max(wl + pad, min(self.x + (self.w - cw) // 2, wr - cw - pad))
        py = self.y + self.h + int(6 * k)
        self.chip_above = py + ch + pad > wb
        if self.chip_above:
            py = self.y - int(6 * k) - ch
        return px, py

    def tick(self):
        try:
            if self.state in ("done", "error", "stopped") and time.time() > self.flash_until:
                a = self.app
                self.set("idle" if not a.listener or a.listener.running else "paused")
            self.phase += 1
            self.check_mic()
            if self.phase % 8 == 1:
                self.own_hwnds()          # refresh the copy the listener thread reads
            if not self.shown and self.phase % 4 == 0 and self.b.winfo_rootx() > -3000:
                self.b.geometry(f"{self.w}x{self.h}+-4000+-4000")     # 0.3.5: a hidden pill is really off the screen
                self.b.update_idletasks()
            if self.shown:
                self.draw()
                # 0.3.2 steadier glass: re-stack the ~15 glass windows once every ~2 s, not 16 times a second
                # (each re-stack made Windows repaint the blur, which looked like shaking)
                if self.premium and self.phase % 32 == 0:
                    self._raise_layer()
        except tk.TclError:
            return
        self.app.root.after(60, self.tick)

    # ---- 0.3.2: the hotkey pops the pill up; it goes away again when idle ----
    def own_hwnds(self):
        """0.3.3: off the Tk thread (the listener's instant-command check) this returns the copy the Tk thread
        made, never touching Tk from another thread (0.3.2 did, and voice went deaf on Joel's laptop)."""
        if threading.current_thread() is not threading.main_thread():
            return set(getattr(self, "_own_cache", set()))
        hs = self._own_hwnds()
        self._own_cache = hs
        return hs

    def _own_hwnds(self):
        hs = set()
        for w in (self.app.root, self.b, self.chip):
            try:
                hs.add(_hwnd(w))
                hs.add(w.winfo_id())
            except Exception:
                pass
        for name in ("hl", "hcl", "hb", "hc"):
            if getattr(self, name, None):
                hs.add(getattr(self, name))
        for name in ("blur", "cblur"):
            try:
                hs.update(getattr(self, name).handles())
            except Exception:
                pass
        return hs

    def entry_active(self):
        return not self.placeholder

    def set_hint(self, text):
        self.hint = text
        if self.placeholder:
            self.entry.delete(0, "end")
            self.entry.insert(0, text)
        self._last_key = None
        self.draw()

    def hide(self):
        self.pop.close()
        if not self.shown:
            return
        self.shown = False
        self.b.geometry(f"{self.w}x{self.h}+-4000+-4000")     # moved off screen, never withdrawn (keeps focus rules)
        # 0.3.5 (Joel 17 Dec 2026): put away with the pill's own stop button, the move was lost (it was asked for in
        # the middle of the click), so an invisible patch stayed where the pill had been and swallowed clicks there.
        # The move is now done at once, and tick() checks it again.
        try:
            self.b.update_idletasks()
        except tk.TclError:
            pass
        if self.premium:
            try:
                self.blur.hide()
                _g.push(self.hl, _g.Image.new("RGBA", (1, 1), (0, 0, 0, 0)), -50, -50)
            except Exception:
                pass
        self.chip.withdraw()
        if self.premium:
            self._hide_chip_layer()
            self.cblur.hide()

    def show(self):
        if self.shown:
            return
        self.shown = True
        self.place()
        self.b.update_idletasks()
        if self.premium:
            try:
                self.blur.key = None
                self.blur.place(self.x, self.y, self.w, self.h, self.k)
            except Exception as e:
                self._flat(e.__class__.__name__)
        self._last_key = None
        self.draw()
        self.draw_chip()
        if self.premium:
            self._raise_layer()

    # ---- hooks jarvis.py calls (on the Tk thread unless said) ----
    def set_task_text(self, text):
        self.app.task.delete("1.0", "end")
        self.app.task.insert("1.0", text)

    def draw_mic(self, on, disabled=False):
        pass

    def on_voice(self, st):
        self.transcribing = st == "thinking"
        if st == "listening" and not self.listen_since:
            self.listen_since = time.time()
        if st == "off":
            self.listen_since = 0.0
        self._last_key = None
        if self.app.running or self.cancel_ev is not None:
            return
        if st == "off":
            self.set("paused")
        elif st in ("listening", "thinking") and self.state == "paused":
            self.set("idle")

    def on_countdown(self, n, total):
        self.set("starting", f"Starting in {n} s: tap stop to cancel")

    def on_run(self, on):
        """Like 0.2: the settings window (if open) gets out of Claude's way during a live run, and comes back after.
        (slot-0, 16 Dec: with it left on top, clicks/typing landed on it and the sign-in/payment guards read its title.)"""
        r = self.app.root
        if on:
            self.win_was_open = bool(r.winfo_viewable())
            r.withdraw()
            self.show()                 # 0.3.2: a running task always shows the pill (stop button in reach)
            self.set("working")
        elif getattr(self, "win_was_open", False):
            r.deiconify()

    def voice_countdown(self, secs):
        """Listener thread. Jarvis 0.3.1 starts at once (secs=0); stop/mouse/Esc-Esc stop it instead."""
        if not secs:
            return False
        ev = threading.Event()
        self.cancel_ev = ev
        try:
            self.app.root.after(0, lambda: self.set("starting", "Starting: tap stop to cancel"))
            hit = ev.wait(secs)
        finally:
            self.cancel_ev = None
        if hit:
            self.app.root.after(0, lambda: self.set("stopped", "Cancelled"))
        return hit

    def on_log(self, text):
        m = re.match(r"TASK \((DRY RUN|LIVE), [^)]*\): (.*)", text)
        if m:
            name = m.group(2).split("\n")[0].strip()
            self.task_name = name[:1].upper() + name[1:]
            self.set("thinking")
        elif text.startswith("Claude: "):
            if self.state != "working":
                self.set("working")
        elif text.startswith("Stopped: you "):
            self.text = text[9:]
        elif text.startswith("RESULT: "):
            kind = text[8:].split(" - ")[0].lower()
            msg = text.split(" - ", 1)[-1]
            if kind == "done":
                self.set("done")
            elif kind in ("stopped", "cancelled"):
                self.set("stopped", msg[:34] if msg.startswith("Stopped") else "Stopped")
            else:
                self.set("error", short_error(msg))


# ---- 0.3.3 settings window look (Joel 17 Dec 2026: "you didn't change the look or style of the settings. It still
# looks just as clunky and fidgety"). Same controls and names (tests drive them), dark and calm, like the pill. ----
S_BG, S_CARD, S_FIELD, S_LINE, S_TXT, S_SUB, S_ACC = "#151518", "#1E1E23", "#26262C", "#34343B", "#F2F2F5", "#9B9CA6", "#FFFFFF"


def style_settings(app):
    from tkinter import ttk
    r = app.root
    r.configure(bg=S_BG)
    r.geometry("560x540")
    r.minsize(480, 420)
    app._settings_fit = lambda: fit_settings(r)
    st = ttk.Style(r)
    try:
        st.theme_use("clam")
    except tk.TclError:
        pass
    base = (FONT, 10)
    st.configure(".", background=S_BG, foreground=S_TXT, font=base, bordercolor=S_LINE, lightcolor=S_BG,
                 darkcolor=S_BG, troughcolor=S_FIELD, focuscolor=S_BG)
    st.configure("TFrame", background=S_BG)
    st.configure("TLabel", background=S_BG, foreground=S_TXT, font=base)
    st.configure("Sub.TLabel", background=S_BG, foreground=S_SUB, font=(FONT, 9))
    st.configure("Head.TLabel", background=S_BG, foreground=S_TXT, font=(FONT, 15, "bold"))
    st.configure("TCheckbutton", background=S_BG, foreground=S_TXT, font=base, indicatorbackground=S_FIELD,
                 indicatorforeground=S_ACC, indicatormargin=(0, 0, 8, 0), padding=(0, 4))
    st.map("TCheckbutton", background=[("active", S_BG)], indicatorbackground=[("selected", "#3A7BFF"), ("active", S_LINE)])
    st.configure("TButton", background=S_FIELD, foreground=S_TXT, font=(FONT, 9), padding=(12, 5), borderwidth=0,
                 relief="flat")
    st.map("TButton", background=[("pressed", S_LINE), ("active", "#2E2E35")])
    st.configure("TCombobox", fieldbackground=S_FIELD, background=S_FIELD, foreground=S_TXT, arrowcolor=S_SUB,
                 borderwidth=0, padding=4, selectbackground=S_FIELD, selectforeground=S_TXT)
    st.map("TCombobox", fieldbackground=[("readonly", S_FIELD)], foreground=[("readonly", S_TXT)])
    st.configure("TSpinbox", fieldbackground=S_FIELD, background=S_FIELD, foreground=S_TXT, arrowcolor=S_SUB,
                 borderwidth=0, padding=4)
    r.option_add("*TCombobox*Listbox.background", S_FIELD)
    r.option_add("*TCombobox*Listbox.foreground", S_TXT)
    r.option_add("*TCombobox*Listbox.selectBackground", "#3A7BFF")

    def walk(w):
        for c in w.winfo_children():
            yield c
            yield from walk(c)

    for w in list(walk(r)):
        cls = w.winfo_class()
        try:
            if cls == "TFrame":
                w.configure(padding=(18, 10, 18, 4) if w.master is r else (0, 6, 0, 0))
            elif cls == "TLabel" and str(w.cget("text")) == "What should I do?":
                w.configure(text="Talk to the pill (Ctrl+Space or tap it). Or type a task here:", style="Sub.TLabel")
            elif cls == "TLabel" and str(w.cget("text")).strip().endswith(":"):
                w.configure(style="Sub.TLabel")
            elif cls == "Text" and w is not getattr(app, "logbox", None):
                w.configure(bg=S_FIELD, fg=S_TXT, insertbackground=S_TXT, relief="flat", bd=0, padx=10, pady=8,
                            highlightthickness=1, highlightbackground=S_LINE, highlightcolor="#4A4A55",
                            selectbackground="#3A7BFF", font=(FONT, 11), height=3)
            elif cls == "Button":
                t = str(w.cget("text"))
                bg, fg = (S_ACC, "#111114") if "Run" in t else ("#C8414F", "white") if "STOP" in t else (S_FIELD, S_TXT)
                w.configure(bg=bg, fg=fg, activebackground=bg, activeforeground=fg, relief="flat", bd=0,
                            highlightthickness=0, padx=14, pady=7, font=(FONT, 10, "bold" if bg != S_FIELD else "normal"),
                            cursor="hand2")
        except tk.TclError:
            pass
    try:
        lb = app.logbox
        lb.configure(bg="#0F0F12", fg="#A6A8B2", insertbackground=S_TXT, relief="flat", bd=0, padx=10, pady=8,
                     highlightthickness=1, highlightbackground=S_LINE, font=("Consolas", 9))
        lb.pack_configure(padx=18, pady=(6, 16))
        lb.vbar.configure(bg=S_BG, troughcolor=S_BG, relief="flat", bd=0, width=10, activebackground=S_LINE)
    except Exception:
        pass
    for w in walk(r):
        if w.winfo_class() == "TLabel" and str(w.cget("textvariable")) == str(app.status):
            try:
                w.configure(style="Sub.TLabel", padding=(18, 4))
            except tk.TclError:
                pass
    _dwm_round(r)
    fit_settings(r)


def fit_settings(r):
    """0.3.5 (Joel 17 Dec 2026): the Settings window was a fixed 560x540 pixels. On a laptop at 125-200% display
    scale the text is bigger, so the buttons and Max steps ran off the right edge. The window is now sized to hold
    everything at any scale, never bigger than the screen, and opens in the middle of the screen."""
    try:
        k = _scale(r)
        r.update_idletasks()
        sw, sh = r.winfo_screenwidth(), r.winfo_screenheight()
        w = min(max(int(560 * k), r.winfo_reqwidth() + int(8 * k)), sw - int(40 * k))
        h = min(max(int(540 * k), r.winfo_reqheight()), sh - int(110 * k))
        r.minsize(min(w, max(int(480 * k), r.winfo_reqwidth())), min(h, int(420 * k)))
        r.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 3)}")
    except Exception:
        pass


OWNER_FILE = "owner.json"


def claim_owner(home, log=print):
    """0.3.6: the newest Jarvis to start owns the laptop. It writes its pid to %APPDATA%\\VantageJarvis\\owner.json;
    every Jarvis checks that file every 2 s and closes itself when another live copy has claimed it. This works even
    where one copy cannot end another (a copy running as administrator, or one started from another folder)."""
    try:
        os.makedirs(home, exist_ok=True)
        tmp = os.path.join(home, OWNER_FILE + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"pid": os.getpid(), "started": time.time()}, f)
        os.replace(tmp, os.path.join(home, OWNER_FILE))
        return True
    except Exception as e:
        log(f"(could not record this Jarvis as the running copy: {e})")
        return False


def owner_pid(home):
    try:
        return int(json.load(open(os.path.join(home, OWNER_FILE), encoding="utf-8")).get("pid") or 0)
    except Exception:
        return 0


def _alive(pid):
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    k32 = ctypes.windll.kernel32
    k32.OpenProcess.restype = ctypes.c_void_p
    h = k32.OpenProcess(0x1000, False, pid)
    if not h:
        return False
    try:
        code = ctypes.c_ulong(0)
        k32.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code))
        return code.value == 259          # STILL_ACTIVE
    finally:
        k32.CloseHandle(ctypes.c_void_p(h))


def superseded(home, me=None):
    """True when another live Jarvis has claimed the laptop after this one."""
    me = me or os.getpid()
    p = owner_pid(home)
    return bool(p) and p != me and _alive(p)

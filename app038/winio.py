"""Windows screen, mouse and keyboard through ctypes (SendInput). No extra packages.

All coordinates here are REAL screen pixels on the primary monitor.
"""
import ctypes
import ctypes.wintypes as wt
import time

_MARK = 0x4A415256   # "JARV": override.py ignores input carrying this (Jarvis's own)


def _busy(s=0.25):
    try:
        import override
        override.state["busy_until"] = time.time() + s
    except Exception:
        pass

user32 = ctypes.WinDLL("user32", use_last_error=True)

# Physical pixels, so mss screenshots and cursor positions agree on scaled (125%/150%) displays.
def set_dpi_aware():
    try:
        ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass

ULONG_PTR = ctypes.c_size_t
INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x0002, 0x0004
MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0002, 0x0004
MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP = 0x0008, 0x0010
MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP = 0x0020, 0x0040
MOUSEEVENTF_WHEEL, MOUSEEVENTF_HWHEEL = 0x0800, 0x1000


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD),
                ("dwFlags", wt.DWORD), ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD)]


class _U(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _U)]


def _send(*inputs):
    _busy()
    arr = (INPUT * len(inputs))(*inputs)
    n = user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))
    if n != len(inputs):
        raise OSError(f"SendInput sent {n} of {len(inputs)} (blocked by a higher-privilege window?)")


def _mouse(flags, data=0):
    i = INPUT(type=INPUT_MOUSE)
    i.u.mi = MOUSEINPUT(0, 0, data & 0xFFFFFFFF, flags, 0, _MARK)
    return i


def _key(vk=0, scan=0, flags=0):
    i = INPUT(type=INPUT_KEYBOARD)
    i.u.ki = KEYBDINPUT(vk, scan, flags, 0, _MARK)
    return i


# xdotool-style key names (what Claude sends) -> Windows virtual-key codes
VK = {
    "return": 0x0D, "enter": 0x0D, "kp_enter": 0x0D, "tab": 0x09, "escape": 0x1B, "esc": 0x1B,
    "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D, "space": 0x20,
    "home": 0x24, "end": 0x23, "page_up": 0x21, "prior": 0x21, "pageup": 0x21,
    "page_down": 0x22, "next": 0x22, "pagedown": 0x22,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "shift": 0x10, "shift_l": 0xA0, "shift_r": 0xA1,
    "ctrl": 0x11, "control": 0x11, "control_l": 0xA2, "control_r": 0xA3,
    "alt": 0x12, "alt_l": 0xA4, "alt_r": 0xA5,
    "super": 0x5B, "super_l": 0x5B, "super_r": 0x5C, "win": 0x5B, "meta": 0x5B, "cmd": 0x5B,
    "menu": 0x5D, "caps_lock": 0x14, "print": 0x2C, "printscreen": 0x2C,
    "minus": 0xBD, "equal": 0xBB, "plus": 0xBB, "comma": 0xBC, "period": 0xBE,
    "slash": 0xBF, "backslash": 0xDC, "semicolon": 0xBA, "apostrophe": 0xDE,
    "bracketleft": 0xDB, "bracketright": 0xDD, "grave": 0xC0,
    "volumemute": 0xAD, "volumedown": 0xAE, "volumeup": 0xAF,
}
for _i in range(1, 25):
    VK[f"f{_i}"] = 0x6F + _i
EXTENDED = {0xAD, 0xAE, 0xAF, 0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B, 0x5C, 0x5D, 0xA3, 0xA5}


def vk_for(name):
    n = name.strip().lower()
    if n in VK:
        return VK[n]
    if len(n) == 1:
        r = user32.VkKeyScanW(ord(n))
        if r != -1:
            return r & 0xFF
    raise ValueError(f"unknown key name: {name}")


def press_combo(combo, repeat=1, stop=None):
    vks = [vk_for(p) for p in combo.split("+") if p.strip()]
    for _ in range(max(1, int(repeat))):
        if stop and stop.is_set():
            return
        downs = [_key(v, 0, 1 if v in EXTENDED else 0) for v in vks]
        ups = [_key(v, 0, KEYEVENTF_KEYUP | (1 if v in EXTENDED else 0)) for v in reversed(vks)]
        _send(*downs)
        time.sleep(0.02)
        _send(*ups)
        time.sleep(0.03)


def hold_keys(combo, seconds, stop=None):
    vks = [vk_for(p) for p in combo.split("+") if p.strip()]
    _send(*[_key(v) for v in vks])
    try:
        end = time.time() + min(float(seconds), 300)
        while time.time() < end and not (stop and stop.is_set()):
            time.sleep(0.05)
    finally:
        _send(*[_key(v, 0, KEYEVENTF_KEYUP) for v in reversed(vks)])


def type_text(text, stop=None):
    for ch in text:
        if stop and stop.is_set():
            return
        if ch == "\n":
            press_combo("Return")
            continue
        for unit in _utf16_units(ch):
            _send(_key(0, unit, KEYEVENTF_UNICODE), _key(0, unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
        time.sleep(0.008)


def _utf16_units(ch):
    b = ch.encode("utf-16-le")
    return [int.from_bytes(b[i:i + 2], "little") for i in range(0, len(b), 2)]


def move(x, y):
    _busy()
    if not user32.SetCursorPos(int(x), int(y)):
        raise OSError("SetCursorPos failed")
    time.sleep(0.03)


def cursor():
    p = wt.POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


BUTTONS = {"left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
           "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
           "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP)}


def click(button="left", count=1, mods=None):
    down, up = BUTTONS[button]
    held = [vk_for(m) for m in (mods or [])]
    if held:
        _send(*[_key(v) for v in held])
    try:
        for _ in range(count):
            _send(_mouse(down), _mouse(up))
            time.sleep(0.05)
    finally:
        if held:
            _send(*[_key(v, 0, KEYEVENTF_KEYUP) for v in reversed(held)])


def mouse_down():
    _send(_mouse(MOUSEEVENTF_LEFTDOWN))


def mouse_up():
    _send(_mouse(MOUSEEVENTF_LEFTUP))


def scroll(direction, amount, mods=None):
    held = [vk_for(m) for m in (mods or [])]
    if held:
        _send(*[_key(v) for v in held])
    try:
        for _ in range(max(1, int(amount))):
            if direction in ("up", "down"):
                _send(_mouse(MOUSEEVENTF_WHEEL, 120 if direction == "up" else -120))
            else:
                _send(_mouse(MOUSEEVENTF_HWHEEL, 120 if direction == "right" else -120))
            time.sleep(0.03)
    finally:
        if held:
            _send(*[_key(v, 0, KEYEVENTF_KEYUP) for v in reversed(held)])


# ---- what is in front of the user (for the safety guard) ----
GWL_STYLE = -16
ES_PASSWORD = 0x0020


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("flags", wt.DWORD), ("hwndActive", wt.HWND),
                ("hwndFocus", wt.HWND), ("hwndCapture", wt.HWND), ("hwndMenuOwner", wt.HWND),
                ("hwndMoveSize", wt.HWND), ("hwndCaret", wt.HWND), ("rcCaret", wt.RECT)]


def window_title(h):
    try:
        if not h or not user32.IsWindow(h):
            return ""
        n = user32.GetWindowTextLengthW(h)
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(h, buf, n + 1)
        return buf.value
    except Exception:
        return ""


def foreground_title():
    h = user32.GetForegroundWindow()
    n = user32.GetWindowTextLengthW(h)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(h, buf, n + 1)
    return buf.value


def focus_is_password_box():
    """True when the focused classic Windows edit box is a password box (ES_PASSWORD).
    Browsers draw their own fields, so this only catches desktop-app password boxes;
    the title check and the model's own instructions cover web pages."""
    info = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
    if not user32.GetGUIThreadInfo(0, ctypes.byref(info)) or not info.hwndFocus:
        return False
    get = getattr(user32, "GetWindowLongPtrW", None) or user32.GetWindowLongW
    get.restype = ctypes.c_ssize_t
    style = get(info.hwndFocus, GWL_STYLE)
    return bool(style & ES_PASSWORD)


# ---- Stop hotkey (Ctrl+Alt+Q), works even when our window is not in front ----
MOD_ALT, MOD_CONTROL, MOD_NOREPEAT = 0x1, 0x2, 0x4000
WM_HOTKEY = 0x0312


SUMMON_KEYS = [(MOD_CONTROL, 0x20, "Ctrl+Space"), (MOD_CONTROL | MOD_ALT, 0x20, "Ctrl+Alt+Space"),
               (MOD_CONTROL | MOD_ALT, 0x4A, "Ctrl+Alt+J")]
SUMMON_NAME = ""


def hotkey_loop(stop_event, on_stop, on_summon=None):
    """Hotkey 1 = Ctrl+Alt+Q (stop everything). Hotkey 2 (0.3.2, Joel 17 Dec 2026) = summon: pops the pill up and
    starts listening. Ctrl+Space first; if another app owns it, Ctrl+Alt+Space, then Ctrl+Alt+J.
    (Not Ctrl+Tab: a global Ctrl+Tab would stop Chrome switching tabs, and Jarvis's own 'next tab'.)"""
    global SUMMON_NAME
    if not user32.RegisterHotKey(None, 1, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, 0x51):  # Q
        on_stop("hotkey-unavailable")
    if on_summon:
        for i, (mods, vk, name) in enumerate(SUMMON_KEYS):
            if user32.RegisterHotKey(None, 2, mods | MOD_NOREPEAT, vk):
                SUMMON_NAME = name
                on_summon("registered:" + name)
                break
        else:
            on_summon("unavailable")
    msg = wt.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
        if msg.message == WM_HOTKEY:
            if msg.wParam == 2 and on_summon:
                on_summon("summon")
            elif msg.wParam == 1:
                stop_event.set()
                on_stop("hotkey")


def foreground_hwnd():
    try:
        return user32.GetForegroundWindow() or 0
    except Exception:
        return 0


def alt_tap():
    """0.3.5 (Joel 17 Dec 2026): a bare Alt tap (used to win the right to bring a window forward) also switched on
    the menu bar of the app in front, so the next typed letters opened menus instead of being typed (test: 'type
    hello' opened Notepad's Help > About). Pressing an unused key while Alt is down stops Windows treating it as a
    menu key; the right to change the front window is still earned."""
    _send(_key(0x12))
    _send(_key(0xE8), _key(0xE8, 0, KEYEVENTF_KEYUP))
    _send(_key(0x12, 0, KEYEVENTF_KEYUP))
    time.sleep(0.03)


def refocus(hwnd):
    """Give the keyboard back to the window Joel was in (instant commands must go to it, never to Jarvis)."""
    if not hwnd:
        return
    try:
        if user32.GetForegroundWindow() != hwnd and user32.IsWindow(hwnd):
            user32.SetForegroundWindow(hwnd)
            time.sleep(0.03)
            if user32.GetForegroundWindow() != hwnd:      # Windows refused: our own Alt press earns the right
                alt_tap()
                user32.SetForegroundWindow(hwnd)
                time.sleep(0.05)
    except Exception:
        pass


def take_foreground(hwnd):
    """For tasks that arrive over the team link: Jarvis is not the foreground app then, so Windows would open
    launched apps BEHIND other windows. A synthetic Alt press counts as our input, which lets us (and the apps we
    launch) come to the front."""
    try:
        alt_tap()
        # 0.3.5 (Joel 17 Dec 2026): only when the Settings window is already open. Restoring it while it was
        # closed made the hidden Settings window pop up on a spoken task.
        if user32.IsWindowVisible(hwnd):
            user32.ShowWindow(hwnd, 9)
            user32.SetForegroundWindow(hwnd)
    except Exception:
        pass

"""Jarvis 0.3.1 premium glass (Joel 16 Dec 2026 11:41pm: "make Jarvis look identical to Jarvis and as premium").

Each glass shape (the pill, the chip) is two windows:
  base  - a plain Tk window, cut to a capsule (SetWindowRgn), with Windows' own acrylic blur behind it
          (SetWindowCompositionAttribute ACCENT_ENABLE_ACRYLICBLURBEHIND, Win10 1803+ and Win11; falls back to
          ACCENT_ENABLE_BLURBEHIND, then to a solid tint). It takes the clicks and holds the hidden text box.
          Painted black: under the accent, GDI black is fully see-through, so only the blur shows.
  layer - a click-through per-pixel-alpha window on top (UpdateLayeredWindow), drawn with Pillow at 2x and
          scaled down: soft drop shadow, glass tint, bright top rim, text, meter, stop button. Anti-aliased ends.
Both are hidden from screen capture like the old pill. Everything fails safe: no Pillow / no accent = solid pill.
"""
import ctypes
import os
import sys

try:
    from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont
except Exception:      # never stop the app over looks
    Image = None

NT = os.name == "nt"
SS = 2                 # supersample factor

if NT:
    from ctypes import wintypes as wt
    u32, g32, dwm = ctypes.windll.user32, ctypes.windll.gdi32, ctypes.windll.dwmapi
    for f, res, args in [
        (u32.GetDC, ctypes.c_void_p, [ctypes.c_void_p]),
        (u32.ReleaseDC, ctypes.c_int, [ctypes.c_void_p, ctypes.c_void_p]),
        (g32.CreateCompatibleDC, ctypes.c_void_p, [ctypes.c_void_p]),
        (g32.DeleteDC, ctypes.c_int, [ctypes.c_void_p]),
        (g32.SelectObject, ctypes.c_void_p, [ctypes.c_void_p, ctypes.c_void_p]),
        (g32.DeleteObject, ctypes.c_int, [ctypes.c_void_p]),
        (g32.CreateDIBSection, ctypes.c_void_p, [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint,
                                                 ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p, ctypes.c_uint]),
        (g32.CreateRoundRectRgn, ctypes.c_void_p, [ctypes.c_int] * 6),
        (u32.SetWindowRgn, ctypes.c_int, [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]),
        (u32.GetWindowLongW, ctypes.c_long, [ctypes.c_void_p, ctypes.c_int]),
        (u32.SetWindowLongW, ctypes.c_long, [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]),
        (u32.SetWindowPos, ctypes.c_int, [ctypes.c_void_p, ctypes.c_void_p] + [ctypes.c_int] * 4 + [ctypes.c_uint]),
        (u32.SetWindowDisplayAffinity, ctypes.c_int, [ctypes.c_void_p, ctypes.c_uint]),
    ]:
        f.restype, f.argtypes = res, args

    class _BMIH(ctypes.Structure):
        _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG), ("biPlanes", wt.WORD),
                    ("biBitCount", wt.WORD), ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                    ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD),
                    ("biClrImportant", wt.DWORD)]

    class _BLEND(ctypes.Structure):
        _fields_ = [("op", ctypes.c_ubyte), ("flags", ctypes.c_ubyte), ("alpha", ctypes.c_ubyte),
                    ("fmt", ctypes.c_ubyte)]

    class _ACCENT(ctypes.Structure):
        _fields_ = [("state", ctypes.c_int), ("flags", ctypes.c_int), ("color", ctypes.c_uint),
                    ("anim", ctypes.c_int)]

    class _WCAD(ctypes.Structure):
        _fields_ = [("attr", ctypes.c_int), ("data", ctypes.c_void_p), ("size", ctypes.c_size_t)]


def hwnd_of(w):
    w.update_idletasks()
    try:
        return int(w.wm_frame(), 16)
    except Exception:
        return w.winfo_id()


def ex_style(h, add):
    GWL_EXSTYLE = -20
    u32.SetWindowLongW(h, GWL_EXSTYLE, u32.GetWindowLongW(h, GWL_EXSTYLE) | add)
    try:   # 0.3.4: make Windows re-read the style, or Task View keeps listing the window
        u32.SetWindowPos(ctypes.c_void_p(h), None, 0, 0, 0, 0, 0x1 | 0x2 | 0x4 | 0x10 | 0x20)
    except Exception:
        pass


def transparency_on():
    """Windows' 'Transparency effects' switch (Settings > Personalisation > Colours). When it is off, or on a VM
    without it, DWM paints the accent as an opaque square instead of blurring, so we use the solid capsule."""
    if os.environ.get("JARVIS_GLASS") == "tint":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            if not winreg.QueryValueEx(key, "EnableTransparency")[0]:
                return False
    except Exception:
        pass
    try:   # Battery saver also turns blur off
        class SPS(ctypes.Structure):
            _fields_ = [("ac", ctypes.c_ubyte), ("bf", ctypes.c_ubyte), ("bl", ctypes.c_ubyte),
                        ("saver", ctypes.c_ubyte), ("lt", ctypes.c_ulong), ("flt", ctypes.c_ulong)]
        sp = SPS()
        if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(sp)) and sp.saver == 1:
            return False
    except Exception:
        pass
    try:   # remote / basic-display sessions (CI VMs, RDP) can't blur
        if u32.GetSystemMetrics(0x1000):     # SM_REMOTESESSION
            return False
    except Exception:
        pass
    return True


def acrylic(h):
    """Windows' own blur behind the window. Returns 'acrylic', 'blur' or '' (none: caller paints a solid tint)."""
    if not NT or not transparency_on():
        return ""
    try:
        # Win11: let our capsule region decide the shape, no 1 px system border
        dwm.DwmSetWindowAttribute(ctypes.c_void_p(h), 33, ctypes.byref(ctypes.c_int(2)), 4)   # Win11 rounded, anti-aliased corners
        dwm.DwmSetWindowAttribute(ctypes.c_void_p(h), 34, ctypes.byref(ctypes.c_uint(0xFFFFFFFE)), 4)  # no border
    except Exception:
        pass
    try:
        swca = u32.SetWindowCompositionAttribute
    except AttributeError:
        return ""
    for state, name in ((4, "acrylic"), (3, "blur")):
        ac = _ACCENT(state, 0, 0x01786F6B, 0)      # glass grey, alpha 1 (must be >0); the layer does the real tint
        d = _WCAD(19, ctypes.cast(ctypes.pointer(ac), ctypes.c_void_p), ctypes.sizeof(ac))
        if swca(ctypes.c_void_p(h), ctypes.byref(d)):
            return name
    return ""


def capsule_region(h, w, ht):
    if NT:
        u32.SetWindowRgn(h, g32.CreateRoundRectRgn(0, 0, w + 1, ht + 1, ht, ht), 1)


def keep_above(top, below):
    """Put `top` straight above `below` in the topmost band, without activating either."""
    if NT:
        HWND_TOPMOST = ctypes.c_void_p(-1)
        u32.SetWindowPos(below, HWND_TOPMOST, 0, 0, 0, 0, 0x0013)
        u32.SetWindowPos(top, HWND_TOPMOST, 0, 0, 0, 0, 0x0013)


def push(h, img, x, y):
    """Show a Pillow RGBA image as the window's per-pixel-alpha content at screen x,y."""
    w, ht = img.size
    data = img.convert("RGBa").tobytes("raw", "BGRa")      # premultiplied, as UpdateLayeredWindow wants
    sdc = u32.GetDC(None)
    mdc = g32.CreateCompatibleDC(sdc)
    bmi = _BMIH(ctypes.sizeof(_BMIH), w, -ht, 1, 32, 0, 0, 0, 0, 0, 0)
    bits = ctypes.c_void_p()
    hbmp = g32.CreateDIBSection(mdc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
    ok = 0
    if hbmp and bits:
        ctypes.memmove(bits, data, len(data))
        old = g32.SelectObject(mdc, hbmp)
        ok = u32.UpdateLayeredWindow(ctypes.c_void_p(h), ctypes.c_void_p(sdc), ctypes.byref(wt.POINT(x, y)),
                                     ctypes.byref(wt.SIZE(w, ht)), ctypes.c_void_p(mdc),
                                     ctypes.byref(wt.POINT(0, 0)), 0, ctypes.byref(_BLEND(0, 0, 255, 1)), 2)
        g32.SelectObject(mdc, old)
        g32.DeleteObject(hbmp)
    g32.DeleteDC(mdc)
    u32.ReleaseDC(None, sdc)
    return bool(ok)


_fonts = {}


def font(px, weight="regular"):
    """Segoe UI Variable (Win11) or Segoe UI (Win10); px is the pixel size at 2x."""
    key = (px, weight)
    if key not in _fonts:
        fdir = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
        names = {"regular": ["segoeui.ttf"], "semibold": ["seguisb.ttf", "segoeui.ttf"]}[weight]
        f = None
        for n in names:
            try:
                f = ImageFont.truetype(os.path.join(fdir, n), px)
                break
            except Exception:
                continue
        if f is None:
            try:
                f = ImageFont.load_default(px)
            except Exception:
                f = ImageFont.load_default()
        _fonts[key] = f
    return _fonts[key]


def _mask(w, h, x1, y1, x2, y2, r):
    """Anti-aliased rounded-rect mask, w x h, drawn at 4x and scaled down."""
    q = 4
    m = Image.new("L", (w * q, h * q), 0)
    ImageDraw.Draw(m).rounded_rectangle((x1 * q, y1 * q, x2 * q - 1, y2 * q - 1), radius=r * q, fill=255)
    return m.resize((w, h), Image.LANCZOS)


def glass_base(w, h, k, margin, tint, rim_top, rim_bottom, shadow=70):
    """Shadow + glass tint + rim for a capsule of w x h placed at (margin, margin). Cached by the caller."""
    W, H = w + 2 * margin, h + 2 * margin
    r = h / 2
    inside = _mask(W, H, margin, margin, margin + w, margin + h, r)
    # soft drop shadow / glow, only outside the glass so the blur stays clean
    sh = Image.new("L", (W, H), 0)
    ImageDraw.Draw(sh).rounded_rectangle((margin, margin + 2 * k, margin + w, margin + h + 2 * k), radius=r,
                                         fill=shadow)
    sh = sh.filter(ImageFilter.GaussianBlur(5 * k))
    sh = Image.composite(Image.new("L", (W, H), 0), sh, inside)
    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    out.putalpha(sh)
    # glass tint: a vertical gradient, a touch lighter at the top like light from above
    t = Image.new("RGBA", (W, H), tint[:3] + (0,))
    grad = Image.linear_gradient("L").resize((W, H)).point(lambda v: int(tint[3] * (1.12 - 0.24 * v / 255)))
    t.putalpha(Image.composite(grad, Image.new("L", (W, H), 0), inside))
    out = Image.alpha_composite(out, t)
    # rim: 1 px light edge, brighter along the top, anti-aliased (this also hides the region's stair steps)
    inner = _mask(W, H, margin + k, margin + k, margin + w - k, margin + h - k, r - k)
    ring = Image.composite(Image.new("L", (W, H), 0), inside, inner)
    fade = Image.linear_gradient("L").resize((W, H)).point(
        lambda v: int(rim_top + (rim_bottom - rim_top) * v / 255))
    rim = Image.new("RGBA", (W, H), (255, 255, 255, 0))
    rim.putalpha(ImageChops.multiply(ring, fade))
    return Image.alpha_composite(out, rim)


def outline_ring(w, h, margin, k):
    """A soft 1.5 px glow just outside the glass edge (the 'premium' halo)."""
    W, H = w + 2 * margin, h + 2 * margin
    big = _mask(W, H, margin - 1.5 * k, margin - 1.5 * k, margin + w + 1.5 * k, margin + h + 1.5 * k, h / 2 + 1.5 * k)
    inside = _mask(W, H, margin, margin, margin + w, margin + h, h / 2)
    ring = Image.composite(Image.new("L", (W, H), 0), big, inside).point(lambda v: v * 40 // 255)
    out = Image.new("RGBA", (W, H), (255, 255, 255, 0))
    out.putalpha(ring)
    return out


class Blur:
    """Acrylic blur shaped like a capsule. Windows paints an accent backdrop over the whole window rectangle and
    ignores SetWindowRgn (16 Dec CI run: square corners), so the blur is built from a full-height band plus thin
    strips that step down the round ends, each strip fully inside the capsule. The layer's anti-aliased rim and
    shadow cover the steps. Strips never take clicks or focus: a near-invisible window above them does."""

    def __init__(self, root, title):
        import tkinter as tk
        self.tk, self.root, self.title = tk, root, title
        self.wins, self.mode, self.key = [], None, None

    def _win(self):
        t = self.tk.Toplevel(self.root)
        t.title(self.title)
        try:   # 0.3.4 (Joel 17 Dec 2026): Tk keeps the tool-window flag through its own style rewrites
            t.attributes("-toolwindow", True)
        except self.tk.TclError:
            pass
        t.overrideredirect(True)
        t.attributes("-topmost", True)
        t.configure(bg="#000000")
        h = hwnd_of(t)
        ex_style(h, 0x80 | 0x08000000)       # tool window, never activates
        try:
            u32.SetWindowDisplayAffinity(h, 0 if os.environ.get("JARVIS_OVERLAY_IN_SHOTS") == "1"
                                         or os.environ.get("JARVIS_OVERLAY_IN_SHOTS") == "1" else 0x11)
        except Exception:
            pass
        m = acrylic(h)
        if self.mode is None:
            self.mode = m or "tint"
        if not m:
            t.configure(bg="#6B6F78")
        return t, h

    @staticmethod
    def rects(w, h, step):
        r = h / 2.0
        out = []
        d = 1
        while d < r:
            dw = min(step, int(r) - d)
            if dw <= 0:
                break
            half = int((r * r - (r - d) ** 2) ** 0.5)        # height at the strip's outer edge: stays inside
            if half >= 2:
                out.append((d, int(r - half), dw, 2 * half))
                out.append((w - d - dw, int(r - half), dw, 2 * half))
            d += dw
        out.append((int(r), 0, w - 2 * int(r), h))
        return out

    def place(self, x, y, w, h, k=1.0):
        key = (x, y, w, h)
        if key == self.key:
            return
        self.key = key
        rs = self.rects(w, h, max(2, int(round(2 * k))))
        while len(self.wins) < len(rs):
            self.wins.append(self._win())
        for i, (t, hw) in enumerate(self.wins):
            if i < len(rs):
                rx, ry, rw, rh = rs[i]
                t.geometry(f"{rw}x{rh}+{x + rx}+{y + ry}")
                t.deiconify()
            else:
                t.withdraw()

    def hide(self):
        self.key = None
        for t, _ in self.wins:
            t.withdraw()

    def handles(self):
        return [hw for t, hw in self.wins if t.winfo_viewable()]


def stack(layer, blur, click=None):
    """Z order in the topmost band, top first: click window, layer, blur strips. No activation."""
    if not NT:
        return
    HWND_TOPMOST = ctypes.c_void_p(-1)
    for h in blur.handles():
        u32.SetWindowPos(h, HWND_TOPMOST, 0, 0, 0, 0, 0x0013)
    u32.SetWindowPos(layer, HWND_TOPMOST, 0, 0, 0, 0, 0x0013)
    if click:
        u32.SetWindowPos(click, HWND_TOPMOST, 0, 0, 0, 0, 0x0013)

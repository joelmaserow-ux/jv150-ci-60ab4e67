"""Jarvis 0.3 live screen: a continuous capture stream, so the newest frame is always ready.

Joel 16 Dec 2026: "take a live video of the screen, not screenshots". While Jarvis is active a
background thread watches the screen:
  - DXGI Desktop Duplication (Windows 8+): Windows hands us a new frame only when something on
    screen changed, plus the exact rectangles that changed. Up to `fps` frames a second (30).
  - mss (GDI) stream as the fallback (no GPU path, remote desktop, rotated/HDR screen): grabs at
    `fps` and finds the changed area itself.
Nothing is sent anywhere by this module. Claude still gets ONE picture per decision (it cannot take
video): the newest frame, plus a full-detail crop of what changed since its last look.
Design informed by Freefall's capture loop (MIT, github.com/walidboulanouar/freefall: mss at 4 fps,
thumbnail change gate); no Freefall code copied.
"""
import io
import sys
import threading
import time

THUMB = (160, 90)          # grey thumbnail used for "did it really change" (same rule as 0.3 wait_settled)
CELL_DIFF, CELL_COUNT = 12, 20   # > CELL_COUNT cells moved by > CELL_DIFF = a real change (a caret blink is not)


def _now():
    return time.perf_counter()


def thumb_of(img):
    from PIL import Image
    return img.reduce(4).resize(THUMB, Image.BILINEAR).convert("L")


def thumb_change(a, b, w, h):
    """(significant, rect in screen px or None) from two grey thumbnails (Pillow, ~1 ms)."""
    from PIL import ImageChops
    if a is None:
        return True, (0, 0, w, h)
    moved = ImageChops.difference(a, b).point(lambda v: 255 if v > CELL_DIFF else 0)
    box = moved.getbbox()
    if not box:
        return False, None
    n = moved.histogram()[255]
    tw, th = THUMB
    sx, sy = w / tw, h / th
    rect = (int(box[0] * sx), int(box[1] * sy), min(w, int(box[2] * sx) + 1), min(h, int(box[3] * sy) + 1))
    return n > CELL_COUNT, rect


def union(a, b):
    if a is None:
        return b
    if b is None:
        return a
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


# ---------------------------------------------------------------- DXGI Desktop Duplication (ctypes)
class DXGIBackend:
    name = "dxgi"
    WAIT_TIMEOUT = 0x887A0027 - (1 << 32)
    ACCESS_LOST = 0x887A0026 - (1 << 32)

    def __init__(self):
        import ctypes as C
        from ctypes import wintypes as W
        self.C, self.W = C, W

        class GUID(C.Structure):
            _fields_ = [("a", C.c_uint32), ("b", C.c_uint16), ("c", C.c_uint16), ("d", C.c_ubyte * 8)]

        class RECT(C.Structure):
            _fields_ = [("left", C.c_long), ("top", C.c_long), ("right", C.c_long), ("bottom", C.c_long)]

        class OUTPUT_DESC(C.Structure):
            _fields_ = [("DeviceName", C.c_wchar * 32), ("Desktop", RECT), ("Attached", C.c_int),
                        ("Rotation", C.c_uint), ("Monitor", C.c_void_p)]

        class DUPL_DESC(C.Structure):
            _fields_ = [("Width", C.c_uint), ("Height", C.c_uint), ("RefNum", C.c_uint), ("RefDen", C.c_uint),
                        ("Format", C.c_uint), ("Scanline", C.c_uint), ("Scaling", C.c_uint),
                        ("Rotation", C.c_uint), ("InSysMem", C.c_int)]

        class FRAME_INFO(C.Structure):
            _fields_ = [("LastPresentTime", C.c_longlong), ("LastMouseUpdateTime", C.c_longlong),
                        ("AccumulatedFrames", C.c_uint), ("RectsCoalesced", C.c_int),
                        ("ProtectedMasked", C.c_int), ("PtrX", C.c_long), ("PtrY", C.c_long),
                        ("PtrVisible", C.c_int), ("TotalMetadataBufferSize", C.c_uint),
                        ("PointerShapeBufferSize", C.c_uint)]

        class TEX_DESC(C.Structure):
            _fields_ = [("Width", C.c_uint), ("Height", C.c_uint), ("MipLevels", C.c_uint),
                        ("ArraySize", C.c_uint), ("Format", C.c_uint), ("SampleCount", C.c_uint),
                        ("SampleQuality", C.c_uint), ("Usage", C.c_uint), ("BindFlags", C.c_uint),
                        ("CPUAccessFlags", C.c_uint), ("MiscFlags", C.c_uint)]

        class MAPPED(C.Structure):
            _fields_ = [("pData", C.c_void_p), ("RowPitch", C.c_uint), ("DepthPitch", C.c_uint)]

        self.GUID, self.RECT, self.FRAME_INFO, self.MAPPED = GUID, RECT, FRAME_INFO, MAPPED
        self.OUTPUT_DESC, self.DUPL_DESC, self.TEX_DESC = OUTPUT_DESC, DUPL_DESC, TEX_DESC
        self.dxgi = C.WinDLL("dxgi")
        self.d3d = C.WinDLL("d3d11")
        self.dev = self.ctx = self.dup = self.staging = None
        self.objs = []
        self._open()

    def _guid(self, s):
        import uuid
        u = uuid.UUID(s)
        g = self.GUID()
        g.a, g.b, g.c = u.fields[0], u.fields[1], u.fields[2]
        for i, v in enumerate(u.bytes[8:]):
            g.d[i] = v
        return g

    def _v(self, obj, idx, argtypes, *args, res=None):
        C = self.C
        vt = C.cast(obj, C.POINTER(C.POINTER(C.c_void_p))).contents
        fn = C.WINFUNCTYPE(res if res is not None else C.c_long, C.c_void_p, *argtypes)(vt[idx])
        return fn(obj, *args)

    def _ok(self, hr, what):
        if hr is not None and hr < 0:
            raise OSError(f"{what} failed: 0x{hr & 0xFFFFFFFF:08X}")

    def _release(self, obj):
        if obj:
            self._v(obj, 2, [], res=self.C.c_ulong)

    def _open(self):
        C = self.C
        P = C.POINTER(C.c_void_p)
        fac = C.c_void_p()
        self.dxgi.CreateDXGIFactory1.restype = C.c_long
        self._ok(self.dxgi.CreateDXGIFactory1(C.byref(self._guid("770aae78-f26f-4dba-a829-253c83d1b387")),
                                              C.byref(fac)), "CreateDXGIFactory1")
        adapter = output = None
        try:
            i = 0
            while output is None:                          # the output the primary screen (0,0) is on
                ad = C.c_void_p()
                if self._v(fac, 7, [C.c_uint, P], i, C.byref(ad)) < 0:
                    break
                j = 0
                while True:
                    out = C.c_void_p()
                    if self._v(ad, 7, [C.c_uint, P], j, C.byref(out)) < 0:
                        break
                    d = self.OUTPUT_DESC()
                    self._v(out, 7, [C.POINTER(self.OUTPUT_DESC)], C.byref(d))
                    r = d.Desktop
                    if d.Attached and r.left <= 0 < r.right and r.top <= 0 < r.bottom:
                        output, adapter, self.desc = out, ad, d
                        break
                    self._release(out)
                    j += 1
                if output is None:
                    self._release(ad)
                i += 1
            if output is None:
                raise OSError("no DXGI output holds the primary screen")
            if self.desc.Rotation not in (0, 1):
                raise OSError("rotated screen: using mss")
            dev, ctx, fl = C.c_void_p(), C.c_void_p(), C.c_uint()
            self.d3d.D3D11CreateDevice.restype = C.c_long
            self._ok(self.d3d.D3D11CreateDevice(adapter, 0, None, 0, None, 0, 7, C.byref(dev), C.byref(fl),
                                                C.byref(ctx)), "D3D11CreateDevice")
            self.dev, self.ctx = dev, ctx
            o1 = C.c_void_p()
            self._ok(self._v(output, 0, [C.c_void_p, P], C.byref(self._guid("00cddea8-939b-4b83-a340-a685226666cc")),
                             C.byref(o1)), "IDXGIOutput1")
            try:
                dup = C.c_void_p()
                self._ok(self._v(o1, 22, [C.c_void_p, P], dev, C.byref(dup)), "DuplicateOutput")
            finally:
                self._release(o1)
            self.dup = dup
            dd = self.DUPL_DESC()
            self._v(dup, 7, [C.POINTER(self.DUPL_DESC)], C.byref(dd), res=C.c_int)
            if dd.Format != 87:                           # DXGI_FORMAT_B8G8R8A8_UNORM; HDR etc. -> mss
                raise OSError(f"screen format {dd.Format}: using mss")
            self.w, self.h = dd.Width, dd.Height
            td = self.TEX_DESC(dd.Width, dd.Height, 1, 1, 87, 1, 0, 3, 0, 0x20000, 0)   # STAGING, CPU read
            st = C.c_void_p()
            self._ok(self._v(dev, 5, [C.POINTER(self.TEX_DESC), C.c_void_p, P], C.byref(td), None, C.byref(st)),
                     "CreateTexture2D")
            self.staging = st
            r = self.desc.Desktop
            self.left, self.top = r.left, r.top
        finally:
            self._release(output)
            self._release(adapter)
            self._release(fac)

    def close(self):
        for a in ("staging", "dup", "ctx", "dev"):
            self._release(getattr(self, a, None))
            setattr(self, a, None)

    def next_frame(self, timeout_ms):
        """(PIL image, [rects]) for a new frame, or None if the screen did not change in timeout_ms."""
        C = self.C
        if self.dup is None:
            self._open()
        info, res = self.FRAME_INFO(), C.c_void_p()
        hr = self._v(self.dup, 8, [C.c_uint, C.POINTER(self.FRAME_INFO), C.POINTER(C.c_void_p)],
                     timeout_ms, C.byref(info), C.byref(res))
        if hr == self.WAIT_TIMEOUT:
            return None
        if hr == self.ACCESS_LOST:                        # desktop switch, UAC, resolution change: reopen
            self.close()
            time.sleep(0.05)
            return None
        self._ok(hr, "AcquireNextFrame")
        rects = None
        try:
            if info.LastPresentTime == 0:                 # only the mouse moved: no new picture
                return None
            if info.TotalMetadataBufferSize:
                n = info.TotalMetadataBufferSize // C.sizeof(self.RECT) + 1
                buf, need = (self.RECT * n)(), C.c_uint()
                if self._v(self.dup, 9, [C.c_uint, C.c_void_p, C.POINTER(C.c_uint)],
                           C.sizeof(buf), buf, C.byref(need)) >= 0:
                    rects = [(r.left, r.top, r.right, r.bottom) for r in buf[:need.value // C.sizeof(self.RECT)]]
            tex = C.c_void_p()
            self._ok(self._v(res, 0, [C.c_void_p, C.POINTER(C.c_void_p)],
                             C.byref(self._guid("6f15aaf2-d208-4e89-9ab4-489535d34f9c")), C.byref(tex)), "Texture2D")
            self._v(self.ctx, 47, [C.c_void_p, C.c_void_p], self.staging, tex, res=C.c_int)   # CopyResource
            self._release(tex)
        finally:
            self._release(res)
            self._v(self.dup, 14, [])                     # ReleaseFrame
        m = self.MAPPED()
        self._ok(self._v(self.ctx, 14, [C.c_void_p, C.c_uint, C.c_uint, C.c_uint, C.POINTER(self.MAPPED)],
                         self.staging, 0, 1, 0, C.byref(m)), "Map")
        try:
            from PIL import Image
            data = C.string_at(m.pData, m.RowPitch * self.h)
        finally:
            self._v(self.ctx, 15, [C.c_void_p, C.c_uint], self.staging, 0, res=C.c_int)
        img = Image.frombuffer("RGB", (self.w, self.h), data, "raw", "BGRX", m.RowPitch, 1)
        return img, (rects if rects else [(0, 0, self.w, self.h)])


class MSSBackend:
    name = "mss"

    def __init__(self):
        import mss
        self.mss = mss.mss()           # created on the capture thread (mss is thread-affine on Windows)
        mon = self.mss.monitors[1]
        self.left, self.top, self.w, self.h = mon["left"], mon["top"], mon["width"], mon["height"]

    def next_frame(self, timeout_ms):
        from PIL import Image
        raw = self.mss.grab(self.mss.monitors[1])
        return Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX"), None

    def close(self):
        try:
            self.mss.close()
        except Exception:
            pass


def make_backend(prefer="auto"):
    errors = []
    if prefer in ("auto", "dxgi") and sys.platform == "win32":
        try:
            return DXGIBackend(), errors
        except Exception as e:
            errors.append(f"dxgi: {e}")
    return MSSBackend(), errors


# ---------------------------------------------------------------- the live stream
class LiveScreen:
    """Same face as agent.Screen (grab, wait_settled, w/h/left/top/scale) but backed by a stream."""

    def __init__(self, prefer="auto", fps=30.0, backend_factory=None, log=None):
        self.prefer, self.fps, self.log = prefer, fps, log or (lambda s: None)
        self.factory = backend_factory or (lambda: make_backend(self.prefer))
        self.cond = threading.Condition()
        self.frame = None            # newest full-size PIL image
        self.seq = 0                 # bumps on every new frame
        self.frame_t = 0.0           # perf_counter when the newest frame became ready
        self.change_t = 0.0          # perf_counter of the last REAL change (not a caret blink)
        self.change_seq = 0
        self.pending = None          # changed area since the last grab(), screen px
        self.last_changed = None     # changed area in the last grab()'s image coords (for the note)
        self.last_crop = None        # (png, (x0,y0,x1,y1) in sent coords) of that area at full detail
        self.backend_name, self.errors = None, []
        self.stats = {"frames": 0, "changes": 0, "frame_ms": 0.0}
        self._stop = threading.Event()
        ready = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(ready,), name="jarvis-capture", daemon=True)
        self._thread.start()
        ready.wait(5)
        if self.backend_name is None:
            raise RuntimeError("screen capture did not start: " + "; ".join(self.errors))
        from agent import fit_scale
        self.scale = fit_scale(self.w, self.h)

    # -- capture thread --
    def _run(self, ready):
        try:
            be, self.errors = self.factory()
        except Exception as e:
            self.errors.append(str(e))
            ready.set()
            return
        self.backend_name, self.left, self.top, self.w, self.h = be.name, be.left, be.top, be.w, be.h
        self.log(f"Live screen: {be.name} stream, up to {self.fps:g} fps"
                 + (f" ({'; '.join(self.errors)})" if self.errors else ""))
        ready.set()
        period, prev_thumb = 1.0 / max(self.fps, 1.0), None
        while not self._stop.is_set():
            t0 = _now()
            try:
                got = be.next_frame(100)
            except Exception as e:                     # never die silently: fall back to mss once
                self.log(f"Live screen: {be.name} failed ({e}); switching to mss")
                be.close()
                be = MSSBackend()
                self.backend_name = be.name
                continue
            if got is not None:
                img, rects = got
                th = thumb_of(img)
                sig, trect = thumb_change(prev_thumb, th, img.width, img.height)
                rect = None
                if rects:
                    for r in rects:
                        rect = union(rect, r)
                else:
                    rect = trect
                prev_thumb = th
                ready_t = _now()
                with self.cond:
                    self.frame, self.frame_t = img, ready_t
                    self.seq += 1
                    self.stats["frames"] += 1
                    self.stats["frame_ms"] = round((ready_t - t0) * 1000, 1)
                    if sig:
                        self.change_t, self.change_seq = ready_t, self.seq
                        self.stats["changes"] += 1
                    big = rect and (rect[2] - rect[0]) * (rect[3] - rect[1]) > 400   # bigger than a caret
                    if rect and (sig or (rects and big)):
                        self.pending = union(self.pending, rect)
                    self.cond.notify_all()
            left = period - (_now() - t0)
            if left > 0:
                self._stop.wait(left)
        be.close()

    def close(self):
        self._stop.set()
        self._thread.join(2)

    # -- readers --
    def latest(self, wait_s=2.0):
        with self.cond:
            if self.frame is None:
                self.cond.wait_for(lambda: self.frame is not None, wait_s)
            return self.frame, self.seq, self.frame_t

    def wait_change(self, after_t, timeout):
        """Block until a real change is ready after after_t; returns its ready time or None."""
        with self.cond:
            ok = self.cond.wait_for(lambda: self.change_t > after_t, timeout)
            return self.change_t if ok else None

    def thumb(self):
        img = self.latest()[0]
        return thumb_of(img).tobytes()

    def wait_settled(self, stop, min_s=0.25, max_s=4.0, quiet=0.3):
        """Returns once the stream has shown no real change for `quiet` s (after min_s), capped at max_s.
        No polling: the capture thread wakes us on every frame. Returns seconds waited."""
        t0 = _now()
        stop.wait(min_s)
        while not stop.is_set():
            now = _now()
            if now - t0 >= max_s:
                break
            calm_for = now - max(self.change_t, t0)
            if calm_for >= quiet:
                break
            with self.cond:
                self.cond.wait(min(quiet - calm_for, max_s - (now - t0), 0.1) + 0.001)
        return _now() - t0

    def grab(self):
        """Newest frame, downscaled + grid, as PNG (instant: no screen read here). Also fills
        last_changed / last_crop with what changed since the previous grab()."""
        from PIL import Image
        from agent import draw_grid
        with self.cond:
            if self.frame is None:
                self.cond.wait_for(lambda: self.frame is not None, 2.0)
            img, rect, self.pending = self.frame, self.pending, None
        if img is None:
            raise RuntimeError("no screen frame yet")
        s = self.scale
        sw, sh = int(self.w * s), int(self.h * s)
        small = img.resize((sw, sh), Image.LANCZOS) if s < 1 else img.copy()
        draw_grid(small)
        buf = io.BytesIO()
        small.save(buf, "PNG", optimize=False, compress_level=1)
        self.last_changed = self.last_crop = None
        if rect:
            x0, y0, x1, y1 = rect
            self.last_changed = (int(x0 * s), int(y0 * s), int(x1 * s), int(y1 * s))
            area = (x1 - x0) * (y1 - y0)
            # a full-detail crop only helps when the main picture was shrunk and the change is small
            if s < 0.95 and 0 < area <= 0.25 * self.w * self.h:
                crop = img.crop(rect)
                crop.thumbnail((800, 600), Image.LANCZOS)
                cb = io.BytesIO()
                crop.save(cb, "PNG", compress_level=1)
                self.last_crop = (cb.getvalue(), self.last_changed)
        return buf.getvalue(), (sw, sh)


_shared = None
_lock = threading.Lock()


def shared(log=None, fps=30.0):
    """One stream for the whole app, started on first use, kept while Jarvis runs."""
    global _shared
    with _lock:
        if _shared is None or not _shared._thread.is_alive():
            _shared = LiveScreen(fps=fps, log=log)
        return _shared

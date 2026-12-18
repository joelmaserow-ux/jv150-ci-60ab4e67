"""The see-think-act loop: screenshot -> Claude Code -> guard -> act -> repeat."""
import io
import time

import guard

MAX_EDGE = 1280          # screenshots are sent at most 1280 px wide/high (Claude Code won't rescale them)
GRID = 100               # gridline every 100 px of the sent image


def fit_scale(w, h, max_edge=MAX_EDGE, max_pixels=1_150_000):
    return min(1.0, max_edge / max(w, h), (max_pixels / (w * h)) ** 0.5)


def to_screen(x, y, scale, left=0, top=0):
    return int(round(x / scale)) + left, int(round(y / scale)) + top


def draw_grid(img):
    from PIL import ImageDraw
    d = ImageDraw.Draw(img, "RGBA")
    w, h = img.size
    for x in range(GRID, w, GRID):
        d.line([(x, 0), (x, h)], fill=(255, 0, 255, 60), width=1)
        d.text((x + 2, 2), str(x), fill=(255, 0, 255, 200))
    for y in range(GRID, h, GRID):
        d.line([(0, y), (w, y)], fill=(255, 0, 255, 60), width=1)
        d.text((2, y + 2), str(y), fill=(255, 0, 255, 200))
    return img


class Screen:
    def __init__(self):
        import mss
        self.mss = mss.mss()
        mon = self.mss.monitors[1]  # primary monitor
        self.left, self.top, self.w, self.h = mon["left"], mon["top"], mon["width"], mon["height"]
        self.scale = fit_scale(self.w, self.h)

    def grab(self):
        from PIL import Image
        raw = self.mss.grab(self.mss.monitors[1])
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        sw, sh = int(self.w * self.scale), int(self.h * self.scale)
        if self.scale < 1:
            img = img.resize((sw, sh), Image.LANCZOS)
        draw_grid(img)
        buf = io.BytesIO()
        img.save(buf, "PNG", optimize=True)
        return buf.getvalue(), (sw, sh)

    def thumb(self):
        """Tiny grey copy of the screen for change detection (~1 ms to compare)."""
        from PIL import Image
        raw = self.mss.grab(self.mss.monitors[1])
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX").convert("L").resize((160, 90))
        return img.tobytes()

    def wait_settled(self, stop, min_s=0.25, max_s=4.0, every=0.15):
        """0.3 'watch the screen': looks at it ~6 times a second on this PC (nothing is sent) and
        returns as soon as it stops changing, instead of a fixed sleep. Returns seconds waited."""
        t0 = time.time()
        time.sleep(min_s)
        prev, calm = self.thumb(), 0
        while time.time() - t0 < max_s and not stop.is_set():
            time.sleep(every)
            cur = self.thumb()
            diff = sum(1 for a, b in zip(prev, cur) if abs(a - b) > 12)
            calm = calm + 1 if diff <= 20 else 0      # <=20 of 14,400 cells moved = a blinking caret at most
            prev = cur
            if calm >= 2:
                break
        return time.time() - t0


def make_screen(log=None):
    """0.3: the live stream (capture.py) when it starts, else the old one-shot screenshots."""
    try:
        import capture
        return capture.shared(log=log)
    except Exception as e:
        if log:
            log(f"Live screen unavailable ({e}); using screenshots")
        return Screen()


class Runner:
    """io = winio module (or a fake in tests). brain = brain.Brain (or a fake)."""

    STUCK_AFTER = 2          # 0.3: two failed steps in a row = the cheap model is stuck

    def __init__(self, io_mod, brain, screen, launcher, log, stop, dry_run=True, max_steps=30, escalate=None):
        self.io, self.brain, self.screen, self.launcher = io_mod, brain, screen, launcher
        self.log, self.stop, self.dry, self.max_steps = log, stop, dry_run, max_steps
        self.escalate = escalate      # callable -> a stronger Brain, used once when Haiku is stuck
        self.escalated, self.usage_old = False, {"input_tokens": 0, "output_tokens": 0}
        self.history = []
        self.fallback = None          # the Haiku brain, kept open until the Sonnet brain has answered once

    def total_usage(self):
        u = dict(self.usage_old)
        for k, v in (getattr(self.brain, "usage", None) or {}).items():
            u[k] = u.get(k, 0) + v
        return u

    def move_up(self, task):
        """Swap in the stronger brain (Sonnet) and hand it a short recap, since it has no memory of this task."""
        try:
            nb = self.escalate()
        except Exception as e:
            self.log(f"Could not start the stronger model ({e}); carrying on with the current one.")
            self.escalate = None
            return None
        for k, v in (getattr(self.brain, "usage", None) or {}).items():
            self.usage_old[k] = self.usage_old.get(k, 0) + v
        self.fallback, self.brain, self.escalated, self.escalate = self.brain, nb, True, None
        self.log("Stuck for 2 steps on the quick model: moving up to the stronger model (Sonnet).")
        recap = "\n".join(self.history[-8:]) or "(nothing done yet)"
        return (f"A quicker assistant started this task and got stuck on its last 2 steps. "
                f"What it did so far (oldest first):\n{recap}\nTake over from the screen below.")

    def changed(self, before):
        """True if the screen moved after we acted (None if we cannot tell)."""
        th = getattr(self.screen, "thumb", None)
        if not th or before is None:
            return None
        try:
            now = th()
            return sum(1 for a, b in zip(before, now) if abs(a - b) > 12) > 2     # a clock tick moves 1-2 cells; a real change more
        except Exception:
            return None

    def pt(self, a, kx="x", ky="y"):
        x, y = float(a[kx]), float(a[ky])
        sw, sh = int(self.screen.w * self.screen.scale), int(self.screen.h * self.screen.scale)
        if not (0 <= x < sw and 0 <= y < sh):
            raise ValueError(f"({x:.0f},{y:.0f}) is outside the {sw}x{sh} screenshot")
        return to_screen(x, y, self.screen.scale, self.screen.left, self.screen.top)

    def settle(self, min_s, max_s):
        ws = getattr(self.screen, "wait_settled", None)
        if ws:
            return ws(self.stop, min_s=min_s, max_s=max_s)
        time.sleep(min_s)

    def start_search(self, name):
        self.io.press_combo("super")
        time.sleep(0.8)
        self.io.type_text(name, self.stop)
        time.sleep(1.2)
        self.io.press_combo("Return")

    def do(self, a):
        kind = a.get("a")
        io = self.io
        if kind == "click":
            x, y = self.pt(a)
            io.move(x, y)
            mods = [m for m in str(a.get("mods") or "").split("+") if m]
            io.click(a.get("button", "left"), int(a.get("count", 1)), mods)
            return f"clicked {a.get('button', 'left')} x{a.get('count', 1)}"
        if kind == "move":
            io.move(*self.pt(a))
            return "moved"
        if kind == "drag":
            x1, y1 = self.pt(a, "x1", "y1")
            x2, y2 = self.pt(a)
            io.move(x1, y1)
            io.mouse_down()
            try:
                for i in range(1, 11):
                    io.move(x1 + (x2 - x1) * i / 10, y1 + (y2 - y1) * i / 10)
            finally:
                io.mouse_up()
            return "dragged"
        if kind == "scroll":
            io.move(*self.pt(a))
            io.scroll(a.get("dir", "down"), int(a.get("amount", 3)))
            return "scrolled"
        if kind == "type":
            io.type_text(str(a.get("text", "")), self.stop)
            return f"typed {len(str(a.get('text', '')))} characters"
        if kind == "key":
            io.press_combo(str(a["keys"]), int(a.get("repeat", 1)), self.stop)
            return f"pressed {a['keys']}"
        if kind == "wait":
            end = time.time() + min(float(a.get("s", 1)), 30)
            while time.time() < end and not self.stop.is_set():
                time.sleep(0.1)
            return "waited"
        if kind == "launch":
            msg = self.launcher.launch(str(a["name"]), self.start_search)
            self.settle(0.8, 8.0)      # was a fixed 2 s; slow apps now get up to 8 s, fast ones less
            return msg
        if kind == "open":
            msg = self.launcher.open_path(str(a["path"]))
            self.settle(0.8, 8.0)
            return msg
        raise ValueError(f"unknown action {kind!r}")

    @staticmethod
    def describe(a):
        a2 = dict(a)
        if "text" in a2:
            a2["text"] = f"<{len(str(a2['text']))} chars>"
        return " ".join(f"{k}={v}" for k, v in a2.items())

    def run(self, task):
        note = (f"TASK: {task}\n{'DRY RUN: nothing you ask for will actually happen; plan the first steps only.' if self.dry else ''}\n"
                "This is the screen now.")
        turns = 3 if self.dry else self.max_steps
        fails, prev_note = 0, note
        for step in range(1, turns + 1):
            if self.stop.is_set():
                return "stopped", getattr(self, "stop_why", "") or "Stopped by you."
            png, (sw, sh) = self.screen.grab()
            q = f"{note}\nScreenshot is {sw}x{sh}. Step {step} of max {turns}."
            extra, ch = {}, getattr(self.screen, "last_changed", None)
            if ch and step > 1:
                q += f"\nChanged since your last look: x {ch[0]}-{ch[2]}, y {ch[1]}-{ch[3]}."
                crop = getattr(self.screen, "last_crop", None)
                if crop and getattr(self.brain, "takes_extra", False):
                    extra["extra_png"] = crop[0]
                    q += " The 2nd image is that area at full detail; give positions in the 1st image's coordinates."
            elif step > 1 and hasattr(self.screen, "last_changed"):
                q += "\nNothing changed on screen since your last look."
            try:
                reply = self.brain.ask(png, q, stop=self.stop, **extra)
            except Exception as e:
                if not self.fallback or str(e) == "stopped":
                    raise
                self.log(f"The stronger model did not answer ({e}); carrying on with the quick one.")
                try:
                    self.brain.close()
                except Exception:
                    pass
                self.brain, self.fallback = self.fallback, None
                self.usage_old = {"input_tokens": 0, "output_tokens": 0}     # Haiku's tokens are counted by the restored brain itself
                reply = self.brain.ask(png, f"{prev_note}\nScreenshot is {sw}x{sh}. Step {step} of max {turns}.", stop=self.stop, **extra)
            if self.fallback:         # Sonnet answered: the Haiku process is no longer needed
                try:
                    self.fallback.close()
                except Exception:
                    pass
                self.fallback = None
            self.log(f"Claude: {reply['say']}")
            if reply["done"] and not reply["actions"]:
                return "done", reply["say"]
            finish_now = reply["done"]        # 0.3.2: actions + done in one reply = do them and finish, no extra look
            results = []
            before = getattr(self.screen, "thumb", None) and self.screen.thumb()
            acted = False
            for a in reply["actions"][:5]:
                if self.stop.is_set():
                    return "stopped", getattr(self, "stop_why", "") or "Stopped by you."
                kind = a.get("a", "?")
                verdict, why = guard.check(kind, a, self.io.foreground_title(), self.io.focus_is_password_box())
                if verdict == "halt":
                    self.log(f"GUARD STOP: {why}")
                    return "guard", f"Stopped for safety: {why}."
                if verdict == "refuse":
                    self.log(f"GUARD refused {kind}: {why}")
                    results.append(f"REFUSED {kind}: {why}. Skipped the rest of this turn.")
                    self.history.append(f"{self.describe(a)} -> REFUSED by the safety guard: {why}")
                    break
                if self.dry:
                    self.log(f"(dry run) would {self.describe(a)}")
                    results.append(f"DRY RUN, not done: {kind}")
                    continue
                try:
                    r = self.do(a)
                    self.log(f"did {self.describe(a)} -> {r}")
                    results.append(f"OK {kind}: {r}")
                    self.history.append(f"{self.describe(a)} -> ok")
                    acted = acted or kind in ("click", "drag", "launch", "open")   # only steps that must change the screen
                except Exception as e:
                    self.log(f"FAILED {self.describe(a)}: {e}")
                    results.append(f"FAILED {kind}: {e}. Skipped the rest of this turn.")
                    self.history.append(f"{self.describe(a)} -> FAILED: {e}")
                    break
            if finish_now and not self.dry and not any(r.startswith(("FAILED", "REFUSED")) for r in results):
                return "done", reply["say"]
            note = "Results: " + ("; ".join(results) or "no actions") + "\nThis is the screen now."
            self.settle(0.25, 3.0)     # was a fixed 0.4 s: now waits for the screen to stop moving
            # 0.3: a step FAILED if an action errored/was refused, or we acted and the screen did not move at all
            bad = any(r.startswith(("FAILED", "REFUSED")) for r in results)
            if not bad and acted and self.changed(before) is False:
                bad = True
                self.history.append("(last step changed nothing on screen)")
                note = note.replace("\nThis is the screen now.", "\nNOTE: the screen looks unchanged after that step. Check the screenshot before repeating anything; do not retype text that may already be there.\nThis is the screen now.")
            fails = fails + 1 if bad else 0
            if fails >= self.STUCK_AFTER and self.escalate and not self.dry:
                hand = self.move_up(task)
                if hand:
                    prev_note = note
                    note = f"TASK: {task}\n{hand}"
                    fails = 0
        if self.dry:
            return "done", "Dry run finished (first 3 steps planned, nothing was clicked or typed)."
        return "limit", f"Stopped at the {turns}-step limit."

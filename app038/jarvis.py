"""Vantage Jarvis for Windows: tell it a task, it drives your screen with Claude Code.

Stop any time: say "stop" or "pause", Ctrl+Alt+Q, or the red STOP button.
"""
import datetime
import json
import os
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk, scrolledtext, simpledialog

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import agent  # noqa: E402
import brain  # noqa: E402
import fastpath  # noqa: E402
import launcher  # noqa: E402
import link  # noqa: E402
import update  # noqa: E402
import override  # noqa: E402
import ui  # noqa: E402
import voice  # noqa: E402
import winio  # noqa: E402

VERSION = update.current_version()   # app\VERSION is the single source (auto-update replaces it)
_APPDATA = os.environ.get("APPDATA", os.path.expanduser("~"))
HOME = os.path.join(_APPDATA, "VantageJarvis")
_OLD_HOME = os.path.join(_APPDATA, "VantageSkydive")   # renamed from Skydive 16 Dec 2026: move old settings/token/logs over once
if os.path.isdir(_OLD_HOME) and not os.path.exists(HOME):
    try:
        os.rename(_OLD_HOME, HOME)
    except OSError:
        pass
os.makedirs(os.path.join(HOME, "logs"), exist_ok=True)
SETTINGS = os.path.join(HOME, "settings.json")


def load_settings():
    """0.3.5 (Joel 17 Dec 2026): a damaged settings file (not a JSON object, or wrong kinds of values) used to stop
    Jarvis opening at all. Anything unusable is dropped and the default is used."""
    try:
        s = json.load(open(SETTINGS, encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(s, dict):
        return {}
    for k in ("plan_only", "up_to_sonnet", "link_on", "auto_update", "summon", "listen_on_launch"):
        if k in s and not isinstance(s[k], bool):
            del s[k]
    if "max_steps" in s and not (isinstance(s["max_steps"], int) and not isinstance(s["max_steps"], bool)
                                 and 1 <= s["max_steps"] <= 100):
        del s["max_steps"]
    return s


def _start_lock():
    """0.3.5 (Joel 17 Dec 2026): two quick double-clicks started two Jarvis copies at the same moment; neither saw
    the other (no bubble yet), so two pills sat on top of each other. Starts now go one at a time: the second waits
    until the first has its bubble up, then closes it as usual."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        k32.CreateMutexW.restype = ctypes.c_void_p
        h = k32.CreateMutexW(None, False, "Local\\VantageJarvisStart")
        if h:
            k32.WaitForSingleObject(ctypes.c_void_p(h), 60000)
        return h
    except Exception:
        return None


def _start_unlock(h):
    if h:
        try:
            import ctypes
            ctypes.windll.kernel32.ReleaseMutex(ctypes.c_void_p(h))
            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(h))
        except Exception:
            pass


class App:
    def __init__(self):
        winio.set_dpi_aware()
        self.stop = threading.Event()
        self.running = False
        s = load_settings()
        lock = _start_lock()                 # 0.3.5: one start at a time (see _start_lock)
        ui.take_over_old_copies(lambda m: print(m, flush=True))   # 0.3.4: only one Jarvis ever runs
        if os.environ.get("JARVIS_ALLOW_SECOND") != "1":
            ui.claim_owner(HOME, lambda m: print(m, flush=True))     # 0.3.6: the newest copy owns the laptop
        threading.Thread(target=ui.ensure_desktop_shortcut, args=(lambda m: print(m, flush=True),), daemon=True).start()
        self.root = tk.Tk()
        self.root.title(f"Jarvis {VERSION}")
        if os.environ.get("JARVIS_SHOW_WINDOW") != "1":
            self.root.withdraw()             # 0.3.5 (Joel 17 Dec 2026): the Settings window never flashes up while Jarvis opens
        self.root.geometry("640x520")
        self.root.attributes("-topmost", True)

        top = ttk.Frame(self.root, padding=8)
        top.pack(fill="x")
        ttk.Label(top, text="What should I do?").pack(anchor="w")
        self.task = tk.Text(top, height=4, wrap="word", font=("Segoe UI", 11))
        self.task.pack(fill="x")
        self.task.bind("<Control-Return>", lambda e: (self.start(), "break"))

        row = ttk.Frame(top)
        row.pack(fill="x", pady=6)
        self.dry = tk.BooleanVar(value=s.get("plan_only", False))
        self.dry_flag = bool(self.dry.get())
        self.dry.trace_add("write", lambda *a: setattr(self, "dry_flag", bool(self.dry.get())))
        pass
        ttk.Label(row, text="  Model:").pack(side="left")
        # 0.3: Haiku is the default. Settings saved by 0.2 (no "v") said "sonnet", so they are not carried over.
        self.model = tk.StringVar(value=s["model"] if s.get("v") == 3 and s.get("model") in ("haiku", "sonnet", "opus") else "haiku")
        ttk.Combobox(row, textvariable=self.model, values=["haiku", "sonnet", "opus"], width=8,
                     state="readonly").pack(side="left")
        self.up_sonnet = tk.BooleanVar(value=s.get("up_to_sonnet", True))
        self.esc_on = self.up_sonnet.get()      # plain copy for worker threads (Tk variables belong to the Tk thread)
        self.up_sonnet.trace_add("write", lambda *a: setattr(self, "esc_on", bool(self.up_sonnet.get())))
        ttk.Checkbutton(row, text="Sonnet if stuck", variable=self.up_sonnet).pack(side="left", padx=(6, 0))
        ttk.Label(row, text="  Max steps:").pack(side="left")
        self.steps = tk.IntVar(value=s.get("max_steps", 30))
        ttk.Spinbox(row, from_=1, to=100, textvariable=self.steps, width=5).pack(side="left")
        # 0.3.5 (Joel 17 Dec 2026): Model / Sonnet if stuck / Max steps were only saved when a task ran, so a
        # change made in Settings was gone after Quit. They are saved when changed (and again on Quit).
        self._loaded = False
        for v in (self.model, self.up_sonnet, self.steps):
            v.trace_add("write", lambda *a: self._loaded and self.root.after_idle(self.save_settings))

        btns = ttk.Frame(top)
        btns.pack(fill="x")
        self.go = tk.Button(btns, text="▶  Run  (Ctrl+Enter)", font=("Segoe UI", 11, "bold"),
                            bg="#1f7a3a", fg="white", command=self.start)
        self.go.pack(side="left", fill="x", expand=True, padx=(0, 4))
        self.mic = tk.Button(btns, text="🎙 Listen", font=("Segoe UI", 11), command=self.toggle_listen)
        self.mic.pack(side="left", padx=4)
        tk.Button(btns, text="■ STOP (Ctrl+Alt+Q)", font=("Segoe UI", 11, "bold"), bg="#c62828",
                  fg="white", command=self.do_stop).pack(side="left", fill="x", expand=True, padx=(4, 0))

        # ---- team link (0.2): Alan can send tasks; outbound only, signed tasks, 5 s cancel ----
        lrow = ttk.Frame(top)
        lrow.pack(fill="x", pady=(6, 0))
        self.link_on = tk.BooleanVar(value=s.get("link_on", False))
        ttk.Checkbutton(lrow, text="Team link (let Alan send tasks)", variable=self.link_on,
                        command=self.toggle_link).pack(side="left")
        ttk.Button(lrow, text="Link token...", command=self.set_token).pack(side="left", padx=6)
        self.link_state = tk.StringVar(value="Link: off")
        ttk.Label(lrow, textvariable=self.link_state).pack(side="left", padx=6)

        # ---- auto-update (0.3): checks Vantage at start and hourly; signed; rolls back if the new one will not start ----
        urow = ttk.Frame(top)
        urow.pack(fill="x", pady=(4, 0))
        self.auto_update = tk.BooleanVar(value=s.get("auto_update", True))
        ttk.Checkbutton(urow, text="Keep Jarvis up to date", variable=self.auto_update,
                        command=self.save_settings).pack(side="left")
        ttk.Button(urow, text="Check now", command=lambda: self.check_update(manual=True)).pack(side="left", padx=6)
        self.update_state = tk.StringVar(value=f"Version {VERSION}")
        ttk.Label(urow, textvariable=self.update_state).pack(side="left", padx=6)

        self.status = tk.StringVar(value="Ready.")
        ttk.Label(self.root, textvariable=self.status, padding=(8, 0)).pack(anchor="w")
        self.logbox = scrolledtext.ScrolledText(self.root, height=14, font=("Consolas", 9), state="disabled")
        self.logbox.pack(fill="both", expand=True, padx=8, pady=8)

        self.bar = None
        # 0.3: always-on listening after Start; ends on "dismiss Jarvis" / "you are dismissed".
        self.listener = voice.LiveListener(self.heard, self.dismissed, self.on_voice_state) \
            if voice.available() else None
        self.voice_next = None
        if not self.listener:
            self.mic.configure(state="disabled", text="🎙 (run install-voice.cmd)")
        # 0.3.2 (Joel 17 Dec 2026): one key pops the pill up already listening; instant commands; Claude kept warm
        self.fctx = fastpath.Context()
        self.summon_mode = s.get("summon", True)
        self.prev_fg = 0
        self.hide_at = 0.0
        self.summon_key = ""
        threading.Thread(target=winio.hotkey_loop, args=(self.stop, self.on_hotkey, self.on_summon), daemon=True).start()
        self.logfile = None
        exe = brain.find_claude()
        self.log(f"Jarvis {VERSION}. Claude Code: {exe or 'NOT FOUND - see CHECKLIST step 1'}")
        self.log("Stop any time: say 'stop' or 'pause', Ctrl+Alt+Q, or the red STOP button. You can keep using your computer meanwhile.")
        self.root.protocol("WM_DELETE_WINDOW", self.quit)
        try:
            ui.style_settings(self)          # 0.3.3 (Joel 17 Dec 2026: settings 'clunky and fidgety'): dark, clean
        except Exception as e:
            self.log(f"(settings look: {e})")
        try:
            self.ui = ui.Bubble(self, s, VERSION)   # 0.3.1 look: Jarvis-style pill top-right, old window hidden
            self.root.update_idletasks()
        finally:
            _start_unlock(lock)
        self._loaded = True
        # real mouse move or Esc twice stops a running task (Jarvis tags its own input, so it never trips it)
        # FOUNDER-RULE Joel 18 Dec 2026: "I should still be able to use my computer while Jarvis is doing a task. It should
        # only stop doing a task when I tell it to stop doing the task, or pause, or dismiss it". So moving the mouse,
        # Esc twice and the screen corner no longer stop a task (never armed); voice stop/pause, STOP, Ctrl+Alt+Q,
        # dismiss still do.
        self.hands = override.Watcher(self.on_override, lambda: False)
        self.root.after(200, self.track_fg)
        self.hands.start()
        if self.summon_mode:                  # 0.3.2: pill shows for a few seconds, then waits for the hotkey
            self.root.after(5000, self.auto_hide_tick)
            self.hide_at = time.time() + 5
            self.root.after(300, self.tr_load)
        elif s.get("listen_on_launch", True):   # always listening, no push-to-talk
            self.root.after(400, self.start_listening)
        self.root.after(3000, lambda: brain.prewarm(self.model.get()))
        self.link = link.Link(HOME, self.remote_task, self.link_log, self.on_link_state)
        self.remote_busy = False
        if self.link_on.get() and not self.link.start():
            self.link_on.set(False)
        self.root.after(2500, update.mark_healthy)          # tells boot.py this version really started
        q = update.test_value("JARVIS_TEST_QUIT_S")          # automated tests only (needs update\test-mode)
        if q:
            self.root.after(int(float(q) * 1000), self.quit)
        self.update_ready = False
        threading.Thread(target=self.update_loop, daemon=True).start()
        if os.environ.get("JARVIS_ALLOW_SECOND") != "1":
            threading.Thread(target=self.owner_loop, daemon=True).start()

    # ---- UI helpers (thread-safe through after()) ----
    def log(self, text):
        line = f"{datetime.datetime.now():%H:%M:%S} {text}"
        if self.logfile:
            self.logfile.write(line + "\n")
            self.logfile.flush()

        def put():
            self.logbox.configure(state="normal")
            self.logbox.insert("end", line + "\n")
            self.logbox.see("end")
            self.logbox.configure(state="disabled")
            self.ui.on_log(text)
        self.root.after(0, put)

    def set_status(self, t):
        self.root.after(0, lambda: self.status.set(t))

    def on_hotkey(self, why):
        if why == "hotkey-unavailable":
            self.log("WARNING: Ctrl+Alt+Q is taken by another app; use the STOP button or say 'stop'.")
        else:
            self.link_log("Ctrl+Alt+Q pressed: stopping (team link stopped too, until Jarvis is restarted).")
            self.voice_next = None
            if self.listener and self.listener.running:
                self.listener.stop()
            self.link.kill()

    # ---- 0.3.2 summon hotkey ----
    def tr_load(self):
        if self.listener:
            threading.Thread(target=self.listener.tr.load, daemon=True).start()   # speech model warm before the 1st press

    def on_summon(self, why):
        """Hotkey thread. 'summon' = pop the pill up and listen; pressed again while it is up and idle = put it away."""
        if why.startswith("registered:"):
            self.summon_key = why.split(":", 1)[1]
            self.log(f"Press {self.summon_key} any time: Jarvis pops up and listens. Say the task, that's it.")
            self.root.after(0, lambda: self.ui.set_hint(f"{self.summon_key} to talk"))
            return
        if why == "unavailable":
            self.log("WARNING: no talk hotkey could be registered (Ctrl+Space, Ctrl+Alt+Space, Ctrl+Alt+J all taken). "
                     "Listening stays on instead.")
            self.summon_mode = False
            self.root.after(0, self.start_listening)
            self.root.after(0, self.ui.show)
            return
        fg = winio.foreground_hwnd()
        if fg and fg not in self.ui.own_hwnds():
            self.prev_fg = fg
        self.root.after(0, self._summon)

    def _summon(self):
        listening = bool(self.listener and self.listener.running)
        if self.ui.shown and listening and not self.running and self.summon_mode:
            self.put_away()
            return
        self.ui.show()
        self.start_listening(quiet=True)
        self.hide_at = time.time() + 8
        self.root.after(200, self.auto_hide_tick)

    def put_away(self):
        if self.listener and self.listener.running:
            self.listener.stop()
        self.ui.hide()

    def track_fg(self):
        """0.3.8 (Joel 18 Dec 2026: "message this person" in Discord went back to Instagram and said done). The window
        Jarvis hands the keyboard back to was only noted on a talk-key press, so after Joel switched apps by hand it
        jumped back to the old one. Now it follows the window Joel is in, every 0.2 s (skipping Jarvis's own)."""
        try:
            if not self.running and not self.remote_busy:
                fg = winio.foreground_hwnd()
                if fg and fg not in self.ui.own_hwnds():
                    self.prev_fg = fg
        except Exception:
            pass
        self.root.after(200, self.track_fg)

    def auto_hide_tick(self):
        """Summon mode: after ~8 s with nothing said (and nothing running), stop listening and hide the pill."""
        if not self.summon_mode or not self.ui.shown:
            return
        lv = voice.LEVEL
        talking = bool(lv[2] and time.time() - lv[1] < 0.5)
        busy = self.running or self.voice_next or self.remote_busy or self.ui.state in ("thinking",) \
            or (self.ui.entry_active())
        # 0.3.3 (Joel 17 Dec 2026: "tap a button and it is immediately listening until it is dismissed"):
        # while it listens it stays up; it only goes away when you dismiss it (stop button, hotkey, "dismiss Jarvis")
        listening = bool(self.listener and self.listener.running)
        if talking or busy or listening:
            self.hide_at = max(self.hide_at, time.time() + 4)
        elif time.time() > self.hide_at:
            self.put_away()
            return
        self.root.after(250, self.auto_hide_tick)

    def try_fast(self, text):
        """Instant command (no Claude, no screenshot). Returns True if it was handled."""
        if getattr(self, "dry_flag", False):   # 0.3.3: no Tk calls from the listener thread
            return False
        hit = fastpath.match(text, self.fctx)
        if hit is None:
            return False
        actions, said = hit
        t0 = time.time()
        # 0.3.7 (Joel 18 Dec 2026: "open Chrome" went to Claude and errored): opening an app does not need
        # Joel's window in front, so only key/type commands wait for focus to come back.
        needs_focus = any(a.get("a") not in ("launch", "open") for a in actions)
        winio.refocus(self.prev_fg)
        if needs_focus and winio.foreground_hwnd() in self.ui.own_hwnds():
            return False                     # could not get back to Joel's window: let Claude look first
        try:
            ok, why = fastpath.run(actions, winio, launcher, agent.guard, self.stop)
        except Exception as e:
            ok, why = False, f"{type(e).__name__}: {e}"
        if not ok:
            self.log(f"Instant command not done ({why}); asking Claude.")
            return False
        fastpath.remember(self.fctx, actions, said)
        self.log(f"Done instantly ({int((time.time() - t0) * 1000)} ms): {said}")
        self.root.after(0, lambda: self.ui.set("done", said[:1].upper() + said[1:]))
        self.hide_at = time.time() + 6       # room for a quick follow-up ("reopen", "again")
        return True

    def on_override(self, why):
        """Hook thread: Joel moved the real mouse or pressed Esc twice."""
        # FOUNDER-RULE Joel 18 Dec 2026: only stop/pause/STOP/Ctrl+Alt+Q/dismiss stop a task; his mouse and Esc never do
        return
        self.stop_why = "Stopped: you moved the mouse." if why == "mouse" else "Stopped: you pressed Esc twice."
        self.stop.set()
        self.voice_next = None
        self.log(self.stop_why)

    def do_stop(self):
        self.stop_why = "Stopped: you pressed STOP."
        self.stop.set()
        self.voice_next = None
        if self.listener and self.listener.running:
            self.listener.stop()
            self.log("STOP: listening off too.")
        self.link.kill()
        self.link_log("STOP pressed (team link stopped too, until Jarvis is restarted).")

    # ---- team link ----
    def max_steps(self):
        """0.3.5 (Joel 17 Dec 2026): an empty or non-number Max steps box made Run (and every checkbox) do nothing,
        with no message. Whatever is in the box, a number from 1 to 100 comes back (30 if it is not a number)."""
        try:
            n = int(self.steps.get())
        except Exception:
            return 30
        return max(1, min(100, n))

    def save_settings(self):
        """0.3.5: written to a side file first, so a crash or power cut mid-save never leaves a half file."""
        try:
            d = {"v": 3, "plan_only": bool(self.dry.get()), "model": self.model.get(), "max_steps": self.max_steps(),
                 "link_on": bool(self.link_on.get()), "up_to_sonnet": bool(self.up_sonnet.get()),
                 "auto_update": bool(self.auto_update.get()), "summon": self.summon_mode}
            tmp = SETTINGS + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(d, f)
            os.replace(tmp, SETTINGS)
        except Exception as e:
            try:
                self.log(f"(could not save settings: {e})")
            except Exception:
                pass

    def link_log(self, text):
        """Link events go to the window and to logs/link.txt (kept even between runs)."""
        self.log(text)
        with open(os.path.join(HOME, "logs", "link.txt"), "a", encoding="utf-8") as f:
            f.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {text}\n")

    def on_link_state(self, st):
        self.root.after(0, lambda: self.link_state.set(f"Link: {st}"))
        self.link_log(f"Link: {st}")

    def toggle_link(self):
        if self.link_on.get():
            if not self.link.start():
                self.link_on.set(False)
            else:
                self.link_log("Team link ON: Alan can send tasks. Each one shows here with 5 s to cancel.")
        else:
            self.link.off()
            self.link_log("Team link OFF: no tasks will be fetched.")
        self.save_settings()

    def set_token(self):
        t = simpledialog.askstring("Team link token", "Paste the link token Alan gave you:", parent=self.root, show="*")
        if t and t.strip():
            link.save_token(HOME, t)
            self.link_log("Link token saved (encrypted for your Windows user).")

    def ask_cancel(self, t, secs=5, title="Task from Alan"):
        """Show the remote task with a countdown. Returns True if Joel cancelled."""
        done = threading.Event()
        box = {"cancel": False}

        def build():
            w = tk.Toplevel(self.root)
            w.title(title)
            w.attributes("-topmost", True)
            mode = "DRY RUN (plan only)" if t.get("dry_run", True) else "LIVE (will click and type)"
            ttk.Label(w, text=f"From {t.get('from', 'alan')} - {mode}", padding=8, font=("Segoe UI", 10, "bold")).pack()
            ttk.Label(w, text=t["task"][:500], wraplength=420, padding=8).pack()
            lab = tk.StringVar()
            ttk.Label(w, textvariable=lab, padding=4).pack()

            def cancel():
                box["cancel"] = True
                w.destroy()
                done.set()
            tk.Button(w, text="Cancel this task", bg="#c62828", fg="white", font=("Segoe UI", 11, "bold"),
                      command=cancel).pack(fill="x", padx=8, pady=8)
            w.protocol("WM_DELETE_WINDOW", cancel)

            def tick(n):
                if done.is_set():
                    return
                if n <= 0:
                    w.destroy()
                    done.set()
                    return
                lab.set(f"Starting in {n} s...")
                self.ui.on_countdown(n, secs)
                w.after(1000, tick, n - 1)
            tick(secs)
        self.root.after(0, build)
        done.wait(secs + 30)
        return box["cancel"]

    def remote_task(self, t):
        """Runs on the link thread. One task at a time: waits while a local task is running."""
        self.remote_busy = True
        try:
            return self._remote_task(t)
        finally:
            self.remote_busy = False

    def _remote_task(self, t):
        while self.running and not self.link.killed.is_set():
            time.sleep(1)
        if self.link.killed.is_set():
            return {"status": "stopped", "text": "Joel pressed STOP; link is off.", "steps": []}
        self.link_log(f"REMOTE TASK {t['id']} from {t.get('from', 'alan')} "
                 f"({'DRY RUN' if t.get('dry_run', True) else 'LIVE'}): {t['task']}")
        if self.ask_cancel(t):
            self.link_log("Remote task cancelled by you.")
            return {"status": "cancelled", "text": "Joel cancelled it.", "steps": []}
        steps = []
        done = threading.Event()
        holder = {}
        self.stop.clear(); self.stop_why = ""

        def begin():
            self.running = True
            winio.take_foreground(int(self.root.wm_frame(), 16))
            if not t.get("dry_run", True):
                self.show_stop_bar()
            holder["r"] = None
            threading.Thread(target=lambda: (holder.update(r=self.worker(
                t["task"], t.get("dry_run", True), t.get("model", "haiku"), t.get("max_steps", 30), steps)),
                done.set()), daemon=True).start()
        self.root.after(0, begin)
        done.wait()
        status, text = holder.get("r") or ("error", "no result")
        png = None
        if t.get("want_screenshot", True):
            try:
                png = agent.make_screen().grab()[0]
            except Exception as e:
                steps.append(f"screenshot failed: {e}")
        return {"status": status, "text": text, "steps": steps[-200:], "screenshot_png": png}

    # ---- voice (always on after Start) ----
    def toggle_listen(self):
        if not self.listener:
            return
        if self.listener.running:
            self.listener.stop()
            self.log("Listening off.")
        else:
            self.start_listening()

    def start_listening(self, quiet=False):
        if not self.listener or self.listener.running:
            return
        try:
            self.mic_fail = False
            self.listener.start()
            try:
                import sounddevice as _sd
                self.log(f"Mic: {_sd.query_devices(kind='input')['name']}")
            except Exception as e:
                self.log(f"Mic: could not read the input device ({e})")
            if not quiet:
                self.log("Listening. Just say a task. 'Stop' stops a task. "
                         "'Dismiss Jarvis' or 'you are dismissed' ends listening.")
        except Exception as e:
            self.mic_fail = True       # 0.3.5 (Joel 17 Dec 2026): the pill says "No microphone" at once
            self.log(f"Microphone error: {e}")

    def on_voice_state(self, st):
        label = {"listening": "🎙 Listening (click to stop)", "thinking": "🎙 ...", "off": "🎙 Listen"}
        self.root.after(0, lambda: (self.mic.configure(text=label.get(st, "🎙 Listen")), self.ui.on_voice(st)))
        if st.startswith("error"):
            self.log(f"Voice {st}")

    def dismissed(self):
        self.log("Heard the dismiss phrase: listening off.")
        self.set_status("Dismissed.")
        if self.summon_mode:
            self.root.after(0, self.ui.hide)

    def heard(self, text):
        """Runs on the listener thread, one sentence at a time."""
        self.log(f"Heard: {text}")
        self.root.after(0, lambda: self.ui.show_heard(text))     # 0.3.3: the pill shows what it heard
        try:
            self._heard(text)
        except Exception as e:
            self.log(f"Voice error after hearing (still listening): {type(e).__name__}: {e}")

    def _heard(self, text):
        if voice.is_stop(text):
            if self.running:
                self.stop_why = "Stopped: you said stop."
                self.stop.set()
                self.log("Voice STOP: stopping the task (still listening).")
            self.voice_next = None
            return
        self.hide_at = time.time() + 8
        if not self.running:
            # 0.3.5 (Joel 17 Dec 2026): after any stop (voice "stop", mouse moved, Esc twice, STOP, Ctrl+Alt+Q) the
            # stop flag stayed up until the next Claude task, so instant commands ("close tab") said Done and did
            # nothing. A new command with nothing running is a fresh start.
            self.stop.clear(); self.stop_why = ""
        if self.running:
            self.voice_next = (self.voice_next + " " + text) if self.voice_next else text   # early start: the rest follows
            self.log("A task is running; that one goes next. Say 'stop' to stop the current one.")
            return
        if self.try_fast(text):
            return
        self.voice_task(text)

    def voice_task(self, text):
        self.root.after(0, lambda: (self.task.delete("1.0", "end"), self.task.insert("1.0", text)))
        t = {"task": text, "from": "your voice", "dry_run": getattr(self, "dry_flag", False)}
        if self.ui.voice_countdown(0):   # 0.3.1: no countdown, acts at once (mouse / Esc-Esc / stop cancel)
            self.log("Voice task cancelled by you.")
            return
        self.root.after(0, lambda: self.start(listen=False))

    # ---- run ----
    def show_stop_bar(self):
        self.ui.on_run(True)
        bar = None
        self.bar = bar

    def hide_stop_bar(self):
        if self.bar:
            self.bar.destroy()
            self.bar = None
        self.ui.on_run(False)   # settings window back only if it was open

    def start(self, listen=True):
        # 0.3: the live screen stream starts with Start and stays on, so the first frame is ready
        threading.Thread(target=lambda: agent.make_screen(self.log), daemon=True).start()
        if listen:
            self.start_listening()
        if self.running:
            return
        task = self.task.get("1.0", "end").strip()
        if not task:
            self.set_status("Listening: say a task." if self.listener and self.listener.running
                            and not getattr(self, "mic_fail", False) else "Type (or say) a task first.")
            return
        self.save_settings()
        self.stop.clear(); self.stop_why = ""
        self.running = True
        if not listen:   # voice task: another app may have focus, same as link tasks (slot-1 fix)
            winio.take_foreground(int(self.root.wm_frame(), 16))
            winio.refocus(self.prev_fg)     # 0.3.2: then hand the keyboard back to the window Joel was in
        self.logfile = open(os.path.join(HOME, "logs", f"run-{datetime.datetime.now():%Y%m%d-%H%M%S}.txt"),
                            "w", encoding="utf-8")
        self.log(f"TASK ({'DRY RUN' if self.dry.get() else 'LIVE'}, {self.model.get()}): {task}")
        if not self.dry.get():
            self.show_stop_bar()
        recent = self.fctx.recent()
        full = f"{task}\n\nRECENT (what Jarvis did just before this, oldest first):\n{recent}" if recent else task
        front = winio.window_title(self.prev_fg) if self.prev_fg else ""
        if front:      # 0.3.8: Claude knows which window "this person" / "here" means
            full += f"\n\nWINDOW JOEL WAS IN when he asked: {front[:120]}"
        self.fctx.note(f"task: {task[:80]}")
        threading.Thread(target=self.worker, args=(ui.auto_mode(full, self.dry.get()), self.dry.get(), self.model.get(), self.max_steps()),
                         daemon=True).start()

    def worker(self, task, dry, model, steps, collect=None):
        b = r = None
        log = self.log
        if collect is not None:
            def log(text):
                collect.append(text)
                self.log(text)
        if self.logfile is None:
            self.logfile = open(os.path.join(HOME, "logs", f"run-{datetime.datetime.now():%Y%m%d-%H%M%S}.txt"),
                                "w", encoding="utf-8")
        result = ("error", "")
        try:
            self.set_status("Starting Claude Code...")
            b = brain.get(model=model, log=log)      # 0.3.2: a warm one if ready (no wait for Claude Code to boot)
            self.set_status("Working... (Ctrl+Alt+Q to stop)")
            # 0.3: start on Haiku (cheap, quick); after 2 failed steps in a row move up to Sonnet once
            esc = (lambda: brain.Brain(model="sonnet", log=log)) if model == "haiku" and self.esc_on else None
            r = agent.Runner(winio, b, agent.make_screen(log), launcher, log, self.stop, dry_run=dry, max_steps=steps,
                             escalate=esc)
            result = r.run(task)
            if result[0] == "stopped" and result[1] == "Stopped by you." and getattr(self, "stop_why", ""):
                result = ("stopped", self.stop_why)     # 0.3.8: say WHAT stopped it (mouse, Esc, STOP, voice)
        except brain.BrainError as e:
            result = ("stopped", getattr(self, "stop_why", "") or "Stopped by you.") if str(e) == "stopped" else ("error", brain.plain_error(str(e)))
            self.last_error = str(e)[:300]
        except Exception as e:
            result = ("error", f"{type(e).__name__}: {e}")
        finally:
            if b:
                u = r.total_usage() if r else b.usage
                self.log(f"Claude Code usage this run: {u.get('input_tokens', 0)} in / {u.get('output_tokens', 0)} out tokens (your subscription)")
                (r.brain if r else b).close()
                if r and r.fallback:
                    r.fallback.close()
        self.log(f"RESULT: {result[0].upper()} - {result[1]}")
        self.fctx.note(f"  -> {result[0]}: {str(result[1])[:100]}")
        self.hide_at = time.time() + 6
        self.set_status(f"{result[0].capitalize()}: {result[1]}"[:160])
        if self.logfile:
            self.logfile.close()
            self.logfile = None

        def finish():
            self.running = False
            self.hide_stop_bar()
            nxt, self.voice_next = self.voice_next, None
            if nxt and self.listener and self.listener.running and not self.stop.is_set():
                threading.Thread(target=self.voice_task, args=(nxt,), daemon=True).start()
        self.root.after(0, finish)
        return result

    # ---- auto-update ----
    def check_update(self, manual=False):
        threading.Thread(target=self._check_update, args=(manual,), daemon=True).start()

    def _check_update(self, manual):
        if not manual and not self.auto_update.get():
            return
        st, text = update.check_and_stage(self.log)
        stamp = f"{datetime.datetime.now():%H:%M}"
        label = {"uptodate": f"Version {VERSION}, up to date (checked {stamp})",
                 "staged": f"Update ready ({text.split()[1] if text.startswith('Version') else 'new'}): installs when idle",
                 "skipped": f"Version {VERSION} (skipping a version that failed here)",
                 "error": f"Version {VERSION} (update check failed {stamp})"}.get(st, f"Version {VERSION}")
        self.root.after(0, lambda: self.update_state.set(label))
        if st in ("staged", "error") or manual:
            self.log(f"Update: {text}")
        if st == "staged":
            self.update_ready = True

    def update_loop(self):
        time.sleep(float(update.test_value("JARVIS_UPDATE_FIRST_S") or 20))
        last = 0
        while True:
            if time.time() - last >= 3600:
                last = time.time()
                self._check_update(manual=False)
            if self.update_ready and self.auto_update.get() and self.update_idle():
                self.root.after(0, self.apply_update)
                return
            time.sleep(15)

    def update_idle(self):
        """Safe to restart: nothing running, no task arriving or being handled, and nobody pressed STOP
        (after STOP the team link stays off until Joel restarts Jarvis himself; an automatic restart must not undo that)."""
        return not (self.running or self.remote_busy or self.voice_next or self.link.handling or self.link.killed.is_set()
                    or self.stop.is_set())

    def apply_update(self):
        if not self.auto_update.get():
            return
        if not self.update_idle():
            threading.Thread(target=self.update_loop_wait, daemon=True).start()
            return
        if not update.under_boot():
            self.log("Update downloaded. It installs next time you open Jarvis with run.cmd.")
            return
        self.log("Installing the update: Jarvis restarts now. If the new version will not start, the old one comes back by itself.")
        self.save_settings()
        self.link.enabled.clear()           # stop fetching tasks from this moment (the new version resumes the link by itself)
        self.link.set_state("restarting for an update")
        if self.link.handling:              # a task slipped in at the last moment: finish it first, install next time
            self.link.enabled.set()
            self.log("A task just arrived; the update waits until it is finished.")
            threading.Thread(target=self.update_loop_wait, daemon=True).start()
            return
        update.request_restart()
        self.quit()
        threading.Timer(8, lambda: os._exit(0)).start()   # never leave boot.py waiting on a half-closed window

    def owner_loop(self):
        """0.3.6 (Joel 18 Dec 2026: two copies ran side by side for hours): when a newer Jarvis has started, this one
        stops fetching team tasks at once and closes itself, so only one ever listens, polls or shows a bubble."""
        while True:
            time.sleep(2)
            try:
                if ui.superseded(HOME):
                    self.link_log("A newer Jarvis has started, so this copy is closing.")
                    self.link.enabled.clear()
                    self.root.after(0, self.quit)
                    threading.Timer(8, lambda: os._exit(0)).start()
                    return
            except Exception:
                pass

    def update_loop_wait(self):
        while not self.update_idle() or not self.auto_update.get():
            time.sleep(10)
        self.root.after(0, self.apply_update)

    def quit(self):
        """0.3.5 (Joel 17 Dec 2026): every step is guarded, so one failing step can never leave a half-closed
        Jarvis; settings are saved; a second Quit click while closing does nothing."""
        if getattr(self, "_quitting", False):
            return
        self._quitting = True
        ui.exit_soon(HOME)
        self.stop.set()
        for step in (self.save_settings, lambda: self.ui.pop.close(), brain.close_spares,
                     lambda: self.listener and self.listener.running and self.listener.stop(),
                     self.root.destroy):
            try:
                step()
            except Exception:
                pass


if __name__ == "__main__":
    App().root.mainloop()

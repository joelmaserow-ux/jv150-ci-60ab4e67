"""0.3.3 -> 1.1.5 through the REAL 0.3.3 'Check now' button, signed feed, boot.py swap, rollback.

    python update_test.py <fresh 0.3.3 Jarvis folder> <good feed dir> <bad feed dir> <test pub hex> <out dir>

Run with that install's bundled python. Needs no internet: a local web server hands out the test feeds, signed
with a throwaway test key (the live key and the live feed are never touched).
  1. bad feed (Jarvis zip altered after signing): Check now stages the signed app update, the bridge refuses the
     tampered download, boot.py rolls back, 0.3.3 is still what runs.
  2. good feed: Check now -> staged -> boot.py swaps -> bridge downloads+verifies+unpacks -> jarvis.exe 1.1.5 runs
     (pill window up, speech model loaded) -> boot.py keeps it.
"""
import functools, http.server, json, os, shutil, subprocess, sys, threading, time

ROOT, GOOD, BAD, PUB, OUT = [os.path.abspath(a) if i != 3 else a for i, a in enumerate(sys.argv[1:6])]
PY = sys.executable
APP, UP = os.path.join(ROOT, "app"), os.path.join(ROOT, "update")
os.makedirs(OUT, exist_ok=True)
HERE = os.path.dirname(os.path.abspath(__file__))
# The version under test, from Cargo.toml (never hardcoded: suite F failed on a stale "1.1.5" for 1.2.0).
V = next((l.split("\"")[1] for l in open(os.path.join(HERE, "..", "Cargo.toml"), encoding="utf-8") if l.startswith("version")), "")
results = []


def record(name, ok, detail=""):
    results.append({"test": name, "pass": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + ((": " + detail) if detail else ""), flush=True)
    return bool(ok)


def serve(directory):
    class Q(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Q, directory=directory))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def ver():
    return open(os.path.join(APP, "VERSION")).read().strip()


def ulog():
    try:
        return open(os.path.join(UP, "update.log"), encoding="utf-8", errors="replace").read()
    except OSError:
        return ""


def clean_stage():
    for p in ("app.new", "app.old", "app.bad"):
        shutil.rmtree(os.path.join(ROOT, p), ignore_errors=True)
    for f in ("PENDING.json", "TRYING.json", "RESTART", "HEALTHY", "download.zip", "bad.json"):
        try:
            os.remove(os.path.join(UP, f))
        except OSError:
            pass


# ---- child: the real GUI app, press its real 'Check now' button ----
if len(sys.argv) > 6 and sys.argv[6] == "checknow":
    sys.path.insert(0, APP)
    os.environ["JARVIS_UPDATE_FIRST_S"] = "999"
    appdata = os.path.join(os.environ["APPDATA"], "VantageJarvis"); os.makedirs(appdata, exist_ok=True)
    json.dump({"dry_run": True, "model": "sonnet", "max_steps": 10, "summon": False, "listen_on_launch": False, "link_on": False},
              open(os.path.join(appdata, "settings.json"), "w"))
    import jarvis  # noqa: E402
    app = jarvis.App()

    def walk(w):
        yield w
        for c in w.winfo_children():
            yield from walk(c)
    btn = next((w for w in walk(app.root) if w.winfo_class() == "TButton" and str(w.cget("text")) == "Check now"), None)
    if btn is None:
        print("NO CHECK NOW BUTTON"); os._exit(3)
    def pump(sec):    # the real Tk main loop (the worker thread posts back to it with after())
        app.root.after(max(1, int(sec * 1000)), app.root.quit); app.root.mainloop()
    pump(0.5)
    btn.invoke()
    t0 = time.time()
    while time.time() - t0 < 90 and not getattr(app, "update_ready", False) and "failed" not in app.update_state.get():
        pump(0.2)
    pump(0.5)
    print("CHECKNOW", app.update_state.get(), "ready=", getattr(app, "update_ready", False), flush=True)
    os._exit(0 if getattr(app, "update_ready", False) else 2)


def checknow(base):
    env = dict(os.environ, JARVIS_UPDATE_URL=base, JARVIS_UPDATE_PUB=PUB, JARVIS_UPDATE_FIRST_S="999")
    r = subprocess.run([PY, os.path.abspath(__file__), ROOT, GOOD, BAD, PUB, OUT, "checknow"], env=env, capture_output=True, text=True, timeout=240)
    print(r.stdout[-800:], r.stderr[-800:])
    return r


def boot(base, quit_after=330):
    env = dict(os.environ, JARVIS_UPDATE_URL=base, JARVIS_UPDATE_PUB=PUB, JARVIS_HEALTH_S="240", JARVIS_STABLE_S="8",
               JARVIS_TEST_LOG=os.path.join(OUT, "updated-app.log"), JARVIS_OVERLAY_IN_SHOTS="1", JARVIS_UPDATE_FIRST_S="999")
    env.pop("JARVIS_BOOT", None)
    p = subprocess.Popen([PY, os.path.join(ROOT, "boot.py")], cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        out, _ = p.communicate(timeout=quit_after)
    except subprocess.TimeoutExpired:
        p.kill(); out, _ = p.communicate(); out += "\n[TEST: boot.py timed out]"
    return out


os.makedirs(UP, exist_ok=True)
open(os.path.join(UP, "test-mode"), "w").write("1")
START = os.environ.get("JARVIS_START_VER", "0.3.8")
start_ver = ver()
record("S0 fresh install is the old version Joel has", start_ver == START, start_ver)

# ---------------- 1. tampered Jarvis zip: refused, rolled back
srv, base = serve(BAD)
r = checknow(base)
record(f"S1 Check now (real button) finds the signed {V} and stages it", r.returncode == 0 and "Update ready" in r.stdout, r.stdout.strip()[-200:])
out = boot(base)
log = ulog()
record("S2 tampered Jarvis zip is refused by the bridge and boot.py rolls back to the old version",
       f"swapped in {V}" in log and "does not match the signed size/SHA-256" in log and f"ROLLBACK: {V}" in log and ver() == START,
       f"version now {ver()}; log tail: {log.strip().splitlines()[-4:]}")
record("S2b nothing was left running or installed from the bad download", not os.path.isdir(os.path.join(ROOT, f"Jarvis-{V}")), "")
srv.shutdown()
clean_stage()
open(os.path.join(UP, "update.log"), "a").write("---- good feed ----\n")

# ---------------- 2. the real upgrade
srv, base = serve(GOOD)
r = checknow(base)
record(f"S3 Check now stages the real {V}", r.returncode == 0 and "Update ready" in r.stdout and os.path.exists(os.path.join(UP, "PENDING.json")), r.stdout.strip()[-200:])
t0 = time.time()
out = boot(base)
log = ulog()
open(os.path.join(OUT, "update.log"), "w").write(log)
open(os.path.join(OUT, "boot.out"), "w").write(out)
record(f"S4 boot.py swaps in {V} and the bridge downloads, verifies and unpacks Jarvis {V}", f"swapped in {V}" in log and "bridge: download matches the signed size and SHA-256" in log and "bridge: healthy" in log, f"{log.strip().splitlines()[-6:]}")
record(f"S5 boot.py keeps {V} (healthy, no rollback); app\\VERSION is {V}", "is healthy and stable" in log and "ROLLBACK" not in log.split("---- good feed ----")[-1] and ver() == V, f"version {ver()}")
exe = os.path.join(ROOT, f"Jarvis-{V}", "jarvis.exe")
record(f"S6 jarvis.exe {V} is installed next to the old app", os.path.isfile(exe) and os.path.getsize(exe) > 1_000_000, exe)
def running_pids():
    r = subprocess.run(["powershell", "-NoProfile", "-Command",
                        "Get-Process jarvis -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq '%s' } | ForEach-Object { $_.Id }" % exe],
                       capture_output=True, text=True)
    return [int(x) for x in r.stdout.split() if x.strip().isdigit()]
running = running_pids()
record(f"S7 jarvis.exe {V} is running after the upgrade", bool(running), f"pids {running}")
applog = os.path.join(OUT, "updated-app.log")
t0 = time.time()
while time.time() - t0 < 120 and "voice Ready" not in (open(applog).read() if os.path.exists(applog) else ""):
    time.sleep(1)
body = open(applog).read() if os.path.exists(applog) else ""
record("S8 the upgraded app is the real Rust app: pill drawn, speech model loaded", "pill state=" in body and "voice Ready" in body, body.strip().splitlines()[-2:].__repr__())
for pid in running_pids():
    subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True)
srv.shutdown()
json.dump(results, open(os.path.join(OUT, "results-update.json"), "w"), indent=1)
bad = [r["test"] for r in results if not r["pass"]]
print(f"update: {len(results) - len(bad)}/{len(results)} pass" + (f"  FAILED: {bad}" if bad else ""))
sys.exit(1 if bad else 0)

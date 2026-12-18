"""Instant commands (0.3.2, Joel 17 Dec 2026: "almost instant"). Common spoken commands are done locally in
well under a second, with no Claude call and no screenshot: close / reopen / new / next tab, back, refresh,
copy, paste, undo, minimise, open an app by name, and so on. Anything not recognised here goes to Claude.

Context: "reopen" right after "close 3 tabs" reopens 3 tabs; "again" repeats the last instant command.
Pure functions (match) so it is tested off Windows; run() takes the io/launcher/guard modules.
"""
import re
import time

NUM = {"a": 1, "an": 1, "one": 1, "two": 2, "to": 2, "too": 2, "three": 3, "four": 4, "for": 4, "five": 5,
       "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "all": 0, "both": 2, "those": 0, "the": 1,
       "that": 1, "this": 1, "it": 1, "last": 1, "these": 0}

# app names Whisper tends to mangle -> what to launch
APP_FIX = {
    "claude duet": "Claude", "claude jouet": "Claude", "claude joelle": "Claude", "claude do it": "Claude",
    "claude due": "Claude", "cloud": "Claude", "clawed": "Claude", "claud": "Claude", "claude": "Claude",
    "chrome": "Google Chrome", "google chrome": "Google Chrome", "the browser": "Microsoft Edge",
    "browser": "Microsoft Edge", "edge": "Microsoft Edge", "outlook": "Outlook", "excel": "Excel",
    "word": "Word", "notepad": "Notepad", "note pad": "Notepad", "calculator": "Calculator",
    "file explorer": "File Explorer", "explorer": "File Explorer", "files": "File Explorer",
    "settings": "Settings", "spotify": "Spotify", "teams": "Microsoft Teams", "whatsapp": "WhatsApp",
    "whats app": "WhatsApp", "discord": "Discord", "slack": "Slack", "zoom": "Zoom",
    "terminal": "Terminal", "powershell": "PowerShell", "vs code": "Visual Studio Code",
    "visual studio code": "Visual Studio Code", "task manager": "Task Manager",
}
CLAUDE_NAME = re.compile(r"^(?:claude|claud|cloud|clawed|clode|clod|cloudy|claudia)(?: ?(?:duet|duets|due|do it|duo|"
                         r"jouet|joelle|joel|dueto|dual|jewett|jouette|to it|desktop|app))?$")
SELF_NAMES = re.compile(r"^(jarvis|jervis|travis|charvis|yourself|you)$")

FILLER = re.compile(r"^(?:(?:hey |ok |okay |please |jarvis |can you |could you |would you |just |now |and |then |so )+)")
TAIL = re.compile(r"(?: (?:please|for me|now|thanks|thank you|jarvis))+$")


OPEN_SELF = re.compile(r"^(?:hey |ok |okay |please )*(?:open|launch|start|reopen|re open|search for|find) "
                       r"(?:up )?(?:jarvis|jervis|travis|charvis)$")


def basic(text):
    t = text.lower().replace("’", "'").replace("-", " ")
    t = re.sub(r"[^a-z0-9' ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def norm(text):
    t = basic(text)
    t = FILLER.sub("", t)
    t = TAIL.sub("", t)
    return t.strip()


def _n(word, default=1):
    if word is None:
        return default
    if word.isdigit():
        return max(1, min(int(word), 20))
    return NUM.get(word, default)


def K(keys, repeat=1):
    return {"a": "key", "keys": keys, "repeat": max(1, min(int(repeat), 20))}


SIMPLE = [
    (r"(?:open (?:a )?)?new tab", lambda m, c: ([K("ctrl+t")], "opened a new tab")),
    (r"(?:go to |switch to )?(?:the )?next tab", lambda m, c: ([K("ctrl+Tab")], "next tab")),
    (r"(?:go to |switch to )?(?:the )?(?:previous|last|prior) tab", lambda m, c: ([K("ctrl+shift+Tab")], "previous tab")),
    (r"(?:new|open a new) window", lambda m, c: ([K("ctrl+n")], "opened a new window")),
    (r"(?:go )?back", lambda m, c: ([K("alt+Left")], "went back")),
    (r"(?:go )?forward", lambda m, c: ([K("alt+Right")], "went forward")),
    (r"(?:refresh|reload)(?: (?:the |this )?page)?", lambda m, c: ([K("F5")], "refreshed")),
    (r"copy(?: (?:that|this|it))?", lambda m, c: ([K("ctrl+c")], "copied")),
    (r"paste(?: (?:that|this|it))?", lambda m, c: ([K("ctrl+v")], "pasted")),
    (r"cut(?: (?:that|this|it))?", lambda m, c: ([K("ctrl+x")], "cut")),
    (r"undo(?: (?:that|this|it))?", lambda m, c: ([K("ctrl+z")], "undone")),
    (r"redo(?: (?:that|this|it))?", lambda m, c: ([K("ctrl+y")], "redone")),
    (r"select all", lambda m, c: ([K("ctrl+a")], "selected all")),
    (r"save(?: (?:that|this|it|the file))?", lambda m, c: ([K("ctrl+s")], "saved")),
    (r"(?:minimi[sz]e|hide)(?: (?:this|the|that))?(?: window)?", lambda m, c: ([K("super+Down", 2)], "minimised")),
    (r"(?:maximi[sz]e|full screen|make (?:it|this) (?:big|bigger|full screen))(?: (?:this|the|that))?(?: window)?",
     lambda m, c: ([K("super+Up")], "maximised")),
    (r"(?:show (?:the )?desktop|minimi[sz]e everything)", lambda m, c: ([K("super+d")], "showed the desktop")),
    (r"(?:switch (?:window|windows|app|apps)|alt tab)", lambda m, c: ([K("alt+Tab")], "switched window")),
    (r"scroll (up|down)(?: (?:a bit|a lot|more))?", lambda m, c: ([{"a": "scroll_here", "dir": m.group(1),
                                                                    "amount": 10 if "a lot" in m.group(0) else 5}],
                                                                  f"scrolled {m.group(1)}")),
    (r"(?:go to |scroll to )?(?:the )?(top|bottom)(?: of (?:the )?page)?",
     lambda m, c: ([K("ctrl+Home" if m.group(1) == "top" else "ctrl+End")], f"went to the {m.group(1)}")),
    (r"(?:zoom in|make (?:it|the text) bigger)", lambda m, c: ([K("ctrl+plus")], "zoomed in")),
    (r"(?:zoom out|make (?:it|the text) smaller)", lambda m, c: ([K("ctrl+minus")], "zoomed out")),
    (r"close (?:this |the )?window", lambda m, c: ([K("alt+F4")], "closed the window")),
    (r"(?:mute|unmute)(?: (?:the )?(?:sound|volume|audio))?", lambda m, c: ([K("VolumeMute")], "toggled mute")),
    (r"(?:volume up|turn (?:it|the volume) up|louder)", lambda m, c: ([K("VolumeUp", 5)], "volume up")),
    (r"(?:volume down|turn (?:it|the volume) down|quieter)", lambda m, c: ([K("VolumeDown", 5)], "volume down")),
]
SIMPLE = [(re.compile(r"^" + p + r"$"), f) for p, f in SIMPLE]

CLOSE_TABS = re.compile(r"^close (?:(?:the )?(\w+) )?(?:(?:last|recent|other|open) )?tabs?(?: (?:i (?:just )?opened|you opened))?$")
CLOSE_IT = re.compile(r"^close (?:it|this|that|this one|that one)$")
REOPEN = re.compile(r"^(?:re ?open|bring (?:them |those |the tabs |that |it )?back|undo close|restore|open back up|open again)(?: (?:the |that |those |my |them|it|these )?(\w+)?)?(?: ?(?:tab|tabs|ones|back))*(?: (?:i|you) (?:just )?closed)?$")
OPEN_APP = re.compile(r"^(?:open|launch|start|run|bring up|pull up|go to|switch to) (?:up )?(?:the |my )?(.+?)(?: app| application| program)?$")
TYPE = re.compile(r"^(?:type|write) (?:out )?(.+)$")
AGAIN = re.compile(r"^(?:again|do (?:it|that) again|one more(?: time)?|once more|repeat(?: that)?)$")
# words that make "open X" a job for Claude, not a launch (a file, a site, a search, an email ...)
NOT_AN_APP = re.compile(r"\b(file|folder|document|email|emails|message|website|site|page|link|tab|tabs|search|"
                        r"and|then|with|in|on|from|to|my last|latest|recent|it|that|this|them|those)\b")


class Context:
    """What the last instant commands were, so short follow-ups ("reopen", "again") make sense."""
    def __init__(self):
        self.last = None            # (kind, actions, said, time)
        self.closed_tabs = 0
        self.closed_at = 0.0
        self.history = []           # short lines for Claude: what Jarvis did recently

    def note(self, line):
        self.history = (self.history + [f"{time.strftime('%H:%M')} {line}"])[-8:]

    def recent(self):
        return "\n".join(self.history)


def match(text, ctx=None):
    """Returns (actions, said) for an instant command, or None (give it to Claude)."""
    ctx = ctx or Context()
    if OPEN_SELF.match(basic(text)):
        return [], "I'm already open"
    t = norm(text)
    if not t or len(t.split()) > 9:
        return None
    m = AGAIN.match(t)
    if m:
        if ctx.last and time.time() - ctx.last[3] < 300:
            return ctx.last[1], ctx.last[2] + " again"
        return None
    m = CLOSE_TABS.match(t)
    if m:
        n = _n(m.group(1), 1)
        if n == 0:
            return None                      # "close all tabs" / "close those tabs": let Claude look first
        return [K("ctrl+w", n)], f"closed {n} tab{'s' if n > 1 else ''}"
    if CLOSE_IT.match(t) or t in ("close tab", "close the tab", "close this tab", "close that tab"):
        return [K("ctrl+w")], "closed the tab"
    m = REOPEN.match(t)
    if m:
        w = m.group(1)
        if w in NUM or (w and w.isdigit()):
            n = _n(w, 1)
        else:
            n = 0
        if n == 0:                           # "reopen" / "reopen those tabs" / "reopen them": as many as were closed
            n = ctx.closed_tabs if ctx.closed_tabs and time.time() - ctx.closed_at < 1800 else 1
        if w and w not in NUM and not w.isdigit() and w not in ("tab", "tabs", "ones", "back", "them", "it"):
            return None                      # "reopen outlook" etc.: Claude
        return [K("ctrl+shift+t", n)], f"reopened {n} tab{'s' if n > 1 else ''}"
    for rx, fn in SIMPLE:
        m = rx.match(t)
        if m:
            return fn(m, ctx)
    m = TYPE.match(t)
    if m and len(m.group(1)) < 200:
        return [{"a": "type", "text": text.strip().split(" ", 1)[1] if " " in text.strip() else m.group(1)}], "typed it"
    m = OPEN_APP.match(t)
    if m:
        name = m.group(1).strip()
        if SELF_NAMES.match(name):
            return [], "I'm already open"
        if CLAUDE_NAME.match(name):
            return [{"a": "launch", "name": "Claude"}], "opened Claude"
        if name in APP_FIX:
            return [{"a": "launch", "name": APP_FIX[name]}], f"opened {APP_FIX[name]}"
        if NOT_AN_APP.search(name) or len(name.split()) > 3 or "." in name:
            return None
        return [{"a": "launch", "name": name, "strict": True}], f"opened {name}"
    return None


def remember(ctx, actions, said):
    ctx.last = ("fast", actions, said, time.time())
    for a in actions:
        if a.get("a") == "key" and a.get("keys") == "ctrl+w":
            ctx.closed_tabs = int(a.get("repeat", 1))
            ctx.closed_at = time.time()
    ctx.note(said)


def run(actions, io, launcher, guard, stop=None):
    """Does the actions now. Returns (ok, message). A launch that finds no matching app returns ok=False so the
    caller can hand the sentence to Claude instead of typing it into Start search."""
    for a in actions:
        kind = a.get("a")
        verdict, why = guard.check("key" if kind == "scroll_here" else kind, a, io.foreground_title(),
                                   io.focus_is_password_box())
        if verdict != "ok":
            return False, f"safety guard: {why}"
        if kind == "key":
            io.press_combo(a["keys"], int(a.get("repeat", 1)), stop)
            time.sleep(0.03)
        elif kind == "scroll_here":
            io.scroll(a["dir"], int(a.get("amount", 5)))
        elif kind == "type":
            io.type_text(str(a["text"]), stop)
        elif kind == "launch":
            try:
                launcher.launch(str(a["name"]), None)
            except FileNotFoundError:
                return False, f"no app called {a['name']!r}"
    return True, "ok"

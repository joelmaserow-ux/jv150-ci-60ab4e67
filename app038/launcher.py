"""Open any app on the PC by name, or any file/folder by path.

Order tried for a name:
  1. Start-menu shortcuts (.lnk) for all users and this user, best name match
  2. App Paths in the registry (e.g. "excel", "winword", "chrome")
  3. Store / built-in apps from PowerShell Get-StartApps (Calculator, Settings, Photos ...)
  4. Fallback: Windows key, type the name, Enter (Start menu search)
"""
import difflib
import os
import re
import subprocess

CREATE_NO_WINDOW = 0x08000000


def _norm(s):
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def best_match(query, names, cutoff=0.6):
    """Pick the closest name. Exact > startswith > contains > fuzzy. Returns name or None."""
    q = _norm(query)
    if not q:
        return None
    normed = {n: _norm(n) for n in names}
    for n, nn in normed.items():
        if nn == q:
            return n
    starts = sorted((n for n, nn in normed.items() if nn.startswith(q)), key=len)
    if starts:
        return starts[0]
    contains = sorted((n for n, nn in normed.items() if q in nn.split() or f" {q}" in f" {nn}"), key=len)
    if contains:
        return contains[0]
    close = difflib.get_close_matches(q, list(normed.values()), n=1, cutoff=cutoff)
    if close:
        for n, nn in normed.items():
            if nn == close[0]:
                return n
    return None


def start_menu_shortcuts():
    roots = [os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), r"Microsoft\Windows\Start Menu\Programs"),
             os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs")]
    found = {}
    for root in roots:
        for dirpath, _dirs, files in os.walk(root):
            for f in files:
                if f.lower().endswith((".lnk", ".url")):
                    name = os.path.splitext(f)[0]
                    if re.search(r"\b(uninstall|readme|help|documentation|release notes)\b", name, re.I):
                        continue
                    found.setdefault(name, os.path.join(dirpath, f))
    return found


def app_paths():
    found = {}
    try:
        import winreg
    except ImportError:
        return found
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            k = winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths")
        except OSError:
            continue
        i = 0
        while True:
            try:
                sub = winreg.EnumKey(k, i)
            except OSError:
                break
            i += 1
            try:
                exe = winreg.QueryValue(k, sub)
            except OSError:
                continue
            if exe:
                found.setdefault(os.path.splitext(sub)[0], exe.strip('"'))
    return found


_start_apps_cache = None


def start_apps():
    """Store and built-in apps: {name: AppID}. Cached for the session (PowerShell takes ~1-2 s)."""
    global _start_apps_cache
    if _start_apps_cache is None:
        _start_apps_cache = {}
        try:
            out = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "Get-StartApps | ForEach-Object { $_.Name + \"`t\" + $_.AppID }"],
                capture_output=True, text=True, timeout=20, creationflags=CREATE_NO_WINDOW).stdout
            for line in out.splitlines():
                if "\t" in line:
                    n, a = line.split("\t", 1)
                    _start_apps_cache.setdefault(n.strip(), a.strip())
        except Exception:
            pass
    return _start_apps_cache


def launch(name, start_search=None):
    """Returns a plain sentence saying what was opened (or raises)."""
    lnk = start_menu_shortcuts()
    hit = best_match(name, lnk)
    if hit:
        os.startfile(lnk[hit])
        return f"opened '{hit}' from the Start menu"
    ap = app_paths()
    hit = best_match(name, ap, cutoff=0.8)
    if hit:
        os.startfile(ap[hit])
        return f"opened '{hit}' ({ap[hit]})"
    sa = start_apps()
    hit = best_match(name, sa)
    if hit:
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{sa[hit]}"], creationflags=CREATE_NO_WINDOW)
        return f"opened '{hit}' (Windows app)"
    if start_search:
        start_search(name)
        return f"no exact app found for '{name}'; typed it into Start search and pressed Enter (check the screenshot)"
    raise FileNotFoundError(f"no app called '{name}' found")


def open_path(path):
    p = os.path.expandvars(os.path.expanduser(path.strip().strip('"')))
    if re.match(r"^(https?|mailto):", p, re.I):
        os.startfile(p)
        return f"opened {p}"
    if not os.path.exists(p):
        raise FileNotFoundError(f"not found: {p}")
    os.startfile(p)
    return f"opened {p}"

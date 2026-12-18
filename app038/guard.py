"""Safety guard. Runs before every action. Pure functions so it can be tested off Windows.

Rules (fixed, not configurable from the app):
  1. Any action while the front window looks like a payment / checkout / banking page -> STOP the run.
  2. Typing while the front window looks like a sign-in / password page, or into a password box -> refused.
  3. Typing something that looks like a card number -> refused.
"""
import re

PAYMENT = re.compile(
    r"\b(checkout|check out|payment|payments|pay now|pay with|billing|credit card|debit card|card details|"
    r"paypal|stripe|afterpay|zip ?pay|klarna|apple pay|google pay|bpay|netbank|commbank|westpac|"
    r"anz internet|nab (internet|connect)|internet banking|online banking|place order|buy now|purchase|"
    r"bank transfer|direct debit)\b", re.I)

SIGN_IN = re.compile(
    r"\b(sign ?in|log ?in|login|logon|password|passcode|2fa|two-factor|verification code|"
    r"one-time code|authenticat\w*|credentials|windows security)\b", re.I)


def _luhn(digits):
    total, alt = 0, False
    for d in reversed(digits):
        n = int(d)
        if alt:
            n *= 2
            if n > 9:
                n -= 9
        total += n
        alt = not alt
    return total % 10 == 0


def looks_like_card(text):
    for m in re.finditer(r"(?:\d[ -]?){13,19}", text or ""):
        digits = re.sub(r"\D", "", m.group())
        if 13 <= len(digits) <= 19 and _luhn(digits):
            return True
    return False


INPUT_ACTIONS = {"click", "move", "drag", "scroll", "type", "key", "launch", "open"}


def check(action, inp, title, password_focus):
    """Return (verdict, reason). verdict: 'ok' | 'refuse' (skip this action, tell Claude)
    | 'halt' (stop the whole run)."""
    title = title or ""
    if action in INPUT_ACTIONS and PAYMENT.search(title):
        return "halt", f"the window in front looks like a payment page ({title[:60]!r}); Jarvis never acts on payment pages"
    if action == "type":
        text = (inp or {}).get("text", "")
        if password_focus:
            return "refuse", "the cursor is in a password box; Jarvis never types passwords"
        if SIGN_IN.search(title):
            return "refuse", f"the window in front looks like a sign-in page ({title[:60]!r}); Jarvis never types on sign-in pages, the user signs in"
        if looks_like_card(text):
            return "refuse", "that text looks like a card number; Jarvis never types card numbers"
    return "ok", ""

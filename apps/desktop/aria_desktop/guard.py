"""What this PC allows, whatever the server says.

The API already checks every step. This checks again, here, from rules on this
machine, so a compromised or confused server still cannot reach a window, a
field or an app that is off limits. Nothing in this file depends on Windows.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


class Refused(Exception):
    """This PC will not do that."""


@dataclass(frozen=True)
class App:
    id: str
    exe: str
    processes: tuple[str, ...]          # who may own the window, lower case
    args: tuple[str, ...] = ()
    title: str = ""                     # the title must contain this, if set
    fresh_file: bool = False            # always open a new file of ARIA's own
    browser: bool = False


CATALOGUE: dict[str, App] = {
    a.id: a for a in (
        App("notepad", "notepad.exe", ("notepad.exe",), fresh_file=True),
        App("calculator", "calc.exe", ("applicationframehost.exe", "calculatorapp.exe"), title="Calculator"),
        App("browser", "msedge.exe", ("msedge.exe",), browser=True),
        App("excel", "excel.exe", ("excel.exe",)),
        App("word", "winword.exe", ("winword.exe",)),
    )
}
DEFAULT_APPS = ("notepad", "calculator")

# Never looked at, never touched, even inside an allowed app. ARIA's own
# dashboard is here so she can never press Approve on herself.
_EXCLUDED_TITLE = re.compile(
    r"password|passcode|1password|bitwarden|keepass|lastpass|credential|\.env\b|\.pem\b|id_rsa|secret|"
    r"\bbank|m-?pesa|paypal|wallet|binance|exness|metatrader|\bmt5\b|"
    r"verification code|sign[ -]?in|log[ -]?in|whatsapp|\baria\b|inprivate|incognito",
    re.IGNORECASE,
)
# Folder names ARIA's own files live in would match "aria"; the file name is
# all a title shows, and those start with this.
OWN_FILE = re.compile(r"^\*?note-\d{8}-\d{6}\.txt\b", re.IGNORECASE)

# This PC, the home network and Tailscale: that is where ARIA's controls are.
_EXCLUDED_HOST = re.compile(
    r"^(localhost|127\.|0\.0\.0\.0|\[?::1|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|"
    r"100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.|.*\.ts\.net|.*\.local\b)",
    re.IGNORECASE,
)
_SECRET_FIELD = re.compile(
    r"\b(password|passcode|pin|otp|cvv|cvc|card number|account number|security code|"
    r"verification code|one[- ]time|nywila)\b", re.IGNORECASE)
_SECRET_TEXT = re.compile(
    # A card number, but not the date in the name of ARIA's own notes.
    r"(?<!note-)\b(?:\d[ -]?){13,19}\b|\bsk-[\w-]{16,}|\bAIza[\w-]{20,}|\bgh[pousr]_\w{20,}|-----BEGIN [A-Z ]*PRIVATE KEY|"
    r"\b\w*(?:password|passcode|secret|token|api[_ -]?key|otp|cvv)\w*\s*[:=]\s*\S+", re.IGNORECASE)

KEYS = frozenset({
    "enter", "tab", "escape", "backspace", "delete", "home", "end", "pageup", "pagedown", "up", "down",
    "left", "right", "ctrl+a", "ctrl+c", "ctrl+v", "ctrl+z", "ctrl+y", "ctrl+f", "ctrl+n", "ctrl+t",
    "ctrl+w", "ctrl+s",
})
ACTIONS = frozenset({"open_app", "focus_app", "click", "set_text", "press_key", "scroll", "wait"})


def title_excluded(title: str) -> bool:
    return not OWN_FILE.match(title) and bool(_EXCLUDED_TITLE.search(title))


def host_excluded(address: str) -> bool:
    host = re.sub(r"^[a-z][a-z0-9+.-]*://", "", address.strip(), flags=re.IGNORECASE)
    scheme = address.strip().split(":", 1)[0].lower()
    return scheme in {"file", "javascript", "data", "view-source"} or bool(_EXCLUDED_HOST.match(host))


def app_for_window(allowed: list[str], *, process: str, title: str, own_browser: bool) -> App | None:
    """Which allowed app this window belongs to, or None if ARIA may not see it."""
    if title_excluded(title):
        return None
    for app_id in allowed:
        app = CATALOGUE.get(app_id)
        if app is None or process.lower() not in app.processes:
            continue
        if app.title and app.title.lower() not in title.lower():
            continue
        # His own browser has his logins in it. ARIA only gets the one she opened.
        if app.browser and not own_browser:
            continue
        return app
    return None


def redact(text: str) -> str:
    return _SECRET_TEXT.sub("[hidden]", text)


def check_step(step: dict, allowed: list[str]) -> None:
    """Refuse anything malformed or not allowed here, before touching a window."""
    action = step.get("action")
    if action not in ACTIONS:
        raise Refused(f"'{action}' is not something this PC does")
    if action in ("open_app", "focus_app") and step.get("app") not in allowed:
        raise Refused(f"'{step.get('app')}' is not allowed on this PC")
    if action == "press_key" and step.get("key") not in KEYS:
        raise Refused("that key is not allowed")
    if action == "set_text":
        text = step.get("text")
        if not isinstance(text, str) or len(text) > 4000:
            raise Refused("the text is missing or too long")
        if _SECRET_TEXT.search(text):
            raise Refused("the text looks like a password, key or card number")


# A plain name with a harmless ending: no folder, drive, quote or wildcard, so
# a file dialog cannot be steered to a script, a login item or his other files.
_PLAIN_FILE = re.compile(r"[\w][\w .()-]{0,100}\.(txt|docx|xlsx|csv|pdf)", re.IGNORECASE)
_FILE_NAME_FIELD = re.compile(r"\bfile ?name\b", re.IGNORECASE)
_REPLACES_TEXT = frozenset({"backspace", "delete", "enter", "tab", "ctrl+v"})


def check_dialog_text(*, name: str, dialog: bool, text: str) -> None:
    if _FILE_NAME_FIELD.search(name):
        if not _PLAIN_FILE.fullmatch(text):
            raise Refused("only a plain file name ending in .txt, .docx, .xlsx, .csv or .pdf may go there")
    elif dialog and re.search(r"[\\/:*?\"<>|%]", text):
        raise Refused("ARIA does not type folders or addresses into a dialog")


def check_key(key: str, *, role: str, current: str, last_written: str | None, browser: bool) -> None:
    """With text selected, any of these keys wipes it. His own text is not hers to wipe."""
    if key in _REPLACES_TEXT and role == "Document" and not browser and _not_hers(current, last_written):
        raise Refused("this document has text ARIA did not write")


def _not_hers(current: str, last_written: str | None) -> bool:
    return bool(current.strip()) and current.split() != (last_written or "").split()


def check_typing(*, role: str, name: str, is_password: bool, current: str, last_written: str | None,
                 browser: bool, text: str) -> None:
    if is_password or _SECRET_FIELD.search(name):
        raise Refused("ARIA never fills in passwords, codes or card details")
    # A document is his work. A search box or an address bar is not.
    if role == "Document" and _not_hers(current, last_written):
        raise Refused("this document already has text ARIA did not write")
    if browser and re.search(r"address", name, re.IGNORECASE) and host_excluded(text):
        raise Refused("that address is off limits")

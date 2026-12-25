"""Seeing and operating one authorised window through Windows UI Automation.

Controls are found by what they are, and pressed through the accessibility
interface, so nothing depends on pixels and the mouse never moves. One thread
owns all of this; `stop` may be set from any thread and is checked before every
effect.
"""

from __future__ import annotations

import ctypes
import io
import os
import re
import subprocess
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

import comtypes
import comtypes.client
import win32api
import win32con
import win32gui
import win32process
from PIL import ImageGrab

from aria_desktop import guard
from aria_desktop.guard import Refused

comtypes.client.GetModule("UIAutomationCore.dll")
from comtypes.gen import UIAutomationClient as U  # noqa: E402

_ROLES = {v: k[4:-13] for k, v in vars(U).items() if k.startswith("UIA_") and k.endswith("ControlTypeId")}
_USEFUL = {"Button", "Edit", "Document", "MenuItem", "TabItem", "ListItem", "Hyperlink", "CheckBox", "RadioButton",
           "ComboBox", "Text", "TreeItem", "DataItem", "SplitButton", "Slider", "Header", "HeaderItem"}
_CLICKABLE = _USEFUL - {"Text", "Document", "Edit", "Header"}
_SCROLLBAR = re.compile(r"^(Vertical|Horizontal) (Small|Large) (In|De)crease$|^(Line|Page|Column) (up|down|left|right)$")
MAX_ELEMENTS = 200

_VK = {"enter": 0x0D, "tab": 0x09, "escape": 0x1B, "backspace": 0x08, "delete": 0x2E, "home": 0x24, "end": 0x23,
       "pageup": 0x21, "pagedown": 0x22, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27}
_EXTENDED = {0x2E, 0x24, 0x23, 0x21, 0x22, 0x26, 0x28, 0x25, 0x27}


class Stopped(Exception):
    """The stop was pressed, or he took over, before the step had its effect."""


class LastInput:
    """Has a person touched the mouse or keyboard?

    Asks Windows only WHEN the last input was, never what it was. No keys are
    read, so there is nothing here that could log them.
    """

    class _Info(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

    def __init__(self) -> None:
        self._mine = self.tick()

    def tick(self) -> int:
        info = self._Info(ctypes.sizeof(self._Info), 0)
        ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info))
        return info.dwTime

    def idle_seconds(self) -> float:
        return ((ctypes.windll.kernel32.GetTickCount() - self.tick()) & 0xFFFFFFFF) / 1000

    def settle(self) -> None:
        """Everything up to now is accounted for (it was ARIA, or it is old)."""
        self._mine = self.tick()

    def touched(self) -> bool:
        return self.tick() != self._mine


class Desktop:
    def __init__(self, *, allowed: list[str], home: Path, stop: threading.Event) -> None:
        self.allowed = allowed
        self.home = home
        self.stop = stop
        self.input = LastInput()
        self.target = 0                 # the window ARIA is working in
        self.observation_id = ""
        self._elements: dict[str, tuple] = {}
        self._written: dict[int, str] = {}   # what ARIA put in each window
        self._browser_pid = 0
        self._uia = None

    # ---------- windows ----------

    def _automation(self):
        if self._uia is None:
            comtypes.CoInitialize()
            self._uia = comtypes.client.CreateObject(U.CUIAutomation8, interface=U.IUIAutomation2)
            # A hung program must not hang ARIA.
            self._uia.ConnectionTimeout = 2000
            self._uia.TransactionTimeout = 4000
        return self._uia

    @staticmethod
    def _process(hwnd: int) -> tuple[int, str]:
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        try:
            handle = win32api.OpenProcess(win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        except win32api.error:
            return pid, ""
        try:
            return pid, os.path.basename(win32process.GetModuleFileNameEx(handle, 0))
        except win32api.error:
            return pid, _image_name(handle)
        finally:
            win32api.CloseHandle(handle)

    def app_of(self, hwnd: int) -> guard.App | None:
        """The allowed app a window belongs to right now. Asked before every use."""
        if not hwnd or not win32gui.IsWindow(hwnd) or not win32gui.IsWindowVisible(hwnd):
            return None
        pid, process = self._process(hwnd)
        return guard.app_for_window(self.allowed, process=process, title=win32gui.GetWindowText(hwnd),
                                    own_browser=bool(self._browser_pid) and pid == self._browser_pid)

    def _windows(self, app: guard.App) -> list[int]:
        found: list[int] = []

        def visit(hwnd, _):
            match = self.app_of(hwnd)
            if match is not None and match.id == app.id and win32gui.GetWindowText(hwnd):
                found.append(hwnd)
            return True

        win32gui.EnumWindows(visit, None)
        return found                    # front to back

    def _current(self) -> tuple[int, guard.App | None]:
        if self.target:
            app = self.app_of(self.target)
            if app is not None:
                return self.target, app
        hwnd = win32gui.GetForegroundWindow()
        return hwnd, self.app_of(hwnd)

    # ---------- seeing ----------

    def observe(self) -> dict:
        """The controls and text of the authorised window, or why there are none."""
        self._elements = {}
        self.observation_id = str(uuid.uuid4())
        blank = {"id": self.observation_id, "app": "", "title": "", "elements": []}
        hwnd, app = self._current()
        if app is None:
            return {**blank, "note": "the window in front is not one ARIA may see"}
        uia = self._automation()
        request = uia.CreateCacheRequest()
        for prop in (U.UIA_NamePropertyId, U.UIA_ControlTypePropertyId, U.UIA_IsEnabledPropertyId,
                     U.UIA_IsPasswordPropertyId, U.UIA_IsOffscreenPropertyId):
            request.AddProperty(prop)
        try:
            found = uia.ElementFromHandle(hwnd).FindAllBuildCache(
                U.TreeScope_Descendants, uia.ControlViewCondition, request)
        except comtypes.COMError:
            return {**blank, "note": "the window did not answer"}

        out: list[dict] = []
        address_seen = False
        for i in range(found.Length):
            element = found.GetElement(i)
            role = _ROLES.get(element.CachedControlType, "")
            name = (element.CachedName or "").strip()
            if role not in _USEFUL or element.CachedIsOffscreen or _SCROLLBAR.match(name):
                continue
            if element.CachedIsPassword:
                continue
            if not name and role not in ("Edit", "Document"):
                continue
            # Other tabs and recent files name things she may not open.
            if not app.browser and guard.title_excluded(name):
                continue
            value = self._value(element) if role in ("Edit", "Document", "ComboBox") else ""
            if app.browser and role == "Edit" and "address" in name.lower():
                address_seen = True
                if guard.host_excluded(value):
                    return {**blank, "note": "that page is off limits"}
            if len(out) >= MAX_ELEMENTS:
                continue
            ref = f"e{len(out) + 1}"
            self._elements[ref] = (element, role, name, hwnd)
            out.append({"ref": ref, "role": role, "name": guard.redact(name)[:300],
                        "value": guard.redact(value)[:4000], "enabled": bool(element.CachedIsEnabled)})
        if app.browser and not address_seen:
            # Without an address there is no telling whose page this is.
            self._elements = {}
            return {**blank, "note": "the browser is not showing an address"}
        return {**blank, "app": app.id, "title": guard.redact(win32gui.GetWindowText(hwnd))[:300], "elements": out}

    @staticmethod
    def _value(element) -> str:
        try:
            pattern = element.GetCurrentPattern(U.UIA_ValuePatternId)
            if pattern:
                return pattern.QueryInterface(U.IUIAutomationValuePattern).CurrentValue or ""
            pattern = element.GetCurrentPattern(U.UIA_TextPatternId)
            if pattern:
                text = pattern.QueryInterface(U.IUIAutomationTextPattern)
                return text.DocumentRange.GetText(4000) or ""
        except comtypes.COMError:
            pass
        return ""

    def picture(self) -> bytes | None:
        """A JPEG of the authorised window, in memory only. None if off limits."""
        hwnd, app = self._current()
        if app is None or win32gui.IsIconic(hwnd) or win32gui.GetForegroundWindow() != hwnd:
            return None                 # behind something else, a picture would show that instead
        uia = self._automation()
        secret = uia.CreatePropertyCondition(U.UIA_IsPasswordPropertyId, True)
        if uia.ElementFromHandle(hwnd).FindFirst(U.TreeScope_Descendants, secret):
            return None
        screen = self.observe()
        if not screen["app"] or "[hidden]" in str(screen["elements"]):
            return None
        image = ImageGrab.grab(bbox=win32gui.GetWindowRect(hwnd), all_screens=True).convert("RGB")
        if win32gui.GetForegroundWindow() != hwnd or self.app_of(hwnd) is None:
            return None                 # something came in front while it was taken
        image.thumbnail((1280, 1280))
        out = io.BytesIO()
        image.save(out, "JPEG", quality=70)
        return out.getvalue()

    # ---------- acting ----------

    def _go(self) -> None:
        """The last check before any effect."""
        if self.stop.is_set():
            raise Stopped("stopped")
        if self.input.touched():
            raise Stopped("taken_over")

    def perform(self, step: dict, observation_id: str) -> str:
        guard.check_step(step, self.allowed)
        action = step["action"]
        if action == "wait":
            until = time.monotonic() + min(float(step["seconds"]), 5)
            while time.monotonic() < until:
                self._go()
                time.sleep(0.05)
            return "waited"
        self._go()
        if action == "open_app":
            return self._open(guard.CATALOGUE[step["app"]])
        if action == "focus_app":
            windows = self._windows(guard.CATALOGUE[step["app"]])
            if not windows:
                raise Refused(f"no {step['app']} window that ARIA may use is open")
            self.target = windows[0]
            self._bring_forward(self.target)
            return f"using {win32gui.GetWindowText(self.target)}"

        if observation_id != self.observation_id:
            raise Refused("the screen changed since ARIA last looked")
        if action == "press_key":
            return self._press(step["key"])

        element, role, name, hwnd = self._element(step["ref"])
        if action == "click":
            return self._click(element, role, name)
        if action == "scroll":
            pattern = element.GetCurrentPattern(U.UIA_ScrollPatternId)
            if not pattern:
                raise Refused(f"'{name}' does not scroll")
            amount = U.ScrollAmount_LargeIncrement if step["direction"] == "down" else U.ScrollAmount_LargeDecrement
            pattern.QueryInterface(U.IUIAutomationScrollPattern).Scroll(U.ScrollAmount_NoAmount, amount)
            return f"scrolled {step['direction']}"
        return self._set_text(element, role, name, hwnd, step["text"])

    def _element(self, ref: str) -> tuple:
        entry = self._elements.get(ref)
        if entry is None:
            raise Refused(f"{ref} is not on the screen")
        element, role, name, hwnd = entry
        if self.app_of(hwnd) is None:
            raise Refused("that window is not one ARIA may use any more")
        try:
            same = _ROLES.get(element.CurrentControlType) == role and (element.CurrentName or "").strip() == name
        except comtypes.COMError:
            same = False
        if not same:
            raise Refused("that control changed since ARIA last looked")
        if not element.CurrentIsEnabled:
            raise Refused(f"'{name}' is disabled")
        return entry

    def _open(self, app: guard.App) -> str:
        args = [app.exe, *app.args]
        expected = ""
        if app.fresh_file:
            # Notepad brings back whatever was open last time, which may be his
            # secrets. A new file of ARIA's own is what must end up in front.
            folder = self.home / "documents"
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"note-{datetime.now():%Y%m%d-%H%M%S}.txt"
            path.touch(exist_ok=False)
            args.append(str(path))
            expected = path.name
        if app.browser:
            # A profile of ARIA's own: none of his logins, history or cookies.
            args = [_edge(), f"--user-data-dir={self.home / 'browser'}", "--no-first-run",
                    "--no-default-browser-check", "--new-window", "about:blank"]
        before = set(self._windows(app)) if not (expected or app.browser) else set()
        self._go()
        process = subprocess.Popen(args, close_fds=True)
        if app.browser and not (self._browser_pid and win32gui_has_window(self._browser_pid)):
            self._browser_pid = process.pid
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if self.stop.is_set():
                raise Stopped("stopped")
            windows = self._windows(app)
            if expected:
                windows = [w for w in windows if expected.lower() in win32gui.GetWindowText(w).lower()]
            fresh = [w for w in windows if w not in before]
            if fresh:
                self.target = fresh[0]
                self._written.pop(self.target, None)
                self._bring_forward(self.target)
                return f"opened {win32gui.GetWindowText(self.target)}"
            time.sleep(0.15)
        # Some apps reuse the window they already have.
        if before and self._windows(app):
            self.target = self._windows(app)[0]
            return f"using {win32gui.GetWindowText(self.target)}"
        raise Refused(f"{app.id} did not open a window ARIA may use")

    def _bring_forward(self, hwnd: int) -> None:
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        try:
            self._automation().ElementFromHandle(hwnd).SetFocus()
            win32gui.SetForegroundWindow(hwnd)
        except (comtypes.COMError, win32gui.error):
            pass                        # Windows may refuse; only keys need it, and they check

    def _click(self, element, role: str, name: str) -> str:
        if role not in _CLICKABLE:
            raise Refused(f"'{name}' is not something to click")
        for pattern_id, interface, method in (
            (U.UIA_InvokePatternId, U.IUIAutomationInvokePattern, "Invoke"),
            (U.UIA_TogglePatternId, U.IUIAutomationTogglePattern, "Toggle"),
            (U.UIA_SelectionItemPatternId, U.IUIAutomationSelectionItemPattern, "Select"),
            (U.UIA_ExpandCollapsePatternId, U.IUIAutomationExpandCollapsePattern, "Expand"),
        ):
            pattern = element.GetCurrentPattern(pattern_id)
            if pattern:
                self._go()
                getattr(pattern.QueryInterface(interface), method)()
                time.sleep(0.25)
                return f"clicked {guard.redact(name)}"
        raise Refused(f"'{name}' cannot be pressed through accessibility")

    def _set_text(self, element, role: str, name: str, hwnd: int, text: str) -> str:
        if role not in ("Edit", "Document", "ComboBox"):
            raise Refused(f"'{name}' does not take text")
        app = self.app_of(hwnd)
        guard.check_typing(role=role, name=name, is_password=bool(element.CurrentIsPassword),
                           current=self._value(element), last_written=self._written.get(hwnd),
                           browser=bool(app and app.browser), text=text)
        guard.check_dialog_text(name=name, dialog=win32gui.GetClassName(hwnd) == "#32770", text=text)
        pattern = element.GetCurrentPattern(U.UIA_ValuePatternId)
        value = pattern.QueryInterface(U.IUIAutomationValuePattern) if pattern else None
        self._go()
        if value is not None and not value.CurrentIsReadOnly:
            value.SetValue(text)
        else:
            self._type(element, hwnd, text)
        if role == "Document":
            self._written[hwnd] = text
        time.sleep(0.15)
        if _flat(self._value(element)) != _flat(text):
            raise RuntimeError("the text did not arrive as written")
        return f"wrote {len(text)} characters"

    def _type(self, element, hwnd: int, text: str) -> None:
        """Keystrokes, for controls that do not accept a value directly."""
        self._bring_forward(hwnd)
        element.SetFocus()
        time.sleep(0.1)
        self._chord([0x11, 0x41], hwnd)       # select what is there, so this replaces it
        for char in text.replace("\r\n", "\n"):
            self._require_front(hwnd)
            self._go()
            if char == "\n":
                self._chord([0x0D], hwnd)
            else:
                _send_unicode(char)
                self.input.settle()
            time.sleep(0.004)

    def _require_front(self, hwnd: int) -> None:
        if win32gui.GetForegroundWindow() != hwnd or self.app_of(hwnd) is None:
            raise Refused("another window is in front, so keys would go to the wrong place")

    def _press(self, key: str) -> str:
        hwnd, app = self._current()
        if app is None:
            raise Refused("no authorised window")
        self._bring_forward(hwnd)
        time.sleep(0.1)
        try:
            focused = self._automation().GetFocusedElement()
            role, current = _ROLES.get(focused.CurrentControlType, ""), self._value(focused)
        except (comtypes.COMError, ValueError):
            role, current = "", ""          # nothing has the focus
        guard.check_key(key, role=role, current=current, last_written=self._written.get(hwnd), browser=app.browser)
        codes = [0x11, ord(key[-1].upper())] if key.startswith("ctrl+") else [_VK[key]]
        self._chord(codes, hwnd)
        time.sleep(0.25)
        return f"pressed {key}"

    def _chord(self, codes: list[int], hwnd: int) -> None:
        self._require_front(hwnd)
        self._go()
        for code in codes:
            win32api.keybd_event(code, 0, win32con.KEYEVENTF_EXTENDEDKEY if code in _EXTENDED else 0, 0)
        for code in reversed(codes):
            flags = win32con.KEYEVENTF_KEYUP | (win32con.KEYEVENTF_EXTENDEDKEY if code in _EXTENDED else 0)
            win32api.keybd_event(code, 0, flags, 0)
        time.sleep(0.03)
        self.input.settle()


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _image_name(handle) -> str:
    size = ctypes.c_uint(1024)
    buffer = ctypes.create_unicode_buffer(size.value)
    ok = ctypes.windll.kernel32.QueryFullProcessImageNameW(int(handle), 0, buffer, ctypes.byref(size))
    return os.path.basename(buffer.value) if ok else ""


def _edge() -> str:
    for base in ("ProgramFiles(x86)", "ProgramFiles"):
        path = Path(os.environ.get(base, "")) / "Microsoft/Edge/Application/msedge.exe"
        if path.is_file():
            return str(path)
    raise Refused("Microsoft Edge is not installed")


def win32gui_has_window(pid: int) -> bool:
    found = []

    def visit(hwnd, _):
        if win32gui.IsWindowVisible(hwnd) and win32process.GetWindowThreadProcessId(hwnd)[1] == pid:
            found.append(hwnd)
        return True

    win32gui.EnumWindows(visit, None)
    return bool(found)


class _KeyInput(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort), ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong), ("dwExtraInfo", ctypes.c_void_p)]


class _InputUnion(ctypes.Union):
    # The mouse member is the largest; its size decides the size of INPUT.
    _fields_ = [("ki", _KeyInput), ("_mouse", ctypes.c_byte * 32)]


class _Input(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("u", _InputUnion)]


def _send_unicode(char: str) -> None:
    units = [int.from_bytes(char.encode("utf-16-le")[i:i + 2], "little")
             for i in range(0, len(char.encode("utf-16-le")), 2)]
    events = [_Input(1, _InputUnion(ki=_KeyInput(0, unit, 0x0004 | up, 0, None))) for unit in units for up in (0, 2)]
    array = (_Input * len(events))(*events)
    if ctypes.windll.user32.SendInput(len(events), array, ctypes.sizeof(_Input)) != len(events):
        raise RuntimeError("Windows blocked the keystroke")

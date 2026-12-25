"""The tray icon and the hotkeys, in a hidden window of their own.

One shows the panel, one talks to ARIA or cuts her off, and one is the emergency
stop: Windows delivers them whatever program is in front. A combination another
program has taken never arrives, so each has others to fall back on, and the
panel shows the ones that work.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

import win32api
import win32con
import win32gui

logger = logging.getLogger("aria.desktop")
_NOTIFY = win32con.WM_USER + 20
_SHOW, _STOP, _QUIT, _TALK = 1, 2, 3, 4
_CTRL_ALT = win32con.MOD_CONTROL | win32con.MOD_ALT
_KEYS = {_SHOW: "A", _STOP: "SXQ", _TALK: "VZ"}


class Tray(threading.Thread):
    def __init__(self, *, show: Callable, stop: Callable, leave: Callable, talk: Callable) -> None:
        super().__init__(daemon=True, name="tray")
        self._calls = {_SHOW: show, _STOP: stop, _QUIT: leave, _TALK: talk}
        self.hotkeys: dict[int, str] = {}         # what to press; "" if nothing was free
        self.ready = threading.Event()
        self.hwnd = 0

    def run(self) -> None:
        klass = win32gui.WNDCLASS()
        klass.lpszClassName = "AriaCompanionTray"
        klass.hInstance = win32api.GetModuleHandle(None)
        klass.lpfnWndProc = {
            _NOTIFY: self._icon, win32con.WM_HOTKEY: self._hotkey, win32con.WM_COMMAND: self._command,
            win32con.WM_DESTROY: self._destroy,
        }
        self.hwnd = win32gui.CreateWindow(win32gui.RegisterClass(klass), "ARIA companion", 0, 0, 0, 0, 0, 0, 0,
                                          klass.hInstance, None)
        icon = win32gui.LoadIcon(0, win32con.IDI_SHIELD if hasattr(win32con, "IDI_SHIELD") else 32518)
        win32gui.Shell_NotifyIcon(win32gui.NIM_ADD, (
            self.hwnd, 0, win32gui.NIF_ICON | win32gui.NIF_MESSAGE | win32gui.NIF_TIP, _NOTIFY, icon, "ARIA: off"))
        for number, letters in _KEYS.items():
            self.hotkeys[number] = self._register(number, letters)
        self.ready.set()
        win32gui.PumpMessages()

    def _register(self, number: int, letters: str) -> str:
        for extra, name in ((0, "Ctrl+Alt+"), (win32con.MOD_SHIFT, "Ctrl+Alt+Shift+")):
            for letter in letters:
                try:
                    win32gui.RegisterHotKey(self.hwnd, number, _CTRL_ALT | extra, ord(letter))
                    return name + letter
                except win32gui.error:
                    logger.warning("%s%s is taken by another program", name, letter)
        return ""

    @property
    def stop_key(self) -> str:
        return self.hotkeys.get(_STOP, "")

    @property
    def talk_key(self) -> str:
        return self.hotkeys.get(_TALK, "")

    @property
    def show_key(self) -> str:
        return self.hotkeys.get(_SHOW, "")

    def tell(self, text: str) -> None:
        if self.hwnd:
            win32gui.Shell_NotifyIcon(win32gui.NIM_MODIFY, (self.hwnd, 0, win32gui.NIF_TIP, 0, 0, text[:120]))

    def close(self) -> None:
        if self.hwnd:
            win32gui.PostMessage(self.hwnd, win32con.WM_CLOSE, 0, 0)

    def _hotkey(self, hwnd, message, wparam, lparam):
        self._calls[wparam]()
        return 0

    def _command(self, hwnd, message, wparam, lparam):
        call = self._calls.get(win32api.LOWORD(wparam))
        if call:
            call()
        return 0

    def _icon(self, hwnd, message, wparam, lparam):
        if lparam == win32con.WM_LBUTTONUP:
            self._calls[_SHOW]()
        elif lparam == win32con.WM_RBUTTONUP:
            menu = win32gui.CreatePopupMenu()
            for number, label in ((_SHOW, "Show panel"), (_TALK, "Talk to ARIA"), (_STOP, "EMERGENCY STOP"), (_QUIT, "Quit")):
                win32gui.AppendMenu(menu, win32con.MF_STRING, number, label)
            win32gui.SetForegroundWindow(hwnd)
            win32gui.TrackPopupMenu(menu, win32con.TPM_LEFTALIGN, *win32gui.GetCursorPos(), 0, hwnd, None)
            win32gui.PostMessage(hwnd, win32con.WM_NULL, 0, 0)
        return 0

    def _destroy(self, hwnd, message, wparam, lparam):
        win32gui.Shell_NotifyIcon(win32gui.NIM_DELETE, (hwnd, 0))
        win32gui.PostQuitMessage(0)
        return 0

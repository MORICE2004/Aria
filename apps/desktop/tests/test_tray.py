import win32con
import win32gui

from aria_desktop.tray import Tray


def tray(monkeypatch, taken):
    given = []

    def register(hwnd, number, mods, key):
        name = ("shift+" if mods & win32con.MOD_SHIFT else "") + chr(key)
        if name in taken:
            raise win32gui.error(1409, "RegisterHotKey", "already registered")
        given.append((number, name))

    monkeypatch.setattr(win32gui, "RegisterHotKey", register)
    t = Tray(show=None, stop=None, leave=None, talk=None)
    t.hotkeys = {n: t._register(n, letters) for n, letters in __import__("aria_desktop.tray", fromlist=["_KEYS"])._KEYS.items()}
    return t


def test_the_stop_key_falls_back_when_another_program_has_it(monkeypatch):
    assert tray(monkeypatch, set()).stop_key == "Ctrl+Alt+S"
    assert tray(monkeypatch, {"S"}).stop_key == "Ctrl+Alt+X"
    assert tray(monkeypatch, {"S", "X", "Q"}).stop_key == "Ctrl+Alt+Shift+S"


def test_a_key_that_could_not_be_had_is_not_promised(monkeypatch):
    assert tray(monkeypatch, {p + k for p in ("", "shift+") for k in "SXQ"}).stop_key == ""

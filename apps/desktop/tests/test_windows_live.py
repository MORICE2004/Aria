"""Real windows, real UI Automation, on this PC.

Skipped unless ARIA_LIVE_DESKTOP=1, because it opens windows and needs nobody
at the keyboard: touching the mouse is supposed to make these fail.
"""

import os
import subprocess
import threading
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("ARIA_LIVE_DESKTOP") != "1", reason="set ARIA_LIVE_DESKTOP=1")

import win32con  # noqa: E402
import win32gui  # noqa: E402

from aria_desktop import guard, windows  # noqa: E402
from aria_desktop.guard import App, Refused  # noqa: E402
from aria_desktop.windows import Desktop, Stopped  # noqa: E402


@pytest.fixture
def desk(tmp_path, monkeypatch):
    monkeypatch.setitem(guard.CATALOGUE, "sandbox", App("sandbox", "", ("pwsh.exe", "powershell.exe"),
                                                        title="Sandbox Window"))
    d = Desktop(allowed=["sandbox", "notepad"], home=tmp_path, stop=threading.Event())
    for _ in range(80):             # someone may be using this PC; give way to them
        if d.input.idle_seconds() > 2:
            break
        time.sleep(0.5)
    else:
        pytest.skip("this PC is in use")
    d.input.settle()
    return d


@pytest.fixture
def sandbox(desk):
    p = subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                          str(Path(__file__).with_name("test_app.ps1"))], creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        for _ in range(100):
            if desk._windows(guard.CATALOGUE["sandbox"]):
                break
            time.sleep(0.2)
        desk.input.settle()
        desk.perform({"action": "focus_app", "app": "sandbox"}, "")
        yield desk
    finally:
        p.kill()


def ref(screen, name):
    return next(e["ref"] for e in screen["elements"] if e["name"] == name)


def test_reads_fills_and_presses(sandbox):
    screen = sandbox.observe()
    assert screen["app"] == "sandbox"
    sandbox.perform({"action": "set_text", "ref": ref(screen, "Your name"), "text": "Morice"}, screen["id"])
    sandbox.perform({"action": "click", "ref": ref(screen, "Greet")}, screen["id"])
    assert "Hello Morice" in str(sandbox.observe())


def test_a_password_box_is_not_reported_at_all(sandbox):
    screen = str(sandbox.observe())
    assert "Door code" not in screen and "hunter2" not in screen
    assert sandbox.picture() is None


def test_a_step_from_an_old_look_is_refused(sandbox):
    old = sandbox.observe()
    sandbox.observe()
    with pytest.raises(Refused):
        sandbox.perform({"action": "click", "ref": ref(old, "Greet")}, old["id"])


def test_stop_and_takeover_prevent_the_effect(sandbox, monkeypatch):
    screen = sandbox.observe()
    step = {"action": "click", "ref": ref(screen, "Greet")}
    sandbox.stop.set()
    with pytest.raises(Stopped, match="stopped"):
        sandbox.perform(step, screen["id"])
    sandbox.stop.clear()
    monkeypatch.setattr(sandbox.input, "touched", lambda: True)
    with pytest.raises(Stopped, match="taken_over"):
        sandbox.perform(step, screen["id"])
    assert "Nothing yet" in str(sandbox.observe())


def test_a_wait_is_interrupted_at_once(sandbox):
    threading.Timer(0.3, sandbox.stop.set).start()
    began = time.monotonic()
    with pytest.raises(Stopped):
        sandbox.perform({"action": "wait", "seconds": 5}, "")
    assert time.monotonic() - began < 0.6


def test_notepad_opens_on_a_file_of_arias_own(desk):
    desk.input.settle()
    desk.perform({"action": "open_app", "app": "notepad"}, "")
    hwnd = desk.target
    title = win32gui.GetWindowText(hwnd)
    assert guard.OWN_FILE.match(title), title
    screen = desk.observe()
    doc = next(e for e in screen["elements"] if e["role"] == "Document")
    assert doc["value"].strip() == ""
    greeting = "Habari! ARIA hapa.\nThis is a short greeting."
    began = time.monotonic()
    desk.perform({"action": "set_text", "ref": doc["ref"], "text": greeting}, screen["id"])
    print("typing took", round(time.monotonic() - began, 2), "s")
    after = next(e for e in desk.observe()["elements"] if e["role"] == "Document")
    assert windows._flat(after["value"]) == windows._flat(greeting)
    assert not any(guard.title_excluded(e["name"]) for e in desk.observe()["elements"])
    # Undo, so Notepad does not keep the test text: leaves the empty test file.
    desk.perform({"action": "set_text", "ref": after["ref"], "text": ""}, desk.observation_id)

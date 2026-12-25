"""This PC's own rules. No windows are opened."""

import pytest

from aria_desktop import guard
from aria_desktop.guard import Refused

ALLOWED = ["notepad", "browser"]


def window(process="notepad.exe", title="note-20261224-101112.txt - Notepad", own_browser=False, allowed=ALLOWED):
    return guard.app_for_window(allowed, process=process, title=title, own_browser=own_browser)


def test_an_allowed_window_is_recognised():
    assert window().id == "notepad"


@pytest.mark.parametrize("title", [
    ".env - Notepad", "WhatsApp Chat with Someone.txt - Notepad", "passwords.txt - Notepad", "CRDB Bank",
    "Sign in to your account", "ARIA - Command Center", "M-Pesa statement", "[InPrivate]", "server.pem - Notepad",
])
def test_sensitive_windows_are_invisible_even_in_an_allowed_app(title):
    assert window(title=title) is None


def test_a_hostile_title_cannot_pass_as_one_of_arias_files():
    assert window(title="passwords note-20261224-101112.txt - Notepad") is None


def test_other_apps_and_his_own_browser_are_invisible():
    assert window(process="slack.exe", title="general") is None
    assert window(process="notepad.exe", allowed=["calculator"]) is None
    assert window(process="msedge.exe", title="University of Dar es Salaam") is None
    assert window(process="msedge.exe", title="University of Dar es Salaam", own_browser=True).id == "browser"


@pytest.mark.parametrize("address", [
    "http://localhost:3000/computer", "127.0.0.1:8000", "192.168.10.2:3000", "http://100.101.102.103:3000",
    "https://pc.tail1234.ts.net", "file:///C:/Users", "javascript:alert(1)", "view-source:https://x.y", "[::1]:3000",
])
def test_arias_own_controls_and_local_files_are_off_limits_in_the_browser(address):
    assert guard.host_excluded(address)


@pytest.mark.parametrize("address", ["https://www.udsm.ac.tz", "udsm.ac.tz/admissions", "https://100.com", "about:blank"])
def test_ordinary_sites_are_fine(address):
    assert not guard.host_excluded(address)


@pytest.mark.parametrize("step", [
    {"action": "run_shell", "command": "dir"},
    {"action": "open_app", "app": "excel"},
    {"action": "open_app", "app": "cmd.exe"},
    {"action": "press_key", "key": "win+r"},
    {"action": "set_text", "ref": "e1", "text": "password: hunter2"},
    {"action": "set_text", "ref": "e1", "text": "sk-ant-" + "a" * 40},
    {"action": "set_text", "ref": "e1", "text": "x" * 5000},
    {"action": "set_text", "ref": "e1", "text": None},
    {},
])
def test_a_compromised_server_is_refused(step):
    with pytest.raises(Refused):
        guard.check_step(step, ALLOWED)


def typing(**kw):
    base = dict(role="Document", name="Text editor", is_password=False, current="", last_written=None,
                browser=False, text="hello")
    guard.check_typing(**{**base, **kw})


def test_his_own_text_is_never_replaced():
    typing()
    typing(current="hello", last_written="hello")
    with pytest.raises(Refused):
        typing(current="my thesis")
    with pytest.raises(Refused):
        typing(current="hello and his edit", last_written="hello")


def test_password_fields_and_local_addresses_are_refused():
    with pytest.raises(Refused):
        typing(role="Edit", name="Box", is_password=True)
    with pytest.raises(Refused):
        typing(role="Edit", name="Verification code")
    with pytest.raises(Refused):
        typing(role="Edit", name="Address and search bar", browser=True, text="localhost:3000")


def test_secrets_on_screen_are_hidden():
    seen = guard.redact("ARIA_PASSWORD=harbour x\nGEMINI_API_KEY=abc123\ncard 4111 1111 1111 1111\nhello")
    assert "harbour" not in seen and "abc123" not in seen and "4111" not in seen and "hello" in seen


def test_the_name_of_her_own_note_is_not_taken_for_a_card_number():
    assert guard.redact("note-20261224-101112.txt") == "note-20261224-101112.txt"
    assert "4111" not in guard.redact("note 4111111111111111")


@pytest.mark.parametrize("text", [
    r"C:\\Users\\x\\Startup\\a.txt", "../a.txt", "run.bat", "a.txt.cmd", '"a.txt" "b.txt"', "%TEMP%.txt", "a.txt:x", "notes",
])
def test_a_file_dialog_only_takes_a_plain_file_name(text):
    with pytest.raises(Refused):
        guard.check_dialog_text(name="File name:", dialog=True, text=text)


def test_an_ordinary_file_name_and_other_fields_still_work():
    guard.check_dialog_text(name="File name:", dialog=True, text="Budget 2026.xlsx")
    guard.check_dialog_text(name="Find", dialog=True, text="total")
    guard.check_dialog_text(name="Address and search bar", dialog=False, text="https://example.com/a")
    with pytest.raises(Refused):
        guard.check_dialog_text(name="Address", dialog=True, text=r"C:\\Windows")


@pytest.mark.parametrize("key", ["backspace", "delete", "enter", "ctrl+v"])
def test_no_key_wipes_a_document_he_wrote(key):
    with pytest.raises(Refused):
        guard.check_key(key, role="Document", current="my thesis", last_written=None, browser=False)
    guard.check_key(key, role="Document", current="hers", last_written="hers", browser=False)
    guard.check_key(key, role="Document", current="https://example.com", last_written=None, browser=True)
    guard.check_key("down", role="Document", current="my thesis", last_written=None, browser=False)

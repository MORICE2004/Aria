"""The pairing page shown to MORICE when he links a WhatsApp device.

The script lives in scripts/ with a dashed filename, so it is loaded by path.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "scripts" / "render-whatsapp-qr.py"


def _load():
    spec = importlib.util.spec_from_file_location("render_whatsapp_qr", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_page_refreshes_itself_and_shows_an_image():
    renderer = _load()
    html = renderer.render_page("2@fake-pairing-payload", linked=False, role="sender")
    assert f'http-equiv="refresh" content="{renderer.RELOAD_SECONDS}"' in html
    assert renderer.RELOAD_SECONDS < 20  # WhatsApp rotates the code about every 20 s
    assert "<svg" in html
    assert "<?xml" not in html  # a declaration mid-body breaks the page


def test_sender_page_does_not_tell_him_to_use_the_demo_number():
    renderer = _load()
    html = renderer.render_page("2@fake", linked=False, role="sender")
    assert "send FROM" in html
    assert "allowlist" in html
    assert "demo number" not in html


def test_observer_page_keeps_the_demo_number_advice():
    renderer = _load()
    html = renderer.render_page("2@fake", linked=False, role="observer")
    assert "demo number" in html


def test_waiting_and_linked_states_render_no_code():
    renderer = _load()
    waiting = renderer.render_page(None, linked=False, role="sender")
    linked = renderer.render_page(None, linked=True, role="sender")
    assert "<svg" not in waiting and "Waiting for a code" in waiting
    assert "<svg" not in linked and "Linked." in linked

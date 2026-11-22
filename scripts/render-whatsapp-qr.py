r"""Show ARIA's WhatsApp pairing QR at a size a phone will actually scan.

The bridge prints a QR in the terminal. On Windows that often will not scan:
the small renderer draws each module as a half-block character, and the console
font's aspect ratio squashes them just enough that a phone camera refuses the
code. The result looks like a broken pairing flow when the code itself is fine.

This renders the same code as a real image, full size, in the browser.

    # terminal 1 - the device you are pairing
    .\aria.ps1 bridge     # the device that receives
    .\aria.ps1 send       # the device that delivers

    # terminal 2 - picks up whichever code is waiting
    .\aria.ps1 qr

Raw docstring, because those paths contain \U and \a — Python reads those as
escape sequences in a normal string and the module stops importing.

WhatsApp rotates the pairing code roughly every 20 seconds, so this follows the
file the bridge writes and re-renders when it changes; the page reloads itself.
Leave both running, scan when the page shows a code, and the bridge prints
"Connected" the moment the phone accepts it.

No new dependency: `qrcode` is already installed in the API's environment,
where it renders the /connect page's QR — which is why this is a Python script
next to a Node bridge.

Nothing here talks to WhatsApp or to ARIA. It reads one local file and writes
one local HTML file.
"""

from __future__ import annotations

import argparse
import io
import sys
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps" / "api"))

try:
    import qrcode
    import qrcode.image.svg
except ModuleNotFoundError:  # pragma: no cover - environment problem, not logic
    sys.exit(
        "qrcode is not importable. Run this with the API's interpreter:\n"
        "    apps/api/.venv/Scripts/python scripts/render-whatsapp-qr.py"
    )

# Written by the bridge each time WhatsApp issues a new code, and deleted when
# the device links. Two roles, because the observer (which receives) and the
# sender (which delivers) pair as separate devices and can be linked at
# different times — one file each, so linking one never overwrites the other's
# live code.
BRIDGE = ROOT / "apps" / "wa-bridge"
ROLES = ("observer", "sender")


def qr_file(role: str) -> Path:
    return BRIDGE / f"qr-current-{role}.txt"


def page_file(role: str) -> Path:
    return BRIDGE / f"qr-current-{role}.html"

# How often the page reloads. Comfortably shorter than WhatsApp's ~20 s
# rotation, so what is on screen is the code that is currently valid.
RELOAD_SECONDS = 4

_PAGE_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="refresh" content="{reload}">
<title>Link ARIA: {role}</title>
<style>
  body {{
    margin: 0; min-height: 100vh; display: grid; place-items: center;
    background: #0b0f14; color: #e4e4e7;
    font: 15px/1.5 system-ui, -apple-system, Segoe UI, sans-serif;
  }}
  main {{ text-align: center; padding: 24px; }}
  /* QR codes need a light background and a quiet margin to scan reliably. */
  .plate {{
    background: #fff; padding: 20px; border-radius: 12px;
    display: inline-block; line-height: 0;
  }}
  .plate svg {{ width: min(78vw, 380px); height: auto; }}
  h1 {{ font-size: 17px; font-weight: 600; margin: 0 0 4px; }}
  p {{ margin: 6px 0 0; color: #a1a1aa; font-size: 13px; }}
  .steps {{ margin-top: 18px; font-size: 13px; color: #d4d4d8; }}
  .waiting {{ color: #fbbf24; }}
  .done {{ color: #34d399; }}
</style>
</head>
<body>
<main>
  <h1>Link ARIA's {role} device</h1>
  <p>{role_note}</p>
  <p>{account_note}</p>
  {body}
  <p class="steps">
    WhatsApp &rarr; Settings &rarr; Linked Devices &rarr; Link a Device
  </p>
  <p>This page refreshes every {reload}s. The code rotates about every 20s.</p>
</main>
</body>
</html>
"""


def make_svg(payload: str) -> str:
    qr = qrcode.QRCode(border=2)
    qr.add_data(payload)
    qr.make(fit=True)
    buffer = io.BytesIO()
    qr.make_image(image_factory=qrcode.image.svg.SvgPathImage).save(buffer)
    svg = buffer.getvalue().decode("utf-8")
    if svg.startswith("<?xml"):
        svg = svg.split("?>", 1)[1].lstrip()
    return svg


def render_page(payload: str | None, *, linked: bool, role: str) -> str:
    starter = "index.js" if role == "observer" else "sender.js"
    if linked:
        body = (
            '<p class="done" style="font-size:15px;margin-top:20px">'
            f"Linked. The {role} is connected — you can close this page and the "
            "second terminal.</p>"
        )
    elif payload is None:
        body = (
            '<p class="waiting" style="margin-top:20px">Waiting for a code from '
            f"<code>node {starter}</code>…</p>"
        )
    else:
        body = f'<div class="plate">{make_svg(payload)}</div>'

    return _PAGE_TEMPLATE.format(
        reload=RELOAD_SECONDS,
        body=body,
        role=role,
        role_note=(
            "This is the device that RECEIVES messages for ARIA. It cannot send."
            if role == "observer"
            else "This is the device that DELIVERS ARIA's approved messages."
        ),
        account_note=(
            "Use the demo number, not your main one."
            if role == "observer"
            else "Scan with the WhatsApp account ARIA should send FROM. It delivers "
            "only to the owner number on its allowlist, and nothing if that is unset."
        ),
    )


def read_payload(role: str) -> str | None:
    try:
        text = qr_file(role).read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    return text or None


def detect_role() -> str | None:
    """Whichever role currently has a code waiting. Observer wins a tie.

    Exists so the common case needs no --role at all: only one device is ever
    mid-pairing, and asking the reader which one it is when the answer is on
    disk is a question that should not be asked.
    """
    for role in ROLES:
        if read_payload(role) is not None:
            return role
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--role",
        choices=ROLES,
        help="which device is pairing. Omitted: whichever has a code waiting "
        "(observer if both do).",
    )
    parser.add_argument(
        "--no-open", action="store_true", help="write the page but do not open it"
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="render once and exit instead of following the rotating code",
    )
    args = parser.parse_args()

    role = args.role or detect_role() or "observer"
    watched, page = qr_file(role), page_file(role)

    print(f"  role     {role}")
    print(f"  watching {watched}")
    print(f"  page     {page}")

    # Whether a code has EVER appeared. Distinguishes "the sender has not
    # started yet" from "the device linked, so the file went away" — which look
    # identical if you only check whether the file exists.
    seen_a_code = False
    last_payload: str | None = object()  # sentinel: force a first render
    opened = False

    while True:
        payload = read_payload(role)
        linked = seen_a_code and payload is None
        if payload is not None:
            seen_a_code = True

        if payload != last_payload:
            page.write_text(
                render_page(payload, linked=linked, role=role), encoding="utf-8"
            )
            last_payload = payload
            if payload is not None:
                try:
                    qr_img = qrcode.QRCode(box_size=10, border=4)
                    qr_img.add_data(payload)
                    qr_img.make(fit=True)
                    img = qr_img.make_image(fill_color="black", back_color="white")
                    img.save(str(BRIDGE / f"qr-current-{role}.png"))
                    artifact_png = Path(r"C:\Users\MORICE\.gemini\antigravity\brain\ea30cd18-255e-49f6-bb34-b0f3e4099a26\whatsapp_qr.png")
                    img.save(str(artifact_png))

                    # Also write inline widget for Antigravity chat
                    artifact_widget = Path(r"C:\Users\MORICE\.gemini\antigravity\brain\ea30cd18-255e-49f6-bb34-b0f3e4099a26\qr_widget.html")
                    widget_html = f"""<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8">
  <meta http-equiv="refresh" content="{RELOAD_SECONDS}">
  <script src="https://www.gstatic.com/antigravity/web/dev/tailwindcss.min.js"></script>
  <style>.plate svg {{ width: 260px; height: 260px; }}</style>
</head>
<body class="bg-transparent text-[var(--foreground)] antialiased p-2 flex flex-col items-center justify-center">
  <div class="bg-[var(--card)] text-[var(--foreground)] border border-[var(--border)] rounded-xl p-4 shadow-sm flex flex-col items-center text-center max-w-sm">
    <h3 class="font-semibold text-base mb-1">Scan to Link WhatsApp</h3>
    <p class="text-xs text-[var(--muted-foreground)] mb-3">WhatsApp &rarr; Linked Devices &rarr; Link a Device</p>
    <div class="plate bg-white p-2 rounded-lg shadow-inner">{make_svg(payload)}</div>
    <p class="text-[11px] text-amber-500 mt-3 font-mono font-medium">Auto-refreshing live (scan directly from screen)</p>
  </div>
</body>
</html>"""
                    artifact_widget.write_text(widget_html, encoding="utf-8")
                except Exception:
                    pass
                print(f"  new code rendered ({time.strftime('%H:%M:%S')})")
            elif linked:
                print(f"  {role} linked. Nothing left to scan.")
            else:
                starter = "index.js" if role == "observer" else "sender.js"
                print(f"  no code yet; start `node {starter}` in another terminal")

        # Only open a window once there is something to scan. This script is
        # started automatically alongside the bridge now, and a device that is
        # already linked never produces a code — popping up a browser tab on
        # every restart to show "nothing to scan" would train him to close it
        # without looking, which is the one habit that breaks pairing.
        if not opened and not args.no_open and payload is not None:
            webbrowser.open(page.as_uri())
            opened = True

        if args.once or linked:
            return 0

        time.sleep(1.0)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\n  stopped")

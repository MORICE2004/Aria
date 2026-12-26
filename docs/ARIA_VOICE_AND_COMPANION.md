# ARIA's voice and her own window

The companion (`apps/desktop`) is ARIA's window, tray icon and voice on one Windows PC.
It asks the API for work; the API never connects to the PC, and the companion opens no port.
Talking to her from a phone is in [ARIA_CALLS_AND_WHATSAPP.md](ARIA_CALLS_AND_WHATSAPP.md).

## Set up once

1. Start ARIA with the **ARIA** icon on the desktop. She also starts with Windows.
2. Dashboard > Computer > **Get a pairing code**. In her window: **Pair this PC**.
3. **Set up ARIA's voice** (about 556 MB, once, from the sherpa-onnx project on GitHub), then **Switch her voice on**.
4. **Switch ARIA on** as well if she may use the PC. Talking works without it.

## Use

- Press the talk key, or the Talk button, and speak English or Kiswahili. Press it again to cut her off.
- With "Keep the microphone open" ticked, say "Hey ARIA". It is off by default.
- "Stop" or "acha" silences her and lets go of the PC. "Stop everything" is the emergency stop. Both are
  recognised on the PC and work without the internet. The emergency stop is cleared with a button, never by voice.
- Her window shows the keys that work on this PC. If another program owns one, the next free one is used.

## What leaves the PC

No sound. Speech is recognised on the PC, and only the text goes to the ARIA API, which sends it to the configured
model (Claude). The microphone light in the window and the sign at the corner of the screen show when it is open.

## How it is built

| Part | Where | Choice |
|---|---|---|
| Conversation, interruptions | `talk.py` | plain state machine, tested with pretend ears and mouth |
| Wake word, recognition, speech | `speech.py` | `sherpa-onnx` 1.13.8. Version 2 dropped the voices used here |
| Models, pinned by SHA-256 | `models.py` | Moonshine (English), Omnilingual (Kiswahili), Piper voices |
| What she can do | `apps/api/src/assistant` | a closed list of tools; none sends, pays, deletes or clears the stop |

Once a conversation has other people's words in it (WhatsApp, web, documents), she asks before she changes anything.
The question names the exact action and is written by code, not by the model. A plain "yes" or "ndiyo" within five
minutes runs that one action and nothing else. A new conversation starts clean. Pausing and cancelling never need a yes.

An emergency stop from the PC works there at once. She says "Stopped" only when ARIA has confirmed it everywhere;
until then she says so and keeps sending it.

The recognisers need about 800 MB while in use and are released after two minutes of quiet.

## Tests

    cd apps/desktop
    .venv\Scripts\python -m pytest -q
    $env:ARIA_LIVE_VOICE=1; .venv\Scripts\python -m pytest -q tests/test_speech_live.py   # real models, no microphone

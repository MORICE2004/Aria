# Reaching ARIA when you are not at the PC

She answers while this PC is on, awake and online, and ARIA is running.

## WhatsApp: the chat with yourself

Open WhatsApp > **Message yourself**, and write or hold the microphone button and speak.

- A voice note is answered with a voice note. A written message is answered in writing; add "as a voice note" to hear it.
- "Report" or "status" in writing gives the bot figures straight from the bots' own files. Spoken, "give me my report"
  covers messages, tasks and bots.
- "Stop" is the emergency stop. **She does not answer after a stop or a pause, not even you**: nothing at all leaves
  until you clear it on the dashboard.
- She cannot work your PC from WhatsApp. Ask for that on the dashboard or at the PC.
- Forwarded messages are ignored: they are someone else's words.

ARIA cannot pick up a WhatsApp *call*. WhatsApp does not pass calls to linked devices.

## Call ARIA

Dashboard > **Call ARIA**: tap once and talk. She answers aloud, then listens again until you hang up. Tap her while she
speaks to cut in. "My report" works even without a microphone.

From your phone:

1. On the PC, once: `.\scripts\enable-calls.ps1` (`-Off` undoes it).
2. On the phone: install Tailscale and sign in with the same account.
3. Dashboard > **Phone** on the PC: scan the code, log in, and add the page to the home screen.

Only your own Tailscale devices can open the address, and the ARIA password is still needed.

## Her own phone number

A number from Twilio that you can call from any phone, without the internet on it. You type a code, then talk. Talk over
her or press any key to cut in; say goodbye or hang up to end. She rings off after a minute of silence or 30 minutes.

**Costs** (Twilio's prices, December 2026): a US number is $1.15 a month plus about $0.013 a minute ($0.0085 for the call
and $0.0044 to stream its sound). A German number is $1.35 a month plus about $0.014 a minute. **Your own phone company
charges you for the call as well**, and from Germany a US number is a call abroad. The Call page above costs nothing.

**Setting it up**

1. Open an account at twilio.com and upgrade it: a trial account only plays Twilio's own messages. Leave automatic
   recharge off, so it can never cost more than what you loaded.
2. Buy a number that can do **Voice**.
3. On this PC: `.\scripts\enable-phone.ps1`. It asks for the account's Auth Token, the number you will call from and a
   code of 6 to 12 digits, keeps them in `.env`, and shows a web address. `-Off` closes the line again.
4. In Twilio, open the number, and under Voice > "A call comes in" choose Webhook, paste the address, choose HTTP POST.

**Who gets through.** This is the one part of ARIA the public internet can reach, so it is a separate small program with
nothing of the dashboard behind it (`apps/api/src/phone/gateway.py`). Requests must be signed by your Twilio account, the
call must come from your number, and because a number can be faked, the code must be right. Three wrong codes end the
call; six in an hour close the line for an hour and she tells you on WhatsApp. She cannot work your PC from a call.

Twilio carries the call, so it handles the sound and sees the code. Her speech recognition still runs on this PC.

## What leaves the PC

Sound is turned into words on this PC and dropped; no recording is stored. The words go to Claude to be answered. Her
voice notes travel through WhatsApp like any other message.

## How it is built

| Part | Where |
|---|---|
| Hearing and speaking | `apps/desktop/aria_desktop/voice_worker.py`, started by `apps/api/src/voice/engine.py`. Leaves after 5 idle minutes to give the memory back |
| Which WhatsApp messages are his | `apps/wa-bridge/commands.js`. His own chat arrives under his number or a hidden `@lid` id |
| Not losing or repeating one | `apps/wa-bridge/spool/commands` until ARIA says it is done; one answer per message id |
| Answering | `apps/api/src/trading/chat.py`, through the same `chat.respond` as the dashboard, without the PC tools |
| Voice note out | `outbound_messages.voice`; the sound is made when the message is sent, before the last stop check |
| Her phone number | `apps/api/src/phone`: `gateway.py` (who gets through), `call.py` (the call), `sound.py` |
| A call | `POST /voice/turn`, `apps/web/src/app/call`, `apps/web/src/lib/call.ts` |

`ffmpeg` must be on the PATH of the window that runs the API.

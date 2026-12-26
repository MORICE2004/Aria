/**
 * ARIA WhatsApp sender — the ONLY process that can send a message.
 *
 * ─── Why this is a separate process ──────────────────────────────────────
 * The observer (index.js) receives messages and cannot send: not a disabled
 * branch, the capability is simply not written, and `npm run verify-readonly`
 * fails the build if it ever appears. That guarantee is worth keeping, so
 * sending lives here instead of being added there.
 *
 * The separation is real, not cosmetic:
 *
 *   • This process links as its OWN WhatsApp device, with its own auth
 *     directory. MORICE can unlink it from his phone at any time and ARIA
 *     physically cannot send, regardless of what any software says. That is a
 *     kill switch below the level of ARIA's own code, and it is the one that
 *     still works if ARIA's code is wrong.
 *
 *   • This process contains no reasoning. It cannot decide to send anything.
 *     It asks ARIA for approved messages and delivers exactly those. Every
 *     judgement — risk, contact policy, autonomy mode, kill switch — was made
 *     before the message reached the queue, and ARIA re-checks the stop
 *     controls at handover.
 *
 * So: the process that thinks has no socket, and the process with the socket
 * cannot think. Neither can send a message alone.
 *
 * Start it only when autonomous or approved sending is genuinely wanted:
 *   node sender.js
 * Not started by start-whatsapp-bridge.ps1 — observing is the default, and
 * sending should require a deliberate act.
 *
 * ─── Dry run ─────────────────────────────────────────────────────────────
 *   node sender.js --dry-run
 *
 * Links no device and sends nothing. It claims real approved messages from
 * ARIA, prints exactly what would go out and to whom, then hands each one
 * back to the queue undelivered.
 *
 * This exists because linking the sender needs MORICE's phone, and until he
 * scans that QR there is no way to tell a broken pipeline from an unlinked
 * one. A dry run answers that: if messages come back with their handles and
 * bodies intact, everything between the autonomy engine and the WhatsApp
 * socket works, and the only unproven link is the socket itself.
 *
 * It is deliberately NOT a simulated success. Nothing reports "sent" for a
 * message that was not sent.
 */

import makeWASocket, {
  DisconnectReason,
  downloadMediaMessage,
  fetchLatestBaileysVersion,
  normalizeMessageContent,
  useMultiFileAuthState,
} from "baileys";
import pino from "pino";
import qrcode from "qrcode-terminal";

import {
  checkRecipient,
  describeRecipient,
  normaliseNumber,
  parseAllowlist,
} from "./allowlist.js";
import { MAX_VOICE_BYTES, isStop, makeCommandDeliver, readCommand } from "./commands.js";
import { DeliveredNotes, makeOutbound } from "./outbound.js";
import { makeQrFallback } from "./qr-fallback.js";
import { Spool } from "./spool.js";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
// Deliberately NOT the observer's auth directory: a separate linked device.
const AUTH_DIR = join(HERE, "auth-sender");
const qrFallback = makeQrFallback(HERE, "sender");
const POLL_MS = 3000;
const HTTP_TIMEOUT_MS = 15000;
const VOICE_TIMEOUT_MS = 150000;

function loadConfig() {
  let file = {};
  try {
    file = JSON.parse(readFileSync(join(HERE, "config.json"), "utf8"));
  } catch {
    /* env vars may supply everything */
  }
  const base =
    process.env.ARIA_API_URL ||
    (file.url || "http://127.0.0.1:8000/whatsapp/ingest").replace(/\/ingest$/, "");
  const secret = process.env.ARIA_INGEST_SECRET || file.secret || "";
  if (!secret) {
    console.error("[sender] No shared secret. Set it in config.json.");
    process.exit(1);
  }
  return {
    outboundUrl: `${base}/outbound`,
    commandUrl: `${base}/owner-command`,
    secret,
    // Who may receive anything at all. Absent or malformed: nobody.
    allowlist: parseAllowlist(file.deliverTo),
  };
}

const DRY_RUN = process.argv.includes("--dry-run");
const cfg = loadConfig();
const log = pino({ level: "warn" });

function describeAllowlist(policy) {
  if (policy.mode === "self") return "the linked account only (self)";
  if (policy.mode === "list") return `owner list (${policy.numbers.size} number(s))`;
  return `CLOSED, nothing will be delivered (${policy.problem})`;
}

async function post(url, body, timeoutMs = HTTP_TIMEOUT_MS) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const res = await fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-ARIA-Ingest-Secret": cfg.secret,
      },
      body: JSON.stringify(body ?? {}),
      signal: controller.signal,
    });
    // Not there any more is an answer. Treating it as silence would keep
    // confirming a message ARIA no longer has, and hold up all the others.
    if (res.status === 404) return { gone: true };
    if (!res.ok) return null;
    return await res.json().catch(() => null);
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

const recipient = (message) =>
  checkRecipient(message.handle, cfg.allowlist, currentSock?.user?.id ?? null);

/**
 * Ask ARIA for approved messages and deliver them, one at a time.
 *
 * Claiming re-checks the stop controls, and ARIA is asked once more right
 * before each message leaves. That is why this polls rather than being pushed
 * to: the last decision about whether a message goes out belongs to ARIA, at
 * the latest possible moment. The rules are in outbound.js.
 */
const deliverApproved = makeOutbound({
  post: (path, body) => post(`${cfg.outboundUrl}/${path}`, body),
  check: recipient,
  notes: new DeliveredNotes(join(HERE, "spool", "delivered")),

  async type(message) {
    // Built from the validated digits, never from the raw handle.
    const jid = `${normaliseNumber(message.handle)}@s.whatsapp.net`;
    if (message.voice) {
      // Fetched before ARIA is asked for the last time, so a stop pressed
      // while the sound was being made still holds the message back.
      await currentSock?.sendPresenceUpdate("recording", jid).catch(() => {});
      const made = await post(`${cfg.outboundUrl}/audio`, { id: message.id }, VOICE_TIMEOUT_MS);
      if (made?.audio_base64) message.sound = made;
      else console.warn("[sender] no voice for this one, it goes as text");
      return;
    }
    try {
      await currentSock.sendPresenceUpdate("composing", jid);
      const typingDelay = Math.min(3000, Math.max(800, (message.body?.length || 10) * 35));
      await new Promise((resolve) => setTimeout(resolve, typingDelay));
      await currentSock.sendPresenceUpdate("paused", jid);
    } catch {
      // Showing "typing" is only polite; the message still goes.
    }
  },

  async send(message) {
    if (!currentSock) throw new Error("Connection Closed");
    const jid = `${normaliseNumber(message.handle)}@s.whatsapp.net`;
    const content = message.sound
      ? {
          audio: Buffer.from(message.sound.audio_base64, "base64"),
          mimetype: "audio/ogg; codecs=opus",
          ptt: true,
          seconds: Math.round(message.sound.seconds),
        }
      : { text: message.body };
    const sent = await currentSock.sendMessage(jid, content);
    if (sent?.key?.id) {
      sentMessageIds.add(sent.key.id);
      if (sentMessageIds.size > 2000) {
        const first = sentMessageIds.values().next().value;
        sentMessageIds.delete(first);
      }
    }
  },
});

/**
 * Dry run: say what would happen to the next message, then give it back so it
 * is still there to send for real. A dry run has no device identity, so "self"
 * always reads as refused here.
 */
async function showNext() {
  const claimed = await post(`${cfg.outboundUrl}/claim`);
  if (!claimed?.messages?.length) return console.log("  Nothing is waiting to be sent.");
  for (const message of claimed.messages) {
    const verdict = recipient(message);
    console.log(
      verdict.ok
        ? `[sender] WOULD SEND to ${describeRecipient(message.handle, cfg.allowlist, null)}: "${message.body}"`
        : `[sender] WOULD REFUSE (${verdict.reason}): "${message.body.slice(0, 60)}"`,
    );
    const released = await post(`${cfg.outboundUrl}/release`, {
      id: message.id,
      reason: "dry run: no device linked, nothing was sent",
    });
    console.log(
      released?.status === "pending"
        ? "           returned to the queue, still pending"
        : "           WARNING: could not return it to the queue",
    );
  }
}

let currentSock = null;
let polling = false;
const sentMessageIds = new Set();

// What he says to ARIA waits on disk until she has it, so nothing he asks is
// lost while she restarts.
const heard = new Spool(join(HERE, "spool", "commands"));
const tellAria = makeCommandDeliver({ url: cfg.commandUrl, secret: cfg.secret });

function poll() {
  if (polling) return;
  polling = true;
  const tick = async () => {
    try {
      if (currentSock) {
        await deliverApproved();
      }
    } catch (err) {
      console.error(`[sender] poll failed: ${err?.message || err}`);
    }
    setTimeout(tick, POLL_MS);
  };
  tick();
}

async function start() {
  const { state, saveCreds } = await useMultiFileAuthState(AUTH_DIR);
  const { version } = await fetchLatestBaileysVersion();

  const sock = makeWASocket({
    version,
    auth: state,
    logger: log,
    printQRInTerminal: false,
    markOnlineOnConnect: false,
    syncFullHistory: false,
  });

  sock.ev.on("creds.update", saveCreds);

  sock.ev.on("messages.upsert", async ({ messages, type }) => {
    if (type !== "notify") return;

    for (const msg of messages) {
      if (sentMessageIds.has(msg.key?.id)) continue;
      const said = readCommand(msg, normalizeMessageContent(msg.message), sock.user);
      if (!said) continue;
      try {
        let audio;
        if (said.voice) {
          const sound = await downloadMediaMessage(msg, "buffer", {}, { logger: log });
          if (sound.length > MAX_VOICE_BYTES) {
            console.warn("[sender] that voice note is too long for ARIA");
            continue;
          }
          audio = sound.toString("base64");
        }
        const record = {
          handle: `${normaliseNumber(sock.user.id)}@s.whatsapp.net`,
          body: said.text,
          audio_base64: audio,
          dedupeKey: said.id,
          receivedAt: Date.now(),
        };
        heard.enqueue(record);
        // A stop does not wait behind an answer she is still working on. The
        // copy on disk is recognised as the same message later.
        if (isStop(said.text)) tellAria(record).catch(() => {});
        console.log(`[sender] Morice ${said.voice ? "sent a voice note" : "wrote"} to ARIA`);
        heard.drain(tellAria).then(deliverApproved).catch(() => {});
      } catch (err) {
        console.error(`[sender] could not take in his message: ${err?.message || err}`);
      }
    }
  });

  sock.ev.on("connection.update", (update) => {
    const { connection, lastDisconnect, qr } = update;

    if (qr) {
      console.log("\n  Link ARIA's SENDER as a second device:");
      console.log("  (WhatsApp -> Settings -> Linked Devices -> Link a Device)");
      console.log("  Unlink this device at any time to hard-stop all sending.\n");
      qrcode.generate(qr, { small: true });
      qrFallback.write(qr);
    }

    if (connection === "open") {
      currentSock = sock;
      qrFallback.clear();
      // The linked number is deliberately not printed: numbers never go to
      // output or logs. The phone's Linked Devices list shows which it is.
      console.log("\n  Connected - SENDER device is linked.");
      console.log(`  Delivery allowlist: ${describeAllowlist(cfg.allowlist)}`);
      console.log("  Delivers only messages ARIA has already approved.\n");
      poll();
    }

    if (connection === "close") {
      currentSock = null;
      const status = lastDisconnect?.error?.output?.statusCode;
      if (status === DisconnectReason.loggedOut) {
        console.error("\n  Sender unlinked on the phone. Sending is now off.\n");
        process.exit(1);
      }
      console.warn(`  connection closed (${status}) - reconnecting...`);
      setTimeout(start, 3000);
    }
  });
}

if (DRY_RUN) {
  console.log("\n  ARIA WhatsApp sender - DRY RUN");
  console.log(`  claiming from ${cfg.outboundUrl}`);
  console.log(`  delivery allowlist: ${describeAllowlist(cfg.allowlist)}`);
  console.log("  No device is linked and nothing will be sent.\n");
  // One pass, then stop: this is a check, not a service.
  showNext()
    .then(() => {
      console.log("\n  Dry run complete.");
      console.log("  Anything shown above is approved and ready to deliver.");
      console.log("  Nothing above was sent, and nothing was lost.\n");
    })
    .catch((err) => {
      console.error("[sender] dry run failed:", err?.message || err);
      process.exit(1);
    });
} else {
  console.log("\n  ARIA WhatsApp sender");
  console.log(`  polling ${cfg.outboundUrl}`);
  console.log(`  delivery allowlist: ${describeAllowlist(cfg.allowlist)}`);
  console.log("  This process can send. The observer still cannot.\n");
  heard.startAutoDrain(tellAria);
  start().catch((err) => {
    console.error("[sender] fatal:", err);
    process.exit(1);
  });
}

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
  fetchLatestBaileysVersion,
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
import { makeQrFallback } from "./qr-fallback.js";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
// Deliberately NOT the observer's auth directory: a separate linked device.
const AUTH_DIR = join(HERE, "auth-sender");
const qrFallback = makeQrFallback(HERE, "sender");
const POLL_MS = 3000;
const HTTP_TIMEOUT_MS = 15000;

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
    claimUrl: `${base}/outbound/claim`,
    confirmUrl: `${base}/outbound/confirm`,
    releaseUrl: `${base}/outbound/release`,
    commandUrl: `${base}/owner-command`,
    secret,
    // Who may receive anything at all. Absent or malformed: nobody.
    allowlist: parseAllowlist(file.deliverTo),
  };
}

function extractText(message) {
  if (!message) return "";
  return (
    message.conversation ||
    message.extendedTextMessage?.text ||
    message.imageMessage?.caption ||
    message.videoMessage?.caption ||
    message.documentMessage?.caption ||
    ""
  ).trim();
}


const DRY_RUN = process.argv.includes("--dry-run");
const cfg = loadConfig();
const log = pino({ level: "warn" });

function describeAllowlist(policy) {
  if (policy.mode === "self") return "the linked account only (self)";
  if (policy.mode === "list") return `owner list (${policy.numbers.size} number(s))`;
  return `CLOSED, nothing will be delivered (${policy.problem})`;
}

async function post(url, body) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), HTTP_TIMEOUT_MS);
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
    if (!res.ok) return null;
    return await res.json().catch(() => null);
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

/**
 * Ask ARIA for approved messages and deliver them.
 *
 * Claiming is what re-checks the stop controls: if MORICE has pressed stop
 * since a message was approved, ARIA cancels it here and hands back nothing.
 * That is why this polls rather than being pushed to — the last decision about
 * whether a message goes out belongs to ARIA, at the latest possible moment.
 */
async function deliverApproved(sock) {
  const claimed = await post(cfg.claimUrl);
  if (!claimed?.messages?.length) return;

  for (const message of claimed.messages) {
    const selfId = sock?.user?.id ?? null;
    const verdict = checkRecipient(message.handle, cfg.allowlist, selfId);
    const who = describeRecipient(message.handle, cfg.allowlist, selfId);

    if (sock === null) {
      // Dry run. Report what would happen, then give the message back so it
      // is still there to send for real once a device is linked. A dry run
      // has no device identity, so "self" always reads as refused here.
      console.log(
        verdict.ok
          ? `[sender] WOULD SEND to ${who}: "${message.body}"`
          : `[sender] WOULD REFUSE (${verdict.reason}): "${message.body.slice(0, 60)}"`,
      );
      const released = await post(cfg.releaseUrl, {
        id: message.id,
        reason: "dry run: no device linked, nothing was sent",
      });
      console.log(
        released?.status === "pending"
          ? "           returned to the queue, still pending"
          : "           WARNING: could not return it to the queue",
      );
      continue;
    }

    if (!verdict.ok) {
      // Terminal, not a release: releasing would hand the same message back
      // every poll, forever. Recorded as failed with the reason, so the audit
      // trail says exactly why it never went.
      await post(cfg.confirmUrl, {
        id: message.id,
        ok: false,
        error: `refused by sender: ${verdict.reason}`,
      });
      console.warn(`[sender] REFUSED a message: ${verdict.reason}`);
      continue;
    }

    try {
      // Built from the validated digits, never from the raw handle.
      const jid = `${normaliseNumber(message.handle)}@s.whatsapp.net`;

      // Simulate natural typing presence (inspired by Evolution API & Baileys)
      try {
        await sock.sendPresenceUpdate("composing", jid);
        const typingDelay = Math.min(3000, Math.max(800, (message.body?.length || 10) * 35));
        await new Promise((resolve) => setTimeout(resolve, typingDelay));
        await sock.sendPresenceUpdate("paused", jid);
      } catch {
        // Presence is non-blocking; continue to send
      }

      const sent = await sock.sendMessage(jid, { text: message.body });
      if (sent?.key?.id) {
        sentMessageIds.add(sent.key.id);
        if (sentMessageIds.size > 2000) {
          const first = sentMessageIds.values().next().value;
          sentMessageIds.delete(first);
        }
      }
      await post(cfg.confirmUrl, { id: message.id, ok: true });
      console.log(
        `[sender] sent to ${who}: ` +
          `"${message.body.slice(0, 60)}${message.body.length > 60 ? "..." : ""}"`,
      );
    } catch (err) {
      const error = err?.message || String(err);
      if (error.includes("Connection Closed") || error.includes("precondition") || error.includes("428")) {
        await post(cfg.releaseUrl, { id: message.id, reason: "socket reconnecting" });
        console.warn(`[sender] connection dropped while sending to ${who}, released back to queue`);
      } else {
        await post(cfg.confirmUrl, { id: message.id, ok: false, error });
        console.error(`[sender] FAILED to ${who}: ${error}`);
      }
    }
  }
}

let currentSock = null;
let polling = false;
const sentMessageIds = new Set();
const handledMessageIds = new Set();

function poll() {
  if (polling) return;
  polling = true;
  const tick = async () => {
    try {
      if (currentSock) {
        await deliverApproved(currentSock);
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
      const msgId = msg.key?.id;
      if (!msgId || sentMessageIds.has(msgId) || handledMessageIds.has(msgId)) {
        continue;
      }

      const jid = msg.key?.remoteJid || "";
      if (jid === "status@broadcast" || jid.endsWith("@g.us")) continue;

      const body = extractText(msg.message);
      if (!body) continue;

      const meDigits = normaliseNumber(sock.user?.id || "");
      const remoteDigits = normaliseNumber(jid);

      // Verify the message involves Morice (allowlisted owner)
      const isOwner =
        remoteDigits === meDigits ||
        (remoteDigits && checkRecipient(remoteDigits, cfg.allowlist, sock.user).ok);
      if (!isOwner) continue;

      handledMessageIds.add(msgId);
      if (handledMessageIds.size > 2000) {
        const first = handledMessageIds.values().next().value;
        handledMessageIds.delete(first);
      }

      console.log(`[sender] received command from Morice: "${body.slice(0, 50)}"`);
      try {
        const res = await post(cfg.commandUrl, {
          handle: `${remoteDigits || meDigits}@s.whatsapp.net`,
          body,
          message_id: msgId,
          name: msg.pushName || "",
          timestamp: Number(msg.messageTimestamp) || null,
        });
        if (res?.status === "queued") {
          setTimeout(() => {
            if (currentSock) deliverApproved(currentSock).catch(() => {});
          }, 400);
        }
      } catch (err) {
        console.error(`[sender] could not forward owner command: ${err?.message || err}`);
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
  console.log(`  claiming from ${cfg.claimUrl}`);
  console.log(`  delivery allowlist: ${describeAllowlist(cfg.allowlist)}`);
  console.log("  No device is linked and nothing will be sent.\n");
  // One pass, then stop: this is a check, not a service. sock === null is
  // what deliverApproved reads as "dry run".
  deliverApproved(null)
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
  console.log(`  polling ${cfg.claimUrl}`);
  console.log(`  delivery allowlist: ${describeAllowlist(cfg.allowlist)}`);
  console.log("  This process can send. The observer still cannot.\n");
  start().catch((err) => {
    console.error("[sender] fatal:", err);
    process.exit(1);
  });
}

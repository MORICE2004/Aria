/**
 * ARIA WhatsApp bridge — READ ONLY.
 *
 * Connects to WhatsApp as a linked device, forwards every inbound message to
 * ARIA, and stops there.
 *
 * ─── The safety property ─────────────────────────────────────────────────
 * This file contains no code that sends anything to WhatsApp. Not a disabled
 * branch, not a guarded call — the capability is simply never written. The
 * socket object exposes `sendMessage`, and this process never calls it.
 *
 * That is checked mechanically: `npm run verify-readonly` fails the build if
 * any sending API appears in this directory. Safety you can grep for beats
 * safety you have to trust.
 *
 * Also deliberately off:
 *   • read receipts   — senders never see "read" because ARIA looked
 *   • presence        — ARIA never appears "online" or "typing" as you
 *   • history sync    — only messages arriving from now on
 */

// Package note: the library moved from "@whiskeysockets/baileys" to plain
// "baileys". Pinned to an exact prerelease because 7.x has no stable release
// yet — this is the same version OpenClaw ships, so it is known to work.
// Exports are named; the default export is makeWASocket itself.
import makeWASocket, {
  DisconnectReason,
  downloadMediaMessage,
  fetchLatestBaileysVersion,
  useMultiFileAuthState,
} from "baileys";
import pino from "pino";
import qrcode from "qrcode-terminal";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { makeDeliver } from "./deliver.js";
import { makeQrFallback } from "./qr-fallback.js";
import { Spool } from "./spool.js";

const HERE = dirname(fileURLToPath(import.meta.url));
const AUTH_DIR = join(HERE, "auth");
const qrFallback = makeQrFallback(HERE, "observer");
const SPOOL_DIR = join(HERE, "spool");

// ── config ────────────────────────────────────────────────────────────────
function loadConfig() {
  let file = {};
  try {
    file = JSON.parse(readFileSync(join(HERE, "config.json"), "utf8"));
  } catch {
    /* env vars may supply everything */
  }
  const url =
    process.env.ARIA_INGEST_URL || file.url || "http://127.0.0.1:8000/whatsapp/ingest";
  const secret = process.env.ARIA_INGEST_SECRET || file.secret || "";
  if (!secret) {
    console.error(
      "[bridge] No ingest secret. Copy config.example.json to config.json and set\n" +
        '         "secret" to OPENCLAW_INGEST_SECRET from ARIA\'s .env.',
    );
    process.exit(1);
  }
  return { url, secret };
}

const cfg = loadConfig();
const log = pino({ level: "warn" }); // Baileys is extremely chatty at info
const spool = new Spool(SPOOL_DIR);
const deliverToAria = makeDeliver(cfg);

// ── message extraction ────────────────────────────────────────────────────

/** Pull readable text out of the many shapes a WhatsApp message can take. */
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

// ── connection ────────────────────────────────────────────────────────────

async function start() {
  const { state, saveCreds } = await useMultiFileAuthState(AUTH_DIR);
  const { version } = await fetchLatestBaileysVersion();

  const sock = makeWASocket({
    version,
    auth: state,
    logger: log,
    printQRInTerminal: false, // we render it ourselves, larger
    // Never announce presence: ARIA must not make you look online or typing.
    markOnlineOnConnect: false,
    // Don't pull the full archive — ARIA learns from messages arriving now.
    // NOTE: we deliberately do NOT set shouldSyncHistoryMessage:()=>false.
    // Baileys warns that blocking all sync starves it of LID mappings and
    // causes session instability. `syncFullHistory: false` is the supported
    // way to stay light; history messages are filtered at the handler
    // instead (we only act on type === "notify").
    syncFullHistory: false,
  });

  sock.ev.on("creds.update", saveCreds);

  sock.ev.on("connection.update", (update) => {
    const { connection, lastDisconnect, qr } = update;

    if (qr) {
      console.log("\n  Scan this with WhatsApp on your phone:");
      console.log("  (WhatsApp → Settings → Linked Devices → Link a Device)\n");
      qrcode.generate(qr, { small: true });
      qrFallback.write(qr);
    }

    if (connection === "open") {
      qrFallback.clear();
      const me = sock.user?.id?.split(":")[0] || "unknown";
      console.log(`\n  ✓ Connected as +${me} — READ ONLY.`);
      console.log("  ARIA will observe messages. It cannot reply.\n");
    }

    if (connection === "close") {
      // Baileys attaches a Boom error; read the status without pulling in
      // @hapi/boom as a direct dependency.
      const status = lastDisconnect?.error?.output?.statusCode;
      const loggedOut = status === DisconnectReason.loggedOut;
      if (loggedOut) {
        console.error(
          "\n  Logged out on the phone. Delete the ./auth folder and re-pair.\n",
        );
        process.exit(1);
      }
      console.warn(`  connection closed (${status}) — reconnecting…`);
      setTimeout(start, 3000);
    }
  });

  sock.ev.on("messages.upsert", async ({ messages, type }) => {
    // "notify" = messages arriving now. "append" is history backfill, which
    // we skip: ARIA learns from the present, not by hoovering your archive.
    if (type !== "notify") return;

    for (const msg of messages) {
      const jid = msg.key?.remoteJid || "";
      if (jid === "status@broadcast") continue; // status updates, not conversation
      if (jid.endsWith("@g.us")) continue; // groups: out of scope for now

      let body = extractText(msg.message);
      let audioBase64 = null;
      let mimetype = "audio/ogg";

      if (!body && msg.message?.audioMessage) {
        try {
          const buffer = await downloadMediaMessage(msg, "buffer", {}, { logger: log });
          if (buffer) {
            audioBase64 = buffer.toString("base64");
            mimetype = msg.message.audioMessage.mimetype || "audio/ogg";
            body = "[Voice Note]";
          }
        } catch (err) {
          log.warn("Failed to download voice note media: " + (err?.message || err));
        }
      }

      if (!body && msg.message?.stickerMessage) {
        body = "[Sticker]";
      }

      if (!body && !audioBase64) continue; // reactions, unhandled media, etc.

      // fromMe = MORICE's own outgoing message. Worth forwarding: it is how
      // ARIA learns his writing style. Marked "out" so it is never treated
      // as something to reply to.
      const direction = msg.key?.fromMe ? "out" : "in";

      // Disk FIRST, network second. If this process died on the very next
      // line, the message would still be delivered after a restart.
      spool.enqueue({
        dedupeKey: msg.key?.id || `${jid}-${msg.messageTimestamp}`,
        handle: jid,
        name: msg.pushName || "",
        body,
        audio_base64: audioBase64,
        mimetype,
        direction,
        timestamp: Number(msg.messageTimestamp) || null,
        receivedAt: Date.now(),
      });
    }

    // Nudge the drain so the common case (ARIA up) still feels immediate
    // rather than waiting for the next backoff tick.
    spool.drain(deliverToAria);
  });
}

console.log("\n  ARIA WhatsApp bridge (read-only)");
console.log(`  forwarding to ${cfg.url}`);

// Drain anything left over from a previous run BEFORE connecting. Messages
// buffered while ARIA was down are delivered on startup with no manual step —
// that is the whole point of spooling them.
const held = spool.counts();
if (held.pending > 0 || held.dead > 0) {
  console.log(
    `  spool: ${held.pending} held message(s)` +
      (held.dead > 0 ? `, ${held.dead} in dead/ needing attention` : ""),
  );
}
spool.startAutoDrain(deliverToAria);
console.log("");

start().catch((err) => {
  console.error("[bridge] fatal:", err);
  process.exit(1);
});

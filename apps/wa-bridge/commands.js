/**
 * What Morice himself says to ARIA on WhatsApp: which messages those are, and
 * handing them to ARIA. Nothing here can send, and nothing here decides an answer.
 *
 * WhatsApp names his "Message yourself" chat by a hidden id (…@lid) as often as
 * by his number. Only the number used to be recognised, so ARIA could write to
 * him and never heard him.
 */

import { normaliseNumber } from "./allowlist.js";

export const MAX_VOICE_BYTES = 5_500_000;
const TIMEOUT_MS = 170_000; // hearing, thinking and writing can take a while on a busy PC

const hiddenId = (jid) => (/^\d+(:\d+)?@lid$/.test(jid || "") ? jid.split(/[:@]/)[0] : null);

/** Is this chat the one he has with himself? */
export function isOwnChat(key, me) {
  if (!key?.fromMe || !me) return false;
  const number = normaliseNumber(me.id || "");
  const hidden = hiddenId(me.lid);
  return [key.remoteJid, key.remoteJidAlt].some(
    (jid) =>
      (number !== null && normaliseNumber(jid || "") === number) ||
      (hidden !== null && hiddenId(jid) === hidden),
  );
}

/**
 * What he said, or null when this message is not him talking to ARIA.
 *
 * A forwarded message is someone else's words, so it is never a command, even
 * though he is the one who put it in the chat.
 *
 * @param content  the message with WhatsApp's wrappers taken off
 */
export function readCommand(msg, content, me) {
  if (!msg?.key?.id || !content || !isOwnChat(msg.key, me)) return null;
  const parts = Object.values(content).filter((part) => part && typeof part === "object");
  if (parts.some((part) => part.contextInfo?.isForwarded)) return null;
  const text = (content.conversation || content.extendedTextMessage?.text || "").trim();
  const voice = content.audioMessage?.ptt === true;
  return text || voice ? { id: msg.key.id, text, voice } : null;
}

/** Worth telling ARIA at once. What it means is still hers to decide. */
export const isStop = (text) =>
  text.length <= 60 && /^\W*(?:(?:hey|ok)\W+)?(?:aria\W+)?(?:emergency\W+)?(?:stop|pause|simama|simamisha|acha)\b/i.test(text);

/** For the spool: true once ARIA has it, "rejected" if this one can never work, else false. */
export function makeCommandDeliver({ url, secret, log = console, timeoutMs = TIMEOUT_MS }) {
  return async function deliver(record) {
    try {
      const res = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-ARIA-Ingest-Secret": secret },
        body: JSON.stringify({
          handle: record.handle,
          body: record.body,
          audio_base64: record.audio_base64,
          message_id: record.dedupeKey,
        }),
        signal: AbortSignal.timeout(timeoutMs),
      });
      if (!res.ok) return [400, 413, 422].includes(res.status) ? "rejected" : false;
      const { status } = await res.json();
      if (status === "ignored") log.warn("[sender] ARIA did not accept that message as his");
      return ["queued", "duplicate", "ignored"].includes(status);
    } catch {
      return false;
    }
  };
}

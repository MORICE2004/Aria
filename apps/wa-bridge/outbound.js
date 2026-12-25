/**
 * What happens to one approved message, from claim to confirmation.
 *
 * Kept apart from sender.js so it can be tested without a WhatsApp socket.
 * This file cannot send: the one function that can is handed in by sender.js.
 *
 * Two rules live here:
 *   • ARIA is asked once more right before a message leaves. One message is
 *     claimed at a time, so a stop never has a batch to chase.
 *   • A delivered message is written to disk before ARIA is told. If ARIA does
 *     not hear it, the note is still there and the message is confirmed later
 *     instead of being sent to the same person twice.
 */

import { closeSync, existsSync, fsyncSync, mkdirSync, openSync, readdirSync, unlinkSync } from "node:fs";
import { join } from "node:path";

const MAX_PER_ROUND = 10;

/** Delivered, but ARIA has not confirmed it knows. One empty file each. */
export class DeliveredNotes {
  constructor(dir) {
    this.dir = dir;
    mkdirSync(dir, { recursive: true });
  }

  #path(id) {
    return join(this.dir, String(id).replace(/[^\w-]/g, "_"));
  }

  add(id) {
    const file = openSync(this.#path(id), "w");
    fsyncSync(file);
    closeSync(file);
  }

  has(id) {
    return existsSync(this.#path(id));
  }

  remove(id) {
    if (this.has(id)) unlinkSync(this.#path(id));
  }

  all() {
    return readdirSync(this.dir);
  }
}

/**
 * @param post    (path, body) => parsed answer, or null when ARIA did not answer
 * @param check   (message) => { ok, reason } — may this person receive anything
 * @param type    (message) => shows "typing…" for a moment
 * @param send    (message) => delivers it, or throws
 * @param notes   DeliveredNotes
 */
export function makeOutbound({ post, check, type, send, notes, log = console }) {
  let busy = false;

  async function confirmDelivered(id) {
    if ((await post("confirm", { id, ok: true })) === null) return false;
    notes.remove(id);
    return true;
  }

  async function one(message) {
    if (notes.has(message.id)) return confirmDelivered(message.id);

    const verdict = check(message);
    if (!verdict.ok) {
      // Terminal, not a release: releasing would hand the same message back
      // every poll, forever.
      await post("confirm", { id: message.id, ok: false, error: `refused by sender: ${verdict.reason}` });
      log.warn(`[sender] REFUSED a message: ${verdict.reason}`);
      return true;
    }

    await type(message);
    if ((await post("may-deliver", { id: message.id }))?.go !== true) {
      await post("release", { id: message.id, reason: "ARIA did not give the go-ahead at the last moment" });
      log.warn("[sender] held back: stopped, paused or cancelled since it was claimed");
      return false;
    }

    try {
      await send(message);
    } catch (err) {
      const error = err?.message || String(err);
      if (/Connection Closed|precondition|428/.test(error)) {
        await post("release", { id: message.id, reason: "socket reconnecting" });
        log.warn("[sender] connection dropped, message returned to the queue");
      } else {
        await post("confirm", { id: message.id, ok: false, error });
        log.error(`[sender] FAILED: ${error}`);
      }
      return false;
    }

    notes.add(message.id);
    log.log("[sender] sent one message");
    if (!(await confirmDelivered(message.id))) log.warn("[sender] ARIA did not hear about it yet, will tell her again");
    return true;
  }

  /** One round: tell ARIA what she missed, then deliver what is waiting. */
  return async function deliver() {
    if (busy) return;
    busy = true;
    try {
      for (const id of notes.all()) {
        if (!(await confirmDelivered(id))) return; // ARIA is away: nothing new goes out
      }
      for (let i = 0; i < MAX_PER_ROUND; i++) {
        const claimed = await post("claim");
        if (!claimed?.messages?.length) return;
        for (const message of claimed.messages) {
          if (!(await one(message))) return;
        }
      }
    } finally {
      busy = false;
    }
  };
}

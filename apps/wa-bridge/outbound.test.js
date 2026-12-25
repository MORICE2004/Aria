/** Delivery against a small stand-in for ARIA that behaves as her queue does. */

import assert from "node:assert/strict";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { beforeEach, test } from "node:test";

import { DeliveredNotes, makeOutbound } from "./outbound.js";

const quiet = { log() {}, warn() {}, error() {} };
let aria;
let sent;
let dir;

beforeEach(() => {
  dir = mkdtempSync(join(tmpdir(), "aria-outbound-"));
  sent = [];
  aria = { rows: new Map(), stopped: false, away: false, deaf: false };
  for (const id of ["a", "b", "c"]) aria.rows.set(id, "pending");
});

async function post(path, body) {
  if (aria.away) return null;
  if (path === "claim") {
    if (aria.stopped) {
      for (const [id, s] of aria.rows) if (s === "pending" || s === "claimed") aria.rows.set(id, "cancelled");
      return { messages: [] };
    }
    const next = [...aria.rows].find(([, s]) => s === "pending");
    if (!next) return { messages: [] };
    aria.rows.set(next[0], "claimed");
    return { messages: [{ id: next[0], handle: "1", body: next[0] }] };
  }
  if (path === "may-deliver") return { go: !aria.stopped && aria.rows.get(body.id) === "claimed" };
  if (path === "release") {
    if (aria.rows.get(body.id) === "claimed") aria.rows.set(body.id, "pending");
    return {};
  }
  if (aria.deaf) return null; // the confirmation is lost on the way
  aria.rows.set(body.id, body.ok ? "sent" : "failed");
  return {};
}

const sender = (extra = {}) =>
  makeOutbound({
    post,
    check: () => ({ ok: true }),
    type: async () => {},
    send: async (m) => void sent.push(m.id),
    notes: new DeliveredNotes(dir),
    log: quiet,
    ...extra,
  });

test("everything waiting is delivered once and confirmed", async () => {
  await sender()();
  assert.deepEqual(sent, ["a", "b", "c"]);
  assert.deepEqual([...aria.rows.values()], ["sent", "sent", "sent"]);
});

test("a stop pressed while the first message is being typed lets nothing out", async () => {
  await sender({ type: async () => void (aria.stopped = true) })();
  assert.deepEqual(sent, []);
});

test("a stop after the first message holds the rest", async () => {
  await sender({ send: async (m) => { sent.push(m.id); aria.stopped = true; } })();
  assert.deepEqual(sent, ["a"]);
});

test("a lost confirmation does not send the message twice, even after a restart", async () => {
  aria.deaf = true;
  await sender()();
  const first = [...sent];
  assert.equal(new Set(first).size, first.length);

  // ARIA hands an unconfirmed message out again after five minutes.
  aria.deaf = false;
  for (const [id, s] of aria.rows) if (s === "claimed") aria.rows.set(id, "pending");
  await sender()();
  assert.deepEqual([...sent].sort(), ["a", "b", "c"]);
  assert.deepEqual([...aria.rows.values()], ["sent", "sent", "sent"]);
  assert.deepEqual(new DeliveredNotes(dir).all(), []);
});

test("nothing new leaves while ARIA is away", async () => {
  aria.away = true;
  await sender()();
  assert.deepEqual(sent, []);
});

test("someone who is not on the list is refused for good", async () => {
  await sender({ check: () => ({ ok: false, reason: "not allowed" }) })();
  assert.deepEqual(sent, []);
  assert.deepEqual([...aria.rows.values()], ["failed", "failed", "failed"]);
});

test("a dropped connection puts the message back", async () => {
  await sender({ send: async () => { throw new Error("Connection Closed"); } })();
  assert.equal(aria.rows.get("a"), "pending");
});

test("two rounds at the same time do not send anything twice", async () => {
  const deliver = sender();
  await Promise.all([deliver(), deliver()]);
  assert.deepEqual(sent, ["a", "b", "c"]);
});

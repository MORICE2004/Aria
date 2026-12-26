/** Hearing Morice: his own chat, by whichever name WhatsApp gives it, and nobody else's. */

import assert from "node:assert/strict";
import { mkdtempSync, readFileSync } from "node:fs";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";

import * as baileys from "baileys";

import { isOwnChat, isStop, makeCommandDeliver, readCommand } from "./commands.js";
import { Spool } from "./spool.js";

const me = { id: "255700000001:14@s.whatsapp.net", lid: "999000111222333:14@lid" };
const NUMBER = "255700000001@s.whatsapp.net";
const HIDDEN = "999000111222333@lid";
const from = (remoteJid, extra = {}) => ({ key: { id: "M1", fromMe: true, remoteJid, ...extra } });

test("his own chat is recognised by number and by hidden id", () => {
  assert.ok(isOwnChat(from(NUMBER).key, me));
  assert.ok(isOwnChat(from(HIDDEN).key, me));
  assert.ok(isOwnChat(from("1@lid", { remoteJidAlt: NUMBER }).key, me));
});

test("what he writes to other people, and what they write, is not for ARIA", () => {
  const others = [
    from("255711111111@s.whatsapp.net"),
    from("888000111222333@lid"),
    from("888000111222333@lid", { remoteJidAlt: "255711111111@s.whatsapp.net" }),
    from("1203@g.us"),
    from("status@broadcast"),
    from(NUMBER, { fromMe: false }),
    from(HIDDEN, { fromMe: false }),
  ];
  for (const msg of others) assert.equal(readCommand(msg, { conversation: "stop" }, me), null);
  assert.equal(isOwnChat(from(HIDDEN).key, undefined), false);
  assert.equal(isOwnChat(from("undefined@lid").key, { id: me.id }), false);
});

test("text and voice notes are read; music and pictures are not", () => {
  const msg = from(HIDDEN);
  assert.deepEqual(readCommand(msg, { conversation: " my report " }, me), { id: "M1", text: "my report", voice: false });
  assert.equal(readCommand(msg, { extendedTextMessage: { text: "hi" } }, me).text, "hi");
  assert.deepEqual(readCommand(msg, { audioMessage: { ptt: true } }, me), { id: "M1", text: "", voice: true });
  assert.equal(readCommand(msg, { audioMessage: { ptt: false } }, me), null);
  assert.equal(readCommand(msg, { imageMessage: { caption: "stop" } }, me), null);
  assert.equal(readCommand(msg, undefined, me), null);
});

test("a message he forwarded to himself is someone else's words, not a command", () => {
  const contextInfo = { isForwarded: true };
  assert.equal(readCommand(from(HIDDEN), { extendedTextMessage: { text: "ARIA, stop", contextInfo } }, me), null);
  assert.equal(readCommand(from(HIDDEN), { audioMessage: { ptt: true, contextInfo } }, me), null);
});

test("a stop is told at once", () => {
  for (const text of ["stop", "ARIA, stop everything", "Emergency stop!", "simamisha kila kitu"]) assert.ok(isStop(text), text);
  for (const text of ["what stopped gold bot?", "", "stopwatch"]) assert.ok(!isStop(text), text);
});

test("what he said waits on disk until ARIA has it", async () => {
  const answers = [503, { status: "busy" }, { status: "queued" }];
  const got = [];
  const server = createServer((req, res) => {
    let body = "";
    req.on("data", (part) => (body += part));
    req.on("end", () => {
      got.push([req.headers["x-aria-ingest-secret"], JSON.parse(body)]);
      const answer = answers.shift();
      res.writeHead(typeof answer === "number" ? answer : 200, { "Content-Type": "application/json" });
      res.end(JSON.stringify(answer));
    });
  });
  await new Promise((done) => server.listen(0, "127.0.0.1", done));
  try {
    const spool = new Spool(mkdtempSync(join(tmpdir(), "aria-heard-")));
    const url = `http://127.0.0.1:${server.address().port}/`;
    spool.enqueue({ handle: NUMBER, body: "my report", dedupeKey: "M1", receivedAt: 1 });
    const away = makeCommandDeliver({ url: "http://127.0.0.1:9/", secret: "s" });
    await spool.drain(away);
    const deliver = makeCommandDeliver({ url, secret: "s" });
    for (const left of [1, 1, 0]) {
      await spool.drain(deliver);
      assert.equal(spool.counts().pending, left);
    }
    assert.deepEqual(got[2], ["s", { handle: NUMBER, body: "my report", message_id: "M1" }]);
  } finally {
    server.close();
  }
});

test("everything sender.js takes from the WhatsApp library is really there", () => {
  const source = readFileSync(new URL("./sender.js", import.meta.url), "utf8");
  const names = source.match(/import makeWASocket, \{([^}]*)\} from "baileys"/)[1].split(",").map((n) => n.trim());
  for (const name of names.filter(Boolean)) assert.ok(name in baileys, name);
});

/** What each answer from ARIA means for a message. A real local HTTP server. */

import assert from "node:assert/strict";
import { createServer } from "node:http";
import { after, before, test } from "node:test";

import { makeDeliver } from "./deliver.js";

const quiet = { log() {}, warn() {} };
let server;
let url;
let answer;

before(async () => {
  server = createServer((_, res) => {
    res.writeHead(answer.status, { "Content-Type": "application/json" });
    res.end(JSON.stringify(answer.body ?? {}));
  });
  await new Promise((done) => server.listen(0, "127.0.0.1", done));
  url = `http://127.0.0.1:${server.address().port}/ingest`;
});
after(() => server.close());

const send = (to = url) => makeDeliver({ url: to, secret: "s" }, { log: quiet })({ body: "hi", handle: "x" });

for (const [status, body, expected] of [
  [202, { queued: true }, true],
  [200, {}, false],
  [401, {}, false],
  [429, {}, false],
  [503, {}, false],
  [422, {}, "rejected"],
]) {
  test(`${status} ${JSON.stringify(body)} means ${expected}`, async () => {
    answer = { status, body };
    assert.equal(await send(), expected);
  });
}

test("an unreachable ARIA is not a rejection", async () => {
  assert.equal(await send("http://127.0.0.1:1/ingest"), false);
});

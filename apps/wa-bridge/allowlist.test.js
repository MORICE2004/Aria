// Tests for the sender's delivery allowlist. Numbers here are fictional
// (+1 555 01xx is reserved for fiction); no real number belongs in a test.
import { test } from "node:test";
import assert from "node:assert/strict";

import {
  checkRecipient,
  describeRecipient,
  normaliseNumber,
  parseAllowlist,
} from "./allowlist.js";

const OWNER = "15555550100";
const OTHER = "15555550199";

test("normaliseNumber accepts the shapes a handle or a typed number takes", () => {
  assert.equal(normaliseNumber(OWNER), OWNER);
  assert.equal(normaliseNumber(`+${OWNER}`), OWNER);
  assert.equal(normaliseNumber("+1 (555) 555-0100"), OWNER);
  assert.equal(normaliseNumber(`${OWNER}@s.whatsapp.net`), OWNER);
  assert.equal(normaliseNumber(`${OWNER}@c.us`), OWNER);
  assert.equal(normaliseNumber(`${OWNER}:14@s.whatsapp.net`), OWNER);
});

test("normaliseNumber rejects anything that is not a person's full number", () => {
  for (const bad of [
    "",
    "   ",
    null,
    undefined,
    12345678901,
    `${OWNER}@g.us`, // group
    "status@broadcast",
    `${OWNER}@lid`, // LID: not a phone number, must never match
    `${OWNER}:14`, // device suffix outside a JID
    "0712345678", // national format, no country code
    "123456", // too short
    "1234567890123456", // too long for E.164
    "+1555abc0100",
    "owner",
  ]) {
    assert.equal(normaliseNumber(bad), null, `should reject ${String(bad)}`);
  }
});

test("missing, empty or wrongly typed config delivers to nobody", () => {
  for (const value of [undefined, null, [], "", "everyone", 42, { owner: OWNER }]) {
    const policy = parseAllowlist(value);
    assert.equal(policy.mode, "none", `should close for ${JSON.stringify(value)}`);
    assert.equal(checkRecipient(OWNER, policy).ok, false);
  }
});

test("one malformed entry voids the whole list instead of shrinking it", () => {
  const policy = parseAllowlist([OWNER, "07123"]);
  assert.equal(policy.mode, "none");
  assert.equal(checkRecipient(OWNER, policy).ok, false);
  assert.match(policy.problem, /entry #2/);
});

test("a list allows exactly its numbers", () => {
  const policy = parseAllowlist([`+${OWNER}`]);
  assert.equal(policy.mode, "list");
  assert.equal(checkRecipient(`${OWNER}@s.whatsapp.net`, policy).ok, true);
  assert.equal(checkRecipient(OWNER, policy).ok, true);
  assert.equal(checkRecipient(`${OTHER}@s.whatsapp.net`, policy).ok, false);
  assert.equal(checkRecipient(`${OWNER}@g.us`, policy).ok, false);
  assert.equal(checkRecipient(`${OWNER}@lid`, policy).ok, false);
});

test("self allows only the linked account, and nothing before it links", () => {
  const policy = parseAllowlist("self");
  assert.equal(policy.mode, "self");
  assert.equal(checkRecipient(OWNER, policy, null).ok, false);
  assert.equal(checkRecipient(OWNER, policy, "").ok, false);
  const linked = `${OWNER}:14@s.whatsapp.net`;
  assert.equal(checkRecipient(`${OWNER}@s.whatsapp.net`, policy, linked).ok, true);
  assert.equal(checkRecipient(`${OTHER}@s.whatsapp.net`, policy, linked).ok, false);
});

test("reasons and descriptions never contain a number", () => {
  const policies = [
    parseAllowlist(undefined),
    parseAllowlist([OWNER, "bad"]),
    parseAllowlist([OWNER]),
    parseAllowlist("self"),
  ];
  for (const policy of policies) {
    for (const handle of [OWNER, `${OTHER}@s.whatsapp.net`, `${OWNER}@g.us`]) {
      const { reason } = checkRecipient(handle, policy, `${OWNER}:1@s.whatsapp.net`);
      assert.doesNotMatch(reason, /\d{5,}/, reason);
      assert.doesNotMatch(describeRecipient(handle, policy), /\d{5,}/);
    }
    assert.doesNotMatch(policy.problem, /\d{5,}/);
  }
});

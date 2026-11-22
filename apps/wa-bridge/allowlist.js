/**
 * Delivery allowlist for the sender: who ARIA's sender may deliver to.
 *
 * ARIA's trading supervisor sends reports and alerts to MORICE's own
 * WhatsApp and nowhere else. The outbound queue can hold messages for other
 * people (old autonomous replies, for one), so "the queue approved it" is not
 * enough. This is a second, independent gate at the socket: a message whose
 * recipient is not on this list is never handed to WhatsApp.
 *
 * Fails closed in every direction:
 *   - no `deliverTo` in config.json         -> deliver to nobody
 *   - an empty list                         -> deliver to nobody
 *   - ANY malformed entry                   -> deliver to nobody (a typo must
 *                                              not silently shrink to "the
 *                                              entries that happened to parse")
 *   - a handle that is a group, broadcast,
 *     LID or anything not a plain number    -> refused
 *   - "self" before the device has linked   -> refused (no identity yet)
 *
 * Config (apps/wa-bridge/config.json, git-ignored):
 *   "deliverTo": ["<E.164 digits>"]  the owner's number(s), country code first
 *   "deliverTo": "self"              the account this sender is linked to
 *
 * This module holds no send capability and names no send API, so the
 * containment check in verify-readonly.js is unaffected by it.
 *
 * Nothing here ever returns or logs a phone number in a reason string: the
 * hard rule is that numbers do not appear in output.
 */

// E.164: up to 15 digits. Shortest real national numbers are around 7.
const MIN_DIGITS = 7;
const MAX_DIGITS = 15;
const PERSONAL_DOMAINS = new Set(["s.whatsapp.net", "c.us"]);

/**
 * Reduce a WhatsApp handle or configured number to bare digits, or null.
 *
 * Accepts "+255 712 345 678", "255712345678", "255712345678@s.whatsapp.net",
 * and a linked-device id such as "255712345678:14@s.whatsapp.net".
 * Rejects groups (@g.us), broadcasts, LIDs (@lid) and anything else: those are
 * not a person's phone number and must never match an owner entry.
 */
export function normaliseNumber(value) {
  if (typeof value !== "string") return null;
  let text = value.trim();
  if (!text) return null;

  let domain = null;
  const at = text.indexOf("@");
  if (at !== -1) {
    domain = text.slice(at + 1).toLowerCase();
    text = text.slice(0, at);
    if (!PERSONAL_DOMAINS.has(domain)) return null;
  }

  // Linked-device suffix ("<number>:<device>") only appears inside a JID.
  const colon = text.indexOf(":");
  if (colon !== -1) {
    if (domain === null) return null;
    text = text.slice(0, colon);
  }

  // Formatting a human might type in config. Letters are never tolerated.
  const digits = text.replace(/^\+/, "").replace(/[\s\-().]/g, "");
  if (!/^[0-9]+$/.test(digits)) return null;
  if (digits.startsWith("0")) return null; // national format: no country code
  if (digits.length < MIN_DIGITS || digits.length > MAX_DIGITS) return null;
  return digits;
}

/**
 * Parse the configured allowlist into a policy.
 *
 * @returns {{mode: "none"|"self"|"list", numbers: Set<string>, problem: string}}
 *   `problem` explains a "none" policy in words that contain no number.
 */
export function parseAllowlist(deliverTo) {
  const none = (problem) => ({ mode: "none", numbers: new Set(), problem });

  if (deliverTo === undefined || deliverTo === null) {
    return none("no deliverTo in config.json");
  }
  if (deliverTo === "self") {
    return { mode: "self", numbers: new Set(), problem: "" };
  }
  if (!Array.isArray(deliverTo)) {
    return none('deliverTo must be "self" or a list of numbers');
  }
  if (deliverTo.length === 0) {
    return none("deliverTo is empty");
  }

  const numbers = new Set();
  for (let index = 0; index < deliverTo.length; index++) {
    const digits = normaliseNumber(deliverTo[index]);
    if (digits === null) {
      // One bad entry voids the whole list. See the module comment.
      return none(`deliverTo entry #${index + 1} is not a full international number`);
    }
    numbers.add(digits);
  }
  return { mode: "list", numbers, problem: "" };
}

/**
 * May the sender deliver to this handle?
 *
 * @param {string} handle    the recipient handle from the outbound queue
 * @param {object} policy    from parseAllowlist
 * @param {string|null} selfId  the linked account's id (sock.user.id), or null
 * @returns {{ok: boolean, reason: string}}  reason never contains a number
 */
export function checkRecipient(handle, policy, selfId = null) {
  if (!policy || policy.mode === "none") {
    return { ok: false, reason: `delivery allowlist is closed (${policy?.problem || "no policy"})` };
  }

  const recipient = normaliseNumber(handle);
  if (recipient === null) {
    return { ok: false, reason: "recipient is not a personal WhatsApp number" };
  }

  let allowed;
  if (policy.mode === "self") {
    const own = normaliseNumber(selfId ?? "");
    if (own === null) {
      return { ok: false, reason: "self delivery requested but the device identity is unknown" };
    }
    allowed = new Set([own]);
  } else {
    allowed = policy.numbers;
  }

  if (!allowed.has(recipient)) {
    return { ok: false, reason: "recipient is not on the owner delivery allowlist" };
  }
  return { ok: true, reason: "owner" };
}

/**
 * How to name a recipient in logs without printing the number.
 */
export function describeRecipient(handle, policy, selfId = null) {
  return checkRecipient(handle, policy, selfId).ok ? "owner" : "non-allowlisted recipient";
}

// Who is an owner of @lebxdbot. No Node builtins: the Cloudflare Worker imports this file.
// Python copy of the same rule: owner_ids in scripts/letterboxd_history.py.

const OWNER_ID_RE = /^[1-9][0-9]{0,15}$/;

export const isOwnerId = (value) => OWNER_ID_RE.test(String(value ?? ""));

/** Numeric Telegram ids from LETTERBOXD_OWNER_IDS. Empty or unset means nobody. */
export function ownerIds(raw) {
  return String(raw || "")
    .split(/[\s,]+/)
    .filter(isOwnerId);
}

export function isOwner(id, raw) {
  return ownerIds(raw).includes(String(id ?? ""));
}

/**
 * The owner id for a command, or "" when it must be refused. In a private chat the
 * chat id equals the sender id. Checking both keeps groups and channels out.
 */
export function ownerOfMessage(message, raw) {
  const chat = message && message.chat;
  const from = message && message.from;
  if (!chat || !from || chat.type !== "private" || from.is_bot) return "";
  const id = String(from.id ?? "");
  if (!isOwnerId(id) || String(chat.id) !== id) return "";
  return isOwner(id, raw) ? id : "";
}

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

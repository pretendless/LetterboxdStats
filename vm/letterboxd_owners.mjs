// Who is an owner of @lebxdbot. No Node builtins: the Cloudflare Worker imports this file.
// Python copy of the same rule: owner_ids in scripts/letterboxd_history.py.

const OWNER_ID_RE = /^[1-9][0-9]{0,15}$/;

/** Numeric Telegram ids from LETTERBOXD_OWNER_IDS. Empty or unset means nobody. */
export function ownerIds(raw) {
  return String(raw || "")
    .split(/[\s,]+/)
    .filter((id) => OWNER_ID_RE.test(id));
}

export function isOwner(id, raw) {
  return ownerIds(raw).includes(String(id ?? ""));
}

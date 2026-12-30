// Encrypted Letterboxd cookie jar, one per owner. LEBXD_SESSION_KEY exists only as a
// GitHub Actions secret, so the Worker and its KV hold ciphertext they cannot open.
import { createCipheriv, createDecipheriv, randomBytes, scryptSync } from "node:crypto";

const MAGIC = Buffer.from("LEBXD1");
const SCRYPT = { N: 16384, r: 8, p: 1, maxmem: 64 * 1024 * 1024 };
const HEADER = MAGIC.length + 16 + 12 + 16;

export function assertSessionKey(key) {
  if (typeof key !== "string" || key.trim().length < 32 || key.length > 512) {
    throw new Error("LEBXD_SESSION_KEY must be a random string of at least 32 characters");
  }
}

// The chat id is authenticated data: a blob copied onto another owner's key does not open.
const owner = (chatId) => Buffer.from(`lebxd:${chatId}`);

export function encryptSession(cookies, chatId, key) {
  assertSessionKey(key);
  const salt = randomBytes(16);
  const iv = randomBytes(12);
  const cipher = createCipheriv("aes-256-gcm", scryptSync(key, salt, 32, SCRYPT), iv).setAAD(owner(chatId));
  const body = Buffer.concat([cipher.update(JSON.stringify({ v: 1, cookies })), cipher.final()]);
  return Buffer.concat([MAGIC, salt, iv, cipher.getAuthTag(), body]).toString("base64");
}

export function decryptSession(data, chatId, key) {
  assertSessionKey(key);
  const bytes = Buffer.from(String(data || ""), "base64");
  if (bytes.length <= HEADER || !bytes.subarray(0, 6).equals(MAGIC)) throw new Error("not a session");
  const decipher = createDecipheriv("aes-256-gcm", scryptSync(key, bytes.subarray(6, 22), 32, SCRYPT), bytes.subarray(22, 34))
    .setAAD(owner(chatId))
    .setAuthTag(bytes.subarray(34, HEADER));
  const bundle = JSON.parse(Buffer.concat([decipher.update(bytes.subarray(HEADER)), decipher.final()]).toString());
  if (bundle.v !== 1 || !Array.isArray(bundle.cookies)) throw new Error("not a session");
  return bundle.cookies;
}

/**
 * Cookies of the Letterboxd host only. Cloudflare's own cookies are left out on
 * purpose: a passed check belongs to the browser that passed it and is not replayed.
 */
export function siteCookies(cookies, host) {
  return (cookies || []).filter((cookie) => {
    const domain = String(cookie.domain || "").replace(/^\./, "").toLowerCase();
    if (domain !== host && !domain.endsWith(`.${host}`)) return false;
    return !/^(__cf|_cf|cf_)/i.test(cookie.name) && !cookie.partitionKey;
  });
}

/** A hint only. The export page decides whether the browser is really signed in. */
export function hasSignInCookie(cookies) {
  return cookies.some((cookie) => /(^|\.)(CURRENT|signed\.in\.as)$/.test(cookie.name) && cookie.value);
}

export function signedInName(cookies) {
  const cookie = cookies.find((row) => /(^|\.)signed\.in\.as$/.test(row.name));
  return cookie && /^[A-Za-z0-9_]{1,40}$/.test(cookie.value) ? cookie.value : "";
}

export function toCdpCookies(cookies, origin) {
  return cookies.map((cookie) => {
    const out = {
      name: cookie.name,
      value: cookie.value,
      path: cookie.path || "/",
      secure: Boolean(cookie.secure),
      httpOnly: Boolean(cookie.httpOnly),
    };
    // Without a leading dot the cookie is host-only, and CDP keeps that only through url.
    if (String(cookie.domain).startsWith(".")) out.domain = cookie.domain;
    else out.url = origin;
    if (cookie.sameSite) out.sameSite = cookie.sameSite;
    if (cookie.expires > 0) out.expires = cookie.expires;
    return out;
  });
}

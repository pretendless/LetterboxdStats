// Telegram Mini App shell for @lebxdbot. Static files live under /app and /love.
// API: POST /lebxd/app/session, STATS chart paths, and chart settings. The bot token never leaves the Worker.
import { handleMiniAppCharts } from "./mini_app_charts.js";
import { handleMiniAppPrefs } from "./mini_app_prefs.js";
const MAX_AUTH_AGE_SEC = 86400;
const SESSION_PATH = "/lebxd/app/session";
export const MINI_APP_URL = "https://t2t-box.prtndz.workers.dev/app";
export const MINI_APP_BUTTON_TEXT = "Open app";

/** Inline keyboard for /start. web_app buttons work only in a private chat. */
export function miniAppStartKeyboard() {
  return {
    inline_keyboard: [[{ text: MINI_APP_BUTTON_TEXT, web_app: { url: MINI_APP_URL } }]],
  };
}

/** Extra sendMessage fields for /start. Groups keep the ZIP prompt with no button. */
export function miniAppStartExtra(message) {
  const type = message && message.chat && message.chat.type;
  if (type && type !== "private") return undefined;
  return { reply_markup: miniAppStartKeyboard() };
}

function json(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": "no-store",
    },
  });
}

function utf8(text) {
  return new TextEncoder().encode(String(text));
}

function hex(bytes) {
  return [...bytes].map((b) => b.toString(16).padStart(2, "0")).join("");
}

function timingSafeEqual(a, b) {
  const left = String(a);
  const right = String(b);
  const length = Math.max(left.length, right.length);
  let mismatch = left.length === right.length ? 0 : 1;
  for (let i = 0; i < length; i++) mismatch |= (left.charCodeAt(i) || 0) ^ (right.charCodeAt(i) || 0);
  return mismatch === 0;
}

async function hmacSha256(keyBytes, messageBytes) {
  const key = await crypto.subtle.importKey("raw", keyBytes, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const signature = await crypto.subtle.sign("HMAC", key, messageBytes);
  return new Uint8Array(signature);
}

function isPrivateChat(chatType) {
  if (!chatType) return true;
  return chatType === "private" || chatType === "sender";
}

export function isMiniAppPath(pathname) {
  return pathname === "/app" || pathname === "/app/" || pathname.startsWith("/app/");
}

export function isLovePath(pathname) {
  return pathname === "/love" || pathname === "/love/" || pathname.startsWith("/love/");
}

export async function validateInitData(initData, botToken, nowMs = Date.now()) {
  if (!botToken || typeof initData !== "string" || initData.length === 0) return null;
  const params = new URLSearchParams(initData);
  const hash = (params.get("hash") || "").toLowerCase();
  if (!/^[0-9a-f]{64}$/.test(hash)) return null;

  const pairs = [];
  const seen = new Set();
  for (const [key, value] of params.entries()) {
    if (key === "hash") continue;
    if (seen.has(key)) return null;
    seen.add(key);
    pairs.push([key, value]);
  }
  pairs.sort((left, right) => (left[0] < right[0] ? -1 : left[0] > right[0] ? 1 : 0));
  const dataCheckString = pairs.map(([key, value]) => `${key}=${value}`).join("\n");

  const secretKey = await hmacSha256(utf8("WebAppData"), utf8(botToken));
  const computed = hex(await hmacSha256(secretKey, utf8(dataCheckString)));
  if (!timingSafeEqual(computed, hash)) return null;

  const authDate = Number(params.get("auth_date"));
  if (!Number.isInteger(authDate) || authDate <= 0) return null;
  const nowSec = Math.floor(Number(nowMs) / 1000);
  if (!Number.isFinite(nowSec) || nowSec - authDate > MAX_AUTH_AGE_SEC) return null;
  if (!isPrivateChat(params.get("chat_type") || "")) return null;

  let user;
  try {
    user = JSON.parse(params.get("user") || "");
  } catch {
    return null;
  }
  if (!user || typeof user !== "object" || typeof user.id !== "number" || !Number.isFinite(user.id)) return null;
  return { userId: user.id };
}

async function handleSession(request, env, deps) {
  let body;
  try {
    body = await request.json();
  } catch {
    return json({ ok: false, error: "Could not verify this Telegram session." }, 400);
  }
  const initData = body && typeof body.initData === "string" ? body.initData : "";
  const nowMs = typeof deps.now === "function" ? deps.now() : Date.now();
  const verified = await validateInitData(initData, env.LEBXDBOT_TOKEN || "", nowMs);
  if (!verified) return json({ ok: false, error: "Could not verify this Telegram session." }, 401);
  return json({ ok: true });
}

async function serveApp(request, env) {
  if (env.ASSETS && typeof env.ASSETS.fetch === "function") return env.ASSETS.fetch(request);
  return new Response("not found", { status: 404 });
}

export async function handleMiniApp(request, env, deps = {}) {
  const url = new URL(request.url);
  if (url.pathname === SESSION_PATH) {
    if (request.method !== "POST") return json({ ok: false, error: "Could not verify this Telegram session." }, 405);
    return handleSession(request, env, deps);
  }
  const prefs = await handleMiniAppPrefs(request, env, deps);
  if (prefs) return prefs;
  const charts = await handleMiniAppCharts(request, env, deps);
  if (charts) return charts;
  if (
    (isMiniAppPath(url.pathname) || isLovePath(url.pathname)) &&
    (request.method === "GET" || request.method === "HEAD")
  ) {
    return serveApp(request, env);
  }
  return null;
}

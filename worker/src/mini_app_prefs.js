// Mini App chart settings. One KV value per Telegram user, same fields as the bot wizard.
import {
  defaultLetterboxdOptions,
  normalizeLetterboxdOptions,
} from "../../vm/letterboxd_genres.js";
import { isOwner } from "../../vm/letterboxd_owners.mjs";

async function validateInitData(initData, botToken, nowMs) {
  const auth = await import("./mini_app.js");
  return auth.validateInitData(initData, botToken, nowMs);
}

export const PREFS_PATH = "/lebxd/app/prefs";

export function appPrefsKey(userId) {
  return `lebxd:prefs:${userId}`;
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

async function readJson(request) {
  try {
    return await request.json();
  } catch {
    return null;
  }
}

async function verifiedUser(initData, env, deps) {
  const nowMs = typeof deps.now === "function" ? deps.now() : Date.now();
  return validateInitData(initData, env.LEBXDBOT_TOKEN || "", nowMs);
}

function prefsForViewer(options, admin) {
  const normalized = normalizeLetterboxdOptions(options);
  if (!admin) normalized.noRss = false;
  return normalized;
}

export async function loadAppPrefs(kv, userId, { admin = false } = {}) {
  if (!kv) return prefsForViewer(defaultLetterboxdOptions(), admin);
  const raw = await kv.get(appPrefsKey(userId));
  if (raw == null || raw === "") return prefsForViewer(defaultLetterboxdOptions(), admin);
  try {
    const parsed = JSON.parse(String(raw));
    if (!parsed || typeof parsed !== "object") return prefsForViewer(defaultLetterboxdOptions(), admin);
    return prefsForViewer(parsed, admin);
  } catch {
    return prefsForViewer(defaultLetterboxdOptions(), admin);
  }
}

export async function saveAppPrefs(kv, userId, options, { admin = false } = {}) {
  const normalized = prefsForViewer(options, admin);
  await kv.put(appPrefsKey(userId), JSON.stringify(normalized));
  return normalized;
}

async function handlePrefs(request, env, deps) {
  const body = await readJson(request);
  const initData = body && typeof body.initData === "string" ? body.initData : "";
  const verified = await verifiedUser(initData, env, deps);
  if (!verified) return json({ ok: false, error: "Could not verify this Telegram session." }, 401);
  if (!env.BOT_KV) return json({ ok: false, error: "Settings are not configured." }, 503);
  const admin = isOwner(verified.userId, env.LETTERBOXD_OWNER_IDS);
  if (body && body.options != null) {
    if (typeof body.options !== "object" || Array.isArray(body.options)) {
      return json({ ok: false, error: "Could not save the settings." }, 400);
    }
    const options = await saveAppPrefs(env.BOT_KV, verified.userId, body.options, { admin });
    return json({ ok: true, options, admin });
  }
  const options = await loadAppPrefs(env.BOT_KV, verified.userId, { admin });
  return json({ ok: true, options, admin });
}

export async function handleMiniAppPrefs(request, env, deps = {}) {
  const url = new URL(request.url);
  if (url.pathname !== PREFS_PATH) return null;
  if (request.method !== "POST") return json({ ok: false, error: "Could not read the settings." }, 405);
  return handlePrefs(request, env, deps);
}

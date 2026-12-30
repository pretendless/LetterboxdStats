// /login, /export and /logout for the owners in LETTERBOXD_OWNER_IDS, plus the API the
// GitHub Actions job calls back.
//
// The repository is public, so its run logs and artifacts are too. The job is
// therefore dispatched with a random job id only. It asks this Worker whose job that
// is. The job can never name a chat id: every read and write uses the id in the job
// record. This Worker stores session ciphertext and has no key to open it.
import { DEFAULT_REF, DEFAULT_REPO, dispatchUrl, githubHeaders, assertRef } from "../../vm/dispatch.js";
import {
  ACCOUNT_API_PREFIX,
  ACCOUNT_WORKFLOW,
  ACTIVE_TTL_S,
  JOB_TTL_S,
  LOGOUT_TTL_S,
  SESSION_TTL_S,
  accountActiveKey,
  accountJobKey,
  accountLogoutKey,
  accountSessionKey,
  accountText,
  endsSession,
  isJobId,
  isResult,
  ownerOfMessage,
  resultText,
} from "../../vm/letterboxd_account.js";
import { isOwner } from "../../vm/letterboxd_owners.mjs";
import { normalizeTelegramFileId } from "../../vm/letterboxd_genres.js";
import { cancelRun, openLetterboxdWizard } from "./letterboxd.js";

export const ACCOUNT_COMMANDS = new Set(["/login", "/export", "/logout"]);

const MIN_SECRET = 32;
const MAX_BODY = 256 * 1024;

const nowMs = (deps) => (typeof deps.now === "function" ? deps.now().getTime() : Date.now());

function newJobId() {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return `la-${[...bytes].map((b) => b.toString(16).padStart(2, "0")).join("")}`;
}

async function readJson(kv, key) {
  const raw = await kv.get(key);
  if (!raw) return null;
  try {
    return JSON.parse(raw);
  } catch {
    return null;
  }
}

async function readJob(kv, jobId) {
  if (!isJobId(jobId)) return null;
  const job = await readJson(kv, accountJobKey(jobId));
  return job && job.id === jobId ? job : null;
}

function writeJob(kv, job) {
  return kv.put(accountJobKey(job.id), JSON.stringify(job), { expirationTtl: JOB_TTL_S });
}

/** KV is eventually consistent, so /logout also leaves a time that outranks late saves. */
async function loggedOutSince(kv, chatId, jobCreatedAt) {
  return Number((await kv.get(accountLogoutKey(chatId))) || 0) >= Number(jobCreatedAt || 0);
}

async function readSession(kv, chatId) {
  const saved = await readJson(kv, accountSessionKey(chatId));
  if (!saved || !saved.data) return null;
  if (await loggedOutSince(kv, chatId, saved.jobCreatedAt)) return null;
  return saved;
}

async function clearActive(kv, job) {
  if ((await kv.get(accountActiveKey(job.chatId))) === job.id) await kv.delete(accountActiveKey(job.chatId));
}

export async function cancelAccountJob(env, chatId, deps = {}) {
  const kv = env.BOT_KV;
  const jobId = await kv.get(accountActiveKey(chatId));
  if (!jobId) return false;
  await kv.delete(accountActiveKey(chatId));
  const job = await readJob(kv, jobId);
  if (!job || job.status === "finished" || job.status === "cancelled") return false;
  await writeJob(kv, { ...job, status: "cancelled" });
  try {
    await cancelRun(deps.fetch || fetch, env, job.runId);
  } catch (err) {
    console.error("letterboxd account cancel failed", err && err.message);
  }
  return true;
}

async function startJob(env, chatId, mode, deps) {
  const kv = env.BOT_KV;
  const { send } = deps;
  for (const name of ["GHLEBXD_DISPATCH_TOKEN", "LEBXD_ACCOUNT_SECRET"]) {
    if (!env[name]) return send(env, chatId, accountText.notConfigured(name));
  }
  if (await kv.get(accountActiveKey(chatId))) return send(env, chatId, accountText.busy);
  if (mode === "export" && !(await readSession(kv, chatId))) return send(env, chatId, accountText.notSignedIn);

  const job = { id: newJobId(), chatId, mode, status: "pending", createdAt: nowMs(deps), runId: "" };
  await writeJob(kv, job);
  await kv.put(accountActiveKey(chatId), job.id, { expirationTtl: ACTIVE_TTL_S });
  await send(env, chatId, mode === "login" ? accountText.loginStarting : accountText.exportStarting);

  let status = "error";
  try {
    const res = await (deps.fetch || fetch)(dispatchUrl(env.GH_REPO || DEFAULT_REPO, ACCOUNT_WORKFLOW), {
      method: "POST",
      headers: githubHeaders(env.GHLEBXD_DISPATCH_TOKEN),
      body: JSON.stringify({ ref: assertRef(env.LETTERBOXD_REF || DEFAULT_REF), inputs: { job_id: job.id } }),
    });
    if (res.status === 204 || res.status === 200) return undefined;
    status = res.status;
  } catch (err) {
    console.error("letterboxd account dispatch failed", err && err.message);
  }
  await writeJob(kv, { ...job, status: "finished" });
  await clearActive(kv, job);
  return send(env, chatId, accountText.dispatchFailed(status));
}

async function logout(env, chatId, deps) {
  const kv = env.BOT_KV;
  const had = Boolean(await kv.get(accountSessionKey(chatId)));
  await kv.put(accountLogoutKey(chatId), String(nowMs(deps)), { expirationTtl: LOGOUT_TTL_S });
  await kv.delete(accountSessionKey(chatId));
  const cancelled = await cancelAccountJob(env, chatId, deps);
  const lines = [had ? accountText.loggedOut : accountText.nothingSaved];
  if (cancelled) lines.unshift(accountText.stopped);
  await deps.send(env, chatId, lines.join("\n\n"));
}

export async function handleAccountCommand(env, message, cmd, deps) {
  const chatId = message.chat.id;
  const owner = ownerOfMessage(message, env.LETTERBOXD_OWNER_IDS);
  // Everyone else gets what any unknown command gets: no reply and no job.
  if (!owner) return undefined;
  // Text after the command may be a password. Drop it unread and unlogged.
  if (/\s\S/.test(message.text)) {
    try {
      await deps.deleteMessage(env, chatId, message.message_id);
    } catch {
      console.error("letterboxd account: could not delete a command with arguments");
    }
    return deps.send(env, chatId, accountText.noArguments);
  }
  if (cmd === "/logout") return logout(env, owner, deps);
  return startJob(env, owner, cmd === "/login" ? "login" : "export", deps);
}

/** True when /stop from this message also stopped a sign-in or export. */
export async function stopAccountJob(env, message, deps) {
  const owner = ownerOfMessage(message, env.LETTERBOXD_OWNER_IDS);
  return owner ? cancelAccountJob(env, owner, deps) : false;
}

async function sameSecret(given, expected) {
  const digest = async (value) =>
    new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(String(value))));
  const [a, b] = await Promise.all([digest(given), digest(expected)]);
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a[i] ^ b[i];
  return diff === 0;
}

const reply = (status, body = {}) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" },
  });

async function claimJob(env, job, body) {
  const kv = env.BOT_KV;
  if (job.status !== "pending") return reply(409, { error: job.status });
  const runId = /^[0-9]{1,12}$/.test(String(body.run_id || "")) ? String(body.run_id) : "";
  await writeJob(kv, { ...job, status: "running", runId });
  const out = { mode: job.mode, chat_id: job.chatId };
  if (job.mode === "export") {
    const saved = await readSession(kv, job.chatId);
    out.session = saved ? saved.data : "";
  }
  return reply(200, out);
}

async function saveSession(env, job, body) {
  const kv = env.BOT_KV;
  const data = String(body.session || "");
  if (!/^[A-Za-z0-9+/]{64,}={0,2}$/.test(data)) return reply(400, { error: "session" });
  if (await loggedOutSince(kv, job.chatId, job.createdAt)) return reply(409, { error: "logged out" });
  await kv.put(accountSessionKey(job.chatId), JSON.stringify({ v: 1, jobCreatedAt: job.createdAt, data }), {
    expirationTtl: SESSION_TTL_S,
  });
  return reply(200, { ok: true });
}

async function finishJob(env, job, text, deps) {
  await writeJob(env.BOT_KV, { ...job, status: "finished" });
  await clearActive(env.BOT_KV, job);
  if (text) await deps.send(env, job.chatId, text);
  return reply(200, { ok: true });
}

/** POST /lebxd/account/<action>, called only by letterboxd-account.yml. */
export async function handleAccountApi(request, env, deps) {
  const expected = String(env.LEBXD_ACCOUNT_SECRET || "");
  const given = (request.headers.get("authorization") || "").replace(/^Bearer /, "");
  if (expected.length < MIN_SECRET || !(await sameSecret(given, expected))) return reply(401, { error: "unauthorized" });

  const text = await request.text();
  if (text.length > MAX_BODY) return reply(413, { error: "too large" });
  let body;
  try {
    body = JSON.parse(text);
  } catch {
    return reply(400, { error: "json" });
  }
  const job = await readJob(env.BOT_KV, body && body.job_id);
  if (!job) return reply(404, { error: "job" });
  if (!isOwner(job.chatId, env.LETTERBOXD_OWNER_IDS)) return reply(403, { error: "owner" });

  const action = new URL(request.url).pathname.slice(ACCOUNT_API_PREFIX.length);
  if (action === "claim") return claimJob(env, job, body);
  if (action === "finish") {
    if (job.status === "cancelled" || job.status === "finished") return reply(200, { ok: true });
    const result = isResult(body.result) ? body.result : "failed";
    if (endsSession(result)) await env.BOT_KV.delete(accountSessionKey(job.chatId));
    return finishJob(env, job, resultText(result, body.name), deps);
  }
  if (job.status !== "running") return reply(409, { error: job.status });
  if (action === "session") return saveSession(env, job, body);
  if (action === "export") {
    const fileId = normalizeTelegramFileId(body.file_id);
    if (!fileId) return reply(400, { error: "file" });
    if (job.mode === "login") await deps.send(env, job.chatId, resultText("signed_in", body.name));
    // Same step a manual upload reaches, minus the copy that goes to LOGIN_CHAT_IDS.
    await openLetterboxdWizard(env, job.chatId, fileId, { since: new Date(nowMs(deps)).toISOString() }, deps);
    return finishJob(env, job, "", deps);
  }
  return reply(404, { error: "action" });
}

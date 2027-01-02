// Mini App STATS: ZIP upload, chart run, and media. Identity comes from verified initData.
import { cancelRunUrl, githubHeaders } from "../../vm/dispatch.js";
import {
  cleanChartProgress,
  hmacHex,
  macEqual,
  progressFromSteps,
  progressMacMessage,
  startingProgress,
  workflowJobUrl,
  workflowJobsUrl,
  APP_PROGRESS_STEPS,
} from "./mini_app_progress.js";
import {
  DEFAULT_REF,
  DEFAULT_REPO,
  LIBRARY_SOURCE,
  TEST_SOURCE,
  decodeActiveLetterboxd,
  dispatchLetterboxdWorkflow,
  isSavedLibrarySource,
  encodeActiveLetterboxd,
  findLetterboxdRun,
  letterboxdActiveKey,
  letterboxdCancelKey,
  letterboxdJobKey,
  newLetterboxdJobId,
} from "../../vm/letterboxd_genres.js";
import { isOwner } from "../../vm/letterboxd_owners.mjs";
import { loadAppPrefs } from "./mini_app_prefs.js";
async function validateInitData(initData, botToken, nowMs) {
  const auth = await import("./mini_app.js");
  return auth.validateInitData(initData, botToken, nowMs);
}

export const APP_ZIP_MAX = 24 * 1024 * 1024;
const JOB_ID = /^lb-[0-9A-Za-z._-]{1,76}$/;
const MEDIA_NAME = /^[a-z0-9_]+\.(png|mp4)$/;
const START_PATH = "/lebxd/app/start";
const ZIP_PATH = "/lebxd/app/zip";
const RUN_PATH = "/lebxd/app/run";
const STATE_PATH = "/lebxd/app/state";
const MEDIA_PREFIX = "/lebxd/app/media/";
const PROGRESS_PATH = "/lebxd/app/progress";

export function appZipKey(userId) {
  return `lebxd:zip:${userId}`;
}

export function appZipFlagKey(userId) {
  return `lebxd:haszip:${userId}`;
}

export function appLibraryKey(userId) {
  return `lebxd:library:${userId}`;
}

export function appRunKey(jobId) {
  return `lebxd:run:${jobId}`;
}

export function appProgressKey(jobId) {
  return `lebxd:progress:${jobId}`;
}

export function appProgressSlotKey(jobId, slot) {
  return `lebxd:progress:${jobId}:${slot}`;
}

const PROGRESS_SLOT_TTL_SEC = 3600;

function progressSlotNow(nowMs = Date.now()) {
  return Math.max(0, Math.floor(Number(nowMs) || 0));
}

function nowMsOf(deps) {
  if (!deps || typeof deps.now !== "function") return Date.now();
  const value = deps.now();
  if (value instanceof Date) return value.getTime();
  const n = Number(value);
  return Number.isFinite(n) ? n : Date.now();
}

export function appMediaKey(jobId, name) {
  return `lebxd:media:${jobId}:${name}`;
}

export function appLatestKey(userId) {
  return `lebxd:app:${userId}`;
}

export function appLastDoneKey(userId) {
  return `lebxd:applast:${userId}`;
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

function isZipBytes(bytes) {
  return bytes && bytes.byteLength >= 4 && bytes[0] === 0x50 && bytes[1] === 0x4b;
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

async function kvText(kv, key) {
  if (!kv) return null;
  // Run status changes while the Mini App polls. The default KV cache can keep
  // "building" for a minute after publish, so read these keys at the minimum TTL.
  const value = await kv.get(key, { cacheTtl: 30 });
  return value == null || value === "" ? null : String(value);
}

async function kvBytes(kv, key) {
  if (!kv) return null;
  const value = await kv.get(key, "arrayBuffer");
  if (!value) return null;
  return value instanceof ArrayBuffer ? new Uint8Array(value) : new Uint8Array(value);
}

async function readRun(kv, jobId) {
  const raw = await kvText(kv, appRunKey(jobId));
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" ? parsed : null;
  } catch {
    return null;
  }
}

function parsePostedProgress(raw) {
  if (!raw) return null;
  try {
    return cleanChartProgress(JSON.parse(raw));
  } catch {
    return null;
  }
}

async function writePostedProgress(kv, jobId, clean, nowMs = Date.now()) {
  const body = JSON.stringify(clean);
  const slot = progressSlotNow(nowMs);
  // A new slot key is a cold read. The stable key can stay cached for 30 seconds,
  // which would freeze the Mini App count until that cache expires or the page reloads.
  await kv.put(appProgressSlotKey(jobId, slot), body, { expirationTtl: PROGRESS_SLOT_TTL_SEC });
  await kv.put(appProgressKey(jobId), body);
}

async function latestProgressSlotKey(kv, jobId) {
  if (!kv || typeof kv.list !== "function") return "";
  const prefix = `lebxd:progress:${jobId}:`;
  let cursor;
  let bestSlot = -1;
  let bestName = "";
  for (let page = 0; page < 5; page += 1) {
    const listed = await kv.list(cursor ? { prefix, cursor, limit: 100 } : { prefix, limit: 100 });
    for (const entry of (listed && listed.keys) || []) {
      const name = String((entry && entry.name) || "");
      if (!name.startsWith(prefix)) continue;
      const slot = Number(name.slice(prefix.length));
      if (Number.isFinite(slot) && slot > bestSlot) {
        bestSlot = slot;
        bestName = name;
      }
    }
    if (!listed || listed.list_complete !== false || !listed.cursor) break;
    cursor = listed.cursor;
  }
  return bestName;
}

async function readPostedProgress(kv, jobId, run, nowMs = Date.now()) {
  void nowMs;
  try {
    const slotKey = await latestProgressSlotKey(kv, jobId);
    const slotted = parsePostedProgress(slotKey ? await kvText(kv, slotKey) : null);
    if (slotted) return slotted;
  } catch {
    // Fall through to the stable key used before slot writes.
  }
  const cached = parsePostedProgress(await kvText(kv, appProgressKey(jobId)));
  if (cached) return cached;
  return cleanChartProgress(run && run.chartProgress);
}

function sourceFor({ owner, library, zip, noRss }) {
  if (owner && noRss) return TEST_SOURCE;
  if (owner && library) return LIBRARY_SOURCE;
  // STATS reads this account's saved library and public feed. A ZIP upload stays a ZIP run.
  if (zip || library) return LIBRARY_SOURCE;
  if (owner) return LIBRARY_SOURCE;
  return "";
}

async function rememberDoneRun(kv, userId, jobId, run) {
  if (!run || run.status !== "done" || String(run.userId) !== String(userId)) return;
  await kv.put(appLastDoneKey(userId), jobId);
}

async function cancelBuildingRun(env, userId, jobId, run, deps) {
  const kv = env.BOT_KV;
  const chatId = String(userId);
  await kv.put(letterboxdCancelKey(jobId), "1");
  const active = decodeActiveLetterboxd(await kvText(kv, letterboxdActiveKey(chatId)));
  if (active && active.jobId === jobId) {
    await kv.put(
      letterboxdActiveKey(chatId),
      encodeActiveLetterboxd({ ...active, status: "cancelled" }),
    );
  }
  if (run && run.status === "building") {
    await kv.put(
      appRunKey(jobId),
      JSON.stringify({ ...run, status: "failed", error: "A new export was uploaded." }),
    );
  }
  const runId = active && active.jobId === jobId ? active.runId : "";
  if (!runId || !env.GHLEBXD_DISPATCH_TOKEN) return;
  const fetchImpl = deps.fetch || fetch;
  const repo = env.GH_REPO || DEFAULT_REPO;
  try {
    await fetchImpl(cancelRunUrl(repo, runId), {
      method: "POST",
      headers: githubHeaders(env.GHLEBXD_DISPATCH_TOKEN),
    });
  } catch (err) {
    console.error("mini app cancel failed", err && err.message);
  }
}

async function startAppRun(env, userId, deps, { fromZip = false } = {}) {
  const kv = env.BOT_KV;
  const latestId = await kvText(kv, appLatestKey(userId));
  if (latestId && JOB_ID.test(latestId)) {
    const current = await readRun(kv, latestId);
    if (current && String(current.userId) === String(userId) && current.status === "building") {
      if (!fromZip) return { ok: true, status: "building", jobId: latestId };
      await cancelBuildingRun(env, userId, latestId, current, deps);
    } else {
      await rememberDoneRun(kv, userId, latestId, current);
    }
  }

  const owner = isOwner(userId, env.LETTERBOXD_OWNER_IDS);
  const library = Boolean(await kvText(kv, appLibraryKey(userId)));
  const zip = Boolean(await kvText(kv, appZipFlagKey(userId)));
  const options = await loadAppPrefs(kv, userId, { admin: owner });
  // A newly uploaded ZIP is always charted as that export, even when a library
  // already exists or NoRSS would send STATS down the /test path.
  const source = fromZip ? "zip" : sourceFor({ owner, library, zip, noRss: owner && options.noRss });
  if (!source) return { ok: true, needZip: true };

  if (!env.GHLEBXD_DISPATCH_TOKEN) {
    return { ok: false, error: "Charts are not configured." };
  }

  const jobId = newLetterboxdJobId(typeof deps.now === "function" ? deps.now : () => new Date());
  const createdAt = typeof deps.now === "function" ? deps.now().toISOString() : new Date().toISOString();
  const startedAt = typeof deps.now === "function" ? deps.now().getTime() : Date.now();
  const chatId = String(userId);
  const run = {
    userId: chatId,
    delivery: "app",
    source,
    status: "building",
    files: [],
    error: "",
    needZip: false,
  };
  await kv.put(appRunKey(jobId), JSON.stringify(run));
  await writePostedProgress(kv, jobId, { step: "start", done: 0, total: 1 }, startedAt);
  await kv.put(appLatestKey(userId), jobId);
  await kv.put(
    letterboxdJobKey(jobId),
    JSON.stringify({
      id: jobId,
      chatId,
      fileId: "",
      source,
      status: "pending",
      createdAt,
      options,
      delivery: "app",
    }),
  );
  await kv.put(
    letterboxdActiveKey(chatId),
    encodeActiveLetterboxd({ jobId, chatId, status: "pending", startedAt, runId: "" }),
  );

  const fetchImpl = deps.fetch || fetch;
  const repo = env.GH_REPO || DEFAULT_REPO;
  const workflow = env.LETTERBOXD_WORKFLOW;
  const ref = env.LETTERBOXD_REF || env.GH_GHRUN_REF || DEFAULT_REF;
  const background = async () => {
    if (await kvText(kv, letterboxdCancelKey(jobId))) {
      await kv.put(appRunKey(jobId), JSON.stringify({ ...run, status: "failed", error: "The run was stopped." }));
      return;
    }
    let dispatched;
    try {
      dispatched = await dispatchLetterboxdWorkflow(fetchImpl, {
        token: env.GHLEBXD_DISPATCH_TOKEN,
        repo,
        workflow,
        ref,
        jobId,
        chatId,
        fileId: "",
        source: isSavedLibrarySource(source) ? source : undefined,
        options,
        appZip: !isSavedLibrarySource(source),
      });
    } catch (err) {
      console.error("mini app dispatch failed", err && err.message);
      dispatched = { ok: false };
    }
    if (!dispatched.ok) {
      await kv.put(
        appRunKey(jobId),
        JSON.stringify({ ...run, status: "failed", error: "Could not start the charts." }),
      );
      return;
    }
    try {
      const found = await findLetterboxdRun(fetchImpl, {
        token: env.GHLEBXD_DISPATCH_TOKEN,
        repo,
        workflow,
        startedAt,
        sleep: deps.sleep,
      });
      if (found && found.id) {
        await kv.put(
          letterboxdActiveKey(chatId),
          encodeActiveLetterboxd({ jobId, chatId, status: "running", startedAt, runId: found.id }),
        );
        const current = await readRun(kv, jobId);
        if (current && current.status === "building") {
          await kv.put(appRunKey(jobId), JSON.stringify({ ...current, githubRunId: found.id }));
        }
      }
    } catch (err) {
      console.error("mini app run lookup failed", err && err.message);
    }
  };
  if (deps.waitUntil) deps.waitUntil(background());
  else {
    await background();
    const finished = await readRun(kv, jobId);
    if (finished && finished.status === "failed") {
      return { ok: false, error: finished.error || "Could not start the charts." };
    }
  }
  return { ok: true, status: "building", jobId };
}

async function handleStart(request, env, deps) {
  const body = await readJson(request);
  const initData = body && typeof body.initData === "string" ? body.initData : "";
  const verified = await verifiedUser(initData, env, deps);
  if (!verified) return json({ ok: false, error: "Could not verify this Telegram session." }, 401);
  if (!env.BOT_KV) return json({ ok: false, error: "Charts are not configured." }, 503);
  const started = await startAppRun(env, verified.userId, deps);
  return json(started, started.ok ? 200 : 503);
}

async function handleZip(request, env, deps) {
  const initData = request.headers.get("X-Telegram-Init-Data") || "";
  const verified = await verifiedUser(initData, env, deps);
  if (!verified) return json({ ok: false, error: "Could not verify this Telegram session." }, 401);
  if (!env.BOT_KV) return json({ ok: false, error: "Charts are not configured." }, 503);
  const bytes = new Uint8Array(await request.arrayBuffer());
  if (!bytes.byteLength) return json({ ok: false, error: "Send a Letterboxd export ZIP." }, 400);
  if (bytes.byteLength > APP_ZIP_MAX) return json({ ok: false, error: "That ZIP is too large." }, 413);
  if (!isZipBytes(bytes)) return json({ ok: false, error: "Send a Letterboxd export ZIP." }, 400);
  await env.BOT_KV.put(appZipKey(verified.userId), bytes);
  await env.BOT_KV.put(appZipFlagKey(verified.userId), "1");
  const started = await startAppRun(env, verified.userId, deps, { fromZip: true });
  return json(started, started.ok ? 200 : 503);
}

function runView(jobId, run, progress = null) {
  const view = {
    jobId,
    status: run.status || "building",
    needZip: Boolean(run.needZip),
    error: run.error || "",
    files: Array.isArray(run.files) ? run.files : [],
    animationReason: typeof run.animationReason === "string" ? run.animationReason : "",
    note: typeof run.note === "string" ? run.note : "",
  };
  if (view.status === "building") view.progress = progress || startingProgress();
  return view;
}

async function githubRunIdFor(env, deps, userId, jobId, run) {
  const kv = env.BOT_KV;
  if (run && /^[0-9]{1,12}$/.test(String(run.githubRunId || ""))) return String(run.githubRunId);
  const active = decodeActiveLetterboxd(await kvText(kv, letterboxdActiveKey(userId)));
  if (active && active.jobId === jobId && /^[0-9]{1,12}$/.test(active.runId)) return active.runId;
  if (!env.GHLEBXD_DISPATCH_TOKEN) return "";
  const startedAt = active && active.jobId === jobId ? active.startedAt : 0;
  if (!startedAt) return "";
  try {
    const found = await findLetterboxdRun(deps.fetch || fetch, {
      token: env.GHLEBXD_DISPATCH_TOKEN,
      repo: env.GH_REPO || DEFAULT_REPO,
      workflow: env.LETTERBOXD_WORKFLOW,
      startedAt,
      attempts: 1,
    });
    return found && found.id ? String(found.id) : "";
  } catch {
    return "";
  }
}

function githubReadHeaders(token) {
  if (token) return githubHeaders(token);
  return {
    accept: "application/vnd.github+json",
    "user-agent": "lebxdbot",
    "x-github-api-version": "2022-11-28",
  };
}

async function githubJson(fetchImpl, url, token) {
  const first = await fetchImpl(url, { headers: githubReadHeaders(token) });
  if (first.ok) return first.json();
  if (!token) return null;
  const retry = await fetchImpl(url, { headers: githubReadHeaders("") });
  if (!retry.ok) return null;
  return retry.json();
}

async function jobWithSteps(fetchImpl, repo, token, job) {
  if (job && Array.isArray(job.steps) && job.steps.length) return job;
  const jobId = job && job.id;
  if (!jobId) return job || null;
  try {
    const detail = await githubJson(fetchImpl, workflowJobUrl(repo, jobId), token);
    return detail && typeof detail === "object" ? detail : job;
  } catch {
    return job;
  }
}

async function liveProgress(env, deps, userId, jobId, run) {
  const chart = await readPostedProgress(env.BOT_KV, jobId, run, nowMsOf(deps));
  const runId = await githubRunIdFor(env, deps, userId, jobId, run);
  if (!runId) return progressFromSteps([], chart);
  const fetchImpl = deps.fetch || fetch;
  const repo = env.GH_REPO || DEFAULT_REPO;
  const token = env.GHLEBXD_DISPATCH_TOKEN || "";
  try {
    const body = await githubJson(fetchImpl, workflowJobsUrl(repo, runId), token);
    const jobs = Array.isArray(body && body.jobs) ? body.jobs : [];
    const listed = jobs.find((entry) => entry && Array.isArray(entry.steps) && entry.steps.length) || jobs[0];
    const job = await jobWithSteps(fetchImpl, repo, token, listed);
    if (job && job.status === "completed" && !(Array.isArray(job.steps) && job.steps.length)) {
      return progressFromSteps([], chart || { step: "publish", done: 1, total: 1 });
    }
    return progressFromSteps(job && job.steps, chart);
  } catch {
    return progressFromSteps([], chart);
  }
}

async function ownedRun(kv, userId, jobId) {
  if (!jobId || !JOB_ID.test(jobId)) return null;
  const run = await readRun(kv, jobId);
  if (!run || String(run.userId) !== String(userId)) return null;
  return run;
}

async function handleState(request, env, deps) {
  const body = await readJson(request);
  const initData = body && typeof body.initData === "string" ? body.initData : "";
  const verified = await verifiedUser(initData, env, deps);
  if (!verified) return json({ ok: false, error: "Could not verify this Telegram session." }, 401);
  const kv = env.BOT_KV;
  const userId = verified.userId;
  const latestId = await kvText(kv, appLatestKey(userId));
  const latest = await ownedRun(kv, userId, latestId);
  if (latest && latest.status === "done") await rememberDoneRun(kv, userId, latestId, latest);
  let lastId = await kvText(kv, appLastDoneKey(userId));
  if (latest && latest.status === "done") lastId = latestId;
  const last = await ownedRun(kv, userId, lastId);
  const buildingProgress =
    latest && latest.status === "building" ? await liveProgress(env, deps, userId, latestId, latest) : null;
  return json({
    ok: true,
    building: latest && latest.status === "building" ? runView(latestId, latest, buildingProgress) : null,
    last: last && last.status === "done" ? runView(lastId, last) : null,
    failed: latest && latest.status === "failed" ? runView(latestId, latest) : null,
  });
}

async function handleRun(request, env, deps) {
  const body = await readJson(request);
  const initData = body && typeof body.initData === "string" ? body.initData : "";
  const verified = await verifiedUser(initData, env, deps);
  if (!verified) return json({ ok: false, error: "Could not verify this Telegram session." }, 401);
  const jobId = body && typeof body.jobId === "string" ? body.jobId : "";
  if (!JOB_ID.test(jobId)) return json({ ok: false, error: "That chart run was not found." }, 404);
  const run = await readRun(env.BOT_KV, jobId);
  if (!run || String(run.userId) !== String(verified.userId)) {
    return json({ ok: false, error: "That chart run was not found." }, 404);
  }
  const progress =
    (run.status || "building") === "building" ? await liveProgress(env, deps, verified.userId, jobId, run) : null;
  return json({
    ok: true,
    status: run.status || "building",
    jobId,
    needZip: Boolean(run.needZip),
    error: run.error || "",
    files: Array.isArray(run.files) ? run.files : [],
    animationReason: typeof run.animationReason === "string" ? run.animationReason : "",
    note: typeof run.note === "string" ? run.note : "",
    ...(progress ? { progress } : {}),
  });
}

async function handleProgress(request, env, deps = {}) {
  const body = await readJson(request);
  const jobId = body && typeof body.jobId === "string" ? body.jobId : "";
  const step = body && typeof body.step === "string" ? body.step : "";
  const done = body && body.done;
  const total = body && body.total;
  const mac = body && typeof body.mac === "string" ? body.mac : "";
  if (!JOB_ID.test(jobId) || !APP_PROGRESS_STEPS.has(step) || !env.LEBXDBOT_TOKEN) {
    return json({ ok: false, error: "That chart run was not found." }, 404);
  }
  const doneN = Math.max(0, Math.floor(Number(done) || 0));
  const totalN = Math.max(0, Math.floor(Number(total) || 0));
  const clean = cleanChartProgress({ step, done: doneN, total: totalN });
  if (!clean) return json({ ok: false, error: "That chart run was not found." }, 404);
  const expect = await hmacHex(env.LEBXDBOT_TOKEN, progressMacMessage(jobId, step, doneN, totalN));
  if (!macEqual(mac, expect)) return json({ ok: false, error: "That chart run was not found." }, 404);
  const run = await readRun(env.BOT_KV, jobId);
  if (!run || run.delivery !== "app" || run.status !== "building") {
    return json({ ok: false, error: "That chart run was not found." }, 404);
  }
  const previous = await readPostedProgress(env.BOT_KV, jobId, run, nowMsOf(deps));
  if (previous) {
    const order = [...APP_PROGRESS_STEPS];
    const before = order.indexOf(previous.step);
    const next = order.indexOf(clean.step);
    if (next < before || (next === before && clean.total === previous.total && clean.done < previous.done)) {
      return json({ ok: true });
    }
  }
  // Keep progress off the run record. A cached building copy written back here
  // could drop githubRunId or undo the publish that marked the run done.
  await writePostedProgress(env.BOT_KV, jobId, clean, nowMsOf(deps));
  return json({ ok: true });
}

async function handleMedia(request, env, deps, pathname) {
  const initData = request.headers.get("X-Telegram-Init-Data") || "";
  const verified = await verifiedUser(initData, env, deps);
  if (!verified) return json({ ok: false, error: "Could not verify this Telegram session." }, 401);
  const rest = pathname.slice(MEDIA_PREFIX.length);
  const slash = rest.indexOf("/");
  const jobId = slash === -1 ? "" : rest.slice(0, slash);
  const name = slash === -1 ? "" : rest.slice(slash + 1);
  if (!JOB_ID.test(jobId) || !MEDIA_NAME.test(name)) {
    return json({ ok: false, error: "That chart was not found." }, 404);
  }
  const run = await readRun(env.BOT_KV, jobId);
  if (!run || String(run.userId) !== String(verified.userId) || (run.status !== "done" && run.status !== "building")) {
    return json({ ok: false, error: "That chart was not found." }, 404);
  }
  const allowed = Array.isArray(run.files) && run.files.some((file) => file && file.name === name);
  if (!allowed) return json({ ok: false, error: "That chart was not found." }, 404);
  const bytes = await kvBytes(env.BOT_KV, appMediaKey(jobId, name));
  if (!bytes) return json({ ok: false, error: "That chart was not found." }, 404);
  return new Response(bytes, {
    headers: {
      "content-type": name.endsWith(".mp4") ? "video/mp4" : "image/png",
      "cache-control": "no-store",
    },
  });
}

export async function handleMiniAppCharts(request, env, deps = {}) {
  const url = new URL(request.url);
  if (url.pathname === START_PATH) {
    if (request.method !== "POST") return json({ ok: false, error: "Could not start the charts." }, 405);
    return handleStart(request, env, deps);
  }
  if (url.pathname === ZIP_PATH) {
    if (request.method !== "POST") return json({ ok: false, error: "Send a Letterboxd export ZIP." }, 405);
    return handleZip(request, env, deps);
  }
  if (url.pathname === RUN_PATH) {
    if (request.method !== "POST") return json({ ok: false, error: "That chart run was not found." }, 405);
    return handleRun(request, env, deps);
  }
  if (url.pathname === PROGRESS_PATH) {
    if (request.method !== "POST") return json({ ok: false, error: "That chart run was not found." }, 405);
    return handleProgress(request, env, deps);
  }
  if (url.pathname === STATE_PATH) {
    if (request.method !== "POST") return json({ ok: false, error: "That chart run was not found." }, 405);
    return handleState(request, env, deps);
  }
  if (url.pathname.startsWith(MEDIA_PREFIX)) {
    if (request.method !== "GET" && request.method !== "HEAD") {
      return json({ ok: false, error: "That chart was not found." }, 405);
    }
    return handleMedia(request, env, deps, url.pathname);
  }
  return null;
}


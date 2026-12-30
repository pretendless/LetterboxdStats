// GitHub Actions job behind /login and /export.
// Usage: node scripts/letterboxd_account_run.mjs claim | run | report-failure
//
// Run logs of this repository are public. This file prints fixed words only: no chat
// id, link, cookie, file name, page address or error text from a site.
import { appendFileSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { connect } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { setTimeout as sleep } from "node:timers/promises";
import { fileURLToPath } from "node:url";
import {
  ACCOUNT_API_PREFIX,
  LINK_OPEN_MINUTES,
  MAX_ZIP_BYTES,
  WINDOW_MINUTES,
  WINDOW_PATH,
  accountText,
  isJobId,
} from "../vm/letterboxd_account.js";
import { isOwnerId } from "../vm/letterboxd_owners.mjs";
import {
  EXPORT_PATH,
  SIGN_IN_PATH,
  SITE,
  freePort,
  hasDiary,
  leftSignIn,
  startBrowser,
  startProcess,
  until,
} from "./letterboxd_account_browser.mjs";
import { createGate } from "./letterboxd_account_gate.mjs";
import { newWindowId, openRelay } from "./letterboxd_account_relay.mjs";
import {
  assertSessionKey,
  decryptSession,
  encryptSession,
  hasSignInCookie,
  signedInName,
  siteCookies,
  toCdpCookies,
} from "./letterboxd_account_session.mjs";

const MINUTE = 60_000;
const DEFAULT_TIMES = {
  openMs: LINK_OPEN_MINUTES * MINUTE,
  windowMs: WINDOW_MINUTES * MINUTE,
  // A check that has not cleared by itself in this time needs a person, so export stops.
  pageMs: 30_000,
  downloadMs: 4 * MINUTE,
  pollMs: 1500,
};

export function workerApi({ base, secret, jobId, fetchImpl = fetch }) {
  return async (action, body = {}) => {
    const res = await fetchImpl(`${base}${ACCOUNT_API_PREFIX}${action}`, {
      method: "POST",
      headers: { authorization: `Bearer ${secret}`, "content-type": "application/json" },
      body: JSON.stringify({ ...body, job_id: jobId }),
      signal: AbortSignal.timeout(30_000),
    });
    return { status: res.status, ok: res.ok, body: await res.json().catch(() => ({})) };
  };
}

export function telegramApi({ token, base = "https://api.telegram.org", fetchImpl = fetch }) {
  return async (method, params) => {
    const form = params instanceof FormData;
    let body;
    try {
      const res = await fetchImpl(`${base}/bot${token}/${method}`, {
        method: "POST",
        headers: form ? {} : { "content-type": "application/json" },
        body: form ? params : JSON.stringify(params),
        signal: AbortSignal.timeout(120_000),
      });
      body = await res.json();
    } catch (err) {
      // The original error can carry the request URL, which contains the bot token.
      const code = String((err && err.cause && err.cause.code) || "");
      throw new Error(`telegram ${method} ${/^[A-Z_]{3,40}$/.test(code) ? code : "network"}`);
    }
    if (!body.ok) throw new Error(`telegram ${method} ${Number(body.error_code) || "refused"}`);
    return body.result;
  };
}

/** Why a step threw, in words that are safe in a public log. Page and browser error text is not. */
export function safeReason(err) {
  const message = String((err && err.message) || "");
  return /^(telegram [A-Za-z]+ [A-Za-z0-9_]+|browser closed|no answer|virtual screen|chrome did not start|devtools)$/.test(message)
    ? message
    : "other";
}

/** noVNC's page loads even when x11vnc is dead, so ask x11vnc itself. */
function greets(port) {
  return new Promise((resolve) => {
    const socket = connect(port, "127.0.0.1");
    const done = (ok) => {
      socket.destroy();
      resolve(ok);
    };
    socket.setTimeout(2000, () => done(false));
    socket.once("data", (data) => done(String(data).startsWith("RFB ")));
    socket.once("error", () => done(false));
    socket.once("close", () => done(false));
  });
}

/** x11vnc and noVNC on localhost, the one-time gate in front, the public address in front of that. */
async function openWindow({ display, workDir, openMs, tunnel, signal, relay, novncDir = "/usr/share/novnc" }) {
  const closers = [];
  const close = () => closers.splice(0).reverse().forEach((fn) => fn());
  try {
    const [vncPort, webPort] = [await freePort(), await freePort()];
    const vnc = startProcess("x11vnc", [
      "-display", display, "-localhost", "-rfbport", String(vncPort), "-forever", "-nopw", "-quiet",
      "-noxdamage", "-noremote", "-nocmds",
      // Paste into the window works. Nothing is copied out of it.
      "-noprimary", "-noclipboard",
    ]);
    // SIGTERM lets x11vnc free its shared memory. The gate, the only way in, is already closed by then.
    closers.push(() => vnc.kill("SIGTERM"));
    const web = startProcess("websockify", ["--web", novncDir, `127.0.0.1:${webPort}`, `127.0.0.1:${vncPort}`]);
    closers.push(() => web.kill("SIGKILL"));
    const up = await until(async () => {
      if (vnc.exitCode !== null) return "dead";
      try {
        return (await fetch(`http://127.0.0.1:${webPort}/vnc.html`)).ok && (await greets(vncPort));
      } catch {
        return false;
      }
    }, 20_000);
    if (up !== true) throw new Error("novnc");
    const windowId = tunnel === openRelay ? newWindowId() : "";
    const publicBase = windowId ? `${WINDOW_PATH}${windowId}` : "";
    const gate = createGate({ upstreamPort: webPort, openMs, publicBase });
    const port = await gate.listen();
    closers.push(() => gate.close());
    const outside = await tunnel(port, workDir, { probe: gate.probe, signal, publicBase, windowId, ...relay });
    closers.push(outside.close);
    return { gate, url: `${outside.url}/#${gate.token}`, close };
  } catch (err) {
    close();
    throw err;
  }
}

/** Wait while the owner signs in by hand. Resolves once the export page itself opens. */
export async function waitForSignIn(browser, gate, { site, host, deadline, pollMs }) {
  let checking = false;
  let checkedAt = 0;
  let tried = "";
  while (Date.now() < deadline) {
    if (gate.expired()) return "link_unused";
    if (checking) {
      const state = await browser.state();
      if (state === "export") return "";
      // On a check, keep waiting: the owner can complete it in the window.
      if (state === "sign_in" || (state === "unknown" && Date.now() - checkedAt > 20_000)) {
        checking = false;
        if (state === "unknown") await browser.goto(SIGN_IN_PATH);
      }
    } else {
      const cookies = siteCookies(await browser.cookies(), host);
      const url = await browser.url();
      const left = leftSignIn(url, site);
      // Try once per change, so a wrong guess cannot keep reloading the owner's page.
      const mark = JSON.stringify([left && url, cookies.filter((c) => hasSignInCookie([c])).map((c) => c.value)]);
      if ((left || hasSignInCookie(cookies)) && mark !== tried) {
        tried = mark;
        checking = true;
        checkedAt = Date.now();
        await browser.goto(EXPORT_PATH);
      }
    }
    await sleep(pollMs);
  }
  return "login_timeout";
}

async function handOver({ path, chatId, name, worker, telegram }) {
  const form = new FormData();
  form.set("chat_id", chatId);
  form.set("caption", accountText.zipCaption);
  form.set("document", new Blob([readFileSync(path)], { type: "application/zip" }), "letterboxd-export.zip");
  const sent = await telegram("sendDocument", form);
  const fileId = sent && sent.document && sent.document.file_id;
  if (!fileId) throw new Error("telegram document");
  return worker("export", { file_id: fileId, name });
}

const STOPPED = "stopped";

async function login(ctx) {
  const { browser, job, key, site, host, times, worker, telegram, workDir, tunnel, signal, relay } = ctx;
  let window;
  try {
    window = await openWindow({ display: browser.display, workDir, openMs: times.openMs, tunnel, signal, relay });
  } catch {
    return { result: signal && signal.aborted ? STOPPED : "tunnel_failed" };
  }
  if (signal && signal.aborted) {
    // Cleanup has already run.
    window.close();
    return { result: STOPPED };
  }
  ctx.cleanups.push(async () => window.close());
  window.gate.start();
  ctx.stage = "link";
  const message = await telegram("sendMessage", {
    chat_id: job.chat_id,
    text: accountText.link(window.url),
    protect_content: true,
    link_preview_options: { is_disabled: true },
  });
  ctx.cleanups.push(() => telegram("deleteMessage", { chat_id: job.chat_id, message_id: message.message_id }));
  console.log("link: sent");

  ctx.stage = "sign-in";
  const deadline = Date.now() + times.windowMs;
  const problem = await waitForSignIn(browser, window.gate, { site, host, deadline, pollMs: times.pollMs });
  if (problem) return { result: problem };

  ctx.stage = "session";
  const save = async () => {
    const cookies = siteCookies(await browser.cookies(), host);
    return { cookies, res: await worker("session", { session: encryptSession(cookies, job.chat_id, key) }) };
  };
  const { cookies, res } = await save();
  if (res.status === 409) return { result: STOPPED };
  if (!res.ok) throw new Error("session");
  const name = signedInName(cookies);
  // The session is stored now, so a failure below must not read as a failed sign-in.
  try {
    const got = await browser.downloadExport({ timeoutMs: times.downloadMs, maxBytes: MAX_ZIP_BYTES, waitForHuman: true });
    if (!got.ok || !hasDiary(got.path)) return { result: "signed_in_no_zip", name };
    const done = await handOver({ path: got.path, chatId: job.chat_id, name, worker, telegram });
    if (done.status === 409) return { result: STOPPED };
    return done.ok ? { result: "handed_over" } : { result: "signed_in_no_zip", name };
  } catch {
    return { result: "signed_in_no_zip", name };
  }
}

async function exportWithSession(ctx) {
  const { browser, job, key, site, host, times, worker, telegram } = ctx;
  if (!job.session) return { result: "expired" };
  let cookies;
  try {
    cookies = decryptSession(job.session, job.chat_id, key);
  } catch {
    return { result: "unreadable" };
  }
  await browser.setCookies(toCdpCookies(cookies, new URL(site).origin));
  await browser.goto(EXPORT_PATH);
  // "check" and "unknown" get the full wait: a page may settle without anyone's help.
  let state = "loading";
  await until(async () => {
    state = await browser.state();
    return state === "export" || state === "sign_in";
  }, times.pageMs, 500);
  if (state === "check") return { result: "blocked" };
  if (state === "sign_in") return { result: "expired" };
  if (state !== "export") return { result: "download_failed" };

  const got = await browser.downloadExport({ timeoutMs: times.downloadMs, maxBytes: MAX_ZIP_BYTES });
  if (!got.ok) return { result: got.reason };
  if (!hasDiary(got.path)) return { result: "no_diary" };
  const fresh = siteCookies(await browser.cookies(), host);
  if (hasSignInCookie(fresh)) await worker("session", { session: encryptSession(fresh, job.chat_id, key) });
  const done = await handOver({ path: got.path, chatId: job.chat_id, worker, telegram });
  if (done.status === 409) return { result: STOPPED };
  return { result: done.ok ? "handed_over" : "failed" };
}

/** Run a claimed job to its end and report the outcome to the Worker. Returns the outcome word. */
export async function runJob({
  job, key, worker, telegram, site = SITE, chrome, tunnel = openRelay, times = {}, signal,
  workerUrl = "", accountSecret = "", jobId = "",
}) {
  assertSessionKey(key);
  const workDir = mkdtempSync(join(tmpdir(), "lebxd-"));
  const ctx = {
    job, key, worker, telegram, site, workDir, tunnel, signal,
    // Claim returns mode and chat_id only. The relay must use the workflow job id.
    relay: { workerUrl, secret: accountSecret, jobId },
    host: new URL(site).hostname,
    times: { ...DEFAULT_TIMES, ...times },
    cleanups: [],
    stage: "browser",
  };
  const cleanup = async () => {
    for (const fn of ctx.cleanups.splice(0).reverse()) await fn().catch(() => {});
    rmSync(workDir, { recursive: true, force: true, maxRetries: 5 });
  };
  const aborted = new Promise((resolve) => {
    if (signal) signal.addEventListener("abort", () => resolve({ result: STOPPED }), { once: true });
  });
  const work = async () => {
    try {
      ctx.browser = await startBrowser({
        workDir,
        site,
        chrome,
        startUrl: job.mode === "login" ? new URL(SIGN_IN_PATH, site).href : "about:blank",
      });
      ctx.cleanups.push(async () => ctx.browser.close());
      ctx.stage = job.mode === "login" ? "window" : "export";
      return await (job.mode === "login" ? login(ctx) : exportWithSession(ctx));
    } catch (err) {
      // After a stop, cleanup closes the browser under the running step. That is not a failure.
      if (!(signal && signal.aborted)) console.log(`failed at: ${ctx.stage} (${safeReason(err)})`);
      return { result: "failed" };
    }
  };
  const outcome = await Promise.race([work(), aborted]);
  await cleanup();
  if (outcome.result !== "handed_over" && outcome.result !== STOPPED) {
    const told = await worker("finish", { result: outcome.result, name: outcome.name || "" });
    if (!told.ok) throw new Error("finish");
  }
  return outcome.result;
}

function required(name) {
  const value = String(process.env[name] || "").trim();
  if (!value) {
    console.error(`missing ${name}`);
    process.exit(1);
  }
  return value;
}

async function main(command) {
  const jobId = required("JOB_ID");
  if (!isJobId(jobId)) throw new Error("job id");
  const worker = workerApi({ base: required("LEBXD_WORKER_URL"), secret: required("LEBXD_ACCOUNT_SECRET"), jobId });
  const jobFile = join(process.env.RUNNER_TEMP || tmpdir(), "lebxd-job.json");

  if (command === "report-failure") {
    await worker("finish", { result: "failed" });
    return;
  }
  if (command === "claim") {
    let claim = await worker("claim", { run_id: process.env.GITHUB_RUN_ID });
    // KV may not have reached this region yet.
    for (let i = 0; i < 4 && claim.status === 404; i++) {
      await sleep(15_000);
      claim = await worker("claim", { run_id: process.env.GITHUB_RUN_ID });
    }
    let mode = "none";
    if (claim.ok) {
      const { chat_id: chatId } = claim.body;
      if (!isOwnerId(chatId)) throw new Error("claim");
      console.log(`::add-mask::${chatId}`);
      writeFileSync(jobFile, JSON.stringify(claim.body), { mode: 0o600 });
      mode = claim.body.mode === "login" ? "login" : "export";
    } else if (claim.status !== 409) {
      throw new Error(`claim ${claim.status}`);
    }
    console.log(`mode: ${mode}`);
    if (process.env.GITHUB_OUTPUT) appendFileSync(process.env.GITHUB_OUTPUT, `mode=${mode}\n`);
    return;
  }
  if (command === "run") {
    const job = JSON.parse(readFileSync(jobFile, "utf8"));
    rmSync(jobFile, { force: true });
    const stop = new AbortController();
    for (const name of ["SIGINT", "SIGTERM"]) process.once(name, () => stop.abort());
    const result = await runJob({
      job,
      jobId,
      key: required("LEBXD_SESSION_KEY"),
      worker,
      telegram: telegramApi({ token: required("LEBXDBOT_TOKEN") }),
      workerUrl: required("LEBXD_WORKER_URL"),
      accountSecret: required("LEBXD_ACCOUNT_SECRET"),
      signal: stop.signal,
    });
    console.log(`result: ${result}`);
    process.exit(0);
  }
  throw new Error("command");
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  main(process.argv[2]).catch((err) => {
    // These messages are the fixed strings above. Anything else is reduced to one word.
    const known = /^(job id|claim( \d{3})?|command|finish|telegram \w+( \w+)?|LEBXD_SESSION_KEY must be .*)$/;
    console.error(known.test(err && err.message) ? err.message : "job failed");
    process.exit(1);
  });
}

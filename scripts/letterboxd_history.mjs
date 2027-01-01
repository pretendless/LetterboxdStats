// Runs letterboxd_history.py and sends its messages to the owner's own chat.
//   is-owner, previous, compare, rebuild  steps of letterboxd.yml, before the chart step
//   forget, migrate                       library-history.yml
// All steps except is-owner hold CLOUDFLARE_API_TOKEN, which can also
// deploy the worker. Start no other child process here. Logs are public: fixed words only.
import { spawnSync } from "node:child_process";
import { appendFileSync, existsSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { isOwner } from "../vm/letterboxd_owners.mjs";
import { reportAppProgress } from "./letterboxd_app_progress.mjs";
import { downloadTelegramFile, sendTelegramHtml } from "./letterboxd_genres_run.mjs";

const APP_STEP = {
  "is-owner": "start",
  previous: "export",
  compare: "export",
  remember: "export",
  rebuild: "library",
};

const SCRIPT = join(dirname(fileURLToPath(import.meta.url)), "letterboxd_history.py");
const FAILED =
  "<b>Library comparison</b>\nSomething went wrong, so this export was not compared. " +
  "Send the same ZIP again later. Charts are not affected.";
const REBUILD_FAILED =
  "<b>Saved library</b>\nSomething went wrong, so no charts were made. " +
  "Try again later, or send /start, then the full Letterboxd export ZIP.";

/** Workflow inputs from the event file. A step's env is printed in the public log. */
function eventInputs(env) {
  const event = env.GITHUB_EVENT_PATH ? JSON.parse(readFileSync(env.GITHUB_EVENT_PATH, "utf8")) : {};
  const { chat_id: chatId, file_id: fileId } = event.inputs || {};
  return { chatId: String(chatId || "").trim(), fileId: String(fileId || "").trim() };
}

/** { ok, status, messages }. messages is null when the script left no result. */
function runHistory(action, chatId, env, dir, zipPath) {
  const out = join(dir, "messages.json");
  const result = spawnSync("python3", [SCRIPT, action, out, ...(zipPath ? [zipPath] : [])], {
    encoding: "utf8",
    env: { ...env, CHAT_ID: chatId },
    timeout: 1000 * 150,
  });
  if (result.stdout) process.stdout.write(result.stdout);
  try {
    const { status, messages } = JSON.parse(readFileSync(out, "utf8"));
    return { ok: result.status === 0, status, messages };
  } catch {
    console.error("library history: no result");
    return { ok: false, messages: null };
  }
}

/** True on success. */
export async function main(action, env = process.env) {
  const { chatId, fileId } = eventInputs(env);
  const owner = isOwner(chatId, env.LETTERBOXD_OWNER_IDS);
  if (APP_STEP[action]) await reportAppProgress(APP_STEP[action], 0, 1, env);
  if (action === "is-owner") {
    if (owner) appendFileSync(env.GITHUB_OUTPUT, "owner=true\n");
    return true;
  }
  const appRun = String(env.LETTERBOXD_APP || "").trim() === "true";
  if (["previous", "compare"].includes(action) && !owner) return true;
  if (action === "remember" && (!appRun || owner)) return true;
  if (action === "rebuild" && !owner && !appRun) return false;
  if (!["previous", "compare", "rebuild", "remember", "forget", "migrate"].includes(action)) throw new Error("action");

  const token = env.LEBXDBOT_TOKEN;
  const dir = mkdtempSync(join(tmpdir(), "library-history-"));
  // The chart step reads this file later, so it lives outside dir.
  const prefix = { previous: "library-before-", rebuild: "library-zip-" }[action];
  const libraryDir = prefix ? mkdtempSync(join(env.RUNNER_TEMP || tmpdir(), prefix)) : "";
  let written = false;
  let result = { ok: false, messages: null };
  try {
    let zipPath = "";
    if (action === "compare" || action === "remember") {
      const appZip = String(env.APP_ZIP || "").trim();
      zipPath = appZip && existsSync(appZip) ? appZip : await downloadTelegramFile(token, fileId, join(dir, "export.zip"));
    }
    if (libraryDir) zipPath = join(libraryDir, "export.zip");
    result = runHistory(action, chatId, env, dir, zipPath);
    written = Boolean(libraryDir) && result.ok && existsSync(zipPath);
    if (written) appendFileSync(env.GITHUB_OUTPUT, `zip=${zipPath}\n`);
    // Only then is this ZIP the next state of the library that "previous" wrote.
    if (action === "compare" && result.ok && result.status === "compared") {
      appendFileSync(env.GITHUB_OUTPUT, "compared=true\n");
    }
  } catch {
    console.error("library history: could not read the export");
  } finally {
    rmSync(dir, { recursive: true, force: true });
    if (libraryDir && !written) rmSync(libraryDir, { recursive: true, force: true });
  }

  // Freshness is worth less than the charts, so losing that one message fails nothing.
  const optional = Boolean(libraryDir) && result.ok;
  let sent = true;
  const messages = result.messages || { compare: [FAILED], rebuild: [REBUILD_FAILED] }[action] || [];
  // An app run keeps its result in the Mini App. The chart step still builds the pictures.
  for (const html of chatId && !appRun ? messages : []) {
    try {
      sent = (await sendTelegramHtml(token, chatId, html, "library history")) && sent;
    } catch (err) {
      if (!optional) throw err;
    }
  }
  return result.ok && (sent || optional);
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  main(process.argv[2]).then(
    (ok) => {
      if (!ok) process.exitCode = 1;
    },
    () => {
      console.error("library history: failed");
      process.exitCode = 1;
    },
  );
}

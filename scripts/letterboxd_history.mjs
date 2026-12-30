// Runs letterboxd_history.py and sends its messages to the owner's own chat.
//   is-owner, compare  steps of letterboxd.yml, before the chart step
//   forget, migrate    library-history.yml
// The steps that compare, forget and migrate hold CLOUDFLARE_API_TOKEN, which can also
// deploy the worker. Start no other child process here. Logs are public: fixed words only.
import { spawnSync } from "node:child_process";
import { appendFileSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { isOwner } from "../vm/letterboxd_owners.mjs";
import { downloadTelegramFile, sendTelegramHtml } from "./letterboxd_genres_run.mjs";

const SCRIPT = join(dirname(fileURLToPath(import.meta.url)), "letterboxd_history.py");
const FAILED =
  "<b>Library comparison</b>\nSomething went wrong, so this export was not compared. " +
  "Send the same ZIP again later. Charts are not affected.";

/** Workflow inputs from the event file. A step's env is printed in the public log. */
function eventInputs(env) {
  const event = env.GITHUB_EVENT_PATH ? JSON.parse(readFileSync(env.GITHUB_EVENT_PATH, "utf8")) : {};
  const { chat_id: chatId, file_id: fileId } = event.inputs || {};
  return { chatId: String(chatId || "").trim(), fileId: String(fileId || "").trim() };
}

/** { ok, messages }. messages is null when the script left no result. */
function runHistory(action, chatId, env, dir, zipPath) {
  const out = join(dir, "messages.json");
  const result = spawnSync("python3", [SCRIPT, action, out, ...(zipPath ? [zipPath] : [])], {
    encoding: "utf8",
    env: { ...env, CHAT_ID: chatId },
    timeout: 1000 * 150,
  });
  if (result.stdout) process.stdout.write(result.stdout);
  try {
    return { ok: result.status === 0, messages: JSON.parse(readFileSync(out, "utf8")).messages };
  } catch {
    console.error("library history: no result");
    return { ok: false, messages: null };
  }
}

/** True on success. */
export async function main(action, env = process.env) {
  const { chatId, fileId } = eventInputs(env);
  const owner = isOwner(chatId, env.LETTERBOXD_OWNER_IDS);
  if (action === "is-owner") {
    if (owner) appendFileSync(env.GITHUB_OUTPUT, "owner=true\n");
    return true;
  }
  if (action === "compare" && !owner) return true;
  if (!["compare", "forget", "migrate"].includes(action)) throw new Error("action");

  const token = env.LEBXDBOT_TOKEN;
  const dir = mkdtempSync(join(tmpdir(), "library-history-"));
  let result = { ok: false, messages: null };
  try {
    let zipPath = "";
    if (action === "compare") zipPath = await downloadTelegramFile(token, fileId, join(dir, "export.zip"));
    result = runHistory(action, chatId, env, dir, zipPath);
  } catch {
    console.error("library history: could not read the export");
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }

  let sent = true;
  const messages = result.messages || (action === "compare" ? [FAILED] : []);
  for (const html of chatId ? messages : []) {
    sent = (await sendTelegramHtml(token, chatId, html, "library history")) && sent;
  }
  return result.ok && sent;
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

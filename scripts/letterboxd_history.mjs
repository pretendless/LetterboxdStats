// Runs letterboxd_history.py and sends its messages to the owner's own chat.
// The chart job calls sendLibraryComparison. library-history.yml runs this file directly
// with "forget" or "migrate". Logs are public: print fixed words only.
import { spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { isOwner } from "../vm/letterboxd_owners.mjs";

const SCRIPT = join(dirname(fileURLToPath(import.meta.url)), "letterboxd_history.py");
const FAILED =
  "<b>Library comparison</b>\nSomething went wrong, so this export was not compared. " +
  "Send the same ZIP again later. Charts are not affected.";

function runHistory(action, zipPath, env) {
  const dir = mkdtempSync(join(tmpdir(), "library-history-"));
  try {
    const out = join(dir, "messages.json");
    const result = spawnSync("python3", [SCRIPT, action, out, ...(zipPath ? [zipPath] : [])], {
      encoding: "utf8",
      env,
      timeout: 1000 * 150,
    });
    if (result.stdout) process.stdout.write(result.stdout);
    let messages = null;
    try {
      messages = JSON.parse(readFileSync(out, "utf8")).messages;
    } catch {
      console.error("library history: no result");
    }
    return { ok: result.status === 0, messages };
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

/** Compare the export for an owner. Does nothing for anyone else. Never throws. */
export async function sendLibraryComparison({ chatId, zipPath, send, env = process.env }) {
  if (!isOwner(chatId, env.LETTERBOXD_OWNER_IDS)) return;
  try {
    const { messages } = runHistory("compare", zipPath, { ...env, CHAT_ID: String(chatId) });
    for (const html of messages || [FAILED]) {
      if (!(await send(html))) console.error("library history: message rejected");
    }
  } catch {
    console.error("library history: could not send");
  }
}

async function main(action) {
  if (action !== "forget" && action !== "migrate") throw new Error("action");
  // From the event file, not from env: a step's env is printed in the public log.
  const event = process.env.GITHUB_EVENT_PATH ? JSON.parse(readFileSync(process.env.GITHUB_EVENT_PATH, "utf8")) : {};
  const chatId = String((event.inputs && event.inputs.chat_id) || "").trim();
  const { ok, messages } = runHistory(action, "", { ...process.env, CHAT_ID: chatId });
  if (chatId && messages && messages.length) {
    const { sendTelegramHtml } = await import("./letterboxd_genres_run.mjs");
    for (const html of messages) await sendTelegramHtml(process.env.LEBXDBOT_TOKEN, chatId, html, "library history");
  }
  if (!ok) process.exitCode = 1;
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  main(process.argv[2]).catch(() => {
    console.error("library history: failed");
    process.exitCode = 1;
  });
}

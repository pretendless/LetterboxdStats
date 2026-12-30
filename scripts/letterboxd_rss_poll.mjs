// Last step of an RSS check: letterboxd_rss_poll.py saves the result, then this sends the
// messages to the owners' own chats. The step holds CLOUDFLARE_API_TOKEN, so start no other
// child process here. Logs are public: fixed words only.
import { spawnSync } from "node:child_process";
import { readFileSync, rmSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { sendTelegramHtml } from "./letterboxd_genres_run.mjs";

const SCRIPT = join(dirname(fileURLToPath(import.meta.url)), "letterboxd_rss_poll.py");

/** True on success. */
export async function main(env = process.env) {
  const dir = join(env.RUNNER_TEMP, "letterboxd-feed");
  const result = spawnSync("python3", [SCRIPT, "save"], { encoding: "utf8", env, timeout: 1000 * 150 });
  if (result.stdout) process.stdout.write(result.stdout);
  let messages = [];
  try {
    messages = JSON.parse(readFileSync(join(dir, "messages.json"), "utf8"));
  } catch {
    console.error("feed check: no result");
  }
  rmSync(dir, { recursive: true, force: true });

  let sent = true;
  for (const [chatId, html] of messages) {
    try {
      sent = (await sendTelegramHtml(env.LEBXDBOT_TOKEN, chatId, html, "feed check")) && sent;
    } catch {
      sent = false; // The other owner still gets theirs.
    }
  }
  return result.status === 0 && sent;
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  main().then(
    (ok) => {
      if (!ok) process.exitCode = 1;
    },
    () => {
      console.error("feed check: failed");
      process.exitCode = 1;
    },
  );
}

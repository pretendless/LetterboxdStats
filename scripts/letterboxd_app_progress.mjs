// Mini App chart-step progress. The Worker stores the counts. This file never
// sees CLOUDFLARE_API_TOKEN. Failures stay quiet: the bar holds the last share.
import { createHmac } from "node:crypto";
import { fileURLToPath } from "node:url";

const ORIGIN = "https://t2t-box.prtndz.workers.dev";
const STEPS = new Set([
  "start",
  "export",
  "feed",
  "library",
  "ffmpeg",
  "cache",
  "calendar",
  "tmdb",
  "genres",
  "countries",
  "directors",
  "actors",
  "languages",
  "studios",
  "animations",
  "save",
  "publish",
]);

function mac(token, jobId, step, done, total) {
  return createHmac("sha256", String(token || "")).update(`${jobId}\n${step}\n${done}\n${total}`).digest("hex");
}

export async function reportAppProgress(step, done = 0, total = 0, env = process.env) {
  if (String(env.LETTERBOXD_APP || "") !== "true" && String(env.GITHUB_ACTIONS || "") !== "true") return false;
  const jobId = String(env.JOB_ID || env.INPUT_JOB_ID || "").trim();
  const token = String(env.LEBXDBOT_TOKEN || "").trim();
  if (!/^lb-[0-9A-Za-z._-]{1,76}$/.test(jobId) || !token || !STEPS.has(step)) return false;
  const finished = Math.max(0, Math.floor(Number(done) || 0));
  const all = Math.max(finished, Math.floor(Number(total) || 0));
  const origin = String(env.LETTERBOXD_APP_ORIGIN || ORIGIN).replace(/\/$/, "");
  try {
    const response = await fetch(`${origin}/lebxd/app/progress`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        jobId,
        step,
        done: finished,
        total: all,
        mac: mac(token, jobId, step, finished, all),
      }),
    });
    return response.ok;
  } catch {
    return false;
  }
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  const step = process.argv[2];
  const done = process.argv[3];
  const total = process.argv[4];
  reportAppProgress(step, done, total).then(
    () => {},
    () => {},
  );
}

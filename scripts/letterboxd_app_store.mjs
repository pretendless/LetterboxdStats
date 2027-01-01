// App ZIP and chart files in BOT_KV. The chart step never runs this file and never
// sees CLOUDFLARE_API_TOKEN. Logs are fixed words only: no ids, titles, or key names.
import { appendFileSync, existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { reportAppProgress } from "./letterboxd_app_progress.mjs";
import { appChartsDir } from "./letterboxd_genres_run.mjs";

const NAMESPACE = "69c9d9f3572a48469a312e5914e8a233";
const MEDIA_NAME = /^[a-z0-9_]+\.(png|mp4)$/;
const PICTURE_NAME = /^[a-z0-9_]+\.py\.after$/;
const MAX_BYTES = 24 * 1024 * 1024;

function eventInputs(env) {
  const event = env.GITHUB_EVENT_PATH ? JSON.parse(readFileSync(env.GITHUB_EVENT_PATH, "utf8")) : {};
  return { jobId: String((event.inputs && event.inputs.job_id) || "").trim() };
}

function kvUrl(env, key) {
  const account = String(env.CLOUDFLARE_ACCOUNT_ID || "").trim();
  return `https://api.cloudflare.com/client/v4/accounts/${account}/storage/kv/namespaces/${NAMESPACE}/values/${encodeURIComponent(key)}`;
}

async function kvGet(env, key, asBuffer = false) {
  const token = String(env.CLOUDFLARE_API_TOKEN || "").trim();
  if (!token || !env.CLOUDFLARE_ACCOUNT_ID) return null;
  const res = await fetch(kvUrl(env, key), { headers: { authorization: `Bearer ${token}` } });
  if (res.status === 404) return null;
  if (!res.ok) throw new Error("kv");
  return asBuffer ? Buffer.from(await res.arrayBuffer()) : await res.text();
}

async function kvPut(env, key, value, type = "text/plain") {
  const token = String(env.CLOUDFLARE_API_TOKEN || "").trim();
  if (!token || !env.CLOUDFLARE_ACCOUNT_ID) throw new Error("kv");
  const res = await fetch(kvUrl(env, key), {
    method: "PUT",
    headers: { authorization: `Bearer ${token}`, "content-type": type },
    body: value,
  });
  if (!res.ok) throw new Error("kv");
}

function readRun(raw) {
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object" || parsed.delivery !== "app") return null;
    return parsed;
  } catch {
    return null;
  }
}

async function writeRun(env, jobId, run) {
  await kvPut(env, `lebxd:run:${jobId}`, JSON.stringify(run), "application/json");
}

function zipPath(env) {
  const root = String(env.RUNNER_TEMP || tmpdir()).trim() || tmpdir();
  const dir = join(root, "letterboxd-app-zip");
  mkdirSync(dir, { recursive: true });
  return join(dir, "export.zip");
}

function picturesDir(env) {
  const root = String(env.RUNNER_TEMP || tmpdir()).trim() || tmpdir();
  return join(root, "letterboxd-previous-charts");
}

function picturesKey(jobId, name) {
  return `lebxd:pictures:${jobId}:${name}`;
}

/** Fetch the app ZIP when this job is an app run. Chat runs leave no output. */
export async function prepare(env = process.env) {
  const { jobId } = eventInputs(env);
  if (!jobId) return true;
  await reportAppProgress("export", 0, 1, { ...env, JOB_ID: env.JOB_ID || jobId, LETTERBOXD_APP: "true" });
  let run;
  try {
    run = readRun(await kvGet(env, `lebxd:run:${jobId}`));
  } catch {
    console.error("app store: could not read the run");
    return true;
  }
  if (!run) return true;
  if (env.GITHUB_OUTPUT) appendFileSync(env.GITHUB_OUTPUT, "app=true\n");
  const library = run.source === "library" || run.source === "test";
  const userId = String(run.userId || "").trim();
  if (!/^[1-9][0-9]{0,15}$/.test(userId)) {
    if (library) return true;
    await writeRun(env, jobId, { ...run, status: "failed", needZip: true, error: "Could not read the export." });
    console.error("app store: export missing");
    return true;
  }
  let bytes;
  try {
    bytes = await kvGet(env, `lebxd:zip:${userId}`, true);
  } catch {
    console.error("app store: could not read the export");
    if (!library) await writeRun(env, jobId, { ...run, status: "failed", error: "Could not read the export." });
    return true;
  }
  if (!bytes || bytes.length < 4 || bytes[0] !== 0x50 || bytes[1] !== 0x4b) {
    if (library) return true;
    await writeRun(env, jobId, { ...run, status: "failed", needZip: true, error: "Send a Letterboxd export ZIP." });
    console.error("app store: export missing");
    return true;
  }
  const path = zipPath(env);
  writeFileSync(path, bytes);
  if (env.GITHUB_OUTPUT) appendFileSync(env.GITHUB_OUTPUT, `zip=${path}\n`);
  return true;
}

/** Last Mini App pictures of this user, for the next animation. Chat runs leave no output. */
export async function restore(env = process.env) {
  const { jobId } = eventInputs(env);
  if (!jobId) return true;
  let run;
  try {
    run = readRun(await kvGet(env, `lebxd:run:${jobId}`));
  } catch {
    console.error("app store: could not read the run");
    return true;
  }
  if (!run) return true;
  const userId = String(run.userId || "").trim();
  if (!/^[1-9][0-9]{0,15}$/.test(userId)) return true;
  let lastId;
  try {
    lastId = String((await kvGet(env, `lebxd:applast:${userId}`)) || "").trim();
  } catch {
    console.error("app store: could not read the last charts");
    return true;
  }
  if (!/^lb-[0-9A-Za-z._-]{1,76}$/.test(lastId) || lastId === jobId) return true;
  const dir = picturesDir(env);
  mkdirSync(dir, { recursive: true });
  let kept = 0;
  try {
    const meta = await kvGet(env, picturesKey(lastId, "meta.json"));
    if (!meta) return true;
    writeFileSync(join(dir, "meta.json"), meta);
    kept += 1;
  } catch {
    console.error("app store: could not read the last charts");
    return true;
  }
  for (const name of ["letterboxd_calendar_charts.py.after", "letterboxd_genre_charts.py.after"]) {
    try {
      const bytes = await kvGet(env, picturesKey(lastId, name), true);
      if (!bytes || bytes.length < 32 || bytes.length > MAX_BYTES) continue;
      writeFileSync(join(dir, name), bytes);
      kept += 1;
    } catch {
      console.error("app store: could not read the last charts");
    }
  }
  if (kept > 1 && env.GITHUB_OUTPUT) appendFileSync(env.GITHUB_OUTPUT, `dir=${dir}\n`);
  return true;
}

/** Upload chart files of an app run. A chat run does nothing. */
export async function publish(env = process.env) {
  const { jobId } = eventInputs(env);
  if (!jobId) return true;
  let run;
  try {
    run = readRun(await kvGet(env, `lebxd:run:${jobId}`));
  } catch {
    console.error("app store: could not read the run");
    return true;
  }
  if (!run) return true;
  const progressEnv = { ...env, JOB_ID: env.JOB_ID || jobId, LETTERBOXD_APP: "true" };
  const dir = appChartsDir(env);
  const manifestPath = join(dir, "manifest.json");
  let files = [];
  if (existsSync(manifestPath)) {
    try {
      const parsed = JSON.parse(readFileSync(manifestPath, "utf8"));
      files = Array.isArray(parsed.files) ? parsed.files : [];
    } catch {
      files = [];
    }
  }
  const planned = files.filter((file) => MEDIA_NAME.test(String(file && file.name || "")));
  await reportAppProgress("publish", 0, Math.max(planned.length, 1), progressEnv);
  const kept = [];
  let skippedVideo = false;
  for (const file of files) {
    const name = String(file && file.name || "");
    const kind = file && file.kind === "video" ? "video" : "image";
    if (!MEDIA_NAME.test(name)) continue;
    const path = join(dir, name);
    if (!existsSync(path)) {
      if (kind === "video") skippedVideo = true;
      continue;
    }
    const bytes = readFileSync(path);
    if (bytes.length < 32 || bytes.length > MAX_BYTES) {
      if (kind === "video") skippedVideo = true;
      continue;
    }
    try {
      await kvPut(env, `lebxd:media:${jobId}:${name}`, bytes, kind === "video" ? "video/mp4" : "image/png");
      kept.push({ name, kind });
      await reportAppProgress("publish", kept.length, Math.max(planned.length, 1), progressEnv);
    } catch {
      if (kind === "video") skippedVideo = true;
      console.error("app store: could not store a chart");
    }
  }
  let animationReason = "";
  const notePath = join(dir, "animations.json");
  if (existsSync(notePath)) {
    try {
      const note = JSON.parse(readFileSync(notePath, "utf8"));
      if (note && typeof note.reason === "string") animationReason = note.reason;
    } catch {
      animationReason = "";
    }
  }
  let libraryNote = "";
  const appNote = join(String(env.RUNNER_TEMP || tmpdir()).trim() || tmpdir(), "letterboxd-app-note");
  if (existsSync(appNote)) {
    try {
      libraryNote = String(readFileSync(appNote, "utf8") || "").trim();
    } catch {
      libraryNote = "";
    }
  }
  if (kept.some((file) => file.kind === "video")) animationReason = "";
  else if (skippedVideo) animationReason = "An animation file was not stored, so the still chart is shown.";
  else if (!animationReason) animationReason = "The animation files were not created, so the still charts are shown.";
  if (kept.length) {
    const userId = String(run.userId || "").trim();
    let latest = true;
    if (/^[1-9][0-9]{0,15}$/.test(userId)) {
      try {
        const current = await kvGet(env, `lebxd:app:${userId}`);
        latest = !current || current === jobId;
      } catch {
        latest = true;
      }
    }
    if (latest && /^[1-9][0-9]{0,15}$/.test(userId)) {
      try {
        await kvPut(env, `lebxd:library:${userId}`, "1");
      } catch {
        console.error("app store: could not store the library flag");
      }
    }
    await writeRun(env, jobId, { ...run, status: "done", files: kept, error: "", animationReason, note: libraryNote });
    if (latest && /^[1-9][0-9]{0,15}$/.test(userId)) {
      try {
        await kvPut(env, `lebxd:applast:${userId}`, jobId);
      } catch {
        console.error("app store: could not store the last result");
      }
      await publishPictures(env, jobId, dir);
    }
    return true;
  }
  if (run.status !== "failed") {
    const needZip = run.source === "library" || run.source === "test";
    await writeRun(env, jobId, {
      ...run,
      status: "failed",
      needZip,
      error: needZip ? "Send a Letterboxd export ZIP." : "Charts were not created.",
    });
  }
  return true;
}

/** Pictures of this run, next to the published chart files. Not listed in the gallery. */
async function publishPictures(env, jobId, dir) {
  const pictures = join(dir, "pictures");
  const metaPath = join(pictures, "meta.json");
  if (!existsSync(metaPath)) return;
  try {
    await kvPut(env, picturesKey(jobId, "meta.json"), readFileSync(metaPath), "application/json");
  } catch {
    console.error("app store: could not store the last charts");
    return;
  }
  for (const name of ["letterboxd_calendar_charts.py.after", "letterboxd_genre_charts.py.after"]) {
    if (!PICTURE_NAME.test(name)) continue;
    const path = join(pictures, name);
    if (!existsSync(path)) continue;
    const bytes = readFileSync(path);
    if (bytes.length < 32 || bytes.length > MAX_BYTES) continue;
    try {
      await kvPut(env, picturesKey(jobId, name), bytes, "application/octet-stream");
    } catch {
      console.error("app store: could not store the last charts");
    }
  }
}

const action = process.argv[2];
if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  const run = action === "publish" ? publish : action === "prepare" ? prepare : action === "restore" ? restore : null;
  if (!run) {
    console.error("app store: action");
    process.exitCode = 1;
  } else {
    run().then(
      () => {},
      () => {
        console.error("app store: failed");
        process.exitCode = 1;
      },
    );
  }
}

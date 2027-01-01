// Animations for owners: what changed on each chart since the library of the previous run.
// The work is in letterboxd_animate.py. Everything here ends in "send the plain picture" when
// something is missing or fails. Logs are public: fixed words and error types only.
import { spawnSync } from "node:child_process";
import { copyFileSync, existsSync, mkdirSync, readFileSync, rmSync } from "node:fs";
import { basename, dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const SCRIPT = join(dirname(fileURLToPath(import.meta.url)), "letterboxd_animate.py");
/** For all animations of a run together. Drawing the earlier charts is not part of it. */
const SECONDS = 240;
const EARLIER_CHARTS_SECONDS = 180;
/** With these the genre script would write its progress to the chat a second time. */
const CHAT = ["LEBXDBOT_TOKEN", "CHAT_ID", "INPUT_CHAT_ID", "LETTERBOXD_CHAT_ID"];
/** Chart options that change the picture. Last run's pictures are reused only when these match. */
const SETTINGS = [
  "LETTERBOXD_TOP_N",
  "LETTERBOXD_MIN_RATED",
  "LETTERBOXD_INCLUDE_REWATCH_IN_AVERAGES",
  "LETTERBOXD_SHOW_LIKES",
  "LETTERBOXD_SHOW_REVIEWS",
  "LETTERBOXD_SHOW_TOP_REVIEW",
  "LETTERBOXD_RATING_SCALE",
  "LETTERBOXD_PACE",
  "LETTERBOXD_INCLUDE_USA",
  "LETTERBOXD_INCLUDE_ENGLISH",
  "LETTERBOXD_INCLUDE_DRAMA",
  "LETTERBOXD_INCLUDE_COMEDY",
  "LETTERBOXD_EXCLUDE_KEYWORDS",
  "LETTERBOXD_SEARCH_KEYWORDS",
  "LETTERBOXD_DATE_FROM",
  "LETTERBOXD_DATE_TO",
  "LETTERBOXD_INCLUDE_UNDATED",
];

function python(args, { cwd, seconds }) {
  // TMDB is not asked again, but the genre script does not start without a token.
  const env = { ...process.env, MPLBACKEND: "Agg", TMDB_BEARER_TOKEN: "not used" };
  for (const name of CHAT) delete env[name];
  const result = spawnSync("python3", args, {
    cwd,
    env,
    encoding: "utf8",
    timeout: seconds * 1000,
    killSignal: "SIGKILL",
    maxBuffer: 8 * 1024 * 1024,
  });
  const types = String(result.stderr || "").match(/^[A-Za-z_][\w.]*(?:Error|Exception|Exit)(?=:|$)/gm) || [];
  if (result.error) types.push(result.error.code || "Error");
  for (const type of new Set(types)) console.error(`[letterboxd] animations: ${type}`);
  return result.status === 0 ? result.stdout : null;
}

/** Chart options of this process, as one string. Empty values stay empty. */
export function settingsStamp(env = process.env) {
  return SETTINGS.map((name) => `${name}=${String(env[name] || "").trim()}`).join("\n");
}

/** CSV fingerprint and export date of a library ZIP, or null. */
export function libraryStamp(zipPath) {
  if (!zipPath) return null;
  const answer = python([SCRIPT, "stamp", zipPath], { seconds: 60 });
  if (answer === null) return null;
  try {
    const parsed = JSON.parse(answer);
    return parsed && typeof parsed.library === "string" ? parsed : null;
  } catch {
    return null;
  }
}

/**
 * Last Mini App pictures of the earlier library, when they were drawn with these settings.
 * previousZip is PREVIOUS_LIBRARY_ZIP. picturesDir holds meta.json and the recorded pickles.
 */
export function reusablePictures(picturesDir, previousZip, env = process.env) {
  if (!picturesDir || !previousZip || !existsSync(join(picturesDir, "meta.json"))) return "";
  try {
    const meta = JSON.parse(readFileSync(join(picturesDir, "meta.json"), "utf8"));
    if (!meta || meta.settings !== settingsStamp(env)) return "";
    const now = libraryStamp(previousZip);
    if (!now) return "";
    const sameLibrary = meta.library && meta.library === now.library;
    const sameDate = meta.as_of && now.as_of && meta.as_of === now.as_of;
    return sameLibrary || sameDate ? picturesDir : "";
  } catch {
    return "";
  }
}

/**
 * The state of the animations of one run, or null when this run sends pictures only.
 * before, after: ZIPs. saved: after is the library from D1, not a ZIP from Letterboxd.
 */
export function startAnimations({ before, after, saved, workdir, setting = "", earlier = "" }) {
  if (!before || setting === "off") return null;
  try {
    if (spawnSync("ffmpeg", ["-version"]).status !== 0) {
      console.error("[letterboxd] animations: no ffmpeg");
      return null;
    }
    const answer = python([SCRIPT, "dates", before, after, saved ? "saved" : "sent"], { seconds: 60 });
    if (answer === null) return null;
    const dates = JSON.parse(answer);
    if (!dates) {
      console.log("[letterboxd] animations: nothing to compare");
      return null;
    }
    const dir = join(workdir, "animations");
    mkdirSync(dir, { recursive: true });
    const reuse = reusablePictures(earlier, before);
    if (reuse) console.log("[letterboxd] animations: reused");
    return { before, dir, dates, secondsLeft: SECONDS, reuse };
  } catch (err) {
    console.error(`[letterboxd] animations: ${err.name}`);
    return null;
  }
}

/** Arguments for python3: the chart script, which also keeps its charts for the animations. */
export function chartCommand(animations, script, zipPath, pictures = "") {
  const out = animations
    ? join(animations.dir, `${basename(script)}.after`)
    : pictures;
  if (!out) return [script, zipPath];
  return [SCRIPT, "record", script, zipPath, out];
}

/** Recorded pictures of one chart script, kept from the last Mini App result. */
export function earlierPictures(animations, script) {
  if (!animations || !animations.reuse) return "";
  const path = join(animations.reuse, `${basename(script)}.after`);
  return existsSync(path) ? path : "";
}

/** { "name.png": { path, changed, new, gone, width, height, duration } } for the charts of a script that changed. */
export function makeAnimations(animations, script, workdir) {
  if (!animations) return {};
  try {
    const { before, dir, dates } = animations;
    const after = join(dir, `${basename(script)}.after`);
    let earlier = earlierPictures(animations, script);
    if (!earlier) {
      earlier = join(dir, `${basename(script)}.before`);
      const drawIn = join(dir, "earlier");
      mkdirSync(drawIn, { recursive: true });
      const answers = "tmdb_genre_cache.json";
      if (existsSync(join(workdir, answers))) copyFileSync(join(workdir, answers), join(drawIn, answers));
      if (python([SCRIPT, "record", script, before, earlier, "again"], { cwd: drawIn, seconds: EARLIER_CHARTS_SECONDS }) === null) {
        return {};
      }
    }
    const start = Date.now();
    // The script keeps to the time itself. A little more, so that it can say what is ready.
    const made = python([SCRIPT, "make", earlier, after, dir, String(animations.secondsLeft), ...dates], {
      seconds: animations.secondsLeft + 20,
    });
    // Whole seconds: spawnSync refuses a timeout with a fraction.
    animations.secondsLeft = Math.max(1, animations.secondsLeft - Math.ceil((Date.now() - start) / 1000));
    const { clips, late } = JSON.parse(made || "{}");
    if (late) console.error("[letterboxd] animations: out of time");
    return clips || {};
  } catch (err) {
    console.error(`[letterboxd] animations: ${err.name}`);
    return {};
  }
}

/** "Since 20 December 2026: 3 changed, 1 new, 1 left". Details are lists, the top review, and the parts of a column. */
export function changeText(since, clip) {
  const counts = [
    [clip.changed, "changed"],
    [clip.new, "new"],
    [clip.gone, "left"],
  ].filter(([n]) => n > 0);
  const what = counts.map(([n, word]) => `${n} ${word}`).join(", ");
  return `Since ${since}: ${what || "only details changed"}`;
}

/** The recorded charts hold film titles, so they do not outlive the run. */
export function endAnimations(animations) {
  if (animations) rmSync(animations.dir, { recursive: true, force: true });
}

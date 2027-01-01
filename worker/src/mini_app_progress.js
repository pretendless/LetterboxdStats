// Mini App STATS wait: fill from GitHub Actions steps and the chart step's own counts.
// Weights are median seconds from Mini App runs 65–80. Percent stays below 100 until
// the run is done. The client may creep toward the current stage ceiling, never past it.

export const APP_PROGRESS_STEPS = new Set([
  "start",
  "export",
  "feed",
  "library",
  "ffmpeg",
  "cache",
  "calendar",
  "tmdb",
  "genres",
  "animations",
  "save",
  "publish",
]);

// Median seconds, Mini App Letterboxd runs 65–80 (31 Dec 2026–1 Jan 2027).
// start = queue 3s + setup 15s. save median was 0s, kept at 1s so the slice exists.
export const STAGE_SECONDS = {
  start: 18,
  export: 3,
  feed: 1,
  library: 2,
  ffmpeg: 14,
  cache: 1,
  charts: 118,
  save: 1,
  publish: 18,
};

const STAGES = [
  {
    id: "start",
    weight: STAGE_SECONDS.start,
    label: "Starting the chart run",
    match: (name) =>
      /Mask chat and file ids|checkout|setup-python|Install Python deps|Check for an owner export/i.test(name),
  },
  {
    id: "export",
    weight: STAGE_SECONDS.export,
    label: "Reading the export",
    match: (name) =>
      /Keep the previous library|Fetch the app export|Fetch the last app charts|Compare the export|Save the app library/i.test(
        name,
      ),
  },
  {
    id: "feed",
    weight: STAGE_SECONDS.feed,
    label: "Checking the feed",
    match: (name) => /Find the feed to read|Read the feed|Save the entries/i.test(name),
  },
  {
    id: "library",
    weight: STAGE_SECONDS.library,
    label: "Rebuilding the library",
    match: (name) => /Rebuild the saved library/i.test(name),
  },
  {
    id: "ffmpeg",
    weight: STAGE_SECONDS.ffmpeg,
    label: "Preparing animations",
    match: (name) => /Install ffmpeg/i.test(name),
  },
  {
    id: "cache",
    weight: STAGE_SECONDS.cache,
    label: "Loading saved film details",
    match: (name) => /Load the film cache/i.test(name),
  },
  {
    id: "charts",
    weight: STAGE_SECONDS.charts,
    label: "Building charts",
    match: (name) => /Build charts/i.test(name),
  },
  {
    id: "save",
    weight: STAGE_SECONDS.save,
    label: "Saving film details",
    match: (name) => /Save new films to the cache/i.test(name),
  },
  {
    id: "publish",
    weight: STAGE_SECONDS.publish,
    label: "Publishing the charts",
    match: (name) => /Publish the app charts/i.test(name),
  },
];

const STEP_LABELS = [
  [/Install Python deps/i, "Installing Python packages"],
  [/Check for an owner export/i, "Checking the saved library"],
  [/Keep the previous library/i, "Keeping the previous library"],
  [/Fetch the app export/i, "Reading the export"],
  [/Fetch the last app charts/i, "Loading the last charts"],
  [/Save the app library/i, "Saving the library"],
  [/Compare the export/i, "Comparing with the previous export"],
  [/Find the feed to read|Read the feed|Save the entries/i, "Checking the feed"],
  [/Rebuild the saved library/i, "Rebuilding the library"],
  [/Install ffmpeg/i, "Preparing animations"],
  [/Load the film cache/i, "Loading saved film details"],
  [/Build charts/i, "Building calendar charts"],
  [/Save new films to the cache/i, "Saving film details"],
  [/Publish the app charts/i, "Publishing the charts"],
  [/Mask chat and file ids|checkout|setup-python|Set up job/i, "Starting the chart run"],
];

const STARTING = {
  percent: 1,
  ceiling: 10,
  paceMs: 176000,
  label: "Starting the chart run",
  step: "start",
};

function clampInt(value, max = 100000) {
  const n = Number(value);
  if (!Number.isFinite(n)) return 0;
  return Math.max(0, Math.min(max, Math.floor(n)));
}

export function cleanChartProgress(raw) {
  if (!raw || typeof raw !== "object") return null;
  const step = String(raw.step || "");
  if (!APP_PROGRESS_STEPS.has(step)) return null;
  const done = clampInt(raw.done);
  const total = clampInt(raw.total);
  return { step, done, total: total < done ? done : total };
}

export function chartProgressLabel(progress) {
  const clean = cleanChartProgress(progress);
  if (!clean) return "";
  if (clean.step === "start") return "Starting the chart run";
  if (clean.step === "export") return "Reading the export";
  if (clean.step === "feed") return "Checking the feed";
  if (clean.step === "library") return "Rebuilding the library";
  if (clean.step === "ffmpeg") return "Preparing animations";
  if (clean.step === "cache") return "Loading saved film details";
  if (clean.step === "calendar") return "Building calendar charts";
  if (clean.step === "tmdb") {
    return clean.total > 1 ? `Loading TMDB details: ${clean.done}/${clean.total}` : "Loading TMDB details";
  }
  if (clean.step === "genres") return "Building genre charts";
  if (clean.step === "animations") return "Making animations";
  if (clean.step === "save") return "Saving film details";
  if (clean.step === "publish") return "Publishing the charts";
  return "";
}

function chartFraction(progress) {
  const clean = cleanChartProgress(progress);
  if (!clean) return 0;
  if (clean.step === "calendar") return clean.total > 0 && clean.done >= clean.total ? 0.15 : 0;
  if (clean.step === "tmdb") {
    const inner = clean.total > 0 ? clean.done / clean.total : 0;
    return 0.15 + inner * 0.6;
  }
  if (clean.step === "genres") return 0.8;
  if (clean.step === "animations") return 0.92;
  return 0;
}

function stepStatus(step) {
  if (!step) return "";
  if (step.status) return String(step.status);
  if (step.completed_at) return "completed";
  if (step.started_at) return "in_progress";
  return "queued";
}

function stepDone(step) {
  return stepStatus(step) === "completed";
}

function stepSkipped(step) {
  return step && (step.conclusion === "skipped" || step.status === "skipped");
}

function stageSteps(steps, stage) {
  return (steps || []).filter((step) => step && stage.match(String(step.name || "")));
}

function stageState(steps, stage) {
  const matched = stageSteps(steps, stage);
  if (!matched.length) return "absent";
  if (matched.every(stepSkipped)) return "skipped";
  const live = matched.filter((step) => !stepSkipped(step));
  if (live.some((step) => stepStatus(step) === "in_progress")) return "active";
  if (live.length && live.every(stepDone)) return "done";
  if (live.some(stepDone) && live.some((step) => stepStatus(step) === "queued" || stepStatus(step) === "pending")) {
    return "active";
  }
  return "queued";
}

function liveGithubStep(steps) {
  return (steps || []).find((step) => step && !stepSkipped(step) && stepStatus(step) === "in_progress") || null;
}

function labelForGithubStep(step) {
  const name = String((step && step.name) || "");
  for (const [pattern, label] of STEP_LABELS) {
    if (pattern.test(name)) return label;
  }
  return "";
}

function runMs(weightSum) {
  return Math.max(1000, Math.round((weightSum || STAGES.reduce((sum, stage) => sum + stage.weight, 0)) * 1000));
}

function publicProgress(progress, weightSum) {
  return {
    percent: progress.percent,
    ceiling: Math.max(progress.percent, Math.min(99, progress.ceiling || progress.percent)),
    paceMs: runMs(weightSum),
    label: progress.label,
    step: progress.step,
  };
}

export function startingProgress() {
  return { ...STARTING, paceMs: runMs() };
}

function furtherProgress(left, right) {
  if (!left) return right;
  if (!right) return left;
  if (right.percent > left.percent) return right;
  if (right.percent === left.percent && right.step !== left.step) {
    const order = [...APP_PROGRESS_STEPS];
    return order.indexOf(right.step) > order.indexOf(left.step) ? right : left;
  }
  return left;
}

function postedStageId(step) {
  if (step === "calendar" || step === "tmdb" || step === "genres" || step === "animations") return "charts";
  return step;
}

export function progressFromPosted(progress) {
  const clean = cleanChartProgress(progress);
  const label = chartProgressLabel(clean);
  if (!clean || !label) return null;
  const stageId = postedStageId(clean.step);
  const visible = STAGES;
  const weightSum = visible.reduce((sum, entry) => sum + entry.weight, 0) || 1;
  let filled = 0;
  for (const stage of visible) {
    if (stage.id === stageId) break;
    filled += stage.weight;
  }
  const charts = STAGES.find((stage) => stage.id === "charts");
  if (stageId === "charts") filled += charts.weight * chartFraction(clean);
  const percent = Math.max(1, Math.min(99, Math.round((filled / weightSum) * 100)));
  const stage = STAGES.find((entry) => entry.id === stageId) || STAGES[0];
  let before = 0;
  for (const entry of STAGES) {
    if (entry.id === stageId) break;
    before += entry.weight;
  }
  const ceiling = Math.min(99, Math.round(((before + stage.weight) / weightSum) * 100));
  return publicProgress(
    {
      percent,
      ceiling: Math.max(percent, ceiling),
      label,
      step: clean.step,
    },
    weightSum,
  );
}

export function progressFromSteps(steps, chartProgress) {
  const posted = progressFromPosted(chartProgress);
  if (!Array.isArray(steps) || !steps.length) return posted || startingProgress();

  const visible = STAGES.map((stage) => ({ stage, state: stageState(steps, stage) })).filter(
    (entry) => entry.state !== "absent" && entry.state !== "skipped",
  );
  if (!visible.length) return posted || startingProgress();

  const weightSum = visible.reduce((sum, entry) => sum + entry.stage.weight, 0) || 1;
  let filled = 0;
  let before = 0;
  let current = visible[visible.length - 1];
  for (const entry of visible) {
    if (entry.state === "done") {
      filled += entry.stage.weight;
      before += entry.stage.weight;
      continue;
    }
    current = entry;
    if (entry.state === "active") {
      const live = stageSteps(steps, entry.stage).filter((step) => !stepSkipped(step));
      const doneCount = live.filter(stepDone).length;
      const share = live.length ? doneCount / live.length : 0;
      if (entry.stage.id === "charts") {
        filled += entry.stage.weight * Math.max(share, chartFraction(chartProgress));
      } else {
        filled += entry.stage.weight * share;
      }
    }
    break;
  }

  const percent = Math.max(1, Math.min(99, Math.round((filled / weightSum) * 100)));
  const stageEnd = Math.min(99, Math.round(((before + current.stage.weight) / weightSum) * 100));
  let label = current.stage.label;
  let step = current.stage.id;
  const live = liveGithubStep(steps);
  const liveLabel = labelForGithubStep(live);
  if (liveLabel) label = liveLabel;
  if (current.stage.id === "charts") {
    const chartLabel = chartProgressLabel(chartProgress);
    if (chartLabel) {
      label = chartLabel;
      step = cleanChartProgress(chartProgress).step;
    } else if (current.state === "active") {
      label = "Building calendar charts";
      step = "calendar";
    }
  }
  if (!live && current.state === "queued" && current.stage.id === "start") {
    label = "Waiting for a runner";
  }

  const fromSteps = publicProgress(
    {
      percent,
      ceiling: Math.max(percent, stageEnd),
      label,
      step,
    },
    weightSum,
  );
  return furtherProgress(fromSteps, posted);
}

export function progressMacMessage(jobId, step, done, total) {
  return `${jobId}\n${step}\n${done}\n${total}`;
}

export async function hmacHex(secret, message) {
  const key = await crypto.subtle.importKey(
    "raw",
    new TextEncoder().encode(String(secret || "")),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  const signed = await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(String(message || "")));
  return [...new Uint8Array(signed)].map((byte) => byte.toString(16).padStart(2, "0")).join("");
}

export function macEqual(left, right) {
  const a = String(left || "");
  const b = String(right || "");
  if (a.length !== b.length || !a.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

export function workflowJobsUrl(repo, runId) {
  const parts = String(repo || "").split("/");
  if (parts.length !== 2) throw new Error("repo");
  const [owner, name] = parts;
  if (!/^[A-Za-z0-9_.-]+$/.test(owner) || !/^[A-Za-z0-9_.-]+$/.test(name)) throw new Error("repo");
  if (!/^[0-9]{1,12}$/.test(String(runId))) throw new Error("run");
  return `https://api.github.com/repos/${owner}/${name}/actions/runs/${runId}/jobs`;
}

export function workflowJobUrl(repo, jobId) {
  const parts = String(repo || "").split("/");
  if (parts.length !== 2) throw new Error("repo");
  const [owner, name] = parts;
  if (!/^[A-Za-z0-9_.-]+$/.test(owner) || !/^[A-Za-z0-9_.-]+$/.test(name)) throw new Error("repo");
  if (!/^[0-9]{1,12}$/.test(String(jobId))) throw new Error("job");
  return `https://api.github.com/repos/${owner}/${name}/actions/jobs/${jobId}`;
}

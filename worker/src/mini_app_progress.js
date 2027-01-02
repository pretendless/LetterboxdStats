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
  "countries",
  "directors",
  "actors",
  "languages",
  "studios",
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

const STEP_LABELS_POSTED = {
  start: "Starting the chart run",
  export: "Reading the export",
  feed: "Checking the feed",
  library: "Rebuilding the library",
  ffmpeg: "Preparing animations",
  cache: "Loading saved film details",
  calendar: "Building calendar charts",
  tmdb: "Loading TMDB details",
  genres: "Building genre charts",
  countries: "Building country charts",
  directors: "Building directors charts",
  actors: "Building actors charts",
  languages: "Building language charts",
  studios: "Building studio charts",
  animations: "Making animations",
  save: "Saving film details",
  publish: "Publishing the charts",
};

function withPostedCount(label, clean) {
  if (!label) return "";
  if (label.startsWith("Building") || label === "Making animations") return label;
  return clean.total > 1 ? `${label}: ${clean.done}/${clean.total}` : label;
}

export function chartProgressLabel(progress) {
  const clean = cleanChartProgress(progress);
  if (!clean) return "";
  return withPostedCount(STEP_LABELS_POSTED[clean.step] || "", clean);
}

const TMDB_CHART_STEPS = ["genres", "countries", "directors", "actors", "languages", "studios"];

function chartFraction(progress) {
  const clean = cleanChartProgress(progress);
  if (!clean) return 0;
  const inner = clean.total > 1 ? clean.done / clean.total : clean.total > 0 && clean.done >= clean.total ? 1 : 0;
  if (clean.step === "calendar") return inner * 0.15;
  if (clean.step === "tmdb") return 0.15 + inner * 0.6;
  const tmdbChartAt = TMDB_CHART_STEPS.indexOf(clean.step);
  if (tmdbChartAt >= 0) return 0.75 + ((tmdbChartAt + inner) / TMDB_CHART_STEPS.length) * 0.1;
  if (clean.step === "animations") return 0.85 + inner * 0.1;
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
  const view = {
    percent: progress.percent,
    ceiling: Math.max(progress.percent, Math.min(99, progress.ceiling || progress.percent)),
    paceMs: runMs(weightSum),
    label: progress.label,
    step: progress.step,
  };
  if (progress.total > 1) {
    view.done = progress.done;
    view.total = progress.total;
  }
  return view;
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
  if (right.percent === left.percent && right.step === left.step && (right.done || 0) > (left.done || 0)) {
    return right;
  }
  return left;
}

function postedStageId(step) {
  if (step === "calendar" || step === "tmdb" || TMDB_CHART_STEPS.includes(step) || step === "animations") {
    return "charts";
  }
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
      done: clean.done,
      total: clean.total,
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
  const postedClean = cleanChartProgress(chartProgress);
  const chartLabel = chartProgressLabel(chartProgress);
  if (current.stage.id === "charts") {
    if (chartLabel) {
      label = chartLabel;
      step = postedClean.step;
    } else if (current.state === "active") {
      label = "Building calendar charts";
      step = "calendar";
    }
  } else if (chartLabel && postedClean && postedStageId(postedClean.step) === current.stage.id) {
    label = chartLabel;
    step = postedClean.step;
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
      done: postedClean && postedClean.step === step ? postedClean.done : 0,
      total: postedClean && postedClean.step === step ? postedClean.total : 0,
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

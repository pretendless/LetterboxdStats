import assert from "node:assert/strict";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { isOwner, ownerIds } from "../letterboxd_owners.mjs";
import { main as chartsMain, publicStderr } from "../../scripts/letterboxd_genres_run.mjs";
import { main } from "../../scripts/letterboxd_history.mjs";
import { handle } from "../../worker/src/index.js";
import { historyText } from "../../worker/src/library_history.js";

const OWNER = 1001;

test("owner ids: numeric only, empty means nobody", () => {
  assert.deepEqual(ownerIds("1001, 1002\n x,-5,007"), ["1001", "1002"]);
  assert.deepEqual(ownerIds(undefined), []);
  assert.equal(isOwner(1001, "1001,1002"), true);
  assert.equal(isOwner(100, "1001,1002"), false);
  assert.equal(isOwner("", ""), false);
});

/** Run a step the way the workflow does: inputs in the event file, fake Telegram. */
async function step(action, { chatId = "1001", owners = "1001,1002", telegram, env = {} } = {}) {
  const dir = mkdtempSync(join(tmpdir(), "history-test-"));
  const paths = { GITHUB_EVENT_PATH: join(dir, "event.json"), GITHUB_OUTPUT: join(dir, "output") };
  writeFileSync(paths.GITHUB_EVENT_PATH, JSON.stringify({ inputs: { chat_id: chatId, file_id: "F" } }));
  writeFileSync(paths.GITHUB_OUTPUT, "");
  const sent = [];
  const real = globalThis.fetch;
  globalThis.fetch = async (url, init) => {
    if (telegram) return telegram(url);
    if (url.endsWith("/getFile")) return Response.json({ ok: true, result: { file_path: "documents/f.zip" } });
    if (url.includes("/file/")) return new Response("not a zip");
    if (String(url).includes("/lebxd/app/progress")) return Response.json({ ok: true });
    sent.push(JSON.parse(init.body));
    return Response.json({ ok: true, result: {} });
  };
  try {
    const ok = await main(action, { PATH: process.env.PATH, LETTERBOXD_OWNER_IDS: owners, ...paths, ...env });
    return { ok, sent, output: readFileSync(paths.GITHUB_OUTPUT, "utf8") };
  } finally {
    globalThis.fetch = real;
    rmSync(dir, { recursive: true, force: true });
  }
}

test("is-owner opens the comparison step for owners only", async () => {
  assert.equal((await step("is-owner")).output, "owner=true\n");
  for (const options of [{ chatId: "7" }, { owners: "" }, { chatId: "" }, { chatId: "-1001" }]) {
    assert.equal((await step("is-owner", options)).output, "");
  }
});

test("compare refuses a non-owner even if the step runs", async () => {
  const telegram = async () => assert.fail("must not call Telegram");
  assert.deepEqual(await step("compare", { chatId: "7", telegram }), { ok: true, sent: [], output: "" });
});

test("remember saves a Mini App ZIP for a non-owner and skips owners", async () => {
  const dir = mkdtempSync(join(tmpdir(), "app-remember-"));
  const zip = join(dir, "export.zip");
  writeFileSync(zip, "PK invented");
  const seen = join(dir, "seen");
  const telegram = async () => assert.fail("must not call Telegram");
  try {
    const PATH = fakePython(dir, `echo "$4" > "${seen}"; echo '{"status":"saved","messages":[]}' > "$3"`);
    const saved = await step("remember", {
      chatId: "7",
      telegram,
      env: { PATH, APP_ZIP: zip, LETTERBOXD_APP: "true" },
    });
    assert.equal(saved.ok, true);
    assert.equal(readFileSync(seen, "utf8").trim(), zip);
    assert.deepEqual(saved.sent, []);
    assert.deepEqual(await step("remember", { telegram, env: { LETTERBOXD_APP: "true" } }), { ok: true, sent: [], output: "" });
    assert.deepEqual(await step("remember", { chatId: "7", telegram }), { ok: true, sent: [], output: "" });
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("compare of an app ZIP uses that file, and a first export is not marked compared", async () => {
  const dir = mkdtempSync(join(tmpdir(), "app-compare-"));
  const zip = join(dir, "export.zip");
  writeFileSync(zip, "PK invented");
  const seen = join(dir, "seen");
  const telegram = async () => assert.fail("must not call Telegram");
  try {
    const comparedPath = fakePython(dir, `echo "$4" > "${seen}"; echo '{"status":"compared","messages":["Library comparison"]}' > "$3"`);
    const compared = await step("compare", {
      telegram,
      env: { PATH: comparedPath, APP_ZIP: zip, LETTERBOXD_APP: "true", LEBXDBOT_TOKEN: "t" },
    });
    assert.equal(compared.ok, true);
    assert.equal(readFileSync(seen, "utf8").trim(), zip);
    assert.equal(compared.output, "compared=true\n");
    assert.deepEqual(compared.sent, []);

    const baselineDir = join(dir, "baseline");
    mkdirSync(baselineDir);
    const baselinePath = fakePython(baselineDir, `echo "$4" > "${seen}"; echo '{"status":"baseline","messages":["Your next export will be compared"]}' > "$3"`);
    const baseline = await step("compare", {
      telegram,
      env: { PATH: baselinePath, APP_ZIP: zip, LETTERBOXD_APP: "true", LEBXDBOT_TOKEN: "t" },
    });
    assert.equal(baseline.ok, true);
    assert.equal(baseline.output, "");
    assert.deepEqual(baseline.sent, []);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("compare tells the owner when the export could not be read", async () => {
  const calls = [];
  const { ok } = await step("compare", {
    telegram: async (url) => {
      calls.push(url.split("/").pop());
      return url.endsWith("/getFile") ? new Response("", { status: 400 }) : Response.json({ ok: true });
    },
  });
  assert.equal(ok, false);
  assert.deepEqual(calls, ["getFile", "sendMessage"]);
  // An unreadable ZIP is explained by the chart step, so this one stays silent.
  assert.deepEqual((await step("compare")).sent, []);
});

/** A folder with a python3 that runs this shell script instead. $1 is the script, then its arguments. */
function fakePython(dir, script) {
  const bin = join(dir, "bin");
  mkdirSync(bin);
  writeFileSync(join(bin, "python3"), `#!/bin/sh\n${script}\n`, { mode: 0o755 });
  return `${bin}:${process.env.PATH}`;
}

test("rebuild hands the chart step a file path, and nothing after a failure", async () => {
  const dir = mkdtempSync(join(tmpdir(), "rebuild-test-"));
  const RUNNER_TEMP = join(dir, "temp");
  mkdirSync(RUNNER_TEMP);
  const result = join(dir, "result.json");
  try {
    const PATH = fakePython(dir, `echo zip > "$4"; cp "${result}" "$3"; test "$2" = rebuild && ! grep -q failed "${result}"`);
    const env = { PATH, RUNNER_TEMP };

    writeFileSync(result, JSON.stringify({ status: "rebuilt", messages: [] }));
    const done = await step("rebuild", { env });
    assert.deepEqual([done.ok, done.sent], [true, []]);
    const [, zip] = /^zip=(.*)\n$/.exec(done.output);
    assert.ok(zip.startsWith(RUNNER_TEMP) && existsSync(zip));
    rmSync(join(zip, ".."), { recursive: true });

    // The freshness line is sent before the charts, and losing it does not stop them.
    writeFileSync(result, JSON.stringify({ status: "rebuilt", messages: ["Full export: today."] }));
    const fresh = await step("rebuild", { env });
    assert.deepEqual([fresh.ok, fresh.sent.map(({ text }) => text)], [true, ["Full export: today."]]);
    for (const telegram of [async () => new Response("", { status: 500 }), async () => { throw new Error("offline"); }]) {
      const lost = await step("rebuild", { env, telegram });
      assert.equal(lost.ok, true);
      assert.match(lost.output, /^zip=/);
    }
    for (const name of readdirSync(RUNNER_TEMP)) rmSync(join(RUNNER_TEMP, name), { recursive: true });

    writeFileSync(result, JSON.stringify({ status: "failed", messages: ["Nothing is saved"] }));
    const failed = await step("rebuild", { env });
    assert.deepEqual([failed.ok, failed.output, failed.sent.map(({ text }) => text)], [false, "", ["Nothing is saved"]]);

    rmSync(result); // the script died without a word
    const died = await step("rebuild", { env });
    assert.deepEqual([died.ok, died.output, died.sent.length], [false, "", 1]);
    assert.match(died.sent[0].text, /no charts were made/);

    writeFileSync(result, JSON.stringify({ status: "rebuilt", messages: [] }));
    assert.deepEqual(await step("rebuild", { env, chatId: "7" }), { ok: false, sent: [], output: "" });
    assert.deepEqual(readdirSync(RUNNER_TEMP), []);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("previous leaves a file or nothing, and never writes to a chat", async () => {
  const dir = mkdtempSync(join(tmpdir(), "previous-test-"));
  const RUNNER_TEMP = join(dir, "temp");
  mkdirSync(RUNNER_TEMP);
  const telegram = async () => assert.fail("must not call Telegram");
  const run = async (name, script, options = {}) => {
    mkdirSync(join(dir, name));
    const PATH = fakePython(join(dir, name), script);
    return step("previous", { env: { PATH, RUNNER_TEMP }, telegram, ...options });
  };
  const answer = `echo '{"status": "any", "messages": []}' > "$3"`;
  try {
    const kept = await run("kept", `echo zip > "$4"; ${answer}`);
    const [, zip] = /^zip=(.*)\n$/.exec(kept.output);
    assert.ok(kept.ok && zip.startsWith(RUNNER_TEMP) && existsSync(zip));
    rmSync(join(zip, ".."), { recursive: true });

    assert.deepEqual(await run("empty", answer), { ok: true, sent: [], output: "" });
    for (const [name, script] of [["failed", `echo half > "$4"; ${answer}; exit 1`], ["died", `echo half > "$4"`]]) {
      assert.deepEqual(await run(name, script), { ok: false, sent: [], output: "" });
    }
    assert.deepEqual(await run("other", "exit 1", { chatId: "7" }), { ok: true, sent: [], output: "" });
    assert.deepEqual(readdirSync(RUNNER_TEMP), []);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

test("the public log gets places and error types, never error texts", () => {
  const stderr = [
    "/x/letterboxd_genre_charts.py:9: UserWarning: Glyph 26144 (\\N{CJK}) missing from font",
    "  plt.savefig('Secret Title')",
    "Traceback (most recent call last):",
    '  File "/x/scripts/letterboxd_genre_charts.py", line 12, in main',
    "    raise ValueError(title)",
    "ValueError: Secret Title",
    "2001 Secret Title",
    "urllib.error.HTTPError: HTTP Error 404: Secret Title",
    "KeyboardInterrupt",
  ].join("\n");
  assert.equal(
    publicStderr(stderr),
    "  letterboxd_genre_charts.py:12 in main\nValueError\nurllib.error.HTTPError\nKeyboardInterrupt",
  );
  assert.equal(publicStderr(""), "");
});

test("the chart job reads the library file, and a crash keeps titles in the chat only", async () => {
  const dir = mkdtempSync(join(tmpdir(), "charts-test-"));
  const saved = { env: { ...process.env }, fetch: globalThis.fetch, error: console.error };
  const urls = [];
  const sent = [];
  const log = [];
  try {
    const PATH = fakePython(dir, `echo "$2" > "${join(dir, "seen")}"; echo "ValueError: Secret Title" >&2; exit 1`);
    Object.assign(process.env, {
      PATH, LEBXDBOT_TOKEN: "t", TMDB_BEARER_TOKEN: "b", CHAT_ID: "1001", FILE_ID: "", LIBRARY_ZIP: "/temp/export.zip",
      JOB_ID: `test-${process.pid}`,
    });
    globalThis.fetch = async (url, init) => {
      urls.push(url.split("/").pop());
      sent.push(JSON.parse(init.body).text);
      return Response.json({ ok: true, result: {} });
    };
    console.error = (...args) => log.push(args.join(" "));
    await assert.rejects(chartsMain(), { message: "calendar charts were not created" });
    assert.equal(readFileSync(join(dir, "seen"), "utf8"), "/temp/export.zip\n");
    assert.deepEqual(urls, ["sendMessage"]);
    assert.match(sent[0], /Secret Title/);
    assert.deepEqual(log, ["[letterboxd] calendar script: exit 1", "ValueError"]);

    process.env.LIBRARY_ZIP = "";
    await assert.rejects(chartsMain(), { message: "FILE_ID missing" });
  } finally {
    rmSync(join(tmpdir(), `letterboxd-test-${process.pid}`), { recursive: true, force: true });
    for (const name of Object.keys(process.env)) if (!(name in saved.env)) delete process.env[name];
    Object.assign(process.env, saved.env);
    globalThis.fetch = saved.fetch;
    console.error = saved.error;
    rmSync(dir, { recursive: true, force: true });
  }
});

test("migrate fails without a token and never writes to a chat", async () => {
  const { ok, sent } = await step("migrate", { chatId: "" });
  assert.deepEqual([ok, sent], [false, []]);
});

/** Steps of a workflow file as text, keyed by name. */
function workflowSteps(file) {
  const text = readFileSync(new URL(`../../.github/workflows/${file}`, import.meta.url), "utf8");
  const [head, ...steps] = text.split(/^ {6}- /m);
  return { head, steps: steps.map((body) => ({ name: (/^name: (.*)$/m.exec(body) || [])[1] || "", body })) };
}

test("letterboxd.yml gives the Cloudflare token to owner steps and the film cache, never to the charts", () => {
  const { head, steps } = workflowSteps("letterboxd.yml");
  const code = (body) => body.replace(/^\s*#.*$/gm, "");
  assert.doesNotMatch(code(head), /CLOUDFLARE|OWNER_IDS/);
  const holders = steps.filter(({ body }) => /CLOUDFLARE_API_TOKEN/.test(code(body)));
  assert.deepEqual(holders.map(({ name }) => name), [
    "Keep the previous library", "Fetch the app export", "Fetch the last app charts",
    "Save the app library",
    "Compare the export with the previous one",
    "Find the feed to read", "Save the entries",
    "Rebuild the saved library",
    "Load the film cache", "Save new films to the cache",
    "Publish the app charts",
  ]);
  const [previous, appzip, prevcharts, remember, compare, find, save, rebuild] = holders.map(({ body }) => code(body));
  assert.match(appzip, /run: node scripts\/letterboxd_app_store\.mjs prepare\n/);
  assert.doesNotMatch(appzip, /LEBXDBOT_TOKEN/);
  assert.match(prevcharts, /run: node scripts\/letterboxd_app_store\.mjs restore\n/);
  assert.match(prevcharts, /^ +if: steps\.appzip\.outputs\.app == 'true'$/m);
  assert.match(prevcharts, /^ +continue-on-error: true$/m);
  assert.doesNotMatch(prevcharts, /LEBXDBOT_TOKEN/);
  // First of all, for both kinds of runs: later steps save something new. It cannot stop the charts or write to a chat.
  assert.match(previous, /^ +if: steps\.owner\.outputs\.owner == 'true'$/m);
  assert.match(previous, /^ +continue-on-error: true$/m);
  assert.match(previous, /run: node scripts\/letterboxd_history\.mjs previous\n/);
  assert.doesNotMatch(previous, /LEBXDBOT_TOKEN/);
  // The check comes first, for /charts only, and cannot stop the charts.
  assert.match(remember, /^ +if: steps\.appzip\.outputs\.app == 'true' && steps\.appzip\.outputs\.zip != '' && steps\.owner\.outputs\.owner != 'true'$/m);
  assert.match(remember, /^ +continue-on-error: true$/m);
  assert.match(remember, /run: node scripts\/letterboxd_history\.mjs remember\n/);
  assert.doesNotMatch(remember, /LEBXDBOT_TOKEN/);
  assert.match(find, /^ +if: \(steps\.owner\.outputs\.owner == 'true' \|\| steps\.appzip\.outputs\.app == 'true'\) && \(inputs\.source == 'library' \|\| inputs\.source == 'test'\)$/m);
  for (const body of [find, save]) assert.match(body, /^ +continue-on-error: true$/m);
  assert.match(save, /^ +if: steps\.feed\.outcome == 'success' && inputs\.source == 'library'$/m);
  assert.match(compare, /^ +if: steps\.owner\.outputs\.owner == 'true' && inputs\.source != 'library' && inputs\.source != 'test'$/m);
  assert.match(compare, /^ +continue-on-error: true$/m);
  assert.match(compare, /run: node scripts\/letterboxd_history\.mjs compare\n/);
  assert.match(rebuild, /^ +if: \(steps\.owner\.outputs\.owner == 'true' \|\| steps\.appzip\.outputs\.app == 'true'\) && \(inputs\.source == 'library' \|\| inputs\.source == 'test'\)$/m);
  assert.doesNotMatch(rebuild, /continue-on-error/);
  assert.match(rebuild, /run: node scripts\/letterboxd_history\.mjs rebuild\n/);

  const charts = steps.findIndex(({ body }) => body.includes("letterboxd_genres_run.mjs"));
  assert.equal(charts, steps.indexOf(holders[8]) + 1);
  assert.equal(charts, steps.indexOf(holders[9]) - 1);
  assert.doesNotMatch(code(steps[charts].body), /CLOUDFLARE|OWNER_IDS|D1/);
  assert.match(steps[charts].body, /LIBRARY_ZIP: \$\{\{ steps\.library\.outputs\.zip \|\| steps\.appzip\.outputs\.zip \}\}/);
  assert.match(steps[charts].body, /LETTERBOXD_SAVED_LIBRARY: \$\{\{ steps\.library\.outputs\.zip != '' && '1' \|\| '' \}\}/);
  assert.match(steps[charts].body, /PREVIOUS_CHART_PICTURES: \$\{\{ steps\.prevcharts\.outputs\.dir \}\}/);
  const publish = code(holders[10].body);
  assert.match(publish, /^ +if: always\(\)$/m);
  assert.match(publish, /run: node scripts\/letterboxd_app_store\.mjs publish\n/);
  assert.doesNotMatch(publish, /LEBXDBOT_TOKEN/);
  assert.doesNotMatch(steps.map(({ body }) => code(body)).join(""), /upload-artifact|actions\/cache/);
});

test("the film cache runs for everyone, cannot stop the charts, and is saved after a failure", () => {
  const [load, save, ...more] = workflowSteps("letterboxd.yml").steps
    .map(({ body }) => body.replace(/^\s*#.*$/gm, ""))
    .filter((body) => body.includes("letterboxd_film_cache.py"));
  assert.deepEqual(more, []);
  assert.match(load, /run: python3 scripts\/letterboxd_film_cache\.py load\n/);
  assert.doesNotMatch(load, /^ +if:/m);
  assert.match(save, /run: python3 scripts\/letterboxd_film_cache\.py save\n/);
  assert.match(save, /^ +if: always\(\)$/m);
  for (const body of [load, save]) {
    assert.match(body, /^ +continue-on-error: true$/m);
    assert.match(body, /^ +timeout-minutes: 3$/m);
    assert.doesNotMatch(body, /inputs\.|OWNER_IDS|TMDB_BEARER_TOKEN|LEBXDBOT_TOKEN/);
  }
});

test("the step that reads the feed gets no secret, and saving gets no bot token", () => {
  const steps = workflowSteps("letterboxd.yml").steps
    .map(({ body }) => body.replace(/^\s*#.*$/gm, ""))
    .filter((body) => body.includes("letterboxd_rss_poll"));
  assert.deepEqual(steps.map((body) => /run: (.*)/.exec(body)[1]), [
    "python3 scripts/letterboxd_rss_poll.py targets",
    "python3 scripts/letterboxd_rss_poll.py fetch",
    "python3 scripts/letterboxd_rss_poll.py save",
  ]);
  assert.doesNotMatch(steps[1], /secrets\.|env:|inputs\./);
  assert.match(steps[1], /if: .*steps\.targets\.outputs\.ready == 'true'/);
  assert.match(steps[2], /if: .*\.outcome == 'success'/);
  assert.doesNotMatch(steps.join(""), /LEBXDBOT_TOKEN/);
});

test("nothing reads the feed on a schedule", () => {
  const read = (path) => readFileSync(new URL(`../../${path}`, import.meta.url), "utf8");
  // Without this key a deploy keeps the trigger that is already on the worker.
  assert.match(read("worker/wrangler.toml"), /^\[triggers\]\ncrons = \[\]$/m);
  assert.doesNotMatch(read("worker/src/entry.js"), /scheduled/);
  const files = readdirSync(new URL("../../.github/workflows/", import.meta.url));
  assert.deepEqual(files.filter((file) => read(`.github/workflows/${file}`).includes("letterboxd_rss_poll")), ["letterboxd.yml"]);
  for (const file of files) assert.doesNotMatch(read(`.github/workflows/${file}`), /^\s*schedule:/m);
});

async function command(text, { id = OWNER, chat = {}, env = {}, status = 204 } = {}) {
  const sent = [];
  const calls = [];
  const res = await handle(
    new Request("https://t2t-box.example/lebxd", {
      method: "POST",
      headers: { "X-Telegram-Bot-Api-Secret-Token": "hook", "content-type": "application/json" },
      body: JSON.stringify({ message: { text, from: { id }, chat: { id, type: "private", ...chat } } }),
    }),
    { WEBHOOK_SECRET: "hook", GHLEBXD_DISPATCH_TOKEN: "gh", LETTERBOXD_OWNER_IDS: "1001,1002", ...env },
    {
      sendMessage: async (_env, chatId, body) => sent.push({ chatId, body }),
      fetch: async (url, init) => {
        calls.push({ url, body: JSON.parse(init.body) });
        return new Response(null, { status });
      },
    },
  );
  assert.equal(res.status, 200);
  return { sent, calls };
}

test("/forget asks first, then starts the delete for the sender only", async () => {
  const asked = await command("/forget");
  assert.deepEqual(asked.sent, [{ chatId: OWNER, body: historyText.confirm }]);
  assert.equal(asked.calls.length, 0);
  assert.match(historyText.confirm, /RSS/);
  assert.equal((await command("/forget yes 1002")).calls.length, 0);

  const done = await command("/forget@lebxdbot yes");
  assert.deepEqual(done.sent, [{ chatId: OWNER, body: historyText.starting }]);
  assert.match(done.calls[0].url, /\/workflows\/library-history\.yml\/dispatches$/);
  assert.deepEqual(done.calls[0].body, { ref: "main", inputs: { action: "forget", chat_id: "1001" } });

  assert.match((await command("/forget yes", { status: 403 })).sent[0].body, /403.*Nothing was deleted/);
});

test("/forget stays an unknown command for everyone else", async () => {
  for (const options of [
    { id: 7 },
    { env: { LETTERBOXD_OWNER_IDS: "" } },
    { chat: { id: -100, type: "group" } },
    { chat: { type: "group" } },
  ]) {
    const { sent, calls } = await command("/forget yes", options);
    assert.deepEqual([sent, calls], [[], []]);
  }
});

import assert from "node:assert/strict";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { isOwner, ownerIds } from "../letterboxd_owners.mjs";
import { main as chartsMain, publicStderr } from "../../scripts/letterboxd_genres_run.mjs";
import { main } from "../../scripts/letterboxd_history.mjs";
import { main as saveFeed } from "../../scripts/letterboxd_rss_poll.mjs";
import { startFeedPoll } from "../../worker/src/feed_poll.js";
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

test("letterboxd.yml gives the Cloudflare token to owner steps only, never to the charts", () => {
  const { head, steps } = workflowSteps("letterboxd.yml");
  const code = (body) => body.replace(/^\s*#.*$/gm, "");
  assert.doesNotMatch(code(head), /CLOUDFLARE|OWNER_IDS/);
  const holders = steps.filter(({ body }) => /CLOUDFLARE_API_TOKEN/.test(code(body)));
  assert.deepEqual(holders.map(({ name }) => name), [
    "Compare the export with the previous one", "Find the feed to read", "Save the entries", "Rebuild the saved library",
  ]);
  const [compare, find, save, rebuild] = holders.map(({ body }) => code(body));
  // The check comes first, for /charts only, and cannot stop the charts.
  assert.match(find, /^ +if: steps\.owner\.outputs\.owner == 'true' && inputs\.source == 'library'$/m);
  for (const body of [find, save]) assert.match(body, /^ +continue-on-error: true$/m);
  assert.match(compare, /^ +if: steps\.owner\.outputs\.owner == 'true' && inputs\.source != 'library'$/m);
  assert.match(compare, /^ +continue-on-error: true$/m);
  assert.match(compare, /run: node scripts\/letterboxd_history\.mjs compare\n/);
  assert.match(rebuild, /^ +if: steps\.owner\.outputs\.owner == 'true' && inputs\.source == 'library'$/m);
  assert.doesNotMatch(rebuild, /continue-on-error/);
  assert.match(rebuild, /run: node scripts\/letterboxd_history\.mjs rebuild\n/);

  const charts = steps.findIndex(({ body }) => body.includes("letterboxd_genres_run.mjs"));
  assert.ok(charts > steps.indexOf(holders.at(-1)));
  assert.doesNotMatch(code(steps[charts].body), /CLOUDFLARE|OWNER_IDS|D1/);
  assert.match(steps[charts].body, /LIBRARY_ZIP: \$\{\{ steps\.library\.outputs\.zip \}\}/);
  assert.doesNotMatch(steps.map(({ body }) => code(body)).join(""), /upload-artifact|actions\/cache/);
});

test("the step that reads the feed gets no secret, and both workflows run the same three", () => {
  const code = (body) => body.replace(/^\s*#.*$/gm, "");
  const checks = ["letterboxd-feed.yml", "letterboxd.yml"].map((file) =>
    workflowSteps(file).steps.map(({ body }) => code(body)).filter((body) => body.includes("letterboxd_rss_poll")));
  for (const steps of checks) {
    assert.deepEqual(steps.map((body) => /run: (.*)/.exec(body)[1]), [
      "python3 scripts/letterboxd_rss_poll.py targets",
      "python3 scripts/letterboxd_rss_poll.py fetch",
      "node scripts/letterboxd_rss_poll.mjs",
    ]);
    assert.doesNotMatch(steps[1], /secrets\.|env:|inputs\./);
    assert.match(steps[1], /if: .*steps\.targets\.outputs\.ready == 'true'/);
    assert.match(steps[2], /if: .*\.outcome == 'success'/);
  }
  const { head, steps } = workflowSteps("letterboxd-feed.yml");
  assert.doesNotMatch(code(head), /inputs|run-name|secrets\.|schedule/); // all of these are public
  assert.match(head, /workflow_dispatch:\n\n/);
  assert.doesNotMatch(steps.map(({ body }) => code(body)).join(""), /upload-artifact|actions\/cache|inputs\./);
});

test("the save step sends each owner their own message and cleans up", async () => {
  const dir = mkdtempSync(join(tmpdir(), "feed-test-"));
  const real = { fetch: globalThis.fetch, error: console.error };
  const sent = [];
  const log = [];
  const run = async (script, telegram) => {
    const RUNNER_TEMP = mkdtempSync(join(dir, "run-"));
    const folder = join(RUNNER_TEMP, "letterboxd-feed");
    mkdirSync(folder);
    writeFileSync(join(folder, "all.json"), JSON.stringify([["1001", "<b>One</b>"], ["1002", "<b>Two</b>"]]));
    sent.length = 0;
    globalThis.fetch = async (url, init) => {
      const body = JSON.parse(init.body);
      sent.push([body.chat_id, body.text]);
      return telegram(body.chat_id);
    };
    const ok = await saveFeed({ PATH: fakePython(RUNNER_TEMP, script), RUNNER_TEMP, LEBXDBOT_TOKEN: "t" });
    assert.equal(existsSync(folder), false);
    return ok;
  };
  const all = 'cd "$RUNNER_TEMP/letterboxd-feed" && test "$2" = save && cp all.json messages.json';
  const both = [["1001", "<b>One</b>"], ["1002", "<b>Two</b>"]];
  try {
    console.error = (...args) => log.push(args.join(" "));
    assert.equal(await run(all, () => Response.json({ ok: true })), true);
    assert.deepEqual(sent, both);
    assert.equal(await run(`${all}; exit 1`, () => Response.json({ ok: true })), false);
    assert.deepEqual(sent, both);
    // One chat fails, the other still gets its message.
    const broken = (id) => { if (id === "1001") throw new Error("offline"); return Response.json({ ok: true }); };
    assert.equal(await run(all, broken), false);
    assert.deepEqual(sent, both);
    assert.equal(await run("exit 1", () => assert.fail("nothing to send")), false);
    assert.doesNotMatch(log.join("\n"), /1001|1002|One|Two/);
  } finally {
    globalThis.fetch = real.fetch;
    console.error = real.error;
    rmSync(dir, { recursive: true, force: true });
  }
});

test("the schedule starts one feed check without inputs, and only when there are owners", async () => {
  const calls = [];
  const errors = [];
  const real = console.error;
  console.error = (...args) => errors.push(args.join(" "));
  const answer = (status) => async (url, init) => {
    calls.push([url, init.headers.authorization, JSON.parse(init.body)]);
    if (!status) throw new Error("offline");
    return new Response(null, { status });
  };
  // A binding of /tg2tm must not even be read here.
  const env = new Proxy({ LETTERBOXD_OWNER_IDS: "1001,1002", GHLEBXD_DISPATCH_TOKEN: "gh" }, {
    get(target, name) {
      assert.doesNotMatch(String(name), /TG2TM|BOT_KV|UPLOADER|LOGIN_CHAT/);
      return target[name];
    },
  });
  try {
    await startFeedPoll(env, { fetch: answer(204) });
    assert.deepEqual(calls, [[
      "https://api.github.com/repos/pretendless/LetterboxdStats/actions/workflows/letterboxd-feed.yml/dispatches",
      "Bearer gh",
      { ref: "main", inputs: {} },
    ]]);
    assert.deepEqual(errors, []);
    for (const status of [403, 0]) await startFeedPoll(env, { fetch: answer(status) });
    assert.equal(calls.length, 3); // no second try
    assert.match(errors.join("\n"), /feed check did not start 403/);
    for (const owners of ["", undefined, "nobody"]) {
      await startFeedPoll({ LETTERBOXD_OWNER_IDS: owners, GHLEBXD_DISPATCH_TOKEN: "gh" }, { fetch: answer(204) });
    }
    assert.equal(calls.length, 3);
  } finally {
    console.error = real;
  }
  const toml = readFileSync(new URL("../../worker/wrangler.toml", import.meta.url), "utf8");
  assert.match(toml, /^\[triggers\]\ncrons = \["\d+ \*\/6 \* \* \*"\]$/m);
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

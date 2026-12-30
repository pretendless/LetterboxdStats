import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { isOwner, ownerIds } from "../letterboxd_owners.mjs";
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

test("letterboxd.yml gives the Cloudflare token to the owner comparison step only", () => {
  const { head, steps } = workflowSteps("letterboxd.yml");
  const code = (body) => body.replace(/^\s*#.*$/gm, "");
  assert.doesNotMatch(code(head), /CLOUDFLARE|OWNER_IDS/);
  const holders = steps.filter(({ body }) => /CLOUDFLARE_API_TOKEN/.test(code(body)));
  assert.deepEqual(holders.map(({ name }) => name), ["Compare the export with the previous one"]);
  assert.match(holders[0].body, /^ +if: steps\.owner\.outputs\.owner == 'true'$/m);
  assert.match(holders[0].body, /^ +continue-on-error: true$/m);
  assert.match(holders[0].body, /run: node scripts\/letterboxd_history\.mjs compare\n/);
  const charts = steps.findIndex(({ body }) => body.includes("letterboxd_genres_run.mjs"));
  assert.ok(charts > steps.indexOf(holders[0]));
  assert.doesNotMatch(code(steps[charts].body), /CLOUDFLARE|OWNER_IDS|D1/);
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

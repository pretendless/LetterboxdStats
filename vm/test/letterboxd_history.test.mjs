import assert from "node:assert/strict";
import test from "node:test";
import { isOwner, ownerIds } from "../letterboxd_owners.mjs";
import { sendLibraryComparison } from "../../scripts/letterboxd_history.mjs";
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

test("comparison does nothing for anyone but an owner", async () => {
  const send = async () => assert.fail("must not send");
  for (const env of [{}, { LETTERBOXD_OWNER_IDS: "" }, { LETTERBOXD_OWNER_IDS: "1002" }]) {
    await sendLibraryComparison({ chatId: "1001", zipPath: "/nope.zip", send, env });
  }
});

test("comparison never throws: a crash or a failed send leaves the charts running", async () => {
  const sent = [];
  const env = { PATH: process.env.PATH, LETTERBOXD_OWNER_IDS: "1001" };
  await sendLibraryComparison({ chatId: "1001", zipPath: "/nope.zip", send: async (html) => sent.push(html), env });
  assert.equal(sent.length, 1);
  assert.match(sent[0], /not compared.*Charts are not affected/s);
  await sendLibraryComparison({
    chatId: "1001",
    zipPath: "/nope.zip",
    send: async () => {
      throw new Error("telegram down");
    },
    env,
  });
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

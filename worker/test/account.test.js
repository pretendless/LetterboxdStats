// /logout, and the answer to the removed /login and /export. Every id here is a placeholder.
import assert from "node:assert/strict";
import test from "node:test";
import { BOT_COMMANDS } from "../bot_profile.mjs";
import { handle } from "../src/index.js";
import { accountSessionKey, accountText } from "../src/letterboxd_account.js";
import { ownerIds } from "../../vm/letterboxd_owners.mjs";

const ANN = 1001;
const BEN = 1002;
const TRUSTED = 1003; // in LOGIN_CHAT_IDS, not an owner
const COMMANDS = ["/login", "/export", "/logout"];

/** Only what the commands may need: no dispatch token and no account secret. */
function harness(overrides = {}) {
  const store = new Map([ANN, BEN].map((id) => [`lebxd:account:session:${id}`, JSON.stringify({ v: 1, data: `sealed ${id}` })]));
  const env = {
    BOT_KV: {
      get: async (key) => store.get(key) ?? null,
      put: async (key, value) => void store.set(key, value),
      delete: async (key) => void store.delete(key),
    },
    WEBHOOK_SECRET: "webhook-secret",
    LEBXDBOT_TOKEN: "bot-token",
    LETTERBOXD_OWNER_IDS: `${ANN}, ${BEN}`,
    LOGIN_CHAT_IDS: `${TRUSTED},${ANN}`,
    ...overrides,
  };
  const h = { env, store, sent: [], deleted: [] };
  const deps = {
    sendMessage: async (_env, chatId, text) => ({ message_id: h.sent.push({ chatId: String(chatId), text }) }),
    deleteMessage: async (_env, chatId, messageId) => void h.deleted.push({ chatId: String(chatId), messageId }),
    fetch: async () => assert.fail("must not call GitHub"),
  };
  h.say = (id, text, { chat, from } = {}) =>
    handle(
      new Request("https://t2t-box.example/lebxd", {
        method: "POST",
        headers: { "X-Telegram-Bot-Api-Secret-Token": "webhook-secret" },
        body: JSON.stringify({
          message: { message_id: 7, chat: { id, type: "private", ...chat }, from: { id, ...from }, text },
        }),
      }),
      env,
      deps,
    );
  return h;
}

async function assertIgnored(h, act) {
  const before = JSON.stringify([...h.store]);
  await act();
  assert.deepEqual([h.sent, h.deleted], [[], []]);
  assert.equal(JSON.stringify([...h.store]), before);
}

test("an empty, missing or malformed allowlist lets nobody in", async () => {
  for (const value of [undefined, "", "  ", ",", "*", "all", "-1001", "0"]) {
    assert.deepEqual(ownerIds(value), []);
    const h = harness({ LETTERBOXD_OWNER_IDS: value });
    for (const cmd of COMMANDS) {
      for (const id of [ANN, TRUSTED]) await assertIgnored(h, () => h.say(id, cmd));
    }
  }
});

test("other chats get the silence any unknown command gets, LOGIN_CHAT_IDS included", async () => {
  const h = harness();
  for (const cmd of [...COMMANDS, "/login secret", "/login@lebxdbot"]) {
    for (const id of [TRUSTED, 4242]) await assertIgnored(h, () => h.say(id, cmd));
  }
});

test("an owner is accepted only in their own private chat", async () => {
  const h = harness();
  for (const cmd of COMMANDS) {
    await assertIgnored(h, () => h.say(-500, cmd, { chat: { type: "group" }, from: { id: ANN } }));
    await assertIgnored(h, () => h.say(ANN, cmd, { chat: { type: "supergroup" } }));
    await assertIgnored(h, () => h.say(ANN, cmd, { from: { id: 4242 } }));
    await assertIgnored(h, () => h.say(4242, cmd, { from: { id: ANN } }));
    await assertIgnored(h, () => h.say(ANN, cmd, { from: { id: ANN, is_bot: true } }));
  }
});

test("the public command menu does not change", () => {
  assert.deepEqual(BOT_COMMANDS.map((row) => row.command), ["start", "stop"]);
});

test("/login and /export give an owner one reply that names /charts and the ZIP", async () => {
  for (const cmd of ["/login", "/export", "/login@lebxdbot"]) {
    const h = harness();
    const before = [...h.store];
    await h.say(ANN, cmd);
    assert.deepEqual(h.sent, [{ chatId: String(ANN), text: accountText.removed }]);
    assert.deepEqual([...h.store], before);
  }
  assert.match(accountText.removed, /\/charts.*\/start.*ZIP/);
});

test("/logout deletes the sender's stored session only", async () => {
  const h = harness();
  assert.equal(accountSessionKey(ANN), "lebxd:account:session:1001"); // where /login saved it
  await h.say(ANN, "/logout");
  assert.deepEqual(h.sent, [{ chatId: String(ANN), text: accountText.loggedOut }]);
  assert.deepEqual([...h.store.keys()], [accountSessionKey(BEN)]);

  await h.say(ANN, "/logout");
  assert.equal(h.sent.at(-1).text, accountText.nothingSaved);
  assert.deepEqual([...h.store.keys()], [accountSessionKey(BEN)]);
});

test("/logout deletes even when KV still answers with an old empty read", async () => {
  const h = harness();
  h.env.BOT_KV.get = async () => null;
  await h.say(ANN, "/logout");
  assert.equal(h.store.has(accountSessionKey(ANN)), false);
});

test("a command with a password attached is deleted and never logged or stored", async (t) => {
  const logged = [];
  for (const name of ["log", "error", "warn"]) t.mock.method(console, name, (...args) => logged.push(args.join(" ")));
  for (const [cmd, text] of [["/login", accountText.removed], ["/logout", accountText.loggedOut]]) {
    const h = harness();
    await h.say(ANN, `${cmd} ann hunter2`);
    assert.deepEqual(h.deleted, [{ chatId: String(ANN), messageId: 7 }]);
    assert.deepEqual(h.sent.map((row) => row.text), [text]);
    assert.ok(!JSON.stringify([logged, h.sent, [...h.store]]).includes("hunter2"));
  }
});

test("the sign-in routes are gone", async () => {
  const { env } = harness({ LEBXD_ACCOUNT_SECRET: "account-secret-account-secret-0001" });
  for (const path of ["account/claim", "account/session", `window/${"a".repeat(43)}/`, `window/${"a".repeat(43)}/attach`]) {
    for (const method of ["GET", "POST"]) {
      const res = await handle(new Request(`https://t2t-box.example/lebxd/${path}`, { method }), env, {});
      assert.equal(res.status, 404, `${method} ${path}`);
    }
  }
});

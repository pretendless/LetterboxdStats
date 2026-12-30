// /login, /export and /logout on the Worker. Every id here is a placeholder.
import assert from "node:assert/strict";
import test from "node:test";
import { BOT_COMMANDS } from "../bot_profile.mjs";
import { handle } from "../src/index.js";
import {
  accountActiveKey,
  accountSessionKey,
  accountText,
  resultText,
} from "../../vm/letterboxd_account.js";
import { ownerIds } from "../../vm/letterboxd_owners.mjs";

const ANN = 1001;
const BEN = 1002;
const TRUSTED = 1003; // in LOGIN_CHAT_IDS, not an owner
const SECRET = "account-secret-account-secret-0001";
const BLOB_A = Buffer.from("a".repeat(90)).toString("base64");
const BLOB_B = Buffer.from("b".repeat(90)).toString("base64");
const FILE_ID = "BQACAgIAAxkBAAI1234567890abcd";

function harness(overrides = {}) {
  const store = new Map();
  const env = {
    BOT_KV: {
      get: async (key) => store.get(key) ?? null,
      put: async (key, value) => void store.set(key, value),
      delete: async (key) => void store.delete(key),
    },
    WEBHOOK_SECRET: "webhook-secret",
    LEBXDBOT_TOKEN: "bot-token",
    GHLEBXD_DISPATCH_TOKEN: "dispatch-token",
    LEBXD_ACCOUNT_SECRET: SECRET,
    LETTERBOXD_OWNER_IDS: `${ANN}, ${BEN}`,
    LOGIN_CHAT_IDS: `${TRUSTED},${ANN}`,
    ...overrides,
  };
  const h = { env, store, sent: [], documents: [], deleted: [], calls: [], clock: 1_000_000, githubStatus: 204 };
  const deps = {
    now: () => new Date(h.clock),
    sendMessage: async (_env, chatId, text, extra) => {
      h.sent.push({ chatId: String(chatId), text, extra });
      return { message_id: h.sent.length };
    },
    sendDocument: async (_env, chatId, fileId) => void h.documents.push({ chatId: String(chatId), fileId }),
    deleteMessage: async (_env, chatId, messageId) => void h.deleted.push({ chatId, messageId }),
    fetch: async (url, init = {}) => {
      h.calls.push({ url: String(url), body: init.body ? JSON.parse(init.body) : null });
      return new Response(null, { status: String(url).endsWith("/cancel") ? 202 : h.githubStatus });
    },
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
  h.api = async (action, body, secret = SECRET) => {
    const res = await handle(
      new Request(`https://t2t-box.example/lebxd/account/${action}`, {
        method: "POST",
        headers: { authorization: `Bearer ${secret}` },
        body: JSON.stringify(body),
      }),
      env,
      deps,
    );
    return { status: res.status, body: await res.json() };
  };
  h.jobId = () => h.calls.filter((call) => call.url.endsWith("/dispatches")).at(-1).body.inputs.job_id;
  h.signIn = async (id, blob) => {
    await h.say(id, "/login");
    const job = h.jobId();
    await h.api("claim", { job_id: job, run_id: "55" });
    const saved = await h.api("session", { job_id: job, session: blob });
    await h.api("finish", { job_id: job, result: "signed_in_no_zip" });
    h.clock += 1000;
    return saved;
  };
  return h;
}

async function assertIgnored(h, act) {
  const before = JSON.stringify([...h.store]);
  await act();
  assert.deepEqual([h.sent, h.calls, h.documents, h.deleted], [[], [], [], []]);
  assert.equal(JSON.stringify([...h.store]), before);
}

test("an empty, missing or malformed allowlist lets nobody in", async () => {
  for (const value of [undefined, "", "  ", ",", "*", "all", "-1001", "0"]) {
    assert.deepEqual(ownerIds(value), []);
    const h = harness({ LETTERBOXD_OWNER_IDS: value });
    for (const cmd of ["/login", "/export", "/logout"]) {
      for (const id of [ANN, TRUSTED]) await assertIgnored(h, () => h.say(id, cmd));
    }
  }
});

test("other chats get the silence any unknown command gets, LOGIN_CHAT_IDS included", async () => {
  const h = harness();
  for (const cmd of ["/login", "/export", "/logout", "/login secret", "/login@lebxdbot"]) {
    for (const id of [TRUSTED, 4242]) await assertIgnored(h, () => h.say(id, cmd));
  }
});

test("an owner is accepted only in their own private chat", async () => {
  const h = harness();
  await assertIgnored(h, () => h.say(-500, "/login", { chat: { type: "group" }, from: { id: ANN } }));
  await assertIgnored(h, () => h.say(ANN, "/login", { chat: { type: "supergroup" } }));
  await assertIgnored(h, () => h.say(ANN, "/login", { from: { id: 4242 } }));
  await assertIgnored(h, () => h.say(4242, "/login", { from: { id: ANN } }));
  await assertIgnored(h, () => h.say(ANN, "/login", { from: { id: ANN, is_bot: true } }));
});

test("the public command menu does not change", () => {
  assert.deepEqual(BOT_COMMANDS.map((row) => row.command), ["start", "stop"]);
});

test("/login dispatches a random job id and no chat id", async () => {
  const h = harness();
  await h.say(ANN, "/login");
  assert.equal(h.calls.length, 1);
  assert.match(h.calls[0].url, /letterboxd-account\.yml\/dispatches$/);
  assert.deepEqual(Object.keys(h.calls[0].body.inputs), ["job_id"]);
  assert.match(h.jobId(), /^la-[a-f0-9]{32}$/);
  assert.ok(!JSON.stringify(h.calls[0]).includes(String(ANN)));
  assert.equal(h.sent[0].text, accountText.loginStarting);

  await h.say(ANN, "/login");
  assert.equal(h.calls.length, 1);
  assert.equal(h.sent.at(-1).text, accountText.busy);
});

test("a command with a password attached is deleted and never logged or stored", async (t) => {
  const h = harness();
  const logged = [];
  for (const name of ["log", "error", "warn"]) t.mock.method(console, name, (...args) => logged.push(args.join(" ")));
  await h.say(ANN, "/login ann hunter2");
  assert.deepEqual(h.deleted, [{ chatId: ANN, messageId: 7 }]);
  assert.equal(h.sent[0].text, accountText.noArguments);
  assert.equal(h.calls.length, 0);
  assert.ok(!JSON.stringify([logged, h.sent, [...h.store]]).includes("hunter2"));
});

test("missing setup and a failed dispatch are reported and do not leave a lock", async () => {
  const missing = harness({ LEBXD_ACCOUNT_SECRET: "" });
  await missing.say(ANN, "/login");
  assert.match(missing.sent[0].text, /LEBXD_ACCOUNT_SECRET/);

  const h = harness();
  h.githubStatus = 404;
  await h.say(ANN, "/login");
  assert.equal(h.sent.at(-1).text, accountText.dispatchFailed(404));
  assert.equal(h.store.has(accountActiveKey(ANN)), false);
});

test("the job API needs the account secret", async () => {
  const h = harness();
  await h.say(ANN, "/login");
  const body = { job_id: h.jobId() };
  assert.equal((await h.api("claim", body, "wrong")).status, 401);
  assert.equal((await h.api("claim", body, "")).status, 401);
  h.env.LEBXD_ACCOUNT_SECRET = "short";
  assert.equal((await h.api("claim", body, "short")).status, 401);
  h.env.LEBXD_ACCOUNT_SECRET = SECRET;
  assert.equal((await h.api("claim", { job_id: `la-${"0".repeat(32)}` })).status, 404);
  const claimed = await h.api("claim", body);
  assert.equal(claimed.status, 200);
  assert.equal(claimed.body.id, undefined);
  assert.deepEqual(Object.keys(claimed.body).sort(), ["chat_id", "mode"]);
  assert.equal((await h.api("claim", body)).status, 409);
});

test("one owner's job cannot read or write the other owner's session", async () => {
  const h = harness();
  await h.signIn(ANN, BLOB_A);
  await h.signIn(BEN, BLOB_B);
  const annSession = h.store.get(accountSessionKey(ANN));

  await h.say(BEN, "/export");
  const job = h.jobId();
  const claim = await h.api("claim", { job_id: job, chat_id: String(ANN) });
  assert.equal(claim.body.chat_id, String(BEN));
  assert.equal(claim.body.session, BLOB_B);
  await h.api("session", { job_id: job, chat_id: String(ANN), session: BLOB_B });
  assert.equal(h.store.get(accountSessionKey(ANN)), annSession);
  h.sent.length = 0;
  await h.api("export", { job_id: job, chat_id: String(ANN), file_id: FILE_ID });
  assert.deepEqual([...new Set(h.sent.map((row) => row.chatId))], [String(BEN)]);

  h.clock += 1000;
  await h.say(BEN, "/logout");
  assert.equal(h.store.has(accountSessionKey(BEN)), false);
  assert.equal(h.store.get(accountSessionKey(ANN)), annSession);
});

test("an owner removed from the allowlist loses a running job", async () => {
  const h = harness();
  await h.say(ANN, "/login");
  const job = h.jobId();
  await h.api("claim", { job_id: job });
  h.env.LETTERBOXD_OWNER_IDS = String(BEN);
  assert.equal((await h.api("session", { job_id: job, session: BLOB_A })).status, 403);
  assert.equal(h.store.has(accountSessionKey(ANN)), false);
});

test("an exported ZIP opens the wizard for its owner and goes nowhere else", async () => {
  const h = harness();
  await h.signIn(BEN, BLOB_B);
  await h.say(BEN, "/export");
  const job = h.jobId();
  await h.api("claim", { job_id: job });
  h.sent.length = 0;
  assert.equal((await h.api("export", { job_id: job, file_id: FILE_ID })).status, 200);
  assert.deepEqual(h.documents, []);
  assert.equal(h.sent.length, 1);
  assert.equal(h.sent[0].chatId, String(BEN));
  assert.match(h.sent[0].text, /Default/);
  const wizard = JSON.parse(h.store.get(`lebxd:await:${BEN}`));
  assert.equal(wizard.fileId, FILE_ID);
  assert.equal(wizard.step, "mode");
  assert.equal(h.store.has(accountActiveKey(BEN)), false);
  assert.equal((await h.api("export", { job_id: job, file_id: FILE_ID })).status, 409);
});

test("a sign-in that also got the ZIP reports both", async () => {
  const h = harness();
  await h.say(ANN, "/login");
  const job = h.jobId();
  await h.api("claim", { job_id: job });
  await h.api("session", { job_id: job, session: BLOB_A });
  h.sent.length = 0;
  await h.api("export", { job_id: job, file_id: FILE_ID, name: "ann_films" });
  assert.equal(h.sent[0].text, resultText("signed_in", "ann_films"));
  assert.match(h.sent[1].text, /Default/);
});

test("/export without a session asks for /login and starts nothing", async () => {
  const h = harness();
  await h.say(ANN, "/export");
  assert.equal(h.sent[0].text, accountText.notSignedIn);
  assert.equal(h.calls.length, 0);
});

test("an expired session is deleted and the owner is asked to sign in; a check keeps it", async () => {
  const h = harness();
  await h.signIn(ANN, BLOB_A);
  for (const [result, kept, words] of [
    ["blocked", true, /human check/],
    ["download_failed", true, /did not download/],
    ["expired", false, /\/login/],
  ]) {
    await h.say(ANN, "/export");
    const job = h.jobId();
    await h.api("claim", { job_id: job });
    await h.api("finish", { job_id: job, result });
    assert.match(h.sent.at(-1).text, words);
    assert.equal(h.store.has(accountSessionKey(ANN)), kept, result);
    const count = h.sent.length;
    await h.api("finish", { job_id: job, result: "failed" });
    assert.equal(h.sent.length, count, "a second report is silent");
  }
});

test("/logout deletes the session, cancels the run and refuses a late save", async () => {
  const h = harness();
  await h.signIn(ANN, BLOB_A);
  await h.say(ANN, "/export");
  const job = h.jobId();
  await h.api("claim", { job_id: job, run_id: "77" });
  const stale = h.store.get(accountSessionKey(ANN));
  h.clock += 1000;
  await h.say(ANN, "/logout");
  assert.ok(h.sent.at(-1).text.includes(accountText.loggedOut));
  assert.ok(h.calls.at(-1).url.endsWith("/actions/runs/77/cancel"));
  assert.equal((await h.api("session", { job_id: job, session: BLOB_B })).status, 409);
  assert.equal(h.store.has(accountSessionKey(ANN)), false);

  // KV can serve an old copy for a while. It must not come back to life.
  h.store.set(accountSessionKey(ANN), stale);
  await h.say(ANN, "/export");
  assert.equal(h.sent.at(-1).text, accountText.notSignedIn);
  h.clock += 1000;
  assert.equal((await h.signIn(ANN, BLOB_B)).status, 200);
});

test("a save that races /logout on stale job state is refused by the logout time", async () => {
  const h = harness();
  await h.say(ANN, "/login");
  const id = h.jobId();
  await h.api("claim", { job_id: id });
  const running = h.store.get(`lebxd:account:job:${id}`);
  h.clock += 1000;
  await h.say(ANN, "/logout");
  h.store.set(`lebxd:account:job:${id}`, running);
  assert.equal((await h.api("session", { job_id: id, session: BLOB_A })).status, 409);
});

test("/stop cancels an owner's sign-in and stays the same for everyone else", async () => {
  const h = harness();
  await h.say(4242, "/stop");
  const usual = h.sent[0].text;
  h.sent.length = 0;
  await h.say(ANN, "/login");
  await h.api("claim", { job_id: h.jobId(), run_id: "88" });
  await h.say(4242, "/stop");
  assert.equal(h.sent.at(-1).text, usual);
  assert.ok(h.store.has(accountActiveKey(ANN)));
  await h.say(ANN, "/stop");
  assert.ok(h.sent.some((row) => row.text === accountText.stopped));
  assert.ok(h.calls.at(-1).url.endsWith("/actions/runs/88/cancel"));
  assert.equal(h.store.has(accountActiveKey(ANN)), false);
});

// The sign-in and export job against local fakes, with real Chrome, x11vnc and noVNC.
// Run: node --test scripts/letterboxd_account.test.mjs
// The browser tests are skipped when google-chrome, Xvfb, x11vnc or websockify is missing.
import assert from "node:assert/strict";
import test, { after, before, beforeEach } from "node:test";
import { spawn, spawnSync } from "node:child_process";
import { createServer } from "node:http";
import { mkdtempSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { setTimeout as sleep } from "node:timers/promises";
import { accountSessionKey, accountText, resultText } from "../vm/letterboxd_account.js";
import { classifyPage, leftSignIn, until } from "./letterboxd_account_browser.mjs";
import { SECRET, SESSION_KEY, fakeD1, fakeSite, fakeTelegram, realWorker } from "./letterboxd_account_fakes.mjs";
import { createGate } from "./letterboxd_account_gate.mjs";
import { runJob, safeReason, telegramApi, workerApi } from "./letterboxd_account_run.mjs";
import { main as historyStep } from "./letterboxd_history.mjs";
import { decryptSession, encryptSession, siteCookies, toCdpCookies } from "./letterboxd_account_session.mjs";

const ANN = 1001;
const BEN = 1002;
const TRUSTED = 1003;
const USERS = { ann: "p@ss_Wörd 1!#", ben: "Ben-secret~2" };

const CHROME = process.env.CHROME_BIN || "google-chrome";
const missing = [CHROME, "Xvfb", "x11vnc", "websockify"].filter((name) => spawnSync("which", [name]).status !== 0);
const browserTest = { skip: missing.length ? `missing ${missing.join(", ")}` : false, timeout: 120_000 };

test("a session opens only with its owner's id and the right key", () => {
  const cookies = [{ name: "a", value: "secret-value" }];
  const blob = encryptSession(cookies, "1001", SESSION_KEY);
  assert.deepEqual(decryptSession(blob, "1001", SESSION_KEY), cookies);
  assert.ok(!Buffer.from(blob, "base64").toString("latin1").includes("secret-value"));
  assert.throws(() => decryptSession(blob, "1002", SESSION_KEY));
  assert.throws(() => decryptSession(blob, "1001", `${SESSION_KEY}x`));
  assert.throws(() => decryptSession("", "1001", SESSION_KEY));
  assert.throws(() => encryptSession(cookies, "1001", "short"), /LEBXD_SESSION_KEY/);
});

test("only Letterboxd cookies are kept, and never a passed Cloudflare check", () => {
  const kept = siteCookies(
    [
      { name: "a", domain: ".letterboxd.com" },
      { name: "b", domain: "letterboxd.com" },
      { name: "cf_clearance", domain: ".letterboxd.com" },
      { name: "__cf_bm", domain: ".letterboxd.com" },
      { name: "c", domain: "notletterboxd.com" },
      { name: "d", domain: ".google.com" },
    ],
    "letterboxd.com",
  );
  assert.deepEqual(kept.map((c) => c.name), ["a", "b"]);
  const [wide, hostOnly] = toCdpCookies(kept, "https://letterboxd.com");
  assert.equal(wide.domain, ".letterboxd.com");
  assert.equal(hostOnly.domain, undefined);
  assert.equal(hostOnly.url, "https://letterboxd.com");
});

test("page states", () => {
  const base = { host: "letterboxd.com", path: "/settings/data/", title: "", ready: "complete", status: 200 };
  const kind = (facts) => classifyPage({ ...base, ...facts }, "letterboxd.com");
  assert.equal(kind({ exportLink: true, password: true }), "export");
  assert.equal(kind({ path: "/sign-in/" }), "sign_in");
  assert.equal(kind({ password: true }), "sign_in");
  assert.equal(kind({ status: 403, challenge: true }), "check");
  assert.equal(kind({ status: 429 }), "check");
  assert.equal(kind({ status: 503 }), "unknown");
  assert.equal(kind({ host: "example.com", exportLink: true }), "unknown");
  assert.equal(leftSignIn("https://letterboxd.com/", "https://letterboxd.com"), true);
  assert.equal(leftSignIn("https://letterboxd.com/sign-in/", "https://letterboxd.com"), false);
  assert.equal(leftSignIn("https://example.com/", "https://letterboxd.com"), false);
});

test("a failed Telegram call never repeats the URL with the bot token", async () => {
  const telegram = telegramApi({
    token: "123:SECRET",
    fetchImpl: async (url) => {
      throw new Error(`fetch failed ${url}`);
    },
  });
  await assert.rejects(telegram("sendMessage", {}), { message: "telegram sendMessage network" });
});

test("a failure reason names the Telegram code and never the error text", async () => {
  const reason = (fetchImpl) =>
    telegramApi({ token: "123:SECRET", fetchImpl })("sendMessage", {}).then(() => "none", safeReason);
  const refused = { ok: false, error_code: 400, description: "Bad Request: private detail" };
  assert.equal(await reason(async () => Response.json(refused)), "telegram sendMessage 400");
  const down = Object.assign(new Error("fetch failed"), { cause: { code: "ETIMEDOUT" } });
  assert.equal(await reason(() => Promise.reject(down)), "telegram sendMessage ETIMEDOUT");
  assert.equal(safeReason(new Error("browser closed")), "browser closed");
  assert.equal(safeReason(new Error("Cannot open https://example.invalid/#token")), "other");
});

test("the gate opens once, for one browser, and expires", async () => {
  const screen = createServer((req, res) => res.end(`screen ${req.url} cookie=${req.headers.cookie || "none"}`));
  await new Promise((done) => screen.listen(0, "127.0.0.1", done));
  let clock = 0;
  const make = async (start = true) => {
    const gate = createGate({ upstreamPort: screen.address().port, openMs: 1000, now: () => clock });
    if (start) gate.start();
    const origin = `http://127.0.0.1:${await gate.listen()}`;
    const open = (token, headers = { origin }) =>
      fetch(`${origin}/open`, { method: "POST", headers, body: JSON.stringify({ token }) });
    return { gate, origin, open };
  };

  const { gate, origin, open } = await make();
  assert.match(gate.token, /^[A-Za-z0-9_-]{43}$/);
  const landing = await fetch(origin);
  const landingHtml = await landing.text();
  assert.ok(!landingHtml.includes(gate.token));
  assert.match(landingHtml, /fetch\("\/open"/);
  assert.match(landingHtml, /path=websockify/);
  assert.equal(landing.headers.get("referrer-policy"), "no-referrer");
  assert.equal((await fetch(`${origin}/vnc.html`)).status, 404);
  assert.equal((await open("guess")).status, 410);
  assert.equal((await open(gate.token, { origin: "https://evil.example" })).status, 403);
  const first = await open(gate.token);
  assert.equal(first.status, 200);
  const cookie = first.headers.get("set-cookie");
  assert.match(cookie, /^__Host-lebxd=.+; Path=\/; Secure; HttpOnly; SameSite=Strict$/);
  assert.equal((await open(gate.token)).status, 410);
  const headers = { cookie: cookie.split(";")[0] };
  assert.equal(await (await fetch(`${origin}/vnc.html`, { headers })).text(), "screen /vnc.html cookie=none");
  assert.equal((await fetch(`${origin}/core/%2e%2e/secret`, { headers })).status, 404);
  assert.equal((await fetch(`${origin}/vnc.html`, { headers: { cookie: "__Host-lebxd=x" } })).status, 404);
  gate.close();
  await assert.rejects(fetch(origin));

  const waiting = await make(false);
  clock = 5000;
  assert.equal((await waiting.open(waiting.gate.token)).status, 410, "closed until the link is sent");
  assert.equal(await (await fetch(`${waiting.origin}/up`)).text(), waiting.gate.probe.body);
  assert.notEqual(waiting.gate.probe.body, waiting.gate.token);
  waiting.gate.start();
  assert.equal(waiting.gate.expired(), false, "the wait does not use up the link's time");
  assert.equal((await waiting.open(waiting.gate.token)).status, 200);
  waiting.gate.close();
  clock = 0;

  const late = await make();
  clock = 1000;
  assert.equal(late.gate.expired(), true);
  assert.equal((await late.open(late.gate.token)).status, 410);
  late.gate.close();
  screen.close();
});

test("a prefixed gate keeps the one-time paths under the public window", async () => {
  const screen = createServer((req, res) => res.end("screen"));
  await new Promise((done) => screen.listen(0, "127.0.0.1", done));
  const base = "/lebxd/window/abcdefghijklmnopqrstuvwxyz0123456789ABCDE";
  const gate = createGate({ upstreamPort: screen.address().port, openMs: 1000, publicBase: base });
  gate.start();
  const origin = `http://127.0.0.1:${await gate.listen()}`;
  const html = await (await fetch(origin)).text();
  assert.match(html, new RegExp(`fetch\\("${base}/open"`));
  assert.match(html, new RegExp(`${base}/vnc.html`));
  assert.match(html, new RegExp(`path=${base.slice(1)}/websockify`));
  assert.ok(!html.includes(gate.token));
  gate.close();
  screen.close();
});

test("the job's command line claims once, prints no chat id and reports a failure", async () => {
  const chat = await fakeTelegram();
  const web = await realWorker({ owners: [ANN], loginChats: [TRUSTED], tg: chat });
  await web.say(ANN, "/login");
  const dir = mkdtempSync(join(tmpdir(), "lebxd-job-test-"));
  const output = join(dir, "output");
  const run = (command) =>
    new Promise((done) => {
      const child = spawn(process.execPath, [join(import.meta.dirname, "letterboxd_account_run.mjs"), command], {
        env: {
          PATH: process.env.PATH, RUNNER_TEMP: dir, GITHUB_OUTPUT: output, GITHUB_RUN_ID: "9",
          JOB_ID: web.jobs[0], LEBXD_WORKER_URL: web.url, LEBXD_ACCOUNT_SECRET: SECRET,
        },
      });
      let log = "";
      for (const stream of [child.stdout, child.stderr]) stream.on("data", (chunk) => (log += chunk));
      child.on("close", (code) => done({ code, log }));
    });
  try {
    const first = await run("claim");
    // GitHub hides the value of an add-mask line and then masks it everywhere else.
    assert.equal(first.log.replace(`::add-mask::${ANN}\n`, ""), "mode: login\n");
    assert.equal(statSync(join(dir, "lebxd-job.json")).mode & 0o777, 0o600);
    assert.deepEqual(await run("claim"), { code: 0, log: "mode: none\n" });
    assert.equal(readFileSync(output, "utf8"), "mode=login\nmode=none\n");
    assert.deepEqual(await run("run"), { code: 1, log: "missing LEBXD_SESSION_KEY\n" });
    assert.deepEqual(await run("report-failure"), { code: 0, log: "" });
    assert.equal(chat.texts(ANN).at(-1), resultText("failed"));
  } finally {
    rmSync(dir, { recursive: true });
    web.close();
    chat.close();
  }
});

/** The owner's side: open the one-time link, then type through the noVNC WebSocket (RFB). */
async function ownerWindow(link) {
  const { origin, hash } = new URL(link);
  const res = await fetch(`${origin}/open`, {
    method: "POST",
    headers: { origin },
    body: JSON.stringify({ token: hash.slice(1) }),
  });
  if (!res.ok) return null;
  const socket = new WebSocket(`${origin.replace("http", "ws")}/websockify`, {
    headers: { cookie: res.headers.get("set-cookie").split(";")[0], origin },
  });
  socket.binaryType = "arraybuffer";
  const steps = [
    () => socket.send(Buffer.from("RFB 003.008\n")),
    () => socket.send(Uint8Array.of(1)), // security: none, the gate already checked
    () => socket.send(Uint8Array.of(1)), // shared
  ];
  await new Promise((ready, fail) => {
    socket.onerror = () => fail(new Error("window"));
    socket.onmessage = () => (steps.length ? steps.shift()() : ready());
  });
  const key = async (code) => {
    for (const down of [1, 0]) {
      const event = Buffer.alloc(8);
      event.writeUInt8(4, 0);
      event.writeUInt8(down, 1);
      event.writeUInt32BE(code, 4);
      socket.send(event);
      await sleep(12);
    }
  };
  return {
    key,
    enter: () => key(0xff0d),
    tab: () => key(0xff09),
    type: async (text) => {
      for (const char of text) await key(char.codePointAt(0));
    },
    close: () => socket.close(),
  };
}

let site, tg, worker;
before(async () => {
  if (missing.length) return;
  site = await fakeSite({ users: USERS });
});
after(() => site && site.close());
beforeEach(async () => {
  if (missing.length) return;
  if (tg) tg.close();
  if (worker) worker.close();
  Object.assign(site, { visits: [], check: false, download: "ok", confirm: false, moreDiary: "" });
  site.sessions.clear();
  tg = await fakeTelegram();
  worker = await realWorker({ owners: [ANN, BEN], loginChats: [TRUSTED, ANN], tg });
});
after(() => {
  if (tg) tg.close();
  if (worker) worker.close();
});

const TIMES = { openMs: 20_000, windowMs: 60_000, pageMs: 4000, downloadMs: 10_000, pollMs: 200 };

/** What the workflow does for the newest dispatched job. */
async function actions({ times = {}, signal, tunnel = async (port) => ({ url: `http://127.0.0.1:${port}`, close() {} }) } = {}) {
  const jobId = worker.jobs.at(-1);
  const api = workerApi({ base: worker.url, secret: SECRET, jobId });
  const claim = await api("claim", { run_id: "123" });
  assert.equal(claim.status, 200);
  return runJob({
    job: claim.body,
    jobId,
    key: SESSION_KEY,
    worker: api,
    telegram: telegramApi({ token: "bot-token", base: tg.url }),
    site: site.url,
    chrome: CHROME,
    tunnel,
    times: { ...TIMES, ...times },
    signal,
  });
}

const linkFor = (chatId) =>
  until(() => {
    const text = tg.texts(chatId).find((row) => row.includes("/#"));
    return text && text.match(/http\S+\/#\S+/)[0];
  }, 40_000);

async function signIn(chatId, user, options) {
  site.ready = false;
  await worker.say(chatId, "/login");
  const done = actions(options);
  const link = await linkFor(chatId);
  const win = await ownerWindow(link);
  const focused = async () => {
    assert.ok(await until(() => site.ready, 15_000, 50), "the remote page never took the keyboard");
    site.ready = false;
  };
  await focused();
  if (site.check) {
    await win.enter();
    await focused();
  }
  await win.type(user);
  await win.tab();
  await win.type(USERS[user]);
  await win.enter();
  const result = await done;
  win.close();
  return { result, link };
}

const exportFor = async (chatId, options) => {
  await worker.say(chatId, "/export");
  return actions(options);
};

function assertPrivate(owner) {
  const chats = new Set(tg.calls.map((row) => row.chatId));
  assert.deepEqual([...chats], [String(owner)], "everything went to the owner's chat");
}

test("sign-in by hand, ZIP in the same window, then an unattended export", browserTest, async () => {
  const leftovers = () => readdirSync(tmpdir()).filter((name) => /^lebxd-(?!zip|job)/.test(name));
  const before = leftovers();
  const { result, link } = await signIn(ANN, "ann");
  assert.equal(result, "handed_over");
  assert.ok(tg.texts(ANN).includes(resultText("signed_in", "ann")));
  const sent = tg.calls.filter((row) => row.method === "sendDocument");
  assert.equal(sent.length, 1);
  assert.equal(JSON.parse(worker.store.get(`lebxd:await:${ANN}`)).fileId, sent[0].file_id);
  assertPrivate(ANN);

  const linkMessage = tg.calls.find((row) => row.text && row.text.includes(link));
  assert.equal(linkMessage.protect_content, true);
  assert.ok(tg.calls.some((row) => row.method === "deleteMessage" && row.deleted === linkMessage.message_id));
  assert.equal(await ownerWindow(link).catch(() => null), null, "the link is dead");

  const stored = [...worker.store.values()].join("\n");
  for (const secret of [USERS.ann, ...site.sessions.keys()]) assert.ok(!stored.includes(secret));
  const cookies = decryptSession(JSON.parse(worker.store.get(accountSessionKey(ANN))).data, String(ANN), SESSION_KEY);
  assert.deepEqual(cookies.map((c) => c.name).sort(), ["letterboxd.signed.in.as", "letterboxd.user.CURRENT"]);

  site.visits.length = 0;
  assert.equal(await exportFor(ANN), "handed_over");
  assert.deepEqual(site.visits, ["GET /settings/data/", "GET /data/export/"]);
  assert.equal(tg.zips.size, 2);
  assertPrivate(ANN);
  assert.deepEqual(leftovers(), before, "no files left behind");
});

/** The comparison steps of letterboxd.yml or library-history.yml for a dispatched run. */
async function historyJob({ workflow, inputs }, d1) {
  const dir = mkdtempSync(join(tmpdir(), "lebxd-job-history-"));
  const env = {
    PATH: process.env.PATH, LEBXDBOT_TOKEN: "bot-token", LETTERBOXD_OWNER_IDS: worker.env.LETTERBOXD_OWNER_IDS,
    GITHUB_EVENT_PATH: join(dir, "event.json"), GITHUB_OUTPUT: join(dir, "output"),
    LETTERBOXD_D1_API: d1.url, CLOUDFLARE_API_TOKEN: "t", CLOUDFLARE_ACCOUNT_ID: "a", LETTERBOXD_D1_DATABASE_ID: "d",
  };
  writeFileSync(env.GITHUB_EVENT_PATH, JSON.stringify({ inputs }));
  writeFileSync(env.GITHUB_OUTPUT, "");
  const real = globalThis.fetch;
  globalThis.fetch = async (url, init) => {
    const { pathname, hostname } = new URL(url);
    assert.equal(hostname, "api.telegram.org");
    if (pathname.startsWith("/file/")) return new Response(tg.zips.get(pathname.split("/").pop()));
    const body = JSON.parse(init.body);
    if (pathname.endsWith("/getFile")) return Response.json({ ok: true, result: { file_path: body.file_id } });
    return Response.json({ ok: true, result: tg.receive(pathname.split("/").pop(), body) });
  };
  try {
    if (workflow === "library-history.yml") return await historyStep(inputs.action, env);
    await historyStep("is-owner", env);
    assert.equal(readFileSync(env.GITHUB_OUTPUT, "utf8"), "owner=true\n");
    return await historyStep("compare", env);
  } finally {
    globalThis.fetch = real;
    rmSync(dir, { recursive: true, force: true });
  }
}

test("automatic exports are compared, and /login, /export, /logout and /forget do not disturb each other", browserTest, async () => {
  const d1 = await fakeD1();
  try {
    const chart = async () => {
      await worker.say(ANN, "default");
      const run = worker.dispatched.at(-1);
      assert.equal(run.workflow, "letterboxd.yml");
      assert.equal(run.inputs.chat_id, String(ANN));
      assert.equal(run.inputs.file_id, tg.calls.filter((row) => row.method === "sendDocument").at(-1).file_id);
      assert.equal(await historyJob(run, d1), true);
      return tg.texts(ANN).at(-1);
    };
    const forget = async () => {
      await worker.say(ANN, "/forget yes");
      const run = worker.dispatched.at(-1);
      assert.deepEqual(run, { workflow: "library-history.yml", inputs: { action: "forget", chat_id: String(ANN) } });
      assert.equal(await historyJob(run, d1), true);
      return tg.texts(ANN).at(-1);
    };

    assert.equal((await signIn(ANN, "ann")).result, "handed_over");
    assert.match(await chart(), /First export saved as the baseline/);

    site.moreDiary = "2026-01-05,Brand New Film,2020,https://example.invalid/2,5,,,2026-01-04\n";
    assert.equal(await exportFor(ANN), "handed_over");
    assert.match(await chart(), /Brand New Film/);

    assert.match(await forget(), /history was deleted/);
    assert.ok(worker.store.has(accountSessionKey(ANN)), "/forget keeps the sign-in");
    assert.equal(await exportFor(ANN), "handed_over");
    assert.match(await chart(), /First export saved as the baseline/);

    await worker.say(ANN, "/logout");
    assert.equal(worker.store.has(accountSessionKey(ANN)), false);
    assert.match(await forget(), /history was deleted/, "/logout keeps the history");
    assertPrivate(ANN);
  } finally {
    d1.close();
  }
});

test("each owner's export uses that owner's account", browserTest, async () => {
  await signIn(ANN, "ann");
  await signIn(BEN, "ben");
  tg.calls.length = 0;
  tg.zips.clear();
  assert.equal(await exportFor(BEN), "handed_over");
  assertPrivate(BEN);
  const [zip] = tg.zips.values();
  const out = spawnSync("python3", ["-c", "import sys,io,zipfile;print(zipfile.ZipFile(io.BytesIO(sys.stdin.buffer.read())).read('diary.csv').decode())"], { input: zip });
  assert.match(String(out.stdout), /Film of ben/);

  // Even a blob moved onto the wrong owner's key does not open.
  worker.store.set(accountSessionKey(BEN), worker.store.get(accountSessionKey(ANN)));
  tg.calls.length = 0;
  assert.equal(await exportFor(BEN), "unreadable");
  assert.equal(tg.calls.filter((row) => row.method === "sendDocument").length, 0);
  assert.equal(worker.store.has(accountSessionKey(BEN)), false);
});

test("expired session, human check, failed download, missing diary", browserTest, async () => {
  await signIn(ANN, "ann");
  const fails = async (setup, result) => {
    Object.assign(site, { check: false, download: "ok" }, setup);
    tg.calls.length = 0;
    assert.equal(await exportFor(ANN, { times: { downloadMs: 4000 } }), result);
    assert.equal(tg.texts(ANN).at(-1), resultText(result));
    assert.equal(tg.calls.filter((row) => row.method === "sendDocument").length, 0);
  };
  site.visits.length = 0;
  await fails({ check: true }, "blocked");
  assert.deepEqual(site.visits, ["GET /settings/data/"], "one visit, no retry");
  await fails({ download: "error" }, "download_failed");
  await fails({ download: "hang" }, "download_failed");
  await fails({ download: "no_diary" }, "no_diary");
  assert.ok(worker.store.has(accountSessionKey(ANN)));

  site.sessions.clear();
  await fails({}, "expired");
  assert.equal(worker.store.has(accountSessionKey(ANN)), false);
  tg.calls.length = 0;
  await worker.say(ANN, "/export");
  assert.equal(tg.texts(ANN)[0], accountText.notSignedIn);
});

test("a check in the sign-in window is left to the owner, and a confirm dialog works", browserTest, async () => {
  Object.assign(site, { check: true, confirm: true });
  assert.equal((await signIn(ANN, "ann")).result, "handed_over");
  const cookies = decryptSession(JSON.parse(worker.store.get(accountSessionKey(ANN))).data, String(ANN), SESSION_KEY);
  assert.ok(!cookies.some((c) => c.name === "cf_clearance"));
});

test("a sign-in whose download fails keeps the session and says so", browserTest, async () => {
  site.download = "error";
  assert.equal((await signIn(ANN, "ann", { times: { downloadMs: 3000 } })).result, "signed_in_no_zip");
  assert.equal(tg.texts(ANN).at(-1), resultText("signed_in_no_zip", "ann"));
  assert.ok(worker.store.has(accountSessionKey(ANN)));
});

test("an unopened link and an unfinished sign-in save nothing", browserTest, async () => {
  await worker.say(ANN, "/login");
  assert.equal(await actions({ times: { openMs: 500 } }), "link_unused");
  await worker.say(ANN, "/login");
  const done = actions({ times: { windowMs: 4000 } });
  tg.calls.length = 0;
  const win = await ownerWindow(await linkFor(ANN));
  await win.type("ann");
  assert.equal(await done, "login_timeout");
  assert.equal(worker.store.has(accountSessionKey(ANN)), false);
});

test("claim omits the job id, and the relay still receives the workflow job id", browserTest, async () => {
  await worker.say(ANN, "/login");
  const jobId = worker.jobs.at(-1);
  const api = workerApi({ base: worker.url, secret: SECRET, jobId });
  const claim = await api("claim", { run_id: "123" });
  assert.equal(claim.status, 200);
  assert.equal(claim.body.id, undefined);
  assert.deepEqual(Object.keys(claim.body).sort(), ["chat_id", "mode"]);

  let seen;
  const tunnel = async (port, _dir, options) => {
    seen = options.jobId;
    return { url: `http://127.0.0.1:${port}`, close() {} };
  };
  const done = runJob({
    job: claim.body,
    jobId,
    key: SESSION_KEY,
    worker: api,
    telegram: telegramApi({ token: "bot-token", base: tg.url }),
    site: site.url,
    chrome: CHROME,
    tunnel,
    times: { ...TIMES, openMs: 500 },
  });
  assert.equal(await done, "link_unused");
  assert.equal(seen, jobId);
});

test("a failed job logs the stage that threw, and no private text", browserTest, async (t) => {
  const run = async (telegram, tunnel = async (port) => ({ url: `http://127.0.0.1:${port}`, close() {} })) => {
    await worker.say(ANN, "/login");
    const jobId = worker.jobs.at(-1);
    const api = workerApi({ base: worker.url, secret: SECRET, jobId });
    const claim = await api("claim", { run_id: "123" });
    const lines = [];
    const log = t.mock.method(console, "log", (line) => lines.push(line));
    try {
      const result = await runJob({
        job: claim.body, jobId, key: SESSION_KEY, worker: api, telegram, site: site.url, chrome: CHROME, tunnel, times: TIMES,
      });
      return { result, lines };
    } finally {
      log.mock.restore();
    }
  };
  const real = telegramApi({ token: "bot-token", base: tg.url });

  const refused = telegramApi({ token: "bot-token", fetchImpl: async () => Response.json({ ok: false, error_code: 403 }) });
  assert.deepEqual(await run(refused), { result: "failed", lines: ["failed at: link (telegram sendMessage 403)"] });
  assert.equal(tg.texts(ANN).at(-1), resultText("failed"));

  // Chrome dies just after the link goes out.
  const killChrome = async (method, params) => {
    const sent = await real(method, params);
    if (method === "sendMessage") {
      spawnSync("pkill", ["-9", "-f", "user-data-dir=.*/lebxd-"]);
      await sleep(500);
    }
    return sent;
  };
  assert.deepEqual(await run(killChrome), { result: "failed", lines: ["link: sent", "failed at: sign-in (browser closed)"] });
});

test("no link is sent for a window nobody can reach, and the owner is told", browserTest, async () => {
  const noLink = () => assert.ok(!tg.calls.some((row) => row.text && row.text.includes("/#")));
  await worker.say(ANN, "/login");
  const tunnel = async () => {
    throw new Error("tunnel");
  };
  assert.equal(await actions({ tunnel }), "tunnel_failed");
  assert.deepEqual(tg.texts(ANN), [accountText.loginStarting, resultText("tunnel_failed")]);
  noLink();

  // The lock is free again. A window with no screen behind it gets no link either.
  const bin = mkdtempSync(join(tmpdir(), "no-screen-"));
  writeFileSync(join(bin, "x11vnc"), "#!/bin/sh\nexit 1\n", { mode: 0o755 });
  const path = process.env.PATH;
  process.env.PATH = `${bin}:${path}`;
  try {
    await worker.say(ANN, "/login");
    assert.equal(worker.jobs.length, 2);
    assert.equal(await actions(), "tunnel_failed");
  } finally {
    process.env.PATH = path;
    rmSync(bin, { recursive: true });
  }
  noLink();

  // A stop that lands just as the address starts working sends nothing.
  await worker.say(ANN, "/login");
  const stop = new AbortController();
  const late = async (port) => {
    stop.abort();
    await sleep(50);
    return { url: `http://127.0.0.1:${port}`, close() {} };
  };
  assert.equal(await actions({ tunnel: late, signal: stop.signal }), "stopped");
  await sleep(500);
  noLink();
  assertPrivate(ANN);
});

test("/logout during a sign-in closes the window and saves nothing", browserTest, async () => {
  const stop = new AbortController();
  await worker.say(ANN, "/login");
  const done = actions({ signal: stop.signal });
  const link = await linkFor(ANN);
  const linkId = tg.calls.find((row) => row.text && row.text.includes(link)).message_id;
  await worker.say(ANN, "/logout");
  stop.abort(); // GitHub cancels the run
  assert.equal(await done, "stopped");
  assert.ok(tg.calls.some((row) => row.method === "deleteMessage" && row.deleted === linkId));
  assert.equal(await ownerWindow(link).catch(() => null), null);
  assert.equal(worker.store.has(accountSessionKey(ANN)), false);
});

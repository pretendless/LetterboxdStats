// Mini App shell. Every token, id, and name here is invented.
import assert from "node:assert/strict";
import { createHmac } from "node:crypto";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";
import { handle } from "../src/index.js";
import { validateInitData } from "../src/mini_app.js";
import { progressFromSteps } from "../src/mini_app_progress.js";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");
const TOKEN = "invented-bot-token";
const NOW_MS = Date.parse("2026-06-15T12:00:00Z");
const AUTH_DATE = Math.floor(NOW_MS / 1000) - 60;

function memoryKv() {
  const store = new Map();
  return {
    store,
    async get(key, type) {
      if (!store.has(key)) return null;
      const value = store.get(key);
      if (type === "arrayBuffer") {
        if (value instanceof ArrayBuffer) return value;
        if (ArrayBuffer.isView(value)) return value.buffer.slice(value.byteOffset, value.byteOffset + value.byteLength);
        return new TextEncoder().encode(String(value)).buffer;
      }
      if (value instanceof ArrayBuffer) return new TextDecoder().decode(value);
      if (ArrayBuffer.isView(value)) return new TextDecoder().decode(value);
      return value;
    },
    async put(key, value) {
      store.set(key, value);
    },
    async delete(key) {
      store.delete(key);
    },
    async list({ prefix } = {}) {
      const keys = [...store.keys()]
        .filter((name) => !prefix || String(name).startsWith(prefix))
        .map((name) => ({ name }));
      return { keys, list_complete: true };
    },
  };
}

function envWith(extra = {}) {
  return {
    BOT_KV: memoryKv(),
    WEBHOOK_SECRET: "webhook-secret",
    LEBXDBOT_TOKEN: TOKEN,
    GHLEBXD_DISPATCH_TOKEN: "dispatch-token",
    TG2TM_TOKEN: "tg2tm-token",
    GHTG2TM_DISPATCH_TOKEN: "tg2tm-dispatch",
    ...extra,
  };
}

function signInitData(fields, token = TOKEN) {
  const dataCheckString = Object.keys(fields)
    .sort()
    .map((key) => `${key}=${fields[key]}`)
    .join("\n");
  const secret = createHmac("sha256", "WebAppData").update(token).digest();
  const hash = createHmac("sha256", secret).update(dataCheckString).digest("hex");
  return new URLSearchParams({ ...fields, hash }).toString();
}

function inventedFields(overrides = {}) {
  return {
    auth_date: String(AUTH_DATE),
    query_id: "AAInventedQuery",
    user: JSON.stringify({ id: 424242, first_name: "Ada", username: "ada_invented" }),
    ...overrides,
  };
}

function sessionRequest(initData) {
  return new Request("https://t2t-box.example/lebxd/app/session", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ initData }),
  });
}

function publicFile(name) {
  return readFileSync(join(ROOT, "public", "app", name), "utf8");
}

function loveFile(name) {
  return readFileSync(join(ROOT, "public", "love", name), "utf8");
}

test("valid invented initData is accepted and a tampered hash is rejected", async () => {
  const initData = signInitData(inventedFields());
  const verified = await validateInitData(initData, TOKEN, NOW_MS);
  assert.equal(verified.userId, 424242);

  const tampered = initData.replace(/hash=[0-9a-f]+/, `hash=${"ab".repeat(32)}`);
  assert.equal(await validateInitData(tampered, TOKEN, NOW_MS), null);
  assert.equal(await validateInitData(initData, "other-invented-token", NOW_MS), null);
});

test("initData older than one day is rejected", async () => {
  const stale = signInitData(inventedFields({ auth_date: String(AUTH_DATE - 86400 - 5) }));
  assert.equal(await validateInitData(stale, TOKEN, NOW_MS), null);
});

test("group chat initData is rejected", async () => {
  const group = signInitData(inventedFields({ chat_type: "group" }));
  assert.equal(await validateInitData(group, TOKEN, NOW_MS), null);
  const priv = signInitData(inventedFields({ chat_type: "private" }));
  assert.equal((await validateInitData(priv, TOKEN, NOW_MS)).userId, 424242);
});

test("session endpoint accepts invented initData and ignores initDataUnsafe", async () => {
  const env = envWith();
  const ok = await handle(sessionRequest(signInitData(inventedFields())), env, { now: () => NOW_MS });
  assert.equal(ok.status, 200);
  assert.deepEqual(await ok.json(), { ok: true });

  const unsafe = await handle(
    new Request("https://t2t-box.example/lebxd/app/session", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        initDataUnsafe: { user: { id: 424242, first_name: "Ada" } },
      }),
    }),
    env,
    { now: () => NOW_MS },
  );
  assert.equal(unsafe.status, 401);
  const denied = await unsafe.json();
  assert.equal(denied.ok, false);
  assert.match(denied.error, /Could not verify this Telegram session/);
});

test("session endpoint does not need the webhook secret and leaves POST /lebxd alone", async () => {
  const env = envWith();
  const session = await handle(sessionRequest(signInitData(inventedFields())), env, { now: () => NOW_MS });
  assert.equal(session.status, 200);

  const webhook = await handle(
    new Request("https://t2t-box.example/lebxd", { method: "POST", body: "{}" }),
    env,
    {},
  );
  assert.equal(webhook.status, 401);
});

test("GET /app is served from the assets binding", async () => {
  const html = publicFile("index.html");
  const env = envWith({
    ASSETS: {
      async fetch(request) {
        const url = new URL(request.url);
        if (url.pathname === "/app" || url.pathname === "/app/" || url.pathname === "/app/index.html") {
          return new Response(html, { headers: { "content-type": "text/html; charset=utf-8" } });
        }
        return new Response("missing", { status: 404 });
      },
    },
  });
  const page = await handle(new Request("https://t2t-box.example/app"), env, {});
  assert.equal(page.status, 200);
  assert.match(await page.text(), /Letterboxd Stats/);
});

test("static shell is English, with the emblem, a stats button, and a settings gear", () => {
  const html = publicFile("index.html");
  const css = publicFile("styles.css");
  const js = publicFile("app.js");
  const wrangler = readFileSync(join(ROOT, "wrangler.toml"), "utf8");
  const font = readFileSync(join(ROOT, "public", "app", "fonts", "archivo-black-stats.woff"));
  const circles = readFileSync(join(ROOT, "public", "app", "letterboxd-circles.png"));
  const word = readFileSync(join(ROOT, "public", "app", "letterboxd-word.png"));
  const photo = readFileSync(join(ROOT, "public", "app", "truffaut-bg.jpg"));

  assert.match(html, /lang="en"/);
  assert.match(html, /alt="Letterboxd"/);
  assert.match(html, /\/app\/letterboxd-circles\.png/);
  assert.match(html, /\/app\/letterboxd-word\.png/);
  assert.doesNotMatch(html, /letterboxd-lockup\.svg/);
  assert.match(html, /\/app\/truffaut-bg\.jpg/);
  assert.match(html, /class="hero-photo"/);
  assert.doesNotMatch(html, /hero-pink|pink-filter/);
  assert.match(html, /Scroll down for charts\./);
  assert.doesNotMatch(html, /Scroll down for the charts\./);
  assert.doesNotMatch(html, /Choose your Letterboxd export ZIP\./);
  assert.match(html, /id="charts"/);
  assert.match(html, /class="charts-panel"/);
  assert.doesNotMatch(html, /love-heart|heart\.gif|class="heart"/);
  assert.match(html, /class="stats-word">STATS</);
  assert.match(html, /id="build"/);
  assert.match(html, /aria-label="Stats"/);
  assert.match(html, /id="settings"/);
  assert.match(html, /aria-label="Settings"/);
  assert.equal(circles[0], 0x89);
  assert.equal(circles[1], 0x50);
  assert.equal(word[0], 0x89);
  assert.equal(word[1], 0x50);
  assert.ok(circles.length > 1000);
  assert.ok(word.length > 1000);
  assert.doesNotMatch(html, /Letterboxd Stats<\/h1>/);
  assert.doesNotMatch(html, /emblem-button/);
  assert.doesNotMatch(html, />Stats</);
  assert.match(html, /telegram-web-app\.js/);
  assert.doesNotMatch(html, /initDataUnsafe/);
  assert.match(js, /window\.Telegram/);
  assert.match(js, /tg\.initData/);
  assert.doesNotMatch(js, /initDataUnsafe/);
  assert.match(js, /\/lebxd\/app\/session/);
  assert.match(js, /\/lebxd\/app\/start/);
  assert.match(js, /\/lebxd\/app\/zip/);
  assert.match(js, /\/lebxd\/app\/state/);
  assert.match(js, /chartEntries/);
  assert.match(js, /scrollIntoView/);
  assert.match(js, /IntersectionObserver/);
  assert.match(js, /video\.play/);
  assert.match(js, /still chart is shown/);
  assert.match(css, /\.charts figure \{[\s\S]*background: #000000/);
  assert.match(css, /\.charts figure:empty \{[\s\S]*min-height: 280px/);
  assert.doesNotMatch(css, /\.charts figure \{[^}]*min-height:\s*280px/);
  assert.doesNotMatch(css, /content-visibility:\s*auto/);
  assert.match(js, /figure\.dataset\.loading = "0"/);
  assert.match(css, /\.charts img,\s*\.charts video \{[\s\S]*background: #000000/);
  assert.match(css, /margin: 0 calc\(-16px - var\(--safe-right\)\) 16px calc\(-16px - var\(--safe-left\)\)/);
  assert.match(html, /id="charts-note"/);
  assert.match(js, /\/lebxd\/app\/prefs/);
  assert.match(js, /tg\.initData/);
  assert.match(html, /id="settings-panel"/);
  assert.match(html, /id="settings-back"/);
  assert.match(js, /Rewatches in averages/);
  assert.match(js, /Top review/);
  assert.match(js, /No diary date/);
  assert.match(js, /NoRSS/);
  assert.match(js, /openSettingsList/);
  assert.match(css, /\.settings-row/);
  assert.match(html, /Export Your Data/);
  assert.match(html, /id="zip"/);
  assert.match(html, /id="zip-bar"/);
  assert.doesNotMatch(html, /id="zip-prompt"[^>]*hidden/);
  assert.ok(html.indexOf("Scroll down for charts.") < html.indexOf("Choose ZIP"));
  assert.ok(html.indexOf("Choose ZIP") < html.indexOf("Export Your Data"));
  assert.ok(html.indexOf("Export Your Data") < html.indexOf('id="charts-panel"'));
  assert.match(html, /class="start"/);
  assert.match(html, /id="start"/);
  assert.ok(html.indexOf('id="start"') < html.indexOf('class="hero"'));
  assert.ok(html.indexOf('id="charts-panel"') < html.indexOf('id="charts"'));
  assert.match(css, /\.start \{[\s\S]*min-height: calc\(var\(--tg-viewport-stable-height, 100dvh\) - var\(--safe-top\)\)/);
  assert.doesNotMatch(css, /\.start \{[\s\S]*min-height:[^;]*--safe-bottom/);
  assert.doesNotMatch(css, /space-evenly/);
  assert.match(css, /\.zip-bar \{[\s\S]*padding: 16px[\s\S]*0 calc/);
  assert.match(css, /\.zip-prompt p \{[\s\S]*margin: 0 0 8px/);
  assert.match(css, /\.zip-hint \{[\s\S]*margin: 8px 0 0/);
  assert.match(css, /\.charts-panel \{[\s\S]*padding: 8px/);
  assert.doesNotMatch(css, /\.charts-caption/);
  assert.match(js, /Choose your Letterboxd export ZIP\./);
  assert.ok(html.indexOf('id="build"') < html.indexOf('id="zip-bar"'));
  assert.ok(html.indexOf('id="zip-bar"') < html.indexOf('id="charts-panel"'));
  assert.doesNotMatch(js, /showZipPrompt/);
  assert.match(js, /beginGeneration\(payload\.jobId\)/);
  assert.match(html, /id="confirm"/);
  assert.match(html, /Start a new build\?/);
  assert.match(html, /This starts a new chart build and replaces the charts on screen\./);
  assert.match(html, /id="confirm-cancel"/);
  assert.match(html, />Cancel</);
  assert.match(html, /id="confirm-ok"/);
  assert.match(js, /requestStartCharts/);
  assert.match(js, /requestUploadZip/);
  assert.match(js, /This replaces the saved ZIP and starts a new chart build\./);
  assert.match(js, /await restoreCharts\(\)/);
  assert.doesNotMatch(js, /buildButton\.addEventListener\("click", \(\) => \{\s*startCharts\(\);/);
  assert.match(css, /\.confirm-card/);
  assert.match(html, /id="progress"/);
  assert.match(html, /role="progressbar"/);
  assert.match(html, /id="progress-step"/);
  assert.match(js, /showProgress/);
  assert.match(js, /payload\.progress/);
  assert.match(js, /visibilitychange/);
  assert.match(js, /pageshow/);
  assert.match(js, /waitForNextPoll/);
  assert.match(js, /resumePoll/);
  assert.match(js, /AbortController/);
  assert.match(js, /pollRunning/);
  assert.match(js, /setInterval\(\(\) => \{\s*if \(waitStillVisible\(\)\) resumePoll\(\);/);
  assert.match(js, /shownProgress/);
  assert.match(js, /creepTick/);
  assert.match(js, /scrollWaitPastStartPhoto/);
  assert.match(js, /hero-photo/);
  assert.match(js, /bottom \+ 8/);
  assert.match(js, /wait-scroll-pad/);
  assert.match(html, /id="wait-scroll-pad"/);
  assert.match(css, /scroll-margin-top/);
  assert.doesNotMatch(js, /visibilityState === "hidden"/);
  assert.doesNotMatch(js, /attempt < 450/);
  assert.doesNotMatch(js, /Building charts/);
  assert.match(css, /\.progress-fill/);
  assert.match(js, /Open this page from Telegram/);
  assert.match(css, /safe-area-inset/);
  assert.match(css, /Archivo Black/);
  assert.match(css, /\/app\/fonts\/archivo-black-stats\.woff/);
  assert.doesNotMatch(css, /Great Vibes|great-vibes-stats/);
  assert.match(css, /linear-gradient\(180deg, #2C3440, #14181C\)/);
  assert.match(css, /color: #ffffff/);
  assert.doesNotMatch(css, /background: #ffffff/);
  assert.match(css, /73\.62cqw/);
  assert.match(css, /10\.3cqw/);
  assert.match(css, /width: max-content/);
  assert.match(css, /44\.67cqw/);
  assert.match(css, /73\.62cqw/);
  assert.match(css, /top: 43\.11%/);
  assert.match(css, /top: 55\.7%/);
  assert.match(css, /top: 66\.2%/);
  assert.match(css, /drop-shadow/);
  assert.doesNotMatch(css, /hero-pink|pink-filter|mix-blend-mode|255, 92, 148/);
  assert.doesNotMatch(css, /top: 68%/);
  assert.ok(font.length > 1000);
  assert.equal(photo[0], 0xff);
  assert.equal(photo[1], 0xd8);
  assert.ok(photo.length > 1000);
  assert.match(wrangler, /\[assets\]/);
  assert.match(wrangler, /directory = "\.\/public"/);
  assert.match(wrangler, /binding = "ASSETS"/);
  assert.match(wrangler, /run_worker_first/);
  assert.match(wrangler, /name = "t2t-box"/);
  assert.doesNotMatch(html, /Telegram2Telemost/);
  assert.doesNotMatch(js, /LEBXDBOT_TOKEN/);
});

test("GET /love is served from the assets binding", async () => {
  const html = loveFile("index.html");
  const env = envWith({
    ASSETS: {
      async fetch(request) {
        const url = new URL(request.url);
        if (url.pathname === "/love" || url.pathname === "/love/" || url.pathname === "/love/index.html") {
          return new Response(html, { headers: { "content-type": "text/html; charset=utf-8" } });
        }
        return new Response("missing", { status: 404 });
      },
    },
  });
  const page = await handle(new Request("https://t2t-box.example/love"), env, {});
  assert.equal(page.status, 200);
  assert.match(await page.text(), /Love/);
});

test("love page keeps the /app wordmark, a script Love button, and a playing full-screen animation", () => {
  const html = loveFile("index.html");
  const css = loveFile("styles.css");
  const js = loveFile("love.js");
  const gifJs = loveFile("love-gif.js");
  const heart = readFileSync(join(ROOT, "public", "love", "love-heart.gif"));
  const still = readFileSync(join(ROOT, "public", "love", "love-heart.jpg"));
  const scriptFont = readFileSync(join(ROOT, "public", "love", "fonts", "great-vibes-love.woff"));
  const captionFont = readFileSync(join(ROOT, "public", "love", "fonts", "marck-script-love.woff"));
  const photo = readFileSync(join(ROOT, "public", "love", "truffaut-bg.jpg"));
  const circles = readFileSync(join(ROOT, "public", "love", "letterboxd-circles.png"));
  const word = readFileSync(join(ROOT, "public", "love", "letterboxd-word.png"));

  assert.match(html, /lang="en"/);
  assert.match(html, /alt="Letterboxd"/);
  assert.match(html, /\/love\/letterboxd-circles\.png/);
  assert.match(html, /\/love\/letterboxd-word\.png/);
  assert.doesNotMatch(html, /letterboxd-lockup/);
  assert.match(html, /\/love\/truffaut-bg\.jpg/);
  assert.match(html, /class="hero-photo"/);
  assert.doesNotMatch(html, /pink-filter|hero-pink/);
  assert.match(html, /class="love-heart"/);
  assert.match(html, /id="love"/);
  assert.match(html, /class="love-word">Love</);
  assert.match(html, /aria-label="Love"/);
  assert.doesNotMatch(html, /id="love"[^>]*disabled/);
  assert.equal(circles[0], 0x89);
  assert.equal(circles[1], 0x50);
  assert.equal(word[0], 0x89);
  assert.equal(word[1], 0x50);
  assert.ok(circles.length > 1000);
  assert.ok(word.length > 1000);
  assert.match(html, /<span class="proposal-name">Арсения-Филадельф Гонзалез,<\/span>/);
  assert.match(html, /<span class="proposal-ask">будешь ли ты моей<\/span>/);
  assert.match(html, /<span class="proposal-madame">Madame ❤️<\/span>/);
  assert.doesNotMatch(html, /Арсениа-Филадельф/);
  assert.match(html, /id="heart"/);
  assert.match(html, /<canvas class="heart"/);
  assert.match(html, /\/love\/love-heart\.gif/);
  assert.match(html, /telegram-web-app\.js/);
  assert.match(html, /\/love\/love-gif\.js/);
  assert.match(html, /\/love\/love\.js/);
  assert.doesNotMatch(html, /initDataUnsafe/);
  assert.doesNotMatch(html, /Stats<\/span>/);
  assert.doesNotMatch(html, /id="settings"/);
  assert.doesNotMatch(html, /tenor\.com|notoemoji|heart-on-fire/i);
  assert.match(js, /window\.Telegram/);
  assert.match(js, /showReveal/);
  assert.match(js, /addEventListener\("click"/);
  assert.doesNotMatch(js, /initDataUnsafe/);
  assert.doesNotMatch(js, /sessionOk/);
  assert.doesNotMatch(js, /loveButton\.disabled/);
  assert.doesNotMatch(js, /Open this page from Telegram/);
  assert.match(js, /\/love\/love-heart\.jpg/);
  assert.match(js, /decodeLoveGif/);
  assert.match(js, /scheduleNextFrame/);
  assert.match(js, /fitProposal/);
  assert.match(js, /drawStacked/);
  assert.match(js, /drawCover/);
  assert.match(js, /drawImage/);
  assert.match(gifJs, /decodeLoveGif/);
  assert.match(gifJs, /GIF89a/);
  assert.doesNotMatch(js, /lottie|heart-on-fire|tenor/i);
  assert.match(css, /safe-area-inset/);
  assert.match(css, /\.hero\[hidden\]/);
  assert.match(css, /\.reveal\[hidden\]/);
  assert.match(css, /canvas\.heart|heart-src/);
  assert.doesNotMatch(css, /pink-filter|hero-pink|mix-blend-mode/);
  assert.match(css, /44\.67cqw/);
  assert.match(css, /73\.62cqw/);
  assert.match(css, /top: 43\.11%/);
  assert.match(css, /top: 55\.7%/);
  assert.match(css, /drop-shadow/);
  assert.match(css, /top: 50%/);
  assert.match(css, /left: 50%/);
  assert.match(css, /width: calc\(100% - 16px\)/);
  assert.match(css, /\.proposal-name[\s\S]*white-space:\s*nowrap/);
  assert.match(css, /\.proposal-ask/);
  assert.match(css, /\.proposal-madame/);
  assert.doesNotMatch(css, /object-fit:\s*cover/);
  assert.match(css, /Great Vibes/);
  assert.match(css, /\/love\/fonts\/great-vibes-love\.woff/);
  assert.match(css, /Marck Script/);
  assert.match(css, /\/love\/fonts\/marck-script-love\.woff/);
  assert.match(css, /\.proposal[\s\S]*font-family:\s*"Marck Script", cursive/);
  assert.doesNotMatch(css, /\.proposal[\s\S]*sans-serif/);
  assert.match(css, /hero-photo/);
  assert.match(css, /love-heart/);
  assert.equal(heart.subarray(0, 6).toString("ascii"), "GIF89a");
  assert.equal(photo[0], 0xff);
  assert.equal(photo[1], 0xd8);
  assert.ok(photo.length > 1000);
  assert.ok(heart.length > 1000);
  assert.equal(still[0], 0xff);
  assert.equal(still[1], 0xd8);
  assert.ok(still.length > 1000);
  assert.ok(scriptFont.length > 1000);
  assert.equal(captionFont.subarray(0, 4).toString("ascii"), "wOFF");
  assert.ok(captionFont.length > 1000);
  assert.doesNotMatch(html, /Telegram2Telemost/);
  assert.doesNotMatch(js, /LEBXDBOT_TOKEN/);
});

function zipBytes() {
  return new Uint8Array([0x50, 0x4b, 0x03, 0x04, 0x00, 0x01, 0x02, 0x03]);
}

test("STATS start asks for a ZIP when this user has none, and does not dispatch", async () => {
  const env = envWith();
  const calls = [];
  const started = await handle(
    new Request("https://t2t-box.example/lebxd/app/start", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ initData: signInitData(inventedFields()) }),
    }),
    env,
    {
      now: () => NOW_MS,
      fetch: async (url) => {
        calls.push(String(url));
        return new Response("", { status: 204 });
      },
    },
  );
  assert.equal(started.status, 200);
  assert.deepEqual(await started.json(), { ok: true, needZip: true });
  assert.deepEqual(calls, []);
});

test("a stored ZIP starts an app run without a Telegram file id, and another user cannot read it", async () => {
  const env = envWith();
  const initData = signInitData(inventedFields());
  const dispatches = [];
  const deps = {
    now: () => new Date(NOW_MS),
    fetch: async (url, init) => {
      dispatches.push({ url: String(url), body: init && init.body ? JSON.parse(init.body) : null });
      if (String(url).includes("/dispatches")) return new Response(null, { status: 204 });
      return Response.json({ workflow_runs: [] });
    },
  };
  const uploaded = await handle(
    new Request("https://t2t-box.example/lebxd/app/zip", {
      method: "POST",
      headers: { "X-Telegram-Init-Data": initData },
      body: zipBytes(),
    }),
    env,
    deps,
  );
  assert.equal(uploaded.status, 200);
  const started = await uploaded.json();
  assert.equal(started.ok, true);
  assert.equal(started.status, "building");
  assert.match(started.jobId, /^lb-/);
  assert.equal(dispatches[0].body.inputs.file_id, undefined);
  assert.equal(dispatches[0].body.inputs.chat_id, "424242");
  assert.equal(env.BOT_KV.store.get("lebxd:haszip:424242"), "1");

  const again = await handle(
    new Request("https://t2t-box.example/lebxd/app/start", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ initData }),
    }),
    env,
    deps,
  );
  const second = await again.json();
  assert.equal(second.jobId, started.jobId);

  const other = signInitData(inventedFields({
    user: JSON.stringify({ id: 434343, first_name: "Bea", username: "bea_invented" }),
  }));
  const stolen = await handle(
    new Request("https://t2t-box.example/lebxd/app/run", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ initData: other, jobId: started.jobId }),
    }),
    env,
    { now: () => NOW_MS },
  );
  assert.equal(stolen.status, 404);

  await env.BOT_KV.put(
    `lebxd:run:${started.jobId}`,
    JSON.stringify({
      userId: "424242",
      delivery: "app",
      status: "done",
      files: [{ name: "views_by_year.png", kind: "image" }],
    }),
  );
  await env.BOT_KV.put(`lebxd:media:${started.jobId}:views_by_year.png`, new Uint8Array([0x89, 0x50, 0x4e, 0x47]));
  const media = await handle(
    new Request(`https://t2t-box.example/lebxd/app/media/${started.jobId}/views_by_year.png`, {
      headers: { "X-Telegram-Init-Data": initData },
    }),
    env,
    { now: () => NOW_MS },
  );
  assert.equal(media.status, 200);
  assert.equal(media.headers.get("content-type"), "image/png");
  await env.BOT_KV.put(
    `lebxd:run:${started.jobId}`,
    JSON.stringify({
      userId: "424242",
      delivery: "app",
      status: "building",
      files: [{ name: "views_by_year.png", kind: "image" }],
    }),
  );
  const buildingMedia = await handle(
    new Request(`https://t2t-box.example/lebxd/app/media/${started.jobId}/views_by_year.png`, {
      headers: { "X-Telegram-Init-Data": initData },
    }),
    env,
    { now: () => NOW_MS },
  );
  assert.equal(buildingMedia.status, 200);
  const denied = await handle(
    new Request(`https://t2t-box.example/lebxd/app/media/${started.jobId}/views_by_year.png`, {
      headers: { "X-Telegram-Init-Data": other },
    }),
    env,
    { now: () => NOW_MS },
  );
  assert.equal(denied.status, 404);
});

test("STATS and ZIP ask before a new build, and opening still restores the last charts", () => {
  const html = publicFile("index.html");
  const js = publicFile("app.js");
  assert.match(html, /role="dialog"/);
  assert.match(html, /aria-modal="true"/);
  assert.match(js, /async function requestStartCharts\(\)/);
  assert.match(js, /if \(!ok\) return;/);
  assert.match(js, /await startCharts\(\)/);
  assert.match(js, /Use this export\?/);
  assert.match(js, /confirmLabel: "Upload"/);
  assert.match(js, /zipInput\.value = ""/);
  assert.match(js, /await uploadZip\(file\)/);
  assert.match(js, /closeConfirm\(false\)/);
  assert.match(js, /await restoreCharts\(\)/);
  assert.doesNotMatch(js, /uploadZip\(zipInput\.files && zipInput\.files\[0\]\)/);
});

test("chart run status is read with the minimum KV cache", async () => {
  const env = envWith();
  const seen = [];
  const inner = env.BOT_KV.get.bind(env.BOT_KV);
  env.BOT_KV.get = async (key, type) => {
    seen.push([key, type]);
    return inner(key, type === "arrayBuffer" ? "arrayBuffer" : undefined);
  };
  const initData = signInitData(inventedFields());
  await env.BOT_KV.put(
    "lebxd:run:lb-done",
    JSON.stringify({
      userId: "424242",
      delivery: "app",
      status: "done",
      files: [{ name: "views_by_year.png", kind: "image" }],
      animationReason: "The animation files were not created, so the still charts are shown.",
    }),
  );
  const response = await handle(
    new Request("https://t2t-box.example/lebxd/app/run", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ initData, jobId: "lb-done" }),
    }),
    env,
    { now: () => NOW_MS },
  );
  assert.equal(response.status, 200);
  const payload = await response.json();
  assert.equal(payload.status, "done");
  assert.equal(payload.files[0].name, "views_by_year.png");
  const runReads = seen.filter(([key]) => key === "lebxd:run:lb-done");
  assert.ok(runReads.length >= 1);
  assert.ok(runReads.every(([, type]) => type && type.cacheTtl === 30));
});

test("opening the app restores a running generation and the last completed charts", async () => {
  const env = envWith();
  const initData = signInitData(inventedFields());
  await env.BOT_KV.put("lebxd:app:424242", "lb-building");
  await env.BOT_KV.put(
    "lebxd:run:lb-building",
    JSON.stringify({ userId: "424242", delivery: "app", status: "building", files: [] }),
  );
  await env.BOT_KV.put("lebxd:applast:424242", "lb-done");
  await env.BOT_KV.put(
    "lebxd:run:lb-done",
    JSON.stringify({
      userId: "424242",
      delivery: "app",
      status: "done",
      files: [{ name: "views_by_year.png", kind: "image" }],
    }),
  );

  const state = await handle(
    new Request("https://t2t-box.example/lebxd/app/state", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ initData }),
    }),
    env,
    { now: () => NOW_MS },
  );
  assert.equal(state.status, 200);
  const payload = await state.json();
  assert.equal(payload.building.jobId, "lb-building");
  assert.equal(payload.last.jobId, "lb-done");
  assert.equal(payload.last.files[0].name, "views_by_year.png");
  assert.equal(payload.last.animationReason, "");

  const other = signInitData(inventedFields({
    user: JSON.stringify({ id: 434343, first_name: "Bea", username: "bea_invented" }),
  }));
  const hidden = await handle(
    new Request("https://t2t-box.example/lebxd/app/state", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ initData: other }),
    }),
    env,
    { now: () => NOW_MS },
  );
  assert.deepEqual(await hidden.json(), { ok: true, building: null, last: null, failed: null });
});

test("settings load defaults, save per user, and the next STATS run uses them", async () => {
  const env = envWith();
  const initData = signInitData(inventedFields());
  const empty = await handle(
    new Request("https://t2t-box.example/lebxd/app/prefs", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ initData }),
    }),
    env,
    { now: () => NOW_MS },
  );
  assert.equal(empty.status, 200);
  const defaults = await empty.json();
  assert.equal(defaults.ok, true);
  assert.equal(defaults.options.topN, 20);
  assert.equal(defaults.options.ratingScale, 5);
  assert.equal(defaults.options.minRated, 4);
  assert.equal(defaults.options.pace, 6);
  assert.equal(defaults.admin, false);
  assert.equal(defaults.options.noRss, false);

  const saved = await handle(
    new Request("https://t2t-box.example/lebxd/app/prefs", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        initData,
        options: {
          topN: 10,
          ratingScale: 10,
          minRated: 3,
          includeRewatchInAverages: true,
          showLikes: false,
          showReviews: true,
          showTopReview: false,
          pace: "all",
          includeUSA: false,
          excludeKeywords: ["Nolan"],
          searchKeywords: ["noir"],
          dateFrom: "2021-01-01",
          dateTo: "2022-06-30",
          includeUndated: true,
        },
      }),
    }),
    env,
    { now: () => NOW_MS },
  );
  assert.equal(saved.status, 200);
  const stored = await saved.json();
  assert.equal(stored.options.topN, 10);
  assert.equal(stored.options.includeUSA, false);
  assert.deepEqual(stored.options.excludeKeywords, ["Nolan"]);
  assert.equal(env.BOT_KV.store.get("lebxd:prefs:424242").includes('"topN":10'), true);

  const other = signInitData(inventedFields({
    user: JSON.stringify({ id: 434343, first_name: "Bea", username: "bea_invented" }),
  }));
  const hidden = await handle(
    new Request("https://t2t-box.example/lebxd/app/prefs", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ initData: other }),
    }),
    env,
    { now: () => NOW_MS },
  );
  const otherPrefs = await hidden.json();
  assert.equal(otherPrefs.options.topN, 20);
  assert.equal(otherPrefs.options.includeUSA, true);
  assert.equal(otherPrefs.options.pace, 6);

  await env.BOT_KV.put("lebxd:haszip:424242", "1");
  const dispatches = [];
  const started = await handle(
    new Request("https://t2t-box.example/lebxd/app/start", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ initData }),
    }),
    env,
    {
      now: () => new Date(NOW_MS),
      fetch: async (url, init) => {
        dispatches.push({ url: String(url), body: init && init.body ? JSON.parse(init.body) : null });
        if (String(url).includes("/dispatches")) return new Response(null, { status: 204 });
        return Response.json({ workflow_runs: [] });
      },
    },
  );
  assert.equal(started.status, 200);
  assert.equal(dispatches[0].body.inputs.top_n, "10");
  assert.equal(dispatches[0].body.inputs.rating_scale, "10");
  assert.equal(dispatches[0].body.inputs.min_rated, "3");
  assert.equal(dispatches[0].body.inputs.include_rewatch_in_averages, "true");
  assert.equal(dispatches[0].body.inputs.show_likes, "false");
  assert.equal(dispatches[0].body.inputs.show_top_review, "false");
  assert.equal(dispatches[0].body.inputs.pace, "all");
  assert.equal(dispatches[0].body.inputs.include_usa, "false");
  assert.equal(dispatches[0].body.inputs.exclude_keywords, "Nolan");
  assert.equal(dispatches[0].body.inputs.search_keywords, "noir");
  assert.equal(dispatches[0].body.inputs.date_from, "2021-01-01");
  assert.equal(dispatches[0].body.inputs.date_to, "2022-06-30");
  assert.equal(dispatches[0].body.inputs.include_undated, "true");
});

test("saved Pace 12 stays 12 after the default becomes 6", async () => {
  const env = envWith();
  const initData = signInitData(inventedFields());
  const saved = await handle(
    new Request("https://t2t-box.example/lebxd/app/prefs", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ initData, options: { pace: 12 } }),
    }),
    env,
    { now: () => NOW_MS },
  );
  assert.equal(saved.status, 200);
  assert.equal((await saved.json()).options.pace, 12);

  const loaded = await handle(
    new Request("https://t2t-box.example/lebxd/app/prefs", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ initData }),
    }),
    env,
    { now: () => NOW_MS },
  );
  assert.equal((await loaded.json()).options.pace, 12);

  await env.BOT_KV.put("lebxd:haszip:424242", "1");
  const dispatches = [];
  const started = await handle(
    new Request("https://t2t-box.example/lebxd/app/start", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ initData }),
    }),
    env,
    {
      now: () => new Date(NOW_MS),
      fetch: async (url, init) => {
        dispatches.push({ url: String(url), body: init && init.body ? JSON.parse(init.body) : null });
        if (String(url).includes("/dispatches")) return new Response(null, { status: 204 });
        return Response.json({ workflow_runs: [] });
      },
    },
  );
  assert.equal(started.status, 200);
  assert.equal(dispatches[0].body.inputs.pace, "12");
});

test("NoRSS is stored only for an owner, and STATS then uses the /test path", async () => {
  const env = envWith({ LETTERBOXD_OWNER_IDS: "424242", LOGIN_CHAT_IDS: "434343" });
  const owner = signInitData(inventedFields());
  const guest = signInitData(inventedFields({
    user: JSON.stringify({ id: 434343, first_name: "Bea", username: "bea_invented" }),
  }));

  const ownerPrefs = await handle(
    new Request("https://t2t-box.example/lebxd/app/prefs", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ initData: owner }),
    }),
    env,
    { now: () => NOW_MS },
  );
  const ownerLoaded = await ownerPrefs.json();
  assert.equal(ownerLoaded.admin, true);
  assert.equal(ownerLoaded.options.noRss, false);

  const saved = await handle(
    new Request("https://t2t-box.example/lebxd/app/prefs", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ initData: owner, options: { noRss: true } }),
    }),
    env,
    { now: () => NOW_MS },
  );
  assert.equal((await saved.json()).options.noRss, true);

  const guestSave = await handle(
    new Request("https://t2t-box.example/lebxd/app/prefs", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ initData: guest, options: { noRss: true } }),
    }),
    env,
    { now: () => NOW_MS },
  );
  const guestStored = await guestSave.json();
  assert.equal(guestStored.admin, false);
  assert.equal(guestStored.options.noRss, false);

  await env.BOT_KV.put("lebxd:library:424242", "1");
  const dispatches = [];
  const started = await handle(
    new Request("https://t2t-box.example/lebxd/app/start", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ initData: owner }),
    }),
    env,
    {
      now: () => new Date(NOW_MS),
      fetch: async (url, init) => {
        dispatches.push({ url: String(url), body: init && init.body ? JSON.parse(init.body) : null });
        if (String(url).includes("/dispatches")) return new Response(null, { status: 204 });
        return Response.json({ workflow_runs: [] });
      },
    },
  );
  assert.equal(started.status, 200);
  assert.equal(dispatches[0].body.inputs.source, "test");
  assert.equal(dispatches[0].body.inputs.file_id, undefined);

  dispatches.length = 0;
  const uploaded = await handle(
    new Request("https://t2t-box.example/lebxd/app/zip", {
      method: "POST",
      headers: { "X-Telegram-Init-Data": owner },
      body: zipBytes(),
    }),
    env,
    {
      now: () => new Date(NOW_MS + 1000),
      fetch: async (url, init) => {
        dispatches.push({ url: String(url), body: init && init.body ? JSON.parse(init.body) : null });
        if (String(url).includes("/dispatches")) return new Response(null, { status: 204 });
        if (String(url).includes("/cancel")) return new Response(null, { status: 202 });
        return Response.json({ workflow_runs: [] });
      },
    },
  );
  assert.equal(uploaded.status, 200);
  const zipStarted = await uploaded.json();
  assert.equal(zipStarted.status, "building");
  assert.equal(dispatches.find((call) => call.url.includes("/dispatches")).body.inputs.source, undefined);
});

test("an owner ZIP upload starts a ZIP run, then later STATS uses the saved library", async () => {
  const env = envWith({ LETTERBOXD_OWNER_IDS: "424242" });
  const initData = signInitData(inventedFields());
  await env.BOT_KV.put("lebxd:library:424242", "1");
  await env.BOT_KV.put("lebxd:haszip:424242", "1");
  const dispatches = [];
  const telegram = [];
  let clock = NOW_MS;
  const deps = {
    now: () => new Date(clock),
    fetch: async (url, init) => {
      const href = String(url);
      if (href.includes("api.telegram.org")) telegram.push(href);
      dispatches.push({ url: href, body: init && init.body ? JSON.parse(init.body) : null });
      if (href.includes("/dispatches")) return new Response(null, { status: 204 });
      return Response.json({ workflow_runs: [] });
    },
  };

  const uploaded = await handle(
    new Request("https://t2t-box.example/lebxd/app/zip", {
      method: "POST",
      headers: { "X-Telegram-Init-Data": initData },
      body: zipBytes(),
    }),
    env,
    deps,
  );
  assert.equal(uploaded.status, 200);
  const started = await uploaded.json();
  assert.equal(started.ok, true);
  assert.equal(started.status, "building");
  assert.match(started.jobId, /^lb-/);
  const zipDispatch = dispatches.find((call) => call.url.includes("/dispatches"));
  assert.equal(zipDispatch.body.inputs.source, undefined);
  assert.equal(zipDispatch.body.inputs.file_id, undefined);
  assert.equal(zipDispatch.body.inputs.chat_id, "424242");
  assert.deepEqual(telegram, []);
  const stored = env.BOT_KV.store.get("lebxd:zip:424242");
  assert.equal(stored[0], 0x50);
  assert.equal(stored[1], 0x4b);

  await env.BOT_KV.put(
    `lebxd:run:${started.jobId}`,
    JSON.stringify({
      userId: "424242",
      delivery: "app",
      source: "zip",
      status: "done",
      files: [{ name: "views_by_year.png", kind: "image" }],
    }),
  );
  await env.BOT_KV.put("lebxd:library:424242", "1");

  clock += 1000;
  dispatches.length = 0;
  const later = await handle(
    new Request("https://t2t-box.example/lebxd/app/start", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ initData }),
    }),
    env,
    deps,
  );
  assert.equal(later.status, 200);
  const laterStarted = await later.json();
  assert.equal(laterStarted.ok, true);
  assert.notEqual(laterStarted.jobId, started.jobId);
  const laterDispatch = dispatches.find((call) => call.url.includes("/dispatches"));
  assert.equal(laterDispatch.body.inputs.source, "library");
});

test("a later non-owner STATS run charts the ZIP that replaced the previous one", async () => {
  const env = envWith();
  const initData = signInitData(inventedFields());
  const dispatches = [];
  let clock = NOW_MS;
  const deps = {
    now: () => new Date(clock),
    fetch: async (url, init) => {
      dispatches.push({ url: String(url), body: init && init.body ? JSON.parse(init.body) : null });
      if (String(url).includes("/dispatches")) return new Response(null, { status: 204 });
      if (String(url).includes("/cancel")) return new Response(null, { status: 202 });
      return Response.json({ workflow_runs: [] });
    },
  };
  const first = await handle(
    new Request("https://t2t-box.example/lebxd/app/zip", {
      method: "POST",
      headers: { "X-Telegram-Init-Data": initData },
      body: zipBytes(),
    }),
    env,
    deps,
  );
  const firstStarted = await first.json();
  await env.BOT_KV.put(
    `lebxd:run:${firstStarted.jobId}`,
    JSON.stringify({ userId: "424242", delivery: "app", source: "zip", status: "done", files: [] }),
  );

  const replacement = new Uint8Array([0x50, 0x4b, 0x03, 0x04, 0x09, 0x08, 0x07, 0x06]);
  clock += 1000;
  dispatches.length = 0;
  const second = await handle(
    new Request("https://t2t-box.example/lebxd/app/zip", {
      method: "POST",
      headers: { "X-Telegram-Init-Data": initData },
      body: replacement,
    }),
    env,
    deps,
  );
  const secondStarted = await second.json();
  assert.equal(secondStarted.status, "building");
  assert.notEqual(secondStarted.jobId, firstStarted.jobId);
  assert.deepEqual([...env.BOT_KV.store.get("lebxd:zip:424242")], [...replacement]);
  const zipDispatch = dispatches.find((call) => call.url.includes("/dispatches"));
  assert.equal(zipDispatch.body.inputs.source, undefined);

  await env.BOT_KV.put(
    `lebxd:run:${secondStarted.jobId}`,
    JSON.stringify({ userId: "424242", delivery: "app", source: "zip", status: "done", files: [] }),
  );
  clock += 1000;
  dispatches.length = 0;
  const later = await handle(
    new Request("https://t2t-box.example/lebxd/app/start", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ initData }),
    }),
    env,
    deps,
  );
  const laterStarted = await later.json();
  assert.equal(laterStarted.status, "building");
  const laterDispatch = dispatches.find((call) => call.url.includes("/dispatches"));
  assert.equal(laterDispatch.body.inputs.source, "library");
  assert.deepEqual([...env.BOT_KV.store.get("lebxd:zip:424242")], [...replacement]);
});

test("a non-owner STATS run uses the saved library path, and a ZIP upload stays a ZIP run", async () => {
  const env = envWith();
  const initData = signInitData(inventedFields());
  const dispatches = [];
  const deps = {
    now: () => new Date(NOW_MS),
    fetch: async (url, init) => {
      dispatches.push({ url: String(url), body: init && init.body ? JSON.parse(init.body) : null });
      if (String(url).includes("/dispatches")) return new Response(null, { status: 204 });
      return Response.json({ workflow_runs: [] });
    },
  };
  const uploaded = await handle(
    new Request("https://t2t-box.example/lebxd/app/zip", {
      method: "POST",
      headers: { "X-Telegram-Init-Data": initData },
      body: zipBytes(),
    }),
    env,
    deps,
  );
  const started = await uploaded.json();
  assert.equal(dispatches.find((call) => call.url.includes("/dispatches")).body.inputs.source, undefined);
  await env.BOT_KV.put(
    `lebxd:run:${started.jobId}`,
    JSON.stringify({ userId: "424242", delivery: "app", source: "zip", status: "done", files: [] }),
  );
  dispatches.length = 0;
  const stats = await handle(
    new Request("https://t2t-box.example/lebxd/app/start", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ initData }),
    }),
    env,
    { ...deps, now: () => new Date(NOW_MS + 1000) },
  );
  assert.equal((await stats.json()).status, "building");
  assert.equal(dispatches.find((call) => call.url.includes("/dispatches")).body.inputs.source, "library");
});

test("uploading a ZIP while a run is building starts a new ZIP generation", async () => {
  const env = envWith({ LETTERBOXD_OWNER_IDS: "424242" });
  const initData = signInitData(inventedFields());
  await env.BOT_KV.put("lebxd:library:424242", "1");
  const dispatches = [];
  let clock = NOW_MS;
  const deps = {
    now: () => new Date(clock),
    fetch: async (url, init) => {
      dispatches.push({ url: String(url), body: init && init.body ? JSON.parse(init.body) : null });
      if (String(url).includes("/dispatches")) return new Response(null, { status: 204 });
      if (String(url).includes("/cancel")) return new Response(null, { status: 202 });
      return Response.json({ workflow_runs: [] });
    },
  };
  const first = await handle(
    new Request("https://t2t-box.example/lebxd/app/start", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ initData }),
    }),
    env,
    deps,
  );
  const building = await first.json();
  assert.equal(building.status, "building");
  assert.equal(dispatches.find((call) => call.url.includes("/dispatches")).body.inputs.source, "library");

  clock += 1000;
  const uploaded = await handle(
    new Request("https://t2t-box.example/lebxd/app/zip", {
      method: "POST",
      headers: { "X-Telegram-Init-Data": initData },
      body: zipBytes(),
    }),
    env,
    deps,
  );
  const started = await uploaded.json();
  assert.equal(started.status, "building");
  assert.notEqual(started.jobId, building.jobId);
  const zipDispatch = dispatches.filter((call) => call.url.includes("/dispatches")).at(-1);
  assert.equal(zipDispatch.body.inputs.source, undefined);
  const previous = JSON.parse(env.BOT_KV.store.get(`lebxd:run:${building.jobId}`));
  assert.equal(previous.status, "failed");
  assert.equal(env.BOT_KV.store.get(`lebxd:app:424242`), started.jobId);
});

test("an owner with a saved library starts the library chart path", async () => {
  const env = envWith({ LETTERBOXD_OWNER_IDS: "424242" });
  const initData = signInitData(inventedFields());
  await env.BOT_KV.put("lebxd:library:424242", "1");
  const dispatches = [];
  const started = await handle(
    new Request("https://t2t-box.example/lebxd/app/start", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ initData }),
    }),
    env,
    {
      now: () => new Date(NOW_MS),
      fetch: async (url, init) => {
        dispatches.push({ url: String(url), body: init && init.body ? JSON.parse(init.body) : null });
        if (String(url).includes("/dispatches")) return new Response(null, { status: 204 });
        return Response.json({ workflow_runs: [] });
      },
    },
  );
  assert.equal(started.status, 200);
  assert.equal(dispatches[0].body.inputs.source, "library");
  assert.equal(dispatches[0].body.inputs.file_id, undefined);
});

test("chart progress follows GitHub steps and TMDB counts, and stays below 100 while building", () => {
  const zipSteps = [
    { name: "Mask chat and file ids", status: "completed", conclusion: "success" },
    { name: "Run actions/checkout@v4", status: "completed", conclusion: "success" },
    { name: "Install Python deps", status: "completed", conclusion: "success" },
    { name: "Fetch the app export", status: "completed", conclusion: "success" },
    { name: "Load the film cache", status: "completed", conclusion: "success" },
    { name: "Build charts and send to Telegram", status: "in_progress", conclusion: null },
    { name: "Save new films to the cache", status: "queued", conclusion: null },
    { name: "Publish the app charts", status: "queued", conclusion: null },
    { name: "Read the feed", status: "completed", conclusion: "skipped" },
  ];
  const start = progressFromSteps(zipSteps, null);
  assert.equal(start.label, "Building calendar charts");
  assert.ok(start.percent > 10 && start.percent < 50);

  const posted = progressFromSteps([], { step: "ffmpeg", done: 0, total: 1 });
  assert.equal(posted.label, "Preparing animations");
  assert.ok(posted.percent > 4 && posted.percent < 99);

  const stuckStart = progressFromSteps(
    [
      { name: "Install Python deps", status: "in_progress" },
      { name: "Install ffmpeg", status: "queued" },
      { name: "Build charts and send to Telegram", status: "queued" },
      { name: "Publish the app charts", status: "queued" },
    ],
    { step: "ffmpeg", done: 0, total: 1 },
  );
  assert.equal(stuckStart.label, "Preparing animations");
  assert.ok(stuckStart.percent > posted.percent - 1 && stuckStart.percent < 99);

  const pip = progressFromSteps(
    [
      { name: "Mask chat and file ids", status: "completed", conclusion: "success" },
      { name: "Install Python deps", status: "in_progress" },
      { name: "Fetch the app export", status: "queued" },
      { name: "Load the film cache", status: "queued" },
      { name: "Build charts and send to Telegram", status: "queued" },
      { name: "Save new films to the cache", status: "queued" },
      { name: "Publish the app charts", status: "queued" },
    ],
    null,
  );
  assert.equal(pip.label, "Installing Python packages");
  assert.ok(pip.percent > 1 && pip.percent < 40);
  assert.ok(pip.ceiling >= pip.percent && pip.ceiling < 100);
  assert.ok(pip.paceMs >= 1000);

  const calendarCount = progressFromSteps(zipSteps, { step: "calendar", done: 3, total: 12 });
  assert.equal(calendarCount.label, "Building calendar charts");
  assert.ok(calendarCount.percent > start.percent);

  const half = progressFromSteps(zipSteps, { step: "tmdb", done: 60, total: 120 });
  assert.equal(half.label, "Loading TMDB details: 60/120");
  assert.ok(half.percent > start.percent);
  assert.ok(half.percent < 99);

  const later = progressFromSteps(zipSteps, { step: "tmdb", done: 120, total: 120 });
  assert.equal(later.label, "Loading TMDB details: 120/120");
  assert.ok(later.percent > half.percent);
  assert.ok(later.percent < 99);

  const genres = progressFromSteps(zipSteps, { step: "genres", done: 2, total: 6 });
  assert.equal(genres.label, "Building genre charts");
  const countries = progressFromSteps(zipSteps, { step: "countries", done: 1, total: 4 });
  assert.equal(countries.label, "Building country charts");
  assert.ok(countries.percent > genres.percent);
  const directors = progressFromSteps(zipSteps, { step: "directors", done: 1, total: 3 });
  assert.equal(directors.label, "Building directors charts");
  assert.ok(directors.percent > countries.percent);
  const actors = progressFromSteps(zipSteps, { step: "actors", done: 3, total: 3 });
  assert.equal(actors.label, "Building actors charts");
  const languages = progressFromSteps(zipSteps, { step: "languages", done: 2, total: 3 });
  assert.equal(languages.label, "Building language charts");
  const studios = progressFromSteps(zipSteps, { step: "studios", done: 1, total: 3 });
  assert.equal(studios.label, "Building studio charts");
  const animations = progressFromSteps(zipSteps, { step: "animations", done: 0, total: 12 });
  assert.equal(animations.label, "Making animations");
  const laterAnimations = progressFromSteps(zipSteps, { step: "animations", done: 0, total: 22 });
  assert.equal(laterAnimations.label, "Making animations");
  assert.ok(laterAnimations.percent >= animations.percent);
  assert.ok(studios.percent > directors.percent);
  const publishingCount = progressFromSteps(
    zipSteps.map((step) =>
      step.name === "Build charts and send to Telegram" || step.name === "Save new films to the cache"
        ? { ...step, status: "completed", conclusion: "success" }
        : step.name === "Publish the app charts"
          ? { ...step, status: "in_progress" }
          : step,
    ),
    { step: "publish", done: 10, total: 34 },
  );
  assert.equal(publishingCount.label, "Publishing the charts: 10/34");

  const publishing = progressFromSteps(
    zipSteps.map((step) =>
      step.name === "Build charts and send to Telegram" || step.name === "Save new films to the cache"
        ? { ...step, status: "completed", conclusion: "success" }
        : step.name === "Publish the app charts"
          ? { ...step, status: "in_progress" }
          : step,
    ),
    { step: "tmdb", done: 120, total: 120 },
  );
  assert.equal(publishing.label, "Publishing the charts");
  assert.ok(publishing.percent > later.percent);
  assert.ok(publishing.percent < 100);
});

test("a building STATS run reports live progress, and the chart step can store TMDB counts", async () => {
  const env = envWith();
  const initData = signInitData(inventedFields());
  await env.BOT_KV.put("lebxd:app:424242", "lb-building");
  await env.BOT_KV.put(
    "lebxd:run:lb-building",
    JSON.stringify({
      userId: "424242",
      delivery: "app",
      status: "building",
      files: [],
      githubRunId: "4242",
    }),
  );
  const jobs = {
    jobs: [
      {
        steps: [
          { name: "Fetch the app export", status: "completed", conclusion: "success" },
          { name: "Load the film cache", status: "completed", conclusion: "success" },
          { name: "Build charts and send to Telegram", status: "in_progress" },
          { name: "Publish the app charts", status: "queued" },
        ],
      },
    ],
  };
  const deps = {
    now: () => NOW_MS,
    fetch: async (url) => {
      if (String(url).includes("/actions/runs/4242/jobs")) return Response.json(jobs);
      return new Response("missing", { status: 404 });
    },
  };
  const first = await handle(
    new Request("https://t2t-box.example/lebxd/app/run", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ initData, jobId: "lb-building" }),
    }),
    env,
    deps,
  );
  assert.equal(first.status, 200);
  const building = await first.json();
  assert.equal(building.status, "building");
  assert.equal(building.progress.label, "Building calendar charts");
  assert.ok(building.progress.percent < 100);

  const mac = createHmac("sha256", TOKEN).update("lb-building\ntmdb\n40\n80").digest("hex");
  const stored = await handle(
    new Request("https://t2t-box.example/lebxd/app/progress", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ jobId: "lb-building", step: "tmdb", done: 40, total: 80, mac }),
    }),
    env,
    deps,
  );
  assert.equal(stored.status, 200);

  const second = await handle(
    new Request("https://t2t-box.example/lebxd/app/run", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ initData, jobId: "lb-building" }),
    }),
    env,
    deps,
  );
  const updated = await second.json();
  assert.equal(updated.progress.label, "Loading TMDB details: 40/80");
  assert.equal(updated.progress.done, 40);
  assert.equal(updated.progress.total, 80);
  assert.ok(updated.progress.percent > building.progress.percent);
  assert.ok(updated.progress.percent < 100);
  assert.equal(JSON.parse(env.BOT_KV.store.get("lebxd:progress:lb-building")).step, "tmdb");
  assert.equal(JSON.parse(env.BOT_KV.store.get("lebxd:run:lb-building")).chartProgress, undefined);

  const rewindMac = createHmac("sha256", TOKEN).update("lb-building\ntmdb\n10\n80").digest("hex");
  const rewind = await handle(
    new Request("https://t2t-box.example/lebxd/app/progress", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ jobId: "lb-building", step: "tmdb", done: 10, total: 80, mac: rewindMac }),
    }),
    env,
    deps,
  );
  assert.equal(rewind.status, 200);
  assert.equal(JSON.parse(env.BOT_KV.store.get("lebxd:progress:lb-building")).done, 40);

  const denied = await handle(
    new Request("https://t2t-box.example/lebxd/app/progress", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ jobId: "lb-building", step: "tmdb", done: 41, total: 80, mac }),
    }),
    env,
    deps,
  );
  assert.equal(denied.status, 404);
});

test("a building run reads the latest count from a new progress slot, even if the stable key is cached", async () => {
  const env = envWith();
  const initData = signInitData(inventedFields());
  const cache = new Map();
  const innerGet = env.BOT_KV.get.bind(env.BOT_KV);
  env.BOT_KV.get = async (key, type) => {
    if (cache.has(key)) return cache.get(key);
    const value = await innerGet(key, type === "arrayBuffer" ? "arrayBuffer" : undefined);
    cache.set(key, value);
    return value;
  };
  await env.BOT_KV.put("lebxd:app:424242", "lb-building");
  await env.BOT_KV.put(
    "lebxd:run:lb-building",
    JSON.stringify({
      userId: "424242",
      delivery: "app",
      status: "building",
      files: [],
      githubRunId: "4242",
    }),
  );
  const jobs = {
    jobs: [
      {
        steps: [
          { name: "Fetch the app export", status: "completed", conclusion: "success" },
          { name: "Load the film cache", status: "completed", conclusion: "success" },
          { name: "Build charts and send to Telegram", status: "in_progress" },
          { name: "Publish the app charts", status: "queued" },
        ],
      },
    ],
  };
  const deps = {
    now: () => NOW_MS,
    fetch: async (url) => {
      if (String(url).includes("/actions/runs/4242/jobs")) return Response.json(jobs);
      return new Response("missing", { status: 404 });
    },
  };
  const firstMac = createHmac("sha256", TOKEN).update("lb-building\ntmdb\n12\n80").digest("hex");
  const firstStore = await handle(
    new Request("https://t2t-box.example/lebxd/app/progress", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ jobId: "lb-building", step: "tmdb", done: 12, total: 80, mac: firstMac }),
    }),
    env,
    deps,
  );
  assert.equal(firstStore.status, 200);
  const first = await handle(
    new Request("https://t2t-box.example/lebxd/app/run", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ initData, jobId: "lb-building" }),
    }),
    env,
    deps,
  );
  assert.equal((await first.json()).progress.label, "Loading TMDB details: 12/80");

  deps.now = () => NOW_MS + 2000;
  const secondMac = createHmac("sha256", TOKEN).update("lb-building\ntmdb\n40\n80").digest("hex");
  const secondStore = await handle(
    new Request("https://t2t-box.example/lebxd/app/progress", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ jobId: "lb-building", step: "tmdb", done: 40, total: 80, mac: secondMac }),
    }),
    env,
    deps,
  );
  assert.equal(secondStore.status, 200);
  cache.set("lebxd:progress:lb-building", JSON.stringify({ step: "tmdb", done: 12, total: 80 }));
  const second = await handle(
    new Request("https://t2t-box.example/lebxd/app/run", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ initData, jobId: "lb-building" }),
    }),
    env,
    deps,
  );
  const updated = await second.json();
  assert.equal(updated.progress.label, "Loading TMDB details: 40/80");
  assert.equal(updated.progress.done, 40);
  assert.equal(JSON.parse(env.BOT_KV.store.get("lebxd:progress:lb-building")).done, 40);
});

test("live progress reads job steps when the jobs list has none, and keeps a finished job on publishing", async () => {
  const env = envWith();
  const initData = signInitData(inventedFields());
  await env.BOT_KV.put(
    "lebxd:run:lb-building",
    JSON.stringify({
      userId: "424242",
      delivery: "app",
      status: "building",
      files: [],
      githubRunId: "4242",
    }),
  );
  const deps = {
    now: () => NOW_MS,
    fetch: async (url) => {
      if (String(url).includes("/actions/runs/4242/jobs")) {
        return Response.json({ jobs: [{ id: 77, status: "in_progress", steps: [] }] });
      }
      if (String(url).includes("/actions/jobs/77")) {
        return Response.json({
          id: 77,
          status: "in_progress",
          steps: [
            { name: "Install Python deps", status: "completed", conclusion: "success" },
            { name: "Fetch the app export", status: "in_progress" },
            { name: "Build charts and send to Telegram", status: "queued" },
          ],
        });
      }
      return new Response("missing", { status: 404 });
    },
  };
  const response = await handle(
    new Request("https://t2t-box.example/lebxd/app/run", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ initData, jobId: "lb-building" }),
    }),
    env,
    deps,
  );
  const payload = await response.json();
  assert.equal(payload.progress.label, "Reading the export");
  assert.ok(payload.progress.percent > 4 && payload.progress.percent < 99);

  const finished = {
    now: () => NOW_MS,
    fetch: async (url) => {
      if (String(url).includes("/actions/runs/4242/jobs")) {
        return Response.json({ jobs: [{ id: 77, status: "completed", steps: [] }] });
      }
      if (String(url).includes("/actions/jobs/77")) {
        return Response.json({ id: 77, status: "completed", steps: [] });
      }
      return new Response("missing", { status: 404 });
    },
  };
  const doneJob = await handle(
    new Request("https://t2t-box.example/lebxd/app/run", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ initData, jobId: "lb-building" }),
    }),
    env,
    finished,
  );
  const publishing = await doneJob.json();
  assert.equal(publishing.status, "building");
  assert.equal(publishing.progress.label, "Publishing the charts");
  assert.ok(publishing.progress.percent < 100);
});

test("existing webhook and health routes stay in place", async () => {
  const env = envWith();
  const health = await handle(new Request("https://t2t-box.example/health"), env, {});
  assert.equal(health.status, 200);
  const missing = await handle(new Request("https://t2t-box.example/unknown"), env, {});
  assert.equal(missing.status, 404);
});

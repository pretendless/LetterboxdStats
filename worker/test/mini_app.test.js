// Mini App shell. Every token, id, and name here is invented.
import assert from "node:assert/strict";
import { createHmac } from "node:crypto";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";
import { handle } from "../src/index.js";
import { validateInitData } from "../src/mini_app.js";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");
const TOKEN = "invented-bot-token";
const NOW_MS = Date.parse("2026-06-15T12:00:00Z");
const AUTH_DATE = Math.floor(NOW_MS / 1000) - 60;

function memoryKv() {
  const store = new Map();
  return {
    store,
    async get(key) {
      return store.has(key) ? store.get(key) : null;
    },
    async put(key, value) {
      store.set(key, value);
    },
    async delete(key) {
      store.delete(key);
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
  assert.match(html, /Scroll down for the charts\./);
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

test("existing webhook and health routes stay in place", async () => {
  const env = envWith();
  const health = await handle(new Request("https://t2t-box.example/health"), env, {});
  assert.equal(health.status, 200);
  const missing = await handle(new Request("https://t2t-box.example/unknown"), env, {});
  assert.equal(missing.status, 404);
});

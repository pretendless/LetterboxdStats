// Ordinary Chrome on a virtual screen, driven over the DevTools protocol.
// It opens two Letterboxd pages, sign-in and data export, and nothing else.
// No flag here hides automation, and nothing clicks or solves a human check.
import { spawn, spawnSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, statSync } from "node:fs";
import { createServer } from "node:net";
import { join } from "node:path";
import { setTimeout as sleep } from "node:timers/promises";

export const SITE = "https://letterboxd.com";
export const SIGN_IN_PATH = "/sign-in/";
export const EXPORT_PATH = "/settings/data/";
const CALL_MS = 5000;

/** Children get no secrets: whoever holds the window can see what Chrome can read. */
export function startProcess(command, args, { env = {}, stdio = "ignore" } = {}) {
  const child = spawn(command, args, {
    stdio,
    env: { PATH: process.env.PATH, LANG: "C.UTF-8", HOME: "/nonexistent", ...env },
  });
  child.on("error", () => {});
  return child;
}

export function freePort() {
  return new Promise((resolve, reject) => {
    const server = createServer();
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const { port } = server.address();
      server.close(() => resolve(port));
    });
  });
}

export async function until(check, timeoutMs, stepMs = 250) {
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    const value = await check();
    if (value) return value;
    if (Date.now() >= deadline) return null;
    await sleep(stepMs);
  }
}

function openCdp(url) {
  return new Promise((resolve, reject) => {
    const socket = new WebSocket(url);
    const waiting = new Map();
    const listeners = new Set();
    let nextId = 0;
    socket.onerror = () => reject(new Error("devtools"));
    socket.onclose = () => {
      for (const { fail } of waiting.values()) fail(new Error("browser closed"));
      waiting.clear();
    };
    socket.onmessage = ({ data }) => {
      const message = JSON.parse(data);
      if (!message.id) return listeners.forEach((listener) => listener(message));
      const call = waiting.get(message.id);
      waiting.delete(message.id);
      if (!call) return undefined;
      return message.error ? call.fail(new Error(message.error.message)) : call.done(message.result);
    };
    socket.onopen = () =>
      resolve({
        listeners,
        close: () => socket.close(),
        send: (method, params = {}, sessionId) =>
          new Promise((done, fail) => {
            if (socket.readyState !== WebSocket.OPEN) return fail(new Error("browser closed"));
            const id = ++nextId;
            // A page stuck in a navigation can leave a call unanswered.
            const timer = setTimeout(() => {
              waiting.delete(id);
              fail(new Error("no answer"));
            }, CALL_MS);
            const settle = (then) => (value) => (clearTimeout(timer), then(value));
            waiting.set(id, { done: settle(done), fail: settle(fail) });
            return socket.send(JSON.stringify({ id, method, params, sessionId }));
          }),
      });
  });
}

const PAGE_FACTS = `(() => {
  const nav = performance.getEntriesByType("navigation")[0];
  const text = (el) => (el.innerText || el.value || el.getAttribute("aria-label") || "").trim();
  return {
    host: location.host, path: location.pathname, title: document.title, ready: document.readyState,
    status: (nav && nav.responseStatus) || 0,
    challenge: typeof window._cf_chl_opt !== "undefined",
    password: Boolean(document.querySelector("input[type=password]")),
    exportLink: Boolean(document.querySelector('a[href*="/data/export"]')) ||
      [...document.querySelectorAll("a,button,input[type=submit]")].some((el) => /export your data/i.test(text(el))),
    embeddedCheck: [...document.querySelectorAll("iframe")].some((el) =>
      /challenges\\.cloudflare\\.com|\\/recaptcha\\/|hcaptcha\\.com/.test(el.src) && el.getBoundingClientRect().height > 30),
  };
})()`;

const CLICK_EXPORT = `(() => {
  const text = (el) => (el.innerText || el.value || el.getAttribute("aria-label") || "").trim();
  const el = document.querySelector('a[href*="/data/export"]') ||
    [...document.querySelectorAll("a,button,input[type=submit]")].find((e) => /export your data/i.test(text(e)));
  if (el) el.click();
  return Boolean(el);
})()`;

// Some builds of the page may ask to confirm in a dialog before the download starts.
const CLICK_CONFIRM = `(() => {
  const box = [...document.querySelectorAll('dialog[open],[role=dialog],[aria-modal=true]')].find((e) => e.getClientRects().length);
  const el = box && [...box.querySelectorAll("a,button,input[type=submit]")].find((e) =>
    /^(export|download)( your)?( data)?$/i.test((e.innerText || e.value || "").trim()));
  if (el) el.click();
  return Boolean(el);
})()`;

/** loading | export | sign_in | check | unknown */
export function classifyPage(facts, siteHost) {
  if (!facts) return "loading";
  if (facts.challenge || /^just a moment/i.test(facts.title)) return "check";
  if (facts.status === 403 || facts.status === 429) return "check";
  if (facts.ready === "loading") return "loading";
  if (facts.host !== siteHost) return "unknown";
  // Settings pages can hold password-change fields, so the export link is checked first.
  if (facts.path.startsWith("/settings/data") && facts.exportLink) return "export";
  if (facts.password || facts.path.startsWith("/sign-in")) return "sign_in";
  return facts.ready === "complete" ? "unknown" : "loading";
}

/** True once the browser sits on a normal site page, as it does after a sign-in. */
export function leftSignIn(url, site) {
  try {
    const { origin, pathname } = new URL(url);
    return origin === new URL(site).origin && !/^\/(sign-in|user|settings\/data|cdn-cgi)(\/|$)/.test(pathname);
  } catch {
    return false;
  }
}

export async function startBrowser({ workDir, site = SITE, chrome = "google-chrome", startUrl = "about:blank" }) {
  const children = [];
  // Waits for the exits: a dying Chrome can write its profile back after it was deleted.
  const stop = async () => {
    for (const child of children.splice(0).reverse()) {
      const gone = () => child.exitCode !== null || child.signalCode !== null || !child.pid;
      if (await until(gone, child === polite ? 5000 : 0, 50)) continue;
      child.kill("SIGKILL");
      await until(gone, 5000, 50);
    }
  };
  let polite = null;
  try {
    const screen = spawn("Xvfb", ["-displayfd", "3", "-screen", "0", "1280x800x24", "-nolisten", "tcp"], {
      stdio: ["ignore", "ignore", "ignore", "pipe"],
      env: { PATH: process.env.PATH },
    });
    screen.on("error", () => {});
    children.push(screen);
    let shown = "";
    screen.stdio[3].on("data", (chunk) => (shown += chunk));
    if (!(await until(() => shown.includes("\n"), 15_000))) throw new Error("virtual screen");
    const display = `:${shown.trim()}`;

    const home = join(workDir, "home");
    mkdirSync(home, { recursive: true, mode: 0o700 });
    const port = await freePort();
    children.push(
      startProcess(
        chrome,
        [
          `--user-data-dir=${join(workDir, "profile")}`,
          `--remote-debugging-port=${port}`,
          "--no-first-run",
          "--no-default-browser-check",
          "--password-store=basic",
          "--window-position=0,0",
          "--window-size=1280,800",
          startUrl,
        ],
        { env: { DISPLAY: display, HOME: home } },
      ),
    );
    const version = await until(async () => {
      try {
        return await (await fetch(`http://127.0.0.1:${port}/json/version`)).json();
      } catch {
        return null;
      }
    }, 30_000);
    if (!version) throw new Error("chrome did not start");
    polite = children.at(-1);
    const cdp = await openCdp(version.webSocketDebuggerUrl);
    return browserApi(cdp, { display, stop, site, workDir });
  } catch (err) {
    await stop();
    throw err;
  }
}

function browserApi(cdp, { display, stop, site, workDir }) {
  const siteHost = new URL(site).host;
  const sessions = new Map();

  async function pageTarget() {
    const { targetInfos } = await cdp.send("Target.getTargets");
    return targetInfos.find((info) => info.type === "page") || null;
  }

  async function onPage(method, params) {
    const target = (await pageTarget()) || (await cdp.send("Target.createTarget", { url: "about:blank" }));
    if (!sessions.has(target.targetId)) {
      const { sessionId } = await cdp.send("Target.attachToTarget", { targetId: target.targetId, flatten: true });
      sessions.set(target.targetId, sessionId);
    }
    return cdp.send(method, params, sessions.get(target.targetId));
  }

  async function evaluate(expression) {
    try {
      const { result } = await onPage("Runtime.evaluate", { expression, returnByValue: true, userGesture: true });
      return result ? result.value : null;
    } catch (err) {
      if (err.message === "browser closed") throw err;
      return null;
    }
  }

  const facts = () => evaluate(PAGE_FACTS);

  return {
    display,
    url: async () => ((await pageTarget()) || { url: "" }).url,
    goto: (path) => onPage("Page.navigate", { url: new URL(path, site).href }),
    cookies: async () => (await cdp.send("Storage.getCookies")).cookies,
    setCookies: (cookies) => cdp.send("Storage.setCookies", { cookies }),
    state: async () => classifyPage(await facts(), siteHost),

    /** Click the export link and wait for the file. onCheck decides whether a human may still act. */
    async downloadExport({ timeoutMs, maxBytes, waitForHuman = false }) {
      const dir = join(workDir, "download");
      mkdirSync(dir, { recursive: true, mode: 0o700 });
      const seen = { guid: "", state: "", tooLarge: false };
      const listener = ({ method, params }) => {
        if (method === "Browser.downloadWillBegin" && !seen.guid) seen.guid = params.guid;
        if (method !== "Browser.downloadProgress" || params.guid !== seen.guid) return;
        seen.state = params.state;
        if (Math.max(params.totalBytes, params.receivedBytes) > maxBytes) seen.tooLarge = true;
      };
      cdp.listeners.add(listener);
      try {
        await cdp.send("Browser.setDownloadBehavior", { behavior: "allowAndName", downloadPath: dir, eventsEnabled: true });
        if (!(await evaluate(CLICK_EXPORT))) return { ok: false, reason: "download_failed" };
        const started = Date.now();
        let confirmed = false;
        while (Date.now() - started < timeoutMs) {
          await sleep(500);
          if (seen.tooLarge) return { ok: false, reason: "too_large" };
          if (seen.state === "completed") {
            const path = join(dir, seen.guid);
            if (!existsSync(path) || !statSync(path).size) return { ok: false, reason: "download_failed" };
            return statSync(path).size > maxBytes ? { ok: false, reason: "too_large" } : { ok: true, path };
          }
          if (seen.state === "canceled") return { ok: false, reason: "download_failed" };
          if (seen.guid) continue;
          const page = await facts();
          const kind = classifyPage(page, siteHost);
          if (!waitForHuman) {
            if (kind === "check" || (page && page.embeddedCheck)) return { ok: false, reason: "blocked" };
            if (kind === "sign_in") return { ok: false, reason: "expired" };
          }
          if (!confirmed && Date.now() - started > 3000) confirmed = Boolean(await evaluate(CLICK_CONFIRM));
        }
        return { ok: false, reason: "download_failed" };
      } finally {
        cdp.listeners.delete(listener);
      }
    },

    async close() {
      await cdp.send("Browser.close").catch(() => {});
      await stop();
    },
  };
}

const CHECK_ZIP = `
import sys, zipfile
try:
    with zipfile.ZipFile(sys.argv[1]) as z:
        names = [n for n in z.namelist() if n.lower().split("/")[-1] == "diary.csv"
                 and not {"deleted", "orphaned"} & set(n.lower().split("/")[:-1])]
        ok = bool(names) and b"Watched Date" in z.open(names[0]).readline()
        ok = ok and z.testzip() is None
except Exception:
    ok = False
sys.exit(0 if ok else 3)
`;

/** A readable ZIP with a live diary.csv (not the deleted/ copy) and its date column. */
export function hasDiary(path) {
  if (readFileSync(path).subarray(0, 2).toString() !== "PK") return false;
  return spawnSync("python3", ["-c", CHECK_ZIP, path], { stdio: "ignore" }).status === 0;
}

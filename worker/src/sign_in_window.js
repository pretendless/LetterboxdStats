// Public address of the one-time sign-in window. The GitHub runner cannot take
// inbound connections, so it opens one outbound WebSocket here and this object
// pipes the owner's browser through it. Bytes are forwarded and never stored or
// logged: the Letterboxd password is typed into that remote browser.
//
// The one-time gate stays on the runner. This object does not read the link
// token, the cookie, or the screen.
import { DurableObject } from "cloudflare:workers";
import {
  WINDOW_ATTACH_SUFFIX,
  WINDOW_PATH,
  accountJobKey,
  isJobId,
  isWindowId,
} from "../../vm/letterboxd_account.js";
import { isOwner } from "../../vm/letterboxd_owners.mjs";

const MIN_SECRET = 32;
const AUTH_MS = 5000;
const SKIP = /^(connection|keep-alive|proxy-authenticate|proxy-authorization|te|trailers|transfer-encoding|upgrade|host|cf-connecting-ip|cf-ipcountry|cf-ray|cf-visitor|cdn-loop|x-forwarded-for|x-forwarded-proto|x-real-ip)$/i;

const reply = (status, body = "not found") =>
  new Response(body, { status, headers: { "cache-control": "no-store" } });

async function sameSecret(given, expected) {
  const digest = async (value) =>
    new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(String(value))));
  const [a, b] = await Promise.all([digest(given), digest(expected)]);
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a[i] ^ b[i];
  return diff === 0;
}

async function readJob(kv, jobId) {
  if (!isJobId(jobId)) return null;
  const raw = await kv.get(accountJobKey(jobId));
  if (!raw) return null;
  try {
    const job = JSON.parse(raw);
    return job && job.id === jobId ? job : null;
  } catch {
    return null;
  }
}

function windowIdOf(pathname) {
  if (!pathname.startsWith(WINDOW_PATH)) return "";
  const rest = pathname.slice(WINDOW_PATH.length);
  const id = rest.split("/")[0] || "";
  return isWindowId(id) ? id : "";
}

function localPath(pathname, windowId) {
  const prefix = `${WINDOW_PATH}${windowId}`;
  if (pathname === prefix || pathname === `${prefix}/`) return "/";
  if (pathname.startsWith(`${prefix}/`)) return pathname.slice(prefix.length) || "/";
  return "";
}

function pickedHeaders(headers) {
  const out = {};
  for (const [name, value] of headers) {
    if (!SKIP.test(name)) out[name] = value;
  }
  return out;
}

/** GET /lebxd/window/<id>/… and the runner attach socket. Other methods stay with the rest of the Worker. */
export async function handleSignInWindow(request, env) {
  if (!env.SIGN_IN_WINDOW) return reply(404);
  const url = new URL(request.url);
  const windowId = windowIdOf(url.pathname);
  if (!windowId) return reply(404);
  const id = env.SIGN_IN_WINDOW.idFromName(windowId);
  return env.SIGN_IN_WINDOW.get(id).fetch(request);
}

export class SignInWindow extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.runner = null;
    this.pending = new Map();
    this.streams = new Map();
    this.nextId = 1;
  }

  async fetch(request) {
    const url = new URL(request.url);
    const windowId = windowIdOf(url.pathname);
    if (!windowId) return reply(404);
    const path = localPath(url.pathname, windowId);
    if (path === WINDOW_ATTACH_SUFFIX) return this.acceptRunner(request, windowId);
    if (!this.runner) return reply(503, "window unavailable");
    if (request.headers.get("upgrade") === "websocket") return this.openBrowserSocket(request, path, url);
    return this.forwardHttp(request, path, url);
  }

  acceptRunner(request, windowId) {
    if (request.headers.get("upgrade") !== "websocket") return reply(426, "upgrade required");
    const pair = new WebSocketPair();
    const [client, server] = Object.values(pair);
    // Compatibility dates on or after 2026-03-17 deliver binary frames as Blob.
    server.binaryType = "arraybuffer";
    server.accept();
    let authed = false;
    const timer = setTimeout(() => {
      if (!authed) server.close(4401, "auth");
    }, AUTH_MS);
    server.addEventListener("message", async (event) => {
      if (!authed) {
        clearTimeout(timer);
        let body;
        try {
          body = JSON.parse(typeof event.data === "string" ? event.data : "");
        } catch {
          server.close(4401, "auth");
          return;
        }
        const secret = String(this.env.LEBXD_ACCOUNT_SECRET || "");
        const given = String(body && body.secret || "");
        const job = await readJob(this.env.BOT_KV, body && body.job);
        const ok =
          body &&
          body.t === "auth" &&
          body.window === windowId &&
          secret.length >= MIN_SECRET &&
          (await sameSecret(given, secret)) &&
          job &&
          job.status === "running" &&
          job.mode === "login" &&
          isOwner(job.chatId, this.env.LETTERBOXD_OWNER_IDS);
        if (!ok) {
          server.close(4401, "auth");
          return;
        }
        authed = true;
        if (this.runner && this.runner !== server) this.runner.close(4000, "replaced");
        this.runner = server;
        server.send(JSON.stringify({ t: "ready" }));
        return;
      }
      await this.fromRunner(event.data);
    });
    const drop = () => {
      clearTimeout(timer);
      if (this.runner === server) this.dropRunner();
    };
    server.addEventListener("close", drop);
    server.addEventListener("error", drop);
    return new Response(null, { status: 101, webSocket: client });
  }

  dropRunner() {
    this.runner = null;
    for (const pending of this.pending.values()) pending.fail();
    this.pending.clear();
    for (const socket of this.streams.values()) socket.close(1011, "gone");
    this.streams.clear();
  }

  async fromRunner(data) {
    if (typeof data !== "string") {
      let bytes = asBytes(data);
      if (!bytes && data && typeof data.arrayBuffer === "function") {
        bytes = new Uint8Array(await data.arrayBuffer());
      }
      if (!bytes || bytes.length < 4) return;
      const id = new DataView(bytes.buffer, bytes.byteOffset, 4).getUint32(0);
      const socket = this.streams.get(id);
      if (socket) socket.send(bytes.subarray(4));
      return;
    }
    let msg;
    try {
      msg = JSON.parse(data);
    } catch {
      return;
    }
    if (msg.t === "http") {
      const pending = this.pending.get(msg.id);
      if (!pending) return;
      pending.start(msg.status, msg.headers || {});
      return;
    }
    if (msg.t === "chunk") {
      const pending = this.pending.get(msg.id);
      if (pending) pending.push(msg.b64 || "");
      return;
    }
    if (msg.t === "end") {
      const pending = this.pending.get(msg.id);
      if (pending) pending.finish();
      this.pending.delete(msg.id);
      return;
    }
    if (msg.t === "ws-close") {
      const socket = this.streams.get(msg.id);
      if (socket) socket.close(1000, "closed");
      this.streams.delete(msg.id);
    }
  }

  async forwardHttp(request, path, url) {
    const id = this.nextId++;
    const body = request.method === "GET" || request.method === "HEAD" ? "" : await request.text();
    if (body.length > 4096) return reply(413, "too large");
    const headers = pickedHeaders(request.headers);
    headers.host = url.host;
    const done = Promise.withResolvers();
    const chunks = [];
    let started = null;
    this.pending.set(id, {
      start(status, hdrs) {
        started = { status, hdrs };
      },
      push(b64) {
        chunks.push(b64);
      },
      finish() {
        done.resolve();
      },
      fail() {
        done.reject(new Error("gone"));
      },
    });
    try {
      this.runner.send(JSON.stringify({ t: "http", id, method: request.method, path: path + url.search, headers, body }));
      await done.promise;
    } catch {
      this.pending.delete(id);
      return reply(502, "window unavailable");
    }
    this.pending.delete(id);
    if (!started) return reply(502, "window unavailable");
    const bytes = chunks.length ? concatB64(chunks) : new Uint8Array();
    const out = new Headers();
    for (const [name, value] of Object.entries(started.hdrs)) {
      if (SKIP.test(name) || name.toLowerCase() === "content-length") continue;
      for (const item of Array.isArray(value) ? value : [value]) out.append(name, item);
    }
    out.set("cache-control", "no-store");
    return new Response(bytes, { status: started.status, headers: out });
  }

  openBrowserSocket(request, path, url) {
    const id = this.nextId++;
    const pair = new WebSocketPair();
    const [client, server] = Object.values(pair);
    server.binaryType = "arraybuffer";
    server.accept();
    this.streams.set(id, server);
    const headers = pickedHeaders(request.headers);
    headers.host = url.host;
    this.runner.send(JSON.stringify({ t: "ws", id, path: path + url.search, headers }));
    server.addEventListener("message", async (event) => {
      if (!this.runner) return;
      let payload = typeof event.data === "string" ? new TextEncoder().encode(event.data) : asBytes(event.data);
      if (!payload && event.data && typeof event.data.arrayBuffer === "function") {
        payload = new Uint8Array(await event.data.arrayBuffer());
      }
      if (!payload) return;
      const frame = new Uint8Array(4 + payload.length);
      new DataView(frame.buffer).setUint32(0, id);
      frame.set(payload, 4);
      this.runner.send(frame);
    });
    const close = () => {
      this.streams.delete(id);
      if (this.runner) this.runner.send(JSON.stringify({ t: "ws-close", id }));
    };
    server.addEventListener("close", close);
    server.addEventListener("error", close);
    return new Response(null, { status: 101, webSocket: client });
  }
}

function asBytes(data) {
  if (!data) return null;
  if (data instanceof ArrayBuffer) return new Uint8Array(data);
  if (ArrayBuffer.isView(data)) return new Uint8Array(data.buffer, data.byteOffset, data.byteLength);
  return null;
}

function concatB64(parts) {
  const bins = parts.map((part) => Uint8Array.from(atob(part), (c) => c.charCodeAt(0)));
  const out = new Uint8Array(bins.reduce((n, row) => n + row.length, 0));
  let at = 0;
  for (const row of bins) {
    out.set(row, at);
    at += row.length;
  }
  return out;
}

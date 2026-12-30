// Public address for the sign-in window: one outbound WebSocket from this job to
// worker t2t-box. The workers.dev name already exists, so the link works in seconds.
// Run logs are public: print fixed words and seconds only, never the address.
import { request as httpRequest } from "node:http";
import { connect } from "node:net";
import { randomBytes } from "node:crypto";
import { WINDOW_ATTACH_SUFFIX, WINDOW_PATH, isWindowId } from "../vm/letterboxd_account.js";

const SKIP = /^(connection|keep-alive|proxy-authenticate|proxy-authorization|te|trailers|transfer-encoding|upgrade|host)$/i;

export const newWindowId = () => randomBytes(32).toString("base64url");

function attachUrl(workerUrl, windowId) {
  const url = new URL(workerUrl);
  url.protocol = url.protocol === "http:" ? "ws:" : "wss:";
  url.pathname = `${WINDOW_PATH}${windowId}${WINDOW_ATTACH_SUFFIX}`;
  url.search = "";
  url.hash = "";
  return url.href;
}

function localHeaders(headers, host) {
  const out = { host };
  for (const [name, value] of Object.entries(headers || {})) {
    if (!SKIP.test(name)) out[name] = value;
  }
  return out;
}

function b64(buf) {
  return Buffer.from(buf).toString("base64");
}

/** Serve one local gate port through the Worker. Resolves once the public /up probe matches. */
export async function openRelay(port, _workDir, options) {
  const {
    workerUrl, secret, jobId, windowId, publicBase, probe, signal,
  } = options;
  if (!workerUrl || !secret || !jobId || !isWindowId(windowId) || !publicBase) throw new Error("relay");
  const startedAt = Date.now();
  const seconds = () => Math.round((Date.now() - startedAt) / 1000);
  const host = `127.0.0.1:${port}`;
  const publicHost = new URL(workerUrl).host;
  const socket = new WebSocket(attachUrl(workerUrl, windowId));
  socket.binaryType = "arraybuffer";
  const sockets = new Map();

  const send = (data) => {
    if (socket.readyState === WebSocket.OPEN) socket.send(data);
  };

  const close = () => {
    for (const local of sockets.values()) local.destroy();
    sockets.clear();
    try {
      socket.close();
    } catch {
      // Already closed.
    }
  };
  if (signal) signal.addEventListener("abort", close, { once: true });

  const ready = Promise.withResolvers();
  socket.addEventListener("open", () => {
    send(JSON.stringify({ t: "auth", secret, job: jobId, window: windowId }));
  });
  socket.addEventListener("error", () => ready.reject(new Error("relay")));
  socket.addEventListener("close", () => ready.reject(new Error("relay")));
  socket.addEventListener("message", async (event) => {
    if (typeof event.data !== "string") {
      const bytes = Buffer.from(event.data);
      if (bytes.length < 4) return;
      const id = bytes.readUInt32BE(0);
      const local = sockets.get(id);
      if (local) local.write(encodeFrame(bytes.subarray(4)));
      return;
    }
    let msg;
    try {
      msg = JSON.parse(event.data);
    } catch {
      return;
    }
    if (msg.t === "ready") {
      ready.resolve();
      return;
    }
    if (msg.t === "http") {
      await serveHttp(msg);
      return;
    }
    if (msg.t === "ws") {
      serveWs(msg);
      return;
    }
    if (msg.t === "ws-close") {
      const local = sockets.get(msg.id);
      if (local) local.destroy();
      sockets.delete(msg.id);
    }
  });

  async function serveHttp(msg) {
    const path = String(msg.path || "/");
    if (!path.startsWith("/") || path.includes("..")) {
      send(JSON.stringify({ t: "http", id: msg.id, status: 404, headers: { "content-type": "text/plain" } }));
      send(JSON.stringify({ t: "end", id: msg.id }));
      return;
    }
    await new Promise((done) => {
      const req = httpRequest(
        { host: "127.0.0.1", port, path, method: msg.method || "GET", headers: localHeaders(msg.headers, publicHost) },
        (res) => {
          const headers = {};
          for (const [name, value] of Object.entries(res.headers)) {
            if (typeof value === "string" || Array.isArray(value)) headers[name] = value;
          }
          send(JSON.stringify({ t: "http", id: msg.id, status: res.statusCode, headers }));
          res.on("data", (chunk) => send(JSON.stringify({ t: "chunk", id: msg.id, b64: b64(chunk) })));
          res.on("end", () => {
            send(JSON.stringify({ t: "end", id: msg.id }));
            done();
          });
        },
      );
      req.on("error", () => {
        send(JSON.stringify({ t: "http", id: msg.id, status: 502, headers: { "content-type": "text/plain" } }));
        send(JSON.stringify({ t: "end", id: msg.id }));
        done();
      });
      if (msg.body) req.write(msg.body);
      req.end();
    });
  }

  function serveWs(msg) {
    const path = String(msg.path || "");
    if (path.split("?")[0] !== "/websockify") {
      send(JSON.stringify({ t: "ws-close", id: msg.id }));
      return;
    }
    const local = connect(port, "127.0.0.1", () => {
      const lines = [
        `GET ${path} HTTP/1.1`,
        `Host: ${publicHost}`,
        "Upgrade: websocket",
        "Connection: Upgrade",
      ];
      for (const [name, value] of Object.entries(msg.headers || {})) {
        if (!SKIP.test(name) && !/^host$/i.test(name)) lines.push(`${name}: ${value}`);
      }
      local.write(`${lines.join("\r\n")}\r\n\r\n`);
    });
    sockets.set(msg.id, local);
    let buf = Buffer.alloc(0);
    let headed = false;
    local.on("data", (chunk) => {
      buf = Buffer.concat([buf, chunk]);
      if (!headed) {
        const at = buf.indexOf("\r\n\r\n");
        if (at < 0) return;
        headed = true;
        buf = buf.subarray(at + 4);
      }
      while (buf.length) {
        const frame = decodeFrame(buf);
        if (!frame) break;
        buf = buf.subarray(frame.size);
        if (frame.opcode === 8) {
          send(JSON.stringify({ t: "ws-close", id: msg.id }));
          local.destroy();
          sockets.delete(msg.id);
          return;
        }
        if (frame.opcode === 1 || frame.opcode === 2) {
          const out = Buffer.alloc(4 + frame.payload.length);
          out.writeUInt32BE(msg.id, 0);
          frame.payload.copy(out, 4);
          send(new Uint8Array(out));
        } else if (frame.opcode === 9) {
          local.write(encodeFrame(frame.payload, 0x8a));
        }
      }
    });
    local.on("close", () => {
      sockets.delete(msg.id);
      send(JSON.stringify({ t: "ws-close", id: msg.id }));
    });
    local.on("error", () => local.destroy());
  }

  try {
    await Promise.race([
      ready.promise,
      new Promise((_, reject) => setTimeout(() => reject(new Error("relay")), 15_000)),
    ]);
  } catch {
    close();
    throw new Error("relay");
  }

  const publicUrl = `${String(workerUrl).replace(/\/$/, "")}${publicBase}`;
  const probePath = `${publicBase}${probe.path}`;
  const ok = await untilPublic(publicUrl, probePath, probe.body, signal);
  if (!ok) {
    close();
    throw new Error("relay");
  }
  console.log(`relay: reachable after ${seconds()} s`);
  return { url: publicUrl, close };
}

async function untilPublic(base, path, body, signal) {
  const origin = new URL(base).origin;
  for (let i = 0; i < 20; i++) {
    if (signal && signal.aborted) return false;
    try {
      const res = await fetch(`${origin}${path}`, { signal: AbortSignal.timeout(8000) });
      if (res.ok && (await res.text()) === body) return true;
    } catch {
      // The Durable Object may need a moment after the runner attaches.
    }
    await new Promise((done) => setTimeout(done, 250));
  }
  return false;
}

function encodeFrame(payload, opcode = 0x82) {
  const data = Buffer.from(payload);
  const mask = randomBytes(4);
  const masked = Buffer.alloc(data.length);
  for (let i = 0; i < data.length; i++) masked[i] = data[i] ^ mask[i % 4];
  let header;
  if (data.length < 126) {
    header = Buffer.from([opcode, 0x80 | data.length]);
  } else if (data.length < 65536) {
    header = Buffer.alloc(4);
    header[0] = opcode;
    header[1] = 0x80 | 126;
    header.writeUInt16BE(data.length, 2);
  } else {
    header = Buffer.alloc(10);
    header[0] = opcode;
    header[1] = 0x80 | 127;
    header.writeUInt32BE(0, 2);
    header.writeUInt32BE(data.length, 6);
  }
  return Buffer.concat([header, mask, masked]);
}

function decodeFrame(buf) {
  if (buf.length < 2) return null;
  const opcode = buf[0] & 0x0f;
  const masked = Boolean(buf[1] & 0x80);
  let len = buf[1] & 0x7f;
  let at = 2;
  if (len === 126) {
    if (buf.length < 4) return null;
    len = buf.readUInt16BE(2);
    at = 4;
  } else if (len === 127) {
    if (buf.length < 10) return null;
    if (buf.readUInt32BE(2) !== 0) return null;
    len = buf.readUInt32BE(6);
    at = 10;
  }
  const maskLen = masked ? 4 : 0;
  if (buf.length < at + maskLen + len) return null;
  let payload = buf.subarray(at + maskLen, at + maskLen + len);
  if (masked) {
    const mask = buf.subarray(at, at + 4);
    payload = Buffer.from(payload.map((byte, i) => byte ^ mask[i % 4]));
  }
  return { opcode, payload, size: at + maskLen + len };
}

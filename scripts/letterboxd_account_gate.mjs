// One-time door in front of noVNC. The public address exposes only this server.
//
// The token sits in the URL fragment, which browsers never send: link previews, the
// tunnel and access logs do not see it. A button press POSTs it once, and the first
// valid POST gets the only cookie that can reach the screen.
import { createServer, request as httpRequest } from "node:http";
import { connect } from "node:net";
import { createHash, randomBytes, timingSafeEqual } from "node:crypto";

const COOKIE = "__Host-lebxd";
const STATIC = /^\/(vnc\.html|package\.json|(app|core|vendor)\/[A-Za-z0-9_./-]+)$/;

const viewPath = (base) => {
  const path = `${base.replace(/^\//, "")}${base ? "/" : ""}websockify`;
  return `${base}/vnc.html?autoconnect=1&reconnect=1&resize=scale&path=${path}`;
};

const secret = () => randomBytes(32).toString("base64url");
const same = (a, b) => {
  const digest = (value) => createHash("sha256").update(String(value)).digest();
  return timingSafeEqual(digest(a), digest(b));
};

const landing = (nonce, base) => `<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex">
<title>Letterboxd sign-in window</title>
<style nonce="${nonce}">
:root{color-scheme:dark}
body{margin:0;min-height:100vh;display:grid;place-items:center;background:#14181c;color:#d8e0e8;font:16px/1.5 system-ui,sans-serif}
main{max-width:26rem;margin:1.5rem;padding:2rem;background:#2c3440;border-radius:12px}
h1{margin:0 0 .75rem;font-size:1.35rem;color:#fff}
p{margin:0 0 1rem}
button{width:100%;padding:.85rem;border:0;border-radius:8px;background:#00e054;color:#14181c;font:600 1rem system-ui,sans-serif;cursor:pointer}
button:focus-visible{outline:3px solid #40bcf4;outline-offset:3px}
button:disabled{opacity:.55;cursor:default}
#note{margin:1rem 0 0;min-height:1.5em;color:#ffb066}
</style></head><body><main>
<h1>Letterboxd sign-in window</h1>
<p>This opens a remote browser on the Letterboxd sign-in page. Type your password there, not in the chat.</p>
<p>The link works once, in this browser only.</p>
<button id="open" type="button">Open the window</button>
<p id="note" role="status"></p>
</main><script nonce="${nonce}">
const token = location.hash.slice(1);
history.replaceState(null, "", ${JSON.stringify(`${base}/`)});
const button = document.getElementById("open"), note = document.getElementById("note");
const stop = (text) => { button.disabled = true; note.textContent = text; };
if (!token) stop("Open the full link from the chat.");
button.addEventListener("click", async () => {
  button.disabled = true;
  try {
    const res = await fetch(${JSON.stringify(`${base}/open`)}, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ token }) });
    if (res.ok) location.replace(${JSON.stringify(viewPath(base))});
    else stop("This link was already used or has expired. Send /login in the chat for a new one.");
  } catch { button.disabled = false; note.textContent = "No connection. Try again."; }
});
</script></body></html>`;

function cookieOf(req) {
  for (const part of String(req.headers.cookie || "").split(";")) {
    const at = part.indexOf("=");
    if (part.slice(0, at).trim() === COOKIE) return part.slice(at + 1).trim();
  }
  return "";
}

const sameOrigin = (req) => {
  try {
    return new URL(req.headers.origin).host === req.headers.host;
  } catch {
    return false;
  }
};

export function createGate({ upstreamPort, openMs, now = Date.now, publicBase = "" }) {
  const base = String(publicBase || "").replace(/\/$/, "");
  const token = secret();
  const probe = { path: "/up", body: secret() };
  // The link opens only after start(): the wait for a public address must not use up its time.
  let expiresAt = 0;
  let pass = "";
  let viewer = null;
  const allowed = (req) => Boolean(pass) && same(cookieOf(req), pass);

  const server = createServer((req, res) => {
    const nonce = randomBytes(16).toString("base64");
    res.setHeader("cache-control", "no-store");
    res.setHeader("referrer-policy", "no-referrer");
    res.setHeader("x-content-type-options", "nosniff");
    const end = (status, body = "", type = "text/plain") => {
      res.writeHead(status, { "content-type": `${type}; charset=utf-8` });
      res.end(body);
    };
    const { pathname } = new URL(req.url, "http://gate");

    if (req.method === "GET" && pathname === "/") {
      res.setHeader(
        "content-security-policy",
        `default-src 'none'; script-src 'nonce-${nonce}'; style-src 'nonce-${nonce}'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'`,
      );
      return end(200, landing(nonce, base), "text/html");
    }
    if (req.method === "GET" && pathname === probe.path) return end(200, probe.body);
    if (req.method === "POST" && pathname === "/open") {
      if (!sameOrigin(req)) return end(403);
      let raw = "";
      req.on("data", (chunk) => {
        raw += chunk;
        if (raw.length > 1024) req.destroy();
      });
      req.on("end", () => {
        let given = "";
        try {
          given = JSON.parse(raw).token;
        } catch {
          return end(400);
        }
        if (pass || now() >= expiresAt || !same(given, token)) return end(410);
        pass = secret();
        res.setHeader("set-cookie", `${COOKIE}=${pass}; Path=/; Secure; HttpOnly; SameSite=Strict`);
        return end(200);
      });
      return undefined;
    }
    if (req.method !== "GET" || !allowed(req) || !STATIC.test(pathname) || pathname.includes("..")) return end(404);
    res.setHeader("content-security-policy", "frame-ancestors 'none'");
    const upstream = httpRequest({ host: "127.0.0.1", port: upstreamPort, path: pathname }, (from) => {
      res.writeHead(from.statusCode, { "content-type": from.headers["content-type"] || "application/octet-stream" });
      from.pipe(res);
    });
    upstream.on("error", () => (res.headersSent ? res.destroy() : end(502)));
    upstream.end();
    return undefined;
  });

  server.on("upgrade", (req, socket, head) => {
    socket.on("error", () => socket.destroy());
    const { pathname } = new URL(req.url, "http://gate");
    if (pathname !== "/websockify" || !allowed(req) || !sameOrigin(req)) {
      socket.end("HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n");
      return;
    }
    // One screen at a time. A reconnect from the same browser replaces the old one.
    if (viewer) viewer.destroy();
    viewer = socket;
    const upstream = connect(upstreamPort, "127.0.0.1", () => {
      const lines = ["GET /websockify HTTP/1.1", `Host: 127.0.0.1:${upstreamPort}`];
      for (let i = 0; i < req.rawHeaders.length; i += 2) {
        if (!/^(host|cookie|origin)$/i.test(req.rawHeaders[i])) lines.push(`${req.rawHeaders[i]}: ${req.rawHeaders[i + 1]}`);
      }
      upstream.write(`${lines.join("\r\n")}\r\n\r\n`);
      if (head.length) upstream.write(head);
      socket.pipe(upstream).pipe(socket);
    });
    upstream.on("error", () => socket.destroy());
    upstream.on("close", () => socket.destroy());
    socket.on("close", () => {
      upstream.destroy();
      if (viewer === socket) viewer = null;
    });
  });

  return {
    token,
    probe,
    start: () => (expiresAt = now() + openMs),
    opened: () => Boolean(pass),
    expired: () => !pass && now() >= expiresAt,
    listen: () =>
      new Promise((resolve, reject) => {
        server.once("error", reject);
        server.listen(0, "127.0.0.1", () => resolve(server.address().port));
      }),
    close() {
      if (viewer) viewer.destroy();
      server.close();
      server.closeAllConnections();
    },
  };
}

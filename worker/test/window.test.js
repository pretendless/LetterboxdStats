// The sign-in window relay: local gate, local wrangler, public-style paths.
// Placeholder ids only. Logs must not contain the window id, token, cookie or probe.
import assert from "node:assert/strict";
import test from "node:test";
import { spawn, spawnSync } from "node:child_process";
import { createServer } from "node:http";
import { connect, createServer as createTcpServer } from "node:net";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { setTimeout as sleep } from "node:timers/promises";
import { createGate } from "../../scripts/letterboxd_account_gate.mjs";
import { newWindowId, openRelay } from "../../scripts/letterboxd_account_relay.mjs";
import { WINDOW_PATH, accountJobKey } from "../../vm/letterboxd_account.js";

const SECRET = "account-secret-account-secret-0001";
const JOB = "la-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
const OWNER = "1001";

function listen(server) {
  return new Promise((resolve) => server.listen(0, "127.0.0.1", () => resolve(server.address().port)));
}

async function waitFor(fn, ms = 20_000) {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    const value = await fn();
    if (value) return value;
    await sleep(150);
  }
  return null;
}

async function freePort() {
  const server = createServer();
  const port = await listen(server);
  await new Promise((resolve) => server.close(resolve));
  return port;
}

test("the relay serves the gate and refuses a second browser", { timeout: 60_000 }, async () => {
  const rfb = createTcpServer((socket) => socket.end("RFB 003.008\n"));
  const rfbPort = await new Promise((resolve) => rfb.listen(0, "127.0.0.1", () => resolve(rfb.address().port)));
  const webPort = await freePort();
  const missingWebsockify = spawnSync("which", ["websockify"]).status !== 0;
  const web = missingWebsockify
    ? null
    : spawn("websockify", ["--web", "/usr/share/novnc", `127.0.0.1:${webPort}`, `127.0.0.1:${rfbPort}`], { stdio: "ignore" });
  const screen = createServer((req, res) => res.end(`screen ${req.url}`));
  const screenPort = web ? webPort : await listen(screen);
  if (web) {
    const ready = await waitFor(async () => {
      try {
        return (await fetch(`http://127.0.0.1:${webPort}/vnc.html`)).ok;
      } catch {
        return false;
      }
    });
    if (!ready) throw new Error("websockify");
  }
  const windowId = newWindowId();
  const publicBase = `${WINDOW_PATH}${windowId}`;
  const gate = createGate({ upstreamPort: screenPort, openMs: 20_000, publicBase });
  const gatePort = await gate.listen();
  const persist = mkdtempSync(join(tmpdir(), "signin-window-"));
  const port = await freePort();
  const wrangler = spawn(
    "npx",
    [
      "wrangler", "dev", "--local", "--ip", "127.0.0.1", "--port", String(port),
      "--persist-to", persist,
      "--var", `LEBXD_ACCOUNT_SECRET:${SECRET}`,
      "--var", `LETTERBOXD_OWNER_IDS:${OWNER}`,
    ],
    { cwd: new URL("..", import.meta.url), stdio: ["ignore", "pipe", "pipe"], detached: true },
  );
  let log = "";
  wrangler.stdout.on("data", (chunk) => (log += chunk));
  wrangler.stderr.on("data", (chunk) => (log += chunk));
  const stop = () => {
    try {
      process.kill(-wrangler.pid, "SIGKILL");
    } catch {
      wrangler.kill("SIGKILL");
    }
    gate.close();
    screen.close();
    rfb.close();
    if (web) web.kill("SIGKILL");
    rmSync(persist, { recursive: true, force: true });
  };
  try {
    const up = await waitFor(async () => {
      try {
        return (await fetch(`http://127.0.0.1:${port}/health`, { signal: AbortSignal.timeout(1000) })).ok;
      } catch {
        return false;
      }
    });
    assert.ok(up, "wrangler did not start");
    const put = spawn(
      "npx",
      [
        "wrangler", "kv", "key", "put", accountJobKey(JOB),
        JSON.stringify({ id: JOB, chatId: OWNER, mode: "login", status: "running", createdAt: 1, runId: "1" }),
        "--binding", "BOT_KV", "--local", "--persist-to", persist,
      ],
      { cwd: new URL("..", import.meta.url), stdio: ["ignore", "pipe", "pipe"] },
    );
    const putCode = await new Promise((resolve) => put.on("close", resolve));
    assert.equal(putCode, 0, "could not seed the local job");

    const t0 = Date.now();
    const relay = await openRelay(gatePort, persist, {
      workerUrl: `http://127.0.0.1:${port}`,
      secret: SECRET,
      jobId: JOB,
      windowId,
      publicBase,
      probe: gate.probe,
    });
    assert.ok(Date.now() - t0 < 15_000, "relay was not reachable within seconds");
    gate.start();

    const origin = `http://127.0.0.1:${port}`;
    const landing = await fetch(`${origin}${publicBase}/`);
    assert.equal(landing.status, 200);
    const html = await landing.text();
    assert.match(html, /Letterboxd sign-in window/);
    assert.ok(!html.includes(gate.token));

    const open = (token) =>
      fetch(`${origin}${publicBase}/open`, {
        method: "POST",
        headers: { origin, "content-type": "application/json" },
        body: JSON.stringify({ token }),
      });
    const first = await open(gate.token);
    assert.equal(first.status, 200);
    const cookieHeader = first.headers.get("set-cookie");
    assert.match(cookieHeader, /^__Host-lebxd=/);
    const cookie = cookieHeader.split(";")[0];
    assert.equal((await open(gate.token)).status, 410, "a second browser is refused");
    const page = await fetch(`${origin}${publicBase}/vnc.html`, { headers: { cookie } });
    assert.equal(page.status, 200);
    if (!web) assert.equal(await page.text(), "screen /vnc.html");

    const denied = await fetch(`${origin}${publicBase}/vnc.html`);
    assert.equal(denied.status, 404);

    if (web) {
      const banner = await new Promise((resolve, reject) => {
        const sock = connect(port, "127.0.0.1", () => {
          sock.write(
            [
              `GET ${publicBase}/websockify HTTP/1.1`,
              `Host: 127.0.0.1:${port}`,
              "Upgrade: websocket",
              "Connection: Upgrade",
              "Sec-WebSocket-Version: 13",
              "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==",
              `Cookie: ${cookie}`,
              `Origin: ${origin}`,
              "",
              "",
            ].join("\r\n"),
          );
        });
        let buf = Buffer.alloc(0);
        sock.on("data", (chunk) => {
          buf = Buffer.concat([buf, chunk]);
          const at = buf.indexOf("\r\n\r\n");
          if (at < 0 || buf.length < at + 4) return;
          const frame = buf.subarray(at + 4);
          if (frame.length < 2) return;
          const opcode = frame[0] & 0x0f;
          let len = frame[1] & 0x7f;
          let off = 2;
          if (len === 126) {
            if (frame.length < 4) return;
            len = frame.readUInt16BE(2);
            off = 4;
          }
          if (frame.length < off + len) return;
          const text = frame.subarray(off, off + len).toString();
          sock.destroy();
          if (opcode !== 1 && opcode !== 2) reject(new Error(`websocket close ${text}`));
          else resolve(text);
        });
        sock.on("error", reject);
        setTimeout(() => reject(new Error("websocket timeout")), 5000);
      });
      assert.match(banner, /^RFB /);
    }

    relay.close();
    for (const secret of [gate.token, gate.probe.body, cookie, SECRET]) {
      assert.ok(!log.includes(secret), "wrangler log kept a secret");
    }
  } finally {
    stop();
  }
});

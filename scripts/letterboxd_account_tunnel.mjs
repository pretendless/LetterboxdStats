// A public https address for the sign-in window, returned only once it works.
//
// cloudflared prints a quick tunnel's name and registers before the name exists in public
// DNS. That gap was seconds, then 7 to 12 minutes on 2026-12-30 (cloudflare/cloudflared#1835).
// A link sent in the gap is dead, and an early lookup also leaves "not found" in caches.
// Run logs are public: print fixed words and seconds only, never the address.
import { closeSync, openSync, readFileSync } from "node:fs";
import { request } from "node:https";
import { join } from "node:path";
import { setTimeout as sleep } from "node:timers/promises";
import { REACH_MINUTES } from "../vm/letterboxd_account.js";
import { startProcess, until } from "./letterboxd_account_browser.mjs";

const RESOLVERS = ["https://cloudflare-dns.com/dns-query", "https://dns.google/resolve"];
const TUNNELS = 3;
// Cloudflare's edge can answer some requests with an error just after the name appears.
const GOOD_IN_A_ROW = 5;

/** IPv4 addresses from public DNS, or [] while any resolver that answered does not know the name. */
export async function resolvePublic(host, fetchImpl = fetch) {
  const answers = await Promise.all(
    RESOLVERS.map(async (url) => {
      try {
        const res = await fetchImpl(`${url}?name=${host}&type=A`, {
          headers: { accept: "application/dns-json" },
          signal: AbortSignal.timeout(8000),
        });
        const body = await res.json();
        return (body.Answer || []).filter((row) => row.type === 1).map((row) => row.data);
      } catch {
        return null;
      }
    }),
  );
  const known = answers.filter(Boolean);
  return known.length && known.every((list) => list.length) ? known[0] : [];
}

/** GET over the public address. Skips the local resolver, which may have cached "not found". */
export function getPublic(host, path, addresses) {
  return new Promise((resolve) => {
    const req = request(
      {
        host,
        path,
        agent: false,
        timeout: 8000,
        lookup: (_name, options, done) =>
          options.all
            ? done(null, addresses.map((address) => ({ address, family: 4 })))
            : done(null, addresses[0], 4),
      },
      (res) => {
        let body = "";
        res.setEncoding("utf8");
        res.on("data", (chunk) => {
          body += chunk;
          if (body.length > 4096) req.destroy();
        });
        res.on("end", () => resolve({ status: res.statusCode, body }));
      },
    );
    req.on("timeout", () => req.destroy());
    req.on("error", () => resolve({ status: 0, body: "" }));
    req.on("close", () => resolve({ status: 0, body: "" }));
    req.end();
  });
}

/** Starts cloudflared. host is "" when it did not register in time. */
async function startTunnel(port, workDir, binary, registerMs, signal) {
  const log = join(workDir, "tunnel.log");
  const fd = openSync(log, "w", 0o600);
  const child = startProcess(binary, ["tunnel", "--no-autoupdate", "--protocol", "http2", "--url", `http://127.0.0.1:${port}`], {
    env: { HOME: workDir },
    stdio: ["ignore", fd, fd],
  });
  closeSync(fd);
  let gone = false;
  child.on("error", () => (gone = true));
  child.on("exit", () => (gone = true));
  const close = () => child.kill("SIGKILL");
  if (signal) signal.addEventListener("abort", close, { once: true });
  const host = await until(() => {
    if (gone) return "gone";
    const text = readFileSync(log, "utf8");
    if (!text.includes("Registered tunnel connection")) return "";
    const names = [...text.matchAll(/https:\/\/([a-z0-9-]+\.trycloudflare\.com)/g)].map((row) => row[1]);
    return names.find((name) => name !== "api.trycloudflare.com");
  }, registerMs);
  return { host: host && host !== "gone" ? host : "", gone: () => gone, close };
}

/**
 * Resolves once GET probe.path on the public address returned probe.body several times in a
 * row. Throws when that does not happen within reachMs. onSlow runs once after slowMs.
 */
export async function openTunnel(port, workDir, options) {
  const {
    probe, signal, onSlow = async () => {},
    reachMs = REACH_MINUTES * 60_000, slowMs = 45_000, registerMs = 60_000, stepMs = 3000,
    binary = "cloudflared", resolve = resolvePublic, get = getPublic,
  } = options;
  const startedAt = Date.now();
  const seconds = () => Math.round((Date.now() - startedAt) / 1000);
  const over = () => Date.now() - startedAt >= reachMs || Boolean(signal && signal.aborted);
  let told = false;
  for (let i = 0; i < TUNNELS && !over(); i++) {
    const tunnel = await startTunnel(port, workDir, binary, registerMs, signal);
    console.log(tunnel.host ? `tunnel: registered after ${seconds()} s` : "tunnel: did not register");
    // Keep waiting on a live tunnel: a new one gets a new name, and its wait starts again.
    let good = 0;
    while (tunnel.host && !tunnel.gone() && !over()) {
      const addresses = await resolve(tunnel.host);
      const answer = addresses.length ? await get(tunnel.host, probe.path, addresses) : null;
      good = answer && answer.status === 200 && answer.body === probe.body ? good + 1 : 0;
      if (good >= GOOD_IN_A_ROW) {
        console.log(`tunnel: reachable after ${seconds()} s`);
        return { url: `https://${tunnel.host}`, close: tunnel.close };
      }
      if (!told && Date.now() - startedAt >= slowMs) {
        told = true;
        await onSlow().catch(() => {});
      }
      await sleep(stepMs);
    }
    tunnel.close();
    if (!over()) await sleep(stepMs);
  }
  console.log(`tunnel: not reachable after ${seconds()} s`);
  throw new Error("tunnel");
}

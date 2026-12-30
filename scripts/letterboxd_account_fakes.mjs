// Local stand-ins for tests: a Letterboxd-like site, the Telegram API, GitHub dispatch
// and the real Worker over in-memory KV. Nothing here contacts a real service.
import { createServer } from "node:http";
import { spawn, spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { randomBytes } from "node:crypto";
import { ACCOUNT_WORKFLOW } from "../vm/letterboxd_account.js";
import { handle } from "../worker/src/index.js";

export const SECRET = "account-secret-account-secret-0001";
export const SESSION_KEY = "session-key-session-key-session-key-1";

function listen(server) {
  return new Promise((resolve) => server.listen(0, "127.0.0.1", () => resolve(`http://127.0.0.1:${server.address().port}`)));
}

async function bodyOf(req) {
  const chunks = [];
  for await (const chunk of req) chunks.push(chunk);
  return Buffer.concat(chunks);
}

export function makeZip(files) {
  const dir = mkdtempSync(join(tmpdir(), "lebxd-zip-"));
  const path = join(dir, "export.zip");
  const code =
    "import json,sys,zipfile\nz=zipfile.ZipFile(sys.argv[1],'w',zipfile.ZIP_DEFLATED)\n" +
    "[z.writestr(k,v) for k,v in json.load(sys.stdin).items()]\nz.close()";
  const made = spawnSync("python3", ["-c", code, path], { input: JSON.stringify(files) });
  if (made.status !== 0) throw new Error(String(made.stderr));
  const bytes = readFileSync(path);
  rmSync(dir, { recursive: true });
  return bytes;
}

export const diaryFor = (user) =>
  "Date,Name,Year,Letterboxd URI,Rating,Rewatch,Tags,Watched Date\n" +
  `2026-01-02,Film of ${user},2001,https://example.invalid/1,4,,,2026-01-01\n`;

const page = (title, body) => `<!doctype html><title>${title}</title>
<style>body{font:18px system-ui;background:#14181c;color:#d8e0e8;padding:40px}input,button,a{font:18px system-ui;padding:8px;margin:6px 0;display:block}a{color:#40bcf4}</style>${body}
<script>
// Tells a test that this page is painted and has the keyboard.
const ready = () => document.hasFocus() && document.activeElement !== document.body ? fetch("/ready") : setTimeout(ready, 50);
requestAnimationFrame(() => setTimeout(ready, 0));
</script>`;

/** Paths and cookie names follow what is publicly known of the site. The real markup may differ. */
export async function fakeSite({ users }) {
  const sessions = new Map();
  const site = {
    visits: [],
    ready: false,
    check: false, // every page asks for a human check
    download: "ok", // ok | error | no_diary | hang
    confirm: false,
    moreDiary: "", // rows added to every diary.csv
    sessions,
  };
  const server = createServer(async (req, res) => {
    const { pathname } = new URL(req.url, "http://site");
    if (pathname === "/favicon.ico") return res.writeHead(404).end();
    if (pathname === "/ready") {
      site.ready = true;
      return res.writeHead(204).end();
    }
    site.visits.push(`${req.method} ${pathname}`);
    const cookies = Object.fromEntries(
      String(req.headers.cookie || "").split(/;\s*/).filter(Boolean).map((part) => part.split(/=(.*)/s).slice(0, 2)),
    );
    const user = sessions.get(cookies["letterboxd.user.CURRENT"]);
    const html = (body, title = "Fake site", status = 200) =>
      res.writeHead(status, { "content-type": "text/html; charset=utf-8" }).end(page(title, body));
    const go = (to, headers = {}) => res.writeHead(302, { location: to, ...headers }).end();

    if (site.check && cookies.cf_clearance !== "human") {
      return html(
        `<h2>Verify you are human</h2><button autofocus onclick="document.cookie='cf_clearance=human;path=/';location.reload()">I am human</button>` +
          "<script>window._cf_chl_opt={}</script>",
        "Just a moment...",
        403,
      );
    }
    if (pathname === "/sign-in/") {
      return html(
        `<h2>Fake Letterboxd sign-in</h2><form method="post" action="/user/login.do">
<input name="username" placeholder="Username" autofocus><input name="password" type="password" placeholder="Password">
<button>Sign in</button></form>`,
        "Sign in",
      );
    }
    if (pathname === "/user/login.do") {
      const form = new URLSearchParams((await bodyOf(req)).toString());
      if (users[form.get("username")] !== form.get("password")) return go("/sign-in/");
      const id = randomBytes(12).toString("hex");
      sessions.set(id, form.get("username"));
      return go("/", {
        "set-cookie": [
          `letterboxd.user.CURRENT=${id}; Path=/; HttpOnly`,
          `letterboxd.signed.in.as=${form.get("username")}; Path=/`,
          "__cf_bm=not-to-be-kept; Path=/",
        ],
      });
    }
    if (pathname === "/") return html(`<h2>Home of ${user || "a guest"}</h2>`, "Home");
    if (pathname === "/settings/data/") {
      if (!user) return go("/sign-in/");
      const link = '<a href="/data/export/">Export your data</a>';
      return html(
        `<h2>Import &amp; Export</h2><form hidden><input type="password"></form>` +
          (site.confirm
            ? `<button onclick="document.querySelector('dialog').showModal()">Export your data</button><dialog><a href="/data/export/">Export</a></dialog>`
            : link),
        "Settings",
      );
    }
    if (pathname === "/data/export/") {
      if (!user) return go("/sign-in/");
      if (site.download === "error") return html("<h2>Server error</h2>", "Error", 500);
      if (site.download === "hang") return undefined;
      const files =
        site.download === "no_diary"
          ? { "ratings.csv": "Date,Name\n", "deleted/diary.csv": diaryFor(user) }
          : { "profile.csv": `Date Joined,Username\n2020-01-01,${user}\n`, "diary.csv": diaryFor(user) + site.moreDiary, "ratings.csv": "Date,Name,Year,Letterboxd URI,Rating\n", "watched.csv": "Date,Name,Year,Letterboxd URI\n" };
      return res
        .writeHead(200, { "content-type": "application/zip", "content-disposition": `attachment; filename="letterboxd-${user}.zip"` })
        .end(makeZip(files));
    }
    return html("<h2>Not found</h2>", "Not found", 404);
  });
  site.url = await listen(server);
  site.close = () => (server.closeAllConnections(), server.close());
  return site;
}

/** Records every Telegram call from both the Worker and the job. */
export async function fakeTelegram() {
  const tg = { calls: [], zips: new Map() };
  let nextId = 100;
  tg.receive = (method, params) => {
    const row = { method, chatId: String(params.chat_id), ...params, message_id: ++nextId };
    if (method === "deleteMessage") row.deleted = params.message_id;
    tg.calls.push(row);
    return row;
  };
  const server = createServer(async (req, res) => {
    const method = req.url.split("/").pop();
    const raw = await bodyOf(req);
    let result;
    if (/multipart/.test(req.headers["content-type"])) {
      const form = await new Response(raw, { headers: { "content-type": req.headers["content-type"] } }).formData();
      const fileId = `BQAC${randomBytes(12).toString("hex")}`;
      tg.zips.set(fileId, Buffer.from(await form.get("document").arrayBuffer()));
      const row = tg.receive(method, { chat_id: form.get("chat_id"), caption: form.get("caption"), file_id: fileId });
      result = { message_id: row.message_id, document: { file_id: fileId } };
    } else {
      result = { message_id: tg.receive(method, JSON.parse(raw)).message_id };
    }
    res.writeHead(200, { "content-type": "application/json" }).end(JSON.stringify({ ok: true, result }));
  });
  tg.url = await listen(server);
  tg.close = () => (server.closeAllConnections(), server.close());
  tg.texts = (chatId) => tg.calls.filter((row) => row.chatId === String(chatId) && row.text).map((row) => row.text);
  return tg;
}

const FAKE_D1 = `
import glob, json, sqlite3, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
con = sqlite3.connect(":memory:", isolation_level=None)
con.row_factory = sqlite3.Row
for path in sorted(glob.glob(sys.argv[1] + "/*.sql")):
    con.executescript(open(path, encoding="utf-8").read())
class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        params = {str(n): v for n, v in enumerate(body["params"], 1)}
        rows = [dict(r) for r in con.execute(body["sql"], params).fetchall()]
        out = json.dumps({"success": True, "result": [{"results": rows}]}).encode()
        self.send_response(200)
        self.send_header("content-length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)
    def log_message(self, *args):
        pass
server = HTTPServer(("127.0.0.1", 0), Handler)
print(server.server_port, flush=True)
server.serve_forever()
`;

/** The D1 HTTP API over SQLite. A separate process: letterboxd_history.mjs blocks this one. */
export async function fakeD1() {
  const child = spawn("python3", ["-c", FAKE_D1, join(import.meta.dirname, "../db/migrations")], {
    stdio: ["ignore", "pipe", "inherit"],
  });
  const port = await new Promise((resolve, reject) => {
    child.stdout.once("data", (chunk) => resolve(String(chunk).trim()));
    child.once("exit", () => reject(new Error("fake D1 did not start")));
  });
  return { url: `http://127.0.0.1:${port}`, close: () => child.kill() };
}

/** The real Worker behind HTTP, with owners' commands sent as Telegram updates. */
export async function realWorker({ owners, loginChats, tg }) {
  const store = new Map();
  const jobs = [];
  const dispatched = [];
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
    LETTERBOXD_OWNER_IDS: owners.join(","),
    LOGIN_CHAT_IDS: loginChats.join(","),
  };
  const deps = {
    sendMessage: async (_env, chat_id, text, extra) => tg.receive("sendMessage", { chat_id, text, ...extra }),
    editMessage: async (_env, chat_id, message_id, text) => tg.receive("editMessageText", { chat_id, text }),
    sleep: async () => {},
    sendDocument: async (_env, chat_id, file_id) => tg.receive("sendDocument", { chat_id, file_id }),
    deleteMessage: async (_env, chat_id, id) => tg.receive("deleteMessage", { chat_id, message_id: id }),
    fetch: async (url, init) => {
      const workflow = /\/workflows\/([^/]+)\/dispatches$/.exec(String(url));
      if (workflow) {
        const { inputs } = JSON.parse(init.body);
        dispatched.push({ workflow: workflow[1], inputs });
        if (workflow[1] === ACCOUNT_WORKFLOW) jobs.push(inputs.job_id);
      }
      return new Response(null, { status: String(url).endsWith("/cancel") ? 202 : 204 });
    },
  };
  const server = createServer(async (req, res) => {
    const out = await handle(
      new Request(`https://worker.example${req.url}`, { method: req.method, headers: req.headers, body: await bodyOf(req) }),
      env,
      deps,
    );
    res.writeHead(out.status, Object.fromEntries(out.headers)).end(await out.text());
  });
  const url = await listen(server);
  return {
    url, env, store, jobs, dispatched,
    close: () => (server.closeAllConnections(), server.close()),
    say: (id, text) =>
      fetch(`${url}/lebxd`, {
        method: "POST",
        headers: { "X-Telegram-Bot-Api-Secret-Token": "webhook-secret" },
        body: JSON.stringify({ message: { message_id: 7, chat: { id, type: "private" }, from: { id }, text } }),
      }),
  };
}

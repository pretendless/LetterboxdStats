#!/usr/bin/env python3
"""The library from the owner's previous run, as the chart step of letterboxd.yml gets it.

Runs the real steps of the workflow file, in its order and with its conditions, up to the
chart step. D1, Telegram and the feed are local. All data is made up.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import sqlite3
import subprocess
import time
import zipfile
from pathlib import Path

import letterboxd_history as h
import letterboxd_rss_poll as p
from test_letterboxd_history import ANN, BOB, D1, D2, D3, EVE, TMP, Library, ann
from test_letterboxd_rss import item
from test_letterboxd_rss_poll import Database, feed, reply, serve
from test_letterboxd_rss_store import LocalDb, at

ROOT = Path(__file__).resolve().parent.parent
CHARTS = "Build charts and send to Telegram"
KEEP = "Keep the previous library"
API = f"http://127.0.0.1:{serve(Database)}"
SECRETS = {
    "LETTERBOXD_OWNER_IDS": f"{ANN},{BOB}", "LEBXDBOT_TOKEN": "bot-secret", "TMDB_BEARER_TOKEN": "tmdb-secret",
    "CLOUDFLARE_API_TOKEN": "cf-secret", "CLOUDFLARE_ACCOUNT_ID": "acc",
}
# Everything these steps may print. The logs are public.
WORDS = re.compile(
    r"(::error::)?library history: (baseline|compared|repeated|older|not compared|rebuilt|previous library kept|"
    r"no previous library|failed \((nothing saved|database: [a-z0-9 ]+|CLOUDFLARE_API_TOKEN is missing)\))|"
    r"feed check: (saved(, possible gap)?|no export saved|read \(ok\)|failed \(http 500\))|"
    r"film cache: (loaded [\w ,]+|failed \(CLOUDFLARE_API_TOKEN is missing\))"
)
# Telegram for the Node steps: serves $TEST_ZIP and notes every message.
TELEGRAM = TMP / "telegram.mjs"
TELEGRAM.write_text("""
import { appendFileSync, readFileSync } from "node:fs";
globalThis.fetch = async (url, init) => {
  if (url.endsWith("/getFile")) return Response.json({ ok: true, result: { file_path: "documents/f.zip" } });
  if (url.includes("/file/")) return new Response(readFileSync(process.env.TEST_ZIP));
  if (String(url).includes("/lebxd/app/progress")) return Response.json({ ok: true });
  appendFileSync(process.env.TEST_CHAT, JSON.stringify(JSON.parse(init.body).text) + "\\n");
  return Response.json({ ok: true, result: {} });
};
""", encoding="utf-8")


def workflow_steps():
    """[(name, {key: value}, {env name: value})] of letterboxd.yml, for the YAML it uses."""
    text = (ROOT / ".github/workflows/letterboxd.yml").read_text(encoding="utf-8")
    out = []
    for block in re.split(r"^ {6}- ", text, flags=re.M)[1:]:
        lines = [line for line in block.splitlines() if not line.lstrip().startswith("#")]
        pairs = [re.fullmatch(r"( *)([\w-]+): ?(.*)", line) for line in lines]
        keys = {m[2]: m[3] for m in pairs if m and len(m[1]) in (0, 8)}
        env = {m[2]: m[3] for m in pairs if m and len(m[1]) == 10} if "env" in keys else {}
        out.append((keys.get("name", ""), keys, env))
    return out


class Run:
    """One run of the job. before and after: the libraries of the chart step, or None."""

    def __init__(self, db, source=None, chat=ANN, *, skip=(), secrets=SECRETS, test=False):
        """source: the ZIP that was sent, or None for /charts. test: /test, the export against RSS."""
        Database.db = db
        self.folder = TMP / f"run-{len(list(TMP.iterdir()))}"
        self.folder.mkdir()
        kind = "test" if test else ("zip" if source else "library")
        self.inputs = {"chat_id": chat, "file_id": "F" if source else "", "source": kind}
        self.secrets, self.outputs, self.results, self.log = secrets, {}, {}, ""
        self.files = {name: self.folder / name for name in ("event.json", "output", "chat")}
        self.files["event.json"].write_text(json.dumps({"inputs": self.inputs}))
        self.files["chat"].touch()
        self.zip, self.charts, self.failed = source, None, False
        steps = workflow_steps()
        order = [name for name, *_ in steps]
        for name, keys, env in steps[order.index("Check for an owner export"): order.index(CHARTS) + 1]:
            if name in skip or not self.value(keys.get("if", "true")):
                continue
            env = {k: self.text(v) for k, v in env.items()}
            if name == CHARTS:
                self.charts = env
                break
            ok = self.step(keys, env)
            self.results[name] = ok
            if not ok and keys.get("continue-on-error") != "true":
                self.failed = True
                break
        self.chat = [json.loads(line) for line in self.files["chat"].read_text().splitlines()]
        assert all(WORDS.fullmatch(line) for line in self.log.splitlines()), self.log
        env = self.charts or {}
        self.before = self.read(env.get("PREVIOUS_LIBRARY_ZIP"))
        self.after = self.read(env.get("LIBRARY_ZIP") or source) if self.charts else None

    def value(self, expression):
        """A GitHub expression, for the few operators the file uses."""
        code = expression.replace("&&", " and ").replace("||", " or ")
        code = re.sub(r"steps\.(\w+)\.(outputs\.\w+|outcome)", r"step('\1', '\2')", code)
        code = re.sub(r"(inputs|secrets)\.(\w+)", r"\1.get('\2', '')", code)
        names = {
            "step": lambda id_, what: self.outputs.get(id_, {}).get(what.removeprefix("outputs."), ""),
            "inputs": self.inputs, "secrets": self.secrets, "true": True,
        }
        return eval(code, {"__builtins__": {}}, names)  # noqa: S307 - our own workflow file

    def text(self, value):
        return re.sub(r"\$\{\{ (.*?) \}\}", lambda m: str(self.value(m[1])), value)

    def step(self, keys, env):
        output = self.files["output"]
        output.write_text("")
        env = {
            "PATH": os.environ["PATH"], "RUNNER_TEMP": str(self.folder), "GITHUB_OUTPUT": str(output),
            "GITHUB_EVENT_PATH": str(self.files["event.json"]), "NODE_OPTIONS": f"--import={TELEGRAM}",
            "TEST_ZIP": str(self.zip or ""), "TEST_CHAT": str(self.files["chat"]), "LETTERBOXD_D1_API": API, **env,
        }
        if keys["run"].endswith("letterboxd_rss_poll.py fetch"):  # in this process, where the feed server is
            with contextlib.redirect_stdout(io.StringIO()) as log:
                p.run("fetch", env)
            self.log += log.getvalue()
            ok = True
        else:
            done = subprocess.run(keys["run"].split(), cwd=ROOT, env=env, text=True, capture_output=True)
            self.log += done.stdout + done.stderr
            ok = done.returncode == 0
        if "id" in keys:
            pairs = dict(line.split("=", 1) for line in output.read_text().splitlines())
            self.outputs[keys["id"]] = {**pairs, "outcome": "success" if ok else "failure"}
        return ok

    @staticmethod
    def read(path):
        if not path:
            return None
        with zipfile.ZipFile(path) as zf:
            return {kind: h._items(kind, h._rows(zf, member)) for kind, member in h.FILES.items()}

    @property
    def as_of(self):
        return json.loads(Path(self.charts["PREVIOUS_LIBRARY_ZIP"]).with_name("info.json").read_text())["as_of"]


def new_db():
    db = LocalDb(migrate=False)
    db.con = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
    db.con.row_factory = sqlite3.Row
    h.migrate(db)
    return db


def names(state, kind="film"):
    return {i.name for i in state[kind].values()}


def nothing_before(run):
    assert run.charts and run.charts["PREVIOUS_LIBRARY_ZIP"] == "" and run.before is None


NEW = item(7, "Secret New Film", "2026-12-21", at(21), rating="5")


def test_every_case_of_an_owner():
    db, lib = new_db(), ann()
    first = Run(db, lib.zip(D1))
    nothing_before(first)
    assert first.results[KEEP] and "library history: no previous library\n" in first.log
    assert not list(first.folder.glob("library-before-*"))

    # A new full ZIP: also what only an export shows, such as a rating without a diary entry.
    lib.ratings["b"]["Rating"] = "5"
    lib.film("u", "Only Marked Watched", 2010, "2")
    old, second_zip = lib.zip((2026, 12, 5, 9, 0, 0)), lib.zip(D2)
    second = Run(db, second_zip)
    assert second.before == first.after != second.after and second.as_of == "2026-12-01T09:00:00"
    assert "Only Marked Watched" in names(second.after) - names(second.before)

    # /test: the export against the feed, and the next /charts still starts from the last run.
    feed(NEW)
    stored = db.dump()
    probe = Run(db, test=True)
    assert probe.before == second.after and probe.as_of == "2026-12-20T09:00:00"
    assert names(probe.after) - names(probe.before) == {"Secret New Film"}
    assert any("Added since the export: <b>1</b>" in text for text in probe.chat)
    assert not any("Added since the check:" in text for text in probe.chat)
    assert db.dump() == stored
    again = Run(db, test=True)
    assert again.before == probe.before and again.after == probe.after and db.dump() == stored
    assert any("Added since the export: <b>1</b>" in text for text in again.chat)

    # /charts: the feed is saved after the previous library was read.
    third = Run(db)
    assert third.before == second.after and third.as_of == "2026-12-20T09:00:00"
    assert names(third.after) - names(third.before) == {"Secret New Film"}
    assert any("Added since the check: <b>1</b>" in text for text in third.chat)
    assert not any("Added since the export:" in text for text in third.chat)

    stored = db.dump()
    later = Run(db, test=True)
    assert later.before == second.after and later.after == third.after
    assert later.as_of == "2026-12-20T09:00:00" and db.dump() == stored
    assert any("Added since the export: <b>1</b>" in text for text in later.chat)

    # Nothing new, then no answer from the feed: both libraries are the same.
    time.sleep(1)  # Checks are timed in whole seconds, and a second one within a second is ignored.
    fourth = Run(db)
    assert fourth.before == fourth.after == third.after
    assert any("Added since the check: <b>0</b>" in text for text in fourth.chat)
    [checked] = db.con.execute("SELECT checked_at FROM owner_feed").fetchone()
    assert fourth.as_of < checked[:19] and fourth.as_of > third.as_of
    reply(500)
    fifth = Run(db)
    assert fifth.before == fifth.after == third.after and fifth.as_of == checked[:19]

    # Repeated, older and someone else's ZIPs are charted as before, with nothing to compare.
    stored = db.dump()
    bob = Library("bob")
    bob.film("x", "Bob Secret", 1999, "2")
    bob.entry("k", "x", "2026-03-01", "2")
    for path, status in ((second_zip, "repeated"), (old, "older"), (bob.zip(D3), "not compared")):
        run = Run(db, path)
        nothing_before(run)
        assert f"library history: {status}\n" in run.log and db.dump() == stored

    # The next full ZIP is compared with the previous full export. Stored RSS stays out.
    lib.film("n", "Secret New Film", 2001, "5")
    lib.film("z", "Last", 2020, "1")
    del lib.watched["d"]
    last = Run(db, lib.zip(D3))
    assert last.before == second.after and last.before != third.after
    assert last.as_of == "2026-12-20T09:00:00"
    assert "Secret New Film" not in names(last.before) and "Secret New Film" in names(last.after)
    assert names(last.after) - names(last.before) == {"Last", "Secret New Film"}
    assert names(last.before) - names(last.after) == {"Delta"}
    assert any("Secret New Film" in text for text in last.chat)

    # After /forget there is nothing: /charts ends without charts, as before, and a ZIP is the first one.
    assert h.forget(db, ANN)
    empty = Run(db)
    assert empty.failed and empty.charts is None and empty.results[KEEP]
    nothing_before(Run(db, lib.zip(D3)))


def test_a_zip_run_ignores_stored_rss_and_compares_the_two_exports():
    """A ZIP upload charts that ZIP and compares it with the previous full export.

    Stored RSS rows stay in D1 for STATS and /charts. They are not merged into the ZIP
    charts, the previous library, or the comparison. After the new ZIP is saved, a later
    ZIP still sees only the exports. /charts still adds the feed.
    """
    db, lib = new_db(), ann()
    first_zip = lib.zip(D1)
    first = Run(db, first_zip)
    nothing_before(first)
    assert names(first.after) == names(h.read_snapshot(first_zip).state)

    feed(NEW)
    charts = Run(db)
    assert names(charts.after) - names(charts.before) == {"Secret New Film"}
    stored = db.dump()
    assert stored

    lib.ratings["b"]["Rating"] = "5"
    second_zip = lib.zip(D2)
    zip_run = Run(db, second_zip)
    assert zip_run.before == first.after
    assert zip_run.after == zip_run.read(second_zip)
    assert "Secret New Film" not in names(zip_run.before)
    assert "Secret New Film" not in names(zip_run.after)
    assert zip_run.as_of == "2026-12-01T09:00:00"
    assert any("Library comparison" in text for text in zip_run.chat)
    assert not any("Secret New Film" in text for text in zip_run.chat)
    assert not any("Added since" in text for text in zip_run.chat)
    assert db.dump() != stored

    later_zip = lib.zip(D3)
    later = Run(db, later_zip)
    assert later.before == zip_run.after
    assert "Secret New Film" not in names(later.before)
    assert "Secret New Film" not in names(later.after)
    assert later.after == later.read(later_zip)

    again = Run(db)
    assert "Secret New Film" in names(again.after)
    assert any("Added since the check:" in text for text in again.chat)


def test_nobody_else_is_affected():
    db = new_db()
    Run(db, ann().zip(D1))
    db.sent.clear()
    for chat, secrets in ((EVE, SECRETS), ("-1001", SECRETS), (ANN, {**SECRETS, "LETTERBOXD_OWNER_IDS": ""})):
        run = Run(db, ann().zip(D2), chat, secrets=secrets)
        nothing_before(run)
        assert run.results.keys() == {
            "Check for an owner export", "Fetch the app export", "Load the film cache",
        } and run.chat == []
    assert not [sql for sql in db.sent if "owner_" in sql]
    # The other owner gets a library of their own.
    bob = Library("bob")
    bob.film("x", "Bob Secret", 1999, "2")
    bob.entry("k", "x", "2026-03-01", "2")
    nothing_before(Run(db, bob.zip(D1), BOB))
    assert names(Run(db, bob.zip(D2), BOB).before) == {"Bob Secret"}


def same_run(one, other):
    """The same charts and the same chat, apart from the path of the previous library and of the files."""
    def comparable(run):
        env = {k: bool(v) if k == "LIBRARY_ZIP" else v for k, v in run.charts.items() if k != "PREVIOUS_LIBRARY_ZIP"}
        return run.after, run.chat, env, run.failed
    assert comparable(one) == comparable(other)
    assert one.chat


def test_a_failure_changes_nothing_else():
    def broken(only_first):
        """D1 fails, for the first step that reads the library or for every statement of the comparison."""
        def hook(sql):
            if "FROM owner_export " in sql and "zip_sha256" in sql:
                if only_first:
                    db.hook = None
                    raise h.DbError("http 400")
            elif not only_first and sql.startswith("INSERT"):
                raise h.DbError("http 400")
        return hook

    lib = ann()
    first_zip = lib.zip(D1)
    lib.film("n", "New", 2026, "5")
    second_zip = lib.zip(D2)
    for source in (second_zip, None):
        runs = []
        for skip, hook in ((), None), ((KEEP,), None), ((), broken(True)):
            db = new_db()
            Run(db, first_zip)
            feed(NEW)
            db.hook = hook
            runs.append(Run(db, source, skip=skip))
        kept, skipped, failed = runs
        assert kept.before and kept.results[KEEP]
        assert failed.results[KEEP] is False and "library history: failed (database: http 400)" in failed.log
        assert not list(failed.folder.glob("library-before-*"))
        for run in (skipped, failed):
            nothing_before(run)
            # The minute of the check is in the message of /charts.
            for r in (kept, run):
                r.chat = [re.sub(r"\d\d:\d\d UTC", "", text) for text in r.chat]
            same_run(kept, run)

    # The comparison failed, so nobody knows whose ZIP it is.
    db = new_db()
    Run(db, first_zip)
    db.hook = broken(False)
    run = Run(db, second_zip)
    assert run.results[KEEP] and not run.results["Compare the export with the previous one"]
    nothing_before(run)

    # A missing secret.
    run = Run(new_db(), first_zip, secrets={**SECRETS, "CLOUDFLARE_API_TOKEN": ""})
    assert run.results[KEEP] is False
    nothing_before(run)


def test_the_chart_step_gets_no_key():
    db = new_db()
    Run(db, ann().zip(D1))
    feed(NEW)
    run = Run(db)
    assert run.before and not {"cf-secret", "acc", SECRETS["LETTERBOXD_OWNER_IDS"]} & set(run.charts.values())
    # The folder that the step leaves for it has the library, its date, and no account name.
    folder = Path(run.charts["PREVIOUS_LIBRARY_ZIP"]).parent
    assert folder.parent == run.folder and sorted(f.name for f in folder.iterdir()) == ["export.zip", "info.json"]
    with zipfile.ZipFile(folder / "export.zip") as zf:
        assert sorted(zf.namelist()) == sorted(h.FILES.values())


def main() -> int:
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
    print("test_letterboxd_previous: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

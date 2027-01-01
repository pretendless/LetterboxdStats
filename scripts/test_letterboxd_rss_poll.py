#!/usr/bin/env python3
"""The steps of an RSS check, against a local feed server and a local D1. All data is made up."""

from __future__ import annotations

import contextlib
import csv
import io
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import letterboxd_history as h
import letterboxd_rss_poll as p
import letterboxd_rss_store as s
from test_letterboxd_rss import item, xml
from test_letterboxd_rss_store import ANN, BOB, EXPORT, FEED, LIB, LocalDb, at, export, library

SCRIPTS = Path(__file__).resolve().parent
TMP = Path(tempfile.mkdtemp())
OWNERS = {"LETTERBOXD_OWNER_IDS": f"{ANN},{BOB}"}
ALPHA = item(1, "Alpha", "2026-12-18", at(18), rating="4")
BETA = item(2, "Beta", "2026-12-21", at(21), rating="2.5", like=True, review="<p>Private words.</p>")
WORDS = re.compile(
    r"(::error::)?(feed check|library history): (read \(ok\)|(refused|missing|failed|limited) \((http \d{3}|[a-z ]+)\)|saved(, possible gap)?|"
    r"stopped( before)?|waiting for the time in retry-after|no export saved|no diary entries|not set up|nothing to add to|older copy, nothing saved|"
    r"rebuilt|failed \(database: [a-z ]+\))"
)


class Site(BaseHTTPRequestHandler):
    """The feed server. answer(request) writes the response."""

    requests: list = []
    answer = None

    def do_GET(self):  # noqa: N802
        self.requests.append((self.path, dict(self.headers)))
        with contextlib.suppress(OSError):
            type(self).answer(self)

    def log_message(self, *args):
        pass


def serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server.server_port


PORT = serve(Site)
p.connect = lambda: HTTPConnection("127.0.0.1", PORT, timeout=p.TIMEOUT_S)


def reply(status=200, body=b"", **headers):
    def answer(request):
        request.send_response(status)
        for name, value in {"content-length": len(body), **headers}.items():
            request.send_header(name.replace("_", "-"), str(value))
        request.end_headers()
        request.wfile.write(body)

    Site.answer = answer
    Site.requests.clear()


def feed(*items, **headers):
    reply(200, xml(*items), **headers)


def quiet(action, *args, **kwargs):
    """Run it and check that the public log has fixed words only. (result, log lines)."""
    log = io.StringIO()
    with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
        out = action(*args, **kwargs)
    lines = log.getvalue().splitlines()
    assert all(WORDS.fullmatch(line) for line in lines), lines
    return out, [line.partition(": ")[2] for line in lines]


def check(db, owner=ANN, now=None):
    """All three steps for this owner. (log lines, whether the feed was read). now replaces the clock."""
    target, log = quiet(p.find_target, db, owner, now)
    if not target:
        return log, False
    real = datetime.now(timezone.utc)
    result, more = quiet(p.fetch_result, target)
    for key in ("fresh", "retry_at"):
        if now and result[key]:
            result[key] = (datetime.fromisoformat(result[key]) - real.replace(microsecond=0) + now).isoformat()
    result = json.loads(json.dumps(result))  # as the file between two steps
    read, last = quiet(p.save, db, result)
    return log + more + last, read


def text_of(db, read=True, now=None, owner=ANN, *, added=0, since_export=False):
    return p.freshness(s.load(db, owner), read, now, since_export=since_export, added=added)


def start():
    db = LocalDb()
    export(db, LIB, at(20))
    return db


def rebuild(db, owner=ANN):
    """(message, {file: rows}) of /charts."""
    path = TMP / "library.zip"
    (status, [text]), _ = quiet(h.run, "rebuild", {**OWNERS, "CHAT_ID": owner, "RUNNER_TEMP": str(TMP)}, path, db)
    assert status == "rebuilt", status
    with zipfile.ZipFile(path) as zf:
        return text, {n: list(csv.DictReader(io.StringIO(zf.read(n).decode()))) for n in zf.namelist()}


# --- one request ------------------------------------------------------------


def fetch(requests=1):
    out = p.fetch_feed("ann")
    assert len(Site.requests) == requests  # never a second try
    return out


def test_request_is_honest():
    feed(BETA, ALPHA)
    outcome, code, fresh, entries, _ = fetch()
    assert (outcome, code, [e.name for e in entries]) == ("read", "ok", ["Beta", "Alpha"])
    assert timedelta(0) <= datetime.now(timezone.utc) - fresh < timedelta(seconds=20)
    [(path, headers)] = Site.requests
    assert path == "/ann/rss/"
    assert headers["User-Agent"] == "LetterboxdStats/1.0 (+https://github.com/pretendless/LetterboxdStats)"
    assert {name.lower() for name in headers} == {"host", "accept-encoding", "user-agent", "accept"}


def test_outcome_of_each_status():
    for status, outcome in (
        (401, "refused"), (403, "refused"), (451, "refused"), (400, "refused"),
        (404, "missing"), (410, "missing"),
        (408, "failed"), (500, "failed"), (503, "failed"), (204, "failed"), (304, "failed"),
    ):
        reply(status)
        assert fetch() == (outcome, f"http {status}", None, [], None), status
    for status in (200, 403, 429, 503):
        reply(status, xml(ALPHA), cf_mitigated="challenge")
        assert fetch() == ("refused", "challenge", None, [], None)


def move(location, then, status=301):
    """The first address redirects, every other one answers then."""
    reply(*then[:1], *then[1:2], **(then[2] if len(then) > 2 else {}))
    final = Site.answer
    reply(status, location=location)
    first = Site.answer
    Site.answer = lambda request: (first if request.path == "/ann/rss/" else final)(request)


def test_one_redirect_on_the_same_site():
    mine = xml(ALPHA).replace(b"/nobody/rss/", b"/Ann/rss/")
    for location in ("/feeds/ann/?x=1", "https://letterboxd.com/feeds/ann/?x=1", "https://LETTERBOXD.com:443/feeds/ann/?x=1", "../../feeds/ann/?x=1"):
        for status in (301, 302, 303, 307, 308):
            move(location, (200, mine), status)
            answer = fetch(requests=2)
            assert answer[:2] == ("read", "ok") and [e.name for e in answer.entries] == ["Alpha"], location
            assert Site.requests[1][0] == "/feeds/ann/?x=1" and Site.requests[0][1] == Site.requests[1][1]
    for location in (
        "http://letterboxd.com/ann/rss/", "https://www.letterboxd.com/ann/rss/", "https://letterboxd.com.example/ann/rss/",
        "//example.com/ann/rss/", "https://ann@letterboxd.com/ann/rss/", "https://letterboxd.com:8443/ann/rss/",
        "https://[/", "/caf\u00e9/", "/a b/", "ftp://letterboxd.com/", "",
    ):
        move(location, (200, mine))
        assert fetch() == ("failed", "http 301", None, [], None), location
    reply(302)
    assert fetch()[:2] == ("failed", "http 302")
    # The second answer is judged like the first, and it cannot redirect again.
    for status, outcome in ((302, "failed"), (403, "refused"), (404, "missing"), (429, "limited"), (500, "failed")):
        move("/new/", (status, b"", {"location": "/newer/"}))
        assert fetch(requests=2)[:2] == (outcome, f"http {status}")
    # A feed that is someone else's, or does not say whose it is.
    for body in (xml(ALPHA), xml(ALPHA).replace(b"atom:link", b"atom:other"), mine.replace(b"</title><atom", b"</title><link>https://letterboxd.com/bob/</link><atom", 1)):
        move("/new/", (200, body))
        assert fetch(requests=2)[:2] == ("failed", "other account")


def test_retry_after():
    now = at(22, 12)
    for value, seconds in (
        (None, 0), ("", 0), ("soon", 0), ("-5", 0), ("0", 0), ("120", 120), ("86400", 86400), ("9" * 5000, 0), ("9" * 30, 10**8),
        ("Tue, 22 Dec 2026 13:00:00 GMT", 3600), ("Tue, 22 Dec 2026 11:00:00 GMT", 0), ("Tue, 22 Dec 2026 13:00:00 -0000", 3600),
        ("Fri, 99 Dec 2026 11:00:00 GMT", 0),
    ):
        assert p.retry_after(value, now) == (now + timedelta(seconds=seconds) if seconds else None), value
    reply(429, retry_after=90)
    answer, now = fetch(), datetime.now(timezone.utc)
    assert answer[:2] == ("limited", "http 429") and timedelta(seconds=60) < answer.retry_at - now <= timedelta(seconds=90)


def test_unusable_answers():
    for body, code in ((b"<!DOCTYPE html><p>Hi", "doctype"), (b"oops", "not xml"), (b"<html/>", "not a feed"), (b"", "not xml")):
        reply(200, body)
        assert fetch()[:2] == ("failed", code), body
    Site.requests.clear()
    Site.answer = lambda request: request.wfile.write(b"not http\r\n\r\n")
    assert fetch()[:2] == ("failed", "network")
    real, p.connect = p.connect, lambda: HTTPConnection("127.0.0.1", 1, timeout=1)
    assert p.fetch_feed("ann")[:2] == ("failed", "network")
    p.connect = real


def test_reading_stops_at_the_limit_and_at_the_deadline():
    sent = [0]

    def endless(request, chunk=b" " * 65536, pause=0.0):
        request.send_response(200)
        request.end_headers()
        while True:
            request.wfile.write(chunk)
            sent[0] += len(chunk)
            time.sleep(pause)

    Site.requests.clear()
    Site.answer = endless
    assert fetch()[:2] == ("failed", "too large")
    time.sleep(0.2)
    assert sent[0] < p.MAX_FEED_BYTES + 20_000_000  # the rest is what socket buffers hold

    limits = p.TIMEOUT_S, p.DEADLINE_S
    try:
        p.TIMEOUT_S = 0.2
        Site.requests.clear()
        Site.answer = lambda request: time.sleep(1)
        assert fetch()[:2] == ("failed", "timeout")
        p.TIMEOUT_S, p.DEADLINE_S = 5, 0.3
        Site.requests.clear()
        Site.answer = lambda request: endless(request, b" ", 0.05)
        assert fetch()[:2] == ("failed", "timeout")
    finally:
        p.TIMEOUT_S, p.DEADLINE_S = limits


def test_strange_username_is_never_requested():
    feed(ALPHA)
    for account in ("", "..", "a/b", "a b", "a?b", "é", "a" * 41, "Ann"):
        assert p.fetch_feed(account)[:2] == ("missing", "username")
    assert not Site.requests


# --- what the owner hears ---------------------------------------------------

NOT_READ = "<b>The RSS feed could not be read this time</b>, so newer entries may be missing. "
GAP = "<b>Some diary entries may be missing.</b>"
OFF = "<b>RSS is off.</b>"


def test_new_entries():
    db = start()
    feed(BETA, ALPHA)
    assert check(db) == (["read (ok)", "saved"], True)
    _, files = rebuild(db)
    assert [row["Name"] for row in files["diary.csv"]] == ["Alpha", "Beta"]
    assert files["reviews.csv"][0]["Review"] == "Private words." and files["likes/films.csv"][0]["Name"] == "Beta"
    now = s.load(db, ANN).sync.checked_at
    text = text_of(db, added=1)
    assert text == (
        "<b>Saved library</b>\n"
        f"Full export: <b>20 December 2026</b>. Last successful RSS check: <b>{now.day} {now:%B %Y, %H:%M} UTC</b>. "
        "Added since the check: <b>1</b>.\n"
        "Ratings, likes and films marked watched without a diary entry may be older. "
        "To refresh them, send /start, then the full Letterboxd export ZIP."
    ), text
    # A month without /charts is not a problem by itself: the feed was read just now.
    check(db, now=at(60))
    assert GAP not in text_of(db, now=at(60)) and NOT_READ not in text_of(db, now=at(60))


def test_every_failure_is_said_at_once():
    db = start()
    feed(BETA, ALPHA)
    check(db, now=at(22))
    before = db.dump()
    for answer, words in (
        (lambda: reply(500), ["failed (http 500)"]),
        (lambda: reply(301), ["failed (http 301)"]),
        (lambda: reply(200, b"broken"), ["failed (not xml)"]),
        (lambda: reply(429), ["limited (http 429)"]),
        (feed, ["read (ok)", "no diary entries"]),
    ):
        answer()
        for day in (23, 23, 24):  # The next /charts asks again, and nothing was stored.
            Site.requests.clear()
            assert check(db, now=at(day)) == (words, False) and len(Site.requests) == 1 and db.dump() == before
        text = text_of(db, read=False, now=at(24))
        assert NOT_READ + "Send /charts later to try again." in text
        assert f"Last successful RSS check: <b>22 December 2026, {at(22):%H:%M} UTC</b>." in text
        assert "Added since the check: <b>0</b>" in text
        assert "Added since the export:" not in text
    db = start()
    reply(503)
    check(db)
    text, files = rebuild(db)  # The charts still use what is saved.
    assert "Last successful RSS check: <b>none since this export</b>." in text and NOT_READ in text
    assert [row["Name"] for row in files["diary.csv"]] == ["Alpha"]


def test_retry_after_is_respected():
    db = start()
    feed(BETA, ALPHA)
    check(db, now=at(22))
    entries = db.dump("owner_feed_entry")
    waiting = ["waiting for the time in retry-after"]
    reply(429, retry_after=36000)
    assert check(db, now=at(23, 0)) == (["limited (http 429)", *waiting], False)
    saved = s.load(db, ANN)
    assert saved.stopped is None and saved.sync.checked_at == at(22) and db.dump("owner_feed_entry") == entries
    feed(BETA, ALPHA)
    assert NOT_READ + "Letterboxd asked the bot to wait: send /charts after 23 December 2026, 10:00 UTC." in text_of(db, False, at(23, 6))
    assert check(db, now=at(23, 6)) == (waiting, False) and not Site.requests
    export(db, LIB, at(23, 7))  # Not even a new ZIP ends the wait.
    assert check(db, now=at(23, 8)) == (waiting, False) and not Site.requests
    # However often it happens, it never turns the feed off.
    reply(429, retry_after=60)
    for hour in range(10, 20):
        assert check(db, now=at(23, hour))[0] == ["limited (http 429)", *waiting] and s.load(db, ANN).stopped is None
    # A failure after the wait keeps the old time, which no longer matters.
    reply(500)
    assert check(db, now=at(24))[0] == ["failed (http 500)"]
    assert "Send /charts later" in text_of(db, False, at(24))
    feed(BETA, ALPHA)
    assert check(db, now=at(24, 1)) == (["read (ok)", "saved"], True) and s.load(db, ANN).retry_at is None


def test_state_written_by_the_first_version():
    """It stored "limited <count> <asked_at> <retry_at>" and counted misses."""
    db = start()
    feed(BETA, ALPHA)
    check(db, now=at(22))
    db.con.execute("UPDATE owner_feed SET stopped = ?", (f"limited 3 {at(22).isoformat()} {at(23).isoformat()}",))
    db.con.execute("UPDATE owner_feed_entry SET misses = 1")
    saved = s.load(db, ANN)
    assert saved.stopped is None and saved.retry_at == at(23) and s.feed_account(db, ANN)[1:] == (None, at(23))
    assert check(db, now=at(24)) == (["read (ok)", "saved"], True)
    assert {row["misses"] for row in db.con.execute("SELECT misses FROM owner_feed_entry")} == {0}


def test_gap_is_told_until_a_new_export():
    db = start()
    feed(BETA)  # its oldest entry is newer than the export
    assert check(db, now=at(22)) == (["read (ok)", "saved, possible gap"], True)
    assert GAP in text_of(db)
    feed(item(3, "Gamma", "2026-12-24", at(24)))
    assert check(db, now=at(25)) == (["read (ok)", "saved"], True) and GAP in text_of(db)
    export(db, LIB, at(26))
    assert GAP not in text_of(db)
    # Between two /charts: the older one is still in the feed, or it is not.
    delta, echo = item(4, "Delta", "2026-12-28", at(28)), item(5, "Echo", "2026-12-30", at(30))
    feed(delta, ALPHA)
    check(db, now=at(29))
    feed(echo, delta)
    assert check(db, now=at(40))[0] == ["read (ok)", "saved"] and GAP not in text_of(db)
    feed(item(6, "Foxtrot", "2027-01-20", at(51)))
    assert check(db, now=at(52))[0] == ["read (ok)", "saved, possible gap"] and GAP in text_of(db)


def test_refusal_stops_until_a_new_export():
    for status, reason, words in ((403, "refused", "refused the request"), (404, "missing", "has no RSS feed")):
        for checked_before in (False, True):
            db = start()
            if checked_before:
                feed(BETA, ALPHA)
                check(db, now=at(22))
            entries = db.dump("owner_feed_entry")
            reply(status)
            assert check(db) == ([f"{reason} (http {status})", "stopped"], False)
            assert s.load(db, ANN).stopped == reason and db.dump("owner_feed_entry") == entries
            # No request from now on, even after the site answers again.
            feed(BETA, ALPHA)
            for _ in range(2):
                assert check(db) == (["stopped before"], False) and not Site.requests
            text, files = rebuild(db)
            assert f"{OFF} Letterboxd {words}" in text and "A new ZIP turns it on again" in text and NOT_READ not in text
            assert ("/forget yes" in text) == (status == 404)
            assert len(files["diary.csv"]) == 1 + checked_before and ("none since this export" in text) != checked_before
            # The same ZIP again is not a new export. A newer one is.
            assert export(db, LIB, at(20)) == "repeated" and check(db)[0] == ["stopped before"]
            export(db, LIB, at(26))
            assert OFF not in text_of(db) and s.load(db, ANN).stopped is None
            assert check(db, now=at(27)) == (["read (ok)", "saved"], True) and s.load(db, ANN).stopped is None


def test_two_runs_at_once():
    db = start()
    reply(403)
    target, _ = quiet(p.find_target, db, ANN)
    first, second = quiet(p.fetch_result, target)[0], quiet(p.fetch_result, target)[0]
    late = {**first, "outcome": "read", "fresh": at(30).isoformat(), "entries": []}
    assert quiet(p.save, db, first) == (False, ["stopped"])
    before = db.dump()
    for result in (second, late, {**first, "outcome": "limited", "retry_at": at(30).isoformat()}):
        assert quiet(p.save, db, result) == (False, ["stopped before"]) and db.dump() == before


def test_forget_during_a_request():
    for status, headers in ((200, {}), (403, {}), (429, {"retry_after": 60})):
        db = start()
        reply(status, xml(BETA), **headers)
        target, _ = quiet(p.find_target, db, ANN)
        result, _ = quiet(p.fetch_result, target)
        h.forget(db, ANN)
        assert quiet(p.save, db, result) == (False, ["nothing to add to"]) and db.dump() == []
        assert check(db) == (["no export saved"], False)


def test_outdated_copies():
    db = start()
    gamma = item(3, "Gamma", "2026-12-23", at(23), rating="5")
    feed(gamma, BETA, ALPHA)
    check(db, now=datetime.now(timezone.utc) - timedelta(minutes=5))
    before = db.dump()
    # A cache that says how old its copy is.
    feed(ALPHA, age=3600)
    assert check(db) == (["read (ok)", "older copy, nothing saved"], True) and db.dump() == before
    # A cache that does not: several /charts in an hour get the same old copy and delete nothing.
    db = start()
    feed(gamma, BETA, ALPHA)
    check(db, now=at(24))
    feed(BETA, ALPHA)
    for minutes in (10, 20, 59):
        check(db, now=at(24) + timedelta(minutes=minutes))
        assert "3" in s.load(db, ANN).sync.rows
    # Later it is a deletion.
    check(db, now=at(24, 13))
    assert "3" not in s.load(db, ANN).sync.rows


def test_owners_do_not_mix():
    db = start()
    export(db, library(("u9", "Omega", 18, 1.0)), at(20), BOB, "bob")
    before = db.dump(owner=BOB)
    reply(403)
    check(db)
    assert [path for path, _ in Site.requests] == ["/ann/rss/"] and db.dump(owner=BOB) == before
    feed(item(1, "Omega", "2026-12-18", at(18), rating="1"))
    assert check(db, BOB) == (["read (ok)", "saved"], True)
    assert [path for path, _ in Site.requests] == ["/bob/rss/"] and s.load(db, ANN).stopped == "refused"


def test_without_the_feed_tables():
    db = LocalDb(migrate=False)
    for statement in (h.MIGRATIONS / "0001_owner_export_history.sql").read_text().split(";"):
        db.con.execute(statement)
    export(db, LIB, at(20))
    feed(BETA, ALPHA)
    text, files = rebuild(db)
    assert [row["Name"] for row in files["diary.csv"]] == ["Alpha"]
    assert "Last successful RSS check: <b>none since this export</b>" in text


def test_feed_entries_come_after_the_export_on_the_same_day():
    day = "2026-12-18"
    db = LocalDb()
    lib = library(("https://boxd.it/zzzz", "Alpha", 18, 2.0), ("https://boxd.it/a", "Alpha", 19, 1.0))
    export(db, lib, at(20))
    feed(
        item(10, "Alpha", day, at(21, 9), rating="5", rewatch=True, review="<p>Ten.</p>"),
        item(9, "Alpha", day, at(21, 8), rating="4", rewatch=True, review="<p>Nine.</p>"),
        item(1, "Alpha", day, at(18), rating="2"),
    )
    check(db, now=at(22))
    _, files = rebuild(db)
    rows = [(row["Watched Date"], row["Letterboxd URI"], row["Rating"]) for row in files["diary.csv"]]
    assert rows == [
        (day, "https://boxd.it/zzzz", "2"), (day, "rss:9", "4"), (day, "rss:10", "5"),
        ("2026-12-19", "https://boxd.it/a", "1"),
    ], rows
    assert [row["Review"] for row in files["reviews.csv"]] == ["Nine.", "Ten."]


# --- the steps as the workflows run them ------------------------------------


class Database(BaseHTTPRequestHandler):
    """The D1 HTTP API over SQLite."""

    db = None
    lock = threading.Lock()

    def do_POST(self):  # noqa: N802
        assert self.headers["authorization"] == "Bearer cf-secret"
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        statements = [(q["sql"], q["params"]) for q in body.get("batch", [body])]
        with self.lock:
            try:
                rows, status = (self.db.batch if "batch" in body else lambda st: [self.db.query(*st[0])])(statements), 200
                answer = {"result": [{"results": r, "meta": {}} for r in rows]}
            except h.DbError as err:
                status, answer = 400, {"errors": [{"message": "no such table: x" if err.reason == "no table" else "bad"}]}
        data = json.dumps(answer).encode()
        self.send_response(status)
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def test_steps_from_start_to_end():
    db = LocalDb(migrate=False)
    db.con = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
    db.con.row_factory = sqlite3.Row
    h.migrate(db)
    export(db, LIB, at(20))
    Database.db = db
    api = f"http://127.0.0.1:{serve(Database)}"

    def step(name, action, event, secrets=True):
        folder = TMP / name
        folder.mkdir(exist_ok=True)
        (folder / "event.json").write_text(json.dumps(event))
        env = {"PATH": os.environ["PATH"], "RUNNER_TEMP": str(folder), "GITHUB_OUTPUT": str(folder / "output"),
               "GITHUB_EVENT_PATH": str(folder / "event.json")}
        if secrets:
            env |= {**OWNERS, "CLOUDFLARE_API_TOKEN": "cf-secret", "CLOUDFLARE_ACCOUNT_ID": "acc",
                    "LETTERBOXD_D1_DATABASE_ID": "db", "LETTERBOXD_D1_API": api, "CHAT_ID": ANN}
        if action == "fetch":  # in this process, where the feed server is
            return quiet(p.run, action, env)
        command = ["letterboxd_history.py", action, str(folder / "m.json"), str(folder / "library.zip")]
        if action != "rebuild":
            command = ["letterboxd_rss_poll.py", action]
        done = subprocess.run([sys.executable, str(SCRIPTS / command[0]), *command[1:]], env=env, text=True, capture_output=True)
        return quiet(lambda: (print(done.stdout + done.stderr, end=""), done.returncode == 0)[1])

    feed(BETA, ALPHA)
    event = {"inputs": {"chat_id": ANN, "source": "library"}}
    assert step("run", "targets", event) == (True, [])
    assert (TMP / "run" / "output").read_text() == "ready=true\n"
    assert step("run", "fetch", event, secrets=False)[1] == ["read (ok)"]
    assert step("run", "save", event) == (True, ["saved"])
    left = TMP / "run" / "letterboxd-feed"
    assert sorted(path.name for path in left.iterdir()) == ["added", "read"]
    assert (left / "added").read_text() == "1" and not (left / "read").read_text()
    assert step("run", "rebuild", event) == (True, ["rebuilt"])
    text = json.loads((TMP / "run" / "m.json").read_text())["messages"][0]
    assert "Added since the check: <b>1</b>" in text and "Added since the export:" not in text and NOT_READ not in text
    # A failed check of the next run says so, and leaves no file behind.
    reply(500)
    step("bad", "targets", event)
    assert step("bad", "fetch", event, secrets=False)[1] == ["failed (http 500)"]
    assert step("bad", "save", event) == (True, []) and not (TMP / "bad" / "letterboxd-feed").exists()
    assert step("bad", "rebuild", event) == (True, ["rebuilt"])
    assert NOT_READ in json.loads((TMP / "bad" / "m.json").read_text())["messages"][0]
    # The fetch step handles outside data, so save takes the owner from the run, not from its file.
    feed(BETA, ALPHA)
    step("swap", "targets", event)
    step("swap", "fetch", event, secrets=False)
    before = db.dump()
    assert step("swap", "save", {"inputs": {"chat_id": BOB}}) == (True, []) and db.dump() == before
    assert not (TMP / "swap" / "letterboxd-feed").exists()
    # Someone else's chat id, or none, looks nothing up.
    for inputs in ({"chat_id": "7"}, {"chat_id": ""}, {"chat_id": "-1001"}, {}, None):
        assert step("other", "targets", {"inputs": inputs}) == (True, [])
    assert not (TMP / "other" / "output").exists() and not (TMP / "other" / "letterboxd-feed").exists()
    # Without 0002 the check ends quietly and /charts goes on, also when it goes away between two steps.
    feed(BETA, ALPHA)
    step("gone", "targets", event)
    step("gone", "fetch", event, secrets=False)
    for table in FEED:
        db.con.execute(f"DROP TABLE {table}")
    assert step("gone", "save", event) == (True, ["not set up"])
    assert step("late", "targets", event) == (True, ["not set up"]) and not (TMP / "late" / "output").exists()
    assert step("late", "rebuild", event) == (True, ["rebuilt"])
    # Without 0001 too. The handlers of the rebuild step must know errors raised in the RSS modules.
    for table in EXPORT:
        db.con.execute(f"DROP TABLE {table}")
    assert step("late", "targets", event) == (True, ["not set up"])
    assert step("late", "rebuild", event) == (False, ["failed (database: no table)"])


def test_mini_app_stats_reads_the_feed_of_that_telegram_account():
    db = LocalDb(migrate=False)
    db.con = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
    db.con.row_factory = sqlite3.Row
    h.migrate(db)
    export(db, LIB, at(20), owner="1003")
    Database.db = db
    folder = TMP / "app-feed"
    folder.mkdir(exist_ok=True)
    event = folder / "event.json"
    event.write_text(json.dumps({"inputs": {"chat_id": "1003", "source": "library"}}), encoding="utf-8")
    env = {
        "PATH": os.environ["PATH"], "RUNNER_TEMP": str(folder), "GITHUB_OUTPUT": str(folder / "output"),
        "GITHUB_EVENT_PATH": str(event), "LETTERBOXD_OWNER_IDS": f"{ANN},{BOB}",
        "CLOUDFLARE_API_TOKEN": "cf-secret", "CLOUDFLARE_ACCOUNT_ID": "acc",
        "LETTERBOXD_D1_DATABASE_ID": "db", "LETTERBOXD_D1_API": f"http://127.0.0.1:{serve(Database)}",
        "CHAT_ID": "1003",
    }
    (folder / "output").write_text("", encoding="utf-8")
    assert p.chosen_owner(env) is None
    env["LETTERBOXD_APP"] = "true"
    assert p.chosen_owner(env) == "1003"
    feed(BETA, ALPHA)
    assert quiet(p.run, "targets", env) == (None, [])
    assert (folder / "output").read_text(encoding="utf-8") == "ready=true\n"
    target = json.loads((folder / "letterboxd-feed" / "target.json").read_text(encoding="utf-8"))
    assert target == {"owner": "1003", "account": "ann"}
    # A ZIP run of the same user does not read the feed.
    event.write_text(json.dumps({"inputs": {"chat_id": "1003", "source": "zip"}}), encoding="utf-8")
    assert p.chosen_owner(env) is None
    # Another Telegram id looks up only its own library, which is empty here.
    other = folder / "other"
    other.mkdir(exist_ok=True)
    event.write_text(json.dumps({"inputs": {"chat_id": "1004", "source": "library"}}), encoding="utf-8")
    (other / "output").write_text("", encoding="utf-8")
    assert quiet(p.run, "targets", {**env, "CHAT_ID": "1004", "RUNNER_TEMP": str(other), "GITHUB_OUTPUT": str(other / "output")}) == (
        None, ["no export saved"],
    )
    assert (other / "output").read_text(encoding="utf-8") == ""


def test_missing_setting_and_crash_print_fixed_words():
    folder = TMP / "crash"
    folder.mkdir()
    (folder / "event.json").write_text(json.dumps({"inputs": {"chat_id": ANN}}))
    for env, words in (
        ({**OWNERS, "GITHUB_EVENT_PATH": str(folder / "event.json")}, "feed check: failed (CLOUDFLARE_API_TOKEN is missing)\n"),
        ({**OWNERS, "GITHUB_EVENT_PATH": "/private-name"}, "feed check: failed (FileNotFoundError)\n"),
    ):
        done = subprocess.run(
            [sys.executable, str(SCRIPTS / "letterboxd_rss_poll.py"), "targets"], text=True, capture_output=True,
            env={"PATH": os.environ["PATH"], "RUNNER_TEMP": str(folder), **env},
        )
        assert (done.returncode, done.stdout, done.stderr) == (1, words, ""), done


def main() -> int:
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
    print("test_letterboxd_rss_poll: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

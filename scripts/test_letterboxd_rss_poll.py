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
    r"stopped( before)?|waiting for the next scheduled check|no longer waiting|no request before the time in retry-after|no export saved|no diary entries|not set up|nothing to add to|older copy, nothing saved|"
    r"other feeds skipped after a refusal|rebuilt|failed \(database: [a-z ]+\))"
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


def check(db, *owners, now=None, scheduled=True):
    """All three steps for these owners. (messages, log lines). now replaces the time of the copy."""
    (targets, _), log = quiet(p.find_targets, db, list(owners or (ANN,)), scheduled, (ANN, BOB), now)
    results, more = quiet(p.fetch_all, targets)
    for result in results:
        if now and result["fresh"]:
            if result["retry_at"]:
                wait = datetime.fromisoformat(result["retry_at"]) - datetime.fromisoformat(result["fresh"])
                result["retry_at"] = (now + wait).isoformat()
            result["fresh"] = now.isoformat()
    results = json.loads(json.dumps(results))  # as the file between two steps
    (messages, ok), last = quiet(p.save_all, db, results, [ANN, BOB], scheduled)
    assert ok
    return messages, log + more + last


def start():
    db = LocalDb()
    export(db, LIB, at(20))
    return db


def rebuild(db, owner=ANN):
    """(message, {file: rows}) of /charts."""
    path = TMP / "library.zip"
    (status, [text]), _ = quiet(h.run, "rebuild", {**OWNERS, "CHAT_ID": owner}, path, db)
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
        assert p.retry_after(value, now) == now + timedelta(seconds=seconds), value
    reply(429, retry_after=90)
    answer = fetch()
    assert answer[:2] == ("limited", "http 429") and answer.retry_at - answer.fresh == timedelta(seconds=90)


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


def test_new_entries_are_silent():
    db = start()
    feed(BETA, ALPHA)
    assert check(db) == ([], ["read (ok)", "saved"])
    text, files = rebuild(db)
    assert [row["Name"] for row in files["diary.csv"]] == ["Alpha", "Beta"]
    assert files["reviews.csv"][0]["Review"] == "Private words." and files["likes/films.csv"][0]["Name"] == "Beta"
    now = s.load(db, ANN).sync.checked_at
    assert text == (
        "<b>Saved library</b>\n"
        f"Full export: <b>20 December 2026</b>. Last successful RSS check: <b>{now.day} {now:%B %Y, %H:%M} UTC</b>. "
        "Added since the export: <b>1</b>.\n"
        "Ratings, likes and films marked watched without a diary entry may be older. "
        "To refresh them, send /start, then the full Letterboxd export ZIP."
    ), text


def test_no_answer_waits_for_the_next_check():
    db = start()
    before = db.dump()
    for status in (500, 301):
        reply(status)
        assert check(db) == ([], [f"failed (http {status})"]) and db.dump() == before
    feed(ALPHA)
    assert check(db, now=at(22))[1] == ["read (ok)", "saved"]
    feed()
    before = db.dump()
    assert check(db, now=at(23)) == ([], ["read (ok)", "no diary entries"]) and db.dump() == before


def test_gap_is_told_once():
    db = start()
    feed(BETA)  # its oldest entry is newer than the export
    assert check(db, now=at(22)) == ([[ANN, p.GAP_MESSAGE]], ["read (ok)", "saved, possible gap"])
    assert "Some diary entries may be missing. Only a new ZIP" in rebuild(db)[0]
    feed(item(3, "Gamma", "2026-12-24", at(24)))  # a second gap changes nothing for the owner
    assert check(db, now=at(25)) == ([], ["read (ok)", "saved"])
    export(db, LIB, at(26))
    assert "Some diary entries may be missing" not in rebuild(db)[0]
    feed(item(4, "Delta", "2026-12-28", at(28)))
    assert check(db, now=at(29))[0] == [[ANN, p.GAP_MESSAGE]]


def test_refusal_stops_until_a_new_export():
    for status, reason, words in ((403, "refused", "refused the request"), (404, "missing", "has no feed")):
        for checked_before in (False, True):
            db = start()
            if checked_before:
                feed(BETA, ALPHA)
                check(db, now=at(22))
            entries = db.dump("owner_feed_entry")
            reply(status)
            assert check(db) == ([[ANN, p.STOP_MESSAGES[reason]]], [f"{reason} (http {status})", "stopped"])
            assert s.load(db, ANN).stopped == reason and db.dump("owner_feed_entry") == entries
            # No request and no message from now on, even after the site answers again.
            feed(BETA, ALPHA)
            for _ in range(2):
                assert check(db) == ([], ["stopped before"]) and not Site.requests
            text, files = rebuild(db)
            assert f"RSS checks are off: Letterboxd {words}" in text and "A new ZIP starts them again" in text
            assert len(files["diary.csv"]) == 1 + checked_before and ("none since this export" in text) != checked_before
            # The same ZIP again is not a new export. A newer one is.
            assert export(db, LIB, at(20)) == "repeated" and check(db)[1] == ["stopped before"]
            export(db, LIB, at(26))
            assert "RSS checks are off" not in rebuild(db)[0] and s.load(db, ANN).stopped is None
            assert check(db, now=at(27)) == ([], ["read (ok)", "saved"]) and s.load(db, ANN).stopped is None
            # Refused again: one more message, because this is a new stop.
            reply(status)
            assert len(check(db)[0]) == 1 and check(db)[0] == []


LIMIT_LINE = "Letterboxd answered “too many requests”. The bot tries again at a later scheduled check"


def test_three_scheduled_429_in_a_row_stop():
    db = start()
    feed(BETA, ALPHA)
    check(db, now=at(22))
    entries = db.dump("owner_feed_entry")
    reply(429)
    for hour in (0, 6):
        assert check(db, now=at(23, hour)) == ([], ["limited (http 429)", "waiting for the next scheduled check"])
        # /charts leaves the feed alone until a scheduled check was due, and says so.
        Site.requests.clear()
        assert check(db, now=at(23, hour + 5), scheduled=False) == ([], ["waiting for the next scheduled check"])
        assert not Site.requests and s.load(db, ANN).stopped is None
        assert LIMIT_LINE + "." in p.freshness(s.load(db, ANN), at(23, hour + 5))
    assert check(db, now=at(23, 12)) == ([[ANN, p.STOP_MESSAGES["limited"]]], ["limited (http 429)", "stopped"])
    assert s.load(db, ANN).stopped == "limited" and db.dump("owner_feed_entry") == entries
    feed(BETA, ALPHA)
    assert check(db, now=at(24)) == ([], ["stopped before"]) and not Site.requests
    text, _ = rebuild(db)
    assert "RSS checks are off: Letterboxd answered “too many requests” three times in a row" in text and LIMIT_LINE not in text
    export(db, LIB, at(26))
    assert check(db, now=at(27))[1] == ["read (ok)", "saved"] and s.load(db, ANN).limit is None


def test_another_answer_ends_the_row_of_429():
    def failure():
        reply(500)

    for other, words in ((failure, "no longer waiting"), (lambda: feed(BETA, ALPHA), "saved"), (feed, "no diary entries")):
        db = start()
        reply(429)
        check(db, now=at(23, 0))
        check(db, now=at(23, 6))
        other()
        assert check(db, now=at(23, 12))[1][1:] == [words] and s.load(db, ANN).limit is None
        reply(429)
        assert check(db, now=at(23, 18))[0] == [] and s.load(db, ANN).limit.count == 1


def test_429_on_charts_does_not_count():
    db = start()
    reply(429)
    for day in (22, 23, 24, 25):
        assert check(db, now=at(day), scheduled=False)[0] == [] and s.load(db, ANN).limit.count == 0
    check(db, now=at(25, 13))  # The next scheduled check does not wait six hours.
    assert s.load(db, ANN).limit.count == 1
    check(db, now=at(25, 20), scheduled=False)
    assert s.load(db, ANN).limit.count == 1
    failed = s.load(db, ANN)
    reply(500)  # Neither does a failure there end the row.
    assert check(db, now=at(26), scheduled=False) == ([], ["failed (http 500)"]) and s.load(db, ANN) == failed


def test_retry_after_holds_for_every_feed():
    db = start()
    export(db, library(("u9", "Omega", 18, 1.0)), at(20), BOB, "bob")
    reply(429, retry_after=36000)
    assert check(db, ANN, BOB, now=at(23, 0))[1] == [
        "limited (http 429)", "other feeds skipped after a refusal", "waiting for the next scheduled check"
    ]
    assert len(Site.requests) == 1 and s.load(db, BOB).limit is None
    feed(BETA, ALPHA)
    text = p.freshness(s.load(db, ANN), at(23, 6))
    assert LIMIT_LINE + ", not before 23 December 2026, 10:00 UTC." in text, text
    wait = ["no request before the time in retry-after"]
    assert check(db, ANN, BOB, now=at(23, 6)) == ([], wait) and check(db, BOB, now=at(23, 6), scheduled=False) == ([], wait)
    export(db, LIB, at(23, 7))  # Not even a new ZIP ends the wait.
    assert check(db, ANN, now=at(23, 8), scheduled=False) == ([], wait) and not Site.requests
    assert check(db, ANN, BOB, now=at(23, 12))[1][:2] == ["read (ok)", "read (ok)"]


def test_silent_failures_show_in_charts():
    db = start()
    warning = "<b>Newer entries may be missing</b>: "
    none = "Last successful RSS check: <b>none since this export</b>."
    reply(500)
    check(db)
    saved = s.load(db, ANN)
    text = p.freshness(saved, at(21))
    assert none in text and warning not in text
    assert none in (text := p.freshness(saved, at(22))) and warning + "no RSS check has worked since this export." in text
    feed(BETA, ALPHA)
    check(db, now=at(22))
    for answer in (lambda: reply(503), lambda: reply(200, b"broken")):
        answer()
        assert check(db)[0] == []
    saved = s.load(db, ANN)
    for now, stale in ((at(23), False), (at(23) + timedelta(seconds=1), True), (at(29), True)):
        text = p.freshness(saved, now)
        assert f"Last successful RSS check: <b>22 December 2026, {at(22):%H:%M} UTC</b>." in text, text
        assert (warning + "the last successful RSS check was more than a day ago." in text) == stale


def test_two_jobs_report_one_stop():
    """/charts and the schedule are refused at the same moment."""
    db = start()
    reply(403)
    (targets, _), _ = quiet(p.find_targets, db, [ANN])
    first, second = quiet(p.fetch_all, targets)[0], quiet(p.fetch_all, targets)[0]
    late = [{**first[0], "outcome": "read", "fresh": at(30).isoformat(), "entries": []}]
    assert quiet(p.save_all, db, first, [ANN])[0] == ([[ANN, p.STOP_MESSAGES["refused"]]], True)
    assert quiet(p.save_all, db, second, [ANN]) == (([], True), ["stopped before"])
    before = db.dump()
    assert quiet(p.save_all, db, late, [ANN]) == (([], True), ["stopped before"]) and db.dump() == before


def test_forget_during_a_request():
    for status in (200, 403):
        db = start()
        reply(status, xml(BETA))
        (targets, _), _ = quiet(p.find_targets, db, [ANN])
        results, _ = quiet(p.fetch_all, targets)
        h.forget(db, ANN)
        assert quiet(p.save_all, db, results, [ANN]) == (([], True), ["nothing to add to"]) and db.dump() == []
        assert check(db) == ([], ["no export saved"])


def test_outdated_copies():
    db = start()
    gamma = item(3, "Gamma", "2026-12-23", at(23), rating="5")
    feed(gamma, BETA, ALPHA)
    check(db, now=datetime.now(timezone.utc) - timedelta(minutes=5))
    before = db.dump()
    # A cache that says how old its copy is.
    feed(ALPHA, age=3600)
    assert check(db) == ([], ["read (ok)", "older copy, nothing saved"]) and db.dump() == before
    # A cache that does not: two /charts in a row get the same old copy and delete nothing.
    db = start()
    feed(gamma, BETA, ALPHA)
    check(db, now=at(24))
    feed(BETA, ALPHA)
    for minutes in (10, 20, 30):
        check(db, now=at(24) + timedelta(minutes=minutes))
        assert s.load(db, ANN).sync.rows["3"].misses == 0
    # With hours in between it is a deletion.
    check(db, now=at(24, 18))
    assert s.load(db, ANN).sync.rows["3"].misses == 1
    check(db, now=at(25))
    assert "3" not in s.load(db, ANN).sync.rows


def test_owners_do_not_mix():
    db = start()
    export(db, library(("u9", "Omega", 18, 1.0)), at(20), BOB, "bob")

    def answer(request):
        name = request.path.split("/")[1]
        reply_to[name](request)

    def with_body(status, body):
        reply(status, body)
        return Site.answer

    # A username that is gone stops one owner only.
    reply_to = {"ann": with_body(404, b""), "bob": with_body(200, xml(item(1, "Omega", "2026-12-18", at(18), rating="1")))}
    Site.answer = answer
    messages, log = check(db, ANN, BOB)
    assert [owner for owner, _ in messages] == [ANN] and log == ["missing (http 404)", "read (ok)", "stopped", "saved"]
    assert [path for path, _ in Site.requests] == ["/ann/rss/", "/bob/rss/"]
    assert s.load(db, BOB).stopped is None and not db.dump("owner_feed_entry", owner=ANN)

    # A refusal means the bot is not welcome: the other feed is not even asked for.
    db = start()
    export(db, library(("u9", "Omega", 18, 1.0)), at(20), BOB, "bob")
    reply(403)
    messages, log = check(db, ANN, BOB)
    assert [owner for owner, _ in messages] == [ANN] and len(Site.requests) == 1
    assert "other feeds skipped after a refusal" in log and s.load(db, BOB).stopped is None

    # Results for someone who is not an owner are not saved.
    before = db.dump()
    result = {"owner": "7", "account": "ann", "outcome": "refused", "fresh": None, "entries": []}
    assert quiet(p.save_all, db, [result], [ANN, BOB]) == (([], True), []) and db.dump() == before


def test_one_failing_owner_does_not_stop_the_other():
    db = start()
    export(db, library(("u9", "Omega", 18, 1.0)), at(20), BOB, "bob")
    query = db.query

    def broken(sql, params=()):
        if params and params[0] == ANN:
            raise h.DbError("network")
        return query(sql, params)

    db.query = broken
    (targets, ok), log = quiet(p.find_targets, db, [ANN, BOB])
    assert not ok and [t["owner"] for t in targets] == [BOB] and log == ["failed (database: network)"]
    results = [{"owner": o, "account": a, "outcome": "missing", "fresh": None, "entries": [], "limited": False} for o, a in ((ANN, "ann"), (BOB, "bob"))]
    (messages, ok), log = quiet(p.save_all, db, results, [ANN, BOB])
    assert not ok and [owner for owner, _ in messages] == [BOB] and log == ["failed (database: network)", "stopped"]


def test_without_the_feed_tables():
    db = LocalDb(migrate=False)
    for statement in (h.MIGRATIONS / "0001_owner_export_history.sql").read_text().split(";"):
        db.con.execute(statement)
    export(db, LIB, at(20))
    feed(BETA, ALPHA)
    assert check(db, ANN, BOB) == ([], ["not set up"]) and not Site.requests
    text, files = rebuild(db)
    assert [row["Name"] for row in files["diary.csv"]] == ["Alpha"]
    assert "Last successful RSS check: <b>none since this export</b>" in text
    # The tables vanish between two steps: still quiet.
    result = {"owner": ANN, "account": "ann", "outcome": "refused", "fresh": None, "entries": []}
    assert quiet(p.save_all, db, [result], [ANN]) == (([], True), ["not set up"])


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

    # The schedule: no inputs, every owner. The second one has no export.
    feed(BETA, ALPHA)
    for inputs in ({}, {"inputs": None}, {"inputs": {"chat_id": ANN, "source": "library"}}):
        name = f"run-{len(list(TMP.iterdir()))}"
        assert step(name, "targets", inputs) == (True, [] if inputs.get("inputs") else ["no export saved"])
        assert (TMP / name / "output").read_text() == "ready=true\n"
        assert step(name, "fetch", inputs, secrets=False) == (True, ["read (ok)"])
        ok, [log] = step(name, "save", inputs)
        assert ok and log in ("saved", "older copy, nothing saved")
        assert json.loads((TMP / name / "letterboxd-feed" / "messages.json").read_text()) == []
    ok, log = step(name, "rebuild", {})
    assert (ok, log) == (True, ["rebuilt"])
    assert "Added since the export: <b>1</b>" in json.loads((TMP / name / "m.json").read_text())["messages"][0]
    # Someone else's chat id, or none, looks nothing up.
    for chat_id in ("7", "", "-1001"):
        assert step("other", "targets", {"inputs": {"chat_id": chat_id}}) == (True, [])
    assert not (TMP / "other" / "output").exists() and not (TMP / "other" / "letterboxd-feed").exists()
    # Without 0002 the check ends quietly and /charts goes on.
    for table in FEED:
        db.con.execute(f"DROP TABLE {table}")
    assert step("late", "targets", {}) == (True, ["not set up"]) and not (TMP / "late" / "output").exists()
    assert step("late", "rebuild", {}) == (True, ["rebuilt"])
    # Without 0001 too. The handlers of the rebuild step must know errors raised in the RSS modules.
    for table in EXPORT:
        db.con.execute(f"DROP TABLE {table}")
    assert step("late", "targets", {}) == (True, ["not set up"])
    assert step("late", "rebuild", {}) == (False, ["failed (database: no table)"])


def test_missing_setting_and_crash_print_fixed_words():
    folder = TMP / "crash"
    folder.mkdir()
    for env, words in (
        ({**OWNERS}, "feed check: failed (CLOUDFLARE_API_TOKEN is missing)\n"),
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

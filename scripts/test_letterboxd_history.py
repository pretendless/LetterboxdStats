#!/usr/bin/env python3
"""Export comparison: synthetic exports against a local SQLite copy of the D1 schema."""

from __future__ import annotations

import contextlib
import io
import json
import os
import sqlite3
import tempfile
import threading
import zipfile
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

import letterboxd_history as h
from letterboxd_export import load_export

ANN, BOB, EVE = "1001", "1002", "1003"
NOW = datetime(2026, 12, 30, 12, tzinfo=timezone.utc)
ENV = {"LETTERBOXD_OWNER_IDS": f"{ANN}, {BOB}"}
TMP = Path(tempfile.mkdtemp())


class LocalDb:
    """D1.query over SQLite. fail(sql) may raise or return True to drop the statement."""

    def __init__(self):
        self.con = sqlite3.connect(":memory:", isolation_level=None)
        self.con.row_factory = sqlite3.Row
        self.fail = None
        self.calls = 0
        h.migrate(self)

    def query(self, sql, params=()):
        self.calls += 1
        if self.fail and self.fail(sql):
            return []
        return [dict(r) for r in self.con.execute(sql, {str(n): str(p) for n, p in enumerate(params, 1)}).fetchall()]

    def dump(self, owner=None):
        where = f" WHERE owner_id = '{owner}'" if owner else ""
        return [
            tuple(r)
            for t in ("owner_export", "owner_export_change")
            for r in self.con.execute(f"SELECT * FROM {t}{where}").fetchall()
        ]


def _csv(header, rows):
    out = io.StringIO()
    out.write(",".join(header) + "\r\n")
    for row in rows:
        out.write(",".join('"' + str(row.get(c, "")).replace('"', '""') + '"' for c in header) + "\r\n")
    return out.getvalue()


class Library:
    """A small editable Letterboxd account that can be exported."""

    def __init__(self, user):
        self.user = user
        self.watched, self.diary, self.ratings, self.likes, self.reviews = {}, {}, {}, {}, {}

    def film(self, slug, name, year, rating=None, liked=None, day="2026-01-01"):
        base = {"Date": day, "Name": name, "Year": year, "Letterboxd URI": f"https://boxd.it/{slug}"}
        self.watched[slug] = dict(base)
        if rating:
            self.ratings[slug] = {**base, "Rating": rating}
        if liked:
            self.likes[slug] = {**base, "Date": liked}

    def entry(self, uri, slug, day, rating="", rewatch=False, tags="", review=None):
        film = self.watched[slug]
        self.diary[uri] = {
            **film, "Date": day, "Letterboxd URI": f"https://boxd.it/{uri}", "Rating": rating,
            "Rewatch": "Yes" if rewatch else "", "Tags": tags, "Watched Date": day,
        }
        if review:
            self.reviews[uri] = {**self.diary[uri], "Review": review}

    def zip(self, when, *, skip=(), prefix="", profile=True):
        """The export made at `when` (UTC). Letterboxd stamps the files in New Zealand time."""
        stamp = datetime(*when, tzinfo=timezone.utc).astimezone(ZoneInfo("Pacific/Auckland")).timetuple()[:6]
        path = TMP / f"{self.user}-{len(list(TMP.iterdir()))}.zip"
        base = ["Date", "Name", "Year", "Letterboxd URI"]
        entry = [*base, "Rating", "Rewatch", "Tags", "Watched Date"]
        files = {
            "watched.csv": _csv(base, self.watched.values()),
            "diary.csv": _csv(entry, self.diary.values()),
            "ratings.csv": _csv([*base, "Rating"], self.ratings.values()),
            "likes/films.csv": _csv(base, self.likes.values()),
            "reviews.csv": _csv([*entry[:7], "Review", "Watched Date"], self.reviews.values()),
            "deleted/diary.csv": _csv(entry, [{"Name": "Deleted Film", "Year": 1999, "Watched Date": "2020-01-01"}]),
            "orphaned/reviews.csv": _csv([*base, "Review"], [{"Name": "Orphaned Film", "Year": 1999}]),
        }
        if profile:
            files["profile.csv"] = _csv(["Date Joined", "Username", "Email Address"],
                                        [{"Username": self.user, "Email Address": "secret@example.com"}])
        with zipfile.ZipFile(path, "w") as zf:
            for name, text in files.items():
                if name not in skip:
                    zf.writestr(zipfile.ZipInfo(prefix + name, stamp), text)
        return path


def ann():
    lib = Library("ann")
    lib.film("a", "Alpha", 2001, "4", liked="2026-02-01")
    lib.film("b", "Beta & Sons", 2002, "3")
    lib.film("c", "Gamma", 2003, "2.5")
    lib.film("d", "Delta", 2004)
    lib.entry("e1", "a", "2026-02-01", "4", review="Good.\r\nTwo lines, \"quoted\".")
    lib.entry("e2", "b", "2026-02-02", "3")
    lib.entry("e3", "c", "2026-02-03", "2.5", tags="tv")
    return lib


def send(db, path, owner=ANN, env=ENV, now=NOW):
    snapshot = h.read_snapshot(path, now)
    return h.process_export(db, owner, snapshot, env, now)


def note(db, path, owner=ANN):
    try:
        send(db, path, owner)
    except h.HistoryNote as err:
        return str(err)
    raise AssertionError("expected a note")


D1, D2, D3 = (2026, 12, 1, 9, 0, 0), (2026, 12, 20, 9, 0, 0), (2026, 12, 29, 9, 0, 0)


def test_owner_ids():
    assert h.owner_ids("") == h.owner_ids(None) == []
    assert h.owner_ids("1001, 1002\n x,-5,007") == ["1001", "1002"]


def test_baseline_then_every_kind_of_change():
    db, lib = LocalDb(), ann()
    status, messages = send(db, lib.zip(D1))
    assert status == "baseline" and len(messages) == 1
    assert "saved as the baseline: <b>1 December 2026</b>" in messages[0]
    assert "Films: <b>4</b>" in messages[0] and "Average rating: <b>3.17</b>" in messages[0]
    dump = str(db.dump())
    assert "secret@example.com" not in dump and "Deleted Film" not in dump and "Orphaned Film" not in dump

    lib.film("n", "New <One>", 2026, "5", liked="2026-12-10", day="2026-12-10")
    lib.entry("e4", "n", "2026-12-10", "5", review="Wow")
    lib.entry("e5", "a", "2026-12-11", "4.5", rewatch=True)
    lib.ratings["a"]["Rating"] = "4.5"
    lib.film("u", "Undated", 2010, "2", day="2026-12-12")
    lib.film("d", "Delta", 2004, "1")
    del lib.likes["a"], lib.ratings["b"], lib.diary["e2"], lib.diary["e3"]
    lib.entry("e3", "c", "2026-02-04", "3", tags="tv")
    lib.reviews["e1"]["Review"] = "Better now."
    status, [text] = send(db, lib.zip(D2))
    assert status == "compared"
    for line in (
        "Previous export: <b>1 December 2026</b>",
        "This export: <b>20 December 2026</b>",
        "Films: 4 → <b>6</b> (+2)",
        "<b>New watches: 2</b>",
        "New &lt;One&gt; (2026) <b>♥</b> <b>≡</b> · 2026-12-10 · 5",
        "Undated (2010) · no diary date · 2",
        "<b>Rewatches: 1</b>\n1. Alpha (2001) <b>≡</b> · 2026-12-11 · 4.5",
        "<b>Changed ratings: 4</b>",
        "Alpha (2001) <b>≡</b>: 4 → 4.5",
        "Beta &amp; Sons (2002): 3 → —",
        "Delta (2004): — → 1",
        "Gamma (2003) · diary 2026-02-04: 2.5 → 3",
        "<b>New likes ♥: 1</b>\n1. New &lt;One&gt; (2026) · 2026-12-10",
        "<b>Removed likes ♥: 1</b>\n1. Alpha (2001)",
        "<b>New reviews ≡: 1</b>\n1. New &lt;One&gt; (2026)",
        "<b>Edited reviews ≡: 1</b>\n1. Alpha (2001)",
        "<b>Edited diary entries: 1</b>\n1. Gamma (2003): date 2026-02-03 → 2026-02-04",
        "<b>Removed diary entries: 1</b>\n1. Beta &amp; Sons (2002) · 2026-02-02",
    ):
        assert line in text, line
    assert "Removed films" not in text and "Removed reviews" not in text

    # Third export goes against the second, not the baseline.
    lib.film("z", "Last", 2020, day="2026-12-28")
    for part in (lib.watched, lib.ratings):
        part.pop("c", None)
    lib.diary.pop("e3")
    lib.watched.pop("d"), lib.ratings.pop("d")
    lib.reviews.pop("e1")
    _, [text] = send(db, lib.zip(D3))
    assert "Previous export: <b>20 December 2026</b>" in text
    assert "<b>New watches: 1</b>\n1. Last (2020) · no diary date" in text
    assert "<b>Removed diary entries: 1</b>\n1. Gamma (2003) · 2026-02-04" in text
    assert "<b>Removed films: 1</b>\n1. Delta (2004)" in text
    assert "<b>Removed reviews ≡: 1</b>\n1. Alpha (2001) · 2026-02-01" in text
    assert "Changed ratings" not in text and "Rewatches" not in text


def test_totals_match_the_chart_loader():
    lib = ann()
    lib.ratings["a"]["Rating"] = "1"  # the diary rating wins, as in the charts
    lib.film("r", "Only Rated", 1990, "5")
    path = lib.zip(D1)
    films, average = h.library_totals(h.read_snapshot(path, NOW).state)
    _, catalog, _, film_ratings = load_export(path)
    assert films == catalog[["Name", "Year"]].drop_duplicates().shape[0] == 5
    assert abs(average - pd.to_numeric(film_ratings["Rating"]).mean()) < 1e-9


def test_no_changes_saves_no_items():
    db, lib = LocalDb(), ann()
    send(db, lib.zip(D1))
    items = db.con.execute("SELECT COUNT(*) FROM owner_export_change").fetchone()[0]
    status, [text] = send(db, lib.zip(D2))
    assert status == "compared" and "No changes since the previous export." in text
    assert "Films: 4 → <b>4</b>\n" in text
    assert db.con.execute("SELECT COUNT(*) FROM owner_export_change").fetchone()[0] == items
    assert db.con.execute("SELECT MAX(seq) FROM owner_export").fetchone()[0] == 2


def test_same_zip_again_and_retried_job():
    db, lib = LocalDb(), ann()
    first = lib.zip(D1)
    send(db, first)
    before = db.dump()
    status, [text] = send(db, first)
    assert status == "repeated" and "already saved as the baseline" in text
    assert db.dump() == before
    lib.film("n", "New", 2026)
    second = lib.zip(D2)
    _, [original] = send(db, second)
    before = db.dump()
    status, [again] = send(db, second)
    assert status == "repeated" and "already processed" in again
    assert again.replace("<i>This ZIP was already processed. Here is the same comparison again.</i>\n", "") == original
    assert db.dump() == before


def test_older_zip_changes_nothing():
    db, lib = LocalDb(), ann()
    old, never_sent = lib.zip(D1), lib.zip((2026, 12, 5, 0, 0, 0))
    send(db, old)
    lib.film("n", "New", 2026)
    send(db, lib.zip(D2))
    before = db.dump()
    for path in (old, never_sent):
        status, [text] = send(db, path)
        assert status == "older" and "older than the last saved one (<b>20 December 2026</b>)" in text
    assert db.dump() == before


def test_mini_app_older_zip_replaces_the_saved_library():
    db, lib = LocalDb(), ann()
    old = lib.zip(D1)
    send(db, old)
    lib.film("n", "New", 2026)
    send(db, lib.zip(D2))
    status, _ = send(db, old, env={**ENV, "LETTERBOXD_APP": "true"})
    assert status == "compared"
    assert h.load_library(db, ANN).exported_at.startswith("2026-12-01")
    assert "New" not in {item.name for item in h.load_library(db, ANN).state["film"].values()}


def test_same_day_exports_show_the_time():
    db, lib = LocalDb(), ann()
    send(db, lib.zip((2026, 12, 20, 9, 0, 0)))
    _, [text] = send(db, lib.zip((2026, 12, 20, 18, 30, 0)))
    assert "Previous export: <b>20 December 2026, 09:00 UTC</b>" in text and "20 December 2026, 18:30 UTC" in text


def test_export_date_is_utc_summer_and_winter():
    lib = ann()
    for when, local_day in (((2026, 12, 20, 15, 38, 0), 21), ((2026, 7, 1, 15, 0, 0), 2)):
        path = lib.zip(when)
        with zipfile.ZipFile(path) as zf:
            assert zf.getinfo("diary.csv").date_time[2] == local_day
        assert h.read_snapshot(path, NOW).exported_at == datetime(*when).isoformat()


def test_shapes_seen_in_real_exports():
    """Long and numeric titles, one title in two years, no year, a review without text."""
    db, lib = LocalDb(), ann()
    lib.film("s1", "1984", 1956, "3")
    lib.film("s2", "1984", 1984, "4")
    lib.film("s3", "No Year", "")
    lib.film("s4", "Long & <Winding> " * 8, 1970, "2")
    lib.entry("r1", "s2", "2026-03-01", "4", review=" ")
    lib.film("s5", "Fifth", 2005, "5")
    lib.entry("r2", "s5", "2026-03-02", "3")  # rated again later on the film page only
    send(db, lib.zip(D1))
    assert send(db, lib.zip(D2))[1][0].endswith("No changes since the previous export.")
    lib.ratings["s1"]["Rating"] = "3.5"
    lib.reviews["r1"]["Review"] = "<i>Now</i> & then"
    lib.entry("r3", "s3", "2026-12-21", review="<b>unclosed")
    lib.entry("r4", "s4", "2026-12-22", "2")
    _, [text] = send(db, lib.zip(D3))
    assert "1984 (1956): 3 → 3.5" in text and "Changed ratings: 1<" in text
    assert "<b>Edited reviews ≡: 1</b>\n1. 1984 (1984)" in text
    assert "No Year <b>≡</b> · 2026-12-21" in text
    assert "Long &amp; &lt;Winding&gt;" in text and "... (1970) · 2026-12-22 · 2" in text
    assert "unclosed" not in text and "then" not in text


def test_implausible_zip_dates_fall_back_to_the_logged_day():
    lib = ann()
    for when in ((1980, 1, 1, 0, 0, 0), (2030, 1, 1, 0, 0, 0), (2025, 1, 1, 0, 0, 0)):
        assert h.read_snapshot(lib.zip(when), NOW).exported_at == "2026-02-03", when
    assert h._is_older("2026-12-01", "2026-12-20T09:00:00")
    assert not h._is_older("2026-12-20", "2026-12-20T09:00:00")


def test_owners_are_isolated():
    db, a, b = LocalDb(), ann(), Library("bob")
    b.film("a", "Alpha", 2001, "1")
    b.film("x", "Bob Secret", 1999, "2")
    b.entry("k", "x", "2026-03-01", "2")
    send(db, a.zip(D1), ANN)
    status, [text] = send(db, b.zip(D2), BOB)
    assert status == "baseline" and "Films: <b>2</b>" in text
    a.film("n", "New", 2026)
    _, [text] = send(db, a.zip(D3), ANN)
    assert "Bob Secret" not in text and "Films: 4 → <b>5</b>" in text and "Removed" not in text
    _, [text] = send(db, b.zip(D3), BOB)
    assert "No changes" in text and "Gamma" not in text

    for owner in (ANN, BOB):
        assert set(h._load_changes(db, owner)) <= {e["export_id"] for e in h._saved_exports(db, owner)}

    # Owners receive each other's ZIPs as forwards. Sending one back must not mix them.
    before = db.dump()
    text = note(db, a.zip(D3), BOB)
    assert "belongs to the Letterboxd account <b>ann</b>" in text and "<b>bob</b>" in text
    assert db.dump() == before
    kept = db.dump(ANN)
    assert h.forget(db, BOB) and db.dump(BOB) == [] and db.dump(ANN) == kept
    assert "another owner's chat" in note(db, a.zip(D3), BOB)
    assert db.dump(BOB) == []


def test_nothing_happens_for_anyone_else():
    db, path = LocalDb(), ann().zip(D1)
    db.calls = 0
    for env in ({**ENV, "CHAT_ID": EVE}, {"CHAT_ID": ANN}, {**ENV, "CHAT_ID": "-1001"}, dict(ENV)):
        assert h.run("compare", env, path, db) == ("skipped", [])
    assert db.calls == 0 and db.dump() == []


def test_mini_app_remember_keeps_each_telegram_account_apart():
    db, lib = LocalDb(), ann()
    path = lib.zip(D1)
    note_dir = TMP / "app-note"
    note_dir.mkdir(exist_ok=True)
    env = {
        **ENV, "CHAT_ID": EVE, "LETTERBOXD_APP": "true", "RUNNER_TEMP": str(note_dir),
        "GITHUB_EVENT_PATH": str(note_dir / "event.json"),
    }
    (note_dir / "event.json").write_text('{"inputs":{"source":"zip"}}', encoding="utf-8")
    assert h.run("remember", env, path, db) == ("saved", [])
    assert h.load_library(db, EVE).account == "ann"
    assert h.load_library(db, ANN) is None

    # The same Letterboxd export can be stored for another Mini App user. Rows stay keyed by Telegram id.
    other = {**env, "CHAT_ID": "1004"}
    assert h.run("remember", other, path, db) == ("saved", [])
    assert h.load_library(db, "1004").account == "ann"
    assert {row[0] for row in db.dump(EVE)} == {EVE}
    assert {row[0] for row in db.dump("1004")} == {"1004"}

    # An owner can still save that Letterboxd account: Mini App rows are not owner chats.
    assert send(db, path, ANN)[0] == "baseline"
    assert h.load_library(db, ANN).account == "ann"
    assert "another owner's chat" in note(db, path, BOB)

    # STATS does not replace a library that is already saved.
    lib.film("n", "New", 2026)
    (note_dir / "event.json").write_text('{"inputs":{"source":"library"}}', encoding="utf-8")
    before = db.dump(EVE)
    assert h.run("remember", env, lib.zip(D2), db) == ("kept", [])
    assert db.dump(EVE) == before

    # A later ZIP of the same Letterboxd account becomes the new baseline.
    (note_dir / "event.json").write_text('{"inputs":{"source":"zip"}}', encoding="utf-8")
    assert h.run("remember", env, lib.zip(D2), db) == ("saved", [])
    assert h.load_library(db, EVE).exported_at != h.load_library(db, "1004").exported_at

    # An older ZIP of that account replaces the Mini App library too.
    assert h.run("remember", env, path, db) == ("saved", [])
    assert h.load_library(db, EVE).exported_at == h.load_library(db, "1004").exported_at


def test_mini_app_without_a_login_keeps_the_zip_and_says_so():
    db = LocalDb()
    note_dir = TMP / "no-login"
    note_dir.mkdir(exist_ok=True)
    env = {
        **ENV, "CHAT_ID": EVE, "LETTERBOXD_APP": "true", "RUNNER_TEMP": str(note_dir),
        "GITHUB_EVENT_PATH": str(note_dir / "event.json"),
    }
    (note_dir / "event.json").write_text('{"inputs":{"source":"zip"}}', encoding="utf-8")
    path = ann().zip(D1, profile=False)
    assert h.run("remember", env, path, db) == ("no account", [])
    assert db.dump() == []
    assert (note_dir / "letterboxd-app-note").read_text(encoding="utf-8") == h.APP_NOTE_NO_LOGIN

    zip_out = note_dir / "fallback.zip"
    (note_dir / "event.json").write_text('{"inputs":{"source":"library"}}', encoding="utf-8")
    status, messages = h.run("rebuild", {**env, "APP_ZIP": str(path)}, zip_out, db)
    assert status == "zip fallback" and messages == []
    assert zip_out.read_bytes() == path.read_bytes()
    assert (note_dir / "letterboxd-app-note").read_text(encoding="utf-8") == h.APP_NOTE_NO_LOGIN


def test_app_note_asks_for_a_zip_when_feed_entries_may_be_missing():
    sync = type("Sync", (), {"gap_until": "2026-12-01T00:00:00"})()
    saved = type("Saved", (), {"stopped": None, "sync": sync})()
    assert h.APP_NOTE_GAP in h.app_library_note(saved, True)
    assert h.APP_NOTE_UNREAD in h.app_library_note(saved, False)
    saved.stopped = "refused"
    assert h.app_library_note(saved, False).startswith(h.APP_NOTE_STOPPED)
    saved.stopped = None
    saved.sync.gap_until = None
    assert h.app_library_note(saved, True) == ""


def test_chart_filters_do_not_change_the_saved_state():
    db, path = LocalDb(), ann().zip(D1)
    env = {**ENV, "CHAT_ID": ANN, "LETTERBOXD_DATE_FROM": "2026-02-02", "LETTERBOXD_DATE_TO": "2026-02-02",
           "LETTERBOXD_SHOW_LIKES": "false", "LETTERBOXD_INCLUDE_DRAMA": "false"}
    assert h.run("compare", env, path, db)[0] == "baseline"
    kinds = dict(db.con.execute("SELECT kind, COUNT(*) FROM owner_export_change GROUP BY kind").fetchall())
    assert kinds == {"film": 4, "diary": 3, "rating": 3, "like": 1, "review": 1}


def test_scale_and_mark_toggles():
    db, lib = LocalDb(), ann()
    send(db, lib.zip(D1))
    lib.film("n", "New", 2026, "3.5", liked="2026-12-02")
    env = {**ENV, "LETTERBOXD_RATING_SCALE": "100", "LETTERBOXD_SHOW_LIKES": "false", "LETTERBOXD_SHOW_REVIEWS": "false"}
    _, [text] = send(db, lib.zip(D2), env=env)
    assert "New (2026) · no diary date · 70" in text and "<b>New likes: 1</b>" in text
    assert "Average rating: 63 → <b>65</b> (+2)" in text
    assert "♥" not in text and "≡" not in text


def test_failed_save_keeps_the_previous_state():
    lib = ann()
    first = lib.zip(D1)
    lib.film("n", "New", 2026)
    second = lib.zip(D2)
    for broken in ("INSERT OR IGNORE INTO owner_export ", "INSERT OR IGNORE INTO owner_export_change", "UPDATE"):
        for clean_up_fails in (False, True):
            db = LocalDb()
            send(db, first)
            before = db.dump()

            def fail(sql):
                if sql.startswith(broken) or (clean_up_fails and sql.startswith("DELETE")):
                    raise h.DbError("network")

            db.fail = fail
            status, [text] = h.run("compare", {**ENV, "CHAT_ID": ANN}, second, db)
            assert status == "failed (database: network)" and "Charts are not affected" in text
            db.fail = None
            if not clean_up_fails:
                assert db.dump() == before
            status, [text] = send(db, second)
            assert status == "compared" and "<b>New watches: 1</b>" in text
            # A later save removes what a dead job left behind.
            send(db, lib.zip(D3), now=NOW + timedelta(days=1))
            assert db.con.execute("SELECT COUNT(*) FROM owner_export WHERE seq IS NULL").fetchone()[0] == 0
            orphans = "SELECT COUNT(*) FROM owner_export_change WHERE export_id NOT IN (SELECT export_id FROM owner_export)"
            assert db.con.execute(orphans).fetchone()[0] == 0


def test_access_check_changes_nothing():
    db = LocalDb()
    send(db, ann().zip(D1))
    schema = "SELECT name, sql FROM sqlite_master ORDER BY name"
    before = db.dump(), [tuple(r) for r in db.con.execute(schema)]
    h.check_access(db)
    h.migrate(db)
    assert (db.dump(), [tuple(r) for r in db.con.execute(schema)]) == before


def test_an_incomplete_stage_is_never_published():
    db, path = LocalDb(), ann().zip(D1)
    db.fail = lambda sql: sql.startswith("INSERT OR IGNORE INTO owner_export_change")  # silently lost
    try:
        send(db, path)
    except h.DbError as err:
        assert err.reason == "conflict"
    else:
        raise AssertionError("published without its rows")
    assert db.dump() == []


def test_lost_response_after_publish():
    """The UPDATE worked but its answer never arrived. The history is intact and the ZIP can be resent."""
    for only_once in (False, True):
        db, lib = LocalDb(), ann()
        send(db, lib.zip(D1))
        lib.film("n", "New", 2026)
        second = lib.zip(D2)
        seen = []

        def fail(sql):
            if seen and not (only_once and len(seen) > 1):
                seen.append(1)
                raise h.DbError("network")
            if sql.startswith("UPDATE"):
                seen.append(1)

        db.fail = fail
        assert h.run("compare", {**ENV, "CHAT_ID": ANN}, second, db)[0] == "failed (database: network)"
        db.fail = None
        status, [text] = send(db, second)
        assert status == "repeated" and "<b>New watches: 1</b>" in text


def test_two_jobs_at_once():
    db, lib = LocalDb(), ann()
    send(db, lib.zip(D1))
    lib.film("n", "New", 2026)
    second = lib.zip(D2)
    lib.film("m", "Newer", 2026)
    third = lib.zip(D3)
    started = []

    def race(sql):
        if sql.startswith("UPDATE") and not started:
            started.append(1)
            send(db, second)

    db.fail = race
    status, [text] = send(db, third)
    assert status == "compared"
    assert "Previous export: <b>20 December 2026</b>" in text and "<b>New watches: 1</b>\n1. Newer" in text
    assert [r[0] for r in db.con.execute("SELECT seq FROM owner_export ORDER BY seq").fetchall()] == [1, 2, 3]


def test_forget():
    db, lib = LocalDb(), ann()
    env = {"CHAT_ID": ANN}
    assert "no saved library history" in h.run("forget", env, db=db)[1][0]
    send(db, lib.zip(D1))
    status, [text] = h.run("forget", env, db=db)
    assert status == "forgotten" and "deleted" in text and db.dump() == []
    assert send(db, lib.zip(D1))[0] == "baseline"
    assert h.run("forget", {"CHAT_ID": "1 OR 1=1"}, db=db)[0].startswith("failed") and db.dump()


def test_forget_while_a_job_is_saving():
    for moment in ("INSERT OR IGNORE INTO owner_export_change", "UPDATE"):
        db, once = LocalDb(), []

        def forget(sql):
            if sql.startswith(moment) and not once:
                once.append(1)
                h.forget(db, ANN)

        db.fail = forget
        assert send(db, ann().zip(D1))[0] == "baseline"  # started over, complete
        counts = db.con.execute(
            "SELECT change_count, (SELECT COUNT(*) FROM owner_export_change) FROM owner_export"
        ).fetchall()
        assert [tuple(c) for c in counts] == [(12, 12)]

    # The job dies right after /forget: its last insert must not bring rows back.
    db, once = LocalDb(), []

    def forget_then_die(sql):
        if once and not sql.startswith("INSERT"):
            raise h.DbError("network")
        if sql.startswith("INSERT OR IGNORE INTO owner_export_change") and not once:
            h.forget(db, ANN)
            once.append(1)

    db.fail = forget_then_die
    assert h.run("compare", {**ENV, "CHAT_ID": ANN}, ann().zip(D1), db)[0].startswith("failed")
    assert db.dump() == []


def test_partial_and_foreign_zips():
    db, lib = LocalDb(), ann()
    assert "has no ratings.csv" in note(db, lib.zip(D1, skip=("ratings.csv",)))
    assert "profile.csv" in note(db, lib.zip(D1, profile=False))
    assert db.dump() == []
    send(db, lib.zip(D1, prefix="letterboxd-ann/"))  # re-zipped folder
    before = db.dump()
    assert "has no likes/films.csv, but the previous export did" in note(db, lib.zip(D2, skip=("likes/films.csv",)))
    assert db.dump() == before
    bad = TMP / "bad.zip"
    bad.write_bytes(b"not a zip")
    assert h.run("compare", {**ENV, "CHAT_ID": ANN}, bad, db) == ("unreadable zip", [])


def test_renamed_film_and_changed_uris_are_not_changes():
    db, lib = LocalDb(), ann()
    send(db, lib.zip(D1))
    for part in (lib.watched, lib.ratings, lib.diary):
        for row in part.values():
            if row["Name"] == "Gamma":
                row.update(Name="Gamma Rays", Year=2005)
    _, [text] = send(db, lib.zip(D2))
    assert "No changes" in text
    for part in (lib.watched, lib.ratings, lib.diary, lib.likes, lib.reviews):
        for slug, row in part.items():
            row["Letterboxd URI"] = f"https://letterboxd.com/film/{slug}/"
    _, [text] = send(db, lib.zip(D3))
    assert "No changes" in text


def test_long_lists_fit_telegram():
    db, lib = LocalDb(), ann()
    send(db, lib.zip(D1))
    for i in range(1500):
        day = f"2026-{1 + i % 12:02d}-{1 + i % 28:02d}"
        lib.film(f"n{i}", f"\U0001f3ac & <{i}> " + "Very Long Name " * 12, 1950 + i % 70, "3.5", liked=day)
        lib.entry(f"d{i}", f"n{i}", day, "3.5", rewatch=i % 3 == 0, review="text " * 50)
    status, messages = send(db, lib.zip(D2))
    assert status == "compared" and 1 < len(messages) <= 6
    text = "\n".join(messages)
    assert "<b>New watches: 1000</b>" in text and "<b>Rewatches: 500</b>" in text
    assert "<i>… and 980 more</i>" in text
    for message in messages:
        assert h._telegram_length(message) <= 4096
        assert message.count("<b>") == message.count("</b>") and not message.rstrip().endswith(":")
    exports = h._saved_exports(db, ANN)
    assert h._state_after(exports, h._load_changes(db, ANN)) == h.read_snapshot(lib.zip(D2), NOW).state


def test_public_log_has_fixed_words_only():
    path, out = ann().zip(D1), TMP / "out.json"
    saved = dict(os.environ)
    for name in ("CLOUDFLARE_API_TOKEN", "GITHUB_ACTIONS"):
        os.environ.pop(name, None)
    try:
        for extra in ({}, {"CLOUDFLARE_API_TOKEN": "cf-secret", "CLOUDFLARE_ACCOUNT_ID": "a", "LETTERBOXD_D1_DATABASE_ID": "d",
                           "LETTERBOXD_D1_API": "nonsense://"}):
            os.environ.update({**ENV, "CHAT_ID": ANN, **extra})
            log = io.StringIO()
            with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
                h.time.sleep, nap = (lambda s: None), h.time.sleep
                code = h.main(["x", "compare", str(out), str(path)])
                h.time.sleep = nap
            assert code == 1 and log.getvalue().startswith("library history: failed (")
            for private in (ANN, "Alpha", "ann", "Good.", "cf-secret"):
                assert private not in log.getvalue().replace("CLOUDFLARE_API_TOKEN is missing", "")
            assert json.loads(out.read_text())["messages"]
    finally:
        os.environ.clear()
        os.environ.update(saved)


def test_http_client():
    replies, seen = [], []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append((dict(self.headers), json.loads(self.rfile.read(int(self.headers["content-length"])))))
            code, body = replies.pop(0)
            self.send_response(code)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    nap, h.time.sleep = h.time.sleep, lambda s: None
    try:
        db = h.D1.from_env({"LETTERBOXD_D1_API": f"http://127.0.0.1:{server.server_port}", "CLOUDFLARE_API_TOKEN": "tok",
                            "CLOUDFLARE_ACCOUNT_ID": "acc", "LETTERBOXD_D1_DATABASE_ID": "db"})
        good = (200, {"success": True, "result": [{"results": [{"a": 1}], "meta": {"rows_written": 3}}]})
        replies[:] = [(500, {}), (429, {}), good]
        assert db.query("SELECT ?1", [5]) == [{"a": 1}] and db.rows_written == 3 and len(seen) == 3
        assert seen[0][1] == {"sql": "SELECT ?1", "params": ["5"]}
        one, two = ({"results": [{"n": n}], "meta": {"rows_written": n}} for n in (1, 2))
        replies[:] = [(200, {"success": True, "result": [one]}), (200, {"success": True, "result": [one, two]})]
        assert db.batch([("SELECT ?1", ["é"]), ("SELECT 2", [])]) == [[{"n": 1}], [{"n": 2}]]  # half an answer is none
        assert seen[-1][1] == {"batch": [{"sql": "SELECT ?1", "params": ["é"]}, {"sql": "SELECT 2", "params": []}]}
        assert db.rows_written == 6
        for body, reason in (("no such table: owner_export: SQLITE_ERROR", "no table"),
                             ("You have exceeded the daily write limit", "limit"), ("secret detail", "http 400")):
            replies[:] = [(400, {"success": False, "errors": [{"message": body}]})]
            try:
                db.query("SELECT 1")
            except h.DbError as err:
                assert err.reason == reason
            else:
                raise AssertionError(reason)

        # migrate proves read and write access first and stops at the first refusal.
        env = {"LETTERBOXD_D1_API": f"http://127.0.0.1:{server.server_port}", "CLOUDFLARE_API_TOKEN": "tok",
               "CLOUDFLARE_ACCOUNT_ID": "acc", "LETTERBOXD_D1_DATABASE_ID": "db"}
        denied = {"success": False, "errors": [{"code": 10000, "message": "Authentication error"}]}
        for answers, words in (
            ([(401, denied)], "has no access to this D1 database"),
            ([(403, {"errors": [{"code": 7403}]})], "has no access to this D1 database"),
            ([good, (403, denied)], "can read this D1 database but not write"),
            ([good, (400, {"errors": [{"code": 7500, "message": "not allowed"}]})], "can read this D1 database but not write"),
            ([(404, {})], "Check CLOUDFLARE_ACCOUNT_ID"),
        ):
            seen.clear()
            replies[:] = list(answers)
            status, messages = h.run("migrate", env)
            assert status.startswith("failed. ") and words in status and messages == [], status
            assert "tok" not in status.replace("token", "").replace("TOKEN", "")
            assert not any("CREATE" in body["sql"] for _, body in seen) and not replies
        replies[:] = [good] * 8
        seen.clear()
        with contextlib.redirect_stdout(io.StringIO()):
            assert h.run("migrate", env) == ("migrated", [])
        assert [body["sql"].split()[0] for _, body in seen] == ["SELECT", "DROP", *["CREATE"] * 6]
        replies[:] = [(401, denied)]
        status, [text] = h.run("compare", {**env, **ENV, "CHAT_ID": ANN}, ann().zip(D1))
        assert status == "failed (database: no access)" and "CLOUDFLARE_API_TOKEN cannot use the D1 database" in text
    finally:
        h.time.sleep = nap
        server.shutdown()


def main() -> int:
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
    print("test_letterboxd_history: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

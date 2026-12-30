#!/usr/bin/env python3
"""RSS storage: made-up entries against a local SQLite copy of the D1 schema."""

from __future__ import annotations

import contextlib
import io
import random
import sqlite3
from datetime import datetime, timedelta, timezone

import letterboxd_history as h
import letterboxd_rss as r
import letterboxd_rss_store as s

ANN, BOB = "1001", "1002"
FEED = ("owner_feed", "owner_feed_entry")
EXPORT = ("owner_export", "owner_export_change")


def at(day, hour=12):
    return datetime(2026, 12, 1, hour, tzinfo=timezone.utc) + timedelta(days=day - 1)


class LocalDb:
    """D1.query and D1.batch over SQLite. hook(sql) runs before each statement and may raise."""

    def __init__(self, migrate=True):
        self.con = sqlite3.connect(":memory:", isolation_level=None)
        self.con.row_factory = sqlite3.Row
        self.hook = self.before_batch = None
        self.sent = []
        if migrate:
            h.migrate(self)

    def query(self, sql, params=()):
        self.sent.append(sql)
        if self.hook:
            self.hook(sql)
        try:
            return [dict(r) for r in self.con.execute(sql, {str(n): str(p) for n, p in enumerate(params, 1)})]
        except sqlite3.OperationalError as err:
            raise h.DbError("no table" if "no such table" in str(err) else "http 400") from None

    def batch(self, statements):
        if self.before_batch:
            self.before_batch()
        self.con.execute("BEGIN")
        try:
            out = [self.query(*statement) for statement in statements]
        except BaseException:
            self.con.execute("ROLLBACK")
            raise
        self.con.execute("COMMIT")
        return out

    def dump(self, *tables, owner=None):
        where = f" WHERE owner_id = '{owner}'" if owner else ""
        return [(t, *row) for t in tables or EXPORT + FEED for row in self.con.execute(f"SELECT * FROM {t}{where}")]

    def once(self, action):
        """Run something else in the gap between load() and the save."""

        def run():
            self.before_batch = None
            action()

        self.before_batch = run


def entry(number, name, day, published, **extra):
    base = r.Entry(
        str(number), "review" if extra.get("body") else "watch", name, 2001, f"2026-12-{day:02d}" if day else None,
        None, 0, 0, None, 77, published, published.date().isoformat(),
    )
    return base._replace(**extra)


def library(*rows, likes=()):
    """(uri, name, day, rating) → state of an export."""
    items = {u: h.Item(n, 2001, f"2026-12-{d:02d}", f"2026-12-{d:02d}", v, 0, "tv", None) for u, n, d, v in rows}
    films = {f"f-{n}": h.Item(n, 2001, "2026-12-01", *[None] * 5) for _, n, *_ in rows}
    liked = {f"f-{n}": films[f"f-{n}"] for n in likes}
    return {"film": films, "diary": items, "rating": {}, "like": liked, "review": {}}


def export(db, lib, when, owner=ANN, account="ann"):
    snapshot = h.Snapshot(lib, account, when.replace(tzinfo=None).isoformat(), f"{owner}{when}", ())
    return h.process_export(db, owner, snapshot, {}, when)[0]


def merged(saved):
    return r.merged_library(saved.library, saved.sync, saved.exported_at)


def check(db, day, *entries, owner=ANN, account="ann"):
    return s.record_check(db, owner, account, list(entries), at(day))


ALPHA = entry(1, "Alpha", 18, at(18), rating=4.0)
BETA = entry(2, "Beta", 21, at(21), rating=2.5, liked=1, rewatch=1, body="Fine.\n\n\"Quoted\" 'text' \U0001f3ac")
GAMMA = entry(3, "Gamma", None, at(22), body="No day.", year=None, tmdb_id=None)
LIB = library(("u1", "Alpha", 18, 4.0))


def start(**kwargs):
    db = LocalDb(**kwargs)
    export(db, LIB, at(20))
    return db


# ----------------------------------------------------------------------------


def test_round_trip():
    db = start()
    saved = check(db, 23, GAMMA, BETA, ALPHA)
    again = s.load(db, ANN)
    assert again.sync == saved.sync and again.library == LIB and (again.account, again.exported_at) == (
        "ann", "2026-12-20T12:00:00",
    )
    assert again.sync.checked_at == at(23) and again.sync.gap_until is None
    assert {i: row.zip_key for i, row in again.sync.rows.items()} == {"1": "u1", "2": None, "3": None}
    assert [row.entry for row in again.sync.rows.values()] == [ALPHA, BETA, GAMMA]
    assert merged(again)["review"]["rss:2"].body == BETA.body
    # A gap, and an entry that already left the feed.
    saved = check(db, 26, entry(4, "Delta", 25, at(25)))
    again = s.load(db, ANN)
    assert again.sync == saved.sync and again.sync.gap_until == at(25) and again.sync.rows["2"].seen_at == at(23)


def test_repeated_check_changes_nothing():
    db = start()
    first = check(db, 23, BETA, ALPHA)
    before = db.dump()
    assert check(db, 23, BETA, ALPHA).sync == first.sync and db.dump() == before
    # The same feed later: only the time of the check moves, no entry is written again.
    db.sent.clear()
    assert merged(check(db, 24, BETA, ALPHA)) == merged(first)
    assert not any("INTO owner_feed_entry" in sql or sql.startswith("DELETE") for sql in db.sent)
    assert db.dump(*EXPORT, "owner_feed_entry") == [row for row in before if row[0] != "owner_feed"]
    # An empty feed is not a check.
    before = db.dump()
    assert check(db, 25).sync.checked_at == at(24) and db.dump() == before


def test_edit_and_removal_are_stored():
    db = start()
    check(db, 22, BETA, ALPHA)
    check(db, 23, BETA._replace(kind="watch", body=None, rating=None, watched_on="2026-12-20"), ALPHA)
    row = s.load(db, ANN).sync.rows["2"].entry
    assert (row.kind, row.body, row.rating, row.watched_on) == ("watch", None, None, "2026-12-20")
    # Two checks without it. The count survives between runs.
    check(db, 24, ALPHA)
    assert s.load(db, ANN).sync.rows["2"].misses == 1
    check(db, 25, ALPHA)
    assert list(s.load(db, ANN).sync.rows) == ["1"] and len(db.dump("owner_feed_entry")) == 1


def test_nothing_to_add_to():
    db = LocalDb()
    assert s.load(db, ANN) is None and check(db, 21, ALPHA) is None and db.dump() == []
    # A ZIP that is still being saved does not count.
    db.query("INSERT INTO owner_export VALUES (?1, 'x', NULL, 'ann', 'z', '2026-12-20', 0, '2026-12-20', NULL)", [ANN])
    assert check(db, 21, ALPHA) is None and db.dump(*FEED) == []


def test_owners_are_separate():
    db = start()
    export(db, library(("u9", "Omega", 18, 1.0)), at(20), BOB, "bob")
    check(db, 22, BETA, ALPHA)
    before = db.dump(owner=ANN)
    other = ALPHA._replace(name="Omega", rating=1.0)  # the same entry numbers
    saved = check(db, 22, BETA._replace(name="Zeta"), other, owner=BOB, account="bob")
    assert {row.entry.name for row in saved.sync.rows.values()} == {"Omega", "Zeta"}
    for day in (23, 24):
        check(db, day, other, owner=BOB, account="bob")
    assert db.dump(owner=ANN) == before and len(db.dump("owner_feed_entry", owner=BOB)) == 1
    # A feed read for one account is never stored under another.
    before = db.dump()
    assert check(db, 25, BETA, owner=BOB, account="ann") is None and db.dump() == before
    kept = db.dump(owner=ANN)
    assert h.forget(db, BOB) and db.dump() == kept != before


def test_every_statement_names_the_owner():
    db = start()
    db.sent.clear()
    check(db, 22, BETA, ALPHA)
    check(db, 23, ALPHA)
    check(db, 24, ALPHA)
    account = s.feed_account(db, ANN).account
    s.record_limit(db, ANN, account, s.Limit(1, at(24), at(24)))
    s.end_limit(db, ANN, account)
    s.record_stop(db, ANN, account, s.REFUSED)
    assert s.feed_account(db, ANN)[:2] == (account, s.REFUSED)
    h.forget(db, ANN)
    statements = [sql for sql in db.sent if "owner_feed" in sql]
    assert len(statements) > 8 and any(sql.startswith("DELETE FROM owner_feed_entry") for sql in statements)
    for sql in statements:
        assert "owner_id = ?1" in sql, sql


# --- a new ZIP --------------------------------------------------------------


def test_new_export_wins():
    db = start()
    gone = entry(5, "Gone", 22, at(22))
    check(db, 23, gone, BETA, ALPHA._replace(rating=1.0))
    lib = library(("u1", "Alpha", 17, 5.0), ("u2", "Beta", 21, 3.0))
    assert export(db, lib, at(24)) == "compared"
    saved = s.load(db, ANN)
    assert merged(saved) == lib  # right after the ZIP, before any other check
    saved = check(db, 25, BETA._replace(rating=3.0, rewatch=0, body=None, kind="watch", liked=1),
                  ALPHA._replace(rating=5.0, watched_on="2026-12-17"))
    assert merged(saved) == merged(s.load(db, ANN)) == lib  # nor does the old like come back
    assert {i: row.zip_key for i, row in saved.sync.rows.items()} == {"1": "u1", "2": "u2"}


def test_new_export_clears_the_gap():
    db = start()
    assert check(db, 23, BETA).sync.gap_until == at(21)
    export(db, LIB, at(22))
    assert s.load(db, ANN).sync.gap_until is None
    check(db, 24, BETA)
    assert s.load(db, ANN).sync.gap_until is None


def test_export_saved_during_a_check():
    db = start()
    check(db, 22, BETA, ALPHA)
    lib = library(("u1", "Alpha", 18, 5.0), ("u2", "Beta", 21, 1.0))
    db.once(lambda: export(db, lib, at(24)))
    # The check started on day 23, so the export made on day 24 knows better.
    assert merged(check(db, 23, BETA, ALPHA)) == merged(s.load(db, ANN)) == lib
    # The same when it is the first check ever.
    db = start()
    db.once(lambda: export(db, lib, at(24)))
    assert merged(check(db, 23, BETA, ALPHA)) == merged(s.load(db, ANN)) == lib


# --- parallel and broken saves ----------------------------------------------


def test_two_checks_at_once():
    for first_ever in (True, False):
        db = start()
        if not first_ever:
            check(db, 21, ALPHA)
        db.once(lambda: check(db, 23, BETA, ALPHA))
        check(db, 24, GAMMA, BETA, ALPHA)
        assert set(s.load(db, ANN).sync.rows) == {"1", "2", "3"} and s.load(db, ANN).sync.checked_at == at(24)
        # The slower one started earlier: the newer result stays.
        db.once(lambda: check(db, 27, GAMMA, BETA._replace(rating=5.0), ALPHA))
        check(db, 26, GAMMA, BETA, ALPHA)
        saved = s.load(db, ANN).sync
        assert saved.checked_at == at(27) and saved.rows["2"].entry.rating == 5.0


def test_endless_conflict_gives_up():
    db = start()
    day = [30]

    def again():
        day[0] -= 1
        db.before_batch = None
        s.record_check(db, ANN, "ann", [ALPHA], at(21) + timedelta(minutes=30 - day[0]))
        db.before_batch = again

    db.before_batch = again
    try:
        check(db, 24, BETA, ALPHA)
    except h.DbError as err:
        assert err.reason == "conflict"
    else:
        raise AssertionError("expected a conflict")


def test_failure_at_any_point_changes_nothing():
    def ready():
        db = start()
        check(db, 22, BETA, ALPHA)
        check(db, 23, ALPHA)
        return db

    probe = ready()
    probe.sent.clear()
    want = check(probe, 24, GAMMA, ALPHA).sync  # updates, adds and removes entries
    assert len(probe.sent) == 8
    for n in range(len(probe.sent)):
        db, count = ready(), [0]
        before = db.dump()

        def fail(sql):
            count[0] += 1
            if count[0] == n + 1:
                raise h.DbError("network")

        db.hook = fail
        try:
            check(db, 24, GAMMA, ALPHA)
        except h.DbError:
            pass
        else:
            raise AssertionError(n)
        db.hook = None
        assert db.dump() == before, n
        assert check(db, 24, GAMMA, ALPHA).sync == want == s.load(db, ANN).sync


def test_lost_response():
    """The batch was saved, but its answer was lost and the client sent it again."""
    db = start()
    run = db.batch
    db.batch = lambda statements: (run(statements), run(statements))[1]
    saved = check(db, 22, BETA, ALPHA)
    assert s.load(db, ANN).sync == saved.sync
    assert check(db, 23, BETA, ALPHA) and s.load(db, ANN).sync.checked_at == at(23)


# --- /forget ----------------------------------------------------------------


def test_forget_deletes_the_feed_too():
    db = start()
    check(db, 22, BETA, ALPHA)
    status, [text] = h.run("forget", {"CHAT_ID": ANN}, db=db)
    assert status == "forgotten" and "deleted" in text and db.dump() == []
    assert check(db, 23, BETA, ALPHA) is None and db.dump() == []


def test_forget_during_a_check():
    for checked_before in (True, False):
        db = start()
        if checked_before:
            check(db, 21, ALPHA)
        db.once(lambda: h.forget(db, ANN))
        assert check(db, 22, BETA, ALPHA) is None and db.dump() == []
        # /forget and a first ZIP of another account, all while the feed was being read.
        db = start()
        if checked_before:
            check(db, 21, ALPHA)
        db.once(lambda: (h.forget(db, ANN), export(db, LIB, at(22), account="new-name")))
        assert check(db, 23, BETA, ALPHA) is None and db.dump(*FEED) == []
    # A check that saves between the deletes of /forget.
    for table in EXPORT + FEED:
        db = start()
        check(db, 21, ALPHA)
        done = []

        def meanwhile(sql):
            if sql.startswith(f"DELETE FROM {table} ") and not done:
                done.append(1)
                check(db, 22, BETA, ALPHA)

        db.hook = meanwhile
        h.forget(db, ANN)
        assert done and db.dump() == [], table


def test_forget_before_the_migration():
    db = LocalDb(migrate=False)
    for statement in (h.MIGRATIONS / "0001_owner_export_history.sql").read_text().split(";"):
        db.con.execute(statement)
    export(db, LIB, at(20))  # comparing exports does not need the new tables either
    assert h.run("forget", {"CHAT_ID": ANN}, db=db)[0] == "forgotten" and db.dump(*EXPORT) == []
    export(db, LIB, at(20))
    try:
        check(db, 22, ALPHA)
    except h.DbError as err:
        assert err.reason == "no table"
    else:
        raise AssertionError("expected no table")
    # Late, and twice: the saved export stays and checks start to work.
    before = db.dump(*EXPORT)
    h.migrate(db)
    h.migrate(db)
    assert db.dump() == before and check(db, 22, ALPHA).sync.rows["1"].zip_key == "u1"


def test_failed_forget_is_reported_and_can_be_repeated():
    for table in FEED:
        db = start()
        check(db, 22, BETA, ALPHA)

        def fail(sql):
            if sql.startswith(f"DELETE FROM {table} "):
                raise h.DbError("network")

        db.hook = fail
        status, [text] = h.run("forget", {"CHAT_ID": ANN}, db=db)
        assert status == "failed (database: network)" and "not fully deleted" in text
        db.hook = None
        h.run("forget", {"CHAT_ID": ANN}, db=db)
        assert db.dump() == []


# ----------------------------------------------------------------------------


def test_random_walk_matches_memory():
    """Storing after every step gives the same as keeping everything in memory."""
    for seed in range(60):
        rnd, db = random.Random(seed), start()
        lib, exported, sync = LIB, "2026-12-20T12:00:00", r.Sync()
        feed, now = [ALPHA], at(20, 13)
        for number in range(10, 40):
            now += timedelta(hours=rnd.randint(1, 9))
            new = entry(number, rnd.choice("ABC"), rnd.randint(17, 21), now, rating=rnd.choice([None, 1.0, 4.5]))
            feed.insert(0, new)
            if rnd.random() < 0.3:
                feed.pop(rnd.randrange(len(feed)))
            if feed and rnd.random() < 0.3:
                n = rnd.randrange(len(feed))
                feed[n] = feed[n]._replace(rating=2.0, watched_on=f"2026-12-{rnd.randint(10, 21)}")
            now += timedelta(minutes=5)
            if rnd.random() < 0.15:
                lib = library(*[(f"u{e.id}", e.name, int(e.watched_on[-2:]), e.rating) for e in feed])
                exported = now.replace(tzinfo=None).isoformat()
                export(db, lib, now)
                sync = r.apply_export(sync, lib, exported)
            now += timedelta(minutes=5)
            sync = r.apply_feed(sync, feed[:6], lib, exported, now)
            assert s.record_check(db, ANN, "ann", feed[:6], now).sync == sync == s.load(db, ANN).sync, seed


def main() -> int:
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            log = io.StringIO()
            with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
                test()
            assert log.getvalue() == "", name  # The run log is public: this code prints nothing.
    print("test_letterboxd_rss_store: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

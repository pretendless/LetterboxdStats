"""The RSS layer in D1. Tables: db/migrations/0002_owner_feed.sql.

    saved = load(db, owner)                                None without a full export
    feed = feed_account(db, owner)                         whose feed to read, before the request
    saved = record_check(db, owner, account, entries, now)
    saved = record_stop(db, owner, account, REFUSED)
    saved = record_limit(db, owner, account, Limit(1, asked_at, retry_at))   HTTP 429
    saved = end_limit(db, owner, account)                  a scheduled check failed in another way
    merged_library(saved.library, saved.sync, saved.exported_at)

A new ZIP needs no call here: load() applies the latest export to the stored entries.
Every statement filters by owner_id. DbError carries fixed words; print nothing else.
"""

from __future__ import annotations

import json
import uuid
from collections import namedtuple
from datetime import datetime

import letterboxd_history as history
from letterboxd_rss import Entry, Row, Sync, apply_export, apply_feed

COLUMNS = (
    "entry_id", "kind", "name", "year", "watched_on", "rating", "rewatch", "liked", "body", "tmdb_id",
    "published_at", "logged_on", "item_key", "seen_at", "misses",
)
# library, exported_at, account: the latest full export. sync: the feed on top of it.
# stopped: why the feed is no longer read, or None. limit: the last answer was HTTP 429.
# base: what _save compares with. result: what a record_ function did, one of the words below.
Saved = namedtuple("Saved", "library exported_at account sync stopped limit base result", defaults=(None,))
Base = namedtuple("Base", "export_id version rows")

# count: scheduled checks in a row that got HTTP 429. retry_at: Retry-After, or asked_at without it.
Limit = namedtuple("Limit", "count asked_at retry_at")
# retry_at: like the one of the limit, but a new export does not end it.
Feed = namedtuple("Feed", "account stopped limit retry_at")

# Values of owner_feed.stopped: refused, missing, or "limited <count> <asked_at> <retry_at>".
# The last one is a stop only from MAX_LIMITED on. A stop holds for the export it was saved
# with, so the next full export starts the checks again. Nothing else does.
REFUSED = "refused"
MISSING = "missing"
LIMITED = "limited"
MAX_LIMITED = 3

SAVED, NEW_GAP, NO_ENTRIES = "saved", "saved, possible gap", "no diary entries"
OLDER, STOPPED, STOPPED_BEFORE = "older copy, nothing saved", "stopped", "stopped before"
WAITING, ENDED = "waiting for the next scheduled check", "no longer waiting"

# ?1 owner, ?2 the export this save was computed from, ?3 the version it read.
LATEST_EXPORT = (
    "EXISTS (SELECT 1 FROM owner_export WHERE owner_id = ?1 AND export_id = ?2 "
    "AND seq = (SELECT MAX(seq) FROM owner_export WHERE owner_id = ?1))"
)
UNCHANGED = f"{LATEST_EXPORT} AND EXISTS (SELECT 1 FROM owner_feed WHERE owner_id = ?1 AND version = ?3)"


def _time(text: str | None) -> datetime | None:
    return datetime.fromisoformat(text) if text else None


def _read_stop(text: str | None) -> tuple[str | None, Limit | None]:
    if not (text or "").startswith(LIMITED):
        return text or None, None
    _, count, asked_at, retry_at = text.split(" ")
    limit = Limit(int(count), _time(asked_at), _time(retry_at))
    return LIMITED if limit.count >= MAX_LIMITED else None, limit


def _stop_text(stopped: str | None, limit: Limit | None) -> str:
    if limit is None:
        return stopped or ""
    return f"{LIMITED} {limit.count} {limit.asked_at.isoformat()} {limit.retry_at.isoformat()}"


def _pack(row: Row, checked_at: datetime | None) -> list:
    *fields, published, logged_on = row.entry
    seen_at = None if row.seen_at == checked_at else row.seen_at.isoformat()
    return [*fields, published.isoformat(), logged_on, row.zip_key, seen_at, row.misses]


def _unpack(values: list, checked_at: datetime | None) -> Row:
    *fields, published, logged_on, zip_key, seen_at, misses = values
    return Row(Entry(*fields, _time(published), logged_on), zip_key, _time(seen_at) or checked_at, misses)


def feed_account(db, owner: str) -> Feed | None:
    """Whose feed to read and what stands in the way, or None without an export."""
    rows = db.query(
        "SELECT e.account, f.stopped, f.base_export_id = e.export_id AS current FROM owner_export e "
        "LEFT JOIN owner_feed f ON f.owner_id = e.owner_id "
        "WHERE e.owner_id = ?1 AND e.seq = (SELECT MAX(seq) FROM owner_export WHERE owner_id = ?1)",
        [owner],
    )
    if not rows:
        return None
    stopped, limit = _read_stop(rows[0]["stopped"])
    retry_at = limit.retry_at if limit else None
    return Feed(rows[0]["account"], *((stopped, limit) if rows[0]["current"] else (None, None)), retry_at)


def load(db, owner: str) -> Saved | None:
    library = history.load_library(db, owner)
    if library is None:
        return None
    try:
        # One statement, so that state and entries come from the same save.
        found = db.query(
            "SELECT f.version, f.base_export_id, f.checked_at, f.gap_until, f.stopped, "
            f"{', '.join('e.' + c for c in COLUMNS)} "
            "FROM owner_feed f LEFT JOIN owner_feed_entry e ON e.owner_id = f.owner_id WHERE f.owner_id = ?1",
            [owner],
        )
    except history.DbError as err:
        if err.reason != "no table":
            raise
        found = []  # Migration 0002 has not run. The export is still good for charts.
    sync, version, rows, stopped, limit = Sync(), "", {}, None, None
    if found:
        state = found[0]
        version, checked_at = state["version"], _time(state["checked_at"])
        stopped, limit = _read_stop(state["stopped"])
        rows = {row["entry_id"]: [row[c] for c in COLUMNS] for row in found if row["entry_id"]}
        sync = Sync(
            {id_: _unpack(values, checked_at) for id_, values in rows.items()}, checked_at, _time(state["gap_until"])
        )
        if state["base_export_id"] != library.export_id:
            sync, stopped, limit = apply_export(sync, library.state, library.exported_at), None, None
    base = Base(library.export_id, version, rows)
    return Saved(library.state, library.exported_at, library.account, sync, stopped, limit, base)


def _save(db, owner: str, saved: Saved) -> bool:
    """All or nothing. False when the export or the stored state changed since load()."""
    sync, base = saved.sync, saved.base
    new = {id_: _pack(row, sync.checked_at) for id_, row in sync.rows.items()}
    changed = [values for id_, values in new.items() if base.rows.get(id_) != values]
    gone = [id_ for id_ in base.rows if id_ not in new]
    version = uuid.uuid4().hex
    known = [owner, base.export_id, base.version]

    statements = [
        (
            "INSERT OR IGNORE INTO owner_feed (owner_id, version, base_export_id) "
            f"SELECT ?1, '', ?2 WHERE ?3 = '' AND {LATEST_EXPORT}",
            known,
        )
    ]
    if gone:
        statements.append(
            (
                "DELETE FROM owner_feed_entry WHERE owner_id = ?1 "
                f"AND entry_id IN (SELECT value FROM json_each(?4)) AND {UNCHANGED}",
                [*known, json.dumps(gone)],
            )
        )
    values = ", ".join(f"value->>{i}" for i in range(len(COLUMNS)))
    for chunk in history._chunks(changed):
        statements.append(
            (
                f"INSERT OR REPLACE INTO owner_feed_entry (owner_id, {', '.join(COLUMNS)}) "
                f"SELECT ?1, {values} FROM json_each(?4) WHERE {UNCHANGED}",
                [*known, chunk],
            )
        )
    statements.append(
        (
            "UPDATE owner_feed SET version = ?4, base_export_id = ?2, checked_at = NULLIF(?5, ''), "
            f"gap_until = NULLIF(?6, ''), stopped = NULLIF(?7, '') WHERE owner_id = ?1 AND {UNCHANGED}",
            [*known, version, *(t.isoformat() if t else "" for t in (sync.checked_at, sync.gap_until)),
             _stop_text(saved.stopped, saved.limit)],
        )
    )
    # Read back: when a lost response makes the client repeat the batch, the repeat changes nothing.
    statements.append(("SELECT 1 AS ok FROM owner_feed WHERE owner_id = ?1 AND version = ?2", [owner, version]))
    return bool(db.batch(statements)[-1])


def _record(db, owner: str, account: str, change) -> Saved | None:
    """Save what change(saved) returns. None when there is nothing to add it to.

    After /forget, or after /forget and an export of another account, nothing is saved.
    """
    for _ in range(3):
        try:
            saved = load(db, owner)
        except history.DbError as err:
            if err.reason != "conflict":
                raise
            continue  # /forget is deleting right now.
        if saved is None or saved.account != account:
            return None
        new = saved._replace(result=STOPPED_BEFORE) if saved.stopped else change(saved)
        if new._replace(result=None) == saved or _save(db, owner, new):
            return new._replace(base=None)
    raise history.DbError("conflict")


def record_check(db, owner: str, account: str, entries: list[Entry], now: datetime) -> Saved | None:
    """Store one successful check. account: whose feed was read. now: how fresh that copy is."""
    now = now.replace(microsecond=0)

    def change(saved: Saved):
        saved = saved._replace(limit=None)
        if saved.sync.checked_at and now <= saved.sync.checked_at:
            return saved._replace(result=OLDER)  # A repeat, an outdated copy, or a slower job.
        sync = apply_feed(saved.sync, entries, saved.library, saved.exported_at, now)
        if sync == saved.sync:
            return saved._replace(result=NO_ENTRIES)
        new_gap = sync.gap_until and not saved.sync.gap_until
        return saved._replace(sync=sync, result=NEW_GAP if new_gap else SAVED)

    return _record(db, owner, account, change)


def record_stop(db, owner: str, account: str, reason: str) -> Saved | None:
    """Read this feed no more until the next full export. reason: REFUSED or MISSING."""
    return _record(db, owner, account, lambda saved: saved._replace(stopped=reason, limit=None, result=STOPPED))


def record_limit(db, owner: str, account: str, limit: Limit) -> Saved | None:
    """The feed answered HTTP 429. limit.count: 1 for a scheduled check, 0 for /charts.

    MAX_LIMITED scheduled checks in a row stop the checks like a refusal.
    """

    def change(saved: Saved):
        before = saved.limit or limit._replace(count=0)
        new = Limit(before.count + limit.count, limit.asked_at, max(before.retry_at, limit.retry_at))
        stop = new.count >= MAX_LIMITED
        return saved._replace(stopped=LIMITED if stop else None, limit=new, result=STOPPED if stop else WAITING)

    return _record(db, owner, account, change)


def end_limit(db, owner: str, account: str) -> Saved | None:
    """The row of HTTP 429 ended without a readable feed."""
    return _record(db, owner, account, lambda saved: saved._replace(limit=None, result=ENDED))

"""The RSS layer in D1. Tables: db/migrations/0002_owner_feed.sql.

    saved = load(db, owner)                                None without a full export
    saved = record_check(db, owner, account, entries, now)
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
# base: what _save compares with.
Saved = namedtuple("Saved", "library exported_at account sync base")
Base = namedtuple("Base", "export_id version rows")

# ?1 owner, ?2 the export this save was computed from, ?3 the version it read.
LATEST_EXPORT = (
    "EXISTS (SELECT 1 FROM owner_export WHERE owner_id = ?1 AND export_id = ?2 "
    "AND seq = (SELECT MAX(seq) FROM owner_export WHERE owner_id = ?1))"
)
UNCHANGED = f"{LATEST_EXPORT} AND EXISTS (SELECT 1 FROM owner_feed WHERE owner_id = ?1 AND version = ?3)"


def _time(text: str | None) -> datetime | None:
    return datetime.fromisoformat(text) if text else None


def _pack(row: Row, checked_at: datetime | None) -> list:
    *fields, published, logged_on = row.entry
    seen_at = None if row.seen_at == checked_at else row.seen_at.isoformat()
    return [*fields, published.isoformat(), logged_on, row.zip_key, seen_at, row.misses]


def _unpack(values: list, checked_at: datetime | None) -> Row:
    *fields, published, logged_on, zip_key, seen_at, misses = values
    return Row(Entry(*fields, _time(published), logged_on), zip_key, _time(seen_at) or checked_at, misses)


def load(db, owner: str) -> Saved | None:
    exports = history._saved_exports(db, owner)
    if not exports:
        return None
    head = exports[-1]
    library = history._state_after(exports, history._load_changes(db, owner))
    # One statement, so that state and entries come from the same save.
    found = db.query(
        f"SELECT f.version, f.base_export_id, f.checked_at, f.gap_until, {', '.join('e.' + c for c in COLUMNS)} "
        "FROM owner_feed f LEFT JOIN owner_feed_entry e ON e.owner_id = f.owner_id WHERE f.owner_id = ?1",
        [owner],
    )
    sync, version, rows = Sync(), "", {}
    if found:
        state = found[0]
        version, checked_at = state["version"], _time(state["checked_at"])
        rows = {row["entry_id"]: [row[c] for c in COLUMNS] for row in found if row["entry_id"]}
        sync = Sync(
            {id_: _unpack(values, checked_at) for id_, values in rows.items()}, checked_at, _time(state["gap_until"])
        )
        if state["base_export_id"] != head["export_id"]:
            sync = apply_export(sync, library, head["exported_at"])
    return Saved(library, head["exported_at"], head["account"], sync, Base(head["export_id"], version, rows))


def _save(db, owner: str, base: Base, sync: Sync) -> bool:
    """All or nothing. False when the export or the stored state changed since load()."""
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
            "UPDATE owner_feed SET version = ?4, base_export_id = ?2, checked_at = ?5, gap_until = NULLIF(?6, '') "
            f"WHERE owner_id = ?1 AND {UNCHANGED}",
            [*known, version, sync.checked_at.isoformat(), sync.gap_until.isoformat() if sync.gap_until else ""],
        )
    )
    # Read back: when a lost response makes the client repeat the batch, the repeat changes nothing.
    statements.append(("SELECT 1 AS ok FROM owner_feed WHERE owner_id = ?1 AND version = ?2", [owner, version]))
    return bool(db.batch(statements)[-1])


def record_check(db, owner: str, account: str, entries: list[Entry], now: datetime) -> Saved | None:
    """Store one successful check. None when there is nothing to add it to.

    account: whose feed was read. now: when that request started. After /forget, or after
    /forget and an export of another account, the check is dropped.
    """
    now = now.replace(microsecond=0)
    for _ in range(3):
        saved = load(db, owner)
        if saved is None or saved.account != account:
            return None
        if saved.sync.checked_at and now <= saved.sync.checked_at:
            return saved  # A repeat, or a slower job that a newer check overtook.
        sync = apply_feed(saved.sync, entries, saved.library, saved.exported_at, now)
        if sync == saved.sync or _save(db, owner, saved.base, sync):
            return saved._replace(sync=sync, base=None)
    raise history.DbError("conflict")

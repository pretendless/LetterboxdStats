#!/usr/bin/env python3
"""Export-to-export comparison for the owners in LETTERBOXD_OWNER_IDS.

Reads the whole library from the ZIP (never the chart period or filters), compares it
with the owner's previous export in Cloudflare D1, stores the changes, and writes the
chat messages to a JSON file. letterboxd_history.mjs runs this and sends them. Only this process and its parent get
CLOUDFLARE_API_TOKEN.

`rebuild` goes the other way: it writes the saved library as a ZIP that the chart scripts
read like an export, so the chart step needs neither the token nor the database.
`previous` writes the library this run animates from, at the start of a run, before
anything new is saved. A ZIP run and `/test` get the last full export. `/charts` gets
that export plus the RSS entries already stored.

Storage: see db/migrations/0001_owner_export_history.sql. Every statement is keyed by
owner_id. New rows are staged under a random export_id and stay invisible until one
UPDATE gives that export its seq. That UPDATE checks that every staged row arrived and
that no other job saved first, so a failed or parallel job cannot damage the history.

The repository and its run logs are public: print fixed words only, never ids, titles,
ratings, review text, or database error text.
"""

from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import uuid
import zipfile
from collections import namedtuple
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

MIGRATIONS = Path(__file__).resolve().parent.parent / "db" / "migrations"

KINDS = ("film", "diary", "rating", "like", "review")
FILES = {
    "film": "watched.csv",
    "diary": "diary.csv",
    "rating": "ratings.csv",
    "like": "likes/films.csv",
    "review": "reviews.csv",
}
# A real export always has these. Without one, everything in it would look removed.
REQUIRED = ("film", "diary", "rating")

FIELDS = ("name", "year", "logged_on", "watched_on", "rating", "rewatch", "tags", "body")
Item = namedtuple("Item", FIELDS)
Snapshot = namedtuple("Snapshot", "state account exported_at zip_sha256 missing")
Library = namedtuple("Library", "state exported_at account export_id")

# ZIP times carry no zone. Letterboxd writes them in New Zealand time, while the file
# name it gives the export is in UTC.
EXPORT_ZONE = ZoneInfo("Pacific/Auckland")

INSERT_ROWS = 1000
INSERT_BYTES = 500_000  # one bound value; D1 allows 2 MB
READ_ROWS = 2000
STALE_STAGE = timedelta(hours=3)  # longer than any job can run
DEADLINE_S = 120

TELEGRAM_LIMIT = 4096
SECTION_LINES = 20
TITLE_CHARS = 80


class HistoryNote(Exception):
    """The export is not compared. The message is safe to show the owner."""


class NotConfigured(HistoryNote):
    """A secret or setting is missing. args[0] is its name."""

    def __str__(self) -> str:
        return f"Library comparison is not set up: {self.args[0]} is missing."


class UnreadableZip(Exception):
    """The chart scripts already explain this ZIP to the user."""


class DbError(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


# --- owners -----------------------------------------------------------------


def is_owner_id(value) -> bool:
    return re.fullmatch(r"[1-9][0-9]{0,15}", str(value or "")) is not None


def owner_ids(raw) -> list[str]:
    """Numeric Telegram ids. Empty or unset means nobody. Same rule as letterboxd_owners.mjs."""
    return [part for part in re.split(r"[\s,]+", str(raw or "")) if is_owner_id(part)]


# --- reading the ZIP --------------------------------------------------------


def _text(value) -> str | None:
    text = str(value or "").replace("\x00", "").strip()
    return text or None


def _day(value) -> str | None:
    text = _text(value)
    try:
        return date.fromisoformat(text[:10]).isoformat() if text else None
    except ValueError:
        return None


def _number(value) -> float | None:
    try:
        number = float(_text(value) or "")
    except ValueError:
        return None
    return number if 0 < number < 10_000 else None


def _export_root(names: list[str]) -> str | None:
    """Folder that holds diary.csv: "" in a real export, a folder name after re-zipping."""
    roots = [
        name[: -len("diary.csv")]
        for name in names
        if name == "diary.csv" or name.endswith("/diary.csv")
    ]
    roots = [r for r in roots if not re.search(r"(^|/)(deleted|orphaned|__MACOSX)/", r)]
    return min(roots, key=len) if roots else None


def _rows(zf: zipfile.ZipFile, member: str) -> list[dict]:
    text = zf.read(member).decode("utf-8-sig", errors="replace").replace("\x00", "")
    return list(csv.DictReader(io.StringIO(text, newline="")))


def _identity(kind: str, item: Item) -> str:
    parts = [item.name or "", str(item.year or "")]
    if kind == "diary":
        parts.append(item.watched_on or "")
    elif kind == "review":
        parts.append(item.watched_on or item.logged_on or "")
    return "|||".join(parts)


def _items(kind: str, rows: list[dict]) -> dict[str, Item]:
    """Rows keyed by Letterboxd URI.

    Within one file the URI is stable: a film page for watched / ratings / likes, an
    entry for diary / reviews. It survives a title or year correction on Letterboxd,
    which Name+Year does not. URIs are never compared across files.
    """
    out: dict[str, Item] = {}
    for row in rows:
        name = _text(row.get("Name"))
        if not name:
            continue
        year = _number(row.get("Year"))
        dated = kind in ("diary", "review")
        item = Item(
            name=name,
            year=int(year) if year else None,
            logged_on=_day(row.get("Date")),
            watched_on=_day(row.get("Watched Date")) if dated else None,
            rating=_number(row.get("Rating")),
            rewatch=int((_text(row.get("Rewatch")) or "").lower() == "yes") if dated else None,
            tags=_text(row.get("Tags")) if dated else None,
            body=_text(row.get("Review")) if kind == "review" else None,
        )
        if kind == "rating" and item.rating is None:
            continue
        base = _text(row.get("Letterboxd URI")) or _identity(kind, item)
        key, n = base, 1
        while key in out:
            n += 1
            key = f"{base}#{n}"
        out[key] = item
    return out


def _exported_at(infos: list[zipfile.ZipInfo], state: dict, now: datetime) -> str:
    """When Letterboxd wrote the files, in UTC, else the newest logged day in them.

    The ZIP has no other export date, and Telegram does not pass on the file name.
    A stamp outside [newest logged day, now], with some slack for time zones, was made
    by some other tool.
    """
    days = [i.logged_on for items in state.values() for i in items.values() if i.logged_on]
    newest = max(days) if days else ""
    stamps = []
    for info in infos:
        try:
            local = datetime(*info.date_time, tzinfo=EXPORT_ZONE)
            stamps.append(local.astimezone(timezone.utc))
        except (ValueError, OverflowError):
            continue
    if stamps:
        stamp = max(stamps)
        low = date.fromisoformat(newest) - timedelta(days=1) if newest else date(2011, 1, 1)
        if low <= stamp.date() and stamp <= now + timedelta(hours=2):
            return stamp.replace(tzinfo=None).isoformat(timespec="seconds")
    return newest or now.date().isoformat()


def read_snapshot(zip_path, now: datetime | None = None) -> Snapshot:
    now = now or datetime.now(timezone.utc)
    csv.field_size_limit(16 * 1024 * 1024)
    raw = Path(zip_path).read_bytes()
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            names = zf.namelist()
            root = _export_root(names)
            if root is None:
                raise UnreadableZip
            present = {kind: root + rel for kind, rel in FILES.items() if root + rel in names}
            state = {
                kind: _items(kind, _rows(zf, present[kind])) if kind in present else {}
                for kind in KINDS
            }
            profile = _rows(zf, root + "profile.csv") if root + "profile.csv" in names else []
            infos = [zf.getinfo(member) for member in present.values()]
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError) as err:
        raise UnreadableZip from err

    absent = [FILES[kind] for kind in REQUIRED if kind not in present]
    if absent:
        raise HistoryNote(
            f"This ZIP has no {', '.join(absent)}, so it was not compared or saved. "
            "Send the full export exactly as Letterboxd made it."
        )
    account = (_text(profile[0].get("Username")) or "").lower() if profile else ""
    if not account:
        raise HistoryNote(
            "This ZIP has no username in profile.csv, so the bot cannot tell whose library it is. "
            "It was not compared or saved. Send the full export exactly as Letterboxd made it."
        )
    return Snapshot(
        state=state,
        account=account,
        exported_at=_exported_at(infos, state, now),
        zip_sha256=hashlib.sha256(raw).hexdigest(),
        missing=tuple(kind for kind in KINDS if kind not in present),
    )


# --- database ---------------------------------------------------------------


class D1:
    """Cloudflare D1 over HTTP. query(sql, params) returns the result rows.

    batch([(sql, params), ...]) runs in one transaction and returns the rows of each.
    """

    def __init__(self, url: str, token: str, *, deadline_s: float = DEADLINE_S):
        self.url = url
        self.token = token
        self.deadline = time.monotonic() + deadline_s
        self.rows_written = 0

    @classmethod
    def from_env(cls, env) -> "D1":
        names = ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID", "LETTERBOXD_D1_DATABASE_ID")
        for name in names:
            if not str(env.get(name) or "").strip():
                raise NotConfigured(name)
        token, account, database = (str(env[name]).strip() for name in names)
        base = env.get("LETTERBOXD_D1_API") or "https://api.cloudflare.com/client/v4"
        return cls(f"{base}/accounts/{account}/d1/database/{database}/query", token)

    def query(self, sql: str, params=()) -> list[dict]:
        return self._send(self._statement(sql, params), 1)[0]

    def batch(self, statements) -> list[list[dict]]:
        batch = [self._statement(sql, params) for sql, params in statements]
        return self._send({"batch": batch}, len(batch))

    @staticmethod
    def _statement(sql: str, params) -> dict:
        # Bind strings only: the HTTP API turns every JSON number into REAL.
        return {"sql": sql, "params": [str(p) for p in params]}

    def _send(self, payload: dict, count: int) -> list[list[dict]]:
        body = json.dumps(payload, ensure_ascii=False)
        request = urllib.request.Request(
            self.url,
            data=body.encode("utf-8"),
            headers={
                "authorization": f"Bearer {self.token}",
                "content-type": "application/json",
                "user-agent": "lebxdbot",
            },
        )
        for attempt in range(3):
            left = self.deadline - time.monotonic()
            if left <= 0:
                raise DbError("timeout")
            try:
                with urllib.request.urlopen(request, timeout=min(35, left)) as response:
                    answer = json.loads(response.read())["result"]
                results = [answer[n] for n in range(count)]
                self.rows_written += sum(int((r.get("meta") or {}).get("rows_written") or 0) for r in results)
                return [r.get("results") or [] for r in results]
            except urllib.error.HTTPError as err:
                if err.code != 429 and err.code < 500:
                    raise DbError(self._reason(err)) from None
                reason = f"http {err.code}"
            except (OSError, ValueError, KeyError, IndexError, TypeError):
                reason = "network"
            if attempt < 2:
                time.sleep(1 + 2 * attempt)
        raise DbError(reason)

    @staticmethod
    def _reason(err: urllib.error.HTTPError) -> str:
        """A fixed word. The response text stays out of the public log."""
        text = err.read().decode("utf-8", errors="replace").lower()
        # 10000: rejected token or missing permission. 7403: no access to this account.
        if err.code in (401, 403) or re.search(r'"code":\s*(10000|7403)\b', text):
            return "no access"
        if err.code == 404:
            return "not found"
        if "no such table" in text:
            return "no table"
        if "limit" in text and ("daily" in text or "exceeded" in text):
            return "limit"
        return f"http {err.code}"


def check_access(db) -> None:
    """Prove that the token can read and write, without changing anything."""
    db.query("SELECT 1 AS ok")
    try:
        # A write by type that never does anything: this table does not exist.
        db.query("DROP TABLE IF EXISTS _d1_access_check")
    except DbError as err:
        if err.reason in ("no access", "http 400"):
            raise DbError("read only") from None
        raise


def migrate(db) -> None:
    for path in sorted(MIGRATIONS.glob("*.sql")):
        sql = re.sub(r"--[^\n]*", "", path.read_text(encoding="utf-8"))
        for statement in sql.split(";"):
            if statement.strip():
                db.query(statement.strip())


def forget(db, owner: str) -> bool:
    """Delete everything stored for one owner. True when there was a saved export."""
    had = db.query(
        "SELECT 1 AS found FROM owner_export WHERE owner_id = ?1 AND seq IS NOT NULL LIMIT 1", [owner]
    )
    # Exports first: a job that is saving right now can then add no more rows or finish.
    db.query("DELETE FROM owner_export WHERE owner_id = ?1", [owner])
    db.query("DELETE FROM owner_export_change WHERE owner_id = ?1", [owner])
    for table in ("owner_feed_entry", "owner_feed"):
        try:
            db.query(f"DELETE FROM {table} WHERE owner_id = ?1", [owner])
        except DbError as err:
            if err.reason != "no table":  # Migration 0002 has not run: nothing is stored there.
                raise
    return bool(had)


def _saved_exports(db, owner: str) -> list[dict]:
    return db.query(
        "SELECT export_id, seq, account, zip_sha256, exported_at, change_count FROM owner_export "
        "WHERE owner_id = ?1 AND seq IS NOT NULL ORDER BY seq",
        [owner],
    )


def _load_changes(db, owner: str) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    cursor = ("", "", "")
    while True:
        rows = db.query(
            f"SELECT export_id, kind, item_key, removed, {', '.join(FIELDS)} FROM owner_export_change "
            "WHERE owner_id = ?1 AND (export_id, kind, item_key) > (?2, ?3, ?4) "
            f"ORDER BY export_id, kind, item_key LIMIT {READ_ROWS}",
            [owner, *cursor],
        )
        for row in rows:
            out.setdefault(row["export_id"], []).append(row)
        if len(rows) < READ_ROWS:
            return out
        cursor = (rows[-1]["export_id"], rows[-1]["kind"], rows[-1]["item_key"])


def _state_after(exports: list[dict], changes: dict[str, list[dict]]) -> dict:
    state: dict[str, dict[str, Item]] = {kind: {} for kind in KINDS}
    for export in exports:
        for row in changes.get(export["export_id"], []):
            if row["removed"]:
                state[row["kind"]].pop(row["item_key"], None)
            else:
                state[row["kind"]][row["item_key"]] = Item(*(row[f] for f in FIELDS))
    return state


def load_library(db, owner: str) -> Library | None:
    """The owner's library after the last saved export, or None when nothing is saved.

    state and exported_at have the same form as in Snapshot.
    """
    exports = _saved_exports(db, owner)
    if not exports:
        return None
    changes = _load_changes(db, owner)
    # /forget may delete rows between the two reads. Never chart a part of a library.
    if any(len(changes.get(e["export_id"], [])) != e["change_count"] for e in exports):
        raise DbError("conflict")
    head = exports[-1]
    return Library(_state_after(exports, changes), head["exported_at"], head["account"], head["export_id"])


def _change_rows(old: dict, new: dict) -> list[list]:
    rows = []
    for kind in KINDS:
        for key, item in new[kind].items():
            if old[kind].get(key) != item:
                rows.append([kind, key, 0, *item])
        for key in old[kind].keys() - new[kind].keys():
            rows.append([kind, key, 1, *([None] * len(FIELDS))])
    return rows


def _chunks(rows: list[list]):
    chunk, size = [], 2
    for row in rows:
        text = json.dumps(row, ensure_ascii=False, separators=(",", ":"))
        length = len(text.encode("utf-8")) + 1
        if chunk and (len(chunk) >= INSERT_ROWS or size + length > INSERT_BYTES):
            yield "[" + ",".join(chunk) + "]"
            chunk, size = [], 2
        chunk.append(text)
        size += length
    if chunk:
        yield "[" + ",".join(chunk) + "]"


def _drop_stage(db, owner: str, export_id: str) -> None:
    for table in ("owner_export_change", "owner_export"):
        db.query(
            f"DELETE FROM {table} WHERE owner_id = ?1 AND export_id = ?2 AND NOT EXISTS ("
            "SELECT 1 FROM owner_export e WHERE e.owner_id = ?1 AND e.export_id = ?2 AND e.seq IS NOT NULL)",
            [owner, export_id],
        )


def _account_taken_sql(holders: list[str] | None) -> tuple[str, list[str]]:
    """SQL that is true when another saved history already uses this Letterboxd account.

    holders None: any other Telegram id. A list: only those ids, so a Mini App library
    does not block an owner, and two Mini App users may each keep the same public export.
    An empty list turns the check off.
    """
    if holders is not None and not holders:
        return "0", []
    extra, params = "", []
    if holders:
        extra = " AND o.owner_id IN (" + ", ".join(f"?{n}" for n in range(5, 5 + len(holders))) + ")"
        params = list(holders)
    return (
        "EXISTS (SELECT 1 FROM owner_export o WHERE o.account = owner_export.account "
        f"AND o.owner_id <> ?1 AND o.seq IS NOT NULL{extra})",
        params,
    )


def _save(
    db, owner: str, snapshot: Snapshot, rows: list[list], seq: int, now: datetime, holders: list[str] | None = None
) -> bool:
    """Stage the rows, then publish them in one statement. False when another job won."""
    stale = db.query(
        "SELECT export_id FROM owner_export WHERE owner_id = ?1 AND seq IS NULL AND started_at < ?2",
        [owner, (now - STALE_STAGE).isoformat(timespec="seconds")],
    )
    for row in stale:
        _drop_stage(db, owner, row["export_id"])

    export_id = uuid.uuid4().hex
    stamp = now.isoformat(timespec="seconds")
    try:
        # OR IGNORE throughout: a request may be repeated after a lost response.
        db.query(
            "INSERT OR IGNORE INTO owner_export "
            "(owner_id, export_id, account, zip_sha256, exported_at, change_count, started_at) "
            "VALUES (?1, ?2, ?3, ?4, ?5, CAST(?6 AS INTEGER), ?7)",
            [owner, export_id, snapshot.account, snapshot.zip_sha256, snapshot.exported_at, len(rows), stamp],
        )
        columns = ("kind", "item_key", "removed", *FIELDS)
        values = ", ".join(f"value->>{i}" for i in range(len(columns)))
        for chunk in _chunks(rows):
            db.query(
                f"INSERT OR IGNORE INTO owner_export_change (owner_id, export_id, {', '.join(columns)}) "
                f"SELECT ?1, ?2, {values} FROM json_each(?3) "
                "WHERE EXISTS (SELECT 1 FROM owner_export WHERE owner_id = ?1 AND export_id = ?2)",
                [owner, export_id, chunk],
            )
        taken, taken_params = _account_taken_sql(holders)
        db.query(
            "UPDATE owner_export SET seq = CAST(?3 AS INTEGER), saved_at = ?4 "
            "WHERE owner_id = ?1 AND export_id = ?2 AND seq IS NULL "
            "AND change_count = (SELECT COUNT(*) FROM owner_export_change WHERE owner_id = ?1 AND export_id = ?2) "
            "AND CAST(?3 AS INTEGER) = 1 + COALESCE((SELECT MAX(seq) FROM owner_export WHERE owner_id = ?1), 0) "
            f"AND NOT {taken}",
            [owner, export_id, seq, stamp, *taken_params],
        )
        # Read back instead of trusting the change count: a repeated UPDATE reports 0.
        saved = db.query(
            "SELECT 1 AS ok FROM owner_export WHERE owner_id = ?1 AND export_id = ?2 AND seq IS NOT NULL",
            [owner, export_id],
        )
    except DbError:
        try:
            _drop_stage(db, owner, export_id)
        except DbError:
            pass  # The next save removes it as stale.
        raise
    if saved:
        return True
    _drop_stage(db, owner, export_id)
    return False


# --- the saved library as a ZIP ---------------------------------------------

_FILM = {"Date": "logged_on", "Name": "name", "Year": "year", "Letterboxd URI": None}
_ENTRY = {**_FILM, "Rating": "rating", "Rewatch": "rewatch"}
COLUMNS = {
    "film": _FILM,
    "diary": {**_ENTRY, "Tags": "tags", "Watched Date": "watched_on"},
    "rating": {**_FILM, "Rating": "rating"},
    "like": _FILM,
    "review": {**_ENTRY, "Review": "body", "Tags": "tags", "Watched Date": "watched_on"},
}


def _row_order(kind: str, key: str, item: Item) -> tuple:
    """Row order of a real export, which decides ties such as two ratings on one day.

    Letterboxd sorts diary.csv by watched day and reviews.csv by logged day, then both by
    entry. boxd.it codes count up in base 62 with the digits 0-9a-zA-Z; swapcase turns
    that into ASCII order. The other files have no visible order, and none is needed.
    An entry that only the feed has ("rss:" and its number) is newer than the export.
    """
    day = item.watched_on if kind == "diary" else item.logged_on
    return day or "", key.startswith("rss:"), len(key), key.swapcase()


def _cell(field: str | None, key: str, item: Item):
    if field is None:
        return key
    value = getattr(item, field)
    if field == "rewatch":
        return "Yes" if value else ""
    if field == "rating" and value is not None:
        return f"{value:g}"  # 4, not 4.0, as in an export
    return "" if value is None else value


def write_chart_zip(state: dict, path) -> None:
    """Write the library as the export files that the chart scripts read.

    There is no profile.csv on purpose: read_snapshot refuses such a ZIP, so a rebuilt
    library can never be saved as a new export.
    """
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for kind, columns in COLUMNS.items():
            out = io.StringIO(newline="")
            writer = csv.writer(out)
            writer.writerow(columns)
            for key, item in sorted(state[kind].items(), key=lambda row: _row_order(kind, *row)):
                writer.writerow([_cell(field, key, item) for field in columns.values()])
            zf.writestr(FILES[kind], out.getvalue())


# --- comparison -------------------------------------------------------------


def film_key(item: Item) -> str:
    """Name|||Year, the cross-file film key of letterboxd_export.py."""
    return f"{item.name}|||{item.year or ''}"


def library_totals(state: dict) -> tuple[int, float | None]:
    """(films, average rating), by the same rules as the default charts.

    Films: diary plus watched.csv by Name+Year. Average: one rating per film, the latest
    rated diary entry, else ratings.csv.
    """
    films = {film_key(i) for kind in ("film", "diary") for i in state[kind].values()}
    ratings = {film_key(i): i.rating for i in state["rating"].values()}
    rated = sorted(
        (i.watched_on, i.logged_on or "", key, film_key(i), i.rating)
        for key, i in state["diary"].items()
        if i.rating is not None and i.watched_on
    )
    for *_, film, rating in rated:
        ratings[film] = rating
    return len(films), (sum(ratings.values()) / len(ratings) if ratings else None)


def _match(kind: str, old: dict, new: dict):
    """(added, removed, pairs). Pairs share a URI, or a film (and day) when the URI changed."""
    pairs = [(old[key], new[key]) for key in new if key in old]
    gone: dict[str, list[Item]] = {}
    for key, item in old.items():
        if key not in new:
            gone.setdefault(_identity(kind, item), []).append(item)
    added = []
    for key, item in new.items():
        if key in old:
            continue
        same = gone.get(_identity(kind, item))
        if same:
            pairs.append((same.pop(), item))
        else:
            added.append(item)
    return added, [item for items in gone.values() for item in items], pairs


def compare_states(old: dict, new: dict) -> dict[str, list]:
    """Sections of the report: name → list of Item, or of (Item, before, after)."""
    m = {kind: _match(kind, old[kind], new[kind]) for kind in KINDS}
    logged, unlogged, entries = m["diary"]
    film_ratings = {film_key(i): i.rating for i in new["rating"].values()}
    logged = [i if i.rating is not None else i._replace(rating=film_ratings.get(film_key(i))) for i in logged]

    in_diary = {film_key(i) for i in new["diary"].values()}
    watched = [i for i in logged if not i.rewatch] + [
        i._replace(rating=film_ratings.get(film_key(i))) for i in m["film"][0] if film_key(i) not in in_diary
    ]
    rewatched = [i for i in logged if i.rewatch]
    shown = {(film_key(i), i.rating) for i in watched + rewatched}
    still_here = in_diary | {film_key(i) for i in new["film"].values()}

    ratings = [(b, a.rating, b.rating) for a, b in m["rating"][2] if a.rating != b.rating]
    ratings += [(i, None, i.rating) for i in m["rating"][0] if (film_key(i), i.rating) not in shown]
    ratings += [(i, i.rating, None) for i in m["rating"][1] if film_key(i) in still_here]
    listed = {(film_key(i), a, b) for i, a, b in ratings}
    # The same edit often shows up in ratings.csv and in the diary entry. List it once.
    ratings += [
        (b, a.rating, b.rating)
        for a, b in entries
        if a.rating != b.rating and (film_key(b), a.rating, b.rating) not in listed
    ]

    unlogged_films = {film_key(i) for i in unlogged}
    return {
        "watched": watched,
        "rewatched": rewatched,
        "ratings": ratings,
        "liked": m["like"][0],
        "unliked": m["like"][1],
        "reviewed": m["review"][0],
        "review_edits": [b for a, b in m["review"][2] if a.body != b.body],
        "entry_edits": [
            (b, a, b) for a, b in entries if (a.watched_on, a.rewatch, a.tags) != (b.watched_on, b.rewatch, b.tags)
        ],
        "removed_entries": unlogged,
        "removed_films": [i for i in m["film"][1] if film_key(i) not in unlogged_films],
        "removed_reviews": m["review"][1],
    }


# --- messages ---------------------------------------------------------------

HEADER = "<b>Library comparison</b>"


def _escape(value) -> str:
    return str(value).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _title(item: Item) -> str:
    name = item.name if len(item.name) <= TITLE_CHARS else item.name[:TITLE_CHARS].rstrip() + "..."
    return _escape(f"{name} ({item.year})" if item.year else name)


def _export_dates(*stamps: str) -> list[str]:
    """«30 December 2026» in UTC, with the time only when two exports share a day."""
    months = (
        "January February March April May June July August September October November December"
    ).split()
    same_day = len(stamps) > 1 and len({s[:10] for s in stamps}) == 1
    out = []
    for stamp in stamps:
        day = date.fromisoformat(stamp[:10])
        text = f"{day.day} {months[day.month - 1]} {day.year}"
        out.append(f"{text}, {stamp[11:16]} UTC" if same_day and len(stamp) > 10 else text)
    return out


def _is_older(stamp: str, than: str) -> bool:
    """Compare at the coarser of the two precisions: a stamp may be a day only."""
    n = min(len(stamp), len(than))
    return stamp[:n] < than[:n]


class Report:
    def __init__(self, env):
        from letterboxd_options import clamp_rating_scale, parse_bool_flag

        self.scale = clamp_rating_scale(env.get("LETTERBOXD_RATING_SCALE"))
        self.heart = "\u2665" if parse_bool_flag(env.get("LETTERBOXD_SHOW_LIKES"), True) else ""
        self.review = "\u2261" if parse_bool_flag(env.get("LETTERBOXD_SHOW_REVIEWS"), True) else ""

    def rating(self, value) -> str:
        from letterboxd_options import format_rating_compact

        return "—" if value is None else format_rating_compact(value, scale=self.scale)

    def totals(self, old: dict, new: dict) -> list[str]:
        (films_a, avg_a), (films_b, avg_b) = library_totals(old), library_totals(new)
        films = f"Films: {films_a} → <b>{films_b}</b>"
        if films_a != films_b:
            films += f" ({_signed(films_b - films_a)})"
        shown_a, shown_b = self.rating(avg_a), self.rating(avg_b)
        average = f"Average rating: {shown_a} → <b>{shown_b}</b>"
        if shown_a != shown_b and avg_a is not None and avg_b is not None:
            average += f" ({_signed(round(float(shown_b) - float(shown_a), 2))})"
        return [films, average]

    def comparison(self, old: dict, new: dict, old_at: str, new_at: str, *, repeated: bool) -> list[str]:
        before, after = _export_dates(old_at, new_at)
        intro = [HEADER, f"Previous export: <b>{before}</b>", f"This export: <b>{after}</b>"]
        if repeated:
            intro.append("<i>This ZIP was already processed. Here is the same comparison again.</i>")
        intro += ["", *self.totals(old, new)]

        liked = {film_key(i) for i in new["like"].values()}
        reviewed = {film_key(i) for i in new["review"].values()}

        def marked(item: Item) -> str:
            text = _title(item)
            for mark, films in ((self.heart, liked), (self.review, reviewed)):
                if mark and film_key(item) in films:
                    text += f" <b>{mark}</b>"
            return text

        def watch(item: Item) -> str:
            text = f"{marked(item)} · {item.watched_on or 'no diary date'}"
            return f"{text} · {self.rating(item.rating)}" if item.rating is not None else text

        def change(row) -> str:
            item, a, b = row
            day = f" · diary {item.watched_on}" if item.watched_on else ""
            return f"{marked(item)}{day}: {self.rating(a)} → {self.rating(b)}"

        def edit(row) -> str:
            item, a, b = row
            parts = []
            if a.watched_on != b.watched_on:
                parts.append(f"date {a.watched_on or '—'} → {b.watched_on or '—'}")
            if a.rewatch != b.rewatch:
                parts.append("now a rewatch" if b.rewatch else "no longer a rewatch")
            if a.tags != b.tags:
                parts.append("tags changed")
            return f"{_title(item)}: {', '.join(parts)}"

        def dated(item: Item) -> str:
            return f"{_title(item)} · {item.watched_on or item.logged_on or 'no date'}"

        def logged(item: Item) -> str:
            return f"{_title(item)} · {item.logged_on}" if item.logged_on else _title(item)

        heart = f" {self.heart}" if self.heart else ""
        review = f" {self.review}" if self.review else ""
        sections = (
            ("New watches", "watched", watch),
            ("Rewatches", "rewatched", watch),
            ("Changed ratings", "ratings", change),
            (f"New likes{heart}", "liked", logged),
            (f"Removed likes{heart}", "unliked", _title),
            (f"New reviews{review}", "reviewed", logged),
            (f"Edited reviews{review}", "review_edits", logged),
            ("Edited diary entries", "entry_edits", edit),
            ("Removed diary entries", "removed_entries", dated),
            ("Removed films", "removed_films", _title),
            (f"Removed reviews{review}", "removed_reviews", dated),
        )
        diff = compare_states(old, new)
        blocks = []
        for heading, name, line in sections:
            rows = sorted(diff[name], key=lambda r: (r if isinstance(r, Item) else r[0]).name.casefold())
            rows.sort(key=_row_day, reverse=True)
            if not rows:
                continue
            lines = [f"{n}. {line(row)}" for n, row in enumerate(rows[:SECTION_LINES], 1)]
            if len(rows) > SECTION_LINES:
                lines.append(f"<i>… and {len(rows) - SECTION_LINES} more</i>")
            # The heading travels with its first line so a split never leaves it alone.
            blocks += [f"\n<b>{heading}: {len(rows)}</b>\n{lines[0]}", *lines[1:]]
        if not blocks:
            blocks = ["\nNo changes since the previous export."]
        return pack_messages("\n".join(intro), blocks)

    def baseline(self, snapshot: Snapshot) -> list[str]:
        films, average = library_totals(snapshot.state)
        return [
            f"{HEADER}\n"
            f"First export saved as the baseline: <b>{_export_dates(snapshot.exported_at)[0]}</b>, "
            f"Letterboxd account <b>{_escape(snapshot.account)}</b>.\n\n"
            f"Films: <b>{films}</b>\nAverage rating: <b>{self.rating(average)}</b>\n\n"
            "Your next export will be compared with this one. /forget deletes the saved history."
        ]


def _signed(value) -> str:
    return f"+{value:g}" if value > 0 else f"\u2212{abs(value):g}"


def _row_day(row) -> str:
    item = row if isinstance(row, Item) else row[0]
    return item.watched_on or item.logged_on or ""


def _telegram_length(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def pack_messages(intro: str, blocks: list[str]) -> list[str]:
    messages, current = [], intro
    for block in blocks:
        if _telegram_length(current) + 1 + _telegram_length(block) > TELEGRAM_LIMIT:
            messages.append(current)
            current = f"{HEADER} <i>(continued)</i>"
        current += "\n" + block
    return [*messages, current]


# --- one export -------------------------------------------------------------


def process_export(db, owner: str, snapshot: Snapshot, env, now: datetime | None = None) -> tuple[str, list[str]]:
    """Compare with the owner's last saved export and save this one. (status, messages)."""
    now = now or datetime.now(timezone.utc)
    report = Report(env)
    for _ in range(3):
        exports = _saved_exports(db, owner)
        head = exports[-1] if exports else None

        if head and head["account"] != snapshot.account:
            raise HistoryNote(
                f"This export belongs to the Letterboxd account <b>{_escape(snapshot.account)}</b>, but your saved "
                f"history is for <b>{_escape(head['account'])}</b>. It was not compared or saved. "
                "If you renamed your account, /forget starts a new history."
            )
        holders = owner_ids(env.get("LETTERBOXD_OWNER_IDS"))
        if not head and holders:
            marks = ", ".join(f"?{n}" for n in range(3, 3 + len(holders)))
            if db.query(
                "SELECT 1 AS found FROM owner_export WHERE account = ?1 AND owner_id <> ?2 "
                f"AND seq IS NOT NULL AND owner_id IN ({marks}) LIMIT 1",
                [snapshot.account, owner, *holders],
            ):
                raise HistoryNote(
                    "This Letterboxd account already has a saved history in another owner's chat, "
                    "so this export was not compared or saved here."
                )

        if head:
            if head["zip_sha256"] == snapshot.zip_sha256:
                if len(exports) == 1:
                    saved_on = _export_dates(head["exported_at"])[0]
                    return "repeated", [
                        f"{HEADER}\nThis ZIP is already saved as the baseline (<b>{saved_on}</b>). "
                        "Send a newer export to see what changed."
                    ]
                changes = _load_changes(db, owner)
                return "repeated", report.comparison(
                    _state_after(exports[:-1], changes),
                    _state_after(exports, changes),
                    exports[-2]["exported_at"],
                    head["exported_at"],
                    repeated=True,
                )
            seen = any(e["zip_sha256"] == snapshot.zip_sha256 for e in exports)
            if seen or _is_older(snapshot.exported_at, head["exported_at"]):
                # A Mini App ZIP replaces the saved library, even when that export is older.
                # Chat still keeps the newer baseline: an older ZIP there is not saved.
                if not app_run(env):
                    this, last = _export_dates(snapshot.exported_at, head["exported_at"])
                    return "older", [
                        f"{HEADER}\nThis export (<b>{this}</b>) is older than the last saved one (<b>{last}</b>). "
                        "It was not compared, and the saved history did not change."
                    ]

        old = _state_after(exports, _load_changes(db, owner)) if head else {kind: {} for kind in KINDS}
        lost = [FILES[kind] for kind in snapshot.missing if old[kind]]
        if lost:
            raise HistoryNote(
                f"This ZIP has no {', '.join(lost)}, but the previous export did. It was not compared or saved. "
                "Send the full export exactly as Letterboxd made it."
            )
        rows = _change_rows(old, snapshot.state)
        if not _save(db, owner, snapshot, rows, len(exports) + 1, now, holders):
            continue  # Another job or /forget got in between. Start from what is saved now.
        if not head:
            return "baseline", report.baseline(snapshot)
        return "compared", report.comparison(
            old, snapshot.state, head["exported_at"], snapshot.exported_at, repeated=False
        )
    raise DbError("conflict")


TOKEN_FIX = (
    "Edit the token in Cloudflare and add the permission Account, D1, Edit for the account "
    "that owns letterboxd-film-catalog. The secret value stays the same."
)
ACCESS_ERRORS = {
    "no access": f"CLOUDFLARE_API_TOKEN has no access to this D1 database. {TOKEN_FIX}",
    "read only": f"CLOUDFLARE_API_TOKEN can read this D1 database but not write to it. {TOKEN_FIX}",
    "not found": "The D1 database was not found. Check CLOUDFLARE_ACCOUNT_ID and LETTERBOXD_D1_DATABASE_ID.",
}


def db_note(reason: str) -> str:
    if reason in ACCESS_ERRORS:
        return "Library comparison is not set up: CLOUDFLARE_API_TOKEN cannot use the D1 database. Charts are not affected."
    if reason == "no table":
        return "Library comparison is not set up: run the Library history workflow with the action migrate."
    if reason == "limit":
        return (
            "The library database reached its daily limit, so this export was not compared. "
            "Send the same ZIP tomorrow. Charts are not affected."
        )
    return (
        "The library database is not available, so this export was not compared. "
        "Send the same ZIP again later. Charts are not affected."
    )


LIBRARY_HEADER = "<b>Saved library</b>"
SEND_ZIP = "send /start, then the full Letterboxd export ZIP"
STALE_SINCE_EXPORT = f"Anything you changed on Letterboxd since then is not in these charts. To update, {SEND_ZIP}."


def freshness_message(exported_at: str, facts=(), *, note: str = STALE_SINCE_EXPORT) -> str:
    """How fresh the charts are, for the owner's chat, before the first chart.

    facts: more short facts for the first line, such as the last feed check. note: what may
    be out of date and how to fix it. Both are HTML.
    """
    [exported] = _export_dates(exported_at)
    first = " ".join(f"{fact}." for fact in (f"Full export: <b>{exported}</b>", *facts))
    return f"{LIBRARY_HEADER}\n{first}\n{note}"


def library_note(reason: str) -> str:
    if reason in ACCESS_ERRORS or reason in ("no table", "not configured"):
        return f"The saved library is not set up, so no charts were made. For charts now, {SEND_ZIP}."
    if reason == "limit":
        return (
            "The library database reached its daily limit, so no charts were made. "
            f"Try again tomorrow, or {SEND_ZIP}."
        )
    return f"The saved library could not be read, so no charts were made. Try again later, or {SEND_ZIP}."


APP_NOTE_NO_LOGIN = (
    "This ZIP has no Letterboxd username, so the RSS feed was not read. These charts use the ZIP."
)
APP_NOTE_NO_FEED = "The RSS feed was not read. These charts use the ZIP."
APP_NOTE_UNREAD = (
    "The RSS feed could not be read this time, so newer entries may be missing. "
    "These charts use what is saved from the ZIP."
)
APP_NOTE_GAP = (
    "Some diary entries may be missing. The RSS feed shows only about 10 of the newest. "
    "Upload a new ZIP to add the rest."
)
APP_NOTE_STOPPED = (
    "The RSS feed is off for this username. These charts use what is saved from the ZIP. "
    "Upload a new ZIP to turn the feed on again."
)


def app_run(env) -> bool:
    return str(env.get("LETTERBOXD_APP") or "").strip() == "true"


def report_app_progress(step, done=0, total=1, env=None) -> None:
    """Tell the Mini App which real workflow step is running. Failures stay quiet."""
    env = env if env is not None else os.environ
    if str(env.get("GITHUB_ACTIONS") or "") != "true" and not app_run(env):
        return
    job_id = str(env.get("JOB_ID") or env.get("INPUT_JOB_ID") or "").strip()
    token = str(env.get("LEBXDBOT_TOKEN") or "").strip()
    if not re.fullmatch(r"lb-[0-9A-Za-z._-]{1,76}", job_id) or not token:
        return
    finished = max(0, int(done))
    all_steps = max(finished, int(total))
    message = f"{job_id}\n{step}\n{finished}\n{all_steps}"
    mac = hmac.new(token.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).hexdigest()
    origin = str(env.get("LETTERBOXD_APP_ORIGIN") or "https://t2t-box.prtndz.workers.dev").rstrip("/")
    body = json.dumps({"jobId": job_id, "step": step, "done": finished, "total": all_steps, "mac": mac}).encode("utf-8")
    req = urllib.request.Request(
        f"{origin}/lebxd/app/progress",
        data=body,
        headers={"content-type": "application/json", "User-Agent": "LetterboxdStats/1.0"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            resp.read()
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError):
        return


def write_app_note(env, text: str) -> None:
    """A Mini App STATS or ZIP note. The publish step copies it onto the run."""
    root = str(env.get("RUNNER_TEMP") or "").strip()
    note = str(text or "").strip()
    if not root or not note or not app_run(env):
        return
    Path(root, "letterboxd-app-note").write_text(note, encoding="utf-8")


def event_source(env) -> str:
    """Workflow input `source`, or "" when this process was not started by that job."""
    path = env.get("GITHUB_EVENT_PATH") or ""
    if not path:
        return ""
    try:
        event = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return str((event.get("inputs") or {}).get("source") or "").strip()


def rebuild(env, owner: str, zip_path, db=None) -> tuple[str, list[str]]:
    """Write the saved library, with the RSS entries, to zip_path. (public status word, private messages)."""
    from letterboxd_rss import merged_library  # These modules import this one.
    from letterboxd_rss_poll import added_since_check, apply_unsaved, freshness, was_read
    from letterboxd_rss_store import load

    try:
        saved = load(db or D1.from_env(env), owner)
    except NotConfigured as err:
        return f"failed ({err.args[0]} is missing)", [f"{LIBRARY_HEADER}\n{library_note('not configured')}"]
    except DbError as err:
        return f"failed (database: {err.reason})", [f"{LIBRARY_HEADER}\n{library_note(err.reason)}"]
    if saved is None:
        fallback = str(env.get("APP_ZIP") or "").strip()
        if app_run(env) and fallback and Path(fallback).is_file():
            Path(zip_path).write_bytes(Path(fallback).read_bytes())
            root = str(env.get("RUNNER_TEMP") or "").strip()
            if not root or not Path(root, "letterboxd-app-note").is_file():
                write_app_note(env, APP_NOTE_NO_FEED)
            return "zip fallback", []
        return "failed (nothing saved)", [
            f"{LIBRARY_HEADER}\nNothing is saved for this chat yet, so there is nothing to chart.\n\n"
            f"First {SEND_ZIP}: Letterboxd → Settings → Import &amp; Export → Export Your Data. "
            "The bot saves it, and /charts works from then on."
        ]
    read = was_read(env)
    test = event_source(env) == "test"
    # /test reads the feed for this run and does not store it, so the next /charts still
    # compares with the library the last chart run left.
    if test:
        saved, read = apply_unsaved(env, saved)
    write_chart_zip(merged_library(saved.library, saved.sync, saved.exported_at), zip_path)
    if app_run(env):
        write_app_note(env, app_library_note(saved, read))
    return "rebuilt", [freshness(saved, read, since_export=test, added=0 if test else added_since_check(env))]


def app_library_note(saved, was_read: bool) -> str:
    """Plain Mini App copy for a STATS rebuild. Empty when the feed was read and nothing is missing."""
    lines = []
    if saved.stopped:
        lines.append(APP_NOTE_STOPPED)
    elif not was_read:
        lines.append(APP_NOTE_UNREAD)
    if saved.sync.gap_until:
        lines.append(APP_NOTE_GAP)
    return " ".join(lines)


def keep_previous(env, owner: str, zip_path, db=None) -> tuple[str, list[str]]:
    """Write the library this run animates from. Never a message.

    Runs before this run reads the feed or saves a ZIP. info.json next to the ZIP has
    as_of: when that library was current, in the form of owner_export.exported_at.
    A ZIP upload and /test write the last full export, without stored RSS entries.
    /charts writes that export plus the RSS entries already stored.
    """
    from letterboxd_rss import export_moment, merged_library  # These modules import this one.
    from letterboxd_rss_store import load

    try:
        saved = load(db or D1.from_env(env), owner)
    except NotConfigured as err:
        return f"failed ({err.args[0]} is missing)", []
    except DbError as err:
        return f"failed (database: {err.reason})", []
    if saved is None:
        return "no previous library", []
    # ZIP charts and /test compare with the last full export. RSS stays on /charts.
    if event_source(env) != "library":
        write_chart_zip(saved.library, zip_path)
        Path(zip_path).with_name("info.json").write_text(
            json.dumps({"as_of": saved.exported_at}), encoding="utf-8"
        )
        return "previous library kept", []
    as_of, checked_at = saved.exported_at, saved.sync.checked_at
    if checked_at and checked_at > export_moment(as_of):
        as_of = checked_at.replace(tzinfo=None).isoformat(timespec="seconds")
    write_chart_zip(merged_library(saved.library, saved.sync, saved.exported_at), zip_path)
    Path(zip_path).with_name("info.json").write_text(json.dumps({"as_of": as_of}), encoding="utf-8")
    return "previous library kept", []


def remember_export(db, owner: str, snapshot: Snapshot, env, now: datetime | None = None) -> tuple[str, list[str]]:
    """Save a Mini App ZIP as this Telegram account's library. No comparison and no chat copy."""
    now = now or datetime.now(timezone.utc)
    source = event_source(env)
    for _ in range(3):
        exports = _saved_exports(db, owner)
        head = exports[-1] if exports else None
        if source in ("library", "test") and head:
            return "kept", []
        if head and head["account"] != snapshot.account:
            forget(db, owner)
            exports, head = [], None
        if head:
            if head["zip_sha256"] == snapshot.zip_sha256:
                return "repeated", []
            # An older ZIP still replaces the Mini App library, so the next STATS uses it.
        old = _state_after(exports, _load_changes(db, owner)) if head else {kind: {} for kind in KINDS}
        lost = [FILES[kind] for kind in snapshot.missing if old[kind]]
        if lost:
            write_app_note(env, APP_NOTE_NO_FEED)
            return "not saved", []
        rows = _change_rows(old, snapshot.state)
        if not _save(db, owner, snapshot, rows, len(exports) + 1, now, []):
            continue
        return "saved", []
    raise DbError("conflict")


def run(action: str, env, zip_path: str | None = None, db=None) -> tuple[str, list[str]]:
    """(public status word, private messages). Expected failures become a short note."""
    owner = str(env.get("CHAT_ID") or "").strip()
    try:
        if action == "migrate":
            db = db or D1.from_env(env)
            check_access(db)
            print("library history: D1 read and write access confirmed")
            migrate(db)
            return "migrated", []
        if action == "forget":
            if not is_owner_id(owner):
                return "failed (chat id)", []
            had = forget(db or D1.from_env(env), owner)
            return "forgotten", [
                "Your saved library history and RSS entries were deleted. The next export starts a new baseline."
                if had
                else "There is no saved library history for this chat."
            ]
        listed = owner in owner_ids(env.get("LETTERBOXD_OWNER_IDS"))
        if action == "remember":
            if not app_run(env) or not is_owner_id(owner) or listed:
                return "skipped", []
            try:
                snapshot = read_snapshot(zip_path)
            except HistoryNote as note:
                write_app_note(env, APP_NOTE_NO_LOGIN if "username" in str(note) else APP_NOTE_NO_FEED)
                return "no account", []
            return remember_export(db or D1.from_env(env), owner, snapshot, env)
        if action == "rebuild" and app_run(env) and event_source(env) in ("library", "test") and is_owner_id(owner):
            return rebuild(env, owner, zip_path, db)
        if not listed:
            return "skipped", []
        if action == "rebuild":
            return rebuild(env, owner, zip_path, db)
        if action == "previous":
            return keep_previous(env, owner, zip_path, db)
        snapshot = read_snapshot(zip_path)
        return process_export(db or D1.from_env(env), owner, snapshot, env)
    except UnreadableZip:
        return "unreadable zip", []
    except NotConfigured as err:
        return f"failed ({err.args[0]} is missing)", [f"{HEADER}\n{err}"]
    except HistoryNote as note:
        if action == "remember":
            write_app_note(env, APP_NOTE_NO_LOGIN if "username" in str(note) else APP_NOTE_NO_FEED)
            return "no account", []
        return "not compared", [f"{HEADER}\n{note}"]
    except DbError as err:
        if action == "migrate":
            return f"failed. {ACCESS_ERRORS.get(err.reason, f'Database error: {err.reason}.')}", []
        if action == "forget":
            return f"failed (database: {err.reason})", [
                "The library database is not available, so your history was not fully deleted. Send /forget again later."
            ]
        return f"failed (database: {err.reason})", [f"{HEADER}\n{db_note(err.reason)}"]


def main(argv: list[str]) -> int:
    action, out_path = argv[1], argv[2]
    try:
        status, messages = run(action, os.environ, argv[3] if len(argv) > 3 else None)
    except Exception as err:  # noqa: BLE001 - a traceback could print library data
        print(f"library history: failed ({type(err).__name__})")
        return 1
    Path(out_path).write_text(json.dumps({"status": status, "messages": messages}), encoding="utf-8")
    failed = status.startswith("failed")
    # ::error:: puts the reason on the run page.
    print(f"{'::error::' if failed and os.environ.get('GITHUB_ACTIONS') else ''}library history: {status}")
    return 1 if failed else 0


if __name__ == "__main__":
    # Run the imported copy: the RSS modules import it too, and a second DbError class
    # would slip through the handlers here.
    import letterboxd_history

    raise SystemExit(letterboxd_history.main(sys.argv))

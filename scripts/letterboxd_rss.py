"""Diary entries from a Letterboxd RSS feed, layered over the owner's last full export.

Pure logic: no network, no database, no printing. The caller reads the feed and stores
the result. State dicts and Item are the ones of letterboxd_history.py.

    entries = parse_feed(data)                                    after each successful request
    sync = apply_feed(sync, entries, library, exported_at, now)
    sync = apply_export(sync, library, exported_at)               after each new ZIP
    merged_library(library, sync, exported_at)                    what the charts should show

The feed holds only the newest entries, newest first, and its length is not promised. It
has no id in common with the export, so the two are matched by film and watched day.

The run logs are public. FeedError carries one of the fixed codes below and nothing from
the feed. Never print an Entry or a Row.
"""

from __future__ import annotations

import html
import re
import unicodedata
from collections import namedtuple
from datetime import date, datetime, time, timedelta, timezone
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree

from letterboxd_history import Item, film_key

MAX_FEED_BYTES = 5_000_000  # 50 long reviews stay well under 1 MB
MAX_ELEMENTS = 20_000
MAX_DEPTH = 32
MISSES_TO_REMOVE = 2
MISS_INTERVAL = timedelta(hours=1)

TOO_LARGE = "too large"
NOT_XML = "not xml"
DOCTYPE = "doctype"
NOT_A_FEED = "not a feed"
BAD_ENTRY = "bad entry"
OTHER_ACCOUNT = "other account"

# id: the number in the guid. It stays when a watch gains or loses its review, while the
# guid changes between letterboxd-watch-N and letterboxd-review-N.
# published: UTC. logged_on: the same moment as a day in the zone the feed states.
Entry = namedtuple(
    "Entry", "id kind name year watched_on rating rewatch liked body tmdb_id published logged_on"
)
# zip_key: the item key of the same entry in the export, None when it is not there.
# seen_at: the last check that found the entry in the feed. misses: see apply_feed.
Row = namedtuple("Row", "entry zip_key seen_at misses")
# rows: id → Row. checked_at: the last successful check, None before the first one.
# gap_until: entries published before this moment may be missing, None when none are.
Sync = namedtuple("Sync", "rows checked_at gap_until", defaults=({}, None, None))


class FeedError(Exception):
    """The feed cannot be used. Nothing may be stored from it."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# --- reading the feed -------------------------------------------------------


class _Builder(ElementTree.TreeBuilder):
    """Rejects a DOCTYPE before any entity in it is declared, and bounds the tree."""

    def __init__(self):
        super().__init__()
        self.elements = self.depth = 0

    def doctype(self, name, pubid, system):
        raise FeedError(DOCTYPE)

    def start(self, tag, attrs):
        self.elements += 1
        self.depth += 1
        if self.elements > MAX_ELEMENTS or self.depth > MAX_DEPTH:
            raise FeedError(TOO_LARGE)
        return super().start(tag, attrs)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)


def _local(element) -> str:
    return element.tag.rpartition("}")[2]


def parse_feed(data: bytes, account: str | None = None) -> list[Entry]:
    """Diary entries in feed order. Lists are ignored. Raises FeedError.

    With account, the channel must link to that profile on letterboxd.com and to no other.

    One unreadable diary entry rejects the whole feed: skipped, it would look deleted.
    """
    if len(data) > MAX_FEED_BYTES:
        raise FeedError(TOO_LARGE)
    try:
        parser = ElementTree.XMLParser(target=_Builder(), encoding="utf-8")
        parser.feed(data)
        root = parser.close()
    except ElementTree.ParseError:
        raise FeedError(NOT_XML) from None
    channel = next((e for e in root if _local(e) == "channel"), None)
    if _local(root) != "rss" or channel is None:
        raise FeedError(NOT_A_FEED)
    if account is not None and _accounts(channel) != {account}:
        raise FeedError(OTHER_ACCOUNT)

    entries: dict[str, Entry] = {}
    for item in channel:
        if _local(item) != "item":
            continue
        fields: dict[str, str] = {}
        for child in item:
            fields.setdefault(_local(child), (child.text or "").strip())
        guid = re.fullmatch(r"letterboxd-(watch|review)-([0-9]{1,18})", fields.get("guid", ""))
        if guid:
            try:
                entry = _entry(guid[1], guid[2], fields)
            except (ValueError, TypeError, OverflowError):
                raise FeedError(BAD_ENTRY) from None
            entries.setdefault(entry.id, entry)
        elif "filmTitle" in fields or "watchedDate" in fields:
            raise FeedError(BAD_ENTRY)  # A diary entry with an id we do not know.
    return list(entries.values())


def _accounts(channel) -> set[str]:
    """Usernames in <link>https://letterboxd.com/name/</link> and <atom:link href=".../name/rss/"/>."""
    links = [(e.get("href") or e.text or "").strip() for e in channel if _local(e) == "link"]
    found = (re.match(r"https?://letterboxd\.com/([^/?#]+)", link, re.IGNORECASE) for link in links)
    return {match[1].lower() for match in found if match}


def _entry(kind: str, number: str, fields: dict[str, str]) -> Entry:
    # Letterboxd escapes titles twice: the XML text of "It's" is "It&#039;s".
    name = html.unescape(fields.get("filmTitle", "")).strip()
    if not name:
        raise ValueError
    year = fields.get("filmYear")
    if year and not re.fullmatch(r"[0-9]{4}", year):
        raise ValueError
    watched = fields.get("watchedDate")
    rating = float(fields["memberRating"]) if fields.get("memberRating") else None
    if rating is not None and rating not in {n / 2 for n in range(1, 11)}:
        raise ValueError
    published = parsedate_to_datetime(fields.get("pubDate", ""))
    if published.tzinfo is None:  # "-0000": UTC, zone of the author unknown.
        published = published.replace(tzinfo=timezone.utc)
    tmdb = fields.get("movieId", "")
    return Entry(
        id=str(int(number)),
        kind=kind,
        name=name,
        year=int(year) if year else None,
        watched_on=date.fromisoformat(watched).isoformat() if watched else None,
        rating=rating,
        rewatch=_yes(fields.get("rewatch")),
        liked=_yes(fields.get("memberLike")),
        body=_review(fields.get("description", "")) if kind == "review" else None,
        tmdb_id=int(tmdb) if re.fullmatch(r"[0-9]{1,18}", tmdb) else None,
        published=published.astimezone(timezone.utc),
        logged_on=published.date().isoformat(),
    )


def _yes(value: str | None) -> int:
    if value not in (None, "", "Yes", "No"):
        raise ValueError
    return int(value == "Yes")


def _paragraphs(markup: str) -> list[str]:
    """Plain text of a small HTML fragment. Every pattern is linear in its length."""
    text = re.sub(r"\s+", " ", markup)
    text = re.sub(r"(?i)<br\b[^<>]*>", "\n", text)
    text = re.sub(r"(?i)</?(?:p|div|blockquote|ul|ol|li)\b[^<>]*>", "\n\n", text)
    text = html.unescape(re.sub(r"<[^<>]*>", "", text))
    lines = "\n".join(" ".join(line.split()) for line in text.split("\n"))
    return [part.strip("\n") for part in re.split(r"\n{2,}", lines) if part.strip("\n")]


def _review(description: str) -> str | None:
    """The review without the poster and the line Letterboxd puts before the text."""
    parts = _paragraphs(description)
    if parts and re.fullmatch(
        r"This review may contain spoilers\.|(?:Watched|Rewatched) on \w+ \w+ \d{1,2}, \d{4}\.", parts[0]
    ):
        parts = parts[1:]
    return "\n\n".join(parts) or None


# --- matching ---------------------------------------------------------------


def export_moment(exported_at: str) -> datetime:
    """The moment up to which the export is surely complete, UTC.

    owner_export.exported_at is a UTC time, or only the newest logged day when the ZIP
    had no usable time. That day starts first at UTC+14.
    """
    if len(exported_at) > 10:
        return datetime.fromisoformat(exported_at).replace(tzinfo=timezone.utc)
    return datetime.combine(date.fromisoformat(exported_at), time(), timezone(timedelta(hours=14)))


def _film(item) -> tuple:
    name = unicodedata.normalize("NFC", item.name)
    return " ".join(name.split()).casefold(), item.year


def _zip_entries(library: dict) -> dict[str, Item]:
    """Diary entries, plus reviews without a watched day, which diary.csv does not have."""
    undated = {k: i for k, i in library["review"].items() if not i.watched_on and k not in library["diary"]}
    return {**undated, **library["diary"]}


def _match(entries: list[Entry], library: dict, taken: set[str], exported: datetime) -> dict[str, str]:
    """Entry id → export key, one to one, for entries that are in the export.

    Same film and watched day. Several watches on one day pair by closest logged day,
    then rewatch mark, then rating, and the surplus on either side stays unmatched.

    What is left may have had its watched day edited after the export. It was published
    before the export, so the export has it: pair it with the only entry of that film
    logged at the same time, else leave it.
    """
    films: dict[tuple, list[tuple[str, Item]]] = {}
    # Sorted, so that a tie does not depend on the order the database returned.
    for key, item in sorted(_zip_entries(library).items()):
        if key not in taken:
            films.setdefault(_film(item), []).append((key, item))

    def days_apart(entry: Entry, item: Item) -> int:
        if not item.logged_on:
            return 9999
        return abs((date.fromisoformat(entry.logged_on) - date.fromisoformat(item.logged_on)).days)

    pairs = sorted(
        (days_apart(entry, item), entry.rewatch != (item.rewatch or 0), entry.rating != item.rating, n, m)
        for n, entry in enumerate(entries)
        for m, (_, item) in enumerate(films.get(_film(entry), ()))
        if entry.watched_on == item.watched_on
    )
    links: dict[str, str] = {}
    used: set[str] = set()
    for *_, n, m in pairs:
        key = films[_film(entries[n])][m][0]
        if entries[n].id not in links and key not in used:
            links[entries[n].id] = key
            used.add(key)

    moved = {
        entry.id: [
            key
            for key, item in films.get(_film(entry), ())
            if key not in used and days_apart(entry, item) <= 1
        ]
        for entry in entries
        if entry.id not in links and entry.published <= exported
    }
    wanted = [key for keys in moved.values() for key in keys]
    links.update((id_, keys[0]) for id_, keys in moved.items() if len(keys) == 1 and wanted.count(keys[0]) == 1)
    return links


def _link_new(rows: dict[str, Row], ids, library: dict, exported: datetime) -> dict[str, Row]:
    """Look for these rows in the export. Every key another row already holds is taken."""
    taken = {row.zip_key for row in rows.values() if row.zip_key}
    links = _match([rows[id_].entry for id_ in ids], library, taken, exported)
    return {**rows, **{id_: rows[id_]._replace(zip_key=key) for id_, key in links.items()}}


def apply_feed(sync: Sync, entries: list[Entry], library: dict, exported_at: str, now: datetime) -> Sync:
    """One successful check. now: when the request started, so nothing newer is assumed seen.

    Known entries are updated, new ones are matched with the export. An entry that only
    the feed had is removed after two checks in a row without it, and only while the feed
    still reaches further back than that entry. A check soon after the last one does not
    count: both may have got the same outdated copy. Entries of the export are never removed.

    A gap is possible when even the oldest entry in the feed is newer than the last check
    or export: others may have left the feed in between.
    """
    if not entries:
        # Says nothing about older entries, so it must not count as a check either.
        return sync
    exported = export_moment(exported_at)
    known_until = max(exported, sync.checked_at or exported)

    seen = {entry.id: entry for entry in entries}
    # The last item, not the oldest date: should an old entry ever move up in the feed, its
    # date would make everything between look deleted.
    edge = entries[-1].published
    counts = int(not sync.checked_at or now - sync.checked_at >= MISS_INTERVAL)
    rows: dict[str, Row] = {}
    for id_, row in sync.rows.items():
        if id_ in seen:
            rows[id_] = Row(seen[id_], row.zip_key, now, 0)
            continue
        misses = row.misses + counts if not row.zip_key and row.entry.published > edge else 0
        if misses < MISSES_TO_REMOVE:
            rows[id_] = row._replace(misses=misses)
    # Only entries never seen before are matched: an edit must not tie a new watch to an old one.
    new = [id_ for id_ in seen if id_ not in sync.rows]
    rows.update((id_, Row(seen[id_], None, now, 0)) for id_ in new)
    rows = _link_new(rows, new, library, exported)

    oldest = min(entry.published for entry in entries)
    gap_until = sync.gap_until
    if oldest > known_until:
        gap_until = max(oldest, gap_until or oldest)
    return Sync(rows, now, gap_until)


def apply_export(sync: Sync, library: dict, exported_at: str) -> Sync:
    """A new full export was saved. It wins over everything the feed showed before it."""
    exported = export_moment(exported_at)
    keys = _zip_entries(library)
    rows = {i: r._replace(zip_key=r.zip_key if r.zip_key in keys else None, misses=0) for i, r in sync.rows.items()}
    # Linked rows stay even when the export is newer: the link survives a later date edit.
    # The others go before matching: a deleted entry must not take the key of its replacement.
    rows = {i: r for i, r in rows.items() if r.zip_key or r.seen_at > exported}
    rows = _link_new(rows, [i for i, r in rows.items() if not r.zip_key], library, exported)
    gap_until = sync.gap_until if sync.gap_until and sync.gap_until > exported else None
    return Sync(rows, sync.checked_at, gap_until)


# --- the library with the feed applied --------------------------------------


def _same_text(zip_body: str | None, body: str) -> bool:
    return " ".join(" ".join(_paragraphs(zip_body or "")).split()) == " ".join(body.split())


def merged_library(library: dict, sync: Sync, exported_at: str) -> dict:
    """A new state dict: the export plus what the feed showed after it.

    Entries of the export keep their title, year, tags and logged day: the feed has no
    tags, and films match across files by title and year. A like is only ever added, and
    only by an entry published after the export: for older ones the export decides.
    """
    exported = export_moment(exported_at)
    out = {kind: dict(items) for kind, items in library.items()}
    diary, reviews = out["diary"], out["review"]
    films = {film_key(i) for i in out["film"].values()}
    liked = {film_key(i) for i in out["like"].values()}
    ratings = {film_key(i): key for key, i in out["rating"].items()}

    rows = [row for row in sync.rows.values() if row.seen_at > exported]
    for row in sorted(rows, key=lambda r: (r.entry.published, int(r.entry.id))):
        entry, rss_key = row.entry, f"rss:{row.entry.id}"
        key = row.zip_key or rss_key
        before = diary.get(key) or reviews.get(key)
        item = Item(
            name=before.name if before else entry.name,
            year=before.year if before else entry.year,
            logged_on=before.logged_on if before else entry.logged_on,
            watched_on=entry.watched_on,
            rating=entry.rating,
            rewatch=entry.rewatch,
            tags=before.tags if before else None,
            body=None,
        )
        film = film_key(item)
        undated = item._replace(watched_on=None, rewatch=None, tags=None, rating=None)

        if entry.watched_on:
            diary[key] = item
        else:
            diary.pop(key, None)

        body, old = entry.body, reviews.get(key)
        if old and (body is None or _same_text(old.body, body)):
            body = old.body  # The export has the text as it was typed.
        if entry.kind == "review" and (body or old):
            reviews[key] = item._replace(body=body)
        elif old and old.body:
            del reviews[key]

        if film not in films:
            films.add(film)
            out["film"][rss_key] = undated
        if entry.liked and entry.published > exported and film not in liked:
            liked.add(film)
            out["like"][rss_key] = undated
        # Without a watched day no diary row carries the rating, so the film has to.
        if not entry.watched_on and entry.rating is not None and (not before or before.rating != entry.rating):
            rating_key = ratings.setdefault(film, rss_key)
            out["rating"][rating_key] = (out["rating"].get(rating_key) or undated)._replace(rating=entry.rating)
    return out

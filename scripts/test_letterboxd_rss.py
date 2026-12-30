#!/usr/bin/env python3
"""RSS parsing, matching with the export, and gap detection. All feeds are made up."""

from __future__ import annotations

import copy
import time
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from xml.sax.saxutils import escape

import letterboxd_history as h
import letterboxd_rss as r

NZ = timezone(timedelta(hours=13))
EXPORTED = "2026-12-20T09:00:00"
SPOILER = "<p><em>This review may contain spoilers.</em></p>"


def at(day, hour=12):
    """A moment in December 2026, UTC. Day 0 and below reach back into November."""
    return datetime(2026, 12, 1, hour, tzinfo=timezone.utc) + timedelta(days=day - 1)


# --- a feed -----------------------------------------------------------------


def item(number, name, watched, published, *, year=2001, rating=None, rewatch=False, like=False, review=None, **raw):
    """One diary item. raw replaces an element's text, or drops the element when None."""
    kind = "watch" if review is None else "review"
    text = "<p>Watched on Tuesday December 1, 2026.</p>" if review is None else review
    fields = {
        "title": f"{name}, {year}",
        "link": "https://letterboxd.com/nobody/film/made-up/",
        "guid": f"letterboxd-{kind}-{number}",
        "pubDate": format_datetime(published.astimezone(NZ)),
        "letterboxd:watchedDate": watched,
        "letterboxd:rewatch": "Yes" if rewatch else "No",
        "letterboxd:filmTitle": name.replace("&", "&amp;").replace("'", "&#039;"),
        "letterboxd:filmYear": year,
        "letterboxd:memberRating": rating,
        "letterboxd:memberLike": "Yes" if like else "No",
        "tmdb:movieId": 77,
        "description": f' <p><img src="https://example.com/p.jpg?a=1&amp;b=2"/></p> {text} ',
    }
    fields.update({key.replace("_", ":"): value for key, value in raw.items()})
    body = "".join(f"<{k}>{escape(str(v))}</{k}>" for k, v in fields.items() if v is not None)
    return f"<item>{body}</item>"


LIST = (
    '<item><title>A list</title><guid isPermaLink="false">letterboxd-list-5</guid>'
    "<pubDate>Tue, 01 Dec 2020 10:00:00 +1300</pubDate><description>&lt;ul&gt;&lt;/ul&gt;</description></item>"
)


def xml(*items, head="<?xml version='1.0' encoding='utf-8'?>"):
    return (
        f'{head}<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:letterboxd="https://letterboxd.com" '
        'xmlns:tmdb="https://themoviedb.org"><channel><title>Letterboxd - Nobody</title>'
        '<atom:link rel="self" href="https://letterboxd.com/nobody/rss/"/>'
        f"{''.join(items)}{LIST}</channel></rss>"
    ).encode()


def code(data):
    try:
        r.parse_feed(data)
    except r.FeedError as err:
        assert str(err) == err.code and err.__cause__ is None and (err.__suppress_context__ or not err.__context__)
        return err.code
    raise AssertionError("expected an error")


# --- an export --------------------------------------------------------------


def library(*entries, films=(), likes=(), ratings=()):
    """State of an export. entries: (uri, name, watched, logged, extra csv fields)."""
    rows = [
        {"Letterboxd URI": uri, "Name": name, "Year": "2001", "Watched Date": watched, "Date": logged, **extra}
        for uri, name, watched, logged, extra in entries
    ]
    names = dict.fromkeys([row["Name"] for row in rows] + list(films))

    def film(name, **extra):
        return {"Letterboxd URI": f"film-{name}", "Name": name, "Year": "2001", "Date": "2026-12-01", **extra}

    return {
        "film": h._items("film", [film(n) for n in names]),
        "diary": h._items("diary", [row for row in rows if row["Watched Date"]]),
        "rating": h._items("rating", [film(n, Rating=v) for n, v in ratings]),
        "like": h._items("like", [film(n) for n in likes]),
        "review": h._items("review", [row for row in rows if row.get("Review")]),
    }


class Bot:
    """What PR 4 and 5 will do around the module: keep the state, feed it checks and exports."""

    def __init__(self, lib=None, exported=EXPORTED):
        self.sync = r.Sync()
        self.lib, self.exported = lib or library(), exported

    def check(self, day, *items, hour=12):
        before = copy.deepcopy((self.sync, self.lib))
        sync = r.apply_feed(self.sync, r.parse_feed(xml(*items)), self.lib, self.exported, at(day, hour))
        assert (self.sync, self.lib) == before  # Inputs are never changed in place.
        self.sync = sync
        return self

    def export(self, lib, exported):
        self.sync = r.apply_export(self.sync, lib, exported)
        self.lib, self.exported = lib, exported
        return self

    @property
    def merged(self):
        before = copy.deepcopy(self.lib)
        out = r.merged_library(self.lib, self.sync, self.exported)
        assert self.lib == before
        return out

    def diary(self):
        return sorted((i.name, i.watched_on, i.rating, i.rewatch) for i in self.merged["diary"].values())

    @property
    def gap(self):
        return self.sync.gap_until is not None


# --- parsing ----------------------------------------------------------------


def test_fields():
    [entry] = r.parse_feed(
        xml(item("0042", "It's Me & You", "2026-12-20", at(21, 13), rating="4.5", rewatch=True, like=True))
    )
    assert entry == r.Entry(
        id="42", kind="watch", name="It's Me & You", year=2001, watched_on="2026-12-20", rating=4.5, rewatch=1,
        liked=1, body=None, tmdb_id=77, published=at(21, 13), logged_on="2026-12-22",  # 02:00 in New Zealand
    )


def test_optional_fields():
    [entry] = r.parse_feed(
        xml(item(1, "Кино", None, at(21), letterboxd_filmYear=None, letterboxd_rewatch=None, tmdb_movieId=None))
    )
    assert (entry.name, entry.year, entry.watched_on, entry.rating, entry.rewatch, entry.liked, entry.tmdb_id) == (
        "Кино", None, None, None, 0, 0, None,
    )


def test_lists_and_empty_feed():
    assert r.parse_feed(xml()) == []
    assert [e.id for e in r.parse_feed(xml(LIST, item(1, "Alpha", "2026-12-20", at(20)), LIST))] == ["1"]


def test_review_text():
    def body(text):
        [entry] = r.parse_feed(xml(item(1, "Alpha", "2026-12-20", at(20), review=text)))
        return entry.body

    assert body("<p>It&#8217;s <b>so</b>\n  quiet.<br />Too quiet.</p> <p>1 &lt; 2</p>") == (
        "It\u2019s so quiet.\nToo quiet.\n\n1 < 2"
    )
    assert body(f"{SPOILER}<p>He did it.</p>") == "He did it."
    assert body("<p>He said:</p><p>This review may contain spoilers.</p>") == (
        "He said:\n\nThis review may contain spoilers."
    )
    assert body("<blockquote><p>Quote</p></blockquote><p>Reply</p>") == "Quote\n\nReply"
    assert body("<p>" + "x" * 6000 + "</p>") == "x" * 6000
    assert body("") is None


def test_entity_attacks():
    dtd = "<?xml version='1.0'?><!DOCTYPE rss [{}]>"
    bomb = '<!ENTITY a "ha">' + "".join(
        f'<!ENTITY {b} "{f"&{a};" * 10}">' for a, b in zip("abcdefgh", "bcdefghi")
    )
    file, url = '<!ENTITY i SYSTEM "file:///etc/passwd">', '<!ENTITY % i SYSTEM "http://127.0.0.1:9/x">%i;'
    for inside in (bomb, file, url, ""):
        assert code(xml(item(1, "Alpha", "2026-12-20", at(20)), head=dtd.format(inside))) == r.DOCTYPE
    assert code(xml("<item><title>&i;</title></item>")) == r.NOT_XML


def test_oversized():
    assert code(b"x" * (r.MAX_FEED_BYTES + 1)) == r.TOO_LARGE
    assert code(xml("<item/>" * r.MAX_ELEMENTS)) == r.TOO_LARGE
    assert code(b"<a>" * (r.MAX_DEPTH + 1)) == r.TOO_LARGE
    # The largest accepted text must not cost quadratic time.
    started = time.monotonic()
    for piece in ("<", "<p", "&", " ", "<br>", "\n ", "<!--", "</p>", "&#"):
        r._paragraphs(piece * (r.MAX_FEED_BYTES // len(piece)))
    assert time.monotonic() - started < 60


def test_broken_feeds():
    good = xml(item(1, "Alpha", "2026-12-20", at(20)))
    assert code(b"") == code(good[:-20]) == code(b"\xff\xfe\x00") == code(good + b"<x/>") == r.NOT_XML
    assert code(good.replace(b"Alpha", b"\xff\xfe")) == r.NOT_XML
    assert code(b"<!DOCTYPE html><html><body>Just a moment...</body></html>") == r.DOCTYPE
    assert code(b"<html><body>Just a moment...</body></html>") == r.NOT_A_FEED
    assert code(b"<rss version='2.0'/>") == r.NOT_A_FEED
    # A wrong or unknown encoding name does not matter: the bytes are read as UTF-8.
    assert r.parse_feed(good.replace(b"encoding='utf-8'", b"encoding='x-none'")) == r.parse_feed(good)


def test_bad_entry_rejects_the_feed():
    good = item(1, "Alpha", "2026-12-20", at(20))
    for bad in (
        {"letterboxd_filmTitle": None}, {"letterboxd_filmTitle": " "}, {"letterboxd_filmYear": "soon"},
        {"letterboxd_watchedDate": "2026-13-40"}, {"letterboxd_memberRating": "nan"},
        {"letterboxd_memberRating": "7"}, {"letterboxd_memberRating": "4.2"}, {"letterboxd_rewatch": "Maybe"},
        {"letterboxd_memberLike": "1"}, {"pubDate": None}, {"pubDate": "yesterday"},
        {"pubDate": "Fri, 31 Dec 9999 23:00:00 -1200"}, {"guid": "letterboxd-viewing-2"}, {"guid": None},
    ):
        secret = item(2, "Secret Title", "2026-12-20", at(20), **bad)
        assert code(xml(good, secret)) == r.BAD_ENTRY, bad


# --- matching ---------------------------------------------------------------


def test_repeated_entry():
    a = item(1, "Alpha", "2026-12-21", at(21), rating="4")
    bot = Bot().check(22, a, a)
    once = bot.merged
    assert bot.diary() == [("Alpha", "2026-12-21", 4.0, 0)]
    assert bot.check(23, a).merged == once and len(bot.sync.rows) == 1


def test_entry_already_in_the_export():
    lib = library(
        ("u1", "It's  Me & You", "2026-12-18", "2026-12-19", {"Rating": "4", "Tags": "tv, late"}),
        ratings=[("It's  Me & You", "4")],
    )
    bot = Bot(lib).check(21, item(1, "It's Me & You", "2026-12-18", at(18), rating="4"))
    assert bot.sync.rows["1"].zip_key == "u1"
    assert bot.merged == lib


def test_rewatch():
    lib = library(("u1", "Alpha", "2026-12-10", "2026-12-10", {"Rating": "3"}))
    first = item(1, "Alpha", "2026-12-10", at(10), rating="3")
    bot = Bot(lib).check(22, item(2, "Alpha", "2026-12-22", at(22), rating="5", rewatch=True), first)
    assert bot.diary() == [("Alpha", "2026-12-10", 3.0, 0), ("Alpha", "2026-12-22", 5.0, 1)]
    assert len(bot.merged["film"]) == 1


def test_two_watches_on_one_day():
    day = "2026-12-19"
    one = ("u1", "Alpha", day, day, {"Rating": "3"})
    two = ("u2", "Alpha", day, day, {"Rating": "5", "Rewatch": "Yes"})
    rss1 = item(1, "Alpha", day, at(19, 8), rating="3")
    rss2 = item(2, "Alpha", day, at(19, 9), rating="5", rewatch=True)
    both = [("Alpha", day, 3.0, 0), ("Alpha", day, 5.0, 1)]
    for lib, feed in (
        (library(one, two), (rss2, rss1)),  # both sides have both
        (library(one, two), (rss2,)),  # the first one already left the feed
        (library(two, one), (rss2,)),
        (library(one), (rss2, rss1)),  # the second one is new
        (library(), (rss2, rss1)),
    ):
        assert Bot(lib).check(21, *feed).diary() == both
    # The same, when the second one appears in a later check.
    assert Bot(library(one)).check(21, rss1).check(22, rss2, rss1).diary() == both


def test_new_entry_does_not_take_a_linked_one():
    """The first watch left the feed after it was linked."""
    day = "2026-12-19"
    lib = library(("u1", "Alpha", day, day, {"Rating": "3"}))
    bot = Bot(lib).check(21, item(1, "Alpha", day, at(19), rating="3"))
    bot.check(23, item(2, "Alpha", day, at(22), rating="5"), item(3, "Beta", "2026-12-20", at(20)))
    assert bot.diary() == [("Alpha", day, 3.0, 0), ("Alpha", day, 5.0, 0), ("Beta", "2026-12-20", None, 0)]


def test_edits():
    lib = library(("u1", "Alpha", "2026-12-18", "2026-12-18", {"Rating": "4", "Tags": "tv"}))
    bot = Bot(lib)
    bot.check(21, item(2, "Beta", "2026-12-21", at(21), rating="2"), item(1, "Alpha", "2026-12-18", at(18), rating="4"))
    # Rating, date and a new review, which also changes the guid from watch-N to review-N.
    bot.check(
        22,
        item(2, "Beta", "2026-12-20", at(21), rating="3", review="<p>Better.</p>"),
        item(1, "Alpha", "2026-12-17", at(18), review="<p>Hm.</p>", rewatch=True),
    )
    assert bot.diary() == [("Alpha", "2026-12-17", None, 1), ("Beta", "2026-12-20", 3.0, 0)]
    reviews = bot.merged["review"]
    assert {(k, i.body, i.watched_on, i.tags) for k, i in reviews.items()} == {
        ("u1", "Hm.", "2026-12-17", "tv"), ("rss:2", "Better.", "2026-12-20", None),
    }
    # The edits stay after the entries leave the feed, and a removed review goes away.
    bot.check(23, item(3, "Gamma", "2026-12-23", at(23)), item(2, "Beta", "2026-12-20", at(21), rating="3"))
    assert bot.diary()[0] == ("Alpha", "2026-12-17", None, 1)
    assert list(bot.merged["review"]) == ["u1"]


def test_edit_onto_a_day_of_the_export():
    """A new watch moved onto the day of an old one is still a second watch."""
    lib = library(("u1", "Alpha", "2026-12-18", "2026-12-18", {}))
    bot = Bot(lib).check(22, item(2, "Alpha", "2026-12-21", at(21)), item(9, "Beta", "2026-12-20", at(20)))
    bot.check(23, item(2, "Alpha", "2026-12-18", at(21)), item(9, "Beta", "2026-12-20", at(20)))
    assert [row[:2] for row in bot.diary()] == [("Alpha", "2026-12-18")] * 2 + [("Beta", "2026-12-20")]


def test_date_edited_before_the_first_check():
    entry = ("u1", "Alpha", "2026-12-18", "2026-12-19", {})
    moved = item(1, "Alpha", "2026-12-15", at(19))
    assert Bot(library(entry)).check(21, moved).diary() == [("Alpha", "2026-12-15", None, 0)]
    # Two candidates logged together: no guess, so a duplicate stays until the next export.
    lib = library(entry, ("u2", "Alpha", "2026-12-17", "2026-12-19", {}))
    assert len(Bot(lib).check(21, moved).diary()) == 3
    # Published after the export: it cannot be in it.
    assert len(Bot(library(entry)).check(21, item(1, "Alpha", "2026-12-15", at(20))).diary()) == 2


def test_deleted_entry_that_only_the_feed_had():
    old, gone, new = (
        item(n, name, f"2026-12-{d}", at(d)) for n, name, d in ((1, "Old", 20), (2, "Gone", 21), (3, "New", 22))
    )
    bot = Bot().check(22, gone, old)
    assert "2" in bot.check(22.02, new, old).sync.rows  # maybe a copy from before it was logged
    assert "2" not in bot.check(22.05, new, old).sync.rows  # an hour after it was last seen
    assert [row[0] for row in bot.diary()] == ["New", "Old"]
    assert "2" in bot.check(23, new, gone, old).sync.rows  # a wrong guess heals when it is back


def test_entry_that_left_the_feed_is_not_deleted():
    old, new = item(1, "Old", "2026-12-20", at(20)), item(2, "New", "2026-12-22", at(22))
    bot = Bot().check(21, old)
    for day in (22, 23, 24):
        bot.check(day, new)
    bot.check(25).check(26)  # An empty feed proves nothing.
    assert [row[0] for row in bot.diary()] == ["New", "Old"]
    assert bot.sync.checked_at == at(24)
    # An old entry on top must not make everything below it look deleted.
    ancient = item(9, "Ancient", "2020-01-01", at(-300))
    for day in (27, 28, 29):
        bot.check(day, ancient, new)
    assert "1" in bot.sync.rows


def test_deleted_entry_of_the_export_stays():
    lib = library(("u1", "Alpha", "2026-12-19", "2026-12-19", {}), ("u2", "Old", "2026-12-10", "2026-12-10", {}))
    old = item(2, "Old", "2026-12-10", at(10))
    bot = Bot(lib).check(21, item(1, "Alpha", "2026-12-19", at(19), rating="4"), old)
    for day in (22, 23, 24):
        bot.check(day, old)
    assert ("Alpha", "2026-12-19", 4.0, 0) in bot.diary()


def test_review_without_a_watch():
    lib = library(("u1", "Alpha", "", "2026-12-15", {"Rating": "3", "Review": "Fine."}), ratings=[("Alpha", "3.5")])
    alpha = item(1, "Alpha", None, at(15), rating="3", review="<p>Fine.</p>")
    beta = item(2, "Beta", None, at(21), rating="4", review="<p>New.</p>")
    bot = Bot(lib).check(21, beta, alpha)
    out = bot.merged
    assert out["diary"] == {}
    assert {(i.name, i.body, i.watched_on, i.logged_on) for i in out["review"].values()} == {
        ("Alpha", "Fine.", None, "2026-12-15"), ("Beta", "New.", None, "2026-12-22"),
    }
    assert {i.name for i in out["film"].values()} == {"Alpha", "Beta"}
    # The old review does not undo a later rating of the film. The new one brings its own.
    assert {(i.name, i.rating) for i in out["rating"].values()} == {("Alpha", 3.5), ("Beta", 4.0)}
    bot.check(22, beta, item(1, "Alpha", None, at(15), rating="5", review="<p>Fine.</p>"))
    assert {(k, i.rating) for k, i in bot.merged["rating"].items()} >= {("film-Alpha", 5.0)}
    # It gets a watched day later: one diary entry, still one review.
    bot.check(23, beta, item(1, "Alpha", "2026-12-14", at(15), rating="5", review="<p>Fine.</p>"))
    assert bot.diary() == [("Alpha", "2026-12-14", 5.0, 0)] and len(bot.merged["review"]) == 2
    # And loses it again.
    assert bot.check(24, beta, alpha).diary() == []


def test_review_text_of_the_export_is_kept():
    typed = "So <b>quiet</b>.\r\n\r\nToo quiet."
    lib = library(("u1", "Alpha", "2026-12-18", "2026-12-18", {"Review": typed}))

    def body(text):
        bot = Bot(lib).check(21, item(1, "Alpha", "2026-12-18", at(18), review=text))
        return bot.merged["review"]["u1"].body

    assert body("<p>So <b>quiet</b>.</p><p>Too quiet.</p>") == typed
    assert body("<p>Loud.</p>") == "Loud."
    lib["review"]["u1"] = lib["review"]["u1"]._replace(body=None)
    assert body("") is None  # An export can hold a review row without text. The row stays.
    lib["review"]["u1"] = lib["review"]["u1"]._replace(body=typed)
    assert body("") == typed  # Marked as a review but without text: not a reason to delete it.


def test_likes():
    lib = library(("u1", "Alpha", "2026-12-18", "2026-12-18", {}), likes=["Alpha"])
    alpha = item(1, "Alpha", "2026-12-18", at(18), like=False)
    bot = Bot(lib).check(22, item(2, "Beta", "2026-12-21", at(21), like=True), alpha)
    assert [i.name for i in bot.merged["like"].values()] == ["Alpha", "Beta"]
    # A like that only the feed showed follows the feed.
    bot.check(23, item(2, "Beta", "2026-12-21", at(21)), alpha)
    assert [i.name for i in bot.merged["like"].values()] == ["Alpha"]


def test_the_export_decides_likes_of_older_entries():
    """Unliked before the export, or liked after it: the feed cannot tell these apart."""
    lib = library(("u1", "Alpha", "2026-12-18", "2026-12-18", {}))
    alpha = item(1, "Alpha", "2026-12-18", at(18), like=True)
    late = item(2, "Beta", "2026-12-15", at(20, 8), like=True)  # not matched, but published before the export
    bot = Bot(lib).check(21, late, alpha)
    assert bot.merged["like"] == {} and len(bot.diary()) == 2
    # A new entry of the same film, published after the export, does add it.
    bot.check(22, item(3, "Alpha", "2026-12-21", at(21), like=True, rewatch=True), late, alpha)
    assert [i.name for i in bot.merged["like"].values()] == ["Alpha"]
    # Once a newer export covers that entry too, it decides again.
    lib = library(*[(f"u{n}", "Alpha", f"2026-12-{d}", f"2026-12-{d}", {}) for n, d in ((1, 18), (3, 21))])
    bot.export(lib, "2026-12-23T09:00:00")
    bot.check(24, item(3, "Alpha", "2026-12-21", at(21), like=True, rewatch=True), alpha)
    assert bot.merged["like"] == {}


def test_new_export_wins():
    alpha, beta, gone = (
        item(1, "Alpha", "2026-12-21", at(21), rating="2"),
        item(2, "Beta", "2026-12-22", at(22), rating="2"),
        item(3, "Gone", "2026-12-22", at(22, 13)),
    )
    bot = Bot().check(23, gone, beta, alpha)
    lib = library(
        ("u1", "Alpha", "2026-12-21", "2026-12-22", {"Rating": "4"}),
        ("u2", "Beta", "2026-12-20", "2026-12-23", {}),  # the day and the rating were edited before the export
    )
    bot.export(lib, "2026-12-24T09:00:00")
    assert bot.merged == lib
    # The next check still knows both, so nothing is added twice.
    bot.check(25, item(2, "Beta", "2026-12-20", at(22)), item(1, "Alpha", "2026-12-21", at(21), rating="4"))
    assert bot.merged == lib


def test_new_export_keeps_what_was_seen_after_it():
    """The ZIP was made on day 22 and sent on day 24, after two more checks."""
    alpha = item(1, "Alpha", "2026-12-21", at(21), rating="2")
    bot = Bot().check(21, alpha, hour=18).check(
        23,
        item(2, "Beta", "2026-12-23", at(23)),
        item(1, "Alpha", "2026-12-19", at(21), rating="5"),  # edited after the export
    )
    bot.export(library(("u1", "Alpha", "2026-12-21", "2026-12-22", {"Rating": "2"})), "2026-12-22T09:00:00")
    assert bot.diary() == [("Alpha", "2026-12-19", 5.0, 0), ("Beta", "2026-12-23", None, 0)]
    assert bot.sync.rows["1"].zip_key == "u1" and bot.sync.rows["2"].zip_key is None


def test_new_export_after_delete_and_log_again():
    """The deleted entry must not take the export's row from the one that replaced it."""
    keep = item(1, "Old", "2026-12-20", at(20))
    bot = Bot().check(21, item(2, "Alpha", "2026-12-21", at(21), rating="1"), keep)
    bot.check(22, item(3, "Alpha", "2026-12-21", at(22, 8), rating="4"), keep)
    lib = library(
        ("u1", "Old", "2026-12-20", "2026-12-20", {}),
        ("u3", "Alpha", "2026-12-21", "2026-12-22", {"Rating": "4"}),
    )
    bot.export(lib, "2026-12-22T18:00:00")
    assert bot.merged == lib
    bot.check(23, item(3, "Alpha", "2026-12-21", at(22, 8), rating="4"), keep)
    assert bot.merged == lib and bot.sync.rows["3"].zip_key == "u3" and "2" not in bot.sync.rows


def test_new_export_without_a_linked_entry():
    lib = library(("u1", "Alpha", "2026-12-18", "2026-12-18", {}))
    bot = Bot(lib).check(21, item(1, "Alpha", "2026-12-18", at(18)))
    bot.export(library(films=["Alpha"]), "2026-12-22T09:00:00")
    assert bot.sync.rows == {} and bot.diary() == []


def test_export_with_a_day_only():
    assert r.export_moment("2026-12-20T09:00:00") == at(20, 9)
    assert r.export_moment("2026-12-20") == at(19, 10)
    bot = Bot(exported="2026-12-20").check(20, item(1, "Alpha", "2026-12-19", at(19, 11)))
    assert bot.gap and len(bot.diary()) == 1


# --- gaps -------------------------------------------------------------------


def test_gap_after_the_export():
    assert not Bot().check(22, item(2, "Beta", "2026-12-21", at(21)), item(1, "Alpha", "2026-12-20", at(20, 9))).gap
    assert Bot().check(22, item(2, "Beta", "2026-12-21", at(21)), item(1, "Alpha", "2026-12-20", at(20, 10))).gap


def test_gap_between_checks():
    first = item(1, "Alpha", "2026-12-20", at(20, 8))
    bot = Bot().check(21, first)
    assert not bot.check(22, item(2, "Beta", "2026-12-21", at(21))).gap  # published exactly at the last check
    assert bot.check(24, item(4, "Delta", "2026-12-24", at(24, 9)), item(3, "Gamma", "2026-12-23", at(23))).gap
    assert [row[0] for row in bot.diary()] == ["Alpha", "Beta", "Delta", "Gamma"]  # everything seen is kept
    # Later checks without a new gap do not clear it, and neither does an export made before it.
    assert bot.check(25, item(4, "Delta", "2026-12-24", at(24, 9))).gap
    assert bot.export(library(), "2026-12-22T18:00:00").gap
    assert not bot.export(library(), "2026-12-24T18:00:00").gap


def test_failed_and_empty_checks_do_not_hide_a_gap():
    bot = Bot().check(21, item(1, "Alpha", "2026-12-20", at(20, 8))).check(23)
    assert bot.sync.checked_at == at(21) and not bot.gap
    assert bot.check(24, item(2, "Beta", "2026-12-22", at(22))).gap


def main() -> int:
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
    print("test_letterboxd_rss: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Charts from the saved library match charts from the export it was saved from.

Synthetic exports, a local SQLite copy of the D1 schema, and a fake TMDB in place of the
network. Every PNG is compared byte for byte.
"""

from __future__ import annotations

import csv
import io
import json
import os
import subprocess
import sys
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import letterboxd_history as h
from letterboxd_rss import Entry
from letterboxd_rss_store import record_check
from test_letterboxd_history import ANN, BOB, D1, D2, D3, ENV, EVE, NOW, TMP, Library, LocalDb, ann, send
from test_letterboxd_rss_store import LocalDb as FeedDb

SCRIPTS = Path(__file__).resolve().parent
OWNER_ENV = {**ENV, "CHAT_ID": ANN}

# Runs a chart script with TMDB answered from the title alone. FAKE_TMDB picks a failure.
# FAKE_TMDB_LOG is a file that gets one line per request.
FAKE_TMDB = r'''
import io, os, runpy, sys, urllib.error, urllib.parse, urllib.request, json, zlib
sys.path.insert(0, os.environ["SCRIPTS"])
import time
time.sleep = lambda s: None
mode = os.environ.get("FAKE_TMDB", "")
titles = {}

def pick(names, seed, n):
    return [{"name": names[(seed // 7 ** i) % len(names)]} for i in range(n)]

def urlopen(request, timeout=None):
    url = urllib.parse.urlsplit(request.full_url)
    assert url.netloc == "api.themoviedb.org", url.netloc
    query = dict(urllib.parse.parse_qsl(url.query))
    if os.environ.get("FAKE_TMDB_LOG"):
        with open(os.environ["FAKE_TMDB_LOG"], "a") as log:
            log.write(url.path + " " + query.get("query", "") + "\n")
    if url.path.endswith("/search/movie"):
        title = query["query"]
        seed = zlib.crc32((title + query.get("year", "")).encode())
        titles[seed] = title, query.get("year", "")
        if mode == "http":
            raise urllib.error.HTTPError(request.full_url, 404, title, {}, None)
        if mode == "network":
            raise urllib.error.URLError(request.full_url)
        if mode == "some" and seed % 5 == 0:
            raise urllib.error.URLError(request.full_url)
        if mode == "odd answer":
            return io.BytesIO(b'{"status_message": "try later"}')
        if mode == "value":
            raise ValueError("bad answer for " + title)
        found = [] if seed % 11 == 0 else [{"id": seed, "title": title, "release_date": query.get("year", "")}]
        body = {"results": found}
    else:
        seed = int(url.path.rsplit("/", 1)[1])
        if mode == "some" and seed % 5 == 1:
            raise urllib.error.HTTPError(request.full_url, 503, titles[seed][0], {}, None)
        body = {
            "title": titles[seed][0], "release_date": titles[seed][1], "original_language": ["en", "fr", "ja"][seed % 3],
            "genres": pick(["Drama", "Comedy", "Horror", "Western"], seed, 1 + seed % 2),
            "production_countries": pick(["France", "Japan", "United States of America"], seed, 1),
            "production_companies": pick(["Studio A", "Studio B", "Studio C"], seed, 1),
            "credits": {"crew": [{"job": "Director", **p} for p in pick(["Ann D", "Bob D", "Cy D"], seed, 1)],
                        "cast": pick(["Actor 1", "Actor 2", "Actor 3", "Actor 4"], seed, 3)},
        }
        if mode == "no credits":
            del body["credits"]
    return io.BytesIO(json.dumps(body).encode())

urllib.request.urlopen = urlopen
sys.argv = sys.argv[1:]
if mode == "crash":  # after TMDB, before the first chart is written
    import letterboxd_palette
    def save_dark_figure(*args, **kwargs):
        raise ValueError("Secret Title")
    letterboxd_palette.save_dark_figure = save_dark_figure
runpy.run_path(sys.argv[0], run_name="__main__")
'''


def base62(n):
    digits = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
    return (base62(n // 62) if n >= 62 else "") + digits[n % 62]


def big_library():
    """Every shape that decides a chart: rewatches, ties, gaps in ratings, odd titles."""
    lib = Library("ann")
    odd = {3: "Quote \"One\", Two", 7: "Ünï — 映画", 11: "1984", 12: "1984", 17: "NA", 23: "Line & <b>Tag</b>"}
    for i in range(60):
        lib.film(
            f"f{i}", odd.get(i, f"Film {i:02d}"), "" if i == 29 else 1950 + i * 7 % 74,
            rating=[None, "2", "3.5", "4", "5"][i % 5], liked="2026-10-01" if i % 4 == 0 else None,
        )
    for n in range(90):
        slug, day = f"f{n * 13 % 40}", (date(2024, 1, 3) + timedelta(days=n * 11 % 900)).isoformat()
        lib.entry(base62(5000 + n), slug, day, ["", "1.5", "3", "4.5"][n % 4], rewatch=n >= 40,
                  tags="a, b" if n % 9 == 0 else "", review=f"Take {n}.\r\n\"Quoted\", <b>bold</b>" if n % 3 == 0 else None)
    # One film three times on one day: the last entry decides its rating. These codes are
    # ZZ, 10z and 10A, which plain text sorts in reverse.
    for n, rating in ((3843, "5"), (3879, "1"), (3880, "2.5")):
        lib.entry(base62(n), "f1", "2026-11-11", rating, rewatch=True, review=f"Again {n}")
    # Logged later than watched, and a second review on that logged day.
    late = base62(6000)
    lib.entry(late, "f2", "2025-02-02", "4", review="Late")
    lib.diary[late]["Date"] = lib.reviews[late]["Date"] = "2026-11-11"
    return lib


def as_letterboxd_sorts(lib):
    """diary.csv by watched day, reviews.csv by logged day, then both in the order of entry."""
    entered = {uri: n for n, uri in enumerate(lib.diary)}
    lib.diary = dict(sorted(lib.diary.items(), key=lambda r: (r[1]["Watched Date"], entered[r[0]])))
    lib.reviews = dict(sorted(lib.reviews.items(), key=lambda r: (r[1]["Date"], entered[r[0]])))
    return lib


def rebuilt(db, owner=ANN):
    path = TMP / f"rebuilt-{len(list(TMP.iterdir()))}.zip"
    status, [text] = h.run("rebuild", {**ENV, "CHAT_ID": owner}, path, db)
    assert status == "rebuilt" and "Full export: <b>" in text, (status, text)
    return path


def charts(zip_path, driver=FAKE_TMDB, **env):
    """{file name: bytes} from both chart scripts, plus their public output."""
    work = TMP / f"charts-{len(list(TMP.iterdir()))}"
    work.mkdir()
    fake = TMP / "fake_tmdb.py"
    fake.write_text(driver, encoding="utf-8")
    keep = {k: v for k, v in os.environ.items() if not k.startswith(("LETTERBOXD_", "LEBXD", "CHAT_ID"))}
    log = ""
    for script in ("letterboxd_calendar_charts.py", "letterboxd_genre_charts.py"):
        done = subprocess.run(
            [sys.executable, str(fake), str(SCRIPTS / script), str(zip_path)], cwd=work, text=True, capture_output=True,
            env={**keep, "MPLBACKEND": "Agg", "PYTHONHASHSEED": "0", "SCRIPTS": str(SCRIPTS), "TMDB_BEARER_TOKEN": "fake", **env},
        )
        log += done.stdout + done.stderr
        assert done.returncode == 0 or env.get("FAKE_TMDB"), log
    return {p.name: p.read_bytes() for p in work.iterdir()}, log


def comparable(name, data):
    """Both files list films from sets and from watched.csv, in no fixed order. Neither is sent."""
    if name.endswith(".csv"):
        return sorted(data.splitlines())
    if name == "genre_summary.json":
        return json.loads(data, object_hook=lambda o: {**o, "film_keys": sorted(o["film_keys"])} if "film_keys" in o else o)
    return data


def test_every_chart_matches_the_export():
    db, lib = LocalDb(), big_library()
    # The library comes from several exports, with edits and removals in between.
    first = lib.entry(base62(3700), "f5", "2026-10-01", "3", review="Deleted later")
    lib.film("gone", "Gone", 1999, "1", liked="2026-01-05")
    lib.ratings["f3"]["Rating"] = "0.5"
    send(db, as_letterboxd_sorts(lib).zip(D1))
    del lib.diary[base62(3700)], lib.reviews[base62(3700)], first
    for part in (lib.watched, lib.ratings, lib.likes):
        del part["gone"]
    lib.ratings["f3"]["Rating"] = "4"
    send(db, as_letterboxd_sorts(lib).zip(D2))
    lib.film("new", "New", 2026, "5", liked="2026-12-28")
    last = as_letterboxd_sorts(lib).zip(D3)
    send(db, last)

    path = rebuilt(db)
    customized = {
        "LETTERBOXD_TOP_N": "5", "LETTERBOXD_MIN_RATED": "2", "LETTERBOXD_INCLUDE_REWATCH_IN_AVERAGES": "true",
        "LETTERBOXD_RATING_SCALE": "10", "LETTERBOXD_PACE": "all", "LETTERBOXD_DATE_FROM": "2024-06-01", "LETTERBOXD_DATE_TO": "2026-11-30",
        "LETTERBOXD_INCLUDE_UNDATED": "true", "LETTERBOXD_INCLUDE_DRAMA": "false",
        "LETTERBOXD_SEARCH_KEYWORDS": json.dumps(["Actor 1", "1984", "france"]),
    }
    for env in ({}, customized):
        want, _ = charts(last, **env)
        got, _ = charts(path, **env)
        assert want.keys() == got.keys()
        assert ("search_keyword_lists.json" in want) == (env is customized)
        pngs = [name for name in want if name.endswith(".png")]
        assert len([n for n in pngs if "genre" in n or "director" in n or "studio" in n]) >= 8 and len(pngs) >= 25, pngs
        for name in want:
            assert comparable(name, want[name]) == comparable(name, got[name]), (env, name)


def test_feed_entries_chart_like_a_newer_export():
    """An old export plus the feed gives the same charts as a full export made later."""
    db, lib = FeedDb(), big_library()
    send(db, as_letterboxd_sorts(lib).zip(D1))
    lib.film("new", "New & <i>Improved</i>", 2026, rating="4.5", liked="2026-12-10")
    watches = (  # the last two are on one day, so their order decides the rating
        ("new", "2026-12-10", "4.5", False, "Good.\n\nVery."), ("f1", "2026-12-11", None, True, None),
        ("f2", "2026-12-12", "1", True, "Worse."), ("f2", "2026-12-12", "5", True, "Better."),
    )
    entries = []
    for n, (slug, day, rating, rewatch, body) in enumerate(watches):
        lib.entry(base62(7000 + n), slug, day, rating or "", rewatch=rewatch, review=body)
        film = lib.watched[slug]
        entries.append(Entry(
            str(900 + n), "review" if body else "watch", film["Name"], int(film["Year"]), day, float(rating) if rating else None,
            int(rewatch), int(slug == "new"), body, None, datetime.fromisoformat(f"{day}T{10 + n}:00:00+00:00"), day,
        ))
    assert record_check(db, ANN, "ann", entries[::-1], datetime(2026, 12, 13, tzinfo=timezone.utc)).sync.rows
    want, _ = charts(as_letterboxd_sorts(lib).zip(D2))
    got, _ = charts(rebuilt(db))
    old, _ = charts(rebuilt_without_feed(db))
    pngs = [name for name in want if name.endswith(".png")]
    assert want.keys() == got.keys() and len(pngs) >= 25
    for name in pngs:
        assert want[name] == got[name], name
    assert any(want[name] != old[name] for name in pngs)


def rebuilt_without_feed(db):
    h.write_chart_zip(h.load_library(db, ANN).state, TMP / "old.zip")
    return TMP / "old.zip"


def test_the_zip_holds_the_whole_library():
    db, lib = LocalDb(), as_letterboxd_sorts(big_library())
    source = lib.zip(D1)
    send(db, source)
    state = h.read_snapshot(source, NOW).state
    path = rebuilt(db)
    with zipfile.ZipFile(path) as zf, zipfile.ZipFile(source) as original:
        assert sorted(zf.namelist()) == sorted(h.FILES.values())
        for kind, member in h.FILES.items():
            rows = h._rows(zf, member)
            assert h._items(kind, rows) == state[kind], kind
            if kind in ("diary", "review"):  # the order decides ties
                assert rows == h._rows(original, member), kind

    # It has no owner in it, so it can never become a new export.
    before = db.dump()
    assert h.run("compare", OWNER_ENV, path, db)[0] == "not compared" and db.dump() == before


def test_the_owner_learns_how_fresh_the_charts_are():
    db, lib = LocalDb(), ann()
    send(db, lib.zip(D1))
    lib.film("new", "New", 2026, "5")
    send(db, lib.zip(D2))
    _, [text] = h.run("rebuild", OWNER_ENV, TMP / "fresh.zip", db)
    assert text == (
        "<b>Saved library</b>\nFull export: <b>20 December 2026</b>. Last successful RSS check: <b>none since this export</b>.\n"
        "Anything you changed on Letterboxd since then is not in these charts. "
        "To update, send /start, then the full Letterboxd export ZIP.\n"
        "<b>The RSS feed could not be read this time</b>, so newer entries may be missing. Send /charts later to try again."
    ), text
    # Another source adds its facts and its own note without touching the first one.
    assert h.freshness_message("2026-12-20T09:00:00Z", ["Added since the export: 14"], note="Likes may be older.") == (
        "<b>Saved library</b>\nFull export: <b>20 December 2026</b>. Added since the export: 14.\nLikes may be older."
    )


def test_repeated_uris_and_missing_files():
    db, lib = LocalDb(), ann()
    for part in (lib.diary, lib.watched):
        for row in part.values():
            row["Letterboxd URI"] = "" if row["Name"] == "Delta" else "https://boxd.it/same"
    source = lib.zip(D1, skip=("likes/films.csv", "reviews.csv"))
    send(db, source)
    state = h.read_snapshot(source, NOW).state
    with zipfile.ZipFile(rebuilt(db)) as zf:
        assert {kind: h._items(kind, h._rows(zf, member)) for kind, member in h.FILES.items()} == state
        assert zf.read("reviews.csv").decode().startswith("Date,Name,Year,Letterboxd URI,Rating,Rewatch,Review,")


def test_owners_get_their_own_library_only():
    db, bob = LocalDb(), Library("bob")
    bob.film("x", "Bob Secret", 1999, "2")
    bob.entry("k", "x", "2026-03-01", "2")
    send(db, ann().zip(D1), ANN)
    send(db, bob.zip(D2), BOB)
    seen = []
    db.fail = lambda sql: seen.append(sql)  # returns None: records and lets it run
    with zipfile.ZipFile(rebuilt(db, BOB)) as zf:
        assert [r["Name"] for r in csv.DictReader(io.StringIO(zf.read("watched.csv").decode()))] == ["Bob Secret"]
    assert seen and all("owner_id = ?1" in sql and sql.startswith("SELECT") for sql in seen)
    with zipfile.ZipFile(rebuilt(db, ANN)) as zf:
        assert all(b"Bob Secret" not in zf.read(name) for name in zf.namelist())

    out = TMP / "nobody.zip"
    db.calls = 0
    for env in ({**ENV, "CHAT_ID": EVE}, {"CHAT_ID": ANN}, {**ENV, "CHAT_ID": "-1001"}, dict(ENV)):
        assert h.run("rebuild", env, out, db) == ("skipped", [])
    assert db.calls == 0 and not out.exists()


def test_nothing_partial_is_ever_written():
    out = TMP / "partial.zip"

    def refused(db, status, words):
        got, [text] = h.run("rebuild", OWNER_ENV, out, db)
        assert got == status and words in text and text.startswith(h.LIBRARY_HEADER), (got, text)
        assert not out.exists()

    db = LocalDb()
    refused(db, "failed (nothing saved)", "First send /start, then the full Letterboxd export ZIP")
    send(db, ann().zip(D1))

    # A staged export is invisible.
    db.con.execute(
        "INSERT INTO owner_export_change (owner_id, export_id, kind, item_key, name) VALUES (?, 'zz', 'film', 'k', 'Staged')",
        [ANN],
    )
    with zipfile.ZipFile(rebuilt(db)) as zf:
        assert b"Staged" not in zf.read("watched.csv")

    # /forget lands between reading the export list and reading its rows.
    def forget(sql):
        if "FROM owner_export_change" in sql:
            db.fail = None
            h.forget(db, ANN)

    db.fail = forget
    refused(db, "failed (database: conflict)", "could not be read")

    for reason, words in (("network", "Try again later"), ("limit", "Try again tomorrow"),
                          ("no access", "is not set up"), ("no table", "is not set up")):
        def fail(sql):
            raise h.DbError(reason)

        db.fail = fail
        refused(db, f"failed (database: {reason})", words)
    status, [text] = h.run("rebuild", OWNER_ENV, out)
    assert status == "failed (CLOUDFLARE_API_TOKEN is missing)" and "is not set up" in text and "CLOUDFLARE" not in text


def test_tmdb_errors_keep_titles_out_of_the_log():
    lib = Library("ann")
    for n, title in enumerate(("Secret Title", "Private Movie")):
        lib.film(f"s{n}", title, 2001 + n, "4")
        lib.entry(f"e{n}", f"s{n}", "2026-02-01", "4")
    for mode, words in (("http", "HTTP 404"), ("network", "RuntimeError"), ("value", "ValueError")):
        _, log = charts(lib.zip(D1), FAKE_TMDB=mode)
        assert log.count(f"TMDB lookup failed for one film: {words}\n") == 2, log
        for private in ("Secret", "Private", "query=", "2001"):
            assert private not in log, (mode, private)


def main() -> int:
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
    print("test_letterboxd_library: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

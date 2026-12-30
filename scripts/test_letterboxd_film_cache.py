#!/usr/bin/env python3
"""The TMDB film cache: the real steps of letterboxd.yml around the real chart script.

Synthetic exports, a fake TMDB that logs every request, and a local server that answers like
the D1 HTTP API from SQLite.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import threading
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

import letterboxd_film_cache as c
import letterboxd_history as h
from test_letterboxd_history import D1, TMP, Library
from test_letterboxd_library import FAKE_TMDB, SCRIPTS, as_letterboxd_sorts, big_library, comparable
from test_letterboxd_rss_store import LocalDb

TODAY = date(2026, 12, 30)
FILMS = 59  # in big_library(): 60, and pandas reads the title "NA" as no title
FILM = {
    "tmdb_id": 7, "tmdb_title": "Ünï “7”", "tmdb_release_year": 2001, "genres": ["Drama"], "countries": ["France"],
    "companies": [], "original_language": "fr", "directors": ["Ann D"], "cast": ["Bob"], "cast_top": 5, "deep": True,
}


class Database:
    """D1 over HTTP. broken: None, or a function that returns (status, message) to refuse a statement."""

    def __init__(self, migrate=True):
        self.con = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
        self.con.row_factory = sqlite3.Row
        self.broken = None
        self.sent = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                status, answer = outer.answer(body["sql"], body["params"])
                self.send_response(status)
                self.end_headers()
                self.wfile.write(json.dumps(answer).encode())

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.api = f"http://127.0.0.1:{server.server_port}"
        if migrate:
            h.migrate(LocalView(self.con))

    def answer(self, sql, params):
        self.sent.append(sql)
        refused = self.broken and self.broken(sql)
        if refused:
            return refused[0], {"success": False, "errors": [{"message": refused[1]}]}
        before = self.con.total_changes
        try:
            rows = [dict(r) for r in self.con.execute(sql, {str(n): p for n, p in enumerate(params, 1)})]
        except sqlite3.OperationalError as err:
            return 400, {"success": False, "errors": [{"message": str(err)}]}
        return 200, {"success": True, "result": [{"results": rows, "meta": {"rows_written": self.con.total_changes - before}}]}

    def films(self):
        return {r["film_key"]: (r["data"], r["expires_on"]) for r in self.con.execute("SELECT * FROM tmdb_film_cache")}


class LocalView:
    def __init__(self, con):
        self.con = con

    def query(self, sql, params=()):
        return self.con.execute(sql, params).fetchall()


class Run:
    """One chart run: load, the genre charts, save, sharing one RUNNER_TEMP as on a runner."""

    def __init__(self, db):
        self.dir = TMP / f"run-{len(list(TMP.iterdir()))}"
        (self.dir / "work").mkdir(parents=True)
        self.db = db
        self.log = ""

    def step(self, action):
        """The cache step exactly as in the workflow. Returns True on exit 0."""
        env = {"PATH": os.environ["PATH"], "RUNNER_TEMP": str(self.dir), "CLOUDFLARE_API_TOKEN": "cf-secret",
               "CLOUDFLARE_ACCOUNT_ID": "acc", "LETTERBOXD_D1_DATABASE_ID": "db", "LETTERBOXD_D1_API": self.db.api}
        done = subprocess.run([sys.executable, str(SCRIPTS / "letterboxd_film_cache.py"), action],
                              env=env, text=True, capture_output=True)
        self.log += done.stdout + done.stderr
        self.last = done.stdout.splitlines()
        assert done.stderr == "", done.stderr
        return done.returncode == 0

    def charts(self, zip_path, mode="", **extra):
        """({file: bytes}, [TMDB requests]) of the genre script. It never sees a Cloudflare variable."""
        fake, requests = TMP / "fake_tmdb.py", self.dir / "requests"
        fake.write_text(FAKE_TMDB, encoding="utf-8")
        keep = {k: v for k, v in os.environ.items()
                if not k.startswith(("LETTERBOXD_", "LEBXD", "CHAT_ID", "CLOUDFLARE", "GITHUB", "RUNNER"))}
        requests.write_text("")
        done = subprocess.run(
            [sys.executable, str(fake), str(SCRIPTS / "letterboxd_genre_charts.py"), str(zip_path)],
            cwd=self.dir / "work", text=True, capture_output=True,
            env={**keep, "MPLBACKEND": "Agg", "PYTHONHASHSEED": "0", "SCRIPTS": str(SCRIPTS), "TMDB_BEARER_TOKEN": "fake",
                 "FAKE_TMDB": mode, "FAKE_TMDB_LOG": str(requests), "RUNNER_TEMP": str(self.dir), **extra},
        )
        self.log += done.stdout
        self.code = done.returncode
        self.summary = next((line for line in done.stdout.splitlines() if "TMDB cache:" in line), "")
        assert done.returncode == 0 or mode == "crash", done.stderr
        return {p.name: p.read_bytes() for p in (self.dir / "work").iterdir()}, requests.read_text().splitlines()

    def all(self, zip_path, mode="", **extra):
        assert self.step("load")
        out = self.charts(zip_path, mode, **extra)
        assert self.step("save")
        return out


def small(*titles):
    lib = Library("ann")
    for n, title in enumerate(titles):
        lib.film(f"s{n}", title, 2001 + n, "4")
        lib.entry(f"e{n}", f"s{n}", "2026-02-01", "4")
    return lib


def same_files(want, got):
    assert want.keys() == got.keys()
    for name in want:
        if name == "tmdb_genre_cache.json":  # the script's own file, never sent: the order of its keys may differ
            assert json.loads(want[name]) == json.loads(got[name])
        else:
            assert comparable(name, want[name]) == comparable(name, got[name]), name


def test_a_warm_run_asks_nothing_and_draws_the_same():
    db, zip_path = Database(), as_letterboxd_sorts(big_library()).zip(D1)
    customized = {
        "LETTERBOXD_TOP_N": "5", "LETTERBOXD_MIN_RATED": "2", "LETTERBOXD_INCLUDE_DRAMA": "false",
        "LETTERBOXD_SEARCH_KEYWORDS": json.dumps(["Actor 1", "1984", "france"]),
    }
    # Without any cache, as before this feature existed.
    plain, asked = Run(db).charts(zip_path)
    plain_custom, _ = Run(db).charts(zip_path, **customized)
    assert len([n for n in plain if n.endswith(".png")]) >= 15

    first = Run(db)
    cold, cold_asked = first.all(zip_path)
    assert cold_asked == asked and len(asked) > 100
    stored = db.films()
    missing = [key for key, (data, _) in stored.items() if data is None]
    assert len(stored) == FILMS and missing, len(stored)
    assert len(asked) == 2 * FILMS - len(missing)  # a search each, and details for those found
    assert first.summary == f"TMDB cache: 0 of {FILMS} films from the cache, {FILMS} fetched, 0 failed. TMDB requests: {len(asked)}"

    db.sent.clear()
    second = Run(db)
    warm, warm_asked = second.all(zip_path)
    assert warm_asked == []
    assert second.summary == f"TMDB cache: {FILMS} of {FILMS} films from the cache, 0 fetched, 0 failed. TMDB requests: 0"
    assert db.films() == stored and not any(sql.startswith("INSERT") for sql in db.sent)
    warm_custom, warm_asked = Run(db).all(zip_path, **customized)
    # Another person's library with the same films: nothing about the first one is needed.
    assert warm_asked == []

    same_files(plain, cold)
    same_files(plain, warm)
    same_files(plain_custom, warm_custom)

    # One new film costs its own two requests.
    lib = big_library()
    lib.film("new", "Latest", 2026, "5")
    _, asked = Run(db).all(as_letterboxd_sorts(lib).zip(D1))
    assert [line.split("/")[2] for line in asked] == ["search", "movie"] and asked[0].endswith(" Latest")
    assert len(db.films()) == FILMS + 1

    for log in (first.log, second.log):
        for private in ("Film 0", "1984", "ann", "Actor", "|||", "cf-secret", "acc"):
            assert private not in log, private


def test_the_table_says_nothing_about_people():
    db = Database()
    Run(db).all(small("One", "Two").zip(D1))
    assert [r["name"] for r in db.con.execute("PRAGMA table_info(tmdb_film_cache)")] == ["film_key", "data", "expires_on"]
    assert set(db.films()) == {"One|||2001", "Two|||2002"}
    for data, expires_on in db.films().values():
        assert data is None or json.loads(data).keys() == FILM.keys()
        assert date.fromisoformat(expires_on)  # a day, not a moment
    others = [r[0] for r in db.con.execute("SELECT name FROM sqlite_master WHERE type = 'table'") if r[0] != "tmdb_film_cache"]
    assert others and all(db.con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] == 0 for t in others)


def test_failures_are_not_stored_as_not_found():
    zip_path = as_letterboxd_sorts(big_library()).zip(D1)
    db = Database()
    run = Run(db)
    run.all(zip_path, "some")
    stored = db.films()
    assert FILMS / 2 < len(stored) < FILMS and f"{FILMS - len(stored)} failed" in run.summary, run.summary
    truth = Database()
    want, _ = Run(truth).all(zip_path)
    assert all(truth.films()[key] == value for key, value in stored.items())
    # The next run asks only for the films that failed, and then the charts are complete.
    again = Run(db)
    got, asked = again.all(zip_path)
    searches = [line for line in asked if "/search/" in line]
    assert len(searches) == FILMS - len(stored) and db.films() == truth.films()
    same_files(want, got)
    # Local runs keep a JSON file. It does not remember failures either.
    for mode in ("some", "network", "http", "value", "odd answer", "no credits"):
        alone = Database()
        files, _ = Run(alone).all(small("One", "Two", "Three").zip(D1), mode)
        kept = json.loads(files["tmdb_genre_cache.json"])
        if mode == "no credits":  # drawn with what there is, asked for again next time
            assert [film["deep"] for film in kept.values() if film["tmdb_id"]] == [False] * len(kept), kept
        elif mode != "some":
            assert kept == {}, (mode, kept)
        if mode != "some":
            assert alone.films() == {}, mode


def test_films_are_saved_when_the_charts_fail():
    db, zip_path = Database(), as_letterboxd_sorts(big_library()).zip(D1)
    run = Run(db)
    assert run.step("load")
    run.charts(zip_path, "crash")
    assert run.code != 0 and run.step("save") and len(db.films()) == FILMS
    assert run.summary.startswith(f"TMDB cache: 0 of {FILMS}") and "Secret" not in run.log
    assert Run(db).all(zip_path)[1] == []

    # The chart step dies in the middle of a line, and other damage of that file.
    db, run = Database(), Run(db)
    run.db = db
    folder = run.dir / "letterboxd-films"
    folder.mkdir()
    good = json.dumps(["Good|||2001", FILM])
    bad = ["{", "7", "[]", '["x|||1"]', '["no year", null]', '[7, null]', '["a\\u0000|||1", null]', '["\\ud800|||1", null]',
           json.dumps(["k" * 600 + "|||1", None]), json.dumps(["Extra|||2001", {**FILM, "genres": "Drama"}]),
           json.dumps(["Id|||2001", {**FILM, "tmdb_id": "7"}]), json.dumps(["Old|||2001", {**FILM, "cast_top": 3}]),
           json.dumps(["Long|||2001", {**FILM, "cast": ["x" * 200_000]}])]
    owned = json.dumps(["Owned|||2001", {**FILM, "owner_id": "1001", "watched_on": "2026-01-01"}])
    (folder / "new.jsonl").write_text("\n".join([*bad, good, owned, good[:-9]]))
    assert run.step("save") and set(db.films()) == {"Good|||2001", "Owned|||2001"}
    assert all(json.loads(data) == FILM for data, _ in db.films().values())


def test_charts_do_not_need_the_database():
    zip_path = as_letterboxd_sorts(big_library()).zip(D1)
    want, asked = Run(Database()).charts(zip_path)

    # Before migrate.
    run = Run(Database(migrate=False))
    got, got_asked = run.all(zip_path)
    assert got_asked == asked
    same_files(want, got)
    assert "film cache: not set up, run Library history with the action migrate" in run.log

    # Refused, out of quota, or gone. The step fails, and continue-on-error lets the job go on.
    for answer, words in (((403, "secret detail"), "no access"), ((400, "exceeded the daily limit"), "limit")):
        db = Database()
        db.broken = lambda sql: answer
        run = Run(db)
        assert not run.step("load")
        assert run.last[-1] == f"film cache: failed (database: {words})"
        assert run.charts(small("One").zip(D1))[1] and not run.step("save")
        assert "secret detail" not in run.log
    env = {"RUNNER_TEMP": str(run.dir)}
    log = io.StringIO()
    with contextlib.redirect_stdout(log):
        assert c.run("load", env) is False
    assert log.getvalue() == "film cache: failed (CLOUDFLARE_API_TOKEN is missing)\n"

    # The load step wrote nothing, or was cut off.
    for text in (None, '{"One|||2001": nu', "[]"):
        run = Run(Database())
        if text is not None:
            (run.dir / "letterboxd-films").mkdir()
            (run.dir / "letterboxd-films" / "saved.json").write_text(text)
        assert len(run.charts(small("One").zip(D1))[1]) == 2


def test_expiry():
    assert c.expiry(FILM, TODAY) == (TODAY + timedelta(days=170)).isoformat()
    # 7 more days in D1 Time Travel still end within the shortest 6 months.
    assert c.FILM_DAYS + 7 < min((date(y, m + 6, 1) - date(y, m, 1)).days for y in (2026, 2028) for m in range(1, 7)) + 1
    for film in (None, *({**FILM, field: []} for field in ("genres", "countries", "directors"))):
        assert c.expiry(film, TODAY) == (TODAY + timedelta(days=14)).isoformat()
    assert c.expiry({**FILM, "cast": [], "companies": []}, TODAY) == c.expiry(FILM, TODAY)

    db = LocalDb()
    c.write_films(db, {"Found|||2001": FILM, "Gone|||2001": None}, TODAY)
    load = lambda day: {r["film_key"] for rows in c._pages(db, day) for r in rows}  # noqa: E731
    assert load(TODAY + timedelta(days=13)) == {"Found|||2001", "Gone|||2001"}
    assert load(TODAY + timedelta(days=14)) == load(TODAY + timedelta(days=169)) == {"Found|||2001"}
    assert load(TODAY + timedelta(days=170)) == set()  # unused even if nothing deleted it yet
    c.purge(db, TODAY + timedelta(days=14))
    assert [tuple(r) for r in db.con.execute("SELECT film_key FROM tmdb_film_cache")] == [("Found|||2001",)]
    c.purge(db, TODAY + timedelta(days=170))
    assert db.con.execute("SELECT COUNT(*) FROM tmdb_film_cache").fetchone()[0] == 0

    # Through the steps: an expired film and an incomplete one are fetched again, the rest is not touched.
    server, zip_path = Database(), small("One", "Two", "Three", "Four").zip(D1)
    Run(server).all(zip_path)
    fresh, today = server.films(), datetime.now(timezone.utc).date().isoformat()
    found = [key for key, (data, _) in fresh.items() if data]
    server.con.execute("UPDATE tmdb_film_cache SET expires_on = ? WHERE film_key = ?", (today, found[0]))
    server.con.execute("UPDATE tmdb_film_cache SET data = '{\"tmdb_id\": 1}' WHERE film_key = ?", (found[1],))
    server.con.execute("INSERT INTO tmdb_film_cache VALUES ('Nobody asks|||1999', NULL, ?)", (today,))
    run = Run(server)
    _, asked = run.all(zip_path)
    assert len(asked) == 4 and f"{len(fresh) - 2} of {len(fresh)} films from the cache, 2 fetched" in run.summary
    assert server.films() == fresh and "film cache: expired films removed, 3 rows written in total" in run.log

    server.con.execute("UPDATE tmdb_film_cache SET expires_on = ?", (today,))
    assert Run(server).step("save") and server.films() == {}


def test_big_tables_and_repeated_requests():
    db = LocalDb()
    films = {f"Film {n} “ü” %|||{1950 + n % 70}": {**FILM, "tmdb_id": n} if n % 10 else None for n in range(4500)}
    c.write_films(db, films, TODAY)
    inserts = len(db.sent)
    c.write_films(db, films, TODAY)  # the same request again after a lost response
    assert db.con.execute("SELECT COUNT(*) FROM tmdb_film_cache").fetchone()[0] == 4500
    db.sent.clear()
    folder = TMP / "big" / "letterboxd-films"
    folder.parent.mkdir()
    with contextlib.redirect_stdout(io.StringIO()):
        c._load(db, folder, TODAY)
    assert c.saved_films({"RUNNER_TEMP": str(folder.parent)}) == films and len(db.sent) == 3 and inserts < 20

    # The database fails after the first page: those films are still used.
    def fail(sql):
        if len(db.sent) > 1:
            raise h.DbError("network")

    db.sent.clear()
    db.hook = fail
    log = io.StringIO()
    with contextlib.redirect_stdout(log):
        assert c.run("load", {"RUNNER_TEMP": str(folder.parent)}, db, TODAY) is False
    assert len(c.saved_films({"RUNNER_TEMP": str(folder.parent)})) == c.READ_ROWS
    assert log.getvalue().splitlines()[-1] == "film cache: failed (database: network)"


def test_the_migration_leaves_other_tables_alone():
    """The live database already has film tables from an earlier setup. Their columns are not in this repository."""
    db = LocalDb(migrate=False)
    old = ("film", "film_alias", "film_genre", "film_country", "film_company", "film_person", "watch", "rating")
    for table in old:
        db.con.execute(f'CREATE TABLE "{table}" (something TEXT)')
        db.con.execute(f"INSERT INTO \"{table}\" VALUES ('kept')")
    h.migrate(db)
    c.write_films(db, {"One|||2001": FILM}, TODAY)
    h.migrate(db)
    assert db.con.execute("SELECT COUNT(*) FROM tmdb_film_cache").fetchone()[0] == 1
    for table in old:
        assert [tuple(r) for r in db.con.execute(f'SELECT * FROM "{table}"')] == [("kept",)]


def main() -> int:
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
    print("test_letterboxd_film_cache: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

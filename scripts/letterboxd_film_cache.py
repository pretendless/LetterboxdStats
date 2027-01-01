#!/usr/bin/env python3
"""Films already fetched from TMDB, kept in Cloudflare D1 so that no run asks for them again.

    load   before the chart step: writes the usable films to a file
    save   after it, even when it failed: stores what that step fetched, deletes expired films

Both get the Cloudflare token. The chart step reads ZIPs from any user, and the token can also
deploy the worker, so that step gets files in a folder under RUNNER_TEMP instead. Never make
them an artifact. load takes the whole table rather than the films of one ZIP: that way no step with
the token opens a user's ZIP.

Nothing here may stop the charts. Without the table or the database every film comes from
TMDB, as before.

Storage: see db/migrations/0003_tmdb_film_cache.sql. The run logs are public: print fixed
words and counts only.
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import letterboxd_history as history

# TMDB API Terms of Use, 1.C: you must not "Cache, for longer than 6 months, any information
# obtained through or from TMDB or the TMDB APIs" (https://www.themoviedb.org/api-terms-of-use).
# The shortest 6 months are 181 days, and D1 can restore deleted rows for 7 more.
FILM_DAYS = 170
# TMDB may add a film, or the genres, countries or director it lacks today.
RETRY_DAYS = 14

CAST_TOP_BILLED = max(1, int(os.getenv("LETTERBOXD_CAST_TOP", "5") or "5"))
NAME_LISTS = ("genres", "countries", "companies", "directors", "cast")

READ_ROWS = 2000
MAX_SAVED = 10_000  # per run, a tenth of the rows D1 lets a Free account write in a day
MAX_KEY_CHARS = 500
MAX_FILM_CHARS = 100_000
DEADLINE_S = 60


def stored_form(film) -> dict | None:
    """The fields the charts use, or None when one was not fetched, so the film is asked for again."""
    if not isinstance(film, dict) or film.get("cast_top") != CAST_TOP_BILLED:
        return None
    lists = {field: film.get(field) for field in NAME_LISTS}
    if not all(isinstance(names, list) and all(isinstance(n, str) for n in names) for names in lists.values()):
        return None
    year, texts = film.get("tmdb_release_year"), {f: film.get(f) for f in ("tmdb_title", "original_language")}
    if type(film.get("tmdb_id")) is not int or not (year is None or type(year) is int):
        return None
    if not all(isinstance(text, str) for text in texts.values()):
        return None
    return {
        "tmdb_id": film["tmdb_id"], "tmdb_release_year": year, **texts, **lists,
        "deep": True, "cast_top": CAST_TOP_BILLED,
    }


def expiry(film: dict | None, today: date) -> str:
    settled = film and film["genres"] and film["countries"] and film["directors"]
    return (today + timedelta(days=FILM_DAYS if settled else RETRY_DAYS)).isoformat()


# --- files between the steps ------------------------------------------------


def _folder(env) -> Path | None:
    root = str(env.get("RUNNER_TEMP") or "").strip()
    return Path(root) / "letterboxd-films" if root else None


def saved_films(env) -> dict[str, dict | None]:
    """What load wrote: film key → film, or None when TMDB does not have it. Empty without a file."""
    folder = _folder(env)
    try:
        films = json.loads((folder / "saved.json").read_text(encoding="utf-8")) if folder else {}
    except (OSError, ValueError):
        return {}
    return films if isinstance(films, dict) else {}


def keep_new(env, key: str, film: dict | None) -> None:
    """Note one film just fetched, for save. One line each, so a killed chart step loses none."""
    folder = _folder(env)
    if folder is None:
        return
    try:
        folder.mkdir(exist_ok=True)
        with open(folder / "new.jsonl", "a", encoding="utf-8") as out:
            out.write(json.dumps([key, film]) + "\n")
    except OSError:
        pass  # The charts matter more. The next run asks for this film again.


def _new_films(path: Path) -> dict[str, dict | None]:
    """The noted films. This file comes from the step that reads users' ZIPs, so check every line."""
    films: dict[str, dict | None] = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        return films
    for line in lines:
        try:
            key, film = json.loads(line)
            key.encode("utf-8")
        except (ValueError, TypeError, AttributeError):  # e.g. a last line cut short
            continue
        if "|||" not in key or "\x00" in key or len(key) > MAX_KEY_CHARS or len(line) > MAX_FILM_CHARS:
            continue
        known = stored_form(film)
        if known or film is None:
            films[key] = known
        if len(films) >= MAX_SAVED:
            break
    return films


# --- database ---------------------------------------------------------------


def _pages(db, today: date):
    cursor = ""
    while True:
        rows = db.query(
            "SELECT film_key, data FROM tmdb_film_cache WHERE film_key > ?1 AND expires_on > ?2 "
            f"ORDER BY film_key LIMIT {READ_ROWS}",
            [cursor, today.isoformat()],
        )
        yield rows
        if len(rows) < READ_ROWS:
            return
        cursor = rows[-1]["film_key"]


def _stored(data: str) -> dict | None:
    try:
        return stored_form(json.loads(data))
    except ValueError:
        return None


def write_films(db, films: dict[str, dict | None], today: date) -> None:
    rows = [[key, json.dumps(film) if film else None, expiry(film, today)] for key, film in films.items()]
    for chunk in history._chunks(rows):
        db.query(
            "INSERT INTO tmdb_film_cache (film_key, data, expires_on) "
            "SELECT value->>0, value->>1, value->>2 FROM json_each(?1) WHERE true "
            "ON CONFLICT (film_key) DO UPDATE SET data = excluded.data, expires_on = excluded.expires_on",
            [chunk],
        )


def purge(db, today: date) -> None:
    db.query("DELETE FROM tmdb_film_cache WHERE expires_on <= ?1", [today.isoformat()])


# --- steps ------------------------------------------------------------------


def _say(words: str) -> None:
    print(f"film cache: {words}")


def _load(db, folder: Path, today: date) -> None:
    films: dict[str, dict | None] = {}
    incomplete = 0
    try:
        for rows in _pages(db, today):
            for row in rows:
                film = _stored(row["data"]) if row["data"] is not None else None
                if row["data"] is not None and film is None:
                    incomplete += 1
                else:
                    films[row["film_key"]] = film
    finally:  # Pages read before a failure are still good.
        folder.mkdir(exist_ok=True)
        (folder / "saved.json").write_text(json.dumps(films), encoding="utf-8")
        missing = sum(1 for film in films.values() if film is None)
        _say(f"loaded {len(films) - missing} films and {missing} not found on TMDB, {incomplete} incomplete")


def _save(db, folder: Path, today: date) -> None:
    films = _new_films(folder / "new.jsonl")
    if films:
        write_films(db, films, today)
    missing = sum(1 for film in films.values() if film is None)
    _say(f"saved {len(films) - missing} films and {missing} not found on TMDB")
    purge(db, today)
    _say(f"expired films removed, {db.rows_written} rows written in total")


def run(action: str, env, db=None, today: date | None = None) -> bool:
    today = today or datetime.now(timezone.utc).date()
    history.report_app_progress("cache" if action == "load" else "save", 0, 1, env)
    try:
        if db is None:
            db = history.D1.from_env(env)
            db.deadline = time.monotonic() + DEADLINE_S
        {"load": _load, "save": _save}[action](db, _folder(env), today)
        return True
    except history.NotConfigured as err:
        _say(f"failed ({err.args[0]} is missing)")
    except history.DbError as err:
        if err.reason == "no table":
            _say("not set up, run Library history with the action migrate")
            return True
        _say(f"failed (database: {err.reason})")
    return False


def main(argv: list[str]) -> int:
    try:
        return 0 if run(argv[1], os.environ) else 1
    except Exception as err:  # noqa: BLE001 - a traceback could print film titles
        _say(f"failed ({type(err).__name__})")
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

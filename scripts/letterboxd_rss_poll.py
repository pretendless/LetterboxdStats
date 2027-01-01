#!/usr/bin/env python3
"""The RSS check before the charts of /charts, as three steps of letterboxd.yml.

    targets  reads from D1 whose feed to read              Cloudflare token
    fetch    one request for the feed, then parses it      no secrets at all
    save     stores the result                             Cloudflare token

They are separate because the token can also deploy the worker, and only fetch handles
data from outside. They pass files in a folder under RUNNER_TEMP, never an artifact.
freshness() then tells the owner how it went, in the message before the charts.

The feed is read only when the owner sends /charts or /test, or when a Mini App user taps
STATS. The bot reads only that account's own public feed, says who it is, and asks once.
A refusal ends the checks until that account sends a new full export. Do not add a
schedule, a retry, a proxy, a browser User-Agent or anything else that gets around a
refusal. /test applies a successful read to this run's charts and does not store it.

The run logs are public: print fixed words and HTTP codes only.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import shutil
import sys
import time
from collections import namedtuple
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import letterboxd_history as history
import letterboxd_rss_store as store
from letterboxd_rss import MAX_FEED_BYTES, Entry, FeedError, apply_feed, export_moment, parse_feed

USER_AGENT = "LetterboxdStats/1.0 (+https://github.com/pretendless/LetterboxdStats)"
FEED_HOST = "letterboxd.com"
TIMEOUT_S = 30
DEADLINE_S = 60  # for one feed, with its redirect

# Outcomes of reading one feed, besides store.REFUSED, store.MISSING and store.LIMITED.
READ, FAILED = "read", "failed"
# code: for the public log. fresh: when the answer was made. retry_at: only after HTTP 429.
Answer = namedtuple("Answer", "outcome code fresh entries retry_at", defaults=(None, [], None))

STOP_REASONS = {
    store.REFUSED: "Letterboxd refused the request for your RSS feed, so the bot no longer reads it. A new ZIP turns it on again.",
    store.MISSING: (
        "Letterboxd has no RSS feed for the username in your last export, so the bot no longer looks for it. "
        "A new ZIP turns it on again. If you changed your username, send /forget yes before the ZIP: "
        "the saved library belongs to the old one."
    ),
}


def _moment(when: datetime) -> str:
    [day] = history._export_dates(when.isoformat())
    return f"{day}, {when:%H:%M} UTC"


def rss_only(saved: store.Saved | None) -> set[str]:
    """Feed entries that are not in the export."""
    if saved is None:
        return set()
    return {id_ for id_, row in saved.sync.rows.items() if not row.zip_key}


def freshness(
    saved: store.Saved, was_read: bool, now: datetime | None = None, *, since_export: bool = False, added: int = 0
) -> str:
    """The message before the charts. was_read: the check of this run worked.

    /test: since_export, and N is every feed entry that is not in the ZIP.
    /charts: N is only what this check added since the previous one.
    """
    now = now or datetime.now(timezone.utc)
    sync, lines, exported = saved.sync, [], export_moment(saved.exported_at)
    facts = ("Last successful RSS check: <b>none since this export</b>",)
    note = history.STALE_SINCE_EXPORT
    if sync.checked_at and sync.checked_at > exported:
        if since_export:
            n, label = len(rss_only(saved)), "Added since the export"
        else:
            n, label = added, "Added since the check"
        facts = (
            f"Last successful RSS check: <b>{_moment(sync.checked_at)}</b>",
            f"{label}: <b>{n}</b>",
        )
        note = (
            "Ratings, likes and films marked watched without a diary entry may be older. "
            f"To refresh them, {history.SEND_ZIP}."
        )
    if saved.stopped:
        lines.append(f"<b>RSS is off.</b> {STOP_REASONS[saved.stopped]}")
    elif not was_read:
        again = "Send /charts later to try again."
        if saved.retry_at and saved.retry_at > now:
            again = f"Letterboxd asked the bot to wait: send /charts after {_moment(saved.retry_at)}."
        lines.append(f"<b>The RSS feed could not be read this time</b>, so newer entries may be missing. {again}")
    if sync.gap_until:
        lines.append(
            "<b>Some diary entries may be missing.</b> The RSS feed shows only about 10 of the newest, and you may have "
            "added more than that before the bot read it. Only a new ZIP can add the rest."
        )
    return "\n".join([history.freshness_message(saved.exported_at, facts, note=note), *lines])


# --- targets ----------------------------------------------------------------


def chosen_owner(env) -> str | None:
    """Whose saved library this check belongs to. None for everyone else.

    Owners: /charts and /test. Mini App STATS: any signed-in user, keyed by that Telegram id.
    """
    event = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    inputs = event.get("inputs") or {}
    chat_id = str(inputs.get("chat_id") or "").strip()
    source = str(inputs.get("source") or "").strip()
    if chat_id in history.owner_ids(env.get("LETTERBOXD_OWNER_IDS")):
        return chat_id
    if (
        str(env.get("LETTERBOXD_APP") or "").strip() == "true"
        and source in ("library", "test")
        and history.is_owner_id(chat_id)
    ):
        return chat_id
    return None


def find_target(db, owner: str, now: datetime | None = None) -> dict | None:
    """{owner, account}, or None when there is no feed to read now."""
    feed = store.feed_account(db, owner)
    if feed is None:
        _say("no export saved")
    elif feed.stopped:
        _say(store.STOPPED_BEFORE)
    elif feed.retry_at and (now or datetime.now(timezone.utc)) < feed.retry_at:
        _say(store.WAITING)
    else:
        return {"owner": owner, "account": feed.account}
    return None


# --- fetch ------------------------------------------------------------------


def connect() -> http.client.HTTPConnection:
    """http.client never repeats a request and never follows a redirect."""
    return http.client.HTTPSConnection(FEED_HOST, timeout=TIMEOUT_S)


def redirect_path(path: str, location: str | None) -> str | None:
    """Where a redirect of this path goes, when that is https on letterboxd.com."""
    try:
        url = urlsplit(urljoin(f"https://{FEED_HOST}{path}", location or ""))
    except ValueError:
        return None
    target = (url.path or "/") + (f"?{url.query}" if url.query else "")
    if not location or url.scheme != "https" or url.netloc.lower() not in (FEED_HOST, f"{FEED_HOST}:443"):
        return None
    return target if re.fullmatch(r"/[!-~]*", target) else None


def retry_after(value: str | None, now: datetime) -> datetime | None:
    """The time in a Retry-After header, in seconds or as a date. None when it asks for no wait."""
    value = (value or "").strip()
    try:
        if re.fullmatch(r"[0-9]+", value):
            when = now + timedelta(seconds=min(int(value), 10**8))
        else:
            when = parsedate_to_datetime(value)
            when = when.replace(tzinfo=when.tzinfo or timezone.utc).astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError):
        return None
    return when if when > now else None


def fetch_feed(account: str) -> Answer:
    """One request, and one more when the site moved the feed to another of its own addresses."""
    if not re.fullmatch(r"[a-z0-9_-]{1,40}", account):
        return Answer(store.MISSING, "username")
    deadline = time.monotonic() + DEADLINE_S
    path = f"/{account}/rss/"
    for moved in (False, True):
        started = datetime.now(timezone.utc).replace(microsecond=0)
        connection = connect()
        try:
            headers = {"User-Agent": USER_AGENT, "Accept": "application/rss+xml"}
            connection.request("GET", path, headers=headers)
            response = connection.getresponse()
            code = f"http {response.status}"
            if response.getheader("cf-mitigated"):
                return Answer(store.REFUSED, "challenge")
            if response.status in (404, 410):
                return Answer(store.MISSING, code)
            if response.status == 429:
                return Answer(store.LIMITED, code, retry_at=retry_after(response.getheader("retry-after"), started))
            if 400 <= response.status < 500 and response.status != 408:
                return Answer(store.REFUSED, code)
            if response.status in (301, 302, 303, 307, 308) and not moved:
                path = redirect_path(path, response.getheader("location"))
                if path is None:
                    return Answer(FAILED, code)
                continue
            if response.status != 200:
                return Answer(FAILED, code)
            data = b""
            while len(data) <= MAX_FEED_BYTES and (chunk := response.read1(65536)):
                data += chunk
                if time.monotonic() > deadline:
                    return Answer(FAILED, "timeout")
            # A cache says how old its copy is. Entries logged since then are not in it.
            age = response.getheader("age") or ""
            fresh = started - timedelta(seconds=int(age)) if re.fullmatch(r"[0-9]{1,8}", age) else started
            # The address no longer proves whose feed it is after a redirect. Its links do.
            return Answer(READ, "ok", fresh, parse_feed(data, account if moved else None))
        except FeedError as err:
            return Answer(FAILED, err.code)
        except TimeoutError:
            return Answer(FAILED, "timeout")
        except (OSError, http.client.HTTPException):
            return Answer(FAILED, "network")
        finally:
            connection.close()
    raise AssertionError("unreachable")


def fetch_result(target: dict) -> dict:
    """The answer in a form that fits in a file."""
    answer = fetch_feed(target["account"])
    _say(f"{answer.outcome} ({answer.code})")
    return {
        **target, "outcome": answer.outcome,
        "fresh": answer.fresh.isoformat() if answer.fresh else None,
        "retry_at": answer.retry_at.isoformat() if answer.retry_at else None,
        "entries": [entry._replace(published=entry.published.isoformat()) for entry in answer.entries],
    }


# --- save -------------------------------------------------------------------


def _entry(values: list) -> Entry:
    entry = Entry(*values)
    return entry._replace(published=datetime.fromisoformat(entry.published))


def save(db, result: dict) -> bool:
    """Store it. Whether the feed was read and is in the library now."""
    owner, account, outcome = result["owner"], result["account"], result["outcome"]
    if outcome == READ:
        entries = [_entry(values) for values in result["entries"]]
        saved = store.record_check(db, owner, account, entries, datetime.fromisoformat(result["fresh"]))
    elif outcome in (store.REFUSED, store.MISSING):
        saved = store.record_stop(db, owner, account, outcome)
    elif result["retry_at"]:
        saved = store.record_wait(db, owner, account, datetime.fromisoformat(result["retry_at"]))
    else:
        return False
    _say(saved.result if saved else "nothing to add to")
    return bool(saved) and saved.result in (store.SAVED, store.NEW_GAP, store.OLDER)


def added_since_check(env) -> int:
    """What the last /charts save of this run wrote. 0 when this check added nothing."""
    if not env.get("RUNNER_TEMP"):
        return 0
    path = _folder(env) / "added"
    if not path.is_file():
        return 0
    try:
        return max(0, int(path.read_text(encoding="utf-8")))
    except ValueError:
        return 0


# --- steps ------------------------------------------------------------------


def _say(words: str) -> None:
    print(f"feed check: {words}")


def _folder(env) -> Path:
    return Path(env["RUNNER_TEMP"]) / "letterboxd-feed"


def was_read(env) -> bool:
    """For the rebuild step of the same job."""
    return bool(env.get("RUNNER_TEMP")) and (_folder(env) / "read").exists()


def apply_unsaved(env, saved: store.Saved) -> tuple[store.Saved, bool]:
    """/test: put this run's fetch on the library in memory. D1 stays as the last /charts left it."""
    folder = _folder(env)
    result_file = folder / "result.json"
    if not env.get("RUNNER_TEMP") or not result_file.is_file():
        return saved, was_read(env)
    try:
        result = json.loads(result_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        shutil.rmtree(folder, ignore_errors=True)
        return saved, False
    shutil.rmtree(folder, ignore_errors=True)
    owner = str(env.get("CHAT_ID") or "").strip()
    if str(result.get("owner") or "") != owner or result.get("account") != saved.account:
        return saved, False
    if result.get("outcome") != READ or not result.get("fresh"):
        return saved, False
    entries = [_entry(values) for values in result.get("entries") or []]
    if not entries:
        return saved, False
    now = datetime.fromisoformat(result["fresh"]).replace(microsecond=0)
    if saved.sync.checked_at and now <= saved.sync.checked_at:
        folder.mkdir(exist_ok=True)
        (folder / "read").touch()
        return saved, True
    sync = apply_feed(saved.sync, entries, saved.library, saved.exported_at, now)
    folder.mkdir(exist_ok=True)
    (folder / "read").touch()
    return saved._replace(sync=sync), True


def run(action: str, env, db=None) -> None:
    folder = _folder(env)
    target_file, result_file = folder / "target.json", folder / "result.json"
    if action == "targets":
        history.report_app_progress("feed", 0, 1, env)
        owner = chosen_owner(env)
        target = find_target(db or history.D1.from_env(env), owner) if owner else None
        if target:
            folder.mkdir(exist_ok=True)
            target_file.write_text(json.dumps(target), encoding="utf-8")
            with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
                out.write("ready=true\n")
    elif action == "fetch":
        result = fetch_result(json.loads(target_file.read_text(encoding="utf-8")))
        result_file.write_text(json.dumps(result), encoding="utf-8")
    elif action == "save":
        result = json.loads(result_file.read_text(encoding="utf-8"))
        db = db or history.D1.from_env(env)
        before = store.load(db, result["owner"]) if result.get("outcome") == READ else None
        shutil.rmtree(folder)  # The chart step needs none of this.
        if result["owner"] == chosen_owner(env) and save(db, result):
            folder.mkdir()
            (folder / "read").touch()
            after = store.load(db, result["owner"])
            (folder / "added").write_text(str(len(rss_only(after) - rss_only(before))), encoding="utf-8")
    else:
        raise ValueError("action")


def main(argv: list[str]) -> int:
    try:
        run(argv[1], os.environ)
        return 0
    except history.NotConfigured as err:
        _say(f"failed ({err.args[0]} is missing)")
    except history.DbError as err:
        if err.reason == "no table":  # A migration has not run. There is nowhere to save a feed.
            _say("not set up")
            return 0
        _say(f"failed (database: {err.reason})")
    except Exception as err:  # noqa: BLE001 - a traceback could print library data
        _say(f"failed ({type(err).__name__})")
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

#!/usr/bin/env python3
"""One check of the owners' RSS feeds, as three workflow steps.

    targets  reads from D1 whose feed to read              Cloudflare token
    fetch    one request per feed, then parses it          no secrets at all
    save     stores the result, writes the chat messages   Cloudflare token

They are separate because the token can also deploy the worker, and only fetch handles
data from outside. They pass files in a folder under RUNNER_TEMP, never an artifact.
letterboxd-feed.yml checks every owner. letterboxd.yml checks one before /charts.
letterboxd_rss_poll.mjs runs save and sends the messages.

The bot reads only the owner's own public feed, says who it is, and asks once. A refusal
ends the checks until that owner sends a new full export. HTTP 429 ends them only after
three scheduled checks in a row, because runners share addresses. Do not add a retry, a proxy, a
browser User-Agent or anything else that gets around a refusal.

The run logs are public: print fixed words and HTTP codes only.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import sys
import time
from collections import namedtuple
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import letterboxd_history as history
import letterboxd_rss_store as store
from letterboxd_rss import MAX_FEED_BYTES, Entry, FeedError, export_moment, parse_feed

USER_AGENT = "LetterboxdStats/1.0 (+https://github.com/pretendless/LetterboxdStats)"
FEED_HOST = "letterboxd.com"
TIMEOUT_S = 30
DEADLINE_S = 60  # for one feed, with its redirect
POLL_EVERY = timedelta(hours=6)  # the Cron Trigger in worker/wrangler.toml
STALE_AFTER = timedelta(days=1)

# Outcomes of reading one feed, besides store.REFUSED, store.MISSING and store.LIMITED.
READ, FAILED = "read", "failed"
# code: for the public log. fresh: when the answer was made. retry_at: only after HTTP 429.
Answer = namedtuple("Answer", "outcome code fresh entries retry_at", defaults=(None, [], None))

GAP_MESSAGE = (
    "<b>Possible gap in your library</b>\n"
    "Some diary entries may be missing. The Letterboxd RSS feed shows only the newest ones, and older ones may "
    "have left it before the bot could read them. Everything it shows now is saved.\n"
    f"To fill the gap, {history.SEND_ZIP}."
)
STOP_MESSAGES = {
    store.REFUSED: (
        "<b>RSS checks stopped</b>\n"
        "Letterboxd refused the request for your RSS feed, so the bot no longer reads it. "
        "/charts still works with what is saved.\n"
        f"To update the library and start the checks again, {history.SEND_ZIP}."
    ),
    store.MISSING: (
        "<b>RSS checks stopped</b>\n"
        "Letterboxd has no RSS feed for the username in your last export, so the bot no longer looks for it. "
        "/charts still works with what is saved.\n"
        f"To start the checks again, {history.SEND_ZIP}. "
        "If you changed your username, send /forget yes before that: the saved library belongs to the old one."
    ),
    store.LIMITED: (
        "<b>RSS checks stopped</b>\n"
        "Letterboxd answered “too many requests” to three scheduled checks in a row, so the bot no longer reads "
        "your RSS feed. /charts still works with what is saved.\n"
        f"To update the library and start the checks again, {history.SEND_ZIP}."
    ),
}
STOP_REASONS = {
    store.REFUSED: "refused the request",
    store.MISSING: "has no feed for the saved username",
    store.LIMITED: "answered “too many requests” three times in a row",
}


def _moment(when: datetime) -> str:
    [day] = history._export_dates(when.isoformat())
    return f"{day}, {when:%H:%M} UTC"


def freshness(saved: store.Saved, now: datetime | None = None) -> str:
    """The message before the charts of /charts.

    A check that keeps failing sends no message of its own, so this one always says when
    the last good check was.
    """
    now = now or datetime.now(timezone.utc)
    sync, lines, exported = saved.sync, [], export_moment(saved.exported_at)
    checked = sync.checked_at if sync.checked_at and sync.checked_at > exported else None
    facts = ("Last successful RSS check: <b>none since this export</b>",)
    note = history.STALE_SINCE_EXPORT
    if now - (checked or exported) > STALE_AFTER:
        why = "the last successful RSS check was more than a day ago" if checked else "no RSS check has worked since this export"
        lines.append(f"<b>Newer entries may be missing</b>: {why}.")
    if checked:
        added = sum(1 for row in sync.rows.values() if not row.zip_key)
        facts = (f"Last successful RSS check: <b>{_moment(checked)}</b>", f"Added since the export: <b>{added}</b>")
        note = (
            "Ratings, likes and films marked watched without a diary entry may be older. "
            f"To refresh them, {history.SEND_ZIP}."
        )
    if sync.gap_until:
        lines.append("Some diary entries may be missing. Only a new ZIP can add them.")
    if saved.stopped:
        lines.append(f"RSS checks are off: Letterboxd {STOP_REASONS[saved.stopped]}. A new ZIP starts them again.")
    elif saved.limit:
        until = f", not before {_moment(saved.limit.retry_at)}" if saved.limit.retry_at > now else ""
        lines.append(f"Letterboxd answered “too many requests”. The bot tries again at a later scheduled check{until}.")
    return "\n".join([history.freshness_message(saved.exported_at, facts, note=note), *lines])


# --- targets ----------------------------------------------------------------


def all_owners(env) -> list[str]:
    return list(dict.fromkeys(history.owner_ids(env.get("LETTERBOXD_OWNER_IDS"))))


def chosen_owners(env) -> tuple[list[str], bool]:
    """([the owner who sent /charts], False), or (every owner, True) in the scheduled run, which has no chat id."""
    event = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8")) if env.get("GITHUB_EVENT_PATH") else {}
    chat_id = (event.get("inputs") or {}).get("chat_id")
    owners = all_owners(env)
    if chat_id is None:
        return owners, True
    return [owner for owner in owners if owner == str(chat_id).strip()], False


def find_targets(db, owners, scheduled=True, everyone=(), now: datetime | None = None) -> tuple[list[dict], bool]:
    """([{owner, account, limited}], whether every owner was looked up).

    everyone: all owners. A Retry-After that one feed got holds for the others too.
    """
    now = now or datetime.now(timezone.utc)
    targets, ok, wait = [], True, False
    for owner in dict.fromkeys([*owners, *everyone]):
        try:
            feed = store.feed_account(db, owner)
        except history.DbError as err:
            if err.reason == "no table":
                _say("not set up")  # A migration has not run. There is nowhere to save a feed.
                return [], True
            _say(f"failed (database: {err.reason})")
            ok = False
            continue
        if feed and feed.retry_at and now < feed.retry_at:
            wait = True
        if owner not in owners:
            continue
        if feed is None:
            _say("no export saved")
        elif feed.stopped:
            _say(store.STOPPED_BEFORE)
        elif feed.limit and not scheduled and now < feed.limit.asked_at + POLL_EVERY:
            _say(store.WAITING)
        else:
            targets.append({"owner": owner, "account": feed.account, "limited": bool(feed.limit)})
    if wait and targets:
        _say("no request before the time in retry-after")
        return [], ok
    return targets, ok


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


def retry_after(value: str | None, now: datetime) -> datetime:
    """The time in a Retry-After header, in seconds or as a date. now without a usable one."""
    value = (value or "").strip()
    try:
        if re.fullmatch(r"[0-9]+", value):
            return now + timedelta(seconds=min(int(value), 10**8))
        when = parsedate_to_datetime(value)
        return max(now, when.replace(tzinfo=when.tzinfo or timezone.utc).astimezone(timezone.utc))
    except (ValueError, TypeError, OverflowError):
        return now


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
                wait = retry_after(response.getheader("retry-after"), started)
                return Answer(store.LIMITED, code, started, retry_at=wait)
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


def fetch_all(targets: list[dict]) -> list[dict]:
    results = []
    for n, target in enumerate(targets):
        answer = fetch_feed(target["account"])
        _say(f"{answer.outcome} ({answer.code})")
        results.append({
            **target, "outcome": answer.outcome,
            "fresh": answer.fresh.isoformat() if answer.fresh else None,
            "retry_at": answer.retry_at.isoformat() if answer.retry_at else None,
            "entries": [entry._replace(published=entry.published.isoformat()) for entry in answer.entries],
        })
        if answer.outcome in (store.REFUSED, store.LIMITED) and n + 1 < len(targets):
            _say("other feeds skipped after a refusal")
            break
    return results


# --- save -------------------------------------------------------------------


def _entry(values: list) -> Entry:
    entry = Entry(*values)
    return entry._replace(published=datetime.fromisoformat(entry.published))


def save_all(db, results: list[dict], owners: list[str], scheduled: bool = True) -> tuple[list[list[str]], bool]:
    """([[owner, message]], whether everything was saved).

    A message goes out after its save, so it can be lost but never repeated. /charts shows
    the same facts each time.
    """
    messages, ok = [], True
    for result in results:
        owner, account, outcome = result["owner"], result["account"], result["outcome"]
        # A failed scheduled check stores nothing, but it ends a row of HTTP 429.
        if owner not in owners or (outcome == FAILED and not (scheduled and result["limited"])):
            continue
        try:
            if outcome == READ:
                entries = [_entry(values) for values in result["entries"]]
                saved = store.record_check(db, owner, account, entries, datetime.fromisoformat(result["fresh"]))
            elif outcome == store.LIMITED:
                times = (datetime.fromisoformat(result[key]) for key in ("fresh", "retry_at"))
                saved = store.record_limit(db, owner, account, store.Limit(int(scheduled), *times))
            elif outcome == FAILED:
                saved = store.end_limit(db, owner, account)
            else:
                saved = store.record_stop(db, owner, account, outcome)
        except history.DbError as err:
            if err.reason == "no table":
                _say("not set up")
                continue
            _say(f"failed (database: {err.reason})")
            ok = False
            continue
        _say(saved.result if saved else "nothing to add to")
        if saved and saved.result == store.NEW_GAP:
            messages.append([owner, GAP_MESSAGE])
        elif saved and saved.result == store.STOPPED:
            messages.append([owner, STOP_MESSAGES[outcome]])
    return messages, ok


# --- steps ------------------------------------------------------------------


def _say(words: str) -> None:
    print(f"feed check: {words}")


def _write(path: Path, value) -> None:
    path.write_text(json.dumps(value), encoding="utf-8")


def run(action: str, env, db=None) -> bool:
    folder = Path(env["RUNNER_TEMP"]) / "letterboxd-feed"
    targets_file, results_file, messages_file = (folder / f"{n}.json" for n in ("targets", "results", "messages"))
    if action == "targets":
        owners, scheduled = chosen_owners(env)
        targets, ok = (
            find_targets(db or history.D1.from_env(env), owners, scheduled, all_owners(env)) if owners else ([], True)
        )
        if targets:
            folder.mkdir(exist_ok=True)
            _write(targets_file, targets)
            with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
                out.write("ready=true\n")
        return ok
    if action == "fetch":
        _write(results_file, fetch_all(json.loads(targets_file.read_text(encoding="utf-8"))))
        return True
    if action == "save":
        results = json.loads(results_file.read_text(encoding="utf-8"))
        messages, ok = save_all(db or history.D1.from_env(env), results, *chosen_owners(env))
        _write(messages_file, messages)
        return ok
    raise ValueError("action")


def main(argv: list[str]) -> int:
    try:
        return 0 if run(argv[1], os.environ) else 1
    except history.NotConfigured as err:
        _say(f"failed ({err.args[0]} is missing)")
    except Exception as err:  # noqa: BLE001 - a traceback could print library data
        _say(f"failed ({type(err).__name__})")
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

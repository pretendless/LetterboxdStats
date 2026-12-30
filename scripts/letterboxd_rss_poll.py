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
ends the checks until that owner sends a new full export. Do not add a retry, a proxy, a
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
from datetime import datetime, timedelta, timezone
from pathlib import Path

import letterboxd_history as history
import letterboxd_rss_store as store
from letterboxd_rss import MAX_FEED_BYTES, Entry, FeedError, export_moment, parse_feed

USER_AGENT = "LetterboxdStats/1.0 (+https://github.com/pretendless/LetterboxdStats)"
FEED_HOST = "letterboxd.com"
TIMEOUT_S = 30
DEADLINE_S = 60  # for one whole response

# Outcomes of one request, besides store.REFUSED and store.MISSING.
READ, FAILED = "read", "failed"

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
}


def freshness(saved: store.Saved) -> str:
    """The message before the charts of /charts."""
    sync, lines, facts = saved.sync, [], ()
    note = history.STALE_SINCE_EXPORT
    if sync.checked_at and sync.checked_at > export_moment(saved.exported_at):
        [day] = history._export_dates(sync.checked_at.isoformat())
        added = sum(1 for row in sync.rows.values() if not row.zip_key)
        facts = (f"RSS checked: <b>{day}, {sync.checked_at:%H:%M} UTC</b>", f"Added since the export: <b>{added}</b>")
        note = (
            "Ratings, likes and films marked watched without a diary entry may be older. "
            f"To refresh them, {history.SEND_ZIP}."
        )
    if sync.gap_until:
        lines.append("Some diary entries may be missing. Only a new ZIP can add them.")
    if saved.stopped:
        why = "refused the request" if saved.stopped == store.REFUSED else "has no feed for the saved username"
        lines.append(f"RSS checks are off: Letterboxd {why}. A new ZIP starts them again.")
    return "\n".join([history.freshness_message(saved.exported_at, facts, note=note), *lines])


# --- targets ----------------------------------------------------------------


def chosen_owners(env) -> list[str]:
    """The owner who sent /charts, or every owner when the run has no chat id."""
    event = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8")) if env.get("GITHUB_EVENT_PATH") else {}
    chat_id = (event.get("inputs") or {}).get("chat_id")
    owners = list(dict.fromkeys(history.owner_ids(env.get("LETTERBOXD_OWNER_IDS"))))
    return owners if chat_id is None else [owner for owner in owners if owner == str(chat_id).strip()]


def find_targets(db, owners: list[str]) -> tuple[list[dict], bool]:
    """([{owner, account}], whether every owner was looked up)."""
    targets, ok = [], True
    for owner in owners:
        try:
            feed = store.feed_account(db, owner)
        except history.DbError as err:
            if err.reason == "no table":
                _say("not set up")  # A migration has not run. There is nowhere to save a feed.
                return [], True
            _say(f"failed (database: {err.reason})")
            ok = False
            continue
        if feed is None:
            _say("no export saved")
        elif feed[1]:
            _say(store.STOPPED_BEFORE)
        else:
            targets.append({"owner": owner, "account": feed[0]})
    return targets, ok


# --- fetch ------------------------------------------------------------------


def connect() -> http.client.HTTPConnection:
    """http.client never repeats a request and never follows a redirect."""
    return http.client.HTTPSConnection(FEED_HOST, timeout=TIMEOUT_S)


def fetch_feed(account: str) -> tuple[str, str, datetime | None, list[Entry]]:
    """One request. (outcome, public code, how fresh the copy is, entries)."""
    if not re.fullmatch(r"[a-z0-9_-]{1,40}", account):
        return store.MISSING, "username", None, []
    started = datetime.now(timezone.utc)
    deadline = time.monotonic() + DEADLINE_S
    connection = connect()
    try:
        headers = {"User-Agent": USER_AGENT, "Accept": "application/rss+xml"}
        connection.request("GET", f"/{account}/rss/", headers=headers)
        response = connection.getresponse()
        code = f"http {response.status}"
        if response.getheader("cf-mitigated"):
            return store.REFUSED, "challenge", None, []
        if response.status in (404, 410):
            return store.MISSING, code, None, []
        if 400 <= response.status < 500 and response.status != 408:
            return store.REFUSED, code, None, []
        if response.status != 200:
            return FAILED, code, None, []
        data = b""
        while len(data) <= MAX_FEED_BYTES and (chunk := response.read1(65536)):
            data += chunk
            if time.monotonic() > deadline:
                return FAILED, "timeout", None, []
        # A cache says how old its copy is. Entries logged since then are not in it.
        age = response.getheader("age") or ""
        fresh = started - timedelta(seconds=int(age)) if re.fullmatch(r"[0-9]{1,8}", age) else started
        return READ, "ok", fresh, parse_feed(data)
    except FeedError as err:
        return FAILED, err.code, None, []
    except TimeoutError:
        return FAILED, "timeout", None, []
    except (OSError, http.client.HTTPException):
        return FAILED, "network", None, []
    finally:
        connection.close()


def fetch_all(targets: list[dict]) -> list[dict]:
    results = []
    for n, target in enumerate(targets):
        outcome, code, fresh, entries = fetch_feed(target["account"])
        _say(f"{outcome} ({code})")
        results.append({
            **target, "outcome": outcome, "fresh": fresh.isoformat() if fresh else None,
            "entries": [entry._replace(published=entry.published.isoformat()) for entry in entries],
        })
        if outcome == store.REFUSED and n + 1 < len(targets):
            _say("other feeds skipped after a refusal")
            break
    return results


# --- save -------------------------------------------------------------------


def _entry(values: list) -> Entry:
    entry = Entry(*values)
    return entry._replace(published=datetime.fromisoformat(entry.published))


def save_all(db, results: list[dict], owners: list[str]) -> tuple[list[list[str]], bool]:
    """([[owner, message]], whether everything was saved).

    A message goes out after its save, so it can be lost but never repeated. /charts shows
    the same facts each time.
    """
    messages, ok = [], True
    for result in results:
        owner, account, outcome = result["owner"], result["account"], result["outcome"]
        if owner not in owners or outcome == FAILED:
            continue
        try:
            if outcome == READ:
                entries = [_entry(values) for values in result["entries"]]
                saved = store.record_check(db, owner, account, entries, datetime.fromisoformat(result["fresh"]))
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
        owners = chosen_owners(env)
        targets, ok = find_targets(db or history.D1.from_env(env), owners) if owners else ([], True)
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
        messages, ok = save_all(db or history.D1.from_env(env), results, chosen_owners(env))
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

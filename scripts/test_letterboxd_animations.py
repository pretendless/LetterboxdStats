#!/usr/bin/env python3
"""The chart job with animations: what an owner gets, what everyone else gets, and every way back to pictures.

Runs the real job (letterboxd_genres_run.mjs) with synthetic exports, a fake TMDB and a fake
Telegram that notes every request. Needs Node.js and ffmpeg.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from functools import cache
from pathlib import Path

import letterboxd_animate as a
from test_letterboxd_animation import small_library
from test_letterboxd_history import D1, D2, D3, TMP
from test_letterboxd_library import FAKE_TMDB, SCRIPTS, as_letterboxd_sorts

# Read by every python3 of the job. Three frames a second are enough here.
(TMP / "site").mkdir()
(TMP / "site" / "sitecustomize.py").write_text(
    FAKE_TMDB.split("sys.argv = sys.argv[1:]")[0] + '''
def answer(request, timeout=None):
    if "api.telegram.org" in request.full_url:  # the genre script tells how far it is
        with open(os.environ["TEST_LOG"] + "-progress", "a") as log:
            log.write(request.full_url.split("/")[-1] + "\\n")
        return io.BytesIO(b'{"ok": true, "result": {"message_id": 7}}')
    if mode == "stop":
        raise SystemExit("Secret Title")
    return urlopen(request)
urllib.request.urlopen = answer
if "make" in sys.orig_argv:
    import letterboxd_animation
    letterboxd_animation.FPS = 3
''', encoding="utf-8")
TELEGRAM = TMP / "telegram.mjs"
TELEGRAM.write_text("""
import { createHash } from "node:crypto";
import { appendFileSync } from "node:fs";
const { TEST_LOG, TEST_REFUSE = "", TEST_FLOOD = "" } = process.env;
const flooded = new Set();
globalThis.fetch = async (url, init) => {
  const method = url.split("/").pop();
  const note = { method, time: Date.now() };
  if (typeof init.body === "string") Object.assign(note, JSON.parse(init.body));
  else for (const [key, value] of init.body) {
    note[key] = typeof value === "string" ? value : [value.name, value.type, createHash("md5").update(await value.bytes()).digest("hex")];
  }
  if (TEST_FLOOD.split(",").includes(method) && !flooded.has(method)) {
    flooded.add(method);
    note.status = 429;
  } else note.status = TEST_REFUSE.split(",").includes(method) ? 400 : 200;
  appendFileSync(TEST_LOG, JSON.stringify(note) + "\\n");
  const answer = { ok: note.status === 200, result: {}, ...(note.status === 429 ? { parameters: { retry_after: 1 } } : {}) };
  return Response.json(answer, { status: note.status });
};
""", encoding="utf-8")

SINCE = "Since 1 December 2026: "


@cache
def exports():
    """The library on 1 December and on 20 December, three films later."""
    return as_letterboxd_sorts(small_library(20)).zip(D1), as_letterboxd_sorts(small_library(23)).zip(D2)


def saved_before(path, as_of="2026-12-01T09:00:00"):
    """What the step "Keep the previous library" leaves."""
    folder = TMP / f"before-{len(list(TMP.iterdir()))}"
    folder.mkdir()
    shutil.copy(path, folder / "export.zip")
    if as_of:
        (folder / "info.json").write_text(json.dumps({"as_of": as_of}))
    return folder / "export.zip"


class Job:
    """One chart step. requests: what Telegram got. log: the public log."""

    def __init__(self, before=None, after=None, *, code=0, **env):
        number = len(list(TMP.iterdir()))
        requests = TMP / f"requests-{number}"
        requests.touch()
        keep = {k: v for k, v in os.environ.items() if not k.startswith(("LETTERBOXD_", "LEBXD", "CHAT_ID", "GITHUB", "RUNNER"))}
        done = subprocess.run(
            ["node", f"--import={TELEGRAM}", str(SCRIPTS / "letterboxd_genres_run.mjs")], text=True, capture_output=True,
            env={
                **keep, "PATH": f"{Path(sys.executable).parent}:{keep['PATH']}", "TMPDIR": str(TMP), "JOB_ID": f"job-{number}",
                "PYTHONPATH": str(TMP / "site"), "SCRIPTS": str(SCRIPTS), "PYTHONHASHSEED": "0", "TEST_LOG": str(requests),
                "LEBXDBOT_TOKEN": "bot-secret", "CHAT_ID": "1001", "TMDB_BEARER_TOKEN": "tmdb-secret", "LETTERBOXD_MIN_RATED": "1",
                "LIBRARY_ZIP": str(after or exports()[1]), "PREVIOUS_LIBRARY_ZIP": str(before or ""),
                "LETTERBOXD_ANIMATIONS": "on", **env,
            },
        )
        self.log = done.stdout + done.stderr
        self.requests = [json.loads(line) for line in requests.read_text().splitlines()]
        assert done.returncode == code, self.log
        # The earlier charts are drawn without a word: one progress message in every run.
        assert Path(f"{requests}-progress").read_text().split().count("sendMessage") == 1
        assert not (TMP / f"letterboxd-job-{number}" / "animations").exists()
        assert not re.search(r"Film \d\d|Take \d|Secret|bot-secret|1001", self.log), self.log

    def sent(self, *methods, but=()):
        """The accepted requests, without their time."""
        drop = {"time", "status"}
        return [{k: v for k, v in r.items() if k not in drop} for r in self.requests
                if r["status"] == 200 and (not methods or r["method"] in methods) and r["method"] not in but]

    def said(self):
        return re.findall(r"\[letterboxd\] (?:animations: |HTTP 429).*", self.log)


@cache
def plain():
    """What everyone gets who is not an owner with a saved library."""
    return Job()


def pictures(requests):
    return [(r["photo"][0], r["photo"][2]) for r in requests]


def test_owner_gets_animations_without_still_copies():
    job, usual = Job(saved_before(exports()[0])), plain()
    assert job.said() == [], job.log
    charts = {r["photo"][0]: r for r in usual.sent("sendPhoto")}
    assert len(charts) >= 32 and not usual.sent("sendAnimation", "sendMediaGroup")

    # Each chart keeps its place in the chat. A chart that changed is only the animation.
    places = [r for r in job.sent() if r["method"] in ("sendPhoto", "sendAnimation")]
    clips = [r for r in places if r["method"] == "sendAnimation"]
    assert len(places) == len(charts) and len(clips) > 20
    changed = []
    for chart, got in zip(charts.values(), places, strict=True):
        if got["method"] == "sendPhoto":
            assert got == chart
            continue
        changed.append(chart["photo"][0])
        caption, line = got["caption"].split("\n")
        assert caption == chart["caption"]
        assert re.fullmatch(SINCE + r"(\d+ (changed|new|left)(, |$))+", line) or line == SINCE + "only details changed", line
        assert got["animation"][:2] == ["chart.mp4", "video/mp4"] and got["disable_notification"] == "true"
        assert int(got["width"]) <= 1280 and int(got["height"]) <= 2160 and 9 <= int(got["duration"]) <= 11
    years = clips[changed.index("views_by_year.png")]["caption"]
    assert years == f"<i>Film watches by year</i>\n{SINCE}1 changed", years

    stills = [name for name, _ in pictures(job.sent("sendPhoto"))]
    assert stills == [name for name in charts if name not in changed]
    assert not job.sent("sendMediaGroup")
    texts = lambda j: [r for r in j.sent("sendMessage")]
    assert texts(job) == texts(usual)


def test_everything_else_is_pictures_as_for_everyone():
    old, new = exports()
    no_ffmpeg = TMP / "bin"
    no_ffmpeg.mkdir()
    for tool, path in (("node", shutil.which("node")), ("python3", sys.executable)):
        (no_ffmpeg / tool).write_text(f'#!/bin/sh\nexec "{path}" "$@"\n')
        (no_ffmpeg / tool).chmod(0o755)
    broken = TMP / "broken"
    broken.mkdir()
    (broken / "ffmpeg").write_text('#!/bin/sh\n[ "$1" = -version ] && exit 0\necho "Secret Title" >&2\nexit 1\n')
    (broken / "ffmpeg").chmod(0o755)
    before = saved_before(old)
    nothing = ["[letterboxd] animations: nothing to compare"]
    cases = {
        "switched off": (dict(before=before, LETTERBOXD_ANIMATIONS="off"), []),
        "no new entries": (dict(before=saved_before(new)), nothing),
        "no date": (dict(before=saved_before(old, None)), ["[letterboxd] animations: FileNotFoundError"]),
        "no file": (dict(before=TMP / "gone.zip"), ["[letterboxd] animations: FileNotFoundError"]),
        "no ffmpeg": (dict(before=before, PATH=str(no_ffmpeg)), ["[letterboxd] animations: no ffmpeg"]),
    }
    for name, (given, said) in cases.items():
        job = Job(**given)
        assert job.requests and job.sent() == plain().sent(), name
        assert job.said() == said, (name, job.said())

    job = Job(before, PATH=f"{broken}:{Path(sys.executable).parent}:{os.environ['PATH']}")
    assert job.sent() == plain().sent()
    assert job.said() and set(job.said()) <= {f"[letterboxd] animations: {e}" for e in ("RuntimeError", "BrokenPipeError")}, job.log

    # Telegram refuses every animation: each picture comes at its place, and no album follows.
    job = Job(before, TEST_REFUSE="sendAnimation")
    assert job.sent() == plain().sent() and "sendAnimation HTTP 400" in job.log
    assert [r["method"] for r in job.requests].count("sendAnimation") > 20


def test_telegram_asks_to_wait():
    methods = "sendAnimation,sendPhoto,sendMessage"
    job = Job(saved_before(exports()[0]), TEST_FLOOD=methods)
    asked = [n for n, r in enumerate(job.requests) if r["status"] == 429]
    needed = {"sendAnimation", "sendMessage"}
    if any(r["method"] == "sendPhoto" for r in job.requests):
        needed.add("sendPhoto")
    assert {job.requests[n]["method"] for n in asked} >= needed
    for n in asked:  # the same message again, after the time that was named
        first, second = job.requests[n], job.requests[n + 1]
        assert second["time"] - first["time"] >= 1000 and second["status"] == 200
        assert {**first, "time": 0, "status": 0} == {**second, "time": 0, "status": 0}
    assert len(job.said()) == len(asked) and "Could not send" not in str(job.requests)

    # Nobody else waits or gets a second try: the picture goes out as a file, as before.
    job = Job(TEST_FLOOD="sendPhoto")
    methods = [r["method"] for r in job.requests]
    n = methods.index("sendPhoto")
    assert job.requests[n]["status"] == 429 and methods[n + 1] == "sendDocument" and job.said() == []


def test_no_genre_charts_keeps_the_calendar_animations():
    job = Job(saved_before(exports()[0]), FAKE_TMDB="stop", code=1)
    usual = Job(FAKE_TMDB="stop", code=1)
    assert usual.sent()[-1]["method"] == "sendMessage"
    assert job.sent("sendAnimation") and not job.sent("sendMediaGroup")
    assert job.sent()[-1]["method"] == "sendMessage"


def recorded_pictures(zip_path, folder):
    """Pictures of one library, as a Mini App run keeps them for the next animation."""
    folder.mkdir()
    env = {
        **os.environ, "MPLBACKEND": "Agg", "PYTHONPATH": str(TMP / "site"), "PYTHONHASHSEED": "0",
        "TMDB_BEARER_TOKEN": "tmdb-secret", "LETTERBOXD_MIN_RATED": "1",
        "PATH": f"{Path(sys.executable).parent}:{os.environ['PATH']}",
    }
    for script in ("letterboxd_calendar_charts.py", "letterboxd_genre_charts.py"):
        done = subprocess.run(
            ["python3", str(SCRIPTS / "letterboxd_animate.py"), "record", str(SCRIPTS / script), str(zip_path),
             str(folder / f"{script}.after")],
            env=env, capture_output=True, text=True,
        )
        assert done.returncode == 0, done.stderr
    stamp = json.loads(subprocess.run(
        ["python3", str(SCRIPTS / "letterboxd_animate.py"), "stamp", str(zip_path)],
        env=env, capture_output=True, text=True, check=True,
    ).stdout)
    names = (
        "LETTERBOXD_TOP_N", "LETTERBOXD_MIN_RATED", "LETTERBOXD_INCLUDE_REWATCH_IN_AVERAGES",
        "LETTERBOXD_SHOW_LIKES", "LETTERBOXD_SHOW_REVIEWS", "LETTERBOXD_SHOW_TOP_REVIEW",
        "LETTERBOXD_RATING_SCALE", "LETTERBOXD_PACE", "LETTERBOXD_INCLUDE_USA",
        "LETTERBOXD_INCLUDE_ENGLISH", "LETTERBOXD_INCLUDE_DRAMA", "LETTERBOXD_INCLUDE_COMEDY",
        "LETTERBOXD_EXCLUDE_KEYWORDS", "LETTERBOXD_SEARCH_KEYWORDS", "LETTERBOXD_DATE_FROM",
        "LETTERBOXD_DATE_TO", "LETTERBOXD_INCLUDE_UNDATED",
    )
    settings = "\n".join(f"{name}={'1' if name == 'LETTERBOXD_MIN_RATED' else ''}" for name in names)
    (folder / "meta.json").write_text(json.dumps({
        "settings": settings, "library": stamp["library"], "as_of": stamp["as_of"],
    }))
    return folder


def test_last_pictures_are_reused_when_they_match():
    old, new = exports()
    pictures = recorded_pictures(old, TMP / "kept-pictures")
    job = Job(saved_before(old), after=new, PREVIOUS_CHART_PICTURES=str(pictures))
    assert job.said() == ["[letterboxd] animations: reused"], job.log
    assert job.sent("sendAnimation")
    # Other settings: the earlier library is drawn again, as before.
    again = Job(saved_before(old), after=new, PREVIOUS_CHART_PICTURES=str(pictures), LETTERBOXD_TOP_N="5")
    assert again.said() == [], again.log
    assert again.sent("sendAnimation")


def test_mini_app_stats_animates_the_rebuilt_library():
    """STATS charts a rebuilt ZIP with no profile.csv. That library is saved, not a sent export."""
    from letterboxd_history import read_snapshot, write_chart_zip

    old, new = exports()
    rebuilt = TMP / "rebuilt-stats.zip"
    write_chart_zip(read_snapshot(new).state, rebuilt)
    job = Job(saved_before(old), after=rebuilt, LETTERBOXD_APP_ZIP="1", LETTERBOXD_SAVED_LIBRARY="1")
    assert job.said() == [], job.log
    assert job.sent("sendAnimation")
    # Without the saved-library flag the rebuilt ZIP is treated as a sent export and nothing animates.
    broken = Job(saved_before(old), after=rebuilt, LETTERBOXD_APP_ZIP="1")
    assert not broken.sent("sendAnimation")


def test_the_dates_and_what_may_be_compared():
    old, new = exports()
    now = datetime(2026, 12, 30, 18, 17, tzinfo=timezone.utc)
    assert a.dates(saved_before(old), new, "saved", now) == ["1 December 2026", "30 December 2026"]
    assert a.dates(saved_before(old), new, "sent", now) == ["1 December 2026", "20 December 2026"]
    # An older ZIP still compares: previous for a ZIP is the last full export, without RSS.
    sent = lambda as_of: a.dates(saved_before(old, as_of), new, "sent", now)
    assert sent("2026-12-20T09:00:01") == ["20 December 2026, 09:00 UTC"] * 2
    assert sent("2026-12-21") == ["21 December 2026", "20 December 2026"]
    assert sent("2026-12-20T21:00:00") == ["20 December 2026, 21:00 UTC", "20 December 2026, 09:00 UTC"]
    assert sent("2026-12-20T09:00:00") == ["20 December 2026, 09:00 UTC"] * 2
    assert sent("2026-12-20T08:30:00") == ["20 December 2026, 08:30 UTC", "20 December 2026, 09:00 UTC"]
    assert sent("2026-12-20") is not None
    older = as_letterboxd_sorts(small_library(20)).zip(D1)
    assert a.dates(saved_before(new, "2026-12-20T09:00:00"), older, "sent", now) == [
        "20 December 2026", "1 December 2026",
    ]
    # A ZIP that changed nothing is compared: each chart finds that out for itself.
    assert a.dates(saved_before(new), new, "saved", now) is None
    assert a.dates(saved_before(old), as_letterboxd_sorts(small_library(20)).zip(D3), "sent", now)


SMALL_SCRIPT = """
import sys
import matplotlib.pyplot as plt
from letterboxd_palette import save_dark_figure
import urllib.error, urllib.request
try:
    urllib.request.urlopen("https://api.themoviedb.org/3/x")
except urllib.error.HTTPError as err:
    print(err.code)
for name in ("one", "two"):
    fig, ax = plt.subplots()
    save_dark_figure(fig, f"{sys.argv[1]}/{name}.png")
print("done")
sys.exit(4)
"""


def test_the_charts_are_drawn_whatever_happens_to_the_record():
    import letterboxd_animation

    script = TMP / "small.py"
    script.write_text(SMALL_SCRIPT)
    real, argv, opened = letterboxd_animation.record, sys.argv, a.urllib.request.urlopen

    def bad(fig, path, options):
        if "one" in str(path):
            raise ValueError("Secret Title")
        return "a picture"

    def without_module():
        sys.modules["letterboxd_animation"] = None  # import fails

    cases = [
        (lambda: setattr(letterboxd_animation, "record", bad), {"two.png": "a picture"}, "ValueError\n"),
        (without_module, {}, "ModuleNotFoundError\n"),
        (lambda: setattr(letterboxd_animation, "record", lambda *_: lambda: None), None, None),  # cannot be pickled
    ]
    for n, (break_it, kept, said) in enumerate(cases):
        folder, out = TMP / f"small-{n}", TMP / f"small-{n}.pictures"
        folder.mkdir()
        break_it()
        try:
            with contextlib.redirect_stdout(io.StringIO()) as printed, contextlib.redirect_stderr(io.StringIO()) as errors:
                try:
                    a.record(str(script), str(folder), str(out), again=True)
                except SystemExit as end:
                    assert end.code == 4  # the exit code of the chart script
        finally:
            sys.modules["letterboxd_animation"] = letterboxd_animation
            letterboxd_animation.record, sys.argv, a.urllib.request.urlopen = real, argv, opened
        assert printed.getvalue() == "404\ndone\n" and sorted(p.name for p in folder.iterdir()) == ["one.png", "two.png"]
        if kept is None:
            assert not out.exists() and "Secret" not in errors.getvalue() and errors.getvalue()
        else:
            assert a.pickle.loads(out.read_bytes()) == kept and errors.getvalue() == said


def test_one_chart_that_cannot_be_written_as_json_stays_a_picture():
    """One clip that json.dumps refuses must not drop the other charts of that half."""
    import letterboxd_animation

    real = letterboxd_animation.animate

    def mixed(before, after, shown, path):
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "color=s=64x32:d=2", str(path)], check=True)
        if before == "bad":
            return letterboxd_animation.Change(object(), 0, 0)
        return letterboxd_animation.Change(1, 2, 3)

    before, after = TMP / "mixed.before", TMP / "mixed.after"
    before.write_bytes(a.pickle.dumps({"good.png": "good", "bad.png": "bad"}))
    after.write_bytes(a.pickle.dumps({"good.png": "", "bad.png": ""}))
    out = TMP / "mixed"
    letterboxd_animation.animate = mixed
    try:
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            made = a.make(str(before), str(after), str(out), 10, ("a", "b"))
    finally:
        letterboxd_animation.animate = real
    json.dumps(made)
    assert list(made["clips"]) == ["good.png"] and made["late"] is False
    assert made["clips"]["good.png"]["changed"] == 1
    assert errors.getvalue() == "TypeError\n"


def test_out_of_time():
    """What is ready goes out. The rest of the videos are not left half written among them."""
    import letterboxd_animation

    real = letterboxd_animation.animate

    def slow(before, after, shown, path):
        if before == "slow":
            a.time.sleep(60)
        return real_small(path)

    def real_small(path):
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "color=s=64x32:d=2", str(path)], check=True)
        return letterboxd_animation.Change(1, 2, 3)

    before, after = TMP / "late.before", TMP / "late.after"
    before.write_bytes(a.pickle.dumps({"one.png": "fast", "two.png": "slow", "only before.png": "fast"}))
    after.write_bytes(a.pickle.dumps({"one.png": "", "two.png": "", "only after.png": ""}))
    out = TMP / "late"
    letterboxd_animation.animate = slow
    try:
        start = a.time.monotonic()
        made = a.make(str(before), str(after), str(out), 3, ("a", "b"))
        assert a.time.monotonic() - start < 10
    finally:
        letterboxd_animation.animate = real
    assert made == {"late": True, "clips": {"one.png": {
        "path": str(out / "one.png.mp4"), "changed": 1, "new": 2, "gone": 3, "width": 64, "height": 32, "duration": 2}}}
    assert [p.name for p in out.glob("*.mp4")] == ["one.png.mp4"]


def main() -> int:
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(name, flush=True)
    print("test_letterboxd_animations: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

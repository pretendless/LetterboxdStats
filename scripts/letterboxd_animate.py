"""The animations of one chart run, for letterboxd_animations.mjs.

    dates BEFORE_ZIP AFTER_ZIP saved|sent     the two dates to show, or null: nothing to compare
    record SCRIPT ZIP PICTURES [again]        run a chart script and keep a Picture of every chart
    make BEFORE AFTER OUT SECONDS SINCE NOW   the MP4 of every chart that changed
    stamp ZIP                                 library fingerprint and export date, for reuse

dates and make print JSON. Everything else that goes wrong is one error type on stderr: the run
log is public, and a Picture holds film titles. No failure here may cost a chart: record runs
the chart script to its end whatever happens to the pictures.
"""

from __future__ import annotations

import json
import os
import pickle
import runpy
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from contextlib import nullcontext
from datetime import datetime, timezone
from multiprocessing import TimeoutError as PoolTimeout
from multiprocessing import get_context
from pathlib import Path


def note(err: BaseException) -> None:
    print(type(err).__name__, file=sys.stderr, flush=True)


def dates(before_zip, after_zip, kind: str, now: datetime | None = None) -> list[str] | None:
    """kind: "saved" is the library after /charts read the feed, "sent" is a ZIP from Letterboxd."""
    from letterboxd_history import _export_dates, read_snapshot
    from letterboxd_rss import export_moment

    now = now or datetime.now(timezone.utc)
    as_of = json.loads(Path(before_zip).with_name("info.json").read_text(encoding="utf-8"))["as_of"]
    if kind == "sent":
        current = read_snapshot(after_zip, now).exported_at
        # Films that the feed added after this export was made would seem to leave.
        if export_moment(current) < export_moment(as_of):
            return None
    else:
        if _files(before_zip) == _files(after_zip):
            return None
        current = now.replace(tzinfo=None).isoformat(timespec="seconds")
    return _export_dates(as_of, current)


def _files(path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as zf:
        return {name: zf.read(name) for name in zf.namelist()}


def stamp(zip_path: str) -> dict:
    """CSV fingerprint of a library ZIP, plus the export date when the ZIP is a Letterboxd export.

    A rebuilt library has no profile.csv, so as_of is empty and the next run matches on the
    fingerprint. Zip metadata is ignored: write_chart_zip stamps the current time.
    """
    import hashlib

    from letterboxd_history import FILES, _export_root, read_snapshot

    digest = hashlib.sha256()
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        root = _export_root(names) or ""
        for rel in FILES.values():
            member = root + rel
            if member in names:
                digest.update(rel.encode())
                digest.update(zf.read(member))
    as_of = ""
    try:
        as_of = read_snapshot(zip_path).exported_at
    except Exception:  # noqa: BLE001 - a rebuilt ZIP is not a Letterboxd export
        as_of = ""
    info = Path(zip_path).with_name("info.json")
    if not as_of and info.exists():
        try:
            as_of = str(json.loads(info.read_text(encoding="utf-8")).get("as_of") or "")
        except Exception:  # noqa: BLE001
            as_of = ""
    return {"library": digest.hexdigest(), "as_of": as_of}


def record(script: str, zip_path: str, out: str, again: bool) -> None:
    """again: draw the earlier library after the later one, with the TMDB answers that one got.

    Asking TMDB here could find a film that the other run could not get, and the film would seem
    to leave. A film that is in no cache is left out.
    """
    if again:
        urllib.request.urlopen = _offline
        try:
            from letterboxd_app_progress import pause_chart_progress

            pause_chart_progress()
        except Exception as err:  # noqa: BLE001
            note(err)
    pictures, watch = {}, nullcontext()
    try:
        from letterboxd_animation import Recorder
        from letterboxd_capture import capturing

        recorder = Recorder()
        pictures = recorder.pictures

        def keep(*saved):
            try:
                recorder(*saved)
            except Exception as err:  # noqa: BLE001 - this chart is sent as a picture
                note(err)

        watch = capturing(keep)
    except Exception as err:  # noqa: BLE001
        note(err)
    sys.argv = [script, zip_path]
    try:
        with watch:
            runpy.run_path(script, run_name="__main__")
    finally:
        try:
            Path(out).write_bytes(pickle.dumps(pictures))
        except Exception as err:  # noqa: BLE001
            note(err)


def _offline(request, *_, **__):
    raise urllib.error.HTTPError(getattr(request, "full_url", ""), 404, "not asked", {}, None)


def make(before: str, after: str, out: str, seconds: float, shown: tuple[str, str]) -> dict:
    """{"clips": {chart: its change and the size of the video}, "late": did the time run out?}"""
    deadline = time.monotonic() + seconds
    old, new = (pickle.loads(Path(p).read_bytes()) for p in (before, after))
    (Path(out) / "unfinished").mkdir(parents=True, exist_ok=True)
    jobs = [(name, old[name], new[name], shown, out) for name in new if name in old]
    clips, late = {}, False
    seen = 0
    try:
        from letterboxd_app_progress import report_app_progress

        report_app_progress("animations", 0, max(len(jobs), 1))
    except Exception as err:  # noqa: BLE001
        note(err)
        report_app_progress = None
    with get_context("fork").Pool() as pool:  # leaving this block stops the workers
        results = pool.imap_unordered(_clip, jobs)
        try:
            for _ in jobs:
                name, clip = results.next(timeout=max(0.01, deadline - time.monotonic()))
                seen += 1
                if report_app_progress:
                    try:
                        report_app_progress("animations", seen, max(len(jobs), 1))
                    except Exception as err:  # noqa: BLE001
                        note(err)
                if not clip:
                    continue
                try:
                    json.dumps(clip)
                except Exception as err:  # noqa: BLE001 - this chart is sent as a picture
                    note(err)
                    continue
                clips[name] = clip
        except PoolTimeout:
            late = True
    return {"clips": clips, "late": late}


def _clip(job) -> tuple[str, dict | None]:
    name, before, after, shown, out = job
    try:
        from letterboxd_animation import animate

        path = Path(out) / "unfinished" / f"{name}.mp4"
        change = animate(before, after, shown, path)
        if change is None:
            return name, None
        probe = ["ffprobe", "-v", "error", "-show_entries", "stream=width,height,duration", "-of", "json", str(path)]
        [video] = json.loads(subprocess.run(probe, capture_output=True, check=True).stdout)["streams"]
        done = Path(out) / path.name
        os.replace(path, done)
        return name, {
            "path": str(done), "changed": change.changed, "new": change.new, "gone": change.gone,
            "width": video["width"], "height": video["height"], "duration": round(float(video["duration"])),
        }
    except Exception as err:  # noqa: BLE001 - this chart is sent as a picture
        note(err)
        return name, None


def main(argv: list[str]) -> int:
    command, *args = argv[1:]
    if command == "record":
        record(*args[:3], again=args[3:] == ["again"])
        return 0
    try:
        if command == "stamp":
            print(json.dumps(stamp(args[0])))
        else:
            print(json.dumps(dates(*args) if command == "dates" else make(*args[:3], float(args[3]), tuple(args[4:]))))
    except Exception as err:  # noqa: BLE001 - a traceback could print library data
        note(err)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

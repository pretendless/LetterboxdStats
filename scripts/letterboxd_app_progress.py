"""Mini App wait counts. Failures stay quiet. Never print titles or tokens."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import urllib.error
import urllib.request

_JOB = re.compile(r"lb-[0-9A-Za-z._-]{1,76}")
_chart = {"step": "", "done": 0, "total": 0}
_chart_progress_on = True


def pause_chart_progress() -> None:
    """Earlier-library redraws must not move the wait."""
    global _chart_progress_on
    _chart_progress_on = False
    _chart["step"] = ""
    _chart["done"] = 0
    _chart["total"] = 0


def report_app_progress(step, done=0, total=0, env=None) -> None:
    env = env if env is not None else os.environ
    if not _chart_progress_on:
        return
    if str(env.get("GITHUB_ACTIONS") or "") != "true" and str(env.get("LETTERBOXD_APP") or "").strip() != "true":
        return
    job_id = str(env.get("JOB_ID") or env.get("INPUT_JOB_ID") or "").strip()
    token = str(env.get("LEBXDBOT_TOKEN") or "").strip()
    if not _JOB.fullmatch(job_id) or not token:
        return
    finished = max(0, int(done))
    all_steps = max(finished, int(total))
    message = f"{job_id}\n{step}\n{finished}\n{all_steps}"
    mac = hmac.new(token.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).hexdigest()
    origin = str(env.get("LETTERBOXD_APP_ORIGIN") or "https://t2t-box.prtndz.workers.dev").rstrip("/")
    body = json.dumps(
        {"jobId": job_id, "step": step, "done": finished, "total": all_steps, "mac": mac}
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{origin}/lebxd/app/progress",
        data=body,
        headers={"content-type": "application/json", "User-Agent": "LetterboxdStats/1.0"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            resp.read()
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, json.JSONDecodeError, ValueError, OSError):
        return


def begin_chart_progress(step, total) -> None:
    """Count charts as they are written."""
    if not _chart_progress_on:
        return
    _chart["step"] = str(step or "")
    _chart["done"] = 0
    _chart["total"] = max(0, int(total))
    if _chart["step"] and _chart["total"] > 0:
        report_app_progress(_chart["step"], 0, _chart["total"])


def note_chart_saved() -> None:
    if not _chart_progress_on or not _chart["step"] or _chart["total"] <= 0:
        return
    _chart["done"] = min(_chart["total"], _chart["done"] + 1)
    report_app_progress(_chart["step"], _chart["done"], _chart["total"])


def finish_chart_progress() -> None:
    if not _chart_progress_on or not _chart["step"]:
        return
    done = _chart["done"]
    total = max(done, _chart["total"])
    if total > 0:
        report_app_progress(_chart["step"], done, total)
    _chart["step"] = ""
    _chart["done"] = 0
    _chart["total"] = 0

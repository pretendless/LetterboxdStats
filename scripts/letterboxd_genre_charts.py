#!/usr/bin/env python3
"""
Letterboxd genre charts via TMDB.

Usage:
  1) Install: pip install pandas matplotlib
  2) Set TMDB_BEARER_TOKEN in your environment (TMDB Settings -> API).
  3) Run: python letterboxd_genre_charts.py path/to/letterboxd-export.zip

In the chart job, letterboxd_film_cache.py brings the films of earlier runs from Cloudflare D1 and
saves the new ones. Without it every film is asked for, as in a local run.

Optional Telegram progress (chart job): LEBXDBOT_TOKEN + CHAT_ID.
Edits one message "Loading TMDB details: N/total…" during enrichment; does not print tokens.

Creates:
  viewing_pace_genres.png / viewing_pace_countries.png
  genre_counts_by_viewing_year.png
  watches_by_genre.png
  average_rating_by_genre.png / worst_average_rating_by_genre.png
  genre_by_release_decade.png
  watches_by_country/director/actor/language/studio.png
  average_rating_by_* + worst_average_rating_by_* (country, director, actor, language, studio)
  letterboxd_with_genres.csv
  tmdb_unmatched.csv
  genre_summary.json

(Does not create genre_share_by_viewing_year.png — dropped.)

TMDB attribution is included in chart footers. Use of TMDB data is subject to its terms.
"""
import hashlib, hmac, os, sys, json, time, urllib.parse, urllib.request, urllib.error
from pathlib import Path
from collections import Counter, defaultdict

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import pandas as pd
import matplotlib.pyplot as plt
import numpy as np

from letterboxd_app_progress import begin_chart_progress, finish_chart_progress  # noqa: E402
from letterboxd_calendar_charts import chart_viewing_pace_stack, resolve_watch_bounds  # noqa: E402
from letterboxd_capture import tag, tag_each  # noqa: E402
from letterboxd_film_cache import CAST_TOP_BILLED, keep_new, saved_films  # noqa: E402
from letterboxd_export import (  # noqa: E402
    film_name_year_key,
    liked_film_keys,
    load_export,
    load_liked_films,
    load_ratings,
    load_reviewed_films,
    ratings_for_catalog,
    reviewed_film_keys,
    unique_rated_film_count,
)
from letterboxd_options import (  # noqa: E402
    SEARCH_MATCH_FIELDS,
    field_values_match_keyword,
    format_rating_compact,
    format_rating_number,
    is_comedy_genre,
    is_drama_genre,
    is_english_language,
    is_usa_country,
    label_matches_exclude_keywords,
    rated_gate_phrase,
    read_chart_options,
)
from letterboxd_palette import (  # noqa: E402
    FG,
    apply_dark_chart_theme,
    country_color_map,
    genre_spectrum_color_map,
    genres_in_spectrum_order,
    save_dark_figure,
    style_axes,
)
from letterboxd_ratings import (  # noqa: E402
    MIN_RATED_FOR_TOP,
    passes_rated_threshold,
)
from letterboxd_top_charts import (  # noqa: E402
    TOP_N_DEFAULT,
    chart_diary_entity_stacked,
    chart_rating_hbar,
    count_avg_text_style,
    count_liked_among_keys,
    count_reviewed_among_keys,
    display_lang,
    draw_swatch_legend_panel,
)

apply_dark_chart_theme()

BASE = "https://api.themoviedb.org/3"
CACHE_PATH = Path("tmdb_genre_cache.json")
TOKEN = os.getenv("TMDB_BEARER_TOKEN", "").strip()
# Optional Telegram progress for @lebxdbot. Never log token values.
TG_TOKEN = os.getenv("LEBXDBOT_TOKEN", "").strip()
TG_CHAT = (os.getenv("CHAT_ID") or os.getenv("LETTERBOXD_CHAT_ID") or "").strip()
PROGRESS_EVERY = max(1, int(os.getenv("LETTERBOXD_PROGRESS_EVERY", "25") or "25"))
PROGRESS_MIN_SEC = max(5.0, float(os.getenv("LETTERBOXD_PROGRESS_MIN_SEC", "45") or "45"))
# Director, actor, and studio watch charts use the wizard threshold (min_rated)
# as their hit floor.


def format_genre_progress(done, total):
    """User-facing progress: unique titles enriched so far / total (genres, countries, people…)."""
    d = max(0, int(done))
    t = max(0, int(total))
    return f"Loading TMDB details: {d}/{t}…"


APP_PROGRESS_ORIGIN = os.getenv("LETTERBOXD_APP_ORIGIN", "https://t2t-box.prtndz.workers.dev").rstrip("/")
APP_PROGRESS_JOB = (os.getenv("JOB_ID") or os.getenv("INPUT_JOB_ID") or "").strip()
APP_PROGRESS_ON = os.getenv("LETTERBOXD_APP", "").strip() == "true"


class AppProgress:
    """Mini App bar: the same TMDB counts, posted to the Worker. Chat copy stays on TelegramProgress."""

    def __init__(self):
        self.token = TG_TOKEN
        self.job_id = APP_PROGRESS_JOB
        self.enabled = bool(APP_PROGRESS_ON and self.token and self.job_id)
        self.last_sent_at = 0.0
        self.last_done = -1

    def update(self, done, total, force=False):
        if not self.enabled:
            return
        d = max(0, int(done))
        t = max(0, int(total))
        now = time.time()
        if not force and d == self.last_done:
            return
        if not force and self.last_done >= 0:
            elapsed = now - self.last_sent_at
            # Mini App: post often enough that the count on screen keeps moving.
            if elapsed < 2 and not (t > 0 and d >= t):
                return
        message = f"{self.job_id}\ntmdb\n{d}\n{t}"
        mac = hmac.new(self.token.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).hexdigest()
        body = json.dumps({"jobId": self.job_id, "step": "tmdb", "done": d, "total": t, "mac": mac}).encode("utf-8")
        req = urllib.request.Request(
            f"{APP_PROGRESS_ORIGIN}/lebxd/app/progress",
            data=body,
            headers={"content-type": "application/json", "User-Agent": "LetterboxdGenreCharts/1.0"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                resp.read()
            self.last_sent_at = now
            self.last_done = d
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, json.JSONDecodeError):
            return


def report_app_step(step, done=0, total=0):
    if not APP_PROGRESS_ON or not TG_TOKEN or not APP_PROGRESS_JOB:
        return
    d = max(0, int(done))
    t = max(d, int(total))
    message = f"{APP_PROGRESS_JOB}\n{step}\n{d}\n{t}"
    mac = hmac.new(TG_TOKEN.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).hexdigest()
    body = json.dumps({"jobId": APP_PROGRESS_JOB, "step": step, "done": d, "total": t, "mac": mac}).encode("utf-8")
    req = urllib.request.Request(
        f"{APP_PROGRESS_ORIGIN}/lebxd/app/progress",
        data=body,
        headers={"content-type": "application/json", "User-Agent": "LetterboxdGenreCharts/1.0"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            resp.read()
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, json.JSONDecodeError):
        return


class TelegramProgress:
    """One progress message in the requesting chat; prefer editMessageText."""

    def __init__(self, token, chat_id):
        self.token = (token or "").strip()
        self.chat_id = str(chat_id or "").strip()
        self.message_id = None
        self.last_sent_at = 0.0
        self.last_text = ""
        self.enabled = bool(self.token and self.chat_id)

    def _call(self, method, payload):
        if not self.enabled:
            return None
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{self.token}/{method}",
            data=body,
            headers={
                "content-type": "application/json",
                "User-Agent": "LetterboxdGenreCharts/1.0",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, json.JSONDecodeError):
            return None

    def update(self, done, total, force=False):
        if not self.enabled:
            return
        text = format_genre_progress(done, total)
        now = time.time()
        if not force and text == self.last_text:
            return
        if not force and self.message_id is not None:
            elapsed = now - self.last_sent_at
            on_step = (int(done) % PROGRESS_EVERY == 0) or (int(total) > 0 and int(done) >= int(total))
            on_timer = elapsed >= PROGRESS_MIN_SEC
            if not on_step and not on_timer:
                return
            # Debounce rapid cache-only steps that still hit PROGRESS_EVERY.
            if on_step and not on_timer and elapsed < 5:
                return
        if self.message_id is None:
            data = self._call(
                "sendMessage",
                {
                    "chat_id": self.chat_id,
                    "text": text,
                    "link_preview_options": {"is_disabled": True},
                },
            )
            if data and data.get("ok") and data.get("result"):
                self.message_id = data["result"].get("message_id")
                self.last_sent_at = now
                self.last_text = text
            return
        data = self._call(
            "editMessageText",
            {
                "chat_id": self.chat_id,
                "message_id": self.message_id,
                "text": text,
                "link_preview_options": {"is_disabled": True},
            },
        )
        if data and data.get("ok"):
            self.last_sent_at = now
            self.last_text = text
        elif data and not data.get("ok"):
            # Message unchanged / flood — ignore; fall back to a new message only if edit is gone.
            desc = str((data or {}).get("description") or "")
            if "message is not modified" in desc.lower():
                self.last_text = text
                self.last_sent_at = now

    def finish(self, text):
        if not self.enabled:
            return
        final = str(text or "").strip()
        if not final:
            return
        if self.message_id is None:
            self._call(
                "sendMessage",
                {
                    "chat_id": self.chat_id,
                    "text": final,
                    "link_preview_options": {"is_disabled": True},
                },
            )
            return
        data = self._call(
            "editMessageText",
            {
                "chat_id": self.chat_id,
                "message_id": self.message_id,
                "text": final,
                "link_preview_options": {"is_disabled": True},
            },
        )
        if not (data and data.get("ok")):
            self._call(
                "sendMessage",
                {
                    "chat_id": self.chat_id,
                    "text": final,
                    "link_preview_options": {"is_disabled": True},
                },
            )


def public_error(err):
    """A TMDB failure in fixed words. Run logs are public, and an error text can hold the
    request URL, which holds the film title."""
    if isinstance(err, urllib.error.HTTPError):
        return f"HTTP {err.code}"
    return type(err).__name__


REQUESTS = Counter()  # every request sent to TMDB, repeats included


def request_json(url):
    req = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {TOKEN}",
        "accept": "application/json",
        "User-Agent": "LetterboxdGenreCharts/1.0"
    })
    for attempt in range(5):
        REQUESTS["sent"] += 1
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 429 or 500 <= e.code < 600:
                time.sleep(2 + attempt * 2)
                continue
            raise
        except (urllib.error.URLError, TimeoutError):
            time.sleep(2 + attempt * 2)
    raise RuntimeError("TMDB request failed after retries")

def year_of_release(result):
    date = result.get("release_date", "")
    try:
        return int(date[:4])
    except (ValueError, TypeError):
        return None


def empty_tmdb_entry():
    return {
        "tmdb_id": None,
        "genres": [],
        "countries": [],
        "companies": [],
        "original_language": "",
        "directors": [],
        "cast": [],
        "deep": True,
    }


def has_every_part(details):
    """False when TMDB left a part out of its answer, so the film is asked for again next time."""
    credits = details.get("credits") or {}
    parts = [details.get(f) for f in ("genres", "production_countries", "production_companies")]
    return all(isinstance(part, list) for part in (*parts, credits.get("cast"), credits.get("crew")))


def extract_deep_fields(details):
    """Pull countries/companies/language + credits from movie details (+ append credits)."""
    countries = [
        c.get("name") for c in (details.get("production_countries") or []) if c.get("name")
    ]
    companies = [
        c.get("name") for c in (details.get("production_companies") or []) if c.get("name")
    ]
    original_language = str(details.get("original_language") or "").strip()
    credits = details.get("credits") or {}
    directors = [
        p.get("name")
        for p in (credits.get("crew") or [])
        if p.get("job") == "Director" and p.get("name")
    ]
    # Dedupe directors while preserving order.
    seen_dir = set()
    directors_unique = []
    for name in directors:
        if name in seen_dir:
            continue
        seen_dir.add(name)
        directors_unique.append(name)
    cast = [
        p.get("name")
        for p in (credits.get("cast") or [])[:CAST_TOP_BILLED]
        if p.get("name")
    ]
    return {
        "genres": [g["name"] for g in (details.get("genres") or []) if g.get("name")],
        "tmdb_title": details.get("title") or "",
        "tmdb_release_year": year_of_release(details),
        "countries": countries,
        "companies": companies,
        "original_language": original_language,
        "directors": directors_unique,
        "cast": cast,
        "cast_top": CAST_TOP_BILLED,
        "deep": has_every_part(details),
    }


def cache_needs_deep(entry):
    """True when cache hit lacks deep TMDB fields (or credits never fetched)."""
    if not entry or not isinstance(entry, dict):
        return True
    if not entry.get("tmdb_id"):
        # Negative/empty cache — treat as complete enough.
        return False
    if entry.get("deep"):
        return False
    # Legacy genre-only entries need one details+credits refresh.
    return True


def fetch_movie_deep(tmdb_id):
    """One TMDB call: movie details with credits appended."""
    url = f"{BASE}/movie/{int(tmdb_id)}?{urllib.parse.urlencode({'append_to_response': 'credits'})}"
    return request_json(url)


def find_tmdb(name, year, cache, keep=None):
    """The film from the cache, else from TMDB: a search, then its details with credits.

    keep(key, film) gets every full answer, film None when TMDB has no such film. A failed
    request raises and leaves no trace in the cache, because it does not mean "not found".
    """
    key = f"{name}|||{int(year) if pd.notna(year) else ''}"
    existing = cache.get(key)
    if existing is not None and not cache_needs_deep(existing):
        return existing

    if existing and existing.get("tmdb_id"):
        # The id is known and only the details are missing.
        found = {"id": existing["tmdb_id"], "title": existing.get("tmdb_title") or ""}
    else:
        params = {"query": name, "include_adult": "true"}
        if pd.notna(year):
            params["year"] = int(year)
        data = request_json(BASE + "/search/movie?" + urllib.parse.urlencode(params))
        results = data.get("results")
        if not isinstance(results, list):
            raise ValueError("TMDB search answer has no result list")
        if not results:
            cache[key] = empty_tmdb_entry()
            if keep:
                keep(key, None)
            return cache[key]

        target_year = int(year) if pd.notna(year) else None

        # Prefer exact year; then closest year; then most popular result.
        def score(r):
            ry = year_of_release(r)
            exact = 1 if target_year is not None and ry == target_year else 0
            distance = abs(ry - target_year) if target_year is not None and ry is not None else 9999
            return (exact, -distance, r.get("popularity", 0))

        found = max(results, key=score)

    film = extract_deep_fields(fetch_movie_deep(found["id"]))
    out = {
        "tmdb_id": found["id"],
        **film,
        "tmdb_title": film["tmdb_title"] or found.get("title") or "",
        "genres": film["genres"] or (existing or {}).get("genres") or [],
    }
    cache[key] = out
    if keep and out["deep"]:
        keep(key, out)
    time.sleep(0.12)
    return out


def save_cache(cache):
    CACHE_PATH.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")


def _mean_from_stats(st) -> float | None:
    """Full-precision mean in 0.5–5 space (rating_sum / rating_n).

    Do not round here — display scaling multiplies then formats to 2dp.
    """
    rated = int(st.get("rated") or 0)
    rating_n = int(st.get("rating_n") or 0) or rated
    if not rating_n:
        return None
    try:
        return float(st["rating_sum"]) / rating_n
    except (TypeError, ValueError, ZeroDivisionError, KeyError):
        return None


def _rank_named(
    stats,
    min_count=1,
    limit=8,
    by_avg=False,
    min_rated=None,
    ascending=False,
):
    """stats: name -> {count, rating_sum, rated[, rating_n]}.

    Count tops use min_count on watch hits.
    Rating tops require unique rated films ≥ min_rated (inclusive); omit failures.
    `rated` must be unique-film count (Name+Year), not diary rows — even when
    include_rewatch_in_averages multiplies rating_sum / rating_n.
    ascending=True on by_avg → worst averages first («ниже оценка»).
    """
    rows = []
    for name, st in stats.items():
        count = int(st.get("count") or 0)
        rated = int(st.get("rated") or 0)
        if by_avg:
            if not passes_rated_threshold(rated, min_rated=min_rated):
                continue
        elif count < min_count:
            continue
        avg = _mean_from_stats(st)
        liked_count = int(st.get("liked") or 0)
        like_src = st.get("_all_keys")
        if like_src is None:
            like_src = st.get("_keys")
        if not liked_count and like_src is not None and st.get("_liked_keys") is not None:
            liked_count = count_liked_among_keys(like_src, st.get("_liked_keys") or ())
        reviewed_count = int(st.get("reviewed") or 0)
        review_src = st.get("_all_keys")
        if review_src is None:
            review_src = st.get("_keys")
        if (
            not reviewed_count
            and review_src is not None
            and st.get("_reviewed_keys") is not None
        ):
            reviewed_count = count_reviewed_among_keys(
                review_src, st.get("_reviewed_keys") or ()
            )
        key_src = st.get("_all_keys") or st.get("_keys") or ()
        film_keys = tuple(str(k) for k in key_src if k is not None and str(k))
        rows.append(
            {
                "name": name,
                "count": count,
                "avg": avg,
                "rated": rated,
                "liked_count": liked_count,
                "reviewed_count": reviewed_count,
                "film_keys": film_keys,
            }
        )
    if by_avg:
        if ascending:
            rows.sort(
                key=lambda r: (
                    r["avg"] if r["avg"] is not None else 99,
                    -r["rated"],
                    r["name"],
                )
            )
        else:
            rows.sort(
                key=lambda r: (
                    -(r["avg"] if r["avg"] is not None else -1),
                    -r["rated"],
                    r["name"],
                )
            )
    else:
        rows.sort(
            key=lambda r: (-r["count"], -(r["avg"] if r["avg"] is not None else -1), r["name"])
        )
    return rows[:limit]


def _qualifying_rated_n(stats, min_rated=MIN_RATED_FOR_TOP) -> int:
    """How many entities pass the unique-rated gate (before top-M slice)."""
    n = 0
    for st in stats.values():
        if passes_rated_threshold(int(st.get("rated") or 0), min_rated=min_rated):
            n += 1
    return n


def _rating_lookup(stats) -> dict:
    """name → (mean, unique rated films), including entities under the gate."""
    out = {}
    for name, st in stats.items():
        rated = int(st.get("rated") or 0)
        out[name] = (_mean_from_stats(st), rated)
    return out


def _paired_ranks(
    stats,
    min_count,
    limit_count=TOP_N_DEFAULT,
    limit_rating=TOP_N_DEFAULT,
    min_rated=MIN_RATED_FOR_TOP,
    *,
    force_worst: bool = False,
):
    """Count top + best rating top + worst rating top (rated ≥ min_rated).

    Anti-rating («ниже оценка») is omitted unless ≥ limit_rating entities qualify —
    no short worst lists (M ≈ top size). ``force_worst`` (Top review on) lifts
    that full-slate gate so lower-rating charts still emit.
    """
    by_count = _rank_named(stats, min_count=min_count, limit=limit_count, by_avg=False)
    by_rating = _rank_named(
        stats,
        min_count=1,
        limit=limit_rating,
        by_avg=True,
        min_rated=min_rated,
        ascending=False,
    )
    by_rating_worst: list = []
    if force_worst or _qualifying_rated_n(stats, min_rated=min_rated) >= limit_rating:
        by_rating_worst = _rank_named(
            stats,
            min_count=1,
            limit=limit_rating,
            by_avg=True,
            min_rated=min_rated,
            ascending=True,
        )
    return by_count, by_rating, by_rating_worst


def _cache_key(row):
    return f"{row['Name']}|||{int(row['Year']) if pd.notna(row['Year']) else ''}"


def _assign_engagement_from_catalog_keys(stats, liked, reviewed) -> None:
    """Count unique likes and reviews among every catalog film, rated or not."""
    liked_set = set(liked or ())
    reviewed_set = set(reviewed or ())
    for st in stats.values():
        keys = st.get("_all_keys")
        if keys is None:
            continue
        st["liked"] = count_liked_among_keys(keys, liked_set)
        st["reviewed"] = count_reviewed_among_keys(keys, reviewed_set)


def aggregate_person_stats(
    catalog,
    cache,
    film_ratings=None,
    diary=None,
    watched_only=None,
    *,
    top_n=TOP_N_DEFAULT,
    min_rated=MIN_RATED_FOR_TOP,
    include_usa=True,
    include_english=True,
    liked_keys=None,
    reviewed_keys=None,
    force_worst: bool = False,
):
    """Catalog counts (diary∪watched); avgs from ratings.csv ∪ diary joined to catalog."""
    liked = set(liked_keys or ())
    reviewed = set(reviewed_keys or ())
    blank = {"count": 0, "rating_sum": 0.0, "rated": 0, "rating_n": 0, "liked": 0, "reviewed": 0}
    countries = defaultdict(lambda: dict(blank))
    directors = defaultdict(lambda: dict(blank))
    actors = defaultdict(lambda: dict(blank))
    languages = defaultdict(lambda: dict(blank))
    companies = defaultdict(lambda: dict(blank))

    def bump_count(bucket, name, film_key=None):
        if not name:
            return
        st = bucket[name]
        st["count"] += 1
        if film_key:
            st.setdefault("_all_keys", set()).add(str(film_key))

    def bump_rating(bucket, name, rating, film_key):
        if not name:
            return
        if rating is None or (isinstance(rating, float) and np.isnan(rating)):
            return
        try:
            r = float(rating)
        except (TypeError, ValueError):
            return
        if r <= 0:
            return
        st = bucket[name]
        st["rating_sum"] += r
        st["rating_n"] = int(st.get("rating_n") or 0) + 1
        keys = st.setdefault("_keys", set())
        key = str(film_key or "")
        if key not in keys:
            keys.add(key)
            st["rated"] += 1

    def apply_meta(buckets_fn, row, meta):
        for c in meta.get("countries") or []:
            if include_usa or not is_usa_country(c):
                buckets_fn(countries, c, row)
        for d in meta.get("directors") or []:
            buckets_fn(directors, d, row)
        for a in meta.get("cast") or []:
            buckets_fn(actors, a, row)
        for co in meta.get("companies") or []:
            buckets_fn(companies, co, row)
        lang = (meta.get("original_language") or "").strip()
        if lang and (include_english or not is_english_language(lang)):
            buckets_fn(languages, lang, row)

    # Counts: diary viewings + watched-only films (catalog).
    for _, row in catalog.iterrows():
        meta = cache.get(_cache_key(row)) or {}
        film_key = _cache_key(row)

        def count_only(bucket, name, _row, _fk=film_key):
            bump_count(bucket, name, _fk)

        apply_meta(count_only, row, meta)

    if film_ratings is None:
        from letterboxd_export import merged_film_ratings

        film_ratings = merged_film_ratings(None, diary if diary is not None else catalog)
    rated_rows = ratings_for_catalog(catalog, film_ratings)
    for _, row in rated_rows.iterrows():
        meta = cache.get(_cache_key(row)) or {}
        rating = row.get("Rating")
        film_key = row.get("_film_key") if hasattr(row, "get") else None
        if not film_key:
            film_key = _cache_key(row)

        def rating_only(bucket, name, _row):
            bump_rating(bucket, name, rating, film_key)

        apply_meta(rating_only, row, meta)

    for bucket in (countries, directors, actors, languages, companies):
        _assign_engagement_from_catalog_keys(bucket, liked, reviewed)

    # Catalog hits (diary rows plus one watched-only film) ≥ T for a person or
    # studio count list. Countries and languages stay at one hit. Rating lists
    # still require unique rated films ≥ T, not this hit count.
    watch_min = int(min_rated)
    countries_c, countries_r, countries_w = _paired_ranks(
        countries,
        min_count=1,
        limit_count=top_n,
        limit_rating=top_n,
        min_rated=min_rated,
        force_worst=force_worst,
    )
    directors_c, directors_r, directors_w = _paired_ranks(
        directors,
        min_count=watch_min,
        limit_count=top_n,
        limit_rating=top_n,
        min_rated=min_rated,
        force_worst=force_worst,
    )
    actors_c, actors_r, actors_w = _paired_ranks(
        actors,
        min_count=watch_min,
        limit_count=top_n,
        limit_rating=top_n,
        min_rated=min_rated,
        force_worst=force_worst,
    )
    languages_c, languages_r, languages_w = _paired_ranks(
        languages,
        min_count=1,
        limit_count=top_n,
        limit_rating=top_n,
        min_rated=min_rated,
        force_worst=force_worst,
    )
    companies_c, companies_r, companies_w = _paired_ranks(
        companies,
        min_count=watch_min,
        limit_count=top_n,
        limit_rating=top_n,
        min_rated=min_rated,
        force_worst=force_worst,
    )
    return {
        "countries": countries_c,
        "countries_by_rating": countries_r,
        "countries_by_rating_worst": countries_w,
        "directors": directors_c,
        "directors_by_rating": directors_r,
        "directors_by_rating_worst": directors_w,
        "actors": actors_c,
        "actors_by_rating": actors_r,
        "actors_by_rating_worst": actors_w,
        "languages": languages_c,
        "languages_by_rating": languages_r,
        "languages_by_rating_worst": languages_w,
        "companies": companies_c,
        "companies_by_rating": companies_r,
        "companies_by_rating_worst": companies_w,
        "avg_maps": {
            "countries": _rating_lookup(countries),
            "directors": _rating_lookup(directors),
            "cast": _rating_lookup(actors),
            "languages": _rating_lookup(languages),
            "companies": _rating_lookup(companies),
        },
    }


def rank_genres(
    catalog,
    film_ratings=None,
    diary=None,
    watched_only=None,
    limit_count=TOP_N_DEFAULT,
    limit_rating=TOP_N_DEFAULT,
    min_rated=MIN_RATED_FOR_TOP,
    liked_keys=None,
    reviewed_keys=None,
    force_worst: bool = False,
):
    """Genre tops: catalog hits; avg from ratings.csv ∪ diary joined to catalog."""
    liked = set(liked_keys or ())
    reviewed = set(reviewed_keys or ())
    stats = defaultdict(
        lambda: {"count": 0, "rating_sum": 0.0, "rated": 0, "rating_n": 0, "liked": 0, "reviewed": 0}
    )
    for _, row in catalog.iterrows():
        film_key = _cache_key(row)
        for g in row.get("Genre list") or []:
            if g:
                stats[g]["count"] += 1
                stats[g].setdefault("_all_keys", set()).add(film_key)
    if film_ratings is None:
        from letterboxd_export import merged_film_ratings

        film_ratings = merged_film_ratings(None, diary if diary is not None else catalog)
    rated_rows = ratings_for_catalog(catalog, film_ratings)
    # Map Name+Year → Genre list from catalog (already TMDB-enriched).
    genre_by_key = {}
    if "Genre list" in catalog.columns:
        for _, crow in catalog.drop_duplicates(subset=["Name", "Year"]).iterrows():
            genre_by_key[_cache_key(crow)] = crow.get("Genre list") or []
    for _, row in rated_rows.iterrows():
        rating = row.get("Rating")
        try:
            r = float(rating)
        except (TypeError, ValueError):
            continue
        if not (r > 0):
            continue
        film_key = row.get("_film_key") if hasattr(row, "get") else None
        if not film_key:
            film_key = _cache_key(row)
        film_key = str(film_key)
        genres = row.get("Genre list") or genre_by_key.get(_cache_key(row)) or []
        for g in genres:
            if not g:
                continue
            st = stats[g]
            st["rating_sum"] += r
            st["rating_n"] = int(st.get("rating_n") or 0) + 1
            keys = st.setdefault("_keys", set())
            if film_key not in keys:
                keys.add(film_key)
                st["rated"] += 1
    _assign_engagement_from_catalog_keys(stats, liked, reviewed)
    by_count, by_rating, by_rating_worst = _paired_ranks(
        stats,
        min_count=1,
        limit_count=limit_count,
        limit_rating=limit_rating,
        min_rated=min_rated,
        force_worst=force_worst,
    )
    total_hits = sum(int(st["count"]) for st in stats.values()) or 1
    for row in by_count:
        row["pct"] = round(100.0 * row["count"] / total_hits, 1)
    return by_count, by_rating, by_rating_worst, _rating_lookup(stats)


def _cache_meta_for_row(row, cache):
    key = f"{row['Name']}|||{int(row['Year']) if pd.notna(row['Year']) else ''}"
    return cache.get(key) or {}


def _release_year_values(row, meta) -> list[str]:
    """Release-year strings for search matching (Letterboxd Year + TMDB year)."""
    values: list[str] = []
    year = row.get("Year") if hasattr(row, "get") else row["Year"] if "Year" in row else None
    if year is not None and str(year).strip() != "" and pd.notna(year):
        try:
            values.append(str(int(year)))
        except (TypeError, ValueError):
            values.append(str(year).strip())
    tmdb_year = (meta or {}).get("tmdb_release_year")
    if tmdb_year is not None and str(tmdb_year).strip() != "":
        try:
            text = str(int(tmdb_year))
        except (TypeError, ValueError):
            text = str(tmdb_year).strip()
        if text not in values:
            values.append(text)
    return values


def film_search_match_sites(meta, release_year_values, keyword: str) -> list[str]:
    """Ordered match-site labels for one film metadata blob and one keyword."""
    entry = meta if isinstance(meta, dict) else {}
    lang_code = str(entry.get("original_language") or "").strip()
    lang_values: list[str] = []
    if lang_code:
        lang_values.append(lang_code)
        label = display_lang(lang_code)
        if label and label.casefold() != lang_code.casefold():
            lang_values.append(label)
    checks = {
        "genre": entry.get("genres") or [],
        "director": entry.get("directors") or [],
        "actor": entry.get("cast") or [],
        "studio": entry.get("companies") or [],
        "country": entry.get("countries") or [],
        "language": lang_values,
        "year": list(release_year_values or ()),
    }
    return [
        field
        for field in SEARCH_MATCH_FIELDS
        if field_values_match_keyword(checks[field], keyword)
    ]


def format_search_rating_slot(value, *, scale: int = 5) -> str:
    """Star value for one watch slot, or em dash when missing (same as chart tips)."""
    if value is None:
        return "—"
    try:
        if pd.isna(value):
            return "—"
    except (TypeError, ValueError):
        pass
    try:
        num = float(value)
    except (TypeError, ValueError):
        return "—"
    if not (num > 0):
        return "—"
    return format_rating_compact(num, scale=scale)


def ratings_csv_lookup(ratings_csv) -> dict[str, float]:
    """Name|||Year → rating from ratings.csv only (one value per film)."""
    if ratings_csv is None or getattr(ratings_csv, "empty", True):
        return {}
    if "Rating" not in ratings_csv.columns:
        return {}
    work = ratings_csv[ratings_csv["Rating"].notna()].copy()
    if work.empty:
        return {}
    work = work.copy()
    work["_film_key"] = film_name_year_key(work)
    out: dict[str, float] = {}
    for _, row in work.iterrows():
        key = str(row["_film_key"])
        if key in out:
            continue
        try:
            out[key] = float(row["Rating"])
        except (TypeError, ValueError):
            continue
    return out


def watch_rating_slots_for_film(
    name, year, diary, ratings_by_key, *, scale: int = 5
) -> list[str]:
    """One rating/dash per watch for this Name+Year.

    Diary rows (scoped to the run): oldest→newest by Watched Date (stable
    mergesort, same spirit as latest-rated helpers). Per slot: that row's
    Rating if set, else ratings.csv for the film, else ``—``.

    No diary rows (watched-only / ratings-only catalog entry): exactly one
    slot — ratings.csv if present, else ``—``. Do not add a watched.csv slot
    on top of diary rows.
    """
    key_year = ""
    if year is not None and str(year).strip() != "":
        try:
            key_year = str(int(year))
        except (TypeError, ValueError):
            key_year = str(year).strip()
    film_key = f"{str(name or '').strip()}|||{key_year}"
    fallback = None
    if isinstance(ratings_by_key, dict) and film_key in ratings_by_key:
        fallback = ratings_by_key[film_key]

    subset = None
    if diary is not None and not getattr(diary, "empty", True):
        work = diary.copy()
        work["_film_key"] = film_name_year_key(work)
        subset = work[work["_film_key"] == film_key]
        if not subset.empty and "Watched Date" in subset.columns:
            subset = subset.sort_values("Watched Date", kind="mergesort", na_position="last")

    if subset is not None and not subset.empty:
        slots: list[str] = []
        for _, row in subset.iterrows():
            rating = row.get("Rating") if hasattr(row, "get") else row["Rating"]
            if rating is not None and pd.notna(rating):
                slots.append(format_search_rating_slot(rating, scale=scale))
            elif fallback is not None:
                slots.append(format_search_rating_slot(fallback, scale=scale))
            else:
                slots.append("—")
        return slots

    if fallback is not None:
        return [format_search_rating_slot(fallback, scale=scale)]
    return ["—"]


def build_search_keyword_lists(
    catalog,
    cache,
    keywords,
    *,
    diary=None,
    ratings_csv=None,
    liked_films=None,
    reviewed_films=None,
    rating_scale: int = 5,
) -> list[dict]:
    """Film lists per search keyword over the same catalog the charts use.

    Each entry: ``{keyword, films: [{name, year, matched: [...], ratings: [...],
    liked: bool, reviewed: bool}]}``.
    ``ratings`` has one value per watch (diary order oldest→newest, or one
    watched-only slot). ``liked`` / ``reviewed`` are True when Name+Year appears
    in likes/films.csv / reviews.csv. Films are unique Name+Year, sorted by year
    then name. Empty keywords → [].
    """
    words = [str(w).strip() for w in (keywords or ()) if str(w).strip()]
    if not words or catalog is None or getattr(catalog, "empty", True):
        return []
    ratings_by_key = ratings_csv_lookup(ratings_csv)
    liked_keys = liked_film_keys(liked_films) if not isinstance(liked_films, (set, frozenset)) else set(liked_films)
    reviewed_keys = (
        reviewed_film_keys(reviewed_films)
        if not isinstance(reviewed_films, (set, frozenset))
        else set(reviewed_films)
    )
    films = catalog.drop_duplicates(subset=["Name", "Year"]).copy()
    rows = []
    for _, row in films.iterrows():
        name = str(row.get("Name") or "").strip()
        if not name:
            continue
        year_raw = row.get("Year")
        year_int = None
        if year_raw is not None and pd.notna(year_raw):
            try:
                year_int = int(year_raw)
            except (TypeError, ValueError):
                year_int = None
        meta = _cache_meta_for_row(row, cache)
        year_values = _release_year_values(row, meta)
        key_year = "" if year_int is None else str(year_int)
        film_key = f"{name}|||{key_year}"
        rows.append(
            {
                "name": name,
                "year": year_int,
                "meta": meta,
                "year_values": year_values,
                "ratings": watch_rating_slots_for_film(name, year_int, diary, ratings_by_key, scale=rating_scale),
                "liked": film_key in liked_keys,
                "reviewed": film_key in reviewed_keys,
            }
        )
    rows.sort(
        key=lambda item: (
            item["year"] is None,
            item["year"] if item["year"] is not None else 0,
            item["name"].casefold(),
        )
    )
    out = []
    for word in words:
        matched_films = []
        for item in rows:
            sites = film_search_match_sites(item["meta"], item["year_values"], word)
            if not sites:
                continue
            matched_films.append(
                {
                    "name": item["name"],
                    "year": item["year"],
                    "matched": sites,
                    "ratings": list(item["ratings"]),
                    "liked": bool(item["liked"]),
                    "reviewed": bool(item["reviewed"]),
                }
            )
        out.append({"keyword": word, "films": matched_films})
    return out


def write_search_keyword_lists(path: Path, lists) -> None:
    payload = {"search_keywords": list(lists or [])}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def chart_watches_by_country(
    diary, cache, path: Path, top_n: int = TOP_N_DEFAULT, *, catalog=None
) -> bool:
    """Stacked horizontal bars: top countries by watches, color = watch year."""
    footer = "Source: Letterboxd diary/watched + TMDB metadata"

    def names_for_row(row):
        return list(_cache_meta_for_row(row, cache).get("countries") or [])

    return chart_diary_entity_stacked(
        diary,
        path,
        names_for_row=names_for_row,
        title="Countries of origin — color is watch year",
        top_n=top_n,
        min_count=1,
        footer=footer,
        catalog=catalog,
    )


def _filter_entity_names(
    field,
    names,
    *,
    include_usa=True,
    include_english=True,
    include_drama=True,
    include_comedy=True,
):
    kept = []
    for name in names or []:
        if not name:
            continue
        if field == "countries" and not include_usa and is_usa_country(name):
            continue
        if field == "languages" and not include_english and is_english_language(name):
            continue
        if field == "genres" and not include_drama and is_drama_genre(name):
            continue
        if field == "genres" and not include_comedy and is_comedy_genre(name):
            continue
        kept.append(name)
    return kept


def _filter_genre_names(names, *, include_drama=True, include_comedy=True):
    return _filter_entity_names(
        "genres",
        names,
        include_drama=include_drama,
        include_comedy=include_comedy,
    )


def chart_deep_count_tops(
    diary,
    cache,
    paths: dict,
    *,
    catalog=None,
    top_n=TOP_N_DEFAULT,
    min_rated=MIN_RATED_FOR_TOP,
    avg_maps=None,
    include_usa=True,
    include_english=True,
    include_drama=True,
    include_comedy=True,
    exclude_keywords=(),
    liked_keys=None,
    reviewed_keys=None,
    reviewed_films=None,
    show_top_review: bool = False,
    rating_scale: int = 5,
) -> dict:
    """Watch-year stacked count charts for TMDB deep entities.

    Counts use catalog hits (diary rows + one watched-only film), matching
    ``genre_summary`` JSON lists. Undated catalog rows stack under ``No date``.
    Director, actor, and studio bars need hits ≥ min_rated (wizard threshold T).
    Genres, countries, and languages stay at one hit. The colored mean still
    needs unique rated films ≥ T.
    """
    footer = "Source: Letterboxd diary/watched + TMDB metadata"
    made = {}
    maps = avg_maps or {}
    watch_min = int(min_rated)

    def names(field, *, filtered: bool = True):
        def _fn(row):
            meta = _cache_meta_for_row(row, cache)
            if field == "languages":
                lang = (meta.get("original_language") or "").strip()
                raw = [lang] if lang else []
            elif field == "cast":
                raw = list(meta.get("cast") or [])
            else:
                raw = list(meta.get(field) or [])
            if not filtered:
                return [n for n in raw if n]
            return _filter_entity_names(
                field,
                raw,
                include_usa=include_usa,
                include_english=include_english,
                include_drama=include_drama,
                include_comedy=include_comedy,
            )

        return _fn

    need_unfiltered = show_top_review and (
        not include_usa or not include_english or not include_drama or not include_comedy
    )

    specs = [
        (
            "watches_by_genre",
            "genres",
            "Genres — color is watch year",
            top_n,
            1,
            None,
        ),
        (
            "watches_by_country",
            "countries",
            "Countries of origin — color is watch year",
            top_n,
            1,
            None,
        ),
        (
            "watches_by_director",
            "directors",
            "Directors — color is watch year",
            top_n,
            watch_min,
            None,
        ),
        (
            "watches_by_actor",
            "cast",
            "Actors (top-billed) — color is watch year",
            top_n,
            watch_min,
            None,
        ),
        (
            "watches_by_language",
            "languages",
            "Original language — color is watch year",
            top_n,
            1,
            display_lang,
        ),
        (
            "watches_by_studio",
            "companies",
            "Studios — color is watch year",
            top_n,
            watch_min,
            None,
        ),
    ]
    for key, field, title, top_n, min_count, label_fn in specs:
        path = paths.get(key)
        if not path:
            continue

        unfiltered_fn = None
        if field == "genres":
            # Diary Genre list (TMDB) — same stacked count family as countries/actors.
            def genre_names(
                row,
                _cache=cache,
                _include_drama=include_drama,
                _include_comedy=include_comedy,
            ):
                gl = row.get("Genre list")
                if isinstance(gl, (list, tuple)) and gl:
                    raw = [str(g) for g in gl if g]
                else:
                    raw = list(_cache_meta_for_row(row, _cache).get("genres") or [])
                return _filter_genre_names(
                    raw, include_drama=_include_drama, include_comedy=_include_comedy
                )

            names_for_row = genre_names
            if need_unfiltered:

                def genre_names_all(row, _cache=cache):
                    gl = row.get("Genre list")
                    if isinstance(gl, (list, tuple)) and gl:
                        return [str(g) for g in gl if g]
                    return list(_cache_meta_for_row(row, _cache).get("genres") or [])

                unfiltered_fn = genre_names_all
        else:
            names_for_row = names(field)
            if need_unfiltered:
                unfiltered_fn = names(field, filtered=False)

        # Country also exposed via chart_watches_by_country for back-compat.
        made[key] = chart_diary_entity_stacked(
            diary,
            Path(path),
            names_for_row=names_for_row,
            title=title,
            top_n=top_n,
            min_count=min_count,
            label_fn=label_fn,
            footer=footer,
            avg_by_name=maps.get(field),
            min_rated=min_rated,
            exclude_keywords=exclude_keywords,
            liked_keys=liked_keys,
            reviewed_keys=reviewed_keys,
            catalog=catalog,
            names_for_row_unfiltered=unfiltered_fn,
            reviewed_films=reviewed_films,
            show_top_review=show_top_review,
            rating_scale=rating_scale,
        )
    return made


def chart_deep_rating_tops(
    deep: dict,
    paths: dict,
    *,
    top_n=TOP_N_DEFAULT,
    min_rated=MIN_RATED_FOR_TOP,
    allow_short_worst: bool = False,
    reviewed_films=None,
    show_top_review: bool = False,
    film_ratings=None,
    liked_keys=None,
    rating_scale: int = 5,
) -> dict:
    """Blue→green→red horizontal avg charts for TMDB «выше» + «ниже оценка» tops."""
    footer = "Source: Letterboxd diary/watched + TMDB metadata"
    made = {}
    specs = [
        (
            "average_rating_by_country",
            "countries_by_rating",
            "Countries — higher rating",
            False,
            None,
        ),
        (
            "worst_average_rating_by_country",
            "countries_by_rating_worst",
            "Countries — lower rating",
            True,
            None,
        ),
        (
            "average_rating_by_director",
            "directors_by_rating",
            "Directors — higher rating",
            False,
            None,
        ),
        (
            "worst_average_rating_by_director",
            "directors_by_rating_worst",
            "Directors — lower rating",
            True,
            None,
        ),
        (
            "average_rating_by_actor",
            "actors_by_rating",
            "Actors — higher rating",
            False,
            None,
        ),
        (
            "worst_average_rating_by_actor",
            "actors_by_rating_worst",
            "Actors — lower rating",
            True,
            None,
        ),
        (
            "average_rating_by_language",
            "languages_by_rating",
            "Original language — higher rating",
            False,
            display_lang,
        ),
        (
            "worst_average_rating_by_language",
            "languages_by_rating_worst",
            "Original language — lower rating",
            True,
            display_lang,
        ),
        (
            "average_rating_by_studio",
            "companies_by_rating",
            "Studios — higher rating",
            False,
            None,
        ),
        (
            "worst_average_rating_by_studio",
            "companies_by_rating_worst",
            "Studios — lower rating",
            True,
            None,
        ),
    ]
    for key, src, title, ascending, label_fn in specs:
        path = paths.get(key)
        if not path:
            continue
        made[key] = chart_rating_hbar(
            deep.get(src) or [],
            Path(path),
            title=f"{title} ({rated_gate_phrase(min_rated)})",
            label_fn=label_fn,
            footer=footer,
            limit=top_n,
            ascending=ascending,
            allow_short_worst=allow_short_worst and ascending,
            reviewed_films=reviewed_films,
            show_top_review=show_top_review,
            film_ratings=film_ratings,
            liked_keys=liked_keys,
            rating_scale=rating_scale,
        )
    return made

def _attach_tmdb_columns(frame, cache):
    """Add Genre list / countries / directors from TMDB cache onto a frame."""
    out = frame.copy()

    def get_meta(row):
        key = f"{row['Name']}|||{int(row['Year']) if pd.notna(row['Year']) else ''}"
        return cache.get(key, empty_tmdb_entry())

    metadata = out.apply(get_meta, axis=1)
    out["TMDB ID"] = metadata.apply(lambda x: x.get("tmdb_id"))
    out["TMDB genres"] = metadata.apply(lambda x: ", ".join(x.get("genres", [])))
    out["Genre list"] = metadata.apply(lambda x: x.get("genres", []))
    out["Countries"] = metadata.apply(lambda x: x.get("countries", []))
    out["Directors"] = metadata.apply(lambda x: x.get("directors", []))
    return out


def main():
    if len(sys.argv) < 2:
        print("Usage: python letterboxd_genre_charts.py path/to/letterboxd-export.zip")
        sys.exit(2)
    if not TOKEN:
        print("TMDB_BEARER_TOKEN is not set. Create a Read Access Token under Settings → API on TMDB and set the environment variable.")
        sys.exit(2)

    opts = read_chart_options()
    diary, catalog, watched_only, film_ratings = load_export(
        sys.argv[1],
        date_from=opts.date_from,
        date_to=opts.date_to,
        include_undated=opts.include_undated,
        include_rewatch_in_averages=opts.include_rewatch_in_averages,
    )
    if opts.has_window and diary.empty:
        print("No diary entries with a watch date in the selected range.", file=sys.stderr)
        sys.exit(2)
    cache = json.loads(CACHE_PATH.read_text(encoding="utf-8")) if CACHE_PATH.exists() else {}
    for key, film in saved_films(os.environ).items():
        cache[key] = film or empty_tmdb_entry()
    # Enrich unique titles across diary ∪ watched.
    films = catalog[["Name", "Year"]].drop_duplicates().reset_index(drop=True)
    total = len(films)
    progress = TelegramProgress(TG_TOKEN, TG_CHAT)
    app_progress = AppProgress()
    print(
        f"Enriching {total} unique title and year pairs on TMDB…"
        f" (watched-only: {len(watched_only)}, rated films: {unique_rated_film_count(film_ratings)})"
    )
    progress.update(0, total, force=True)
    app_progress.update(0, total, force=True)
    done = 0
    resolved = 0
    from_cache = failed = 0
    unsaved = False
    for i, row in films.iterrows():
        name, year = row["Name"], row["Year"]
        if not name:
            continue
        key = f"{name}|||{int(year) if pd.notna(year) else ''}"
        try:
            # Always call: fills new titles and upgrades legacy genre-only cache.
            before = REQUESTS["sent"]
            find_tmdb(name, year, cache, keep=lambda *film: keep_new(os.environ, *film))
            asked = REQUESTS["sent"] > before
            from_cache += not asked
            unsaved = unsaved or asked
        except Exception as e:
            print(f"TMDB lookup failed for one film: {public_error(e)}")
            failed += 1
        done += 1
        entry = cache.get(key) or {}
        if entry.get("genres"):
            resolved += 1
        # Progress: unique titles looked up so far / total (Telegram edits one message).
        progress.update(done, total, force=(done >= total))
        app_progress.update(done, total, force=(done >= total))
        if done % 25 == 0:
            if unsaved:
                save_cache(cache)
                unsaved = False
            print(f"  {done}/{total} (with genres {resolved})")
    save_cache(cache)
    progress.update(done, total, force=True)
    app_progress.update(done, total, force=True)
    # ::notice:: also puts the line on the run page. Counts only: the log is public.
    print(
        f"{'::notice::' if os.getenv('GITHUB_ACTIONS') else ''}TMDB cache: {from_cache} of {done} films from the cache, "
        f"{done - from_cache - failed} fetched, {failed} failed. TMDB requests: {REQUESTS['sent']}",
        flush=True,
    )

    diary = _attach_tmdb_columns(diary, cache)
    catalog = _attach_tmdb_columns(catalog, cache)
    watched_only = _attach_tmdb_columns(watched_only, cache) if len(watched_only) else watched_only
    catalog.to_csv("letterboxd_with_genres.csv", index=False)

    unmatched = catalog[catalog["Genre list"].apply(len) == 0][["Name", "Year"]].drop_duplicates()
    unmatched.to_csv("tmdb_unmatched.csv", index=False)

    progress.finish(f"TMDB: {resolved}/{total}. Building charts…")
    app_progress.update(done, total, force=True)

    # Dark theme already applied via apply_dark_chart_theme().
    footer = "Source: Letterboxd diary/watched + TMDB metadata"
    years = sorted(diary["Watched Date"].dt.year.dropna().astype(int).unique())

    # 1) Stacked yearly counts — diary only (need watch year).
    exclude_keywords = tuple(opts.exclude_keywords or ())

    def _chart_genres(genres) -> list[str]:
        return [
            g
            for g in _filter_genre_names(
                genres,
                include_drama=opts.include_drama,
                include_comedy=opts.include_comedy,
            )
            if not label_matches_exclude_keywords(g, exclude_keywords)
        ]

    all_genres_diary = [
        g for genres in diary["Genre list"] for g in _chart_genres(genres)
    ]
    all_genres_catalog = [
        g for genres in catalog["Genre list"] for g in _chart_genres(genres)
    ]
    # One red→violet map for the run (diary ∪ catalog). Subsets keep these hexes.
    genre_colors = genre_spectrum_color_map(
        set(all_genres_diary) | set(all_genres_catalog)
    )
    # The pace charts of the calendar script, split by genre and by country.
    span_start, span_end = resolve_watch_bounds(diary, opts.date_from, opts.date_to)
    pace_window = {"months": opts.pace_months, "span_start": span_start, "span_end": span_end}
    pace_titles = {}
    # Rating tops: catalog counts + ratings.csv ∪ diary (best + worst).
    # (genre_share_by_viewing_year.png removed — not sent to Telegram.)
    # show_likes / show_reviews off → empty sets (omit ♥ / ≡ everywhere).
    # Top review loads reviews.csv for text even when ≡ marks are off.
    liked_films = load_liked_films(sys.argv[1]) if opts.show_likes else None
    liked_keys = liked_film_keys(liked_films)
    reviews_frame = (
        load_reviewed_films(sys.argv[1])
        if (opts.show_reviews or opts.show_top_review)
        else None
    )
    reviewed_films = reviews_frame if opts.show_reviews else None
    reviewed_keys = reviewed_film_keys(reviewed_films)
    top_review_films = reviews_frame if opts.show_top_review else None
    force_worst = bool(opts.show_top_review)
    top_for_report, genres_by_rating, genres_by_rating_worst, genre_avgs = rank_genres(
        catalog,
        film_ratings=film_ratings,
        diary=diary,
        watched_only=watched_only,
        limit_count=opts.top_n,
        limit_rating=opts.top_n,
        min_rated=opts.min_rated,
        liked_keys=liked_keys,
        reviewed_keys=reviewed_keys,
        force_worst=force_worst,
    )
    gate = rated_gate_phrase(opts.min_rated)
    deep = aggregate_person_stats(
        catalog,
        cache,
        film_ratings=film_ratings,
        diary=diary,
        watched_only=watched_only,
        top_n=opts.top_n,
        min_rated=opts.min_rated,
        include_usa=opts.include_usa,
        include_english=opts.include_english,
        liked_keys=liked_keys,
        reviewed_keys=reviewed_keys,
        force_worst=force_worst,
    )
    count_paths = {
        "watches_by_genre": "watches_by_genre.png",
        "watches_by_country": "watches_by_country.png",
        "watches_by_director": "watches_by_director.png",
        "watches_by_actor": "watches_by_actor.png",
        "watches_by_language": "watches_by_language.png",
        "watches_by_studio": "watches_by_studio.png",
    }
    rating_paths = {
        "average_rating_by_country": "average_rating_by_country.png",
        "worst_average_rating_by_country": "worst_average_rating_by_country.png",
        "average_rating_by_director": "average_rating_by_director.png",
        "worst_average_rating_by_director": "worst_average_rating_by_director.png",
        "average_rating_by_actor": "average_rating_by_actor.png",
        "worst_average_rating_by_actor": "worst_average_rating_by_actor.png",
        "average_rating_by_language": "average_rating_by_language.png",
        "worst_average_rating_by_language": "worst_average_rating_by_language.png",
        "average_rating_by_studio": "average_rating_by_studio.png",
        "worst_average_rating_by_studio": "worst_average_rating_by_studio.png",
    }
    avg_maps = dict(deep.get("avg_maps") or {})
    avg_maps["genres"] = genre_avgs

    def _count_top(key):
        return chart_deep_count_tops(
            diary,
            cache,
            {key: count_paths[key]},
            catalog=catalog,
            top_n=opts.top_n,
            min_rated=opts.min_rated,
            avg_maps=avg_maps,
            include_usa=opts.include_usa,
            include_english=opts.include_english,
            include_drama=opts.include_drama,
            include_comedy=opts.include_comedy,
            exclude_keywords=opts.exclude_keywords,
            liked_keys=liked_keys,
            reviewed_keys=reviewed_keys,
            reviewed_films=top_review_films,
            show_top_review=opts.show_top_review,
            rating_scale=opts.rating_scale,
        )

    def _rating_tops(*keys):
        return chart_deep_rating_tops(
            deep,
            {key: rating_paths[key] for key in keys},
            top_n=opts.top_n,
            min_rated=opts.min_rated,
            allow_short_worst=force_worst,
            reviewed_films=top_review_films,
            show_top_review=opts.show_top_review,
            film_ratings=film_ratings,
            liked_keys=liked_keys,
            rating_scale=opts.rating_scale,
        )

    made_counts = {}
    made_ratings = {}
    begin_chart_progress("genres", 6)
    pace_titles["viewing_pace_genres.png"] = chart_viewing_pace_stack(
        diary,
        Path("viewing_pace_genres.png"),
        diary["Genre list"],
        by="genre",
        legend="10 most common genres",
        missing="No genre",
        colors=genre_colors,
        top_n=10,
        hidden=lambda name: not _chart_genres([name]),
        **pace_window,
    )
    # Frequency picks which genres appear, by name when equal; stack/legend order is spectral.
    genre_counts = Counter(all_genres_diary)
    top_genres = genres_in_spectrum_order(
        sorted(genre_counts, key=lambda g: (-genre_counts[g], g))[:12],
        genre_colors,
    )
    yearly = {}
    for y in years:
        subset = diary[diary["Watched Date"].dt.year == y]
        yearly[y] = {
            g: int(subset["Genre list"].apply(lambda gs, genre=g: genre in gs).sum())
            for g in top_genres
        }
    fig, ax = plt.subplots(figsize=(14, 7))
    bottom = np.zeros(len(years))
    # Bottom→top = red→violet among present genres (fixed global colors).
    for genre in top_genres:
        vals = np.array([yearly[y][genre] for y in years])
        bars = ax.bar(
            years,
            vals,
            bottom=bottom,
            label=genre,
            color=genre_colors[genre],
            width=0.82,
        )
        tag_each(bars, "segment", [(str(y), genre) for y in years])
        bottom += vals
    ax.set_title("Watches by genre and year")
    ax.set_xlabel("Watch year"); ax.set_ylabel("Watches (genres are summed)")
    ax.set_xticks(years); ax.tick_params(axis="x", rotation=45)
    tag_each(ax.get_xticklabels(), "name", [str(y) for y in years])
    style_axes(ax)
    # Count + mean diary rating above each watch-year stack.
    year_means = {}
    if "Rating" in diary.columns:
        rated = diary[diary["Rating"].notna()].copy()
        if not rated.empty:
            rated = rated.assign(_wy=rated["Watched Date"].dt.year)
            for wy, group in rated.groupby("_wy"):
                year_means[int(wy)] = float(group["Rating"].mean())
    ymax = float(bottom.max()) if len(bottom) else 1.0
    ax.set_ylim(0, ymax * 1.18 if ymax else 1.0)
    fig.text(0.01, 0.01, footer, fontsize=7, color=FG)
    # Full axes width — genre legend seats inside the plot (no side gutter).
    fig.tight_layout(rect=[0, 0.03, 1, 1])
    pending = []
    for xi, total, year in zip(years, bottom, years):
        y_lab = float(total) + ymax * 0.02
        count_artist = ax.text(
            xi,
            y_lab,
            str(int(total)),
            ha="left",
            va="bottom",
            fontsize=7,
            color=FG,
            fontweight="normal",
            clip_on=False,
        )
        avg_text = format_rating_number(year_means[int(year)], scale=opts.rating_scale) if int(year) in year_means else "—"
        style = count_avg_text_style(avg_text, scale=opts.rating_scale)
        avg_artist = ax.text(
            xi,
            y_lab,
            avg_text,
            ha="left",
            va="bottom",
            fontsize=7,
            color=style["color"],
            fontweight=style["fontweight"],
            path_effects=style["path_effects"],
            clip_on=False,
        )
        tag(count_artist, "count", str(year))
        tag(avg_artist, "mean", str(year))
        pending.append((count_artist, avg_artist, y_lab))
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    for count_artist, avg_artist, y_lab in pending:
        cb = count_artist.get_window_extent(renderer=renderer)
        ab = avg_artist.get_window_extent(renderer=renderer)
        total_w = cb.width + 4 + ab.width
        anchor = ax.transData.transform(count_artist.get_position())
        start = anchor[0] - total_w / 2

        def _shift(artist, bbox, target_x0, y_data=y_lab):
            origin = ax.transData.transform(artist.get_position())
            moved = ax.transData.inverted().transform(
                (origin[0] + (target_x0 - bbox.x0), origin[1])
            )
            artist.set_position((moved[0], y_data))

        _shift(count_artist, cb, start)
        _shift(avg_artist, ab, start + cb.width + 4)
    if top_genres:
        # Legend top→bottom = spectral order of colors shown (red→violet).
        legend_entries = [(g, genre_colors[g]) for g in top_genres]
        draw_swatch_legend_panel(
            fig,
            ax,
            legend_entries,
            title="12 most common genres",
        )
    save_dark_figure(fig, "genre_counts_by_viewing_year.png")
    plt.close(fig)

    # 2) Genre avg best/worst PNGs built after rank_genres (same >3 gate as other tops).

    # 3) Counts by release decade — catalog (no watch-year stack).
    release_decades = {}
    for _, row in catalog.iterrows():
        meta = cache.get(f"{row['Name']}|||{int(row['Year']) if pd.notna(row['Year']) else ''}", {})
        ry = meta.get("tmdb_release_year")
        genres = _chart_genres(meta.get("genres") or row.get("Genre list") or [])
        if ry and genres:
            decade = (int(ry) // 10) * 10
            for genre in genres:
                release_decades[(decade, genre)] = release_decades.get((decade, genre), 0) + 1
    decade_df = pd.DataFrame(
        [{"Decade": d, "Genre": g, "Views": n} for (d, g), n in release_decades.items()]
    )
    if not decade_df.empty:
        common = genres_in_spectrum_order(
            [
                g
                for g in decade_df.groupby("Genre")["Views"].sum().nlargest(10).index
                if not label_matches_exclude_keywords(g, exclude_keywords)
            ],
            genre_colors,
        )
        # Same global genre_colors as genre×year; stack bottom→top = red→violet.
        p = decade_df[decade_df["Genre"].isin(common)].pivot_table(
            index="Decade", columns="Genre", values="Views", aggfunc="sum", fill_value=0
        ).sort_index()
        p = p.reindex(columns=[c for c in common if c in p.columns])
        stack_colors = [genre_colors[c] for c in p.columns]
        fig, ax = plt.subplots(figsize=(12, 6))
        p.plot(
            kind="bar",
            stacked=True,
            ax=ax,
            color=stack_colors,
            width=0.82,
            legend=False,
        )
        ax.set_title("Watches by release decade and genre")
        ax.set_xlabel("Release decade"); ax.set_ylabel("Watch count")
        style_axes(ax)
        for bars, genre in zip(ax.containers, p.columns, strict=True):
            tag_each(bars, "segment", [(f"{d}s", genre) for d in p.index])
        tag_each(ax.get_xticklabels(), "name", [f"{d}s" for d in p.index])
        totals = p.sum(axis=1)
        decade_avgs = {}
        rated_cat = ratings_for_catalog(catalog, film_ratings)
        if not rated_cat.empty and "Year" in rated_cat.columns:
            work = rated_cat[rated_cat["Year"].notna()].copy()
            work["decade"] = work["Year"].map(lambda y: (int(y) // 10) * 10)
            for decade, group in work.groupby("decade"):
                decade_avgs[int(decade)] = float(group["Rating"].mean())
        ymax = float(totals.max()) if len(totals) else 1.0
        ax.set_ylim(0, ymax * 1.18 if ymax else 1.0)
        fig.text(0.01, 0.01, footer, fontsize=7, color=FG)
        # Full axes width — genre legend seats inside the plot (no side gutter).
        fig.tight_layout(rect=[0, 0.03, 1, 1])
        pending = []
        for xi, (decade, total) in enumerate(totals.items()):
            y_lab = float(total) + ymax * 0.02
            count_artist = ax.text(
                xi,
                y_lab,
                str(int(total)),
                ha="left",
                va="bottom",
                fontsize=7,
                color=FG,
                fontweight="normal",
                clip_on=False,
            )
            avg_text = (
                format_rating_number(decade_avgs[int(decade)], scale=opts.rating_scale)
                if int(decade) in decade_avgs
                else "—"
            )
            style = count_avg_text_style(avg_text, scale=opts.rating_scale)
            avg_artist = ax.text(
                xi,
                y_lab,
                avg_text,
                ha="left",
                va="bottom",
                fontsize=7,
                color=style["color"],
                fontweight=style["fontweight"],
                path_effects=style["path_effects"],
                clip_on=False,
            )
            tag(count_artist, "count", f"{decade}s")
            tag(avg_artist, "mean", f"{decade}s")
            pending.append((count_artist, avg_artist, y_lab))
        fig.canvas.draw()
        renderer = fig.canvas.get_renderer()
        for count_artist, avg_artist, y_lab in pending:
            cb = count_artist.get_window_extent(renderer=renderer)
            ab = avg_artist.get_window_extent(renderer=renderer)
            total_w = cb.width + 4 + ab.width
            anchor = ax.transData.transform(count_artist.get_position())
            start = anchor[0] - total_w / 2

            def _shift(artist, bbox, target_x0, y_data=y_lab):
                origin = ax.transData.transform(artist.get_position())
                moved = ax.transData.inverted().transform(
                    (origin[0] + (target_x0 - bbox.x0), origin[1])
                )
                artist.set_position((moved[0], y_data))

            _shift(count_artist, cb, start)
            _shift(avg_artist, ab, start + cb.width + 4)
        if common:
            legend_entries = [(g, genre_colors[g]) for g in common]
            draw_swatch_legend_panel(
                fig,
                ax,
                legend_entries,
                title="10 most common genres",
            )
        save_dark_figure(fig, "genre_by_release_decade.png")
        plt.close(fig)

    made_genre_best = chart_rating_hbar(
        genres_by_rating,
        Path("average_rating_by_genre.png"),
        title=f"Genres — higher rating ({gate})",
        footer=footer,
        limit=opts.top_n,
        ascending=False,
        reviewed_films=top_review_films,
        show_top_review=opts.show_top_review,
        film_ratings=film_ratings,
        liked_keys=liked_keys,
        rating_scale=opts.rating_scale,
    )
    made_genre_worst = chart_rating_hbar(
        genres_by_rating_worst,
        Path("worst_average_rating_by_genre.png"),
        title=f"Genres — lower rating ({gate})",
        footer=footer,
        limit=opts.top_n,
        ascending=True,
        allow_short_worst=force_worst,
        reviewed_films=top_review_films,
        show_top_review=opts.show_top_review,
        film_ratings=film_ratings,
        liked_keys=liked_keys,
        rating_scale=opts.rating_scale,
    )
    made_counts.update(_count_top("watches_by_genre"))
    finish_chart_progress()

    begin_chart_progress("countries", 4)
    pace_titles["viewing_pace_countries.png"] = chart_viewing_pace_stack(
        diary,
        Path("viewing_pace_countries.png"),
        diary["Countries"],
        by="country",
        legend="10 most common countries",
        missing="No country",
        colors=country_color_map,
        top_n=10,
        hidden=lambda name: (is_usa_country(name) and not opts.include_usa)
        or label_matches_exclude_keywords(name, exclude_keywords),
        **pace_window,
    )
    made_counts.update(_count_top("watches_by_country"))
    made_ratings.update(
        _rating_tops("average_rating_by_country", "worst_average_rating_by_country")
    )
    finish_chart_progress()

    for step, count_key, rating_keys in (
        (
            "directors",
            "watches_by_director",
            ("average_rating_by_director", "worst_average_rating_by_director"),
        ),
        (
            "actors",
            "watches_by_actor",
            ("average_rating_by_actor", "worst_average_rating_by_actor"),
        ),
        (
            "languages",
            "watches_by_language",
            ("average_rating_by_language", "worst_average_rating_by_language"),
        ),
        (
            "studios",
            "watches_by_studio",
            ("average_rating_by_studio", "worst_average_rating_by_studio"),
        ),
    ):
        begin_chart_progress(step, 3)
        made_counts.update(_count_top(count_key))
        made_ratings.update(_rating_tops(*rating_keys))
        finish_chart_progress()

    genre_summary = {
        "unique_titles": int(total),
        "watched_only_films": int(len(watched_only)),
        "resolved": int(resolved),
        "unmatched": int(len(unmatched)),
        "top_genres": top_for_report,
        "top_genres_by_rating": genres_by_rating,
        "top_genres_by_rating_worst": genres_by_rating_worst,
        "genre_hits": int(len(all_genres_catalog)),
        "countries": deep.get("countries") or [],
        "countries_by_rating": deep.get("countries_by_rating") or [],
        "countries_by_rating_worst": deep.get("countries_by_rating_worst") or [],
        "directors": deep.get("directors") or [],
        "directors_by_rating": deep.get("directors_by_rating") or [],
        "directors_by_rating_worst": deep.get("directors_by_rating_worst") or [],
        "actors": deep.get("actors") or [],
        "actors_by_rating": deep.get("actors_by_rating") or [],
        "actors_by_rating_worst": deep.get("actors_by_rating_worst") or [],
        "languages": deep.get("languages") or [],
        "languages_by_rating": deep.get("languages_by_rating") or [],
        "languages_by_rating_worst": deep.get("languages_by_rating_worst") or [],
        "companies": deep.get("companies") or [],
        "companies_by_rating": deep.get("companies_by_rating") or [],
        "companies_by_rating_worst": deep.get("companies_by_rating_worst") or [],
        # Wizard threshold T for director, actor, and studio count lists.
        "min_person_count": int(opts.min_rated),
        "min_rated_for_top": int(opts.min_rated),
        "top_n": int(opts.top_n),
        "include_rewatch_in_averages": bool(opts.include_rewatch_in_averages),
        "show_likes": bool(opts.show_likes),
        "show_reviews": bool(opts.show_reviews),
        "show_top_review": bool(opts.show_top_review),
        "rating_scale": int(opts.rating_scale),
        "include_usa": bool(opts.include_usa),
        "include_english": bool(opts.include_english),
        "include_drama": bool(opts.include_drama),
        "include_comedy": bool(opts.include_comedy),
        "exclude_keywords": list(opts.exclude_keywords or ()),
        "search_keywords": list(opts.search_keywords or ()),
        "date_from": opts.date_from or "",
        "date_to": opts.date_to or "",
        "include_undated": bool(opts.include_undated and opts.has_window),
        "pace_titles": pace_titles,
        "charts": {
            **{name.removesuffix(".png"): bool(title) for name, title in pace_titles.items()},
            "average_rating_by_genre": bool(made_genre_best),
            "worst_average_rating_by_genre": bool(made_genre_worst),
            **{k: bool(v) for k, v in made_counts.items()},
            **{k: bool(v) for k, v in made_ratings.items()},
        },
    }
    Path("genre_summary.json").write_text(
        json.dumps(genre_summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    ratings_csv = load_ratings(sys.argv[1])
    search_lists = build_search_keyword_lists(
        catalog,
        cache,
        opts.search_keywords,
        diary=diary,
        ratings_csv=ratings_csv,
        liked_films=liked_films,
        reviewed_films=reviewed_films,
        rating_scale=opts.rating_scale,
    )
    if search_lists:
        write_search_keyword_lists(Path("search_keyword_lists.json"), search_lists)
        genre_summary["search_keyword_film_counts"] = {
            item["keyword"]: len(item.get("films") or []) for item in search_lists
        }
        Path("genre_summary.json").write_text(
            json.dumps(genre_summary, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    print("\nDone. Files created:")
    for f in [
        *pace_titles,
        "genre_counts_by_viewing_year.png",
        "average_rating_by_genre.png",
        "worst_average_rating_by_genre.png",
        "genre_by_release_decade.png",
        *count_paths.values(),
        *rating_paths.values(),
        "letterboxd_with_genres.csv",
        "tmdb_unmatched.csv",
        "genre_summary.json",
        "search_keyword_lists.json",
    ]:
        if Path(f).exists():
            print(" -", f)
    print(f"Films without TMDB genres: {len(unmatched)}")
    print(f"Watched-only (not in diary): {len(watched_only)}")
    print("TMDB data attribution: https://www.themoviedb.org/")
    progress.finish("Done. Sending charts.")
    finish_chart_progress()

if __name__ == "__main__":
    main()

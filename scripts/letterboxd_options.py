"""Chart options for /letterboxd: top size, rating scale, rating gate, exclusions, search, watch window.

Wizard defaults (also the GitHub Actions defaults):
  top_n=20 (allowed 1–100),
  rating_scale=5 (allowed 5, 10, 100 — display × scale/5; internal 0.5–5),
  pace_months=12 (allowed 2–120, or None for "all" — Viewing pace by month),
  min_rated=4 (allowed 1–50),
  include_rewatch_in_averages=False (unique-film means),
  show_likes=True, show_reviews=True (♥ / ≡ on charts and search),
  show_top_review=True (in-plot review panel; Customize can disable),
  include USA, include English, include Drama, include Comedy,
  no custom keyword exclusions, no search keywords,
  full diary span, undated films only on the full span.

Optional keyword exclusions (and the nested USA/English/Drama/Comedy path)
apply only to quantitative / count tops — never to average-rating tops.

include_rewatch_in_averages only changes qualitative means (each rated diary
row vs one rating per Name+Year). Threshold gates stay on unique rated films.
Most often in the diary and search-keyword lists are unaffected.

show_likes / show_reviews (default True) gate ♥ and ≡ everywhere: tips, titles,
Most liked / Most reviewed panels, search-keyword lines, and inside-bar marks.
When False, that mark is omitted (same as having no likes / reviews).

show_top_review (default True) draws an in-plot panel on listed ranking charts
(title, optional ★/½ on the next line for the pick rating, truncated review
text, date). Corner: bottom-right on watches/count / higher-rating; top-right
on lower-rating. Walks drawn ranks until a row has a qualifying review; among
that row’s reviews prefers highest Rating (count tops, Most often,
higher-rating) or lowest (lower-rating); when every candidate is unrated, liked
films first; then latest Date; then Name/Year. Liked films get ♥ after the
panel title. When True it also lifts the full-slate gate so lower-rating
charts still emit. Customize can turn it off.

rating_scale (default 5; choices 5 / 10 / 100) multiplies **displayed**
rating / average numbers by scale/5 (tips, axes, colorbar ticks, HTML, search
slots). Internal Letterboxd 0.5–5 values stay unchanged for color, ranking,
thresholds, and fractional steps. Top review ★/½ glyphs still use the 5-point
value. Counts, ♥/≡ totals, percentages, ranks, and years are not multiplied.

pace_months (default 12) is how many months Viewing pace by month shows, up to the
last month with a dated diary entry in the period. Its mean and title follow it.
None ("all") shows the whole period. No other chart or number uses it.

Optional search keywords are separate: after all chart PNGs, each keyword
gets a Telegram film list where the substring matches film metadata
(genre, director, actor, studio, country, language, release year).

The wizard rejects anything outside 1–100 (a typo like 9999 never dispatches).
This module clamps a manual workflow_dispatch into the same bounds. Chart
height grows with the row count; point sizes stay put.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

from letterboxd_ratings import passes_rated_threshold

TOP_N_MIN = 1
TOP_N_MAX = 100
TOP_N_DEFAULT = 20
MIN_RATED_MIN = 1
MIN_RATED_MAX = 50
MIN_RATED_DEFAULT = 4
RATING_SCALES = (5, 10, 100)
RATING_SCALE_DEFAULT = 5
PACE_MONTHS_MIN = 2
PACE_MONTHS_MAX = 120
PACE_MONTHS_DEFAULT = 12
EXCLUDE_KEYWORDS_MAX = 20
EXCLUDE_KEYWORD_MAX_LEN = 40
SEARCH_KEYWORDS_MAX = EXCLUDE_KEYWORDS_MAX
SEARCH_KEYWORD_MAX_LEN = EXCLUDE_KEYWORD_MAX_LEN

# Stable order for "where it matched" labels on search-keyword film lists.
SEARCH_MATCH_FIELDS = (
    "genre",
    "director",
    "actor",
    "studio",
    "country",
    "language",
    "year",
)

_USA_NAMES = {
    "united states of america",
    "united states",
    "usa",
    "us",
}

_ENGLISH_NAMES = {
    "en",
    "eng",
    "english",
    "английский",
}

_DRAMA_NAMES = {
    "drama",
}

_COMEDY_NAMES = {
    "comedy",
}


def clamp_top_n(value, default: int = TOP_N_DEFAULT) -> int:
    return _clamp_int(value, TOP_N_MIN, TOP_N_MAX, default)


def clamp_min_rated(value, default: int = MIN_RATED_DEFAULT) -> int:
    return _clamp_int(value, MIN_RATED_MIN, MIN_RATED_MAX, default)


def clamp_rating_scale(value, default: int = RATING_SCALE_DEFAULT) -> int:
    """Allowed display scales: 5, 10, 100. Invalid → default."""
    if value is None:
        return default
    text = str(value).strip()
    if not text:
        return default
    try:
        n = int(text)
    except (TypeError, ValueError):
        return default
    if n in RATING_SCALES:
        return n
    return default


def clamp_pace_months(value, default: int = PACE_MONTHS_DEFAULT) -> int | None:
    """Months on Viewing pace by month. "all" → None, the whole period."""
    if str(value or "").strip().lower() == "all":
        return None
    return _clamp_int(value, PACE_MONTHS_MIN, PACE_MONTHS_MAX, default)


def _clamp_int(value, lo: int, hi: int, default: int) -> int:
    if value is None:
        return default
    text = str(value).strip()
    if not text:
        return default
    try:
        n = int(text)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def parse_bool_flag(value, default: bool = False) -> bool:
    if value is None:
        return default
    text = str(value).strip().lower()
    if not text:
        return default
    if text in {"1", "true", "yes", "y", "да"}:
        return True
    if text in {"0", "false", "no", "n", "нет"}:
        return False
    return default


def _norm_name(value) -> str:
    text = str(value or "").strip().lower().replace(".", "")
    return " ".join(text.split())


def is_usa_country(name) -> bool:
    return _norm_name(name) in _USA_NAMES


def is_english_language(code) -> bool:
    return _norm_name(code) in _ENGLISH_NAMES


def is_drama_genre(name) -> bool:
    return _norm_name(name) in _DRAMA_NAMES


def is_comedy_genre(name) -> bool:
    return _norm_name(name) in _COMEDY_NAMES


def coerce_display_scale(scale, default: float = 5) -> float:
    """Positive finite scale for display math (not limited to wizard 5/10/100)."""
    try:
        s = float(scale)
    except (TypeError, ValueError):
        return float(default)
    if not (s > 0) or s != s:  # NaN check
        return float(default)
    return s


def display_rating_decimals(scale) -> int:
    """Decimal places after ``raw * (scale/5)`` (first match wins).

    - scale ≥ 100 → integer (0)
    - scale > 10 → tenths (1)
    - scale < 5 → thousandths (3)
    - else (5 ≤ scale ≤ 10) → hundredths (2)

    Wizard choices: 5→2dp, 10→2dp, 100→integer.
    """
    s = coerce_display_scale(scale, 5)
    if s >= 100:
        return 0
    if s > 10:
        return 1
    if s < 5:
        return 3
    return 2


def display_rating_value(value, *, scale: int = 5) -> float:
    """Map a full-precision internal Letterboxd rating (0.5–5) to display units.

    Always ``raw * (scale/5)``. Callers must not round/truncate the 5-point
    value before this — rounding/formatting happens afterward via
    ``display_rating_decimals``.
    """
    num = float(value)
    return num * (coerce_display_scale(scale, 5) / 5.0)


def format_rating_number(value, *, scale: int = 5, decimals: int | None = None) -> str:
    """Scale a full-precision 0.5–5 value, then round/format by scale rules."""
    shown = display_rating_value(value, scale=scale)
    dp = display_rating_decimals(scale) if decimals is None else int(decimals)
    rounded = round(shown, dp)
    if dp <= 0:
        return str(int(round(rounded)))
    return f"{rounded:.{dp}f}"


def format_rating_compact(value, *, scale: int = 5) -> str:
    """Compact rating for search slots: scale, round by scale rules, strip zeros."""
    shown = display_rating_value(value, scale=scale)
    dp = display_rating_decimals(scale)
    rounded = round(shown, dp)
    if dp <= 0 or float(rounded).is_integer():
        return str(int(round(rounded)))
    text = f"{rounded:.{dp}f}".rstrip("0").rstrip(".")
    return text or "—"


def average_rating_axis_label(*, scale: int = 5) -> str:
    """X/Y label for average-rating charts."""
    scale_n = coerce_display_scale(scale, 5)
    if scale_n == int(scale_n):
        return f"Average rating (out of {int(scale_n)})"
    return f"Average rating (out of {scale_n:g})"


def format_count_avg_label(avg, rated, min_rated: int, *, scale: int = 5) -> str:
    """Avg annotation for a quantitative bar: the mean only.

    Same gate as avg charts (unique rated films ≥ min_rated). Below the gate,
    or when there is no mean, show an em dash. The rated-film count is not
    printed — viewers were reading ``n=`` as the watch count.
    """
    try:
        rated_n = int(rated) if rated is not None else 0
    except (TypeError, ValueError):
        rated_n = 0
    if not passes_rated_threshold(rated_n, min_rated=min_rated):
        return "—"
    try:
        avg_f = float(avg)
    except (TypeError, ValueError):
        return "—"
    if not (avg_f > 0):
        return "—"
    return format_rating_number(avg_f, scale=scale)


def format_single_rating_label(avg, *, scale: int = 5) -> str:
    """Avg for a single-film bar (Most often in the diary): no rated-count gate."""
    try:
        avg_f = float(avg)
    except (TypeError, ValueError):
        return "—"
    if not (avg_f > 0):
        return "—"
    return format_rating_number(avg_f, scale=scale)


def _parse_keyword_list(value, *, max_words: int, max_len: int) -> tuple[str, ...]:
    """Parse a comma-separated string or JSON list of keywords with caps."""
    if value is None:
        return ()
    if isinstance(value, (list, tuple)):
        raw_items = [str(item) for item in value]
    else:
        text = str(value).strip()
        if not text:
            return ()
        if text.startswith("["):
            try:
                parsed = json.loads(text)
            except (TypeError, ValueError, json.JSONDecodeError):
                parsed = None
            if isinstance(parsed, list):
                raw_items = [str(item) for item in parsed]
            else:
                raw_items = [part.strip() for part in text.split(",")]
        else:
            raw_items = [part.strip() for part in text.split(",")]
    out: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        word = " ".join(str(item or "").split()).strip()
        if not word:
            continue
        if len(word) > max_len:
            word = word[:max_len].rstrip()
        key = word.casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(word)
        if len(out) >= max_words:
            break
    return tuple(out)


def parse_exclude_keywords(value) -> tuple[str, ...]:
    """Parse a comma-separated string or JSON list of exclusion keywords."""
    return _parse_keyword_list(
        value, max_words=EXCLUDE_KEYWORDS_MAX, max_len=EXCLUDE_KEYWORD_MAX_LEN
    )


def parse_search_keywords(value) -> tuple[str, ...]:
    """Parse search keywords (same caps as exclusions; separate wizard step)."""
    return _parse_keyword_list(
        value, max_words=SEARCH_KEYWORDS_MAX, max_len=SEARCH_KEYWORD_MAX_LEN
    )


def label_matches_exclude_keywords(label, keywords) -> bool:
    """True when any keyword is a case-insensitive substring of the bar label."""
    text = str(label or "").casefold()
    if not text:
        return False
    for word in keywords or ():
        needle = str(word or "").strip().casefold()
        if needle and needle in text:
            return True
    return False


def field_values_match_keyword(values, keyword: str) -> bool:
    """True when keyword is a case-insensitive substring of any field value."""
    needle = str(keyword or "").strip().casefold()
    if not needle:
        return False
    for value in values or ():
        text = str(value or "").casefold()
        if text and needle in text:
            return True
    return False


def rated_gate_phrase(min_rated: int) -> str:
    return f"at least {int(min_rated)} rated films"


@dataclass(frozen=True)
class ChartOptions:
    top_n: int = TOP_N_DEFAULT
    min_rated: int = MIN_RATED_DEFAULT
    include_rewatch_in_averages: bool = False
    show_likes: bool = True
    show_reviews: bool = True
    show_top_review: bool = True
    rating_scale: int = RATING_SCALE_DEFAULT
    pace_months: int | None = PACE_MONTHS_DEFAULT
    include_usa: bool = True
    include_english: bool = True
    include_drama: bool = True
    include_comedy: bool = True
    exclude_keywords: tuple[str, ...] = field(default_factory=tuple)
    search_keywords: tuple[str, ...] = field(default_factory=tuple)
    date_from: str | None = None
    date_to: str | None = None
    include_undated: bool = False

    @property
    def has_window(self) -> bool:
        return bool(self.date_from and self.date_to)


def _day(value: str) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    # YYYY-MM-DD only — do not accept loose timestamps from a manual dispatch.
    if len(text) != 10 or text[4] != "-" or text[7] != "-":
        return None
    year, month, day = text.split("-")
    if not (year.isdigit() and month.isdigit() and day.isdigit()):
        return None
    return text


def _rating_scale_from_env(src) -> int:
    """Prefer LETTERBOXD_RATING_SCALE; legacy TEN_POINT_DISPLAY yes→10 / no→5."""
    raw = src.get("LETTERBOXD_RATING_SCALE")
    if raw is not None and str(raw).strip() != "":
        return clamp_rating_scale(raw, RATING_SCALE_DEFAULT)
    if "LETTERBOXD_TEN_POINT_DISPLAY" in src:
        return 10 if parse_bool_flag(src.get("LETTERBOXD_TEN_POINT_DISPLAY"), False) else 5
    return RATING_SCALE_DEFAULT


def read_chart_options(env: dict | None = None) -> ChartOptions:
    src = os.environ if env is None else env
    date_from = _day(src.get("LETTERBOXD_DATE_FROM", ""))
    date_to = _day(src.get("LETTERBOXD_DATE_TO", ""))
    if not date_from or not date_to or date_to < date_from:
        date_from = None
        date_to = None
    include_undated = parse_bool_flag(src.get("LETTERBOXD_INCLUDE_UNDATED"), False) if date_from else False
    show_likes = parse_bool_flag(src.get("LETTERBOXD_SHOW_LIKES"), True)
    show_reviews = parse_bool_flag(src.get("LETTERBOXD_SHOW_REVIEWS"), True)
    # Default on; Customize / env can disable. Reviews off forces Top review off.
    show_top_review = (
        parse_bool_flag(src.get("LETTERBOXD_SHOW_TOP_REVIEW"), True)
        if show_reviews
        else False
    )
    return ChartOptions(
        top_n=clamp_top_n(src.get("LETTERBOXD_TOP_N")),
        min_rated=clamp_min_rated(src.get("LETTERBOXD_MIN_RATED")),
        include_rewatch_in_averages=parse_bool_flag(
            src.get("LETTERBOXD_INCLUDE_REWATCH_IN_AVERAGES"), False
        ),
        show_likes=show_likes,
        show_reviews=show_reviews,
        show_top_review=show_top_review,
        rating_scale=_rating_scale_from_env(src),
        pace_months=clamp_pace_months(src.get("LETTERBOXD_PACE")),
        include_usa=parse_bool_flag(src.get("LETTERBOXD_INCLUDE_USA"), True),
        include_english=parse_bool_flag(src.get("LETTERBOXD_INCLUDE_ENGLISH"), True),
        include_drama=parse_bool_flag(src.get("LETTERBOXD_INCLUDE_DRAMA"), True),
        include_comedy=parse_bool_flag(src.get("LETTERBOXD_INCLUDE_COMEDY"), True),
        exclude_keywords=parse_exclude_keywords(src.get("LETTERBOXD_EXCLUDE_KEYWORDS")),
        search_keywords=parse_search_keywords(src.get("LETTERBOXD_SEARCH_KEYWORDS")),
        date_from=date_from,
        date_to=date_to,
        include_undated=include_undated,
    )

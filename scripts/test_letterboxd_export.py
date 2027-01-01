#!/usr/bin/env python3
"""Smoke tests for diary ∪ watched catalog + ratings.csv merge."""

from __future__ import annotations

import json
import os
import tempfile
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
from matplotlib.colors import to_hex

from letterboxd_calendar_charts import (
    build_diary_summary,
    chart_viewing_pace,
    chart_viewing_pace_by_decade,
    chart_viewing_pace_by_rating,
    diary_rating_means_by_watch_year,
    films_per_month,
    format_ru_calendar_date,
    pace_segments,
    resolve_watch_bounds,
    pace_event_counts,
    viewing_pace,
    watch_time_grain,
    main as cal_main,
)
from letterboxd_capture import capturing, tag_of
from letterboxd_export import (
    latest_rated_union,
    liked_film_keys,
    load_export,
    load_liked_films,
    load_ratings,
    load_reviewed_films,
    merged_film_ratings,
    most_reviewed_by_row_count,
    ratings_for_averages,
    review_counts_by_date_grain,
    review_row_counts_by_film,
    reviewed_film_keys,
    scope_letterboxd_frames,
    unique_rated_film_count,
)
from letterboxd_genre_charts import (
    _filter_entity_names,
    _filter_genre_names,
    _mean_from_stats,
    _rank_named,
    build_search_keyword_lists,
    film_search_match_sites,
    format_search_rating_slot,
    watch_rating_slots_for_film,
)
from letterboxd_options import (
    average_rating_axis_label,
    display_rating_value,
    field_values_match_keyword,
    format_count_avg_label,
    format_rating_compact,
    format_rating_number,
    format_single_rating_label,
    is_comedy_genre,
    is_drama_genre,
    is_english_language,
    is_usa_country,
    label_matches_exclude_keywords,
    parse_exclude_keywords,
    parse_search_keywords,
    read_chart_options,
)
from letterboxd_palette import NO_DATA_HEX, categorical_colors, rating_color


def _write_zip(
    path: Path,
    diary: str,
    watched: str | None = None,
    ratings: str | None = None,
    liked_films: str | None = None,
    reviews: str | None = None,
) -> None:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("diary.csv", diary)
        if watched is not None:
            zf.writestr("watched.csv", watched)
        if ratings is not None:
            zf.writestr("ratings.csv", ratings)
        if liked_films is not None:
            zf.writestr("likes/films.csv", liked_films)
        if reviews is not None:
            zf.writestr("reviews.csv", reviews)


def test_union_and_diary_wins(tmp: Path) -> None:
    diary_csv = """Date,Name,Year,Letterboxd URI,Rating,Rewatch,Tags,Watched Date
2024-01-02,Diary Only,2020,https://boxd.it/aaa,4.0,,,2024-01-01
2024-01-03,Shared Film,2019,https://boxd.it/shared,3.0,,,2024-01-02
2024-06-01,Shared Film,2019,https://boxd.it/shared,4.5,Yes,,2024-06-01
"""
    watched_csv = """Date,Name,Year,Letterboxd URI
2020-01-01,Watched Only,2018,https://boxd.it/film1
2020-01-01,Shared Film,2019,https://boxd.it/film2
2020-01-01,Watched Unrated,2017,https://boxd.it/film3
"""
    # ratings.csv must NOT override diary latest for Shared Film (4.5).
    ratings_csv = """Date,Name,Year,Letterboxd URI,Rating
2020-01-01,Watched Only,2018,https://boxd.it/film1,5.0
2020-01-01,Shared Film,2019,https://boxd.it/film2,1.0
2020-01-01,Diary Only,2020,https://boxd.it/aaa,4.0
"""
    zip_path = tmp / "export.zip"
    _write_zip(zip_path, diary_csv, watched_csv, ratings_csv)

    diary, catalog, only, film_ratings = load_export(zip_path)
    assert len(diary) == 3, len(diary)
    assert set(only["Name"]) == {"Watched Only", "Watched Unrated"}
    assert len(catalog) == 5, len(catalog)

    rated = film_ratings
    by_name = {r["Name"]: (float(r["Rating"]), r.get("source")) for _, r in rated.iterrows()}
    assert by_name["Shared Film"][0] == 4.5, by_name  # diary latest, not ratings 1.0
    assert by_name["Shared Film"][1] == "diary"
    assert by_name["Watched Only"] == (5.0, "ratings")  # no diary rating → ratings.csv
    assert by_name["Diary Only"][0] == 4.0
    assert "Watched Unrated" not in by_name

    summary = build_diary_summary(
        diary, catalog=catalog, watched_only=only, film_ratings=film_ratings
    )
    assert summary["unique_films"] == 4
    assert summary["watched_only_films"] == 2
    assert summary["rated_count"] == 3
    assert summary["peak_year"] == 2024
    assert summary["peak_day_count"] == 1
    assert summary["peak_day_label"]  # Russian calendar date present

    os.chdir(tmp)
    rc = cal_main([str(zip_path)])
    assert rc == 0, rc
    data = json.loads((tmp / "diary_summary.json").read_text(encoding="utf-8"))
    assert data["unique_films"] == 4
    assert data["rated_count"] == 3


def test_watch_year_avg_uses_each_diary_rating() -> None:
    """average_rating_by_year: rewatches contribute to their Watched Date years."""
    diary = pd.DataFrame(
        [
            {
                "Name": "Ocean's Eleven",
                "Year": 2001,
                "Rating": 5.0,
                "Watched Date": pd.Timestamp("2013-02-12"),
            },
            {
                "Name": "Ocean's Eleven",
                "Year": 2001,
                "Rating": 3.0,
                "Watched Date": pd.Timestamp("2016-02-12"),
            },
            {
                "Name": "Other",
                "Year": 1999,
                "Rating": 4.0,
                "Watched Date": pd.Timestamp("2013-06-01"),
            },
        ]
    )
    means = diary_rating_means_by_watch_year(diary)
    assert list(means.index) == [2013, 2016]
    assert means.loc[2013, "count"] == 2  # 5.0 + 4.0, not collapsed
    assert abs(float(means.loc[2013, "mean"]) - 4.5) < 1e-9
    assert means.loc[2016, "count"] == 1
    assert float(means.loc[2016, "mean"]) == 3.0
    # Latest-per-film would put only 2016 (or overwrite); this keeps both years.


def _watches(*days: str) -> pd.DataFrame:
    rows = [{"Name": f"Film {n}", "Year": 2000, "Rating": 4.0, "Watched Date": day} for n, day in enumerate(days)]
    diary = pd.DataFrame(rows)
    diary["Watched Date"] = pd.to_datetime(diary["Watched Date"])
    return diary


def test_films_per_month_of_the_report_covers_the_whole_diary() -> None:
    diary = _watches("2021-01-05", "2021-01-20", "2021-03-01", "2021-03-15", "2021-03-20")
    assert films_per_month(diary) == round(5 / 3, 1)  # January, an empty February, March
    summary = build_diary_summary(diary, catalog=diary, watched_only=diary.iloc[0:0].copy())
    assert summary["films_per_month"] == films_per_month(diary)
    assert films_per_month(diary.iloc[0:0]) is None


def test_viewing_pace_step_follows_the_months_shown() -> None:
    def step(first: str, last: str, months: int | None, *period: str) -> str:
        return viewing_pace(_watches(first, last), months, *period)["step"]

    # The history alone decides for All and for a longer setting.
    for months in (None, 24):
        assert step("2025-01-01", "2025-01-31", months) == "day"
        assert step("2025-01-01", "2025-02-01", months) == "week"
        assert step("2025-01-01", "2025-12-31", months) == "week"
        assert step("2025-01-01", "2026-01-01", months) == "month"
    # A long history: the setting decides. 13 is the first by month.
    long = ("2020-05-05", "2026-02-18")
    assert [step(*long, months) for months in (1, 2, 12, 13, 120, None)] == ["day", "week", "week", "month", "month", "month"]
    # A long period with little in it goes by what is there, not by the period.
    assert step("2025-05-05", "2025-05-20", None, "2020-01-01", "2026-12-31") == "day"


def test_viewing_pace_by_week() -> None:
    # Wednesday 18 Feb 2026 is the latest watch, so 12 months start on Wednesday 19 Feb 2025.
    late = ["2025-12-29", "2026-01-04", "2026-01-05", "2026-02-18"]
    old = [f"2024-05-{day:02d}" for day in range(1, 29)]
    pace = viewing_pace(_watches(*old, "2025-02-16", "2025-02-17", "2025-02-18", *late), 12)
    assert (pace["step"], pace["title"]) == ("week", "Viewing pace by week — last 12 months")
    assert (pace["keys"][0], pace["keys"][-1], len(pace["keys"])) == ("2025-02-17", "2026-02-16", 53)
    # In order, every week there, exactly 7 days apart: the animation reads the step from that.
    assert pace["keys"] == [f"{day:%Y-%m-%d}" for day in pd.date_range("2025-02-17", periods=53, freq="7D")]
    # The first week counts from its Monday. The Sunday before belongs to the week before.
    seen = {key: count for key, count in zip(pace["keys"], pace["counts"]) if count}
    assert seen == {"2025-02-17": 2, "2025-12-29": 2, "2026-01-05": 1, "2026-02-16": 1}
    assert pace["mean"] == round(6 / 53, 2)

    # A period that starts on that Wednesday has no Monday and Tuesday to add.
    cut = viewing_pace(_watches("2025-02-19", *late), 12, "2025-02-19", "2026-12-31")
    assert (cut["keys"][0], cut["counts"][0], cut["keys"][-1]) == ("2025-02-17", 1, "2026-02-16")

    # Less history than the window: its first week, and no number of months in the title.
    short = viewing_pace(_watches("2025-03-31", "2025-05-04"), 12, "2025-01-01", "2025-12-31")
    assert (short["title"], short["counts"]) == ("Viewing pace by week", [1, 0, 0, 0, 1])
    assert short["keys"] == ["2025-03-31", "2025-04-07", "2025-04-14", "2025-04-21", "2025-04-28"]


def test_viewing_pace_week_likes_and_reviews(tmp: Path) -> None:
    """A like or a review counts in the week it was made, above that week's point."""
    from letterboxd_palette import MARK_LIKE_HEX, MARK_REVIEW_HEX
    from letterboxd_top_charts import LIKED_HEART, REVIEW_NOTE

    late = ["2025-12-29", "2026-01-04", "2026-01-05", "2026-02-18"]
    old = [f"2024-05-{day:02d}" for day in range(1, 29)]
    diary = _watches(*old, "2025-02-16", "2025-02-17", "2025-02-18", *late)
    pace = viewing_pace(diary, 12)
    likes = pd.DataFrame(
        {
            "Name": ["A", "B", "C", "D", "E"],
            "Year": [2001, 2002, 2003, 2004, 2005],
            # Sunday 16 Feb is the week before the chart. Monday opens 17 Feb. Two likes share that week.
            "Date": pd.to_datetime(["2025-02-16", "2025-02-17", "2025-02-19", "2025-12-31", "2026-02-18"]),
        }
    )
    reviews = pd.DataFrame(
        {
            "Name": ["A", "A", "B", "C"],
            "Year": [2001, 2001, 2002, 2003],
            "Date": pd.to_datetime(["2025-02-18", "2025-02-20", "2025-12-30", "2026-02-16"]),
            "Review": ["one", "two", "three", "four"],
            "Rating": [4.0, 4.0, 3.0, 5.0],
        }
    )
    liked_n = pace_event_counts(likes, pace)
    reviewed_n = pace_event_counts(reviews, pace)
    by_week = {key: (liked, reviewed) for key, liked, reviewed in zip(pace["keys"], liked_n, reviewed_n)}
    assert "2025-02-10" not in by_week  # Sunday 16 Feb is before the first Monday on the chart
    assert by_week["2025-02-17"] == (2, 2)
    assert by_week["2025-12-29"] == (1, 1)
    assert by_week["2026-02-16"] == (1, 1)
    assert by_week["2025-03-03"] == (0, 0)
    # The period keeps a like or review only when its own Date is inside it.
    cut = viewing_pace(_watches("2025-02-19", *late), 12, "2025-02-19", "2026-12-31")
    cut_likes = dict(zip(cut["keys"], pace_event_counts(likes, cut, date_from="2025-02-19", date_to="2026-12-31")))
    cut_reviews = dict(zip(cut["keys"], pace_event_counts(reviews, cut, date_from="2025-02-19", date_to="2026-12-31")))
    assert cut_likes["2025-02-17"] == 1  # 17 Feb is before the period; 19 Feb stays
    assert cut_reviews["2025-02-17"] == 1  # 18 Feb is before the period; 20 Feb stays

    seen = {}

    def keep(fig, path, _options) -> None:
        if Path(path).name not in {"pace.png", "plain.png", "likes-only.png", "viewing_pace.png"}:
            return
        ax = fig.axes[0]
        named = [(tag_of(a), a) for a in ax.get_children() if tag_of(a)]
        seen[Path(path).stem] = {
            "liked": {name.key: a.get_text() for name, a in named if name.part == "liked count"},
            "reviewed": {name.key: a.get_text() for name, a in named if name.part == "reviewed count"},
            "marks": {
                (name.part, name.key): (a.get_text(), to_hex(a.get_color()).lower())
                for name, a in named
                if name.part in ("liked", "reviewed")
            },
            "line": list(next(a.get_ydata() for name, a in named if name.part == "line")),
            "mean": next(a.get_ydata()[0] for name, a in named if name.part == "mean"),
            "zeros": [a.get_text() for name, a in named if name.part.endswith("count") and a.get_text() == "0"],
        }

    with capturing(keep):
        assert chart_viewing_pace(diary, tmp / "pace.png", months=12, liked_films=likes, reviewed_films=reviews)
        chart_viewing_pace(diary, tmp / "plain.png", months=12)
        chart_viewing_pace(diary, tmp / "likes-only.png", months=12, liked_films=likes)
    drawn, plain, likes_only = seen["pace"], seen["plain"], seen["likes-only"]
    assert drawn["line"] == plain["line"] == pace["counts"]
    assert drawn["mean"] == plain["mean"] == pace["mean"]
    assert drawn["liked"] == {"2025-02-17": "2", "2025-12-29": "1", "2026-02-16": "1"}
    assert drawn["reviewed"] == {"2025-02-17": "2", "2025-12-29": "1", "2026-02-16": "1"}
    assert drawn["zeros"] == []
    assert drawn["marks"][("liked", "2025-02-17")] == (LIKED_HEART, MARK_LIKE_HEX.lower())
    assert drawn["marks"][("reviewed", "2025-02-17")] == (REVIEW_NOTE, MARK_REVIEW_HEX.lower())
    assert likes_only["liked"] == drawn["liked"] and likes_only["reviewed"] == {}
    assert plain["liked"] == {} and plain["reviewed"] == {}

    export = tmp / "pace-likes.zip"
    rows = [f"{day},Film {n},2000,https://boxd.it/{n},4,,,{day}" for n, day in enumerate(
        [*old, "2025-02-16", "2025-02-17", "2025-02-18", *late]
    )]
    with zipfile.ZipFile(export, "w") as archive:
        archive.writestr("diary.csv", "Date,Name,Year,Letterboxd URI,Rating,Rewatch,Tags,Watched Date\n" + "\n".join(rows))
        archive.writestr(
            "likes/films.csv",
            "Date,Name,Year,Letterboxd URI\n"
            "2025-02-16,A,2001,https://boxd.it/a\n"
            "2025-02-17,B,2002,https://boxd.it/b\n"
            "2025-02-19,C,2003,https://boxd.it/c\n",
        )
        archive.writestr(
            "reviews.csv",
            "Date,Name,Year,Letterboxd URI,Rating,Rewatch,Tags,Watched Date,Review\n"
            "2025-02-18,A,2001,https://boxd.it/r1,4,,,2025-02-16,One\n"
            "2025-02-20,A,2001,https://boxd.it/r2,4,,,2025-02-16,Two\n",
        )
    seen.clear()
    os.environ["LETTERBOXD_PACE"] = "12"
    os.environ["LETTERBOXD_SHOW_LIKES"] = "false"
    os.environ["LETTERBOXD_SHOW_REVIEWS"] = "false"
    os.environ["LETTERBOXD_SHOW_TOP_REVIEW"] = "false"
    try:
        with capturing(keep):
            assert cal_main([str(export)]) == 0
        assert seen["viewing_pace"]["liked"] == {} and seen["viewing_pace"]["reviewed"] == {}
    finally:
        os.environ.pop("LETTERBOXD_SHOW_LIKES", None)
        os.environ.pop("LETTERBOXD_SHOW_REVIEWS", None)
        os.environ.pop("LETTERBOXD_SHOW_TOP_REVIEW", None)
    seen.clear()
    try:
        with capturing(keep):
            assert cal_main([str(export)]) == 0
        assert seen["viewing_pace"]["liked"]["2025-02-17"] == "2"
        assert seen["viewing_pace"]["reviewed"]["2025-02-17"] == "2"
    finally:
        os.environ.pop("LETTERBOXD_PACE", None)


def test_viewing_pace_by_day() -> None:
    pace = viewing_pace(_watches("2020-01-01", "2026-01-20", "2026-01-21", "2026-02-20", "2026-02-20"), 1)
    assert (pace["step"], pace["title"]) == ("day", "Viewing pace by day — last month")
    assert (pace["keys"][0], pace["keys"][-1]) == ("2026-01-21", "2026-02-20")
    assert pace["keys"] == [f"{day:%Y-%m-%d}" for day in pd.date_range("2026-01-21", periods=31)]
    assert pace["counts"] == [1, *[0] * 29, 2]
    assert pace["mean"] == round(3 / 31, 2)
    # One month back from the last day of a longer month than the one before.
    assert viewing_pace(_watches("2020-01-01", "2026-03-31"), 1)["keys"][0] == "2026-03-01"

    # A short period, with Pace 12: from the first watch to the last.
    period = viewing_pace(_watches("2026-01-10", "2026-01-13"), 12, "2026-01-01", "2026-01-31")
    assert (period["title"], period["counts"]) == ("Viewing pace by day", [1, 0, 0, 1])


def test_viewing_pace_by_month() -> None:
    old = [f"2023-{month:02d}-{day:02d}" for month in range(1, 13) for day in range(1, 25)]
    diary = _watches(*old, "2025-02-01", "2025-12-30", "2025-12-31", "2026-01-31")
    period = ("2022-11-01", "2026-12-31")
    two_years = viewing_pace(diary, 24, *period)
    assert (two_years["keys"][0], two_years["keys"][-1], len(two_years["keys"])) == ("2024-02", "2026-01", 24)
    assert two_years["counts"] == [*[0] * 12, 1, *[0] * 9, 2, 1]
    assert two_years["mean"] == round(4 / 24, 1)
    assert two_years["title"] == "Viewing pace by month — last 24 months"
    # All: the whole period, empty edges too.
    whole = viewing_pace(diary, None, *period)
    assert (whole["keys"][0], whole["keys"][-1], len(whole["keys"])) == ("2022-11", "2026-12", 50)
    assert (whole["mean"], whole["title"]) == (round(len(diary) / 50, 1), "Viewing pace by month")
    # More months than there are.
    short = viewing_pace(diary, 120, *period)
    assert (short["keys"][0], short["title"]) == ("2023-01", "Viewing pace by month")


def _pieces(diary: pd.DataFrame, groups, top_n=None, hidden=None) -> dict:
    """The pieces of the last two days."""
    pace = viewing_pace(diary, 1)
    shares = pace_segments(diary, pace, groups, "No data", top_n, hidden)
    assert [round(n, 9) for n in sum(shares.values())] == pace["counts"], "a column is as high as the views"
    return {group: [round(float(n), 3) for n in steps[-2:]] for group, steps in shares.items()}


def test_pace_columns_split_views_equally() -> None:
    diary = _watches("2026-01-01", "2026-01-01", "2026-01-02", None)
    shares = _pieces(diary, [["Drama", "Crime"], ["Drama", "War", "Crime"], [], ["Undated"]])
    assert shares == {"Crime": [0.833, 0], "Drama": [0.833, 0], "War": [0.333, 0], "No data": [0, 1]}
    # One film twice is two views, a name that comes twice in one film counts once, and an empty name is no name.
    shares = _pieces(_watches("2026-01-01", "2026-01-02"), [["Drama", "Drama"], ["", None]])
    assert shares == {"Drama": [1.0, 0.0], "No data": [0.0, 1.0]}


def test_pace_columns_show_the_most_common_groups() -> None:
    # Old views do not count: the window is what the chart shows.
    diary = _watches(*["2020-01-01"] * 9, "2026-01-01", "2026-01-01", "2026-01-02", "2026-01-02")
    groups = [*[["Old"]] * 9, ["B", "C"], ["C"], ["A", "D"], ["B"]]
    shares = _pieces(diary, groups, top_n=3)
    assert shares == {"A": [0, 0.5], "B": [0.5, 1], "C": [1.5, 0], "Other": [0, 0.5]}  # A before D by name
    # A name excluded in the settings gives its place to the next one, and the height stays.
    shares = _pieces(diary, groups, top_n=3, hidden=lambda name: name == "B")
    assert shares == {"A": [0, 0.5], "C": [1.5, 0], "D": [0, 0.5], "Other": [0.5, 1]}


def test_pace_columns_of_ratings_and_decades(tmp: Path) -> None:
    diary = _watches("2026-01-01", "2026-01-01", "2026-01-02", "2026-01-03", "2026-01-03").assign(
        Rating=[4.5, 1, None, 4.5, 3], Year=[1994, 2001, None, 2024, 1999])
    seen = {}

    def keep(fig, path, _options) -> None:
        ax = fig.axes[0]
        named = [(tag_of(a), a) for a in ax.get_children() if tag_of(a)]
        seen[Path(path).stem] = {
            "title": ax.get_title(),
            "axis": (ax.get_xlabel(), ax.get_ylabel(), ax.get_legend().get_texts()[0].get_text()),
            "pieces": {name.key: round(a.get_height(), 3) for name, a in named if name.part == "segment" and a.get_height()},
            "colors": {name.key[1]: to_hex(a.get_facecolor()) for name, a in named if name.part == "segment"},
            "legend": [a.get_text() for name, a in named if name.part == "name" and isinstance(name.key, tuple)],
            "totals": {name.key: a.get_text() for name, a in named if name.part == "count"},
        }

    with capturing(keep):
        chart_viewing_pace(diary, tmp / "pace.png", months=1)
        rated = chart_viewing_pace_by_rating(diary, tmp / "ratings.png", rating_scale=100, months=1)
        # 1950s and 2010s are in the library only: they keep the colors of the others in place.
        made = chart_viewing_pace_by_decade(diary, tmp / "decades.png", catalog=pd.DataFrame({"Year": [1955, 2015]}), months=1)
    ratings, decades = seen["ratings"], seen["decades"]
    assert (ratings["title"], decades["title"]) == (rated, made) == ("Viewing pace by day and rating", "Viewing pace by day and release decade")
    assert ratings["axis"] == decades["axis"] == seen["pace"]["axis"] == ("Watch day", "Films per day", "mean 1.7/day")
    assert ratings["totals"] == decades["totals"] == {"2026-01-01": "2", "2026-01-02": "1", "2026-01-03": "2"}
    assert ratings["legend"] == ["10", "30", "50", "70", "90", "Unrated", "20", "40", "60", "80", "100"] and ratings["pieces"] == {
        ("2026-01-01", "1.0"): 1, ("2026-01-01", "4.5"): 1, ("2026-01-02", "Unrated"): 1, ("2026-01-03", "3.0"): 1, ("2026-01-03", "4.5"): 1}
    assert ratings["colors"] == {**{r: to_hex(rating_color(float(r))) for r in ("1.0", "3.0", "4.5")}, "Unrated": NO_DATA_HEX.lower()}
    assert decades["legend"] == ["1990s", "2000s", "2020s", "No year"]
    want = dict(zip(("1950s", "1990s", "2000s", "2010s", "2020s"), map(to_hex, categorical_colors(5))))
    assert decades["colors"] == {**{d: want[d] for d in ("1990s", "2000s", "2020s")}, "No year": NO_DATA_HEX.lower()}

    # The skip rule of the pace chart, and nothing to show when no view has a rating.
    for empty in (_watches("2026-01-01").assign(Rating=4.0), _watches("2026-01-01", "2026-01-02").assign(Rating=None)):
        assert chart_viewing_pace_by_rating(empty, tmp / "none.png", months=12) == "" and not (tmp / "none.png").exists()


def test_rating_legend_is_the_same_for_every_window(tmp: Path) -> None:
    grid = {}

    def keep(fig, _path, _options) -> None:
        """The legend as rows of text, read from where it is drawn."""
        ax = fig.axes[0]
        places = {part: {tag_of(a).key[1]: a.get_window_extent() for a in ax.get_children() if tag_of(a) and tag_of(a).part == part
                         and isinstance(tag_of(a).key, tuple)} for part in ("name", "swatch")}
        assert places["name"].keys() == places["swatch"].keys()
        lefts = sorted({round(box.x0) for box in places["swatch"].values()})
        rows: dict[int, dict] = {}
        for name, box in places["name"].items():
            swatch = places["swatch"][name]
            assert swatch.x1 < box.x0 and box.y0 < (swatch.y0 + swatch.y1) / 2 < box.y1, name
            rows.setdefault(round(box.y1), {})[lefts.index(round(swatch.x0))] = name
        heights = sorted(rows, reverse=True)
        assert len(heights) < 3 or np.ptp(np.diff(heights)) <= 1, "the rows are evenly spaced"
        grid["now"] = [tuple(rows[y].get(n, "") for n in range(len(lefts))) for y in heights]
        grid["colors"] = {tag_of(a).key[1]: to_hex(a.get_facecolor()) for a in ax.patches if tag_of(a) and tag_of(a).part == "swatch"}
        grid["stack"] = list(dict.fromkeys(tag_of(a).key[1] for a in ax.patches if tag_of(a) and tag_of(a).part == "segment"))

    def legend(*ratings, scale=5) -> list[tuple]:
        days = [f"2026-01-{n + 1:02d}" for n in range(len(ratings))]
        with capturing(keep):
            assert chart_viewing_pace_by_rating(_watches(*days).assign(Rating=ratings), tmp / "legend.png", rating_scale=scale, months=1)
        shown = {value for value in ratings if value}
        assert grid["stack"] == [*map(str, sorted(shown)), *["Unrated"] * (None in ratings)], "the columns show what there is, in order"
        assert grid["colors"] == {**{format_rating_compact(n / 2, scale=scale): to_hex(rating_color(n / 2)) for n in range(1, 11)}, "Unrated": NO_DATA_HEX.lower()}
        return grid["now"]

    every = [n / 2 for n in range(1, 11)]
    full = [("0.5", "1"), ("1.5", "2"), ("2.5", "3"), ("3.5", "4"), ("4.5", "5"), ("Unrated", "")]
    # The same grid whatever the window holds.
    for ratings in ([*every, None], every, [*every[1:], None], [2.0, 3.5, 4.0], [3.0, 4.0], [4.5, None]):
        assert legend(*ratings) == full, ratings
    # The half-star value decides, not the number shown.
    assert legend(*every, scale=10) == [("1", "2"), ("3", "4"), ("5", "6"), ("7", "8"), ("9", "10"), ("Unrated", "")]
    assert legend(4.0, None, scale=100) == [("10", "20"), ("30", "40"), ("50", "60"), ("70", "80"), ("90", "100"), ("Unrated", "")]


def test_pace_columns_have_all_totals_or_none(tmp: Path) -> None:
    seen = []

    def keep(fig, _path, _options) -> None:
        seen.append(sum(tag_of(a).part == "count" for a in fig.axes[0].texts if tag_of(a)))

    with capturing(keep):
        for years, busiest in ((2, 12), (12, 12)):
            days = [f"{2010 + n // 12}-{n % 12 + 1:02d}-{day:02d}" for n in range(years * 12) for day in range(1, 1 + (busiest if n % 3 else 4))]
            chart_viewing_pace_by_rating(_watches(*days).assign(Rating=4.0), tmp / "totals.png", months=None)
    assert seen == [24, 0]  # 144 narrow columns have no room for "12", so "4" stays away too


def test_viewing_pace_needs_two_points(tmp: Path) -> None:
    path = tmp / "pace-points.png"
    for diary in (_watches("2026-01-10", "2026-01-10"), _watches("2026-01-10").iloc[0:0]):
        assert chart_viewing_pace(diary, path, months=12) is False and not path.exists()
    assert chart_viewing_pace(_watches("2026-01-10", "2026-01-11"), path, months=12) is True and path.is_file()


def test_viewing_pace_picture_and_caption_follow_the_setting(tmp: Path) -> None:
    export = tmp / "pace.zip"
    # One film a month for 15 months, then one on each of the first ten days in the last 15.
    months = [f"{2024 + n // 12}-{n % 12 + 1:02d}" for n in range(30)]
    days = [f"{month}-{day:02d}" for n, month in enumerate(months) for day in range(1, 2 if n < 15 else 11)]
    rows = [f"{day},Film {n},2000,https://boxd.it/{n},4,,,{day}" for n, day in enumerate(days)]
    with zipfile.ZipFile(export, "w") as archive:
        archive.writestr("diary.csv", "Date,Name,Year,Letterboxd URI,Rating,Rewatch,Tags,Watched Date\n" + "\n".join(rows))

    def run(pace: str | None):
        seen = {}

        def keep(fig, path, _options) -> None:
            if Path(path).name == "viewing_pace.png":
                ax = fig.axes[0]
                keys = tag_of(next(a for a in ax.lines if tag_of(a).part == "line")).key
                mean = next(a for a in ax.lines if tag_of(a).part == "mean").get_ydata()[0]
                seen["keys"] = (keys[0], keys[-1], len(keys))
                seen["text"] = (ax.get_title(), ax.get_ylabel(), ax.get_legend().get_texts()[0].get_text())
                seen["mean"] = mean
                fig.canvas.draw()
                boxes = [t.get_window_extent() for t in ax.get_xticklabels()]
                assert all(float(tick).is_integer() for tick in ax.get_yticks())
                assert len(boxes) <= 28 and all(b.x0 - a.x0 > a.height * 0.35 for a, b in zip(boxes, boxes[1:]))

        os.environ.pop("LETTERBOXD_PACE", None)
        if pace is not None:
            os.environ["LETTERBOXD_PACE"] = pace
        try:
            with capturing(keep):
                assert cal_main([str(export)]) == 0
        finally:
            os.environ.pop("LETTERBOXD_PACE", None)
        summary = json.loads(Path("diary_summary.json").read_text(encoding="utf-8"))
        assert summary["viewing_pace_title"] == seen["text"][0]
        assert summary["films_per_month"] == 5.5  # the report's own number covers the whole period
        return seen

    # The last watch is on 10 Jun 2026. Six months back, the first week starts on Monday 8 Dec 2025.
    six = {
        "keys": ("2025-12-08", "2026-06-08", 27),
        "text": ("Viewing pace by week — last 6 months", "Films per week", "mean 2.3/wk"),
        "mean": round(63 / 27, 2),
    }
    year = {
        "keys": ("2025-06-09", "2026-06-08", 53),
        "text": ("Viewing pace by week — last 12 months", "Films per week", "mean 2.3/wk"),
        "mean": round(122 / 53, 2),
    }
    # An older Worker sends no input: the workflow passes its default, a local run passes nothing.
    for pace in (None, "", "6"):
        assert run(pace) == six
    # A saved Pace of 12 still draws the last 12 months.
    assert run("12") == year
    assert run("1") == {
        "keys": ("2026-05-11", "2026-06-10", 31),
        "text": ("Viewing pace by day — last month", "Films per day", "mean 0.3/day"),
        "mean": round(10 / 31, 2),
    }
    assert run("24") == {
        "keys": ("2024-07", "2026-06", 24),
        "text": ("Viewing pace by month — last 24 months", "Films per month", "mean 6.6/mo"),
        "mean": 6.6,
    }
    assert run("all") == {
        "keys": ("2024-01", "2026-06", 30),
        "text": ("Viewing pace by month", "Films per month", "mean 5.5/mo"),
        "mean": 5.5,
    }


def test_peak_viewing_day_from_diary() -> None:
    """Peak day = calendar date with most diary Watched Date rows."""
    diary = pd.DataFrame(
        [
            {"Name": "A", "Year": 2020, "Rating": 4.0, "Watched Date": "2021-03-15"},
            {"Name": "B", "Year": 2019, "Rating": 3.0, "Watched Date": "2021-03-15"},
            {"Name": "C", "Year": 2018, "Rating": 5.0, "Watched Date": "2021-03-15"},
            {"Name": "D", "Year": 2017, "Rating": 2.0, "Watched Date": "2021-01-01"},
        ]
    )
    diary["Watched Date"] = pd.to_datetime(diary["Watched Date"])
    summary = build_diary_summary(diary, catalog=diary, watched_only=diary.iloc[0:0].copy())
    assert summary["peak_day"] == "2021-03-15"
    assert summary["peak_day_count"] == 3
    assert summary["peak_day_label"] == "15 March 2021"
    assert format_ru_calendar_date(pd.Timestamp("2021-03-15")) == "15 March 2021"


def test_diary_latest_beats_older_diary_and_ratings_csv() -> None:
    """Ocean's-style: diary 4.5 then 3.0 + ratings.csv 4.5 → effective 3.0."""
    diary = pd.DataFrame(
        [
            {
                "Name": "Ocean's Eleven",
                "Year": 2001,
                "Rating": 4.5,
                "Watched Date": pd.Timestamp("2013-02-12"),
            },
            {
                "Name": "Ocean's Eleven",
                "Year": 2001,
                "Rating": 3.0,
                "Watched Date": pd.Timestamp("2016-02-12"),
            },
        ]
    )
    ratings = pd.DataFrame(
        [{"Name": "Ocean's Eleven", "Year": 2001, "Rating": 4.5, "source": "ratings"}]
    )
    merged = merged_film_ratings(ratings, diary)
    assert len(merged) == 1
    assert float(merged.iloc[0]["Rating"]) == 3.0
    assert merged.iloc[0]["source"] == "diary"
    assert float(latest_rated_union(diary, None, ratings=ratings).iloc[0]["Rating"]) == 3.0


def test_rewatch_in_averages_mean_and_unique_threshold() -> None:
    """Yes: each rated diary row contributes; threshold still unique films."""
    diary = pd.DataFrame(
        [
            {
                "Name": "Ocean's Eleven",
                "Year": 2001,
                "Rating": 5.0,
                "Watched Date": pd.Timestamp("2013-02-12"),
            },
            {
                "Name": "Ocean's Eleven",
                "Year": 2001,
                "Rating": 3.0,
                "Watched Date": pd.Timestamp("2016-02-12"),
            },
            {
                "Name": "Other",
                "Year": 2000,
                "Rating": 4.0,
                "Watched Date": pd.Timestamp("2015-01-01"),
            },
            {
                "Name": "Third",
                "Year": 1999,
                "Rating": 2.0,
                "Watched Date": pd.Timestamp("2015-02-01"),
            },
        ]
    )
    ratings = pd.DataFrame(
        [{"Name": "Gap Only", "Year": 1990, "Rating": 4.5, "source": "ratings"}]
    )
    merged = ratings_for_averages(ratings, diary, include_rewatch_in_averages=False)
    assert unique_rated_film_count(merged) == 4
    assert len(merged) == 4
    ocean = merged[merged["Name"] == "Ocean's Eleven"].iloc[0]
    assert float(ocean["Rating"]) == 3.0

    views = ratings_for_averages(ratings, diary, include_rewatch_in_averages=True)
    assert unique_rated_film_count(views) == 4
    assert len(views) == 5  # two Ocean rows + Other + Third + Gap Only
    ocean_views = views[views["Name"] == "Ocean's Eleven"]
    assert len(ocean_views) == 2
    assert round(float(ocean_views["Rating"].mean()), 2) == 4.0

    # Entity with one unique film rated twice: mean 4.0, rated=1 (under gate T=3).
    st = {
        "Director X": {
            "count": 2,
            "rating_sum": 8.0,
            "rated": 1,
            "rating_n": 2,
        }
    }
    assert _mean_from_stats(st["Director X"]) == 4.0
    gated = _rank_named(st, by_avg=True, min_rated=3, limit=8)
    assert gated == []
    open_gate = _rank_named(st, by_avg=True, min_rated=1, limit=8)
    assert open_gate[0]["avg"] == 4.0
    assert open_gate[0]["rated"] == 1

    opts = read_chart_options({"LETTERBOXD_INCLUDE_REWATCH_IN_AVERAGES": "true"})
    assert opts.include_rewatch_in_averages is True
    opts_off = read_chart_options({})
    assert opts_off.include_rewatch_in_averages is False
    assert opts_off.show_likes is True
    assert opts_off.show_reviews is True
    assert opts_off.show_top_review is True
    assert opts_off.rating_scale == 5
    likes_off = read_chart_options(
        {"LETTERBOXD_SHOW_LIKES": "false", "LETTERBOXD_SHOW_REVIEWS": "no"}
    )
    assert likes_off.show_likes is False
    assert likes_off.show_reviews is False
    assert likes_off.show_top_review is False
    top_off = read_chart_options({"LETTERBOXD_SHOW_TOP_REVIEW": "no"})
    assert top_off.show_top_review is False
    scale_100 = read_chart_options({"LETTERBOXD_RATING_SCALE": "100"})
    assert scale_100.rating_scale == 100
    scale_5 = read_chart_options({"LETTERBOXD_RATING_SCALE": "5"})
    assert scale_5.rating_scale == 5
    pace = {raw: read_chart_options({"LETTERBOXD_PACE": raw}).pace_months for raw in ("6", "24", "all", " ALL ", "", "x", "6.5", "1", "0", "9999")}
    assert pace == {"6": 6, "24": 24, "all": None, " ALL ": None, "": 6, "x": 6, "6.5": 6, "1": 1, "0": 1, "9999": 120}
    assert opts_off.pace_months == 6
    assert read_chart_options({"LETTERBOXD_PACE": "12"}).pace_months == 12
    # Legacy env: yes → 10, no → 5.
    ten_on = read_chart_options({"LETTERBOXD_TEN_POINT_DISPLAY": "true"})
    assert ten_on.rating_scale == 10
    ten_off = read_chart_options({"LETTERBOXD_TEN_POINT_DISPLAY": "false"})
    assert ten_off.rating_scale == 5


def test_diary_wins_over_ratings_csv() -> None:
    diary = pd.DataFrame(
        [
            {
                "Name": "X",
                "Year": 2000,
                "Rating": 5.0,
                "Watched Date": pd.Timestamp("2024-01-01"),
            }
        ]
    )
    ratings = pd.DataFrame([{"Name": "X", "Year": 2000, "Rating": 2.0, "source": "ratings"}])
    merged = merged_film_ratings(ratings, diary)
    assert len(merged) == 1
    assert float(merged.iloc[0]["Rating"]) == 5.0
    assert merged.iloc[0]["source"] == "diary"


def test_diary_fallback_when_no_ratings_csv(tmp: Path) -> None:
    diary_csv = """Date,Name,Year,Letterboxd URI,Rating,Rewatch,Tags,Watched Date
2024-01-02,A,2020,https://boxd.it/a,4.0,,,2024-01-01
2024-02-01,A,2020,https://boxd.it/a2,5.0,Yes,,2024-02-01
"""
    zip_path = tmp / "diary-only.zip"
    _write_zip(zip_path, diary_csv, None, None)
    diary, catalog, only, film_ratings = load_export(zip_path)
    assert len(only) == 0
    assert len(load_ratings(zip_path)) == 0
    assert len(film_ratings) == 1
    assert float(film_ratings.iloc[0]["Rating"]) == 5.0
    assert (
        build_diary_summary(
            diary, catalog=catalog, watched_only=only, film_ratings=film_ratings
        )["unique_films"]
        == 1
    )


def test_watch_window_keeps_undated_out_unless_asked() -> None:
    """Custom range: in-window diary only. Undated flag adds films with no diary date."""
    diary = pd.DataFrame(
        [
            {"Name": "In Range", "Year": 2010, "Rating": 4.0, "Watched Date": "2024-06-15", "source": "diary"},
            {"Name": "Outside", "Year": 2011, "Rating": 2.0, "Watched Date": "2020-01-01", "source": "diary"},
        ]
    )
    diary["Watched Date"] = pd.to_datetime(diary["Watched Date"])
    watched = pd.DataFrame(
        [
            {"Name": "Watched Only", "Year": 2012, "Rating": pd.NA, "Watched Date": pd.NaT, "source": "watched"},
            {"Name": "In Range", "Year": 2010, "Rating": pd.NA, "Watched Date": pd.NaT, "source": "watched"},
        ]
    )
    ratings = pd.DataFrame(
        [
            {"Name": "Ratings Only", "Year": 2013, "Rating": 5.0, "Watched Date": pd.NaT, "source": "ratings"},
            {"Name": "Outside", "Year": 2011, "Rating": 3.5, "Watched Date": pd.NaT, "source": "ratings"},
        ]
    )
    _diary, catalog, _only, film_ratings = scope_letterboxd_frames(
        diary, watched, ratings, date_from="2024-06-01", date_to="2024-06-30", include_undated=False
    )
    assert set(catalog["Name"]) == {"In Range"}
    assert set(film_ratings["Name"]) == {"In Range"}

    _diary, catalog, only, film_ratings = scope_letterboxd_frames(
        diary, watched, ratings, date_from="2024-06-01", date_to="2024-06-30", include_undated=True
    )
    assert set(catalog["Name"]) == {"In Range", "Watched Only", "Ratings Only"}
    assert set(only["Name"]) == {"Watched Only", "Ratings Only"}
    undated = catalog[catalog["Name"] != "In Range"]
    assert undated["Watched Date"].isna().all()
    assert "Outside" not in set(catalog["Name"])
    assert set(film_ratings["Name"]) == {"In Range", "Ratings Only"}


def test_watch_time_grain_cutoffs() -> None:
    assert watch_time_grain("2024-01-01", "2024-02-14") == "day"  # 45 inclusive days
    assert watch_time_grain("2024-01-01", "2024-02-15") == "month"  # 46 days, 2 months
    assert watch_time_grain("2024-01-01", "2025-06-01") == "month"  # 18 inclusive months
    assert watch_time_grain("2024-01-01", "2025-07-01") == "year"
    short = pd.DataFrame(
        [
            {"Name": "A", "Year": 2020, "Rating": 4.0, "Watched Date": "2024-03-01"},
            {"Name": "B", "Year": 2019, "Rating": 3.0, "Watched Date": "2024-03-10"},
        ]
    )
    short["Watched Date"] = pd.to_datetime(short["Watched Date"])
    start, end = resolve_watch_bounds(short)
    assert watch_time_grain(start, end) == "day"
    win_start, win_end = resolve_watch_bounds(short, "2010-01-01", "2020-12-31")
    assert watch_time_grain(win_start, win_end) == "year"

    means = diary_rating_means_by_watch_year(short, grain="day")
    assert len(means) == 2  # rated buckets only, no zero days


def test_count_avg_label_and_usa_english_filter() -> None:
    assert format_count_avg_label(4.25, 3, 3) == "4.25"
    assert "n=" not in format_count_avg_label(4.25, 17, 3)
    assert format_count_avg_label(1.94, 17, 3) == "1.94"
    assert format_count_avg_label(4.25, 2, 3) == "—"
    assert format_count_avg_label(None, 5, 3) == "—"
    assert format_count_avg_label(4.25, 3, 3, scale=10) == "8.50"
    assert format_count_avg_label(3.5, 5, 3, scale=10) == "7.00"
    assert is_usa_country("U.S.A.")
    assert is_usa_country("United States")
    assert not is_usa_country("France")
    assert is_english_language("en")
    assert is_english_language("английский")
    assert not is_english_language("fr")
    assert _filter_entity_names("countries", ["France", "USA"], include_usa=False) == ["France"]
    assert _filter_entity_names("languages", ["en", "ja"], include_english=False) == ["ja"]
    assert is_drama_genre("Drama")
    assert is_drama_genre("drama")
    assert not is_drama_genre("Comedy")
    assert is_comedy_genre("Comedy")
    assert not is_comedy_genre("Thriller")
    assert _filter_genre_names(
        ["Drama", "Comedy", "Thriller"], include_drama=False, include_comedy=False
    ) == ["Thriller"]
    assert _filter_genre_names(["Drama", "Action"], include_drama=False) == ["Action"]
    assert _filter_genre_names(["Comedy", "Horror"], include_comedy=False) == ["Horror"]
    assert _filter_genre_names(["Drama", "Comedy"]) == ["Drama", "Comedy"]
    assert parse_exclude_keywords("Wood, 2001") == ("Wood", "2001")
    assert parse_exclude_keywords('["Elijah Wood", "2001"]') == ("Elijah Wood", "2001")
    assert parse_exclude_keywords("wood, Wood, WOOD") == ("wood",)
    assert label_matches_exclude_keywords("Elijah Wood", ("wood",))
    assert label_matches_exclude_keywords("2001", ("2001",))
    assert not label_matches_exclude_keywords("Peter Jackson", ("wood",))
    assert parse_search_keywords("Elijah Wood, 2001") == ("Elijah Wood", "2001")
    assert parse_search_keywords("wood, Wood") == ("wood",)
    assert field_values_match_keyword(["Elijah Wood", "Sean Astin"], "wood")
    assert not field_values_match_keyword(["Peter Jackson"], "wood")
    meta = {
        "genres": ["Adventure", "Fantasy"],
        "directors": ["Peter Jackson"],
        "cast": ["Elijah Wood", "Ian McKellen"],
        "companies": ["New Line Cinema"],
        "countries": ["New Zealand", "United States of America"],
        "original_language": "en",
        "tmdb_release_year": 2001,
    }
    assert film_search_match_sites(meta, ["2001"], "Elijah Wood") == ["actor"]
    assert film_search_match_sites(meta, ["2001"], "jackson") == ["director"]
    assert film_search_match_sites(meta, ["2001"], "Fantasy") == ["genre"]
    assert film_search_match_sites(meta, ["2001"], "English") == ["language"]
    assert film_search_match_sites(meta, ["2001"], "2001") == ["year"]
    assert film_search_match_sites(meta, ["2001"], "New Line") == ["studio"]
    catalog = pd.DataFrame(
        [
            {"Name": "The Fellowship of the Ring", "Year": 2001},
            {"Name": "Other Film", "Year": 1999},
        ]
    )
    cache = {
        "The Fellowship of the Ring|||2001": meta,
        "Other Film|||1999": {
            "genres": [],
            "directors": [],
            "cast": [],
            "companies": [],
            "countries": [],
            "original_language": "",
        },
    }
    lists = build_search_keyword_lists(catalog, cache, ["Elijah Wood"])
    assert len(lists) == 1
    assert lists[0]["keyword"] == "Elijah Wood"
    assert len(lists[0]["films"]) == 1
    assert lists[0]["films"][0]["name"] == "The Fellowship of the Ring"
    assert lists[0]["films"][0]["matched"] == ["actor"]
    assert lists[0]["films"][0]["ratings"] == ["—"]  # no diary / ratings.csv
    assert lists[0]["films"][0]["liked"] is False
    assert build_search_keyword_lists(catalog, cache, []) == []
    assert format_search_rating_slot(5) == "5"
    assert format_search_rating_slot(3.5) == "3.5"
    assert format_search_rating_slot(None) == "—"
    assert format_search_rating_slot(3.5, scale=10) == "7"
    assert format_search_rating_slot(4.25, scale=10) == "8.5"
    assert format_search_rating_slot(5, scale=10) == "10"
    diary_slots = pd.DataFrame(
        [
            {
                "Name": "The Fellowship of the Ring",
                "Year": 2001,
                "Rating": 5.0,
                "Watched Date": pd.Timestamp("2021-09-10"),
            },
            {
                "Name": "The Fellowship of the Ring",
                "Year": 2001,
                "Rating": np.nan,
                "Watched Date": pd.Timestamp("2021-09-12"),
            },
            {
                "Name": "The Fellowship of the Ring",
                "Year": 2001,
                "Rating": 3.5,
                "Watched Date": pd.Timestamp("2022-01-01"),
            },
        ]
    )
    ratings_csv = pd.DataFrame(
        [{"Name": "The Fellowship of the Ring", "Year": 2001, "Rating": 4.0}]
    )
    # Diary order oldest→newest; empty diary rating falls back to ratings.csv.
    assert watch_rating_slots_for_film(
        "The Fellowship of the Ring", 2001, diary_slots, {"The Fellowship of the Ring|||2001": 4.0}
    ) == ["5", "4", "3.5"]
    # No diary → one watched-only slot from ratings.csv.
    assert watch_rating_slots_for_film(
        "The Fellowship of the Ring", 2001, diary_slots.iloc[0:0], {"The Fellowship of the Ring|||2001": 4.0}
    ) == ["4"]
    assert watch_rating_slots_for_film("Missing", 1999, diary_slots.iloc[0:0], {}) == ["—"]
    # Empty diary slots with no ratings.csv stay dashes (slot count = diary rows).
    assert watch_rating_slots_for_film(
        "The Fellowship of the Ring",
        2001,
        diary_slots.assign(Rating=np.nan),
        {},
    ) == ["—", "—", "—"]
    with_diary = build_search_keyword_lists(
        catalog,
        cache,
        ["Elijah Wood"],
        diary=diary_slots,
        ratings_csv=ratings_csv,
    )
    assert with_diary[0]["films"][0]["ratings"] == ["5", "4", "3.5"]
    liked = pd.DataFrame([{"Name": "The Fellowship of the Ring", "Year": 2001}])
    with_like = build_search_keyword_lists(
        catalog,
        cache,
        ["Elijah Wood"],
        diary=diary_slots,
        ratings_csv=ratings_csv,
        liked_films=liked,
    )
    assert with_like[0]["films"][0]["liked"] is True
    assert with_like[0]["films"][0]["ratings"] == ["5", "4", "3.5"]
    assert liked_film_keys(liked) == {"The Fellowship of the Ring|||2001"}
    opts = read_chart_options(
        {
            "LETTERBOXD_SEARCH_KEYWORDS": "Wood,2001",
            "LETTERBOXD_EXCLUDE_KEYWORDS": "",
        }
    )
    assert opts.search_keywords == ("Wood", "2001")
    assert format_single_rating_label(4.5) == "4.50"
    assert format_single_rating_label(None) == "—"
    assert format_single_rating_label(4.5, scale=10) == "9.00"
    assert display_rating_value(3.5, scale=10) == 7.0
    assert format_rating_number(4.25, scale=10) == "8.50"
    assert format_rating_compact(4.25, scale=10) == "8.5"
    assert average_rating_axis_label(scale=5) == "Average rating (out of 5)"
    assert average_rating_axis_label(scale=10) == "Average rating (out of 10)"
    assert average_rating_axis_label(scale=100) == "Average rating (out of 100)"
    # Scale full-precision means, then round — not round-to-2dp then ×(scale/5).
    # 10/3 ≈ 3.333… → ×2 = 6.666… → "6.67"; round(10/3, 2)*2 would be "6.66".
    assert format_rating_number(10 / 3, scale=10) == "6.67"
    assert format_rating_number(10 / 3, scale=5) == "3.33"
    # scale ≥ 100 → integer after ×(scale/5): 10/3 × 20 ≈ 66.67 → 67
    assert format_rating_number(10 / 3, scale=100) == "67"
    assert format_count_avg_label(10 / 3, 5, 3, scale=10) == "6.67"
    assert format_count_avg_label(10 / 3, 5, 3, scale=100) == "67"
    # General scale rules (beyond wizard 5/10/100): >10 → 1dp, <5 → 3dp.
    assert format_rating_number(10 / 3, scale=20) == "13.3"
    assert format_rating_number(10 / 3, scale=2) == "1.333"
    from letterboxd_options import display_rating_decimals

    assert display_rating_decimals(100) == 0
    assert display_rating_decimals(20) == 1
    assert display_rating_decimals(10) == 2
    assert display_rating_decimals(5) == 2
    assert display_rating_decimals(2) == 3
    ten_slots = watch_rating_slots_for_film(
        "The Fellowship of the Ring",
        2001,
        diary_slots,
        {"The Fellowship of the Ring|||2001": 4.0},
        scale=10,
    )
    assert ten_slots == ["10", "8", "7"]


def test_load_liked_films_from_zip(tmp: Path) -> None:
    """likes/films.csv Name+Year; missing file → empty; diary has no Like column."""
    diary_csv = """Date,Name,Year,Letterboxd URI,Rating,Rewatch,Tags,Watched Date
2024-01-02,Liked Film,2020,https://boxd.it/aaa,4.0,,,2024-01-01
2024-01-03,Other Film,2019,https://boxd.it/bbb,3.0,,,2024-01-02
"""
    likes_csv = """Date,Name,Year,Letterboxd URI
2024-02-01,Liked Film,2020,https://boxd.it/film1
2024-02-02,"Paris, Texas",1984,https://boxd.it/29Ts
"""
    zip_path = tmp / "with_likes.zip"
    _write_zip(zip_path, diary_csv, liked_films=likes_csv)
    liked = load_liked_films(zip_path)
    keys = liked_film_keys(liked)
    assert keys == {"Liked Film|||2020", "Paris, Texas|||1984"}
    assert list(liked["Date"].dt.strftime("%Y-%m-%d")) == ["2024-02-01", "2024-02-02"]

    zip_no_likes = tmp / "no_likes.zip"
    _write_zip(zip_no_likes, diary_csv)
    assert liked_film_keys(load_liked_films(zip_no_likes)) == set()

    diary, catalog, _only, _ratings = load_export(zip_path)
    cache = {
        "Liked Film|||2020": {
            "genres": ["Drama"],
            "directors": [],
            "cast": [],
            "companies": [],
            "countries": [],
            "original_language": "en",
        },
        "Other Film|||2019": {
            "genres": ["Drama"],
            "directors": [],
            "cast": [],
            "companies": [],
            "countries": [],
            "original_language": "en",
        },
    }
    lists = build_search_keyword_lists(
        catalog,
        cache,
        ["Drama"],
        diary=diary,
        liked_films=liked,
    )
    by_name = {f["name"]: f for f in lists[0]["films"]}
    assert by_name["Liked Film"]["liked"] is True
    assert by_name["Other Film"]["liked"] is False


def test_load_reviewed_films_from_zip(tmp: Path) -> None:
    """reviews.csv keeps Date + all rows; keys unique; skip likes/reviews.csv."""
    diary_csv = """Date,Name,Year,Letterboxd URI,Rating,Rewatch,Tags,Watched Date
2024-01-02,Reviewed Film,2020,https://boxd.it/aaa,4.0,,,2024-01-01
2024-01-03,Other Film,2019,https://boxd.it/bbb,3.0,,,2024-01-02
"""
    reviews_csv = """Date,Name,Year,Letterboxd URI,Rating,Rewatch,Review,Tags,Watched Date
2024-01-02,Reviewed Film,2020,https://boxd.it/rev1,4.0,,great,,2024-01-01
2024-01-10,Reviewed Film,2020,https://boxd.it/rev2,4.0,Yes,again,,2024-01-09
2024-02-01,"Paris, Texas",1984,https://boxd.it/rev3,5.0,,note,,2024-02-01
"""
    zip_path = tmp / "with_reviews.zip"
    _write_zip(zip_path, diary_csv, reviews=reviews_csv)
    reviewed = load_reviewed_films(zip_path)
    keys = reviewed_film_keys(reviewed)
    # Unique Name+Year even with two review rows for Reviewed Film.
    assert keys == {"Reviewed Film|||2020", "Paris, Texas|||1984"}
    # Date-bound charts need every review row and its logged Date.
    assert len(reviewed) == 3
    assert "Date" in reviewed.columns
    assert "Review" in reviewed.columns
    assert reviewed["Date"].notna().all()
    assert "great" in set(reviewed["Review"].astype(str))

    zip_no = tmp / "no_reviews.zip"
    _write_zip(zip_no, diary_csv)
    assert reviewed_film_keys(load_reviewed_films(zip_no)) == set()

    # likes/reviews.csv alone must not count as film reviews.
    zip_likes_only = tmp / "likes_reviews_only.zip"
    with zipfile.ZipFile(zip_likes_only, "w") as zf:
        zf.writestr("diary.csv", diary_csv)
        zf.writestr(
            "likes/reviews.csv",
            "Date,Letterboxd URI\n2024-01-01,https://boxd.it/someone-else\n",
        )
    assert reviewed_film_keys(load_reviewed_films(zip_likes_only)) == set()

    lists = build_search_keyword_lists(
        load_export(zip_path)[1],
        {
            "Reviewed Film|||2020": {
                "genres": ["Drama"],
                "directors": [],
                "cast": [],
                "companies": [],
                "countries": [],
                "original_language": "en",
            },
            "Other Film|||2019": {
                "genres": ["Drama"],
                "directors": [],
                "cast": [],
                "companies": [],
                "countries": [],
                "original_language": "en",
            },
        },
        ["Drama"],
        diary=load_export(zip_path)[0],
        reviewed_films=reviewed,
    )
    by_name = {f["name"]: f for f in lists[0]["films"]}
    assert by_name["Reviewed Film"]["reviewed"] is True
    assert by_name["Other Film"]["reviewed"] is False


def test_review_counts_by_date_grain_not_watch_year() -> None:
    """≡ buckets use review Date; watch year of the film must not credit the tip."""
    # Watched in 2024; review logged in 2026. Two 2026 rows for same film → count 1.
    reviews = pd.DataFrame(
        [
            {
                "Name": "Old Watch",
                "Year": 1999,
                "Date": pd.Timestamp("2026-03-01"),
            },
            {
                "Name": "Old Watch",
                "Year": 1999,
                "Date": pd.Timestamp("2026-06-15"),
            },
            {
                "Name": "Same Year",
                "Year": 2010,
                "Date": pd.Timestamp("2024-05-01"),
            },
            {
                "Name": "No Date",
                "Year": 2011,
                "Date": pd.NaT,
            },
        ]
    )
    by_year = review_counts_by_date_grain(reviews, [2024, 2025, 2026], grain="year")
    assert by_year == [1, 0, 1]

    # 2026-03-01 Sunday (6), 2026-06-15 Monday (0), 2024-05-01 Wednesday (2).
    by_wd = review_counts_by_date_grain(reviews, range(7), grain="weekday")
    assert by_wd[6] == 1  # Old Watch on Sunday
    assert by_wd[0] == 1  # Old Watch again on Monday (per-weekday unique)
    assert by_wd[2] == 1  # Same Year on Wednesday
    assert sum(by_wd) == 3

    by_month = review_counts_by_date_grain(
        reviews, range(1, 13), grain="calendar_month"
    )
    assert by_month[2] == 1  # March → Old Watch
    assert by_month[4] == 1  # May → Same Year
    assert by_month[5] == 1  # June → Old Watch again (per-month unique)


def test_most_reviewed_by_row_count_requires_more_than_one() -> None:
    """Library-wide Most reviewed: only films with >1 review row; omit singles."""
    reviews = pd.DataFrame(
        [
            {"Name": "Once", "Year": 2000, "Date": "2024-01-01"},
            {"Name": "Twice", "Year": 2001, "Date": "2024-01-02"},
            {"Name": "Twice", "Year": 2001, "Date": "2024-02-02"},
            {"Name": "Thrice", "Year": 2002, "Date": "2024-03-01"},
            {"Name": "Thrice", "Year": 2002, "Date": "2024-03-02"},
            {"Name": "Thrice", "Year": 2002, "Date": "2024-03-03"},
        ]
    )
    assert review_row_counts_by_film(reviews) == {
        "Once|||2000": 1,
        "Twice|||2001": 2,
        "Thrice|||2002": 3,
    }
    ranked = most_reviewed_by_row_count(reviews, top_n=10, min_reviews=2)
    assert ranked == [("Thrice (2002)", 3), ("Twice (2001)", 2)]
    assert most_reviewed_by_row_count(
        reviews.iloc[:1], top_n=10, min_reviews=2
    ) == []


def main() -> int:
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        os.chdir(tmp)
        test_union_and_diary_wins(tmp)
        test_watch_year_avg_uses_each_diary_rating()
        test_films_per_month_of_the_report_covers_the_whole_diary()
        test_viewing_pace_step_follows_the_months_shown()
        test_viewing_pace_by_week()
        test_viewing_pace_week_likes_and_reviews(tmp)
        test_viewing_pace_by_day()
        test_viewing_pace_by_month()
        test_pace_columns_split_views_equally()
        test_pace_columns_show_the_most_common_groups()
        test_pace_columns_of_ratings_and_decades(tmp)
        test_rating_legend_is_the_same_for_every_window(tmp)
        test_pace_columns_have_all_totals_or_none(tmp)
        test_viewing_pace_needs_two_points(tmp)
        test_viewing_pace_picture_and_caption_follow_the_setting(tmp)
        test_peak_viewing_day_from_diary()
        test_diary_latest_beats_older_diary_and_ratings_csv()
        test_rewatch_in_averages_mean_and_unique_threshold()
        test_diary_wins_over_ratings_csv()
        test_diary_fallback_when_no_ratings_csv(tmp)
        test_watch_window_keeps_undated_out_unless_asked()
        test_watch_time_grain_cutoffs()
        test_count_avg_label_and_usa_english_filter()
        test_load_liked_films_from_zip(tmp)
        test_load_reviewed_films_from_zip(tmp)
        test_review_counts_by_date_grain_not_watch_year()
        test_most_reviewed_by_row_count_requires_more_than_one()
    print("test_letterboxd_export: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

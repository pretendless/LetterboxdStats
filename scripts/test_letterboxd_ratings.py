#!/usr/bin/env python3
"""Unique-film rating dedupe + «выше оценка» threshold helper."""

from __future__ import annotations

import pandas as pd

from letterboxd_calendar_charts import build_diary_summary
from letterboxd_genre_charts import _paired_ranks, _rank_named
from letterboxd_ratings import (
    MIN_RATED_FOR_TOP,
    film_identity_series,
    latest_rated_per_film,
    passes_rated_threshold,
)
from letterboxd_top_charts import TOP_N_DEFAULT


def _diary_five_plus_one() -> pd.DataFrame:
    """Film A rated on 5 diary rows (distinct entry URIs) + film B once → 2 unique."""
    rows = []
    for i in range(5):
        rows.append(
            {
                "Name": "Film A",
                "Year": 2020,
                "Letterboxd URI": f"https://boxd.it/entry-a-{i}",
                "Rating": 3.0 + (i * 0.5) % 2,  # vary a bit; latest wins
                "Watched Date": f"2024-0{i + 1}-01",
            }
        )
    rows.append(
        {
            "Name": "Film B",
            "Year": 2021,
            "Letterboxd URI": "https://boxd.it/entry-b",
            "Rating": 5.0,
            "Watched Date": "2024-06-01",
        }
    )
    df = pd.DataFrame(rows)
    df["Watched Date"] = pd.to_datetime(df["Watched Date"])
    return df


def test_passes_rated_threshold_helper() -> None:
    assert MIN_RATED_FOR_TOP == 4
    assert passes_rated_threshold(0) is False
    assert passes_rated_threshold(2) is False
    assert passes_rated_threshold(3) is False
    assert passes_rated_threshold(4) is True  # inclusive ≥ 4
    assert passes_rated_threshold(5) is True
    assert passes_rated_threshold(2, min_rated=3) is False
    assert passes_rated_threshold(3, min_rated=3) is True


def test_five_plus_one_rewatches_are_two_unique_films() -> None:
    diary = _diary_five_plus_one()
    # Distinct entry URIs must NOT inflate identity.
    assert film_identity_series(diary).nunique() == 2
    latest = latest_rated_per_film(diary)
    assert len(latest) == 2, f"expected 2 unique rated films, got {len(latest)}"
    assert set(latest["Name"]) == {"Film A", "Film B"}
    # Latest watch of A is 2024-05-01 (i=4) → rating 3.0 + (4*0.5)%2 = 3.0
    a = latest[latest["Name"] == "Film A"].iloc[0]
    assert float(a["Rating"]) == 3.0
    assert not passes_rated_threshold(len(latest))


def test_threshold_blocks_rating_top_for_five_plus_one() -> None:
    """Entity with rated=2 (unique) must not appear in «выше оценка»."""
    diary = _diary_five_plus_one()
    latest = latest_rated_per_film(diary)
    rated_n = int(len(latest))
    assert rated_n == 2
    assert not passes_rated_threshold(rated_n)

    # Simulate a genre/director bucket fed only these two unique ratings.
    stats = {
        "Drama": {
            "count": 6,  # watch hits may still count every diary row
            "rating_sum": float(latest["Rating"].sum()),
            "rated": rated_n,
        }
    }
    by_rating = _rank_named(stats, by_avg=True, min_rated=MIN_RATED_FOR_TOP, limit=8)
    assert by_rating == [], by_rating

    # Same bucket with exactly 4 unique rated films now passes (≥ 4).
    stats4 = {
        "Drama": {"count": 4, "rating_sum": 16.0, "rated": 4},
    }
    by_rating4 = _rank_named(stats4, by_avg=True, min_rated=MIN_RATED_FOR_TOP, limit=8)
    assert len(by_rating4) == 1
    assert by_rating4[0]["rated"] == 4


def test_release_year_top_uses_unique_rated() -> None:
    """build_diary_summary must not show release-year rating top for 5+1 same year."""
    diary = _diary_five_plus_one()
    # Put both films in the same release year so one bucket has rated=2.
    diary = diary.copy()
    diary["Year"] = 2020
    summary = build_diary_summary(diary, catalog=diary, watched_only=diary.iloc[0:0].copy())
    assert summary["rated_count"] == 2
    assert summary["top_rated_release_years"] == []


def _names(rows) -> set[str]:
    return {r["name"] for r in rows}


def _threshold_diary():
    """Often 5 hits / 5 rated, Short 4/4, Once 1/1, Rewatch 5 diary hits / 1 rated film."""
    rows = []
    cache = {}

    def add(name, year, rating, date, *, director, actor, studio, country="USA", lang="en", genres=("Comedy",)):
        rows.append(
            {
                "Name": name,
                "Year": year,
                "Rating": rating,
                "Watched Date": date,
                "Genre list": list(genres),
            }
        )
        cache[f"{name}|||{year}"] = {
            "directors": [director],
            "cast": [actor],
            "companies": [studio],
            "countries": [country],
            "original_language": lang,
            "genres": list(genres),
        }

    for i in range(5):
        add(
            f"Often {i}",
            2000 + i,
            4.0,
            f"2020-01-{i + 1:02d}",
            director="Often",
            actor="Star",
            studio="Big",
        )
    for i in range(4):
        add(
            f"Short {i}",
            2010 + i,
            3.0,
            f"2021-02-{i + 1:02d}",
            director="Short",
            actor="Brief",
            studio="Mid",
        )
    add(
        "Once Film",
        1999,
        5.0,
        "2022-03-01",
        director="Once",
        actor="Bit",
        studio="Tiny",
        country="France",
        lang="fr",
        genres=("Drama",),
    )
    for i in range(5):
        add(
            "Rewatch Film",
            2010,
            4.0 - i * 0.5,
            f"2023-04-{i + 1:02d}",
            director="Rewatch",
            actor="Repeat",
            studio="Loop",
        )
    diary = pd.DataFrame(rows)
    diary["Watched Date"] = pd.to_datetime(diary["Watched Date"])
    return diary, cache


def _chart_labels(chart_deep_count_tops, top_charts, diary, cache, avg_maps, min_rated):
    from pathlib import Path

    captured = []
    real = top_charts.chart_stacked_count_hbar

    def grab(labels, years, matrix, palette, path, **kwargs):
        captured.append(
            {
                "key": Path(path).stem,
                "labels": list(labels),
                "avg": list(kwargs.get("avg_labels") or []),
            }
        )
        return True

    out = Path("/tmp/lb-threshold-watch")
    out.mkdir(parents=True, exist_ok=True)
    keys = [
        "watches_by_genre",
        "watches_by_country",
        "watches_by_director",
        "watches_by_actor",
        "watches_by_language",
        "watches_by_studio",
    ]
    paths = {key: out / f"{key}.png" for key in keys}
    top_charts.chart_stacked_count_hbar = grab
    try:
        chart_deep_count_tops(
            diary,
            cache,
            paths,
            top_n=10,
            min_rated=min_rated,
            avg_maps=avg_maps,
        )
    finally:
        top_charts.chart_stacked_count_hbar = real
    found = {row["key"]: dict(zip(row["labels"], row["avg"])) for row in captured}
    return found


def test_person_studio_watch_membership_uses_wizard_threshold() -> None:
    """Director, actor, and studio bars and JSON lists use T on hits.

    A name with diary hits ≥ T stays even when unique rated films are below T;
    the colored mean is still a dash in that case. T = 1 includes a single hit.
    Genres, countries, and languages stay at one hit. Rating tops stay on
    unique rated films. A person-count env var cannot bypass T.
    """
    import os
    from pathlib import Path

    import letterboxd_genre_charts as genre_charts
    import letterboxd_top_charts as top_charts
    from letterboxd_genre_charts import aggregate_person_stats, chart_deep_count_tops, rank_genres

    src = Path(genre_charts.__file__).read_text(encoding="utf-8")
    assert "LETTERBOXD_MIN_PERSON_COUNT" not in src
    assert "LETTERBOXD_MIN_COMPANY_COUNT" not in src
    assert "MIN_PERSON_COUNT" not in src
    assert "MIN_COMPANY_COUNT" not in src

    diary, cache = _threshold_diary()
    os.environ["LETTERBOXD_MIN_PERSON_COUNT"] = "50"
    os.environ["LETTERBOXD_MIN_COMPANY_COUNT"] = "50"
    try:
        deep = aggregate_person_stats(diary, cache, diary=diary, top_n=10, min_rated=5)
        genres_c, genres_r, _genres_w, genre_avgs = rank_genres(
            diary, diary=diary, limit_count=10, limit_rating=10, min_rated=5
        )
        avg_maps = dict(deep["avg_maps"])
        avg_maps["genres"] = genre_avgs
        charts = _chart_labels(chart_deep_count_tops, top_charts, diary, cache, avg_maps, 5)
        low = aggregate_person_stats(diary, cache, diary=diary, top_n=10, min_rated=1)
        low_charts = _chart_labels(chart_deep_count_tops, top_charts, diary, cache, avg_maps, 1)
    finally:
        os.environ.pop("LETTERBOXD_MIN_PERSON_COUNT", None)
        os.environ.pop("LETTERBOXD_MIN_COMPANY_COUNT", None)

    assert _names(deep["directors"]) == {"Often", "Rewatch"}
    assert _names(deep["directors_by_rating"]) == {"Often"}
    assert _names(deep["actors"]) == {"Star", "Repeat"}
    assert _names(deep["actors_by_rating"]) == {"Star"}
    assert _names(deep["companies"]) == {"Big", "Loop"}
    assert _names(deep["companies_by_rating"]) == {"Big"}
    assert "France" in _names(deep["countries"])
    assert "fr" in _names(deep["languages"])
    assert "Drama" in _names(genres_c)
    assert "Drama" not in _names(genres_r)

    assert set(charts["watches_by_director"]) == {"Often", "Rewatch"}
    assert charts["watches_by_director"]["Often"] == "4.00"
    assert charts["watches_by_director"]["Rewatch"] == "—"
    assert set(charts["watches_by_actor"]) == {"Star", "Repeat"}
    assert charts["watches_by_actor"]["Repeat"] == "—"
    assert set(charts["watches_by_studio"]) == {"Big", "Loop"}
    assert charts["watches_by_studio"]["Loop"] == "—"
    assert "Drama" in charts["watches_by_genre"]
    assert "France" in charts["watches_by_country"]
    assert charts["watches_by_country"]["France"] == "—"
    assert "French" in charts["watches_by_language"]

    assert {"Often", "Rewatch", "Short", "Once"} <= _names(low["directors"])
    assert "Once" in _names(low["directors_by_rating"])
    assert {"Often", "Rewatch", "Short", "Once"} <= set(low_charts["watches_by_director"])
    assert low_charts["watches_by_director"]["Once"] == "5.00"
    assert "Bit" in low_charts["watches_by_actor"]
    assert "Tiny" in low_charts["watches_by_studio"]


def test_unrated_liked_film_still_counts() -> None:
    """A like counts on every list even when that film has no rating."""
    from pathlib import Path

    import letterboxd_top_charts as top_charts
    from letterboxd_genre_charts import aggregate_person_stats, rank_genres
    from letterboxd_top_charts import chart_diary_entity_stacked

    rows = []
    cache = {}

    def add(name, year, rating, date, *, genre, director):
        rows.append(
            {
                "Name": name,
                "Year": year,
                "Rating": rating,
                "Watched Date": date,
                "Genre list": [genre],
            }
        )
        cache[f"{name}|||{year}"] = {
            "directors": [director],
            "cast": ["Lead"],
            "companies": ["Studio"],
            "countries": ["UK"],
            "original_language": "en",
            "genres": [genre],
        }

    for i in range(4):
        add(
            f"Rated Doc {i}",
            2010,
            4.0,
            f"2024-01-{i + 1:02d}",
            genre="Documentary",
            director="Doc Dir",
        )
    add(
        "Liked Unrated Doc",
        2010,
        None,
        "2024-02-01",
        genre="Documentary",
        director="Doc Dir",
    )
    add(
        "Rated Liked Doc",
        2010,
        5.0,
        "2024-03-01",
        genre="Documentary",
        director="Doc Dir",
    )
    diary = pd.DataFrame(rows)
    diary["Watched Date"] = pd.to_datetime(diary["Watched Date"])
    liked_keys = {"Liked Unrated Doc|||2010", "Rated Liked Doc|||2010"}

    by_count, by_rating, _worst, _avgs = rank_genres(
        diary,
        diary=diary,
        limit_count=10,
        limit_rating=10,
        min_rated=4,
        liked_keys=liked_keys,
    )
    doc_count = next(row for row in by_count if row["name"] == "Documentary")
    doc_rating = next(row for row in by_rating if row["name"] == "Documentary")
    assert doc_count["liked_count"] == 2
    assert doc_rating["liked_count"] == 2
    assert doc_rating["rated"] == 5
    assert abs(float(doc_rating["avg"]) - 4.2) < 1e-9

    deep = aggregate_person_stats(
        diary,
        cache,
        diary=diary,
        top_n=10,
        min_rated=4,
        liked_keys=liked_keys,
    )
    director_count = next(row for row in deep["directors"] if row["name"] == "Doc Dir")
    director_rating = next(
        row for row in deep["directors_by_rating"] if row["name"] == "Doc Dir"
    )
    country_rating = next(
        row for row in deep["countries_by_rating"] if row["name"] == "UK"
    )
    assert director_count["liked_count"] == 2
    assert director_rating["liked_count"] == 2
    assert country_rating["liked_count"] == 2
    assert director_rating["rated"] == 5

    summary = build_diary_summary(
        diary,
        catalog=diary,
        watched_only=diary.iloc[0:0].copy(),
        min_rated=4,
        liked_keys=liked_keys,
    )
    year_row = next(
        row for row in summary["top_rated_release_years"] if row["year"] == 2010
    )
    assert year_row["liked_count"] == 2
    assert year_row["rated"] == 5

    captured = {}
    real = top_charts.chart_stacked_count_hbar

    def grab(labels, years, matrix, palette, path, **kwargs):
        captured["liked"] = list(kwargs.get("liked_counts") or [])
        captured["labels"] = list(labels)
        return True

    top_charts.chart_stacked_count_hbar = grab
    try:
        chart_diary_entity_stacked(
            diary,
            Path("/tmp/lb-unrated-likes.png"),
            names_for_row=lambda row: list(row.get("Genre list") or []),
            title="Genres",
            catalog=diary,
            liked_keys=liked_keys,
            min_rated=4,
        )
    finally:
        top_charts.chart_stacked_count_hbar = real
    assert captured["liked"] == [2]


def test_unrated_reviewed_film_still_counts() -> None:
    """A review counts on every list even when that film has no rating."""
    from pathlib import Path

    import letterboxd_top_charts as top_charts
    from letterboxd_genre_charts import aggregate_person_stats, rank_genres
    from letterboxd_top_charts import chart_diary_entity_stacked

    rows = []
    cache = {}

    def add(name, year, rating, date, *, genre, director):
        rows.append(
            {
                "Name": name,
                "Year": year,
                "Rating": rating,
                "Watched Date": date,
                "Genre list": [genre],
            }
        )
        cache[f"{name}|||{year}"] = {
            "directors": [director],
            "cast": ["Lead"],
            "companies": ["Studio"],
            "countries": ["UK"],
            "original_language": "en",
            "genres": [genre],
        }

    for i in range(4):
        add(
            f"Rated Doc {i}",
            2010,
            4.0,
            f"2024-01-{i + 1:02d}",
            genre="Documentary",
            director="Doc Dir",
        )
    add(
        "Reviewed Unrated Doc",
        2010,
        None,
        "2024-02-01",
        genre="Documentary",
        director="Doc Dir",
    )
    add(
        "Rated Reviewed Doc",
        2010,
        5.0,
        "2024-03-01",
        genre="Documentary",
        director="Doc Dir",
    )
    diary = pd.DataFrame(rows)
    diary["Watched Date"] = pd.to_datetime(diary["Watched Date"])
    reviewed_keys = {"Reviewed Unrated Doc|||2010", "Rated Reviewed Doc|||2010"}

    by_count, by_rating, _worst, _avgs = rank_genres(
        diary,
        diary=diary,
        limit_count=10,
        limit_rating=10,
        min_rated=4,
        reviewed_keys=reviewed_keys,
    )
    doc_count = next(row for row in by_count if row["name"] == "Documentary")
    doc_rating = next(row for row in by_rating if row["name"] == "Documentary")
    assert doc_count["reviewed_count"] == 2
    assert doc_rating["reviewed_count"] == 2
    assert doc_rating["rated"] == 5
    assert abs(float(doc_rating["avg"]) - 4.2) < 1e-9

    deep = aggregate_person_stats(
        diary,
        cache,
        diary=diary,
        top_n=10,
        min_rated=4,
        reviewed_keys=reviewed_keys,
    )
    director_count = next(row for row in deep["directors"] if row["name"] == "Doc Dir")
    director_rating = next(
        row for row in deep["directors_by_rating"] if row["name"] == "Doc Dir"
    )
    country_rating = next(
        row for row in deep["countries_by_rating"] if row["name"] == "UK"
    )
    assert director_count["reviewed_count"] == 2
    assert director_rating["reviewed_count"] == 2
    assert country_rating["reviewed_count"] == 2
    assert director_rating["rated"] == 5

    summary = build_diary_summary(
        diary,
        catalog=diary,
        watched_only=diary.iloc[0:0].copy(),
        min_rated=4,
        reviewed_keys=reviewed_keys,
    )
    year_row = next(
        row for row in summary["top_rated_release_years"] if row["year"] == 2010
    )
    assert year_row["reviewed_count"] == 2
    assert year_row["rated"] == 5

    captured = {}
    real = top_charts.chart_stacked_count_hbar

    def grab(labels, years, matrix, palette, path, **kwargs):
        captured["reviewed"] = list(kwargs.get("reviewed_counts") or [])
        return True

    top_charts.chart_stacked_count_hbar = grab
    try:
        chart_diary_entity_stacked(
            diary,
            Path("/tmp/lb-unrated-reviews.png"),
            names_for_row=lambda row: list(row.get("Genre list") or []),
            title="Genres",
            catalog=diary,
            reviewed_keys=reviewed_keys,
            min_rated=4,
        )
    finally:
        top_charts.chart_stacked_count_hbar = real
    assert captured["reviewed"] == [2]


def test_unrated_marks_do_not_bypass_rated_threshold() -> None:
    """Unrated likes and reviews stay off a rating list until the rated-film gate passes."""
    from letterboxd_genre_charts import aggregate_person_stats, rank_genres

    rows = []
    cache = {}

    def add(name, year, rating, date, *, genre, director):
        rows.append(
            {
                "Name": name,
                "Year": year,
                "Rating": rating,
                "Watched Date": date,
                "Genre list": [genre],
            }
        )
        cache[f"{name}|||{year}"] = {
            "directors": [director],
            "cast": ["Lead"],
            "companies": ["Studio"],
            "countries": ["UK"],
            "original_language": "en",
            "genres": [genre],
        }

    for i in range(3):
        add(
            f"Rated Short {i}",
            2011,
            4.0,
            f"2024-01-{i + 1:02d}",
            genre="Short",
            director="Short Dir",
        )
    add(
        "Liked Unrated Short",
        2011,
        None,
        "2024-02-01",
        genre="Short",
        director="Short Dir",
    )
    add(
        "Reviewed Unrated Short",
        2011,
        None,
        "2024-02-02",
        genre="Short",
        director="Short Dir",
    )
    for i in range(4):
        add(
            f"Rated Enough {i}",
            2010,
            4.0,
            f"2024-03-{i + 1:02d}",
            genre="Enough",
            director="Enough Dir",
        )
    add(
        "Liked Unrated Enough",
        2010,
        None,
        "2024-04-01",
        genre="Enough",
        director="Enough Dir",
    )
    add(
        "Reviewed Unrated Enough",
        2010,
        None,
        "2024-04-02",
        genre="Enough",
        director="Enough Dir",
    )
    diary = pd.DataFrame(rows)
    diary["Watched Date"] = pd.to_datetime(diary["Watched Date"])
    liked_keys = {"Liked Unrated Short|||2011", "Liked Unrated Enough|||2010"}
    reviewed_keys = {
        "Reviewed Unrated Short|||2011",
        "Reviewed Unrated Enough|||2010",
    }

    by_count, by_rating, _worst, _avgs = rank_genres(
        diary,
        diary=diary,
        limit_count=10,
        limit_rating=10,
        min_rated=4,
        liked_keys=liked_keys,
        reviewed_keys=reviewed_keys,
    )
    short_count = next(row for row in by_count if row["name"] == "Short")
    assert short_count["liked_count"] == 1
    assert short_count["reviewed_count"] == 1
    assert short_count["rated"] == 3
    assert all(row["name"] != "Short" for row in by_rating)
    enough_rating = next(row for row in by_rating if row["name"] == "Enough")
    assert enough_rating["liked_count"] == 1
    assert enough_rating["reviewed_count"] == 1
    assert enough_rating["rated"] == 4

    deep = aggregate_person_stats(
        diary,
        cache,
        diary=diary,
        top_n=10,
        min_rated=4,
        liked_keys=liked_keys,
        reviewed_keys=reviewed_keys,
    )
    short_dir_count = next(row for row in deep["directors"] if row["name"] == "Short Dir")
    assert short_dir_count["liked_count"] == 1
    assert short_dir_count["reviewed_count"] == 1
    assert all(row["name"] != "Short Dir" for row in deep["directors_by_rating"])
    enough_dir = next(
        row for row in deep["directors_by_rating"] if row["name"] == "Enough Dir"
    )
    assert enough_dir["liked_count"] == 1
    assert enough_dir["reviewed_count"] == 1
    assert enough_dir["rated"] == 4

    summary = build_diary_summary(
        diary,
        catalog=diary,
        watched_only=diary.iloc[0:0].copy(),
        min_rated=4,
        liked_keys=liked_keys,
        reviewed_keys=reviewed_keys,
    )
    assert all(row["year"] != 2011 for row in summary["top_rated_release_years"])
    year_row = next(
        row for row in summary["top_rated_release_years"] if row["year"] == 2010
    )
    assert year_row["liked_count"] == 1
    assert year_row["reviewed_count"] == 1
    assert year_row["rated"] == 4


def test_worst_rank_skipped_when_fewer_than_top_m() -> None:
    """Anti-rating list empty unless ≥ M entities pass rated ≥ 4."""
    # 5 qualifying entities — below TOP_N_DEFAULT (~20).
    stats = {
        f"E{i}": {"count": 10, "rating_sum": float(10 + i), "rated": 4 + (i % 2)}
        for i in range(5)
    }
    _c, best, worst = _paired_ranks(stats, min_count=1, limit_rating=TOP_N_DEFAULT)
    assert len(best) == 5
    assert worst == []

    # Full slate of M qualifying → worst present.
    stats_full = {
        f"E{i}": {"count": 10, "rating_sum": float(20 + i), "rated": 5}
        for i in range(TOP_N_DEFAULT)
    }
    _c2, best2, worst2 = _paired_ranks(stats_full, min_count=1, limit_rating=TOP_N_DEFAULT)
    assert len(best2) == TOP_N_DEFAULT
    assert len(worst2) == TOP_N_DEFAULT


def main() -> int:
    test_passes_rated_threshold_helper()
    test_five_plus_one_rewatches_are_two_unique_films()
    test_threshold_blocks_rating_top_for_five_plus_one()
    test_release_year_top_uses_unique_rated()
    test_worst_rank_skipped_when_fewer_than_top_m()
    test_unrated_liked_film_still_counts()
    test_unrated_reviewed_film_still_counts()
    test_unrated_marks_do_not_bypass_rated_threshold()
    test_person_studio_watch_membership_uses_wizard_threshold()
    print("test_letterboxd_ratings: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

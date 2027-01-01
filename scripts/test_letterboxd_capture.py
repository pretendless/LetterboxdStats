#!/usr/bin/env python3
"""Every moving part of every chart has a name, and naming or capturing changes no picture.

Synthetic exports and a fake TMDB, as in test_letterboxd_library.py.
"""

from __future__ import annotations

import json
from datetime import date, timedelta

from test_letterboxd_history import D1, Library
from test_letterboxd_library import FAKE_TMDB, as_letterboxd_sorts, base62, big_library, charts

# Runs a chart script while capturing, and writes what it saw in each figure to a file.
SPY = FAKE_TMDB.replace(
    'runpy.run_path(sys.argv[0], run_name="__main__")',
    r'''
from collections import Counter
from pathlib import Path
from matplotlib.spines import Spine
from matplotlib.axis import Axis
from matplotlib.legend import Legend
from matplotlib.text import Text
from letterboxd_capture import capturing, tag_of

seen = {}

def shown(artist):
    return artist.get_visible() and artist.get_alpha() != 0 and (not isinstance(artist, Text) or artist.get_text().strip())

def report(fig, path, options):
    assert Path(path).stat().st_size and options["facecolor"] == "#000000"
    tags, unnamed = [], []
    for ax in [fig, *fig.axes]:
        if hasattr(ax, "_colorbar"):
            continue
        artists = []
        for legend in (a for a in ax.findobj(Legend)):
            artists += [*legend.get_texts(), *legend.legend_handles, legend.get_title()]
        if ax is not fig:
            still = {ax.patch, ax.title, ax._left_title, ax._right_title}
            artists += [a for a in ax.get_children() if a not in still and not isinstance(a, (Spine, Axis, Legend))]
        artists = [a for a in artists if shown(a)]
        unnamed += [repr(a) for a in artists if not tag_of(a)]
        if ax is not fig:
            artists += [t for axis in (ax.xaxis, ax.yaxis) for t in axis.get_ticklabels() if shown(t) and tag_of(t)]
        named = Counter(tag_of(a) for a in artists if tag_of(a))
        unnamed += [f"twice: {t}" for t, n in named.items() if n > 1]
        tags.append([list(t) for t in named])
    seen[Path(path).name] = {"tags": tags, "wrong": unnamed}

try:
    with capturing(report):
        runpy.run_path(sys.argv[0], run_name="__main__")
finally:
    with open(Path(sys.argv[0]).stem + ".seen", "w") as f:
        json.dump(seen, f, default=str)
''',
)
STACKED = {"segment", "name", "count", "mean"}
RATED = {"bar", "name", "mean", "rated"}
LINE = {"line", "points", "name"}
PARTS = {
    "views_by_year.png": {"bar", "name", "count", "mean", "liked", "liked count", "reviewed", "reviewed count", "panel"},
    "views_by_weekday_month.png": STACKED | {"liked", "swatch", "title"},
    "extra_stats_decade_rating.png": STACKED | {"percent", "liked"},
    "average_rating_by_year.png": LINE | {"mean", "rated"},
    "average_rating_by_release_decade.png": LINE | {"mean", "rated"},
    "viewing_pace.png": LINE | {"area", "mean", "liked", "liked count", "reviewed", "reviewed count"},
    **{f"viewing_pace_{by}.png": {"segment", "name", "count", "mean", "swatch", "panel", "title"} for by in ("ratings", "decades", "genres", "countries")},
    "top_rewatches.png": STACKED | {"liked", "swatch", "stars", "line", "date"},
    "genre_counts_by_viewing_year.png": STACKED | {"swatch", "panel"},
    "genre_by_release_decade.png": STACKED | {"swatch", "panel"},
}


def captured(zip_path, **env):
    files, _ = charts(zip_path, driver=SPY, **env)
    figures = {}
    for name in [name for name in files if name.endswith(".seen")]:
        figures |= json.loads(files.pop(name))
    return files, figures


def test_every_part_has_one_name_and_pictures_stay_the_same():
    export = as_letterboxd_sorts(big_library()).zip(D1)
    everything = {"LETTERBOXD_MIN_RATED": "1"}
    for env in (everything, {"LETTERBOXD_DATE_FROM": "2024-01-01", "LETTERBOXD_DATE_TO": "2024-02-10"}):
        want, _ = charts(export, **env)
        got, figures = captured(export, **env)
        pictures = {name for name in want if name.endswith(".png")}
        assert figures.keys() == pictures and got.keys() == want.keys()
        assert all(want[name] == got[name] for name in pictures)
        for name, figure in figures.items():
            assert not figure["wrong"], (name, figure["wrong"][:5])
            parts = {part for tags in figure["tags"] for part, _ in tags}
            expected = PARTS.get(name) or (STACKED if {"segment"} & parts else RATED)
            if env is everything:
                assert parts >= expected, (name, expected - parts)
        if env is everything:
            assert len(pictures) == 34 and pictures > PARTS.keys(), sorted(pictures)


def points(figures, name):
    return next(key for tags in figures[name]["tags"] for part, key in tags if part == "points")


def test_names_do_not_depend_on_the_rest_of_the_chart():
    """Ticks read "1 Jan" or "01.01.26", depending on the span. The names stay dates."""
    lib = Library("ann")
    for n, day in enumerate(("2025-12-30", "2026-01-02")):
        lib.film(f"f{n}", f"Film {n}", 2001, "4")
        lib.entry(base62(5000 + n), f"f{n}", day, "4")
    export = lib.zip(D1)
    _, both = captured(export)
    assert points(both, "average_rating_by_year.png") == ["2025-12-30", "2026-01-02"]
    assert points(both, "viewing_pace.png") == ["2025-12-30", "2025-12-31", "2026-01-01", "2026-01-02"]
    _, year = captured(export, LETTERBOXD_DATE_FROM="2026-01-01", LETTERBOXD_DATE_TO="2026-12-31")
    assert points(year, "average_rating_by_year.png") == ["2026-01"]


def test_pace_names_stay_when_the_window_slides():
    lib = Library("ann")
    for n in range(28):
        lib.film(f"f{n}", f"Film {n}", 2001, "4")
        lib.entry(base62(5000 + n), f"f{n}", f"{2024 + n // 12}-{n % 12 + 1:02d}-14", "4")
    before = lib.zip(D1)
    lib.film("new", "New", 2001, "4")
    lib.entry(base62(6000), "new", "2026-05-04", "4")
    after = lib.zip(D1)
    for pace, last in (("1", "2026-05-04"), ("12", "2026-05-04"), ("24", "2026-05")):
        old, new = (points(captured(export, LETTERBOXD_PACE=pace)[1], "viewing_pace.png") for export in (before, after))
        both = [name for name in old if name in new]
        assert both and both == new[: len(both)] and new[-1] == last and last not in old


def test_pace_columns_have_the_names_of_the_pace_line():
    """Every group has a piece in every step, also an empty one, so the animation sees no gaps."""
    lib = Library("ann")
    for n, day in enumerate(("2026-01-05", "2026-01-06", "2026-03-20")):
        lib.film(f"f{n}", f"Film {n}", 1990 + 10 * n, ["4", "2.5", None][n])
        lib.entry(base62(5000 + n), f"f{n}", day, ["4", "2.5", ""][n])
    _, figures = captured(lib.zip(D1))
    steps = points(figures, "viewing_pace.png")
    assert len(steps) == 11
    for name, groups in (("viewing_pace_ratings.png", ["2.5", "4.0", "Unrated"]), ("viewing_pace_decades.png", ["1990s", "2000s", "2010s"])):
        keys = [key for tags in figures[name]["tags"] for part, key in tags if part == "segment"]
        assert keys == [[step, group] for group in groups for step in steps]


def test_equal_rows_do_not_follow_the_order_of_the_file():
    lib = Library("ann")
    for n in range(24):
        lib.film(f"f{n}", f"Film {n:02d}", 1960 + n * 7 % 60, ["2", "3.5", "4"][n % 3], liked="2026-01-05" if n % 4 == 0 else None)
    for n in range(48):  # every film twice, each on its own day
        day = (date(2025, 1, 3) + timedelta(days=n * 9)).isoformat()
        lib.entry(base62(5000 + n), f"f{n * 5 % 24}", day, "3", rewatch=n >= 24, review=f"Take {n}." if n % 5 == 0 else None)
    one, _ = charts(lib.zip(D1))
    for name in ("diary", "reviews", "ratings", "watched", "likes"):
        setattr(lib, name, dict(reversed(getattr(lib, name).items())))
    other, _ = charts(lib.zip(D1))
    changed = [name for name in one if name.endswith(".png") and one[name] != other[name]]
    assert not changed, changed


def main() -> int:
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
    print("test_letterboxd_capture: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

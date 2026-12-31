#!/usr/bin/env python3
"""The animation starts and ends with the real pictures, loses no part of any chart, and says what changed.

Synthetic libraries and a fake TMDB, as in test_letterboxd_library.py. Needs ffmpeg.
"""

from __future__ import annotations

import json
import os
import pickle
import subprocess
from functools import cache
from pathlib import Path
from tempfile import TemporaryDirectory

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from letterboxd_animation import Change, Morph, Recorder, animate, count
from letterboxd_calendar_charts import chart_viewing_pace, chart_viewing_pace_by_rating, chart_viewing_pace_stack
from letterboxd_capture import capturing, tag, tag_each
from letterboxd_palette import save_dark_figure
from test_letterboxd_history import D1, Library
from test_letterboxd_library import FAKE_TMDB, as_letterboxd_sorts, base62, charts

DATES = ("20 Dec 2025", "21 Feb 2026")
RECORD = FAKE_TMDB.replace(
    'runpy.run_path(sys.argv[0], run_name="__main__")',
    '''
import pickle
from letterboxd_animation import Recorder
from letterboxd_capture import capturing
recorder = Recorder()
with capturing(recorder):
    try:
        runpy.run_path(sys.argv[0], run_name="__main__")
    except SystemExit as end:
        assert not end.code
with open(os.path.basename(sys.argv[0]) + ".pickle", "wb") as f:
    pickle.dump(recorder.pictures, f)
''',
)


def small_library(entries: int) -> Library:
    lib = Library("ann")
    for n in range(20):
        lib.film(f"f{n}", f"Film {n:02d}", 1980 + n * 7 % 45, ["2", "3.5", "4", "5"][n % 4], liked="2025-01-05" if n % 3 == 0 else None)
    for n in range(entries):
        year, month = 2024 + n // 9, 1 + n % 9
        if n >= 20:
            lib.film(f"f{n}", f"Film {n:02d}", 1955 + n % 3 * 30, "4.5", liked="2026-02-05")
        again = 10 <= n < 13 or n == 22  # one of them after the first picture
        lib.entry(base62(5000 + n), f"f{n % 10 if again else n}", f"{year}-{month:02d}-1{n % 7}", "4", rewatch=again, review=f"Take {n}." if n % 4 == 0 else None)
    return lib


@cache
def pictures(entries: int) -> dict:
    files, _ = charts(as_letterboxd_sorts(small_library(entries)).zip(D1), driver=RECORD, LETTERBOXD_MIN_RATED="1")
    found = {}
    for name in files:
        if name.endswith(".pickle"):
            found |= pickle.loads(files[name])
    assert all(files[name] == picture.png for name, picture in found.items())
    return found


def blocks(image: np.ndarray, size: int = 12) -> np.ndarray:
    """The mean color of every square, so that a shift of a fraction of a pixel does not count."""
    height, width = (n // size * size for n in image.shape[:2])
    return image[:height, :width].astype(float).reshape(height // size, size, width // size, size, 3).mean((1, 3))


def check_ends(morph, name, edges: float = 1) -> None:
    """Without dimming, the first and last frames of the move look like the pictures.

    edges: the mean difference allowed. Boxes have soft edges here and whole pixels in the PNG.
    """
    for part in morph.order:
        part.tone = 1.0
    for side, t in ((morph.a, 0), (morph.b, 1)):
        morph.picture(side)
        normal = morph.pixels[..., :3].copy()
        real = np.asarray(side.image)
        assert np.array_equal(normal[morph.head : morph.head + real.shape[0], : real.shape[1]], real), name
        morph.frame(t)
        off = np.abs(blocks(morph.pixels[..., :3]) - blocks(normal))
        assert off.max() < 60 and off.mean() < edges, (name, t, off.max(), off.mean())


def test_every_chart_is_redrawn_whole():
    """The frames of the move are drawn from the recorded parts. A part that is not recorded would be missing there."""
    before, after = pictures(17), pictures(25)
    assert before.keys() == after.keys() and len(after) == 34
    for name in after:
        morph = Morph(before[name], after[name], DATES)
        assert not morph.same, name
        check_ends(morph, name)


def bars(rows: dict, width: float = 6, rating_scale: bool = False):
    """A small horizontal chart, best row first."""
    recorder = Recorder()
    fig, ax = plt.subplots(figsize=(width, 4), facecolor="black")
    names = sorted(rows, key=lambda name: -rows[name])
    drawn = ax.barh(range(len(rows)), [rows[n] for n in names], color="#03E53E")
    tag_each(drawn, "bar", names)
    ax.set_yticks(range(len(rows)), names)
    tag_each(ax.get_yticklabels(), "name", names)
    ax.tick_params(colors="white")
    ax.invert_yaxis()
    for y, name in enumerate(names):
        tag(ax.text(rows[name] + 0.1, y, f"{rows[name]:.2f}", color="white"), "mean", name)
    if rating_scale:
        fig.colorbar(plt.cm.ScalarMappable(cmap="viridis"), ax=ax)
    with TemporaryDirectory() as folder, capturing(recorder):
        save_dark_figure(fig, Path(folder) / "bars.png", dpi=100)
    plt.close(fig)
    return recorder.pictures["bars.png"]


def test_rows_move_and_say_why():
    morph = Morph(bars({"A": 5, "B": 4, "C": 3, "D": 2}), bars({"C": 4.5, "A": 4.25, "B": 4, "E": 1}), DATES)
    assert morph.change == Change(changed=2, new=1, gone=1)
    marks = {name: [text for text, _ in morph.mark((0, name))] for name in "ABCE"}
    assert marks == {"A": ["▼ 1", "−0.75"], "B": ["▼ 1"], "C": ["▲ 2", "+1.50"], "E": ["NEW"]}
    tone = {part.tag[2]: part.tone for part in morph.order if part.tag[1] == "bar"}
    assert tone["B"] < tone["A"] == tone["C"] == tone["E"] == 1  # B was only pushed down


def pace(last: str, counts: list[int], window: int | None = None):
    """The pace chart of a diary with these monthly counts, with this Pace setting. None when there is no chart."""
    months = pd.period_range(end=last, periods=len(counts), freq="M")
    days = [month.start_time + pd.Timedelta(days=n) for month, count in zip(months, counts) for n in range(count)]
    recorder = Recorder()
    with TemporaryDirectory() as folder, capturing(recorder):
        made = chart_viewing_pace(pd.DataFrame({"Watched Date": days}), Path(folder) / "pace.png", months=window)
    assert made == bool(recorder.pictures)
    return recorder.pictures.get("pace.png")


YEAR = [4, 2, 5, 3, 6, 2, 4, 3, 5, 2, 4, 3]  # January to December 2025


def line_color(morph) -> np.ndarray:
    """Where the line of the pace chart, or one of its dots, is drawn."""
    return np.abs(morph.pixels[morph.head + 60 :, :, :3].astype(int) - (63, 183, 235)).max(2) < 40


def test_a_window_of_months_slides():
    """The Pace setting says how many months the charts show. The animation takes them from the charts."""
    before = YEAR * 3
    for size in (13, 24):  # up to 12 months are shown by week
        for added, changed in (([9], 0), ([5, 0, 9, 4], 1)):  # the second one also adds films to December
            new = len(added) - changed
            after = [*before[:-1], *added] if changed else [*before, *added]
            morph = Morph(pace("2025-12", before, size), pace(f"2026-{new:02d}", after, size), DATES)
            assert f"last {size} months" in morph.b.parts[0, "word", ("title",)]["s"]
            # An added month without films is no news.
            assert morph.change == Change(changed, new - changed, new), (size, morph.change)
            dots = {part.tag[2]: part for part in morph.order if part.tag[1] == "point"}
            months = sorted(dots)
            came, left = months[-new:], months[:new]
            assert [m for m in months if dots[m].fade == "in"] == came and [m for m in months if dots[m].fade == "out"] == left
            assert all(dots[m].a["x"] > morph.plot(0, 0).x1 for m in came), "a new month starts outside"
            assert all(dots[m].b["x"] < morph.plot(0, 1).x0 for m in left), "an old month ends outside"
            check_ends(morph, size)
            for t in (0, 0.3, 0.7, 1):
                places = [dots[m].a["x"] + (dots[m].b["x"] - dots[m].a["x"]) * t for m in months]
                assert np.ptp(np.diff(places)) < 0.5, "months stay one step apart"
                morph.frame(t)
                plot, drawn = morph.plot(0, t), np.flatnonzero(line_color(morph).any(0))
                assert plot.x0 - 9 <= drawn[0] and drawn[-1] <= plot.x1 + 9, "nothing but half a dot is drawn beside the plot"
            for month in left:
                frame, dot = morph.b.frames[0], dots[month].b
                low, high = frame["y"]
                shown = low + (dot["y"] - frame["y0"]) / (frame["y1"] - frame["y0"]) * (high - low)
                assert abs(shown - dot["value"]) < 0.01, "it keeps its value on the new axis"
            assert [text for text, _ in morph.mark((0, came[-1]))] == ["NEW"]
            if changed:
                assert [text for text, _ in morph.mark((0, "2025-12"))] == ["+2"] and not morph.mark((0, "2026-01"))


def test_a_window_that_stays_jumps_or_grows():
    morph = Morph(pace("2025-12", YEAR * 2, 18), pace("2025-12", [*YEAR, *YEAR[:-1], 5], 18), DATES)
    assert morph.change == Change(1, 0, 0) and not morph.sliding
    assert [text for text, _ in morph.mark((0, "2025-12"))] == ["+2"]
    morph = Morph(pace("2025-12", YEAR * 2, 13), pace("2027-06", YEAR * 2 + [0] * 5 + YEAR[::-1] + [2], 13), DATES)
    assert morph.change == Change(0, 13, 13) and not morph.sliding
    morph.frame(0.5)
    assert not line_color(morph).any(), "the old line is gone before the new one comes"
    # All months, or a diary shorter than the window: nothing leaves. The title may get its number of months.
    for months, window in ((YEAR * 5, None), (YEAR + YEAR[-5:], 24), (YEAR + YEAR[-11:], 24)):
        morph = Morph(pace("2025-12", months, window), pace("2026-01", [*months, 2], window), DATES)
        assert morph.change == Change(0, 1, 0) and not morph.sliding
        check_ends(morph, window)


def line(keys: list[str], values: list[int], fill: bool = True):
    """A line chart with any keys, and about 14 labels under it. fill: the area of the pace line."""
    recorder = Recorder()
    fig, ax = plt.subplots(figsize=(12, 5.8), facecolor="black")
    ax.set_facecolor("black")
    xs, color = range(len(keys)), "#3FB7EB"
    tag(ax.plot(xs, values, color=color, linewidth=2, zorder=2)[0], "line", tuple(keys))
    if fill:
        tag(ax.fill_between(xs, values, color=color, alpha=0.18, zorder=1), "area", tuple(keys))
    tag(ax.scatter(xs, values, color=color, s=16, zorder=3, edgecolors="black", linewidths=0.5), "points", tuple(keys))
    ax.set_ylim(0, max(values) * 1.15)
    named = sorted({*range(0, len(keys), max(1, len(keys) // 14)), len(keys) - 1})
    ax.set_xticks(named, [keys[n] for n in named], rotation=45, ha="right")
    ax.tick_params(colors="white")
    tag_each(ax.get_xticklabels(), "name", [keys[n] for n in named])
    with TemporaryDirectory() as folder, capturing(recorder):
        save_dark_figure(fig, Path(folder) / "line.png", dpi=140)
    plt.close(fig)
    return recorder.pictures["line.png"]


def steps(freq: str, last: str, count: int) -> list[str]:
    days = pd.date_range(end=last, periods=count, freq=freq)
    return [f"{day:%Y-%m}" if freq == "MS" else f"{day:%Y-%m-%d}" for day in days]


def test_weeks_and_days_slide_without_clutter():
    for freq, last, count in (("W-MON", "2025-12-15", 53), ("W-MON", "2025-12-15", 5), ("D", "2025-12-20", 31)):
        values = [n * 7 % 5 for n in range(count + 12)]
        for added in (1, 4, 12):
            if added >= count:
                continue
            days = {"W-MON": 7, "D": 1}[freq] * added
            later = f"{pd.Timestamp(last) + pd.Timedelta(days=days):%Y-%m-%d}"
            morph = Morph(line(steps(freq, last, count), values[:count]), line(steps(freq, later, count), values[added : added + count]), DATES)
            new = sum(v > 0 for v in values[count : count + added])
            assert morph.comparable and morph.sliding and morph.change == Change(0, new, sum(v > 0 for v in values[:added]))
            names = [part for part in morph.order if part.tag[1] == "name"]
            closest = min(np.diff(sorted(p["x"] for t, p in side.parts.items() if t[1] == "name")).min() for side in (morph.a, morph.b))
            written, write = [], morph.write

            def spy(s, x, y, *rest, **look):
                written.append((s, x, look.get("alpha", 1), write(s, x, y, *rest, **look)))
                return written[-1][3]

            morph.write = spy
            for t in np.linspace(0, 1, 11):
                written.clear()
                morph.frame(t)
                shown = sorted(x for s, x, alpha, _ in written if alpha > 0.05 and any(s == part.b["s"] for part in names))
                assert len(shown) < 2 or np.diff(shown).min() > closest * 0.8, (freq, added, t)
                assert not shown or morph.b.frames[0]["x0"] - 5 < shown[0] and shown[-1] < morph.b.frames[0]["x1"] + 5
            written.clear()
            morph.marks()
            assert min(1, new) <= len(written) <= new and {s for s, *_ in written} <= {"NEW"}
            boxes = [box for *_, box in written]
            assert not any(a.overlaps(b) for n, a in enumerate(boxes) for b in boxes[:n]), "the words do not overlap"
            check_ends(morph, (freq, count, added))


def test_different_steps_are_not_compared():
    """A longer diary goes from days to weeks and then to months. A week and its Monday have the same name."""
    months, weeks, days = (line(steps(*of), [1 + n % 3 for n in range(of[2])]) for of in (("MS", "2025-12-01", 14), ("W-MON", "2025-12-15", 20), ("D", "2025-12-21", 21)))
    with TemporaryDirectory() as folder:
        path = Path(folder) / "out.mp4"
        for before, after in ((months, weeks), (weeks, months), (weeks, days), (days, weeks), (days, months)):
            assert not Morph(before, after, DATES).comparable
            assert animate(before, after, DATES, path) is None and not path.exists()
    # Days with a rating are points with gaps between them. Two of them can happen to be a week apart.
    rated = [line(["2025-12-01", "2025-12-08", *more], [3, 4, *(2 for _ in more)]) for more in ([], ["2025-12-09"])]
    assert Morph(*rated, DATES).comparable


GROUPS = {"Red": "#ff0000", "Green": "#00ff00", "Blue": "#0000ff"}


def columns(last: str, views: list[str], months: int, top: int | None = None):
    """The pace chart in stacked columns. views: for each day up to the last, a word with the first letters of the groups of its films."""
    days = pd.date_range(end=last, periods=len(views))
    films = [(day, letter) for day, letters in zip(days, views) for letter in letters]
    recorder = Recorder()
    with TemporaryDirectory() as folder, capturing(recorder):
        assert chart_viewing_pace_stack(
            pd.DataFrame({"Watched Date": [day for day, _ in films]}), Path(folder) / "pace.png",
            [[name for name in GROUPS if name[0] == letter] for _, letter in films],
            by="color", legend="Color", missing="None", colors=GROUPS, top_n=top, months=months,
        )
    return recorder.pictures["pace.png"]


def test_a_window_of_columns_slides():
    """By day, by week and by month, over two steps that go and two that come."""
    pattern = ["R", "RG", "", "GGB", "B", "x", "RRGB"]
    for months, added in ((1, 2), (12, 14), (24, 59)):
        views = [pattern[n % 7] for n in range(900 + added)]
        last = pd.Timestamp("2025-12-31")
        before = columns("2025-12-31", views[:900], months)
        morph = Morph(before, columns(f"{last + pd.Timedelta(days=added):%Y-%m-%d}", views, months), DATES)
        assert morph.comparable and morph.sliding, months
        keys = sorted({row[1] for row in morph.a.boxes.keys() | morph.b.boxes.keys()})
        came = [key for key in keys if (0, key) not in morph.a.boxes]
        left = [key for key in keys if (0, key) not in morph.b.boxes]
        assert came == keys[-len(came) :] and left == keys[: len(left)] and came and left
        pieces = {part.tag[2]: part for part in morph.order if part.tag[1] == "segment"}
        for (key, group), part in pieces.items():
            if key in came:
                assert part.a["x0"] > morph.plot(0, 0).x1, "a new column starts outside"
            if key in left:
                assert part.b["x1"] < morph.plot(0, 1).x0, "an old column ends outside"
        for part in morph.order:
            part.tone = 1.0
        for t in (0, 0.4, 1):
            place = lambda key: [part.a["x0"] + (part.b["x0"] - part.a["x0"]) * t for (k, _), part in pieces.items() if k == key]
            assert all(np.ptp(place(key)) < 0.01 for key in keys), "the pieces of a column stay together"
            gaps = np.diff([place(key)[0] for key in keys])
            assert np.ptp(gaps) < 1 and gaps.min() > 0, "columns stay one step apart"
            morph.frame(t)
            mean = max((part for part in morph.order if part.b["kind"] == "dash"), key=lambda part: part.b["x1"] - part.b["x0"])
            line = morph.pixels[round(morph.height - mean.a["y0"] - (mean.b["y0"] - mean.a["y0"]) * t), :, :3]
            assert (line.min(1) > 230).sum() > 0.4 * morph.width, "the mean line is over the columns"
            plot, red = morph.plot(0, t), (morph.pixels[morph.head + 260 :, :, :3] == (255, 0, 0)).all(2)
            drawn = np.flatnonzero(red.any(0))
            assert plot.x0 - 1 <= drawn[0] and drawn[-1] <= plot.x1 + 1, "no column is drawn beside the plot"
        for key in left:  # it keeps its height, on the axis of the other picture
            tops = {side: max(p[at]["y1"] for (k, _), p in ((t, vars(part)) for t, part in pieces.items()) if k == key) for side, at in ((morph.a, "a"), (morph.b, "b"))}
            values = [(y - side.frames[0]["y0"]) / (side.frames[0]["y1"] - side.frames[0]["y0"]) * side.frames[0]["y"][1] for side, y in tops.items()]
            assert abs(values[0] - values[1]) < 0.01
        check_ends(morph, months, edges=1.5)


def test_a_group_joins_and_another_leaves_the_columns():
    """Only the two most common groups are shown. The pieces of the others are in Other."""
    views = ["RG", "RGB", "", "RG", "R"]
    before = columns("2026-01-05", views, 12, 2)
    morph = Morph(before, columns("2026-01-05", [*views[:2], "B", "RGBB", "R"], 12, 2), DATES)
    assert morph.comparable and not morph.sliding
    assert {part.tag[2]: part.fade for part in morph.order if part.tag[1] == "swatch"} == {
        ("Color", name): fade for name, fade in (("Red", ""), ("Green", "out"), ("Other", ""), ("Blue", "in"))}
    for part in morph.order:
        if part.tag[1] == "segment" and part.fade:
            here, gone = (part.b, part.a) if part.fade == "in" else (part.a, part.b)
            assert part.tag[2][1] == {"in": "Blue", "out": "Green"}[part.fade]
            assert abs(gone["y0"] - gone["y1"]) < 0.01 and abs(gone["x0"] - here["x0"]) < 1, "it grows inside its column"
    pieces = [part for part in morph.order if part.tag[1] == "segment" and part.tag[2][0] == "2026-01-02"]
    for t in np.linspace(0, 1, 5):  # the column never has a hole on the way
        morph.frame(t)
        now = lambda name: [(1 - t) * p.a[name] + t * p.b[name] for p in pieces]
        x, bottom, top = round(sum(now("x0")) / len(pieces)) + 30, min(now("y0")), max(now("y1"))
        assert morph.pixels[round(morph.height - top) + 2 : round(morph.height - bottom) - 2, x, :3].max(1).min() > 50
    marks = {key: [text for text, _ in morph.mark((0, f"2026-01-0{key}"))] for key in range(1, 6)}
    assert marks == {1: [], 2: [], 3: ["+1"], 4: ["+2"], 5: []}, marks  # the third day had no films before
    # The caption counts these two, not the days where Green only became Other.
    assert morph.change == Change(2, 0, 0) and len(morph.changed) > 2 and not morph.same
    check_ends(morph, "groups")


def plain_change(change: Change) -> None:
    """json.dumps of the clip counts fails on a NumPy integer."""
    assert type(change.changed) is int and type(change.new) is int and type(change.gone) is int
    json.dumps({"changed": change.changed, "new": change.new, "gone": change.gone})


def weeks_of(last: str, films: dict[str, str]) -> list[str]:
    """Daily group letters from 2025-12-10 through last, so a Pace of 12 months is shown by week."""
    days = pd.date_range("2025-12-10", last)
    return [films.get(f"{day:%Y-%m-%d}", "") for day in days]


def test_a_new_film_in_a_week_that_already_has_one():
    """A second film in an existing week raises that column. New films in the job tests always opened a new week."""
    start = {"2025-12-10": "R", "2026-01-05": "R", "2026-01-12": "G"}
    before = columns("2026-01-18", weeks_of("2026-01-18", start), 12)
    after = columns("2026-01-18", weeks_of("2026-01-18", {**start, "2026-01-06": "B"}), 12)
    morph = Morph(before, after, DATES)
    assert morph.comparable and not morph.sliding
    assert morph.change == Change(1, 0, 0) and (0, "2026-01-05") in morph.changed
    plain_change(morph.change)


def test_a_rating_added_to_an_existing_entry():
    """The week keeps its height. The column moves from Unrated to the rating and is not counted."""
    def drawn(middle):
        recorder = Recorder()
        diary = pd.DataFrame({
            "Watched Date": pd.to_datetime(["2025-12-10", "2026-01-05", "2026-01-12"]),
            "Rating": [4, middle, 4],
        })
        with TemporaryDirectory() as folder, capturing(recorder):
            assert chart_viewing_pace_by_rating(diary, Path(folder) / "pace.png", months=12)
        return recorder.pictures["pace.png"]

    morph = Morph(drawn(None), drawn(3.5), DATES)
    assert morph.comparable and not morph.sliding
    assert morph.change == Change(0, 0, 0) and (0, "2026-01-05") in morph.changed and not morph.same
    plain_change(morph.change)


def test_the_rating_legend_stays_when_a_rating_comes_or_goes():
    """It lists all ratings, so only the columns change."""
    def drawn(*ratings):
        recorder = Recorder()
        diary = pd.DataFrame({"Watched Date": pd.date_range("2026-01-01", periods=len(ratings)), "Rating": ratings})
        with TemporaryDirectory() as folder, capturing(recorder):
            assert chart_viewing_pace_by_rating(diary, Path(folder) / "pace.png", months=1)
        return recorder.pictures["pace.png"]

    morph = Morph(drawn(3, 3.5, None), drawn(3, 3.5, 4, 0.5), DATES)
    pieces = {part.tag[2][1]: part.fade for part in morph.order if part.tag[1] == "segment"}
    assert pieces["0.5"] == "in" and pieces["Unrated"] == "out", "a rating comes and another goes"
    for kind in ("swatch", "name"):
        entries = [part for part in morph.order if part.tag[1] == kind and isinstance(part.tag[2], tuple)]
        assert len(entries) == 11 and not any(part.fade or part.swap for part in entries)
        assert all(part.a[at] == part.b[at] for part in entries for at in ("x0", "y0", "x", "y") if at in part.a), "none of them moves"
    # The last day is new. The one before it got a rating and kept its height, so it moves but is not counted.
    assert morph.change == Change(changed=0, new=1, gone=0) and len(morph.changed) == 1
    check_ends(morph, "rating legend")


def test_columns_that_share_no_step_fade():
    morph = Morph(columns("2025-01-20", ["R"] * 20, 1), columns("2026-01-20", ["G"] * 400, 1), DATES)
    assert morph.comparable and not morph.sliding and morph.apart
    morph.frame(0.5)
    area = morph.pixels[morph.head + 300 :, :, :3]
    assert not any((area == color).all(2).any() for color in ((255, 0, 0), (0, 255, 0))), "the old ones are gone before the new ones come"
    check_ends(morph, "apart")


def test_columns_of_different_steps_are_not_compared():
    day, week, month = (columns("2026-01-20", ["R"] * 800, months) for months in (1, 12, 24))
    assert not any(Morph(a, b, DATES).comparable for a, b in ((day, week), (week, month), (month, day), (week, day)))


def test_no_pace_chart_before_or_after():
    """Films on one day only make no chart. The caller goes through the later charts, so only the earlier one can be missing."""
    assert pace("2025-12", [1], 12) is None and pace("2025-12", [1], None) is None
    with TemporaryDirectory() as folder:
        path = Path(folder) / "out.mp4"
        assert animate(None, pace("2026-01", [3, 2], 12), DATES, path) is None
        assert not path.exists()


def test_same_data_gives_no_file():
    before, after = bars({"A": 5, "B": 4}), bars({"A": 5, "B": 4}, width=7)
    assert before.png != after.png  # as when a new year shifts the colors
    with TemporaryDirectory() as folder:
        path = Path(folder) / "out.mp4"
        assert animate(before, before, DATES, path) is None
        assert animate(before, after, DATES, path) is None
        assert not path.exists()


def years(heights: dict[str, int]):
    """A small vertical chart of watches by year. Same places when only the counts change."""
    recorder = Recorder()
    fig, ax = plt.subplots(figsize=(6, 4), facecolor="black")
    names = list(heights)
    drawn = ax.bar(range(len(names)), [heights[n] for n in names], color="#03E53E")
    tag_each(drawn, "bar", names)
    ax.set_xticks(range(len(names)), names)
    tag_each(ax.get_xticklabels(), "name", names)
    ax.tick_params(colors="white")
    for x, name in enumerate(names):
        tag(ax.text(x, heights[name] + 0.1, str(heights[name]), color="white", ha="center"), "count", name)
    with TemporaryDirectory() as folder, capturing(recorder):
        save_dark_figure(fig, Path(folder) / "years.png", dpi=100)
    plt.close(fig)
    return recorder.pictures["years.png"]


def test_same_order_with_changed_counts_or_ratings_gives_no_animation():
    """Items that stay in the same places stay a still chart, even when the bars or ratings change."""
    with TemporaryDirectory() as folder:
        path = Path(folder) / "out.mp4"
        counts = years({"2024": 4, "2025": 3, "2026": 2}), years({"2024": 6, "2025": 5, "2026": 4})
        ratings = bars({"A": 4.5, "B": 3.5, "C": 2.0}), bars({"A": 5.0, "B": 4.0, "C": 2.5})
        one_rating = bars({"A": 5, "B": 4, "C": 2}), bars({"A": 5, "B": 3.5, "C": 2})
        line_ratings = line(["2020", "2021", "2022"], [3, 4, 5], fill=False), line(["2020", "2021", "2022"], [3, 4, 2], fill=False)
        for before, after in (counts, ratings, one_rating, line_ratings):
            morph = Morph(before, after, DATES)
            assert not morph.pace and not morph.moved and not morph.same
            assert animate(before, after, DATES, path) is None and not path.exists()


def test_a_position_change_is_animated():
    """A swap, a new row and a leaving year each move the order, so the chart is animated."""
    with TemporaryDirectory() as folder:
        path = Path(folder) / "out.mp4"
        swapped = bars({"A": 5, "B": 4, "C": 2}), bars({"A": 5, "C": 4.5, "B": 3})
        arrived = bars({"A": 5, "B": 4}), bars({"A": 5, "B": 4, "C": 3})
        left = years({"2024": 4, "2025": 3, "2026": 2}), years({"2024": 4, "2025": 3})
        for before, after in (swapped, arrived, left):
            morph = Morph(before, after, DATES)
            assert not morph.pace and morph.moved
            change = animate(before, after, DATES, path)
            assert change is not None and path.exists()
            path.unlink()


def test_pace_animates_when_only_the_counts_change():
    """A newly watched film raises a pace count. The window can stay, and the chart is still animated."""
    with TemporaryDirectory() as folder:
        path = Path(folder) / "out.mp4"
        before, after = pace("2025-12", YEAR * 2, 18), pace("2025-12", [*YEAR, *YEAR[:-1], 5], 18)
        morph = Morph(before, after, DATES)
        assert morph.pace and not morph.moved and morph.change == Change(1, 0, 0) and not morph.sliding
        assert animate(before, after, DATES, path) == Change(1, 0, 0) and path.exists()
        path.unlink()
        start = {"2025-12-10": "R", "2026-01-05": "R", "2026-01-12": "G"}
        before = columns("2026-01-18", weeks_of("2026-01-18", start), 12)
        after = columns("2026-01-18", weeks_of("2026-01-18", {**start, "2026-01-06": "R"}), 12)
        morph = Morph(before, after, DATES)
        assert morph.pace and not morph.moved and morph.change == Change(1, 0, 0)
        assert animate(before, after, DATES, path) == Change(1, 0, 0) and path.exists()
        path.unlink()
        same = pace("2025-12", YEAR * 2, 18)
        assert animate(same, same, DATES, path) is None and not path.exists()


def test_the_color_scale_is_drawn_once():
    """It sat in two places at once when the pictures had different widths."""
    morph = Morph(bars({"A": 5, "B": 4}, 6, True), bars({"A": 5, "B": 3}, 9, True), DATES)
    [scale] = [part for part in morph.order if part.tag[1] == "scale"]
    morph.clear()
    morph.draw([scale], 0.5)
    lit = np.flatnonzero((morph.pixels[..., :3].max(2) > 60).any(0))
    assert np.ptp(lit) <= max(side["x1"] - side["x0"] for side in (scale.a, scale.b)) + 2


def test_numbers_count_and_words_switch():
    assert count("9. 1997", "4. 1997", 0.5) == "6. 1997"
    assert count("3.50", "4.00", 0.5) == "3.75"
    assert [count("4 films", "4 (none)", t) for t in (0.4, 0.6)] == ["4 films", "4 (none)"]
    assert count("7", "9", 0) == "7" and count("7", "9", 1) == "9"


def test_charts_that_do_not_match_are_refused():
    try:
        Morph(bars({"A": 5}), pace("2025-12", [1, 2], 12), DATES)
        Morph(pictures(17)["views_by_year.png"], pictures(17)["views_by_weekday_month.png"], DATES)
    except ValueError:
        return
    raise AssertionError("two different charts were animated")


def test_the_file_plays_in_telegram():
    before, after = bars({"A": 5, "B": 4}), bars({"B": 5, "A": 4})
    with TemporaryDirectory() as folder:
        path = Path(folder) / "out.mp4"
        change = animate(before, after, DATES, path)
        assert change == Change(2, 0, 0), change
        probe = ["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,pix_fmt,width,height,duration", "-of", "csv=p=0", str(path)]
        [stream] = subprocess.run(probe, check=True, capture_output=True, text=True).stdout.split()
        codec, width, height, pixels, seconds = stream.split(",")  # one stream, so no sound
        assert (codec, pixels) == ("h264", "yuv420p") and int(width) <= 1280 and int(width) % 2 == int(height) % 2 == 0
        assert 9 < float(seconds) < 11


def test_a_failed_encoder_leaves_no_file():
    before, after = bars({"A": 5, "B": 4}), bars({"B": 5, "A": 4})
    path_before = os.environ["PATH"]
    with TemporaryDirectory() as folder:
        broken = Path(folder) / "ffmpeg"
        path = Path(folder) / "out.mp4"
        for script in (f"echo part > {path}; exit 1", f"echo part > {path}; cat > /dev/null; exit 1"):
            broken.write_text(f"#!/bin/sh\n{script}\n", encoding="utf-8")
            broken.chmod(0o755)
            os.environ["PATH"] = f"{folder}:{path_before}"
            try:
                animate(before, after, DATES, path)
            except (OSError, RuntimeError):
                pass
            else:
                raise AssertionError("the failure was not reported")
            finally:
                os.environ["PATH"] = path_before
            assert not path.exists()


def main() -> int:
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
    print("test_letterboxd_animation: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

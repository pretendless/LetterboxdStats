"""A short MP4 that turns the chart of one library state into the chart of a later one.

    before, after = Recorder(), Recorder()
    with capturing(before): ...           draw the charts of the earlier state
    with capturing(after): ...            draw them again, for the later one
    animate(before.pictures.get(name), after.pictures[name], ("20 Dec 2026", "30 Dec 2026"), "out.mp4")

Nothing here knows which chart it draws. A Picture is the PNG plus the place of every part of
it, under the names of letterboxd_capture. Parts with the same name move, count and change
color. The others fade, or grow out of their neighbors. The first and last frames are the
normal PNGs.

Words used below: a row is one bar, column or point with everything that belongs to it. A
part of a legend, list or panel, an axis or a title belongs to no row. Coordinates are pixels
from the bottom left. A Picture can be pickled, so animations can be made in other processes.
Pictures hold film titles: do not print them, the run log is public.
"""

from __future__ import annotations

import io
import re
import subprocess
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.backends.backend_agg import RendererAgg
from matplotlib.collections import PathCollection, PolyCollection
from matplotlib.colors import to_rgb
from matplotlib.font_manager import FontProperties
from matplotlib.lines import Line2D
from matplotlib.patches import Polygon, Rectangle
from matplotlib.text import Text
from matplotlib.transforms import Bbox, IdentityTransform
from PIL import Image

from letterboxd_capture import tag_of
from letterboxd_palette import BG, FG, MARK_LIKE_HEX, MARK_STAR_HEX, MARKER_EDGE
from letterboxd_top_charts import _count_avg_stroke

FPS = 25
WIDTH, MAX_HEIGHT = 1280, 2160  # a taller chart gets narrower: phones do not play taller video
# Seconds: the old picture, dimming, a pause, the move, the marks, back to normal, the new picture.
STILL_A, DIM_IN, WAIT, MOVE, MARKS_IN, MARKS, DIM_OUT, STILL_B = 1.2, 0.4, 0.6, 2.4, 0.3, 3.1, 0.4, 1.6
DIM_ROW, DIM_LIST = 0.38, 0.6
UP, DOWN, PUSHED = (np.array(to_rgb(c)) for c in (MARK_STAR_HEX, MARK_LIKE_HEX, "#8A8A8A"))
NUMBER = re.compile(r"\d+(?:\.\d+)?")
TIME = re.compile(r"\d{4}(-\d\d){0,2}")  # a year, a month or a day
PLACES = ("x", "y", "x0", "y0", "x1", "y1", "size", "color")


# --- Recording a chart --------------------------------------------------------


@dataclass
class Picture:
    png: bytes
    dpi: float
    parts: dict = field(default_factory=dict)  # (axes number, part, key) -> what it looks like
    frames: dict = field(default_factory=dict)  # axes number -> plot area and value range


class Recorder:
    """Pass it to capturing(). It keeps a Picture of every chart, by file name."""

    def __init__(self):
        self.pictures: dict[str, Picture] = {}

    def __call__(self, fig, path, options) -> None:
        self.pictures[Path(path).name] = record(fig, path, options)


def record(fig, path, options) -> Picture:
    before = fig.get_dpi()
    dpi = options.get("dpi") or plt.rcParams["savefig.dpi"]
    try:
        fig.set_dpi(dpi)
        fig.canvas.draw()
        return _Reader(fig, Path(path).read_bytes(), dpi, options).picture
    finally:
        fig.set_dpi(before)


class _Reader:
    def __init__(self, fig, png: bytes, dpi: float, options: dict):
        self.renderer = fig.canvas.get_renderer()
        # The same crop as savefig(bbox_inches="tight").
        pad = options.get("pad_inches", plt.rcParams["savefig.pad_inches"])
        box = fig.get_tightbbox(self.renderer).padded(pad)
        self.offset = np.array([box.x0, box.y0]) * dpi
        width, height = Image.open(io.BytesIO(png)).size
        if max(abs(width - box.width * dpi), abs(height - box.height * dpi)) > 1.5:
            raise ValueError("the picture was cropped in another way")
        self.blank = None
        self.picture = Picture(png, dpi)
        self.parts = self.picture.parts
        for text in fig.texts:
            self.text((-1, "word", (text.get_text(),)), text)
        for number, ax in enumerate(fig.axes):
            if hasattr(ax, "_colorbar"):
                self.sprite((number, "scale", ("colors",)), [ax])
            else:
                self.axes(number, ax)

    def axes(self, number: int, ax) -> None:
        box = ax.get_window_extent(self.renderer)
        (x0, y0), (x1, y1) = box.min - self.offset, box.max - self.offset
        frame = dict(x0=x0, y0=y0, x1=x1, y1=y1, x=ax.get_xlim(), y=ax.get_ylim())
        self.picture.frames[number] = frame
        for name, text in (("title", ax.title), ("x", ax.xaxis.label), ("y", ax.yaxis.label)):
            self.text((number, "word", (name,)), text)
        half = plt.rcParams["axes.linewidth"] * self.picture.dpi / 144
        for side, spine in ax.spines.items():
            if spine.get_visible():
                at = {"left": (x0, y0, x0, y1), "right": (x1, y0, x1, y1), "bottom": (x0, y0, x1, y0), "top": (x0, y1, x1, y1)}[side]
                self.box((number, "spine", (side,)), at, spine.get_edgecolor(), half)
        for which, axis in (("x", ax.xaxis), ("y", ax.yaxis)):
            self.ticks(number, ax, which, axis, frame)

        panels, strips = {}, {}
        for artist in ax.get_children():
            name = tag_of(artist)
            if not name or not artist.get_visible():
                continue
            if name.part == "panel":
                panels.setdefault(name.key[0], []).append(artist)
            elif name.part == "segment" and len(name.key) == 3:
                strips.setdefault(name.key[:2], []).append(artist)
            else:
                self.artist(number, ax, name, artist)
        for key, artists in panels.items():
            self.sprite((number, "panel", (key,)), artists)
        for key, artists in strips.items():
            self.gradient((number, "segment", key), ax, artists)
        legend = ax.get_legend()
        if legend:
            for artist in (*legend.get_texts(), *legend.legend_handles, legend.get_title()):
                name = tag_of(artist)
                if not name or not artist.get_visible():
                    continue
                name = name._replace(key=name.key if isinstance(name.key, tuple) else ("legend", name.key))
                rest = [r for r in legend.findobj(Rectangle) if not tag_of(r)]
                if isinstance(artist, Rectangle) and rest:  # the No date swatch is many strips and a rim, one of them has the name
                    self.sprite((number, *name), [artist, *rest])
                else:
                    self.artist(number, ax, name, artist)

    def ticks(self, number: int, ax, which: str, axis, frame: dict) -> None:
        low, high = sorted(axis.get_view_interval())
        for tick in axis.get_major_ticks():
            value = tick.get_loc()
            if not low - 1e-9 <= value <= high + 1e-9:
                continue
            name = tag_of(tick.label1)
            key = name.key if name else (which, round(float(value), 6))
            self.text((number, "name" if name else "tick", key), tick.label1)
            point = (value, frame["y"][0]) if which == "x" else (frame["x"][0], value)
            x, y = ax.transData.transform(point) - self.offset
            scale = self.picture.dpi / 72
            line = tick.gridline
            if line.get_visible():
                at = (x, frame["y0"], x, frame["y1"]) if which == "x" else (frame["x0"], y, frame["x1"], y)
                self.box((number, "grid", (which, round(float(value), 6))), at, line.get_color(), line.get_linewidth() * scale / 2)
            line = tick.tick1line
            if line.get_visible() and line.get_markersize():
                long, half = line.get_markersize() * scale, line.get_markeredgewidth() * scale / 2
                at = (x - half, y - long, x + half, y) if which == "x" else (x - long, y - half, x, y + half)
                self.box((number, "tickmark", key), at, line.get_markeredgecolor())

    def artist(self, number: int, ax, name, artist) -> None:
        tag = (number, *name)
        if isinstance(artist, Text):
            self.text(tag, artist)
        elif isinstance(artist, Rectangle):
            box = artist.get_window_extent(self.renderer)
            self.box(tag, (*(box.min - self.offset), *(box.max - self.offset)), artist.get_facecolor(), z=artist.get_zorder(),
                     value=(round(artist.get_width(), 6), round(artist.get_height(), 6)))
        elif name.part == "points" and isinstance(artist, PathCollection):
            colors = artist.get_facecolors()
            places = ax.transData.transform(artist.get_offsets()) - self.offset
            for n, (key, (x, y)) in enumerate(zip(name.key, places, strict=True)):
                self.parts[number, "point", key] = dict(
                    kind="dot", x=x, y=y, color=colors[n % len(colors)][:3], size=artist.get_sizes()[0] ** 0.5, z=2,
                    value=round(float(artist.get_offsets()[n][1]), 6),
                )
        elif name.part == "line" and isinstance(artist, Line2D):
            self.parts[number, "path", ("line",)] = dict(
                kind="path", keys=name.key, color=np.array(to_rgb(artist.get_color())), width=artist.get_linewidth(), fill=None, z=1)
        elif name.part == "area" and isinstance(artist, PolyCollection):
            *color, alpha = artist.get_facecolor()[0]
            self.parts[number, "path", ("area",)] = dict(kind="path", keys=name.key, color=np.array(color), width=0, fill=alpha, z=0)
        elif isinstance(artist, Line2D) and artist.get_marker() == "s":  # a square in a legend
            x, y = artist.get_transform().transform(np.column_stack(artist.get_data()).astype(float)).mean(0) - self.offset
            half = artist.get_markersize() * self.picture.dpi / 144
            self.box(tag, (x - half, y - half, x + half, y + half), artist.get_markerfacecolor())
        elif isinstance(artist, Line2D):
            (x0, y0), *_, (x1, y1) = artist.get_transform().transform(np.column_stack(artist.get_data()).astype(float)) - self.offset
            key = name.key if isinstance(name.key, tuple) else ("legend", name.key)
            self.parts[number, name.part, key] = dict(
                kind="dash", x0=x0, y0=y0, x1=x1, y1=y1, color=np.array(to_rgb(artist.get_color())), width=artist.get_linewidth(), z=1)
        else:
            self.sprite(tag, [artist])

    def box(self, tag, at, color, half: float = 0.0, z: float = 0, value=None) -> None:
        """A filled rectangle. half: how far a line reaches to each side of it."""
        x0, y0, x1, y1 = at
        if half and x0 == x1:
            x0, x1 = x0 - half, x1 + half
        elif half:
            y0, y1 = y0 - half, y1 + half
        self.parts[tag] = dict(kind="box", x0=x0, y0=y0, x1=x1, y1=y1, color=np.array(to_rgb(color)), z=z, value=value)

    def gradient(self, tag, ax, strips) -> None:
        """The thin strips of a No date segment as one rectangle with a color for each strip."""
        boxes = np.array([[*box.min, *box.max] for box in (s.get_window_extent(self.renderer) for s in strips)])
        side_by_side = np.ptp(boxes[:, 0]) > np.ptp(boxes[:, 1])
        order = np.argsort(boxes[:, 0 if side_by_side else 1])
        width, height = (sum(getattr(s, f"get_{side}")() for s in strips) for side in ("width", "height"))
        self.box(tag, (*(boxes[:, :2].min(0) - self.offset), *(boxes[:, 2:].max(0) - self.offset)), BG, z=strips[0].get_zorder(),
                 value=(round(width, 6), round(height, 6)))
        self.parts[tag]["color"] = np.array([to_rgb(strips[n].get_facecolor()) for n in order])

    def text(self, tag, text) -> None:
        if not text.get_visible() or not text.get_text().strip() or text.get_alpha() == 0:
            return
        x, y = text.get_transform().transform(text.get_position()) - self.offset
        box = text.get_window_extent(self.renderer)
        self.parts[tag] = dict(
            kind="text", s=text.get_text(), x=x, y=y, ha=text.get_ha(), va=text.get_va(), font=text.get_fontproperties().copy(),
            rotation=text.get_rotation(), rotation_mode=text.get_rotation_mode(), color=np.array(to_rgb(text.get_color())),
            effects=text.get_path_effects(), alpha=text.get_alpha() or 1.0, z=3,
            left=box.x0 - self.offset[0], right=box.x1 - self.offset[0], bottom=box.y0 - self.offset[1], top=box.y1 - self.offset[1],
        )

    def sprite(self, tag, artists) -> None:
        """Anything else, as it looks."""
        if self.blank is None:
            width, height = self.renderer.get_canvas_width_height()
            self.blank = RendererAgg(int(width), int(height), self.renderer.dpi)
        self.blank.clear()
        for artist in sorted(artists, key=lambda a: a.get_zorder()):
            artist.draw(self.blank)
        pixels = np.asarray(self.blank.buffer_rgba())
        used = pixels[..., 3] > 0
        rows, columns = np.flatnonzero(used.any(1)), np.flatnonzero(used.any(0))
        if not len(rows):
            return
        top, bottom, left, right = rows[0], rows[-1] + 1, columns[0], columns[-1] + 1
        x, y = self.offset
        self.parts[tag] = dict(
            kind="sprite", image=pixels[top:bottom, left:right].copy(), z=1,
            x0=left - x, x1=right - x, y0=len(pixels) - bottom - y, y1=len(pixels) - top - y,
        )


# --- What changed ---------------------------------------------------------------


def row_of(tag):
    """(axes number, key) of the bar, column or point a part belongs to, or None."""
    number, part, key = tag
    if part == "segment":
        key = key[0]
    return None if part == "title" or isinstance(key, tuple) else (number, key)


def step_of(keys) -> tuple | None:
    """What one step of a line over time is. A week is named by its Monday, so the name alone looks like a day."""
    if not all(TIME.fullmatch(key) for key in keys):
        return None
    gaps = set()
    if len(keys[0]) == 10:
        days = [date.fromisoformat(key).toordinal() for key in keys]
        gaps = {b - a for a, b in zip(days, days[1:])}
    return len(keys[0]), gaps.pop() if len(gaps) == 1 else None


@dataclass
class Change:
    changed: int  # rows of both charts with another value; of columns over time, those with another total
    new: int
    gone: int


@dataclass
class _Part:
    tag: tuple
    a: dict
    b: dict
    layer: tuple
    tone: float = 1.0
    fade: str = ""  # "in" or "out": the part is in one picture only
    swap: bool = False  # the old one goes before the new one comes
    still: bool = False  # the same in every frame of the move


class _Side:
    """One picture on the common canvas, with its rows."""

    def __init__(self, picture: Picture, canvas_height: float, head: float):
        image = Image.open(io.BytesIO(picture.png)).convert("RGB")
        self.image = image
        lift = canvas_height - head - image.height
        move = lambda part: {k: v + lift if k in ("y", "y0", "y1", "top", "bottom") and not isinstance(v, tuple) else v for k, v in part.items()}
        self.parts = {tag: move(part) for tag, part in picture.parts.items()}
        self.frames = {n: {k: v + lift if k in ("y0", "y1") else v for k, v in f.items()} for n, f in picture.frames.items()}
        self.rows: dict[tuple, dict] = {}
        for tag, part in self.parts.items():
            if row_of(tag):
                self.rows.setdefault(row_of(tag), {})[tag] = part
        self.boxes = {row: [p for t, p in parts.items() if t[1] in ("bar", "segment", "point")] for row, parts in self.rows.items()}
        self.boxes = {row: parts for row, parts in self.boxes.items() if parts}
        # The steps of every chart over time: of a line or area, and of stacked columns by day, week or month.
        self.steps = {tag: part["keys"] for tag, part in self.parts.items() if tag[1] == "path"}
        columns: dict[int, set] = {}
        for tag in self.parts:
            if tag[1] == "segment" and row_of(tag):
                columns.setdefault(tag[0], set()).add(tag[2][0])
        for number, keys in columns.items():
            if all(isinstance(key, str) and len(key) > 4 for key in keys) and step_of(keys := sorted(keys)) and not self.horizontal(number):
                self.steps[number, "columns", ()] = keys

    def horizontal(self, number: int) -> bool:
        """Do the bars of this chart start at its left edge?"""
        starts = [min(b.get("x0", np.inf) for b in boxes) for row, boxes in self.boxes.items() if row[0] == number]
        return bool(starts) and all(abs(start - self.frames[number]["x0"]) < 3 for start in starts)

    def span(self, row, low: str, high: str) -> tuple[float, float]:
        boxes = self.boxes[row]
        point = low[0]
        return min(b.get(low, b.get(point)) for b in boxes), max(b.get(high, b.get(point)) for b in boxes)

    def values(self, row) -> dict:
        """What a row shows. Its name can hold a rank, which others can change."""
        shown = {tag[1:]: part.get("s", part.get("value")) for tag, part in self.rows[row].items() if tag[1] not in ("name", "tickmark")}
        return {name: value for name, value in shown.items() if not isinstance(value, tuple) or all(value)}

    def lists(self) -> dict:
        """What the lists and the review inside the chart say, without its color legends."""
        legends = {tag[2] for tag in self.parts if tag[1] == "swatch"}
        return {
            tag: part["s"] for tag, part in self.parts.items()
            if part["kind"] == "text" and isinstance(tag[2], tuple) and tag[1] not in ("word", "tick", "title") and tag[2] not in legends
        }


class Morph:
    """The frames between two pictures of one chart."""

    def __init__(self, before: Picture, after: Picture, dates: tuple[str, str]):
        if before.frames.keys() != after.frames.keys() or before.dpi != after.dpi:
            raise ValueError("not two pictures of one chart")
        sizes = [Image.open(io.BytesIO(p.png)).size for p in (before, after)]
        self.dates = dates
        self.width = max(w for w, _ in sizes)
        self.unit = self.width / 1760  # so that marks look alike in wide and narrow charts
        self.head = round(92 * self.unit)
        self.height = max(h for _, h in sizes) + self.head
        self.scale = min(WIDTH / self.width, MAX_HEIGHT / self.height)
        self.size = tuple(2 * round(n * self.scale / 2) for n in (self.width, self.height))
        self.a, self.b = (_Side(p, self.height, self.head) for p in (before, after))
        self.horizontal = {n: self.b.horizontal(n) and self.a.horizontal(n) for n in after.frames}

        self.renderer = RendererAgg(self.width, self.height, after.dpi)
        self.pixels = np.asarray(self.renderer.buffer_rgba())
        self.font = 160 / after.dpi * self.unit
        self.figure = plt.Figure(dpi=after.dpi)
        self._text, self._dot, self._line = Text(), Line2D([], [], marker="o", markeredgecolor=MARKER_EDGE, linestyle="none"), Line2D([], [])
        self._area = Polygon([[0, 0], [1, 1]], linewidth=0)
        for artist in (self._text, self._dot, self._line, self._area):
            artist.set_figure(self.figure)
            artist.set_transform(IdentityTransform())

        both = self.a.rows.keys() & self.b.rows.keys() & (self.a.boxes.keys() | self.b.boxes.keys())
        self.changed = {row for row in both if self.a.values(row) != self.b.values(row)}
        # A month without films is a new point of the pace line, but no news.
        self.new = {row for row in self.b.boxes.keys() - self.a.rows.keys() if any(self.b.values(row).values())}
        self.gone = {row for row in self.a.boxes.keys() - self.b.rows.keys() if any(self.a.values(row).values())}
        self.change = Change(len(self.changed), len(self.new), len(self.gone))
        self.same = not (self.changed or self.new or self.gone) and self.a.lists() == self.b.lists()
        self.runs = {}
        for tag in (self.a.steps | self.b.steps).keys():
            keys = [set(side.steps.get(tag, ())) for side in (self.a, self.b)]
            self.runs[tag] = sorted(keys[0] | keys[1]), keys[0] & keys[1]
        # A group that joins a top 10 recolors old columns. The count is of columns with another total.
        same_total = sum(self.stacked_over_time(row[0]) and self.total(self.a, row) == self.total(self.b, row) for row in self.changed)
        self.change.changed = int(self.change.changed - same_total)
        self.comparable = all(self.same_step(tag) for tag in self.runs)
        self.apart = {tag[0] for tag, (_, shared) in self.runs.items() if not shared}
        self.sliding = {tag[0] for tag, (keys, shared) in self.runs.items() if shared and self.slides(tag, keys, shared)}
        # Where the first picture ends and the second one begins, for the charts that slide.
        self.ends = {n: (max(self.a.span(r, "x0", "x1")[1] for r in self.a.boxes if r[0] == n),
                         min(self.b.span(r, "x0", "x1")[0] for r in self.b.boxes if r[0] == n)) for n in self.sliding}
        self.ranks = [self.rank(side) for side in (self.a, self.b)]
        # Viewing pace: a new watch raises a count. Every other chart animates only when items move.
        self.pace = self.is_pace()
        self.moved = self.places(self.a) != self.places(self.b)
        self.plan()

    def is_pace(self) -> bool:
        """The pace line has an area fill. The four pace columns are stacked by day, week or month."""
        if any(tag[1] == "path" and tag[2] == ("area",) for tag in self.b.parts):
            return True
        return any(self.stacked_over_time(number) for number in self.b.frames)

    def places(self, side: _Side) -> tuple:
        """Where the items of each plot sit: top to bottom, or left to right. Lengths and ratings are not part of it."""
        rows, groups = [], []
        for number in sorted(side.frames):
            here = [row for row in side.boxes if row[0] == number]
            if self.horizontal.get(number):
                here.sort(key=lambda row: (-side.span(row, "y0", "y1")[0], str(row[1])))
            else:
                here.sort(key=lambda row: (side.span(row, "x0", "x1")[0], str(row[1])))
            rows.append(tuple(row[1] for row in here))
            bands = []
            for tag, part in side.parts.items():
                if tag[0] != number or tag[1] != "segment" or not isinstance(tag[2], tuple) or len(tag[2]) < 2:
                    continue
                along = "x" if self.horizontal.get(number) else "y"
                bands.append((str(tag[2][0]), part[along + "0"], str(tag[2][1])))
            bands.sort()
            groups.append(tuple((column, group) for column, _, group in bands))
        return tuple(rows), tuple(groups)

    def stacked_over_time(self, number: int) -> bool:
        return (number, "columns", ()) in self.runs

    def total(self, side: _Side, row) -> float:
        """The height of a column, or the value of a point."""
        boxes = side.boxes[row]
        return round(sum(p["value"][1] for p in boxes) if self.stacked_over_time(row[0]) else boxes[0]["value"], 3)

    def same_step(self, tag) -> bool:
        """Months cannot turn into weeks. Points with gaps between them, such as days with a rating, have no step."""
        a, b = (step_of(side.steps[tag]) if tag in side.steps else None for side in (self.a, self.b))
        return a is None or b is None or a[0] == b[0] and (None in (a[1], b[1]) or a[1] == b[1])

    def slides(self, tag, keys: list, shared: set) -> bool:
        """Is it a window, such as the last 12 months, that lost its oldest points and got new ones at the end?"""
        first, last = keys.index(min(shared)), keys.index(max(shared))
        lost, came = keys[:first], keys[last + 1 :]
        return bool(lost and came) and lost == [k for k in keys if k not in self.b.steps[tag]] and came == [
            k for k in keys if k not in self.a.steps[tag]]

    def rank(self, side: _Side) -> dict:
        """The place of every bar of the horizontal charts, from the top."""
        ranks = {}
        for number in self.horizontal:
            rows = [row for row in side.boxes if row[0] == number and self.horizontal[number]]
            rows.sort(key=lambda row: -side.span(row, "y0", "y1")[0])
            ranks.update({row: n for n, row in enumerate(rows)})
        return ranks

    # -- where a part of one picture would be in the other

    def anchor(self, side: _Side, other: _Side, row) -> tuple[float, float]:
        """The point its parts move with. A row that is not there gets a place next to its neighbors."""
        number = row[0]
        if self.horizontal[number]:
            if row in side.boxes:
                return 0, sum(side.span(row, "y0", "y1")) / 2
            middles = sorted(sum(side.span(r, "y0", "y1")) / 2 for r in side.boxes if r[0] == number)
            if not middles:
                return self.anchor(other, side, row)
            return 0, middles[0] - (middles[1] - middles[0] if len(middles) > 1 else side.frames[number]["y1"] - middles[0])
        if row in side.boxes:
            return sum(side.span(row, "x0", "x1")) / 2, side.span(row, "y0", "y1")[1]
        shared = [r for r in side.boxes if r[0] == number and r in other.boxes]
        if row not in other.boxes or not shared:
            return 0, 0
        if number in self.sliding:
            return self.beyond(side, other, row, shared)
        middle = lambda r: sum(other.span(r, "x0", "x1")) / 2
        left = max((r for r in shared if middle(r) < middle(row)), key=middle, default=None)
        right = min((r for r in shared if middle(r) > middle(row)), key=middle, default=None)
        x0, x1 = (side.span(r, "x0", "x1")[n] if r else None for r, n in ((left, 1), (right, 0)))
        y0, y1 = (side.span(r, "y0", "y1")[1] if r else None for r in (left, right))
        if left is None or right is None:
            return (x0, y0) if left else (x1, y1)
        share = (middle(row) - middle(left)) / (middle(right) - middle(left))
        return lerp(x0, x1, share), lerp(y0, y1, share)

    def beyond(self, side: _Side, other: _Side, row, shared: list) -> tuple[float, float]:
        """Where a point or column outside a window would be: as many steps from the edge as in the other picture."""
        at = lambda s, r: sum(s.span(r, "x0", "x1")) / 2
        edge = min(shared) if row < min(shared) else max(shared)
        steps = []
        for s in (side, other):
            first, *_, last = sorted(at(s, r) for r in s.boxes if r[0] == row[0])
            steps.append((last - first) / (len([r for r in s.boxes if r[0] == row[0]]) - 1))
        scale = steps[0] / steps[1]
        x = at(side, edge) + (at(other, row) - at(other, edge)) * scale
        return x, self.level(side, other, row[0], other.span(row, "y0", "y1")[1])

    def level(self, side: _Side, other: _Side, number: int, y: float) -> float:
        """The height in one picture that has the value of height y in the other."""
        here, there = side.frames[number], other.frames[number]
        value = lerp(*there["y"], (y - there["y0"]) / (there["y1"] - there["y0"]))
        low, high = here["y"]
        return lerp(here["y0"], here["y1"], (value - low) / (high - low))

    def ghost(self, tag, part: dict, side: _Side, other: _Side) -> dict:
        """The part of the other picture as it would stand in this one."""
        number, name, key = tag
        row, frame, ghost = row_of(tag), side.frames.get(number), dict(part)
        if name in ("tick", "grid", "tickmark") and row is None:  # a value of an axis
            which, value = key
            low, high = frame[which]
            at = lerp(frame[which + "0"], frame[which + "1"], (value - low) / (high - low))
            if part["kind"] == "text":
                return ghost | {which: at}
            half = (part[which + "1"] - part[which + "0"]) / 2
            across = "y" if which == "x" else "x"
            ends = {k: frame[k] for k in (across + "0", across + "1")} if name == "grid" else {}
            return ghost | {which + "0": at - half, which + "1": at + half} | ends
        if row is None:
            return ghost
        if part["kind"] == "box" and name != "tickmark" and not (self.horizontal[number] and row not in side.boxes):
            along, across = ("x", "y") if self.horizontal[number] else ("y", "x")
            if row not in side.boxes:  # a new column opens between its neighbors
                x = self.anchor(side, other, row)[0] or (part["x0"] + part["x1"]) / 2
                if number in self.sliding:  # a column of a window waits outside it, or leaves, as it is
                    half = (part["x1"] - part["x0"]) / 2
                    return ghost | dict(x0=x - half, x1=x + half, **{k: self.level(side, other, number, part[k]) for k in ("y0", "y1")})
                return ghost | dict(x0=x, x1=x, y0=frame["y0"], y1=frame["y0"])
            pieces = sorted((p[along + "0"], n, t) for n, (t, p) in enumerate(other.rows[row].items()) if t[1] == name)
            below = [side.parts[t] for start, _, t in pieces if start < part[along + "0"] + 1e-6 and t != tag and t in side.parts]
            box = below[-1] if below else side.boxes[row][0]
            at = box[along + "1"] if below else side.span(row, along + "0", along + "1")[0]
            return ghost | {along + "0": at, along + "1": at, across + "0": box[across + "0"], across + "1": box[across + "1"]}
        here, there = self.anchor(side, other, row), self.anchor(other, side, row)
        dx, dy = (0, 0) if there == (0, 0) or here == (0, 0) else np.subtract(here, there)
        for k in ghost.keys() & {"x", "x0", "x1", "left", "right"}:
            ghost[k] += dx
        for k in ghost.keys() & {"y", "y0", "y1", "top", "bottom"} if name not in ("tickmark", "name") or self.horizontal[number] else ():
            ghost[k] += dy
        return ghost

    # -- the parts in the order they are drawn

    def plan(self) -> None:
        self.order: list[_Part] = []
        for tag in dict.fromkeys([*self.a.parts, *self.b.parts]):
            a, b = self.a.parts.get(tag), self.b.parts.get(tag)
            fade = "in" if a is None else "out" if b is None else ""
            a = a or self.ghost(tag, b, self.a, self.b)
            b = b or self.ghost(tag, a, self.b, self.a)
            row = row_of(tag)
            part = _Part(tag, a, b, self.layer(tag, a, b), fade=fade)
            shift = max((abs(a[k] - b[k]) for k in PLACES[:6] if k in a), default=0)
            if row is None:
                in_list = tag[1] not in ("word", "tick", "grid", "tickmark", "spine", "path", "scale")
                part.tone = DIM_LIST if in_list and b["kind"] != "dash" else 1.0
                part.swap = not fade and b["kind"] in ("text", "box", "sprite") and (
                    a.get("s") != b.get("s") and tag[1] != "tick" or in_list and tag[1] != "panel" and shift > 2 * self.unit)
            elif row not in self.changed | self.new | self.gone and row in self.b.boxes and b["kind"] != "dot":  # a dark dot looks like a hole in the line
                part.tone = DIM_ROW
            same_look = a.get("s") == b.get("s") and np.array_equal(a.get("color"), b.get("color")) and a.get("size") == b.get("size")
            same_image = a["kind"] != "sprite" or np.array_equal(a["image"], b["image"])
            part.still = not fade and shift < 0.01 and same_look and same_image and b["kind"] not in ("path", "dash") and (part.layer[0] < 2 or self.outside(b))
            self.order.append(part)
        moving = {row_of(part.tag) for part in self.order if not part.still}
        for part in self.order:  # a resting label would vanish under its own growing bar
            part.still = part.still and (row_of(part.tag) is None or row_of(part.tag) not in moving)
        self.order.sort(key=lambda part: part.layer)
        self.by_tag = {p.tag: p for p in self.order}
        self.base = None

    def layer(self, tag, a: dict, b: dict) -> tuple:
        """Grid, resting rows, moving rows one by one, axes and titles, then lists and panels."""
        row, z = row_of(tag), b["z"]
        if tag[1] == "grid":
            return 0, 0, "", 0
        if row and self.horizontal[row[0]] and row in self.a.boxes.keys() | self.b.boxes.keys():
            here, there = (self.anchor(s, o, row)[1] for s, o in ((self.a, self.b), (self.b, self.a)))
            if abs(here - there) > 0.5:
                return 2, (row not in self.changed) * -1e6 + abs(here - there), str(row), z
            return 1, 0, str(row), z
        if row or tag[1] in ("path",) or b["kind"] == "dash" and tag[2] == ("legend", "line"):
            return 1, z, str(row), 0
        if tag[1] in ("word", "tick", "tickmark", "spine", "scale"):
            return 3, z, "", 0
        return 4, z, "", 0

    def outside(self, part: dict) -> bool:
        """Is it clear of every plot, where rows could pass over or under it?"""
        x0, x1 = part.get("left", part.get("x0")), part.get("right", part.get("x1"))
        y0, y1 = part.get("bottom", part.get("y0")), part.get("top", part.get("y1"))
        return all(x1 < f["x0"] or x0 > f["x1"] or y1 < f["y0"] or y0 > f["y1"] for s in (self.a, self.b) for f in s.frames.values())

    # -- drawing

    def paint(self, x0, y0, x1, y1, color, alpha: float = 1.0, start: float | None = None, along: str = "x") -> None:
        """A box with soft edges, where Agg would snap to whole pixels and make slow moves jump.

        start: where to begin painting, for a piece whose left or lower end another piece will cover.
        """
        lo, hi = (x0, x1) if along == "x" else (y0, y1)
        if along == "x":
            x0 = x0 if start is None else start
        else:
            y0 = y0 if start is None else start
        top, bottom = self.height - y1, self.height - y0
        left, right = max(0, int(np.floor(x0))), min(self.width, int(np.ceil(x1)))
        first, last = max(0, int(np.floor(top))), min(self.height, int(np.ceil(bottom)))
        if right <= left or last <= first or alpha <= 0:
            return
        xs, ys = np.arange(left, right), np.arange(first, last)
        cover_x = np.clip(np.minimum(xs + 1, x1) - np.maximum(xs, x0), 0, 1)
        cover_y = np.clip(np.minimum(ys + 1, bottom) - np.maximum(ys, top), 0, 1)
        color = np.asarray(color, np.float32) * 255
        if color.ndim == 2:  # a gradient
            middle = xs + 0.5 if along == "x" else self.height - ys - 0.5
            color = color[np.clip((middle - lo) / max(hi - lo, 1e-6) * len(color), 0, len(color) - 1).astype(int)]
            color = color[None, :] if along == "x" else color[:, None]
        else:
            color = color[None, None]
        area = self.pixels[first:last, left:right, :3]
        inner = np.s_[1:-1, 1:-1]
        if alpha >= 1 and len(xs) > 2 and len(ys) > 2 and cover_x[1:-1].min() == 1 and cover_y[1:-1].min() == 1:
            area[inner] = color[:, 1:-1] if color.shape[1] > 1 else color[1:-1] if color.shape[0] > 1 else color
            edges = (np.s_[:1, :], np.s_[-1:, :], np.s_[1:-1, :1], np.s_[1:-1, -1:])
        else:
            edges = (np.s_[:, :],)
        for edge in edges:
            cover = (cover_y[edge[0], None] * cover_x[None, edge[1]] * alpha)[..., None]
            ink = color[edge[0] if color.shape[0] > 1 else slice(None), edge[1] if color.shape[1] > 1 else slice(None)]
            area[edge] = area[edge] * (1 - cover) + ink * cover + 0.5

    def write(self, s: str, x, y, color, *, alpha=1.0, font=None, points=0.0, ha="left", va="center", effects=None, box=None, **turn):
        if alpha <= 0.02:
            return None
        text = self._text
        text.set_fontproperties(font or FontProperties(weight="bold", size=points * self.font))
        text.set(text=s, position=(x, y), color=np.clip(color, 0, 1), alpha=min(1.0, alpha), ha=ha, va=va,
                 rotation=turn.get("rotation", 0), rotation_mode=turn.get("rotation_mode") or "default")
        text.set_path_effects(effects or [])
        text.set_bbox(box)
        text.draw(self.renderer)
        return text.get_window_extent(self.renderer)

    def plot(self, number: int, t: float, dot: float = 0) -> Bbox:
        """Where lines, dots and columns may be. A step of a long window is smaller than the margin of the plot,
        so the last frame begins at the first point that stays, and the first frame ends at the last old one."""
        a, b = (dict(side.frames[number]) for side in (self.a, self.b))
        if number in self.sliding:
            radius = dot * self.renderer.dpi / 144 + 1 if dot else 0
            a["x1"], b["x0"] = self.ends[number][0] + radius, self.ends[number][1] - radius
        return Bbox.from_extents(*(lerp(a[k], b[k], t) for k in ("x0", "y0", "x1", "y1")))

    def dot(self, x, y, color, size, alpha=1.0, inside: Bbox | None = None) -> None:
        if alpha > 0.02:
            self._dot.set_clip_box(inside)
            self._dot.set_data([x], [y])
            self._dot.set(markerfacecolor=np.clip(color, 0, 1), markersize=size, markeredgewidth=0.7, alpha=min(1.0, alpha))
            self._dot.draw(self.renderer)

    def alpha(self, part: _Part, t: float) -> float:
        late, early = ease((t - 0.6) / 0.4), 1 - ease(t / 0.4)
        if part.swap:
            return early if t < 0.5 else late
        if not part.fade:
            return 1.0
        row, kind = row_of(part.tag), part.b["kind"]
        fresh = t if part.fade == "in" else 1 - t
        if row and row not in self.a.boxes.keys() & self.b.boxes.keys() and self.horizontal[row[0]]:
            # The whole row comes from below the last one. It must not cross the axis labels.
            x, y = np.array(self.anchor(self.a, self.b, row)) * (1 - t) + np.array(self.anchor(self.b, self.a, row)) * t
            floor = lerp(self.a.frames[row[0]]["y0"], self.b.frames[row[0]]["y0"], t)
            return ease(fresh / 0.45) * min(1.0, max(0.0, (y - floor) / (24 * self.unit)))
        if row and kind == "box" and part.tag[1] != "tickmark" and part.tag[0] not in self.apart:
            return 1.0  # it grows
        if kind == "dot" and part.tag[0] not in self.apart:
            return 1.0 if part.tag[0] in self.sliding else min(1.0, 5 * fresh)
        return late if part.fade == "in" else early

    def draw(self, parts: list[_Part], t: float) -> None:
        pieces, group = [], None
        for part in [*parts, None]:
            row = row_of(part.tag) if part else None
            stacked = part is not None and part.tag[1] in ("bar", "segment")
            if pieces and (not stacked or row != group):
                self.stack(pieces, group[0], t)
                pieces = []
            if part is None:
                break
            if row != group and part.layer[0] == 2 and 0 < t < 1:
                self.band(row, t, self.alpha(part, t))
            group = row
            alpha = self.alpha(part, t)
            if alpha <= 0:
                continue
            a, b = (part.a, part.a) if part.swap and t < 0.5 else (part.b, part.b) if part.swap else (part.a, part.b)
            now = {k: lerp(a[k], b[k], t) for k in PLACES if k in b}
            color = now.get("color", 0) * part.tone
            which = part.tag[2][0] if part.tag[1] in ("grid", "tick", "tickmark") and not row else "x" if part.tag[0] in self.sliding and row else ""
            if part.fade and which and part.tag[1] in ("grid", "tick", "tickmark", "name", "count"):  # its place is outside the plot for now
                if not self.inside(part.tag[0], which, now[which] if which in now else (now[which + "0"] + now[which + "1"]) / 2, t):
                    continue
            if stacked:
                pieces.append((now, color, alpha))
            elif b["kind"] == "box":
                self.paint(now["x0"], now["y0"], now["x1"], now["y1"], color, alpha)
            elif b["kind"] == "text":
                s = count(a["s"], b["s"], t) if row else (a if t < 0.5 else b)["s"]
                self.write(s, now["x"], now["y"], color, alpha=alpha * b["alpha"], font=b["font"], ha=b["ha"], va=b["va"],
                           effects=b["effects"], rotation=b["rotation"], rotation_mode=b["rotation_mode"])
            elif b["kind"] == "dot":
                self.dot(now["x"], now["y"], color, now["size"], alpha, self.plot(part.tag[0], t, now["size"]))
            elif b["kind"] == "path":
                self.path(part, t)
            elif b["kind"] == "dash":
                self._line.set(clip_box=None, linestyle="--", linewidth=b["width"], color=np.clip(color, 0, 1), alpha=min(1.0, alpha))
                self._line.set_data([now["x0"], now["x1"]], [now["y0"], now["y1"]])
                self._line.draw(self.renderer)
            else:
                self.stamp(b["image"], now, alpha, part.tone)

    def inside(self, number: int, which: str, at: float, t: float) -> bool:
        a, b = (side.frames[number] for side in (self.a, self.b))
        return lerp(a[which + "0"], b[which + "0"], t) - 2 <= at <= lerp(a[which + "1"], b[which + "1"], t) + 2

    def band(self, row, t: float, alpha: float) -> None:
        """Hide the rows that a moving row passes over."""
        a, b = (side.frames[row[0]] for side in (self.a, self.b))
        side = self.b if row in self.b.boxes else self.a
        half = np.ptp(side.span(row, "y0", "y1")) / 2 + 4 * self.unit
        y = lerp(self.anchor(self.a, self.b, row)[1], self.anchor(self.b, self.a, row)[1], t)
        name = min(p["left"] for r, parts in side.rows.items() if r[0] == row[0] for p in parts.values() if p["kind"] == "text")
        self.paint(min(name - 4 * self.unit, lerp(a["x0"], b["x0"], t) + 1), y - half, lerp(a["x1"], b["x1"], t), y + half, to_rgb(BG), 0.92 * np.sin(np.pi * t) ** 0.5 * alpha)

    def stack(self, pieces: list, number: int, t: float) -> None:
        """Touching pieces of one bar. Each is painted from the start of the bar and the earlier ones cover it, so no seam shows."""
        along = "x" if self.horizontal[number] else "y"
        if number in self.sliding:
            plot = self.plot(number, t)
            pieces = [(now | dict(x0=max(now["x0"], plot.x0), x1=min(now["x1"], plot.x1)), *look) for now, *look in pieces]
        pieces = [p for p in pieces if p[0][along + "1"] - p[0][along + "0"] > 0.01 and p[0]["x1"] - p[0]["x0"] > 0.01]
        if not pieces:
            return
        alpha, start = pieces[0][2], min(p[0][along + "0"] for p in pieces)
        under = None
        if alpha < 1:
            rows = slice(max(0, int(self.height - max(p[0]["y1"] for p in pieces)) - 1), int(self.height - min(p[0]["y0"] for p in pieces)) + 2)
            under = self.pixels[rows].copy()
        for now, color, _ in sorted(pieces, key=lambda p: -p[0][along + "1"]):
            self.paint(now["x0"], now["y0"], now["x1"], now["y1"], color, start=start, along=along)
        if under is not None:
            self.pixels[rows] = under * (1 - alpha) + self.pixels[rows] * alpha + 0.5

    def path(self, part: _Part, t: float) -> None:
        """A line or area through its points. Without a common point the old one fades before the new one comes."""
        number = part.tag[0]
        keys, shared = self.runs[part.tag]
        plot = self.plot(number, t)
        if shared:
            runs = [([self.by_tag[number, "point", k] for k in keys], t, 1.0)]
        else:
            runs = [([self.by_tag[number, "point", k] for k in keys if (number, "point", k) in side.parts], at, alpha)
                    for side, at, alpha in ((self.a, 0, 1 - ease(t / 0.4)), (self.b, 1, ease((t - 0.6) / 0.4)))]
        color = np.clip(lerp(part.a["color"], part.b["color"], t), 0, 1)
        for points, at, alpha in runs:
            if not points or alpha <= 0:
                continue
            places = [[lerp(p.a[k], p.b[k], at) for k in "xy"] for p in points]
            if part.b["fill"]:
                self._area.set_xy([[places[0][0], plot.y0], *places, [places[-1][0], plot.y0]])
                self._area.set(clip_box=plot, facecolor=color, alpha=part.b["fill"] * min(1.0, alpha))
                self._area.draw(self.renderer)
            else:
                self._line.set(clip_box=plot, linestyle="-", linewidth=part.b["width"], color=color, alpha=min(1.0, alpha), solid_capstyle="round")
                self._line.set_data(*zip(*places))
                self._line.draw(self.renderer)

    def stamp(self, image: np.ndarray, now: dict, alpha: float, tone: float) -> None:
        width, height = max(1, round(now["x1"] - now["x0"])), max(1, round(now["y1"] - now["y0"]))
        if image.shape[:2] != (height, width):
            image = np.asarray(Image.fromarray(image).resize((width, height), Image.BILINEAR))
        left, top = max(0, round(now["x0"])), max(0, round(self.height - now["y1"]))
        area = self.pixels[top : top + height, left : left + width, :3]
        image = image[: area.shape[0], : area.shape[1]].astype(np.float32)
        cover = image[..., 3:] / 255 * alpha
        area[:] = area * (1 - cover) + image[..., :3] * tone * cover + 0.5

    def header(self, t: float) -> None:
        y, left, right = self.height - self.head / 2, self.width * 0.02, self.width * 0.98
        on, off, gap, thin = np.array(to_rgb(FG)), np.array(to_rgb("#6A6A6A")), 30 * self.unit, 2 * self.unit
        x0 = self.write(self.dates[0], left, y, lerp(on, off, t), points=15).x1 + gap
        x1 = self.write(self.dates[1], right, y, lerp(off, on, t), points=15, ha="right").x0 - gap
        self.paint(x0, y - thin, x1, y + thin, to_rgb("#3A3A3A"))
        self.paint(x0, y - thin, lerp(x0, x1, t), y + thin, UP)
        self.dot(lerp(x0, x1, t), y, UP, 8.5 * self.font)

    def clear(self) -> None:
        self.pixels[..., :3] = np.array(to_rgb(BG)) * 255
        self.pixels[..., 3] = 255

    def picture(self, side: _Side) -> None:
        """The normal PNG under the dates."""
        self.clear()
        self.pixels[self.head : self.head + side.image.height, : side.image.width, :3] = np.asarray(side.image)
        self.header(0 if side is self.a else 1)

    def frame(self, t: float, marks: bool = False) -> None:
        if self.base is None:
            self.clear()
            self.draw([p for p in self.order if p.still], 0)
            self.base = self.pixels.copy()
        self.pixels[:] = self.base
        self.draw([p for p in self.order if not p.still], t)
        self.header(t)
        if marks:
            self.marks()

    # -- marks: ▲ 9, +0.19, NEW

    def mark(self, row) -> list[tuple[str, np.ndarray]]:
        if row in self.new:
            return [("NEW", UP)]
        if row not in self.a.rows:
            return []
        marks = []
        step = self.ranks[0].get(row, 0) - self.ranks[1].get(row, 0)
        if step:
            color = PUSHED if row not in self.changed else UP if step > 0 else DOWN
            marks.append((f"{'▲' if step > 0 else '▼'} {abs(step)}", color))
        old, new = ({tag[1]: part["s"].strip("()") for tag, part in side.rows[row].items() if part["kind"] == "text"} for side in (self.a, self.b))
        shown = "count" if "count" in new else "mean"
        old, new = old.get(shown, ""), new.get(shown, "")
        if row in self.changed and (not new or self.stacked_over_time(row[0]) and not old):  # a point or column without a label
            old, new = (f"{self.total(side, row):g}" for side in (self.a, self.b))
        if old != new and all(NUMBER.fullmatch(v) for v in (old, new)):
            gain = float(new) - float(old)
            marks.append((f"{'+' if gain > 0 else '−'}{abs(gain):.{len(new.partition('.')[2])}f}", UP if gain > 0 else DOWN))
        return marks

    def marks(self) -> None:
        box = dict(boxstyle="round,pad=0.15", facecolor=BG, edgecolor="none", alpha=0.7)
        taken: list[Bbox] = []
        # New points come last: they are the ones to go without a word where points stand close together.
        for row in sorted(self.b.boxes, key=lambda row: (row in self.new, -self.anchor(self.b, self.a, row)[0])):
            texts = [p for t, p in self.b.rows[row].items() if p["kind"] == "text" and (t[1] != "name" or self.horizontal[row[0]])]
            marks = self.mark(row)
            x, y = self.anchor(self.b, self.a, row)
            if self.horizontal[row[0]] and texts:
                x = max(p["right"] for p in texts) + 26 * self.unit
                for s, color in marks:
                    x = self.write(s, x, y, color, points=13, effects=_count_avg_stroke(), box=box).x1 + 18 * self.unit
                continue
            point = self.b.boxes[row][0]
            if marks and point["kind"] == "dot" and not texts:
                self.dot(x, y, marks[0][1], point["size"] * 1.4)
            y = max([y, *(p["top"] for p in texts)]) + 7 * self.unit
            for s, color in marks:
                size = 11 * self.font * self.renderer.dpi / 72
                place = Bbox.from_extents(x - 0.42 * size * len(s), y, x + 0.42 * size * len(s), y + size)
                if not any(place.overlaps(other) for other in taken):
                    taken.append(place)
                    self.write(s, x, y, color, points=11, ha="center", va="bottom", effects=_count_avg_stroke(), box=box)

    # -- the whole clip

    def shot(self) -> Image.Image:
        return Image.fromarray(self.pixels[..., :3].copy()).resize(self.size, Image.LANCZOS)

    def clip(self):
        """(frame, how many times to show it)."""
        n = lambda seconds: max(1, round(seconds * FPS))
        fade = lambda a, b, seconds: ((Image.blend(a, b, ease(i / n(seconds))), 1) for i in range(1, n(seconds)))
        self.picture(self.a)
        first = self.shot()
        yield first, n(STILL_A)
        self.frame(0)
        dimmed = self.shot()
        yield from fade(first, dimmed, DIM_IN)
        yield dimmed, n(WAIT)
        for i in range(1, n(MOVE)):
            self.frame(ease(i / n(MOVE)))
            yield self.shot(), 1
        self.frame(1)
        moved = self.shot()
        self.frame(1, marks=True)
        marked = self.shot()
        yield from fade(moved, marked, MARKS_IN)
        yield marked, n(MARKS)
        self.picture(self.b)
        last = self.shot()
        yield from fade(marked, last, DIM_OUT)
        yield last, n(STILL_B)


def lerp(a, b, t):
    return a + (b - a) * t


def ease(t: float) -> float:
    t = min(1.0, max(0.0, t))
    return min(1.0, t * t * t * (t * (6 * t - 15) + 10))


def count(old: str, new: str, t: float) -> str:
    """"9. 1997" on the way to "4. 1997". Texts with other words change at once."""
    if old == new or t <= 0:
        return old
    if t >= 1:
        return new
    if NUMBER.sub("#", old) != NUMBER.sub("#", new):
        return old if t < 0.5 else new
    places = lambda *numbers: max(len(n.partition(".")[2]) for n in numbers)
    steps = iter(f"{lerp(float(a), float(b), t):.{places(a, b)}f}" for a, b in zip(NUMBER.findall(old), NUMBER.findall(new)))
    return NUMBER.sub(lambda _: next(steps), new)


def animate(before: Picture | None, after: Picture, dates: tuple[str, str], path) -> Change | None:
    """Write the MP4 and say what changed.

    None and no file when there is no earlier chart, when a line went from months to weeks or days,
    or when both show the same data. The pictures can still differ then: the first film of a year
    shifts the colors of all years.

    A viewing-pace chart is animated whenever its data changed, so a newly watched film shows up.
    Every other chart is animated only when the order of its items changed: a row, column or point
    moved, arrived or left. The same places with other counts or ratings stay a still picture.
    """
    if before is None or before.png == after.png:
        return None
    morph = Morph(before, after, dates)
    if morph.same or not morph.comparable:
        return None
    if not morph.pace and not morph.moved:
        return None
    size = "x".join(str(n) for n in morph.size)
    color = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"]
    encoder = subprocess.Popen(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", size, "-r", str(FPS), "-i", "-",
         "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p", "-an", "-c:v", "libx264", "-threads", "1",
         "-preset", "medium", "-crf", "20", *color, "-movflags", "+faststart", str(path)],
        stdin=subprocess.PIPE,
    )
    try:
        for image, times in morph.clip():
            data = image.tobytes()
            for _ in range(times):
                encoder.stdin.write(data)
        encoder.stdin.close()
        failed = encoder.wait()
    except BaseException:
        encoder.kill()
        encoder.wait()
        Path(path).unlink(missing_ok=True)
        raise
    if failed:
        Path(path).unlink(missing_ok=True)
        raise RuntimeError("ffmpeg failed")
    return morph.change

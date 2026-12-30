"""Names for the parts of a chart, and a hook that hands over every finished figure.

Two pictures of the same chart, before and after new films, can only be compared when each
part has a name that does not depend on its place. The chart code gives those names:

    tag(artist, "mean", "1959")          the average drawn for release year 1959

A name is (part, key). It is unique among the visible artists of one axes, and the same
film, year or genre gets the same key in every picture of that chart. Keys:

    row or column                         "1959", "Drama", "2026-01", "Name|||Year" for a film
    piece of a stack                      (column or row, year or genre), and the strip number
                                          for the No date gradient
    list or legend inside a chart         (its title, the entry)
    line, area, points of a line chart    a tuple: the keys of its points, in order

Titles, axis labels and value ticks have no tag: there is one of each, and a value tick is
known by its number.

    with capturing(lambda fig, path, options: ...):
        ...                               called after each picture is written

Tags and capturing never change a picture. Keys can hold film titles: do not print them,
the run log is public.
"""

from __future__ import annotations

from collections import namedtuple
from contextlib import contextmanager

Tag = namedtuple("Tag", "part key")

_on_save = None


def tag(artist, part: str, key):
    """Name an artist. Matplotlib keeps the name and does not draw it."""
    artist.set_gid(Tag(part, key))
    return artist


def tag_each(artists, part: str, keys) -> None:
    for artist, key in zip(artists, keys, strict=True):
        tag(artist, part, key)


def tag_of(artist) -> Tag | None:
    gid = artist.get_gid()
    return gid if isinstance(gid, Tag) else None


@contextmanager
def capturing(on_save):
    """Call on_save(fig, path, savefig options) after every chart picture. The figure is still open."""
    global _on_save
    before, _on_save = _on_save, on_save
    try:
        yield
    finally:
        _on_save = before


def picture_saved(fig, path, options: dict) -> None:
    if _on_save is not None:
        _on_save(fig, path, options)

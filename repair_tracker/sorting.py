"""Sorts lists by the column heading a person clicked.
The address is only looked up in a fixed list of columns, never put in a query.
Rows are sorted in Python so profit and accent-free text sorting work as on the pages.
"""

import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

ASC = "asc"
DESC = "desc"
_ARROWS = {ASC: "\u25b2", DESC: "\u25bc"}
_ARIA = {ASC: "ascending", DESC: "descending"}


class SortError(ValueError):
    """Raised when the address asks for a sort that does not exist."""


@dataclass(frozen=True)
class Column:
    """One sortable column: address key, heading and how to get a row's sort value."""

    key: str  # what appears in the address, such as "make"
    label: str  # the heading
    # Sort value for one row. None means nothing here; those rows go last.
    value: Callable[[Mapping], object]


def text_key(text) -> str | None:
    """Return text to sort by, ignoring case, accents and outer spaces. Blank gives None."""
    decomposed = unicodedata.normalize("NFKD", (text or "").strip())
    cleaned = "".join(
        character for character in decomposed if not unicodedata.combining(character)
    ).casefold()
    return cleaned or None


def parse(args: Mapping, columns: Sequence[Column], default_key: str, default_dir: str):
    """Read ?sort=...&dir=... from the address. Returns (column, direction).
    Missing values use the defaults. Raises SortError for an unknown column or direction.
    """
    by_key = {column.key: column for column in columns}
    key = args.get("sort", default_key)
    direction = args.get("dir", default_dir)
    if key not in by_key:
        raise SortError("Unknown sort column.")
    if direction not in (ASC, DESC):
        raise SortError("The sort direction must be asc or desc.")
    return by_key[key], direction


def sort_rows(rows: Sequence, column: Column, direction: str) -> list:
    """Sort rows by a column. Ties keep their incoming order, in both directions.
    Rows with nothing in the column go last either way.
    """
    present = [row for row in rows if column.value(row) is not None]
    missing = [row for row in rows if column.value(row) is None]
    present.sort(key=column.value, reverse=direction == DESC)
    return present + missing


def headings(
    columns: Sequence[Column],
    current_key: str,
    current_dir: str,
    make_url: Callable[..., str],
    preserved: Mapping | None = None,
) -> list[dict]:
    """Build each heading: label, click address and arrow.
    Clicking a new column sorts ascending; the current one reverses. `preserved` keeps filters.
    """
    result = []
    for column in columns:
        is_current = column.key == current_key
        next_dir = (DESC if current_dir == ASC else ASC) if is_current else ASC
        result.append(
            {
                "key": column.key,
                "label": column.label,
                "url": make_url(**{**(preserved or {}), "sort": column.key, "dir": next_dir}),
                "arrow": _ARROWS[current_dir] if is_current else "",
                "aria_sort": _ARIA[current_dir] if is_current else "",
            }
        )
    return result

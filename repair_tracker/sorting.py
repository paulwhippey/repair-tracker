"""Sorting a list by the column heading a person clicked.

The sort is chosen from a fixed list of columns defined in the code. What arrives in the web
address is only ever looked up in that list, and is never placed in a query, so an altered
address cannot change what the database is asked.

The rows are sorted here in Python, not in SQL, for three reasons. Profit is worked out by one
function used everywhere, and copying it into SQL would give two calculations that could
drift apart. Text can be sorted ignoring accents as well as case, which SQLite's NOCASE
cannot do. And the lists are small, so it costs nothing noticeable.
"""

import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

ASC = "asc"
DESC = "desc"
_ARROWS = {ASC: "\u25b2", DESC: "\u25bc"}
_ARIA = {ASC: "ascending", DESC: "descending"}


class SortError(ValueError):
    """The address asked for a sort that does not exist."""


@dataclass(frozen=True)
class Column:
    key: str  # what appears in the address, such as "make"
    label: str  # the heading
    # What to sort by for one row. None means "nothing here", and those rows go last.
    value: Callable[[Mapping], object]


def text_key(text) -> str | None:
    """Text to sort by, ignoring case, accents and surrounding spaces. Blank counts as nothing.

    Accents are removed because otherwise a letter such as e with an acute accent sorts after
    z, since it comes later in the character table, and "\u00c9clair" would come after
    "Zebra". After this, "Zoe" and "Zo\u00eb" sort together.
    """
    decomposed = unicodedata.normalize("NFKD", (text or "").strip())
    cleaned = "".join(ch for ch in decomposed if not unicodedata.combining(ch)).casefold()
    return cleaned or None


def parse(args: Mapping, columns: Sequence[Column], default_key: str, default_dir: str):
    """Read ?sort=...&dir=... from the address. Returns (column, direction).

    Raises SortError for a column that is not in the list or a direction that is not asc or
    desc. A missing value means the default.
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
    """Sort rows by a column. The rows should already be in the order wanted for ties.

    Python's sort keeps equal rows in the order they came in, even when reversed, so ties
    stay in that order whichever way the column is sorted. Rows with nothing in the column go
    last in both directions, so a list sorted by date sold always starts with sold items.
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
    """What each heading needs: its label, the address a click goes to, and its arrow.

    Clicking a column that is not the current one sorts ascending. Clicking the current one
    reverses it. `preserved` carries filters, such as the status, through the click.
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

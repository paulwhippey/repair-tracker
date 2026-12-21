"""The rows and sortable columns of the item, stock and document lists."""

import sqlite3

from . import documents, profit, sorting, status, stock
from .sorting import ASC, DESC, Column, text_key


def _by_make(row):
    make = text_key(row["make"])
    return None if make is None else (make, text_key(row["model"]) or "")


# --- items ----------------------------------------------------------------------------

ITEM_COLUMNS = (
    Column("code", "Code", lambda r: r["id"]),
    Column("item_id", "Item ID", lambda r: r["item_ref"]),
    Column("make", "Make", _by_make),
    Column("model", "Model", lambda r: text_key(r["model"])),
    Column("serial", "Serial number", lambda r: text_key(r["serial_number"])),
    Column("status", "Status", lambda r: status.STATUSES.index(r["status"])),
    Column("acquired", "Acquired", lambda r: r["acquired_on"]),
    Column("sold", "Sold", lambda r: r["sold_on"]),
    Column("price", "Price", lambda r: r["purchase_pence"]),
    Column("profit", "Profit", lambda r: r["profit_pence"]),
)
# The order the list has always had: the newest item first.
ITEM_DEFAULT = ("code", DESC)


def item_rows(db: sqlite3.Connection, status_filter: str | None = None) -> list[dict]:
    """Every item, with its profit worked out by the same function the item page uses.

    The rows come out in Item ID order, which is what breaks ties when they are sorted.
    """
    found = db.execute(
        "SELECT items.*,"
        " COALESCE((SELECT SUM(qty * unit_cost_pence) FROM parts_used p"
        "           WHERE p.item_id = items.id), 0) AS parts_pence"
        " FROM items WHERE (? IS NULL OR items.status = ?) ORDER BY items.item_ref",
        (status_filter, status_filter),
    ).fetchall()
    rows = []
    for row in found:
        result = profit.compute(
            row["purchase_pence"],
            row["fees_pence"],
            row["parts_pence"],
            row["status"],
            row["sale_pence"],
        )
        rows.append({**dict(row), "profit_pence": result["profit"]})
    return rows


def sorted_items(db, status_filter, column: Column, direction: str) -> list[dict]:
    return sorting.sort_rows(item_rows(db, status_filter), column, direction)


PAGE_SIZE = 50


def makes(db: sqlite3.Connection) -> list[str]:
    """The makes there are, for the filter's drop-down. Spellings that differ only in capitals,
    accents or spaces are one make, shown as the one that was used most (the first if tied)."""
    counts: dict[str, dict[str, int]] = {}
    for row in db.execute("SELECT make FROM items WHERE trim(make) <> '' ORDER BY id"):
        shown = row["make"].strip()
        counts.setdefault(text_key(shown), {}).setdefault(shown, 0)
        counts[text_key(shown)][shown] += 1
    chosen = [max(spellings, key=spellings.get) for spellings in counts.values()]
    return sorted(chosen, key=text_key)


def filter_items(
    rows: list[dict], make: str | None, date_from: str | None, date_to: str | None
) -> list[dict]:
    """Keep the items of one make (ignoring capitals and accents) and acquired from one date to
    another, both ends included. A filter that is not given keeps everything."""
    wanted = text_key(make) if make else None
    kept = []
    for row in rows:
        if wanted is not None and text_key(row["make"]) != wanted:
            continue
        if date_from and row["acquired_on"] < date_from:
            continue
        if date_to and row["acquired_on"] > date_to:
            continue
        kept.append(row)
    return kept


def paginate(rows: list, page: int, size: int = PAGE_SIZE) -> tuple[list, int, int]:
    """One page of rows. Returns (the rows, the page number actually shown, how many pages).

    A page past the end shows the last one, so a link kept from a longer list still works.
    There is always at least one page, even when there are no rows.
    """
    pages = max(1, -(-len(rows) // size))
    page = min(max(page, 1), pages)
    start = (page - 1) * size
    return rows[start : start + size], page, pages


# --- stock ----------------------------------------------------------------------------

STOCK_COLUMNS = (
    Column("code", "Code", lambda r: r["id"]),
    Column("part", "Part number", lambda r: text_key(r["part_number"])),
    Column("location", "Location", lambda r: text_key(r["location"])),
    Column("stock", "In stock", lambda r: r["quantity"]),
    Column("cost", "Average cost", lambda r: r["avg_cost_pence"]),
)
STOCK_DEFAULT = ("part", ASC)


def sorted_components(db, low_only: bool, column: Column, direction: str) -> list:
    rows = sorted(stock.list_components(db, low_only), key=lambda r: r["id"])
    return sorting.sort_rows(rows, column, direction)


# --- documents ------------------------------------------------------------------------

DOCUMENT_COLUMNS = (
    Column("title", "Title", lambda r: text_key(r["title"])),
    Column("size", "Size", lambda r: r["size_bytes"]),
    Column("added", "Added", lambda r: r["created_at"]),
)
DOCUMENT_DEFAULT = ("title", ASC)


def sorted_documents(db, tag: str | None, column: Column, direction: str) -> list:
    rows = sorted(documents.list_documents(db, tag), key=lambda r: r["id"])
    return sorting.sort_rows(rows, column, direction)

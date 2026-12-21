"""Rows and sortable columns for the item, stock and document lists."""

import sqlite3

from . import documents, profit, sorting, status, stock
from .sorting import ASC, DESC, Column, text_key


def _by_make(row):
    """Return the Make sort value (make, then model), or None if there is no make."""
    make = text_key(row["make"])
    return None if make is None else (make, text_key(row["model"]) or "")


# --- items ----------------------------------------------------------------------------

ITEM_COLUMNS = (
    Column("code", "Code", lambda row: row["id"]),
    Column("item_id", "Item ID", lambda row: row["item_ref"]),
    Column("make", "Make", _by_make),
    Column("model", "Model", lambda row: text_key(row["model"])),
    Column("serial", "Serial number", lambda row: text_key(row["serial_number"])),
    Column("status", "Status", lambda row: status.STATUSES.index(row["status"])),
    Column("acquired", "Acquired", lambda row: row["acquired_on"]),
    Column("sold", "Sold", lambda row: row["sold_on"]),
    Column("price", "Price", lambda row: row["purchase_pence"]),
    Column("profit", "Profit", lambda row: row["profit_pence"]),
)
# Newest item first.
ITEM_DEFAULT = ("code", DESC)


def item_rows(db: sqlite3.Connection, status_filter: str | None = None) -> list[dict]:
    """Return every item as a dict, with profit added. Rows are in Item ID order."""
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
    """Return item_rows sorted by `column` in `direction`."""
    return sorting.sort_rows(item_rows(db, status_filter), column, direction)


PAGE_SIZE = 50


def makes(db: sqlite3.Connection) -> list[str]:
    """Return the makes for the filter drop-down, sorted.
    Spellings differing only in case, accents or spaces count as one (most used is shown).
    """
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
    """Keep items of one make, acquired between two dates (both included).
    A filter that is not given keeps everything.
    """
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
    """Return one page as (rows, page shown, page count). Pages are clamped to 1..count."""
    # Negating twice rounds up.
    pages = max(1, -(-len(rows) // size))
    page = min(max(page, 1), pages)
    start = (page - 1) * size
    return rows[start : start + size], page, pages


# --- stock ----------------------------------------------------------------------------

STOCK_COLUMNS = (
    Column("code", "Code", lambda row: row["id"]),
    Column("part", "Part number", lambda row: text_key(row["part_number"])),
    Column("location", "Location", lambda row: text_key(row["location"])),
    Column("stock", "In stock", lambda row: row["quantity"]),
    Column("cost", "Average cost", lambda row: row["avg_cost_pence"]),
)
STOCK_DEFAULT = ("part", ASC)


def sorted_components(db, low_only: bool, column: Column, direction: str) -> list:
    """Return the stock rows sorted by `column`. Ties go by row code."""
    rows = sorted(stock.list_components(db, low_only), key=lambda row: row["id"])
    return sorting.sort_rows(rows, column, direction)


# --- documents ------------------------------------------------------------------------

DOCUMENT_COLUMNS = (
    Column("title", "Title", lambda row: text_key(row["title"])),
    Column("size", "Size", lambda row: row["size_bytes"]),
    Column("added", "Added", lambda row: row["created_at"]),
)
DOCUMENT_DEFAULT = ("title", ASC)


def sorted_documents(db, tag: str | None, column: Column, direction: str) -> list:
    """Return the document rows (optionally one tag) sorted by `column`. Ties go by row code."""
    rows = sorted(documents.list_documents(db, tag), key=lambda row: row["id"])
    return sorting.sort_rows(rows, column, direction)

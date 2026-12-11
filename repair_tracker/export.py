"""CSV exports of items, components and stock movements, for spreadsheets.

Money is written as plain numbers in pounds, such as 12.50, with no currency sign, so a
spreadsheet can add them up. Times are UTC, as stored.
"""

import csv
import io
import sqlite3

from . import items, profit, stock
from .money import pence_to_input

# A spreadsheet treats a cell that starts with one of these as a formula. A name such as
# =HYPERLINK(...) typed into a field could then run when the file is opened, so text fields
# that start with one get a leading apostrophe, which makes the spreadsheet show them as text.
_FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")


def safe_text(value) -> str:
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(_FORMULA_STARTS) else text


def _csv(header: list[str], rows) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(header)
    writer.writerows(rows)
    return out.getvalue()


def _money(pence: int | None) -> str:
    return "" if pence is None else pence_to_input(pence)


def items_csv(db: sqlite3.Connection) -> str:
    rows = db.execute(
        "SELECT items.*, users.username AS added_by,"
        " COALESCE((SELECT SUM(qty * unit_cost_pence) FROM parts_used p"
        "           WHERE p.item_id = items.id), 0) AS parts_pence"
        " FROM items JOIN users ON users.id = items.created_by ORDER BY items.id"
    ).fetchall()
    header = [
        "Item ID", "Code", "Make", "Model", "Serial number", "Status", "Fault", "Seal details",
        "Date acquired", "Purchase price", "Fees", "Parts cost", "Total cost", "Date sold",
        "Sale price", "Profit", "Added by", "Added at",
    ]  # fmt: skip
    body = []
    for row in rows:
        result = profit.compute(
            row["purchase_pence"],
            row["fees_pence"],
            row["parts_pence"],
            row["status"],
            row["sale_pence"],
        )
        body.append(
            [
                row["item_ref"],
                items.item_code(row["id"]),
                safe_text(row["make"]),
                safe_text(row["model"]),
                safe_text(row["serial_number"]),
                row["status"],
                safe_text(row["fault"]),
                safe_text(row["seal_details"]),
                row["acquired_on"],
                _money(row["purchase_pence"]),
                _money(row["fees_pence"]),
                _money(result["parts"]),
                _money(result["total_cost"]),
                row["sold_on"] or "",
                _money(row["sale_pence"]),
                _money(result["profit"]),
                safe_text(row["added_by"]),
                row["created_at"],
            ]
        )
    return _csv(header, body)


def components_csv(db: sqlite3.Connection) -> str:
    rows = db.execute("SELECT * FROM components ORDER BY part_number COLLATE NOCASE").fetchall()
    header = [
        "Code", "Part number", "Description", "Package", "Location", "In stock", "Reorder level",
        "Average cost", "Stock value",
    ]  # fmt: skip
    body = [
        [
            stock.component_code(row["id"]),
            safe_text(row["part_number"]),
            safe_text(row["description"]),
            safe_text(row["package"]),
            safe_text(row["location"]),
            row["quantity"],
            row["min_quantity"],
            _money(row["avg_cost_pence"]),
            _money(row["quantity"] * row["avg_cost_pence"]),
        ]
        for row in rows
    ]
    return _csv(header, body)


def movements_csv(db: sqlite3.Connection) -> str:
    rows = db.execute(
        "SELECT m.*, components.part_number, users.username, items.item_ref"
        " FROM stock_movements m"
        " JOIN components ON components.id = m.component_id"
        " JOIN users ON users.id = m.user_id"
        " LEFT JOIN items ON items.id = m.item_id"
        " ORDER BY m.id"
    ).fetchall()
    header = [
        "When (UTC)", "Code", "Part number", "Who", "What", "Change", "Cost of one", "Item ID",
        "Note",
    ]  # fmt: skip
    body = [
        [
            row["created_at"],
            stock.component_code(row["component_id"]),
            safe_text(row["part_number"]),
            safe_text(row["username"]),
            stock.REASON_LABELS[row["reason"]],
            row["change"],  # a number, so a minus sign is left alone
            _money(row["unit_cost_pence"]),
            row["item_ref"] or "",
            safe_text(row["note"]),
        ]
        for row in rows
    ]
    return _csv(header, body)

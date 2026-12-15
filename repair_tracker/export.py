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


# --- the Reports page downloads --------------------------------------------------------


def _average(days: float | None) -> str:
    return "" if days is None else f"{days:.1f}"


def report_money_csv(data: dict) -> str:
    header = [
        "Month", "Money in (sales)", "Purchases", "Fees", "Parts bought", "Money out",
        "Money in less money out",
    ]  # fmt: skip
    rows = [
        [
            m["key"], _money(m["sales"]), _money(m["purchases"]), _money(m["fees"]),
            _money(m["parts_bought"]), _money(m["money_out"]), _money(m["cash"]),
        ]
        for m in data["months"]
    ]  # fmt: skip
    t = data["totals"]
    rows.append(
        [
            "Total", _money(t["sales"]), _money(t["purchases"]), _money(t["fees"]),
            _money(t["parts_bought"]), _money(t["money_out"]), _money(t["cash"]),
        ]
    )  # fmt: skip
    return _csv(header, rows)


def report_profit_csv(data: dict) -> str:
    header = [
        "Month", "Items sold", "Sales", "Cost of items sold", "Items scrapped",
        "Loss from scrapped items", "Profit",
    ]  # fmt: skip
    rows = [
        [
            m["key"], m["sold"], _money(m["sales"]), _money(m["cost_of_sold"]), m["scrapped"],
            _money(m["scrapped_loss"]), _money(m["profit"]),
        ]
        for m in data["months"]
    ]  # fmt: skip
    t = data["totals"]
    rows.append(
        [
            "Total", t["sold"], _money(t["sales"]), _money(t["cost_of_sold"]), t["scrapped"],
            _money(t["scrapped_loss"]), _money(t["profit"]),
        ]
    )  # fmt: skip
    return _csv(header, rows)


def report_parts_by_month_csv(data: dict) -> str:
    header = ["Month", "Parts bought (stock received)", "Parts used on repairs"]
    rows = [[m["key"], _money(m["parts_bought"]), _money(m["parts_used"])] for m in data["months"]]
    t = data["totals"]
    rows.append(["Total", _money(t["parts_bought"]), _money(t["parts_used"])])
    return _csv(header, rows)


def report_parts_used_csv(data: dict) -> str:
    """Every part, most used first, and then the parts that were not used at all this year."""
    header = [
        "Part number", "Description", "Times used", "Quantity used", "Cost of parts used",
        "In stock now",
    ]  # fmt: skip
    rows = [
        [
            safe_text(p["part_number"]), safe_text(p["description"]), p["uses"], p["quantity"],
            _money(p["cost"]), p["in_stock"],
        ]
        for p in data["parts_ranking"]
    ]  # fmt: skip
    rows += [
        [safe_text(p["part_number"]), safe_text(p["description"]), 0, 0, _money(0), p["in_stock"]]
        for p in data["parts_unused"]
    ]
    return _csv(header, rows)


def report_repairs_csv(data: dict) -> str:
    header = [
        "Month", "Items acquired", "Items repaired", "Average days to repair", "Items sold",
        "Average days to sell", "Items scrapped",
    ]  # fmt: skip
    rows = [
        [
            m["key"], m["acquired"], m["repaired"], _average(m["days_to_repair"]), m["sold"],
            _average(m["days_to_sell"]), m["scrapped"],
        ]
        for m in data["months"]
    ]  # fmt: skip
    t = data["totals"]
    rows.append(
        [
            "Total", t["acquired"], t["repaired"], _average(t["days_to_repair"]), t["sold"],
            _average(t["days_to_sell"]), t["scrapped"],
        ]
    )  # fmt: skip
    return _csv(header, rows)


REPORT_DOWNLOADS = {
    "money": report_money_csv,
    "profit": report_profit_csv,
    "parts-by-month": report_parts_by_month_csv,
    "parts-used": report_parts_used_csv,
    "repairs": report_repairs_csv,
}

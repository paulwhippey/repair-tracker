"""CSV exports of items, components, stock movements and reports, for spreadsheets.

Money is in pounds with no currency sign (12.50). Times are UTC.
"""

import csv
import io
import sqlite3

from . import items, profit, stock
from .money import pence_to_input

# A cell starting with one of these is read as a formula. Text that does gets a leading
# apostrophe so it shows as plain text.
_FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")


def safe_text(value) -> str:
    """Return the value as text a spreadsheet will not run as a formula. None becomes empty."""
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(_FORMULA_STARTS) else text


def _csv(header: list[str], rows) -> str:
    """Build CSV text from a header and rows, with Windows line endings."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(header)
    writer.writerows(rows)
    return buffer.getvalue()


def _money(pence: int | None) -> str:
    """Turn pence into pounds for a spreadsheet, such as 12.50. None is blank."""
    return "" if pence is None else pence_to_input(pence)


def items_csv(db: sqlite3.Connection) -> str:
    """Return a CSV with one row per item, including its costs and profit."""
    rows = db.execute(
        # parts_pence is the cost of all parts used on the item, 0 if none.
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
        # Same sums as the item page.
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
    """Return a CSV with one row per component, including its stock value."""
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
    """Return a CSV of every stock movement, oldest first."""
    rows = db.execute(
        # LEFT JOIN items: a movement such as a stock correction has no item.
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


# Reports page downloads.


def _average(days: float | None) -> str:
    """Format an average in days to one decimal place. None is blank."""
    return "" if days is None else f"{days:.1f}"


def report_money_csv(data: dict) -> str:
    """Return the Reports money table as CSV. data is the report built for the page."""
    header = [
        "Month", "Money in (sales)", "Purchases", "Fees", "Parts bought", "Money out",
        "Money in less money out",
    ]  # fmt: skip
    rows = [
        [
            month["key"], _money(month["sales"]), _money(month["purchases"]), _money(month["fees"]),
            _money(month["parts_bought"]), _money(month["money_out"]), _money(month["cash"]),
        ]
        for month in data["months"]
    ]  # fmt: skip
    totals = data["totals"]
    rows.append(
        [
            "Total", _money(totals["sales"]), _money(totals["purchases"]), _money(totals["fees"]),
            _money(totals["parts_bought"]), _money(totals["money_out"]), _money(totals["cash"]),
        ]
    )  # fmt: skip
    return _csv(header, rows)


def report_profit_csv(data: dict) -> str:
    """Return the Reports profit table as CSV, one row per month plus a total."""
    header = [
        "Month", "Items sold", "Sales", "Cost of items sold", "Items scrapped",
        "Loss from scrapped items", "Profit",
    ]  # fmt: skip
    rows = [
        [
            month["key"], month["sold"], _money(month["sales"]),
            _money(month["cost_of_sold"]), month["scrapped"],
            _money(month["scrapped_loss"]), _money(month["profit"]),
        ]
        for month in data["months"]
    ]  # fmt: skip
    totals = data["totals"]
    rows.append(
        [
            "Total", totals["sold"], _money(totals["sales"]),
            _money(totals["cost_of_sold"]), totals["scrapped"],
            _money(totals["scrapped_loss"]), _money(totals["profit"]),
        ]
    )  # fmt: skip
    return _csv(header, rows)


def report_parts_by_month_csv(data: dict) -> str:
    """Return parts bought and used each month as CSV, plus a total."""
    header = ["Month", "Parts bought (stock received)", "Parts used on repairs"]
    rows = [
        [month["key"], _money(month["parts_bought"]), _money(month["parts_used"])]
        for month in data["months"]
    ]
    totals = data["totals"]
    rows.append(["Total", _money(totals["parts_bought"]), _money(totals["parts_used"])])
    return _csv(header, rows)


def report_parts_used_csv(data: dict) -> str:
    """Return parts as CSV, most used first, then parts not used this year."""
    header = [
        "Part number", "Description", "Times used", "Quantity used", "Cost of parts used",
        "In stock now",
    ]  # fmt: skip
    rows = [
        [
            safe_text(part["part_number"]), safe_text(part["description"]), part["uses"],
            part["quantity"],
            _money(part["cost"]), part["in_stock"],
        ]
        for part in data["parts_ranking"]
    ]  # fmt: skip
    rows += [
        [
            safe_text(part["part_number"]),
            safe_text(part["description"]),
            0,
            0,
            _money(0),
            part["in_stock"],
        ]
        for part in data["parts_unused"]
    ]
    return _csv(header, rows)


def report_repairs_csv(data: dict) -> str:
    """Return the Reports repair times as CSV, one row per month plus a total."""
    header = [
        "Month", "Items acquired", "Items repaired", "Average days to repair", "Items sold",
        "Average days to sell", "Items scrapped",
    ]  # fmt: skip
    rows = [
        [
            month["key"], month["acquired"], month["repaired"],
            _average(month["days_to_repair"]), month["sold"],
            _average(month["days_to_sell"]), month["scrapped"],
        ]
        for month in data["months"]
    ]  # fmt: skip
    totals = data["totals"]
    rows.append(
        [
            "Total", totals["acquired"], totals["repaired"],
            _average(totals["days_to_repair"]), totals["sold"],
            _average(totals["days_to_sell"]), totals["scrapped"],
        ]
    )  # fmt: skip
    return _csv(header, rows)


# Report name in the download URL, and the function that builds its CSV.
REPORT_DOWNLOADS = {
    "money": report_money_csv,
    "profit": report_profit_csv,
    "parts-by-month": report_parts_by_month_csv,
    "parts-used": report_parts_used_csv,
    "repairs": report_repairs_csv,
}

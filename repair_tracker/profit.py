"""Profit. It is worked out when needed and never stored, so it cannot drift out of step."""

import sqlite3

from . import stock


def compute(
    purchase_pence: int, fees_pence: int, parts_pence: int, status: str, sale_pence: int | None
) -> dict:
    """The one place profit is worked out, used by the item page and the CSV export."""
    total_cost = purchase_pence + fees_pence + parts_pence
    profit = None
    if status == "sold" and sale_pence is not None:
        profit = sale_pence - total_cost
    return {"parts": parts_pence, "total_cost": total_cost, "profit": profit}


def summary(db: sqlite3.Connection, item) -> dict:
    """Costs so far for an item and, once it is sold, its profit. All in pence."""
    return compute(
        item["purchase_pence"],
        item["fees_pence"],
        stock.parts_cost(db, item["id"]),
        item["status"],
        item["sale_pence"],
    )


def totals(db: sqlite3.Connection) -> dict:
    """Totals across every sold item."""
    row = db.execute(
        "SELECT COUNT(*) AS sold, COALESCE(SUM(sale_pence), 0) AS revenue,"
        " COALESCE(SUM(purchase_pence + fees_pence), 0) AS base_costs,"
        " COALESCE(SUM((SELECT COALESCE(SUM(p.qty * p.unit_cost_pence), 0)"
        "               FROM parts_used p WHERE p.item_id = items.id)), 0) AS parts_costs"
        " FROM items WHERE status = 'sold'"
    ).fetchone()
    cost = row["base_costs"] + row["parts_costs"]
    return {
        "sold": row["sold"],
        "revenue": row["revenue"],
        "cost": cost,
        "profit": row["revenue"] - cost,
    }

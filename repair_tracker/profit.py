"""Profit sums. Profit is worked out when needed, never stored. All money is in pence."""

import sqlite3

from . import stock


def compute(
    purchase_pence: int, fees_pence: int, parts_pence: int, status: str, sale_pence: int | None
) -> dict:
    """Work out costs and profit for one item. Profit is None until it is sold.
    Returns {"parts", "total_cost", "profit"}.
    """
    total_cost = purchase_pence + fees_pence + parts_pence
    profit = None
    if status == "sold" and sale_pence is not None:
        profit = sale_pence - total_cost
    return {"parts": parts_pence, "total_cost": total_cost, "profit": profit}


def summary(db: sqlite3.Connection, item) -> dict:
    """Return compute() for an item row, looking up its parts cost."""
    return compute(
        item["purchase_pence"],
        item["fees_pence"],
        stock.parts_cost(db, item["id"]),
        item["status"],
        item["sale_pence"],
    )


def scrapped_loss(purchase_pence: int, parts_pence: int) -> int:
    """Return the loss on a scrapped item: purchase plus parts (no selling fees)."""
    return purchase_pence + parts_pence


def totals(db: sqlite3.Connection) -> dict:
    """Return totals over sold and scrapped items.
    Scrapped items count as a loss, so profit is not overstated.
    """
    sold = db.execute(
        "SELECT COUNT(*) AS sold, COALESCE(SUM(sale_pence), 0) AS revenue,"
        " COALESCE(SUM(purchase_pence + fees_pence), 0) AS base_costs,"
        " COALESCE(SUM((SELECT COALESCE(SUM(p.qty * p.unit_cost_pence), 0)"
        "               FROM parts_used p WHERE p.item_id = items.id)), 0) AS parts_costs"
        " FROM items WHERE status = 'sold'"
    ).fetchone()
    scrapped = db.execute(
        "SELECT COUNT(*) AS scrapped, COALESCE(SUM(purchase_pence), 0) AS purchases,"
        " COALESCE(SUM((SELECT COALESCE(SUM(p.qty * p.unit_cost_pence), 0)"
        "               FROM parts_used p WHERE p.item_id = items.id)), 0) AS parts_costs"
        " FROM items WHERE status = 'scrapped'"
    ).fetchone()
    cost = sold["base_costs"] + sold["parts_costs"]
    loss = scrapped_loss(scrapped["purchases"], scrapped["parts_costs"])
    return {
        "sold": sold["sold"],
        "revenue": sold["revenue"],
        "cost": cost,
        "scrapped": scrapped["scrapped"],
        "scrapped_loss": loss,
        "profit": sold["revenue"] - cost - loss,
    }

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


def scrapped_loss(purchase_pence: int, parts_pence: int) -> int:
    """What a scrapped item cost: what was paid for it and the parts put into it.

    Fees are not counted, because fees are selling fees and a scrapped item was never sold.
    """
    return purchase_pence + parts_pence


def totals(db: sqlite3.Connection) -> dict:
    """Totals across every item that has finished.

    Sold items count their sale and their costs. Scrapped items count as a loss, so that profit
    does not look better than it is.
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

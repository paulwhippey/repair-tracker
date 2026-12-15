"""The numbers on the Reports page, worked out for one year.

Nothing here knows about the web. It takes the database, a year and a time zone and returns
plain data, so the figures can be tested against each other.

How each figure is counted, which was agreed before this was built:

- Money in is the sale price, in the month the item was sold.
- Money out is what was paid for an item in the month it was acquired, its fees in the month it
  was sold (fees are selling fees and have no date of their own), and parts in the month they
  were bought, which is when stock was received. Opening stock is not counted as bought, since
  it was entered to start the records and is not a purchase in that month.
- Profit uses the cost of parts when they were used, as the item page does. It is counted in the
  month an item was sold: the sale, less what was paid, its fees and the parts used on it.
- A scrapped item is a loss, in the month it was scrapped. It counts what was paid and the
  parts used, and not fees.
- Parts bought and parts used are shown side by side, and clearly named, because buying parts
  and using them are different months.

Money is whole pence. A time stored in UTC is turned into a UK date before its month is taken,
so something done just after midnight in summer lands in the right month. Dates that were typed
in (acquired on, sold on) are used as they are.
"""

import sqlite3
from datetime import date, tzinfo

from . import items, profit, stages, status, stock

MONTH_NAMES = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
MIN_YEAR, MAX_YEAR = 2000, 2100


def month_keys(year: int) -> list[str]:
    return [f"{year}-{month:02d}" for month in range(1, 13)]


def parse_year(text: str | None, default: int) -> int:
    """The year from a web address. Raises ValueError if it is not a sensible year."""
    if text is None or text == "":
        return default
    if not text.isdigit() or len(text) != 4 or not MIN_YEAR <= int(text) <= MAX_YEAR:
        raise ValueError("The year must be four digits, between 2000 and 2100.")
    return int(text)


def available_years(db: sqlite3.Connection, current: int) -> list[int]:
    """The years worth offering: from the earliest year with any data to this year."""
    rows = db.execute(
        "SELECT y FROM ("
        " SELECT substr(acquired_on, 1, 4) AS y FROM items"
        " UNION ALL SELECT substr(sold_on, 1, 4) FROM items WHERE sold_on IS NOT NULL"
        " UNION ALL SELECT substr(created_at, 1, 4) FROM stock_movements"
        " UNION ALL SELECT substr(created_at, 1, 4) FROM parts_used)"
    ).fetchall()
    found = [int(r["y"]) for r in rows if r["y"].isdigit() and MIN_YEAR <= int(r["y"]) <= MAX_YEAR]
    if not found:
        return [current]
    return list(range(min(found), max(max(found), current) + 1))


def _local_month(stamp: str, zone: tzinfo) -> str:
    day = stages.local_date(stamp, zone)
    return f"{day.year}-{day.month:02d}"


def _mean(values: list[int]) -> float | None:
    return round(sum(values) / len(values), 1) if values else None


def _days_between(start: str, end: date) -> int:
    """Whole days from a typed-in date to another. Never negative."""
    return max(0, (end - date.fromisoformat(start)).days)


def build(db: sqlite3.Connection, year: int, zone: tzinfo) -> dict:
    """Every report for one year."""
    keys = month_keys(year)

    def blank() -> dict:
        return dict.fromkeys(keys, 0)

    all_items = db.execute(
        "SELECT items.id, status, purchase_pence, fees_pence, sale_pence, acquired_on, sold_on,"
        " updated_at, (SELECT COALESCE(SUM(qty * unit_cost_pence), 0) FROM parts_used p"
        "              WHERE p.item_id = items.id) AS parts_pence"
        " FROM items ORDER BY items.id"
    ).fetchall()
    scrapped_at = {
        r["item_id"]: r["at"]
        for r in db.execute(
            "SELECT item_id, MAX(created_at) AS at FROM status_changes"
            " WHERE to_status = 'scrapped' GROUP BY item_id"
        )
    }
    repaired_at = {
        r["item_id"]: r["at"]
        for r in db.execute(
            "SELECT item_id, MIN(created_at) AS at FROM status_changes"
            " WHERE to_status = 'repaired' GROUP BY item_id"
        )
    }

    # ---- money in and out, and profit --------------------------------------------------
    sales, purchases, fees, bought = blank(), blank(), blank(), blank()
    sold_count, sold_cost = blank(), blank()
    scrapped_count, scrapped_loss = blank(), blank()
    acquired_count, repaired_count, repaired_days = blank(), blank(), {k: [] for k in keys}
    sold_days = {k: [] for k in keys}

    for item in all_items:
        acquired_month = item["acquired_on"][:7]
        if acquired_month in purchases:
            purchases[acquired_month] += item["purchase_pence"]
            acquired_count[acquired_month] += 1

        if item["status"] == "sold" and item["sold_on"]:
            month = item["sold_on"][:7]
            if month in sales:
                result = profit.compute(
                    item["purchase_pence"],
                    item["fees_pence"],
                    item["parts_pence"],
                    item["status"],
                    item["sale_pence"],
                )
                sales[month] += item["sale_pence"]
                fees[month] += item["fees_pence"]
                sold_cost[month] += result["total_cost"]
                sold_count[month] += 1
                sold_days[month].append(
                    _days_between(item["acquired_on"], date.fromisoformat(item["sold_on"]))
                )

        if item["status"] == "scrapped":
            stamp = scrapped_at.get(item["id"]) or item["updated_at"]
            month = _local_month(stamp, zone)
            if month in scrapped_loss:
                scrapped_loss[month] += profit.scrapped_loss(
                    item["purchase_pence"], item["parts_pence"]
                )
                scrapped_count[month] += 1

        if item["id"] in repaired_at:
            repaired_on = stages.local_date(repaired_at[item["id"]], zone)
            month = f"{repaired_on.year}-{repaired_on.month:02d}"
            if month in repaired_count:
                repaired_count[month] += 1
                repaired_days[month].append(_days_between(item["acquired_on"], repaired_on))

    for row in db.execute(
        "SELECT created_at, change, unit_cost_pence FROM stock_movements WHERE reason = 'received'"
    ):
        month = _local_month(row["created_at"], zone)
        if month in bought:
            bought[month] += row["change"] * (row["unit_cost_pence"] or 0)

    # ---- parts used --------------------------------------------------------------------
    used = blank()
    per_part: dict[int, dict] = {}
    for line in db.execute(
        "SELECT p.created_at, p.qty, p.unit_cost_pence, p.component_id,"
        " c.part_number, c.description, c.quantity AS in_stock"
        " FROM parts_used p JOIN components c ON c.id = p.component_id"
    ):
        month = _local_month(line["created_at"], zone)
        if month not in used:
            continue
        cost = line["qty"] * line["unit_cost_pence"]
        used[month] += cost
        entry = per_part.setdefault(
            line["component_id"],
            {
                "part_number": line["part_number"],
                "description": line["description"],
                "in_stock": line["in_stock"],
                "uses": 0,
                "quantity": 0,
                "cost": 0,
            },
        )
        entry["uses"] += 1
        entry["quantity"] += line["qty"]
        entry["cost"] += cost
    ranking = sorted(
        per_part.values(),
        key=lambda e: (-e["uses"], -e["quantity"], e["part_number"].casefold()),
    )
    unused = [
        {
            "part_number": c["part_number"],
            "description": c["description"],
            "in_stock": c["quantity"],
            "stock_value": c["quantity"] * c["avg_cost_pence"],
        }
        for c in db.execute(
            "SELECT id, part_number, description, quantity, avg_cost_pence FROM components"
            " ORDER BY part_number COLLATE NOCASE"
        )
        if c["id"] not in per_part
    ]

    # ---- put the months together -------------------------------------------------------
    months = []
    for index, key in enumerate(keys):
        out = purchases[key] + fees[key] + bought[key]
        months.append(
            {
                "key": key,
                "label": MONTH_NAMES[index],
                # money in and out
                "sales": sales[key],
                "purchases": purchases[key],
                "fees": fees[key],
                "parts_bought": bought[key],
                "money_out": out,
                "cash": sales[key] - out,
                # profit, counted in the month of the sale (or of the scrapping)
                "sold": sold_count[key],
                "cost_of_sold": sold_cost[key],
                "scrapped": scrapped_count[key],
                "scrapped_loss": scrapped_loss[key],
                "profit": sales[key] - sold_cost[key] - scrapped_loss[key],
                # parts
                "parts_used": used[key],
                # repairs
                "acquired": acquired_count[key],
                "repaired": repaired_count[key],
                "days_to_repair": _mean(repaired_days[key]),
                "days_to_sell": _mean(sold_days[key]),
            }
        )

    def total(name: str) -> int:
        return sum(m[name] for m in months)

    all_repair_days = [d for k in keys for d in repaired_days[k]]
    all_sold_days = [d for k in keys for d in sold_days[k]]
    return {
        "year": year,
        "months": months,
        "totals": {
            **{
                name: total(name)
                for name in (
                    "sales",
                    "purchases",
                    "fees",
                    "parts_bought",
                    "money_out",
                    "cash",
                    "sold",
                    "cost_of_sold",
                    "scrapped",
                    "scrapped_loss",
                    "profit",
                    "parts_used",
                    "acquired",
                    "repaired",
                )
            },  # fmt: skip
            "days_to_repair": _mean(all_repair_days),
            "days_to_sell": _mean(all_sold_days),
        },
        "parts_ranking": ranking,
        "parts_unused": unused,
    }


def overview(db: sqlite3.Connection) -> dict:
    """The figures that are not about a particular year: where items are now, and the totals."""
    return {
        "counts": items.count_by_status(db),
        "statuses": status.STATUSES,
        "totals": profit.totals(db),
        "low_stock": stock.low_stock_count(db),
    }

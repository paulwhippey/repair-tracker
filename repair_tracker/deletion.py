"""Deletes an item and its log, history, photo records and parts used. Command line only.
Run with `repair-tracker-admin delete-item`. Stock movements and the activity log are kept.
"""

import sqlite3

from . import activity, items, search, stock
from .db import write_transaction


def find_item(db: sqlite3.Connection, text: str):
    """Return the item row for an R- code or 12 digit Item ID. Raises ValueError if none."""
    found = search.find_by_code(db, text)
    if found is None:
        raise ValueError(f"'{text.strip()}' is not an item code. Use R-0007 or a 12 digit Item ID.")
    if found == search.UNKNOWN_CODE:
        raise ValueError(f"No item has the code '{text.strip()}'.")
    kind, record_id = found
    if kind != "item":
        raise ValueError("That is a component code. Only items can be deleted here.")
    return items.get_item(db, record_id)


def summary(db: sqlite3.Connection, item) -> dict:
    """Count what deleting the item would remove, as a dict of counts."""
    item_id = item["id"]

    def count(sql: str) -> int:
        # Run a query taking the item id and return its one number.
        return db.execute(sql, (item_id,)).fetchone()[0]

    return {
        "log_entries": count("SELECT COUNT(*) FROM notes WHERE item_id = ?"),
        "status_changes": count("SELECT COUNT(*) FROM status_changes WHERE item_id = ?"),
        "photos": count("SELECT COUNT(*) FROM photos WHERE item_id = ?"),
        "document_links": count("SELECT COUNT(*) FROM document_links WHERE item_id = ?"),
        "part_lines": count("SELECT COUNT(*) FROM parts_used WHERE item_id = ?"),
        "parts": count("SELECT COALESCE(SUM(qty), 0) FROM parts_used WHERE item_id = ?"),
    }


def delete_item(
    db: sqlite3.Connection, user_id: int, item_id: int, keep_stock: bool = False
) -> list[tuple]:
    """Delete the item and what hangs off it, all or nothing. Raises ValueError if not found.
    Parts go back into stock unless keep_stock is True. Returns the (sha256, ext) of photo
    files no other photo uses, for the caller to remove from disk.
    """
    with write_transaction(db):
        item = items.get_item(db, item_id)
        if item is None:
            raise ValueError("That item does not exist.")
        code = items.item_code(item_id)
        label = f"{code} ({item['item_ref']}) {item['make']} {item['model']}".strip()

        # Return parts first: the totals come from the parts_used rows deleted below.
        if not keep_stock:
            for line in db.execute(
                "SELECT component_id, SUM(qty) AS qty FROM parts_used"
                " WHERE item_id = ? GROUP BY component_id",
                (item_id,),
            ).fetchall():
                db.execute(
                    "UPDATE components SET quantity = quantity + ?,"
                    " updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = ?",
                    (line["qty"], line["component_id"]),
                )
                stock._movement(
                    db,
                    line["component_id"],
                    user_id,
                    line["qty"],
                    "returned",
                    note=f"Returned: {code} was deleted"[:200],
                )
        # Keep the movements as history, but unlink them from the item.
        db.execute("UPDATE stock_movements SET item_id = NULL WHERE item_id = ?", (item_id,))
        db.execute("DELETE FROM parts_used WHERE item_id = ?", (item_id,))

        # Read the photo files before their records go.
        photos = db.execute(
            "SELECT DISTINCT sha256, ext FROM photos WHERE item_id = ?", (item_id,)
        ).fetchall()
        db.execute("DELETE FROM document_links WHERE item_id = ?", (item_id,))
        db.execute("DELETE FROM photos WHERE item_id = ?", (item_id,))
        db.execute("DELETE FROM notes WHERE item_id = ?", (item_id,))
        db.execute("DELETE FROM status_changes WHERE item_id = ?", (item_id,))
        db.execute("DELETE FROM items WHERE id = ?", (item_id,))
        activity.record(db, user_id, "item_deleted", label)

        # Only files no other photo record uses can be removed.
        return [
            (row["sha256"], row["ext"])
            for row in photos
            if not db.execute(
                "SELECT 1 FROM photos WHERE sha256 = ? AND ext = ?", (row["sha256"], row["ext"])
            ).fetchone()
        ]

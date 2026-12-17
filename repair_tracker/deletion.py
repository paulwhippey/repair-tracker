"""Deleting an item and everything that hangs off it. For the command line only.

The web app never deletes an item, because the repair log and the money records are meant to
be permanent. This exists for the rare case of an item made by mistake, or a test item, and is
run by an administrator with `repair-tracker-admin delete-item`.

What happens to each thing that points at the item:

- The repair log, status history, photo records and document links are deleted.
- Parts used are deleted. By default the parts go back into stock, with a "returned" stock
  movement, so the stock figures still add up. With keep_stock=True the stock is left alone,
  for when the parts really were used up.
- The stock movements that mention the item are kept, because stock history is never removed,
  but they no longer point at the item.
- The activity log is kept, and one more line records the deletion, who did it and who the
  item was.
- A photo file is deleted from disk only if no other photo record uses it.
"""

import sqlite3

from . import activity, items, search, stock
from .db import write_transaction


def find_item(db: sqlite3.Connection, text: str):
    """The item row for an R- code or a 12 digit Item ID. Raises ValueError with a message."""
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
    """How many of each kind of thing would go with the item."""
    item_id = item["id"]

    def count(sql: str) -> int:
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
    """Delete the item and what hangs off it, all or nothing.

    user_id is who is deleting it. It goes on the activity log and on the stock movements that
    return the parts, since every stock movement must have a user.

    Returns the (sha256, ext) of photo files that no other photo uses, which the caller can
    now remove from disk. Raises ValueError if the item does not exist.
    """
    with write_transaction(db):
        item = items.get_item(db, item_id)
        if item is None:
            raise ValueError("That item does not exist.")
        code = items.item_code(item_id)
        label = f"{code} ({item['item_ref']}) {item['make']} {item['model']}".strip()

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
        # The movements stay as history, but must not point at a row that is going.
        db.execute("UPDATE stock_movements SET item_id = NULL WHERE item_id = ?", (item_id,))
        db.execute("DELETE FROM parts_used WHERE item_id = ?", (item_id,))

        photos = db.execute(
            "SELECT DISTINCT sha256, ext FROM photos WHERE item_id = ?", (item_id,)
        ).fetchall()
        db.execute("DELETE FROM document_links WHERE item_id = ?", (item_id,))
        db.execute("DELETE FROM photos WHERE item_id = ?", (item_id,))
        db.execute("DELETE FROM notes WHERE item_id = ?", (item_id,))
        db.execute("DELETE FROM status_changes WHERE item_id = ?", (item_id,))
        db.execute("DELETE FROM items WHERE id = ?", (item_id,))
        activity.record(db, user_id, "item_deleted", label)

        return [
            (row["sha256"], row["ext"])
            for row in photos
            if not db.execute(
                "SELECT 1 FROM photos WHERE sha256 = ? AND ext = ?", (row["sha256"], row["ext"])
            ).fetchone()
        ]

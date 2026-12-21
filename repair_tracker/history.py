"""Records and checks each item's status history (every move and when it happened)."""

import sqlite3

from . import status


def record(
    db: sqlite3.Connection,
    item_id: int,
    from_status: str | None,
    to_status: str,
    user_id: int | None,
) -> None:
    """Add a row to an item's status history. from_status is None for a new item.
    Does not commit: the caller's transaction saves it.
    """
    db.execute(
        "INSERT INTO status_changes (item_id, from_status, to_status, user_id) VALUES (?, ?, ?, ?)",
        (item_id, from_status, to_status, user_id),
    )


def list_changes(db: sqlite3.Connection, item_id: int) -> list[sqlite3.Row]:
    """Return the item's status moves, oldest first."""
    return db.execute(
        "SELECT status_changes.*, users.username FROM status_changes"
        " LEFT JOIN users ON users.id = status_changes.user_id"
        " WHERE item_id = ? ORDER BY status_changes.id",
        (item_id,),
    ).fetchall()


def check_consistency(db: sqlite3.Connection) -> list[str]:
    """Return a message for each history that does not add up. Empty means all agree."""
    problems = []
    for item in db.execute("SELECT id, item_ref, status FROM items ORDER BY id"):
        label = f"{item['item_ref']} (R-{item['id']:04d})"
        changes = list_changes(db, item["id"])
        if not changes:
            problems.append(f"{label}: has no history at all.")
            continue
        first = changes[0]
        if first["from_status"] is not None or first["to_status"] != "acquired":
            problems.append(f"{label}: the history does not start with the item being acquired.")
        for before, after in zip(changes, changes[1:], strict=False):
            if after["from_status"] != before["to_status"]:
                problems.append(
                    f"{label}: the history jumps from {status.LABELS[before['to_status']]} "
                    f"to {status.LABELS[after['from_status']]}, so a move is missing."
                )
            elif not status.can_move(after["from_status"], after["to_status"]):
                problems.append(
                    f"{label}: the history has {status.LABELS[after['from_status']]} to "
                    f"{status.LABELS[after['to_status']]}, which the flow does not allow."
                )
        if changes[-1]["to_status"] != item["status"]:
            problems.append(
                f"{label}: the history ends at {status.LABELS[changes[-1]['to_status']]} "
                f"but the item is {status.LABELS[item['status']]}."
            )
    return problems

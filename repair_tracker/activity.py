"""Writes the activity log: who did what, and when."""

import sqlite3


def record(db: sqlite3.Connection, user_id: int | None, action: str, target: str | None = None):
    """Add a line to the activity log. user_id is None if nobody was signed in.
    Does not commit: the caller's transaction saves it.
    """
    db.execute(
        "INSERT INTO activity (user_id, action, target) VALUES (?, ?, ?)",
        (user_id, action, target),
    )

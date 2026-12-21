"""The logo on the sign-in page.

There is at most one. It is processed by `images.make_logo` before it is stored, and kept in
the database so a backup holds it.
"""

import hashlib
import sqlite3

from . import activity, images
from .db import write_transaction


def get_logo(db: sqlite3.Connection):
    """The stored logo row (logo, width, height, sha256, updated_at), or None if there is none."""
    return db.execute(
        "SELECT logo, width, height, sha256, updated_at FROM branding WHERE id = 1"
    ).fetchone()


def set_logo(db: sqlite3.Connection, user_id: int, data: bytes) -> None:
    """Replace the logo with the uploaded picture. Raises images.LogoError, changing nothing."""
    png, width, height = images.make_logo(data)
    with write_transaction(db):
        db.execute(
            "INSERT INTO branding (id, logo, width, height, sha256, updated_by)"
            " VALUES (1, ?, ?, ?, ?, ?)"
            " ON CONFLICT (id) DO UPDATE SET logo = excluded.logo, width = excluded.width,"
            " height = excluded.height, sha256 = excluded.sha256,"
            " updated_by = excluded.updated_by,"
            " updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')",
            (png, width, height, hashlib.sha256(png).hexdigest(), user_id),
        )
        activity.record(db, user_id, "logo_set", f"{width}x{height}")


def remove_logo(db: sqlite3.Connection, user_id: int) -> bool:
    """Remove the logo. Returns False if there was none."""
    with write_transaction(db):
        removed = db.execute("DELETE FROM branding WHERE id = 1").rowcount == 1
        if removed:
            activity.record(db, user_id, "logo_removed")
    return removed


def get_favicon(db: sqlite3.Connection):
    """The stored favicon row (ico, png, sha256, updated_at), or None if there is none."""
    return db.execute("SELECT ico, png, sha256, updated_at FROM favicon WHERE id = 1").fetchone()


def favicon_hash(db: sqlite3.Connection) -> str | None:
    """Just the favicon's hash, which is all a page needs to link to it."""
    row = db.execute("SELECT sha256 FROM favicon WHERE id = 1").fetchone()
    return row["sha256"] if row else None


def set_favicon(db: sqlite3.Connection, user_id: int, data: bytes) -> None:
    """Replace the favicon with one made from the uploaded PNG. Raises images.LogoError,
    changing nothing."""
    ico, png = images.make_favicon(data)
    with write_transaction(db):
        db.execute(
            "INSERT INTO favicon (id, ico, png, sha256, updated_by) VALUES (1, ?, ?, ?, ?)"
            " ON CONFLICT (id) DO UPDATE SET ico = excluded.ico, png = excluded.png,"
            " sha256 = excluded.sha256, updated_by = excluded.updated_by,"
            " updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')",
            (ico, png, hashlib.sha256(ico + png).hexdigest(), user_id),
        )
        activity.record(db, user_id, "favicon_set")


def remove_favicon(db: sqlite3.Connection, user_id: int) -> bool:
    """Remove the favicon. Returns False if there was none."""
    with write_transaction(db):
        removed = db.execute("DELETE FROM favicon WHERE id = 1").rowcount == 1
        if removed:
            activity.record(db, user_id, "favicon_removed")
    return removed

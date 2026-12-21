"""Stores the sign-in page logo and the favicon in the database (one of each at most)."""

import hashlib
import sqlite3

from . import activity, images
from .db import write_transaction


def get_logo(db: sqlite3.Connection):
    """Return the logo row (logo, width, height, sha256, updated_at), or None if none."""
    return db.execute(
        "SELECT logo, width, height, sha256, updated_at FROM branding WHERE id = 1"
    ).fetchone()


def set_logo(db: sqlite3.Connection, user_id: int, data: bytes) -> None:
    """Replace the logo with the uploaded picture. Raises images.LogoError and changes nothing."""
    png, width, height = images.make_logo(data)
    # Only row id 1 exists, so the upsert replaces the old logo.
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
    """Delete the logo. Return False if there was none."""
    with write_transaction(db):
        removed = db.execute("DELETE FROM branding WHERE id = 1").rowcount == 1
        if removed:
            activity.record(db, user_id, "logo_removed")
    return removed


def get_favicon(db: sqlite3.Connection):
    """Return the favicon row (ico, png, sha256, updated_at), or None if none."""
    return db.execute("SELECT ico, png, sha256, updated_at FROM favicon WHERE id = 1").fetchone()


def favicon_hash(db: sqlite3.Connection) -> str | None:
    """Return the favicon hash, or None if there is no favicon."""
    row = db.execute("SELECT sha256 FROM favicon WHERE id = 1").fetchone()
    return row["sha256"] if row else None


def set_favicon(db: sqlite3.Connection, user_id: int, data: bytes) -> None:
    """Replace the favicon with one made from the uploaded PNG.
    Raises images.LogoError and changes nothing.
    """
    ico, png = images.make_favicon(data)
    # Only row id 1 exists. The hash covers both images, so browsers refetch on any change.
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
    """Delete the favicon. Return False if there was none."""
    with write_transaction(db):
        removed = db.execute("DELETE FROM favicon WHERE id = 1").rowcount == 1
        if removed:
            activity.record(db, user_id, "favicon_removed")
    return removed

"""Stores settings changed on the Config page, each a name and a text value."""

import sqlite3

from . import activity, printer, themes
from .db import write_transaction


def get(db: sqlite3.Connection, name: str, default: str | None = None) -> str | None:
    """Return a setting's value, or `default` if it was never set."""
    row = db.execute("SELECT value FROM settings WHERE name = ?", (name,)).fetchone()
    return row["value"] if row else default


def put(db: sqlite3.Connection, user_id: int, name: str, value: str) -> None:
    """Create or change a setting and log who did it."""
    with write_transaction(db):
        db.execute(
            "INSERT INTO settings (name, value, updated_by) VALUES (?, ?, ?)"
            " ON CONFLICT (name) DO UPDATE SET value = excluded.value,"
            " updated_by = excluded.updated_by,"
            " updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')",
            (name, value, user_id),
        )
        activity.record(db, user_id, "setting_changed", name)


def remove(db: sqlite3.Connection, user_id: int, name: str) -> bool:
    """Delete a setting. Return True if it existed."""
    with write_transaction(db):
        removed = db.execute("DELETE FROM settings WHERE name = ?", (name,)).rowcount == 1
        if removed:
            activity.record(db, user_id, "setting_removed", name)
    return removed


PRINTER_ADDRESS = "printer_address"
PRINTER_DENSITY = "printer_density"


def printer_config(db: sqlite3.Connection) -> tuple[str | None, int]:
    """Return the label printer's Bluetooth address (None if unset) and print darkness."""
    address = get(db, PRINTER_ADDRESS)
    try:
        density = printer.parse_density(get(db, PRINTER_DENSITY, str(printer.DEFAULT_DENSITY)))
    except ValueError:
        density = printer.DEFAULT_DENSITY
    return address, density


def theme(db: sqlite3.Connection) -> str:
    """Return the colour scheme name. An unknown stored value gives the default."""
    return themes.choose(get(db, themes.SETTING))

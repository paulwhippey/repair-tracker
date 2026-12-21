"""Settings that are changed from the Config page. Each is a name and a text value."""

import sqlite3

from . import activity, printer, themes
from .db import write_transaction


def get(db: sqlite3.Connection, name: str, default: str | None = None) -> str | None:
    row = db.execute("SELECT value FROM settings WHERE name = ?", (name,)).fetchone()
    return row["value"] if row else default


def put(db: sqlite3.Connection, user_id: int, name: str, value: str) -> None:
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
    with write_transaction(db):
        removed = db.execute("DELETE FROM settings WHERE name = ?", (name,)).rowcount == 1
        if removed:
            activity.record(db, user_id, "setting_removed", name)
    return removed


PRINTER_ADDRESS = "printer_address"
PRINTER_DENSITY = "printer_density"


def printer_config(db: sqlite3.Connection) -> tuple[str | None, int]:
    """The label printer's Bluetooth address (None if not set) and its print darkness."""
    address = get(db, PRINTER_ADDRESS)
    try:
        density = printer.parse_density(get(db, PRINTER_DENSITY, str(printer.DEFAULT_DENSITY)))
    except ValueError:
        density = printer.DEFAULT_DENSITY
    return address, density


def theme(db: sqlite3.Connection) -> str:
    """The name of the colour scheme in use. Anything stored that is not a scheme is ignored."""
    return themes.choose(get(db, themes.SETTING))

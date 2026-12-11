"""Items being repaired: creating, editing, moving through statuses, notes and photos.

These functions hold the rules. The web pages in views_items.py only read the form, call
these and show the result, which keeps the rules easy to test without a web request.
"""

import sqlite3
from datetime import date

from . import activity, status
from .money import format_pence, parse_pounds

MAX_NOTE_LENGTH = 5000


def item_code(item_id: int) -> str:
    return f"R-{item_id:04d}"


def log_entry(
    db: sqlite3.Connection,
    user_id: int,
    item_id: int,
    kind: str,
    body: str,
    document_id: int | None = None,
    page: int | None = None,
) -> None:
    """Add an automatic entry to an item's repair log."""
    db.execute(
        "INSERT INTO notes (item_id, user_id, kind, body, document_id, page)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (item_id, user_id, kind, body, document_id, page),
    )


def parse_date(text: str) -> str:
    """Check a date typed as YYYY-MM-DD. Returns it unchanged. Raises ValueError."""
    try:
        return date.fromisoformat(text.strip()).isoformat()
    except ValueError:
        raise ValueError("Enter a valid date.") from None


def _text(form, field: str, label: str, maximum: int, errors: dict, required: bool = False):
    value = form.get(field, "").strip()
    if required and not value:
        errors[field] = f"Enter {label}."
    elif len(value) > maximum:
        errors[field] = f"{label.capitalize()} must be {maximum} characters or fewer."
    return value


def validate_item_form(form, is_sold: bool = False) -> tuple[dict, dict]:
    """Check the item form. Returns (clean values, errors by field name)."""
    errors: dict[str, str] = {}
    values: dict = {
        "name": _text(form, "name", "a name", 120, errors, required=True),
        "make": _text(form, "make", "make", 80, errors),
        "model": _text(form, "model", "model", 80, errors),
        "serial_number": _text(form, "serial_number", "serial number", 80, errors),
        "fault": _text(form, "fault", "fault", 2000, errors),
        "seal_details": _text(form, "seal_details", "seal details", 2000, errors),
    }
    for field, key in (("purchase", "purchase_pence"), ("fees", "fees_pence")):
        try:
            values[key] = parse_pounds(form.get(field, "") or "0")
        except ValueError as error:
            errors[field] = str(error)
    try:
        values["acquired_on"] = parse_date(form.get("acquired_on", ""))
    except ValueError as error:
        errors["acquired_on"] = str(error)
    if is_sold:
        try:
            values["sale_pence"] = parse_pounds(form.get("sale", ""))
        except ValueError as error:
            errors["sale"] = str(error)
        try:
            values["sold_on"] = parse_date(form.get("sold_on", ""))
        except ValueError as error:
            errors["sold_on"] = str(error)
        if "acquired_on" in values and "sold_on" in values:
            if values["sold_on"] < values["acquired_on"]:
                errors["sold_on"] = "The sale date cannot be before the date acquired."
    return values, errors


def create_item(db: sqlite3.Connection, user_id: int, values: dict) -> int:
    cursor = db.execute(
        "INSERT INTO items (name, make, model, serial_number, fault, seal_details,"
        " purchase_pence, fees_pence, acquired_on, created_by)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            values["name"],
            values["make"],
            values["model"],
            values.get("serial_number", ""),
            values["fault"],
            values.get("seal_details", ""),
            values["purchase_pence"],
            values["fees_pence"],
            values["acquired_on"],
            user_id,
        ),
    )
    item_id = cursor.lastrowid
    activity.record(db, user_id, "item_created", item_code(item_id))
    db.commit()
    return item_id


def get_item(db: sqlite3.Connection, item_id: int):
    return db.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()


def list_items(db: sqlite3.Connection, status_filter: str | None = None):
    if status_filter is None:
        return db.execute("SELECT * FROM items ORDER BY id DESC").fetchall()
    return db.execute(
        "SELECT * FROM items WHERE status = ? ORDER BY id DESC", (status_filter,)
    ).fetchall()


def count_by_status(db: sqlite3.Connection) -> dict[str, int]:
    counts = dict.fromkeys(status.STATUSES, 0)
    for row in db.execute("SELECT status, COUNT(*) AS n FROM items GROUP BY status"):
        counts[row["status"]] = row["n"]
    return counts


# The fields an edit can change, so the activity log can say which ones were.
_EDITABLE_FIELDS = (
    "name",
    "make",
    "model",
    "serial_number",
    "fault",
    "seal_details",
    "purchase_pence",
    "fees_pence",
    "acquired_on",
    "sale_pence",
    "sold_on",
)


def update_item(db: sqlite3.Connection, user_id: int, item_id: int, values: dict) -> None:
    before = get_item(db, item_id)
    db.execute(
        "UPDATE items SET name = ?, make = ?, model = ?, serial_number = ?, fault = ?,"
        " seal_details = ?, purchase_pence = ?, fees_pence = ?, acquired_on = ?,"
        " sale_pence = COALESCE(?, sale_pence), sold_on = COALESCE(?, sold_on),"
        " updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = ?",
        (
            values["name"],
            values["make"],
            values["model"],
            values["serial_number"],
            values["fault"],
            values["seal_details"],
            values["purchase_pence"],
            values["fees_pence"],
            values["acquired_on"],
            values.get("sale_pence"),
            values.get("sold_on"),
            item_id,
        ),
    )
    changed = [
        field for field in _EDITABLE_FIELDS if field in values and values[field] != before[field]
    ]
    detail = ", ".join(changed) if changed else "no changes"
    activity.record(db, user_id, "item_updated", f"{item_code(item_id)}: {detail}")
    db.commit()


def change_status(
    db: sqlite3.Connection,
    user_id: int,
    item_id: int,
    new_status: str,
    expected_from: str,
    sale_pence: int | None = None,
    sold_on: str | None = None,
) -> None:
    """Move an item to a new status. Raises ValueError, changing nothing, if that is not allowed.

    expected_from is the status the person was looking at when they pressed the button. If
    someone else has changed the item since, the move is refused instead of being applied to
    a situation the person has not seen.
    """
    item = get_item(db, item_id)
    if item is None:
        raise ValueError("That item does not exist.")
    current = item["status"]
    if current != expected_from:
        raise ValueError("Someone else has changed this item. Check its new status and try again.")
    if new_status == current:
        raise ValueError(f"The item is already {status.LABELS[current]}.")
    if not status.can_move(current, new_status):
        raise ValueError(
            f"An item cannot move from {status.LABELS[current]} to "
            f"{status.LABELS.get(new_status, new_status)}."
        )
    if new_status == "sold":
        if sale_pence is None or sold_on is None:
            raise ValueError("Enter the sale price and date.")
        if sold_on < item["acquired_on"]:
            raise ValueError("The sale date cannot be before the date acquired.")

    # The WHERE clause repeats the status check, so two people pressing at the same moment
    # cannot both succeed. The second one finds no matching row.
    cursor = db.execute(
        "UPDATE items SET status = ?, sale_pence = ?, sold_on = ?,"
        " updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = ? AND status = ?",
        (new_status, sale_pence, sold_on, item_id, current),
    )
    if cursor.rowcount != 1:
        db.rollback()
        raise ValueError("Someone else has changed this item. Check its new status and try again.")

    text = f"Status changed from {status.LABELS[current]} to {status.LABELS[new_status]}."
    if new_status == "sold":
        text += f" Sold for {format_pence(sale_pence)} on {sold_on}."
    log_entry(db, user_id, item_id, "status", text)
    activity.record(
        db, user_id, "status_changed", f"{item_code(item_id)}: {current} -> {new_status}"
    )
    db.commit()


def add_note(db: sqlite3.Connection, user_id: int, item_id: int, body: str) -> None:
    body = body.strip()
    if not body:
        raise ValueError("Write something in the note.")
    if len(body) > MAX_NOTE_LENGTH:
        raise ValueError(f"A note must be {MAX_NOTE_LENGTH} characters or fewer.")
    db.execute(
        "INSERT INTO notes (item_id, user_id, kind, body) VALUES (?, ?, 'note', ?)",
        (item_id, user_id, body),
    )
    activity.record(db, user_id, "note_added", item_code(item_id))
    db.commit()


def list_notes(db: sqlite3.Connection, item_id: int):
    return db.execute(
        "SELECT notes.*, users.username, documents.title AS document_title FROM notes"
        " JOIN users ON users.id = notes.user_id"
        " LEFT JOIN documents ON documents.id = notes.document_id"
        " WHERE item_id = ? ORDER BY notes.id",
        (item_id,),
    ).fetchall()


def add_photo(
    db: sqlite3.Connection,
    user_id: int,
    item_id: int,
    sha256: str,
    ext: str,
    mime: str,
    size_bytes: int,
) -> None:
    db.execute(
        "INSERT INTO photos (item_id, user_id, sha256, ext, mime, size_bytes)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (item_id, user_id, sha256, ext, mime, size_bytes),
    )
    activity.record(db, user_id, "photo_added", item_code(item_id))
    db.commit()


def list_photos(db: sqlite3.Connection, item_id: int):
    return db.execute("SELECT * FROM photos WHERE item_id = ? ORDER BY id", (item_id,)).fetchall()

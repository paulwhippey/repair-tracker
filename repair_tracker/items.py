"""Items being repaired: creating, editing, moving through statuses, notes and photos.


The rules live here. views_items.py only reads the form, calls these and shows the result.
"""

import re
import sqlite3
from datetime import date, datetime

from . import activity, history, status
from .db import write_transaction
from .money import format_pence, parse_pounds

MAX_NOTE_LENGTH = 5000


def item_code(item_id: int) -> str:
    """Return the short code for an item, such as R-0042, from its database id."""
    return f"R-{item_id:04d}"


def parse_item_ref(text: str) -> str:
    """Check an Item ID, such as 202612110003. Raises ValueError if it is not valid."""
    text = text.strip()
    if not re.fullmatch(r"\d{12}", text):
        raise ValueError("The Item ID is 12 digits: the date as YYYYMMDD, then a 4 digit number.")
    try:
        datetime.strptime(text[:8], "%Y%m%d")
    except ValueError:
        raise ValueError(
            "The first 8 digits of the Item ID must be a real date (YYYYMMDD)."
        ) from None
    return text


def next_item_ref(db: sqlite3.Connection, day: str) -> str:
    """Return the next free Item ID for a YYYY-MM-DD date, such as 202612110004."""
    prefix = day.replace("-", "")
    # The number part is zero padded, so the highest Item ID for the day is also the highest text.
    last = db.execute(
        "SELECT MAX(item_ref) FROM items WHERE substr(item_ref, 1, 8) = ?", (prefix,)
    ).fetchone()[0]
    number = int(last[8:]) + 1 if last else 1
    if number > 9999:
        raise ValueError("That date already has 9999 items. Use a different date acquired.")
    return f"{prefix}{number:04d}"


def _check_ref_is_free(db: sqlite3.Connection, ref: str, own_id: int = 0) -> None:
    """Raise ValueError if another item has this Item ID. own_id is the item being edited."""
    clash = db.execute(
        "SELECT id FROM items WHERE item_ref = ? AND id <> ?", (ref, own_id)
    ).fetchone()
    if clash is not None:
        raise ValueError(f"The Item ID {ref} is already used by {item_code(clash['id'])}.")


def _name_for(values: dict, ref: str) -> str:
    """Return make and model as the item name (or the Item ID), cut to the 120 character limit."""
    return (" ".join(part for part in (values["make"], values["model"]) if part) or ref)[:120]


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
    """Read one trimmed text field, adding to errors if missing or too long. label: "the make"."""
    value = form.get(field, "").strip()
    if required and not value:
        errors[field] = f"Enter {label}."
    elif len(value) > maximum:
        errors[field] = f"{label.capitalize()} must be {maximum} characters or fewer."
    return value


def validate_item_form(form, is_sold: bool = False, creating: bool = True) -> tuple[dict, dict]:
    """Check the item form. Returns (clean values, errors by field name).

    When adding an item, a blank Item ID is allowed and means "use the next free one".
    """
    errors: dict[str, str] = {}
    values: dict = {
        "item_ref": None,
        "make": _text(form, "make", "the make", 80, errors, required=True),
        "model": _text(form, "model", "the model", 80, errors, required=True),
        "serial_number": _text(form, "serial_number", "the serial number", 80, errors),
        "fault": _text(form, "fault", "fault", 2000, errors),
        "seal_details": _text(form, "seal_details", "seal details", 2000, errors),
    }
    # Either there is a serial number, or the person says there is none.
    values["no_serial"] = 1 if form.get("no_serial") else 0
    if values["no_serial"] and values["serial_number"]:
        errors["serial_number"] = (
            "Clear the serial number, or untick 'This item has no serial number'."
        )
    elif not values["no_serial"] and not values["serial_number"] and "serial_number" not in errors:
        errors["serial_number"] = (
            "Enter the serial number, or tick 'This item has no serial number'."
        )
    ref_text = form.get("item_ref", "").strip()
    if ref_text:
        try:
            values["item_ref"] = parse_item_ref(ref_text)
        except ValueError as error:
            errors["item_ref"] = str(error)
    elif not creating:
        errors["item_ref"] = "Enter the Item ID."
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
    """Add an item. With no Item ID given, the next free one for its date acquired is used.

    Raises ValueError if the Item ID is already taken.
    """
    with write_transaction(db):
        # Holding the write lock stops two people getting the same Item ID.
        ref = values.get("item_ref") or next_item_ref(db, values["acquired_on"])
        _check_ref_is_free(db, ref)
        cursor = db.execute(
            "INSERT INTO items (name, make, model, serial_number, fault, seal_details,"
            " purchase_pence, fees_pence, acquired_on, created_by, item_ref, no_serial)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                _name_for(values, ref),
                values["make"],
                values["model"],
                values.get("serial_number", ""),
                values["fault"],
                values.get("seal_details", ""),
                values["purchase_pence"],
                values["fees_pence"],
                values["acquired_on"],
                user_id,
                ref,
                values.get("no_serial", 0),
            ),
        )
        item_id = cursor.lastrowid
        history.record(db, item_id, None, "acquired", user_id)
        activity.record(db, user_id, "item_created", f"{item_code(item_id)} ({ref})")
    return item_id


def get_item(db: sqlite3.Connection, item_id: int):
    """Return one item, or None if there is no such item."""
    return db.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()


def list_items(db: sqlite3.Connection, status_filter: str | None = None):
    """Return all items, newest first, or only those with the given status."""
    if status_filter is None:
        return db.execute("SELECT * FROM items ORDER BY id DESC").fetchall()
    return db.execute(
        "SELECT * FROM items WHERE status = ? ORDER BY id DESC", (status_filter,)
    ).fetchall()


def count_by_status(db: sqlite3.Connection) -> dict[str, int]:
    """Return the number of items in each status, 0 where there are none."""
    counts = dict.fromkeys(status.STATUSES, 0)
    for row in db.execute("SELECT status, COUNT(*) AS n FROM items GROUP BY status"):
        counts[row["status"]] = row["n"]
    return counts


# The fields an edit can change, so the activity log can say which ones were.
_EDITABLE_FIELDS = (
    "item_ref",
    "make",
    "model",
    "serial_number",
    "no_serial",
    "fault",
    "seal_details",
    "purchase_pence",
    "fees_pence",
    "acquired_on",
    "sale_pence",
    "sold_on",
)


def update_item(db: sqlite3.Connection, user_id: int, item_id: int, values: dict) -> None:
    """Save an edit. Raises ValueError if the new Item ID is already taken."""
    with write_transaction(db):
        before = get_item(db, item_id)
        # An edit that leaves the Item ID blank keeps the current one.
        values = {**values, "item_ref": values.get("item_ref") or before["item_ref"]}
        _check_ref_is_free(db, values["item_ref"], own_id=item_id)
        db.execute(
            "UPDATE items SET item_ref = ?, name = ?, make = ?, model = ?, serial_number = ?,"
            " no_serial = ?, fault = ?, seal_details = ?, purchase_pence = ?, fees_pence = ?,"
            " acquired_on = ?,"
            " sale_pence = COALESCE(?, sale_pence), sold_on = COALESCE(?, sold_on),"
            " updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = ?",
            (
                values["item_ref"],
                _name_for(values, values["item_ref"]),
                values["make"],
                values["model"],
                values["serial_number"],
                values.get("no_serial", before["no_serial"]),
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
        # Only fields whose value differs from the saved one are named in the activity log.
        changed = [
            field
            for field in _EDITABLE_FIELDS
            if field in values and values[field] != before[field]
        ]
        detail = ", ".join(changed) if changed else "no changes"
        activity.record(db, user_id, "item_updated", f"{item_code(item_id)}: {detail}")


def change_status(
    db: sqlite3.Connection,
    user_id: int,
    item_id: int,
    new_status: str,
    expected_from: str,
    sale_pence: int | None = None,
    sold_on: str | None = None,
) -> None:
    """Move an item to a new status. Raises ValueError, changing nothing, if not allowed.
    expected_from is the status the person saw. If it has changed since, the move is refused.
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
    # A sale needs a price (in pence) and a date, and the date cannot precede the purchase.
    if new_status == "sold":
        if sale_pence is None or sold_on is None:
            raise ValueError("Enter the sale price and date.")
        if sold_on < item["acquired_on"]:
            raise ValueError("The sale date cannot be before the date acquired.")

    # The WHERE repeats the status check, so only one of two simultaneous moves can succeed.
    cursor = db.execute(
        "UPDATE items SET status = ?, sale_pence = ?, sold_on = ?,"
        " updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = ? AND status = ?",
        (new_status, sale_pence, sold_on, item_id, current),
    )
    if cursor.rowcount != 1:
        # Undo the open transaction so the refused move leaves no trace.
        db.rollback()
        raise ValueError("Someone else has changed this item. Check its new status and try again.")

    text = f"Status changed from {status.LABELS[current]} to {status.LABELS[new_status]}."
    if new_status == "sold":
        text += f" Sold for {format_pence(sale_pence)} on {sold_on}."
    log_entry(db, user_id, item_id, "status", text)
    history.record(db, item_id, current, new_status, user_id)
    activity.record(
        db, user_id, "status_changed", f"{item_code(item_id)}: {current} -> {new_status}"
    )
    db.commit()


def add_note(db: sqlite3.Connection, user_id: int, item_id: int, body: str) -> None:
    """Add a note written by a person to an item. Raises ValueError if it is empty or too long."""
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
    """Return an item's repair log, oldest first, with authors and linked document titles."""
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
    """Record an uploaded photo against an item. The caller has already stored the file.
    sha256 and ext name the stored file.
    """
    db.execute(
        "INSERT INTO photos (item_id, user_id, sha256, ext, mime, size_bytes)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (item_id, user_id, sha256, ext, mime, size_bytes),
    )
    activity.record(db, user_id, "photo_added", item_code(item_id))
    db.commit()


def list_photos(db: sqlite3.Connection, item_id: int):
    """Return all photos of an item, oldest first."""
    return db.execute("SELECT * FROM photos WHERE item_id = ? ORDER BY id", (item_id,)).fetchall()

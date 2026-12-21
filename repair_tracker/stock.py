"""Component stock: what is held, every change to it, and the parts used on repairs.


Quantity held always equals the sum of the movements, and never goes below zero.
A part's cost is copied onto the repair when used, so later price changes leave profit alone.
"""

import re
import sqlite3

from . import activity, items
from .db import write_transaction
from .money import parse_pounds

MAX_QUANTITY = 1_000_000

REASON_LABELS = {
    "opening": "Opening stock",
    "received": "Received",
    "used": "Used on a repair",
    "returned": "Returned from a repair",
    "adjustment": "Stock check",
}

# Statuses where parts can still be changed. After a sale or scrap, profit is final.
PARTS_EDITABLE = {"acquired", "diagnosing", "waiting_for_parts", "repaired", "listed"}


def component_code(component_id: int) -> str:
    """Return the short code for a component, such as C-0007, from its database id."""
    return f"C-{component_id:04d}"


def parse_quantity(text: str, label: str = "quantity", minimum: int = 0) -> int:
    """Turn typed text into a whole number of parts. Raises ValueError if not valid.
    label is used in error messages.
    """
    cleaned = text.strip()
    if not re.fullmatch(r"\d{1,7}", cleaned):
        raise ValueError(f"Enter a whole number for the {label}.")
    number = int(cleaned)
    if number < minimum:
        raise ValueError(f"The {label} must be at least {minimum}.")
    if number > MAX_QUANTITY:
        raise ValueError(f"The {label} is too large.")
    return number


def weighted_average(old_qty: int, old_avg: int, add_qty: int, add_cost: int) -> int:
    """Return the average cost per part after adding stock, in pence, rounded half up.

    Holding 10 parts at 20p and adding 10 at 40p gives 20 parts averaging 30p.
    """
    total = old_qty + add_qty
    if total == 0:
        return 0
    numerator = old_qty * old_avg + add_qty * add_cost
    return (2 * numerator + total) // (2 * total)


def _text(form, field: str, label: str, maximum: int, errors: dict, required: bool = False):
    """Read one trimmed text field, adding to errors if missing or too long. label: "a location"."""
    value = form.get(field, "").strip()
    if required and not value:
        errors[field] = f"Enter {label}."
    elif len(value) > maximum:
        errors[field] = f"{label.capitalize()} must be {maximum} characters or fewer."
    return value


def validate_component_form(form, creating: bool) -> tuple[dict, dict]:
    """Check the component form. Returns (clean values, errors by field name).

    Opening quantity and unit cost are read only when creating. Later changes use
    receive, adjust and use_part.
    """
    errors: dict[str, str] = {}
    values: dict = {
        "part_number": _text(form, "part_number", "a part number", 60, errors, required=True),
        "description": _text(form, "description", "a description", 200, errors, required=True),
        "package": _text(form, "package", "a package", 40, errors, required=True),
        "location": _text(form, "location", "a location", 60, errors, required=True),
    }
    try:
        values["min_quantity"] = parse_quantity(
            form.get("min_quantity", "") or "0", "reorder level"
        )
    except ValueError as error:
        errors["min_quantity"] = str(error)
    if creating:
        try:
            values["quantity"] = parse_quantity(form.get("quantity", "") or "0")
        except ValueError as error:
            errors["quantity"] = str(error)
        try:
            values["unit_cost_pence"] = parse_pounds(form.get("unit_cost", "") or "0")
        except ValueError as error:
            errors["unit_cost"] = str(error)
    return values, errors


def _movement(db, component_id, user_id, change, reason, item_id=None, unit_cost=None, note=""):
    """Write one stock movement. change is positive for stock in, negative for stock out.
    unit_cost is in pence. Callers must update the quantity held themselves.
    """
    db.execute(
        "INSERT INTO stock_movements"
        " (component_id, user_id, item_id, change, reason, unit_cost_pence, note)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (component_id, user_id, item_id, change, reason, unit_cost, note),
    )


def get_component(db: sqlite3.Connection, component_id: int):
    """Return one component, or None if there is no such component."""
    return db.execute("SELECT * FROM components WHERE id = ?", (component_id,)).fetchone()


def list_components(db: sqlite3.Connection, low_only: bool = False):
    """Return all components by part number, or only those at or below reorder level."""
    if low_only:
        return db.execute(
            "SELECT * FROM components WHERE min_quantity > 0 AND quantity <= min_quantity"
            " ORDER BY part_number COLLATE NOCASE"
        ).fetchall()
    return db.execute("SELECT * FROM components ORDER BY part_number COLLATE NOCASE").fetchall()


def low_stock_count(db: sqlite3.Connection) -> int:
    """Count components at or below their reorder level. A level of 0 means no alert."""
    return db.execute(
        "SELECT COUNT(*) FROM components WHERE min_quantity > 0 AND quantity <= min_quantity"
    ).fetchone()[0]


def create_component(db: sqlite3.Connection, user_id: int, values: dict) -> int:
    """Add a component and return its id. Raises ValueError if the part number is taken.

    Any opening quantity is logged as an "opening" movement.
    """
    quantity = values["quantity"]
    with write_transaction(db):
        try:
            cursor = db.execute(
                "INSERT INTO components (part_number, description, package, location,"
                " min_quantity, quantity, avg_cost_pence, created_by)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    values["part_number"],
                    values["description"],
                    values["package"],
                    values["location"],
                    values["min_quantity"],
                    quantity,
                    values["unit_cost_pence"] if quantity else 0,
                    user_id,
                ),
            )
        except sqlite3.IntegrityError:
            raise ValueError("A component with that part number already exists.") from None
        component_id = cursor.lastrowid
        if quantity:
            _movement(
                db, component_id, user_id, quantity, "opening", unit_cost=values["unit_cost_pence"]
            )
        activity.record(db, user_id, "component_created", component_code(component_id))
    return component_id


def update_component(db: sqlite3.Connection, user_id: int, component_id: int, values: dict) -> None:
    """Save an edit to a component's details, not its quantity.
    Raises ValueError if the new part number is taken.
    """
    with write_transaction(db):
        try:
            db.execute(
                "UPDATE components SET part_number = ?, description = ?, package = ?,"
                " location = ?, min_quantity = ?,"
                " updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = ?",
                (
                    values["part_number"],
                    values["description"],
                    values["package"],
                    values["location"],
                    values["min_quantity"],
                    component_id,
                ),
            )
        except sqlite3.IntegrityError:
            raise ValueError("A component with that part number already exists.") from None
        activity.record(db, user_id, "component_updated", component_code(component_id))


def receive(
    db: sqlite3.Connection,
    user_id: int,
    component_id: int,
    quantity: int,
    unit_cost_pence: int,
    note: str = "",
) -> None:
    """Add bought or salvaged parts to stock and update the average cost.

    unit_cost_pence is per part. Raises ValueError, changing nothing, if the quantity or note
    is invalid or stock would exceed the maximum.
    """
    note = note.strip()
    if len(note) > 200:
        raise ValueError("The note must be 200 characters or fewer.")
    if quantity < 1:
        raise ValueError("Receive at least one part.")
    with write_transaction(db):
        component = get_component(db, component_id)
        if component is None:
            raise ValueError("That component does not exist.")
        if component["quantity"] + quantity > MAX_QUANTITY:
            raise ValueError("That would take the stock above the maximum.")
        average = weighted_average(
            component["quantity"], component["avg_cost_pence"], quantity, unit_cost_pence
        )
        db.execute(
            "UPDATE components SET quantity = quantity + ?, avg_cost_pence = ?,"
            " updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = ?",
            (quantity, average, component_id),
        )
        _movement(
            db, component_id, user_id, quantity, "received", unit_cost=unit_cost_pence, note=note
        )
        activity.record(
            db, user_id, "stock_received", f"{component_code(component_id)} x{quantity}"
        )


def adjust(
    db: sqlite3.Connection, user_id: int, component_id: int, counted: int, reason: str
) -> None:
    """Correct the stock to a counted figure. A reason is required.
    counted is the number of parts on the shelf.
    """
    reason = reason.strip()
    if not reason:
        raise ValueError("Give a reason for the stock check.")
    if len(reason) > 200:
        raise ValueError("The reason must be 200 characters or fewer.")
    with write_transaction(db):
        component = get_component(db, component_id)
        if component is None:
            raise ValueError("That component does not exist.")
        change = counted - component["quantity"]
        if change == 0:
            raise ValueError(f"The stock is already {counted}.")
        db.execute(
            "UPDATE components SET quantity = ?,"
            " updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = ?",
            (counted, component_id),
        )
        _movement(db, component_id, user_id, change, "adjustment", note=reason)
        activity.record(
            db, user_id, "stock_adjusted", f"{component_code(component_id)}: {change:+d}"
        )


def use_part(
    db: sqlite3.Connection, user_id: int, item_id: int, component_id: int, quantity: int
) -> None:
    """Use parts on a repair. Takes them from stock, records their cost and logs it.

    The cost is copied from the current average cost. Raises ValueError, changing nothing,
    if stock is short or parts are locked.
    """
    if quantity < 1:
        raise ValueError("Use at least one part.")
    with write_transaction(db):
        item = items.get_item(db, item_id)
        if item is None:
            raise ValueError("That item does not exist.")
        if item["status"] not in PARTS_EDITABLE:
            raise ValueError("Parts cannot be changed on a sold or scrapped item.")
        component = get_component(db, component_id)
        if component is None:
            raise ValueError("That component does not exist.")
        # One statement checks and takes the stock. If short, no row matches.
        cursor = db.execute(
            "UPDATE components SET quantity = quantity - ?,"
            " updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')"
            " WHERE id = ? AND quantity >= ?",
            (quantity, component_id, quantity),
        )
        if cursor.rowcount != 1:
            raise ValueError(
                f"Not enough stock. Only {component['quantity']} of "
                f"{component['part_number']} left."
            )
        # qty is the column for parts used. cost is a copy, in pence.
        db.execute(
            "INSERT INTO parts_used (item_id, component_id, user_id, qty, unit_cost_pence)"
            " VALUES (?, ?, ?, ?, ?)",
            (item_id, component_id, user_id, quantity, component["avg_cost_pence"]),
        )
        _movement(db, component_id, user_id, -quantity, "used", item_id=item_id)
        items.log_entry(
            db,
            user_id,
            item_id,
            "parts",
            f"Used {quantity} x {component['part_number']}"
            + (f" ({component['description']})" if component["description"] else "")
            + ".",
        )
        activity.record(
            db,
            user_id,
            "part_used",
            f"{items.item_code(item_id)}: {component_code(component_id)} x{quantity}",
        )


def remove_part_line(db: sqlite3.Connection, user_id: int, item_id: int, line_id: int) -> None:
    """Take a part back off a repair (a mistake fix). The parts go back into stock."""
    with write_transaction(db):
        line = db.execute(
            "SELECT parts_used.*, components.part_number FROM parts_used"
            " JOIN components ON components.id = parts_used.component_id"
            " WHERE parts_used.id = ? AND parts_used.item_id = ?",
            (line_id, item_id),
        ).fetchone()
        if line is None:
            raise ValueError("That part is not on this item.")
        item = items.get_item(db, item_id)
        # Profit is final once sold or scrapped, so parts are locked.
        if item["status"] not in PARTS_EDITABLE:
            raise ValueError("Parts cannot be changed on a sold or scrapped item.")
        db.execute("DELETE FROM parts_used WHERE id = ?", (line_id,))
        db.execute(
            "UPDATE components SET quantity = quantity + ?,"
            " updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = ?",
            (line["qty"], line["component_id"]),
        )
        _movement(db, line["component_id"], user_id, line["qty"], "returned", item_id=item_id)
        items.log_entry(
            db,
            user_id,
            item_id,
            "parts",
            f"Removed {line['qty']} x {line['part_number']} from this repair. Returned to stock.",
        )
        activity.record(
            db,
            user_id,
            "part_removed",
            f"{items.item_code(item_id)}: {component_code(line['component_id'])} x{line['qty']}",
        )


def list_movements(db: sqlite3.Connection, component_id: int):
    """Return a component's stock movements, newest first, with who made each."""
    return db.execute(
        "SELECT stock_movements.*, users.username FROM stock_movements"
        " JOIN users ON users.id = stock_movements.user_id"
        " WHERE component_id = ? ORDER BY stock_movements.id DESC",
        (component_id,),
    ).fetchall()


def list_parts_used(db: sqlite3.Connection, item_id: int):
    """Return the parts used on an item, oldest first, with part details and who added each."""
    return db.execute(
        "SELECT parts_used.*, components.part_number, components.description,"
        " users.username FROM parts_used"
        " JOIN components ON components.id = parts_used.component_id"
        " JOIN users ON users.id = parts_used.user_id"
        " WHERE item_id = ? ORDER BY parts_used.id",
        (item_id,),
    ).fetchall()


def parts_cost(db: sqlite3.Connection, item_id: int) -> int:
    """Return the cost in pence of an item's parts, using the cost recorded when used."""
    return db.execute(
        "SELECT COALESCE(SUM(qty * unit_cost_pence), 0) FROM parts_used WHERE item_id = ?",
        (item_id,),
    ).fetchone()[0]


def check_consistency(db: sqlite3.Connection) -> list[str]:
    """Return stock figures that do not add up. An empty list means all agree.
    Checks quantity against movements, and an item's movements against its parts.
    """
    problems = []
    for row in db.execute(
        "SELECT c.id, c.part_number, c.quantity, COALESCE(SUM(m.change), 0) AS total"
        " FROM components c LEFT JOIN stock_movements m ON m.component_id = c.id"
        " GROUP BY c.id HAVING c.quantity <> total"
    ):
        problems.append(
            f"{component_code(row['id'])} {row['part_number']}: quantity is {row['quantity']} "
            f"but its movements add up to {row['total']}."
        )
    for row in db.execute(
        "SELECT m.item_id, m.component_id, -SUM(m.change) AS moved,"
        " COALESCE((SELECT SUM(p.qty) FROM parts_used p"
        "           WHERE p.item_id = m.item_id AND p.component_id = m.component_id), 0)"
        "   AS recorded"
        " FROM stock_movements m WHERE m.item_id IS NOT NULL"
        " GROUP BY m.item_id, m.component_id HAVING moved <> recorded"
    ):
        problems.append(
            f"{items.item_code(row['item_id'])} / {component_code(row['component_id'])}: "
            f"stock movements say {row['moved']} used but the item lists {row['recorded']}."
        )
    return problems

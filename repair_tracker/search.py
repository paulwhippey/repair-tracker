"""Search across items, their repair logs, components and documents.

The search tables are SQLite FTS5 tables kept up to date by triggers (see migration 0007).
Typed text is cut into plain words, each quoted and matched as a word start, so it
cannot break the search syntax. "2026" finds 202612010001 and "sn-123" finds SN-12345.
"""

import re
import sqlite3

from markupsafe import Markup, escape

from . import items, stock

# R-123 (item) or C-123 (component).
_CODE = re.compile(r"^([RC])-(\d{1,9})$", re.IGNORECASE)
# A 12 digit Item ID.
_ITEM_REF = re.compile(r"^\d{12}$")
# Returned by find_by_code for a code that matches nothing.
UNKNOWN_CODE = "unknown"
# Longest search text, most words searched, and most results per kind.
MAX_QUERY_LENGTH = 100
MAX_TERMS = 8
LIMIT = 50

# Markers around matched words in a snippet. Typed text cannot contain them, so the text
# can be escaped before they become <mark> tags.
_START, _END = "\x02", "\x03"

# In the queries below, bm25() ranks best matches first. Its numbers weight each column, in
# creation order. An Item ID or serial number match counts for more than a note match.


def find_by_code(db: sqlite3.Connection, text: str):
    """Work out what a typed or scanned code stands for.
    Returns ("item", id) or ("component", id) if it exists, UNKNOWN_CODE if it looks like a
    code but matches nothing, or None for a normal search.
    """
    text = text.strip()
    match = _CODE.match(text)
    if match:
        # Group 1 is R or C, group 2 the record number.
        number = int(match.group(2))
        if match.group(1).upper() == "R":
            return ("item", number) if items.get_item(db, number) else UNKNOWN_CODE
        return ("component", number) if stock.get_component(db, number) else UNKNOWN_CODE
    if _ITEM_REF.match(text):
        row = db.execute("SELECT id FROM items WHERE item_ref = ?", (text,)).fetchone()
        return ("item", row["id"]) if row else UNKNOWN_CODE
    return None


def build_match(text: str) -> str | None:
    """Turn typed text into a safe search expression, or None if nothing is searchable."""
    # Letters and digits only. Anything else, such as quotes, counts as a gap.
    words = re.findall(r"[^\W_]+", text[:MAX_QUERY_LENGTH])[:MAX_TERMS]
    if not words:
        return None
    return " ".join(f'"{word}"*' for word in words)


def highlight(snippet: str) -> Markup:
    """Make a snippet safe to show, with matched words in <mark>.
    Only the fixed <mark> tags are markup. All other text is escaped.
    """
    # The split keeps the markers, so they alternate with the text.
    result = Markup("")
    for piece in re.split(f"([{_START}{_END}])", snippet):
        if piece == _START:
            result += Markup("<mark>")
        elif piece == _END:
            result += Markup("</mark>")
        else:
            result += escape(piece)
    return result


def search_items(db: sqlite3.Connection, match: str):
    """Find items, best match first, with a snippet. match is from build_match."""
    return db.execute(
        "SELECT items.*, snippet(items_fts, -1, char(2), char(3), '…', 12) AS snippet"
        " FROM items_fts JOIN items ON items.id = items_fts.rowid"
        " WHERE items_fts MATCH ?"
        " ORDER BY bm25(items_fts, 10.0, 3.0, 3.0, 10.0, 2.0, 2.0, 1.0) LIMIT ?",
        (match, LIMIT),
    ).fetchall()


def search_components(db: sqlite3.Connection, match: str):
    """Find components, best match first, with a snippet of the matching text."""
    return db.execute(
        "SELECT components.*, snippet(components_fts, -1, char(2), char(3), '…', 12) AS snippet"
        " FROM components_fts JOIN components ON components.id = components_fts.rowid"
        " WHERE components_fts MATCH ?"
        " ORDER BY bm25(components_fts, 10.0, 3.0, 2.0, 2.0) LIMIT ?",
        (match, LIMIT),
    ).fetchall()


def search_documents(db: sqlite3.Connection, match: str):
    """Find documents, best match first, with a snippet of the matching text."""
    return db.execute(
        "SELECT documents.*, snippet(documents_fts, -1, char(2), char(3), '…', 12) AS snippet"
        " FROM documents_fts JOIN documents ON documents.id = documents_fts.rowid"
        " WHERE documents_fts MATCH ?"
        " ORDER BY bm25(documents_fts, 10.0, 4.0) LIMIT ?",
        (match, LIMIT),
    ).fetchall()


def search_all(db: sqlite3.Connection, text: str) -> dict:
    """Search items, components and documents for what was typed.

    Returns a dict: "match" (None if nothing was searchable), and row lists under "items",
    "components" and "documents".
    """
    match = build_match(text)
    if match is None:
        return {"match": None, "items": [], "components": [], "documents": []}
    return {
        "match": match,
        "items": search_items(db, match),
        "components": search_components(db, match),
        "documents": search_documents(db, match),
    }


def rebuild_index(db: sqlite3.Connection) -> None:
    """Empty the search tables and refill them from the real tables.
    Use it if search is out of step, for example after editing a database by hand.
    """
    # One transaction, so a failure keeps the old contents.
    with db:
        db.execute("DELETE FROM items_fts")
        db.execute("DELETE FROM components_fts")
        db.execute("DELETE FROM documents_fts")
        # notes holds all of an item's notes joined together.
        db.execute(
            "INSERT INTO items_fts"
            " (rowid, item_ref, make, model, serial_number, fault, seal_details, notes)"
            " SELECT id, item_ref, make, model, serial_number, fault, seal_details,"
            "   COALESCE((SELECT group_concat(body, ' ') FROM notes"
            "             WHERE notes.item_id = items.id), '')"
            " FROM items"
        )
        db.execute(
            "INSERT INTO components_fts (rowid, part_number, description, package, location)"
            " SELECT id, part_number, description, package, location FROM components"
        )
        db.execute(
            "INSERT INTO documents_fts (rowid, title, tags)"
            " SELECT id, title, replace(tags, ',', ' ') FROM documents"  # tags as words
        )

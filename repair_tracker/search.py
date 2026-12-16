"""Search across items, their repair logs, components and documents.

The search tables are SQLite FTS5 tables kept up to date by triggers (see migration 0007).
What a person types is never passed to the search engine as it is, because its query
language has special words and symbols that would cause errors. It is cut into plain words,
and each word is quoted and matched as the start of a word, so "2026" finds 202612010001
and "sn-123" finds the serial number SN-12345.
"""

import re
import sqlite3

from markupsafe import Markup, escape

from . import items, stock

_CODE = re.compile(r"^([RC])-(\d{1,9})$", re.IGNORECASE)
_ITEM_REF = re.compile(r"^\d{12}$")
UNKNOWN_CODE = "unknown"
MAX_QUERY_LENGTH = 100
MAX_TERMS = 8
LIMIT = 50

# Markers placed around matched words inside a snippet. They are control characters that
# cannot appear in what people type, so the text can be made safe before they are swapped
# for <mark> tags.
_START, _END = "\x02", "\x03"

# In the queries below, bm25() ranks the best matches first. Its numbers say how much a match
# in each column counts for, in the order the columns were created. A match in the Item ID or
# serial number counts for more than one in the notes.


def find_by_code(db: sqlite3.Connection, text: str):
    """What a typed or scanned code stands for.

    Returns ("item", id) or ("component", id) for a code that exists, UNKNOWN_CODE for something
    that is shaped like a code but matches nothing, and None for anything else, which is a
    normal search. The codes are a 12 digit Item ID, R- and digits, and C- and digits. The USB
    scanner types a code and presses Enter, so this is what runs when a label is scanned.
    """
    text = text.strip()
    match = _CODE.match(text)
    if match:
        number = int(match.group(2))
        if match.group(1).upper() == "R":
            return ("item", number) if items.get_item(db, number) else UNKNOWN_CODE
        return ("component", number) if stock.get_component(db, number) else UNKNOWN_CODE
    if _ITEM_REF.match(text):
        row = db.execute("SELECT id FROM items WHERE item_ref = ?", (text,)).fetchone()
        return ("item", row["id"]) if row else UNKNOWN_CODE
    return None


def build_match(text: str) -> str | None:
    """Turn what was typed into a safe search expression, or None if there is nothing to search."""
    # Letters and digits only. Everything else, including quotes and the words AND and OR
    # when used as operators, is treated as a gap between words.
    words = re.findall(r"[^\W_]+", text[:MAX_QUERY_LENGTH])[:MAX_TERMS]
    if not words:
        return None
    return " ".join(f'"{word}"*' for word in words)


def highlight(snippet: str) -> Markup:
    """Make a snippet safe to show, with the matched words wrapped in <mark>.

    The text between the markers is escaped piece by piece, and only the fixed <mark> and
    </mark> tags are added as markup, so nothing a person typed can become a tag.
    """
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
    return db.execute(
        "SELECT items.*, snippet(items_fts, -1, char(2), char(3), '…', 12) AS snippet"
        " FROM items_fts JOIN items ON items.id = items_fts.rowid"
        " WHERE items_fts MATCH ?"
        " ORDER BY bm25(items_fts, 10.0, 3.0, 3.0, 10.0, 2.0, 2.0, 1.0) LIMIT ?",
        (match, LIMIT),
    ).fetchall()


def search_components(db: sqlite3.Connection, match: str):
    return db.execute(
        "SELECT components.*, snippet(components_fts, -1, char(2), char(3), '…', 12) AS snippet"
        " FROM components_fts JOIN components ON components.id = components_fts.rowid"
        " WHERE components_fts MATCH ?"
        " ORDER BY bm25(components_fts, 10.0, 3.0, 2.0, 2.0) LIMIT ?",
        (match, LIMIT),
    ).fetchall()


def search_documents(db: sqlite3.Connection, match: str):
    return db.execute(
        "SELECT documents.*, snippet(documents_fts, -1, char(2), char(3), '…', 12) AS snippet"
        " FROM documents_fts JOIN documents ON documents.id = documents_fts.rowid"
        " WHERE documents_fts MATCH ?"
        " ORDER BY bm25(documents_fts, 10.0, 4.0) LIMIT ?",
        (match, LIMIT),
    ).fetchall()


def search_all(db: sqlite3.Connection, text: str) -> dict:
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
    """Throw away the search tables' contents and fill them again from the real tables.

    Use this if the search ever seems out of step, for example after restoring a database
    that was edited by hand.
    """
    with db:
        db.execute("DELETE FROM items_fts")
        db.execute("DELETE FROM components_fts")
        db.execute("DELETE FROM documents_fts")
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
            " SELECT id, title, replace(tags, ',', ' ') FROM documents"
        )

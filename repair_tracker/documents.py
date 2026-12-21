"""The PDF library (schematics, datasheets) and links from items and components to it."""

import re
import sqlite3

from . import activity, items, stock
from .db import write_transaction

# Largest PDF accepted (50 MB, as the upload form says).
MAX_PDF_BYTES = 50 * 1024 * 1024
# Most tags one document may have.
# Most tags one document may have.
MAX_TAGS = 15
# A tag: lower case, starts with a letter or digit, at most 30 characters.
_TAG = re.compile(r"^[a-z0-9][a-z0-9 ._+/-]{0,29}$")


class DuplicateDocument(Exception):
    """Raised when the file is already in the library. existing_id is that document."""

    def __init__(self, existing_id: int):
        """Keep the id of the existing document."""
        super().__init__(f"Already in the library as document {existing_id}.")
        self.existing_id = existing_id


def is_pdf(data: bytes) -> bool:
    """Say whether the data starts with the PDF signature. Nothing else is checked."""
    return data.startswith(b"%PDF-")


def slug(title: str) -> str:
    """Make a safe download file name from the title, without the .pdf ending."""
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60] or "document"


def normalise_tag(text: str) -> str:
    """Tidy one tag to lower case with single spaces. Raises ValueError if not allowed."""
    tag = re.sub(r"\s+", " ", text.strip().lower())
    if not _TAG.match(tag):
        raise ValueError(
            f"'{text.strip()[:30]}' is not a valid tag. Use letters, numbers, spaces and "
            "the characters . _ + / - and keep it under 30 characters."
        )
    return tag


def normalise_tags(text: str) -> str:
    """Turn 'Schematic, Marantz,schematic' into 'schematic,marantz'. Raises ValueError.

    Tags are stored comma separated with no spaces; list_documents relies on that.
    """
    tags: list[str] = []
    for part in text.split(","):
        if not part.strip():
            continue
        tag = normalise_tag(part)
        if tag not in tags:
            tags.append(tag)
    if len(tags) > MAX_TAGS:
        raise ValueError(f"Use {MAX_TAGS} tags or fewer.")
    return ",".join(tags)


def validate_form(form) -> tuple[dict, dict]:
    """Check the title and tags from the upload or edit form.

    Returns (values, errors): the cleaned title and tags, and a message for each bad field.
    """
    errors: dict[str, str] = {}
    title = form.get("title", "").strip()
    if not title:
        errors["title"] = "Enter a title."
    elif len(title) > 120:  # longest title that fits the list
        errors["title"] = "The title must be 120 characters or fewer."
    tags = ""
    try:
        tags = normalise_tags(form.get("tags", ""))
    except ValueError as error:
        errors["tags"] = str(error)
    return {"title": title, "tags": tags}, errors


def find_by_sha(db: sqlite3.Connection, sha256: str):
    """Return the document with this file hash (SHA-256), or None."""
    return db.execute("SELECT * FROM documents WHERE sha256 = ?", (sha256,)).fetchone()


def create_document(
    db: sqlite3.Connection, user_id: int, values: dict, sha256: str, size_bytes: int
) -> int:
    """Add a document to the library and return its new id.

    values holds the cleaned title and tags. Raises DuplicateDocument if the file is already in.
    """
    # One transaction, so two uploads of the same file cannot both pass the check.
    with write_transaction(db):
        existing = find_by_sha(db, sha256)
        if existing is not None:
            raise DuplicateDocument(existing["id"])
        cursor = db.execute(
            "INSERT INTO documents (title, tags, sha256, size_bytes, uploaded_by)"
            " VALUES (?, ?, ?, ?, ?)",
            (values["title"], values["tags"], sha256, size_bytes, user_id),
        )
        activity.record(db, user_id, "document_added", f"D-{cursor.lastrowid}")
    return cursor.lastrowid


def get_document(db: sqlite3.Connection, document_id: int):
    """Return one document with the uploader's username, or None."""
    return db.execute(
        "SELECT documents.*, users.username FROM documents"
        " JOIN users ON users.id = documents.uploaded_by WHERE documents.id = ?",
        (document_id,),
    ).fetchone()


def list_documents(db: sqlite3.Connection, tag: str | None = None):
    """List documents by title with link counts, optionally only those with this tag."""
    # Matches the tag between commas, so 'cap' does not match 'capacitor'.
    if tag is None:
        return db.execute(
            "SELECT documents.*, users.username,"
            " (SELECT COUNT(*) FROM document_links l WHERE l.document_id = documents.id)"
            "   AS link_count"
            " FROM documents JOIN users ON users.id = documents.uploaded_by"
            " ORDER BY title COLLATE NOCASE"
        ).fetchall()
    return db.execute(
        "SELECT documents.*, users.username,"
        " (SELECT COUNT(*) FROM document_links l WHERE l.document_id = documents.id)"
        "   AS link_count"
        " FROM documents JOIN users ON users.id = documents.uploaded_by"
        " WHERE instr(',' || tags || ',', ',' || ? || ',') > 0"
        " ORDER BY title COLLATE NOCASE",
        (tag,),
    ).fetchall()


def update_document(db: sqlite3.Connection, user_id: int, document_id: int, values: dict) -> None:
    """Change a document's title and tags, and log who did it."""
    with write_transaction(db):
        db.execute(
            "UPDATE documents SET title = ?, tags = ?,"
            " updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = ?",
            (values["title"], values["tags"], document_id),
        )
        activity.record(db, user_id, "document_updated", f"D-{document_id}")


def _links(
    db: sqlite3.Connection,
    item_id: int | None = None,
    component_id: int | None = None,
    document_id: int | None = None,
):
    """Return the links for one item, component or document. Pass exactly one.

    A None argument switches off its part of the WHERE clause.
    """
    return db.execute(
        "SELECT document_links.*, documents.title, users.username,"
        " items.item_ref AS item_ref, components.part_number"
        " FROM document_links"
        " JOIN documents ON documents.id = document_links.document_id"
        " JOIN users ON users.id = document_links.user_id"
        " LEFT JOIN items ON items.id = document_links.item_id"
        " LEFT JOIN components ON components.id = document_links.component_id"
        " WHERE (:item_id IS NOT NULL AND document_links.item_id = :item_id)"
        "    OR (:component_id IS NOT NULL AND document_links.component_id = :component_id)"
        "    OR (:document_id IS NOT NULL AND document_links.document_id = :document_id)"
        " ORDER BY document_links.id",
        {"item_id": item_id, "component_id": component_id, "document_id": document_id},
    ).fetchall()


def links_for_item(db: sqlite3.Connection, item_id: int):
    """Return the document links on one item."""
    return _links(db, item_id=item_id)


def links_for_component(db: sqlite3.Connection, component_id: int):
    """Return the document links on one component."""
    return _links(db, component_id=component_id)


def links_for_document(db: sqlite3.Connection, document_id: int):
    """Return every item and component one document is linked to."""
    return _links(db, document_id=document_id)


def parse_page(text: str) -> int | None:
    """Read the page number from a link form. Returns None if blank.

    Raises ValueError if it is not a whole number from 1 to 10000.
    """
    text = text.strip()
    if not text:
        return None
    if not re.fullmatch(r"\d{1,5}", text) or not 1 <= int(text) <= 10000:
        raise ValueError("The page must be a whole number from 1 to 10000.")
    return int(text)


def _describe(title: str, page: int | None) -> str:
    """Name a document for the repair log, with its page if any."""
    return f"{title}, page {page}" if page else title


def add_link(
    db: sqlite3.Connection,
    user_id: int,
    document_id: int,
    *,
    item_id: int | None = None,
    component_id: int | None = None,
    page: int | None = None,
    note: str = "",
) -> None:
    """Link a library document to an item or a component.

    Give exactly one of item_id and component_id. Raises ValueError (message safe to show)
    if the input is invalid or the link exists. Item links are also added to the repair log.
    """
    if (item_id is None) == (component_id is None):
        raise ValueError("Link a document to an item or a component, not both.")
    note = note.strip()
    # These limits match the form fields.
    if len(note) > 100:
        raise ValueError("The note must be 100 characters or fewer.")
    if page is not None and not 1 <= page <= 10000:
        raise ValueError("The page must be a whole number from 1 to 10000.")
    # Check inside the transaction, in case something was deleted a moment ago.
    with write_transaction(db):
        document = get_document(db, document_id)
        if document is None:
            raise ValueError("That document does not exist.")
        if item_id is not None and items.get_item(db, item_id) is None:
            raise ValueError("That item does not exist.")
        if component_id is not None and stock.get_component(db, component_id) is None:
            raise ValueError("That component does not exist.")
        # A unique index rejects the same document at the same page twice.
        try:
            db.execute(
                "INSERT INTO document_links"
                " (document_id, item_id, component_id, page, note, user_id)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (document_id, item_id, component_id, page, note, user_id),
            )
        except sqlite3.IntegrityError:
            raise ValueError("That document is already linked there at that page.") from None
        # Only items have a repair log.
        if item_id is not None:
            text = f"Linked document: {_describe(document['title'], page)}"
            if note:
                text += f" - {note}"
            items.log_entry(db, user_id, item_id, "document", text, document_id, page)
            target = items.item_code(item_id)
        else:
            target = stock.component_code(component_id)
        activity.record(db, user_id, "document_linked", f"D-{document_id} -> {target}")


def remove_link(db: sqlite3.Connection, user_id: int, link_id: int) -> sqlite3.Row:
    """Remove a document link and return it, so the caller knows where it was.

    Raises ValueError if the link does not exist.
    """
    with write_transaction(db):
        # Read inside the transaction, so the link cannot vanish before the delete.
        link = db.execute(
            "SELECT document_links.*, documents.title FROM document_links"
            " JOIN documents ON documents.id = document_links.document_id"
            " WHERE document_links.id = ?",
            (link_id,),
        ).fetchone()
        if link is None:
            raise ValueError("That link does not exist.")
        db.execute("DELETE FROM document_links WHERE id = ?", (link_id,))
        if link["item_id"] is not None:
            items.log_entry(
                db,
                user_id,
                link["item_id"],
                "document",
                f"Removed link to document: {_describe(link['title'], link['page'])}",
                link["document_id"],
                link["page"],
            )
            target = items.item_code(link["item_id"])
        else:
            target = stock.component_code(link["component_id"])
        activity.record(db, user_id, "document_unlinked", f"D-{link['document_id']} -> {target}")
    return link

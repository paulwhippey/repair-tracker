"""The PDF library: schematics and datasheets, and links to them from items and components."""

import re
import sqlite3

from . import activity, items, stock
from .db import write_transaction

MAX_PDF_BYTES = 50 * 1024 * 1024
MAX_TAGS = 15
_TAG = re.compile(r"^[a-z0-9][a-z0-9 ._+/-]{0,29}$")


class DuplicateDocument(Exception):
    """The same file is already in the library. existing_id says which entry."""

    def __init__(self, existing_id: int):
        super().__init__(f"Already in the library as document {existing_id}.")
        self.existing_id = existing_id


def is_pdf(data: bytes) -> bool:
    return data.startswith(b"%PDF-")


def slug(title: str) -> str:
    """A safe file name for downloads, made from the title."""
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60] or "document"


def normalise_tag(text: str) -> str:
    tag = re.sub(r"\s+", " ", text.strip().lower())
    if not _TAG.match(tag):
        raise ValueError(
            f"'{text.strip()[:30]}' is not a valid tag. Use letters, numbers, spaces and "
            "the characters . _ + / - and keep it under 30 characters."
        )
    return tag


def normalise_tags(text: str) -> str:
    """Turn 'Schematic, Marantz,schematic' into 'schematic,marantz'. Raises ValueError."""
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
    errors: dict[str, str] = {}
    title = form.get("title", "").strip()
    if not title:
        errors["title"] = "Enter a title."
    elif len(title) > 120:
        errors["title"] = "The title must be 120 characters or fewer."
    tags = ""
    try:
        tags = normalise_tags(form.get("tags", ""))
    except ValueError as error:
        errors["tags"] = str(error)
    return {"title": title, "tags": tags}, errors


def find_by_sha(db: sqlite3.Connection, sha256: str):
    return db.execute("SELECT * FROM documents WHERE sha256 = ?", (sha256,)).fetchone()


def create_document(
    db: sqlite3.Connection, user_id: int, values: dict, sha256: str, size_bytes: int
) -> int:
    """Add a document to the library. Raises DuplicateDocument if the file is already there."""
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
    return db.execute(
        "SELECT documents.*, users.username FROM documents"
        " JOIN users ON users.id = documents.uploaded_by WHERE documents.id = ?",
        (document_id,),
    ).fetchone()


def list_documents(db: sqlite3.Connection, tag: str | None = None):
    # instr looks for the tag between commas, so 'cap' never matches 'capacitor'.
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
    """Links for one item, component or document. Pass exactly one."""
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
    return _links(db, item_id=item_id)


def links_for_component(db: sqlite3.Connection, component_id: int):
    return _links(db, component_id=component_id)


def links_for_document(db: sqlite3.Connection, document_id: int):
    return _links(db, document_id=document_id)


def parse_page(text: str) -> int | None:
    text = text.strip()
    if not text:
        return None
    if not re.fullmatch(r"\d{1,5}", text) or not 1 <= int(text) <= 10000:
        raise ValueError("The page must be a whole number from 1 to 10000.")
    return int(text)


def _describe(title: str, page: int | None) -> str:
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
    """Link a library document to an item or a component."""
    if (item_id is None) == (component_id is None):
        raise ValueError("Link a document to an item or a component, not both.")
    note = note.strip()
    if len(note) > 100:
        raise ValueError("The note must be 100 characters or fewer.")
    if page is not None and not 1 <= page <= 10000:
        raise ValueError("The page must be a whole number from 1 to 10000.")
    with write_transaction(db):
        document = get_document(db, document_id)
        if document is None:
            raise ValueError("That document does not exist.")
        if item_id is not None and items.get_item(db, item_id) is None:
            raise ValueError("That item does not exist.")
        if component_id is not None and stock.get_component(db, component_id) is None:
            raise ValueError("That component does not exist.")
        try:
            db.execute(
                "INSERT INTO document_links"
                " (document_id, item_id, component_id, page, note, user_id)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (document_id, item_id, component_id, page, note, user_id),
            )
        except sqlite3.IntegrityError:
            raise ValueError("That document is already linked there at that page.") from None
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
    """Remove a link made by mistake. Returns the link, so the caller knows where it was."""
    with write_transaction(db):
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

"""Deleting a photo, a document or a part from the web app. Items go only via deletion.py.
The repair log is never deleted. A part used on a repair cannot be deleted.
Backups made before a deletion still hold what was deleted.
"""

import sqlite3
from pathlib import Path

from . import activity, documents, images, items, stock
from .db import write_transaction

# --- photos ---------------------------------------------------------------------------


def get_photo(db: sqlite3.Connection, photo_id: int):
    """Return one photo with its item's Item ID, or None if there is no such photo."""
    return db.execute(
        "SELECT photos.*, items.item_ref FROM photos JOIN items ON items.id = photos.item_id"
        " WHERE photos.id = ?",
        (photo_id,),
    ).fetchone()


def delete_photo(db: sqlite3.Connection, user_id: int, photo_id: int):
    """Delete a photo. Returns (item_id, file) where file is (sha256, ext) if no other photo
    uses the same file and it can now be removed from disk, else None.
    Raises ValueError if missing. Call remove_photo_file only after this is committed.
    """
    with write_transaction(db):
        photo = get_photo(db, photo_id)
        if photo is None:
            raise ValueError("That photo does not exist.")
        db.execute("DELETE FROM photos WHERE id = ?", (photo_id,))
        # Identical uploads share one file (stored by hash), so check no other photo uses it.
        shared = db.execute(
            "SELECT 1 FROM photos WHERE sha256 = ? AND ext = ?", (photo["sha256"], photo["ext"])
        ).fetchone()
        activity.record(
            db, user_id, "photo_deleted", f"{items.item_code(photo['item_id'])} photo {photo_id}"
        )
    return photo["item_id"], None if shared else (photo["sha256"], photo["ext"])


# --- documents ------------------------------------------------------------------------


def document_impact(db: sqlite3.Connection, document_id: int) -> dict:
    """Count what deleting a document would affect: items, components and repair log entries."""

    # Count rows for a query whose only value is the document id.
    def count(sql: str) -> int:
        return db.execute(sql, (document_id,)).fetchone()[0]

    return {
        "items": count(
            "SELECT COUNT(DISTINCT item_id) FROM document_links"
            " WHERE document_id = ? AND item_id IS NOT NULL"
        ),
        "components": count(
            "SELECT COUNT(DISTINCT component_id) FROM document_links"
            " WHERE document_id = ? AND component_id IS NOT NULL"
        ),
        "log_entries": count("SELECT COUNT(*) FROM notes WHERE document_id = ?"),
    }


def delete_document(db: sqlite3.Connection, user_id: int, document_id: int) -> str:
    """Delete a document and its links. Returns its file's hash, so the file can be removed.

    Raises ValueError if the document does not exist. Each linked item gets a repair log line.
    """
    with write_transaction(db):
        document = documents.get_document(db, document_id)
        if document is None:
            raise ValueError("That document does not exist.")
        linked = db.execute(
            "SELECT DISTINCT item_id FROM document_links"
            " WHERE document_id = ? AND item_id IS NOT NULL ORDER BY item_id",
            (document_id,),
        ).fetchall()
        # Keep repair log entries, but drop their link to the document.
        db.execute(
            "UPDATE notes SET document_id = NULL, page = NULL WHERE document_id = ?",
            (document_id,),
        )
        for row in linked:
            items.log_entry(
                db,
                user_id,
                row["item_id"],
                "document",
                f"The document '{document['title']}' was deleted from the library, so its link "
                "to this item has gone.",
            )
        db.execute("DELETE FROM document_links WHERE document_id = ?", (document_id,))
        db.execute("DELETE FROM documents WHERE id = ?", (document_id,))
        activity.record(db, user_id, "document_deleted", f"D-{document_id} {document['title']}")
    return document["sha256"]


# --- parts ----------------------------------------------------------------------------


def component_blocker(db: sqlite3.Connection, component_id: int) -> str | None:
    """Return why a part cannot be deleted, or None if it can."""
    # Used means listed on an item, or any movement names an item.
    used = db.execute(
        "SELECT 1 FROM parts_used WHERE component_id = ?"
        " UNION SELECT 1 FROM stock_movements WHERE component_id = ? AND item_id IS NOT NULL",
        (component_id, component_id),
    ).fetchone()
    if used:
        return (
            "This part has been used on a repair, and the history of what was used has to stay. "
            "Count its stock down to nothing instead, if you no longer have any."
        )
    return None


def component_impact(db: sqlite3.Connection, component_id: int) -> dict:
    """Count what deleting a component would remove: stock movements and document links."""
    movements = db.execute(
        "SELECT COUNT(*) FROM stock_movements WHERE component_id = ?", (component_id,)
    ).fetchone()[0]
    links = db.execute(
        "SELECT COUNT(*) FROM document_links WHERE component_id = ?", (component_id,)
    ).fetchone()[0]
    return {"movements": movements, "links": links}


def delete_component(db: sqlite3.Connection, user_id: int, component_id: int) -> None:
    """Delete a part never used on a repair. Raises ValueError, changing nothing.
    Its stock movements and document links go with it.
    """
    with write_transaction(db):
        component = stock.get_component(db, component_id)
        if component is None:
            raise ValueError("That part does not exist.")
        blocker = component_blocker(db, component_id)
        if blocker:
            raise ValueError(blocker)
        db.execute("DELETE FROM document_links WHERE component_id = ?", (component_id,))
        db.execute("DELETE FROM stock_movements WHERE component_id = ?", (component_id,))
        db.execute("DELETE FROM components WHERE id = ?", (component_id,))
        activity.record(
            db,
            user_id,
            "component_deleted",
            f"{stock.component_code(component_id)} {component['part_number']}",
        )


# --- files ----------------------------------------------------------------------------


def remove_photo_file(upload_dir: str, sha256: str, ext: str) -> None:
    """Remove a photo's file and its thumbnail. Call it after the delete has been committed."""
    images.thumb_path(upload_dir, sha256).unlink(missing_ok=True)
    images.path_for(upload_dir, sha256, ext).unlink(missing_ok=True)


def remove_document_file(upload_dir: str, sha256: str) -> None:
    """Remove a document's PDF file. Call it after the delete has been committed."""
    images.path_for(upload_dir, sha256, "pdf", folder="documents").unlink(missing_ok=True)


def photo_path(upload_dir: str, photo) -> Path:
    """Return the path of a photo's full size file."""
    return images.path_for(upload_dir, photo["sha256"], photo["ext"])

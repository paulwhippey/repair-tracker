-- Phase 4: the PDF library (schematics, datasheets) and links from items and components.

CREATE TABLE documents (
    id          INTEGER PRIMARY KEY,
    title       TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 120),
    -- Lower case tags separated by commas, for example 'schematic,marantz'.
    tags        TEXT NOT NULL DEFAULT '' CHECK (length(tags) <= 600),
    -- The file on disk is named from this hash, and a file can be in the library only once.
    sha256      TEXT NOT NULL UNIQUE CHECK (length(sha256) = 64),
    size_bytes  INTEGER NOT NULL CHECK (size_bytes > 0),
    uploaded_by INTEGER NOT NULL REFERENCES users (id),
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE TABLE document_links (
    id           INTEGER PRIMARY KEY,
    document_id  INTEGER NOT NULL REFERENCES documents (id),
    item_id      INTEGER REFERENCES items (id),
    component_id INTEGER REFERENCES components (id),
    page         INTEGER CHECK (page IS NULL OR page BETWEEN 1 AND 10000),
    note         TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 100),
    user_id      INTEGER NOT NULL REFERENCES users (id),
    created_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    -- A link points at an item or a component, never both and never neither.
    CHECK ((item_id IS NULL) <> (component_id IS NULL))
);

-- The same document cannot be linked to the same place and page twice.
CREATE UNIQUE INDEX ux_document_links ON document_links (
    document_id, COALESCE(item_id, 0), COALESCE(component_id, 0), COALESCE(page, 0)
);
CREATE INDEX idx_document_links_item ON document_links (item_id);
CREATE INDEX idx_document_links_component ON document_links (component_id);

-- Rebuild the repair log so entries can link to a document and page. See migration 0003
-- for why a table is rebuilt instead of altered.
CREATE TABLE notes_new (
    id          INTEGER PRIMARY KEY,
    item_id     INTEGER NOT NULL REFERENCES items (id),
    user_id     INTEGER NOT NULL REFERENCES users (id),
    kind        TEXT NOT NULL DEFAULT 'note'
                CHECK (kind IN ('note', 'status', 'parts', 'document')),
    body        TEXT NOT NULL CHECK (length(body) BETWEEN 1 AND 5000),
    document_id INTEGER REFERENCES documents (id),
    page        INTEGER CHECK (page IS NULL OR page BETWEEN 1 AND 10000),
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
INSERT INTO notes_new (id, item_id, user_id, kind, body, created_at)
    SELECT id, item_id, user_id, kind, body, created_at FROM notes;
DROP TABLE notes;
ALTER TABLE notes_new RENAME TO notes;
CREATE INDEX idx_notes_item_time ON notes (item_id, created_at);

INSERT INTO schema_migrations (version) VALUES ('0004');

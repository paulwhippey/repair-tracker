-- Phase 2: items being repaired, the repair log (notes) and photos.

CREATE TABLE items (
    id             INTEGER PRIMARY KEY,
    name           TEXT NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
    make           TEXT NOT NULL DEFAULT '' CHECK (length(make) <= 80),
    model          TEXT NOT NULL DEFAULT '' CHECK (length(model) <= 80),
    fault          TEXT NOT NULL DEFAULT '' CHECK (length(fault) <= 2000),
    status         TEXT NOT NULL DEFAULT 'acquired' CHECK (status IN (
                       'acquired', 'diagnosing', 'waiting_for_parts',
                       'repaired', 'listed', 'sold', 'scrapped')),
    -- Money is whole pence, never floating point.
    purchase_pence INTEGER NOT NULL DEFAULT 0 CHECK (purchase_pence >= 0),
    fees_pence     INTEGER NOT NULL DEFAULT 0 CHECK (fees_pence >= 0),
    sale_pence     INTEGER CHECK (sale_pence IS NULL OR sale_pence >= 0),
    acquired_on    TEXT NOT NULL,
    sold_on        TEXT,
    created_by     INTEGER NOT NULL REFERENCES users (id),
    created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    -- A sold item must always have a sale price and a sale date.
    CHECK (status <> 'sold' OR (sale_pence IS NOT NULL AND sold_on IS NOT NULL))
);

CREATE INDEX idx_items_status ON items (status);

-- The repair log. Notes are never edited or deleted, so the history can be trusted.
-- kind 'status' marks the automatic entries written when a status changes.
CREATE TABLE notes (
    id         INTEGER PRIMARY KEY,
    item_id    INTEGER NOT NULL REFERENCES items (id),
    user_id    INTEGER NOT NULL REFERENCES users (id),
    kind       TEXT NOT NULL DEFAULT 'note' CHECK (kind IN ('note', 'status')),
    body       TEXT NOT NULL CHECK (length(body) BETWEEN 1 AND 5000),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE INDEX idx_notes_item_time ON notes (item_id, created_at);

-- Photo files live on disk, named by the SHA-256 of their contents. This table records
-- which item each belongs to. The same file added twice is stored once.
CREATE TABLE photos (
    id         INTEGER PRIMARY KEY,
    item_id    INTEGER NOT NULL REFERENCES items (id),
    user_id    INTEGER NOT NULL REFERENCES users (id),
    sha256     TEXT NOT NULL CHECK (length(sha256) = 64),
    ext        TEXT NOT NULL CHECK (ext IN ('jpg', 'png', 'webp')),
    mime       TEXT NOT NULL CHECK (mime IN ('image/jpeg', 'image/png', 'image/webp')),
    size_bytes INTEGER NOT NULL CHECK (size_bytes > 0),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE INDEX idx_photos_item ON photos (item_id);

INSERT INTO schema_migrations (version) VALUES ('0002');

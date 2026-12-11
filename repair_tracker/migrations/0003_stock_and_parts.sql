-- Phase 3: component stock, every change to it, and the parts used on each repair.

CREATE TABLE components (
    id             INTEGER PRIMARY KEY,
    part_number    TEXT NOT NULL UNIQUE COLLATE NOCASE CHECK (length(part_number) BETWEEN 1 AND 60),
    description    TEXT NOT NULL DEFAULT '' CHECK (length(description) <= 200),
    package        TEXT NOT NULL DEFAULT '' CHECK (length(package) <= 40),
    location       TEXT NOT NULL DEFAULT '' CHECK (length(location) <= 60),
    -- The quantity held. It must always equal the sum of this part's stock movements.
    -- The CHECK means stock can never go below zero, whatever the code does.
    quantity       INTEGER NOT NULL DEFAULT 0 CHECK (quantity >= 0),
    -- Reorder level. 0 means do not warn about this part.
    min_quantity   INTEGER NOT NULL DEFAULT 0 CHECK (min_quantity >= 0),
    -- Weighted average cost of one part, in whole pence.
    avg_cost_pence INTEGER NOT NULL DEFAULT 0 CHECK (avg_cost_pence >= 0),
    created_by     INTEGER NOT NULL REFERENCES users (id),
    created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

-- The history of stock. Rows are added, never changed or removed.
CREATE TABLE stock_movements (
    id              INTEGER PRIMARY KEY,
    component_id    INTEGER NOT NULL REFERENCES components (id),
    user_id         INTEGER NOT NULL REFERENCES users (id),
    -- Set when the movement is part of a repair.
    item_id         INTEGER REFERENCES items (id),
    change          INTEGER NOT NULL CHECK (change <> 0),
    reason          TEXT NOT NULL CHECK (reason IN
                        ('opening', 'received', 'used', 'returned', 'adjustment')),
    unit_cost_pence INTEGER CHECK (unit_cost_pence IS NULL OR unit_cost_pence >= 0),
    note            TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 200),
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE INDEX idx_movements_component ON stock_movements (component_id, id);

-- One row per part used on a repair. unit_cost_pence is copied from the component at the
-- moment of use, so changing the component's average cost later never alters past profit.
CREATE TABLE parts_used (
    id              INTEGER PRIMARY KEY,
    item_id         INTEGER NOT NULL REFERENCES items (id),
    component_id    INTEGER NOT NULL REFERENCES components (id),
    user_id         INTEGER NOT NULL REFERENCES users (id),
    qty             INTEGER NOT NULL CHECK (qty > 0),
    unit_cost_pence INTEGER NOT NULL CHECK (unit_cost_pence >= 0),
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE INDEX idx_parts_used_item ON parts_used (item_id);

-- The repair log gains a third kind of entry, for parts. SQLite cannot change a CHECK rule
-- on an existing table, so the table is rebuilt with the new rule and the rows copied over.
CREATE TABLE notes_new (
    id         INTEGER PRIMARY KEY,
    item_id    INTEGER NOT NULL REFERENCES items (id),
    user_id    INTEGER NOT NULL REFERENCES users (id),
    kind       TEXT NOT NULL DEFAULT 'note' CHECK (kind IN ('note', 'status', 'parts')),
    body       TEXT NOT NULL CHECK (length(body) BETWEEN 1 AND 5000),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
INSERT INTO notes_new (id, item_id, user_id, kind, body, created_at)
    SELECT id, item_id, user_id, kind, body, created_at FROM notes;
DROP TABLE notes;
ALTER TABLE notes_new RENAME TO notes;
CREATE INDEX idx_notes_item_time ON notes (item_id, created_at);

INSERT INTO schema_migrations (version) VALUES ('0003');

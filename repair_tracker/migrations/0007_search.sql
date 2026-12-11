-- Phase 5: full-text search. Each searchable thing has a search table (SQLite FTS5) that
-- holds a copy of its text. Triggers keep the copy in step with the real table.
--
-- If a later migration rebuilds the items, notes, components or documents table, it must
-- create these triggers again, because dropping a table drops its triggers. The command
-- "flask --app repair_tracker reindex-search" rebuilds the search tables from scratch.

-- Items. The `notes` column holds the whole repair log joined together, so a search such as
-- "marantz dry joint" can match words from the item's details and its log together.
CREATE VIRTUAL TABLE items_fts USING fts5(
    item_ref, make, model, serial_number, fault, seal_details, notes
);
INSERT INTO items_fts (rowid, item_ref, make, model, serial_number, fault, seal_details, notes)
    SELECT id, item_ref, make, model, serial_number, fault, seal_details,
           COALESCE((SELECT group_concat(body, ' ') FROM notes WHERE notes.item_id = items.id), '')
    FROM items;

CREATE TRIGGER items_fts_insert AFTER INSERT ON items
BEGIN
    INSERT INTO items_fts (rowid, item_ref, make, model, serial_number, fault, seal_details, notes)
    VALUES (new.id, new.item_ref, new.make, new.model, new.serial_number, new.fault,
            new.seal_details, '');
END;

-- An edit changes the item's own columns and leaves the notes column alone.
CREATE TRIGGER items_fts_update
AFTER UPDATE OF item_ref, make, model, serial_number, fault, seal_details ON items
BEGIN
    UPDATE items_fts SET item_ref = new.item_ref, make = new.make, model = new.model,
        serial_number = new.serial_number, fault = new.fault, seal_details = new.seal_details
    WHERE rowid = old.id;
END;

CREATE TRIGGER items_fts_delete AFTER DELETE ON items
BEGIN
    DELETE FROM items_fts WHERE rowid = old.id;
END;

-- A new repair log entry is added to its item's notes column. Log entries are never edited
-- or deleted, so inserting is the only case to handle.
CREATE TRIGGER notes_fts_insert AFTER INSERT ON notes
BEGIN
    UPDATE items_fts
    SET notes = CASE WHEN notes = '' THEN new.body ELSE notes || ' ' || new.body END
    WHERE rowid = new.item_id;
END;

-- Components.
CREATE VIRTUAL TABLE components_fts USING fts5(part_number, description, package, location);
INSERT INTO components_fts (rowid, part_number, description, package, location)
    SELECT id, part_number, description, package, location FROM components;

CREATE TRIGGER components_fts_insert AFTER INSERT ON components
BEGIN
    INSERT INTO components_fts (rowid, part_number, description, package, location)
    VALUES (new.id, new.part_number, new.description, new.package, new.location);
END;

CREATE TRIGGER components_fts_update
AFTER UPDATE OF part_number, description, package, location ON components
BEGIN
    UPDATE components_fts SET part_number = new.part_number, description = new.description,
        package = new.package, location = new.location
    WHERE rowid = old.id;
END;

CREATE TRIGGER components_fts_delete AFTER DELETE ON components
BEGIN
    DELETE FROM components_fts WHERE rowid = old.id;
END;

-- Documents. Tags are stored with commas, so they are turned into spaces for searching.
CREATE VIRTUAL TABLE documents_fts USING fts5(title, tags);
INSERT INTO documents_fts (rowid, title, tags)
    SELECT id, title, replace(tags, ',', ' ') FROM documents;

CREATE TRIGGER documents_fts_insert AFTER INSERT ON documents
BEGIN
    INSERT INTO documents_fts (rowid, title, tags)
    VALUES (new.id, new.title, replace(new.tags, ',', ' '));
END;

CREATE TRIGGER documents_fts_update AFTER UPDATE OF title, tags ON documents
BEGIN
    UPDATE documents_fts SET title = new.title, tags = replace(new.tags, ',', ' ')
    WHERE rowid = old.id;
END;

CREATE TRIGGER documents_fts_delete AFTER DELETE ON documents
BEGIN
    DELETE FROM documents_fts WHERE rowid = old.id;
END;

INSERT INTO schema_migrations (version) VALUES ('0007');

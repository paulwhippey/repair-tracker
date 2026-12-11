-- The item's serial number, and a free text record of the repair seal fitted to it.
-- SQLite can add a column with a default without rebuilding the table. Existing items get
-- an empty value.

ALTER TABLE items ADD COLUMN serial_number TEXT NOT NULL DEFAULT ''
    CHECK (length(serial_number) <= 80);
ALTER TABLE items ADD COLUMN seal_details TEXT NOT NULL DEFAULT ''
    CHECK (length(seal_details) <= 2000);

INSERT INTO schema_migrations (version) VALUES ('0005');

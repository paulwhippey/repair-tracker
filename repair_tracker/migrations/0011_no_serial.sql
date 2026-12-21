-- Whether the person said the item has no serial number, as opposed to not having entered one.
-- The form insists on one or the other. An item made before this is 0, and keeps whatever
-- serial number it had, which may be empty.
ALTER TABLE items ADD COLUMN no_serial INTEGER NOT NULL DEFAULT 0 CHECK (no_serial IN (0, 1));
INSERT INTO schema_migrations (version) VALUES ('0011');

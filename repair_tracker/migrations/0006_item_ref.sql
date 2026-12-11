-- The Item ID: the 12 digit number marked on each item, in the form YYYYMMDDSSSS. YYYYMMDD
-- is the date acquired and SSSS counts up through the items of that day.
-- The column is called item_ref because other tables already use item_id for the link to
-- an item's row number.

ALTER TABLE items ADD COLUMN item_ref TEXT
    CHECK (item_ref IS NULL OR (length(item_ref) = 12 AND item_ref NOT GLOB '*[^0-9]*'));

-- Give every existing item an ID: its date acquired, then 0001, 0002 and so on in the order
-- the items were added.
UPDATE items SET item_ref = replace(acquired_on, '-', '') || printf('%04d',
    (SELECT COUNT(*) FROM items AS other
      WHERE other.acquired_on = items.acquired_on AND other.id <= items.id));

CREATE UNIQUE INDEX ux_items_item_ref ON items (item_ref);

-- SQLite cannot add NOT NULL to an existing column, so these two rules do the same job.
CREATE TRIGGER items_require_ref_on_insert BEFORE INSERT ON items
WHEN NEW.item_ref IS NULL
BEGIN
    SELECT RAISE(ABORT, 'An item must have an Item ID');
END;

CREATE TRIGGER items_require_ref_on_update BEFORE UPDATE OF item_ref ON items
WHEN NEW.item_ref IS NULL
BEGIN
    SELECT RAISE(ABORT, 'An item must have an Item ID');
END;

INSERT INTO schema_migrations (version) VALUES ('0006');

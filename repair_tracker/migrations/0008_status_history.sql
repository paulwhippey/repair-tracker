-- Phase 12: a history of every status an item has been in, and when. It feeds the stage bar
-- on the item page (the date each stage was entered, and the days in the current one) and the
-- reports page later (when an item was repaired, and how long that took).
--
-- Rows are added, never changed or removed. The first row for an item has no from_status.

CREATE TABLE status_changes (
    id          INTEGER PRIMARY KEY,
    item_id     INTEGER NOT NULL REFERENCES items (id),
    from_status TEXT CHECK (from_status IS NULL OR from_status IN (
                    'acquired', 'diagnosing', 'waiting_for_parts',
                    'repaired', 'listed', 'sold', 'scrapped')),
    to_status   TEXT NOT NULL CHECK (to_status IN (
                    'acquired', 'diagnosing', 'waiting_for_parts',
                    'repaired', 'listed', 'sold', 'scrapped')),
    -- Empty for a row that was worked out after the fact, because nobody is on record.
    user_id     INTEGER REFERENCES users (id),
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    CHECK (from_status IS NULL OR from_status <> to_status)
);

CREATE INDEX idx_status_changes_item ON status_changes (item_id, id);

-- Existing items. First, every item gets a starting row at the time it was added.
INSERT INTO status_changes (item_id, from_status, to_status, user_id, created_at)
    SELECT id, NULL, 'acquired', created_by, created_at FROM items ORDER BY id;

-- Then the moves are read back out of the activity log. Each status change was logged as
-- text such as "R-0007: acquired -> diagnosing", and this takes that apart again. A line
-- that does not fit, names an item that is not there, or holds a status that does not exist
-- is skipped, so that one odd line cannot stop the whole upgrade.
INSERT INTO status_changes (item_id, from_status, to_status, user_id, created_at)
    SELECT items.id, parsed.from_status, parsed.to_status, parsed.user_id, parsed.created_at
    FROM (
        SELECT
            id AS activity_id,
            CAST(substr(target, 3, instr(target, ':') - 3) AS INTEGER) AS item_id,
            trim(substr(target, instr(target, ':') + 1,
                        instr(target, '->') - instr(target, ':') - 1)) AS from_status,
            trim(substr(target, instr(target, '->') + 2)) AS to_status,
            user_id,
            created_at
        FROM activity
        WHERE action = 'status_changed' AND target LIKE 'R-%: % -> %'
    ) AS parsed
    JOIN items ON items.id = parsed.item_id
    WHERE parsed.from_status IN ('acquired', 'diagnosing', 'waiting_for_parts',
                                 'repaired', 'listed', 'sold', 'scrapped')
      AND parsed.to_status IN ('acquired', 'diagnosing', 'waiting_for_parts',
                               'repaired', 'listed', 'sold', 'scrapped')
      AND parsed.from_status <> parsed.to_status
    ORDER BY parsed.activity_id;

-- If an item's history does not end at the status it is in now (because some log lines were
-- missing), add one row that gets it there, so the two always agree. It has no user, because
-- nobody is on record, and it is dated from when the item was last changed.
INSERT INTO status_changes (item_id, from_status, to_status, user_id, created_at)
    SELECT items.id, latest.to_status, items.status, NULL, items.updated_at
    FROM items
    JOIN status_changes AS latest
      ON latest.id = (SELECT MAX(id) FROM status_changes WHERE item_id = items.id)
    WHERE latest.to_status <> items.status;

INSERT INTO schema_migrations (version) VALUES ('0008');

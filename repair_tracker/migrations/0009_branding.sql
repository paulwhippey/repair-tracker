-- The logo shown on the sign-in page. There is at most one, so the table has at most one row,
-- which the id CHECK enforces. It is kept in the database, not as a file, so it is backed up
-- and restored with everything else. The picture has already been resized and re-encoded as a
-- PNG by the app, so it is small and is never the file the person uploaded.
CREATE TABLE branding (
    id         INTEGER PRIMARY KEY CHECK (id = 1),
    logo       BLOB NOT NULL CHECK (length(logo) BETWEEN 1 AND 2097152),
    width      INTEGER NOT NULL CHECK (width > 0),
    height     INTEGER NOT NULL CHECK (height > 0),
    sha256     TEXT NOT NULL CHECK (length(sha256) = 64),
    updated_by INTEGER NOT NULL REFERENCES users (id),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
INSERT INTO schema_migrations (version) VALUES ('0009');

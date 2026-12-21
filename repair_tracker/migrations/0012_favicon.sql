-- The site's favicon. At most one, as with the logo, so the id CHECK allows one row. Both
-- pictures were made by the app from the uploaded PNG, which is not kept. They are stored in
-- the database so that a backup holds them.
CREATE TABLE favicon (
    id         INTEGER PRIMARY KEY CHECK (id = 1),
    ico        BLOB NOT NULL CHECK (length(ico) BETWEEN 1 AND 524288),
    png        BLOB NOT NULL CHECK (length(png) BETWEEN 1 AND 524288),
    sha256     TEXT NOT NULL CHECK (length(sha256) = 64),
    updated_by INTEGER NOT NULL REFERENCES users (id),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
INSERT INTO schema_migrations (version) VALUES ('0012');

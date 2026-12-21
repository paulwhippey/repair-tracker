-- Settings that are changed from the Config page, as name and value pairs. The first are the
-- label printer's Bluetooth address and its print darkness.
CREATE TABLE settings (
    name       TEXT PRIMARY KEY CHECK (length(name) BETWEEN 1 AND 64),
    value      TEXT NOT NULL CHECK (length(value) <= 500),
    updated_by INTEGER NOT NULL REFERENCES users (id),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
INSERT INTO schema_migrations (version) VALUES ('0010');

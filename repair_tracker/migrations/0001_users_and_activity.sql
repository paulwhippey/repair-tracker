-- Phase 1: user accounts, the activity log and login attempt tracking.
-- Every migration must end by recording its own version in schema_migrations.

CREATE TABLE users (
    id            INTEGER PRIMARY KEY,
    username      TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

-- Records who did what and when. user_id is NULL for actions with no signed-in user.
CREATE TABLE activity (
    id         INTEGER PRIMARY KEY,
    user_id    INTEGER REFERENCES users (id),
    action     TEXT NOT NULL,
    target     TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

-- Failed logins only. Used to lock an account for a while after repeated failures.
CREATE TABLE login_failures (
    id           INTEGER PRIMARY KEY,
    username     TEXT NOT NULL,
    attempted_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE INDEX idx_login_failures_username_time ON login_failures (username, attempted_at);

INSERT INTO schema_migrations (version) VALUES ('0001');

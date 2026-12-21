import sqlite3

import pytest

from repair_tracker import create_app, db

# Every migration file, so adding one does not mean editing the tests that count them.
ALL_VERSIONS = sorted(p.name[:4] for p in db.MIGRATIONS_DIR.glob("*.sql"))


def test_migrations_apply_once(app):
    # create_app already ran them, so a second run has nothing to do.
    assert db.migrate(app.config["DATABASE"]) == []


def test_migration_is_recorded(db):
    versions = [r["version"] for r in db.execute("SELECT version FROM schema_migrations")]
    assert versions == ALL_VERSIONS


def test_database_uses_wal_mode(db):
    assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_foreign_keys_are_enforced(db):

    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO activity (user_id, action) VALUES (999, 'x')")


def test_second_app_on_same_database_is_fine(app):
    again = create_app(
        {"TESTING": True, "SECRET_KEY": "k", "DATABASE": app.config["DATABASE"]},
        instance_path=app.instance_path,
    )
    assert again is not app


def test_upgrading_keeps_existing_repair_log_entries(tmp_path):
    # Migration 0003 rebuilds the notes table. Check nothing is lost on a database that
    # already holds data from the earlier versions.
    from repair_tracker import users

    path = str(tmp_path / "old.db")
    assert db.migrate(path, target="0002") == ["0001", "0002"]
    conn = db.connect(path)
    user_id = users.create_user(conn, "alice", "correct horse battery")
    conn.execute(
        "INSERT INTO items (name, acquired_on, created_by) VALUES ('Radio', '2026-12-01', ?)",
        (user_id,),
    )
    conn.execute("INSERT INTO notes (item_id, user_id, body) VALUES (1, ?, 'Old note')", (user_id,))
    conn.execute(
        "INSERT INTO notes (item_id, user_id, kind, body) VALUES (1, ?, 'status', 'Moved')",
        (user_id,),
    )
    conn.commit()
    conn.close()

    assert db.migrate(path, target="0003") == ["0003"]

    conn = db.connect(path)
    rows = conn.execute("SELECT kind, body FROM notes ORDER BY id").fetchall()
    assert [tuple(r) for r in rows] == [("note", "Old note"), ("status", "Moved")]
    # The rebuilt table accepts the new kind, and still refuses anything else.
    conn.execute("INSERT INTO notes (item_id, user_id, kind, body) VALUES (1, 1, 'parts', 'x')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO notes (item_id, user_id, kind, body) VALUES (1, 1, 'junk', 'x')")
    conn.close()


def test_upgrading_to_documents_keeps_the_repair_log(tmp_path):
    from repair_tracker import users

    path = str(tmp_path / "old.db")
    db.migrate(path, target="0003")
    conn = db.connect(path)
    user_id = users.create_user(conn, "alice", "correct horse battery")
    conn.execute(
        "INSERT INTO items (name, acquired_on, created_by) VALUES ('Radio', '2026-12-01', ?)",
        (user_id,),
    )
    for kind in ("note", "status", "parts"):
        conn.execute(
            "INSERT INTO notes (item_id, user_id, kind, body) VALUES (1, ?, ?, ?)",
            (user_id, kind, f"{kind} entry"),
        )
    conn.commit()
    conn.close()

    assert db.migrate(path, target="0004") == ["0004"]

    conn = db.connect(path)
    rows = conn.execute("SELECT kind, body, document_id, page FROM notes ORDER BY id").fetchall()
    assert [tuple(r) for r in rows] == [
        ("note", "note entry", None, None),
        ("status", "status entry", None, None),
        ("parts", "parts entry", None, None),
    ]
    conn.execute(
        "INSERT INTO documents (title, sha256, size_bytes, uploaded_by) VALUES ('M', ?, 1, 1)",
        ("a" * 64,),
    )
    conn.execute(
        "INSERT INTO notes (item_id, user_id, kind, body, document_id, page)"
        " VALUES (1, 1, 'document', 'Linked', 1, 12)"
    )
    conn.close()


def test_a_document_link_must_point_at_exactly_one_thing(db):
    db.execute("INSERT INTO users (username, password_hash) VALUES ('u', 'x')")
    db.execute(
        "INSERT INTO documents (title, sha256, size_bytes, uploaded_by) VALUES ('M', ?, 1, 1)",
        ("a" * 64,),
    )
    db.execute(
        "INSERT INTO items (name, acquired_on, created_by, item_ref)"
        " VALUES ('R', '2026-12-01', 1, '202612010001')"
    )
    db.execute("INSERT INTO components (part_number, created_by) VALUES ('C', 1)")
    for item_id, component_id in [(None, None), (1, 1)]:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO document_links (document_id, item_id, component_id, user_id)"
                " VALUES (1, ?, ?, 1)",
                (item_id, component_id),
            )


def test_upgrading_gives_existing_items_empty_serial_and_seal(tmp_path):
    from repair_tracker import users

    path = str(tmp_path / "old.db")
    db.migrate(path, target="0004")
    conn = db.connect(path)
    user_id = users.create_user(conn, "alice", "correct horse battery")
    conn.execute(
        "INSERT INTO items (name, fault, acquired_on, created_by)"
        " VALUES ('Radio', 'Dead', '2026-12-01', ?)",
        (user_id,),
    )
    conn.commit()
    conn.close()

    assert db.migrate(path, target="0005") == ["0005"]

    conn = db.connect(path)
    row = conn.execute("SELECT name, fault, serial_number, seal_details FROM items").fetchone()
    assert tuple(row) == ("Radio", "Dead", "", "")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE items SET serial_number = ?", ("x" * 81,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE items SET seal_details = ?", ("x" * 2001,))
    conn.close()


def test_upgrading_gives_existing_items_an_item_id(tmp_path):
    from repair_tracker import users

    path = str(tmp_path / "old.db")
    db.migrate(path, target="0005")
    conn = db.connect(path)
    user_id = users.create_user(conn, "alice", "correct horse battery")
    # Added in this order: two on the 1st, one on the 3rd, then another on the 1st.
    for day in ("2026-12-01", "2026-12-01", "2026-12-03", "2026-12-01"):
        conn.execute(
            "INSERT INTO items (name, acquired_on, created_by) VALUES ('Radio', ?, ?)",
            (day, user_id),
        )
    conn.commit()
    conn.close()

    assert db.migrate(path, target="0006") == ["0006"]

    conn = db.connect(path)
    refs = [r[0] for r in conn.execute("SELECT item_ref FROM items ORDER BY id")]
    assert refs == ["202612010001", "202612010002", "202612030001", "202612010003"]
    conn.close()


def test_the_database_insists_on_a_valid_unique_item_id(db):
    db.execute("INSERT INTO users (username, password_hash) VALUES ('u', 'x')")
    insert = (
        "INSERT INTO items (name, acquired_on, created_by, item_ref)"
        " VALUES ('R', '2026-12-01', 1, ?)"
    )
    db.execute(insert, ("202612010001",))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(insert, ("202612010001",))  # a repeat
    for bad in (None, "12345", "20261201000x", "2026120100012"):
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(insert, (bad,))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE items SET item_ref = NULL")


def test_upgrading_fills_the_search_index_from_existing_data(tmp_path):
    from repair_tracker import users

    path = str(tmp_path / "old.db")
    db.migrate(path, target="0006")
    conn = db.connect(path)
    user_id = users.create_user(conn, "alice", "correct horse battery")
    conn.execute(
        "INSERT INTO items (name, make, fault, acquired_on, created_by, item_ref)"
        " VALUES ('Radio', 'Marantz', 'Hum', '2026-12-01', ?, '202612010001')",
        (user_id,),
    )
    conn.execute(
        "INSERT INTO notes (item_id, user_id, body) VALUES (1, ?, 'Dry joint on C12')", (user_id,)
    )
    conn.execute(
        "INSERT INTO components (part_number, description, created_by) VALUES ('2N3904', 'NPN', ?)",
        (user_id,),
    )
    conn.execute(
        "INSERT INTO documents (title, tags, sha256, size_bytes, uploaded_by)"
        " VALUES ('Manual', 'schematic,radio', ?, 1, ?)",
        ("a" * 64, user_id),
    )
    conn.commit()
    conn.close()

    assert db.migrate(path, target="0007") == ["0007"]

    conn = db.connect(path)
    assert (
        conn.execute("SELECT rowid FROM items_fts WHERE items_fts MATCH '\"joint\"'").fetchall()[0][
            0
        ]
        == 1
    )
    assert (
        conn.execute("SELECT rowid FROM items_fts WHERE items_fts MATCH '\"marantz\"'").fetchall()[
            0
        ][0]
        == 1
    )
    assert (
        conn.execute(
            "SELECT rowid FROM components_fts WHERE components_fts MATCH '\"2n3904\"'"
        ).fetchall()[0][0]
        == 1
    )
    assert (
        conn.execute(
            "SELECT rowid FROM documents_fts WHERE documents_fts MATCH '\"radio\"'"
        ).fetchall()[0][0]
        == 1
    )
    conn.close()


def test_the_sqlite_in_use_supports_full_text_search():
    db.require_fts5()  # raises a clear error if it does not


def test_several_processes_starting_at_once_do_not_clash_over_migrations(tmp_path):
    # The web server starts several workers, and each starts the app. Run four at the same
    # moment against a brand new database. Without the lock, all but one crash.
    import os
    import subprocess
    import sys
    import time
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    path = tmp_path / "race.db"
    gate = tmp_path / "go"
    script = (
        "import os, sys, time\n"
        "from repair_tracker import db\n"
        "while not os.path.exists(sys.argv[2]): time.sleep(0.002)\n"
        "print(','.join(db.migrate(sys.argv[1])))\n"
    )
    env = {**os.environ, "PYTHONPATH": str(root)}
    workers = [
        subprocess.Popen(
            [sys.executable, "-c", script, str(path), str(gate)],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )  # fmt: skip
        for _ in range(4)
    ]
    time.sleep(1.5)  # let all four load and wait at the gate
    gate.write_text("go")
    results = [worker.communicate(timeout=60) for worker in workers]
    assert [w.returncode for w in workers] == [0, 0, 0, 0], [r[1] for r in results]
    applied = sorted(out.strip() for out, _ in results)
    # One process did all the work. The other three found nothing left to do.
    assert applied.count("") == 3
    assert applied[-1] == ",".join(ALL_VERSIONS)


def test_migrating_waits_while_another_process_holds_the_lock(tmp_path):
    # The direct check that migrate takes the lock. If it did not, this would finish at once.
    import os
    import subprocess
    import sys
    import time
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    path = str(tmp_path / "locked.db")
    code = "import sys; from repair_tracker import db; db.migrate(sys.argv[1])"
    with db._migration_lock(path):
        worker = subprocess.Popen(
            [sys.executable, "-c", code, path],
            env={**os.environ, "PYTHONPATH": str(root)},
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )  # fmt: skip
        time.sleep(2)
        assert worker.poll() is None, "migrate did not wait for the lock"
    _, error = worker.communicate(timeout=60)
    assert worker.returncode == 0, error
    conn = db.connect(path)
    assert conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == len(ALL_VERSIONS)
    conn.close()

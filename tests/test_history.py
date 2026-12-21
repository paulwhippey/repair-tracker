import re
import sqlite3

import pytest

from repair_tracker import db, history, items, users


@pytest.fixture
def uid(db):
    return users.create_user(db, "alice", "correct horse battery")


def make_item(db, uid, **overrides):
    values = {
        "make": "Marantz",
        "model": "2270",
        "serial_number": "",
        "fault": "",
        "seal_details": "",
        "purchase_pence": 1000,
        "fees_pence": 0,
        "acquired_on": "2026-12-01",
    }
    values.update(overrides)
    return items.create_item(db, uid, values)


def moves(db, item_id):
    return [(c["from_status"], c["to_status"]) for c in history.list_changes(db, item_id)]


# --- the code writes history ----------------------------------------------------------


def test_a_new_item_starts_with_one_history_row_by_its_creator(db, uid):
    item = make_item(db, uid)
    (row,) = history.list_changes(db, item)
    assert (row["from_status"], row["to_status"], row["username"]) == (None, "acquired", "alice")
    assert row["created_at"].endswith("Z")


def test_every_status_change_adds_a_row_in_order(db, uid):
    item = make_item(db, uid)
    path = [
        ("acquired", "diagnosing"),
        ("diagnosing", "waiting_for_parts"),
        ("waiting_for_parts", "diagnosing"),
        ("diagnosing", "repaired"),
        ("repaired", "listed"),
    ]
    for current, new in path:
        items.change_status(db, uid, item, new, expected_from=current)
    assert moves(db, item) == [(None, "acquired"), *path]


def test_selling_and_scrapping_are_recorded_too(db, uid):
    sold = make_item(db, uid)
    for current, new in [
        ("acquired", "diagnosing"),
        ("diagnosing", "repaired"),
        ("repaired", "listed"),
    ]:
        items.change_status(db, uid, sold, new, expected_from=current)
    items.change_status(
        db, uid, sold, "sold", expected_from="listed", sale_pence=100, sold_on="2026-12-05"
    )
    scrapped = make_item(db, uid)
    items.change_status(db, uid, scrapped, "diagnosing", expected_from="acquired")
    items.change_status(db, uid, scrapped, "scrapped", expected_from="diagnosing")
    assert moves(db, sold)[-1] == ("listed", "sold")
    assert moves(db, scrapped)[-1] == ("diagnosing", "scrapped")


@pytest.mark.parametrize(
    "attempt",
    [
        {
            "new_status": "sold",
            "expected_from": "acquired",
            "sale_pence": 1,
            "sold_on": "2026-12-05",
        },
        {"new_status": "diagnosing", "expected_from": "listed"},  # a stale page
        {"new_status": "acquired", "expected_from": "acquired"},
        {"new_status": "nonsense", "expected_from": "acquired"},
    ],
)
def test_a_refused_change_leaves_no_history(db, uid, attempt):
    item = make_item(db, uid)
    with pytest.raises(ValueError):
        items.change_status(db, uid, item, **attempt)
    assert moves(db, item) == [(None, "acquired")]


def test_history_and_the_item_are_saved_together(db, uid):
    # The row is written before the commit, so if the commit never happens, neither is kept.
    item = make_item(db, uid)
    items.change_status(db, uid, item, "diagnosing", expected_from="acquired")
    assert history.check_consistency(db) == []
    db.execute("UPDATE items SET status = 'repaired' WHERE id = ?", (item,))
    db.commit()
    assert any(
        "history ends at Diagnosing but the item is Repaired" in p
        for p in history.check_consistency(db)
    )


def test_the_database_refuses_a_nonsense_row(db, uid):
    item = make_item(db, uid)
    for args in [
        (item, "acquired", "flying"),
        (item, "flying", "acquired"),
        (item, "acquired", "acquired"),
    ]:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO status_changes (item_id, from_status, to_status) VALUES (?, ?, ?)",
                args,
            )
    with pytest.raises(sqlite3.IntegrityError):  # an item that does not exist
        db.execute(
            "INSERT INTO status_changes (item_id, from_status, to_status)"
            " VALUES (999, NULL, 'acquired')"
        )


def test_the_activity_log_text_matches_what_the_migration_reads(db, uid):
    # The upgrade rebuilds history by reading this text back, so the two must not drift apart.
    item = make_item(db, uid)
    items.change_status(db, uid, item, "diagnosing", expected_from="acquired")
    target = db.execute("SELECT target FROM activity WHERE action = 'status_changed'").fetchone()[0]
    assert re.fullmatch(r"R-\d{4}: [a-z_]+ -> [a-z_]+", target)
    assert target == "R-0001: acquired -> diagnosing"


# --- the consistency check ------------------------------------------------------------


def test_a_healthy_database_has_no_problems(db, uid):
    for _ in range(3):
        item = make_item(db, uid)
        items.change_status(db, uid, item, "diagnosing", expected_from="acquired")
    assert history.check_consistency(db) == []


def test_the_check_finds_each_kind_of_problem(db, uid):
    # Make everything through the app first. Raw edits come afterwards, because the app starts
    # its own transactions and cannot do so while a raw edit is still open.
    no_history = make_item(db, uid)
    wrong_start = make_item(db, uid)
    gap = make_item(db, uid)
    items.change_status(db, uid, gap, "diagnosing", expected_from="acquired")
    illegal = make_item(db, uid)

    db.execute("DELETE FROM status_changes WHERE item_id = ?", (no_history,))
    db.execute(
        "UPDATE status_changes SET to_status = 'diagnosing' WHERE item_id = ?", (wrong_start,)
    )
    db.execute("UPDATE items SET status = 'diagnosing' WHERE id = ?", (wrong_start,))
    db.execute(
        "INSERT INTO status_changes (item_id, from_status, to_status)"
        " VALUES (?, 'repaired', 'listed')",
        (gap,),
    )
    db.execute("UPDATE items SET status = 'listed' WHERE id = ?", (gap,))
    db.execute(
        "INSERT INTO status_changes (item_id, from_status, to_status)"
        " VALUES (?, 'acquired', 'sold')",
        (illegal,),
    )
    db.execute(
        "UPDATE items SET status = 'sold', sale_pence = 1, sold_on = '2026-12-02' WHERE id = ?",
        (illegal,),
    )
    db.commit()
    text = "\n".join(history.check_consistency(db))
    assert "no history at all" in text
    assert "does not start with the item being acquired" in text
    assert "so a move is missing" in text
    assert "which the flow does not allow" in text


# --- upgrading a database that already holds items ------------------------------------

OLD_ITEM = (
    "INSERT INTO items (id, name, acquired_on, created_by, item_ref, status, sale_pence, sold_on,"
    " created_at, updated_at) VALUES (?, 'x', '2026-11-01', 1, ?, ?, ?, ?, ?, ?)"
)


def activity(conn, target, user=1, when="2026-11-02T09:00:00Z", action="status_changed"):
    conn.execute(
        "INSERT INTO activity (user_id, action, target, created_at) VALUES (?, ?, ?, ?)",
        (user, action, target, when),
    )


@pytest.fixture
def old_database(tmp_path):
    """A database as it was before this upgrade, with some messy history in its activity log."""
    path = str(tmp_path / "old.db")
    db.migrate(path, target="0007")
    conn = db.connect(path)
    users.create_user(conn, "alice", "correct horse battery")
    users.create_user(conn, "bob", "another good passphrase")
    t = "2026-11-01T08:00:00Z"
    conn.execute(OLD_ITEM, (1, "202611010001", "repaired", None, None, t, "2026-11-04T12:00:00Z"))
    conn.execute(OLD_ITEM, (2, "202611010002", "acquired", None, None, t, t))
    conn.execute(
        OLD_ITEM, (3, "202611010003", "sold", 5000, "2026-11-09", t, "2026-11-09T15:00:00Z")
    )
    conn.execute(OLD_ITEM, (4, "202611010004", "diagnosing", None, None, t, "2026-11-06T10:00:00Z"))
    # Item 1: a normal run of moves, two of them by bob.
    activity(conn, "R-0001: acquired -> diagnosing", user=1, when="2026-11-02T09:00:00Z")
    activity(conn, "R-0001: diagnosing -> repaired", user=2, when="2026-11-04T12:00:00Z")
    # Item 3: the log is missing its last move, to listed and then sold.
    activity(conn, "R-0003: acquired -> diagnosing", when="2026-11-03T09:00:00Z")
    activity(conn, "R-0003: diagnosing -> repaired", when="2026-11-05T09:00:00Z")
    # Item 4: held for parts and resumed.
    activity(conn, "R-0004: acquired -> diagnosing", when="2026-11-02T10:00:00Z")
    activity(conn, "R-0004: diagnosing -> waiting_for_parts", when="2026-11-03T10:00:00Z")
    activity(conn, "R-0004: waiting_for_parts -> diagnosing", when="2026-11-06T10:00:00Z")
    # Lines that must be ignored, and must not stop the upgrade.
    activity(conn, "garbage")
    activity(conn, "")
    activity(conn, "R-9999: acquired -> diagnosing")  # no such item
    activity(conn, "R-0002: acquired -> flying")  # no such status
    activity(conn, "R-0002: flying -> diagnosing")
    activity(conn, "R-0002: acquired -> acquired")  # not a move
    activity(conn, "R-0002: acquired -> diagnosing", action="login")  # not a status change
    activity(conn, "RX-0002: acquired -> diagnosing")
    activity(conn, "R-abc: acquired -> diagnosing")
    activity(conn, "R-0002 acquired -> diagnosing")
    conn.commit()
    conn.close()
    return path


def after_upgrade(path):
    assert db.migrate(path, target="0008") == ["0008"]
    conn = db.connect(path)
    return conn


def rows(conn, item):
    return [
        (r["from_status"], r["to_status"], r["user_id"], r["created_at"])
        for r in conn.execute("SELECT * FROM status_changes WHERE item_id = ? ORDER BY id", (item,))
    ]


def test_an_upgrade_rebuilds_each_items_history_from_the_log(old_database):
    conn = after_upgrade(old_database)
    assert rows(conn, 1) == [
        (None, "acquired", 1, "2026-11-01T08:00:00Z"),
        ("acquired", "diagnosing", 1, "2026-11-02T09:00:00Z"),
        ("diagnosing", "repaired", 2, "2026-11-04T12:00:00Z"),  # bob's move keeps his name
    ]
    conn.close()


def test_an_item_with_no_log_lines_gets_just_a_starting_row(old_database):
    conn = after_upgrade(old_database)
    assert rows(conn, 2) == [(None, "acquired", 1, "2026-11-01T08:00:00Z")]
    conn.close()


def test_a_hold_and_resume_are_kept(old_database):
    conn = after_upgrade(old_database)
    assert [(a, b) for a, b, _, _ in rows(conn, 4)] == [
        (None, "acquired"),
        ("acquired", "diagnosing"),
        ("diagnosing", "waiting_for_parts"),
        ("waiting_for_parts", "diagnosing"),
    ]
    conn.close()


def test_a_missing_log_line_is_made_up_with_no_user_so_the_item_ends_in_the_right_place(
    old_database,
):
    conn = after_upgrade(old_database)
    last = rows(conn, 3)[-1]
    # Dated from the item's last change, and with nobody named, because nobody is on record.
    assert last == ("repaired", "sold", None, "2026-11-09T15:00:00Z")
    # The history now ends where the item is. It skipped the Listed stage, because the log did
    # not say, and the check says so, since the flow does not allow that jump.
    problems = history.check_consistency(conn)
    assert len(problems) == 1
    assert "202611010003" in problems[0] and "Repaired to Sold" in problems[0]
    conn.close()


def test_odd_log_lines_are_skipped_not_fatal(old_database):
    conn = after_upgrade(old_database)
    # None of the ignored lines became a move, and item 2 was untouched by all of them.
    assert conn.execute("SELECT COUNT(*) FROM status_changes WHERE item_id = 2").fetchone()[0] == 1
    assert (
        conn.execute("SELECT COUNT(*) FROM status_changes WHERE item_id = 9999").fetchone()[0] == 0
    )
    total = conn.execute("SELECT COUNT(*) FROM status_changes").fetchone()[0]
    # Item 1: 3 rows. Item 2: 1. Item 3: a starting row, 2 logged moves and 1 made up. Item 4: 4.
    assert total == 3 + 1 + 4 + 4
    conn.close()


def test_only_the_damaged_item_is_reported_and_search_still_works(old_database):
    conn = after_upgrade(old_database)
    problems = history.check_consistency(conn)
    assert [p.split()[0] for p in problems] == ["202611010003"]  # items 1, 2 and 4 are fine
    assert conn.execute("SELECT COUNT(*) FROM items_fts").fetchone()[0] == 4
    conn.close()


def test_a_log_with_a_missing_middle_is_reported_but_does_not_stop_the_upgrade(tmp_path):
    path = str(tmp_path / "gap.db")
    db.migrate(path, target="0007")
    conn = db.connect(path)
    users.create_user(conn, "alice", "correct horse battery")
    t = "2026-11-01T08:00:00Z"
    conn.execute(OLD_ITEM, (1, "202611010001", "listed", None, None, t, "2026-11-08T10:00:00Z"))
    activity(conn, "R-0001: acquired -> diagnosing")
    activity(conn, "R-0001: repaired -> listed")  # the move to repaired is missing
    conn.commit()
    conn.close()
    conn = after_upgrade(path)
    problems = history.check_consistency(conn)
    assert len(problems) == 1 and "a move is missing" in problems[0]
    conn.close()


def test_the_upgrade_can_be_run_on_an_empty_database(tmp_path):
    path = str(tmp_path / "empty.db")
    assert db.migrate(path, target="0008")[-1] == "0008"
    conn = db.connect(path)
    assert conn.execute("SELECT COUNT(*) FROM status_changes").fetchone()[0] == 0
    conn.close()


def test_real_activity_text_survives_the_upgrade(tmp_path):
    # The log written by the real code at the old version, read back by the upgrade.
    path = str(tmp_path / "real.db")
    db.migrate(path, target="0007")
    conn = db.connect(path)
    uid = users.create_user(conn, "alice", "correct horse battery")
    conn.execute(
        OLD_ITEM,
        (
            1,
            "202611010001",
            "diagnosing",
            None,
            None,
            "2026-11-01T08:00:00Z",
            "2026-11-02T09:00:00Z",
        ),
    )
    target = f"{items.item_code(1)}: acquired -> diagnosing"
    conn.execute(
        "INSERT INTO activity (user_id, action, target) VALUES (?, 'status_changed', ?)",
        (uid, target),
    )
    conn.commit()
    conn.close()
    conn = after_upgrade(path)
    assert [(a, b) for a, b, _, _ in rows(conn, 1)] == [
        (None, "acquired"),
        ("acquired", "diagnosing"),
    ]
    conn.close()

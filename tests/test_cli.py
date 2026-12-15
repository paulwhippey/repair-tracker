from werkzeug.security import check_password_hash


def _stored_hash(db, username):
    return db.execute("SELECT password_hash FROM users WHERE username = ?", (username,)).fetchone()[
        0
    ]


def test_create_user_command_prompts_for_password(app, db):
    runner = app.test_cli_runner()
    result = runner.invoke(args=["create-user", "dave"], input="a long enough password\n" * 2)
    assert result.exit_code == 0
    assert "Created user dave" in result.output
    # Check the password that was stored really is the one that was typed.
    assert check_password_hash(_stored_hash(db, "dave"), "a long enough password")


def test_create_user_command_reads_password_from_stdin(app, db):
    runner = app.test_cli_runner()
    result = runner.invoke(
        args=["create-user", "--password-stdin", "dave"], input="piped password!\n"
    )
    assert result.exit_code == 0
    assert check_password_hash(_stored_hash(db, "dave"), "piped password!")


def test_create_user_command_reports_short_password(app, db):
    runner = app.test_cli_runner()
    result = runner.invoke(args=["create-user", "dave"], input="short\nshort\n")
    assert result.exit_code != 0
    assert "at least 12" in result.output
    assert db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0


def _make_item(db):
    from repair_tracker import items, users

    uid = users.create_user(db, "alice", "correct horse battery")
    return uid, items.create_item(
        db,
        uid,
        {"make": "Marantz", "model": "2270", "fault": "", "purchase_pence": 0, "fees_pence": 0,
         "acquired_on": "2026-12-01"},
    )  # fmt: skip


def test_check_history_command_passes_on_a_good_database(app, db):
    from repair_tracker import items

    uid, item = _make_item(db)
    items.change_status(db, uid, item, "diagnosing", expected_from="acquired")
    result = app.test_cli_runner().invoke(args=["check-history"])
    assert result.exit_code == 0
    assert "Status histories are consistent." in result.output


def test_check_history_command_reports_a_mismatch(app, db):
    _make_item(db)
    db.execute("UPDATE items SET status = 'repaired'")
    db.commit()
    result = app.test_cli_runner().invoke(args=["check-history"])
    assert result.exit_code != 0
    assert "history ends at Acquired but the item is Repaired" in result.output
    assert "1 problem(s) found." in result.output

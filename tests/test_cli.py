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

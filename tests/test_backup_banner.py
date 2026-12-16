import json
from datetime import UTC, datetime, timedelta

import pytest
from conftest import log_in

from repair_tracker import backup, create_app, users
from repair_tracker.db import connect


def app_with_status(tmp_path, status=None, stale_days=30):
    path = tmp_path / "status.json"
    if status is not None:
        path.write_text(json.dumps(status) if isinstance(status, dict) else status)
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "k",
            "DATABASE": str(tmp_path / "x.db"),
            "UPLOAD_DIR": str(tmp_path / "up"),
            "BACKUP_STATUS_FILE": str(path),
            "BACKUP_STALE_DAYS": stale_days,
        },
        instance_path=str(tmp_path / "instance"),
    )
    conn = connect(app.config["DATABASE"])
    users.create_user(conn, "alice", "correct horse battery")
    conn.close()
    return app


def stamp(days_ago=0):
    return (datetime.now(UTC) - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_a_failed_backup_shows_a_warning_on_every_page(tmp_path):
    app = app_with_status(
        tmp_path, {"ok": False, "when": stamp(), "message": "The backup stick was not found."}
    )
    client = app.test_client()
    log_in(client)
    for url in ("/reports", "/items", "/stock", "/documents", "/search"):
        html = client.get(url).get_data(as_text=True)
        assert "The last backup needs attention: The backup stick was not found." in html, url
        assert 'class="flash error banner"' in html, url


def test_a_good_recent_backup_shows_nothing(tmp_path):
    app = app_with_status(tmp_path, {"ok": True, "when": stamp(2), "message": "fine"})
    client = app.test_client()
    log_in(client)
    assert "banner" not in client.get("/items").get_data(as_text=True)


def test_an_overdue_backup_shows_a_warning(tmp_path):
    app = app_with_status(tmp_path, {"ok": True, "when": stamp(40), "message": "fine"})
    client = app.test_client()
    log_in(client)
    assert "No backup has been made for 40 days." in client.get("/items").get_data(as_text=True)


def test_no_status_file_shows_nothing(tmp_path):
    client = app_with_status(tmp_path).test_client()
    log_in(client)
    assert "banner" not in client.get("/items").get_data(as_text=True)


def test_the_warning_is_not_shown_on_the_sign_in_page(tmp_path):
    app = app_with_status(tmp_path, {"ok": False, "when": stamp(), "message": "failed"})
    assert "banner" not in app.test_client().get("/login").get_data(as_text=True)


def test_an_unreadable_status_file_shows_a_warning(tmp_path):
    client = app_with_status(tmp_path, "{ nonsense").test_client()
    log_in(client)
    assert "status file cannot be read" in client.get("/items").get_data(as_text=True)


def test_markup_in_the_message_is_shown_as_text(tmp_path):
    app = app_with_status(
        tmp_path, {"ok": False, "when": stamp(), "message": "<script>alert(1)</script>"}
    )
    client = app.test_client()
    log_in(client)
    html = client.get("/items").get_data(as_text=True)
    assert "<script>alert(1)" not in html
    assert "&lt;script&gt;" in html


@pytest.mark.parametrize("ok", [True, False])
def test_what_the_backup_tool_writes_is_what_the_app_reads(tmp_path, ok):
    data = tmp_path / "data"
    data.mkdir()
    backup.write_status(data, ok, "Something happened.")
    app = app_with_status(tmp_path)
    app.config["BACKUP_STATUS_FILE"] = str(data / backup.STATUS_NAME)
    client = app.test_client()
    log_in(client)
    shown = "Something happened." in client.get("/items").get_data(as_text=True)
    assert shown is (not ok)

import re

import pytest

from repair_tracker import create_app, users
from repair_tracker.db import connect

PASSWORD = "correct horse battery"


@pytest.fixture(autouse=True)
def _ignore_the_hosts_settings(monkeypatch):
    """The app reads some settings from the environment. A test must not depend on whatever
    happens to be set where it is run, such as on the host itself."""
    for name in (
        "REPAIR_TRACKER_INSTANCE",
        "REPAIR_TRACKER_BASE_URL",
        "REPAIR_TRACKER_HTTPS",
        "REPAIR_TRACKER_HSTS_SECONDS",
        "REPAIR_TRACKER_SECRET_KEY",
        "REPAIR_TRACKER_BACKUP_CONF",
    ):
        monkeypatch.delenv(name, raising=False)
    # The warning banner reads the real disk, which could be nearly full where tests run.
    monkeypatch.setenv("REPAIR_TRACKER_HOST_BANNER", "0")


@pytest.fixture
def app(tmp_path):
    # A file in a temporary folder, not ":memory:". Each web request opens its own database
    # connection, and separate connections to ":memory:" would each see an empty database.
    return create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret-key",
            "DATABASE": str(tmp_path / "test.db"),
            "UPLOAD_DIR": str(tmp_path / "uploads"),
        },
        instance_path=str(tmp_path / "instance"),
    )


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def db(app):
    """A direct database connection, for setting up and checking data."""
    conn = connect(app.config["DATABASE"])
    yield conn
    conn.close()


@pytest.fixture
def user(db):
    users.create_user(db, "alice", PASSWORD)
    return "alice"


def get_csrf_token(client, path="/login") -> str:
    html = client.get(path).get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def log_in(client, username="alice", password=PASSWORD, **extra):
    token = get_csrf_token(client)
    data = {"username": username, "password": password, "csrf_token": token}
    return client.post("/login", data=data, **extra)

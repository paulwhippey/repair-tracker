import stat

import pytest
from conftest import PASSWORD, get_csrf_token, log_in

from repair_tracker import create_app


def test_anonymous_visitor_is_sent_to_login(client):
    response = client.get("/")
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]


def test_login_page_loads(client):
    assert client.get("/login").status_code == 200


def test_successful_login_shows_the_items_list(client, user):
    response = log_in(client)
    assert response.status_code == 302
    page = client.get("/", follow_redirects=True)
    assert page.status_code == 200
    assert "<h1>Items</h1>" in page.get_data(as_text=True)


def test_wrong_password_is_refused(client, user):
    response = log_in(client, password="not the password")
    assert response.status_code == 200
    assert "Incorrect username or password" in response.get_data(as_text=True)
    assert client.get("/").status_code == 302


def test_unknown_user_gets_the_same_message(client, user):
    unknown = log_in(client, username="nobody").get_data(as_text=True)
    wrong = log_in(client, password="not the password").get_data(as_text=True)
    assert "Incorrect username or password" in unknown
    assert "Incorrect username or password" in wrong


def test_post_without_csrf_token_is_rejected(client, user):
    response = client.post("/login", data={"username": "alice", "password": PASSWORD})
    assert response.status_code == 400


def test_post_with_wrong_csrf_token_is_rejected(client, user):
    get_csrf_token(client)
    data = {"username": "alice", "password": PASSWORD, "csrf_token": "forged"}
    assert client.post("/login", data=data).status_code == 400


def test_account_locks_after_repeated_failures(client, user):
    for _ in range(5):
        log_in(client, password="wrong")
    # Even the correct password is refused while the account is locked.
    response = log_in(client)
    assert response.status_code == 429
    assert client.get("/").status_code == 302


def test_old_failures_do_not_lock_the_account(client, user, db):
    db.executemany(
        "INSERT INTO login_failures (username, attempted_at) VALUES ('alice', ?)",
        [("2000-01-01T00:00:00Z",)] * 5,
    )
    db.commit()
    assert log_in(client).status_code == 302


def test_lockout_is_per_user(client, user, db):
    from repair_tracker import users

    users.create_user(db, "bob", PASSWORD)
    for _ in range(5):
        log_in(client, password="wrong")
    assert log_in(client, username="bob").status_code == 302


def test_successful_login_clears_earlier_failures(client, user, db):
    for _ in range(3):
        log_in(client, password="wrong")
    log_in(client)
    assert db.execute("SELECT COUNT(*) FROM login_failures").fetchone()[0] == 0


def test_logout_ends_the_session(client, user):
    log_in(client)
    token = get_csrf_token(client, "/items")
    assert client.post("/logout", data={"csrf_token": token}).status_code == 302
    assert client.get("/").status_code == 302


def test_logout_needs_post(client, user):
    log_in(client)
    assert client.get("/logout").status_code == 405


def test_logout_without_csrf_token_is_rejected(client, user):
    log_in(client)
    assert client.post("/logout").status_code == 400
    assert client.get("/items").status_code == 200


def test_login_and_logout_are_logged(client, user, db):
    log_in(client)
    token = get_csrf_token(client, "/items")
    client.post("/logout", data={"csrf_token": token})
    actions = [r[0] for r in db.execute("SELECT action FROM activity ORDER BY id")]
    assert actions == ["user_created", "login", "logout"]


def test_redirect_after_login_stays_on_this_site(app, user):
    for bad in ["//evil.example", "https://evil.example", "javascript:alert(1)"]:
        # A fresh client each time, because a successful login clears the session,
        # including the CSRF token the next attempt would need.
        client = app.test_client()
        token = get_csrf_token(client)
        data = {"username": "alice", "password": PASSWORD, "csrf_token": token}
        response = client.post(f"/login?next={bad}", data=data)
        assert response.headers["Location"] == "/items"


def test_redirect_after_login_follows_local_path(client, user):
    token = get_csrf_token(client)
    data = {"username": "alice", "password": PASSWORD, "csrf_token": token}
    response = client.post("/login?next=/login", data=data)
    assert response.headers["Location"] == "/login"


def test_security_headers_are_set(client):
    headers = client.get("/login").headers
    assert "default-src 'self'" in headers["Content-Security-Policy"]
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["X-Frame-Options"] == "DENY"
    assert headers["Cache-Control"] == "no-store"


def test_session_cookie_flags(client, user):
    response = log_in(client)
    cookie = next(c for c in response.headers.getlist("Set-Cookie") if c.startswith("session="))
    assert "HttpOnly" in cookie
    assert "SameSite=Lax" in cookie


def test_deleted_user_is_logged_out(client, user, db):
    log_in(client)
    db.execute("DELETE FROM activity")
    db.execute("DELETE FROM users")
    db.commit()
    assert client.get("/").status_code == 302


def test_secret_key_file_is_created_private_and_reused(tmp_path, monkeypatch):
    monkeypatch.delenv("REPAIR_TRACKER_SECRET_KEY", raising=False)
    config = {"TESTING": True, "DATABASE": str(tmp_path / "x.db")}
    first = create_app(config, instance_path=str(tmp_path / "instance"))
    key_file = tmp_path / "instance" / "secret_key"
    assert stat.S_IMODE(key_file.stat().st_mode) == 0o600
    # A restart must use the same key, or everyone would be signed out.
    second = create_app(config, instance_path=str(tmp_path / "instance"))
    assert first.config["SECRET_KEY"] == second.config["SECRET_KEY"]
    assert len(first.config["SECRET_KEY"]) == 64


def test_secret_key_can_come_from_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("REPAIR_TRACKER_SECRET_KEY", "from-the-environment")
    app = create_app(
        {"TESTING": True, "DATABASE": str(tmp_path / "x.db")}, instance_path=str(tmp_path / "i")
    )
    assert app.config["SECRET_KEY"] == "from-the-environment"


# --- where sign-in lands --------------------------------------------------------------


def test_signing_in_lands_on_the_items_list(client, user):
    response = log_in(client)
    assert response.status_code == 302
    assert response.headers["Location"] == "/items"
    assert "Items" in client.get(response.headers["Location"]).get_data(as_text=True)


def test_the_bare_address_while_signed_out_still_ends_at_the_items_list(client, user):
    # Opening the site's address sends you to sign in, remembering "/" as the way back.
    first = client.get("/")
    assert first.headers["Location"] == "/login?next=/"
    token = get_csrf_token(client, "/login")
    response = client.post(
        "/login?next=/", data={"username": "alice", "password": PASSWORD, "csrf_token": token}
    )
    assert response.headers["Location"] == "/items"


@pytest.mark.parametrize("nxt", ["/", "/?x=1", "", "//evil.example", "https://evil.example"])
def test_next_values_that_mean_no_particular_page_land_on_the_items_list(client, user, nxt):
    token = get_csrf_token(client)
    data = {"username": "alice", "password": PASSWORD, "csrf_token": token}
    response = client.post(f"/login?next={nxt}", data=data)
    assert response.headers["Location"] == "/items"


@pytest.mark.parametrize("nxt", ["/stock", "/documents", "/items/1", "/go/R-0001", "/search?q=x"])
def test_a_particular_page_on_this_site_is_still_where_you_go_after_signing_in(client, user, nxt):
    token = get_csrf_token(client)
    data = {"username": "alice", "password": PASSWORD, "csrf_token": token}
    response = client.post(f"/login?next={nxt}", data=data)
    assert response.headers["Location"] == nxt


def test_the_home_address_opens_the_items_list_for_a_signed_in_user(client, user):
    log_in(client)
    response = client.get("/")
    assert response.status_code == 302
    assert response.headers["Location"] == "/items"
    assert "<h1>Reports</h1>" in client.get("/reports").get_data(as_text=True)


def test_there_is_no_brand_link_in_the_header(client, user):
    log_in(client)
    assert 'class="brand"' not in client.get("/items").get_data(as_text=True)

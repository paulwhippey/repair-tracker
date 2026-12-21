"""HTTPS: the app behind Caddy. The secure cookie, believing the proxy about the scheme, the
HSTS header, and the Config page's help with trusting the certificate."""

import re

import pytest
from conftest import PASSWORD, log_in

from repair_tracker import create_app, users
from repair_tracker.db import connect

SECURE = "https://ronalson.local"


def make_app(tmp_path, **config):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "k",
            "DATABASE": str(tmp_path / "x.db"),
            "UPLOAD_DIR": str(tmp_path / "up"),
            "HOST_BANNER": False,
            **config,
        },
        instance_path=str(tmp_path / "instance"),
    )
    conn = connect(app.config["DATABASE"])
    users.create_user(conn, "alice", PASSWORD)
    conn.close()
    return app


def token_from(client, base_url):
    """The sign-in form's token, fetched the way the browser would (over the same scheme)."""
    html = client.get("/login", base_url=base_url).get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def sign_in(client, base_url=SECURE):
    token = token_from(client, base_url)
    return client.post(
        "/login",
        data={"username": "alice", "password": PASSWORD, "csrf_token": token},
        base_url=base_url,
    )


def secure_client(app):
    client = app.test_client()
    assert sign_in(client).status_code == 302
    return client


PROXIED = {"X-Forwarded-Proto": "https"}


def hsts(response):
    return response.headers.get("Strict-Transport-Security")


# --- switching it on ------------------------------------------------------------------


def test_it_is_off_by_default_and_the_cookie_is_not_marked_secure(tmp_path):
    app = make_app(tmp_path)
    assert app.config["HTTPS"] is False and app.config["SESSION_COOKIE_SECURE"] is False
    response = sign_in(app.test_client(), "http://localhost")
    cookie = next(c for c in response.headers.getlist("Set-Cookie") if c.startswith("session="))
    assert "Secure" not in cookie and "HttpOnly" in cookie and "SameSite=Lax" in cookie


def test_the_environment_setting_turns_it_on(tmp_path, monkeypatch):
    monkeypatch.setenv("REPAIR_TRACKER_HTTPS", "1")
    app = make_app(tmp_path)
    assert app.config["HTTPS"] is True and app.config["SESSION_COOKIE_SECURE"] is True


@pytest.mark.parametrize("value", ["0", "", "true", "yes", "2"])
def test_only_exactly_1_turns_it_on(tmp_path, monkeypatch, value):
    monkeypatch.setenv("REPAIR_TRACKER_HTTPS", value)
    assert make_app(tmp_path).config["HTTPS"] is False


def test_turning_https_on_always_makes_the_cookie_secure(tmp_path):
    app = make_app(tmp_path, HTTPS=True)
    assert app.config["SESSION_COOKIE_SECURE"] is True


def test_with_https_on_the_session_cookie_is_secure_httponly_and_samesite(tmp_path):
    app = make_app(tmp_path, HTTPS=True)
    response = sign_in(app.test_client())
    cookie = next(c for c in response.headers.getlist("Set-Cookie") if c.startswith("session="))
    assert "Secure" in cookie and "HttpOnly" in cookie and "SameSite=Lax" in cookie


def test_the_redirect_after_signing_in_stays_on_the_same_site(tmp_path):
    app = make_app(tmp_path, HTTPS=True)
    assert sign_in(app.test_client()).headers["Location"] == "/items"


# --- believing the proxy --------------------------------------------------------------


def config_page(client, **kwargs):
    return client.get("/config", **kwargs).get_data(as_text=True)


def signed_in_cookie(app):
    """The session cookie from signing in over HTTPS, to send by hand."""
    response = sign_in(app.test_client())
    cookie = next(c for c in response.headers.getlist("Set-Cookie") if c.startswith("session="))
    return cookie.split(";")[0]


def as_caddy_sends_it(app, cookie, url="/config", **headers):
    """A request as the app sees it from Caddy: plain HTTP on this host, plus its headers. The
    browser's cookie comes with it, because the browser used HTTPS to reach Caddy."""
    client = app.test_client()
    # Set by hand, because the test client would not send a Secure cookie over plain HTTP.
    client.set_cookie("session", cookie.split("=", 1)[1], domain="localhost")
    return client.get(url, headers=headers)


def test_the_app_believes_the_proxy_about_https_when_it_is_on(tmp_path):
    app = make_app(tmp_path, HTTPS=True)
    html = as_caddy_sends_it(app, signed_in_cookie(app), **PROXIED).get_data(as_text=True)
    assert "This page was loaded over HTTPS" in html and "plain HTTP" not in html


def test_without_the_header_the_page_is_plain_http(tmp_path):
    app = make_app(tmp_path, HTTPS=True)
    html = as_caddy_sends_it(app, signed_in_cookie(app)).get_data(as_text=True)
    assert "This page was loaded over plain HTTP" in html


def test_a_proxy_that_says_http_is_believed_too(tmp_path):
    app = make_app(tmp_path, HTTPS=True)
    cookie = signed_in_cookie(app)
    html = as_caddy_sends_it(app, cookie, **{"X-Forwarded-Proto": "http"}).get_data(as_text=True)
    assert "plain HTTP" in html


def test_when_https_is_off_the_header_is_ignored_because_nothing_trusted_it(tmp_path):
    app = make_app(tmp_path)  # a copy not behind Caddy, which anyone can send headers to
    client = app.test_client()
    log_in(client)
    html = config_page(client, headers=PROXIED)
    assert "This page was loaded over plain HTTP" in html
    assert "loaded over HTTPS" not in html


def test_only_the_scheme_is_believed_not_the_host_or_the_address(tmp_path):
    app = make_app(tmp_path, HTTPS=True)
    response = as_caddy_sends_it(
        app,
        signed_in_cookie(app),
        **PROXIED,
        **{
            "X-Forwarded-Host": "evil.example",
            "X-Forwarded-For": "6.6.6.6",
        },
    )
    html = response.get_data(as_text=True)
    assert "loaded over HTTPS" in html
    assert "evil.example" not in html and "<strong>localhost</strong>" in html


def test_hsts_follows_the_scheme_the_proxy_reports(tmp_path):
    app = make_app(tmp_path, HTTPS=True)
    cookie = signed_in_cookie(app)
    assert hsts(as_caddy_sends_it(app, cookie, "/items", **PROXIED)) == "max-age=604800"
    assert hsts(as_caddy_sends_it(app, cookie, "/items")) is None


# --- HSTS -----------------------------------------------------------------------------


def test_hsts_is_sent_over_https_for_a_week_by_default(tmp_path):
    client = secure_client(make_app(tmp_path, HTTPS=True))
    assert hsts(client.get("/items", base_url=SECURE)) == "max-age=604800"


def test_hsts_is_sent_on_every_kind_of_response(tmp_path):
    app = make_app(tmp_path, HTTPS=True)
    client = secure_client(app)
    for url in ("/items", "/login", "/nothing-here", "/static/style.css", "/reports?year=1999"):
        assert hsts(client.get(url, base_url=SECURE)), url
    anonymous = app.test_client()
    assert hsts(anonymous.get("/items", base_url=SECURE))  # even the redirect to sign in


def test_hsts_is_not_sent_over_plain_http_or_when_https_is_off(tmp_path):
    on = make_app(tmp_path / "a", HTTPS=True)
    assert hsts(on.test_client().get("/login", base_url="http://localhost")) is None
    off = make_app(tmp_path / "b")
    assert hsts(off.test_client().get("/login", base_url=SECURE)) is None
    assert hsts(off.test_client().get("/login", headers=PROXIED)) is None


def test_the_hsts_time_can_be_changed_or_switched_off(tmp_path):
    longer = make_app(tmp_path / "a", HTTPS=True, HSTS_SECONDS=31536000)
    assert hsts(longer.test_client().get("/login", base_url=SECURE)) == "max-age=31536000"
    none = make_app(tmp_path / "b", HTTPS=True, HSTS_SECONDS=0)
    assert hsts(none.test_client().get("/login", base_url=SECURE)) is None


def test_hsts_does_not_include_subdomains_or_preload(tmp_path):
    value = hsts(make_app(tmp_path, HTTPS=True).test_client().get("/login", base_url=SECURE))
    assert "includeSubDomains" not in value and "preload" not in value


@pytest.mark.parametrize(
    ("text", "expected"),
    [("0", 0), ("86400", 86400), ("63072000", 63072000), ("", 604800), ("  ", 604800)],
)
def test_the_hsts_environment_setting(tmp_path, monkeypatch, text, expected):
    monkeypatch.setenv("REPAIR_TRACKER_HSTS_SECONDS", text)
    assert make_app(tmp_path).config["HSTS_SECONDS"] == expected


@pytest.mark.parametrize("text", ["-1", "63072001", "abc", "1.5", "a week"])
def test_a_bad_hsts_setting_stops_the_app_with_a_clear_message(tmp_path, monkeypatch, text):
    monkeypatch.setenv("REPAIR_TRACKER_HSTS_SECONDS", text)
    with pytest.raises(RuntimeError, match="REPAIR_TRACKER_HSTS_SECONDS must be a whole number"):
        make_app(tmp_path)


def test_the_other_security_headers_are_still_there_over_https(tmp_path):
    headers = secure_client(make_app(tmp_path, HTTPS=True)).get("/login", base_url=SECURE).headers
    assert headers["X-Frame-Options"] == "DENY" and headers["X-Content-Type-Options"] == "nosniff"
    assert "default-src 'self'" in headers["Content-Security-Policy"]
    assert headers["Cache-Control"] == "no-store"


# --- the Config page ------------------------------------------------------------------

PEM = b"-----BEGIN CERTIFICATE-----\nMIIBfake\n-----END CERTIFICATE-----\n"


def put_certificate(app, data=PEM):
    from pathlib import Path

    folder = Path(app.config["DATABASE"]).parent / "https"
    folder.mkdir(exist_ok=True)
    (folder / "root.crt").write_bytes(data)


def test_without_https_the_page_warns_and_points_at_the_install_guide(tmp_path):
    app = make_app(tmp_path)
    client = app.test_client()
    log_in(client)
    html = config_page(client)
    assert "<h2>Secure connection</h2>" in html
    assert "plain HTTP" in html and "install guide explains how to turn on HTTPS" in html
    assert "Download the certificate" not in html and "Firefox" not in html


def test_with_https_the_page_says_so_and_names_the_host(tmp_path):
    client = secure_client(make_app(tmp_path, HTTPS=True))
    html = config_page(client, base_url=SECURE)
    assert "loaded over HTTPS, from <strong>ronalson.local</strong>" in html


def test_the_certificate_can_be_downloaded_with_steps_for_firefox_and_a_mac(tmp_path):
    app = make_app(tmp_path, HTTPS=True)
    put_certificate(app)
    client = secure_client(app)
    html = config_page(client, base_url=SECURE)
    assert 'href="/config/certificate"' in html and "Download the certificate" in html
    assert "Trust this CA to identify websites" in html and "Authorities" in html
    assert "Keychain Access" in html and "Always Trust" in html
    response = client.get("/config/certificate", base_url=SECURE)
    assert response.status_code == 200 and response.data == PEM
    assert response.mimetype == "application/x-x509-ca-cert"
    assert (
        response.headers["Content-Disposition"] == 'attachment; filename="repair-tracker-root.crt"'
    )
    assert response.headers["X-Content-Type-Options"] == "nosniff"


def test_before_the_certificate_has_been_copied_the_page_says_where_to_find_it(tmp_path):
    app = make_app(tmp_path, HTTPS=True)
    client = secure_client(app)
    html = config_page(client, base_url=SECURE)
    assert "not available yet" in html and "Download the certificate" not in html
    assert "/var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt" in html
    assert client.get("/config/certificate", base_url=SECURE).status_code == 404


@pytest.mark.parametrize(
    "data",
    [b"", b"just text", b"-----BEGIN PRIVATE KEY-----\nxx\n-----END PRIVATE KEY-----\n",
     b"<html><script>alert(1)</script></html>", PEM + b"x" * 30000,
     b"-----BEGIN CERTIFICATE-----\nno end",
     b"-----BEGIN CERTIFICATE-----\n" + b"A" * 30000 + b"\n-----END CERTIFICATE-----\n",
     b"-----BEGIN CERTIFICATE-----\n-----END CERTIFICATE-----\n<script>alert(1)</script>"],
)  # fmt: skip
def test_only_something_that_is_plainly_a_certificate_is_ever_served(tmp_path, data):
    app = make_app(tmp_path, HTTPS=True)
    put_certificate(app, data)
    client = secure_client(app)
    assert client.get("/config/certificate", base_url=SECURE).status_code == 404
    assert "Download the certificate" not in config_page(client, base_url=SECURE)


def test_a_certificate_with_blank_lines_round_the_edges_is_fine(tmp_path):
    app = make_app(tmp_path, HTTPS=True)
    put_certificate(app, b"\n\n" + PEM + b"\n\n")
    client = secure_client(app)
    assert client.get("/config/certificate", base_url=SECURE).status_code == 200


def test_the_certificate_needs_a_login(tmp_path):
    app = make_app(tmp_path, HTTPS=True)
    put_certificate(app)
    response = app.test_client().get("/config/certificate", base_url=SECURE)
    assert response.status_code == 302 and "/login" in response.headers["Location"]


def test_the_certificate_is_not_offered_when_https_is_off_even_if_the_file_is_there(tmp_path):
    app = make_app(tmp_path)
    put_certificate(app)
    client = app.test_client()
    log_in(client)
    assert "Download the certificate" not in config_page(client)


def test_the_warning_about_trusting_only_your_own_computers_is_on_the_page(tmp_path):
    app = make_app(tmp_path, HTTPS=True)
    put_certificate(app)
    html = config_page(secure_client(app), base_url=SECURE)
    assert "Only trust it on your own computers" in html

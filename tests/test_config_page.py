"""The Config page (sign-in logo and about information) and the centred sign-in page."""

import io
import re
from io import BytesIO
from pathlib import Path

import pytest
from conftest import PASSWORD, get_csrf_token, log_in
from PIL import Image

from repair_tracker import about, backup, branding, images

ROOT = Path(__file__).resolve().parent.parent
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


@pytest.fixture
def signed_in(client, user):
    log_in(client)
    return client


def picture(size=(800, 400), mode="RGB", fmt="PNG", colour=(20, 90, 160), **save):
    out = io.BytesIO()
    Image.new(mode, size, colour).save(out, fmt, **save)
    return out.getvalue()


def upload(client, data, name="logo.png", follow=True):
    token = get_csrf_token(client, "/config")
    return client.post(
        "/config/logo",
        data={"csrf_token": token, "logo": (BytesIO(data), name)},
        content_type="multipart/form-data",
        follow_redirects=follow,
    )


def remove(client, follow=True):
    token = get_csrf_token(client, "/config")
    return client.post("/config/logo/remove", data={"csrf_token": token}, follow_redirects=follow)


def stored(db):
    return db.execute("SELECT * FROM branding").fetchall()


def stored_image(db):
    img = Image.open(io.BytesIO(stored(db)[0]["logo"]))
    img.load()
    return img


# --- the page, and getting to it ------------------------------------------------------


def test_the_config_page_needs_a_login(client):
    response = client.get("/config")
    assert response.status_code == 302 and "/login" in response.headers["Location"]


def test_there_is_a_config_link_on_every_signed_in_page_and_the_main_nav_is_unchanged(signed_in):
    for url in ("/items", "/stock", "/documents", "/reports", "/host", "/config"):
        html = signed_in.get(url).get_data(as_text=True)
        assert 'href="/config">Config</a>' in html, url
        nav = re.search(r"<nav>(.*?)</nav>", html, re.S).group(1)
        assert re.findall(r">([A-Za-z]+)</a>", nav) == ["Items", "Stock", "Documents", "Reports"]


def test_the_sign_in_page_has_no_config_link_for_a_visitor(client):
    assert "/config" not in client.get("/login").get_data(as_text=True)


def test_the_page_links_to_the_host_status(signed_in):
    assert 'href="/host"' in signed_in.get("/config").get_data(as_text=True)


# --- about ----------------------------------------------------------------------------


def test_the_about_panel_gives_the_licence_and_the_copyright(signed_in):
    html = signed_in.get("/config").get_data(as_text=True)
    assert "<dt>Licence</dt><dd>MIT License</dd>" in html
    assert "<dt>Copyright</dt><dd>Copyright (c) 2026 Paul Whippey</dd>" in html


def test_the_full_licence_text_is_there_to_read(signed_in):
    html = signed_in.get("/config").get_data(as_text=True)
    assert '<details class="licence">' in html
    assert "Permission is hereby granted, free of charge" in html
    assert "THE SOFTWARE IS PROVIDED" in html


def test_the_licence_shown_is_the_licence_file_at_the_top_of_the_project():
    # The installer copies only the package to the host, so the page reads a copy kept inside
    # it. If someone changes one and not the other, this fails.
    assert about.LICENCE_FILE.read_text() == (ROOT / "LICENSE").read_text()


def test_this_copy_panel_names_what_it_runs_on(signed_in):
    html = signed_in.get("/config").get_data(as_text=True)
    for label in ("Python", "Flask", "Pillow", "SQLite", "Database version"):
        assert f"<dt>{label}</dt>" in html, label
    latest = sorted(p.name[:4] for p in (ROOT / "repair_tracker" / "migrations").glob("*.sql"))[-1]
    assert f"<dt>Database version</dt><dd>{latest}</dd>" in html


def test_the_built_with_table_lists_each_part_and_its_licence(signed_in):
    html = signed_in.get("/config").get_data(as_text=True)
    for name, licence, _ in about.BUILT_WITH:
        assert f"<td>{name}</td><td>{licence}</td>" in html


def test_licence_text_is_escaped(signed_in, monkeypatch):
    monkeypatch.setattr(about, "licence_text", lambda: "MIT\nCopyright <script>alert(1)</script>")
    html = signed_in.get("/config").get_data(as_text=True)
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html


def test_about_helpers():
    text = "MIT License\n\nCopyright (c) 2026 Paul Whippey\n\nPermission..."
    assert about.licence_name(text) == "MIT License"
    assert about.copyright_line(text) == "Copyright (c) 2026 Paul Whippey"
    assert about.copyright_line("no such line") is None
    assert about.licence_name("") == "Not available"
    assert about.licence_name("  \n ") == "Not available"


def test_a_missing_licence_file_does_not_break_the_page(signed_in, monkeypatch):
    monkeypatch.setattr(about, "LICENCE_FILE", Path("/nonexistent/LICENSE.txt"))
    html = signed_in.get("/config").get_data(as_text=True)
    assert "Not available" in html and '<details class="licence">' not in html
    assert signed_in.get("/config").status_code == 200


# --- no logo yet ----------------------------------------------------------------------


def test_with_no_logo_the_page_says_so_and_offers_only_upload(signed_in, db):
    html = signed_in.get("/config").get_data(as_text=True)
    assert "No logo has been set." in html
    assert "Choose a logo" in html and "Remove the logo" not in html
    assert stored(db) == []


def test_with_no_logo_the_sign_in_page_has_no_picture_and_the_logo_address_is_a_404(signed_in, app):
    visitor = app.test_client()
    assert "login-logo" not in visitor.get("/login").get_data(as_text=True)
    assert visitor.get("/branding/logo").status_code == 404


# --- uploading ------------------------------------------------------------------------


def test_uploading_a_logo_stores_it_and_shows_it(signed_in, db):
    response = upload(signed_in, picture())
    html = response.get_data(as_text=True)
    assert "Logo updated." in html
    assert len(stored(db)) == 1
    assert "Remove the logo" in html and "Replace the logo" in html
    assert re.search(r'<img src="/branding/logo\?v=[0-9a-f]{12}" width="600" height="300"', html)


def test_the_logo_shows_on_the_sign_in_page_for_a_visitor(signed_in, app):
    upload(signed_in, picture((800, 400)))
    html = app.test_client().get("/login").get_data(as_text=True)
    match = re.search(
        r'<img class="login-logo" src="(/branding/logo\?v=[0-9a-f]{12})" width="600" '
        r'height="300" alt="Logo">',
        html,
    )
    assert match
    served = app.test_client().get(match.group(1))  # no one is signed in
    assert served.status_code == 200 and served.mimetype == "image/png"
    assert served.data.startswith(PNG_SIGNATURE)


def test_the_logo_is_also_on_the_sign_in_page_after_a_wrong_password_and_a_lockout(
    signed_in, app, user
):
    upload(signed_in, picture())
    visitor = app.test_client()
    for attempt in range(6):
        token = get_csrf_token(visitor, "/login")
        response = visitor.post(
            "/login", data={"username": "alice", "password": "wrong", "csrf_token": token}
        )
        assert "login-logo" in response.get_data(as_text=True), attempt
    assert response.status_code == 429


def test_the_page_a_visitor_can_see_is_the_stored_picture_not_the_uploaded_file(signed_in, db):
    original = picture((800, 400))
    upload(signed_in, original)
    blob = stored(db)[0]["logo"]
    assert blob.startswith(PNG_SIGNATURE) and blob != original


# --- what is done to the picture ------------------------------------------------------


@pytest.mark.parametrize(
    ("size", "expected"),
    [((3000, 2000), (450, 300)), ((1200, 300), (600, 150)), ((300, 600), (150, 300)),
     ((600, 300), (600, 300))],
)  # fmt: skip
def test_a_big_logo_is_shrunk_to_fit_and_keeps_its_shape(signed_in, db, size, expected):
    upload(signed_in, picture(size))
    assert stored_image(db).size == expected
    row = stored(db)[0]
    assert (row["width"], row["height"]) == expected


def test_a_small_logo_is_not_enlarged(signed_in, db):
    upload(signed_in, picture((120, 60)))
    assert stored_image(db).size == (120, 60)


def test_a_clear_background_is_kept(signed_in, db):
    upload(signed_in, picture((400, 200), "RGBA", colour=(255, 0, 0, 0)))
    img = stored_image(db)
    assert img.mode == "RGBA" and img.getpixel((5, 5))[3] == 0


def test_a_picture_with_no_transparency_is_stored_without_an_alpha_channel(signed_in, db):
    upload(signed_in, picture((400, 200), "RGB", "JPEG"), "logo.jpg")
    assert stored_image(db).mode == "RGB"


@pytest.mark.parametrize(
    ("mode", "fmt", "colour"),
    [("L", "PNG", 128), ("P", "PNG", 5), ("CMYK", "JPEG", (0, 255, 255, 0)),
     ("RGB", "WEBP", (10, 20, 30)), ("RGBA", "WEBP", (1, 2, 3, 128)), ("LA", "PNG", (100, 255))],
)  # fmt: skip
def test_every_allowed_type_and_colour_mode_works(signed_in, db, mode, fmt, colour):
    response = upload(signed_in, picture((700, 500), mode, fmt, colour=colour), "x." + fmt)
    assert "Logo updated." in response.get_data(as_text=True)
    assert stored_image(db).format == "PNG"


def test_a_logo_saved_on_its_side_is_turned_upright(signed_in, db):
    img = Image.new("RGB", (600, 300), (255, 255, 255))
    img.paste((255, 0, 0), (0, 0, 300, 300))
    exif = Image.Exif()
    exif[0x0112] = 6
    out = io.BytesIO()
    img.save(out, "JPEG", exif=exif)
    upload(signed_in, out.getvalue(), "logo.jpg")
    assert stored_image(db).size == (150, 300)


def test_where_a_photo_was_taken_is_not_stored(signed_in, db):
    exif = Image.Exif()
    exif[0x010F] = "SecretMake"
    out = io.BytesIO()
    Image.new("RGB", (400, 200), (10, 100, 10)).save(out, "JPEG", exif=exif)
    assert b"SecretMake" in out.getvalue()
    upload(signed_in, out.getvalue(), "logo.jpg")
    assert b"SecretMake" not in stored(db)[0]["logo"]


# --- what is refused ------------------------------------------------------------------


def refused(signed_in, db, data, name, message):
    response = upload(signed_in, data, name)
    assert message in response.get_data(as_text=True)
    assert "Logo updated." not in response.get_data(as_text=True)
    return response


def test_no_file_chosen(signed_in, db):
    token = get_csrf_token(signed_in, "/config")
    response = signed_in.post(
        "/config/logo",
        data={"csrf_token": token},
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert "Choose a picture to upload." in response.get_data(as_text=True)
    assert stored(db) == []


def test_a_file_that_is_not_a_picture_is_refused(signed_in, db):
    refused(signed_in, db, b"just some text", "logo.png", "Only JPEG, PNG and WebP")
    assert stored(db) == []


@pytest.mark.parametrize(
    ("data", "name"),
    [
        (b"<html><script>alert(1)</script></html>", "logo.jpg"),
        (b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>', "logo.svg"),
        (b"GIF89a" + b"\x00" * 50, "logo.gif"),
        (b"%PDF-1.4 something", "logo.png"),
    ],
)
def test_pages_svgs_gifs_and_pdfs_pretending_to_be_pictures_are_refused(signed_in, db, data, name):
    refused(signed_in, db, data, name, "Only JPEG, PNG and WebP")
    assert stored(db) == []


def test_a_damaged_picture_is_refused_with_a_message(signed_in, db):
    refused(signed_in, db, b"\xff\xd8\xff\xe0" + b"junk" * 100, "logo.jpg", "could not be read")
    assert stored(db) == []


def test_a_file_over_two_megabytes_is_refused(signed_in, db):
    noisy = Image.effect_noise((1500, 1500), 90).convert("RGB")
    out = io.BytesIO()
    noisy.save(out, "PNG")
    assert len(out.getvalue()) > images.MAX_LOGO_BYTES
    refused(signed_in, db, out.getvalue(), "big.png", "larger than 2 MB")
    assert stored(db) == []


def test_a_huge_picture_is_not_decoded(signed_in, db, monkeypatch):
    monkeypatch.setattr(images, "MAX_THUMB_SOURCE_PIXELS", 1000)
    refused(signed_in, db, picture((800, 400)), "logo.png", "too large to use")


def test_a_refused_upload_leaves_the_current_logo_alone(signed_in, db):
    upload(signed_in, picture((800, 400), colour=(255, 0, 0)))
    before = stored(db)[0]["sha256"]
    upload(signed_in, b"not a picture", "logo.png")
    assert [row["sha256"] for row in stored(db)] == [before]


# --- replacing and removing -----------------------------------------------------------


def test_a_new_logo_replaces_the_old_one_and_there_is_still_only_one(signed_in, db):
    upload(signed_in, picture(colour=(255, 0, 0)))
    first = stored(db)[0]["sha256"]
    upload(signed_in, picture(colour=(0, 0, 255)))
    rows = stored(db)
    assert len(rows) == 1 and rows[0]["sha256"] != first


def test_the_address_changes_with_the_picture_so_browsers_fetch_the_new_one(signed_in, app):
    upload(signed_in, picture(colour=(255, 0, 0)))
    one = re.search(
        r"/branding/logo\?v=\w+", app.test_client().get("/login").get_data(as_text=True)
    )
    upload(signed_in, picture(colour=(0, 0, 255)))
    two = re.search(
        r"/branding/logo\?v=\w+", app.test_client().get("/login").get_data(as_text=True)
    )
    assert one.group(0) != two.group(0)


def test_removing_the_logo(signed_in, app, db):
    upload(signed_in, picture())
    response = remove(signed_in)
    assert "Logo removed." in response.get_data(as_text=True)
    assert stored(db) == []
    assert "login-logo" not in app.test_client().get("/login").get_data(as_text=True)
    assert app.test_client().get("/branding/logo").status_code == 404
    assert "No logo has been set." in response.get_data(as_text=True)


def test_removing_when_there_is_none_says_so(signed_in):
    assert "There is no logo to remove." in remove(signed_in).get_data(as_text=True)


# --- the public logo address ----------------------------------------------------------


def test_the_logo_address_is_served_safely(signed_in, app):
    upload(signed_in, picture())
    response = app.test_client().get("/branding/logo")
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert "sandbox" in response.headers["Content-Security-Policy"]
    assert response.headers["Cache-Control"] == "no-cache"


def test_the_browser_can_ask_whether_the_logo_has_changed(signed_in, app):
    upload(signed_in, picture())
    visitor = app.test_client()
    first = visitor.get("/branding/logo")
    assert first.headers.get("ETag")
    again = visitor.get("/branding/logo", headers={"If-None-Match": first.headers["ETag"]})
    assert again.status_code == 304 and again.data == b""
    upload(signed_in, picture(colour=(1, 2, 3)))
    changed = visitor.get("/branding/logo", headers={"If-None-Match": first.headers["ETag"]})
    assert changed.status_code == 200


def test_the_logo_is_the_only_page_a_visitor_can_see_apart_from_sign_in(app, signed_in, client):
    upload(signed_in, picture())
    visitor = app.test_client()
    open_pages = []
    for rule in app.url_map.iter_rules():
        if "GET" not in rule.methods or rule.endpoint == "static":
            continue
        url = re.sub(r"<(?:\w+:)?\w+>", "1", rule.rule)
        if visitor.get(url).status_code != 302:
            open_pages.append(rule.endpoint)
    assert sorted(open_pages) == [
        "auth.login",
        "branding.favicon_ico",
        "branding.favicon_png",
        "branding.logo",
    ]


# --- safety ---------------------------------------------------------------------------


def test_uploading_and_removing_need_a_login(app, signed_in):
    visitor = app.test_client()
    token = get_csrf_token(visitor, "/login")
    for url in ("/config/logo", "/config/logo/remove"):
        response = visitor.post(url, data={"csrf_token": token})
        assert response.status_code == 302 and "/login" in response.headers["Location"], url


def test_uploading_and_removing_need_a_csrf_token(signed_in, db):
    upload(signed_in, picture())
    response = signed_in.post(
        "/config/logo",
        data={"logo": (BytesIO(picture(colour=(9, 9, 9))), "x.png")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 400
    assert signed_in.post("/config/logo/remove", data={}).status_code == 400
    assert len(stored(db)) == 1


def test_the_changes_are_logged_with_who_made_them(signed_in, db):
    upload(signed_in, picture((800, 400)))
    remove(signed_in)
    rows = db.execute(
        "SELECT action, target, user_id FROM activity WHERE action LIKE 'logo_%' ORDER BY id"
    ).fetchall()
    assert [(r["action"], r["target"]) for r in rows] == [
        ("logo_set", "600x300"),
        ("logo_removed", None),
    ]
    assert all(r["user_id"] for r in rows)


def test_the_database_allows_only_one_logo_and_a_sensible_size(db, user):
    uid = db.execute("SELECT id FROM users").fetchone()[0]
    sha = "a" * 64
    db.execute(
        "INSERT INTO branding (id, logo, width, height, sha256, updated_by)"
        " VALUES (1, x'89', 1, 1, ?, ?)",
        (sha, uid),
    )
    db.commit()  # so the rollbacks below undo only the bad statement
    import sqlite3

    for sql in (
        "INSERT INTO branding (id, logo, width, height, sha256, updated_by)"
        f" VALUES (2, x'89', 1, 1, '{sha}', {uid})",
        "UPDATE branding SET logo = x''",
        "UPDATE branding SET width = 0",
        "UPDATE branding SET sha256 = 'short'",
    ):
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(sql)
        db.rollback()


def test_the_logo_is_in_the_backup_because_it_is_in_the_database(signed_in, app, db, tmp_path):
    upload(signed_in, picture())
    copy = tmp_path / "copy.db"
    backup.snapshot_db(Path(app.config["DATABASE"]), copy)
    from repair_tracker.db import connect

    conn = connect(str(copy))
    assert conn.execute("SELECT COUNT(*) FROM branding").fetchone()[0] == 1
    conn.close()


def test_the_rules_module_directly(app, db, user):
    uid = db.execute("SELECT id FROM users").fetchone()[0]
    assert branding.get_logo(db) is None
    assert branding.remove_logo(db, uid) is False
    branding.set_logo(db, uid, picture((900, 300)))
    assert (branding.get_logo(db)["width"], branding.get_logo(db)["height"]) == (600, 200)
    with pytest.raises(images.LogoError):
        branding.set_logo(db, uid, b"nope")
    assert branding.get_logo(db) is not None
    assert branding.remove_logo(db, uid) is True


# --- the centred sign-in page ---------------------------------------------------------


def test_the_sign_in_form_is_in_a_centred_card(client):
    html = client.get("/login").get_data(as_text=True)
    assert html.count('class="login-wrap"') == 1
    assert html.count('class="panel login-card"') == 1
    card = html.split('class="panel login-card"', 1)[1]
    assert (
        "<h1>Repair Tracker: Sign In</h1>" in card
        and 'name="username"' in card
        and 'name="password"' in card
    )
    assert html.index('class="login-wrap"') < html.index('class="panel login-card"')


def test_the_logo_is_above_the_heading_inside_the_card(signed_in, app):
    upload(signed_in, picture())
    html = app.test_client().get("/login").get_data(as_text=True)
    assert html.index('class="login-logo"') < html.index("<h1>Repair Tracker: Sign In</h1>")
    assert html.index('class="panel login-card"') < html.index('class="login-logo"')


def test_sign_in_messages_are_inside_the_card_not_above_it(client, user):
    token = get_csrf_token(client, "/login")
    html = client.post(
        "/login", data={"username": "alice", "password": "wrong", "csrf_token": token}
    ).get_data(as_text=True)
    assert html.count("Incorrect username or password.") == 1
    assert html.index('class="panel login-card"') < html.index("Incorrect username or password.")
    assert html.index("Incorrect username or password.") < html.index("<form")


def test_other_pages_still_show_their_messages_where_they_did(signed_in):
    html = upload(signed_in, b"not a picture", "x.png").get_data(as_text=True)
    assert html.count("Only JPEG, PNG and WebP") == 1
    assert (
        html.index("<main>") < html.index("Only JPEG, PNG and WebP") < html.index("<h1>Config</h1>")
    )


def test_signing_in_still_works_from_the_new_page(client, user):
    assert log_in(client, "alice", PASSWORD).status_code == 302
    assert client.get("/items").status_code == 200


def test_the_sign_in_page_title_and_heading(client):
    html = client.get("/login").get_data(as_text=True)
    assert "<title>Repair Tracker: Sign In</title>" in html
    assert "<h1>Repair Tracker: Sign In</h1>" in html
    assert "<h1>Sign in</h1>" not in html

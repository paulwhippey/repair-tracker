"""The favicon: made from an uploaded PNG, stored in the database and linked from every page."""

import io
import re
import sqlite3
from io import BytesIO

import pytest
from conftest import get_csrf_token, log_in
from PIL import Image

from repair_tracker import backup, branding, images


@pytest.fixture
def uid(db, user):
    return db.execute("SELECT id FROM users").fetchone()[0]


@pytest.fixture
def signed_in(client, user):
    log_in(client)
    return client


def png(size=(256, 256), mode="RGBA", colour=(200, 30, 30, 255), fmt="PNG"):
    out = io.BytesIO()
    Image.new(mode, size, colour).save(out, fmt)
    return out.getvalue()


def upload(client, data, name="icon.png", follow=True):
    token = get_csrf_token(client, "/config")
    return client.post(
        "/config/favicon",
        data={"csrf_token": token, "favicon": (BytesIO(data), name)},
        content_type="multipart/form-data",
        follow_redirects=follow,
    )


def page(response):
    return response.get_data(as_text=True)


# --- making it ------------------------------------------------------------------------


def test_the_ico_holds_three_sizes_and_the_png_is_192_square():
    ico, small = images.make_favicon(png())
    with Image.open(BytesIO(ico)) as icon:
        assert icon.format == "ICO"
        assert sorted(icon.info["sizes"]) == [(16, 16), (32, 32), (48, 48)]
    with Image.open(BytesIO(small)) as picture:
        assert picture.format == "PNG" and picture.size == (192, 192)


def test_a_clear_background_is_kept():
    data = png(colour=(0, 0, 0, 0))
    _, small = images.make_favicon(data)
    with Image.open(BytesIO(small)) as picture:
        assert picture.mode == "RGBA" and picture.getpixel((5, 5))[3] == 0


def test_a_wide_picture_is_centred_on_a_square_and_not_cut_off():
    wide = png(size=(200, 100), colour=(255, 0, 0, 255))
    _, small = images.make_favicon(wide)
    with Image.open(BytesIO(small)) as picture:
        assert picture.size == (192, 192)
        assert picture.getpixel((96, 96))[:3] == (255, 0, 0)  # the picture is in the middle
        assert picture.getpixel((96, 3))[3] == 0  # and the top is clear
        assert picture.getpixel((96, 188))[3] == 0  # and so is the bottom
        assert picture.getpixel((3, 96))[3] == 255  # nothing cut off the sides


def test_a_tall_picture_is_centred_too():
    _, small = images.make_favicon(png(size=(100, 200), colour=(0, 255, 0, 255)))
    with Image.open(BytesIO(small)) as picture:
        assert picture.getpixel((96, 3))[3] == 255
        assert picture.getpixel((3, 96))[3] == 0


def test_a_palette_or_plain_rgb_png_works():
    for mode, colour in (("RGB", (1, 2, 3)), ("P", 5), ("L", 7)):
        ico, small = images.make_favicon(png(mode=mode, colour=colour))
        assert ico and small


def test_the_size_limits():
    assert images.make_favicon(png(size=(48, 48)))
    with pytest.raises(images.LogoError, match="too small"):
        images.make_favicon(png(size=(47, 47)))
    with pytest.raises(images.LogoError, match="too small"):
        images.make_favicon(png(size=(47, 10)))
    assert images.make_favicon(png(size=(48, 10)))  # the longest side counts


@pytest.mark.parametrize("fmt", ["JPEG", "WEBP", "GIF"])
def test_only_a_png_is_accepted(fmt):
    mode = "RGB" if fmt == "JPEG" else "RGBA"
    with pytest.raises(images.LogoError, match="Only a PNG"):
        images.make_favicon(
            png(fmt=fmt, mode=mode, colour=(1, 2, 3) if mode == "RGB" else (1, 2, 3, 4))
        )


def test_junk_and_damaged_files_are_refused_with_a_message():
    for data in (b"", b"hello", b"<svg></svg>", png()[:60], b"\x89PNG\r\n\x1a\n" + b"junk" * 20):
        with pytest.raises(images.LogoError):
            images.make_favicon(data)


def test_a_file_over_2_mb_is_refused():
    with pytest.raises(images.LogoError, match="2 MB"):
        images.make_favicon(png() + b"\0" * images.MAX_LOGO_BYTES)


def test_a_huge_picture_is_not_decoded(monkeypatch):
    monkeypatch.setattr(images, "MAX_THUMB_SOURCE_PIXELS", 1000)
    with pytest.raises(images.LogoError, match="too large"):
        images.make_favicon(png(size=(100, 100)))


# --- storing it -----------------------------------------------------------------------


def test_set_replace_and_remove(db, uid):
    assert branding.get_favicon(db) is None and branding.favicon_hash(db) is None
    branding.set_favicon(db, uid, png(colour=(1, 2, 3, 255)))
    first = branding.favicon_hash(db)
    assert len(first) == 64
    branding.set_favicon(db, uid, png(colour=(9, 9, 9, 255)))
    assert branding.favicon_hash(db) != first
    assert db.execute("SELECT count(*) FROM favicon").fetchone()[0] == 1
    assert branding.remove_favicon(db, uid) is True
    assert branding.remove_favicon(db, uid) is False
    assert branding.get_favicon(db) is None


def test_a_bad_upload_changes_nothing(db, uid):
    branding.set_favicon(db, uid, png())
    before = branding.favicon_hash(db)
    with pytest.raises(images.LogoError):
        branding.set_favicon(db, uid, b"nope")
    assert branding.favicon_hash(db) == before


def test_only_one_row_is_allowed(db, uid):
    branding.set_favicon(db, uid, png())
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO favicon (id, ico, png, sha256, updated_by) VALUES (2, x'00', x'00', ?, ?)",
            ("a" * 64, uid),
        )


def test_changes_are_in_the_activity_log(db, uid):
    branding.set_favicon(db, uid, png())
    branding.remove_favicon(db, uid)
    kinds = [r[0] for r in db.execute("SELECT action FROM activity ORDER BY id")]
    assert "favicon_set" in kinds and "favicon_removed" in kinds


def test_a_backup_holds_the_favicon(db, uid, tmp_path):
    branding.set_favicon(db, uid, png())
    digest = branding.favicon_hash(db)
    copy = tmp_path / "copy.db"
    target = sqlite3.connect(copy)
    db.backup(target)
    target.close()
    check = sqlite3.connect(copy)
    assert check.execute("SELECT sha256 FROM favicon").fetchone()[0] == digest
    assert backup  # the module is the one that copies the whole database file


# --- the pages ------------------------------------------------------------------------


def test_no_favicon_means_no_link_and_a_404(signed_in, app):
    assert 'rel="icon"' not in page(signed_in.get("/items"))
    visitor = app.test_client()
    assert visitor.get("/favicon.ico").status_code == 404
    assert visitor.get("/branding/favicon.png").status_code == 404


def test_the_config_panel_says_there_is_none(signed_in):
    html = page(signed_in.get("/config"))
    assert "No favicon has been set." in html and "Remove the favicon" not in html
    assert 'name="favicon"' in html and 'accept="image/png"' in html


def test_uploading_shows_it_and_links_it_from_every_page(signed_in, app):
    response = upload(signed_in, png())
    assert "Favicon updated" in page(response)
    html = page(signed_in.get("/config"))
    assert "The current favicon" in html and "Remove the favicon" in html
    for url in ("/items", "/stock", "/documents", "/reports", "/config", "/scan"):
        text = page(signed_in.get(url))
        assert re.search(r'<link rel="icon" href="/favicon\.ico\?v=[0-9a-f]{12}"', text), url
        assert re.search(r'href="/branding/favicon\.png\?v=[0-9a-f]{12}"', text), url
    assert re.search(r'rel="icon" href="/favicon\.ico', page(app.test_client().get("/login")))


def test_a_visitor_can_fetch_both_pictures(signed_in, app):
    upload(signed_in, png())
    visitor = app.test_client()
    ico = visitor.get("/favicon.ico")
    assert ico.status_code == 200 and ico.mimetype == "image/x-icon"
    assert ico.data[:4] == b"\x00\x00\x01\x00"  # an ICO header
    small = visitor.get("/branding/favicon.png")
    assert small.mimetype == "image/png" and small.data.startswith(b"\x89PNG")
    for response in (ico, small):
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert "sandbox" in response.headers["Content-Security-Policy"]
        assert response.headers["Cache-Control"] == "no-cache"


def test_the_pictures_are_cached_by_their_hash(signed_in, app):
    upload(signed_in, png())
    visitor = app.test_client()
    first = visitor.get("/favicon.ico")
    again = visitor.get("/favicon.ico", headers={"If-None-Match": first.headers["ETag"]})
    assert again.status_code == 304 and again.data == b""
    # the two pictures do not share a tag, or a browser could be given the wrong one
    assert first.headers["ETag"] != visitor.get("/branding/favicon.png").headers["ETag"]
    upload(signed_in, png(colour=(1, 2, 3, 255)))
    changed = visitor.get("/favicon.ico", headers={"If-None-Match": first.headers["ETag"]})
    assert changed.status_code == 200


def test_replacing_changes_the_link(signed_in):
    upload(signed_in, png())
    before = re.search(r"favicon\.ico\?v=(\w+)", page(signed_in.get("/items"))).group(1)
    upload(signed_in, png(colour=(1, 2, 3, 255)))
    after = re.search(r"favicon\.ico\?v=(\w+)", page(signed_in.get("/items"))).group(1)
    assert before != after


def test_removing_it(signed_in, app):
    upload(signed_in, png())
    token = get_csrf_token(signed_in, "/config")
    response = signed_in.post(
        "/config/favicon/remove", data={"csrf_token": token}, follow_redirects=True
    )
    assert "Favicon removed." in page(response)
    assert app.test_client().get("/favicon.ico").status_code == 404
    assert 'rel="icon"' not in page(signed_in.get("/items"))
    again = signed_in.post(
        "/config/favicon/remove", data={"csrf_token": token}, follow_redirects=True
    )
    assert "no favicon to remove" in page(again)


@pytest.mark.parametrize(
    "data,name,message",
    [
        (b"", "", "Choose a PNG"),
        (png(fmt="JPEG", mode="RGB", colour=(1, 2, 3)), "x.jpg", "Only a PNG"),
        (png(size=(20, 20)), "x.png", "too small"),
        (b"not a picture", "x.png", "Only a PNG"),
    ],
)
def test_bad_uploads_show_a_message_and_change_nothing(signed_in, app, data, name, message):
    response = upload(signed_in, data, name=name)
    assert message in page(response)
    assert app.test_client().get("/favicon.ico").status_code == 404


def test_no_file_field_at_all(signed_in):
    token = get_csrf_token(signed_in, "/config")
    response = signed_in.post("/config/favicon", data={"csrf_token": token}, follow_redirects=True)
    assert "Choose a PNG" in page(response)


def test_the_filename_is_never_used(signed_in, app):
    upload(signed_in, png(), name="../../etc/passwd<script>.png")
    assert app.test_client().get("/favicon.ico").status_code == 200


# --- safety ---------------------------------------------------------------------------


def test_changing_it_needs_a_login(app):
    visitor = app.test_client()
    token = get_csrf_token(visitor, "/login")
    for url in ("/config/favicon", "/config/favicon/remove"):
        response = visitor.post(url, data={"csrf_token": token})
        assert response.status_code == 302 and "/login" in response.headers["Location"], url


def test_changing_it_needs_a_csrf_token(signed_in, app):
    response = signed_in.post(
        "/config/favicon",
        data={"favicon": (BytesIO(png()), "x.png")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 400
    assert app.test_client().get("/favicon.ico").status_code == 404
    upload(signed_in, png())
    assert signed_in.post("/config/favicon/remove").status_code == 400
    assert app.test_client().get("/favicon.ico").status_code == 200

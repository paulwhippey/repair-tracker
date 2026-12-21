"""Photos are shown as small thumbnails that link to the full size picture."""

import io
import re
from io import BytesIO

import pytest
from conftest import log_in
from PIL import Image
from test_item_pages import add_item, upload

from repair_tracker import backup, images


@pytest.fixture
def signed_in(client, user):
    log_in(client)
    return client


def picture(size=(3000, 2000), mode="RGB", fmt="JPEG", colour=(200, 40, 40), **save):
    out = io.BytesIO()
    Image.new(mode, size, colour).save(out, fmt, **save)
    return out.getvalue()


def add_photo(client, data, name="p.jpg"):
    item = add_item(client)
    response = upload(client, item, [(BytesIO(data), name)])
    assert "photo added" in response.get_data(as_text=True)
    return item


def thumb(client, photo_id=1):
    return client.get(f"/photos/{photo_id}/thumb")


def open_image(data):
    img = Image.open(io.BytesIO(data))
    img.load()
    return img


# --- making a thumbnail ---------------------------------------------------------------


def test_a_large_photo_gets_a_much_smaller_thumbnail_that_keeps_its_shape(signed_in):
    original = picture((3000, 2000))
    add_photo(signed_in, original)
    response = thumb(signed_in)
    assert response.status_code == 200
    assert response.mimetype == "image/jpeg"
    small = open_image(response.data)
    assert small.size == (400, 267)  # 3:2, fitted inside 400 x 400
    assert len(response.data) < len(original) / 5


@pytest.mark.parametrize(
    ("size", "expected"),
    [((2000, 3000), (267, 400)), ((1000, 1000), (400, 400)), ((4000, 1000), (400, 100))],
)
def test_the_shape_is_kept_whichever_way_round(signed_in, size, expected):
    add_photo(signed_in, picture(size))
    assert open_image(thumb(signed_in).data).size == expected


def test_a_small_photo_is_not_enlarged(signed_in):
    add_photo(signed_in, picture((120, 80)))
    assert open_image(thumb(signed_in).data).size == (120, 80)


def test_a_tall_phone_photo_saved_on_its_side_is_turned_the_right_way_up(signed_in):
    # The camera stored a wide picture and tagged it "rotate 90 degrees". A browser shows the
    # original upright, so the thumbnail must be tall too, with no tag of its own.
    img = Image.new("RGB", (600, 300), (255, 255, 255))
    img.paste((255, 0, 0), (0, 0, 300, 300))  # the left half is red
    exif = Image.Exif()
    exif[0x0112] = 6  # rotate 90 degrees clockwise to view
    out = io.BytesIO()
    img.save(out, "JPEG", exif=exif)
    add_photo(signed_in, out.getvalue())
    small = open_image(thumb(signed_in).data)
    assert small.size == (200, 400)
    assert not small.getexif().get(0x0112)
    top, bottom = small.getpixel((100, 20)), small.getpixel((100, 380))
    assert top[0] > 200 and top[1] < 80  # the red half has gone to the top
    assert bottom[1] > 200  # and the white half to the bottom


def test_the_location_in_a_photo_does_not_reach_the_thumbnail(signed_in):
    exif = Image.Exif()
    exif[0x010F] = "SecretMake"
    gps = exif.get_ifd(0x8825)
    gps[2] = (51.0, 30.0, 0.0)
    gps[4] = (0.0, 7.0, 0.0)
    out = io.BytesIO()
    Image.new("RGB", (800, 600), (10, 100, 10)).save(out, "JPEG", exif=exif)
    original = out.getvalue()
    assert b"SecretMake" in original
    add_photo(signed_in, original)
    data = thumb(signed_in).data
    assert b"SecretMake" not in data
    assert not open_image(data).getexif()
    assert signed_in.get("/photos/1").data == original  # the original is untouched


def test_transparency_goes_on_white_not_black(signed_in):
    data = picture((800, 600), "RGBA", "PNG", colour=(255, 0, 0, 0))  # fully clear
    add_photo(signed_in, data, "t.png")
    assert open_image(thumb(signed_in).data).getpixel((10, 10)) == (255, 255, 255)


@pytest.mark.parametrize(
    ("mode", "fmt", "colour"),
    [("L", "PNG", 128), ("P", "PNG", 5), ("CMYK", "JPEG", (0, 255, 255, 0)), ("1", "PNG", 1),
     ("LA", "PNG", (100, 255)), ("RGB", "WEBP", (10, 20, 30)), ("RGBA", "WEBP", (1, 2, 3, 128))],
)  # fmt: skip
def test_every_colour_mode_and_format_gives_a_plain_rgb_jpeg(signed_in, mode, fmt, colour):
    add_photo(signed_in, picture((900, 700), mode, fmt, colour=colour), "x." + fmt.lower())
    small = open_image(thumb(signed_in).data)
    assert small.format == "JPEG" and small.mode == "RGB" and max(small.size) == 400


def test_a_png_photo_is_shown_as_a_jpeg_thumbnail_and_linked_to_the_png(signed_in):
    add_photo(signed_in, picture((800, 600), fmt="PNG"), "p.png")
    assert thumb(signed_in).mimetype == "image/jpeg"
    assert signed_in.get("/photos/1").mimetype == "image/png"


def test_the_thumbnail_is_made_once_and_then_reused(signed_in, app, monkeypatch):
    add_photo(signed_in, picture((1200, 900)))
    first = thumb(signed_in).data
    calls = []
    real = images.make_thumbnail
    monkeypatch.setattr(images, "make_thumbnail", lambda *a: (calls.append(a), real(*a)))
    assert thumb(signed_in).data == first
    assert calls == []


def test_it_is_made_when_the_photo_is_uploaded_so_the_next_page_is_quick(signed_in, app):
    from pathlib import Path

    add_photo(signed_in, picture((1200, 900)))
    assert len(list((Path(app.config["UPLOAD_DIR"]) / "thumbs").glob("*.jpg"))) == 1


def test_photos_that_were_uploaded_before_thumbnails_get_one_on_first_view(signed_in, app):
    from pathlib import Path

    add_photo(signed_in, picture((1200, 900)))
    for old in (Path(app.config["UPLOAD_DIR"]) / "thumbs").glob("*"):
        old.unlink()  # as if the photo had been uploaded by the previous version
    assert open_image(thumb(signed_in).data).size == (400, 300)


def test_the_same_photo_uploaded_twice_shares_one_thumbnail(signed_in, app):
    from pathlib import Path

    data = picture((1200, 900))
    add_photo(signed_in, data)
    add_photo(signed_in, data)
    assert len(list((Path(app.config["UPLOAD_DIR"]) / "thumbs").glob("*.jpg"))) == 1
    assert thumb(signed_in, 1).data == thumb(signed_in, 2).data


def test_no_half_written_files_are_left_behind(signed_in, app):
    from pathlib import Path

    add_photo(signed_in, picture((1200, 900)))
    names = [p.name for p in (Path(app.config["UPLOAD_DIR"]) / "thumbs").iterdir()]
    assert all(re.fullmatch(r"[0-9a-f]{64}\.jpg", n) for n in names)


# --- when it cannot be made -----------------------------------------------------------


def test_a_damaged_photo_falls_back_to_the_full_size_picture(signed_in):
    damaged = b"\xff\xd8\xff\xe0" + b"not really a jpeg" * 50
    add_photo(signed_in, damaged)
    response = thumb(signed_in)
    assert response.status_code == 302
    assert response.headers["Location"] == "/photos/1"
    assert signed_in.get("/photos/1").data == damaged


def test_a_huge_picture_is_not_decoded(signed_in, monkeypatch):
    monkeypatch.setattr(images, "MAX_THUMB_SOURCE_PIXELS", 1000)
    add_photo(signed_in, picture((800, 600)))
    assert thumb(signed_in).headers["Location"] == "/photos/1"


def test_the_limit_is_high_enough_for_a_48_megapixel_phone(signed_in):
    assert images.MAX_THUMB_SOURCE_PIXELS >= 8064 * 6048


def test_an_upload_still_works_when_the_thumbnail_cannot_be_made(signed_in, monkeypatch):
    monkeypatch.setattr(images, "MAX_THUMB_SOURCE_PIXELS", 1)
    item = add_photo(signed_in, picture((800, 600)))
    page = signed_in.get(f"/items/{item}").get_data(as_text=True)
    assert 'src="/photos/1/thumb"' in page  # which then falls back to the full picture


def test_the_original_is_never_changed_by_making_a_thumbnail(signed_in):
    original = picture((3000, 2000))
    add_photo(signed_in, original)
    thumb(signed_in)
    assert signed_in.get("/photos/1").data == original


# --- the page -------------------------------------------------------------------------


def test_the_item_page_shows_the_thumbnail_and_links_to_the_full_size_picture(signed_in):
    item = add_photo(signed_in, picture((3000, 2000)))
    html = signed_in.get(f"/items/{item}").get_data(as_text=True)
    link = re.search(r'<a href="(/photos/1)"([^>]*)>\s*<img src="([^"]+)"([^>]*)>', html)
    assert link, "the photo is not a link around an image"
    assert link.group(3) == "/photos/1/thumb"
    assert 'target="_blank"' in link.group(2) and 'rel="noopener"' in link.group(2)
    assert 'loading="lazy"' in link.group(4)
    assert 'src="/photos/1"' not in html  # the full size picture is never an <img> source


def test_every_photo_on_the_page_is_a_thumbnail(signed_in):
    item = add_item(signed_in)
    for colour in ((1, 2, 3), (4, 5, 6), (7, 8, 9)):
        upload(signed_in, item, [(BytesIO(picture((1500, 1000), colour=colour)), "p.jpg")])
    html = signed_in.get(f"/items/{item}").get_data(as_text=True)
    assert re.findall(r'<img src="(/photos/\d+(?:/thumb)?)"', html) == [
        "/photos/1/thumb",
        "/photos/2/thumb",
        "/photos/3/thumb",
    ]
    assert re.findall(r'<a href="(/photos/\d+)"', html) == ["/photos/1", "/photos/2", "/photos/3"]


# --- access and headers ---------------------------------------------------------------


def test_a_thumbnail_needs_a_login(signed_in, app):
    add_photo(signed_in, picture((800, 600)))
    response = app.test_client().get("/photos/1/thumb")
    assert response.status_code == 302 and "/login" in response.headers["Location"]


def test_an_unknown_photo_is_a_404(signed_in):
    assert thumb(signed_in, 99).status_code == 404


def test_a_photo_whose_file_has_gone_is_a_404(signed_in, app):
    from pathlib import Path

    add_photo(signed_in, picture((800, 600)))
    next(Path(app.config["UPLOAD_DIR"], "photos").glob("*.jpg")).unlink()
    assert thumb(signed_in).status_code == 404


def test_thumbnail_headers(signed_in):
    add_photo(signed_in, picture((800, 600)))
    headers = thumb(signed_in).headers
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert "sandbox" in headers["Content-Security-Policy"]
    assert headers["Cache-Control"] == "private, no-cache"


def test_other_pages_are_still_not_cached(signed_in):
    for url in ("/items", "/photos/1", "/login"):
        assert signed_in.get(url).headers["Cache-Control"] == "no-store", url


def test_the_browser_can_ask_whether_a_thumbnail_has_changed(signed_in):
    add_photo(signed_in, picture((800, 600)))
    first = thumb(signed_in)
    assert first.headers.get("ETag")
    again = signed_in.get("/photos/1/thumb", headers={"If-None-Match": first.headers["ETag"]})
    assert again.status_code == 304 and again.data == b""


def test_a_different_photo_in_the_same_place_gets_a_different_thumbnail(signed_in, app):
    # After an item is deleted its photo numbers can be used again, by a different picture.
    add_photo(signed_in, picture((800, 600), colour=(255, 0, 0)))
    red = thumb(signed_in).data
    result = app.test_cli_runner().invoke(
        args=["delete-item", "R-0001", "--user", "alice", "--yes"]
    )
    assert result.exit_code == 0, result.output
    add_photo(signed_in, picture((800, 600), colour=(0, 0, 255)))
    blue = thumb(signed_in).data
    assert blue != red and open_image(blue).getpixel((5, 5))[2] > 200


# --- housekeeping ---------------------------------------------------------------------


def test_thumbnails_are_not_backed_up_because_they_can_always_be_made_again(signed_in, app):
    from pathlib import Path

    add_photo(signed_in, picture((1200, 900)))
    data = Path(app.config["DATABASE"]).parent
    assert list((data / "uploads" / "thumbs").glob("*.jpg"))
    assert all(folder != "thumbs" for folder, _ in backup.list_blobs(data))
    assert "thumbs" not in backup.BLOB_FOLDERS


def test_deleting_an_item_removes_its_thumbnail_too(signed_in, app):
    from pathlib import Path

    add_photo(signed_in, picture((1200, 900)))
    thumbs = Path(app.config["UPLOAD_DIR"]) / "thumbs"
    assert list(thumbs.glob("*.jpg"))
    result = app.test_cli_runner().invoke(
        args=["delete-item", "R-0001", "--user", "alice", "--yes"]
    )
    assert "1 photo file(s) removed" in result.output
    assert list(thumbs.glob("*.jpg")) == []


def test_a_shared_photos_thumbnail_stays_while_another_item_uses_it(signed_in, app):
    from pathlib import Path

    data = picture((1200, 900))
    add_photo(signed_in, data)
    add_photo(signed_in, data)
    app.test_cli_runner().invoke(args=["delete-item", "R-0001", "--user", "alice", "--yes"])
    assert len(list((Path(app.config["UPLOAD_DIR"]) / "thumbs").glob("*.jpg"))) == 1
    assert thumb(signed_in, 2).status_code == 200


def test_the_path_helper_refuses_anything_that_is_not_a_hash(app):
    with pytest.raises(ValueError):
        images.thumb_path(app.config["UPLOAD_DIR"], "../../etc/passwd")
    with pytest.raises(ValueError):
        images.path_for(app.config["UPLOAD_DIR"], "a" * 64, "png", folder="thumbs")

import base64
import re

import pytest
from conftest import get_csrf_token, log_in

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)


@pytest.fixture
def signed_in(client, user):
    log_in(client)
    return client


def post(client, url, data=None, page="/items/new", **kwargs):
    data = dict(data or {})
    data["csrf_token"] = get_csrf_token(client, page)
    return client.post(url, data=data, **kwargs)


# The details the form insists on.
FILLED = {"make": "Sony", "model": "X", "serial_number": "SN-1"}


def add_item(client, **overrides):
    data = {
        "make": "Marantz",
        "model": "2270",
        "serial_number": "SN-1234",
        "fault": "No sound",
        "purchase": "50",
        "fees": "0",
        "acquired_on": "2026-12-01",
    }
    data.update(overrides)
    response = post(client, "/items/new", data)
    assert response.status_code == 302, response.get_data(as_text=True)
    return int(re.search(r"/items/(\d+)", response.headers["Location"]).group(1))


# --- access control -------------------------------------------------------------------


def _routes(app, method):
    for rule in app.url_map.iter_rules():
        # The sign-in logo is the one other page that is public, because the sign-in page shows
        # it. test_config_page.py checks that it is the only one.
        if (
            rule.endpoint
            in {
                "static",
                "auth.login",
                "branding.logo",
                "branding.favicon_ico",
                "branding.favicon_png",
            }
            or method not in rule.methods
        ):
            continue
        yield re.sub(r"<(?:\w+:)?\w+>", "1", rule.rule)


def test_every_page_needs_a_login(app, client):
    for url in _routes(app, "GET"):
        response = client.get(url)
        assert response.status_code == 302, url
        assert "/login" in response.headers["Location"], url


def test_every_post_needs_a_login(app, client):
    for url in _routes(app, "POST"):
        # A fresh valid token each time, because logging out clears the session. No one is
        # signed in, so every page must still turn the request away.
        token = get_csrf_token(client)
        response = client.post(url, data={"csrf_token": token})
        assert response.status_code == 302, url
        assert "/login" in response.headers["Location"], url


def test_every_post_needs_a_csrf_token(app, signed_in):
    for url in _routes(app, "POST"):
        assert signed_in.post(url, data={}).status_code == 400, url


# --- items ----------------------------------------------------------------------------


def test_add_and_view_an_item(signed_in):
    item_id = add_item(signed_in)
    page = signed_in.get(f"/items/{item_id}").get_data(as_text=True)
    assert "202612010001: Marantz 2270" in page
    assert "R-0001" in page  # the code is still shown
    assert "£50.00" in page
    assert "Acquired" in page


def test_bad_item_id_shows_an_error_and_keeps_what_was_typed(signed_in):
    response = post(signed_in, "/items/new", {"item_ref": "12345", "make": "Sony", "purchase": "5"})
    page = response.get_data(as_text=True)
    assert response.status_code == 400
    assert "The Item ID is 12 digits" in page
    assert 'value="Sony"' in page
    assert "No items to show." in signed_in.get("/items").get_data(as_text=True)


def test_unknown_item_is_a_404(signed_in):
    assert signed_in.get("/items/999").status_code == 404
    assert post(signed_in, "/items/999/notes", {"body": "hi"}).status_code == 404


def test_item_list_filters_by_status(signed_in):
    first = add_item(signed_in, make="Radio one")
    add_item(signed_in, make="Radio two")
    post(
        signed_in,
        f"/items/{first}/status",
        {"from_status": "acquired", "new_status": "diagnosing"},
    )
    html = signed_in.get("/items?status=diagnosing").get_data(as_text=True)
    diagnosing = html.split("<tbody>", 1)[1]  # the rows, not the Make drop-down above them
    assert "Radio one" in diagnosing
    assert "Radio two" not in diagnosing
    assert signed_in.get("/items?status=bogus").status_code == 400


def test_edit_an_item(signed_in):
    item_id = add_item(signed_in)
    response = post(
        signed_in,
        f"/items/{item_id}/edit",
        {
            "item_ref": "202612010001",
            "make": "Marantz",
            "model": "2270",
            "serial_number": "SN-1234",
            "fault": "Fixed",
            "purchase": "55.50",
            "fees": "1",
            "acquired_on": "2026-12-01",
        },
    )
    assert response.status_code == 302
    page = signed_in.get(f"/items/{item_id}").get_data(as_text=True)
    assert "Marantz 2270" in page
    assert "£55.50" in page


def test_edit_form_is_filled_in(signed_in):
    item_id = add_item(signed_in, purchase="12.5")
    page = signed_in.get(f"/items/{item_id}/edit").get_data(as_text=True)
    assert 'value="12.50"' in page
    assert 'value="202612010001"' in page


# --- status ---------------------------------------------------------------------------


def status_form(html, item_id):
    """The status drop-down's form, or None if the page has none."""
    for form in re.findall(r"<form[^>]*>.*?</form>", html, re.S):
        if f'action="/items/{item_id}/status"' in form:
            return form
    return None


def status_options(html, item_id=1):
    """The choices in the status drop-down, as (value, selected) pairs. Empty if there is none."""
    form = status_form(html, item_id)
    if form is None:
        return []
    return re.findall(r'<option value="(\w+)"( selected)?>', form)


def status_choices(html, item_id=1):
    """The statuses the drop-down offers to move to, leaving out the one it is already in."""
    return [value for value, selected in status_options(html, item_id) if not selected]


def test_the_drop_down_shows_the_current_status_and_only_the_moves_the_flow_allows(signed_in):
    item_id = add_item(signed_in)
    html = signed_in.get(f"/items/{item_id}").get_data(as_text=True)
    assert status_options(html) == [("acquired", " selected"), ("diagnosing", "")]
    assert "Acquired (current)" in html
    assert 'name="sale"' not in html  # the sale fields only appear when Sold is a choice


def test_scrapping_and_waiting_for_parts_are_in_the_drop_down_while_diagnosing(signed_in):
    item_id = add_item(signed_in)
    post(
        signed_in,
        f"/items/{item_id}/status",
        {"from_status": "acquired", "new_status": "diagnosing"},
        page=f"/items/{item_id}",
    )
    html = signed_in.get(f"/items/{item_id}").get_data(as_text=True)
    assert status_options(html) == [
        ("diagnosing", " selected"),
        ("waiting_for_parts", ""),
        ("repaired", ""),
        ("scrapped", ""),
    ]
    assert "Scrapped is final" in html  # a warning, since a scrapped item cannot be moved on


def test_scrapped_is_not_offered_from_other_statuses(signed_in):
    item_id = add_item(signed_in)
    assert "scrapped" not in status_choices(
        signed_in.get(f"/items/{item_id}").get_data(as_text=True)
    )
    assert "Scrapped is final" not in signed_in.get(f"/items/{item_id}").get_data(as_text=True)


def test_the_sale_fields_appear_once_sold_is_a_choice(signed_in):
    item_id = add_item(signed_in)
    url = f"/items/{item_id}/status"
    for current, new in [
        ("acquired", "diagnosing"),
        ("diagnosing", "repaired"),
        ("repaired", "listed"),
    ]:
        post(signed_in, url, {"from_status": current, "new_status": new})
    html = signed_in.get(f"/items/{item_id}").get_data(as_text=True)
    assert status_options(html) == [("listed", " selected"), ("sold", "")]
    assert 'name="sale"' in html and 'name="sold_on"' in html


def test_choosing_the_current_status_changes_nothing(signed_in):
    item_id = add_item(signed_in)
    response = post(
        signed_in,
        f"/items/{item_id}/status",
        {"from_status": "acquired", "new_status": "acquired"},
        follow_redirects=True,
    )
    assert "The item is already Acquired." in response.get_data(as_text=True)
    assert "Status changed" not in response.get_data(as_text=True)


def test_choosing_sold_without_a_price_asks_for_one(signed_in):
    item_id = add_item(signed_in)
    url = f"/items/{item_id}/status"
    for current, new in [
        ("acquired", "diagnosing"),
        ("diagnosing", "repaired"),
        ("repaired", "listed"),
    ]:
        post(signed_in, url, {"from_status": current, "new_status": new})
    response = post(
        signed_in,
        url,
        {"from_status": "listed", "new_status": "sold", "sale": "", "sold_on": "2026-12-10"},
        follow_redirects=True,
    )
    html = response.get_data(as_text=True)
    assert "Enter an amount in pounds" in html
    assert status_options(html) == [("listed", " selected"), ("sold", "")]  # still listed


def test_no_status_form_once_an_item_is_sold(signed_in):
    item_id = add_item(signed_in)
    url = f"/items/{item_id}/status"
    for current, new in [
        ("acquired", "diagnosing"),
        ("diagnosing", "repaired"),
        ("repaired", "listed"),
    ]:
        post(signed_in, url, {"from_status": current, "new_status": new})
    post(
        signed_in,
        url,
        {"from_status": "listed", "new_status": "sold", "sale": "50", "sold_on": "2026-12-10"},
    )
    html = signed_in.get(f"/items/{item_id}").get_data(as_text=True)
    assert status_form(html, item_id) is None and 'name="sale"' not in html


# --- serial number and repair seal ----------------------------------------------------


def test_serial_number_and_seal_details_are_saved_and_shown(signed_in):
    item_id = add_item(
        signed_in, serial_number="SN-12345", seal_details="Sticker no. 0042 over the rear screw"
    )
    html = signed_in.get(f"/items/{item_id}").get_data(as_text=True)
    assert "SN-12345" in html
    assert "Sticker no. 0042 over the rear screw" in html
    assert "SN-12345" in signed_in.get("/items").get_data(as_text=True)


def test_item_without_a_seal_says_so(signed_in):
    item_id = add_item(signed_in)
    html = signed_in.get(f"/items/{item_id}").get_data(as_text=True)
    assert "No seal details recorded." in html


def test_serial_and_seal_can_be_edited_and_are_prefilled(signed_in):
    item_id = add_item(signed_in, serial_number="OLD", seal_details="old seal")
    form = signed_in.get(f"/items/{item_id}/edit").get_data(as_text=True)
    assert 'value="OLD"' in form
    assert "old seal</textarea>" in form
    post(
        signed_in,
        f"/items/{item_id}/edit",
        {
            "item_ref": "202612010001",
            "make": "Marantz",
            "model": "2270",
            "fault": "No sound",
            "purchase": "50",
            "fees": "0",
            "acquired_on": "2026-12-01",
            "serial_number": "NEW-1",
            "seal_details": "new seal, blue sticker",
        },
    )
    html = signed_in.get(f"/items/{item_id}").get_data(as_text=True)
    assert "NEW-1" in html and "new seal, blue sticker" in html
    assert "OLD" not in html


def test_seal_details_can_be_edited_on_a_sold_item(signed_in):
    item_id = add_item(signed_in)
    url = f"/items/{item_id}/status"
    for current, new in [
        ("acquired", "diagnosing"),
        ("diagnosing", "repaired"),
        ("repaired", "listed"),
    ]:
        post(signed_in, url, {"from_status": current, "new_status": new})
    post(
        signed_in,
        url,
        {"from_status": "listed", "new_status": "sold", "sale": "50", "sold_on": "2026-12-10"},
    )
    post(
        signed_in,
        f"/items/{item_id}/edit",
        {
            "item_ref": "202612010001",
            "make": "Marantz",
            "model": "2270",
            "serial_number": "SN-1234",
            "purchase": "50",
            "fees": "0",
            "acquired_on": "2026-12-01",
            "sale": "50",
            "sold_on": "2026-12-10",
            "seal_details": "Sealed with sticker 0099 at sale",
        },
    )
    assert "sticker 0099" in signed_in.get(f"/items/{item_id}").get_data(as_text=True)


@pytest.mark.parametrize(
    ("field", "text", "message"),
    [
        ("serial_number", "x" * 81, "The serial number must be 80 characters or fewer."),
        ("seal_details", "x" * 2001, "Seal details must be 2000 characters or fewer."),
    ],
)
def test_too_long_serial_or_seal_is_refused(signed_in, field, text, message):
    response = post(
        signed_in,
        "/items/new",
        {**FILLED, "purchase": "1", "fees": "0", "acquired_on": "2026-12-01", field: text},
    )
    assert response.status_code == 400
    assert message in response.get_data(as_text=True)


def test_markup_in_serial_and_seal_is_shown_as_text(signed_in):
    evil = "<script>alert(1)</script>"
    item_id = add_item(signed_in, serial_number=evil, seal_details=evil)
    html = signed_in.get(f"/items/{item_id}").get_data(as_text=True) + signed_in.get(
        "/items"
    ).get_data(as_text=True)
    assert evil not in html
    assert "&lt;script&gt;" in html


def test_status_change_through_the_page(signed_in):
    item_id = add_item(signed_in)
    url = f"/items/{item_id}/status"
    post(signed_in, url, {"from_status": "acquired", "new_status": "diagnosing"})
    page = signed_in.get(f"/items/{item_id}").get_data(as_text=True)
    assert "Status changed from Acquired to Diagnosing." in page


def test_forbidden_status_change_shows_a_message(signed_in):
    item_id = add_item(signed_in)
    response = post(
        signed_in,
        f"/items/{item_id}/status",
        {"from_status": "acquired", "new_status": "sold", "sale": "10", "sold_on": "2026-12-02"},
        follow_redirects=True,
    )
    assert "cannot move from Acquired to Sold" in response.get_data(as_text=True)


def test_full_life_of_an_item_ends_in_a_sale(signed_in):
    item_id = add_item(signed_in)
    url = f"/items/{item_id}/status"
    for current, new in [
        ("acquired", "diagnosing"),
        ("diagnosing", "repaired"),
        ("repaired", "listed"),
    ]:
        post(signed_in, url, {"from_status": current, "new_status": new})
    post(
        signed_in,
        url,
        {"from_status": "listed", "new_status": "sold", "sale": "120", "sold_on": "2026-12-10"},
    )
    page = signed_in.get(f"/items/{item_id}").get_data(as_text=True)
    assert "£120.00 on 2026-12-10" in page
    assert status_form(page, item_id) is None
    # A sold item shows its sale details when edited.
    edit = signed_in.get(f"/items/{item_id}/edit").get_data(as_text=True)
    assert 'value="120.00"' in edit


def test_bad_sale_price_is_refused(signed_in):
    item_id = add_item(signed_in)
    url = f"/items/{item_id}/status"
    for current, new in [
        ("acquired", "diagnosing"),
        ("diagnosing", "repaired"),
        ("repaired", "listed"),
    ]:
        post(signed_in, url, {"from_status": current, "new_status": new})
    post(
        signed_in,
        url,
        {"from_status": "listed", "new_status": "sold", "sale": "lots", "sold_on": "2026-12-10"},
    )
    assert "Listed" in signed_in.get(f"/items/{item_id}").get_data(as_text=True)


# --- notes ----------------------------------------------------------------------------


def test_notes_show_author_and_text(signed_in):
    item_id = add_item(signed_in)
    post(signed_in, f"/items/{item_id}/notes", {"body": "Replaced C12."})
    page = signed_in.get(f"/items/{item_id}").get_data(as_text=True)
    assert "Replaced C12." in page
    assert "alice" in page


def test_empty_note_is_refused(signed_in):
    item_id = add_item(signed_in)
    response = post(signed_in, f"/items/{item_id}/notes", {"body": "  "}, follow_redirects=True)
    assert "Write something in the note." in response.get_data(as_text=True)


def test_markup_in_notes_and_names_is_shown_as_text(signed_in):
    evil = "<script>alert(1)</script>"
    item_id = add_item(signed_in, make=evil, fault=evil)
    post(signed_in, f"/items/{item_id}/notes", {"body": evil})
    page = signed_in.get(f"/items/{item_id}").get_data(as_text=True)
    assert evil not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page


# --- photos ---------------------------------------------------------------------------


def upload(client, item_id, files):
    data = {"photo": files, "csrf_token": get_csrf_token(client, f"/items/{item_id}")}
    return client.post(
        f"/items/{item_id}/photos",
        data=data,
        content_type="multipart/form-data",
        follow_redirects=True,
    )


def test_upload_and_view_a_photo(app, signed_in):
    from io import BytesIO

    item_id = add_item(signed_in)
    response = upload(signed_in, item_id, [(BytesIO(PNG), "front.png")])
    assert "1 photo added." in response.get_data(as_text=True)
    photo = signed_in.get("/photos/1")
    assert photo.status_code == 200
    assert photo.data == PNG
    assert photo.mimetype == "image/png"
    assert photo.headers["X-Content-Type-Options"] == "nosniff"
    assert "sandbox" in photo.headers["Content-Security-Policy"]


def test_photo_is_not_visible_when_signed_out(app, signed_in):
    from io import BytesIO

    item_id = add_item(signed_in)
    upload(signed_in, item_id, [(BytesIO(PNG), "front.png")])
    stranger = app.test_client()
    assert stranger.get("/photos/1").status_code == 302


def test_a_web_page_pretending_to_be_a_photo_is_refused(signed_in):
    from io import BytesIO

    item_id = add_item(signed_in)
    html = b"<html><script>alert(1)</script></html>"
    response = upload(signed_in, item_id, [(BytesIO(html), "photo.jpg")])
    assert "Only JPEG, PNG and WebP photos can be added." in response.get_data(as_text=True)
    assert signed_in.get("/photos/1").status_code == 404


def test_uploaded_file_name_is_never_used(app, signed_in, tmp_path):
    from io import BytesIO

    item_id = add_item(signed_in)
    upload(signed_in, item_id, [(BytesIO(PNG), "../../../../tmp/evil.png")])
    stored = [p.name for p in (tmp_path / "uploads" / "photos").iterdir()]
    assert len(stored) == 1
    assert re.fullmatch(r"[0-9a-f]{64}\.png", stored[0])


def test_oversized_photo_is_refused(signed_in, monkeypatch):
    from io import BytesIO

    from repair_tracker import images

    monkeypatch.setattr(images, "MAX_PHOTO_BYTES", 10)
    item_id = add_item(signed_in)
    response = upload(signed_in, item_id, [(BytesIO(PNG), "big.png")])
    assert "larger than 10 MB" in response.get_data(as_text=True)
    assert signed_in.get("/photos/1").status_code == 404


def test_upload_with_no_file_shows_a_message(signed_in):
    item_id = add_item(signed_in)
    response = upload(signed_in, item_id, [])
    assert "Choose a photo to upload." in response.get_data(as_text=True)


def test_too_many_photos_at_once_is_refused(signed_in):
    from io import BytesIO

    item_id = add_item(signed_in)
    files = [(BytesIO(PNG), f"p{i}.png") for i in range(6)]
    response = upload(signed_in, item_id, files)
    assert "at most 5 photos" in response.get_data(as_text=True)
    assert signed_in.get("/photos/1").status_code == 404


def test_the_same_photo_on_two_items_is_stored_once(signed_in, tmp_path):
    from io import BytesIO

    first, second = add_item(signed_in), add_item(signed_in, make="Other")
    upload(signed_in, first, [(BytesIO(PNG), "a.png")])
    upload(signed_in, second, [(BytesIO(PNG), "b.png")])
    assert len(list((tmp_path / "uploads" / "photos").iterdir())) == 1
    assert signed_in.get("/photos/2").data == PNG


def test_request_larger_than_the_cap_is_refused(app, signed_in):
    from io import BytesIO

    item_id = add_item(signed_in)
    app.config["MAX_CONTENT_LENGTH"] = 1000
    data = {
        "photo": (BytesIO(PNG + b"\x00" * 5000), "big.png"),
        "csrf_token": get_csrf_token(signed_in, f"/items/{item_id}"),
    }
    response = signed_in.post(
        f"/items/{item_id}/photos", data=data, content_type="multipart/form-data"
    )
    assert response.status_code == 413


def test_times_are_shown_in_local_time(app):
    local_time = app.jinja_env.filters["local_time"]
    assert local_time("2026-01-15T12:00:00Z") == "15 Jan 2026, 12:00"  # winter: same as UTC
    assert local_time("2026-07-01T12:00:00Z") == "01 Jul 2026, 13:00"  # summer: one hour on


# --- the Item ID on the pages ---------------------------------------------------------


def page_text(client, url):
    return client.get(url).get_data(as_text=True)


def test_new_item_form_asks_for_an_item_id_not_a_name(signed_in):
    from datetime import date

    html = page_text(signed_in, "/items/new")
    assert 'name="item_ref"' in html
    assert 'name="name"' not in html
    assert "Leave blank to use the next free number" in html
    assert date.today().strftime("%Y%m%d") + "0001" in html  # the number it would use today


def test_blank_item_id_takes_the_next_number_for_the_date(signed_in):
    first = add_item(signed_in, acquired_on="2026-12-01")
    second = add_item(signed_in, acquired_on="2026-12-01")
    other_day = add_item(signed_in, acquired_on="2026-12-02")
    assert "202612010001" in page_text(signed_in, f"/items/{first}")
    assert "202612010002" in page_text(signed_in, f"/items/{second}")
    assert "202612020001" in page_text(signed_in, f"/items/{other_day}")


def test_item_id_typed_in_is_kept(signed_in):
    item = add_item(signed_in, item_ref="201905120042")
    assert "201905120042" in page_text(signed_in, f"/items/{item}")


def test_duplicate_item_id_shows_an_error(signed_in):
    add_item(signed_in, item_ref="202612010005")
    response = post(
        signed_in,
        "/items/new",
        {
            **FILLED,
            "item_ref": "202612010005",
            "purchase": "1",
            "fees": "0",
            "acquired_on": "2026-12-01",
        },
    )
    assert response.status_code == 400
    assert "already used by R-0001" in response.get_data(as_text=True)


def test_list_shows_item_id_and_code(signed_in):
    add_item(signed_in)
    html = page_text(signed_in, "/items")
    assert ">Item ID</a></th>" in html  # a clickable heading
    assert "202612010001" in html
    assert "R-0001" in html


def test_editing_the_item_id_needs_a_value_and_checks_for_clashes(signed_in):
    add_item(signed_in)
    second = add_item(signed_in)
    base = {**FILLED, "purchase": "1", "fees": "0", "acquired_on": "2026-12-01"}
    blank = post(signed_in, f"/items/{second}/edit", {**base, "item_ref": ""})
    assert blank.status_code == 400
    assert "Enter the Item ID." in blank.get_data(as_text=True)
    clash = post(signed_in, f"/items/{second}/edit", {**base, "item_ref": "202612010001"})
    assert clash.status_code == 400
    assert "already used by R-0001" in clash.get_data(as_text=True)


def test_enter_in_a_field_does_not_save_the_item_form(client, user):
    # Pressing Enter presses the form's first submit button. A barcode scanner sends Enter
    # after each scan, so that button must be disabled, and the real Save button must come
    # after it.
    log_in(client)
    first_id = add_item(client)
    for url in ("/items/new", f"/items/{first_id}/edit"):
        html = client.get(url).get_data(as_text=True)
        form = html.split('<form method="post" class="two-col">')[1].split("</form>")[0]
        buttons = re.findall(r"<button[^>]*type=\"submit\"[^>]*>[^<]*</button>", form)
        assert len(buttons) == 2, url
        assert " disabled" in buttons[0] and "hidden" in buttons[0], url
        assert " disabled" not in buttons[1] and "Save" in buttons[1], url


@pytest.mark.parametrize("field", ["make", "model", "serial_number"])
@pytest.mark.parametrize("blank", ["", "   "])
def test_an_item_cannot_be_added_without_make_model_and_serial_number(signed_in, field, blank):
    data = {**FILLED, "purchase": "1", "fees": "0", "acquired_on": "2026-12-01", field: blank}
    response = post(signed_in, "/items/new", data)
    assert response.status_code == 400
    assert "Enter the " in response.get_data(as_text=True)
    assert signed_in.get("/items").get_data(as_text=True).count("/items/1") == 0  # nothing saved


def test_an_empty_item_form_is_refused_with_a_message_for_each_missing_detail(signed_in):
    response = post(signed_in, "/items/new", {})
    assert response.status_code == 400
    html = response.get_data(as_text=True)
    for message in ("Enter the make.", "Enter the model.", "Enter the serial number, or tick"):
        assert message in html


def test_an_item_cannot_be_saved_with_those_details_removed(signed_in):
    item_id = add_item(signed_in)
    data = {
        **FILLED,
        "item_ref": "202612010001",
        "purchase": "1",
        "fees": "0",
        "acquired_on": "2026-12-01",
        "serial_number": "",
    }
    assert post(signed_in, f"/items/{item_id}/edit", data).status_code == 400
    assert "SN-1234" in page_text(signed_in, f"/items/{item_id}")  # unchanged


def test_the_item_form_marks_the_required_fields_for_the_browser_too(signed_in):
    html = signed_in.get("/items/new").get_data(as_text=True)
    for name in ("make", "model"):
        tag = re.search(rf'<input name="{name}"[^>]*>', html).group(0)
        assert " required" in tag, name
    # The serial number is checked by the server instead, because the box that says there is
    # none has to be able to stand in for it, and the page has no script to switch that over.
    assert " required" not in re.search(r'<input name="serial_number"[^>]*>', html).group(0)
    assert " required" not in re.search(r'<input name="purchase"[^>]*>', html).group(0)


def test_a_long_make_and_model_are_saved_and_the_derived_name_is_cut_to_fit(signed_in, db):
    make, model = "M" * 80, "N" * 80  # together longer than the 120 the name column allows
    item = add_item(signed_in, make=make, model=model)
    row = db.execute("SELECT name, make, model FROM items WHERE id = ?", (item,)).fetchone()
    assert (row["make"], row["model"]) == (make, model)  # the details are kept whole
    assert row["name"] == (make + " " + model)[:120]
    edited = post(
        signed_in,
        f"/items/{item}/edit",
        {"make": "A" * 80, "model": "B" * 80, "serial_number": "S", "purchase": "1", "fees": "0",
         "acquired_on": "2026-12-01", "item_ref": db.execute(
             "SELECT item_ref FROM items WHERE id = ?", (item,)).fetchone()[0]},
        page=f"/items/{item}/edit",
    )  # fmt: skip
    assert edited.status_code == 302
    assert len(db.execute("SELECT name FROM items WHERE id = ?", (item,)).fetchone()[0]) == 120

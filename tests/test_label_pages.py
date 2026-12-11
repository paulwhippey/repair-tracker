import io
from urllib.parse import urlparse

import pytest
from conftest import get_csrf_token, log_in
from PIL import Image
from test_item_pages import add_item, post
from test_stock_pages import add_component

from repair_tracker import create_app


@pytest.fixture
def signed_in(client, user):
    log_in(client)
    return client


def png(response):
    return Image.open(io.BytesIO(response.data))


# --- the label images -----------------------------------------------------------------


def test_item_label_is_a_png_the_size_of_the_label(signed_in):
    item = add_item(signed_in)
    response = signed_in.get(f"/labels/item/{item}.png")
    assert response.status_code == 200
    assert response.mimetype == "image/png"
    assert png(response).size == (320, 96)


def test_component_label_is_a_png_too(signed_in):
    comp = add_component(signed_in)
    response = signed_in.get(f"/labels/component/{comp}.png")
    assert response.status_code == 200
    assert png(response).size == (320, 96)


@pytest.mark.parametrize("turn", ["cw", "ccw"])
def test_turned_labels_are_the_printer_shape(signed_in, turn):
    item = add_item(signed_in)
    assert png(signed_in.get(f"/labels/item/{item}.png?rotate={turn}")).size == (96, 320)


def test_a_bad_turn_is_refused(signed_in):
    item = add_item(signed_in)
    assert signed_in.get(f"/labels/item/{item}.png?rotate=sideways").status_code == 400


def test_download_is_an_attachment_named_for_the_item(signed_in):
    item = add_item(signed_in)
    plain = signed_in.get(f"/labels/item/{item}.png")
    assert "Content-Disposition" not in plain.headers  # shown in the page, not downloaded
    download = signed_in.get(f"/labels/item/{item}.png?download=1")
    assert (
        download.headers["Content-Disposition"] == 'attachment; filename="label-202612010001.png"'
    )
    turned = signed_in.get(f"/labels/item/{item}.png?rotate=cw&download=1")
    assert 'filename="label-202612010001-cw.png"' in turned.headers["Content-Disposition"]
    comp = add_component(signed_in)
    named = signed_in.get(f"/labels/component/{comp}.png?download=1")
    assert 'filename="label-C-0001.png"' in named.headers["Content-Disposition"]


def test_unknown_records_have_no_label(signed_in):
    assert signed_in.get("/labels/item/99.png").status_code == 404
    assert signed_in.get("/labels/component/99.png").status_code == 404


def test_labels_are_only_for_signed_in_users(app, signed_in):
    item = add_item(signed_in)
    response = app.test_client().get(f"/labels/item/{item}.png")
    assert response.status_code == 302
    assert not response.mimetype.startswith("image")


def test_the_label_changes_when_the_item_does(signed_in):
    item = add_item(signed_in, make="Marantz")
    before = signed_in.get(f"/labels/item/{item}.png").data
    post(
        signed_in,
        f"/items/{item}/edit",
        {
            "item_ref": "202612010001",
            "make": "Sony",
            "model": "X",
            "purchase": "0",
            "fees": "0",
            "acquired_on": "2026-12-01",
        },
    )
    assert signed_in.get(f"/labels/item/{item}.png").data != before


# --- what the QR code opens ------------------------------------------------------------


def test_scanning_an_item_code_opens_the_item(signed_in):
    item = add_item(signed_in)
    for code in ("R-0001", "r-0001", "R-1"):
        response = signed_in.get(f"/go/{code}")
        assert response.status_code == 302, code
        assert response.headers["Location"] == f"/items/{item}", code


def test_scanning_a_component_code_opens_the_component(signed_in):
    comp = add_component(signed_in)
    for code in ("C-0001", "c-0001"):
        assert signed_in.get(f"/go/{code}").headers["Location"] == f"/stock/{comp}"


def test_the_item_id_marked_on_the_item_opens_it_too(signed_in):
    item = add_item(signed_in)
    assert signed_in.get("/go/202612010001").headers["Location"] == f"/items/{item}"


@pytest.mark.parametrize(
    "code",
    [
        "R-0099",
        "C-0099",
        "202612019999",
        "X-0001",
        "R-",
        "R-abc",
        "0001",
        "1",
        "R-0001x",
        "20261201000",
        "R-9999999999",
    ],
)
def test_unknown_or_odd_codes_are_a_404(signed_in, code):
    add_item(signed_in)
    assert signed_in.get(f"/go/{code}").status_code == 404


def test_a_code_cannot_be_used_to_reach_another_site_or_path(signed_in):
    for code in ("%2F%2Fevil.example", "..%2F..%2Fitems", "http:%2F%2Fevil.example"):
        response = signed_in.get(f"/go/{code}")
        # Flask may tidy the slashes with a redirect, but only ever to a path on this site.
        if response.status_code in (301, 302, 308):
            target = urlparse(response.headers["Location"])
            assert target.netloc in ("", "localhost")  # this site, never another
            assert target.path.startswith("/go/")
            response = signed_in.get(target.path)
        assert response.status_code == 404, code


def test_scanning_when_signed_out_goes_to_the_sign_in_page_then_on_to_the_item(
    app, user, signed_in
):
    item = add_item(signed_in)
    phone = app.test_client()
    first = phone.get("/go/R-0001")
    assert first.status_code == 302
    assert first.headers["Location"] == "/login?next=/go/R-0001"
    token = get_csrf_token(phone, "/login")
    response = phone.post(
        "/login?next=/go/R-0001",
        data={"username": "alice", "password": "correct horse battery", "csrf_token": token},
    )
    assert response.headers["Location"] == "/go/R-0001"
    assert phone.get("/go/R-0001").headers["Location"] == f"/items/{item}"


# --- the panel on the pages -----------------------------------------------------------


def test_item_page_shows_the_label_and_where_the_qr_code_goes(signed_in):
    item = add_item(signed_in)
    html = signed_in.get(f"/items/{item}").get_data(as_text=True)
    assert f'src="/labels/item/{item}.png"' in html
    assert f'href="/labels/item/{item}.png?download=1"' in html
    assert "rotate=cw&amp;download=1" in html or "rotate=cw&download=1" in html
    assert "http://localhost/go/R-0001" in html  # the address the test browser used


def test_component_page_shows_its_label(signed_in):
    comp = add_component(signed_in)
    html = signed_in.get(f"/stock/{comp}").get_data(as_text=True)
    assert f'src="/labels/component/{comp}.png"' in html
    assert "http://localhost/go/C-0001" in html


def test_a_configured_base_url_goes_into_the_code(tmp_path, user):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "k",
            "DATABASE": str(tmp_path / "x.db"),
            "UPLOAD_DIR": str(tmp_path / "up"),
            "LABEL_BASE_URL": "https://repairs.home",
        },
        instance_path=str(tmp_path / "instance"),
    )
    from repair_tracker import users
    from repair_tracker.db import connect

    conn = connect(app.config["DATABASE"])
    users.create_user(conn, "alice", "correct horse battery")
    conn.close()
    client = app.test_client()
    log_in(client)
    item = add_item(client)
    html = client.get(f"/items/{item}").get_data(as_text=True)
    assert "https://repairs.home/go/R-0001" in html
    assert "localhost" not in html.split("The QR code opens")[1].split("<")[0]


def test_an_address_too_long_for_the_label_shows_a_message_not_a_broken_image(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "k",
            "DATABASE": str(tmp_path / "x.db"),
            "UPLOAD_DIR": str(tmp_path / "up"),
            "LABEL_BASE_URL": "http://" + "a" * 90 + ".example",
        },
        instance_path=str(tmp_path / "instance"),
    )
    from repair_tracker import users
    from repair_tracker.db import connect

    conn = connect(app.config["DATABASE"])
    users.create_user(conn, "alice", "correct horse battery")
    conn.close()
    client = app.test_client()
    log_in(client)
    item = add_item(client)
    html = client.get(f"/items/{item}").get_data(as_text=True)
    assert "too long to make a QR code" in html
    assert f'src="/labels/item/{item}.png"' not in html
    assert client.get(f"/labels/item/{item}.png").status_code == 400


@pytest.mark.parametrize(
    "base",
    [
        "nuc.local",
        "ftp://nuc.local",
        "http://nuc.local/path",
        "http://nuc local",
        "javascript:alert(1)",
        "http://nuc.local:99999999",
        "http://",
    ],
)
def test_a_bad_base_url_stops_the_app_starting(tmp_path, base):
    with pytest.raises(RuntimeError, match="BASE_URL"):
        create_app(
            {
                "TESTING": True,
                "SECRET_KEY": "k",
                "DATABASE": str(tmp_path / "x.db"),
                "LABEL_BASE_URL": base,
            },
            instance_path=str(tmp_path / "instance"),
        )


@pytest.mark.parametrize(
    "base", ["http://nuc.local:5000", "https://repairs.home", "http://192.168.1.50:5000", ""]
)
def test_good_base_urls_are_accepted(tmp_path, base):
    create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "k",
            "DATABASE": str(tmp_path / "x.db"),
            "LABEL_BASE_URL": base,
        },
        instance_path=str(tmp_path / "instance"),
    )

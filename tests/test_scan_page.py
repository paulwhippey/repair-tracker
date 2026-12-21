"""The Scan page: one box that has the cursor, for scanning labels."""

import re

import pytest
from conftest import log_in
from test_item_pages import add_item
from test_stock_pages import add_component


@pytest.fixture
def signed_in(client, user):
    log_in(client)
    return client


def scan(client, text):
    return client.get("/scan", query_string={"code": text})


def test_the_page_has_one_box_with_the_cursor_and_nothing_else_to_type_in(signed_in):
    html = signed_in.get("/scan").get_data(as_text=True)
    main = html.split("<main>", 1)[1]
    inputs = re.findall(r"<(?:input|textarea|select)[^>]*>", main)
    assert len(inputs) == 1
    box = inputs[0]
    assert 'name="code"' in box and " autofocus" in box and 'autocomplete="off"' in box
    assert 'class="scan-input"' in box
    assert "<h1>Scan a label</h1>" in html


def test_the_form_is_a_get_so_a_scan_changes_nothing_and_needs_no_token(signed_in):
    html = signed_in.get("/scan").get_data(as_text=True)
    form = html.split('<form method="get" action="/scan">', 1)[1].split("</form>", 1)[0]
    assert "csrf_token" not in form


@pytest.mark.parametrize("text", ["202612010001", "R-0001", "r-0001", " R-0001 ", "R-1"])
def test_a_code_for_an_item_opens_the_item(signed_in, text):
    item = add_item(signed_in)
    response = scan(signed_in, text)
    assert response.status_code == 302 and response.headers["Location"] == f"/items/{item}"


@pytest.mark.parametrize("text", ["C-0001", "c-0001", "C-1"])
def test_a_code_for_a_part_opens_the_part(signed_in, text):
    comp = add_component(signed_in)
    response = scan(signed_in, text)
    assert response.status_code == 302 and response.headers["Location"] == f"/stock/{comp}"


@pytest.mark.parametrize("text", ["R-0099", "C-0099", "202612019999", "000000000000"])
def test_a_code_that_matches_nothing_says_so_and_the_box_is_ready_again(signed_in, text):
    add_item(signed_in)
    response = scan(signed_in, text)
    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert f"No item or part has the code {text}." in html
    assert " autofocus" in html and 'name="code"' in html


@pytest.mark.parametrize("text", ["hello", "marantz 2270", "R-", "12345", "X-0001"])
def test_text_that_is_not_a_code_is_not_searched_for(signed_in, text):
    add_item(signed_in, make="Marantz")
    html = scan(signed_in, text).get_data(as_text=True)
    assert f"{text} is not a label code." in html
    assert "Nothing found" not in html and '<ul class="results">' not in html


def test_what_was_typed_is_shown_safely_and_cut_short(signed_in):
    html = scan(signed_in, "<script>alert(1)</script>").get_data(as_text=True)
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html
    long = scan(signed_in, "x" * 500).get_data(as_text=True)
    assert "x" * 101 not in long and "x" * 100 in long


def test_a_blank_scan_just_shows_the_page_again(signed_in):
    for blank in ("", "   "):
        response = scan(signed_in, blank)
        html = response.get_data(as_text=True)
        assert response.status_code == 200 and "is not a label code" not in html
        assert "No item or part" not in html


def test_the_page_needs_a_login(client):
    for url in ("/scan", "/scan?code=R-0001"):
        response = client.get(url)
        assert response.status_code == 302 and "/login" in response.headers["Location"]


def test_the_scan_link_is_in_the_header_of_every_signed_in_page_beside_config(signed_in):
    for url in ("/items", "/stock", "/documents", "/reports", "/host", "/config", "/scan"):
        html = signed_in.get(url).get_data(as_text=True)
        assert 'href="/scan" accesskey="g">Scan</a>' in html, url
        assert html.index('href="/scan"') < html.index('href="/config"'), url


def test_the_main_navigation_is_unchanged_and_a_visitor_sees_no_scan_link(app, signed_in):
    html = signed_in.get("/items").get_data(as_text=True)
    nav = re.search(r"<nav>(.*?)</nav>", html, re.S).group(1)
    assert re.findall(r">([A-Za-z]+)</a>", nav) == ["Items", "Stock", "Documents", "Reports"]
    assert "/scan" not in app.test_client().get("/login").get_data(as_text=True)


def test_the_scan_page_is_not_used_for_the_header_search_box(signed_in):
    # The header search box still searches, and still opens a record for a code.
    item = add_item(signed_in)
    response = signed_in.get("/search", query_string={"q": "R-0001"})
    assert response.status_code == 302 and response.headers["Location"] == f"/items/{item}"

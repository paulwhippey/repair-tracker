"""Typing or scanning a code into the search box opens that record."""

import pytest
from conftest import log_in
from test_item_pages import add_item
from test_stock_pages import add_component


@pytest.fixture
def signed_in(client, user):
    log_in(client)
    return client


def go(client, text):
    return client.get("/search", query_string={"q": text})


def test_an_item_id_opens_the_item(signed_in):
    item = add_item(signed_in)
    response = go(signed_in, "202612010001")
    assert response.status_code == 302
    assert response.headers["Location"] == f"/items/{item}"


@pytest.mark.parametrize("text", ["R-0001", "r-0001", "R-1", "  R-0001  ", "R-0001\n"])
def test_an_r_code_opens_the_item(signed_in, text):
    item = add_item(signed_in)
    assert go(signed_in, text).headers["Location"] == f"/items/{item}"


@pytest.mark.parametrize("text", ["C-0001", "c-0001", " C-1 "])
def test_a_c_code_opens_the_component(signed_in, text):
    comp = add_component(signed_in)
    assert go(signed_in, text).headers["Location"] == f"/stock/{comp}"


@pytest.mark.parametrize(
    "text", ["R-0099", "C-0099", "202612019999", "000000000000", "R-999999999", "C-0"]
)
def test_a_code_that_matches_nothing_says_so_and_does_not_search(signed_in, text):
    add_item(signed_in)
    response = go(signed_in, text)
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "No item or component has the code" in html
    assert "Nothing found" not in html


@pytest.mark.parametrize(
    "text", ["marantz", "2026", "20261201000", "2026120100011", "R-", "R-abc", "X-0001", "C0001"]
)
def test_anything_else_is_a_normal_search(signed_in, text):
    add_item(signed_in)
    response = go(signed_in, text)
    assert response.status_code == 200
    assert "No item or component has the code" not in response.get_data(as_text=True)


def test_a_partial_item_id_still_finds_items_by_search(signed_in):
    add_item(signed_in)
    assert "202612010001" in go(signed_in, "2026").get_data(as_text=True)


def test_the_code_is_shown_safely_when_nothing_matches(signed_in):
    html = go(signed_in, "R-99999<script>").get_data(as_text=True)
    assert "<script>" not in html


def test_scanning_needs_a_login(client):
    response = go(client, "R-0001")
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]


def test_the_header_search_box_has_a_shortcut_and_is_focused_where_scans_happen(signed_in):
    for url in ("/reports", "/items", "/stock"):
        html = signed_in.get(url).get_data(as_text=True)
        header = html.split('role="search"')[1].split("</form>")[0]
        assert 'accesskey="s"' in header and "autofocus" in header, url
    html = signed_in.get("/documents").get_data(as_text=True)
    assert "autofocus" not in html.split('role="search"')[1].split("</form>")[0]

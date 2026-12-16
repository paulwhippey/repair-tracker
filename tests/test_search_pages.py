import pytest
from conftest import log_in
from test_document_pages import PDF, add_document
from test_item_pages import add_item, post
from test_stock_pages import add_component


@pytest.fixture
def signed_in(client, user):
    log_in(client)
    return client


def results(client, q):
    return client.get("/search", query_string={"q": q}).get_data(as_text=True)


def test_search_box_is_in_every_page_header_when_signed_in(client, user):
    assert 'role="search"' not in client.get("/login").get_data(as_text=True)
    log_in(client)
    for url in ("/reports", "/items", "/stock", "/documents"):
        assert 'role="search"' in client.get(url).get_data(as_text=True), url


def test_empty_search_page_asks_for_something_to_search_for(signed_in):
    assert "Type something to search for." in signed_in.get("/search").get_data(as_text=True)
    assert "Type something to search for." in results(signed_in, "   ")


def test_a_search_of_only_symbols_gets_a_hint(signed_in):
    assert "Use letters or numbers to search." in results(signed_in, "***")


def test_nothing_found_says_so_and_shows_the_query_safely(signed_in):
    html = results(signed_in, "<b>zzz</b>")
    assert "Nothing found for" in html
    assert "<b>zzz</b>" not in html
    assert "&lt;b&gt;zzz&lt;/b&gt;" in html


def test_results_are_grouped_and_link_to_the_right_pages(signed_in):
    item = add_item(signed_in, make="Marantz", fault="Hum on the left")
    comp = add_component(signed_in, part_number="MARANTZ-FUSE", description="Fuse")
    doc = add_document(signed_in, title="Marantz service manual", tags="radio")
    html = results(signed_in, "marantz")
    assert "Items (1)" in html and "Components (1)" in html and "Documents (1)" in html
    assert f'href="/items/{item}"' in html
    assert f'href="/stock/{comp}"' in html
    assert f'href="/documents/{doc}"' in html
    assert "<mark>Marantz</mark>" in html


def test_item_found_by_a_word_in_its_log_shows_the_snippet(signed_in):
    item = add_item(signed_in)
    post(
        signed_in,
        f"/items/{item}/notes",
        {"body": "Found a dry joint on C12"},
        page=f"/items/{item}",
    )
    html = results(signed_in, "joint")
    assert f'href="/items/{item}"' in html
    assert "dry <mark>joint</mark> on C12" in html


def test_part_used_finds_the_repairs_it_went_into(signed_in):
    comp = add_component(signed_in, part_number="2N3904", quantity="10")
    used = add_item(signed_in)
    unused = add_item(signed_in)
    post(
        signed_in,
        f"/items/{used}/parts",
        {"component_id": str(comp), "quantity": "1"},
        page=f"/items/{used}",
    )
    html = results(signed_in, "2n3904")
    assert f'href="/items/{used}"' in html
    assert f'href="/items/{unused}"' not in html


def test_markup_in_a_note_is_shown_as_text_in_results(signed_in):
    item = add_item(signed_in)
    post(
        signed_in,
        f"/items/{item}/notes",
        {"body": "<script>alert(1)</script> dry joint"},
        page=f"/items/{item}",
    )
    html = results(signed_in, "script")
    assert "<script>alert(1)" not in html
    assert "&lt;<mark>script</mark>&gt;" in html


@pytest.mark.parametrize(
    "typed",
    ['"', "AND", "NEAR(", "col:x", "*", "' OR 1=1 --", "(", "^", "x" * 3000, "é 日本語"],
)
def test_strange_searches_never_cause_an_error(signed_in, typed):
    add_item(signed_in)
    response = signed_in.get("/search", query_string={"q": typed})
    assert response.status_code == 200


def test_search_is_only_for_signed_in_users(app, signed_in):
    add_item(signed_in, make="Marantz")
    response = app.test_client().get("/search?q=marantz")
    assert response.status_code == 302
    assert b"Marantz" not in response.data


def test_the_search_box_keeps_what_was_typed(signed_in):
    assert 'value="2n3904"' in results(signed_in, "2n3904")


def test_a_document_pdf_text_is_not_searched_only_its_title_and_tags(signed_in):
    add_document(signed_in, title="Marantz manual", data=PDF + b" secretword")
    assert "Nothing found" in results(signed_in, "secretword")

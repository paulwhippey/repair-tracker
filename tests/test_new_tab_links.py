"""Links that open a photo or a PDF open in a new tab, so the item page stays where it is.
Every other link, and the links that save a file, stay in the same tab."""

import html as htmllib
import re
from io import BytesIO

import pytest
from conftest import get_csrf_token, log_in
from test_document_pages import add_document
from test_item_pages import PNG, add_item, post
from test_stock_pages import add_component


@pytest.fixture
def signed_in(client, user):
    log_in(client)
    return client


def anchors(html):
    """Every link on the page as (href, attributes text, inside text)."""
    found = []
    for match in re.finditer(r"<a\b([^>]*)>(.*?)</a>", html, re.S):
        attrs, inside = match.group(1), match.group(2)
        href = re.search(r'href="([^"]*)"', attrs)
        found.append((htmllib.unescape(href.group(1)) if href else "", attrs, inside))
    return found


def opens_a_file(href):
    """A photo, or a PDF shown in the browser. A download is not one, because it saves the file."""
    if re.fullmatch(r"/photos/\d+", href):
        return True
    return bool(re.fullmatch(r"/documents/\d+/file(#page=\d+)?", href))


def in_new_tab(attrs):
    return 'target="_blank"' in attrs


def page(client, url):
    return client.get(url).get_data(as_text=True)


def set_up_item_with_everything(client):
    """An item with a photo, a linked document (at a page) and a repair log entry for it."""
    doc = add_document(client)
    item = add_item(client)
    data = {
        "photo": (BytesIO(PNG), "front.png"),
        "csrf_token": get_csrf_token(client, f"/items/{item}"),
    }
    client.post(f"/items/{item}/photos", data=data, content_type="multipart/form-data")
    post(
        client,
        f"/items/{item}/documents",
        {"document_id": str(doc), "page": "12", "note": "power supply"},
        page=f"/items/{item}",
    )
    return item, doc


# --- the links that open a file -------------------------------------------------------


def test_photo_links_open_in_a_new_tab(signed_in):
    item, _ = set_up_item_with_everything(signed_in)
    photo_links = [
        a for a in anchors(page(signed_in, f"/items/{item}")) if re.fullmatch(r"/photos/\d+", a[0])
    ]
    assert len(photo_links) == 1
    href, attrs, inside = photo_links[0]
    assert in_new_tab(attrs) and 'rel="noopener"' in attrs
    assert "<img" in inside and "(opens in a new tab)" in inside


def test_document_links_on_the_item_page_open_in_a_new_tab_including_the_log_entry(signed_in):
    item, doc = set_up_item_with_everything(signed_in)
    html = page(signed_in, f"/items/{item}")
    file_links = [a for a in anchors(html) if opens_a_file(a[0]) and "/documents/" in a[0]]
    # One in the Documents panel, and one in the repair log entry.
    assert len(file_links) == 2
    for href, attrs, inside in file_links:
        assert href == f"/documents/{doc}/file#page=12"  # still opens at the right page
        assert in_new_tab(attrs) and 'rel="noopener"' in attrs
        assert "(opens in a new tab)" in inside


def test_document_links_on_a_component_page_open_in_a_new_tab(signed_in):
    doc = add_document(signed_in)
    comp = add_component(signed_in)
    post(
        signed_in,
        f"/stock/{comp}/documents",
        {"document_id": str(doc), "page": "", "note": "datasheet"},
        page=f"/stock/{comp}",
    )
    links = [a for a in anchors(page(signed_in, f"/stock/{comp}")) if opens_a_file(a[0])]
    assert len(links) == 1 and links[0][0] == f"/documents/{doc}/file"
    assert in_new_tab(links[0][1]) and 'rel="noopener"' in links[0][1]


def test_open_pdf_on_a_documents_own_page_opens_in_a_new_tab(signed_in):
    doc = add_document(signed_in)
    links = {
        inside.split("<")[0].strip(): attrs
        for href, attrs, inside in anchors(page(signed_in, f"/documents/{doc}"))
    }
    assert in_new_tab(links["Open PDF"]) and 'rel="noopener"' in links["Open PDF"]


# --- everything else stays in the same tab --------------------------------------------


def test_download_links_stay_in_the_same_tab(signed_in):
    item, doc = set_up_item_with_everything(signed_in)
    downloads = [a for a in anchors(page(signed_in, f"/documents/{doc}")) if "download=1" in a[0]]
    assert downloads and not any(in_new_tab(a[1]) for a in downloads)
    labels = [a for a in anchors(page(signed_in, f"/items/{item}")) if "/labels/" in a[0]]
    assert len(labels) == 3 and not any(in_new_tab(a[1]) for a in labels)


def test_navigation_and_other_links_stay_in_the_same_tab(signed_in):
    item, doc = set_up_item_with_everything(signed_in)
    comp = add_component(signed_in)
    for url in (
        f"/items/{item}",
        "/items",
        "/stock",
        f"/stock/{comp}",
        "/documents",
        f"/documents/{doc}",
        "/reports",
    ):
        for href, attrs, _ in anchors(page(signed_in, url)):
            if not opens_a_file(href):
                assert not in_new_tab(attrs), f"{href} on {url} opens in a new tab"


def test_the_document_list_and_document_page_links_to_items_stay_in_the_same_tab(signed_in):
    item, doc = set_up_item_with_everything(signed_in)
    listing = [a for a in anchors(page(signed_in, "/documents")) if a[0] == f"/documents/{doc}"]
    assert listing and not any(in_new_tab(a[1]) for a in listing)
    linked_from = [
        a for a in anchors(page(signed_in, f"/documents/{doc}")) if a[0] == f"/items/{item}"
    ]
    assert linked_from and not any(in_new_tab(a[1]) for a in linked_from)


# --- safety ---------------------------------------------------------------------------


def test_every_new_tab_link_on_every_page_is_safe_and_is_a_link_to_a_file(signed_in):
    item, doc = set_up_item_with_everything(signed_in)
    comp = add_component(signed_in)
    post(signed_in, f"/stock/{comp}/documents", {"document_id": str(doc)}, page=f"/stock/{comp}")
    seen = 0
    for url in (
        f"/items/{item}",
        "/items",
        "/stock",
        f"/stock/{comp}",
        "/documents",
        f"/documents/{doc}",
        "/reports",
        "/search?q=marantz",
    ):
        for href, attrs, inside in anchors(page(signed_in, url)):
            if in_new_tab(attrs):
                seen += 1
                assert "noopener" in attrs, f"{href} on {url} lacks noopener"
                assert opens_a_file(href), f"{href} on {url} opens in a new tab but is not a file"
                assert "(opens in a new tab)" in inside, (
                    f"{href} on {url} does not warn that it opens a new tab"
                )
    assert seen >= 4  # photo, two on the item page, one on the component, and Open PDF


def test_the_hidden_warning_is_really_hidden_from_sight_but_not_from_screen_readers(client):
    css = client.get("/static/style.css").get_data(as_text=True)
    rule = re.search(r"\.sr-only \{([^}]*)\}", css).group(1)
    assert "position: absolute" in rule and "clip: rect(0 0 0 0)" in rule
    assert (
        "display: none" not in rule and "visibility: hidden" not in rule
    )  # these hide it from readers too

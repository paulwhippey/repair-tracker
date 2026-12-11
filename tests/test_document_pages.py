import re
from io import BytesIO

import pytest
from conftest import get_csrf_token, log_in
from test_item_pages import add_item, post
from test_stock_pages import add_component

PDF = b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"


@pytest.fixture
def signed_in(client, user):
    log_in(client)
    return client


def page(client, url):
    return client.get(url).get_data(as_text=True)


def upload(
    client, data=PDF, filename="manual.pdf", title="Marantz 2270 manual", tags="schematic", **kw
):
    fields = {"title": title, "tags": tags, "csrf_token": get_csrf_token(client, "/documents/new")}
    if data is not None:
        fields["pdf"] = (BytesIO(data), filename)
    return client.post("/documents/new", data=fields, content_type="multipart/form-data", **kw)


def add_document(client, **kwargs):
    response = upload(client, **kwargs)
    assert response.status_code == 302, response.get_data(as_text=True)
    return int(re.search(r"/documents/(\d+)", response.headers["Location"]).group(1))


# --- upload ---------------------------------------------------------------------------


def test_upload_and_view_a_document(signed_in):
    doc = add_document(signed_in)
    html = page(signed_in, f"/documents/{doc}")
    assert "Marantz 2270 manual" in html
    assert "schematic" in html
    assert "Not linked to anything yet" in html
    assert "Marantz 2270 manual" in page(signed_in, "/documents")


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"data": None}, "Choose a PDF to upload."),
        (
            {"data": b"<html><script>alert(1)</script></html>", "filename": "evil.pdf"},
            "Only PDF files can be added.",
        ),
        ({"data": b"", "filename": "empty.pdf"}, "Only PDF files can be added."),
        ({"title": ""}, "Enter a title."),
        ({"tags": "<script>"}, "not a valid tag"),
    ],
)
def test_bad_uploads_are_refused_and_keep_the_form(signed_in, kwargs, message):
    response = upload(signed_in, **kwargs)
    assert response.status_code == 400
    assert message in response.get_data(as_text=True)
    assert "No documents to show." in page(signed_in, "/documents")


def test_oversized_pdf_is_refused(signed_in, monkeypatch):
    monkeypatch.setattr("repair_tracker.documents.MAX_PDF_BYTES", 20)
    response = upload(signed_in, data=PDF)
    assert response.status_code == 400
    assert "larger than 50 MB" in response.get_data(as_text=True)


def test_the_same_pdf_twice_shows_the_existing_entry(signed_in):
    first = add_document(signed_in)
    response = upload(signed_in, title="Another title", follow_redirects=True)
    html = response.get_data(as_text=True)
    assert "already in the library" in html
    assert "Marantz 2270 manual" in html
    assert first == 1
    assert html.count("Another title") == 0


def test_stored_file_name_comes_from_the_hash_not_the_upload(signed_in, tmp_path):
    add_document(signed_in, filename="../../../../tmp/evil.pdf")
    stored = [p.name for p in (tmp_path / "uploads" / "documents").iterdir()]
    assert len(stored) == 1
    assert re.fullmatch(r"[0-9a-f]{64}\.pdf", stored[0])


# --- viewing --------------------------------------------------------------------------


def test_pdf_is_served_with_safe_headers(signed_in):
    doc = add_document(signed_in)
    response = signed_in.get(f"/documents/{doc}/file")
    assert response.status_code == 200
    assert response.data == PDF
    assert response.mimetype == "application/pdf"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["Content-Security-Policy"] == "default-src 'none'"
    assert response.headers["Content-Disposition"].startswith("inline")
    assert "marantz-2270-manual.pdf" in response.headers["Content-Disposition"]


def test_pdf_can_be_downloaded(signed_in):
    doc = add_document(signed_in)
    response = signed_in.get(f"/documents/{doc}/file?download=1")
    assert response.headers["Content-Disposition"].startswith("attachment")


def test_pdf_supports_range_requests_for_big_files(signed_in):
    doc = add_document(signed_in)
    response = signed_in.get(f"/documents/{doc}/file", headers={"Range": "bytes=0-7"})
    assert response.status_code == 206
    assert response.data == PDF[:8]


def test_pdf_is_not_served_to_strangers(app, signed_in):
    doc = add_document(signed_in)
    stranger = app.test_client()
    response = stranger.get(f"/documents/{doc}/file")
    assert response.status_code == 302
    assert b"%PDF" not in response.data


def test_unknown_document_is_a_404(signed_in):
    assert signed_in.get("/documents/99").status_code == 404
    assert signed_in.get("/documents/99/file").status_code == 404


def test_missing_file_on_disk_is_a_404_not_a_crash(signed_in, tmp_path):
    doc = add_document(signed_in)
    for file in (tmp_path / "uploads" / "documents").iterdir():
        file.unlink()
    assert signed_in.get(f"/documents/{doc}/file").status_code == 404


# --- library: tags, edit, escaping ----------------------------------------------------


def test_filter_by_tag(signed_in):
    add_document(signed_in, title="Power supply notes", tags="power", data=PDF + b"1")
    add_document(signed_in, title="Radio manual", tags="radio", data=PDF + b"2")
    html = page(signed_in, "/documents?tag=power")
    assert "Power supply notes" in html
    assert "Radio manual" not in html
    assert signed_in.get("/documents?tag=%3Cscript%3E").status_code == 400


def test_edit_title_and_tags(signed_in):
    doc = add_document(signed_in)
    assert 'value="schematic"' in page(signed_in, f"/documents/{doc}/edit")
    post(signed_in, f"/documents/{doc}/edit", {"title": "Renamed", "tags": "Power, Radio"})
    html = page(signed_in, f"/documents/{doc}")
    assert "Renamed" in html
    assert ">power<" in html and ">radio<" in html


def test_editing_with_a_blank_title_is_refused(signed_in):
    doc = add_document(signed_in)
    response = post(signed_in, f"/documents/{doc}/edit", {"title": " ", "tags": ""})
    assert response.status_code == 400
    assert "Enter a title." in response.get_data(as_text=True)


def test_markup_in_a_title_is_shown_as_text(signed_in):
    evil = "<script>alert(1)</script>"
    doc = add_document(signed_in, title=evil)
    html = page(signed_in, f"/documents/{doc}") + page(signed_in, "/documents")
    assert evil not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


# --- linking from items and components ------------------------------------------------


def test_link_a_document_to_an_item_at_a_page(signed_in):
    doc = add_document(signed_in)
    item = add_item(signed_in)
    response = post(
        signed_in,
        f"/items/{item}/documents",
        {"document_id": str(doc), "page": "12", "note": "power supply"},
        follow_redirects=True,
    )
    html = response.get_data(as_text=True)
    assert "Document linked." in html
    assert f'href="/documents/{doc}/file#page=12"' in html  # opens at the page
    assert "page 12" in html
    assert "Linked document: Marantz 2270 manual, page 12 - power supply" in html  # repair log
    assert "Open Marantz 2270 manual at page 12" in html


def test_link_a_document_to_a_component(signed_in):
    doc = add_document(signed_in)
    comp = add_component(signed_in)
    post(
        signed_in,
        f"/stock/{comp}/documents",
        {"document_id": str(doc), "page": "", "note": "datasheet"},
    )
    html = page(signed_in, f"/stock/{comp}")
    assert f'href="/documents/{doc}/file"' in html
    assert "datasheet" in html
    assert "Marantz 2270 manual" in page(signed_in, f"/documents/{doc}")
    assert "C-0001 100nF" in page(signed_in, f"/documents/{doc}")


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"document_id": ""}, "Choose a document."),
        ({"document_id": "abc"}, "Choose a document."),
        ({"document_id": "99"}, "document does not exist"),
        ({"document_id": "1", "page": "0"}, "page must be a whole number"),
        ({"document_id": "1", "page": "x"}, "page must be a whole number"),
    ],
)
def test_bad_link_forms_show_a_message(signed_in, data, message):
    add_document(signed_in)
    item = add_item(signed_in)
    response = post(signed_in, f"/items/{item}/documents", data, follow_redirects=True)
    assert message in response.get_data(as_text=True)
    assert "No documents linked yet." in response.get_data(as_text=True)


def test_duplicate_link_shows_a_message(signed_in):
    doc = add_document(signed_in)
    item = add_item(signed_in)
    for _ in range(2):
        response = post(
            signed_in,
            f"/items/{item}/documents",
            {"document_id": str(doc), "page": "3"},
            follow_redirects=True,
        )
    assert "already linked there at that page" in response.get_data(as_text=True)


def test_remove_a_link(signed_in):
    doc = add_document(signed_in)
    item = add_item(signed_in)
    post(signed_in, f"/items/{item}/documents", {"document_id": str(doc), "page": "3"})
    html = page(signed_in, f"/items/{item}")
    link_id = re.search(r"/documents/links/(\d+)/remove", html).group(1)
    response = post(signed_in, f"/documents/links/{link_id}/remove", {}, follow_redirects=True)
    html = response.get_data(as_text=True)
    assert "Link removed." in html
    assert "No documents linked yet." in html
    assert "Removed link to document: Marantz 2270 manual, page 3" in html
    assert post(signed_in, f"/documents/links/{link_id}/remove", {}).status_code == 404


def test_linking_to_unknown_item_or_component_is_a_404(signed_in):
    add_document(signed_in)
    assert post(signed_in, "/items/99/documents", {"document_id": "1"}).status_code == 404
    assert post(signed_in, "/stock/99/documents", {"document_id": "1"}).status_code == 404


def test_linking_still_works_on_a_sold_item(signed_in):
    from test_stock_pages import sell_through_pages

    doc = add_document(signed_in)
    item = add_item(signed_in)
    sell_through_pages(signed_in, item)
    post(signed_in, f"/items/{item}/documents", {"document_id": str(doc)})
    assert "Marantz 2270 manual" in page(signed_in, f"/items/{item}")


def test_item_page_says_when_the_library_is_empty(signed_in):
    item = add_item(signed_in)
    assert "The library is empty" in page(signed_in, f"/items/{item}")

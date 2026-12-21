"""Deleting a photo, a document or a part from the web app. Each has a page that says what
will go, and only a POST from that page deletes anything."""

import re
from io import BytesIO
from pathlib import Path

import pytest
from conftest import get_csrf_token, log_in
from PIL import Image
from test_document_pages import PDF, add_document
from test_item_pages import add_item, post
from test_stock_pages import add_component

from repair_tracker import search, stock


@pytest.fixture
def signed_in(client, user):
    log_in(client)
    return client


def picture(colour):
    out = BytesIO()
    Image.new("RGB", (40, 30), colour).save(out, "PNG")
    return out.getvalue()


def add_photo(client, item, data):
    token = get_csrf_token(client, f"/items/{item}")
    client.post(
        f"/items/{item}/photos",
        data={"photo": (BytesIO(data), "p.png"), "csrf_token": token},
        content_type="multipart/form-data",
    )


def confirm(client, url, back):
    token = get_csrf_token(client, back)
    return client.post(url, data={"csrf_token": token}, follow_redirects=True)


def files(app, folder):
    return sorted(
        p.name for p in (Path(app.config["UPLOAD_DIR"]) / folder).glob("*") if p.is_file()
    )


def count(db, table, where="1=1", args=()):
    return db.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}", args).fetchone()[0]  # noqa: S608


def activity(db, action):
    return [
        r["target"] for r in db.execute("SELECT target FROM activity WHERE action = ?", (action,))
    ]


# === photos =============================================================================


def test_each_photo_has_a_delete_link_that_is_not_the_photo_link(signed_in):
    item = add_item(signed_in)
    add_photo(signed_in, item, picture("red"))
    add_photo(signed_in, item, picture("blue"))
    html = signed_in.get(f"/items/{item}").get_data(as_text=True)
    assert re.findall(r'<a class="delete-link" href="(/photos/\d+/delete)">', html) == [
        "/photos/1/delete",
        "/photos/2/delete",
    ]
    assert 'Delete<span class="sr-only"> photo 1</span>' in html
    assert 'href="/photos/1" target="_blank"' in html  # the picture still opens in a new tab


def test_the_photo_page_shows_it_and_asks_first_without_deleting(signed_in, db):
    item = add_item(signed_in)
    add_photo(signed_in, item, picture("red"))
    response = signed_in.get("/photos/1/delete")
    html = response.get_data(as_text=True)
    assert response.status_code == 200 and "Delete this photo?" in html
    assert 'src="/photos/1/thumb"' in html and "202612010001" in html
    assert 'action="/photos/1/delete"' in html and "Yes, delete the photo" in html
    assert f'<a href="/items/{item}">Cancel</a>' in html
    assert count(db, "photos") == 1  # looking is not deleting


def test_deleting_a_photo_removes_it_its_file_and_its_thumbnail(signed_in, app, db):
    item = add_item(signed_in)
    add_photo(signed_in, item, picture("red"))
    assert len(files(app, "photos")) == 1 and len(files(app, "thumbs")) == 1
    html = confirm(signed_in, "/photos/1/delete", "/photos/1/delete").get_data(as_text=True)
    assert "Photo deleted." in html and "<h1>202612010001" in html
    assert count(db, "photos") == 0
    assert files(app, "photos") == [] and files(app, "thumbs") == []
    assert signed_in.get("/photos/1").status_code == 404
    assert activity(db, "photo_deleted") == ["R-0001 photo 1"]


def test_only_the_chosen_photo_goes(signed_in, app, db):
    item = add_item(signed_in)
    add_photo(signed_in, item, picture("red"))
    add_photo(signed_in, item, picture("blue"))
    confirm(signed_in, "/photos/1/delete", "/photos/1/delete")
    assert [r["id"] for r in db.execute("SELECT id FROM photos")] == [2]
    assert len(files(app, "photos")) == 1 and signed_in.get("/photos/2").status_code == 200


def test_a_file_that_another_photo_also_uses_stays(signed_in, app, db):
    one, two = add_item(signed_in), add_item(signed_in)
    same = picture("green")
    add_photo(signed_in, one, same)
    add_photo(signed_in, two, same)
    assert len(files(app, "photos")) == 1
    confirm(signed_in, "/photos/1/delete", "/photos/1/delete")
    assert len(files(app, "photos")) == 1 and len(files(app, "thumbs")) == 1
    assert signed_in.get("/photos/2").status_code == 200
    confirm(signed_in, "/photos/2/delete", "/photos/2/delete")
    assert files(app, "photos") == [] and files(app, "thumbs") == []


def test_a_photo_that_does_not_exist_is_a_404_to_look_at_or_delete(signed_in):
    assert signed_in.get("/photos/99/delete").status_code == 404
    token = get_csrf_token(signed_in, "/items")
    assert signed_in.post("/photos/99/delete", data={"csrf_token": token}).status_code == 404


def test_a_photo_can_be_deleted_from_a_sold_item(signed_in, db):
    from test_stage_pages import press, to_listed

    item = add_item(signed_in)
    add_photo(signed_in, item, picture("red"))
    to_listed(signed_in, item)
    press(signed_in, item, "sold", sale="50", sold_on="2026-12-10")
    confirm(signed_in, "/photos/1/delete", "/photos/1/delete")
    assert count(db, "photos") == 0


def test_the_photo_forms_need_a_login_and_a_token(app, signed_in, db):
    item = add_item(signed_in)
    add_photo(signed_in, item, picture("red"))
    visitor = app.test_client()
    token = get_csrf_token(visitor, "/login")
    responses = [
        visitor.get("/photos/1/delete"),
        visitor.post("/photos/1/delete", data={"csrf_token": token}),
    ]
    for response in responses:
        assert response.status_code == 302 and "/login" in response.headers["Location"]
    assert signed_in.post("/photos/1/delete", data={}).status_code == 400
    assert count(db, "photos") == 1


# === documents ==========================================================================


def link_item(client, doc, item, page="12"):
    post(
        client,
        f"/items/{item}/documents",
        {"document_id": str(doc), "page": page, "note": "power supply"},
        page=f"/items/{item}",
    )


def link_part(client, doc, comp):
    post(
        client,
        f"/stock/{comp}/documents",
        {"document_id": str(doc), "page": "", "note": ""},
        page=f"/stock/{comp}",
    )


def test_the_document_page_has_a_delete_link_and_asks_first(signed_in, db):
    doc = add_document(signed_in)
    assert f'href="/documents/{doc}/delete">Delete</a>' in signed_in.get(
        f"/documents/{doc}"
    ).get_data(as_text=True)
    html = signed_in.get(f"/documents/{doc}/delete").get_data(as_text=True)
    assert "Delete this document?" in html and "Marantz 2270 manual" in html
    assert "Yes, delete the document" in html and count(db, "documents") == 1


def test_the_page_counts_what_is_linked_and_what_stays_in_the_repair_log(signed_in):
    doc = add_document(signed_in)
    one, two = add_item(signed_in), add_item(signed_in)
    comp = add_component(signed_in)
    link_item(signed_in, doc, one)
    link_item(signed_in, doc, two, page="3")
    link_part(signed_in, doc, comp)
    html = signed_in.get(f"/documents/{doc}/delete").get_data(as_text=True)
    assert "Its links to 2 items and 1 part will be removed." in html
    assert "2 repair log entries that opened it will stay" in html


def test_the_page_uses_the_singular_for_one(signed_in):
    doc = add_document(signed_in)
    link_item(signed_in, doc, add_item(signed_in))
    html = signed_in.get(f"/documents/{doc}/delete").get_data(as_text=True)
    assert "1 item and 0 parts" in html and "1 repair log entry that opened it" in html


def test_deleting_a_document_removes_it_its_links_its_file_and_its_search_entry(signed_in, app, db):
    doc = add_document(signed_in, title="Quirky Manual")
    item, comp = add_item(signed_in), add_component(signed_in)
    link_item(signed_in, doc, item)
    link_part(signed_in, doc, comp)
    assert len(files(app, "documents")) == 1
    assert search.search_all(db, "quirky")["documents"]
    html = confirm(signed_in, f"/documents/{doc}/delete", f"/documents/{doc}/delete").get_data(
        as_text=True
    )
    assert "Deleted the document Quirky Manual." in html
    assert count(db, "documents") == 0 and count(db, "document_links") == 0
    assert files(app, "documents") == []
    assert not search.search_all(db, "quirky")["documents"]
    assert signed_in.get(f"/documents/{doc}").status_code == 404
    assert "Quirky Manual" not in signed_in.get("/documents").get_data(as_text=True)
    assert activity(db, "document_deleted") == [f"D-{doc} Quirky Manual"]


def test_the_repair_log_keeps_its_entries_without_the_link_and_says_what_happened(signed_in, db):
    doc = add_document(signed_in, title="Quirky Manual")
    item = add_item(signed_in)
    link_item(signed_in, doc, item)
    before = count(db, "notes", "item_id = ?", (item,))
    assert 'href="/documents/1/file#page=12"' in signed_in.get(f"/items/{item}").get_data(
        as_text=True
    )
    confirm(signed_in, f"/documents/{doc}/delete", f"/documents/{doc}/delete")
    assert count(db, "notes", "item_id = ?", (item,)) == before + 1  # nothing lost, one added
    assert count(db, "notes", "document_id IS NOT NULL") == 0
    html = signed_in.get(f"/items/{item}").get_data(as_text=True)
    assert "/documents/1/file" not in html  # no link to a file that is gone
    assert "Linked document" in html or "document" in html
    assert "The document &#39;Quirky Manual&#39; was deleted from the library" in html


def test_every_item_that_was_linked_gets_one_line_and_other_items_get_none(signed_in, db):
    doc = add_document(signed_in)
    one, two, other = add_item(signed_in), add_item(signed_in), add_item(signed_in)
    link_item(signed_in, doc, one, page="1")
    link_item(signed_in, doc, one, page="2")  # linked twice, still one line
    link_item(signed_in, doc, two)
    counts = {i: count(db, "notes", "item_id = ?", (i,)) for i in (one, two, other)}
    confirm(signed_in, f"/documents/{doc}/delete", f"/documents/{doc}/delete")
    assert count(db, "notes", "item_id = ?", (one,)) == counts[one] + 1
    assert count(db, "notes", "item_id = ?", (two,)) == counts[two] + 1
    assert count(db, "notes", "item_id = ?", (other,)) == counts[other]


def test_another_document_and_its_links_are_not_touched(signed_in, db, app):
    keep = add_document(signed_in, title="Keep", data=PDF + b"1")
    gone = add_document(signed_in, title="Gone", data=PDF + b"2")
    item = add_item(signed_in)
    link_item(signed_in, keep, item)
    link_item(signed_in, gone, item, page="2")
    confirm(signed_in, f"/documents/{gone}/delete", f"/documents/{gone}/delete")
    assert [r["document_id"] for r in db.execute("SELECT document_id FROM document_links")] == [
        keep
    ]
    assert len(files(app, "documents")) == 1
    assert signed_in.get(f"/documents/{keep}/file").status_code == 200


def test_a_document_that_does_not_exist_is_a_404(signed_in):
    assert signed_in.get("/documents/99/delete").status_code == 404
    token = get_csrf_token(signed_in, "/items")
    assert signed_in.post("/documents/99/delete", data={"csrf_token": token}).status_code == 404


def test_the_document_forms_need_a_login_and_a_token(app, signed_in, db):
    doc = add_document(signed_in)
    visitor = app.test_client()
    token = get_csrf_token(visitor, "/login")
    url = f"/documents/{doc}/delete"
    for response in (visitor.get(url), visitor.post(url, data={"csrf_token": token})):
        assert response.status_code == 302 and "/login" in response.headers["Location"]
    assert signed_in.post(f"/documents/{doc}/delete", data={}).status_code == 400
    assert count(db, "documents") == 1


def test_the_same_pdf_can_be_added_again_after_it_was_deleted(signed_in):
    doc = add_document(signed_in)
    confirm(signed_in, f"/documents/{doc}/delete", f"/documents/{doc}/delete")
    assert add_document(signed_in) >= 1


# === parts ==============================================================================


def test_the_stock_page_has_a_delete_link_and_asks_first(signed_in, db):
    comp = add_component(signed_in, quantity="7", part_number="X-100")
    assert f'href="/stock/{comp}/delete">Delete</a>' in signed_in.get(f"/stock/{comp}").get_data(
        as_text=True
    )
    html = signed_in.get(f"/stock/{comp}/delete").get_data(as_text=True)
    assert "Delete this part?" in html and "C-0001 X-100" in html
    assert "7 in stock, and its 1 stock movement, will be deleted" in html
    assert "0 document links will be removed" in html and "Yes, delete the part" in html
    assert count(db, "components") == 1


def test_a_part_that_was_never_used_is_deleted_with_its_history_and_links(signed_in, app, db):
    comp = add_component(signed_in, quantity="5", part_number="Zebra-9")
    stock.receive(db, 1, comp, 3, 20, "restock")
    doc = add_document(signed_in)
    link_part(signed_in, doc, comp)
    assert search.search_all(db, "zebra")["components"]
    html = confirm(signed_in, f"/stock/{comp}/delete", f"/stock/{comp}/delete").get_data(
        as_text=True
    )
    assert "Deleted C-0001 Zebra-9." in html
    for table in ("components", "stock_movements", "parts_used"):
        assert count(db, table) == 0, table
    assert count(db, "document_links") == 0 and count(db, "documents") == 1  # the PDF stays
    assert not search.search_all(db, "zebra")["components"]
    assert signed_in.get(f"/stock/{comp}").status_code == 404
    assert signed_in.get(f"/labels/component/{comp}.png").status_code == 404
    assert activity(db, "component_deleted") == ["C-0001 Zebra-9"]
    assert stock.check_consistency(db) == []


def test_another_part_is_not_touched(signed_in, db):
    keep = add_component(signed_in, part_number="Keep-1")
    gone = add_component(signed_in, part_number="Gone-1")
    confirm(signed_in, f"/stock/{gone}/delete", f"/stock/{gone}/delete")
    assert [r["part_number"] for r in db.execute("SELECT part_number FROM components")] == [
        "Keep-1"
    ]
    assert count(db, "stock_movements", "component_id = ?", (keep,)) == 1
    assert stock.check_consistency(db) == []


def use(client, item, comp, quantity="2"):
    post(
        client,
        f"/items/{item}/parts",
        {"component_id": str(comp), "quantity": quantity},
        page=f"/items/{item}",
    )


def test_a_part_that_was_used_on_a_repair_cannot_be_deleted_and_the_page_says_why(signed_in, db):
    comp = add_component(signed_in, quantity="10")
    use(signed_in, add_item(signed_in), comp)
    page = signed_in.get(f"/stock/{comp}/delete")
    html = page.get_data(as_text=True)
    assert "has been used on a repair" in html and "Yes, delete the part" not in html
    assert "<form" not in html.split("<main>", 1)[1]
    token = get_csrf_token(signed_in, f"/stock/{comp}")
    response = signed_in.post(
        f"/stock/{comp}/delete", data={"csrf_token": token}, follow_redirects=True
    )
    assert "has been used on a repair" in response.get_data(as_text=True)
    assert count(db, "components") == 1 and count(db, "parts_used") == 1


def test_it_stays_protected_after_the_part_was_taken_back_off_the_repair(signed_in, db):
    comp = add_component(signed_in, quantity="10")
    item = add_item(signed_in)
    use(signed_in, item, comp)
    token = get_csrf_token(signed_in, f"/items/{item}")
    signed_in.post(f"/items/{item}/parts/1/remove", data={"csrf_token": token})
    assert count(db, "parts_used") == 0 and count(db, "stock_movements", "reason = 'returned'") == 1
    assert "has been used on a repair" in signed_in.get(f"/stock/{comp}/delete").get_data(
        as_text=True
    )
    confirm(signed_in, f"/stock/{comp}/delete", f"/stock/{comp}")
    assert count(db, "components") == 1 and stock.check_consistency(db) == []


def test_a_stock_check_or_a_receipt_does_not_count_as_use(signed_in, db):
    comp = add_component(signed_in, quantity="10")
    stock.adjust(db, 1, comp, 4, "counted")
    stock.receive(db, 1, comp, 5, 10)
    confirm(signed_in, f"/stock/{comp}/delete", f"/stock/{comp}/delete")
    assert count(db, "components") == 0


def test_a_part_that_does_not_exist_is_a_404(signed_in):
    assert signed_in.get("/stock/99/delete").status_code == 404
    token = get_csrf_token(signed_in, "/items")
    assert signed_in.post("/stock/99/delete", data={"csrf_token": token}).status_code == 404


def test_the_part_forms_need_a_login_and_a_token(app, signed_in, db):
    comp = add_component(signed_in)
    visitor = app.test_client()
    token = get_csrf_token(visitor, "/login")
    url = f"/stock/{comp}/delete"
    for response in (visitor.get(url), visitor.post(url, data={"csrf_token": token})):
        assert response.status_code == 302 and "/login" in response.headers["Location"]
    assert signed_in.post(f"/stock/{comp}/delete", data={}).status_code == 400
    assert count(db, "components") == 1


def test_deleting_a_part_changes_the_reports_money_bought(signed_in, db):
    from datetime import date
    from zoneinfo import ZoneInfo

    from repair_tracker import reports

    comp = add_component(signed_in, quantity="0", unit_cost="1.00")
    stock.receive(db, 1, comp, 10, 100, "bought")
    year, zone = date.today().year, ZoneInfo("Europe/London")
    assert reports.build(db, year, zone)["totals"]["parts_bought"] == 1000
    confirm(signed_in, f"/stock/{comp}/delete", f"/stock/{comp}/delete")
    assert reports.build(db, year, zone)["totals"]["parts_bought"] == 0


def test_the_item_page_is_still_the_only_one_with_no_web_delete(app):
    rules = [r.rule for r in app.url_map.iter_rules() if "delete" in r.rule]
    assert sorted(rules) == [
        "/documents/<int:document_id>/delete",
        "/photos/<int:photo_id>/delete",
        "/stock/<int:component_id>/delete",
    ]

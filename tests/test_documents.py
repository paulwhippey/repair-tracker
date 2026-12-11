import sqlite3

import pytest

from repair_tracker import documents, items, stock, users


@pytest.fixture
def uid(db):
    return users.create_user(db, "alice", "correct horse battery")


def make_doc(db, uid, title="Marantz 2270 manual", tags="schematic", sha="a"):
    values = {"title": title, "tags": tags}
    return documents.create_document(db, uid, values, sha * 64, 1000)


def make_item(db, uid):
    return items.create_item(
        db,
        uid,
        {
            "name": "Radio",
            "make": "",
            "model": "",
            "fault": "",
            "purchase_pence": 0,
            "fees_pence": 0,
            "acquired_on": "2026-12-01",
        },
    )


def make_component(db, uid):
    return stock.create_component(
        db,
        uid,
        {
            "part_number": "2N3904",
            "description": "",
            "package": "",
            "location": "",
            "min_quantity": 0,
            "quantity": 0,
            "unit_cost_pence": 0,
        },
    )


# --- tags and forms -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", ""),
        ("Schematic", "schematic"),
        ("Schematic, Marantz,schematic", "schematic,marantz"),
        ("  power   supply , , 2N3904 ", "power supply,2n3904"),
        ("a/b, c+d, e-f, g.h, i_j", "a/b,c+d,e-f,g.h,i_j"),
    ],
)
def test_tags_are_tidied(text, expected):
    assert documents.normalise_tags(text) == expected


@pytest.mark.parametrize("text", ["<script>", "a;b", "x" * 31, "-leading", "semi;colon", "%", "é"])
def test_bad_tags_are_refused(text):
    with pytest.raises(ValueError):
        documents.normalise_tags(text)


def test_too_many_tags_are_refused():
    with pytest.raises(ValueError, match="15 tags or fewer"):
        documents.normalise_tags(",".join(f"tag{i}" for i in range(16)))


def test_form_validation():
    values, errors = documents.validate_form({"title": " Manual ", "tags": "A, b"})
    assert (values, errors) == ({"title": "Manual", "tags": "a,b"}, {})
    _, errors = documents.validate_form({"title": "", "tags": "<x>"})
    assert set(errors) == {"title", "tags"}
    _, errors = documents.validate_form({"title": "x" * 121})
    assert "title" in errors


def test_slug_makes_a_safe_file_name():
    assert (
        documents.slug("Marantz 2270 / Service Manual (rev. B)")
        == "marantz-2270-service-manual-rev-b"
    )
    assert documents.slug("../../etc/passwd") == "etc-passwd"
    assert documents.slug("???") == "document"
    assert len(documents.slug("x" * 500)) == 60


def test_pdf_check_looks_at_the_header_not_the_name():
    assert documents.is_pdf(b"%PDF-1.7\n...")
    assert not documents.is_pdf(b"<html>%PDF-1.7")
    assert not documents.is_pdf(b"")


@pytest.mark.parametrize(
    ("text", "page"), [("", None), ("  ", None), ("1", 1), (" 12 ", 12), ("10000", 10000)]
)
def test_page_parsing(text, page):
    assert documents.parse_page(text) == page


@pytest.mark.parametrize("text", ["0", "10001", "-1", "1.5", "abc", "123456"])
def test_bad_pages_are_refused(text):
    with pytest.raises(ValueError):
        documents.parse_page(text)


# --- the library ----------------------------------------------------------------------


def test_documents_can_be_added_and_found(db, uid):
    doc = make_doc(db, uid)
    row = documents.get_document(db, doc)
    assert (row["title"], row["tags"], row["username"]) == (
        "Marantz 2270 manual",
        "schematic",
        "alice",
    )


def test_the_same_file_cannot_be_added_twice(db, uid):
    first = make_doc(db, uid, sha="b")
    with pytest.raises(documents.DuplicateDocument) as caught:
        make_doc(db, uid, title="Same file again", sha="b")
    assert caught.value.existing_id == first
    assert len(documents.list_documents(db)) == 1


def test_filtering_by_tag_matches_whole_tags_only(db, uid):
    make_doc(db, uid, title="A", tags="capacitor,power", sha="a")
    make_doc(db, uid, title="B", tags="cap", sha="b")
    make_doc(db, uid, title="C", tags="", sha="c")
    assert [d["title"] for d in documents.list_documents(db, "cap")] == ["B"]
    assert [d["title"] for d in documents.list_documents(db, "power")] == ["A"]
    assert len(documents.list_documents(db)) == 3


def test_tag_filter_treats_wildcards_as_plain_text(db, uid):
    make_doc(db, uid, tags="schematic", sha="a")
    assert documents.list_documents(db, "%") == []
    assert documents.list_documents(db, "_chematic") == []


def test_editing_title_and_tags(db, uid):
    doc = make_doc(db, uid)
    documents.update_document(db, uid, doc, {"title": "New title", "tags": "a,b"})
    row = documents.get_document(db, doc)
    assert (row["title"], row["tags"]) == ("New title", "a,b")


# --- links ----------------------------------------------------------------------------


def test_linking_to_an_item_adds_a_repair_log_entry(db, uid):
    doc, item = make_doc(db, uid), make_item(db, uid)
    documents.add_link(db, uid, doc, item_id=item, page=12, note="power supply")
    (link,) = documents.links_for_item(db, item)
    assert (link["title"], link["page"], link["note"]) == (
        "Marantz 2270 manual",
        12,
        "power supply",
    )
    entry = items.list_notes(db, item)[-1]
    assert entry["kind"] == "document"
    assert entry["body"] == "Linked document: Marantz 2270 manual, page 12 - power supply"
    assert (entry["document_id"], entry["page"], entry["document_title"]) == (
        doc,
        12,
        "Marantz 2270 manual",
    )


def test_linking_to_a_component_has_no_repair_log(db, uid):
    doc, comp = make_doc(db, uid), make_component(db, uid)
    documents.add_link(db, uid, doc, component_id=comp)
    assert len(documents.links_for_component(db, comp)) == 1
    assert documents.links_for_item(db, 1) == []


def test_the_same_link_cannot_be_made_twice_but_other_pages_can(db, uid):
    doc, item = make_doc(db, uid), make_item(db, uid)
    documents.add_link(db, uid, doc, item_id=item, page=3)
    with pytest.raises(ValueError, match="already linked"):
        documents.add_link(db, uid, doc, item_id=item, page=3)
    documents.add_link(db, uid, doc, item_id=item, page=4)
    documents.add_link(db, uid, doc, item_id=item)  # no page
    with pytest.raises(ValueError, match="already linked"):
        documents.add_link(db, uid, doc, item_id=item)
    assert len(documents.links_for_item(db, item)) == 3


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({}, "not both"),
        ({"item_id": 1, "component_id": 1}, "not both"),
        ({"item_id": 99}, "item does not exist"),
        ({"component_id": 99}, "component does not exist"),
        ({"item_id": 1, "page": 0}, "page"),
        ({"item_id": 1, "note": "x" * 101}, "100 characters"),
    ],
)
def test_bad_links_are_refused(db, uid, kwargs, message):
    doc = make_doc(db, uid)
    make_item(db, uid)
    make_component(db, uid)
    with pytest.raises(ValueError, match=message):
        documents.add_link(db, uid, doc, **kwargs)
    assert documents.links_for_document(db, doc) == []


def test_linking_a_missing_document_is_refused(db, uid):
    item = make_item(db, uid)
    with pytest.raises(ValueError, match="document does not exist"):
        documents.add_link(db, uid, 99, item_id=item)


def test_removing_a_link_says_so_in_the_repair_log(db, uid):
    doc, item = make_doc(db, uid), make_item(db, uid)
    documents.add_link(db, uid, doc, item_id=item, page=5)
    (link,) = documents.links_for_item(db, item)
    removed = documents.remove_link(db, uid, link["id"])
    assert removed["item_id"] == item
    assert documents.links_for_item(db, item) == []
    bodies = [n["body"] for n in items.list_notes(db, item)]
    assert bodies == [
        "Linked document: Marantz 2270 manual, page 5",
        "Removed link to document: Marantz 2270 manual, page 5",
    ]


def test_removing_a_link_that_is_not_there_is_refused(db, uid):
    with pytest.raises(ValueError, match="does not exist"):
        documents.remove_link(db, uid, 99)


def test_links_for_a_document_show_where_it_is_used(db, uid):
    doc, item, comp = make_doc(db, uid), make_item(db, uid), make_component(db, uid)
    documents.add_link(db, uid, doc, item_id=item)
    documents.add_link(db, uid, doc, component_id=comp)
    found = documents.links_for_document(db, doc)
    assert [(link["item_id"], link["component_id"]) for link in found] == [
        (item, None),
        (None, comp),
    ]


def test_failed_link_leaves_no_log_entry(db, uid):
    doc, item = make_doc(db, uid), make_item(db, uid)
    documents.add_link(db, uid, doc, item_id=item)
    before = len(items.list_notes(db, item))
    with pytest.raises(ValueError):
        documents.add_link(db, uid, doc, item_id=item)
    assert len(items.list_notes(db, item)) == before


def test_the_database_refuses_a_page_out_of_range(db, uid):
    doc, item = make_doc(db, uid), make_item(db, uid)
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO document_links (document_id, item_id, page, user_id) VALUES (?, ?, 0, ?)",
            (doc, item, uid),
        )

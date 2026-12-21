"""The stock page is arranged like the item page: details down the left, and panels on the
right. These tests check that every part is still there exactly once, in the right place."""

import re

import pytest
from conftest import log_in
from test_item_layout import headings, tag_problems
from test_item_pages import add_item, post
from test_stock_pages import add_component


@pytest.fixture
def signed_in(client, user):
    log_in(client)
    return client


def page(client, comp):
    return client.get(f"/stock/{comp}").get_data(as_text=True)


def details_panel(html):
    return html.split('<aside class="panel item-details"', 1)[1].split("</aside>", 1)[0]


def right_side(html):
    return html.split('<div class="item-panels">', 1)[1]


def test_the_page_is_arranged_in_a_left_column_and_right_hand_panels(signed_in):
    html = page(signed_in, add_component(signed_in))
    assert html.count('class="item-layout"') == 1
    assert html.count('class="panel item-details"') == 1
    assert html.count('class="item-panels"') == 1
    assert html.index('class="panel item-details"') < html.index('class="item-panels"')


def test_the_component_and_stock_details_are_in_the_left_panel(signed_in):
    comp = add_component(
        signed_in,
        part_number="2N3904",
        description="NPN transistor",
        package="TO-92",
        location="Drawer B3",
        quantity="25",
        min_quantity="10",
        unit_cost="0.12",
    )
    left = details_panel(page(signed_in, comp))
    assert headings(left) == ["Component", "Stock"]
    for label in ("Code", "Part number", "Description", "Package", "Location"):
        assert f"<dt>{label}</dt>" in left, label
    for label in ("In stock", "Reorder at", "Average cost"):
        assert f"<dt>{label}</dt>" in left, label
    for value in ("C-0001", "2N3904", "NPN transistor", "TO-92", "Drawer B3", "£0.12"):
        assert value in left, value
    assert "<strong>25</strong>" in left
    assert "10" in left


def test_the_reorder_line_says_when_there_is_no_warning(signed_in):
    comp = add_component(signed_in, min_quantity="0")
    assert "No warning set" in details_panel(page(signed_in, comp))


def test_every_other_part_is_a_panel_on_the_right_in_order(signed_in):
    html = page(signed_in, add_component(signed_in))
    assert headings(right_side(html)) == [
        "Receive stock", "Stock check", "Documents", "Label", "History",
    ]  # fmt: skip


def test_nothing_is_missing_or_shown_twice(signed_in):
    every = headings(page(signed_in, add_component(signed_in)))
    for name in (
        "Component",
        "Stock",
        "Receive stock",
        "Stock check",
        "Documents",
        "Label",
        "History",
    ):
        assert every.count(name) == 1, f"{name} appears {every.count(name)} times"


def test_each_form_is_still_on_the_page_once(signed_in):
    from test_document_pages import add_document

    add_document(signed_in)  # the link form only appears when the library has a document
    comp = add_component(signed_in)
    html = page(signed_in, comp)
    for action in ("receive", "adjust", "documents"):
        assert html.count(f'action="/stock/{comp}/{action}"') == 1, action


def test_the_two_columns_of_small_panels_hold_the_right_panels(signed_in):
    html = page(signed_in, add_component(signed_in))
    columns = right_side(html).split('<div class="panel-column">')[1:]
    assert len(columns) == 2
    assert headings(columns[0].split('<section class="panel wide">')[0]) == [
        "Receive stock",
        "Stock check",
    ]
    assert headings(columns[1].split('<section class="panel wide">')[0]) == ["Documents", "Label"]


def test_the_history_is_full_width_below_the_columns(signed_in):
    right = right_side(page(signed_in, add_component(signed_in)))
    assert right.index("</div>\n    </div>") < right.index('<section class="panel wide">')
    assert right.count('<section class="panel wide">') == 1
    assert headings(right.split('<section class="panel wide">')[1]) == ["History"]


def test_the_history_table_still_lists_the_movements(signed_in):
    comp = add_component(signed_in, quantity="10")
    item = add_item(signed_in)
    post(
        signed_in,
        f"/items/{item}/parts",
        {"component_id": str(comp), "quantity": "2"},
        page=f"/items/{item}",
    )
    history = page(signed_in, comp).split("<h2>History</h2>")[1]
    assert "Opening stock" in history or "opening" in history.lower()
    assert "-2" in history and "R-0001" in history
    assert len(re.findall(r"<tr>", history)) == 3  # the header and two movements


def test_the_low_stock_warning_is_above_the_panels(signed_in):
    comp = add_component(signed_in, quantity="3", min_quantity="5")
    html = page(signed_in, comp)
    assert "Low stock. Time to reorder." in html
    assert html.index("Low stock. Time to reorder.") < html.index('class="item-layout"')
    ok = page(signed_in, add_component(signed_in, part_number="Other", quantity="50"))
    assert "Low stock" not in ok


def test_the_page_has_no_mismatched_or_unclosed_tags(signed_in):
    comp = add_component(signed_in)
    assert tag_problems(page(signed_in, comp)) == []
    item = add_item(signed_in)
    post(
        signed_in,
        f"/items/{item}/parts",
        {"component_id": str(comp), "quantity": "1"},
        page=f"/items/{item}",
    )
    assert tag_problems(page(signed_in, comp)) == []


def test_the_history_runs_the_full_page_width_under_the_details(signed_in):
    html = page(signed_in, add_component(signed_in))
    assert html.count('class="item-wide"') == 1
    above, wide = html.split('<div class="item-wide">', 1)
    assert 'class="panel wide"' not in above
    assert headings(wide) == ["History"]
    assert html.index("</aside>") < html.index('class="item-wide"')
    assert html.index('class="item-panels"') < html.index('class="item-wide"')
    assert tag_problems(html) == []


def test_receive_stock_labels(signed_in):
    html = page(signed_in, add_component(signed_in))
    assert "Quantity <input" in html and "Price each (£) <input" in html
    assert "How many" not in html and "Cost of one (£)" not in html and "Price Each" not in html


def test_the_add_component_form_says_price_each(signed_in):
    html = signed_in.get("/stock/new").get_data(as_text=True)
    assert "Price each (£)" in html
    assert "Cost of one part" not in html

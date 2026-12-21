"""The item page is arranged in panels: the item's details down the left, and panels on the
right. These tests check that every part of the page is still there exactly once, in the right
place, and that the page's tags are well formed."""

import re
from html.parser import HTMLParser
from pathlib import Path

import pytest
from conftest import log_in
from test_item_pages import add_item, post
from test_stage_pages import press, to_listed

VOID = {"input", "img", "meta", "link", "br", "hr"}


class Balance(HTMLParser):
    """Finds closing tags that do not match what is open, or tags left open."""

    def __init__(self):
        super().__init__()
        self.stack, self.errors = [], []

    def handle_starttag(self, tag, attrs):
        if tag not in VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        if not self.stack or self.stack[-1] != tag:
            self.errors.append(f"</{tag}> closes while {self.stack[-3:]} is open")
        else:
            self.stack.pop()


def tag_problems(html):
    check = Balance()
    check.feed(html)
    return check.errors + [f"left open: {tag}" for tag in check.stack]


@pytest.fixture
def signed_in(client, user):
    log_in(client)
    return client


def page(client, item):
    return client.get(f"/items/{item}").get_data(as_text=True)


def section(html, start_marker, end_marker):
    return html.split(start_marker, 1)[1].split(end_marker, 1)[0]


def details_panel(html):
    return section(html, '<aside class="panel item-details"', "</aside>")


def right_side(html):
    return html.split('<div class="item-panels">', 1)[1]


def headings(html):
    return re.findall(r"<h2>([^<]+)</h2>", html)


# --- the arrangement ------------------------------------------------------------------


def test_the_page_is_arranged_in_a_left_column_and_right_hand_panels(signed_in):
    html = page(signed_in, add_item(signed_in))
    assert html.count('class="item-layout"') == 1
    assert html.count('class="panel item-details"') == 1
    assert html.count('class="item-panels"') == 1
    # The details come first, so they are the left column.
    assert html.index('class="panel item-details"') < html.index('class="item-panels"')


def test_the_bar_and_status_drop_down_stay_above_the_panels_across_the_page(signed_in):
    html = page(signed_in, add_item(signed_in))
    layout = html.index('class="item-layout"')
    assert html.index('class="process"') < html.index('<select name="new_status">') < layout


def test_the_item_and_money_details_are_in_the_left_panel(signed_in):
    item = add_item(
        signed_in, make="Marantz", serial_number="SN-9", fault="Hum", purchase="45", fees="3.50"
    )
    left = details_panel(page(signed_in, item))
    assert headings(left) == ["Item", "Money"]
    for label in ("Item ID", "Code", "Make", "Model", "Serial number", "Fault", "Acquired"):
        assert f"<dt>{label}</dt>" in left, label
    for label in ("Purchase price", "Fees", "Parts", "Total cost"):
        assert f"<dt>{label}</dt>" in left, label
    assert "Marantz" in left and "SN-9" in left and "£45.00" in left and "£3.50" in left


def test_the_profit_appears_in_the_left_panel_once_sold(signed_in):
    item = add_item(signed_in, purchase="20")
    assert "<dt>Profit</dt>" not in details_panel(page(signed_in, item))
    to_listed(signed_in, item)
    press(signed_in, item, "sold", sale="75", sold_on="2026-12-10")
    left = details_panel(page(signed_in, item))
    assert "<dt>Sold</dt>" in left and "<dt>Profit</dt>" in left and "£55.00" in left


def test_every_other_part_is_a_panel_on_the_right_in_order(signed_in):
    html = page(signed_in, add_item(signed_in))
    assert headings(right_side(html)) == [
        "Repair seal", "Photos", "Documents", "Label", "Parts used", "Status history",
        "Repair log",
    ]  # fmt: skip


def test_nothing_is_missing_or_shown_twice(signed_in):
    html = page(signed_in, add_item(signed_in))
    every = headings(html)
    for name in (
        "Item",
        "Money",
        "Repair seal",
        "Photos",
        "Documents",
        "Label",
        "Parts used",
        "Status history",
        "Repair log",
    ):
        assert every.count(name) == 1, f"{name} appears {every.count(name)} times"


def test_each_form_is_still_on_the_page_once(signed_in):
    from test_document_pages import add_document

    add_document(signed_in)  # the link form only appears when the library has a document
    item = add_item(signed_in)
    html = page(signed_in, item)
    for action in ("status", "notes", "photos", "parts", "documents"):
        assert html.count(f'action="/items/{item}/{action}"') == 1, action


def test_the_two_columns_of_small_panels_hold_the_right_panels(signed_in):
    html = page(signed_in, add_item(signed_in))
    columns = right_side(html).split('<div class="panel-column">')[1:]
    assert len(columns) == 2
    assert headings(columns[0].split('<section class="panel wide">')[0]) == [
        "Repair seal",
        "Photos",
    ]
    assert headings(columns[1].split('<section class="panel wide">')[0]) == ["Documents", "Label"]


def test_parts_used_history_and_the_repair_log_are_full_width_below_the_columns(signed_in):
    html = page(signed_in, add_item(signed_in))
    right = right_side(html)
    assert right.index("</div>\n    </div>") < right.index('<section class="panel wide">')
    assert right.count('<section class="panel wide">') == 3
    wide = right.split('<section class="panel wide">')[1:]
    assert [headings(w) for w in wide] == [["Parts used"], ["Status history"], ["Repair log"]]


# --- well-formed ----------------------------------------------------------------------


def test_the_page_has_no_mismatched_or_unclosed_tags_in_any_state(signed_in):
    item = add_item(signed_in, make="Marantz", seal_details="Sticker 1")
    assert tag_problems(page(signed_in, item)) == []
    for new in ("diagnosing", "waiting_for_parts", "diagnosing", "repaired", "listed"):
        press(signed_in, item, new)
        assert tag_problems(page(signed_in, item)) == [], new
    press(signed_in, item, "sold", sale="50", sold_on="2026-12-10")
    assert tag_problems(page(signed_in, item)) == []


def test_the_page_is_well_formed_with_parts_notes_and_a_scrapped_item(signed_in):
    from test_stock_pages import add_component

    comp = add_component(signed_in, quantity="10")
    item = add_item(signed_in)
    post(
        signed_in,
        f"/items/{item}/parts",
        {"component_id": str(comp), "quantity": "2"},
        page=f"/items/{item}",
    )
    post(signed_in, f"/items/{item}/notes", {"body": "A note"}, page=f"/items/{item}")
    assert tag_problems(page(signed_in, item)) == []
    scrapped = add_item(signed_in)
    press(signed_in, scrapped, "diagnosing")
    press(signed_in, scrapped, "scrapped")
    assert tag_problems(page(signed_in, scrapped)) == []


def test_the_balance_check_really_notices_a_stray_closing_tag():
    assert tag_problems("<div><p>x</p></div></div>") != []
    assert tag_problems("<div><p>x</p>") != []
    assert tag_problems("<div><p>x</p></div>") == []


# --- the full-width block under the two columns ---------------------------------------


def split_wide(html):
    """(everything above the full-width block, the full-width block)."""
    above, below = html.split('<div class="item-wide">', 1)
    return above, below


def test_parts_used_and_everything_below_it_run_the_full_page_width(signed_in):
    html = page(signed_in, add_item(signed_in))
    above, wide = split_wide(html)
    assert html.count('class="item-wide"') == 1
    # None of the wide panels is inside the two-column layout, so none is beside the details.
    assert 'class="panel wide"' not in above
    assert [headings(w) for w in wide.split('<section class="panel wide">')[1:]] == [
        ["Parts used"],
        ["Status history"],
        ["Repair log"],
    ]
    # The block comes after the details panel and after the small panels.
    assert html.index("</aside>") < html.index('class="item-wide"')
    assert html.index('class="item-panels"') < html.index('class="item-wide"')
    assert headings(above)[-1] == "Label"


def test_the_full_width_block_is_not_inside_the_layout_grid(signed_in):
    from html.parser import HTMLParser

    class Depth(HTMLParser):
        def __init__(self):
            super().__init__()
            self.stack, self.wide_parents = [], None

        def handle_starttag(self, tag, attrs):
            classes = dict(attrs).get("class") or ""
            if tag == "div" and classes == "item-wide":
                self.wide_parents = [c for _, c in self.stack]
            if tag not in {"input", "br", "img", "meta", "link", "hr"}:
                self.stack.append((tag, classes))

        def handle_endtag(self, tag):
            while self.stack and self.stack.pop()[0] != tag:
                pass

    parser = Depth()
    parser.feed(page(signed_in, add_item(signed_in)))
    assert parser.wide_parents is not None
    assert "item-layout" not in parser.wide_parents and "item-panels" not in parser.wide_parents


def test_the_wide_block_has_spacing_in_the_stylesheet():
    css = (Path(__file__).resolve().parent.parent / "repair_tracker/static/style.css").read_text()
    assert ".item-wide {" in css

"""The Add and Edit forms for items and components are drawn in two columns."""

import re
from pathlib import Path

import pytest
from conftest import log_in
from test_item_pages import add_item
from test_stock_pages import add_component

CSS = (Path(__file__).resolve().parent.parent / "repair_tracker/static/style.css").read_text()


@pytest.fixture
def signed_in(client, user):
    log_in(client)
    return client


def form_of(client, url):
    html = client.get(url).get_data(as_text=True)
    return re.search(r"<form method=\"post\" class=\"two-col\">.*?</form>", html, re.S).group(0)


def names(form):
    return re.findall(r'<(?:input|textarea)[^>]*\sname="(\w+)"', form)


@pytest.mark.parametrize("url", ["/items/new", "/stock/new"])
def test_the_add_forms_use_the_two_column_layout(signed_in, url):
    form = form_of(signed_in, url)
    assert form.count('class="span-2"') >= 1 or "span-2" in form
    assert re.search(r'<button type="submit" class="span-2">Save</button>', form)


def test_the_edit_forms_use_it_too(signed_in):
    item, comp = add_item(signed_in), add_component(signed_in)
    assert "two-col" in form_of(signed_in, f"/items/{item}/edit")
    assert "two-col" in form_of(signed_in, f"/stock/{comp}/edit")


def test_every_item_field_is_still_there_once(signed_in):
    found = names(form_of(signed_in, "/items/new"))
    expected = [
        "csrf_token", "item_ref", "make", "model", "serial_number", "no_serial", "fault",
        "seal_details", "purchase", "fees", "acquired_on",
    ]  # fmt: skip
    assert found == expected


def test_every_component_field_is_still_there_once(signed_in):
    found = names(form_of(signed_in, "/stock/new"))
    assert found == [
        "csrf_token", "part_number", "description", "package", "location", "min_quantity",
        "quantity", "unit_cost",
    ]  # fmt: skip


def test_the_no_serial_tick_is_under_the_serial_number_and_save_spans_both_columns(signed_in):
    form = form_of(signed_in, "/items/new")
    # The tick is not spanning: it sits in the same cell as the serial number box, under it.
    assert 'class="check span-2"' not in form
    cell = re.search(r'<div class="field-group">(.*?)</div>', form, re.S).group(1)
    assert names(cell) == ["serial_number", "no_serial"]
    assert cell.index('name="serial_number"') < cell.index('name="no_serial"')
    assert "Enter the serial number, or tick the box" in cell
    # The two text areas sit side by side, so they are not spanning.
    assert re.search(r"<label>Fault\s*<textarea", form)


def test_the_enter_key_protection_is_kept(signed_in):
    for url in ("/items/new", "/stock/new"):
        form = form_of(signed_in, url)
        assert form.index("Do not save") < form.index(">Save</button>")
        assert 'hidden disabled tabindex="-1"' in form


def test_the_stylesheet_makes_two_columns_and_one_when_narrow():
    assert re.search(
        r"form\.two-col \{[^}]*grid-template-columns: repeat\(2, minmax\(0, 1fr\)\)", CSS
    )
    assert "form.two-col .span-2 { grid-column: 1 / -1; }" in CSS
    assert re.search(
        r"@media \(max-width: 45rem\) \{ form\.two-col \{ grid-template-columns: minmax\(0, 1fr\)",
        CSS,
    )


def test_the_form_is_wider_than_the_old_single_column():
    assert re.search(r"form\.two-col \{[^}]*max-width: 52rem", CSS)

import re

import pytest
from conftest import get_csrf_token, log_in
from test_item_pages import add_item, post


@pytest.fixture
def signed_in(client, user):
    log_in(client)
    return client


def add_component(client, **overrides):
    data = {
        "part_number": "100nF",
        "description": "Ceramic capacitor",
        "package": "0805",
        "location": "Drawer B3",
        "min_quantity": "5",
        "quantity": "10",
        "unit_cost": "0.20",
    }
    data.update(overrides)
    response = post(client, "/stock/new", data)
    assert response.status_code == 302, response.get_data(as_text=True)
    return int(re.search(r"/stock/(\d+)", response.headers["Location"]).group(1))


def page(client, url):
    return client.get(url).get_data(as_text=True)


# --- components -----------------------------------------------------------------------


def test_add_and_view_a_component(signed_in):
    cid = add_component(signed_in)
    html = page(signed_in, f"/stock/{cid}")
    assert "C-0001: 100nF" in html
    assert "Drawer B3" in html
    assert "<strong>10</strong>" in html
    assert "£0.20" in html


def test_component_form_errors_keep_what_was_typed(signed_in):
    response = post(
        signed_in, "/stock/new", {"part_number": "", "description": "Resistor", "quantity": "-3"}
    )
    html = response.get_data(as_text=True)
    assert response.status_code == 400
    assert "Enter a part number." in html
    assert "Enter a whole number for the quantity." in html
    assert 'value="Resistor"' in html


def test_duplicate_part_number_shows_an_error(signed_in):
    add_component(signed_in, part_number="2N3904")
    response = post(
        signed_in,
        "/stock/new",
        {"part_number": "2n3904", "description": "x", "package": "TO-92", "location": "A1"},
    )
    assert response.status_code == 400
    assert "already exists" in response.get_data(as_text=True)


def test_edit_component_details_but_not_the_quantity(signed_in):
    cid = add_component(signed_in)
    html = page(signed_in, f"/stock/{cid}/edit")
    assert 'name="quantity"' not in html
    assert 'name="unit_cost"' not in html
    post(
        signed_in,
        f"/stock/{cid}/edit",
        {
            "part_number": "100nF X7R",
            "description": "Ceramic capacitor",
            "package": "0805",
            "location": "Drawer C1",
            "min_quantity": "8",
        },
    )
    detail = page(signed_in, f"/stock/{cid}")
    assert "100nF X7R" in detail
    assert "Drawer C1" in detail
    assert "<strong>10</strong>" in detail


def test_unknown_component_is_a_404(signed_in):
    assert signed_in.get("/stock/99").status_code == 404
    assert post(signed_in, "/stock/99/receive", {"quantity": "1"}).status_code == 404


def test_receive_stock_through_the_page(signed_in):
    cid = add_component(signed_in, quantity="10", unit_cost="0.20")
    response = post(
        signed_in,
        f"/stock/{cid}/receive",
        {"quantity": "10", "unit_cost": "0.40", "note": "Order 77"},
        follow_redirects=True,
    )
    html = response.get_data(as_text=True)
    assert "Stock received." in html
    assert "<strong>20</strong>" in html
    assert "£0.30" in html  # the new average
    assert "Order 77" in html


def test_receive_rejects_bad_numbers(signed_in):
    cid = add_component(signed_in)
    for bad in [{"quantity": "0"}, {"quantity": "abc"}, {"quantity": "5", "unit_cost": "cheap"}]:
        response = post(signed_in, f"/stock/{cid}/receive", bad, follow_redirects=True)
        assert 'class="flash error"' in response.get_data(as_text=True)
    assert "<strong>10</strong>" in page(signed_in, f"/stock/{cid}")


def test_stock_check_through_the_page(signed_in):
    cid = add_component(signed_in, quantity="10")
    response = post(
        signed_in,
        f"/stock/{cid}/adjust",
        {"counted": "8", "reason": "Lost two"},
        follow_redirects=True,
    )
    html = response.get_data(as_text=True)
    assert "Stock corrected." in html
    assert "<strong>8</strong>" in html
    assert "Lost two" in html


def test_stock_check_without_a_reason_is_refused(signed_in):
    cid = add_component(signed_in)
    response = post(
        signed_in, f"/stock/{cid}/adjust", {"counted": "8", "reason": ""}, follow_redirects=True
    )
    assert "Give a reason for the stock check." in response.get_data(as_text=True)


def test_low_stock_list_and_highlight(signed_in):
    add_component(signed_in, part_number="plenty", quantity="50", min_quantity="5")
    add_component(signed_in, part_number="running-out", quantity="2", min_quantity="5")
    everything = page(signed_in, "/stock")
    low = page(signed_in, "/stock?low=1")
    assert "plenty" in everything and "running-out" in everything
    assert "running-out" in low and "plenty" not in low
    assert "1 part low" in page(signed_in, "/reports")


def test_markup_in_component_fields_is_shown_as_text(signed_in):
    evil = "<script>alert(1)</script>"
    cid = add_component(signed_in, part_number="X1", description=evil, location=evil)
    html = page(signed_in, f"/stock/{cid}") + page(signed_in, "/stock")
    assert evil not in html
    assert "&lt;script&gt;" in html


# --- parts on a repair ----------------------------------------------------------------


def test_use_a_part_on_a_repair_and_see_the_cost(signed_in):
    cid = add_component(signed_in, quantity="10", unit_cost="1.25")
    item = add_item(signed_in, purchase="20")
    response = post(
        signed_in,
        f"/items/{item}/parts",
        {"component_id": str(cid), "quantity": "2"},
        follow_redirects=True,
    )
    html = response.get_data(as_text=True)
    assert "Part added to the repair." in html
    assert "Used 2 x 100nF (Ceramic capacitor)." in html  # the repair log
    assert "£2.50" in html  # the cost of the parts
    assert "£22.50" in html  # purchase plus parts
    assert "<strong>8</strong>" in page(signed_in, f"/stock/{cid}")


def test_not_enough_stock_shows_a_message_and_changes_nothing(signed_in):
    cid = add_component(signed_in, quantity="2")
    item = add_item(signed_in)
    response = post(
        signed_in,
        f"/items/{item}/parts",
        {"component_id": str(cid), "quantity": "3"},
        follow_redirects=True,
    )
    assert "Not enough stock. Only 2 of 100nF left." in response.get_data(as_text=True)
    assert "<strong>2</strong>" in page(signed_in, f"/stock/{cid}")


@pytest.mark.parametrize(
    "data",
    [
        {"component_id": "", "quantity": "1"},
        {"component_id": "x", "quantity": "1"},
        {"component_id": "999", "quantity": "1"},
    ],
)
def test_bad_part_form_is_refused(signed_in, data):
    item = add_item(signed_in)
    response = post(signed_in, f"/items/{item}/parts", data, follow_redirects=True)
    assert 'class="flash error"' in response.get_data(as_text=True)


def test_remove_a_part_returns_it_to_stock(signed_in):
    cid = add_component(signed_in, quantity="10")
    item = add_item(signed_in)
    post(signed_in, f"/items/{item}/parts", {"component_id": str(cid), "quantity": "4"})
    html = page(signed_in, f"/items/{item}")
    line_id = re.search(rf"/items/{item}/parts/(\d+)/remove", html).group(1)
    response = post(signed_in, f"/items/{item}/parts/{line_id}/remove", {}, follow_redirects=True)
    assert "Part removed and returned to stock." in response.get_data(as_text=True)
    assert "No parts used yet." in response.get_data(as_text=True)
    assert "<strong>10</strong>" in page(signed_in, f"/stock/{cid}")


def sell_through_pages(client, item, price="120"):
    url = f"/items/{item}/status"
    for current, new in [
        ("acquired", "diagnosing"),
        ("diagnosing", "repaired"),
        ("repaired", "listed"),
    ]:
        post(client, url, {"from_status": current, "new_status": new})
    post(
        client,
        url,
        {"from_status": "listed", "new_status": "sold", "sale": price, "sold_on": "2026-12-10"},
    )


def test_profit_shows_once_sold_and_parts_are_locked(signed_in):
    cid = add_component(signed_in, quantity="10", unit_cost="1.25")
    item = add_item(signed_in, purchase="20", fees="2")
    post(signed_in, f"/items/{item}/parts", {"component_id": str(cid), "quantity": "2"})
    sell_through_pages(signed_in, item, price="120")
    html = page(signed_in, f"/items/{item}")
    assert "£95.50" in html  # 120 - 20 - 2 - 2.50
    assert "Parts cannot be changed on a sold or scrapped item." in html
    assert "Use part" not in html
    blocked = post(
        signed_in,
        f"/items/{item}/parts",
        {"component_id": str(cid), "quantity": "1"},
        follow_redirects=True,
    )
    assert "sold or scrapped" in blocked.get_data(as_text=True)


def test_dashboard_totals(signed_in):
    item = add_item(signed_in, purchase="20")
    sell_through_pages(signed_in, item, price="50")
    html = page(signed_in, "/reports")
    assert "Items sold" in html
    assert "£50.00" in html  # money in
    assert "£30.00" in html  # profit


def test_part_picker_lists_only_components_in_stock(signed_in):
    add_component(signed_in, part_number="have-some", quantity="3")
    add_component(signed_in, part_number="have-none", quantity="0")
    item = add_item(signed_in)
    html = page(signed_in, f"/items/{item}")
    assert "have-some" in html
    assert "have-none" not in html


# --- the stock check command ----------------------------------------------------------


def test_check_stock_command_passes_on_good_books(app, signed_in):
    add_component(signed_in)
    result = app.test_cli_runner().invoke(args=["check-stock"])
    assert result.exit_code == 0
    assert "consistent" in result.output


def test_check_stock_command_reports_a_mismatch(app, signed_in, db):
    cid = add_component(signed_in)
    db.execute("UPDATE components SET quantity = 99 WHERE id = ?", (cid,))
    db.commit()
    result = app.test_cli_runner().invoke(args=["check-stock"])
    assert result.exit_code != 0
    assert "quantity is 99 but its movements add up to 10" in result.output
    assert get_csrf_token(signed_in, "/items")  # the app itself still runs


@pytest.mark.parametrize("field", ["part_number", "description", "package", "location"])
@pytest.mark.parametrize("blank", ["", "  "])
def test_a_component_needs_a_part_number_description_package_and_location(signed_in, field, blank):
    data = {
        "part_number": "2N3904",
        "description": "NPN transistor",
        "package": "TO-92",
        "location": "A1",
        field: blank,
    }
    response = post(signed_in, "/stock/new", data)
    assert response.status_code == 400
    assert "Enter " in response.get_data(as_text=True)
    assert "2N3904" not in page(signed_in, "/stock") or field == "part_number"


def test_an_empty_stock_form_is_refused_with_a_message_for_each_missing_detail(signed_in):
    response = post(signed_in, "/stock/new", {})
    assert response.status_code == 400
    html = response.get_data(as_text=True)
    for message in (
        "Enter a part number.",
        "Enter a description.",
        "Enter a package.",
        "Enter a location.",
    ):
        assert message in html


def test_a_component_cannot_be_saved_with_those_details_removed(signed_in):
    cid = add_component(signed_in)
    data = {"part_number": "100nF", "description": "", "package": "0805", "location": "A1"}
    assert post(signed_in, f"/stock/{cid}/edit", data).status_code == 400
    assert "Ceramic capacitor" in page(signed_in, f"/stock/{cid}")


def test_the_stock_form_marks_the_required_fields_for_the_browser_too(signed_in):
    html = page(signed_in, "/stock/new")
    for name in ("part_number", "description", "package", "location"):
        assert " required" in re.search(rf'<input name="{name}"[^>]*>', html).group(0), name
    assert " required" not in re.search(r'<input name="quantity"[^>]*>', html).group(0)


def test_enter_in_a_field_does_not_save_the_stock_form(signed_in):
    cid = add_component(signed_in)
    for url in ("/stock/new", f"/stock/{cid}/edit"):
        html = page(signed_in, url)
        form = html.split('<form method="post" class="two-col">')[1].split("</form>")[0]
        buttons = re.findall(r'<button[^>]*type="submit"[^>]*>[^<]*</button>', form)
        assert len(buttons) == 2, url
        assert " disabled" in buttons[0] and "hidden" in buttons[0], url
        assert " disabled" not in buttons[1] and "Save" in buttons[1], url

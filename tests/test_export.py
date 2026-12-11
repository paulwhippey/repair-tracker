import csv
import io

import pytest
from conftest import log_in
from test_item_pages import add_item, post
from test_stock_pages import add_component, sell_through_pages

from repair_tracker import export


@pytest.fixture
def signed_in(client, user):
    log_in(client)
    return client


def download(client, url):
    response = client.get(url)
    assert response.status_code == 200, url
    text = response.get_data(as_text=True)
    assert text.startswith("\ufeff")  # the marker that lets Excel read it as UTF-8
    return response, list(csv.reader(io.StringIO(text.lstrip("\ufeff"))))


# --- safe_text ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("plain", "plain"),
        ("", ""),
        (None, ""),
        ("=1+1", "'=1+1"),
        ("+44 123", "'+44 123"),
        ("-5", "'-5"),
        ("@SUM(A1)", "'@SUM(A1)"),
        ("\t=1", "'\t=1"),
        ("a=b", "a=b"),
        (42, "42"),
    ],
)
def test_safe_text_defuses_formulas(value, expected):
    assert export.safe_text(value) == expected


# --- the files ------------------------------------------------------------------------


def test_downloads_are_csv_attachments_named_with_the_date(signed_in):
    for name, url in [
        ("items", "/export/items.csv"),
        ("components", "/export/components.csv"),
        ("stock-movements", "/export/stock-movements.csv"),
    ]:
        response = signed_in.get(url)
        assert response.mimetype == "text/csv"
        disposition = response.headers["Content-Disposition"]
        assert disposition.startswith("attachment")
        assert f"repair-tracker-{name}-" in disposition and disposition.endswith('.csv"')


def test_empty_exports_still_have_headers(signed_in):
    for url in ("/export/items.csv", "/export/components.csv", "/export/stock-movements.csv"):
        _, rows = download(signed_in, url)
        assert len(rows) == 1 and len(rows[0]) > 5


def test_items_export_has_one_row_per_item_with_money_in_pounds(signed_in):
    comp = add_component(signed_in, quantity="10", unit_cost="1.25")
    item = add_item(
        signed_in, serial_number="SN-1", seal_details="Sticker 0042", purchase="20", fees="2.50"
    )
    post(
        signed_in,
        f"/items/{item}/parts",
        {"component_id": str(comp), "quantity": "2"},
        page=f"/items/{item}",
    )
    sell_through_pages(signed_in, item, price="120")
    add_item(signed_in)  # an unsold one

    _, rows = download(signed_in, "/export/items.csv")
    header, sold, unsold = (
        rows[0],
        dict(zip(rows[0], rows[1], strict=True)),
        dict(zip(rows[0], rows[2], strict=True)),
    )
    assert len(rows) == 3
    assert sold["Item ID"] == "202612010001"
    assert sold["Code"] == "R-0001"
    assert sold["Serial number"] == "SN-1"
    assert sold["Seal details"] == "Sticker 0042"
    assert sold["Status"] == "sold"
    assert (sold["Purchase price"], sold["Fees"], sold["Parts cost"], sold["Total cost"]) == (
        "20.00",
        "2.50",
        "2.50",
        "25.00",
    )
    assert (sold["Sale price"], sold["Date sold"], sold["Profit"]) == (
        "120.00",
        "2026-12-10",
        "95.00",
    )
    assert (unsold["Status"], unsold["Sale price"], unsold["Profit"], unsold["Date sold"]) == (
        "acquired",
        "",
        "",
        "",
    )
    assert "Item ID" in header


def test_a_loss_is_written_with_a_minus_sign(signed_in):
    item = add_item(signed_in, purchase="50")
    sell_through_pages(signed_in, item, price="30")
    _, rows = download(signed_in, "/export/items.csv")
    assert dict(zip(rows[0], rows[1], strict=True))["Profit"] == "-20.00"


def test_the_export_profit_matches_the_item_page(signed_in, app):
    from repair_tracker import items, profit
    from repair_tracker.db import connect

    comp = add_component(signed_in, quantity="50", unit_cost="0.33")
    ids = []
    for purchase, fees, parts, price in [
        ("20", "1", 3, "60"),
        ("5", "0", 0, "4"),
        ("12", "0.5", 7, "50"),
    ]:
        item = add_item(signed_in, purchase=purchase, fees=fees)
        if parts:
            post(
                signed_in,
                f"/items/{item}/parts",
                {"component_id": str(comp), "quantity": str(parts)},
                page=f"/items/{item}",
            )
        sell_through_pages(signed_in, item, price=price)
        ids.append(item)

    _, rows = download(signed_in, "/export/items.csv")
    exported = [dict(zip(rows[0], row, strict=True))["Profit"] for row in rows[1:]]
    conn = connect(app.config["DATABASE"])
    expected = [f"{profit.summary(conn, items.get_item(conn, i))['profit'] / 100:.2f}" for i in ids]
    conn.close()
    assert exported == expected


def test_formula_text_in_a_field_is_defused_in_the_file(signed_in):
    add_item(
        signed_in,
        make='=HYPERLINK("http://evil.example","click")',
        fault="+1+1",
        serial_number="@x",
        seal_details="-2",
    )
    add_component(signed_in, part_number="=cmd", description="@bad", location="-x")
    _, items_rows = download(signed_in, "/export/items.csv")
    item = dict(zip(items_rows[0], items_rows[1], strict=True))
    assert item["Make"].startswith("'=")
    assert item["Fault"] == "'+1+1"
    assert item["Serial number"] == "'@x"
    assert item["Seal details"] == "'-2"
    _, comp_rows = download(signed_in, "/export/components.csv")
    comp = dict(zip(comp_rows[0], comp_rows[1], strict=True))
    assert (comp["Part number"], comp["Description"], comp["Location"]) == ("'=cmd", "'@bad", "'-x")


def test_commas_quotes_and_new_lines_survive(signed_in):
    tricky = 'Has, a comma and "quotes"\nand a new line'
    add_item(signed_in, fault=tricky)
    _, rows = download(signed_in, "/export/items.csv")
    assert dict(zip(rows[0], rows[1], strict=True))["Fault"] == tricky


def test_accents_and_pound_signs_survive(signed_in):
    add_item(signed_in, make="Müller £5 日本語")
    response = signed_in.get("/export/items.csv")
    assert "Müller £5 日本語" in response.data.decode("utf-8")


def test_components_export(signed_in):
    add_component(signed_in, part_number="100nF", quantity="10", unit_cost="0.20", min_quantity="5")
    _, rows = download(signed_in, "/export/components.csv")
    row = dict(zip(rows[0], rows[1], strict=True))
    assert row["Code"] == "C-0001"
    assert (row["In stock"], row["Reorder level"], row["Average cost"], row["Stock value"]) == (
        "10",
        "5",
        "0.20",
        "2.00",
    )


def test_stock_movements_export_keeps_minus_signs_on_numbers(signed_in):
    comp = add_component(signed_in, quantity="10", unit_cost="0.20")
    item = add_item(signed_in)
    post(
        signed_in,
        f"/items/{item}/parts",
        {"component_id": str(comp), "quantity": "3"},
        page=f"/items/{item}",
    )
    post(
        signed_in,
        f"/stock/{comp}/adjust",
        {"counted": "5", "reason": "=Lost some"},
        page=f"/stock/{comp}",
    )
    _, rows = download(signed_in, "/export/stock-movements.csv")
    table = [dict(zip(rows[0], row, strict=True)) for row in rows[1:]]
    assert [(r["What"], r["Change"]) for r in table] == [
        ("Opening stock", "10"),
        ("Used on a repair", "-3"),
        ("Stock check", "-2"),
    ]
    assert table[1]["Item ID"] == "202612010001"
    assert table[1]["Who"] == "alice"
    assert table[2]["Note"] == "'=Lost some"


def test_exports_need_a_login(app, signed_in):
    add_item(signed_in, make="Marantz")
    stranger = app.test_client()
    for url in ("/export/items.csv", "/export/components.csv", "/export/stock-movements.csv"):
        response = stranger.get(url)
        assert response.status_code == 302, url
        assert b"Marantz" not in response.data


def test_download_links_are_on_the_list_pages(signed_in):
    assert "/export/items.csv" in signed_in.get("/items").get_data(as_text=True)
    stock_page = signed_in.get("/stock").get_data(as_text=True)
    assert "/export/components.csv" in stock_page and "/export/stock-movements.csv" in stock_page

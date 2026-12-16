import html as htmllib
import re

import pytest
from conftest import log_in
from test_document_pages import PDF, add_document
from test_item_pages import add_item, post
from test_stock_pages import add_component, sell_through_pages


@pytest.fixture
def signed_in(client, user):
    log_in(client)
    return client


def get(client, url):
    return client.get(url)


def text(client, url):
    return client.get(url).get_data(as_text=True)


def column(html, index):
    """The text of one column of the table body, in the order shown."""
    body = html.split("<tbody>")[1].split("</tbody>")[0]
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", body, re.S)
    cells = [re.findall(r"<td[^>]*>(.*?)</td>", row, re.S) for row in rows]
    return [htmllib.unescape(re.sub(r"<[^>]+>", "", c[index])).strip() for c in cells]


def heading(html, label):
    """The <th> for a column, or None if the column is not a link."""
    for match in re.finditer(r"<th[^>]*>.*?</th>", html, re.S):
        if label in re.sub(r"<[^>]+>", "", match.group(0)):
            return match.group(0)
    return None


def set_blank(client, table, column, marker):
    """Make a field empty directly in the database, as it is on records made before it was
    required, which the forms can no longer make."""
    from repair_tracker.db import connect

    conn = connect(client.application.config["DATABASE"])
    conn.execute(f"UPDATE {table} SET {column} = '' WHERE {column} = ?", (marker,))  # noqa: S608
    conn.commit()
    conn.close()


# items columns, by position: code, item id, make, model, serial, status, acquired, sold,
# price, profit
CODE, ITEM_ID, MAKE, MODEL, SERIAL, STATUS, ACQUIRED, SOLD, PRICE, PROFIT = range(10)


def three_items(client):
    add_item(
        client,
        make="Sony",
        model="b",
        serial_number="SN-2",
        purchase="30",
        acquired_on="2026-12-02",
    )
    add_item(
        client,
        make="Marantz",
        model="2270",
        serial_number="SN-1",
        purchase="10",
        acquired_on="2026-12-03",
    )
    add_item(
        client,
        make="roberts",
        model="R200",
        serial_number="TEMP",
        purchase="20",
        acquired_on="2026-12-01",
    )
    # The form insists on a serial number, but older items can have none.
    set_blank(client, "items", "serial_number", "TEMP")


# --- items ----------------------------------------------------------------------------


def test_the_items_list_is_in_its_old_order_until_a_heading_is_clicked(signed_in):
    three_items(signed_in)
    html = text(signed_in, "/items")
    assert column(html, CODE) == ["R-0003", "R-0002", "R-0001"]  # newest first, as before
    assert 'aria-sort="descending"' in heading(html, "Code")
    assert "\u25bc" in heading(html, "Code")


def test_the_list_has_the_new_columns(signed_in):
    three_items(signed_in)
    html = text(signed_in, "/items")
    for label in (
        "Make",
        "Model",
        "Serial number",
        "Status",
        "Acquired",
        "Sold",
        "Price",
        "Profit",
    ):
        assert heading(html, label) is not None, label


@pytest.mark.parametrize(
    ("key", "index", "ascending"),
    [
        ("make", MAKE, ["Marantz", "roberts", "Sony"]),
        ("model", MODEL, ["2270", "b", "R200"]),
        ("price", PRICE, ["\u00a310.00", "\u00a320.00", "\u00a330.00"]),
        ("acquired", ACQUIRED, ["2026-12-01", "2026-12-02", "2026-12-03"]),
        ("item_id", ITEM_ID, ["202612010001", "202612020001", "202612030001"]),
        ("code", CODE, ["R-0001", "R-0002", "R-0003"]),
    ],
)
def test_each_heading_sorts_both_ways(signed_in, key, index, ascending):
    three_items(signed_in)
    assert column(text(signed_in, f"/items?sort={key}&dir=asc"), index) == ascending
    assert column(text(signed_in, f"/items?sort={key}&dir=desc"), index) == ascending[::-1]


def test_serial_number_blanks_go_last_either_way(signed_in):
    three_items(signed_in)
    assert column(text(signed_in, "/items?sort=serial&dir=asc"), SERIAL) == ["SN-1", "SN-2", ""]
    assert column(text(signed_in, "/items?sort=serial&dir=desc"), SERIAL) == ["SN-2", "SN-1", ""]


def test_clicking_a_heading_links_to_the_reverse_and_shows_the_arrow(signed_in):
    three_items(signed_in)
    html = text(signed_in, "/items?sort=make&dir=asc")
    head = heading(html, "Make")
    assert 'aria-sort="ascending"' in head and "\u25b2" in head
    assert "sort=make" in head and "dir=desc" in head  # a second click reverses it
    other = heading(html, "Model")
    assert "aria-sort" not in other and "dir=asc" in other  # another column starts ascending
    assert "\u25b2" not in other and "\u25bc" not in other


def test_status_sorts_in_workflow_order(signed_in):
    ids = [add_item(signed_in, make=f"m{i}") for i in range(3)]
    post(
        signed_in,
        f"/items/{ids[0]}/status",
        {"from_status": "acquired", "new_status": "diagnosing"},
        page=f"/items/{ids[0]}",
    )
    sell_through_pages(signed_in, ids[1])
    order = column(text(signed_in, "/items?sort=status&dir=asc"), STATUS)
    assert order == ["Acquired", "Diagnosing", "Sold"]
    assert column(text(signed_in, "/items?sort=status&dir=desc"), STATUS) == [
        "Sold",
        "Diagnosing",
        "Acquired",
    ]


def test_date_sold_and_profit_columns_show_and_sort_with_unsold_last(signed_in):
    first = add_item(signed_in, make="a", purchase="50", acquired_on="2026-12-01")
    second = add_item(signed_in, make="b", purchase="10", acquired_on="2026-12-02")
    add_item(signed_in, make="c", purchase="10", acquired_on="2026-12-03")
    sell_through_pages(signed_in, first, price="30")  # a loss of 20
    sell_through_pages(signed_in, second, price="90")  # a profit of 80
    asc = text(signed_in, "/items?sort=profit&dir=asc")
    desc = text(signed_in, "/items?sort=profit&dir=desc")
    assert column(asc, PROFIT) == ["-\u00a320.00", "\u00a380.00", ""]
    assert column(desc, PROFIT) == ["\u00a380.00", "-\u00a320.00", ""]
    assert column(text(signed_in, "/items?sort=sold&dir=asc"), SOLD) == [
        "2026-12-10",
        "2026-12-10",
        "",
    ]
    assert column(text(signed_in, "/items?sort=sold&dir=desc"), SOLD)[-1] == ""
    assert 'class="loss"' in asc and 'class="gain"' in asc


def test_profit_in_the_list_matches_the_item_page(signed_in):
    comp = add_component(signed_in, quantity="20", unit_cost="1.25")
    item = add_item(signed_in, purchase="20", fees="2.50")
    post(
        signed_in,
        f"/items/{item}/parts",
        {"component_id": str(comp), "quantity": "2"},
        page=f"/items/{item}",
    )
    sell_through_pages(signed_in, item, price="120")
    from_list = column(text(signed_in, "/items"), PROFIT)[0]
    page = text(signed_in, f"/items/{item}")
    assert f'<strong class="gain">{from_list}</strong>' in page


def links_in(html, marker):
    """The links in the paragraph that starts with marker, as {text: {parameter: value}}."""
    from urllib.parse import parse_qs, urlparse

    block = html.split(marker)[1].split("</p>")[0]
    found = {}
    for href, label in re.findall(r'<a href="([^"]+)"[^>]*>([^<]+)</a>', block):
        query = parse_qs(urlparse(htmllib.unescape(href)).query)
        found[label.strip()] = {key: values[0] for key, values in query.items()}
    return found


def test_the_status_filter_and_the_sort_work_together(signed_in):
    ids = [add_item(signed_in, make=m) for m in ("b", "a", "c")]
    for item in ids[:2]:
        post(
            signed_in,
            f"/items/{item}/status",
            {"from_status": "acquired", "new_status": "diagnosing"},
            page=f"/items/{item}",
        )
    html = text(signed_in, "/items?status=diagnosing&sort=make&dir=asc")
    assert column(html, MAKE) == ["a", "b"]
    # A click on a heading keeps the filter.
    assert "status=diagnosing" in heading(html, "Model")
    # A click on a filter keeps the sort, and each filter link says which filter it is.
    filters = links_in(html, '<p class="filters">')
    assert filters["Acquired"] == {"status": "acquired", "sort": "make", "dir": "asc"}
    assert filters["Diagnosing"] == {"status": "diagnosing", "sort": "make", "dir": "asc"}
    assert filters["All"] == {"sort": "make", "dir": "asc"}


def test_a_filter_link_does_not_invent_a_sort_when_none_was_chosen(signed_in):
    add_item(signed_in)
    html = text(signed_in, "/items")
    filters = html.split('<p class="filters">')[1].split("</p>")[0]
    assert "sort=" not in filters


@pytest.mark.parametrize(
    "query",
    [
        "sort=nope",
        "sort=",
        "sort=make&dir=sideways",
        "dir=up",
        "sort=make;DROP TABLE items",
        "sort=make'%20OR%20'1'='1",
        "sort=id",
        "sort=MAKE",
        "sort=make%00",
    ],
)
def test_a_bad_sort_in_the_address_is_refused_and_changes_nothing(signed_in, query):
    add_item(signed_in)
    assert get(signed_in, f"/items?{query}").status_code == 400
    assert get(signed_in, f"/stock?{query}").status_code == 400
    assert get(signed_in, f"/documents?{query}").status_code == 400
    assert "R-0001" in text(signed_in, "/items")  # the data is untouched


def test_a_sort_with_a_bad_status_is_still_refused(signed_in):
    assert get(signed_in, "/items?status=bogus&sort=make").status_code == 400


def test_markup_in_a_value_is_shown_as_text_in_the_sorted_list(signed_in):
    evil = "<script>alert(1)</script>"
    add_item(signed_in, make=evil, serial_number=evil)
    html = text(signed_in, "/items?sort=make&dir=asc")
    assert evil not in html
    assert "&lt;script&gt;" in html


def test_an_empty_list_still_works_with_a_sort(signed_in):
    assert "No items to show." in text(signed_in, "/items?sort=profit&dir=desc")


def test_lists_are_only_for_signed_in_users(app, signed_in):
    add_item(signed_in, make="Marantz")
    stranger = app.test_client()
    for url in ("/items?sort=make", "/stock?sort=part", "/documents?sort=title"):
        response = stranger.get(url)
        assert response.status_code == 302 and b"Marantz" not in response.data


# --- stock ----------------------------------------------------------------------------

# columns: code, part number, description, package, location, in stock, reorder at, average cost
S_CODE, S_PART, S_DESC, S_PKG, S_LOC, S_QTY, S_REORDER, S_COST = range(8)


def three_parts(client):
    add_component(
        client,
        part_number="resistor",
        location="B2",
        quantity="50",
        unit_cost="0.02",
        min_quantity="0",
    )
    add_component(
        client,
        part_number="Capacitor",
        location="TEMP",
        quantity="3",
        unit_cost="0.30",
        min_quantity="5",
    )
    set_blank(client, "components", "location", "TEMP")
    add_component(
        client,
        part_number="diode",
        location="A1",
        quantity="7",
        unit_cost="0.05",
        min_quantity="10",
    )


def test_stock_keeps_its_old_order_until_a_heading_is_clicked(signed_in):
    three_parts(signed_in)
    html = text(signed_in, "/stock")
    assert column(html, S_PART) == ["Capacitor", "diode", "resistor"]
    assert 'aria-sort="ascending"' in heading(html, "Part number")


@pytest.mark.parametrize(
    ("key", "index", "ascending"),
    [
        ("part", S_PART, ["Capacitor", "diode", "resistor"]),
        ("stock", S_QTY, ["3", "7", "50"]),
        ("cost", S_COST, ["\u00a30.05", "\u00a30.02", "\u00a30.30"]),
    ],
)
def test_stock_headings_sort(signed_in, key, index, ascending):
    three_parts(signed_in)
    if key == "cost":
        ascending = ["\u00a30.02", "\u00a30.05", "\u00a30.30"]
    assert column(text(signed_in, f"/stock?sort={key}&dir=asc"), index) == ascending
    assert column(text(signed_in, f"/stock?sort={key}&dir=desc"), index) == ascending[::-1]


def test_stock_with_no_location_goes_last_either_way(signed_in):
    three_parts(signed_in)
    assert column(text(signed_in, "/stock?sort=location&dir=asc"), S_LOC) == ["A1", "B2", ""]
    assert column(text(signed_in, "/stock?sort=location&dir=desc"), S_LOC) == ["B2", "A1", ""]


def test_the_low_stock_filter_and_the_sort_work_together(signed_in):
    three_parts(signed_in)
    html = text(signed_in, "/stock?low=1&sort=stock&dir=desc")
    assert column(html, S_PART) == ["diode", "Capacitor"]
    assert "low=1" in heading(html, "Part number")
    assert 'class="low"' in html


def test_unsortable_stock_columns_are_plain_headings(signed_in):
    three_parts(signed_in)
    html = text(signed_in, "/stock")
    for label in ("Description", "Package", "Reorder at"):
        assert "<a" not in heading(html, label)


# --- documents ------------------------------------------------------------------------

# columns: title, tags, size, added, added by, links
D_TITLE, D_TAGS, D_SIZE, D_ADDED, D_BY, D_LINKS = range(6)


def three_documents(client):
    add_document(client, title="beta manual", tags="radio", data=PDF + b"1" * 300)
    add_document(client, title="Alpha manual", tags="radio,tv", data=PDF + b"2" * 100)
    add_document(client, title="charlie notes", tags="tv", data=PDF + b"3" * 200)


def test_documents_keep_their_old_order_and_show_a_date_added(signed_in):
    three_documents(signed_in)
    html = text(signed_in, "/documents")
    assert column(html, D_TITLE) == ["Alpha manual", "beta manual", "charlie notes"]
    assert "Dec 2026" in column(html, D_ADDED)[0]


def test_documents_sort_by_title_and_added(app, signed_in):
    from repair_tracker.db import connect

    three_documents(signed_in)
    # Dates added only have one second of detail, and these were all added in the same second,
    # so give them real, different dates. Beta first, then Alpha, then charlie.
    conn = connect(app.config["DATABASE"])
    for title, day in (("beta manual", "01"), ("Alpha manual", "02"), ("charlie notes", "03")):
        conn.execute(
            "UPDATE documents SET created_at = ? WHERE title = ?",
            (f"2026-12-{day}T10:00:00Z", title),
        )
    conn.commit()
    conn.close()

    by_title_desc = column(text(signed_in, "/documents?sort=title&dir=desc"), D_TITLE)
    assert by_title_desc == ["charlie notes", "beta manual", "Alpha manual"]
    added_asc = column(text(signed_in, "/documents?sort=added&dir=asc"), D_TITLE)
    assert added_asc == ["beta manual", "Alpha manual", "charlie notes"]
    added_desc = column(text(signed_in, "/documents?sort=added&dir=desc"), D_TITLE)
    assert added_desc == ["charlie notes", "Alpha manual", "beta manual"]


def test_documents_sort_by_size(signed_in):
    three_documents(signed_in)
    # Sizes are in whole megabytes on the page, so check the order through the titles.
    assert column(text(signed_in, "/documents?sort=size&dir=asc"), D_TITLE) == [
        "Alpha manual", "charlie notes", "beta manual",
    ]  # fmt: skip
    assert column(text(signed_in, "/documents?sort=size&dir=desc"), D_TITLE) == [
        "beta manual", "charlie notes", "Alpha manual",
    ]  # fmt: skip


def test_the_tag_filter_and_the_sort_work_together(signed_in):
    three_documents(signed_in)
    html = text(signed_in, "/documents?tag=radio&sort=title&dir=desc")
    assert column(html, D_TITLE) == ["beta manual", "Alpha manual"]
    assert "tag=radio" in heading(html, "Size")
    assert "Showing documents tagged" in html
    # Following a tag link keeps the sort the person chose.
    assert re.search(
        r'href="/documents\?[^"]*tag=tv[^"]*sort=title|href="/documents\?[^"]*sort=title[^"]*tag=tv',
        html,
    )


def test_clicking_show_all_keeps_the_sort(signed_in):
    three_documents(signed_in)
    html = text(signed_in, "/documents?tag=radio&sort=size&dir=asc")
    show_all = re.search(r'<a href="([^"]+)">Show all</a>', html).group(1)
    assert "sort=size" in show_all and "tag=" not in show_all

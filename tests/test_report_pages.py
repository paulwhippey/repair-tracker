"""The Reports page, the top navigation and the report downloads."""

import re

import pytest

from repair_tracker import export
from tests.conftest import log_in


@pytest.fixture
def signed_in(client, user):
    log_in(client)
    return client


def test_navigation_order(signed_in):
    page = signed_in.get("/reports").get_data(as_text=True)
    nav = re.search(r"<nav>(.*?)</nav>", page, re.S).group(1)
    assert re.findall(r">([A-Za-z]+)</a>", nav) == ["Items", "Stock", "Documents", "Reports"]


def test_the_reports_page_is_at_reports(signed_in):
    page = signed_in.get("/reports").get_data(as_text=True)
    assert "<h1>Reports</h1>" in page
    assert page.count("<svg") == 4


def test_the_page_needs_a_login(client):
    assert client.get("/reports").status_code == 302
    assert client.get("/reports/money.csv").status_code == 302


def test_a_bad_year_is_refused(signed_in):
    for bad in ("abc", "1999", "20260"):
        assert signed_in.get(f"/reports?year={bad}").status_code == 400
        assert signed_in.get(f"/reports/money.csv?year={bad}").status_code == 400


def test_a_chosen_year_is_shown(signed_in):
    page = signed_in.get("/reports?year=2024").get_data(as_text=True)
    assert "Profit, 2024" in page
    assert "year=2024" in page


@pytest.mark.parametrize("name", sorted(export.REPORT_DOWNLOADS))
def test_every_download_works(signed_in, name):
    response = signed_in.get(f"/reports/{name}.csv?year=2025")
    assert response.status_code == 200
    assert response.mimetype == "text/csv"
    assert response.get_data(as_text=True).startswith("\ufeff")
    assert f"report-{name}-2025-" in response.headers["Content-Disposition"]


def test_an_unknown_download_is_not_found(signed_in):
    assert signed_in.get("/reports/nothing.csv").status_code == 404


def test_the_page_links_to_every_download(signed_in):
    page = signed_in.get("/reports").get_data(as_text=True)
    for name in export.REPORT_DOWNLOADS:
        assert f"/reports/{name}.csv" in page


def test_a_sale_shows_in_the_page_and_the_downloads(signed_in):
    from tests.test_item_pages import post
    from tests.test_stock_pages import add_component, add_item, sell_through_pages

    cid = add_component(signed_in, part_number="=SUM(1)", quantity="10", unit_cost="1.25")
    item = add_item(signed_in, purchase="20", fees="2")
    post(signed_in, f"/items/{item}/parts", {"component_id": str(cid), "quantity": "2"})
    sell_through_pages(signed_in, item, price="120")
    page = signed_in.get("/reports?year=2026").get_data(as_text=True)
    assert "£95.50" in page
    profit = signed_in.get("/reports/profit.csv?year=2026").get_data(as_text=True)
    assert "2026-12,1,120.00,24.50" in profit
    assert "95.50" in profit
    used = signed_in.get("/reports/parts-used.csv?year=2026").get_data(as_text=True)
    assert "'=SUM(1)" in used

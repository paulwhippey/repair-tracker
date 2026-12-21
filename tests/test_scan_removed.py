"""The Scan page was removed: the header search box already opens a record from a scanned code."""

import pytest
from conftest import log_in


@pytest.fixture
def signed_in(client, user):
    log_in(client)
    return client


def test_there_is_no_scan_page(app, signed_in):
    assert signed_in.get("/scan").status_code == 404
    assert signed_in.get("/scan?code=R-0001").status_code == 404
    assert not [r for r in app.url_map.iter_rules() if "scan" in r.rule]


def test_there_is_no_scan_link_in_the_header(signed_in):
    for url in ("/items", "/stock", "/documents", "/reports", "/config"):
        html = signed_in.get(url).get_data(as_text=True)
        assert ">Scan</a>" not in html and 'accesskey="g"' not in html, url
        assert 'accesskey="s"' in html  # the search box, which does the scanning, stays


def test_the_search_box_still_opens_a_scanned_code(signed_in):
    assert signed_in.get("/search?q=R-9999").status_code == 200  # an unknown code says so

"""The words in the top bar (links and buttons) are drawn the same way."""

import re
from pathlib import Path

import pytest
from conftest import log_in

CSS = (Path(__file__).resolve().parent.parent / "repair_tracker/static/style.css").read_text()


@pytest.fixture
def signed_in(client, user):
    log_in(client)
    return client


def rule(selector):
    match = re.search(r"^" + re.escape(selector) + r" \{([^}]*)\}", CSS, re.M)
    assert match, selector
    return match.group(1)


def declarations(text):
    return dict(
        (k.strip(), v.strip()) for k, v in (d.split(":", 1) for d in text.split(";") if ":" in d)
    )


def test_header_buttons_match_header_links():
    link, button = declarations(rule("header a")), declarations(rule("header button"))
    assert button["font"] == "inherit"  # the page's font, not the browser's button font
    assert button["font-weight"] == link["font-weight"] == "600"
    assert button["color"] == link["color"] == "#fff"
    assert button["background"] == "none" and button["padding"] == "0"


def test_the_header_words_get_the_same_hover_and_focus_underline():
    assert "header button:hover" in CSS and "header button:focus-visible" in CSS
    assert "header a:hover" in CSS and "text-decoration: underline" in CSS


def test_the_bar_has_a_link_or_button_for_each_word(signed_in):
    html = signed_in.get("/items").get_data(as_text=True)
    header = html.split("<header>", 1)[1].split("</header>", 1)[0]
    for word in ("Items", "Stock", "Documents", "Reports", "Config"):
        assert re.search(rf"<a [^>]*>{word}</a>", header), word
    for word in ("Search", "Sign out"):
        assert re.search(rf"<button type=\"submit\">{word}</button>", header), word

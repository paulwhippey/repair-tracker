"""The colour scheme chosen on the Config page."""

import re
from pathlib import Path

import pytest
from conftest import get_csrf_token, log_in

from repair_tracker import settings, themes

CSS = (Path(__file__).resolve().parent.parent / "repair_tracker/static/style.css").read_text()


@pytest.fixture
def signed_in(client, user):
    log_in(client)
    return client


def choose(client, name, follow=True):
    token = get_csrf_token(client, "/config")
    return client.post(
        "/config/theme", data={"csrf_token": token, "theme": name}, follow_redirects=follow
    )


def html(response):
    return response.get_data(as_text=True)


def theme_of(page):
    return re.search(r'<html lang="en-GB" data-theme="([^"]*)"', page).group(1)


# --- the schemes themselves -----------------------------------------------------------


def test_the_default_is_a_scheme_and_comes_first():
    assert themes.DEFAULT in themes.SCHEMES and next(iter(themes.SCHEMES)) == themes.DEFAULT


@pytest.mark.parametrize("name", list(themes.SCHEMES))
def test_every_scheme_is_readable(name):
    _, accent, soft, chip, page = themes.SCHEMES[name]
    assert themes.contrast("#ffffff", accent) >= 4.5  # white text on the header and buttons
    assert themes.contrast(accent, chip) >= 4.5  # tag text on its chip
    assert themes.contrast("#1a1a1a", soft) >= 4.5  # body text on the tint
    assert themes.contrast("#1a1a1a", page) >= 4.5  # body text on the page
    for colour in (accent, soft, chip, page):
        assert re.fullmatch(r"#[0-9a-f]{6}", colour)


def test_contrast_is_worked_out_correctly():
    assert themes.contrast("#000000", "#ffffff") == pytest.approx(21.0)
    assert themes.contrast("#ffffff", "#ffffff") == pytest.approx(1.0)
    assert themes.contrast("#777777", "#ffffff") < 4.5 < themes.contrast("#595959", "#ffffff")


@pytest.mark.parametrize("name", list(themes.SCHEMES))
def test_the_stylesheet_has_each_scheme_with_the_same_values(name):
    _, accent, soft, chip, page = themes.SCHEMES[name]
    line = next(
        row for row in CSS.splitlines() if f'html[data-theme="{name}"]' in row and "--accent" in row
    )
    assert f"--accent: {accent};" in line and f"--accent-soft: {soft};" in line
    assert f"--chip: {chip};" in line and f"--page: {page};" in line
    assert f'[data-theme-sample="{name}"]' in line


def test_the_stylesheet_has_no_scheme_that_themes_does_not_know():
    names = set(re.findall(r'html\[data-theme="([^"]+)"\]', CSS))
    assert names == set(themes.SCHEMES)


def test_the_default_applies_with_no_attribute_at_all():
    assert re.search(r"^:root, html\[data-theme=\"slate\"\]", CSS, re.M)


def test_the_stylesheet_uses_the_variables_not_the_old_fixed_colours():
    body = CSS.split("--- Colour schemes", 1)[1].split("\n", 12)[-1]
    assert "#1f3a4d" not in body
    assert "var(--accent)" in body and "var(--chip)" in body and "var(--page)" in body


def test_choose_ignores_anything_that_is_not_a_scheme():
    for bad in (None, "", "pink", "BLUE", "blue ", 5, ["blue"], '"><script>'):
        assert themes.choose(bad) == themes.DEFAULT and not themes.valid(bad)
    assert themes.choose("blue") == "blue"


# --- the setting ----------------------------------------------------------------------


def test_default_when_nothing_is_stored(db):
    assert settings.theme(db) == themes.DEFAULT


def test_a_stored_bad_value_falls_back_to_the_default(db, user):
    uid = db.execute("SELECT id FROM users").fetchone()[0]
    settings.put(db, uid, themes.SETTING, '"><script>alert(1)</script>')
    assert settings.theme(db) == themes.DEFAULT


# --- the pages ------------------------------------------------------------------------


def test_every_page_carries_the_scheme(signed_in, app):
    for url in ("/items", "/stock", "/documents", "/reports", "/config"):
        assert theme_of(html(signed_in.get(url))) == "slate", url
    assert theme_of(html(app.test_client().get("/login"))) == "slate"


def test_the_config_page_offers_every_scheme_with_the_current_one_ticked(signed_in):
    page = html(signed_in.get("/config"))
    for key, scheme in themes.SCHEMES.items():
        assert f'name="theme" value="{key}"' in page and scheme[0] in page
        assert f'data-theme-sample="{key}"' in page
    assert len(re.findall(r'name="theme" value="\w+" checked', page)) == 1
    assert 'name="theme" value="slate" checked' in page
    assert "Save colour scheme" in page


def test_choosing_a_scheme_changes_every_page_including_sign_in(signed_in, app):
    response = choose(signed_in, "green")
    assert "Colour scheme changed to Green." in html(response)
    assert 'name="theme" value="green" checked' in html(response)
    for url in ("/items", "/stock", "/documents", "/reports", "/config"):
        assert theme_of(html(signed_in.get(url))) == "green", url
    # It is for everyone, so a person who has not signed in sees it too.
    assert theme_of(html(app.test_client().get("/login"))) == "green"


def test_it_can_be_changed_back(signed_in):
    choose(signed_in, "purple")
    choose(signed_in, "slate")
    assert theme_of(html(signed_in.get("/items"))) == "slate"


def test_choosing_the_one_in_use_says_so_and_changes_nothing(signed_in, db):
    choose(signed_in, "blue")
    count = db.execute("SELECT count(*) FROM activity").fetchone()[0]
    assert "already in use" in html(choose(signed_in, "blue"))
    assert db.execute("SELECT count(*) FROM activity").fetchone()[0] == count


def test_the_change_is_in_the_activity_log(signed_in, db):
    choose(signed_in, "teal")
    row = db.execute(
        "SELECT action, target FROM activity WHERE action = 'setting_changed' ORDER BY id DESC"
    ).fetchone()
    assert tuple(row) == ("setting_changed", "theme")


@pytest.mark.parametrize("bad", ["", "pink", "BLUE", "../../etc", '"><script>alert(1)</script>'])
def test_a_name_that_is_not_a_scheme_is_refused_and_nothing_changes(signed_in, bad):
    choose(signed_in, "blue")
    response = choose(signed_in, bad)
    assert "Choose one of the colour schemes" in html(response)
    page = html(signed_in.get("/items"))
    assert theme_of(page) == "blue" and "<script>alert(1)" not in page


def test_no_choice_at_all_is_refused(signed_in):
    token = get_csrf_token(signed_in, "/config")
    response = signed_in.post("/config/theme", data={"csrf_token": token}, follow_redirects=True)
    assert "Choose one of the colour schemes" in html(response)


def test_a_stored_bad_value_never_reaches_a_page(signed_in, db):
    uid = db.execute("SELECT id FROM users").fetchone()[0]
    settings.put(db, uid, themes.SETTING, '"><script>alert(1)</script>')
    page = html(signed_in.get("/items"))
    assert "<script>alert(1)" not in page and theme_of(page) == "slate"


def test_the_pages_still_work_under_every_scheme(signed_in):
    for name in themes.SCHEMES:
        choose(signed_in, name)
        for url in ("/items", "/stock", "/config", "/host"):
            assert signed_in.get(url).status_code == 200, (name, url)


# --- safety ---------------------------------------------------------------------------


def test_choosing_needs_a_login(app):
    visitor = app.test_client()
    token = get_csrf_token(visitor, "/login")
    response = visitor.post("/config/theme", data={"csrf_token": token, "theme": "blue"})
    assert response.status_code == 302 and "/login" in response.headers["Location"]
    assert theme_of(html(visitor.get("/login"))) == "slate"


def test_choosing_needs_a_csrf_token(signed_in):
    assert signed_in.post("/config/theme", data={"theme": "blue"}).status_code == 400
    assert theme_of(html(signed_in.get("/items"))) == "slate"


def test_a_backup_holds_the_choice(signed_in, db):
    choose(signed_in, "burgundy")
    assert db.execute("SELECT value FROM settings WHERE name = 'theme'").fetchone()[0] == "burgundy"

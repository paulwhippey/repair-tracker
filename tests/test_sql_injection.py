"""SQL injection: text typed into every form and address is data, never part of a query.

Every query in the app passes what a person typed as a bound value. The few that build SQL from
text (sorting, and the SQL files for migrations) take it from fixed lists in the code. These
tests send the usual attack strings everywhere text can go, and check that nothing breaks, that
no table is touched, that the text is stored and shown exactly as typed (and escaped on the
page), and that the attack did not do what it asks.
"""

import ast
import re

import pytest
from conftest import get_csrf_token, log_in
from test_document_pages import add_document
from test_item_pages import add_item, post
from test_stock_pages import add_component

ATTACKS = [
    "'; DROP TABLE items; --",
    "x'); DELETE FROM users; --",
    "' OR '1'='1",
    '" OR 1=1 --',
    "1; UPDATE items SET status='sold'; --",
    "' UNION SELECT username, password_hash, 1, 2, 3 FROM users --",
    "Robert'); DROP TABLE components;--",
    "%' OR name LIKE '%",
    "\\'; DROP TABLE notes; --",
    'NEAR(a b) OR * AND NOT "',  # search engine syntax
]
TABLES = (
    "users items components notes documents status_changes parts_used stock_movements "
    "settings activity favicon branding"
).split()


@pytest.fixture
def signed_in(client, user):
    log_in(client)
    return client


def counts(db):
    return {t: db.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in TABLES}  # nosec B608


def intact(db, before, **changed):
    """Every table still exists, and only the ones named have changed in size."""
    now = counts(db)
    for table in TABLES:
        assert now[table] == before[table] + changed.get(table, 0), table
    assert db.execute("SELECT count(*) FROM users WHERE username = 'alice'").fetchone()[0] == 1
    assert db.execute("SELECT count(*) FROM items WHERE status = 'sold'").fetchone()[0] == 0


@pytest.fixture
def seeded(signed_in, db):
    item = add_item(signed_in)
    comp = add_component(signed_in)
    doc = add_document(signed_in)
    return item, comp, doc, counts(db)


# --- text stored by the forms ---------------------------------------------------------


@pytest.mark.parametrize("attack", ATTACKS)
def test_item_fields_hold_the_text_literally(signed_in, db, attack):
    before = counts(db)
    item = add_item(
        signed_in,
        make=attack,
        model=attack,
        serial_number=attack,
        fault=attack,
        seal_details=attack,
    )
    row = db.execute("SELECT * FROM items WHERE id = ?", (item,)).fetchone()
    for column in ("make", "model", "serial_number", "fault", "seal_details"):
        assert row[column] == attack, column
    intact(db, before, items=1, status_changes=1, activity=1)
    page = signed_in.get(f"/items/{item}").get_data(as_text=True)
    assert 200 == signed_in.get(f"/items/{item}").status_code
    assert "<script" not in page


@pytest.mark.parametrize("attack", ATTACKS)
def test_editing_an_item_with_an_attack_changes_only_that_item(seeded, signed_in, db, attack):
    item, _, _, before = seeded
    other = add_item(signed_in, make="Other", serial_number="SN-9")
    before = counts(db)
    response = post(
        signed_in,
        f"/items/{item}/edit",
        {"make": attack, "model": attack, "serial_number": attack, "purchase": "1", "fees": "0",
         "acquired_on": "2026-12-01", "item_ref": ""},
        page=f"/items/{item}/edit",
    )  # fmt: skip
    assert response.status_code in (302, 400)
    intact(db, before, activity=1 if response.status_code == 302 else 0)
    assert db.execute("SELECT make FROM items WHERE id = ?", (other,)).fetchone()[0] == "Other"


@pytest.mark.parametrize("attack", ATTACKS)
def test_component_fields(signed_in, db, attack):
    before = counts(db)
    short = attack[:30]  # the package field allows 40 characters
    comp = add_component(
        signed_in, part_number=short, description=attack, package=short, location=short
    )
    row = db.execute("SELECT * FROM components WHERE id = ?", (comp,)).fetchone()
    assert (row["part_number"], row["description"]) == (short, attack)
    assert (row["package"], row["location"]) == (short, short)
    now = counts(db)
    assert now["components"] == before["components"] + 1
    assert now["users"] == before["users"] and now["items"] == before["items"]
    assert signed_in.get(f"/stock/{comp}").status_code == 200


@pytest.mark.parametrize("attack", ATTACKS)
def test_notes_and_document_titles_and_tags(seeded, signed_in, db, attack):
    item, _, doc, before = seeded
    response = post(signed_in, f"/items/{item}/notes", {"body": attack}, page=f"/items/{item}")
    assert response.status_code == 302
    assert db.execute("SELECT body FROM notes WHERE kind = 'note'").fetchone()[0] == attack
    response = post(
        signed_in,
        f"/documents/{doc}/edit",
        {"title": attack, "tags": attack},
        page=f"/documents/{doc}/edit",
    )
    assert response.status_code in (302, 400)
    now = counts(db)
    for table in TABLES:
        if table not in ("notes", "activity", "documents"):
            assert now[table] == before[table], table
    assert now["notes"] == before["notes"] + 1 and now["documents"] == before["documents"]


@pytest.mark.parametrize("attack", ATTACKS)
def test_stock_forms(seeded, signed_in, db, attack):
    _, comp, _, _ = seeded
    before = counts(db)
    for url, data in (
        (f"/stock/{comp}/receive", {"quantity": attack, "unit_cost": attack}),
        (f"/stock/{comp}/check", {"counted": attack, "note": attack}),
    ):
        response = post(signed_in, url, data, page=f"/stock/{comp}")
        assert response.status_code in (302, 400, 404), url
    now = counts(db)
    assert {k: now[k] for k in TABLES if k not in ("activity", "stock_movements")} == {
        k: before[k] for k in TABLES if k not in ("activity", "stock_movements")
    }


# --- sign-in, search and the address --------------------------------------------------


@pytest.mark.parametrize("attack", ATTACKS)
def test_sign_in_cannot_be_got_round(client, user, db, attack):
    before = counts(db)
    for username, password in ((attack, attack), ("alice", attack), (attack, "anything")):
        token = get_csrf_token(client)
        response = client.post(
            "/login", data={"username": username, "password": password, "csrf_token": token}
        )
        assert response.status_code in (200, 400, 429)
        assert client.get("/items").status_code == 302  # still not signed in
    assert counts(db) == before or counts(db)["activity"] >= before["activity"]
    assert counts(db)["users"] == before["users"]


@pytest.mark.parametrize("attack", ATTACKS)
def test_search_and_codes(seeded, signed_in, db, attack):
    _, _, _, before = seeded
    for query in (attack, f"R-{attack}", f"C-1 {attack}"):
        assert signed_in.get("/search", query_string={"q": query}).status_code == 200
    intact(db, before)


@pytest.mark.parametrize("attack", ATTACKS)
def test_filters_sorting_and_paging_in_the_address(seeded, signed_in, db, attack):
    _, _, _, before = seeded
    for url, params in (
        ("/items", {"make": attack}),
        ("/items", {"status": attack}),
        ("/items", {"from": attack}),
        ("/items", {"to": attack}),
        ("/items", {"sort": attack}),
        ("/items", {"dir": attack}),
        ("/items", {"page": attack}),
        ("/stock", {"sort": attack}),
        ("/stock", {"filter": attack}),
        ("/documents", {"tag": attack}),
        ("/documents", {"sort": attack}),
        ("/reports", {"year": attack}),
        ("/photos/" + attack, {}),
    ):
        response = signed_in.get(url, query_string=params)
        assert response.status_code in (200, 302, 400, 404), (url, params)
        assert response.status_code != 500, (url, params)
    intact(db, before)


def test_a_make_filter_with_a_quote_matches_nothing_and_everything_survives(seeded, signed_in, db):
    _, _, _, before = seeded
    page = signed_in.get("/items", query_string={"make": "' OR '1'='1"}).get_data(as_text=True)
    assert "R-0001" not in page
    intact(db, before)


# --- settings -------------------------------------------------------------------------


@pytest.mark.parametrize("attack", ATTACKS)
def test_settings_forms(signed_in, db, attack):
    before = counts(db)
    for url, data in (
        ("/config/theme", {"theme": attack}),
        ("/config/printer", {"address": attack, "density": attack}),
    ):
        response = post(signed_in, url, data, page="/config")
        assert response.status_code in (302, 400), url
    assert counts(db)["settings"] == before["settings"]
    intact(db, before, settings=0, activity=0)


# --- what the page shows is escaped ---------------------------------------------------


def test_stored_text_is_escaped_when_shown(signed_in):
    attack = "<script>alert('x')</script>' OR 1=1 --"
    item = add_item(signed_in, make=attack, fault=attack)
    page = signed_in.get(f"/items/{item}").get_data(as_text=True)
    assert "<script>alert" not in page and "&lt;script&gt;" in page
    results = signed_in.get("/search", query_string={"q": "script alert"}).get_data(as_text=True)
    assert "<script>alert" not in results


# --- the code itself ------------------------------------------------------------------


def test_no_query_is_built_from_text_a_person_typed():
    """Every call to execute() is given a plain string, or a name that is a plain string passed
    in from inside the code, never an f-string, a format or a sum of strings."""
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "repair_tracker"
    problems = []
    for path in sorted(root.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text())):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in {"execute", "executemany", "executescript"}
                and node.args
                and isinstance(node.args[0], (ast.JoinedStr, ast.BinOp, ast.Call))
                and not (isinstance(node.args[0], ast.BinOp) and _all_constants(node.args[0]))
            ):
                problems.append(f"{path.name}:{node.lineno}")
    assert problems == []


def _all_constants(node):
    """A long query written as pieces joined with +, with nothing from outside."""
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _all_constants(node.left) and _all_constants(node.right)
    return False


def test_the_search_expression_is_built_from_plain_words_only():
    from repair_tracker import search

    for attack in ATTACKS:
        match = search.build_match(attack)
        if match is not None:
            # Only quoted words, each matched as the start of a word. No operator survives.
            assert re.fullmatch(r'"[^\W_]+"\*( "[^\W_]+"\*)*', match), match

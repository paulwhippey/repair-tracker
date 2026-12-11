import pytest

from repair_tracker import users

PASSWORD = "correct horse battery"


def test_password_is_stored_hashed(db):
    users.create_user(db, "bob", PASSWORD)
    stored = db.execute("SELECT password_hash FROM users WHERE username = 'bob'").fetchone()[0]
    assert stored != PASSWORD
    assert PASSWORD not in stored
    assert stored.startswith("scrypt:")


def test_same_password_gives_different_hashes(db):
    users.create_user(db, "bob", PASSWORD)
    users.create_user(db, "carol", PASSWORD)
    hashes = [r[0] for r in db.execute("SELECT password_hash FROM users")]
    assert hashes[0] != hashes[1]


def test_username_must_be_unique_ignoring_case(db):
    users.create_user(db, "bob", PASSWORD)
    with pytest.raises(ValueError, match="already taken"):
        users.create_user(db, "BOB", PASSWORD)


def test_short_password_is_refused(db):
    with pytest.raises(ValueError, match="at least 12"):
        users.create_user(db, "bob", "short")
    assert db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0


@pytest.mark.parametrize("name", ["", "ab", "has space", "semi;colon", "x" * 33])
def test_bad_usernames_are_refused(db, name):
    with pytest.raises(ValueError, match="Username"):
        users.create_user(db, name, PASSWORD)


def test_creating_a_user_is_logged(db):
    user_id = users.create_user(db, "bob", PASSWORD)
    row = db.execute("SELECT user_id, action, target FROM activity").fetchone()
    assert tuple(row) == (user_id, "user_created", "bob")

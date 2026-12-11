"""Creating users. There is no sign-up page. Accounts are made from the command line."""

import re
import sqlite3

from werkzeug.security import generate_password_hash

from . import activity

USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")
MIN_PASSWORD_LENGTH = 12


def create_user(db: sqlite3.Connection, username: str, password: str) -> int:
    """Create a user and return their id. Raises ValueError for anything invalid."""
    if not USERNAME_PATTERN.match(username):
        raise ValueError("Username must be 3 to 32 letters, numbers, dots, dashes or underscores.")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
    try:
        # The hash includes its own random salt and the algorithm settings (scrypt).
        cursor = db.execute(
            "INSERT INTO users (username, password_hash) VALUES (?, ?)",
            (username, generate_password_hash(password)),
        )
    except sqlite3.IntegrityError:
        raise ValueError("That username is already taken.") from None
    user_id = cursor.lastrowid
    activity.record(db, user_id, "user_created", username)
    db.commit()
    return user_id

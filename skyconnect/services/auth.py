"""Authentication (NFR-SEC-03). Salted password hashes, account lockout after
repeated failures, and one generic error message so attackers can't tell which
usernames exist."""
from datetime import datetime, timedelta, timezone

from werkzeug.security import check_password_hash, generate_password_hash

from ..db import transaction, utcnow
from . import audit
from .errors import ValidationError

MAX_ATTEMPTS = 5
LOCKOUT_MINUTES = 15
GENERIC_ERROR = "Invalid username or password."
# Compared against when the username doesn't exist, so the response takes about
# the same time either way.
_DUMMY_HASH = generate_password_hash("not-a-real-password")


def authenticate(conn, username: str, password: str):
    username = (username or "").strip().lower()
    if not username or not password or len(username) > 64 or len(password) > 128:
        raise ValidationError(GENERIC_ERROR)

    user = conn.execute("SELECT * FROM AppUser WHERE username = ?", (username,)).fetchone()
    if user is None:
        check_password_hash(_DUMMY_HASH, password)
        with transaction(conn):
            audit.record(conn, username, "LOGIN_FAILED", None, {"reason": "unknown user"})
        raise ValidationError(GENERIC_ERROR)

    now = datetime.now(timezone.utc)
    if user["locked_until"] and datetime.fromisoformat(user["locked_until"]) > now:
        with transaction(conn):
            audit.record(conn, username, "LOGIN_BLOCKED", None, {"reason": "locked"})
        raise ValidationError("This account is temporarily locked after too many failed "
                              "attempts. Try again later or contact support.")

    if not check_password_hash(user["password_hash"], password):
        attempts = user["failed_attempts"] + 1
        locked = (now + timedelta(minutes=LOCKOUT_MINUTES)).isoformat() \
            if attempts >= MAX_ATTEMPTS else None
        with transaction(conn):
            conn.execute("UPDATE AppUser SET failed_attempts = ?, locked_until = ?"
                         " WHERE user_id = ?",
                         (0 if locked else attempts, locked, user["user_id"]))
            audit.record(conn, username, "LOGIN_FAILED", None,
                         {"attempt": attempts, "locked": bool(locked)})
        raise ValidationError(GENERIC_ERROR)

    with transaction(conn):
        conn.execute("UPDATE AppUser SET failed_attempts = 0, locked_until = NULL"
                     " WHERE user_id = ?", (user["user_id"],))
        audit.record(conn, username, "LOGIN_OK", None, {"role": user["role"]})
    return user


def load_user(conn, user_id):
    if user_id is None:
        return None
    return conn.execute("SELECT user_id, username, role, passenger_id FROM AppUser"
                        " WHERE user_id = ?", (user_id,)).fetchone()


__all__ = ["authenticate", "load_user", "utcnow"]

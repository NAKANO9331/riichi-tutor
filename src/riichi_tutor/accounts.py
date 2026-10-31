import base64
import hashlib
import hmac
import re
import secrets
import time
from contextlib import closing
from datetime import datetime, timezone

from src.riichi_tutor.learning_history import open_history


PASSWORD_ITERATIONS = 600000
SESSION_SECONDS = 7 * 24 * 60 * 60
COOKIE_NAME = "riichi_tutor_session"


def normalize_username(username):
    if not isinstance(username, str):
        return None
    username = username.strip().lower()
    return username if re.fullmatch(r"[a-z0-9_]{3,32}", username) else None


def valid_password(password):
    return isinstance(password, str) and 12 <= len(password) <= 128 and len(password.encode("utf-8")) <= 256


def password_digest(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PASSWORD_ITERATIONS)
    salt_text = base64.b64encode(salt).decode("ascii")
    digest_text = base64.b64encode(digest).decode("ascii")
    return f"pbkdf2_sha256${PASSWORD_ITERATIONS}${salt_text}${digest_text}"


def password_matches(password, stored):
    try:
        algorithm, iterations, salt_text, digest_text = stored.split("$")
        if algorithm != "pbkdf2_sha256" or not 100000 <= int(iterations) <= 2000000:
            return False
        salt = base64.b64decode(salt_text, validate=True)
        expected = base64.b64decode(digest_text, validate=True)
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, int(iterations))
        return hmac.compare_digest(actual, expected)
    except (TypeError, ValueError):
        return False


def create_user(username, password):
    timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with closing(open_history()) as connection:
        with connection:
            cursor = connection.execute(
                "INSERT INTO users (username, password_hash, created_at) VALUES (?, ?, ?)",
                (username, password_digest(password), timestamp),
            )
            return {"id": cursor.lastrowid, "username": username}


def authenticate_user(username, password):
    with closing(open_history()) as connection:
        row = connection.execute(
            "SELECT id, username, password_hash FROM users WHERE username = ?",
            (username,),
        ).fetchone()
    if row is None:
        password_digest(password, b"riichi-tutor-dummy")
        return None
    if not password_matches(password, row[2]):
        return None
    return {"id": row[0], "username": row[1]}


def create_session(user_id):
    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode("ascii")).hexdigest()
    expires_at = int(time.time()) + SESSION_SECONDS
    with closing(open_history()) as connection:
        with connection:
            connection.execute("DELETE FROM auth_sessions WHERE expires_at < ?", (int(time.time()),))
            connection.execute(
                "INSERT INTO auth_sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
                (token_hash, user_id, expires_at),
            )
    return token


def user_from_session(token):
    if not token:
        return None
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    with closing(open_history()) as connection:
        row = connection.execute(
            "SELECT users.id, users.username FROM auth_sessions "
            "JOIN users ON users.id = auth_sessions.user_id "
            "WHERE auth_sessions.token_hash = ? AND auth_sessions.expires_at > ?",
            (token_hash, int(time.time())),
        ).fetchone()
    return {"id": row[0], "username": row[1]} if row else None


def revoke_session(token):
    if not token:
        return
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    with closing(open_history()) as connection:
        with connection:
            connection.execute("DELETE FROM auth_sessions WHERE token_hash = ?", (token_hash,))

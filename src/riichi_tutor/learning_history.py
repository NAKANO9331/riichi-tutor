import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path


DATABASE_PATH = Path(
    os.getenv(
        "RIICHI_TUTOR_DB",
        str(Path(__file__).resolve().parents[2] / "data" / "learning.sqlite3"),
    )
)


def open_history():
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DATABASE_PATH, timeout=10)
    connection.execute(
        "CREATE TABLE IF NOT EXISTS learning_events ("
        "id INTEGER PRIMARY KEY, learner_id TEXT NOT NULL, "
        "created_at TEXT NOT NULL, mode TEXT NOT NULL, "
        "kind TEXT NOT NULL, payload TEXT NOT NULL)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS learning_events_learner "
        "ON learning_events (learner_id, id)"
    )
    connection.execute(
        "CREATE TABLE IF NOT EXISTS users ("
        "id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE, "
        "password_hash TEXT NOT NULL, created_at TEXT NOT NULL)"
    )
    connection.execute(
        "CREATE TABLE IF NOT EXISTS auth_sessions ("
        "token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL, "
        "expires_at INTEGER NOT NULL, "
        "FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS auth_sessions_expiry "
        "ON auth_sessions (expires_at)"
    )
    return connection


def save_event(learner_id, mode, kind, payload):
    timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with closing(open_history()) as connection:
        with connection:
            connection.execute(
                "INSERT INTO learning_events (learner_id, created_at, mode, kind, payload) "
                "VALUES (?, ?, ?, ?, ?)",
                (learner_id, timestamp, mode, kind, json.dumps(payload, ensure_ascii=False)),
            )


def load_events(learner_id, limit=None):
    query = (
        "SELECT created_at, mode, kind, payload FROM learning_events "
        "WHERE learner_id = ? ORDER BY id DESC"
    )
    parameters = [learner_id]
    if limit is not None:
        query += " LIMIT ?"
        parameters.append(limit)
    with closing(open_history()) as connection:
        rows = connection.execute(query, parameters).fetchall()
    return [
        {
            "created_at": created_at,
            "mode": mode,
            "kind": kind,
            "payload": json.loads(payload),
        }
        for created_at, mode, kind, payload in rows
    ]


def claim_anonymous_events(user_id, learner_id):
    if not learner_id:
        return 0
    with closing(open_history()) as connection:
        with connection:
            cursor = connection.execute(
                "UPDATE learning_events SET learner_id = ? WHERE learner_id = ?",
                (f"user:{user_id}", learner_id),
            )
            return cursor.rowcount

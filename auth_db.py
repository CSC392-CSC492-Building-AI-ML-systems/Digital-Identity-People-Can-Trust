"""SQLite helpers for SafeBet user accounts.

Stores usernames and password hashes only. No licence photos or dates of birth.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from werkzeug.security import check_password_hash, generate_password_hash

DB_PATH = Path(__file__).resolve().parent / "data" / "safebet.db"


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with closing(_connect()) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL,
                last_login_at TEXT
            )
            """
        )
        conn.commit()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def create_user(username: str, password: str) -> dict:
    """Insert a new user. Raises ValueError on bad input or duplicate username."""
    cleaned = username.strip()
    if len(cleaned) < 3:
        raise ValueError("Username must be at least 3 characters.")
    if len(cleaned) > 32:
        raise ValueError("Username must be at most 32 characters.")
    if any(ch.isspace() for ch in cleaned):
        raise ValueError("Username cannot contain spaces.")
    if len(password) < 6:
        raise ValueError("Password must be at least 6 characters.")

    password_hash = generate_password_hash(password)
    created_at = _now()
    try:
        with closing(_connect()) as conn:
            cur = conn.execute(
                "INSERT INTO users (username, password_hash, created_at) VALUES (?, ?, ?)",
                (cleaned, password_hash, created_at),
            )
            conn.commit()
            user_id = int(cur.lastrowid)
    except sqlite3.IntegrityError as exc:
        raise ValueError("That username is already taken.") from exc

    return {"id": user_id, "username": cleaned, "created_at": created_at}


def verify_user(username: str, password: str) -> dict | None:
    """Return user dict if credentials match, otherwise None."""
    cleaned = username.strip()
    with closing(_connect()) as conn:
        row = conn.execute(
            "SELECT id, username, password_hash, created_at FROM users WHERE username = ?",
            (cleaned,),
        ).fetchone()
        if row is None:
            return None
        if not check_password_hash(row["password_hash"], password):
            return None
        conn.execute(
            "UPDATE users SET last_login_at = ? WHERE id = ?",
            (_now(), row["id"]),
        )
        conn.commit()
        return {"id": int(row["id"]), "username": row["username"], "created_at": row["created_at"]}

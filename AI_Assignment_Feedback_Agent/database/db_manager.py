"""SQLite access layer using the standard-library sqlite3 module.

All queries are parameterized (no string interpolation of user data).
"""
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

import config
from database.schema import SCHEMA_STATEMENTS


class DatabaseError(RuntimeError):
    """Raised when the database cannot be opened or a statement fails."""


def get_connection(db_path: Path | None = None) -> sqlite3.Connection:
    path = Path(db_path or config.DB_PATH)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(path), timeout=15, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        return conn
    except sqlite3.Error as exc:
        raise DatabaseError(f"Could not open database at {path}: {exc}") from exc


@contextmanager
def connection(db_path: Path | None = None):
    conn = get_connection(db_path)
    try:
        yield conn
        conn.commit()
    except sqlite3.Error as exc:
        conn.rollback()
        raise DatabaseError(f"Database operation failed: {exc}") from exc
    finally:
        conn.close()


def init_db(db_path: Path | None = None) -> None:
    with connection(db_path) as conn:
        for statement in SCHEMA_STATEMENTS:
            conn.execute(statement)


def query(sql: str, params: tuple = (), db_path: Path | None = None) -> list[dict]:
    with connection(db_path) as conn:
        return [dict(row) for row in conn.execute(sql, params).fetchall()]


def query_one(sql: str, params: tuple = (), db_path: Path | None = None) -> dict | None:
    rows = query(sql, params, db_path)
    return rows[0] if rows else None


def execute(sql: str, params: tuple = (), db_path: Path | None = None) -> int:
    with connection(db_path) as conn:
        cur = conn.execute(sql, params)
        return cur.rowcount


def execute_many(sql: str, rows: list[tuple], db_path: Path | None = None) -> None:
    with connection(db_path) as conn:
        conn.executemany(sql, rows)


def dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)


def loads(text: str | None, default=None):
    if not text:
        return default
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return default


def table_counts(db_path: Path | None = None) -> dict[str, int]:
    tables = ["users", "students", "assignments", "submissions", "evaluations",
              "teacher_reviews", "grade_history", "plagiarism_results"]
    return {t: query_one(f"SELECT COUNT(*) AS n FROM {t}", (), db_path)["n"] for t in tables}

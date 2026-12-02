"""SQLite: users, documents, chat_log, audit_log (설계서 5.2)."""
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id TEXT PRIMARY KEY,
    role TEXT NOT NULL CHECK (role IN ('worker', 'admin')),
    password_hash TEXT NOT NULL,
    fail_count INTEGER NOT NULL DEFAULT 0,
    locked_until TEXT
);
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_name TEXT NOT NULL UNIQUE,
    file_hash TEXT NOT NULL UNIQUE,
    chunk_count INTEGER NOT NULL,
    uploaded_by TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chat_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    question TEXT NOT NULL,
    answer TEXT NOT NULL,
    sources TEXT,
    grounded INTEGER NOT NULL,
    response_ms INTEGER,
    created_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(user_id)
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event TEXT NOT NULL CHECK (event IN ('LOGIN', 'LOGIN_FAIL', 'UPLOAD', 'DELETE', 'CONTROL_OK', 'CONTROL_FAIL', 'CONTROL_DENIED', 'CONTROL_REJECTED')),
    user_id TEXT,
    detail TEXT,
    created_at TEXT NOT NULL
);
"""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def parse(ts):
    return datetime.fromisoformat(ts) if ts else None


@contextmanager
def connect(db_path):
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path):
    with connect(db_path) as c:
        c.executescript(SCHEMA)
        # 예전에 만든 DB는 audit_log의 event 제한이 좁아서 제어 기록을 못 남긴다 → 테이블을 새 정의로 바꾼다.
        row = c.execute("SELECT sql FROM sqlite_master WHERE name='audit_log'").fetchone()
        if row and "CONTROL_OK" not in row["sql"]:
            c.executescript("""
                ALTER TABLE audit_log RENAME TO audit_log_old;
                CREATE TABLE audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event TEXT NOT NULL CHECK (event IN ('LOGIN', 'LOGIN_FAIL', 'UPLOAD', 'DELETE', 'CONTROL_OK', 'CONTROL_FAIL', 'CONTROL_DENIED', 'CONTROL_REJECTED')),
                    user_id TEXT,
                    detail TEXT,
                    created_at TEXT NOT NULL
                );
                INSERT INTO audit_log(id, event, user_id, detail, created_at)
                    SELECT id, event, user_id, detail, created_at FROM audit_log_old;
                DROP TABLE audit_log_old;
            """)


# ---- users ----
def add_user(db_path, user_id, role, password_hash):
    with connect(db_path) as c:
        c.execute(
            "INSERT OR REPLACE INTO users(user_id, role, password_hash, fail_count, locked_until) VALUES (?,?,?,0,NULL)",
            (user_id, role, password_hash),
        )


def get_user(db_path, user_id):
    with connect(db_path) as c:
        return c.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()


def count_users(db_path):
    with connect(db_path) as c:
        return c.execute("SELECT COUNT(*) FROM users").fetchone()[0]


def set_login_state(db_path, user_id, fail_count, locked_until):
    with connect(db_path) as c:
        c.execute(
            "UPDATE users SET fail_count = ?, locked_until = ? WHERE user_id = ?",
            (fail_count, iso(locked_until) if locked_until else None, user_id),
        )


# ---- documents ----
def find_document(db_path, doc_name=None, file_hash=None):
    with connect(db_path) as c:
        if doc_name is not None:
            return c.execute("SELECT * FROM documents WHERE doc_name = ?", (doc_name,)).fetchone()
        return c.execute("SELECT * FROM documents WHERE file_hash = ?", (file_hash,)).fetchone()


def insert_document(db_path, doc_name, file_hash, chunk_count, uploaded_by):
    with connect(db_path) as c:
        c.execute(
            "INSERT INTO documents(doc_name, file_hash, chunk_count, uploaded_by, created_at) VALUES (?,?,?,?,?)",
            (doc_name, file_hash, chunk_count, uploaded_by, iso(utcnow())),
        )


def delete_document_row(db_path, doc_name):
    with connect(db_path) as c:
        c.execute("DELETE FROM documents WHERE doc_name = ?", (doc_name,))


def list_documents(db_path):
    with connect(db_path) as c:
        return [dict(r) for r in c.execute("SELECT * FROM documents ORDER BY id")]


# ---- logs ----
def save_chat(db_path, user, question, answer, sources, grounded, ms):
    with connect(db_path) as c:
        c.execute(
            "INSERT INTO chat_log(user_id, question, answer, sources, grounded, response_ms, created_at) VALUES (?,?,?,?,?,?,?)",
            (user, question, answer, json.dumps(sources, ensure_ascii=False), 1 if grounded else 0, ms, iso(utcnow())),
        )


def audit(db_path, event, user_id=None, detail=""):
    with connect(db_path) as c:
        c.execute(
            "INSERT INTO audit_log(event, user_id, detail, created_at) VALUES (?,?,?,?)",
            (event, user_id, detail, iso(utcnow())),
        )


def recent_chat_logs(db_path, limit=100):
    with connect(db_path) as c:
        return [dict(r) for r in c.execute("SELECT * FROM chat_log ORDER BY id DESC LIMIT ?", (limit,))]


def recent_audit_logs(db_path, limit=100):
    with connect(db_path) as c:
        return [dict(r) for r in c.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,))]

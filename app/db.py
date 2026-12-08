"""SQLite persistence (single file, WAL)."""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from typing import Any, Iterator

from .config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS links (
  id INTEGER PRIMARY KEY, slug TEXT UNIQUE NOT NULL, title TEXT NOT NULL, description TEXT,
  lat REAL, lng REAL, radius_km REAL DEFAULT 5, place_label TEXT, started_at TEXT,
  created_at TEXT NOT NULL, active INTEGER DEFAULT 1, standard TEXT DEFAULT '속보'
);
CREATE TABLE IF NOT EXISTS tips (
  id INTEGER PRIMARY KEY, code TEXT UNIQUE NOT NULL, public_id TEXT UNIQUE NOT NULL,
  receipt_token TEXT UNIQUE NOT NULL, link_id INTEGER, parent_tip_id INTEGER, request_id INTEGER,
  received_at TEXT NOT NULL, method TEXT NOT NULL, title TEXT, description TEXT, contact TEXT,
  filename TEXT, mime TEXT, ext TEXT, size INTEGER, sha256 TEXT, phash TEXT,
  facts TEXT, context TEXT, checks TEXT, verdict TEXT, score INTEGER,
  status TEXT DEFAULT 'new', decided_at TEXT, superseded_by INTEGER,
  ledger_seq INTEGER, credential_sha256 TEXT, published INTEGER DEFAULT 0, seed INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS tips_received ON tips(received_at);
CREATE TABLE IF NOT EXISTS requests (
  id INTEGER PRIMARY KEY, tip_id INTEGER NOT NULL, token TEXT UNIQUE NOT NULL, message TEXT,
  created_at TEXT NOT NULL, fulfilled_tip_id INTEGER, fulfilled_at TEXT, kind TEXT DEFAULT 'original'
);
CREATE TABLE IF NOT EXISTS ledger (
  seq INTEGER PRIMARY KEY, tip_id INTEGER, entry_json TEXT NOT NULL, entry_hash TEXT NOT NULL,
  prev_hash TEXT NOT NULL, ots_status TEXT DEFAULT 'pending', ots_proof BLOB, ots_calendars TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS known_fakes (
  id INTEGER PRIMARY KEY, code TEXT UNIQUE, phash TEXT NOT NULL, label TEXT NOT NULL,
  source TEXT, registered_at TEXT NOT NULL, reports INTEGER DEFAULT 1, tip_id INTEGER
);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY, tip_id INTEGER, at TEXT NOT NULL, actor TEXT, action TEXT, note TEXT
);
CREATE TABLE IF NOT EXISTS live_nonces (
  nonce TEXT PRIMARY KEY, issued_at TEXT NOT NULL, used INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS leads (
  id INTEGER PRIMARY KEY, org TEXT, name TEXT, email TEXT, plan TEXT, message TEXT, created_at TEXT
);
"""

_lock = threading.RLock()


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


_conn: sqlite3.Connection | None = None


def conn() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        _conn = connect()
        _conn.executescript(SCHEMA)
        # 이전에 만든 DB에는 요청 종류 열이 없어 한 번만 추가한다
        if "kind" not in {r[1] for r in _conn.execute("PRAGMA table_info(requests)")}:
            _conn.execute("ALTER TABLE requests ADD COLUMN kind TEXT DEFAULT 'original'")
            _conn.commit()
        if "standard" not in {r[1] for r in _conn.execute("PRAGMA table_info(links)")}:
            _conn.execute("ALTER TABLE links ADD COLUMN standard TEXT DEFAULT '속보'")
            _conn.commit()
    return _conn


@contextmanager
def tx() -> Iterator[sqlite3.Connection]:
    with _lock:
        c = conn()
        try:
            c.execute("BEGIN IMMEDIATE")
            yield c
            c.execute("COMMIT")
        except Exception:
            c.execute("ROLLBACK")
            raise


def q(sql: str, args: tuple = ()) -> list[sqlite3.Row]:
    with _lock:
        return conn().execute(sql, args).fetchall()


def q1(sql: str, args: tuple = ()) -> sqlite3.Row | None:
    with _lock:
        return conn().execute(sql, args).fetchone()


def ex(sql: str, args: tuple = ()) -> int:
    with _lock:
        c = conn()
        cur = c.execute(sql, args)
        c.commit()
        return cur.lastrowid


def jload(v: str | None, default: Any = None) -> Any:
    if not v:
        return default
    return json.loads(v)


def jdump(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False, default=str)


def reset_for_tests() -> None:
    global _conn
    if _conn is not None:
        _conn.close()
    _conn = None

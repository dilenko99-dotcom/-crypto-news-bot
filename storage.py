from __future__ import annotations
import sqlite3
from pathlib import Path
from typing import List

DB_PATH = Path("data/bot.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS seen_items(
    id TEXT PRIMARY KEY,
    ts INTEGER DEFAULT (strftime('%s','now')),
    title TEXT,
    link TEXT,
    source TEXT
);
CREATE TABLE IF NOT EXISTS chats(
    chat_id INTEGER PRIMARY KEY,
    strict_mode INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS keywords(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id TEXT,
    phrase TEXT
);
CREATE TABLE IF NOT EXISTS watchlist(
    chat_id TEXT NOT NULL,
    symbol  TEXT NOT NULL,
    PRIMARY KEY (chat_id, symbol)
);
"""

def init_db() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA journal_mode=WAL")
    for stmt in SCHEMA.strip().split(";"):
        if stmt.strip():
            conn.execute(stmt)
    conn.commit()
    return conn

def save_seen(conn: sqlite3.Connection, item_id: str, title: str, link: str, source: str) -> None:
    conn.execute("INSERT OR IGNORE INTO seen_items(id, title, link, source) VALUES(?,?,?,?)", (item_id, title, link, source))
    conn.commit()

def is_seen(conn: sqlite3.Connection, item_id: str) -> bool:
    cur = conn.execute("SELECT 1 FROM seen_items WHERE id = ? LIMIT 1", (item_id,))
    return cur.fetchone() is not None

def ensure_chat(conn: sqlite3.Connection, chat_id: int) -> None:
    conn.execute("INSERT OR IGNORE INTO chats(chat_id) VALUES(?)", (chat_id,))
    conn.commit()

def get_strict_mode(conn: sqlite3.Connection, chat_id: int) -> bool:
    cur = conn.execute("SELECT strict_mode FROM chats WHERE chat_id = ? LIMIT 1", (chat_id,))
    row = cur.fetchone()
    return bool(row[0]) if row else True

def toggle_strict_mode(conn: sqlite3.Connection, chat_id: int) -> bool:
    ensure_chat(conn, chat_id)
    new = 0 if get_strict_mode(conn, chat_id) else 1
    conn.execute("UPDATE chats SET strict_mode = ? WHERE chat_id = ?", (new, chat_id))
    conn.commit()
    return bool(new)

def list_keywords(conn: sqlite3.Connection, chat_id: int) -> List[str]:
    cur = conn.execute("SELECT phrase FROM keywords WHERE chat_id = ? ORDER BY id DESC", (chat_id,))
    return [r[0] for r in cur.fetchall()]

def add_keyword(conn: sqlite3.Connection, chat_id: int, phrase: str) -> None:
    phrase = phrase.strip()
    if not phrase:
        return
    row = conn.execute("SELECT 1 FROM keywords WHERE chat_id=? AND phrase=? LIMIT 1", (chat_id, phrase)).fetchone()
    if row is None:
        conn.execute("INSERT INTO keywords(chat_id, phrase) VALUES(?,?)", (chat_id, phrase))
        conn.commit()

def remove_keyword(conn: sqlite3.Connection, chat_id: int, phrase: str) -> int:
    cur = conn.execute("DELETE FROM keywords WHERE chat_id = ? AND phrase = ?", (chat_id, phrase))
    conn.commit()
    return cur.rowcount

def seed_keywords(conn: sqlite3.Connection, phrases: List[str]) -> bool:
    try:
        cur = conn.execute("SELECT COUNT(*) FROM keywords")
        cnt = int(cur.fetchone()[0] or 0)
    except Exception:
        with conn:
            conn.execute("""
            CREATE TABLE IF NOT EXISTS keywords(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id TEXT,
                phrase TEXT
            )
            """)
        cnt = 0

    if cnt > 0:
        return False

    seed_rows = [("seed", p.strip()) for p in phrases if isinstance(p, str) and p.strip()]
    if not seed_rows:
        return False

    with conn:
        conn.executemany(
            "INSERT OR IGNORE INTO keywords(chat_id, phrase) VALUES(?, ?)",
            seed_rows
        )
    return True

def add_watch(conn: sqlite3.Connection, chat_id: int | str, symbol: str) -> None:
    symbol = symbol.upper().strip()
    if not symbol:
        return
    with conn:
        conn.execute("INSERT OR IGNORE INTO watchlist(chat_id, symbol) VALUES(?, ?)", (str(chat_id), symbol))

def remove_watch(conn: sqlite3.Connection, chat_id: int | str, symbol: str) -> int:
    symbol = symbol.upper().strip()
    with conn:
        cur = conn.execute("DELETE FROM watchlist WHERE chat_id=? AND symbol=?", (str(chat_id), symbol))
        return cur.rowcount

def list_watch(conn: sqlite3.Connection, chat_id: int | str) -> List[str]:
    rows = conn.execute("SELECT symbol FROM watchlist WHERE chat_id=?", (str(chat_id),)).fetchall()
    return [r[0] for r in rows]

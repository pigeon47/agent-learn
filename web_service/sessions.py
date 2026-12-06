"""会话持久化：把对话存到 SQLite，重启后还在。

表结构很简单：
    sessions(id TEXT PRIMARY KEY, title TEXT, created_at TEXT, updated_at TEXT)
    messages(id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT,
             role TEXT, content TEXT, created_at TEXT)

只存 role 和 content（user / assistant），工具调用细节不入库——重放历史时
前端只需要的是一问一答的上下文。
"""
from __future__ import annotations

import sqlite3
import time
import uuid
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent / "sessions.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id         TEXT PRIMARY KEY,
    title      TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    role       TEXT NOT NULL,
    content    TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_msg_session ON messages(session_id, id);
"""


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with _conn() as conn:
        conn.executescript(_SCHEMA)


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _title_from(text: str, limit: int = 24) -> str:
    one = " ".join((text or "").split())
    return one[:limit] + ("…" if len(one) > limit else "") if one else "新对话"


def create_session(title: str = "") -> dict:
    sid = "s-" + uuid.uuid4().hex[:12]
    now = _now()
    with _conn() as conn:
        conn.execute("INSERT INTO sessions(id, title, created_at, updated_at) VALUES(?,?,?,?)",
                     (sid, title or "新对话", now, now))
    return {"id": sid, "title": title or "新对话", "created_at": now, "updated_at": now,
            "message_count": 0}


def list_sessions(limit: int = 100) -> list[dict]:
    with _conn() as conn:
        rows = conn.execute(
            """SELECT s.id, s.title, s.created_at, s.updated_at,
                      (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) AS n,
                      (SELECT content FROM messages m WHERE m.session_id = s.id AND m.role='user'
                        ORDER BY m.id DESC LIMIT 1) AS last_user
               FROM sessions s
               ORDER BY s.updated_at DESC
               LIMIT ?""", (limit,)).fetchall()
    out = []
    for r in rows:
        preview = " ".join((r["last_user"] or "").split())[:40]
        out.append({"id": r["id"], "title": r["title"],
                    "created_at": r["created_at"], "updated_at": r["updated_at"],
                    "message_count": r["n"], "preview": preview})
    return out


def get_session(sid: str) -> dict | None:
    with _conn() as conn:
        row = conn.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
        if row is None:
            return None
        msgs = conn.execute(
            "SELECT role, content, created_at FROM messages WHERE session_id=? ORDER BY id",
            (sid,)).fetchall()
    return {"id": row["id"], "title": row["title"],
            "created_at": row["created_at"], "updated_at": row["updated_at"],
            "messages": [{"role": m["role"], "content": m["content"],
                          "created_at": m["created_at"]} for m in msgs]}


def append_message(sid: str, role: str, content: str, make_title: bool = False) -> None:
    """追加一条消息；make_title=True 且还是空标题时，用这条内容生成标题。"""
    now = _now()
    with _conn() as conn:
        conn.execute("INSERT INTO messages(session_id, role, content, created_at) VALUES(?,?,?,?)",
                     (sid, role, content, now))
        conn.execute("UPDATE sessions SET updated_at=? WHERE id=?", (now, sid))
        if make_title:
            row = conn.execute("SELECT title FROM sessions WHERE id=?", (sid,)).fetchone()
            if row and (row["title"] in ("", "新对话")):
                conn.execute("UPDATE sessions SET title=? WHERE id=?",
                             (_title_from(content), sid))


def rename_session(sid: str, title: str) -> bool:
    with _conn() as conn:
        cur = conn.execute("UPDATE sessions SET title=?, updated_at=? WHERE id=?",
                           (title.strip()[:60] or "新对话", _now(), sid))
        return cur.rowcount > 0


def delete_session(sid: str) -> bool:
    with _conn() as conn:
        conn.execute("DELETE FROM messages WHERE session_id=?", (sid,))
        cur = conn.execute("DELETE FROM sessions WHERE id=?", (sid,))
        return cur.rowcount > 0


def ensure_session(sid: str | None, first_text: str = "") -> str:
    """有 id 且存在就复用，否则新建一个（回复里会带回新 id）。"""
    if sid:
        with _conn() as conn:
            row = conn.execute("SELECT id FROM sessions WHERE id=?", (sid,)).fetchone()
        if row:
            return sid
    return create_session(_title_from(first_text) if first_text else "")["id"]


init_db()

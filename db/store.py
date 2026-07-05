from __future__ import annotations

import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from typing import Any

import config


class Store:
    def __init__(self, path: str | None = None) -> None:
        self.path = str(path or config.DATABASE_PATH)
        self._init_db()

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS business_connections (
                    id TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL,
                    user_chat_id INTEGER NOT NULL,
                    is_enabled INTEGER NOT NULL DEFAULT 1,
                    can_reply INTEGER NOT NULL DEFAULT 0,
                    updated_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS conversation_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    connection_id TEXT NOT NULL,
                    chat_id INTEGER NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at REAL NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_history_chat
                    ON conversation_history(connection_id, chat_id, id);

                CREATE TABLE IF NOT EXISTS paused_chats (
                    connection_id TEXT NOT NULL,
                    chat_id INTEGER NOT NULL,
                    paused_until REAL NOT NULL,
                    PRIMARY KEY (connection_id, chat_id)
                );

                CREATE TABLE IF NOT EXISTS drafts (
                    id TEXT PRIMARY KEY,
                    connection_id TEXT NOT NULL,
                    target_chat_id INTEGER NOT NULL,
                    reply_to_message_id INTEGER,
                    reply_text TEXT NOT NULL,
                    owner_chat_id INTEGER NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS escalations (
                    id TEXT PRIMARY KEY,
                    connection_id TEXT NOT NULL,
                    customer_chat_id INTEGER NOT NULL,
                    customer_user_id INTEGER,
                    order_id TEXT,
                    problem TEXT NOT NULL,
                    customer_account TEXT,
                    resolve_template_id INTEGER NOT NULL DEFAULT 18,
                    reject_template_id INTEGER NOT NULL DEFAULT 8,
                    status TEXT NOT NULL DEFAULT 'pending',
                    admin_message_id INTEGER,
                    resolved_by INTEGER,
                    created_at REAL NOT NULL,
                    resolved_at REAL
                );

                CREATE INDEX IF NOT EXISTS idx_escalation_status
                    ON escalations(status, customer_chat_id);
                """
            )

    def upsert_connection(self, conn_data: dict) -> None:
        rights = conn_data.get("rights") or {}
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO business_connections
                    (id, user_id, user_chat_id, is_enabled, can_reply, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    user_id = excluded.user_id,
                    user_chat_id = excluded.user_chat_id,
                    is_enabled = excluded.is_enabled,
                    can_reply = excluded.can_reply,
                    updated_at = excluded.updated_at
                """,
                (
                    conn_data["id"],
                    conn_data["user"]["id"],
                    conn_data["user_chat_id"],
                    1 if conn_data.get("is_enabled") else 0,
                    1 if rights.get("can_reply") else 0,
                    time.time(),
                ),
            )

    def get_connection(self, connection_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM business_connections WHERE id = ?",
                (connection_id,),
            ).fetchone()
            return dict(row) if row else None

    def get_history(self, connection_id: str, chat_id: int, limit: int) -> list[dict[str, str]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT role, content FROM conversation_history
                WHERE connection_id = ? AND chat_id = ?
                ORDER BY id DESC LIMIT ?
                """,
                (connection_id, chat_id, limit),
            ).fetchall()
        return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]

    def add_message(self, connection_id: str, chat_id: int, role: str, content: str) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO conversation_history
                    (connection_id, chat_id, role, content, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (connection_id, chat_id, role, content, time.time()),
            )
            conn.execute(
                """
                DELETE FROM conversation_history
                WHERE id NOT IN (
                    SELECT id FROM conversation_history
                    WHERE connection_id = ? AND chat_id = ?
                    ORDER BY id DESC LIMIT ?
                )
                AND connection_id = ? AND chat_id = ?
                """,
                (connection_id, chat_id, config.MAX_HISTORY * 2, connection_id, chat_id),
            )

    def is_paused(self, connection_id: str, chat_id: int) -> bool:
        now = time.time()
        with self._conn() as conn:
            row = conn.execute(
                """
                SELECT paused_until FROM paused_chats
                WHERE connection_id = ? AND chat_id = ?
                """,
                (connection_id, chat_id),
            ).fetchone()
            if not row:
                return False
            if row["paused_until"] <= now:
                conn.execute(
                    "DELETE FROM paused_chats WHERE connection_id = ? AND chat_id = ?",
                    (connection_id, chat_id),
                )
                return False
            return True

    def pause_chat(self, connection_id: str, chat_id: int, minutes: int) -> None:
        if minutes <= 0:
            return
        until = time.time() + minutes * 60
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO paused_chats (connection_id, chat_id, paused_until)
                VALUES (?, ?, ?)
                ON CONFLICT(connection_id, chat_id) DO UPDATE SET paused_until = excluded.paused_until
                """,
                (connection_id, chat_id, until),
            )

    def create_draft(
        self,
        connection_id: str,
        target_chat_id: int,
        reply_to_message_id: int | None,
        reply_text: str,
        owner_chat_id: int,
    ) -> str:
        draft_id = uuid.uuid4().hex[:12]
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO drafts
                    (id, connection_id, target_chat_id, reply_to_message_id,
                     reply_text, owner_chat_id, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                (
                    draft_id,
                    connection_id,
                    target_chat_id,
                    reply_to_message_id,
                    reply_text,
                    owner_chat_id,
                    time.time(),
                ),
            )
        return draft_id

    def get_draft(self, draft_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()
            return dict(row) if row else None

    def set_draft_status(self, draft_id: str, status: str) -> None:
        with self._conn() as conn:
            conn.execute("UPDATE drafts SET status = ? WHERE id = ?", (status, draft_id))

    def create_escalation(
        self,
        connection_id: str,
        customer_chat_id: int,
        customer_user_id: int | None,
        order_id: str | None,
        problem: str,
        customer_account: str,
        resolve_template_id: int,
        reject_template_id: int,
        admin_message_id: int | None = None,
    ) -> str:
        esc_id = uuid.uuid4().hex[:12]
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO escalations
                    (id, connection_id, customer_chat_id, customer_user_id,
                     order_id, problem, customer_account,
                     resolve_template_id, reject_template_id,
                     status, admin_message_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)
                """,
                (
                    esc_id,
                    connection_id,
                    customer_chat_id,
                    customer_user_id,
                    order_id,
                    problem,
                    customer_account,
                    resolve_template_id,
                    reject_template_id,
                    admin_message_id,
                    time.time(),
                ),
            )
        return esc_id

    def get_escalation(self, esc_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM escalations WHERE id = ?", (esc_id,)).fetchone()
            return dict(row) if row else None

    def set_escalation_admin_message(self, esc_id: str, admin_message_id: int) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE escalations SET admin_message_id = ? WHERE id = ?",
                (admin_message_id, esc_id),
            )

    def resolve_escalation(
        self,
        esc_id: str,
        status: str,
        resolved_by: int,
    ) -> dict[str, Any] | None:
        with self._conn() as conn:
            conn.execute(
                """
                UPDATE escalations
                SET status = ?, resolved_by = ?, resolved_at = ?
                WHERE id = ? AND status = 'pending'
                """,
                (status, resolved_by, time.time(), esc_id),
            )
            row = conn.execute("SELECT * FROM escalations WHERE id = ?", (esc_id,)).fetchone()
            return dict(row) if row else None

    def has_pending_escalation(self, connection_id: str, customer_chat_id: int) -> bool:
        with self._conn() as conn:
            row = conn.execute(
                """
                SELECT 1 FROM escalations
                WHERE connection_id = ? AND customer_chat_id = ? AND status = 'pending'
                LIMIT 1
                """,
                (connection_id, customer_chat_id),
            ).fetchone()
            return row is not None

    def clear_history(self, connection_id: str, chat_id: int | None = None) -> int:
        with self._conn() as conn:
            if chat_id is None:
                cur = conn.execute(
                    "DELETE FROM conversation_history WHERE connection_id = ?",
                    (connection_id,),
                )
            else:
                cur = conn.execute(
                    "DELETE FROM conversation_history WHERE connection_id = ? AND chat_id = ?",
                    (connection_id, chat_id),
                )
            return cur.rowcount

    def get_connection_by_user(self, user_id: int) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                """
                SELECT * FROM business_connections
                WHERE user_id = ? AND is_enabled = 1
                ORDER BY updated_at DESC LIMIT 1
                """,
                (user_id,),
            ).fetchone()
        return dict(row) if row else None

    def stats(self) -> dict[str, int]:
        with self._conn() as conn:
            connections = conn.execute(
                "SELECT COUNT(*) AS c FROM business_connections WHERE is_enabled = 1"
            ).fetchone()["c"]
            messages = conn.execute("SELECT COUNT(*) AS c FROM conversation_history").fetchone()["c"]
            drafts = conn.execute(
                "SELECT COUNT(*) AS c FROM drafts WHERE status = 'pending'"
            ).fetchone()["c"]
            escalations = conn.execute(
                "SELECT COUNT(*) AS c FROM escalations WHERE status = 'pending'"
            ).fetchone()["c"]
        return {
            "connections": connections,
            "messages": messages,
            "pending_drafts": drafts,
            "pending_escalations": escalations,
        }

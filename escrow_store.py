"""SQLite WAL state store shared between bot.py and escrow_listener.py."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

from escrow_config import get_escrow_db_path

ALLOWED_ORDER_COLUMNS = {
    "chat_id",
    "bot_order_id",
    "plan_id",
    "plan_key",
    "buyer",
    "amount_wei",
    "tx_hash",
    "sub_url",
    "client_email",
    "status",
    "dispute_reason",
    "dispute_tx_hash",
    "kleros_dispute_id",
    "resolve_tx_hash",
    "updated_at",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _connect(db_path: str | None = None) -> sqlite3.Connection:
    path = db_path or get_escrow_db_path()
    conn = sqlite3.connect(path, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


def init_escrow_db(db_path: str | None = None) -> None:
    conn = _connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS escrow_orders (
                order_id INTEGER PRIMARY KEY,
                chat_id INTEGER,
                bot_order_id INTEGER,
                plan_id INTEGER NOT NULL,
                plan_key TEXT NOT NULL,
                buyer TEXT NOT NULL,
                amount_wei TEXT NOT NULL,
                tx_hash TEXT NOT NULL,
                sub_url TEXT,
                client_email TEXT,
                status TEXT NOT NULL,
                dispute_reason TEXT,
                dispute_tx_hash TEXT,
                kleros_dispute_id INTEGER,
                resolve_tx_hash TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS pending_checkouts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                bot_order_id INTEGER,
                plan_id INTEGER NOT NULL,
                plan_key TEXT NOT NULL,
                created_at TEXT NOT NULL,
                claimed_order_id INTEGER
            );

            CREATE TABLE IF NOT EXISTS sync_state (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_escrow_orders_chat_id
                ON escrow_orders(chat_id);
            CREATE INDEX IF NOT EXISTS idx_escrow_orders_tx_hash
                ON escrow_orders(tx_hash);
            CREATE INDEX IF NOT EXISTS idx_pending_checkouts_plan
                ON pending_checkouts(plan_id, claimed_order_id);
            """
        )
        # Idempotent migration for existing orders.db created before Kleros V2 upgrade.
        cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(escrow_orders)").fetchall()
        }
        if "kleros_dispute_id" not in cols:
            conn.execute("ALTER TABLE escrow_orders ADD COLUMN kleros_dispute_id INTEGER")
        conn.commit()
    finally:
        conn.close()


def get_last_processed_block(db_path: str | None = None) -> int | None:
    conn = _connect(db_path)
    try:
        row = conn.execute(
            "SELECT value FROM sync_state WHERE key = 'last_processed_block'"
        ).fetchone()
        return int(row["value"]) if row else None
    finally:
        conn.close()


def set_last_processed_block(block_num: int, db_path: str | None = None) -> None:
    conn = _connect(db_path)
    try:
        conn.execute(
            """
            INSERT INTO sync_state (key, value)
            VALUES ('last_processed_block', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (str(int(block_num)),),
        )
        conn.commit()
    finally:
        conn.close()


def record_pending_checkout(
    chat_id: int,
    plan_id: int,
    plan_key: str,
    bot_order_id: int | None = None,
    db_path: str | None = None,
) -> int:
    conn = _connect(db_path)
    try:
        cur = conn.execute(
            """
            INSERT INTO pending_checkouts (chat_id, bot_order_id, plan_id, plan_key, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (int(chat_id), bot_order_id, int(plan_id), plan_key, _now_iso()),
        )
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def find_matching_pending_checkout(
    plan_id: int,
    max_age_minutes: int = 60,
    db_path: str | None = None,
) -> dict[str, Any] | None:
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=max_age_minutes)).isoformat()
    conn = _connect(db_path)
    try:
        row = conn.execute(
            """
            SELECT * FROM pending_checkouts
            WHERE plan_id = ?
              AND claimed_order_id IS NULL
              AND created_at >= ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (int(plan_id), cutoff),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def mark_pending_checkout_claimed(
    pending_id: int,
    order_id: int,
    db_path: str | None = None,
) -> None:
    conn = _connect(db_path)
    try:
        conn.execute(
            "UPDATE pending_checkouts SET claimed_order_id = ? WHERE id = ?",
            (int(order_id), int(pending_id)),
        )
        conn.commit()
    finally:
        conn.close()


def upsert_escrow_order(
    order_id: int,
    plan_id: int,
    plan_key: str,
    buyer: str,
    amount_wei: str | int,
    tx_hash: str,
    status: str,
    chat_id: int | None = None,
    bot_order_id: int | None = None,
    sub_url: str | None = None,
    client_email: str | None = None,
    dispute_reason: str | None = None,
    dispute_tx_hash: str | None = None,
    kleros_dispute_id: int | None = None,
    resolve_tx_hash: str | None = None,
    db_path: str | None = None,
) -> None:
    now = _now_iso()
    conn = _connect(db_path)
    try:
        conn.execute(
            """
            INSERT INTO escrow_orders (
                order_id, chat_id, bot_order_id, plan_id, plan_key, buyer,
                amount_wei, tx_hash, sub_url, client_email, status,
                dispute_reason, dispute_tx_hash, kleros_dispute_id, resolve_tx_hash,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(order_id) DO UPDATE SET
                chat_id = COALESCE(excluded.chat_id, escrow_orders.chat_id),
                bot_order_id = COALESCE(excluded.bot_order_id, escrow_orders.bot_order_id),
                plan_id = excluded.plan_id,
                plan_key = excluded.plan_key,
                buyer = excluded.buyer,
                amount_wei = excluded.amount_wei,
                tx_hash = excluded.tx_hash,
                sub_url = COALESCE(excluded.sub_url, escrow_orders.sub_url),
                client_email = COALESCE(excluded.client_email, escrow_orders.client_email),
                status = excluded.status,
                dispute_reason = COALESCE(excluded.dispute_reason, escrow_orders.dispute_reason),
                dispute_tx_hash = COALESCE(excluded.dispute_tx_hash, escrow_orders.dispute_tx_hash),
                kleros_dispute_id = COALESCE(excluded.kleros_dispute_id, escrow_orders.kleros_dispute_id),
                resolve_tx_hash = COALESCE(excluded.resolve_tx_hash, escrow_orders.resolve_tx_hash),
                updated_at = excluded.updated_at
            """,
            (
                int(order_id),
                int(chat_id) if chat_id else None,
                int(bot_order_id) if bot_order_id else None,
                int(plan_id),
                plan_key,
                buyer,
                str(amount_wei),
                tx_hash.lower(),
                sub_url,
                client_email,
                status,
                dispute_reason,
                dispute_tx_hash,
                int(kleros_dispute_id) if kleros_dispute_id is not None else None,
                resolve_tx_hash,
                now,
                now,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def get_escrow_order(order_id: int, db_path: str | None = None) -> dict[str, Any] | None:
    conn = _connect(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM escrow_orders WHERE order_id = ?",
            (int(order_id),),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def get_escrow_order_by_tx(tx_hash: str, db_path: str | None = None) -> dict[str, Any] | None:
    conn = _connect(db_path)
    try:
        row = conn.execute(
            "SELECT * FROM escrow_orders WHERE lower(tx_hash) = ?",
            (tx_hash.strip().lower(),),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def get_orders_for_chat(chat_id: int, db_path: str | None = None) -> list[dict[str, Any]]:
    conn = _connect(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM escrow_orders WHERE chat_id = ? ORDER BY order_id DESC",
            (int(chat_id),),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def update_escrow_order(order_id: int, db_path: str | None = None, **fields: Any) -> None:
    if not fields:
        return
    unknown = set(fields.keys()) - ALLOWED_ORDER_COLUMNS
    if unknown:
        raise ValueError(f"Unsupported escrow_orders columns: {sorted(unknown)}")
    fields["updated_at"] = _now_iso()
    assignments = ", ".join(f"{col} = ?" for col in fields.keys())
    values = list(fields.values()) + [int(order_id)]
    conn = _connect(db_path)
    try:
        conn.execute(
            f"UPDATE escrow_orders SET {assignments} WHERE order_id = ?",
            values,
        )
        conn.commit()
    finally:
        conn.close()

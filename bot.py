import io
import html
import json
import logging
import os
import secrets
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

import httpx
from dotenv import load_dotenv
from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputFile,
    ReplyKeyboardMarkup,
    Update,
)
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

from bot_escrow_handlers import build_escrow_checkout_response, register_escrow_handlers

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_ID_RAW = os.getenv("ADMIN_ID", "").strip()
ADMIN_ID = int(ADMIN_ID_RAW) if ADMIN_ID_RAW else 0
DB_PATH = os.getenv("DB_PATH", "vpn_bot.sqlite3")
LIVE_PROVISIONING = os.getenv("LIVE_PROVISIONING", "false").lower() == "true"
XUI_BASE_URL = os.getenv("XUI_BASE_URL", "").strip().rstrip("/") + "/"
XUI_API_TOKEN = os.getenv("XUI_API_TOKEN", "").strip()
XUI_INBOUND_ID = int(os.getenv("XUI_INBOUND_ID", "1"))
SUBSCRIPTION_URL_TEMPLATE = os.getenv("SUBSCRIPTION_URL_TEMPLATE", "").strip()
SUPPORT_USERNAME = os.getenv("SUPPORT_USERNAME", "").strip()
PAYMENT_INSTRUCTIONS_EN = os.getenv(
    "PAYMENT_INSTRUCTIONS_EN",
    "Please transfer the payment using the payment details provided below.",
)
PAYMENT_INSTRUCTIONS_MY = os.getenv(
    "PAYMENT_INSTRUCTIONS_MY",
    "ငွေပေးချေမှုများအား အောက်ဖော်ပြပါ Kpay သို့တိုက်ရိုက် လွှဲပေးနိုင်ပါတယ်",
)
SUPPORT_MESSAGE_EN = os.getenv(
    "SUPPORT_MESSAGE_EN",
    f"Please contact our support team directly: @{SUPPORT_USERNAME.lstrip('@')}"
    if SUPPORT_USERNAME
    else "Support contact is not configured yet. Please try again later.",
)
SUPPORT_MESSAGE_MY = os.getenv(
    "SUPPORT_MESSAGE_MY",
    f"အကူအညီအတွက် support team ကို တိုက်ရိုက်ဆက်သွယ်ပါ: @{SUPPORT_USERNAME.lstrip('@')}"
    if SUPPORT_USERNAME
    else "Support ဆက်သွယ်ရန်အချက်အလက် မသတ်မှတ်ရသေးပါ။ နောက်မှ ထပ်ကြိုးစားပါ။",
)


def installation_guide(lang):
    is_myanmar = lang == LANG_MY
    if is_myanmar:
        guide = (
            "Happ - Proxity Utility ဒေါင်းလုဒ်ဆွဲနည်း\n\n"
            "Android — Happ ကို Google Play Store သို့မဟုတ် https://happ.info/ မှ ဒေါင်းလုဒ် ဆွဲပါ။\n"
            "iPhone / iPad — App Store မှ Happ - Proxy Utility ကို ဒေါင်းလုဒ် ဆွဲပါ\n"
            "macOS / Windows / Linux — https://happ.info/ မှ သင့်စက်အတွက် Happ ကို ဒေါင်းလုဒ်ဆွဲပါ။\n\n"
            "စက်အားလုံးအတွက် ချိတ်ဆက်နည်း\n"
            "1. Subscription key ကိုရရှိသည့်အခါ သီးခြားပေးထားသော စာကို ဖိထားပြီး Copy လုပ်ပါ။\n"
            "2. Happ ကိုဖွင့်ပြီး Add (+) ကိုနှိပ်ကာ clipboard မှ key ကို paste လုပ်ပါ။\n"
            "3. ထည့်သွင်းလာသော profile ကိုရွေးပြီး Connect ကိုနှိပ်ပါ။\n\n"
            "မချိတ်ဆက်နိုင်ပါက link အပြည့်အစုံကို Copy လုပ်ထားကြောင်းနှင့် စက်အရေအတွက်ကန့်သတ်ချက် မကျော်ကြောင်း စစ်ဆေးပါ။"
        )
    else:
        guide = (
            "Happ Installation Guide\n\n"
            "Android — Install Happ from Google Play or https://happ.info/.\n"
            "iPhone / iPad — Install Happ - Proxy Utility from the App Store.\n"
            "macOS / Windows / Linux — Download and install the Happ version for your device from https://happ.info/.\n\n"
            "Connect on any device\n"
            "1. When you receive your subscription, long-press its standalone Happ link message and copy it.\n"
            "2. Open Happ, tap Add (+), and import the link from your clipboard.\n"
            "3. Select the imported profile and tap Connect.\n\n"
            "If it does not connect, make sure you copied the complete link and have not exceeded your plan's device limit."
        )

    return guide


logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("vpn-sales-bot")

PLANS = {
    "gb50": {
        "name_en": "50 GB · 1 device · 30 days",
        "name_my": "50 GB · စက် ၁ လုံး · ရက် ၃၀",
        "price": 3500,
        "traffic_gb": 50,
        "days": 30,
        "devices": 1,
    },
    "gb100_1": {
        "name_en": "100 GB · 1 device · 30 days",
        "name_my": "100 GB · စက် ၁ လုံး · ရက် ၃၀",
        "price": 6000,
        "traffic_gb": 100,
        "days": 30,
        "devices": 1,
    },
    "gb100_2": {
        "name_en": "100 GB · 2 devices · 30 days",
        "name_my": "100 GB · စက် ၂ လုံး · ရက် ၃၀",
        "price": 6500,
        "traffic_gb": 100,
        "days": 30,
        "devices": 2,
    },
    "unlim1_1m": {
        "name_en": "Unlimited · 1 device · 1 month",
        "name_my": "Unlimited · စက် ၁ လုံး · ၁ လ",
        "price": 10000,
        "traffic_gb": 0,
        "days": 30,
        "devices": 1,
    },
    "unlim2_1m": {
        "name_en": "Unlimited · 2 devices · 1 month",
        "name_my": "Unlimited · စက် ၂ လုံး · ၁ လ",
        "price": 17000,
        "traffic_gb": 0,
        "days": 30,
        "devices": 2,
    },
    "unlim4_1m": {
        "name_en": "Unlimited · 4 devices · 1 month",
        "name_my": "Unlimited · စက် ၄ လုံး · ၁ လ",
        "price": 30000,
        "traffic_gb": 0,
        "days": 30,
        "devices": 4,
    },
    "unlim1_3m": {
        "name_en": "Unlimited · 1 device · 3 months",
        "name_my": "Unlimited · စက် ၁ လုံး · ၃ လ",
        "price": 27000,
        "traffic_gb": 0,
        "days": 90,
        "devices": 1,
    },
    "unlim2_3m": {
        "name_en": "Unlimited · 2 devices · 3 months",
        "name_my": "Unlimited · စက် ၂ လုံး · ၃ လ",
        "price": 48000,
        "traffic_gb": 0,
        "days": 90,
        "devices": 2,
    },
    "unlim4_3m": {
        "name_en": "Unlimited · 4 devices · 3 months",
        "name_my": "Unlimited · စက် ၄ လုံး · ၃ လ",
        "price": 85000,
        "traffic_gb": 0,
        "days": 90,
        "devices": 4,
    },
}

LANG_EN = "en"
LANG_MY = "my"
WAITING_RECEIPT = 1
WAITING_REFERRAL_CODE = 2
REFERRAL_BONUS_DAYS = 14
MAX_REFERRAL_USES = 3
TRIAL_PLAN = {
    "name_en": "1-Day Trial · 3 GB · 1 device",
    "name_my": "အစမ်းသုံး · ၃ GB · ၁ ရက် · စက် ၁ လုံး",
    "price": 0,
    "traffic_gb": 3,
    "days": 1,
    "devices": 1,
}


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def database_preview():
    database_uri = f"{Path(DB_PATH).resolve().as_uri()}?mode=ro"
    sections = []
    navigation = []
    conn = sqlite3.connect(database_uri, uri=True)
    try:
        conn.row_factory = sqlite3.Row
        table_names = [
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        for table_name in table_names:
            escaped_table_name = table_name.replace('"', '""')
            rows = conn.execute(f'SELECT * FROM "{escaped_table_name}" LIMIT 100').fetchall()
            safe_table_name = html.escape(table_name)
            anchor = f"table-{len(sections)}"
            navigation.append(
                f'<a class="table-link" href="#{anchor}">'
                f"{safe_table_name}<span>{len(rows)} rows</span></a>"
            )
            row_cards = []
            if rows:
                for row_number, row in enumerate(rows, start=1):
                    fields = "".join(
                        "<div class=\"field\">"
                        f"<dt>{html.escape(str(column))}</dt>"
                        f"<dd>{html.escape(str(row[column])) if row[column] is not None else '<span class=\"null\">NULL</span>'}</dd>"
                        "</div>"
                        for column in row.keys()
                    )
                    row_cards.append(
                        f'<article class="row-card"><h3>Row {row_number}</h3>'
                        f"<dl>{fields}</dl></article>"
                    )
            else:
                row_cards.append('<p class="empty">This table has no rows.</p>')
            sections.append(
                f'<section class="table-section" id="{anchor}">'
                f'<div class="section-heading"><h2>{safe_table_name}</h2>'
                f'<span>{len(rows)} rows shown</span></div>'
                f'{"".join(row_cards)}</section>'
            )
    finally:
        conn.close()

    table_nav = "".join(navigation) or '<p class="empty">No tables found.</p>'
    table_sections = "".join(sections)
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>VPN Bot Database Preview</title>
  <style>
    :root {{ color-scheme: light; font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; background: #f3f5f8; color: #172033; }}
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; }}
    header {{ background: #172b4d; color: #fff; padding: 1.25rem 1rem; }}
    header h1 {{ margin: 0 0 .35rem; font-size: 1.35rem; }}
    header p {{ margin: 0; color: #d8e2f1; font-size: .92rem; }}
    main {{ width: min(100%, 760px); margin: 0 auto; padding: 1rem; }}
    nav {{ display: grid; gap: .55rem; margin-bottom: 1.2rem; }}
    .table-link {{ display: flex; justify-content: space-between; gap: .8rem; align-items: center; padding: .85rem 1rem; background: #fff; border: 1px solid #dce2eb; border-radius: .8rem; color: #174ea6; text-decoration: none; font-weight: 650; overflow-wrap: anywhere; }}
    .table-link span, .section-heading span {{ color: #586579; font-size: .82rem; font-weight: 500; white-space: nowrap; }}
    .table-section {{ scroll-margin-top: .7rem; margin: 1.5rem 0; }}
    .section-heading {{ display: flex; align-items: baseline; justify-content: space-between; gap: .7rem; padding: 0 .15rem; }}
    .section-heading h2 {{ margin: 0 0 .7rem; font-size: 1.2rem; overflow-wrap: anywhere; }}
    .row-card {{ background: #fff; border: 1px solid #dce2eb; border-radius: .8rem; margin: .65rem 0; padding: .9rem; box-shadow: 0 1px 2px #1720330b; }}
    .row-card h3 {{ margin: 0 0 .55rem; color: #526178; font-size: .85rem; }}
    dl {{ margin: 0; }}
    .field {{ border-top: 1px solid #edf0f4; padding: .55rem 0; }}
    .field:first-child {{ border-top: 0; }}
    dt {{ color: #586579; font-size: .78rem; font-weight: 650; overflow-wrap: anywhere; }}
    dd {{ margin: .16rem 0 0; font-size: .94rem; line-height: 1.4; overflow-wrap: anywhere; white-space: pre-wrap; }}
    .null {{ color: #8590a0; font-style: italic; }}
    .empty {{ color: #586579; background: #fff; padding: 1rem; border-radius: .8rem; }}
    footer {{ text-align: center; color: #697587; padding: 1rem; font-size: .8rem; }}
    @media (min-width: 600px) {{ nav {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }} }}
  </style>
</head>
<body>
  <header><h1>Database Preview</h1><p>Read-only snapshot · showing up to 100 rows per table</p></header>
  <main>
    <nav aria-label="Database tables">{table_nav}</nav>
    {table_sections}
  </main>
  <footer>Generated by the VPN bot admin database preview.</footer>
</body>
</html>"""


def public_order_number(order_id):
    return order_id + 200


# ---------------------------- Database ----------------------------
def db_connect():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    with db_connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                language TEXT NOT NULL DEFAULT 'en',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                plan_key TEXT NOT NULL,
                amount INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'awaiting_receipt',
                receipt_file_id TEXT,
                client_uuid TEXT,
                client_email TEXT,
                subscription_url TEXT,
                error_message TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS subscriptions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                order_id INTEGER NOT NULL,
                plan_key TEXT NOT NULL,
                client_uuid TEXT,
                client_email TEXT,
                subscription_url TEXT,
                expires_at TEXT,
                total_bytes INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL,
                FOREIGN KEY(order_id) REFERENCES orders(id)
            );

            CREATE TABLE IF NOT EXISTS referral_codes (
                code TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL UNIQUE,
                successful_uses INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS referral_credits (
                user_id INTEGER PRIMARY KEY,
                days INTEGER NOT NULL DEFAULT 0,
                data_bytes INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS referral_redemptions (
                order_id INTEGER PRIMARY KEY,
                code TEXT NOT NULL,
                referrer_user_id INTEGER NOT NULL,
                referred_user_id INTEGER NOT NULL,
                reward_days INTEGER NOT NULL,
                reward_data_bytes INTEGER NOT NULL DEFAULT 0,
                reward_kind TEXT NOT NULL DEFAULT 'time',
                reward_status TEXT NOT NULL DEFAULT 'completed',
                created_at TEXT NOT NULL
            );

            CREATE UNIQUE INDEX IF NOT EXISTS one_trial_order_per_user
            ON orders(user_id) WHERE plan_key='trial';
            """
        )
        order_columns = {row["name"] for row in conn.execute("PRAGMA table_info(orders)")}
        if "referral_code" not in order_columns:
            conn.execute("ALTER TABLE orders ADD COLUMN referral_code TEXT")
        redemption_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(referral_redemptions)")
        }
        if "reward_status" not in redemption_columns:
            conn.execute(
                "ALTER TABLE referral_redemptions ADD COLUMN reward_status TEXT NOT NULL DEFAULT 'completed'"
            )
        if "reward_data_bytes" not in redemption_columns:
            conn.execute(
                "ALTER TABLE referral_redemptions ADD COLUMN reward_data_bytes INTEGER NOT NULL DEFAULT 0"
            )
        if "reward_kind" not in redemption_columns:
            conn.execute(
                "ALTER TABLE referral_redemptions ADD COLUMN reward_kind TEXT NOT NULL DEFAULT 'time'"
            )
        credit_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(referral_credits)")
        }
        if "data_bytes" not in credit_columns:
            conn.execute(
                "ALTER TABLE referral_credits ADD COLUMN data_bytes INTEGER NOT NULL DEFAULT 0"
            )
        subscription_columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(subscriptions)").fetchall()
        }
        if "subscription_id" not in subscription_columns:
            conn.execute("ALTER TABLE subscriptions ADD COLUMN subscription_id TEXT")
        if "total_bytes" not in subscription_columns:
            conn.execute(
                "ALTER TABLE subscriptions ADD COLUMN total_bytes INTEGER NOT NULL DEFAULT 0"
            )
        conn.execute(
            """
            UPDATE orders
            SET client_email='tg' || user_id || '_' || (id + 200)
            WHERE client_email='tg' || user_id || '_order' || id
            """
        )
        conn.execute(
            """
            UPDATE subscriptions
            SET client_email='tg' || user_id || '_' || (order_id + 200)
            WHERE client_email='tg' || user_id || '_order' || order_id
            """
        )
        for plan_key, plan in PLANS.items():
            if plan["traffic_gb"]:
                conn.execute(
                    """
                    UPDATE subscriptions
                    SET total_bytes=?
                    WHERE plan_key=? AND total_bytes=0
                    """,
                    (plan["traffic_gb"] * 1024 ** 3, plan_key),
                )


def save_user(update: Update, language=None):
    user = update.effective_user
    if not user:
        return
    with db_connect() as conn:
        row = conn.execute("SELECT language FROM users WHERE user_id = ?", (user.id,)).fetchone()
        chosen_language = language or (row["language"] if row else LANG_EN)
        conn.execute(
            """
            INSERT INTO users(user_id, username, first_name, language, created_at)
            VALUES(?,?,?,?,?)
            ON CONFLICT(user_id) DO UPDATE SET
                username=excluded.username,
                first_name=excluded.first_name,
                language=excluded.language
            """,
            (user.id, user.username or "", user.first_name or "", chosen_language, now_iso()),
        )


def get_language(user_id):
    with db_connect() as conn:
        row = conn.execute("SELECT language FROM users WHERE user_id = ?", (user_id,)).fetchone()
    return row["language"] if row else LANG_EN


def set_language(user_id, language):
    with db_connect() as conn:
        conn.execute("UPDATE users SET language=? WHERE user_id=?", (language, user_id))


def create_order(user_id, plan_key, referral_code=None):
    plan = PLANS[plan_key]
    timestamp = now_iso()
    with db_connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO orders(user_id, plan_key, amount, status, referral_code, created_at, updated_at)
            VALUES(?,?,?,?,?,?,?)
            """,
            (user_id, plan_key, plan["price"], "awaiting_receipt", referral_code, timestamp, timestamp),
        )
        return cur.lastrowid


def create_trial_order(user_id):
    timestamp = now_iso()
    with db_connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        previous_trial = conn.execute(
            "SELECT id FROM orders WHERE user_id=? AND plan_key='trial'",
            (user_id,),
        ).fetchone()
        if previous_trial:
            return None, "already_used"

        previous_paid_order = conn.execute(
            """
            SELECT 1 FROM orders
            WHERE user_id=? AND plan_key != 'trial'
              AND status NOT IN ('awaiting_receipt', 'pending_review', 'rejected')
            LIMIT 1
            """,
            (user_id,),
        ).fetchone()
        if previous_paid_order:
            return None, "existing_customer"

        cur = conn.execute(
            """
            INSERT INTO orders(user_id, plan_key, amount, status, created_at, updated_at)
            VALUES(?,?,?,?,?,?)
            """,
            (user_id, "trial", 0, "provisioning", timestamp, timestamp),
        )
        return cur.lastrowid, None


def get_or_create_referral_code(user_id):
    with db_connect() as conn:
        row = conn.execute(
            "SELECT code FROM referral_codes WHERE user_id=?",
            (user_id,),
        ).fetchone()
        if row:
            return row["code"]

        while True:
            code = secrets.token_hex(4).upper()
            try:
                conn.execute(
                    "INSERT INTO referral_codes(code, user_id, created_at) VALUES(?,?,?)",
                    (code, user_id, now_iso()),
                )
                return code
            except sqlite3.IntegrityError:
                row = conn.execute(
                    "SELECT code FROM referral_codes WHERE user_id=?",
                    (user_id,),
                ).fetchone()
                if row:
                    return row["code"]
                continue


def valid_referral_code(code, referred_user_id):
    normalized = code.strip().upper()
    with db_connect() as conn:
        row = conn.execute(
            """
            SELECT code, user_id, successful_uses
            FROM referral_codes
            WHERE code=? AND successful_uses < ?
            """,
            (normalized, MAX_REFERRAL_USES),
        ).fetchone()
    if not row or row["user_id"] == referred_user_id:
        return None
    return row


def referral_rewards_for_order(order):
    referral_valid = bool(
        is_new_customer(order["user_id"], order["id"])
        and order["referral_code"]
        and valid_referral_code(order["referral_code"], order["user_id"])
    )
    with db_connect() as conn:
        row = conn.execute(
            "SELECT days FROM referral_credits WHERE user_id=?",
            (order["user_id"],),
        ).fetchone()
    credit_days = row["days"] if row else 0
    referral_days = REFERRAL_BONUS_DAYS if referral_valid else 0
    return credit_days + referral_days, referral_valid, credit_days


def is_new_customer(user_id, excluding_order_id=None):
    query = """
        SELECT 1 FROM orders
        WHERE user_id=? AND plan_key != 'trial'
          AND status NOT IN ('awaiting_receipt', 'pending_review', 'rejected')
    """
    params = [user_id]
    if excluding_order_id is not None:
        query += " AND id != ?"
        params.append(excluding_order_id)
    query += " LIMIT 1"
    with db_connect() as conn:
        return conn.execute(query, params).fetchone() is None


def get_order(order_id):
    with db_connect() as conn:
        return conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()


def update_order(order_id, **fields):
    if not fields:
        return
    fields["updated_at"] = now_iso()
    columns = ", ".join(f"{key}= ?" for key in fields)
    values = list(fields.values()) + [order_id]
    with db_connect() as conn:
        conn.execute(f"UPDATE orders SET {columns} WHERE id=?", values)


def add_subscription(
    order, client_uuid, client_email, subscription_id, sub_url, expires_at, total_bytes
):
    with db_connect() as conn:
        conn.execute(
            """
            INSERT INTO subscriptions
            (user_id, order_id, plan_key, client_uuid, client_email, subscription_id,
             subscription_url, expires_at, total_bytes, status, created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                order["user_id"],
                order["id"],
                order["plan_key"],
                client_uuid,
                client_email,
                subscription_id,
                sub_url,
                expires_at,
                total_bytes,
                "active",
                now_iso(),
            ),
        )


def referrer_reward_target(referrer_user_id):
    with db_connect() as conn:
        return conn.execute(
            """
            SELECT * FROM subscriptions
            WHERE user_id=? AND status='active' AND expires_at > ?
              AND plan_key != 'trial'
            ORDER BY expires_at ASC, id ASC
            LIMIT 1
            """,
            [referrer_user_id, now_iso()],
        ).fetchone()


def apply_referral_rewards(
    order,
    credit_days_used,
    referral_valid,
    reward_days,
    referrer_subscription_id=None,
    referrer_expiry=None,
    referrer_panel_updated=True,
):
    with db_connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if credit_days_used:
            conn.execute(
                """
                UPDATE referral_credits
                SET days=MAX(days-?, 0)
                WHERE user_id=?
                """,
                (credit_days_used, order["user_id"]),
            )
            conn.execute(
                "DELETE FROM referral_credits WHERE user_id=? AND days=0 AND data_bytes=0",
                (order["user_id"],),
            )

        if not referral_valid:
            return None

        code_row = conn.execute(
            """
            SELECT code, user_id, successful_uses
            FROM referral_codes
            WHERE code=? AND successful_uses < ?
            """,
            (order["referral_code"].strip().upper(), MAX_REFERRAL_USES),
        ).fetchone()
        previous_paid_order = conn.execute(
            """
            SELECT 1 FROM orders
            WHERE user_id=? AND id != ?
              AND status NOT IN ('awaiting_receipt', 'pending_review', 'rejected')
            LIMIT 1
            """,
            (order["user_id"], order["id"]),
        ).fetchone()
        if (
            not code_row
            or code_row["user_id"] == order["user_id"]
            or previous_paid_order
        ):
            raise RuntimeError("Referral code is no longer eligible for this order")

        updated_code = conn.execute(
            """
            UPDATE referral_codes
            SET successful_uses=successful_uses+1
            WHERE code=? AND successful_uses < ?
            """,
            (code_row["code"], MAX_REFERRAL_USES),
        )
        if updated_code.rowcount != 1:
            raise RuntimeError("Referral code has already reached its use limit")

        reward_status = "completed"
        if referrer_subscription_id is not None:
            if referrer_panel_updated and referrer_expiry:
                conn.execute(
                    """
                    UPDATE subscriptions
                    SET expires_at=?
                    WHERE id=?
                    """,
                    (referrer_expiry, referrer_subscription_id),
                )
            else:
                reward_status = "needs_manual_panel_update"
        else:
            conn.execute(
                """
                INSERT INTO referral_credits(user_id, days, data_bytes) VALUES(?,?,?)
                ON CONFLICT(user_id) DO UPDATE SET
                    days=days+excluded.days
                """,
                (code_row["user_id"], reward_days, 0),
            )

        conn.execute(
            """
            INSERT INTO referral_redemptions
            (order_id, code, referrer_user_id, referred_user_id, reward_days,
             reward_data_bytes, reward_kind, reward_status, created_at)
            VALUES(?,?,?,?,?,?,?,?,?)
            """,
            (
                order["id"],
                code_row["code"],
                code_row["user_id"],
                order["user_id"],
                reward_days,
                0,
                "time",
                reward_status,
                now_iso(),
            ),
        )
        return {
            "referrer_user_id": code_row["user_id"],
            "reward_status": reward_status,
            "subscription_id": referrer_subscription_id,
            "reward_days": reward_days,
        }


# ---------------------------- Text / keyboards ----------------------------
def tr(language, en, my):
    return my if language == LANG_MY else en


def main_keyboard(language):
    return ReplyKeyboardMarkup(
        [
            [tr(language, "🛒 Buy VPN", "🛒 VPN ဝယ်ရန်")],
            [tr(language, "🆓 Free Trial", "🆓 အခမဲ့ စမ်းသုံးရန်")],
            [tr(language, "📖 VPN Setup Guide", "📖 VPN ချိတ်နည်း")],
            [
                tr(language, "🎁 Referral", "🎁 မိတ်ဆွေဖိတ်ခေါ်ရန်"),
                tr(language, "🆘 Support", "🆘 အကူအညီ"),
            ],
            [tr(language, "🌐 Language", "🌐 ဘာသာစကား")],
        ],
        resize_keyboard=True,
    )


def plans_keyboard(language):
    rows = []
    for key, plan in PLANS.items():
        name = plan["name_my"] if language == LANG_MY else plan["name_en"]
        rows.append([InlineKeyboardButton(f"{name} — {plan['price']:,} MMK", callback_data=f"buy:{key}")])
    return InlineKeyboardMarkup(rows)


def admin_order_keyboard(order_id):
    return InlineKeyboardMarkup(
        [[
            InlineKeyboardButton("✅ Approve & Provision", callback_data=f"admin:approve:{order_id}"),
            InlineKeyboardButton("❌ Reject", callback_data=f"admin:reject:{order_id}"),
        ]]
    )


# ---------------------------- 3x-ui API ----------------------------
class XUI:
    def __init__(self):
        if not XUI_BASE_URL.strip("/"):
            raise RuntimeError("XUI_BASE_URL is missing")
        if not XUI_API_TOKEN:
            raise RuntimeError("XUI_API_TOKEN is missing")

        auth = XUI_API_TOKEN.strip()
        if auth and not auth.lower().startswith("bearer "):
            auth = "Bearer " + auth

        self.client = httpx.Client(
            base_url=XUI_BASE_URL,
            timeout=httpx.Timeout(25.0),
            follow_redirects=False,
            headers={
                "Authorization": auth,
                "Accept": "application/json",
            },
        )

    def close(self):
        self.client.close()

    def request_json(self, method, path, **kwargs):
        response = self.client.request(method, path.lstrip("/"), **kwargs)
        response.raise_for_status()
        try:
            data = response.json()
        except ValueError as exc:
            raise RuntimeError(
                f"3x-ui returned non-JSON response (HTTP {response.status_code}). Check XUI_BASE_URL and the panel API path."
            ) from exc
        if isinstance(data, dict) and data.get("success") is False:
            raise RuntimeError(str(data.get("msg") or data.get("message") or "3x-ui API returned success=false"))
        return data

    def add_client(self, client_data):
        payload = {
            "client": {
                "id": client_data.get("id"),
                "email": client_data.get("email"),
                "enable": client_data.get("enable", True),
                "limitIp": int(client_data.get("limitIp", 0) or 0),
                "limitHwid": int(client_data.get("limitHwid", 0) or 0),
                "totalGB": int(client_data.get("totalGB", 0) or 0),
                "expiryTime": int(client_data.get("expiryTime", 0) or 0),
                "flow": client_data.get("flow", ""),
                "tgId": int(client_data.get("tgId", 0) or 0),
                "subId": client_data.get("subId", ""),
                "comment": client_data.get("comment", ""),
            },
            "inboundIds": [XUI_INBOUND_ID],
        }
        logger.info("3x-ui add_client: email=%r, inbound_id=%s", client_data.get("email"), XUI_INBOUND_ID)
        return self.request_json("POST", "panel/api/clients/add", json=payload)

    def happ_link(self, email):
        response = self.request_json(
            "GET",
            f"panel/api/clients/get/{quote(email, safe='')}",
        )
        if not isinstance(response, dict):
            raise RuntimeError("Unexpected 3x-ui client response while generating Happ link")
        client_data = response.get("obj", response.get("data", response))
        if not isinstance(client_data, dict):
            raise RuntimeError("Unexpected 3x-ui client response while generating Happ link")

        client = client_data.get("client", client_data)
        if not isinstance(client, dict) or client.get("email") != email:
            raise RuntimeError("Could not safely identify the 3x-ui client for Happ link generation")
        client_id = client.get("id")
        if isinstance(client_id, bool) or not isinstance(client_id, (int, str)) or not str(client_id).isdigit():
            raise RuntimeError("3x-ui client response has no valid client record ID for Happ link generation")

        result = self.request_json(
            "POST",
            f"panel/api/clients/happLink/{client_id}",
        )
        if not isinstance(result, dict):
            raise RuntimeError("Unexpected 3x-ui response while generating Happ link")
        link_data = result.get("obj", result.get("data", result))
        if not isinstance(link_data, dict):
            raise RuntimeError("Unexpected 3x-ui response while generating Happ link")
        link = link_data.get("encryptedLink")
        if not isinstance(link, str) or not link.startswith("happ://crypt5/"):
            raise RuntimeError("3x-ui returned an invalid Happ Crypt5 link")
        return link

    def update_client(self, email, **changes):
        response = self.request_json(
            "GET",
            f"panel/api/clients/get/{quote(email, safe='')}",
        )
        client_data = response.get("obj", response.get("data", response))
        if not isinstance(client_data, dict):
            raise RuntimeError("Unexpected 3x-ui client response while updating referral reward")

        nested_client = client_data.get("client")
        if isinstance(nested_client, dict):
            client = dict(nested_client)
        else:
            client = {
                key: value
                for key, value in client_data.items()
                if key not in {"inboundIds", "traffic"}
            }
        if client.get("email") != email:
            raise RuntimeError("Could not safely identify the 3x-ui client for referral reward update")

        inbound_ids = client_data.get("inboundIds")
        if not isinstance(inbound_ids, list) or not inbound_ids:
            raise RuntimeError("3x-ui client response has no inbound IDs; refusing referral update")

        client = dict(client)
        client.update(changes)
        result = self.request_json(
            "POST",
            f"panel/api/clients/update/{quote(email, safe='')}",
            json={"client": client, "inboundIds": inbound_ids},
        )
        return result, client


def provision_client(order, bonus_days=0):
    plan = TRIAL_PLAN if order["plan_key"] == "trial" else PLANS[order["plan_key"]]
    client_uuid = str(uuid.uuid4())
    order_number = public_order_number(order["id"])
    client_email = f"tg{order['user_id']}_{order_number}"
    subscription_id = uuid.uuid4().hex[:16]
    if not client_email.strip():
        raise ValueError(f"Client email is empty for order #{order_number}")
    expires_at_dt = datetime.now(timezone.utc) + timedelta(days=plan["days"] + bonus_days)
    expiry_ms = int(expires_at_dt.timestamp() * 1000)
    total_bytes = int(plan["traffic_gb"] * 1024 ** 3) if plan["traffic_gb"] else 0

    client_data = {
        "id": client_uuid,
        "email": client_email,
        "enable": True,
        "limitIp": 0,
        "limitHwid": int(plan["devices"]),
        "totalGB": total_bytes,
        "expiryTime": expiry_ms,
        "flow": "xtls-rprx-vision",
        "tgId": int(order["user_id"]),
        "subId": subscription_id,
        "comment": f"Telegram order #{order_number}",
    }

    if not LIVE_PROVISIONING:
        return (
            client_uuid,
            client_email,
            subscription_id,
            "",
            expires_at_dt.isoformat(),
            total_bytes,
        )

    xui = XUI()
    try:
        result = xui.add_client(client_data)
        if isinstance(result, dict) and result.get("success") is False:
            raise RuntimeError(str(result.get("msg", "3x-ui rejected client creation")))
        if not SUBSCRIPTION_URL_TEMPLATE:
            raise RuntimeError("SUBSCRIPTION_URL_TEMPLATE is missing from .env")
        sub_url = SUBSCRIPTION_URL_TEMPLATE.format(sub_id=subscription_id)
    finally:
        xui.close()

    return (
        client_uuid,
        client_email,
        subscription_id,
        sub_url,
        expires_at_dt.isoformat(),
        total_bytes,
    )


# ---------------------------- User commands ----------------------------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user:
        return
    with db_connect() as conn:
        existing = conn.execute("SELECT language FROM users WHERE user_id=?", (user.id,)).fetchone()
    if not existing:
        save_user(update, LANG_EN)
        await update.message.reply_text(
            "Welcome! Please choose your language / ဘာသာစကားရွေးချယ်ပါ။",
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("English", callback_data="lang:en"), InlineKeyboardButton("မြန်မာ", callback_data="lang:my")]]
            ),
        )
        return
    save_user(update)
    lang = get_language(user.id)
    await update.message.reply_text(
        tr(lang, "Welcome back! Choose an option below.", "ပြန်လည်ကြိုဆိုပါတယ်။ အောက်ပါ menu ကိုရွေးပါ။"),
        reply_markup=main_keyboard(lang),
    )


async def start_trial(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user:
        return
    lang = get_language(user.id)
    if not LIVE_PROVISIONING:
        await update.message.reply_text(
            tr(
                lang,
                "The free trial is unavailable. Please contact support.",
                "အခမဲ့အစမ်းသုံးခြင်းကို လောလောဆယ် မရနိုင်ပါ။ Support ကိုဆက်သွယ်ပါ။",
            ),
            reply_markup=main_keyboard(lang),
        )
        return

    order_id, reason = create_trial_order(user.id)
    if reason:
        message = (
            "You have already used your one-time trial."
            if reason == "already_used"
            else "The free trial is for new users who have not placed a paid order."
        )
        message_my = (
            "သင့်တစ်ကြိမ်သုံး အစမ်းသုံးကာလကို အသုံးပြုပြီးပါပြီ။"
            if reason == "already_used"
            else "အခမဲ့အစမ်းသုံးခြင်းကို paid order မတင်ဖူးသော user အသစ်များအတွက်သာ ရရှိနိုင်ပါသည်။"
        )
        await update.message.reply_text(
            tr(lang, message, message_my),
            reply_markup=main_keyboard(lang),
        )
        return

    order_number = public_order_number(order_id)
    order = get_order(order_id)
    try:
        (
            client_uuid,
            client_email,
            subscription_id,
            sub_url,
            expires_at,
            total_bytes,
        ) = provision_client(order)
    except Exception as exc:
        logger.exception("Trial provisioning failed for order #%s", order_number)
        error_text = str(exc)[:1500]
        update_order(order_id, status="provisioning_error", error_message=error_text)
        await context.bot.send_message(
            ADMIN_ID,
            f"⚠️ Trial provisioning failed or returned an ambiguous result for order #{order_number} (user {user.id}). Check 3x-ui before retrying.\n\nError: {error_text}",
        )
        await update.message.reply_text(
            tr(
                lang,
                "Trial setup needs manual review. Please contact support.",
                "Trial setup ကို admin စစ်ဆေးရန်လိုအပ်နေပါသည်။ Support ကိုဆက်သွယ်ပါ",
            ),
            reply_markup=main_keyboard(lang),
        )
        return

    if not sub_url:
        update_order(
            order_id,
            status="provisioned_missing_link",
            client_uuid=client_uuid,
            client_email=client_email,
            error_message="Trial client was created, but 3x-ui did not return a Happ Crypt5 link.",
        )
        try:
            await context.bot.send_message(
                ADMIN_ID,
                f"⚠️ Trial order #{order_number} was created for user {user.id}, but no subscription URL was generated. Check 3x-ui and reconcile manually.",
            )
        except Exception:
            logger.exception("Could not notify admin about missing trial link for order #%s", order_number)
        await update.message.reply_text(
            tr(
                lang,
                "Your trial client was created, but its link needs administrator setup. Please contact support.",
                "Trial client ဖန်တီးပြီးပါပြီ၊ သို့သော် link ပြင်ဆင်ရန် admin လိုအပ်နေပါသည်။ Support ကိုဆက်သွယ်ပါ။",
            ),
            reply_markup=main_keyboard(lang),
        )
        return

    try:
        add_subscription(
            order,
            client_uuid,
            client_email,
            subscription_id,
            sub_url,
            expires_at,
            total_bytes,
        )
        update_order(
            order_id,
            status="approved",
            client_uuid=client_uuid,
            client_email=client_email,
            subscription_url=sub_url,
            error_message=None,
        )
    except Exception as exc:
        logger.exception("Could not save trial subscription for order #%s", order_number)
        error_text = str(exc)[:1500]
        update_order(order_id, status="provisioning_error", error_message=error_text)
        await context.bot.send_message(
            ADMIN_ID,
            f"⚠️ Trial client for order #{order_number} may exist, but saving its subscription failed (user {user.id}). Check 3x-ui before retrying.\n\nError: {error_text}",
        )
        await update.message.reply_text(
            tr(
                lang,
                "Trial setup needs manual review. Please contact support and do not request another trial.",
                "Trial setup ကို admin စစ်ဆေးရန်လိုအပ်နေပါသည်။ Support ကိုဆက်သွယ်ပြီး နောက်ထပ် trial မတောင်းပါနှင့်။",
            ),
            reply_markup=main_keyboard(lang),
        )
        return

    await update.message.reply_text(
        tr(
            lang,
            "အခမဲ့ အစမ်းသုံး key ရပါပြီ\n",
            "အစမ်းသုံး key အား 24 နာရီ သို့မဟုတ် ဒေတာ သုံးဆွဲမှု 3 GB ပြည့်သည်အထိ သုံးဆွဲနိုင်မှာဖြစ်ပါတယ်\n"
            "အောက်ဖော်ပြပါ message သည် သင်၏ VPN key ဖြစ်ပါတယ်။ VPN key အား copy လုပ်ပြီး 'Happ — Proxy Utility' အက်ပလီကေးရှင်း ထဲသို့ paste လုပ်ပါ။ Happ အက်ပလီကေးရှင်း ဒေါင်းလုဒ်ဆွဲနည်းအား menu မှ တဆင့် လေ့လာနိုင်ပါတယ်။",
        )
    )
    await update.message.reply_text(sub_url, disable_web_page_preview=True)
    await update.message.reply_text(
        installation_guide(lang),
        reply_markup=main_keyboard(lang),
        disable_web_page_preview=True,
    )


async def language_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    language = query.data.split(":", 1)[1]
    save_user(update, language)
    set_language(query.from_user.id, language)
    await query.message.reply_text(
        tr(
            language,
            "Language set to English. Choose an option below.",
            "ဘာသာစကားကို မြန်မာလို သတ်မှတ်ပြီးပါပြီ။ အောက်ပါ menu ကိုရွေးပါ။",
        ),
        reply_markup=main_keyboard(language),
    )


async def handle_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (update.message.text or "").strip()
    user_id = update.effective_user.id
    lang = get_language(user_id)

    if text in ("🛒 Buy VPN", "🛒 VPN ဝယ်ရန်"):
        await update.message.reply_text(
            tr(lang, "Choose your VPN plan:", "VPN package ကိုရွေးချယ်ပါ။"),
            reply_markup=plans_keyboard(lang),
        )
    elif text in ("🆓 Free Trial", "🆓 အခမဲ့ စမ်းသုံးရန်"):
        await start_trial(update, context)
    elif text in ("📖 VPN Installation Guide", "📖 VPN ချိတ်နည်း"):
        await update.message.reply_text(
            installation_guide(lang),
            reply_markup=main_keyboard(lang),
            disable_web_page_preview=True,
        )
    elif text in ("🆘 Support", "🆘 အကူအညီ"):
        await update.message.reply_text(
            tr(lang, SUPPORT_MESSAGE_EN, SUPPORT_MESSAGE_MY),
            reply_markup=main_keyboard(lang),
        )
    elif text in ("🎁 Referral", "🎁 မိတ်ဆွေဖိတ်ခေါ်ရန်"):
        code = get_or_create_referral_code(user_id)
        with db_connect() as conn:
            row = conn.execute(
                """
                SELECT successful_uses,
                       COALESCE((SELECT days FROM referral_credits WHERE user_id=?), 0) AS credit_days,
                       COALESCE((SELECT data_bytes FROM referral_credits WHERE user_id=?), 0) AS credit_bytes
                FROM referral_codes
                WHERE code=?
                """,
                (user_id, user_id, code),
            ).fetchone()
        uses_left = MAX_REFERRAL_USES - row["successful_uses"]
        credit_gb = row["credit_bytes"] / (1024 ** 3)
        legacy_credit_notice = (
            f"\nLegacy data credit not applied under the current referral policy: "
            f"{credit_gb:g} GB. Contact support about this balance."
            if row["credit_bytes"]
            else ""
        )
        await update.message.reply_text(
            tr(
                lang,
                f"Your referral code: {code}\nUses remaining: {uses_left}\n"
                f"Saved time credit: {row['credit_days']} days\n"
                "Share it with a first-time customer buying any plan. When their payment is approved, "
                "both of you get 14 extra days. Your reward extends your earliest-expiring active "
                "subscription, or is saved as time credit if you have no active subscription. "
                "Each code works for 3 approved purchases."
                f"{legacy_credit_notice}",
                f"သင့် referral code: {code}\nအသုံးပြုနိုင်သေးသည့်အကြိမ်: {uses_left}\n\n"
                f"သိမ်းဆည်းထားသော အချိန် credit: {row['credit_days']} ရက်\n\n"
                "ပထမဆုံး ကျွန်တော့်ဆီမှ VPN Key ဝယ်ယူသည့် အော်ဒါအတွက်သာ Referral Code အသုံးပြုနိုင်ပါသည်။\n\n "
                "ဝယ်ယူသည့် အော်ဒါအတွက် ငွေပေးချေမှု အတည်ပြုပြီးပါက နှစ်ဦးစလုံး VPN ၁၄ ရက်အပိုရမည်။\n\n "
                "သင်သည် active subscription ရှိပါက အစောဆုံး သက်တမ်းကုန်မည့် subscription ကို သက်တမ်းတိုးပေးမည်။\n"
                "subscription လက်ကျန် မရှိပါက နောင် ဝယ်ယူမည့် အချိန်အတွက် သိမ်းဆည်း ထားပါမည်။ Referral Code တစ်ခုကို ၃ ကြိမ်သာ အသုံးပြုနိုင်သည်။"
                "Code တစ်ခုကို ၃ ကြိမ်သာ အသုံးပြုနိုင်သည်။"
                + (
                    f"\nလက်ရှိ referral စည်းမျဉ်းတွင် အသုံးမပြုတော့သော ယခင် data credit: "
                    f"{credit_gb:g} GB။ ဤလက်ကျန်အတွက် Support ကိုဆက်သွယ်ပါ။"
                    if row["credit_bytes"]
                    else ""
                ),
            ),
            reply_markup=main_keyboard(lang),
        )
    elif text in ("🌐 Language", "🌐 ဘာသာစကား"):
        await update.message.reply_text(
            "Choose language / ဘာသာစကားရွေးချယ်ပါ။",
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("English", callback_data="lang:en"), InlineKeyboardButton("မြန်မာ", callback_data="lang:my")]]
            ),
        )
    else:
        await update.message.reply_text(
            tr(lang, "Please choose an option from the menu.", "Menu ထဲမှ ရွေးချယ်ပါ။"),
            reply_markup=main_keyboard(lang),
        )
    return ConversationHandler.END


async def start_order(update, context, plan_key, referral_code=None, query=None):
    user_id = update.effective_user.id
    lang = get_language(user_id)
    plan = PLANS[plan_key]
    order_id = create_order(user_id, plan_key, referral_code)
    context.user_data["pending_order_id"] = order_id
    context.user_data.pop("pending_plan_key", None)

    message, reply_markup = build_escrow_checkout_response(order_id, user_id, plan_key, lang)
    if query:
        await query.message.reply_text(message, reply_markup=reply_markup, disable_web_page_preview=True)
    else:
        await update.message.reply_text(message, reply_markup=reply_markup, disable_web_page_preview=True)
    return ConversationHandler.END


async def receive_referral_code(update: Update, context: ContextTypes.DEFAULT_TYPE):
    plan_key = context.user_data.get("pending_plan_key")
    if not plan_key or plan_key not in PLANS:
        await update.message.reply_text("Please choose your plan again.")
        return ConversationHandler.END
    code = (update.message.text or "").strip()
    user_id = update.effective_user.id
    if not is_new_customer(user_id):
        await update.message.reply_text(
            "Referral codes are only available on a customer's first purchase. Send /skip to continue without one."
        )
        return WAITING_REFERRAL_CODE
    if not valid_referral_code(code, user_id):
        await update.message.reply_text(
            "That code is invalid, expired, or belongs to you. Try another code or send /skip."
        )
        return WAITING_REFERRAL_CODE
    return await start_order(update, context, plan_key, code)


async def skip_referral_code(update: Update, context: ContextTypes.DEFAULT_TYPE):
    plan_key = context.user_data.get("pending_plan_key")
    if not plan_key or plan_key not in PLANS:
        await update.message.reply_text("Please choose your plan again.")
        return ConversationHandler.END
    return await start_order(update, context, plan_key)


async def buy_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    plan_key = query.data.split(":", 1)[1]
    if plan_key not in PLANS:
        await query.message.reply_text("Unknown plan.")
        return

    return await start_order(update, context, plan_key, query=query)


async def receive_receipt(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    order_id = context.user_data.get("pending_order_id")
    if not order_id:
        await update.message.reply_text(
            "I couldn't find a pending order. Please choose Buy VPN first.",
            reply_markup=main_keyboard(get_language(user.id)),
        )
        return ConversationHandler.END

    order = get_order(order_id)
    if not order or order["user_id"] != user.id:
        await update.message.reply_text("Order not found. Please start again.")
        return ConversationHandler.END

    file_id = None
    if update.message.photo:
        file_id = update.message.photo[-1].file_id
    elif update.message.document:
        file_id = update.message.document.file_id

    if not file_id:
        await update.message.reply_text("Please send the receipt as a photo or image file.")
        return WAITING_RECEIPT

    update_order(order_id, receipt_file_id=file_id, status="pending_review")
    plan = PLANS[order["plan_key"]]
    username = f"@{user.username}" if user.username else "(no username)"
    order_number = public_order_number(order_id)
    caption = (
        f"New payment receipt\nOrder: #{order_number}\nUser: {user.full_name} ({user.id}) {username}\n"
        f"Plan: {plan['name_en']}\nAmount: {order['amount']:,} MMK"
    )

    if ADMIN_ID:
        try:
            if update.message.photo:
                await context.bot.send_photo(
                    chat_id=ADMIN_ID,
                    photo=file_id,
                    caption=caption,
                    reply_markup=admin_order_keyboard(order_id),
                )
            else:
                await context.bot.send_document(
                    chat_id=ADMIN_ID,
                    document=file_id,
                    caption=caption,
                    reply_markup=admin_order_keyboard(order_id),
                )
        except Exception:
            logger.exception("Could not forward receipt to admin")
            await update.message.reply_text("Receipt received, but the admin notification failed. Please contact support.")
            return ConversationHandler.END

    lang = get_language(user.id)
    support_label = f"@{SUPPORT_USERNAME.lstrip('@')}" if SUPPORT_USERNAME else "support"
    await update.message.reply_text(
        tr(lang, f"Receipt received. Your order is waiting for admin review.\n After review, you will receive the VPN key directly via the bot in this chat. It could take some time for admin to review the payment receipt.\n Please wait patiently and if you don't receive any updates within 6 hours.\n Contact Support on Telegram at {support_label}", f"ငွေလွှဲပြေစာ လက်ခံရရှိပါပြီ။ ပြေစာ စစ်ဆေးရန် အချိန်အနည်းငယ်ကြာနိုင်ပါသည်။ \n Admin မှ ပြေစာ စစ်ဆေး ပြီးလျှင် VPN key အား bot မှ တဆင့် တိုက်ရိုက် ပို့ပေးသွားပါိလိမ့်မည်။ \n ပြေစာ ပေးပို့‌ပြီး 6 နာရီအတွင်း မည့်သည့်အကြောင်းကြားစာ မရပါက Admin အား တိုက်ရိုက်ဆက်သွယ်ပေးပါ။ Admin ၏ Telegram အကောင့်: {support_label}"),
        reply_markup=main_keyboard(lang),
    )
    context.user_data.pop("pending_order_id", None)
    return ConversationHandler.END


# ---------------------------- Admin actions ----------------------------
async def admin_order_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    if query.from_user.id != ADMIN_ID:
        return

    parts = query.data.split(":")
    action, order_id = parts[1], int(parts[2])
    order_number = public_order_number(order_id)
    order = get_order(order_id)

    if not order:
        await query.message.reply_text(f"Order #{order_number} not found.")
        return

    if action == "reject":
        if order["status"] not in ("pending_review", "awaiting_receipt"):
            await query.message.reply_text(
                f"Order #{order_number} is already {order['status']}. No action taken."
            )
            return
        update_order(order_id, status="rejected", error_message=None)
        await query.message.reply_text(f"❌ Order #{order_number} rejected.")
        try:
            await context.bot.send_message(
                order["user_id"],
                f"Your payment for order #{order_number} was rejected. Please contact support for details.",
            )
        except Exception:
            logger.exception("Could not notify customer about rejection")
        return

    if action == "approve":
        if order["status"] != "pending_review":
            await query.message.reply_text(
                f"Order #{order_number} is currently '{order['status']}'. No action taken."
            )
            return

        update_order(order_id, status="provisioning")
        await query.message.reply_text(
            f"⏳ Order #{order_number}: provisioning started. Do not click approve again."
        )

        try:
            bonus_days, referral_valid, credit_days_used = referral_rewards_for_order(order)
            (
                client_uuid,
                client_email,
                subscription_id,
                sub_url,
                expires_at,
                total_bytes,
            ) = provision_client(order, bonus_days)
            plan = PLANS[order["plan_key"]]

            referrer_reward = None
            referrer_panel_updated = True
            referrer_subscription = None
            referrer_expiry = None
            referrer_reward_days = REFERRAL_BONUS_DAYS
            if referral_valid:
                code_row = valid_referral_code(order["referral_code"], order["user_id"])
                if code_row:
                    referrer_subscription = referrer_reward_target(code_row["user_id"])
                    if referrer_subscription:
                        next_expiry = datetime.fromisoformat(
                            referrer_subscription["expires_at"]
                        ) + timedelta(days=referrer_reward_days)
                        referrer_expiry = next_expiry.isoformat()
                        if LIVE_PROVISIONING:
                            xui = None
                            try:
                                xui = XUI()
                                xui.update_client(
                                    referrer_subscription["client_email"],
                                    expiryTime=int(next_expiry.timestamp() * 1000),
                                )
                            except Exception:
                                referrer_panel_updated = False
                                logger.exception(
                                    "Could not update referrer client for referral order #%s",
                                    order_number,
                                )
                            finally:
                                if xui:
                                    xui.close()

            referrer_reward = apply_referral_rewards(
                order,
                credit_days_used,
                referral_valid,
                referrer_reward_days,
                referrer_subscription["id"] if referrer_subscription else None,
                referrer_expiry,
                referrer_panel_updated,
            )

            if LIVE_PROVISIONING and not sub_url:
                update_order(
                    order_id,
                    status="provisioned_missing_link",
                    client_uuid=client_uuid,
                    client_email=client_email,
                    error_message="Client was created, but 3x-ui did not return a Happ Crypt5 link.",
                )
                await context.bot.send_message(
                    order["user_id"],
                    f"Your VPN client was created, but the subscription link needs admin setup. Please contact support and quote order #{order_number}.",
                )
                await context.bot.send_message(
                    ADMIN_ID,
                    f"⚠️ Order #{order_number}: client creation returned successfully but 3x-ui did not return a Happ Crypt5 link.\nClient email: {client_email}\nUUID: {client_uuid}\nCheck Happ link generation and subscription settings in 3x-ui, then reconcile manually.",
                )
                return

            add_subscription(
                order,
                client_uuid,
                client_email,
                subscription_id,
                sub_url,
                expires_at,
                total_bytes,
            )
            update_order(
                order_id,
                status="approved",
                client_uuid=client_uuid,
                client_email=client_email,
                subscription_url=sub_url,
                error_message=None,
            )

            referral_warning = ""
            if order["referral_code"] and not referral_valid:
                referral_warning = "\nThe referral code was no longer eligible when payment was approved."

            if LIVE_PROVISIONING:
                customer_language = get_language(order["user_id"])
                message = (
                    f"✅ Payment approved — order #{order_number}\n"
                    f"Plan: {plan['name_en']}\n"
                    f"Expires: {datetime.fromisoformat(expires_at).strftime('%Y-%m-%d %H:%M UTC')}"
                    f"{referral_warning}"
                    + tr(
                        customer_language,
                        "\n\nThe next message is your VPN key. Copy and paste it into Happ.",
                        "\n\nအောက်ဖော်ပြပါစာသည် သင့် VPN key ဖြစ်ပါသည်။ ၎င်းကို copy လုပ်ပြီး Happ ထဲသို့ paste လုပ်ပါ။",
                    )
                )
                if bonus_days:
                    message += f"\n\n🎁 Referral benefit applied: {bonus_days} extra days."
                await context.bot.send_message(order["user_id"], message)
                await context.bot.send_message(
                    order["user_id"],
                    sub_url,
                    disable_web_page_preview=True,
                )
                await context.bot.send_message(
                    order["user_id"],
                    installation_guide(customer_language),
                    reply_markup=main_keyboard(customer_language),
                    disable_web_page_preview=True,
                )
            else:
                message = (
                    f"✅ Order #{order_number} approved in DRY-RUN mode.\n"
                    f"Plan: {plan['name_en']}\n"
                    "No real VPN client was created. Set LIVE_PROVISIONING=true only after testing."
                )
                if bonus_days:
                    message += f"\n🎁 Referral benefit applied in dry-run: {bonus_days} extra days."
                message += referral_warning

            if not LIVE_PROVISIONING:
                await context.bot.send_message(order["user_id"], message)
            await context.bot.send_message(ADMIN_ID, f"✅ Order #{order_number} completed. Status: approved.")
            if referrer_reward:
                if referrer_reward["reward_status"] == "needs_manual_panel_update":
                    await context.bot.send_message(
                        ADMIN_ID,
                        f"⚠️ Referral reward for user {referrer_reward['referrer_user_id']} "
                        "needs a manual 3x-ui update. "
                        f"Referral use counted for order #{order_number}.",
                    )
                else:
                    reward_amount = f"{referrer_reward['reward_days']} days"
                    destination = (
                        "your active subscription"
                        if referrer_reward["subscription_id"] is not None
                        else "your saved time credit"
                    )
                    reward_message = (
                        f"🎁 Referral reward: {reward_amount} was added to {destination}."
                    )
                    try:
                        await context.bot.send_message(
                            referrer_reward["referrer_user_id"],
                            reward_message,
                        )
                    except Exception:
                        logger.exception(
                            "Could not notify referrer %s for order #%s",
                            referrer_reward["referrer_user_id"],
                            order_number,
                        )
        except Exception as exc:
            logger.exception("Provisioning failed for order #%s", order_number)
            error_text = str(exc)[:1500]
            update_order(order_id, status="provisioning_error", error_message=error_text)
            await context.bot.send_message(
                ADMIN_ID,
                f"⚠️ Provisioning failed or returned an ambiguous result for order #{order_number}.\n"
                "Do not approve again automatically. Check the 3x-ui inbound for this order/client before deciding whether to reconcile it manually.\n\n"
                f"Error: {error_text}",
            )
            try:
                await context.bot.send_message(
                    order["user_id"],
                    f"Your payment for order #{order_number} was received, but VPN setup needs manual review. Please wait for support; do not pay again.",
                )
            except Exception:
                logger.exception("Could not notify customer about provisioning failure")


# ---------------------------- Status / reminders / admin helpers ----------------------------
async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("Not authorized.")
        return
    order_id = None
    order_number = None
    if context.args:
        try:
            order_number = int(context.args[0].lstrip("#"))
            order_id = order_number - 200
        except ValueError:
            pass
    if order_number is not None:
        if order_id <= 0:
            await update.message.reply_text("Order not found.")
            return
        order = get_order(order_id)
        if not order:
            await update.message.reply_text("Order not found.")
            return
        await update.message.reply_text(
            f"Order #{public_order_number(order_id)}\nStatus: {order['status']}\nUser ID: {order['user_id']}\nPlan: {order['plan_key']}\nClient email: {order['client_email'] or '-'}\nUUID: {order['client_uuid'] or '-'}\nError: {order['error_message'] or '-'}"
        )
        return

    with db_connect() as conn:
        rows = conn.execute("SELECT id, user_id, plan_key, status, amount FROM orders ORDER BY id DESC LIMIT 15").fetchall()
    if not rows:
        await update.message.reply_text("No orders yet.")
        return
    lines = [
        f"#{public_order_number(r['id'])} | user {r['user_id']} | {r['plan_key']} | "
        f"{r['amount']:,} MMK | {r['status']}"
        for r in rows
    ]
    await update.message.reply_text("\n".join(lines))


async def database_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat = update.effective_chat
    if not user or not ADMIN_ID or user.id != ADMIN_ID:
        return
    if not chat or chat.type != "private":
        return

    try:
        preview = database_preview().encode("utf-8")
        await context.bot.send_document(
            chat_id=ADMIN_ID,
            document=InputFile(io.BytesIO(preview), filename="database-preview.html"),
            caption="Mobile-friendly, read-only database preview. Download and open the HTML file.",
        )
    except Exception:
        logger.exception("Could not create or send the admin database preview")
        await update.message.reply_text("Could not create the database preview. Check the bot logs.")


async def reminder_job(context: ContextTypes.DEFAULT_TYPE):
    today = datetime.now(timezone.utc)
    cutoff = today + timedelta(days=1)
    with db_connect() as conn:
        rows = conn.execute("SELECT * FROM subscriptions WHERE status='active' AND expires_at IS NOT NULL").fetchall()
    for sub in rows:
        try:
            expiry = datetime.fromisoformat(sub["expires_at"])
            if expiry.tzinfo is None:
                expiry = expiry.replace(tzinfo=timezone.utc)
            if today <= expiry <= cutoff:
                marker = f"reminder_sent_{sub['id']}"
                sent = context.application.bot_data.setdefault("reminders_sent_today", set())
                day_marker = f"{today.date()}:{marker}"
                if day_marker in sent:
                    continue
                sent.add(day_marker)
                await context.bot.send_message(
                    sub["user_id"],
                    f"""⏰ Your VPN subscription (order #{public_order_number(sub['order_id'])}) "expires on {expiry.date().isoformat()}. You can renew your subscription directly via this bot.\n 
                    သင်၏ VPN key (Order အမှတ်စဉ် :{public_order_number(sub['order_id'])} ) သည် {expiry.date().isoformat()} တွင် သက်တမ်း ကုန်ပါလိမ့်မည်။ VPN Key အား ဤ bot မှ တဆင့် တိုက်ရိုက်ထပ်မံ ဝယ်ယူနိုင်ပါသည်။"""
                )
        except Exception:
            logger.exception("Reminder failed for subscription id=%s", sub["id"])


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    lang = get_language(update.effective_user.id)
    text = tr(
        lang,
        "Use 'Buy VPN' option in the menu to select a plan, pay, and send your receipt. Use Referral to get your code. Use Support if you need help.",
        "VPN ဝယ်ရန် မှ menu မှ 'VPN ဝယ်ရန်' ခလုတ်အား package ရွေးပါ၊ ငွေလွှဲပြီး ပြေစာပို့ပါ။ Referral မှ code ရယူပါ။ အကူအညီလိုပါက Support ကိုအသုံးပြုပါ။",
    )
    if SUPPORT_USERNAME:
        text += f"\nSupport: @{SUPPORT_USERNAME.lstrip('@')}"
    if ADMIN_ID and update.effective_user.id == ADMIN_ID:
        text += "\nAdmin database preview: /database (private chat only)"
    await update.message.reply_text(text, reply_markup=main_keyboard(lang))


async def cancel_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.pop("pending_order_id", None)
    context.user_data.pop("pending_plan_key", None)
    await update.message.reply_text(
        "Cancelled. Use the menu whenever you're ready.",
        reply_markup=main_keyboard(get_language(update.effective_user.id)),
    )
    return ConversationHandler.END


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    logger.exception("Unhandled bot error", exc_info=context.error)


# ---------------------------- Main ----------------------------
def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN is missing from .env")
    if not ADMIN_ID:
        raise RuntimeError("ADMIN_ID is missing or invalid in .env")

    init_db()

    application = Application.builder().token(BOT_TOKEN).build()

    purchase_conversation = ConversationHandler(
        entry_points=[CallbackQueryHandler(buy_callback, pattern=r"^buy:")],
        states={
            WAITING_REFERRAL_CODE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, receive_referral_code),
                CommandHandler("skip", skip_referral_code),
            ],
            WAITING_RECEIPT: [
                MessageHandler(filters.PHOTO | filters.Document.IMAGE, receive_receipt),
                MessageHandler(filters.ALL & ~filters.COMMAND, receive_receipt),
            ]
        },
        fallbacks=[CommandHandler("cancel", cancel_command)],
        per_user=True,
        per_chat=True,
    )

    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("status", status_command))
    application.add_handler(CommandHandler("database", database_command))
    register_escrow_handlers(application)
    application.add_handler(CallbackQueryHandler(language_callback, pattern=r"^lang:"))
    application.add_handler(CallbackQueryHandler(admin_order_callback, pattern=r"^admin:"))
    application.add_handler(purchase_conversation)
    application.add_handler(CommandHandler("cancel", cancel_command))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_menu))

    if application.job_queue:
        application.job_queue.run_daily(
            reminder_job,
            time=datetime.strptime("10:00", "%H:%M").time(),
            name="subscription_reminders",
        )

    application.add_error_handler(error_handler)
    logger.info("Starting Telegram VPN sales bot. LIVE_PROVISIONING=%s", LIVE_PROVISIONING)
    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()

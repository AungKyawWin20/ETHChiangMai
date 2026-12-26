"""PhantomLink Free 5 GB VPN Portal & HTTPS Checkout Server (Starlette + Uvicorn).

Serves:
  - GET  /                   -> free_portal/index.html (5 GB · 7 days · 100 keys/month)
  - GET  /assets/{path}      -> free_portal/assets/*
  - GET  /checkout           -> checkout/index.html (1-click MetaMask Escrow Checkout)
  - GET  /api/health         -> health check
  - GET  /api/quota          -> live monthly quota + public contract metadata
  - GET  /api/challenge      -> signed stateless math human check
  - POST /api/claim-free-key -> mints a real 3x-ui 5 GB / 7-day / 1-device VPN key
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import logging
import os
import secrets
import sqlite3
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

load_dotenv()

logger = logging.getLogger("phantomlink-portal")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

BASE_DIR = Path(__file__).resolve().parent
FREE_PORTAL_DIR = BASE_DIR / "free_portal"
ASSETS_DIR = FREE_PORTAL_DIR / "assets"
CHECKOUT_HTML = BASE_DIR / "checkout" / "index.html"

DEFAULT_KLEROS_CASE_URL = "https://v2-testnet.kleros.builders/#/cases/278"
CHALLENGE_TTL_SECONDS = 600
PROCESS_SECRET = os.getenv("PORTAL_CHALLENGE_SECRET", "").strip() or secrets.token_hex(32)


def _cfg() -> dict[str, Any]:
    return {
        "brand": os.getenv("PORTAL_BRAND_NAME", "PhantomLink").strip() or "PhantomLink",
        "bot_username": os.getenv("TELEGRAM_BOT_USERNAME", "jarvis_01201_bot").strip().lstrip("@"),
        "limit": max(1, int(os.getenv("FREE_MONTHLY_LIMIT", "100").strip())),
        "data_gb": max(1, int(os.getenv("FREE_DATA_GB", "5").strip())),
        "validity_days": max(1, int(os.getenv("FREE_VALIDITY_DAYS", "7").strip())),
        "db_path": os.getenv("FREE_KEYS_DB_PATH", str(BASE_DIR / "free_keys.db")).strip(),
        "allow_repeat_ip": os.getenv("FREE_PORTAL_ALLOW_REPEAT_IP", "false").lower() == "true",
        "contract_address": os.getenv("ESCROW_CONTRACT_ADDRESS", "").strip(),
        "operator_address": os.getenv("OPERATOR_ADDRESS", "").strip(),
        "kleros_core": os.getenv(
            "KLEROS_CORE_ADDRESS", "0xE8442307d36e9bf6aB27F1A009F95CE8E11C3479"
        ).strip(),
        "kleros_case_url": os.getenv("KLEROS_DEMO_CASE_URL", DEFAULT_KLEROS_CASE_URL).strip(),
    }


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _current_month() -> str:
    return _now_utc().strftime("%Y-%m")


def _connect(db_path: str | None = None) -> sqlite3.Connection:
    path = db_path or _cfg()["db_path"]
    conn = sqlite3.connect(path, timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


def init_free_db(db_path: str | None = None) -> None:
    conn = _connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS free_keys (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                month TEXT NOT NULL,
                seq_in_month INTEGER NOT NULL,
                ip_hash TEXT NOT NULL,
                client_email TEXT NOT NULL,
                client_uuid TEXT NOT NULL,
                subscription_id TEXT NOT NULL,
                sub_url TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(month, seq_in_month)
            );
            CREATE INDEX IF NOT EXISTS idx_free_keys_month_ip
                ON free_keys(month, ip_hash);
            """
        )
    finally:
        conn.close()


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "").strip()
    if fwd:
        return fwd.split(",")[0].strip()
    real = request.headers.get("x-real-ip", "").strip()
    if real:
        return real
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _hash_ip(month: str, ip: str) -> str:
    raw = f"{month}:{PROCESS_SECRET}:{ip}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _sign_challenge(ts: int, a: int, b: int) -> str:
    msg = f"{ts}.{a}.{b}".encode("utf-8")
    return hmac.new(PROCESS_SECRET.encode("utf-8"), msg, hashlib.sha256).hexdigest()[:24]


def _verify_challenge(token: str, answer_raw: Any) -> tuple[bool, str]:
    try:
        parts = str(token).strip().split(".")
        if len(parts) != 4:
            return False, "Invalid human check token. Please refresh the question."
        ts = int(parts[0])
        a = int(parts[1])
        b = int(parts[2])
        sig = parts[3]
    except Exception:
        return False, "Invalid human check token. Please refresh the question."

    now_ts = int(time.time())
    if now_ts - ts > CHALLENGE_TTL_SECONDS or ts > now_ts + 30:
        return False, "Human check expired. Please solve the refreshed question."

    expected_sig = _sign_challenge(ts, a, b)
    if not hmac.compare_digest(sig, expected_sig):
        return False, "Invalid human check signature. Please refresh the question."

    try:
        ans = int(str(answer_raw).strip())
    except Exception:
        return False, "Please enter a numeric answer to the quick check."

    if ans != a + b:
        return False, "That answer didn't match. Try the quick math check again."

    return True, ""


def _qr_data_url(payload: str) -> str | None:
    try:
        import qrcode  # type: ignore

        img = qrcode.make(payload)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return f"data:image/png;base64,{b64}"
    except Exception as exc:
        logger.warning("QR generation skipped: %s", exc)
        return None


def _get_quota_counts(month: str, limit: int, db_path: str | None = None) -> tuple[int, int]:
    conn = _connect(db_path)
    try:
        row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM free_keys WHERE month = ?",
            (month,),
        ).fetchone()
        allocated = int(row["cnt"]) if row else 0
        return allocated, max(0, limit - allocated)
    finally:
        conn.close()


def _provision_free_3xui_client(
    month: str,
    seq: int,
    data_gb: int,
    validity_days: int,
    brand: str,
) -> tuple[str, str, str, str, str]:
    """Mint a real 3x-ui subscription (5 GB · 7 days · 1 device) using bot.XUI."""
    client_uuid = str(uuid.uuid4())
    subscription_id = uuid.uuid4().hex[:16]
    client_email = f"free_{month.replace('-', '')}_{seq:03d}_{subscription_id[:4]}"
    expires_at_dt = _now_utc() + timedelta(days=validity_days)
    expiry_ms = int(expires_at_dt.timestamp() * 1000)
    total_bytes = int(data_gb) * 1024**3

    import bot  # type: ignore  # Lazy import so module tests work without VPS .env

    if not getattr(bot, "LIVE_PROVISIONING", False):
        demo_url = f"https://example.invalid/sub/{subscription_id}"
        return client_uuid, client_email, subscription_id, demo_url, expires_at_dt.isoformat()

    sub_tmpl = getattr(bot, "SUBSCRIPTION_URL_TEMPLATE", "").strip()
    if not sub_tmpl:
        raise RuntimeError("SUBSCRIPTION_URL_TEMPLATE is missing from .env")

    client_data = {
        "id": client_uuid,
        "email": client_email,
        "enable": True,
        "limitIp": 0,
        "limitHwid": 1,
        "totalGB": total_bytes,
        "expiryTime": expiry_ms,
        "flow": "xtls-rprx-vision",
        "tgId": 0,
        "subId": subscription_id,
        "comment": f"{brand} Free Tier {month} #{seq}",
    }

    xui = bot.XUI()
    try:
        result = xui.add_client(client_data)
        if isinstance(result, dict) and result.get("success") is False:
            raise RuntimeError(str(result.get("msg", "3x-ui rejected client creation")))
    finally:
        xui.close()

    sub_url = sub_tmpl.format(sub_id=subscription_id)
    return client_uuid, client_email, subscription_id, sub_url, expires_at_dt.isoformat()


async def homepage(_: Request):
    return FileResponse(FREE_PORTAL_DIR / "index.html")


async def checkout_page(_: Request):
    return FileResponse(CHECKOUT_HTML)


async def api_health(_: Request):
    return JSONResponse({"ok": True})


async def api_quota(_: Request):
    cfg = _cfg()
    init_free_db(cfg["db_path"])
    month = _current_month()
    allocated, remaining = _get_quota_counts(month, cfg["limit"], cfg["db_path"])
    return JSONResponse(
        {
            "brand": cfg["brand"],
            "bot_username": cfg["bot_username"],
            "month": month,
            "allocated": allocated,
            "limit": cfg["limit"],
            "remaining": remaining,
            "data_gb": cfg["data_gb"],
            "validity_days": cfg["validity_days"],
            "contract_address": cfg["contract_address"],
            "operator_address": cfg["operator_address"],
            "kleros_core": cfg["kleros_core"],
            "kleros_case_url": cfg["kleros_case_url"],
        }
    )


async def api_challenge(_: Request):
    a = secrets.randbelow(8) + 2
    b = secrets.randbelow(8) + 2
    ts = int(time.time())
    sig = _sign_challenge(ts, a, b)
    return JSONResponse(
        {
            "token": f"{ts}.{a}.{b}.{sig}",
            "question": f"What is {a} + {b}?",
        }
    )


async def api_claim_free_key(request: Request):
    cfg = _cfg()
    init_free_db(cfg["db_path"])

    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "Invalid JSON body."}, status_code=400)

    valid, err = _verify_challenge(body.get("token", ""), body.get("answer", ""))
    if not valid:
        return JSONResponse({"ok": False, "error": err}, status_code=400)

    month = _current_month()
    ip_hash = _hash_ip(month, _client_ip(request))
    limit = cfg["limit"]
    db_path = cfg["db_path"]

    conn = _connect(db_path)
    reserved_seq = None
    existing_row = None
    try:
        conn.execute("BEGIN IMMEDIATE")
        if not cfg["allow_repeat_ip"]:
            existing_row = conn.execute(
                "SELECT * FROM free_keys WHERE month = ? AND ip_hash = ? ORDER BY id DESC LIMIT 1",
                (month, ip_hash),
            ).fetchone()
            if existing_row is not None:
                conn.execute("ROLLBACK")
                allocated, remaining = _get_quota_counts(month, limit, db_path)
                return JSONResponse(
                    {
                        "ok": True,
                        "already_claimed": True,
                        "key_number": int(existing_row["seq_in_month"]),
                        "month": month,
                        "allocated": allocated,
                        "limit": limit,
                        "remaining": remaining,
                        "sub_url": existing_row["sub_url"],
                        "qr_data_url": _qr_data_url(existing_row["sub_url"]),
                        "expires_at": existing_row["expires_at"],
                        "data_gb": cfg["data_gb"],
                        "validity_days": cfg["validity_days"],
                    }
                )

        row = conn.execute(
            "SELECT COUNT(*) AS cnt, COALESCE(MAX(seq_in_month), 0) AS max_seq FROM free_keys WHERE month = ?",
            (month,),
        ).fetchone()
        cnt = int(row["cnt"]) if row else 0
        if cnt >= limit:
            conn.execute("ROLLBACK")
            return JSONResponse(
                {
                    "ok": False,
                    "error": (
                        f"Monthly pool of {limit} free keys has been reached for {month}. "
                        f"Check back next month or get more data plans via Telegram (@{cfg['bot_username']})."
                    ),
                },
                status_code=429,
            )

        reserved_seq = int(row["max_seq"]) + 1
        now_iso = _now_utc().isoformat()
        conn.execute(
            """
            INSERT INTO free_keys (
                month, seq_in_month, ip_hash, client_email, client_uuid,
                subscription_id, sub_url, expires_at, created_at
            )
            VALUES (?, ?, ?, 'pending', 'pending', 'pending', 'pending', ?, ?)
            """,
            (month, reserved_seq, ip_hash, now_iso, now_iso),
        )
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        logger.exception("Failed reserving free key slot")
        return JSONResponse(
            {"ok": False, "error": "Could not reserve a free key slot. Please try again."},
            status_code=500,
        )
    finally:
        conn.close()

    try:
        client_uuid, client_email, subscription_id, sub_url, expires_at = (
            _provision_free_3xui_client(
                month=month,
                seq=reserved_seq,
                data_gb=cfg["data_gb"],
                validity_days=cfg["validity_days"],
                brand=cfg["brand"],
            )
        )
    except Exception as exc:
        # Release the reserved slot if 3x-ui provisioning failed.
        cleanup = _connect(db_path)
        try:
            cleanup.execute(
                "DELETE FROM free_keys WHERE month = ? AND seq_in_month = ?",
                (month, reserved_seq),
            )
        finally:
            cleanup.close()
        logger.exception("Failed provisioning free 3x-ui client")
        return JSONResponse(
            {"ok": False, "error": f"VPN provisioning failed: {exc}"},
            status_code=502,
        )

    upd = _connect(db_path)
    try:
        upd.execute(
            """
            UPDATE free_keys
            SET client_email = ?, client_uuid = ?, subscription_id = ?, sub_url = ?, expires_at = ?
            WHERE month = ? AND seq_in_month = ?
            """,
            (client_email, client_uuid, subscription_id, sub_url, expires_at, month, reserved_seq),
        )
    finally:
        upd.close()

    allocated, remaining = _get_quota_counts(month, limit, db_path)
    logger.info("Issued free key %s #%s (%s left)", month, reserved_seq, remaining)
    return JSONResponse(
        {
            "ok": True,
            "already_claimed": False,
            "key_number": reserved_seq,
            "month": month,
            "allocated": allocated,
            "limit": limit,
            "remaining": remaining,
            "sub_url": sub_url,
            "qr_data_url": _qr_data_url(sub_url),
            "expires_at": expires_at,
            "data_gb": cfg["data_gb"],
            "validity_days": cfg["validity_days"],
        }
    )


init_free_db()

routes = [
    Route("/", homepage, methods=["GET"]),
    Route("/checkout", checkout_page, methods=["GET"]),
    Route("/checkout/", checkout_page, methods=["GET"]),
    Route("/api/health", api_health, methods=["GET"]),
    Route("/api/quota", api_quota, methods=["GET"]),
    Route("/api/challenge", api_challenge, methods=["GET"]),
    Route("/api/claim-free-key", api_claim_free_key, methods=["POST"]),
    Mount("/assets", app=StaticFiles(directory=str(ASSETS_DIR)), name="assets"),
]

app = Starlette(debug=False, routes=routes)


if __name__ == "__main__":
    import uvicorn

    host = os.getenv("PORTAL_HOST", "127.0.0.1").strip()
    port = int(os.getenv("PORTAL_PORT", "8787").strip())
    uvicorn.run(app, host=host, port=port)

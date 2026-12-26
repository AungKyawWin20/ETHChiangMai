"""Arbitrum Sepolia event listener that auto-provisions 3x-ui VPN keys.

Run in a second tmux window alongside bot.py:
    python3 escrow_listener.py
"""

from __future__ import annotations

import io
import logging
import time
from datetime import datetime
from typing import Any

import httpx

from escrow_chain import fetch_order_created_logs, get_contract, get_web3
from escrow_config import (
    DEFAULT_KLEROS_CORE,
    get_kleros_core_address,
    get_plan_by_id,
    get_poll_interval,
    tx_url,
)
from escrow_store import (
    find_matching_pending_checkout,
    get_escrow_order,
    get_last_processed_block,
    init_escrow_db,
    mark_pending_checkout_claimed,
    set_last_processed_block,
    upsert_escrow_order,
)

logger = logging.getLogger(__name__)


def _generate_qr_png(payload: str) -> bytes | None:
    try:
        import qrcode  # type: ignore

        img = qrcode.make(payload)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()
    except Exception as exc:
        logger.warning("QR generation skipped: %s", exc)
        return None


def _tg_send_message(bot_token: str, chat_id: int, text: str) -> None:
    if not bot_token or not chat_id:
        return
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    try:
        resp = httpx.post(
            url,
            json={
                "chat_id": int(chat_id),
                "text": text,
                "disable_web_page_preview": True,
            },
            timeout=20.0,
        )
        if resp.status_code != 200:
            logger.warning("Telegram sendMessage failed (%s): %s", resp.status_code, resp.text)
    except Exception:
        logger.exception("Telegram sendMessage error for chat_id=%s", chat_id)


def _tg_send_photo(bot_token: str, chat_id: int, png_bytes: bytes, caption: str) -> None:
    if not bot_token or not chat_id or not png_bytes:
        return
    url = f"https://api.telegram.org/bot{bot_token}/sendPhoto"
    try:
        resp = httpx.post(
            url,
            data={"chat_id": str(int(chat_id)), "caption": caption[:1024]},
            files={"photo": ("vpn_qr.png", png_bytes, "image/png")},
            timeout=25.0,
        )
        if resp.status_code != 200:
            logger.warning("Telegram sendPhoto failed (%s): %s", resp.status_code, resp.text)
    except Exception:
        logger.exception("Telegram sendPhoto error for chat_id=%s", chat_id)


def _load_bot_module():
    """Import existing bot.py lazily so listener reuses live 3x-ui logic."""
    import bot  # type: ignore

    return bot


def provision_and_deliver_escrow_order(
    event_data: dict[str, Any],
    chat_id: int,
    bot_module: Any = None,
) -> dict[str, Any]:
    """Provision a VPN subscription via existing bot.py code and deliver it."""
    order_id = int(event_data["order_id"])
    plan_id = int(event_data["plan_id"])
    buyer = str(event_data["buyer"])
    amount_wei = str(event_data["amount_wei"])
    tx_hash = str(event_data["tx_hash"])

    existing = get_escrow_order(order_id)
    if existing and existing.get("status") in {"provisioned", "disputed", "released", "refunded"}:
        logger.info("Escrow order #%s already processed (%s); skipping.", order_id, existing["status"])
        return existing

    plan_meta = get_plan_by_id(plan_id)
    if not plan_meta:
        raise ValueError(f"Unknown on-chain planId={plan_id} for order #{order_id}")

    plan_key = plan_meta["plan_key"]
    bot = bot_module or _load_bot_module()
    bot.init_db()

    # Create a matching record in the existing bot SQLite DB and call its provisioner.
    bot_order_id = bot.create_order(int(chat_id), plan_key, None)
    bot_order = bot.get_order(bot_order_id)

    client_uuid, client_email, subscription_id, sub_url, expires_at, total_bytes = (
        bot.provision_client(bot_order)
    )

    if bot.LIVE_PROVISIONING and not sub_url:
        bot.update_order(
            bot_order_id,
            status="provisioned_missing_link",
            client_uuid=client_uuid,
            client_email=client_email,
            error_message="3x-ui client created from escrow event, but Happ link missing.",
        )
        upsert_escrow_order(
            order_id=order_id,
            chat_id=chat_id,
            bot_order_id=bot_order_id,
            plan_id=plan_id,
            plan_key=plan_key,
            buyer=buyer,
            amount_wei=amount_wei,
            tx_hash=tx_hash,
            client_email=client_email,
            status="provisioned_missing_link",
        )
        _tg_send_message(
            bot.BOT_TOKEN,
            chat_id,
            (
                f"Payment confirmed on Arbitrum Sepolia (Escrow Order #{order_id}).\n"
                f"Tx: {tx_url(tx_hash)}\n\n"
                "Your VPN client was created, but the subscription link needs admin attention. "
                f"You can also run /dispute {order_id} <reason> if needed."
            ),
        )
        if bot.ADMIN_ID:
            _tg_send_message(
                bot.BOT_TOKEN,
                bot.ADMIN_ID,
                (
                    f"⚠️ Escrow Order #{order_id} provisioned client {client_email}, "
                    f"but 3x-ui did not return a subscription URL.\nTx: {tx_url(tx_hash)}"
                ),
            )
        return get_escrow_order(order_id) or {}

    bot.add_subscription(
        bot_order,
        client_uuid,
        client_email,
        subscription_id,
        sub_url,
        expires_at,
        total_bytes,
    )
    bot.update_order(
        bot_order_id,
        status="approved",
        client_uuid=client_uuid,
        client_email=client_email,
        subscription_url=sub_url,
        error_message=None,
    )

    upsert_escrow_order(
        order_id=order_id,
        chat_id=chat_id,
        bot_order_id=bot_order_id,
        plan_id=plan_id,
        plan_key=plan_key,
        buyer=buyer,
        amount_wei=amount_wei,
        tx_hash=tx_hash,
        sub_url=sub_url or "",
        client_email=client_email,
        status="provisioned",
    )

    expires_str = datetime.fromisoformat(expires_at).strftime("%Y-%m-%d %H:%M UTC")
    explorer_link = tx_url(tx_hash)
    kleros_core = get_kleros_core_address() or DEFAULT_KLEROS_CORE

    if bot.LIVE_PROVISIONING:
        summary = (
            f"✅ Escrow payment confirmed — Order #{order_id}\n"
            f"Plan: {plan_meta['name']}\n"
            f"Expires: {expires_str}\n"
            f"Buyer: {buyer}\n"
            f"Tx: {explorer_link}\n"
            f"Protected by Kleros V2 ({kleros_core})\n\n"
            f"If your VPN key doesn't work, run:\n/dispute {order_id} <reason>\n\n"
            "The next message is your VPN key."
        )
        _tg_send_message(bot.BOT_TOKEN, chat_id, summary)
        _tg_send_message(bot.BOT_TOKEN, chat_id, sub_url)

        qr_bytes = _generate_qr_png(sub_url)
        if qr_bytes:
            _tg_send_photo(
                bot.BOT_TOKEN,
                chat_id,
                qr_bytes,
                f"Order #{order_id} — Scan/import into your VPN client",
            )

        lang = bot.get_language(chat_id)
        _tg_send_message(bot.BOT_TOKEN, chat_id, bot.installation_guide(lang))
    else:
        _tg_send_message(
            bot.BOT_TOKEN,
            chat_id,
            (
                f"✅ Escrow Order #{order_id} confirmed (DRY-RUN mode)\n"
                f"Plan: {plan_meta['name']}\n"
                f"Tx: {explorer_link}\n"
                f"Dispute test: /dispute {order_id} node unreachable"
            ),
        )

    if bot.ADMIN_ID:
        _tg_send_message(
            bot.BOT_TOKEN,
            bot.ADMIN_ID,
            (
                f"🟢 Auto-provisioned Escrow Order #{order_id}\n"
                f"User chat_id: {chat_id}\n"
                f"Plan: {plan_meta['name']} (planId={plan_id})\n"
                f"Buyer: {buyer}\n"
                f"Tx: {explorer_link}\n"
                f"Admin settle: /resolve {order_id} release or /resolve {order_id} refund"
            ),
        )

    logger.info("Provisioned Escrow Order #%s for chat_id=%s (%s)", order_id, chat_id, plan_key)
    return get_escrow_order(order_id) or {}


def handle_order_created_event(event_data: dict[str, Any]) -> None:
    order_id = int(event_data["order_id"])
    plan_id = int(event_data["plan_id"])
    buyer = str(event_data["buyer"])
    amount_wei = str(event_data["amount_wei"])
    tx_hash = str(event_data["tx_hash"])
    chat_id = int(event_data.get("telegram_chat_id", 0))

    existing = get_escrow_order(order_id)
    if existing and existing.get("status") in {"provisioned", "disputed", "released", "refunded"}:
        return

    plan_meta = get_plan_by_id(plan_id)
    if not plan_meta:
        logger.error("Ignoring OrderCreated #%s with unknown planId=%s", order_id, plan_id)
        return

    pending_match = None
    if not chat_id:
        pending_match = find_matching_pending_checkout(plan_id)
        if pending_match:
            chat_id = int(pending_match["chat_id"])

    if not chat_id:
        logger.warning(
            "OrderCreated #%s has no telegramChatId and no pending checkout; saving as pending_match.",
            order_id,
        )
        upsert_escrow_order(
            order_id=order_id,
            chat_id=None,
            plan_id=plan_id,
            plan_key=plan_meta["plan_key"],
            buyer=buyer,
            amount_wei=amount_wei,
            tx_hash=tx_hash,
            status="pending_match",
        )
        return

    if pending_match:
        mark_pending_checkout_claimed(int(pending_match["id"]), order_id)

    provision_and_deliver_escrow_order(event_data, chat_id)


def run_listener() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    init_escrow_db()
    poll_interval = get_poll_interval()

    w3 = get_web3()
    contract = get_contract(w3)

    last_block = get_last_processed_block()
    if last_block is None:
        latest = w3.eth.block_number
        last_block = max(0, latest - 50)
        set_last_processed_block(last_block)
        logger.info("Initialized last_processed_block=%s (latest=%s)", last_block, latest)

    logger.info(
        "Escrow listener started. contract=%s poll=%ss from_block=%s",
        contract.address,
        poll_interval,
        last_block,
    )

    while True:
        try:
            latest = w3.eth.block_number
            if latest > last_block:
                events = fetch_order_created_logs(w3, contract, last_block + 1, latest)
                for ev in events:
                    logger.info(
                        "Detected OrderCreated: order_id=%s plan_id=%s buyer=%s tx=%s",
                        ev["order_id"],
                        ev["plan_id"],
                        ev["buyer"],
                        ev["tx_hash"],
                    )
                    try:
                        handle_order_created_event(ev)
                    except Exception:
                        logger.exception("Failed handling OrderCreated #%s", ev["order_id"])
                last_block = latest
                set_last_processed_block(last_block)
        except Exception as exc:
            logger.warning("Listener poll error (%s); reconnecting RPC...", exc)
            try:
                w3 = get_web3()
                contract = get_contract(w3)
            except Exception as reconnect_exc:
                logger.error("RPC reconnect failed: %s", reconnect_exc)

        time.sleep(poll_interval)


if __name__ == "__main__":
    run_listener()

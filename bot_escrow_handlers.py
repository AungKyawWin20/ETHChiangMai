"""Telegram bot handlers for Arbitrum Sepolia escrow checkout, Kleros V2 disputes, and settlement."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from typing import Any
from urllib.parse import quote

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import CommandHandler, ContextTypes

from escrow_chain import (
    get_order_onchain,
    parse_order_created_from_tx,
    send_claim_after_timeout,
    send_operator_refund,
    send_raise_dispute,
)
from escrow_config import (
    ARBITRUM_SEPOLIA_CHAIN_ID,
    build_checkout_url,
    get_escrow_contract_address,
    get_kleros_core_address,
    get_operator_address,
    get_plan_by_id,
    get_plan_by_key,
    kleros_case_url,
    tx_url,
)
from escrow_listener import provision_and_deliver_escrow_order
from escrow_store import (
    get_escrow_order,
    get_orders_for_chat,
    init_escrow_db,
    record_pending_checkout,
    update_escrow_order,
    upsert_escrow_order,
)

logger = logging.getLogger(__name__)


def _get_admin_id() -> int:
    raw = os.getenv("ADMIN_ID", "").strip()
    try:
        return int(raw) if raw else 0
    except ValueError:
        return 0


def _sanitize_kleros_text(text: str) -> str:
    # Kleros Court renders text via mustache; double braces can blank a case.
    return str(text).replace("{{", "(").replace("}}", ")")


def build_escrow_checkout_response(
    bot_order_id: int | None,
    user_id: int,
    plan_key: str,
    lang: str = "en",
) -> tuple[str, InlineKeyboardMarkup | None]:
    """Record a pending checkout and return Telegram message + optional button."""
    init_escrow_db()
    plan = get_plan_by_key(plan_key)
    if not plan:
        return (
            "This plan is not yet mapped to an on-chain escrow planId.",
            None,
        )

    plan_id = plan["plan_id"]
    record_pending_checkout(
        chat_id=user_id,
        plan_id=plan_id,
        plan_key=plan_key,
        bot_order_id=bot_order_id,
    )

    contract = get_escrow_contract_address() or "<NOT_SET_IN_ENV>"
    operator = get_operator_address() or "<NOT_SET_IN_ENV>"
    kleros_core = get_kleros_core_address()
    checkout_url = build_checkout_url(plan_id, user_id)

    if lang == "my":
        header = (
            f"🔐 Censorship-Resistant VPN Escrow (Arbitrum Sepolia)\n"
            f"Plan: {plan['name']} (planId: {plan_id})\n"
            f"Price: {plan['mmk']:,} MMK ≈ {plan['eth']} test ETH\n\n"
            "Screenshot ပို့စရာမလိုဘဲ smart contract escrow ဖြင့် ငွေပေးချေနိုင်ပါသည်။ "
            "ငွေပေးချေပြီး စက္ကန့်ပိုင်းအတွင်း VPN key အလိုအလျောက် ပို့ပေးပါမည်။ "
            "၂၄ နာရီအတွင်း ပြဿနာရှိပါက Kleros V2 တရားရုံးသို့ တိုက်ရိုက် အငြင်းပွားမှု တင်နိုင်ပါသည်။"
        )
    else:
        header = (
            f"🔐 Censorship-Resistant VPN Escrow (Arbitrum Sepolia)\n"
            f"Plan: {plan['name']} (planId: {plan_id})\n"
            f"Price: {plan['mmk']:,} MMK ≈ {plan['eth']} test ETH\n\n"
            "No bank screenshots or waiting hours. Your payment locks in escrow for 24 hours "
            "and your VPN key is auto-provisioned on confirmation. If the key fails, "
            "disputes escalate straight to Kleros V2 on-chain arbitration."
        )

    text = (
        f"{header}\n\n"
        f"1-Click MetaMask Checkout:\n{checkout_url}\n\n"
        f"Manual / Remix Details:\n"
        f"• Network: Arbitrum Sepolia (Chain ID: {ARBITRUM_SEPOLIA_CHAIN_ID})\n"
        f"• Contract: {contract}\n"
        f"• Operator: {operator}\n"
        f"• Function: createOrderForTelegram(operator, {plan_id}, {user_id})\n"
        f"• Value: {plan['eth']} ETH\n"
        f"• Kleros V2 Core: {kleros_core}\n\n"
        "If auto-matching doesn't trigger within ~15 seconds, link your payment manually:\n"
        "• /claim <order_id>\n"
        "• /link <tx_hash>"
    )

    reply_markup = None
    # Telegram rejects InlineKeyboardButton URLs pointing to localhost / non-HTTPS.
    if checkout_url.startswith("https://"):
        reply_markup = InlineKeyboardMarkup(
            [[InlineKeyboardButton("Pay with MetaMask (Escrow)", url=checkout_url)]]
        )

    return text, reply_markup


def _collect_watchdog_evidence(client_email: str | None = None) -> dict[str, Any]:
    """Automated watchdog collecting objective 3x-ui health & traffic evidence (no secrets/IPs)."""
    result: dict[str, Any] = {
        "panel_status": "unknown",
        "client_enabled": "unknown",
        "used_traffic_bytes": "unknown",
        "used_traffic_mb": "unknown",
    }
    try:
        import bot  # type: ignore

        if not getattr(bot, "LIVE_PROVISIONING", False):
            result["panel_status"] = "dry_run_mode"
            return result

        xui = bot.XUI()
        try:
            resp = xui.client.get("panel/api/inbounds/list")
            if resp.status_code == 200:
                result["panel_status"] = "reachable"
            else:
                result["panel_status"] = f"http_{resp.status_code}"

            if client_email:
                try:
                    data = xui.request_json(
                        "GET",
                        f"panel/api/clients/get/{quote(str(client_email), safe='')}",
                    )
                    obj = data.get("obj", data.get("data", data))
                    if isinstance(obj, dict):
                        client = obj.get("client", obj)
                        if isinstance(client, dict) and "enable" in client:
                            result["client_enabled"] = str(bool(client["enable"])).lower()
                        used = obj.get("usedTraffic")
                        if used is None and isinstance(client, dict):
                            used = client.get("usedTraffic")
                        if isinstance(used, (int, float)):
                            result["used_traffic_bytes"] = int(used)
                            result["used_traffic_mb"] = round(used / (1024 * 1024), 2)
                except Exception as client_exc:
                    short_err = str(client_exc).replace("\n", " ")[:80]
                    result["client_enabled"] = f"lookup_error:{short_err}"
        finally:
            xui.close()
    except Exception as exc:
        short = str(exc).replace("\n", " ")[:80]
        result["panel_status"] = f"unreachable:{short}"

    return result


async def _claim_event_for_user(
    update: Update,
    order_id: int,
    event_data: dict[str, Any] | None = None,
) -> None:
    init_escrow_db()
    user_id = update.effective_user.id
    admin_id = _get_admin_id()

    existing = get_escrow_order(order_id)
    if existing and existing.get("status") in {"provisioned", "disputed", "released", "refunded"}:
        owner_id = existing.get("chat_id")
        if owner_id and int(owner_id) != user_id and user_id != admin_id:
            await update.message.reply_text(
                f"Order #{order_id} is already claimed by another user."
            )
            return
        await update.message.reply_text(
            f"Order #{order_id} is already {existing['status']}.\n"
            f"Tx: {tx_url(existing['tx_hash'])}"
        )
        return

    if event_data is None:
        if existing:
            event_data = {
                "order_id": existing["order_id"],
                "plan_id": existing["plan_id"],
                "buyer": existing["buyer"],
                "amount_wei": existing["amount_wei"],
                "tx_hash": existing["tx_hash"],
                "telegram_chat_id": user_id,
            }
        else:
            onchain = await asyncio.to_thread(get_order_onchain, order_id)
            if onchain["order_id"] == 0 or onchain["status"] == "none":
                await update.message.reply_text(f"Escrow order #{order_id} was not found on-chain.")
                return
            event_data = {
                "order_id": onchain["order_id"],
                "plan_id": onchain["plan_id"],
                "buyer": onchain["buyer"],
                "amount_wei": onchain["amount_wei"],
                "tx_hash": "",
                "telegram_chat_id": user_id,
            }

    await update.message.reply_text(
        f"Linking escrow order #{order_id} and provisioning your VPN key..."
    )
    try:
        await asyncio.to_thread(provision_and_deliver_escrow_order, event_data, user_id)
    except Exception as exc:
        logger.exception("Claim failed for order #%s", order_id)
        await update.message.reply_text(f"Could not provision order #{order_id}: {exc}")


async def claim_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.args:
        await update.message.reply_text("Usage: /claim <order_id>")
        return
    try:
        order_id = int(context.args[0].lstrip("#"))
    except ValueError:
        await update.message.reply_text("Please provide a numeric order ID. Example: /claim 1")
        return
    await _claim_event_for_user(update, order_id)


async def link_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.args:
        await update.message.reply_text("Usage: /link <tx_hash>")
        return
    tx_hash = context.args[0].strip()
    if not tx_hash.startswith("0x") or len(tx_hash) < 60:
        await update.message.reply_text("Please provide a valid Arbitrum Sepolia transaction hash.")
        return

    try:
        event_data = await asyncio.to_thread(parse_order_created_from_tx, tx_hash)
    except Exception as exc:
        await update.message.reply_text(f"Could not read transaction {tx_hash}: {exc}")
        return

    if not event_data:
        await update.message.reply_text(
            "No OrderCreated event from ProxyEscrow was found in that transaction."
        )
        return

    await _claim_event_for_user(update, int(event_data["order_id"]), event_data=event_data)


async def dispute_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    init_escrow_db()
    if len(context.args) < 2:
        await update.message.reply_text("Usage: /dispute <order_id> <reason>")
        return

    try:
        order_id = int(context.args[0].lstrip("#"))
    except ValueError:
        await update.message.reply_text("Invalid order ID. Example: /dispute 1 key not connecting")
        return

    reason = _sanitize_kleros_text(" ".join(context.args[1:]).strip())
    user_id = update.effective_user.id
    admin_id = _get_admin_id()

    local_order = get_escrow_order(order_id)
    client_email = local_order.get("client_email") if local_order else None

    if local_order and local_order.get("chat_id"):
        if int(local_order["chat_id"]) != user_id and user_id != admin_id:
            await update.message.reply_text("You can only dispute your own escrow orders.")
            return
    else:
        try:
            onchain = await asyncio.to_thread(get_order_onchain, order_id)
        except Exception as exc:
            await update.message.reply_text(f"Could not fetch order #{order_id}: {exc}")
            return
        if onchain["order_id"] == 0 or onchain["status"] == "none":
            await update.message.reply_text(f"Escrow order #{order_id} was not found.")
            return
        if (
            onchain["telegram_chat_id"]
            and int(onchain["telegram_chat_id"]) != user_id
            and user_id != admin_id
        ):
            await update.message.reply_text("You can only dispute your own escrow orders.")
            return

    watchdog = await asyncio.to_thread(_collect_watchdog_evidence, client_email)
    kleros_core = get_kleros_core_address()

    evidence_summary = _sanitize_kleros_text(
        f"reason={reason} | panel={watchdog['panel_status']} | "
        f"client_enabled={watchdog['client_enabled']} | "
        f"used_mb={watchdog['used_traffic_mb']}"
    )
    evidence_json = json.dumps(
        {
            "name": f"Automated Watchdog & Buyer Dispute Report (Order #{order_id})",
            "description": _sanitize_kleros_text(
                f"Buyer complaint: {reason}\n"
                f"Automated 3x-ui server watchdog snapshot (no private IPs or credentials):\n"
                f"- Panel status: {watchdog['panel_status']}\n"
                f"- Subscription enabled: {watchdog['client_enabled']}\n"
                f"- Used traffic (bytes): {watchdog['used_traffic_bytes']}\n"
                f"- Used traffic (MB): {watchdog['used_traffic_mb']}\n"
                f"Note: Evaluate whether the buyer received working censorship-resistant VPN access."
            ),
        },
        ensure_ascii=True,
    )

    await update.message.reply_text(
        f"Opening a real Kleros V2 dispute for Order #{order_id} on Arbitrum Sepolia "
        f"and submitting watchdog evidence..."
    )

    try:
        tx_res = await asyncio.to_thread(
            send_raise_dispute,
            order_id,
            evidence_summary,
            evidence_json,
        )
    except Exception as exc:
        logger.exception("raiseDispute failed for order #%s", order_id)
        await update.message.reply_text(f"Failed to open Kleros V2 dispute on-chain: {exc}")
        return

    dispute_tx = tx_res["tx_hash"]
    kleros_dispute_id = int(tx_res.get("kleros_dispute_id", 0))
    case_link = kleros_case_url(kleros_dispute_id) if kleros_dispute_id else "pending"

    if local_order:
        update_escrow_order(
            order_id,
            status="disputed",
            dispute_reason=reason,
            dispute_tx_hash=dispute_tx,
            kleros_dispute_id=kleros_dispute_id or None,
        )
    else:
        onchain = await asyncio.to_thread(get_order_onchain, order_id)
        plan = get_plan_by_id(onchain["plan_id"])
        upsert_escrow_order(
            order_id=order_id,
            chat_id=user_id,
            plan_id=onchain["plan_id"],
            plan_key=plan["plan_key"] if plan else f"plan_{onchain['plan_id']}",
            buyer=onchain["buyer"],
            amount_wei=onchain["amount_wei"],
            tx_hash="",
            status="disputed",
            dispute_reason=reason,
            dispute_tx_hash=dispute_tx,
            kleros_dispute_id=kleros_dispute_id or None,
        )

    await update.message.reply_text(
        f"⚖️ Live Kleros V2 Dispute Opened — Order #{order_id}\n"
        f"Kleros Case ID: #{kleros_dispute_id}\n"
        f"Court Case URL: {case_link}\n"
        f"Status: Disputed -> Locked awaiting KlerosCore ruling\n\n"
        f"Reason: {reason}\n"
        f"Watchdog Evidence: panel={watchdog['panel_status']}, "
        f"enabled={watchdog['client_enabled']}, used={watchdog['used_traffic_mb']} MB\n"
        f"Kleros V2 Core: {kleros_core}\n"
        f"Tx: {tx_url(dispute_tx)}",
        disable_web_page_preview=True,
    )

    if admin_id:
        await context.bot.send_message(
            chat_id=admin_id,
            text=(
                f"🚨 Live Kleros V2 Dispute — Escrow Order #{order_id}\n"
                f"Case ID: #{kleros_dispute_id}\n"
                f"Court Case URL: {case_link}\n"
                f"User: {user_id}\n"
                f"Reason: {reason}\n"
                f"Watchdog Evidence: panel={watchdog['panel_status']}, "
                f"enabled={watchdog['client_enabled']}, used={watchdog['used_traffic_mb']} MB\n"
                f"Tx: {tx_url(dispute_tx)}\n\n"
                f"Funds are now locked under Kleros V2 arbitration. "
                f"Only KlerosCore.rule() can release them to you, or you can voluntarily refund:\n"
                f"• /resolve {order_id} refund"
            ),
            disable_web_page_preview=True,
        )


async def resolve_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    init_escrow_db()
    admin_id = _get_admin_id()
    if not admin_id or update.effective_user.id != admin_id:
        await update.message.reply_text("Unauthorized: only the operator/admin can run /resolve.")
        return

    if len(context.args) != 2 or context.args[1].lower() not in {"refund", "release"}:
        await update.message.reply_text("Usage: /resolve <order_id> <refund|release>")
        return

    try:
        order_id = int(context.args[0].lstrip("#"))
    except ValueError:
        await update.message.reply_text("Invalid order ID. Example: /resolve 1 refund")
        return

    action = context.args[1].lower()
    local_order = get_escrow_order(order_id)

    if action == "refund":
        await update.message.reply_text(
            f"Sending voluntary operatorRefund({order_id}) on Arbitrum Sepolia..."
        )
        try:
            tx_res = await asyncio.to_thread(send_operator_refund, order_id)
        except Exception as exc:
            logger.exception("operatorRefund failed for order #%s", order_id)
            await update.message.reply_text(f"Refund failed: {exc}")
            return

        resolve_tx = tx_res["tx_hash"]
        if local_order:
            update_escrow_order(order_id, status="refunded", resolve_tx_hash=resolve_tx)

        await update.message.reply_text(
            f"✅ Order #{order_id} refunded voluntarily to buyer.\n"
            f"Tx: {tx_url(resolve_tx)}"
        )

        buyer_chat_id = local_order.get("chat_id") if local_order else None
        if buyer_chat_id:
            try:
                await context.bot.send_message(
                    chat_id=int(buyer_chat_id),
                    text=(
                        f"💸 Escrow Order #{order_id} has been refunded by the operator.\n"
                        f"Your escrowed test ETH has been returned to your wallet.\n"
                        f"Tx: {tx_url(resolve_tx)}"
                    ),
                    disable_web_page_preview=True,
                )
            except Exception:
                logger.exception("Could not notify buyer chat_id=%s", buyer_chat_id)
        return

    # action == "release": check on-chain status so we enforce real Kleros V2 rules
    try:
        onchain = await asyncio.to_thread(get_order_onchain, order_id)
    except Exception as exc:
        await update.message.reply_text(f"Could not read order #{order_id} on-chain: {exc}")
        return

    if onchain["status"] == "disputed":
        dispute_id = int(onchain.get("kleros_dispute_id", 0))
        case_line = f"\nCourt Case URL: {kleros_case_url(dispute_id)}" if dispute_id else ""
        await update.message.reply_text(
            f"🔒 Order #{order_id} is DISPUTED and locked under Kleros V2 arbitration.\n"
            f"The operator cannot unilaterally release disputed funds—only KlerosCore.rule() "
            f"can settle this case.{case_line}\n"
            f"You may still voluntarily refund the buyer with /resolve {order_id} refund."
        )
        return

    if onchain["status"] != "funded":
        await update.message.reply_text(
            f"Order #{order_id} is already in status: {onchain['status'].upper()}."
        )
        return

    now_ts = int(time.time())
    deadline = int(onchain.get("dispute_deadline", 0))
    if now_ts < deadline:
        mins_left = max(1, (deadline - now_ts + 59) // 60)
        await update.message.reply_text(
            f"⏳ Order #{order_id} is still inside the 24-hour buyer challenge window "
            f"(~{mins_left} minutes remaining).\n"
            f"To release early with $0 Kleros fees, ask the buyer to click "
            f"'Confirm VPN Works' on the checkout page (buyerConfirm({order_id}))."
        )
        return

    await update.message.reply_text(
        f"Sending claimAfterTimeout({order_id}) on Arbitrum Sepolia..."
    )
    try:
        tx_res = await asyncio.to_thread(send_claim_after_timeout, order_id)
    except Exception as exc:
        logger.exception("claimAfterTimeout failed for order #%s", order_id)
        await update.message.reply_text(f"Release failed: {exc}")
        return

    resolve_tx = tx_res["tx_hash"]
    if local_order:
        update_escrow_order(order_id, status="released", resolve_tx_hash=resolve_tx)

    await update.message.reply_text(
        f"✅ Order #{order_id} released after 24h challenge window expired!\n"
        f"Tx: {tx_url(resolve_tx)}"
    )


async def myorders_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    init_escrow_db()
    orders = get_orders_for_chat(update.effective_user.id)
    if not orders:
        await update.message.reply_text("You have no on-chain escrow orders yet.")
        return

    lines = ["Your Escrow Orders:"]
    for order in orders[:10]:
        plan = get_plan_by_id(order["plan_id"])
        plan_name = plan["name"] if plan else order["plan_key"]
        link = tx_url(order["tx_hash"]) if order.get("tx_hash") else "(on-chain)"
        entry = f"• #{order['order_id']} — {plan_name} — {order['status'].upper()}\n  Tx: {link}"
        if order.get("kleros_dispute_id"):
            entry += f"\n  Kleros Case #{order['kleros_dispute_id']}: {kleros_case_url(order['kleros_dispute_id'])}"
        lines.append(entry)
    await update.message.reply_text("\n".join(lines), disable_web_page_preview=True)


def register_escrow_handlers(application) -> None:
    """Attach escrow commands to the existing python-telegram-bot Application."""
    init_escrow_db()
    application.add_handler(CommandHandler("claim", claim_command))
    application.add_handler(CommandHandler("link", link_command))
    application.add_handler(CommandHandler("dispute", dispute_command))
    application.add_handler(CommandHandler("resolve", resolve_command))
    application.add_handler(CommandHandler("myorders", myorders_command))

"""Web3 helpers for interacting with ProxyEscrow on Arbitrum Sepolia."""

from __future__ import annotations

import json
import logging
from typing import Any

from escrow_config import (
    ABI_PATH,
    ARBITRUM_SEPOLIA_CHAIN_ID,
    BACKUP_RPC_URL,
    ORDER_STATUS_LABELS,
    get_escrow_contract_address,
    get_operator_private_key,
    get_rpc_url,
)

logger = logging.getLogger(__name__)


def _import_web3():
    try:
        from eth_account import Account
        from web3 import Web3
    except ImportError as exc:
        raise RuntimeError(
            "web3 is not installed. Run: pip install -r requirements-escrow.txt"
        ) from exc
    return Web3, Account


def _load_abi() -> list[dict[str, Any]]:
    if not ABI_PATH.exists():
        raise FileNotFoundError(f"ABI file not found: {ABI_PATH}")
    with ABI_PATH.open("r", encoding="utf-8") as f:
        return json.load(f)


def _normalize_hex(val: Any) -> str:
    if isinstance(val, (bytes, bytearray)):
        h = val.hex()
    elif hasattr(val, "hex"):
        h = val.hex()
    else:
        h = str(val)
    return h if h.startswith("0x") else f"0x{h}"


def _raw_tx_bytes(signed_tx: Any) -> bytes:
    raw = getattr(signed_tx, "raw_transaction", None)
    if raw is None:
        raw = getattr(signed_tx, "rawTransaction")
    return raw


def get_web3():
    Web3, _ = _import_web3()
    primary = get_rpc_url()
    for url in (primary, BACKUP_RPC_URL):
        w3 = Web3(Web3.HTTPProvider(url, request_kwargs={"timeout": 20}))
        try:
            if w3.is_connected():
                return w3
        except Exception as exc:
            logger.warning("RPC %s unavailable: %s", url, exc)
    raise RuntimeError(
        f"Unable to connect to Arbitrum Sepolia RPCs ({primary}, {BACKUP_RPC_URL})."
    )


def get_contract(w3=None):
    Web3, _ = _import_web3()
    if w3 is None:
        w3 = get_web3()
    addr = get_escrow_contract_address()
    if not addr:
        raise RuntimeError("ESCROW_CONTRACT_ADDRESS is not set in .env")
    abi = _load_abi()
    return w3.eth.contract(address=Web3.to_checksum_address(addr), abi=abi)


def _decode_order_created_log(contract, log_entry: dict[str, Any]) -> dict[str, Any]:
    event = contract.events.OrderCreated().process_log(log_entry)
    args = event["args"]
    return {
        "order_id": int(args["orderId"]),
        "buyer": str(args["buyer"]),
        "amount_wei": str(int(args["amount"])),
        "plan_id": int(args["planId"]),
        "telegram_chat_id": int(args.get("telegramChatId", 0)),
        "tx_hash": _normalize_hex(log_entry["transactionHash"]),
        "block_number": int(log_entry["blockNumber"]),
    }


def fetch_order_created_logs(
    w3,
    contract,
    from_block: int,
    to_block: int,
    chunk_size: int = 2000,
) -> list[dict[str, Any]]:
    if from_block > to_block:
        return []

    Web3, _ = _import_web3()
    topic0 = _normalize_hex(
        Web3.keccak(text="OrderCreated(uint256,address,uint256,uint8,uint256)")
    )
    results: list[dict[str, Any]] = []
    start = int(from_block)
    end = int(to_block)

    while start <= end:
        stop = min(start + chunk_size - 1, end)
        logs = w3.eth.get_logs(
            {
                "fromBlock": start,
                "toBlock": stop,
                "address": contract.address,
                "topics": [topic0],
            }
        )
        for entry in logs:
            results.append(_decode_order_created_log(contract, entry))
        start = stop + 1

    results.sort(key=lambda item: (item["block_number"], item["order_id"]))
    return results


def parse_order_created_from_tx(tx_hash: str) -> dict[str, Any] | None:
    w3 = get_web3()
    contract = get_contract(w3)
    receipt = w3.eth.get_transaction_receipt(_normalize_hex(tx_hash.strip()))
    target_addr = contract.address.lower()

    for log_entry in receipt.get("logs", []):
        if str(log_entry.get("address", "")).lower() != target_addr:
            continue
        try:
            return _decode_order_created_log(contract, log_entry)
        except Exception:
            continue
    return None


def get_order_onchain(order_id: int) -> dict[str, Any]:
    w3 = get_web3()
    contract = get_contract(w3)
    raw = contract.functions.getOrder(int(order_id)).call()
    # raw tuple: (id, buyer, operator, amount, planId, telegramChatId,
    #             status, evidenceURI, createdAt, disputeDeadline,
    #             klerosDisputeId, klerosRuling)
    status_code = int(raw[6])
    return {
        "order_id": int(raw[0]),
        "buyer": str(raw[1]),
        "operator": str(raw[2]),
        "amount_wei": str(int(raw[3])),
        "plan_id": int(raw[4]),
        "telegram_chat_id": int(raw[5]),
        "status_code": status_code,
        "status": ORDER_STATUS_LABELS.get(status_code, "unknown"),
        "evidence_uri": str(raw[7]),
        "created_at": int(raw[8]),
        "dispute_deadline": int(raw[9]),
        "kleros_dispute_id": int(raw[10]),
        "kleros_ruling": int(raw[11]),
    }


def get_arbitration_cost() -> int:
    w3 = get_web3()
    contract = get_contract(w3)
    return int(contract.functions.arbitrationCost().call())


def _send_operator_tx(
    fn_call,
    value_wei: int = 0,
    gas_fallback: int = 450_000,
) -> dict[str, Any]:
    Web3, Account = _import_web3()
    pk = get_operator_private_key()
    if not pk:
        raise RuntimeError("OPERATOR_PRIVATE_KEY is not set in .env")

    w3 = get_web3()
    account = Account.from_key(pk)
    nonce = w3.eth.get_transaction_count(account.address, "pending")

    tx_params: dict[str, Any] = {
        "from": account.address,
        "nonce": nonce,
        "chainId": ARBITRUM_SEPOLIA_CHAIN_ID,
    }
    if value_wei > 0:
        tx_params["value"] = int(value_wei)

    est_tx: dict[str, Any] = {"from": account.address}
    if value_wei > 0:
        est_tx["value"] = int(value_wei)

    try:
        estimated = fn_call.estimate_gas(est_tx)
        tx_params["gas"] = int(estimated * 1.25)
    except Exception as exc:
        logger.warning("Gas estimation failed (%s), using fallback %s", exc, gas_fallback)
        tx_params["gas"] = gas_fallback

    try:
        latest_block = w3.eth.get_block("latest")
        base_fee = latest_block.get("baseFeePerGas")
        if base_fee is not None:
            priority_fee = Web3.to_wei(0.01, "gwei")
            tx_params["maxPriorityFeePerGas"] = priority_fee
            tx_params["maxFeePerGas"] = int(base_fee * 2) + priority_fee
        else:
            tx_params["gasPrice"] = w3.eth.gas_price
    except Exception:
        tx_params["gasPrice"] = w3.eth.gas_price

    tx = fn_call.build_transaction(tx_params)
    signed = w3.eth.account.sign_transaction(tx, private_key=pk)
    tx_hash = w3.eth.send_raw_transaction(_raw_tx_bytes(signed))
    receipt = w3.eth.wait_for_transaction_receipt(tx_hash, timeout=90)

    return {
        "tx_hash": _normalize_hex(receipt["transactionHash"]),
        "status": int(receipt["status"]),
        "block_number": int(receipt["blockNumber"]),
        "receipt": receipt,
    }


def send_raise_dispute(
    order_id: int,
    evidence_summary: str,
    evidence_json: str,
) -> dict[str, Any]:
    w3 = get_web3()
    contract = get_contract(w3)
    cost = int(contract.functions.arbitrationCost().call())
    fn_call = contract.functions.raiseDispute(
        int(order_id),
        evidence_summary,
        evidence_json,
    )
    result = _send_operator_tx(fn_call, value_wei=cost, gas_fallback=600_000)
    if result["status"] != 1:
        raise RuntimeError(f"raiseDispute transaction reverted: {result['tx_hash']}")

    kleros_dispute_id = 0
    receipt = result.pop("receipt", None)
    if receipt is not None:
        target_addr = contract.address.lower()
        for log_entry in receipt.get("logs", []):
            if str(log_entry.get("address", "")).lower() != target_addr:
                continue
            try:
                ev = contract.events.DisputeRaised().process_log(log_entry)
                kleros_dispute_id = int(ev["args"]["klerosDisputeId"])
                break
            except Exception:
                continue

    if not kleros_dispute_id:
        onchain = get_order_onchain(order_id)
        kleros_dispute_id = int(onchain.get("kleros_dispute_id", 0))

    result["kleros_dispute_id"] = kleros_dispute_id
    result["arbitration_cost_wei"] = cost
    return result


def send_operator_refund(order_id: int) -> dict[str, Any]:
    w3 = get_web3()
    contract = get_contract(w3)
    fn_call = contract.functions.operatorRefund(int(order_id))
    result = _send_operator_tx(fn_call, gas_fallback=250_000)
    result.pop("receipt", None)
    if result["status"] != 1:
        raise RuntimeError(f"operatorRefund transaction reverted: {result['tx_hash']}")
    return result


def send_claim_after_timeout(order_id: int) -> dict[str, Any]:
    w3 = get_web3()
    contract = get_contract(w3)
    fn_call = contract.functions.claimAfterTimeout(int(order_id))
    result = _send_operator_tx(fn_call, gas_fallback=250_000)
    result.pop("receipt", None)
    if result["status"] != 1:
        raise RuntimeError(f"claimAfterTimeout transaction reverted: {result['tx_hash']}")
    return result

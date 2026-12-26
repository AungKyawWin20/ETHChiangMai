"""Configuration for Arbitrum Sepolia PayFi Escrow + Kleros V2 integration."""

from __future__ import annotations

import os
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlencode

from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
ABI_PATH = BASE_DIR / "abi" / "ProxyEscrow.json"

ARBITRUM_SEPOLIA_CHAIN_ID = 421614
ARBITRUM_SEPOLIA_HEX_CHAIN_ID = "0x66eee"
DEFAULT_RPC_URL = "https://sepolia-rollup.arbitrum.io/rpc"
BACKUP_RPC_URL = "https://arbitrum-sepolia.drpc.org"
ARBISCAN_BASE_URL = "https://sepolia.arbiscan.io"
DEFAULT_KLEROS_CORE = "0xE8442307d36e9bf6aB27F1A009F95CE8E11C3479"
KLEROS_TEMPLATE_REGISTRY = "0xe763d31Cb096B4bc7294012B78FC7F148324ebcb"
KLEROS_EVIDENCE_MODULE = "0xA88A9a25cE7f1d8b3941dA3b322Ba91D009E1397"
KLEROS_COURT_BASE_URL = "https://v2-testnet.kleros.builders"

ORDER_STATUS_LABELS = {
    0: "none",
    1: "funded",
    2: "disputed",
    3: "released",
    4: "refunded",
}


def get_rpc_url() -> str:
    return os.getenv("ARBITRUM_SEPOLIA_RPC", DEFAULT_RPC_URL).strip() or DEFAULT_RPC_URL


def get_escrow_contract_address() -> str:
    return os.getenv("ESCROW_CONTRACT_ADDRESS", "").strip()


def get_operator_address() -> str:
    return os.getenv("OPERATOR_ADDRESS", "").strip()


def get_operator_private_key() -> str:
    key = os.getenv("OPERATOR_PRIVATE_KEY", "").strip()
    if not key:
        load_dotenv(override=True)
        key = os.getenv("OPERATOR_PRIVATE_KEY", "").strip()
    return key


def get_kleros_core_address() -> str:
    return os.getenv("KLEROS_CORE_ADDRESS", DEFAULT_KLEROS_CORE).strip() or DEFAULT_KLEROS_CORE


def get_escrow_db_path() -> str:
    return os.getenv("ESCROW_DB_PATH", str(BASE_DIR / "orders.db")).strip()


def get_checkout_base_url() -> str:
    return os.getenv("CHECKOUT_BASE_URL", "http://localhost:8765").strip().rstrip("/")


def get_poll_interval() -> int:
    raw = os.getenv("ESCROW_POLL_INTERVAL", "5").strip()
    try:
        return max(2, int(raw))
    except ValueError:
        return 5


# Keep plan keys and prices aligned with the live Telegram bot (bot.py).
# Testnet pricing uses 10,000 MMK = 0.001 ETH so faucets cover many demo runs.
def _eth_to_wei(eth_str: str) -> int:
    return int(Decimal(eth_str) * Decimal(10**18))


ESCROW_PLANS: dict[int, dict] = {
    1: {
        "plan_id": 1,
        "plan_key": "gb50",
        "name": "50 GB · 1 device · 30 days",
        "mmk": 3500,
        "eth": "0.00035",
        "wei": _eth_to_wei("0.00035"),
    },
    2: {
        "plan_id": 2,
        "plan_key": "gb100_1",
        "name": "100 GB · 1 device · 30 days",
        "mmk": 6000,
        "eth": "0.0006",
        "wei": _eth_to_wei("0.0006"),
    },
    3: {
        "plan_id": 3,
        "plan_key": "gb100_2",
        "name": "100 GB · 2 devices · 30 days",
        "mmk": 6500,
        "eth": "0.00065",
        "wei": _eth_to_wei("0.00065"),
    },
    4: {
        "plan_id": 4,
        "plan_key": "unlim1_1m",
        "name": "Unlimited · 1 device · 1 month",
        "mmk": 10000,
        "eth": "0.001",
        "wei": _eth_to_wei("0.001"),
    },
    5: {
        "plan_id": 5,
        "plan_key": "unlim2_1m",
        "name": "Unlimited · 2 devices · 1 month",
        "mmk": 17000,
        "eth": "0.0017",
        "wei": _eth_to_wei("0.0017"),
    },
    6: {
        "plan_id": 6,
        "plan_key": "unlim4_1m",
        "name": "Unlimited · 4 devices · 1 month",
        "mmk": 30000,
        "eth": "0.003",
        "wei": _eth_to_wei("0.003"),
    },
    7: {
        "plan_id": 7,
        "plan_key": "unlim1_3m",
        "name": "Unlimited · 1 device · 3 months",
        "mmk": 27000,
        "eth": "0.0027",
        "wei": _eth_to_wei("0.0027"),
    },
    8: {
        "plan_id": 8,
        "plan_key": "unlim2_3m",
        "name": "Unlimited · 2 devices · 3 months",
        "mmk": 48000,
        "eth": "0.0048",
        "wei": _eth_to_wei("0.0048"),
    },
    9: {
        "plan_id": 9,
        "plan_key": "unlim4_3m",
        "name": "Unlimited · 4 devices · 3 months",
        "mmk": 85000,
        "eth": "0.0085",
        "wei": _eth_to_wei("0.0085"),
    },
}

PLAN_KEY_TO_ID: dict[str, int] = {
    plan["plan_key"]: plan_id for plan_id, plan in ESCROW_PLANS.items()
}


def get_plan_by_id(plan_id: int) -> dict | None:
    return ESCROW_PLANS.get(int(plan_id))


def get_plan_by_key(plan_key: str) -> dict | None:
    plan_id = PLAN_KEY_TO_ID.get(plan_key)
    return ESCROW_PLANS.get(plan_id) if plan_id is not None else None


def tx_url(tx_hash: str) -> str:
    clean = tx_hash if tx_hash.startswith("0x") else f"0x{tx_hash}"
    return f"{ARBISCAN_BASE_URL}/tx/{clean}"


def address_url(address: str) -> str:
    return f"{ARBISCAN_BASE_URL}/address/{address}"


def kleros_case_url(dispute_id: int) -> str:
    return f"{KLEROS_COURT_BASE_URL}/#/cases/{int(dispute_id)}"


def build_checkout_url(plan_id: int, chat_id: int) -> str:
    base = get_checkout_base_url()
    params = {
        "planId": str(plan_id),
        "chatId": str(chat_id),
    }
    contract = get_escrow_contract_address()
    operator = get_operator_address()
    if contract:
        params["contract"] = contract
    if operator:
        params["operator"] = operator
    return f"{base}/?{urlencode(params)}"

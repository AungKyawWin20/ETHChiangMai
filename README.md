# Censorship-Resistant VPN Escrow + Kleros V2 Arbitration

> **ETHChiangmai & Longevity Hackathon 2026**  
> Main Track: **PayFi & RWA** · Stackable Track: **Kleros: Build the AI Economy**  
> Network: **Arbitrum Sepolia** (`421614` / `0x66eee`)

## Live Demo & On-Chain Proof (Arbitrum Sepolia)

- **Live Free 5 GB VPN Portal:** https://sub.phantomlink.online:8443/
- **Live 1-Click MetaMask Escrow Checkout:** https://sub.phantomlink.online:8443/checkout
- **Telegram Bot:** https://t.me/jarvis_01201_bot
- **Pitch Slides (6-slide 16:9 deck):** [slides.pdf](slides.pdf) · [slides.html](slides.html)
- **Kleros V2 Court Case `#278` (LIVE):** https://v2-testnet.kleros.builders/#/cases/278
- **`ProxyEscrow` (`IArbitrableV2`, Template ID `223`):** [`0x06169EADCce5c802619cbb3B4Bd4cca86498f408`](https://sepolia.arbiscan.io/address/0x06169EADCce5c802619cbb3B4Bd4cca86498f408)
- **Live Escrow Payment Tx (Order `#1`):** [`0xe9620490...49c2ec`](https://sepolia.arbiscan.io/tx/0xe9620490cbb425e1744c651274514de6a6844a2c7d56aa5ce1bf1fea1f49c2ec)
- **Live Kleros V2 Dispute Tx (Order `#1`):** [`0x4f1752f4...bd744`](https://sepolia.arbiscan.io/tx/0x4f1752f44a719f11c0a2acd688693601f15998422b95816298ef21b4464bd744)
- **Operator Wallet (testnet):** [`0x418F9319eD00EF2F0fD1105725c13675D323b9e9`](https://sepolia.arbiscan.io/address/0x418F9319eD00EF2F0fD1105725c13675D323b9e9)

## The Problem (Myanmar Internet Censorship)

People in Myanmar face **extreme internet censorship** alongside **surveilled, slow fiat payment rails**. Buying VPN access through Telegram typically requires transferring local currency with coded payment notes, sending a screenshot, and waiting hours for manual approval—forcing buyers to blindly trust an anonymous operator while leaving payment trails exposed.

##  Solution

An **automated on-chain escrow + real Kleros V2 dispute rail** connected to a live datacenter VPN server:

1. **PayFi & RWA (Programmable Payment-to-Infrastructure):** Payments lock in `ProxyEscrow.sol` for a **24-hour challenge window** with zero bank screenshots. As soon as `OrderCreated` confirms, `escrow_listener.py` auto-provisions real VPN access in ~5 seconds.
2. **Real Kleros V2 Arbitration (`IArbitrableV2`):** If a user runs `/dispute <order_id> <reason>`, the bot's **automated Watchdog Evidence Collector** gathers objective server health & `usedTraffic` bytes (no private IPs or secrets), **creates a real dispute on `KlerosCore`** (General Court #1, 3 jurors), and posts structured evidence to Kleros `EvidenceModule`. Kleros's ruling callback (`rule(disputeID, ruling)`) literally decides whether funds refund to the buyer (`1`) or release to the operator (`2`).
3. **Zero-Fee Happy Path:** Buyers who receive working access call `buyerConfirm(orderId)` (or let the 24-hour window expire via `claimAfterTimeout`) to release funds to the operator with `$0` Kleros fees. Operators can also call `operatorRefund(orderId)` voluntarily at any time, and **cannot** unilaterally release disputed funds.
4. **Parallel Web Portal (`/` & `/checkout`):** Alongside the Telegram bot, PhantomLink runs a web portal (`portal_server.py`) offering both an instant **Free 5 GB Community Tier** (no wallet or signup required) and **direct browser-based escrow ordering & confirmation** via MetaMask at `/checkout`.

```mermaid
flowchart LR
    U[User in Myanmar] -->|1a. Pick plan| B[Telegram Bot]
    U -->|1b. Open web portal| W["PhantomLink Web Portal (/)"]
    W -->|Free 5 GB · 7d · 100/mo| X["Datacenter 3x-ui Server"]
    W -->|Upgrade / direct order| C["MetaMask Checkout (/checkout)"]
    B -->|2. 1-Click Checkout URL| C
    C -->|3. createOrder / createOrderForTelegram| S["ProxyEscrow.sol (IArbitrableV2)"]
    S -->|4. OrderCreated event| L[escrow_listener.py]
    L -->|5. Auto-provision| X
    L -->|6. Sub URL + QR + Arbiscan link| U
    U -->|7. /dispute order_id reason| B
    B -->|8. Watchdog health + usedTraffic| X
    B -->|9. raiseDispute + createDispute| K["Kleros V2 KlerosCore & EvidenceModule"]
    K -->|10. rule callback: refund or release| S
```

## PhantomLink Web Portal (`/` & `/checkout`)

Running in parallel with the Telegram bot from the same `3x-ui` backend, the web portal makes access immediate whether or not a user starts in Telegram or even has a crypto wallet:

- **Free 5 GB Community Tier ([`/`](https://sub.phantomlink.online:8443/)):** Anyone can claim a **5 GB · 7-day · 1-device** VPN key with no signup, no wallet, and no bank screenshots. The portal enforces a **100 keys/month** global pool (`500 GB/month` cap) with a live quota meter, a stateless signed math human check, and salted monthly SHA-256 IP hashing (no raw IPs stored). Keys return immediately with a 1-click **Copy Link** button and **QR code** ready for Happ, v2rayNG, or Hiddify.
- **Direct Paid Web Ordering ([`/checkout`](https://sub.phantomlink.online:8443/checkout)):** Ordering is also available directly on the website for all 9 plans. The page auto-switches (or adds) **Arbitrum Sepolia (`421614`)** in MetaMask, auto-populates the deployed `ProxyEscrow` and operator addresses from `/api/quota`, supports both `createOrderForTelegram` (auto-delivered to Telegram) and standalone `createOrder` (claimable anytime via `/claim <order_id>` or `/link <tx_hash>`), and includes a **Confirm VPN Works (`buyerConfirm`)** panel for instant `$0` Kleros-fee settlement.
- **Parallel Telegram Experience:** Seamless handoff to [`@jarvis_01201_bot`](https://t.me/jarvis_01201_bot) (*"Get More Data Plans via Telegram"*) for English/Burmese plan selection, `/myorders`, `/claim`, `/link`, and `/dispute`.

## Pre-Hackathon vs. Built During ETHChiangmai 2026

| Component | Status |
| --- | --- |
| VPS hosting & `3x-ui` server infrastructure setup | **Pre-existing** |
| Telegram bot (`bot.py`) | **Built during ETHChiangmai 2026** |
| `ProxyEscrow.sol` (`IArbitrableV2`, 24h challenge window, `DisputeTemplateRegistry`, `EvidenceModule`) | **Built during ETHChiangmai 2026** |
| `escrow_listener.py` (Arbitrum Sepolia polling + `3x-ui` auto-provisioning + QR delivery) | **Built during ETHChiangmai 2026** |
| `bot_escrow_handlers.py` (`/claim`, `/link`, `/dispute`, `/resolve`, `/myorders`, automated watchdog evidence) | **Built during ETHChiangmai 2026** |
| `checkout/index.html` (1-click MetaMask escrow payment & `buyerConfirm` UI) | **Built during ETHChiangmai 2026** |
| `portal_server.py` & `free_portal/` (**PhantomLink** free 5 GB · 7-day · 100 keys/month portal with live quota, QR code, and human check) | **Built during ETHChiangmai 2026** |

## Kleros V2 Arbitrum Sepolia Contracts Used

- **Kleros V2 `KlerosCore` (proxy):** `0xE8442307d36e9bf6aB27F1A009F95CE8E11C3479` (Court 1, 3 jurors, fee `0.00003 ETH`)
- **`DisputeTemplateRegistry`:** `0xe763d31Cb096B4bc7294012B78FC7F148324ebcb` (Template ID `223`)
- **`EvidenceModule`:** `0xA88A9a25cE7f1d8b3941dA3b322Ba91D009E1397`
- **Kleros Testnet Court UI:** https://v2-testnet.kleros.builders

## Components

| File | Purpose |
| --- | --- |
| [`contracts/ProxyEscrow.sol`](contracts/ProxyEscrow.sol) | Zero-import Solidity `^0.8.20` `IArbitrableV2` escrow contract (zero-arg constructor) |
| [`abi/ProxyEscrow.json`](abi/ProxyEscrow.json) | Compiled contract ABI matching `ProxyEscrow.sol` |
| [`bot.py`](bot.py) | Telegram VPN bot integrated with Arbitrum Sepolia escrow checkout |
| [`bot_escrow_handlers.py`](bot_escrow_handlers.py) | Telegram commands (`/claim`, `/link`, `/dispute`, `/resolve`, `/myorders`) + automated `3x-ui` watchdog evidence |
| [`escrow_listener.py`](escrow_listener.py) | Standalone polling worker that provisions `3x-ui` keys and sends sub URL + QR + Arbiscan link |
| [`escrow_chain.py`](escrow_chain.py) | Web3 helpers for `eth_getLogs`, payable `raiseDispute`, `operatorRefund`, `claimAfterTimeout` |
| [`escrow_store.py`](escrow_store.py) | SQLite WAL state store (`orders.db`) with idempotent `kleros_dispute_id` migration |
| [`escrow_config.py`](escrow_config.py) | Arbitrum Sepolia config, Kleros V2 addresses, and all 9 VPN plan mappings |
| [`checkout/index.html`](checkout/index.html) | Zero-build MetaMask checkout page with `createOrderForTelegram` and `buyerConfirm` |
| [`portal_server.py`](portal_server.py) | Starlette/Uvicorn backend serving the free 5 GB VPN portal (100 keys/month cap, hashed-IP limit, QR) and `/checkout` |
| [`free_portal/index.html`](free_portal/index.html) | Mascot-inspired glassmorphic frontend for claiming free 5 GB keys & upgrading via Telegram |
| [`slides.pdf`](slides.pdf) | 6-page 16:9 PDF pitch deck exported from `slides.html` for ETHChiangmai 2026 demo day |
| [`slides.html`](slides.html) | Interactive 6-slide 16:9 HTML pitch deck (keyboard navigation + print stylesheet) |

## Plan Mapping (Testnet Scale: `10,000 MMK = 0.001 ETH`)

| `planId` | Bot Key | Plan | MMK | Test ETH |
| --- | --- | --- | --- | --- |
| `1` | `gb50` | 50 GB · 1 device · 30 days | 3,500 | `0.00035` |
| `2` | `gb100_1` | 100 GB · 1 device · 30 days | 6,000 | `0.0006` |
| `3` | `gb100_2` | 100 GB · 2 devices · 30 days | 6,500 | `0.00065` |
| `4` | `unlim1_1m` | Unlimited · 1 device · 1 month | 10,000 | `0.001` |
| `5` | `unlim2_1m` | Unlimited · 2 devices · 1 month | 17,000 | `0.0017` |
| `6` | `unlim4_1m` | Unlimited · 4 devices · 1 month | 30,000 | `0.003` |
| `7` | `unlim1_3m` | Unlimited · 1 device · 3 months | 27,000 | `0.0027` |
| `8` | `unlim2_3m` | Unlimited · 2 devices · 3 months | 48,000 | `0.0048` |
| `9` | `unlim4_3m` | Unlimited · 4 devices · 3 months | 85,000 | `0.0085` |

## Future Developments

1. **Scaling the Free-Tier Pool (Ad / Sponsor / Donation Backed):**  
   Expand the live 100 keys/month (5 GB) pool using clean sponsor banners, community/diaspora donations, or a small percentage of paid escrow revenue—plus Cloudflare Turnstile and a dedicated free-tier inbound.
2. **Arbitrum One Mainnet + Stablecoin Escrow (USDC/USDT) + Kleros Agentic Commerce Court:**  
   Replace testnet ETH with USDC/USDT on Arbitrum One so Myanmar users pay predictable fiat-pegged prices with minimal gas, and route disputes to Kleros V2's dedicated Agentic Commerce Court.
3. **Autonomous Connectivity Watchdog / Buyer Agent:**  
   A lightweight AI agent running on a Myanmar user's or journalist's device that monitors connectivity, autonomously pays `ProxyEscrow` to provision backup VPN tunnels when censorship blocks occur, probes service quality, calls `buyerConfirm()` when healthy, and files real Kleros V2 disputes with probe logs when blocked—true agent-to-agent commerce backed by decentralized arbitration.



## Quickstart

```bash
pip install -r requirements.txt
cp .env.example .env
# Fill in ESCROW_CONTRACT_ADDRESS, OPERATOR_ADDRESS, OPERATOR_PRIVATE_KEY (testnet only)

# Window 1: Telegram bot
python3 bot.py

# Window 2: Arbitrum Sepolia escrow event listener
python3 escrow_listener.py

# Window 3: Free 5 GB VPN portal (/) & 1-click MetaMask checkout (/checkout)
uvicorn portal_server:app --host 127.0.0.1 --port 8787
```

## Security Notes

- Never commit `.env`, bot tokens, `3x-ui` credentials, server IPs, or private keys.
- All automated watchdog evidence submitted to Kleros excludes server IPs, credentials, and tokens.

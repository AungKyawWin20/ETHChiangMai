# Beginner Crypto Setup Guide (Arbitrum Sepolia Testnet)

> [!CAUTION]
> **Use a brand-new TEST wallet only.** Never put real money or your personal wallet's seed phrase / private key into a hackathon `.env` file.

---

## Step 1: Install MetaMask & Create a Test Wallet
**What this does:** MetaMask is your browser wallet. It lets you hold free fake "test ETH" and approve smart contract actions (like deploying the escrow contract or paying for a VPN plan).

1. Install the **MetaMask** browser extension from https://metamask.io (Chrome, Brave, or Firefox).
2. Click **Create a new wallet**.
3. Write down the 12-word recovery phrase somewhere safe (even for testing, never share it in chat or commit it to Git).
4. Name the account something obvious like `Hackathon Test Operator`.

---

## Step 2: Add the Arbitrum Sepolia Test Network
**What this does:** Arbitrum Sepolia is a free sandbox blockchain that behaves like Arbitrum One but uses valueless test ETH. All transactions are viewable on Arbiscan.

You can either let our checkout page (`checkout/index.html`) add it automatically when you click **Connect MetaMask**, OR add it manually in MetaMask:

- Open MetaMask → network dropdown → **Add a custom network**
- **Network Name:** `Arbitrum Sepolia`
- **New RPC URL:** `https://sepolia-rollup.arbitrum.io/rpc`
- **Chain ID:** `421614`
- **Currency Symbol:** `ETH`
- **Block Explorer URL:** `https://sepolia.arbiscan.io`

---

## Step 3: Get Free Arbitrum Sepolia Test ETH
**What this does:** Every blockchain action (deploying the contract, paying an order, raising a dispute, refunding) costs a tiny fraction of test ETH ("gas"). Faucets give it to you for free.

1. Copy your wallet address from the top of MetaMask (starts with `0x...`).
2. Visit one of these free Arbitrum Sepolia faucets and request test ETH:
   - **Alchemy Faucet:** https://www.alchemy.com/faucets/arbitrum-sepolia
   - **QuickNode Faucet:** https://faucet.quicknode.com/arbitrum/sepolia
   - **Google Cloud Web3 Faucet:** https://cloud.google.com/application/web3/faucet/arbitrum/sepolia
   - **Chainlink Faucet:** https://faucets.chain.link/arbitrum-sepolia
3. Wait 1–2 minutes and confirm your MetaMask balance on **Arbitrum Sepolia** is > `0.02 ETH`.

*(Note: Our plan prices are scaled to `0.00035 – 0.0085 ETH` so even a small faucet drip covers many demo runs.)*

---

## Step 4: Deploy `ProxyEscrow.sol` via Remix IDE
**What this does:** This publishes your upgraded Kleros V2 `IArbitrableV2` escrow contract onto Arbitrum Sepolia and automatically registers your juror-readable dispute template with Kleros's `DisputeTemplateRegistry`.

1. Open **Remix IDE**: https://remix.ethereum.org
2. In the left **File Explorer**, open (or create) `ProxyEscrow.sol`.
3. Copy the entire contents of [`contracts/ProxyEscrow.sol`](contracts/ProxyEscrow.sol) and paste it into Remix.
4. Click the **Solidity Compiler** tab (left icon with an `S`):
   - Make sure Compiler version is `0.8.20` or higher (e.g. `0.8.26`).
   - Click **Compile ProxyEscrow.sol** — wait for the green checkmark.
5. Click the **Deploy & Run Transactions** tab (left icon with an Ethereum arrow):
   - Set **Environment** to **Injected Provider - MetaMask**.
   - Approve the MetaMask popup and verify it shows **Custom (421614) network**.
   - **No constructor arguments needed!** (All Kleros V2 Arbitrum Sepolia addresses are built in.)
   - Click **Deploy**, then **Confirm** in MetaMask.
6. After ~5 seconds, look under **Deployed Contracts** at the bottom-left and click the **Copy** icon next to `PROXYESCROW AT 0x...`.
   - Save that `0x...` address — that is your new **`ESCROW_CONTRACT_ADDRESS`**.

---

## Step 5: Gather Your Config Values for Phase 2 (VPS Setup)
**What this does:** Your bot needs your wallet's public address (to receive released funds) and your **test-only** private key (so the bot can submit `/dispute` and `/resolve` demo transactions on-chain).

1. **Share these two public values** in chat so we can wire up the VPS:
   - `ESCROW_CONTRACT_ADDRESS` (from Step 4)
   - `OPERATOR_ADDRESS` (your MetaMask `0x...` public address)
2. **Do NOT paste your private key in chat.** Later, we'll tell you exactly where to place `OPERATOR_PRIVATE_KEY` directly in your VPS `.env` file:
   - In MetaMask: three dots (`⋮`) → **Account details** → **Show private key**.
   - Again: only do this on your dedicated **testnet-only** wallet!

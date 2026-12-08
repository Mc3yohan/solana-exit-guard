[English](README.md) | [Español](README.es.md)

# Solana Exit-Liquidity Guardrail Agent

[![CI](https://github.com/Mc3yohan/solana-exit-guard/actions/workflows/ci.yml/badge.svg)](https://github.com/Mc3yohan/solana-exit-guard/actions/workflows/ci.yml)

**Can an AI trading agent safely exit `$1,000` of a Solana long-tail token or tokenized stock to USDC with under `2.00%` price impact?**

`solana-exit-guard` is a deterministic pre-trade liquidity and mint-safety agent built for the **Long Tail: CoinGecko API Hackathon on Solana (AI Agents Track)**. It combines live **CoinGecko Onchain Solana pool depth** with live **Solana Mainnet JSON-RPC mint inspection** and fixed-point Python `Decimal` math to produce a downloadable JSON audit receipt with a deterministic `SHA-256` digest (`PASS`, `EXCEEDS_THRESHOLD`, or fail-closed `NO_EVIDENCE`).

Every numeric token in the agent's memo is checked programmatically against the canonical audit receipt (`verify_memo_grounding`) so unreferenced figures cannot be emitted, and threshold decisions compare unrounded `Decimal` values before formatting.

---

## Live Proof: Same `$1,000` Exit, Three Real Solana Assets

Verified live against Solana Mainnet RPC and CoinGecko Onchain API on **December 8, 2026** (example snapshot at Solana slot `479031889`, matching the screenshots below; live pool reserves fluctuate continuously):

1. **JUP (`JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN`)** -> **`PASS`**
   Standard SPL mint (mint & freeze authorities revoked), verified direct `JUP / USDC` mint pool (`EPjFWdd5...`, `$179,270.07` in slot `479031889` snapshot) -> `$1,000` exit stays under `2.00%` impact (`1.11%` rounded up, `max_safe_exit_usd: $1,834.79`).
2. **NVDAx (`Xsc9qvGR1efVDFGLrVsmkzv3qi45LTBjeUKSPmx9qEh` — Tokenized NVIDIA Equity)** -> **`NO_EVIDENCE` (Fail-Closed)**
   CoinGecko shows a `$2.3M+` `NVDAx / USDC` pool (slot `479031889` snapshot), **but live Solana Mainnet RPC exposes `Token-2022` extensions (`transferHook`, `permanentDelegate`, `pausableConfig`, `defaultAccountState`, `scaledUiAmountConfig`) plus active mint/freeze authorities**. The guardrail blocks autonomous execution until a human or compliance policy explicitly permits regulated Token-2022 extensions.
3. **SAMO (`7xKXtg2CW87d97TXJSDpbD5jBkheTqA83TZRuJosgAsU` — Long-Tail SPL)** -> **`EXCEEDS_THRESHOLD`**
   Verified direct `SAMO / USDC` pool (`$79,145.59` in slot `479031889` snapshot) pushes a `$1,000` exit past the `2.00%` cap (`2.46%` impact rounded up) and computes the exact safe ceiling (`$810.03 USD`) in fixed-point `Decimal`.

---

## Screenshots

### Desktop Live 3-Way Comparison & Token-2022 Inspection (`1440×900`)
![Desktop Comparison](assets/desktop_comparison.png)

### Fail-Closed Guardrail Test (Stripped CoinGecko Price -> `NO_EVIDENCE`)
![Fail-Closed Guardrail Test](assets/guardrail_fail_closed.png)

### Mobile Portrait Responsive Audit (`375×812`, `0px` horizontal overflow)
![Mobile Audit 375px](assets/mobile_audit_375.png)

---

## How CoinGecko API Is Used

- **Token & Pool Discovery (Verified USDC Mint):** Queries CoinGecko's Solana Onchain API (`/networks/solana/tokens/{mint}/pools?page=1&include=base_token,quote_token`) in a single call per mint to retrieve live token metadata, reference USD prices, 24h volume, and pool `reserve_in_usd` across Solana DEXes. Counterparty pools are matched by exact Solana USDC mint ID (`EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v`), never by display symbol alone, and fail closed when a direct verified USDC route is required but absent.
- **Seamless Analyst Pro Upgrade + Zero-Key Local Judge Run:** When `COINGECKO_PRO_API_KEY` is set in `.env`, the client targets `https://pro-api.coingecko.com/api/v3/onchain` with `x-cg-pro-api-key`. When omitted, it automatically falls back to CoinGecko's public GeckoTerminal v2 Onchain endpoint (`https://api.geckoterminal.com/api/v2`) with a bounded 256-entry, 60-second TTL cache so judges can run the project immediately without keys.
- **Data Attribution:** All UI screens, API JSON responses (`/api/health`, `/api/audit`, `/api/compare`, `/api/agent/check`), and downloaded audit receipts include `Data provided by CoinGecko (https://www.coingecko.com/en/api)`.

## How Solana Is Used

- **Live Mainnet Mint & Program Inspection:** Calls Solana Mainnet JSON-RPC (`getAccountInfo` with `jsonParsed` encoding) on every audit to capture the live `slot`, confirm mint existence, validate the owning token program (`Tokenkeg...` SPL Token or `TokenzQd...` Token-2022), verify `decimals` and raw `supply`, and inspect `mintAuthority` and `freezeAuthority`. Custom RPC URLs with API keys are automatically redacted in `/api/health`, receipts, and error strings.
- **Token-2022 Restriction Detection:** Decodes real on-chain `Token-2022` extensions (`transferHook`, `permanentDelegate`, `pausableConfig`, `transferFeeConfig`, `defaultAccountState`, `scaledUiAmountConfig`, `nonTransferable`) and fails closed (`NO_EVIDENCE`) by default so autonomous trading agents never blindly route into restricted or soulbound tokenized assets.

---

## Quick Start

```bash
git clone https://github.com/Mc3yohan/solana-exit-guard.git
cd solana-exit-guard
cp .env.example .env
python -m venv .venv
# Windows: .venv\Scripts\activate | Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000` in your browser, or call the agent tool endpoint directly:

```bash
curl -X POST http://127.0.0.1:8000/api/agent/check \
  -H "Content-Type: application/json" \
  -d '{"mint":"Xsc9qvGR1efVDFGLrVsmkzv3qi45LTBjeUKSPmx9qEh","amount_usd":"1000","max_impact_pct":"2.00"}'
```

### Run Tests

```bash
python -m unittest discover -s tests -v
# or with pytest:
pytest -v
```

### Run with Docker (Non-Root Container)

```bash
docker build -t solana-exit-guard .
docker run --rm -p 8000:8000 --env-file .env solana-exit-guard
```

---

## Scope Note

- **AMM Model & Freshness:** Exit slippage and `max_safe_exit_usd` use a single-pool balanced constant-product `Decimal` estimator (`R = reserve_in_usd / 2`, `Y = R * X_net / (R + X_net)`), deciding thresholds on unrounded `Decimal` values and rounding impact conservatively upward (`ROUND_UP`). Concentrated-liquidity (CLMM/DLMM) active ticks and multi-hop aggregator routing (e.g., Jupiter quotes) are not modeled in this MVP and are surfaced as an explicit risk flag in the receipt. Because public pool endpoints omit per-pool `updated_at`, freshness is bounded by the local fetch timestamp and noted in `risk_flags`.
- **Receipt Storage:** Receipts are stored in a bounded in-memory LRU cache (`500` items) for session download (`GET /api/receipt/{receipt_id}`) with a deterministic `SHA-256` content digest (not an asymmetric cryptographic signature).
- **Built for Long Tail Hackathon (Dec 2026):** All code in this repository was written from scratch in December 2026 for the CoinGecko × Superteam Solana Long Tail Hackathon.

---

**Attribution:** Market data provided by [CoinGecko](https://www.coingecko.com/en/api). License: [MIT](LICENSE).

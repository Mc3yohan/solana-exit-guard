from __future__ import annotations

import unittest
from datetime import datetime, timezone
from decimal import Decimal

from fastapi.testclient import TestClient

from app.coingecko_client import USDC_MINT
from app.config import Settings
from app.main import create_app
from app.schemas import OnchainMintState, PoolSnapshot


class FakeCoinGeckoClient:
    source_label = "Mock CoinGecko Onchain API"

    async def fetch_token_and_best_pool(self, mint: str):
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        if mint.startswith("JUP"):
            return (
                "JUP",
                "Jupiter",
                PoolSnapshot(
                    pool_address="PoolJUP",
                    pool_name="JUP / USDC",
                    dex="meteora",
                    quote_symbol="USDC",
                    quote_mint=USDC_MINT,
                    is_verified_usdc_pool=True,
                    is_concentrated_liquidity=True,
                    reserve_in_usd=Decimal("500000.00"),
                    base_token_price_usd=Decimal("0.20"),
                    data_source=self.source_label,
                    fetched_at_utc=now,
                ),
                5,
                None,
            )
        if mint.startswith("Xsc"):
            return (
                "NVDAx",
                "NVIDIA xStock",
                PoolSnapshot(
                    pool_address="PoolNVDAx",
                    pool_name="NVDAx / USDC",
                    dex="raydium-clmm",
                    quote_symbol="USDC",
                    quote_mint=USDC_MINT,
                    is_verified_usdc_pool=True,
                    is_concentrated_liquidity=True,
                    reserve_in_usd=Decimal("2350000.00"),
                    base_token_price_usd=Decimal("132.30"),
                    data_source=self.source_label,
                    fetched_at_utc=now,
                ),
                4,
                None,
            )
        return (
            "THIN",
            "Thin Long-Tail",
            PoolSnapshot(
                pool_address="PoolThin",
                pool_name="THIN / USDC",
                dex="raydium",
                quote_symbol="USDC",
                quote_mint=USDC_MINT,
                is_verified_usdc_pool=True,
                is_concentrated_liquidity=False,
                reserve_in_usd=Decimal("12000.00"),
                base_token_price_usd=Decimal("0.000034"),
                data_source=self.source_label,
                fetched_at_utc=now,
            ),
            1,
            None,
        )


class FakeSolanaRpc:
    async def inspect_mint(self, mint: str) -> OnchainMintState:
        if mint.startswith("Xsc"):
            return OnchainMintState(
                mint=mint,
                exists=True,
                slot=479027335,
                rpc_endpoint="mock-rpc",
                token_program="TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb",
                is_token_2022=True,
                decimals=8,
                mint_authority="AuthMint111",
                freeze_authority="AuthFreeze111",
                extensions=["transferHook", "permanentDelegate", "pausableConfig"],
                blocking_extensions=["transferHook", "permanentDelegate", "pausableConfig"],
            )
        return OnchainMintState(
            mint=mint,
            exists=True,
            slot=479027334,
            rpc_endpoint="mock-rpc",
            token_program="TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",
            is_token_2022=False,
            decimals=6,
        )


class TestApiEndpoints(unittest.TestCase):
    def setUp(self) -> None:
        settings = Settings(
            coingecko_pro_api_key="",
            solana_rpc_url="https://mainnet.helius-rpc.com/?api-key=SECRET_DO_NOT_LEAK",
            http_timeout_seconds=5.0,
            max_quote_age_seconds=600,
            default_max_impact_pct=Decimal("2.00"),
            default_pool_fee_bps=30,
        )
        self.app = create_app(
            settings=settings,
            cg_client=FakeCoinGeckoClient(),  # type: ignore[arg-type]
            rpc_client=FakeSolanaRpc(),  # type: ignore[arg-type]
        )
        self.client = TestClient(self.app)

    def test_health_redacts_rpc_credentials_and_includes_attribution(self) -> None:
        resp = self.client.get("/api/health")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertNotIn("SECRET_DO_NOT_LEAK", str(body))
        self.assertEqual(body["solana_rpc_endpoint"], "https://mainnet.helius-rpc.com/[redacted]")
        self.assertIn("CoinGecko", body["attribution"])

    def test_compare_produces_all_three_distinct_verdicts(self) -> None:
        resp = self.client.post(
            "/api/compare",
            json={
                "mints": [
                    "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN",
                    "Xsc9qvGR1efVDFGLrVsmkzv3qi45LTBjeUKSPmx9qEh",
                    "B3BtCWVDReHwP9LEGVw6r6iUyDs6WuSByDGW47DiSqeH",
                ],
                "amount_usd": "1000.00",
                "max_impact_pct": "2.00",
            },
        )
        self.assertEqual(resp.status_code, 200)
        verdicts = [r["verdict"] for r in resp.json()["results"]]
        self.assertEqual(verdicts, ["PASS", "NO_EVIDENCE", "EXCEEDS_THRESHOLD"])

    def test_simulate_missing_price_forces_no_evidence_and_downloads_receipt(self) -> None:
        resp = self.client.post(
            "/api/audit",
            json={
                "mint": "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN",
                "amount_usd": "1000.00",
                "simulate_missing_price": True,
            },
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["verdict"], "NO_EVIDENCE")
        self.assertIsNone(body["simulation"])
        self.assertTrue(body["memo_grounded_verified"])

        dl = self.client.get(f"/api/receipt/{body['receipt_id']}")
        self.assertEqual(dl.status_code, 200)
        self.assertEqual(dl.headers["x-receipt-sha256"], body["receipt_sha256"])

    def test_compare_invalid_mint_returns_422_not_500(self) -> None:
        resp = self.client.post(
            "/api/compare",
            json={
                "mints": ["not-valid!", "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN"],
                "amount_usd": "1000.00",
            },
        )
        self.assertEqual(resp.status_code, 422)

    def test_agent_pretrade_tool_blocks_unsafe_exit(self) -> None:
        resp = self.client.post(
            "/api/agent/check",
            json={
                "mint": "B3BtCWVDReHwP9LEGVw6r6iUyDs6WuSByDGW47DiSqeH",
                "amount_usd": "1000.00",
                "max_impact_pct": "2.00",
            },
        )
        self.assertEqual(resp.status_code, 200)
        d = resp.json()
        self.assertFalse(d["allow_autonomous_execution"])
        self.assertEqual(d["verdict"], "EXCEEDS_THRESHOLD")
        self.assertEqual(d["max_safe_exit_usd"], "122.81")


if __name__ == "__main__":
    unittest.main()

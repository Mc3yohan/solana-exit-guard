from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from app.agent import build_grounded_memo, verify_memo_grounding
from app.coingecko_client import CoinGeckoSolanaClient, USDC_MINT, _extract_quote_symbol, _to_decimal
from app.math_engine import evaluate_guardrails
from app.schemas import OnchainMintState, PoolSnapshot, Verdict
from app.solana_rpc import sanitize_rpc_url


def _sample_pool(
    price: Decimal | None = Decimal("1.25"),
    reserve: Decimal = Decimal("500000"),
    age_sec: int = 5,
    is_verified_usdc: bool = True,
    quote_symbol: str = "USDC",
) -> PoolSnapshot:
    ts = (datetime.now(timezone.utc) - timedelta(seconds=age_sec)).isoformat().replace("+00:00", "Z")
    return PoolSnapshot(
        pool_address="Pool111111111111111111111111111111111111111",
        pool_name=f"TEST / {quote_symbol}",
        dex="orca",
        quote_symbol=quote_symbol,
        quote_mint=USDC_MINT if is_verified_usdc else "So11111111111111111111111111111111111111112",
        is_verified_usdc_pool=is_verified_usdc,
        is_concentrated_liquidity=True,
        reserve_in_usd=reserve,
        base_token_price_usd=price,
        data_source="CoinGecko Onchain API",
        fetched_at_utc=ts,
    )


def _sample_chain(
    blocking_exts: list[str] | None = None,
    exists: bool = True,
    token_program: str | None = None,
) -> OnchainMintState:
    exts = blocking_exts or []
    prog = token_program or (
        "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
        if exts
        else "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
    )
    return OnchainMintState(
        mint="JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN",
        exists=exists,
        slot=479027334 if exists else None,
        rpc_endpoint="https://api.mainnet-beta.solana.com",
        token_program=prog,
        is_token_2022=(prog == "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"),
        decimals=6 if exists else None,
        extensions=exts,
        blocking_extensions=exts,
    )


class TestGuardrails(unittest.TestCase):
    def test_missing_price_fails_closed(self) -> None:
        verdict, reasons, _, sim = evaluate_guardrails(
            amount_usd=Decimal("1000"),
            max_impact_pct=Decimal("2.00"),
            pool_fee_bps=30,
            pool=_sample_pool(price=None),
            onchain=_sample_chain(),
            allow_regulated_extensions=False,
            max_quote_age_seconds=600,
        )
        self.assertEqual(verdict, Verdict.NO_EVIDENCE)
        self.assertIsNone(sim)
        self.assertTrue(any("reference price" in r.lower() for r in reasons))

    def test_stale_quote_fails_closed(self) -> None:
        verdict, reasons, _, sim = evaluate_guardrails(
            amount_usd=Decimal("1000"),
            max_impact_pct=Decimal("2.00"),
            pool_fee_bps=30,
            pool=_sample_pool(age_sec=900),
            onchain=_sample_chain(),
            allow_regulated_extensions=False,
            max_quote_age_seconds=600,
        )
        self.assertEqual(verdict, Verdict.NO_EVIDENCE)
        self.assertIsNone(sim)
        self.assertTrue(any("freshness" in r.lower() for r in reasons))

    def test_token_2022_transfer_hook_blocks_until_explicitly_allowed(self) -> None:
        pool = _sample_pool(reserve=Decimal("2300000"))
        chain = _sample_chain(blocking_exts=["transferHook", "permanentDelegate"])

        v_block, _, flags, sim_block = evaluate_guardrails(
            amount_usd=Decimal("1000"),
            max_impact_pct=Decimal("2.00"),
            pool_fee_bps=30,
            pool=pool,
            onchain=chain,
            allow_regulated_extensions=False,
            max_quote_age_seconds=600,
        )
        self.assertEqual(v_block, Verdict.NO_EVIDENCE)
        self.assertIsNone(sim_block)
        self.assertTrue(any("transferHook" in f for f in flags))

        v_allow, _, _, sim_allow = evaluate_guardrails(
            amount_usd=Decimal("1000"),
            max_impact_pct=Decimal("2.00"),
            pool_fee_bps=30,
            pool=pool,
            onchain=chain,
            allow_regulated_extensions=True,
            max_quote_age_seconds=600,
        )
        self.assertEqual(v_allow, Verdict.PASS)
        self.assertIsNotNone(sim_allow)

    def test_memo_grounding_detects_invented_numbers(self) -> None:
        pool = _sample_pool(reserve=Decimal("500000"))
        chain = _sample_chain()
        v, reasons, flags, sim = evaluate_guardrails(
            amount_usd=Decimal("1000"),
            max_impact_pct=Decimal("2.00"),
            pool_fee_bps=30,
            pool=pool,
            onchain=chain,
            allow_regulated_extensions=False,
            max_quote_age_seconds=600,
        )
        payload = {
            "verdict": v.value,
            "verdict_reasons": reasons,
            "risk_flags": flags,
            "market_pool": pool.model_dump(mode="json"),
            "onchain": chain.model_dump(mode="json"),
            "simulation": sim.model_dump(mode="json") if sim else None,
        }
        memo = build_grounded_memo(
            lang="en", symbol="TEST", verdict=v, verdict_reasons=reasons, pool=pool, onchain=chain, sim=sim
        )
        self.assertTrue(verify_memo_grounding(memo, payload))
        self.assertFalse(verify_memo_grounding(memo + " Expected profit: $99999.99", payload))

    def test_unrounded_borderline_impact_fails_threshold(self) -> None:
        # Raw impact ~2.0004% must NEVER receive PASS against a 2.00% cap
        verdict, _, _, sim = evaluate_guardrails(
            amount_usd=Decimal("1000"),
            max_impact_pct=Decimal("2.00"),
            pool_fee_bps=30,
            pool=_sample_pool(reserve=Decimal("97686.00")),
            onchain=_sample_chain(),
            allow_regulated_extensions=False,
            max_quote_age_seconds=600,
        )
        self.assertEqual(verdict, Verdict.EXCEEDS_THRESHOLD)
        self.assertIsNotNone(sim)

    def test_nontransferable_and_unknown_owner_program_fail_closed(self) -> None:
        v_nt, _, _, sim_nt = evaluate_guardrails(
            amount_usd=Decimal("1000"),
            max_impact_pct=Decimal("2.00"),
            pool_fee_bps=30,
            pool=_sample_pool(),
            onchain=_sample_chain(blocking_exts=["nonTransferable"]),
            allow_regulated_extensions=False,
            max_quote_age_seconds=600,
        )
        self.assertEqual(v_nt, Verdict.NO_EVIDENCE)
        self.assertIsNone(sim_nt)

        v_prog, _, _, sim_prog = evaluate_guardrails(
            amount_usd=Decimal("1000"),
            max_impact_pct=Decimal("2.00"),
            pool_fee_bps=30,
            pool=_sample_pool(),
            onchain=_sample_chain(token_program="CustomUntrustedProgram111111111111111111111"),
            allow_regulated_extensions=False,
            max_quote_age_seconds=600,
        )
        self.assertEqual(v_prog, Verdict.NO_EVIDENCE)
        self.assertIsNone(sim_prog)

    def test_non_usdc_pool_fails_closed_when_direct_usdc_required(self) -> None:
        # Spoofed symbol "USDC" without actual USDC mint must never be treated as verified USDC
        self.assertEqual(
            _extract_quote_symbol("SCAM / USDC", "FakeMint11111111111111111111111111111111111"),
            "USDC (UNVERIFIED MINT)",
        )
        verdict, reasons, _, sim = evaluate_guardrails(
            amount_usd=Decimal("1000"),
            max_impact_pct=Decimal("2.00"),
            pool_fee_bps=30,
            pool=_sample_pool(is_verified_usdc=False, quote_symbol="SOL"),
            onchain=_sample_chain(),
            allow_regulated_extensions=False,
            require_direct_usdc_pool=True,
            max_quote_age_seconds=600,
        )
        self.assertEqual(verdict, Verdict.NO_EVIDENCE)
        self.assertIsNone(sim)
        self.assertTrue(any("usdc" in r.lower() for r in reasons))

    def test_rpc_url_sanitization_nan_guard_and_bounded_cache(self) -> None:
        self.assertEqual(
            sanitize_rpc_url("https://mainnet.helius-rpc.com/?api-key=SUPERSECRET999"),
            "https://mainnet.helius-rpc.com/[redacted]",
        )
        self.assertEqual(
            sanitize_rpc_url("https://solana-mainnet.g.alchemy.com/v2/KEY_ABC_123"),
            "https://solana-mainnet.g.alchemy.com/[redacted]",
        )
        self.assertEqual(
            sanitize_rpc_url("https://api.mainnet-beta.solana.com"),
            "https://api.mainnet-beta.solana.com",
        )
        self.assertEqual(
            sanitize_rpc_url("https://rpc.example.com:999999/secret"),
            "solana-rpc (redacted)",
        )
        # Timezone-naive timestamp must fail closed as NO_EVIDENCE (never HTTP 500)
        naive_pool = _sample_pool().model_copy(update={"fetched_at_utc": "2026-12-08T14:00:00"})
        v_naive, _, _, sim_naive = evaluate_guardrails(
            amount_usd=Decimal("1000"),
            max_impact_pct=Decimal("2.00"),
            pool_fee_bps=30,
            pool=naive_pool,
            onchain=_sample_chain(),
            allow_regulated_extensions=False,
            max_quote_age_seconds=600,
        )
        self.assertEqual(v_naive, Verdict.NO_EVIDENCE)
        self.assertIsNone(sim_naive)
        self.assertIsNone(_to_decimal("NaN"))
        self.assertIsNone(_to_decimal("Infinity"))
        self.assertIsNone(_to_decimal(True))

        client = CoinGeckoSolanaClient(cache_ttl_seconds=60.0, max_cache_entries=2)
        client._cache_put("mint1", 100.0, ("A", "A", None, 0, None))
        client._cache_put("mint2", 101.0, ("B", "B", None, 0, None))
        client._cache_put("mint3", 102.0, ("C", "C", None, 0, None))
        self.assertEqual(list(client._cache.keys()), ["mint2", "mint3"])


if __name__ == "__main__":
    unittest.main()

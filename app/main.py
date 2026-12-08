from __future__ import annotations

import asyncio
from collections import OrderedDict
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse

from app.agent import build_grounded_memo, compute_receipt_sha256, verify_memo_grounding
from app.coingecko_client import CoinGeckoSolanaClient
from app.config import Settings, load_settings
from app.math_engine import evaluate_guardrails
from app.schemas import (
    AgentToolDecision,
    AuditReceipt,
    CompareRequest,
    ExitAuditRequest,
    PoolSnapshot,
    Verdict,
)
from app.solana_rpc import SolanaRpcClient, sanitize_rpc_url

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_STORED_RECEIPTS = 500

PRESETS: list[dict[str, str]] = [
    {
        "id": "jup",
        "symbol": "JUP",
        "label": "Jupiter (Liquid SPL Token)",
        "mint": "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN",
        "expected_demo": "Typically PASS for $1,000 exit (deep liquidity, standard SPL, revoked authorities).",
    },
    {
        "id": "nvdax",
        "symbol": "NVDAx",
        "label": "NVIDIA xStock (Tokenized Equity · Token-2022)",
        "mint": "Xsc9qvGR1efVDFGLrVsmkzv3qi45LTBjeUKSPmx9qEh",
        "expected_demo": "Deep CoinGecko USDC pool, but Solana RPC reveals Token-2022 transferHook, permanentDelegate & pausableConfig -> fail-closed NO_EVIDENCE unless explicitly permitted.",
    },
    {
        "id": "samo",
        "symbol": "SAMO",
        "label": "Samoyedcoin (Long-Tail Solana SPL)",
        "mint": "7xKXtg2CW87d97TXJSDpbD5jBkheTqA83TZRuJosgAsU",
        "expected_demo": "Long-tail USDC pool where a $1,000 exit typically exceeds the 2.00% impact cap -> EXCEEDS_THRESHOLD with exact Decimal max safe exit USD (Dec 8, 2026 live snapshot: ~$79k depth, ~2.45% impact).",
    },
]


def create_app(
    *,
    settings: Settings | None = None,
    cg_client: CoinGeckoSolanaClient | None = None,
    rpc_client: SolanaRpcClient | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    cg = cg_client or CoinGeckoSolanaClient(
        pro_api_key=cfg.coingecko_pro_api_key,
        timeout_seconds=cfg.http_timeout_seconds,
    )
    rpc = rpc_client or SolanaRpcClient(
        rpc_url=cfg.solana_rpc_url,
        timeout_seconds=cfg.http_timeout_seconds,
    )
    receipts_store: OrderedDict[str, AuditReceipt] = OrderedDict()

    app = FastAPI(
        title="Solana Exit-Liquidity Guardrail Agent",
        version="1.0.0",
        description=(
            "Deterministic pre-trade exit liquidity auditor for Solana long-tail tokens and "
            "tokenized stocks. Grounded in CoinGecko Onchain API and live Solana Mainnet RPC."
        ),
    )

    async def run_audit(req: ExitAuditRequest) -> AuditReceipt:
        audited_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        (symbol, name, pool, pool_count, cg_err), onchain = await asyncio.gather(
            cg.fetch_token_and_best_pool(req.mint),
            rpc.inspect_mint(req.mint),
        )

        effective_pool: PoolSnapshot | None = pool
        if req.simulate_missing_price and effective_pool is not None:
            effective_pool = effective_pool.model_copy(
                update={"base_token_price_usd": None}
            )

        verdict, reasons, risk_flags, sim = evaluate_guardrails(
            amount_usd=req.amount_usd,
            max_impact_pct=req.max_impact_pct,
            pool_fee_bps=req.pool_fee_bps,
            pool=effective_pool,
            onchain=onchain,
            allow_regulated_extensions=req.allow_regulated_extensions,
            require_direct_usdc_pool=req.require_direct_usdc_pool,
            max_quote_age_seconds=cfg.max_quote_age_seconds,
        )

        if cg_err and verdict == Verdict.NO_EVIDENCE and cg_err not in reasons:
            reasons.insert(0, cg_err)

        memo = build_grounded_memo(
            lang=req.lang,
            symbol=symbol,
            verdict=verdict,
            verdict_reasons=reasons,
            pool=effective_pool,
            onchain=onchain,
            sim=sim,
        )

        attribution = "Data provided by CoinGecko (https://www.coingecko.com/en/api)"
        canonical_payload: dict[str, Any] = {
            "audited_at_utc": audited_at,
            "mint": req.mint,
            "symbol": symbol,
            "name": name,
            "verdict": verdict.value,
            "verdict_reasons": reasons,
            "risk_flags": risk_flags,
            "allow_regulated_extensions": req.allow_regulated_extensions,
            "simulated_price_drop": req.simulate_missing_price,
            "market_pool": effective_pool.model_dump(mode="json") if effective_pool else None,
            "candidate_pools_count": pool_count,
            "onchain": onchain.model_dump(mode="json"),
            "simulation": sim.model_dump(mode="json") if sim else None,
            "attribution": attribution,
        }
        digest = compute_receipt_sha256(canonical_payload)
        receipt_id = f"rcpt_{digest[:16]}"
        grounded_ok = verify_memo_grounding(memo, canonical_payload)
        if not grounded_ok:
            # Fail-closed safety: never return an ungrounded numeric memo, and re-hash canonical payload
            verdict = Verdict.NO_EVIDENCE
            sim = None
            reasons = ["Grounding invariant failed; guardrail halted output.", *reasons]
            canonical_payload["verdict"] = verdict.value
            canonical_payload["simulation"] = None
            canonical_payload["verdict_reasons"] = reasons
            digest = compute_receipt_sha256(canonical_payload)
            receipt_id = f"rcpt_{digest[:16]}"
            memo = f"VERDICT: NO_EVIDENCE ({receipt_id}). Grounding invariant failed."

        receipt = AuditReceipt(
            receipt_id=receipt_id,
            receipt_sha256=digest,
            audited_at_utc=audited_at,
            mint=req.mint,
            symbol=symbol,
            name=name,
            verdict=verdict,
            verdict_reasons=reasons,
            risk_flags=risk_flags,
            allow_regulated_extensions=req.allow_regulated_extensions,
            simulated_price_drop=req.simulate_missing_price,
            market_pool=effective_pool,
            candidate_pools_count=pool_count,
            onchain=onchain,
            simulation=sim,
            agent_memo=memo,
            memo_grounded_verified=grounded_ok,
            attribution=attribution,
        )

        receipts_store[receipt_id] = receipt
        receipts_store.move_to_end(receipt_id)
        while len(receipts_store) > MAX_STORED_RECEIPTS:
            receipts_store.popitem(last=False)
        return receipt

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "coingecko_source": cg.source_label,
            "coingecko_pro_configured": bool(cfg.coingecko_pro_api_key),
            "solana_rpc_endpoint": sanitize_rpc_url(cfg.solana_rpc_url),
            "attribution": "Data provided by CoinGecko (https://www.coingecko.com/en/api)",
        }

    @app.get("/api/presets")
    async def get_presets() -> dict[str, Any]:
        return {"presets": PRESETS}

    @app.post("/api/audit", response_model=AuditReceipt)
    async def audit_exit(req: ExitAuditRequest) -> AuditReceipt:
        return await run_audit(req)

    @app.post("/api/compare")
    async def compare_mints(req: CompareRequest) -> dict[str, Any]:
        tasks = [
            run_audit(
                ExitAuditRequest(
                    mint=m,
                    amount_usd=req.amount_usd,
                    max_impact_pct=req.max_impact_pct,
                    allow_regulated_extensions=req.allow_regulated_extensions,
                    require_direct_usdc_pool=req.require_direct_usdc_pool,
                    lang=req.lang,
                )
            )
            for m in req.mints
        ]
        results = await asyncio.gather(*tasks)
        return {
            "amount_usd": str(req.amount_usd.quantize(Decimal("0.01"))),
            "max_impact_pct": str(req.max_impact_pct.quantize(Decimal("0.01"))),
            "results": [r.model_dump(mode="json") for r in results],
            "attribution": "Data provided by CoinGecko (https://www.coingecko.com/en/api)",
        }

    @app.post("/api/agent/check", response_model=AgentToolDecision)
    async def agent_pretrade_check(req: ExitAuditRequest) -> AgentToolDecision:
        """Machine-readable pre-trade guardrail endpoint for autonomous Solana agents / MCP tools."""
        receipt = await run_audit(req)
        allow_exec = (
            receipt.verdict == Verdict.PASS
            and receipt.market_pool is not None
            and receipt.market_pool.is_verified_usdc_pool
        )
        return AgentToolDecision(
            allow_autonomous_execution=allow_exec,
            verdict=receipt.verdict,
            mint=receipt.mint,
            symbol=receipt.symbol,
            amount_usd=str(req.amount_usd.quantize(Decimal("0.01"))),
            max_safe_exit_usd=receipt.simulation.max_safe_exit_usd if receipt.simulation else None,
            estimated_price_impact_pct=(
                receipt.simulation.estimated_price_impact_pct if receipt.simulation else None
            ),
            solana_slot=receipt.onchain.slot,
            blocking_reasons=[] if receipt.verdict == Verdict.PASS else receipt.verdict_reasons,
            risk_flags=receipt.risk_flags,
            receipt_id=receipt.receipt_id,
            receipt_sha256=receipt.receipt_sha256,
            summary=receipt.agent_memo,
        )

    @app.get("/api/receipt/{receipt_id}")
    async def download_receipt(receipt_id: str) -> JSONResponse:
        receipt = receipts_store.get(receipt_id)
        if not receipt:
            raise HTTPException(status_code=404, detail="Receipt not found in session store")
        return JSONResponse(
            content=receipt.model_dump(mode="json"),
            headers={
                "Content-Disposition": f'attachment; filename="{receipt_id}.json"',
                "X-Receipt-SHA256": receipt.receipt_sha256,
            },
        )

    return app


app = create_app()

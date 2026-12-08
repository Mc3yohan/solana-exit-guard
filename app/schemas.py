from __future__ import annotations

from decimal import Decimal
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class Verdict(str, Enum):
    PASS = "PASS"
    EXCEEDS_THRESHOLD = "EXCEEDS_THRESHOLD"
    NO_EVIDENCE = "NO_EVIDENCE"


def _validate_base58_mint(value: str) -> str:
    cleaned = value.strip()
    if len(cleaned) < 32 or len(cleaned) > 64 or not cleaned.isalnum():
        raise ValueError("Solana mint must be a 32-64 char base58 alphanumeric address")
    return cleaned


class ExitAuditRequest(BaseModel):
    mint: str = Field(..., min_length=32, max_length=64, description="Solana SPL or Token-2022 mint address")
    amount_usd: Decimal = Field(..., gt=Decimal("0"), le=Decimal("10000000"), description="Target exit size in USD")
    max_impact_pct: Decimal = Field(default=Decimal("2.00"), gt=Decimal("0"), lt=Decimal("50"))
    pool_fee_bps: int = Field(default=30, ge=0, le=1000)
    allow_regulated_extensions: bool = Field(
        default=False,
        description="If false (default), Token-2022 transferHook/permanentDelegate/pausable/transferFee/nonTransferable triggers NO_EVIDENCE.",
    )
    require_direct_usdc_pool: bool = Field(
        default=True,
        description="If true (default), PASS requires a verified direct USDC mint pool (EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v).",
    )
    simulate_missing_price: bool = Field(
        default=False,
        description="Guardrail test flag: strips the CoinGecko reference price to prove fail-closed behavior.",
    )
    lang: Literal["en", "es"] = Field(default="en")

    @field_validator("mint")
    @classmethod
    def clean_mint(cls, value: str) -> str:
        return _validate_base58_mint(value)


class CompareRequest(BaseModel):
    mints: list[str] = Field(..., min_length=2, max_length=4)
    amount_usd: Decimal = Field(default=Decimal("1000.00"), gt=Decimal("0"), le=Decimal("10000000"))
    max_impact_pct: Decimal = Field(default=Decimal("2.00"), gt=Decimal("0"), lt=Decimal("50"))
    allow_regulated_extensions: bool = Field(default=False)
    require_direct_usdc_pool: bool = Field(default=True)
    lang: Literal["en", "es"] = Field(default="en")

    @field_validator("mints")
    @classmethod
    def clean_mints(cls, values: list[str]) -> list[str]:
        return [_validate_base58_mint(v) for v in values]


class PoolSnapshot(BaseModel):
    pool_address: str
    pool_name: str
    dex: str
    quote_symbol: str
    quote_mint: str = ""
    is_verified_usdc_pool: bool = False
    is_concentrated_liquidity: bool = False
    reserve_in_usd: Decimal
    base_token_price_usd: Decimal | None
    volume_24h_usd: Decimal | None = None
    data_source: str
    fetched_at_utc: str
    upstream_timestamp_utc: str | None = None


class OnchainMintState(BaseModel):
    mint: str
    exists: bool
    slot: int | None
    rpc_endpoint: str
    token_program: str | None = None
    is_token_2022: bool = False
    decimals: int | None = None
    supply_raw: str | None = None
    mint_authority: str | None = None
    freeze_authority: str | None = None
    extensions: list[str] = Field(default_factory=list)
    blocking_extensions: list[str] = Field(default_factory=list)
    error: str | None = None


class SimulationNumbers(BaseModel):
    amount_usd: str
    pool_reserve_usd: str
    effective_side_depth_usd: str
    pool_fee_bps: int
    estimated_price_impact_pct: str
    estimated_total_cost_pct: str
    estimated_output_usd: str
    max_safe_exit_usd: str
    max_impact_pct: str
    formula: str


class AuditReceipt(BaseModel):
    receipt_id: str
    receipt_sha256: str
    audited_at_utc: str
    mint: str
    symbol: str
    name: str
    verdict: Verdict
    verdict_reasons: list[str]
    risk_flags: list[str]
    allow_regulated_extensions: bool
    simulated_price_drop: bool
    market_pool: PoolSnapshot | None
    candidate_pools_count: int
    onchain: OnchainMintState
    simulation: SimulationNumbers | None
    agent_memo: str
    memo_grounded_verified: bool
    attribution: str = "Data provided by CoinGecko (https://www.coingecko.com/en/api)"


class AgentToolDecision(BaseModel):
    allow_autonomous_execution: bool
    verdict: Verdict
    mint: str
    symbol: str
    amount_usd: str
    max_safe_exit_usd: str | None
    estimated_price_impact_pct: str | None
    solana_slot: int | None
    blocking_reasons: list[str]
    risk_flags: list[str]
    receipt_id: str
    receipt_sha256: str
    summary: str
    model_assumption: str = "single_pool_constant_product_estimate"
    attribution: str = "Data provided by CoinGecko (https://www.coingecko.com/en/api)"

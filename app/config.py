from __future__ import annotations

import os
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class Settings:
    coingecko_pro_api_key: str
    solana_rpc_url: str
    default_max_impact_pct: Decimal
    default_pool_fee_bps: int
    max_quote_age_seconds: int
    http_timeout_seconds: float


def load_settings() -> Settings:
    return Settings(
        coingecko_pro_api_key=os.getenv("COINGECKO_PRO_API_KEY", "").strip(),
        solana_rpc_url=os.getenv(
            "SOLANA_RPC_URL", "https://api.mainnet-beta.solana.com"
        ).strip(),
        default_max_impact_pct=Decimal(os.getenv("DEFAULT_MAX_IMPACT_PCT", "2.00")),
        default_pool_fee_bps=int(os.getenv("DEFAULT_POOL_FEE_BPS", "30")),
        max_quote_age_seconds=int(os.getenv("MAX_QUOTE_AGE_SECONDS", "600")),
        http_timeout_seconds=float(os.getenv("HTTP_TIMEOUT_SECONDS", "12")),
    )

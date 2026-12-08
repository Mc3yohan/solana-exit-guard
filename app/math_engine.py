from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP, ROUND_UP

from app.schemas import OnchainMintState, PoolSnapshot, SimulationNumbers, Verdict

HUNDRED = Decimal("100")
TEN_THOUSAND = Decimal("10000")
TWO = Decimal("2")
ZERO = Decimal("0")

SPL_TOKEN_PROGRAM_ID = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN_2022_PROGRAM_ID = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
ALLOWED_TOKEN_PROGRAMS = frozenset({SPL_TOKEN_PROGRAM_ID, TOKEN_2022_PROGRAM_ID})

BLOCKING_TOKEN_2022_EXTENSIONS = frozenset(
    {
        "transferHook",
        "permanentDelegate",
        "pausableConfig",
        "transferFeeConfig",
        "defaultAccountState",
        "scaledUiAmountConfig",
        "nonTransferable",
    }
)

FORMULA_TEXT = (
    "Constant-product AMM single-pool estimate: "
    "R = reserve_in_usd / 2; "
    "X_net = amount_usd * (1 - fee_bps/10000); "
    "Y = (R * X_net) / (R + X_net); "
    "price_impact_pct = (X_net / (R + X_net)) * 100; "
    "max_safe_exit_usd = (m / ((1 - m) * (1 - fee))) * R"
)


def quant_usd(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def quant_usd_down(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.01"), rounding=ROUND_DOWN)


def quant_pct_down(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.01"), rounding=ROUND_DOWN)


def quant_pct_up(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.01"), rounding=ROUND_UP)


def simulate_constant_product_exit_exact(
    amount_usd: Decimal,
    pool_reserve_usd: Decimal,
    max_impact_pct: Decimal,
    pool_fee_bps: int,
) -> tuple[SimulationNumbers, Decimal, Decimal]:
    if not amount_usd.is_finite() or amount_usd <= ZERO:
        raise ValueError("amount_usd must be finite and positive")
    if not pool_reserve_usd.is_finite() or pool_reserve_usd <= ZERO:
        raise ValueError("pool_reserve_usd must be finite and positive")
    if not max_impact_pct.is_finite() or max_impact_pct <= ZERO or max_impact_pct >= HUNDRED:
        raise ValueError("max_impact_pct must be finite and strictly between 0 and 100")
    if pool_fee_bps < 0 or pool_fee_bps >= 10000:
        raise ValueError("pool_fee_bps must be in [0, 9999]")

    effective_cap_pct = quant_pct_down(max_impact_pct)
    if effective_cap_pct <= ZERO:
        raise ValueError("max_impact_pct must be at least 0.01%")

    side_depth = pool_reserve_usd / TWO
    fee_rate = Decimal(pool_fee_bps) / TEN_THOUSAND
    net_factor = Decimal("1") - fee_rate
    x_net = amount_usd * net_factor

    output_usd = (side_depth * x_net) / (side_depth + x_net)
    price_impact_pct = (x_net / (side_depth + x_net)) * HUNDRED
    total_cost_pct = ((amount_usd - output_usd) / amount_usd) * HUNDRED

    m = effective_cap_pct / HUNDRED
    max_safe_x = (m / ((Decimal("1") - m) * net_factor)) * side_depth

    sim = SimulationNumbers(
        amount_usd=str(quant_usd(amount_usd)),
        pool_reserve_usd=str(quant_usd(pool_reserve_usd)),
        effective_side_depth_usd=str(quant_usd(side_depth)),
        pool_fee_bps=pool_fee_bps,
        estimated_price_impact_pct=str(quant_pct_up(price_impact_pct)),
        estimated_total_cost_pct=str(quant_pct_up(total_cost_pct)),
        estimated_output_usd=str(quant_usd_down(output_usd)),
        max_safe_exit_usd=str(quant_usd_down(max_safe_x)),
        max_impact_pct=str(effective_cap_pct),
        formula=FORMULA_TEXT,
    )
    return sim, price_impact_pct, effective_cap_pct


def simulate_constant_product_exit(
    amount_usd: Decimal,
    pool_reserve_usd: Decimal,
    max_impact_pct: Decimal,
    pool_fee_bps: int,
) -> SimulationNumbers:
    sim, _, _ = simulate_constant_product_exit_exact(
        amount_usd=amount_usd,
        pool_reserve_usd=pool_reserve_usd,
        max_impact_pct=max_impact_pct,
        pool_fee_bps=pool_fee_bps,
    )
    return sim


def evaluate_guardrails(
    *,
    amount_usd: Decimal,
    max_impact_pct: Decimal,
    pool_fee_bps: int,
    pool: PoolSnapshot | None,
    onchain: OnchainMintState,
    allow_regulated_extensions: bool,
    max_quote_age_seconds: int,
    require_direct_usdc_pool: bool = True,
    now_utc: datetime | None = None,
) -> tuple[Verdict, list[str], list[str], SimulationNumbers | None]:
    now = now_utc or datetime.now(timezone.utc)
    reasons: list[str] = []
    risk_flags: list[str] = []

    if onchain.mint_authority:
        risk_flags.append(f"Active mintAuthority: {onchain.mint_authority}")
    if onchain.freeze_authority:
        risk_flags.append(f"Active freezeAuthority: {onchain.freeze_authority}")
    if onchain.is_token_2022:
        risk_flags.append("Uses Solana Token-2022 program")
    for ext in onchain.blocking_extensions:
        risk_flags.append(f"Token-2022 restriction extension detected: {ext}")

    # 1. Fail-closed on Solana RPC mint verification & owner program validation
    if (
        not onchain.exists
        or onchain.slot is None
        or onchain.decimals is None
        or isinstance(onchain.decimals, bool)
        or onchain.token_program not in ALLOWED_TOKEN_PROGRAMS
    ):
        reasons.append(
            onchain.error
            or "Solana RPC could not verify SPL/Token-2022 mint owner, decimals, and slot."
        )
        return Verdict.NO_EVIDENCE, reasons, risk_flags, None

    # 2. Fail-closed on missing pool or missing/non-finite CoinGecko reference price
    if pool is None:
        reasons.append("No active Solana DEX pool found via CoinGecko Onchain API.")
        return Verdict.NO_EVIDENCE, reasons, risk_flags, None

    if (
        pool.base_token_price_usd is None
        or not pool.base_token_price_usd.is_finite()
        or pool.base_token_price_usd <= ZERO
    ):
        reasons.append(
            "Missing or non-positive CoinGecko reference price; guardrail refuses to estimate exit."
        )
        return Verdict.NO_EVIDENCE, reasons, risk_flags, None

    if not pool.reserve_in_usd.is_finite() or pool.reserve_in_usd <= ZERO:
        reasons.append("Reported pool reserve_in_usd is zero, non-finite, or missing.")
        return Verdict.NO_EVIDENCE, reasons, risk_flags, None

    # 3. Fail-closed on stale observation or upstream timestamp
    ts_raw = pool.upstream_timestamp_utc or pool.fetched_at_utc
    if not pool.upstream_timestamp_utc:
        risk_flags.append(
            "Freshness bounded by local fetch timestamp (upstream CoinGecko pool payload omits per-pool updated_at)."
        )
    try:
        fetched_dt = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
        if fetched_dt.tzinfo is None:
            reasons.append("Timezone-naive quote timestamp rejected; guardrail requires UTC-aware timestamp.")
            return Verdict.NO_EVIDENCE, reasons, risk_flags, None
        age_seconds = (now - fetched_dt).total_seconds()
    except (ValueError, TypeError):
        reasons.append("Unparseable quote timestamp; guardrail refuses stale/unverified data.")
        return Verdict.NO_EVIDENCE, reasons, risk_flags, None

    if age_seconds > max_quote_age_seconds or age_seconds < -60:
        reasons.append(
            f"Quote timestamp age ({int(age_seconds)}s) exceeds freshness window ({max_quote_age_seconds}s)."
        )
        return Verdict.NO_EVIDENCE, reasons, risk_flags, None

    # 4. Fail-closed on non-verified USDC exit pool when direct USDC exit is required
    if not pool.is_verified_usdc_pool:
        risk_flags.append(
            f"Pool quote asset ({pool.quote_symbol}) is not the verified Solana USDC mint."
        )
        if require_direct_usdc_pool:
            reasons.append(
                f"No direct verified USDC pool found (selected pool quotes {pool.quote_symbol}); "
                "guardrail refuses to authorize a USDC exit without verified direct route."
            )
            return Verdict.NO_EVIDENCE, reasons, risk_flags, None

    if pool.is_concentrated_liquidity:
        risk_flags.append(
            f"DEX '{pool.dex}' uses concentrated liquidity; constant-product TVL/2 estimate does not read active tick depth."
        )

    # 5. Fail-closed on unverified Token-2022 transfer restrictions unless explicitly allowed
    if onchain.blocking_extensions and not allow_regulated_extensions:
        ext_list = ", ".join(onchain.blocking_extensions)
        reasons.append(
            f"Token-2022 extensions require explicit compliance verification before autonomous exit: {ext_list}."
        )
        return Verdict.NO_EVIDENCE, reasons, risk_flags, None

    # 6. Deterministic Decimal AMM exit impact calculation (unrounded comparison vs floored 2dp cap)
    sim, raw_impact_pct, effective_cap_pct = simulate_constant_product_exit_exact(
        amount_usd=amount_usd,
        pool_reserve_usd=pool.reserve_in_usd,
        max_impact_pct=max_impact_pct,
        pool_fee_bps=pool_fee_bps,
    )

    if raw_impact_pct > effective_cap_pct:
        reasons.append(
            f"Estimated price impact ({sim.estimated_price_impact_pct}%) exceeds policy cap ({sim.max_impact_pct}%). "
            f"Max safe exit on this pool is ${sim.max_safe_exit_usd} USD."
        )
        return Verdict.EXCEEDS_THRESHOLD, reasons, risk_flags, sim

    reasons.append(
        f"Verified Solana slot {onchain.slot} and CoinGecko pool depth (${sim.pool_reserve_usd} USD). "
        f"Estimated price impact ({sim.estimated_price_impact_pct}%) stays within the {sim.max_impact_pct}% cap."
    )
    return Verdict.PASS, reasons, risk_flags, sim

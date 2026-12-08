from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from app.schemas import AuditReceipt, OnchainMintState, PoolSnapshot, SimulationNumbers, Verdict

NUM_TOKEN_RE = re.compile(r"\b\d+(?:\.\d+)?\b")


def compute_receipt_sha256(canonical_payload: dict[str, Any]) -> str:
    encoded = json.dumps(
        canonical_payload, sort_keys=True, separators=(",", ":"), default=str
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def build_grounded_memo(
    *,
    lang: str,
    symbol: str,
    verdict: Verdict,
    verdict_reasons: list[str],
    pool: PoolSnapshot | None,
    onchain: OnchainMintState,
    sim: SimulationNumbers | None,
) -> str:
    slot_str = str(onchain.slot) if onchain.slot is not None else "unavailable"

    if lang == "es":
        if verdict == Verdict.NO_EVIDENCE:
            return (
                f"DICTAMEN: SIN EVIDENCIA para {symbol} (slot Solana {slot_str}). "
                f"El guardrail bloquea el cálculo y no publica cifras de salida: {verdict_reasons[0]}"
            )
        assert sim is not None and pool is not None
        if verdict == Verdict.EXCEEDS_THRESHOLD:
            return (
                f"DICTAMEN: EXCEDE UMBRAL para {symbol} en {pool.pool_name} ({pool.dex}, slot {slot_str}). "
                f"Salir con ${sim.amount_usd} USD implica un impacto estimado de {sim.estimated_price_impact_pct}% "
                f"(límite {sim.max_impact_pct}%) sobre una liquidez reportada de ${sim.pool_reserve_usd} USD, "
                f"recibiendo ~${sim.estimated_output_usd} USD. Monto máximo seguro dentro del límite: ${sim.max_safe_exit_usd} USD."
            )
        return (
            f"DICTAMEN: PASA para {symbol} en {pool.pool_name} ({pool.dex}, slot {slot_str}). "
            f"Salir con ${sim.amount_usd} USD sobre liquidez de ${sim.pool_reserve_usd} USD genera un impacto estimado de "
            f"{sim.estimated_price_impact_pct}% (dentro del límite de {sim.max_impact_pct}%), "
            f"con retorno neto estimado de ${sim.estimated_output_usd} USD (salida máxima segura: ${sim.max_safe_exit_usd} USD)."
        )

    # Default English memo (strictly bound to verified receipt strings)
    if verdict == Verdict.NO_EVIDENCE:
        return (
            f"VERDICT: NO_EVIDENCE for {symbol} (Solana slot {slot_str}). "
            f"Guardrail halted estimation and refused to publish unverified exit figures: {verdict_reasons[0]}"
        )
    assert sim is not None and pool is not None
    if verdict == Verdict.EXCEEDS_THRESHOLD:
        return (
            f"VERDICT: EXCEEDS_THRESHOLD for {symbol} on {pool.pool_name} ({pool.dex}, slot {slot_str}). "
            f"Exiting ${sim.amount_usd} USD incurs an estimated {sim.estimated_price_impact_pct}% price impact "
            f"(policy cap {sim.max_impact_pct}%) against ${sim.pool_reserve_usd} USD pool liquidity, "
            f"yielding ~${sim.estimated_output_usd} USD net. Max safe exit within cap: ${sim.max_safe_exit_usd} USD."
        )
    return (
        f"VERDICT: PASS for {symbol} on {pool.pool_name} ({pool.dex}, slot {slot_str}). "
        f"Exiting ${sim.amount_usd} USD against ${sim.pool_reserve_usd} USD pool liquidity incurs an estimated "
        f"{sim.estimated_price_impact_pct}% price impact (within the {sim.max_impact_pct}% cap), "
        f"yielding ~${sim.estimated_output_usd} USD net (max safe exit: ${sim.max_safe_exit_usd} USD)."
    )


def verify_memo_grounding(memo: str, receipt_data: dict[str, Any]) -> bool:
    """Verifies that every numeric token appearing in the agent memo exists verbatim
    somewhere inside the deterministic receipt payload (preventing invented figures)."""
    receipt_blob = json.dumps(receipt_data, default=str)
    allowed_numbers = set(NUM_TOKEN_RE.findall(receipt_blob))
    memo_numbers = set(NUM_TOKEN_RE.findall(memo))
    return memo_numbers.issubset(allowed_numbers)

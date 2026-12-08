from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from app.schemas import PoolSnapshot

USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
CACHE_TTL_SECONDS = 60.0
MAX_CACHE_ENTRIES = 256
CONCENTRATED_DEX_MARKERS = ("clmm", "dlmm", "whirlpool", "meteora", "orca")


def _to_decimal(val: Any) -> Decimal | None:
    if val is None or val == "" or isinstance(val, (bool, dict, list)):
        return None
    try:
        dec = Decimal(str(val))
    except (InvalidOperation, ValueError):
        return None
    if not dec.is_finite():
        return None
    return dec


def _extract_mint_from_rel_id(rel_id: str) -> str:
    """GeckoTerminal / CoinGecko Onchain IDs look like 'solana_<MINT>'."""
    cleaned = rel_id.strip()
    if "_" in cleaned:
        return cleaned.split("_", 1)[1].strip()
    return cleaned


def _extract_quote_symbol(pool_name: str, quote_mint: str) -> str:
    if quote_mint == USDC_MINT:
        return "USDC"
    if "/" in pool_name:
        parts = [p.strip() for p in pool_name.split("/")]
        if len(parts) >= 2 and parts[1]:
            sym = parts[1].split()[0].upper()
            # Never mislabel a non-USDC mint as verified USDC
            if sym == "USDC":
                return "USDC (UNVERIFIED MINT)"
            return sym
    return "UNKNOWN"


def _is_concentrated_dex(dex_id: str) -> bool:
    low = dex_id.lower()
    return any(marker in low for marker in CONCENTRATED_DEX_MARKERS)


class CoinGeckoSolanaClient:
    """Fetches live Solana token metadata and DEX pool liquidity from CoinGecko Onchain API.

    Uses CoinGecko Analyst/Pro Onchain API when COINGECKO_PRO_API_KEY is present,
    and automatically falls back to CoinGecko's public GeckoTerminal v2 Onchain API
    so judges can run the project end-to-end without committing keys.
    """

    def __init__(
        self,
        pro_api_key: str = "",
        timeout_seconds: float = 12.0,
        cache_ttl_seconds: float = CACHE_TTL_SECONDS,
        max_cache_entries: int = MAX_CACHE_ENTRIES,
    ) -> None:
        self.pro_api_key = pro_api_key.strip()
        self.timeout_seconds = timeout_seconds
        self.cache_ttl_seconds = cache_ttl_seconds
        self.max_cache_entries = max(1, max_cache_entries)
        self._cache: OrderedDict[
            str, tuple[float, tuple[str, str, PoolSnapshot | None, int, str | None]]
        ] = OrderedDict()
        self._public_lock = asyncio.Lock()
        self._last_public_req_mono = 0.0

    async def _rate_limited_get(
        self, client: httpx.AsyncClient, url: str, params: dict[str, Any] | None = None
    ) -> httpx.Response:
        if self.pro_api_key:
            return await client.get(url, params=params)
        async with self._public_lock:
            now = time.monotonic()
            wait = 0.45 - (now - self._last_public_req_mono)
            if wait > 0:
                await asyncio.sleep(wait)
            resp = await client.get(url, params=params)
            self._last_public_req_mono = time.monotonic()
            if resp.status_code == 429:
                await asyncio.sleep(2.0)
                resp = await client.get(url, params=params)
                self._last_public_req_mono = time.monotonic()
            return resp

    @property
    def base_url(self) -> str:
        if self.pro_api_key:
            return "https://pro-api.coingecko.com/api/v3/onchain"
        return "https://api.geckoterminal.com/api/v2"

    @property
    def source_label(self) -> str:
        if self.pro_api_key:
            return "CoinGecko Pro/Analyst Onchain API"
        return "CoinGecko Onchain API (GeckoTerminal Public v2)"

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "User-Agent": "solana-exit-guard/1.0",
        }
        if self.pro_api_key:
            headers["x-cg-pro-api-key"] = self.pro_api_key
        return headers

    def _prune_expired(self, now_mono: float) -> None:
        expired = [
            k
            for k, (ts, _) in self._cache.items()
            if (now_mono - ts) >= self.cache_ttl_seconds
        ]
        for k in expired:
            self._cache.pop(k, None)

    def _cache_put(
        self,
        mint: str,
        now_mono: float,
        value: tuple[str, str, PoolSnapshot | None, int, str | None],
    ) -> None:
        self._prune_expired(now_mono)
        existing = self._cache.get(mint)
        if existing and existing[0] > now_mono:
            return
        self._cache[mint] = (now_mono, value)
        self._cache.move_to_end(mint)
        while len(self._cache) > self.max_cache_entries:
            self._cache.popitem(last=False)

    async def fetch_token_and_best_pool(
        self, mint: str
    ) -> tuple[str, str, PoolSnapshot | None, int, str | None]:
        """Returns (symbol, name, best_pool, total_pools_found, error_message)."""
        now_mono = time.monotonic()
        self._prune_expired(now_mono)
        cached = self._cache.get(mint)
        if cached and (now_mono - cached[0]) < self.cache_ttl_seconds:
            self._cache.move_to_end(mint)
            return cached[1]

        fetched_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        symbol = mint[:6]
        name = mint

        async with httpx.AsyncClient(
            timeout=self.timeout_seconds, headers=self._headers()
        ) as client:
            # Single-call token + pool discovery using include=base_token,quote_token (halves public RPM load)
            try:
                pools_resp = await self._rate_limited_get(
                    client,
                    f"{self.base_url}/networks/solana/tokens/{mint}/pools",
                    params={"page": 1, "include": "base_token,quote_token"},
                )
            except httpx.HTTPError as exc:
                return (
                    symbol,
                    name,
                    None,
                    0,
                    f"CoinGecko API network error ({type(exc).__name__}).",
                )

            if pools_resp.status_code == 429:
                return (
                    symbol,
                    name,
                    None,
                    0,
                    "CoinGecko API rate limit (HTTP 429); configure COINGECKO_PRO_API_KEY in .env for Analyst limits.",
                )
            if pools_resp.status_code >= 400:
                return (
                    symbol,
                    name,
                    None,
                    0,
                    f"CoinGecko API returned HTTP {pools_resp.status_code} for mint {mint}.",
                )

            try:
                payload = pools_resp.json()
            except ValueError:
                return symbol, name, None, 0, "CoinGecko API returned non-JSON response."

            if not isinstance(payload, dict):
                return symbol, name, None, 0, "CoinGecko API returned unexpected JSON root."

            included = payload.get("included")
            if isinstance(included, list):
                for inc in included:
                    if not isinstance(inc, dict) or inc.get("type") != "token":
                        continue
                    inc_attrs = inc.get("attributes")
                    if isinstance(inc_attrs, dict) and str(inc_attrs.get("address") or "") == mint:
                        symbol = str(inc_attrs.get("symbol") or symbol)
                        name = str(inc_attrs.get("name") or name)
                        break

            raw_pools = payload.get("data")
            if raw_pools is None:
                raw_pools = []
            if not isinstance(raw_pools, list):
                return symbol, name, None, 0, "CoinGecko API returned malformed pools list."

            if not raw_pools:
                res = (symbol, name, None, 0, None)
                self._cache_put(mint, time.monotonic(), res)
                return res

            candidates: list[PoolSnapshot] = []
            for item in raw_pools:
                if not isinstance(item, dict):
                    continue
                attrs = item.get("attributes")
                rels = item.get("relationships")
                if not isinstance(attrs, dict):
                    continue
                if not isinstance(rels, dict):
                    rels = {}

                reserve = _to_decimal(attrs.get("reserve_in_usd"))
                if reserve is None or reserve <= Decimal("0"):
                    continue

                pool_name = str(attrs.get("name") or "")
                base_rel = rels.get("base_token")
                quote_rel = rels.get("quote_token")
                dex_rel = rels.get("dex")

                base_id = (
                    str((base_rel.get("data") or {}).get("id") or "")
                    if isinstance(base_rel, dict) and isinstance(base_rel.get("data"), dict)
                    else ""
                )
                quote_id = (
                    str((quote_rel.get("data") or {}).get("id") or "")
                    if isinstance(quote_rel, dict) and isinstance(quote_rel.get("data"), dict)
                    else ""
                )
                dex_id = (
                    str((dex_rel.get("data") or {}).get("id") or "solana-dex")
                    if isinstance(dex_rel, dict) and isinstance(dex_rel.get("data"), dict)
                    else "solana-dex"
                )

                base_mint = _extract_mint_from_rel_id(base_id)
                quote_mint_raw = _extract_mint_from_rel_id(quote_id)

                if base_mint == mint:
                    price = _to_decimal(attrs.get("base_token_price_usd"))
                    counterparty_mint = quote_mint_raw
                elif quote_mint_raw == mint:
                    price = _to_decimal(attrs.get("quote_token_price_usd"))
                    counterparty_mint = base_mint
                else:
                    # Skip pools that do not explicitly reference the audited mint
                    continue

                is_verified_usdc = counterparty_mint == USDC_MINT
                quote_sym = _extract_quote_symbol(pool_name, counterparty_mint)

                vol_obj = attrs.get("volume_usd")
                vol_24h = (
                    _to_decimal(vol_obj.get("h24")) if isinstance(vol_obj, dict) else None
                )
                upstream_ts = attrs.get("pool_updated_at") or attrs.get("updated_at")
                upstream_ts_str = str(upstream_ts) if isinstance(upstream_ts, str) else None

                candidates.append(
                    PoolSnapshot(
                        pool_address=str(attrs.get("address") or item.get("id") or ""),
                        pool_name=pool_name,
                        dex=dex_id,
                        quote_symbol=quote_sym,
                        quote_mint=counterparty_mint,
                        is_verified_usdc_pool=is_verified_usdc,
                        is_concentrated_liquidity=_is_concentrated_dex(dex_id),
                        reserve_in_usd=reserve,
                        base_token_price_usd=price,
                        volume_24h_usd=vol_24h,
                        data_source=self.source_label,
                        fetched_at_utc=fetched_at,
                        upstream_timestamp_utc=upstream_ts_str,
                    )
                )

            if not candidates:
                res = (symbol, name, None, len(raw_pools), None)
                self._cache_put(mint, time.monotonic(), res)
                return res

            # Prefer deepest verified USDC-mint pool when present; otherwise deepest pool (flagged fail-closed if USDC required)
            usdc_pools = [c for c in candidates if c.is_verified_usdc_pool]
            if usdc_pools:
                chosen = max(usdc_pools, key=lambda c: c.reserve_in_usd)
            else:
                chosen = max(candidates, key=lambda c: c.reserve_in_usd)

            res = (symbol, name, chosen, len(candidates), None)
            self._cache_put(mint, time.monotonic(), res)
            return res

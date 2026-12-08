from __future__ import annotations

from urllib.parse import urlsplit

import httpx

from app.math_engine import (
    ALLOWED_TOKEN_PROGRAMS,
    BLOCKING_TOKEN_2022_EXTENSIONS,
    SPL_TOKEN_PROGRAM_ID,
    TOKEN_2022_PROGRAM_ID,
)
from app.schemas import OnchainMintState


def sanitize_rpc_url(raw_url: str) -> str:
    """Removes credentials, path API tokens, and query strings before logging or exposing an RPC URL."""
    try:
        parts = urlsplit(raw_url.strip())
        port = parts.port
    except ValueError:
        return "solana-rpc (redacted)"
    if not parts.scheme or not parts.hostname:
        return "solana-rpc (redacted)"
    host = parts.hostname
    if port:
        host = f"{host}:{port}"
    has_secret_suffix = bool(parts.query or (parts.path and parts.path != "/") or parts.username)
    suffix = "/[redacted]" if has_secret_suffix else ""
    return f"{parts.scheme}://{host}{suffix}"


class SolanaRpcClient:
    """Reads live Solana Mainnet mint state (slot, decimals, authorities, Token-2022 extensions)."""

    def __init__(self, rpc_url: str, timeout_seconds: float = 12.0) -> None:
        self.rpc_url = rpc_url
        self.public_rpc_label = sanitize_rpc_url(rpc_url)
        self.timeout_seconds = timeout_seconds

    async def inspect_mint(self, mint: str) -> OnchainMintState:
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "getAccountInfo",
            "params": [mint, {"encoding": "jsonParsed"}],
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                resp = await client.post(self.rpc_url, json=payload)
        except httpx.HTTPError as exc:
            return OnchainMintState(
                mint=mint,
                exists=False,
                slot=None,
                rpc_endpoint=self.public_rpc_label,
                error=f"Solana RPC connection error ({type(exc).__name__}).",
            )

        if resp.status_code >= 400:
            return OnchainMintState(
                mint=mint,
                exists=False,
                slot=None,
                rpc_endpoint=self.public_rpc_label,
                error=f"Solana RPC returned HTTP {resp.status_code}.",
            )

        try:
            body = resp.json()
        except ValueError:
            return OnchainMintState(
                mint=mint,
                exists=False,
                slot=None,
                rpc_endpoint=self.public_rpc_label,
                error="Solana RPC returned non-JSON response.",
            )

        if not isinstance(body, dict):
            return OnchainMintState(
                mint=mint,
                exists=False,
                slot=None,
                rpc_endpoint=self.public_rpc_label,
                error="Solana RPC returned unexpected JSON structure.",
            )

        if "error" in body and body["error"] is not None:
            raw_err = body["error"]
            err_code = raw_err.get("code") if isinstance(raw_err, dict) else None
            return OnchainMintState(
                mint=mint,
                exists=False,
                slot=None,
                rpc_endpoint=self.public_rpc_label,
                error=(
                    f"Solana RPC returned error code {err_code}."
                    if err_code is not None
                    else "Solana RPC returned an upstream error."
                ),
            )

        result = body.get("result")
        if not isinstance(result, dict):
            return OnchainMintState(
                mint=mint,
                exists=False,
                slot=None,
                rpc_endpoint=self.public_rpc_label,
                error="Solana RPC result object missing.",
            )

        context = result.get("context")
        raw_slot = context.get("slot") if isinstance(context, dict) else None
        slot = raw_slot if isinstance(raw_slot, int) and not isinstance(raw_slot, bool) else None

        value = result.get("value")
        if not isinstance(value, dict):
            return OnchainMintState(
                mint=mint,
                exists=False,
                slot=slot,
                rpc_endpoint=self.public_rpc_label,
                error="Mint account does not exist on Solana Mainnet.",
            )

        owner = value.get("owner")
        if not isinstance(owner, str) or owner not in ALLOWED_TOKEN_PROGRAMS:
            return OnchainMintState(
                mint=mint,
                exists=False,
                slot=slot,
                rpc_endpoint=self.public_rpc_label,
                token_program=str(owner) if owner is not None else None,
                error=(
                    f"Account owner '{owner}' is not a standard Solana Token program "
                    f"({SPL_TOKEN_PROGRAM_ID[:8]}... / {TOKEN_2022_PROGRAM_ID[:8]}...)."
                ),
            )

        data = value.get("data")
        if not isinstance(data, dict) or not isinstance(data.get("parsed"), dict):
            return OnchainMintState(
                mint=mint,
                exists=False,
                slot=slot,
                rpc_endpoint=self.public_rpc_label,
                token_program=owner,
                error="Account is not a parsed SPL/Token-2022 mint.",
            )

        parsed = data["parsed"]
        if parsed.get("type") != "mint":
            return OnchainMintState(
                mint=mint,
                exists=False,
                slot=slot,
                rpc_endpoint=self.public_rpc_label,
                token_program=owner,
                error=f"Account parsed type is '{parsed.get('type')}', expected 'mint'.",
            )

        info = parsed.get("info")
        if not isinstance(info, dict):
            return OnchainMintState(
                mint=mint,
                exists=False,
                slot=slot,
                rpc_endpoint=self.public_rpc_label,
                token_program=owner,
                error="Parsed mint info payload missing.",
            )

        raw_decimals = info.get("decimals")
        decimals = (
            raw_decimals
            if isinstance(raw_decimals, int) and not isinstance(raw_decimals, bool)
            else None
        )

        raw_exts = info.get("extensions")
        ext_names: list[str] = []
        if raw_exts is not None:
            if not isinstance(raw_exts, list):
                return OnchainMintState(
                    mint=mint,
                    exists=False,
                    slot=slot,
                    rpc_endpoint=self.public_rpc_label,
                    token_program=owner,
                    is_token_2022=(owner == TOKEN_2022_PROGRAM_ID),
                    error="Malformed Token-2022 extensions field in Solana RPC response.",
                )
            for ext in raw_exts:
                if not isinstance(ext, dict) or not isinstance(ext.get("extension"), str):
                    return OnchainMintState(
                        mint=mint,
                        exists=False,
                        slot=slot,
                        rpc_endpoint=self.public_rpc_label,
                        token_program=owner,
                        is_token_2022=(owner == TOKEN_2022_PROGRAM_ID),
                        error="Unparseable Token-2022 extension entry in Solana RPC response.",
                    )
                ext_names.append(ext["extension"])
        blocking = [e for e in ext_names if e in BLOCKING_TOKEN_2022_EXTENSIONS]

        return OnchainMintState(
            mint=mint,
            exists=True,
            slot=slot,
            rpc_endpoint=self.public_rpc_label,
            token_program=owner,
            is_token_2022=(owner == TOKEN_2022_PROGRAM_ID),
            decimals=decimals,
            supply_raw=str(info.get("supply")) if info.get("supply") is not None else None,
            mint_authority=(
                str(info["mintAuthority"]) if isinstance(info.get("mintAuthority"), str) else None
            ),
            freeze_authority=(
                str(info["freezeAuthority"]) if isinstance(info.get("freezeAuthority"), str) else None
            ),
            extensions=ext_names,
            blocking_extensions=blocking,
        )

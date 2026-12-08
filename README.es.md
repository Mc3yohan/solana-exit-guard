[English](README.md) | [Español](README.es.md)

# Solana Exit-Liquidity Guardrail Agent

[![CI](https://github.com/Mc3yohan/solana-exit-guard/actions/workflows/ci.yml/badge.svg)](https://github.com/Mc3yohan/solana-exit-guard/actions/workflows/ci.yml)

**¿Puede un agente de trading IA salir de `$1,000` en un token *long-tail* de Solana o una acción tokenizada hacia USDC con menos de `2.00%` de impacto de precio?**

`solana-exit-guard` es un agente determinista de auditoría de liquidez y seguridad pre-operación construido para el **Long Tail: CoinGecko API Hackathon on Solana (Track AI Agents)**. Combina profundidad real de pools Solana vía **CoinGecko Onchain API** con verificación en vivo en **Solana Mainnet JSON-RPC** y aritmética de punto fijo `Decimal` en Python para emitir un recibo JSON descargable con digest determinista `SHA-256` (`PASS`, `EXCEEDS_THRESHOLD` o bloqueo fail-closed `NO_EVIDENCE`).

Cada token numérico del dictamen es validado automáticamente contra el recibo canónico (`verify_memo_grounding`), y la comparación contra el límite de impacto utiliza el `Decimal` exacto sin redondear antes de formatear.

---

## Cómo se usa CoinGecko API
- Descubre pools y precios de referencia en vivo para tokens SPL y acciones tokenizadas (`NVDAx`) mediante `/networks/solana/tokens/{mint}` y `/networks/solana/tokens/{mint}/pools`.
- Soporta clave **CoinGecko Analyst/Pro** (`COINGECKO_PRO_API_KEY` en `.env`) y hace fallback automático al endpoint público CoinGecko GeckoTerminal v2 con caché TTL de 60 segundos para que cualquier juez pueda probarlo en segundos sin comprometer claves.
- Atribución explícita en UI, API y recibos JSON: `Data provided by CoinGecko (https://www.coingecko.com/en/api)`.

## Cómo se usa Solana
- Consulta `getAccountInfo` (`jsonParsed`) en **Solana Mainnet RPC** registrando el `slot` exacto, validando el programa propietario (`SPL Token` o `Token-2022`), decimales, `mintAuthority` y `freezeAuthority`. Las URLs de RPC con API keys se enmascaran automáticamente en `/api/health`, recibos y errores.
- Decodifica extensiones reales de **Token-2022** (`transferHook`, `permanentDelegate`, `pausableConfig`, `transferFeeConfig`, `defaultAccountState`, `scaledUiAmountConfig`, `nonTransferable`) y bloquea en modo fail-closed (`NO_EVIDENCE`) hasta recibir autorización explícita.

## Ejecución Rápida
```bash
cp .env.example .env
pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Pruebas automatizadas:
```bash
python -m unittest discover -s tests -v
```

## Nota de Alcance
- La simulación utiliza un modelo de producto constante de un solo pool en `Decimal` (no modela ticks concentrados CLMM/DLMM ni ruteo multi-salto). La fórmula exacta, el pool, el `slot` y la huella SHA-256 quedan registrados en cada recibo descargable.

**Atribución:** Datos de mercado provistos por [CoinGecko](https://www.coingecko.com/en/api). Licencia: [MIT](LICENSE).

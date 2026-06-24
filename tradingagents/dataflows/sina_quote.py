"""Sina public quote fallbacks for US and Hong Kong stocks.

These endpoints require no API key and are lightweight quote-only sources.
They are used by the verification snapshot as near-current public quote
fallbacks when Tencent returns empty data.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import requests

from .symbol_utils import NoMarketDataError, normalize_symbol
from .utils import public_data_timeout


_CN_TZ = ZoneInfo("Asia/Shanghai")
_HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Accept": "text/plain,*/*",
    "Referer": "https://finance.sina.com.cn/",
}


def _numeric(value: Any) -> float | None:
    try:
        if value in (None, "", "--", "-"):
            return None
        return float(str(value).replace(",", "").strip())
    except Exception:
        return None


def _payload_from_text(text: str, symbol: str, canonical: str) -> list[str]:
    cleaned = str(text or "").strip()
    if '=""' in cleaned or '"' not in cleaned:
        raise NoMarketDataError(symbol, canonical, "Sina quote returned empty data")
    payload = cleaned.split('"', 2)[1]
    parts = [part.strip() for part in payload.split(",")]
    if not parts or all(not part for part in parts):
        raise NoMarketDataError(symbol, canonical, "Sina quote returned empty payload")
    return parts


def _response_text(url: str) -> str:
    response = requests.get(url, headers=_HEADERS, timeout=public_data_timeout(5.0))
    response.encoding = getattr(response, "apparent_encoding", None) or "gbk"
    response.raise_for_status()
    return response.text


def _canonical_us_symbol(symbol: str) -> str:
    canonical = normalize_symbol(symbol).upper()
    if any(sep in canonical for sep in (".", "-", "=", "^")):
        raise NoMarketDataError(symbol, canonical, "Sina US quote only supports simple US tickers")
    return canonical


def _canonical_hk_symbol(symbol: str) -> str:
    canonical = normalize_symbol(symbol).upper()
    if not canonical.endswith(".HK"):
        raise NoMarketDataError(symbol, canonical, "Sina HK quote only supports .HK symbols")
    code = canonical[:-3]
    if not code.isdigit():
        raise NoMarketDataError(symbol, canonical, "Sina HK symbol must be numeric")
    return f"{code.zfill(5)}.HK"


def fetch_sina_us_quote(symbol: str) -> dict:
    """Return a free Sina public quote for a simple US stock ticker."""
    canonical = _canonical_us_symbol(symbol)
    parts = _payload_from_text(
        _response_text(f"https://hq.sinajs.cn/list=gb_{canonical.lower()}"),
        symbol,
        canonical,
    )
    if len(parts) < 8:
        raise NoMarketDataError(symbol, canonical, "Sina US quote returned malformed data")
    price = _numeric(parts[1])
    if price is None:
        raise NoMarketDataError(symbol, canonical, "Sina US quote has no price")
    return {
        "source": "sina_us",
        "symbol": canonical,
        "name": parts[0],
        "price": price,
        "previous_close": None,
        "open": _numeric(parts[5] if len(parts) > 5 else None),
        "high": _numeric(parts[6] if len(parts) > 6 else None),
        "low": _numeric(parts[7] if len(parts) > 7 else None),
        "volume": _numeric(parts[10] if len(parts) > 10 else None),
        "amount": _numeric(parts[12] if len(parts) > 12 else None),
        "currency": "USD",
        "quote_time": parts[3] if len(parts) > 3 else "",
        "retrieved_at": datetime.now(_CN_TZ),
        "delay_note": "Sina public US quote (free, no API key)",
    }


def fetch_sina_hk_quote(symbol: str) -> dict:
    """Return a free Sina public quote for a Hong Kong stock."""
    canonical = _canonical_hk_symbol(symbol)
    code = canonical[:-3]
    parts = _payload_from_text(
        _response_text(f"https://hq.sinajs.cn/list=hk{code}"),
        symbol,
        canonical,
    )
    if len(parts) < 19:
        raise NoMarketDataError(symbol, canonical, "Sina HK quote returned malformed data")
    price = _numeric(parts[6])
    if price is None:
        raise NoMarketDataError(symbol, canonical, "Sina HK quote has no price")
    quote_time = None
    try:
        quote_time = datetime.strptime(f"{parts[17]} {parts[18]}", "%Y/%m/%d %H:%M").replace(tzinfo=_CN_TZ)
    except Exception:
        quote_time = f"{parts[17]} {parts[18]}".strip()
    return {
        "source": "sina_hk",
        "symbol": canonical,
        "name": parts[1] or parts[0],
        "price": price,
        "previous_close": _numeric(parts[3]),
        "open": _numeric(parts[2]),
        "high": _numeric(parts[4]),
        "low": _numeric(parts[5]),
        "volume": _numeric(parts[12]),
        "amount": _numeric(parts[11]),
        "currency": "HKD",
        "quote_time": quote_time,
        "retrieved_at": datetime.now(_CN_TZ),
        "delay_note": "Sina public HK quote (free, no API key)",
    }

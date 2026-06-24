"""Binance public market-data fallback.

This module intentionally uses only unauthenticated public REST endpoints. It
does not create exchange clients, does not read account state, and cannot place
orders. It covers spot candles plus a small futures microstructure snapshot
useful for crypto research.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Any

import pandas as pd
import requests

from .symbol_utils import NoMarketDataError, normalize_symbol
from .utils import public_data_timeout


_SPOT_BASES = (
    "https://data-api.binance.vision",
    "https://api.binance.us",
    "https://api.binance.com",
    "https://api1.binance.com",
    "https://api2.binance.com",
    "https://api3.binance.com",
)
_FUTURES_BASES = (
    "https://fapi.binance.com",
    "https://fapi1.binance.com",
    "https://fapi2.binance.com",
    "https://fapi3.binance.com",
)
_INTERVAL_MAP = {
    "1m": "1m",
    "5m": "5m",
    "15m": "15m",
    "30m": "30m",
    "1H": "1h",
    "4H": "4h",
    "1D": "1d",
}


def _binance_symbol(symbol: str) -> str:
    canonical = normalize_symbol(symbol).upper().replace("/", "-")
    if canonical.endswith("-USD"):
        canonical = canonical[:-4] + "-USDT"
    if "-" in canonical:
        base, quote = canonical.split("-", 1)
        if quote not in {"USDT", "USDC", "BTC", "ETH", "BNB"}:
            raise NoMarketDataError(symbol, canonical, "Binance public fallback only supports common crypto pairs")
        return f"{base}{quote}"
    if canonical.endswith(("USDT", "USDC", "BTC", "ETH", "BNB")):
        return canonical
    raise NoMarketDataError(symbol, canonical, "Binance public fallback expects crypto symbols such as BTC-USDT")


def _get_json(base_urls: tuple[str, ...], path: str, params: dict[str, Any]) -> Any:
    last_error: Exception | None = None
    for base_url in base_urls:
        try:
            response = requests.get(base_url + path, params=params, timeout=public_data_timeout())
            response.raise_for_status()
            return response.json()
        except Exception as exc:
            last_error = exc
            continue
    if last_error:
        raise last_error
    raise RuntimeError("no Binance endpoint available")


def fetch_binance_ohlcv(symbol: str, start_date: str, end_date: str, interval: str = "1D") -> pd.DataFrame:
    binance_symbol = _binance_symbol(symbol)
    timeframe = _INTERVAL_MAP.get(interval, "1d")
    start_ms = int(pd.Timestamp(start_date).timestamp() * 1000)
    end_ms = int((pd.Timestamp(end_date) + pd.Timedelta(days=1)).timestamp() * 1000)
    rows: list[list] = []
    cursor = start_ms
    for _ in range(200):
        payload = _get_json(
            _SPOT_BASES,
            "/api/v3/klines",
            {
                "symbol": binance_symbol,
                "interval": timeframe,
                "startTime": cursor,
                "endTime": end_ms,
                "limit": 1000,
            },
        )
        if not payload:
            break
        rows.extend(payload)
        last_open = int(payload[-1][0])
        next_cursor = last_open + 1
        if next_cursor >= end_ms or len(payload) < 1000:
            break
        if next_cursor <= cursor:
            break
        cursor = next_cursor
    if not rows:
        raise NoMarketDataError(symbol, binance_symbol, "Binance returned no candles")
    frame = pd.DataFrame(
        rows,
        columns=[
            "open_time",
            "Open",
            "High",
            "Low",
            "Close",
            "Volume",
            "close_time",
            "quote_asset_volume",
            "number_of_trades",
            "taker_buy_base_volume",
            "taker_buy_quote_volume",
            "ignore",
        ],
    )
    frame["Date"] = pd.to_datetime(frame["open_time"].astype("int64"), unit="ms")
    for column in ("Open", "High", "Low", "Close", "Volume"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame = frame[(frame["Date"] >= pd.Timestamp(start_ms, unit="ms")) & (frame["Date"] < pd.Timestamp(end_ms, unit="ms"))]
    frame = frame.dropna(subset=["Date", "Close"]).sort_values("Date")
    frame["Adj Close"] = frame["Close"]
    if frame.empty:
        raise NoMarketDataError(symbol, binance_symbol, "Binance returned no usable candles")
    frame.attrs["source"] = "binance_public"
    return frame[["Date", "Open", "High", "Low", "Close", "Adj Close", "Volume"]]


def _float_or_none(value) -> float | None:
    try:
        if value in (None, "", "--", "-"):
            return None
        return float(value)
    except Exception:
        return None


def fetch_binance_quote(symbol: str) -> dict:
    """Return the latest free Binance public spot ticker for a crypto pair."""
    binance_symbol = _binance_symbol(symbol)
    payload = _get_json(_SPOT_BASES, "/api/v3/ticker/24hr", {"symbol": binance_symbol})
    if not isinstance(payload, dict):
        raise NoMarketDataError(symbol, binance_symbol, "Binance ticker returned malformed data")
    price = _float_or_none(payload.get("lastPrice"))
    if price is None:
        raise NoMarketDataError(symbol, binance_symbol, "Binance ticker has no last price")
    quote_time = None
    try:
        quote_time = datetime.fromtimestamp(int(payload.get("closeTime")) / 1000, tz=timezone.utc)
    except Exception:
        quote_time = datetime.now(timezone.utc)
    return {
        "source": "binance_public",
        "symbol": binance_symbol,
        "price": price,
        "previous_close": _float_or_none(payload.get("prevClosePrice")),
        "open": _float_or_none(payload.get("openPrice")),
        "high": _float_or_none(payload.get("highPrice")),
        "low": _float_or_none(payload.get("lowPrice")),
        "volume": _float_or_none(payload.get("volume")),
        "amount": _float_or_none(payload.get("quoteVolume")),
        "currency": binance_symbol,
        "quote_time": quote_time,
        "retrieved_at": datetime.now(timezone.utc),
        "delay_note": "Binance public 24hr ticker",
    }


def get_binance_data_online(
    symbol: Annotated[str, "crypto ticker such as BTC-USD or BTC-USDT"],
    start_date: Annotated[str, "Start date in yyyy-mm-dd format"],
    end_date: Annotated[str, "End date in yyyy-mm-dd format"],
) -> str:
    datetime.strptime(start_date, "%Y-%m-%d")
    datetime.strptime(end_date, "%Y-%m-%d")
    data = fetch_binance_ohlcv(symbol, start_date, end_date)
    header = (
        f"# Crypto OHLCV data for {_binance_symbol(symbol)}\n"
        f"# Source: Binance public spot klines; requested range: {start_date} to {end_date}\n\n"
    )
    return header + data.to_csv(index=False)


def get_binance_futures_microstructure(symbol: str, limit: int = 20) -> str:
    """Return free Binance USD-M futures funding/open-interest data."""
    binance_symbol = _binance_symbol(symbol)
    sections: list[str] = [f"# Binance public futures microstructure for {binance_symbol}"]
    errors: list[str] = []
    has_data = False
    try:
        open_interest = _get_json(_FUTURES_BASES, "/fapi/v1/openInterest", {"symbol": binance_symbol})
        has_data = True
        sections.append(
            "## Open interest\n"
            + "\n".join(
                f"- {key}: {value}" for key, value in open_interest.items() if key in {"symbol", "openInterest", "time"}
            )
        )
    except Exception as exc:
        errors.append(f"open interest unavailable: {exc}")
    try:
        funding = _get_json(
            _FUTURES_BASES,
            "/fapi/v1/fundingRate",
            {"symbol": binance_symbol, "limit": max(1, min(int(limit or 20), 100))},
        )
        frame = pd.DataFrame(funding)
        if not frame.empty:
            has_data = True
            if "fundingTime" in frame.columns:
                frame["fundingTime"] = pd.to_datetime(frame["fundingTime"].astype("int64"), unit="ms")
            sections.append("## Funding rate history\n" + frame.tail(20).to_csv(index=False))
    except Exception as exc:
        errors.append(f"funding rate unavailable: {exc}")
    if errors:
        sections.append("## Missing fields\n" + "\n".join(f"- {item}" for item in errors))
    if not has_data:
        raise NoMarketDataError(symbol, binance_symbol, "; ".join(errors) or "no Binance futures microstructure")
    return "\n\n".join(sections)

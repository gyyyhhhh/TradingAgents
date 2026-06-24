"""OKX public crypto candle fallback.

Adapted from Vibe-Trading's OKX loader. It uses OKX V5 public REST candles and
requires no API key. This is market-data only; it does not add trading support.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Annotated

import pandas as pd
import requests

from .symbol_utils import NoMarketDataError, normalize_symbol
from .utils import public_data_timeout


_API_BASE_URL = "https://www.okx.com/api/v5"
_CANDLES_URL = f"{_API_BASE_URL}/market/candles"
_TICKER_URL = f"{_API_BASE_URL}/market/ticker"
_MAX_PER_PAGE = 300


def _okx_inst_id(symbol: str) -> str:
    canonical = normalize_symbol(symbol).upper()
    value = canonical.replace("/", "-")
    if value.endswith("-USD"):
        value = value[:-4] + "-USDT"
    if "-" not in value:
        raise NoMarketDataError(symbol, canonical, "OKX fallback expects crypto symbols such as BTC-USDT")
    base, quote = value.split("-", 1)
    if quote not in {"USDT", "USDC", "USD", "BTC", "ETH"}:
        raise NoMarketDataError(symbol, canonical, "OKX fallback only supports common crypto pairs")
    return f"{base}-{quote}"


def _okx_swap_id(symbol: str) -> str:
    inst_id = _okx_inst_id(symbol)
    if inst_id.endswith("-USD"):
        inst_id = inst_id[:-4] + "-USDT"
    if not inst_id.endswith("-SWAP"):
        inst_id = inst_id + "-SWAP"
    return inst_id


def fetch_okx_ohlcv(symbol: str, start_date: str, end_date: str, interval: str = "1D") -> pd.DataFrame:
    inst_id = _okx_inst_id(symbol)
    if interval not in {"1m", "5m", "15m", "30m", "1H", "4H", "1D"}:
        interval = "1D"
    start_ts = int(pd.Timestamp(start_date).timestamp() * 1000)
    end_ts = int((pd.Timestamp(end_date) + pd.Timedelta(days=1)).timestamp() * 1000)
    max_pages = 200 if interval in {"1m", "5m"} else 50 if interval in {"15m", "30m"} else 20
    after = str(end_ts)
    rows: list[list] = []
    deadline = time.monotonic() + max(10.0, public_data_timeout() * 3)
    for _ in range(max_pages):
        if time.monotonic() > deadline:
            break
        response = requests.get(
            _CANDLES_URL,
            params={"instId": inst_id, "bar": interval, "limit": str(_MAX_PER_PAGE), "after": after},
            timeout=public_data_timeout(),
        )
        response.raise_for_status()
        payload = response.json()
        page = payload.get("data") or []
        if payload.get("code") != "0" or not page:
            break
        confirmed = [row for row in page if len(row) >= 9 and row[8] == "1"]
        rows.extend(confirmed)
        oldest_ts = int(page[-1][0])
        if oldest_ts <= start_ts or len(page) < _MAX_PER_PAGE:
            break
        after = str(oldest_ts)
    if not rows:
        raise NoMarketDataError(symbol, inst_id, "OKX returned no candles")
    frame = pd.DataFrame(
        rows,
        columns=["ts", "Open", "High", "Low", "Close", "vol", "volCcy", "volCcyQuote", "confirm"],
    )
    frame["Date"] = pd.to_datetime(frame["ts"].astype("int64"), unit="ms")
    for column in ("Open", "High", "Low", "Close", "vol"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame["Volume"] = frame["vol"].fillna(0)
    frame = frame[(frame["Date"] >= pd.Timestamp(start_ts, unit="ms")) & (frame["Date"] < pd.Timestamp(end_ts, unit="ms"))]
    frame = frame.dropna(subset=["Date", "Close"]).sort_values("Date")
    frame["Adj Close"] = frame["Close"]
    if frame.empty:
        raise NoMarketDataError(symbol, inst_id, "OKX returned no usable candles")
    frame.attrs["source"] = "okx"
    return frame[["Date", "Open", "High", "Low", "Close", "Adj Close", "Volume"]]


def _float_or_none(value) -> float | None:
    try:
        if value in (None, "", "--", "-"):
            return None
        return float(value)
    except Exception:
        return None


def fetch_okx_ticker(symbol: str) -> dict:
    """Return the latest free OKX public ticker for a crypto pair."""
    inst_id = _okx_inst_id(symbol)
    response = requests.get(
        _TICKER_URL,
        params={"instId": inst_id},
        timeout=public_data_timeout(),
    )
    response.raise_for_status()
    payload = response.json()
    rows = payload.get("data") or []
    if payload.get("code") != "0" or not rows:
        raise NoMarketDataError(symbol, inst_id, "OKX returned no ticker")
    row = rows[0]
    price = _float_or_none(row.get("last"))
    if price is None:
        raise NoMarketDataError(symbol, inst_id, "OKX ticker has no last price")
    quote_time = None
    try:
        quote_time = datetime.fromtimestamp(int(row.get("ts")) / 1000, tz=timezone.utc)
    except Exception:
        quote_time = datetime.now(timezone.utc)
    return {
        "source": "okx",
        "symbol": inst_id,
        "price": price,
        "open": _float_or_none(row.get("open24h")),
        "high": _float_or_none(row.get("high24h")),
        "low": _float_or_none(row.get("low24h")),
        "volume": _float_or_none(row.get("vol24h")),
        "amount": _float_or_none(row.get("volCcy24h")),
        "currency": inst_id.split("-", 1)[1] if "-" in inst_id else "",
        "quote_time": quote_time,
        "retrieved_at": datetime.now(timezone.utc),
        "delay_note": "OKX public ticker",
    }


def get_okx_data_online(
    symbol: Annotated[str, "crypto ticker such as BTC-USD or BTC-USDT"],
    start_date: Annotated[str, "Start date in yyyy-mm-dd format"],
    end_date: Annotated[str, "End date in yyyy-mm-dd format"],
) -> str:
    datetime.strptime(start_date, "%Y-%m-%d")
    datetime.strptime(end_date, "%Y-%m-%d")
    data = fetch_okx_ohlcv(symbol, start_date, end_date)
    header = (
        f"# Crypto OHLCV data for {_okx_inst_id(symbol)}\n"
        f"# Source: OKX public market candles; requested range: {start_date} to {end_date}\n\n"
    )
    return header + data.to_csv(index=False)


def get_okx_microstructure(symbol: str, limit: int = 20) -> str:
    """Return free OKX swap open-interest and funding-rate data."""
    inst_id = _okx_swap_id(symbol)
    sections: list[str] = [f"# OKX public swap microstructure for {inst_id}"]
    errors: list[str] = []
    has_data = False
    try:
        response = requests.get(
            f"{_API_BASE_URL}/public/open-interest",
            params={"instType": "SWAP", "instId": inst_id},
            timeout=public_data_timeout(),
        )
        response.raise_for_status()
        payload = response.json()
        rows = payload.get("data") or []
        if rows:
            has_data = True
            frame = pd.DataFrame(rows)
            if "ts" in frame.columns:
                frame["ts"] = pd.to_datetime(frame["ts"].astype("int64"), unit="ms")
            sections.append("## Open interest\n" + frame.to_csv(index=False))
    except Exception as exc:
        errors.append(f"open interest unavailable: {exc}")
    try:
        response = requests.get(
            f"{_API_BASE_URL}/public/funding-rate-history",
            params={"instId": inst_id, "limit": str(max(1, min(int(limit or 20), 100)))},
            timeout=public_data_timeout(),
        )
        response.raise_for_status()
        payload = response.json()
        rows = payload.get("data") or []
        if rows:
            has_data = True
            frame = pd.DataFrame(rows)
            if "fundingTime" in frame.columns:
                frame["fundingTime"] = pd.to_datetime(frame["fundingTime"].astype("int64"), unit="ms")
            sections.append("## Funding rate history\n" + frame.to_csv(index=False))
    except Exception as exc:
        errors.append(f"funding rate unavailable: {exc}")
    if errors:
        sections.append("## Missing fields\n" + "\n".join(f"- {item}" for item in errors))
    if not has_data:
        raise NoMarketDataError(symbol, inst_id, "; ".join(errors) or "no OKX microstructure")
    return "\n\n".join(sections)

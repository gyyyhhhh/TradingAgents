"""Tencent Finance free A-share OHLCV fallback.

Adapted from Vibe-Trading's Tencent loader. It uses Tencent's public
``web.ifzq.gtimg.cn`` endpoint and requires no API key.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Annotated
from urllib.request import Request, urlopen

import pandas as pd

from .symbol_utils import NoMarketDataError, is_a_share_symbol, normalize_a_share_symbol
from .utils import public_data_timeout


_BASE_URL = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"


def _tencent_symbol(symbol: str) -> str:
    canonical = normalize_a_share_symbol(symbol)
    if not is_a_share_symbol(canonical) or canonical.endswith(".BJ"):
        raise NoMarketDataError(symbol, canonical, "Tencent A-share endpoint supports SH/SZ only")
    code, suffix = canonical.split(".", 1)
    if suffix == "SS":
        return f"sh{code}"
    if suffix == "SZ":
        return f"sz{code}"
    raise NoMarketDataError(symbol, canonical, "Tencent A-share endpoint supports SH/SZ only")


def fetch_tencent_a_share_ohlcv(symbol: str, start_date: str, end_date: str) -> pd.DataFrame:
    canonical = normalize_a_share_symbol(symbol)
    tencent_code = _tencent_symbol(canonical)
    url = f"{_BASE_URL}?param={tencent_code},day,{start_date},{end_date},500,qfq"
    request = Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Referer": "https://web.ifzq.gtimg.cn/",
        },
    )
    with urlopen(request, timeout=public_data_timeout()) as response:
        payload = response.read().decode("utf-8")
    data = json.loads(payload)
    stock_data = data.get("data") or {}
    stock_key = next(iter(stock_data), None)
    if not stock_key:
        raise NoMarketDataError(symbol, canonical, "Tencent returned no symbol data")
    klines = stock_data[stock_key].get("qfqday") or stock_data[stock_key].get("day") or []
    rows: list[dict] = []
    for row in klines:
        if len(row) < 6:
            continue
        rows.append(
            {
                "Date": row[0],
                "Open": row[1],
                "Close": row[2],
                "High": row[3],
                "Low": row[4],
                "Volume": row[5],
            }
        )
    if not rows:
        raise NoMarketDataError(symbol, canonical, "Tencent returned no OHLCV rows")
    frame = pd.DataFrame(rows)
    frame["Date"] = pd.to_datetime(frame["Date"], errors="coerce")
    for column in ("Open", "High", "Low", "Close", "Volume"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame = frame.dropna(subset=["Date", "Close"]).sort_values("Date")
    frame["Adj Close"] = frame["Close"]
    if frame.empty:
        raise NoMarketDataError(symbol, canonical, "Tencent returned no usable OHLCV rows")
    frame.attrs["source"] = "tencent"
    return frame[["Date", "Open", "High", "Low", "Close", "Adj Close", "Volume"]]


def get_tencent_a_share_data_online(
    symbol: Annotated[str, "A-share ticker"],
    start_date: Annotated[str, "Start date in yyyy-mm-dd format"],
    end_date: Annotated[str, "End date in yyyy-mm-dd format"],
) -> str:
    datetime.strptime(start_date, "%Y-%m-%d")
    datetime.strptime(end_date, "%Y-%m-%d")
    data = fetch_tencent_a_share_ohlcv(symbol, start_date, end_date)
    header = (
        f"# A-share OHLCV data for {normalize_a_share_symbol(symbol)}\n"
        f"# Source: Tencent Finance public fqkline endpoint; requested range: {start_date} to {end_date}\n\n"
    )
    return header + data.to_csv(index=False)

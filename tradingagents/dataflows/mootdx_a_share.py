"""mootdx / Tongdaxin free A-share OHLCV fallback.

Adapted from Vibe-Trading's mootdx loader. It talks to public Tongdaxin TCP
servers and needs no API key. The dependency is optional; if ``mootdx`` is not
installed the caller can fall through to the next source.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

import pandas as pd

from .symbol_utils import NoMarketDataError, is_a_share_symbol, normalize_a_share_symbol


def _mootdx_symbol(symbol: str) -> tuple[str, str]:
    canonical = normalize_a_share_symbol(symbol)
    if not is_a_share_symbol(canonical) or canonical.endswith(".BJ"):
        raise NoMarketDataError(symbol, canonical, "mootdx standard endpoint supports SH/SZ only")
    return canonical, canonical.split(".", 1)[0]


def fetch_mootdx_a_share_ohlcv(symbol: str, start_date: str, end_date: str) -> pd.DataFrame:
    canonical, plain = _mootdx_symbol(symbol)
    try:
        from mootdx.quotes import Quotes
    except ModuleNotFoundError as exc:
        raise NoMarketDataError(symbol, canonical, "mootdx package is not installed") from exc

    client = Quotes.factory(market="std")
    frame = client.get_k_data(code=plain, start_date=start_date, end_date=end_date)
    if frame is None or frame.empty:
        raise NoMarketDataError(symbol, canonical, "mootdx returned no rows")
    data = frame.rename(columns={"date": "Date", "vol": "Volume"}).copy()
    if "Date" not in data.columns:
        data["Date"] = data.index
    data["Date"] = pd.to_datetime(data["Date"], errors="coerce")
    for column in ("open", "high", "low", "close", "Volume"):
        if column in data.columns:
            data[column] = pd.to_numeric(data[column], errors="coerce")
    data = data.rename(columns={"open": "Open", "high": "High", "low": "Low", "close": "Close"})
    data = data.dropna(subset=["Date", "Close"]).sort_values("Date")
    data["Adj Close"] = data["Close"]
    if data.empty:
        raise NoMarketDataError(symbol, canonical, "mootdx returned no usable rows")
    data.attrs["source"] = "mootdx"
    return data[["Date", "Open", "High", "Low", "Close", "Adj Close", "Volume"]]


def get_mootdx_a_share_data_online(
    symbol: Annotated[str, "A-share ticker"],
    start_date: Annotated[str, "Start date in yyyy-mm-dd format"],
    end_date: Annotated[str, "End date in yyyy-mm-dd format"],
) -> str:
    datetime.strptime(start_date, "%Y-%m-%d")
    datetime.strptime(end_date, "%Y-%m-%d")
    data = fetch_mootdx_a_share_ohlcv(symbol, start_date, end_date)
    header = (
        f"# A-share OHLCV data for {normalize_a_share_symbol(symbol)}\n"
        f"# Source: mootdx/Tongdaxin free TCP protocol; requested range: {start_date} to {end_date}\n\n"
    )
    return header + data.to_csv(index=False)

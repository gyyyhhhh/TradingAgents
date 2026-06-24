"""BaoStock free A-share OHLCV fallback.

Adapted from Vibe-Trading's BaoStock loader. BaoStock uses a no-auth TCP
protocol, which makes it a useful backup when public HTTP sources are blocked.
The dependency is optional: if ``baostock`` is not installed this module raises
``NoMarketDataError`` so the router can continue to the next free source.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

import pandas as pd

from .symbol_utils import NoMarketDataError, is_a_share_symbol, normalize_a_share_symbol


def _baostock_code(symbol: str) -> tuple[str, str]:
    canonical = normalize_a_share_symbol(symbol)
    if not is_a_share_symbol(canonical) or canonical.endswith(".BJ"):
        raise NoMarketDataError(symbol, canonical, "BaoStock supports SH/SZ A-shares only")
    code, suffix = canonical.split(".", 1)
    if suffix == "SS":
        return canonical, f"sh.{code}"
    if suffix == "SZ":
        return canonical, f"sz.{code}"
    raise NoMarketDataError(symbol, canonical, "BaoStock supports SH/SZ A-shares only")


def fetch_baostock_a_share_ohlcv(symbol: str, start_date: str, end_date: str) -> pd.DataFrame:
    canonical, bs_code = _baostock_code(symbol)
    try:
        import baostock as bs
    except ModuleNotFoundError as exc:
        raise NoMarketDataError(symbol, canonical, "BaoStock package is not installed") from exc

    login = bs.login()
    if login.error_code != "0":
        raise NoMarketDataError(symbol, canonical, f"BaoStock login failed: {login.error_msg}")
    try:
        result = bs.query_history_k_data_plus(
            bs_code,
            "date,open,high,low,close,volume,amount",
            start_date=start_date,
            end_date=end_date,
            frequency="d",
            adjustflag="2",
        )
        if result.error_code != "0":
            raise NoMarketDataError(symbol, canonical, f"BaoStock query failed: {result.error_msg}")
        rows = []
        while result.next():
            rows.append(result.get_row_data())
    finally:
        bs.logout()

    if not rows:
        raise NoMarketDataError(symbol, canonical, "BaoStock returned no rows")
    frame = pd.DataFrame(rows, columns=["Date", "Open", "High", "Low", "Close", "Volume", "Amount"])
    frame["Date"] = pd.to_datetime(frame["Date"], errors="coerce")
    for column in ("Open", "High", "Low", "Close", "Volume", "Amount"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame = frame.dropna(subset=["Date", "Close"]).sort_values("Date")
    frame["Adj Close"] = frame["Close"]
    if frame.empty:
        raise NoMarketDataError(symbol, canonical, "BaoStock returned no usable rows")
    frame.attrs["source"] = "baostock"
    return frame[["Date", "Open", "High", "Low", "Close", "Adj Close", "Volume"]]


def get_baostock_a_share_data_online(
    symbol: Annotated[str, "A-share ticker"],
    start_date: Annotated[str, "Start date in yyyy-mm-dd format"],
    end_date: Annotated[str, "End date in yyyy-mm-dd format"],
) -> str:
    datetime.strptime(start_date, "%Y-%m-%d")
    datetime.strptime(end_date, "%Y-%m-%d")
    data = fetch_baostock_a_share_ohlcv(symbol, start_date, end_date)
    header = (
        f"# A-share OHLCV data for {normalize_a_share_symbol(symbol)}\n"
        f"# Source: BaoStock free TCP protocol; requested range: {start_date} to {end_date}\n\n"
    )
    return header + data.to_csv(index=False)

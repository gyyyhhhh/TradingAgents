from datetime import datetime
from typing import Annotated

import pandas as pd
import requests

from .symbol_utils import NoMarketDataError, normalize_symbol
from .utils import public_data_timeout


def _stooq_symbol(symbol: str) -> str:
    canonical = normalize_symbol(symbol).upper()
    if any(sep in canonical for sep in (".", "-", "=", "^")):
        raise NoMarketDataError(symbol, canonical, "Stooq fallback only supports simple US tickers")
    return f"{canonical.lower()}.us"


def fetch_stooq_ohlcv(symbol: str, start_date: str, end_date: str) -> pd.DataFrame:
    canonical = normalize_symbol(symbol).upper()
    stooq_symbol = _stooq_symbol(symbol)
    params = {
        "s": stooq_symbol,
        "i": "d",
        "d1": start_date.replace("-", ""),
        "d2": end_date.replace("-", ""),
    }
    response = requests.get("https://stooq.com/q/d/l/", params=params, timeout=public_data_timeout(5.0))
    response.raise_for_status()

    from io import StringIO

    data = pd.read_csv(StringIO(response.text))
    if data.empty or "Close" not in data.columns:
        raise NoMarketDataError(symbol, canonical, "Stooq returned no rows")

    data["Date"] = pd.to_datetime(data["Date"], errors="coerce")
    data = data.dropna(subset=["Date"])
    for col in ("Open", "High", "Low", "Close", "Volume"):
        data[col] = pd.to_numeric(data[col], errors="coerce")
    data = data.dropna(subset=["Close"])
    data[["Open", "High", "Low", "Close"]] = data[["Open", "High", "Low", "Close"]].round(2)
    data["Adj Close"] = data["Close"]

    if data.empty:
        raise NoMarketDataError(symbol, canonical, "Stooq returned no usable rows")

    return data[["Date", "Open", "High", "Low", "Close", "Adj Close", "Volume"]]


def get_stooq_data_online(
    symbol: Annotated[str, "ticker symbol of the company"],
    start_date: Annotated[str, "Start date in yyyy-mm-dd format"],
    end_date: Annotated[str, "End date in yyyy-mm-dd format"],
):
    datetime.strptime(start_date, "%Y-%m-%d")
    datetime.strptime(end_date, "%Y-%m-%d")

    data = fetch_stooq_ohlcv(symbol, start_date, end_date)
    csv_string = data.to_csv(index=False)
    header = f"# Stock data for {normalize_symbol(symbol).upper()} from {start_date} to {end_date}\n"
    header += f"# Source: Stooq fallback\n"
    header += f"# Total records: {len(data)}\n"
    header += f"# Data retrieved on: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n"
    return header + csv_string

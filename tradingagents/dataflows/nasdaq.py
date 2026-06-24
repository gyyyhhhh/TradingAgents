from datetime import datetime
from typing import Annotated

import pandas as pd
import requests

from .symbol_utils import NoMarketDataError, normalize_symbol
from .utils import public_data_timeout


_HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://www.nasdaq.com",
    "Referer": "https://www.nasdaq.com/",
}


def _clean_number(value):
    if value is None:
        return None
    cleaned = str(value).replace("$", "").replace(",", "").strip()
    if cleaned in {"", "-", "--", "N/A", "n/a", "NA", "na"}:
        return None
    return float(cleaned)


def fetch_nasdaq_ohlcv(symbol: str, start_date: str, end_date: str) -> pd.DataFrame:
    canonical = normalize_symbol(symbol).upper()
    if any(sep in canonical for sep in (".", "-", "=", "^")):
        raise NoMarketDataError(symbol, canonical, "Nasdaq fallback only supports simple US tickers")

    url = f"https://api.nasdaq.com/api/quote/{canonical}/historical"
    last_error = None
    for assetclass in ("stocks", "etf"):
        try:
            response = requests.get(
                url,
                params={
                    "assetclass": assetclass,
                    "fromdate": start_date,
                    "todate": end_date,
                    "limit": "9999",
                },
                headers=_HEADERS,
                timeout=public_data_timeout(5.0),
            )
            response.raise_for_status()
            payload = response.json()
            rows = (((payload.get("data") or {}).get("tradesTable") or {}).get("rows") or [])
            if not rows:
                continue

            data = pd.DataFrame(rows)
            data["Date"] = pd.to_datetime(data["date"], format="%m/%d/%Y", errors="coerce")
            data["Open"] = data["open"].map(_clean_number)
            data["High"] = data["high"].map(_clean_number)
            data["Low"] = data["low"].map(_clean_number)
            data["Close"] = data["close"].map(_clean_number)
            data["Volume"] = data["volume"].map(_clean_number).astype("Int64")
            data = data.dropna(subset=["Date", "Close"]).sort_values("Date")
            data["Adj Close"] = data["Close"]
            if data.empty:
                continue
            return data[["Date", "Open", "High", "Low", "Close", "Adj Close", "Volume"]]
        except Exception as exc:
            last_error = exc

    if last_error is not None:
        raise last_error
    raise NoMarketDataError(symbol, canonical, "Nasdaq returned no rows")


def get_nasdaq_data_online(
    symbol: Annotated[str, "ticker symbol of the company"],
    start_date: Annotated[str, "Start date in yyyy-mm-dd format"],
    end_date: Annotated[str, "End date in yyyy-mm-dd format"],
):
    datetime.strptime(start_date, "%Y-%m-%d")
    datetime.strptime(end_date, "%Y-%m-%d")

    data = fetch_nasdaq_ohlcv(symbol, start_date, end_date)
    csv_string = data.to_csv(index=False)
    header = f"# Stock data for {normalize_symbol(symbol).upper()} from {start_date} to {end_date}\n"
    header += "# Source: Nasdaq fallback\n"
    header += f"# Total records: {len(data)}\n"
    header += f"# Data retrieved on: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n"
    return header + csv_string


def _fetch_quote_payload(symbol: str, endpoint: str) -> dict:
    canonical = normalize_symbol(symbol).upper()
    if any(sep in canonical for sep in (".", "-", "=", "^")):
        raise NoMarketDataError(symbol, canonical, "Nasdaq quote fallback only supports simple US tickers")

    url = f"https://api.nasdaq.com/api/quote/{canonical}/{endpoint}"
    last_error = None
    for assetclass in ("stocks", "etf"):
        try:
            response = requests.get(
                url,
                params={"assetclass": assetclass},
                headers=_HEADERS,
                timeout=public_data_timeout(5.0),
            )
            if response.status_code == 404:
                continue
            response.raise_for_status()
            data = response.json().get("data") or {}
            if data:
                return data
        except Exception as exc:
            last_error = exc

    if last_error is not None:
        raise last_error
    raise NoMarketDataError(symbol, canonical, f"Nasdaq {endpoint} returned no data")


def _summary_value(summary_data: dict, label: str):
    wanted = label.strip().lower()
    for item in summary_data.values():
        if not isinstance(item, dict):
            continue
        if str(item.get("label") or "").strip().lower() == wanted:
            return item.get("value")
    return None


def fetch_nasdaq_quote(symbol: str) -> dict:
    """Return the latest Nasdaq public quote summary for a US stock/ETF."""
    canonical = normalize_symbol(symbol).upper()
    info = _fetch_quote_payload(canonical, "info")
    summary = _fetch_quote_payload(canonical, "summary")
    primary = info.get("primaryData") or {}
    summary_data = summary.get("summaryData") or {}
    price = _clean_number(primary.get("lastSalePrice"))
    if price is None:
        raise NoMarketDataError(symbol, canonical, "Nasdaq quote has no last sale price")
    return {
        "source": "nasdaq",
        "symbol": canonical,
        "name": info.get("companyName") or canonical,
        "price": price,
        "previous_close": _clean_number(_summary_value(summary_data, "Previous Close")),
        "open": _clean_number(_summary_value(summary_data, "Today's Open")),
        "high": None,
        "low": None,
        "volume": _clean_number(primary.get("volume") or _summary_value(summary_data, "Share Volume")),
        "amount": None,
        "currency": "USD",
        "quote_time": primary.get("lastTradeTimestamp"),
        "retrieved_at": datetime.now(),
        "delay_note": "Nasdaq public quote summary/info API (free, no API key)",
    }


def get_nasdaq_fundamentals(ticker: str, curr_date: str = None) -> str:
    canonical = normalize_symbol(ticker).upper()
    info = _fetch_quote_payload(canonical, "info")
    summary = _fetch_quote_payload(canonical, "summary")
    summary_data = summary.get("summaryData") or {}

    lines = [
        f"# Nasdaq quote fundamentals for {info.get('companyName') or canonical} ({canonical})",
        "Source: Nasdaq public quote summary/info API (free, no API key)",
        f"Exchange: {info.get('exchange', 'N/A')}",
        f"Asset Class: {info.get('assetClass') or summary.get('assetClass') or 'N/A'}",
    ]

    primary = info.get("primaryData") or {}
    for label, value in (
        ("Last Sale Price", primary.get("lastSalePrice")),
        ("Net Change", primary.get("netChange")),
        ("Percentage Change", primary.get("percentageChange")),
        ("Last Trade Timestamp", primary.get("lastTradeTimestamp")),
        ("Volume", primary.get("volume")),
    ):
        if value not in (None, "", "N/A"):
            lines.append(f"{label}: {value}")

    usable = 0
    for item in summary_data.values():
        if not isinstance(item, dict):
            continue
        label = item.get("label")
        value = item.get("value")
        if label and value not in (None, "", "N/A"):
            lines.append(f"{label}: {value}")
            usable += 1

    if usable < 3:
        raise NoMarketDataError(ticker, canonical, "not enough Nasdaq summary fields")
    return "\n".join(lines)


def get_nasdaq_fundamental_proxy(ticker: str, freq: str = "quarterly", curr_date: str = None):
    return (
        get_nasdaq_fundamentals(ticker, curr_date)
        + "\n\nNote: Full issuer financial statements were not available from the free "
        "fallback sources for this instrument; Nasdaq quote summary/profile data is "
        "provided instead."
    )

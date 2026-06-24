"""Tencent public Hong Kong quote/K-line fallback.

This endpoint needs no API key and provides delayed HKEX quotes plus recent
daily K-line data. It is a better default for Hong Kong stocks than yfinance
because it avoids the frequent Yahoo 429 path.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any
from zoneinfo import ZoneInfo

import pandas as pd
import requests

from .symbol_utils import NoMarketDataError, normalize_symbol
from .utils import public_data_timeout


_CN_TZ = ZoneInfo("Asia/Shanghai")
_HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Accept": "application/json,text/plain,*/*",
    "Referer": "https://finance.qq.com/",
}


def _canonical_hk_symbol(symbol: str) -> str:
    canonical = normalize_symbol(symbol).upper()
    if not canonical.endswith(".HK"):
        raise NoMarketDataError(symbol, canonical, "Tencent HK fallback only supports .HK symbols")
    code = canonical[:-3]
    if not code.isdigit():
        raise NoMarketDataError(symbol, canonical, "Tencent HK symbol must be numeric")
    return f"{code.zfill(5)}.HK"


def _tencent_hk_symbol(symbol: str) -> str:
    return f"hk{_canonical_hk_symbol(symbol)[:-3]}"


def _numeric(value: Any) -> float | None:
    try:
        if value in (None, "", "--", "-"):
            return None
        return float(str(value).replace(",", "").strip())
    except Exception:
        return None


def _date_in_range(date_value: str, start_date: str, end_date: str) -> bool:
    date = pd.to_datetime(date_value, errors="coerce")
    start = pd.to_datetime(start_date, errors="coerce")
    end = pd.to_datetime(end_date, errors="coerce")
    if pd.isna(date) or pd.isna(start) or pd.isna(end):
        return False
    return bool(start.date() <= date.date() <= end.date())


def _parse_quote_time(value: str | None) -> datetime:
    if value:
        for fmt in ("%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
            try:
                return datetime.strptime(value, fmt).replace(tzinfo=_CN_TZ)
            except Exception:
                continue
    return datetime.now(_CN_TZ)


def fetch_tencent_hk_quote(symbol: str) -> dict[str, Any]:
    canonical = _canonical_hk_symbol(symbol)
    tencent_symbol = _tencent_hk_symbol(canonical)
    response = requests.get(
        f"https://qt.gtimg.cn/q={tencent_symbol}",
        headers=_HEADERS,
        timeout=public_data_timeout(5.0),
    )
    response.encoding = response.apparent_encoding or "gbk"
    response.raise_for_status()
    text = response.text.strip()
    if '=""' in text or "~" not in text:
        raise NoMarketDataError(symbol, canonical, "Tencent HK quote returned empty data")
    payload = text.split('"', 2)[1]
    parts = payload.split("~")
    if len(parts) < 36:
        raise NoMarketDataError(symbol, canonical, "Tencent HK quote returned malformed data")

    quote_time = _parse_quote_time(parts[30] if len(parts) > 30 else None)
    price = _numeric(parts[3] if len(parts) > 3 else None)
    if price is None:
        raise NoMarketDataError(symbol, canonical, "Tencent HK quote has no price")
    return {
        "source": "tencent_hk",
        "symbol": canonical,
        "name": parts[47] if len(parts) > 47 and parts[47] else parts[1],
        "price": price,
        "previous_close": _numeric(parts[4] if len(parts) > 4 else None),
        "open": _numeric(parts[5] if len(parts) > 5 else None),
        "high": _numeric(parts[34] if len(parts) > 34 else None),
        "low": _numeric(parts[35] if len(parts) > 35 else None),
        "volume": _numeric(parts[6] if len(parts) > 6 else None),
        "amount": _numeric(parts[38] if len(parts) > 38 else None),
        "currency": parts[85] if len(parts) > 85 and parts[85] else "HKD",
        "quote_time": quote_time,
        "retrieved_at": datetime.now(_CN_TZ),
        "delay_note": parts[0] if parts else "delay",
    }


def fetch_tencent_hk_ohlcv(symbol: str, start_date: str, end_date: str) -> pd.DataFrame:
    canonical = _canonical_hk_symbol(symbol)
    request_symbol = _tencent_hk_symbol(canonical)
    rows: list[list[Any]] = []
    try:
        response = requests.get(
            "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
            params={"param": f"{request_symbol},day,,,320,qfq"},
            headers=_HEADERS,
            timeout=public_data_timeout(5.0),
        )
        response.raise_for_status()
        payload = response.json()
        data = ((payload.get("data") or {}).get(request_symbol) or {}).get("day") or []
        rows = [row for row in data if row and _date_in_range(str(row[0]), start_date, end_date)]
    except Exception:
        rows = []

    parsed_rows = []
    for row in rows:
        if len(row) < 6:
            continue
        parsed_rows.append(
            {
                "Date": row[0],
                "Open": _numeric(row[1]),
                "Close": _numeric(row[2]),
                "High": _numeric(row[3]),
                "Low": _numeric(row[4]),
                "Volume": _numeric(row[5]),
            }
        )

    if not parsed_rows:
        quote = fetch_tencent_hk_quote(canonical)
        quote_date = quote["quote_time"].date().isoformat()
        if _date_in_range(quote_date, start_date, end_date):
            parsed_rows.append(
                {
                    "Date": quote_date,
                    "Open": quote.get("open") or quote["price"],
                    "High": quote.get("high") or quote["price"],
                    "Low": quote.get("low") or quote["price"],
                    "Close": quote["price"],
                    "Volume": quote.get("volume") or 0,
                }
            )

    data = pd.DataFrame(parsed_rows)
    if data.empty:
        raise NoMarketDataError(symbol, canonical, "Tencent HK returned no rows in requested range")
    data["Date"] = pd.to_datetime(data["Date"], errors="coerce")
    data = data.dropna(subset=["Date", "Close"]).sort_values("Date")
    for col in ("Open", "High", "Low", "Close", "Volume"):
        data[col] = pd.to_numeric(data[col], errors="coerce")
    data = data.dropna(subset=["Close"])
    if data.empty:
        raise NoMarketDataError(symbol, canonical, "Tencent HK returned no usable rows")
    data["Adj Close"] = data["Close"]
    data.attrs["source"] = "tencent_hk"
    return data[["Date", "Open", "High", "Low", "Close", "Adj Close", "Volume"]]


def get_tencent_hk_data_online(
    symbol: Annotated[str, "ticker symbol of the company"],
    start_date: Annotated[str, "Start date in yyyy-mm-dd format"],
    end_date: Annotated[str, "End date in yyyy-mm-dd format"],
) -> str:
    datetime.strptime(start_date, "%Y-%m-%d")
    datetime.strptime(end_date, "%Y-%m-%d")

    data = fetch_tencent_hk_ohlcv(symbol, start_date, end_date)
    header = f"# Stock data for {_canonical_hk_symbol(symbol)} from {start_date} to {end_date}\n"
    header += "# Source: Tencent HK public quote/K-line fallback (free, delayed, no API key)\n"
    header += f"# Total records: {len(data)}\n"
    header += f"# Data retrieved on: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n"
    return header + data.to_csv(index=False)

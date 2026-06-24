"""Free A-share data vendor with multi-source fallback.

The implementation is intentionally conservative: it uses only free public
sources exposed through AKShare, Tonghuashun, plus direct Sina/Tencent quote endpoints, tags
every response with source/fallback notes, and raises ``NoMarketDataError`` when
all sources fail so agents do not invent missing values.
"""

from __future__ import annotations

import io
import math
import time
from datetime import datetime, timedelta
from functools import lru_cache
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
import requests
from stockstats import wrap

from .baostock_a_share import fetch_baostock_a_share_ohlcv
from .mootdx_a_share import fetch_mootdx_a_share_ohlcv
from .symbol_utils import (
    NoMarketDataError,
    is_a_share_symbol,
    normalize_a_share_symbol,
)
from .tencent_a_share import fetch_tencent_a_share_ohlcv
from .utils import public_data_timeout


_CN_TZ = ZoneInfo("Asia/Shanghai")
_REALTIME_TTL_SECONDS = 45
_PRICE_DIFF_WARN_THRESHOLD = 0.005
_QUOTE_SOURCE_PRIORITY = {
    "sina": 0,
    "tencent": 1,
    "eastmoney": 2,
    "tonghuashun_fund_flow": 3,
}
_realtime_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_quote_source_cooldowns: dict[str, float] = {}
_ohlcv_source_cooldowns: dict[str, tuple[float, str]] = {}


def _quote_source_cooldown_seconds() -> int:
    import os

    raw = os.environ.get("TRADINGAGENTS_A_SHARE_QUOTE_COOLDOWN_SECONDS", "180")
    try:
        return max(0, int(raw))
    except ValueError:
        return 180


def _ohlcv_source_cooldown_seconds() -> int:
    import os

    raw = os.environ.get("TRADINGAGENTS_A_SHARE_OHLCV_SOURCE_COOLDOWN_SECONDS", "600")
    try:
        return max(0, int(raw))
    except ValueError:
        return 600


def _min_direct_quote_sources() -> int:
    import os

    raw = os.environ.get("TRADINGAGENTS_A_SHARE_MIN_DIRECT_QUOTE_SOURCES", "2")
    try:
        return max(1, int(raw))
    except ValueError:
        return 2


def _heavy_quote_backup_only() -> bool:
    import os

    raw = os.environ.get("TRADINGAGENTS_A_SHARE_HEAVY_QUOTE_BACKUP_ONLY", "1")
    return raw.strip().lower() not in {"0", "false", "no", "off"}


def _heavy_quote_sources_enabled() -> bool:
    import os

    raw = os.environ.get("TRADINGAGENTS_A_SHARE_ENABLE_HEAVY_QUOTE_SOURCES", "0")
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _clear_quote_source_cooldowns() -> None:
    """Test helper: clear in-memory realtime quote source cooldowns."""
    _quote_source_cooldowns.clear()


def _clear_ohlcv_source_cooldowns() -> None:
    """Test helper: clear in-memory A-share OHLCV source cooldowns."""
    _ohlcv_source_cooldowns.clear()


def _quote_source_in_cooldown(source: str) -> bool:
    until = _quote_source_cooldowns.get(source)
    if until is None:
        return False
    if until <= time.time():
        _quote_source_cooldowns.pop(source, None)
        return False
    return True


def _ohlcv_source_cooldown(source: str) -> tuple[int, str] | None:
    value = _ohlcv_source_cooldowns.get(source)
    if value is None:
        return None
    until, reason = value
    remaining = int(max(0, until - time.time()))
    if remaining <= 0:
        _ohlcv_source_cooldowns.pop(source, None)
        return None
    return remaining, reason


def get_quote_source_cooldown_snapshot() -> list[dict]:
    """Return active realtime quote source cooldowns for diagnostics."""
    now = time.time()
    rows: list[dict] = []
    for source, until in list(_quote_source_cooldowns.items()):
        remaining = int(max(0, until - now))
        if remaining <= 0:
            _quote_source_cooldowns.pop(source, None)
            continue
        rows.append(
            {
                "scope": "a_share_realtime_quote",
                "source": source,
                "remaining_seconds": remaining,
            }
        )
    return sorted(rows, key=lambda item: str(item["source"]))


def get_a_share_ohlcv_source_cooldown_snapshot() -> list[dict]:
    """Return active A-share historical OHLCV source cooldowns for diagnostics."""
    rows: list[dict] = []
    for source, (_until, _reason) in list(_ohlcv_source_cooldowns.items()):
        active = _ohlcv_source_cooldown(source)
        if active is None:
            continue
        remaining, reason = active
        rows.append(
            {
                "scope": "a_share_ohlcv",
                "source": source,
                "remaining_seconds": remaining,
                "reason": reason,
            }
        )
    return sorted(rows, key=lambda item: str(item["source"]))


def _mark_quote_source_cooldown(source: str) -> None:
    seconds = _quote_source_cooldown_seconds()
    if seconds <= 0:
        return
    _quote_source_cooldowns[source] = time.time() + seconds


def _mark_ohlcv_source_cooldown(source: str, reason: Exception) -> None:
    seconds = _ohlcv_source_cooldown_seconds()
    if seconds <= 0:
        return
    _ohlcv_source_cooldowns[source] = (time.time() + seconds, str(reason)[:240])


def _should_cooldown_public_source(exc: Exception) -> bool:
    if isinstance(exc, NoMarketDataError):
        return False
    text = str(exc).lower()
    markers = (
        "429",
        "too many requests",
        "rate limit",
        "timeout",
        "timed out",
        "connection",
        "temporarily",
        "max retries",
        "forbidden",
        "blocked",
        "captcha",
        "cloudflare",
        "access denied",
    )
    return any(marker in text for marker in markers)


def _should_cooldown_quote_source(exc: Exception) -> bool:
    return _should_cooldown_public_source(exc)


def _should_cooldown_ohlcv_source(exc: Exception) -> bool:
    return _should_cooldown_public_source(exc)


def _akshare():
    try:
        import akshare as ak
    except ModuleNotFoundError as exc:
        raise RuntimeError(
            "AKShare is required for free A-share data. Install dependency "
            "akshare to enable the a_share vendor."
        ) from exc
    return ak


def _canonical(symbol: str) -> str:
    canonical = normalize_a_share_symbol(symbol)
    if not is_a_share_symbol(canonical):
        raise NoMarketDataError(symbol, canonical, "not an A-share symbol")
    return canonical


def _plain(symbol: str) -> str:
    return _canonical(symbol).split(".", 1)[0]


def _exchange_prefix(symbol: str) -> str:
    canonical = _canonical(symbol)
    if canonical.endswith(".SS"):
        return "sh"
    if canonical.endswith(".BJ"):
        return "bj"
    return "sz"


def _sina_symbol(symbol: str) -> str:
    return f"{_exchange_prefix(symbol)}{_plain(symbol)}"


def _eastmoney_symbol(symbol: str) -> str:
    return f"{_exchange_prefix(symbol).upper()}{_plain(symbol)}"


def _to_yyyymmdd(value: str) -> str:
    return pd.to_datetime(value).strftime("%Y%m%d")


def _numeric(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        text = str(value).replace(",", "").strip()
        if text in {"-", "--", "None", "nan"}:
            return None
        number = float(text.rstrip("%"))
        if math.isnan(number) or math.isinf(number):
            return None
        return number
    except Exception:
        return None


def _numeric_with_cn_unit(value: Any) -> float | None:
    if value is None:
        return None
    text = str(value).replace(",", "").strip()
    if not text or text in {"-", "--", "None", "nan"}:
        return None
    multiplier = 1.0
    for unit, factor in (("亿", 100_000_000.0), ("万", 10_000.0), ("元", 1.0)):
        if text.endswith(unit):
            text = text[: -len(unit)]
            multiplier = factor
            break
    number = _numeric(text)
    return None if number is None else number * multiplier


def _first_present(row: dict[str, Any], names: tuple[str, ...]) -> Any:
    for name in names:
        if name in row and row.get(name) not in (None, ""):
            return row.get(name)
    return None


def _normalize_ohlcv(data: pd.DataFrame, source: str) -> pd.DataFrame:
    if data is None or data.empty:
        raise NoMarketDataError("", "", f"{source} returned no rows")

    column_map = {
        "日期": "Date",
        "date": "Date",
        "开盘": "Open",
        "open": "Open",
        "最高": "High",
        "high": "High",
        "最低": "Low",
        "low": "Low",
        "收盘": "Close",
        "close": "Close",
        "成交量": "Volume",
        "volume": "Volume",
        "成交额": "Amount",
        "amount": "Amount",
    }
    normalized = data.rename(columns={c: column_map.get(c, c) for c in data.columns})
    required = ["Date", "Open", "High", "Low", "Close", "Volume"]
    missing = [col for col in required if col not in normalized.columns]
    if missing:
        raise NoMarketDataError("", "", f"{source} missing columns: {missing}")

    normalized = normalized[required + [c for c in ["Amount"] if c in normalized.columns]].copy()
    normalized["Date"] = pd.to_datetime(normalized["Date"], errors="coerce")
    for col in ["Open", "High", "Low", "Close", "Volume"]:
        normalized[col] = pd.to_numeric(normalized[col], errors="coerce")
    normalized = normalized.dropna(subset=["Date", "Close"])
    normalized = normalized.sort_values("Date").drop_duplicates(subset=["Date"], keep="last")
    return normalized


def _fetch_hist_eastmoney(symbol: str, start_date: str, end_date: str) -> pd.DataFrame:
    ak = _akshare()
    data = ak.stock_zh_a_hist(
        symbol=_plain(symbol),
        period="daily",
        start_date=_to_yyyymmdd(start_date),
        end_date=_to_yyyymmdd(end_date),
        adjust="",
    )
    return _normalize_ohlcv(data, "AKShare Eastmoney daily")


def _fetch_hist_sina(symbol: str, start_date: str, end_date: str) -> pd.DataFrame:
    ak = _akshare()
    data = ak.stock_zh_a_daily(
        symbol=_sina_symbol(symbol),
        start_date=_to_yyyymmdd(start_date),
        end_date=_to_yyyymmdd(end_date),
        adjust="",
    )
    return _normalize_ohlcv(data, "AKShare Sina daily")


def fetch_a_share_ohlcv(symbol: str, start_date: str, end_date: str) -> pd.DataFrame:
    """Return A-share OHLCV from free sources as a normalized DataFrame."""
    canonical = _canonical(symbol)
    errors: list[str] = []
    for source_name, fetcher in (
        ("eastmoney", _fetch_hist_eastmoney),
        ("sina", _fetch_hist_sina),
        ("tencent", fetch_tencent_a_share_ohlcv),
        ("baostock", fetch_baostock_a_share_ohlcv),
        ("mootdx", fetch_mootdx_a_share_ohlcv),
    ):
        cooldown = _ohlcv_source_cooldown(source_name)
        if cooldown is not None:
            remaining, reason = cooldown
            errors.append(f"{source_name}: skipped due to recent A-share OHLCV cooldown ({remaining}s): {reason}")
            continue
        try:
            data = fetcher(canonical, start_date, end_date)
            if not data.empty:
                data.attrs["source"] = source_name
                return data
        except Exception as exc:
            if _should_cooldown_ohlcv_source(exc):
                _mark_ohlcv_source_cooldown(source_name, exc)
            errors.append(f"{source_name}: {exc}")
            continue
    raise NoMarketDataError(symbol, canonical, "; ".join(errors) or "no free A-share OHLCV")


def _quote_from_eastmoney(symbol: str) -> dict[str, Any]:
    ak = _akshare()
    data = ak.stock_zh_a_spot_em()
    code = _plain(symbol)
    if data is None or data.empty or "代码" not in data.columns:
        raise NoMarketDataError(symbol, _canonical(symbol), "Eastmoney realtime empty")
    row_df = data[data["代码"].astype(str).str.zfill(6) == code]
    if row_df.empty:
        raise NoMarketDataError(symbol, _canonical(symbol), "Eastmoney realtime missing symbol")
    row = row_df.iloc[0].to_dict()
    now = datetime.now(_CN_TZ)
    return {
        "source": "eastmoney",
        "symbol": _canonical(symbol),
        "name": row.get("名称"),
        "price": _numeric(row.get("最新价")),
        "open": _numeric(row.get("今开")),
        "high": _numeric(row.get("最高")),
        "low": _numeric(row.get("最低")),
        "previous_close": _numeric(row.get("昨收")),
        "change_pct": _numeric(row.get("涨跌幅")),
        "volume": _numeric(row.get("成交量")),
        "amount": _numeric(row.get("成交额")),
        "pe": _numeric(row.get("市盈率-动态")),
        "pb": _numeric(row.get("市净率")),
        "market_cap": _numeric(row.get("总市值")),
        "float_market_cap": _numeric(row.get("流通市值")),
        "quote_time": now,
        "retrieved_at": now,
    }


def _quote_from_sina(symbol: str) -> dict[str, Any]:
    sina = _sina_symbol(symbol)
    response = requests.get(
        f"https://hq.sinajs.cn/list={sina}",
        headers={"Referer": "https://finance.sina.com.cn/"},
        timeout=public_data_timeout(5.0),
    )
    response.encoding = response.apparent_encoding or "gbk"
    response.raise_for_status()
    text = response.text.strip()
    if '=""' in text or "," not in text:
        raise NoMarketDataError(symbol, _canonical(symbol), "Sina realtime empty")
    payload = text.split('"', 2)[1]
    parts = payload.split(",")
    if len(parts) < 32:
        raise NoMarketDataError(symbol, _canonical(symbol), "Sina realtime malformed")
    quote_dt = None
    try:
        quote_dt = datetime.strptime(f"{parts[30]} {parts[31]}", "%Y-%m-%d %H:%M:%S").replace(tzinfo=_CN_TZ)
    except Exception:
        quote_dt = datetime.now(_CN_TZ)
    return {
        "source": "sina",
        "symbol": _canonical(symbol),
        "name": parts[0],
        "open": _numeric(parts[1]),
        "previous_close": _numeric(parts[2]),
        "price": _numeric(parts[3]),
        "high": _numeric(parts[4]),
        "low": _numeric(parts[5]),
        "volume": _numeric(parts[8]),
        "amount": _numeric(parts[9]),
        "quote_time": quote_dt,
        "retrieved_at": datetime.now(_CN_TZ),
    }


def _quote_from_tencent(symbol: str) -> dict[str, Any]:
    tencent = _sina_symbol(symbol)
    response = requests.get(f"https://qt.gtimg.cn/q={tencent}", timeout=public_data_timeout(5.0))
    response.encoding = response.apparent_encoding or "gbk"
    response.raise_for_status()
    text = response.text.strip()
    if '=""' in text or "~" not in text:
        raise NoMarketDataError(symbol, _canonical(symbol), "Tencent realtime empty")
    payload = text.split('"', 2)[1]
    parts = payload.split("~")
    if len(parts) < 6:
        raise NoMarketDataError(symbol, _canonical(symbol), "Tencent realtime malformed")
    quote_time = datetime.now(_CN_TZ)
    if len(parts) > 30 and parts[30]:
        try:
            quote_time = datetime.strptime(parts[30], "%Y%m%d%H%M%S").replace(tzinfo=_CN_TZ)
        except Exception:
            pass
    return {
        "source": "tencent",
        "symbol": _canonical(symbol),
        "name": parts[1] if len(parts) > 1 else None,
        "price": _numeric(parts[3] if len(parts) > 3 else None),
        "previous_close": _numeric(parts[4] if len(parts) > 4 else None),
        "open": _numeric(parts[5] if len(parts) > 5 else None),
        "volume": _numeric(parts[6] if len(parts) > 6 else None),
        "amount": _numeric(parts[37] if len(parts) > 37 else None),
        "quote_time": quote_time,
        "retrieved_at": datetime.now(_CN_TZ),
    }


def _quote_from_ths_fund_flow(symbol: str) -> dict[str, Any]:
    ak = _akshare()
    data = ak.stock_fund_flow_individual(symbol="即时")
    code = _plain(symbol)
    code_col = "股票代码"
    if data is None or data.empty or code_col not in data.columns:
        raise NoMarketDataError(symbol, _canonical(symbol), "Tonghuashun fund flow empty")
    row_df = data[data[code_col].astype(str).str.zfill(6) == code]
    if row_df.empty:
        raise NoMarketDataError(symbol, _canonical(symbol), "Tonghuashun fund flow missing symbol")
    row = row_df.iloc[0].to_dict()
    now = datetime.now(_CN_TZ)
    return {
        "source": "tonghuashun_fund_flow",
        "symbol": _canonical(symbol),
        "name": _first_present(row, ("股票简称", "名称", "name")),
        "price": _numeric(_first_present(row, ("最新价", "最新", "价格"))),
        "change_pct": _numeric(_first_present(row, ("涨跌幅", "涨幅", "change_pct"))),
        "turnover_rate": _numeric(_first_present(row, ("换手率", "换手", "turnover_rate"))),
        "amount": _numeric_with_cn_unit(_first_present(row, ("成交额", "amount"))),
        "fund_inflow": _numeric_with_cn_unit(_first_present(row, ("流入资金", "资金流入"))),
        "fund_outflow": _numeric_with_cn_unit(_first_present(row, ("流出资金", "资金流出"))),
        "net_inflow": _numeric_with_cn_unit(_first_present(row, ("净额", "主力净额", "净流入"))),
        "quote_time": now,
        "retrieved_at": now,
        "time_note": "Tonghuashun fund-flow endpoint reports retrieval time, not exchange tick timestamp.",
    }


def _is_stale_quote(quote: dict[str, Any]) -> bool:
    quote_time = quote.get("quote_time")
    if not isinstance(quote_time, datetime):
        return False
    now = datetime.now(_CN_TZ)
    is_weekday = now.weekday() < 5
    in_session = (
        (now.hour == 9 and now.minute >= 30)
        or (10 <= now.hour < 11)
        or (now.hour == 11 and now.minute <= 30)
        or (13 <= now.hour < 15)
        or (now.hour == 15 and now.minute <= 15)
    )
    return bool(is_weekday and in_session and now - quote_time > timedelta(minutes=15))


def _quote_rank(quote: dict[str, Any]) -> tuple[int, int, int, float]:
    quote_time = quote.get("quote_time")
    timestamp = quote_time.timestamp() if isinstance(quote_time, datetime) else 0.0
    retrieval_only = 1 if quote.get("time_note") else 0
    missing = sum(1 for key in ("price", "open", "high", "low", "volume") if quote.get(key) is None)
    source_priority = _QUOTE_SOURCE_PRIORITY.get(str(quote.get("source")), 99)
    return retrieval_only, missing, source_priority, -timestamp


def get_a_share_realtime_quote(symbol: str) -> dict[str, Any]:
    canonical = _canonical(symbol)
    cached = _realtime_cache.get(canonical)
    now_ts = time.time()
    if cached and now_ts - cached[0] <= _REALTIME_TTL_SECONDS:
        return cached[1]

    quotes: list[dict[str, Any]] = []
    errors: list[str] = []
    direct_sources = (
        ("sina", _quote_from_sina),
        ("tencent", _quote_from_tencent),
    )
    backup_sources = (
        ("eastmoney", _quote_from_eastmoney),
        ("tonghuashun_fund_flow", _quote_from_ths_fund_flow),
    )

    for group_index, source_group in enumerate((direct_sources, backup_sources)):
        if group_index == 1 and not _heavy_quote_sources_enabled():
            break
        if (
            group_index == 1
            and _heavy_quote_backup_only()
            and len(quotes) >= _min_direct_quote_sources()
        ):
            break
        for source, fetcher in source_group:
            if _quote_source_in_cooldown(source):
                errors.append(f"{source}: skipped due to recent rate-limit/network cooldown")
                continue
            try:
                quote = fetcher(canonical)
                if quote.get("price") is None:
                    raise NoMarketDataError(symbol, canonical, f"{quote.get('source')} has no price")
                if _is_stale_quote(quote):
                    errors.append(f"{quote.get('source')}: stale quote at {quote.get('quote_time')}")
                    continue
                quotes.append(quote)
            except Exception as exc:
                if _should_cooldown_quote_source(exc):
                    _mark_quote_source_cooldown(source)
                errors.append(str(exc))

    if not quotes:
        raise NoMarketDataError(symbol, canonical, "; ".join(errors) or "no realtime quote")

    quotes.sort(key=_quote_rank)
    primary = quotes[0]
    warnings: list[str] = []
    prices = [q["price"] for q in quotes if q.get("price") is not None]
    if len(prices) >= 2:
        spread = (max(prices) - min(prices)) / max(min(prices), 0.01)
        if spread > _PRICE_DIFF_WARN_THRESHOLD:
            warnings.append(f"多源实时价格差异 {spread:.2%}，采用优先来源 {primary['source']}")
    for quote in quotes:
        if quote.get("time_note"):
            warnings.append(f"{quote.get('source')}: {quote.get('time_note')}")
    primary["fallback_chain"] = " -> ".join(q["source"] for q in quotes)
    primary["warnings"] = warnings + errors
    _realtime_cache[canonical] = (now_ts, primary)
    return primary


def _append_realtime_if_needed(data: pd.DataFrame, symbol: str, end_date: str) -> pd.DataFrame:
    try:
        end = pd.to_datetime(end_date).date()
    except Exception:
        return data
    if end < datetime.now(_CN_TZ).date():
        return data
    try:
        quote = get_a_share_realtime_quote(symbol)
    except Exception:
        return data
    price = quote.get("price")
    if price is None:
        return data
    today = pd.Timestamp(datetime.now(_CN_TZ).date())
    if not data.empty and pd.to_datetime(data["Date"]).dt.date.max() >= today.date():
        return data
    row = pd.DataFrame(
        [
            {
                "Date": today,
                "Open": quote.get("open") or price,
                "High": quote.get("high") or price,
                "Low": quote.get("low") or price,
                "Close": price,
                "Volume": quote.get("volume") or 0,
            }
        ]
    )
    return pd.concat([data, row], ignore_index=True)


def get_a_share_data_online(symbol: str, start_date: str, end_date: str) -> str:
    canonical = _canonical(symbol)
    data = fetch_a_share_ohlcv(canonical, start_date, end_date)
    data = _append_realtime_if_needed(data, canonical, end_date)
    source = data.attrs.get("source", "a_share")
    quote_note = ""
    try:
        quote = get_a_share_realtime_quote(canonical)
        quote_note = (
            f"# Realtime quote source: {quote.get('source')} "
            f"(fallback: {quote.get('fallback_chain')}) at {quote.get('quote_time')}\n"
        )
        if quote.get("warnings"):
            quote_note += "# Warnings: " + " | ".join(str(w) for w in quote["warnings"]) + "\n"
    except Exception as exc:
        quote_note = f"# Realtime quote unavailable: {exc}\n"

    header = (
        f"# A-share OHLCV data for {canonical}\n"
        f"# Historical source: {source}; requested range: {start_date} to {end_date}\n"
        f"{quote_note}\n"
    )
    return header + data.to_csv(index=False)


def get_a_share_indicator(symbol: str, indicator: str, curr_date: str):
    end = pd.to_datetime(curr_date)
    start = (end - pd.DateOffset(years=2)).strftime("%Y-%m-%d")
    data = fetch_a_share_ohlcv(symbol, start, end.strftime("%Y-%m-%d"))
    df = wrap(data.copy())
    df["Date"] = pd.to_datetime(df["Date"]).dt.strftime("%Y-%m-%d")
    df[indicator]
    rows = df[df["Date"].str.startswith(end.strftime("%Y-%m-%d"))]
    if rows.empty:
        return "N/A: Not a trading day or no A-share indicator data"
    return str(rows[indicator].values[0])


def _format_table(data: pd.DataFrame, max_rows: int = 12) -> str:
    if data is None or data.empty:
        return ""
    return data.head(max_rows).to_csv(index=False)


def get_a_share_fundamentals(ticker: str, curr_date: str = None) -> str:
    canonical = _canonical(ticker)
    plain = _plain(canonical)
    ak = _akshare()
    sections: list[str] = [f"# A-share fundamentals for {canonical}"]
    try:
        quote = get_a_share_realtime_quote(canonical)
        sections.append(
            "## Realtime valuation snapshot\n"
            + "\n".join(
                f"- {label}: {quote.get(key)}"
                for label, key in (
                    ("Name", "name"),
                    ("Latest price", "price"),
                    ("PE dynamic", "pe"),
                    ("PB", "pb"),
                    ("Market cap", "market_cap"),
                    ("Source", "source"),
                    ("Quote time", "quote_time"),
                )
                if quote.get(key) is not None
            )
        )
    except Exception as exc:
        sections.append(f"## Realtime valuation snapshot\nNO_DATA_AVAILABLE: {exc}")

    try:
        info = ak.stock_individual_info_em(symbol=plain)
        text = _format_table(info, max_rows=30)
        if text:
            sections.append("## Company information (Eastmoney)\n" + text)
    except Exception as exc:
        sections.append(f"## Company information\nNO_DATA_AVAILABLE: {exc}")

    try:
        year = str(pd.Timestamp(curr_date).year - 5) if curr_date else str(datetime.now().year - 5)
        indicators = ak.stock_financial_analysis_indicator(symbol=plain, start_year=year)
        text = _format_table(indicators.sort_index(ascending=False), max_rows=8)
        if text:
            sections.append("## Financial analysis indicators (Eastmoney)\n" + text)
    except Exception as exc:
        sections.append(f"## Financial analysis indicators\nNO_DATA_AVAILABLE: {exc}")

    try:
        ths_indicators = ak.stock_financial_abstract_new_ths(symbol=plain, indicator="按报告期")
        text = _format_table(ths_indicators, max_rows=8)
        if text:
            sections.append("## Financial key indicators (Tonghuashun)\n" + text)
    except Exception as exc:
        sections.append(f"## Financial key indicators (Tonghuashun)\nNO_DATA_AVAILABLE: {exc}")

    result = "\n\n".join(section for section in sections if section.strip())
    if "NO_DATA_AVAILABLE" in result and result.count("##") <= 3:
        raise NoMarketDataError(ticker, canonical, "A-share fundamentals incomplete")
    return result


def _statement_from_akshare(
    ticker: str,
    eastmoney_func_name: str,
    ths_func_name: str,
    title: str,
    curr_date: str = None,
) -> str:
    canonical = _canonical(ticker)
    ak = _akshare()
    attempts = [
        (
            "AKShare/Eastmoney",
            eastmoney_func_name,
            {"symbol": _eastmoney_symbol(canonical)},
        ),
        (
            "AKShare/Tonghuashun",
            ths_func_name,
            {"symbol": _plain(canonical), "indicator": "按报告期"},
        ),
    ]
    errors: list[str] = []
    for source, func_name, kwargs in attempts:
        func = getattr(ak, func_name, None)
        if func is None:
            errors.append(f"{source}: function {func_name} unavailable")
            continue
        try:
            data = func(**kwargs)
            if data is None or data.empty:
                raise NoMarketDataError(ticker, canonical, f"{title} empty")
            if curr_date:
                for col in data.columns:
                    if "日期" in str(col) or "date" in str(col).lower() or "REPORT" in str(col).upper():
                        dates = pd.to_datetime(data[col], errors="coerce")
                        if dates.notna().any():
                            data = data[dates <= pd.to_datetime(curr_date)]
                            break
            if data.empty:
                raise NoMarketDataError(ticker, canonical, f"{title} no rows before {curr_date}")
            return f"# {title} for {canonical}\n# Source: {source}\n\n{data.head(12).to_csv(index=False)}"
        except Exception as exc:
            errors.append(f"{source}: {exc}")
            continue
    raise NoMarketDataError(ticker, canonical, "; ".join(errors) or f"{title} unavailable")


def get_a_share_balance_sheet(ticker: str, freq: str = "quarterly", curr_date: str = None):
    return _statement_from_akshare(
        ticker,
        "stock_balance_sheet_by_report_em",
        "stock_financial_debt_new_ths",
        "Balance sheet",
        curr_date,
    )


def get_a_share_cashflow(ticker: str, freq: str = "quarterly", curr_date: str = None):
    return _statement_from_akshare(
        ticker,
        "stock_cash_flow_sheet_by_report_em",
        "stock_financial_cash_new_ths",
        "Cash flow statement",
        curr_date,
    )


def get_a_share_income_statement(ticker: str, freq: str = "quarterly", curr_date: str = None):
    return _statement_from_akshare(
        ticker,
        "stock_profit_sheet_by_report_em",
        "stock_financial_benefit_new_ths",
        "Income statement",
        curr_date,
    )


def get_a_share_news(ticker: str, start_date: str = None, end_date: str = None) -> str:
    canonical = _canonical(ticker)
    ak = _akshare()
    data = ak.stock_news_em(symbol=_plain(canonical))
    if data is None or data.empty:
        raise NoMarketDataError(ticker, canonical, "Eastmoney A-share news empty")
    if start_date:
        for col in data.columns:
            if "时间" in str(col) or "日期" in str(col) or "time" in str(col).lower():
                dates = pd.to_datetime(data[col], errors="coerce")
                mask = dates >= pd.to_datetime(start_date)
                if end_date:
                    mask &= dates <= pd.to_datetime(end_date) + pd.Timedelta(days=1)
                if mask.notna().any():
                    data = data[mask.fillna(False)]
                break
    if data.empty:
        raise NoMarketDataError(ticker, canonical, "A-share news no rows in range")
    return f"# A-share news for {canonical}\n# Source: AKShare/Eastmoney\n\n{data.head(20).to_csv(index=False)}"

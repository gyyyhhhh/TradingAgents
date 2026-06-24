"""Deterministic market-data verification snapshot.

The market analyst is an LLM that can confabulate exact numbers — citing a
Bollinger band or a "historically validated bounce" that the underlying data
doesn't support (#830). This module computes a ground-truth snapshot (latest
OHLCV row on or before the analysis date, common indicators, recent closes)
the analyst is told to treat as the source of truth for any exact numeric
claim. Deterministic, no LLM involved.
"""

from __future__ import annotations

import os
from typing import Iterable, Optional

import pandas as pd
from stockstats import wrap

from tradingagents.dataflows.a_share import get_a_share_realtime_quote
from tradingagents.dataflows.binance_public import fetch_binance_quote
from tradingagents.dataflows.nasdaq import fetch_nasdaq_quote
from tradingagents.dataflows.okx import fetch_okx_ticker
from tradingagents.dataflows.sina_quote import fetch_sina_hk_quote, fetch_sina_us_quote
from tradingagents.dataflows.stockstats_utils import load_ohlcv
from tradingagents.dataflows.symbol_utils import (
    NoMarketDataError,
    is_a_share_symbol,
    normalize_symbol,
)
from tradingagents.dataflows.tencent_hk import fetch_tencent_hk_quote
from tradingagents.dataflows.tencent_us import fetch_tencent_us_quote

# A fixed, common indicator set so the snapshot is the same shape every run.
DEFAULT_SNAPSHOT_INDICATORS: tuple[str, ...] = (
    "close_10_ema", "close_50_sma", "close_200_sma",
    "rsi", "boll", "boll_ub", "boll_lb",
    "macd", "macds", "macdh", "atr",
)

_LIVE_QUOTE_CACHE_TTL_SECONDS = 60
_LIVE_QUOTE_CACHE: dict[str, tuple[float, dict]] = {}
_LIVE_QUOTE_SOURCE_COOLDOWNS: dict[tuple[str, str], tuple[float, str]] = {}


def _live_quote_cooldown_seconds() -> int:
    raw = os.environ.get("TRADINGAGENTS_LIVE_QUOTE_COOLDOWN_SECONDS", "300")
    try:
        return max(0, int(raw))
    except ValueError:
        return 300


def _clear_live_quote_state() -> None:
    """Test helper: clear live-quote success cache and failure cooldowns."""
    _LIVE_QUOTE_CACHE.clear()
    _LIVE_QUOTE_SOURCE_COOLDOWNS.clear()


def _mark_live_quote_cooldown(symbol_key: str, source: str, reason: Exception) -> None:
    seconds = _live_quote_cooldown_seconds()
    if seconds <= 0:
        return
    _LIVE_QUOTE_SOURCE_COOLDOWNS[(symbol_key, source)] = (
        pd.Timestamp.now().timestamp() + seconds,
        str(reason)[:240],
    )


def _live_quote_cooldown(symbol_key: str, source: str) -> tuple[int, str] | None:
    key = (symbol_key, source)
    value = _LIVE_QUOTE_SOURCE_COOLDOWNS.get(key)
    if value is None:
        return None
    until, reason = value
    remaining = int(max(0, until - pd.Timestamp.now().timestamp()))
    if remaining <= 0:
        _LIVE_QUOTE_SOURCE_COOLDOWNS.pop(key, None)
        return None
    return remaining, reason


def get_live_quote_cooldown_snapshot() -> list[dict]:
    """Return active per-symbol live quote source cooldowns for diagnostics."""
    rows: list[dict] = []
    for (symbol, source), (_until, _reason) in list(_LIVE_QUOTE_SOURCE_COOLDOWNS.items()):
        active = _live_quote_cooldown(symbol, source)
        if active is None:
            continue
        remaining, reason = active
        rows.append(
            {
                "scope": "live_quote_snapshot",
                "symbol": symbol,
                "source": source,
                "remaining_seconds": remaining,
                "reason": reason,
            }
        )
    return sorted(rows, key=lambda item: (str(item["symbol"]), str(item["source"])))


def _verified_rows(symbol: str, curr_date: str) -> pd.DataFrame:
    """OHLCV on or before curr_date, date-sorted. Raises if nothing usable.

    ``load_ohlcv`` already normalizes the Date column and filters out
    look-ahead rows, but we re-apply the cutoff defensively — this is a
    verification path, so it must not trust its input to be pre-filtered.
    """
    data = load_ohlcv(symbol, curr_date)
    if data is None or data.empty:
        raise ValueError(f"No OHLCV data available for {symbol}.")

    df = data.copy()
    df["Date"] = pd.to_datetime(df["Date"], errors="coerce")
    df = df.dropna(subset=["Date"])
    df = df[df["Date"] <= pd.to_datetime(curr_date)].sort_values("Date")
    if df.empty:
        raise ValueError(f"No OHLCV rows on or before {curr_date} for {symbol}.")
    return df


def _fmt(value) -> str:
    if value is None or pd.isna(value):
        return "N/A"
    if isinstance(value, pd.Timestamp):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, (int,)):
        return str(value)
    if isinstance(value, float):
        return f"{value:.2f}"
    return str(value)


def _is_crypto_symbol(symbol: str) -> bool:
    canonical = normalize_symbol(str(symbol or "")).upper().replace("/", "-")
    if "-" not in canonical:
        return False
    base, quote = canonical.split("-", 1)
    return bool(base) and quote in {"USD", "USDT", "USDC", "BTC", "ETH", "BNB"}


def _should_fetch_live_quote(curr_date: str) -> bool:
    try:
        requested = pd.to_datetime(curr_date).normalize()
    except Exception:
        return False
    cutoff = pd.Timestamp.today().normalize() - pd.Timedelta(days=2)
    return bool(requested >= cutoff)


def _cache_key(symbol: str) -> str:
    return normalize_symbol(str(symbol or "")).upper()


def _fetch_live_quote(symbol: str, curr_date: str) -> dict:
    """Fetch a best-effort latest public quote for near-current analyses.

    Historical analysis dates deliberately skip this network path so old
    backtests remain deterministic and never accidentally use future quotes.
    """
    if not _should_fetch_live_quote(curr_date):
        raise NoMarketDataError(symbol, normalize_symbol(symbol), "live quote skipped for historical analysis date")

    cache_key = _cache_key(symbol)
    now = pd.Timestamp.now().timestamp()
    cached = _LIVE_QUOTE_CACHE.get(cache_key)
    if cached and now - cached[0] <= _LIVE_QUOTE_CACHE_TTL_SECONDS:
        return cached[1]

    canonical = normalize_symbol(symbol).upper()
    errors: list[str] = []
    attempts = []
    if is_a_share_symbol(canonical):
        attempts = [("a_share", get_a_share_realtime_quote)]
    elif canonical.endswith(".HK"):
        attempts = [("tencent_hk", fetch_tencent_hk_quote), ("sina_hk", fetch_sina_hk_quote)]
    elif _is_crypto_symbol(canonical):
        attempts = [("okx", fetch_okx_ticker), ("binance_public", fetch_binance_quote)]
    else:
        attempts = [
            ("tencent_us", fetch_tencent_us_quote),
            ("sina_us", fetch_sina_us_quote),
            ("nasdaq", fetch_nasdaq_quote),
        ]

    for source, fetcher in attempts:
        cooldown = _live_quote_cooldown(cache_key, source)
        if cooldown is not None:
            remaining, reason = cooldown
            errors.append(
                f"{source}: skipped due to live quote cooldown ({remaining}s): {reason}"
            )
            continue
        try:
            quote = fetcher(canonical)
            quote = dict(quote)
            quote["snapshot_source_attempts"] = " -> ".join(name for name, _ in attempts)
            if errors:
                existing_warnings = list(quote.get("warnings") or [])
                quote["warnings"] = existing_warnings + errors
            _LIVE_QUOTE_CACHE[cache_key] = (now, quote)
            return quote
        except Exception as exc:  # noqa: BLE001 - best-effort quote path
            _mark_live_quote_cooldown(cache_key, source, exc)
            errors.append(f"{source}: {exc}")
    raise NoMarketDataError(symbol, canonical, "; ".join(errors) or "no live quote")


def fetch_latest_public_quote(symbol: str, curr_date: str) -> dict:
    """Public wrapper for the cached free quote chain used by screeners.

    Returns a dict with at least ``source`` and ``price`` when a near-current
    public quote is available. Historical dates raise ``NoMarketDataError`` so
    callers keep backtests deterministic and do not accidentally use future
    prices.
    """
    return _fetch_live_quote(symbol, curr_date)


def _render_live_quote(symbol: str, curr_date: str) -> list[str]:
    lines = [
        "",
        "### Latest public quote snapshot",
        "",
        "| Field | Value |",
        "|---|---:|",
    ]
    try:
        quote = _fetch_live_quote(symbol, curr_date)
    except Exception as exc:  # noqa: BLE001 - missing live quote is reported, not fatal
        return lines + [
            f"| Status | Unavailable: {_fmt(exc)} |",
            "| Note | Historical OHLCV and indicators above remain the verified source. |",
        ]

    rows = (
        ("Source", quote.get("source")),
        ("Symbol", quote.get("symbol")),
        ("Price", quote.get("price")),
        ("Open / 24h open", quote.get("open")),
        ("High / 24h high", quote.get("high")),
        ("Low / 24h low", quote.get("low")),
        ("Previous close", quote.get("previous_close")),
        ("Volume", quote.get("volume")),
        ("Amount", quote.get("amount")),
        ("Currency", quote.get("currency")),
        ("Quote time", quote.get("quote_time")),
        ("Retrieved at", quote.get("retrieved_at")),
        ("Delay/source note", quote.get("delay_note") or quote.get("time_note")),
        ("Fallback attempts", quote.get("snapshot_source_attempts") or quote.get("fallback_chain")),
    )
    for label, value in rows:
        if value is not None and value != "":
            lines.append(f"| {label} | {_fmt(value)} |")
    warnings = quote.get("warnings")
    if warnings:
        lines.append(f"| Warnings | {'; '.join(str(item) for item in warnings)} |")
    lines.append("| Data policy | Free public quote, no API key; may be delayed. |")
    return lines


def build_verified_market_snapshot(
    symbol: str,
    curr_date: str,
    look_back_days: int = 30,
    indicators: Optional[Iterable[str]] = None,
) -> str:
    """Render a ground-truth snapshot: latest OHLCV row, indicators, recent closes."""
    # `df` keeps the original capitalized OHLCV columns (Open/High/Low/Close/
    # Volume); stockstats `wrap()` lowercases columns and adds indicator
    # columns, so read raw prices from `df` and indicators from `stock_df`.
    df = _verified_rows(symbol, curr_date)
    stock_df = wrap(df.copy())

    selected = tuple(indicators or DEFAULT_SNAPSHOT_INDICATORS)
    indicator_values: dict[str, str] = {}
    for name in selected:
        try:
            stock_df[name]  # triggers stockstats calculation
            indicator_values[name] = _fmt(stock_df.iloc[-1][name])
        except Exception as exc:  # noqa: BLE001 — one bad indicator shouldn't sink the snapshot
            indicator_values[name] = f"N/A ({type(exc).__name__})"

    latest = df.iloc[-1]
    latest_date = _fmt(latest["Date"])
    window = max(1, min(int(look_back_days), 30))
    recent = df.tail(window)

    lines = [
        f"## Verified market data snapshot for {symbol.upper()}",
        "",
        f"- Requested analysis date: {curr_date}",
        f"- Latest trading row used: {latest_date}",
        "- Rows after the requested analysis date are excluded before verification.",
        "",
        "### Latest verified OHLCV row",
        "",
        "| Field | Value |",
        "|---|---:|",
    ]
    for field in ("Open", "High", "Low", "Close", "Volume"):
        lines.append(f"| {field} | {_fmt(latest.get(field))} |")

    lines += ["", "### Verified technical indicators (latest row)", "",
              "| Indicator | Value |", "|---|---:|"]
    for name, value in indicator_values.items():
        lines.append(f"| {name} | {value} |")

    lines += ["", f"### Recent verified closes (last {len(recent)} rows)", "",
              "| Date | Close |", "|---|---:|"]
    for _, row in recent.iterrows():
        lines.append(f"| {_fmt(row['Date'])} | {_fmt(row.get('Close'))} |")

    lines += _render_live_quote(symbol, curr_date)

    lines += [
        "",
        "Use this snapshot as the source of truth for exact OHLCV, price-level, "
        "and indicator-value claims. If another tool output conflicts with it, "
        "flag the discrepancy rather than inventing a reconciled number. Do not "
        "claim historical validation, support/resistance bounces, or exact "
        "percentage moves unless directly supported by tool output with concrete "
        "dates and prices.",
    ]
    return "\n".join(lines)

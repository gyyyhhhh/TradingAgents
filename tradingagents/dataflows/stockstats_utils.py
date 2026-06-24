import time
import logging

import pandas as pd
import yfinance as yf
from yfinance.exceptions import YFRateLimitError
from stockstats import wrap
from typing import Annotated
import os
from .config import get_config
from .utils import ensure_writable_directory, project_local_state_dir, public_data_timeout, safe_ticker_component
from .symbol_utils import normalize_symbol, NoMarketDataError, is_a_share_symbol
from .stooq import fetch_stooq_ohlcv
from .tencent_hk import fetch_tencent_hk_ohlcv
from .tencent_us import fetch_tencent_us_ohlcv
from .nasdaq import fetch_nasdaq_ohlcv
from .a_share import fetch_a_share_ohlcv
from .okx import fetch_okx_ohlcv
from .binance_public import fetch_binance_ohlcv

logger = logging.getLogger(__name__)

_YFINANCE_COOLDOWN_UNTIL = 0.0
_OHLCV_SOURCE_COOLDOWNS: dict[str, tuple[float, str]] = {}


def _yfinance_cooldown_seconds() -> int:
    raw = os.environ.get("TRADINGAGENTS_YFINANCE_COOLDOWN_SECONDS", "900")
    try:
        return max(0, int(raw))
    except ValueError:
        return 900


def _yfinance_fallback_enabled() -> bool:
    raw = os.environ.get("TRADINGAGENTS_ENABLE_YFINANCE_OHLCV", "0")
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def _clear_yfinance_cooldown() -> None:
    """Test helper: clear the in-memory Yahoo Finance cooldown."""
    global _YFINANCE_COOLDOWN_UNTIL
    _YFINANCE_COOLDOWN_UNTIL = 0.0


def _ohlcv_source_cooldown_seconds() -> int:
    raw = os.environ.get("TRADINGAGENTS_OHLCV_SOURCE_COOLDOWN_SECONDS", "600")
    try:
        return max(0, int(raw))
    except ValueError:
        return 600


def _min_ohlcv_rows() -> int:
    raw = os.environ.get("TRADINGAGENTS_MIN_OHLCV_ROWS", "20")
    try:
        return max(1, int(raw))
    except ValueError:
        return 20


def _clear_ohlcv_source_cooldowns() -> None:
    """Test helper: clear in-memory non-Yahoo OHLCV source cooldowns."""
    _OHLCV_SOURCE_COOLDOWNS.clear()


def _should_cooldown_ohlcv_source(exc: Exception) -> bool:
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
        "forbidden",
        "blocked",
        "captcha",
        "cloudflare",
        "access denied",
        "javascript to verify",
        "max retries",
        "temporarily unavailable",
        "service unavailable",
    )
    return any(marker in text for marker in markers)


def _mark_ohlcv_source_cooldown(source: str, reason: Exception) -> None:
    seconds = _ohlcv_source_cooldown_seconds()
    if seconds <= 0:
        return
    _OHLCV_SOURCE_COOLDOWNS[source] = (time.time() + seconds, str(reason)[:240])


def _ohlcv_source_in_cooldown(source: str) -> tuple[int, str] | None:
    value = _OHLCV_SOURCE_COOLDOWNS.get(source)
    if value is None:
        return None
    until, reason = value
    remaining = int(max(0, until - time.time()))
    if remaining <= 0:
        _OHLCV_SOURCE_COOLDOWNS.pop(source, None)
        return None
    return remaining, reason


def get_ohlcv_source_cooldown_snapshot() -> list[dict]:
    """Return active non-Yahoo OHLCV source cooldowns for diagnostics."""
    rows: list[dict] = []
    for source, (_until, _reason) in list(_OHLCV_SOURCE_COOLDOWNS.items()):
        active = _ohlcv_source_in_cooldown(source)
        if active is None:
            continue
        remaining, reason = active
        rows.append(
            {
                "scope": "ohlcv_loader",
                "vendor": source,
                "remaining_seconds": remaining,
                "reason": reason,
            }
        )
    return sorted(rows, key=lambda item: str(item["vendor"]))


def _mark_yfinance_cooldown() -> None:
    global _YFINANCE_COOLDOWN_UNTIL
    seconds = _yfinance_cooldown_seconds()
    if seconds <= 0:
        return
    _YFINANCE_COOLDOWN_UNTIL = time.time() + seconds


def _yfinance_in_cooldown() -> bool:
    global _YFINANCE_COOLDOWN_UNTIL
    if _YFINANCE_COOLDOWN_UNTIL <= 0:
        return False
    if _YFINANCE_COOLDOWN_UNTIL <= time.time():
        _YFINANCE_COOLDOWN_UNTIL = 0.0
        return False
    return True


def get_yfinance_cooldown_snapshot() -> dict | None:
    """Return the active yfinance OHLCV cooldown for diagnostics."""
    if not _yfinance_in_cooldown():
        return None
    return {
        "scope": "ohlcv_loader",
        "vendor": "yfinance",
        "remaining_seconds": int(max(0, _YFINANCE_COOLDOWN_UNTIL - time.time())),
    }


def yf_retry(func, max_retries=0, base_delay=1.0):
    """Execute a yfinance call with exponential backoff on rate limits.

    yfinance raises YFRateLimitError on HTTP 429 responses but does not
    retry them internally. This wrapper adds retry logic specifically
    for rate limits. Other exceptions propagate immediately.
    """
    for attempt in range(max_retries + 1):
        try:
            return func()
        except YFRateLimitError:
            if attempt < max_retries:
                delay = base_delay * (2 ** attempt)
                logger.warning(f"Yahoo Finance rate limited, retrying in {delay:.0f}s (attempt {attempt + 1}/{max_retries})")
                time.sleep(delay)
            else:
                _mark_yfinance_cooldown()
                raise


def _ensure_date_column(data: pd.DataFrame) -> pd.DataFrame:
    """Normalize the date column to ``Date``.

    Some yfinance builds leave the index unnamed (so ``reset_index()`` yields
    ``index``) or use ``Datetime`` for intraday data. Rename the first
    date-like column so indicators don't silently drop when it isn't ``Date``.
    """
    if "Date" in data.columns:
        return data
    for candidate in ("index", "Datetime", "date"):
        if candidate in data.columns:
            return data.rename(columns={candidate: "Date"})
    return data


def _clean_dataframe(data: pd.DataFrame) -> pd.DataFrame:
    """Normalize a stock DataFrame for stockstats: parse dates, drop invalid rows, fill price gaps."""
    data = _ensure_date_column(data)
    data["Date"] = pd.to_datetime(data["Date"], errors="coerce")
    data = data.dropna(subset=["Date"])

    price_cols = [c for c in ["Open", "High", "Low", "Close", "Volume"] if c in data.columns]
    data[price_cols] = data[price_cols].apply(pd.to_numeric, errors="coerce")
    data = data.dropna(subset=["Close"])
    data[price_cols] = data[price_cols].ffill().bfill()

    return data


def load_ohlcv(symbol: str, curr_date: str) -> pd.DataFrame:
    """Fetch OHLCV data with caching, filtered to prevent look-ahead bias.

    Downloads 15 years of data up to today and caches per symbol. On
    subsequent calls the cache is reused. Rows after curr_date are
    filtered out so backtests never see future prices.
    """
    # Resolve broker/forex symbols (XAUUSD+ -> GC=F) to Yahoo's convention,
    # then reject values that would escape the cache directory when
    # interpolated into the cache filename (e.g. ``../../tmp/x``).
    canonical = normalize_symbol(symbol)
    safe_symbol = safe_ticker_component(canonical)

    config = get_config()
    curr_date_dt = pd.to_datetime(curr_date)

    # Cache uses a fixed window (15y to today) so one file per symbol
    today_date = pd.Timestamp.today()
    start_date = today_date - pd.DateOffset(years=5)
    start_str = start_date.strftime("%Y-%m-%d")
    end_str = today_date.strftime("%Y-%m-%d")

    cache_dir = ensure_writable_directory(
        config["data_cache_dir"],
        project_local_state_dir("cache"),
    )
    data_file = os.path.join(
        cache_dir,
        f"{safe_symbol}-YFin-data-{start_str}-{end_str}.csv",
    )

    # A cached file may be empty if a prior fetch failed (unknown symbol,
    # transient rate limit). Treat an empty/columnless cache as a miss and
    # re-fetch rather than serving the poisoned file forever.
    data = None
    if os.path.exists(data_file):
        cached = pd.read_csv(data_file, on_bad_lines="skip", encoding="utf-8")
        usable_cached_rows = 0
        if not cached.empty and "Close" in cached.columns:
            usable_cached_rows = int(pd.to_numeric(cached["Close"], errors="coerce").dropna().shape[0])
        if usable_cached_rows >= _min_ohlcv_rows():
            data = cached

    if data is None:
        first_error = None
        last_no_data = None
        downloaded = None

        def remember_error(exc):
            nonlocal first_error
            if first_error is None:
                first_error = exc

        def try_source(source: str, fetcher):
            nonlocal downloaded, last_no_data
            if downloaded is not None:
                return
            cooldown = _ohlcv_source_in_cooldown(source)
            if cooldown is not None:
                remaining, reason = cooldown
                last_no_data = NoMarketDataError(
                    symbol,
                    canonical,
                    f"{source} skipped due to recent network/rate-limit cooldown ({remaining}s): {reason}",
                )
                return
            try:
                frame = fetcher()
                usable_rows = 0
                if frame is not None and not frame.empty and "Close" in frame.columns:
                    usable_rows = int(pd.to_numeric(frame["Close"], errors="coerce").dropna().shape[0])
                if usable_rows < _min_ohlcv_rows():
                    last_no_data = NoMarketDataError(
                        symbol,
                        canonical,
                        f"{source} returned only {usable_rows} usable OHLCV rows",
                    )
                    downloaded = None
                    return
                downloaded = frame
            except NoMarketDataError as exc:
                last_no_data = exc
                downloaded = None
            except Exception as exc:
                if _should_cooldown_ohlcv_source(exc):
                    _mark_ohlcv_source_cooldown(source, exc)
                remember_error(exc)
                downloaded = None

        def try_yfinance():
            nonlocal downloaded, last_no_data
            if downloaded is not None:
                return
            if not _yfinance_fallback_enabled():
                last_no_data = NoMarketDataError(
                    symbol,
                    canonical,
                    "Yahoo Finance OHLCV fallback disabled by default; set TRADINGAGENTS_ENABLE_YFINANCE_OHLCV=1 to enable it",
                )
                return
            if _yfinance_in_cooldown():
                last_no_data = NoMarketDataError(
                    symbol, canonical, "Yahoo Finance skipped due to recent rate limit cooldown"
                )
                return
            try:
                frame = yf_retry(lambda: yf.download(
                    canonical,
                    start=start_str,
                    end=end_str,
                    multi_level_index=False,
                    progress=False,
                    auto_adjust=True,
                    timeout=public_data_timeout(5.0),
                ))
                frame = _ensure_date_column(frame.reset_index())
                if frame.empty or "Close" not in frame.columns:
                    raise NoMarketDataError(
                        symbol, canonical, "Yahoo Finance returned no rows"
                    )
                usable_rows = int(pd.to_numeric(frame["Close"], errors="coerce").dropna().shape[0])
                if usable_rows < _min_ohlcv_rows():
                    raise NoMarketDataError(
                        symbol,
                        canonical,
                        f"Yahoo Finance returned only {usable_rows} usable OHLCV rows",
                    )
                downloaded = frame
            except NoMarketDataError as exc:
                last_no_data = exc
                downloaded = None
            except Exception as exc:
                remember_error(exc)
                downloaded = None

        if is_a_share_symbol(canonical):
            try_source("a_share", lambda: fetch_a_share_ohlcv(canonical, start_str, end_str))
            try_yfinance()
        elif "-" in canonical:
            try_source("okx", lambda: fetch_okx_ohlcv(canonical, start_str, end_str))
            try_source("binance_public", lambda: fetch_binance_ohlcv(canonical, start_str, end_str))
            try_yfinance()
        elif canonical.upper().endswith(".HK"):
            try_source("tencent_hk", lambda: fetch_tencent_hk_ohlcv(canonical, start_str, end_str))
            try_yfinance()
        else:
            try_source("tencent_us", lambda: fetch_tencent_us_ohlcv(canonical, start_str, end_str))
            try_source("nasdaq", lambda: fetch_nasdaq_ohlcv(canonical, start_str, end_str))
            try_source("stooq", lambda: fetch_stooq_ohlcv(canonical, start_str, end_str))
            try_yfinance()

        if downloaded is None:
            if last_no_data is not None:
                raise last_no_data
            if first_error is not None:
                raise first_error
            raise NoMarketDataError(symbol, canonical, "no OHLCV rows from any fallback")

        # Only cache real data; never persist an empty frame.
        if downloaded.empty or "Close" not in downloaded.columns:
            raise NoMarketDataError(
                symbol, canonical, "no OHLCV rows from any fallback"
            )
        downloaded.to_csv(data_file, index=False, encoding="utf-8")
        data = downloaded

    data = _clean_dataframe(data)

    # Filter to curr_date to prevent look-ahead bias in backtesting
    data = data[data["Date"] <= curr_date_dt]

    return data


def filter_financials_by_date(data: pd.DataFrame, curr_date: str) -> pd.DataFrame:
    """Drop financial statement columns (fiscal period timestamps) after curr_date.

    yfinance financial statements use fiscal period end dates as columns.
    Columns after curr_date represent future data and are removed to
    prevent look-ahead bias.
    """
    if not curr_date or data.empty:
        return data
    cutoff = pd.Timestamp(curr_date)
    mask = pd.to_datetime(data.columns, errors="coerce") <= cutoff
    return data.loc[:, mask]


class StockstatsUtils:
    @staticmethod
    def get_stock_stats(
        symbol: Annotated[str, "ticker symbol for the company"],
        indicator: Annotated[
            str, "quantitative indicators based off of the stock data for the company"
        ],
        curr_date: Annotated[
            str, "curr date for retrieving stock price data, YYYY-mm-dd"
        ],
    ):
        data = load_ohlcv(symbol, curr_date)
        df = wrap(data)
        df["Date"] = df["Date"].dt.strftime("%Y-%m-%d")
        curr_date_str = pd.to_datetime(curr_date).strftime("%Y-%m-%d")

        df[indicator]  # trigger stockstats to calculate the indicator
        matching_rows = df[df["Date"].str.startswith(curr_date_str)]

        if not matching_rows.empty:
            indicator_value = matching_rows[indicator].values[0]
            return indicator_value
        else:
            return "N/A: Not a trading day (weekend or holiday)"

import json
import os
import time
import hashlib
import tempfile
from pathlib import Path
from typing import Annotated

# Import from vendor-specific modules
from .y_finance import (
    get_YFin_data_online,
    get_stock_stats_indicators_window,
    get_fundamentals as get_yfinance_fundamentals,
    get_balance_sheet as get_yfinance_balance_sheet,
    get_cashflow as get_yfinance_cashflow,
    get_income_statement as get_yfinance_income_statement,
    get_insider_transactions as get_yfinance_insider_transactions,
)
from .stooq import get_stooq_data_online
from .tencent_hk import get_tencent_hk_data_online
from .tencent_us import get_tencent_us_data_online
from .tencent_a_share import get_tencent_a_share_data_online
from .baostock_a_share import get_baostock_a_share_data_online
from .mootdx_a_share import get_mootdx_a_share_data_online
from .okx import get_okx_data_online
from .binance_public import get_binance_data_online
from .rsshub_news import get_news_rsshub, get_global_news_rsshub
from .nasdaq import (
    get_nasdaq_data_online,
    get_nasdaq_fundamentals,
    get_nasdaq_fundamental_proxy,
)
from .a_share import (
    get_a_share_data_online,
    get_a_share_indicator,
    get_a_share_fundamentals,
    get_a_share_balance_sheet,
    get_a_share_cashflow,
    get_a_share_income_statement,
    get_a_share_news,
)
from .yfinance_news import get_news_yfinance, get_global_news_yfinance
from .gdelt_news import get_news_gdelt, get_global_news_gdelt
from .fred import get_macro_data_fred
from .sec_edgar import (
    get_sec_fundamentals,
    get_sec_balance_sheet,
    get_sec_cashflow,
    get_sec_income_statement,
    get_sec_insider_transactions,
)
from .alpha_vantage import (
    get_stock as get_alpha_vantage_stock,
    get_indicator as get_alpha_vantage_indicator,
    get_fundamentals as get_alpha_vantage_fundamentals,
    get_balance_sheet as get_alpha_vantage_balance_sheet,
    get_cashflow as get_alpha_vantage_cashflow,
    get_income_statement as get_alpha_vantage_income_statement,
    get_insider_transactions as get_alpha_vantage_insider_transactions,
    get_news as get_alpha_vantage_news,
    get_global_news as get_alpha_vantage_global_news,
)
from .alpha_vantage_common import AlphaVantageRateLimitError
from .symbol_utils import NoMarketDataError, is_a_share_symbol, normalize_symbol
from .utils import ensure_writable_directory

# Configuration and routing logic
from .config import get_config

# Tools organized by category
TOOLS_CATEGORIES = {
    "core_stock_apis": {
        "description": "OHLCV stock price data",
        "tools": [
            "get_stock_data"
        ]
    },
    "technical_indicators": {
        "description": "Technical analysis indicators",
        "tools": [
            "get_indicators"
        ]
    },
    "fundamental_data": {
        "description": "Company fundamentals",
        "tools": [
            "get_fundamentals",
            "get_balance_sheet",
            "get_cashflow",
            "get_income_statement"
        ]
    },
    "news_data": {
        "description": "News and insider data",
        "tools": [
            "get_news",
            "get_global_news",
            "get_insider_transactions",
        ]
    },
    "macro_data": {
        "description": "Macro-economic indicators",
        "tools": [
            "get_macro_data",
        ]
    }
}

VENDOR_LIST = [
    "a_share",
    "yfinance",
    "nasdaq",
    "stooq",
    "tencent_hk",
    "tencent_us",
    "sec",
    "gdelt",
    "tencent_a_share",
    "baostock",
    "mootdx",
    "okx",
    "binance",
    "rsshub",
    "fred",
    "alpha_vantage",
]

# Mapping of methods to their vendor-specific implementations
VENDOR_METHODS = {
    # core_stock_apis
    "get_stock_data": {
        "a_share": get_a_share_data_online,
        "yfinance": get_YFin_data_online,
        "tencent_hk": get_tencent_hk_data_online,
        "tencent_us": get_tencent_us_data_online,
        "nasdaq": get_nasdaq_data_online,
        "tencent_a_share": get_tencent_a_share_data_online,
        "baostock": get_baostock_a_share_data_online,
        "mootdx": get_mootdx_a_share_data_online,
        "okx": get_okx_data_online,
        "binance": get_binance_data_online,
        "alpha_vantage": get_alpha_vantage_stock,
        "stooq": get_stooq_data_online,
    },
    # technical_indicators
    "get_indicators": {
        "a_share": get_a_share_indicator,
        "alpha_vantage": get_alpha_vantage_indicator,
        "yfinance": get_stock_stats_indicators_window,
    },
    # fundamental_data
    "get_fundamentals": {
        "a_share": get_a_share_fundamentals,
        "yfinance": get_yfinance_fundamentals,
        "sec": get_sec_fundamentals,
        "nasdaq": get_nasdaq_fundamentals,
        "alpha_vantage": get_alpha_vantage_fundamentals,
    },
    "get_balance_sheet": {
        "a_share": get_a_share_balance_sheet,
        "yfinance": get_yfinance_balance_sheet,
        "sec": get_sec_balance_sheet,
        "nasdaq": get_nasdaq_fundamental_proxy,
        "alpha_vantage": get_alpha_vantage_balance_sheet,
    },
    "get_cashflow": {
        "a_share": get_a_share_cashflow,
        "yfinance": get_yfinance_cashflow,
        "sec": get_sec_cashflow,
        "nasdaq": get_nasdaq_fundamental_proxy,
        "alpha_vantage": get_alpha_vantage_cashflow,
    },
    "get_income_statement": {
        "a_share": get_a_share_income_statement,
        "yfinance": get_yfinance_income_statement,
        "sec": get_sec_income_statement,
        "nasdaq": get_nasdaq_fundamental_proxy,
        "alpha_vantage": get_alpha_vantage_income_statement,
    },
    # news_data
    "get_news": {
        "a_share": get_a_share_news,
        "rsshub": get_news_rsshub,
        "yfinance": get_news_yfinance,
        "gdelt": get_news_gdelt,
        "alpha_vantage": get_alpha_vantage_news,
    },
    "get_global_news": {
        "rsshub": get_global_news_rsshub,
        "yfinance": get_global_news_yfinance,
        "gdelt": get_global_news_gdelt,
        "alpha_vantage": get_alpha_vantage_global_news,
    },
    "get_insider_transactions": {
        "yfinance": get_yfinance_insider_transactions,
        "sec": get_sec_insider_transactions,
        "alpha_vantage": get_alpha_vantage_insider_transactions,
    },
    "get_macro_data": {
        "fred": get_macro_data_fred,
    },
}

A_SHARE_VENDOR_FALLBACKS = {
    "get_stock_data": ["a_share", "tencent_a_share", "mootdx", "baostock", "stooq", "yfinance"],
    "get_indicators": ["a_share", "yfinance"],
    "get_fundamentals": ["a_share", "yfinance"],
    "get_balance_sheet": ["a_share", "yfinance"],
    "get_cashflow": ["a_share", "yfinance"],
    "get_income_statement": ["a_share", "yfinance"],
    "get_news": ["a_share", "rsshub", "gdelt", "yfinance"],
}

CRYPTO_VENDOR_FALLBACKS = {
    "get_stock_data": ["okx", "binance", "yfinance"],
}

HK_VENDOR_FALLBACKS = {
    "get_stock_data": ["tencent_hk", "yfinance"],
}

LOW_RATE_LIMIT_VENDOR_FALLBACKS = {
    "get_stock_data": ["tencent_us", "nasdaq", "stooq", "yfinance", "alpha_vantage"],
    "get_indicators": ["yfinance", "alpha_vantage"],
    "get_fundamentals": ["sec", "nasdaq", "yfinance", "alpha_vantage"],
    "get_balance_sheet": ["sec", "nasdaq", "yfinance", "alpha_vantage"],
    "get_cashflow": ["sec", "nasdaq", "yfinance", "alpha_vantage"],
    "get_income_statement": ["sec", "nasdaq", "yfinance", "alpha_vantage"],
    "get_news": ["rsshub", "gdelt", "yfinance", "alpha_vantage"],
    "get_global_news": ["rsshub", "gdelt", "yfinance", "alpha_vantage"],
    "get_insider_transactions": ["sec", "yfinance", "alpha_vantage"],
    "get_macro_data": ["fred"],
}

_RATE_LIMIT_MARKERS = (
    "rate limit",
    "rate-limited",
    "too many requests",
    "http error 429",
    "status code 429",
    " 429",
    "429:",
)

_PUBLIC_SOURCE_BLOCK_MARKERS = (
    "http error 403",
    "403 client error",
    "status code 403",
    " 403",
    "403:",
    "forbidden",
    "blocked",
    "captcha",
    "cloudflare",
    "access denied",
    "javascript to verify",
    "temporarily unavailable",
    "service unavailable",
    "http error 503",
    "503 service unavailable",
    "timeout",
    "timed out",
    "read timed out",
    "connection aborted",
    "connection reset",
    "connection refused",
    "remote end closed",
    "max retries exceeded",
)

_VENDOR_COOLDOWNS: dict[tuple[str, str], float] = {}
_VENDOR_RESULT_CACHE: dict[tuple[str, str, str, str], tuple[float, object]] = {}
_VENDOR_LAST_CALLS: dict[str, float] = {}
_DISK_CACHE_HITS = 0
_DISK_CACHE_WRITES = 0
_DISK_CACHE_ERRORS = 0

_DEFAULT_VENDOR_CACHE_TTLS = {
    "get_stock_data": 60,
    "get_indicators": 300,
    "get_fundamentals": 3600,
    "get_balance_sheet": 3600,
    "get_cashflow": 3600,
    "get_income_statement": 3600,
    "get_news": 300,
    "get_global_news": 300,
    "get_insider_transactions": 3600,
    "get_macro_data": 3600,
}

_DEFAULT_VENDOR_MIN_INTERVALS = {
    "a_share": 0.2,
    "tencent_a_share": 0.2,
    "baostock": 0.2,
    "mootdx": 0.2,
    "tencent_us": 0.2,
    "tencent_hk": 0.2,
    "nasdaq": 0.5,
    "stooq": 1.0,
    "sec": 0.5,
    "rsshub": 0.5,
    "gdelt": 0.5,
    "fred": 1.0,
    "okx": 0.2,
    "binance": 0.2,
    "yfinance": 2.0,
    "alpha_vantage": 12.0,
}


def _cooldown_seconds() -> int:
    raw = os.environ.get("TRADINGAGENTS_VENDOR_COOLDOWN_SECONDS", "600")
    try:
        return max(0, int(raw))
    except ValueError:
        return 600


def _clear_vendor_cooldowns() -> None:
    """Test helper: clear in-memory vendor rate-limit cooldowns."""
    _VENDOR_COOLDOWNS.clear()


def _clear_vendor_result_cache() -> None:
    """Test helper: clear in-memory successful vendor result cache."""
    _VENDOR_RESULT_CACHE.clear()


def _clear_vendor_throttle_state() -> None:
    """Test helper: clear in-memory vendor pacing state."""
    _VENDOR_LAST_CALLS.clear()


def _clear_vendor_disk_cache_stats() -> None:
    """Test helper: clear in-memory disk cache counters."""
    global _DISK_CACHE_HITS, _DISK_CACHE_WRITES, _DISK_CACHE_ERRORS
    _DISK_CACHE_HITS = 0
    _DISK_CACHE_WRITES = 0
    _DISK_CACHE_ERRORS = 0


def _is_rate_limit_text(text: str) -> bool:
    lowered = str(text or "").lower()
    return any(marker in lowered for marker in _RATE_LIMIT_MARKERS)


def _is_public_source_block_text(text: str, vendor: str = "") -> bool:
    lowered = str(text or "").lower()
    if any(marker in lowered for marker in _PUBLIC_SOURCE_BLOCK_MARKERS):
        return True
    if vendor == "stooq" and (
        "404 client error" in lowered or "not found for url" in lowered
    ):
        return True
    return False


def _should_cooldown_vendor_text(text: str, vendor: str = "") -> bool:
    return _is_rate_limit_text(text) or _is_public_source_block_text(text, vendor)


def _mark_vendor_cooldown(method: str, vendor: str) -> None:
    seconds = _cooldown_seconds()
    if seconds <= 0:
        return
    _VENDOR_COOLDOWNS[(method, vendor)] = time.time() + seconds


def _vendor_in_cooldown(method: str, vendor: str) -> bool:
    until = _VENDOR_COOLDOWNS.get((method, vendor))
    if until is None:
        return False
    if until <= time.time():
        _VENDOR_COOLDOWNS.pop((method, vendor), None)
        return False
    return True


def _vendor_cache_ttl_seconds(method: str) -> int:
    method_env = f"TRADINGAGENTS_VENDOR_CACHE_SECONDS_{method.upper()}"
    raw = os.environ.get(method_env)
    if raw is None:
        raw = os.environ.get("TRADINGAGENTS_VENDOR_CACHE_SECONDS")
    if raw is None or raw == "":
        return _DEFAULT_VENDOR_CACHE_TTLS.get(method, 120)
    try:
        return max(0, int(raw))
    except ValueError:
        return _DEFAULT_VENDOR_CACHE_TTLS.get(method, 120)


def _vendor_disk_cache_enabled() -> bool:
    raw = os.environ.get("TRADINGAGENTS_VENDOR_DISK_CACHE_ENABLED", "1")
    return raw.strip().lower() not in {"0", "false", "no", "off"}


def _vendor_disk_cache_dir() -> Path:
    configured = os.environ.get("TRADINGAGENTS_VENDOR_DISK_CACHE_DIR")
    local_root = os.environ.get("LOCALAPPDATA")
    local_default = (
        os.path.join(local_root, "TradingAgents", "vendor_cache")
        if local_root
        else os.path.join(os.path.expanduser("~"), ".tradingagents", "vendor_cache")
    )
    primary = configured or local_default
    project_fallback = Path(__file__).resolve().parents[2] / ".vendor_cache"
    try:
        return Path(
            ensure_writable_directory(
                primary,
                project_fallback,
            )
        )
    except Exception:
        return Path(
            ensure_writable_directory(
                Path(tempfile.gettempdir()) / "tradingagents_vendor_cache"
            )
        )


def _cache_key(method: str, vendor_config: str, args: tuple, kwargs: dict) -> tuple[str, str, str, str]:
    def normalize(value):
        try:
            return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
        except TypeError:
            return repr(value)

    return (
        method,
        vendor_config,
        normalize(args),
        normalize(kwargs),
    )


def _disk_cache_path(key: tuple[str, str, str, str]) -> Path:
    digest = hashlib.sha256(json.dumps(key, ensure_ascii=False).encode("utf-8")).hexdigest()
    return _vendor_disk_cache_dir() / f"{digest}.json"


def _serialize_cache_result(result):
    if isinstance(result, (str, int, float, bool)) or result is None:
        return result
    if isinstance(result, (dict, list)):
        json.dumps(result, ensure_ascii=False, default=str)
        return result
    raise TypeError(f"result type {type(result).__name__} is not disk-cacheable")


def _get_cached_result(key: tuple[str, str, str, str]):
    cached = _VENDOR_RESULT_CACHE.get(key)
    if cached is None:
        return None
    expires_at, result = cached
    if expires_at <= time.time():
        _VENDOR_RESULT_CACHE.pop(key, None)
        return None
    return result


def _get_disk_cached_result(method: str, key: tuple[str, str, str, str]):
    global _DISK_CACHE_HITS, _DISK_CACHE_ERRORS
    if not _vendor_disk_cache_enabled():
        return None
    ttl = _vendor_cache_ttl_seconds(method)
    if ttl <= 0:
        return None
    try:
        path = _disk_cache_path(key)
        if not path.exists():
            return None
        payload = json.loads(path.read_text(encoding="utf-8"))
        expires_at = float(payload.get("expires_at") or 0)
        if expires_at <= time.time():
            try:
                path.unlink()
            except OSError:
                pass
            return None
        _DISK_CACHE_HITS += 1
        return payload.get("result")
    except Exception:
        _DISK_CACHE_ERRORS += 1
        return None


def _store_cached_result(method: str, key: tuple[str, str, str, str], result) -> None:
    ttl = _vendor_cache_ttl_seconds(method)
    if ttl <= 0:
        return
    _VENDOR_RESULT_CACHE[key] = (time.time() + ttl, result)
    _store_disk_cached_result(method, key, result, ttl)


def _store_disk_cached_result(method: str, key: tuple[str, str, str, str], result, ttl: int) -> None:
    global _DISK_CACHE_WRITES, _DISK_CACHE_ERRORS
    if not _vendor_disk_cache_enabled() or ttl <= 0:
        return
    try:
        payload = {
            "method": method,
            "vendor_config": key[1],
            "created_at": time.time(),
            "expires_at": time.time() + ttl,
            "result": _serialize_cache_result(result),
        }
        path = _disk_cache_path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as handle:
            json.dump(payload, handle, ensure_ascii=False)
            temp_name = handle.name
        os.replace(temp_name, path)
        _DISK_CACHE_WRITES += 1
    except Exception:
        _DISK_CACHE_ERRORS += 1


def _vendor_env_suffix(vendor: str) -> str:
    return "".join(ch if ch.isalnum() else "_" for ch in vendor.upper())


def _vendor_min_interval_seconds(vendor: str) -> float:
    vendor_key = _vendor_env_suffix(vendor)
    raw = os.environ.get(f"TRADINGAGENTS_VENDOR_MIN_INTERVAL_SECONDS_{vendor_key}")
    if raw is None:
        raw = os.environ.get("TRADINGAGENTS_VENDOR_MIN_INTERVAL_SECONDS")
    if raw is None or raw == "":
        return float(_DEFAULT_VENDOR_MIN_INTERVALS.get(vendor, 0.0))
    try:
        return max(0.0, float(raw))
    except ValueError:
        return float(_DEFAULT_VENDOR_MIN_INTERVALS.get(vendor, 0.0))


def _throttle_vendor_call(vendor: str) -> None:
    interval = _vendor_min_interval_seconds(vendor)
    if interval <= 0:
        return
    now = time.time()
    last = _VENDOR_LAST_CALLS.get(vendor)
    if last is not None:
        wait_seconds = interval - (now - last)
        if wait_seconds > 0:
            time.sleep(wait_seconds)
    _VENDOR_LAST_CALLS[vendor] = time.time()


def get_vendor_throttle_snapshot() -> dict:
    """Return configured vendor pacing state for diagnostics."""
    now = time.time()
    rows: list[dict] = []
    for vendor in VENDOR_LIST:
        interval = _vendor_min_interval_seconds(vendor)
        if interval <= 0:
            continue
        last = _VENDOR_LAST_CALLS.get(vendor)
        ready_in = 0.0
        if last is not None:
            ready_in = max(0.0, last + interval - now)
        rows.append(
            {
                "vendor": vendor,
                "min_interval_seconds": interval,
                "ready_in_seconds": round(ready_in, 3),
            }
        )
    return {
        "enabled_vendors": len(rows),
        "vendors": sorted(rows, key=lambda item: str(item["vendor"])),
    }


def get_vendor_cache_snapshot() -> dict:
    """Return active successful-result cache entries for diagnostics."""
    now = time.time()
    rows: list[dict] = []
    by_method: dict[str, int] = {}
    for key, (expires_at, _result) in list(_VENDOR_RESULT_CACHE.items()):
        remaining = int(max(0, expires_at - now))
        if remaining <= 0:
            _VENDOR_RESULT_CACHE.pop(key, None)
            continue
        method = key[0]
        vendor_config = key[1]
        by_method[method] = by_method.get(method, 0) + 1
        rows.append(
            {
                "method": method,
                "vendor_config": vendor_config,
                "remaining_seconds": remaining,
            }
        )
    disk_entries = 0
    disk_dir = ""
    disk_enabled = _vendor_disk_cache_enabled()
    if disk_enabled:
        try:
            disk_path = _vendor_disk_cache_dir()
            disk_dir = str(disk_path)
            for path in disk_path.glob("*.json"):
                try:
                    payload = json.loads(path.read_text(encoding="utf-8"))
                    if float(payload.get("expires_at") or 0) > now:
                        disk_entries += 1
                except Exception:
                    continue
        except Exception:
            disk_dir = ""
    return {
        "entries": len(rows),
        "by_method": by_method,
        "items": sorted(rows, key=lambda item: (str(item["method"]), int(item["remaining_seconds"]))),
        "disk": {
            "enabled": disk_enabled,
            "entries": disk_entries,
            "hits": _DISK_CACHE_HITS,
            "writes": _DISK_CACHE_WRITES,
            "errors": _DISK_CACHE_ERRORS,
            "dir": disk_dir,
        },
    }


def get_vendor_cooldown_snapshot() -> list[dict]:
    """Return active vendor cooldowns for diagnostics."""
    now = time.time()
    rows: list[dict] = []
    for (method, vendor), until in list(_VENDOR_COOLDOWNS.items()):
        remaining = int(max(0, until - now))
        if remaining <= 0:
            _VENDOR_COOLDOWNS.pop((method, vendor), None)
            continue
        rows.append(
            {
                "scope": "vendor_router",
                "method": method,
                "vendor": vendor,
                "remaining_seconds": remaining,
            }
        )
    return sorted(rows, key=lambda item: (str(item["method"]), str(item["vendor"])))


def get_data_source_chains() -> dict[str, list[str]]:
    """Expose the current free/low-rate-limit fallback chains for the UI."""
    return {
        "stock": list(LOW_RATE_LIMIT_VENDOR_FALLBACKS["get_stock_data"]),
        "a_share_stock": list(A_SHARE_VENDOR_FALLBACKS["get_stock_data"]),
        "crypto_stock": list(CRYPTO_VENDOR_FALLBACKS["get_stock_data"]),
        "hk_stock": list(HK_VENDOR_FALLBACKS["get_stock_data"]),
        "indicators": list(LOW_RATE_LIMIT_VENDOR_FALLBACKS["get_indicators"]),
        "fundamentals": list(LOW_RATE_LIMIT_VENDOR_FALLBACKS["get_fundamentals"]),
        "a_share_fundamentals": list(A_SHARE_VENDOR_FALLBACKS["get_fundamentals"]),
        "news": list(LOW_RATE_LIMIT_VENDOR_FALLBACKS["get_news"]),
        "a_share_news": list(A_SHARE_VENDOR_FALLBACKS["get_news"]),
        "insider": list(LOW_RATE_LIMIT_VENDOR_FALLBACKS["get_insider_transactions"]),
        "macro": list(LOW_RATE_LIMIT_VENDOR_FALLBACKS["get_macro_data"]),
    }


def _is_crypto_market_symbol(symbol: str) -> bool:
    canonical = normalize_symbol(str(symbol or "")).upper().replace("/", "-")
    if "-" not in canonical:
        return False
    base, quote = canonical.split("-", 1)
    return bool(base) and quote in {"USD", "USDT", "USDC", "BTC", "ETH", "BNB"}


def _is_hk_market_symbol(symbol: str) -> bool:
    return normalize_symbol(str(symbol or "")).upper().endswith(".HK")


def get_category_for_method(method: str) -> str:
    """Get the category that contains the specified method."""
    for category, info in TOOLS_CATEGORIES.items():
        if method in info["tools"]:
            return category
    raise ValueError(f"Method '{method}' not found in any category")

def get_vendor(category: str, method: str = None) -> str:
    """Get the configured vendor for a data category or specific tool method.
    Tool-level configuration takes precedence over category-level.
    """
    config = get_config()

    # Check tool-level configuration first (if method provided)
    if method:
        tool_vendors = config.get("tool_vendors", {})
        if method in tool_vendors:
            return tool_vendors[method]

    # Fall back to category-level configuration
    return config.get("data_vendors", {}).get(category, "default")


def _result_looks_missing(method: str, vendor: str, result) -> bool:
    """Detect placeholder/error returns so the router can keep searching."""
    if result is None:
        return True
    if isinstance(result, (dict, list)):
        if not result:
            return True
        if isinstance(result, dict):
            if any(key in result for key in ("Error Message", "Note", "Information")):
                return True
            if "feed" in result and not result.get("feed"):
                return True
        return False
    if not isinstance(result, str):
        return False

    text = result.strip()
    if not text:
        return True
    lowered = text.lower()

    if lowered.startswith(("error ", "error:", "error fetching", "error retrieving")):
        return True
    if "api key" in lowered and "not set" in lowered:
        return True
    if _should_cooldown_vendor_text(lowered, vendor):
        return True

    missing_markers = (
        "no news found",
        "no insider transactions reported",
        "no global news found",
        "no market data found",
        "no data found",
        "no data available",
        "no fundamentals",
        "not enough sec facts",
    )
    if any(marker in lowered for marker in missing_markers):
        return True

    if text.startswith("{"):
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            return False
        return _result_looks_missing(method, vendor, parsed)

    return False


def route_to_vendor(method: str, *args, **kwargs):
    """Route method calls to appropriate vendor implementation with fallback support."""
    category = get_category_for_method(method)
    vendor_config = get_vendor(category, method)
    primary_vendors = [v.strip() for v in vendor_config.split(',') if v.strip()]

    if method not in VENDOR_METHODS:
        raise ValueError(f"Method '{method}' not supported")

    cache_key = _cache_key(method, vendor_config, args, kwargs)
    cached_result = _get_cached_result(cache_key)
    if cached_result is not None:
        return cached_result
    disk_cached_result = _get_disk_cached_result(method, cache_key)
    if disk_cached_result is not None:
        _VENDOR_RESULT_CACHE[cache_key] = (
            time.time() + _vendor_cache_ttl_seconds(method),
            disk_cached_result,
        )
        return disk_cached_result

    # Build fallback chain: primary vendors first, then remaining available vendors
    all_available_vendors = list(VENDOR_METHODS[method].keys())
    if vendor_config == "default" or not primary_vendors:
        fallback_vendors = list(LOW_RATE_LIMIT_VENDOR_FALLBACKS.get(method, []))
    else:
        fallback_vendors = primary_vendors.copy()
    is_a_share_request = (
        bool(args)
        and is_a_share_symbol(str(args[0]))
        and "a_share" in all_available_vendors
    )
    is_crypto_request = (
        bool(args)
        and method in CRYPTO_VENDOR_FALLBACKS
        and _is_crypto_market_symbol(str(args[0]))
    )
    is_hk_request = (
        bool(args)
        and method in HK_VENDOR_FALLBACKS
        and _is_hk_market_symbol(str(args[0]))
    )
    if is_a_share_request:
        allowed = A_SHARE_VENDOR_FALLBACKS.get(method, ["a_share"])
        fallback_vendors = list(allowed)
    elif is_hk_request:
        fallback_vendors = [
            vendor for vendor in HK_VENDOR_FALLBACKS[method] if vendor in all_available_vendors
        ]
    elif is_crypto_request:
        fallback_vendors = [
            vendor for vendor in CRYPTO_VENDOR_FALLBACKS[method] if vendor in all_available_vendors
        ]
    for vendor in all_available_vendors:
        if is_a_share_request and vendor not in A_SHARE_VENDOR_FALLBACKS.get(method, ["a_share"]):
            continue
        if is_hk_request and vendor not in HK_VENDOR_FALLBACKS.get(method, []):
            continue
        if is_crypto_request and vendor not in CRYPTO_VENDOR_FALLBACKS.get(method, []):
            continue
        if vendor not in fallback_vendors:
            fallback_vendors.append(vendor)

    last_no_data: NoMarketDataError | None = None
    first_error: Exception | None = None
    for vendor in fallback_vendors:
        if vendor not in VENDOR_METHODS[method]:
            continue
        if _vendor_in_cooldown(method, vendor):
            continue

        vendor_impl = VENDOR_METHODS[method][vendor]
        impl_func = vendor_impl[0] if isinstance(vendor_impl, list) else vendor_impl

        try:
            _throttle_vendor_call(vendor)
            result = impl_func(*args, **kwargs)
            if _result_looks_missing(method, vendor, result):
                if isinstance(result, str) and _should_cooldown_vendor_text(result, vendor):
                    _mark_vendor_cooldown(method, vendor)
                if args and method != "get_macro_data":
                    symbol = str(args[0])
                    last_no_data = NoMarketDataError(
                        symbol,
                        normalize_symbol(symbol),
                        f"{vendor} returned no usable {method} data",
                    )
                else:
                    last_no_data = NoMarketDataError(
                        method,
                        method,
                        f"{vendor} returned no usable {method} data",
                    )
                continue
            _store_cached_result(method, cache_key, result)
            return result
        except AlphaVantageRateLimitError:
            _mark_vendor_cooldown(method, vendor)
            continue  # Rate limits: try the next vendor
        except NoMarketDataError as e:
            if _should_cooldown_vendor_text(str(e), vendor):
                _mark_vendor_cooldown(method, vendor)
            last_no_data = e  # No data here; another vendor may have it
            continue
        except Exception as e:
            if _should_cooldown_vendor_text(str(e), vendor):
                _mark_vendor_cooldown(method, vendor)
            # A fallback vendor failing for an incidental reason (e.g. no API
            # key configured) must not crash the call when another vendor
            # already determined the symbol simply has no data. Remember the
            # first error so a genuine primary-vendor failure still surfaces.
            if first_error is None:
                first_error = e
            continue

    # If any vendor reported "no data", the symbol is genuinely unavailable.
    # Return one explicit, instructive sentinel rather than a vendor-specific
    # empty string, so the agent reports "unavailable" instead of inventing a
    # value. This takes precedence over incidental fallback errors.
    if last_no_data is not None:
        sym = last_no_data.symbol
        canonical = last_no_data.canonical
        resolved = "" if canonical == sym else f" (resolved to '{canonical}')"
        data_kind = {
            "get_stock_data": "market price data",
            "get_indicators": "technical indicator data",
            "get_fundamentals": "fundamental data",
            "get_balance_sheet": "balance sheet data",
            "get_cashflow": "cash flow data",
            "get_income_statement": "income statement data",
            "get_news": "news data",
            "get_global_news": "global news data",
            "get_insider_transactions": "insider transaction data",
            "get_macro_data": "macro data",
        }.get(method, "data")
        searched = ", ".join(v for v in fallback_vendors if v in VENDOR_METHODS[method])
        return (
            f"NO_DATA_AVAILABLE: No {data_kind} found for '{sym}'{resolved} from "
            f"any configured free/reachable vendor ({searched}). Do not estimate "
            f"or fabricate values; report that this data is unavailable."
        )

    # No vendor returned data and none reported clean "no data"; surface the
    # first real error (e.g. the primary vendor's network failure).
    if first_error is not None:
        raise first_error

    raise RuntimeError(f"No available vendor for '{method}'")

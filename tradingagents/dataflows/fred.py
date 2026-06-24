from __future__ import annotations

import os
import json
import random
import re
import shutil
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated, Any
from uuid import uuid4

import requests

from .symbol_utils import NoMarketDataError
from .utils import ensure_writable_directory, project_local_state_dir, public_data_timeout


API_BASE_URL = "https://api.stlouisfed.org/fred/series/observations"

DEFAULT_FRED_SERIES: dict[str, str] = {
    "FEDFUNDS": "Federal Funds Effective Rate",
    "DGS2": "2-Year Treasury Constant Maturity Rate",
    "DGS10": "10-Year Treasury Constant Maturity Rate",
    "T10Y2Y": "10-Year minus 2-Year Treasury Spread",
    "CPIAUCSL": "Consumer Price Index",
    "PCEPILFE": "Core PCE Price Index",
    "UNRATE": "Unemployment Rate",
    "PAYEMS": "Nonfarm Payrolls",
    "GDPC1": "Real GDP",
    "INDPRO": "Industrial Production",
    "UMCSENT": "University of Michigan Consumer Sentiment",
    "DCOILWTICO": "WTI Crude Oil Price",
    "DTWEXBGS": "Nominal Broad U.S. Dollar Index",
    "M2SL": "M2 Money Stock",
    "BAMLH0A0HYM2": "ICE BofA US High Yield Option-Adjusted Spread",
    "VIXCLS": "CBOE Volatility Index",
    "NFCI": "Chicago Fed National Financial Conditions Index",
}

_FRED_RATE_LOCK = threading.Lock()
_FRED_LAST_REQUEST_AT = 0.0
_SERIES_ID_RE = re.compile(r"[^A-Z0-9_.-]+")


def _api_key() -> str:
    key = os.environ.get("FRED_API_KEY") or os.environ.get("TRADINGAGENTS_FRED_API_KEY")
    if not key:
        raise NoMarketDataError(
            "FRED",
            "FRED",
            "FRED_API_KEY or TRADINGAGENTS_FRED_API_KEY is not configured",
        )
    return key


def _min_interval_seconds() -> float:
    raw = os.environ.get("TRADINGAGENTS_FRED_MIN_INTERVAL_SECONDS", "1.0")
    try:
        return max(0.0, float(raw))
    except ValueError:
        return 1.0


def _cache_ttl_seconds() -> int:
    raw = os.environ.get("TRADINGAGENTS_FRED_CACHE_TTL_SECONDS", "86400")
    try:
        return max(0, int(raw))
    except ValueError:
        return 86400


def _max_retries() -> int:
    raw = os.environ.get("TRADINGAGENTS_FRED_MAX_RETRIES", "3")
    try:
        return max(0, int(raw))
    except ValueError:
        return 3


def _backoff_base_seconds() -> float:
    raw = os.environ.get("TRADINGAGENTS_FRED_RATE_LIMIT_BACKOFF_BASE_SECONDS", "30")
    try:
        return max(0.0, float(raw))
    except ValueError:
        return 30.0


def _cache_dir() -> Path:
    configured = os.environ.get("TRADINGAGENTS_FRED_CACHE_DIR")
    local_root = os.environ.get("LOCALAPPDATA")
    default_dir = (
        Path(local_root) / "TradingAgents" / "fred_cache"
        if local_root
        else Path(os.path.expanduser("~")) / ".tradingagents" / "fred_cache"
    )
    fallback = project_local_state_dir("fred_cache")
    return Path(ensure_writable_directory(configured or default_dir, fallback))


def _series_cache_path(series_id: str) -> Path:
    safe = _SERIES_ID_RE.sub("_", series_id.upper()).strip("._-") or "SERIES"
    return _cache_dir() / f"{safe[:80]}.json"


def _cleanup_stale_temp_files(cache_dir: Path, max_age_seconds: int = 300) -> None:
    cutoff = time.time() - max_age_seconds
    for temp_path in cache_dir.glob("*.tmp"):
        try:
            if temp_path.stat().st_mtime < cutoff:
                temp_path.unlink(missing_ok=True)
        except OSError:
            pass


def _clear_fred_runtime_state() -> None:
    """Test helper: reset the in-process FRED limiter."""
    global _FRED_LAST_REQUEST_AT
    with _FRED_RATE_LOCK:
        _FRED_LAST_REQUEST_AT = 0.0


def _wait_for_rate_limit() -> None:
    global _FRED_LAST_REQUEST_AT
    interval = _min_interval_seconds()
    if interval <= 0:
        return
    with _FRED_RATE_LOCK:
        now = time.time()
        wait_seconds = interval - (now - _FRED_LAST_REQUEST_AT)
        if wait_seconds > 0:
            time.sleep(wait_seconds)
        _FRED_LAST_REQUEST_AT = time.time()


def _load_series_cache(series_id: str) -> dict:
    try:
        path = _series_cache_path(series_id)
        if not path.exists():
            return {}
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload.get("observations"), list):
            return {}
        return payload
    except Exception:
        return {}


def _store_series_cache(series_id: str, observations: list[dict]) -> None:
    path = _series_cache_path(series_id)
    payload = {
        "series_id": series_id,
        "fetched_at": time.time(),
        "observations": observations,
    }
    temp_path = path.with_name(f"{path.name}.{os.getpid()}.{uuid4().hex}.tmp")
    try:
        temp_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        try:
            os.replace(temp_path, path)
        except OSError:
            shutil.copyfile(temp_path, path)
            temp_path.unlink(missing_ok=True)
    except Exception:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _is_cache_fresh(payload: dict) -> bool:
    ttl = _cache_ttl_seconds()
    if ttl <= 0:
        return False
    fetched_at = float(payload.get("fetched_at") or 0)
    return bool(fetched_at and time.time() - fetched_at <= ttl)


def _filter_observations(observations: list[dict], start_date: str, end_date: str) -> list[dict]:
    return [
        item
        for item in observations
        if start_date <= str(item.get("date") or "") <= end_date
    ]


def _observation_dates(observations: list[dict]) -> list[str]:
    return sorted(str(item.get("date") or "") for item in observations if item.get("date"))


def _merge_observations(old: list[dict], new: list[dict]) -> list[dict]:
    by_date: dict[str, dict] = {}
    for item in old + new:
        date = str(item.get("date") or "")
        if date:
            by_date[date] = dict(item)
    return [by_date[date] for date in sorted(by_date)]


def _incremental_start_date(observations: list[dict], requested_start: str) -> str:
    dates = _observation_dates(observations)
    if not dates:
        return requested_start
    latest = dates[-1]
    try:
        buffered = datetime.strptime(latest, "%Y-%m-%d").date() - timedelta(days=14)
        return max(requested_start, buffered.isoformat())
    except ValueError:
        return requested_start


def _series_ids(series: str | list[str] | tuple[str, ...] | None) -> list[str]:
    if series is None or series == "":
        return list(DEFAULT_FRED_SERIES)
    if isinstance(series, str):
        raw_items = series.replace(";", ",").replace("|", ",").split(",")
    else:
        raw_items = list(series)
    ids = []
    for item in raw_items:
        value = str(item or "").strip().upper()
        if value:
            ids.append(value)
    return ids or list(DEFAULT_FRED_SERIES)


def _date_window(curr_date: str, look_back_days: int | None) -> tuple[str, str]:
    end = datetime.strptime(curr_date, "%Y-%m-%d").date()
    days = 730 if look_back_days is None else max(30, int(look_back_days))
    start = end - timedelta(days=days)
    return start.isoformat(), end.isoformat()


def _numeric(value: Any) -> float | None:
    if value in (None, "", "."):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _fetch_observations(series_id: str, start_date: str, end_date: str, api_key: str) -> list[dict]:
    params = {
        "series_id": series_id,
        "api_key": api_key,
        "file_type": "json",
        "observation_start": start_date,
        "observation_end": end_date,
        "sort_order": "asc",
    }
    for attempt in range(_max_retries() + 1):
        _wait_for_rate_limit()
        response = requests.get(API_BASE_URL, params=params, timeout=public_data_timeout(5.0))
        if response.status_code == 429 and attempt < _max_retries():
            sleep_seconds = min(300.0, _backoff_base_seconds() * (2 ** attempt)) + random.uniform(0, 5)
            time.sleep(sleep_seconds)
            continue
        if response.status_code == 429:
            raise NoMarketDataError(series_id, series_id, "FRED rate limit exceeded after retries")
        break
    response.raise_for_status()
    payload = response.json()
    observations = payload.get("observations") or []
    if not isinstance(observations, list):
        raise NoMarketDataError(series_id, series_id, "FRED observations payload is malformed")
    return observations


def _get_observations(series_id: str, start_date: str, end_date: str) -> list[dict]:
    payload = _load_series_cache(series_id)
    cached_observations = payload.get("observations") or []
    if cached_observations and _is_cache_fresh(payload):
        filtered = _filter_observations(cached_observations, start_date, end_date)
        if filtered:
            return filtered

    fetch_start = _incremental_start_date(cached_observations, start_date)
    api_key = _api_key()
    fresh_observations = _fetch_observations(series_id, fetch_start, end_date, api_key)
    merged = _merge_observations(cached_observations, fresh_observations)
    if merged:
        try:
            _store_series_cache(series_id, merged)
        except OSError:
            pass
    return _filter_observations(merged, start_date, end_date)


def get_fred_cache_snapshot() -> dict:
    try:
        cache_dir = _cache_dir()
        _cleanup_stale_temp_files(cache_dir)
        entries = list(cache_dir.glob("*.json"))
    except Exception as exc:
        return {
            "enabled": True,
            "error": str(exc),
            "entries": 0,
            "dir": "",
            "min_interval_seconds": _min_interval_seconds(),
            "cache_ttl_seconds": _cache_ttl_seconds(),
        }
    return {
        "enabled": True,
        "entries": len(entries),
        "temp_entries": len(list(cache_dir.glob("*.tmp"))),
        "dir": str(cache_dir),
        "min_interval_seconds": _min_interval_seconds(),
        "cache_ttl_seconds": _cache_ttl_seconds(),
        "max_retries": _max_retries(),
    }


def _latest_pair(observations: list[dict]) -> tuple[dict | None, dict | None]:
    usable = [item for item in observations if _numeric(item.get("value")) is not None]
    if not usable:
        return None, None
    latest = usable[-1]
    previous = usable[-2] if len(usable) >= 2 else None
    return latest, previous


def get_macro_data_fred(
    curr_date: Annotated[str, "Current date in yyyy-mm-dd format"],
    look_back_days: Annotated[int | None, "Days to look back; omit for default"] = None,
    series: Annotated[str | list[str] | None, "Comma-separated FRED series ids; omit for defaults"] = None,
) -> str:
    """Return a FRED macro snapshot for macro/news/economic-cycle analysts."""
    try:
        start_date, end_date = _date_window(curr_date, look_back_days)
    except Exception as exc:
        return (
            "NO_DATA_AVAILABLE: FRED macro data unavailable. "
            f"Reason: {exc}. Do not estimate or fabricate macro values."
        )

    rows: list[str] = []
    errors: list[str] = []
    for series_id in _series_ids(series):
        try:
            observations = _get_observations(series_id, start_date, end_date)
            latest, previous = _latest_pair(observations)
            if latest is None:
                errors.append(f"{series_id}: no usable observations")
                continue
            latest_value = _numeric(latest.get("value"))
            previous_value = _numeric(previous.get("value")) if previous else None
            change = ""
            if latest_value is not None and previous_value is not None:
                change = f"{latest_value - previous_value:+.4g}"
            rows.append(
                "| {sid} | {name} | {date} | {value} | {prev} | {change} |".format(
                    sid=series_id,
                    name=DEFAULT_FRED_SERIES.get(series_id, series_id),
                    date=latest.get("date", ""),
                    value=latest.get("value", ""),
                    prev=previous.get("value", "") if previous else "",
                    change=change,
                )
            )
        except Exception as exc:  # noqa: BLE001 - keep other series usable
            errors.append(f"{series_id}: {exc}")

    if not rows:
        detail = "; ".join(errors[:5]) or "no usable FRED observations"
        return (
            "NO_DATA_AVAILABLE: FRED macro data unavailable from the configured "
            f"free API. Reason: {detail}. Do not estimate or fabricate macro values."
        )

    lines = [
        "# FRED Macro Data Snapshot",
        "",
        "Source: Federal Reserve Bank of St. Louis FRED API (free, API key required)",
        f"Observation window: {start_date} to {end_date}",
        f"Retrieved at: {datetime.now(timezone.utc).isoformat(timespec='seconds')}",
        "Data policy: FRED macro series have release lags; use observation dates, not retrieval time, as the economic timestamp.",
        "",
        "| Series | Name | Latest observation date | Latest value | Previous value | Change |",
        "|---|---|---:|---:|---:|---:|",
    ]
    lines.extend(rows)
    if errors:
        lines.extend(["", "## Missing or delayed series"])
        lines.extend(f"- {item}" for item in errors[:10])
    return "\n".join(lines)

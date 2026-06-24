from __future__ import annotations

from datetime import datetime, timedelta
import time
from typing import Iterable

import requests

from .symbol_utils import NoMarketDataError
from .utils import public_data_timeout


_DOC_API = "https://api.gdeltproject.org/api/v2/doc/doc"
_UA = "tradingagents/0.2 (+https://github.com/TauricResearch/TradingAgents)"


def _date_start(date_str: str) -> str:
    return datetime.strptime(date_str, "%Y-%m-%d").strftime("%Y%m%d000000")


def _date_end(date_str: str) -> str:
    return datetime.strptime(date_str, "%Y-%m-%d").strftime("%Y%m%d235959")


def _fetch_articles(
    query: str,
    start_date: str,
    end_date: str,
    *,
    limit: int = 20,
) -> list[dict]:
    params = {
        "query": query,
        "mode": "ArtList",
        "format": "json",
        "maxrecords": min(max(limit, 1), 250),
        "sort": "DateDesc",
        "startdatetime": _date_start(start_date),
        "enddatetime": _date_end(end_date),
    }
    last_error = None
    for attempt in range(3):
        try:
            response = requests.get(
                _DOC_API,
                params=params,
                headers={"User-Agent": _UA},
                timeout=public_data_timeout(),
            )
            response.raise_for_status()
            payload = response.json()
            return payload.get("articles") or []
        except Exception as exc:
            last_error = exc
            time.sleep(0.8 * (attempt + 1))
    if last_error:
        raise last_error
    return []


def _start_for_lookback(end_date: str, days: int) -> str:
    end_dt = datetime.strptime(end_date, "%Y-%m-%d")
    return (end_dt - timedelta(days=days)).strftime("%Y-%m-%d")


def _dedupe_articles(article_groups: Iterable[list[dict]], limit: int) -> list[dict]:
    seen = set()
    results = []
    for articles in article_groups:
        for article in articles:
            url = article.get("url") or article.get("title")
            if not url or url in seen:
                continue
            seen.add(url)
            results.append(article)
            if len(results) >= limit:
                return results
    return results


def _format_articles(title: str, articles: list[dict], start_date: str, end_date: str) -> str:
    lines = [
        f"## {title}, from {start_date} to {end_date}",
        "",
        "Source: GDELT Doc API (free, open news database)",
        "",
    ]
    for article in articles:
        headline = article.get("title") or "Untitled"
        domain = article.get("domain") or article.get("sourceCollectionIdentifier") or "unknown source"
        seendate = article.get("seendate") or ""
        url = article.get("url") or ""
        language = article.get("language") or ""
        country = article.get("sourceCountry") or ""
        meta = ", ".join(part for part in (domain, country, language, seendate) if part)
        lines.append(f"### {headline} (source: {meta})")
        if url:
            lines.append(f"Link: {url}")
        lines.append("")
    return "\n".join(lines).strip()


def get_news_gdelt(ticker: str, start_date: str, end_date: str) -> str:
    ticker_clean = ticker.upper().strip()
    queries = [
        f'"{ticker_clean}" stock',
        f'"${ticker_clean}"',
        f'{ticker_clean} shares',
    ]
    original_start = datetime.strptime(start_date, "%Y-%m-%d")
    end_dt = datetime.strptime(end_date, "%Y-%m-%d")
    original_days = max(1, (end_dt - original_start).days)
    for lookback in (original_days, 14, 30):
        search_start = _start_for_lookback(end_date, lookback)
        groups = []
        for query in queries:
            try:
                groups.append(_fetch_articles(query, search_start, end_date, limit=10))
            except Exception:
                continue
        articles = _dedupe_articles(groups, 20)
        if articles:
            return _format_articles(f"GDELT news for {ticker_clean}", articles, search_start, end_date)
    raise NoMarketDataError(ticker, ticker_clean, "no GDELT ticker news")


def get_global_news_gdelt(curr_date: str, look_back_days: int = 7, limit: int = 50) -> str:
    if look_back_days is None:
        look_back_days = 7
    if limit is None:
        limit = 50
    queries = [
        "financial markets",
        "central bank interest rates inflation",
        "earnings GDP economic outlook",
        "oil commodities supply chain",
        "geopolitical risk sanctions trade",
        "stock market economy",
    ]
    windows = []
    for days in (look_back_days, 14, 30):
        if days not in windows:
            windows.append(days)

    per_query = max(3, limit // len(queries) + 2)
    for days in windows:
        start_date = _start_for_lookback(curr_date, days)
        groups = []
        for query in queries:
            try:
                groups.append(_fetch_articles(query, start_date, curr_date, limit=per_query))
            except Exception:
                continue
        articles = _dedupe_articles(groups, limit)
        if articles:
            return _format_articles("GDELT global market news", articles, start_date, curr_date)
    raise NoMarketDataError("GLOBAL_NEWS", "GLOBAL_NEWS", "no GDELT global news")

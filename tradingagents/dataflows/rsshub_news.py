"""Optional RSSHub news/event source.

RSSHub is free and self-hostable, but it needs a reachable ``RSSHUB_BASE_URL``.
When no base URL is configured, this module raises ``NoMarketDataError`` so the
normal news fallback chain continues.
"""

from __future__ import annotations

import os
import html
import re
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree as ET

import requests

from .symbol_utils import NoMarketDataError
from .utils import public_data_timeout


_TAG_RE = re.compile(r"<[^>]+>")


def _clean_text(value: str) -> str:
    return " ".join(html.unescape(_TAG_RE.sub(" ", str(value or ""))).split())


def _base_url() -> str:
    value = os.environ.get("RSSHUB_BASE_URL", "").strip().rstrip("/")
    if not value or value == "https://rsshub.example.com":
        raise NoMarketDataError("RSSHub", "RSSHub", "RSSHUB_BASE_URL is not configured")
    return value


def _route_templates(env_name: str) -> list[str]:
    raw = os.environ.get(env_name, "").strip()
    if not raw:
        return []
    return [item.strip() for item in raw.replace("\n", ";").split(";") if item.strip()]


def _format_code(ticker: str) -> str:
    value = str(ticker or "").strip().upper()
    if "." in value:
        code, suffix = value.split(".", 1)
        if suffix == "SS":
            suffix = "SH"
        return f"{suffix}{code}"
    return value


def _ticker_terms(ticker: str) -> set[str]:
    value = str(ticker or "").strip().upper()
    terms = {value}
    if "." in value:
        bare, suffix = value.split(".", 1)
        terms.update({bare, f"{suffix}{bare}"})
        if suffix == "SS":
            terms.add(f"SH{bare}")
    if "-" in value:
        terms.update(value.split("-"))
    return {term for term in terms if term and len(term) >= 2}


def _looks_ticker_related(item: dict, ticker: str) -> bool:
    text = " ".join(str(item.get(key) or "") for key in ("title", "summary", "link")).upper()
    return any(term in text for term in _ticker_terms(ticker))


def _fetch_feed(url: str) -> list[dict]:
    response = requests.get(url, timeout=public_data_timeout())
    response.raise_for_status()
    root = ET.fromstring(response.text)
    items = []
    for item in root.findall(".//item") or root.findall(".//{http://www.w3.org/2005/Atom}entry"):
        def text_of(*names: str) -> str:
            for name in names:
                node = item.find(name)
                if node is not None and node.text:
                    return " ".join(node.text.split())
            return ""

        published = text_of("pubDate", "published", "{http://www.w3.org/2005/Atom}published", "updated")
        pub_dt = None
        if published:
            try:
                pub_dt = parsedate_to_datetime(published).replace(tzinfo=None)
            except Exception:
                try:
                    pub_dt = datetime.fromisoformat(published.replace("Z", "+00:00")).replace(tzinfo=None)
                except Exception:
                    pub_dt = None
        items.append(
            {
                "title": text_of("title", "{http://www.w3.org/2005/Atom}title") or "未命名事件",
                "summary": text_of("description", "summary", "{http://www.w3.org/2005/Atom}summary"),
                "link": text_of("link", "{http://www.w3.org/2005/Atom}id"),
                "published": pub_dt,
                "source": url,
            }
        )
    return items


def _format_items(title: str, items: list[dict], start_date: str, end_date: str) -> str:
    lines = [
        f"## {title}, from {start_date} to {end_date}",
        "",
        "Source: RSSHub configured feeds",
        "",
    ]
    for item in items[:30]:
        date = item["published"].strftime("%Y-%m-%d %H:%M") if item.get("published") else ""
        lines.append(f"### {item.get('title')} (source: RSSHub {date})")
        if item.get("summary"):
            lines.append(_clean_text(str(item["summary"]))[:600])
        if item.get("link"):
            lines.append(f"Link: {item['link']}")
        lines.append("")
    return "\n".join(lines).strip()


def get_news_rsshub(ticker: str, start_date: str, end_date: str) -> str:
    base_url = _base_url()
    templates = _route_templates("RSSHUB_TICKER_FEEDS")
    if not templates:
        raise NoMarketDataError(ticker, ticker, "RSSHUB_TICKER_FEEDS is not configured")
    code = _format_code(ticker)
    start = datetime.strptime(start_date, "%Y-%m-%d")
    end = datetime.strptime(end_date, "%Y-%m-%d") + timedelta(days=1)
    items: list[dict] = []
    for template in templates:
        has_symbol_placeholder = any(token in template for token in ("{ticker}", "{code}", "{bare}"))
        route = template.format(ticker=str(ticker).upper(), code=code, bare=str(ticker).split(".", 1)[0])
        try:
            for item in _fetch_feed(base_url + "/" + route.lstrip("/")):
                if not has_symbol_placeholder and not _looks_ticker_related(item, ticker):
                    continue
                pub = item.get("published")
                if pub is None or start <= pub <= end:
                    items.append(item)
        except Exception:
            continue
    if not items:
        raise NoMarketDataError(ticker, ticker, "RSSHub ticker feeds returned no rows")
    return _format_items(f"RSSHub news for {ticker}", items, start_date, end_date)


def get_global_news_rsshub(curr_date: str, look_back_days: int = 7, limit: int = 50) -> str:
    base_url = _base_url()
    templates = _route_templates("RSSHUB_GLOBAL_FEEDS")
    if not templates:
        raise NoMarketDataError("GLOBAL_NEWS", "GLOBAL_NEWS", "RSSHUB_GLOBAL_FEEDS is not configured")
    if look_back_days is None:
        look_back_days = 7
    if limit is None:
        limit = 50
    end = datetime.strptime(curr_date, "%Y-%m-%d") + timedelta(days=1)
    start = end - timedelta(days=max(1, int(look_back_days)))
    items: list[dict] = []
    for template in templates:
        try:
            for item in _fetch_feed(base_url + "/" + template.lstrip("/")):
                pub = item.get("published")
                if pub is None or start <= pub <= end:
                    items.append(item)
        except Exception:
            continue
    if not items:
        raise NoMarketDataError("GLOBAL_NEWS", "GLOBAL_NEWS", "RSSHub global feeds returned no rows")
    return _format_items("RSSHub global market news", items[:limit], start.strftime("%Y-%m-%d"), curr_date)

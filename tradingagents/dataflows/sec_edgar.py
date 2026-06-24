from __future__ import annotations

import functools
import os
from typing import Iterable

import requests

from .symbol_utils import NoMarketDataError, normalize_symbol
from .utils import public_data_timeout


_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
_FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
_SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"

_DEFAULT_USER_AGENT = (
    "TradingAgents/0.2 local research; contact=tradingagents@example.com"
)

_FILING_FORMS = {"10-K", "10-Q", "20-F", "40-F", "6-K", "8-K"}


def _headers() -> dict[str, str]:
    return {
        "User-Agent": os.environ.get("SEC_USER_AGENT", _DEFAULT_USER_AGENT),
        "Accept": "application/json",
    }


@functools.lru_cache(maxsize=1)
def _ticker_index() -> dict[str, dict]:
    response = requests.get(_TICKERS_URL, headers=_headers(), timeout=public_data_timeout())
    response.raise_for_status()
    payload = response.json()
    index = {}
    for item in payload.values():
        ticker = str(item.get("ticker", "")).upper()
        if ticker:
            index[ticker] = item
    return index


def _lookup_company(ticker: str) -> dict:
    canonical = normalize_symbol(ticker).upper()
    for candidate in (canonical, canonical.replace(".", "-")):
        company = _ticker_index().get(candidate)
        if company:
            return company
    raise NoMarketDataError(ticker, canonical, "no SEC CIK found")


@functools.lru_cache(maxsize=256)
def _company_facts(cik: int) -> dict:
    cik_padded = f"{int(cik):010d}"
    response = requests.get(_FACTS_URL.format(cik=cik_padded), headers=_headers(), timeout=public_data_timeout())
    response.raise_for_status()
    return response.json()


@functools.lru_cache(maxsize=256)
def _company_submissions(cik: int) -> dict:
    cik_padded = f"{int(cik):010d}"
    response = requests.get(_SUBMISSIONS_URL.format(cik=cik_padded), headers=_headers(), timeout=public_data_timeout())
    response.raise_for_status()
    return response.json()


def _fact_units(facts: dict, tag: str) -> dict:
    return (((facts.get("facts") or {}).get("us-gaap") or {}).get(tag) or {}).get("units") or {}


def _latest_fact(
    facts: dict,
    tags: Iterable[str],
    *,
    units: Iterable[str] = ("USD", "shares", "USD/shares", "pure"),
    curr_date: str | None = None,
) -> tuple[str, dict] | None:
    rows: list[tuple[str, dict]] = []
    for tag in tags:
        tag_units = _fact_units(facts, tag)
        for unit in units:
            for fact in tag_units.get(unit, []):
                if fact.get("val") is None:
                    continue
                if curr_date and fact.get("end") and fact["end"] > curr_date:
                    continue
                if fact.get("form") and fact["form"] not in _FILING_FORMS:
                    continue
                rows.append((tag, {**fact, "unit": unit}))
    if not rows:
        return None
    rows.sort(key=lambda item: (item[1].get("filed", ""), item[1].get("end", "")), reverse=True)
    return rows[0]


def _format_value(fact: dict | None) -> str:
    if not fact:
        return ""
    value = fact.get("val")
    unit = fact.get("unit", "")
    end = fact.get("end", "?")
    filed = fact.get("filed", "?")
    form = fact.get("form", "?")
    return f"{value} {unit} (period end {end}, filed {filed}, {form})"


def _statement_rows(facts: dict, metrics: list[tuple[str, tuple[str, ...]]], curr_date: str | None) -> list[str]:
    rows = ["Metric,Tag,End,Filed,Form,Value,Unit"]
    for label, tags in metrics:
        latest = _latest_fact(facts, tags, curr_date=curr_date)
        if not latest:
            continue
        tag, fact = latest
        rows.append(
            ",".join(
                [
                    label,
                    tag,
                    str(fact.get("end", "")),
                    str(fact.get("filed", "")),
                    str(fact.get("form", "")),
                    str(fact.get("val", "")),
                    str(fact.get("unit", "")),
                ]
            )
        )
    return rows


def _facts_for_ticker(ticker: str) -> tuple[str, dict, dict]:
    company = _lookup_company(ticker)
    cik = int(company["cik_str"])
    try:
        facts = _company_facts(cik)
    except requests.HTTPError as exc:
        status_code = exc.response.status_code if exc.response is not None else None
        if status_code == 404:
            raise NoMarketDataError(ticker, str(company.get("ticker", ticker)), "no SEC companyfacts") from exc
        raise
    title = facts.get("entityName") or company.get("title") or ticker.upper()
    return title, company, facts


def get_sec_fundamentals(ticker: str, curr_date: str = None) -> str:
    title, company, facts = _facts_for_ticker(ticker)
    metrics = [
        ("Revenue", ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet")),
        ("Gross Profit", ("GrossProfit",)),
        ("Operating Income", ("OperatingIncomeLoss",)),
        ("Net Income", ("NetIncomeLoss", "ProfitLoss")),
        ("Diluted EPS", ("EarningsPerShareDiluted",)),
        ("Assets", ("Assets",)),
        ("Liabilities", ("Liabilities",)),
        ("Stockholders Equity", ("StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest")),
        ("Operating Cash Flow", ("NetCashProvidedByUsedInOperatingActivities",)),
        ("Capital Expenditures", ("PaymentsToAcquirePropertyPlantAndEquipment",)),
        ("Shares Outstanding", ("EntityCommonStockSharesOutstanding", "CommonStocksIncludingAdditionalPaidInCapital")),
    ]
    lines = [
        f"# SEC EDGAR fundamentals for {title} ({company.get('ticker')})",
        f"CIK: {int(company['cik_str']):010d}",
        f"Source: SEC EDGAR companyfacts API (free, no API key)",
        "",
    ]
    usable = 0
    for label, tags in metrics:
        fact = _latest_fact(facts, tags, curr_date=curr_date)
        formatted = _format_value(fact[1] if fact else None)
        if formatted:
            lines.append(f"{label}: {formatted}")
            usable += 1
    if usable < 3:
        raise NoMarketDataError(ticker, str(company.get("ticker", ticker)), "not enough SEC facts")
    return "\n".join(lines)


def get_sec_balance_sheet(ticker: str, freq: str = "quarterly", curr_date: str = None):
    title, company, facts = _facts_for_ticker(ticker)
    metrics = [
        ("Cash and Cash Equivalents", ("CashAndCashEquivalentsAtCarryingValue",)),
        ("Current Assets", ("AssetsCurrent",)),
        ("Total Assets", ("Assets",)),
        ("Current Liabilities", ("LiabilitiesCurrent",)),
        ("Total Liabilities", ("Liabilities",)),
        ("Long-term Debt", ("LongTermDebt", "LongTermDebtNoncurrent")),
        ("Stockholders Equity", ("StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest")),
    ]
    rows = _statement_rows(facts, metrics, curr_date)
    if len(rows) == 1:
        raise NoMarketDataError(ticker, str(company.get("ticker", ticker)), "no SEC balance sheet facts")
    return f"# SEC EDGAR balance sheet facts for {title} ({freq})\n# Source: SEC EDGAR companyfacts API\n\n" + "\n".join(rows)


def get_sec_cashflow(ticker: str, freq: str = "quarterly", curr_date: str = None):
    title, company, facts = _facts_for_ticker(ticker)
    metrics = [
        ("Operating Cash Flow", ("NetCashProvidedByUsedInOperatingActivities",)),
        ("Capital Expenditures", ("PaymentsToAcquirePropertyPlantAndEquipment",)),
        ("Investing Cash Flow", ("NetCashProvidedByUsedInInvestingActivities",)),
        ("Financing Cash Flow", ("NetCashProvidedByUsedInFinancingActivities",)),
        ("Dividends Paid", ("PaymentsOfDividends", "PaymentsOfDividendsCommonStock")),
        ("Share Repurchases", ("PaymentsForRepurchaseOfCommonStock",)),
    ]
    rows = _statement_rows(facts, metrics, curr_date)
    if len(rows) == 1:
        raise NoMarketDataError(ticker, str(company.get("ticker", ticker)), "no SEC cash flow facts")
    return f"# SEC EDGAR cash flow facts for {title} ({freq})\n# Source: SEC EDGAR companyfacts API\n\n" + "\n".join(rows)


def get_sec_income_statement(ticker: str, freq: str = "quarterly", curr_date: str = None):
    title, company, facts = _facts_for_ticker(ticker)
    metrics = [
        ("Revenue", ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet")),
        ("Cost of Revenue", ("CostOfRevenue", "CostOfGoodsAndServicesSold")),
        ("Gross Profit", ("GrossProfit",)),
        ("Operating Income", ("OperatingIncomeLoss",)),
        ("Net Income", ("NetIncomeLoss", "ProfitLoss")),
        ("Diluted EPS", ("EarningsPerShareDiluted",)),
        ("Diluted Shares", ("WeightedAverageNumberOfDilutedSharesOutstanding",)),
    ]
    rows = _statement_rows(facts, metrics, curr_date)
    if len(rows) == 1:
        raise NoMarketDataError(ticker, str(company.get("ticker", ticker)), "no SEC income statement facts")
    return f"# SEC EDGAR income statement facts for {title} ({freq})\n# Source: SEC EDGAR companyfacts API\n\n" + "\n".join(rows)


def get_sec_insider_transactions(ticker: str) -> str:
    company = _lookup_company(ticker)
    cik = int(company["cik_str"])
    submissions = _company_submissions(cik)
    recent = ((submissions.get("filings") or {}).get("recent") or {})
    forms = recent.get("form") or []
    filing_dates = recent.get("filingDate") or []
    report_dates = recent.get("reportDate") or []
    accessions = recent.get("accessionNumber") or []
    documents = recent.get("primaryDocument") or []

    rows = ["Form,Filing Date,Report Date,Accession Number,Document URL"]
    for idx, form in enumerate(forms):
        if form not in {"3", "4", "5"}:
            continue
        accession = accessions[idx] if idx < len(accessions) else ""
        accession_path = accession.replace("-", "")
        document = documents[idx] if idx < len(documents) else ""
        url = ""
        if accession_path and document:
            url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession_path}/{document}"
        rows.append(
            ",".join(
                [
                    form,
                    filing_dates[idx] if idx < len(filing_dates) else "",
                    report_dates[idx] if idx < len(report_dates) else "",
                    accession,
                    url,
                ]
            )
        )
        if len(rows) >= 21:
            break

    if len(rows) == 1:
        raise NoMarketDataError(ticker, str(company.get("ticker", ticker)), "no SEC insider ownership forms")

    title = submissions.get("name") or company.get("title") or ticker.upper()
    return (
        f"# SEC EDGAR insider ownership filings for {title} ({company.get('ticker')})\n"
        "# Source: SEC submissions API, Forms 3/4/5 (free, no API key)\n\n"
        + "\n".join(rows)
    )

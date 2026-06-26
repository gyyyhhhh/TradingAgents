from __future__ import annotations

import csv
from pathlib import Path
from typing import Protocol

from .schemas import PricePoint


class PriceLoader(Protocol):
    def load_prices(self, symbol: str, start_date: str | None = None, end_date: str | None = None) -> list[PricePoint]:
        ...


def _float_or_none(value: object) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(str(value).replace(",", ""))
    except ValueError:
        return None


def _normalize_row(row: dict[str, str]) -> dict[str, str]:
    return {str(key).strip().lower(): value for key, value in row.items() if key is not None}


class CsvPriceLoader:
    """Load daily OHLCV prices from a local CSV file or directory.

    Supported layouts:
    - one CSV with columns: date,symbol,close,high,low,open,volume
    - directory containing SYMBOL.csv files with columns: date,close,high,low
    - directory containing prices.csv with a symbol column
    """

    def __init__(self, path: Path | str):
        self.path = Path(path)

    def load_prices(self, symbol: str, start_date: str | None = None, end_date: str | None = None) -> list[PricePoint]:
        rows = self._read_rows(symbol)
        points: list[PricePoint] = []
        for row in rows:
            date = row.get("date") or row.get("datetime") or row.get("trade_date")
            close = _float_or_none(row.get("close") or row.get("adj_close") or row.get("price"))
            if not date or close is None:
                continue
            if start_date and str(date) < start_date:
                continue
            if end_date and str(date) > end_date:
                continue
            points.append(
                PricePoint(
                    date=str(date)[:10],
                    close=close,
                    high=_float_or_none(row.get("high")) or close,
                    low=_float_or_none(row.get("low")) or close,
                    open=_float_or_none(row.get("open")),
                    volume=_float_or_none(row.get("volume")),
                )
            )
        return sorted(points, key=lambda item: item.date)

    def _read_rows(self, symbol: str) -> list[dict[str, str]]:
        if self.path.is_dir():
            candidates = [
                self.path / f"{symbol}.csv",
                self.path / f"{symbol.upper()}.csv",
                self.path / f"{symbol.lower()}.csv",
                self.path / "prices.csv",
            ]
            for path in candidates:
                if path.exists():
                    return self._read_file(path, symbol=symbol if path.name == "prices.csv" else None)
            return []
        return self._read_file(self.path, symbol=symbol)

    def _read_file(self, path: Path, symbol: str | None = None) -> list[dict[str, str]]:
        if not path.exists():
            return []
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            rows = [_normalize_row(row) for row in reader]
        if symbol and rows and "symbol" in rows[0]:
            wanted = symbol.upper()
            rows = [row for row in rows if str(row.get("symbol") or "").upper() == wanted]
        return rows


class MappingPriceLoader:
    def __init__(self, prices: dict[str, list[PricePoint]]):
        self.prices = prices

    def load_prices(self, symbol: str, start_date: str | None = None, end_date: str | None = None) -> list[PricePoint]:
        rows = list(self.prices.get(symbol) or self.prices.get(symbol.upper()) or [])
        if start_date:
            rows = [row for row in rows if row.date >= start_date]
        if end_date:
            rows = [row for row in rows if row.date <= end_date]
        return sorted(rows, key=lambda item: item.date)

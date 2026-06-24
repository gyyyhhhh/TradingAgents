"""Tests for the deterministic market-data verification snapshot (#830/#881)."""

from __future__ import annotations

import pandas as pd
import pytest

import tradingagents.dataflows.market_data_validator as validator
from tradingagents.dataflows.symbol_utils import NoMarketDataError


def _sample_ohlcv() -> pd.DataFrame:
    dates = pd.bdate_range("2026-04-01", "2026-05-20")
    closes = [100 + i for i in range(len(dates))]
    return pd.DataFrame({
        "Date": dates,
        "Open": [c - 0.5 for c in closes],
        "High": [c + 1.0 for c in closes],
        "Low": [c - 1.0 for c in closes],
        "Close": closes,
        "Volume": [1_000_000 + i for i in range(len(dates))],
    })


@pytest.mark.unit
class TestVerifiedSnapshot:
    def setup_method(self):
        validator._clear_live_quote_state()

    def test_excludes_future_rows(self, monkeypatch):
        data = pd.concat([
            _sample_ohlcv(),
            pd.DataFrame({"Date": [pd.Timestamp("2026-06-01")], "Open": [999.0],
                          "High": [999.0], "Low": [999.0], "Close": [999.0], "Volume": [999]}),
        ], ignore_index=True)
        monkeypatch.setattr(validator, "load_ohlcv", lambda s, d: data)

        snap = validator.build_verified_market_snapshot("COF", "2026-05-13")
        assert "Verified market data snapshot for COF" in snap
        assert "Requested analysis date: 2026-05-13" in snap
        assert "Latest trading row used: 2026-05-13" in snap
        assert "999.00" not in snap          # future row excluded
        assert "boll_lb" in snap             # indicators present

    def test_historical_date_skips_live_quote_network(self, monkeypatch):
        monkeypatch.setattr(validator, "load_ohlcv", lambda s, d: _sample_ohlcv())

        def fail_if_called(*_args, **_kwargs):
            raise AssertionError("historical snapshot must not fetch live quote")

        monkeypatch.setattr(validator, "fetch_tencent_us_quote", fail_if_called)
        snap = validator.build_verified_market_snapshot("COF", "2026-05-20")

        assert "Latest public quote snapshot" in snap
        assert "live quote skipped for historical analysis date" in snap

    def test_recent_us_snapshot_includes_tencent_public_quote(self, monkeypatch):
        monkeypatch.setattr(validator, "load_ohlcv", lambda s, d: _sample_ohlcv())
        monkeypatch.setattr(validator, "_should_fetch_live_quote", lambda _date: True)
        monkeypatch.setattr(
            validator,
            "fetch_tencent_us_quote",
            lambda _symbol: {
                "source": "tencent_us",
                "symbol": "COF",
                "price": 123.45,
                "open": 120.0,
                "high": 124.0,
                "low": 119.0,
                "volume": 1000000,
                "quote_time": pd.Timestamp("2026-06-19 16:00:00"),
                "retrieved_at": pd.Timestamp("2026-06-19 16:01:00"),
                "delay_note": "delayed public quote",
            },
        )

        snap = validator.build_verified_market_snapshot("COF", "2026-06-19")

        assert "Latest public quote snapshot" in snap
        assert "| Source | tencent_us |" in snap
        assert "| Price | 123.45 |" in snap
        assert "Free public quote, no API key" in snap

    def test_recent_us_snapshot_falls_back_to_nasdaq_quote(self, monkeypatch):
        monkeypatch.setattr(validator, "load_ohlcv", lambda s, d: _sample_ohlcv())
        monkeypatch.setattr(validator, "_should_fetch_live_quote", lambda _date: True)

        def tencent_missing(symbol):
            raise NoMarketDataError(symbol, symbol, "Tencent empty")

        def sina_missing(symbol):
            raise NoMarketDataError(symbol, symbol, "Sina empty")

        monkeypatch.setattr(validator, "fetch_tencent_us_quote", tencent_missing)
        monkeypatch.setattr(validator, "fetch_sina_us_quote", sina_missing)
        monkeypatch.setattr(
            validator,
            "fetch_nasdaq_quote",
            lambda _symbol: {
                "source": "nasdaq",
                "symbol": "COF",
                "price": 222.22,
                "quote_time": "Jun 19, 2026",
                "retrieved_at": pd.Timestamp("2026-06-19 16:01:00"),
            },
        )

        snap = validator.build_verified_market_snapshot("COF", "2026-06-19")

        assert "| Source | nasdaq |" in snap
        assert "| Price | 222.22 |" in snap
        assert "| Fallback attempts | tencent_us -> sina_us -> nasdaq |" in snap

    def test_live_quote_failed_source_is_cooled_down_for_same_symbol(self, monkeypatch):
        calls = []
        monkeypatch.setattr(validator, "load_ohlcv", lambda s, d: _sample_ohlcv())
        monkeypatch.setattr(validator, "_should_fetch_live_quote", lambda _date: True)

        def tencent_missing(symbol):
            calls.append("tencent_us")
            raise NoMarketDataError(symbol, symbol, "Tencent empty")

        def sina_quote(symbol):
            calls.append("sina_us")
            return {
                "source": "sina_us",
                "symbol": symbol,
                "price": 123.45,
                "quote_time": "2026-06-19 09:45:08",
            }

        monkeypatch.setattr(validator, "fetch_tencent_us_quote", tencent_missing)
        monkeypatch.setattr(validator, "fetch_sina_us_quote", sina_quote)
        with monkeypatch.context() as ctx:
            ctx.setenv("TRADINGAGENTS_LIVE_QUOTE_COOLDOWN_SECONDS", "3600")
            first = validator.build_verified_market_snapshot("COF", "2026-06-19")
            validator._LIVE_QUOTE_CACHE.clear()
            second = validator.build_verified_market_snapshot("COF", "2026-06-19")

        assert "| Source | sina_us |" in first
        assert "| Source | sina_us |" in second
        assert calls == ["tencent_us", "sina_us", "sina_us"]
        cooldowns = validator.get_live_quote_cooldown_snapshot()
        assert cooldowns
        assert cooldowns[0]["source"] == "tencent_us"
        assert cooldowns[0]["symbol"] == "COF"

    def test_recent_hk_snapshot_falls_back_to_sina_quote(self, monkeypatch):
        monkeypatch.setattr(validator, "load_ohlcv", lambda s, d: _sample_ohlcv())
        monkeypatch.setattr(validator, "_should_fetch_live_quote", lambda _date: True)

        def tencent_missing(symbol):
            raise NoMarketDataError(symbol, symbol, "Tencent HK empty")

        monkeypatch.setattr(validator, "fetch_tencent_hk_quote", tencent_missing)
        monkeypatch.setattr(
            validator,
            "fetch_sina_hk_quote",
            lambda _symbol: {
                "source": "sina_hk",
                "symbol": "00700.HK",
                "price": 440.2,
                "quote_time": pd.Timestamp("2026-06-18 16:08:00"),
                "retrieved_at": pd.Timestamp("2026-06-18 16:09:00"),
            },
        )

        snap = validator.build_verified_market_snapshot("0700.HK", "2026-06-19")

        assert "| Source | sina_hk |" in snap
        assert "| Price | 440.20 |" in snap
        assert "| Fallback attempts | tencent_hk -> sina_hk |" in snap

    def test_crypto_live_quote_falls_back_from_okx_to_binance(self, monkeypatch):
        monkeypatch.setattr(validator, "load_ohlcv", lambda s, d: _sample_ohlcv())
        monkeypatch.setattr(validator, "_should_fetch_live_quote", lambda _date: True)

        def okx_missing(symbol):
            raise NoMarketDataError(symbol, symbol, "OKX unavailable")

        monkeypatch.setattr(validator, "fetch_okx_ticker", okx_missing)
        monkeypatch.setattr(
            validator,
            "fetch_binance_quote",
            lambda _symbol: {
                "source": "binance_public",
                "symbol": "BTCUSDT",
                "price": 65000.0,
                "quote_time": pd.Timestamp("2026-06-19 16:00:00"),
                "retrieved_at": pd.Timestamp("2026-06-19 16:01:00"),
            },
        )

        snap = validator.build_verified_market_snapshot("BTC-USDT", "2026-06-19")

        assert "| Source | binance_public |" in snap
        assert "| Fallback attempts | okx -> binance_public |" in snap

    def test_uses_previous_trading_day_when_date_is_weekend(self, monkeypatch):
        monkeypatch.setattr(validator, "load_ohlcv", lambda s, d: _sample_ohlcv())
        # 2026-05-16 is a Saturday; latest row should be Fri 2026-05-15
        snap = validator.build_verified_market_snapshot("COF", "2026-05-16")
        assert "Latest trading row used: 2026-05-15" in snap
        assert "Recent verified closes" in snap

    def test_raises_when_no_rows_on_or_before_date(self, monkeypatch):
        monkeypatch.setattr(validator, "load_ohlcv", lambda s, d: _sample_ohlcv())
        with pytest.raises(ValueError):
            validator.build_verified_market_snapshot("COF", "2020-01-01")

    def test_raises_on_empty_data(self, monkeypatch):
        monkeypatch.setattr(validator, "load_ohlcv", lambda s, d: pd.DataFrame())
        with pytest.raises(ValueError):
            validator.build_verified_market_snapshot("COF", "2026-05-13")

    def test_look_back_window_capped_at_30(self, monkeypatch):
        monkeypatch.setattr(validator, "load_ohlcv", lambda s, d: _sample_ohlcv())
        snap = validator.build_verified_market_snapshot("COF", "2026-05-20", look_back_days=999)
        # last-N closes table has at most 30 data rows
        close_rows = [ln for ln in snap.splitlines() if ln.startswith("| 2026-")]
        assert 0 < len(close_rows) <= 30


@pytest.mark.unit
class TestTool:
    def test_tool_delegates_to_builder(self, monkeypatch):
        from tradingagents.agents.utils.market_data_validation_tools import (
            get_verified_market_snapshot,
        )
        monkeypatch.setattr(validator, "load_ohlcv", lambda s, d: _sample_ohlcv())
        out = get_verified_market_snapshot.invoke(
            {"symbol": "COF", "curr_date": "2026-05-20"}
        )
        assert "Verified market data snapshot for COF" in out

import unittest
from datetime import datetime
from unittest import mock
from zoneinfo import ZoneInfo
import os

import pandas as pd

try:
    import pytest
except ModuleNotFoundError:
    class _PytestMarkFallback:
        @staticmethod
        def unit(obj):
            return obj

    class _PytestFallback:
        mark = _PytestMarkFallback()

    pytest = _PytestFallback()

from tradingagents.dataflows import a_share, interface
from tradingagents.dataflows import binance_public, okx, tencent_a_share
from tradingagents.dataflows.symbol_utils import (
    NoMarketDataError,
    is_a_share_symbol,
    normalize_symbol,
)


@pytest.mark.unit
class TestAShareSymbolNormalization(unittest.TestCase):
    def test_bare_a_share_codes_get_exchange_suffix(self):
        self.assertEqual(normalize_symbol("600519"), "600519.SS")
        self.assertEqual(normalize_symbol("000001"), "000001.SZ")
        self.assertEqual(normalize_symbol("300750"), "300750.SZ")
        self.assertEqual(normalize_symbol("688981"), "688981.SS")

    def test_existing_suffixes_are_preserved(self):
        self.assertEqual(normalize_symbol("600519.SS"), "600519.SS")
        self.assertEqual(normalize_symbol("000001.SZ"), "000001.SZ")
        self.assertEqual(normalize_symbol("600519.SH"), "600519.SS")
        self.assertTrue(is_a_share_symbol("300750.SZ"))


@pytest.mark.unit
class TestAShareRouting(unittest.TestCase):
    def setUp(self):
        self._env_patch = mock.patch.dict(os.environ, {"TRADINGAGENTS_VENDOR_DISK_CACHE_ENABLED": "0"})
        self._env_patch.start()
        interface._clear_vendor_cooldowns()
        interface._clear_vendor_result_cache()

    def tearDown(self):
        interface._clear_vendor_cooldowns()
        interface._clear_vendor_result_cache()
        self._env_patch.stop()

    def test_a_share_vendor_is_prioritized_for_a_share_symbols(self):
        calls = []

        def a_share_vendor(*args, **kwargs):
            calls.append("a_share")
            return "a_share data"

        def yfinance_vendor(*args, **kwargs):
            calls.append("yfinance")
            return "yfinance data"

        patched = {"a_share": a_share_vendor, "yfinance": yfinance_vendor}
        with mock.patch.object(interface, "get_vendor", return_value="yfinance"):
            with mock.patch.dict(interface.VENDOR_METHODS, {"get_stock_data": patched}, clear=False):
                result = interface.route_to_vendor(
                    "get_stock_data", "600519", "2026-01-01", "2026-01-10"
                )

        self.assertEqual(result, "a_share data")
        self.assertEqual(calls, ["a_share"])

    def test_a_share_no_data_falls_back_to_next_free_vendor(self):
        def a_share_vendor(symbol, *args, **kwargs):
            raise NoMarketDataError(symbol, "600519.SS", "no rows")

        def yfinance_vendor(*args, **kwargs):
            return "fallback data"

        patched = {"a_share": a_share_vendor, "yfinance": yfinance_vendor}
        with mock.patch.object(interface, "get_vendor", return_value="yfinance"):
            with mock.patch.dict(interface.VENDOR_METHODS, {"get_stock_data": patched}, clear=False):
                result = interface.route_to_vendor(
                    "get_stock_data", "600519", "2026-01-01", "2026-01-10"
                )

        self.assertEqual(result, "fallback data")

    def test_a_share_route_stays_on_free_a_share_chain(self):
        calls = []

        def a_share_vendor(symbol, *args, **kwargs):
            calls.append("a_share")
            raise NoMarketDataError(symbol, "600519.SS", "no rows")

        def yfinance_vendor(symbol, *args, **kwargs):
            calls.append("yfinance")
            raise NoMarketDataError(symbol, "600519.SS", "no rows")

        def forbidden_vendor(*args, **kwargs):
            calls.append("forbidden")
            return "should not be used"

        patched = {
            "a_share": a_share_vendor,
            "yfinance": yfinance_vendor,
            "nasdaq": forbidden_vendor,
            "alpha_vantage": forbidden_vendor,
        }
        with mock.patch.object(interface, "get_vendor", return_value="alpha_vantage"):
            with mock.patch.dict(interface.VENDOR_METHODS, {"get_stock_data": patched}, clear=False):
                result = interface.route_to_vendor(
                    "get_stock_data", "600519", "2026-01-01", "2026-01-10"
                )

        self.assertIn("NO_DATA_AVAILABLE", result)
        self.assertEqual(calls, ["a_share", "yfinance"])


@pytest.mark.unit
class TestAShareRealtimeAndFallback(unittest.TestCase):
    def setUp(self):
        self._env_patch = mock.patch.dict(os.environ, {"TRADINGAGENTS_VENDOR_DISK_CACHE_ENABLED": "0"})
        self._env_patch.start()
        a_share._realtime_cache.clear()
        a_share._clear_quote_source_cooldowns()
        a_share._clear_ohlcv_source_cooldowns()
        interface._clear_vendor_cooldowns()
        interface._clear_vendor_result_cache()

    def tearDown(self):
        a_share._realtime_cache.clear()
        a_share._clear_quote_source_cooldowns()
        a_share._clear_ohlcv_source_cooldowns()
        interface._clear_vendor_cooldowns()
        interface._clear_vendor_result_cache()
        self._env_patch.stop()

    def test_eastmoney_statement_symbol_uses_market_prefix(self):
        self.assertEqual(a_share._eastmoney_symbol("600519.SS"), "SH600519")
        self.assertEqual(a_share._eastmoney_symbol("000001.SZ"), "SZ000001")

    def test_tonghuashun_fund_flow_quote(self):
        class FakeAk:
            def stock_fund_flow_individual(self, symbol):
                self.symbol = symbol
                return pd.DataFrame(
                    [
                        {
                            "\u80a1\u7968\u4ee3\u7801": "600519",
                            "\u80a1\u7968\u7b80\u79f0": "\u8d35\u5dde\u8305\u53f0",
                            "\u6700\u65b0\u4ef7": "1700.5",
                            "\u6da8\u8dcc\u5e45": "1.2%",
                            "\u6210\u4ea4\u989d": "12.3\u4ebf",
                            "\u51c0\u989d": "456\u4e07",
                        }
                    ]
                )

        fake = FakeAk()
        with mock.patch.object(a_share, "_akshare", return_value=fake):
            quote = a_share._quote_from_ths_fund_flow("600519")

        self.assertEqual(fake.symbol, "\u5373\u65f6")
        self.assertEqual(quote["source"], "tonghuashun_fund_flow")
        self.assertEqual(quote["price"], 1700.5)
        self.assertEqual(quote["amount"], 1_230_000_000.0)
        self.assertEqual(quote["net_inflow"], 4_560_000.0)

    def test_statement_falls_back_to_tonghuashun(self):
        class FakeAk:
            def stock_balance_sheet_by_report_em(self, symbol):
                raise RuntimeError("eastmoney down")

            def stock_financial_debt_new_ths(self, symbol, indicator):
                return pd.DataFrame(
                    [
                        {
                            "\u62a5\u544a\u671f": "2025-12-31",
                            "\u8d44\u4ea7\u603b\u8ba1": 100,
                        }
                    ]
                )

        with mock.patch.object(a_share, "_akshare", return_value=FakeAk()):
            result = a_share.get_a_share_balance_sheet("600519", curr_date="2026-06-15")

        self.assertIn("Tonghuashun", result)
        self.assertIn("2025-12-31", result)

    def test_historical_data_falls_back_from_eastmoney_to_sina(self):
        fallback = pd.DataFrame(
            {
                "Date": pd.to_datetime(["2026-01-02"]),
                "Open": [10.0],
                "High": [11.0],
                "Low": [9.8],
                "Close": [10.5],
                "Volume": [10000],
            }
        )
        with mock.patch.object(
            a_share,
            "_fetch_hist_eastmoney",
            side_effect=NoMarketDataError("600519", "600519.SS", "down"),
        ):
            with mock.patch.object(a_share, "_fetch_hist_sina", return_value=fallback):
                data = a_share.fetch_a_share_ohlcv("600519", "2026-01-01", "2026-01-10")

        self.assertEqual(float(data["Close"].iloc[0]), 10.5)

    def test_historical_data_can_fall_back_to_tencent_after_sina(self):
        fallback = pd.DataFrame(
            {
                "Date": pd.to_datetime(["2026-01-02"]),
                "Open": [20.0],
                "High": [21.0],
                "Low": [19.8],
                "Close": [20.5],
                "Volume": [20000],
                "Adj Close": [20.5],
            }
        )
        with mock.patch.object(a_share, "_fetch_hist_eastmoney", side_effect=NoMarketDataError("600519", "600519.SS", "down")):
            with mock.patch.object(a_share, "_fetch_hist_sina", side_effect=NoMarketDataError("600519", "600519.SS", "down")):
                with mock.patch.object(a_share, "fetch_tencent_a_share_ohlcv", return_value=fallback):
                    data = a_share.fetch_a_share_ohlcv("600519", "2026-01-01", "2026-01-10")

        self.assertEqual(data.attrs.get("source"), "tencent")
        self.assertEqual(float(data["Close"].iloc[0]), 20.5)

    def test_historical_network_failure_enters_source_cooldown(self):
        calls = []
        fallback = pd.DataFrame(
            {
                "Date": pd.to_datetime(["2026-01-02"]),
                "Open": [10.0],
                "High": [11.0],
                "Low": [9.8],
                "Close": [10.5],
                "Volume": [10000],
            }
        )

        def eastmoney_timeout(*_args, **_kwargs):
            calls.append("eastmoney")
            raise TimeoutError("timeout")

        def sina_ok(*_args, **_kwargs):
            calls.append("sina")
            return fallback.copy()

        with mock.patch.dict(os.environ, {"TRADINGAGENTS_A_SHARE_OHLCV_SOURCE_COOLDOWN_SECONDS": "3600"}):
            with mock.patch.object(a_share, "_fetch_hist_eastmoney", side_effect=eastmoney_timeout):
                with mock.patch.object(a_share, "_fetch_hist_sina", side_effect=sina_ok):
                    first = a_share.fetch_a_share_ohlcv("600519", "2026-01-01", "2026-01-10")
                    second = a_share.fetch_a_share_ohlcv("300750", "2026-01-01", "2026-01-10")

        self.assertEqual(float(first["Close"].iloc[0]), 10.5)
        self.assertEqual(float(second["Close"].iloc[0]), 10.5)
        self.assertEqual(calls, ["eastmoney", "sina", "sina"])
        cooldowns = a_share.get_a_share_ohlcv_source_cooldown_snapshot()
        self.assertTrue(any(item["source"] == "eastmoney" for item in cooldowns))

    def test_historical_no_data_does_not_cooldown_source(self):
        calls = []
        fallback = pd.DataFrame(
            {
                "Date": pd.to_datetime(["2026-01-02"]),
                "Open": [10.0],
                "High": [11.0],
                "Low": [9.8],
                "Close": [10.5],
                "Volume": [10000],
            }
        )

        def eastmoney_no_data(symbol, *_args, **_kwargs):
            calls.append("eastmoney")
            raise NoMarketDataError(symbol, symbol, "no rows")

        def sina_ok(*_args, **_kwargs):
            calls.append("sina")
            return fallback.copy()

        with mock.patch.object(a_share, "_fetch_hist_eastmoney", side_effect=eastmoney_no_data):
            with mock.patch.object(a_share, "_fetch_hist_sina", side_effect=sina_ok):
                a_share.fetch_a_share_ohlcv("600519", "2026-01-01", "2026-01-10")
                a_share.fetch_a_share_ohlcv("300750", "2026-01-01", "2026-01-10")

        self.assertEqual(calls, ["eastmoney", "sina", "eastmoney", "sina"])
        self.assertEqual(a_share.get_a_share_ohlcv_source_cooldown_snapshot(), [])

    def test_optional_baostock_and_mootdx_sources_do_not_break_route_when_missing(self):
        calls = []

        def a_share_vendor(symbol, *args, **kwargs):
            calls.append("a_share")
            raise NoMarketDataError(symbol, "600519.SS", "no rows")

        def tencent_vendor(symbol, *args, **kwargs):
            calls.append("tencent_a_share")
            raise NoMarketDataError(symbol, "600519.SS", "no rows")

        def baostock_vendor(symbol, *args, **kwargs):
            calls.append("baostock")
            raise NoMarketDataError(symbol, "600519.SS", "not installed")

        def mootdx_vendor(symbol, *args, **kwargs):
            calls.append("mootdx")
            raise NoMarketDataError(symbol, "600519.SS", "not installed")

        def yfinance_vendor(symbol, *args, **kwargs):
            calls.append("yfinance")
            return "fallback data"

        patched = {
            "a_share": a_share_vendor,
            "tencent_a_share": tencent_vendor,
            "baostock": baostock_vendor,
            "mootdx": mootdx_vendor,
            "yfinance": yfinance_vendor,
        }
        with mock.patch.object(interface, "get_vendor", return_value="yfinance"):
            with mock.patch.dict(interface.VENDOR_METHODS, {"get_stock_data": patched}, clear=False):
                result = interface.route_to_vendor("get_stock_data", "600519", "2026-01-01", "2026-01-10")

        self.assertEqual(result, "fallback data")
        self.assertEqual(calls, ["a_share", "tencent_a_share", "mootdx", "baostock", "yfinance"])

    def test_realtime_price_cross_source_warning(self):
        now = datetime(2026, 6, 15, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai"))

        def quote(source, price):
            return {
                "source": source,
                "symbol": "600519.SS",
                "price": price,
                "quote_time": now,
                "retrieved_at": now,
            }

        with mock.patch.object(a_share, "_quote_from_eastmoney", return_value=quote("eastmoney", 100.0)):
            with mock.patch.object(a_share, "_quote_from_sina", return_value=quote("sina", 101.0)):
                with mock.patch.object(a_share, "_quote_from_tencent", return_value=quote("tencent", 100.1)):
                    with mock.patch.object(
                        a_share,
                        "_quote_from_ths_fund_flow",
                        side_effect=NoMarketDataError("600519", "600519.SS", "mocked"),
                    ):
                        with mock.patch.object(a_share, "_is_stale_quote", return_value=False):
                            result = a_share.get_a_share_realtime_quote("600519")

        self.assertEqual(result["source"], "sina")
        self.assertTrue(any("价格差异" in warning for warning in result["warnings"]))

    def test_realtime_skips_heavy_sources_when_direct_sources_succeed(self):
        now = datetime(2026, 6, 15, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai"))

        def quote(source, price):
            return {
                "source": source,
                "symbol": "600519.SS",
                "price": price,
                "quote_time": now,
                "retrieved_at": now,
            }

        with mock.patch.object(a_share, "_quote_from_sina", return_value=quote("sina", 100.0)) as sina:
            with mock.patch.object(a_share, "_quote_from_tencent", return_value=quote("tencent", 100.1)) as tencent:
                with mock.patch.object(a_share, "_quote_from_eastmoney") as eastmoney:
                    with mock.patch.object(a_share, "_quote_from_ths_fund_flow") as ths:
                        with mock.patch.object(a_share, "_is_stale_quote", return_value=False):
                            result = a_share.get_a_share_realtime_quote("600519")

        self.assertEqual(result["source"], "sina")
        self.assertEqual(result["fallback_chain"], "sina -> tencent")
        self.assertTrue(sina.called)
        self.assertTrue(tencent.called)
        eastmoney.assert_not_called()
        ths.assert_not_called()

    def test_realtime_source_cooldown_skips_recent_network_failure(self):
        calls = []
        now = datetime(2026, 6, 15, 10, 0, tzinfo=ZoneInfo("Asia/Shanghai"))

        def quote(source, price):
            return {
                "source": source,
                "symbol": "600519.SS",
                "price": price,
                "quote_time": now,
                "retrieved_at": now,
            }

        def eastmoney_timeout(*_args, **_kwargs):
            calls.append("eastmoney")
            raise TimeoutError("timeout")

        def sina_quote(*_args, **_kwargs):
            calls.append("sina")
            return quote("sina", 100.0)

        def tencent_missing(symbol, *_args, **_kwargs):
            calls.append("tencent")
            raise NoMarketDataError(symbol, "600519.SS", "no rows")

        def ths_missing(symbol, *_args, **_kwargs):
            calls.append("tonghuashun_fund_flow")
            raise NoMarketDataError(symbol, "600519.SS", "no rows")

        with mock.patch.object(a_share, "_quote_from_eastmoney", side_effect=eastmoney_timeout):
            with mock.patch.object(a_share, "_quote_from_sina", side_effect=sina_quote):
                with mock.patch.object(a_share, "_quote_from_tencent", side_effect=tencent_missing):
                    with mock.patch.object(a_share, "_quote_from_ths_fund_flow", side_effect=ths_missing):
                        with mock.patch.dict(
                            os.environ,
                            {"TRADINGAGENTS_A_SHARE_ENABLE_HEAVY_QUOTE_SOURCES": "1"},
                        ):
                            first = a_share.get_a_share_realtime_quote("600519")
                            a_share._realtime_cache.clear()
                            second = a_share.get_a_share_realtime_quote("600519")

        self.assertEqual(first["source"], "sina")
        self.assertEqual(second["source"], "sina")
        self.assertEqual(
            calls,
            [
                "sina",
                "tencent",
                "eastmoney",
                "tonghuashun_fund_flow",
                "sina",
                "tencent",
                "tonghuashun_fund_flow",
            ],
        )
        self.assertTrue(any("cooldown" in str(w) for w in second.get("warnings", [])))

    def test_tencent_public_kline_parser(self):
        payload = {
            "code": 0,
            "data": {
                "sh600519": {
                    "qfqday": [["2026-01-02", "10", "10.5", "11", "9.8", "10000"]]
                }
            },
        }

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                import json

                return json.dumps(payload).encode("utf-8")

        with mock.patch.object(tencent_a_share, "urlopen", return_value=FakeResponse()):
            data = tencent_a_share.fetch_tencent_a_share_ohlcv("600519", "2026-01-01", "2026-01-10")

        self.assertEqual(data.attrs.get("source"), "tencent")
        self.assertEqual(float(data["Close"].iloc[0]), 10.5)

    def test_okx_symbol_mapping_accepts_yahoo_crypto(self):
        self.assertEqual(okx._okx_inst_id("BTC-USD"), "BTC-USDT")
        self.assertEqual(okx._okx_inst_id("ETH/USDT"), "ETH-USDT")
        self.assertEqual(okx._okx_swap_id("BTC-USD"), "BTC-USDT-SWAP")

    def test_okx_public_ticker_parser(self):
        class FakeResponse:
            def raise_for_status(self):
                return None

            def json(self):
                return {
                    "code": "0",
                    "data": [
                        {
                            "instId": "BTC-USDT",
                            "last": "65000.5",
                            "open24h": "64000",
                            "high24h": "66000",
                            "low24h": "63000",
                            "vol24h": "123.45",
                            "volCcy24h": "8000000",
                            "ts": "1781875200000",
                        }
                    ],
                }

        with mock.patch.object(okx.requests, "get", return_value=FakeResponse()):
            quote = okx.fetch_okx_ticker("BTC-USD")

        self.assertEqual(quote["source"], "okx")
        self.assertEqual(quote["symbol"], "BTC-USDT")
        self.assertEqual(float(quote["price"]), 65000.5)
        self.assertEqual(float(quote["high"]), 66000.0)

    def test_binance_public_kline_parser(self):
        payload = [
            [
                1767225600000,
                "100.0",
                "110.0",
                "95.0",
                "105.0",
                "123.45",
                1767311999999,
                "10000",
                50,
                "60",
                "6000",
                "0",
            ]
        ]

        with mock.patch.object(binance_public, "_get_json", return_value=payload):
            data = binance_public.fetch_binance_ohlcv("BTC-USD", "2026-01-01", "2026-01-01")

        self.assertEqual(data.attrs.get("source"), "binance_public")
        self.assertEqual(float(data["Close"].iloc[0]), 105.0)

    def test_binance_public_ticker_parser(self):
        payload = {
            "symbol": "BTCUSDT",
            "lastPrice": "65001.5",
            "openPrice": "64000",
            "highPrice": "66000",
            "lowPrice": "63000",
            "volume": "120.5",
            "quoteVolume": "7800000",
            "closeTime": 1781875200000,
        }

        with mock.patch.object(binance_public, "_get_json", return_value=payload):
            quote = binance_public.fetch_binance_quote("BTC-USD")

        self.assertEqual(quote["source"], "binance_public")
        self.assertEqual(quote["symbol"], "BTCUSDT")
        self.assertEqual(float(quote["price"]), 65001.5)
        self.assertEqual(float(quote["volume"]), 120.5)

    def test_crypto_route_uses_okx_binance_yfinance_chain(self):
        calls = []

        def missing(name):
            def inner(symbol, *args, **kwargs):
                calls.append(name)
                raise NoMarketDataError(symbol, symbol, "no rows")

            return inner

        def binance(symbol, *args, **kwargs):
            calls.append("binance")
            return "binance data"

        patched = {
            "a_share": missing("a_share"),
            "yfinance": missing("yfinance"),
            "okx": missing("okx"),
            "binance": binance,
            "stooq": missing("stooq"),
        }
        with mock.patch.object(interface, "get_vendor", return_value="yfinance"):
            with mock.patch.dict(interface.VENDOR_METHODS, {"get_stock_data": patched}, clear=False):
                result = interface.route_to_vendor("get_stock_data", "BTC-USD", "2026-01-01", "2026-01-10")

        self.assertEqual(result, "binance data")
        self.assertEqual(calls, ["okx", "binance"])


if __name__ == "__main__":
    unittest.main()

"""Tests that empty vendor results never become fabricated data.

Covers two systematic fixes:
  - load_ohlcv must not cache an empty download (cache poisoning), and must
    raise NoMarketDataError instead of returning an empty frame.
  - route_to_vendor must convert NoMarketDataError into a single explicit
    "NO_DATA_AVAILABLE" sentinel after all vendors are exhausted.
"""

import os
import shutil
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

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

from tradingagents.dataflows import nasdaq, stockstats_utils, interface
from tradingagents.dataflows import utils as dataflow_utils
from tradingagents.dataflows.config import set_config
from tradingagents.dataflows.symbol_utils import NoMarketDataError
from tradingagents.dataflows.utils import ensure_writable_directory


@pytest.mark.unit
def test_nasdaq_number_parser_treats_na_as_missing():
    assert nasdaq._clean_number("N/A") is None
    assert nasdaq._clean_number("--") is None
    assert nasdaq._clean_number("$1,234.50") == 1234.5


@pytest.mark.unit
def test_ensure_writable_directory_is_thread_safe(tmp_path):
    dataflow_utils._clear_writable_directory_cache()
    cache_dir = tmp_path / "cache"

    with ThreadPoolExecutor(max_workers=50) as executor:
        results = list(executor.map(lambda _idx: ensure_writable_directory(cache_dir), range(50)))

    assert len(set(results)) == 1
    assert not list(cache_dir.glob(".write-test-*"))


@pytest.mark.unit
def test_ensure_writable_directory_uses_cached_probe(tmp_path, monkeypatch):
    dataflow_utils._clear_writable_directory_cache()
    cache_dir = tmp_path / "cache"

    ensure_writable_directory(cache_dir)

    original_open = dataflow_utils.Path.open

    def fail_on_second_probe(self, *args, **kwargs):
        if self.name.startswith(".write-test-"):
            raise AssertionError("write-test probe should be cached")
        return original_open(self, *args, **kwargs)

    monkeypatch.setattr(dataflow_utils.Path, "open", fail_on_second_probe)
    assert ensure_writable_directory(cache_dir) == str(cache_dir)


@pytest.mark.unit
def test_stale_write_test_files_do_not_block_cache_probe(tmp_path):
    dataflow_utils._clear_writable_directory_cache()
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    stale = cache_dir / ".write-test-stale"
    stale.write_text("leftover", encoding="utf-8")
    old = 1
    os.utime(stale, (old, old))

    assert ensure_writable_directory(cache_dir) == str(cache_dir)
    assert not stale.exists()


@pytest.mark.unit
class TestLoadOhlcvNoPoison(unittest.TestCase):
    def setUp(self):
        stockstats_utils._clear_yfinance_cooldown()
        stockstats_utils._clear_ohlcv_source_cooldowns()
        os.environ["TRADINGAGENTS_MIN_OHLCV_ROWS"] = "1"
        self._tmp = os.path.join(os.path.dirname(__file__), "_tmp_cache")
        if os.path.isdir(self._tmp):
            shutil.rmtree(self._tmp)
        os.makedirs(self._tmp, exist_ok=True)
        set_config({"data_cache_dir": self._tmp})

    def tearDown(self):
        for f in os.listdir(self._tmp):
            path = os.path.join(self._tmp, f)
            if os.path.isdir(path):
                shutil.rmtree(path)
            else:
                os.remove(path)
        os.rmdir(self._tmp)
        os.environ.pop("TRADINGAGENTS_ENABLE_YFINANCE_OHLCV", None)
        os.environ.pop("TRADINGAGENTS_MIN_OHLCV_ROWS", None)
        stockstats_utils._clear_yfinance_cooldown()
        stockstats_utils._clear_ohlcv_source_cooldowns()

    def test_empty_download_raises_and_does_not_cache(self):
        os.environ["TRADINGAGENTS_ENABLE_YFINANCE_OHLCV"] = "1"
        empty = pd.DataFrame()
        with mock.patch.object(stockstats_utils.yf, "download", return_value=empty):
            with mock.patch.object(
                stockstats_utils,
                "fetch_tencent_us_ohlcv",
                side_effect=NoMarketDataError("FAKE", "FAKE", "no rows"),
            ):
                with mock.patch.object(
                    stockstats_utils,
                    "fetch_nasdaq_ohlcv",
                    side_effect=NoMarketDataError("FAKE", "FAKE", "no rows"),
                ):
                    with mock.patch.object(
                        stockstats_utils,
                        "fetch_stooq_ohlcv",
                        side_effect=NoMarketDataError("FAKE", "FAKE", "no rows"),
                    ):
                        with self.assertRaises(NoMarketDataError):
                            stockstats_utils.load_ohlcv("FAKE", "2026-01-01")
        # Nothing should have been written to the cache.
        self.assertEqual(os.listdir(self._tmp), [])

        # A second call must re-attempt the fetch (no poisoned cache served).
        with mock.patch.object(stockstats_utils.yf, "download", return_value=empty) as dl2:
            with mock.patch.object(
                stockstats_utils,
                "fetch_tencent_us_ohlcv",
                side_effect=NoMarketDataError("FAKE", "FAKE", "no rows"),
            ):
                with mock.patch.object(
                    stockstats_utils,
                    "fetch_nasdaq_ohlcv",
                    side_effect=NoMarketDataError("FAKE", "FAKE", "no rows"),
                ):
                    with mock.patch.object(
                        stockstats_utils,
                        "fetch_stooq_ohlcv",
                        side_effect=NoMarketDataError("FAKE", "FAKE", "no rows"),
                    ):
                        with self.assertRaises(NoMarketDataError):
                            stockstats_utils.load_ohlcv("FAKE", "2026-01-01")
            self.assertTrue(dl2.called)

    def test_low_limit_sources_are_tried_before_yfinance_for_indicators(self):
        empty = pd.DataFrame()
        fallback = pd.DataFrame(
            {
                "Date": pd.to_datetime(["2025-12-30", "2025-12-31"]),
                "Open": [10.0, 11.0],
                "High": [12.0, 13.0],
                "Low": [9.0, 10.0],
                "Close": [11.5, 12.5],
                "Adj Close": [11.5, 12.5],
                "Volume": [1000, 1200],
            }
        )

        with mock.patch.object(
            stockstats_utils,
            "fetch_tencent_us_ohlcv",
            side_effect=NoMarketDataError("FAKE", "FAKE", "no rows"),
        ) as tencent_us:
            with mock.patch.object(
                stockstats_utils, "fetch_nasdaq_ohlcv", return_value=fallback
            ) as nasdaq:
                with mock.patch.object(
                    stockstats_utils,
                    "fetch_stooq_ohlcv",
                    side_effect=NoMarketDataError("FAKE", "FAKE", "no rows"),
                ) as stooq:
                    with mock.patch.object(stockstats_utils.yf, "download", return_value=empty) as yf_download:
                        data = stockstats_utils.load_ohlcv("FAKE", "2026-01-01")

        self.assertTrue(tencent_us.called)
        self.assertTrue(nasdaq.called)
        self.assertFalse(stooq.called)
        self.assertFalse(yf_download.called)
        self.assertEqual(list(data["Close"]), [11.5, 12.5])
        self.assertEqual(len(os.listdir(self._tmp)), 1)

    def test_ohlcv_network_failure_enters_cooldown_and_skips_next_symbol(self):
        calls = []
        fallback = pd.DataFrame(
            {
                "Date": pd.to_datetime(["2025-12-31"]),
                "Open": [10.0],
                "High": [12.0],
                "Low": [9.0],
                "Close": [11.5],
                "Adj Close": [11.5],
                "Volume": [1000],
            }
        )

        def tencent_timeout(*_args, **_kwargs):
            calls.append("tencent_us")
            raise TimeoutError("timeout")

        def nasdaq_ok(*_args, **_kwargs):
            calls.append("nasdaq")
            return fallback.copy()

        with mock.patch.dict(os.environ, {"TRADINGAGENTS_OHLCV_SOURCE_COOLDOWN_SECONDS": "3600"}):
            with mock.patch.object(stockstats_utils, "fetch_tencent_us_ohlcv", side_effect=tencent_timeout):
                with mock.patch.object(stockstats_utils, "fetch_nasdaq_ohlcv", side_effect=nasdaq_ok):
                    with mock.patch.object(stockstats_utils, "fetch_stooq_ohlcv") as stooq:
                        first = stockstats_utils.load_ohlcv("FAKE1", "2026-01-01")
                        second = stockstats_utils.load_ohlcv("FAKE2", "2026-01-01")

        self.assertEqual(float(first["Close"].iloc[-1]), 11.5)
        self.assertEqual(float(second["Close"].iloc[-1]), 11.5)
        self.assertEqual(calls, ["tencent_us", "nasdaq", "nasdaq"])
        stooq.assert_not_called()
        cooldowns = stockstats_utils.get_ohlcv_source_cooldown_snapshot()
        self.assertTrue(any(item["vendor"] == "tencent_us" for item in cooldowns))

    def test_ohlcv_no_data_does_not_cooldown_source(self):
        calls = []
        fallback = pd.DataFrame(
            {
                "Date": pd.to_datetime(["2025-12-31"]),
                "Open": [10.0],
                "High": [12.0],
                "Low": [9.0],
                "Close": [11.5],
                "Adj Close": [11.5],
                "Volume": [1000],
            }
        )

        def tencent_no_data(symbol, *_args, **_kwargs):
            calls.append("tencent_us")
            raise NoMarketDataError(symbol, symbol, "no rows")

        def nasdaq_ok(*_args, **_kwargs):
            calls.append("nasdaq")
            return fallback.copy()

        with mock.patch.object(stockstats_utils, "fetch_tencent_us_ohlcv", side_effect=tencent_no_data):
            with mock.patch.object(stockstats_utils, "fetch_nasdaq_ohlcv", side_effect=nasdaq_ok):
                stockstats_utils.load_ohlcv("FAKE1", "2026-01-01")
                stockstats_utils.load_ohlcv("FAKE2", "2026-01-01")

        self.assertEqual(calls, ["tencent_us", "nasdaq", "tencent_us", "nasdaq"])
        self.assertEqual(stockstats_utils.get_ohlcv_source_cooldown_snapshot(), [])

    def test_ohlcv_source_with_too_few_rows_falls_through(self):
        os.environ["TRADINGAGENTS_MIN_OHLCV_ROWS"] = "2"
        one_row = pd.DataFrame(
            {
                "Date": pd.to_datetime(["2025-12-30"]),
                "Open": [10.0],
                "High": [12.0],
                "Low": [9.0],
                "Close": [11.5],
                "Adj Close": [11.5],
                "Volume": [1000],
            }
        )
        fallback = pd.DataFrame(
            {
                "Date": pd.to_datetime(["2025-12-30", "2025-12-31"]),
                "Open": [10.0, 11.0],
                "High": [12.0, 13.0],
                "Low": [9.0, 10.0],
                "Close": [11.5, 12.5],
                "Adj Close": [11.5, 12.5],
                "Volume": [1000, 1200],
            }
        )

        with mock.patch.object(stockstats_utils, "fetch_tencent_us_ohlcv", return_value=one_row) as tencent_us:
            with mock.patch.object(stockstats_utils, "fetch_nasdaq_ohlcv", return_value=fallback) as nasdaq:
                with mock.patch.object(stockstats_utils, "fetch_stooq_ohlcv") as stooq:
                    data = stockstats_utils.load_ohlcv("FAKE", "2026-01-01")

        self.assertTrue(tencent_us.called)
        self.assertTrue(nasdaq.called)
        stooq.assert_not_called()
        self.assertEqual(list(data["Close"]), [11.5, 12.5])

    def test_cache_with_too_few_rows_is_treated_as_miss(self):
        os.environ["TRADINGAGENTS_MIN_OHLCV_ROWS"] = "2"
        today = pd.Timestamp.today()
        start_str = (today - pd.DateOffset(years=5)).strftime("%Y-%m-%d")
        end_str = today.strftime("%Y-%m-%d")
        cache_file = os.path.join(self._tmp, f"FAKE-YFin-data-{start_str}-{end_str}.csv")
        pd.DataFrame(
            {
                "Date": pd.to_datetime(["2025-12-30"]),
                "Open": [10.0],
                "High": [12.0],
                "Low": [9.0],
                "Close": [11.5],
                "Adj Close": [11.5],
                "Volume": [1000],
            }
        ).to_csv(cache_file, index=False)
        fallback = pd.DataFrame(
            {
                "Date": pd.to_datetime(["2025-12-30", "2025-12-31"]),
                "Open": [10.0, 11.0],
                "High": [12.0, 13.0],
                "Low": [9.0, 10.0],
                "Close": [11.5, 12.5],
                "Adj Close": [11.5, 12.5],
                "Volume": [1000, 1200],
            }
        )

        with mock.patch.object(stockstats_utils, "fetch_tencent_us_ohlcv", return_value=fallback) as tencent_us:
            data = stockstats_utils.load_ohlcv("FAKE", "2026-01-01")

        self.assertTrue(tencent_us.called)
        self.assertEqual(list(data["Close"]), [11.5, 12.5])

    def test_yfinance_cooldown_skips_indicator_fallback_after_rate_limit(self):
        os.environ["TRADINGAGENTS_ENABLE_YFINANCE_OHLCV"] = "1"
        stockstats_utils._mark_yfinance_cooldown()

        with mock.patch.object(
            stockstats_utils,
            "fetch_tencent_us_ohlcv",
            side_effect=NoMarketDataError("FAKE", "FAKE", "no rows"),
        ):
            with mock.patch.object(
                stockstats_utils,
                "fetch_stooq_ohlcv",
                side_effect=NoMarketDataError("FAKE", "FAKE", "no rows"),
            ):
                with mock.patch.object(
                    stockstats_utils,
                    "fetch_nasdaq_ohlcv",
                    side_effect=NoMarketDataError("FAKE", "FAKE", "no rows"),
                ):
                    with mock.patch.object(stockstats_utils.yf, "download") as yf_download:
                        with self.assertRaises(NoMarketDataError):
                            stockstats_utils.load_ohlcv("FAKE", "2026-01-01")

        yf_download.assert_not_called()

    def test_yfinance_ohlcv_fallback_is_disabled_by_default(self):
        with mock.patch.object(
            stockstats_utils,
            "fetch_tencent_us_ohlcv",
            side_effect=NoMarketDataError("FAKE", "FAKE", "no rows"),
        ):
            with mock.patch.object(
                stockstats_utils,
                "fetch_stooq_ohlcv",
                side_effect=NoMarketDataError("FAKE", "FAKE", "no rows"),
            ):
                with mock.patch.object(
                    stockstats_utils,
                    "fetch_nasdaq_ohlcv",
                    side_effect=NoMarketDataError("FAKE", "FAKE", "no rows"),
                ):
                    with mock.patch.object(stockstats_utils.yf, "download") as yf_download:
                        with self.assertRaises(NoMarketDataError):
                            stockstats_utils.load_ohlcv("FAKE", "2026-01-01")

        yf_download.assert_not_called()

    def test_yfinance_fallback_uses_fast_timeout_without_sleep_retry(self):
        os.environ["TRADINGAGENTS_ENABLE_YFINANCE_OHLCV"] = "1"
        empty = pd.DataFrame()

        with mock.patch.dict(
            os.environ,
            {
                "TRADINGAGENTS_PUBLIC_DATA_TIMEOUT": "",
                "TRADINGAGENTS_PUBLIC_DATA_TIMEOUT_SECONDS": "",
            },
        ):
            with mock.patch.object(
                stockstats_utils,
                "fetch_tencent_us_ohlcv",
                side_effect=NoMarketDataError("FAKE", "FAKE", "no rows"),
            ):
                with mock.patch.object(
                    stockstats_utils,
                    "fetch_stooq_ohlcv",
                    side_effect=NoMarketDataError("FAKE", "FAKE", "no rows"),
                ):
                    with mock.patch.object(
                        stockstats_utils,
                        "fetch_nasdaq_ohlcv",
                        side_effect=NoMarketDataError("FAKE", "FAKE", "no rows"),
                    ):
                        with mock.patch.object(stockstats_utils.yf, "download", return_value=empty) as yf_download:
                            with self.assertRaises(NoMarketDataError):
                                stockstats_utils.load_ohlcv("FAKE", "2026-01-01")

        self.assertEqual(yf_download.call_count, 1)
        self.assertEqual(yf_download.call_args.kwargs["timeout"], 5.0)

    def test_hk_indicator_loader_tries_tencent_hk_before_yfinance(self):
        fallback = pd.DataFrame(
            {
                "Date": pd.to_datetime(["2026-06-18"]),
                "Open": [440.0],
                "High": [446.2],
                "Low": [435.6],
                "Close": [440.2],
                "Adj Close": [440.2],
                "Volume": [30119117],
            }
        )

        with mock.patch.object(stockstats_utils, "fetch_tencent_hk_ohlcv", return_value=fallback) as tencent_hk:
            with mock.patch.object(stockstats_utils.yf, "download") as yf_download:
                data = stockstats_utils.load_ohlcv("0700.HK", "2026-06-18")

        self.assertTrue(tencent_hk.called)
        yf_download.assert_not_called()
        self.assertEqual(float(data["Close"].iloc[0]), 440.2)

    def test_unusable_cache_path_falls_back_to_writable_directory(self):
        bad_cache_path = os.path.join(self._tmp, "cache-file")
        fallback_path = os.path.join(self._tmp, "fallback-cache")
        with open(bad_cache_path, "w", encoding="utf-8") as handle:
            handle.write("not a directory")

        resolved = ensure_writable_directory(bad_cache_path, fallback_path)

        self.assertEqual(os.path.realpath(resolved), os.path.realpath(fallback_path))
        self.assertTrue(os.path.isdir(fallback_path))


@pytest.mark.unit
class TestRouteToVendorSentinel(unittest.TestCase):
    def setUp(self):
        self._env_patch = mock.patch.dict(os.environ, {"TRADINGAGENTS_VENDOR_DISK_CACHE_ENABLED": "0"})
        self._env_patch.start()
        interface._clear_vendor_cooldowns()
        interface._clear_vendor_result_cache()
        interface._clear_vendor_throttle_state()
        interface._clear_vendor_disk_cache_stats()

    def tearDown(self):
        interface._clear_vendor_cooldowns()
        interface._clear_vendor_result_cache()
        interface._clear_vendor_throttle_state()
        interface._clear_vendor_disk_cache_stats()
        self._env_patch.stop()

    def test_default_route_prefers_low_limit_market_sources(self):
        calls = []

        def stooq_stock(*_args, **_kwargs):
            calls.append("stooq")
            return "stooq data"

        def yfinance_stock(*_args, **_kwargs):
            calls.append("yfinance")
            return "yfinance data"

        patched = {"stooq": stooq_stock, "yfinance": yfinance_stock}
        with mock.patch.object(interface, "get_vendor", return_value="default"):
            with mock.patch.dict(interface.VENDOR_METHODS, {"get_stock_data": patched}, clear=False):
                result = interface.route_to_vendor(
                    "get_stock_data", "AAPL", "2026-01-01", "2026-01-10"
                )

        self.assertEqual(result, "stooq data")
        self.assertEqual(calls, ["stooq"])

    def test_rate_limited_vendor_enters_cooldown_and_is_skipped_next_call(self):
        calls = []

        def yfinance_news(*_args, **_kwargs):
            calls.append("yfinance")
            return "Error: Too Many Requests"

        def gdelt_news(*_args, **_kwargs):
            calls.append("gdelt")
            return "## GDELT news for AAPL\n\nreal article"

        patched = {"yfinance": yfinance_news, "gdelt": gdelt_news}
        with mock.patch.dict(
            os.environ,
            {
                "TRADINGAGENTS_VENDOR_COOLDOWN_SECONDS": "3600",
                "TRADINGAGENTS_VENDOR_CACHE_SECONDS": "0",
            },
        ):
            with mock.patch.object(interface, "get_vendor", return_value="yfinance,gdelt"):
                with mock.patch.dict(interface.VENDOR_METHODS, {"get_news": patched}, clear=False):
                    first = interface.route_to_vendor("get_news", "AAPL", "2026-06-05", "2026-06-12")
                    second = interface.route_to_vendor("get_news", "AAPL", "2026-06-05", "2026-06-12")

        self.assertIn("GDELT news", first)
        self.assertIn("GDELT news", second)
        self.assertEqual(calls, ["yfinance", "gdelt", "gdelt"])

    def test_blocked_public_vendor_enters_cooldown_and_is_skipped_next_call(self):
        calls = []

        def stooq_stock(*_args, **_kwargs):
            calls.append("stooq")
            raise RuntimeError(
                "403 Client Error: Forbidden for url: https://stooq.com/q/d/l/"
            )

        def nasdaq_stock(*_args, **_kwargs):
            calls.append("nasdaq")
            return "nasdaq data"

        patched = {"stooq": stooq_stock, "nasdaq": nasdaq_stock}
        with mock.patch.dict(
            os.environ,
            {
                "TRADINGAGENTS_VENDOR_COOLDOWN_SECONDS": "3600",
                "TRADINGAGENTS_VENDOR_CACHE_SECONDS": "0",
                "TRADINGAGENTS_VENDOR_MIN_INTERVAL_SECONDS": "0",
            },
        ):
            with mock.patch.object(interface, "get_vendor", return_value="stooq,nasdaq"):
                with mock.patch.dict(interface.VENDOR_METHODS, {"get_stock_data": patched}, clear=False):
                    first = interface.route_to_vendor(
                        "get_stock_data", "AAPL", "2026-01-01", "2026-01-10"
                    )
                    second = interface.route_to_vendor(
                        "get_stock_data", "MSFT", "2026-01-01", "2026-01-10"
                    )

        self.assertEqual(first, "nasdaq data")
        self.assertEqual(second, "nasdaq data")
        self.assertEqual(calls, ["stooq", "nasdaq", "nasdaq"])

    def test_blocked_public_vendor_text_is_not_cached(self):
        calls = []

        def stooq_stock(*_args, **_kwargs):
            calls.append("stooq")
            return "HTTP Error 403: Blocked by public data source"

        def nasdaq_stock(*_args, **_kwargs):
            calls.append("nasdaq")
            return "nasdaq data"

        patched = {"stooq": stooq_stock, "nasdaq": nasdaq_stock}
        with mock.patch.dict(
            os.environ,
            {
                "TRADINGAGENTS_VENDOR_COOLDOWN_SECONDS": "3600",
                "TRADINGAGENTS_VENDOR_CACHE_SECONDS": "3600",
                "TRADINGAGENTS_VENDOR_MIN_INTERVAL_SECONDS": "0",
            },
        ):
            with mock.patch.object(interface, "get_vendor", return_value="stooq,nasdaq"):
                with mock.patch.dict(interface.VENDOR_METHODS, {"get_stock_data": patched}, clear=False):
                    first = interface.route_to_vendor(
                        "get_stock_data", "AAPL", "2026-01-01", "2026-01-10"
                    )
                    second = interface.route_to_vendor(
                        "get_stock_data", "MSFT", "2026-01-01", "2026-01-10"
                    )

        self.assertEqual(first, "nasdaq data")
        self.assertEqual(second, "nasdaq data")
        self.assertEqual(calls, ["stooq", "nasdaq", "nasdaq"])
        self.assertEqual(interface.get_vendor_cache_snapshot()["entries"], 2)

    def test_normal_no_data_does_not_cooldown_vendor(self):
        calls = []

        def stooq_stock(symbol, *_args, **_kwargs):
            calls.append("stooq")
            raise NoMarketDataError(symbol, symbol, "no rows")

        def nasdaq_stock(symbol, *_args, **_kwargs):
            calls.append("nasdaq")
            raise NoMarketDataError(symbol, symbol, "no rows")

        patched = {"stooq": stooq_stock, "nasdaq": nasdaq_stock}
        with mock.patch.dict(
            os.environ,
            {
                "TRADINGAGENTS_VENDOR_COOLDOWN_SECONDS": "3600",
                "TRADINGAGENTS_VENDOR_CACHE_SECONDS": "0",
                "TRADINGAGENTS_VENDOR_MIN_INTERVAL_SECONDS": "0",
            },
        ):
            with mock.patch.object(interface, "get_vendor", return_value="stooq,nasdaq"):
                with mock.patch.dict(interface.VENDOR_METHODS, {"get_stock_data": patched}, clear=False):
                    first = interface.route_to_vendor(
                        "get_stock_data", "FAKE1", "2026-01-01", "2026-01-10"
                    )
                    second = interface.route_to_vendor(
                        "get_stock_data", "FAKE2", "2026-01-01", "2026-01-10"
                    )

        self.assertIn("NO_DATA_AVAILABLE", first)
        self.assertIn("NO_DATA_AVAILABLE", second)
        self.assertEqual(calls, ["stooq", "nasdaq", "stooq", "nasdaq"])

    def test_successful_vendor_result_is_cached_to_reduce_repeated_public_calls(self):
        calls = []

        def stooq_stock(*_args, **_kwargs):
            calls.append("stooq")
            return "stooq cached data"

        patched = {"stooq": stooq_stock}
        with mock.patch.dict(os.environ, {"TRADINGAGENTS_VENDOR_CACHE_SECONDS": "3600"}):
            with mock.patch.object(interface, "get_vendor", return_value="stooq"):
                with mock.patch.dict(interface.VENDOR_METHODS, {"get_stock_data": patched}, clear=False):
                    first = interface.route_to_vendor(
                        "get_stock_data", "AAPL", "2026-01-01", "2026-01-10"
                    )
                    second = interface.route_to_vendor(
                        "get_stock_data", "AAPL", "2026-01-01", "2026-01-10"
                    )

        self.assertEqual(first, "stooq cached data")
        self.assertEqual(second, "stooq cached data")
        self.assertEqual(calls, ["stooq"])
        snapshot = interface.get_vendor_cache_snapshot()
        self.assertEqual(snapshot["entries"], 1)
        self.assertEqual(snapshot["by_method"], {"get_stock_data": 1})

    def test_successful_vendor_result_is_persisted_to_disk_cache(self):
        calls = []
        disk_cache_dir = os.path.join(os.path.dirname(__file__), "_tmp_vendor_disk_cache")
        if os.path.isdir(disk_cache_dir):
            shutil.rmtree(disk_cache_dir)
        os.makedirs(disk_cache_dir, exist_ok=True)

        def stooq_stock(*_args, **_kwargs):
            calls.append("stooq")
            return "stooq disk cached data"

        patched = {"stooq": stooq_stock}
        try:
            with mock.patch.dict(
                os.environ,
                {
                    "TRADINGAGENTS_VENDOR_CACHE_SECONDS": "3600",
                    "TRADINGAGENTS_VENDOR_DISK_CACHE_ENABLED": "1",
                    "TRADINGAGENTS_VENDOR_DISK_CACHE_DIR": disk_cache_dir,
                    "TRADINGAGENTS_VENDOR_MIN_INTERVAL_SECONDS": "0",
                },
            ):
                with mock.patch.object(interface, "get_vendor", return_value="stooq"):
                    with mock.patch.dict(interface.VENDOR_METHODS, {"get_stock_data": patched}, clear=False):
                        first = interface.route_to_vendor(
                            "get_stock_data", "AAPL", "2026-01-01", "2026-01-10"
                        )
                        interface._clear_vendor_result_cache()
                        second = interface.route_to_vendor(
                            "get_stock_data", "AAPL", "2026-01-01", "2026-01-10"
                        )

                snapshot = interface.get_vendor_cache_snapshot()
        finally:
            shutil.rmtree(disk_cache_dir, ignore_errors=True)

        self.assertEqual(first, "stooq disk cached data")
        self.assertEqual(second, "stooq disk cached data")
        self.assertEqual(calls, ["stooq"])
        self.assertEqual(snapshot["disk"]["hits"], 1)
        self.assertEqual(snapshot["disk"]["writes"], 1)

    def test_repeated_uncached_vendor_calls_are_throttled(self):
        calls = []

        def stooq_stock(*_args, **_kwargs):
            calls.append("stooq")
            return f"stooq data {len(calls)}"

        patched = {"stooq": stooq_stock}
        with mock.patch.dict(
            os.environ,
            {
                "TRADINGAGENTS_VENDOR_MIN_INTERVAL_SECONDS_STOOQ": "5",
                "TRADINGAGENTS_VENDOR_CACHE_SECONDS": "0",
            },
        ):
            with mock.patch.object(interface, "get_vendor", return_value="stooq"):
                with mock.patch.dict(interface.VENDOR_METHODS, {"get_stock_data": patched}, clear=False):
                    with mock.patch.object(interface.time, "time", side_effect=[100.0, 100.0, 101.0, 101.0]):
                        with mock.patch.object(interface.time, "sleep") as sleep:
                            first = interface.route_to_vendor(
                                "get_stock_data", "AAPL", "2026-01-01", "2026-01-10"
                            )
                            second = interface.route_to_vendor(
                                "get_stock_data", "MSFT", "2026-01-01", "2026-01-10"
                            )

        self.assertEqual(first, "stooq data 1")
        self.assertEqual(second, "stooq data 2")
        self.assertEqual(calls, ["stooq", "stooq"])
        sleep.assert_called_once_with(4.0)

    def test_vendor_throttle_snapshot_reports_enabled_sources(self):
        with mock.patch.dict(os.environ, {"TRADINGAGENTS_VENDOR_MIN_INTERVAL_SECONDS": "0"}):
            interface._clear_vendor_throttle_state()
            self.assertEqual(interface.get_vendor_throttle_snapshot()["enabled_vendors"], 0)

        snapshot = interface.get_vendor_throttle_snapshot()
        self.assertGreater(snapshot["enabled_vendors"], 0)
        vendors = {item["vendor"] for item in snapshot["vendors"]}
        self.assertIn("tencent_us", vendors)
        self.assertIn("yfinance", vendors)

    def test_missing_or_limited_results_are_not_cached(self):
        calls = []

        def missing_news(*_args, **_kwargs):
            calls.append("missing")
            return "No news found for AAPL"

        patched = {"rsshub": missing_news}
        with mock.patch.dict(os.environ, {"TRADINGAGENTS_VENDOR_CACHE_SECONDS": "3600"}):
            with mock.patch.object(interface, "get_vendor", return_value="rsshub"):
                with mock.patch.dict(interface.VENDOR_METHODS, {"get_news": patched}, clear=False):
                    first = interface.route_to_vendor("get_news", "AAPL", "2026-06-05", "2026-06-12")
                    second = interface.route_to_vendor("get_news", "AAPL", "2026-06-05", "2026-06-12")

        self.assertIn("NO_DATA_AVAILABLE", first)
        self.assertIn("NO_DATA_AVAILABLE", second)
        self.assertEqual(calls, ["missing", "missing"])
        snapshot = interface.get_vendor_cache_snapshot()
        self.assertEqual(snapshot["entries"], 0)
        self.assertEqual(snapshot["disk"]["writes"], 0)

    def test_string_placeholder_result_falls_through_to_next_vendor(self):
        def missing_news(*_args, **_kwargs):
            return "No news found for AAPL"

        def gdelt_news(*_args, **_kwargs):
            return "## GDELT news for AAPL\n\nreal article"

        patched = {"yfinance": missing_news, "gdelt": gdelt_news}
        with mock.patch.object(interface, "get_vendor", return_value="yfinance"):
            with mock.patch.dict(
                interface.VENDOR_METHODS, {"get_news": patched}, clear=False
            ):
                result = interface.route_to_vendor(
                    "get_news", "AAPL", "2026-06-05", "2026-06-12"
                )

        self.assertIn("GDELT news", result)
        self.assertNotIn("No news found", result)

    def test_unconfigured_rsshub_news_falls_through(self):
        def rsshub_missing(*_args, **_kwargs):
            raise NoMarketDataError("AAPL", "AAPL", "RSSHUB_BASE_URL is not configured")

        def yfinance_news(*_args, **_kwargs):
            return "## yfinance news for AAPL"

        patched = {"rsshub": rsshub_missing, "yfinance": yfinance_news}
        with mock.patch.object(interface, "get_vendor", return_value="rsshub"):
            with mock.patch.dict(interface.VENDOR_METHODS, {"get_news": patched}, clear=False):
                result = interface.route_to_vendor("get_news", "AAPL", "2026-06-05", "2026-06-12")

        self.assertIn("yfinance news", result)

    def test_each_report_data_method_has_a_fallback_vendor(self):
        report_methods = [
            "get_stock_data",
            "get_indicators",
            "get_fundamentals",
            "get_balance_sheet",
            "get_cashflow",
            "get_income_statement",
            "get_news",
            "get_global_news",
            "get_insider_transactions",
        ]

        for method in report_methods:
            with self.subTest(method=method):
                self.assertGreaterEqual(len(interface.VENDOR_METHODS[method]), 2)

        self.assertIn("sec", interface.VENDOR_METHODS["get_fundamentals"])
        self.assertIn("nasdaq", interface.VENDOR_METHODS["get_fundamentals"])
        self.assertIn("gdelt", interface.VENDOR_METHODS["get_news"])
        self.assertIn("gdelt", interface.VENDOR_METHODS["get_global_news"])
        self.assertIn("rsshub", interface.VENDOR_METHODS["get_news"])
        self.assertIn("binance", interface.VENDOR_METHODS["get_stock_data"])

    def test_no_data_from_all_vendors_returns_sentinel(self):
        def raises_no_data(symbol, *a, **k):
            raise NoMarketDataError(symbol, "GC=F", "no rows")

        patched = {"yfinance": raises_no_data, "alpha_vantage": raises_no_data}
        with mock.patch.dict(
            interface.VENDOR_METHODS, {"get_stock_data": patched}, clear=False
        ):
            result = interface.route_to_vendor(
                "get_stock_data", "XAUUSD+", "2026-01-01", "2026-01-10"
            )
        self.assertIn("NO_DATA_AVAILABLE", result)
        self.assertIn("XAUUSD+", result)
        self.assertIn("GC=F", result)
        self.assertIn("Do not estimate", result)

    def test_unconfigured_fallback_does_not_mask_no_data(self):
        # When the primary vendor reports no data and the fallback is simply
        # unavailable (e.g. missing API key -> raises), the no-data sentinel
        # must win rather than the fallback's incidental error crashing out.
        def raises_no_data(symbol, *a, **k):
            raise NoMarketDataError(symbol, symbol, "no rows")

        def raises_unavailable(symbol, *a, **k):
            raise ValueError("ALPHA_VANTAGE_API_KEY environment variable is not set.")

        patched = {"yfinance": raises_no_data, "alpha_vantage": raises_unavailable}
        with mock.patch.dict(
            interface.VENDOR_METHODS, {"get_stock_data": patched}, clear=False
        ):
            result = interface.route_to_vendor(
                "get_stock_data", "FAKE", "2026-01-01", "2026-01-10"
            )
        self.assertIn("NO_DATA_AVAILABLE", result)


if __name__ == "__main__":
    unittest.main()

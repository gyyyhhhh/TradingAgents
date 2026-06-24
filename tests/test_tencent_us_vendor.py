import unittest
import os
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

from tradingagents.dataflows import interface, tencent_us


class FakeResponse:
    def __init__(self, text="", payload=None, status_code=200):
        self.text = text
        self._payload = payload
        self.status_code = status_code
        self.apparent_encoding = "utf-8"
        self.encoding = "utf-8"

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._payload


def quote_text(symbol="AAPL"):
    parts = [""] * 64
    parts[0] = "delay"
    parts[1] = "Apple"
    parts[2] = f"{symbol}.OQ"
    parts[3] = "298.01"
    parts[4] = "295.95"
    parts[5] = "298.11"
    parts[6] = "85962201"
    parts[30] = "2026-06-18 16:00:02"
    parts[34] = "300.57"
    parts[35] = "295.62"
    parts[36] = "USD"
    parts[38] = "25625100141"
    parts[47] = "Apple Inc."
    return f'v_us{symbol}="' + "~".join(parts) + '";'


@pytest.mark.unit
class TencentUSVendorTests(unittest.TestCase):
    def setUp(self):
        self._env_patch = mock.patch.dict(os.environ, {"TRADINGAGENTS_VENDOR_DISK_CACHE_ENABLED": "0"})
        self._env_patch.start()
        interface._clear_vendor_cooldowns()
        interface._clear_vendor_result_cache()
        interface._clear_vendor_throttle_state()

    def tearDown(self):
        interface._clear_vendor_cooldowns()
        interface._clear_vendor_result_cache()
        interface._clear_vendor_throttle_state()
        self._env_patch.stop()

    def test_quote_parser(self):
        with mock.patch.object(tencent_us.requests, "get", return_value=FakeResponse(quote_text())):
            quote = tencent_us.fetch_tencent_us_quote("AAPL")

        self.assertEqual(quote["source"], "tencent_us")
        self.assertEqual(quote["symbol"], "AAPL")
        self.assertEqual(quote["price"], 298.01)
        self.assertEqual(quote["open"], 298.11)
        self.assertEqual(quote["high"], 300.57)
        self.assertEqual(quote["low"], 295.62)
        self.assertEqual(quote["currency"], "USD")

    def test_ohlcv_uses_quote_when_kline_has_no_rows_but_quote_date_matches(self):
        empty_kline = {"code": 0, "msg": "", "data": {"usAAPL": {"day": []}}}

        def fake_get(url, *args, **kwargs):
            if "fqkline" in url:
                return FakeResponse(payload=empty_kline)
            return FakeResponse(quote_text())

        with mock.patch.object(tencent_us.requests, "get", side_effect=fake_get):
            data = tencent_us.fetch_tencent_us_ohlcv("AAPL", "2026-06-18", "2026-06-18")

        self.assertEqual(data.attrs.get("source"), "tencent_us")
        self.assertEqual(len(data), 1)
        self.assertEqual(float(data["Close"].iloc[0]), 298.01)

    def test_route_prefers_tencent_us_before_yfinance_for_default_us_stock(self):
        calls = []

        def tencent_vendor(*_args, **_kwargs):
            calls.append("tencent_us")
            return "tencent us data"

        def yfinance_vendor(*_args, **_kwargs):
            calls.append("yfinance")
            return "yfinance data"

        patched = {"tencent_us": tencent_vendor, "yfinance": yfinance_vendor}
        with mock.patch.object(interface, "get_vendor", return_value="default"):
            with mock.patch.dict(interface.VENDOR_METHODS, {"get_stock_data": patched}, clear=False):
                result = interface.route_to_vendor(
                    "get_stock_data", "AAPL", "2026-06-18", "2026-06-18"
                )

        self.assertEqual(result, "tencent us data")
        self.assertEqual(calls, ["tencent_us"])


if __name__ == "__main__":
    unittest.main()

import unittest
import os
from unittest import mock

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

from tradingagents.dataflows import interface, tencent_hk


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


def quote_text():
    parts = [""] * 90
    parts[0] = "100"
    parts[1] = "腾讯控股"
    parts[2] = "00700"
    parts[3] = "440.200"
    parts[4] = "445.400"
    parts[5] = "440.000"
    parts[6] = "30119117.0"
    parts[30] = "2026/06/18 16:08:08"
    parts[34] = "446.200"
    parts[35] = "435.600"
    parts[38] = "13215630970.156"
    parts[47] = "TENCENT"
    parts[85] = "HKD"
    return 'v_hk00700="' + "~".join(parts) + '";'


@pytest.mark.unit
class TencentHKVendorTests(unittest.TestCase):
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

    def test_symbol_padding_and_quote_parser(self):
        self.assertEqual(tencent_hk._canonical_hk_symbol("700.HK"), "00700.HK")
        self.assertEqual(tencent_hk._tencent_hk_symbol("0700.HK"), "hk00700")

        with mock.patch.object(tencent_hk.requests, "get", return_value=FakeResponse(quote_text())):
            quote = tencent_hk.fetch_tencent_hk_quote("700.HK")

        self.assertEqual(quote["source"], "tencent_hk")
        self.assertEqual(quote["symbol"], "00700.HK")
        self.assertEqual(quote["price"], 440.2)
        self.assertEqual(quote["open"], 440.0)
        self.assertEqual(quote["high"], 446.2)
        self.assertEqual(quote["low"], 435.6)
        self.assertEqual(quote["currency"], "HKD")

    def test_ohlcv_parses_kline_rows(self):
        payload = {
            "code": 0,
            "msg": "",
            "data": {
                "hk00700": {
                    "day": [["2026-06-18", "440.000", "440.200", "446.200", "435.600", "30119117.0"]]
                }
            },
        }

        with mock.patch.object(tencent_hk.requests, "get", return_value=FakeResponse(payload=payload)):
            data = tencent_hk.fetch_tencent_hk_ohlcv("0700.HK", "2026-06-18", "2026-06-18")

        self.assertEqual(data.attrs.get("source"), "tencent_hk")
        self.assertEqual(len(data), 1)
        self.assertEqual(float(data["Close"].iloc[0]), 440.2)

    def test_route_prefers_tencent_hk_for_hk_symbols(self):
        calls = []

        def tencent_vendor(*_args, **_kwargs):
            calls.append("tencent_hk")
            return "tencent hk data"

        def yfinance_vendor(*_args, **_kwargs):
            calls.append("yfinance")
            return "yfinance data"

        patched = {"tencent_hk": tencent_vendor, "yfinance": yfinance_vendor, "tencent_us": yfinance_vendor}
        with mock.patch.object(interface, "get_vendor", return_value="default"):
            with mock.patch.dict(interface.VENDOR_METHODS, {"get_stock_data": patched}, clear=False):
                result = interface.route_to_vendor(
                    "get_stock_data", "0700.HK", "2026-06-18", "2026-06-18"
                )

        self.assertEqual(result, "tencent hk data")
        self.assertEqual(calls, ["tencent_hk"])


if __name__ == "__main__":
    unittest.main()

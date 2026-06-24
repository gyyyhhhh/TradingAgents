import unittest
from unittest import mock

import pytest

from tradingagents.dataflows import sina_quote


class FakeResponse:
    def __init__(self, text):
        self.text = text
        self.apparent_encoding = "gbk"

    def raise_for_status(self):
        return None


@pytest.mark.unit
class TestSinaQuoteVendor(unittest.TestCase):
    def test_sina_us_quote_parser(self):
        text = (
            'var hq_str_gb_aapl="Apple,298.0100,0.70,2026-06-19 09:45:08,'
            '2.0600,298.1100,300.5700,295.6200,317.4000,195.8050,85962167,'
            '52073977,4376196952922";'
        )

        with mock.patch.object(sina_quote.requests, "get", return_value=FakeResponse(text)):
            quote = sina_quote.fetch_sina_us_quote("AAPL")

        self.assertEqual(quote["source"], "sina_us")
        self.assertEqual(quote["symbol"], "AAPL")
        self.assertEqual(float(quote["price"]), 298.01)
        self.assertEqual(float(quote["high"]), 300.57)
        self.assertEqual(float(quote["volume"]), 85962167.0)

    def test_sina_hk_quote_parser(self):
        text = (
            'var hq_str_hk00700="TENCENT,腾讯控股,440.000,445.400,446.200,'
            '435.600,440.200,-5.200,-1.167,440.00000,440.20001,'
            '13215630970,30119117,0.000,0.000,675.134,420.400,'
            '2026/06/18,16:08";'
        )

        with mock.patch.object(sina_quote.requests, "get", return_value=FakeResponse(text)):
            quote = sina_quote.fetch_sina_hk_quote("0700.HK")

        self.assertEqual(quote["source"], "sina_hk")
        self.assertEqual(quote["symbol"], "00700.HK")
        self.assertEqual(float(quote["price"]), 440.2)
        self.assertEqual(float(quote["previous_close"]), 445.4)
        self.assertEqual(float(quote["volume"]), 30119117.0)


if __name__ == "__main__":
    unittest.main()

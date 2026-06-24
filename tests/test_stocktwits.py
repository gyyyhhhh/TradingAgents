import pytest

from tradingagents.dataflows import stocktwits


@pytest.mark.unit
def test_stocktwits_skips_a_share_without_network(monkeypatch):
    def fail_urlopen(*_args, **_kwargs):
        raise AssertionError("StockTwits should not be queried for A-shares")

    monkeypatch.setattr(stocktwits, "urlopen", fail_urlopen)

    result = stocktwits.fetch_stocktwits_messages("688981.SS")

    assert "not applicable for China A-share 688981.SS" in result
    assert "capital-flow" in result

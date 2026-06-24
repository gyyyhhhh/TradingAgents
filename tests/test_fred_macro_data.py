from __future__ import annotations

import os
import time
from unittest import mock

import pytest
import requests

from tradingagents.dataflows import fred, interface


class _Response:
    def __init__(self, payload=None, status_code=200, text=""):
        self._payload = payload or {}
        self.status_code = status_code
        self.text = text

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} error")

    def json(self):
        return self._payload


@pytest.fixture(autouse=True)
def _isolated_fred_state(monkeypatch, tmp_path):
    fred._clear_fred_runtime_state()
    monkeypatch.setenv("TRADINGAGENTS_FRED_CACHE_DIR", str(tmp_path / "fred_cache"))
    monkeypatch.setenv("TRADINGAGENTS_FRED_MIN_INTERVAL_SECONDS", "0")
    monkeypatch.setenv("TRADINGAGENTS_FRED_CACHE_TTL_SECONDS", "86400")
    yield
    fred._clear_fred_runtime_state()


@pytest.mark.unit
def test_fred_macro_snapshot_contains_latest_previous_change(monkeypatch):
    monkeypatch.setenv("FRED_API_KEY", "test-key")
    monkeypatch.delenv("TRADINGAGENTS_PUBLIC_DATA_TIMEOUT", raising=False)
    monkeypatch.delenv("TRADINGAGENTS_PUBLIC_DATA_TIMEOUT_SECONDS", raising=False)

    def fake_get(_url, params, timeout):
        assert params["file_type"] == "json"
        assert params["api_key"] == "test-key"
        assert timeout == 5.0
        return _Response(
            {
                "observations": [
                    {"date": "2026-04-01", "value": "4.25"},
                    {"date": "2026-05-01", "value": "4.50"},
                    {"date": "2026-06-01", "value": "."},
                ]
            }
        )

    monkeypatch.setattr(fred.requests, "get", fake_get)

    result = fred.get_macro_data_fred("2026-06-20", 120, "FEDFUNDS")

    assert "FRED Macro Data Snapshot" in result
    assert "FEDFUNDS" in result
    assert "2026-05-01" in result
    assert "4.50" in result
    assert "+0.25" in result
    assert "release lags" in result


@pytest.mark.unit
def test_fred_macro_reports_missing_key_without_fabricating(monkeypatch):
    monkeypatch.delenv("FRED_API_KEY", raising=False)
    monkeypatch.delenv("TRADINGAGENTS_FRED_API_KEY", raising=False)

    result = fred.get_macro_data_fred("2026-06-20", 120, "FEDFUNDS")

    assert "NO_DATA_AVAILABLE" in result
    assert "FRED_API_KEY" in result
    assert "Do not estimate or fabricate" in result


@pytest.mark.unit
def test_fred_macro_reports_http_failure_without_fabricating(monkeypatch):
    monkeypatch.setenv("FRED_API_KEY", "test-key")
    monkeypatch.setattr(fred.requests, "get", lambda *_args, **_kwargs: _Response(status_code=504))

    result = fred.get_macro_data_fred("2026-06-20", 120, "FEDFUNDS")

    assert "NO_DATA_AVAILABLE" in result
    assert "504" in result
    assert "Do not estimate or fabricate" in result


@pytest.mark.unit
def test_fred_macro_empty_observations_are_explicit(monkeypatch):
    monkeypatch.setenv("FRED_API_KEY", "test-key")
    monkeypatch.setattr(fred.requests, "get", lambda *_args, **_kwargs: _Response({"observations": []}))

    result = fred.get_macro_data_fred("2026-06-20", 120, "FEDFUNDS")

    assert "NO_DATA_AVAILABLE" in result
    assert "no usable observations" in result


@pytest.mark.unit
def test_fred_uses_per_series_cache(monkeypatch):
    monkeypatch.setenv("FRED_API_KEY", "test-key")
    calls = {"count": 0}

    def fake_get(_url, params, timeout):
        calls["count"] += 1
        return _Response(
            {
                "observations": [
                    {"date": "2026-04-01", "value": "4.25"},
                    {"date": "2026-05-01", "value": "4.50"},
                ]
            }
        )

    monkeypatch.setattr(fred.requests, "get", fake_get)

    first = fred.get_macro_data_fred("2026-06-20", 120, "FEDFUNDS")
    second = fred.get_macro_data_fred("2026-06-20", 120, "FEDFUNDS")

    assert calls["count"] == 1
    assert "4.50" in first
    assert "4.50" in second
    assert fred.get_fred_cache_snapshot()["entries"] == 1


@pytest.mark.unit
def test_fred_rate_limits_between_series(monkeypatch):
    monkeypatch.setenv("FRED_API_KEY", "test-key")
    monkeypatch.setenv("TRADINGAGENTS_FRED_MIN_INTERVAL_SECONDS", "1")
    sleeps = []
    now = {"value": 100.0}

    def fake_time():
        return now["value"]

    def fake_sleep(seconds):
        sleeps.append(seconds)
        now["value"] += seconds

    def fake_get(_url, params, timeout):
        return _Response({"observations": [{"date": "2026-05-01", "value": "1"}]})

    monkeypatch.setattr(fred.time, "time", fake_time)
    monkeypatch.setattr(fred.time, "sleep", fake_sleep)
    monkeypatch.setattr(fred.requests, "get", fake_get)

    fred.get_macro_data_fred("2026-06-20", 120, "FEDFUNDS,DGS10")

    assert sleeps
    assert sleeps[0] == pytest.approx(1.0)


@pytest.mark.unit
def test_fred_429_uses_exponential_backoff(monkeypatch):
    monkeypatch.setenv("FRED_API_KEY", "test-key")
    monkeypatch.setenv("TRADINGAGENTS_FRED_MAX_RETRIES", "1")
    monkeypatch.setenv("TRADINGAGENTS_FRED_RATE_LIMIT_BACKOFF_BASE_SECONDS", "30")
    sleeps = []
    responses = [
        _Response(status_code=429),
        _Response({"observations": [{"date": "2026-05-01", "value": "4.5"}]}),
    ]

    monkeypatch.setattr(fred.random, "uniform", lambda _start, _end: 0)
    monkeypatch.setattr(fred.time, "sleep", lambda seconds: sleeps.append(seconds))
    monkeypatch.setattr(fred.requests, "get", lambda *_args, **_kwargs: responses.pop(0))

    result = fred.get_macro_data_fred("2026-06-20", 120, "FEDFUNDS")

    assert sleeps == [30.0]
    assert "4.5" in result


@pytest.mark.unit
def test_fred_stale_cache_updates_incrementally(monkeypatch):
    monkeypatch.setenv("FRED_API_KEY", "test-key")
    monkeypatch.setenv("TRADINGAGENTS_FRED_CACHE_TTL_SECONDS", "1")
    cache_dir = fred._cache_dir()
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / "FEDFUNDS.json").write_text(
        '{"series_id":"FEDFUNDS","fetched_at":1,"observations":['
        '{"date":"2026-04-01","value":"4.25"},'
        '{"date":"2026-05-01","value":"4.50"}'
        "]}",
        encoding="utf-8",
    )
    captured = {}

    def fake_get(_url, params, timeout):
        captured["start"] = params["observation_start"]
        return _Response({"observations": [{"date": "2026-06-01", "value": "4.45"}]})

    monkeypatch.setattr(fred.time, "time", lambda: 1000.0)
    monkeypatch.setattr(fred.requests, "get", fake_get)

    result = fred.get_macro_data_fred("2026-06-20", 120, "FEDFUNDS")

    assert captured["start"] == "2026-04-17"
    assert "2026-06-01" in result


@pytest.mark.unit
def test_fred_cache_snapshot_cleans_stale_temp_files(monkeypatch):
    cache_dir = fred._cache_dir()
    temp_file = cache_dir / "FEDFUNDS.json.123.tmp"
    temp_file.write_text("partial", encoding="utf-8")
    old_time = time.time() - 600
    os.utime(temp_file, (old_time, old_time))

    snapshot = fred.get_fred_cache_snapshot()

    assert snapshot["temp_entries"] == 0
    assert not temp_file.exists()


@pytest.mark.unit
def test_macro_data_route_does_not_block_global_news(monkeypatch):
    monkeypatch.setattr(interface, "_vendor_disk_cache_enabled", lambda: False)
    interface._clear_vendor_result_cache()

    with mock.patch.object(interface, "get_vendor") as get_vendor:
        get_vendor.side_effect = lambda category, method=None: "fred" if method == "get_macro_data" else "rsshub"
        with mock.patch.dict(
            interface.VENDOR_METHODS,
            {
                "get_macro_data": {"fred": lambda *_args, **_kwargs: "NO_DATA_AVAILABLE: FRED unavailable"},
                "get_global_news": {"rsshub": lambda *_args, **_kwargs: "rsshub macro headlines"},
            },
            clear=False,
        ):
            macro = interface.route_to_vendor("get_macro_data", "2026-06-20", 120, None)
            news = interface.route_to_vendor("get_global_news", "2026-06-20", 7, 5)

    assert "NO_DATA_AVAILABLE" in macro
    assert news == "rsshub macro headlines"

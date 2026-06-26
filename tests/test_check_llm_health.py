from __future__ import annotations

from scripts.check_llm_health import _raw_http_diagnostics


def test_raw_http_diagnostics_requires_explicit_base_url():
    payload = _raw_http_diagnostics(
        {
            "provider": "openai-compatible",
            "model": "gpt-test",
            "base_url": "",
        },
        timeout_seconds=1,
    )

    assert not payload["ok"]
    assert payload["provider"] == "openai-compatible"
    assert payload["model"] == "gpt-test"
    assert payload["base_url"] == "provider default"
    assert "base_url" in payload["error"]

"""Shared helpers for invoking an agent with structured output and a graceful fallback.

The Portfolio Manager, Trader, and Research Manager all follow the same
canonical pattern:

1. At agent creation, wrap the LLM with ``with_structured_output(Schema)``
   so the model returns a typed Pydantic instance. If the provider does
   not support native structured output, use prompt-level JSON emulation
   and local Pydantic validation instead of immediately dropping to prose.
2. At invocation, run the structured call and render the result back to
   markdown. If the structured call itself fails for any reason
   (malformed JSON from a weak model, transient provider issue), fall
   back to a plain ``llm.invoke`` so the pipeline never blocks.

Centralising the pattern here keeps the agent factories small and ensures
all three agents log the same warnings when fallback fires.
"""

from __future__ import annotations

import json
import logging
import os
import time
from collections import Counter
from typing import Any, Callable, Optional, TypeVar

from pydantic import BaseModel, ValidationError

from tradingagents.llm_clients.structured_emulation import PromptStructuredOutputRunnable

logger = logging.getLogger(__name__)
_STRUCTURED_METRICS: Counter[str] = Counter()
_DEFAULT_METRIC_KEYS = (
    "structured_attempts",
    "structured_successes",
    "structured_failures",
    "structured_pydantic_failures",
    "structured_missing_field_failures",
    "structured_timeout_failures",
    "structured_repair_attempts",
    "structured_repair_successes",
    "structured_repair_failures",
    "structured_emulation_attempts",
    "structured_emulation_successes",
    "structured_emulation_failures",
    "free_text_successes",
    "free_text_failures",
    "fallback_used",
    "unavailable_reports",
)

T = TypeVar("T", bound=BaseModel)


def reset_structured_metrics() -> None:
    """Clear in-process structured-output counters."""
    _STRUCTURED_METRICS.clear()


def get_structured_metrics() -> dict[str, int]:
    """Return structured-output counters for validation runs."""
    metrics = {key: 0 for key in _DEFAULT_METRIC_KEYS}
    metrics.update(_STRUCTURED_METRICS)
    return metrics


def _metric(event: str, agent_name: str) -> None:
    safe_agent = str(agent_name or "unknown").strip().replace(" ", "_").lower()
    _STRUCTURED_METRICS[event] += 1
    _STRUCTURED_METRICS[f"{safe_agent}.{event}"] += 1
    _write_metric_event(event, safe_agent)


def record_structured_metric(event: str, agent_name: str) -> None:
    """Record a structured-output metric from helper modules."""
    _metric(event, agent_name)


def _write_metric_event(event: str, safe_agent: str) -> None:
    path = os.environ.get("TRADINGAGENTS_STRUCTURED_METRICS_FILE")
    if not path:
        return
    try:
        directory = os.path.dirname(path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"time": time.time(), "event": event, "agent": safe_agent}, ensure_ascii=False) + "\n")
    except Exception:
        logger.debug("Could not write structured metrics event", exc_info=True)


def _record_structured_failure(exc: Exception, agent_name: str) -> None:
    _metric("structured_failures", agent_name)
    if _looks_like_timeout(exc):
        _metric("structured_timeout_failures", agent_name)
    if isinstance(exc, ValidationError):
        _metric("structured_pydantic_failures", agent_name)
        missing = sum(1 for item in exc.errors() if item.get("type") == "missing")
        if missing:
            for _ in range(missing):
                _metric("structured_missing_field_failures", agent_name)
    else:
        text = str(exc).lower()
        if "validation" in text or "pydantic" in text:
            _metric("structured_pydantic_failures", agent_name)
        if "field required" in text or "missing" in text:
            _metric("structured_missing_field_failures", agent_name)


def bind_structured(llm: Any, schema: type[T], agent_name: str) -> Optional[Any]:
    """Return a native or prompt-emulated structured runnable.

    Logs a warning when the binding fails so the user understands the agent
    will use local JSON validation rather than provider-native parsing.
    """
    try:
        return llm.with_structured_output(schema)
    except (NotImplementedError, AttributeError) as exc:
        logger.warning(
            "%s: native with_structured_output unavailable (%s); "
            "using prompt-level JSON structured emulation",
            agent_name, exc,
        )
        return PromptStructuredOutputRunnable(llm, schema, agent_name)


def invoke_structured_or_freetext(
    structured_llm: Optional[Any],
    plain_llm: Any,
    prompt: Any,
    render: Callable[[T], str],
    agent_name: str,
    *,
    fallback_prompt: Any = None,
) -> str:
    """Run the structured call and render to markdown; fall back to free-text on any failure.

    ``prompt`` is whatever the underlying LLM accepts (a string for chat
    invocations, a list of message dicts for chat models that take that
    shape). The same value is forwarded to the free-text path so the
    fallback sees the same input the structured call did.
    """
    structured_error: Exception | None = None
    if structured_llm is not None:
        _metric("structured_attempts", agent_name)
        try:
            result = structured_llm.invoke(prompt)
            rendered = render(result)
            _metric("structured_successes", agent_name)
            return rendered
        except Exception as exc:
            structured_error = exc
            _record_structured_failure(exc, agent_name)
            logger.warning(
                "%s: structured-output invocation failed (%s); retrying once as free text",
                agent_name, exc,
            )
    else:
        _metric("structured_skipped", agent_name)

    free_text_prompt = (
        fallback_prompt
        if fallback_prompt is not None and _looks_like_timeout(structured_error)
        else prompt
    )
    try:
        response = plain_llm.invoke(free_text_prompt)
        _metric("free_text_successes", agent_name)
        _metric("fallback_used", agent_name)
        return response.content if hasattr(response, "content") else str(response)
    except Exception as exc:
        _metric("free_text_failures", agent_name)
        _metric("unavailable_reports", agent_name)
        logger.warning(
            "%s: free-text fallback invocation failed (%s); returning unavailable report",
            agent_name, exc,
        )
        return _unavailable_report(agent_name, structured_error, exc)


def _looks_like_timeout(exc: Exception | None) -> bool:
    if exc is None:
        return False
    text = str(exc).lower()
    return any(
        marker in text
        for marker in (
            "504",
            "gateway_timeout",
            "gateway timeout",
            "timeout",
            "timed out",
            "upstream timeout",
        )
    )


def _unavailable_report(agent_name: str, structured_error: Exception | None, free_text_error: Exception) -> str:
    reasons = []
    if structured_error is not None:
        reasons.append(f"structured-output failed: {structured_error}")
    reasons.append(f"free-text fallback failed: {free_text_error}")
    reason_text = " | ".join(str(item) for item in reasons)
    return (
        f"## {agent_name} 暂不可用\n\n"
        "NO_DATA_AVAILABLE: 该成员本轮模型调用超时或网关失败，无法生成可靠结论。"
        "不要编造该成员观点；请继续使用其他成员、已验证数据源和风险控制结论。\n\n"
        f"Failure detail: {reason_text}"
    )

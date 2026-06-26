from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
import sys
import time
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _prefer_project_imports() -> None:
    root = str(PROJECT_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)


def _resolve_runtime_config(provider: str | None, model: str | None, base_url: str | None) -> dict[str, Any]:
    _prefer_project_imports()
    from tradingagents.default_config import DEFAULT_CONFIG

    resolved_provider = str(provider or DEFAULT_CONFIG.get("llm_provider") or "openai").lower()
    resolved_model = str(model or DEFAULT_CONFIG.get("quick_think_llm") or DEFAULT_CONFIG.get("deep_think_llm"))
    resolved_base_url = base_url
    if resolved_base_url is None:
        resolved_base_url = DEFAULT_CONFIG.get("backend_url")
    return {
        "provider": resolved_provider,
        "model": resolved_model,
        "base_url": resolved_base_url or "",
    }


def _api_key_for_provider(provider: str) -> str:
    provider = (provider or "").lower()
    if provider in {"openai", "openai-compatible", "openrouter", "ollama"}:
        return os.environ.get("OPENAI_API_KEY", "")
    if provider == "deepseek":
        return os.environ.get("DEEPSEEK_API_KEY", "") or os.environ.get("OPENAI_API_KEY", "")
    if provider in {"qwen", "qwen-cn"}:
        return os.environ.get("QWEN_API_KEY", "") or os.environ.get("OPENAI_API_KEY", "")
    if provider in {"glm", "glm-cn"}:
        return os.environ.get("GLM_API_KEY", "") or os.environ.get("OPENAI_API_KEY", "")
    if provider in {"minimax", "minimax-cn"}:
        return os.environ.get("MINIMAX_API_KEY", "") or os.environ.get("OPENAI_API_KEY", "")
    if provider == "xai":
        return os.environ.get("XAI_API_KEY", "") or os.environ.get("OPENAI_API_KEY", "")
    return os.environ.get("OPENAI_API_KEY", "")


def _raw_http_diagnostics(config: dict[str, Any], timeout_seconds: float) -> dict[str, Any]:
    import httpx

    base_url = str(config.get("base_url") or "").rstrip("/")
    key = _api_key_for_provider(str(config.get("provider") or ""))
    if not base_url:
        return {
            "ok": False,
            "provider": config.get("provider"),
            "model": config.get("model"),
            "base_url": "provider default",
            "key_present": bool(key),
            "key_suffix": key[-4:] if key else "",
            "error": "Raw HTTP diagnostics require an explicit OpenAI-compatible base_url.",
        }

    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"

    checks: list[dict[str, Any]] = []
    started = time.time()
    for name, method, path, payload in (
        ("models", "GET", "/models", None),
        (
            "chat",
            "POST",
            "/chat/completions",
            {
                "model": config.get("model"),
                "messages": [{"role": "user", "content": "只回复 OK"}],
                "max_tokens": 8,
                "temperature": 0,
            },
        ),
    ):
        step_started = time.time()
        try:
            response = httpx.request(
                method,
                f"{base_url}{path}",
                headers=headers,
                json=payload,
                timeout=max(1.0, timeout_seconds),
            )
            checks.append(
                {
                    "name": name,
                    "ok": 200 <= response.status_code < 300,
                    "status_code": response.status_code,
                    "elapsed_seconds": round(time.time() - step_started, 3),
                    "body_preview": response.text[:300],
                }
            )
        except Exception as exc:
            checks.append(
                {
                    "name": name,
                    "ok": False,
                    "elapsed_seconds": round(time.time() - step_started, 3),
                    "error_type": type(exc).__name__,
                    "error": str(exc)[:300],
                }
            )

    return {
        "ok": all(item.get("ok") for item in checks),
        "provider": config.get("provider"),
        "model": config.get("model"),
        "base_url": base_url,
        "key_present": bool(key),
        "key_suffix": key[-4:] if key else "",
        "elapsed_seconds": round(time.time() - started, 3),
        "checks": checks,
    }


def _worker(config: dict[str, Any], queue: mp.Queue) -> None:
    started = time.time()
    try:
        _prefer_project_imports()
        from tradingagents.llm_clients import create_llm_client

        provider = str(config.get("provider") or "openai").lower()
        model = str(config.get("model") or "")
        base_url = config.get("base_url") or None
        llm = create_llm_client(provider=provider, model=model, base_url=base_url).get_llm()
        response = llm.invoke("只回复 OK 两个字。")
        content = str(getattr(response, "content", response)).strip()
        queue.put(
            {
                "ok": bool(content),
                "provider": provider,
                "model": model,
                "base_url": base_url or "provider default",
                "elapsed_seconds": round(time.time() - started, 3),
                "response_preview": content[:40],
            }
        )
    except Exception as exc:
        queue.put(
            {
                "ok": False,
                "provider": config.get("provider"),
                "model": config.get("model"),
                "base_url": config.get("base_url") or "provider default",
                "elapsed_seconds": round(time.time() - started, 3),
                "error": str(exc),
                "error_type": type(exc).__name__,
            }
        )


def main() -> int:
    _prefer_project_imports()
    parser = argparse.ArgumentParser(description="Fail-fast LLM health check for validation suites.")
    parser.add_argument("--timeout-seconds", type=float, default=60.0)
    parser.add_argument("--provider", default="")
    parser.add_argument("--model", default="")
    parser.add_argument("--base-url", default=None)
    parser.add_argument(
        "--raw-http",
        action="store_true",
        help="Directly call /models and /chat/completions for OpenAI-compatible gateway diagnostics.",
    )
    args = parser.parse_args()

    config = _resolve_runtime_config(args.provider or None, args.model or None, args.base_url)
    if args.raw_http:
        payload = _raw_http_diagnostics(config, args.timeout_seconds)
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
        return 0 if payload.get("ok") else 1

    queue: mp.Queue = mp.Queue()
    process = mp.Process(target=_worker, args=(config, queue))
    started = time.time()
    process.start()
    process.join(max(1.0, float(args.timeout_seconds)))
    if process.is_alive():
        process.terminate()
        process.join(5)
        payload = {
            "ok": False,
            "timeout": True,
            "provider": config.get("provider"),
            "model": config.get("model"),
            "base_url": config.get("base_url") or "provider default",
            "elapsed_seconds": round(time.time() - started, 3),
            "timeout_seconds": float(args.timeout_seconds),
            "error": "LLM health check timed out before the gateway returned a minimal response.",
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 2

    if queue.empty():
        payload = {
            "ok": False,
            "provider": config.get("provider"),
            "model": config.get("model"),
            "base_url": config.get("base_url") or "provider default",
            "elapsed_seconds": round(time.time() - started, 3),
            "error": "LLM health check process exited without a result.",
            "exitcode": process.exitcode,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 1

    payload = queue.get()
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    return 0 if payload.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())

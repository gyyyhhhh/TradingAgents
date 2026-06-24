import os
import re
from typing import Any

import requests


REPORT_TEXT_KEYS = (
    "market_report",
    "sentiment_report",
    "news_report",
    "fundamentals_report",
    "trader_investment_plan",
    "final_trade_decision",
)

NESTED_REPORT_TEXT_KEYS = {
    "investment_debate_state": (
        "bull_history",
        "bear_history",
        "judge_decision",
    ),
    "risk_debate_state": (
        "aggressive_history",
        "conservative_history",
        "neutral_history",
        "judge_decision",
    ),
}


def is_chinese_output_enabled(config: dict[str, Any] | None = None) -> bool:
    if config is None:
        try:
            from tradingagents.dataflows.config import get_config

            config = get_config()
        except Exception:
            config = {}
    language = str(config.get("output_language") or os.environ.get("TRADINGAGENTS_OUTPUT_LANGUAGE") or "")
    return language.strip().lower() in {"chinese", "zh", "zh-cn", "中文", "简体中文"}


def auto_translate_enabled(config: dict[str, Any] | None = None) -> bool:
    if not is_chinese_output_enabled(config):
        return False
    raw = os.environ.get("TRADINGAGENTS_AUTO_TRANSLATE_TO_CHINESE", "1")
    return raw.strip().lower() not in {"0", "false", "no", "off"}


def looks_like_english(text: str) -> bool:
    if not isinstance(text, str) or not text.strip():
        return False
    english_words = re.findall(r"\b[A-Za-z][A-Za-z'-]{2,}\b", text)
    cjk_chars = re.findall(r"[\u4e00-\u9fff]", text)
    if len(english_words) < 8:
        return False
    return len(english_words) > max(10, len(cjk_chars) // 3)


def _ollama_chat_url(base_url: str | None) -> str:
    base = (base_url or os.environ.get("OLLAMA_BASE_URL") or "http://localhost:11434/v1").rstrip("/")
    if base.endswith("/v1"):
        base = base[:-3].rstrip("/")
    return f"{base}/api/chat"


def _strip_thinking(text: str) -> str:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.IGNORECASE | re.DOTALL)
    return text.strip()


def _split_for_translation(text: str, max_chars: int = 4500) -> list[str]:
    parts = re.split(r"(\n\s*\n)", text)
    chunks: list[str] = []
    current = ""
    for part in parts:
        if not current:
            current = part
        elif len(current) + len(part) <= max_chars:
            current += part
        else:
            chunks.append(current)
            current = part
    if current:
        chunks.append(current)
    return chunks


def translate_text_to_chinese(text: str, config: dict[str, Any]) -> str:
    provider = str(config.get("llm_provider", "")).lower()

    model = (
        config.get("quick_think_llm")
        or config.get("deep_think_llm")
        or os.environ.get("TRADINGAGENTS_OLLAMA_MODEL")
        or "qwen3:latest"
    )
    timeout = int(os.environ.get("TRADINGAGENTS_TRANSLATION_TIMEOUT", "240"))
    translated_chunks = []

    for chunk in _split_for_translation(text):
        if not looks_like_english(chunk):
            translated_chunks.append(chunk)
            continue
        if provider == "ollama":
            session = requests.Session()
            session.trust_env = False
            response = session.post(
                _ollama_chat_url(config.get("backend_url")),
                json={
                    "model": model,
                    "stream": False,
                    "messages": [
                        {
                            "role": "system",
                            "content": (
                                "你是金融报告翻译器。把用户给出的英文内容翻译成简体中文。"
                                "保留 Markdown 标题、列表、表格、数字、股票代码、英文公司名和专有名词。"
                                "只输出翻译后的正文，不要解释，不要添加额外结论。"
                            ),
                        },
                        {"role": "user", "content": chunk},
                    ],
                    "options": {"temperature": 0},
                },
                timeout=timeout,
            )
            response.raise_for_status()
            content = response.json().get("message", {}).get("content", "")
        else:
            from langchain_core.messages import HumanMessage, SystemMessage
            from tradingagents.llm_clients import create_llm_client

            llm = create_llm_client(
                provider=provider,
                model=model,
                base_url=config.get("backend_url"),
                timeout=timeout,
                temperature=0,
            ).get_llm()
            response = llm.invoke(
                [
                    SystemMessage(
                        content=(
                            "你是金融报告翻译器。把用户给出的英文内容翻译成简体中文。"
                            "保留 Markdown 标题、列表、表格、数字、股票代码、英文公司名和专有名词。"
                            "只输出翻译后的正文，不要解释，不要添加额外结论。"
                        )
                    ),
                    HumanMessage(content=chunk),
                ]
            )
            content = getattr(response, "content", str(response))
        translated_chunks.append(_strip_thinking(content) or chunk)

    return "\n\n".join(part.strip() for part in translated_chunks if part.strip())


def maybe_translate_final_state_to_chinese(
    final_state: dict[str, Any],
    config: dict[str, Any],
    console: Any | None = None,
) -> dict[str, Any]:
    if not auto_translate_enabled(config):
        return final_state

    translated_count = 0
    for key in REPORT_TEXT_KEYS:
        value = final_state.get(key)
        if isinstance(value, str) and looks_like_english(value):
            if console:
                console.print(f"[dim]Translating {key} to Chinese...[/dim]")
            final_state[key] = translate_text_to_chinese(value, config)
            translated_count += 1

    for parent_key, child_keys in NESTED_REPORT_TEXT_KEYS.items():
        nested = final_state.get(parent_key)
        if not isinstance(nested, dict):
            continue
        for child_key in child_keys:
            value = nested.get(child_key)
            if isinstance(value, str) and looks_like_english(value):
                if console:
                    console.print(f"[dim]Translating {parent_key}.{child_key} to Chinese...[/dim]")
                nested[child_key] = translate_text_to_chinese(value, config)
                translated_count += 1

    if translated_count and console:
        console.print(f"[green]✓ 已将 {translated_count} 个英文报告段落翻译成中文。[/green]")
    return final_state

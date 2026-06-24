from datetime import datetime, timedelta
import multiprocessing as mp
from queue import Empty

from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from tradingagents.agents.utils.agent_utils import (
    get_instrument_context_from_state,
    get_global_news,
    get_language_instruction,
    get_macro_data,
    get_news,
)
from tradingagents.dataflows.config import get_config


def _start_date(curr_date: str, lookback_days: int = 7) -> str:
    try:
        current = datetime.strptime(str(curr_date)[:10], "%Y-%m-%d")
    except ValueError:
        current = datetime.today()
    return (current - timedelta(days=max(1, int(lookback_days)))).strftime("%Y-%m-%d")


def _compact_news_output(text: str, max_chars: int = 5000) -> str:
    text = str(text or "").strip()
    if len(text) <= max_chars:
        return text
    lines = [line.rstrip() for line in text.splitlines() if line.strip()]
    if not lines:
        return text[:max_chars].rstrip()
    head = lines[:16]
    tail = lines[-24:]
    compact = "\n".join(
        [
            *head,
            "",
            "<news data compacted: middle items omitted, latest/source notes kept>",
            "",
            *tail,
        ]
    ).strip()
    if len(compact) <= max_chars:
        return compact
    marker = "<news data compacted: middle items omitted, latest/source notes kept>"
    tail_budget = max(0, max_chars - len(marker) - 2)
    return f"{marker}\n{compact[-tail_budget:].lstrip()}" if tail_budget else marker[:max_chars]


def _is_useful_news_output(output: str) -> bool:
    text = str(output or "").strip().lower()
    if not text:
        return False
    bad_markers = (
        "no news found",
        "no global news found",
        "no data available",
        "no_data_available",
        "not found",
        "unavailable",
        "error",
        "failed",
        "exception",
        "rate limited",
        "too many requests",
        "api key",
        "forbidden",
        "blocked",
        "timeout",
        "timed out",
    )
    return not any(marker in text for marker in bad_markers)


def _tool_by_name(tool_name: str):
    tools = {
        "get_news": get_news,
        "get_global_news": get_global_news,
        "get_macro_data": get_macro_data,
    }
    return tools[tool_name]


def _tool_call_worker(tool_name: str, payload: dict, result_queue) -> None:
    try:
        result_queue.put(("ok", str(_tool_by_name(tool_name).invoke(payload))))
    except Exception as exc:  # noqa: BLE001 - serialized back to parent
        result_queue.put(("error", f"{type(exc).__name__}: {exc}"))


def _bounded_tool_call(tool_name: str, payload: dict, timeout_seconds: float) -> str:
    if timeout_seconds <= 0:
        return str(_tool_by_name(tool_name).invoke(payload))

    context = mp.get_context("spawn")
    result_queue = context.Queue(maxsize=1)
    process = context.Process(
        target=_tool_call_worker,
        args=(tool_name, payload, result_queue),
    )
    process.start()
    process.join(timeout_seconds)
    if process.is_alive():
        process.terminate()
        process.join(1)
        raise TimeoutError(f"{tool_name} exceeded {timeout_seconds:.1f}s news prefetch budget")
    try:
        status, value = result_queue.get_nowait()
    except Empty as exc:
        raise RuntimeError(f"{tool_name} returned no news prefetch result") from exc
    if status == "ok":
        return value
    raise RuntimeError(value)


def _build_prefetched_news_block(ticker: str, curr_date: str, config: dict) -> tuple[str, bool]:
    lookback_days = int(config.get("global_news_lookback_days", 7) or 7)
    article_limit = int(config.get("global_news_article_limit", 10) or 10)
    timeout_seconds = float(config.get("news_prefetch_call_timeout_seconds", 8.0) or 8.0)
    macro_series = config.get("news_prefetch_macro_series") or None
    start_date = _start_date(curr_date, lookback_days)
    sections: list[str] = []
    success_count = 0

    calls = [
        (
            "Ticker news",
            "get_news",
            {"ticker": ticker, "start_date": start_date, "end_date": curr_date},
        ),
        (
            "Global macro news",
            "get_global_news",
            {
                "curr_date": curr_date,
                "look_back_days": lookback_days,
                "limit": article_limit,
            },
        ),
        (
            "FRED macro indicators",
            "get_macro_data",
            {
                "curr_date": curr_date,
                "look_back_days": 90,
                "series": macro_series,
            },
        ),
    ]

    for label, tool_name, payload in calls:
        try:
            output = _bounded_tool_call(tool_name, payload, timeout_seconds)
            if _is_useful_news_output(output):
                success_count += 1
            sections.append(f"### {label}\n{_compact_news_output(output)}")
        except Exception as exc:  # noqa: BLE001 - news evidence must fail open
            sections.append(f"### {label}\n<unavailable: {exc}>")

    block = "\n\n".join(sections)
    return block, success_count > 0


def create_news_analyst(llm):
    def news_analyst_node(state):
        current_date = state["trade_date"]
        ticker = state["company_of_interest"]
        asset_type = state.get("asset_type", "stock")
        asset_label = "asset" if asset_type == "crypto" else "company"
        instrument_context = get_instrument_context_from_state(state)
        config = get_config()

        tools = [
            get_news,
            get_global_news,
            get_macro_data,
        ]

        system_message = (
            f"You are a news researcher tasked with analyzing recent news and trends over the past week. Please write a comprehensive report of the current state of the world that is relevant for trading and macroeconomics. Use the available tools: get_news(query, start_date, end_date) for {asset_label}-specific or targeted news searches, get_global_news(curr_date, look_back_days, limit) for broader macroeconomic news, and get_macro_data(curr_date, look_back_days, series) for FRED macro indicators such as rates, inflation, employment, GDP, the dollar, and oil. Treat FRED observations as release-lagged macro data and cite their observation dates. Provide specific, actionable insights with supporting evidence to help traders make informed decisions."
            + """ Make sure to append a Markdown table at the end of the report to organize key points in the report, organized and easy to read."""
            + get_language_instruction()
        )

        use_prefetch_fast_path = bool(config.get("news_prefetch_enabled", False))
        if use_prefetch_fast_path:
            prefetch_block, has_prefetch = _build_prefetched_news_block(ticker, current_date, config)
            availability_note = (
                "At least one news or macro source returned usable evidence."
                if has_prefetch
                else "No reachable news or macro source returned usable evidence; state this limitation clearly."
            )
            system_message += f"""

## Deterministic news and macro prefetch

The following ticker news, global news, and macro indicators were collected
before this LLM call using the same configured free data-source fallback chain.
Do not request additional tools in this fast path. Use the available evidence,
cite observation dates/source notes when present, and explicitly mark missing
or unavailable evidence instead of inventing headlines or macro values.

{availability_note}

<prefetched_news_data>
{prefetch_block}
</prefetched_news_data>
"""

        prompt = ChatPromptTemplate.from_messages(
            [
                (
                    "system",
                    "You are a helpful AI assistant, collaborating with other assistants."
                    " Use the provided tools to progress towards answering the question."
                    " If you are unable to fully answer, that's OK; another assistant with different tools"
                    " will help where you left off. Execute what you can to make progress."
                    " If you or any other assistant has the FINAL TRANSACTION PROPOSAL: **BUY/HOLD/SELL** or deliverable,"
                    " prefix your response with FINAL TRANSACTION PROPOSAL: **BUY/HOLD/SELL** so the team knows to stop."
                    " You have access to the following tools: {tool_names}.\n{system_message}"
                    "For your reference, the current date is {current_date}. {instrument_context}",
                ),
                MessagesPlaceholder(variable_name="messages"),
            ]
        )

        prompt = prompt.partial(system_message=system_message)
        tool_names_text = (
            "none; deterministic news and macro data was prefetched"
            if use_prefetch_fast_path
            else ", ".join([tool.name for tool in tools])
        )
        prompt = prompt.partial(tool_names=tool_names_text)
        prompt = prompt.partial(current_date=current_date)
        prompt = prompt.partial(instrument_context=instrument_context)

        runnable_llm = llm if use_prefetch_fast_path else llm.bind_tools(tools)
        chain = prompt | runnable_llm
        result = chain.invoke(state["messages"])

        report = ""

        if len(getattr(result, "tool_calls", []) or []) == 0:
            report = result.content

        return {
            "messages": [result],
            "news_report": report,
        }

    return news_analyst_node

from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from datetime import datetime, timedelta
from tradingagents.agents.utils.agent_utils import (
    get_instrument_context_from_state,
    get_indicators,
    get_language_instruction,
    get_stock_data,
    get_verified_market_snapshot,
)
from tradingagents.dataflows.config import get_config


_PREFETCH_INDICATORS = (
    "close_10_ema",
    "close_50_sma",
    "close_200_sma",
    "rsi",
    "macd",
    "atr",
    "boll_ub",
    "boll_lb",
)


def _truncate_block(text: str, max_chars: int = 14000) -> str:
    text = str(text or "").strip()
    if len(text) <= max_chars:
        return text
    head = text[: max_chars // 2].rstrip()
    tail = text[-max_chars // 2 :].lstrip()
    return f"{head}\n\n<market prefetch truncated: middle omitted>\n\n{tail}"


def _compact_market_output(text: str, max_chars: int = 1500) -> str:
    """Keep source notes and latest rows instead of dumping full time series."""
    text = str(text or "").strip()
    if len(text) <= max_chars:
        return text
    lines = [line.rstrip() for line in text.splitlines() if line.strip()]
    if not lines:
        return text[:max_chars].rstrip()
    head = lines[:8]
    tail = lines[-35:]
    compact = "\n".join(
        [
            *head,
            "",
            "<market data compacted: middle rows omitted, latest rows kept>",
            "",
            *tail,
        ]
    ).strip()
    if len(compact) <= max_chars:
        return compact
    marker = "<market data compacted: middle rows omitted, latest rows kept>"
    if max_chars <= len(marker) + 2:
        return marker[:max_chars]
    tail_budget = max_chars - len(marker) - 2
    return f"{marker}\n{compact[-tail_budget:].lstrip()}"


def _start_date(curr_date: str, lookback_days: int = 180) -> str:
    try:
        current = datetime.strptime(str(curr_date)[:10], "%Y-%m-%d")
    except ValueError:
        current = datetime.today()
    return (current - timedelta(days=lookback_days)).strftime("%Y-%m-%d")


def _tool_call(tool_obj, payload: dict) -> str:
    return str(tool_obj.invoke(payload))


def _is_useful_market_output(output: str) -> bool:
    text = str(output or "").strip().lower()
    if not text:
        return False
    bad_markers = (
        "no data",
        "not found",
        "unavailable",
        "error",
        "failed",
        "exception",
        "rate limited",
        "too many requests",
        "empty dataframe",
        "数据不足",
        "暂无数据",
        "不可用",
        "失败",
        "限流",
    )
    return not any(marker in text for marker in bad_markers)


def _build_prefetched_market_block(ticker: str, curr_date: str) -> tuple[str, bool]:
    sections: list[str] = []
    success_count = 0
    start_date = _start_date(curr_date)

    calls = [
        (
            "Verified market snapshot",
            get_verified_market_snapshot,
            {"symbol": ticker, "curr_date": curr_date, "look_back_days": 30},
        ),
        (
            "OHLCV history",
            get_stock_data,
            {"symbol": ticker, "start_date": start_date, "end_date": curr_date},
        ),
    ]
    for indicator in _PREFETCH_INDICATORS:
        calls.append(
            (
                f"Indicator: {indicator}",
                get_indicators,
                {
                    "symbol": ticker,
                    "indicator": indicator,
                    "curr_date": curr_date,
                    "look_back_days": 90,
                },
            )
        )

    for label, tool_obj, payload in calls:
        try:
            output = _tool_call(tool_obj, payload)
            if _is_useful_market_output(output):
                success_count += 1
            sections.append(f"### {label}\n{_compact_market_output(output)}")
        except Exception as exc:  # noqa: BLE001 - fail open to legacy tool path
            sections.append(f"### {label}\n<unavailable: {exc}>")

    block = "\n\n".join(sections)
    return _truncate_block(block), success_count >= 3


def create_market_analyst(llm):

    def market_analyst_node(state):
        current_date = state["trade_date"]
        ticker = state["company_of_interest"]
        instrument_context = get_instrument_context_from_state(state)
        config = get_config()
        use_prefetch = bool(config.get("market_prefetch_enabled", False))

        tools = [
            get_stock_data,
            get_indicators,
            get_verified_market_snapshot,
        ]

        system_message = (
            """You are a trading assistant tasked with analyzing financial markets. Your role is to select the **most relevant indicators** for a given market condition or trading strategy from the following list. The goal is to choose up to **8 indicators** that provide complementary insights without redundancy. Categories and each category's indicators are:

Moving Averages:
- close_50_sma: 50 SMA: A medium-term trend indicator. Usage: Identify trend direction and serve as dynamic support/resistance. Tips: It lags price; combine with faster indicators for timely signals.
- close_200_sma: 200 SMA: A long-term trend benchmark. Usage: Confirm overall market trend and identify golden/death cross setups. Tips: It reacts slowly; best for strategic trend confirmation rather than frequent trading entries.
- close_10_ema: 10 EMA: A responsive short-term average. Usage: Capture quick shifts in momentum and potential entry points. Tips: Prone to noise in choppy markets; use alongside longer averages for filtering false signals.

MACD Related:
- macd: MACD: Computes momentum via differences of EMAs. Usage: Look for crossovers and divergence as signals of trend changes. Tips: Confirm with other indicators in low-volatility or sideways markets.
- macds: MACD Signal: An EMA smoothing of the MACD line. Usage: Use crossovers with the MACD line to trigger trades. Tips: Should be part of a broader strategy to avoid false positives.
- macdh: MACD Histogram: Shows the gap between the MACD line and its signal. Usage: Visualize momentum strength and spot divergence early. Tips: Can be volatile; complement with additional filters in fast-moving markets.

Momentum Indicators:
- rsi: RSI: Measures momentum to flag overbought/oversold conditions. Usage: Apply 70/30 thresholds and watch for divergence to signal reversals. Tips: In strong trends, RSI may remain extreme; always cross-check with trend analysis.

Volatility Indicators:
- boll: Bollinger Middle: A 20 SMA serving as the basis for Bollinger Bands. Usage: Acts as a dynamic benchmark for price movement. Tips: Combine with the upper and lower bands to effectively spot breakouts or reversals.
- boll_ub: Bollinger Upper Band: Typically 2 standard deviations above the middle line. Usage: Signals potential overbought conditions and breakout zones. Tips: Confirm signals with other tools; prices may ride the band in strong trends.
- boll_lb: Bollinger Lower Band: Typically 2 standard deviations below the middle line. Usage: Indicates potential oversold conditions. Tips: Use additional analysis to avoid false reversal signals.
- atr: ATR: Averages true range to measure volatility. Usage: Set stop-loss levels and adjust position sizes based on current market volatility. Tips: It's a reactive measure, so use it as part of a broader risk management strategy.

Volume-Based Indicators:
- vwma: VWMA: A moving average weighted by volume. Usage: Confirm trends by integrating price action with volume data. Tips: Watch for skewed results from volume spikes; use in combination with other volume analyses.

- Select indicators that provide diverse and complementary information. Avoid redundancy (e.g., do not select both rsi and stochrsi). Also briefly explain why they are suitable for the given market context. When you tool call, please use the exact name of the indicators provided above as they are defined parameters, otherwise your call will fail. Please make sure to call get_stock_data first to retrieve the CSV that is needed to generate indicators. Then use get_indicators with the specific indicator names.

Before writing the final report, call get_verified_market_snapshot for this ticker and the current date, and treat it as the source of truth for any exact OHLCV, price-level, or indicator-value claim. If another tool's output conflicts with the verified snapshot, flag the discrepancy rather than inventing a reconciled number. Do not claim historical validation, support/resistance bounces, or exact percentage moves unless they are directly supported by tool output with concrete dates and prices.

Write a very detailed and nuanced report of the trends you observe. Provide specific, actionable insights with supporting evidence to help traders make informed decisions."""
            + """ Make sure to append a Markdown table at the end of the report to organize key points in the report, organized and easy to read."""
            + get_language_instruction()
        )

        use_prefetch_fast_path = False
        if use_prefetch:
            prefetch_block, has_prefetch = _build_prefetched_market_block(ticker, current_date)
            if has_prefetch:
                use_prefetch_fast_path = True
                system_message += f"""

## Deterministic market data prefetch

The following market data was collected before this LLM call. Treat the verified
snapshot as the source of truth for exact price, OHLCV, and indicator claims.
Do not request additional tools in this fast path; if a field is unavailable,
state the limitation and continue with the available verified data.

<prefetched_market_data>
{prefetch_block}
</prefetched_market_data>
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
            "none; deterministic market data was prefetched"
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
            "market_report": report,
        }

    return market_analyst_node
